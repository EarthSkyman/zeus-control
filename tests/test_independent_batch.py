"""Simulated funding receipts and unrelated splice-ins. No native writes."""
import unittest
import test_control
import manager


class IndependentBatch(unittest.TestCase):
    def setUp(self):
        f = self.f = test_control.Commands()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.m.handle(dict(action="execute", id=f.review()))
        f.sent.clear()
        a,b = f.batch_fixture()
        a["peer"] = "C"
        f.evidence()
        s = f.s
        s.wallet = {"tx:1":dict(s.wallet["in:0"], amount_msat=499850000)}
        s.channels["channel"].update(state="CHANNELD_AWAITING_LOCKIN", confirmed=True, online=False,
                                     id="channel", usable=False, inflight=False)
        s.public=lambda *_: dict(channels=[dict(c) for c in s.channels.values()])
        self.a, self.b = a,b

    def test_only_batch_in(self):
        f=self.f
        with self.assertRaises(ValueError):
            f.review()
        f.mode_off()
        view=f.m.handle(dict(action="view"))
        self.assertTrue(view["independentBatch"])
        a,b,waiting=view["channels"]
        self.assertTrue(a["splice_block"])
        self.assertIsNone(a["batch_in_block"])
        self.assertTrue(waiting["batch_in_block"])
        for args in (dict(f.args,direction="out"),dict(kind="splice",direction="in",sat=1000,id=a["id"]),
                     dict(f.args,partial=True,adaptive=True,fallback=True)):
            with self.assertRaises(ValueError):
                f.m.handle(dict(action="review",args=args))
        f.args.update(partial=True, ids=f.args["ids"]+["channel"])
        review=f.m.handle(dict(action="review",args=f.args))
        self.assertEqual(review["plan"]["ids"],[a["id"],b["id"]])
        self.assertEqual(review["plan"]["omitted"][0]["id"],"channel")
        f.m.handle(dict(action="execute",id=review["id"]))
        self.assertEqual(f.sent[0][0],"wallet_batch")
        self.assertEqual(f.sent[0][1]["ids"],[a["id"],b["id"]])

    def test_recheck(self):
        f=self.f
        f.mode_off()
        cmd=dict(action="execute", id=f.review())
        f.s.txs["tx"]["blockheight"]=0
        with self.assertRaises(ValueError):
            f.m.handle(cmd)
        f.s.txs["tx"]["blockheight"]=5
        f.s.wallet["tx:1"]["reserved"]=True
        with self.assertRaises(ValueError):
            f.m.handle(cmd)
        self.assertFalse(f.sent)

    def test_overlap_or_only_one_remaining(self):
        f=self.f
        f.mode_off()
        self.a["peer"]="A"
        for partial in (True,False):
            with self.assertRaises(ValueError):
                f.m.handle(dict(action="review",args=dict(f.args,partial=partial)))
        self.assertFalse(f.sent)

    @unittest.skipUnless(hasattr(manager,"TICK"),"Multi-group scheduler only")
    def test_queue_with_verified_opening(self):
        f=self.f
        f.mode_off()
        f.m.sync=lambda _: True
        for i in range(2,13):
            key=f"{i:064x}"
            f.s.channels[key]=dict(self.b,id=key,output=f"old:{i}",peer=str(i),scid=f"2x1x{i}")
            f.args["ids"].append(key)
        f.args.update(partial=True,sat=10000)
        def submit(method,**params):
            self.assertEqual(method,"wallet_batch")
            f.sent.append(params["ids"])
            return dict(txid=str(len(f.sent))*64)
        f.m.rpc=submit
        f.m.handle(dict(action="execute",id=f.review(),groups=[7,6]))
        coins=f.s.coins
        f.confirm_first()
        f.s.coins={**coins,**f.s.wallet}
        tx=f.s.txs["1"*64]
        tx["inputs"][-1]=dict(txid="tx",index=1)
        tx["outputs"][-1]["amount_msat"]=429650000
        next(iter(f.s.wallet.values()))["amount_msat"]=429650000
        f.m.handle(dict(action=manager.TICK))
        self.assertEqual(f.sent,[f.args["ids"][:7],f.args["ids"][7:]])
