"""Private per-user node installation. No root calls or external service edits."""

import backend
import json
import hashlib
import ipaddress
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

import bridge
from native import need
from integration import owned

ROOT = Path.home() / ".local/share/zeus-system"
NODE = ROOT / "node"
SOCKET = NODE / "lightning/bitcoin/lightning-rpc"
CACHE = Path.home() / ".cache/zeus-control"
CLN = "clightning-v26.06.10-blake2b.4-Ubuntu-24.04-amd64.tar.xz"
KNOTS = "bitcoin-29.5.1.knots20260508-x86_64-linux-gnu.tar.gz"
SOURCES = {
    CLN: (
        "privkeyio/lightning/releases/download/v26.06.10-blake2b.4/",
        "35596eb5c82b663fcef9ee2257462aea1969ddd619e1ae38e058bc3198c2259c",
    ),
    KNOTS: (
        "bitcoinknots/bitcoin/releases/download/v29.5.1.knots20260508/",
        "7a15eca0ea948d3ec162e571551374ebe4b41e5c0daa88f58d48a03ef3f1b93a",
    ),
}


def private(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    need(
        path.resolve() == path
        and owned(path, True)
        and not path.stat().st_mode & 0o077,
        "Use a private, operator-owned directory without symbolic links.",
    )


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def run(*cmd, timeout=30, data=None):
    p = subprocess.run(
        cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout
    )
    need(
        p.returncode == 0,
        f"{Path(cmd[0]).name} failed. Check permissions, service status and storage.",
    )
    return p.stdout


def service(*args):
    return run("/usr/bin/systemctl", "--user", *args, timeout=90).decode().strip()


def download(url, limit):
    need(
        url.startswith("https://github.com/")
        or url.startswith("https://api.github.com/")
        or url.startswith(
            "https://raw.githubusercontent.com/EarthSkyman/zeus-control/"
        ),
        "Invalid download source.",
    )
    with urllib.request.urlopen(url, timeout=25) as response:
        need(response.url.startswith("https://"), "Insecure redirect.")
        data = response.read(limit + 1)
        need(0 < len(data) <= limit, "Unexpected download size.")
        return data


def binaries(dest):
    private(CACHE)
    for name, (repo, digest) in SOURCES.items():
        path = CACHE / name
        if not path.exists():
            data = download("https://github.com/" + repo + name, 160 << 20)
            need(
                hashlib.sha256(data).hexdigest() == digest,
                "Download checksum mismatch.",
            )
            save(path, data)
        need(owned(path) and path.stat().st_size <= 160 << 20, "Unsafe cached archive.")
        with path.open("rb") as f:
            need(
                hashlib.file_digest(f, "sha256").hexdigest() == digest,
                "Cached archive checksum mismatch.",
            )
            f.seek(0)
            with tarfile.open(fileobj=f) as archive:
                for entry in archive:
                    rel = (
                        entry.name.removeprefix("./usr/")
                        if name == CLN
                        else entry.name.partition("/")[2]
                    )
                    if name == KNOTS and rel not in ("bin/bitcoin-cli", "bin/bitcoind"):
                        continue
                    if not entry.isfile() or not rel.startswith(
                        ("bin/", "libexec/c-lightning/")
                    ):
                        continue
                    need(".." not in Path(rel).parts, "Unsafe archive path.")
                    target = dest / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.extractfile(entry) as src, target.open("xb") as out:
                        shutil.copyfileobj(src, out)
                    target.chmod(0o700)
    for tool in ("bitcoind", "bitcoin-cli", "lightningd", "lightning-cli"):
        run(dest / "bin" / tool, "--version")


def detect():
    candidates = [
        SOCKET,
        Path.home() / ".lightning/bitcoin/lightning-rpc",
        Path("/run/lightning/lightning-rpc"),
        Path("/var/lib/lightning/bitcoin/lightning-rpc"),
    ]
    candidates.extend(Path.home().glob(".lightning*/bitcoin/lightning-rpc"))
    return list(
        dict.fromkeys(
            str(p) for p in candidates if p.is_socket() and os.access(p, os.W_OK)
        )
    )


def probe(path):
    if path.is_dir():
        from lnd import Client
        i = Client(path).identity()
        return dict(backend="lnd", addresses=[], alias=i["alias"], node=i["id"],
                    height=i["blockheight"], synced=i["synced"], version=i["version"], peers=i["num_peers"])
    need(
        path.is_absolute() and path.is_socket(),
        "Select the full path of a local CLN socket.",
    )
    scope = bridge.credentials(path)
    info = bridge.bounded_request(path, scope, "getinfo", {})
    bridge.check_node(info, info["id"])
    synced = bridge.synchronized(path, scope, info)
    if synced:
        bridge.checkpoint(path, scope, path.stat().st_ino)
    return dict(
        addresses=[a.get("type", "") for a in info.get("address", [])],
        alias=info.get("alias", ""),
        node=info["id"],
        height=info["blockheight"],
        synced=synced,
        version=info["version"],
        peers=info.get("num_peers", 0),
    )


def config(args):
    alias = args["alias"].strip()
    need(
        re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 ._-]{0,31}", alias),
        "Use 1–32 letters, digits, spaces, periods, underscores or hyphens.",
    )
    tor = args.get("tor") is True
    lines = [
        "network=bitcoin",
        "alias=" + alias,
        "bitcoin-cli=" + str(NODE / "bin/bitcoin-cli"),
        "bitcoin-datadir=" + str(NODE / "chain"),
        "bitcoin-rpcconnect=127.0.0.1",
        f"bitcoin-rpcport={backend.settings(args)[0]}",
        "disable-plugin=clnrest",
        "disable-plugin=cln-grpc",
        "disable-plugin=commando",
        "disable-plugin=exposesecret",
        "disable-plugin=recklessrpc",
    ]
    mirror = args.get("mirror", "").strip()
    if mirror:
        directory = Path(mirror)
        need(
            re.fullmatch(r"/[A-Za-z0-9._/-]+", mirror)
            and directory.resolve() == directory
            and owned(directory, True)
            and not directory.stat().st_mode & 0o077
            and not any(directory.iterdir()),
            "Use an empty, private, always-mounted local replica directory without spaces.",
        )
        lines.append(
            f"wallet=sqlite3://{NODE}/lightning/bitcoin/lightningd.sqlite3:{directory}/lightningd.sqlite3"
        )
    for version, bind in [(4, "0.0.0.0"), (6, "[::]")]:
        addr = args.get("ipv" + str(version), "").strip()
        if addr:
            ip = ipaddress.ip_address(addr)
            need(
                ip.version == version
                and ip.is_global
                and not ip.is_multicast
                and "%" not in addr,
                "Use a globally routable address for each selected IP family.",
            )
            host = f"[{ip}]" if version == 6 else str(ip)
            lines.extend([f"bind-addr={bind}:9735", f"announce-addr={host}:9735"])
    public = any(s.startswith("bind-addr=") for s in lines)
    if not public:
        lines.append("bind-addr=127.0.0.1:9735")
    if tor:
        lines.extend(["proxy=127.0.0.1:19050", "addr=statictor:127.0.0.1:19051"])
        if not public:
            lines.append("always-use-proxy=true")
    return "\n".join(lines) + "\n"


