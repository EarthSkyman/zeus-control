"""Operator-only retrospective evidence. No financial writer or command dispatcher."""

from datetime import datetime
import re, hashlib, json, sqlite3, time, threading, shutil, zlib, math
from collections import Counter, defaultdict
from contextlib import closing, contextmanager, nullcontext
from urllib.parse import urlencode
import inventory, live_fields as fields, live_store as store, live
from live_store import NS, pack
from live_fields import digest, number

DAY = 86400
VERSION = 1
BATCH = 96
GROUPS = ("forwards", "attempts", "support")
DAILY = ("network_availability", "peer_connections")
TERMINAL = ("settled", "local_failed", "failed")


class Stop(Exception):
    pass


class Drift(Exception):
    pass


class Limit(Exception):
    pass


def scratch_body(raw):
    # Only the disposable plan uses BLOBs. Hash and store the original JSON.
    if len(raw) >= 512:
        encoded = zlib.compress(raw.encode(), 1)
        if len(encoded) < len(raw):
            return encoded
    return raw


def original_body(raw):
    return zlib.decompress(raw).decode() if isinstance(raw, bytes) else raw


def stamp(x):
    return fields.stamp(x) if x else None


@contextmanager
def reader(path):
    if not path.is_file() or path.is_symlink():
        raise FileNotFoundError
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("pragma query_only=on")
        db.execute("pragma trusted_schema=off")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 8000000)
        yield db


def exists(db, t):
    return bool(
        db.execute(
            "select 1 from sqlite_master where type='table' and name=?", (t,)
        ).fetchone()
    )


def meta(worker):
    m = worker.m
    m.secure()
    out = dict(
        binding=worker.binding, epoch=1, budget=1024, rev=0, pauses=[], mode="disabled"
    )
    if m.path.exists():
        with m.transaction(False) as db:
            s = store.state(db, worker.binding)
            if s:
                if s["mode"] == "blocked":
                    raise Drift
                out.update(
                    {
                        k: s[k]
                        for k in ("epoch", "budget", "rev", "mode", "since", "boundary")
                    }
                )
                p = store.feed(db, "forwards")["progress"]
                if p.get("reset"):
                    raise Drift
                out["pauses"] = [
                    tuple(r)
                    for r in db.execute(
                        "select start,stop from live_gaps where feed='forwards' and reason='paused' order by id"
                    )
                ]
                if any(b is not None and b < a for a, b in out["pauses"]):
                    raise Drift
    return out


def legacy(x, fork):
    if fork:
        t = (
            int(x["timestamp_ns"]) / 1e9
            if x.get("timestamp_ns")
            else int(x["timestamp"])
        )
    else:
        t = x.get("received_time") or x.get("resolved_time")
        if t is not None and not isinstance(t, (str, int)):
            t = float(t)
    f = fields.forward(x, fork)
    key = (
        f["incoming"],
        f["in_id"],
        str(t),
        f["outgoing"],
        f["out_msat"],
        f["fee_msat"],
    )
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


def direction(f):
    return (f.get("incoming") or "?") + " → " + (f.get("outgoing") or "?")


