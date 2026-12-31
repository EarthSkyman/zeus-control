"""Read-only live feeds. Native calls run outside the single observation writer."""

import obs_codec as codec
import os, time, threading, random, queue, weakref, shutil, re
import bridge, inventory, observations as health, live_store as store, live_fields as fields
from live_store import NS
from contextlib import contextmanager

MIB = 1024**2
HEADROOM = 512 * MIB
POLL = 5
SAMPLE = 60
_registry = weakref.WeakValueDictionary()


def notify(home, method, key=None, terms=None):
    """Best effort, nonblocking. Never interfere with financial commands."""
    try:
        worker = _registry.get(str(home))
        if worker is None or not worker.running:
            return
        if method == "verified" and re.fullmatch("[a-f0-9]{64}", str(key)):
            worker.enqueue(
                "verified",
                dict(
                    channel=key,
                    base=fields.number(terms["fee_base_msat"]),
                    ppm=fields.number(terms["fee_proportional_millionths"]),
                ),
            )
        worker.trigger("verification" if method == "verified" else "operator activity")
    except Exception:
        pass


class Reset(Exception):
    pass


class Cancel(Exception):
    pass


def cln(rpc, progress, s, now, pending):
    """Page by index, never time. High water is not an acknowledgement."""
    p = progress.copy()
    p.pop("uncertain", None)
    rows = []
    missing = []
    more = False
    recent = now - p.get("review", 0) >= 300 * NS
    if p.get("scan_boundary") != s["boundary"]:
        if p.get("scan_boundary") is None and ("created" in p or s["session"] > 1):
            p["legacy"] = "OBS-03 initial boundary unverified"
            for name in ("created", "updated"):
                p[name + "_high"] = p.pop(name, 0)
        p.update(scan_boundary=s["boundary"], offered_start=1)
    if now < s["boundary"] or now < p.get("clock", 0):
        p["uncertain"] = "clock moved backwards"
    p["clock"] = now

    def add(x, idx):
        f = fields.forward(x)
        if not f["created"]:
            raise ValueError()
        if not f["receipt"] or (f.get("resolution") and f["resolution"] < f["receipt"]):
            p["uncertain"] = "missing or reversed event time"
        earlier = not f["receipt"] or f["receipt"] < s["boundary"]
        initial = earlier and (
            f["status"] == "offered" or (f["resolution"] or 0) >= s["boundary"]
        )
        rows.append(("c:" + str(f["created"]), f, idx, initial))
        return f

    for idx in ("created", "updated"):
        top = int(
            rpc.read("wait", dict(subsystem="forwards", indexname=idx, nextvalue=0))[
                idx
            ]
        )
        cursor = p.get(idx, 0)
        if top < max(cursor, p.get(idx + "_high", 0)):
            raise Reset()
        p[idx + "_high"] = top
        # A small overlap catches repeated notifications. It never advances
        # the cursor without visiting the intervening pages.
        start = max(1, cursor + 1 if top > cursor else cursor - (64 if recent else 3))
        page = rpc.read("listforwards", dict(index=idx, start=start, limit=250))[
            "forwards"
        ]
        last = cursor
        for x in page:
            at = fields.number(x.get(idx + "_index"))
            if not at or at < start or at > top:
                continue
            if at > last + 1:
                p.setdefault(idx + "_hole", last + 1)
                # A sparse index alone does not establish a missing row.
            if at < last and at > cursor:
                p["uncertain"] = "unordered " + idx + " index"
            last = max(last, at)
            add(x, idx)
        if last < top:
            if len(page) == 250 and last > cursor:
                more = True
                # Check recent arrivals even while scanning an old backlog.
                for x in rpc.read(
                    "listforwards",
                    dict(index=idx, start=max(last + 1, top - 31), limit=32),
                )["forwards"]:
                    if last < (fields.number(x.get(idx + "_index")) or 0) <= top:
                        add(x, idx)
            elif len(page) == 250:
                raise ValueError("non-advancing page")
            else:
                p["uncertain"] = "unavailable " + idx + " boundary"
                # Keep the hole explicit. Resume current reads beyond it.
                p.setdefault(idx + "_hole", last + 1)
                last = top
        p[idx] = last
    if p.get("offered_start"):
        offers = rpc.read(
            "listforwards",
            dict(
                status="offered", index="created", start=p["offered_start"], limit=250
            ),
        )["forwards"]
        for x in offers:
            if x.get("status") == "offered":
                add(x, "activation")
        nxt = int(offers[-1]["created_index"]) + 1 if len(offers) == 250 else 0
        if nxt and nxt <= p["offered_start"]:
            raise ValueError()
        p["offered_start"] = nxt
        more |= bool(nxt)
    if recent:
        p["review"] = now
        for ident in pending:
            batch = rpc.read(
                "listforwards", dict(index="created", start=ident, limit=1)
            )["forwards"]
            if not batch or int(batch[0]["created_index"]) != ident:
                missing.append(ident)
            else:
                rows.append(
                    ("c:" + str(ident), fields.forward(batch[0]), "recheck", False)
                )
            p["review_id"] = ident
        if len(pending) < 8:
            p["review_id"] = 0
    return p, rows, more, missing


