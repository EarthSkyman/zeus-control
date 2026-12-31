"""Private observation history. A checkpoint and subsequent changes form one as-of view."""

import obs_codec as codec
import json, zlib, collections, time
from live_store import NS
from decision_trace import encode, digest

DAY = 86400 * NS
WINDOW = 180 * DAY
MAX = 16 << 20


def state(db, scope):
    if not db.execute("select 1 from sqlite_master where name='market_state'").fetchone():
        return None
    r = db.execute("select * from market_state").fetchone()
    if not r or r["scope"] != scope or r["version"] != 1:
        raise ValueError("Check observation binding")
    return r


def migrate(db, scope):
    # The profile writer owns the whole transaction, including DDL.
    for sql in (
        "create table market_state(scope text primary key,version integer,enabled integer,rev integer,start integer)",
        "create table market_log(id integer primary key,feed text,at integer,base integer,status text,full integer,body blob)",
        "create index market_at on market_log(feed,at,id)",
        "create index market_base on market_log(feed,base,at)",
        "create table market_feed(name text primary key,checked integer,cadence integer,period integer,status text,gaps integer,cursor text,bytes integer,entries integer)",
        "create table market_events(id integer primary key,seen integer,at integer,peer text,body text,uniqueKey text unique)",
        "create index market_seen on market_events(seen)",
        "create table market_changes(id integer primary key,seen integer,ref text,body text)",
        "create index market_changes_seen on market_changes(seen)",
    ):
        db.execute(sql)
    db.execute("insert into market_state values(?,1,0,0,0)", (scope,))


def pack(data):
    raw = encode(data).encode()
    if len(raw) > MAX:
        raise OverflowError()
    return zlib.compress(raw, 2)


def unpack(b):
    z = zlib.decompressobj()
    raw = z.decompress(b, MAX + 1)
    if len(raw) > MAX or not z.eof:
        raise ValueError("invalid checkpoint")
    return json.loads(raw)


def reconstruct(db, name, at):
    anchor = db.execute(
        "select max(at) from market_log where feed=? and base=1 and at<=?", (name, at)
    ).fetchone()[0]
    data = {}
    status = "unavailable"
    last = None
    read = codec.market_reader(db)
    for i, t, base, status, full, body in db.execute(
        "select id,at,base,status,full,body from market_log where feed=? and at between ? and ? order by at,id",
        (name, anchor or 0, at),
    ):
        if base:
            data = {}
        for k, v in json.loads(read(i, body)).items():
            if v is None:
                data.pop(k, None)
            else:
                data[k] = v
        if full:
            last = t
    return data, status, last


def prepare(prev, items, complete, now, name):
    changes = {}
    partial = not complete
    for k, item in items.items():
        old = prev.get(k, {})
        # A confirmation can change. A transaction ID cannot acquire
        # different spent inputs or outputs in a later scan.
        if name == "transactions" and (
            old.get("conflict")
            or any(key in old and key in item and old[key] != item[key] for key in ("inputs", "outputs"))
        ):
            item = dict(conflict=True)
        if old.get("sourceTime") and (item.get("sourceTime") or 0) < old["sourceTime"]:
            partial = True
            continue
        if k not in prev or item != {
            a: b for a, b in old.items() if a not in ("first", "seen", "since")
        }:
            since = (
                old.get("since", now)
                if name == "peers" and old.get("online") == item.get("online")
                else now
            )
            changes[k] = dict(item, first=old.get("first", now), seen=now, since=since)
    if not partial:
        for k in prev.keys() - items.keys():
            if name == "peers":
                if prev[k]["online"] is not False:
                    changes[k] = dict(online=False, first=prev[k]["first"], seen=now, since=now)
            else:
                changes[k] = None
    return changes, not partial


