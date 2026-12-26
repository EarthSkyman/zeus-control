"""Only typed, reviewed CLN options can enter the dedicated include."""

from pathlib import Path
import json
import os
import re
import secrets
import subprocess
import tempfile
import time

from native import need
import bundled

LIVE = {
    "min-capacity-sat": (1, 16777215),
    "askrene-timeout": (1, 600),
    "askrene-max-threads": (1, 32),
    "xpay-handle-pay": None,
    "xpay-slow-mode": None,
    "autoclean-cycle": (1, 31536000),
    "autoclean-networkevents-age": (0, 2147483647),
}
START = {
    "autoconnect-seeker-peers": (0, 1000),
    "fee-base": (0, 4294967295),
    "fee-per-satoshi": (0, 4294967295),
    "cltv-delta": (6, 2016),
    "cltv-final": (9, 2016),
    "funding-confirms": (3, 100),
    "max-concurrent-htlcs": (1, 483),
    "message-padding": None,
    "log-timestamps": None,
    "require-confirmed-inputs": None,
    "disable-mpp": None,
    "experimental-splicing": None,
    "experimental-dual-fund": None,
}
FLAGS = {"experimental-splicing", "experimental-dual-fund", "disable-mpp"}
# The autoclean plugin suppresses zero ages in listconfigs.
AGES = {"autoclean-" + name + "-age" for name in (
    "expiredinvoices", "paidinvoices", "failedpays", "succeededpays",
    "failedforwards", "succeededforwards")}
LIVE.update({k: (0, 2147483647) for k in AGES})
MULTI = {"xpay-user-layer", "accept-htlc-tlv-type", "payment-fronting-node"}
LIVE["bkpr-currency"] = None
FLAGS.add("fetchinvoice-noconnect")
TEXT = {"bkpr-currency", "log-prefix", "force-feerates", "alias", "rgb", "log-level"} | MULTI
RISKY = {"ignore-fee-limits", "experimental-shutdown-wrong-funding"}
ADVANCED = RISKY | {"log-timestamps", "force-feerates", "funder-fund-probability", "funder-fuzz-percent",
                     "experimental-bwatch", "renepay-debug-mcf", "renepay-debug-payflow",
                     "accept-htlc-tlv-type"}
FLAGS.update({"experimental-shutdown-wrong-funding", "invoices-onchain-fallback", "experimental-bwatch",
              "renepay-debug-mcf", "renepay-debug-payflow"})
START.update({
    **dict.fromkeys((TEXT | FLAGS) - LIVE.keys()),
    "funder-fund-probability": (0, 100),
    "funder-fuzz-percent": (0, 100),
    "grpc-msg-buffer-size": (1, 8192),
    "allow-deprecated-apis": None,
    "ignore-fee-limits": None,
    "bitcoin-retry-timeout": (1, 3600),
    "bitcoin-rpcclienttimeout": (1, 3600),
    "bwatch-poll-interval": (1000, 3600000),
    "commit-fee": (1, 1000),
    "commit-feerate-offset": (0, 1000000),
    "commit-time": (1, 60000),
    "watchtime-blocks": (1, 2016),
    "rescan": (1, 100000),
    "htlc-minimum-msat": (0, 2100000000000000000),
    "htlc-maximum-msat": (1, 2**64-1),
    "max-dust-htlc-exposure-msat": (0, 2100000000000000000),
    "min-emergency-msat": (546000, 2100000000000000000),
})
DEFAULTS = {**dict.fromkeys(AGES, 0), "htlc-minimum-msat": 0, "htlc-maximum-msat": 2**64-1,
            "max-dust-htlc-exposure-msat": 50000000, "min-emergency-msat": 25000000,
            "log-level": "info", **dict.fromkeys(MULTI, "")}
DEFAULTS.update({"log-prefix": "", "force-feerates": "", "bkpr-currency": "",
                 "fetchinvoice-noconnect": False, "grpc-msg-buffer-size": 1024,
                 "funder-fund-probability": 100, "funder-fuzz-percent": 0})
