"""Optional per-profile reads. One polling loop and bounded, projected stream notices."""

import collections, json, queue, shutil, threading, time
import inventory, market_fields as fields, market_store as store, refill
from live_store import NS, transport, reusable, state as live_state
from live_fields import digest, number
from decision_trace import encode


def status(exc):
    if isinstance(exc, OverflowError):
        return "limit"
    if isinstance(exc, NotImplementedError) or "unimplemented" in str(exc).lower():
        return "unsupported"
    if inventory.code(exc) == "denied":
        return "denied"
    return (
        "partial"
        if isinstance(exc, (TypeError, KeyError, ValueError)) and inventory.code(exc) == "incomplete"
        else "unavailable"
    )


def interval(name, count, failures, streaming=False):
    if failures:
        return 300 if failures == 1 else 900
    return dict(
        graph=900 if streaming else 300 if count > 10000 else 60,
        nodes=900,
        peers=60,
        events=15,
        learned=300,
        transactions=300,
    )[name]


class Market:
    def __init__(self, w):
        self.w = w
        self.enabled = False
        self.rev = 0
        self.scope = None
        self.lock = threading.Lock()
        self.worker = None
        self.pending = queue.Queue(128)
        self.streams = {}
        self.connected = set()
        self.lost = set()
        self.issue = None
        self.fail = threading.Event()
        self.changed = threading.Event()
        self.pressure = False

    def active(self):
        return self.enabled and self.w.running and not self.w.closed

    def attach(self):
        try:
            if not self.w.m.path.exists():
                return
            with self.w.m.transaction(False) as db:
                live = live_state(db, self.w.binding)
                if not live:
                    return
                self.scope = digest([1, self.w.binding, live["epoch"]])
                r = store.state(db, self.scope)
                if r:
                    self.rev, self.enabled = r["rev"], bool(r["enabled"])
            if self.enabled:
                self.lost.update(("graph", "peers"))
                self.launch()
        except Exception:
            self.issue = "state unavailable"

    def launch(self):
        with self.lock:
            if not self.worker or not self.worker.is_alive():
                self.worker = threading.Thread(target=self.loop, daemon=True, name="market-reader")
                self.worker.start()

    def change(self, op, rev):
        with self.lock:
            with self.w.m.transaction() as db:
                live = live_state(db, self.w.binding)
                if not live or (op == "enable" and live["mode"] != "running"):
                    raise ValueError()
                scope = digest([1, self.w.binding, live["epoch"]])
                r = store.state(db, scope)
                if not r:
                    if op != "enable":
                        raise ValueError()
                    self.w.room(live["budget"], db)
                    store.migrate(db, scope)
                    r = store.state(db, scope)
                if rev != r["rev"] or (op == "enable") == bool(r["enabled"]):
                    raise ValueError()
                db.execute(
                    "update market_state set rev=rev+1,enabled=?,start=?",
                    (op == "enable", time.time_ns()),
                )
                db.execute("update market_feed set cursor='0',status='consent break',gaps=gaps+1")
            self.scope, self.rev, self.enabled = scope, rev + 1, op == "enable"
            self.changed.set()
        if self.enabled:
            self.launch()

    def check(self, db, rev):
        r = store.state(db, self.scope)
        if not r or not r["enabled"] or r["rev"] != rev:
            raise ValueError()
        return r

    def ticket(self):
        return (self.rev, self.w.session)

    def push(self, ticket, name, x):
        if not self.active() or ticket != self.ticket() or self.pressure:
            raise InterruptedError()
        now = time.time_ns()
        try:
            if name == "graph":
                if x.get("closed_chans") or x.get("node_updates"):
                    self.lost.add(name)
                for update in x.get("channel_updates", []):
                    e = fields.edge(self.scope, update, True, stream=True)
                    self.pending.put_nowait((ticket, name, now, e))
            else:
                self.pending.put_nowait((ticket, name, now, fields.event(self.scope, x, now, True)))
        except Exception:
            self.lost.add(name)

    def stream(self, ticket, name):
        try:
            rpc = self.w.rpc()

            def accept(x):
                if self.w.closed or not self.active() or ticket != self.ticket():
                    raise InterruptedError()
                self.connected.add(name)
                self.push(ticket, name, x)

            rpc.client.call("/v1/" + name + "/subscribe", stream=True, observe=accept, timeout=90)
            self.lost.add(name)
        except Exception as exc:
            self.issue = name + " stream " + status(exc)
            self.lost.add(name)
        finally:
            self.connected.discard(name)

    def drain(self):
        ticket = self.ticket()
        events = []
        edges = {}
        for _ in range(32):
            try:
                key, name, at, x = self.pending.get_nowait()
            except queue.Empty:
                break
            if key != ticket:
                continue
            if name == "graph":
                k = digest([x["generation"], x["source"]])
                if k in edges and edges[k] != x:
                    self.lost.add("graph")
                if (edges.get(k, {}).get("sourceTime") or 0) <= (x.get("sourceTime") or 0):
                    edges[k] = x
            else:
                events.append(x)
        if not events and not edges:
            return
        try:
            with self.w.writer(ticket[1]) as (db, s):
                self.check(db, ticket[0])
                now = time.time_ns()
                if events:
                    store.record(db, "events", now, 15, events=events)
                if edges:
                    store.record(db, "graph", now, 900, edges, delta=True)
        except Exception:
            self.lost.update(("graph", "peers"))
            raise

    def poll(self, name):
        rev, session = self.ticket()
        with self.w.m.transaction(False) as db:
            r = self.check(db, rev)
            s = live_state(db, self.w.binding)
            boundary = max(r["start"], s["boundary"], time.time_ns() - store.WINDOW)
            last = db.execute("select * from market_feed where name=?", (name,)).fetchone()
            cursor = int(last["cursor"]) if last else 0
            budget = s["budget"] << 20
            used = self.w.m.secure() - reusable(db)
        self.pressure = (
            used >= budget * 0.85 or shutil.disk_usage(self.w.m.home).free < 640 << 20
        )
        items = None
        events = []
        complete = True
        issue = None
        backlog = False
        start = time.monotonic()
        if self.pressure:
            issue = "storage pressure"
        else:
            try:
                rpc = self.w.rpc()
                if name == "graph":
                    items, complete = fields.graph(self.scope, rpc)
                    if len(items) > 25000:
                        raise OverflowError()
                elif name == "events":
                    page = rpc.read("listnetworkevents", dict(index="created", start=cursor, limit=64))[
                        "networkevents"
                    ]
                    batch = [fields.event(self.scope, x, 0) for x in page]
                    if any(not e["index"] or not e["at"] or e["at"] > time.time_ns() for e in batch):
                        raise ValueError()
                    events = [e for e in batch if e["at"] >= boundary and e["index"] >= cursor]
                    if batch:
                        cursor = max(cursor, max(e["index"] for e in batch) + 1)
                    backlog = len(page) == 64
                else:
                    items = {
                        "nodes": fields.nodes,
                        "peers": fields.peers,
                        "learned": fields.learned,
                        "transactions": fields.transactions,
                    }[name](self.scope, rpc)
            except Exception as exc:
                items = None
                issue = status(exc)
        now = time.time_ns()
        load = bool(issue or not complete or time.monotonic() - start > 3)
        period = interval(
            name,
            len(items or {}),
            2 if load and last and last["period"] >= 300 else int(load),
            name in self.connected,
        )
        prepared = None
        if items is not None:
            with self.w.m.transaction(False) as db:
                self.check(db, rev)
                prev, _, _ = store.reconstruct(db, name, now)
            changes, ok = store.prepare(prev, items, complete, now, name)
            prepared = prev, changes, ok
            if not ok:
                period = max(300, period)
        with self.w.writer(session) as (db, s):
            self.check(db, rev)
            store.record(
                db, name, now, period, items, complete, issue, cursor, events, prepared=prepared
            )
        if backlog and not events and last and cursor == int(last["cursor"]):
            self.lost.add(name)
        return 1 if backlog else period

    def loop(self):
        due = {}
        ticket = None
        expiry = None
        while not self.w.closed:
            self.changed.wait(0.5)
            self.changed.clear()
            if not self.active() or self.w.decisions.queue.qsize() > 32 or self.w.events.qsize() > 64:
                continue
            if self.ticket() != ticket:
                if ticket is not None:
                    self.lost.update(("graph", "peers"))
                ticket = self.ticket()
                due = {}
            now = time.monotonic()
            try:
                if self.w.fork and not self.pressure:
                    for n in ("graph", "peers"):
                        if now >= due.get("sub" + n, 0) and not (
                            self.streams.get(n) and self.streams[n].is_alive()
                        ):
                            t = threading.Thread(target=self.stream, args=(ticket, n), daemon=True)
                            self.streams[n] = t
                            t.start()
                            due["sub" + n] = now + 60
                if self.lost:
                    n = next(iter(self.lost))
                    with self.w.writer(ticket[1]) as (db, s):
                        self.check(db, ticket[0])
                        store.record(db, n, time.time_ns(), 60, issue="visibility gap")
                    self.lost.discard(n)
                    due[n] = 0
                self.drain()
                if now >= due.get("expiry", 0):
                    with self.w.writer(ticket[1]) as (db, s):
                        self.check(db, ticket[0])
                        expiry = expiry or time.time_ns()
                        more = store.expire(db, expiry)
                    if not more:
                        expiry = None
                    due["expiry"] = now + (5 if more else 86400)
                if self.fail.is_set() and now >= due.get("failure", 0):
                    self.fail.clear()
                    due["learned"] = 0
                    due["failure"] = now + 15
                names = ["peers", "graph", "learned", "transactions"]
                if not self.w.fork:
                    names += ["events", "nodes"]
                for name in sorted(names, key=lambda n: due.get(n, 0)):
                    if now >= due.get(name, 0):
                        due[name] = now + 300
                        due[name] = time.monotonic() + self.poll(name)
                        break
            except Exception as exc:
                self.issue = "optional detail suspended · " + status(exc)
                self.changed.wait(5)

    def request(self, r):
        op = r.get("operation")
        keys = {
            "status": set(),
            "page": {"at", "offset"},
            "enable": {"revision", "confirm"},
            "disable": {"revision"},
        }
        if (
            not self.w.cfg.get("node")
            or r.get("node") != self.w.cfg["node"]
            or op not in keys
            or set(r) != {"node", "operation", "action"} | keys[op]
        ):
            raise ValueError()
        if op in ("enable", "disable"):
            if type(r["revision"]) != int or (op == "enable" and r["confirm"] is not True):
                raise ValueError()
            self.change(op, r["revision"])
        out = dict(
            enabled=False,
            running=False,
            revision=0,
            live=self.w.running,
            issue=self.issue,
            feeds=[],
            refill=refill.unknown("no observation store"),
        )
        if not self.w.m.path.exists():
            return out
        now = time.time_ns()
        at = r.get("at", 0)
        offset = r.get("offset", 0)
        if (
            type(at) != int
            or type(offset) != int
            or not 0 <= offset <= 50000
            or not 0 <= at <= now // 1000000
        ):
            raise ValueError()
        at = at * 1000000 if at else now
        if at < now - store.WINDOW:
            raise ValueError()
        with self.w.m.transaction(False) as db:
            live = live_state(db, self.w.binding)
            if not live:
                return out
            scope = digest([1, self.w.binding, live["epoch"]])
            row = store.state(db, scope)
            if row:
                out.update(enabled=bool(row["enabled"]), running=self.active(), revision=row["rev"])
            if op != "page":
                return out
            if row and row["enabled"] and self.pressure:
                out["issue"] = "storage pressure · optional detail suspended"
            try:
                collector = self.w.decisions
                if collector.lost or not collector.queue.empty():
                    out["refill"] = refill.unknown("decision writer pending")
                elif self.w.fork:
                    out["refill"] = refill.unknown("LND forward receipt order unavailable")
                else:
                    out["refill"] = refill.report(db, scope, at)
            except (ValueError, TypeError, KeyError, IndexError, ArithmeticError):
                out["refill"] = refill.unknown("incomplete evidence")
            if row:
                overview(db, out, at, offset, now, live["budget"])
        return transport(out)


