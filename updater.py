"""Authenticated dashboard and setup updates. Never change node software or wallet data."""

import http.client
import errno
import os
import socket
import struct
import urllib.error
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import readiness
import control
import instances
from native import need
from provision import download, run, service, ROOT, save

HOME = control.HOME
REPO = "EarthSkyman/zeus-control"
KEY = Path("/etc/zeus-control/release.pem")
if not KEY.exists() and not KEY.is_symlink():
    KEY = Path("/usr/lib/zeus-control/release.pem")
DASH = "zeus-dashboard.service"
LAUNCHER = Path("/usr/bin/zeus-setup")


def version(value):
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(-beta)?", value)
    need(match, "Unknown version.")
    return (*map(int, match.groups()[:3]), not match[4])


def installed():
    if not (HOME / "current").exists():
        return None
    return run(HOME / "zeus-control", "--version").decode().strip()


def releases():
    return json.loads(
        download(f"https://api.github.com/repos/{REPO}/releases?per_page=50", 2 << 20)
    )


def latest():
    current = installed() or control.VERSION
    candidates = []
    for entry in releases():
        tag = entry["tag_name"]
        if entry["draft"] or not re.fullmatch(r"v\d+\.\d+\.\d+(-beta)?", tag):
            continue
        if version(tag[1:]) > version(current):
            candidates.append(tag[1:])
    result = dict(
        checked=int(time.time()), version=max(candidates, key=version, default=None)
    )
    save(ROOT / "latest.json", json.dumps(result).encode())
    return result


def trusted():
    if not KEY.is_file():
        return False
    st = KEY.lstat()
    return st.st_uid == 0 and stat.S_ISREG(st.st_mode) and not st.st_mode & 0o022


def signed_source(dest, release):
    need(version(release) > version(installed() or control.VERSION), "Choose a newer release.")
    need(trusted(), "Invalid trust anchor.")
    name = f"zeus-control-{release}"
    url = f"https://github.com/{REPO}/releases/download/v{release}/{name}.tar.gz"
    archive = dest / "package"
    signature = dest / "package.sig"
    try:
        sig = download(url + ".sig", 128)
        data = download(url, 32 << 20)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        # The release branch contains the original signed bytes, unlike GitHub's generated zip.
        minor = version(release)[1]
        branch = f"beta-{minor}" if release == f"0.{minor}.0-beta" else "v" + release
        url = f"https://raw.githubusercontent.com/{REPO}/refs/heads/downloads/{branch}/{name}.tar.gz"
        sig = download(url + ".sig", 128)
        data = download(url, 32 << 20)
    save(signature, sig)
    save(archive, data)
    run(
        "/usr/bin/openssl",
        "pkeyutl",
        "-verify",
        "-rawin",
        "-pubin",
        "-inkey",
        KEY,
        "-sigfile",
        signature,
        "-in",
        archive,
    )
    with tarfile.open(archive) as tf:
        remaining = 96 << 20
        for m in tf:
            parts = Path(m.name).parts
            need(
                parts
                and parts[0] == name
                and ".." not in parts
                and (m.isfile() or m.isdir()),
                "Unsafe package member.",
            )
            remaining -= m.size
            need(remaining >= 0, "Package exceeds size limit.")
            if m.isfile():
                target = dest / m.name
                target.parent.mkdir(parents=True, exist_ok=True)
                with tf.extractfile(m) as source, target.open("xb") as out:
                    shutil.copyfileobj(source, out)
    return dest / name


def invoke(source, *args):
    return run(
        sys.executable, "-IBS", source / "control.py", *args, timeout=100
    ).decode()


def running():
    return (
        subprocess.run(
            ["/usr/bin/systemctl", "--user", "is-active", "--quiet", DASH],
            stderr=subprocess.DEVNULL,
            timeout=10,
        ).returncode
        == 0
    )


def listening():
    if not running():
        return False
    pid = service("show", "--property=MainPID", "--value", DASH)
    return instances.owns_listener(pid, instances.read().dashboard)


