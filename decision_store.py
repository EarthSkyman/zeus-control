"""Private consent, append-only decisions and own-activity projections."""

import obs_codec as codec
import base64
import hashlib
import collections
import itertools
import json
import queue
import re
import secrets
import sqlite3
import threading
import time
import zlib
from contextlib import closing
from urllib.parse import urlencode

import market_fields, market_store
import decision_trace as trace
import live_fields as fields
import live_store as store
from live_store import NS
from observations import Binding, Storage

WINDOW = 180 * 86400 * NS
PAGE = 64
PERIOD = {
    "payments": 5,
    "invoices": 5,
    "pending payments": 60,
    "pending invoices": 60,
    "channelmoves": 60,
    "chainmoves": 60,
    "journal": 300,
}
NUM = fields.number


def exists(db):
    return db.execute(
        "select 1 from sqlite_master where type='table' and name='decision_state'"
    ).fetchone()


def migrate(db, scope):
    # Caller owns one observation transaction. Never change user_version.
    db.execute(
        "create table decision_state(scope text primary key, version integer, enabled integer, rev integer, start integer, lost integer, last integer)"
    )
    db.execute("insert into decision_state values(?,1,0,0,0,0,0)", (scope,))
    db.execute(
        "create table decisions(id integer primary key autoincrement, at integer, ingested integer, kind text, run text, body text)"
    )
    db.execute("create index decisions_age on decisions(at)")
    db.execute("create index decisions_run on decisions(run,id)")
    db.execute(
        "create table decision_feeds(name text primary key, cursor text, checked integer, cadence integer, backlog integer, issue text, height integer)"
    )
    db.execute(
        "create table own_activity(src text, ref text, payment text, at integer, seen integer, body text, primary key(src,ref)) without rowid"
    )
    db.execute("create index own_age on own_activity(at)")
    db.execute("create index own_link on own_activity(payment)")


def state(db, scope):
    if not exists(db):
        return None
    r = db.execute("select * from decision_state").fetchone()
    if not r or r["version"] != 1 or r["scope"] != scope:
        raise Binding()
    return r


def coverage(db, scope, session, row, now, count, reason):
    """Checkpoint a lifetime counter with the interval it can invalidate."""
    db.execute(
        """create table if not exists decision_gaps(
        id integer primary key, scope text, session integer, start integer, stop integer,
        evidence text, reason text, cumulative integer)"""
    )
    db.execute("create index if not exists decision_gap_stop on decision_gaps(stop)")
    previous = db.execute(
        "select cumulative from decision_gaps where scope=? order by id desc limit 1", (scope,)
    ).fetchone()
    legacy = row["lost"] != (previous[0] if previous else 0)
    if legacy or count:
        start = 0 if legacy else (row["last"] or row["start"]) + 1
        db.execute(
            "insert into decision_gaps(scope,session,start,stop,evidence,reason,cumulative) values(?,?,?,?,?,?,?)",
            (
                scope,
                session,
                min(start, now),
                max(row["last"], now),
                "decisions and cost links",
                "legacy loss without interval" if legacy else reason or "writer interruption",
                row["lost"] + count,
            ),
        )
    # Keep one cumulative anchor after its affected interval expires.
    db.execute(
        "delete from decision_gaps where id in (select id from decision_gaps where stop<? and id < (select max(id) from decision_gaps) limit 256)",
        (now - WINDOW,),
    )


# Keep an independent event for every review. Only the immutable calculation
# is shared. Its digest covers the complete inputs and outputs, including channel,
# funding generation, model, competing offers, liquidity, limits and result.
FEE_KINDS = ("simple fee", "advanced fee")
EVENT_FIELDS = {"order", "at", "run", "scope", "epoch", "session", "revision",
                "actor", "mode", "passive", "strategy", "backend", "network"}


def compact_fee(db, data):
    event = json.loads(data)
    detail = {k: v for k, v in event.items() if k not in EVENT_FIELDS}
    key = trace.digest(detail)
    db.execute("""create table if not exists fee_calculations(
        fingerprint text primary key, refs integer not null, kind text not null, body blob not null)""")
    if not db.execute("update fee_calculations set refs=refs+1 where fingerprint=?", (key,)).rowcount:
        db.execute("insert into fee_calculations values(?,1,?,?)",
                   (key, event["kind"], zlib.compress(trace.encode(detail).encode(), 1)))
    # Older readers still see the result and reported policy, never a fake replay.
    fields = EVENT_FIELDS | {"version", "kind", "channel", "generation", "reason", "expected", "current"}
    return trace.encode(dict({k: v for k, v in event.items() if k in fields}, calculation=key))


def expand_fee(db, event):
    key = event.get("calculation")
    if not key:
        return event
    row = db.execute("select body from fee_calculations where fingerprint=?", (key,)).fetchone()
    if not row:
        raise Binding()
    decoder = zlib.decompressobj()
    raw = decoder.decompress(row[0], 65537)
    if not decoder.eof or decoder.unused_data or len(raw) > 65536:
        raise Binding()
    detail = json.loads(raw)
    if trace.digest(detail) != key or any(event.get(k, v) != v for k, v in detail.items()):
        raise Binding()
    return {k: v for k, v in event.items() if k != "calculation"} | detail


# Commit even partial batches together with the decision rows that reference
# them. Only the open block ID survives between writes, never unwritten data.
JOB_ROWS = 32
JOB_BYTES = 192000


def pack_jobs(db, tail, jobs):
    db.execute("""create table if not exists job_batches(
        id integer primary key autoincrement, digest text not null, body blob not null)""")
    pointers = iter(jobs)
    result = []
    data = next(pointers, None)
    while data is not None:
        values = job_block(db, tail) if tail is not None else []
        first = len(values)
        size = sum(map(len, values))
        while data is not None and len(values) < JOB_ROWS and size + len(data) <= JOB_BYTES:
            values.append(data)
            size += len(data)
            data = next(pointers, None)
        if len(values) == first:
            if tail is None:
                raise ValueError("Oversized job update")
            tail = None
            continue
        raw = "\n".join(values).encode()
        digest = hashlib.sha256(raw).hexdigest()
        packed = zlib.compress(raw, 3)
        if tail is None:
            tail = db.execute("insert into job_batches(digest,body) values(?,?)",
                              (digest, packed)).lastrowid
        else:
            db.execute("update job_batches set digest=?,body=? where id=?", (digest, packed, tail))
        for i in range(first, len(values)):
            tag = hashlib.sha256(values[i].encode()).hexdigest()[:32]
            result.append(trace.encode(dict(jobBatch=tail, slot=i, tag=tag)))
        if data is not None or len(values) == JOB_ROWS:
            tail = None
    return tail, result


def pack_pending(db, tail, jobs):
    # A packing failure must not discard this transaction's job updates.
    if not jobs:
        return tail, []
    db.execute("savepoint pack_jobs")
    try:
        result = pack_jobs(db, tail, jobs)
    except (zlib.error, sqlite3.Error, Binding, ValueError):
        db.execute("rollback to pack_jobs")
        result = None, jobs
    db.execute("release pack_jobs")
    return result


