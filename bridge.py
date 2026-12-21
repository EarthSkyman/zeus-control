"""Pinned XBT CLN adapter for Linux."""

import json
import time
import re
import socket
from functools import lru_cache
import struct
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from manager import Manager, NotSubmitted, Syncing
from native import need, rejection


class NativeError(ValueError):
    """Validated error reply. Do not retain native text, data or RPC arguments."""

    def __init__(self, method, error, params=None):
        code = error.get("code")
        need(type(code) is int and -(2**31) <= code < 2**31, "invalid RPC code")
        data = error.get("data")
        stage = data.get("method") if type(data) is dict else None
        self.code = code
        self.stage = (
            stage if stage in ("connect", "fundchannel_start", "fundchannel_complete") else "unknown"
        )
        self.leg = None
        if (
            method == "fundchannel"
            and type(data) is dict
            and data.get("id")
            and data["id"] == (params or {}).get("id")
        ):
            self.leg = 1
        if method == "multifundchannel" and type(data) is dict:
            for index, dest in enumerate((params or {}).get("destinations", []), 1):
                if data.get("id") == dest["id"]:
                    self.leg = index
        message = str(error.get("message", "")).lower()
        self.reason = next(
            (
                label
                for phrase, label in (
                    ("too small", "below minimum"),
                    ("minimum channel", "below minimum"),
                    ("below minimum", "below minimum"),
                    ("sat, which is below", "below minimum"),
                    ("feerate", "fee policy"),
                    ("dust", "dust limit"),
                    ("insufficient", "insufficient funds"),
                    ("not connected", "disconnected"),
                    ("timed out", "timeout"),
                    ("channel type", "channel type"),
                    ("private channel", "publicity policy"),
                    ("refus", "refused"),
                    ("reject", "rejected"),
                )
                if phrase in message
            ),
            "unspecified",
        )
        super().__init__("failed " + method)


READS = {
    "getchaininfo",
    "getrawblockbyheight",
    "listfunds",
    "listpeerchannels",
    "listpeers",
    "listchannels",
    "listnodes",
    "listtransactions",
    "listforwards",
    "listinvoices",
    "listsendpays",
    "listaddresses",
    "listchainmoves",
    "bkpr-listincome",
    "listconfigs",
    "help",
    "feerates",
}
WRITES = {
    "close",
    "splicein",
    "spliceout",
    "setconfig",
    "connect",
    "fundchannel",
    "multifundchannel",
    "setchannel",
    "invoice",
    "sendpay",
    "waitsendpay",
}


class Fault(ValueError):
    def __init__(self, method, exc):
        self.stage, self.code, self.leg = exc.stage, exc.code, exc.leg
        where = " · destination " + str(exc.leg) if exc.leg else ""
        stage = " · " + exc.stage if exc.stage != "unknown" else ""
        reason = exc.reason
        if reason == "unspecified":
            reason = {
                401: "connection failed",
                400: "no known address",
                204: "route failed",
                200: "payment still pending",
            }.get(exc.code, "native refusal")
        super().__init__(f"CLN {method} ({exc.code}){where}{stage} · {reason}")


def bounded_request(path, scope, method, params, timeout=5):
    """Preserve safe diagnostics at the verified RPC boundary."""
    need(
        method in READS | WRITES | {"getinfo"},
        "Unsupported method",
    )
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(
            {"connect": timeout, "waitsendpay": 16, "splicein": 90, "spliceout": 90}.get(method, 38)
        )
        sock.connect(str(path))
        need(
            struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[:2] == scope,
            "Wrong RPC process",
        )
        sock.sendall(json.dumps(dict(id=1, jsonrpc="2.0", method=method, params=params)).encode() + b"\n\n")
        data = bytearray()
        while not data.endswith(b"\n\n"):
            part = sock.recv(65536)
            need(part and len(data) + len(part) <= 24000000, "Invalid RPC framing")
            data.extend(part)
    reply = json.loads(data)
    need(
        type(reply["id"]) is int
        and reply["id"] == 1
        and reply["jsonrpc"] == "2.0"
        and ("result" in reply) != ("error" in reply),
        "Invalid RPC response",
    )
    if "result" in reply:
        return reply["result"]
    err = reply["error"]
    need(isinstance(err, dict), "Invalid RPC error")
    fault = Fault(method, NativeError(method, err, params))
    if method in ("fundchannel", "multifundchannel"):
        fault.rejection = rejection(err)
    d = err.get("data")
    if (
        method == "waitsendpay"
        and fault.code == 204
        and isinstance(d, dict)
        and d.get("payment_hash", params["payment_hash"]) == params["payment_hash"]
    ):
        fault.route_error = {
            k: d[k] for k in ("erring_index", "erring_direction", "failcode") if type(d.get(k)) is int
        }
        for key, pattern in (
            ("erring_channel", r"[0-9]{1,8}x[0-9]{1,8}x[0-9]{1,5}"),
            ("failcodename", r"[A-Z0-9_]{1,80}"),
        ):
            if re.fullmatch(pattern, str(d.get(key, ""))):
                fault.route_error[key] = d[key]
    raise fault


