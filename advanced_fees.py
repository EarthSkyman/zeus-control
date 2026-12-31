"""Advanced Fees. Separate per-node policy, review clocks, movement windows and batch journal."""
from contextlib import closing
import hashlib
import json
import secrets
import sqlite3
import sys
import time

import decision_trace as audit
import economics
from native import MAX_HOURS, MAX_INT, MAX_POLICY, need, number
import strategies


DEFAULTS = dict(intervalHours=24, intervalMinutes=0, limitSpeed=False, windowHours=24, stepPercent=25,
                baseStep=50, ppmStep=2, compensate=False, target=50, floor=10, ceiling=100,
                low=200, high=500, model=3, progressive=False, interpolation=0, jointFit=False, jointPoints=8,
                deviation=20, steepness=1, lowerBand=25, upperBand=75,
                baseAdjustment=0, ppmAdjustment=0)
TICK, BATCH_TICK = object(), object()
ACTIONS = (TICK, BATCH_TICK, "advanced_fee_preview", "advanced_fee_enable", "advanced_fee_save",
           "advanced_fee_exclude", "advanced_fee_batch")


def review_seconds(cfg):
    return cfg["intervalHours"] * 3600 + cfg["intervalMinutes"] * 60


def settings(values):
    for field in ("limitSpeed", "compensate", "progressive", "jointFit"):
        need(type(values[field]) is bool, "Invalid Advanced Fees toggle.")
    number(values["intervalHours"], 0, MAX_HOURS)
    number(values["intervalMinutes"], 0, 59)
    need(review_seconds(values) >= 60, "Set a review interval of at least one minute.")
    need(review_seconds(values) <= MAX_INT, "Review interval is too long.")
    number(values["windowHours"], 1, MAX_HOURS)
    number(values["stepPercent"], 0, MAX_INT)
    for field in ("baseStep", "ppmStep"):
        number(values[field])
    for lower, upper in (("low", "high"), ("floor", "ceiling")):
        number(values[lower])
        number(values[upper], values[lower], MAX_POLICY)
    need(type(values["model"]) is int and values["model"] in (3, 9), "Choose Zeus 3 or Zeus 9.")
    economics.check_interpolation(values["interpolation"])
    number(values["jointPoints"], 1, 15)
    for field in ("target", "deviation"):
        need(type(values[field]) in (int, float) and 0 <= values[field] <= 100,
             "Central percentile and maximum deviation must be between 0 and 100.")
    number(values["lowerBand"], 0, 99)
    number(values["upperBand"], 1, 100)
    need(values["lowerBand"] < values["upperBand"], "Lower threshold must be below upper threshold.")
    for field in ("baseAdjustment", "ppmAdjustment"):
        need(type(values[field]) in (int, float) and -100 <= values[field] <= MAX_POLICY,
             "Enter a fee adjustment between −100% and 4,294,967,295%.")
    exponent = values["steepness"]
    need(type(exponent) in (int, float) and 0 < exponent <= sys.float_info.max,
         "Steepness must be a positive finite number.")
    return {key: values[key] for key in DEFAULTS}


