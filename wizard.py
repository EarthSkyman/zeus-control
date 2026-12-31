"""Loopback setup console. Separate from dashboard and node RPC."""

import argparse
import fcntl
import json
import os
import pwd
from pathlib import Path
import secrets
import sqlite3
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser

sys.path.insert(0, str(Path(__file__).resolve().parent))
import access, backend, preferences
import control
import instances
import provision
import updater
import readiness
import remote_access
import vault
from native import need
from provision import NODE, ROOT, SOCKET, private, probe, service
from web import Server, UI

ASSETS = {
    "/": ("wizard.html", "text/html"),
    "/wizard.js": ("wizard.js", "application/javascript"),
    "/wizard.css": ("wizard.css", "text/css"),
}
LOCK = threading.Lock()
ACTIVE_SETUP = None
EXPIRES = None
MIGRATION = False


class Console(UI):
    def do_GET(self):
        if self.headers.get("Host") != self.server.host or self.path not in ASSETS:
            return self.send(code=404)
        name, mime = ASSETS[self.path]
        self.send((control.BASE / "static" / name).read_bytes(), mime)


def status():
    configured = control.HOME / "config.json"
    cfg = json.loads(configured.read_text()) if configured.is_file() else {}
    latest = ROOT / "latest.json"
    result = dict(
        expires=EXPIRES, migration=MIGRATION,
        operator=pwd.getpwuid(os.getuid()).pw_name,
        dashboardPort=instances.read().dashboard,
        installed=updater.installed(),
        version=control.VERSION,
        managed=NODE.is_dir(),
        hostSettings=bool(cfg and cfg.get("pending_settings_host")),
        offerSettings=bool(cfg and cfg.get("backend") != "lnd"
                           and not cfg.get("manage_options") and not cfg.get("settings_host")),
        choices=provision.detect()+[str(p) for p in (Path.home()/".lnd",) if (p/"tls.cert").is_file()],
        backends=backend.discover() if not cfg and not NODE.exists() else [],
        external=(NODE / "external").exists(),
        drives=preferences.volumes(),
        linger=preferences.lingering(),
        password=(control.HOME / "password").exists(),
        socket=cfg.get("socket"),
        pin=cfg.get("node"),
        free=shutil.disk_usage(ROOT).free // 2**30,
        home=str(Path.home()),
        trusted=updater.trusted(),
        latest=json.loads(latest.read_text()) if latest.exists() else {},
        automatic=(
            Path.home() / ".config/systemd/user/timers.target.wants/zeus-updates.timer"
        ).is_symlink(),
        running=updater.listening(),
    )
    if NODE.is_dir():
        try:
            chain = json.loads(
                provision.run(
                    NODE / "bin/bitcoin-cli",
                    "-datadir=" + str(NODE / "chain"),
                    "getblockchaininfo",
                    timeout=4,
                )
            )
            result.update(blocks=chain["blocks"], headers=chain["headers"])
        except (ValueError, OSError, subprocess.TimeoutExpired):
            result["starting"] = True
    if vault.POLICY.exists():
        try:
            result["backup"] = vault.check()
            result["backup"]["watching"] = (
                subprocess.run(
                    [
                        "systemctl",
                        "--user",
                        "is-active",
                        "--quiet",
                        "zeus-backup.timer",
                    ],
                    stderr=subprocess.DEVNULL,
                ).returncode
                == 0
            )
        except (ValueError, OSError, KeyError):
            result["backup"] = dict(error=True)
    return result


def enable_settings(req):
    control.enable_settings(req)


