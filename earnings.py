"""Lifetime Lightning cash flows from retained CLN records. Integer msat."""

import time
from collections import defaultdict


def exposure(snapshot, moves, splices, exact, timestamps, now, since=0):
    """Integrate local principal in msat-seconds. Never treat routing as investment."""
    active = {}
    deltas = defaultdict(int)
    replaced = {}
    originals = defaultdict(int)
    for x in sorted(moves, key=lambda x: (x.get("timestamp", 0), x["primary_tag"] != "channel_close")):
        tag = x["primary_tag"]
        if tag not in ("channel_open", "channel_close"):
            continue
        key, t = x.get("account_id"), x.get("timestamp")
        if not key or not t or t > now:
            return None, None
        if tag == "channel_close":
            if key not in active:
                return None, None
            previous = active.pop(key)
            tx = x.get("spending_txid")
            if tx in splices:
                replaced[key, tx] = previous, x["debit_msat"], t
            else:
                deltas[t] -= previous
        else:
            tx = x["utxo"].split(":")[0]
            if key in active:
                return None, None
            credit = x["credit_msat"]
            if tx in splices:
                previous, debit, when = replaced.pop((key, tx))
                if when != t:
                    return None, None
                change = credit - debit
                active[key] = previous + change
            else:
                active[key] = change = credit
                originals[tx] += credit
            if active[key] < 0:
                return None, None
            deltas[t] += change
    if replaced:
        return None, None
    if snapshot is not None:
        channels = snapshot.channels
        if active.keys() - channels.keys():
            return None, None
        # A confirmed batch can still lack individual lock-in rows.
        for key in channels.keys() - active.keys():
            c = channels[key]
            tx = c["output"].split(":")[0]
            if not c["confirmed"] or tx not in exact or tx not in timestamps or c["origin"] != "local":
                return None, None
            originals[tx] += c["capacity"]
            deltas[timestamps[tx]] += c["capacity"]
        if any(originals[tx] != principal for tx, (_, principal) in exact.items()):
            return None, None
    start = next((t for t in sorted(deltas) if deltas[t] > 0), None)
    average = None
    if start:
        start = max(start, since)
    if start and now > start:
        average = sum((now - max(t, start)) * delta for t, delta in deltas.items()) // (now - start)
    return sum(deltas.values()), average


