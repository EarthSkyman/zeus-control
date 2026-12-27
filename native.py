"""One projection from native CLN responses. Amounts are msat except explicit *_sat fields."""

import re
import json
from pathlib import Path
from collections import Counter, defaultdict

from graph import directory


def need(ok, message):
    if not ok:
        raise ValueError(message)


# Dashboard JSON must round-trip integer inputs exactly. Policy fields are
# unsigned 32-bit on the Lightning wire. Schedules use seconds internally.
MAX_INT = 2**53 - 1
MAX_POLICY = 2**32 - 1
MAX_SAT = MAX_INT // 1000
MAX_MINUTES = MAX_INT // 60
MAX_HOURS = MAX_INT // 3600


def number(n, minimum=0, maximum=MAX_POLICY):
    need(type(n) is int and minimum <= n <= maximum, f"Enter a whole number between {minimum} and {maximum}.")
    return n


_SATS = r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{1,16})\s*sat(?:oshi)?s?\b(?!\s*/)"
_CAPACITY = re.compile(r"channel capacity is\s+" + _SATS + r",?\s+which is below\s+" + _SATS, re.I)
_MINIMUM = re.compile(
    r"\b(?:min(?:imum)?[ _-]+(?:chan(?:nel)?[ _-]+)?(?:size|capacity|funding(?: amount)?|channel(?: amount)?)"
    r"|(?:channel size|funding amount|channel capacity|channel)\s+(?:must be at least|below minimum)"
    r"|(?:chan(?:nel)?|funding)[^.!?\n]{0,80}?\b(?:below (?:the )?minimum|minimum|required minimum))"
    r"\s*(?:is|of|:|=)?\s*(?:" + _SATS +
    r"|([0-9]{1,8})(?:\.([0-9]{1,8}))?\s*(?:BTC|XBT)\b(?!\s*/))",
    re.I,
)


def rejection(error):
    """Only keep bounded diagnostic text and explicit channel limits. Never persist an RPC object."""
    if not isinstance(error, dict):
        return {}
    data = error.get("data")
    data = data if isinstance(data, dict) else {}
    inner = data.get("error")
    inner = inner if isinstance(inner, dict) else {}
    result = {}
    for source in (inner, data, error):
        for key in (
            "min_capacity_sat",
            "min-capacity-sat",
            "min_channel_size_sat",
            "minimum_channel_size_sat",
            "min_funding_sat",
        ):
            n = source.get(key)
            if isinstance(n, str) and re.fullmatch(r"[0-9]{1,16}(?:sat)?", n):
                n = int(n.removesuffix("sat"))
            if "minimum_sat" not in result and type(n) is int and 0 < n <= 2100000000000000:
                result.update(minimum_sat=n, usable="capacity" in key)
                break
        raw = source.get("message")
        if not isinstance(raw, str) or not raw.strip() or "reason" in result:
            continue
        msg = " ".join("".join(c if c.isprintable() else " " for c in raw[:1024]).split())
        if re.search(
            r"(?i)(?:password|passwd|secret|rune|token|authorization|cookie|psbt|preimage|seed|private[ _-]?key)|[{}]|://|(?:^|\s)/\w",
            msg,
        ):
            continue
        msg = re.sub(r"[a-zA-Z0-9_+=/-]{40,}", "[redacted]", msg)
        if msg:
            result["reason"] = msg + ("…" if len(raw) > 1024 else "")
    msg = result.get("reason", "")
    match = _CAPACITY.search(msg)
    if match:
        result.update(usable=True, minimum_sat=int(match[2].replace(",", "")))
    elif "minimum_sat" not in result and not re.search(r"dust|feerate|htlc|reserve|fee rate", msg, re.I):
        match = _MINIMUM.search(msg)
        if match:
            # Parse only the stated threshold, with exact eight-place coin units.
            if match[1] is not None:
                minimum = int(match[1].replace(",", ""))
            else:
                minimum = int(match[2]) * 100_000_000 + int((match[3] or "").ljust(8, "0"))
            result.update(usable=False, minimum_sat=minimum)
    if not 0 < result.get("minimum_sat", 1) <= 2100000000000000:
        result.pop("minimum_sat", None)
        result.pop("usable", None)
    return result


def point(row):
    return row["txid"] + ":" + str(row["index"] if "index" in row else row["output"])


