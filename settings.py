"""Only typed, reviewed CLN options can enter the dedicated include."""

import json
import os
import secrets
import subprocess
import tempfile
import time

from native import need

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
RULES = LIVE | START


def validate(key, value):
    need(key in RULES, "Read-only setting.")
    bounds = RULES[key]
    if bounds:
        need(
            type(value) is int and bounds[0] <= value <= bounds[1],
            f"Allowed range {bounds[0]}–{bounds[1]}.",
        )
    else:
        need(type(value) is bool, "Boolean required.")
    return value


def render(values):
    lines = []
    for k, v in sorted(values.items()):
        validate(k, v)
        if k in FLAGS:
            if v:
                lines.append(k)
        else:
            lines.append(k + "=" + str(v).lower())
    return "".join(line + "\n" for line in lines)


def persist(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        f.write(text)
        f.flush()
        os.fchmod(f.fileno(), 0o600)
        os.fsync(f.fileno())
    os.replace(f.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Settings:
    def __init__(self, rpc, guard, path, catalog, service=None, pid=None):
        self.service, self.pid = service, pid
        self.rpc, self.guard, self.path = rpc, guard, path
        self.catalog = json.loads(catalog.read_text())

    def saved(self):
        if self.path is None:
            return {}
        text = self.path.read_text()
        values = {}
        for line in text.splitlines():
            k, sep, v = line.partition("=")
            values[k] = validate(k, json.loads(v) if sep else True)
        need(text == render(values), "Unexpected startup file. Check the installed configuration.")
        return values

    def view(self):
        saved = self.saved()
        configs = self.rpc("listconfigs")["configs"]
        result = []
        for k in sorted(self.catalog.keys() | configs.keys()):
            opt = self.catalog.get(k, {})
            c = configs.get(k, {})
            value = c.get("value_int", c.get("value_bool", c.get("value_msat", c.get("set"))))
            mode = "Read only" if c else "Build only"
            if self.path and k in RULES and type(value) is type(opt.get("default")) and value is not None:
                if k in LIVE and c.get("dynamic"):
                    mode = "Live"
                if k in START:
                    mode = "Startup"
            if type(value) is int and value > 2**53 - 1:
                value = str(value)
            result.append(
                dict(
                    key=k,
                    mode=mode,
                    current=value,
                    saved=saved.get(k, opt.get("default") if self.path and k in RULES else None),
                    bounds=RULES.get(k),
                    **opt,
                )
            )
        return result

    def change(self, r, s, db):
        restart = r["action"] == "restart"
        self.guard("restart" if restart else "setting", {})
        rows = self.view()
        if restart:
            need(self.service and self.pid and self.path, "Restart not configured.")
            actual = subprocess.check_output(
                ["/usr/bin/systemctl", "show", "--property=MainPID", "--value", self.service], timeout=5
            )
            need(int(actual) == self.pid, "Service does not own this CLN socket.")
            need(
                all(c["state"] == "CHANNELD_NORMAL" and not c["htlcs"] for c in s.channels.values())
                and not any(x["reserved"] for x in s.wallet.values())
                and not any(x["status"] == "pending" for x in self.rpc("listsendpays")["payments"])
                and not any(c.get("inflight") for c in self.rpc("listpeerchannels")["channels"]),
                "Wait for all native operations and HTLCs to clear.",
            )
            terms = dict(
                action="restart",
                node=s.owner,
                options=self.saved(),
                changes=[x["key"] for x in rows if x["mode"] == "Startup" and x["current"] != x["saved"]],
            )
        else:
            key = r["key"]
            row = next((x for x in rows if x["key"] == key), None)
            need(row and row["mode"] in ("Startup", "Live"), "Read-only setting.")
            value = validate(key, row["default"] if r.get("reset") is True else r["value"])
            terms = dict(
                action="setting",
                node=s.owner,
                key=key,
                current=row["current"],
                saved=row["saved"],
                value=value,
                mode=row["mode"],
                reset=r.get("reset") is True,
            )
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
                return dict(id=token, terms=terms)
            need(
                db.execute(
                    "UPDATE config_reviews SET state='authorized' WHERE id=? AND terms=? AND state='review' AND created>?",
                    (r["id"], body, time.time() - 180),
                ).rowcount
                == 1,
                "Review expired or changed. Review again.",
            )
            db.execute("DELETE FROM jobs WHERE json_extract(body,'$.status')='review'")
        if restart:
            need(r.get("confirm") == "RESTART", "Type RESTART to confirm.")
            subprocess.run(
                ["/usr/bin/systemctl", "--no-ask-password", "restart", self.service],
                check=True,
                timeout=100,
            )

            message = (
                "Restart command completed. Refresh to verify identity, synchronization and saved settings."
            )
        else:
            values = self.saved()
            if terms["reset"]:
                values.pop(key, None)
            else:
                values[key] = value
            if row["mode"] == "Live":
                self.rpc("setconfig", config=key, val=str(value).lower(), transient=True)
                need(
                    next(x for x in self.view() if x["key"] == key)["current"] == value,
                    "Live value not verified. Refresh.",
                )
            try:
                persist(self.path, render(values))
            except OSError:
                raise ValueError(
                    "Persistence failed. Check the live and saved values before restarting."
                ) from None
            need(self.saved().get(key, row["default"]) == value, "Startup value not verified.")
            message = "Applied and saved." if row["mode"] == "Live" else "Saved for next restart."
        with db:
            db.execute("UPDATE config_reviews SET state='completed' WHERE id=?", (r["id"],))
        return dict(message=message)
