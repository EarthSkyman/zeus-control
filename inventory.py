"""One operator, one bounded scan. Never call journal writers or maintenance helpers."""

import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import struct
import tempfile
import math
import threading
import time
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode

DAY = 86400
LIMIT = 24000000
SNAP = "history-evidence-v1"
_lock = threading.Lock()
_state = {}


def badge(home):
    path = Path(__file__).with_name(".preview")
    if path.is_file() and not path.is_symlink():
        value = path.read_text().strip()
        if re.fullmatch("[0-9a-f]{16}", value):
            import control

            return f"Private preview · {value} · Base {control.VERSION}"
    return ""


def integer(x):
    return (
        int(x)
        if type(x) is int or (isinstance(x, str) and re.fullmatch(r"[0-9]{1,24}", x))
        else None
    )


def channel(x):
    return (
        x
        if isinstance(x, str) and re.fullmatch(r"\d{1,9}x\d{1,9}x\d{1,6}", x)
        else None
    )


def code(exc):
    if isinstance(exc, PermissionError) or re.search(
        "denied|permission|forbidden|unauthorized", str(exc), re.I
    ):
        return "denied"
    if isinstance(exc, NotImplementedError):
        return "unsupported"
    if isinstance(exc, (TimeoutError, KeyError, TypeError, ValueError)):
        return "incomplete"
    return "unavailable"


