"""Reviewed commands. Bounded circular retries only after definitive native evidence."""
import decision_trace as audit

from copy import copy
from datetime import datetime
import fcntl
import hashlib
import subprocess
import json
import re
import secrets
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import economics
import advanced_fees
import strategies
import plugins
import native
from graph import Routing, allocation, auto_balance, direction, distribute, quote
from native import MAX_HOURS, MAX_INT, MAX_MINUTES, MAX_POLICY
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
        if a.get("result") in ("failed", "settled") and a.get("at") is not None
        and 0 <= now - a["at"] < minutes * 60 and now < a.get("expires", 0)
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
    if c.get("peer") in getattr(s, "locking_peers", ()):
        return "Peer belongs to an opening awaiting lock-in."
    if reason := eligibility(s, c["id"], False, True):
        return reason
    if c.get("state") != "CHANNELD_NORMAL" or not c.get("confirmed") or c.get("closure"):
        return "Wait for a confirmed, normal channel."
    if c.get("htlcs") != 0 or any(x.get("inflight") and k not in getattr(s, "locking", ())
                                  for k, x in s.channels.items()):
        return "Wait for HTLCs and funding changes to clear."
    if not c.get("splice_supported") or not any(s.caps.get(k) for k in ("splicein", "spliceout")):
        return "Splicing unavailable on this connection."
    if not re.fullmatch("[0-9a-f]{64}", c["id"]) or not c.get("output") or not c.get("capacity"):
        return "Missing channel funding evidence."
    if not s.rate or s.moves is None:
        return "Missing native fee estimate or chain history."
    return None


GROUP_SIZE = 12
SERIES_TTL = 24 * 3600
TICK = object()  # Internal timer only. JSON requests cannot construct this token.


def splice_holds(rows, owner):
    """Derive peer-wide holds from verified journal outcomes, including cancelled series."""
    now = time.time()
    holds, exposures = {}, {}
    def hold(peer, until, reason):
        if until > now and until > holds.get(peer, {}).get("until", 0):
            holds[peer] = dict(until=until, reason=reason)
    for job in rows:
        if job.get("node") != owner or job.get("status") != "failed":
            continue
        if job.get("phase") != "aborted" or not job.get("recovered_at"):
            continue
        start = job["started"]
        until = start + 86400
        rejected = job.get("abort_peers", {})
        for peer, code in rejected.items():
            if code == "incompatible":
                hold(peer, start + 7*86400, "Input type refused")
            else:
                hold(peer, until, {"cooldown":"Too many aborts", "rpc":"Individual splice rejected"}.get(code, "Peer refused splice"))
        if until <= now:
            continue
        peers = {leg["peer"] for leg in job.get("plan", {}).get("replacements", [])}
        for peer in peers:
            if not rejected:
                hold(peer, until, "Unidentified batch refusal")
            exposures.setdefault(peer, []).append(until)
    for peer, ends in exposures.items():
        if len(ends) >= 2:
            hold(peer, sorted(ends)[-2], "Two aborted batches in 24 hours")
    return holds


