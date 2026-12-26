"""Exercise the distributed installer with a synthetic Unix RPC endpoint."""

import http.client
import json
import os
from pathlib import Path
import signal
import socketserver
import subprocess
import tempfile
import threading
import time
import unittest

import bridge

ROOT = Path(__file__).resolve().parents[1]
PIN = "02" + "a" * 64


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline()
        if not line:
            return
        req = json.loads(line)
        method = req["method"]
        self.server.calls.append(method)
        header = bytearray(164)
        header[68:72] = int(time.time()).to_bytes(4, "little")
        if method=="newaddr":
            assert req["params"]=={"addresstype":"bech32"}
            self.server.addresses=[dict(bech32="bc1q"+"a"*38)]
        results = {
            "plugin":dict(plugins=[dict(name="/usr/libexec/c-lightning/plugins/funder",active=True)]),
            "newaddr":dict(bech32="bc1q"+"a"*38),
            "getinfo": self.server.info,
            "getrawblockbyheight": dict(blockhash=self.server.checkpoint, block=header.hex()),
            "getchaininfo": dict(chain="main", ibd=self.server.ibd, headercount=980000, blockcount=980000),
            "listaddresses": dict(addresses=self.server.addresses),
            "help": dict(help=getattr(self.server, "commands", [])),
            "listconfigs": dict(configs=self.server.configs),
            "feerates": dict(perkw={"opening": 253}),
        }
        for k in "transactions channels peers nodes chainmoves forwards invoices".split():
            results["list" + k] = {k: []}
        results.update(
            listpeerchannels=dict(channels=[]), listfunds=dict(outputs=[]), listsendpays=dict(payments=[])
        )
        results.update(getattr(self.server, "migration_evidence", {}))
        results["bkpr-listincome"] = dict(income_events=[])
        self.wfile.write(json.dumps(dict(jsonrpc="2.0", id=1, result=results[method])).encode() + b"\n\n")


