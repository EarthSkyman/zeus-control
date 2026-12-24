"""Simulated funding only. No daemon or network required."""
import unittest
from unittest.mock import patch

import manager
import native
import test_control
import test_lnd


class DualFunding(unittest.TestCase):
    def setUp(self):
        f = test_control.Commands()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f, self.s = f, f.s
        self.s.info["blockheight"] = 10
        self.s.moves = []
        self.s.caps["dual_fund"] = True

    def test_capabilities(self):
        commands = ["fundchannel id amount announce feerate minconf utxos",
                    "multifundchannel destinations minchannels feerate utxos minconf"]
        def rpc(method, **params):
            if method == "help":
                return dict(help=[dict(command=k) for k in commands])
            return dict(configs={"experimental-dual-fund":dict(set=enabled)})
        for enabled in (False, True):
            caps = native.capabilities(rpc)
            self.assertTrue(caps["fund"] and caps["batch"])
            self.assertIs(caps["dual_fund"], enabled)
        commands.pop()
        self.assertFalse(native.capabilities(rpc)["batch"])

    def test_review_pins_mode_and_inputs(self):
        f = self.f
        cmd = dict(action="execute", id=f.review())
        with patch.dict(self.s.caps, dual_fund=False), self.assertRaises(ValueError):
            f.m.handle(cmd)
        with patch.object(self.s,"moves",None), self.assertRaises(ValueError):
            f.review()
        self.assertFalse(f.sent)
        self.assertEqual(f.m.handle(cmd)["status"], "pending")
        self.assertEqual(f.sent[0]["utxos"], ["in:0"])
        self.assertNotIn("request_amt", f.sent[0])
        f.evidence()
        self.assertEqual(f.m.handle(dict(action="view"))["history"][0]["status"], "settled")

    def joint(self, batch=False):
        f, s = self.f, self.s
        if batch:
            f.batch()
            s.peers["B"]["online"] = True
        p = manager.plan(s, f.args)
        f.evidence()
        t = s.txs["tx"]
        t["inputs"].append(dict(txid="foreign",index=3))
        t["outputs"][0]["amount_msat"] = 700000000
        t["outputs"].append(dict(index=2,amount_msat=85000000))
        change = 399850000 if batch else 499850000
        t["outputs"][1]["amount_msat"] = s.coins["tx:1"]["amount_msat"] = change
        s.moves.extend([
            dict(primary_tag="withdrawal",utxo="in:0",spending_txid="tx",account_id="wallet",
                 blockheight=5,output_msat=1000000000,debit_msat=1000000000,credit_msat=0),
            dict(primary_tag="deposit",utxo="tx:1",account_id="wallet",
                 blockheight=5,output_msat=change,credit_msat=change,debit_msat=0)])
        def leg(peer, index, local, remote):
            ref = "tx:"+str(index)
            s.channels[peer] = dict(id=peer,peer=peer,state="CHANNELD_NORMAL",output=ref,
                origin="Shared" if remote else "local",opener="local",private=False,
                pushed=0,local_funds=local,remote_funds=remote,capacity=local+remote)
            s.moves.append(dict(primary_tag="channel_open",extra_tags=["opener"],account_id=peer,
                peer_id=peer,utxo=ref,blockheight=5,credit_msat=local,debit_msat=0,output_msat=local+remote))
        s.channels.clear()
        leg("A",0,500000000,200000000)
        if batch:
            t["outputs"].append(dict(index=3, amount_msat=100000000))
            leg("B",3,100000000,0)
        return p

    def test_mixed_and_single(self):
        for batch in (False, True):
            self.s.moves.clear()
            p = self.joint(batch)
            r = manager.receipt(self.s,p,"tx")
            self.assertTrue(r["settled"])
            self.assertEqual(r["funded_sat"],600000 if batch else 500000)
            self.assertEqual(r["peer_funded_sat"],200000)
            self.assertEqual(r["fee"],150000)
            self.assertEqual(r["change"],399850000 if batch else 499850000)
            self.assertIsNone(manager.receipt(self.s,dict(p,dual_fund=False),"tx"))

    def test_proof_failures(self):
        p = self.joint(True)
        s = self.s
        for obj,key,value in [(s.channels["A"],"local_funds",499000000),
                (s.channels["A"],"private",True),(s.channels["A"],"pushed",1),
                (s.channels["B"],"opener","remote"),(s.channels["B"],"lease",True),
                (s.moves[2],"peer_id","B"),(s.moves[2],"credit_msat",0),
                (s.moves[0],"debit_msat",0),(s.moves[1],"blockheight",6),
                (s.txs["tx"],"blockheight",0),(s.coins,"foreign:3",dict(amount_msat=1000)),
                (s.coins,"tx:2",dict(amount_msat=85000000))]:
            with patch.dict(obj,{key:value}):
                self.assertIsNone(manager.receipt(s,p,"tx"),key)
        with patch.dict(s.caps, lnd=True):
            self.assertIsNone(manager.receipt(s,p,"tx"))
        with patch.dict(p,fee=0), patch.dict(s.moves[1],output_msat=390000000,credit_msat=390000000), \
                patch.dict(s.coins["tx:1"],amount_msat=390000000), \
                patch.dict(s.txs["tx"]["outputs"][1],amount_msat=390000000):
            self.assertIsNone(manager.receipt(s,p,"tx"))
        self.assertIsNone(manager.receipt(s,p,"wrong"))
        self.assertIsNone(manager.receipt(s,p,"tx",accepted=["B"]))
        s.moves.pop()
        self.assertIsNone(manager.receipt(s,p,"tx"))

    def test_partial_lost_reply_and_lockin(self):
        f = self.f
        f.batch()
        def fake(method, **params):
            if method == "multifundchannel":
                f.sent.append(params)
                raise TimeoutError
            return f.rpc(method, **params)
        f.m.rpc = fake
        cmd = dict(action="execute",id=f.review())
        self.assertEqual(f.m.handle(cmd)["status"],"pending")
        self.assertEqual(f.sent[0]["destinations"],[dict(id="A",amount=500000,announce=True)])
        self.s.peers["B"]["online"] = True
        self.joint()
        self.s.channels["A"]["state"]="DUALOPEND_AWAITING_LOCKIN"
        self.assertEqual(f.m.handle(dict(action="view"))["history"][0]["waiting"],1)
        self.s.channels["A"]["state"]="CHANNELD_NORMAL"
        r = f.m.handle(dict(action="view"))["history"][0]
        self.assertEqual((r["status"],r["peer_funded_sat"],r["fee"]),("partial",200000,150000))
        with self.assertRaises(ValueError):
            f.m.handle(cmd)
        self.assertEqual(len(f.sent),1)


class LndIsolation(unittest.TestCase):
    def test_lnd_single_and_batch(self):
        f = test_lnd.LightningFork()
        f.setUp()
        self.addCleanup(f.doCleanups)
        s = f.m.snapshot()
        for peers in ([test_lnd.B], [test_lnd.B,test_lnd.C]):
            legs = [dict(peer=k,sat=100000) for k in peers]
            p = manager.plan(s,dict(kind="open",legs=legs))
            self.assertNotIn("dual_fund",p)
            self.assertEqual(p["total_sat"],100000*len(peers))
            self.assertEqual(list(p["inputs"]),["9"*64+":0"])
        with patch.object(f.x,"call",return_value=dict(funding_txid_str=test_lnd.TX)) as api:
            f.x.guarded("fundchannel",dict(id=test_lnd.B,amount=100000,
                utxos=list(p["inputs"]),feerate="500perkw"),lambda:None)
            body = api.call_args.args[1]
            self.assertEqual(body["outpoints"],[dict(txid_str="9"*64,output_index=0)])
            self.assertEqual(body["local_funding_amount"],"100000")
        self.assertEqual(f.x.sent,[])
