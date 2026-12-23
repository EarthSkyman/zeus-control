"""Offline channel admission tests. No network or wallet calls."""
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
