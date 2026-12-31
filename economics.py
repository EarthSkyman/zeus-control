"""Local economic observations and shadow forecasts. No node write interface."""
import decision_trace as audit
from bisect import bisect_right
from collections import Counter, defaultdict
from copy import copy
from datetime import datetime, timedelta
from fractions import Fraction
from hashlib import sha256
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import json
import time

from graph import quote, Routing
from native import MAX_INT, MAX_MINUTES, MAX_POLICY, MAX_SAT, need, number

DAY = 86400
KEEP = 180 * DAY
# Default, minimum, maximum. Monetary inputs are sat, internal amounts are msat.
FIELDS = dict(interval=(60, 1, MAX_MINUTES), days=(30, 1, MAX_INT), horizon=(7, 1, MAX_INT),
              evidence=(5, 1, MAX_INT), reserve=(15, 0, 100), roi=(50, 0, MAX_INT),
              minimum=(10000, 1, MAX_SAT), maximum=(100000, 1, MAX_SAT),
              ppm=(250, 0, MAX_INT), fee=(10, 0, MAX_SAT), daily=(100, 0, MAX_SAT),
              weekly=(500, 0, MAX_SAT), cooldown=(6, 0, MAX_INT))
DEFAULTS = {k: v[0] for k, v in FIELDS.items()}


