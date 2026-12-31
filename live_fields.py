"""Lossless native units and allowlisted projections. No raw RPC data leaves this layer."""

import hashlib, json, re
from decimal import Decimal
from inventory import integer, channel
from lnd import scid


def digest(x):
    return hashlib.sha256(
        json.dumps(x, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def number(x, scale=1):
    v = integer(x)
    if v is not None and 0 <= v < 2**64:
        return v * scale


def signed(x):
    if re.fullmatch(r"-?[0-9]{1,15}", str(x)):
        return int(x)


def flag(x):
    if type(x) == bool:
        return x


def stamp(x):
    if x is None:
        return None
    n = int(Decimal(str(x)) * 10**9)
    if 0 < n < 2**63:
        return n


def short(x):
    v = number(x)
    return scid(v) if v else None


def forward(x, fork=False):
    if fork:
        at = number(x.get("timestamp_ns")) or stamp(x.get("timestamp"))
        a, b = (short(x.get("chan_id_" + k)) for k in ("in", "out"))
        state = "settled"
    else:
        at = stamp(x.get("received_time"))
        a, b = (channel(x.get(k + "_channel")) for k in ("in", "out"))
        state = x.get("status")
        if state not in ("settled", "failed", "local_failed", "offered"):
            state = "unknown"
    prefix = "amt_" if fork else ""
    fee = number(x.get("fee_msat"))
    return dict(
        receipt=None if fork else at,
        native=at,
        resolution=None if fork else stamp(x.get("resolved_time")),
        status=state,
        incoming=a,
        outgoing=b,
        in_id=number(x.get("in_htlc_id")),
        out_id=number(x.get("out_htlc_id")),
        in_msat=number(x.get(prefix + "in_msat")),
        out_msat=number(x.get(prefix + "out_msat")),
        fee_msat=fee if state == "settled" else None,
        quote_msat=fee if state != "settled" else None,
        code=number(x.get("failcode")),
        side={"failed": "downstream", "local_failed": "local"}.get(state),
        created=number(x.get("created_index")),
        updated=number(x.get("updated_index")),
    )


# Lightning Fork lnrpc.Failure.FailureCode and routerrpc.FailureDetail.
WIRE = {
    0: "RESERVED",
    1: "INCORRECT_OR_UNKNOWN_PAYMENT_DETAILS",
    2: "INCORRECT_PAYMENT_AMOUNT",
    3: "FINAL_INCORRECT_CLTV_EXPIRY",
    4: "FINAL_INCORRECT_HTLC_AMOUNT",
    5: "FINAL_EXPIRY_TOO_SOON",
    6: "INVALID_REALM",
    7: "EXPIRY_TOO_SOON",
    8: "INVALID_ONION_VERSION",
    9: "INVALID_ONION_HMAC",
    10: "INVALID_ONION_KEY",
    11: "AMOUNT_BELOW_MINIMUM",
    12: "FEE_INSUFFICIENT",
    13: "INCORRECT_CLTV_EXPIRY",
    14: "CHANNEL_DISABLED",
    15: "TEMPORARY_CHANNEL_FAILURE",
    16: "REQUIRED_NODE_FEATURE_MISSING",
    17: "REQUIRED_CHANNEL_FEATURE_MISSING",
    18: "UNKNOWN_NEXT_PEER",
    19: "TEMPORARY_NODE_FAILURE",
    20: "PERMANENT_NODE_FAILURE",
    21: "PERMANENT_CHANNEL_FAILURE",
    22: "EXPIRY_TOO_FAR",
    23: "MPP_TIMEOUT",
    24: "INVALID_ONION_PAYLOAD",
    25: "INVALID_ONION_BLINDING",
    997: "INTERNAL_FAILURE",
    998: "UNKNOWN_FAILURE",
    999: "UNREADABLE_FAILURE",
}
DETAIL = {
    0: "UNKNOWN",
    1: "NO_DETAIL",
    2: "ONION_DECODE",
    3: "LINK_NOT_ELIGIBLE",
    4: "ON_CHAIN_TIMEOUT",
    5: "HTLC_EXCEEDS_MAX",
    6: "INSUFFICIENT_BALANCE",
    7: "INCOMPLETE_FORWARD",
    8: "HTLC_ADD_FAILED",
    9: "FORWARDS_DISABLED",
    10: "INVOICE_CANCELED",
    11: "INVOICE_UNDERPAID",
    12: "INVOICE_EXPIRY_TOO_SOON",
    13: "INVOICE_NOT_OPEN",
    14: "MPP_INVOICE_TIMEOUT",
    15: "ADDRESS_MISMATCH",
    16: "SET_TOTAL_MISMATCH",
    17: "SET_TOTAL_TOO_LOW",
    18: "SET_OVERPAID",
    19: "UNKNOWN_INVOICE",
    20: "INVALID_KEYSEND",
    21: "MPP_IN_PROGRESS",
    22: "CIRCULAR_ROUTE",
    23: "INVOICE_ALREADY_SETTLED",
    24: "HTLC_INVOICE_TYPE_MISMATCH",
    25: "AMP_ERROR",
    26: "AMP_RECONSTRUCTION",
    27: "EXTERNAL_VALIDATION_FAILED",
}


def enum_value(values, raw):
    if isinstance(raw, str) and raw in values.values():
        return raw
    if type(raw) in (str, int) and re.fullmatch("[0-9]{1,3}", str(raw)):
        return values.get(int(raw))


def event(x):
    if x.get("event_type") != "FORWARD":
        return
    for kind, status in [
        ("forward_event", "offered"),
        ("forward_fail_event", "failed"),
        ("link_fail_event", "local_failed"),
        ("settle_event", "settled"),
    ]:
        if kind in x:
            break
    else:
        return
    at = number(x.get("timestamp_ns"))
    body = x[kind]
    info = body.get("info", {})
    a = number(info.get("incoming_amt_msat"))
    b = number(info.get("outgoing_amt_msat"))
    return dict(
        status=status,
        native=at,
        receipt=at if status == "offered" else None,
        resolution=None if status == "offered" else at,
        incoming=short(x.get("incoming_channel_id")),
        outgoing=short(x.get("outgoing_channel_id")),
        in_id=number(x.get("incoming_htlc_id")),
        out_id=number(x.get("outgoing_htlc_id")),
        in_msat=a,
        out_msat=b,
        quote_msat=a - b if None not in (a, b) and a >= b else None,
        fee_msat=None,
        code=enum_value(WIRE, body.get("wire_failure")),
        detail=enum_value(DETAIL, body.get("failure_detail")),
        side={"failed": "downstream", "local_failed": "local"}.get(status),
    )


def policy(p):
    if not p:
        return None
    return dict(
        base=number(p.get("fee_base_msat")),
        ppm=number(p.get("fee_proportional_millionths", p.get("fee_rate_milli_msat"))),
        inbound_base=signed(p.get("inbound_fee_base_msat")),
        inbound_ppm=signed(p.get("inbound_fee_rate_milli_msat")),
        minimum=number(
            p.get(
                "htlc_minimum_msat", p.get("min_htlc", p.get("minimum_htlc_out_msat"))
            )
        ),
        maximum=number(
            p.get(
                "htlc_maximum_msat",
                p.get("max_htlc_msat", p.get("maximum_htlc_out_msat")),
            )
        ),
        delta=number(p.get("cltv_expiry_delta", p.get("time_lock_delta"))),
        disabled=flag(p.get("disabled")),
        updated=number(p.get("last_update")),
    )


def estimate(balance, reserve):
    if None not in (balance, reserve):
        return max(0, balance - reserve)


def project_channel(x, fork=False, gossip=None):
    def n(k):
        return number(x.get(k))

    if fork:
        point = x.get("channel_point")
        peer = x.get("remote_pubkey")
        sc = short(x.get("chan_id"))
        aliases = [short(v) for v in x.get("alias_scids", [])]
        cap, owned, remote = (
            number(x.get(k), 1000)
            for k in ("capacity", "local_balance", "remote_balance")
        )
        constraints = [x.get(k + "_constraints") or {} for k in ("local", "remote")]
        reserves = [number(v.get("chan_reserve_sat"), 1000) for v in constraints]
        limits = [number(v.get("max_pending_amt_msat")) for v in constraints]
        slots = [number(v.get("max_accepted_htlcs")) for v in constraints]
        out, inc = estimate(owned, reserves[0]), estimate(remote, reserves[1])
        connected = flag(x.get("active"))
        state = "splice pending" if x.get("pending_splice") else "open"
        updates = gossip or {}
        enforced = None
    else:
        peer = x.get("peer_id")
        point = str(x.get("funding_txid")) + ":" + str(n("funding_outnum"))
        sc = channel(x.get("short_channel_id"))
        aliases = [channel(v) for v in (x.get("alias") or {}).values()]
        cap, owned = n("total_msat"), n("to_us_msat")
        remote = cap - owned if None not in (cap, owned) and owned <= cap else None
        out, inc = n("spendable_msat"), n("receivable_msat")
        reserves = [n(k + "_reserve_msat") for k in ("our", "their")]
        limits = [n(k + "_max_htlc_value_in_flight_msat") for k in ("our", "their")]
        # CLN listpeerchannels exposes our acceptance of incoming HTLCs only.
        # No documented remote outgoing slot count on this adapter.
        slots = [n("max_accepted_htlcs"), None]
        connected = flag(x.get("peer_connected"))
        state = x.get("state")
        if state not in (
            "CHANNELD_NORMAL",
            "CHANNELD_AWAITING_LOCKIN",
            "CHANNELD_AWAITING_SPLICE",
            "CHANNELD_SHUTTING_DOWN",
            "CLOSINGD_SIGEXCHANGE",
            "CLOSINGD_COMPLETE",
            "ONCHAIN",
            "AWAITING_UNILATERAL",
            "DUALOPEND_OPEN_INIT",
            "DUALOPEND_AWAITING_LOCKIN",
            "OPENINGD",
        ):
            state = "unknown"
        updates = x.get("updates") or {}
        enforced = policy(x)
    if not re.fullmatch("[a-f0-9]{64}:[0-9]{1,10}", str(point)):
        point = None
    if not re.fullmatch("0[23][a-f0-9]{64}", str(peer)):
        peer = None
    cid = x.get("channel_id")
    if not re.fullmatch("[a-f0-9]{64}", str(cid)):
        cid = None
    pending = x.get("pending_htlcs" if fork else "htlcs")
    locks = [] if pending is not None else None
    for h in pending or []:
        direction = (
            ("in" if h["incoming"] else "out")
            if fork and type(h.get("incoming")) == bool
            else h.get("direction")
        )
        locks.append(
            dict(
                direction=direction if direction in ("in", "out") else None,
                amount=number(h.get("amount"), 1000)
                if fork
                else number(h.get("amount_msat")),
                expiry=number(h.get("expiration_height" if fork else "expiry")),
            )
        )
    return dict(
        generation=point,
        peer=peer,
        channel_id=cid,
        scid=sc,
        aliases=sorted(a for a in aliases if a),
        private=flag(x.get("private")),
        state=state,
        connected=connected,
        capacity=cap,
        owned=owned,
        remote=remote,
        outbound=out,
        inbound=inc,
        method="LND reported balances, reserve-adjusted estimates"
        if fork
        else "CLN native room, derived remote",
        reserves=reserves,
        slots=slots,
        minimums=[number(v.get("min_htlc_msat")) for v in constraints] if fork else None,
        limits=limits,
        locks=locks,
        enforced=enforced,
        local=policy(updates.get("local")),
        remote_policy=policy(updates.get("remote")),
    )


def attempt_channels(rpc):
    """Small in-memory index. Ambiguous aliases must never pick a channel."""
    index = {}
    for raw in rpc.read("listpeerchannels")["channels"]:
        x = project_channel(raw)
        price = x["enforced"] or {}
        entry = None
        if x["generation"] and x["peer"]:
            entry = dict(
                generation=digest([x["generation"], x["peer"]]),
                base=price.get("base"), ppm=price.get("ppm"),
                capacity=x["capacity"], owned=x["owned"],
                spendable=x["outbound"], receivable=x["inbound"],
            )
        for key in set(x["aliases"] + [x["scid"]]):
            if key:
                index[key] = None if key in index else entry
    return index


def channels(rpc, node):
    if not rpc.lnd:
        rows = [project_channel(x) for x in rpc.read("listpeerchannels")["channels"]]
        mapped = {x["scid"]: x for x in rows if x["scid"]}
        try:
            for side, direction in [
                ("source", "gossip_out"),
                ("destination", "gossip_in"),
            ]:
                for edge in rpc.read("listchannels", {side: node})["channels"]:
                    x = mapped.get(channel(edge.get("short_channel_id")))
                    if (
                        x is None
                        or edge.get(side) != node
                        or x["peer"]
                        != edge.get("destination" if side == "source" else "source")
                    ):
                        continue
                    active = flag(edge.get("active"))
                    x[direction] = policy(
                        dict(
                            edge,
                            fee_base_msat=edge.get("base_fee_millisatoshi"),
                            fee_proportional_millionths=edge.get("fee_per_millionth"),
                            cltv_expiry_delta=edge.get("delay"),
                            disabled=None if active is None else not active,
                        )
                    )
        except Exception:
            return rows, False
        return rows, True
    rows = rpc.read("/v1/channels").get("channels", [])
    graph = {}
    try:
        for edge in rpc.read("/v1/graph?include_unannounced=true").get("edges", []):
            for a, b in [("node1", "node2"), ("node2", "node1")]:
                if edge.get(a + "_pub") == node:
                    graph[str(edge["channel_id"])] = dict(
                        local=edge.get(a + "_policy"), remote=edge.get(b + "_policy")
                    )
    except Exception:
        return [project_channel(x, True) for x in rows], False
    return [
        project_channel(x, True, graph.get(str(x.get("chan_id")))) for x in rows
    ], True


def pending_parts(rpc):
    """Only incoming locks with an explicit following channel are forwarding evidence."""
    for ch in rpc.read("/v1/channels").get("channels", []):
        for h in ch.get("pending_htlcs", []):
            if h.get("incoming") is not True or not short(h.get("forwarding_channel")):
                continue
            yield dict(
                status="offered",
                receipt=None,
                resolution=None,
                native=None,
                incoming=short(ch.get("chan_id")),
                outgoing=short(h.get("forwarding_channel")),
                in_id=number(h.get("htlc_index")),
                out_id=number(h.get("forwarding_htlc_index")),
                in_msat=number(h.get("amount"), 1000),
                out_msat=None,
                fee_msat=None,
            )


def stream_key(session, body):
    ids = [body.get(k) for k in ("incoming", "outgoing", "in_id", "out_id")]
    return "s:" + digest([session, ids] if None not in ids else [session, ids, body])
