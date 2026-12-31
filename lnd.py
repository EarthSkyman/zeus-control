"""Lightning Fork. Only local, certificate-pinned grpc-gateway calls.

The adapter converts amounts to integer msat at the boundary. Channel identity
uses the original outpoint. Routing always uses the current short ID.
"""

import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import ssl
import threading
from contextlib import closing
import time
from urllib.parse import urlencode

from native import need, Snapshot, rejection
from manager import Manager, NotSubmitted
from bridge import CHECKPOINT

VERSION = "0.21.8-beta-blake2b.24.9"
MAC = "data/chain/bitcoin/mainnet/admin.macaroon"
MAX = 64 << 20


def enc(raw):
    return base64.b64encode(raw).decode()


def dec(s):
    return base64.b64decode(s, validate=True)


def scid(n):
    n = int(n)
    return f"{n >> 40}x{n >> 16 & 0xffffff}x{n & 65535}" if n else ""


def numeric(s):
    block, tx, output = map(int, s.split("x"))
    n = block << 40 | tx << 16 | output
    need(0 < n < 2**64 and scid(n) == s, "Invalid route channel.")
    return str(n)


def point(s):
    tx, index = s.split(":")
    need(re.fullmatch("[a-f0-9]{64}", tx) and index.isdecimal(), "Invalid outpoint.")
    return dict(funding_txid_str=tx, output_index=int(index))


def cid(channel):
    return hashlib.sha256(
        (channel.get("original_channel_point") or channel["channel_point"]).encode()
    ).hexdigest()


def rate(policy):
    if not policy:
        return None
    return dict(
        htlc_minimum_msat=int(policy["min_htlc"]),
        htlc_maximum_msat=int(policy["max_htlc_msat"]),
        cltv_expiry_delta=int(policy["time_lock_delta"]),
        fee_base_msat=int(policy["fee_base_msat"]),
        fee_proportional_millionths=int(policy["fee_rate_milli_msat"]),
    )


FINAL_CLTV = 24  # Lightning Fork routing.MinCLTVDelta


def route(hops, height, secret):
    first, last = hops[0], hops[-1]
    # Preserve the three-block safety margin and every intermediate delta.
    padding = max(0, FINAL_CLTV + 3 - last["delay"])
    need(first["delay"] + padding <= 2016, "Route exceeds the timelock limit.")
    height += padding
    result = []
    for i, hop in enumerate(hops):
        forward = hops[min(i + 1, len(hops) - 1)]
        fee = hop["amount_msat"] - forward["amount_msat"]
        need(fee >= 0 and 0 < forward["delay"] <= 2016, "Invalid payment terms.")
        result.append(
            dict(
                chan_id=numeric(hop["channel"]),
                pub_key=hop["id"],
                amt_to_forward_msat=str(forward["amount_msat"]),
                fee_msat=str(fee),
                expiry=height + forward["delay"],
                tlv_payload=True,
            )
        )
    result[-1]["mpp_record"] = dict(
        payment_addr=enc(bytes.fromhex(secret)), total_amt_msat=str(last["amount_msat"])
    )
    return dict(
        hops=result,
        total_time_lock=height + first["delay"],
        total_amt_msat=str(first["amount_msat"]),
        total_fees_msat=str(first["amount_msat"] - last["amount_msat"]),
    )


class Refused(ValueError):
    def __init__(self, msg):
        super().__init__("Lightning Fork rejected the request. Check node status.")
        # Do not expose arbitrary peer messages to the browser or persist them.
        parsed = rejection({"message": msg})
        self.rejection = {k: v for k, v in parsed.items() if k in ("minimum_sat", "usable")}
        self.initial = msg.startswith("error batch opening channel, initial negotiation failed:")


