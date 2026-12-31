import unittest, tempfile, sqlite3, time, json, os
from unittest.mock import patch
from pathlib import Path
import live, live_store as store, live_fields as fields, observations, operator_api, manager
from live_store import NS
from decimal import Decimal

PIN = "02" + "a" * 64


def ch(n=1):
    return dict(
        channel_id="b" * 64,
        peer_id=PIN,
        funding_txid=str(n) * 64,
        funding_outnum=0,
        short_channel_id=f"1x1x{n}",
        to_us_msat=0,
        total_msat=5000,
        spendable_msat=0,
        receivable_msat=4000,
        fee_base_msat=1,
        fee_proportional_millionths=10,
        state="CHANNELD_NORMAL",
        htlcs=[],
        peer_connected=True,
        secret="PRIVATE",
    )


def part(at, status="offered", i=1):
    return dict(
        created_index=i,
        status=status,
        received_time=at,
        in_channel="1x1x1",
        out_channel="1x1x2",
        fee_msat=30,
        out_msat=500,
        in_htlc_id=2**64 - 1,
        payment_hash="PRIVATE",
    )


class Node:
    lnd = False

    def __init__(self):
        self.rows = []
        self.calls = []
        self.top = 0
        self.chans = [ch(), ch(2)]

    def read(self, method, params=None):
        self.calls.append(method)
        if method == "wait":
            return {params["indexname"]: self.top}
        if method == "listforwards":
            return dict(
                forwards=[
                    x
                    for x in self.rows
                    if x.get(params["index"] + "_index", 0) >= params["start"]
                    and x["status"] == params.get("status", x["status"])
                ][: params["limit"]]
            )
        if method == "listpeerchannels":
            return dict(channels=self.chans)
        if method == "/v1/switch":
            return dict(forwarding_events=self.rows)
        if method == "/v1/channels":
            return dict(channels=[])
        if method.startswith("/v1/graph"):
            return dict(edges=[])
        raise AssertionError(method)


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.node = Node()
        self.cfg = dict(node=PIN)
        self.m = observations.Monitor(self.home, self.cfg)
        self.addCleanup(self.m.close)
        self.w = live.Live(self.m, lambda cfg: self.node)
        self.addCleanup(self.w.close)
        self.addCleanup(patch.stopall)
        patch.object(live, "HEADROOM", 1).start()

    def req(self, op="status", rev=None, **kw):
        if rev is not None:
            kw.update(revision=rev, budget=1024)
        return self.w.request(
            dict(operation=op, node=PIN, action="live_observations") | kw
        )

    def start(self):
        with patch.object(self.w, "loop", return_value=None):
            self.assertEqual(self.req("start", 0)["mode"], "running")
        self.t = int(self.req()["since"]) // NS + 1

    def test_receipt_samples_frozen_independently_of_settlement(self):
        self.start()
        t = self.t
        with patch.object(time, "time_ns", return_value=t * NS):
            self.w.poll(1)
        self.node.top = 3
        self.node.chans[0]["receivable_msat"] = 3500
        self.node.chans[1].update(fee_base_msat=0, fee_proportional_millionths=0, spendable_msat=125)
        self.node.rows = [part(t + 2), part(t + 3, "failed", 2),
                          dict(part(t + 4, "local_failed", 3), out_msat=None, fee_msat=None)]
        with patch.object(time, "time_ns", return_value=(t + 5) * NS):
            self.w.poll(1)
        rows = {x["status"]: x for x in self.req()["parts"]}
        a = rows["offered"]["attempt"]
        self.assertEqual(a["incoming"]["before"]["receivable"], 4000)
        self.assertEqual(a["incoming"]["after"]["receivable"], 3500)
        self.assertEqual(a["outgoing"]["before"]["ppm"], 10)
        self.assertEqual(a["outgoing"]["after"]["ppm"], 0)
        self.assertEqual(a["outgoing"]["before"]["base"], 1)
        self.assertEqual(a["outgoing"]["after"]["spendable"], 125)
        self.assertEqual(rows["local_failed"]["attempt"], a)
        self.assertIsNone(rows["local_failed"]["quote_msat"])
        self.assertIsNone(rows["failed"]["fee_msat"])
        self.assertEqual(rows["failed"]["quote_msat"], 30)
        self.assertNotIn("PRIVATE", str(rows))
        self.node.chans[1]["fee_base_msat"] = 777
        self.node.rows[0].update(status="settled", resolved_time=t+19, fee_msat=31, updated_index=1)
        with patch.object(time, "time_ns", return_value=(t + 20) * NS):
            self.w.poll(1)
            self.w.poll(1)
        final = next(x for x in self.req()["parts"] if x["status"] == "settled")
        self.assertEqual(final["attempt"], a)
        self.assertEqual(final["fee_msat"], 31)
        self.assertEqual(final["quote_msat"], 30)
        self.assertEqual(self.node.calls.count("listpeerchannels"), 3)
        self.req("pause", 1)
        self.assertFalse(self.w.attempt_samples)

    def test_missing_attempt_context_preserves_native_outcome(self):
        self.start()
        t = self.t
        self.node.top = 1
        self.node.rows = [part(t, "settled")]
        with patch.object(fields, "attempt_channels", side_effect=TimeoutError()):
            with patch.object(time, "time_ns", return_value=(t + 1) * NS):
                self.w.poll(1)
        self.node.chans[1]["fee_base_msat"] = 9999
        with patch.object(time, "time_ns", return_value=(t + 3) * NS):
            self.w.poll(1)
        f = self.req()["parts"][0]
        self.assertNotIn("attempt", f)
        self.assertEqual(f["fee_msat"], 30)

    def test_sample_order_alias_and_generation(self):
        t = 10 * NS
        f = fields.forward(part(10))
        a = fields.attempt_channels(self.node)
        for start, end in [(0, 12), (9, 10), (10, 11)]:
            self.assertIsNone(store.attempt_evidence(f, [
                (start*NS, start*NS, a), (end*NS, end*NS, a)]))
        for change in (dict(funding_txid="f"*64), dict(short_channel_id="1x1x1")):
            self.node.chans[1] = dict(ch(2), **change)
            b = fields.attempt_channels(self.node)
            result = store.attempt_evidence(f, [(t-1,t-1,a), (t+1,t+1,b)])
            if "short_channel_id" in change:
                self.assertIsNone(result)
            else:
                self.assertIn("incoming", result)
                self.assertNotIn("outgoing", result)

    def test_lifecycle(self):
        self.start()
        t = self.t
        cut = t + 96
        self.node.top = 1
        self.node.rows = [part(t)]
        with patch.object(time, "time_ns", return_value=cut * NS):
            self.w.poll(1)
            old = self.req()["parts"][0]
            self.assertEqual(old["status"], "offered")
        self.node.rows = [
            dict(part(t, "failed"), updated_index=1, resolved_time=cut + 28)
        ]
        with patch.object(time, "time_ns", return_value=(cut + 31) * NS):
            self.w.poll(1)
            self.w.poll(1)
        self.node.rows = [part(t)]
        self.w.poll(1)
        r = self.req(detail=1)["parts"]
        self.assertEqual(len(r), 1)
        x = r[0]
        self.assertEqual([h["status"] for h in x["history"]], ["offered", "failed"])
        self.assertEqual(x["id"], old["id"])
        self.assertEqual(int(x["resolution"]), (cut + 28) * NS)
        self.assertEqual(int(x["known"]), (cut + 31) * NS)
        self.assertIsNone(x["fee_msat"])
        self.assertEqual(x["in_id"], str(2**64 - 1))
        self.assertNotIn("PRIVATE", str(x))

    def test_boundary(self):
        self.start()
        self.node.top = 9
        self.node.rows = [
            part(1),
            part(2, "settled", 2),
            dict(part(self.t, "settled", 9), updated_index=8),
        ]
        self.w.poll(1)
        r = self.req()["parts"]
        self.assertEqual(len(r), 2)
        self.assertTrue(any(x["in_flight"] for x in r))
        self.node.rows = []
        with self.m.transaction() as db:
            db.execute(
                "update live_feeds set progress=? where name='forwards'",
                (json.dumps(dict(created=9, updated=9)),),
            )
        self.w.poll(1)
        self.assertTrue(self.req()["gaps"])
        self.node.top = 0
        with self.assertRaises(live.Reset):
            self.w.poll(1)

    def test_joins(self):
        self.start()
        n = self.t * NS
        with self.m.transaction() as db:

            def snap(dt):
                store.record(
                    db,
                    [fields.project_channel(x) for x in self.node.chans],
                    n + dt * NS - 1,
                    n + dt * NS,
                    "periodic",
                    None,
                    True,
                )

            snap(0)
            self.node.chans[0]["receivable_msat"] = 100
            self.node.chans[1]["fee_base_msat"] = 44
            self.node.chans[1]["peer_connected"] = False
            snap(60)
            f = fields.forward(part(self.t + 20))
            c = store.context(db, f)
            self.assertEqual(c["incoming"], dict(before=4000, after=100))
            self.assertEqual(c["pricing"]["base"], 1)
            self.assertNotIn("pricing", store.context(db, f | dict(out_msat=None)))
            self.node.chans[0]["funding_txid"] = "f" * 64
            snap(120)
            self.assertNotIn("before", store.context(db, f | dict(receipt=n + 90 * NS)))
            snap(360)
            self.assertEqual(
                store.context(db, f | dict(receipt=n + 230 * NS))["quality"], "stale"
            )
            store.gap(db, "policy", n + 5, "disconnect")
            self.assertNotIn("before", store.context(db, f))
        self.assertNotIn("PRIVATE", str(self.req()))

    def test_lnd(self):
        self.node.lnd = self.w.fork = True
        self.start()
        row = dict(
            timestamp_ns=str(self.t * NS + 9),
            chan_id_in="1",
            chan_id_out="2",
            fee_msat="0",
        )
        self.node.rows = [row, row]
        self.w.poll(1)
        self.w.poll(1)
        self.assertEqual(len(self.req()["parts"]), 2)
        x = dict(
            event_type="FORWARD",
            timestamp_ns=str(self.t * NS + 1),
            incoming_channel_id=1,
            outgoing_channel_id=2,
            incoming_htlc_id=1,
            outgoing_htlc_id=3,
        )
        self.w.connected(True)
        self.w.observe(x | dict(forward_event={}))
        self.w.observe(x | dict(forward_fail_event={"reason": "PRIVATE"}))
        self.w.flush(1)
        self.w.connected(False)
        self.w.flush(1)
        r = self.req()
        self.assertEqual(len(r["parts"]), 3)
        self.assertTrue(r["gaps"])
        self.assertNotIn("PRIVATE", str(r))
        self.assertEqual(
            fields.project_channel(
                dict(local_balance="2", local_constraints=dict(chan_reserve_sat="1")),
                True,
            )["outbound"],
            1000,
        )

    def test_controls(self):
        self.assertEqual(self.req()["mode"], "disabled")
        for bad in [dict(node="wrong"), dict(_v1=True)]:
            with self.assertRaises(ValueError):
                self.req(**bad)
        self.assertFalse(self.m.path.exists())
        self.assertNotIn("live_observations", str(operator_api.catalog()))
        self.start()
        with self.assertRaises(ValueError):
            self.req("start", 0)
        self.assertFalse(self.m.active)
        self.req("pause", 1)
        at = time.time()
        with patch.object(self.w, "loop", return_value=None):
            self.req("resume", 2)
        self.node.rows = [part(at, "settled")]
        self.node.top = 1
        self.w.poll(2)
        self.assertFalse(self.req()["parts"])
        self.assertEqual(self.req()["gaps"][0]["reason"], "paused")
        with patch.object(live, "HEADROOM", 2**62):
            with self.assertRaises(observations.Storage):
                self.w.poll(2)
        self.assertFalse(set(self.node.calls) - {"listforwards", "wait", "listpeerchannels"})

    def test_atomic(self):
        self.start()
        self.node.top = 1
        self.node.rows = [part(self.t)]
        with patch.object(store, "success", side_effect=sqlite3.OperationalError()):
            with self.assertRaises(sqlite3.Error):
                self.w.poll(1)
        self.assertFalse(self.req()["parts"])
        self.w.poll(1)
        self.w.close()
        with patch.object(live.Live, "loop", return_value=None):
            self.w = live.Live(self.m, lambda cfg: self.node)
        self.addCleanup(self.w.close)
        self.w.poll(2)
        self.assertEqual(len(self.req()["parts"]), 1)

    def test_independent(self):
        self.assertEqual(
            fields.stamp(Decimal("1798394012.123456789")), 1798394012123456789
        )
        calls = []
        manager_obj = manager.Manager(
            self.home, lambda method, **kw: calls.append(method), None, [], None
        )
        manager_obj.save = lambda *a, **kw: None
        for i in range(3):
            if i == 1:
                self.start()
            if i == 2:
                self.w.trigger = lambda *_: 1 / 0
            manager_obj.submit(dict(created=time.time()), "setchannel", id="fixture")
        self.assertEqual(calls, ["setchannel"] * 3)

    def test_locked_corrupt(self):
        self.start()
        with sqlite3.connect(self.m.path) as db:
            db.execute("begin immediate")
            with self.assertRaises(sqlite3.OperationalError):
                self.w.poll(1)
            db.rollback()
        self.w.poll(1)
        self.assertEqual(self.req()["mode"], "running")
        with self.m.transaction() as db:
            db.execute("update live_state set version=7")
        self.assertEqual(self.req()["mode"], "unavailable")
        self.assertEqual(self.m.status()["status"], "disabled")

    def test_activation_resume_and_verification(self):
        self.start()
        self.m.begin("start", 0)
        live.notify(
            self.home,
            "verified",
            "b" * 64,
            dict(fee_base_msat=2, fee_proportional_millionths=10),
        )
        self.w.flush(1)
        self.assertEqual(self.req()["verified"][0]["base"], 2)
        self.req("pause", 1)
        self.assertTrue(self.m.active)
        self.assertEqual(self.req()["mode"], "paused")

    def test_fixed_history_pages(self):
        self.node.lnd = self.w.fork = True
        self.start()
        row = dict(
            timestamp_ns=str(self.t * NS + 9),
            chan_id_in="1",
            chan_id_out="2",
            fee_msat="0",
        )
        calls = []

        def read(k, q=None):
            if k == "/v1/channels":
                return {}
            calls.append(q)
            return dict(
                forwarding_events=[row] * (250 if not q["index_offset"] else 2),
                last_offset_index=250,
            )

        self.node.read = read
        self.assertTrue(self.w.poll(1))
        self.w.poll(1)
        self.w.poll(1)
        self.w.poll(1)
        self.assertEqual(calls[0]["end_time"], calls[1]["end_time"])
        self.assertEqual(self.req()["feeds"][0]["count"], 252)