WARNINGS = {
    "log-timestamps": "Disabling timestamps prevents Zeus from verifying failed splice attempts. Pending batches may require manual investigation.",
    "log-prefix": "Label for log lines. Use up to 32 letters, digits, spaces, dots, underscores or hyphens.",
    "force-feerates": "Overrides automatic fee estimates, including emergency closes and penalties. Stale fees can cause loss of funds. Enter 1–6 rates of 253–100000 sat/kw separated by /. CLN repeats the last rate. Reset restores automatic fees.",
    "bkpr-currency": "Enter a three-letter ISO currency code. Rate lookups can reveal activity to external services.",
    "fetchinvoice-noconnect": "Prevents direct connections for invoice requests. Some requests may fail.",
    "grpc-msg-buffer-size": "Small buffers can drop notifications. Large buffers use more memory.",
    "funder-fund-probability": "Changes how often the funding policy can commit wallet funds automatically.",
    "funder-fuzz-percent": "Randomly varies automatic wallet contributions by this percentage.",
    "ignore-fee-limits": "Peers opening channels can set extreme commitment fees. Closing a channel may become difficult or impossible.",
    "experimental-shutdown-wrong-funding": "Allows a peer to propose a different funding transaction for closing an unused channel.",
    "alias": "Public name. Use 1–32 UTF-8 bytes with no leading or trailing spaces.",
    "rgb": "Public node color. Enter six hexadecimal digits without #.",
    "log-level": "Debug logging may expose private payment details. Recovery requires info or debug.",
    "payment-fronting-node": "Comma-separated public keys of direct channel peers. Affects invoice routing and privacy.",
    "accept-htlc-tlv-type": "Comma-separated TLV numbers. Only accept types you understand. CLN ignores their contents.",
    "xpay-user-layer": "Comma-separated existing Askrene layer names. Invalid layers can prevent payments.",
    "min-emergency-msat": "Whole sats only. Reducing the reserve can impair emergency closes.",
    "watchtime-blocks": "A shorter delay reduces the time available to respond to a breach.",
    "rescan": "A shorter rescan can miss transactions. A longer one can delay startup.",
    "invoices-onchain-fallback": "Adding a wallet address to invoices can reduce privacy.",
    "experimental-bwatch": "Experimental chain monitoring. Changing it can affect chain tracking.",
    "allow-deprecated-apis": "Disabling legacy APIs can break older clients.",
}


PLUGINS = (
    (("funder-", "lease-", "channel-fee-"), "funder"),
    ("clnrest-", "clnrest"), ("grpc-", "cln-grpc"), ("currencyrate-", "cln-currencyrate"),
    ("experimental-lsps", "LSPS"), ("wss-", "wss-proxy"), ("fetchinvoice-", "offers"),
    ("exposesecret-", "exposesecret"), ("bkpr-", "bookkeeper"),
    ("autoclean-", "autoclean"), ("xpay-", "xpay"), ("askrene-", "askrene"),
)


def readonly_reason(k, present):
    if k.startswith("dev-") or k == "developer":
        return "Developer and fault-injection options are disabled on this funded node."
    if k.startswith(("exposesecret", "recover", "wallet", "tor-service-password", "bitcoin-rpcpassword",
                     "bitcoin-rpcuser", "experimental-lsps2-promise-secret", "hsm-")):
        return "Protected wallet, signing or recovery data. Manage outside the dashboard."
    for prefixes, plugin in PLUGINS:
        if k.startswith(prefixes):
            if not present:
                return f"{plugin} does not register this option on this node."
            return f"{plugin} requires separate service, access or funding policy configuration."
    if k in {"network", "mainnet", "regtest", "signet", "testnet", "testnet4"}:
        return "This installation is pinned to XBT mainnet."
    if k == "force-feerates":
        return "Protected channel and fee safeguards."
    if k in {"help", "version", "list-features-only", "test-daemons-only", "recover", "database-upgrade"}:
        return "One-time command or maintenance operation."
    if k in {"offline", "disable-dns", "autolisten", "always-use-proxy", "proxy"} or "addr" in k:
        return "Managed by the host network configuration."
    if k.startswith(("bitcoin-", "rpc-", "hsm-", "tor-", "exposesecret", "wallet")):
        return "Protected wallet, credentials or service connection."
    if "plugin" in k or k in {"daemon", "conf", "lightning-dir", "subdaemon", "pid-file", "log-file", "log-prefix"}:
        return "Managed by the host service and its plugin configuration."
    if not present:
        return "Unavailable in this node’s active CLN configuration."
    return "Requires separate protocol or service configuration."


