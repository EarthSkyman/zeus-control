"""One-time Simple rebalance through the normal server monitor."""
import sqlite3
import time
import unittest
from unittest.mock import patch

import manager
import readiness
import test_control


class ForceRebalance(unittest.TestCase):
    def setUp(self):
        f=self.f=test_control.Commands()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.simulated_transfer(["complete"],setup_only=True)
        self.m=f.m

    def request(self,**kwargs):
        return self.m.handle(dict(dict(action="force_rebalance",node="Z",revision=1,confirm=True),**kwargs))

    def tick(self):
        return manager.monitor_rebalance(self.m.home,"Z",lambda:self.m)

    def status(self):
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            return manager.rebalance_profile(db,"Z")

    def test_peer_exclusion(self):
        saved=self.f.arm(enabled=False, excludedPeers=["A"])
        self.assertEqual(saved["profile"]["excludedPeers"], ["A"])
        self.request()
        self.assertEqual(self.tick()["status"], "skipped")
        self.assertFalse(self.f.calls)
        # Replacing a channel to the same peer cannot bypass the saved exclusion.
        self.f.s.channels["new"] = dict(self.f.s.channels["a"], id="new")
        del self.f.s.channels["a"]
        self.assertEqual(self.status()["profile"]["excludedPeers"], ["A"])
        before=self.status()
        self.m.handle(dict(action="save_rebalance_profile",node="Z", revision=before["revision"],
                           profile=dict(self.f.simple_profile(),enabled=False)))
        self.assertEqual(self.status()["profile"]["excludedPeers"], ["A"])

    def test_peer_validation(self):
        for bad in ("A", ["A","A"], [None], ["unknown"]):
            with self.assertRaises(ValueError):
                self.f.arm(excludedPeers=bad)
        due=self.f.arm(excludedPeers=["B"])["next"]
        with patch("manager.time.time",return_value=due+1):
            self.assertEqual(self.tick()["status"],"skipped")
        self.assertFalse(self.f.calls)

    def test_intermediate_peer(self):
        self.f.s.edges = [test_control.edge("A","X","ax"),test_control.edge("X","B","xb")]
        args=dict(kind="balance",low=25,high=75,target=50,maxfee=1000)
        self.assertTrue(manager.plan(self.f.s,args)["moves"])
        with self.assertRaises(ValueError):
            manager.plan(self.f.s,dict(args,excludedPeers=["X"]))
        self.assertTrue(manager.plan(self.f.s,args)["moves"])

    def test_excluded_peer_during_requote(self):
        # The alternative route appears after planning and is cheaper. It must
        # stay excluded during both execution and the final pre-send check.
        self.f.s.channels["x"] = test_control.channel("x",50)
        self.f.s.edges = [test_control.edge("A","B","ab",10)]
        self.f.arm(enabled=False,excludedPeers=["X"],auto=True)
        self.request()
        original=manager.plan
        def add_shortcut(*args,**kw):
            result=original(*args,**kw)
            self.f.s.edges.extend([test_control.edge("A","X","ax"),test_control.edge("X","B","xb")])
            return result
        with patch.object(manager,"plan",side_effect=add_shortcut):
            self.assertEqual(self.tick()["status"],"settled")
        self.assertTrue(self.f.calls)
        self.assertTrue(all(h["id"]!="X" for c in self.f.calls for h in c["route"]))

    def test_once_off(self):
        self.f.arm(enabled=False)
        self.assertIn("queuedUntil",self.request())
        self.assertFalse(self.f.calls)
        with self.assertRaises(ValueError):
            self.request(revision=2)
        self.assertEqual(self.tick()["status"],"settled")
        self.assertFalse(self.status()["profile"]["enabled"])
        self.assertNotIn("next",self.status())
        self.assertNotIn("queuedUntil",self.status())
        with self.assertRaises(ValueError):
            self.request()
        self.assertIsNone(self.tick())
        self.assertEqual(len(self.f.calls),1)

    def test_fixed(self):
        due=self.f.arm(sequential=False)["next"]
        with patch("manager.time.time",return_value=due-100):
            self.request()
            self.assertEqual(self.tick()["status"],"settled")
            self.assertEqual(self.status()["next"],due)

    def test_sequential(self):
        due=self.f.arm()["next"]
        with patch("manager.time.time",return_value=due-100):
            self.request()
            self.assertEqual(self.tick()["status"],"settled")
            self.assertEqual(self.status()["next"],due-100+900)

    def test_cancel(self):
        due=self.f.arm()["next"]
        self.request()
        self.request(action="cancel_rebalance",revision=2)
        self.assertEqual(self.status()["next"],due)
        self.tick()
        self.assertFalse(self.f.calls)

    def test_guards(self):
        self.f.arm(enabled=False)
        for kw in [dict(confirm=False),dict(node="other"),dict(revision=0)]:
            with self.assertRaises(ValueError):
                self.request(**kw)
        self.m.sync=lambda info:False
        with self.assertRaises(ValueError):
            self.request()
        self.assertFalse(self.f.calls)

    def test_expiry(self):
        self.f.arm(enabled=False)
        until=self.request()["queuedUntil"]
        with patch("manager.time.time",return_value=until):
            self.assertEqual(self.tick()["status"],"expired")
        self.tick()
        self.assertFalse(self.f.calls)

    def test_pause_for_update(self):
        self.f.arm(enabled=False)
        self.request()
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            self.assertIn("One-time Simple rebalance",readiness.schedules(db,"Z",True))
        self.tick()
        self.assertFalse(self.f.calls)

    def test_stop_before_send(self):
        self.f.arm(enabled=False)
        self.request()
        def guard(method,params,begin):
            if method=="sendpay":
                self.m.handle(dict(action="stop_rebalance",node="Z"))
            begin()
            return self.m.rpc(method,**params)
        self.m.guarded=guard
        self.tick()
        self.assertFalse(self.f.calls)

    def test_claim_survives_worker_exit(self):
        self.f.arm(enabled=False)
        self.request()
        with patch.object(self.m,"command",side_effect=RuntimeError),self.assertRaises(RuntimeError):
            self.tick()
        self.assertIsNone(self.tick())
        self.assertFalse(self.f.calls)
