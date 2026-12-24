#!/usr/bin/python3 -IBS
"""Stable unprivileged entry point. Follow the same release link as the dashboard."""
import os
from pathlib import Path
import re
import sys

SYSTEM = Path("/usr/lib/zeus-control")
HOME = Path.home() / ".local/share/zeus-control"


def version(directory):
    text = (directory / "control.py").read_text()
    match = re.search(r'^VERSION = "(\d+)\.(\d+)\.(\d+)(-beta)?"$', text, re.M)
    if not match:
        raise ValueError("Invalid setup version.")
    return (*map(int, match.groups()[:3]), not match[4])


def choose():
    # Keep packaged setup available for first install, older dashboards and rollback.
    active = (HOME / "current").resolve()
    if (active.parent == HOME.resolve() and active.name.startswith("release-")
            and (active / "wizard.py").is_file() and (active / ".managed").is_file()
            and version(active) >= version(SYSTEM)):
        return active
    return SYSTEM


if __name__ == "__main__":
    if os.getuid() == 0 or os.geteuid() == 0:
        sys.exit("Run Zeus Control as the node operator.")
    path = choose() / "wizard.py"
    os.execv("/usr/bin/python3", ["python3", "-IBS", str(path), *sys.argv[1:]])