def job_block(db, key):
    row = db.execute("select digest,body from job_batches where id=?", (key,)).fetchone()
    if not row:
        raise Binding()
    decoder = zlib.decompressobj()
    raw = decoder.decompress(row[1], JOB_BYTES + JOB_ROWS + 1)
    if (not decoder.eof or decoder.unused_data or len(raw) > JOB_BYTES + JOB_ROWS
            or hashlib.sha256(raw).hexdigest() != row[0]):
        raise Binding()
    return raw.decode().split("\n")


def job_reader(db):
    # Limit the cache to one block and to the caller's read transaction.
    key, values = None, None

    def read(body):
        nonlocal key, values
        if not body.startswith('{"jobBatch":'):
            return body
        pointer = json.loads(body)
        if key != pointer["jobBatch"]:
            key = pointer["jobBatch"]
            values = job_block(db, key)
        slot = pointer["slot"]
        if type(slot) != int or not 0 <= slot < len(values) or not values[slot]:
            raise Binding()
        if hashlib.sha256(values[slot].encode()).hexdigest()[:32] != pointer["tag"]:
            raise Binding()
        return values[slot]

    return read


def expire_jobs(db, expired):
    # Erase expired slots even if later members of a block remain in scope.
    for key, slots in expired.items():
        values = job_block(db, key)
        for slot in slots:
            values[slot] = ""
        if any(values):
            raw = "\n".join(values).encode()
            db.execute("update job_batches set digest=?,body=? where id=?",
                       (hashlib.sha256(raw).hexdigest(), zlib.compress(raw, 3), key))
        else:
            db.execute("delete from job_batches where id=?", (key,))


def prune(db, now):
    # Expire the events and their last shared payload in the same transaction.
    expired = db.execute("select id,kind,body from decisions where at<? limit 256",
                         (now - WINDOW,)).fetchall()
    slots = collections.defaultdict(list)
    for ident, kind, body in expired:
        if kind == "job" and body.startswith('{"jobBatch":'):
            pointer = json.loads(body)
            slots[pointer["jobBatch"]].append(pointer["slot"])
        key = json.loads(body).get("calculation") if kind in FEE_KINDS else None
        if key:
            db.execute("update fee_calculations set refs=refs-1 where fingerprint=?", (key,))
            db.execute("delete from fee_calculations where fingerprint=? and refs=0", (key,))
        db.execute("delete from decisions where id=?", (ident,))
    expire_jobs(db, slots)
    db.execute(
        "delete from own_activity where (src,ref) in (select src,ref from own_activity where at<? limit 256)",
        (now - WINDOW,),
    )


def payment(scope, key):
    if isinstance(key, str) and re.fullmatch("[a-fA-F0-9]{64}", key):
        return trace.digest([scope, "payment", key.lower()])


def native(scope, src, x, lnd=False):
    """No payload, label, arbitrary diagnostic or unscoped identifier is retained."""
    index = NUM(
        x.get("payment_index" if src == "payments" else "add_index") if lnd else x.get("created_index")
    )
    if src == "invoices" and not lnd:
        # CLN exposes no creation time. Only payment is a dated economic event.
        paid = NUM(x.get("paid_at"))
        at = fields.stamp(paid) if x.get("status") == "paid" else None
        if (
            not index
            or not payment(scope, x.get("payment_hash"))
            or NUM(x.get("amount_received_msat")) is None
            or ("amount_msat" in x and NUM(x["amount_msat"]) is None)
        ):
            raise ValueError("invalid invoice evidence")
        # Ignore unrelated extension fields on invoices.
        x = {
            k: x[k] for k in ("payment_hash", "status", "amount_msat", "amount_received_msat") if k in x
        }
    else:
        at = NUM(x.get("creation_time_ns")) or fields.stamp(
            x.get("created_at") or x.get("creation_date") or x.get("timestamp") or x.get("time_stamp")
        )
    if src == "wallet":
        index = trace.digest([scope, "tx", x["tx_hash"]]) if x.get("tx_hash") else None
    if index is None or not at:
        raise ValueError("identity or time")
    key = x.get("payment_hash")
    if lnd and src == "invoices" and x.get("r_hash"):
        key = base64.b64decode(x["r_hash"], validate=True).hex()
    raw = x.get("status", x.get("state"))
    status = {
        "complete": "settled",
        "SUCCEEDED": "settled",
        "paid": "settled",
        "SETTLED": "settled",
        "failed": "failed",
        "FAILED": "failed",
        "expired": "failed",
        "CANCELED": "failed",
        "OPEN": "pending",
        "IN_FLIGHT": "pending",
        "unpaid": "pending",
        "pending": "pending",
    }.get(raw, "unknown")
    amt = NUM(x.get("amount_msat", x.get("value_msat")))
    sent = NUM(x.get("amount_sent_msat"))
    fee = NUM(x.get("fee_msat"))
    if sent is not None and amt is not None and sent >= amt:
        fee = sent - amt
    if src == "wallet":
        fee = NUM(x.get("total_fees"), 1000)
        conf = x.get("num_confirmations")
        status = "reversed" if type(conf) == int and conf < 0 else "settled" if conf else "provisional"
    if src in ("chainmoves", "channelmoves"):
        fee = NUM(x.get("fees_msat"))
        status = "unallocated"
    parts = x.get("htlcs") or []
    return dict(
        src=src,
        ref=trace.digest([scope, src, index]),
        payment=payment(scope, key),
        at=at,
        receipt=fields.digest([scope, src, index]) if src != "wallet" else None,
        test="unknown",
        excluded="unknown",
        status=status,
        amount=amt,
        received=(
            NUM(x.get("amount_received_msat", x.get("amt_paid_msat"))) if src == "invoices" else None
        ),
        fee=fee,
        part=NUM(x.get("partid")),
        group=NUM(x.get("groupid")),
        credit=NUM(x.get("credit_msat")),
        debit=NUM(x.get("debit_msat")),
        settledAt=(
            at
            if src == "invoices" and not lnd
            else fields.stamp(x.get("completed_at") or x.get("paid_at") or x.get("settle_date"))
        ),
        attempts=[
            dict(
                index=NUM(h.get("attempt_id")),
                at=NUM(h.get("attempt_time_ns")),
                end=NUM(h.get("resolve_time_ns")),
                status=(
                    h.get("status")
                    if h.get("status") in ("SUCCEEDED", "FAILED", "IN_FLIGHT")
                    else "unknown"
                ),
            )
            for h in parts[:64]
        ],
        omitted=max(0, len(parts) - 64),
    )


