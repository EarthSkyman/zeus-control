"""Read-only update review, except for an explicit pause of active schedules."""
from contextlib import closing, contextmanager
import fcntl
import full_auto
import hashlib
import json
import native
import re
import sqlite3
import subprocess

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


def check_previous_installation(home):
    """Refuse to strand work reserved by a retired private build."""
    path = home / "control.sqlite"
    if not path.exists():
        return
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        need(not legacy_reservation(db), LEGACY_MESSAGE)


LEGACY_MESSAGE = ("Resolve pending work and turn off the Economic Controller in the "
                  "previous dashboard before updating. Pausing keeps the reservation.")


def legacy_reservation(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "automatic_control" not in tables:
        return False
    for (raw,) in db.execute("SELECT body FROM automatic_control"):
        record = json.loads(raw)
        if not isinstance(record, dict) or record.get("owned") != []:
            return True
    if "jobs" not in tables:
        return False
    return bool(db.execute("""SELECT 1 FROM jobs WHERE json_type(body,'$.controller')='object'
        AND (json_extract(body,'$.status') IN ('pending','review')
             OR json_extract(body,'$.queue') IS NOT NULL) LIMIT 1""").fetchone())


def schedules(db, owner, pause=False):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    result = []
    if full_auto.reserved(db):
        need(not pause, "Stop Full Auto on its own page before updating.")
        result.append("Full Auto")
    if "rebalance_once" in tables:
        for node, in db.execute("SELECT node FROM rebalance_once").fetchall():
            need(node==owner,"Another node has a queued rebalance.")
            result.append("One-time Simple rebalance")
            if pause:
                db.execute("DELETE FROM rebalance_once WHERE node=?",(owner,))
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
    if "strategies" in tables:
        for node,kind in db.execute("SELECT node,kind FROM strategies WHERE enabled OR due IS NOT NULL").fetchall():
            need(node==owner,"Another node has an active strategy.")
            result.append("Custom "+kind)
            if pause:
                manager.strategies.stop(db,node,kind)
    if "advanced_fee_batches" in tables:
        import advanced_fees
        for node, in db.execute("SELECT node FROM advanced_fee_batches WHERE active").fetchall():
            need(node==owner,"Another node has an active fee batch.")
            result.append("Advanced Fees batch")
            if pause:
                advanced_fees.save_batch(db,node,advanced_fees.batch_for(db,node),"Cancelled for update.")
    if "fee_batches" in tables:
        for node, in db.execute("SELECT node FROM fee_batches WHERE active").fetchall():
            need(node==owner,"Another node has an active fee batch.")
            result.append("Manual fee batch")
            if pause:
                manager.save_batch(db,node,manager.fee_batch(db,node),"Cancelled for update.")
    for table, label in (("simple_fees", "Simple Fees"), ("advanced_fees", "Advanced Fees")):
        if table not in tables:
            continue
        for node, in db.execute(f"SELECT node FROM {table} WHERE enabled"):
            need(node == owner, "Another node has an active schedule.")
            result.append(label)
            if pause:
                db.execute(f"UPDATE {table} SET enabled=0,revision=revision+1,due=NULL WHERE node=?", (owner,))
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


def closing_payment(m, s, j):
    """Verify a local commitment for update review only."""
    if (j.get("kind") not in ("balance", "shift") or j.get("method") != "sendpay"
            or j.get("node") != s.owner or j.get("phase") != "submitted"
            or j.get("status") != "pending" or j.get("queue") is not None):
        return
    try:
        a = j["attempts"][-1]
        key = a["source"]
        if s.caps.get("lnd"):
            from lnd import cid
            if key in m.client.channels:
                return
            rows = m.client.call("/v1/channels/pending")["waiting_close_channels"]
            row, = [r for r in rows if cid(r["channel"]) == key]
            channel = row["channel"]
            output = channel["channel_point"]
            txid = row["commitments"]["local_txid"]
            if row["closing_txid"] != txid or row["close_height"] != 0 or channel.get("pending_splice"):
                return
            if not lnd_payment(m, s, j, closing=channel):
                return
        else:
            evidence = m.closing_evidence(j, s)
            if not evidence:
                return
            _, txid, height = evidence
            if height:
                return f"Confirmed local force close at block {height} · {txid}"
            return f"Unconfirmed force close in mempool · {txid} · The transaction may be evicted."
        if re.fullmatch("[0-9a-f]{64}", txid) and native.mempool_spender(output) == txid:
            return f"Unconfirmed force close in mempool · {txid} · The transaction may be evicted."
    except (ValueError, KeyError, TypeError, IndexError, OSError, subprocess.TimeoutExpired):
        return


def lnd_payment(m, s, j, closing=None):
    # Once the channel leaves ListChannels, match the sole in-flight attempt
    # to the journal route and the native waiting-close record instead.
    from lnd import dec, scid
    a = j["attempts"][-1]
    h = j["hash"]
    src = closing or m.client.channels[a["source"]]
    invoice, = m.rpc("listinvoices", label=j["label"])["invoices"]
    pay, = [p for p in m.client.pages("payments") if p["payment_hash"] == h]
    attempt, = [x for x in pay["htlcs"] if x["status"] == "IN_FLIGHT"]
    hops = attempt["route"]["hops"]
    if closing is None:
        out, = [x for x in src["pending_htlcs"] if dec(x["hash_lock"]).hex() == h]
        if (out["incoming"] or src.get("pending_splice")
                or int(out["amount"]) != (a["amount"] + a["fee"]) // 1000
                or str(hops[0]["chan_id"]) != str(src["chan_id"])):
            return False
    else:
        first, last = a["route"][0], a["route"][-1]
        if (first["channel"] != scid(hops[0]["chan_id"]) or first["id"] != src["remote_node_pub"]
                or last["channel"] != scid(hops[-1]["chan_id"]) or last["id"] != s.owner
                or int(attempt["route"]["total_amt_msat"]) != a["amount"] + a["fee"]):
            return False
    return (re.fullmatch("[0-9a-f]{64}", h) and j["method"] == "sendpay"
            and a["result"] == "prepared" and a["pair"] == j["current"]
            and a["label"] == j["label"] and a["hash"] == invoice["payment_hash"] == h
            and invoice["status"] == "expired" and pay["status"] == "IN_FLIGHT"
            and int(pay["value_msat"]) == invoice["amount_msat"] == a["amount"] > 0
            and hops[-1]["pub_key"] == s.owner
            and hops[0]["pub_key"] == src["remote_node_pub" if closing else "remote_pubkey"]
            and str(hops[-1]["chan_id"]) == str(m.client.channels[a["dest"]]["chan_id"]))


def compatible(m, s, j):
    if j["node"] != s.owner or j.get("phase") != "submitted" or j.get("queue") is not None:
        return False
    try:
        if j["kind"] in ("balance", "shift"):
            return lnd_payment(m, s, j) if s.caps.get("lnd") else bool(m.pending_evidence(j, s))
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
            if legacy_reservation(db):
                blocks.append(LEGACY_MESSAGE)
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
                    # Warning text is part of the approval digest. A Beta 6.2
                    # updater and its incoming installer must compute the same value.
                    title = f"{kind} · {peers or j.get('id', 'unknown')} · {j.get('phase', 'unknown')}"
                    if j.get("attempts"):
                        amount = j["attempts"][-1].get("amount")
                        if type(amount) is int:
                            title += f" · {amount / 1000:,.3f} sat"
                    blocked_title = title + (" · " + str(j.get("id", "unknown")) if peers else "")
                    if queued:
                        blocks.append(blocked_title + " · " + manager.operation_guidance(j))
                    elif close_notice := closing_payment(m, s, j):
                        warnings.append(title + " · " + close_notice
                                        + " · Payment remains pending."
                                        " Keep the node and chain backend online. Do not retry.")
                    elif compatible(m, s, j):
                        warnings.append(title + " · Awaiting native confirmation. Do not retry.")
                    else:
                        if kind == "Rebalance" and keys and (
                            s.channels.get(keys[0], {}).get("state") == "AWAITING_UNILATERAL"
                            or (s.caps.get("lnd") and keys[0] not in s.channels)
                        ):
                            blocks.append(blocked_title + " · Cannot verify the pending payment and force close."
                                          " Check local bitcoin-cli access to gettxspendingprevout or wait for resolution.")
                        else:
                            blocks.append(blocked_title + " · " + manager.operation_guidance(j))
    binding = [s.owner, cfg.get("backend"), current, target, evidence, warnings]
    digest = hashlib.sha256(json.dumps(binding).encode()).hexdigest()
    return dict(warnings=warnings, blocks=blocks, offline=offline, schedules=active,
                digest=digest, node=s.owner, target=target)


def require(report, accepted=None):
    need(not report["blocks"], "Unresolved work cannot be migrated. Review Problems.")
    need(not report["schedules"], "Pause active schedules before updating.")
    need(not report["warnings"] or accepted == report["digest"],
         "Review pending operations and acknowledge the risks before updating.")
    need(accepted is None or accepted == report["digest"], "Operations changed. Review again.")
