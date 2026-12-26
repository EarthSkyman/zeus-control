"""One independently configured dashboard per Linux operator."""
from dataclasses import dataclass
import json
from pathlib import Path
import socket

from native import need
import provision


def available(port):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            raise ValueError(f"Dashboard port {port} unavailable. Choose another port.") from exc


@dataclass(frozen=True)
class Ports:
    dashboard: int = 8790
    setup: int = 8791

    def __post_init__(self):
        for port in (self.dashboard, self.setup):
            need(type(port) is int and 1024 <= port <= 65535, "Use ports from 1024 to 65535.")
        need(self.dashboard != self.setup, "Setup and dashboard need different ports.")

    def save(self):
        provision.save(provision.ROOT / "ports.json", json.dumps(vars(self)).encode())


def read():
    path = provision.ROOT / "ports.json"
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return Ports()
    need(isinstance(data, dict) and set(data) == {"dashboard", "setup"}, "Invalid instance ports.")
    return Ports(**data)


def owns_listener(pid, port, host="127.0.0.1"):
    address = socket.inet_aton(host)[::-1].hex().upper()
    # The same HTML can be served by another operator on this host.
    if not pid.isdecimal() or int(pid) <= 0:
        return False
    try:
        sockets = set()
        for fd in Path(f"/proc/{pid}/fd").iterdir():
            try:
                sockets.add(str(fd.readlink()))
            except FileNotFoundError:
                continue  # Another request closed its descriptor.
        with open("/proc/net/tcp") as table:
            for line in table:
                fields = line.split()
                if (fields[1] == f"{address}:{port:04X}" and fields[3] == "0A"
                        and f"socket:[{fields[9]}]" in sockets):
                    return True
    except OSError:
        return False
    return False
