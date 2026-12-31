"""Full Auto controls a single, operator-installed native CLN plugin."""

import json
import math
import os
from pathlib import Path
import re
import secrets
import time
from urllib.parse import urlsplit

from native import need

PLUGIN = "/usr/local/libexec/zeus-clboss-v0.17.4-xbt2"
TAGS = {"lnfee", "balance", "open", "close"}
KEY = re.compile(r"0[23][a-f0-9]{64}")


def field(group, name, label, default, minimum=None, maximum=None, choices=None):
    return dict(
        group=group, key=name, label=label, default=default, min=minimum, max=maximum, choices=choices
    )


# v0.17.4 getmanifest. Numeric strings in XRebalancer are continuous except maxparts.
W, C, R, S = "Channels and fees", "Channel candidates", "Rebalancing", "Swaps"
FIELDS = [
    field(W, "min-onchain", "On-chain reserve · sat", 30000, 30000),
    field(W, "min-channel", "Minimum channel · sat", 500000, 500000),
    field(W, "max-channel", "Maximum channel · sat", 16777215, 1520000),
    field(W, "zerobasefee", "Zero base fee", "allow", choices=["allow", "require", "disallow"]),
    field(W, "auto-open", "Automatically open channels", False),
    field(W, "auto-close", "Automatically close channels", False),
    field(C, "min-nodes-to-process", "Minimum nodes · −1 uses network default", -1, -1),
    field(C, "candidate-record-window-days", "Record window · days", 180, 1),
    field(C, "candidate-keeper-tral-bps", "Keeper TRAL · basis points", 50),
    field(C, "candidate-min-record-days", "Minimum record · days", 7, 0),
    field(C, "candidate-prefer-spliceable", "Prefer spliceable channels", True),
    field(R, "rebalance-mode", "Rebalance mode", "xrebalance", choices=["xrebalance", "off"]),
    field(R, "xrebalance-per-hour", "Average cycles per hour", 24.0, 0),
    field(R, "xrebalance-earnings-window-days", "Earnings window · days", 90.0, 0),
    field(R, "xrebalance-route-cost-floor", "Route cost floor · auto or ppm", "auto"),
    field(R, "xrebalance-fill-loc", "Fill below · local %", 25.0, 0, 100),
    field(R, "xrebalance-drain-loc", "Drain above · local %", 75.0, 0, 100),
    field(R, "xrebalance-maxparts", "Maximum parts", 80, 1, 1000000),
    field(R, "xrebalance-grant", "Prior earnings · ppm", 0.0, 0),
    field(R, "xrebalance-grant-weight", "Prior weight · %", 25.0, 0, 100),
    field(R, "xrebalance-gain", "Earnings multiplier", 1.0, 0),
    field(S, "swap-providers", "XBT provider URLs · comma separated", ""),
    field(
        S, "swap-selection", "Provider selection", "weighted", choices=["weighted", "random", "best-rate"]
    ),
    field(S, "swap-max-provider-fee-ppm", "Maximum provider fee · ppm (−1 unlimited)", 20000, -1),
    field("Compatibility", "skip-cln-version-check", "Skip CLBOSS version check", False),
]
DEFAULTS = {f["key"]: f["default"] for f in FIELDS}


def validate(values):
    need(type(values) is dict and values.keys() == DEFAULTS.keys(), "Reload the CLBOSS settings.")
    for f in FIELDS:
        k = f["key"]
        v = values[k]
        error = "Invalid CLBOSS option · " + f["label"]
        t = type(f["default"])
        if t is bool:
            need(type(v) is bool, error)
        elif t in (int, float):
            need(
                (type(v) is int or (t is float and type(v) is float))
                and abs(v) <= 2**53 - 1
                and math.isfinite(v)
                and (f["min"] is None or v >= f["min"])
                and (f["max"] is None or v <= f["max"]),
                error,
            )
        elif f["choices"]:
            need(v in f["choices"], error)
        elif k == "swap-providers":
            need(isinstance(v, str) and len(v) <= 2048, error)
            for url in v.split(",") if v else []:
                need(re.fullmatch(r"https?://[a-zA-Z0-9.:-]+(?:/[a-zA-Z0-9._/-]*)?", url), error)
                u = urlsplit(url)
                need(
                    u.hostname and (u.scheme == "https" or u.hostname.endswith(".onion")) and u.port != 0,
                    error,
                )
        else:
            need(
                isinstance(v, str) and (v == "auto" or re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,12})?", v)),
                error,
            )
    need(
        values["xrebalance-gain"] > 0 and values["xrebalance-grant-weight"] > 0,
        "Earnings multiplier and prior weight must be positive.",
    )
    need(
        values["min-channel"] * 3 + 20000 <= values["max-channel"],
        "Maximum channel must cover three times the minimum plus 20,000 sat.",
    )
    need(values["xrebalance-fill-loc"] < values["xrebalance-drain-loc"], "Fill must be below drain.")


