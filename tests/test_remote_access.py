"""Remote Setup policy and HTTP boundaries with synthetic Tailscale identities."""
import http.client
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

import access
import control
import remote_access as remote
import web
import wizard

HOST = "100.72.0.2"
IP = "100.72.0.3"
NODE = "02" + "f" * 64


def tail(*args):
    if args == ("status", "--json"):
        return dict(BackendState="Running", Self=dict(ID="host", TailscaleIPs=[HOST]),
                    Peer=dict(a=dict(ID="phone", HostName="lab", UserID=9, TailscaleIPs=[IP]),
                              b=dict(ID="tagged", UserID=9, Tags=["tag:lab"], TailscaleIPs=["100.72.0.4"])))
    assert args == ("whois", "--json", IP)
    return dict(Node=dict(StableID="phone", User=9, Addresses=[IP+"/32"]), UserProfile=dict(ID=9))


class Remote(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.password = "synthetic dashboard password"
        (self.home/"password").write_bytes(access.record(self.password, self.password))
        self.req = dict(action="remote_save", confirm=True, node=NODE, revision="", port=8790,
                        host=HOST, identity="host", devices=[[IP, "phone", 9]])
        action = patch.object(remote, "tail", side_effect=tail)
        self.tail = action.start()
        self.addCleanup(action.stop)

    def test_setup_both_backends(self):
        with patch.object(control, "HOME", self.home), patch.object(control, "BASE", self.home/"current"), \
             patch("wizard.updater.listening", return_value=False), patch.object(remote, "bind"), \
             patch("wizard.instances.read", return_value=wizard.instances.Ports()):
            for backend in ("cln", "lnd"):
                (self.home/"config.json").write_text(json.dumps(dict(node=NODE, backend=backend)))
                before = wizard.perform(dict(action="remote"))
                self.assertFalse(before["enabled"])
                self.assertEqual(len(before["peers"]), 1)
                saved = wizard.perform(self.req)
                self.assertTrue(saved["enabled"] and saved["peers"][0]["selected"])
                self.assertFalse(saved["active"])
                self.assertEqual((self.home/remote.POLICY).stat().st_mode & 0o777, 0o600)
                with self.assertRaises(ValueError):
                    wizard.perform(self.req)
                with patch.object(remote, "inventory", side_effect=FileNotFoundError):
                    off = wizard.perform(dict(self.req, revision=saved["revision"], devices=[]))
                    self.assertFalse(off["enabled"])
                    self.assertIn("Install Tailscale", off["warning"])

    def test_refusals(self):
        for changes in (dict(confirm=False), dict(node="other"), dict(host="0.0.0.0"), dict(port=8791),
                        dict(identity="different"), dict(devices=[[IP, "new", 9]]),
                        dict(devices=[[IP, "phone", 12]])):
            with self.assertRaises(ValueError):
                remote.configure(self.home, NODE, 8790, dict(self.req, **changes))
        with patch.object(remote, "bind", side_effect=OSError), self.assertRaisesRegex(ValueError, "bind"):
            remote.configure(self.home, NODE, 8790, self.req)
        (self.home/"password").unlink()
        with self.assertRaisesRegex(ValueError, "password"):
            remote.configure(self.home, NODE, 8790, self.req)
        self.assertFalse(remote.policy(self.home))

    def test_bind_and_identity(self):
        with socket.socket() as sock, self.assertRaises(ValueError):
            remote.bind(sock, "0.0.0.0", 8790)
        self.assertTrue(remote.verified(IP, ["phone", 9]))
        for field in ({"Expired":True}, {"Tags":["tag:lab"]}, {"Addresses":[]}, {"StableID":"other"}):
            who = tail("whois", "--json", IP)
            who["Node"].update(field)
            self.tail.side_effect = lambda *args: who
            self.assertFalse(remote.verified(IP, ["phone", 9]))

    def test_restricted_http(self):
        with patch.object(remote, "bind", side_effect=lambda sock, host, port: sock.bind((host, port))), \
             remote.Tailnet(("127.0.0.1", 0), web.UI) as server:
            server.home = self.home
            server.saved = dict(node=NODE, revision="a", identity="host", host=HOST, devices={"127.0.0.1":["phone",9]})
            policy = self.home/remote.POLICY
            policy.write_text(json.dumps(server.saved))
            server.host = HOST+":8790"
            server.invoke = lambda raw: b"{}"
            server.sessions = access.Sessions(self.home/"password", NODE)
            self.tail.side_effect = lambda *args: dict(Node=dict(StableID="phone", User=9,
                Addresses=["127.0.0.1/32"]), UserProfile=dict(ID=9))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            def call(path, body=None, token="", origin="http://"+server.host):
                conn = http.client.HTTPConnection(*server.server_address, timeout=6)
                try:
                    conn.request("GET" if body is None else "POST", path,
                                 json.dumps(body) if body is not None else None,
                                 {"Host":server.host, "Content-Type":"application/json",
                                  "Origin":origin,"Authorization":"Bearer "+token})
                    r = conn.getresponse()
                    return r.status, r.read()
                finally:
                    conn.close()
            try:
                self.assertEqual(call("/")[0], 200)
                for path in ("/api/v1/openapi.json", "/zeus_mcp.py", "/wizard.js"):
                    self.assertEqual(call(path)[0], 403)
                self.assertEqual(call("/api", {}, "t"*43)[0], 403)
                login = dict(password=self.password)
                self.assertEqual(call("/login", login, origin="http://other")[0], 403)
                token = json.loads(call("/login", login)[1])["token"]
                for req in (dict(action="api_keys"), dict(_v1="view")):
                    self.assertEqual(call("/api", req, token)[0], 403)
                self.assertEqual(call("/api", dict(action="view"), token)[0], 200)
                policy.unlink()
                self.assertEqual(call("/api", dict(action="view"), token)[0], 403)
            finally:
                server.shutdown()