def exists(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()


def profile(db, node):
    if exists(db, "advanced_fees"):
        row = db.execute("SELECT enabled,revision,due,body FROM advanced_fees WHERE node=?", (node,)).fetchone()
        if row:
            saved = json.loads(row[3])
            # Older profiles use the original fit and independent fee thresholds.
            for key in ("interpolation", "jointFit", "jointPoints", "lowerBand", "upperBand",
                        "baseAdjustment", "ppmAdjustment", "intervalMinutes"):
                saved.setdefault(key, DEFAULTS[key])
            return dict(saved, enabled=bool(row[0]), revision=row[1], due=row[2])
    return dict(DEFAULTS, enabled=False, revision=0, due=None, channels=[], peers=[], budgets={}, checked={})


def persist(db, node, policy):
    db.execute("""CREATE TABLE IF NOT EXISTS advanced_fees(
        node TEXT PRIMARY KEY, enabled INTEGER, revision INTEGER, due INTEGER, body TEXT)""")
    body = {k: v for k, v in policy.items() if k not in ("revision", "enabled", "due")}
    db.execute("INSERT OR REPLACE INTO advanced_fees VALUES (?,?,?,?,?)",
               (node, int(policy["enabled"]), policy["revision"], policy["due"], json.dumps(body)))


def thresholds(cfg):
    return [cfg["lowerBand"], cfg["upperBand"]]


def preview(snapshot, policy, cfg, now, curve_channel=None):
    band = thresholds(cfg)
    from manager import eligibility
    channels = snapshot.channels
    groups, _ = economics.peer_policies(snapshot, {c["peer"] for c in channels.values()})
    rows = []
    for key, c in channels.items():
        own = c.get("policy") or {}
        cap, balance = c["capacity"], c.get("owned")
        ratio = (100 * balance / cap if type(cap) is int and type(balance) is int
                 and cap > 0 and 0 <= balance <= cap else None)
        target = cfg["target"]
        if cfg["progressive"] and cfg["deviation"]:
            target = economics.adjusted_percentile(ratio, cfg, band) if ratio is not None else None
        row = dict(id=key, peer=c["peer"], scid=c.get("scid"), capacity=cap, outbound=ratio,
                   percentile=target, base=own.get("base"), ppm=own.get("ppm"))
        reason = eligibility(snapshot, key, True, True)
        if c.get("private") or c.get("closure") or c.get("quarantined") or not c.get("scid"):
            reason = "Private, protected or inactive"
        if row["base"] == row["ppm"] == 0:
            reason = "Zero fee protected"
        if key in policy["channels"] or c["peer"] in policy["peers"]:
            reason = "Excluded"
        if not snapshot.caps.get("fees"):
            reason = "Fee updates unavailable"
        if not reason and not all(type(own.get(k)) is int for k in ("minimum", "maximum", "base", "ppm")):
            reason = "Incomplete policy"
        if not reason and target is None:
            reason = "Outbound balance unavailable"
        budget = None
        if reason:
            row["reason"] = reason
        else:
            if cfg["limitSpeed"]:
                saved = policy["budgets"].get(key)
                if saved and now < saved["start"] + cfg["windowHours"] * 3600:
                    row["reset"] = saved["start"] + cfg["windowHours"] * 3600
                    budget = saved
                else:
                    budget = economics.fee_allowance(own, cfg)
            curve = (ratio, cfg, band) if ratio is not None else None
            row.update(economics.market_quote(c, groups[c["peer"]], target, cfg["ceiling"], cfg["floor"],
                                              cfg["low"], cfg["high"], budget, cfg["compensate"],
                                              model=cfg["model"], curve=curve, include_graph=key == curve_channel,
                                              adjustments=(cfg["baseAdjustment"], cfg["ppmAdjustment"])))
        inputs = dict(cfg, central=cfg["target"], target=target, outbound=ratio)
        audit.fee(key, c, groups.get(c["peer"], ()), inputs, budget, row)
        rows.append(row)
    return rows


def batch_for(db, node):
    if exists(db, "advanced_fee_batches"):
        row = db.execute("SELECT body FROM advanced_fee_batches WHERE node=?", (node,)).fetchone()
        if row:
            return json.loads(row[0])
    return {}


def reserved(db, node):
    return profile(db, node)["enabled"] or batch_for(db, node).get("active", False)


def summary(batch):
    return {k: v for k, v in batch.items() if k not in ("items", "job")}


def save_batch(db, node, batch, message=None):
    if message:
        batch.update(active=False, items=[], message=message)
    db.execute("""CREATE TABLE IF NOT EXISTS advanced_fee_batches(
        node TEXT PRIMARY KEY, active INTEGER, body TEXT)""")
    db.execute("INSERT OR REPLACE INTO advanced_fee_batches VALUES (?,?,?)",
               (node, int(batch["active"]), json.dumps(batch)))


def receipt(db, node, batch):
    row = db.execute("SELECT json_extract(body,'$.status') FROM jobs WHERE id=?", (batch.pop("job"),)).fetchone()
    if not row or row[0] != "settled":
        save_batch(db, node, batch, "Stopped. Check the last fee operation.")
        return
    batch["done"] += 1
    save_batch(db, node, batch, None if batch["items"] else "Finished.")


def status(home, node):
    with closing(sqlite3.connect(home / "control.sqlite")) as db:
        return dict(enabled=profile(db, node)["enabled"], batch=summary(batch_for(db, node)))


def stop(db, node, request):
    batch = batch_for(db, node)
    with db:
        if request["action"] == "advanced_fee_cancel":
            need(batch.get("active") and request.get("id") == batch["id"], "Batch changed.")
        else:
            previous = profile(db, node)
            if previous["enabled"]:
                db.execute("UPDATE advanced_fees SET enabled=0,due=NULL,revision=revision+1 WHERE node=?", (node,))
                audit.fee_revision(previous, committed=True, enabled=False)
        if batch.get("active"):
            save_batch(db, node, batch, "Cancelled.")
    return summary(batch)


@audit.boundary
def monitor_advanced_fees(home, node, factory):
    from manager import fee_work
    with closing(sqlite3.connect((home/"control.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
        if batch_for(db, node).get("active"):
            return fee_work(node, factory, BATCH_TICK)
        saved = profile(db, node)
        if saved["enabled"] and saved["due"] <= time.time():
            return fee_work(node, factory, TICK)


def ticket(node, revision, items, batch, at, band):
    terms = ["advanced fees", node, revision, items, batch.get("id"), at, band]
    return hashlib.sha256(json.dumps(terms).encode()).hexdigest()


def handle(m, r, s, rows, blocked):
    from manager import plan, switch_off_fee_schedule
    db, node, action, now = m.db, s.owner, r["action"], int(time.time())
    need(r.get("node") == node, "Node changed. Refresh first.")
    policy, batch = profile(db, node), batch_for(db, node)
    revision = policy["revision"]
    manual = action is BATCH_TICK
    if manual:
        if not batch.get("active"):
            return {}
        with db:
            if batch.get("job"):
                receipt(db, node, batch)
                if not batch["active"]:
                    return {}
            if not batch["started"] <= now < batch["expires"] or batch["revision"] != revision:
                save_batch(db, node, batch, "Expired or settings changed. Preview again.")
                return {}
    if action is TICK and (batch.get("active") or not policy["enabled"] or now < policy["due"]):
        return {}
    if action in ("advanced_fee_enable", "advanced_fee_batch"):
        need(not batch.get("active"), "Finish or cancel the current Advanced Fees batch.")
    if action in ("advanced_fee_enable", "advanced_fee_batch", "advanced_fee_save", "advanced_fee_exclude"):
        need(r.get("revision") == revision, "Advanced Fees changed. Refresh first.")
    cfg = settings(policy)
    if action in ("advanced_fee_preview", "advanced_fee_save"):
        cfg = settings({k: r.get(k, v) for k, v in cfg.items()})
    band = thresholds(cfg)
    ticket_band = band if cfg["progressive"] else None
    if action in ("advanced_fee_save", "advanced_fee_exclude"):
        if action == "advanced_fee_save":
            need(all(k in r for k in cfg), "Review all Advanced Fees settings.")
            if policy["enabled"]:
                need(r.get("confirm") is True, "Confirm changes to active Advanced Fees.")
                need(not cfg["progressive"] or r.get("band") == band, "Thresholds changed. Preview again.")
                if policy["limitSpeed"] and not cfg["limitSpeed"]:
                    policy["checked"] = {}
                    policy["due"] = now
                if review_seconds(policy) != review_seconds(cfg):
                    policy["due"] = now
            policy.update(cfg)
        else:
            key, scope, exclude = r.get("key"), r.get("scope"), r.get("exclude")
            need(type(exclude) is bool and scope in ("channels", "peers") and isinstance(key, str),
                 "Review the exclusion.")
            need(key in (s.channels if scope == "channels" else {c["peer"] for c in s.channels.values()}),
                 "Refresh the channel list.")
            selected = set(policy[scope])
            (selected.add if exclude else selected.discard)(key)
            policy[scope] = sorted(selected)
        with db:
            if batch.get("active"):
                save_batch(db, node, batch, "Settings changed.")
            persist(db, node, dict(policy, revision=revision+1))
        audit.fee_revision(policy, committed=True)
        return {}

    audit.fee_revision(policy, cfg)
    quotes = preview(s, policy, cfg, now, r.get("curveChannel") if action == "advanced_fee_preview" else None)
    eligible = {x["id"]: x for x in quotes if not x.get("reason")}
    items = sorted([[q[k] for k in ("id", "peer", "base", "ppm", "nextBase", "nextPpm")]
                    for q in eligible.values() if q["change"]])
    ready = bool(not blocked and s.caps.get("fees") and not any(k.startswith("warning") for k in s.info)
                 and m.sync and m.sync(s.info))
    if action == "advanced_fee_preview":
        return dict(profile=policy, quotes=quotes, ready=ready, band=band,
                    batch=summary(batch), reviewed=now,
                    ticket=ticket(node, revision, items, batch, now, ticket_band))
    strategies.inactive(db, node, "fees")
    if action == "advanced_fee_enable":
        need(ready and not policy["enabled"] and r.get("confirm") is True and r.get("all_eligible") is True,
             "Confirm Advanced Fees for eligible channels after sync and pending operations.")
        need(all(r.get(k) == v for k, v in cfg.items()) and (not cfg["progressive"] or r.get("band") == band),
             "Settings or thresholds changed. Preview again.")
        with db:
            switch_off_fee_schedule(db, node, "simple_fees")
            persist(db, node, dict(policy, enabled=True, due=now, revision=revision+1))
        audit.fee_revision(policy, committed=True, enabled=True)
        return {}
    if action == "advanced_fee_batch":
        at = r.get("reviewed")
        need(ready and items and r.get("confirm") is True and type(at) is int and 0 <= now-at <= 180
             and r.get("ticket") == ticket(node, revision, items, batch, at, ticket_band),
             "Preview the current Advanced Fees changes again.")
        batch = dict(id=secrets.token_hex(16), revision=revision, started=now, expires=now+7200, items=items,
                     total=len(items), done=0, skipped=0, active=True, message="Queued.")
        with db:
            save_batch(db, node, batch)
        return summary(batch)
    if not ready:
        audit.stop_reason("waiting for sync or pending operations")
        return {}

    interval = review_seconds(cfg)
    def remaining(key):
        return policy["checked"][key] + interval - now if key in policy["checked"] else 0

    if manual:
        current = {item[0]: item for item in items}
        while batch["items"]:
            item = batch["items"].pop(0)
            if current.get(item[0]) == item:
                due = [eligible[item[0]]]
                break
            batch["skipped"] += 1
        else:
            with db:
                save_batch(db, node, batch, "Finished.")
            return {}
    else:
        due = [v for k, v in eligible.items() if remaining(k) <= 0]
    selected = next((q for q in due if q["change"]), None)
    audit.selected(eligible, due, selected)
    for q in due:
        if not q["change"] or q is selected:
            policy["checked"][q["id"]] = now
    if selected and cfg["limitSpeed"]:
        key = selected["id"]
        if "reset" not in selected:
            policy["budgets"][key] = dict(start=now, **economics.fee_allowance(selected, cfg))
        budget = policy["budgets"][key]
        for field, out in (("base", "nextBase"), ("ppm", "nextPpm")):
            budget[field] = max(0, budget[field] - abs(selected[out] - selected[field]))
    if policy["enabled"]:
        policy["due"] = now + max(0, min((remaining(k) for k in eligible), default=interval))
    with db:
        persist(db, node, policy)
        if not selected:
            return {}
        args = dict(kind="fees", ids=[selected["id"]], base=selected["nextBase"], ppm=selected["nextPpm"])
        curve_label = ""
        if selected.get("anchors"):
            method = "Joint fit · " if cfg["jointFit"] else ""
            curve_label = f"{method}{len(selected['anchors'])}-point · "
        job = dict(id=secrets.token_hex(16), node=node, kind="fees", status="pending", created=now,
                   phase="prepared", message="Advanced Fees updating policy.", args=args,
                   plan=plan(s, args, rows, True), count=1, done=0, fee=0, costs={},
                   details=[("Manual " if manual else "") + f"Advanced Fees · Zeus {cfg['model']} · "
                            f"{curve_label}P{selected['percentile']:.3f} · {selected['scid']}"])
        db.execute("INSERT INTO jobs VALUES (?,?)", (job["id"], json.dumps(job)))
        if manual:
            batch.update(job=job["id"], message="Applying saved fees.")
            save_batch(db, node, batch)
    m.prior, m.wait_left, m.deadline = [], 0, time.monotonic()+20
    result = m.dispatch(job, s, [], True, rows)
    if manual:
        with db:
            receipt(db, node, batch)
        return dict(more=batch["active"])
    if result.get("status") == "settled" and policy["due"] <= now:
        return dict(result, more=True)
    return result