def local_health(port):
    """Match the serving loop, service PID, TCP listener, release and page."""
    path = HOME / "update-health.sock"
    expected = (HOME / "current").resolve().name.encode() + b"\n" + (HOME / "current/static/index.html").read_bytes()
    with socket.socket(socket.AF_UNIX) as listener:
        listener.settimeout(2)
        listener.bind(str(path))
        try:
            listener.listen(1)
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(1)
                pid, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if uid != os.getuid() or str(pid) != service("show", "--property=MainPID", "--value", DASH):
                    return False
                with conn.makefile("rb") as stream:
                    return (stream.read(len(expected)+1) == expected
                            and instances.owns_listener(str(pid), port) and running())
        finally:
            path.unlink(missing_ok=True)


def health():
    port = instances.read().dashboard
    for _ in range(25):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            conn.request("GET", "/")
            response = conn.getresponse()
            if (
                response.status == 200
                and response.read(2 << 20)
                == (HOME / "current/static/index.html").read_bytes()
                and listening()
            ):
                return
        except OSError as exc:
            if exc.errno in (errno.EHOSTUNREACH, errno.ENETUNREACH, errno.EPERM, errno.EACCES):
                try:
                    if local_health(port):
                        return
                except OSError:
                    pass
        finally:
            conn.close()
        time.sleep(0.4)
    raise ValueError("Dashboard health check failed.")


def review(release):
    version(release)
    cfg = json.loads((HOME / "config.json").read_text())
    return readiness.review(HOME, cfg, control.site(cfg, HOME), release, control.release("current"))


def verify_source(source, release, baseline):
    need(
        version(release) > version(baseline)
        and invoke(source, "--version").strip() == release,
        "Version mismatch or downgrade.",
    )
    need('UPDATE_FORMAT = 1' in (source / "control.py").read_text().splitlines(),
         "Incompatible journal format. Use the migration instructions for this release.")


def latest_patch():
    """Only stable patches in this installer's supported major.minor line."""
    base = version(control.VERSION)
    candidates = []
    for entry in releases():
        tag = entry.get("tag_name", "")
        if (entry.get("draft") is not False or entry.get("prerelease") is not False
                or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag)):
            continue
        target = version(tag[1:])
        if target[:2] == base[:2] and target > base:
            candidates.append(tag[1:])
    return max(candidates, key=version, default=None)


def install_fresh(check, *args):
    """Choose one verified source before writing any dashboard state."""
    need(not (HOME / "current").exists() and not (HOME / "config.json").exists(),
         "Dashboard already configured. Use Updates.")
    note = "Installed the bundled version."
    if check and trusted():
        try:
            release = latest_patch()
        except (OSError, http.client.HTTPException):
            note = "GitHub unavailable. Installed the bundled version. Check Updates later."
        else:
            if release:
                with tempfile.TemporaryDirectory(dir=ROOT) as folder:
                    try:
                        source = signed_source(Path(folder), release)
                        verify_source(source, release, control.VERSION)
                    except (OSError, http.client.HTTPException, subprocess.SubprocessError,
                            ValueError, tarfile.TarError) as exc:
                        raise ValueError("Could not download or verify the application update. "
                                         "Retry or deselect the update check to use the bundled version.") from exc
                    invoke(source, "install", *args)
                return "Installed the signed update. Reopen Setup to use the updated wizard."
    invoke(control.BASE, "install", *args)
    return note


def activate(source, release, accepted=None):
    before = control.release("current")
    verify_source(source, release, installed())
    service("daemon-reload")
    with readiness.exclusive(HOME):
        need(control.release("current") == before, "Installation changed. Review again.")
        readiness.require(review(release), accepted)
        was_running = running()
        service("stop", DASH)
        try:
            # The signed installer repeats native and journal checks under instance.lock.
            args = ["update", "--from-release", before]
            if accepted is not None:
                args.extend(["--reviewed", accepted])
            invoke(source, *args)
            need(installed() == release, "Unexpected installed version.")
            service("start", DASH)
            health()
            (ROOT / "latest.json").unlink(missing_ok=True)
        except Exception:
            service("stop", DASH)
            # Restore only this known-compatible code switch. Manual rollback stays strict.
            with readiness.exclusive(HOME, "instance.lock"):
                after = control.release("current")
                if after != before:
                    need(control.release("previous") == before and installed() == release,
                         "Unexpected installation. Check previous release manually.")
                    control.switch("current", before)
                    control.switch("previous", after)
            if was_running:
                service("start", DASH)
                health()
            raise