def create(args):
    rpc, auth, link = backend.settings(args)
    conf = config(args)
    need(
        platform.machine() == "x86_64"
        and re.fullmatch(r"/[A-Za-z0-9._/-]+", str(ROOT))
        and len(os.fsencode(SOCKET)) < 108,
        "Managed mode needs amd64 and a short home path without spaces.",
    )
    need(
        not NODE.exists() and not detect(), "A node already exists. Connect it instead."
    )
    need(
        shutil.disk_usage(ROOT).free >= (2 if auth else 20) * 2**30,
        "Allow 2 GiB to start with existing Knots or 20 GiB plus full chain space for new Knots.",
    )
    need(args.get("confirm") is True, "Confirm the new node and storage requirements.")
    for port in ([9735] if auth else [18441, 9735]) + (
        [19050, 19051] if args.get("tor") else []
    ):
        import socket

        with socket.socket() as s:
            s.bind(("0.0.0.0", port))
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        dest = Path(temp) / "node"
        dest.mkdir()
        binaries(dest)
        for folder in ["chain", "lightning", "tor"]:
            (dest / folder).mkdir(mode=0o700)
        save(
            dest / "chain/bitcoin.conf",
            auth.encode()
            if auth
            else b"server=1\nlisten=0\ndisablewallet=1\nrpcbind=127.0.0.1\nrpcallowip=127.0.0.1\nrpcport=18441\n",
        )
        if auth:
            save(dest / "external", b"1")
            if link:
                save(
                    dest / "tunnel.json",
                    json.dumps([args["host"], args["rpcport"]]).encode(),
                )
            with backend.temporary_link(link):
                backend.validate(
                    lambda *method: run(
                        dest / "bin/bitcoin-cli",
                        "-datadir=" + str(dest / "chain"),
                        "-rpcclienttimeout=10",
                        *method,
                        timeout=15,
                    )
                )
        save(dest / "lightning/config", conf.encode())
        if args.get("tor"):
            save(
                dest / "tor/torrc",
                f"DataDirectory {NODE}/tor\nSocksPort 127.0.0.1:19050\nControlPort 127.0.0.1:19051\nCookieAuthentication 1\n".encode(),
            )
        dest.rename(NODE)
    start()


