"""OBS-05 synthetic producer, fault and conservation checks."""

import json
import queue
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import decision_trace as trace
import decision_store as store
import manager, graph, live, observations, strategies
import test_simple_fees, test_economics, test_live, test_control, test_strategies


class Recording:
    def __init__(self):
        self.scope = "test"
        self.events = []
        self.gaps = []

    def active(self):
        return True

    def put(self, e):
        self.events.append(json.loads(trace.encode(e)))

    def loss(self, msg):
        self.gaps.append(msg)


class Trace(unittest.TestCase):
    def fixture(self, cls=test_simple_fees.SimpleFees, mode="enabled", raw=True):
        t = cls()
        t.setUp()
        self.addCleanup(t.doCleanups)
        sink = Recording()
        sink.raw_quotes = raw
        w = Recording()
        w.decisions = sink
        w.running = False
        if mode == "disabled":
            sink.active = lambda: False
        if mode == "error":
            sink.put = lambda e: (_ for _ in ()).throw(sqlite3.DatabaseError())
        if mode == "saturated":
            sink.put = lambda e: (_ for _ in ()).throw(queue.Full())
        if mode == "backlog":
            sink.events = [{}] * 1000
        self.addCleanup(lambda: w)
        live._registry[str(t.m.home)] = w
        return t, sink

    def test_route_summary(self):
        sink = Recording()
        ctx = dict(mode="schedule", actor="scheduler", run="1", sink=sink)
        token = trace._ctx.set(ctx)
        try:
            for i in range(500):
                trace.part("x", "y", 1, 2, i == 0, True, "quoted", {"path": "private"})
            trace.route_failure("x", "y", 1, 2, False, False, "Maximum fee rate would be exceeded.", {"path":"private"})
            trace.finished({}, {}, False)
            self.assertEqual(len(sink.events), 1)
            self.assertEqual(sink.events[0]["kind"], "route summary")
            self.assertEqual(sink.events[0]["candidates"], 501)
            self.assertEqual(sink.events[0]["quoted"], 500)
            self.assertEqual(sink.events[0]["reasons"], {"Maximum fee rate would be exceeded.": 1})
            self.assertNotIn("private", str(sink.events))
            ctx["mode"] = "estimate"
            trace.part("x", "y", 1, 2, False, False, "failed")
            self.assertNotIn("route_summary", ctx)
            self.assertEqual(len(sink.events), 1)
            self.assertFalse(sink.gaps)
        finally:
            trace._ctx.reset(token)

    def test_verified_reviews(self):
        import test_advanced_fees
        for cls, kind in [(test_simple_fees.SimpleFees, "simple fee"), (test_advanced_fees.Advanced, "advanced fee")]:
            with self.subTest(kind=kind):
                t, sink = self.fixture(cls, raw=False)
                for passive in (False, True):
                    for action in ("fee_preview", "advanced_fee_preview"):
                        t.m.handle(dict(node="Z", action=action, passive=passive))
                self.assertEqual(sink.events, [])
                if kind == "simple fee":
                    t.test_schedule()
                else:
                    t.test_joint_fit_preview_matches_schedule()
                self.assertFalse(sink.gaps)
                self.assertFalse(any(x["kind"] in ("fee selection", "fee skip") for x in sink.events))
                details = [x for x in sink.events if x["kind"] == kind]
                self.assertEqual(len(details), 1)
                e = details[0]
                self.assertEqual(trace.replay(e)["status"], "exact")
                self.assertTrue(any(x["kind"]=="verification" and x["channel"]==e["channel"]
                                    and x["run"]==e["run"] for x in sink.events))
                summaries = [x for x in sink.events if x["kind"]=="fee review"]
                self.assertEqual(sum(x["verified"] for x in summaries), 1)
                if kind == "simple fee":
                    self.assertTrue(any(x["reason"]=="waiting for sync or pending operations"
                                        and not x["verified"] for x in summaries))

    def test_sizes(self):
        for sat, before, after in [(10000, 600, 400), (100000, 1500, 2200)]:
            self.assertEqual(trace.quote(500, 10, sat * 1000), before)
            self.assertEqual(trace.quote(200, 20, sat * 1000), after)
        self.assertEqual(trace.quote(3, 10, 99999), 3)
        self.assertIsNone(trace.sized(dict(base=3, ppm=10), 0)["effectivePpm"])

    def test_quotes(self):
        p = dict(base=200, ppm=20)
        ctx = dict(pricing=p, following=dict(local=p), quality="stable", age=10)
        f = dict(out_msat=10000000, status="settled", fee_msat=398)
        self.assertEqual(store.comparison(ctx, f, 2000)["difference"], -2)
        self.assertNotIn("difference", store.comparison(dict(quality="gap"), f, 1))
        self.assertNotIn(
            "difference", store.comparison(dict(ctx, pricing=dict(p, inbound_base=2)), f, 1)
        )

    def test_advanced_fee_curve_replay(self):
        t, sink = self.fixture()
        t.s.channels["b"]["owned"] = 35_123_456
        t.m.handle(dict(action="advanced_fee_preview", node="Z", model=9, progressive=True,
                        target=40, steepness=0.5, curveChannel="b"))
        events = [e for e in sink.events if e["kind"] == "advanced fee"]
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(len(event["targets"]), 9)
        self.assertEqual(trace.replay(event)["status"], "exact")
        event["options"]["central"] += 1
        self.assertEqual(trace.replay(event)["status"], "mismatch")

    def test_fee_adjustment_replay(self):
        t, sink = self.fixture()
        t.m.handle(dict(action="advanced_fee_preview", node="Z", model=9, progressive=True,
                        jointFit=True, low=0, baseAdjustment=-12.5, ppmAdjustment=7))
        event = next(e for e in sink.events if e["kind"] == "advanced fee")
        self.assertEqual(trace.replay(event)["status"], "exact")
        del event["options"]["baseAdjustment"]
        self.assertEqual(trace.replay(event)["status"], "mismatch")

    def test_interpolation_replay(self):
        from test_advanced_fees import crossing_market
        t,sink = self.fixture()
        crossing_market(t.s)
        for mode in (0,1,2,3,4,14,15):
            t.m.handle(dict(action="advanced_fee_preview",node="Z",model=9,progressive=True,interpolation=mode,
                            target=40,steepness=2,low=1,high=10000,floor=1,curveChannel="b"))
            e = [x for x in sink.events if x["kind"]=="advanced fee"][-1]
            self.assertEqual(e["options"]["interpolation"],mode)
            self.assertEqual(trace.replay(e)["status"],"exact")
            if mode:
                e["anchors"][0]["base"] += 1
                self.assertEqual(trace.replay(e)["status"],"mismatch")
            else:
                del e["options"]["interpolation"]
                self.assertEqual(trace.replay(e)["status"],"exact")

    def test_joint_fit_replay(self):
        from test_advanced_fees import crossing_market
        import joint_fit
        t,sink = self.fixture()
        crossing_market(t.s)
        for n in (1,8,15):
            t.m.handle(dict(action="advanced_fee_preview",node="Z",model=9,progressive=True,jointFit=True,
                            jointPoints=n,target=40,steepness=2,low=1,high=10000,floor=1,curveChannel="b"))
            e = [x for x in sink.events if x["kind"]=="advanced fee"][-1]
            self.assertTrue(e["options"]["jointFit"])
            self.assertEqual(e["options"]["jointPoints"],n)
            joint_fit._fit.cache_clear()
            self.assertEqual(trace.replay(e)["status"],"exact")
            e["options"]["jointFit"] = False
            self.assertEqual(trace.replay(e)["status"],"mismatch")

    def test_fees(self):
        t, s = self.fixture()
        for change in (
            dict(target=0),
            dict(target=100),
            dict(target=25),
            dict(compensate=True),
            dict(limitSpeed=True, stepPercent=10, ppmStep=1, baseStep=2),
            dict(limitSpeed=True, stepPercent=150, ppmStep=3, baseStep=1),
            dict(low=0, high=0),
            dict(floor=90, ceiling=90),
        ):
            q = t.m.handle(dict(node="Z", action="fee_preview", **change))["quotes"][0]
            e = [x for x in s.events if x["kind"] == "simple fee"][-1]
            self.assertEqual(trace.replay(e)["status"], "exact")
            self.assertEqual(e["expected"]["nextBase"], q["nextBase"])
            self.assertEqual(len(e["targets"]), 3)
            self.assertEqual(trace.replay(dict(e, offers=[]))["status"], "mismatch")
            self.assertEqual(
                trace.replay({k: v for k, v in e.items() if k != "offers"})["missing"], "offers"
            )
        t.s.edges.pop()
        t.m.handle(dict(node="Z", action="fee_preview"))
        self.assertEqual(s.events[-2]["reason"], "Too few independent offers")
        self.assertEqual(trace.replay(s.events[-2])["status"], "exact")
        t.s.channels["b"]["private"] = True
        t.m.handle(dict(node="Z", action="fee_preview"))
        self.assertEqual(s.events[-2]["kind"], "fee skip")
        self.assertFalse(s.gaps)

    def test_distinct_and_passive(self):
        t, s = self.fixture()
        for i in range(2):
            t.m.handle(dict(node="Z", action="fee_preview"))
        self.assertEqual(len({x["run"] for x in s.events}), 2)
        self.assertFalse(t.calls)

    def test_custom(self):
        t, s = self.fixture()
        cfg = dict(
            strategies.defaults("fees"),
            scope="all",
            name="PRIVATE",
            source="private = 5\nbase = max(private,channel.base)\nppm = 22 if channel.ppm < 50 else 3",
        )
        t.m.handle(dict(node="Z", action="strategy", kind="fees", config=cfg, operation="preview"))
        self.assertNotIn("private", json.dumps(s.events).lower())
        e = next(x for x in s.events if x["kind"] == "custom fees")
        self.assertEqual(trace.replay(e)["status"], "exact")
        self.assertFalse(s.gaps)

    def test_advanced(self):
        t, s = self.fixture(test_economics.Forecast)
        t.simulate()
        e = next(x for x in s.events if x["kind"] == "advanced")
        self.assertEqual(trace.replay(e)["status"], "exact")
        self.assertFalse(s.gaps)

    def test_order_and_hold(self):
        for edges in ([], [test_control.edge(), test_control.edge("A", "C", "ac")]):
            sink = Recording()
            token = trace._ctx.set(dict(sink=sink, actor="operator", mode="review", run="0", raw=True))
            try:
                ch = {k: test_control.channel(k, n) for k, n in zip("abc", (95, 30, 30))}
                try:
                    graph.distribute("Z", ch, edges, set(), 25, 75, 50, 1000, channel_limit=40)
                except ValueError:
                    self.assertFalse(edges)
            finally:
                trace._ctx.reset(token)
            self.assertFalse(sink.gaps)
            e = sink.events[-1]
            self.assertEqual(e["eligible"], 2)
            with patch("graph.allocation", side_effect=AssertionError):
                self.assertEqual(trace.replay(e)["status"], "exact")
                self.assertEqual(trace.replay(dict(e, quotes=[]))["status"], "missing")
            if edges:
                e["quotes"][0]["move"]["fee"] += 1
                self.assertNotEqual(trace.replay(e)["status"], "exact")

    def test_rebalance_previews_are_transient(self):
        t, sink = self.fixture(test_control.Commands, raw=False)
        t.s.channels = {"a": test_control.channel("a",90), "b": test_control.channel("b",10)}
        t.s.edges = [test_control.edge()]
        t.args = dict(kind="shift", source="a", dest="b", sat=50000, auto=True)
        for _ in range(10):
            t.m.handle(dict(action="estimate", args=t.args))
        t.review()
        self.assertFalse(sink.events)
        self.assertFalse(sink.gaps)

    def test_attempts_only(self):
        t, sink = self.fixture(test_control.Commands, raw=False)
        t.simulated_transfer(["failed", "complete", "complete"])
        self.assertFalse(sink.gaps)
        self.assertFalse({"plan", "route", "balance", "shift", "custom selection"}
                         & {e["kind"] for e in sink.events})
        jobs = [e for e in sink.events if e["kind"] == "job"]
        self.assertEqual(len({e["receipt"] for e in jobs if e.get("result") == "failed"}), 1)
        self.assertEqual(len({e["receipt"] for e in jobs if e.get("result") == "settled"}), 2)
        import refill
        for e in jobs:
            if e["result"] == "settled":
                self.assertTrue(any(refill.dispatch_matches(x,e) for x in jobs))
            if e["result"] in ("failed", "settled"):
                self.assertTrue(e["part"]["route"])

    def test_command_equivalence(self):
        outcomes = []
        for mode in ("disabled", "enabled", "backlog", "error", "saturated"):
            t, s = self.fixture(mode=mode)
            t.test_force()
            t2, s2 = self.fixture(test_control.Commands, mode)
            with patch("manager.secrets.token_hex", return_value="1" * 32):
                result = t2.simulated_transfer(["failed", "complete", "complete"])
            outcomes.append((t.calls, t2.calls, result["fee"], result["moved"], result["status"]))
            if mode == "enabled":
                self.assertFalse(s.gaps + s2.gaps)
                self.assertTrue(any(x["reason"] == "locally verified" for x in s.events))
                self.assertNotIn("control-" + ("1" * 32), json.dumps(s2.events))
                self.assertEqual(
                    sum(
                        e.get("method") == "sendpay" and e["reason"] == "native response"
                        for e in s2.events
                    ),
                    3,
                )
        self.assertTrue(all(x == outcomes[0] for x in outcomes))


