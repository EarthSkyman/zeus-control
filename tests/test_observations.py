import os, sqlite3, tempfile, time, unittest, subprocess, sys
from pathlib import Path
from unittest.mock import patch, Mock
import observations as o
import test_install, lnd, operator_api


class Health(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.cfg = dict(node=test_install.PIN)
        self.read = Mock(return_value=(980000, True, None))
        self.new()

    def new(self):
        self.m = o.Monitor(self.home, self.cfg, self.read)
        self.addCleanup(self.m.close)

    def request(self, op="status", **kw):
        return self.m.request(
            dict(action="collection_health", node=self.cfg["node"], operation=op, **kw)
        )

    def wait(self, n=1):
        for _ in range(150):
            r = self.request()
            if r.get("checks", 0) >= n:
                return r
            time.sleep(0.01)
        self.fail(r)

    def start(self):
        self.request("start", revision=0)
        return self.wait()

    def test_storage_scan_is_scoped_and_read_only(self):
        self.assertEqual(self.request("storage")["total"], 0)
        self.assertFalse(self.m.path.exists())
        with self.assertRaises(ValueError):
            self.request("storage", revision=0)
        with self.assertRaises(ValueError):
            self.m.request(dict(action="collection_health", node="other", operation="storage"))
        with self.m.storage_lock, self.assertRaisesRegex(ValueError, "already running"):
            self.request("storage")
        with self.m.transaction(create=True) as db:
            db.execute("update state set profile='other'")
        with self.assertRaisesRegex(ValueError, "profile"):
            self.request("storage")

    def test_storage_allocation_and_private_details(self):
        with self.m.transaction(create=True) as db:
            if not db.execute("select sqlite_compileoption_used('ENABLE_DBSTAT_VTAB')").fetchone()[0]:
                self.skipTest("SQLite dbstat unavailable")
            db.execute("create table decisions(kind text,body text)")
            db.execute("create index decisions_kind on decisions(kind)")
            db.executemany("insert into decisions values(?,?)",
                           [("route","é"),("route","a"),("private-id","secret")])
            db.execute("create table discarded(x)")
            db.execute("insert into discarded values(zeroblob(60000))")
            db.execute("drop table discarded")
        with sqlite3.connect(self.m.path) as db:
            before = db.execute("pragma data_version").fetchone()
            with db:
                db.execute("insert into decisions values('advanced fee','new')")
            result = self.request("storage")
            self.assertEqual(before, db.execute("pragma data_version").fetchone())
            self.assertEqual(result["total"], self.m.secure())
        self.assertEqual(sum(r["size"] for r in result["rows"]), result["total"])
        self.assertNotIn("private-id", str(result))
        self.assertNotIn("secret", str(result))
        rows = {r["label"]: r for r in result["rows"]}
        self.assertGreater(rows["Reusable database pages"]["size"], 0)
        row = rows["Decision records"]
        self.assertGreater(row["indexes"], 0)
        self.assertIn(("Route calculations", 3, 2), row["parts"])
        self.assertIn(("Advanced Fees", 3, 1), row["parts"])
        self.assertEqual(sum(n for _, n, _ in row["parts"]), row["size"])

    def test_controls(self):
        self.assertEqual(self.request()["status"], "disabled")
        self.assertFalse(self.m.path.exists())
        for bad in [dict(node="different"), dict(_v1=True), dict(revision=0)]:
            with self.assertRaises(ValueError):
                self.m.request(
                    dict(
                        dict(
                            action="collection_health",
                            node=self.cfg["node"],
                            operation="status",
                        ),
                        **bad,
                    )
                )
        self.assertNotIn("collection_health", str(operator_api.catalog()))
        self.assertEqual(self.start()["status"], "healthy")
        with self.assertRaises(ValueError):
            self.request("start", revision=0)
        with self.assertRaises(ValueError):
            self.request("pause", revision=0)
        self.assertEqual(self.read.call_count, 1)
        with self.m.transaction() as db:
            self.assertTrue(
                all(not p.stat().st_mode & 0o077 for p in self.home.iterdir())
            )
        other = o.Monitor(self.home, self.cfg, self.read)
        self.assertFalse(other.active)
        other.close()
        self.assertEqual(self.request("pause", revision=1)["status"], "paused")
        self.m.close()
        self.new()
        self.assertFalse(self.m.active)
        self.request("resume", revision=2)
        self.assertTrue(self.wait(2)["gaps"][0]["stop"])
        self.m.close()
        self.new()
        self.assertEqual(self.wait(3)["gaps"][0]["reason"], "dashboard stopped")
        self.assertEqual(self.read.call_count, 3)
        self.assertFalse((self.home / "control.sqlite").exists())

    def test_unattended(self):
        with patch.object(o, "INTERVAL", 0.05):
            self.request("start", revision=0)
            time.sleep(0.24)
            self.assertGreaterEqual(self.request()["contacts"], 3)
            self.m.close()

    def test_stale(self):
        self.start()
        self.read.side_effect = PermissionError("SECRET")
        self.m.tick()
        self.assertEqual(self.request()["status"], "unavailable")
        with patch.object(o.time, "time", return_value=time.time() + 91):
            self.assertEqual(self.request()["status"], "stale")
        self.read.side_effect = None
        self.m.tick()
        r = self.request()
        self.assertEqual(r["status"], "healthy")
        self.assertTrue(r["gaps"][0]["stop"])
        self.assertNotIn("SECRET", str(r))
        self.read.return_value = (980000, False, None)
        self.m.tick()
        self.assertEqual(self.request()["status"], "degraded")
        self.read.side_effect = o.Binding()
        self.m.tick()
        self.assertEqual(self.request()["status"], "binding mismatch")
        self.m.close()
        self.new()
        self.assertFalse(self.m.active)

    def test_clock(self):
        self.start()
        with self.m.transaction() as db:
            db.execute("update state set heartbeat=heartbeat-120")
            db.execute("insert into checks(at) values(1)")
        self.m.last_tick -= 120
        self.m.tick()
        self.assertEqual(self.request()["gaps"][0]["reason"], "missed checks")
        self.assertEqual(self.request()["checks"], 2)
        with patch.object(o.time, "time", return_value=time.time() - 3600):
            self.m.tick()
            g = self.request()["gaps"][0]
            self.assertEqual(g["reason"], "clock change")
            self.assertIsNone(g["duration"])
            self.assertLess(g["raw_stop"], g["start"])
            self.assertIsNone(g["stop"])
        self.m.tick()
        self.assertEqual(self.request()["checks"], 4)

    def test_faults(self):
        with patch.object(o.shutil, "disk_usage", return_value=Mock(free=0)):
            self.assertIn("Low disk", self.request("start", revision=0)["error"])
        self.assertFalse(self.m.path.exists())
        self.start()
        db = sqlite3.connect(self.m.path)
        db.execute("begin immediate")
        self.assertIn("busy", self.request("pause", revision=1)["error"])
        db.rollback()
        self.m.close()
        db.execute("pragma user_version=9")
        db.close()
        self.new()
        self.assertIn("schema", self.request()["error"])
        self.assertEqual(
            sqlite3.connect(self.m.path).execute("pragma user_version").fetchone()[0], 9
        )

    def test_migration(self):
        def fail(db, *_):
            db.execute("create table scratch(id)")
            raise sqlite3.DatabaseError()

        with patch.object(o, "migrate", fail):
            self.assertEqual(self.request("start", revision=0)["status"], "unavailable")
        self.assertFalse(self.m.path.exists())
        self.start()

    def test_unknown_zero(self):
        self.m.path.touch(mode=0o600)
        with self.assertRaises(ValueError):
            self.request("start", revision=0)
        self.assertEqual(self.m.path.stat().st_size, 0)

    def test_corrupt(self):
        self.m.path.write_bytes(b"bad" * 256)
        self.m.path.chmod(0o600)
        self.new()
        self.assertEqual(self.request()["status"], "unavailable")
        self.assertEqual(self.m.path.read_bytes(), b"bad" * 256)

    def test_symlink(self):
        self.m.path.symlink_to(self.home / "control.sqlite")
        self.assertEqual(self.request()["status"], "unavailable")
        self.assertFalse((self.home / "control.sqlite").exists())

    def test_crash(self):
        self.start()
        with self.m.transaction() as db:
            db.execute("insert into sources values('fixture',1,0)")
            db.execute("create table fixture(id)")
        self.m.active = False
        self.m.close()
        subprocess.run(
            [
                sys.executable,
                "-c",
                """import sqlite3,os,observations as o,sys
db=sqlite3.connect(sys.argv[1])
db.execute('begin immediate')
o.batch(db,'fixture',1,1,lambda c:c.execute('insert into fixture values(1)'))
os._exit(0)""",
                self.m.path,
            ],
            cwd=Path(o.__file__).parent,
            check=True,
        )
        self.new()
        self.assertEqual(self.wait(2)["gaps"][0]["reason"], "unclean exit")
        with self.m.transaction() as db:
            self.assertEqual(
                db.execute(
                    "select cursor from sources where source='fixture'"
                ).fetchone()[0],
                0,
            )
            self.assertFalse(db.execute("select * from fixture").fetchall())
            o.batch(
                db,
                "fixture",
                1,
                1,
                lambda c: c.execute("insert into fixture values(1)"),
            )
        with self.m.transaction(False) as db:
            self.assertEqual(
                db.execute("select count(*) from fixture").fetchone()[0], 1
            )
            self.assertEqual(
                db.execute(
                    "select cursor from sources where source='fixture'"
                ).fetchone()[0],
                1,
            )

    def test_cln(self):
        t = test_install.Install()
        t.setUp()
        self.addCleanup(t.doCleanups)
        cfg = dict(self.cfg, socket=t.server.server_address, uid=os.getuid())
        h, s, key = o.sample(cfg, None)
        self.assertTrue(s)
        t.server.ibd = True
        self.assertFalse(o.sample(cfg, key)[1])
        t.server.info["id"] = "03" + "b" * 64
        with self.assertRaises(o.Binding):
            o.sample(cfg, key)
        self.assertEqual(
            t.server.calls,
            [
                "getinfo",
                "getrawblockbyheight",
                "getchaininfo",
                "getinfo",
                "getchaininfo",
                "getinfo",
            ],
        )

    def test_lnd(self):
        cfg = dict(self.cfg, backend="lnd", socket="fixture", certificate="pin")
        client = object.__new__(lnd.Client)
        client.fingerprint = "pin"
        client.pin = self.cfg["node"]
        info = dict(
            identity_pubkey=client.pin,
            alias="Fixture",
            num_peers=1,
            version=lnd.VERSION,
            chains=[dict(chain="bitcoin", network="mainnet")],
            synced_to_chain=True,
            synced_to_graph=True,
            best_header_timestamp=time.time(),
            block_height=980000,
        )
        import base64

        client.call = Mock(
            side_effect=[
                info,
                dict(
                    block_hash=base64.b64encode(
                        bytes.fromhex(lnd.CHECKPOINT)[::-1]
                    ).decode()
                ),
                dict(info, identity_pubkey="03" + "b" * 64),
            ]
        )
        with patch.object(lnd, "Client", return_value=client):
            self.assertTrue(o.sample(cfg, None)[1])
            with self.assertRaises(o.Binding):
                o.sample(cfg, None)
        self.assertEqual(
            [x.args[0] for x in client.call.call_args_list],
            [
                "/v1/getinfo",
                "/v2/chainkit/blockhash?block_height=961640",
                "/v1/getinfo",
            ],
        )
