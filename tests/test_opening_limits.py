"""Offline channel admission tests. No network or wallet calls."""
import sqlite3
import unittest
from unittest.mock import patch
import test_control
from manager import opening_minimums, plan


class OpeningLimits(unittest.TestCase):
    def setUp(self):
        fixture = test_control.Commands()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.s = fixture.s
        self.now = 1800000000
        self.job = dict(kind="open",node="Z",status="failed",started=self.now,
                        offered=["A","B"],method="multifundchannel",
                        rejections=[dict(peer="A",minimum_sat=600000,usable=True)])
        clock = patch("manager.time.time",return_value=self.now)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def test_expiry_and_attribution(self):
        self.assertFalse(opening_minimums([self.job],"other"))
        ambiguous = dict(self.job,rejections=[dict(peer=None,minimum_sat=800000)])
        self.assertFalse(opening_minimums([ambiguous],"Z"))
        single = dict(ambiguous,method="fundchannel",offered=["A"])
        self.assertEqual(opening_minimums([single,self.job],"Z")["A"]["minimum_sat"],800000)
        self.clock.return_value += 604799
        self.assertTrue(opening_minimums([self.job],"Z")["A"]["usable"])
        self.clock.return_value += 1
        self.assertFalse(opening_minimums([self.job],"Z"))

    def test_coin_units_and_saved_rejections(self):
        from native import rejection
        prefix = "They sent ERROR channel [redacted]: chan size of 0.00300000 BTC is below min chan size of "
        for unit, expected in (("0.10000000 BTC",10000000),("0.01000000 BTC",1000000),
                               ("1 BTC",100000000),("0.01000001 XBT",1000001)):
            reason = prefix + unit
            self.assertEqual(rejection(dict(message=reason))["minimum_sat"],expected)
            old = dict(peer="A", reason=reason, at=self.now-3600)
            job = dict(self.job,rejections=[old],plan=dict(legs=[dict(peer="A")]))
            self.assertEqual(opening_minimums([job],"Z")["A"],
                             dict(minimum_sat=expected,usable=False,expires=self.now-3600+604800))
            self.assertEqual(self.fixture.m.summary(job)["rejections"][0]["minimum_sat"],expected)
            self.assertNotIn("minimum_sat", old)
            with self.assertRaisesRegex(ValueError,"remembered"):
                plan(self.s,self.fixture.args,[job])
        for bad in ("0.001000001 BTC","0 BTC","1 BTC/kw","-1 BTC","1e-2 BTC","21000001 BTC","1 mBTC"):
            self.assertNotIn("minimum_sat",rejection(dict(message=prefix+bad)))

    def test_review(self):
        args=self.fixture.args
        with self.assertRaisesRegex(ValueError,"remembered"):
            plan(self.s,args,[self.job])
        with self.assertRaisesRegex(ValueError,"override"):
            plan(self.s,dict(args,override_minimum=1),[self.job])
        self.assertEqual(plan(self.s,dict(args,override_minimum=True),[self.job])["total_sat"],500000)
        args["legs"][0]["sat"]=600000
        self.assertEqual(plan(self.s,args,[self.job])["total_sat"],600000)
        self.s.excluded.add("A")
        with self.assertRaisesRegex(ValueError,"protected"):
            plan(self.s,dict(args,override_minimum=True),[self.job])

    def test_native_single_then_filtered_batch(self):
        f=self.fixture
        def rpc(method,**kwargs):
            if method=="listpeers":
                return dict(peers=[dict(id=k,connected=True) for k in ("A","B")])
            if method=="listpeerchannels":
                return dict(channels=[])
            self.assertEqual(method,"fundchannel")
            f.sent.append(kwargs["id"])
            if kwargs["id"]=="B":
                raise TimeoutError()
            error=ValueError("minimum channel size 600000sat")
            error.stage="fundchannel_start"
            error.rejection=dict(minimum_sat=600000,usable=False)
            raise error
        f.m.rpc=rpc
        result=f.m.handle(dict(action="execute",id=f.review()))
        self.assertEqual(result["status"],"failed")
        self.assertEqual(f.m.handle(dict(action="view"))["opening_minimums"]["A"]["minimum_sat"],600000)
        with self.assertRaisesRegex(ValueError,"remembered"):
            f.review()
        f.batch()
        self.s.peers["B"]["online"]=True
        self.s.connected.add("B")
        review=f.m.handle(dict(action="review",args=f.args))
        self.assertEqual(review["plan"]["below_minimum"][0]["peer"],"A")
        self.assertEqual(review["plan"]["total_sat"],100000)
        f.m.handle(dict(action="execute",id=review["id"]))
        self.assertEqual(f.sent,["A","B"])

    def refused_open(self, blocked=False):
        f = self.fixture
        self.channels = [dict(peer_id="B", state="DUALOPEND_AWAITING_LOCKIN", inflight=[{}]),
                         dict(peer_id="A", state="CHANNELD_NORMAL", inflight=[{}] if blocked else [])]
        reason = ("Not opening because if they used the same setting as us channel capacity with funding "
                  "500000sat, reserves 5000sat/5000sat, channel capacity is 489000sat, which is below 600000sat")

        def rpc(method, **kwargs):
            if method == "listpeerchannels":
                return dict(channels=self.channels)
            if method != "fundchannel":
                return f.rpc(method, **kwargs)
            f.sent.append(kwargs["id"])
            error = ValueError("CLN fundchannel (-1) · destination 1 · fundchannel_start · below minimum")
            error.stage, error.leg = "fundchannel_start", 1
            error.rejection = dict(reason=reason, minimum_sat=600000, usable=True)
            raise error

        f.m.rpc = rpc
        self.job_id = f.review()
        f.m.handle(dict(action="execute", id=self.job_id))
        self.db = sqlite3.connect(f.m.home / "control.sqlite")
        self.addCleanup(self.db.close)
        f.m.db = self.db
        return self.read_job()

    def read_job(self):
        import json
        return json.loads(self.db.execute("SELECT body FROM jobs WHERE id=?", (self.job_id,)).fetchone()[0])

    def test_unrelated_lockin_and_normal_parallel_channel(self):
        job = self.refused_open()
        self.assertEqual(job["status"], "failed")
        self.assertIn("local CLN minimum", job["message"])
        self.assertFalse(opening_minimums([job], "Z"))
        self.assertEqual(self.fixture.sent, ["A"])

    def test_legacy_recovery_on_refresh_without_resubmission(self):
        job = self.refused_open(blocked=True)
        self.assertEqual(job["status"], "pending")
        job.pop("refusal_stage")
        self.fixture.m.save(job)
        self.channels[1]["inflight"] = []
        for _ in range(2):
            self.fixture.m.handle(dict(action="view"))
        self.assertEqual(self.read_job()["status"], "failed")
        self.assertEqual(self.fixture.sent, ["A"])

    def test_conflicting_or_ambiguous_evidence_stays_pending(self):
        job = self.refused_open(blocked=True)
        m = self.fixture.m
        self.channels[1]["inflight"] = []
        for change in (dict(reserved=True), dict(status="unconfirmed"), dict(amount_msat=1)):
            with patch.dict(self.s.wallet["in:0"], change):
                m.reconcile(job, self.s)
                self.assertEqual(job["status"], "pending")
        with patch.dict(self.s.txs, {"other": dict(inputs=[dict(txid="in", index=0)])}):
            m.recover_refusal(job, self.s)
            self.assertEqual(job["status"], "pending")
        with patch.dict(self.s.caps, lnd=True):
            m.reconcile(job, self.s)
            self.assertEqual(job["status"], "pending")
        job.pop("refusal_stage")
        for change in (dict(message="Connection or reply incomplete"), dict(rejections=[]),
                       dict(method="multifundchannel"), dict(txid="unknown"),
                       dict(message=job["message"].replace("fundchannel_start", "fundchannel_complete"))):
            candidate = dict(job, **change)
            m.reconcile(candidate, self.s)
            self.assertEqual(candidate["status"], "pending")
        self.assertEqual(self.fixture.sent, ["A"])

    def test_server_rechecks_persisted_stage_without_browser(self):
        from manager import monitor_rebalance
        job = self.refused_open(blocked=True)
        self.assertEqual(job["refusal_stage"], "fundchannel_start")
        self.channels[1]["inflight"] = []
        m = self.fixture.m
        monitor_rebalance(m.home, self.s.owner, lambda: m)
        self.assertEqual(self.read_job()["status"], "failed")
        self.assertEqual(self.fixture.sent, ["A"])