def supports_splice(bits):
    # BOLT option_splice, compulsory or optional, in the negotiated init bitmap.
    return bool(isinstance(bits, str) and re.fullmatch("[0-9a-fA-F]+", bits) and int(bits, 16) & (3 << 62))


def capabilities(rpc):
    commands = {}
    for item in rpc("help")["help"]:
        k, *args = item["command"].split()
        commands[k] = {v.strip("[]") for v in args}

    def has(k, args):
        return k in commands and set(args.split()) <= commands[k]

    v2 = (
        rpc("listconfigs", config="experimental-dual-fund")["configs"]
        .get("experimental-dual-fund", {})
        .get("set", False)
    )
    return dict(
        bolt12=has("offer","amount description label single_use") and has("listoffers","")
                  and has("disableoffer","offer_id"),
        close=has("close", "id unilateraltimeout"),
        batch_splice=has("dev-splice", "script_or_json dryrun"),
        splicein=has("splicein", "channel amount"),
        spliceout=has("spliceout", "channel amount destination"),
        connect=has("connect", "id"),
        fees=has("setchannel", "id feebase feeppm enforcedelay"),
        dual_fund=v2,
        fund=has("fundchannel", "id amount announce feerate minconf utxos"),
        batch=has("multifundchannel", "destinations minchannels feerate utxos minconf"),
        rebalance=all(
            (
                has("invoice", "amount_msat label description cltv expiry"),
                has("sendpay", "route payment_hash payment_secret bolt11"),
                has("listsendpays", "payment_hash"),
                has("listinvoices", "label"),
                has("waitsendpay", "payment_hash timeout"),
            )
        ),
    )


def terms(p):
    if not p:
        return None
    return dict(
        minimum=p["htlc_minimum_msat"],
        maximum=p["htlc_maximum_msat"],
        delay=p["cltv_expiry_delta"],
        base=p["fee_base_msat"],
        ppm=p["fee_proportional_millionths"],
    )


def txfee(tx, coins):
    keys = [point(x) for x in tx["inputs"]]
    if not keys or any(k not in coins for k in keys):
        return None
    diff = sum(coins[k]["amount_msat"] for k in keys) - sum(x["amount_msat"] for x in tx["outputs"])
    need(diff >= 0 and not diff % 1000, "Inconsistent wallet transaction.")
    return diff // 1000


def shared_splices(moves, txs, coins):
    """Match every old and replacement output before tracing a shared wallet splice."""
    groups = defaultdict(list)
    for m in moves or []:
        if m["primary_tag"] == "channel_close" and "splice" in m.get("extra_tags", []):
            groups[m.get("spending_txid")].append(m)
    result = {}
    for h, closed in groups.items():
        if not h or len(closed) < 2 or h not in txs:
            continue
        tx = txs[h]
        old = {m["utxo"]: m for m in closed}
        opened = [m for m in moves if m["primary_tag"] == "channel_open" and m["utxo"].startswith(h + ":")]
        new = {m["account_id"]: m for m in opened}
        inputs = {point(i) for i in tx["inputs"]}
        values = {h + ":" + str(o["index"]): o["amount_msat"] for o in tx["outputs"]}
        if (len(old) != len(closed) or len(inputs) != len(tx["inputs"]) or not old.keys() <= inputs
                or len(values) != len(tx["outputs"]) or len(new) != len(closed) or len(opened) != len(new)
                or set(new) != {m["account_id"] for m in closed}
                or any(m["blockheight"] != tx["blockheight"] for m in closed + opened)
                or any(values.pop(m["utxo"], None) != m["output_msat"] for m in opened)):
            continue
        extra = inputs - old.keys()
        if any(k not in coins for k in extra) or any(
                coins.get(k, {}).get("amount_msat") != v for k, v in values.items()):
            continue
        deltas = [new[m["account_id"]]["output_msat"] - m["output_msat"] for m in closed]
        fee = sum(coins[k]["amount_msat"] for k in extra) - sum(values.values()) - sum(deltas)
        if fee >= 0 and not fee % 1000 and all(d and (d > 0) == bool(extra) for d in deltas):
            result[h] = {m["utxo"]: new[m["account_id"]]["utxo"] for m in closed}
    return result