def apply(release, accepted=None):
    if release == control.VERSION:
        activate(control.BASE, release, accepted)
    else:
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            activate(signed_source(Path(folder), release), release, accepted)


def _record(name):
    try:
        value = json.loads((ROOT / name).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _progress(target, state):
    save(ROOT / "dashboard-update.json", json.dumps(dict(
        target=target, state=state, at=int(time.time()))).encode())


def dashboard_worker(target, digest):
    """Run outside the dashboard unit so restart and rollback can complete."""
    try:
        need(version(target) > version(control.VERSION) and
             re.fullmatch("[0-9a-f]{64}", digest), "Invalid review.")
        need(control.BASE == (HOME / "current").resolve(), "Dashboard changed.")
        _progress(target, "verifying")
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            source = signed_source(Path(folder), target)
            _progress(target, "installing")
            activate(source, target, digest)
    except Exception:
        _progress(target, "failed")
        raise
    _progress(target, "installed")


def dashboard(home, cfg, request):
    """Authenticated dashboard actions. No client-controlled files or URLs."""
    import vault
    action = request.get("operation")
    managed = (home == HOME and ROOT.is_dir() and
               (HOME / "current").resolve() == control.BASE and
               LAUNCHER.is_file())
    ready = managed and trusted()
    backup = managed and vault.POLICY.is_file()
    if action == "status":
        import full_auto
        return dict(version=control.VERSION, managed=managed, trusted=ready,
                    clbossInstalled=full_auto.installed(),
                    backup=backup, latest=_record("latest.json") if managed else {},
                    progress=_record("dashboard-update.json") if managed else {})
    need(managed, "Open Setup on the host that runs this dashboard.")
    if action in ("verifyBackup", "createBackup"):
        need(backup and _record("backup.json").get("node") == cfg["node"],
             "Configure backups for this node in local Setup first.")
        create = action == "createBackup"
        need(not create or request.get("confirm") is True, "Confirm backup creation.")
        result = vault.check(refresh=create, force=create)
        return dict(current=result["current"], saved=result["saved"])
    need(ready, "Signed updates require the installed release verification key.")
    if action == "check":
        try:
            return latest()
        except (OSError, ValueError, KeyError, TypeError):
            raise ValueError("GitHub check failed. Check connectivity and try again.") from None
    need(action in ("review", "pause", "install"), "Unknown System action.")
    target = request.get("version")
    cache = _record("latest.json")
    need(isinstance(target, str) and target == cache.get("version")
         and 0 <= time.time() - cache.get("checked", 0) < 86400
         and version(target) > version(control.VERSION), "Check GitHub again.")
    need(listening(), "Check the dashboard service in local Setup.")
    report = review(target)
    need(report["node"] == cfg["node"], "Node identity changed.")
    if action == "review":
        return report
    digest = report["digest"]
    need(request.get("confirm") is True and request.get("digest") == digest,
         "Review the current update and confirm again.")
    if action == "pause":
        need(report["schedules"], "Schedules changed. Review again.")
        readiness.pause(home, cfg["node"])
        return review(target)
    readiness.require(report, digest if request.get("acceptRisk") is True else None)
    # A fixed transient unit serializes installs for this Linux account.
    try:
        run("/usr/bin/systemd-run", "--user", "--collect", "--quiet",
            "--unit=zeus-dashboard-update", "--property=UMask=0077",
            "--property=NoNewPrivileges=yes", "--", sys.executable, "-IBS",
            str(Path(__file__).resolve()), target, digest)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError("Cannot start the updater. Check update status or use local Setup.") from None
    return dict(started=True)


if __name__ == "__main__":
    dashboard_worker(*sys.argv[1:])
