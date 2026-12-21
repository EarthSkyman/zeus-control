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
        results = {
            "getinfo": self.server.info,
            "getrawblockbyheight": dict(blockhash=self.server.checkpoint, block=header.hex()),
            "getchaininfo": dict(chain="main", ibd=self.server.ibd, headercount=980000, blockcount=980000),
            "listaddresses": dict(addresses=[dict(bech32="bc1q" + "a" * 38)]),
            "help": dict(help=[]),
            "listconfigs": dict(configs={}),
            "feerates": dict(perkw={"opening": 253}),
        }
        for k in "transactions channels peers nodes chainmoves forwards invoices".split():
            results["list" + k] = {k: []}
        results.update(
            listpeerchannels=dict(channels=[]), listfunds=dict(outputs=[]), listsendpays=dict(payments=[])
        )
        results["bkpr-listincome"] = dict(income_events=[])
        self.wfile.write(json.dumps(dict(jsonrpc="2.0", id=1, result=results[method])).encode() + b"\n\n")


@unittest.skipIf(os.getuid() == 0, "Installer requires a non-root operator")
class Install(unittest.TestCase):
    def setUp(self):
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