def wire(value):
    return str(value) if type(value) is int and value > 2**53-1 else value


RULES = LIVE | START


def validate(key, value):
    need(key in RULES, "Read-only setting.")
    bounds = RULES[key]
    if key in TEXT:
        need(type(value) is str and value.isprintable() and value == value.strip(), "Invalid setting text.")
        if key == "log-prefix":
            need(re.fullmatch(r"[a-zA-Z0-9._ -]{0,32}", value), "Invalid log prefix.")
        elif key == "force-feerates":
            need(not value or (re.fullmatch(r"[1-9][0-9]{2,5}(/[1-9][0-9]{2,5}){0,5}", value)
                              and all(253 <= int(v) <= 100000 for v in value.split("/"))),
                 "Use 1–6 rates of 253–100000 sat/kw separated by /.")
        elif key == "bkpr-currency":
            need(not value or re.fullmatch("[a-zA-Z]{3}", value), "Expected ISO currency code.")
            return value.upper()
        elif key == "alias":
            need(1 <= len(value.encode("utf-8")) <= 32, "Alias must be 1–32 UTF-8 bytes.")
        elif key == "rgb":
            need(re.fullmatch("[0-9A-Fa-f]{6}", value), "Expected six hexadecimal digits.")
            return value.lower()
        elif key == "log-level":
            need(value in ("info", "debug"), "Recovery requires info or debug.")
        elif key == "payment-fronting-node":
            need(not value or re.fullmatch(r"0[23][a-f0-9]{64}(,0[23][a-f0-9]{64}){0,15}", value),
                 "Use compressed public keys of direct channel peers.")
        elif key == "accept-htlc-tlv-type":
            need(not value or (re.fullmatch(r"[1-9][0-9]{0,19}(,[1-9][0-9]{0,19}){0,15}", value)
                               and all(int(v)<2**64 for v in value.split(","))), "Invalid TLV numbers.")
        elif key == "xpay-user-layer":
            need(not value or re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}(,[a-zA-Z0-9_.-]{1,64}){0,15}", value),
                 "Use comma-separated layer names.")
    elif bounds:
        if bounds[1] > 2**53-1 and isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
            value = int(value)
        if key == "min-emergency-msat":
            need(type(value) is int and value % 1000 == 0, "Enter a whole number of sats in msat.")
        need(
            type(value) is int and bounds[0] <= value <= bounds[1], f"Allowed range {bounds[0]}–{bounds[1]}."
        )
    else:
        need(type(value) is bool, "Boolean required.")
    return value


def render(values):
    lines = []
    for k, v in sorted(values.items()):
        v = validate(k, v)
        if k in MULTI:
            if v:
                lines.extend(k + "=" + item for item in v.split(","))
        elif k in TEXT:
            lines.append(k + "=" + v)
        elif k in FLAGS:
            if v:
                lines.append(k)
        else:
            lines.append(k + "=" + str(v).lower())
    need(int(values.get("htlc-minimum-msat", 0)) <= int(values.get("htlc-maximum-msat", 2**64-1)),
         "HTLC minimum exceeds maximum.")
    return "".join(line + "\n" for line in lines)