class Store(unittest.TestCase):
    setUp = test_live.Tests.setUp
    req = test_live.Tests.req
    start = test_live.Tests.start

    def call(self, op="status", **kw):
        return self.w.decisions.request(
            dict(node=test_live.PIN, action="decision_history", operation=op, **kw)
        )

    def enable(self):
        self.start()
        self.d = self.w.decisions
        with patch.object(self.d, "launch"):
            self.call("enable", revision=0, confirm=True)

    def page(self):
        return self.call("page", before=0, filter="all", amount=10000000)

    def event(self):
        self.d.put(
            dict(at=time.time_ns(), kind="request", version=trace.VERSION, run="1", reason="test")
        )

    def test_job_batches(self):
        self.enable()
        now = time.time_ns()
        for i in range(65):
            self.d.put(dict(at=now+i, run="test", kind="job", version=trace.VERSION, actor="scheduler",
                            reason="dispatch requested", result="failed" if i%2 else "settled",
                            actualCost=i, part=dict(route=[dict(channel="a"*64, amount_msat=i+100)])))
            self.d.flush()
        self.assertEqual(self.d.lost, 0)
        with self.m.transaction(False) as db:
            read = store.job_reader(db)
            self.assertEqual(db.execute("select count(*) from job_batches").fetchone()[0], 3)
            events = [json.loads(read(r[0])) for r in db.execute("select body from decisions order by id")]
            self.assertEqual([e["actualCost"] for e in events], list(range(65)))
            self.assertEqual([e["part"]["route"][0]["amount_msat"] for e in events], list(range(100,165)))
        self.assertEqual([e["actualCost"] for e in self.page()["events"]], list(range(64,52,-1)))
        with self.m.transaction() as db:
            store.prune(db, now+store.WINDOW+33)
            self.assertEqual(db.execute("select count(*) from job_batches").fetchone()[0], 2)
            read = store.job_reader(db)
            self.assertEqual([json.loads(read(r[0]))["actualCost"] for r in
                              db.execute("select body from decisions order by id")], list(range(33,65)))
            store.prune(db, now+store.WINDOW+66)
            self.assertEqual(db.execute("select count(*) from job_batches").fetchone()[0], 0)

    def test_batch_integrity_and_rollback(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        originals = [trace.encode(dict(kind="job", i=i, part="a"*59000)) for i in range(6)]
        with db:
            db.execute("begin")
            tail, refs = store.pack_jobs(db, None, originals)
        self.assertEqual(db.execute("select count(*) from job_batches").fetchone()[0], 2)
        with self.assertRaises(RuntimeError), db:
            db.execute("begin")
            store.pack_jobs(db, tail, ['{"kind":"job"}'])
            raise RuntimeError()
        read = store.job_reader(db)
        self.assertEqual([read(x) for x in refs], originals)
        self.assertEqual(read('{"kind":"job"}'), '{"kind":"job"}')
        with self.assertRaises(observations.Binding):
            read(trace.encode(dict(json.loads(refs[0]),slot=1)))
        db.execute("update job_batches set digest='bad'")
        with self.assertRaises(observations.Binding):
            store.job_reader(db)(refs[0])

    def test_pack_error_retains_originals(self):
        self.enable()
        for i in range(32):
            self.d.put(dict(at=time.time_ns(), run="test", kind="job", seq=i, receipt="b"*64))
        with patch.object(store.zlib, "compress", side_effect=store.zlib.error()):
            self.d.flush()
        self.assertEqual(self.d.lost, 0)
        with self.m.transaction(False) as db:
            self.assertEqual([json.loads(r[0])["seq"] for r in db.execute(
                "select body from decisions order by id")], list(range(32)))

    def test_shared_fee_replay_and_expiry(self):
        self.enable()
        t, sink = Trace.fixture(self)
        t.m.handle(dict(node="Z", action="fee_preview"))
        e = next(e for e in sink.events if e["kind"] == "simple fee")
        now = time.time_ns()
        for i in range(2):
            self.d.put(dict(e, at=now+i, run=str(i), mode="schedule", passive=False))
        self.d.flush()
        events = self.page()["events"]
        self.assertEqual([x["run"] for x in events], ["1", "0"])
        self.assertEqual([x["replay"]["status"] for x in events], ["exact", "exact"])
        with self.m.transaction() as db:
            for i in range(3):
                refs = db.execute("select sum(refs),count(*) from fee_calculations").fetchone()
                self.assertEqual(tuple(refs), [(2, 1), (1, 1), (None, 0)][i])
                store.prune(db, now + store.WINDOW + i + 1)

    def test_protected_reserve(self):
        self.enable()
        self.d.queue.maxsize = 1
        self.event()
        self.event()
        self.d.put(dict(kind="verification", at=time.time_ns(), run="2", version=trace.VERSION))
        self.assertEqual((self.d.lost, self.d.queue.qsize()), (1, 2))
        with patch.object(self.m, "secure", return_value=900 << 20):
            self.d.flush()
        self.assertEqual([e["kind"] for e in self.page()["events"]], ["verification"])

    def test_worker_preserves_forwarding_and_liquidity(self):
        self.enable()
        with self.m.transaction() as db:
            db.execute("update live_state set budget=16")
            db.execute("insert into live_parts(ref,status,body) values('f','failed','{}')")
            db.execute("insert into live_history(part,body) values(1,'{}')")
            db.execute("insert into live_verified(body) values('{}')")
            db.execute("insert into live_channels(ref,body) values('chan','{}')")
            db.execute("insert into live_samples(reason) values('forward')")
            for i in range(600):
                db.execute("insert into decisions(kind,body) values('route',?)",
                           (json.dumps(dict(mode="estimate", payload="x"*2000)),))
        self.w.roll_wake.clear()
        self.w.roll_table("decisions", self.w.session)
        with self.m.transaction(False) as db:
            total, first, last = db.execute("select sum(length(body)),min(id),max(id) from decisions").fetchone()
            self.assertLessEqual(total, (16 << 20) * 0.02)
            self.assertGreater(first, 256)
            self.assertEqual(last, 600)
            self.assertGreater(live.store.reusable(db), 0)
            for table in ("live_parts","live_history","live_verified","live_channels","live_samples"):
                self.assertEqual(db.execute(f"select count(*) from {table}").fetchone()[0], 1)

    def test_roll_only_diagnostics(self):
        self.enable()
        with self.m.transaction() as db:
            db.execute("create table market_events(id integer primary key, body text)")
            db.executemany("insert into market_events(body) values(?)",
                           [(json.dumps(dict(kind=k)),) for k in ("ping", "connect", "ping")])
            for i in range(3):
                for kind, mode in (("job","estimate"), ("route","estimate"), ("route","plan"),
                                   ("verification","plan"), ("advanced fee","plan")):
                    db.execute("insert into decisions(kind,body) values(?,?)",
                               (kind, json.dumps(dict(mode=mode))))
            for table, allowed in (("decisions", {"previews": 21, "routes": 16}),
                                   ("market_events", {"pings": 16})):
                cursor, cut = 2**63-1, {}
                while cursor:
                    cursor, victims = live.store.rolling_plan(db, table, allowed, cursor, 2)
                    cut.update(victims)
                cursor = 0
                while True:
                    cursor, _ = live.store.roll_oldest(db, table, cut, cursor, 2)
                    if not cursor:
                        break
            self.assertEqual([r[0] for r in db.execute("select id from decisions order by id")],
                             [1,4,5,6,9,10,11,12,13,14,15])
            self.assertEqual([r[0] for r in db.execute("select id from market_events order by id")], [2,3])

    def test_consent(self):
        self.assertFalse(self.call()["enabled"])
        self.assertFalse(self.m.path.exists())
        self.enable()
        for bad in (dict(node="other"), dict(_v1=True), dict(confirm=True)):
            with self.assertRaises((ValueError, TypeError)):
                self.call(**bad)
        with self.assertRaises(ValueError):
            self.call("disable", revision=0)
        self.event()
        self.d.flush()
        self.assertEqual(len(self.page()["events"]), 1)
        self.req("pause", 1)
        self.assertFalse(self.d.active())
        self.event()
        self.assertTrue(self.d.queue.empty())
        self.call("disable", revision=1)
        self.assertFalse(self.d.enabled)

    def test_archived_forecasts_expire_without_forecast_generation(self):
        self.enable()
        self.event()
        self.d.flush()
        self.assertIsNone(self.page()["archiveRevision"])
        with self.m.transaction() as db:
            scope = db.execute("SELECT scope FROM decision_state").fetchone()[0]
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'shadow_%'").fetchone())
            db.execute("CREATE TABLE shadow_opt(scope TEXT PRIMARY KEY,revision INTEGER,enabled INTEGER)")
            db.execute("INSERT INTO shadow_opt VALUES (?,5,1)", (scope,))
            now = time.time_ns()
            for table in ("shadow_days", "shadow_actions"):
                db.execute(f"CREATE TABLE {table}(scope TEXT,start INTEGER)")
                db.executemany(f"INSERT INTO {table} VALUES (?,?)",
                               [(scope, now), (scope, now - store.WINDOW - 1), ("other", now)])
            live.store.prune(db, now)
            self.assertEqual(db.execute("SELECT count(*) FROM shadow_days").fetchone()[0], 2)
        self.assertEqual(self.page()["archiveRevision"], 5)
        for version, confirm in ((4, True), (5, False)):
            with self.assertRaises(ValueError):
                self.call("delete_archive", revision=1, archiveRevision=version, confirm=confirm)
        self.call("delete_archive", revision=1, archiveRevision=5, confirm=True)
        self.assertIsNone(self.page()["archiveRevision"])
        self.assertTrue(self.d.active())
        self.assertEqual(len(self.page()["events"]), 1)
        with self.m.transaction(False) as db:
            for table in ("shadow_days", "shadow_actions"):
                self.assertEqual([r[0] for r in db.execute(f"SELECT scope FROM {table}")], ["other"])

    def test_pressure(self):
        self.enable()
        for _ in range(self.d.queue.maxsize + 72):
            self.event()
        self.assertEqual(self.d.lost, 72)
        with patch.object(self.w, "room", side_effect=observations.Storage("full")):
            with self.assertRaises(observations.Storage):
                self.d.flush()
        self.assertEqual(self.d.lost, 104)
        self.d.flush()
        self.assertEqual(self.page()["lost"], 104)
        with patch("decision_store.time.time_ns", return_value=1):
            self.d.flush()
        self.assertGreater(self.page()["lost"], 104)

    def test_burst_and_wakeup(self):
        self.enable()
        d = self.d
        for i in range(215):
            d.put(
                dict(kind="route", actor="scheduler", run="1", at=time.time_ns(), sample="x" * 4500)
            )
        self.assertEqual((d.queue.qsize(), d.lost), (215, 0))
        seen = threading.Event()
        wake = d.queue.ready.wait

        def idle(timeout):
            seen.set()
            return wake(timeout)

        with patch.object(d.queue.ready, "wait", idle):
            worker = threading.Thread(target=d.write_loop, daemon=True)
            worker.start()
            try:
                self.assertTrue(seen.wait(5))
                seen.clear()
                self.event()
                self.assertTrue(seen.wait(5))
            finally:
                d.stop.set()
                worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual((d.queue.qsize(), d.queue.bytes, d.lost), (0, 0, 0))
        with self.m.transaction(False) as db:
            rows = db.execute("select body from decisions order by id")
            self.assertEqual([json.loads(r[0])["order"] for r in rows], list(range(216)))

    def test_byte_pressure_and_batch_failure(self):
        self.enable()
        d = self.d
        d.queue.maxbytes = 100000

        def put():
            d.put(dict(kind="route", run="1", at=time.time_ns(), sample="x" * 50000))

        put()
        put()
        self.assertEqual((d.queue.qsize(), d.lost), (1, 1))

        def stall(*_):
            self.assertFalse(d.queue.empty())
            put()
            raise observations.Storage()

        with (
            patch.object(self.w, "room", side_effect=stall),
            self.assertRaises(observations.Storage),
        ):
            d.flush()
        self.assertEqual((d.queue.bytes, d.lost), (0, 3))
        d.flush()
        self.assertEqual(self.page()["lost"], 3)
        with self.m.transaction(False) as db:
            self.assertEqual([tuple(r) for r in db.execute(
                "select reason,cumulative from decision_gaps order by id")],
                [("queue full",2),("writer or budget unavailable",3)])

    def test_crash_and_retention(self):
        self.start()
        with self.assertRaises(RuntimeError):
            with self.m.transaction() as db:
                store.migrate(db, "partial")
                raise RuntimeError
        with self.m.transaction(False) as db:
            self.assertFalse(store.exists(db))
        with patch.object(self.w.decisions, "launch"):
            self.call("enable", revision=0, confirm=True)
        self.d = self.w.decisions
        self.event()
        self.d.flush()
        with self.m.transaction() as db:
            with self.assertRaises(observations.Binding):
                store.state(db, "different")
            at = db.execute("select at from decisions").fetchone()[0]
            store.prune(db, at + store.WINDOW)
            self.assertEqual(db.execute("select count(*) from decisions").fetchone()[0], 1)
            store.prune(db, at + store.WINDOW + 1)
            self.assertEqual(db.execute("select count(*) from decisions").fetchone()[0], 0)
            self.assertEqual(db.execute("pragma integrity_check").fetchone()[0], "ok")

    def test_concurrent(self):
        self.enable()
        threads = [threading.Thread(target=lambda: [self.event() for _ in range(24)]) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        while not self.d.queue.empty():
            self.d.flush()
        with self.m.transaction(False) as db:
            rows = db.execute("select body from decisions").fetchall()
            self.assertEqual(len({json.loads(x[0])["order"] for x in rows}), 96)

    def test_native(self):
        self.enable()
        key = "ab" * 32
        item = dict(
            payment_hash=key,
            amount_sent_msat=103,
            amount_msat=100,
            created_index=2**53 + 1,
            created_at=time.time(),
            status="complete",
            label="PRIVATE",
        )
        self.node.read = lambda method, params: dict(payments=[item])
        for i in range(2):
            self.d.poll("payments")
        p = self.page()
        self.assertEqual(p["costs"]["totals"]["gross"], 3)
        self.assertEqual(len(p["activity"]), 1)
        self.assertNotIn(key, json.dumps(p))
        self.assertNotIn("PRIVATE", json.dumps(p))
        self.node.read = lambda *a: (_ for _ in ()).throw(PermissionError())
        self.d.poll("payments")
        self.assertEqual(self.page()["feeds"][0]["issue"], "denied")

    def test_lnd(self):
        class Node:
            lnd = True

            def read(self, url):
                assert "include_incomplete=true" in url
                return dict(
                    payments=[
                        dict(
                            creation_time_ns="123456789100000001",
                            payment_index="1",
                            status="IN_FLIGHT",
                            htlcs=[dict(attempt_id="2", status="FAILED", failure="PRIVATE")],
                        )
                    ],
                    last_index_offset="1",
                )

        rows, nxt, more = store.read_page(Node(), "payments", 0, "lnd", 0)
        self.assertEqual(rows[0]["status"], "pending")
        self.assertNotIn("PRIVATE", json.dumps(rows))
        self.assertEqual(nxt, 1)

    def fixture_clock(self):
        self.enable()
        self.paid = self.d.start // store.NS + 2
        clock = patch("decision_store.time.time_ns", return_value=(self.paid + 1) * store.NS)
        self.addCleanup(clock.stop)
        self.clock = clock.start()

    def restart_capture(self):
        self.d = store.Collector(self.w)
        with patch.object(self.d, "launch"):
            self.d.attach()
        self.assertTrue(self.d.active())

    def invoice(self, i, updated=None, **kw):
        x = dict(
            created_index=i,
            label="private-label",
            payment_hash=f"{i:064x}",
            status="unpaid",
            expires_at=self.paid + 100,
            bolt11="private-invoice",
        )
        if updated:
            x.update(
                status="paid",
                updated_index=updated,
                pay_index=updated,
                paid_at=self.paid,
                amount_msat=1000,
                amount_received_msat=1010,
                payment_preimage="ed" * 32,
            )
        x.update(kw)
        return x

    def invoices(self, items):
        def read(method, params):
            if method == "listsendpays":
                return dict(
                    payments=[
                        dict(
                            created_index=1,
                            created_at=self.paid,
                            status="complete",
                            payment_hash=f"{2:064x}",
                            amount_msat=1010,
                            amount_sent_msat=1017,
                        )
                    ]
                )
            assert method == "listinvoices"
            k = params["index"] + "_index"
            return dict(
                invoices=sorted(
                    [x for x in items if k in x and x[k] >= params["start"]], key=lambda x: x[k]
                )[: params["limit"]]
            )

        self.node.read = read

    def test_invoice_indexes(self):
        self.fixture_clock()
        self.invoices([self.invoice(1), self.invoice(2, 1)])
        for _ in range(2):
            for name in ("invoices", "pending invoices"):
                self.d.poll(name)
        p = self.page()
        self.assertEqual(
            ([f["cursor"] for f in p["feeds"]], len(p["activity"]), [f["issue"] for f in p["feeds"]]),
            (["3", "2"], 1, [None, None]),
        )
        self.restart_capture()
        for name in ("invoices", "pending invoices", "payments"):
            self.d.poll(name)
        p = self.page()
        (row,) = [x for x in p["activity"] if x["src"] == "invoices"]
        self.assertEqual(
            (row["amount"], row["received"], int(row["at"]), row["settledAt"]),
            (1000, 1010, self.paid * store.NS, row["at"]),
        )
        self.assertEqual((p["costs"]["totals"]["gross"], p["costs"]["totals"]["transfers"]), (7, 1))
        with self.m.transaction(False) as db:
            dump = "".join(db.iterdump()) + json.dumps(p)
        for token in ("private-label", "private-invoice", "ed" * 32, f"{2:064x}"):
            self.assertNotIn(token, dump)

    def test_invoice_mixed(self):
        self.fixture_clock()
        items = [
            self.invoice(1),
            self.invoice(2, status="expired"),
            self.invoice(3, 1, paid_at=self.paid - 30),
            self.invoice(4, 2, paid_at=None),
            self.invoice(5, 3),
        ]
        self.invoices(items)
        self.d.poll("invoices")
        self.restart_capture()
        p = self.page()
        self.assertEqual(len(p["activity"]), 1)
        self.assertEqual(p["feeds"][0]["undated"], 2)
        self.assertEqual(p["feeds"][0]["retrying"], 1)
        items[3]["paid_at"] = self.paid
        self.d.poll("invoices")
        self.assertEqual(len(self.page()["activity"]), 2)
        self.assertEqual(self.page()["feeds"][0]["retrying"], 0)
        items[0] = self.invoice(1, 4)
        del items[0]["amount_msat"]
        self.d.poll("pending invoices")
        self.assertEqual(len(self.page()["activity"]), 3)
        self.assertEqual(
            sum(x["amount"] is None and x["received"] == 1010 for x in self.page()["activity"]), 1
        )
        self.req("pause", 1)
        self.clock.return_value += store.NS * 10
        with patch.object(self.w, "loop"):
            self.req("resume", 2)
        items.append(self.invoice(6, 5))
        self.d.poll("invoices")
        self.assertEqual(len(self.page()["activity"]), 3)

    def jobs(self, sizes):
        self.path = self.home / "control.sqlite"
        self.jobs_data = []
        with sqlite3.connect(self.path) as db:
            db.execute("create table jobs(id text primary key, body text not null)")
            for i, n in enumerate(sizes):
                j = dict(
                    node=test_live.PIN,
                    kind="balance",
                    id=str(i),
                    attempts=[
                        dict(
                            at=self.paid,
                            result="failed",
                            amount=1000,
                            hash=f"{i*10000+k:064x}",
                            label=f"synthetic-{k}",
                        )
                        for k in range(n)
                    ],
                )
                self.jobs_data.append(j)
                db.execute("insert into jobs values (?,?)", (j["id"], json.dumps(j)))

    def save_job(self, i):
        with sqlite3.connect(self.path) as db:
            db.execute("update jobs set body=? where id=?", (json.dumps(self.jobs_data[i]), str(i)))

    def evidence(self):
        with self.m.transaction(False) as db:
            return dict(db.execute("select ref,body from own_activity where src='journal'"))

    def test_invoice_rollback_and_expiry(self):
        self.fixture_clock()
        self.invoices([self.invoice(1), self.invoice(2, 1)])
        with self.m.transaction() as db:
            db.execute(
                "create trigger interrupt before insert on decision_feeds begin select raise(abort,'interrupted'); end"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.d.poll("invoices")
        self.assertFalse(self.page()["activity"])
        with self.m.transaction() as db:
            self.assertFalse(store.scan_state(db, "invoices"))
            db.execute("drop trigger interrupt")
        self.d.poll("invoices")
        self.assertEqual(self.page()["feeds"][0]["undated"], 1)
        self.clock.return_value += store.WINDOW
        self.d.flush()
        self.d.poll("pending invoices")
        self.assertFalse(self.page()["activity"])

    def test_lnd_receipt(self):
        import base64

        self.fixture_clock()
        self.node.lnd = self.w.fork = True
        self.node.read = lambda url: dict(
            invoices=[
                dict(
                    add_index="2",
                    creation_date=str(self.paid - 1),
                    settle_date=str(self.paid),
                    state="SETTLED",
                    r_hash=base64.b64encode(bytes(32)).decode(),
                    value_msat="1000",
                    amt_paid_msat="1010",
                )
            ],
            last_index_offset="2",
        )
        self.d.poll("invoices")
        self.d.poll("pending invoices")
        (row,) = self.page()["activity"]
        self.assertEqual(
            (row["amount"], row["received"], int(row["settledAt"])), (1000, 1010, self.paid * store.NS)
        )

    def test_journal_504(self):
        self.fixture_clock()
        self.jobs([9] * 56)
        self.d.poll("journal")
        self.assertEqual(len(self.evidence()), 504)

    def test_classified_report(self):
        self.fixture_clock()
        self.jobs([1])
        self.jobs_data[0]["attempts"][0].update(result="settled", fee=7)
        self.save_job(0)
        self.d.poll("journal")
        for field in ("test", "excluded", "exclusion"):
            with self.m.transaction() as db:
                db.execute("update own_activity set body=json_set(body,?,json('true'))", ("$." + field,))
            costs = self.page()["costs"]
            self.assertEqual(costs["totals"]["gross"], 7)
            self.assertEqual(sum(costs["days"].values()), 7)
            self.d.poll("journal")

    def test_journal_513(self):
        self.fixture_clock()
        self.jobs([9] * 57)
        for _ in range(2):
            self.d.poll("journal")
        self.assertEqual(len(self.evidence()), 513)

    def test_journal_512(self):
        self.fixture_clock()
        self.jobs([9] * 56 + [8])
        self.d.poll("journal")
        self.assertEqual(len(self.evidence()), 512)

    def test_journal_resume(self):
        self.fixture_clock()
        self.jobs([1027, 1])
        self.jobs_data[0]["attempts"][0].update(result="prepared")
        self.jobs_data[1]["attempts"][0].update(result="settled", fee=7)
        self.save_job(0)
        self.save_job(1)
        before = self.path.read_bytes()
        self.assertTrue(self.d.poll("journal"))
        self.assertEqual(len(self.evidence()), 512)
        with self.m.transaction() as db:
            db.execute(
                "create trigger interrupt before insert on own_activity begin select raise(abort,'interrupted'); end"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.d.poll("journal")
        with self.m.transaction() as db:
            db.execute("drop trigger interrupt")
        self.restart_capture()
        self.assertTrue(self.d.poll("journal"))
        self.assertFalse(self.d.poll("journal"))
        resumed = self.evidence()
        self.assertEqual(len(resumed), 1028)
        self.assertEqual(self.page()["costs"]["totals"]["gross"], 7)
        self.assertEqual(self.path.read_bytes(), before)
        for _ in range(3):
            self.d.poll("journal")
        self.assertEqual(self.evidence(), resumed)
        self.jobs_data[0]["attempts"][0].update(result="settled", fee=2)
        self.save_job(0)
        for _ in range(6):
            self.d.poll("journal")
        self.assertEqual(self.evidence().keys(), resumed.keys())
        self.assertEqual(self.page()["costs"]["totals"]["gross"], 9)

    def test_gross_flags(self):
        a = dict(src="payments", payment="1", at=store.NS, status="settled", fee=7)
        for flag in (
            {},
            {"test": True},
            {"excluded": True},
            {"exclusion": True},
            {"test": "unknown", "excluded": "unknown"},
        ):
            for rows in (
                [dict(a, **flag)],
                [
                    dict(a, fee=2, part=1, group=1),
                    dict(a, fee=5, part=2, group=1),
                    dict(a, src="journal"),
                    dict(a, src="invoices", fee=None, **flag),
                ],
            ):
                with self.subTest(flag=flag, n=len(rows)):
                    out = store.account(rows)
                    self.assertEqual((out["totals"]["gross"], out["days"]["1970-01-01"]), (7, 7))
                    self.assertEqual(
                        out["totals"]["excluded"],
                        int(flag.get("excluded", flag.get("exclusion")) is True),
                    )
                    self.assertEqual(out["totals"]["test"], int(flag.get("test") is True))
                    self.assertEqual(
                        out["links"]["1"]["excluded"],
                        flag.get("excluded", flag.get("exclusion", "unknown")),
                    )

    def test_one_cost(self):
        a = dict(src="payments", payment="1", at=1, status="settled", fee=2, part=1, group=1)
        b = dict(a, part=2, fee=5)
        invoice = dict(a, src="invoices", fee=None)
        job = dict(a, src="journal", fee=7)
        x = store.account(
            [
                a,
                b,
                invoice,
                job,
                dict(a, status="failed"),
                dict(a, payment=None),
                dict(a, status="pending"),
            ]
        )
        self.assertEqual(x["totals"]["gross"], 7)
        self.assertEqual(x["totals"]["transfers"], 1)
        self.assertEqual(x["totals"]["unknown"], 1)
        duplicate = dict(a, ref="same")
        self.assertEqual(store.account([duplicate, duplicate])["totals"]["gross"], 2)
        self.assertEqual(store.account([a, a])["totals"]["ambiguous"], 1)
        self.assertEqual(store.account([a, dict(job, fee=3)])["totals"]["gross"], 0)
        self.assertEqual(store.account([a, dict(a, payment="2")])["totals"]["gross"], 4)


class Integration(unittest.TestCase):
    def test_instrumented_adapters(self):
        for case in (
            "test_cln_fee",
            "test_cln_rebalance",
            "test_lnd_fee",
            "test_lnd_rebalance",
            "test_lnd_force_simple",
        ):
            with self.subTest(case=case):
                t = test_strategies.Strategies()
                self.addCleanup(t.doCleanups)
                old = t.fixture
                w = Recording()
                sink = w.decisions = Recording()
                w.running = False

                def factory(cls):
                    x = old(cls)
                    live._registry[str(t.m.home)] = w
                    return x

                t.fixture = factory
                getattr(t, case)()
                events = sink.events
                self.assertFalse(sink.gaps)
                self.assertTrue(any(x.get("outcome") == "settled" for x in events))
                for x in events:
                    if x["kind"] in (
                        "balance",
                        "shift",
                        "custom fees",
                        "custom rebalance",
                        "custom selection",
                    ):
                        self.assertEqual(trace.replay(x)["status"], "exact", x["kind"])
                self.assertNotIn("00" * 32, trace.encode(events))

    def test_real_writer_faults(self):
        results = []
        for fault in ("none", "catchup", "locked", "corrupt", "disk", "saturated"):
            t = test_simple_fees.SimpleFees()
            t.setUp()
            self.addCleanup(t.doCleanups)
            m = observations.Monitor(t.home, dict(node="Z"))
            self.addCleanup(m.close)
            w = live.Live(m, lambda cfg: test_live.Node())
            self.addCleanup(w.close)
            d = w.decisions
            with patch.object(w, "loop"), patch.object(d, "launch"):
                w.change("start", 0, 1024)
                d.change("enable", 0)
            if fault == "catchup":
                node = test_live.Node()
                node.read = lambda method, params: dict(
                    invoices=[
                        dict(
                            created_index=k,
                            status="unpaid",
                            payment_hash=f"{k:064x}",
                            label="private",
                            expires_at=1,
                        )
                        for k in range(1, 65)
                    ]
                )
                w.factory = lambda cfg: node
                self.assertTrue(d.poll("invoices"))
            if fault == "saturated":
                for i in range(d.queue.maxsize + 2):
                    d.put(dict(kind="request", run="0", at=time.time_ns()))
            if fault == "disk":
                w.room = lambda *args: (_ for _ in ()).throw(observations.Storage())
            if fault == "locked":
                locked = sqlite3.connect(m.path)
                self.addCleanup(locked.close)
                locked.execute("begin immediate")
            if fault == "corrupt":
                m.path.write_bytes(b"fixture damage")
            t.test_force()
            results.append(t.calls)
            if fault in ("locked", "corrupt", "disk"):
                with self.assertRaises((sqlite3.Error, observations.Storage)):
                    d.flush()
                self.assertGreater(d.lost, 0)
            else:
                while not d.queue.empty():
                    d.flush()
                if fault == "saturated":
                    self.assertGreater(
                        d.request(dict(action="decision_history", node="Z", operation="status"))["lost"],
                        0,
                    )
        self.assertTrue(all(x == results[0] for x in results))

    def test_schedule_and_approval(self):
        for name in (
            "test_schedule",
            "test_compensation",
            "test_hourly_reviews_share_window",
            "test_persistent_exclusions",
        ):
            t = test_simple_fees.SimpleFees()
            t.setUp()
            self.addCleanup(t.doCleanups)
            w = Recording()
            w.running = False
            w.decisions = Recording()
            live._registry[str(t.home)] = w
            getattr(t, name)()
            self.assertFalse(w.decisions.gaps)
            self.assertTrue(any(x["kind"] == "revision" for x in w.decisions.events))

    def test_failed_crash_and_retry(self):
        for name in (
            "test_crash_before_dispatch_releases_without_retry",
            "test_crash_inside_dispatch_requires_receipt",
            "test_confirmed_hop_failure_reduces_actual_dispatch",
            "test_rebalance_timeout_bounds_and_no_send_after_deadline",
        ):
            t = test_control.Commands()
            t.setUp()
            self.addCleanup(t.doCleanups)
            w = Recording()
            w.running = False
            w.decisions = Recording()
            live._registry[str(t.m.home)] = w
            getattr(t, name)()
            self.assertFalse(w.decisions.gaps)
