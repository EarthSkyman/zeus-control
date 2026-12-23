"""Offline replay of a published, signed dashboard upgrade on disposable Debian/Ubuntu."""

import sys
import os
from pathlib import Path
import subprocess
import urllib.error
from unittest.mock import patch

if not Path("/.dockerenv").is_file() or Path.home() != Path("/home/tester"):
    raise SystemExit(78)

sys.path[:0] = ["/usr/lib/zeus-control", "/tmp/old/tests"]
import updater, provision, control
from test_install import Install

os.umask(0o077)
provision.private(provision.ROOT)
assert updater.trusted()
t = Install()
t.setUp()
proc = None


def running():
    return proc is not None and proc.poll() is None


def service(action, *args):
    global proc
    if action == "stop" and running():
        proc.terminate()
        proc.wait(timeout=15)
    if action == "start":
        proc = subprocess.Popen(
            [control.HOME / "zeus-control"], stdout=subprocess.DEVNULL
        )


def replay(url, limit):
    if url.startswith("https://github.com/"):
        raise urllib.error.HTTPError(url, 404, "missing", {}, None)
    assert url.startswith(
        "https://raw.githubusercontent.com/EarthSkyman/zeus-control/refs/heads/downloads/beta-3/"
    )
    return Path("/tmp", url.split("/")[-1]).read_bytes()


try:
    updater.invoke(
        Path("/tmp/old"), "install", "--socket", t.server.server_address, "--read-only"
    )
    assert updater.installed() == "0.2.0-beta"
    with (
        patch.object(updater, "download", replay),
        patch.object(updater, "service", service),
        patch.object(updater, "running", running),
    ):
        updater.apply("0.3.0-beta")
        assert running() and updater.installed() == "0.3.0-beta"
        print("Signed Beta 2 to Beta 3 verified with packaged trust key")
finally:
    service("stop")
    t.doCleanups()