def start():
    need((NODE / "lightning/config").is_file(), "No managed installation.")
    service("daemon-reload")
    units = [] if (NODE / "external").exists() else ["zeus-knots.service"]
    if (NODE / "tunnel.json").exists():
        units.append("zeus-tunnel.service")
    if (NODE / "tor/torrc").exists():
        units.append("zeus-tor.service")
    if units:
        service("enable", "--now", *units)
    service("enable", "--now", "zeus-cln.service")


def create_lnd(req):
    """New user-local Lightning Fork node. Wallet creation stays in lncli."""
    import http.client
    import base64
    import backend

    root = Path.home() / ".lnd"
    need(
        not root.exists() and not root.is_symlink() and req.get("confirm") is True,
        "Use an empty LND installation. Existing directories are never replaced.",
    )
    need(Path("/usr/lib/zeus-control/lnd").is_file(), "Install the unified Debian package first.")
    alias = req["alias"].strip()
    need(
        re.fullmatch(r"[\w .-]+", alias) and len(alias.encode()) <= 32,
        "Use a short alias (32 bytes maximum).",
    )
    cookie = Path(req["datadir"]) / ".cookie"
    need(
        cookie.is_absolute()
        and cookie.resolve() == cookie
        and cookie.is_file()
        and not re.search(r"[\r\n#]", str(cookie)),
        "Select a local Knots folder with a readable cookie.",
    )
    auth = base64.b64encode(cookie.read_bytes().strip()).decode()
    port = backend.port(req["port"])

    def query(method, *params):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request(
                "POST",
                "/",
                json.dumps(dict(id=1, method=method, params=list(params))),
                {"Authorization": "Basic " + auth, "Content-Type": "application/json"},
            )
            res = conn.getresponse()
            need(res.status == 200, "Check Knots RPC access.")
            result = json.loads(res.read(1 << 20))["result"]
            return (result if isinstance(result, str) else json.dumps(result)).encode()
        finally:
            conn.close()

    backend.validate(lambda method, *p: query(method, *map(int, p)))
    publishers = {x["type"]: x["address"] for x in json.loads(query("getzmqnotifications"))}
    for topic in ("pubrawblock", "pubrawtx"):
        need(
            re.fullmatch(r"tcp://127\.0\.0\.1:[0-9]+", publishers.get(topic, "")),
            "Enable local Knots raw block and transaction ZMQ notifications.",
        )
    listen = {"local": "127.0.0.1", "ipv4": "0.0.0.0", "ipv6": "[::]", "tor": "127.0.0.1"}[req["network"]]
    config = f"""[Application Options]
alias={alias}
listen={listen}:9735
rpclisten=127.0.0.1:10009
restlisten=127.0.0.1:8080
[Bitcoin]
bitcoin.mainnet=true
bitcoin.node=bitcoind
[Bitcoind]
bitcoind.rpchost=127.0.0.1:{port}
bitcoind.rpccookie={cookie}
bitcoind.zmqpubrawblock={publishers['pubrawblock']}
bitcoind.zmqpubrawtx={publishers['pubrawtx']}
"""
    if req["network"] == "tor":
        config += "[Tor]\ntor.active=true\ntor.v3=true\n"
    root.mkdir(mode=0o700)
    save(root / "lnd.conf", config.encode())
    service("daemon-reload")
    service("enable", "--now", "zeus-lnd.service")
