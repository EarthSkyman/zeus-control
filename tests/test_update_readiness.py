"""No external endpoints. Native evidence and journal fixtures are synthetic."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import lnd
import readiness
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
        return readiness.review(self.home, dict(node="Z"), self.m, "0.6.1-beta", "release-first")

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
            updater,"invoke",return_value="0.6.1-beta"), patch.object(updater,"service") as service:
            (self.home/"control.py").write_text("UPDATE_FORMAT = 2")
            with self.assertRaisesRegex(ValueError,"Incompatible"):
                updater.activate(self.home,"0.6.1-beta")
            service.assert_not_called()
