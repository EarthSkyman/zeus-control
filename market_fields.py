"""Pure allowlisted analytics projections. Source data never enters the event queue."""

import base64, re
from live_fields import number as num, signed, flag, digest, stamp, policy, channel, short
from live_store import NS


def ref(scope, kind, value):
    if value is not None:
        return digest([scope, kind, value])


def peer(scope, key):
    if not isinstance(key, str) or not re.fullmatch("0[23][a-f0-9]{64}", key):
        raise ValueError("peer")
    return ref(scope, "peer", key)


def features(x):
    if isinstance(x, str) and re.fullmatch("[a-fA-F0-9]{0,512}", x):
        return x.lower()
    if isinstance(x, dict):
        return sorted(k for v in x if (k := num(v)) is not None)[:512]


def edge(scope, x, fork=False, side=1, stream=False):
    if fork:
        a, b = (
            ("advertising_node", "connecting_node")
            if stream
            else (f"node{side}_pub", f"node{3-side}_pub")
        )
        sc = short(x.get("chan_id" if stream else "channel_id"))
        point = x.get("chan_point")
        if isinstance(point, dict):
            tx = point.get("funding_txid_str")
            if not tx and point.get("funding_txid_bytes"):
                tx = base64.b64decode(point["funding_txid_bytes"], validate=True)[::-1].hex()
            point = str(tx) + ":" + str(point.get("output_index", 0))
        if not re.fullmatch("[a-f0-9]{64}:[0-9]+", str(point)):
            raise ValueError("point")
        p = x.get("routing_policy" if stream else f"node{side}_policy")
        terms = policy(p)
        cap = num(x.get("capacity"), 1000)
        public = flag(x.get("public"))
    else:
        a, b = "source", "destination"
        sc = channel(x.get("short_channel_id"))
        point = sc
        enabled = flag(x.get("active"))
        terms = policy(
            dict(
                x,
                fee_base_msat=x.get("base_fee_millisatoshi"),
                fee_proportional_millionths=x.get("fee_per_millionth"),
                cltv_expiry_delta=x.get("delay"),
                disabled=None if enabled is None else not enabled,
            )
        )
        cap = num(x.get("amount_msat"))
        public = flag(x.get("public"))
    if not sc or not cap:
        raise ValueError("invalid edge")
    src, dst = peer(scope, x[a]), peer(scope, x[b])
    if src == dst:
        raise ValueError("loop")
    generation = ref(scope, "generation", [point, *sorted((src, dst))])
    return dict(
        source=src,
        dest=dst,
        hop=ref(scope, "hop", x[b]),
        scid=ref(scope, "scid", sc),
        generation=generation,
        capacity=cap,
        public=public,
        features=features(x.get("features")),
        terms=terms,
        sourceTime=(terms or {}).get("updated"),
        direction=num(x.get("direction")) if not fork else None,
    )


def graph(scope, rpc):
    out = {}
    result = rpc.read("/v1/graph?include_unannounced=true" if rpc.lnd else "listchannels")
    local = {}
    if rpc.lnd:
        try:
            local = {
                str(x["chan_id"]): not x["private"]
                for x in rpc.read("/v1/channels")["channels"]
                if type(x.get("private")) == bool
            }
        except (ValueError, KeyError, OSError, NotImplementedError):
            pass
    raw = result["edges" if rpc.lnd else "channels"]
    if len(raw) > 25000:
        raise OverflowError()
    complete = not (result.get("partial") or result.get("truncated"))
    for x in raw:
        for i in (1, 2) if rpc.lnd else (1,):
            try:
                e = edge(scope, x, rpc.lnd, i)
                if rpc.lnd:
                    e["public"] = local.get(str(x["channel_id"]))
                key = digest([e["generation"], e["source"]])
                if key in out and out[key] != e:
                    complete = False
                else:
                    out[key] = e
            except (TypeError, KeyError, ValueError):
                complete = False
    return out, complete


def nodes(scope, rpc):
    return {
        peer(scope, x["nodeid"]): dict(
            features=features(x.get("features")), sourceTime=num(x.get("last_timestamp"))
        )
        for x in rpc.read("listnodes")["nodes"]
    }


def peers(scope, rpc):
    out = {}
    for x in rpc.read("/v1/peers" if rpc.lnd else "listpeers")["peers"]:
        k = peer(scope, x["pub_key" if rpc.lnd else "id"])
        out[k] = dict(
            online=True if rpc.lnd else flag(x.get("connected")),
            pingUs=num(x.get("ping_time")) if rpc.lnd else None,
            flaps=num(x.get("flap_count")),
        )
    return out


def event(scope, x, now, fork=False):
    kind = (
        {"PEER_ONLINE": "connect", "PEER_OFFLINE": "disconnect"}.get(x.get("type"))
        if fork
        else x.get("type")
    )
    if kind not in ("ping", "connect", "connect_fail", "disconnect"):
        raise ValueError("event")
    reason = str(x.get("reason", "")).lower()
    return dict(
        peer=peer(scope, x["pub_key" if fork else "peer_id"]),
        kind=kind,
        at=now if fork else stamp(num(x["timestamp"])),
        index=num(x.get("created_index")),
        durationNs=num(x.get("duration_nsec")),
        attempt=flag(x.get("connect_attempted")),
        reason=next(
            (k for k in ("timeout", "refused", "closed", "unreachable", "reset") if k in reason),
            "unknown",
        ),
    )


