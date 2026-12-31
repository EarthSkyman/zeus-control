"""Install or serve Zeus Control for XBT Core Lightning (CLN) or Lightning Fork (LND)."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sqlite3
import sys
import tempfile

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from bridge import enroll, site, discover
import integration
from native import need
from web import setup

# Daniel 12:1
VERSION = "1.4.1"
UPDATE_FORMAT = 1
HOME = Path.home() / ".local/share/zeus-control"
FILES = """install_clboss.py full_auto.py clboss-xbt.patch joint_fit.py advanced_fees.py directional.py waiting.py availability.py evidence.py market.py market_store.py obs_codec.py market_fields.py refill.py decision_trace.py decision_store.py history_recovery.py live.py live_fields.py live_store.py observations.py inventory.py plugin_runner.py plugins.py operator_api.py static/zeus_mcp.py API.md lnd.py access.py recovery.py bundled.py integration.py bridge.py control.py earnings.py economics.py graph.py manager.py strategies.py formulas.py native.py options.json
readiness.py settings.py web.py wizard.py setup_launcher.py remote_access.py instances.py updater.py provision.py backend.py preferences.py vault.py
static/wizard.html static/wizard.css static/wizard.js static/app.js static/app.css static/index.html LICENSE README.md SECURITY.md OPERATIONS.md SETUP.md""".split()


def inspect(args):
    path = (args.socket or Path.home() / ".lightning/bitcoin/lightning-rpc").resolve(strict=True)
    if path.is_dir():
        import lnd
        need(not (args.service or args.manage_options or args.address), "LND manages its own configuration and receiving address.")
        cfg = lnd.enroll(path, args.node, args.command=="install")
        verify(cfg, checking=args.command=="check")
        return cfg
    need(not (args.read_only and args.manage_options), "Conflicting settings modes.")
    need(
        not args.service
        or (not args.read_only and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.@-]*\.service", args.service)),
        "Invalid service or incompatible settings mode.",
    )
    cfg = enroll(path, args.node, args.address, create=args.command=="install")
    cfg.update(service=args.service, manage_options=False)
    if not args.read_only:
        dest = discover(cfg)
        if dest:
            cfg["include_config"] = str(dest)
        else:
            need(not args.manage_options and not args.service, "No writable native CLN configuration found.")
            print("External CLN configuration. Settings will be read-only.")
    verify(cfg, checking=args.command=="check")
    return cfg


def verify(cfg, *, checking=False):
    manager = site(cfg, HOME, checking=checking)
    snap = manager.snapshot()
    need(manager.sync(snap.info), "Check chain and node synchronization.")
    print("Verified XBT node", snap.owner, flush=True)


def atomic(name, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=HOME, delete=False) as out:
        out.write(value)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, HOME / name)


def enable_settings(req, *, expected=None):
    """Enable only the installed node's settings from Setup or a reauthenticated dashboard."""
    import readiness
    home = HOME
    with readiness.exclusive(home):
        binding = home / "config.json"
        cfg = json.loads(binding.read_text())
        need(expected is None or cfg == expected, "Installation changed. Refresh and retry.")
        need(req.get("confirm") is True and req.get("node") == cfg["node"],
             "Confirm the current node.")
        need(cfg.get("backend") != "lnd" and not cfg.get("settings_host")
             and cfg.get("manage_options") is False and not cfg.get("include_config"),
             "This installation cannot add a CLN settings include.")
        need((home / "current").resolve() == BASE, "Reopen the installed version of Zeus.")
        if cfg.get("pending_settings_host"):
            # Only the host administrator can provision the endpoint.
            updated = integration.host_binding(cfg)
            settings = site(updated, home).settings
            need(settings.host and settings.plugins(), "Host settings service unavailable.")
        else:
            dest = discover(cfg)
            need(dest, "No writable native CLN configuration. Use the same Linux account as CLN or manage settings on the node host.")
            options = home / "options.conf"
            initial = integration.initial()
            need(integration.owned(options) and options.read_text() in ("", initial),
                 "Existing settings file needs manual review. Nothing overwritten.")
            # A retry after interruption can reuse the empty overlay and single include.
            if not options.stat().st_size:
                atomic("options.conf", initial)
            integration.attach(dest, options)
            updated = dict(cfg, manage_options=True, include_config=str(dest))
        need(json.loads(binding.read_text()) == cfg, "Installation changed. Refresh and retry.")
        atomic("config.json", json.dumps(updated))


def switch(name, target):
    import readiness
    readiness.check_previous_installation(HOME)
    tmp = HOME / (".link-" + secrets.token_hex(8))
    tmp.symlink_to(target)
    os.replace(tmp, HOME / name)


