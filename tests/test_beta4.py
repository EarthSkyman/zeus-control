"""Offline checks for the native Beta 4 workflow."""

import http.client
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import access
import backend
import bridge
import preferences
import provision
import updater
import test_install


class Beta4(unittest.TestCase):
    def login_fixture(self):
        fixture = test_install.Install()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.start()
        p = fixture.base / "password"
        password = "a local password for tests only"
        p.write_bytes(access.record(password, password))
        self.assertNotIn(password.encode(), p.read_bytes())

        def post(url, body, token="", origin=None):
            conn = http.client.HTTPConnection(fixture.host, timeout=12)
            try:
                conn.request(
                    "POST",
                    url,
                    json.dumps(body),
                    {
                        "Origin": origin or "http://" + fixture.host,
                        "Content-Type": "application/json",
                        "Authorization": "Bearer " + token,
                    },
                )
                resp = conn.getresponse()
                return resp.status, resp.read()
            finally:
                conn.close()

        return fixture, password, p, post

    def test_enable_settings_in_dashboard(self):
        import time
        fixture, password, path, post = self.login_fixture()
        record = path.read_bytes()
        session = json.loads(post("/login", dict(password=password, remember=True))[1])["token"]
        def view():
            return json.loads(post("/api", dict(action="view"), session)[1])
        self.assertNotIn("settings_opt_in", view())
        target = Path(fixture.env["HOME"])/".lightning/bitcoin/config"
        fixture.server.configs = {"lightning-dir": dict(value_str=str(target.parent.parent))}
        self.assertEqual(view()["settings_opt_in"], "local")
        req = dict(enable_settings=session, current=password, node=test_install.PIN, confirm=True)
        self.assertEqual(post("/login", req, origin="http://example.invalid")[0], 403)
        for token in ("", fixture.token, "unrelated"):
            self.assertEqual(post("/login", dict(req, enable_settings=token))[0], 401)
        for change in (dict(confirm=False), dict(settings_host="/tmp/other"), dict(include_config="other")):
            self.assertEqual(post("/login", dict(req, **change))[0], 400)
        self.assertEqual(post("/login", dict(req, node="unknown"))[0], 409)
        self.assertEqual(post("/login", dict(req, current=password+"x"))[0], 403)
        self.assertFalse(target.exists())
        # test_password_backoff checks both sides of the one-second boundary
        # with a controlled clock. A real verification can itself take longer.
        time.sleep(1.2)
        self.assertEqual(post("/login", req), (200, b"{}"))
        after = view()
        self.assertTrue(after["manage_options"])
        self.assertNotIn("settings_opt_in", after)
        self.assertEqual(len(after["bundled"]), 12)
        self.assertFalse(after["can_restart"])
        self.assertEqual(post("/login", req)[0], 409)
        self.assertEqual(path.read_bytes(), record)
        self.assertEqual(target.read_text().count("include "), 1)
        self.assertNotIn("setconfig", fixture.server.calls)

    def test_change_dashboard_password(self):
        fixture, password, path, post = self.login_fixture()
        def login(value, remember=False):
            code, raw = post("/login", dict(password=value, remember=remember))
            self.assertEqual(code, 200)
            return json.loads(raw)["token"]

        key, device = login(password), login(password, True)
        new = "a new synthetic password"
        change = dict(change_password=device, current=password, new=new, repeat=new)
        self.assertEqual(post("/login", change, origin="http://example.invalid")[0], 403)
        for invalid in ("", fixture.token, "unrelated"):
            self.assertEqual(post("/login", dict(change, change_password=invalid))[0], 401)
        self.assertEqual(post("/login", dict(change, repeat="no"))[0], 403)
        self.assertEqual(post("/login", change), (200, b"{}"))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(new.encode(), path.read_bytes())
        self.assertFalse((fixture.base/"remembered-devices.json").exists())
        self.assertEqual(post("/login", change)[0], 401)
        for stale in (key, device):
            self.assertEqual(post("/api", dict(action="view"), stale)[0], 403)
        for valid in (login(new), fixture.token):
            self.assertEqual(post("/api", dict(action="view"), valid)[0], 200)
        self.assertEqual(post("/login", dict(password=password))[0], 403)

    def test_password_sign_in(self):
        fixture, password, p, post = self.login_fixture()
        self.assertEqual(
            post("/login", dict(password=password), origin="http://example.invalid")[0],
            403,
        )
        code, raw = post("/login", dict(password=password))
        self.assertEqual(code, 200)
        key = json.loads(raw)["token"]
        self.assertNotEqual(key, fixture.token)
        self.assertEqual(post("/api", dict(action="view"), key)[0], 200)
        code, raw = post("/login", dict(password=password, remember=True))
        self.assertEqual(code, 200)
        device = json.loads(raw)["token"]
        logout = dict(logout=device, everywhere=True)
        self.assertEqual(post("/login", logout, origin="http://example.invalid")[0], 403)
        self.assertEqual(post("/api", dict(action="view"), device)[0], 200)
        self.assertEqual(post("/login", logout)[0], 200)
        self.assertEqual(post("/api", dict(action="view"), device)[0], 403)
        self.assertEqual(post("/api", dict(action="view"), key)[0], 403)
        self.assertEqual(post("/api", dict(action="view"), fixture.token)[0], 200)
        key = json.loads(post("/login", dict(password=password))[1])["token"]
        p.write_bytes(access.record(password, password))
        self.assertEqual(post("/api", dict(action="view"), key)[0], 403)
        self.assertEqual(post("/login", dict(password=password + "x"))[0], 403)

    def test_password_backoff(self):
        # The limit is measured between starts. On slow CPUs even a single
        # scrypt verification may take more than the first one-second window.
        with tempfile.TemporaryDirectory() as t, patch.object(access, "time") as clock:
            path = Path(t) / "password"
            path.write_bytes(access.record("correct password", "correct password"))
            sessions = access.Sessions(path)
            clock.monotonic.return_value = 100
            with self.assertRaisesRegex(ValueError, "Incorrect"):
                sessions.login("incorrect password")
            clock.monotonic.return_value = 100.99
            with self.assertRaisesRegex(ValueError, "Wait"):
                sessions.login("correct password")
            clock.monotonic.return_value = 101
            token = sessions.login("correct password").encode()
            self.assertTrue(sessions.valid(token))
            clock.monotonic.return_value = 101 + 8 * 3600
            self.assertFalse(sessions.valid(token))

    def test_password_policy(self):
        for v, w in [
            ("x", "x"),
            ("a longer test password", "bad"),
            (" " * 15, " " * 15),
        ]:
            with self.assertRaises(ValueError):
                access.record(v, w)

    def test_choices(self):
        with (
            tempfile.TemporaryDirectory() as t,
            patch.object(Path, "home", return_value=Path(t)),
        ):
            d = Path(t) / ".bitcoin"
            d.mkdir()
            (d / "bitcoin.conf").write_text(
                "rpcport=2345\nrpcpassword=redacted\n[test]\nrpcport=3333"
            )
            (d / ".cookie").write_text("private")
            self.assertIn(dict(path=str(d), port=2345), backend.discover())
            port, conf, cmd = backend.settings(
                dict(backend="local", rpcport=2345, datadir=t + "/.bitcoin")
            )
            self.assertIn("rpccookiefile=", conf)
            self.assertNotIn("private", conf)
            self.assertEqual((port, cmd), (2345, None))
            self.assertNotIn("redacted", str(backend.discover()))

    def test_backend(self):
        chain = dict(
            chain="main", initialblockdownload=False, blocks=999999, pruned=False
        )

        def rpc(method, *args):
            if method == "getblockhash":
                self.assertEqual(args, ("961640",))
                return bridge.CHECKPOINT.encode()
            return json.dumps(chain).encode()

        backend.validate(rpc)
        with self.assertRaises(ValueError):
            backend.validate(lambda m, *a: b"bad" if a else rpc(m))
        for field, v in [
            ("pruned", True),
            ("chain", "regtest"),
            ("initialblockdownload", True),
            ("blocks", 0),
        ]:
            with patch.dict(chain, {field: v}), self.assertRaises(ValueError):
                backend.validate(rpc)

    def test_tunnel(self):
        args = dict(
            backend="remote",
            rpcport=8332,
            rpcuser="alice",
            rpcpassword="rpc-secret",
            host="knots",
        )
        port, conf, cmd = backend.settings(args)
        self.assertIn("127.0.0.1:18442:127.0.0.1:8332", cmd)
        self.assertIn("-oStrictHostKeyChecking=yes", cmd)
        self.assertNotIn("rpc-secret", str(cmd))
        self.assertIn("rpcport=18442", conf)
        self.assertNotIn("rpc-secret", provision.config(dict(args, alias="Test")))
        for key, value in [
            ("rpcpassword", ""),
            ("rpcuser", "a\nb"),
            ("host", "-bad"),
            ("rpcport", "66000"),
            ("host", "a example"),
        ]:
            with self.assertRaises(ValueError):
                backend.settings(args | {key: value})

    def test_storage(self):
        with tempfile.TemporaryDirectory() as t:
            drive = Path(t) / "drive one"
            drive.mkdir()
            line = (
                "1 2 3:4 / " + str(drive).replace(" ", r"\040") + " rw - ext4 /dev/x rw"
            )
            with (
                patch.object(Path, "read_text", return_value=line),
                patch.object(Path, "home", return_value=Path(t)),
            ):
                self.assertIn(str(drive), preferences.volumes())
                folder = preferences.destination(dict(targetDrive=str(drive)), "target")
                self.assertEqual(Path(folder).stat().st_mode & 0o777, 0o700)
            with (
                patch.object(preferences, "volumes", return_value=[]),
                self.assertRaises(ValueError),
            ):
                preferences.destination(dict(keysDrive=t), "keys")

    def test_startup(self):
        with patch.object(
            preferences, "run", side_effect=[b"", b"yes", b"", b"no"]
        ) as run:
            preferences.startup(True)
            preferences.startup(False)
            self.assertEqual(run.call_args_list[0].args[1], "enable-linger")
            self.assertEqual(run.call_args_list[2].args[1], "disable-linger")
        with (
            patch.object(preferences, "run", side_effect=ValueError),
            self.assertRaises(ValueError),
        ):
            preferences.startup(True)

    def test_repository_fallback_enforces_signature(self):
        missing = urllib.error.HTTPError("url", 404, "missing", {}, None)
        with (
            tempfile.TemporaryDirectory() as t,
            patch.object(updater, "installed", return_value="0.2.0-beta"),
            patch.object(updater, "trusted", return_value=True),
            patch.object(updater, "KEY", Path("packaging/release.pem")),
            patch.object(
                updater, "download", side_effect=[missing, b"invalid", b"data"]
            ) as get,
        ):
            with self.assertRaises(ValueError):
                updater.signed_source(Path(t), "0.3.0-beta")
            self.assertIn("refs/heads/downloads/beta-3", get.call_args_list[-1].args[0])
            self.assertFalse((Path(t) / "zeus-control-0.3.0-beta").exists())