def routes(db, at, scope):
    from decision_store import job_reader
    read_job = job_reader(db)
    if not db.execute("select 1 from sqlite_master where name='decisions'").fetchone():
        return []
    out = []
    for when, raw in db.execute(
        "select at,body from decisions where kind in ('route','job','pair','outcome') and ingested<=? and at<=? order by at desc limit 32",
        (at, at),
    ):
        x = json.loads(read_job(raw))
        if x["scope"] != scope:
            raise ValueError()
        path = (x.get("offer") or x.get("part") or {}).get("route") or []
        if not path:
            continue
        bounds, quality, last = store.reconstruct(db, "learned", when)
        graph, visibility, _ = store.reconstruct(db, "graph", when)
        links = []
        for hop in path:
            choices = [
                v for v in graph.values() if v["scid"] == hop["channel"] and v.get("hop") == hop["node"]
            ]
            if len(choices) != 1:
                continue
            e = choices[0]
            for v in bounds.values():
                if (
                    e.get("direction") is not None
                    and (v.get("scid"), v.get("direction")) == (e["scid"], e["direction"])
                ) or (v.get("source"), v.get("dest")) == (e["source"], e["dest"]):
                    links.append(dict(edge=e["generation"], estimate=v))
                    if len(links) >= 8:
                        break
            if len(links) >= 8:
                break
        out.append(
            dict(
                at=when,
                run=x["run"],
                kind=x["kind"],
                result=x.get("result"),
                reason=x.get("reason"),
                failure=x.get("failure"),
                learnedAt=last,
                quality=quality,
                graph=visibility,
                links=links,
            )
        )
        if len(out) == 3:
            break
    return out


