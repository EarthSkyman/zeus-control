"""One fixed-flow counterfactual. No node, strategy, or execution interface."""

import obs_codec as codec
import json
import decision_trace as trace
from live_store import NS

LIMIT = 512
AGE = 90 * NS


def unknown(reason):
    return dict(stop=reason, estimate="unknown")


def compare(facts, channels, events, cutoff):
    """Native rooms are already net of reserves. Reject outstanding locks."""
    t = facts["at"]
    age = t - facts["sample"]
    out = dict(
        facts=facts,
        ageNs=age,
        cutoff=cutoff,
        steps=[],
        assumptions="Fixed observed order, unchanged limits, native net room. Dependency does not establish lost profit.",
    )

    def stop(reason, **kw):
        return dict(out, **unknown(reason), **kw)

    if not facts.get("exact") or not facts.get("linked"):
        return stop("missing exact decision or settled fee link")
    if age < 0 or age > AGE or not t < cutoff <= facts["through"]:
        return stop("stale pre-state or incomplete coverage")
    donor, dest = facts["donor"], facts["return"]
    if donor == dest or set(channels) != {donor, dest}:
        return stop("ambiguous channel generation")
    for x in channels.values():
        if not x.get("generation") or x.get("ready") is not True or x.get("locks") != []:
            return stop("unverified generation, readiness or pending locks")
        if (
            any(type(x.get(k)) != int or x[k] < 0 for k in ("out", "in", "capacity"))
            or x["out"] + x["in"] > x["capacity"]
        ):
            return stop("missing or conflicting native room")
    if channels[donor]["generation"] == channels[dest]["generation"]:
        return stop("ambiguous channel generation")
    out["prior"] = channels
    wait = {k: [c["out"], c["in"]] for k, c in channels.items()}
    actual = {k: v.copy() for k, v in wait.items()}

    def move(book, k, amount):
        book[k][0] += amount
        book[k][1] -= amount

    def allowed(k, d, x):
        p = channels[k].get(d)
        return bool(
            p
            and p.get("enabled") is True
            and type(p.get("min")) == int
            and type(p.get("max")) == int
            and p["min"] <= x <= p["max"]
        )

    principal, cost = facts.get("principal"), facts.get("cost")
    if type(principal) != int or principal <= 0 or type(cost) != int or cost < 0:
        return stop("missing principal or cost")
    if not allowed(donor, "sending", principal + cost) or not allowed(dest, "receiving", principal):
        return stop("refill HTLC limits unknown or exceeded")
    move(actual, donor, -principal - cost)
    move(actual, dest, principal)
    if any(min(v) < 0 for v in actual.values()):
        return stop("refill conflicts with recorded room")
    last = t
    rows = sorted((e for e in events if e["at"] <= cutoff), key=lambda e: e["at"])
    for i, e in enumerate(rows):
        if i >= LIMIT:
            return stop("event limit")
        at = e["at"]
        if e.get("stop"):
            return stop(e["stop"], at=at)
        if at <= last or (i + 1 < len(rows) and rows[i + 1]["at"] == at):
            return stop("unresolved ordering", at=at)
        if "sample" in e:
            if e["sample"] != actual:
                return stop("conflicting observed state", at=at)
            last = at
            continue
        a, b = e["incoming"], e["outgoing"]
        inc, sent, fee = e["in"], e["out"], e["fee"]
        if (
            any(type(v) != int for v in (inc, sent, fee))
            or min(inc, sent) <= 0
            or inc - sent != fee
            or a == b
        ):
            return stop("missing or conflicting forward amounts", at=at)
        if not at <= e["end"] <= cutoff:
            return stop("unresolved settlement", at=at)
        last = e["end"]
        issue = None
        step = dict(at=at, inMsat=inc, outMsat=sent, fee=fee, incoming=a, outgoing=b, rooms=[])
        for k, pos, side, amount in ((a, 1, "receiving", inc), (b, 0, "sending", sent)):
            if k not in actual:
                continue
            if not allowed(k, side, amount):
                return stop("HTLC limits unknown or exceeded", at=at)
            step["rooms"].append(dict(channel=k, side=side, actual=actual[k][pos], waiting=wait[k][pos]))
            if actual[k][pos] < amount:
                return stop("conflicting observed state", at=at)
            if wait[k][pos] < amount and issue is None:
                issue = dict(side=side, channel=k, at=at, size=amount, fee=fee)
        out["steps"].append(step)
        if issue:
            return dict(out, stop="first observed dependency", estimate=issue)
        for book in (actual, wait):
            if a in book:
                move(book, a, inc)
            if b in book:
                move(book, b, -sent)
    return dict(out, stop="no observed dependency through cutoff", estimate=None)


def room(c, scope):
    def terms(p):
        p = p or {}
        return dict(min=p.get("minimum"), max=p.get("maximum"), enabled=p.get("disabled") is False)

    return dict(
        generation=trace.digest([scope, "funding", c["generation"]]) if c.get("generation") else None,
        ready=c["connected"] and c["state"] == "CHANNELD_NORMAL",
        locks=c["locks"],
        capacity=c["capacity"],
        out=c["outbound"],
        **{"in": c["inbound"]},
        sending=terms(c.get("gossip_out") or c.get("local")),
        receiving=terms(c.get("gossip_in") or c.get("remote_policy")),
    )


