import copy
import fcntl
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import manager
import test_control


class LiveProgress(unittest.TestCase):
    def test_stale_marker_and_unrelated_pending_job(self):
        with tempfile.TemporaryDirectory() as directory:
            home=Path(directory)
            job=dict(id="current",status="pending",phase="submitted",started=1,plan={},advanced_revision=1)
            with (home/"rebalance.live").open("wb") as marker:
                marker.write(b"current")
                marker.flush()
                fcntl.flock(marker,fcntl.LOCK_EX)
                self.assertEqual(manager.live_progress(home,job)["mode"],"Advanced")
                self.assertIsNone(manager.live_progress(home,dict(job,id="other")))
                self.assertIsNone(manager.live_progress(home,dict(job,phase="uncertain")))
                self.assertIsNone(manager.live_progress(home,dict(job,status="settled")))
            self.assertIsNone(manager.live_progress(home,job))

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
                check_external_reader(f.m.home,"cln","Simple")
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


def check_external_reader(home, backend, mode):
    """Use a clean interpreter with no inherited worker memory or descriptors."""
    import subprocess
    import sys
    script = """
import sys
from pathlib import Path
sys.path.insert(0,'tests')
home=Path(sys.argv[1])
if sys.argv[2]=='lnd':
    import lnd, test_lnd
    reader=lnd.LightningManager(test_lnd.Fixture(),home,'local')
else:
    import test_control
    f=test_control.Commands()
    f.setUp()
    f.simulated_transfer([],setup_only=True)
    reader=f.m
    reader.home=home
view=reader.handle(dict(action='view'))
run=view['liveRun']
assert run and run['mode']==sys.argv[3] and run['attempts']>0, run
assert view['pending'] and view['hold'] is None
progress=reader.handle(dict(action='progress',id=run['id']))
assert progress['live']['attempts']==run['attempts']
assert progress['live']['failures']==run['failures']
"""
    subprocess.run([sys.executable,"-c",script,str(home),backend,mode],
                   cwd=Path(__file__).resolve().parents[1],check=True,timeout=10)
