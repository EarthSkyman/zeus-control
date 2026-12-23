"""Both workers with a synthetic confirmed opening and offline peer."""
import json
import sqlite3
import time
import unittest
from unittest.mock import patch

import manager
import test_control
import test_economics


class LockInSchedule(unittest.TestCase):
    def setup_run(self, mode):
        simple = mode == "simple"
        f = test_control.Commands() if simple else test_economics.Forecast()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.m = f.m
        s = self.s = f.s
        self.due = int(time.time()) + 10
        if simple:
            self.due = f.arm()["next"]
            f.simulated_transfer(["complete"], setup_only=True)
        else:
            if mode == "automatic":
                f.automatic()
            else:
                f.save()
            s.wallet = {"in:0":dict(amount_msat=1000000000)}
            s.txs = {}
        self.m.sync = lambda _: True
        for key,c in s.channels.items():
            c.update(online=True, confirmed=True, state="CHANNELD_NORMAL", output="other:"+key)
        test_control.Commands.evidence(f)
        s.channels["channel"].update(id="channel", peer="C", state="CHANNELD_AWAITING_LOCKIN",
                                     online=False, confirmed=True, usable=False, owned=500000000)
        s.info["blockheight"] = 6
        test_control.Commands.mode_off(f)
        self.path = self.m.home / "control.sqlite"
        self.job = dict(id="opening", node="Z", kind="open", phase="submitted", status="pending",
                        count=1, created=1, txid="tx", details=[], done=0,
                        plan=dict(inputs={"in:0":1000000},legs=[dict(peer="C",sat=500000)]))
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO jobs VALUES (?,?)", ("opening",json.dumps(self.job)))
        return f

    def tick(self):
        with patch("manager.time.time",return_value=self.due):
            return manager.monitor_rebalance(self.m.home,"Z",lambda:self.m)

    def test_simple(self):
        f = self.setup_run("simple")
        self.assertEqual(self.tick()["status"],"settled")
        self.assertEqual(len(f.calls),1)
        with sqlite3.connect(self.path) as db:
            opening,run = [json.loads(row[0]) for row in db.execute("SELECT body FROM jobs ORDER BY rowid")]
        self.assertEqual(opening["status"],"pending")
        self.assertEqual(run["plan"]["eligible"],["a","b"])
        self.assertIsNone(self.tick())

    def test_simulation(self):
        self.setup_run("simulation")
        self.tick()
        status = self.m.handle(dict(action="economic_status",node="Z"))
        self.assertEqual(len(status["latest"]["offers"]),1)
        self.assertFalse(status["payments"])

    def test_automatic(self):
        self.setup_run("automatic")
        methods = []
        def rpc(method, **params):
            methods.append(method)
            if method == "invoice":
                return dict(payment_hash="test",payment_secret="test",bolt11="test")
            if method == "listsendpays":
                return dict(payments=[dict(payment_hash="test",status="complete",destination="Z",
                                           amount_msat=53333000,amount_sent_msat=53333020)])
            if method == "listinvoices":
                return dict(invoices=[dict(payment_hash="test",status="paid",amount_received_msat=53333000)])
            self.assertIn(method, ("sendpay","waitsendpay"))
            return {}
        self.m.rpc = rpc
        self.tick()
        self.assertEqual(methods.count("sendpay"),1)

    def test_lost_confirmation_after_invoice(self):
        f = self.setup_run("simple")
        def rpc(method, **params):
            self.assertEqual(method, "invoice")
            self.s.txs["tx"]["blockheight"] = 0
            return dict(payment_hash="test",payment_secret="test",bolt11="test")
        f.m.rpc = rpc
        self.assertEqual(self.tick()["status"],"blocked")

    def test_no_claim_when_blocked(self):
        f = self.setup_run("simple")
        with sqlite3.connect(self.path) as db:
            def blocked():
                self.assertIsNone(self.tick())
                self.assertIsNone(db.execute("SELECT result FROM rebalance_profiles").fetchone()[0])
            db.execute("UPDATE safety SET enabled=1")
            db.commit()
            blocked()
            db.execute("UPDATE safety SET enabled=0")
            db.commit()
            self.s.txs["tx"]["blockheight"] = 0
            blocked()
            self.s.txs["tx"]["blockheight"] = 5
            self.s.channels["channel"]["inflight"] = True
            blocked()
            self.s.channels["channel"]["inflight"] = False
            for other in (dict(status="pending",kind="splice"), dict(status="settled",queue={}),
                          dict(status="review",created=self.due), dict(self.job,node="other")):
                db.execute("INSERT OR REPLACE INTO jobs VALUES ('extra',?)",(json.dumps(other),))
                db.commit()
                blocked()
            self.assertFalse(f.calls)

    def test_advanced_waits_for_matching_outputs(self):
        self.setup_run("simulation")
        self.s.coins["tx:1"]["amount_msat"] -= 1000
        self.tick()
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM economic_runs").fetchone()[0],0)