def validate(values):
    need(type(values) is dict and values.keys() == FIELDS.keys(), "Reload the economic settings.")
    for key, (_, lo, hi) in FIELDS.items():
        number(values[key], lo, hi)
    need(values["minimum"] <= values["maximum"], "Minimum exceeds maximum payment.")
    return values


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS economic_settings(
        node TEXT PRIMARY KEY, rev INTEGER, enabled INTEGER, options TEXT, due INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS economic_events(
        node TEXT, ref TEXT, at INTEGER, incoming TEXT, outgoing TEXT, volume INTEGER,
        fee INTEGER, PRIMARY KEY(node,ref))""")
    db.execute("CREATE INDEX IF NOT EXISTS economic_time ON economic_events(node,at)")
    db.execute("""CREATE TABLE IF NOT EXISTS economic_samples(
        node TEXT, bucket INTEGER, at INTEGER, balances TEXT, PRIMARY KEY(node,bucket))""")
    db.execute("""CREATE TABLE IF NOT EXISTS economic_runs(
        node TEXT, at INTEGER, report TEXT, PRIMARY KEY(node,at))""")


# Existing 0/1 rows retain their original off/simulation meaning.
MODES = ("off", "simulation", "automatic")


def settings(db, node):
    row = db.execute("SELECT rev, enabled, options, due FROM economic_settings WHERE node=?", (node,)).fetchone()
    rev, enabled, options, due = row or (0, 0, json.dumps(DEFAULTS), None)
    need(enabled in (0, 1, 2), "Unknown Advanced mode.")
    return dict(revision=rev, mode=MODES[enabled], enabled=bool(enabled), options=json.loads(options), due=due)


def dashboard(db, node, now):
    schema(db)
    out = settings(db, node)
    out["payments"] = [dict(at=at, status=status, moved=moved or 0, fee=fee or 0)
        for at,status,moved,fee in db.execute("""SELECT json_extract(body,'$.created'),
            json_extract(body,'$.status'),json_extract(body,'$.moved'),json_extract(body,'$.fee')
            FROM jobs WHERE json_extract(body,'$.node')=? AND json_extract(body,'$.advanced_revision') IS NOT NULL
            AND json_extract(body,'$.created')>=? ORDER BY rowid DESC LIMIT 30""", (node,now-KEEP))]
    out.update(defaults=DEFAULTS, bounds=FIELDS, history=[], latest=None, node=node)
    for at, body in db.execute("""SELECT at, report FROM economic_runs WHERE node=? AND at>=?
                                ORDER BY at DESC LIMIT 30""", (node, now-KEEP)):
        report = json.loads(body)
        if out["latest"] is None:
            out["latest"] = report
        out["history"].append(dict(at=at, **report["summary"]))
    return out


def live_traffic(db,snapshot,jobs,now):
    """Bounded, read-only overlap for visible map refreshes. Never return payment identifiers."""
    node = snapshot.owner
    policy = (data_filter(db,node) if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='data_exclusions'").fetchone()
        else dict(revision=0,peers=[]))
    blocked = set(policy["peers"])
    excluded = {c.get("scid") for c in snapshot.channels.values() if c.get("peer") in blocked}
    if blocked:
        excluded.update(scid for scid,peer in db.execute(
            "SELECT scid,peer FROM data_channels WHERE node=?",(node,)) if peer in blocked)
    events = {}

    def add(key,at,path,amount,forward,hops=None):
        if (len(path)<2 or not all(path) or excluded.intersection(path)
                or type(amount) is not int or amount<=0):
            return
        ref = sha256(json.dumps(key).encode()).hexdigest()[:32]
        events[ref] = dict(ref=ref,at=at,path=path,amount=amount,forward=forward,hops=hops)

    for f in snapshot.forward_history:
        if f.get("status")!="settled":
            continue
        stamp = f.get("resolved_time") or f.get("received_time")
        try:
            at = float(stamp)
        except (ValueError,TypeError,OverflowError):
            continue
        if now-3600<=at<=now+1:
            path = [f.get("in_channel"),f.get("out_channel")]
            add(["forward",path,f.get("in_htlc_id"),stamp,f.get("out_msat"),f.get("fee_msat")],
                at,path,f.get("out_msat"),True)
    for job in jobs:
        if (job.get("node")!=node or job.get("kind") not in ("balance","shift")
                or job.get("status")=="review"):
            continue
        for i,part in enumerate(job.get("attempts",())):
            at = part.get("at") or job.get("started") or job.get("created")
            if part.get("result")!="settled" or not at or not now-3600<=at<=now+1:
                continue
            route = part.get("route") or []
            if not any(h.get("id") in blocked for h in route):
                add(["rebalance",job["id"],i],at,[h.get("channel") for h in route],
                    part.get("amount"),False,[[h.get("id")] for h in route])
    return dict(revision=policy["revision"],rows=sorted(events.values(),key=lambda r:r["at"])[-500:])


def record_forwards(db, node, forwards, now):
    """Deduplicate recurring snapshots without retaining raw RPCs."""
    rows, skipped = [], 0
    for f in forwards:
        if f.get("status") != "settled":
            continue
        stamp = f.get("received_time") or f.get("resolved_time")
        incoming, outgoing = f.get("in_channel"), f.get("out_channel")
        amount, fee = f.get("out_msat"), f.get("fee_msat")
        if not (stamp and incoming and outgoing and type(amount) is int and amount > 0
                and type(fee) is int and fee >= 0):
            skipped += 1
            continue
        try:
            at = int(float(stamp))
        except (ValueError, TypeError, OverflowError):
            skipped += 1
            continue
        if not now-KEEP <= at <= now:
            continue
        key = (incoming, f.get("in_htlc_id"), str(stamp), outgoing, amount, fee)
        ref = sha256(json.dumps(key).encode()).hexdigest()
        rows.append((node, ref, at, incoming, outgoing, amount, fee))
    db.executemany("INSERT OR IGNORE INTO economic_events VALUES (?,?,?,?,?,?,?)", rows)
    return skipped


def observed(db, node, now, days):
    flows = defaultdict(Counter)
    periods = [dict(days=d, volume=0, revenue=0, fees=0, payments=0) for d in sorted({1, 7, 30, days})]
    for at, src, dst, volume, fee in db.execute("""SELECT at,incoming,outgoing,volume,fee
            FROM economic_events WHERE node=? AND at BETWEEN ? AND ?""", (node, max(0, now-max(days,30)*DAY), now)):
        for period in periods:
            if at >= now-period["days"]*DAY:
                period["volume"] += volume
                period["revenue"] += fee
                period["payments"] += 1
        if at >= now-days*DAY:
            flows[src]["incoming"] += volume + fee
            flows[dst].update(outgoing=volume, revenue=fee, samples=1)
    return flows, periods


def costs(rows, flows, periods, now, days):
    """Assign confirmed Zeus circular fees to the replenished endpoint once."""
    recent = []
    for job in rows:
        for attempt in job.get("attempts", []):
            at = attempt.get("at", 0)
            if not now-max(days,30)*DAY <= at <= now or not attempt.get("route"):
                continue
            if attempt.get("result") not in ("settled", "failed"):
                continue
            if now-at < 1800 and at <= now < attempt.get("expires", 0):
                recent.append(attempt)
            sender, receiver = (attempt["route"][i]["channel"] for i in (0,-1))
            settled = attempt["result"] == "settled"
            if settled:
                for period in periods:
                    if at >= now-period["days"]*DAY:
                        period["fees"] += attempt["fee"]
            if at >= now-days*DAY:
                flows[receiver]["attempts"] += 1
                if settled:
                    flows[receiver].update(paid=attempt["fee"], successes=1, refilled=attempt["amount"])
            if settled:
                for key in (sender, receiver):
                    flows[key]["last"] = max(at, flows[key]["last"])
    return recent


def channel_model(c, f, cfg, now, reason=None):
    """Shrink net depletion towards zero when evidence is sparse."""
    capacity, owned = c.get("capacity") or 0, c.get("owned") or 0
    count, revenue = f["samples"], f["revenue"]
    flow = f["outgoing"] - f["incoming"]
    demand = depletion(f, cfg)
    policy = c.get("policy") or {}
    price = policy.get("ppm", 0) + policy.get("base", 0)*count*1000000//max(1,f["outgoing"])
    rate = min(price, revenue*1000000//max(1,f["outgoing"]))
    reserve = capacity * cfg["reserve"] // 100
    spend = c.get("spend") or 0
    shortage = max(0, demand-spend)
    spare = max(0, min(spend-demand, owned-reserve))
    request = min(shortage, max(0, capacity-reserve-owned), c.get("receive") or 0)
    if not reason and (not capacity or not c.get("scid") or c.get("owned") is None or c.get("htlcs")):
        reason = "Incomplete balance or pending HTLC"
    if not reason and f["last"] and now-f["last"] < cfg["cooldown"]*3600:
        reason = "Cooling down"
    role = ("Quiet" if not f["outgoing"] and not f["incoming"] else
            "Two-way" if abs(flow)*4 <= f["incoming"]+f["outgoing"] else
            "Outbound" if flow > 0 else "Inbound")
    return dict(id=c["id"], scid=c.get("scid"), role=role, count=count, incoming=f["incoming"],
                outgoing=f["outgoing"], revenue=revenue, paid=f["paid"], attempts=f["attempts"],
                successes=f["successes"], refilled=f["refilled"], rate=rate, demand=demand,
                spend=spend, shortage=shortage, spare=0 if reason else spare,
                request=0 if reason else request, reason=reason,
                target=min(capacity-reserve, max(reserve, demand+max(0,owned-spend))),
                capacity=capacity, owned=owned)


def evaluate(models, cfg, remaining, find_route):
    """Compare disjoint opportunities with holding current liquidity."""
    floor = cfg["minimum"]*1000
    sources = sorted((m for m in models if m["spare"] >= floor),
                     key=lambda m: (m["rate"], -m["spare"], m["id"]))
    targets = sorted((m for m in models if m["request"] >= floor and m["rate"]),
                     key=lambda m: (-m["rate"]*m["request"], m["id"]))
    audit.advanced_start(models,cfg,remaining)
    offers, rejected = [], Counter()
    seen, used = 0, set()
    for b in targets:
        if b["id"] in used:
            continue
        best = None
        for a in sources:
            if a["id"] in used or a["id"] == b["id"]:
                continue
            if seen >= 32:
                break
            seen += 1
            size = min(a["spare"], b["request"], cfg["maximum"]*1000)
            budget = min(remaining, cfg["fee"]*1000)
            try:
                move = find_route(a, b, size, budget)
            except ValueError as exc:
                audit.record_pair(a["id"],b["id"],a["spare"],size,budget,None,None,exc)
                rejected[str(exc)[:120]] += 1
                continue
            audit.pair(a["id"],b["id"],a["spare"],size,budget,move,"quoted")
            amount, fee = move["amount"], move["fee"]
            if not (floor <= amount <= size and 0 <= fee <= budget and amount+fee <= a["spare"]
                    and fee*1000000 <= amount*cfg["ppm"]):
                audit.advanced_reason("Outside hard limits")
                rejected["Outside hard limits"] += 1
                continue
            gross = amount*b["rate"]//1000000
            opportunity = ((amount+fee)*a["rate"]+999999)//1000000
            net = gross-opportunity-fee
            if net <= 0 or net*100 < cfg["roi"]*fee:
                audit.advanced_reason("Insufficient estimated return")
                rejected["Insufficient estimated return"] += 1
                continue
            offer = dict(source=a["id"], dest=b["id"], amount=amount, fee=fee, gross=gross,
                         opportunity=opportunity, net=net, path=[h["channel"] for h in move["route"]])
            if not best or net > best["net"]:
                best = offer
        if best:
            offers.append(best)
            remaining -= best["fee"]
            used.update((best["source"],best["dest"]))
        if seen >= 32 or len(offers) >= 5:
            break
    if not sources:
        rejected["No donor above the reserve and demand forecast"] += 1
    if not targets:
        rejected["No priced shortage above the minimum"] += 1
    ordered=sorted(offers,key=lambda x:-x["net"])
    audit.advanced_end(ordered,sources,targets)
    return ordered, dict(rejected), seen


def replay(db, node, cfg, now):
    """Walk forward through non-overlapping test periods without using future traffic."""
    horizon, window = cfg["horizon"]*DAY, cfg["days"]*DAY
    start = now-KEEP
    rows = db.execute("""SELECT at,incoming,outgoing,volume,fee FROM economic_events
                         WHERE node=? AND at>=? AND at<? ORDER BY at""", (node,start,now)).fetchall()
    result = dict(windows=0, samples=0, error=0, baseline=0, first=rows[0][0] if rows else None)
    if not rows:
        return result
    for i in range(1,13):
        split = now-i*horizon
        if split-window < rows[0][0]:
            break
        past, future = defaultdict(Counter), Counter()
        for at, src, dst, volume, fee in rows:
            if at < split-window:
                continue
            if at >= split+horizon:
                break
            if at < split:
                past[src]["incoming"] += volume+fee
                past[dst].update(outgoing=volume, samples=1)
            else:
                future[src] -= volume+fee
                future[dst] += volume
        # Limit the universe to channels observed before the split.
        if past:
            result["windows"] += 1
        for key, f in past.items():
            prediction = depletion(f, cfg)
            actual = max(0, future[key])
            result["samples"] += 1
            result["error"] += abs(prediction-actual)
            result["baseline"] += actual
    return result


def depletion(f, cfg):
    confidence = min(f["samples"], cfg["evidence"])
    net = max(0, f["outgoing"]-f["incoming"])
    return net * cfg["horizon"] * confidence // (cfg["days"] * cfg["evidence"])


def simulate(db, snapshot, cfg, now, eligibility):
    node = snapshot.owner
    skipped = record_forwards(db, node, snapshot.forward_history, now)
    flows, periods = observed(db, node, now, cfg["days"])
    rows = (json.loads(row[0]) for row in db.execute("""SELECT body FROM jobs
        WHERE json_extract(body,'$.node')=? AND json_extract(body,'$.kind') IN ('shift','balance')
        AND json_extract(body,'$.status')!='review'""", (node,)))
    recent = costs(rows, flows, periods, now, cfg["days"])
    paid = {x["days"]:x["fees"] for x in periods}
    # Reserve outstanding quoted fees without reporting them as settled.
    reserved = db.execute("""SELECT COALESCE(SUM(json_extract(body,'$.attempts[#-1].fee')),0)
        FROM jobs WHERE json_extract(body,'$.node')=? AND json_extract(body,'$.status')='pending'
        AND json_extract(body,'$.kind') IN ('shift','balance')
        AND json_extract(body,'$.attempts[#-1].result')='prepared'""", (node,)).fetchone()[0]
    remaining = max(0, min(cfg["daily"]*1000-paid[1], cfg["weekly"]*1000-paid[7])-reserved)
    models = [channel_model(c, flows[c.get("scid")], cfg, now, eligibility(snapshot,k,False,True))
              for k,c in snapshot.channels.items() if not c.get("closure")]
    policy = Routing(sorted(recent,key=lambda x:x["at"]))

    def find(a,b,size,budget):
        return quote((node,snapshot.channels,snapshot.edges), a["id"], b["id"], a["spare"],
                     size, snapshot.excluded, budget, cfg["minimum"]*1000, policy, cfg["ppm"])

    audit.advanced_inputs(models,cfg,paid,reserved,remaining)
    offers, rejects, checked = evaluate(models, cfg, remaining, find)
    summary = dict(count=len(offers), volume=sum(x["amount"] for x in offers),
                   cost=sum(x["fee"] for x in offers), net=sum(x["net"] for x in offers))
    return dict(at=now, options=cfg, periods=periods, replay=replay(db,node,cfg,now),
                channels=models, offers=offers, summary=summary,
                rejects=rejects, checked=checked, remaining=remaining, skipped=skipped)


def prune(db, now):
    db.execute("DELETE FROM economic_events WHERE at<?", (now-KEEP,))
    db.execute("DELETE FROM economic_runs WHERE at<?", (now-KEEP,))
    db.execute("DELETE FROM economic_samples WHERE at<?", (now-KEEP,))


def save_run(db, report, node):
    # Store only one compact balance and forecast sample per channel per hour.
    balances = {c["scid"]:[c["owned"], c["capacity"], c["spend"], c["demand"], c["rate"]]
                for c in report["channels"] if c["scid"]}
    db.execute("INSERT OR REPLACE INTO economic_samples VALUES (?,?,?,?)",
               (node,report["at"]//3600,report["at"],json.dumps(balances)))
    # Keep one full current profile and compact forecasts for retrospective comparison.
    db.execute("""UPDATE economic_runs SET report=json_remove(report,'$.channels')
        WHERE node=? AND at=(SELECT max(at) FROM economic_runs WHERE node=?)""", (node,node))
    db.execute("INSERT OR REPLACE INTO economic_runs VALUES (?,?,?)",
               (node,report["at"],json.dumps(report)))
    prune(db, report["at"])


def command(db, snapshot, request, eligibility):
    node, now = snapshot.owner, int(time.time())
    need(request.get("node")==node, "Node changed. Refresh first.")
    schema(db)
    with db:
        if request["action"] == "economic_save":
            db.execute("BEGIN IMMEDIATE")
        cfg = settings(db,node)
        need(number(request.get("revision"))==cfg["revision"], "Settings changed. Reload first.")
        if request["action"] == "economic_save":
            options = validate(request.get("options"))
            mode = request.get("mode")
            if "mode" not in request and type(request.get("enabled")) is bool:
                mode = MODES[int(request["enabled"])]
            need(mode in MODES, "Invalid Advanced mode.")
            if mode == "automatic":
                need(request.get("authorize_payments") is True, "Confirm recurring Advanced payments.")
            enabled = MODES.index(mode)
            db.execute("INSERT OR REPLACE INTO economic_settings VALUES (?,?,?,?,?)",
                       (node,cfg["revision"]+1,int(enabled),json.dumps(options),now if enabled else None))
        else:
            audit.revision("Advanced simulation",cfg["options"],cfg["revision"])
            report = simulate(db,snapshot,cfg["options"],now,eligibility)
            save_run(db,report,node)
        return dashboard(db,node,now)


def schedule_scope(s):
    # Keep the original snapshot intact for receipt verification. Exclude
    # unhealthy endpoints and pending peers from route selection as well.
    scoped = copy(s)
    scoped.excluded = set(s.excluded)
    for key, c in s.channels.items():
        if c.get("state") in ("CHANNELD_AWAITING_LOCKIN", "DUALOPEND_AWAITING_LOCKIN", "CHANNELD_AWAITING_SPLICE"):
            scoped.excluded.add(c["peer"])
        if (not c.get("usable") or c.get("confirmed") is not True or c.get("closure")
                or c.get("state") != "CHANNELD_NORMAL" or c.get("online") is not True
                or c.get("inflight")):
            scoped.excluded.add(key)
    return scoped

# At most two outstanding transfers before starting another automated run.
MAX_ISOLATED = 3


def schedule_context(db, owner, factory, now, forecast=False):
    """Check both schedules under writer.lock before claiming a due interval."""
    if db.execute("""SELECT 1 FROM jobs WHERE json_type(body,'$.queue')='object'
        OR (json_extract(body,'$.status')='review' AND json_extract(body,'$.created')>?)
        LIMIT 1""", (now-180,)).fetchone():
        return
    pending = [json.loads(row[0]) for row in db.execute(
        "SELECT body FROM jobs WHERE json_extract(body,'$.status')='pending'")]
    if pending:
        if any(j.get("kind") not in ("open", "balance", "shift") or j.get("node") != owner for j in pending):
            return
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='safety'").fetchone() or not db.execute(
                "SELECT 1 FROM safety WHERE node=? AND enabled=0", (owner,)).fetchone():
            return
    manager = factory()
    manager.db = db
    snapshot = None
    if pending or forecast:
        snapshot = manager.snapshot()
        need(snapshot.owner == owner, "Node changed.")
        if pending:
            sends = [j for j in pending if j["kind"] != "open"]
            if len(sends) >= MAX_ISOLATED or not all(manager.isolated(j, snapshot) for j in sends):
                return
            pending = [j for j in pending if j["kind"] == "open"]
            if (not manager.sync or any(k.startswith("warning") for k in snapshot.info)
                    or not manager.sync(snapshot.info)
                    or not all(manager.activation_verified(j, snapshot) for j in pending)):
                return
            snapshot = schedule_scope(snapshot)
    return manager, snapshot


def tick(db, owner, factory, eligibility, execute):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='economic_settings'").fetchone():
        return
    now = int(time.time())
    cfg = settings(db,owner)
    if not cfg["enabled"] or now < cfg["due"]:
        if db.execute("SELECT 1 FROM economic_runs WHERE node=? AND at<? LIMIT 1", (owner,now-KEEP)).fetchone() or db.execute(
                "SELECT 1 FROM economic_events WHERE node=? AND at<? LIMIT 1", (owner,now-KEEP)).fetchone():
            with db:
                prune(db, now)
        return
    audit.revision("Advanced simulation",cfg["options"],cfg["revision"])
    context = schedule_context(db, owner, factory, now, forecast=True)
    if not context:
        audit.stop_reason("schedule context unavailable")
        return
    manager, snapshot = context
    with db:
        options = validate(cfg["options"])
        report = simulate(db,snapshot,options,now,eligibility)
        save_run(db,report,owner)
        # Claim before dispatch. A crash must never immediately replay the same offer.
        claimed = db.execute("UPDATE economic_settings SET due=? WHERE node=? AND rev=? AND due=?",
                             (int(time.time())+options["interval"]*60,owner,cfg["revision"],cfg["due"])).rowcount
    if claimed and cfg["mode"] == "automatic" and report["offers"]:
        selection = dict(report["offers"][0], node=owner, revision=cfg["revision"])
        try:
            return manager.command(dict(action=execute, selection=selection))
        finally:
            with db:
                db.execute("UPDATE economic_settings SET due=? WHERE node=? AND rev=?",
                           (int(time.time())+options["interval"]*60,owner,cfg["revision"]))


def scenarios(cfg):
    """Fixed synthetic traffic, same scoring and caps, no node identifiers or graph."""
    answers = []
    for name, count, inbound, price, route, donor in (
        ("Busy outbound hub", 200, 0, 500, 60, 10),
        ("One observed forward", 1, 0, 500, 60, 10),
        ("Organic replenishment", 200, 4900000, 500, 60, 10),
        ("Expensive route", 200, 0, 500, 600, 10),
        ("Valuable donor", 200, 0, 500, 60, 550)):
        def model(key, owned, rate, volume, incoming, samples):
            c = dict(id=key, scid=key, owned=owned*1000, capacity=1000000000,
                     spend=owned*1000, receive=(1000000-owned)*1000, policy=dict(ppm=rate))
            f = Counter(outgoing=volume*1000, incoming=incoming*1000, samples=samples,
                        revenue=volume*rate//1000)
            return channel_model(c, f, cfg, 0)

        a = model("A",900000,donor,100000,100000,10)
        b = model("B",100000,price,500000 if count == 1 else 5000000,inbound,count)
        def synthetic(src,dst,size,budget):
            q = size//1000*1000
            return dict(amount=q, fee=(q*route+999999)//1000000, route=[])
        offers, reasons, _ = evaluate([a,b],cfg,min(cfg["daily"],cfg["weekly"])*1000,synthetic)
        answers.append(dict(name=name, demand=b["demand"], route=route, donor=donor, count=count,
                            incoming=inbound*1000, net=offers[0]["net"] if offers else 0,
                            reason=next(iter(reasons),"Positive estimated return")))
    return answers


def review_args(db, snapshot, selection, eligibility):
    """Refresh a real recommendation before entering normal operator review."""
    node = snapshot.owner
    schema(db)
    cfg = settings(db, node)
    need(selection.get("node") == node and number(selection.get("revision")) == cfg["revision"],
         "Economic settings changed. Simulate again.")
    with db:
        fresh = simulate(db, snapshot, cfg["options"], int(time.time()), eligibility)
    for offer in fresh["offers"]:
        if all(selection.get(k) == offer[k] for k in ("source", "dest", "amount", "fee")):
            sat = offer["amount"] // 1000
            return dict(kind="shift", adaptive=True, source=offer["source"], dest=offer["dest"],
                        sat=sat, minimum=sat, rounds=1, maxfee=offer["fee"], channel_limit=offer["fee"],
                        max_ppm=cfg["options"]["ppm"], seconds=90, memory=30)
    raise ValueError("Recommendation changed. Simulate again before review.")


def market_metrics(counts, rates):
    """Rates use total volumes. Distribution samples are individual settled parts."""
    forwarded, moved = counts["forwarded"], counts["moved"]
    earned, fees = counts["earned"], counts["fees"]
    real = earned * 1000000 / forwarded if forwarded else None
    cost = fees * 1000000 / moved if moved else None
    ordered = sorted(rates)
    n = len(ordered)
    attempts = n + counts["failed"]
    return dict(forwarded=forwarded, earned=earned, forwards=counts["forwards"],
                moved=moved, fees=fees, failed=counts["failed"], samples=n,
                success=100*n/attempts if attempts else None,
                real=real, cost=cost, net=real-cost if forwarded and moved else None,
                median=(ordered[(n-1)//2]+ordered[n//2])/2 if n else None,
                p90=ordered[(9*n-1)//10] if n else None)


def market_statistics(db, snapshot, request, now):
    """Combine the indexed forward history with the canonical payment journal exactly once."""
    node = snapshot.owner
    days, mode = request.get("days"), request.get("mode")
    need(request.get("node") == node, "Node changed. Refresh first.")
    need(type(days) is int and days in (1,7,30,90,180)
         and mode in ("all","manual","simple","advanced"), "Invalid statistics filter.")
    start = now-days*DAY
    schema(db)
    with db:
        skipped = record_forwards(db,node,snapshot.forward_history,now)
        db.execute("DELETE FROM economic_events WHERE node=? AND at<?", (node,now-KEEP))
    counts, rates, approximate, unknown = settled_activity(db,node,start,now,mode)
    channels = [dict(scid=k, **market_metrics(v,rates[k])) for k,v in counts.items() if k]
    series = fee_series(db,node,request.get("channel",""),start,now)
    archived = db.execute("SELECT channel, scid FROM fee_catalog WHERE node=? AND seen>=?",
                          (node,start)).fetchall()
    return dict(total=market_metrics(counts[None],rates[None]), channels=channels,
                market=fee_market(snapshot, custom_sizes(db,node)),
                networkSeries=fee_series(db,node,"@network",start,now),
                series=series, archived=archived,
                approximate=approximate, unknown=unknown, skipped=skipped, at=now)


def rebalance_runs(db,node):
    # Current jobs retain submitted attempts beyond the seven-day Simple log.
    # Read only the fields needed here. Never expose labels, hashes or invoices.
    return db.execute("""SELECT coalesce(json_extract(body,'$.started'),json_extract(body,'$.created')),
        CASE WHEN json_type(body,'$.controller')='object' THEN 'Legacy automation'
             WHEN json_extract(body,'$.custom_revision') IS NOT NULL THEN 'custom'
             WHEN json_extract(body,'$.schedule_revision') IS NOT NULL THEN 'simple'
             WHEN json_extract(body,'$.advanced_revision') IS NOT NULL
               OR json_type(body,'$.economic')='object' THEN 'advanced' ELSE 'manual' END,
        json_extract(body,'$.attempts') FROM jobs WHERE json_extract(body,'$.node')=?
        AND json_extract(body,'$.kind') IN ('shift','balance')
        AND json_extract(body,'$.status')!='review' AND json_type(body,'$.attempts')='array'""", (node,))


def data_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS data_exclusions(
        node TEXT PRIMARY KEY, revision INTEGER NOT NULL, peers TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS data_channels(
        node TEXT, scid TEXT, peer TEXT, alias TEXT, seen INTEGER, PRIMARY KEY(node,scid))""")
    db.execute("""CREATE TABLE IF NOT EXISTS data_map_index(
        node TEXT, at INTEGER, PRIMARY KEY(node,at)) WITHOUT ROWID""")