def account(rows):
    """Join only on proven payment identity. Never add native and journal costs."""
    movements = collections.defaultdict(list)
    totals = collections.Counter(
        gross=0,
        transfers=0,
        unallocated=0,
        unknown=0,
        provisional=0,
        reversed=0,
        excluded=0,
        test=0,
        exclusionUnknown=0,
        testUnknown=0,
        ambiguous=0,
        external=0,
        failed=0,
    )
    days = collections.Counter()
    links = {}
    seen = set()
    for x in rows:
        identity = (x["src"], x.get("ref"))
        if identity[1] is not None:
            if identity in seen:
                continue
            seen.add(identity)
        if x["status"] == "unknown":
            totals["unknown"] += 1
            continue
        if x["status"] in ("provisional", "pending", "prepared", "unresolved"):
            totals["provisional"] += 1
            totals["provisionalFeeMsat"] += x.get("fee") or 0
        if x["status"] == "failed":
            totals["failed"] += 1
        if x["status"] == "reversed":
            totals["reversed"] += 1
            totals["reversedFeeMsat"] += x.get("fee") or 0
            continue
        if x["src"] in ("wallet", "chainmoves", "channelmoves"):
            totals["unallocated"] += 1
            totals["unallocatedFeeMsat"] += x.get("fee") or 0
            continue
        if not x.get("payment"):
            totals["unknown"] += 1
            continue
        movements[x["payment"]].append(x)
    for key, group in movements.items():
        paid = [x for x in group if x["status"] == "settled"]
        jobs = [x for x in paid if x["src"] == "journal"]
        sends = [x for x in paid if x["src"] == "payments"]
        if not sends and not jobs:
            continue
        if (
            sends
            and not jobs
            and any(x["src"] == "payments" and x["status"] in ("pending", "unknown") for x in group)
        ):
            totals["provisional"] += 1
            continue
        if len(jobs) > 1 and len({x.get("receipt") for x in jobs}) != 1:
            totals["ambiguous"] += 1
            continue
        if sends and jobs and all(x.get("amount") is not None for x in sends + jobs):
            if sum(x["amount"] for x in sends) != jobs[0]["amount"]:
                totals["ambiguous"] += 1
                continue
        fees = {x.get("fee") for x in jobs}
        parts = {(x.get("group"), x.get("part")) for x in sends}
        if (
            len(parts) != len(sends)
            or len({g for g, p in parts}) > 1
            or len(sends) > 1
            and any(p is None for g, p in parts)
            or len(fees) > 1
        ):
            totals["ambiguous"] += 1
            continue
        if sends and all(x.get("fee") is not None for x in sends):
            fees.add(sum(x["fee"] for x in sends))
        fees.discard(None)
        if len(fees) != 1:
            totals["ambiguous" if fees else "unknown"] += 1
            continue
        fee = fees.pop()
        # Classification is analytical. A test still incurs the actual fee.
        flags = {}
        for name, unknown in (("excluded", "exclusionUnknown"), ("test", "testUnknown")):
            values = [x.get(name, x.get("exclusion") if name == "excluded" else None) for x in group]
            value = (
                True
                if any(v is True for v in values)
                else False if any(v is False for v in values) else "unknown"
            )
            flags[name] = value
            if value is True:
                totals[name] += 1
            elif value == "unknown":
                totals[unknown] += 1

        transfer = bool(jobs or any(x["src"] == "invoices" for x in paid))
        totals["transfers" if transfer else "external"] += 1
        totals["gross"] += fee
        at = max(x.get("settledAt") or x["at"] for x in (sends or jobs))
        days[time.strftime("%Y-%m-%d", time.gmtime(at // NS))] += fee
        links[key] = dict(
            cost=fee, **flags, principal="transfer" if transfer else "unattributed", sources=len(group)
        )
    return dict(totals=totals, days=days, links=links)


def journal(w, scope, start, cursor, progress=None):
    """Cursor is the last complete rowid. Resume only the same job's attempt array."""
    path = w.m.home / "control.sqlite"
    progress = {} if progress is None else progress
    rows = []
    remaining = 512
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
        end = time.monotonic() + 0.2
        # Yield between rows or attempts. Interrupting a JSON projection mid-row
        # lost the entire page even though the cursor can resume at its boundary.
        db.set_progress_handler(lambda: int(time.monotonic() > end + 1), 1000)
        db.execute("begin")
        page = db.execute(
            "select rowid,id from jobs where rowid>? order by rowid limit ?", (cursor, PAGE)
        ).fetchall()
        for rowid, key in page:
            if not remaining or (rowid != page[0][0] and time.monotonic() >= end):
                return rows, cursor, True
            node, kind, started, created, count, shape = db.execute(
                """select json_extract(body,'$.node'),json_extract(body,'$.kind'),
              json_extract(body,'$.started'),json_extract(body,'$.created'),json_array_length(body,'$.attempts'),json_type(body,'$.attempts')
              from jobs where rowid=?""",
                (rowid,),
            ).fetchone()
            if not all(isinstance(v, str) and v for v in (key, node, kind)):
                raise ValueError("invalid journal identity")
            if node == w.cfg["node"] and kind in ("balance", "shift") and shape not in (None, "array"):
                raise ValueError("invalid attempt array")
            job = trace.digest([scope, "job", key])
            if progress.get("offset") and (progress["job"] != job or progress["offset"] > (count or 0)):
                raise ValueError("journal continuation changed")
            offset = progress.get("offset", 0) if progress.get("job") == job else 0
            progress.clear()
            if node == w.cfg["node"] and kind in ("balance", "shift") and count:
                # Keep the JSON inside SQLite and project at most one bounded
                # slice. json_each.key is the original zero-based array ordinal.
                attempts = db.execute(
                    """select a.key,a.value from jobs j,
                    json_each(j.body,'$.attempts') a where j.rowid=? limit ? offset ?""",
                    (rowid, remaining, offset),
                )
                for i, body in attempts:
                    if time.monotonic() >= end and (remaining < 512 or rowid != page[0][0]):
                        progress.update(job=job, offset=i)
                        return rows, cursor, True
                    a = json.loads(body)
                    if not isinstance(a, dict) or not a.get("result"):
                        raise ValueError("invalid journal attempt")
                    remaining -= 1
                    offset = i + 1
                    at = fields.stamp(a.get("at", started or created))
                    if not at:
                        raise ValueError("undated journal attempt")
                    if at < start:
                        continue
                    status = a.get("result")
                    rows.append(
                        dict(
                            src="journal",
                            ref=trace.digest([scope, key, i]),
                            job=job,
                            payment=payment(scope, a.get("hash")),
                            receipt=(
                                fields.digest([scope, "attempt", key, a["label"]])
                                if a.get("label")
                                else None
                            ),
                            at=at,
                            status=(
                                status
                                if status in ("failed", "settled", "prepared") and a.get("at")
                                else "unresolved"
                            ),
                            amount=NUM(a.get("amount")),
                            fee=NUM(a.get("fee")) if status == "settled" else None,
                        )
                    )
                if offset < count:
                    progress.update(job=job, offset=offset)
                    return rows, cursor, True
            cursor = rowid
    if progress.get("offset"):
        raise ValueError("missing journal continuation")
    progress.clear()
    return rows, cursor if len(page) == PAGE else 0, len(page) == PAGE


def journal_checkpoint(db, token, saved, prior, progress, cursor, more, began, now, issue):
    """Advance the scan only in the same commit as its projections and cursor."""
    import evidence

    limit = evidence.poll_limit("journal")
    old = saved.get("cycle", {})
    page = old.get("page", 0)
    ceiling = max(old.get("ceiling", 0), prior["checked"] if prior else 0)
    same = bool(prior and old.get("token") == token and page == prior["checked"])
    continuing = bool(cursor or saved.get("offset") or (prior and prior["backlog"]))
    anchor = old.get("anchor") if same else None
    first = old.get("first") if continuing else began
    reason = issue
    if began < ceiling or now < began:
        reason = "clock reversal"
    elif continuing and (not same or not first or began - page > 10 * NS):
        reason = reason or "interrupted journal scan"
    elif now - first > limit:
        reason = reason or "stale journal scan"
    cycle = dict(token=token, page=now, ceiling=max(ceiling, began, now))
    if reason:
        # Keep job/offset so a retry can finish ingesting facts. The suffix
        # of an interrupted scan cannot serve as a new coverage anchor.
        if more or cursor or saved.get("offset"):
            cycle["broken"] = True
    elif more:
        cycle.update(first=first, anchor=anchor)
    else:
        # One immutable interval per sweep. Older readers ignore this table.
        # Neither the first page nor an uncommitted suffix authorizes a span.
        db.execute("""create table if not exists journal_sweeps(
            id integer primary key, scope text, session integer, revision integer,
            start integer, through integer, known integer)""")
        db.execute("create index if not exists sweep_known on journal_sweeps(scope,known)")
        left = first
        if anchor and 0 < first - anchor <= limit and now - anchor <= limit:
            left = anchor
        db.execute(
            "insert into journal_sweeps(scope,session,revision,start,through,known) values(?,?,?,?,?,?)",
            (*token[:3], left, first, now),
        )
        db.execute(
            "delete from journal_sweeps where id in (select id from journal_sweeps where scope=? and known<? limit 16)",
            (token[0], now - WINDOW),
        )
        cycle["anchor"] = first
    progress["cycle"] = cycle
    return reason


def scan_state(db, name):
    if not db.execute("select 1 from sqlite_master where name='decision_scan'").fetchone():
        return {}
    row = db.execute("select body from decision_scan where name=?", (name,)).fetchone()
    return json.loads(row[0]) if row else {}


def invoice_page(rpc, pending, cursor, scope, start, progress):
    """Advance the main index independently of one bounded repair scan per poll."""
    key = "updated" if pending else "created"
    rows = []

    def scan(pos, until=None):
        page = rpc.read("listinvoices", dict(index=key, start=pos, limit=PAGE))["invoices"]
        if not isinstance(page, list) or len(page) > PAGE:
            raise ValueError("invoice page")
        nxt = pos
        for x in page:
            index = NUM(x.get(key + "_index")) if isinstance(x, dict) else None
            if until is not None and index and index >= until:
                return nxt, False
            previous = nxt
            if index and index >= nxt:
                nxt = index + 1
            try:
                if (
                    not index
                    or index < previous
                    or not NUM(x.get("created_index"))
                    or not payment(scope, x.get("payment_hash"))
                ):
                    raise ValueError("invoice index or identity")
                if x.get("status") in ("unpaid", "expired"):
                    if until is None:
                        status = x["status"]
                        progress[status] = progress.get(status, 0) + 1
                        progress["undated"] = progress.get("undated", 0) + 1
                    continue
                y = native(scope, "invoices", x)
                if y["at"] >= start:
                    if y["at"] > time.time_ns():
                        raise ValueError("future receipt")
                    rows.append(y)
            except (ValueError, TypeError, ArithmeticError):
                # Store only an index, never a raw row. A bad row without an
                # index is retried from the last safe position.
                first = index or previous
                progress["retry"] = min(first, progress.get("retry", first))
                progress["malformed"] = progress.get("malformed", 0) + 1
        return nxt, len(page) == PAGE and nxt > pos

    # Freeze the repair high-water mark so new arrivals cannot starve retries.
    repair = progress.pop("repair", None)
    if repair is None:
        repair = progress.pop("retry", None)
    if repair is not None:
        until = progress.pop("until", cursor)
        try:
            nxt, more = scan(repair, until)
        except Exception:
            # An unavailable older page must not block new invoice evidence.
            progress.update(repair=repair, until=until)
        else:
            if more and nxt < until:
                progress.update(repair=nxt, until=until)
    nxt, more = scan(cursor)
    return rows, nxt, more


def read_page(rpc, name, cursor, scope, start, progress=None, detail=False):
    pending = name.startswith("pending ")
    src = name.split()[-1]
    if src == "invoices" and not rpc.lnd:
        return invoice_page(rpc, pending, cursor, scope, start, {} if progress is None else progress)
    if rpc.lnd:
        if src in ("chainmoves", "channelmoves"):
            raise NotImplementedError
        if src == "wallet":
            result = rpc.read("/v1/transactions")
            page = result.get("transactions", [])
            if len(page) > 2048:
                raise Storage("wallet limit")
            nxt = 0
        else:
            q = dict(index_offset=cursor)
            if src == "payments":
                q.update(max_payments=PAGE, include_incomplete="true")
            else:
                q["num_max_invoices"] = PAGE
            result = rpc.read("/v1/" + src + "?" + urlencode(q))
            page = result.get(src, [])
            nxt = int(result.get("last_index_offset", result.get("last_offset_index", cursor)))
    else:
        if src == "wallet":
            raise NotImplementedError
        idx = "updated" if pending else "created"
        page = rpc.read(
            "listsendpays" if src == "payments" else "list" + src,
            dict(index=idx, start=cursor, limit=PAGE),
        )[src]
        nxt = int(page[-1][idx + "_index"]) + 1 if page else cursor
    more = src != "wallet" and len(page) >= PAGE
    if (more and nxt <= cursor) or (page and nxt < cursor):
        raise ValueError("index reset")
    if not page:
        nxt = cursor
    rows = []
    for x in page:
        y = native(scope, src, x, rpc.lnd)
        if detail and y["at"] >= detail and src in ("chainmoves", "wallet"):
            y.update(market_fields.movement(scope, src, x))
        if y["at"] >= start:
            rows.append(y)
    if pending and rpc.lnd and not more:
        nxt = 0
    return rows, nxt, more


def comparison(ctx, f, size):
    p = ctx.get("pricing") or {}
    actual = f.get("out_msat")
    result = dict(
        age=ctx.get("age"),
        payer="unknown",
        actual=actual,
        paid=f.get("fee_msat"),
        observed=ctx.get("before"),
        later=ctx.get("after"),
    )
    if not p or not actual:
        return dict(result, reason=ctx.get("refused") or ctx["quality"])
    result.update(selected=sized(p, size), prior=sized(p, actual))
    if ctx.get("inboundUnknown") or any(p.get(k) for k in ("inbound_ppm", "inbound_base")):
        return dict(result, reason="inbound terms unavailable or nonzero")
    if (
        p.get("disabled")
        or (p.get("minimum") is not None and actual < p["minimum"])
        or (p.get("maximum") is not None and actual > p["maximum"])
    ):
        return dict(result, reason="amount outside observed policy")
    if ctx.get("inboundChanged"):
        return dict(result, reason="inbound terms require separate verification")
    if f.get("status") != "settled" or result["paid"] is None:
        return dict(result, reason="no settled fee")
    if any(
        (ctx.get("following", {}).get("enforced") or ctx.get("following", {}).get("local") or {}).get(k)
        != p.get(k)
        for k in ("ppm", "base")
    ):
        return dict(result, reason="policy changed or following evidence missing")
    return dict(
        result,
        difference=result["paid"] - result["prior"]["msat"],
        reason="stable bracket · observed estimate",
    )


sized = trace.sized


# Routes and speculative previews cannot occupy the emergency allowance.
PRIORITY = frozenset((*FEE_KINDS, "current fee", "manual fee", "custom fees",
                      "verification", "job", "revision", "outcome"))
DIAGNOSTIC = frozenset(("route", "route summary", "request"))


class DecisionQueue:
    """Bound serialized ASCII payloads and object count, including the writer's batch."""

    reserved = 256
    maxsize = 4096
    maxbytes = 16 << 20

    def __init__(self):
        self.items = collections.deque()
        self.bytes = self.pending = 0
        self.lock = threading.Lock()
        self.ready = threading.Event()
        self.drained = threading.Event()
        self.drained.set()

    def put_nowait(self, item):
        size = len(item[-1])
        with self.lock:
            priority = item[3] in PRIORITY
            count_limit = self.maxsize + (self.reserved if priority else 0)
            byte_limit = self.maxbytes + (2 << 20 if priority else 0)
            if self.pending >= count_limit or self.bytes + size > byte_limit:
                raise queue.Full
            self.drained.clear()
            self.items.append(item)
            self.pending += 1
            self.bytes += size
        self.ready.set()

    def take(self):
        batch = []
        size = 0
        with self.lock:
            while self.items and len(batch) < 32:
                n = len(self.items[0][-1])
                if size + n > 192000:
                    break
                batch.append(self.items.popleft())
                size += n
        return batch, size

    def finish(self, count, size):
        with self.lock:
            self.pending -= count
            self.bytes -= size
            if not self.pending:
                self.drained.set()

    def qsize(self):
        with self.lock:
            return self.pending

    def empty(self):
        return not self.qsize()


class Collector:
    def __init__(self, w):
        self.w = w
        self.journal_token = secrets.token_hex(16)
        self.journal_failures = 0
        self.journal_retry = None
        self.queue = DecisionQueue()
        self.job_tail = None
        self.producers = threading.Lock()
        self.loss_lock = threading.Lock()
        self.seq = itertools.count()
        self.enabled = False
        self.pending_losses = collections.Counter()
        self.problem = None
        self.threads = []
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.passive = {}
        self.height = None
        self.block = threading.Event()
        self.start = 0
        self.scope = None
        self.revision = 0

    def active(self):
        return self.enabled and self.w.running and not self.w.closed

    @property
    def lost(self):
        with self.loss_lock:
            return sum(self.pending_losses.values())

    def loss(self, why, count=1):
        with self.loss_lock:
            self.pending_losses[why] += count
            self.problem = why
        self.queue.ready.set()

    def put(self, event):
        # Serialize only projection order and admission. No consumer holds
        # this lock during storage work and a full queue never blocks.
        with self.producers:
            if self.active():
                self._put(event, self.revision, self.w.session)

    def _put(self, event, revision, session):
        if event.get("mode") in ("fee_preview", "advanced_fee_preview", "estimate"):
            return
        event.update(
            order=next(self.seq),
            epoch=self.epoch,
            scope=self.scope,
            backend="lnd" if self.w.fork else "cln",
            network="XBT main",
            session=session,
        )
        if event.get("passive"):
            if event["kind"] == "request":
                return
            key = (event["kind"], event.get("channel"))
            sig = trace.digest({k: v for k, v in event.items() if k not in ("run", "at", "order")})
            if self.passive.get(key) == sig:
                return
            if len(self.passive) > 1024:
                self.passive.clear()
        data = trace.encode(event)
        if len(data) > 65536:
            self.loss("event limit")
            return
        try:
            self.queue.put_nowait(
                (revision, session, event["at"], event["kind"], event["run"], data)
            )
            if event.get("passive"):
                self.passive[key] = sig
        except queue.Full:
            self.loss("queue full")

    def attach(self):
        try:
            if not self.w.m.path.exists():
                return
            with self.w.m.transaction(False) as db:
                live = store.state(db, self.w.binding)
                if not live:
                    return
                self.epoch = live["epoch"]
                self.scope = fields.digest([1, self.w.binding, self.epoch])
                row = state(db, self.scope)
                if row:
                    self.revision = row["rev"]
                    self.enabled = bool(row["enabled"])
                    self.start = row["start"]
                    if self.enabled:
                        self.loss("restart · in-flight evidence unknown")
            if self.enabled:
                self.launch()
        except Exception:
            self.loss("state unavailable")

    def launch(self):
        with self.lock:
            self.threads = [t for t in self.threads if t.is_alive()]
            for fn in (self.write_loop, self.collect_loop):
                if not any(t.name == fn.__name__ for t in self.threads):
                    t = threading.Thread(target=fn, name=fn.__name__, daemon=True)
                    self.threads.append(t)
                    t.start()

    def change(self, op, rev):
        with self.lock:
            self._change(op, rev)
        if self.enabled:
            self.launch()

    def _change(self, op, rev):
        with self.w.m.transaction() as db:
            live = store.state(db, self.w.binding)
            if not live or (op == "enable" and live["mode"] != "running"):
                raise ValueError("Start live observations first.")
            self.epoch = live["epoch"]
            self.scope = fields.digest([1, self.w.binding, self.epoch])
            if not exists(db):
                if op != "enable":
                    raise ValueError("Refresh consent.")
                self.w.room(live["budget"], db)
                migrate(db, self.scope)
            row = state(db, self.scope)
            if row["rev"] != rev or bool(row["enabled"]) == (op == "enable"):
                raise ValueError("Refresh consent.")
            now = time.time_ns()
            db.execute(
                "update decision_state set enabled=?,rev=rev+1,start=?,last=?",
                (op == "enable", now, now),
            )
            db.execute("delete from decision_feeds")
            if db.execute("select 1 from sqlite_master where name='decision_scan'").fetchone():
                db.execute("delete from decision_scan")
        self.passive.clear()
        self.enabled = op == "enable"
        self.start = now
        self.revision = rev + 1

    def check(self, db, revision):
        row = state(db, self.scope)
        if not row or not row["enabled"] or row["rev"] != revision:
            raise Binding()
        return row

    def flush(self):
        batch, size = self.queue.take()
        rejected = 0
        now = time.time_ns()
        try:
            with self.w.writer(self.w.session) as (db, s):
                r = self.check(db, self.revision)
                reserve = (self.w.m.secure() - store.reusable(db)) >= (s["budget"] << 20) * 0.85
                records = []
                for rev, session, at, kind, run, data in batch:
                    if reserve and kind in DIAGNOSTIC:
                        continue
                    if (
                        rev != self.revision
                        or session != s["session"]
                        or at < max(self.start, s["boundary"])
                    ):
                        rejected += 1
                        continue
                    if (
                        kind == "job"
                        and self.w.market.active()
                        and json.loads(data).get("result") == "failed"
                    ):
                        self.w.market.fail.set()
                    if kind in FEE_KINDS:
                        data = compact_fee(db, data)
                    records.append((at, now, kind, run, data))
                tail, packed = pack_pending(db, self.job_tail,
                                            [r[-1] for r in records if r[2] == "job"])
                updates = iter(packed)
                for at, when, kind, run, data in records:
                    db.execute(
                        "insert into decisions(at,ingested,kind,run,body) values(?,?,?,?,?)",
                        (at, when, kind, run, next(updates) if kind == "job" else data),
                    )
                with self.loss_lock:
                    pending = self.pending_losses.copy()
                losses = pending.copy()
                if rejected:
                    losses["consent or clock gap"] += rejected
                if now < r["last"] or now - r["last"] > 90 * NS:
                    losses["clock or interruption"] += 1
                # Preserve separate cumulative increments even when a write
                # failure and an overflow are reported in the same commit.
                checkpoint = dict(r)
                for reason, count in losses.items() or [(None, 0)]:
                    coverage(db, self.scope, s["session"], checkpoint, now, count, reason)
                    checkpoint["lost"] += count
                db.execute("update decision_state set lost=?,last=?", (checkpoint["lost"], now))
                prune(db, now)
            self.job_tail = tail
            with self.loss_lock:
                self.pending_losses -= pending
                if losses and not self.pending_losses:
                    self.problem = reason
        except Exception:
            self.passive.clear()
            if batch:
                self.loss("writer or budget unavailable", len(batch))
            raise
        finally:
            self.queue.finish(len(batch), size)

    def write_loop(self):
        next_check = 0
        while not self.stop.is_set() and not self.w.closed:
            # Clear before testing the queue so an arrival cannot miss a wakeup.
            self.queue.ready.clear()
            if not self.active():
                self.stop.wait(0.25)
                continue
            if self.queue.empty() and not self.lost and time.monotonic() < next_check:
                self.queue.ready.wait(0.25)
                continue
            try:
                self.flush()
                next_check = time.monotonic() + 30
                if not self.queue.empty():
                    # Yield the shared observation writer between short transactions.
                    self.stop.wait(0.001)
            except Exception:
                self.problem = "writer or budget unavailable"
                self.stop.wait(2)

    def poll(self, name):
        if name != "journal":
            return self._poll(name)
        self.journal_retry = None
        try:
            return self._poll(name)
        except Exception:
            self._retry_journal()
            # A failed transaction cannot persist a gap marker. Invalidate
            # this chain in memory too. A new process always has a new token.
            self.journal_token = secrets.token_hex(16)
            self.loss("journal writer unavailable")
            raise

    def _retry_journal(self):
        # Bound contention retries. Persistent failures fall back to normal polling.
        self.journal_failures += 1
        self.journal_retry = {1: 2, 2: 5, 3: 15}.get(self.journal_failures)

    def _poll(self, name):
        session = self.w.session
        rev = self.revision
        with self.w.m.transaction(False) as db:
            self.check(db, rev)
            start = max(self.start, store.state(db, self.w.binding)["boundary"])
            prior = db.execute("select * from decision_feeds where name=?", (name,)).fetchone()
            cursor = int(prior["cursor"]) if prior else 0
            saved = scan_state(db, name)
            progress = saved.copy()
            start = max(start, time.time_ns() - WINDOW)
            market = getattr(self.w, "market", None)
            detail = (
                market.rev
                if market and market.scope == self.scope and market.active() and not market.pressure
                else None
            )
            extra = market.check(db, detail) if detail else None
        issue = None
        busy = False
        try:
            if name == "journal":
                began = time.time_ns()
                progress.pop("cycle", None)
                rows, nxt, more = journal(self.w, self.scope, start, cursor, progress)
                if more and nxt == cursor and progress.get("offset") == saved.get("offset"):
                    raise ValueError("journal page made no progress")
            else:
                rpc = self.w.rpc()
                rpc.decision_precision = True
                height = NUM(getattr(rpc, "info", {}).get("blockheight"))
                if height is not None and height != self.height:
                    self.height = height
                    self.block.set()
                rows, nxt, more = read_page(
                    rpc, name, cursor, self.scope, start, progress, extra["start"] if detail else None
                )
        except Exception as exc:
            busy = isinstance(exc, sqlite3.OperationalError) or str(exc) == "journal page made no progress"
            progress = saved.copy()
            rows, nxt, more = [], cursor, False
            issue = (
                "denied"
                if isinstance(exc, PermissionError)
                else (
                    "unsupported"
                    if isinstance(exc, NotImplementedError)
                    else "unavailable or incomplete"
                )
            )
        now = time.time_ns()
        with self.w.writer(session) as (db, s):
            self.check(db, rev)
            if detail:
                self.w.market.check(db, detail)
            if "retry" in progress or "repair" in progress:
                issue = issue or "malformed invoice · retrying"
            for x in rows:
                if not start <= x["at"] <= now:
                    issue = "clock gap"
                    continue
                old = db.execute(
                    "select payment,body,ref from own_activity where src=? and ref in (?,?)",
                    (x["src"], x["ref"], codec.binary(x["ref"]))
                ).fetchone()
                ref = old[2] if old else x["ref"]
                if old:
                    old = (codec.text(old[0]), codec.activity(old[1]))
                if old and old[0] and old[0] != x.get("payment"):
                    issue = "identity conflict"
                    continue
                if (
                    old
                    and json.loads(old[1])["status"] in ("settled", "failed")
                    and x["status"] in ("pending", "unresolved", "prepared")
                ):
                    issue = "conflicting evidence"
                    continue
                if old and x["src"] in ("wallet", "chainmoves"):
                    previous = json.loads(old[1])
                    immutable = (
                        "tx",
                        "point",
                        "foreign",
                        "opener",
                        "spent",
                        "value",
                        "inputs",
                        "owned",
                        "kind",
                        "fee",
                    )
                    if previous.get("conflict") or any(
                        k in previous and k in x and previous[k] is not None and previous[k] != x[k]
                        for k in immutable
                    ):
                        x["conflict"] = True
                    for k in (
                        "tx",
                        "kind",
                        "account",
                        "point",
                        "foreign",
                        "opener",
                        "spent",
                        "value",
                        "inputs",
                        "owned",
                        "height",
                    ):
                        if k in previous and k not in x:
                            x[k] = previous[k]
                if detail and old and old[1] != trace.encode(x):
                    db.execute(
                        "insert into market_changes(seen,ref,body) values(?,?,?)",
                        (now, x["ref"], old[1]),
                    )
                raw = trace.encode(x)
                if old and old[1] == raw:
                    continue
                new = (x["src"], ref, x.get("payment"), x["at"], now, raw)
                if isinstance(ref, bytes):
                    new = codec.compress_activity((x["src"], ref.hex(), *new[2:]))
                db.execute(
                    """insert into own_activity values(?,?,?,?,?,?)
                    on conflict(src,ref) do update set seen=excluded.seen,body=excluded.body,payment=excluded.payment where body<>excluded.body""",
                    new,
                )
            if prior and now < prior["checked"]:
                issue = "clock reversal"
            if name == "journal":
                now = time.time_ns()
                token = [self.scope, session, rev, s["epoch"], self.journal_token]
                issue = journal_checkpoint(
                    db, token, saved, prior, progress, cursor, more, began, now, issue
                )
            else:
                db.execute("savepoint provenance")
                try:
                    import evidence
                    evidence.record_poll(db, name, session, rev, now, not issue and not more)
                except Exception:
                    db.execute("rollback to provenance")
                finally:
                    db.execute("release provenance")
            if progress or saved:
                db.execute(
                    "create table if not exists decision_scan(name text primary key,body text not null)"
                )
                db.execute(
                    "insert or replace into decision_scan values (?,?)", (name, trace.encode(progress))
                )
            if issue and not (name == "journal" and saved.get("cycle", {}).get("broken")
                              and issue == "interrupted journal scan"):
                self.loss(issue)
            db.execute(
                "insert or replace into decision_feeds values(?,?,?,?,?,?,?)",
                (
                    name,
                    str(nxt),
                    now,
                    now - prior["checked"] if prior else None,
                    more or bool(name == "journal" and (nxt or progress.get("offset"))),
                    issue,
                    self.height,
                ),
            )
        if name == "journal":
            if busy:
                self._retry_journal()
            elif issue == "interrupted journal scan" and not more and not nxt:
                # The suffix recovered facts only. Start a clean scan promptly.
                self.journal_retry = 1
            elif not issue:
                self.journal_failures = 0
        return more

    def collect_loop(self):
        due = {}
        periods = dict(PERIOD)
        if self.w.fork:
            periods.pop("chainmoves")
            periods.pop("channelmoves")
            periods["wallet"] = 60
        while not self.stop.wait(0.5):
            if self.w.closed:
                return
            if not self.active():
                continue
            if self.block.is_set():
                self.block.clear()
                due["wallet" if self.w.fork else "chainmoves"] = 0
            for name, period in periods.items():
                if not self.active():
                    break
                if time.monotonic() < due.get(name, 0):
                    continue
                try:
                    more = self.poll(name)
                except Exception:
                    self.problem = "feed writer unavailable"
                    more = False
                delay = 1 if more else period
                if name == "journal" and self.journal_retry is not None:
                    delay = self.journal_retry
                due[name] = time.monotonic() + delay

    @staticmethod
    def archive(db, scope):
        # Only existing private profiles may contain old, derived forecasts.
        tables = {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
            "('shadow_opt','shadow_days','shadow_actions')"
        )}
        if "shadow_opt" not in tables:
            return None, []
        opt = db.execute("SELECT revision FROM shadow_opt WHERE scope=?", (scope,)).fetchone()
        snapshots = [table for table in ("shadow_days", "shadow_actions")
                     if table in tables and db.execute(
                         f"SELECT 1 FROM {table} WHERE scope=? LIMIT 1", (scope,)
                     ).fetchone()]
        return (opt[0] if opt and snapshots else None), snapshots

    def delete_archive(self, r):
        if r["confirm"] is not True or any(type(r[k]) is not int for k in ("revision","archiveRevision")):
            raise ValueError("Confirm deletion of archived forecasts.")
        with self.w.m.transaction() as db:
            live = store.state(db, self.w.binding)
            scope = fields.digest([1, self.w.binding, live["epoch"]])
            row = state(db, scope)
            revision, snapshots = self.archive(db, scope)
            if not row or row["rev"] != r["revision"] or revision != r["archiveRevision"]:
                raise ValueError("Refresh before deleting archived forecasts.")
            for table in snapshots:
                db.execute(f"DELETE FROM {table} WHERE scope=?", (scope,))
            db.execute("UPDATE shadow_opt SET enabled=0,revision=revision+1 WHERE scope=?", (scope,))

    def request(self, r):
        op = r.get("operation")
        keys = {
            "status": set(),
            "enable": {"revision", "confirm"},
            "disable": {"revision"},
            "delete_archive": {"revision", "confirm", "archiveRevision"},
            "page": {"before", "amount", "filter"},
        }
        if (
            not self.w.cfg.get("node")
            or r.get("node") != self.w.cfg["node"]
            or not isinstance(op, str)
            or op not in keys
            or set(r) != {"action", "operation", "node"} | keys[op]
        ):
            raise ValueError("Invalid decision request.")
        if op == "delete_archive":
            self.delete_archive(r)
        if op in ("enable", "disable"):
            if type(r["revision"]) != int or (op == "enable" and r["confirm"] is not True):
                raise ValueError("Review collection consent.")
            self.change(op, r["revision"])
        out = dict(
            enabled=False,
            running=False,
            revision=0,
            lost=self.lost,
            issue=self.problem,
            queued=self.queue.qsize(),
            feeds=[],
            events=[],
            quotes=[],
            live=self.w.running,
        )
        if not self.w.m.path.exists():
            return out
        with self.w.m.transaction(False) as db:
            live = store.state(db, self.w.binding)
            if not live:
                return out
            scope = fields.digest([1, self.w.binding, live["epoch"]])
            row = state(db, scope)
            if not row:
                return out
            out.update(
                enabled=bool(row["enabled"]),
                running=self.active(),
                revision=row["rev"],
                lost=row["lost"] + self.lost,
                start=row["start"],
                heartbeat=row["last"],
            )
            if op != "page":
                return store.transport(out)
            out["archiveRevision"], _ = self.archive(db, scope)
            if db.execute("select 1 from sqlite_master where name='decision_gaps'").fetchone():
                out["gaps"] = [
                    dict(g)
                    for g in db.execute(
                        """select session,start,stop,evidence,reason,cumulative,
                    (select min(at) from live_samples where started>g.stop and at>=started) as revalidated
                    from decision_gaps g where scope=? order by id desc limit 12""",
                        (scope,),
                    )
                ]
            size = r["amount"]
            before = r["before"]
            options = {
                "all": None,
                "fees": [
                    "simple fee",
                    "advanced fee",
                    "manual fee",
                    "custom fees",
                    "fee skip",
                    "fee selection",
                    "fee review",
                    "current fee",
                ],
                "rebalance": [
                    "balance",
                    "advanced",
                    "route",
                    "route summary",
                    "pair",
                    "shift",
                    "forecast",
                    "plan",
                    "custom rebalance",
                    "custom selection",
                ],
                "jobs": ["job", "verification", "outcome"],
                "settings": ["revision", "inputs", "skip"],
            }
            if (
                type(size) != int
                or not 1 <= size <= 2**63 - 1
                or type(before) != int
                or not 0 <= before < 2**63
                or r["filter"] not in options
            ):
                raise ValueError("Invalid decision page.")
            kinds = options[r["filter"]]
            where = " and kind in (" + ",".join("?" * len(kinds)) + ")" if kinds else ""
            records = db.execute(
                "select * from decisions where id<?" + where + " order by id desc limit 12",
                [before or 2**63 - 1, *(kinds or [])],
            ).fetchall()
            out["feeds"] = [dict(f) for f in db.execute("select * from decision_feeds order by name")]
            for f in out["feeds"]:
                info = scan_state(db, f["name"])
                if f["name"].endswith("invoices") and not self.w.fork:
                    f.update(
                        undated=info.get("undated", 0),
                        unpaid=info.get("unpaid", 0),
                        expired=info.get("expired", 0),
                        malformed=info.get("malformed", 0),
                        retrying="retry" in info or "repair" in info,
                    )
                if f["name"] == "journal":
                    f["offset"] = info.get("offset", 0)
                    cycle = info.get("cycle", {})
                    f["scanStarted"] = cycle.get("first")
                    if db.execute("select 1 from sqlite_master where name='journal_sweeps'").fetchone():
                        last = db.execute(
                            "select start,through,known from journal_sweeps where scope=? and session=? and revision=? order by known desc limit 1",
                            (scope, live["session"], row["rev"]),
                        ).fetchone()
                        if last:
                            f.update(coveredFrom=last[0], checkedThrough=last[1], completedAt=last[2])
            activity = []
            volume = 0
            out["limited"] = False
            for item in db.execute("select body from own_activity order by at desc limit 50001"):
                item = (codec.activity(item[0]),)
                volume += len(item[0])
                if len(activity) == 50000 or volume > 32 << 20:
                    out["limited"] = True
                    break
                activity.append(item)
            txs = {}
            if market_store.state(db, scope):
                txs, quality, _ = market_store.reconstruct(db, "transactions", time.time_ns())
                out["chainCoverage"] = quality
            out["activity"] = [json.loads(x[0]) for x in activity[:12]]
            read = job_reader(db)
            out["laterPolicies"] = []
            if any(
                row["kind"] in ("job", "verification", "simple fee", "advanced fee", "manual fee") for row in records
            ):
                wanted = {json.loads(read(row["body"])).get("channel") for row in records}
                for item in db.execute(
                    "select start,body from live_channels where stop is null limit 2048"
                ):
                    c = json.loads(item["body"])
                    if not c.get("channel_id"):
                        continue
                    channel = trace.digest([scope, "channel", c["channel_id"]])
                    if channel not in wanted:
                        continue

                    def terms(name):
                        return trace.numeric(
                            c.get(name) or {},
                            [
                                "base",
                                "ppm",
                                "updated",
                                "minimum",
                                "maximum",
                                "inbound_base",
                                "inbound_ppm",
                            ],
                        )

                    out["laterPolicies"].append(
                        dict(
                            channel=channel,
                            observed=item["start"],
                            generation=trace.digest(
                                [scope, "generation", [c["channel_id"], c.get("scid")]]
                            ),
                            local=terms("enforced") or terms("local"),
                            gossip=terms("gossip_out"),
                        )
                    )
            for x in out["activity"]:
                if "exclusion" in x:
                    x.setdefault("excluded", x.pop("exclusion"))
                if (
                    x.get("receipt")
                    and db.execute(
                        "select 1 from sqlite_master where name='recovery_evidence'"
                    ).fetchone()
                ):
                    x["historical"] = bool(
                        db.execute(
                            "select 1 from recovery_evidence where fact=? limit 1", (x["receipt"],)
                        ).fetchone()
                    )
            for x in db.execute("select body from live_parts order by seen desc limit 8"):
                f = json.loads(x[0])
                ctx = store.context(db, f)
                if ctx.get("pricing") and self.w.fork:
                    incoming = store.associated(db, f.get("incoming"), ctx["before"])
                    after = store.associated(db, f.get("incoming"), ctx["after"])
                    inbound = (incoming or {}).get("local") or {}
                    ctx["inboundUnknown"] = any(
                        inbound.get(k) != 0 for k in ("inbound_ppm", "inbound_base")
                    )
                    ctx["inboundChanged"] = inbound != (after or {}).get("local")
                out["quotes"].append(comparison(ctx, f, size))
            records = [(row, expand_fee(db, json.loads(read(row["body"])))) for row in records]
        costs = {}
        if not out["limited"]:
            chain = []

            def payments():
                for (raw,) in activity:
                    x = json.loads(raw)
                    if x["src"] in ("wallet", "chainmoves"):
                        chain.append(x)
                    else:
                        yield x

            costs = account(payments())
            detail = market_store.chain(chain, txs)
            costs["chain"] = detail
            t = costs["totals"]
            t["lightningGross"] = t["gross"]
            t["gross"] += detail["totals"]["gross"]
            costs["days"].update(detail["days"])
            costs["coverage"] = "known costs only"
            costs["chainCoverage"] = out.get("chainCoverage", "not collected")
            costs["incomplete"] = bool(
                any(t[k] for k in ("ambiguous", "unknown", "provisional", "unallocated"))
                or any(
                    detail["totals"][k]
                    for k in ("unknown", "unknownFee", "unallocated", "ambiguous", "provisional")
                )
                or any(f["issue"] or f["backlog"] for f in out["feeds"])
                or out["lost"]
                or out.get("chainCoverage") not in ("current", "empty")
            )
        links = costs.pop("links", {})
        out["costs"] = costs
        for row, e in records:
            if e["scope"] != scope:
                raise Binding()
            e.update(id=row["id"], ingested=row["ingested"], replay=trace.replay(e))
            if e.get("payment") in links:
                e["cost"] = links[e["payment"]]
            for item in out["laterPolicies"]:
                if e.get("channel") == item["channel"] and e.get("generation") == item["generation"]:
                    e["separatePolicyObservation"] = item
            if e["kind"] in ("simple fee", "advanced fee") and e["replay"]["status"] == "exact":
                e["replay"]["steps"] = trace.steps(
                    dict(capacity=e["capacity"], policy=e["current"]),
                    e["offers"],
                    e["options"],
                    e["budget"],
                )
            if e.get("current"):
                e["before"] = sized(e["current"], size)
            expected = e.get("expected")
            if isinstance(expected, dict) and expected:
                e["after"] = sized(
                    dict(base=expected.get("nextBase"), ppm=expected.get("nextPpm")), size
                )
            if e["kind"] == "custom fees" and expected:
                e["after"] = sized(dict(base=expected[0], ppm=expected[1]), size)
            out["events"].append(e)
        return store.transport(out)
