"""Private OBS-06.1 regression fixtures. All nodes and stores are disposable."""

from itertools import permutations
import time, sqlite3, unittest, json
from unittest.mock import patch
import test_market, test_live, live, live_store as ls, market_store as ms, refill, decision_store as ds
from live_store import NS


class Coverage(unittest.TestCase):
    setUp = test_live.Tests.setUp
    start = test_live.Tests.start
    req = test_live.Tests.req
    setup_profile = test_market.Profile.setup_profile

    def enable(self):
        self.setup_profile()
        d = self.w.decisions
        with patch.object(d, "launch"):
            d.change("enable", 0)
        return d

    def test_packed_dispatch_without_search_tree(self):
        d = self.enable()
        t = time.time_ns() + 60 * NS
        with self.m.transaction() as db:
            test_market.seed(db, d.scope, t)
            job = json.loads(db.execute("select body from decisions where kind='job'").fetchone()[0])
            job["attempt"] = 1
            job["part"].update(amount=150000000, fee=7000)
            sent = dict(job, result="prepared", reason="dispatch requested", method="sendpay", at=t-NS)
            _, values = ds.pack_jobs(db, None, [json.dumps(sent), json.dumps(job)])
            db.execute("update decisions set kind='job',body=? where kind='shift'", (values[0],))
            db.execute("update decisions set body=? where at=?", (values[1],t))
            self.assertEqual(refill.report(db,d.scope,t+10*NS)["estimate"]["side"], "sending")
            for bad in (dict(receipt="wrong"),dict(attempt=2),dict(method="invoice")):
                db.execute("update decisions set body=? where at=?", (json.dumps(dict(sent,**bad)),t-NS))
                self.assertEqual(refill.report(db,d.scope,t+10*NS)["estimate"], "unknown")

    def test_loss_intersection(self):
        d = self.enable()
        t = time.time_ns() + 60 * NS
        d.loss("queue full")
        d.flush()
        with self.m.transaction() as db:
            test_market.seed(db, d.scope, t)
            self.assertEqual(refill.report(db, d.scope, t + 10 * NS)["estimate"]["side"], "sending")
        for i in range(d.queue.maxsize + d.queue.reserved + 1):
            d.put(dict(kind="job", run="test", at=t))
        self.assertEqual(d.lost, 1)
        with patch.object(time, "time_ns", return_value=t + NS):
            d.flush()
        with self.m.transaction(False) as db:
            self.assertEqual(
                refill.report(db, d.scope, t + 10 * NS)["stop"], "decision coverage uncertain"
            )
            self.assertEqual(db.execute("select lost from decision_state").fetchone()[0], 2)

    def test_legacy_restart_and_pause(self):
        d = self.enable()
        with self.m.transaction() as db:
            db.execute("update decision_state set lost=8")
        d = ds.Collector(self.w)
        with patch.object(d, "launch"):
            d.attach()
        d.flush()
        self.req("pause", 1)
        with patch.object(self.w, "loop"):
            self.req("resume", 2)
        d.flush()
        t = time.time_ns() + 60 * NS
        with self.m.transaction() as db:
            test_market.seed(db, d.scope, t)
            self.assertEqual(db.execute("select lost from decision_state").fetchone()[0], 9)
            self.assertEqual(db.execute("select start from decision_gaps").fetchone()[0], 0)
            self.assertEqual(refill.report(db, d.scope, t + 10 * NS)["estimate"]["at"], t + 3 * NS)
            db.execute("update live_gaps set stop=? where reason='paused'", (t,))
            self.assertEqual(refill.report(db, d.scope, t + 10 * NS)["stop"], "monitor gap")

    def test_no_completed_page(self):
        d = self.enable()
        t = time.time_ns() + 60 * NS
        with self.m.transaction() as db:
            test_market.seed(db, d.scope, t)
            db.execute("delete from forward_checks")
            db.execute("update live_feeds set ok=null")
            partial = dict(created=250, created_high=800, updated=250, updated_high=655)
            ls.success(db, "forwards", t + 6 * NS, partial, True, "catching up")
            self.assertEqual(refill.report(db, d.scope, t + 6 * NS)["estimate"], "unknown")
            ls.success(db, "forwards", t + 7 * NS, dict(partial, created=800, updated=655))
            self.assertEqual(refill.report(db, d.scope, t + 7 * NS)["estimate"]["at"], t + 3 * NS)
            self.assertEqual(refill.report(db, d.scope, t + 6 * NS)["estimate"], "unknown")

    def test_completed_before_tail(self):
        d = self.enable()
        t = time.time_ns() + 10 * NS
        with self.m.transaction() as db:
            test_market.seed(db, d.scope, t)
            db.execute("delete from forward_checks")
            db.execute("update live_feeds set ok=null")
            full = dict(created=2, created_high=2, updated=2, updated_high=2)
            ls.success(db, "forwards", t + 2 * NS + 1, full)
            for i, changes in enumerate(
                [
                    dict(created_high=5),
                    dict(updated_high=5),
                    dict(offered_start=5),
                    dict(reset=True),
                    dict(offset=250),
                    dict(through=1),
                    dict(uncertain="unavailable"),
                ],
                3,
            ):
                ls.success(db, "forwards", t + i * NS, dict(full, **changes))
                self.assertEqual(refill.report(db, d.scope, t + i * NS)["cutoff"], t + 2 * NS + 1)
            ls.success(
                db, "forwards", t + 10 * NS, dict(created=5, created_high=5, updated=5, updated_high=5)
            )
            self.assertEqual(refill.report(db, d.scope, t + 10 * NS)["estimate"]["at"], t + 3 * NS)
            self.assertEqual(refill.report(db, d.scope, t + 6 * NS)["cutoff"], t + 2 * NS + 1)

    def test_real_pages(self):
        d = self.enable()
        t = self.t
        self.node.rows = [
            dict(test_live.part(t, "settled", i), updated_index=i, resolved_time=t + 1)
            for i in range(1, 270)
        ]
        self.node.top = 269
        self.assertTrue(self.w.poll(1))
        with self.m.transaction(False) as db:
            self.assertTrue(db.execute("select 1 from live_parts where ref='c:269'").fetchone())
            self.assertFalse(db.execute("select * from forward_checks").fetchone())
        self.assertFalse(self.w.poll(1))
        self.node.top = 275
        self.w.poll(1)
        with self.m.transaction(False) as db:
            self.assertEqual(db.execute("select count(*) from forward_checks").fetchone()[0], 1)
            self.assertTrue(db.execute("select 1 from live_gaps where feed='forwards'").fetchone())
        self.node.top = 280
        self.node.rows = [
            dict(test_live.part(t, "settled", 280), updated_index=280, resolved_time=t + 1)
        ]
        self.w.poll(1)
        with self.m.transaction(False) as db:
            self.assertEqual(db.execute("select count(*) from forward_checks").fetchone()[0], 2)
        self.node.top = 1
        self.assertRaises(live.Reset, self.w.poll, 1)

    def test_input_mirrors(self):
        d = self.enable()
        a, b = "a" * 64, "b" * 64
        row = dict(
            created_index=1,
            timestamp=time.time(),
            utxo=a + ":0",
            spending_txid=b,
            primary_tag="withdrawal",
            extra_tags=[],
            output_msat=1000000,
            blockheight=1,
        )
        tx = dict(
            hash=b, inputs=[dict(txid=a, index=0)], outputs=[dict(amount_msat=900000)], blockheight=1
        )
        rows = []
        self.node.read = lambda *a: dict(chainmoves=rows, transactions=[tx])
        self.a.poll("transactions")

        def gross():
            d.poll("chainmoves")
            return d.request(
                dict(
                    action="decision_history",
                    operation="page",
                    filter="all",
                    amount=1,
                    before=0,
                    node=test_live.PIN,
                )
            )["costs"]

        rows[:] = [row, dict(row, created_index=2)]
        self.assertEqual(gross()["totals"]["gross"], 100000)
        for other in (dict(row, output_msat=1100000), dict(row, extra_tags=["foreign"])):
            for left, right in permutations([row, other]):
                with self.m.transaction() as db:
                    db.execute("delete from own_activity")
                    db.execute("delete from decision_feeds")
                rows[:] = [left, dict(right, created_index=2)]
                result = gross()
                self.assertEqual(result["totals"]["gross"], 0)
                self.assertEqual(sum(result["days"].values()), 0)
                self.assertIn("conflicting", result["chain"]["recent"][0]["reason"])

    def test_revision_and_shared(self):
        with sqlite3.connect(":memory:") as db:
            db.row_factory = sqlite3.Row
            ms.migrate(db, "s")
            tx = dict(inputs=[1, 2], outputs=9000, height=0)
            rows = [
                dict(
                    src="chainmoves",
                    point=i,
                    spent=True,
                    account=i,
                    tx="t",
                    opener=True,
                    value=5000,
                    at=NS,
                )
                for i in [1, 2]
            ]
            for sec, outputs in [(1, 9000), (2, 9000), (3, 8000), (4, 9000)]:
                ms.record(
                    db,
                    "transactions",
                    sec * NS,
                    300,
                    {"t": dict(tx, outputs=outputs, height=int(sec > 1))},
                )
            for sec in range(1, 5):
                data = ms.reconstruct(db, "transactions", sec * NS)[0]
                for perm in permutations(rows + [rows[0]]):
                    summary = ms.chain(perm, data)
                    self.assertEqual(summary["totals"]["gross"], 1000 if sec == 2 else 0)
                    if sec > 2:
                        self.assertEqual(summary["totals"]["ambiguous"], 1)

    def test_wallet_permutations(self):
        w = dict(src="wallet", tx="new", inputs=[1], owned=True, fee=7, at=NS, status="settled")
        rows = [w, w, dict(w, tx="old", status="provisional"), dict(w, tx="rev", status="reversed")]
        before = ms.chain(rows, {})
        for perm in permutations(rows):
            self.assertEqual(ms.chain(perm, {}), before)
        for extra in [dict(owned=False), dict(fee=8), dict(status="reversed"), dict(inputs=[2])]:
            for perm in permutations([w, dict(w, **extra)]):
                self.assertEqual(ms.chain(perm, {})["totals"]["gross"], 0)

    def test_duration_recovery(self):
        for issue in ("denied", "partial", "visibility gap", "paused", "unavailable", "stale", None):
            with sqlite3.connect(":memory:") as db:
                db.row_factory = sqlite3.Row
                ms.migrate(db, "s")

                def sample(t, state):
                    ms.record(db, "peers", t * NS, 60, {"A": dict(online=state)})

                sample(1, True)
                if issue == "partial":
                    ms.record(db, "peers", 61 * NS, 60, {}, complete=False)
                elif issue:
                    ms.record(db, "peers", 61 * NS, 60, issue=issue)
                else:
                    sample(61, True)
                sample(121, True)
                ms.expire(db, ms.WINDOW + 122 * NS)
                self.assertEqual(
                    ms.reconstruct(db, "peers", 122 * NS)[0]["A"]["since"], (121 if issue else 1) * NS
                )
                sample(181, False)
                self.assertEqual(
                    ms.reliability(db, 181 * NS)["events"][0]["durationNs"], (60 if issue else 180) * NS
                )
                sample(400, False)
                sample(460, True)
                self.assertEqual(ms.reliability(db, 460 * NS)["events"][0]["durationNs"], 60 * NS)
