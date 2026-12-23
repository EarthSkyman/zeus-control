"""User-session preferences and writable mounted storage."""

import os
from pathlib import Path
import re
import subprocess
from provision import private, run
from native import need


def volumes():
    found = []
    for line in Path("/proc/self/mountinfo").read_text(errors="replace").splitlines():
        fields = line.split()
        name = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4])
        path = Path(name)
        if not name.startswith(
            ("/media/", "/mnt/", "/run/media/", str(Path.home()) + "/")
        ) or "rw" not in fields[5].split(","):
            continue
        if (
            os.access(path, os.W_OK | os.X_OK)
            and path.is_dir()
            and path.resolve() == path
        ):
            found.append(name)
    return sorted(set(found))


def destination(req, field):
    choice = req.get(field + "Drive", "")
    if not choice:
        return req[field]
    need(
        choice in volumes(), "Reconnect the selected drive or choose a mounted folder."
    )
    directory = Path(choice) / (
        "Zeus-Recovery-Key" if field == "keys" else "Zeus-Backups"
    )
    private(directory)
    return str(directory)


def lingering():
    try:
        return (
            run(
                "/usr/bin/loginctl",
                "show-user",
                str(os.getuid()),
                "-p",
                "Linger",
                "--value",
                timeout=4,
            ).strip()
            == b"yes"
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def startup(enabled):
    need(type(enabled) is bool, "Choose a startup option.")
    try:
        run(
            "/usr/bin/loginctl",
            "enable-linger" if enabled else "disable-linger",
            str(os.getuid()),
            timeout=60,
        )
        need(lingering() is enabled, "Startup unchanged.")
    except (ValueError, OSError, subprocess.SubprocessError):
        raise ValueError(
            "Your login policy blocked the change. Ask an administrator to adjust lingering for this account."
        ) from None
