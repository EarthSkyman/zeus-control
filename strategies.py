"""Private per-node strategy library and bounded execution through the native journal."""
import decision_trace as audit
import hashlib
import json
import math
import secrets
import sqlite3
import time
from collections import defaultdict
from contextlib import closing

import economics as ec
import formulas as f
from native import MAX_HOURS, MAX_INT, MAX_POLICY, MAX_SAT, need

TICK = object()
DAY = 86400
LIMITS = dict(hours=(24,1,MAX_HOURS),cooldown=(24,0,MAX_INT))
FIELDS = {
    'fees':dict(LIMITS,low=(200,0,MAX_POLICY),high=(500,0,MAX_POLICY),floor=(10,0,MAX_POLICY),
                ceiling=(100,0,MAX_POLICY),batch=(5,1,MAX_INT)),
    'rebalance':dict(LIMITS,amount=(50000,1,MAX_SAT),rate=(150,0,MAX_INT),
                     fee=(5000,0,MAX_INT),daily=(20000,0,MAX_INT))
}


def defaults(kind):
    return dict(name="My strategy",source=f.DEFAULT[kind],scope=[],clock="sequential",
                **{k:v[0] for k,v in FIELDS[kind].items()})


def validate(cfg,kind):
    need(type(cfg) is dict and cfg.keys()==defaults(kind).keys(),"Check strategy fields.")
    name=cfg["name"]
    need(type(name) is str and name.strip()==name and 1<=len(name)<=48 and name.isprintable()
         and name not in ("__proto__","constructor","prototype"),"Choose a strategy name.")
    ids=cfg["scope"]
    need(ids=="all" or (type(ids) is list and
         all(type(k) is str and 0<len(k)<=100 for k in ids)),"Invalid scope.")
    need(cfg["clock"] in ("sequential","fixed"),"Invalid schedule.")
    for key,(_,a,b) in FIELDS[kind].items():
        need(type(cfg[key]) is int and a<=cfg[key]<=b,f"{key} must be {a}–{b}.")
    if kind=="fees":
        need(cfg["low"]<=cfg["high"] and cfg["floor"]<=cfg["ceiling"],"Check fee bounds.")
    return f.Program(cfg["source"],kind)


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS strategies(node TEXT,kind TEXT,revision INTEGER,
        enabled INTEGER,due INTEGER,body TEXT,PRIMARY KEY(node,kind))""")
    db.execute("""CREATE TABLE IF NOT EXISTS strategy_log(node TEXT,kind TEXT,at INTEGER,
        name TEXT,message TEXT,reserved INTEGER,job TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS strategy_times ON strategy_log(node,kind,at)")


def state(db,node,kind):
    schema(db)
    row=db.execute("SELECT revision,enabled,due,body FROM strategies WHERE node=? AND kind=?",(node,kind)).fetchone()
    if row:
        return dict(json.loads(row[3]),revision=row[0],enabled=bool(row[1]),due=row[2])
    return dict(revision=0,enabled=False,due=None,library={},current=None,checked={},errors=0,queue=[])


def persist(db,node,kind,z):
    db.execute("INSERT OR REPLACE INTO strategies VALUES(?,?,?,?,?,?)",
        (node,kind,z["revision"],int(z["enabled"]),z["due"],json.dumps(z)))


def inactive(db,node,kind):
    z=state(db,node,kind)
    need(not z["enabled"] and not z["queue"],"Pause Custom "+kind+" first.")


def stop(db,node,kind):
    z=state(db,node,kind)
    z.update(enabled=False,due=None,queue=[],revision=z["revision"]+1)
    persist(db,node,kind,z)


def status(db,node,kind):
    z=state(db,node,kind)
    log=db.execute("""SELECT l.at,l.name,l.message,l.reserved,json_extract(j.body,'$.status')
        FROM strategy_log l LEFT JOIN jobs j ON l.job=j.id WHERE l.node=? AND l.kind=?
        ORDER BY l.at DESC,l.rowid DESC LIMIT 20""",(node,kind)).fetchall()
    return dict(z,queue=len(z["queue"]),defaults=defaults(kind),fields=FIELDS[kind],log=log,
                guide=f.GUIDE+"\n"+f.OUTPUT[kind],variables=f.VARIABLES,series=f.SERIES)


def historical(db,node,start,end,windows,include=False):
    events=defaultdict(list)
    ec.data_schema(db)
    blocked=set(ec.data_filter(db,node)["peers"])
    excluded={k for k,peer in db.execute("SELECT scid,peer FROM data_channels WHERE node=?",(node,)) if peer in blocked}
    wanted={k.split('.')[0] for k,d in windows}
    for kind in ("forward","rebalance","failed_rebalance"):
        prefix="routing" if kind=="forward" else "rebalance"
        if prefix not in wanted and not (include and kind=="forward"):
            continue
        for r in ec.history_rows(db,node,kind,start,end,'',()):
            if not r["path"] or not r["amount"]:
                continue
            if blocked and (excluded.intersection(r["path"]) or any(h[0] in blocked for h in r.get("hops",()))):
                continue
            scid=r["path"][-1]
            a,b=r["amount"],r["fee"]
            if prefix=="rebalance":
                events[scid,"rebalance.success"].append((r["at"],int(b is not None),a))
            if b is None:
                continue
            for key,x in (("volume",a/1000),("fees",b/1000),
                          ("earned_ppm" if prefix=="routing" else "cost_ppm",b*1e6/a)):
                events[scid,prefix+"."+key].append((r["at"],x,a))
    if "history" in wanted:
        for at,body in db.execute("SELECT at,metrics FROM fee_history WHERE node=? AND channel NOT IN ('','@network') AND at BETWEEN ? AND ?",(node,start,end)):
            row=json.loads(body)
            for name,key in (("ppm","own"),("base","base"),("market","inbound")):
                if row.get(key) is not None:
                    events[row["scid"],"history."+name].append((at,row[key],1))
    return events


def market(row):
    values={"channel.base":row.get("base"),"channel.ppm":row.get("own"),"peer.offers":row.get("offers")}
    for q,key in zip((25,50,75),("lower","inbound","upper")):
        values[f"peer.ppm_p{q}"]=row.get(key)
        values[f"peer.base_p{q}"]=row.get("fixed"+key)
    return values


def evaluate(kind,cfg,program,v,events,scid,now):
    series={(k,d):[(x,w) for at,x,w in events[scid,k] if now-d*DAY<at<=now] for k,d in program.windows}
    t=program.run(v,series)
    if kind=="fees":
        need(min(t["base"],t["ppm"])>=0,"Negative fee.")
        result=[max(cfg[a],min(cfg[b],math.floor(t[k]+0.5))) for k,a,b in
                (("base","low","high"),("ppm","floor","ceiling"))]
    else:
        need(all(t[k] in (0,1) for k in ("allow_source","allow_destination","trigger"))
             and 0<=t["target_ratio"]<=1 and min(t["max_amount"],t["max_fee_ppm"])>=0,"Invalid rebalance output.")
        delta=v['channel.local_balance']-v['channel.capacity']*t['target_ratio']
        room=min(abs(delta),t['max_amount'],cfg['amount'])
        if delta>0:
            room=min(room,v["channel.spendable"])*t["allow_source"]
        else:
            room=-min(room,v["channel.receivable"])*t["allow_destination"]
        result=[int(room),min(int(t["max_fee_ppm"]),cfg["rate"])]
    return dict(trace=t,result=result,samples={f"{k} {d}d":len(a) for (k,d),a in series.items()})


def preview(db,s,kind,cfg,program,z,now):
    import manager as core
    node=s.owner
    policy=core.fee_profile(db,node)
    quotes=core.fee_preview(s,**core.fee_config(policy),peers=policy["peers"],channels=policy["channels"],
                            budgets=policy["budgets"],now=now) if kind=="fees" or program.inputs & {"simple.base","simple.ppm"} else []
    by_id={q["id"]:q for q in quotes}
    profile=core.rebalance_profile(db,node)["profile"] or dict(low=25,high=75,target=50,autoTarget=True)
    target=profile["target"]
    selected=[k for k in s.channels if not core.eligibility(s,k,False,True)]
    if profile["autoTarget"]:
        target=None
        if len(selected)>=2:
            try:
                target=core.auto_balance(s.channels,selected,profile["low"],profile["high"])["target"]
            except ValueError:
                pass
    groups,_=ec.peer_policies(s,{c["peer"] for c in s.channels.values()})
    network=ec.network_benchmark(s,[100000])["100000"]
    uptime=ec.availability(db,node,now,direct=True)
    known=[c for c in s.channels.values() if c.get("owned") is not None and c["capacity"]]
    total=sum(c["capacity"] for c in known)
    events=historical(db,node,now-180*DAY,now,program.windows)
    rows=[]
    for k,c in s.channels.items():
        peer=c["peer"]
        q=by_id.get(k,{})
        scid=c.get("scid")
        row=dict(id=k,peer=peer,scid=scid,alias=c.get("alias") or scid or k,points=q.get("points",[]))
        rows.append(row)
        if cfg["scope"]!="all" and k not in cfg["scope"]:
            row["reason"]="Outside scope"
            continue
        group=groups[peer]
        p=c.get("policy") or {}
        v=market(dict(ec.fee_summary(group,[],[]),base=p.get("base"),own=p.get("ppm")))
        prices,_,_=ec.hybrid_prices(group,100000)
        for pct in (25,50,75):
            v[f"network.p{pct}"]=network["p"+str(pct)]
            v[f"peer.effective_p{pct}"]=ec.weighted_price(prices,pct)
        u=uptime.get(peer,{})
        meta=getattr(s,"peers",{}).get(peer,{})
        cap=c["capacity"]
        v.update({"node.capacity":sum(x["capacity"] for x in s.channels.values())/1000,
                  "node.ratio":sum(x["owned"] for x in known)/total if total else None,
                  "peer.capacity":meta["capacity"]/1000 if meta.get("capacity") is not None else None,
                  "peer.channels":meta.get("count"),"peer.centrality":meta.get("central"),
                  "channel.uptime":100*u["enabled"]/u["samples"] if u.get("samples") else None,
                  "channel.capacity":cap/1000,"simple.base":q.get("nextBase"),"simple.ppm":q.get("nextPpm"),
                  "simple.low":profile["low"]/100,"simple.high":profile["high"]/100})
        for key,field in (("spendable","spend"),("receivable","receive"),("local_balance","owned")):
            if c.get(field) is not None:
                v["channel."+key]=c[field]/1000
        if cap and c.get("owned") is not None:
            ratio=c["owned"]/cap
            v.update({"channel.ratio":ratio,"channel.remote_balance":(cap-c["owned"])/1000,
                      "simple.trigger":int(ratio<v["simple.low"] or ratio>v["simple.high"])})
            if target is not None:
                delta=c["owned"]-cap*target//100
                room=min(abs(delta),c.get("spend" if delta>0 else "receive") or 0)
                v.update({"simple.target":target/100,"simple.room":(room*95//100 if profile["autoTarget"] else room)/1000})
        row["inputs"]=v
        reason=q.get("reason") if kind=="fees" else core.eligibility(s,k,False,True)
        if not scid or c.get("private") or c.get("closure") or c.get("quarantined") or peer==node:
            reason="Private, protected or inactive"
        if kind=="rebalance" and (not s.caps.get("rebalance") or not all("channel."+x in v for x in ("ratio","spendable","receivable"))):
            reason="Rebalance unavailable"
        if reason:
            row["reason"]=reason
            continue
        try:
            row.update(evaluate(kind,cfg,program,v,events,scid,now))
            if kind=="fees" and q.get("points") and policy["compensate"]:
                row["unconstrained"]=ec.fit_prices(q["points"],MAX_POLICY,0,0,MAX_POLICY,above=policy["target"]==100) if policy["target"] else [0,0]
            if kind=="fees" and row["result"]==[p["base"],p["ppm"]]:
                row["reason"]="Unchanged"
            elif now-z["checked"].get(k,0)<cfg["cooldown"]*3600:
                row["reason"]="Cooling down"
        except ValueError as exc:
            row.update(reason=str(exc),invalid=True)
    audit.custom_rows(kind,cfg,program,rows,events,now,z)
    return rows,dict(settings=core.fee_config(policy) if kind=="fees" else profile,target=target)


def choose(db,s,kind,cfg,rows,now,jobs):
    import manager as core
    active=[r for r in rows if not r.get("reason")]
    if kind=="fees":
        return [dict(kind="fees",ids=[r["id"]],base=r["result"][0],ppm=r["result"][1],
                     before=[r["inputs"]["channel.base"],r["inputs"]["channel.ppm"]],peer=r["peer"])
                for r in active[:cfg["batch"]]]
    used=db.execute("SELECT coalesce(sum(reserved),0) FROM strategy_log WHERE node=? AND kind=? AND at>?",
                    (s.owner,kind,now-DAY)).fetchone()[0]
    fee=min(cfg["fee"],cfg["daily"]-used)
    audit.custom_begin(active,fee,used,cfg["fee"])
    if fee<0:
        return []
    active.sort(key=lambda r:-r["trace"]["priority"])
    checks=0
    for a in active:
        if a["result"][0]<=0:
            continue
        for b in active:
            if a["peer"]==b["peer"] or not (a["trace"]["trigger"] or b["trace"]["trigger"]):
                continue
            amount=min(a["result"][0]-(fee+999)//1000,-b["result"][0])
            if amount>0 and (fee>0 or cfg["fee"]==0):
                args=dict(kind="shift",source=a["id"],dest=b["id"],sat=amount,maxfee=fee,
                        channel_limit=fee,minimum=amount,max_ppm=min(a["result"][1],b["result"][1]),
                        rounds=1,adaptive=True,seconds=60)
                checks+=1
                try:
                    plan=core.plan(s,args,jobs,True)
                    audit.custom_quote(a,b,amount,plan)
                    if plan["moves"][0]["amount"]==amount*1000:
                        args["estimated_msat"]=plan["fee"]
                        return [args]
                except ValueError:
                    audit.custom_quote(a,b,amount)
                if checks>=10:
                    return []
    return []


def replay(db,s,kind,cfg,program,k,days,now):
    need(k in s.channels and type(days) is int and 1<=days<=MAX_INT,"Choose a channel and a positive whole number of days.")
    scid=s.channels[k].get("scid")
    need(scid and (cfg["scope"]=="all" or k in cfg["scope"]),"Select a channel in scope.")
    start=max(now-ec.KEEP,now-days*DAY)
    events=historical(db,s.owner,now-180*DAY,now,program.windows,True)
    # Never substitute today's channel state into a historical decision.
    samples={}
    for at,body in db.execute("SELECT at,metrics FROM fee_history WHERE node=? AND channel=? AND at BETWEEN ? AND ?",(s.owner,k,start,now)):
        row=json.loads(body)
        if row.get("scid")==scid:
            samples[at//3600]=(at,market(row))
    if kind=="rebalance" or any(k.startswith("channel.") for k in program.inputs):
        for at,body in db.execute("SELECT at,balances FROM economic_samples WHERE node=? AND at BETWEEN ? AND ?",(s.owner,start,now)):
            b=json.loads(body).get(scid)
            if not b or not b[1]:
                continue
            prev,v=samples.get(at//3600,(at,{}))
            v.update({"channel.local_balance":b[0]/1000,"channel.capacity":b[1]/1000,
                      "channel.ratio":b[0]/b[1],"channel.remote_balance":(b[1]-b[0])/1000,
                      "channel.spendable":b[2]/1000})
            samples[at//3600]=(max(at,prev),v)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='strategy_samples'").fetchone():
        for at,body in db.execute("SELECT at,inputs FROM strategy_samples WHERE node=? AND channel=? AND at BETWEEN ? AND ?",(s.owner,k,start,now)):
            samples[at//3600]=(at,json.loads(body))
    summary=dict(samples=len(samples),usable=0,skips={},changes=0,forwarded=0,actual=0,estimated=0,
                 triggers=0,room=0,maxCost=0)
    # Only use a recorded input where it exists. Cap replay work for large windows.
    work=sum(len(events[scid,key]) for key,d in program.windows)
    need(len(samples)*(work+len(events[scid,"routing.volume"]))<5_000_000,"Shorten the replay period.")
    for at,v in sorted(samples.values()):
        try:
            if kind=="rebalance":
                need("channel.ratio" in v,"Missing balance")
                need("channel.receivable" in v,"Missing receivable limit")
            out=evaluate(kind,cfg,program,v,events,scid,at)
        except ValueError as exc:
            summary["skips"][str(exc)]=summary["skips"].get(str(exc),0)+1
            continue
        summary["usable"]+=1
        a,b=out["result"]
        if kind=="fees":
            summary["changes"]+=int([a,b]!=[v.get("channel.base"),v.get("channel.ppm")])
            for (ts,vol,_),(_,paid,_) in zip(events[scid,"routing.volume"],events[scid,"routing.fees"]):
                if at<=ts<(at//3600+1)*3600:
                    summary["actual"]+=paid
                    summary["estimated"]+=(a+round(vol*1000)*b//1000000)/1000
                    summary["forwarded"]+=vol
        elif out["trace"]["trigger"] and a:
            summary["triggers"]+=1
            summary["room"]+=abs(a)
            summary["maxCost"]+=min(cfg["fee"],abs(a)*b/1000)/1000
    return summary


def monitor(home,node,factory):
    with closing(sqlite3.connect((home/"control.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='strategies'").fetchone():
            return
        due=db.execute("SELECT kind FROM strategies WHERE node=? AND due<=? ORDER BY due",(node,time.time())).fetchall()
    for kind, in due:
        factory().handle(dict(action=TICK,node=node,kind=kind))


def require_free(db,node,kind):
    import manager as core
    if kind=="fees":
        need(not core.fee_batch(db,node).get("active"),"Cancel the running fee batch first.")
        need(not core.fee_profile(db,node)["enabled"],"Turn off Simple Fees first.")
        import advanced_fees
        need(not advanced_fees.reserved(db,node),"Turn off Advanced Fees and finish its batch first.")
    else:
        need(not core.queued_rebalance(db,node),"Cancel the queued rebalance first.")
        need(not core.rebalance_profile(db,node).get("next") and ec.settings(db,node)["mode"]!="automatic",
             "Turn off other rebalance schedules first.")


def record(db,node,kind,now,z,message,job=None):
    db.execute("DELETE FROM strategy_log WHERE at<?",(now-180*DAY,))
    db.execute("INSERT INTO strategy_log VALUES(?,?,?,?,?,?,?)",(node,kind,now,z["current"],message,
        job["args"].get("maxfee",0) if job else 0,job["id"] if job else None))


def handle(m,r,s,jobs,blocked):
    import manager as core
    db,node,kind=m.db,s.owner,r.get("kind")
    need(node==r.get("node") and kind in f.DEFAULT,"Check node or strategy type.")
    now=int(time.time())
    tick=r["action"] is TICK
    op="tick" if tick else r.get("operation")
    z=state(db,node,kind)
    ec.schema(db)
    ec.fee_schema(db)
    if tick:
        if not z["due"] or z["due"]>now or not (z["enabled"] or z["queue"]):
            return {}
        cfg=z["library"][z["current"]]
    else:
        need(op in ("preview","save","run","enable","delete","replay"),"Unknown operation.")
        cfg=r.get("config")
    program=validate(cfg,kind)
    name=cfg["name"]
    rev=z["revision"]
    if op in ("save","delete","enable","run"):
        need(not z["enabled"] and not z["queue"] and r.get("revision")==rev,"Pause or reload the strategy first.")
    if op in ("save","delete"):
        if op=="save":
            need(name in z["library"] or len(z["library"])<12,"Up to 12 saved strategies.")
            z["library"][name]=cfg
            z["current"]=name
        else:
            z["library"].pop(name,None)
            z["current"]=next(iter(z["library"]),None)
        with db:
            db.execute("BEGIN IMMEDIATE")
            need(state(db,node,kind)["revision"]==rev,"Strategy paused.")
            z["revision"]+=1
            persist(db,node,kind,z)
        return status(db,node,kind)
    if program.windows or op=="replay":
        ec.data_schema(db)
        with db:
            ec.remember_channels(db,node,now,((c.get("scid"),c.get("peer"),c.get("alias")) for c in s.channels.values()))
            ec.record_forwards(db,node,getattr(s,"forward_history",[]),now)
    if op=="replay":
        return replay(db,s,kind,cfg,program,r.get("channel"),r.get("days"),now)
    audit.revision("Custom "+kind,cfg,rev)
    rows,explain=preview(db,s,kind,cfg,program,z,now)
    actions=choose(db,s,kind,cfg,rows,now,jobs)
    audit.custom_end(actions)
    ready=not blocked and not any(k.startswith("warning") for k in s.info) and bool(m.sync and m.sync(s.info))
    terms=[node,kind,rev,cfg,actions]
    digest=hashlib.sha256(json.dumps(terms,sort_keys=True).encode()).hexdigest()
    if op=="preview":
        return dict(rows=rows,explain=explain,actions=actions,ready=ready,token=digest,at=now)
    if not tick:
        need(cfg==z["library"].get(name) and cfg["scope"] and r.get("confirm") is True
             and r.get("token")==digest and type(r.get("at")) is int and 0<=now-r["at"]<=180,
             "Save and preview the current strategy again.")
        z.update(current=name,revision=rev+1,errors=0)
    require_free(db,node,kind)
    if tick and not ready:
        return {}
    need(ready,"Wait for synchronization and pending actions.")
    interval=cfg["hours"]*3600
    if op=="enable":
        need(sum("trace" in row for row in rows)>=(1 if kind=="fees" else 2),"Too few valid channels.")
        z.update(enabled=True,due=now+interval)
        with db:
            db.execute("BEGIN IMMEDIATE")
            need(state(db,node,kind)["revision"]==rev,"Strategy paused.")
            record(db,node,kind,now,z,"Enabled")
            persist(db,node,kind,z)
        return status(db,node,kind)
    if op=="run":
        need(actions,"No eligible changes.")
    if z["queue"]:
        approved=z["queue"].pop(0)
        if now>z["expires"] or approved not in actions:
            actions=[]
            z["queue"]=[]
            message="Batch expired or terms changed"
        else:
            actions=[approved]
    else:
        z["queue"]=actions[1:]
        z["expires"]=now+3600
        z["anchor"]=z["due"] or now
        message="No eligible action"
    z["due"]=now+20 if z["queue"] else (now+interval if z["enabled"] else None)
    job=None
    if actions:
        args=actions[0]
        try:
            plan=core.plan(s,args,jobs,True)
            ids=args["ids"] if kind=="fees" else [args["source"],args["dest"]]
            if kind=="rebalance":
                need(plan["moves"][0]["amount"]==args["sat"]*1000,"No full route within limits.")
            job=dict(id=secrets.token_hex(16),node=node,kind=args["kind"],status="pending",
                     created=now,started=now,phase="prepared",message="Custom "+kind+" running.",
                     custom_revision=z["revision"],args=args,plan=plan,count=1,done=0,fee=0,costs={},details=[])
            if kind=="rebalance":
                job["custom_balances"]={k:s.channels[k]["owned"] for k in ids}
            z["checked"].update({k:now for k in ids})
            message=" → ".join(s.channels[k]["scid"] for k in ids)
            if kind=="fees":
                message+=f' · {args["base"]} msat / {args["ppm"]} ppm'
            else:
                message+=f' · {args["sat"]} sat'
        except ValueError as exc:
            message=str(exc)[:160]
    # Commit the reservation and remove the action before any native operation.
    with db:
        db.execute("BEGIN IMMEDIATE")
        need(state(db,node,kind)["revision"]==rev,"Strategy paused.")
        if job:
            db.execute("INSERT INTO jobs VALUES (?,?)",(job["id"],json.dumps(job)))
        record(db,node,kind,now,z,message,job)
        persist(db,node,kind,z)
    failed=not job and (bool(actions) or any(row.get("invalid") for row in rows))
    if job:
        m.prior,m.wait_left,m.deadline=[],20,time.monotonic()+60
        result=m.dispatch(job,s,[],True,jobs)
        failed=result["status"]!="settled"
    with db:
        db.execute("BEGIN IMMEDIATE")
        if state(db,node,kind)["revision"]==z["revision"]:
            end=int(time.time())
            z["errors"]=z["errors"]+1 if failed else 0
            if failed:
                z["queue"]=[]
            if z["errors"]>=3 or (job and result["status"]=="pending"):
                z.update(enabled=False,queue=[])
                record(db,node,kind,end,z,"Paused for review")
            if not z["queue"]:
                due=end+interval if cfg["clock"]=="sequential" else end+interval-(end-z["anchor"])%interval
                z["due"]=due if z["enabled"] else None
            persist(db,node,kind,z)
    return {} if tick else status(db,node,kind)


def capture(db,s,now):
    """Keep actual saved-policy inputs for later replay without backfilling invented observations."""
    schema(db)
    cfg=dict(defaults("fees"),scope="all")
    rows,_=preview(db,s,"fees",cfg,validate(cfg,"fees"),state(db,s.owner,"fees"),now)
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS strategy_samples(node TEXT,channel TEXT,hour INTEGER,
            at INTEGER,inputs TEXT,PRIMARY KEY(node,channel,hour))""")
        db.execute("DELETE FROM strategy_samples WHERE at<?",(now-180*DAY,))
        db.execute("DELETE FROM strategy_log WHERE at<?",(now-180*DAY,))
        db.executemany("INSERT OR IGNORE INTO strategy_samples VALUES(?,?,?,?,?)",
                       [(s.owner,r["id"],now//3600,now,json.dumps(r["inputs"])) for r in rows])