def original_output(c, output, moves, txs, coins, height, shared=None):
    """Trace splice lineage only with matching CLN account and confirmed transaction evidence."""
    if not output or c.get("opener") != "local":
        return None
    local = c.get("funding", {}).get("local_funds_msat")
    if not local:
        return None
    current, value = output, c.get("total_msat")
    seen = set()
    while current not in seen:
        seen.add(current)
        h, n = current.split(":")
        tx = txs.get(h, {})
        opened = [x for x in moves if x["primary_tag"] == "channel_open" and x["utxo"] == current]
        if len(opened) != 1 or not 0 < (tx.get("blockheight") or 0) <= height:
            return None
        row = opened[0]
        if not (
            row.get("peer_id") == c["peer_id"]
            and "opener" in row.get("extra_tags", [])
            and row["blockheight"] == tx["blockheight"]
            and row["output_msat"] == value
            and row["credit_msat"] == local
            and [o["amount_msat"] for o in tx["outputs"] if str(o["index"]) == n] == [value]
        ):
            return None
        prior = [x for x in moves if x["primary_tag"] == "channel_close" and x.get("spending_txid") == h]
        if not prior:
            if (
                current != output
                and value == local
                and len(seen) == sum(x["primary_tag"] == "channel_open" for x in moves)
            ):
                return current, value
            return None
        inputs = [point(i) for i in tx["inputs"]]
        if len(prior) != 1:
            return None
        prev = prior[0]
        if (
            "splice" not in prev.get("extra_tags", [])
            or prev["blockheight"] != tx["blockheight"]
            or inputs.count(prev["utxo"]) != 1
        ):
            return None
        if shared and shared.get(h, {}).get(prev["utxo"]) == current:
            local -= value - prev["output_msat"]
            current, value = prev["utxo"], prev["output_msat"]
            continue
        # For a local splice the channel principal changes by the wallet-funded
        # delta (or the amount removed plus fee). Never count the new outpoint
        # as another opening. Reject mixed or unrecognized inputs and outputs.
        extra = [k for k in inputs if k != prev["utxo"]]
        change = {h + ":" + str(o["index"]): o["amount_msat"] for o in tx["outputs"] if str(o["index"]) != n}
        if any(k in coins for k in extra + list(change)):
            if not all(k in coins for k in extra) or not all(
                coins.get(k, {}).get("amount_msat") == v for k, v in change.items()
            ):
                return None
            delta = value - prev["output_msat"]
            fee = sum(coins[k]["amount_msat"] for k in extra) - sum(change.values()) - delta
            if fee < 0 or fee % 1000 or not delta or bool(extra) != (delta > 0):
                return None
            local -= delta
        current, value = prev["utxo"], prev["output_msat"]


def mempool_spender(output):
    """Ask the local chain backend for the current spender of exactly one outpoint."""
    from provision import NODE, run
    txid, index = output.split(":")
    need(re.fullmatch("[0-9a-f]{64}", txid) and re.fullmatch("0|[1-9][0-9]{0,9}", index)
         and int(index) < 2**32, "Invalid funding output.")
    point = dict(txid=txid, vout=int(index))
    if NODE.is_dir():
        args = [NODE / "bin/bitcoin-cli", "-datadir=" + str(NODE / "chain")]
    else:
        # External installations may supply a private, read-only local RPC configuration.
        conf = NODE.parent / "update-chain.conf"
        local = Path("/usr/local/bin/bitcoin-cli")
        args = [local if local.is_file() else Path("/usr/bin/bitcoin-cli")]
        if conf.exists():
            need(conf.is_file() and not conf.is_symlink() and not conf.stat().st_mode & 0o077,
                 "Check chain configuration permissions.")
            args.extend(["-datadir=" + str(conf.parent), "-conf=" + str(conf)])
    row, = json.loads(run(*args, "-rpcconnect=127.0.0.1", "gettxspendingprevout",
                          json.dumps([point]), timeout=5))
    need(row["txid"] == txid and row["vout"] == point["vout"], "Unexpected funding output.")
    return row["spendingtxid"]


