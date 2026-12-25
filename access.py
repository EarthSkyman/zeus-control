"""Loopback dashboard sign-in. Passwords never enter the node journal."""

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from native import need


def derive(password, salt):
    need(
        isinstance(password, str) and 12 <= len(password) <= 256 and password.strip(),
        "Use a password of 12–256 characters.",
    )
    return hashlib.scrypt(
        password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 << 20
    )


def record(password, confirm):
    need(password == confirm, "Dashboard passwords do not match.")
    salt = secrets.token_bytes(16)
    return salt + derive(password, salt)


class Sessions:
    def __init__(self, path, node=""):
        self.devices = path.with_name("remembered-devices.json")
        self.node = node.encode()
        self.path = path
        self.lock = threading.Lock()
        self.until = 0
        self.failures = 0
        self.sessions = {}

    def _devices(self):
        try:
            rows = json.loads(self.devices.read_bytes())
        except FileNotFoundError:
            return {}
        need(isinstance(rows, dict), "Invalid device list.")
        now = time.time()
        return {key: end for key, end in rows.items()
                if type(end) is int and now < end <= now + 30 * 86400}

    def _save(self, rows):
        from provision import save
        save(self.devices, json.dumps(rows).encode())

    def _digest(self, data, key):
        return hmac.digest(data, self.node + b"\0" + key, "sha256").hex()

    def login(self, password, remember=False):
        need(type(remember) is bool, "Invalid device option.")
        with self.lock:
            need(time.monotonic() >= self.until, "Wait before retrying.")
            self.failures += 1
            self.until = time.monotonic() + min(60, 2 ** min(6, self.failures - 1))
            data = self.path.read_bytes()
            need(
                len(data) == 80
                and secrets.compare_digest(derive(password, data[:16]), data[16:]),
                "Incorrect password.",
            )
            self.until = self.failures = 0
            token = secrets.token_urlsafe(32)
            if remember:
                token = "device." + token
                rows = self._devices()
                while len(rows) >= 16:
                    del rows[min(rows, key=rows.get)]
                rows[self._digest(data, token.encode())] = int(time.time()) + 30 * 86400
                self._save(rows)
                return token
            if len(self.sessions) >= 16:
                self.sessions.pop(next(iter(self.sessions)))
            self.sessions[token.encode()] = (time.monotonic() + 8 * 3600, data)
            return token

    def _valid(self, key):
        if not self.path.is_file():
            return False
        data = self.path.read_bytes()
        if len(data) != 80:
            return False
        if re.fullmatch(rb"device\.[A-Za-z0-9_-]{43}", key):
            return self._digest(data, key) in self._devices()
        expiry, record = self.sessions.get(key, (0, None))
        return expiry > time.monotonic() and record == data

    def valid(self, key):
        with self.lock:
            try:
                return self._valid(key)
            except (OSError, ValueError):
                return False

    def logout(self, key, everywhere):
        need(isinstance(key, str) and type(everywhere) is bool, "Invalid logout.")
        key = key.encode()
        with self.lock:
            if everywhere:
                need(self._valid(key), "Sign in again.")
                self._save({})
                self.sessions.clear()
            elif key.startswith(b"device."):
                rows = self._devices()
                rows.pop(self._digest(self.path.read_bytes(), key), None)
                self._save(rows)
            else:
                self.sessions.pop(key, None)