def dispatch_matches(x, settled):
    part = x.get("part") or {}
    hops = part.get("route") or []
    actual = settled["part"]
    return (
        x.get("kind") == "job" and x.get("reason") == "dispatch requested"
        and x.get("method") == "sendpay" and x.get("result") == "prepared"
        and x.get("receipt") and x["receipt"] == settled.get("receipt")
        and x.get("payment") == settled["payment"] and x.get("job") == settled["job"]
        and x.get("attempt") == settled.get("attempt")
        and len(hops) >= 2 and hops == actual.get("route")
        and all(part.get(k) is not None and part[k] == actual.get(k)
                for k in ("source", "dest", "amount", "fee"))
        and type(part["amount"]) is int and type(part["fee"]) is int
        and part["amount"] == settled.get("delivered") == hops[-1].get("amount_msat")
        and part["fee"] == settled.get("actualCost")
        and hops[0].get("amount_msat") == part["amount"] + part["fee"]
    )


def report(db, scope, cutoff):
    from decision_store import job_reader
    read_job = job_reader(db)
    if not db.execute("select 1 from sqlite_master where name='decisions'").fetchone():
        return unknown("no recorded decisions")
    if not db.execute("select 1 from sqlite_master where name='forward_checks'").fetchone():
        return unknown("no reconciled forward scan")
    check = codec.latest(db, cutoff)
    if not check:
        return unknown("no reconciled forward scan")
    known, cutoff = check
    # Use a single bounded window. Do not select only profitable-looking outcomes.
    rows = db.execute(
        "select at,body from decisions where at<=? and ingested<=? order by at desc,id desc limit 513",
        (cutoff, known),
    ).fetchall()
    history = [dict(json.loads(read_job(x[1])), at=x[0]) for x in rows]
    if any(x.get("scope") != scope for x in history):
        return unknown("scope mismatch")
    j = next(
        (x for x in history if x["kind"] == "job" and x.get("result") == "settled" and x.get("payment")),
        None,
    )
    if not j:
        return unknown("no linked settled refill in recent decisions")
    job = j["job"]
    same = [x for x in history if x.get("job") == job]
    first = min(
        x["at"] for x in same if x.get("payment") == j["payment"] and x.get("result") == "settled"
    )
    runs = {x["run"] for x in same if x["at"] <= first}
    p = j["part"]
    src, dst = p.get("source"), p.get("dest")
    amount, fee = j.get("delivered"), j.get("actualCost")

    def matches(e):
        if e["kind"] == "shift":
            q = e["quotes"]
            return (
                len(q) == 1
                and (q[0].get("source"), q[0].get("dest")) == (src, dst)
                and e["expected"] == [amount, fee]
            )
        models = e["models"]
        return any(
            [models[a]["channel"], models[b]["channel"], v, f] == [src, dst, amount, fee]
            for a, b, v, f in e["expected"]
        )

    decision = next(
        (
            x
            for x in history
            if x["run"] in runs
            and x["at"] < first
            and x["kind"] in ("balance", "advanced", "shift")
            and trace.replay(x)["status"] == "exact"
            and matches(x)
        ),
        None,
    )
    if not decision:
        # New recordings retain the exact dispatch instead of candidate plans.
        # Require the same payment, receipt, path, endpoints and hop arithmetic.
        decision = next((x for x in same if x["at"] < first and
                         dispatch_matches(x, j)), None)
    if not decision:
        return unknown("missing reproducible matching refill")
    from decision_store import account

    receipts = db.execute(
        "select body from own_activity where payment in (?,?) and seen<=? limit 129",
        (j["payment"], codec.binary(j["payment"]), known)
    ).fetchall()
    group = [json.loads(codec.activity(r[0])) for r in receipts]
    link = account(group)["links"].get(j["payment"])
    if (
        len(group) > 128
        or not link
        or link["cost"] != fee
        or not any(
            x.get("job") == job
            and x.get("receipt") == j.get("receipt")
            and x.get("receipt")
            and x["status"] == "settled"
            and x.get("amount") == amount
            for x in group
        )
    ):
        return unknown("unverified settled cost")
    pre = db.execute("select max(at) from live_samples where at<?", (decision["at"],)).fetchone()[0]
    if not pre or first - pre > AGE:
        return unknown("missing or stale pre-state")
    if len(history) > LIMIT and min(x["at"] for x in history) >= pre:
        return unknown("decision window incomplete")
    state = db.execute("select start,lost from decision_state where scope=?", (scope,)).fetchone()
    if not state or state[0] > pre:
        return unknown("decision coverage uncertain")
    if state[1]:
        started = db.execute("select min(started) from live_samples where at=?", (pre,)).fetchone()[0]
        if not started or started > pre:
            return unknown("uncertain anchor")
        if not db.execute("select 1 from sqlite_master where name='decision_gaps'").fetchone():
            return unknown("legacy decision loss")
        anchor = db.execute(
            "select cumulative from decision_gaps where scope=? order by id desc limit 1", (scope,)
        ).fetchone()
        if (
            not anchor
            or anchor[0] != state[1]
            or db.execute(
                "select 1 from decision_gaps where scope=? and start<=? and stop>=? limit 1",
                (scope, cutoff, started),
            ).fetchone()
        ):
            return unknown("decision coverage uncertain")
    prior = {}
    addresses = {}
    read = codec.channel_reader(db)
    for ident, body in db.execute(
        "select id,body from live_channels where start<=? and (stop is null or stop>?) limit 2049",
        (pre, pre),
    ):
        c = json.loads(read(ident, body))
        k = trace.digest([scope, "channel", c.get("channel_id") or c.get("generation")])
        if k not in (src, dst):
            continue
        if k in prior or not c.get("scid"):
            return unknown("ambiguous generation")
        prior[k] = room(c, scope)
        for alias in [c["scid"], *c.get("aliases", [])]:
            if alias in addresses and addresses[alias] != k:
                return unknown("ambiguous alias")
            addresses[alias] = k
    if len(prior) != 2:
        return unknown("missing channel generations")
    if db.execute(
        "select 1 from live_parts where first<=? and seen>? limit 1", (known, known)
    ).fetchone():
        return unknown("part history crosses cutoff")
    facts = dict(
        at=first,
        decision=decision["at"],
        job=job,
        sample=pre,
        through=cutoff,
        checked=known,
        exact=True,
        linked=True,
        principal=amount,
        cost=fee,
        donor=src,
        **{"return": dst},
    )
    events = []

    def halt(at, why):
        events.append(dict(at=at, stop=why))

    for (at,) in db.execute(
        "select start from live_gaps where start<=? and coalesce(stop,?)>=? order by start limit 1",
        (cutoff, cutoff, pre),
    ):
        halt(at, "monitor gap")
    for x in history:
        if (
            pre <= x["at"] <= cutoff
            and x["kind"] == "job"
            and x.get("reason") == "dispatch requested"
            and (x["job"] != job or x.get("attempt") != j.get("attempt"))
        ):
            halt(x["at"], "overlapping intervention")
    for at, raw in db.execute(
        "select at,body from own_activity where at between ? and ? and src in ('payments','journal','wallet','chainmoves') and seen<=? and payment is not ? and payment is not ? order by at",
        (pre, cutoff, known, j["payment"], codec.binary(j["payment"])),
    ):
        if json.loads(codec.activity(raw)).get("status") not in (None, "failed"):
            halt(at, "other own activity")
            break
    samples = db.execute(
        "select started,at from live_samples where at>? and at<=? order by at limit 513", (pre, cutoff)
    ).fetchall()
    if len(samples) > LIMIT:
        return unknown("sample limit")
    last = pre
    for start, at in samples:
        if at - last > AGE:
            halt(last + AGE, "sample gap")
        last = at
        if start <= first:
            if at >= decision["at"]:
                halt(at, "sample overlaps refill")
            continue
        current = {}
        for ident, body in db.execute(
            "select id,body from live_channels where start<=? and (stop is null or stop>?)", (at, at)
        ):
            c = json.loads(read(ident, body))
            k = addresses.get(c.get("scid"))
            if not k:
                continue
            m = room(c, scope)
            if k in current or any(
                m[f] != prior[k][f]
                for f in ("generation", "ready", "locks", "sending", "receiving", "capacity")
            ):
                halt(start, "generation, readiness or constraints changed")
            current[k] = [m["out"], m["in"]]
        events.append(dict(at=at, sample=current))
    if cutoff - last > AGE:
        halt(last + AGE, "stale channel evidence")
    parts = db.execute(
        "select body from live_parts where seen<=? and coalesce(json_extract(body,'$.resolution'),seen)>=? order by first limit 513",
        (known, pre),
    ).fetchall()
    if len(parts) > LIMIT:
        return unknown("forward limit")
    for (body,) in parts:
        x = json.loads(body)
        if x["status"] in ("failed", "local_failed"):
            continue
        a, b = x.get("incoming"), x.get("outgoing")
        if not a or not b:
            halt(pre, "unidentified forward side")
            continue
        if a not in addresses and b not in addresses:
            continue
        t = x.get("receipt")
        if (
            not a
            or not b
            or not t
            or x["status"] != "settled"
            or not x.get("resolution")
            or x.get("across_pause")
            or x.get("in_flight")
        ):
            halt(t or pre, "missing ordering or unresolved part")
        else:
            events.append(
                dict(
                    at=t,
                    end=x["resolution"],
                    incoming=addresses.get(a),
                    outgoing=addresses.get(b),
                    out=x["out_msat"],
                    fee=x["fee_msat"],
                    **{"in": x["in_msat"]},
                )
            )
    return compare(facts, prior, events, cutoff)