def data_filter(db,node):
    row = db.execute("SELECT revision,peers FROM data_exclusions WHERE node=?",(node,)).fetchone()
    return dict(revision=row[0],peers=json.loads(row[1])) if row else dict(revision=0,peers=[])


def save_data_filter(db,node,request):
    import re
    need(request.get("node")==node,"Node changed. Refresh first.")
    peers = request.get("peers")
    need(type(peers) is list and all(type(p) is str and p!=node and
         re.fullmatch(r"0[23][a-f0-9]{64}",p) for p in peers),"Select valid peer public keys.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        rev = data_filter(db,node)["revision"]
        need(type(request.get("revision")) is int and request["revision"]==rev,
             "Data exclusions changed. Reload before saving.")
        db.execute("INSERT OR REPLACE INTO data_exclusions VALUES (?,?,?)",
                   (node,rev+1,json.dumps(sorted(set(peers)))))
        return data_filter(db,node)


def remember_channels(db,node,at,entries):
    db.executemany("""INSERT INTO data_channels VALUES (?,?,?,?,?)
        ON CONFLICT(node,scid) DO UPDATE SET peer=excluded.peer,alias=excluded.alias,seen=excluded.seen
        WHERE excluded.seen>=data_channels.seen""",
        ((node,scid,peer,alias,at) for scid,peer,alias in entries if scid and peer and peer!=node))


def index_data_maps(db,node,now):
    """Recover historical direct channel identities in small batches without retaining graph copies."""
    import zlib
    data_schema(db)
    pending = db.execute("""SELECT at FROM network_maps m WHERE node=? AND at>=?
        AND NOT EXISTS (SELECT 1 FROM data_map_index i WHERE i.node=m.node AND i.at=m.at)
        ORDER BY at DESC LIMIT 24""",(node,now-KEEP)).fetchall()
    batch = []
    for at, in pending:
        entries = []
        try:
            graph = read_map(db,node,at)
            for scid,edge in graph["edges"].items():
                a,b = edge[:2]
                if node in (a,b) and not scid.startswith("local:"):
                    peer = b if a==node else a
                    entries.append((scid,peer,graph["nodes"].get(peer,{}).get("alias")))
        except (ValueError,TypeError,KeyError,AttributeError,zlib.error):
            pass
        batch.append((at,entries))
    with db:
        for at,entries in batch:
            remember_channels(db,node,at,entries)
            db.execute("INSERT OR IGNORE INTO data_map_index VALUES (?,?)",(node,at))
        if pending:
            db.execute("DELETE FROM data_map_index WHERE node=? AND at<?",(node,now-KEEP))
            db.execute("DELETE FROM data_channels WHERE node=? AND seen<?",(node,now-KEEP))


# Sort keys match the visible Data columns. No request values become SQL identifiers.
HISTORY_FIELDS = {
    "forward": ("incoming","outgoing","amount","fee","ppm"),
    "rebalance": ("source","incoming","outgoing","amount","fee","ppm"),
    "failures": ("incoming","outgoing","status"),
    "failed_rebalance": ("source","incoming","outgoing","amount","channel"),
    "prices": ("inbound","outbound","fixedinbound","fixedoutbound","base","own","offers"),
    "network": ("payment","p25","p50","p75","policies"),
    "balances": ("channels","local","capacity","spendable"),
    "forecasts": ("count","volume","cost","net"),
    "maps": ()
}


def history_rows(db,node,kind,start,end,channel,failures):
    if kind=="forward":
        for at,src,dst,value,fee in db.execute("""SELECT at,incoming,outgoing,volume,fee
                FROM economic_events WHERE node=? AND at BETWEEN ? AND ? ORDER BY at DESC,rowid DESC""",
                (node,start,end)):
            yield dict(at=at,path=[src,dst],amount=value,fee=fee)
        return
    if kind=="failures":
        for f in failures:
            if f.get("status") not in ("failed","local_failed"):
                continue
            at = f.get("received_time") or f.get("resolved_time")
            if type(at) in (float,int) and start<=at<=end:
                yield dict(at=at,path=[f.get("in_channel"),f.get("out_channel")],status=f["status"])
        return
    if kind in ("rebalance","failed_rebalance"):
        failed = kind=="failed_rebalance"
        for run_at,source,body in rebalance_runs(db,node):
            for part in json.loads(body):
                at = part.get("at") or run_at
                value,fee = part.get("amount"),part.get("fee")
                if (part.get("result")!=("failed" if failed else "settled") or not at or not start<=at<=end
                        or type(value) is not int or value<=0 or (not failed and (type(fee) is not int or fee<0))):
                    continue
                route = part.get("route") or []
                yield dict(at=at,approximate=not part.get("at"),source=source,
                    path=[h["channel"] for h in route],hops=hop_details(route),amount=value,
                    channel=(part.get("diagnostic") or {}).get("erring_channel") if failed else None,
                    fee=None if failed else fee)
        return
    table,column = {
        "maps":("network_maps","NULL"),
        "balances":("economic_samples","balances"),
        "forecasts":("economic_runs","json_extract(report,'$.summary')"),
        "prices":("fee_history","metrics"),
        "network":("fee_history","metrics")}[kind]
    query = f"SELECT at,{column} FROM {table} WHERE node=? AND at BETWEEN ? AND ?"
    args = [node,start,end]
    if table=="fee_history":
        query += " AND channel=?"
        args.append("@network" if kind=="network" else channel)
    for at,raw in db.execute(query+" ORDER BY at DESC",args):
        values = json.loads(raw) if raw else {}
        if kind=="network":
            for k,v in values.items():
                yield dict(at=at,values={k:v},payment=int(k))
        else:
            yield dict(at=at,values=values)


def history_values(kind,r):
    if kind=="balances":
        balances = list(r["values"].values())
        return dict(channels=len(balances),local=sum(x[0] for x in balances),
                    capacity=sum(x[1] for x in balances),spendable=sum(x[2] for x in balances))
    if kind=="network":
        return dict(next(iter(r["values"].values())),payment=r["payment"])
    if "values" in r:
        return r["values"]
    values = dict(r)
    if r["path"]:
        values.update(incoming=r["path"][0],outgoing=r["path"][-1])
    if r.get("fee") is not None:
        values["ppm"] = r["fee"]*1000000/r["amount"]
    return values


def history_intervals(start, end, days, hours, zone):
    """Local clock boundaries, including the end of the last, partial interval."""
    need(type(zone) is str and 0 < len(zone) <= 128, "Invalid history time zone.")
    try:
        tz = ZoneInfo(zone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Unknown history time zone.") from None
    if hours == 24:
        day = datetime.fromtimestamp(end, tz).date() - timedelta(days=days-1)
        return [int(datetime.combine(day + timedelta(days=i), datetime.min.time(), tz).timestamp())
                for i in range(days+1)]

    # Keep the requested elapsed period. Its first and last bars may be partial.
    local = datetime.fromtimestamp(start, tz)
    cursor = local.replace(hour=(local.hour//hours)*hours, minute=0, second=0, microsecond=0, fold=0)
    if hours == 168:
        cursor -= timedelta(days=cursor.weekday())
    bounds = []
    while not bounds or bounds[-1] <= end:
        # A repeated clock hour has two distinct starts. A skipped hour has none.
        candidates = [int(cursor.timestamp())]
        if hours == 1:
            later = int(cursor.replace(fold=1).timestamp())
            if later > candidates[0]:
                candidates.append(later)
        for at in candidates:
            if bounds and at <= bounds[-1]:
                continue
            if at <= start:
                bounds.clear()
            bounds.append(at)
            if at > end:
                break
        cursor += timedelta(hours=hours)
    return bounds


def transaction_history(db,node,request,now,failures=()):
    """Aggregate before pagination. Keep route and balance details only for the requested page."""
    import heapq
    need(request.get("node")==node, "Node changed. Refresh first.")
    kind = request.get("kind")
    need(type(kind) is str and kind in HISTORY_FIELDS,"Unknown history.")
    page,days = request.get("page",1),request.get("days",180)
    number(page,1,10000000)
    number(days,1,180)
    end = request.get("until",int(now))
    number(end,max(1,int(now)-KEEP+1),int(now))
    start = max(int(now)-KEEP,end-days*DAY)
    cutoff = end
    replay = request.get("replay")
    if replay is not None:
        need(kind in ("forward","rebalance") and type(replay) is list and len(replay)==2, "Invalid replay.")
        first,stop = replay
        number(first,0,2**53-1)
        number(stop,first+1,2**53-1)
        start = max(start,first)
        end = min(end,stop)
    hours = request.get("hours",24)
    need(type(hours) is int and hours in (1,3,6,12,24,168),"Invalid chart interval.")
    step = hours*3600
    starts = None
    count = max(1,(end-start+step-1)//step)
    if replay is None and "timeZone" in request:
        bounds = history_intervals(start, end, days, hours, request["timeZone"])
        starts = bounds[:-1]
        if hours == 24:
            start = max(int(now)-KEEP, starts[0])
        count = len(starts)
    buckets = [{} for _ in range(count)]
    field = request.get("sort","at")
    desc = request.get("desc",True)
    fields = HISTORY_FIELDS[kind]
    need(field in ("at",*fields) and type(desc) is bool,"Invalid history sort.")
    aliases = request.get("aliases",{})
    need(type(aliases) is dict and all(type(v) is str for v in aliases.values()),"Invalid aliases.")
    channel = request.get("channel","")
    need(type(channel) is str and len(channel)<=128 and channel!="@network","Invalid channel.")
    payment = request.get("payment",100000)
    number(payment,1,2**53-1)
    scopes = []
    if kind=="prices":
        scopes = db.execute("SELECT channel,scid FROM fee_catalog WHERE node=? AND seen>=? ORDER BY scid",
                            (node,start)).fetchall()
    filtering = kind in ("forward","rebalance","failures","failed_rebalance")
    policy = data_filter(db,node) if filtering else None
    blocked = set(policy["peers"]) if policy else set()
    excluded_ids,known = set(),{}
    if filtering:
        for scid,peer,alias in db.execute("""SELECT scid,peer,alias FROM data_channels
                WHERE node=? AND seen>=? ORDER BY seen DESC""",(node,now-KEEP)):
            if peer in blocked:
                excluded_ids.add(scid)
            if not known.get(peer):
                known[peer] = alias
    totals = dict(count=0,volume=0,fees=0,hidden=0)
    sizes = set()
    settled = kind in ("forward","rebalance")
    def indexed():
        if start>end:
            return
        for r in history_rows(db,node,kind,start,end,channel,failures):
            if replay and r["at"]>=stop:
                continue
            if blocked and (excluded_ids.intersection(r["path"]) or
                            any(h[0] in blocked for h in r.get("hops",()))):
                totals["hidden"] += 1
                continue
            totals["count"] += 1
            at = r["at"]
            values = history_values(kind,r)
            index = bisect_right(starts,at)-1 if starts else min(len(buckets)-1,int((at-start)//step))
            slot = buckets[index]
            if kind=="network":
                sizes.add(r["payment"])
                # Keep the last observation independently for each payment size.
                slot = slot.setdefault(r["payment"],{})
            if settled:
                totals["volume"] += r["amount"]
                totals["fees"] += r["fee"]
                slot.update(events=slot.get("events",0)+1,amount=slot.get("amount",0)+r["amount"],
                            fee=slot.get("fee",0)+r["fee"])
                slot["ppm"] = slot["fee"]*1000000/slot["amount"]
            elif kind in ("maps","failures","failed_rebalance"):
                slot["events"] = slot.get("events",0)+1
                if kind=="failed_rebalance":
                    slot["amount"] = slot.get("amount",0)+r["amount"]
            elif at>=slot.get("at",-1):
                slot.update({k:values.get(k) for k in fields})
                slot["at"] = at
            value = at if field=="at" else values.get(field)
            if field in ("incoming","outgoing") and value:
                value = aliases.get(value) or value
            if type(value) is str:
                value = value.casefold()
            yield (value is not None if desc else value is None,value,at if desc else -at),r
    size = 250 if replay else 30
    pick = heapq.nlargest if desc else heapq.nsmallest
    selected = pick(page*size,indexed(),key=lambda x:x[0])
    rows = [r for _,r in selected[(page-1)*size:]]
    if sizes:
        if payment not in sizes:
            payment = min(sizes)
        buckets = [b.get(payment,{}) for b in buckets]
    chart = dict(start=start,step=step,points=buckets,payment=payment,sizes=sorted(sizes))
    if starts:
        chart["starts"] = starts
        chart["stop"] = bounds[-1]
    return dict(rows=rows,**totals,exclusions=policy,knownPeers=known,pages=max(1,(totals["count"]+size-1)//size),until=cutoff,
                scopes=scopes,fields=["at",*fields],chart=chart)


def settled_activity(db, node, start, now, mode):
    """Use the same attribution and time window for statistics and the map."""
    counts, rates = defaultdict(Counter), defaultdict(list)
    for scid,n,volume,fee in db.execute("""SELECT outgoing,count(*),sum(volume),sum(fee)
            FROM economic_events WHERE node=? AND at BETWEEN ? AND ? GROUP BY outgoing""",
            (node,start,now)):
        for key in (None,scid):
            counts[key].update(forwarded=volume, earned=fee, forwards=n)
    approximate = unknown = 0
    rows = rebalance_runs(db,node)
    for run_at, source, body in rows:
        if mode != "all" and mode != source:
            continue
        for part in json.loads(body):
            at = part.get("at") or run_at
            if not at or not start <= at <= now:
                continue
            outcome = part.get("result")
            amount, fee = part.get("amount"), part.get("fee")
            if outcome not in ("settled","failed") or (outcome=="settled" and
                    (type(amount) is not int or amount<=0 or type(fee) is not int or fee<0)):
                unknown += 1
                continue
            approximate += int(not part.get("at"))
            path = part.get("route")
            dest = path[-1].get("channel") if path else None
            for key in (None,dest or "Unattributed"):
                if outcome == "failed":
                    counts[key]["failed"] += 1
                else:
                    counts[key].update(moved=amount,fees=fee)
                    rates[key].append(fee*1000000/amount)
    return counts, rates, approximate, unknown


# Each eligible public direction is a separate price observation. Local policies
# are compared against the other directions, never included in the benchmark.
SIZES = (10000, 100000, 1000000)


def quartile(values, q):
    if not values:
        return None
    i, r = divmod((len(values)-1)*q, 4)
    return values[i] if not r else (values[i]*(4-r)+values[i+1]*r)/4


def custom_sizes(db, node):
    # Include the original single slot without rewriting saved preferences on read.
    rows = db.execute("""SELECT sat FROM fee_size WHERE node=?
                         UNION SELECT sat FROM fee_sizes WHERE node=? ORDER BY sat""", (node, node))
    return [row[0] for row in rows]


def set_fee_size(db, node, sat, remove=False):
    need(type(sat) is int and 0 < sat <= 2_100_000_000_000_000, "Invalid payment size.")
    need(type(remove) is bool and sat not in SIZES, "Choose a custom amount.")
    fee_schema(db)
    with db:
        if remove:
            db.execute("DELETE FROM fee_size WHERE node=? AND sat=?", (node, sat))
            db.execute("DELETE FROM fee_sizes WHERE node=? AND sat=?", (node, sat))
        else:
            db.execute("INSERT OR IGNORE INTO fee_sizes VALUES (?,?)", (node, sat))
            need(len(custom_sizes(db, node)) <= 20, "Remove an amount before tracking more than 20 custom sizes.")
    return {}


def fee_rank(value, prices):
    if value is not None and prices:
        return 50 * sum((x < value) + (x <= value) for x in prices) / len(prices)


def effective_rates(policies, sat):
    from graph import charge, fits
    amount = sat * 1000
    return sorted((charge(amount, p)-amount)*1_000_000/amount
                  for p in policies if fits(amount, p))


def fee_summary(incoming, outgoing, sizes):
    result = dict(offers=len(incoming))
    capacity = sum(p["capacity"] for p in incoming)
    for field, prefix in (("ppm", ""), ("base", "fixed")):
        ordered = sorted(incoming, key=lambda p:p[field])
        prices = [p[field] for p in ordered]
        cumulative = 0
        weighted = None
        for p in ordered:
            cumulative += p["capacity"]
            if 2*cumulative >= capacity:
                weighted = p[field]
                break
        for q, key in enumerate(("lower", "inbound", "upper"), 1):
            result[prefix+key] = quartile(prices, q)
        result[prefix+"weighted"] = weighted
        result[prefix+"outbound"] = quartile(sorted(p[field] for p in outgoing), 2)
    for sat in sizes:
        prices = effective_rates(incoming, sat)
        result["effective"+str(sat)] = quartile(prices, 2)
        result["outRate"+str(sat)] = quartile(effective_rates(outgoing, sat), 2)
        result["count"+str(sat)] = len(prices)
        result.update({k+str(sat):v for k,v in competition(incoming,sat).items()})
    return result


def competition(group, sat, own=None):
    """Eligible incoming policies. Weights model capital or probability of covering one HTLC."""
    from graph import charge, fits
    amount = sat * 1000
    offers = []
    for p in group:
        if fits(amount, p):
            cap = p["capacity"]
            price = (charge(amount, p)-amount)*1_000_000/amount
            offers.append((price, cap, (cap-amount)/cap))
    offers.sort()
    result = {"capital":sum(c for _,c,_ in offers)/1000,
              # E[L * 1(L >= amount)] for a uniform directional balance L.
              "liquidity":sum(prob*(cap+amount)/2000 for _,cap,prob in offers)}
    for index, key in ((1,"cap"), (2,"prob")):
        total = sum(o[index] for o in offers)
        rank = None
        if total and own is not None:
            rank = 50*sum(o[index]*((o[0]<own)+(o[0]<=own)) for o in offers)/total
        result[key+"Rank"] = rank
        running = 0
        for q in (25,50,75):
            result[key+str(q)] = None
        if total:
            for offer in offers:
                running += offer[index]
                for q in (25,50,75):
                    if result[key+str(q)] is None and running*100 >= q*total:
                        result[key+str(q)] = offer[0]
    return result


def hybrid_prices(group, sat):
    """Effective ppm and availability-adjusted sqrt capacity. Aggregate influence by source."""
    from math import sqrt
    from graph import fits, charge
    amount = sat*1000
    prices, weights = [], defaultdict(float)
    for p in group:
        cap = p["capacity"]
        if cap <= amount or not fits(amount,p):
            continue
        w = (cap-amount)/sqrt(cap)
        weights[p["source"]] += w
        prices.append(((charge(amount,p)-amount)*1_000_000/amount,w))
    prices.sort()
    effective = sum(weights.values())**2/sum(w*w for w in weights.values()) if weights else 0
    return prices,len(weights),effective


def weighted_price(prices, target):
    if not prices:
        return None
    if target == 0:
        return 0
    if target == 100:
        return prices[-1][0]+1
    threshold = sum(w for _,w in prices)*target/100
    running = 0
    for value,w in prices:
        running += w
        if running >= threshold:
            return value
    return prices[-1][0]


def network_benchmark(snapshot, sizes):
    from graph import policy
    group = [dict(policy(e),capacity=e["amount_msat"],source=e["source"])
             for e in snapshot.edges if e.get("public") and e.get("active")
             and e.get("source") and e.get("destination") and e["amount_msat"]>0]
    result = {}
    for sat in sizes:
        prices,n,eff = hybrid_prices(group,sat)
        rates = effective_rates(group,sat)
        result[str(sat)] = dict(median=quartile(rates,2), policies=len(rates),
            nodes=n, effective=eff, **{"p"+str(q):weighted_price(prices,q) for q in (25,50,75)})
    return result


def fit_prices(points, ceiling, floor=0, low=0, high=1000, above=False):
    """Fit integer policies without enumerating the entire uint32 rate range."""
    from math import ceil, gcd
    terms = [(s,s*t/1000,(1000/(s*(1+t)))**2) for s,t in points]
    total = sum(w for _,_,w in terms)

    def choice(rate):
        residuals = [(desired-s*rate//1000,w) for s,desired,w in terms]
        base = round(sum(x*w for x,w in residuals)/total)
        minimum = low
        if above:
            minimum = max(low,ceil(max(x for x,_ in residuals)-1e-8))
        base = min(high,max(minimum,base))
        return (minimum>high, sum(w*(base-x)**2 for x,w in residuals),base,rate)

    # Beyond this point every size overshoots even at the lowest base.
    stop = max((ceil(desired-low)*1000+s-1)//s for s,desired,_ in terms)
    ceiling = min(ceiling,max(floor,stop))
    if above and not choice(ceiling)[0]:
        # P100 prefers any feasible price over all infeasible prices.
        end = ceiling
        while floor < end:
            mid = (floor+end)//2
            if choice(mid)[0]:
                floor = mid+1
            else:
                end = mid

    # For each residue, variable fees change by whole msat per step.
    # The least squared loss over integer bases is then discrete convex:
    # rounding a midpoint base costs at most the half-step loss on each
    # integer fee. Search adjacent steps and preserve the original tie-break.
    period = 1000//gcd(1000,*(s for s,_,_ in terms))
    best = None
    for start in range(floor,min(floor+period,ceiling+1)):
        left, right = 0, (ceiling-start)//period
        while left < right:
            mid = (left+right)//2
            rate = start+mid*period
            if choice(rate) <= choice(rate+period):
                right = mid
            else:
                left = mid+1
        candidate = choice(start+left*period)
        if best is None or candidate < best:
            best = candidate
    return best[2:]


def fee_allowance(policy,settings):
    return {k:max(settings[k+"Step"],policy[k]*settings["stepPercent"]//100)
            for k in ("base","ppm")}


def fee_sizes(capacity, model=3):
    """Integer sat amounts from capacity in msat. A tiny channel can round sizes together."""
    fractions = (1, 10, 100) if model == 3 else (1, 5, 10, 50, 100, 250, 500, 750, 900)
    return tuple(dict.fromkeys(capacity * f // 1_000_000 for f in fractions))


def liquidity_weight(outbound, settings, band):
    """Signed power curve, +1 at the low threshold and -1 at the high threshold."""
    lower, upper = band
    z = max(-1, min(1, (lower + upper - 2 * outbound) / (upper - lower)))
    magnitude = abs(z) ** settings["steepness"]
    return magnitude if z > 0 else -magnitude


def adjusted_percentile(outbound, settings, band):
    center = settings["target"]
    if not settings["progressive"] or not settings["deviation"]:
        return center
    return max(0, min(100, center + settings["deviation"] * liquidity_weight(outbound, settings, band)))


def check_interpolation(count):
    need(type(count) is int and 0 <= count <= 15, "Choose market fit or 1–15 interpolation points.")


def interpolation_points(count, settings, band):
    """Space fits evenly in signed power (percentile offset), before clipping to P0–P100."""
    low, high = band
    for i in range(count):
        if 2*i == count-1:
            ratio = (low + high) / 2
            yield ratio, adjusted_percentile(ratio, settings, band)
        elif i == 0 or i == count-1:
            ratio = low if i == 0 else high
            yield ratio, adjusted_percentile(ratio, settings, band)
        else:
            weight = (count-1-2*i) / (count-1)
            # Invert the power only for the outbound label and graph sample.
            z = abs(weight) ** (1 / settings["steepness"])
            ratio = (low + high - (high-low) * (z if weight > 0 else -z)) / 2
            yield ratio, max(0, min(100, settings["target"] + settings["deviation"] * weight))


def decreasing_fit(values):
    """Least-squares nonincreasing fit. Pool adjacent violations before any rounding."""
    blocks = []
    for total in values:
        size = 1
        while blocks and blocks[-1][0] * size < total * blocks[-1][1]:
            previous, length = blocks.pop()
            total += previous
            size += length
        blocks.append((total, size))
    return [round(total / size) for total, size in blocks for _ in range(size)]


def order_anchors(anchors):
    """Order both components independently so no fixed-size payment can rise."""
    mid = len(anchors) // 2
    for field in ("base", "ppm"):
        raw = [a[field] for a in anchors]
        if len(raw) % 2:
            # Pin the actual center fit, as in the original three-point curve.
            center = raw[mid]
            ordered = ([max(x, center) for x in decreasing_fit(raw[:mid])] + [center] +
                       [min(x, center) for x in decreasing_fit(raw[mid+1:])])
        else:
            ordered = decreasing_fit(raw)
        for a, value in zip(anchors, ordered):
            a[field] = value


def interpolate_fees(anchors, weight):
    # Interpolate from the cheaper to the dearer policy on each segment.
    steps = len(anchors) - 1
    if not steps:
        return anchors[0]["base"], anchors[0]["ppm"]
    offset = weight * steps / 2
    index = min(int(steps/2 + offset), steps - 1)
    left, right = anchors[steps-index], anchors[steps-index-1]
    # Subtract the segment origin first to keep the midpoint precise at half-unit ties.
    t = max(0, min(1, offset + (steps/2 - index)))
    return tuple(round(left[k] + t * (right[k] - left[k])) for k in ("base", "ppm"))


def fee_samples(c, group, model):
    from graph import fits
    samples = []
    for sat in fee_sizes(c["capacity"], model):
        if not sat or not fits(sat*1000, c["policy"]):
            continue
        prices, n, eff = hybrid_prices(group, sat)
        if n >= 3 and eff >= 2-1e-9:
            samples.append((sat, prices, eff))
    return samples


def simple_quote(c, group, target, ceiling, floor=10, low=200, high=500, budget=None, compensate=False):
    return market_quote(c, group, target, ceiling, floor, low, high, budget, compensate, model=3)


def fitted_fee_ranks(samples, base, ppm):
    """Rank the fitted fee in the same weighted market at each qualifying size, splitting ties."""
    ranks = []
    for sat, prices, _ in samples:
        fee_msat = base + sat * ppm // 1000
        # Keep the effective ppm conversion identical to hybrid_prices, including truncation.
        value = fee_msat * 1_000_000 / (sat * 1000)
        total = sum(weight for _, weight in prices)
        below = sum(weight for price, weight in prices if price < value)
        tied = sum(weight for price, weight in prices if price == value)
        ranks.append(100 * ((below + tied / 2) / total))
    return ranks


def fee_adjuster(percent, lower, upper):
    if not percent:
        return lambda value: value
    # Preserve decimal percentages exactly, including results on an integer boundary.
    factor = 1 + Fraction(str(percent)) / 100

    def apply(value):
        rounded = (value * factor.numerator + factor.denominator - 1) // factor.denominator
        return min(upper, max(lower, rounded))

    return apply


def market_quote(c, group, target, ceiling, floor=10, low=200, high=500, budget=None, compensate=False,
                 model=3, *, curve=None, include_graph=True, adjustments=(0, 0)):
    samples = fee_samples(c, group, model)
    strengths = [eff for _, _, eff in samples]
    if len(samples) < 2:
        return dict(reason="Too few independent offers", confidence="Low")
    own = c["policy"]
    policies = {}
    mode = 0
    if curve is not None:
        outbound, settings, band = curve
        if settings["progressive"] and settings["deviation"]:
            mode = settings.get("interpolation", 0)
            check_interpolation(mode)
            if settings.get("jointFit"):
                mode = number(settings["jointPoints"], 1, 15)

    def targets(percentile):
        return [(sat, weighted_price(prices, percentile)) for sat, prices, _ in samples]

    def fit(percentile, prices, record=False):
        key = (tuple(prices), percentile == 0, percentile == 100)
        if key not in policies:
            policies[key] = fit_quote(own, prices, strengths, percentile, ceiling, floor, low, high,
                                      budget, compensate, record, limit_zero=bool(mode))
        return policies[key]

    points = targets(target)
    anchors = []
    if mode:
        for ratio, percentile in interpolation_points(mode, settings, band):
            policy = fit(percentile, targets(percentile))
            anchors.append(dict(outbound=ratio, percentile=percentile,
                                base=policy["nextBase"], ppm=policy["nextPpm"]))
        raw = [a.copy() for a in anchors]
        order_anchors(anchors)
        if settings.get("jointFit"):
            import joint_fit
            limits = fee_bounds(own, floor, ceiling, low, high, budget)
            joint_fit.optimize(samples, anchors, settings, limits)
        for a, original in zip(anchors, raw):
            if a != original:
                a["original"] = [original["base"], original["ppm"]]
        base, ppm = interpolate_fees(anchors, liquidity_weight(outbound, settings, band))
        result = quoted_policy(own, points, strengths, base, ppm)
        result["anchors"] = anchors
    else:
        result = fit(target, points, True)
    adjust = any(adjustments)
    if adjust:
        bottom, top, left, right = fee_bounds(own, floor, ceiling, low, high, budget)
        base_after = fee_adjuster(adjustments[0], bottom, top)
        ppm_after = fee_adjuster(adjustments[1], left, right)
        # Keep the cached fits and interpolation points unchanged for graph sampling.
        base = base_after(result["nextBase"])
        ppm = ppm_after(result["nextPpm"])
        result = dict(result, nextBase=base, nextPpm=ppm, change=(base, ppm) != (own["base"], own["ppm"]))
    if curve is not None and include_graph:
        # Keep competitors, current policy and movement allowance fixed for the entire graph.
        # Sample interpolated policies inside the band even when the thresholds are very close.
        divisions = 200 if anchors else 8
        band_steps = {band[0] + (band[1]-band[0])*i/divisions for i in range(divisions+1)}
        band_steps.update(a["outbound"] for a in anchors)
        samples_at = sorted(set(range(101)) | band_steps | {outbound})
        result["curve"] = []
        result["curveRanks"] = []
        if adjust:
            result["curveBefore"] = []
        ranks = {}
        for ratio in samples_at:
            percentile = adjusted_percentile(ratio, settings, band)
            if anchors:
                terms = interpolate_fees(anchors, liquidity_weight(ratio, settings, band))
            else:
                policy = fit(percentile, targets(percentile))
                terms = (policy["nextBase"], policy["nextPpm"])
            if adjust:
                result["curveBefore"].append(terms)
                terms = (base_after(terms[0]), ppm_after(terms[1]))
            if terms not in ranks:
                ranks[terms] = fitted_fee_ranks(samples, *terms)
            result["curve"].append([ratio, percentile, *terms])
            result["curveRanks"].append(ranks[terms])
    return result


def quoted_policy(own, points, strengths, base, ppm):
    strength = min(strengths)
    confidence = "High" if strength>=8 else "Medium" if strength>=4 else "Low"
    return dict(nextBase=base,nextPpm=ppm,points=points,confidence=confidence,
                effectiveNodes=strength,change=(base,ppm)!=(own["base"],own["ppm"]))


def fee_bounds(own, floor, ceiling, low, high, budget):
    def step(field, lo, hi):
        if budget is None:
            return lo,hi
        v, delta = own[field], budget[field]
        return min(hi,max(lo,v-delta)), max(lo,min(hi,v+delta))
    # A saved bound overrides the adjustment window even when the existing rate lies outside it.
    return (*step("base", low, high), *step("ppm", floor, ceiling))


def fit_quote(own, points, strengths, target, ceiling, floor, low, high, budget, compensate, record,
              *, limit_zero=False):
    bottom, top, left, right = fee_bounds(own, floor, ceiling, low, high, budget)
    if target==0:
        # Legacy P0 goes directly to the minimum. Interpolated anchors respect the window.
        base, ppm = (bottom, left) if limit_zero else (low, floor)
    else:
        if not compensate:
            # Fit over the full supported policy range before applying either user limit.
            base,ppm = fit_prices(points,MAX_POLICY,0,0,MAX_POLICY,above=target==100)
            if record:
                audit.fit(locals())
            base = min(top,max(bottom,base))
            ppm = min(right,max(left,ppm))
        else:
            base,ppm = fit_prices(points,right,left,bottom,top,above=target==100)
            if record:
                audit.fit(locals())
            def loss(b,r):
                return sum((((b+s*r//1000)*1000/s-t)/(1+t))**2 for s,t in points)
            if (budget is not None and floor<=own["ppm"]<=ceiling and low<=own["base"]<=high and
                    loss(base,ppm)>=loss(own["base"],own["ppm"])-1e-14):
                base,ppm = own["base"],own["ppm"]
    return quoted_policy(own, points, strengths, base, ppm)


def peer_policies(snapshot, peers):
    from graph import policy
    incoming, outgoing = defaultdict(list), defaultdict(list)
    for edge in snapshot.edges:
        a,b = edge.get("source"),edge.get("destination")
        if (not edge.get("active") or not edge.get("public") or snapshot.owner in (a,b)
                or not a or not b or (a not in peers and b not in peers)):
            if type(b) is str and b in peers:
                audit.rejected_offer(edge,"inactive" if not edge.get("active") else "private" if not edge.get("public") else "self or incomplete")
            continue
        p = dict(policy(edge), source=a, capacity=edge["amount_msat"])
        if p["capacity"] <= 0 or p["maximum"] < p["minimum"]:
            audit.rejected_offer(edge,"capacity or HTLC bounds")
            continue
        if b in peers:
            incoming[b].append(p)
        if a in peers:
            outgoing[a].append(p)
    return incoming, outgoing


def fee_market(snapshot, custom=()):
    sizes = SIZES + tuple(custom)
    channels = [c for c in snapshot.channels.values() if not c.get("closure") and c.get("peer")]
    peers = {c["peer"] for c in channels}
    incoming, outgoing = peer_policies(snapshot, peers)
    total = fee_summary([p for group in incoming.values() for p in group],
                        [p for group in outgoing.values() for p in group], sizes)
    benchmarks = {k:fee_summary(incoming[k],outgoing[k], sizes) for k in peers}
    rows = []
    for c in channels:
        group = incoming[c["peer"]]
        own = c.get("policy") or {}
        row = dict(benchmarks[c["peer"]], id=c["id"], scid=c.get("scid"),
                   own=own.get("ppm"), base=own.get("base"))
        row["rank"] = fee_rank(row["own"], [p["ppm"] for p in group])
        row["fixedrank"] = fee_rank(row["base"], [p["base"] for p in group])
        for sat in sizes:
            rates = []
            if all(own.get(k) is not None for k in ("base","ppm","minimum","maximum")) and sat*1000 <= c["capacity"]:
                rates = effective_rates([own], sat)
            value = rates[0] if rates else None
            row["ourRate"+str(sat)] = value
            row["rateRank"+str(sat)] = fee_rank(value, effective_rates(group, sat))
            if value is not None:
                weighted = competition(group,sat,value)
                for key in ("capRank","probRank"):
                    row[key+str(sat)] = weighted[key]
        rows.append(row)
    for field in ["own","base","rank","fixedrank"] + [
            key+str(sat) for sat in sizes for key in ("ourRate","rateRank","capRank","probRank")]:
        total[field] = quartile(sorted(r[field] for r in rows if r[field] is not None),2)
    return dict(total=total,rows=rows,custom=custom,network=network_benchmark(snapshot,sizes))


def fee_schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS fee_size(node TEXT PRIMARY KEY, sat INTEGER NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS fee_sizes(node TEXT, sat INTEGER, PRIMARY KEY(node,sat)) WITHOUT ROWID")
    db.execute("""CREATE TABLE IF NOT EXISTS fee_catalog(
        node TEXT, channel TEXT, scid TEXT, seen INTEGER, PRIMARY KEY(node,channel))""")
    db.execute("""CREATE TABLE IF NOT EXISTS fee_history(
        node TEXT, channel TEXT, hour INTEGER, at INTEGER, metrics TEXT,
        PRIMARY KEY(node,channel,hour))""")
    db.execute("CREATE INDEX IF NOT EXISTS fee_retention ON fee_history(node,at)")


def record_fees(db, node, market, now):
    hour = now//3600
    rows = [(node,"",hour,now,json.dumps(market["total"]))]
    if "network" in market:
        rows.append((node,"@network",hour,now,json.dumps(market["network"])))
    rows.extend((node,r["id"],hour,now,json.dumps(r)) for r in market["rows"])
    with db:
        db.execute("DELETE FROM fee_history WHERE node=? AND at<?",(node,now-KEEP))
        db.execute("DELETE FROM fee_catalog WHERE node=? AND seen<?",(node,now-KEEP))
        db.executemany("INSERT OR REPLACE INTO fee_catalog VALUES(?,?,?,?)",
                       [(node,r["id"],r["scid"],now) for r in market["rows"]])
        db.executemany("INSERT OR IGNORE INTO fee_history VALUES(?,?,?,?,?)",rows)


def collect_fees(home, owner, factory):
    """Hourly local observations. No payment or configuration interface."""
    import sqlite3
    import subprocess
    from contextlib import closing
    try:
        now = int(time.time())
        with closing(sqlite3.connect((home/"control.sqlite").as_uri()+"?mode=rw",uri=True,timeout=1)) as db:
            fee_schema(db)
            map_schema(db)
            backfill_connections(db, owner, now)
            index_data_maps(db,owner,now)
            last = latest_map(db,owner,now)
            due = not last or now-last[0]>=map_config(db,owner)[0]*60
            collected = db.execute("SELECT 1 FROM fee_history WHERE node=? AND channel='' AND hour=?",
                          (owner,now//3600)).fetchone()
            if collected and not due:
                return
            snapshot = factory().snapshot()
            need(snapshot.owner==owner, "Node changed.")
            if not any(k.startswith("warning") for k in snapshot.info):
                if snapshot.edges and not collected:
                    record_fees(db,owner,fee_market(snapshot, custom_sizes(db,owner)),int(time.time()))
                if not collected and not (due and (snapshot.edges or snapshot.channels)):
                    schema(db)
                    with db:
                        record_forwards(db,owner,getattr(snapshot,"forward_history",[]),now)
                        db.execute("DELETE FROM economic_events WHERE node=? AND at<?",(owner,now-KEEP))
                if due and (snapshot.edges or snapshot.channels):
                    record_map(db,snapshot,int(time.time()))
                if snapshot.edges and not collected:
                    import strategies
                    strategies.capture(db,snapshot,int(time.time()))
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return  # A missed observation must not block other scheduled work.


def fee_series(db, owner, channel, start, now):
    need(type(channel) is str and len(channel)<=128, "Invalid history channel.")
    fee_schema(db)
    samples = db.execute("""SELECT at,metrics FROM fee_history
        WHERE node=? AND channel=? AND hour BETWEEN ? AND ? AND at BETWEEN ? AND ?
        ORDER BY hour DESC""",(owner,channel,int(start)//3600,int(now)//3600,start,now))
    # Keep hourly resolution for a week and show daily closing observations beyond it.
    step = DAY if now-start > 7*DAY else 3600
    points = {}
    count = 0
    for at,metrics in samples:
        count += 1
        if at//step not in points:
            points[at//step] = dict(json.loads(metrics),at=at)
    return dict(points=list(points.values()),count=count,step=step)

# Read-only network observations. The cadence is independent of payment schedules.
def map_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS connection_cycles(
        node TEXT, at INTEGER, PRIMARY KEY(node,at)) WITHOUT ROWID""")
    db.execute("""CREATE TABLE IF NOT EXISTS peer_connections(
        node TEXT, day INTEGER, peer TEXT, enabled INTEGER, samples INTEGER,
        PRIMARY KEY(node,day,peer)) WITHOUT ROWID""")
    db.execute("""CREATE TABLE IF NOT EXISTS network_availability(
        node TEXT, day INTEGER, peer TEXT, enabled INTEGER, samples INTEGER,
        PRIMARY KEY(node,day,peer)) WITHOUT ROWID""")
    db.execute("""CREATE TABLE IF NOT EXISTS network_maps(
        node TEXT, at INTEGER, graph BLOB NOT NULL, PRIMARY KEY(node,at))""")
    db.execute("""CREATE TABLE IF NOT EXISTS network_preferences(
        node TEXT PRIMARY KEY, minutes INTEGER, threshold INTEGER)""")


def map_config(db, owner):
    return db.execute("SELECT minutes,threshold FROM network_preferences WHERE node=?",
                      (owner,)).fetchone() or (60, 6)


def latest_map(db, owner, now):
    return db.execute("SELECT at FROM network_maps WHERE node=? AND at>=? ORDER BY at DESC LIMIT 1",
                      (owner, now-KEEP)).fetchone()


def read_map(db, owner, at):
    import zlib
    row = db.execute("SELECT graph FROM network_maps WHERE node=? AND at=?", (owner, at)).fetchone()
    need(row, "Snapshot unavailable. Reload the map.")
    return json.loads(zlib.decompress(row[0]))


def network_graph(s, previous):
    from graph import directory
    # Public gossip has two policies per channel. Keep parallel SCIDs separate.
    edges = {}
    for e in s.edges:
        if e.get("public"):
            edges[e["short_channel_id"]] = [e["source"], e["destination"], e["amount_msat"]]
    local = {}
    for c in s.channels.values():
        if not c.get("closure") and c.get("peer"):
            peer = c["peer"]
            local[peer] = local.get(peer, False) or bool(c.get("online"))
            edges[c.get("scid") or "local:"+c["id"]] = [s.owner, peer, c["capacity"]]
    keys = {s.owner}
    for a, b, _ in edges.values():
        keys.update((a,b))
    # Reuse the directory for all peers. CLN's directory normally omits our own entry.
    peers = getattr(s, "peers", {})
    own = directory([], [e for e in s.edges if s.owner in (e["source"],e["destination"])],
                    set(), {s.owner}, None)[s.owner]
    nodes = {}
    for key in sorted(keys):
        row = own if key == s.owner else peers.get(key, {})
        node = {k:row.get(k) for k in ("alias","incoming","outgoing","base","central")}
        if key == s.owner:
            node.update(alias=s.info.get("alias"),central=None)
        if key in local:
            online = local[key] or key in getattr(s, "connected", set())
            node["missed"] = 0 if online else previous.get(key, {}).get("missed",0)+1
        nodes[key] = node
    return dict(nodes=nodes, edges=edges)


def map_scores(db, owner, graph, at):
    """Rank the mapped topology, including our node and parallel local channels."""
    from graph import centrality
    nodes = graph["nodes"]
    adj = {key:set() for key in nodes}
    local = {}
    for scid, (a,b,_) in graph["edges"].items():
        adj[a].add(b)
        adj[b].add(a)
        if owner in (a,b):
            local[scid] = b if a == owner else a
    for key, score in centrality(adj).items():
        nodes[key]["central"] = score
    # Standalone graph fixtures and first startup may lack the payment journal.
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"jobs", "economic_events"} <= tables:
        return
    counts, _, _, _ = settled_activity(db, owner, at-30*DAY, at, "all")
    for scid, activity in counts.items():
        key = owner if scid is None else local.get(scid)
        if key and (activity["forwards"] or activity["moved"]):
            node = nodes[key]
            node["profit"] = node.get("profit",0) + activity["earned"] - activity["fees"]


def record_availability(db, s, now):
    # A peer's neighbours can disable forwarding toward it on disconnect.
    # An absent policy and a missing local connection tell us nothing.
    observed = {}
    for edge in s.edges:
        if edge.get("public") and type(edge.get("active")) is bool:
            peer = edge["destination"]
            if peer != s.owner:
                observed[peer] = observed.get(peer, False) or edge["active"]
    day = now // DAY
    db.execute("DELETE FROM network_availability WHERE node=? AND day<?", (s.owner, day-29))
    db.executemany("""INSERT INTO network_availability VALUES(?,?,?,?,1)
        ON CONFLICT(node,day,peer) DO UPDATE SET
        enabled=enabled+excluded.enabled, samples=samples+1""",
        ((s.owner, day, peer, int(active)) for peer, active in observed.items()))


def record_connections(db, owner, at, nodes):
    # The map stores one streak per direct peer, including parallel channels.
    if not db.execute("INSERT OR IGNORE INTO connection_cycles VALUES(?,?)", (owner, at)).rowcount:
        return
    db.executemany("""INSERT INTO peer_connections VALUES(?,?,?,?,1)
        ON CONFLICT(node,day,peer) DO UPDATE SET
        enabled=enabled+excluded.enabled, samples=samples+1""",
        ((owner, at//DAY, peer, int(row["missed"] == 0)) for peer,row in nodes.items()
         if isinstance(row, dict) and type(row.get("missed")) is int and row["missed"] >= 0))


def backfill_connections(db, owner, now):
    """Import recent direct observations in bounded batches outside view requests."""
    import zlib
    start = (now//DAY-29)*DAY
    rows = db.execute("""SELECT at FROM network_maps m WHERE node=? AND at BETWEEN ? AND ?
        AND NOT EXISTS (SELECT 1 FROM connection_cycles c WHERE c.node=m.node AND c.at=m.at)
        ORDER BY at DESC LIMIT 24""", (owner, start, now)).fetchall()
    batch = []
    for at, in rows:
        try:
            nodes = read_map(db,owner,at)["nodes"]
        except (ValueError, KeyError, TypeError, zlib.error):
            nodes = {}
        batch.append((at, nodes if isinstance(nodes, dict) else {}))
    with db:
        for at, nodes in batch:
            record_connections(db, owner, at, nodes)


def availability(db, owner, now, *, direct=False):
    table = "peer_connections" if direct else "network_availability"
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
        return {}
    day = now // DAY
    return {peer: dict(enabled=hits, samples=count)
            for peer, hits, count in db.execute(f"""SELECT peer,SUM(enabled),SUM(samples)
                FROM {table} WHERE node=? AND day BETWEEN ? AND ? GROUP BY peer""",
                (owner, day-29, day))}


def record_map(db, s, now):
    import zlib
    need(not any(k.startswith("warning") for k in s.info), "Waiting for a synchronized graph.")
    owner = s.owner
    last = latest_map(db, owner, now)
    previous = read_map(db,owner,last[0])["nodes"] if last else {}
    graph = network_graph(s, previous)
    if last and not graph["edges"] and len(previous)>1:
        return
    schema(db)
    with db:
        record_forwards(db,owner,getattr(s,"forward_history",[]),now)
        db.execute("DELETE FROM economic_events WHERE node=? AND at<?",(owner,now-KEEP))
    map_scores(db,owner,graph,now)
    packed = zlib.compress(json.dumps(graph,separators=(",",":")).encode())
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM network_maps WHERE node=? AND at<?",(owner,now-KEEP))
        # Two simultaneous first reads must never advance the offline counter twice.
        if latest_map(db,owner,now)==last and (not last or now-last[0]>=60*map_config(db,owner)[0]):
            db.execute("INSERT INTO network_maps VALUES(?,?,?)",(owner,now,packed))
            record_availability(db, s, now)
            db.execute("DELETE FROM connection_cycles WHERE node=? AND at<?", (owner,(now//DAY-29)*DAY))
            db.execute("DELETE FROM peer_connections WHERE node=? AND day<?", (owner,now//DAY-29))
            record_connections(db, owner, now, graph["nodes"])


def network_map(manager, request):
    import sqlite3
    from contextlib import closing
    owner = manager.identity()["id"]
    need(request.get("node")==owner, "Node changed.")
    at = number(request.get("at",0))
    now = int(time.time())
    with closing(sqlite3.connect(manager.home/"control.sqlite",timeout=3)) as db:
        map_schema(db)
        if request["action"]=="map_settings":
            minutes = number(request.get("minutes"),15,1440)
            threshold = number(request.get("threshold"),1,168)
            with db:
                db.execute("INSERT OR REPLACE INTO network_preferences VALUES(?,?,?)",
                           (owner,minutes,threshold))
        if not latest_map(db,owner,now):
            s = manager.snapshot()
            need(s.owner==owner, "Node changed.")
            record_map(db,s,now)
        db.execute("BEGIN")
        times = [r[0] for r in db.execute(
            "SELECT at FROM network_maps WHERE node=? AND at>=? ORDER BY at DESC",(owner,now-KEEP))]
        need(times and (not at or at in times), "Snapshot expired. Choose Live.")
        minutes,threshold = map_config(db,owner)
        selected = at or times[0]
        result = dict(at=selected,latest=times[0],minutes=minutes,threshold=threshold)
        if request.get("known")!=selected:
            graph = read_map(db,owner,selected)
            if graph["nodes"][owner].get("central") is None:
                # Earlier snapshots omitted our own centrality and local earnings.
                map_scores(db,owner,graph,selected)
            result.update(graph, times=times)
        return result


def map_attempts(db, owner, found):
    """Recover only route endpoints and amounts, never payment credentials."""
    rows = []
    cached_run = None
    attempts = {}
    for at, body, label in found:
        row = dict(json.loads(body),at=at)
        if "hops" not in row and row["run"]!=cached_run:
            cached_run = row["run"]
            job = db.execute("SELECT body FROM jobs WHERE id=?", (cached_run,)).fetchone()
            saved = json.loads(job[0]) if job else {}
            attempts = {a.get("label"):a for a in saved.get("attempts",[])} if saved.get("node")==owner else {}
        route = attempts.get(label,{}).get("route",[])
        if "hops" not in row and route and [h["channel"] for h in route]==row["path"]:
            row["hops"] = hop_details(route)
        rows.append(row)
    return rows


def hop_details(route):
    return [[h.get("id"),h.get("amount_msat")] for h in route]
