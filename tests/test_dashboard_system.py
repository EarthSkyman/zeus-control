"""Offline dashboard update path. Both adapters use disposable signed fixtures."""
import io
import json
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import control
import lnd
import provision
import test_control
import test_lnd
import updater as u
import vault
import web


class System(unittest.TestCase):
    def replace(self, module, key, value):
        ctx = patch.object(module, key, value)
        ctx.start()
        self.addCleanup(ctx.stop)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = self.home = Path(tmp.name)
        base = home / "release-old"
        base.mkdir()
        (base / "control.py").touch()
        (home / "current").symlink_to(base.name)
        for mod in (control,u):
            self.replace(mod,"HOME",home)
        self.replace(control,"BASE",base)
        self.replace(u,"LAUNCHER",base/"control.py")
        self.replace(u,"ROOT",home)
        self.replace(vault,"POLICY",home/"backup.json")
        self.replace(u,"trusted",lambda:True)
        self.replace(u,"listening",lambda:True)
        self.replace(u,"running",lambda:True)
        major, minor, patch_number, _ = u.version(control.VERSION)
        self.target = f"{major}.{minor}.{patch_number + 1}"
        self.replace(u,"installed",lambda: control.VERSION if control.release("current")=="release-old" else self.target)
        self.replace(u,"download",lambda *_:json.dumps([dict(tag_name="v"+self.target,draft=False)]))
        self.cfg={"node":"Z"}

    def send(self,op,**kwargs):
        raw=json.dumps(dict(action="system",operation=op,version=self.target,**kwargs)).encode()
        return json.loads(web.invoke(self.home,self.cfg,raw))

    def test_cln(self):
        cln=test_control.Commands()
        cln.setUp()
        self.addCleanup(cln.doCleanups)
        self.flow(cln.m,"cln")

    def test_lnd(self):
        client=test_lnd.Fixture()
        self.flow(lnd.LightningManager(client,self.home,"local"),"lnd")
        self.assertFalse(client.sent)

    def flow(self,manager,backend):
        manager.sync=lambda _:True
        self.cfg=dict(node=manager.snapshot().owner,backend=backend)
        (self.home/"config.json").write_text(json.dumps(self.cfg))
        self.replace(control,"site",lambda *_:manager)
        with sqlite3.connect(self.home/"control.sqlite") as db:
            db.execute("CREATE TABLE economic_settings(node TEXT,enabled INTEGER,rev INTEGER,due INTEGER)")
            db.execute("INSERT INTO economic_settings VALUES(?,1,0,100)",(self.cfg["node"],))
        db.close()
        with patch.object(u,"run") as runner:
            self.assertTrue(self.send("status")["trusted"])
            self.assertIn("error",self.send("review"))
            check=self.send("check"); self.assertEqual(check.get("version"),self.target,check)
            report=self.send("review")
            self.assertEqual(report["schedules"],["Advanced"])
            digest=report["digest"]
            self.assertIn("error",self.send("install",digest=digest,confirm=True))
            self.assertIn("error",self.send("pause",digest=digest))
            self.assertFalse(self.send("pause",digest=digest,confirm=True)["schedules"])
            self.assertIn("error",self.send("install",digest=digest))
            self.assertIn("error",self.send("install",digest="0"*64,confirm=True))
            runner.assert_not_called()
            self.assertTrue(self.send("install",digest=digest,confirm=True)["started"])
            self.assertEqual(runner.call_args.args[-2:],(self.target,digest))
            self.assertIn("--user",runner.call_args.args)
        self.signed_worker(digest)

    def signed_worker(self,digest):
        key=self.home/"key"
        pub=self.home/"key.pub"
        archive=self.home/"update"
        provision.run("openssl","genpkey","-algorithm","ED25519","-out",key)
        provision.run("openssl","pkey","-in",key,"-pubout","-out",pub)
        self.replace(u,"KEY",pub)
        with tarfile.open(archive,"w:gz") as tar:
            f=tarfile.TarInfo(f"zeus-control-{self.target}/control.py")
            body=b"UPDATE_FORMAT = 1\n"
            f.size=len(body)
            tar.addfile(f,io.BytesIO(body))
        sig=provision.run("openssl","pkeyutl","-sign","-inkey",key,"-rawin","-in",archive)
        def invoke(src,*args):
            if args==("--version",):return self.target
            self.assertEqual(args[-2:],("--reviewed",digest))
            new=self.home/"release-new"
            new.mkdir(exist_ok=True)
            (new/"control.py").touch()
            control.switch("previous","release-old")
            control.switch("current",new.name)
        with patch.object(u,"service") as service, patch.object(u,"invoke",invoke),patch.object(u,"health") as health:
            with patch.object(u,"download",side_effect=[sig,archive.read_bytes()+b"x"]):
                with self.assertRaises(ValueError):u.dashboard_worker(self.target,digest)
            service.assert_not_called()
            health.side_effect=[ValueError("test rollback"),None,None]
            self.replace(u,"download",lambda url,_:sig if url.endswith(".sig") else archive.read_bytes())
            with self.assertRaisesRegex(ValueError,"test rollback"):u.dashboard_worker(self.target,digest)
            self.assertEqual(control.release("current"),"release-old")
            self.assertEqual(self.send("status")["progress"]["state"],"failed")
            u.dashboard_worker(self.target,digest)
            self.assertEqual(control.release("current"),"release-new")
            self.assertEqual(u._record("dashboard-update.json")["state"],"installed")

    def test_backup_boundary(self):
        vault.POLICY.write_text(json.dumps(dict(node="other")))
        with patch.object(vault,"check",return_value=dict(saved=42,current=True,destination="private")) as check:
            self.assertIn("error",self.send("verifyBackup"))
            vault.POLICY.write_text(json.dumps(self.cfg))
            self.assertIn("error",self.send("createBackup"))
            check.assert_not_called()
            self.assertEqual(self.send("verifyBackup"),dict(saved=42,current=True))
            self.send("createBackup",confirm=True)
            check.assert_called_with(refresh=True,force=True)
