"""Read-only update review, except for an explicit pause of the two schedules."""
from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import re
import sqlite3

import manager
from native import need


@contextmanager
def exclusive(home, name="writer.lock"):
    with (home / name).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Dashboard busy. Wait for the current operation to finish and review again.")
        yield


def schedules(db, owner, pause=False):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    result = []
    if "rebalance_profiles" in tables:
        for node, profile in db.execute("SELECT node,profile FROM rebalance_profiles"):
            values = json.loads(profile)
            if values.get("enabled"):
                need(node == owner, "Another node has an active schedule.")
                result.append("Simple")
                if pause:
                    values["enabled"] = False
                    db.execute("UPDATE rebalance_profiles SET revision=revision+1,profile=? WHERE node=?",
                               (json.dumps(values), owner))
    if "economic_settings" in tables:
        for node, in db.execute("SELECT node FROM economic_settings WHERE enabled"):
            need(node == owner, "Another node has an active schedule.")
            result.append("Advanced")
            if pause:
                db.execute("UPDATE economic_settings SET enabled=0,rev=rev+1,due=NULL WHERE node=?", (owner,))
    return result


def pause(home, owner):
    uri = (home / "control.sqlite").as_uri() + "?mode=rw"
    with exclusive(home), closing(sqlite3.connect(uri, uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        schedules(db, owner, True)


def lnd_payment(m, s, j):
    # LND does not expose CLN's commitment state. Require a single exact native
    # outgoing HTLC and matching in-flight self-payment. Keep its global guard.
    from lnd import dec
    a = j["attempts"][-1]
    h = j["hash"]
    src = m.client.channels[a["source"]]
    invoice, = m.rpc("listinvoices", label=j["label"])["invoices"]
    pay, = [p for p in m.client.pages("payments") if p["payment_hash"] == h]
    attempt, = [x for x in pay["htlcs"] if x["status"] == "IN_FLIGHT"]
    hops = attempt["route"]["hops"]
    out, = [x for x in src["pending_htlcs"] if dec(x["hash_lock"]).hex() == h]
    return (re.fullmatch("[0-9a-f]{64}", h) and j["method"] == "sendpay"
            and a["result"] == "prepared" and a["pair"] == j["current"]
            and a["label"] == j["label"] and a["hash"] == invoice["payment_hash"] == h
            and invoice["status"] == "expired" and pay["status"] == "IN_FLIGHT"
            and int(pay["value_msat"]) == invoice["amount_msat"] == a["amount"] > 0
            and hops[-1]["pub_key"] == s.owner and hops[0]["pub_key"] == src["remote_pubkey"]
            and str(hops[0]["chan_id"]) == str(src["chan_id"])
            and str(hops[-1]["chan_id"]) == str(m.client.channels[a["dest"]]["chan_id"])
            and not out["incoming"] and not src.get("pending_splice")
            and int(out["amount"]) == (a["amount"] + a["fee"]) // 1000)


def compatible(m, s, j):
    if j["node"] != s.owner or j.get("phase") != "submitted" or j.get("queue") is not None:
        return False
    try:
        if j["kind"] in ("balance", "shift"):
            return lnd_payment(m, s, j) if s.caps.get("lnd") else m.isolated(j, s)
        if j["kind"] == "splice" and s.caps.get("lnd"):
            p = j["plan"]
            key, = p["ids"]
            raw = m.client.channels[key]
            pending = raw["pending_splice"]
            return (re.fullmatch("[0-9a-f]{64}", j["txid"])
                    and raw["remote_pubkey"] == p["peer"] and raw["channel_point"] == p["output"]
                    and pending["initiator"] == "INITIATOR_LOCAL" and pending["state"] == "confirmed"
                    and pending["txid"] == j["txid"] and int(pending["confirmations"]) > 0
                    and int(pending["local_delta_sat"]) == p["sat"] * (1 if p["direction"] == "in" else -1))
        if j["kind"] == "splice":
            # Only confirmed replacements still awaiting mutual lock-in.
            return (re.fullmatch("[0-9a-f]{64}", j.get("txid", ""))
                    and any(s.channels[k]["state"] == "CHANNELD_AWAITING_SPLICE" for k in j["plan"]["ids"])
                    and manager.batch_evidence(j, s, locking=True) is not None)
    except (ValueError, KeyError, TypeError, IndexError, OSError):
        return False
    return False


def review(home, cfg, m, target, current):
    s = m.snapshot()
    need(s.owner == cfg["node"] and m.sync(s.info), "Check the pinned node and chain synchronization.")
    warnings, blocks, offline, active, evidence = [], [], [], [], []
    def label(key):
        c = s.channels.get(key, {})
        return str(c.get("alias") or key) + " · " + str(c.get("scid") or key)
    for key, c in s.channels.items():
        if c.get("online") is False:
            offline.append(label(key))
    path = home / "control.sqlite"
    if path.exists():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            need(db.execute("PRAGMA user_version").fetchone()[0] == 0,
                 "Unknown journal version. A compatible migration is required.")
            active = schedules(db, s.owner)
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
                for body, in db.execute("SELECT body FROM jobs ORDER BY id"):
                    j = json.loads(body)
                    queued = j.get("queue") is not None
                    need(j["status"] in ("review", "pending", "settled", "failed", "partial", "blocked"),
                         "Unknown operation state. Review the journal before updating.")
                    if not queued and j["status"] != "pending":
                        continue
                    evidence.append(body)
                    keys = (j.get("plan") or {}).get("ids", [])
                    if j.get("attempts"):
                        keys = [j["attempts"][-1].get("source")]
                    peers = ", ".join(label(k) for k in keys if k)
                    kind = j.get("kind", "Unknown operation")
                    if kind in ("balance", "shift"):
                        kind = "Rebalance"
                    title = f"{kind} · {peers or j.get('id', 'unknown')} · {j.get('phase', 'unknown')}"
                    if j.get("attempts"):
                        amount = j["attempts"][-1].get("amount")
                        if type(amount) is int:
                            title += f" · {amount / 1000:,.3f} sat"
                    if queued:
                        blocks.append(title + " · Cancel unsent groups first.")
                    elif compatible(m, s, j):
                        warnings.append(title + " · Awaiting native confirmation. Do not retry.")
                    else:
                        blocks.append(title + " · Wait for resolution in Problems.")
    binding = [s.owner, cfg.get("backend"), current, target, evidence, warnings]
    digest = hashlib.sha256(json.dumps(binding).encode()).hexdigest()
    return dict(warnings=warnings, blocks=blocks, offline=offline, schedules=active,
                digest=digest, node=s.owner, target=target)


def require(report, accepted=None):
    need(not report["blocks"], "Unresolved work cannot be migrated. Review Problems.")
    need(not report["schedules"], "Pause rebalance schedules before updating.")
    need(not report["warnings"] or accepted == report["digest"],
         "Review pending operations and acknowledge the risks before updating.")
    need(accepted is None or accepted == report["digest"], "Operations changed. Review again.")