VERSION = "v26.06.10-blake2b.4"
CHECKPOINT = "0000000000000050c1e5f69672f459293be14f46e5a494e7a8c8541396f18eeb"


def credentials(path):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(5)
        sock.connect(str(path))
        return struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[:2]


@lru_cache(maxsize=8)
def checkpoint(path, scope, inode):
    block = bounded_request(path, scope, "getrawblockbyheight", {"height": 961640})
    need(block.get("blockhash") == CHECKPOINT, "Wrong XBT checkpoint.")


@lru_cache(maxsize=8)
def tip_time(path, scope, height, minute):
    block = bounded_request(path, scope, "getrawblockbyheight", {"height": height})
    header = bytes.fromhex(block["block"][:328])
    need(len(header) == 164, "Invalid block.")
    return int.from_bytes(header[68:72], "little")


def check_node(info, pin):
    need(
        info["network"] == "bitcoin"
        and info["version"] == VERSION
        and int(info["our_features"]["init"], 16) & (1 << 512)
        and re.fullmatch(r"0[23][0-9a-f]{64}", info["id"])
        and info["id"] == pin,
        "Wrong node, network or XBT CLN build.",
    )


def enroll(path, pin=None, address=None):
    scope = credentials(path)
    info = bounded_request(path, scope, "getinfo", {})
    check_node(info, info["id"] if pin is None else pin)
    checkpoint(path, scope, path.stat().st_ino)
    rows = bounded_request(path, scope, "listaddresses", {"address": address} if address else {})[
        "addresses"
    ]
    if not address:
        address = next((x.get("bech32") for x in rows if x.get("bech32")), None)
    need(
        address
        and re.fullmatch("bc1q[a-z0-9]{38,60}", address)
        and any(x.get("bech32") == address for x in rows),
        "Provide a CLN-owned bech32 address. Generate one with lightning-cli newaddr if needed.",
    )
    return dict(socket=str(path), uid=scope[1], node=info["id"], address=address)


def site(cfg, home):
    path = Path(cfg["socket"])
    scope = credentials(path)
    need(scope[1] == cfg["uid"], "RPC owner changed.")

    def identity():
        info = bounded_request(path, scope, "getinfo", {})
        check_node(info, cfg["node"])
        return info

    def sync(info):
        try:
            chain = bounded_request(path, scope, "getchaininfo", {})
            h = info["blockheight"]
            return (
                chain["chain"] == "main"
                and chain["ibd"] is False
                and h == chain["headercount"] == chain["blockcount"] > 961640
                and not any(k.startswith("warning") for k in info)
                and -7200 < time.time() - tip_time(path, scope, h, int(time.time() // 60)) < 10800
            )
        except (ValueError, KeyError, TypeError, OSError):
            return False

    def guard(method, params):
        need((home / "enabled").is_file(), "Management disabled.")
        info = identity()
        if method in (
            "invoice",
            "sendpay",
            "fundchannel",
            "multifundchannel",
            "splicein",
            "spliceout",
            "restart",
            "close",
        ):
            if not sync(info):
                raise Syncing("CLN or chain is synchronizing.")
        if method == "close":
            need(
                set(params) == {"id", "unilateraltimeout"}
                and re.fullmatch("[0-9a-f]{64}", params["id"])
                and type(params["unilateraltimeout"]) is int
                and params["unilateraltimeout"] == 0,
                "Only exact-channel cooperative closure is supported.",
            )
        if method in ("splicein", "spliceout"):
            need(
                set(params) == {"channel", "amount"}
                and re.fullmatch("[0-9a-f]{64}", params["channel"])
                and re.fullmatch("[1-9][0-9]{0,15}", params["amount"]),
                "Invalid wallet splice.",
            )
        if method == "sendpay":
            need(params["route"][-1]["id"] == cfg["node"], "Only self-payments allowed.")

    def guarded(method, params, begin):
        need(method in WRITES - {"waitsendpay"}, "Unsupported write.")
        try:
            guard(method, params)
        except Syncing:
            raise
        except ValueError as exc:
            raise NotSubmitted(str(exc)) from None
        except (KeyError, OSError, subprocess.SubprocessError):
            raise NotSubmitted("Node checks unavailable") from None
        begin()
        return request(method, params)

    def rpc(method, **params):
        need(method in READS | WRITES, "Unsupported RPC.")
        if method in WRITES:
            guard(method, params)
        return request(method, params)

    def request(method, params):
        try:
            return bounded_request(path, scope, method, params, params.pop("_connect_timeout", 5))
        except TimeoutError:
            if method == "connect":
                raise ValueError("Peer connection timed out. Refresh to check the link") from None
            raise

    identity()
    checkpoint(path, scope, path.stat().st_ino)
    address = cfg["address"]
    need(
        any(x.get("bech32") == address for x in rpc("listaddresses", address=address)["addresses"]),
        "Receiving address no longer verified.",
    )
    from settings import Settings

    manager = Manager(home, rpc, identity, [], address)
    manager.sync = sync
    manager.guarded = guarded
    manager.settings = Settings(
        rpc,
        guard,
        home / "options.conf" if cfg.get("manage_options") else None,
        BASE / "options.json",
        cfg.get("service"),
        scope[0],
    )
    return manager
