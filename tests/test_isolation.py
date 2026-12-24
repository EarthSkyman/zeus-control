"""Offline regression checks for independent work during an expired circular payment."""
import json
import sqlite3
import time
import unittest

import economics
import test_control
import test_lockin_schedule


class Isolation(unittest.TestCase):
    def setUp(self):
        f = test_control.Commands()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.m, self.s = f.m, f.s
        self.s.channels = dict(x=dict(peer="X", scid="x1", confirmed=True, state="CHANNELD_NORMAL"),
                               y=dict(peer="Y", scid="y1"), sibling=dict(peer="X"))
        h = "a"*64
        a = dict(cycle=1, pair=0, result="prepared", source="x", dest="y", label="label", hash=h,
                 amount=1000, fee=1, route=[dict(id="X", channel="x1"),dict(id="Z", channel="y1")])
        self.j = dict(node="Z", status="pending", kind="balance", phase="submitted",
                      method="sendpay", label="label", current=0, hash=h, attempts=[a])
        self.inv = dict(payment_hash=h, status="expired", amount_msat=1000)
        self.pay = dict(created_at=123,payment_hash=h, status="pending", destination="Z", amount_msat=1000, amount_sent_msat=1001)
        self.out = dict(expiry=999,payment_hash=h, direction="out", state="SENT_ADD_COMMIT", amount_msat=1001)
        self.link = dict(channel_id="x", peer_id="X", short_channel_id="x1", state="CHANNELD_NORMAL", htlcs=[self.out])
        self.m.rpc = lambda method, **kw: {"listpeerchannels":dict(channels=[self.link]),
            "listinvoices":dict(invoices=[self.inv]), "listsendpays":dict(payments=[self.pay])}[method]

    def test_exact_evidence(self):
        self.assertTrue(self.m.isolated(self.j,self.s))
        self.assertEqual(self.s.excluded, {"x","x1","X"})
        self.assertTrue(self.s.channels["sibling"]["quarantined"])
        self.assertFalse(self.s.channels["y"].get("quarantined"))
        self.assertEqual(self.j["status"],"pending")

    def test_incomplete_or_changed_evidence(self):
        for obj,key,value in [(self.inv,"status","unpaid"),(self.pay,"destination","wrong"),
                              (self.out,"amount_msat",1000),(self.out,"state","OTHER"),
                              (self.link,"htlcs",[self.out,self.out]),(self.j,"node","wrong"),
                              (self.j,"phase","dispatching"),(self.j,"kind","splice")]:
            original=obj[key]
            obj[key]=value
            self.assertFalse(self.m.isolated(self.j,self.s))
            obj[key]=original
        self.s.caps["lnd"]=True
        self.assertFalse(self.m.isolated(self.j,self.s))
        self.assertFalse(self.s.excluded)

    def test_limits(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript("CREATE TABLE jobs(body);CREATE TABLE safety(node,enabled);INSERT INTO safety VALUES ('Z',1);")
            self.m.sync=lambda info:True
            def context():
                return economics.schedule_context(db,"Z",lambda:self.m,time.time())
            db.execute("INSERT INTO jobs VALUES (?)",(json.dumps(self.j),))
            self.assertIsNone(context())
            db.execute("UPDATE safety SET enabled=0")
            self.assertIsNotNone(context())
            db.execute("INSERT INTO jobs SELECT * FROM jobs")
            db.execute("INSERT INTO jobs SELECT * FROM jobs LIMIT 1")
            self.assertIsNone(context())

    def test_simple_worker_does_not_retry_pending_peer(self):
        worker=test_lockin_schedule.LockInSchedule()
        f=worker.setup_run("simple")
        self.addCleanup(worker.doCleanups)
        worker.s.channels.update(self.s.channels)
        for k in ("x","y","sibling"):
            worker.s.channels[k].update(id=k,output="other:"+k,online=False,usable=False,alias=k)
        old=f.m.rpc
        def rpc(method,**kw):
            if kw.get("label")=="label" or kw.get("payment_hash")=="a"*64 or method=="listpeerchannels":
                return self.m.rpc(method,**kw)
            return old(method,**kw)
        f.m.rpc=rpc
        with sqlite3.connect(worker.path) as db:
            db.execute("INSERT INTO jobs VALUES ('held',?)",(json.dumps(dict(self.j,id="held",schedule_revision=1)),))
        self.assertEqual(worker.tick()["status"],"settled")
        self.assertEqual(len(f.calls),1)
        self.assertNotIn("X",[hop["id"] for hop in f.calls[0]["route"]])
        self.assertIsNone(worker.tick())

    def onchain_run(self, mode="simple"):
        worker = test_lockin_schedule.LockInSchedule()
        f = worker.setup_run(mode)
        self.addCleanup(worker.doCleanups)
        s = worker.s
        txid, funding = "d"*64, "b"*64
        output = funding+":2"
        s.channels.update(self.s.channels)
        for k in ("x", "y", "sibling"):
            s.channels[k].update(id=k, output="other:"+k, online=False, usable=False, alias=k)
        s.channels["x"].update(state="ONCHAIN", closure="unresolved", output=output, commitment=txid)
        self.link.update(state="ONCHAIN", funding_txid=funding, funding_outnum=2,
                         lost_state=False, scratch_txid=txid)
        s.txs[txid] = dict(blockheight=5, inputs=[dict(txid=funding,index=2)])
        s.moves = [dict(account_id="x",primary_tag="channel_close",utxo=output,spending_txid=txid,blockheight=5)]
        self.j.update(id="held", schedule_revision=1, created=1, message="timeout",
                      watch=dict(ids=["x"],scid="x1",output=output,commitment=txid,delay=144))
        with sqlite3.connect(worker.path) as db:
            db.execute("DELETE FROM jobs WHERE id='opening'")
            db.execute("INSERT INTO jobs VALUES ('held',?)",(json.dumps(self.j),))
        old = f.m.rpc
        self.sent = []
        def rpc(method, **kw):
            if kw.get("label")=="label" or kw.get("payment_hash")==self.j["hash"] or method=="listpeerchannels":
                return self.m.rpc(method,**kw)
            if method == "sendpay":
                self.sent.append(kw)
            if mode == "automatic":
                if method == "invoice":
                    return dict(payment_hash="test",payment_secret="test",bolt11="test")
                if method == "listsendpays":
                    return dict(payments=[dict(payment_hash="test",status="complete",destination="Z",
                                               amount_msat=53333000,amount_sent_msat=53333020)])
                if method == "listinvoices":
                    return dict(invoices=[dict(payment_hash="test",status="paid",amount_received_msat=53333000)])
                self.assertIn(method, ("sendpay","waitsendpay"))
                return {}
            return old(method,**kw)
        f.m.rpc = rpc
        return worker, f

    def check_unrelated(self, worker):
        self.assertEqual(len(self.sent),1)
        self.assertNotEqual(self.sent[0]["payment_hash"],self.j["hash"])
        self.assertNotIn("X",[hop["id"] for hop in self.sent[0]["route"]])
        with sqlite3.connect(worker.path) as db:
            self.assertEqual(json.loads(db.execute("SELECT body FROM jobs WHERE id='held'").fetchone()[0]),self.j)

    def test_onchain_simple(self):
        worker, _ = self.onchain_run()
        self.assertEqual(worker.tick()["status"],"settled")
        self.check_unrelated(worker)

    def test_onchain_advanced(self):
        worker, _ = self.onchain_run("automatic")
        worker.tick()
        self.check_unrelated(worker)

    def test_onchain_manual(self):
        worker, f = self.onchain_run()
        f.args.pop("setup_only",None)
        self.assertEqual(f.m.handle(dict(action="execute",id=f.review()))["status"],"settled")
        self.check_unrelated(worker)
        worker.s.caps["fees"] = True
        f.args = dict(kind="fees",ids=["a"],base=1,ppm=10)
        self.assertTrue(f.review())
        f.args["ids"] = ["x"]
        with self.assertRaises(ValueError):
            f.review()

    def test_onchain_reorg_after_invoice(self):
        worker, f = self.onchain_run()
        rpc = f.m.rpc
        def reorg(method, **kw):
            if method == "invoice":
                worker.s.moves.clear()
            return rpc(method,**kw)
        f.m.rpc = reorg
        self.assertEqual(worker.tick()["status"],"blocked")
        self.assertFalse(self.sent)