def closure_state(channel, output, moves, txs, coins, height):
    """Retained on-chain records describe former balances. Never add them to wallet proceeds."""
    closes = [
        x
        for x in moves
        if x["primary_tag"] == "channel_close"
        and x.get("utxo") == output
        and not set(x.get("extra_tags", [])).intersection({"splice", "splice_in", "splice_out", "spliced"})
    ]
    if not closes and channel["state"] not in (
        "ONCHAIN",
        "FUNDING_SPEND_SEEN",
        "CLOSINGD_COMPLETE",
        "AWAITING_UNILATERAL",
        "CLOSED",
    ):
        return None
    if len(closes) != 1 or not any(
        x.get("new_state") == "CLOSINGD_COMPLETE" for x in channel.get("state_changes", [])
    ):
        return "unresolved"
    close = closes[0]
    h = close.get("spending_txid")
    tx = txs.get(h, {})
    if not (
        h
        and 0 < (tx.get("blockheight") or 0) <= height
        and tx["blockheight"] == close.get("blockheight")
        and [point(i) for i in tx.get("inputs", [])] == [output]
    ):
        return "unresolved"
    if channel.get("to_us_msat") == 0 or any(
        coins.get(h + ":" + str(o["index"]), {}).get("amount_msat") == o["amount_msat"] for o in tx["outputs"]
    ):
        return "settled"
    return "unresolved"


def peer_only_splice(c):
    """Require CLN's direction and local contribution for the current splice."""
    changes, pending = c.get("state_changes"), c.get("inflight")
    if (c.get("state") != "CHANNELD_AWAITING_SPLICE"
            or not isinstance(changes, list) or not changes or not isinstance(changes[-1], dict)
            or not isinstance(pending, list) or len(pending) != 1 or not isinstance(pending[0], dict)):
        return False
    last, delta = changes[-1], pending[0].get("splice_amount")
    return (last.get("old_state") == "CHANNELD_NORMAL" and last.get("new_state") == c["state"]
            and last.get("cause") == "remote" and type(delta) is int and delta == 0)