def earnings(rpc, jobs, owner, snapshot=None, invoices=None, since=0):
    events = defaultdict(lambda: [0, 0])
    totals = dict(revenue=0, opening=0, splice=0, closing=0, rebalance=0, capital=0)
    unknown = False

    def add(key, amount, t):
        if t < since:
            return
        totals[key] += amount
        events[int(t)][int(key != "revenue")] += amount

    kinds = {}
    partial = set()
    unavailable = set()

    def read(method, field, affected, **params):
        try:
            rows = rpc(method, **params)[field]
            if isinstance(rows, list):
                return rows
        except (ValueError, KeyError, TypeError, OSError):
            pass
        unavailable.add(method)
        partial.update(affected)
        return []

    moves = snapshot.moves if snapshot else read("listchainmoves", "chainmoves", ["capital"])
    exact = snapshot.opening_costs if snapshot else {}
    if moves is None:
        moves = []
        partial.add("capital")
    if "capital" in partial:
        partial.update(["opening", "closing", "splice"])
    if any(
        j.get("status") == "pending" and j.get("kind") == "open" and j.get("txid") not in exact for j in jobs
    ):
        partial.add("opening")
    if any(j.get("kind") == "splice" and j.get("status") == "pending" for j in jobs):
        partial.add("splice")
    verified_splices = {
        j["txid"]: j
        for j in jobs
        if j.get("kind") == "splice" and j.get("status") == "settled" and j.get("node", owner) == owner
    }
    splices = set(verified_splices) | {
        x.get("spending_txid") or x["utxo"].split(":")[0]
        for x in moves
        if {x["primary_tag"], *x.get("extra_tags", [])} & {"splice", "splice_in", "splice_out", "spliced"}
    }
    exact = {tx: pair for tx, pair in exact.items() if tx not in splices}
    timestamps = {}
    for x in moves:
        tags = {x["primary_tag"], *x.get("extra_tags", [])}
        tx = x.get("spending_txid") or x["utxo"].split(":")[0]
        if tx in splices:
            kinds[tx] = "splice"
        elif "channel_open" in tags:
            kinds.setdefault(tx, "opening")
            if tx in exact:
                timestamps.setdefault(tx, x["timestamp"])
            else:
                totals["capital"] += x["credit_msat"]
        elif "channel_close" in tags:
            kinds.setdefault(tx, "closing")
    try:
        deployed, average = exposure(snapshot, moves, splices, exact, timestamps, int(time.time()), since)
    except (KeyError, TypeError, AttributeError, ValueError):
        deployed = average = None
    if "capital" in partial:
        deployed = average = None
    if snapshot is not None and deployed is None:
        partial.add("capital")
    for tx, (cost, principal) in exact.items():
        job = next((j for j in jobs if j.get("txid") == tx), {})
        t = timestamps.get(tx) or job.get("created") or snapshot.txs.get(tx, {}).get("timestamp")
        if not t:
            unknown = True
            if not since:
                totals["opening"] += cost
        else:
            add("opening", cost, t)
        totals["capital"] += principal
    for tx, j in verified_splices.items():
        add("splice", j["fee"], j["created"])
    income = read("bkpr-listincome", "income_events", ["opening", "closing", "splice"], consolidate_fees=True)
    for x in income:
        if x["tag"] != "onchain_fee" or x.get("txid") in exact or x.get("txid") in verified_splices:
            continue
        if x["timestamp"] < since:
            continue
        key = kinds.get(x.get("txid"))
        if key:
            add(key, x["debit_msat"] - x["credit_msat"], x["timestamp"])
        else:
            unknown = True
    forwards = getattr(snapshot, "forward_history", None)
    if forwards is None:
        forwards = read("listforwards", "forwards", ["revenue"])
    for x in forwards:
        if x["status"] == "settled":
            add("revenue", x["fee_msat"], x.get("resolved_time") or x["received_time"])
    if invoices is None:
        invoices = read("listinvoices", "invoices", ["rebalance"])
    paid = {i["payment_hash"] for i in invoices if i["status"] == "paid"}
    # Match the entire settled payment, never individual MPP parts against
    # a whole-payment fee. Bookkeeper can outlive deleted self-invoices.
    ledger = defaultdict(lambda: defaultdict(int))
    for row in income:
        tag = row["tag"]
        if tag in ("invoice", "invoice_fee", "rebalance_fee") and row.get("payment_id"):
            entry = ledger[row["payment_id"]]
            entry[tag] += row["debit_msat"] - row["credit_msat"]
            if tag == "invoice":
                entry["sent"] += row["debit_msat"]
                entry["received"] += row["credit_msat"]
    groups = defaultdict(list)
    for x in read("listsendpays", "payments", ["rebalance"]):
        if x["status"] == "complete" and x.get("destination") == owner:
            groups[x["payment_hash"]].append(x)
    unmatched = recovered = 0
    for payment_hash, parts in groups.items():
        when = max(x.get("completed_at") or x.get("created_at", since) for x in parts)
        if when < since:
            continue
        if any(x.get("amount_msat") is None or x.get("amount_sent_msat") is None for x in parts):
            partial.add("rebalance")
            unmatched += 1
            continue
        amount = sum(x["amount_msat"] for x in parts)
        fee = sum(x["amount_sent_msat"] for x in parts) - amount
        entry = ledger.get(payment_hash, {})
        direct = entry.get("rebalance_fee") == fee and "invoice_fee" not in entry
        paired = (entry.get("sent") == amount == entry.get("received")
                  and entry.get("invoice_fee") == fee and "rebalance_fee" not in entry)
        verified = direct or paired
        conflict = ("rebalance_fee" in entry or "invoice_fee" in entry) and not verified
        if fee < 0 or conflict or (payment_hash not in paid and not verified):
            partial.add("rebalance")
            unmatched += 1
            continue
        if payment_hash not in paid:
            recovered += 1
        add("rebalance", fee, when)
    for row in income:
        if (row["tag"] == "rebalance_fee" and row.get("payment_id") not in groups
                and row["timestamp"] >= since):
            partial.add("rebalance")
    if totals["rebalance"] < sum(j.get("fee", 0) for j in jobs if j["kind"] in ("balance", "shift") and j.get("created", 0) >= since):
        partial.add("rebalance")
    unknown |= bool(partial - {"capital"})
    totals["cost"] = sum(totals[k] for k in ("opening", "closing", "splice", "rebalance"))
    totals["net"] = totals["revenue"] - totals["cost"]
    timeline = []
    a = b = 0
    for t, (r, c) in sorted(events.items()):
        a += r
        b += c
        timeline.append([t, a, b, a - b])
    missing = []
    if "bkpr-listincome" in unavailable:
        methods = {i["command"].split()[0] for i in read("help", "help", []) if i.get("command", "").strip()}
        if methods:
            missing = [label for m, label in (("sql", "SQL"), ("bkpr-listincome", "Bookkeeper")) if m not in methods]
    known = timeline[-500:] if unknown else []
    if unknown:
        totals.update(cost=None, net=None)
        timeline = [[t, r, None, None] for t, r, _, _ in timeline]
    return dict(**totals, since=since, missing=missing, recovered=recovered, unmatched=unmatched, known=known, uncertain=unknown, partial=sorted(partial), deployed=deployed,
                average=average, bookkeeperUnavailable="bkpr-listincome" in unavailable, history=timeline[-500:])