def persist(path, text, *, gid=None):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        f.write(text)
        f.flush()
        if gid is not None:
            os.fchown(f.fileno(), -1, gid)
        os.fchmod(f.fileno(), 0o600 if gid == -1 else 0o640 if gid is not None else 0o644)
        os.fsync(f.fileno())
    os.replace(f.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def check_restart(snapshot, rpc):
    """Allow retained cooperative closes only when accounting and CLN agree."""
    need(not any(x["reserved"] for x in snapshot.wallet.values()), "Wallet inputs are reserved.")
    need(not any(x["status"] == "pending" for x in rpc("listsendpays")["payments"]),
         "Outgoing payments are pending.")
    rows = rpc("listpeerchannels")["channels"]
    changed = "Channel state changed. Refresh and review again."
    ids = {row.get("channel_id") for row in rows}
    need(len(ids) == len(rows) and ids == set(snapshot.channels), changed)
    for row in rows:
        c = snapshot.channels[row["channel_id"]]
        need(row["state"] == c["state"], changed)
        label = c.get("alias") or row["channel_id"][:12]
        count = max(c["htlcs"], len(row.get("htlcs", [])))
        need(not count, f"{label} has {count} in-flight HTLC(s). Wait for payments to clear.")
        need(not c.get("inflight") and not row.get("inflight"), f"{label} has funding in progress.")
        if c["state"] == "CHANNELD_NORMAL" and not c.get("closure"):
            continue
        need(c["state"] == "ONCHAIN" and c.get("closure") == "settled"
             and any(line.startswith("ONCHAIN:All outputs resolved: waiting ")
                     and line.endswith(" before forgetting channel") for line in row.get("status", [])),
             f"{label} is {c['state']}. Wait for channel operations to finish.")


class Settings:
    def __init__(self, rpc, guard, path, catalog, service=None, pid=None, *, defaults=None, active_plugins=None, plugin_site=None, host=None):
        self.host = host
        self.service, self.pid = service, pid
        self.user_service = False
        self.plugin_site = plugin_site
        self.active_plugins = active_plugins
        self.rpc, self.guard, self.path = rpc, guard, path
        self.catalog = json.loads(catalog.read_text())
        for k, v in (DEFAULTS | (defaults or {})).items():
            self.catalog[k]["default"] = v

    def parts(self):
        text = self.path.read_text() if self.path is not None else ""
        normal, marker, block = text.partition("\n"+bundled.MARK)
        if text.startswith(bundled.MARK):
            return "",text
        return (normal+"\n",bundled.MARK+block) if marker else (text,"")

    def profile_state(self):
        _, block = self.parts()
        if not block:
            return {}, {}, []
        profiles, stamp = bundled.parse(block)
        state = json.loads(stamp)
        need(state["enabled"] == sorted(profiles), "Plugin approval does not match saved settings.")
        pending = state["changed"] if state["instance"] == self.plugin_site["instance"] else []
        return profiles, state, pending

    def plugins(self):
        if not self.plugin_site or not self.parts()[1]:
            return []
        profiles, state, pending = self.profile_state()
        active = self.active_plugins()
        rows = bundled.profiles_view(profiles, active, self.plugin_site["installed"],
                                     self.saved().get("experimental-dual-fund", False), pending)
        if "managed" in state:
            for row in rows:
                if row["name"] not in state["managed"]:
                    row["enabled"] = row["active"]
                row["conflict"] = row["name"] in self.plugin_site["conflicts"]
        return rows

    def plugin_review(self, r, owner):
        name = r["name"]
        need(type(name) is str and name in bundled.PROFILES, "Unknown bundled plugin.")
        need(self.plugin_site and self.parts()[1], "Plugin configuration unavailable.")
        profiles, state, pending = self.profile_state()
        enabled = r["enabled"]
        need(type(enabled) is bool and (not enabled or name in self.plugin_site["installed"]),
             "Plugin binary unavailable.")
        values = self.saved()
        before = self.path.read_text()
        active = sorted(self.active_plugins() & bundled.PROFILES.keys())
        if "managed" in state:
            need(name not in self.plugin_site["conflicts"], "Plugin has settings outside Zeus Control.")
            expected = active
        elif state["instance"] == self.plugin_site["instance"]:
            expected = state["active"]
        else:
            expected = sorted(profiles)
        need(active == expected or (not enabled and set(active)<set(expected)),
             "Running plugins differ from the approved configuration.")
        warning = bundled.PROFILES[name][1]
        if enabled:
            fields = bundled.validate(name, r["fields"], profiles.get(name,{}))
            profiles[name] = fields
            if name == "funder":
                if fields["experimental-dual-fund"]:
                    values["experimental-dual-fund"] = True
                    warning += " CLN negotiates peer contributions per channel."
                else:
                    values.pop("experimental-dual-fund",None)
                    warning += " Incoming matching requires dual funding."
        else:
            profiles.pop(name,None)
            fields = {}
            warning = "Disables the plugin at next start and removes its saved options. Other node settings remain unchanged."
        metadata = dict(instance=self.plugin_site["instance"], active=expected, enabled=sorted(profiles),
                        changed=sorted(set(pending)|{name}))
        if "managed" in state:
            metadata["managed"] = sorted(set(state["managed"]) | {name})
        stamp = json.dumps(metadata,sort_keys=True)
        text = render(values) + bundled.render(profiles, stamp)
        return text, dict(action="plugin",node=owner,key=name,mode="Startup",enabled=enabled,
                          fields=bundled.public(fields),warning=warning,risky=True,
                          before=bundled.fingerprint(before),after=bundled.fingerprint(text))

    def saved(self):
        text, _ = self.parts()
        values = {}
        for line in text.splitlines():
            k, sep, v = line.partition("=")
            if k in MULTI and k in values:
                v = values[k] + "," + v
            values[k] = validate(k, v if k in TEXT else json.loads(v) if sep else True)
        need(text == render(values), "Unexpected startup file. Check the installed configuration.")
        return values

    def view(self, *, safe=True):
        saved = self.saved()
        configs = self.rpc("listconfigs")["configs"]
        active = self.active_plugins() if self.active_plugins else None
        if active is not None:
            currency = {"bookkeeper", "cln-currencyrate"} <= active
        else:
            commands = {item["command"].split()[0] for item in self.rpc("help").get("help", [])}
            currency = {"bkpr-listincome", "currencyrate"} <= commands
        has_profiles = bool(self.plugin_site and self.parts()[1])
        managed_values = self.profile_state()[0] if has_profiles else {}
        result = []
        for k in sorted(self.catalog.keys() | configs.keys()):
            opt = dict(self.catalog.get(k, {}))
            c = configs.get(k, {})
            # The pinned CLN build omits these defaults from listconfigs.
            if not c and k in {"log-prefix", "force-feerates"}:
                c = dict(value_str="")
            if not c and k == "bkpr-currency" and currency:
                c = dict(value_str="", dynamic=True)
            if not c and k in AGES | {"autoclean-networkevents-age"} and configs.get("autoclean-cycle", {}).get("dynamic"):
                c = dict(value_int=0, dynamic=True)
            value = c.get("value_int", c.get("value_bool", c.get("value_msat", c.get("set"))))
            if k in TEXT:
                value = (",".join(map(str, c.get("values_str", c.get("values_int", []))))
                         if k in MULTI else c.get("value_str"))
            mode = "Read only"
            if k.startswith("dev-") or k == "developer":
                mode = "Developer"
            elif k in {"version", "help", "test-daemons-only", "list-features-only", "database-upgrade"}:
                mode = "Maintenance"
            elif not c and any(k.startswith(prefix) for prefix, _ in PLUGINS):
                mode = "Plugin unavailable"
            elif not c:
                mode = "Protected"
            if self.path and k not in (self.plugin_site or {}).get("external", ()) and k in RULES and type(value) is type(opt.get("default")) and value is not None:
                if k in LIVE and c.get("dynamic"):
                    mode = "Live"
                if k in START:
                    mode = "Startup"
            if k == "bkpr-currency" and not currency:
                mode = "Plugin unavailable"
            plugin = os.path.basename(c.get("plugin", ""))
            if plugin and active is not None and plugin not in active:
                mode = "Plugin unavailable"
            managed = k in bundled.OWNERS and has_profiles
            if managed:
                mode = "Bundled plugin"
                if k not in bundled.SECRETS and "value_str" in c:
                    value = c["value_str"]
                stored = managed_values.get(bundled.OWNERS[k],{}).get(k)
                if k in bundled.SECRETS:
                    stored = value = None
                if k in bundled.FLAGS.values():
                    stored = bundled.OWNERS[k] in managed_values
            editable = mode in ("Live", "Startup")
            default = opt["default"] = wire(opt.get("default"))
            bounds = RULES.get(k)
            locked = safe and editable and k in ADVANCED
            reason = None if editable else readonly_reason(k, bool(c))
            if k == "bkpr-currency" and not currency:
                reason = "Requires active bookkeeper and currencyrate RPCs."
            if plugin and active is not None and plugin not in active:
                reason = "The plugin providing this option is stopped."
            if locked:
                reason = "Turn off Safe Mode to edit. Existing values remain in effect."
            result.append(dict(
                key=k, mode=mode, current=wire(value),
                managed=bundled.OWNERS[k] if managed else None,
                saved=wire(saved.get(k, default)) if editable else stored if managed else None,
                bounds=[wire(v) for v in bounds] if bounds else None,
                text=k in TEXT, choices=["info","debug"] if k == "log-level" else None,
                reason="Configure with "+bundled.OWNERS[k]+" in Bundled plugins." if managed else reason,
                locked=locked, advanced=managed or k in ADVANCED,
                warning=WARNINGS.get(k, "Debug logs may reveal payment details." if k.startswith("renepay-debug-") else ""),
                **opt,
            ))
        return result

    def change(self, r, s, db, *, safe=True):
        need(self.path is not None or r["action"] == "restart", "Settings are read-only.")
        restart = r["action"] == "restart"
        self.guard("restart" if restart and safe else "setting", {})
        rows = self.view(safe=safe)
        plugin = r["action"] == "plugin"
        if plugin:
            need(not safe, "Turn off Safe Mode to configure bundled plugins.")
            text,terms = self.plugin_review(r,s.owner)
        elif restart:
            pending = [x["name"] for x in self.plugins() if x["pending"]]
            need(not (safe and pending), "Pending plugin changes require Safe Mode off.")
            need(not any(x["locked"] and x["current"] != x["saved"] for x in rows),
                 "Pending advanced settings require Safe Mode off before restart.")
            need(self.service and self.pid, "Restart not configured.")
            actual = subprocess.check_output(
                systemctl(self.user_service) + ["show", "--property=MainPID", "--value", self.service], timeout=5)
            need(int(actual) == self.pid, "Service does not own this CLN socket.")
            if safe:
                check_restart(s, self.rpc)
            terms = dict(
                action="restart",
                node=s.owner,
                channel_warnings=[] if safe else [
                    dict(id=k, name=c.get("alias") or k[:12], state=c["state"],
                         htlcs=c.get("htlcs", 0), funding=bool(c.get("inflight")))
                    for k,c in sorted(s.channels.items())
                    if c["state"]!="CHANNELD_NORMAL" or c.get("htlcs") or c.get("inflight")
                ],
                options=self.saved(), file=bundled.fingerprint(self.path.read_text() if self.path else ""), service=self.service, pid=self.pid,
                changes=[x["key"] for x in rows if x["mode"] == "Startup" and x["current"] != x["saved"]]+pending,
            )
        else:
            key = r["key"]
            row = next((x for x in rows if x["key"] == key), None)
            need(row and row["mode"] in ("Startup", "Live"), "Read-only setting.")
            need(not row["locked"], "Turn off Safe Mode to edit this setting.")
            value = validate(key, row["default"] if r.get("reset") is True else r["value"])
            values = self.saved()
            if key == "payment-fronting-node" and value:
                need(set(value.split(",")) <= {c["peer"] for c in s.channels.values() if c.get("usable")},
                     "Choose active channel peers only.")
            if r.get("reset") is True or (key in MULTI | {"force-feerates", "log-prefix", "bkpr-currency"} and not value):
                values.pop(key, None)
            else:
                values[key] = value
            text = render(values)+self.parts()[1]
            terms = dict(
                action="setting",
                node=s.owner,
                key=key,
                current=row["current"],
                saved=row["saved"],
                value=wire(value), warning=row["warning"],
                risky=key in ADVANCED and (value != row["default"] or key.startswith("funder-")),
                mode=row["mode"],
                reset=r.get("reset") is True,
            )
        terms["safe"] = safe
        if not authorize(db, r, terms):
            return dict(id=terms["review_id"], terms=terms)
        if restart:
            need(r.get("confirm") == "RESTART", "Type RESTART to confirm.")
            if self.host:
                self.host.apply("restart")
            else:
                subprocess.run(
                    systemctl(self.user_service) + ["--no-ask-password", "restart", self.service], check=True, timeout=100
                )

            message = (
                "Restart command completed. Refresh to verify identity, synchronization and saved settings."
            )
        else:
            if not plugin and row["mode"] == "Live":
                self.rpc("setconfig", config=key, val=value if isinstance(value, str) else str(value).lower(), transient=True)
                need(
                    next(x for x in self.view() if x["key"] == key)["current"] == value,
                    "Live value not verified. Refresh.",
                )
            try:
                if self.host:
                    self.host.apply("save", text=text)
                else:
                    persist(self.path, text, gid=self.plugin_site["gid"] if self.plugin_site else None)
            except (OSError, ValueError):
                raise ValueError(
                    "Persistence failed. Check the live and saved values before restarting."
                ) from None
            need(self.path.read_text()==text, "Saved configuration differs. Refresh.")
            if plugin:
                self.profile_state()
                message = "Plugin configuration saved for next restart."
            else:
                need(wire(self.saved().get(key, row["default"])) == wire(value), "Startup value not verified.")
                message = "Applied and saved." if row["mode"] == "Live" else "Saved for next restart."
        with db:
            db.execute("UPDATE config_reviews SET state='completed' WHERE id=?", (r["id"],))
        return dict(message=message)


def systemctl(user_service):
    return ["/usr/bin/systemctl"] + (["--user"] if user_service else [])


def authorize(db, r, terms):
    body = json.dumps(terms, sort_keys=True)
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS config_reviews(id TEXT PRIMARY KEY, created INTEGER, terms TEXT, state TEXT)"
        )
        if "id" not in r:
            token = secrets.token_hex(16)
            db.execute("DELETE FROM config_reviews WHERE state='review'")
            db.execute(
                "INSERT INTO config_reviews VALUES(?,?,?,'review')", (token, int(time.time()), body)
            )
            terms["review_id"] = token
            return False
        if terms.get("risky"):
            need(r.get("confirm") == "ENABLE", "Type ENABLE to confirm the risk.")
        need(
            db.execute(
                "UPDATE config_reviews SET state='authorized' WHERE id=? AND terms=? AND state='review' AND created>?",
                (r["id"], body, time.time() - 180),
            ).rowcount
            == 1,
            "Review expired or changed. Review again.",
        )
        db.execute("DELETE FROM jobs WHERE json_extract(body,'$.status')='review'")
    return True


