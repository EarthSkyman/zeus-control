"""Private dashboard tests. No connection to a Lightning node."""

import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import bridge
import control
import full_auto as boss
import manager
import readiness
import strategies
from test_control import channel

PEER = "02" + "11" * 32
OTHER = "03" + "22" * 32


class FullAuto(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "enabled").touch()
        self.m = manager.Manager(self.home, None, lambda: {"id": "Z"}, [], "")
        self.s = SimpleNamespace(
            owner="Z",
            channels={
                k: dict(channel(k, 25), peer=PEER, alias="Parallel peer", scid=f"10x{i}x1")
                for i, k in enumerate(("b", "c"))
            },
            info={},
            edges=[],
            caps={"fees": True},
            excluded=set(),
        )
        self.m.snapshot = lambda: self.s
        self.m.sync = lambda info: True
        self.running, self.route, self.lost = False, True, False
        self.writes = []
        self.m.boss_rpc = self.plugin
        self.m.boss_read = lambda name: (
            {"version": "0.4.11"}
            if name == "xrebalance-stats"
            else {
                "info": {"version": "v0.17.4"},
                "zeus_auto_open": self.writes[-1]["clboss-auto-open"] == "true",
                "unmanaged": {PEER: "lnfee, balance, open"},
            }
        )
        self.db = sqlite3.connect(self.home / "control.sqlite")
        self.addCleanup(self.db.close)
        self.db.execute(
            "CREATE TABLE safety(node TEXT PRIMARY KEY, enabled INTEGER, token TEXT, created INTEGER)"
        )
        self.db.execute("INSERT INTO safety VALUES('Z',0,NULL,NULL)")
        self.db.commit()
        self.enterContext(patch.object(boss, "installed", return_value=True))

    def test_setup_only_when_missing_on_compatible_node(self):
        self.assertFalse(self.send()["needsInstall"])
        with patch.object(boss, "installed", return_value=False):
            self.assertTrue(self.send()["needsInstall"])
            self.m.boss_rpc = None
            self.assertFalse(self.send()["needsInstall"])
        self.assertEqual(self.writes, [])

    def plugin(self, args):
        if args["subcommand"] == "list":
            plugins = [dict(name=boss.PLUGIN, active=True)] if self.running else []
            if self.route:
                plugins.append(dict(name="/bin/xrebalance", active=True))
            return dict(plugins=plugins)
        self.writes.append(args)
        self.assertEqual(args["plugin"], boss.PLUGIN)
        self.assertEqual(readiness.schedules(self.db, "Z"), ["Full Auto"])
        self.running = args["subcommand"] == "start"
        if self.lost:
            raise TimeoutError()

    def send(self, op="status", **kw):
        return self.m.handle(dict(node="Z", action="full_auto", operation=op, **kw))

    def activate(self, rev=0):
        ticket = self.send("review", revision=rev)
        self.send("start", revision=ticket["revision"], ticket=ticket["ticket"], confirm=True)

    def test_defaults_and_peer_scope(self):
        initial = self.send()
        self.assertFalse(initial["running"])
        self.assertEqual(len(initial["fields"]), 25)
        self.assertEqual(initial["settings"], boss.DEFAULTS)
        self.assertEqual(self.writes, [])
        self.send("save", revision=0, settings=boss.DEFAULTS, peers={PEER: ["lnfee", "balance"]})
        self.assertEqual(self.writes, [])
        self.activate(1)
        self.assertTrue(self.send()["running"])
        self.assertEqual(self.writes[0]["clboss-zeus-exclude"], PEER + ":balance," + PEER + ":lnfee")
        self.assertNotIn("clboss-skip-cln-version-check", self.writes[0])
        self.assertEqual(self.writes[0]["clboss-xrebalance-per-hour"], "24.0")
        with self.assertRaises(ValueError):
            self.send("save", revision=2, settings=boss.DEFAULTS, peers={})
        self.m.snapshot = lambda: None
        self.send("stop", revision=3, confirm=True)
        self.assertFalse(self.running)
        self.assertEqual(readiness.schedules(self.db, "Z"), [])

    def test_old_profile_opens_disabled_and_quarantine_preserved(self):
        self.send("save", revision=0, settings=boss.DEFAULTS, peers={})
        with self.db:
            self.db.execute("""UPDATE full_auto SET settings=json_remove(settings, '$."auto-open"')""")
        self.assertIs(self.send()["settings"]["auto-open"], False)
        self.m.quarantine = {"old": {"peer": PEER}}
        self.activate(1)
        self.assertEqual(self.writes[0]["clboss-auto-open"], "false")
        self.assertEqual(self.writes[0]["clboss-zeus-exclude"], PEER + ":open")
        self.assertFalse(self.send()["peers"])

    def test_open_needs_fresh_explicit_consent(self):
        values = {**boss.DEFAULTS, "auto-open": True}
        self.send("save", revision=0, settings=values, peers={})
        for rev in (1, 4):
            review = self.send("review", revision=rev)
            args = dict(ticket=review["ticket"], revision=review["revision"], confirm=True)
            count = len(self.writes)
            for approval in (False, None, "true", 1):
                with self.assertRaisesRegex(ValueError, "Confirm automatic"):
                    self.send("start", **args, confirm_open=approval)
            self.assertEqual(count, len(self.writes))
            self.send("start", **args, confirm_open=True)
            self.assertEqual(self.writes[-1]["clboss-auto-open"], "true")
            self.send("stop", revision=rev+2, confirm=True)

    def test_permission_mismatch_stops_plugin(self):
        self.m.boss_read = lambda name: ({"version": "0.4.11"} if name == "xrebalance-stats"
                                         else {"info": {"version": "v0.17.4"}, "zeus_auto_open": True})
        with self.assertRaisesRegex(ValueError, "verification failed"):
            self.activate()
        self.assertFalse(self.running)
        self.assertEqual(self.writes[-1]["subcommand"], "stop")

    def test_mutex_and_no_implicit_resume(self):
        self.m.handle(dict(action="fee_enable", node="Z", revision=0, confirm=True, all_eligible=True))
        for kind in ("fees", "rebalance"):
            strategies.persist(self.db, "Z", kind, dict(enabled=True, due=4, revision=1, queue=[{}]))
        self.db.execute("CREATE TABLE rebalance_profiles(node,revision,profile,checked,result)")
        self.db.execute(
            "INSERT INTO rebalance_profiles VALUES ('Z',1,?,NULL,NULL)", (json.dumps(dict(enabled=True)),)
        )
        self.db.commit()
        self.assertEqual(len(readiness.schedules(self.db, "Z")), 4)
        self.activate()
        for action in (
            "fee_enable",
            "fee_force",
            "advanced_fee_enable",
            "advanced_fee_batch",
            "force_rebalance",
            "save_rebalance_profile",
            "strategy",
            manager.FEE_TICK,
            manager.ADVANCED,
            manager.advanced_fees.TICK,
            manager.SCHEDULED,
            strategies.TICK,
        ):
            with self.assertRaisesRegex(ValueError, "Full Auto"):
                self.m.handle(dict(action=action, node="Z", operation="run", profile={"enabled": True}))
        with self.assertRaisesRegex(ValueError, "Full Auto"):
            readiness.pause(self.home, "Z")
        with patch.object(control, "HOME", self.home), self.assertRaisesRegex(ValueError, "Full Auto"):
            control.check_rollback()
        self.send("stop", revision=2, confirm=True)
        self.assertFalse(readiness.schedules(self.db, "Z"))
        self.assertEqual(strategies.state(self.db, "Z", "fees")["queue"], [])

    def test_stale_review_and_failed_start(self):
        t = self.send("review", revision=0)
        self.send("save", revision=1, settings=boss.DEFAULTS, peers={})
        with self.assertRaises(ValueError):
            self.send("start", revision=1, confirm=True, ticket=t["ticket"])
        self.assertEqual(self.writes, [])
        self.lost = True
        with self.assertRaises(TimeoutError):
            self.activate(2)
        self.assertTrue(self.send()["reserved"])
        with self.assertRaises(ValueError):
            self.activate(4)
        self.assertEqual(len(self.writes), 1)

    def test_guards(self):
        self.route = False
        with self.assertRaisesRegex(ValueError, "xrebalance"):
            self.activate()
        self.route = True
        self.m.sync = lambda info: False
        with self.assertRaisesRegex(ValueError, "synchronization"):
            self.activate()
        del self.m.boss_rpc
        self.assertFalse(self.send()["supported"])
        with self.assertRaisesRegex(ValueError, "Core Lightning"):
            self.activate()
        self.assertFalse(self.writes)

    def test_safe_mode_independent_with_review(self):
        ticket = self.send("review", revision=0)
        self.m.handle(dict(action="safety", node="Z", enabled=True))
        self.assertFalse(self.send()["reason"])
        with self.assertRaises(ValueError):
            self.send("start", revision=ticket["revision"], ticket=ticket["ticket"], confirm=True)
        fresh = self.send("review", revision=self.send()["revision"])
        with self.assertRaises(ValueError):
            self.send("start", revision=fresh["revision"], ticket=fresh["ticket"])
        self.assertFalse(self.writes)
        self.send("start", revision=fresh["revision"], ticket=fresh["ticket"], confirm=True)
        self.assertTrue(self.running)
        self.assertEqual(self.db.execute("SELECT enabled FROM safety").fetchone()[0], 1)
        self.send("stop", revision=self.send()["revision"], confirm=True)
        self.assertEqual(self.db.execute("SELECT enabled FROM safety").fetchone()[0], 1)

    def test_turning_safe_mode_on_keeps_running_plugin(self):
        self.activate()
        self.m.handle(dict(action="safety", node="Z", enabled=True))
        self.assertTrue(self.send()["running"])
        self.assertEqual(readiness.schedules(self.db, "Z"), ["Full Auto"])

    def test_wrong_version_and_missing_exclusion(self):
        self.m.boss_read = lambda name: {"version": "0.4.10"}
        with self.assertRaisesRegex(ValueError, "xrebalance"):
            self.activate()
        self.assertFalse(self.writes)
        self.send(
            "save",
            revision=0,
            settings=dict(boss.DEFAULTS, **{"rebalance-mode": "off"}),
            peers={PEER: ["open"]},
        )
        self.m.boss_read = lambda name: {"info": {"version": "v0.17.4"}, "unmanaged": {}}
        with self.assertRaisesRegex(ValueError, "verification"):
            self.activate(1)
        self.assertFalse(self.running)
        self.assertTrue(self.send()["reserved"])

    def test_fixed_command_and_parameters(self):
        for p in ({OTHER: ["open"]}, {PEER: ["unknown"]}, {PEER: ["close", "close"]}, {"bad": ["balance"]}):
            with self.assertRaises(ValueError):
                self.send("save", revision=0, settings=boss.DEFAULTS, peers=p)
        for k, v in (
            ("xrebalance-fill-loc", 80),
            ("min-channel", False),
            ("xrebalance-gain", float("inf")),
            ("skip-cln-version-check", 1),
            ("plugin", "bad"),
            ("swap-providers", "http://example.org"),
        ):
            with self.assertRaises(ValueError):
                boss.start_args(dict(boss.DEFAULTS, **{k: v}), {})
        for params in (
            {"subcommand": "start", "plugin": "/tmp/test"},
            {"subcommand": "stop", "plugin": "other"},
        ):
            with self.assertRaisesRegex(ValueError, "Unsupported"):
                bridge.bounded_request(None, None, "plugin", params, authority=bridge._BOSS)
        self.assertFalse(self.writes)
