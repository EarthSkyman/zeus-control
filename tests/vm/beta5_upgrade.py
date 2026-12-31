"""Network-disabled container only. Exercise the installed updater unchanged."""
import http.server
import json
import os
from pathlib import Path
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
from unittest.mock import patch

if not Path("/.dockerenv").exists() or Path.home() != Path("/home/tester"):
    raise SystemExit(78)

sys.path[:0] = ["/usr/lib/zeus-control", "/tmp/tests"]
import control, updater, provision, lnd
from test_install import Install
from test_lnd import Fixture, A

os.umask(0o077)
provision.private(provision.ROOT)
assert control.VERSION in ("0.5.0-beta","0.6.0-beta", "0.6.1-beta", "0.6.2-beta", "1.0.0", "1.1.0", "1.2.0", "1.3.0", "1.4.0") and updater.trusted()
new = sys.argv[2]
home = control.HOME
client = Fixture()


class Synthetic(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.rfile.read(int(self.headers.get("Content-Length",0)))
        if self.path == "/v1/getinfo":
            result = dict(identity_pubkey=A, alias="Fixture", version=lnd.VERSION,
                          chains=[dict(chain="bitcoin", network="mainnet")],
                          synced_to_chain=True, synced_to_graph=True,
                          best_header_timestamp=int(time.time()), block_height=990000, num_peers=2)
        elif self.path.startswith("/v2/chainkit/blockhash"):
            result = dict(block_hash=lnd.enc(bytes.fromhex(lnd.CHECKPOINT)[::-1]))
        elif self.path == "/v2/wallet/addresses":
            result = dict(account_with_addresses=[dict(name="default", addresses=[dict(address="bc1q"+"a"*38)])])
        elif self.path.startswith("/v1/newaddress"):
            result = dict(address="bc1q"+"a"*38)
        else:
            result = client.call(self.path)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())

    do_POST = do_GET


def lnd_fixture():
    root = Path.home()/".lnd"
    mac = root/lnd.MAC
    mac.parent.mkdir(parents=True)
    mac.write_bytes(b"fixture")
    subprocess.run(["openssl", "req", "-x509", "-nodes", "-newkey", "ec",
                    "-pkeyopt", "ec_paramgen_curve:prime256v1", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", root/"key",
                    "-out", root/"tls.cert"], check=True)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 8080), Synthetic)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(root/"tls.cert", root/"key")
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return root


proc = None


def running():
    return proc is not None and proc.poll() is None


def service(action, *args):
    global proc
    if action == "show" and running():
        return str(proc.pid)
    if action == "stop" and running():
        proc.terminate()
        proc.wait(timeout=10)
    if action == "start" or (action == "enable" and args == ("--now", updater.DASH)):
        proc = subprocess.Popen([home/"zeus-control"], stdout=subprocess.DEVNULL)


def download(url, limit):
    if url.startswith("https://api.github.com/"):
        return json.dumps([dict(tag_name="v"+new, draft=False, prerelease=False)]).encode()
    assert url.startswith(f"https://github.com/EarthSkyman/zeus-control/releases/download/v{new}/")
    return Path("/tmp", url.split("/")[-1]).read_bytes()


t = Install()
t.setUp()
try:
    path = lnd_fixture() if sys.argv[1]=="lnd" else t.server.server_address
    if sys.argv[3:] in (["fresh"], ["offline"]):
        import wizard, setup_launcher
        online = sys.argv[3] == "fresh"
        assert control.VERSION == "1.4.0"
        password = "temporary test account"
        with (patch.object(updater, "download", side_effect=download) as get,
              patch.object(updater, "service", service), patch.object(wizard, "service", service),
              patch.object(updater, "running", running),
              patch.object(wizard, "status", lambda: dict(installed=updater.installed()))):
            result = wizard.perform(dict(action="install", node=provision.probe(Path(path))["node"],
                socket=str(path), verified=True, latestApp=online, password=password, repeat=password))
            assert result["installed"] == (new if online else control.VERSION)
            assert result["installNote"] and running()
            assert setup_launcher.choose() == (home / "current").resolve()
            assert len((home / "password").read_bytes()) == 80
            if not online:
                get.assert_not_called()
            else:
                assert get.call_count == 3
            print(sys.argv[1], sys.argv[3], result["installed"], "Setup and dashboard health OK")
        sys.exit(0)
    subprocess.run([sys.executable, "-IBS", control.BASE/"control.py", "install", "--socket", str(path), "--read-only"],check=True)
    (home/"password").write_bytes(b"fixture")
    original = {key:(home/key).read_bytes() for key in ("config.json","password","token","options.conf")}
    old = control.release("current")
    if control.VERSION in ("1.0.0", "1.1.0", "1.2.0", "1.3.0", "1.4.0"):
        import plugins
        owner = json.loads(original["config.json"])["node"]
        catalog = plugins.decode(plugins.SEED)
        package = catalog["packages"][0]
        record = json.dumps(dict(revision=3, catalog=catalog, saved={}, installed={
            package["id"]: dict(package=package, enabled=True, threshold=17)}))
        with sqlite3.connect(home / "control.sqlite") as db:
            db.execute("CREATE TABLE dashboard_plugins(node TEXT PRIMARY KEY,state TEXT NOT NULL)")
            db.execute("INSERT INTO dashboard_plugins VALUES (?,?)", (owner, record))

    def retained():
        assert all((home/key).read_bytes() == value for key, value in original.items())
        if control.VERSION in ("1.0.0", "1.1.0", "1.2.0", "1.3.0", "1.4.0"):
            with sqlite3.connect((home / "control.sqlite").as_uri() + "?mode=ro", uri=True) as db:
                assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                assert db.execute("SELECT state FROM dashboard_plugins WHERE node=?", (owner,)).fetchone() == (record,)

    if sys.argv[3:] == ["migration"]:
        sys.path.insert(0,"/tmp/tests/vm")
        from migration import exercise
        exercise(home,new,client if sys.argv[1]=="lnd" else None,t.server)
        assert updater.installed() == new
        assert control.release("previous") == old
        retained()
        print(sys.argv[1], control.VERSION, "signed migration passed")
    else:
        with patch.object(updater,"download",download), patch.object(updater,"service",service), patch.object(updater,"running",running):
            assert updater.latest()["version"] == new
            with patch.object(updater,"health",side_effect=ValueError("forced failure")):
                try:
                    updater.apply(new)
                    raise AssertionError("rollback missing")
                except ValueError as exc:
                    assert str(exc) == "forced failure", str(exc)
            assert control.release("current") == old
            retained()
            assert ("--dashboard-port" in provision.run(home/"zeus-setup","--help").decode()) == (control.VERSION != "0.5.0-beta")
            updater.apply(new)
            assert running() and updater.installed() == new
            assert "--dashboard-port" in provision.run(home/"zeus-setup","--help").decode()
            assert (home.parent/"applications/zeus-control.desktop").is_file()
            retained()
            assert control.release("previous")==old
            print(sys.argv[1], "signed upgrade, rollback, setup switch and state retention OK")
finally:
    service("stop")
    t.doCleanups()
