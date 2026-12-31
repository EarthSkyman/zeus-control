"""No external endpoints. Native evidence and journal fixtures are synthetic."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import lnd
import readiness
import native
import test_control
import test_isolation
import test_lnd
import updater


class Review(unittest.TestCase):
    def setUp(self):
        f = test_isolation.Isolation()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.m, self.s, self.j = f.m, f.s, f.j
        self.m.sync = lambda info: True
        self.home = Path(self.m.home)
        self.db = sqlite3.connect(self.home / "control.sqlite")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY,body TEXT)")
        self.s.channels["x"].update(alias="peer", online=False)
        self.save()

    def save(self):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO jobs VALUES ('one',?)", (json.dumps(self.j),))

    def review(self):
        return readiness.review(self.home, dict(node="Z"), self.m, "0.6.2-beta", "release-first")

    def test_retired_writer_must_release_and_finish_before_upgrade(self):
        self.db.execute("CREATE TABLE automatic_control(node TEXT PRIMARY KEY,body TEXT)")
        self.j.update(status="settled", controller={"revision": 7})
        for owned, status in ((["fees"], "settled"), ([], "pending"), ([], "review")):
            self.db.execute("INSERT OR REPLACE INTO automatic_control VALUES ('Z',?)",
                            (json.dumps(dict(owned=owned,paused=True)),))
            self.j.update(status=status)
            self.save()
            with self.assertRaises(ValueError):
                readiness.check_previous_installation(self.home)
            with self.assertRaises(ValueError):
                readiness.require(self.review())
        self.j.update(status="settled")
        self.save()
        readiness.check_previous_installation(self.home)
        readiness.require(self.review())
        self.assertEqual(json.loads(self.db.execute("SELECT body FROM jobs").fetchone()[0]), self.j)

    def test_cln_warning_bound_to_exact_review(self):
        r = self.review()
        self.assertIn("peer", r["warnings"][0])
        self.assertEqual(len(r["offline"]), 1)
        with self.assertRaises(ValueError):
            readiness.require(r)
        readiness.require(r, r["digest"])
        self.assertEqual(json.loads(self.db.execute("SELECT body FROM jobs").fetchone()[0]), self.j)
        self.j.update(started=1)
        self.save()
        with self.assertRaises(ValueError):
            readiness.require(self.review(), r["digest"])
        self.j.update(status="failed")
        self.save()
        readiness.require(self.review())

    def test_cln_unconfirmed_close_review_only(self):
        src = self.s.channels["x"]
        funding, txid = "b"*64, "c"*64
        output = funding + ":2"
        src.update(state="AWAITING_UNILATERAL", output=output, closure="unresolved", commitment=txid)
        self.s.txs = {txid: dict(inputs=[dict(txid=funding, index=2)], blockheight=0)}
        link = self.m.rpc("listpeerchannels")["channels"][0]
        link.update(state=src["state"], funding_txid=funding, funding_outnum=2,
                    scratch_txid=txid, lost_state=False)
        self.j["watch"] = dict(ids=["x"], scid="x1", output=output, commitment=txid)
        self.save()
        with patch.object(native, "mempool_spender", return_value=txid) as lookup:
            report = self.review()
            lookup.assert_called_once_with(output)
            self.assertTrue(self.m.isolated(self.j,self.s))
            self.assertIn(txid, report["warnings"][0])
            with self.assertRaises(ValueError):
                readiness.require(report)
            readiness.require(self.review(), report["digest"])
            for obj, change in [(link,dict(lost_state=True)),(link,dict(funding_outnum=0)),
                                (link,dict(htlcs=[])), (src,dict(state="ONCHAIN")),
                                (self.s.txs[txid],dict(inputs=[])),(self.j["watch"],dict(output=funding+":1")),
                                (self.j,dict(phase="dispatching")), (self.j,dict(queue={}))]:
                with patch.dict(obj,change):
                    self.save()
                    self.assertTrue(self.review()["blocks"],change)
            self.save()
            for spender in (None, "d"*64):
                lookup.return_value = spender
                self.assertFalse(self.m.isolated(self.j,self.s))
                with self.assertRaises(ValueError):
                    readiness.require(self.review(), report["digest"])
            lookup.side_effect = OSError()
            self.assertTrue(self.review()["blocks"])
        self.assertEqual(json.loads(self.db.execute("SELECT body FROM jobs").fetchone()[0]), self.j)

    def test_confirmed_cln_close_requires_recorded_local_spend(self):
        funding, txid = "b"*64, "c"*64
        output = funding + ":2"
        self.s.channels["x"].update(state="ONCHAIN",output=output,closure="unresolved",commitment=txid)
        self.s.txs = {txid:dict(inputs=[dict(txid=funding,index=2)],blockheight=800)}
        self.s.info = dict(blockheight=801)
        move = dict(primary_tag="channel_close",account_id="x",utxo=output,spending_txid=txid,blockheight=800)
        self.s.moves = [move]
        link = self.m.rpc("listpeerchannels")["channels"][0]
        link.update(state="ONCHAIN",funding_txid=funding,funding_outnum=2,scratch_txid=txid,lost_state=False)
        self.assertTrue(self.review()["blocks"])
        self.j["watch"] = dict(ids=["x"], scid="x1", output=output, commitment=txid)
        self.save()
        with patch.object(native,"mempool_spender") as lookup:
            report = self.review()
            self.assertIn("Confirmed local force close at block 800",report["warnings"][0])
            readiness.require(report,report["digest"])
            with self.assertRaises(ValueError):
                readiness.require(report)
            self.assertTrue(self.m.isolated(self.j,self.s))
            for change in (dict(blockheight=799),dict(extra_tags=["splice"]),dict(spending_txid="f"*64)):
                with patch.dict(move,change):
                    self.assertTrue(self.review()["blocks"])
            lookup.assert_not_called()

    def test_local_mempool_rpc(self):
        funding, txid = "a"*64, "c"*64
        with patch("provision.run") as run:
            run.return_value = json.dumps([dict(txid=funding,vout=3,spendingtxid=txid)])
            self.assertEqual(native.mempool_spender(funding+":3"), txid)
            self.assertEqual(run.call_args.args[-2], "gettxspendingprevout")
            self.assertEqual(json.loads(run.call_args.args[-1]),[dict(txid=funding,vout=3)])
            with self.assertRaises(ValueError):
                native.mempool_spender(funding+":2")
            run.return_value = "[]"
            with self.assertRaises(ValueError):
                native.mempool_spender(funding+":3")

    def test_chain_client_selection(self):
        node = self.home/"node"
        conf = self.home/"update-chain.conf"
        funding, txid = "a"*64, "c"*64
        reply = json.dumps([dict(txid=funding,vout=0,spendingtxid=txid)])
        with patch("provision.NODE",node), patch("provision.run",return_value=reply) as run:
            conf.touch()
            conf.chmod(0o644)
            with self.assertRaises(ValueError):
                native.mempool_spender(funding+":0")
            run.assert_not_called()
            conf.chmod(0o600)
            self.assertEqual(native.mempool_spender(funding+":0"),txid)
            self.assertIn("-conf="+str(conf),run.call_args.args)
            node.mkdir()
            self.assertEqual(native.mempool_spender(funding+":0"),txid)
            self.assertEqual(run.call_args.args[:2],(node/"bin/bitcoin-cli","-datadir="+str(node/"chain")))

    def test_lnd_unconfirmed_local_close(self):
        client = test_lnd.Fixture()
        m = lnd.LightningManager(client,self.home,"local")
        s = m.snapshot()
        src, dst = client.raw
        key = lnd.cid(src)
        del client.channels[key]
        s.channels.pop(key)
        txid = "d"*64
        row = dict(channel=dict(channel_point=src["channel_point"],remote_node_pub=src["remote_pubkey"]),
                   commitments=dict(local_txid=txid), closing_txid=txid, close_height=0)
        client.call = lambda path: {"waiting_close_channels":[row]} if path=="/v1/channels/pending" else {}
        hops = [dict(chan_id=src["chan_id"],pub_key=src["remote_pubkey"]),
                dict(chan_id=dst["chan_id"],pub_key=s.owner)]
        self.j.update(node=s.owner)
        self.j["attempts"][0].update(source=key,dest=lnd.cid(dst),
            route=[dict(id=x["pub_key"],channel=lnd.scid(x["chan_id"])) for x in hops])
        h = self.j["hash"]
        route = dict(hops=hops,total_amt_msat="1001")
        pay = dict(payment_hash=h,status="IN_FLIGHT",value_msat=1000,
                   htlcs=[dict(status="IN_FLIGHT",route=route)])
        client.pages = lambda _: [pay]
        m.rpc = lambda *a,**kw: dict(invoices=[dict(payment_hash=h,status="expired",amount_msat=1000)])
        self.save()
        m.snapshot = lambda:s
        m.sync = lambda info:True
        def review():
            return readiness.review(self.home,dict(node=s.owner,backend="lnd"),m,"next","old")
        with patch.object(native,"mempool_spender",return_value=txid) as lookup:
            report = review()
            lookup.assert_called_once_with(src["channel_point"])
            self.assertIn(txid,report["warnings"][0])
            readiness.require(report,report["digest"])
            for obj, change in [(row,dict(closing_txid="f"*64)),(row,dict(close_height=1)),
                                (pay,dict(status="UNKNOWN")),(route,dict(total_amt_msat="1002")),
                                (hops[0],dict(chan_id="1")),(row["channel"],dict(remote_node_pub="other"))]:
                with patch.dict(obj, change):
                    self.assertTrue(review()["blocks"],change)
            lookup.return_value="e"*64
            self.assertTrue(review()["blocks"])
        self.assertFalse(client.sent)

    def test_busy_and_unknown_schema(self):
        with readiness.exclusive(self.home), self.assertRaises(ValueError):
            readiness.pause(self.home, "Z")
        self.db.execute("PRAGMA user_version=9")
        with self.assertRaises(ValueError):
            self.review()

    def test_monitor_checks_without_redispatch(self):
        import manager
        self.j.update(id="one")
        self.save()
        with patch.object(self.m,"rpc",wraps=self.m.rpc) as rpc:
            manager.monitor_rebalance(self.home,"Z",lambda:self.m)
            self.assertEqual([x.args[0] for x in rpc.call_args_list],["listsendpays","listinvoices"])
        self.assertEqual(json.loads(self.db.execute("SELECT body FROM jobs").fetchone()[0]),self.j)

    def test_no_override(self):
        for state in [dict(phase="dispatching"),dict(phase="uncertain"),dict(node="other"),
                      dict(kind="close"),dict(status="settled",queue={})]:
            with patch.dict(self.j, state):
                self.save()
                r = self.review()
                self.assertTrue(r["blocks"])
                with self.assertRaises(ValueError):
                    readiness.require(r, r["digest"])

    def test_pause_no_resumption(self):
        self.db.executescript("""
        CREATE TABLE rebalance_profiles(node,revision,profile);
        INSERT INTO rebalance_profiles VALUES ('Z',5,'{"enabled":true,"interval":17}');
        CREATE TABLE economic_settings(node,rev,enabled,due);
        INSERT INTO economic_settings VALUES ('Z',3,2,123);
        """)
        r = self.review()
        self.assertEqual(r["schedules"], ["Simple", "Advanced"])
        with self.assertRaises(ValueError):
            readiness.require(r, r["digest"])
        readiness.pause(self.home, "Z")
        self.assertFalse(self.review()["schedules"])
        self.assertEqual(self.db.execute("SELECT rev,enabled,due FROM economic_settings").fetchone(),(4,0,None))
        rev, data = self.db.execute("SELECT revision,profile FROM rebalance_profiles").fetchone()
        self.assertEqual((rev,json.loads(data)), (6,dict(enabled=False,interval=17)))

    def test_cln_splice(self):
        f = test_control.Commands()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.locking_first()
        with closing(sqlite3.connect(Path(f.m.home)/"control.sqlite")) as db:
            j = json.loads(db.execute("SELECT body FROM jobs WHERE json_extract(body,'$.status')='pending'").fetchone()[0])
        self.assertFalse(readiness.compatible(f.m,f.s,j))
        j.pop("queue")
        self.assertTrue(readiness.compatible(f.m,f.s,j))
        f.s.txs.clear()
        self.assertFalse(readiness.compatible(f.m,f.s,j))

    def test_lnd_pending_payment_and_splice(self):
        client = test_lnd.Fixture()
        m = lnd.LightningManager(client,self.home,"local")
        s = m.snapshot()
        src, dst = client.raw
        key = lnd.cid(src)
        h = self.j["hash"]
        self.j.update(node=s.owner)
        self.j["attempts"][0].update(source=key,dest=lnd.cid(dst))
        src["pending_htlcs"] = [dict(hash_lock=lnd.enc(bytes.fromhex(h)),incoming=False,amount="1")]
        hops = [dict(chan_id=src["chan_id"],pub_key=src["remote_pubkey"]),
                dict(chan_id=dst["chan_id"],pub_key=s.owner)]
        pay = dict(payment_hash=h,status="IN_FLIGHT",value_msat=1000,
                   htlcs=[dict(status="IN_FLIGHT",route=dict(hops=hops))])
        client.pages = lambda _: [pay]
        m.rpc = lambda *a,**kw: dict(invoices=[dict(payment_hash=h,status="expired",amount_msat=1000)])
        self.assertTrue(readiness.compatible(m,s,self.j))
        pay["status"]="UNKNOWN"
        self.assertFalse(readiness.compatible(m,s,self.j))
        src["pending_splice"]=dict(txid=h,initiator="INITIATOR_LOCAL",state="confirmed",
                                   confirmations=1,local_delta_sat="5000")
        plan=dict(ids=[key],peer=src["remote_pubkey"],output=src["channel_point"],sat=5000,direction="in")
        j=dict(kind="splice",phase="submitted",txid=h,plan=plan,node=s.owner)
        self.assertTrue(readiness.compatible(m,s,j))
        src["pending_splice"]["state"]="negotiating"
        self.assertFalse(readiness.compatible(m,s,j))
        self.assertFalse(client.sent)

    def test_incompatible_release_before_stop(self):
        with patch.object(updater.control,"release",return_value="release-old"), patch.object(
            updater,"installed",return_value="0.6.0-beta"), patch.object(
            updater,"invoke",return_value="0.6.2-beta"), patch.object(updater,"service") as service:
            (self.home/"control.py").write_text("UPDATE_FORMAT = 2")
            with self.assertRaisesRegex(ValueError,"Incompatible"):
                updater.activate(self.home,"0.6.2-beta")
            service.assert_not_called()
