"""Reviewed commands. Bounded circular retries only after definitive native evidence."""

import fcntl
import json
import re
import secrets
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from graph import allocation, direction, distribute, quote
from native import Snapshot, funding, need, number, point, rejection, txfee


class NotSubmitted(ValueError):
    """Raised only before the native write boundary."""


class Syncing(NotSubmitted):
    """Transient refusal from the pre-dispatch chain check."""


def attribute(m, row):
    index = row.get("erring_index")
    route = m["route"]
    if type(index) is not int or not 0 < index < len(route) - 1:
        return
    hop = route[index]
    expected = int(route[index - 1]["id"] > hop["id"])
    if hop["channel"] == row.get("erring_channel") and row.get("erring_direction") == expected:
        m["edge"] = direction(hop)
        m["diagnostic"] = {
            k: row[k]
            for k in ("erring_index", "erring_channel", "erring_direction", "failcode", "failcodename")
            if k in row
        }


def memory(rows, owner, minutes, now):
    if not minutes:
        return []
    return [
        a
        for j in rows
        if j.get("node") == owner
        for a in j.get("attempts", [])
        if a.get("result") == "failed" and 0 <= now - a["at"] < minutes * 60 and now < a["expires"]
    ]


def fee_eligible(c, safe):
    return c["usable"] or (
        not safe
        and c.get("state") == "CHANNELD_AWAITING_LOCKIN"
        and c.get("confirmed")
        and c.get("online")
        and c.get("policy")
        and not c.get("inflight")
    )


def eligibility(s, k, fees, safe):
    c = s.channels[k]
    if s.excluded.intersection((k, c["peer"], c.get("output"), c.get("scid"))):
        return "protected channel or peer"
    if c.get("inflight"):
        return "funding change in flight"
    if c.get("online") is False:
        return "offline"
    if not (fee_eligible(c, safe) if fees else c["usable"]):
        return c.get("state", "unavailable") + " · requires eligible channel and policy"
    return None


def subset(s, ids, fees, safe):
    allowed, skips = [], []
    for k in ids:
        reason = eligibility(s, k, fees, safe)
        if reason:
            skips.append(dict(id=k, reason=reason))
        else:
            allowed.append(k)
    need(
        len(allowed) >= (1 if fees else 2),
        "Too few eligible channels. Select online, unprotected channels. "
        + (skips[0]["reason"] if skips else ""),
    )
    return allowed, skips


def splice_block(s, c):
    if reason := eligibility(s, c["id"], False, True):
        return reason
    if c.get("state") != "CHANNELD_NORMAL" or not c.get("confirmed") or c.get("closure"):
        return "Wait for a confirmed, normal channel."
    if c.get("htlcs") != 0 or any(x.get("inflight") for x in s.channels.values()):
        return "Wait for HTLCs and funding changes to clear."
    if not c.get("splice_supported") or not any(s.caps.get(k) for k in ("splicein", "spliceout")):
        return "Splicing unavailable on this connection."
    if not re.fullmatch("[0-9a-f]{64}", c["id"]) or not c.get("output") or not c.get("capacity"):
        return "Missing channel funding evidence."
    if not s.rate or s.moves is None:
        return "Missing native fee estimate or chain history."
    return None


def splice_plan(s, args, rows):
    need(set(args) == {"kind", "id", "direction", "sat"}, "Only single-channel wallet splices are supported.")
    key = args["id"]
    need(key in s.channels, "Channel unavailable.")
    c = s.channels[key]
    reason = splice_block(s, c)
    need(not reason, reason)
    need(not any(j["status"] == "pending" for j in rows), "Wait for pending operations.")
    direction = args["direction"]
    need(direction in ("in", "out") and s.caps.get("splice" + direction), "Native splice unavailable.")
    sat = number(args["sat"], 1, 2_100_000_000_000_000)
    # Native splice commands choose inputs and fees internally. Never promise a fixed quote.
    wallet = {}
    if direction == "in":
        need(not s.excluded.intersection(s.wallet), "CLN could select a protected wallet input.")
        wallet = {
            k: v["amount_msat"]
            for k, v in s.wallet.items()
            if v["status"] == "confirmed" and not v["reserved"]
        }
        available = sum(wallet.values())
    else:
        available = c.get("spend") or 0
    need(sat * 1000 < available, "Insufficient funds including mining fees.")
    return dict(
        kind="splice",
        ids=[key],
        peer=c["peer"],
        scid=c["scid"],
        output=c["output"],
        direction=direction,
        sat=sat,
        capacity=c["capacity"],
        available=available,
        rate=s.rate,
        wallet=wallet,
    )


def splice_evidence(j, s):
    """Match the exact predecessor, replacement, principal and native wallet flows."""
    p = j["plan"]
    key = p["ids"][0]
    c = s.channels.get(key)
    if (
        not c
        or c["peer"] != p["peer"]
        or c["state"] != "CHANNELD_NORMAL"
        or c.get("inflight")
        or not c.get("confirmed")
    ):
        return
    new = c.get("output")
    if not new or new == p["output"]:
        return
    txid = new.split(":")[0]
    if j.get("txid", txid) != txid:
        return
    tx = s.txs.get(txid)
    if not tx or not 0 < (tx.get("blockheight") or 0) <= s.info["blockheight"]:
        return
    inputs = [point(x) for x in tx["inputs"]]
    if inputs.count(p["output"]) != 1 or len(set(inputs)) != len(inputs):
        return
    inputs.remove(p["output"])
    values = {txid + ":" + str(x["index"]): x["amount_msat"] for x in tx["outputs"]}
    if len(values) != len(tx["outputs"]) or values.pop(new, None) != c["capacity"]:
        return
    if any(s.coins.get(k, {}).get("amount_msat") != v for k, v in values.items()):
        return
    delta = c["capacity"] - p["capacity"]
    principal = p["sat"] * 1000
    if p["direction"] == "in":
        if (
            delta != principal
            or not inputs
            or any(
                k not in p["wallet"] or s.coins.get(k, {}).get("amount_msat") != p["wallet"][k]
                for k in inputs
            )
        ):
            return
    elif inputs or sum(values.values()) != principal:
        return
    fee = sum(p["wallet"][k] for k in inputs) - sum(values.values()) - delta
    if fee < 0 or fee % 1000:
        return
    return dict(txid=txid, fee=fee, done=1, phase="verified", splice_costs={key: fee})