class Native:
    """Only methods selected below, with the same pinned local daemon as the dashboard."""

    def __init__(self, cfg):
        self.lnd = cfg.get("backend") == "lnd"
        if self.lnd:
            import lnd

            self.client = lnd.Client(cfg["socket"], cfg["node"])
            if self.client.fingerprint != cfg["certificate"]:
                raise PermissionError()
            self.info=self.client.identity()
        else:
            import bridge

            self.path = Path(cfg["socket"])
            self.scope = bridge.credentials(self.path)
            if self.scope[1] != cfg["uid"]:
                raise PermissionError()
            self.info = self.read("getinfo")
            bridge.check_node(self.info, cfg["node"])

    def read(self, method, params=None):
        if self.lnd:
            return self.client.call(method, params, timeout=4)
        with socket.socket(socket.AF_UNIX) as s:
            end = time.monotonic() + 4
            s.settimeout(4)
            s.connect(str(self.path))
            if (
                struct.unpack(
                    "3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                )[:2]
                != self.scope
            ):
                raise PermissionError()
            s.sendall(
                json.dumps(
                    dict(id=1, jsonrpc="2.0", method=method, params=params or {})
                ).encode()
                + b"\n\n"
            )
            raw = bytearray()
            while not raw.endswith(b"\n\n"):
                s.settimeout(max(0.01, end - time.monotonic()))
                part = s.recv(65536)
                if not part or len(raw) + len(part) > 8000000 or time.monotonic() > end:
                    raise TimeoutError()
                raw.extend(part)
        if (method == "listforwards" and getattr(self, "precise", False)) or getattr(self,"decision_precision",False):
            from decimal import Decimal

            reply = json.loads(raw, parse_float=Decimal)
        else:
            reply = json.loads(raw)
        if reply.get("id") != 1 or reply.get("jsonrpc") != "2.0":
            raise ValueError()
        if "error" in reply:
            err = reply["error"]
            if err.get("code") == -32601:
                raise NotImplementedError()
            raise OSError(err.get("message", ""))
        return reply["result"]


class Truncated(TimeoutError):
    pass


def pages(rpc, key, start, end):
    offset = 0
    size = 500
    for _ in range(300 if key == "networkevents" else 160):
        if rpc.lnd:
            if key == "forwards":
                r = rpc.read(
                    "/v1/switch",
                    dict(
                        start_time=str(start),
                        end_time=str(end + 1),
                        index_offset=offset,
                        num_max_events=size,
                    ),
                )
                rows = r.get("forwarding_events", [])
            else:
                q = dict(index_offset=offset)
                if key == "payments":
                    q.update(max_payments=size, include_incomplete="true")
                else:
                    q.update(num_max_invoices=size)
                r = rpc.read("/v1/" + key + "?" + urlencode(q))
                rows = r.get(key, [])
        else:
            method = "listsendpays" if key == "payments" else "list" + key
            r = rpc.read(method, dict(index="created", start=offset, limit=size))
            rows = r[key]
        yield from rows
        if len(rows) < size:
            return
        nxt = (
            int(r.get("last_offset_index", r.get("last_index_offset", 0)))
            if rpc.lnd
            else int(rows[-1]["created_index"]) + 1
        )
        if nxt <= offset:
            break
        offset = nxt
    raise Truncated()


def project(f, lnd):
    if lnd:
        import lnd as backend

        stamp = integer(f.get("timestamp_ns"))
        t = stamp / 1e9 if stamp else int(f["timestamp"])
        src, dst = (backend.scid(f.get("chan_id_" + k, 0)) for k in ("in", "out"))
        status = "settled"
    else:
        t = f.get("received_time") or f["resolved_time"]
        src, dst = f.get("in_channel"), f.get("out_channel")
        status = f.get("status")
    if status not in ("settled", "local_failed", "failed", "offered"):
        status = "unknown"
    row = dict(
        at=t,
        status=status,
        incoming=channel(src),
        outgoing=channel(dst),
        volume=integer(f.get("amt_out_msat" if lnd else "out_msat")),
        received=integer(f.get("amt_in_msat" if lnd else "in_msat")),
        fee=integer(f.get("fee_msat")),
    )
    if lnd:
        row["timestamp_ns"] = stamp
    else:
        for k in (
            "created_index",
            "updated_index",
            "in_htlc_id",
            "out_htlc_id",
            "failcode",
        ):
            row[k] = integer(f.get(k))
        for k in ("received_time", "resolved_time"):
            if type(f.get(k)) in (int, float):
                row[k] = f[k]
    return row


def reconcile(parts, events, complete=True):
    """Match exact legacy identities first. Never collapse an identical repeated part."""
    grouped = defaultdict(list)
    old = defaultdict(Counter)
    missing = 0
    totals = Counter()
    for x in parts:
        if x["status"] != "settled":
            continue
        key = (int(x["at"]), x["incoming"], x["outgoing"], x["volume"], x["fee"])
        if None in key or not all(key[1:3]) or key[3] <= 0 or key[4] < 0:
            missing += 1
            continue
        totals["Native outgoing msat"] += key[3]
        totals["Native fees msat"] += key[4]
        ref = (key[1], x.get("in_htlc_id"), str(x["at"]), *key[2:])
        grouped[key].append(hashlib.sha256(json.dumps(ref).encode()).hexdigest())
    for ref, at, src, dst, volume, fee in events:
        if None in (src, dst, volume, fee):
            missing += 1
            continue
        old[at, src, dst, volume, fee][ref] += 1
        totals["Zeus outgoing msat"] += volume
        totals["Zeus fees msat"] += fee
    recorded = stable = extra = ambiguous = only = 0
    legacy = {(k[:3]) for k in old}
    for key in grouped.keys() | old.keys():
        a, b = grouped[key], old[key]
        n, m = len(a), sum(b.values())
        match = min(n, m)
        exact = sum((Counter(a) & b).values())
        stable += exact
        recorded += match
        only += m - match
        if (max(n, m) > 1 and n > exact and m) or (not m and key[:3] in legacy):
            ambiguous += n - exact
        if n > m:
            extra += n - m
            totals["Potential outgoing msat"] += (n - m) * key[3]
            totals["Potential fees msat"] += (n - m) * key[4]
    for label in (
        "Native outgoing",
        "Native fees",
        "Zeus outgoing",
        "Zeus fees",
        "Potential outgoing",
        "Potential fees",
    ):
        totals[label + " msat"] += 0
    if not complete:
        for label in ("Potential outgoing msat", "Potential fees msat"):
            totals[label] = "Unknown"
    return {
        "Already recorded · matching parts": recorded,
        "Stable identity matches": stable,
        "Existing with richer evidence · upper bound": recorded,
        "Potential additions · observed surplus": extra if complete else "Unknown",
        "Ambiguous or conflicting · overlaps": ambiguous,
        "Zeus only": only,
        "Unavailable · missing match fields": missing,
        **totals,
    }


# Table, time column, unit and retained meaning. No queries against wallet databases.
TABLES = {
    "economic_events": (
        "at",
        "settled parts",
        "Directional SCIDs, outgoing volume and actual fee in msat. Rolling 180 days.",
    ),
    "simple_attempts": (
        "at",
        "attempts",
        "Simple log · resolved rows expire after seven days. Unresolved rows may survive.",
    ),
    "jobs": (
        "created",
        "runs",
        "Creation time by job. Attempts use their own times. Finished runs can contain unresolved attempts.",
    ),
    "fee_history": (
        "at",
        "price rows",
        "Hourly peer price and liquidity metrics. No proof of the selected percentile, caps, compensation or step limits.",
    ),
    "fee_catalog": (
        "seen",
        "channel references",
        "Last seen SCID per channel. Older mappings can be overwritten.",
    ),
    "strategy_samples": (
        "at",
        "channel samples",
        "Sampled decision inputs, including peer percentiles. Full decisions and policy history unknown.",
    ),
    "strategy_log": (
        "at",
        "entries",
        "Recorded strategy activity. No reconstruction of missing decision inputs.",
    ),
    "economic_samples": (
        "at",
        "balance snapshots",
        "Advanced balance samples. No continuous spendable or receivable history.",
    ),
    "economic_runs": (
        "at",
        "reports",
        "Advanced run reports, separate from job receipts.",
    ),
    "data_channels": (
        "seen",
        "SCIDs",
        "Last observed channel and peer aliases. Reuse, renames and funding generations may be ambiguous.",
    ),
    "network_maps": (
        "at",
        "maps",
        "Topology, edge capacities and node summaries only. No historical per-direction base fee, ppm or HTLC limits. Missing edges, policy changes between maps and historical route availability unknown.",
    ),
    "connection_cycles": ("at", "checks", "Last connection sampling cycle."),
    "network_availability": (
        "day",
        "peer days",
        "Daily availability observations, not continuous uptime.",
    ),
    "peer_connections": (
        "day",
        "peer days",
        "Daily connectivity summaries. Exact transitions unknown.",
    ),
    "failures": (
        "stamp",
        "failed parts",
        "LND failure stream · direction and time only, 180-day pruning. Unobserved stream intervals cannot be recovered.",
    ),
}


def scan(home, cfg, days=180, end=None, rpc_factory=Native, save=False):
    end = int(time.time()) if end is None else end
    start = end - days * DAY
    node = cfg["node"]
    fork = cfg.get("backend") == "lnd"
    deadline = time.monotonic() + 65
    sources = {}
    parts = []
    events = []
    attempts = {}
    changes = []
    pings = defaultdict(Counter)
    key = secrets.token_bytes(32)

    def opaque(value):
        return hashlib.blake2b(str(value).encode(), key=key, digest_size=16).hexdigest()

    def check():
        if time.monotonic() > deadline:
            raise TimeoutError()

    def source(name, unit, note, precision="seconds", current=False):
        result = dict(
            name=name,
            unit=unit,
            note=note,
            precision=precision,
            status="unknown",
            count=0,
            first=None,
            last=None,
            details=Counter(),
            current=current,
        )
        sources[name] = result
        return result

    def add(s, at=None):
        s["count"] += 1
        if at is not None:
            s["first"] = min(s["first"] or at, at)
            s["last"] = max(s["last"] or at, at)

    def done(s):
        if s["status"] == "unknown":
            s["status"] = "available" if s["count"] else "empty"

    def attempt(label, run, at, amount, fee, outcome, origin):
        if at is not None and not start <= at <= end:
            return
        ref = opaque((run, label)) if label and run else opaque((origin, len(attempts)))
        state = outcome if outcome in ("settled", "failed") else "unresolved"
        cost = integer(fee)
        if cost is not None and cost < 0:
            cost = None
        entry = dict(
            origin=origin,
            at=at,
            outcome=state,
            amount_msat=integer(amount),
            fee_msat=cost if state == "settled" else None,
            quote_msat=cost if state != "settled" else None,
        )
        prior = attempts.get(ref)
        if not prior:
            attempts[ref] = dict(
                **entry,
                ref=ref,
                run=opaque(run),
                prepared=outcome == "prepared",
                observations=[entry],
            )
            return
        obs = prior["observations"]
        prior["prepared"] |= outcome == "prepared"
        prior["ambiguous"] = (
            any(x["origin"] == origin for x in obs)
            or entry["amount_msat"] is None
            or entry["amount_msat"] != prior["amount_msat"]
        )
        obs.append(entry)
        costs = {x["fee_msat"] for x in obs if x["fee_msat"] is not None}
        if prior["ambiguous"] or prior["outcome"] != state:
            prior["outcome"] = "unresolved"
            prior["conflict"] = True
        if not prior["ambiguous"]:
            prior["origin"] = "both"
        else:
            prior["origin"] = "ambiguous"
        if len(costs) > 1:
            prior["conflict"] = True
        prior["fee_msat"] = (
            next(iter(costs), None) if not prior.get("conflict") else None
        )
        if prior["at"] is None:
            prior["at"] = at

    # Short read-only SQL statements, bounded per table. Never call retention helpers.
    for table, (col, unit, note) in TABLES.items():
        if table == "failures" and not fork:
            continue
        if table in (
            "economic_samples",
            "economic_runs",
            "strategy_samples",
            "network_maps",
        ):
            note += " Rolling 180 days."
        s = source(
            table, unit, note, {"day": "UTC day", "stamp": "ns"}.get(col, "seconds")
        )
        detail = s["details"]
        path = home / (
            "forward-failures.sqlite" if table == "failures" else "control.sqlite"
        )
        try:
            check()
            if path.is_symlink() or not path.is_file():
                raise FileNotFoundError()
            with closing(
                sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)
            ) as db:
                db.execute("PRAGMA query_only=ON")
                db.execute("PRAGMA trusted_schema=OFF")
                until = min(deadline, time.monotonic() + 2)
                db.set_progress_handler(lambda: int(time.monotonic() > until), 5000)
                columns = {r[1] for r in db.execute("pragma table_info(" + table + ")")}
                if not columns:
                    raise NotImplementedError()
                if table == "jobs":
                    total = 0
                    for i, (raw,) in enumerate(
                        db.execute(
                            "select body from jobs order by rowid desc limit 5001"
                        )
                    ):
                        total += len(raw)
                        if i >= 5000 or total > 40000000:
                            raise Truncated()
                        j = json.loads(raw)
                        if j.get("node") != node:
                            continue
                        kind = j.get("kind")
                        if start <= j["created"] <= end:
                            add(s, j["created"])
                            mode = (
                                "Advanced"
                                if "advanced_revision" in j
                                else "Simple"
                                if "schedule_revision" in j
                                else "Other / manual"
                            )
                            detail[
                                mode + " rebalances"
                                if kind in ("balance", "shift")
                                else "Fee jobs"
                                if kind == "fees"
                                else "Other jobs"
                            ] += 1
                        if kind not in ("balance", "shift"):
                            continue
                        for a in j.get("attempts", []):
                            if a.get("at") is None:
                                if start <= j["created"] <= end:
                                    attempt(
                                        a.get("label"),
                                        j["id"],
                                        None,
                                        a.get("amount"),
                                        a.get("fee"),
                                        a.get("result"),
                                        "job",
                                    )
                                    detail["Undated attempts · scoped by run"] += 1
                                    s["status"] = "incomplete"
                                    s["missing_time"] = True
                                continue
                            attempt(
                                a.get("label"),
                                j["id"],
                                a["at"],
                                a.get("amount"),
                                a.get("fee"),
                                a.get("result"),
                                "job",
                            )
                    done(s)
                    continue
                scale = {"day": DAY, "stamp": 1e-9}.get(col, 1)
                lo, hi = int(start / scale), int(end / scale)
                if col == "stamp":
                    lo, hi = start * 10**9, end * 10**9
                where = f" from {table} where node=? and {col} between ? and ?"
                args = (node, lo, hi)
                count, first, last = db.execute(
                    f"select count(*),min({col}),max({col})" + where, args
                ).fetchone()
                s.update(
                    count=count,
                    first=first * scale if count else None,
                    last=last * scale if count else None,
                )
                if table == "fee_history":
                    detail["Channel rows"] = db.execute(
                        "select count(*)"
                        + where
                        + " and channel not in ('','@network')",
                        args,
                    ).fetchone()[0]
                    detail["Aggregate and benchmark rows"] = (
                        count - detail["Channel rows"]
                    )
                if "hour" in columns:
                    hours, first, last = db.execute(
                        "select count(distinct cast(at/3600 as integer)),min(at),max(at)"
                        + where,
                        args,
                    ).fetchone()
                    detail["Distinct sampled hours"] = hours
                    if hours:
                        detail["Pre-observation hours"] = int(
                            first // 3600 - start // 3600
                        )
                        detail["Internal missing hours"] = int(
                            last // 3600 - first // 3600 + 1 - hours
                        )
                        detail["Seconds since last sample"] = int(end - last)
                    s["note"] += (
                        " Occupied UTC buckets do not establish continuous coverage."
                    )
                if table == "economic_events":
                    events = list(
                        db.execute(
                            "select ref,at,incoming,outgoing,volume,fee"
                            + where
                            + " limit 80000",
                            args,
                        )
                    )
                    if count > len(events):
                        s["truncated"] = True
                        s["status"] = "incomplete"
                if table == "simple_attempts":
                    for label, outcome, at, raw in db.execute(
                        "select label,outcome,at,detail"
                        + where
                        + " order by at desc limit 50000",
                        args,
                    ):
                        a = json.loads(raw)
                        attempt(
                            label,
                            a.get("run"),
                            at,
                            a.get("amount"),
                            a.get("fee"),
                            outcome,
                            "log",
                        )
                    if count > 50000:
                        s["truncated"] = True
                        s["status"] = "incomplete"
                if table == "data_channels":
                    detail["Peers with multiple SCIDs"] = db.execute(
                        "select count(*) from (select peer"
                        + where
                        + " group by peer having count(distinct scid)>1)",
                        args,
                    ).fetchone()[0]
                if table == "fee_catalog":
                    detail["Distinct channel identities"] = db.execute(
                        "select count(distinct channel)" + where, args
                    ).fetchone()[0]
                done(s)
        except Exception as exc:
            s["status"] = code(exc)
            if isinstance(exc, Truncated):
                s["truncated"] = True
    for table in (
        "simple_fees",
        "advanced_fees",
        "economic_settings",
        "strategies",
        "rebalance_profiles",
    ):
        s = source(
            table,
            "saved profiles",
            "Current settings only. Past percentile, caps, compensation, step limits and decision inputs cannot be inferred.",
            "as observed",
            True,
        )
        try:
            check()
            path = home / "control.sqlite"
            if path.is_symlink():
                raise PermissionError()
            with closing(
                sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)
            ) as db:
                if not db.execute("pragma table_info(" + table + ")").fetchone():
                    raise NotImplementedError()
                s["count"] = len(
                    db.execute(
                        "select 1 from " + table + " where node=? limit 101", (node,)
                    ).fetchall()
                )
                if s["count"] > 100:
                    raise Truncated()
                done(s)
        except Exception as exc:
            s["status"] = code(exc)
            if isinstance(exc, Truncated):
                s["truncated"] = True
    s = source(
        "Rebalance overlap",
        "attempt groups",
        "Job ID, unique attempt label and amount must agree. Log and job clocks may differ. Prepared is historical evidence, not proof of a pending payment. Conflicting groups excluded from confirmed costs. Includes manual activity.",
    )
    for a in attempts.values():
        add(s, a["at"])
        s["details"][a["outcome"]] += 1
        if a["origin"] == "both":
            s["details"]["In both logs"] += 1
        if a["prepared"]:
            s["details"]["Prepared"] += 1
        if any(o["quote_msat"] is not None for o in a["observations"]):
            s["details"]["Quoted only · groups"] += 1
        if a.get("conflict"):
            s["status"] = "conflicting"
        elif a["outcome"] == "settled":
            if a["fee_msat"] is None:
                s["details"]["Missing costs"] += 1
            else:
                s["details"]["Confirmed costs · msat"] += a["fee_msat"]
                s["details"]["Known costs"] += 1
        if a.get("conflict"):
            s["details"]["Conflicting"] += 1
    s["details"]["In both logs"] += 0
    s["details"]["unresolved"] += 0
    deps = [
        t
        for t in ("jobs", "simple_attempts")
        if sources[t]["status"] not in ("available", "empty")
    ]
    if deps:
        s["note"] += (
            " Shares gaps with "
            + ", ".join("Job receipts" if x == "jobs" else "Simple log" for x in deps)
            + "."
        )
        if s["status"] == "unknown":
            s.update(status="incomplete", dependent=True)
    done(s)
    try:
        rpc = rpc_factory(cfg)
        error = None
    except Exception as exc:
        error = code(exc)
    retention = {}
    if not error and not fork:
        try:
            retention = {
                k: v.get("value_int")
                for k, v in rpc.read("listconfigs")["configs"].items()
                if k.startswith("autoclean-") and k.endswith("-age")
            }
        except Exception:
            pass
    for name, unit, note in [
        (
            "forwards",
            "parts",
            "Failed means downstream, local_failed means local, offered is pending. A failed part does not prove a lost payment or revenue.",
        ),
        (
            "networkevents",
            "events",
            "Connection transitions and routine pings only. No active probes.",
        ),
        (
            "payments",
            "payments" if fork else "payment parts",
            "Native sends. Payment parts and dashboard attempts are separate units.",
        ),
        (
            "invoices",
            "receipts",
            "Settled receipts by paid time. Unpaid invoices excluded.",
        ),
        ("chainmoves", "movements", "Native on-chain movements."),
        ("channelmoves", "movements", "Native channel movements."),
        ("htlcs", "HTLCs", "No event time. Retained HTLC states across all dates."),
    ]:
        s = source(
            name,
            unit,
            note,
            "undated"
            if name == "htlcs"
            else "ns or seconds"
            if fork
            else "seconds · native precision",
        )
        d = s["details"]
        if fork and name not in ("forwards", "payments", "invoices"):
            s["status"] = "unsupported"
            continue
        if error:
            s["status"] = error
            continue
        if name == "forwards":
            for k in ("settled", "failed", "local_failed", "offered", "unknown"):
                if not fork or k == "settled":
                    d[k] = 0
            if fork:
                s["note"] += (
                    " LND reports settlements only, with one timestamp and page offsets. See failures for observed stream events."
                )
        for k, v in retention.items():
            if (
                name.rstrip("s") in k
                or (name == "payments" and "pay" in k)
                or (name == "invoices" and "invoice" in k)
            ):
                d[k + " · seconds"] = v
        try:
            for x in pages(rpc, name, start, end):
                check()
                if name == "htlcs":
                    add(s)
                    d["With channel ID"] += int(bool(x.get("short_channel_id")))
                    continue
                if name == "invoices":
                    if not (
                        x.get("settled")
                        or x.get("status") == "paid"
                        or x.get("state") == "SETTLED"
                    ):
                        continue
                    at = x.get("paid_at") or x.get("settle_date")
                elif name == "forwards":
                    try:
                        f = project(x, fork)
                        at = f["at"]
                    except (ValueError, TypeError, KeyError):
                        at = None
                elif name == "payments":
                    at = x.get("created_at") or x.get("creation_date")
                else:
                    at = x.get("timestamp")
                if not at:
                    s["status"] = "incomplete"
                    d["Unknown time"] += 1
                    continue
                at = float(at)
                if not math.isfinite(at):
                    raise ValueError()
                if not start <= at <= end:
                    continue
                add(s, at)
                if name == "forwards":
                    parts.append(f)
                    d[f["status"]] += 1
                    for field in (
                        "incoming",
                        "outgoing",
                        "received",
                        "volume",
                        "fee",
                        "created_index",
                        "received_time",
                        "resolved_time",
                        "failcode",
                        "timestamp_ns",
                    ):
                        d["With " + field] += int(f.get(field) is not None)
                elif name == "payments" and fork:
                    d["HTLC parts"] += len(x.get("htlcs", []))
                elif name == "networkevents":
                    kind = x.get("type")
                    if kind not in ("ping", "connect", "disconnect", "connect_fail"):
                        kind = "other"
                    d[kind] += 1
                    peer = opaque(x.get("peer_id"))
                    if kind == "ping":
                        bucket = pings[peer, int(at) // 3600]
                        bucket["count"] += 1
                        duration = integer(x.get("duration_nsec"))
                        if duration is not None:
                            bucket["timed"] += 1
                            bucket["total_ns"] += duration
                    else:
                        changes.append(
                            dict(
                                peer=peer,
                                at=at,
                                kind=kind,
                                index=integer(x.get("created_index")),
                            )
                        )
            done(s)
        except Exception as exc:
            s["status"] = "incomplete" if s["count"] else code(exc)
            if isinstance(exc, Truncated):
                s["truncated"] = True
    if fork:
        s = source(
            "Chain transactions",
            "transactions",
            "Wallet transaction time. No block time inference or per-channel movement attribution.",
        )
        try:
            if error:
                s["status"] = error
            else:
                check()
                for tx in rpc.read("/v1/transactions").get("transactions", []):
                    at = int(tx["time_stamp"])
                    if start <= at <= end:
                        add(s, at)
                done(s)
        except Exception as exc:
            s["status"] = code(exc)
            if isinstance(exc, Truncated):
                s["truncated"] = True
    for name, path, field in (
        [
            ("Open", "/v1/channels", "channels"),
            ("Pending", "/v1/channels/pending", None),
            ("Closed", "/v1/channels/closed", "channels"),
            ("Learned bounds", "/v2/router/mc", "pairs"),
        ]
        if fork
        else [
            ("Open and pending", "listpeerchannels", "channels"),
            ("Closed", "listclosedchannels", "closedchannels"),
            ("Learned bounds", "askrene-listlayers", "layers"),
        ]
    ):
        learned = name == "Learned bounds"
        s = source(
            name,
            "pairs" if learned and fork else "layers" if learned else "channels",
            "Learned estimates only. Current advertisements do not establish historic policies."
            if learned
            else "All retained identities now. Parallel links, aliases and funding changes are not interchangeable. Funding references cannot prove every splice generation. No complete lifecycle timeline.",
            "as observed",
            True,
        )
        d = s["details"]
        try:
            if error:
                s["status"] = error
                continue
            check()
            r = rpc.read(path)
            rows = (
                r.get(field, [])
                if field
                else [
                    p.get("channel", {})
                    for k, v in r.items()
                    if k.startswith(("pending_", "waiting_close"))
                    and isinstance(v, list)
                    for p in v
                ]
            )
            peers = Counter()
            for x in rows:
                add(s)
                if learned:
                    if not fork:
                        d["Constraints"] += len(x.get("constraints", []))
                    continue
                peer = (
                    x.get("peer_id")
                    or x.get("remote_pubkey")
                    or x.get("remote_node_pub")
                )
                if peer:
                    peers[peer] += 1
                for title, keys in [
                    ("SCID", ("short_channel_id", "chan_id")),
                    ("Alias", ("alias", "alias_scids")),
                    ("Funding reference", ("funding_txid", "channel_point")),
                    ("Spendable", ("spendable_msat",)),
                    ("Receivable", ("receivable_msat",)),
                    ("State history", ("state_changes",)),
                ]:
                    d[title] += int(any(x.get(k) is not None for k in keys))
                d["Pending HTLCs"] += len(x.get("pending_htlcs", x.get("htlcs", [])))
                if not fork:
                    d["Connected"] += int(bool(x.get("peer_connected")))
                    d[
                        "Open" if x.get("state") == "CHANNELD_NORMAL" else "Other state"
                    ] += 1
                    if "AWAITING" in x.get("state", "") or "OPENING" in x.get(
                        "state", ""
                    ):
                        d["Opening or awaiting"] += 1
            if name in ("Open", "Open and pending"):
                s["note"] += (
                    " Counts show channels with evidence out of all listed channels. Zero is reported. Ownership differs from spendable and receivable room."
                )
                s["note"] += (
                    " LND reports sat. Constraints alone provide no policy."
                    if fork
                    else " CLN ownership in msat. Remote share derived from total minus local."
                )

                def valid(x):
                    v = integer(x)
                    return v is not None and v >= 0

                policies = {}
                if fork and rows:
                    try:
                        check()
                        for e in rpc.read("/v1/graph?include_unannounced=true")[
                            "edges"
                        ]:
                            for side in ("node1", "node2"):
                                if e.get(side + "_pub") == node:
                                    policies[str(e["channel_id"])] = (
                                        e.get(side + "_policy") or {}
                                    )
                    except Exception:
                        s["note"] += " Local graph policy source unavailable."
                for x in rows:
                    local = x.get("local_balance" if fork else "to_us_msat")
                    total = x.get("capacity" if fork else "total_msat")
                    ok = valid(local) and (
                        not valid(total) or integer(local) <= integer(total)
                    )
                    d["Local ownership"] += int(ok)
                    d["Zero local ownership"] += int(ok and integer(local) == 0)
                    if fork:
                        remote = x.get("remote_balance")
                        known = valid(remote) and (
                            not valid(total) or integer(remote) <= integer(total)
                        )
                        terms = [policies.get(str(x.get("chan_id")), {})]
                        d["Remote ownership"] += int(known)
                        d["Zero remote ownership"] += int(
                            known and integer(remote) == 0
                        )
                        d["Active"] += int(x.get("active") is True)
                    else:
                        known = ok and valid(total)
                        d["Derived remote share"] += int(known)
                        d["Zero derived share"] += int(
                            known and integer(local) == integer(total)
                        )
                        terms = [x, (x.get("updates") or {}).get("local") or {}]
                    d["With current policy terms"] += int(
                        any(
                            valid(p.get("fee_base_msat"))
                            and valid(
                                p.get(
                                    "fee_rate_milli_msat"
                                    if fork
                                    else "fee_proportional_millionths"
                                )
                            )
                            for p in terms
                        )
                    )
            if not learned:
                d["Peers with multiple channels"] = sum(n > 1 for n in peers.values())
            done(s)
        except Exception as exc:
            s["status"] = code(exc)
            if isinstance(exc, Truncated):
                s["truncated"] = True
    for name in ("fee_catalog", "fee_history"):
        sources[name]["note"] += " Rolling 180 days."
    for row in sources.values():
        name = row["name"]
        if name in (
            "forwards",
            "payments",
            "invoices",
            "networkevents",
            "chainmoves",
            "channelmoves",
            "htlcs",
        ):
            row["note"] += (
                " Limit 150,000." if name == "networkevents" else " Limit 80,000."
            ) + " Oldest first. Latest records may be absent if interrupted or capped."
        row["note"] += {
            "jobs": " Newest 5,000 runs or 40M characters. Missing timestamps scoped by run only.",
            "simple_attempts": " Newest 50,000 rows.",
            "economic_events": " Matching limited to 80,000 rows.",
            "networkevents": " Counts individual events including pings.",
        }.get(name, "")
        if row.get("unit") == "saved profiles":
            row["note"] += " Limit 100."
        if row.get("truncated"):
            row["note"] += " Truncated. Unobserved range unknown."
        elif (
            row["status"] == "incomplete"
            and not row.get("dependent")
            and not row.get("missing_time")
            and not row["details"].get("Unknown time")
        ):
            row["note"] += " Interrupted or invalid data. Remaining range unknown."
        if row["name"] == "forwards":
            row["note"] += (
                " Amounts and fees in msat. Native expiry unknown unless listed."
            )
        if row["name"] == "networkevents" and not row["details"].get(
            "autoclean-networkevents-age · seconds"
        ):
            row["note"] += " Native expiry unknown."
    complete = all(
        sources[t]["status"] in ("available", "empty")
        for t in ("economic_events", "forwards")
    )
    recovery = reconcile(parts, events, complete)
    gaps = [
        s["name"]
        for s in sources.values()
        if not s.get("dependent") and s["status"] not in ("available", "empty")
    ]
    result = dict(
        start=start,
        end=end,
        backend="LND" if fork else "CLN",
        sources=list(sources.values()),
        recovery=recovery,
        gaps=gaps,
    )
    if save:
        return dict(
            version=1,
            coverage=result,
            forwards=parts,
            network=changes,
            attempts=list(attempts.values()),
            pings=[dict(peer=p, hour=h, **stats) for (p, h), stats in pings.items()],
        )
    return result


def snapshot_status(home):
    path = home / SNAP
    if not path.exists():
        return dict(status="No snapshot")
    try:
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise ValueError()
        file = path / "facts.json"
        if file.is_symlink() or file.stat().st_size > LIMIT:
            raise ValueError()
        raw = file.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != (path / "SHA256").read_text().strip():
            raise ValueError()
        obj = json.loads(raw)
        if obj["version"] != 1:
            raise ValueError()
        return dict(
            status="Verified",
            bytes=len(raw),
            digest=digest,
            at=obj["saved"],
            end=obj["coverage"]["end"],
            gaps=obj["coverage"]["gaps"],
            counts={
                k: len(obj[k]) for k in ("forwards", "network", "pings", "attempts")
            },
        )
    except Exception:
        return dict(status="Integrity check failed")


def preserve(home, evidence):
    """Host-only one-shot operation. No web route invokes this function."""
    final = home / SNAP
    if final.exists() or final.is_symlink():
        raise FileExistsError()
    if shutil.disk_usage(home).free < 2 * LIMIT:
        raise OSError("Low disk space")
    evidence = dict(evidence, saved=int(time.time()))
    data = json.dumps(evidence, separators=(",", ":"), allow_nan=False).encode()
    if len(data) > LIMIT:
        raise ValueError("Snapshot limit exceeded")
    temp = Path(tempfile.mkdtemp(dir=home, prefix=".history-"))
    try:
        for name, value in (
            ("facts.json", data),
            ("SHA256", hashlib.sha256(data).hexdigest().encode()),
        ):
            with os.fdopen(
                os.open(temp / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
            ) as out:
                out.write(value)
                out.flush()
                os.fsync(out.fileno())
            if (temp / name).read_bytes() != value:
                raise OSError("Read-back failed")
        os.rename(temp, final)
    finally:
        if temp.exists():
            shutil.rmtree(temp)
    result = snapshot_status(home)
    if result["status"] != "Verified":
        raise OSError("Verification failed")
    return result


def request(home, cfg, body):
    if (
        not cfg.get("node")
        or body.get("node") != cfg["node"]
        or set(body) - {"action", "node", "days", "refresh"}
        or type(body.get("refresh", False)) is not bool
    ):
        raise ValueError("Invalid inventory request.")
    days = body.get("days", 180)
    if type(days) != int or days not in (1, 7, 30, 90, 180):
        raise ValueError("Invalid period.")
    key = (home, cfg["node"])
    with _lock:
        item = _state.setdefault(key, dict(running=False))
        if body.get("refresh") and not item["running"]:

            def worker():
                try:
                    result = scan(home, cfg, days)
                    result["snapshot"] = snapshot_status(home)
                    with _lock:
                        item.update(result=result)
                except Exception:
                    with _lock:
                        item.update(message="Scan failed. Previous results retained.")
                finally:
                    with _lock:
                        item.update(running=False)

            item.update(running=True, message="")
            try:
                threading.Thread(
                    target=worker, daemon=True, name="history-inventory"
                ).start()
            except RuntimeError:
                item.update(running=False, message="Scan unavailable.")
        return dict(item, preview=badge(home))