class Snapshot:
    def __init__(self, rpc, info, excluded, *, caps=None):
        self.info = info
        self.owner = info["id"]
        self.excluded = set(excluded)
        self.caps = capabilities(rpc) if caps is None else caps
        self.coins = {point(x): x for x in rpc("listfunds", spent=True)["outputs"]}
        self.txs = {x["hash"]: x for x in rpc("listtransactions")["transactions"]}
        self.edges = rpc("listchannels")["channels"]
        links = {x["id"]: x for x in rpc("listpeers")["peers"] if x["connected"]}
        self.connected = set(links)
        local_splice = supports_splice(info.get("our_features", {}).get("init"))
        rows = rpc("listpeerchannels")["channels"]
        addresses = set()
        if self.caps.get("close"):
            try:
                addresses = {a[k] for a in rpc("listaddresses")["addresses"] for k in ("bech32", "p2tr") if a.get(k)}
            except (KeyError, ValueError, OSError):
                self.caps["close"] = False
        nodes = rpc("listnodes")["nodes"]
        self.peers = directory(nodes, self.edges, self.connected, {c["peer_id"] for c in rows}, self.owner)
        self.channels = {}
        self.splice_candidates = {c["channel_id"]: c["inflight"][0] for c in rows
                                  if c.get("channel_id") and c.get("state") == "CHANNELD_AWAITING_SPLICE"
                                  and len(c.get("inflight") or []) == 1}
        self.openings = {}
        self.opening_costs = {}
        try:
            self.moves = rpc("listchainmoves")["chainmoves"]
        except (ValueError, KeyError, OSError):
            # Incomplete history cannot establish a replacement outpoint or lifetime earnings.
            self.moves = None
        shared = shared_splices(self.moves, self.txs, self.coins)
        accounts = defaultdict(list)
        for move in self.moves or []:
            accounts[move.get("account_id")].append(move)
        costs = defaultdict(list)
        for i, c in enumerate(rows):
            peer = c["peer_id"]
            txid = c.get("funding_txid")
            output = txid + ":" + str(c["funding_outnum"]) if txid and "funding_outnum" in c else None
            cid = c.get("channel_id") or output or "pending-" + str(i)
            total, owned = c.get("total_msat"), c.get("to_us_msat")
            remote = total - owned if None not in (total, owned) else None
            active = c["state"] == "CHANNELD_NORMAL" and c.get("peer_connected") is True
            policy = terms(c.get("updates", {}).get("local"))
            scid = c.get("short_channel_id", "")
            fund = c.get("funding", {})
            label = (
                "Shared"
                if fund.get("local_funds_msat") and fund.get("remote_funds_msat")
                else c.get("opener", "unknown")
            )
            closure = closure_state(c, output, accounts[cid], self.txs, self.coins, info["blockheight"])
            self.channels[cid] = dict(
                closure=closure,
                delay=c.get("our_to_self_delay"),
                commitment=c.get("scratch_txid") if c.get("lost_state") is False else None,
                commitment_fee=c.get("last_tx_fee_msat"),
                earliest_expiry=min((h["expiry"] for h in c.get("htlcs", []) if h.get("expiry")), default=None),
                wallet_close=c.get("close_to_addr") in addresses and bool(c.get("close_to")),
                close_address=c.get("close_to_addr"),
                close_script=c.get("close_to"),
                lease=(c.get("lease_expiry") or 0) > info["blockheight"],
                id=cid,
                peer=peer,
                alias=self.peers[peer]["alias"],
                online=c.get("peer_connected", False),
                state=c["state"],
                scid=scid,
                capacity=total,
                owned=owned,
                remote=remote,
                spend=c.get("spendable_msat"),
                receive=c.get("receivable_msat"),
                origin=label,
                opener=c.get("opener"),
                local_funds=fund.get("local_funds_msat"),
                remote_funds=fund.get("remote_funds_msat"),
                pushed=fund.get("pushed_msat"),
                output=output,
                private=c.get("private"),
                htlcs=len(c.get("htlcs", [])),
                confirmed=0 < (self.txs.get(txid, {}).get("blockheight") or 0) <= info["blockheight"],
                inflight=bool(c.get("inflight")),
                peer_only_splice=peer_only_splice(c),
                splice_supported=local_splice and supports_splice(links.get(peer, {}).get("features")),
                usable=bool(not closure and active and scid and policy and not c.get("inflight")),
                policy=policy,
                back=terms(c.get("updates", {}).get("remote")),
                base=policy["base"] if policy else None,
                ppm=policy["ppm"] if policy else None,
                attempts=0,
                settled=0,
                volume=0,
                earned=0,
                paid=0,
                maxhtlc=c.get("maximum_htlc_out_msat"),
                reserve=c.get("our_reserve_msat"),
                last_failure=None,
                mining_sat=0 if c.get("opener") == "remote" and fund.get("local_funds_msat") == 0 else None,
            )
            if txid and c.get("opener") == "local":
                original = original_output(
                    c, output, accounts[cid], self.txs, self.coins, info["blockheight"], shared
                )
                if original:
                    output, total = original
                    txid = output.split(":")[0]
                    self.openings[cid] = dict(
                        self.channels[cid], output=output, capacity=total, origin="local"
                    )
                else:
                    self.openings[cid] = self.channels[cid]
                costs[txid].append(cid)
        for txid, group in costs.items():
            tx = self.txs.get(txid)
            if not tx:
                continue
            paid = txfee(tx, self.coins)
            # Attribute only a complete local funding transaction with known change.
            values = {txid + ":" + str(o["index"]): o["amount_msat"] for o in tx["outputs"]}
            legs = {self.openings[k]["output"]: self.openings[k]["capacity"] for k in group}
            if (
                paid is not None
                and len(legs) == len(group)
                and all(self.openings[k]["origin"] == "local" for k in group)
                and all(v and values.get(key) == v for key, v in legs.items())
                and all(
                    self.coins.get(k, {}).get("amount_msat") == values[k] for k in values.keys() - legs.keys()
                )
            ):
                self.opening_costs[txid] = (paid * 1000, sum(self.openings[k]["capacity"] for k in group))
                for j, k in enumerate(sorted(group, key=lambda k: self.openings[k]["output"])):
                    self.channels[k]["mining_sat"] = paid // len(group) + int(j < paid % len(group))
        by_scid = {c["scid"]: c for c in self.channels.values() if c["scid"]}
        self.forwards = Counter()
        self.routing = dict(revenue=0, volume=0)
        self.forward_history = rpc("listforwards")["forwards"]
        for f in self.forward_history:
            status = f["status"]
            self.forwards[status] += 1
            # Include historical short IDs, even after a splice or closure.
            if status == "settled":
                self.routing["revenue"] += f["fee_msat"]
                self.routing["volume"] += f["out_msat"]
            ch = by_scid.get(f.get("out_channel"))
            if not ch:
                continue
            ch["attempts"] += 1
            if status == "settled":
                ch["settled"] += 1
                ch["volume"] += f["out_msat"]
                ch["earned"] += f["fee_msat"]
            elif status in ("failed", "local_failed"):
                ch["last_failure"] = str(f.get("failreason") or f.get("failcode") or status)[:100]
        self.rate = rpc("feerates", style="perkw")["perkw"].get("opening")
        self.wallet = {k: c for k, c in self.coins.items() if c["status"] != "spent"}

    def public(self, address, locked):
        chans = list(self.channels.values())
        local = {c["peer"] for c in chans}
        wallet = [
            dict(
                output=k,
                amount=v["amount_msat"],
                reserved=v["reserved"],
                status=v["status"],
                depth=max(0, self.info["blockheight"] - v["blockheight"] + 1) if v.get("blockheight") else 0,
            )
            for k, v in self.wallet.items()
            if k not in locked
        ]
        return dict(
            node=self.owner,
            alias=self.info["alias"],
            height=self.info["blockheight"],
            version=self.info["version"],
            channels=chans,
            peers=[p for k, p in self.peers.items() if k not in local],
            wallet=wallet,
            address=address,
            forwards=dict(self.forwards),
            routing=self.routing,
            caps=self.caps,
            rate=self.rate,
            excluded=sorted(self.excluded),
        )


