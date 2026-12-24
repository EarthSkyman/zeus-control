import copy
import unittest
from unittest.mock import patch

import manager
import test_control


class LiveProgress(unittest.TestCase):
    def test_writer_and_unresolved_payment_are_distinct(self):
        f = test_control.Commands()
        f.setUp()
        self.addCleanup(f.doCleanups)
        due = f.arm(verifySeconds=10)["next"]
        f.simulated_transfer(["failed", "timeout"], setup_only=True)
        reader = copy.copy(f.m)
        original = f.m.rpc
        counts = []

        def intercept(method, **params):
            if method == "waitsendpay":
                view = reader.handle(dict(action="view"))
                self.assertTrue(view["pending"])
                self.assertIsNone(view["hold"])
                run = view["liveRun"]
                counts.append((run["attempts"], run["failures"]))
                self.assertEqual(reader.handle(dict(action="progress", id=run["id"]))["live"], run)
                with self.assertRaisesRegex(ValueError, "Another request"):
                    reader.handle(dict(action="connect", peer="A"))
            return original(method, **params)

        f.m.rpc = intercept
        with patch("manager.time.time", return_value=due):
            manager.monitor_rebalance(f.m.home, "Z", lambda: f.m)
        self.assertEqual(counts, [(1,0), (2,1)])
        view = f.m.handle(dict(action="view"))
        self.assertIsNone(view["liveRun"])
        self.assertTrue(view["pending"])
        self.assertIn("timeout", view["hold"])
