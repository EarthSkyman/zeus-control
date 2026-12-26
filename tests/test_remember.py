"""Private, expiring dashboard sessions, independent of the Lightning backend."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import access


class Remember(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "password"
        self.password = "synthetic dashboard password"
        self.path.write_bytes(access.record(self.password, self.password))
        self.sessions = access.Sessions(self.path, "node-a")

    def test_expiry_restart_and_binding(self):
        with patch("access.time.time", return_value=1000) as clock:
            key = self.sessions.login(self.password, True).encode()
            store = self.sessions.devices
            self.assertEqual(store.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(key, store.read_bytes())
            self.assertNotIn(self.password.encode(), store.read_bytes())
            self.assertFalse(access.Sessions(self.path, "node-b").valid(key))
            restarted = access.Sessions(self.path, "node-a")
            clock.return_value += 30 * 86400 - 1
            self.assertTrue(restarted.valid(key))
            clock.return_value += 1
            self.assertFalse(restarted.valid(key))

    def test_revocation(self):
        a,b = [self.sessions.login(self.password, True) for _ in range(2)]
        tab = self.sessions.login(self.password)
        with self.assertRaises(ValueError):
            self.sessions.logout("invalid", True)
        self.sessions.logout(a, False)
        self.assertFalse(self.sessions.valid(a.encode()))
        self.assertTrue(self.sessions.valid(b.encode()))
        self.sessions.logout(tab, True)
        for key in (tab,b):
            self.assertFalse(self.sessions.valid(key.encode()))

    def test_default_and_reset(self):
        with self.assertRaises(ValueError):
            self.sessions.login(self.password, "false")
        tab = self.sessions.login(self.password)
        self.assertFalse(self.sessions.devices.exists())
        key = self.sessions.login(self.password, True)
        self.path.write_bytes(access.record(self.password, self.password))
        for token in (tab,key):
            self.assertFalse(self.sessions.valid(token.encode()))
        self.sessions.devices.write_text("invalid")
        self.assertFalse(self.sessions.valid(key.encode()))

    def test_change_requires_both_session_and_current_password(self):
        new = "a different test password"
        key = self.sessions.login(self.password)
        before = self.path.read_bytes()
        with self.assertRaises(access.SessionExpired):
            self.sessions.change_password("wrong", self.password, new, new)
        for value, repeat in [(new, "x"), ("x", "x"), (self.password, self.password),
                              (" " * 12, " " * 12), ("a" * 257, "a" * 257)]:
            with self.assertRaises(ValueError):
                self.sessions.change_password(key, self.password, value, repeat)
        with patch("access.time.monotonic", return_value=100):
            with self.assertRaisesRegex(ValueError, "Incorrect"):
                self.sessions.change_password(key, "a wrong password", new, new)
            with self.assertRaisesRegex(ValueError, "Wait"):
                self.sessions.change_password(key, self.password, new, new)
            with self.assertRaisesRegex(ValueError, "Wait"):
                self.sessions.login(self.password)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(self.sessions.valid(key.encode()))

    def test_password_write_failure_keeps_sessions(self):
        device = self.sessions.login(self.password, True)
        before = self.path.read_bytes()
        new = "fresh test password"
        with patch("provision.save", side_effect=OSError):
            with self.assertRaises(OSError):
                self.sessions.change_password(device, self.password, new, new)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(self.sessions.valid(device.encode()))