def start_args(values, peers):
    validate(values)
    need(isinstance(peers, dict) and len(peers) <= 2000, "Invalid excluded peers.")
    entries = []
    for peer, tags in sorted(peers.items()):
        need(
            isinstance(peer, str)
            and KEY.fullmatch(peer)
            and type(tags) is list
            and 0 < len(tags) <= 4
            and all(type(t) is str and t in TAGS for t in tags)
            and len(tags) == len(set(tags)),
            "Invalid CLBOSS peer or exclusion.",
        )
        entries.extend(peer + ":" + t for t in sorted(tags))
    args = {"subcommand": "start", "plugin": PLUGIN, "clboss-zeus-exclude": ",".join(entries)}
    for k, v in values.items():
        # A CLN flag is true by presence, even when passed the string "false".
        if k == "skip-cln-version-check" and not v:
            continue
        args["clboss-" + k] = str(v).lower() if type(v) is bool else str(v)
    return args


def installed():
    path = Path(PLUGIN)
    try:
        for p in (path, *path.parents):
            st = p.lstat()
            if p.is_symlink() or st.st_uid or st.st_mode & 0o022:
                return False
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def inventory(m):
    if not getattr(m, "boss_rpc", None):
        return False, False, False
    rows = m.boss_rpc({"subcommand": "list"})["plugins"]
    ours = any(p["name"] == PLUGIN and p["active"] for p in rows)
    other = any(
        "clboss" in Path(p["name"]).name.lower() and (p["name"] != PLUGIN or not p["active"]) for p in rows
    )
    route = any(Path(p["name"]).name.startswith("xrebalance") and p["active"] for p in rows)
    return ours, other, route


def reserved(db):
    return bool(
        db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='full_auto'").fetchone()
        and db.execute("SELECT 1 FROM full_auto WHERE phase!='off'").fetchone()
    )


def guard(m, action, r):
    import manager

    timed = action in (
        manager.SCHEDULED,
        manager.ADVANCED,
        manager.FEE_TICK,
        manager.BATCH_TICK,
        manager.advanced_fees.TICK,
        manager.advanced_fees.BATCH_TICK,
        manager.strategies.TICK,
    )
    activation = (
        action
        in (
            "force_rebalance",
            "fee_force",
            "fee_batch",
            "fee_enable",
            "advanced_fee_enable",
            "advanced_fee_batch",
        )
        or (action == "strategy" and r.get("operation") in ("enable", "run"))
        or (action == "economic_save" and r.get("mode") == "automatic")
        or (action == "save_rebalance_profile" and (r.get("profile") or {}).get("enabled"))
    )
    if timed or activation:
        need(not reserved(m.db), "Turn off Full Auto before starting another automation.")
        if activation and getattr(m, "boss_rpc", None):
            need(not any(inventory(m)[:2]), "Stop CLBOSS before starting another automation.")