def release(link):
    name = os.readlink(HOME / link)
    need(
        re.fullmatch(r"release-[A-Za-z0-9_-]+", name)
        and not (HOME / name).is_symlink()
        and (HOME / name / "control.py").is_file(),
        "Invalid release.",
    )
    return name


def setup_shortcut():
    # The Beta 5 system launcher always opens its packaged wizard. Give this
    # operator a desktop entry following current, without touching /usr or PATH.
    if not Path("/usr/bin/zeus-setup").is_file():
        return
    launcher = HOME / "zeus-setup"
    atomic(launcher, (BASE / "setup_launcher.py").read_text())
    launcher.chmod(0o700)
    directory = Path.home() / ".local/share/applications"
    directory.mkdir(parents=True, exist_ok=True)
    desktop = directory / "zeus-control.desktop"
    if not re.fullmatch(r"/[A-Za-z0-9._/-]+", str(launcher)):
        return
    try:
        with desktop.open("x") as entry:
            entry.write(f"""[Desktop Entry]
Type=Application
Name=Zeus Control (CLN + LND)
Exec={launcher}
Icon=network-server
Categories=Network;Finance;
Terminal=false
X-Zeus-Managed=true
""")
    except FileExistsError:
        pass  # Preserve an operator's own shortcut.


def install(cfg):
    import readiness
    readiness.check_previous_installation(HOME)
    for name in FILES:
        need((BASE / name).is_file() and (not (BASE/name).is_symlink() or (BASE/name).resolve() == BASE.parent/name), "Missing or invalid package file.")
    dest = Path(tempfile.mkdtemp(prefix="release-", dir=HOME))
    (dest / "static").mkdir()
    for name in FILES:
        shutil.copyfile(BASE / name, dest / name)
    # Check imports and argument parsing in the staged tree before activation.
    import subprocess
    subprocess.run([sys.executable, "-IBS", dest / "wizard.py", "--help"],
                   check=True, stdout=subprocess.DEVNULL, timeout=15)
    setup_shortcut()
    if not (HOME / "config.json").exists():
        dest_config = cfg.get("include_config")
        atomic("options.conf", integration.initial() if dest_config else "")
        if dest_config:
            integration.attach(Path(dest_config), HOME/"options.conf")
            cfg["manage_options"] = True
            print("Integrated CLN settings into",dest_config)
        atomic("enabled", "")
        atomic("config.json", json.dumps(cfg))
    atomic(dest / ".managed", "Zeus Control\n")
    if not (HOME / "token").exists():
        atomic("token", secrets.token_urlsafe(32) + "\n")
    atomic(
        "zeus-control",
        """#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ "$#" -eq 0 ]; then set -- serve; fi
exec python3 -IBS current/control.py "$@"
""",
    )
    (HOME / "zeus-control").chmod(0o700)
    if (HOME / "current").exists():
        switch("previous", release("current"))
    switch("current", dest.name)
    print("Installed", VERSION, "Run", HOME / "zeus-control")
    print("Private browser token file", HOME / "token")


def check_full_auto_stopped():
    import full_auto
    from contextlib import closing
    journal = HOME / "control.sqlite"
    if journal.exists():
        with closing(sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True)) as db:
            need(not full_auto.reserved(db), "Stop Full Auto before rollback or removal.")


