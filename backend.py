"""Existing Knots backends. Only contact the endpoint selected by the operator."""

import json
import os
from pathlib import Path
import re
import socket
import subprocess
import time
from contextlib import contextmanager

from bridge import CHECKPOINT
from native import need


def discover():
    # Read only port hints. Never return credentials or scan the network.
    home = Path.home()
    paths = [
        home / ".bitcoin",
        home / ".bitcoin-knots",
        home / ".knots",
        home / "snap/bitcoin-core/common/.bitcoin",
        Path("/var/lib/bitcoind"),
    ]
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid != os.getuid() or (
                proc / "comm"
            ).read_text().strip() not in ("bitcoind", "bitcoin-qt"):
                continue
            for arg in (proc / "cmdline").read_bytes().split(b"\0"):
                if arg.startswith(b"-datadir=/"):
                    paths.append(Path(os.fsdecode(arg[9:])))
        except OSError:
            continue
    choices = []
    for path in dict.fromkeys(paths):
        try:
            if (
                not (path / ".cookie").is_file()
                and not (path / "bitcoin.conf").is_file()
            ):
                continue
            hint = 8332
            cfg = path / "bitcoin.conf"
            if cfg.is_file() and cfg.stat().st_size < 1048576:
                active = True
                for line in cfg.read_text(errors="replace").splitlines():
                    if line.strip().startswith("["):
                        active = line.strip() == "[main]"
                    m = re.fullmatch(r"\s*rpcport\s*=\s*(\d{1,5})\s*", line)
                    if active and m:
                        hint = int(m[1])
            choices.append(dict(path=str(path), port=hint))
        except OSError:
            continue
    return choices


def port(value):
    need(
        re.fullmatch(r"[0-9]{1,5}", str(value)) and 1 <= int(value) <= 65535,
        "Invalid RPC port.",
    )
    return int(value)


def tunnel(host, remote):
    need(
        re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", host),
        "Use an SSH host alias.",
    )
    return [
        "/usr/bin/ssh",
        "-NT",
        "-oBatchMode=yes",
        "-oStrictHostKeyChecking=yes",
        "-oExitOnForwardFailure=yes",
        "-oConnectTimeout=8",
        "-oServerAliveInterval=20",
        "-oServerAliveCountMax=3",
        "-oControlMaster=no",
        "-oControlPath=none",
        "-L",
        f"127.0.0.1:18442:127.0.0.1:{port(remote)}",
        host,
    ]


@contextmanager
def temporary_link(cmd):
    if not cmd:
        yield
        return
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 18442))
    child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(110):
            need(
                child.poll() is None,
                "SSH failed. Check host trust, key access and port forwarding.",
            )
            try:
                with socket.create_connection(("127.0.0.1", 18442), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise ValueError("SSH tunnel timed out.")
        yield
    finally:
        child.terminate()
        try:
            child.wait(3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def settings(args):
    kind = args.get("backend", "new")
    need(kind in ("local", "remote", "new"), "Unknown Knots option.")
    if kind == "new":
        return 18441, "", None
    rpc = port(args.get("rpcport", 8332))
    link = None
    if kind == "remote":
        link = tunnel(args.get("host", ""), rpc)
        rpc = 18442
    user = args.get("rpcuser", "")
    secret = args.get("rpcpassword", "")
    if user or secret or link:
        need(
            re.fullmatch(r"[\w.-]{1,80}", user, re.ASCII)
            and re.fullmatch(r"[!-~]{1,256}", secret)
            and "#" not in secret,
            "Provide a dedicated RPC user and password without spaces or #.",
        )
        auth = f"rpcuser={user}\nrpcpassword={secret}\n"
    else:
        directory = Path(args.get("datadir", ""))
        cookie = directory / ".cookie"
        need(
            directory.is_absolute()
            and not cookie.is_symlink()
            and cookie.is_file()
            and os.access(cookie, os.R_OK)
            and not re.search(r"[\r\n#]", str(directory)),
            "Choose the running Knots folder with a readable .cookie or supply RPC credentials.",
        )
        auth = f"rpccookiefile={cookie}\n"
    return rpc, f"rpcconnect=127.0.0.1\nrpcport={rpc}\n" + auth, link


def validate(cli):
    try:
        info = json.loads(cli("getblockchaininfo"))
        need(
            info["chain"] == "main"
            and info["initialblockdownload"] is False
            and not info.get("pruned")
            and info["blocks"] >= 961640,
            "A synchronized, unpruned XBT mainnet backend is required.",
        )
        need(
            cli("getblockhash", "961640").strip().decode() == CHECKPOINT,
            "Wrong XBT checkpoint. Check your Knots network.",
        )
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, KeyError):
        raise ValueError(
            "Could not verify Knots. Check the RPC endpoint, authentication and sync status."
        ) from None
