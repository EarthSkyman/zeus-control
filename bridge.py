"""Pinned XBT CLN adapter for Linux."""

import json
import os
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
from native import need, rejection, batch_script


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
    "listinvoices", "listoffers",
    "listsendpays",
    "listaddresses",
    "listchainmoves",
    "bkpr-listincome",
    "listconfigs",
    "help",
    "feerates",
}
WRITES = {
    "wallet_batch",
    "close",
    "splicein",
    "spliceout",
    "setconfig",
    "connect",
    "fundchannel",
    "multifundchannel",
    "setchannel",
    "invoice", "offer", "disableoffer",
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


_BOSS = object()


def bounded_request(path, scope, method, params, timeout=5, *, authority=None):
    """Preserve safe diagnostics at the verified RPC boundary."""
    import full_auto
    need(
        method in READS | WRITES | {"getinfo"}
        or (method == "check" and params.get("command_to_check") == "stfu_channels"
            and set(params) == {"command_to_check", "channel_ids"})
        or (method=="plugin" and params=={"subcommand":"list"})
        or (authority is _BOSS and method in ("clboss-status","xrebalance-stats") and not params)
        or (method == "plugin" and authority is _BOSS and params.get("plugin") == full_auto.PLUGIN
            and ((params.get("subcommand") == "stop" and len(params) == 2) or
                 (params.get("subcommand") == "start" and "clboss-zeus-exclude" in params
                  and set(params) <= {"plugin", "subcommand", "clboss-zeus-exclude"} |
                  {"clboss-"+k for k in full_auto.DEFAULTS})))
        or (method=="newaddr" and params=={"addresstype":"bech32"}),
        "Unsupported method",
    )
    if method == "wallet_batch":
        params = {"script_or_json": batch_script(**params)}
        method = "dev-splice"
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(
            {"connect": timeout, "waitsendpay": 16, "splicein": 90, "spliceout": 90, "dev-splice": 180}.get(method, 38)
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


def synchronized(path,scope,info):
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

def discover(cfg):
    import integration
    path = Path(cfg["socket"])
    scope = credentials(path)
    need(scope[1]==cfg["uid"], "RPC owner changed.")
    info = bounded_request(path,scope,"getinfo",{})
    check_node(info,cfg["node"])
    configs = bounded_request(path,scope,"listconfigs",{})["configs"]
    try:
        return integration.target(path,scope,info["network"],configs)
    except OSError:
        return None


def enroll(path, pin=None, address=None, *, create=False):
    scope = credentials(path)
    info = bounded_request(path, scope, "getinfo", {})
    check_node(info, info["id"] if pin is None else pin)
    checkpoint(path, scope, path.stat().st_ino)
    rows = bounded_request(path, scope, "listaddresses", {"address": address} if address else {})[
        "addresses"
    ]
    if not address:
        address = next((x.get("bech32") for x in rows if x.get("bech32")), None)
    if not address and create:
        need(synchronized(path,scope,info), "Wait for CLN synchronization.")
        address = bounded_request(path,scope,"newaddr",{"addresstype":"bech32"})["bech32"]
        rows = bounded_request(path,scope,"listaddresses",{"address":address})["addresses"]
    need(
        (not address and not create) or (address
        and re.fullmatch("bc1q[a-z0-9]{38,60}", address)
        and any(x.get("bech32") == address for x in rows)),
        "Provide a CLN-owned bech32 address. Generate one with lightning-cli newaddr if needed.",
    )
    return dict(socket=str(path), uid=scope[1], node=info["id"], address=address,
                defaults={"alias":info["alias"], "rgb":info.get("color",info["id"][:6])})


def site(cfg, home, *, checking=False):
    if cfg.get("backend") == "lnd":
        import lnd
        return lnd.site(cfg, home, checking)
    path = Path(cfg["socket"])
    scope = credentials(path)
    need(scope[1] == cfg["uid"], "RPC owner changed.")

    def identity():
        info = bounded_request(path, scope, "getinfo", {})
        check_node(info, cfg["node"])
        return info

    def sync(info):
        return synchronized(path,scope,info)

    def guard(method, params, *, emergency=False):
        need((home / "enabled").is_file(), "Management disabled.")
        info = identity()
        if method in (
            "clboss_start", "invoice", "offer", "disableoffer",
            "sendpay",
            "fundchannel",
            "multifundchannel",
            "splicein",
            "spliceout",
            "wallet_batch",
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
                and params["unilateraltimeout"] == (1 if emergency else 0),
                "Invalid channel or close authorization.",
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
        emergency = method == "recover_close"
        if emergency:
            method = "close"
        need(method in WRITES - {"waitsendpay"}, "Unsupported write.")
        try:
            guard(method, params, emergency=emergency)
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
        if method == "bkpr-listincome":
            # On this fork a missing SQL plugin can terminate important Bookkeeper
            # and shut down lightningd before the caller can catch an RPC error.
            methods = {item["command"].split()[0] for item in request("help", {})["help"]
                       if item.get("command", "").strip()}
            need({"sql", "bkpr-listincome"} <= methods, "Bookkeeper requires the SQL plugin.")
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
        (checking and not address) or (address and any(x.get("bech32") == address for x in rpc("listaddresses", address=address)["addresses"])),
        "Receiving address no longer verified.",
    )
    from settings import Settings

    manager = Manager(home, rpc, identity, [], address)
    def boss_rpc(params):
        if params["subcommand"] == "start":
            import full_auto
            need(full_auto.installed(), "Check the CLBOSS installation.")
            guard("clboss_start", {})
        else:
            identity()
        return bounded_request(path, scope, "plugin", params, authority=_BOSS)

    def boss_read(method):
        need(method in ("clboss-status", "xrebalance-stats"), "Unknown plugin status.")
        identity()
        return bounded_request(path, scope, method, {}, authority=_BOSS)

    try:
        if scope[1] == os.getuid() and (Path("/proc")/str(scope[0])/"root").samefile("/"):
            manager.boss_rpc = boss_rpc
            manager.boss_read = boss_read
    except OSError:
        # Restricted process namespaces cannot verify the plugin installation.
        pass
    manager.sync = sync
    manager.guarded = guarded
    import recovery
    def idle(ids):
        result = bounded_request(path, scope, "check", dict(command_to_check="stfu_channels", channel_ids=ids))
        return result == {"command_to_check": "stfu_channels"}
    recovery.configure(manager, scope, idle)
    import integration
    options = home/"options.conf" if cfg.get("manage_options") else None
    plugin_site = active = defaults = None
    service, pid = cfg.get("service"), scope[0]
    host = None
    if cfg.get("settings_host"):
        need(not options and not service and not cfg.get("include_config"), "Conflicting settings owners.")
        try:
            host = integration.HostOptions(cfg["settings_host"], cfg["node"])
        except (OSError, ValueError, KeyError, TypeError):
            # Keep unrelated dashboard functions available during host maintenance.
            manager.settings_unavailable = True
        if host:
            plugins = bounded_request(path,scope,"plugin",{"subcommand":"list"})["plugins"]
            active = {Path(p["name"]).name for p in plugins if p["active"]}
            options, plugin_site = host, host.site
            service, pid, defaults = host.service, host.pid, cfg.get("defaults")
    elif cfg.get("include_config") and options:
        dest = Path(cfg["include_config"])
        conf = rpc("listconfigs")["configs"]
        current = identity()
        need(integration.target(path,scope,current["network"],conf)==dest and
             dest.read_text().splitlines().count("include "+str(options))==1,
             "CLN configuration changed. Check the managed include.")
        plugins = bounded_request(path,scope,"plugin",{"subcommand":"list"})["plugins"]
        active,plugin_site = integration.inventory(scope,plugins,conf,options)
        defaults = cfg.get("defaults",{"alias":current["alias"],"rgb":current.get("color",cfg["node"][:6])})
    manager.settings = Settings(
        rpc,
        guard,
        options,
        BASE / "options.json",
        service or ("zeus-cln.service" if not cfg.get("settings_host") and path == Path.home() /
                               ".local/share/zeus-system/node/lightning/bitcoin/lightning-rpc" else None),
        pid,
        host=host, defaults=defaults, plugin_site=plugin_site, active_plugins=(lambda:active) if active is not None else None,
    )
    manager.settings.user_service = not cfg.get("service") and manager.settings.service == "zeus-cln.service"
    return manager