def prefix(at):
    return time.strftime("%Y-%m-%d", time.gmtime(at // NS)) if at else "Undated"


FEE = "own base rank lower upper inbound outbound weighted offers fixedlower fixedinbound fixedupper fixedoutbound fixedweighted fixedrank".split()
SIZED = "effective outRate ourRate cap25 cap50 cap75 prob25 prob50 prob75 count rateRank capRank probRank capital liquidity".split()
NETWORK = "median p25 p50 p75 policies nodes effective".split()
INPUTS = """
channel.base channel.ppm channel.capacity channel.ratio channel.spendable channel.receivable
channel.uptime channel.local_balance channel.remote_balance simple.base simple.ppm simple.low
simple.high simple.trigger simple.target simple.room peer.offers peer.capacity peer.channels
peer.centrality node.capacity node.ratio peer.ppm_p25 peer.ppm_p50 peer.ppm_p75 peer.base_p25
peer.base_p50 peer.base_p75 peer.effective_p25 peer.effective_p50 peer.effective_p75
network.p25 network.p50 network.p75
""".split()
SIZE = r"[1-9][0-9]{0,15}"
METRIC = re.compile("(" + "|".join(SIZED) + ")(" + SIZE + ")")


def project_fields(data, keys, stats, size="all", suffix="", ignored=(), prefix=""):
    # Only public field names and canonical satoshi denominations reach diagnostics.
    totals = stats.setdefault(size, {})
    if len(stats) > 1024:
        raise Limit
    result = {}
    for key in keys:
        name = key + suffix
        counts = totals.setdefault(prefix + key, Counter(available=0, preserved=0, excluded=0, missing=0))
        v = data.get(name)
        if v is None:
            counts["missing"] += 1
            if name in data:
                result[name] = None
        else:
            counts["available"] += 1
            if type(v) is int or (type(v) is float and math.isfinite(v)):
                result[name] = v
                counts["preserved"] += 1
            else:
                counts["excluded"] += 1
    if not suffix:
        extra = len(data.keys() - set(keys) - set(ignored))
        if extra:
            totals.setdefault("other", Counter(available=0, preserved=0, excluded=0, missing=0)).update(
                available=extra, excluded=extra
            )
    return result


def project_sample(table, x, stats=None):
    if stats is None:
        stats = {}
    body = {}
    for k in ("hour", "bucket", "enabled", "samples", "reserved"):
        if k in x:
            body[k] = number(x[k])
    if x.get("channel"):
        body["channel"] = digest(x["channel"])
    if x.get("peer"):
        body["peer"] = digest(x["peer"])
    if "scid" in x:
        body["scid"] = inventory.channel(x["scid"])
    if table in ("fee_history", "strategy_samples"):
        data = json.loads(x.get("metrics", x.get("inputs")))
        if table == "strategy_samples":
            body["sample"] = project_fields(data, INPUTS, stats)
        elif x["channel"] == "@network":
            sizes = {k for k, v in data.items() if re.fullmatch(SIZE, k) and isinstance(v, dict)}
            project_fields(data, (), stats, ignored=sizes)
            body["sample"] = {
                k: project_fields(data[k], NETWORK, stats, k, prefix="network.") for k in sorted(sizes)
            }
        else:
            sized = {k: m[2] for k in data if (m := METRIC.fullmatch(k))}
            sample = project_fields(data, FEE, stats, ignored=sized)
            for size in sorted(set(sized.values())):
                sample.update(project_fields(data, SIZED, stats, size, size))
            body["sample"] = sample
        body["scope"] = (
            "benchmark"
            if x["channel"] == "@network"
            else "channel"
            if x["channel"]
            else "aggregate"
        )
    if table == "economic_samples":
        body["balances"] = {
            k: [number(v) for v in a[:5]]
            for k, a in json.loads(x["balances"]).items()
            if inventory.channel(k) and isinstance(a, list)
        }
        body["balance_msat"] = {}
        for channel, values in body["balances"].items():
            local, capacity = (values + [None, None])[:2]
            remote = capacity - local if None not in (local, capacity) and 0 <= local <= capacity else None
            body["balance_msat"][channel] = project_fields(
                dict(local=local, remote=remote, capacity=capacity),
                ("local", "remote", "capacity"), stats
            )
            names = ("spendable", "demand", "rate")
            project_fields(dict(zip(names, values[2:])), names, stats)
    if table == "economic_runs":
        report = json.loads(x["report"])
        body["checked"] = number(report.get("checked"))
        body["offers"] = (
            len(report["offers"]) if isinstance(report.get("offers"), list) else None
        )
    if table == "network_maps":
        z = zlib.decompressobj()
        raw = z.decompress(x["graph"], 8000000)
        if not z.eof:
            raise Limit
        graph = json.loads(raw)
        body.update(nodes=len(graph["nodes"]), edges=len(graph["edges"]))
    if table == "strategy_log":
        body["kind"] = x["kind"] if x.get("kind") in ("fees", "balance") else "other"
    return body


class Plan:
    def __init__(self, w, start, end, groups, check=lambda: None):
        self.w = w
        self.m = w.m
        self.home = w.m.home
        self.node = w.cfg["node"]
        self.start, self.end = start, end
        self.groups = groups
        self.check = check
        self.profile = meta(w)
        self.scope = digest([VERSION, self.profile["binding"], self.profile["epoch"]])
        self.sources = {}
        self.high = {}
        self.after = {}
        self.serial = Counter()
        self.legacy_attempts = {}
        self.cutoff_slots = set()
        self.ping_times = {}
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        # Larger pages avoid a whole overflow page for each wide WITHOUT ROWID
        # sample. Keep the same 128 MiB scratch budget across SQLite builds.
        self.db.executescript("""pragma page_size=16384;pragma temp_store=memory;pragma max_page_count=8192;
  create table plan(src text,key text,at integer,day text,pair text,status text,reason text,fact text,body text,kind text,primary key(src,key)) without rowid;
  create index fact_match on plan(fact);
  create table staging(id integer primary key,body text,ref text);

  """)
        self.t0 = time.monotonic()
        self.count = 0
        self.anchors = {}
        self.checked = 0

    def close(self):
        self.db.close()

    def tick(self):
        self.check()
        if time.monotonic() - self.t0 > 300 or self.count > 160000:
            raise Limit

    def anchor(self, name, x):
        self.checked += 1
        if self.checked % 250 == 0:
            self.tick()
        self.anchors[name] = max(self.anchors.get(name, 0), x)

    def source(self, name, precision="seconds", note=""):
        return self.sources.setdefault(
            name,
            dict(
                precision=precision,
                note=note,
                status="retained",
                counts=Counter(),
                examined=0,
            ),
        )

    def miss(self, name, reason, n=1):
        s = self.source(name)
        s["examined"] += n
        s["counts"][reason] += n

    def allowed(self, name, at, end=None):
        if not at:
            self.miss(name, "undated · excluded")
            return False
        if at < (int(time.time()) - 180 * DAY) * NS:
            self.miss(name, "expired")
            return False
        if not self.start * NS <= at < self.end * NS:
            self.miss(name, "outside window")
            return False
        if end and end < at:
            self.miss(name, "clock uncertain")
            return False
        if any(
            (end or at) >= a and (b is None or at < b)
            for a, b in self.profile["pauses"]
        ):
            self.miss(name, "pause or uncertain span")
            return False
        return True

    def add(
        self,
        src,
        key,
        at,
        body,
        reason="additional",
        fact=None,
        kind="support",
        status=None,
        pair=None,
    ):
        self.count += 1
        if self.count % 128 == 0:
            self.tick()
        k = digest([self.scope, src, key])
        fact = fact or k
        self.db.execute(
            "insert into plan values(?,?,?,?,?,?,?,?,?,?)",
            (
                src,
                k,
                at,
                prefix(at),
                pair or direction(body),
                status or body.get("status", "observed"),
                reason,
                fact,
                scratch_body(pack(body)) if kind == "support" else pack(body),
                kind,
            ),
        )

    def attempt(self, src, run, label, at, amount, cost, state, mode, run_at=None):
        if not self.allowed(src, at or run_at):
            return
        if (
            not at
            and self.profile["pauses"]
            and any((run_at or 0) < (b or 2**63) for a, b in self.profile["pauses"])
        ):
            self.miss(src, "undated across pause")
            return
        status = state if state in ("settled", "failed") and at else "unresolved"
        body = dict(
            run=digest(run),
            amount_msat=number(amount),
            status=status,
            fee_msat=number(cost) if status == "settled" else None,
            mode=mode,
            run_at=run_at,
            at=at,
        )
        token = (
            digest([self.scope, "attempt", run, label])
            if run and label
            else digest([src, body])
        )
        identity = token
        self.serial[src, token] += 1
        i = self.serial[src, token]
        prev = self.db.execute("select * from plan where fact=?", (token,)).fetchone()
        reason = "additional" if run and label else "identity unknown"
        if prev:
            other = json.loads(prev["body"])
            same = (
                other["amount_msat"] is not None
                and other["amount_msat"] == body["amount_msat"]
                and other["status"] == status
                and (
                    None in (body["fee_msat"], other["fee_msat"])
                    or body["fee_msat"] == other["fee_msat"]
                )
            )
            reason = (
                "linked attempt"
                if same and prev["src"] != src and i == 1
                else "disputed attempt"
            )
            if reason.startswith("disputed"):
                self.db.execute(
                    "update plan set reason=? where fact=?", (reason, token)
                )
                token = digest([token, src, i])
        key = digest([self.scope, src, (identity, i)])
        self.legacy_attempts[key] = (identity, i)
        self.add(src, (identity, i), at, body, reason, token, "attempt")

    def local(self, t):
        col, unit, note = inventory.TABLES[t]
        self.source(
            t,
            {"day": "UTC day", "stamp": "ns"}.get(col, "seconds"),
            unit + " · " + note,
        )
        with reader(
            self.home
            / ("forward-failures.sqlite" if t == "failures" else "control.sqlite")
        ) as db:
            if not exists(db, t):
                raise FileNotFoundError
            sql = (
                "select * from "
                + t
                + (" order by id" if t == "jobs" else " where node=?")
            )
            for i, r in enumerate(db.execute(sql, () if t == "jobs" else (self.node,))):
                if i % 128 == 0:
                    self.tick()
                x = dict(r)
                self.anchor(t, i + 1)
                if t == "jobs":
                    j = json.loads(x["body"])
                    if j.get("node") != self.node or j.get("kind") not in (
                        "balance",
                        "shift",
                    ):
                        continue
                    mode = (
                        "Advanced"
                        if "advanced_revision" in j
                        else "Simple"
                        if "schedule_revision" in j
                        else "Custom"
                        if "strategy_revision" in j
                        else "manual or unknown"
                    )
                    for a in j.get("attempts", []):
                        self.attempt(
                            t,
                            j["id"],
                            a.get("label"),
                            stamp(a.get("at")),
                            a.get("amount"),
                            a.get("fee"),
                            a.get("result"),
                            mode,
                            stamp(j.get("created")),
                        )
                    continue
                at = (
                    x[col]
                    if col == "stamp"
                    else stamp(x[col] * DAY if col == "day" else x[col])
                    if x[col]
                    else None
                )
                if t == "simple_attempts":
                    a = json.loads(x["detail"])
                    self.attempt(
                        t,
                        a.get("run"),
                        x["label"],
                        at,
                        a.get("amount"),
                        a.get("fee"),
                        x["outcome"],
                        "Simple",
                    )
                    continue
                if not self.allowed(
                    t, at, at + DAY * NS - 1 if at and col == "day" else None
                ):
                    continue
                if t == "economic_events":
                    f = dict(
                        incoming=inventory.channel(x["incoming"]),
                        outgoing=inventory.channel(x["outgoing"]),
                        out_msat=number(x["volume"]),
                        fee_msat=number(x["fee"]),
                        status="settled",
                        native=at,
                    )
                    if len(self.indices) >= 60000:
                        raise Limit
                    self.indices.append((x["ref"], f))
                    self.tick()
                    continue
                if t == "failures":
                    self.add(
                        t,
                        x["ref"],
                        at,
                        dict(
                            incoming=inventory.channel(x["src"]),
                            outgoing=inventory.channel(x["dst"]),
                            status="failed",
                        ),
                        "legacy stream · association unknown",
                    )
                    continue
                body = project_sample(t, x, self.sources[t].setdefault("fields", {}))
                # Keep the original fact for an enriched OBS-04 observation.
                original = body.copy()
                original.pop("balance_msat", None)
                if "sample" in original:
                    prior = "own base rank lower upper inbound outbound weighted offers channel.base channel.ppm channel.capacity channel.ratio channel.spendable channel.receivable channel.uptime simple.base simple.ppm peer.effective_p25 peer.effective_p50 peer.effective_p75 network.p25 network.p50 network.p75".split()
                    original["sample"] = {
                        k: v for k, v in body["sample"].items() if k in prior and v is not None
                    }
                key = digest([at, original])
                self.serial[t, key] += 1
                self.add(t, (key, self.serial[t, key]), at, body)

    def marks(self):
        return {
            k: int(
                self.rpc.read(
                    "wait", dict(subsystem="forwards", indexname=k, nextvalue=0)
                )[k]
            )
            for k in ("created", "updated")
        }

    def cln(self):
        s = self.source(
            "forwards",
            "native decimal → ns",
            "CLN retained creation IDs · retrospective",
        )
        high = self.marks()
        self.high.update(high)
        if self.m.path.exists():
            with self.m.transaction(False) as db:
                if store.state(db, self.w.binding):
                    p = store.feed(db, "forwards")["progress"]
                    if any(high[k] < p.get(k + "_high", p.get(k, 0)) for k in high):
                        raise Drift
                if exists(db, "recovery_scope"):
                    prior = db.execute(
                        "select created,updated from recovery_scope where scope=?",
                        (self.scope,),
                    ).fetchone()
                    if prior and any(high[k] < prior[k] for k in high):
                        raise Drift

        def scan(k, start, top):
            while start <= top:
                self.tick()
                page = self.rpc.read(
                    "listforwards", dict(index=k, start=start, limit=400)
                )["forwards"]
                last = start - 1
                for x in page:
                    idx = number(x.get(k + "_index"))
                    if not idx or idx > top:
                        continue
                    if idx > last + 1:
                        s["status"] = "partial · sparse indexes"
                    last = max(last, idx)
                    f = fields.forward(x)
                    if not f["created"]:
                        raise Drift
                    if f["created"] > high["created"]:
                        continue
                    prev = self.db.execute(
                        "select body from staging where id=?", (f["created"],)
                    ).fetchone()
                    if prev:
                        old = json.loads(prev[0])
                        if any(
                            old[key] != f[key]
                            for key in ("receipt", "incoming", "in_id")
                        ):
                            raise Drift
                        if old["status"] in TERMINAL and old["status"] != f["status"]:
                            raise Drift
                    self.db.execute(
                        "insert or replace into staging values(?,?,?)",
                        (f["created"], pack(f), legacy(x, False)),
                    )
                if last < start:
                    s["status"] = "partial · unavailable index"
                    break
                start = last + 1

        scan("created", 1, high["created"])
        scan("updated", 1, high["updated"])
        latest = self.marks()
        if any(latest[k] < high[k] for k in high):
            raise Drift
        scan("updated", high["updated"] + 1, latest["updated"])
        self.after = {k: latest[k] - high[k] for k in high}
        for row in self.db.execute("select * from staging"):
            self.native("c:" + str(row["id"]), json.loads(row["body"]), row["ref"])

    def lnd(self):
        self.source(
            "forwards",
            "ns or seconds",
            "LND settlement history only · no past failure coverage",
        )
        for lo in range(self.start, self.end, 7 * DAY):
            hi = min(self.end, lo + 7 * DAY)
            offset = 0
            while True:
                self.tick()
                r = self.rpc.read(
                    "/v1/switch",
                    dict(
                        start_time=str(max(0, lo - 1)),
                        end_time=str(hi + 1),
                        index_offset=offset,
                        num_max_events=400,
                    ),
                )
                page = r.get("forwarding_events", [])
                for x in page:
                    f = fields.forward(x, True)
                    if not f["native"]:
                        self.miss("forwards", "unknown time")
                        continue
                    if not lo <= f["native"] // NS < hi:
                        continue
                    key = "h:" + digest(f)
                    self.serial[key] += 1
                    self.native(key + ":" + str(self.serial[key]), f, legacy(x, True))
                if len(page) < 400:
                    break
                nxt = int(r["last_offset_index"])
                if nxt <= offset:
                    raise Limit
                offset = nxt

    def native(self, key, f, ref):
        at = f["native"]
        resolved = f["resolution"]
        if at and resolved and resolved >= self.end * NS:
            if self.start * NS <= at < self.end * NS:
                self.cutoff_slots.add((at // NS, f["incoming"], f["outgoing"]))
            # A later outcome cannot supply evidence in a receipt-only window.
            f = dict(f, status="unknown", resolution=None, updated=None,
                     fee_msat=None, quote_msat=None, code=None, side=None)
        if at and at < self.start * NS and resolved and self.start * NS <= resolved < self.end * NS:
            if resolved < at or at < (int(time.time()) - 180 * DAY) * NS or any(
                resolved >= a and (b is None or at < b) for a, b in self.profile["pauses"]
            ):
                self.miss("forwards", "expired or uncertain span")
                return
        elif not self.allowed("forwards", at, f["resolution"]):
            return
        if f["status"] == "offered" and any(a > at for a, b in self.profile["pauses"]):
            self.miss("forwards", "pending across pause")
            return
        if (
            not f["resolution"]
            and f["status"] in TERMINAL
            and not self.rpc.lnd
            and any(a > at for a, b in self.profile["pauses"])
        ):
            self.miss("forwards", "terminal time unknown across pause")
            return
        if len(self.native_rows) >= 60000:
            raise Limit
        self.native_rows[key] = (f, ref)

    def reconcile(self):
        byref = defaultdict(list)
        bysec = defaultdict(list)
        old = defaultdict(list)

        def slot(f):
            return (f["native"] // NS, f["incoming"], f["outgoing"])

        def terms(f):
            return (f["out_msat"], f["fee_msat"])

        matched = {}
        disputed = set()
        ambiguous = set()
        for k, (f, ref) in self.native_rows.items():
            if f["status"] == "settled":
                byref[ref].append(k)
                bysec[slot(f)].append(k)
        for ref, f in self.indices:
            keys = byref[ref]
            if slot(f) in self.cutoff_slots and len(keys) != 1:
                self.miss("economic_events", "unverified at cutoff")
                continue
            if len(keys) == 1:
                k = keys[0]
                other = self.native_rows[k][0]
                if slot(other) == slot(f) and terms(other) == terms(f):
                    matched[k] = (ref, f, "exact reference")
                else:
                    disputed.add(k)
                    old[slot(f)].append((ref, f, "conflict"))
            else:
                old[slot(f)].append((ref, f, None))
        for bucket, rows in old.items():
            left = [k for k in bysec[bucket] if k not in matched]
            for ref, f, reason in rows:
                group = [k for k in left if terms(self.native_rows[k][0]) == terms(f)]
                count = sum(terms(y) == terms(f) for _, y, _ in rows)
                if None in (*bucket, *terms(f)):
                    reason = "uncomparable"
                elif not reason and len(group) == count == 1:
                    matched[group[0]] = (ref, f, "unique compatible")
                    continue
                elif not reason and group:
                    reason = "ambiguous multiset"
                    ambiguous.update(group)
                elif reason or left:
                    reason = "conflict"
                    disputed.update(left)
                else:
                    reason = "index only · unconfirmed"
                self.add(
                    "economic_events", ref, f["native"], f, reason, kind="exception"
                )
        for key, (f, ref) in self.native_rows.items():
            fact = digest([self.scope, key])
            reason = (
                "conflict"
                if key in disputed
                else "ambiguous multiset"
                if key in ambiguous
                else matched[key][2]
                if key in matched
                else "native only"
                if f["status"] == "settled"
                else "additional"
            )
            self.add("forwards", key, f["resolution"] or f["native"], f, reason, fact, "part")
            if key in matched:
                r, b, label = matched[key]
                self.add("economic_events", r, b["native"], b, label, fact, "link")
        self.live_rows()

    def live_rows(self):
        src = "live_parts"
        self.source(src, "ns", "Local timeline only · no stream/history summation")
        if not self.m.path.exists():
            return
        with reader(self.m.path) as db:
            if not exists(db, "live_parts"):
                return
            for x in db.execute(
                "select * from live_parts where epoch=?", (self.profile["epoch"],)
            ):
                f = json.loads(x["body"])
                at = f.get("native") or f.get("receipt")
                if not self.allowed(src, at, f.get("resolution")):
                    continue
                if x["seen"] >= self.end * NS:
                    self.miss(src, "live change after cutoff")
                    continue
                k = x["ref"]
                fact = digest([self.scope, k])
                orig = self.native_rows.get(k)
                reason = (
                    "stream association unknown" if k.startswith("s:") else "live only"
                )
                if orig:
                    n = orig[0]
                    if any(
                        f.get(a) != n.get(a) and None not in (f.get(a), n.get(a))
                        for a in (
                            "receipt",
                            "incoming",
                            "outgoing",
                            "out_msat",
                            "fee_msat",
                            "in_id",
                        )
                    ) or (f["status"] in TERMINAL and f["status"] != n["status"]):
                        self.db.execute(
                            "update plan set reason='conflict' where fact=?", (fact,)
                        )
                        reason = "conflict"
                    else:
                        reason = "existing live identity"
                self.add(
                    src,
                    k,
                    at,
                    {
                        a: f.get(a)
                        for a in (
                            "incoming",
                            "outgoing",
                            "status",
                            "known",
                            "fee_msat",
                            "out_msat",
                        )
                    }
                    | dict(first=x["first"]),
                    reason,
                    fact,
                    "live",
                )

    def supporting(self, name):
        self.source(
            name, "seconds", "Separate evidence · no expense or payment inference"
        )
        pings = defaultdict(dict)
        seen_pings = 0
        offset = 0
        while True:
            self.tick()
            if self.rpc.lnd:
                q = dict(index_offset=offset)
                if name == "payments":
                    q.update(max_payments=400, include_incomplete="true")
                else:
                    q["num_max_invoices"] = 400
                res = self.rpc.read("/v1/" + name + "?" + urlencode(q))
                page = res.get(name, [])
            else:
                res = self.rpc.read(
                    "listsendpays" if name == "payments" else "list" + name,
                    dict(index="created", start=offset, limit=400),
                )
                page = res[name]
            for x in page:
                self.anchor(
                    name,
                    number(
                        x.get("created_index")
                        or x.get("payment_index")
                        or x.get("add_index")
                    )
                    or 0,
                )
                if name == "htlcs":
                    at = stamp(x.get("created_at") or x.get("timestamp"))
                    if not at:
                        self.miss(name, "undated · excluded")
                        continue
                    if self.allowed(name, at):
                        self.add(
                            name,
                            x["created_index"],
                            at,
                            dict(
                                scid=inventory.channel(x.get("short_channel_id")),
                                amount_msat=number(x.get("amount_msat")),
                                direction=x.get("direction")
                                if x.get("direction") in ("in", "out")
                                else None,
                            ),
                        )
                    continue
                at = stamp(
                    x.get("created_at")
                    or x.get("creation_date")
                    or x.get("paid_at")
                    or x.get("settle_date")
                    or x.get("timestamp")
                )
                finish = stamp(
                    x.get("completed_at") or x.get("settle_date") or x.get("paid_at")
                )
                if not self.allowed(name, at, finish):
                    continue
                if finish and finish >= self.end * NS:
                    self.miss(name, "beyond cutoff")
                    continue
                body = {}
                if name == "networkevents":
                    peer = digest(x.get("peer_id"))
                    kind = x.get("type")
                    if kind == "ping":
                        index = number(x.get("created_index"))
                        if not index or not x.get("peer_id"):
                            self.miss(name, "unknown identity")
                            continue
                        pings[at // (3600 * NS), peer][index] = at
                        seen_pings += 1
                        if len(pings) > 50000 or seen_pings > 1000000:
                            raise Limit
                        continue
                    body.update(
                        peer=peer,
                        status=kind
                        if kind in ("connect", "disconnect", "connect_fail")
                        else "other",
                    )
                elif name in ("payments", "invoices"):
                    state = x.get("status", x.get("state"))
                    body.update(
                        status=state
                        if state
                        in (
                            "complete",
                            "failed",
                            "pending",
                            "paid",
                            "expired",
                            "unpaid",
                            "SETTLED",
                            "SUCCEEDED",
                            "FAILED",
                            "IN_FLIGHT",
                            "CANCELED",
                            "OPEN",
                        )
                        else "unknown",
                        end=finish,
                    )
                    for field in (
                        "amount_msat",
                        "amount_sent_msat",
                        "amount_received_msat",
                        "value_msat",
                        "amt_paid_msat",
                        "fee_msat",
                        "partid",
                        "groupid",
                    ):
                        body[field] = number(x.get(field))
                else:
                    for field in (
                        "credit_msat",
                        "debit_msat",
                        "fees_msat",
                        "output_msat",
                        "blockheight",
                    ):
                        body[field] = number(x.get(field))
                    body["account"] = digest(x.get("account_id"))
                    tag = x.get("primary_tag")
                    body["tag"] = (
                        tag
                        if tag
                        in (
                            "channel_open",
                            "channel_close",
                            "deposit",
                            "withdrawal",
                            "invoice",
                            "routed",
                            "onchain_fee",
                            "push",
                            "journal_entry",
                        )
                        else "other"
                    )
                key = (
                    x.get("created_index")
                    or x.get("payment_index")
                    or x.get("add_index")
                )
                if not key:
                    self.miss(name, "unknown identity")
                    continue
                self.add(name, key, at, body)
            if len(page) < 400:
                break
            nxt = (
                int(res.get("last_index_offset", 0))
                if self.rpc.lnd
                else int(page[-1]["created_index"]) + 1
            )
            if nxt <= offset:
                raise Limit
            offset = nxt
        for (hour, peer), members in pings.items():
            n = len(members)
            self.ping_times[peer, hour] = members
            self.add(
                name,
                (hour, peer),
                min(members.values()),
                dict(peer=peer, count=n, status="ping hour", members=sorted(members)),
                "hour summary",
            )
            if n > 1:
                self.miss(name, "summarized ping", n - 1)

    def lifecycle(self):
        name = "channel history"
        self.source(
            name,
            "ISO UTC or native seconds",
            "Only dated state transitions. Current channel state and heights do not provide event times.",
        )
        for method, key in (
            [("/v1/channels/closed", "channels")]
            if self.rpc.lnd
            else [
                ("listpeerchannels", "channels"),
                ("listclosedchannels", "closedchannels"),
            ]
        ):
            for x in self.rpc.read(method).get(key, []):
                changes = x.get("state_changes", [])
                if not changes:
                    self.miss(name, "no dated transition")
                    continue
                for change in changes:
                    t = change.get("timestamp")
                    if isinstance(t, str) and "T" in t:
                        d = datetime.fromisoformat(t.replace("Z", "+00:00"))
                        at = stamp(d.timestamp()) if d.tzinfo else None
                    else:
                        at = stamp(t)
                    if not self.allowed(name, at):
                        continue
                    body = dict(
                        channel=digest(x.get("channel_id")),
                        scid=inventory.channel(x.get("short_channel_id")),
                    )
                    for k in ("old_state", "new_state"):
                        v = change.get(k)
                        body[k] = (
                            v
                            if v
                            in (
                                "CHANNELD_NORMAL",
                                "CHANNELD_AWAITING_LOCKIN",
                                "CHANNELD_SHUTTING_DOWN",
                                "CLOSINGD_SIGEXCHANGE",
                                "CLOSINGD_COMPLETE",
                                "AWAITING_UNILATERAL",
                                "FUNDING_SPEND_SEEN",
                                "ONCHAIN",
                                "DUALOPEND_AWAITING_LOCKIN",
                                "CHANNELD_AWAITING_SPLICE",
                                "DUALOPEND_OPEN_INIT",
                                "OPENINGD",
                            )
                            else None
                        )
                    self.add(name, (at, body), at, body)

    def transactions(self):
        name = "transactions"
        self.source(name, "seconds", "Wallet movement in sat · no expense allocation")
        for x in self.rpc.read("/v1/transactions").get("transactions", []):
            at = stamp(x.get("time_stamp"))
            if self.allowed(name, at):
                body = dict(
                    net_sat=fields.signed(x.get("amount")),
                    fees_sat=number(x.get("total_fees")),
                )
                key = digest([at, body])
                self.serial[key] += 1
                self.add(name, (key, self.serial[key]), at, body)

    def read(self, t, fn):
        self.tick()
        try:
            fn()
        except (Drift, Stop, Limit, MemoryError):
            raise
        except Exception as e:
            # SQLITE_FULL can roll back ALL previously staged sources.
            if isinstance(e, sqlite3.Error) and getattr(e, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                raise Limit from e
            self.source(t)["status"] = (
                "unavailable"
                if isinstance(e, (FileNotFoundError, NotImplementedError))
                else "partial · read limit or error"
            )
            if not isinstance(e, (FileNotFoundError, NotImplementedError)):
                self.miss(t, "unreadable")

    def scan(self):
        self.rpc = self.w.rpc()
        self.indices = []
        self.native_rows = {}
        if "attempts" in self.groups:
            for t in ("simple_attempts", "jobs"):
                self.read(t, lambda: self.local(t))
        if "forwards" in self.groups:
            self.read("economic_events", lambda: self.local("economic_events"))
            self.read("forwards", self.lnd if self.rpc.lnd else self.cln)
            self.reconcile()
            if self.rpc.lnd:
                self.read("failures", lambda: self.local("failures"))
        if "support" in self.groups:
            self.read("channel history", self.lifecycle)
            if self.rpc.lnd:
                self.read("transactions", self.transactions)
            for t in inventory.TABLES:
                if t not in ("economic_events", "simple_attempts", "jobs", "failures"):
                    self.read(t, lambda: self.local(t))
            for t in ["payments", "invoices"] + (
                []
                if self.rpc.lnd
                else ["networkevents", "chainmoves", "channelmoves", "htlcs"]
            ):
                self.read(t, lambda: self.supporting(t))
        self.tick()
        if self.profile != meta(self.w) or time.time() < self.end:
            raise Drift
        return self.finish()

    def finish(self):
        self.tick()
        if self.db.execute("select count(*) from plan").fetchone()[0] != self.count:
            raise Drift
        with (reader(self.m.path) if self.m.path.exists() else nullcontext()) as db:
            if db is not None and exists(db, "recovery_scope"):
                check_schema(db, self.scope)
                return self.summarize(db)
            return self.summarize(None, store.reusable(db) if db is not None else 0)

    def prior_ids(self, x, f):
        # OBS-04 included the mutable reconciliation result in the primary key.
        key, fact, src, at = x["key"], x["fact"], x["src"], x["at"]
        if x["kind"] == "attempt":
            token, i = self.legacy_attempts[key]
            for reason in ("additional", "linked attempt", "identity unknown", "disputed attempt"):
                yield digest([key, x["body"], token, reason, at])
            disputed = digest([token, src, i])
            old_key = digest([self.scope, src, (disputed, i)])
            yield digest([old_key, x["body"], disputed, "disputed attempt", at])
        elif src == "forwards":
            for reason in ("additional", "native only", "exact reference", "unique compatible", "conflict"):
                yield digest([key, x["body"], fact, reason, f["native"]])
        elif src == "economic_events":
            for reason in ("index only · unconfirmed", "ambiguous multiset", "conflict", "uncomparable"):
                yield digest([key, x["body"], key, reason, at])
            for reason in ("exact reference", "unique compatible", "conflict"):
                yield digest([key, x["body"], fact, reason, at])
        else:
            yield digest([key, x["body"], fact, x["reason"], at])

    def summarize(self, db, reusable=0):
        def present(fact):
            return db is not None and db.execute(
                "select 1 from recovery_evidence where fact=? limit 1", (fact,)
            ).fetchone() is not None

        snap = inventory.snapshot_status(self.home)
        self.snapshot = {k: snap.get(k) for k in ("status", "end", "digest")}
        profile = {k: v for k, v in self.profile.items() if k != "rev"}
        h = hashlib.sha256(
            pack(
                [profile, self.groups, self.start, self.end, VERSION, self.snapshot]
            ).encode()
        )
        h.update(b"OBS-04.1")
        facts = set()
        # Older versions included the running counters in the identity. Bind
        # revisions to the first imported fact for that source, UTC day and peer.
        days = {}
        if db is not None and "support" in self.groups:
            for day in range(self.start // DAY, (self.end - 1) // DAY + 1):
                at = day * DAY * NS
                for src, body, fact, imported in db.execute(
                    "select src,body,fact,imported from recovery_evidence "
                    "where at=? and src in (?,?)", (at, *DAILY)
                ):
                    peer = json.loads(body).get("peer")
                    if peer:
                        key = (src, at, peer)
                        days[key] = min(days.get(key, (imported, fact)), (imported, fact))
                        if len(days) > 160000:
                            raise Limit
        fresh = extra = size = 0
        self.db.execute("alter table plan add column evidence text")
        self.db.execute("alter table plan add column disposition text")
        detail = defaultdict(lambda: [0, 0, 0, 0])
        for index, x in enumerate(self.db.execute("select * from plan order by src,key")):
            if index % 128 == 0:
                self.tick()
            staged = x["body"]
            if isinstance(staged, bytes):
                x = dict(x, body=original_body(staged))
            src = x["src"]
            f = json.loads(x["body"])
            reason = x["reason"]
            fact = x["fact"]
            # Review binds classification and all selected members, even on resume.
            h.update(digest([x["key"], x["body"], fact, reason, x["at"]]).encode())
            payload = x["body"]
            recorded = x["at"]
            known = False
            if src in DAILY and (src, recorded, f.get("peer")) in days:
                # A partial-day replay cannot date increments observed after
                # its cutoff. Keep the saved snapshot until the day is closed.
                fact = days[src, recorded, f["peer"]][1]
                known = recorded + DAY * NS > self.end * NS
            if src == "networkevents" and "members" in f:
                remaining = set(f["members"])
                if db is not None:
                    for row in db.execute("select body from recovery_evidence where fact=?", (fact,)):
                        old = json.loads(row[0])
                        if "members" in old:
                            remaining.difference_update(old["members"])
                        else:
                            self.sources[src]["legacyHourUncertain"] = True
                known = not remaining
                self.sources[src].setdefault("pings", Counter()).update(
                    selected=len(f["members"]), additional=len(remaining)
                )
                if remaining:
                    times = self.ping_times[f["peer"], recorded // (3600 * NS)]
                    recorded = min(times[i] for i in remaining)
                    payload = pack(dict(f, members=sorted(remaining), count=len(remaining)))
            eid = digest([src, x["key"], payload, recorded])
            if db is not None and not known:
                ids = [eid, *self.prior_ids(x, f)]
                known = db.execute(
                    "select 1 from recovery_evidence where id in (" + ",".join("?" for _ in ids) + ") limit 1",
                    ids,
                ).fetchone() is not None
            disposition = reason
            if known:
                disposition = "already linked"
            elif x["kind"] != "live":
                fresh += 1
                size += len(x["body"]) + 640
                if fact in facts or present(fact):
                    extra += 1
                elif x["kind"] != "exception":
                    facts.add(fact)
            self.miss(src, disposition)
            self.db.execute(
                "update plan set evidence=?,disposition=?,fact=?,body=?,at=? where src=? and key=?",
                (eid, disposition, fact, staged if payload == x["body"] else scratch_body(payload),
                 recorded, src, x["key"]),
            )
            s = self.sources[src]
            s.setdefault("states", Counter())[x["status"]] += 1
            s["first"] = (
                min(s.get("first", 2**63), x["at"])
                if x["at"]
                else s.get("first", 2**63)
            )
            s["last"] = max(s.get("last", 0), x["at"] or 0)
            if x["kind"] == "part" and x["status"] == "local_failed":
                for field in ("resolution", "out_msat", "code", "in_msat"):
                    if f.get(field) is None:
                        s.setdefault("missing", Counter())[field] += 1
            dims = [(x["day"], "event")]
            if src == "forwards" and f["native"] < self.start * NS:
                dims = []
            elif src == "forwards":
                dims = [(prefix(f["native"]), "event")]
            if f.get("resolution"):
                dims.append((prefix(f["resolution"]), "resolution"))
            for day, basis in dims:
                d = detail[src, day, x["pair"], x["status"], reason, basis]
                d[0] += 1
                if x["status"] == "settled":
                    volume = f.get("out_msat", f.get("amount_msat"))
                    fee = f.get("fee_msat")
                    if reason.startswith(("conflict", "disputed")):
                        volume = fee = None
                    d[1] += volume or 0
                    d[2] += fee or 0
                    d[3] += int(volume is None or fee is None)
                    if basis == "event" or (src == "forwards" and f["native"] < self.start * NS):
                        for k, v in (("volume", volume), ("fee", fee)):
                            s[k] = s.get(k, 0) + (v or 0)
                            if v is None:
                                s.setdefault("missing", Counter())[k] += 1
                if len(detail) > 120000:
                    raise Limit
        for s in self.sources.values():
            if (
                s["counts"].get("unreadable")
                or s["counts"].get("unknown identity")
                or s["counts"].get("unknown time")
            ):
                s["status"] = "partial · unreadable or uncertain"
            if sum(s["counts"].values()) != s["examined"]:
                raise Drift
            for k in ("first", "last"):
                if k in s:
                    s[k] = str(s[k]) if 0 < s[k] < 2**63 else None
            for k in ("volume", "fee"):
                if k in s:
                    s[k] = str(s[k])
        self.details = defaultdict(list)
        for key, vals in sorted(detail.items()):
            self.details[key[0]].append(
                [*key[1:], vals[0], str(vals[1]), str(vals[2]), vals[3]]
            )
        h.update(pack({k: v["status"] for k, v in self.sources.items()}).encode())
        self.token = "r2-" + h.hexdigest()
        for name, k in self.anchors.items():
            self.sources[name]["watermark"] = k
        for name in ("forwards", "economic_events"):
            if name in self.sources and self.sources[name]["status"] != "retained":
                self.sources[name]["note"] += (
                    " · Partial comparison cannot establish absence."
                )
        self.rows = self.db.execute(
            "select count(*) from plan where kind!='live'"
        ).fetchone()[0]
        size = int(2 * size) + 131072 if size else 0
        used = self.m.secure() - (store.reusable(db) if db is not None else reusable)
        free = shutil.disk_usage(self.home).free
        room = min(
            int(self.profile["budget"] * live.MIB * 0.85) - used - 4 * live.MIB,
            free - live.HEADROOM,
        )
        attempts = Counter()
        paid = unknown = 0
        for x in self.db.execute(
            "select fact,status,max(json_extract(body,'$.fee_msat')) fee,max(reason='disputed attempt') dispute from plan where kind='attempt' group by fact"
        ):
            state = "disputed" if x["dispute"] else x["status"]
            attempts[state] += 1
            if state == "settled":
                paid += x["fee"] or 0
                unknown += int(x["fee"] is None)
        native = self.sources.get("forwards", {})
        by_state = native.get("states", {})
        native_rows = sum(by_state.values())
        linked = self.db.execute(
            "select count(*) from plan where src='live_parts' and reason='existing live identity'"
        ).fetchone()[0]
        # Distinguish source evidence from newly discovered forwarding identities.
        supported = self.db.execute(
            "select count(distinct p.fact) from plan p join plan q on q.fact=p.fact where p.src='forwards' and q.reason in ('exact reference','unique compatible','existing live identity') and q.src!='forwards'"
        ).fetchone()[0]
        ambiguous = self.db.execute(
            "select count(*) from plan where src='forwards' and reason='ambiguous multiset'"
        ).fetchone()[0]
        newparts = sum(
            1
            for r in self.db.execute(
                "select fact from plan where src='forwards' and reason in ('additional','native only') and fact not in (select fact from plan where src='live_parts')"
            )
            if not present(r[0])
        )
        self.result = dict(
            supported=supported,
            ambiguous=ambiguous,
            newparts=newparts,
            native=native_rows,
            liveMatches=linked,
            sources=self.sources,
            token=self.token,
            groups=self.groups,
            start=self.start,
            end=self.end,
            high=self.high,
            after=self.after,
            snapshot=self.snapshot,
            links=fresh,
            facts=len(facts),
            detail=extra,
            attempts=attempts,
            paid=str(paid),
            unknown=unknown,
            projected=size,
            used=used,
            free=free,
            budget=self.profile["budget"],
            room=room,
            seconds=round(time.monotonic() - self.t0, 2),
            eligible=bool(fresh and room > size),
            rows=self.rows,
            revision=self.profile["rev"],
        )
        return self.result


def check_schema(db, scope):
    if db.execute("select version,scope from recovery_scope").fetchall()[0][:] != (
        VERSION,
        scope,
    ):
        raise Drift


def schema(db, scope):
    if not exists(db, "recovery_scope"):
        db.execute(
            "create table recovery_scope(version integer,scope text primary key,created integer,updated integer)"
        )
        db.execute("insert into recovery_scope values(?,?,0,0)", (VERSION, scope))
        db.execute(
            "create table recovery_evidence(id text primary key,fact text,src text,key text,at integer,reason text,body text,imported integer) without rowid"
        )
        db.execute("create index recovery_fact on recovery_evidence(fact)")
        db.execute("create index recovery_age on recovery_evidence(at)")
        db.execute(
            "create table recovery_run(id integer primary key,token text,params text,cursor integer,total integer,status text)"
        )
    check_schema(db, scope)


def prune(db, now):
    if (
        exists(db, "recovery_scope")
        and db.execute("select version from recovery_scope").fetchone()[0] == VERSION
    ):
        db.execute(
            "delete from recovery_evidence where id in (select id from recovery_evidence where at<? limit 256)",
            (now - 180 * DAY * NS,),
        )


def checkpoint(w):
    if not w.m.path.exists():
        return
    with w.m.transaction(False) as db:
        if exists(db, "recovery_run"):
            r = db.execute("select * from recovery_run").fetchone()
            if r:
                return dict(r)


def persist(p, params, stop, progress, resume=False):
    w = p.w
    m = p.m
    if not resume and not p.result["eligible"]:
        raise Drift
    if p.high:
        current = p.marks()
        if any(current[k] < p.high[k] for k in p.high):
            raise Drift
    if p.result["room"] < p.result["projected"]:
        raise Limit
    old = checkpoint(w)
    cursor = 0
    if resume:
        if not old or old["token"] != p.token or old["status"] == "complete":
            raise Drift
        cursor = old["cursor"]
    it = p.db.execute(
        "select * from plan where kind!='live' order by src,key limit -1 offset ?",
        (cursor,),
    )
    while cursor < p.rows:
        batch = it.fetchmany(BATCH)
        if not batch:
            raise Drift
        if stop.is_set() or w.closed:
            raise Stop
        if meta(w) != p.profile:
            raise Drift
        if not m.path.exists():
            w.room(p.profile["budget"] * 0.85)
        with m.transaction(create=not m.path.exists()) as db:
            w.room(p.profile["budget"] * 0.85, db)
            state = store.state(db, w.binding)
            if (state["rev"] if state else 0) != p.profile["rev"]:
                raise Drift
            schema(db, p.scope)
            now = time.time_ns()
            if cursor == 0:
                db.execute("delete from recovery_run")
            for x in batch:
                if x["disposition"] == "already linked":
                    continue
                raw = original_body(x["body"])
                f = json.loads(raw)
                at = x["at"] or f.get("run_at")
                if not at or at < (now // NS - 180 * DAY) * NS:
                    raise Drift
                db.execute(
                    "insert or ignore into recovery_evidence values(?,?,?,?,?,?,?,?)",
                    (
                        x["evidence"],
                        x["fact"],
                        x["src"],
                        x["key"],
                        at,
                        x["reason"],
                        raw,
                        now,
                    ),
                )
            cursor += len(batch)
            db.execute(
                "insert or replace into recovery_run values(1,?,?,?,?,?)",
                (
                    p.token,
                    pack(params),
                    cursor,
                    p.rows,
                    "complete" if cursor == p.rows else "interrupted",
                ),
            )
            db.execute(
                "update recovery_scope set created=max(created,?),updated=max(updated,?)",
                (p.high.get("created", 0), p.high.get("updated", 0)),
            )
            prune(db, now)
        progress(cursor, p.rows)
        time.sleep(0.015)


class Service:
    def __init__(self, w):
        self.w = w
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.state = "idle"
        self.plan = None
        self.params = None
        self.done = 0
        self.total = 0
        self.busy = False

    def run(self, op, params, token):
        p = None
        try:

            def check():
                if self.stop.is_set() or self.w.closed:
                    raise Stop

            def progress(n, total):
                self.done = n
                self.total = total

            p = Plan(self.w, **params, check=check)
            p.scan()
            check()
            if op != "preview":
                if p.token != token:
                    raise Drift
                self.state = "importing"
                persist(p, params, self.stop, progress, op == "resume")
                self.state = "complete · preview again to compare"
            else:
                self.plan = p
                p = None
                self.state = "review"
        except Stop:
            self.state = "stopped · resume a committed checkpoint or preview again"
        except Drift:
            self.state = "inputs changed or identity uncertain · preview again"
        except (Limit, live.health.Storage):
            self.state = "limit reached · check storage or narrow the window"
        except Exception:
            self.state = "read or storage unavailable · check node and retry"
        finally:
            if p:
                p.close()
            with self.lock:
                self.busy = False

    def request(self, r):
        op = r.get("operation")
        keys = {
            "preview": {"start", "end", "groups"},
            "import": {"token"},
            "resume": {"token"},
            "stop": set(),
            "status": set(),
            "detail": {"token", "source", "offset"},
        }
        if (
            not self.w.cfg.get("node")
            or r.get("node") != self.w.cfg["node"]
            or not isinstance(op, str)
            or op not in keys
            or set(r) - {"action", "node", "operation"} != keys[op]
        ):
            raise ValueError("Invalid recovery request.")
        with self.lock:
            if op == "stop":
                self.stop.set()
            if op == "detail":
                if (
                    self.busy
                    or not self.plan
                    or self.plan.token != r["token"]
                    or type(r["offset"]) != int
                    or r["offset"] < 0
                    or type(r["source"]) != str
                    or r["source"] not in self.plan.sources
                ):
                    raise ValueError("Refresh recovery.")
                a = self.plan.details[r["source"]]
                i = r["offset"]
                return dict(rows=a[i : i + 50], total=len(a))
            if op in ("preview", "import", "resume"):
                if self.busy:
                    raise ValueError("Recovery already running.")
                if op == "preview":
                    params = {k: r[k] for k in keys[op]}
                    if (
                        type(r["groups"]) != list
                        or not 1 <= len(r["groups"]) <= 3
                        or any(k not in GROUPS for k in r["groups"])
                        or len(set(r["groups"])) != len(r["groups"])
                    ):
                        raise ValueError("Select sources.")
                elif op == "resume":
                    old = checkpoint(self.w)
                    if (
                        not old
                        or old["status"] == "complete"
                        or r["token"] != old["token"]
                    ):
                        raise ValueError("No matching checkpoint.")
                    params = json.loads(old["params"])
                else:
                    if (
                        self.state != "review"
                        or not self.plan
                        or not self.plan.result["eligible"]
                        or self.plan.token != r["token"]
                        or self.plan.profile != meta(self.w)
                    ):
                        raise ValueError("Preview again.")
                    params = self.params
                a, b = params["start"], params["end"]
                if (
                    type(a) != int
                    or type(b) != int
                    or not 0 < a < b <= int(time.time())
                    or b - a > 180 * DAY
                ):
                    raise ValueError("Choose up to 180 days ending no later than now.")
                if self.plan:
                    self.plan.close()
                    self.plan = None
                self.params = params
                self.done = self.total = 0
                self.stop.clear()
                self.busy = True
                self.state = "previewing" if op == "preview" else "revalidating"
                threading.Thread(
                    target=self.run,
                    args=(op, params, r.get("token")),
                    daemon=True,
                    name="history-recovery",
                ).start()
            out = dict(
                serverTime=int(time.time()),
                status=self.state,
                busy=self.busy,
                done=self.done,
                total=self.total,
            )
            if not self.busy:
                if self.plan:
                    out["review"] = self.plan.result
                old = checkpoint(self.w)
                if old and old["status"] != "complete":
                    if old["token"].startswith("r2-"):
                        out["resume"] = old["token"]
                    else:
                        params = json.loads(old["params"])
                        out["repreview"] = {
                            "start": int(params["start"]), "end": int(params["end"]),
                            "groups": [g for g in GROUPS if g in params["groups"]],
                        }
            return store.transport(out)