def perform(req):
    action = req["action"]
    if MIGRATION:
        need(action in ("status", "review", "pause", "update")
             and req.get("version", control.VERSION) == control.VERSION, "Use the migration review.")
    if action in ("remote", "remote_save"):
        home = control.HOME
        binding = home / "config.json"
        node = json.loads(binding.read_text())["node"] if binding.exists() else None
        port = instances.read().dashboard
        if action == "remote_save":
            need((home / "current").resolve() == control.BASE, "Reopen the installed Setup launcher.")
            with readiness.exclusive(home):
                need(node and node == json.loads(binding.read_text())["node"], "Refresh Setup first.")
                remote_access.configure(home, node, port, req)
        pid = service("show", "--property=MainPID", "--value", updater.DASH) if updater.listening() else ""
        result = remote_access.describe(home, node, port, pid)
        result.update(hostname=socket.gethostname(), operator=pwd.getpwuid(os.getuid()).pw_name,
                      dashboard=port, setup=ACTIVE_SETUP, node=node,
                      password=(home / "password").is_file(), running=bool(pid))
        # Optional deployment metadata. Never accept a relay or login from a browser request.
        descriptor = home / "remote-host.json"
        if descriptor.exists():
            relay = json.loads(descriptor.read_bytes())
            if relay.get("node") == node:
                result["relay"] = relay
        return result
    if action == "review":
        return updater.review(req["version"])
    if action == "pause":
        cfg = json.loads((control.HOME / "config.json").read_text())
        need(req.get("confirm") is True and req.get("node") == cfg["node"], "Confirm the current node.")
        readiness.pause(control.HOME, cfg["node"])
        return updater.review(req["version"])
    if action == "status":
        return status()
    if action == "port":
        need(req["port"] != ACTIVE_SETUP, "Setup and dashboard need different ports.")
        change_port(req["port"], instances.read().setup)
        return status()
    if action == "install":
        instances.available(instances.read().dashboard)
    if action == "probe":
        path = Path(req["socket"]).resolve(strict=True)
        return dict(probe(path), managedCLN=NODE.is_dir() and path == SOCKET)
    if action == "enable_settings":
        enable_settings(req)
        return status()
    if action == "create_lnd":
        need(not (control.HOME / "config.json").exists() and not NODE.exists(),"Node setup already started.")
        provision.create_lnd(req)
    elif action == "create":
        need(
            not (control.HOME / "config.json").exists(),
            "Zeus is already bound to a node.",
        )
        provision.create(req)
    elif action == "startup":
        preferences.startup(req.get("enabled"))
    elif action == "password":
        need(
            updater.version(updater.installed()) >= (0, 4, 0, False),
            "Upgrade your dashboard to Beta 4 first.",
        )
        path = control.HOME / "password"
        with access.password_lock(path):
            provision.save(path, access.record(req["password"], req["repeat"]))
    elif action == "start":
        provision.start()
    elif action == "recover":
        need(req.get("confirm") is True, "Confirm isolated recovery.")
        return vault.recover(req["archive"], req["keys"], req["output"])
    elif action in ("install", "configure"):
        path = Path(req["socket"]).resolve(strict=True)
        info = probe(path)
        need(info["node"] == req["node"], "Node changed. Check the socket again.")
        if NODE.exists():
            need(path == SOCKET, "Choose the managed CLN socket.")
        if action == "configure":
            binding = control.HOME / "config.json"
            if binding.exists():
                need(
                    json.loads(binding.read_text())["node"] == info["node"],
                    "Backup must match the installed dashboard.",
                )
            need(
                not req.get("targetDrive")
                or req.get("targetDrive") != req.get("keysDrive"),
                "Choose different devices.",
            )
            vault.configure(
                path,
                req["node"],
                preferences.destination(req, "target"),
                preferences.destination(req, "keys"),
            )
            service("enable", "--now", "zeus-backup.timer")
        else:
            need(info["synced"], "Wait for chain sync and check again.")
            if path.is_dir():
                need(req.get("verified") is True,"Verify your seed and channel backup first.")
                if vault.POLICY.exists():
                    check=vault.check(refresh=True)
                    need(check["node"]==info["node"] and check["current"],"Check the LND recovery kit.")
            if path == SOCKET:
                check = vault.check(refresh=True)
                need(
                    check["node"] == info["node"] and req.get("verified") is True,
                    "Verify your recovery kit first.",
                )
                service("enable", "--now", "zeus-backup.timer")
            record = access.record(req["password"], req["repeat"])
            note = updater.install_fresh(
                req.get("latestApp") is True,
                "--socket",
                str(path),
                "--node",
                info["node"],
                "--manage-options" if req.get("settings") is True and not path.is_dir() else "--read-only",
            )
            provision.save(control.HOME / "password", record)
            service("daemon-reload")
            service("enable", "--now", updater.DASH)
            updater.health()
            return dict(status(), installNote=note)
    elif action == "backup":
        vault.check(refresh=True, force=True)
        service("enable", "--now", "zeus-backup.timer")
    elif action == "dashboard":
        if not updater.listening():
            instances.available(instances.read().dashboard)
        service("enable", "--now", updater.DASH)
        updater.health()
    elif action == "latest":
        updater.latest()
    elif action == "automatic":
        service(
            "enable" if req["enabled"] is True else "disable",
            "--now",
            "zeus-updates.timer",
        )
    elif action == "update":
        need(req["confirm"] is True, "Confirm the dashboard restart.")
        digest = req.get("digest")
        need(isinstance(digest, str) and len(digest) == 64, "Review this update first.")
        report = updater.review(req["version"])
        need(report["digest"] == digest, "Operations changed. Review again.")
        readiness.require(report, digest if req.get("acceptRisk") is True else None)
        updater.apply(req["version"], digest)
    else:
        raise ValueError("Unsupported operation.")
    return status()