def handle(m, r, s, busy):
    import readiness

    node, db, op = s.owner, m.db, r.get("operation", "status")
    need(node == r.get("node"), "Node changed.")
    db.execute("""CREATE TABLE IF NOT EXISTS full_auto(
        node TEXT PRIMARY KEY, rev INTEGER, phase TEXT, settings TEXT, peers TEXT,
        ticket TEXT, expires INTEGER, paused TEXT)""")
    row = db.execute(
        "SELECT rev,phase,settings,peers,ticket,expires,paused FROM full_auto WHERE node=?", (node,)
    ).fetchone()
    rev, phase, raw, saved, ticket, expires, paused = row or (0, "off", "{}", "{}", None, 0, "[]")
    values, peers = dict(DEFAULTS, **json.loads(raw)), json.loads(saved)
    running, other, route = inventory(m)
    supported = bool(getattr(m, "boss_rpc", None))
    channels = {c["peer"] for c in s.channels.values() if KEY.fullmatch(c.get("peer") or "")}
    schedules = readiness.schedules(db, node)
    active = running or phase != "off"
    reason = ""
    needs_install = False
    if not supported:
        reason = "Requires a local XBT Core Lightning node."
    elif other:
        reason = "Another CLBOSS instance is present. Resolve it in Core Lightning."
    elif not (m.home / "enabled").is_file():
        reason = "This installation is read-only."
    elif not installed():
        needs_install = not active
        reason = "Install the Zeus XBT2 build of CLBOSS v0.17.4 on the node."
    elif op != "stop" and (
        busy or not m.sync or not m.sync(s.info) or any(k.startswith("warning") for k in s.info)
    ):
        reason = "Wait for synchronization and pending operations."
    if op == "status":
        return dict(
            supported=supported,
            needsInstall=needs_install,
            fields=FIELDS,
            settings=values,
            peers=peers,
            revision=rev,
            running=running,
            reserved=active,
            phase=phase,
            reason=reason,
            xrebalance=route,
            schedules=schedules,
            paused=json.loads(paused),
        )
    need(type(r.get("revision")) is int and r["revision"] == rev, "Reload Full Auto first.")

    def store(state, token=None):
        db.execute(
            "INSERT OR REPLACE INTO full_auto VALUES (?,?,?,?,?,?,?,?)",
            (
                node,
                rev + 1,
                state,
                json.dumps(values),
                json.dumps(peers),
                token,
                int(time.time()) + 180,
                paused,
            ),
        )

    if op == "stop":
        need(supported and active and r.get("confirm") is True, "Confirm stop.")
        if running:
            m.boss_rpc(dict(subcommand="stop", plugin=PLUGIN))
        need(not any(inventory(m)[:2]), "CLBOSS stop unconfirmed. Refresh and check the node.")
        with db:
            store("off")
        return {}
    need(not active, "Stop Full Auto before editing settings.")
    if op == "save":
        need(supported, "CLBOSS requires local Core Lightning.")
        values, peers = r.get("settings"), r.get("peers")
        start_args(values, peers)
        need(set(peers) <= channels | set(json.loads(saved)), "Channel list changed. Refresh first.")
        with db:
            store("off")
        return {}
    need(not readiness.legacy_reservation(db), readiness.LEGACY_MESSAGE)
    need(op in ("review", "start") and not reason, reason or "Unknown Full Auto operation.")
    need(
        route or values["rebalance-mode"] == "off", "Load xrebalance v0.4.11+ or set Rebalance mode to off."
    )
    if values["rebalance-mode"] == "xrebalance":
        version = m.boss_read("xrebalance-stats").get("version", "")
        need(
            re.fullmatch(r"v?[0-9]+[.][0-9]+[.][0-9]+", version)
            and tuple(map(int, version.lstrip("v").split("."))) >= (0, 4, 11),
            "CLBOSS requires xrebalance v0.4.11 or later.",
        )
    # Preserve peer protection even when the operator opts into automatic funding.
    effective_peers = dict(peers)
    protected = {ch["peer"] for ch in s.channels.values() if ch.get("quarantined")}
    protected.update(h["peer"] for h in (getattr(m, "quarantine", None) or {}).values())
    for peer in protected:
        effective_peers[peer] = sorted(set(peers.get(peer, [])) | {"open"})
    args = start_args(values, effective_peers)
    if values["swap-providers"]:
        approved = Path(PLUGIN + ".providers")
        need(
            approved.is_file()
            and not approved.is_symlink()
            and approved.stat().st_uid == 0
            and not approved.stat().st_mode & 0o022
            and set(values["swap-providers"].split(",")) <= set(approved.read_text().splitlines()),
            "Use only XBT swap providers approved by the node administrator.",
        )
    if op == "review":
        token = secrets.token_hex(16)
        paused = json.dumps(schedules)
        with db:
            store("off", token)
        return dict(ticket=token, revision=rev + 1, schedules=schedules, peers=effective_peers, settings=values)
    need(
        ticket
        and r.get("ticket") == ticket
        and r.get("confirm") is True
        and time.time() <= expires
        and json.loads(paused) == schedules,
        "Review Full Auto again.",
    )
    need(
        not values["auto-open"] or r.get("confirm_open") is True,
        "Confirm automatic channel opening before starting CLBOSS.",
    )
    # Reserve the writer before any RPC. Never retry a start after an ambiguous reply.
    with db:
        db.execute("BEGIN IMMEDIATE")
        need(
            readiness.schedules(db, node, True) == schedules and not readiness.schedules(db, node),
            "Schedules changed. Review again.",
        )
        store("starting")
    m.boss_rpc(args)
    need(inventory(m)[0], "Start unconfirmed. Check Full Auto before retrying.")
    try:
        status = m.boss_read("clboss-status")
        need(
            status["info"]["version"] == "v0.17.4"
            and status.get("zeus_auto_open") is values["auto-open"]
            and all(
                set(tags) <= {v.strip() for v in status["unmanaged"].get(key, "").split(",")}
                for key, tags in effective_peers.items()
            ),
            "Check CLBOSS version, channel opening permission and peer exclusions.",
        )
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        # A failed startup check never transfers control back to Zeus automatically.
        m.boss_rpc(dict(subcommand="stop", plugin=PLUGIN))
        raise ValueError("CLBOSS verification failed. Stop requested. Check Full Auto.") from None
    with db:
        db.execute("UPDATE full_auto SET phase='on' WHERE node=?", (node,))
    return {}
