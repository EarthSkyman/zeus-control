"""Local economic observations and shadow forecasts. No node write interface."""
from collections import Counter, defaultdict
from copy import copy
from hashlib import sha256
import json
import time

from graph import quote, Routing
from native import need, number

DAY = 86400
KEEP = 180 * DAY
# Default, minimum, maximum. Monetary inputs are sat, internal amounts are msat.
FIELDS = dict(interval=(60, 15, 1440), days=(30, 1, 180), horizon=(7, 1, 30),
              evidence=(5, 1, 1000), reserve=(15, 5, 45), roi=(50, 0, 1000),
              minimum=(10000, 1, 1000000), maximum=(100000, 1, 1000000),
              ppm=(250, 0, 10000), fee=(10, 0, 10000), daily=(100, 0, 100000),
              weekly=(500, 0, 500000), cooldown=(6, 0, 168))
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
            FROM economic_events WHERE node=? AND at BETWEEN ? AND ?""", (node, now-max(days,30)*DAY, now)):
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
                rejected[str(exc)[:120]] += 1
                continue
            amount, fee = move["amount"], move["fee"]
            if not (floor <= amount <= size and 0 <= fee <= budget and amount+fee <= a["spare"]
                    and fee*1000000 <= amount*cfg["ppm"]):
                rejected["Outside hard limits"] += 1
                continue
            gross = amount*b["rate"]//1000000
            opportunity = ((amount+fee)*a["rate"]+999999)//1000000
            net = gross-opportunity-fee
            if net <= 0 or net*100 < cfg["roi"]*fee:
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
    return sorted(offers, key=lambda x:-x["net"]), dict(rejected), seen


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
    context = schedule_context(db, owner, factory, now, forecast=True)
    if not context:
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
                market=fee_market(snapshot),
                series=series, archived=archived,
                approximate=approximate, unknown=unknown, skipped=skipped, at=now)


def settled_activity(db, node, start, now, mode):
    """Use the same attribution and time window for statistics and the map."""
    counts, rates = defaultdict(Counter), defaultdict(list)
    for scid,n,volume,fee in db.execute("""SELECT outgoing,count(*),sum(volume),sum(fee)
            FROM economic_events WHERE node=? AND at BETWEEN ? AND ? GROUP BY outgoing""",
            (node,start,now)):
        for key in (None,scid):
            counts[key].update(forwarded=volume, earned=fee, forwards=n)
    approximate = unknown = 0
    # Current jobs retain submitted attempts beyond the seven-day Simple log.
    # Read only the fields needed here. Never expose labels, hashes or invoices.
    rows = db.execute("""SELECT coalesce(json_extract(body,'$.started'),json_extract(body,'$.created')),
        CASE WHEN json_extract(body,'$.schedule_revision') IS NOT NULL THEN 'simple'
             WHEN json_extract(body,'$.advanced_revision') IS NOT NULL
               OR json_type(body,'$.economic')='object' THEN 'advanced' ELSE 'manual' END,
        json_extract(body,'$.attempts') FROM jobs WHERE json_extract(body,'$.node')=?
        AND json_extract(body,'$.kind') IN ('shift','balance')
        AND json_extract(body,'$.status')!='review' AND json_type(body,'$.attempts')='array'""", (node,))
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


def fee_summary(incoming, outgoing):
    from graph import charge, fits
    rates = sorted(p["ppm"] for p in incoming)
    weighted = None
    capacity = sum(p["capacity"] for p in incoming)
    cumulative = 0
    for p in sorted(incoming, key=lambda x:x["ppm"]):
        cumulative += p["capacity"]
        if 2*cumulative >= capacity:
            weighted = p["ppm"]
            break
    result = dict(offers=len(rates), lower=quartile(rates,1), inbound=quartile(rates,2),
                  upper=quartile(rates,3), weighted=weighted,
                  outbound=quartile(sorted(p["ppm"] for p in outgoing),2))
    for sat in SIZES:
        msat = sat*1000
        prices = sorted((charge(msat,p)-msat)*1000000/msat for p in incoming if fits(msat,p))
        result["effective"+str(sat)] = quartile(prices,2)
        result["count"+str(sat)] = len(prices)
    return result


def fee_market(snapshot):
    from graph import policy
    channels = [c for c in snapshot.channels.values() if not c.get("closure") and c.get("peer")]
    peers = {c["peer"] for c in channels}
    incoming, outgoing = defaultdict(list), defaultdict(list)
    for edge in snapshot.edges:
        a,b = edge.get("source"),edge.get("destination")
        if (not edge.get("active") or not edge.get("public") or snapshot.owner in (a,b)
                or not a or not b or (a not in peers and b not in peers)):
            continue
        p = dict(policy(edge), capacity=edge["amount_msat"])
        if p["capacity"] <= 0 or p["maximum"] < p["minimum"]:
            continue
        if b in peers:
            incoming[b].append(p)
        if a in peers:
            outgoing[a].append(p)
    total = fee_summary([p for group in incoming.values() for p in group],
                        [p for group in outgoing.values() for p in group])
    benchmarks = {k:fee_summary(incoming[k],outgoing[k]) for k in peers}
    rows = []
    for c in channels:
        group = incoming[c["peer"]]
        own = c.get("policy") or {}
        ppm = own.get("ppm")
        rank = None
        if group and ppm is not None:
            rank = 50*sum((p["ppm"]<ppm)+(p["ppm"]<=ppm) for p in group)/len(group)
        rows.append(dict(benchmarks[c["peer"]], id=c["id"], scid=c.get("scid"),
                         own=ppm, base=own.get("base"), rank=rank))
    for field in ("own","base","rank"):
        total[field] = quartile(sorted(r[field] for r in rows if r[field] is not None),2)
    return dict(total=total,rows=rows)


def fee_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS fee_catalog(
        node TEXT, channel TEXT, scid TEXT, seen INTEGER, PRIMARY KEY(node,channel))""")
    db.execute("""CREATE TABLE IF NOT EXISTS fee_history(
        node TEXT, channel TEXT, hour INTEGER, at INTEGER, metrics TEXT,
        PRIMARY KEY(node,channel,hour))""")
    db.execute("CREATE INDEX IF NOT EXISTS fee_retention ON fee_history(node,at)")


def record_fees(db, node, market, now):
    hour = now//3600
    rows = [(node,"",hour,now,json.dumps(market["total"]))]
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
                    record_fees(db,owner,fee_market(snapshot),int(time.time()))
                if due and (snapshot.edges or snapshot.channels):
                    record_map(db,snapshot,int(time.time()))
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