def overview(db, out, at, offset, now, budget):
    out["at"] = at
    out["budgetMiB"] = budget
    out["feeds"] = []
    for r in db.execute("select * from market_feed order by name"):
        f = dict(r)
        f["lagSeconds"] = max(0, (now - f["checked"]) // NS)
        if f["status"] in ("current", "empty", "updates") and f["lagSeconds"] > 2 * f["period"] + 10:
            f["status"] = "stale"
        out["feeds"].append(f)
    total = sum(x["bytes"] for x in out["feeds"])
    row = db.execute("select scope,start from market_state").fetchone()
    out["bytes"] = total
    # Lifetime encoded bytes include initial checkpoints and catch-up.
    out["forecast180"] = None
    graph, quality, last = store.reconstruct(db, "graph", at)
    nodes, _, _ = store.reconstruct(db, "nodes", at)
    if last and at - last > 1810 * NS:
        quality = "stale"
    out.update(directions=len(graph), quality=quality, lastComplete=last, edges=[])
    for k in sorted(graph)[offset : offset + 12]:
        e = graph[k]
        out["edges"].append(
            dict(e, last=max(last or 0, e["seen"]), sourceFeatures=nodes.get(e["source"]))
        )
    for name in ("peers", "learned"):
        items, quality, last = store.reconstruct(db, name, at)
        out[name] = dict(status=quality, last=last, count=len(items), rows=list(items.values())[:12])
    out["reliability"] = store.reliability(db, at)
    if db.execute("select 1 from sqlite_master where name='own_activity'").fetchone():
        transactions, coverage, _ = store.reconstruct(db, "transactions", at)
        out["transactionCoverage"] = coverage
        out["transactionChanges"] = [
            dict(at=t, status=quality)
            for t, quality in db.execute(
                "select at,status from market_log where feed='transactions' and at<=? and (case when typeof(body)='integer' then body%2 else length(body)>12 end) order by at desc limit 10",
                (at,),
            )
        ]
    out["gaps"] = [
        dict(r)
        for r in db.execute(
            "select feed,at,status from market_log where at<=? and status not in ('current','updates','empty') order by at desc limit 12",
            (at,),
        )
    ]
    out["routes"] = routes(db, at, row["scope"])
    out["corrections"] = [
        dict(seen=t, ref=k, previous=json.loads(raw))
        for t, k, raw in db.execute(
            "select seen,ref,body from market_changes where seen<=? order by seen desc limit 12", (at,)
        )
    ]