def close_block(s, c):
    if reason := eligibility(s, c["id"], False, True):
        return reason
    if not s.caps.get("close") or s.moves is None:
        return "Native cooperative close or chain history unavailable."
    if c.get("state") != "CHANNELD_NORMAL" or not c.get("confirmed") or c.get("closure"):
        return "Wait for a confirmed, normal channel."
    if c.get("htlcs") != 0 or c.get("inflight") or c.get("lease"):
        return "Wait for active HTLCs, funding changes or lease expiry."
    if not (re.fullmatch("[0-9a-f]{64}", c["id"]) and c.get("scid")
            and re.fullmatch("[0-9a-f]{64}:[0-9]+", c.get("output") or "")
            and c.get("capacity") and c.get("owned") is not None and c.get("wallet_close")):
        return "Channel funding or wallet destination unverified."
    return None


def close_evidence(j, s):
    p = j["plan"]
    key = p["ids"][0]
    c = s.channels.get(key)
    if c and (c["peer"] != p["peer"] or c["output"] != p["output"] or c["closure"] != "settled"):
        return
    matches = [m for m in s.moves or [] if m.get("account_id") == key and m.get("primary_tag") == "channel_close"
               and m.get("utxo") == p["output"] and not any("splice" in t for t in m.get("extra_tags", []))]
    if len(matches) != 1:
        return
    h = matches[0].get("spending_txid")
    tx = s.txs.get(h)
    if not tx or (j.get("txid") and j["txid"] != h) or (not c and not j.get("mutual")):
        return
    if not (0 < (tx.get("blockheight") or 0) <= s.info["blockheight"]
            and tx["blockheight"] == matches[0].get("blockheight")
            and [point(x) for x in tx["inputs"]] == [p["output"]]):
        return
    outputs = tx["outputs"]
    fee = p["capacity"] - sum(o["amount_msat"] for o in outputs)
    if not outputs or fee < 0 or fee % 1000:
        return
    proceeds = sum(o["amount_msat"] for o in outputs
                   if o.get("scriptPubKey") == p["script"]
                   and s.coins.get(h + ":" + str(o["index"]), {}).get("amount_msat") == o["amount_msat"])
    if p["owned"] and not proceeds:
        return
    return dict(txid=h, mining_fee=fee, proceeds=proceeds, done=1, phase="verified")