def record(
    db,
    name,
    now,
    period,
    items=None,
    complete=True,
    issue=None,
    cursor=0,
    events=(),
    delta=False,
    prepared=None,
):
    old = db.execute("select * from market_feed where name=?", (name,)).fetchone()
    cadence = now - old["checked"] if old else None
    if old and cadence <= 0:
        db.execute("update market_feed set gaps=gaps+1,status='clock break' where name=?", (name,))
        return
    gap = bool(old and cadence > (old["period"] * 2 + 10) * NS)
    if name == "peers" and old and cadence > 90 * NS:
        gap = True
    entries = old["entries"] if old else 0
    size = 0
    if issue and items is None:
        status = issue
        body = pack({})
        size = len(body)
        db.execute(
            "insert into market_log(feed,at,base,status,full,body) values(?,?,0,?,0,?)",
            (name, now, status, body),
        )
    elif items is not None:
        if prepared is None:
            prev, _, _ = reconstruct(db, name, now)
            changes, ok = prepare(prev, items or {}, complete and not issue and not delta, now, name)
        else:
            prev, changes, ok = prepared
        if not ok and not delta:
            issue = issue or "partial"
        # Re-anchor even an unchanged state after a visibility break.
        if (
            name == "peers"
            and ok
            and old
            and (gap or old["status"] not in ("current", "empty", "cadence gap"))
        ):
            for k, v in prev.items():
                changes[k] = dict(changes.get(k, v), since=now, seen=now)
        current = prev.copy()
        for k, v in changes.items():
            if v is None:
                current.pop(k, None)
            else:
                current[k] = v
        entries = len(current)
        anchor = db.execute(
            "select max(at) from market_log where feed=? and base=1", (name,)
        ).fetchone()[0]
        base = not anchor or anchor // DAY != now // DAY
        if base:
            _, _, last = reconstruct(db, name, now)
            current = {k: dict(x, seen=max(last or 0, x["seen"])) for k, x in current.items()}
        body = pack(current if base else changes)
        size = len(body)
        status = issue or ("updates" if delta else "current" if entries else "empty")
        if gap and not issue:
            status = "cadence gap"
        db.execute(
            "insert into market_log(feed,at,base,status,full,body) values(?,?,?,?,?,?)",
            (name, now, base, status, ok, body),
        )
    else:
        status = issue or ("current" if events else "empty")
    if name == "peers" and items is not None and not issue and complete:
        for key, x in changes.items():
            if x and x["since"] == now and x["online"] is not None:
                before = prev.get(key)
                duration = (
                    now - before["since"]
                    if before
                    and not gap
                    and old
                    and old["status"] in ("current", "empty", "cadence gap")
                    and before["online"] is not None
                    else None
                )
                event = dict(
                    peer=key,
                    kind="online sample" if x["online"] else "offline sample",
                    reason="current state",
                    at=now,
                    index=None,
                    durationNs=duration,
                    attempt=None,
                )
                codec.insert_event(db, now, event, encode(event), digest(event))
    for e in events:
        raw = encode(e)
        ident = digest([name, e["index"]]) if e["index"] else digest(e)
        n = codec.insert_event(db, now, e, raw, ident)
        size += n * len(raw)
        entries += n
    db.execute(
        "insert or replace into market_feed values(?,?,?,?,?,?,?,?,?)",
        (
            name,
            now,
            cadence,
            period,
            status,
            (old["gaps"] if old else 0) + int(bool(issue or gap)),
            str(cursor),
            size + (old["bytes"] if old else 0),
            entries,
        ),
    )


def expire(db, now):
    more = False
    cut = now - WINDOW
    for (name,) in db.execute("select distinct feed from market_log where at<?", (cut,)).fetchall():
        if not db.execute(
            "select 1 from market_log where feed=? and at=? and base=1", (name, cut)
        ).fetchone():
            data, status, last = reconstruct(db, name, cut)
            data = {k: dict(v, seen=max(v["seen"], last or 0)) for k, v in data.items()}
            blob = pack(data)
            if unpack(blob) != data:
                raise ValueError("boundary verification")
            db.execute(
                "insert into market_log(feed,at,base,status,full,body) values(?,?,1,?,0,?)",
                (name, cut, status, blob),
            )
            if reconstruct(db, name, cut)[0] != data:
                raise ValueError("boundary mismatch")
        keep = db.execute(
            "select max(at) from market_log where feed=? and base and at<=?", (name, cut)
        ).fetchone()[0]
        expired = db.execute("select id,body from market_log where feed=? and at<? limit 512",
                             (name, keep)).fetchall()
        codec.expire(db, "market", expired)
        more |= len(expired) == 512
    for table in ("market_events", "market_changes"):
        more |= (
            db.execute(
                f"delete from {table} where id in (select id from {table} where seen<? limit 512)",
                (cut,),
            ).rowcount
            == 512
        )
    return more


