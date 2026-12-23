"""Loopback dashboard sign-in. Passwords never enter the node journal."""

import hashlib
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
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.until = 0
        self.failures = 0
        self.sessions = {}

    def login(self, password):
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
            if len(self.sessions) >= 16:
                self.sessions.pop(next(iter(self.sessions)))
            self.sessions[token.encode()] = (time.monotonic() + 8 * 3600, data)
            return token

    def valid(self, key):
        with self.lock:
            expiry, record = self.sessions.get(key, (0, None))
            return (
                expiry > time.monotonic()
                and self.path.is_file()
                and record == self.path.read_bytes()
            )