def invoke(raw):
    if not LOCK.acquire(False):
        return b'{"error":"Another setup step is running."}'
    try:
        try:
            req = json.loads(raw)
            need(isinstance(req, dict), "Invalid request.")
            return json.dumps(perform(req)).encode()
        except ValueError as exc:
            return json.dumps({"error": str(exc)[:180]}).encode()
        except (
            sqlite3.Error,
            OSError,
            subprocess.SubprocessError,
            KeyError,
            TypeError,
            AttributeError,
        ):
            return b'{"error":"Step failed. Check the paths, user services and connection, then refresh status."}'
    finally:
        LOCK.release()


def change_port(port, setup):
    ports = instances.Ports(port, setup)
    if ports.dashboard != instances.read().dashboard:
        # Fail closed on a missing user bus for an existing installation.
        if (control.HOME / "config.json").exists():
            state = service("show", "--property=ActiveState", "--value", updater.DASH)
            need(state in ("inactive", "failed"), "Stop this account’s dashboard before changing its port.")
        instances.available(port)
    ports.save()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        nargs="?",
        choices=["tunnel", "dashboard", "setup", "backup", "check-updates"],
        default="setup",
    )
    parser.add_argument("--migration", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--keep-tunnel", action="store_true",
                        help="Keep SSH forwarding open when reusing an existing Setup session")
    parser.add_argument("--port", type=int, help="Setup port for this account (0 for a temporary port)")
    parser.add_argument("--dashboard-port", type=int, help="Dashboard port for this account")
    args = parser.parse_args()
    need(args.command == "setup" or (args.port is None and args.dashboard_port is None),
         "Change ports through setup.")
    need(os.getuid() != 0, "Run as the node operator, never as root.")
    os.umask(0o077)
    private(ROOT)
    global MIGRATION, EXPIRES
    MIGRATION = args.migration
    if MIGRATION:
        previous = updater.installed()
        need(args.command == "setup" and args.dashboard_port is None
             and previous in ("0.5.0-beta", "0.6.0-beta", "0.6.1-beta", "0.6.2-beta", "1.0.0", "1.1.0", "1.2.0", "1.3.0")
             and updater.version(previous) < updater.version(control.VERSION),
             "Use a newer migration kit for Beta 5 through 6.2, 1.0.0, 1.1.0, 1.2.0 or 1.3.0. Keep the existing dashboard port.")
    if args.command == "dashboard":
        launcher = str(control.HOME / "zeus-control")
        os.execv(launcher, [launcher, "serve", "--port", str(instances.read().dashboard)])
    if args.command == "tunnel":
        cmd = backend.tunnel(*json.loads((NODE / "tunnel.json").read_text()))
        os.execv(cmd[0], cmd)
    if args.command == "backup":
        try:
            state = vault.check(refresh=True)
            state.update(checked=int(time.time()))
            provision.save(ROOT / "backup-health.json", json.dumps(state).encode())
        except Exception:
            provision.save(ROOT / "backup-health.json", b"{}")
            raise
        return
    if args.command == "check-updates":
        updater.latest()
        return
    with (ROOT / "setup.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            need(not MIGRATION, "Close the old setup session before migrating.")
            need(args.port is None and args.dashboard_port is None,
                 "Close the running setup before changing ports.")
            url = (ROOT / "session").read_text()
            if args.no_browser:
                print(url, flush=True)
                if args.keep_tunnel:
                    # An SSH command exiting immediately also removes its port forwards.
                    # Wait for the session owner without changing its expiry or token.
                    fcntl.flock(lock, fcntl.LOCK_SH)
            else:
                webbrowser.open(url)
            return
        old = instances.read()
        setup = old.setup if args.port is None else args.port
        dashboard = old.dashboard if args.dashboard_port is None else args.dashboard_port
        ports = instances.Ports(dashboard, setup or old.setup)
        with Server(("127.0.0.1", setup), Console) as server:
            need(server.server_port != dashboard, "Setup port conflicts with dashboard.")
            if ports != old:
                change_port(ports.dashboard, ports.setup)
            server.host = f"127.0.0.1:{server.server_port}"
            server.token = secrets.token_urlsafe(32).encode()
            server.invoke = invoke
            global ACTIVE_SETUP
            ACTIVE_SETUP = server.server_port
            url = "http://" + server.host + "/#" + server.token.decode()
            provision.save(ROOT / "session", url.encode())
            server.timeout = 2
            end = time.monotonic() + 1800
            EXPIRES = int(time.time()) + 1800
            if args.no_browser:
                print(url, flush=True)
            else:
                # A foreground browser may wait for Setup to respond before returning.
                threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
            try:
                while time.monotonic() < end:
                    server.handle_request()
            finally:
                (ROOT / "session").unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