def learned(scope, rpc):
    out = {}
    if rpc.lnd:
        data = rpc.read("/v2/router/mc")
        decay = None
        try:
            cfg = rpc.read("/v2/router/mccfg")["config"]
            decay = num(
                (cfg.get("apriori") or {}).get("half_life_seconds")
                or (cfg.get("bimodal") or {}).get("decay_time")
                or cfg.get("half_life_seconds")
            )
        except (ValueError, KeyError, OSError, NotImplementedError):
            pass
        for x in data["pairs"]:
            a, b = [
                peer(scope, base64.b64decode(x["node_" + k], validate=True).hex())
                for k in ("from", "to")
            ]
            h = x["history"]
            out[digest([a, b])] = dict(
                source=a,
                dest=b,
                layer="Mission Control",
                success=num(h.get("success_amt_msat")),
                failure=num(h.get("fail_amt_msat")),
                successAt=num(h.get("success_time")),
                failureAt=num(h.get("fail_time")),
                decaySeconds=decay,
            )
    else:
        for layer in rpc.read("askrene-listlayers")["layers"]:
            source = ref(scope, "layer", layer["layer"])
            for name in ("constraints", "biases"):
                for x in layer.get(name, []):
                    sc, sep, d = x["short_channel_id_dir"].partition("/")
                    if not channel(sc) or not sep or d not in ("0", "1"):
                        raise ValueError("direction")
                    v = dict(
                        scid=ref(scope, "scid", sc),
                        direction=int(d),
                        layer=source,
                        sourceTime=num(x.get("timestamp")),
                        minimum=num(x.get("minimum_msat")),
                        maximum=num(x.get("maximum_msat")),
                        bias=signed(x.get("bias")),
                        decaySeconds=None,
                    )
                    out[digest(v)] = v
    return out


def tx(scope, x):
    if isinstance(x, str) and re.fullmatch("[0-9a-f]{64}", x):
        return ref(scope, "tx", x)


def movement(scope, src, x):
    if src == "wallet":
        inputs = x.get("previous_outpoints") or []
        return dict(
            tx=tx(scope, x.get("tx_hash")),
            inputs=sorted(ref(scope, "input", i["outpoint"]) for i in inputs[:128]),
            owned=bool(inputs)
            and len(inputs) <= 128
            and all(i.get("is_our_output") is True for i in inputs),
            height=num(x.get("block_height")),
        )
    if src == "chainmoves":
        point = x.get("utxo") or ""
        tags = x.get("extra_tags") or []
        tag = x.get("primary_tag")
        return dict(
            tx=tx(scope, x.get("spending_txid") or point.split(":")[0]),
            kind=(
                "splice"
                if "splice" in tags
                else {
                    "channel_open": "funding",
                    "channel_close": "close",
                    "withdrawal": "withdrawal",
                    "deposit": "deposit",
                }.get(tag, "other")
            ),
            height=num(x.get("blockheight")),
            account=ref(scope, "account", x.get("account_id")),
            foreign="foreign" in tags,
            opener="opener" in tags,
            point=ref(scope, "input", point) if point else None,
            spent=bool(x.get("spending_txid")),
            value=num(x.get("output_msat")),
        )
    return {}


def transactions(scope, rpc):
    out = {}
    if rpc.lnd:
        for path, key in (("/v1/channels", "channels"), ("/v1/channels/closed", "channels")):
            for c in rpc.read(path)[key]:
                for field, kind in (
                    ("original_channel_point", "funding"),
                    ("channel_point", "funding"),
                    ("closing_tx_hash", "close"),
                ):
                    v = c.get(field)
                    if not v:
                        continue
                    k = tx(scope, v.split(":")[0])
                    if not k:
                        continue
                    if field == "channel_point" and c.get("original_channel_point", v) != v:
                        kind = "splice"
                    out.setdefault(k, dict(kinds=[], channels=[]))
                    if kind not in out[k]["kinds"]:
                        out[k]["kinds"].append(kind)
                    channel_id = ref(scope, "account", c.get("channel_point"))
                    if channel_id not in out[k]["channels"]:
                        out[k]["channels"].append(channel_id)
        return out
    for x in rpc.read("listtransactions")["transactions"]:
        k = tx(scope, x["hash"])
        if not k or len(x["inputs"]) > 128:
            raise ValueError("transaction identity")
        inputs = [ref(scope, "input", i["txid"] + ":" + str(i["index"])) for i in x["inputs"]]
        fact = dict(
            inputs=sorted(inputs),
            outputs=sum(num(i["amount_msat"]) for i in x["outputs"]),
            height=num(x.get("blockheight")),
        )
        out[k] = fact if k not in out or out[k] == fact else dict(conflict=True)
    return out