def lnd_unit(client):
    """Only the fixed per-user service with the managed default data directory."""
    if getattr(client, "root", None) != Path.home() / ".lnd":
        return None
    unit = "zeus-lnd.service"
    pid = int(subprocess.check_output(systemctl(True) + ["show", "--property=MainPID", "--value", unit],
                                      timeout=4, stderr=subprocess.DEVNULL))
    proc = Path("/proc") / str(pid)
    if pid <= 1 or proc.stat().st_uid != os.getuid():
        return None
    binary = Path("/usr/lib/zeus-control/lnd")
    if (proc / "exe").resolve() != binary or (proc / "cmdline").read_bytes() != os.fsencode(binary) + b"\0":
        return None
    # Match the listener used by the pinned REST client to this process.
    with open("/proc/net/tcp") as table:
        listeners = {f[9] for f in map(str.split, table)
                     if f[1] == "0100007F:1F90" and f[3] == "0A"}
    if len(listeners) == 1 and any(os.readlink(fd) == "socket:[" + next(iter(listeners)) + "]"
                                   for fd in (proc / "fd").iterdir()):
        return pid
    return None


LND_LIMITS = {
    "minchansize": (20000, 16777215, "Minimum incoming channel size in sat. Smaller proposals are rejected."),
    "maxpendingchannels": (1, 100, "Maximum pending incoming channels per peer."),
}


