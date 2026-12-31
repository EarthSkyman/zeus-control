"""Optional local XBT2 build. Never invoked by the dashboard or update worker."""
import hashlib
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request

SOURCE = "https://github.com/ksedgwic/clboss/releases/download/v0.17.4/clboss-v0.17.4.tar.gz"
SOURCE_SHA = "eabf7c0d27e19994c957609a92b5c8013cba6b66e5ebd44d78aa6b9f0d7bf9ae"
PATCH_SHA = "e920ee4c4df97d309cd4b1f560f0f2251a5b55c60170b9ee6c04f022f13bca15"
PLUGIN = Path("/usr/local/libexec/zeus-clboss-v0.17.4-xbt2")
LICENSE = Path("/usr/local/share/doc") / PLUGIN.name / "COPYING"


def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Checksum mismatch for {path.name}. Stop and verify the Zeus installation.")


def check_target(dest):
    if os.path.lexists(dest):
        raise ValueError(f"{dest} already exists. Ask the administrator to verify it. Nothing overwritten.")
    for directory in dest.parents:
        if os.path.lexists(directory):
            st = directory.lstat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid or st.st_mode & 0o022:
                raise ValueError(f"Unsafe installation directory {directory}.")


def dependencies(distro):
    if distro in ("debian", "ubuntu"):
        deps = "build-essential pkg-config libev-dev libsqlite3-dev libunwind-dev patch"
        if not shutil.which("curl-config"):
            deps += " libcurl4-gnutls-dev"
        return ["apt-get", "--no-remove", "install", *deps.split()]
    if distro == "fedora":
        return "dnf install gcc-c++ make pkgconf-pkg-config libev-devel libcurl-devel sqlite-devel libunwind-devel patch".split()
    raise ValueError("See Native plugin setup in OPERATIONS.md for manual installation.")


def main():
    if os.geteuid() == 0:
        raise ValueError("Run as the regular Zeus user without sudo.")
    os.environ["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    patch = Path(__file__).resolve().with_name("clboss-xbt.patch")
    verify(patch, PATCH_SHA)
    check_target(PLUGIN)
    check_target(LICENSE)
    deps = dependencies(platform.freedesktop_os_release()["ID"])
    print("Optional CLBOSS v0.17.4 XBT2 for local XBT Core Lightning. Stop any previous CLBOSS first.")
    print("Build from verified source and install", PLUGIN, "and its license. Full Auto stays off.")
    print("Administrator access is required for installation. Build dependencies:", *deps)
    if input("Continue on this CLN host? [y/N] ").strip().lower() not in ("y", "yes"):
        return
    with tempfile.TemporaryDirectory(prefix="zeus-clboss-") as work:
        archive = Path(work) / "clboss.tar.gz"
        with urllib.request.urlopen(SOURCE, timeout=60) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out)
        verify(archive, SOURCE_SHA)
        if not all(shutil.which(x) for x in ("patch", "make", "g++", "curl-config", "pkg-config")) or not (
            Path("/usr/include/ev.h").is_file()
            and subprocess.call(["pkg-config", "--exists", "sqlite3", "libunwind"]) == 0
        ):
            subprocess.run(["sudo", *deps], check=True)
        subprocess.run(["tar", "-xzf", archive], cwd=work, check=True)
        src = Path(work) / "clboss-0.17.4"
        with patch.open("rb") as stream:
            subprocess.run(["patch", "--batch", "--fuzz=0", "-p1"], stdin=stream, cwd=src, check=True)
        subprocess.run(["./configure"], cwd=src, check=True)
        subprocess.run(["make", "-j2"], cwd=src, check=True)
        for name, mode, target in (("COPYING", "0644", LICENSE), ("clboss", "0755", PLUGIN)):
            check_target(target)
            subprocess.run(["sudo", "install", "-DT", "-o", "root", "-g", "root", "-m", mode,
                            src / name, target], check=True)
    print("Installed. Open Automations → Full Auto and click Reload. Review permissions before starting.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, EOFError, subprocess.CalledProcessError) as error:
        sys.exit(f"CLBOSS setup stopped. {error}")