def batch_history(rows, owner):
    """Last decisive multi-channel result per peer, plus recent reliability signals."""
    observations, failures, limits = {}, {}, {}
    cutoff = time.time() - 7 * SERIES_TTL
    for job in rows:
        if job.get("node") != owner or job.get("kind") != "splice":
            continue
        legs = job.get("plan", {}).get("replacements", [])
        if len(legs) < 2:
            continue
        verified = job.get("status") == "settled" and job.get("phase") == "verified"
        if not verified and not (job.get("status") == "failed" and job.get("recovered_at")
                                 and job.get("phase") in ("aborted", "expired")):
            continue
        at = job["started"]
        for peer in {leg["peer"] for leg in legs}:
            code = job.get("abort_peers", {}).get(peer)
            if verified or code == "incompatible":
                # Prefer refusal on tied timestamps. A later successful batch clears it.
                observations[peer] = max(observations.get(peer, (0, False)), (at, not verified))
            if not verified and at >= cutoff:
                if code:
                    failures[peer] = failures.get(peer, 0) + 1
                if code == "timeout" or job["phase"] == "expired":
                    # An unattributed timeout constrains size without blaming any peer.
                    limits[peer] = min(limits.get(peer, GROUP_SIZE), max(2, len(legs)//2))
    return {peer: ("incompatible" if refused else "proven")
            for peer, (_, refused) in observations.items()}, failures, limits


def mitigation_groups(s, ids, rows, policy, partial, omitted):
    minimum = policy["minimum"]
    history, failures, limits = batch_history(rows, s.owner)
    pools = {"proven": [], "unknown": []}
    for key in ids:
        status = history.get(s.channels[key]["peer"], "unknown")
        if status == "incompatible" or (status == "unknown" and policy["proven_only"]):
            omitted.append(dict(id=key, reason="Prior batch input refusal." if status == "incompatible"
                                else "No verified batch success."))
        else:
            pools[status].append(key)
    groups, labels = [], []
    for label, pool in pools.items():
        if not pool:
            continue
        pool.sort(key=lambda key: failures.get(s.channels[key]["peer"], 0))
        cap = max(minimum, min(limits.get(s.channels[k]["peer"], GROUP_SIZE) for k in pool))
        count = (len(pool) + cap - 1) // cap
        if count * minimum > len(pool):
            count -= 1
            omitted.extend(dict(id=k, reason="Below minimum group size.") for k in pool[count*cap:])
            pool = pool[:count*cap]
        if count:
            size, extra = divmod(len(pool), count)
            for i in range(count):
                n = size + (i < extra)
                groups.append(pool[:n])
                labels.append(label)
                pool = pool[n:]
    need(groups, f"No compatible group meets the {minimum}-channel minimum.")
    need(partial or (not omitted and len(groups) == 1),
         "Allow partial splicing or select one compatible group within the size limits.")
    return groups, labels


def hold_reason(hold):
    if hold:
        return hold["reason"] + time.strftime(" until %Y-%m-%d %H:%M UTC", time.gmtime(hold["until"]))


def group_legs(p):
    if "replacements" in p:
        return p["replacements"]
    return [{k:p[k] for k in ("peer","scid","output","capacity")}]


def group_estimate(p):
    # Single-channel commands choose their own fee. Use a planning estimate only.
    return p["estimate"] if "estimate" in p else ((1100*p["rate"]+999)//1000)*1000


def group_plan(s, ids, direction, sat, rows):
    if len(ids) == 1:
        return splice_plan(s, dict(kind="splice", id=ids[0], direction=direction, sat=sat), rows)
    return batch_plan(s, dict(kind="splice", ids=ids, direction=direction, sat=sat), rows)


def retry_groups(j):
    """Only invoked after full no-spend proof. Never merge separate approvals."""
    q, p = j["queue"], j["plan"]
    rejected = j.get("abort_peers", {})
    if not rejected:
        return 0
    q["blocked"].update(rejected)
    eligible = [(key, leg) for key, leg in zip(p["ids"], p["replacements"], strict=True)
                if leg["peer"] not in q["blocked"] and q["tries"][key] < 2]
    if len(eligible) < q.get("minimum", 1 if q["fallback"] else 2):
        return 0
    if "minimum" in q and "timeout" in rejected.values():
        # Keep a single smaller retry under the same transaction approval.
        limit = max(q["minimum"], len(p["ids"]) // 2)
        if len(eligible) > limit:
            j["details"].extend(key + " · skipped after negotiation timeout"
                                for key, _ in eligible[limit:])
            eligible = eligible[:limit]
    q["sizes"].append(len(eligible))
    q["ids"].extend(key for key, _ in eligible)
    q["legs"].extend(leg for _, leg in eligible)
    j["groups"] += 1
    return len(eligible)


def partial_reason(s, c, direction, sat):
    reason = splice_block(s, c)
    if not reason and c.get("lease"):
        return "Active channel lease."
    if not reason and direction == "out" and sat * 1000 >= (c.get("spend") or 0):
        return "Insufficient spendable balance."
    return reason


def retained_group(s, ids, legs, terms, omitted, holds):
    # Iterate only the approved pairs. Never fill gaps from another group.
    keep = []
    for key, leg in zip(ids, legs, strict=True):
        c = s.channels.get(key)
        if c is None:
            reason = "Channel unavailable."
        else:
            need(all(c.get(k) == leg[k] for k in ("peer", "scid", "output", "capacity")),
                 "Channel funding changed. Request a new review.")
            reason = partial_reason(s, c, terms["direction"], terms["sat"])
            code = terms.get("blocked", {}).get(c["peer"])
            reason = reason or hold_reason(holds.get(c["peer"]))
            if code:
                reason = "Earlier peer refusal in this run."
        if reason:
            omitted.append(dict(id=key, reason=reason))
        else:
            keep.append((key, leg))
    if "minimum" in terms and len(keep) < terms["minimum"]:
        omitted.extend(dict(id=k, reason="Below approved batch minimum.") for k, _ in keep)
        return []
    if len(keep) == 1 and not terms.get("fallback"):
        omitted.append(dict(id=keep[0][0], reason="Only one channel remains. Review separately."))
        return []
    return keep


def narrow_review(s, p, rows):
    omitted = list(p["omitted"])
    if "replacements" not in p:
        single = splice_plan(s, dict(kind="splice", id=p["ids"][0], direction=p["direction"], sat=p["sat"]), rows)
        need(not s.channels[p["ids"][0]].get("lease") and dict(single, partial=True, omitted=omitted) == p,
             "Terms changed. Request a new review.")
        return p
    ids, legs, sizes = [], [], []
    holds = splice_holds(rows, s.owner)
    offset = estimate = 0
    for n in p.get("groups", [len(p["ids"])]):
        part = slice(offset, offset+n)
        offset += n
        kept = retained_group(s, p["ids"][part], p["replacements"][part], p, omitted, holds)
        sizes.append(len(kept))
        if not kept:
            continue
        keys, original = map(list, zip(*kept))
        fresh = group_plan(s, keys, p["direction"], p["sat"], rows)
        need(fresh["rate"] == p["rate"] and fresh["wallet"] == p["wallet"]
             and group_legs(fresh) == original, "Terms changed. Request a new review.")
        ids.extend(keys)
        legs.extend(original)
        estimate += group_estimate(fresh)
    need(ids, "No approved group meets the batch minimum. Nothing submitted."
         if "minimum" in p else "No approved group has two eligible channels left. Nothing submitted.")
    need(offset == len(p["ids"]) and estimate <= p["estimate"], "Terms changed. Request a new review.")
    return dict(p, ids=ids, replacements=legs, omitted=omitted, estimate=estimate,
                total_sat=len(ids)*p["sat"], **({"groups": sizes} if "groups" in p else {}))


def batch_plan(s, args, rows):
    partial = args.get("partial", False)
    adaptive, fallback = args.get("adaptive", False), args.get("fallback", False)
    need(type(adaptive) is bool and type(fallback) is bool and (not adaptive or partial)
         and (not fallback or adaptive), "Invalid retry options.")
    policy = args.get("mitigation")
    if "mitigation" in args:
        need(type(policy) is dict and set(policy) == {"minimum", "proven_only"}
             and type(policy["proven_only"]) is bool and not fallback, "Invalid CLN mitigation settings.")
        number(policy["minimum"], 2, GROUP_SIZE)
    need(type(partial) is bool and set(args) - {"partial","adaptive","fallback","mitigation"} == {"kind", "ids", "direction", "sat"},
         "Invalid splice selection.")
    ids = args["ids"]
    need(s.caps.get("batch_splice"), "This node lacks native batch splicing.")
    need(isinstance(ids, list) and 2 <= len(ids) and
         all(isinstance(k, str) and k in s.channels for k in ids) and len(ids) == len(set(ids)),
         "Choose at least two distinct channels.")
    direction, sat = args["direction"], number(args["sat"], 1, 2_100_000_000_000_000)
    omitted = []
    if partial:
        need(direction in ("in", "out") and s.caps.get("splice" + direction), "Native splice unavailable.")
        need(not any(j["status"] == "pending" for j in rows), "Wait for pending operations.")
        eligible = []
        holds = splice_holds(rows, s.owner)
        for key in ids:
            c = s.channels[key]
            reason = partial_reason(s, c, direction, sat)
            reason = reason or hold_reason(holds.get(c["peer"]))
            if reason:
                omitted.append(dict(id=key, reason=reason))
            else:
                eligible.append(key)
        need(eligible, "No eligible channels. Check peer cooldowns." if policy else
             "No eligible channels. Check peer cooldowns or review individual splices.")
        if not policy and adaptive and len(eligible)==1 and not fallback:
            raise ValueError("Only one eligible channel. Review individually or enable fallback.")
        ids = eligible
        if len(ids) == 1 and not adaptive and not policy:
            single = splice_plan(s, dict(kind="splice", id=ids[0], direction=direction, sat=sat), rows)
            return dict(single, partial=True, omitted=omitted)
    if policy:
        parts, labels = mitigation_groups(s, ids, rows, policy, partial, omitted)
        ids = [k for part in parts for k in part]
    if adaptive or (partial and (policy or len(ids) > GROUP_SIZE)):
        if not policy:
            count = (len(ids) + GROUP_SIZE - 1) // GROUP_SIZE
            size, extra = divmod(len(ids), count)
            starts = [i*size + min(i, extra) for i in range(count+1)]
            parts = [ids[a:b] for a,b in zip(starts, starts[1:])]
        groups = [group_plan(s, part, direction, sat, rows) for part in parts]
        legs = [leg for g in groups for leg in group_legs(g)]
        need(len({x["output"] for x in legs}) == len(ids), "Duplicate funding input.")
        total = number(sat * len(ids), 1, 2_100_000_000_000_000)
        estimate = sum(group_estimate(g) for g in groups)
        if direction == "in":
            need(sum(groups[0]["wallet"].values()) >= total * 1000 + estimate,
                 "Insufficient confirmed funds for all groups and estimated fees.")
        max_transactions = len(groups) if policy else (len(ids) if fallback else len(ids)//2)
        return dict(kind="splice", partial=True, omitted=omitted, direction=direction, ids=ids,
                    sat=sat, replacements=legs, total_sat=total, estimate=estimate, rate=s.rate,
                    groups=[len(g["ids"]) for g in groups], wallet=groups[0]["wallet"],
                    **(dict(minimum=policy["minimum"], cohorts=labels) if policy else {}),
                    **(dict(adaptive=True, fallback=fallback, max_transactions=max_transactions)
                       if adaptive else {}))
    legs = []
    for key in ids:
        c = s.channels[key]
        try:
            leg = splice_plan(s, dict(kind="splice", id=key, direction=direction, sat=sat), rows)
            need(not c.get("lease"), "Active channel lease.")
        except ValueError as exc:
            raise ValueError(f"{c.get('alias') or key[:12]} · {exc}") from None
        legs.append({k: leg[k] for k in ("peer", "scid", "output", "capacity")})
    need(len({x["output"] for x in legs}) == len(ids), "Duplicate funding input.")
    rate = number(s.rate, 1)
    total = number(sat * len(ids), 1, 2_100_000_000_000_000)
    wallet = leg["wallet"]
    # One 2-of-2 input and one replacement funding output per channel.
    weight = 42 + (388 + 172) * len(ids) + 172
    if direction == "in":
        available = 0
        for value in sorted(wallet.values(), reverse=True):
            available += value
            weight += 273
            if available >= (total + (weight * rate + 999)//1000)*1000:
                break
    fee = (weight * rate + 999)//1000
    if direction == "in":
        need(sum(wallet.values()) >= (total + fee)*1000, "Insufficient confirmed wallet funds for batch.")
    else:
        need(total >= fee + 546, "Withdrawal too small after estimated fees.")
    return dict(kind="splice", ids=ids, replacements=legs, sat=sat, direction=direction,
                **(dict(partial=True, omitted=omitted) if partial else {}),
                **(dict(minimum=policy["minimum"], cohorts=labels) if policy else {}),
                total_sat=total, wallet=wallet, rate=rate, estimate=fee*1000)


def readiness_timeout(lines, legs, started):
    """Match one incomplete CLN readiness sequence and a local timeout on it."""
    waiting = [leg["peer"] for leg in legs]
    ready = set()
    expired = False
    for line in lines:
        elapsed = datetime.fromisoformat(line.split(" ", 1)[0].replace("Z", "+00:00")).timestamp() - started
        if elapsed < 0 or elapsed > 900:
            return False
        if "Finished processing confirmed stfu" in line:
            if elapsed > 180:
                return False
            match = re.fullmatch(
                r"\S+ INFO +([0-9a-f]{66})-chan#(\d+): Finished processing confirmed stfu, "
                r"channel_id count: (\d+), results count: (\d+)", line)
            if not match:
                return False
            peer, channel, left, count = match.groups()
            if (expired or peer not in waiting or (peer, channel) in ready
                    or int(left) != len(waiting) - 1 or int(count) != len(ready) + 1):
                return False
            waiting.remove(peer)
            ready.add((peer, channel))
        else:
            match = re.fullmatch(
                r"\S+ INFO +([0-9a-f]{66})-chan#(\d+): Peer transient failure in "
                r"CHANNELD_NORMAL: channeld sent STFU mode timed out\.", line)
            if match and match.groups() in ready and elapsed >= 600:
                expired = True
    return expired and bool(waiting)


def native_refusal(j):
    return j.get("phase") == "aborted" or (j.get("phase") == "uncertain" and
            j.get("message", "").startswith("CLN dev-splice (-32602)"))


def negotiation_aborted(lines, plan, started, findings=None):
    """Match the whole ready set and terminal events, never an RPC error alone."""
    ids = plan["ids"]
    legs = plan["replacements"]
    peers = [x["peer"] for x in legs]
    abort_keys = set()
    ready, remote, local, lost, noop = set(), set(), set(), set(), set()
    for line in lines:
        match = re.fullmatch(r"(\S+) INFO +([0-9a-f]{66})(-channeld)?-chan#(\d+): (.*)", line)
        if not match:
            return False
        stamp, peer, child, num, event = match.groups()
        elapsed = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() - started
        if not 0 <= elapsed <= 360:
            return False
        key = peer, num
        ack = re.fullmatch(r"Finished processing confirmed stfu, channel_id count: (\d+), results count: (\d+)", event)
        if ack:
            if (child or key in ready or peer not in peers or
                    tuple(map(int, ack.groups())) != (len(peers)-1, len(ready)+1)):
                return False
            peers.remove(peer)
            ready.add(key)
            continue
        # A ready peer can disconnect while others are still entering quiescence.
        if key not in ready or not child or (peers and event != "Peer connection lost"):
            return False
        # The reason is peer-controlled text. Only CLN's event and channel
        # identity are evidence. Never interpret or replay the reason.
        abort = re.fullmatch(r"Peer initiated tx_abort for reason: ABORT channel ([0-9a-f]{64}): [^\r\n]*", event)
        if abort:
            cid = abort[1]
            if key in local or key in noop:
                return False
            if cid not in ids or legs[ids.index(cid)]["peer"] != peer or cid in remote:
                return False
            if findings is not None:
                # Store only bounded classifications, never remote text.
                reason = event.split(": ", 2)[-1].lower()
                code = ("cooldown" if reason.startswith("too_many_aborts") else
                        "incompatible" if reason.startswith("input type refused:") else
                        "timeout" if reason.startswith("timeout:") else "refused")
                if peer not in findings or code == "cooldown":
                    findings[peer] = code
            remote.add(cid)
            abort_keys.add(key)
            local.add(key)
        elif event == "We got TX_ABORT ack, now telling master about it":
            local.add(key)
        elif event == "Peer connection lost":
            lost.add(key)
        elif event == "Abort requested with no splice in progress":
            if (key not in lost and key not in abort_keys) or key in noop:
                return False
            noop.add(key)
        else:
            return False
    # A disconnect alone proves nothing. Require a later no-splice response
    # for the same channel and explicit aborts from the rest of the group.
    disconnect_abort = bool(local and noop) and lost == noop and local.isdisjoint(noop)
    return (bool(remote) or disconnect_abort) and not peers and ready == local | (lost & noop)


def original_batch_intact(j, s):
    p = j["plan"]
    wallet = j.get("recovery_wallet", p["wallet"] if p["direction"] == "in" else None)
    if wallet is None:
        return False
    ids, legs = p["ids"], p["replacements"]
    if len(ids) < 2 or len(set(ids)) != len(ids) or len(ids) != len(legs):
        return False
    for key, leg in zip(ids, legs):
        c = s.channels.get(key)
        if (not c or c["state"] != "CHANNELD_NORMAL" or not c["online"] or not c["confirmed"]
                or c["inflight"] or c.get("closure") or any(c[k] != leg[k] for k in
                ("peer", "scid", "output", "capacity"))):
            return False
    if any(v["reserved"] or v["status"] != "confirmed" for v in s.wallet.values()):
        return False
    if {k: v["amount_msat"] for k, v in s.wallet.items()} != wallet:
        return False
    original = {leg["output"] for leg in legs} | set(wallet)
    return (len(original) == len(ids) + len(wallet) and
            not any(point(i) in original for tx in s.txs.values() for i in tx["inputs"]))


def batch_evidence(j, s, *, locking=False):
    """Require one confirmed transaction with exactly the reviewed replacements."""
    p = j["plan"]
    ids, legs = p["ids"], group_legs(p)
    if len(legs) != len(ids) or len(set(ids)) != len(ids):
        return
    txid = j.get("txid")
    delta = p["sat"] * 1000 * (1 if p["direction"] == "in" else -1)
    replacements = {}
    for key, leg in zip(ids, legs):
        c = s.channels.get(key)
        if not c or c["peer"] != leg["peer"] or c.get("closure") or not c.get("confirmed"):
            return
        if locking and c["state"] == "CHANNELD_AWAITING_SPLICE":
            candidate = getattr(s, "splice_candidates", {}).get(key, {})
            index = candidate.get("funding_outnum")
            if (not c.get("inflight") or c["output"] != leg["output"] or c["capacity"] != leg["capacity"]
                    or candidate.get("funding_txid") != txid or type(index) is not int or index < 0
                    or candidate.get("splice_amount") != p["sat"]
                    or candidate.get("total_funding_msat") != leg["capacity"] + delta):
                return
            new = f"{txid}:{index}"
        else:
            if (c["state"] != "CHANNELD_NORMAL" or c.get("inflight")
                    or c["capacity"] != leg["capacity"] + delta):
                return
            new = c.get("output")
        if not new or new == leg["output"] or new in replacements:
            return
        txid = txid or new.split(":")[0]
        if not new.startswith(txid + ":"):
            return
        replacements[new] = leg["capacity"] + delta
    tx = s.txs.get(txid)
    if not tx or not 0 < (tx.get("blockheight") or 0) <= s.info["blockheight"]:
        return
    old = {leg["output"] for leg in legs}
    inputs = {point(x) for x in tx["inputs"]}
    if len(old) != len(ids) or not old <= inputs or len(inputs) != len(tx["inputs"]):
        return
    wallet_inputs = inputs - old
    if any(k not in p["wallet"] or s.coins.get(k, {}).get("amount_msat") != p["wallet"][k]
           for k in wallet_inputs):
        return
    values = {txid + ":" + str(x["index"]): x["amount_msat"] for x in tx["outputs"]}
    if len(values) != len(tx["outputs"]) or any(values.pop(k, None) != v for k, v in replacements.items()):
        return
    if any(s.coins.get(k, {}).get("amount_msat") != v for k, v in values.items()):
        return
    if (delta > 0 and not wallet_inputs) or (delta < 0 and (wallet_inputs or not sum(values.values()))):
        return
    fee = sum(p["wallet"][k] for k in wallet_inputs) - sum(values.values()) - delta * len(ids)
    if fee < 0 or fee % 1000:
        return
    if locking:
        # Funding proof only. Never return settlement fields before mutual lock-in.
        return values
    share, remainder = divmod(fee // 1000, len(ids))
    costs = {k: (share + (i < remainder)) * 1000 for i, k in enumerate(sorted(ids))}
    return dict(txid=txid, fee=fee, done=len(ids), phase="verified", splice_costs=costs)


def splice_plan(s, args, rows):
    if "ids" in args:
        return batch_plan(s, args, rows)
    need(set(args) == {"kind", "id", "direction", "sat"}, "Only single-channel wallet splices are supported.")
    key = args["id"]
    need(key in s.channels, "Channel unavailable.")
    c = s.channels[key]
    reason = splice_block(s, c) or hold_reason(splice_holds(rows, s.owner).get(c["peer"]))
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
        **({"quote":s.estimate(key,direction,sat,s.rate)} if s.caps.get("lnd") else {}),
        available=available,
        rate=s.rate,
        wallet=wallet,
    )


def splice_evidence(j, s):
    """Match the exact predecessor, replacement, principal and native wallet flows."""
    p = j["plan"]
    if "replacements" in p:
        return batch_evidence(j, s)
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


def recovery_block(s, c, safe):
    if safe:
        return "Force closure requires Safe Mode off."
    if s.caps.get("lnd") or not s.caps.get("close") or s.moves is None:
        return "CLN close and chain history required."
    if (c.get("state") != "CHANNELD_NORMAL" or c.get("closure") or not c.get("confirmed")
            or c.get("lease") or c.get("inflight") or not c.get("wallet_close")
            or not c.get("close_address") or not c.get("close_script")
            or not re.fullmatch("[0-9a-f]{64}", c["id"])
            or not re.fullmatch("0[23][a-f0-9]{64}", c["peer"])
            or not re.fullmatch("[0-9]+x[0-9]+x[0-9]+", c.get("scid") or "")
            or not re.fullmatch("[0-9a-f]{64}:[0-9]+", c.get("output") or "")
            or not c.get("capacity") or not c.get("owned")
            or not re.fullmatch("[0-9a-f]{64}", c.get("commitment") or "")
            or type(c.get("delay")) is not int or c["delay"] < 0
            or type(c.get("commitment_fee")) is not int or c["commitment_fee"] < 0):
        return "Channel, commitment or local wallet unverified."
    if c.get("online") is not False or c["peer"] in s.connected:
        return "Peer connected. Wait for settlement or use cooperative close."
    if c.get("recovery_protected") or c["output"] in s.excluded:
        return "Protected channel."
    isolated = c.get("pending_transfer") and c.get("htlcs") == 1
    if not isolated and (c.get("htlcs") != 0 or s.excluded.intersection((c["id"], c["peer"], c["scid"]))):
        return "Unverified payment or protected channel."
    if any(point(i) == c["output"] for t in s.txs.values() for i in t.get("inputs", [])):
        return "Funding spend already seen."
    return None


def recovery_spend(s, p):
    moves = [m for m in s.moves or [] if m.get("account_id") == p["ids"][0]
             and m.get("primary_tag") == "channel_close" and m.get("utxo") == p["output"]]
    if len(moves) != 1 or any("splice" in t for t in moves[0].get("extra_tags", [])):
        return
    txid = moves[0].get("spending_txid")
    tx = s.txs.get(txid, {})
    if (txid and 0 < (tx.get("blockheight") or 0) <= s.info["blockheight"]
            and tx["blockheight"] == moves[0].get("blockheight")
            and [point(x) for x in tx.get("inputs", [])] == [p["output"]]):
        return txid


def recovery_status(s, j):
    p = j["plan"]
    txid = recovery_spend(s, p)
    result = dict(scid=p["scid"], delay=p["delay"], txid=txid or j.get("txid"),
                  confirmed=None, receipts=0, available=0)
    if not txid:
        return result
    result["confirmed"] = s.txs[txid]["blockheight"]
    result["local_commitment"] = txid == p.get("commitment")
    # Follow only single-source spends. Stop at wallet outputs to avoid
    # counting a later withdrawal's change or unrelated batched inputs.
    children = {}
    for key, tx in s.txs.items():
        if len(tx.get("inputs", [])) == 1 and 0 < (tx.get("blockheight") or 0) <= s.info["blockheight"]:
            children[point(tx["inputs"][0])] = key
    todo, seen = [txid], set()
    while todo:
        key = todo.pop()
        if key in seen:
            continue
        seen.add(key)
        for out in s.txs[key].get("outputs", []):
            ref = key + ":" + str(out["index"])
            coin = s.coins.get(ref)
            if coin is None:
                if ref in children:
                    todo.append(children[ref])
                continue
            if (coin.get("amount_msat") == out["amount_msat"] and coin.get("status") in ("confirmed", "spent")
                    and coin.get("blockheight") == s.txs[key]["blockheight"]):
                result["receipts"] += out["amount_msat"]
                if coin["status"] == "confirmed" and not coin.get("reserved") and ref not in children:
                    result["available"] += out["amount_msat"]
    return result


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


def opening_diagnostic(d):
    """Recover previously unparsed units without rewriting the journal or renewing expiry."""
    if "minimum_sat" in d or not d.get("reason"):
        return d
    parsed = rejection({"message": d["reason"]})
    if "minimum_sat" not in parsed:
        return d
    return dict(d, minimum_sat=parsed["minimum_sat"], usable=parsed["usable"])


def local_capacity_refusal(d):
    return (d.get("usable") is True and
            str(d.get("reason", "")).startswith(
                "Not opening because if they used the same setting as us channel capacity with funding "))


def opening_minimums(rows, owner):
    """Use only attributed native opening diagnostics. Read the full journal, newest first."""
    now = time.time()
    limits = {}
    for job in rows:
        if job.get("kind") != "open" or job.get("node") != owner or job.get("status") == "review":
            continue
        offered = job.get("offered", [])
        for d in job.get("rejections", []):
            peer = d.get("peer")
            if not peer and len(offered) == 1 and job.get("method") == "fundchannel":
                peer = offered[0]
            at = d.get("at") or job.get("started") or job.get("created")
            if not peer or peer not in offered or peer in limits or not at or not 0 <= now-at < 7*86400:
                continue
            d = opening_diagnostic(d)
            if local_capacity_refusal(d):
                continue
            value = d.get("minimum_sat")
            if type(value) is not int or not 0 < value <= 2_100_000_000_000_000:
                continue
            limits[peer] = dict(minimum_sat=value, usable=d.get("usable") is True, expires=at+7*86400)
    return limits


def opening_plan(s, args, rows):
    legs, partial = args["legs"], args.get("partial", False)
    override = args.get("override_minimum", False)
    need(type(override) is bool, "Invalid minimum override.")
    need(type(legs) is list and legs, "Choose at least one peer.")
    need(type(partial) is bool and (not partial or len(legs)>1), "Partial funding requires a batch.")
    limits = opening_minimums(rows, s.owner)
    below, eligible = [], []
    for leg in legs:
        need(type(leg) is dict and leg.keys() == {"peer", "sat"}, "Invalid destination.")
        peer = leg["peer"]
        limit = limits.get(peer)
        if limit and number(leg["sat"], 1, 2_100_000_000_000_000) < limit["minimum_sat"]:
            below.append(dict(peer=peer, **limit))
            if not override:
                continue
        eligible.append(leg)
    if not eligible:
        raise ValueError(f'Below the remembered peer minimum ({below[0]["minimum_sat"]:,} sat). '
                         'Increase the amount or tick Override minimum for this review.' if len(legs)==1 else
                         'All selected peers exceed this amount. Increase it or tick Override minimum.')
    if s.caps.get("lnd") and len(legs)>1:
        need(len(eligible)>=2, "LND batches require at least two eligible peers.")
    p = funding(s, eligible, partial and len(eligible)>1)
    if below:
        p["below_minimum"] = below
        p["override_minimum"] = override
    return p


@audit.planned
def plan(s, args, rows=(), safe=True):
    audit.manual_inputs(s,args)
    action = args["kind"]
    if action == "close":
        force = args.get("force") is True
        need(set(args) == ({"kind", "id", "force"} if force else {"kind", "id"})
             and isinstance(args["id"], str) and args["id"] in s.channels,
             "Choose one channel by its full ID.")
        c = s.channels[args["id"]]
        reason = recovery_block(s, c, safe) if force else close_block(s, c)
        need(not reason, reason)
        need(not any(j["status"] == "pending" for j in rows), "Wait for pending operations.")
        return dict(kind="close", ids=[c["id"]], peer=c["peer"], scid=c["scid"], output=c["output"],
                    owned=c["owned"], capacity=c["capacity"], address=c["close_address"], script=c["close_script"],
                    **(dict(force=True, commitment=c["commitment"], commitment_fee=c["commitment_fee"], delay=c["delay"],
                            transfer=c.get("pending_transfer")) if force else {}))
    if action == "splice":
        if "override_hold" in args:
            need(args["override_hold"] is True and "ids" not in args and args.get("id") in s.channels,
                 "Only one manually reviewed splice can override a cooldown.")
            peer = s.channels[args["id"]]["peer"]
            hold = splice_holds(rows, s.owner).get(peer)
            need(hold, "Cooldown changed. Review again.")
            # Ignore failed entries only for this reviewed single. Preserve every pending guard.
            single = splice_plan(s, {k:v for k,v in args.items() if k != "override_hold"},
                                 [j for j in rows if j["status"] != "failed"])
            return dict(single, override_hold=hold)
        return splice_plan(s, args, rows)
    if action == "open":
        p = opening_plan(s, args, rows)
        if len(p["legs"]) > 1:
            p.update(
                connect_seconds=number(args.get("connect_seconds", 5), 1, 20),
                window=number(args.get("window", 100), 10, 150),
            )
        waiting = {c["peer"] for c in s.channels.values()
                   if c.get("state") in ("CHANNELD_AWAITING_LOCKIN", "DUALOPEND_AWAITING_LOCKIN", "CHANNELD_AWAITING_SPLICE")}
        need(
            not any(x["peer"] in waiting for x in p["legs"]),
            "A channel to this peer is still awaiting lock-in or splice completion.",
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
    automatic = args.get("auto_target", False)
    need(type(automatic) is bool and (not automatic or action == "balance"), "Invalid target mode.")
    balance = None
    auto = args.get("auto", False)
    need(type(auto) is bool, "Invalid fee mode.")
    margin = number(args.get("margin", 25), 0, MAX_INT) if auto else None
    limit = MAX_INT if auto else number(args["maxfee"], 0, MAX_INT)
    channel_limit = args.get("channel_limit", 5000)
    max_ppm = args.get("max_ppm", 150)
    if channel_limit is not None:
        channel_limit = number(channel_limit, 0, MAX_INT)
    if max_ppm is not None:
        max_ppm = number(max_ppm, 0, MAX_INT)
    verify_seconds = number(args.get("verify_seconds", 30), 1, MAX_INT)
    graph = s.owner, s.channels, s.edges
    rounds = number(args.get("rounds", 5), 1, MAX_INT)
    minutes = number(args.get("memory", 30), 0, MAX_MINUTES)
    minimum = number(args.get("minimum", 10000), 1, 2100000000000000) * 1000
    priority = args.get("priority", "reliable")
    exclude_failed = args.get("exclude_failed", True)
    auto_time = args.get("auto_time", False)
    need(priority in ("reliable", "cheapest"), "Choose a routing priority.")
    need(type(exclude_failed) is bool and type(auto_time) is bool, "Invalid routing options.")
    routing = dict(priority=priority, exclude_failed=exclude_failed,
                   retry_pct=number(args.get("retry_pct", 25), 1, 99))
    failures = Routing(memory(rows, s.owner, minutes, time.time()), **routing)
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
        audit.inputs_for_shift(s,args,s.channels[src]["spend"],amount,limit)
        m = allocation(
            graph, src, dst, s.channels[src]["spend"], amount, s.excluded,
            limit if channel_limit is None else min(limit, channel_limit), minimum, failures, rounds, max_ppm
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
        excluded_peers = rebalance_exclusions(args)
        candidates = sorted(s.channels) if selected is None else selected
        selected, omitted = subset(s, [k for k in candidates if s.channels[k]["peer"] not in excluded_peers],
                                   False, safe)
        if automatic:
            balance = auto_balance(s.channels, selected, number(args["low"]), number(args["high"]))
        moves, skipped, extra, gap = distribute(
            *graph,
            s.excluded | excluded_peers,
            number(args["low"]),
            number(args["high"]),
            balance["target"] if automatic else number(args["target"]),
            limit,
            selected,
            minimum,
            failures,
            rounds,
            channel_limit=channel_limit, max_ppm=max_ppm,
            limits=balance["limits"] if automatic else None,
        )
    fee = sum(m["fee"] for m in moves)
    if auto:
        limit = min(MAX_INT, (fee * (100 + margin) + 99) // 100)
    return dict(
        routing=routing,
        auto_time=auto_time,
        seconds=min(900, max(600, len(moves) * rounds * 3)) if auto_time else number(args.get("seconds", 600), 1, MAX_INT),
        **({"auto_balance": balance} if automatic else {}),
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
        channel_limit=channel_limit,
        max_ppm=max_ppm,
        verify_seconds=verify_seconds,
        skipped=skipped,
        surplus=extra,
        shortfall=gap,
        total_sat=sum(m["amount"] for m in moves) // 1000,
    )


def connect(s, rpc, key, timeout=5, *, recovery=False):
    need(s.caps["connect"] and key in s.peers and (key not in s.excluded or recovery), "Unknown or protected peer.")
    if key not in s.connected:
        need(s.peers[key]["addresses"], "No address advertised for this node.")
        rpc("connect", id=key, **({"_connect_timeout": timeout} if timeout != 5 else {}))
    peer = next((p for p in rpc("listpeers")["peers"] if p["id"] == key and p["connected"]), None)
    need(peer, "Peer connection unverified.")
    if int(s.info.get("our_features", {}).get("init") or "0", 16) & (1 << 512):
        need(int(peer.get("features") or "0", 16) & (1 << 512), "Peer did not negotiate XBT support.")


def joint_funding(s, p, tx, funded, approved, remaining):
    """Prove our debit from CLN wallet records independently of remote inputs and change."""
    h, height = tx["hash"], tx.get("blockheight")
    if not (type(height) is int and 0 < height <= s.info["blockheight"] and s.moves):
        return
    inputs = {point(i) for i in tx["inputs"]}
    if inputs.intersection(s.coins) != set(p["inputs"]):
        return
    moves = [m for m in s.moves if m.get("spending_txid") == h or
             (not m.get("spending_txid") and m["utxo"].startswith(h + ":"))]
    if any(m.get("blockheight") != height or any("splice" in t for t in m.get("extra_tags", []))
           for m in moves):
        return
    # Every local input, change output and funding output must match one ledger entry.
    spent = {k: v * 1000 for k, v in p["inputs"].items()}
    change = {k: v for k, v in remaining.items() if k in s.coins}
    if any(s.coins[k].get("amount_msat") != v for k, v in change.items()):
        return
    opened = {c["output"]: c for c in funded}
    remote = 0
    for m in moves:
        tag, key = m["primary_tag"], m["utxo"]
        if tag == "channel_open":
            c = opened.pop(key, None)
            if not c or c.get("opener") != "local" or c.get("lease") or c.get("pushed") != 0:
                return
            local, other = approved[c["peer"]], c.get("remote_funds")
            if not (type(other) is int and other >= 0 and other % 1000 == 0
                    and c.get("local_funds") == local and local + other == c["capacity"]
                    and m.get("account_id") == c["id"] and m.get("peer_id") == c["peer"]
                    and "opener" in m.get("extra_tags", []) and m.get("credit_msat") == local
                    and m.get("output_msat") == c["capacity"] and m.get("debit_msat") == 0):
                return
            remote += other
        elif m.get("account_id") == "wallet" and tag in ("withdrawal", "deposit"):
            debit = tag == "withdrawal"
            value = (spent if debit else change).pop(key, None)
            if (not value or m.get("output_msat") != value
                    or m.get("debit_msat") != (value if debit else 0)
                    or m.get("credit_msat") != (0 if debit else value)):
                return
        else:
            return
    if spent or change or opened or not remote:
        return
    returned = sum(v for k, v in remaining.items() if k in s.coins)
    fee = sum(p["inputs"].values()) * 1000 - returned - sum(approved[c["peer"]] for c in funded)
    # Allow sub-dust change to be folded into the fee. Larger discrepancies
    # require investigation and cannot release the pending operation.
    if fee < 0 or fee % 1000 or fee > p["fee"] + 546000:
        return
    return dict(fee=fee, change=returned, peer_funded_sat=remote // 1000)


def receipt(s, p, txid, offered=None, accepted=None):
    """Match exactly the selected inputs, public funding outputs and wallet change."""
    keys = set(p["inputs"])
    dual = p.get("dual_fund") is True and not s.caps.get("lnd")
    matches = [t for t in s.txs.values() if keys <= {point(i) for i in t["inputs"]}]
    if len(matches) != 1:
        return None
    t = matches[0]
    h = t["hash"]
    inputs = [point(i) for i in t["inputs"]]
    joint = set(inputs) != keys
    if len(set(inputs)) != len(inputs) or (joint and not dual):
        return None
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
    if any(c["private"] is not False for c in funded):
        return None
    if not joint and any(c["origin"] != "local" or approved[c["peer"]] != c["capacity"] for c in funded):
        return None
    if any(c["peer"] in eligible - winners and c["state"] != "CHANNELD_NORMAL" for c in s.channels.values()):
        return None
    outs = {h + ":" + str(o["index"]): o["amount_msat"] for o in t["outputs"]}
    if len(outs) != len(t["outputs"]) or any(outs.pop(c["output"], None) != c["capacity"] for c in funded):
        return None
    if any(s.coins.get(k, {}).get("amount_msat") != v * 1000 for k, v in p["inputs"].items()):
        return None
    if joint:
        costs = joint_funding(s, p, t, funded, approved, outs)
        if costs is None:
            return None
    else:
        if any(s.coins.get(k, {}).get("amount_msat") != v for k, v in outs.items()):
            return None
        fee = txfee(t, s.coins)
        if fee is None:
            return None
        costs = dict(fee=fee * 1000, change=sum(outs.values()))
    height = t.get("blockheight")
    confirmed = type(height) is int and 0 < height <= s.info.get("blockheight", height)
    return dict(
        txid=h,
        funded=sorted(winners),
        funded_sat=sum(approved[key] for key in winners) // 1000,
        **costs,
        waiting=sum(c["state"] in ("CHANNELD_AWAITING_LOCKIN", "DUALOPEND_AWAITING_LOCKIN") for c in funded),
        remote_splices=sum(c["state"] == "CHANNELD_AWAITING_SPLICE" and bool(c.get("peer_only_splice"))
                           for c in funded),
        activation=bool(
            confirmed
            and all(
                (c["state"] in ("CHANNELD_NORMAL", "CHANNELD_AWAITING_LOCKIN", "DUALOPEND_AWAITING_LOCKIN") and not c.get("inflight"))
                or (c["state"] == "CHANNELD_AWAITING_SPLICE" and c.get("inflight")
                    and c.get("confirmed") and c.get("peer_only_splice") and not c.get("closure"))
                for c in funded
            )
        ),
        settled=bool(confirmed and all(c["state"] == "CHANNELD_NORMAL" for c in funded)),
    )


# A private sentinel cannot be supplied by the JSON API.
SCHEDULED = object()
ADVANCED = object()


def advanced_active(db, owner, revision):
    cfg = economics.settings(db, owner)
    return cfg["mode"] == "automatic" and cfg["revision"] == revision



def queued_rebalance(db, owner):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='rebalance_once'").fetchone():
        row=db.execute("SELECT expires FROM rebalance_once WHERE node=?", (owner,)).fetchone()
        if row:
            return row[0]


def request_rebalance(db, s, r, ready):
    # writer.lock excludes other runs. A revision change also invalidates a
    # duplicate confirmation, including one received after the worker finishes.
    node=s.owner
    economics.schema(db)
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS rebalance_once(node TEXT PRIMARY KEY,revision INTEGER,expires INTEGER)")
        saved=rebalance_profile(db,node)
        need(r.get("node")==node and r.get("revision")==saved["revision"] and saved["profile"],
             "Save and review Simple rebalance settings first.")
        if r["action"]=="cancel_rebalance":
            need(saved.get("queuedUntil"),"This run has already started or ended.")
            db.execute("DELETE FROM rebalance_once WHERE node=?",(node,))
        else:
            need(r.get("confirm") is True and not saved.get("queuedUntil"),"Confirm one new run only.")
            need(ready and s.caps.get("rebalance"),"Wait for synchronization and pending operations.")
            strategies.inactive(db,node,"rebalance")
            need(economics.settings(db,node)["mode"]!="automatic","Turn off Advanced rebalance first.")
            need("interval" in json.loads(db.execute("SELECT profile FROM rebalance_profiles WHERE node=?",(node,)).fetchone()[0]),
                 "Save the current settings first.")
            db.execute("INSERT INTO rebalance_once VALUES(?,?,?)",(node,saved["revision"]+1,int(time.time())+300))
        db.execute("UPDATE rebalance_profiles SET revision=revision+1 WHERE node=?",(node,))
        return rebalance_profile(db,node)


def rebalance_exclusions(values):
    keys = values.get("excludedPeers", [])
    need(type(keys) is list and all(type(k) is str and 0 < len(k) <= 66 for k in keys)
         and len(keys) == len(set(keys)), "Invalid Simple rebalance peer exclusions.")
    return set(keys)


def rebalance_profile(db, owner, request=None, peers=()):
    db.execute("CREATE TABLE IF NOT EXISTS rebalance_profiles("
               "node TEXT PRIMARY KEY, revision INTEGER NOT NULL, profile TEXT NOT NULL, checked INTEGER, result TEXT)")
    row = db.execute("SELECT revision,profile,result,checked FROM rebalance_profiles WHERE node=?", (owner,)).fetchone()
    revision, values = (row[0], json.loads(row[1])) if row else (0, None)
    if values and "interval" not in values:
        # Estimate-only profiles from the old UI carry no spending authority.
        values.update(enabled=False, interval=15)
    if values:
        values.setdefault("sequential", True)
    if request is not None:
        need(request.get("node") == owner and number(request.get("revision")) == revision,
             "Node or settings changed. Reload before saving.")
        previous = rebalance_exclusions(values or {})
        values = request.get("profile")
        need(type(values) is dict, "Invalid Auto Rebalance options.")
        values = values.copy()
        # Older clients omit the field. Only an explicit empty list clears it.
        excluded = rebalance_exclusions(values) if "excludedPeers" in values else previous
        need(excluded <= previous | set(peers), "Peer changed. Refresh the channel list.")
        values.pop("excludedPeers", None)
        flags = {"enabled", "sequential", "autoTarget", "auto", "capChannel", "capRate", "excludeFailed", "autoTime"}
        ranges = dict(interval=(1, MAX_MINUTES), low=(0, 98), high=(2, 100), target=(1, 99), max=(0, MAX_INT), margin=(0, MAX_INT),
                      channelLimit=(0, MAX_INT), maxPpm=(0, MAX_INT), verifySeconds=(1, MAX_INT),
                      retryPct=(1, 99), seconds=(1, MAX_INT), rounds=(1, MAX_INT),
                      minimum=(1, 2100000000000000), memory=(0, MAX_MINUTES))
        need(type(values) is dict and set(values) == flags | set(ranges) | {"priority"}
             and all(type(values[k]) is bool for k in flags)
             and values["priority"] in ("reliable", "cheapest"), "Invalid Auto Rebalance options.")
        for key, bounds in ranges.items():
            number(values[key], *bounds)
        need(values["high"] - values["low"] >= 2 and
             (values["autoTarget"] or values["low"] < values["target"] < values["high"]),
             "Leave a target inside the thresholds.")
        need(not values["enabled"] or request.get("authorize_payments") is True,
             "Confirm recurring circular payments before enabling Simple rebalance.")
        if values["enabled"]:
            strategies.inactive(db,owner,"rebalance")
            economics.schema(db)
            need(economics.settings(db, owner)["mode"] != "automatic", "Switch Advanced to Off or Simulation first.")
        if excluded:
            values["excludedPeers"] = sorted(excluded)
        revision += 1
        checked = int(time.time())
        with db:
            if queued_rebalance(db,owner):
                db.execute("DELETE FROM rebalance_once WHERE node=?",(owner,))
            db.execute("INSERT OR REPLACE INTO rebalance_profiles VALUES (?,?,?,?,NULL)",
                       (owner, revision, json.dumps(values), checked))
    response = dict(revision=revision, profile=values)
    expires=queued_rebalance(db,owner)
    if expires:
        response["queuedUntil"]=expires
    if row and row[2] and request is None:
        response["last"]=json.loads(row[2])
    if values and values["enabled"]:
        if request is None:
            checked = row[3]
        interval = values["interval"] * 60
        finished = response.get("last", {}).get("finished", checked)
        if values["sequential"]:
            response["next"] = finished + interval
        else:
            # Keep the original cadence, skipping slots missed during execution.
            missed = max(0, (finished - checked) // interval)
            response["next"] = checked + (missed + 1) * interval
    return response


LOG_WINDOW = 7 * 86400


def restored_endpoints(channels, move, args):
    """Apply just this payment to its quoted local balances, including sender fees."""
    restored = []
    for key, hop, delta in (("source", 0, -move["amount"] - move["fee"]),
                            ("dest", -1, move["amount"])):
        channel = channels[move[key]]
        capacity, owned = channel["capacity"], channel["owned"]
        low, high = args["low"] * capacity, args["high"] * capacity
        if not low <= owned * 100 <= high and low <= (owned + delta) * 100 <= high:
            restored.append(move["route"][hop]["channel"])
    return restored


def log_attempt(db, job):
    """Update a single scheduled payment in the same commit as its job."""
    if not job.get("schedule_revision") or not job.get("attempts"):
        return
    m = job["attempts"][-1]
    result = m["result"]
    if result == "prepared":
        if job.get("method") != "sendpay" or job["phase"] not in ("dispatching", "submitted", "uncertain"):
            return
        result = "unresolved"
    db.execute("""CREATE TABLE IF NOT EXISTS simple_attempts(
        node TEXT, label TEXT, outcome TEXT, at REAL, detail TEXT, PRIMARY KEY(node,label))""")
    db.execute("CREATE INDEX IF NOT EXISTS simple_by_time ON simple_attempts(node,outcome,at)")
    now = time.time()
    diag = m.get("diagnostic", {})
    detail = dict(run=job["id"], cycle=m["cycle"], pair=m["pair"]+1, amount=m["amount"],
                  fee=m["fee"] if result == "settled" else None,
                  path=[h["channel"] for h in m["route"]], hops=economics.hop_details(m["route"]),
                  reason=m.get("failure_reason"), channel=diag.get("erring_channel"),
                  direction=diag.get("erring_direction"))
    if result == "settled" and "restored" in m:
        detail["restored"] = m["restored"]
    db.execute("""INSERT INTO simple_attempts VALUES (?,?,?,?,?)
                  ON CONFLICT(node,label) DO UPDATE SET outcome=excluded.outcome,detail=excluded.detail
                  WHERE simple_attempts.outcome='unresolved' AND excluded.outcome!='unresolved'""",
               (job["node"], m["label"], result, m.get("at", now), json.dumps(detail)))
    db.execute("DELETE FROM simple_attempts WHERE at<? AND outcome!='unresolved'", (now-LOG_WINDOW,))


def attempt_statistics(db, owner, request=None):
    request = request or {}
    period = request.get("period", "week")
    need(period in ("week", "24h", "day"), "Unknown statistics period.")
    now = time.time()
    cutoff = now - (86400 if period == "24h" else LOG_WINDOW)
    end = int(now) + 1
    if period == "day":
        # Browser supplies local midnight boundaries, including daylight saving transitions.
        start = number(request.get("start"))
        stop = number(request.get("end"))
        need(0 < stop - start <= 26 * 3600, "Invalid calendar day.")
        cutoff, end = max(cutoff, start), min(end, stop)
    totals = dict(settled=0, failed=0, unresolved=0, moved=0, fees=0,
                  channels=0, restored=0, untracked=0, planned=0, delivered=0)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='simple_attempts'").fetchone():
        for outcome, count in db.execute("""
            SELECT outcome, count(*) FROM simple_attempts
            WHERE node=? AND at>=? AND at<? GROUP BY outcome
        """, (owner, cutoff, end)):
            totals[outcome] = count
        channels, restored = set(), set()
        for (detail,) in db.execute("""
            SELECT detail FROM simple_attempts
            WHERE node=? AND outcome='settled' AND at>=? AND at<?
        """, (owner, cutoff, end)):
            payment = json.loads(detail)
            totals["moved"] += payment["amount"]
            totals["fees"] += payment["fee"]
            if "restored" in payment:
                restored.update(payment["restored"])
            else:
                totals["untracked"] += 1
            path = payment["path"]
            if path:
                channels.update((path[0], path[-1]))
        totals["channels"] = len(channels)
        totals["restored"] = len(restored)
    # Count each finished plan once, including partial and zero-delivery runs.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone():
        totals["planned"], totals["delivered"] = db.execute("""
            SELECT coalesce(sum(json_extract(body,'$.plan.total_sat')),0)*1000,
                   coalesce(sum(json_extract(body,'$.moved')),0)
            FROM jobs WHERE json_extract(body,'$.node')=?
              AND json_extract(body,'$.schedule_revision') IS NOT NULL
              AND json_extract(body,'$.started')>=? AND json_extract(body,'$.started')<?
              AND json_extract(body,'$.status')!='pending'
              AND json_extract(body,'$.plan.total_sat')>0
        """, (owner, cutoff, end)).fetchone()
    return totals


def attempt_page(db, owner, request):
    outcome = request.get("outcome")
    need(outcome in ("settled", "failed", "unresolved"), "Unknown log.")
    page = number(request.get("page", 1), 1)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='simple_attempts'").fetchone():
        return dict(total=0, page=1, rows=[])
    args = (owner, outcome, 0 if outcome == "unresolved" else time.time()-LOG_WINDOW)
    where = " FROM simple_attempts WHERE node=? AND outcome=? AND at>=?"
    total = db.execute("SELECT count(*)" + where, args).fetchone()[0]
    page = min(page, max(1, (total+29)//30))
    found = db.execute("SELECT at,detail,label" + where + " ORDER BY at DESC,rowid DESC LIMIT 30 OFFSET ?",
                       (*args, (page-1)*30))
    return dict(total=total, page=page, rows=economics.map_attempts(db,owner,found))


def acquire_writer(lock, wait=False):
    """Allow a short verification to finish before starting. Never retry a submission."""
    for attempt in range(101 if wait else 1):
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if not wait or attempt == 100:
                raise
            time.sleep(0.02)


@audit.boundary
def monitor_rebalance(home, owner, factory, *, queued_only=False):
    """Claim one due run under the same exclusive lock as manual operations."""
    path = home / "control.sqlite"
    if not path.is_file():
        return
    with (home / "writer.lock").open("a") as lock:
        try:
            acquire_writer(lock, wait=queued_only)
        except BlockingIOError:
            return
        db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=1)
        try:
            if queued_only and not queued_rebalance(db, owner):
                return
            # Carry submitted payments, splices and explicit opening refusals across an update
            # even with the browser closed. Reconciliation never dispatches a retry.
            pending = db.execute("""SELECT body FROM jobs WHERE json_extract(body,'$.node')=?
                AND (json_extract(body,'$.advanced_revision') IS NOT NULL
                     OR json_extract(body,'$.schedule_revision') IS NOT NULL
                     OR (json_extract(body,'$.kind')='open'
                         AND json_extract(body,'$.method')='fundchannel'
                         AND json_extract(body,'$.phase')='uncertain'
                         AND (json_extract(body,'$.refusal_stage') IS NOT NULL
                              OR json_extract(body,'$.rejections[0].usable')=1))
                     OR (json_extract(body,'$.phase')='submitted'
                         AND json_extract(body,'$.queue') IS NULL
                         AND json_extract(body,'$.kind') IN ('balance','shift','splice')))
                AND json_extract(body,'$.status')='pending'""", (owner,)).fetchall()
            if pending:
                manager = factory()
                manager.db = db
                snapshot = manager.snapshot()
                need(snapshot.owner == owner, "Node changed.")
                finished = False
                for body, in pending:
                    job = json.loads(body)
                    manager.reconcile(job, snapshot)
                    finished |= job["status"] != "pending"
                if finished:
                    return  # Recompute cadence from the final receipt on the next tick.
            result = run_due(db, owner, factory)
            if result is None and not queued_only:
                return economics.tick(db, owner, factory, eligibility, ADVANCED)
            return result
        finally:
            db.close()


def run_due(db, owner, factory):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='rebalance_profiles'").fetchone():
        return
    saved = rebalance_profile(db, owner)
    now = int(time.time())
    forced = saved.get("queuedUntil")
    if forced and not forced-300 <= now < forced:
        with db:
            db.execute("DELETE FROM rebalance_once WHERE node=?", (owner,))
        return dict(status="expired")
    if not forced and (not saved.get("next") or now < saved["next"]):
        return
    audit.revision("Simple rebalance",saved["profile"],saved["revision"])
    context = economics.schedule_context(db, owner, factory, now)
    if not context:
        audit.stop_reason("schedule context unavailable")
        return
    manager, _ = context
    v, revision = saved["profile"], saved["revision"]
    args = dict(kind="balance", low=v["low"], high=v["high"], target=v["target"],
                auto_target=v["autoTarget"], auto=v["auto"], margin=v["margin"], maxfee=v["max"],
                channel_limit=v["channelLimit"] if v["capChannel"] else None,
                max_ppm=v["maxPpm"] if v["capRate"] else None, verify_seconds=v["verifySeconds"],
                priority=v["priority"], exclude_failed=v["excludeFailed"], retry_pct=v["retryPct"],
                auto_time=v["autoTime"], seconds=v["seconds"], rounds=v["rounds"],
                minimum=v["minimum"], memory=v["memory"])
    if "excludedPeers" in v:
        args["excludedPeers"] = v["excludedPeers"]
    # Anchor fixed slots to the due time, independent of timer polling delay.
    interval = v["interval"] * 60
    anchor = now
    if v["enabled"] and not v["sequential"]:
        anchor = now - (now - saved["next"]) % interval
    result = {"at": now, "status": "started"}
    def record():
        with db:
            return db.execute("UPDATE rebalance_profiles SET checked=?,result=? WHERE node=? AND revision=?",
                              (anchor, json.dumps(result), owner, revision)).rowcount
    if forced:
        # Consume authorization before native work. A crash cannot replay it.
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("DELETE FROM rebalance_once WHERE node=? AND revision=? AND expires>?",
                              (owner,revision,int(time.time()))).rowcount:
                return
            if not db.execute("UPDATE rebalance_profiles SET checked=?,result=? WHERE node=? AND revision=?",
                              (anchor,json.dumps(result),owner,revision)).rowcount:
                return
    elif not record():
        return
    try:
        job = manager.command(dict(action=SCHEDULED, node=owner, revision=revision, args=args, forced=bool(forced)))
        result.update(status=job["status"], moved=job.get("moved", 0), fee=job.get("fee", 0))
    except (ValueError, OSError, KeyError, TypeError):
        result.update(status="skipped")
    if result["status"] != "pending":
        result["finished"] = int(time.time())
    record()
    return result


# The timer and dashboard can run in separate processes. The outer writer.lock
# serializes dispatches. A stale ID alone never proves that a worker is alive.
def running_rebalance(home, job_id):
    try:
        with (home / "rebalance.live").open("rb") as marker:
            try:
                fcntl.flock(marker, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return marker.read(64) == job_id.encode("ascii")
    except OSError:
        pass
    return False


def operation_guidance(job):
    """Same next step for the dashboard and the update review. Never dispatch work."""
    kind = job.get("kind")
    if job.get("queue"):
        return ("Use Cancel remaining groups to stop unsent splice groups. "
                "Already submitted funding must still be verified. Do not resubmit it.")
    if kind == "fees":
        plan = job.get("plan") or {}
        target = (f" Expected {plan['base']} msat and {plan['ppm']} ppm."
                  if "base" in plan and "ppm" in plan else "")
        return ("Check the channel’s advertised base and rate in Our channels." + target +
                " Zeus checks for an exact match. If it differs, inspect the node’s policy and logs before changing fees.")
    if kind in ("balance", "shift"):
        return ("Keep the node online. Zeus checks the outgoing payment and returning invoice. "
                "Do not repeat the payment. Check pending HTLCs and expiry in Problems. "
                "If the native outcome is final but this remains pending, retain the journal for diagnosis.")
    if kind == "close":
        return ("Keep the node and chain backend online. Check the funding spend and close status in Problems. "
                "Wait for confirmation. Do not issue another close.")
    if kind in ("open", "splice"):
        return ("Check funding confirmations, channel state and peer connectivity in Our channels. "
                "Zeus waits for native evidence and peer lock-in. Do not resubmit. "
                "If the node has finished but this stays pending, retain the journal and compare the funding outputs.")
    return "Check the native operation and preserve the journal. Do not repeat an unverified request."


def operation_issue(job, snapshot, scope):
    # Explicit projection. Do not serialize plans, payment hashes, routes or invoice material.
    plan = job.get("plan") or {}
    attempt = (job.get("attempts") or [{}])[-1]
    ids = list(plan.get("ids") or [])
    if job["kind"] in ("balance", "shift"):
        ids = [attempt.get("source"), attempt.get("dest")] if attempt else ids
    if job["kind"] == "fees" and job.get("current"):
        ids = [job["current"]]
    refs = []
    for key in dict.fromkeys(ids):
        if not key:
            continue
        channel = snapshot.channels.get(key, {})
        refs.append(" · ".join(filter(None, (channel.get("alias"), channel.get("scid") or key))))
    if job["kind"] == "open":
        refs.extend(job.get("offered") or [leg["peer"] for leg in plan.get("legs", [])])
    result = {k: job[k] for k in ("id", "kind", "created", "phase", "message", "txid", "group", "groups")
              if k in job}
    return dict(result, scope=scope, references=refs, next_step=operation_guidance(job))


def live_progress(home, job):
    if (job["status"] != "pending" or job.get("phase") == "uncertain"
            or not running_rebalance(home, job["id"])):
        return None
    attempts = job.get("attempts", [])
    last = attempts[-1] if attempts else {}
    return dict(id=job["id"], mode="Custom" if "custom_revision" in job else "Advanced" if "advanced_revision" in job else "Simple",
                elapsed=max(0, int(time.time()-job["started"])), attempts=len(attempts),
                cycle=last.get("cycle", 0), rounds=job["plan"].get("rounds", 1),
                successes=sum(a["result"] == "settled" for a in attempts),
                failures=sum(a["result"] == "failed" for a in attempts),
                moved=job.get("moved", 0), fee=job.get("fee", 0))


FEE_TICK = object()
BATCH_TICK = object()


def fee_batch(db,node):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='fee_batches'").fetchone():
        return {}
    row=db.execute("SELECT body FROM fee_batches WHERE node=?",(node,)).fetchone()
    return json.loads(row[0]) if row else {}


def batch_status(batch):
    return {k:v for k,v in batch.items() if k not in ("items","job")}


def save_batch(db,node,batch,message=None):
    if message:
        batch.update(active=False,message=message,items=[])
    db.execute("INSERT OR REPLACE INTO fee_batches VALUES(?,?,?)",
               (node,int(batch["active"]),json.dumps(batch)))


def fee_items(quotes):
    return sorted([[q[k] for k in ("id","peer","base","ppm","nextBase","nextPpm")]
                   for q in quotes if not q.get("reason") and q["change"]])


def fee_ticket(node,revision,items,previous,at):
    payload=json.dumps([node,revision,items,previous.get("id"),at])
    return hashlib.sha256(payload.encode()).hexdigest()


def batch_receipt(db,node,batch):
    # A worker may have exited between a native submission and recording progress.
    # Only a settled journal receipt permits continuing. Never replay a claimed job.
    row=db.execute("SELECT json_extract(body,'$.status') FROM jobs WHERE id=?",(batch.pop("job"),)).fetchone()
    if not row or row[0]!="settled":
        save_batch(db,node,batch,"Stopped. Check the last operation before another batch.")
        return
    batch["done"]+=1
    save_batch(db,node,batch,None if batch["items"] else "Finished.")

FEE_DEFAULTS = dict(compensate=False,limitSpeed=False,stepPercent=25,baseStep=50,ppmStep=2,intervalHours=24, windowHours=24, target=50, floor=10, ceiling=100, low=200, high=500)


def fee_config(values):
    need(type(values["compensate"]) is bool,"Choose whether to compensate for fee limits.")
    need(type(values["limitSpeed"]) is bool,"Choose whether to limit adjustment speed.")
    number(values["stepPercent"],0,MAX_INT)
    number(values["baseStep"])
    number(values["ppmStep"])
    target = values["target"]
    need(type(target) in (float,int) and 0<=target<=100,"Choose a percentile from 0 to 100.")
    for a,b in (("floor","ceiling"),("low","high")):
        number(values[a],0,MAX_POLICY)
        number(values[b],values[a],MAX_POLICY)
    for key in ("intervalHours","windowHours"):
        number(values[key],1,MAX_HOURS)
    return {k:values[k] for k in FEE_DEFAULTS}


def switch_off_fee_schedule(db, owner, table):
    # Called only inside the other schedule's enable transaction under writer.lock.
    # Preserve the approved profile revision, including any independently confirmed manual batch.
    need(table in ("simple_fees", "advanced_fees"), "Unknown fee schedule.")
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
        db.execute(f"UPDATE {table} SET enabled=0,due=NULL WHERE node=? AND enabled", (owner,))


def fee_profile(db, owner, *, migrate=True):
    db.execute("""CREATE TABLE IF NOT EXISTS simple_fees(
        node TEXT PRIMARY KEY, enabled INTEGER, revision INTEGER, due INTEGER, body TEXT)""")
    row = db.execute("SELECT enabled,revision,due,body FROM simple_fees WHERE node=?", (owner,)).fetchone()
    if not row:
        return dict(enabled=False,revision=0,due=None,**FEE_DEFAULTS,budgets={},peers=[],channels=[],checked={})
    profile = dict(json.loads(row[3]),enabled=bool(row[0]),revision=row[1],due=row[2])
    # Preserve the implicit speed limit in previously approved policies.
    profile.setdefault("compensate", False)
    profile.setdefault("limitSpeed", True)
    for key in ("stepPercent","baseStep","ppmStep","intervalHours","windowHours"):
        profile.setdefault(key,FEE_DEFAULTS[key])
    if "budgets" not in profile:
        # Legacy checks recorded no deltas. Reserve their whole first window.
        profile["budgets"] = {k:dict(start=t,base=0,ppm=0) for k,t in profile["checked"].items()}
    if "floor" not in profile:
        # A legacy approval did not include new mandatory limits.
        profile.update(FEE_DEFAULTS)
        profile.update(enabled=False,due=None,revision=row[1]+1)
        if not migrate:
            return profile
        with db:
            db.execute("UPDATE simple_fees SET enabled=0,due=NULL,revision=?,body=? WHERE node=?",
                       (profile["revision"],json.dumps(profile),owner))
    return profile


@audit.boundary
def monitor_fees(home, owner, factory, *, regular=True):
    if regular:
        strategies.monitor(home,owner,factory)
    from contextlib import closing
    with closing(sqlite3.connect((home/"control.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
        if fee_batch(db,owner).get("active"):
            return fee_work(owner, factory, BATCH_TICK)
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='simple_fees'").fetchone():
            return
        if db.execute("SELECT 1 FROM simple_fees WHERE enabled AND node=? AND due<=?",
                      (owner,time.time())).fetchone():
            return fee_work(owner, factory, FEE_TICK)


def fee_work(owner, factory, tick):
    # Every step reacquires the lock, checks the latest policy and sync, and verifies
    # one write. Yield between steps for stops, edits, and other scheduled tasks.
    deadline = time.monotonic() + 4
    for _ in range(12):
        if not factory().handle(dict(action=tick, node=owner)).get("more"):
            return False
        if time.monotonic() >= deadline:
            break
        time.sleep(0.04)
    return True


def fee_preview(s, target, ceiling, peers=(), channels=(), floor=10, low=200, high=500,
                intervalHours=24, windowHours=24, budgets=None, now=None,
                limitSpeed=False,stepPercent=25,baseStep=50,ppmStep=2,compensate=False):
    if now is None:
        now = int(time.time())
    settings = fee_config(dict(intervalHours=intervalHours,windowHours=windowHours,target=target,
        ceiling=ceiling,floor=floor,low=low,high=high,limitSpeed=limitSpeed,
        stepPercent=stepPercent,baseStep=baseStep,ppmStep=ppmStep,compensate=compensate))
    groups,_ = economics.peer_policies(s,{c["peer"] for c in s.channels.values()})
    rows = []
    for k,c in s.channels.items():
        p = c.get("policy") or {}
        row = dict(id=k,peer=c["peer"],scid=c.get("scid"),capacity=c["capacity"],
                   base=p.get("base"),ppm=p.get("ppm"))
        reason = eligibility(s,k,True,True)
        if c.get("private") or c.get("closure") or c.get("quarantined") or not c.get("scid"):
            reason = "Private, protected or inactive"
        if p.get("base")==0 and p.get("ppm")==0:
            reason = "Zero fee protected"
        if k in channels or c["peer"] in peers:
            reason = "Excluded"
        if not s.caps.get("fees"):
            reason = "Fee updates unavailable"
        if not reason and not all(type(p.get(f)) is int for f in ("ppm","base","minimum","maximum")):
            reason = "Incomplete policy"
        if reason:
            row["reason"] = reason
        else:
            budget = (budgets or {}).get(k) if limitSpeed else None
            if budget and now >= budget["start"]+windowHours*3600:
                budget = None
            if budget:
                row["reset"] = budget["start"]+windowHours*3600
            elif limitSpeed:
                budget = economics.fee_allowance(p,settings)
            row.update(economics.simple_quote(c,groups[c["peer"]],target,ceiling,floor,low,high,budget,compensate=compensate))
        audit.fee(k,c,groups.get(c["peer"],()),settings,None if reason else budget,row)
        rows.append(row)
    return rows


def bolt12_offers(rpc, invoices=None):
    rows = []
    for item in rpc("listoffers")["offers"]:
        label = item.get("label") or ""
        match = re.fullmatch(r"zc-(?:bolt12|donation):(\d{1,13}):(.{1,100})", label)
        if not match or item.get("single_use") is not False:
            continue
        key, code = item["offer_id"], item["bolt12"]
        need(re.fullmatch("[0-9a-f]{64}",key) and re.fullmatch("lno1[a-z0-9]+",code)
             and type(item["active"]) is bool, "Invalid native offer.")
        payments = None
        if invoices is not None:
            payments = sorted([dict(at=i["paid_at"],msat=i["amount_received_msat"])
                               for i in invoices if i.get("local_offer_id")==key and i.get("status")=="paid"],
                              key=lambda p:p["at"],reverse=True)
        rows.append(dict(id=key,description=match[2],sat=int(match[1]),active=item["active"],
                         offer=code if item["active"] else None,payments=payments))
    return rows


def change_bolt12(rpc, s, r):
    need(s.owner==r.get("node") and s.caps.get("bolt12") and not s.caps.get("lnd"),
         "BOLT12 offers unavailable on this node.")
    rows = bolt12_offers(rpc)
    if r["action"]=="bolt12_create":
        note = r.get("description")
        need(isinstance(note,str) and note.strip()==note and note.isprintable() and 1<=len(note)<=100,
             "Enter a public description of up to 100 characters.")
        sat = number(r.get("sat",0),0,9007199254740)
        existing = next((x for x in rows if x["description"]==note and x["sat"]==sat),None)
        if existing:
            need(existing["active"],"This offer was disabled. Use a new description.")
            return existing
        result = rpc("offer",amount=f"{sat*1000}msat" if sat else "any",description=note,
                     label=f"zc-bolt12:{sat}:{note}",single_use=False)
        found = next((x for x in bolt12_offers(rpc) if x["id"]==result["offer_id"]
                      and x["description"]==note and x["sat"]==sat and x["active"]),None)
        need(found,"Offer unverified. Check Treasury before trying again.")
        return found
    key = r.get("id")
    need(r["action"]=="bolt12_disable" and r.get("confirm") is True
         and any(x["id"]==key and x["active"] for x in rows),"Confirm an active Zeus offer.")
    rpc("disableoffer",offer_id=key)
    need(any(x["id"]==key and not x["active"] for x in bolt12_offers(rpc)), "Disable unverified. Refresh.")
    return dict(disabled=True)


class Manager:
    # v1 queries may refresh observations but never advance pending work.
    api_query = False

    def __init__(self, home, rpc, identity, excluded, address):
        self.home = Path(home)
        self.rpc, self.identity, self.excluded, self.address = rpc, identity, excluded, address

    settings = None
    sync = None
    guarded = None
    verify_timeout = None
    verify_change = None
    abort_history = None

    def load_abort_history(self, rows, owner):
        if not self.abort_history:
            return
        for j in rows:
            if (j.get("node") != owner or j.get("phase") != "aborted" or "abort_peers" in j
                    or j.get("method") != "wallet_batch" or j.get("status") != "failed"
                    or not j.get("recovered_at") or time.time()-j["started"] >= 7*SERIES_TTL):
                continue
            try:
                found = self.abort_history(j)
            except (OSError, ValueError, subprocess.SubprocessError):
                continue
            if found is not None:
                j["abort_peers"] = found
                self.save(j)


    def submit(self, j, method, *, verify_route=None, **params):
        # The site calls begin only after every local check succeeds.
        def begin():
            if method == "recover_close":
                try:
                    fresh = self.snapshot()
                    self.check_prior(self.prior, fresh)
                    need(fresh.owner == j["node"] and not any(k.startswith("warning") for k in fresh.info)
                         and plan(fresh, j["args"], (), False) == j["plan"], "Recovery terms changed.")
                except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
                    raise NotSubmitted("Recovery terms changed or unavailable") from exc
            if (
                method in ("fundchannel", "multifundchannel", "splicein", "spliceout", "wallet_batch", "close", "recover_close")
                and time.time() - j["created"] >= 180
            ):
                raise NotSubmitted("Funding review expired")
            if method == "sendpay" and ("custom_revision" in j or self.isolated_jobs or (self.prior and ("schedule_revision" in j or "advanced_revision" in j))):
                try:
                    fresh = self.snapshot()
                    need(not any(k.startswith("warning") for k in fresh.info) and self.sync and self.sync(fresh.info),
                         "Waiting for synchronization.")
                    self.check_prior(self.prior, fresh)
                    need(verify_route and verify_route(fresh), "Route changed.")
                except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
                    raise NotSubmitted("Funding or route changed before payment") from exc
            if "advanced_revision" in j and not advanced_active(self.db, j["node"], j["advanced_revision"]):
                raise NotSubmitted("Advanced rebalance switched off or settings changed")
            if "schedule_revision" in j:
                active = rebalance_profile(self.db, j["node"])
                if active["revision"] != j["schedule_revision"] or not (active["profile"]["enabled"] or j.get("forced")):
                    raise NotSubmitted("Simple rebalance switched off")
            if method in ("invoice", "sendpay") and time.monotonic() >= self.deadline:
                raise NotSubmitted("Rebalancing time limit reached")
            j.update(phase="dispatching", method=method)
            if method in ("fundchannel", "multifundchannel"):
                j["message"] = f"Negotiating funding with {len(j['offered'])} peers. Do not retry."

            self.save(j, dispatching=True)

        if self.guarded:
            while True:
                try:
                    reply = self.guarded(method, params, begin)
                    break
                except Syncing:
                    if method in ("splicein", "spliceout", "wallet_batch", "close", "recover_close"):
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
                                plan(fresh, j["args"], self.open_rows) == j["plan"] and set(j["offered"]) <= fresh.connected,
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
            reply = self.rpc("close" if method == "recover_close" else method, **params)
        j.update(phase="submitted")
        self.save(j)
        audit.job(j,"native response")
        self.observed(method)
        return reply

    def observed(self,method,key=None,terms=None):
        try:
            import live
            live.notify(self.home,method,key,terms)
        except Exception:
            pass

    quarantine = None
    isolated_jobs = ()

    def snapshot(self):
        info = self.identity()
        path = self.home / "quarantine.json"
        try:
            q = json.loads(path.read_text())
        except FileNotFoundError:
            need(not self.quarantine, "Peer protection changed.")
            q = []
        holds = q if isinstance(q, list) else [q]
        excluded = set(self.excluded)
        self.quarantine = {}
        for hold in holds:
            need(hold["owner"] == info["id"] and re.fullmatch(r"0[23][a-f0-9]{64}", hold["peer"])
                 and re.fullmatch(r"[a-f0-9]{64}", hold["hash"])
                 and hold["job"] not in self.quarantine, "Invalid peer protection.")
            self.quarantine[hold["job"]] = hold
            excluded.update((hold["peer"], hold["channel"], hold["scid"]))
        for job in self.isolated_jobs:
            a = job["attempts"][-1]
            excluded.update((a["source"], a["route"][0]["id"], a["route"][0]["channel"]))
        snap = Snapshot(self.rpc, info, excluded)
        for c in snap.channels.values():
            if set(self.excluded).intersection((c["id"], c["peer"], c["output"], c["scid"])):
                c["recovery_protected"] = True
            if c["peer"] in excluded:
                c["usable"] = False
                c["quarantined"] = True
        return snap

    def can_reconnect(self, s, c):
        # Permit a manual transport handshake only for a locally isolated CLN peer.
        # All channel actions and batch connection attempts retain their exclusions.
        peer = c.get("peer")
        return bool(c.get("quarantined") and not c.get("closure") and not c.get("online")
                    and not s.caps.get("lnd") and s.caps.get("connect")
                    and peer in s.excluded and peer not in s.connected
                    and not set(self.excluded).intersection((peer, c.get("id"), c.get("scid"), c.get("output")))
                    and s.peers.get(peer, {}).get("addresses"))

    def closing_evidence(self, job, snap):
        """Bind the pending self-payment to our exact local funding spend."""
        try:
            proof = self.pending_evidence(job, snap, closing=True)
            if not proof or job.get("queue") is not None:
                return
            attempt, src, _, _, _ = proof
            output, txid = src["output"], src["commitment"]
            if not re.fullmatch("[0-9a-f]{64}", txid):
                return
            watch = job.get("watch")
            if watch is not None and (watch["ids"] != [attempt["source"]] or watch["output"] != output
                    or watch["scid"] != src["scid"] or watch["commitment"] != txid):
                return
            tx = snap.txs[txid]
            if src["state"] == "ONCHAIN":
                if watch and recovery_spend(snap, watch) == txid:
                    return proof, txid, tx["blockheight"]
            elif (tx["blockheight"] == 0 and [point(i) for i in tx["inputs"]] == [output]
                  and native.mempool_spender(output) == txid):
                return proof, txid, 0
        except (ValueError, KeyError, TypeError, IndexError, OSError, subprocess.TimeoutExpired):
            return

    def isolated(self, job, snap):
        proof = self.pending_evidence(job, snap)
        if not proof:
            close = self.closing_evidence(job, snap)
            if not close or not self.sync or not self.sync(snap.info) or any(k.startswith("warning") for k in snap.info):
                return False
            proof = close[0]
        a, src, peer, out, pay = proof
        try:
            src["pending_transfer"] = dict(amount=a["amount"], state=out["state"],
                                           expiry=out["expiry"], created=pay["created_at"])
            snap.excluded.update((peer, a["source"], src["scid"]))
            for c in snap.channels.values():
                if c["peer"] == peer:
                    c.update(usable=False, quarantined=True)
            return True
        except (ValueError, KeyError, TypeError, IndexError, OSError):
            return False

    def pending_evidence(self, job, snap, *, closing=False):
        # A timeout alone never releases the writer guard. Require the exact
        # outgoing HTLC and expired self-invoice on every independent request.
        if (snap.caps.get("lnd") or job.get("kind") not in ("balance", "shift")
                or job.get("method") != "sendpay" or job.get("phase") != "submitted"
                or job.get("status") != "pending" or job.get("queue")):
            return False
        try:
            state = "CHANNELD_NORMAL"
            a = job["attempts"][-1]
            h = job["hash"]
            src, dst = snap.channels[a["source"]], snap.channels[a["dest"]]
            if closing:
                state = src["state"]
                if state not in ("AWAITING_UNILATERAL", "ONCHAIN"):
                    return False
            first, last = a["route"][0], a["route"][-1]
            peer = src["peer"]
            if not (job["node"] == snap.owner and re.fullmatch("[0-9a-f]{64}", h)
                    and a["result"] == "prepared" and a["pair"] == job["current"]
                    and a["hash"] == h and a["label"] == job["label"]
                    and first["id"] == peer and first["channel"] == src["scid"]
                    and last["id"] == snap.owner and last["channel"] == dst["scid"]
                    and src["confirmed"] and src["state"] == state
                    and not src.get("inflight") and (closing or not src.get("closure"))
                    and a["amount"] > 0 and a["fee"] >= 0):
                return False
            pay, = self.rpc("listsendpays", payment_hash=h)["payments"]
            inv, = self.rpc("listinvoices", label=job["label"])["invoices"]
            link, = [c for c in self.rpc("listpeerchannels", id=peer)["channels"]
                     if c["channel_id"] == a["source"] and c["short_channel_id"] == src["scid"]
                     and c["peer_id"] == peer and c["state"] == state]
            if closing and (link.get("lost_state") is not False or link.get("inflight")
                            or link["funding_txid"] + ":" + str(link["funding_outnum"]) != src["output"]
                            or link.get("scratch_txid") != src.get("commitment")):
                return False
            out, = [x for x in link["htlcs"] if x["payment_hash"] == h]
            if not (pay["status"] == "pending" and inv["status"] == "expired"
                    and inv["payment_hash"] == pay["payment_hash"] == h
                    and pay["destination"] == snap.owner and pay["amount_msat"] == a["amount"]
                    and inv["amount_msat"] == a["amount"]
                    and out["direction"] == "out" and out["state"] == "SENT_ADD_COMMIT"
                    and out["amount_msat"] == pay["amount_sent_msat"] == a["amount"] + a["fee"]):
                return False
            return a, src, peer, out, pay
        except (ValueError, KeyError, TypeError, IndexError, OSError):
            return False

    def save(self, job, dispatching=False):
        with self.db:
            if dispatching and "custom_revision" in job:
                self.db.execute("BEGIN IMMEDIATE")
                kind="fees" if job["kind"]=="fees" else "rebalance"
                if strategies.state(self.db,job["node"],kind)["revision"]!=job["custom_revision"]:
                    raise NotSubmitted("Custom strategy paused")
            if job.get("group") and job["kind"] == "splice":
                if not self.db.in_transaction:
                    self.db.execute("BEGIN IMMEDIATE")
                stored = self.db.execute("SELECT json_extract(body,'$.cancelled') FROM jobs WHERE id=?",
                                         (job["id"],)).fetchone()
                if stored and stored[0]:
                    job.pop("queue", None)
                    job["cancelled"] = True
                    if "Unsubmitted groups cancelled." not in job["details"]:
                        job["details"].append("Unsubmitted groups cancelled.")
                    if dispatching:
                        raise NotSubmitted("Remaining groups cancelled")
            self.db.execute("UPDATE jobs SET body=? WHERE id=?", (json.dumps(job), job["id"]))
            log_attempt(self.db, job)
            if job.get("schedule_revision") and job["status"] != "pending":
                result = dict(at=job["started"], finished=int(time.time()), status=job["status"], moved=job.get("moved", 0),
                              fee=job.get("fee", 0))
                self.db.execute("UPDATE rebalance_profiles SET result=? WHERE node=? AND revision=? AND checked<=?",
                                (json.dumps(result), job["node"], job["schedule_revision"], job["started"]))

        audit.job(job,"dispatch requested" if dispatching else "journal transition")

    def stop(self, j, status, msg):
        if status != "settled" and j.pop("queue", None):
            msg += " Remaining groups stopped."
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
                "schedule_revision",
                "status",
                "phase",
                "group",
                "groups",
                "message",
                "created",
                "txid",
                "fee",
                "change",
                "funded_sat",
                "peer_funded_sat",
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
        if p.get("force"):
            result["force"] = True
        if j["kind"] == "open" and p.get("legs"):
            if "rejections" in result:
                result["rejections"] = [opening_diagnostic(d) for d in result["rejections"]]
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

    def cancel_groups(self, series):
        # The worker may hold writer.lock throughout a long native RPC. Serialize
        # cancellation against group transfer and dispatch via SQLite instead.
        need(isinstance(series, str) and re.fullmatch("[0-9a-f]{32}", series), "Invalid series.")
        owner = self.identity()["id"]
        db = sqlite3.connect(self.home / "control.sqlite")
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("""SELECT body FROM jobs WHERE
                    (id=? OR json_extract(body,'$.series_id')=?) AND json_extract(body,'$.node')=?
                    ORDER BY rowid DESC LIMIT 1""", (series, series, owner)).fetchone()
                need(row, "Series unavailable. Refresh.")
                job = json.loads(row[0])
                need(job["kind"] == "splice" and job.get("group"), "Invalid series.")
                if not job.get("cancelled"):
                    need(job.get("queue") or job.get("phase") == "prepared", "No unsent groups remain.")
                    job.pop("queue", None)
                    job["cancelled"] = True
                    job["details"].append("Unsubmitted groups cancelled.")
                    db.execute("UPDATE jobs SET body=? WHERE id=?", (json.dumps(job), job["id"]))
                return dict(message="Unsubmitted groups cancelled. Submitted splices still require verification.")
        finally:
            db.close()

    @audit.boundary
    def handle(self, request):
        if request.get("action") == "advanced_fee_status":
            owner = self.identity()["id"]
            need(request.get("node") == owner, "Node changed.")
            return advanced_fees.status(self.home, owner)
        if request.get("action")=="fee_batch_status":
            from contextlib import closing
            owner=self.identity()["id"]
            need(request.get("node")==owner,"Node changed.")
            with closing(sqlite3.connect(self.home/"control.sqlite")) as db:
                return batch_status(fee_batch(db,owner))
        if request.get("action")=="strategy" and request.get("operation") in ("pause","status"):
            from contextlib import closing
            owner,kind=self.identity()["id"],request.get("kind")
            need(request.get("node")==owner and kind in ("fees","rebalance"),"Check node.")
            with closing(sqlite3.connect(self.home/"control.sqlite")) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if request["operation"]=="status":
                    db.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, body TEXT NOT NULL)")
                    return strategies.status(db,owner,kind)
                strategies.stop(db,owner,kind)
            return {}
        if request.get("action") == "cancel_groups":
            return self.cancel_groups(request.get("id"))
        if request.get("action") in ("network_map","map_settings"):
            return economics.network_map(self,request)
        if request.get("action") == "rebalance_logs":
            owner = self.identity()["id"]
            db = sqlite3.connect((self.home / "control.sqlite").as_uri() + "?mode=ro", uri=True)
            try:
                db.execute("BEGIN")
                if request.get("outcome") == "statistics":
                    return attempt_statistics(db, owner, request)
                return attempt_page(db, owner, request)
            finally:
                db.close()
        if request.get("action") == "stop_advanced":
            owner = self.identity()["id"]
            need(request.get("node") == owner, "Node changed.")
            db = sqlite3.connect(self.home / "control.sqlite")
            try:
                with db:
                    economics.schema(db)
                    db.execute("UPDATE economic_settings SET enabled=0,due=NULL,rev=rev+1 WHERE node=?", (owner,))
                return economics.dashboard(db, owner, int(time.time()))
            finally:
                db.close()
        if request.get("action") == "stop_rebalance":
            # A stop must remain available while the worker holds writer.lock.
            owner = self.identity()["id"]
            need(request.get("node") == owner, "Node changed.")
            db = sqlite3.connect(self.home / "control.sqlite")
            try:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    saved = rebalance_profile(db, owner)
                    need(saved["profile"] is not None, "No schedule saved.")
                    return rebalance_profile(db, owner, dict(request, revision=saved["revision"],
                                             profile=dict(saved["profile"], enabled=False)))
            finally:
                db.close()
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
                live=live_progress(self.home, j),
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

        action = request.get("action")
        if action == "estimate":
            # Never dispatch or reconcile here. The approved run plans again under writer.lock.
            with (self.home / "estimate.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise ValueError("A route estimate is already running. Settings remain available.") from None
                path = self.home / "control.sqlite"
                self.db = (sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
                           if path.exists() else sqlite3.connect(":memory:"))
                try:
                    return self.command(request)
                finally:
                    self.db.close()

        with (self.home / "writer.lock").open("a") as lock:
            try:
                if action is TICK:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                else:
                    acquire_writer(lock, wait=action in (
                        FEE_TICK, BATCH_TICK, advanced_fees.TICK, advanced_fees.BATCH_TICK,
                        "fee_save", "fee_enable", "fee_disable", "fee_cancel", "fee_batch",
                        "advanced_fee_save", "advanced_fee_enable", "advanced_fee_disable",
                        "advanced_fee_cancel", "advanced_fee_batch", "save_rebalance_profile",
                        "force_rebalance", "cancel_rebalance",
                    ))
            except BlockingIOError:
                if request.get("action") in (BATCH_TICK, advanced_fees.BATCH_TICK):
                    return {}
                if request.get("action") in ("fee_force","fee_batch","fee_cancel","advanced_fee_batch","advanced_fee_cancel"):
                    return dict(busy=True)
                if request.get("action") != "view":
                    raise ValueError("Another request is running. The next refresh will check progress.")
                self.db = sqlite3.connect(self.home / "control.sqlite")
                try:
                    return self.command(request, observing=True)
                finally:
                    self.db.close()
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
            if self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='full_auto'").fetchone():
                self.db.execute(
                    "UPDATE full_auto SET ticket=NULL, expires=0, rev=rev+1 WHERE node=? AND ticket IS NOT NULL",
                    (node,),
                )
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

    def stop_queue(self, job, reason):
        job.pop("queue", None)
        job["details"].append(reason)
        job["message"] += " " + reason
        self.save(job)
        return {"message": reason}

    def series_snapshot(self, last, s, rows, early):
        """Limit the lock-in exception to verified predecessors in this exact queue."""
        q = last["queue"]
        prior = set(q.get("predecessors", []))
        if early:
            prior.add(last["id"])
        if not prior:
            return s, rows
        jobs = {j["id"]: j for j in rows if j["id"] in prior}
        if jobs.keys() != prior:
            return
        locking = set()
        for j in jobs.values():
            if (j["node"] != s.owner or j["kind"] != "splice" or j["plan"]["direction"] != "in"
                    or not j.get("txid") or set(j["plan"]["ids"]).intersection(q["ids"])):
                return
            if j["status"] == "settled":
                if not splice_evidence(j, s):
                    return
                continue
            if j["status"] != "pending" or j["phase"] != "submitted":
                return
            change = batch_evidence(j, s, locking=True)
            if not change:
                return
            if j is last:
                for key, amount in change.items():
                    coin = s.wallet.get(key, {})
                    if (coin.get("status") != "confirmed" or coin.get("reserved") is not False
                            or coin.get("blockheight") != s.txs[j["txid"]]["blockheight"]
                            or coin.get("amount_msat") != amount or key in s.excluded):
                        return
                if not self.verify_change or not self.verify_change(
                        change, s.info["blockheight"], s.txs[j["txid"]]["blockheight"]):
                    return
            locking.update(j["plan"]["ids"])
        if any(c.get("inflight") and key not in locking for key, c in s.channels.items()):
            return
        scoped = copy(s)
        scoped.locking = locking
        return scoped, [j for j in rows if j["id"] not in prior]

    def advance(self, last, s, rows, safe):
        q = last["queue"]
        skipped = (last["status"] == "failed" and q.get("skip_verified") is True
                   and last["phase"] in ("expired", "aborted") and last.get("recovered_at"))
        early = (last["status"] == "pending" and last["phase"] == "submitted"
                 and q["direction"] == "in" and bool(q["ids"]))
        if last["status"] != "settled" and not skipped and not early:
            return {}
        try:
            if skipped:
                need(self.expired_batch(last, s), "Prior abort evidence changed.")
                s = self.snapshot()
                need(s.owner == last["node"] and original_batch_intact(last, s),
                     "Original funding changed.")
            elif not early:
                need(last["phase"] == "verified" and splice_evidence(last, s),
                     "Prior group confirmation changed.")
            checked = self.series_snapshot(last, s, rows, early)
            if not checked:
                return {}
            s, rows = checked
            if early:
                q.setdefault("predecessors", []).append(last["id"])
                if q.get("adaptive"):
                    q["completed"].extend(last["plan"]["ids"])
                    q["transactions"] += 1
            if q.get("opening_ids"):
                need(q["direction"] == "in" and not q.get("fallback") and not safe,
                     "Independent batch settings changed.")
                previous = {j["id"]:j for j in rows if j["id"] in q["opening_ids"]}
                need(set(previous) == set(q["opening_ids"]) and all(
                    j["kind"] == "open" and j["node"] == s.owner and self.activation_verified(j,s)
                    for j in previous.values()), "Earlier opening evidence changed.")
                need(all(j["id"] in previous for j in rows if j["status"] == "pending"),
                     "Another operation is pending.")
                s, rows = self.independent_batch(s, rows, safe)
            need(not any(j["status"] == "pending" for j in rows), "Another operation is pending.")
            need(safe == q["safe"] and self.sync and self.sync(s.info), "Safety or chain status changed.")
            omitted = []
            holds = splice_holds(rows, s.owner)
            offset = 0
            for index, n in enumerate(q["sizes"]):
                part = slice(offset, offset+n)
                offset += n
                kept = retained_group(s, q["ids"][part], q["legs"][part], q, omitted, holds)
                if kept:
                    break
            else:
                last["details"].extend(x["id"] + " · skipped · " + x["reason"] for x in omitted)
                return self.stop_queue(last, "No remaining group is eligible. Nothing further submitted.")
            ids, legs = map(list, zip(*kept))
            p = group_plan(s, ids, q["direction"], q["sat"], rows)
            need(group_legs(p) == legs, "Channel funding changed.")
            need(p["rate"] <= q["rate"], "Mining fee rate increased.")
            if q.get("adaptive"):
                need(len(q["ids"]) == len(set(q["ids"])) and set(q["ids"]) <= set(q["approved_ids"])
                     and not set(q["ids"]).intersection(q["completed"])
                     and q["transactions"] < q["max_transactions"], "Approval exhausted.")
                for key in ids:
                    q["tries"][key] = q["tries"].get(key, 0) + 1
                    need(q["tries"][key] <= 2, "Attempt limit reached.")
            if p["direction"] == "in":
                allowed = last["plan"]["wallet"]
                need(all(allowed.get(k) == v or (not skipped and k.split(":")[0] == last["txid"])
                         for k, v in p["wallet"].items()), "Unreviewed wallet input.")
        except (ValueError, KeyError, TypeError) as exc:
            return self.stop_queue(last, "Remaining groups stopped. " + str(exc)[:140])
        now = int(time.time())
        job = dict(id=secrets.token_hex(16), kind="splice", node=s.owner, created=now, started=now,
                   status="pending", phase="prepared", message="Preparing next splice group.",
                   done=0, count=len(ids), details=[x["id"] + " · skipped · " + x["reason"] for x in omitted],
                   fee=0, plan=p, group=last["group"]+index+1,
                   groups=last["groups"], series_id=last.get("series_id", last["id"]))
        if offset < len(q["ids"]) or (q.get("adaptive") and len(ids)>1):
            job["queue"] = dict(q, ids=q["ids"][offset:], legs=q["legs"][offset:], sizes=q["sizes"][index+1:])
        self.identity()
        # Transfer authorization exactly once, before the next RPC can begin.
        if early:
            last["message"] = "Funding confirmed. Waiting for channel lock-in."
        del last["queue"]
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if not self.db.execute("""UPDATE jobs SET body=? WHERE id=?
                    AND json_extract(body,'$.queue') IS NOT NULL AND json_extract(body,'$.cancelled') IS NULL""",
                    (json.dumps(last), last["id"])).rowcount:
                return {}
            self.db.execute("INSERT INTO jobs VALUES (?,?)", (job["id"], json.dumps(job)))
        return self.dispatch(job, s, [], safe, rows)

    def simple_fees(self, r, s, rows, blocked):
        owner, action = s.owner, r["action"]
        need(r.get("node")==owner,"Node changed. Refresh first.")
        profile = fee_profile(self.db,owner,migrate=not self.api_query)
        now = int(time.time())
        batch=fee_batch(self.db,owner)
        active=batch.get("active")
        running=action is BATCH_TICK
        ticking = action is FEE_TICK
        if active and ticking:
            return {}
        if running:
            if not active:
                return {}
            with self.db:
                if batch.get("job"):
                    batch_receipt(self.db,owner,batch)
                    if not batch["active"]:
                        return {}
                if not batch["started"]<=now<batch["expires"] or batch["revision"]!=profile["revision"]:
                    save_batch(self.db,owner,batch,"Expired or policy changed. Preview again.")
                    return {}
        elif active and action in ("fee_force","fee_batch","fee_enable"):
            raise ValueError("A fee batch is already active.")
        if ticking and (not profile["enabled"] or now < profile["due"]):
            return {}
        settings = fee_config(profile)
        if action in ("fee_preview","fee_save"):
            settings = fee_config({k:r.get(k,v) for k,v in settings.items()})
        target = settings["target"]
        if action=="fee_save":
            need(profile["revision"]==r.get("revision") and all(k in r for k in settings),
                 "Refresh and review the current fee settings.")
            need(not profile["enabled"] or r.get("confirm") is True,"Confirm changes to active automatic fees.")
            if profile["enabled"] and profile["limitSpeed"] and not settings["limitSpeed"]:
                # Confirmed switch to direct pricing requests an immediate review.
                profile["checked"] = {}
                profile["due"] = now
            if profile["enabled"] and settings["intervalHours"] != profile["intervalHours"]:
                profile["due"] = now
            profile.update(settings)
            with self.db:
                if active:
                    save_batch(self.db,owner,batch,"Stopped after settings changed.")
                self.db.execute("INSERT OR REPLACE INTO simple_fees VALUES (?,?,?,?,?)",
                                (owner,int(profile["enabled"]),profile["revision"]+1,profile["due"],json.dumps(profile)))
            audit.fee_revision(profile,committed=True)
            return {}
        if action=="fee_exclude":
            key,scope,exclude = r.get("key"),r.get("scope"),r.get("exclude")
            need(profile["revision"]==r.get("revision") and type(exclude) is bool
                 and scope in ("channels","peers") and isinstance(key,str), "Refresh exclusions.")
            keys = set(s.channels) if scope=="channels" else {c["peer"] for c in s.channels.values()}
            need(key in keys, "Channel changed. Refresh exclusions.")
            values = set(profile[scope])
            if exclude:
                values.add(key)
            else:
                values.discard(key)
            profile[scope] = sorted(values)
            with self.db:
                if active:
                    save_batch(self.db,owner,batch,"Stopped after exclusions changed.")
                self.db.execute("INSERT OR REPLACE INTO simple_fees VALUES (?,?,?,?,?)",
                                (owner,int(profile["enabled"]),profile["revision"]+1,profile["due"],json.dumps(profile)))
            audit.fee_revision(profile,committed=True)
            return {}
        audit.fee_revision(profile,settings)
        quotes = fee_preview(s,budgets=profile["budgets"],now=now,peers=profile["peers"],channels=profile["channels"],**settings)
        eligible = {x["id"]:x for x in quotes if not x.get("reason")}
        ready = not blocked and not any(k.startswith("warning") for k in s.info) and bool(self.sync and self.sync(s.info))
        if action=="fee_preview":
            return dict(profile=profile,quotes=quotes,ready=ready,batch=batch_status(batch),reviewed=now,
                        ticket=fee_ticket(owner,profile["revision"],fee_items(quotes),batch,now))
        if action in ("fee_enable","fee_force","fee_batch") or running:
            strategies.inactive(self.db,owner,"fees")
        if action=="fee_enable":
            need(ready,"Wait for sync and pending operations.")
            need(not profile["enabled"] and profile["revision"]==r.get("revision") and r.get("confirm") is True,
                 "Review Simple Fees again.")
            need(r.get("all_eligible") is True and s.caps.get("fees"),"Confirm automatic fees for eligible channels.")
            need(all(r.get(k,v)==v for k,v in settings.items()), "Save your fee settings before enabling.")
            body = dict(**settings,peers=profile["peers"],channels=profile["channels"],checked=profile["checked"],budgets=profile["budgets"])
            with self.db:
                switch_off_fee_schedule(self.db, owner, "advanced_fees")
                self.db.execute("INSERT OR REPLACE INTO simple_fees VALUES (?,1,?,?,?)",
                                (owner,profile["revision"]+1,now,json.dumps(body)))
            audit.fee_revision(profile,committed=True,enabled=True)
            return {}
        if action=="fee_batch":
            items=fee_items(quotes)
            at=r.get("reviewed")
            need(ready and items and r.get("confirm") is True and r.get("revision")==profile["revision"]
                 and type(at) is int and 0<=now-at<=180
                 and r.get("ticket")==fee_ticket(owner,profile["revision"],items,batch,at),
                 "Review the current proposals again before starting.")
            batch=dict(id=secrets.token_hex(16),revision=profile["revision"],started=now,expires=now+7200,
                       active=True,items=items,total=len(items),done=0,skipped=0,message="Queued.")
            with self.db:
                self.db.execute("CREATE TABLE IF NOT EXISTS fee_batches(node TEXT PRIMARY KEY,active INTEGER,body TEXT)")
                save_batch(self.db,owner,batch)
            return batch_status(batch)
        if running:
            if not ready:
                with self.db:
                    batch["message"]="Waiting for sync or pending operations."
                    save_batch(self.db,owner,batch)
                return {}
            current={item[0]:item for item in fee_items(quotes)}
            while batch["items"]:
                item=batch["items"].pop(0)
                if current.get(item[0])==item:
                    quote=eligible[item[0]]
                    break
                batch["skipped"]+=1
            else:
                with self.db:
                    save_batch(self.db,owner,batch,"Finished.")
                return {}
        manual = running or action=="fee_force"
        need(ticking or manual,"Internal fee scheduler only.")
        if manual and not running:
            need(ready,"Wait for sync and pending operations.")
            need(r.get("confirm") is True and r.get("revision")==profile["revision"],
                 "Review the saved policy again.")
            quote = eligible.get(r.get("channel"))
            need(quote and quote["change"] and r.get("terms")==[
                quote[k] for k in ("base","ppm","nextBase","nextPpm")],
                "Channel eligibility or fees changed. Preview again.")
        if not ready:
            audit.stop_reason("waiting for sync or pending operations")
            return {}
        # Claim one channel per lock acquisition. Record cooldown before crossing the RPC boundary.
        interval = settings["intervalHours"]*3600
        def remaining(k):
            return profile["checked"][k]+interval-now if k in profile["checked"] else 0
        due = [quote] if manual else [eligible[k] for k in eligible if remaining(k)<=0]
        selected = next((x for x in due if x["change"]),None)
        audit.selected(eligible,due,selected)
        for x in due:
            if not x["change"] or x is selected:
                profile["checked"][x["id"]] = now
        if selected and settings["limitSpeed"]:
            k = selected["id"]
            # Reserve absolute movement even if the native outcome is uncertain.
            if "reset" not in selected:
                profile["budgets"][k] = dict(start=now,**economics.fee_allowance(selected,settings))
            budget = profile["budgets"][k]
            for field,key in (("base","nextBase"),("ppm","nextPpm")):
                budget[field] = max(0,budget[field]-abs(selected[key]-selected[field]))
        again = max(0,min((remaining(k) for k in eligible),default=interval))
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO simple_fees VALUES (?,?,?,?,?)",
                            (owner,int(profile["enabled"]),profile["revision"],
                             now+again if profile["enabled"] else None,json.dumps(profile)))
            if not selected:
                return {}
            k = selected["id"]
            args = dict(kind="fees",ids=[k],base=selected["nextBase"],ppm=selected["nextPpm"])
            p = plan(s,args,rows,True)
            job = dict(id=secrets.token_hex(16),node=owner,kind="fees",status="pending",created=now,
                       phase="prepared",message="Simple Fees updating policy.",args=args,plan=p,count=1,
                       done=0,fee=0,costs={},details=[("Manual Simple Fees · P" if manual else "Simple Fees · P")+str(target)+" · "+selected["scid"]])
            self.db.execute("INSERT INTO jobs VALUES (?,?)",(job["id"],json.dumps(job)))
            if running:
                batch.update(job=job["id"],message="Applying saved fees.")
                save_batch(self.db,owner,batch)
        self.prior,self.wait_left,self.deadline = [],0,time.monotonic()+20
        result=self.dispatch(job,s,[],True,rows)
        if running:
            with self.db:
                batch_receipt(self.db,owner,batch)
            return dict(more=batch["active"])
        if ticking and result.get("status") == "settled" and again == 0:
            return dict(result, more=True)
        return result

    def command(self, r, observing=False):
        action = r["action"]
        self.isolated_jobs = ()
        import full_auto
        full_auto.guard(self, action, r)
        if action == "full_auto" and r.get("operation") == "stop":
            # Stopping the plugin must remain possible during sync or snapshot failure.
            from types import SimpleNamespace
            state = SimpleNamespace(owner=self.identity()["id"], channels={})
            return full_auto.handle(self, r, state, busy=False)
        if action in ("advanced_fee_disable", "advanced_fee_cancel"):
            owner = self.identity()["id"]
            need(r.get("node") == owner, "Node changed.")
            return advanced_fees.stop(self.db, owner, r)
        if action=="fee_cancel":
            owner=self.identity()["id"]
            batch=fee_batch(self.db,owner)
            need(owner==r.get("node") and batch.get("active") and batch["id"]==r.get("id"),"Batch changed.")
            with self.db:
                save_batch(self.db,owner,batch,"Cancelled.")
            return batch_status(batch)
        if action == "fee_disable":
            owner = self.identity()["id"]
            need(owner==r.get("node"),"Node changed.")
            previous_fee=fee_profile(self.db,owner)
            with self.db:
                batch=fee_batch(self.db,owner)
                if batch.get("active"):
                    save_batch(self.db,owner,batch,"Automation switched off.")
                self.db.execute("UPDATE simple_fees SET enabled=0,due=NULL,revision=revision+1 WHERE node=?", (owner,))
            audit.fee_revision(previous_fee,committed=True,enabled=False)
            return {}
        if action == "fee_size":
            owner = self.identity()["id"]
            need(r.get("node") == owner, "Node changed.")
            return economics.set_fee_size(self.db, owner, r.get("sat"), r.get("remove", False))
        if action == "economic_status":
            owner = self.identity()["id"]
            need(r.get("node") == owner, "Node changed.")
            return economics.dashboard(self.db, owner, int(time.time()))
        if action in ("transaction_history","save_data_exclusions"):
            owner = self.identity()["id"]
            need(r.get("node")==owner,"Node changed. Refresh first.")
            economics.data_schema(self.db)
            if action=="save_data_exclusions":
                return economics.save_data_filter(self.db,owner,r)
            economics.schema(self.db)
            economics.fee_schema(self.db)
            economics.map_schema(self.db)
            skipped = 0
            failures = ()
            kind = r.get("kind")
            if kind in ("forward","failures","rebalance","failed_rebalance"):
                economics.index_data_maps(self.db,owner,int(time.time()))
                if kind=="failures" or "until" not in r:
                    snapshot = self.snapshot()
                    need(snapshot.owner==owner,"Node changed. Refresh first.")
                    now = int(time.time())
                    with self.db:
                        economics.remember_channels(self.db,owner,now,
                            ((c.get("scid"),c.get("peer"),c.get("alias")) for c in snapshot.channels.values()))
                        if kind=="failures":
                            failures = snapshot.forward_history
                        if kind=="forward":
                            skipped = economics.record_forwards(self.db,owner,snapshot.forward_history,now)
                            self.db.execute("DELETE FROM economic_events WHERE node=? AND at<?",(owner,now-economics.KEEP))
            with self.db:
                self.db.execute("BEGIN")
                return dict(economics.transaction_history(self.db,owner,r,time.time(),failures),skipped=skipped)
        if action == "economic_lab":
            return economics.scenarios(economics.validate(r.get("options")))
        s = self.snapshot()
        if action in ("plugin_list","plugin_change"):
            return plugins.manage(self.db,s,r)
        if action == "bolt12_list":
            need(r.get("node")==s.owner,"Node changed. Refresh first.")
            if s.caps.get("lnd") or not s.caps.get("bolt12"):
                reason = ("BOLT12 is unavailable on this LND adapter." if s.caps.get("lnd") else
                          "Check the CLN offers plugin and restart after enabling it.")
                return dict(available=False,reason=reason,offers=[])
            try:
                invoices = self.rpc("listinvoices")["invoices"]
            except (KeyError, ValueError, OSError, TypeError):
                invoices = None
            return dict(available=True,offers=bolt12_offers(self.rpc,invoices))
        if action == "market_statistics":
            return economics.market_statistics(self.db, s, r, time.time())
        if action in ("economic_save", "economic_simulate"):
            if action == "economic_save" and r.get("mode") == "automatic":
                strategies.inactive(self.db,s.owner,"rebalance")
                need(not queued_rebalance(self.db,s.owner),"Cancel the queued rebalance first.")
                need(not rebalance_profile(self.db, s.owner).get("next"), "Switch Simple rebalance off first.")
            return economics.command(self.db, s, r, eligibility)
        if action == "save_rebalance_profile":
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                return rebalance_profile(self.db, s.owner, r, (c["peer"] for c in s.channels.values()))
        rows = []
        visible = 0
        sql = "SELECT body FROM jobs"
        if action == "estimate" and not self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'"
        ).fetchone():
            sql = None
        elif action in (FEE_TICK, BATCH_TICK, advanced_fees.TICK, advanced_fees.BATCH_TICK,
                        "fee_enable", "fee_save", "fee_preview", "fee_batch", "fee_force",
                        "advanced_fee_enable", "advanced_fee_save", "advanced_fee_preview", "advanced_fee_batch"):
            # Fee policies need all pending jobs and queues, never completed route plans.
            sql += " WHERE json_extract(body,'$.status')='pending' OR json_extract(body,'$.queue') IS NOT NULL"
        history = self.db.execute(sql + " ORDER BY rowid DESC") if sql else ()
        for (body,) in history:
            job = json.loads(body)
            if job["status"] != "review":
                visible += 1
            if visible > 12 and (job.get("schedule_revision") or job.get("advanced_revision")) and job["status"] != "pending":
                # Retain accounting and usable routing evidence without loading days of full plans.
                job.pop("details", None)
                job.pop("plan", None)
                job["attempts"] = [a for a in job.get("attempts", []) if a.get("expires", 0) > time.time()]
            rows.append(job)
        if observing:
            need(action == "view" and any(x.get("queue") or ((x.get("schedule_revision") or x.get("advanced_revision") or x.get("custom_revision")) and x["status"] == "pending") for x in rows), "Another request is running. Refresh shortly.")
        if action == "estimate":
            need(r["args"]["kind"] in ("balance", "shift"), "Only rebalance estimates are supported.")
            p = plan(s, r["args"], rows)
            result = {k: p[k] for k in ("fee", "maxfee", "total_sat", "surplus", "shortfall", "requested_sat", "seconds")}
            if "auto_balance" in p:
                result["target"] = p["auto_balance"]["target"]
            return result
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS safety(node TEXT PRIMARY KEY, enabled INTEGER NOT NULL, token TEXT, created INTEGER)"
        )
        state = self.db.execute(
            "SELECT enabled,token,created FROM safety WHERE node=?", (s.owner,)
        ).fetchone()
        safe = not state or state[0] != 0
        pending = []
        blockers = []
        isolated = []
        for job in rows:
            if job["status"] != "pending":
                continue
            need(job["node"] == s.owner, "Pending operation belongs to another node.")
            activating = False if observing or self.api_query else self.reconcile(job, s)
            if job["status"] == "pending":
                if not safe and self.isolated(job, s):
                    isolated.append(job)
                    # Preserve the funding reference even if CLN independently
                    # resolves the outgoing HTLC on-chain and forgets the channel.
                    src = s.channels[job["attempts"][-1]["source"]]
                    if not observing and not self.api_query and src.get("commitment") and not job.get("watch"):
                        job["watch"] = dict(ids=[src["id"]], scid=src["scid"], output=src["output"],
                                            commitment=src["commitment"], delay=src["delay"])
                        with self.db:
                            self.db.execute("UPDATE jobs SET body=? WHERE id=?", (json.dumps(job), job["id"]))
                    continue
                pending.append(job)
                if safe or not activating:
                    blockers.append(job)
        self.isolated_jobs = tuple(isolated)
        history_rows = rows
        if isolated:
            rows = [x for x in rows if x not in isolated]
        queued = next((x for x in rows if x.get("queue")), None)
        if queued and not observing and not self.api_query:
            q = queued["queue"]
            need(queued["node"] == s.owner, "Splice queue belongs to another node.")
            if (not q["approved"] <= time.time() < q["expires"]
                    or q["boot"] != Path("/proc/sys/kernel/random/boot_id").read_text().strip()):
                self.stop_queue(queued, "Remaining splice authorization expired.")
                queued = None
        if action == "full_auto":
            return full_auto.handle(self, r, s, busy=queued or pending or blockers or isolated)
        if action in ("force_rebalance","cancel_rebalance"):
            ready=not (queued or pending or isolated) and not any(k.startswith("warning") for k in s.info)
            return request_rebalance(self.db,s,r,ready and action=="force_rebalance" and self.sync and self.sync(s.info))
        if action is strategies.TICK or action=="strategy":
            return strategies.handle(self,r,s,rows,queued or blockers or pending or isolated)
        if action in advanced_fees.ACTIONS:
            return advanced_fees.handle(self, r, s, rows, queued or blockers or pending)
        if action is FEE_TICK or action is BATCH_TICK or action in ("fee_batch","fee_preview","fee_enable","fee_exclude","fee_save","fee_force"):
            return self.simple_fees(r,s,rows,queued or blockers or pending)
        if action is TICK:
            return self.advance(queued, s, rows, safe) if queued else {}
        if action == "safety":
            need(not queued, "Cancel remaining groups first.")
            return self.change_safety(r, s.owner, safe, state)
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
            data['plugin_panels'] = plugins.panels(self.db,s)
            if r.get("liveTraffic") is True:
                data["liveTraffic"] = economics.live_traffic(self.db,s,history_rows,time.time())
            observed_at = int(time.time())
            direct = economics.availability(self.db, s.owner, observed_at, direct=True)
            for channel in data.get("channels", []):
                if channel.get("peer") in direct:
                    channel["availability"] = direct[channel["peer"]]
            observations = economics.availability(self.db, s.owner, observed_at)
            for peer in data.get("peers", []):
                if peer["peer"] in observations:
                    peer["availability"] = observations[peer["peer"]]
            data["opening_minimums"] = opening_minimums(rows, s.owner)
            # The recent-history limit must never hide an outstanding receipt or
            # remove the uncertainty flag used by Treasury for pending openings.
            recent = [j for j in history_rows if j["status"] != "review"]
            data["history"] = [self.summary(j) for i, j in enumerate(recent)
                               if i < 12 or j["status"] == "pending" or j.get("queue")]
            scopes = {j["id"]: "activation" for j in pending}
            scopes.update({j["id"]: "isolated" for j in isolated})
            scopes.update({j["id"]: "blocking" for j in blockers})
            if queued:
                scopes[queued["id"]] = "queued"
            data["operation_issues"] = [operation_issue(j, s, scopes[j["id"]]) for j in recent
                                        if j.get("id") in scopes]
            data["safe"] = safe
            if full_auto.reserved(self.db):
                data["fullAutoReserved"] = True
            data["isolated"] = [s.channels[j["attempts"][-1]["source"]]["alias"] for j in isolated]
            schedule = rebalance_profile(self.db, s.owner)
            if len(isolated) >= economics.MAX_ISOLATED:
                schedule.update(paused=True, next=None)
            if schedule.get("profile") and any(x.get("schedule_revision") for x in pending):
                schedule["running"] = True
                if schedule.get("next") and schedule["profile"]["sequential"]:
                    schedule["next"] = None
            data["rebalanceProfile"] = schedule
            economics.schema(self.db)
            data["advancedMode"] = economics.settings(self.db, s.owner)["mode"]
            data["pending"] = bool(blockers or queued)
            if queued:
                data["series"] = dict(id=queued.get("series_id", queued["id"]), group=queued["group"], groups=queued["groups"],
                                      remaining=len(queued["queue"]["ids"]))
            data["splicing"] = any(x["kind"] == "splice" for x in pending)
            data["liveRun"] = (live_progress(self.home, blockers[0])
                               if observing and len(blockers) == 1 and not queued else None)
            data["hold"] = blockers[0]["message"] if blockers and not data["liveRun"] else None
            if queued and not blockers:
                data["hold"] = (("Failed group verified and skipped." if queued["status"] == "failed" else "Confirmed.")
                                + " Waiting for the next approved splice group.")
            data["remoteSplices"] = sum(job.get("remote_splices", 0) for job in pending)
            data["activating"] = sum(job.get("waiting", 0) for job in pending) + data["remoteSplices"]
            batch_scope = None
            if pending and not data["pending"] and not safe and not data["remoteSplices"]:
                batch_scope, _ = self.independent_batch(s, rows, safe)
            holds = splice_holds(rows, s.owner)
            history, _, _ = batch_history(rows, s.owner)
            data["independentBatch"] = batch_scope is not None
            tracking = {j["plan"]["output"]: j for j in history_rows
                        if j["node"] == s.owner and j["kind"] == "close"
                        and j.get("plan", {}).get("force") and j["status"] in ("pending", "settled")}
            for j in history_rows:
                watch = j.get("watch")
                if watch and j["node"] == s.owner and watch["output"] not in tracking:
                    if recovery_spend(s, watch):
                        tracking[watch["output"]] = dict(plan=watch)
            data["recoveries"] = [recovery_status(s, j) for j in tracking.values()]
            for c in data.get("channels", []):
                c["can_reconnect"] = self.can_reconnect(s, c)
                if not s.caps.get("lnd") and not c.get("online") and not c.get("closure"):
                    c["force_block"] = "Wait for pending operations." if pending else recovery_block(s, c, safe)
                c["splice_hold"] = holds.get(c.get("peer"))
                c["batch_status"] = history.get(c.get("peer"), "unknown")
                if batch_scope:
                    c["batch_in_block"] = splice_block(batch_scope, c)
                c["close_block"] = "Wait for pending operations." if pending else close_block(s, c)
                c["splice_block"] = "Wait for pending funding." if pending else splice_block(s, c)
                c["fee_eligible"] = not eligibility(s, c["id"], True, safe)
                c["route_eligible"] = not eligibility(s, c["id"], False, safe)
            if self.sync:
                data["sync"] = self.sync(s.info)
            invoices = None
            if s.caps.get("bolt12") or s.caps.get("lnd") or self.settings or self.db.execute("SELECT 1 FROM sqlite_master WHERE name='receive_requests'").fetchone():
                try:
                    invoices = self.rpc("listinvoices")["invoices"]
                    recent = [i for i in invoices if re.fullmatch("zc-receive-[0-9a-f]{32}", i.get("label", ""))]
                    data["invoices"] = [self.received(i) for i in reversed(recent[-10:])]
                except (KeyError, ValueError, OSError, TypeError):
                    data["invoices"] = None
            if s.caps.get("bolt12") and not s.caps.get("lnd"):
                try:
                    data["bolt12"] = bolt12_offers(self.rpc,invoices)
                except (KeyError, ValueError, OSError, TypeError):
                    data["bolt12"] = None
            since = r.get("earnings_since", 0)
            need(type(since) is int and 0 <= since <= time.time(), "Invalid accounting start date.")
            if s.caps.get("lnd"):
                from settings import lnd_options
                options, service = lnd_options(self.client, safe)
                data.update(settings=options, bundled=[], backend="lnd", can_restart=bool(service),
                            manage_options=bool(options))
                try:
                    data["earnings"] = self.client.earnings(s, invoices, history_rows, since)
                except (KeyError, ValueError, OSError, TypeError):
                    data["earnings"] = None
            if self.settings:
                data["can_restart"] = bool(getattr(self.settings, "service", None))
                data["settings"] = self.settings.view(safe=safe)
                data["bundled"] = self.settings.plugins()
                from earnings import earnings

                try:
                    data["earnings"] = earnings(self.rpc, history_rows, s.owner, s, invoices, since)
                except (KeyError, ValueError, OSError, TypeError):
                    data["earnings"] = None
            return data
        if not safe and action in ("restart", "setting", "plugin"):
            if s.caps.get("lnd"):
                from settings import lnd_change
                return lnd_change(self.client, r, s, self.db)
            if self.settings:
                return self.settings.change(r, s, self.db, safe=False)
        need(not queued, "Splice groups are queued. Cancel remaining groups to stop unsent work.")
        if blockers:
            job = blockers[0]
            need(False, f"An earlier operation is unresolved. Check Problems for {job['kind']} · {job['id']}.")
        if action in ("bolt12_create","bolt12_disable"):
            return change_bolt12(self.rpc,s,r)
        if action == "receive":
            return self.receive_invoice(r, s.owner)
        if self.settings and action in ("setting", "restart", "plugin"):
            need(not isolated, "Wait for the isolated payment before changing node settings.")
            need(not pending, "Wait for funding activation before changing node settings.")
            return self.settings.change(r, s, self.db, safe=safe)
        if action == "reconnect":
            c = s.channels.get(r.get("channel"))
            need(c and c["peer"] == r.get("peer") and self.can_reconnect(s, c),
                 "Reconnect unavailable. Refresh the channel state.")
            connect(s, self.rpc, c["peer"], recovery=True)
            return {"message": "Peer connected at last check. Channel recovery still requires native confirmation."}
        if action == "connect":
            connect(s, self.rpc, r["peer"])
            return {"message": "Connection verified."}
        if action is ADVANCED or action is SCHEDULED:
            need(len(isolated) < economics.MAX_ISOLATED, "Too many unresolved payments.")
            # Reconciliation above rejects unverified funding and Safe Mode ON.
            need(not pending or (not safe and all(j["kind"] == "open" for j in pending)),
                 "Pending operation blocks schedule.")
            if pending or isolated:
                s = economics.schedule_scope(s)
        if action is ADVANCED:
            chosen = r["selection"]
            need(advanced_active(self.db, s.owner, chosen["revision"])
                 and not rebalance_profile(self.db, s.owner).get("next"), "Advanced schedule blocked.")
            need(not any(k.startswith("warning") for k in s.info) and self.sync and self.sync(s.info),
                 "Waiting for synchronization.")
            args = economics.review_args(self.db, s, chosen, eligibility)
            p = plan(s, args, rows, safe)
            need(len(p["moves"]) == 1 and p["moves"][0]["amount"] == chosen["amount"]
                 and p["maxfee"] <= chosen["fee"], "Economic terms changed.")
            self.prior, self.wait_left = pending, 20
            self.deadline = time.monotonic() + p["seconds"]
            now = int(time.time())
            j = dict(id=secrets.token_hex(16), node=s.owner, kind="shift", status="pending",
                     created=now, started=now, phase="prepared", message="Advanced rebalance running.",
                     advanced_revision=chosen["revision"], economic=chosen, args=args, plan=p, count=1,
                     done=0, fee=0, costs={}, details=[])
            with self.db:
                self.db.execute("INSERT INTO jobs VALUES (?,?)", (j["id"], json.dumps(j)))
            return self.dispatch(j, s, pending, safe, rows)
        if action is SCHEDULED:
            need(s.owner == r["node"] and r["args"]["kind"] == "balance", "Schedule blocked.")
            need(not any(k.startswith("warning") for k in s.info) and self.sync and self.sync(s.info),
                 "Waiting for synchronization.")
            p = plan(s, r["args"], rows, safe)
            self.prior, self.wait_left = pending, 20
            self.deadline = time.monotonic() + p["seconds"]
            now = int(time.time())
            j = dict(id=secrets.token_hex(16), node=s.owner, kind="balance", status="pending",
                     created=now, started=now, phase="prepared", message="Simple rebalance running.",
                     schedule_revision=r["revision"], forced=r.get("forced",False), args=r["args"], plan=p, count=len(p["moves"]), done=0, fee=0,
                     costs={}, details=[x["id"] + " · skipped · " + x["reason"] for x in p["omitted"]])
            with self.db:
                self.db.execute("INSERT INTO jobs VALUES (?,?)", (j["id"], json.dumps(j)))
            return self.dispatch(j, s, pending, safe, rows)
        need(action in ("review", "execute"), "Unsupported request.")
        if action == "review" and ("economic" in r or r["args"]["kind"] != "fees"):
            need(
                not any(k.startswith("warning") for k in s.info) and (not self.sync or self.sync(s.info)),
                "CLN or chain is synchronizing. No command submitted.",
            )
        if action == "review":
            if "economic" in r:
                need(type(r["economic"]) is dict and r["args"].get("kind") == "shift",
                     "Invalid economic recommendation.")
                r = dict(r, args=economics.review_args(self.db, s, r["economic"], eligibility))
            if r["args"].get("kind") == "splice":
                self.load_abort_history(rows, s.owner)
            args = r["args"]
            if pending and args.get("kind") == "splice" and args.get("direction") == "in" and "ids" in args:
                need(not args.get("fallback"), "Individual fallback requires completed lock-in.")
                s, rows = self.independent_batch(s, rows, safe)
            p = plan(s, r["args"], rows, safe)
            if pending and p["kind"] == "splice":
                need(len(p["ids"]) >= 2, "Select at least two eligible channels for an independent batch.")
            j = dict(
                id=secrets.token_hex(16),
                kind=p["kind"],
                status="review",
                created=int(time.time()),
                args=r["args"],
                plan=p,
                node=s.owner,
            )
            if "economic" in r:
                j["economic"] = {k:r["economic"][k] for k in ("node","revision","source","dest","amount","fee")}
            with self.db:
                self.db.execute(
                    "DELETE FROM jobs WHERE json_extract(body,'$.status')='review' AND json_extract(body,'$.created')<?",
                    (time.time() - 180,),
                )
                self.db.execute("INSERT INTO jobs VALUES (?,?)", (j["id"], json.dumps(j)))
            audit.job(j,"review")
            return dict(id=j["id"], plan=p)

        j = next((x for x in rows if x["id"] == r["id"]), None)
        need(
            j and j["status"] == "review" and j["node"] == s.owner and 0 <= time.time() - j["created"] < 180,
            "Review expired or already used. Check the latest result.",
        )
        p = j["plan"]
        if pending and p["kind"] == "splice":
            need(p["direction"] == "in" and len(p["ids"]) >= 2 and "replacements" in p
                 and not p.get("fallback"), "Only independent batch splice-ins are available.")
            s, rows = self.independent_batch(s, rows, safe)
        if p.get("groups") and p.get("adaptive"):
            need(set(r) == {"action","id","groups","skip_verified","fallback","extra_fees"}
                 and r["groups"] == p["groups"] and r["skip_verified"] is True
                 and r["fallback"] is p["fallback"] and r["extra_fees"] is True,
                 "Approve the adaptive plan and additional mining fees.")
        elif p.get("groups"):
            need(set(r) - {"skip_verified"} == {"action", "id", "groups"}
                 and type(r.get("skip_verified", False)) is bool and r["groups"] == p["groups"],
                 "Reload and approve the complete group plan.")
        elif p["kind"] == "close":
            phrase = "FORCE CLOSE " + p["scid"] if p.get("force") else "CLOSE"
            need(set(r) == {"action", "id", "confirm"} and r["confirm"] == phrase, "Confirm the exact close phrase.")
        else:
            need(set(r) == {"action", "id"}, "Only an exact review ID can be executed.")
        if p["kind"] == "splice" and p.get("partial"):
            j["plan"] = p = narrow_review(s, p, rows)
        else:
            need(p == plan(s, j["args"], rows, safe), "Terms changed. Request a new review.")
        if "economic" in j:
            need(j["args"] == economics.review_args(self.db, s, j["economic"], eligibility),
                 "Forecast changed. Simulate again.")
        j.update(started=int(time.time()))
        self.prior = pending
        self.open_rows = rows if p["kind"] == "open" else ()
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
            if s.caps.get("lnd") and len(peers)>1 and len(j["offered"])<2:
                return self.stop(j,"failed","Fewer than two connected peers. No funding submitted.")
            if not j["offered"] or (not p["partial"] and j["details"]):
                return self.stop(j, "failed", j["details"][0].rstrip(".") + ". No funding submitted.")
            need(p == plan(s, j["args"], rows, safe), "Input or fee changed while connecting. Review again.")
            need(
                0 <= time.time() - j["created"] < 180,
                "Review expired during connection. No funding submitted.",
            )
        if p.get("groups"):
            index = next(i for i, size in enumerate(p["groups"]) if size)
            n = p["groups"][index]
            j.update(group=index+1, groups=len(p["groups"]))
            if n < len(p["ids"]) or (p.get("adaptive") and n > 1):
                j["queue"] = dict(
                    ids=p["ids"][n:], legs=p["replacements"][n:], sizes=p["groups"][index+1:],
                    opening_ids=[job["id"] for job in pending],
                    skip_verified=r.get("skip_verified", False),
                    approved=j["started"], expires=j["started"]+SERIES_TTL, safe=safe,
                    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                    sat=p["sat"], direction=p["direction"], rate=p["rate"])
                if "minimum" in p:
                    j["queue"]["minimum"] = p["minimum"]
                if p.get("adaptive"):
                    j["queue"].update(adaptive=True, fallback=p["fallback"], blocked={},
                                      tries={k:1 for k in p["ids"][:n]}, completed=[],
                                      approved_ids=p["ids"], max_transactions=p["max_transactions"],
                                      transactions=0)
            first = group_plan(s, p["ids"][:n], p["direction"], p["sat"], rows)
            j["plan"] = p = dict(first, omitted=p["omitted"])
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
        return self.dispatch(j, s, pending, safe, rows)

    def dispatch(self, j, s, pending, safe, rows):
        audit.approval(j)
        p = j["plan"]
        try:
            if p["kind"] == "close":
                j.pop("fee")
                if p.get("force"):
                    j.update(message="Closing channel. Do not retry.", details=[p["peer"], p["scid"], p["output"]])
                    reply = self.submit(j, "recover_close", id=p["ids"][0], unilateraltimeout=1)
                    need(reply.get("type") in ("unilateral", "mutual"), "Unexpected close result")
                    ids = reply.get("txids", [])
                    if len(ids) == 1 and re.fullmatch("[0-9a-f]{64}", ids[0]):
                        j["txid"] = ids[0]
                    j.update(message="Close submitted. Monitor confirmation and wallet receipts in Problems.")
                    self.save(j)
                    return self.summary(j)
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
            if "schedule_revision" not in j and "advanced_revision" not in j and "custom_revision" not in j:
                return self.pay(j, rows)
            # Publish the ID before locking. Closing the descriptor releases the
            # live signal on every exit path, including process termination.
            with (self.home / "rebalance.live").open("wb") as marker:
                marker.write(j["id"].encode("ascii"))
                marker.flush()
                fcntl.flock(marker, fcntl.LOCK_EX)
                return self.pay(j, rows)
        except NotSubmitted as exc:
            j.update(phase="blocked")
            return self.stop(
                j,
                "partial" if j["done"] or j.get("moved") else "blocked",
                str(exc).rstrip(".") + ". Current step was not submitted. Review again when ready.",
            )
        except (ValueError, OSError, KeyError, TimeoutError) as exc:
            can_wait = (j.get("queue", {}).get("skip_verified") is True
                        and j.get("phase") == "dispatching" and j.get("method") == "wallet_batch")
            j["phase"] = "uncertain"
            if not can_wait and j.pop("queue", None):
                j["details"].append("Remaining groups stopped after uncertain submission.")
            reason = str(exc) if isinstance(exc, ValueError) else "Connection or reply incomplete"
            j["message"] = reason.rstrip(".") + ". Checking native outcome. Do not retry."
            self.save(j)
            return self.summary(j)

    def splice(self, j, s):
        p = j["plan"]
        if "replacements" in p:
            # Keep the pre-dispatch wallet separate from permitted transaction inputs.
            j["recovery_wallet"] = {k: v["amount_msat"] for k, v in s.wallet.items()}
            j.update(fee=None, message="Negotiating batch splice. Do not retry.",
                     details=[f"{leg['peer']} · {leg['scid']} · splice {p['direction']} · {p['sat']} sat"
                              for leg in p["replacements"]] + j["details"])
            reply = self.submit(j, "wallet_batch", ids=p["ids"], direction=p["direction"],
                                sat=p["sat"], rate=p["rate"])
        else:
            key = p["ids"][0]
            j.update(
                fee=None,
                message="Negotiating splice. Do not retry.",
                details=[f"{p['peer']} · {p['scid']} · splice {p['direction']} · {p['sat']} sat"] + j["details"],
            )
            try:
                reply = self.submit(j, "splice" + p["direction"], channel=key, amount=str(p["sat"]),
                                    **(dict(quote=p["quote"], rate=p["rate"]) if "quote" in p else {}))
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
                        if exc.code == -32602:
                            j.update(phase="aborted", recovered_at=int(time.time()), abort_peers={p["peer"]:"rpc"})
                        return self.stop(j, "failed", str(exc) + " · no native funding change detected.")
                raise
        txid = reply.get("txid") if isinstance(reply, dict) else None
        need(isinstance(txid, str) and re.fullmatch("[0-9a-f]{64}", txid), "Missing splice transaction ID")
        j.update(txid=txid, message="Splice submitted. Waiting for confirmed replacement funding.")
        self.save(j)
        return self.summary(j)

    def refusal_verified(self, j, s):
        """CLN explicitly refused before commitment. Check only the submitted funding scope."""
        inputs = j["plan"]["inputs"]
        peers = set(j["offered"])
        if (s.caps.get("lnd") or s.owner != j["node"] or not inputs or not peers
                or j.get("txid") or j.get("accepted") or j.get("funded") or j.get("done") != 0
                or any(k.startswith("warning") for k in s.info)):
            return False
        for key, amount in inputs.items():
            coin = s.wallet.get(key)
            if (not coin or coin.get("reserved") is not False or coin.get("status") != "confirmed"
                    or coin.get("amount_msat") != amount * 1000):
                return False
        if any(point(i) in inputs for tx in s.txs.values() for i in tx["inputs"]):
            return False
        # Existing normal parallel channels are harmless. Unknown peers cannot be excluded.
        if any(c.get("peer") in peers and (c.get("state") != "CHANNELD_NORMAL" or c.get("inflight"))
               for c in s.channels.values()):
            return False
        try:
            channels = self.rpc("listpeerchannels")["channels"]
        except (ValueError, KeyError, OSError):
            return False
        for channel in channels:
            if not channel.get("peer_id") or channel["peer_id"] in peers:
                if channel.get("state") != "CHANNELD_NORMAL" or channel.get("inflight"):
                    return False
        return True

    def recover_refusal(self, j, s):
        if (j.get("phase") != "uncertain" or j.get("method") != "fundchannel"
                or len(j["plan"].get("legs", [])) != 1 or j.get("offered") != [j["plan"]["legs"][0]["peer"]]):
            return
        stage = j.get("refusal_stage")
        diagnostics = j.get("rejections", [])
        local = (len(diagnostics) == 1 and diagnostics[0].get("peer") == j["offered"][0]
                 and local_capacity_refusal(diagnostics[0]))
        # Earlier builds saved only the formatted native stage. Match the precise local
        # refusal, never arbitrary peer text, timeout or fundchannel_complete failure.
        if stage is None and local and j.get("message") == (
                "CLN fundchannel (-1) · destination 1 · fundchannel_start · below minimum. "
                "Checking native outcome. Do not retry."):
            stage = "fundchannel_start"
        if stage not in ("connect", "fundchannel_start") or not self.refusal_verified(j, s):
            return
        j["phase"] = "refused"
        reason = "Usable capacity was below your local CLN minimum." if local else f"CLN stopped at {stage}."
        self.stop(j, "failed", f"No channel funded. {reason} No input spent or reserved.")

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
                if leg is None and len(p["legs"]) == 1:
                    refused = legs[0]["id"]
                j["rejections"] = [dict(peer=refused, at=int(time.time()), **diagnostic)]
            # Only a native, pre-commit refusal with unchanged coins and channels can unlock.
            if getattr(exc, "stage", None) in ("connect", "fundchannel_start"):
                if len(p["legs"]) == 1 and not s.caps.get("lnd"):
                    j["refusal_stage"] = exc.stage
                after = self.snapshot()
                # Multi-destination RPCs can have other legs in progress.
                unchanged = (s.wallet == after.wallet and s.txs.keys() == after.txs.keys()
                             and s.channels.keys() == after.channels.keys())
                if (len(p["legs"]) == 1 or unchanged) and self.refusal_verified(j, after):
                    for item in legs:
                        peer = item["id"]
                        reason = (
                            str(exc)
                            if peer == refused
                            else "Unfunded · CLN did not report an individual reason"
                        )
                        j["details"].append(peer + " · " + reason)
                    summary = f"No channels funded. CLN stopped at {exc.stage}."
                    if diagnostic and local_capacity_refusal(diagnostic):
                        summary += " Usable capacity was below your local CLN minimum."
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
                    j.setdefault("rejections", []).append(dict(peer=f["id"], at=int(time.time()), **diagnostic))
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
        audit.quoted_policy(j,key,x)
        audit.verify_policy(j)
        self.observed("verified",key,x)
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
                if "schedule_revision" in j and rebalance_profile(self.db, j["node"])["revision"] != j["schedule_revision"]:
                    j["details"].append("Simple rebalance switched off.")
                    return self.finish(j)
                left = approved["amount"] - j["delivered"][i]
                if not left:
                    continue
                if time.monotonic() >= deadline:
                    audit.job_failure(j,"execution timeout")
                    j["details"].append("Execution time limit. Review remaining liquidity.")
                    return self.finish(j)
                src, dst = approved["source"], approved["dest"]
                s = self.snapshot()
                if s.owner != j["node"]:
                    raise NotSubmitted("Node changed")
                self.check_prior([x for x in rows if x["status"] == "pending" and x["id"] != j["id"]], s)

                def requote(s):
                    if (self.prior or self.isolated_jobs) and ("schedule_revision" in j or "advanced_revision" in j):
                        s = economics.schedule_scope(s)
                    a, b = s.channels.get(src), s.channels.get(dst)
                    need(a and b and a["usable"] and b["usable"], "Endpoint unavailable.")
                    if "custom_revision" in j:
                        need(all(not eligibility(s,k,False,True) and not s.channels[k].get("private")
                                 and s.channels[k]["owned"]==balance
                                 for k,balance in j["custom_balances"].items()),"Custom endpoint changed.")
                    if "advanced_revision" in j:
                        need(j["args"] == economics.review_args(self.db, s, j["economic"], eligibility),
                             "Economic terms changed.")
                    room, space = a["spend"], b["receive"]
                    if p["kind"] == "balance":
                        balance = p.get("auto_balance")
                        target = balance["target"] if balance else j["args"]["target"]
                        if balance:
                            # Share one approved allowance across every pair and retry.
                            sent = sum(j["delivered"][n] for n, x in enumerate(p["moves"]) if x["source"] == src)
                            received = sum(j["delivered"][n] for n, x in enumerate(p["moves"]) if x["dest"] == dst)
                            room = min(room, balance["limits"][src] - sent - j["costs"].get(src, 0))
                            space = min(space, balance["limits"][dst] - received)
                        room = min(room, a["owned"] - a["capacity"] * target // 100)
                        space = min(space, b["capacity"] * target // 100 - b["owned"])
                    policy = Routing(recent + j["attempts"], **p["routing"])
                    allowance = p["maxfee"] - j["fee"]
                    if p["channel_limit"] is not None:
                        allowance = min(allowance, p["channel_limit"] - j["costs"].get(src, 0))
                    m = quote(
                        (s.owner, s.channels, s.edges),
                        src,
                        dst,
                        room,
                        min(left, space),
                        s.excluded | rebalance_exclusions(j["args"]),
                        allowance,
                        p["minimum"],
                        policy,
                        p["max_ppm"],
                    )
                    need(
                        m["amount"] <= left and m["fee"] <= allowance
                        and (p["max_ppm"] is None or m["fee"] * 1_000_000 <= m["amount"] * p["max_ppm"]),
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
                attempt = dict(m, cycle=cycle + 1, pair=i, label=label, result="prepared")
                j["attempts"].append(attempt)

                def verify_send(fresh):
                    if requote(fresh) != m:
                        return False
                    if j.get("schedule_revision"):
                        attempt["restored"] = restored_endpoints(fresh.channels, m, j["args"])
                    return True

                if j.get("schedule_revision"):
                    attempt["restored"] = restored_endpoints(s.channels, m, j["args"])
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
                        verify_route=verify_send,
                        route=m["route"],
                        payment_hash=j["hash"],
                        payment_secret=inv["payment_secret"],
                        bolt11=inv["bolt11"],
                    )
                    # Each read fits the bridge socket timeout. Never resubmit on a wait timeout.
                    remaining = min(p["verify_seconds"], max(0, int(deadline - time.monotonic())))
                    while remaining:
                        interval = min(10, remaining)
                        try:
                            self.rpc("waitsendpay", payment_hash=j["hash"], timeout=interval)
                            break
                        except ValueError as exc:
                            remaining = min(remaining - interval, max(0, int(deadline - time.monotonic())))
                            if getattr(exc, "code", None) != 200 or not remaining:
                                raise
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
            audit.job_failure(j,"interrupted before send")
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
                    now = time.time()
                    m.update(result="settled", at=now, expires=now + j["plan"]["memory"] * 60)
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
                m["failure_reason"] = str(reason)[:100]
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
            and ("change" not in j or (j["fee"] == evidence["fee"] and j.get("peer_funded_sat") == evidence.get("peer_funded_sat")))
        ):
            return evidence
        return None

    def independent_batch(self, s, rows, safe):
        """Scope only batch splice-ins to unrelated peers after exact funding proof."""
        pending = [j for j in rows if j["status"] == "pending"]
        if not pending:
            return s, rows
        need(not safe, "Wait for pending operations.")
        peers = set()
        for job in pending:
            need(job["kind"] == "open" and job["node"] == s.owner and not job.get("queue"),
                 "Wait for pending operations.")
            proof = self.opening_evidence(job, s)
            need(proof and proof["activation"] and proof["waiting"] and not proof["remote_splices"],
                 "Wait for verified channel funding.")
            peers.update(proof["funded"])
        scoped = copy(s)
        scoped.locking_peers = peers
        return scoped, [j for j in rows if j["status"] != "pending"]

    def check_prior(self, pending, s):
        if not all(self.isolated(job, s) for job in self.isolated_jobs):
            raise NotSubmitted("Pending payment changed. Refresh before continuing.")
        if not all(j["node"] == s.owner and self.activation_verified(j, s) for j in pending):
            raise NotSubmitted("Earlier funding evidence changed")

    def activation_verified(self, j, s):
        return bool((self.opening_evidence(j, s) or {}).get("activation"))

    def expired_batch(self, j, s):
        p = j["plan"]
        if (not self.verify_timeout or not self.sync or j.get("method") != "wallet_batch"
                or j.get("phase") not in ("uncertain", "dispatching", "aborted", "expired") or j.get("txid")
                or not p.get("replacements") or j.get("done") != 0
                or not j.get("started") or time.time() - j["started"] < (60 if native_refusal(j) else 600)):
            return False
        try:
            if not (original_batch_intact(j, s) and self.sync(s.info) and self.verify_timeout(j)):
                return False
            fresh = self.snapshot()
            return (fresh.owner == s.owner == j["node"] and self.sync(fresh.info)
                    and original_batch_intact(j, fresh))
        except (ValueError, KeyError, TypeError, OSError, OverflowError, subprocess.SubprocessError):
            return False

    def reconcile(self, j, s):
        if j.get("phase") == "prepared":
            self.stop(
                j,
                "partial" if j["done"] or j.get("moved") else "blocked",
                "Interrupted before dispatch. Review remaining steps.",
            )
            return
        if j["kind"] == "close":
            if j["plan"].get("force"):
                txid = recovery_spend(s, j["plan"])
                if txid:
                    j.update(txid=txid, done=1)
                    self.stop(j, "settled", "Funding spend confirmed. Wallet recovery is tracked separately in Problems.")
                return
            if evidence := close_evidence(j, s):
                j.update(evidence)
                self.stop(j, "settled", "Cooperative close confirmed. Funding spend and wallet proceeds verified.")
            elif not j.get("mutual"):
                j["message"] = "Close outcome unverified. Waiting for native evidence. Do not retry."
            return
        if j["kind"] == "splice":
            waiting = (j.get("queue", {}).get("skip_verified") is True
                       and j.get("phase") == "uncertain" and j.get("method") == "wallet_batch")
            if j.get("queue") and j.get("phase") != "submitted" and not waiting:
                self.stop_queue(j, "Remaining groups stopped after interrupted submission.")
            if evidence := splice_evidence(j, s):
                j.update(evidence)
                skips = len(j["plan"].get("omitted", []))
                message = "Splice confirmed. Channel capacity and wallet flows verified."
                if skips:
                    message += f" Skipped {skips} at review."
                queue = j.get("queue")
                if queue and queue.get("adaptive"):
                    queue["completed"].extend(j["plan"]["ids"])
                    queue["transactions"] += 1
                    if not queue["ids"]:
                        del j["queue"]
                self.stop(j, "settled", message)
            elif self.expired_batch(j, s):
                aborted = native_refusal(j)
                j.update(phase="aborted" if aborted else "expired", fee=0, recovered_at=int(time.time()))
                reason = ("Splice negotiation aborted." if aborted else
                          "Batch timed out before funding.")
                reason += " Original outputs verified unspent. No fee paid."
                if waiting and j["queue"].get("adaptive"):
                    count = retry_groups(j)
                    reason += f" {count} channels queued for another attempt."
                    j["details"].extend(peer + " · " + code for peer,code in j.get("abort_peers", {}).items())
                    if not j["queue"]["ids"]:
                        del j["queue"]
                        waiting = False
                else:
                    reason += " No automatic retry."
                if waiting:
                    j.update(status="failed", message=reason + " Group skipped.")
                    self.save(j)
                else:
                    self.stop(j, "failed", reason)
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
                        f"Funding confirmed. Awaiting lock-in: {j['waiting']}. Peer splices: {j['remote_splices']}."
                        if activation
                        else "Funding or channel state unconfirmed. Waiting for native evidence."
                    )
                    self.save(j)
                    return activation
            elif j.get("funded"):
                j["message"] = "Funding evidence no longer matches. Do not retry."
                self.save(j)
            else:
                self.recover_refusal(j, s)
        elif self.check_fee(j) if j["kind"] == "fees" else self.check_payment(j):
            self.finish(j)