def history(rpc, progress, s, now):
    p = progress.copy()
    high = now // NS
    if high < p.get("through", 0):
        raise Reset()
    lo = max(
        s["boundary"] // NS,
        p.get("through", high if p.get("resumed") else s["boundary"] // NS) - 300,
    )
    end = p.get("end", min(high, lo + 900))
    offset = p.get("offset", 0)
    result = rpc.read(
        "/v1/switch",
        dict(
            start_time=str(lo),
            end_time=str(end + 1),
            index_offset=offset,
            num_max_events=250,
        ),
    )
    page = result.get("forwarding_events", [])
    rows = []
    # History has no stable HTLC key. Use a multiset per fixed scan, never
    # silently merge an identical part or assume an event association.
    for x in page:
        f = fields.forward(x, True)
        if f["native"] is None:
            raise ValueError()
        rows.append(("h:" + fields.digest(f), f, "settlement history", False))
    if len(page) == 250:
        nxt = int(result["last_offset_index"])
        if nxt <= offset:
            raise Reset()
        p.update(end=end, offset=nxt)
    else:
        p = dict(through=end)
    return p, rows, len(page) == 250 or end < high, []


class Live:
    def __init__(self, m, factory=inventory.Native):
        self.m = m
        import history_recovery
        self.recovery=history_recovery.Service(self)
        self.cfg = m.cfg
        self.fork = self.cfg.get("backend") == "lnd"
        self.binding = fields.digest(
            [
                m.profile,
                bridge.CHECKPOINT,
                self.cfg.get("certificate"),
                self.cfg.get("uid"),
                str(m.home),
            ]
        )
        self.factory = factory
        self.reset = False
        self.running = False
        self.closed = False
        self.threads = []
        self.events = queue.Queue(1024)
        self.overflow = False
        self.roll_wake = threading.Event()
        self.poll_wake = threading.Event()
        self.wake = threading.Event()
        self.signal = threading.Event()
        self.attempt_samples = []
        self.reason = None
        self.problem = {}
        self.stream = False
        from decision_store import Collector
        self.decisions=Collector(self)
        from market import Market
        self.market=Market(self)
        _registry[str(m.home)] = self
        try:
            if m.path.exists():
                with m.transaction(False) as db:
                    s = store.state(db, self.binding)
                if s and s["mode"] == "running":
                    self.change("restart", s["rev"], s["budget"])
        except Exception as exc:
            self.problem["store"] = health.diagnosis(exc)

        self.decisions.attach()
        self.market.attach()

    def room(self, budget, db=None):
        if shutil.disk_usage(self.m.home).free < HEADROOM:
            raise health.Storage("Low space · reserve 512 MiB")
        size = self.m.secure()
        # Freed pages stay in SQLite's file and can be reused without growing it.
        if db is not None:
            size -= store.reusable(db)
        if size + 4 * MIB >= budget * MIB:
            raise health.Storage("Storage budget reached · increase budget or pause")

    def change(self, op, rev, budget):
        m = self.m
        now = time.time_ns()
        if type(rev) != int or type(budget) != int or not 16 <= budget <= 1048576:
            raise ValueError("Check budget or revision.")
        if op == "start":
            self.room(budget)
        with m.transaction(create=op == "start" and not os.path.lexists(m.path)) as db:
            s = store.state(db, self.binding)
            if (s["rev"] if s else 0) != rev:
                raise ValueError("Refresh live observations.")
            if s and op in ("restart", "resume"):
                prev = store.feed(db, "forwards")["progress"]
                self.reset = bool(prev.get("reset"))
            if op == "start" and not s:
                store.migrate(db, self.binding, budget, now)
                if not self.fork:
                    db.execute(
                        "update live_feeds set progress=? where name='forwards'",
                        (store.pack(dict(scan_boundary=now, offered_start=1)),),
                    )
            elif s and op == "budget":
                db.execute("update live_state set budget=?,rev=rev+1", (budget,))
                self.roll_wake.set()
                return
            elif s and op == "pause" and s["mode"] == "running":
                store.interrupt(db, now)
                for name in store.PERIOD:
                    if name == "stream" and not self.fork:
                        continue
                    store.gap(db, name, now, "paused")
                db.execute("update live_state set mode='paused',rev=rev+1")
            elif s and (
                op == "resume"
                and s["mode"] == "paused"
                or op == "restart"
                and s["mode"] == "running"
            ):
                if op == "resume":
                    self.room(budget, db)
                for name in store.PERIOD:
                    if name == "stream" and not self.fork:
                        continue
                    f = store.feed(db, name)
                    if op == "restart":
                        store.gap(
                            db,
                            name,
                            now,
                            "dashboard interruption",
                            f["ok"] or s["boundary"],
                        )
                    db.execute(
                        "update live_gaps set stop=? where feed=? and stop is null and reason='paused'",
                        (now, name),
                    )
                store.interrupt(db, now if op == "resume" else s["boundary"])
                if op == "resume":
                    db.execute("update live_state set boundary=?", (now,))
                    db.execute("delete from live_occurrence")
                    db.execute("update live_feeds set ok=null,issue=null")
                    marker = {
                        k: v for k, v in prev.items() if not self.fork or k == "reset"
                    }
                    if marker:
                        marker.pop("review", None)
                    db.execute(
                        "update live_feeds set progress=?,ok=null where name='forwards'",
                        (store.pack(marker),),
                    )
                db.execute(
                    "update live_state set mode='running',session=session+1,rev=rev+1,budget=?",
                    (budget,),
                )
            else:
                raise ValueError("Refresh live observations.")
            if op != "pause":
                db.execute(
                    "create index if not exists live_verified_time on live_verified(at)"
                )
                db.execute(
                    "create table if not exists live_occurrence(ref text primary key,n integer)"
                )
                self.session = store.state(db, self.binding)["session"]
        self.attempt_samples = []
        self.running = op != "pause"
        self.problem.clear()
        if self.running:
            self.reason = None
            self.threads = [t for t in self.threads if t.is_alive()]
            for name in ("forwards", "liquidity", "stream", "retention"):
                if not any(t.name == "obs-" + name for t in self.threads):
                    t = threading.Thread(
                        name="obs-" + name, target=self.loop, args=(name,), daemon=True
                    )
                    self.threads.append(t)
                    t.start()
        self.roll_wake.set()
        self.poll_wake.set()
        self.wake.set()
        self.signal.set()

    def close(self):
        self.decisions.stop.set()
        self.market.changed.set()
        with self.m.lock:
            self.roll_wake.set()
            self.poll_wake.set()
            self.closed = True
            self.running = False
            self.wake.set()
            self.signal.set()
            if _registry.get(str(self.m.home)) is self:
                _registry.pop(str(self.m.home), None)

    def request(self, r):
        op = r.get("operation")
        allowed = {"node", "action", "operation"} | (
            {"detail"} if op == "status" else {"revision", "budget"}
        )
        if (
            not self.cfg.get("node")
            or r.get("node") != self.cfg["node"]
            or set(r) - allowed
            or op not in ("status", "start", "pause", "resume", "budget")
            or type(r.get("detail", 0)) != int
        ):
            raise ValueError("Invalid live observation request.")
        with self.m.lock:
            if self.closed:
                raise ValueError("Dashboard closing.")
            try:
                if op != "status":
                    self.change(op, r.get("revision"), r.get("budget"))
                out = dict(mode="disabled", rev=0, budget=1024)
                if self.m.path.exists():
                    with self.m.transaction(False) as db:
                        s = store.state(db, self.binding)
                        if s:
                            out = store.overview(db, s, self.fork, r.get("detail"))
                for f in out.get("feeds", []):
                    k = "liquidity" if f["name"] == "policy" else f["name"]
                    if k in self.problem:
                        f["status"] = self.problem[k]
                return dict(
                    out,
                    bytes=self.m.secure(),
                    free=shutil.disk_usage(self.m.home).free,
                    problems=list(self.problem.values()),
                )
            except ValueError:
                raise
            except Exception as exc:
                return dict(mode="unavailable", problems=[health.diagnosis(exc)])

    def trigger(self, reason):
        if self.running:
            if not self.reason:
                self.reason = (reason, time.monotonic())
            self.wake.set()

    def enqueue(self, kind, body):
        if not self.running:
            return
        try:
            self.events.put_nowait((self.session, kind, time.time_ns(), body))
            self.signal.set()
        except queue.Full:
            self.overflow = True

    def observe(self, e):
        if not self.running:
            return
        try:
            f = fields.event(e)
            if f:
                self.enqueue("part", f)
            elif e.get("event_type") in ("SEND", "RECEIVE"):
                self.trigger("payment or invoice")
        except Exception:
            self.overflow = True

    def connected(self, value):
        self.stream = value
        if self.running:
            self.enqueue("connection", value)

    @contextmanager
    def writer(self, session, check=True):
        with self.m.transaction() as db:
            s = store.state(db, self.binding)
            if not self.running or s["session"] != session or s["mode"] != "running":
                raise Cancel()
            if check:
                self.room(s["budget"], db)
                for key in list(self.problem):
                    if key in store.PERIOD and (
                        "space" in self.problem[key] or "budget" in self.problem[key]
                    ):
                        store.gap(
                            db,
                            key,
                            time.time_ns(),
                            "storage pressure",
                            store.feed(db, key)["ok"] or s["boundary"],
                        )
            yield db, s

    def rpc(self):
        try:
            rpc = self.factory(self.cfg)
            rpc.precise = True
            if rpc.lnd != self.fork:
                raise health.Binding()
            if not rpc.lnd and self.factory is inventory.Native:
                bridge.checkpoint(rpc.path, rpc.scope, rpc.path.stat().st_ino)
            return rpc
        except ValueError as exc:
            if str(exc).startswith(("Wrong", "Requires XBT", "LND node identity")):
                raise health.Binding() from None
            raise

    def sample_attempts(self, rpc, session):
        # One local read per normal forward poll, never per HTLC or per page
        # of a backlog. Only the matching channels ever reach disk.
        start = time.time_ns()
        samples = self.attempt_samples
        if samples and 0 <= start - samples[-1][0] < NS:
            return samples
        try:
            channels = fields.attempt_channels(rpc)
        except Exception:
            # A missing sample must not discard native outcomes or bridge a gap.
            channels = {}
        end = time.time_ns()
        with self.m.lock:
            if not self.running or self.closed or session != self.session:
                raise Cancel()
            if start > end or (samples and start < samples[-1][1]) or not channels:
                self.attempt_samples = []
            else:
                self.attempt_samples = samples[-3:] + [(start, end, channels)]
            return self.attempt_samples

    def poll(self, session):
        rpc = self.rpc()
        with self.m.transaction(False) as db:
            s = store.state(db, self.binding)
            p = store.feed(db, "forwards")["progress"]
            pending = [
                int(r[0][2:])
                for r in db.execute(
                    "select ref from live_parts where status in ('offered','unknown') and ref like 'c:%' and cast(substr(ref,3) as integer)>? order by cast(substr(ref,3) as integer) limit 8",
                    (p.get("review_id", 0),),
                )
            ]
        start = time.time_ns()
        progress, rows, more, missing = (
            history(rpc, p, s, start) if self.fork else cln(rpc, p, s, start, pending)
        )
        samples = [] if self.fork else self.sample_attempts(rpc, session)
        baseline = []
        if self.fork and not p:
            try:
                baseline = list(fields.pending_parts(rpc))
            except Exception:
                missing.append(None)
        activity = None
        if not self.fork:
            for name in ("sendpays", "invoices", "networkevents"):
                try:
                    idx = "created" if name == "networkevents" else "updated"
                    high = int(
                        rpc.read(
                            "wait", dict(subsystem=name, indexname=idx, nextvalue=0)
                        )[idx]
                    )
                    if p.get(name) is not None and high != p[name]:
                        if name != "networkevents" or any(
                            e.get("type") != "ping"
                            for e in rpc.read(
                                "listnetworkevents",
                                dict(index="created", start=p[name] + 1, limit=64),
                            )["networkevents"]
                        ):
                            activity = name
                    progress[name] = high
                except Exception:
                    progress[name] = None
        now = time.time_ns()
        changed = False
        with self.writer(session) as (db, s):
            for body in baseline:
                store.accept(
                    db,
                    s,
                    fields.stream_key(session, body),
                    body,
                    now,
                    "pending at baseline",
                    True,
                )
            for ref, f, origin, initial in rows:
                if self.fork:
                    db.execute(
                        "insert into live_occurrence values(?,1) on conflict(ref) do update set n=n+1",
                        (ref,),
                    )
                    ref += ":" + str(
                        db.execute(
                            "select n from live_occurrence where ref=?", (ref,)
                        ).fetchone()[0]
                    )
                if (
                    not self.fork
                    and progress.get("legacy")
                    and f["created"]
                    <= progress.get("created_legacy", progress["created_high"])
                ):
                    origin = "late discovery · " + origin
                changed |= store.accept(db, s, ref, f, now, origin, initial, samples)
            if self.fork and not progress.get("offset"):
                db.execute("delete from live_occurrence")
            if not self.fork and progress.get("legacy"):
                # The old scanner had no lower bound. Keep legacy evidence
                # intact and label any enabled-time additions separately.
                for key in ("created", "updated"):
                    progress.setdefault(key + "_legacy", progress[key + "_high"])
            if missing or (
                progress.get("uncertain")
                and not self.fork
                and self.decisions.active()
            ):
                if missing:
                    progress["uncertain"] = "unresolved row unavailable"
                for ident in missing:
                    if ident is not None:
                        store.interrupt(db, now, "c:" + str(ident))
                store.gap(
                    db,
                    "forwards",
                    now,
                    "unresolved native row unavailable" if missing else progress["uncertain"],
                    store.feed(db, "forwards")["ok"] or s["boundary"],
                )
            store.success(
                db, "forwards", now, progress, changed, "catching up" if more else None
            )
        if changed or activity:
            self.trigger("forward observed" if changed else activity)
        return more

    def snapshot(self, session):
        reason, self.reason = self.reason, None
        started = time.time_ns()
        rows, ok = fields.channels(self.rpc(), self.cfg["node"])
        now = time.time_ns()
        with self.writer(session) as (db, s):
            store.record(
                db,
                rows,
                started,
                now,
                reason[0] if reason else "periodic",
                round(time.monotonic() - reason[1], 3) if reason else None,
                ok,
            )
            store.prune(db, now)
            import history_recovery
            history_recovery.prune(db,now)

    def flush(self, session):
        if self.events.empty() and not self.overflow and not self.fork:
            return
        items = []
        with self.writer(session) as (db, s):
            while len(items) < 128:
                try:
                    items.append(self.events.get_nowait())
                except queue.Empty:
                    break
            now = time.time_ns()
            changed = False
            if self.overflow:
                store.gap(db, "stream", now, "queue overflow or malformed event")
            for seq, kind, at, body in items:
                if seq != session:
                    continue
                if kind == "verified":
                    db.execute(
                        "insert into live_verified(at,body) values(?,?)",
                        (
                            at,
                            store.pack(dict(body, available=now, direction="outgoing")),
                        ),
                    )
                if kind == "connection" and not body:
                    store.gap(db, "stream", at, "stream interruption")
                if kind != "part":
                    continue
                ref = fields.stream_key(session, body)
                changed |= store.accept(db, s, ref, body, at, "HTLC stream", False)
            if not self.fork and self.overflow:
                store.gap(db, "policy", now, "verification queue interrupted")
            if self.fork:
                if self.stream:
                    store.success(db, "stream", now, {}, changed)
                else:
                    store.gap(db, "stream", now, "stream disconnected")
        self.overflow = False
        if changed:
            self.trigger("HTLC stream")

    def retention(self):
        # Release the observation lock between batches, even during the first
        # sweep of a large installation. Never hold a transaction across a sleep.
        while True:
            with self.m.lock:
                if not self.running or self.closed:
                    self.threads.remove(threading.current_thread())
                    return
                self.roll_wake.clear()
                session = self.session
            try:
                with self.writer(session, check=False) as (db, s):
                    codec.install(db)
                for table in codec.TABLES:
                    cursor = None
                    while True:
                        if self.roll_wake.wait(0.01):
                            raise Cancel()
                        with self.writer(session, check=False) as (db, s):
                            if shutil.disk_usage(self.m.home).free < HEADROOM:
                                raise health.Storage("Low disk space")
                            cursor = codec.compact(db, table, cursor, time.time_ns())
                        if cursor is None:
                            break
                for table in store.ROLLING:
                    self.roll_table(table, session)
                self.problem.pop("retention", None)
                delay = 600
            except Cancel:
                continue
            except Exception:
                self.problem["retention"] = "Storage cleanup delayed"
                delay = 60
            self.roll_wake.wait(delay)

    def roll_table(self, table, session):
        with self.m.transaction(False) as db:
            if not db.execute("select 1 from sqlite_master where type='table' and name=?", (table,)).fetchone():
                return
            s = store.state(db, self.binding)
            revision = s["rev"]
            budget = s["budget"] * MIB
            used = self.m.secure() - store.reusable(db)
        # Reclaim more diagnostics as the live reserve approaches.
        divisor = 100 if used < budget * 0.80 else 200 if used < budget * 0.85 else 800
        remaining = {k: budget * pct // divisor for k, pct in store.ROLLING[table][1].items()}
        cursor, cut = 2**63 - 1, {}
        while cursor:
            if self.roll_wake.wait(0.005):
                raise Cancel()
            with self.m.transaction(False) as db:
                if self.closed or not self.running or session != self.session:
                    raise Cancel()
                cursor, victims = store.rolling_plan(db, table, remaining, cursor)
                cut.update(victims)
        cursor = 0
        while cut:
            if self.roll_wake.wait(0.01):
                raise Cancel()
            with self.writer(session, check=False) as (db, s):
                if s["rev"] != revision:
                    raise Cancel()
                if shutil.disk_usage(self.m.home).free < HEADROOM:
                    raise health.Storage("Low disk space")
                cursor, _ = store.roll_oldest(db, table, cut, cursor)
            if not cursor:
                return

    def loop(self, name):
        if name == "retention":
            return self.retention()
        interval = {"stream": 5, "liquidity": SAMPLE, "forwards": POLL}[name]
        action = {
            "stream": self.flush,
            "liquidity": self.snapshot,
            "forwards": self.poll,
        }[name]
        wake = {"stream": self.signal, "liquidity": self.wake}.get(name, self.poll_wake)
        delay = 0
        failures = 0
        last = None
        while True:
            wake.wait(delay)
            with self.m.lock:
                if not self.running or self.closed:
                    self.threads.remove(threading.current_thread())
                    return
                session = self.session
                wake.clear()
            start = time.monotonic()
            if name == "liquidity" and last and start - last < 0.25:
                time.sleep(0.25 - (start - last))
            try:
                if name == "forwards" and self.reset:
                    raise Reset()
                more = action(session)
                self.problem.pop(name, None)
                failures = 0
                last = time.monotonic()
                delay = 0.1 if more else max(0.1, interval - (last - start))
            except Cancel:
                delay = 0
            except Exception as e:
                if session != self.session or not self.running:
                    continue
                if name == "stream":
                    self.overflow = True
                fatal = isinstance(e, (Reset, health.Binding))
                reason = (
                    "index reset"
                    if isinstance(e, Reset)
                    else "binding mismatch"
                    if fatal
                    else "unsupported"
                    if isinstance(e, NotImplementedError)
                    else str(e)
                    if isinstance(e, health.Storage)
                    else "read or storage unavailable"
                )
                self.problem[name] = name + " · " + reason
                try:
                    if isinstance(e, health.Storage):
                        raise Cancel()
                    with self.writer(session, False) as (db, s):
                        now = time.time_ns()
                        for feed in (
                            ("liquidity", "policy") if name == "liquidity" else (name,)
                        ):
                            store.gap(
                                db, feed, now, reason, store.feed(db, feed)["ok"] or now
                            )
                        if isinstance(e, Reset):
                            db.execute(
                                "update live_feeds set progress=? where name='forwards'",
                                (
                                    store.pack(
                                        dict(
                                            store.feed(db, "forwards")["progress"],
                                            reset=True,
                                        )
                                    ),
                                ),
                            )
                        elif fatal:
                            db.execute("update live_state set mode='blocked',rev=rev+1")
                except Exception:
                    pass
                if isinstance(e, Reset):
                    self.reset = True
                    return
                if fatal:
                    self.running = False
                    return
                failures += 1
                delay = min(60, 2 ** min(6, failures)) + random.random()