def check_rollback():
    """Earlier releases cannot recognize all queued or scheduled work."""
    check_full_auto_stopped()
    import readiness
    readiness.check_previous_installation(HOME)
    journal = HOME / "control.sqlite"
    if not journal.exists():
        return
    db = sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True)
    try:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "jobs" in tables:
            need(not db.execute("""SELECT 1 FROM jobs WHERE json_extract(body,'$.queue') IS NOT NULL
                 OR json_extract(body,'$.status')='pending' LIMIT 1""").fetchone(),
                 "Cancel unsent groups and resolve pending operations before rollback.")
        if "rebalance_once" in tables:
            need(not db.execute("SELECT 1 FROM rebalance_once").fetchone(),"Cancel the queued rebalance first.")
        if "rebalance_profiles" in tables:
            need(not db.execute("SELECT 1 FROM rebalance_profiles WHERE json_extract(profile,'$.enabled')").fetchone(),
                 "Turn off Simple rebalance before rollback.")
        if "strategies" in tables:
            need(not db.execute("SELECT 1 FROM strategies WHERE enabled OR due IS NOT NULL").fetchone(),"Pause custom strategies first.")
        if "fee_batches" in tables:
            need(not db.execute("SELECT 1 FROM fee_batches WHERE active").fetchone(),"Cancel the manual fee batch first.")
        if "advanced_fee_batches" in tables:
            need(not db.execute("SELECT 1 FROM advanced_fee_batches WHERE active").fetchone(),
                 "Cancel the Advanced Fees batch first.")
        if "advanced_fees" in tables:
            need(not db.execute("SELECT 1 FROM advanced_fees WHERE enabled").fetchone(), "Pause Advanced Fees first.")
        if "simple_fees" in tables:
            need(not db.execute("SELECT 1 FROM simple_fees WHERE enabled").fetchone(), "Pause Simple Fees first.")
        if "economic_settings" in tables:
            need(not db.execute("SELECT 1 FROM economic_settings WHERE enabled").fetchone(),
                 "Turn off Advanced rebalance before rollback.")
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        nargs="?",
        default="install",
        choices=["install", "check", "serve", "update", "rollback", "uninstall", "rotate-token"],
    )
    parser.add_argument("--socket", type=Path)
    parser.add_argument("--node", help="expected compressed node public key")
    parser.add_argument("--address", help="existing CLN bech32 receiving address")
    parser.add_argument(
        "--manage-options", action="store_true", help="enable dedicated options.conf include"
    )
    parser.add_argument("--read-only", action="store_true", help="leave CLN settings unmanaged")
    parser.add_argument("--service", help="optional systemd system service for restart")
    parser.add_argument("--port", type=int)
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--reviewed", help=argparse.SUPPRESS)
    parser.add_argument("--from-release", help=argparse.SUPPRESS)
    args = parser.parse_args()
    need(
        sys.platform == "linux" and sys.version_info >= (3, 10) and os.geteuid() != 0,
        "Use Linux, Python 3.10+ and an unprivileged user with local node access.",
    )
    os.umask(0o077)
    need(args.command == "serve" or args.port is None, "Pass --port to serve.")
    if args.command == "check":
        inspect(args)
        return
    if args.command == "install":
        HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = HOME.lstat()
    need(
        stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and st.st_mode & 0o077 == 0,
        "A private operator-owned installation directory is required.",
    )
    with (HOME / "instance.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = HOME / "current"
        config = HOME / "config.json"
        if not config.exists():
            need(
                args.command == "install" and {x.name for x in HOME.iterdir()} == {"instance.lock"},
                "Refusing to overwrite an existing installation.",
            )
            install(inspect(args))
            return
        cfg = json.loads(config.read_text())
        need(
            not any((args.socket, args.node, args.address, args.manage_options, args.read_only, args.service)),
            "Existing node configuration is pinned. Omit setup flags.",
        )
        if args.command == "uninstall":
            check_full_auto_stopped()
            for link in ("previous", "current"):
                if (HOME / link).exists():
                    release(link)
                    (HOME / link).unlink()
            for item in HOME.glob("release-*"):
                if (
                    not item.is_symlink()
                    and (item / ".managed").is_file()
                    and (item / ".managed").read_text() == "Zeus Control\n"
                ):
                    shutil.rmtree(item)
            desktop = Path.home() / ".local/share/applications/zeus-control.desktop"
            if desktop.is_file() and not desktop.is_symlink() and "X-Zeus-Managed=true" in desktop.read_text():
                desktop.unlink()
            (HOME / "zeus-setup").unlink(missing_ok=True)
            (HOME / "zeus-control").unlink(missing_ok=True)
            print("Program removed. Private state retained in", HOME)
        elif args.command == "rollback":
            check_rollback()
            old, new = release("current"), release("previous")
            switch("current", new)
            switch("previous", old)
        elif args.command == "rotate-token":
            atomic("token", secrets.token_urlsafe(32) + "\n")
        elif args.command in ("install", "update"):
            need((args.command == "update") == current.exists(), "Use update for an installed instance.")
            if args.command=="update":
                import readiness
                prior = release("current")
                need(args.from_release is None or prior == args.from_release, "Installation changed.")
                report = readiness.review(HOME, cfg, site(cfg, HOME), VERSION, prior)
                readiness.require(report, args.reviewed)
            verify(cfg)
            install(cfg)
        else:
            need(BASE == current.resolve(), "Use the installed launcher.")
            # Beta 5's user service invokes the dashboard directly without --port.
            if args.port is None:
                import instances
                args.port = instances.read().dashboard
            with setup(HOME, cfg, args.port) as server:
                print("Zeus Control", VERSION, "http://" + server.host, flush=True)
                server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except BlockingIOError:
        sys.exit("Another instance is active. Stop Zeus Control before maintenance.")
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as err:
        sys.exit("Zeus Control stopped. " + str(err)[:200])