@unittest.skipIf(os.getuid() == 0, "Installer requires a non-root operator")
class Install(unittest.TestCase):
    def setUp(self):
        # Match the operator process even in containers with a permissive umask.
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.env = dict(os.environ, HOME=str(home))
        self.base = home / ".local/share/zeus-control"
        self.launch = self.base / "zeus-control"
        sock = home / ".lightning/bitcoin/lightning-rpc"
        sock.parent.mkdir(parents=True)
        s = self.server = socketserver.UnixStreamServer(str(sock), Handler)
        s.calls, s.checkpoint, s.ibd = [], bridge.CHECKPOINT, False
        s.addresses=[dict(bech32="bc1q"+"a"*38)]
        s.configs={}
        s.info = dict(
            id=PIN,
            alias="Fixture",
            version=bridge.VERSION,
            network="bitcoin",
            blockheight=980000,
            our_features=dict(init=hex(1 << 512)),
        )
        threading.Thread(target=s.serve_forever, kwargs=dict(poll_interval=0.02), daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)

    def cli(self, *args, ok=True):
        p = subprocess.run([ROOT / "install.sh", *args], env=self.env, capture_output=True, timeout=15)
        self.assertEqual(p.returncode == 0, ok, p.stderr)

    def start(self):
        self.cli()
        self.proc = subprocess.Popen(
            [self.launch, "serve", "--port", "0"], env=self.env, stdout=subprocess.PIPE
        )
        self.addCleanup(self.stop)
        self.host = self.proc.stdout.readline().decode().strip().split("//")[1]
        self.token = (self.base / "token").read_text().strip()

    def stop(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGINT)
            self.proc.wait(timeout=5)
        self.proc.stdout.close()

    def test_bookkeeper_dependency(self):
        self.cli()
        cfg = json.loads((self.base / "config.json").read_text())
        manager = bridge.site(cfg, self.base)
        self.server.commands = [dict(command="bkpr-listincome [consolidate_fees]")]
        with self.assertRaisesRegex(ValueError, "SQL plugin"):
            manager.rpc("bkpr-listincome", consolidate_fees=True)
        self.assertNotIn("bkpr-listincome", self.server.calls)
        self.server.commands.append(dict(command="sql query"))
        self.assertEqual(manager.rpc("bkpr-listincome"), {"income_events": []})

    def test_automatic_management(self):
        target=Path(self.env["HOME"])/".lightning/bitcoin/config"
        self.server.configs={"lightning-dir":dict(value_str=str(target.parent.parent))}
        self.server.addresses=[]
        self.cli("check")
        self.assertFalse(target.exists())
        self.assertNotIn("newaddr",self.server.calls)
        self.server.ibd=True
        self.cli(ok=False)
        self.assertNotIn("newaddr",self.server.calls)
        self.server.ibd=False
        self.cli()
        self.assertEqual(self.server.calls.count("newaddr"),1)
        cfg=json.loads((self.base/"config.json").read_text())
        self.assertTrue(cfg["manage_options"])
        self.assertEqual(target.read_text(),f"include {self.base}/options.conf\n")
        self.assertNotIn("disable-plugin=", (self.base/"options.conf").read_text())
        manager=bridge.site(cfg,self.base)
        view=manager.handle(dict(action="view"))
        self.assertEqual(len(view["bundled"]),12)
        funder=view["bundled"][0]
        self.assertTrue(funder["active"] and funder["enabled"])
        args=dict(action="plugin",name="funder",enabled=True,fields=funder["values"]|
                  {"funder-policy":"match","funder-policy-mod":30,"funder-lease-requests-only":False})
        with self.assertRaises(ValueError):
            manager.handle(args)
        safety=dict(action="safety",enabled=False)
        manager.handle(dict(safety,id=manager.handle(safety)["id"]))
        manager.handle(dict(args,id=manager.handle(args)["id"],confirm="ENABLE"))
        text=(self.base/"options.conf").read_text()
        self.assertIn("funder-policy-mod=30",text)
        self.assertNotIn("disable-plugin=",text)
        self.assertEqual((self.base/"options.conf").stat().st_mode & 0o777,0o600)
        self.cli("update")
        self.assertEqual(target.read_text().count("include "),1)
        self.assertEqual((self.base/"options.conf").read_text(),text)

    def test_existing_config_and_external_disable(self):
        conf=Path(self.env["HOME"])/"custom"
        original=b"alias=Node\ndisable-plugin=offers"
        conf.write_bytes(original)
        self.server.configs={"conf":dict(value_str=str(conf)),
            "alias":dict(value_str="Node",source=str(conf)+":1"),
            "disable-plugin":dict(values_str=["offers"],sources=[str(conf)+":2"])}
        self.cli()
        self.assertTrue(conf.read_bytes().startswith(original+b"\n"))
        self.assertEqual((self.base/"config.before-zeus").read_bytes(),original)
        m=bridge.site(json.loads((self.base/"config.json").read_text()),self.base)
        self.assertTrue(next(x for x in m.settings.plugins() if x["name"]=="offers")["conflict"])
        self.assertEqual(next(x for x in m.settings.view() if x["key"]=="alias")["mode"],"Read only")

    def test_symlink_and_explicit_read_only(self):
        conf=Path(self.env["HOME"])/"custom"
        victim=conf.with_name("other")
        victim.write_text("unchanged")
        conf.symlink_to(victim)
        self.server.configs={"conf":dict(value_str=str(conf))}
        self.cli("--manage-options",ok=False)
        self.cli("--read-only")
        self.assertFalse(json.loads((self.base/"config.json").read_text())["manage_options"])
        self.assertEqual(victim.read_text(),"unchanged")

    def test_opt_in_and_upgrade(self):
        import access, control, wizard, web
        from unittest.mock import patch
        target = Path(self.env["HOME"])/".lightning/bitcoin/config"
        target.write_text("alias=Fixture\n")
        self.server.configs = {"lightning-dir": dict(value_str=str(target.parent.parent))}
        self.cli("--read-only")
        binding = self.base/"config.json"
        old = json.loads(binding.read_text())
        password = self.base/"password"
        record = access.record("fixture login", "fixture login")
        password.write_bytes(record)
        self.cli("update")
        self.assertEqual(json.loads(binding.read_text()), old)
        self.assertEqual(target.read_text(), "alias=Fixture\n")
        args = dict(node=PIN, confirm=True)
        with patch.object(control, "HOME", self.base), patch.object(control, "BASE", (self.base/"current").resolve()):
            for bad in (dict(args, node="unknown"), dict(args, confirm=False)):
                with self.assertRaises(ValueError):
                    wizard.enable_settings(bad)
            with patch.object(control, "discover", return_value=None), self.assertRaisesRegex(ValueError, "writable native"):
                wizard.enable_settings(args)
            self.assertEqual((self.base/"options.conf").read_text(), "")
            wizard.enable_settings(args)
            with self.assertRaises(ValueError):
                wizard.enable_settings(args)
        self.assertEqual((self.base/"config.before-zeus").read_text(), "alias=Fixture\n")
        self.assertEqual(target.read_text(), f"alias=Fixture\ninclude {self.base}/options.conf\n")
        view = json.loads(web.invoke(self.base, old, b'{"action":"view"}'))
        self.assertTrue(view["manage_options"])
        self.assertEqual(len(view["bundled"]), 12)
        self.assertFalse(view["can_restart"])
        self.cli("update")
        self.assertTrue(json.loads(binding.read_text())["manage_options"])
        self.assertEqual(password.read_bytes(), record)
        self.assertEqual(target.read_text().count("include "), 1)

    def test_lnd_settings_cannot_attach_cln_config(self):
        import wizard, control
        from unittest.mock import patch
        self.base.mkdir(parents=True)
        binding = self.base/"config.json"
        binding.write_text(json.dumps(dict(node=PIN, backend="lnd", manage_options=False)))
        with patch.object(control, "HOME", self.base), patch.object(control, "discover") as discover:
            with self.assertRaisesRegex(ValueError, "cannot add"):
                wizard.enable_settings(dict(node=PIN,confirm=True))
            with self.assertRaisesRegex(ValueError, "cannot add"):
                control.enable_settings(dict(node=PIN, confirm=True), expected=json.loads(binding.read_text()))
            discover.assert_not_called()
        self.assertFalse((self.base/"options.conf").exists())

    def test_host_opt_in(self):
        import access, control, integration, web
        from unittest.mock import patch
        self.cli("--read-only")
        binding = self.base/"config.json"
        old = json.loads(binding.read_text())
        old["pending_settings_host"] = str(self.base/"unavailable.sock")
        binding.write_text(json.dumps(old))
        (self.base/"password").write_bytes(access.record("fixture login", "fixture login"))
        def view():
            return json.loads(web.invoke(self.base, old, b'{"action":"view"}'))
        before = view()
        self.assertEqual(before["settings_opt_in"], "host")
        self.assertFalse(before["manage_options"] or before["bundled"] or before["can_restart"])
        req = dict(node=PIN, confirm=True)
        info = dict(pid=1, instance="fixture", service="test.service", text=integration.initial(),
                    installed=["funder"], external=[])
        with patch.object(control, "HOME", self.base), patch.object(control, "BASE", (self.base/"current").resolve()):
            with self.assertRaisesRegex(ValueError, "changed"):
                control.enable_settings(req, expected=dict(old, socket="different"))
            with self.assertRaisesRegex(ValueError, "unavailable"):
                control.enable_settings(req, expected=old)
            self.assertEqual(json.loads(binding.read_text()), old)
            with patch.object(integration.HostOptions, "request", return_value=info) as rpc:
                control.enable_settings(req, expected=old)
                after = view()
                self.assertTrue(after["manage_options"] and after["can_restart"])
                self.assertEqual(len(after["bundled"]), 12)
                self.assertNotIn("settings_opt_in", after)
                self.assertEqual([c.args for c in rpc.call_args_list], [("read",), ("read",)])
                other = dict(integration.host_binding(old), settings_host="other")
                binding.write_text(json.dumps(other))
                self.assertFalse(view()["manage_options"])
        self.assertFalse((self.base/"options.conf").read_text())

    def test_host_management_fails_closed(self):
        import web
        self.cli("--read-only")
        cfg = json.loads((self.base/"config.json").read_text())
        cfg["settings_host"] = str(self.base/"unavailable.sock")
        view = json.loads(web.invoke(self.base, cfg, b'{"action":"view"}'))
        self.assertTrue(view["settings_unavailable"])
        self.assertFalse(view["manage_options"] or view["bundled"] or view["can_restart"])

    def test_check(self):
        self.cli("check", "--node", PIN)
        self.assertFalse(self.base.exists())
        self.cli("check", "--node", "03" + "b" * 64, ok=False)
        self.server.ibd = True
        self.cli(ok=False)
        self.server.ibd = False
        self.server.checkpoint = "0" * 64
        self.cli(ok=False)
        self.server.checkpoint = bridge.CHECKPOINT
        self.server.info["version"] = "other"
        self.cli(ok=False)
        self.assertFalse(self.launch.exists())

    def test_runner_update_and_rollback(self):
        import sqlite3
        from types import SimpleNamespace
        import plugins
        from contextlib import closing
        self.cli()
        node = SimpleNamespace(owner=PIN, caps={}, channels={})
        with closing(sqlite3.connect(self.base/"control.sqlite")) as db:
            for rev, op in enumerate(("install","configure","enable")):
                plugins.manage(db,node,dict(node=PIN,action="plugin_change",revision=rev,
                               confirm=True,operation=op,plugin="liquidity-band",threshold=17))
        for action in ("update","rollback"):
            self.cli(action)
            installed = self.base/"current"
            self.assertEqual((installed/"plugin_runner.py").read_bytes(),(ROOT/"plugin_runner.py").read_bytes())
            with closing(sqlite3.connect(self.base/"control.sqlite")) as db:
                self.assertEqual(plugins.panels(db,node)[0]["threshold"],17)
        self.assertFalse(set(self.server.calls) & bridge.WRITES)

    def test_guardrails(self):
        self.cli()
        cfg = json.loads((self.base / "config.json").read_text())
        manager = bridge.site(cfg, self.base)
        self.assertIsNone(manager.settings.path)
        with self.assertRaises(ValueError):
            manager.rpc("close", id="a" * 64, unilateraltimeout=1)
        with self.assertRaises(ValueError):
            manager.rpc("sendpay", route=[{"id": "other"}])
        with self.assertRaises(ValueError):
            manager.rpc("withdraw")
        with self.assertRaises(ValueError):
            bridge.bounded_request(cfg["socket"], (0, 0), "getinfo", {})
        self.server.ibd = True
        with self.assertRaises(bridge.Syncing):
            manager.rpc("fundchannel")
        self.assertFalse(set(self.server.calls) & bridge.WRITES)

    def test_rollback_rejects_live_work(self):
        import sqlite3
        self.cli()
        self.cli("update")
        current=(self.base/"current").resolve()
        with sqlite3.connect(self.base/"control.sqlite") as db:
            db.execute("CREATE TABLE jobs (body TEXT)")
            for body in [dict(status="pending"), dict(status="settled",queue=dict(ids=["x"]))]:
                db.execute("DELETE FROM jobs")
                db.execute("INSERT INTO jobs VALUES (?)", (json.dumps(body),))
                db.commit()
                self.cli("rollback",ok=False)
                self.assertEqual((self.base/"current").resolve(),current)
            db.execute("DELETE FROM jobs")
            db.execute("CREATE TABLE economic_settings (enabled INTEGER)")
            db.execute("INSERT INTO economic_settings VALUES (2)")
            db.commit()
            self.cli("rollback",ok=False)
        self.assertEqual((self.base/"current").resolve(),current)

    def test_restricted_loopback_health(self):
        import errno
        import updater
        from unittest.mock import patch
        self.start()
        port = int(self.host.split(":")[1])
        with patch.object(updater,"HOME",self.base), patch.object(updater,"running",return_value=True), \
                patch.object(updater.instances,"read",return_value=updater.instances.Ports(port,8891)), \
                patch.object(updater,"service",return_value=str(self.proc.pid)) as service, \
                patch.object(updater.http.client.HTTPConnection,"request",side_effect=OSError(errno.EHOSTUNREACH,"blocked")):
            updater.health()
            self.assertFalse(updater.local_health(port+1))
            service.return_value = str(os.getpid())
            self.assertFalse(updater.local_health(port))
            self.assertFalse((self.base/"update-health.sock").exists())

    def test_http_and_lifecycle(self):
        self.start()
        self.cli("update", ok=False)

        def view(code, **extra):
            c = http.client.HTTPConnection(self.host, timeout=5)
            headers = {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.token,
                "Origin": "http://" + self.host,
            }
            c.request("POST", "/api", '{"action":"view"}', headers | extra)
            r = c.getresponse()
            self.assertEqual(r.status, code)
            return r.read()

        view(403, Origin="http://invalid")
        view(403, Authorization="")
        view(403, Host="invalid")
        data = json.loads(view(200))
        self.assertTrue(data.get("safe"), data.get("error"))
        self.assertFalse(data["can_restart"])
        self.assertTrue(data["sync"])
        self.server.ibd = True
        self.assertFalse(json.loads(view(200))["sync"])
        self.server.ibd = False
        self.server.info["id"] = "03" + "b" * 64
        self.assertIn("error", json.loads(view(200)))
        self.server.info["id"] = PIN
        self.stop()
        journal = self.base / "control.sqlite"
        before = journal.read_bytes()
        first = (self.base / "current").resolve()
        self.cli("update")
        self.assertNotEqual(first, (self.base / "current").resolve())
        self.cli("rollback")
        self.assertEqual(first, (self.base / "current").resolve())
        self.cli("rotate-token")
        self.assertNotEqual(self.token, (self.base / "token").read_text().strip())
        self.cli("uninstall")
        self.assertFalse(self.launch.exists())
        self.cli()
        self.assertEqual(before, journal.read_bytes())
        self.assertFalse(set(self.server.calls) & bridge.WRITES)
