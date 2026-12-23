"""Offline cross-mode and cancellation regressions."""
import time
import unittest
from unittest.mock import patch

import manager
import test_control


class Holds(unittest.TestCase):
    def setUp(self):
        f = self.f = test_control.Commands()
        f.setUp()
        self.addCleanup(f.doCleanups)
        a,b = f.batch_fixture()
        self.single = dict(kind="splice", id=a["id"], direction="in", sat=20000)
        self.now = int(time.time())
        self.job = dict(node=f.s.owner, status="failed", phase="aborted", started=self.now,
                        recovered_at=self.now, abort_peers={a["peer"]:"refused"},
                        plan=dict(replacements=[dict(peer=a["peer"]),dict(peer=b["peer"])]))

    def test_refused_across_modes(self):
        f = self.f
        def plan(args):
            return manager.plan(f.s,args,[self.job])
        with self.assertRaisesRegex(ValueError,"Peer refused"):
            plan(self.single)
        with self.assertRaisesRegex(ValueError,"Peer refused"):
            plan(f.args)
        self.assertEqual(plan(dict(f.args, partial=True))["ids"], f.args["ids"][1:])
        self.assertIn("override_hold",plan(dict(self.single, override_hold=True)))
        with self.assertRaises(ValueError):
            plan(dict(f.args, override_hold=True))
        f.s.channels[self.single["id"]]["online"] = False
        with self.assertRaises(ValueError):
            plan(dict(self.single, override_hold=True))

    def test_expiry_owner_and_distinct_aborts(self):
        f = self.f
        a,b = [leg["peer"] for leg in self.job["plan"]["replacements"]]
        def holds(*rows):
            return manager.splice_holds(rows, f.s.owner)
        with patch("manager.time.time",return_value=self.now+100):
            self.assertFalse(holds(dict(self.job,node="other")))
            self.assertNotIn(b, holds(self.job))
            self.assertIn(b, holds(self.job, dict(self.job,started=self.now+60)))
            self.assertIn(b, holds(dict(self.job,abort_peers={})))
        with patch("manager.time.time",return_value=self.now+86400):
            self.assertFalse(holds(self.job))
            self.assertIn(a,holds(dict(self.job,abort_peers={a:"incompatible"})))


@unittest.skipUnless(hasattr(manager,"TICK"),"Full scheduler only")
class Cancellation(unittest.TestCase):
    def setUp(self):
        f = self.f = test_control.Commands()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.other = manager.Manager(f.m.home, f.rpc, lambda: {"id":f.s.owner}, set(), "unused")
        self.other.snapshot = lambda: f.s

    def test_busy_cancel_survives_worker_save(self):
        f = self.f
        cmd = f.adaptive_fixture()
        def busy(method, **params):
            f.sent.append(params)
            view = self.other.handle(dict(action="view"))
            self.assertEqual(view["series"]["id"],cmd["id"])
            self.other.handle(dict(action="cancel_groups",id=cmd["id"]))
            raise ValueError("CLN dev-splice (-32602) refused")
        f.m.rpc = busy
        f.m.handle(cmd)
        f.codes = {"A":"refused"}
        f.adaptive_tick()
        self.assertEqual(len(f.sent),1)
        self.assertNotIn("series",f.m.handle(dict(action="view")))

    def test_cancel_during_handoff(self):
        f = self.f
        first = f.series_fixture()
        f.confirm_first()
        def guarded(method,params,begin):
            self.other.handle(dict(action="cancel_groups",id=first))
            begin()
            self.fail("late dispatch")
        f.m.guarded = guarded
        f.m.handle(dict(action=manager.TICK))
        self.assertEqual(len(f.sent),1)
        self.assertEqual(f.m.handle(dict(action="view"))["history"][0]["status"],"blocked")

    def test_cancel_after_transfer(self):
        f = self.f
        cmd = f.adaptive_fixture(13)
        f.m.handle(cmd)
        f.codes = {"A":"refused"}
        f.adaptive_tick()
        self.assertEqual(len(f.sent),2)
        self.other.handle(dict(action="cancel_groups",id=cmd["id"]))
        f.adaptive_tick(130)
        self.assertEqual(len(f.sent),2)
