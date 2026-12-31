"""Additive schema. OBS-02's health schema and PRAGMA user_version remain untouched."""

import obs_codec as codec
import json, time
from observations import Storage, Binding, WINDOW

NS = 10**9
PERIOD = {"forwards": 5, "liquidity": 60, "policy": 60, "stream": 0}


def pack(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True)


def transport(obj):
    if type(obj) == int and abs(obj) > 2**53 - 1:
        return str(obj)
    if isinstance(obj, dict):
        return {k: transport(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [transport(v) for v in obj]
    return obj


def migrate(db, binding, budget, now):
    for sql in [
        "create table live_state(version integer,binding text,mode text,rev integer,epoch integer,since integer,boundary integer,budget integer,session integer)",
        "create table live_feeds(name text primary key,ok integer,event integer,cadence real,issue text,progress text)",
        "create table live_gaps(id integer primary key,feed text,start integer,stop integer,reason text)",
        "create index live_gap_time on live_gaps(start)",
        "create table live_parts(id integer primary key,epoch integer,ref text,first integer,seen integer,status text,body text,unique(epoch,ref))",
        "create index live_seen on live_parts(seen)",
        "create index live_pending on live_parts(status,id)",
        "create table live_history(id integer primary key,part integer,at integer,body text)",
        "create index live_part_changes on live_history(part,id)",
        "create table live_samples(id integer primary key,started integer,at integer,reason text,delay real,policies integer)",
        "create index live_time on live_samples(at)",
        "create table live_channels(id integer primary key,ref text,start integer,stop integer,body text)",
        "create index live_span on live_channels(ref,start)",
        "create index live_ref on live_channels(ref,id)",
        "create index live_started on live_samples(started)",
        "create index live_current on live_channels(stop)",
        "create table live_verified(id integer primary key,at integer,body text)",
    ]:
        db.execute(sql)
    db.execute(
        "insert into live_state values(1,?,'running',1,1,?,?,?,1)",
        (binding, now, now, budget),
    )
    for name in PERIOD:
        db.execute("insert into live_feeds(name,progress) values(?,'{}')", (name,))


def state(db, binding):
    if not db.execute("select 1 from sqlite_master where name='live_state'").fetchone():
        return None
    r = dict(db.execute("select * from live_state").fetchone())
    if r["version"] not in (1, 2):
        raise Storage("Unsupported live observation schema")
    if r["binding"] != binding:
        raise Binding()
    return r


def gap(db, name, now, reason, start=None):
    if (
        name == "forwards"
        and db.execute(
            "select 1 from sqlite_master where name='forward_checks'"
        ).fetchone()
    ):
        # A partial page is not a lower bound for loss discovered later.
        prior = codec.latest(db, now)
        if prior and reason != "paused":
            start = min(prior[1] + 1, start if start is not None else now)
        elif not prior and reason != "paused":
            start = db.execute("select boundary from live_state").fetchone()[0]
    row = db.execute(
        "select * from live_gaps where feed=? and stop is null", (name,)
    ).fetchone()
    if row and row["reason"] == reason:
        return
    if row:
        db.execute("update live_gaps set stop=? where id=?", (now, row["id"]))
    db.execute(
        "insert into live_gaps(feed,start,reason) values(?,?,?)",
        (name, start if start is not None else now, reason),
    )
    db.execute("update live_feeds set issue=? where name=?", (reason, name))


def feed(db, name):
    row = dict(db.execute("select * from live_feeds where name=?", (name,)).fetchone())
    row["progress"] = json.loads(row["progress"])
    return row


def success(db, name, now, progress, changed=False, issue=None):
    old = feed(db, name)
    delta = (now - old["ok"]) / NS if old["ok"] else None
    if delta is not None and (
        delta < 0 or (PERIOD[name] and delta > 1.5 * PERIOD[name])
    ):
        gap(
            db,
            name,
            now,
            "clock uncertain" if delta < 0 else "delayed check",
            old["ok"],
        )
    if (
        name == "forwards"
        and db.execute(
            "select 1 from sqlite_master where name='decision_state'"
        ).fetchone()
    ):
        # A scan is known only at commit time. Its safe horizon precedes both
        # native high-water reads. LND settlement history has no receipt order.
        db.execute(
            "create table if not exists forward_checks(known integer primary key, through integer)"
        )
        if (
            (delta is None or delta > 0)
            and not issue
            and not any(
                progress.get(k)
                for k in (
                    "offered_start",
                    "offset",
                    "end",
                    "reset",
                    "uncertain",
                    "through",
                )
            )
            and all(
                type(progress.get(idx)) is int
                and progress[idx] == progress.get(idx + "_high")
                for idx in ("created", "updated")
            )
        ):
            through = min(now, progress.get("clock", now))
            if (
                through > 0
                and db.execute("select enabled from decision_state").fetchone()[0]
            ):
                codec.add_check(db, now, through)
        if codec.exists(db, "check_blocks"):
            codec.expire_checks(db, now - WINDOW * NS)
        db.execute(
            "delete from forward_checks where known in (select known from forward_checks where known<? limit 64)",
            (now - WINDOW * NS,),
        )
    db.execute("update live_gaps set stop=? where feed=? and stop is null", (now, name))
    db.execute(
        "update live_feeds set ok=?,event=?,cadence=?,issue=?,progress=? where name=?",
        (now, now if changed else old["event"], delta, issue, pack(progress), name),
    )


def interrupt(db, cut, ref=None):
    """Keep immutable offer history. OBS-03 excludes interrupted from pending."""
    db.execute(
        """update live_parts set status='interrupted',
        body=json_set(body,'$.status','interrupted','$.last_status',status,
        '$.interrupted',?,'$.across_pause',json(?))
        where status in ('offered','unknown') and seen<=? and (? is null or ref=?)""",
        (cut, "true" if ref is None else "false", cut, ref, ref),
    )


def attempt_evidence(f, samples):
    """Associate by receipt, never by resolution. No interpolation or fee inference."""
    t = f.get("receipt")
    if not t:
        return None
    for prior, following in zip(samples, samples[1:]):
        if not (prior[1] < t < following[0] and following[1] - prior[0] <= 10 * NS):
            continue
        result = dict(before=prior[1], after=following[1],
                      beforeStart=prior[0], afterStart=following[0])
        for side in ("incoming", "outgoing"):
            key = f.get(side)
            a, b = prior[2].get(key), following[2].get(key)
            if not a or not b or a["generation"] != b["generation"]:
                continue
            fields = ["capacity", "owned", "spendable", "receivable"]
            if side == "outgoing":
                fields += ["base", "ppm"]
            result[side] = dict(channel=key, generation=a["generation"],
                                before={k: a[k] for k in fields},
                                after={k: b[k] for k in fields})
        if "incoming" in result or "outgoing" in result:
            return result
    return None


def accept(db, s, ref, f, now, origin, initial=False, samples=()):
    """Append local knowledge. Never rewrite a previous observation or infer a receipt."""
    old = db.execute(
        "select * from live_parts where epoch=? and ref=?", (s["epoch"], ref)
    ).fetchone()
    at = f.get("receipt") or f.get("native")
    if ref.startswith("c:"):
        end = f.get("resolution")
        if f["status"] != "offered" and (at or 0) < s["boundary"]:
            # [resume, pause). Never enrich an old record from a paused outcome.
            if not end or end < s["boundary"]:
                return False
            initial = True
        if end and (end < s["boundary"] or (at and end < at)):
            return False
        if old and old["status"] == "interrupted" and f["status"] == "unknown":
            return False
    if not old and not initial and (not at or at < s["boundary"]):
        return False
    if old:
        prior = json.loads(old["body"])
        if initial and origin == "pending at baseline":
            return False
        if (
            prior.get("status") in ("settled", "failed", "local_failed")
            and f.get("status") == "offered"
            and ref.startswith("s:")
            and not prior.get("receipt")
            and at
            and at <= prior.get("resolution", 0)
        ):
            f = dict(
                prior,
                **{
                    k: v for k, v in f.items() if v is not None and prior.get(k) is None
                },
                out_of_order=True,
            )
        if (
            prior.get("receipt")
            and f.get("receipt")
            and prior["receipt"] != f["receipt"]
        ):
            raise Binding()
        if prior["status"] in ("settled", "failed", "local_failed"):
            if f["status"] in ("unknown", "offered"):
                return False
            if prior["status"] != f["status"]:
                raise Binding()
        if f["status"] == "unknown" and prior["status"] == "offered":
            return False
        merged = prior | {k: v for k, v in f.items() if v is not None}
        if prior["status"] == "interrupted":
            merged["continuity"] = (
                "pending reconfirmed"
                if f["status"] == "offered"
                else "resolution observed after interruption"
            )
        if "attempt" in prior and any(
            merged.get(side) != prior.get(side) for side in ("incoming", "outgoing")
        ):
            merged.pop("attempt", None)
        if merged == prior:
            return False
        f = merged
        if prior.get("known") and f.get("receipt") and not prior.get("receipt"):
            f["out_of_order"] = True
        if old["seen"] < s["boundary"]:
            f["across_pause"] = True
    else:
        f = dict(f, in_flight=initial, late=bool(at and now - at > 10 * NS))
        if ref.startswith("c:") and not initial and not f["late"]:
            evidence = attempt_evidence(f, samples)
            if evidence and evidence["beforeStart"] >= s["boundary"]:
                f["attempt"] = evidence
    f["origin"] = origin
    if f["status"] in ("failed", "settled", "local_failed"):
        f.setdefault("known", now)
    if f["status"] != "settled":
        f["fee_msat"] = None
    body = pack(f)
    if old:
        key = old["id"]
        db.execute(
            "update live_parts set seen=?,status=?,body=? where id=?",
            (now, f["status"], body, key),
        )
    else:
        key = db.execute(
            "insert into live_parts(epoch,ref,first,seen,status,body) values(?,?,?,?,?,?)",
            (s["epoch"], ref, now, now, f["status"], body),
        ).lastrowid
    db.execute("insert into live_history(part,at,body) values(?,?,?)", (key, now, body))
    return True


def record(db, rows, started, now, reason, delay, policy_ok):
    if started > now:
        gap(db, "liquidity", now, "clock uncertain", started)
    prev = {
        r["ref"]: r
        for r in db.execute("select * from live_channels where stop is null")
    }
    changed = prices = False
    for i, x in enumerate(rows):
        ref = x["generation"] or "unknown:" + str(i)
        old = prev.pop(ref, None)
        raw = pack(x)
        if old and x["generation"] and old["body"] == raw:
            continue
        if old:
            db.execute("update live_channels set stop=? where id=?", (now, old["id"]))
        before = json.loads(old["body"]) if old else {}
        prices |= any(
            x.get(k) != before.get(k)
            for k in ("enforced", "local", "remote_policy", "gossip_in", "gossip_out")
        )
        db.execute(
            "insert into live_channels(ref,start,body) values(?,?,?)", (ref, now, raw)
        )
        changed = True
    for old in prev.values():
        db.execute("update live_channels set stop=? where id=?", (now, old["id"]))
    db.execute(
        "insert into live_samples(started,at,reason,delay,policies) values(?,?,?,?,?)",
        (started, now, reason, delay, policy_ok),
    )
    success(db, "liquidity", now, {}, changed or bool(prev))
    if policy_ok:
        success(db, "policy", now, {}, prices)
    else:
        gap(db, "policy", now, "gossip unavailable")


def associated(db, scid, t):
    if not scid:
        return None
    matches = []
    read = codec.channel_reader(db)
    for row in db.execute(
        "select id,body from live_channels where start<=? and (stop is null or stop>?)",
        (t, t),
    ):
        x = json.loads(read(*row))
        if scid == x["scid"] or scid in x["aliases"]:
            matches.append(x)
    if len(matches) == 1 and matches[0]["generation"]:
        return matches[0]


def verification(db, x, t):
    cid = x["channel_id"]
    result = dict(reason="No eligible prior verification")
    if not cid:
        return dict(reason="Unknown channel ID")
    # Callbacks before this build did not record availability. Never assume
    # their insertion time. Restrict hot-path lookups to the freshness window.
    matches = db.execute(
        """select at,body from live_verified where at between ? and ?
        and json_extract(body,'$.channel')=? order by at desc limit 2""",
        (t - 90 * NS, t - 1, cid),
    ).fetchall()
    if not matches:
        return result
    at = matches[0]["at"]
    if len(matches) > 1 and matches[1]["at"] == at:
        return dict(reason="Simultaneous verifications")
    v = json.loads(matches[0]["body"])
    if v.get("direction") != "outgoing" or not at <= v.get("available", 0) < t:
        return dict(reason="Verification timing or direction unconfirmed")
    if db.execute(
        "select 1 from live_gaps where feed='policy' and start<=? and (stop is null or stop>=?)",
        (t, at),
    ).fetchone():
        return dict(reason="Policy coverage gap")
    spans = db.execute(
        """select id,ref,start,stop,body from live_channels where start<=? and
        (stop is null or stop>?) order by start""", (t, at),
    )
    read = codec.channel_reader(db)
    edge = at
    for row in spans:
        observed = json.loads(read(row["id"], row["body"]))
        if observed.get("channel_id") != cid:
            continue
        if (
            codec.channel_ref(db, row["ref"]) != x["generation"]
            or observed["peer"] != x["peer"]
            or max(at, row["start"]) != edge
        ):
            return dict(reason="Ambiguous funding generation")
        edge = row["stop"] or t + 1
    if edge <= t:
        return dict(reason="Unproven channel continuity")
    return dict(v, at=at, age=(t - at) / NS, source="Zeus verified local policy")


def terms(x):
    return {k: x.get(k) for k in ("enforced", "local", "gossip_out")}


def context(db, f):
    t = f.get("receipt")
    out = dict(quality="unknown receipt or ordering")
    if not t or f.get("in_flight") or f.get("across_pause"):
        return out
    pre = db.execute(
        "select * from live_samples where at<? order by at desc limit 1", (t,)
    ).fetchone()
    post = db.execute(
        "select * from live_samples where started>? order by at limit 1", (t,)
    ).fetchone()
    if post:
        out["after"] = post["at"]
    if db.execute("select 1 from live_samples where at=?", (t,)).fetchone():
        return out
    if db.execute(
        "select 1 from live_samples where started>at and at<=? and started>=?", (t, t)
    ).fetchone():
        return out
    if not pre or not post:
        return out | dict(quality="missing prior or following sample")
    a, b = pre["at"], post["at"]
    out["age"] = (t - a) / NS
    if max(t - a, b - t) > 90 * NS:
        return out | dict(quality="stale")
    if (
        db.execute(
            "select 1 from live_samples where started<=? and at>=? limit 1", (t, t)
        ).fetchone()
        or db.execute(
            "select 1 from live_gaps where min(start,coalesce(stop,?))<=? and (stop is null or max(start,stop)>=?) limit 1",
            (b, b, a),
        ).fetchone()
    ):
        return out | dict(quality="gap or uncertain ordering")
    for k in ("incoming", "outgoing"):
        x = associated(db, f.get(k), a)
        y = associated(db, f.get(k), b)
        if (
            not x
            or not y
            or x["generation"] != y["generation"]
            or not x["peer"]
            or x["peer"] != y["peer"]
        ):
            return out | dict(quality="generation uncertain")
        out[k] = dict(
            before=x["outbound" if k == "outgoing" else "inbound"],
            after=y["outbound" if k == "outgoing" else "inbound"],
        )
        if k == "outgoing":
            if f.get("known", t) < t:
                return dict(quality="clock uncertain")
            out.update(
                prior=terms(x),
                following=terms(y),
                verified=verification(db, x, t),
                following_age=(b - t) / NS,
            )
            price = x["enforced"] or x["local"] or {}
            if (
                f.get("out_msat") is not None
                and pre["policies"]
                and None not in (price.get("ppm"), price.get("base"))
            ):
                out["pricing"] = price
            else:
                out["refused"] = "Missing amount, policy coverage, base or ppm"
    return out | dict(quality="bracketed observations", before=a)


def reusable(db):
    return db.execute("pragma freelist_count").fetchone()[0] * db.execute("pragma page_size").fetchone()[0]


# Payload quotas for disposable diagnostics only. A route is a search candidate.
# Actual payments, job receipts, policies, fee calculations, linked samples and
# the whole forwarding ledger are deliberately absent from this allowlist.
ROLLING = {
    "decisions": ("""case when kind='route summary' then 'previews'
                    when kind='route' then case when json_extract(body,'$.mode')='estimate'
                    then 'previews' else 'routes' end end""", {"previews": 2, "routes": 8}),
    "market_events": ("case when typeof(body)='blob' then case when substr(body,1,1)=x'00' then 'pings' end else case when json_extract(body,'$.kind')='ping' then 'pings' end end",
                      {"pings": 3}),
}


def rolling_plan(db, table, remaining, cursor, limit=512):
    """Walk immutable insertion IDs newest first in bounded read transactions."""
    category, _ = ROLLING[table]
    rows = db.execute(f"""select id,{category},length(cast(body as blob)) from {table}
                          where id<? order by id desc limit ?""", (cursor, limit)).fetchall()
    cut = {}
    for key, name, size in rows:
        if name in remaining:
            remaining[name] -= size
            if remaining[name] < 0:
                cut[name] = key
                del remaining[name]
    return (rows[-1][0] if remaining and len(rows) == limit else 0), cut


def roll_oldest(db, table, cut, cursor, limit=256):
    """Recheck the allowlist under the writer lock. Never delete an entire ID range."""
    category, _ = ROLLING[table]
    rows = db.execute(f"""select id,{category} from {table}
                          where id>? and id<=? order by id limit ?""",
                      (cursor, max(cut.values()), limit)).fetchall()
    victim = [(key,) for key, name in rows if key <= cut.get(name, -1)]
    if victim:
        db.executemany(f"delete from {table} where id=?", victim)
    return (rows[-1][0] if len(rows) == limit else 0), len(victim)


def prune(db, now):
    # Old private snapshots keep their original expiry, even without a forecast worker.
    for (table,) in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('shadow_days','shadow_actions')"
    ).fetchall():
        db.execute(f"DELETE FROM {table} WHERE start<?", (now - WINDOW * NS,))
    cutoff = now - WINDOW * NS
    codec.expire(db, "channel", db.execute(
        "select id,body from live_channels where stop<? limit 256", (cutoff,)).fetchall())
    for table, col in [
        ("live_samples", "at"),
        ("live_verified", "at"),
        ("live_gaps", "stop"),
    ]:
        db.execute(
            f"delete from {table} where id in (select id from {table} where {col}<? limit 256)",
            (cutoff,),
        )
    for r in db.execute(
        "select id from live_parts where seen<? and status not in ('offered','unknown') limit 128",
        (cutoff,),
    ).fetchall():
        db.execute("delete from live_history where part=?", r)
        db.execute("delete from live_parts where id=?", r)


def overview(db, s, fork, detail=None):
    now = time.time_ns()
    out = {k: s[k] for k in ("mode", "rev", "since", "boundary", "budget")}
    out.update(reusable=reusable(db), feeds=[], parts=[], channels=[], backend="LND" if fork else "CLN")
    for name, target in PERIOD.items():
        if name == "stream" and not fork:
            continue
        f = feed(db, name)
        p = f.pop("progress")
        if name == "forwards":
            out["progress"] = {
                k: p[k]
                for k in (
                    "created",
                    "updated",
                    "created_high",
                    "updated_high",
                    "through",
                    "created_hole",
                    "updated_hole",
                )
                if k in p
            }
            out["boundary_issue"] = p.get("legacy") or (
                "OBS-03 initial boundary unverified"
                if not fork and "scan_boundary" not in p and "created" in p
                else None
            )
            out["coverage"] = (
                "index reset"
                if p.get("reset")
                else "awaiting check"
                if not f["ok"]
                else "catching up"
                if f["issue"] == "catching up"
                else "incomplete · " + p["uncertain"]
                if p.get("uncertain")
                else "settlement history only"
                if fork
                else "retained indexes scanned"
            )
        if p.get("reset"):
            f["issue"] = "index reset"
        lag = (now - f["ok"]) / NS if f["ok"] else None
        status = s["mode"]
        if status == "running":
            status = (f["issue"] if f["issue"] != "catching up" else None) or (
                "starting"
                if lag is None
                else "stale"
                if lag < 0 or lag > 1.5 * (target or 5)
                else "healthy · idle"
                if not f["event"] or f["event"] < f["ok"]
                else "healthy"
            )
        table = {
            "liquidity": "live_samples",
            "policy": "live_samples where policies=1",
            "stream": "live_parts where ref like 's:%'",
            "forwards": "live_parts where ref not like 's:%'",
        }[name]
        out["feeds"].append(
            dict(
                **f,
                lag=lag,
                status=status,
                target=target,
                count=db.execute("select count(*) from " + table).fetchone()[0],
                gaps=db.execute(
                    "select count(*) from live_gaps where feed=?", (name,)
                ).fetchone()[0],
            )
        )
    out["pending"] = (
        db.execute(
            "select count(*) from live_parts where status='offered' and seen>=?",
            (s["boundary"],),
        ).fetchone()[0]
        if s["mode"] == "running"
        else 0
    )
    out["gaps"] = [
        dict(x) for x in db.execute("select * from live_gaps order by id desc limit 8")
    ]
    for x in db.execute("select * from live_parts order by seen desc,id desc limit 30"):
        f = json.loads(x["body"])
        f["source"] = (
            "HTLC stream"
            if x["ref"].startswith("s:")
            else "Settlement history"
            if x["ref"].startswith("h:")
            else "CLN forwards"
        )
        if x["status"] in ("offered", "unknown") and (
            s["mode"] != "running" or x["seen"] < s["boundary"]
        ):
            f.update(last_status=x["status"], status="interrupted", across_pause=True)
        f.update(first=x["first"], seen=x["seen"], id=x["id"])
        if detail == x["id"]:
            f["context"] = context(db, f)
            f["history"] = [
                dict(at=r["at"], status=json.loads(r["body"])["status"])
                for r in db.execute(
                    "select * from live_history where part=? order by id limit 32",
                    (detail,),
                )
            ]
        out["parts"].append(f)
    sample = db.execute(
        "select * from live_samples order by id desc limit 1"
    ).fetchone()
    if sample:
        out["sample"] = dict(sample)
    read = codec.channel_reader(db)
    for x in db.execute(
        "select * from live_channels where stop is null order by id desc limit 250"
    ):
        c = json.loads(x["body"])
        prior = (
            db.execute(
                "select * from live_channels where ref in (?,?) and id<? order by id desc limit 1",
                (x["ref"], codec.packed_ref(db, x["ref"]), x["id"]),
            ).fetchone()
            if c["generation"]
            else None
        )
        c.update(start=x["start"], stop=x["stop"])
        if prior:
            p = json.loads(read(prior["id"], prior["body"]))
            c["changes"] = {
                k: p.get(k)
                for k in (
                    "owned",
                    "outbound",
                    "inbound",
                    "local",
                    "remote_policy",
                    "gossip_in",
                    "gossip_out",
                    "enforced",
                    "state",
                    "scid",
                    "connected",
                )
                if p.get(k) != c.get(k)
            }
            c["previous"] = db.execute(
                "select max(at) from live_samples where at<?", (x["start"],)
            ).fetchone()[0]
        out["channels"].append(c)
    out["ended"] = []
    for r in db.execute(
        "select * from live_channels c where stop is not null and not exists(select 1 from live_channels n where n.ref=c.ref and n.start=c.stop) order by stop desc"
    ):
        # A span may end at the boundary between packed and recent rows.
        ref = codec.channel_ref(db, r["ref"])
        other = ref if isinstance(r["ref"], bytes) else codec.packed_ref(db, ref)
        if db.execute("select 1 from live_channels where ref=? and start=?", (other, r["stop"])).fetchone():
            continue
        ended = json.loads(read(r["id"], r["body"]))
        out["ended"].append(dict(at=r["stop"], generation=ended["generation"], scid=ended["scid"]))
        if len(out["ended"]) == 20:
            break
    out["verified"] = [
        dict(at=r["at"], **json.loads(r["body"]))
        for r in db.execute("select * from live_verified order by id desc limit 8")
    ]
    return transport(out)