def funding(snapshot, legs, partial=False):
    need(type(legs) is list and legs, "Choose at least one peer.")
    need(type(partial) is bool and (not partial or len(legs) > 1), "Partial funding requires a batch.")
    chosen = set()
    for leg in legs:
        need(type(leg) is dict and leg.keys() == {"peer", "sat"}, "Invalid destination.")
        peer = leg["peer"]
        need(peer in snapshot.peers and peer not in snapshot.excluded, "Unknown or protected peer.")
        need(
            peer not in chosen, "Select a peer once per batch. Additional channels can be opened separately."
        )
        chosen.add(peer)
        p = snapshot.peers[peer]
        need(
            partial or p["online"] or p["addresses"],
            (p["alias"] or peer[:12]) + " has no advertised address.",
        )
        number(leg["sat"], 1, 2_100_000_000_000_000)
    method = "batch" if len(legs) > 1 else "fund"
    need(snapshot.caps[method], "Native channel funding RPC unavailable on this configuration.")
    dual = not snapshot.caps.get("lnd") and snapshot.caps.get("dual_fund") is True
    if dual:
        need(snapshot.moves is not None, "CLN chain history is required to verify dual funding.")
    rate = snapshot.rate
    need(type(rate) is int and rate > 0, "No native opening fee estimate.")
    total = sum(x["sat"] for x in legs)
    coins = sorted(snapshot.wallet.items(), key=lambda x: (-x[1]["amount_msat"], x[0]))
    selected = {}
    # Native P2TR change, P2WSH funding, P2TR or P2WPKH wallet inputs.
    weight = 42 + 172 * (1 + len(legs)) + (8 if len(legs) >= 252 else 0)
    for k, c in coins:
        if c["reserved"] or c["status"] != "confirmed" or k in snapshot.excluded:
            continue
        script = c["scriptpubkey"]
        if not script.startswith(("5120", "0014")):
            continue
        weight += 230 if script.startswith("5120") else 273
        selected[k] = c["amount_msat"] // 1000
        if len(selected) == 253:
            weight += 8
        estimated = (weight * rate + 999) // 1000
        change = sum(selected.values()) - total - estimated
        if change >= 0:
            if change < 330:
                estimated += change
            return dict(
                kind="open",
                partial=partial,
                legs=legs,
                inputs=selected,
                **({"dual_fund": True} if dual else {}),
                rate=rate,
                total_sat=total,
                fee=estimated * 1000,
            )
    raise ValueError("Insufficient confirmed, unreserved wallet funds including mining fees.")

def batch_script(ids, direction, sat, rate):
    """Only deterministic wallet splices. No user-provided CLN script or destination."""
    need(isinstance(ids, list) and 2 <= len(ids)
         and all(isinstance(k, str) and re.fullmatch("[0-9a-f]{64}", k) for k in ids)
         and len(set(ids)) == len(ids), "Invalid channel IDs.")
    need(direction in ("in", "out"), "Invalid direction.")
    number(rate, 1)
    number(sat, 1, 2_100_000_000_000_000 // len(ids))
    total = sat * len(ids)
    if direction == "in":
        return "; ".join([f"wallet -> {total}sat+fee@{rate}"] + [f"{sat}sat -> {k}" for k in ids])
    return "; ".join([f"{k} -> {sat}sat" for k in ids] + [f"100%-fee@{rate} -> wallet"])
