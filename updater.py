"""Authenticated dashboard and setup updates. Never change node software or databases."""

import http.client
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


def version(value):
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(-beta)?", value)
    need(match, "Unknown version.")
    return (*map(int, match.groups()[:3]), not match[4])


def installed():
    if not (HOME / "current").exists():
        return None
    return run(HOME / "zeus-control", "--version").decode().strip()


def latest():
    current = installed() or control.VERSION
    releases = json.loads(
        download(f"https://api.github.com/repos/{REPO}/releases?per_page=50", 2 << 20)
    )
    candidates = []
    for entry in releases:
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
    need(version(release) > version(installed()), "Choose a newer release.")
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
        except OSError:
            pass
        finally:
            conn.close()
        time.sleep(0.4)
    raise ValueError("Dashboard health check failed.")


def activate(source, release):
    before = control.release("current")
    need(
        version(release) > version(installed())
        and invoke(source, "--version").strip() == release,
        "Version mismatch or downgrade.",
    )
    service("daemon-reload")
    control.check_rollback()
    cfg = json.loads((HOME / "config.json").read_text())
    control.verify(cfg)
    was_running = running()
    service("stop", DASH)
    try:
        # The installer repeats the journal check with its exclusive instance lock held.
        control.check_rollback()
        invoke(source, "update")
        need(installed() == release, "Unexpected installed version.")
        service("start", DASH)
        health()
        (ROOT / "latest.json").unlink(missing_ok=True)
    except Exception:
        service("stop", DASH)
        if control.release("current") != before:
            need(
                control.release("previous") == before,
                "Check previous release manually.",
            )
            invoke(source, "rollback")
        if was_running:
            service("start", DASH)
        raise


def apply(release):
    if release == control.VERSION:
        activate(control.BASE, release)
    else:
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            activate(signed_source(Path(folder), release), release)