def reliability(db, at):
    buckets = {}
    events = []
    for _, seen, _, _, raw, _ in codec.events(
        db, "where seen<=? order by seen desc,id desc limit 2001", (at,)
    ):
        x = json.loads(raw)
        if x["at"] > at:
            continue
        if x["kind"] == "ping" and x["durationNs"] is not None:
            k = (x["peer"], x["at"] // (300 * NS))
            b = buckets.setdefault(k, dict(peer=k[0], start=k[1] * 300 * NS, count=0, totalNs=0))
            b["count"] += 1
            b["totalNs"] += x["durationNs"]
        else:
            events.append(dict(x, seen=seen))
    return dict(
        events=events[:12], pings=list(buckets.values())[:12], window="latest 2,001 observations"
    )


def chain(rows, transactions):
    """Deduplicate by transaction, not account. Never allocate a joint fee by output count."""
    groups = collections.defaultdict(list)
    totals = collections.Counter(
        confirmed=0,
        gross=0,
        provisional=0,
        replaced=0,
        reversed=0,
        ambiguous=0,
        unallocated=0,
        unknown=0,
    )
    days = collections.Counter()
    for x in rows:
        if x.get("tx"):
            groups[x["tx"]].append(x)
        else:
            totals["unknown"] += 1
    result = []
    spent = collections.defaultdict(set)
    for k, g in sorted(groups.items()):
        t = transactions.get(k, {})
        wallet = [x for x in g if x["src"] == "wallet"]
        kinds = set(t.get("kinds", [])) | {x["kind"] for x in g if x.get("kind")}
        flags = {f: any(x.get(f) is True for x in g) for f in ("test", "excluded")}
        conflict = (
            "conflicting movement revision"
            if t.get("conflict") or any(x.get("conflict") for x in g)
            else None
        )
        if wallet:
            w = wallet[0]
            status = {"settled": "confirmed", "reversed": "reversed", "provisional": "provisional"}.get(
                w["status"], "unknown"
            )
            fee = w.get("fee")
            inputs = w.get("inputs", [])
            if not inputs:
                fee = None
            own = w.get("owned") is True
            if (
                len(
                    {
                        (x.get("fee"), x["status"], tuple(sorted(x.get("inputs", []))), x.get("owned"))
                        for x in wallet
                    }
                )
                > 1
            ):
                conflict = "conflicting wallet evidence"
            if any(x.get("spent") for x in g):
                conflict = "mixed wallet and spent input evidence"
            if len(inputs) != len(set(inputs)):
                conflict = "duplicate wallet input"
        else:
            inputs = t.get("inputs", [])
            status = "confirmed" if t.get("height") else "provisional"
            evidence = collections.defaultdict(set)
            for x in g:
                if x.get("spent") and x.get("point"):
                    evidence[x["point"]].add(
                        (
                            x.get("value"),
                            bool(x.get("foreign")),
                            bool(x.get("kind") == "withdrawal" or x.get("opener")),
                        )
                    )
            own = False
            fee = None
            if len(inputs) != len(set(inputs)) or evidence.keys() - set(inputs) and inputs:
                conflict = "conflicting transaction inputs"
            elif any(len(values) > 1 for values in evidence.values()):
                conflict = "conflicting input value or ownership"
            elif inputs and all(i in evidence for i in inputs):
                facts = [next(iter(evidence[i])) for i in inputs]
                own = all(not foreign and ours for _, foreign, ours in facts)
                if all(value is not None for value, _, _ in facts):
                    fee = sum(value for value, _, _ in facts) - t["outputs"]
                    if fee < 0 or fee % 1000:
                        conflict = "invalid input total"
        if conflict:
            if status == "confirmed":
                for i in inputs:
                    spent[i].add(k)
            status, fee, own, inputs = "ambiguous", None, False, []
        if status == "confirmed":
            for i in inputs:
                spent[i].add(k)
        result.append(
            dict(
                tx=k,
                at=min(x["at"] for x in g),
                status=status,
                fee=fee,
                inputs=inputs,
                owned=own,
                reason=conflict
                or (
                    "missing input evidence"
                    if fee is None
                    else "ownership unproven" if not own else None
                ),
                types=sorted(kinds),
                accounts=len({x["account"] for x in g if x.get("account")})
                or len(t.get("channels", [])),
                **flags,
            )
        )
    for row in result:
        clash = any(spent[i] - {row["tx"]} for i in row.pop("inputs"))
        if clash and row["status"] != "reversed":
            row["reason"] = "competing confirmed spend"
            row["status"] = "ambiguous" if row["status"] == "confirmed" else "replaced"
        status = row["status"]
        fee = row["fee"]
        totals[status] += 1
        if fee is None:
            totals["unknownFee"] += 1
        elif status != "confirmed":
            totals[status + "Msat"] += fee
        elif not row["owned"]:
            totals["unallocated"] += 1
            totals["unallocatedMsat"] += fee
        else:
            totals["gross"] += fee
            days[time.strftime("%Y-%m-%d", time.gmtime(row["at"] // NS))] += fee
    return dict(totals=totals, days=days, recent=sorted(result, key=lambda r: -r["at"])[:12])
