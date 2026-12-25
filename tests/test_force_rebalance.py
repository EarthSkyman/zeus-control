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
