"""Lifetime Lightning cash flows from retained CLN records. Integer msat."""

from collections import defaultdict


def earnings(rpc, jobs, owner, snapshot=None, invoices=None):
    events = defaultdict(lambda: [0, 0])
    totals = dict(revenue=0, opening=0, splice=0, closing=0, rebalance=0, capital=0)
    unknown = False

    def add(key, amount, t):
        totals[key] += amount
        events[int(t)][int(key != "revenue")] += amount

    kinds = {}
    moves = snapshot.moves if snapshot else rpc("listchainmoves")["chainmoves"]
    exact = snapshot.opening_costs if snapshot else {}
    if moves is None:
        raise ValueError("Native chain history unavailable")
    if any(
        j.get("status") == "pending" and j.get("kind") == "open" and j.get("txid") not in exact for j in jobs
    ):
        unknown = True
    if any(j.get("kind") == "splice" and j.get("status") == "pending" for j in jobs):
        unknown = True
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
    for tx, (cost, principal) in exact.items():
        job = next((j for j in jobs if j.get("txid") == tx), {})
        t = timestamps.get(tx) or job.get("created") or snapshot.txs[tx].get("timestamp")
        if not t:
            unknown = True
            totals["opening"] += cost
        else:
            add("opening", cost, t)
        totals["capital"] += principal
    for tx, j in verified_splices.items():
        add("splice", j["fee"], j["created"])
    for x in rpc("bkpr-listincome", consolidate_fees=True)["income_events"]:
        if x["tag"] != "onchain_fee" or x.get("txid") in exact or x.get("txid") in verified_splices:
            continue
        key = kinds.get(x.get("txid"))
        if key:
            add(key, x["debit_msat"] - x["credit_msat"], x["timestamp"])
        else:
            unknown = True
    for x in rpc("listforwards")["forwards"]:
        if x["status"] == "settled":
            add("revenue", x["fee_msat"], x.get("resolved_time") or x["received_time"])
    if invoices is None:
        invoices = rpc("listinvoices")["invoices"]
    paid = {i["payment_hash"] for i in invoices if i["status"] == "paid"}
    for x in rpc("listsendpays")["payments"]:
        if x["status"] == "complete" and x.get("destination") == owner:
            if x["payment_hash"] not in paid or x.get("amount_msat") is None:
                unknown = True
                continue
            add(
                "rebalance",
                x["amount_sent_msat"] - x["amount_msat"],
                x.get("completed_at") or x["created_at"],
            )
    if totals["rebalance"] < sum(j.get("fee", 0) for j in jobs if j["kind"] in ("balance", "shift")):
        unknown = True
    totals["cost"] = sum(totals[k] for k in ("opening", "closing", "splice", "rebalance"))
    totals["net"] = totals["revenue"] - totals["cost"]
    timeline = []
    a = b = 0
    for t, (r, c) in sorted(events.items()):
        a += r
        b += c
        timeline.append([t, a, b, a - b])
    return dict(**totals, uncertain=unknown, history=timeline[-500:])
