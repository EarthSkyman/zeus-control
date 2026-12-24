"""Concurrent loopback installations with independent operator homes and fake nodes."""
from contextlib import ExitStack
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import instances
import provision
import test_install
import wizard


class InstanceTests(unittest.TestCase):
    def test_ports(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(provision, "ROOT", Path(tmp)):
            self.assertEqual(instances.read(), instances.Ports(8790, 8791))
            for bad in (8791, 0, 80, True, 9000.5, 65536, "8888"):
                with self.assertRaises(ValueError):
                    instances.Ports(bad)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                sock.listen()
                port = sock.getsockname()[1]
                with self.assertRaisesRegex(ValueError, "unavailable"):
                    wizard.change_port(port, 8791)
                self.assertEqual(instances.read(), instances.Ports())
            with patch.object(wizard.control, "HOME", Path(tmp)), patch.object(wizard, "service", return_value="active"):
                (Path(tmp) / "config.json").touch()
                with self.assertRaisesRegex(ValueError, "Stop"):
                    wizard.change_port(port, 8791)
                self.assertEqual(instances.read(), instances.Ports())

    def launch(self, fixture, port):
        fixture.proc = subprocess.Popen(
            [sys.executable, "-IBS", test_install.ROOT / "wizard.py", "dashboard"],
            env=fixture.env, stdout=subprocess.PIPE, text=True,
        )
        self.addCleanup(fixture.stop)
        fixture.host = f"127.0.0.1:{port}"
        self.assertIn("http://" + fixture.host, fixture.proc.stdout.readline())
        self.assertTrue(instances.owns_listener(str(fixture.proc.pid), port))

    def view(self, fixture, token, status):
        c = http.client.HTTPConnection(fixture.host, timeout=5)
        try:
            c.request("POST", "/api", '{"action":"view"}', {
                "Origin": "http://" + fixture.host,
                "Content-Type": "application/json",
                "Authorization": "Bearer " + token,
            })
            response = c.getresponse()
            self.assertEqual(response.status, status)
            if status == 200:
                self.assertEqual(json.loads(response.read())["alias"], fixture.server.info["alias"])
        finally:
            c.close()

    @unittest.skipIf(os.getuid() == 0, "Installer requires a non-root operator")
    def test_concurrent_dashboards(self):
        a, b = test_install.Install(), test_install.Install()
        with ExitStack() as stack:
            ports = []
            for _ in range(4):
                sock = stack.enter_context(socket.socket())
                sock.bind(("127.0.0.1", 0))
                ports.append(sock.getsockname()[1])
        for i, fixture in enumerate((a,b)):
            fixture.setUp()
            self.addCleanup(fixture.doCleanups)
            fixture.server.info.update(alias=f"Fixture {i}", id="02" + "ab"[i]*64)
            root = Path(fixture.env["HOME"]) / ".local/share/zeus-system"
            root.mkdir(mode=0o700, parents=True)
            with patch.object(provision, "ROOT", root):
                instances.Ports(ports[i], ports[i+2]).save()
            fixture.cli()
            fixture.token = (fixture.base / "token").read_text().strip()
            self.launch(fixture, ports[i])
        self.assertFalse(instances.owns_listener(str(a.proc.pid), ports[1]))
        self.view(a, b.token, 403)
        self.view(b, a.token, 403)
        self.view(a, a.token, 200)
        a.stop()
        self.view(b, b.token, 200)
        self.launch(a, ports[0])
        self.view(a, a.token, 200)