def lnd_config(client):
    path = client.root / "lnd.conf"
    need(path.is_file() and not path.is_symlink() and path.stat().st_uid == os.getuid(),
         "LND configuration is externally managed.")
    text = path.read_text()
    matches = list(re.finditer(r"(?im)^\s*alias[ \t]*=([^\n]*)$", text))
    need(len(matches) == 1 and text.startswith("[Application Options]\n")
         and matches[0].start() < text.find("\n[", 1), "Unsupported LND configuration layout.")
    values = {"alias": matches[0]}
    for key in LND_LIMITS:
        found = list(re.finditer(r"(?im)^[ \t]*" + key + r"[ \t]*=([^\n]*)$", text))
        need(not found or (len(found) == 1 and found[0].start() < text.find("\n[", 1)
                           and found[0][1].strip().isdigit()), "Unsupported LND option layout.")
        if found:
            values[key] = found[0]
    return path, text, values


def lnd_options(client, safe):
    pid = None
    try:
        pid = lnd_unit(client)
        if pid:
            _, _, values = lnd_config(client)
            options = [dict(key="alias", mode="Startup", locked=safe, advanced=True, position=1,
                         section="Node identity", text=True, current=client.identity()["alias"],
                         saved=values["alias"][1].strip(), default="", help="Public node name. Restart LND to apply.")]
            for key, (low, high, help_text) in LND_LIMITS.items():
                options.append(dict(key=key, mode="Startup", locked=safe, advanced=True, position=2,
                                    section="Incoming channels", current="Not reported", bounds=[low, high],
                                    saved=int(values[key][1]) if key in values else low,
                                    default=low, help=help_text))
            return options, pid
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return [], pid


