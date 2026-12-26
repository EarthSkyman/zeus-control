"""Optional transport checks in a disposable, loopback-only regtest namespace."""

from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import pwd
import socket
import subprocess
import tempfile
import threading
import time
from unittest.mock import patch

import access
import remote_access
import web


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_open(host, number):
    for _ in range(80):
        try:
            with socket.create_connection((host, number), timeout=1):
                return
        except OSError:
            time.sleep(.1)
    raise AssertionError("Listener unavailable")


@contextmanager
def tunnel(root, target):
    user = pwd.getpwuid(os.getuid()).pw_name
    ssh, local = port(), port()
    for name in ("host", "client"):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", root/name], check=True)
    (root/"known").write_text(f"[127.0.0.1]:{ssh} " + (root/"host.pub").read_text())
    (root/"sshd").write_text(f"""ListenAddress 127.0.0.1
Port {ssh}
HostKey {root}/host
AuthorizedKeysFile {root}/client.pub
PidFile {root}/pid
PasswordAuthentication no
KbdInteractiveAuthentication no
AllowUsers {user}
PermitOpen 127.0.0.1:{target}
MaxSessions 0
""")
    with subprocess.Popen(["/usr/sbin/sshd", "-D", "-e", "-f", root/"sshd"]) as daemon:
        try:
            wait_open("127.0.0.1", ssh)
            with subprocess.Popen(["ssh", "-N", "-F", "/dev/null", "-o", "BatchMode=yes",
                                   "-o", "ExitOnForwardFailure=yes", "-o", "IdentitiesOnly=yes",
                                   "-o", "UserKnownHostsFile="+str(root/"known"), "-i", root/"client",
                                   "-p", str(ssh), "-L", f"127.0.0.1:{local}:127.0.0.1:{target}",
                                   user+"@127.0.0.1"]) as client:
                try:
                    wait_open("127.0.0.1", local)
                    yield local
                finally:
                    client.terminate()
        finally:
            daemon.terminate()


def exercise(manager, node):
    assert os.environ.get("ZEUS_LAB_ONLY") == "1"
    assert [name for _, name in socket.if_nameindex()] == ["lo"]
    password = "disposable test login"
    peer = dict(ip="127.0.0.1", id="lab", user=42)
    host = "127.0.0.2"
    data = dict(host=host, identity="server", peers=[peer])
    def loopback(sock, ip, number):
        assert ip == host
        sock.bind((ip, number))
    with tempfile.TemporaryDirectory() as tmp, patch.object(remote_access, "inventory", return_value=data), \
         patch.object(remote_access, "TAILNET", remote_access.ipaddress.ip_network("127.0.0.0/8")), \
         patch.object(remote_access, "bind", loopback), patch.object(remote_access, "verified", return_value=True):
        home = Path(tmp)
        (home/"password").write_bytes(access.record(password, password))
        (home/"token").write_text("t"*43)
        with web.setup(home, dict(node=node), 0) as server:
            server.monitor = None
            server.invoke = lambda raw: json.dumps(manager.handle(json.loads(raw))).encode()
            number = server.server_port
            threading.Thread(target=server.serve_forever, daemon=True).start()
            def check(address, dest, origin):
                def post(path, body, key=""):
                    con = http.client.HTTPConnection(address, dest, timeout=15)
                    try:
                        con.request("POST", path, json.dumps(body), {"Host":origin, "Origin":"http://"+origin,
                            "Content-Type":"application/json", "Authorization":"Bearer "+key})
                        res = con.getresponse()
                        assert res.status == 200, res.status
                        return json.loads(res.read())
                    finally:
                        con.close()
                key = post("/login", dict(password=password))["token"]
                assert post("/api", dict(action="view"), key)["node"] == node
            try:
                with tunnel(home, number) as forwarded:
                    check("127.0.0.1", forwarded, server.host)
                print("SSH forwarding and authenticated node view passed")
                remote_access.configure(home, node, number, dict(node=node, port=number, revision="", confirm=True,
                    host=host, identity="server", devices=[[peer["ip"], peer["id"], peer["user"]]]))
                wait_open(host, number)
                check(host, number, f"{host}:{number}")
                print("Tailscale handler and authenticated node view passed with simulated interface and identity")
            finally:
                server.shutdown()