def plan(s, args, rows=(), safe=True):
    action = args["kind"]
    if action == "close":
        need(set(args) == {"kind", "id"} and isinstance(args["id"], str) and args["id"] in s.channels,
             "Choose one channel by its full ID.")
        c = s.channels[args["id"]]
        reason = close_block(s, c)
        need(not reason, reason)
        need(not any(j["status"] == "pending" for j in rows), "Wait for pending operations.")
        return dict(kind="close", ids=[c["id"]], peer=c["peer"], scid=c["scid"], output=c["output"],
                    owned=c["owned"], capacity=c["capacity"], address=c["close_address"], script=c["close_script"])
    if action == "splice":
        return splice_plan(s, args, rows)
    if action == "open":
        p = funding(s, args["legs"], args.get("partial", False))
        if len(p["legs"]) > 1:
            p.update(
                connect_seconds=number(args.get("connect_seconds", 5), 1, 20),
                window=number(args.get("window", 100), 10, 150),
            )
        waiting = {c["peer"] for c in s.channels.values() if c.get("state") == "CHANNELD_AWAITING_LOCKIN"}
        need(
            not any(x["peer"] in waiting for x in p["legs"]),
            "A channel to this peer is still awaiting lock-in.",
        )
        return p
    if action == "fees":
        need(s.caps["fees"], "Native setchannel unavailable.")
        ids = args["ids"]
        need(type(ids) is list and ids and len(ids) == len(set(ids)), "Select distinct channels.")
        need(set(ids) <= s.channels.keys(), "Channel inventory changed. Review again.")
        ids, omitted = subset(s, ids, True, safe)
        return dict(
            kind="fees", ids=ids, omitted=omitted, base=number(args["base"]), ppm=number(args["ppm"]), fee=0
        )
    need(action in ("shift", "balance") and s.caps["rebalance"], "Native circular sends unavailable.")
    auto = args.get("auto", False)
    need(type(auto) is bool, "Invalid fee mode.")
    margin = number(args.get("margin", 25), 0, 100) if auto else None
    limit = 2**32 - 1 if auto else number(args["maxfee"])
    graph = s.owner, s.channels, s.edges
    rounds = number(args.get("rounds", 5), 1, 10)
    minutes = number(args.get("memory", 30), 0, 1440)
    minimum = number(args.get("minimum", 10000), 1, 2100000000000000) * 1000
    failures = memory(rows, s.owner, minutes, time.time())
    omitted = []
    selected = []
    if action == "shift":
        amount = number(args["sat"], 1, 2100000000000000) * 1000
        src, dst = args["source"], args["dest"]
        minimum = min(minimum, amount)
        need(
            s.channels[src]["spend"] >= amount and s.channels[dst]["receive"] >= amount,
            "Insufficient endpoint liquidity for requested transfer.",
        )
        m = allocation(
            graph, src, dst, s.channels[src]["spend"], amount, s.excluded, limit, minimum, failures, rounds
        )
        moves, skipped, extra, gap = [m], [], 0, 0
    else:
        selected = args.get("ids")
        if selected is not None:
            need(
                type(selected) is list
                and len(set(selected)) == len(selected) >= 2
                and set(selected) <= s.channels.keys(),
                "Select at least two distinct channels.",
            )
        selected, omitted = subset(s, sorted(s.channels) if selected is None else selected, False, safe)
        moves, skipped, extra, gap = distribute(
            *graph,
            s.excluded,
            number(args["low"]),
            number(args["high"]),
            number(args["target"]),
            limit,
            selected,
            minimum,
            failures,
            rounds,
        )
    fee = sum(m["fee"] for m in moves)
    if auto:
        limit = number((fee * (100 + margin) + 99) // 100)
    return dict(
        seconds=number(args.get("seconds", 300), 10, 900),
        eligible=selected,
        omitted=omitted,
        auto=auto,
        margin=margin,
        kind=action,
        requested_sat=args["sat"] if action == "shift" else None,
        rounds=rounds,
        memory=minutes,
        minimum=minimum,
        adaptive=True,
        moves=moves,
        fee=fee,
        maxfee=limit,
        skipped=skipped,
        surplus=extra,
        shortfall=gap,
        total_sat=sum(m["amount"] for m in moves) // 1000,
    )


def connect(s, rpc, key, timeout=5):
    need(s.caps["connect"] and key in s.peers and key not in s.excluded, "Unknown or protected peer.")
    if key not in s.connected:
        need(s.peers[key]["addresses"], "No address advertised for this node.")
        rpc("connect", id=key, **({"_connect_timeout": timeout} if timeout != 5 else {}))
    peer = next((p for p in rpc("listpeers")["peers"] if p["id"] == key and p["connected"]), None)
    need(peer, "Peer connection unverified.")
    if int(s.info.get("our_features", {}).get("init") or "0", 16) & (1 << 512):
        need(int(peer.get("features") or "0", 16) & (1 << 512), "Peer did not negotiate XBT support.")


def receipt(s, p, txid, offered=None, accepted=None):
    """Match exactly the selected inputs, public funding outputs and wallet change."""
    keys = set(p["inputs"])
    matches = [t for t in s.txs.values() if {point(i) for i in t["inputs"]} == keys]
    if len(matches) != 1:
        return None
    t = matches[0]
    h = t["hash"]
    if txid and txid != h:
        return None
    funded = [
        c for c in getattr(s, "openings", s.channels).values() if (c["output"] or "").startswith(h + ":")
    ]
    approved = {leg["peer"]: leg["sat"] * 1000 for leg in p["legs"]}
    winners = {c["peer"] for c in funded}
    eligible = set(offered) if offered is not None else set(approved)
    if not winners or len(winners) != len(funded) or not winners <= eligible <= approved.keys():
        return None
    if not p.get("partial") and winners != approved.keys():
        return None
    if accepted is not None and winners != set(accepted):
        return None
    if any(
        c["origin"] != "local" or c["private"] is not False or approved[c["peer"]] != c["capacity"]
        for c in funded
    ):
        return None
    if any(c["peer"] in eligible - winners and c["state"] != "CHANNELD_NORMAL" for c in s.channels.values()):
        return None
    outs = {h + ":" + str(o["index"]): o["amount_msat"] for o in t["outputs"]}
    if any(outs.pop(c["output"], None) != c["capacity"] for c in funded):
        return None
    if any(s.coins.get(k, {}).get("amount_msat") != v for k, v in outs.items()):
        return None
    if any(s.coins.get(k, {}).get("amount_msat") != v * 1000 for k, v in p["inputs"].items()):
        return None
    fee = txfee(t, s.coins)
    if fee is None:
        return None
    height = t.get("blockheight")
    confirmed = type(height) is int and 0 < height <= s.info.get("blockheight", height)
    return dict(
        txid=h,
        funded=sorted(winners),
        funded_sat=sum(approved[key] for key in winners) // 1000,
        fee=fee * 1000,
        change=sum(outs.values()),
        waiting=sum(c["state"] == "CHANNELD_AWAITING_LOCKIN" for c in funded),
        activation=bool(
            confirmed
            and all(
                c["state"] in ("CHANNELD_NORMAL", "CHANNELD_AWAITING_LOCKIN") and not c.get("inflight")
                for c in funded
            )
        ),
        settled=bool(confirmed and all(c["state"] == "CHANNELD_NORMAL" for c in funded)),
    )


class Manager:
    def __init__(self, home, rpc, identity, excluded, address):
        self.home = Path(home)
        self.rpc, self.identity, self.excluded, self.address = rpc, identity, excluded, address

    settings = None
    sync = None
    guarded = None

    def submit(self, j, method, *, verify_route=None, **params):
        # The site calls begin only after every local check succeeds.
        def begin():
            if (
                method in ("fundchannel", "multifundchannel", "splicein", "spliceout", "close")
                and time.time() - j["created"] >= 180
            ):
                raise NotSubmitted("Funding review expired")
            if method in ("invoice", "sendpay") and time.monotonic() >= self.deadline:
                raise NotSubmitted("Rebalancing time limit reached")
            j.update(phase="dispatching", method=method)
            if method in ("fundchannel", "multifundchannel"):
                j["message"] = f"Negotiating funding with {len(j['offered'])} peers. Do not retry."

            self.save(j)

        if self.guarded:
            while True:
                try:
                    reply = self.guarded(method, params, begin)
                    break
                except Syncing:
                    if method in ("splicein", "spliceout", "close"):
                        raise
                    if j["phase"] != "prepared":
                        raise ValueError("Uncertain dispatch")
                    # Only the pre-write guard can resume. Never replay a native request.
                    j.update(message="Waiting for chain synchronization before " + method)
                    self.save(j)
                    while True:
                        if (
                            time.monotonic() >= self.deadline
                            or (j["kind"] == "open" and time.time() - j["created"] >= 180)
                            or self.wait_left <= 0
                        ):
                            raise NotSubmitted("Synchronization wait expired")
                        time.sleep(1)
                        self.wait_left -= 1
                        try:
                            if self.sync and self.sync(self.identity()):
                                break
                        except (ValueError, KeyError, OSError) as exc:
                            raise NotSubmitted("Node unavailable during synchronization") from exc
                    try:
                        fresh = self.snapshot()
                        need(fresh.owner == j["node"], "Node changed")
                        self.check_prior(self.prior, fresh)
                        if j["kind"] == "open":
                            need(
                                plan(fresh, j["args"]) == j["plan"] and set(j["offered"]) <= fresh.connected,
                                "Funding terms changed during synchronization",
                            )
                        else:
                            need(
                                verify_route and verify_route(fresh),
                                "Route or limits changed during synchronization",
                            )
                        need(
                            time.monotonic() < self.deadline
                            and (j["kind"] != "open" or time.time() - j["created"] < 180),
                            "Review expired",
                        )
                    except (ValueError, KeyError, OSError) as exc:
                        raise NotSubmitted("Revalidation failed after synchronization") from exc
                    j["message"] = "Synchronized. Continuing verified steps."

        else:
            begin()
            reply = self.rpc(method, **params)
        j.update(phase="submitted")
        self.save(j)
        return reply

    def snapshot(self):
        return Snapshot(self.rpc, self.identity(), self.excluded)

    def save(self, job):
        with self.db:
            self.db.execute("UPDATE jobs SET body=? WHERE id=?", (json.dumps(job), job["id"]))

    def stop(self, j, status, msg):
        j.update(status=status, message=msg)
        self.save(j)
        return self.summary(j)

    @staticmethod
    def summary(j):
        result = {
            k: j[k]
            for k in (
                "id",
                "kind",
                "status",
                "phase",
                "message",
                "created",
                "txid",
                "fee",
                "change",
                "funded_sat",
                "waiting",
                "funded_count",
                "done",
                "count",
                "moved",
                "details",
                "rejections",
                "proceeds",
                "mining_fee",
            )
            if k in j
        }

        p = j.get("plan", {})
        if j["kind"] == "open" and p.get("legs"):
            offered = j.get("offered", [])
            result.update(partial_allowed=p.get("partial", False), offered_count=len(offered))
            # Older receipts retained the one-based CLN destination in the sanitized error only.
            match = re.search(r"CLN multifundchannel .*? · destination ([0-9]+) ·", j.get("message", ""))
            if match and j.get("status") == "failed" and j.get("method") == "multifundchannel":
                ordered = [x["peer"] for x in p["legs"] if x["peer"] in offered]
                leg = int(match[1])
                if 1 <= leg <= len(ordered):
                    result["reported_peer"] = ordered[leg - 1]
        if j["kind"] in ("balance", "shift") and "maxfee" in p:
            complete = (
                j.get("done") == j.get("count") and j.get("count") and j["status"] in ("partial", "settled")
            )
            result.update(maxfee=p["maxfee"], remaining=p["total_sat"] * 1000 - j.get("moved", 0))
            if complete and j["status"] == "partial":
                result.update(status="settled", message="Reviewed transfers completed.")
            if j["kind"] == "balance":
                result["target"] = (
                    "Pending"
                    if j["status"] == "pending"
                    else "No movement"
                    if not j.get("moved")
                    else "Partial"
                    if not complete or max(p["surplus"], p["shortfall"]) >= 1000 or p.get("omitted")
                    else "Met for planned moves"
                )
        return result

    def handle(self, request):
        if request.get("action") == "progress":
            info = self.identity()
            db = sqlite3.connect((self.home / "control.sqlite").as_uri() + "?mode=ro", uri=True)
            try:
                row = db.execute("SELECT body FROM jobs WHERE id=?", (request["id"],)).fetchone()
            finally:
                db.close()
            need(row, "Unknown review")
            j = json.loads(row[0])
            need(j["node"] == info["id"], "Node changed")
            attempts = j.get("attempts", [])
            return dict(
                phase=j.get("phase", "checking"),
                message=j.get("message", "Checking terms"),
                elapsed=max(0, int(time.time() - j.get("started", j["created"]))),
                count=j.get("count", 0),
                done=j.get("done", 0),
                checked=j.get("checked", 0),
                connected=j.get("connected", 0),
                retrying=j.get("retrying", False),
                cycle=attempts[-1]["cycle"] if attempts else 0,
                successes=sum(x["result"] == "settled" for x in attempts),
                failures=sum(x["result"] == "failed" for x in attempts),
                maxfee=j["plan"].get("maxfee"),
                remaining=j["plan"].get("total_sat", 0) * 1000 - j.get("moved", 0),
                fee=j.get("fee", 0),
            )

        with (self.home / "writer.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("Another request is running. The next refresh will check progress.")
            self.db = sqlite3.connect(self.home / "control.sqlite")
            try:
                self.db.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, body TEXT NOT NULL)")
                return self.command(request)
            finally:
                self.db.close()

    def change_safety(self, r, node, safe, state):
        enabled = r["enabled"]
        need(type(enabled) is bool, "Invalid Safe Mode.")
        with self.db:
            if not enabled:
                need(safe, "Safe Mode already off. Refresh.")
                if "id" not in r:
                    token = secrets.token_hex(16)
                    self.db.execute(
                        "INSERT OR REPLACE INTO safety VALUES (?,1,?,?)", (node, token, int(time.time()))
                    )
                    return dict(id=token)
                need(
                    state and state[1] and state[1] == r["id"] and 0 <= time.time() - state[2] < 180,
                    "Confirmation expired. Review again.",
                )
            self.db.execute("INSERT OR REPLACE INTO safety VALUES (?,?,NULL,NULL)", (node, int(enabled)))
            self.db.execute("DELETE FROM jobs WHERE json_extract(body,'$.status')='review'")
            if self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='config_reviews'"
            ).fetchone():
                self.db.execute("DELETE FROM config_reviews WHERE state='review'")
        return dict(safe=enabled)

    def receive_invoice(self, r, owner):
        token = r.get("id")
        need(isinstance(token, str) and re.fullmatch("[0-9a-f]{32}", token), "Invalid invoice request.")
        msat = number(r.get("sat"), 1, 9007199254740) * 1000
        note = r.get("description", "")
        need(isinstance(note, str) and note.isprintable() and len(note) <= 120, "Invalid description.")
        note = note.strip() or "Zeus Lightning payment"
        label = "zc-receive-" + token
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS receive_requests(label TEXT PRIMARY KEY, node TEXT, msat INTEGER, note TEXT)"
        )
        old = self.db.execute("SELECT node,msat,note FROM receive_requests WHERE label=?", (label,)).fetchone()
        need(not old or old == (owner, msat, note), "Invoice request changed. Start a new invoice.")

        def begin():
            with self.db:
                self.db.execute("INSERT INTO receive_requests VALUES (?,?,?,?)", (label, owner, msat, note))

        if not old:
            params = dict(amount_msat=msat, label=label, description=note, expiry=3600)
            if self.guarded:
                self.guarded("invoice", params, begin)
            else:
                begin()
                self.rpc("invoice", **params)
        # A missing reply never authorizes another dispatch for this request.
        matches = self.rpc("listinvoices", label=label)["invoices"]
        need(len(matches) == 1 and matches[0]["label"] == label and matches[0].get("amount_msat") == msat
             and matches[0].get("description") == note, "Invoice unverified. Check recent invoices before creating another.")
        return self.received(matches[0])

    @staticmethod
    def received(i):
        # Expose only customer-facing fields, never preimages or arbitrary RPC output.
        status = i["status"]
        need(status in ("paid", "expired", "unpaid"), "Unknown invoice status.")
        return dict(id=i["label"][11:], status=status, amount=i["amount_msat"],
                    description=i["description"], expires=i["expires_at"],
                    received=i.get("amount_received_msat"), paid=i.get("paid_at"),
                    bolt11=i["bolt11"] if status == "unpaid" else None)

    def command(self, r):
        action = r["action"]
        s = self.snapshot()
        rows = [json.loads(b) for (b,) in self.db.execute("SELECT body FROM jobs ORDER BY rowid DESC")]
        if action == "estimate":
            need(r["args"]["kind"] in ("balance", "shift"), "Only rebalance estimates are supported.")
            p = plan(s, r["args"], rows)
            return {k: p[k] for k in ("fee", "maxfee", "total_sat", "surplus", "shortfall", "requested_sat")}
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS safety(node TEXT PRIMARY KEY, enabled INTEGER NOT NULL, token TEXT, created INTEGER)"
        )
        state = self.db.execute(
            "SELECT enabled,token,created FROM safety WHERE node=?", (s.owner,)
        ).fetchone()
        safe = not state or state[0] != 0
        if action == "safety":
            return self.change_safety(r, s.owner, safe, state)
        pending = []
        blockers = []
        for job in rows:
            if job["status"] != "pending":
                continue
            need(job["node"] == s.owner, "Pending operation belongs to another node.")
            activating = self.reconcile(job, s)
            if job["status"] == "pending":
                pending.append(job)
                if safe or not activating:
                    blockers.append(job)
        if action == "view":
            for j in rows:
                for k, v in j.get("splice_costs", {}).items():
                    if k in s.channels:
                        s.channels[k]["splice_paid"] = s.channels[k].get("splice_paid", 0) + v
                for k, v in j.get("costs", {}).items():
                    if k in s.channels:
                        s.channels[k]["paid"] += v
            locked = {
                k: v for job in pending if job.get("txid") for k, v in job["plan"].get("inputs", {}).items()
            }
            data = s.public(self.address, locked)
            data["history"] = [self.summary(x) for x in rows if x["status"] != "review"][:12]
            data["safe"] = safe
            data["pending"] = bool(blockers)
            data["splicing"] = any(x["kind"] == "splice" for x in pending)
            data["hold"] = blockers[0]["message"] if blockers else None
            data["activating"] = sum(job.get("waiting", 0) for job in pending)
            for c in data.get("channels", []):
                c["close_block"] = "Wait for pending operations." if pending else close_block(s, c)
                c["splice_block"] = "Wait for pending funding." if pending else splice_block(s, c)
                c["fee_eligible"] = not eligibility(s, c["id"], True, safe)
                c["route_eligible"] = not eligibility(s, c["id"], False, safe)
            if self.sync:
                data["sync"] = self.sync(s.info)
            invoices = None
            if self.settings or self.db.execute("SELECT 1 FROM sqlite_master WHERE name='receive_requests'").fetchone():
                try:
                    invoices = self.rpc("listinvoices")["invoices"]
                    recent = [i for i in invoices if re.fullmatch("zc-receive-[0-9a-f]{32}", i.get("label", ""))]
                    data["invoices"] = [self.received(i) for i in reversed(recent[-10:])]
                except (KeyError, ValueError, OSError, TypeError):
                    data["invoices"] = None
            if self.settings:
                data["settings"] = self.settings.view()
                from earnings import earnings

                try:
                    data["earnings"] = earnings(self.rpc, rows, s.owner, s, invoices)
                except (KeyError, ValueError, OSError, TypeError):
                    data["earnings"] = None
            return data
        need(not blockers, "An earlier operation is unresolved. Check its progress before another action.")
        if action == "receive":
            return self.receive_invoice(r, s.owner)
        if self.settings and action in ("setting", "restart"):
            need(not pending, "Wait for funding activation before changing node settings.")
            return self.settings.change(r, s, self.db)
        if action == "connect":
            connect(s, self.rpc, r["peer"])
            return {"message": "Connection verified."}
        need(action in ("review", "execute"), "Unsupported request.")
        if action == "review" and r["args"]["kind"] != "fees":
            need(
                not any(k.startswith("warning") for k in s.info) and (not self.sync or self.sync(s.info)),
                "CLN or chain is synchronizing. No command submitted.",
            )
        if action == "review":
            p = plan(s, r["args"], rows, safe)
            j = dict(
                id=secrets.token_hex(16),
                kind=p["kind"],
                status="review",
                created=int(time.time()),
                args=r["args"],
                plan=p,
                node=s.owner,
            )
            with self.db:
                self.db.execute(
                    "DELETE FROM jobs WHERE json_extract(body,'$.status')='review' AND json_extract(body,'$.created')<?",
                    (time.time() - 180,),
                )
                self.db.execute("INSERT INTO jobs VALUES (?,?)", (j["id"], json.dumps(j)))
            return dict(id=j["id"], plan=p)

        j = next((x for x in rows if x["id"] == r["id"]), None)
        need(
            j and j["status"] == "review" and j["node"] == s.owner and 0 <= time.time() - j["created"] < 180,
            "Review expired or already used. Check the latest result.",
        )
        p = j["plan"]
        if p["kind"] == "close":
            need(set(r) == {"action", "id", "confirm"} and r["confirm"] == "CLOSE", "Type CLOSE to confirm.")
        else:
            need(set(r) == {"action", "id"}, "Only an exact review ID can be executed.")
        need(p == plan(s, j["args"], rows, safe), "Terms changed. Request a new review.")
        j.update(started=int(time.time()))
        self.prior = pending
        self.wait_left = 20
        self.deadline = time.monotonic() + p.get("seconds", p.get("window", 100) + 25)
        if p["kind"] == "open":
            j.update(
                count=len(p["legs"]),
                done=0,
                details=[],
                offered=[],
                checked=0,
                connected=0,
                phase="connecting",
                message="Checking peers",
                retrying=False,
            )
            deadline = time.monotonic() + p.get("window", 100)
            self.save(j)

            def check(key):
                if time.monotonic() > deadline:
                    return "Connection time limit", False
                try:
                    connect(
                        s,
                        self.rpc,
                        key,
                        min(p.get("connect_seconds", 5), max(0.1, deadline - time.monotonic())),
                    )
                except (ValueError, OSError) as exc:
                    msg = str(exc) if isinstance(exc, ValueError) else "Connection interrupted"
                    return msg, isinstance(exc, OSError) or getattr(
                        exc, "code", None
                    ) == 401 or "timed out" in msg or msg == "Peer connection unverified."
                return None, False

            peers = [x["peer"] for x in p["legs"]]
            peers.sort(key=lambda peer: peer not in s.connected)
            errors = {}
            again = []
            # Only peer handshakes run concurrently. All initial attempts precede retries.
            with ThreadPoolExecutor(max_workers=8) as pool:
                for retry in (False, True):
                    if retry and (not again or time.monotonic() >= deadline):
                        break
                    if retry:
                        s = self.snapshot()
                        need(s.owner == j["node"], "Node changed")
                        j.update(retrying=True, message="Rechecking temporary connection failures")
                    tasks = {pool.submit(check, key): key for key in (again if retry else peers)}
                    for task in as_completed(tasks):
                        key = tasks[task]
                        error, temporary = task.result()
                        errors[key] = error
                        if temporary and not retry:
                            again.append(key)
                        j.update(checked=len(errors), connected=sum(v is None for v in errors.values()))
                        self.save(j)
            s = self.snapshot()
            need(
                s.owner == j["node"] and all(self.activation_verified(x, s) for x in pending),
                "Prior funding changed during connection. No funding submitted.",
            )
            for peer in peers:
                error = errors[peer]
                if error or peer not in s.connected:
                    j["details"].append(peer + " · " + (error or "Peer disconnected"))
                else:
                    j["offered"].append(peer)
            if not j["offered"] or (not p["partial"] and j["details"]):
                return self.stop(j, "failed", j["details"][0].rstrip(".") + ". No funding submitted.")
            need(p == plan(s, j["args"], rows, safe), "Input or fee changed while connecting. Review again.")
            need(
                0 <= time.time() - j["created"] < 180,
                "Review expired during connection. No funding submitted.",
            )
        self.identity()
        with self.db:
            self.db.execute(
                "DELETE FROM jobs WHERE json_extract(body,'$.status')='review' AND id!=?", (j["id"],)
            )
        j.update(
            status="pending",
            phase="prepared",
            message="Dispatch started. Awaiting native evidence.",
            done=0,
            fee=0,
            count=len(p.get("moves", p.get("ids", p.get("legs", [])))),
            details=j.get("details", [])
            + [x["id"] + " · skipped · " + x["reason"] for x in p.get("omitted", [])],
            costs={},
        )
        self.save(j)
        try:
            if p["kind"] == "close":
                j.pop("fee")
                j.update(message="Requesting cooperative close. Do not retry.",
                         details=[p["peer"] + " · " + p["scid"] + " · " + p["output"]])
                reply = self.submit(j, "close", id=p["ids"][0], unilateraltimeout=0)
                need(reply.get("type") == "mutual", "Unexpected close result")
                txids = reply.get("txids", [])
                if len(txids) == 1 and re.fullmatch("[0-9a-f]{64}", txids[0]):
                    j["txid"] = txids[0]
                j.update(mutual=True, message="Cooperative close negotiated. Waiting for confirmation.")
                self.save(j)
                return self.summary(j)
            if p["kind"] == "splice":
                return self.splice(j, s)
            if p["kind"] == "open":
                return self.open(j, s)
            if p["kind"] == "fees":
                return self.fees(j, pending, safe)
            return self.pay(j, rows)
        except NotSubmitted as exc:
            j.update(phase="blocked")
            return self.stop(
                j,
                "partial" if j["done"] or j.get("moved") else "blocked",
                str(exc).rstrip(".") + ". Current step was not submitted. Review again when ready.",
            )
        except (ValueError, OSError, KeyError, TimeoutError) as exc:
            j["phase"] = "uncertain"
            reason = str(exc) if isinstance(exc, ValueError) else "Connection or reply incomplete"
            j["message"] = reason.rstrip(".") + ". Checking native outcome. Do not retry."
            self.save(j)
            return self.summary(j)

    def splice(self, j, s):
        p = j["plan"]
        key = p["ids"][0]
        j.update(
            fee=None,
            message="Negotiating splice. Do not retry.",
            details=[f"{p['peer']} · {p['scid']} · splice {p['direction']} · {p['sat']} sat"],
        )
        try:
            reply = self.submit(j, "splice" + p["direction"], channel=key, amount=str(p["sat"]))
        except ValueError as exc:
            # Only a definitive RPC rejection with unchanged native funding can release the job.
            if getattr(exc, "code", None) in (-32601, -32602):
                after = self.snapshot()
                if (
                    after.owner == s.owner
                    and after.wallet == s.wallet
                    and after.txs.keys() == s.txs.keys()
                    and after.channels.keys() == s.channels.keys()
                    and not splice_block(after, after.channels[key])
                    and after.channels[key]["output"] == p["output"]
                    and after.channels[key]["capacity"] == p["capacity"]
                ):
                    return self.stop(j, "failed", str(exc) + " · no native funding change detected.")
            raise
        txid = reply.get("txid") if isinstance(reply, dict) else None
        need(isinstance(txid, str) and re.fullmatch("[0-9a-f]{64}", txid), "Missing splice transaction ID")
        j.update(txid=txid, message="Splice submitted. Waiting for confirmed replacement funding.")
        self.save(j)
        return self.summary(j)

    def open(self, j, s):
        p = j["plan"]
        terms = dict(utxos=list(p["inputs"]), minconf=1, feerate=str(p["rate"]) + "perkw")
        legs = [
            dict(id=x["peer"], amount=x["sat"], announce=True) for x in p["legs"] if x["peer"] in j["offered"]
        ]
        try:
            reply = (
                self.submit(j, "fundchannel", **legs[0], **terms)
                if len(p["legs"]) == 1
                else self.submit(
                    j,
                    "multifundchannel",
                    destinations=legs,
                    minchannels=1 if p["partial"] else len(legs),
                    **terms,
                )
            )
        except ValueError as exc:
            leg = getattr(exc, "leg", None)
            refused = legs[leg - 1]["id"] if type(leg) is int and 1 <= leg <= len(legs) else None
            if diagnostic := getattr(exc, "rejection", None):
                j["rejections"] = [dict(peer=refused, **diagnostic)]
            # Only a native, pre-commit refusal with unchanged coins and channels can unlock.
            if getattr(exc, "stage", None) in ("connect", "fundchannel_start"):
                after = self.snapshot()
                if (
                    s.wallet == after.wallet
                    and s.txs.keys() == after.txs.keys()
                    and s.channels.keys() == after.channels.keys()
                    and all(
                        c["state"] == "CHANNELD_NORMAL"
                        or (
                            c.get("closure") == "settled"
                            and s.channels[k].get("closure") == "settled"
                            and c["output"] == s.channels[k]["output"]
                        )
                        for k, c in after.channels.items()
                    )
                    and all(not c.get("inflight") for c in self.rpc("listpeerchannels")["channels"])
                ):
                    for item in legs:
                        peer = item["id"]
                        reason = (
                            str(exc)
                            if peer == refused
                            else "Unfunded · CLN did not report an individual reason"
                        )
                        j["details"].append(peer + " · " + reason)
                    summary = f"No channels funded. CLN stopped at {exc.stage}."
                    if p["partial"]:
                        summary += " Partial funding was enabled. No accepting subset was returned."
                    return self.stop(j, "failed", summary + " " + str(exc) + " · no input spent or reserved.")
            raise
        j.update(txid=reply["txid"], message="Funding submitted. Waiting for native channel lock-in.")
        if p["partial"]:
            accepted = [c["id"] for c in reply["channel_ids"]]
            failed = reply.get("failed", [])
            results = accepted + [f["id"] for f in failed]
            need(accepted and sorted(results) == sorted(j["offered"]), "Incomplete native batch receipt")
            j["accepted"] = accepted
            for f in failed:
                stage = f.get("method")
                if stage not in ("connect", "fundchannel_start", "fundchannel_complete"):
                    stage = "negotiation"
                error = f["error"] if isinstance(f.get("error"), dict) else {}
                if diagnostic := rejection(error):
                    j.setdefault("rejections", []).append(dict(peer=f["id"], **diagnostic))
                code = error.get("code")
                message = str(error.get("message", "")).lower()
                reason = next(
                    (
                        label
                        for phrase, label in (
                            ("feerate", "fee policy"),
                            ("sat, which is below", "below peer minimum"),
                            ("below minimum", "below peer minimum"),
                            ("too small", "below peer minimum"),
                            ("minimum channel", "below peer minimum"),
                            ("too large", "above peer maximum"),
                            ("timed out", "timeout"),
                            ("disconnected", "disconnected"),
                            ("channel type", "channel type"),
                            ("refused", "refused"),
                            ("reject", "rejected"),
                        )
                        if phrase in message
                    ),
                    "see refusal above" if diagnostic else "reason unavailable",
                )

                j["details"].append(
                    f["id"]
                    + f" · CLN {stage} failed · {reason}"
                    + (f" ({code})" if type(code) is int else "")
                )
        self.save(j)
        self.reconcile(j, self.snapshot())
        return self.summary(j)

    def fees(self, j, pending, safe):
        p = j["plan"]
        for k in p["ids"]:
            if pending:
                fresh = self.snapshot()
                self.check_prior(pending, fresh)
                if k not in fresh.channels or eligibility(fresh, k, True, safe):
                    j["details"].append(k + " · no longer eligible")
                    self.save(j)
                    continue
            j.update(current=k, phase="prepared")
            self.save(j)
            try:
                self.submit(j, "setchannel", id=k, feebase=p["base"], feeppm=p["ppm"], enforcedelay=0)
            except ValueError as exc:
                if hasattr(exc, "code"):
                    j["details"].append(k + " · " + str(exc))
                    del j["current"]
                    j.update(phase="verified")
                    self.save(j)
                    continue
                raise
            if not self.check_fee(j):
                return self.summary(j)
            j["phase"] = "verified"
            self.save(j)
        if j["done"] < j["count"]:
            return self.stop(
                j,
                "partial" if j["done"] else "failed",
                "Some fee changes were refused. Review individual results.",
            )
        return self.stop(j, "settled", "Native fee policies verified.")

    def check_fee(self, j):
        key = j.get("current")
        if not key:
            return True
        ch = next((c for c in self.rpc("listpeerchannels")["channels"] if c.get("channel_id") == key), {})
        x = ch.get("updates", {}).get("local", {})
        if (x.get("fee_base_msat"), x.get("fee_proportional_millionths")) != (
            j["plan"]["base"],
            j["plan"]["ppm"],
        ):
            return False
        j["details"].append(key + " · verified")
        j["done"] += 1
        del j["current"]
        return True

    def pay(self, j, rows):
        p = j["plan"]
        j.update(attempts=[], delivered=[0] * len(p["moves"]))
        recent = memory(rows, j["node"], p["memory"], time.time())
        deadline = self.deadline
        # A round attempts at most one independent payment per approved pair.
        for cycle in range(p["rounds"]):
            before = len(j["attempts"])
            for i, approved in enumerate(p["moves"]):
                left = approved["amount"] - j["delivered"][i]
                if not left:
                    continue
                if time.monotonic() >= deadline:
                    j["details"].append("Execution time limit. Review remaining liquidity.")
                    return self.finish(j)
                src, dst = approved["source"], approved["dest"]
                s = self.snapshot()
                if s.owner != j["node"]:
                    raise NotSubmitted("Node changed")
                self.check_prior([x for x in rows if x["status"] == "pending" and x["id"] != j["id"]], s)

                def requote(s):
                    a, b = s.channels.get(src), s.channels.get(dst)
                    need(a and b and a["usable"] and b["usable"], "Endpoint unavailable.")
                    room, space = a["spend"], b["receive"]
                    if p["kind"] == "balance":
                        target = j["args"]["target"]
                        room = min(room, a["owned"] - a["capacity"] * target // 100)
                        space = min(space, b["capacity"] * target // 100 - b["owned"])
                    failed = [f for f in j["attempts"] if f.get("result") == "failed"]
                    pair = [f for f in j["attempts"] if f["pair"] == i and f["result"] != "prepared"]
                    if len(pair) >= 2 and all(f["result"] == "failed" for f in pair[-2:]):
                        space = min(space, max(p["minimum"], pair[-1]["amount"] // 2))
                    m = quote(
                        (s.owner, s.channels, s.edges),
                        src,
                        dst,
                        room,
                        min(left, space),
                        s.excluded,
                        p["maxfee"] - j["fee"],
                        p["minimum"],
                        recent + failed,
                    )
                    need(
                        m["amount"] <= left and j["fee"] + m["fee"] <= p["maxfee"],
                        "Approved limits exceeded.",
                    )
                    return m

                try:
                    m = requote(s)

                except ValueError as exc:
                    note = (
                        approved["route"][0]["channel"]
                        + " → "
                        + approved["route"][-1]["channel"]
                        + " · "
                        + str(exc)
                    )
                    if note not in j["details"]:
                        j["details"].append(note)
                    continue
                label = "control-" + j["id"] + "-" + str(len(j["attempts"]))
                j["attempts"].append(dict(m, cycle=cycle + 1, pair=i, label=label, result="prepared"))
                j.update(current=i, label=label, phase="prepared", message="Checking circular payment")
                self.save(j)
                inv = self.submit(
                    j,
                    "invoice",
                    verify_route=lambda fresh: requote(fresh) == m,
                    amount_msat=m["amount"],
                    label=label,
                    description="Zeus Control circular payment",
                    expiry=180,
                    cltv=18,
                )
                j["attempts"][-1]["hash"] = inv["payment_hash"]
                j.update(hash=inv["payment_hash"], phase="prepared")
                self.save(j)
                try:
                    self.submit(
                        j,
                        "sendpay",
                        verify_route=lambda fresh: requote(fresh) == m,
                        route=m["route"],
                        payment_hash=j["hash"],
                        payment_secret=inv["payment_secret"],
                        bolt11=inv["bolt11"],
                    )
                    self.rpc("waitsendpay", payment_hash=j["hash"], timeout=12)
                except NotSubmitted:
                    raise
                except ValueError as exc:
                    j["attempts"][-1]["error_fields"] = getattr(exc, "route_error", {})
                    j["failure"] = str(exc)
                    j["message"] = str(exc) + ". Checking native outcome."
                if not self.check_payment(j):
                    self.save(j)
                    return self.summary(j)
                self.save(j)
            if len(j["attempts"]) == before:
                break
        return self.finish(j)

    def check_payment(self, j):
        if "current" not in j:
            return True
        i = j["current"]
        adaptive = bool(j.get("attempts"))
        m = j["attempts"][-1] if adaptive else j["plan"]["moves"][i]
        if adaptive and (m["pair"] != i or m.get("hash") != j.get("hash")):
            return False
        if not j.get("hash"):
            # No send is possible until the invoice hash has been journaled.
            j["details"].append("Interrupted before send.")
        else:
            rows = self.rpc("listsendpays", payment_hash=j["hash"])["payments"]
            inv = self.rpc("listinvoices", label=j["label"])["invoices"]
            if len(rows) != 1 or len(inv) != 1 or inv[0]["payment_hash"] != j["hash"]:
                return False
            row = rows[0]
            if row["payment_hash"] != j["hash"]:
                return False
            path = " → ".join(h["channel"] for h in m["route"])
            if adaptive:
                path = "Round " + str(m["cycle"]) + " · " + path
            if row["status"] == "complete":
                if not (
                    inv[0]["status"] == "paid"
                    and inv[0]["amount_received_msat"] == m["amount"]
                    and row["payment_hash"] == j["hash"]
                    and row["destination"] == j["node"]
                    and row["amount_msat"] == m["amount"]
                    and row["amount_sent_msat"] == m["amount"] + m["fee"]
                ):
                    return False
                j["fee"] += m["fee"]
                j["moved"] = j.get("moved", 0) + m["amount"]
                if adaptive:
                    m["result"] = "settled"
                    j["delivered"][i] += m["amount"]
                    if j["delivered"][i] == j["plan"]["moves"][i]["amount"]:
                        j["done"] += 1
                else:
                    j["done"] += 1
                j["costs"][m["source"]] = j["costs"].get(m["source"], 0) + m["fee"]
                j["details"].append(
                    path + " · " + str(m["amount"] // 1000) + " sat settled · " + str(m["fee"]) + " msat paid"
                )
            elif row["status"] == "failed" and inv[0]["status"] in ("expired", "unpaid"):
                if adaptive:
                    now = time.time()
                    m.update(result="failed", at=now, expires=now + j["plan"]["memory"] * 60)
                    attribute(m, {**row, **m.pop("error_fields", {})})
                reason = (
                    m.get("diagnostic", {}).get("failcodename")
                    or row.get("failcodename")
                    or row.get("failcode")
                    or j.get("failure")
                    or "native refusal"
                )
                j["details"].append(
                    path
                    + " · "
                    + str(m["amount"] // 1000)
                    + " sat · Failed route · "
                    + str(reason)[:100]
                    + (
                        " at " + m["edge"][0] + "/" + str(m["diagnostic"]["erring_direction"])
                        if m.get("diagnostic")
                        else ""
                    )
                    + " · no fee paid"
                )
            else:
                return False
            del j["hash"]
            j.pop("failure", None)
        del j["current"]
        return True

    def finish(self, j):
        incomplete = j["done"] != j["count"]
        if j.get("attempts") is not None:
            for i, move in enumerate(j["plan"]["moves"]):
                sent = j["delivered"][i]
                src, dst = move["route"][0]["channel"], move["route"][-1]["channel"]
                result = "complete" if sent == move["amount"] else "partial" if sent else "unfilled"
                j["details"].append(
                    f"{src} → {dst} · {result} · {sent // 1000} / {move['amount'] // 1000} sat"
                )
            remaining = j["plan"]["total_sat"] * 1000 - j.get("moved", 0)
            j["details"].append(
                f"{len(j['attempts'])} attempts · {remaining // 1000} sat of reviewed amount remaining."
            )
        return self.stop(
            j,
            ("partial" if j["done"] or j.get("moved") else "failed") if incomplete else "settled",
            (
                "Execution time limit reached."
                if any(d.startswith("Execution time limit") for d in j["details"])
                else "Some reviewed steps remain incomplete."
            )
            if incomplete
            else "All reviewed steps verified.",
        )

    @staticmethod
    def opening_evidence(j, s):
        evidence = receipt(s, j["plan"], j.get("txid"), j.get("offered"), j.get("accepted"))
        if (
            evidence
            and all(k not in j or j[k] == evidence[k] for k in ("funded", "funded_sat", "change"))
            and ("change" not in j or j["fee"] == evidence["fee"])
        ):
            return evidence
        return None

    def check_prior(self, pending, s):
        if not all(j["node"] == s.owner and self.activation_verified(j, s) for j in pending):
            raise NotSubmitted("Earlier funding evidence changed")

    def activation_verified(self, j, s):
        return bool((self.opening_evidence(j, s) or {}).get("activation"))

    def reconcile(self, j, s):
        if j.get("phase") == "prepared":
            self.stop(
                j,
                "partial" if j["done"] or j.get("moved") else "blocked",
                "Interrupted before dispatch. Review remaining steps.",
            )
            return
        if j["kind"] == "close":
            if evidence := close_evidence(j, s):
                j.update(evidence)
                self.stop(j, "settled", "Cooperative close confirmed. Funding spend and wallet proceeds verified.")
            elif not j.get("mutual"):
                j["message"] = "Close outcome unverified. Waiting for native evidence. Do not retry."
            return
        if j["kind"] == "splice":
            if evidence := splice_evidence(j, s):
                j.update(evidence)
                self.stop(j, "settled", "Splice confirmed. Channel capacity and wallet flows verified.")
            elif j.get("phase") == "dispatching":
                j["message"] = "Splice outcome unknown. Check native channel state. Do not retry."
            return
        if j["kind"] == "open":
            evidence = self.opening_evidence(j, s)
            if evidence:
                settled = evidence.pop("settled")
                activation = evidence.pop("activation")
                j["funded_count"] = len(evidence["funded"])
                j.update(evidence)
                if settled:
                    j["done"] = len(j["funded"])
                    for peer in j.get("offered", []):
                        if peer in j["funded"]:
                            j["details"].append(peer + " · funded")
                        elif "accepted" not in j:
                            j["details"].append(peer + " · not funded (reply unavailable)")
                    self.stop(
                        j,
                        "settled" if j["done"] == j["count"] else "partial",
                        "Funding, native channels, change and actual mining fee verified.",
                    )
                else:
                    j["done"] = sum(
                        c["state"] == "CHANNELD_NORMAL"
                        for c in getattr(s, "openings", s.channels).values()
                        if (c["output"] or "").startswith(evidence["txid"] + ":")
                    )
                    j["message"] = (
                        f"Funding confirmed. {j['waiting']} of {j['funded_count']} funded channels awaiting lock-in."
                        if activation
                        else "Funding or channel state unconfirmed. Waiting for native evidence."
                    )
                    self.save(j)
                    return activation
            elif j.get("funded"):
                j["message"] = "Funding evidence no longer matches. Do not retry."
                self.save(j)
        elif self.check_fee(j) if j["kind"] == "fees" else self.check_payment(j):
            self.finish(j)