def lnd_change(client, r, s, db):
    need((client.home / "enabled").is_file(), "Management disabled.")
    options, pid = lnd_options(client, False)
    need(pid and client.identity()["id"] == s.owner, "LND service ownership could not be verified.")
    unit = "zeus-lnd.service"
    restart = r["action"] == "restart"
    terms = dict(node=s.owner, action=r["action"], service=unit, pid=pid, safe=False,
                 changes=[o["key"] for o in options if o["key"]=="alias" and o["saved"] != o["current"]])
    if not restart:
        key = r.get("key")
        row = next((o for o in options if o["key"] == key), None)
        need(row and r["action"] == "setting" and not r.get("reset"), "Unsupported LND setting.")
        path, text, values = lnd_config(client)
        value = r["value"]
        if key == "alias":
            need(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 ._-]{0,31}", value)
                 and value == value.strip(), "Enter a valid LND alias of 1–32 characters.")
        else:
            low, high, _ = LND_LIMITS[key]
            need(type(value) is int and low <= value <= high, "Invalid LND limit.")
            if key == "minchansize":
                need(not re.search(r"(?im)^\s*(maxchansize|protocol.wumbo-channels)\s*=", text),
                     "Channel size is managed externally.")
        match = values.get(key)
        new_text = (text[:match.start(1)] + str(value) + text[match.end(1):] if match else
                    text.replace("[Application Options]\n", f"[Application Options]\n{key}={value}\n", 1))
        terms.update(key=key, current=row["current"], saved=row["saved"], value=value,
                     mode="Startup", warning=row["help"], file=bundled.fingerprint(text))
    if not authorize(db, r, terms):
        return dict(id=terms["review_id"], terms=terms)
    need(lnd_unit(client) == pid, "LND process changed. Review again.")
    if restart:
        need(r.get("confirm") == "RESTART", "Type RESTART to confirm.")
        subprocess.run(systemctl(True) + ["--no-ask-password", "restart", unit], check=True, timeout=200)
        return dict(message="Restart requested. Unlock LND if required and verify synchronization.")
    need(lnd_config(client)[1] == text, "Configuration changed. Review again.")
    persist(path, new_text, gid=-1)
    return dict(message="Setting saved for next LND restart.")
