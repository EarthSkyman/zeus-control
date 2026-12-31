"""Synthetic index pages, pause boundaries, queued observations and REST enums."""

import io, json, time, sqlite3
from unittest.mock import patch
import test_live as base
from test_live import live, store, fields, part, NS
import lnd
import unittest


class Integrity(unittest.TestCase):
    setUp = base.Tests.setUp
    start = base.Tests.start
    req = base.Tests.req

    def restart(self):
        self.w.close()
        with patch.object(live.Live, "loop", return_value=None):
            self.w = live.Live(self.m, lambda _: self.node)
        self.addCleanup(self.w.close)

    def poll(self, dt):
        with patch.object(time, "time_ns", return_value=(self.t + dt) * NS):
            return self.w.poll(self.w.session)

    def control(self, op, dt):
        with (
            patch.object(time, "time_ns", return_value=(self.t + dt) * NS),
            patch.object(self.w, "loop", return_value=None),
        ):
            self.req(op, self.req()["rev"])

    def burst(self, n, resume):
        self.start()
        if resume:
            self.poll(0)
            self.control("pause", 1)
            self.control("resume", 2)
        self.node.top = n
        self.node.rows = [
            dict(
                part(self.t + i + 2, "settled", i),
                updated_index=n + 1 - i,
                resolved_time=self.t + i + 3,
            )
            for i in range(1, n + 1)
        ]
        fn = self.node.read

        def read(method, params):
            if method == "listforwards":
                self.node.rows.sort(key=lambda r: r[params["index"] + "_index"])
            return fn(method, params)

        self.node.read = read
        more = self.poll(n + 5)
        if n > 500:
            self.assertTrue(more)
            self.assertEqual(self.req()["coverage"], "catching up")
            with (
                patch.object(store, "success", side_effect=sqlite3.OperationalError()),
                self.assertRaises(sqlite3.OperationalError),
            ):
                self.poll(n + 6)
            self.node.top += 1
            self.node.rows.append(
                dict(part(self.t + n + 6, "settled", n + 1), updated_index=n + 1)
            )
        self.restart()
        for i in range(6):
            self.poll(n + 7 + i)
        r = self.req()
        self.assertEqual(r["feeds"][0]["count"], self.node.top)
        self.assertEqual(r["coverage"], "retained indexes scanned")
        with self.m.transaction(False) as db:
            self.assertEqual(
                db.execute("select count(*) from live_history").fetchone()[0],
                self.node.top,
            )

    def test_sparse_pruned(self):
        self.start()
        self.poll(0)
        self.node.top = 75
        self.node.rows = [dict(part(self.t, "settled", 74), updated_index=2)]
        self.poll(1)
        self.assertIn("incomplete", self.req()["coverage"])
        self.node.top = 2
        with self.assertRaises(live.Reset):
            self.poll(2)

    def test_pause_edges(self):
        self.start()
        n = self.t
        self.node.rows = [part(n, "offered", i) for i in range(1, 8)]
        self.node.top = 7
        self.poll(1)
        self.control("pause", 5)
        self.assertEqual(self.req()["pending"], 0)
        self.control("resume", 20)
        self.node.rows = [
            dict(part(n, "settled", i), updated_index=i + 7, resolved_time=n + dt)
            for i, dt in enumerate([4, 5, 10, 20, 21], 1)
        ] + [part(n, "offered", 6)]
        self.node.top = 12
        self.poll(25)
        self.restart()
        self.poll(330)
        a = {x["created"]: x for x in self.req()["parts"]}
        for i in (1, 2, 3, 7):
            self.assertEqual(a[i]["status"], "interrupted")
            self.assertIsNone(a[i]["resolution"])
            self.assertIsNone(a[i]["fee_msat"])
        for i in (4, 5):
            self.assertEqual(a[i]["status"], "settled")
            self.assertEqual(int(a[i]["known"]), (n + 25) * NS)
            self.assertTrue(a[i]["across_pause"])
        self.assertEqual(self.req()["pending"], 1)
        self.control("pause", 331)
        self.control("resume", 340)
        self.assertEqual(self.req()["pending"], 0)

    def test_legacy_and_initial(self):
        self.start()
        self.node.top = 2
        self.node.rows = [
            dict(part(1, "settled", 1), resolved_time=self.t, updated_index=1),
            dict(part(2, "settled", 2), resolved_time=3, updated_index=2),
        ]
        with self.m.transaction() as db:
            db.execute(
                "update live_feeds set progress=? where name='forwards'",
                (json.dumps(dict(created=2, updated=2)),),
            )
        self.poll(2)
        r = self.req()
        self.assertTrue(r["boundary_issue"])
        self.assertEqual(len(r["parts"]), 1)
        self.assertTrue(r["parts"][0]["in_flight"])

    def test_price(self):
        self.start()
        n = self.t * NS
        out = self.node.chans[1]
        key = out["channel_id"] = "c" * 64

        def sample(dt):
            with self.m.transaction() as db:
                store.record(
                    db,
                    [fields.project_channel(x) for x in self.node.chans],
                    n + dt * NS - 1,
                    n + dt * NS,
                    "periodic",
                    None,
                    True,
                )

        def verify(dt, price):
            with patch.object(time, "time_ns", return_value=n + dt * NS):
                live.notify(
                    self.home,
                    "verified",
                    key,
                    dict(fee_base_msat=price, fee_proportional_millionths=10),
                )
                self.w.flush(1)

        sample(0)
        verify(10, 100)
        verify(20, 120)
        verify(21, 130)
        out["fee_base_msat"] = 100
        sample(30)
        self.node.rows = [part(self.t + 20)]
        self.node.top = 1
        self.poll(31)
        c = self.req(detail=1)["parts"][0]["context"]
        self.assertEqual(
            (
                c["prior"]["enforced"]["base"],
                c["age"],
                c["verified"]["base"],
                c["verified"]["age"],
                c["following"]["enforced"]["base"],
            ),
            (1, 20, 100, 10, 100),
        )

        def ctx(dt):
            with self.m.transaction(False) as db:
                return store.context(db, fields.forward(part(self.t + dt)))

        self.assertNotIn("base", ctx(10)["verified"])
        out.pop("fee_base_msat")
        sample(40)
        out["fee_base_msat"] = 0
        sample(50)
        sample(60)
        self.assertIn("refused", ctx(45))
        self.assertEqual(ctx(55)["pricing"]["base"], 0)
        self.node.chans[0]["alias"] = {"local": "1x1x2"}
        sample(70)
        self.assertEqual(ctx(65)["quality"], "generation uncertain")
        self.node.chans[0].pop("alias")
        sample(80)
        out["funding_txid"] = "e" * 64
        sample(90)
        self.assertEqual(ctx(85)["quality"], "generation uncertain")
        with self.m.transaction() as db:
            store.gap(db, "policy", n + 12 * NS, "test")
        self.assertNotIn("verified", ctx(20))

    def test_watcher(self):
        self.node.lnd = self.w.fork = True
        self.start()

        def event(code, detail):
            return dict(
                event_type="FORWARD",
                timestamp_ns=str(self.t * NS),
                link_fail_event=dict(
                    wire_failure=code, failure_detail=detail, failure_string="PRIVATE"
                ),
            )

        for code, detail in [
            (15, 6),
            ("15", "6"),
            ("TEMPORARY_CHANNEL_FAILURE", "INSUFFICIENT_BALANCE"),
        ]:
            x = fields.event(event(code, detail))
            self.assertEqual(
                (x["code"], x["detail"]),
                ("TEMPORARY_CHANNEL_FAILURE", "INSUFFICIENT_BALANCE"),
            )
        for val in (None, "PRIVATE", 800):
            self.assertIsNone(fields.event(event(val, val))["code"])
            self.assertIsNone(fields.event(event(val, val))["detail"])
        client = object.__new__(lnd.Client)
        client.ctx = None
        client.token = "fixture"
        with patch.object(lnd.http.client, "HTTPSConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.readline = io.BytesIO(
                json.dumps(dict(result=event("TEMPORARY_CHANNEL_FAILURE", 6))).encode()
            ).readline
            with self.assertRaises(ValueError):
                client.call(
                    "/v2/router/htlcevents", stream=True, observe=self.w.observe
                )
        self.w.flush(1)
        x = self.req()["parts"][0]
        self.assertEqual(x["source"], "HTLC stream")
        self.assertEqual(x["code"], "TEMPORARY_CHANNEL_FAILURE")
        self.assertNotIn("PRIVATE", str(x))


for n in (0, 65, 66, 100, 575):
    for resume in (False, True):
        setattr(
            Integrity,
            f"test_burst_{n}_{resume}",
            lambda self, n=n, resume=resume: self.burst(n, resume),
        )
