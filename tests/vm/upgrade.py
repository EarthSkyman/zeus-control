"""Only inside disposable Debian guest, with synthetic RPC bound to lab user's HOME."""

import os
from pathlib import Path
import sys

if "zeus_disposable_vm=1" not in Path("/proc/cmdline").read_text().split():
    raise SystemExit(78)
from unittest.mock import patch

sys.path[:0] = ["/usr/lib/zeus-control", "/opt/old/tests"]
from test_install import Install
import updater, provision, control

os.umask(0o077)
t = Install()
t.setUp()
try:
    sock = t.server.server_address
    if not updater.installed():
        updater.invoke(Path("/opt/old"), "install", "--socket", sock, "--read-only")
    assert updater.installed() == "0.3.0-beta"
    token = (control.HOME / "token").read_bytes()
    with patch.object(updater, "health", side_effect=ValueError("test rollback")):
        try:
            updater.apply(control.VERSION)
            raise AssertionError("no rollback")
        except ValueError as exc:
            assert str(exc) == "test rollback"
    assert updater.installed() == "0.3.0-beta"
    print("Rollback OK")
    updater.apply(control.VERSION)
    assert updater.installed() == control.VERSION
    assert (control.HOME / "token").read_bytes() == token
    print("Upgrade OK")
    import access, http.client, json

    password = "disposable VM only"
    provision.save(control.HOME / "password", access.record(password, password))

    def post(path, body, bearer=""):
        conn = http.client.HTTPConnection("127.0.0.1", 8790, timeout=60)
        try:
            conn.request(
                "POST",
                path,
                json.dumps(body),
                {
                    "Origin": "http://127.0.0.1:8790",
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + bearer,
                },
            )
            reply = conn.getresponse()
            assert reply.status == 200, reply.status
            return json.loads(reply.read())
        finally:
            conn.close()

    session = post("/login", dict(password=password))["token"]
    assert session and session != token.decode().strip()
    print("Dashboard password OK")
finally:
    provision.service("stop", updater.DASH)
    t.doCleanups()