class Client:
    def __init__(self, root, pin=None):
        self.root = Path(root)
        self.pin = pin
        cert = self.root / "tls.cert"
        mac = self.root / MAC
        for file in (cert, mac):
            need(
                file.is_file() and not file.is_symlink() and file.stat().st_uid == os.getuid(),
                "Select your local Lightning Fork directory with tls.cert and wallet credentials.",
            )
        need(not mac.stat().st_mode & 0o077, "Restrict the macaroon to the owner.")
        pem = cert.read_text()
        self.fingerprint = hashlib.sha256(pem.encode()).hexdigest()
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.ctx.load_verify_locations(cadata=pem)
        self.token = mac.read_bytes().hex()

    def call(self, path, data=None, *, method=None, stream=False, timeout=12, observe=None):
        conn = http.client.HTTPSConnection("127.0.0.1", 8080, context=self.ctx, timeout=timeout)
        try:
            conn.request(
                method or ("GET" if data is None else "POST"),
                path,
                None if data is None else json.dumps(data).encode(),
                {"Grpc-Metadata-macaroon": self.token, "Content-Type": "application/json"},
            )
            response = conn.getresponse()
            while True:
                raw = (response.readline if stream else response.read)(MAX + 1)
                need(raw and len(raw) <= MAX, "Incomplete or oversized Lightning Fork response.")
                obj = json.loads(raw)
                if response.status != 200 or "error" in obj:
                    raise Refused(str(obj.get("message", ""))[:1024])
                if not stream:
                    return obj
                msg = obj["result"]
                if observe:
                    observe(msg)
                    continue
                if msg.get("state") == "aborted":
                    raise Refused(msg.get("reason", ""))
                if (
                    msg.get("state") in ("signed", "broadcast", "confirmed", "locked")
                    or msg.get("close_pending")
                    or msg.get("chan_close")
                ):
                    return msg
        except (http.client.HTTPException, OSError, json.JSONDecodeError):
            raise ValueError(
                "Lightning Fork REST unavailable or reply incomplete. Check TLS, wallet unlock and port 8080."
            ) from None
        finally:
            conn.close()

    def identity(self):
        r = self.call("/v1/getinfo")
        key = r["identity_pubkey"]
        need(
            re.fullmatch("0[23][a-f0-9]{64}", key) and (not self.pin or self.pin == key),
            "LND node identity changed.",
        )
        need(
            r["version"].split()[0].split("+")[0] == VERSION
            and any(c["chain"] == "bitcoin" and c["network"] == "mainnet" for c in r["chains"]),
            "Requires XBT Lightning Fork " + VERSION + " on mainnet.",
        )
        block = self.call("/v2/chainkit/blockhash?block_height=961640")
        need(dec(block["block_hash"])[::-1].hex() == CHECKPOINT, "Wrong XBT checkpoint.")
        synced = (
            r["synced_to_chain"]
            and r["synced_to_graph"]
            and -7200 < time.time() - int(r["best_header_timestamp"]) < 7200
        )
        return dict(
            id=key,
            alias=r["alias"],
            version=VERSION,
            network="bitcoin",
            blockheight=int(r["block_height"]),
            num_peers=r["num_peers"],
            synced=synced,
            backend="lnd",
            **({} if synced else {"warning_sync": "Waiting for LND sync"}),
        )

    def pages(self, kind):
        offset = 0
        while True:
            if kind == "forwards":
                r = self.call(
                    "/v1/switch",
                    dict(
                        start_time="1",
                        end_time=str(int(time.time()) + 1),
                        index_offset=offset,
                        num_max_events=1000,
                    ),
                )
                items = r.get("forwarding_events", [])
            else:
                q = dict(
                    index_offset=offset,
                    **(
                        {"num_max_invoices": 1000}
                        if kind == "invoices"
                        else {"max_payments": 1000, "include_incomplete": "true"}
                    ),
                )
                r = self.call("/v1/" + kind + "?" + urlencode(q))
                items = r.get(kind, [])
            yield from items
            if len(items) < 1000:
                return
            nxt = int(r.get("last_offset_index", r.get("last_index_offset", 0)))
            need(nxt > offset, "LND history page did not advance.")
            offset = nxt

    def graph(self):
        g = self.call("/v1/graph?include_unannounced=true")
        self.network = g
        self.catalog = {n["pub_key"]: n for n in g["nodes"]}
        self.policies = {}
        edges = []
        for e in g["edges"]:
            for a, b in (("node1", "node2"), ("node2", "node1")):
                k = e[a + "_pub"]
                policy = e.get(a + "_policy")
                if not policy:
                    continue
                p = rate(policy)
                self.policies[str(e["channel_id"]), k] = p
                edges.append(
                    dict(
                        source=k,
                        destination=e[b + "_pub"],
                        short_channel_id=scid(e["channel_id"]),
                        amount_msat=int(e["capacity"]) * 1000,
                        public=not self.private.get(str(e["channel_id"]), False),
                        active=not policy["disabled"],
                        delay=p["cltv_expiry_delta"],
                        base_fee_millisatoshi=p["fee_base_msat"],
                        fee_per_millionth=p["fee_proportional_millionths"],
                        htlc_minimum_msat=p["htlc_minimum_msat"],
                        htlc_maximum_msat=p["htlc_maximum_msat"],
                        last_update=int(policy.get("last_update", 0)),
                    )
                )
        return edges

    def local(self):
        self.channels = {cid(c): c for c in self.call("/v1/channels")["channels"]}
        self.pending = self.call("/v1/channels/pending").get("pending_open_channels", [])
        self.private = {str(c["chan_id"]): c["private"] for c in self.channels.values()}

    def rows(self):
        for key, c in self.channels.items():
            tx, out = c["channel_point"].split(":")
            peer = c["remote_pubkey"]
            ours = int(c["local_balance"]) * 1000
            theirs = int(c["remote_balance"]) * 1000
            reserve = int(c["local_constraints"]["chan_reserve_sat"]) * 1000
            remote = int(c["remote_constraints"]["chan_reserve_sat"]) * 1000
            status = c.get("splice_status", "")
            active = (
                c["active"]
                and not c.get("pending_splice")
                and status
                not in (
                    "closing",
                    "pending",
                    "funding_spent_unknown",
                    "peer_not_locked",
                    "peer_misbehaved",
                )
            )
            chan = str(c["chan_id"])
            yield dict(
                channel_id=key,
                peer_id=peer,
                funding_txid=tx,
                funding_outnum=int(out),
                state=(
                    "CHANNELD_NORMAL"
                    if active
                    else ("CHANNELD_AWAITING_SPLICE" if c.get("pending_splice") else "INACTIVE")
                ),
                peer_connected=peer in self.online,
                short_channel_id=scid(chan),
                total_msat=int(c["capacity"]) * 1000,
                to_us_msat=ours,
                spendable_msat=max(0, ours - reserve),
                receivable_msat=max(0, theirs - remote),
                our_reserve_msat=reserve,
                opener="local" if c["initiator"] else "remote",
                private=c["private"],
                updates=dict(
                    local=self.policies.get((chan, self.pin)), remote=self.policies.get((chan, peer))
                ),
                htlcs=c.get("pending_htlcs", []),
                inflight=[{}] if c.get("pending_splice") else [],
            )

        for entry in self.pending:
            c = entry["channel"]
            tx, out = c["channel_point"].split(":")
            if cid(c) in self.channels:
                continue
            yield dict(
                channel_id=cid(c),
                peer_id=c["remote_node_pub"],
                funding_txid=tx,
                funding_outnum=int(out),
                state="CHANNELD_AWAITING_LOCKIN",
                peer_connected=c["remote_node_pub"] in self.online,
                total_msat=int(c["capacity"]) * 1000,
                to_us_msat=int(c["local_balance"]) * 1000,
                private=c.get("private", True),
                inflight=[{}],
            )

    def estimate(self, key, direction, sat, rate):
        args = dict(
            channel_point=point(self.channels[key]["channel_point"]),
            direction="SPLICE_IN" if direction == "in" else "SPLICE_OUT",
            amount_sat=str(sat),
            sat_per_vbyte=str(rate // 250),
        )
        q = self.call("/v1/channels/splice/estimate", args)
        need(
            not q.get("refusal_code")
            and int(q["amount_sat"]) == sat
            and int(q["new_capacity_sat"]) > 0
            and int(q["fee_sat"]) > 0
            and int(q["sat_per_vbyte"]) == rate // 250,
            "LND splice estimate rejected.",
        )
        return dict(args=args, fee=int(q["fee_sat"]), capacity=int(q["new_capacity_sat"]) * 1000)

    def invoices(self):
        for i in self.pages("invoices"):
            memo = i.get("memo", "")
            label, _, note = memo.partition("\n")
            expires = int(i["creation_date"]) + int(i["expiry"])
            status = (
                "paid"
                if i["state"] == "SETTLED"
                else "expired" if expires < time.time() or i["state"] == "CANCELED" else "unpaid"
            )
            yield dict(
                label=label,
                description=note,
                expires_at=expires,
                payment_hash=dec(i["r_hash"]).hex(),
                status=status,
                amount_msat=int(i["value_msat"]),
                amount_received_msat=int(i["amt_paid_msat"]) if status == "paid" else None,
                paid_at=int(i.get("settle_date", 0)),
                bolt11=i["payment_request"],
                payment_secret=dec(i["payment_addr"]).hex(),
            )

    def payments(self):
        for p in self.pages("payments"):
            hops = next(
                (x["route"]["hops"] for x in p.get("htlcs", []) if x["status"] == "SUCCEEDED"), []
            )
            value = int(p["value_msat"])
            yield dict(
                payment_hash=p["payment_hash"],
                destination=hops[-1]["pub_key"] if hops else "",
                status={"SUCCEEDED": "complete", "FAILED": "failed"}.get(p["status"], "pending"),
                amount_msat=value,
                amount_sent_msat=value + int(p["fee_msat"]),
                created_at=int(p["creation_time_ns"]) // 10**9,
            )

    def history(self):
        return [
            dict(
                status="settled",
                in_channel=scid(f["chan_id_in"]),
                out_channel=scid(f["chan_id_out"]),
                in_msat=int(f["amt_in_msat"]),
                out_msat=int(f["amt_out_msat"]),
                fee_msat=int(f["fee_msat"]),
                received_time=int(f["timestamp_ns"]) / 1e9,
                resolved_time=int(f["timestamp_ns"]) / 1e9,
            )
            for f in self.pages("forwards")
        ]

    def earnings(self, s, invoices, jobs, since=0):
        from collections import defaultdict

        values = defaultdict(int)
        timeline = defaultdict(lambda: [0, 0])

        def record(key, amount, at):
            if int(at) < since:
                return
            values[key] += amount
            timeline[int(at)][key != "revenue"] += amount

        for f in s.forward_history:
            if f["status"] == "settled":
                record("revenue", f["fee_msat"], f["received_time"])
        paid = {i["payment_hash"] for i in invoices or [] if i["status"] == "paid"}
        try:
            payments = list(self.payments())
        except (ValueError, KeyError, TypeError, OSError):
            payments = []  # Rebalance costs are always marked partial below.
        for p in payments:
            if p["status"] == "complete" and p["destination"] == self.pin and p["payment_hash"] in paid:
                record("rebalance", p["amount_sent_msat"] - p["amount_msat"], p["created_at"])
        # Count observed local funding fees once per transaction, even for
        # multi-open. Unknown miner contributions must never imply zero cost.
        seen = set()
        for c in self.channels.values():
            if not c["initiator"]:
                continue
            orig = c.get("original_channel_point") or c["channel_point"]
            tx = orig.split(":")[0]
            t = self.transactions.get(tx)
            if t and tx not in seen and int(t["total_fees"]) > 0:
                record("opening", int(t["total_fees"]) * 1000, t["time_stamp"])
                seen.add(tx)
            if orig == c["channel_point"]:
                values["capital"] += int(c["capacity"]) * 1000
        for j in jobs:
            if (
                j["kind"] in ("close", "splice")
                and j["status"] == "settled"
                and j.get("fee")
                and j.get("txid") not in seen
            ):
                record("closing" if j["kind"] == "close" else "splice", j["fee"], j["created"])
                seen.add(j["txid"])
        result = {
            k: values[k] for k in ("capital", "opening", "closing", "splice", "revenue", "rebalance")
        }
        # Current initiator channels provide a subtotal only. The API does
        # not establish historical contributions after closure or splicing.
        a = b = 0
        history = []
        known = []
        for t, (r, c) in sorted(timeline.items()):
            a += r
            b += c
            known.append([t, a, b, a - b])
            history.append([t, a, None, None])
        return dict(
            **result, since=since, known=known[-500:], cost=None, net=None, uncertain=True, history=history[-500:],
            partial=["capital", "opening", "closing", "splice", "rebalance"],
            deployed=None, average=None,
        )

    def addresses(self):
        return {
            a["address"]
            for account in self.call("/v2/wallet/addresses")["account_with_addresses"]
            if account["name"] == "default"
            for a in account.get("addresses", [])
        }

    def rpc(self, method, **p):
        if method == "listfunds":
            coins = []
            for u in self.call("/v1/utxos?min_confs=0&max_confs=2147483647")["utxos"]:
                op = u["outpoint"]
                depth = int(u["confirmations"])
                coins.append(
                    dict(
                        txid=op["txid_str"],
                        output=op["output_index"],
                        amount_msat=int(u["amount_sat"]) * 1000,
                        scriptpubkey=u["pk_script"],
                        status="confirmed" if depth > 0 else "unconfirmed",
                        reserved=False,
                        blockheight=self.height - depth + 1 if depth else 0,
                    )
                )
            return dict(outputs=coins)
        if method == "listtransactions":
            self.transactions = {
                t["tx_hash"]: t for t in self.call("/v1/transactions?end_height=-1")["transactions"]
            }
            return dict(
                transactions=[
                    dict(
                        hash=k,
                        blockheight=int(t["block_height"]),
                        timestamp=int(t["time_stamp"]),
                        inputs=[],
                        outputs=[
                            dict(index=int(o["output_index"]), amount_msat=int(o["amount"]) * 1000)
                            for o in t.get("output_details", [])
                        ],
                    )
                    for k, t in self.transactions.items()
                ]
            )
        if method == "listchannels":
            return dict(channels=self.graph())
        if method == "listpeers":
            peers = [dict(id=x["pub_key"], connected=True) for x in self.call("/v1/peers")["peers"]]
            self.online = {x["id"] for x in peers}
            return dict(peers=peers)
        if method == "listpeerchannels":
            if not self.loading:
                self.local()
                self.graph()
            return dict(channels=list(self.rows()))
        if method == "listaddresses":
            return dict(addresses=[dict(bech32=x) for x in self.owned])
        if method == "listnodes":
            nodes = []
            for k, n in self.catalog.items():
                addresses = []
                for a in n.get("addresses", []):
                    host, _, port = a["addr"].rpartition(":")
                    if host and port.isdigit():
                        addresses.append(dict(address=host, port=int(port)))
                nodes.append(dict(nodeid=k, alias=n["alias"], addresses=addresses))
            return dict(nodes=nodes)
        if method == "listchainmoves":
            return dict(chainmoves=[])
        if method == "listforwards":
            return dict(forwards=self.history() + failures(self.home, self.pin))
        if method == "feerates":
            try:
                rate = int(self.call("/v2/wallet/estimatefee/6")["sat_per_kw"])
            except (ValueError, KeyError):
                rate = 0
            return dict(perkw=dict(opening=((rate + 249) // 250) * 250))
        if method == "listinvoices":
            return dict(invoices=[x for x in self.invoices() if not p or x["label"] == p["label"]])
        if method == "listsendpays":
            return dict(
                payments=[x for x in self.payments() if not p or x["payment_hash"] == p["payment_hash"]]
            )
        if method == "waitsendpay":
            return {}
        if method == "connect":
            return self.guarded(method, p, lambda: None)
        raise ValueError("Unsupported LND operation.")

    def guarded(self, method, p, begin):
        try:
            need((self.home / "enabled").is_file(), "Management disabled.")
            info = self.identity()
            need(info["synced"], "Wait for Lightning Fork synchronization.")
            if method == "sendpay":
                need(p["route"][-1]["id"] == self.pin, "Only self-payments allowed.")
                r = route(p["route"], info["blockheight"], p["payment_secret"])
                need(
                    any(
                        i["payment_hash"] == p["payment_hash"]
                        and i["status"] == "unpaid"
                        and i["payment_secret"] == p["payment_secret"]
                        and i["amount_msat"] == p["route"][-1]["amount_msat"]
                        for i in self.invoices()
                    ),
                    "Self invoice changed.",
                )
            if method == "connect":
                host = self.catalog[p["id"]]["addresses"][0]["addr"]
            if method in ("splicein", "spliceout", "close", "setchannel"):
                c = self.channels[p.get("channel", p.get("id"))]
                cp = point(c["channel_point"])
                if method.startswith("splice"):
                    q = self.estimate(p["channel"], method[6:], int(p["amount"]), p["rate"])
                    need(q == p["quote"], "LND splice estimate changed. Review again.")
                    args = q["args"]
            if method == "multifundchannel":
                need(len(p["destinations"]) >= 2, "Batch requires two connected peers.")
        except (ValueError, KeyError, IndexError, OSError) as exc:
            raise NotSubmitted("LND preflight failed. " + str(exc)[:100]) from None
        begin()
        if method == "invoice":
            i = self.call(
                "/v1/invoices",
                dict(
                    memo=p["label"] + "\n" + p["description"],
                    value_msat=str(p["amount_msat"]),
                    expiry=str(p["expiry"]),
                    cltv_expiry=str(max(FINAL_CLTV, p.get("cltv", 40))),
                ),
            )
            return dict(
                payment_hash=dec(i["r_hash"]).hex(),
                payment_secret=dec(i["payment_addr"]).hex(),
                bolt11=i["payment_request"],
            )
        if method == "sendpay":
            return self.call(
                "/v2/router/route/send",
                dict(payment_hash=enc(bytes.fromhex(p["payment_hash"])), route=r),
                timeout=60,
            )
        if method == "connect":
            return self.call(
                "/v1/peers",
                dict(addr=dict(pubkey=p["id"], host=host), perm=False),
                timeout=p.get("_connect_timeout", 5),
            )
        if method == "setchannel":
            policy = self.policies[str(c["chan_id"]), self.pin]
            reply = self.call(
                "/v1/chanpolicy",
                dict(
                    chan_point=cp,
                    base_fee_msat=str(p["feebase"]),
                    fee_rate_ppm=p["feeppm"],
                    time_lock_delta=policy["cltv_expiry_delta"],
                ),
            )
            need(not reply.get("failed_updates"), "Policy update refused.")
            return reply
        if method == "close":
            obj = self.call(
                "/v1/channels/"
                + c["channel_point"].replace(":", "/")
                + "?force=false&delivery_address="
                + self.address,
                method="DELETE",
                stream=True,
                timeout=60,
            )
            update = obj.get("close_pending") or obj["chan_close"]
            return dict(
                type="mutual", txids=[dec(update.get("txid") or update["closing_txid"])[::-1].hex()]
            )
        if method in ("splicein", "spliceout"):
            return self.call("/v1/channels/splice", args, stream=True, timeout=120)
        if method in ("fundchannel", "multifundchannel"):
            terms = dict(min_confs=1, sat_per_vbyte=str(int(p["feerate"].removesuffix("perkw")) // 250))

            def leg(x):
                return dict(
                    node_pubkey=enc(bytes.fromhex(x["id"])),
                    local_funding_amount=str(x["amount"]),
                    private=False,
                )

            if method == "fundchannel":
                inputs = [
                    dict(txid_str=k.split(":")[0], output_index=int(k.split(":")[1])) for k in p["utxos"]
                ]
                out = self.call("/v1/channels", dict(**terms, **leg(p), outpoints=inputs), timeout=120)
                return dict(
                    txid=out.get("funding_txid_str") or dec(out["funding_txid_bytes"])[::-1].hex()
                )
            legs = p["destinations"]
            response = self.call(
                "/v1/channels/batch", dict(**terms, channels=[leg(x) for x in legs]), timeout=180
            )
            pending = response["pending_channels"]
            ids = {dec(x["txid"])[::-1].hex() for x in pending}
            need(len(ids) == 1 and len(pending) == len(legs), "Batch outcome unverified.")
            return dict(txid=ids.pop(), channel_ids=legs, failed=[])
        raise ValueError("Unsupported LND write.")


class LightningManager(Manager):
    def __init__(self, client, home, address):
        super().__init__(home, client.rpc, client.identity, [], address)
        self.client = client
        client.home = home
        client.address = address
        self.guarded = client.guarded
        self.sync = lambda info: info["synced"]

    def snapshot(self):
        x = self.client
        info = x.identity()
        x.height = info["blockheight"]
        x.local()
        x.owned = x.addresses()
        need(not self.address or self.address in x.owned, "LND wallet address unavailable.")
        x.loading = True
        try:
            s = Snapshot(
                self.rpc,
                info,
                [],
                caps=dict(
                    connect=True,
                    batch=True,
                    fund=True,
                    fees=True,
                    rebalance=True,
                    close=True,
                    splicein=True,
                    spliceout=True,
                    batch_splice=False,
                    lnd=True,
                ),
            )
        finally:
            x.loading = False
        s.estimate = x.estimate
        for key, c in s.channels.items():
            if key not in x.channels:
                continue
            raw = x.channels[key]
            c.update(
                remote=int(raw["remote_balance"]) * 1000,
                splice_supported=raw.get("splice_status") in ("ok", "peer_not_announcing"),
                confirmed=bool(
                    int(raw["chan_id"]) >> 40
                    and not raw.get("zero_conf")
                    and 0 < int(raw["chan_id"]) >> 40 <= x.height
                ),
                wallet_close=bool(self.address and not raw.get("close_address")),
                close_address=self.address,
                inflight=bool(raw.get("pending_splice")),
                lease=raw.get("commitment_type") == "SCRIPT_ENFORCED_LEASE",
            )
        return s

    def open(self, j, s):
        try:
            return super().open(j, s)
        except Refused as exc:
            # LND does not include the offending peer in batch RPC errors.
            # Only a single opening can establish a remembered peer minimum.
            if exc.initial or (len(j["offered"]) == 1 and exc.rejection):
                after = self.snapshot()
                pending = self.client.call("/v1/channels/pending")
                if (
                    not pending.get("pending_open_channels")
                    and after.wallet == s.wallet
                    and after.txs.keys() == s.txs.keys()
                    and after.channels.keys() == s.channels.keys()
                ):
                    return self.stop(
                        j, "failed", "Opening refused before funding. No individual fallback."
                    )
            raise

    def reconcile(self, j, s):
        if j.get("phase") == "prepared" or j["kind"] not in ("open", "splice", "close"):
            return super().reconcile(j, s)
        p = j["plan"]
        tx = j.get("txid")
        if j["kind"] == "splice":
            raw = self.client.channels.get(p["ids"][0], {})
            last = raw.get("last_splice") or {}
            delta = p["sat"] * (1 if p["direction"] == "in" else -1)
            if (
                not raw.get("pending_splice")
                and last.get("initiator") == "INITIATOR_LOCAL"
                and int(last.get("time", 0)) >= j["started"]
                and int(last.get("local_delta_sat", 0)) == delta
                and (not tx or last.get("txid") == tx)
            ):
                if last["outcome"] in ("dead", "aborted") and raw["channel_point"] == p["output"]:
                    self.stop(j, "failed", "Lightning Fork reports the splice ended without lock-in.")
                    return
                if last["outcome"] == "locked":
                    tx = j["txid"] = last["txid"]
        if not tx:
            j["message"] = "LND submission unverified. Do not retry."
            return
        if j["kind"] == "open":
            expected = sorted(
                (l["peer"], l["sat"] * 1000) for l in p["legs"] if l["peer"] in j["offered"]
            )
            found = sorted(
                (c["peer"], c["capacity"])
                for c in s.channels.values()
                if c["output"].startswith(tx + ":") and c["confirmed"] and c["usable"]
            )
            if not expected or found != expected:
                return
            j["done"] = len(found)
        elif j["kind"] == "splice":
            c = s.channels.get(p["ids"][0])
            if not (
                c
                and c["confirmed"]
                and c["usable"]
                and c["output"].startswith(tx + ":")
                and c["capacity"] == p["quote"]["capacity"]
            ):
                return
            j["done"] = 1
        else:
            closed = self.client.call("/v1/channels/closed")["channels"]
            if not any(
                c["channel_point"] == p["output"]
                and c["closing_tx_hash"] == tx
                and c["close_type"] == "COOPERATIVE_CLOSE"
                and 0 < int(c["close_height"]) <= s.info["blockheight"]
                for c in closed
            ):
                return
            j["done"] = 1
        t = self.client.transactions.get(tx)
        j["fee"] = int(t["total_fees"]) * 1000 if t and int(t["total_fees"]) > 0 else None
        self.stop(j, "settled", "Confirmed by Lightning Fork.")


def enroll(path, pin, create):
    client = Client(path, pin)
    info = client.identity()
    need(info["synced"], "Wait for chain and graph sync.")
    address = client.call("/v1/newaddress?type=WITNESS_PUBKEY_HASH")["address"] if create else ""
    return dict(
        backend="lnd",
        socket=str(path),
        node=info["id"],
        certificate=client.fingerprint,
        address=address,
        manage_options=False,
        service=None,
    )


def site(cfg, home, checking):
    client = Client(cfg["socket"], cfg["node"])
    need(
        client.fingerprint == cfg["certificate"] and (cfg["address"] or checking),
        "LND certificate or address changed.",
    )
    return LightningManager(client, home, cfg["address"])


def failures(home, node, event=None):
    """Only retain direction, timestamp and a deduplication key for failed forwards."""
    path = home / "forward-failures.sqlite"
    if event is None and not path.exists():
        return []
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS failures(node TEXT,ref TEXT PRIMARY KEY,stamp INTEGER,src TEXT,dst TEXT)"
        )
        db.execute("DELETE FROM failures WHERE stamp<?", (time.time_ns() - 180 * 86400 * 10**9,))
        if event is not None:
            if event.get("event_type") != "FORWARD" or not (
                "forward_fail_event" in event or "link_fail_event" in event
            ):
                return
            key = [node] + [
                event[k]
                for k in (
                    "incoming_channel_id",
                    "incoming_htlc_id",
                    "outgoing_channel_id",
                    "outgoing_htlc_id",
                    "timestamp_ns",
                )
            ]
            ref = hashlib.sha256(json.dumps(key).encode()).hexdigest()
            db.execute(
                "INSERT OR IGNORE INTO failures VALUES(?,?,?,?,?)",
                (node, ref, int(key[-1]), scid(key[1]), scid(key[3])),
            )
            return
        return [
            dict(status="failed", received_time=t / 1e9, in_channel=a, out_channel=b)
            for t, a, b in db.execute("SELECT stamp,src,dst FROM failures WHERE node=?", (node,))
        ]


def watch(home, cfg, server):
    stop = threading.Event()
    close = server.server_close

    def shutdown():
        stop.set()
        close()

    server.server_close = shutdown

    def collect():
        while not stop.is_set():
            try:
                client = site(cfg, home, False).client
                client.identity()
                live=getattr(server,"live",None)

                def observe(e):
                    if stop.is_set():
                        raise ValueError()
                    if live:
                        if not live.stream:live.connected(True)
                        live.observe(e)
                    if e.get("event_type") == "FORWARD" and (
                        "link_fail_event" in e or "forward_fail_event" in e
                    ):
                        failures(home, cfg["node"], e)

                client.call("/v2/router/htlcevents", stream=True, timeout=300, observe=observe)
            except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
                if getattr(server,"live",None):server.live.connected(False)
                stop.wait(10)

    threading.Thread(target=collect, daemon=True).start()
