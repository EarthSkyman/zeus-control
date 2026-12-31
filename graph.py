"""Public topology and explicit, single-part circular paths. Integer msat."""
import decision_trace as audit

from collections import Counter, defaultdict, deque
from fractions import Fraction
from heapq import heappop, heappush
from statistics import median


def centrality(adj):
    """Brandes on the simple undirected graph. Paths are counted in both directions."""
    scores = dict.fromkeys(adj, 0.0)
    for s in adj:
        paths, distance = Counter({s: 1}), {s: 0}
        queue, order, pred = deque([s]), [], defaultdict(list)
        while queue:
            u = queue.popleft()
            order.append(u)
            for v in adj[u]:
                if v not in distance:
                    distance[v] = distance[u] + 1
                    queue.append(v)
                if distance[v] == distance[u] + 1:
                    paths[v] += paths[u]
                    pred[v].append(u)
        dep = Counter()
        for v in reversed(order):
            for u in pred[v]:
                dep[u] += (dep[v] + 1) * paths[u] / paths[v]
            if v != s:
                scores[v] += dep[v]
    scale = max(1, (len(adj) - 1) * (len(adj) - 2))
    return {k: round(100 * v / scale, 5) for k, v in scores.items()}


def directory(nodes, edges, connected, local, owner):
    catalog = {n["nodeid"]: n for n in nodes}
    keys = set(catalog) | connected | local | {owner}
    adj, channels = defaultdict(set), defaultdict(dict)
    out, inc, bases = defaultdict(list), defaultdict(list), defaultdict(list)
    for e in edges:
        if not e.get("public"):
            continue
        a, b = e["source"], e["destination"]
        keys.update((a, b))
        adj[a].add(b)
        adj[b].add(a)
        for k in a, b:
            channels[k][e["short_channel_id"]] = e["amount_msat"]
        out[a].append(e["fee_per_millionth"])
        inc[b].append(e["fee_per_millionth"])
        bases[a].append(e["base_fee_millisatoshi"])
    scores = centrality({k: adj[k] for k in keys})

    def middle(values):
        return median(values) if values else None

    result = {}
    for k in sorted(keys - {owner}):
        n = catalog.get(k, {})
        addresses = [
            f"{r['address']}:{r['port']}" for r in n.get("addresses", []) if "address" in r and "port" in r
        ]
        result[k] = dict(
            peer=k,
            alias=n.get("alias", ""),
            online=k in connected,
            addresses=addresses,
            count=len(channels[k]),
            capacity=sum(channels[k].values()),
            central=scores[k],
            outgoing=middle(out[k]),
            incoming=middle(inc[k]),
            base=middle(bases[k]),
        )
    return result


def policy(edge):
    return dict(
        base=edge["base_fee_millisatoshi"],
        ppm=edge["fee_per_millionth"],
        delay=edge["delay"],
        minimum=edge.get("htlc_minimum_msat", 0),
        maximum=min(edge["amount_msat"], edge.get("htlc_maximum_msat", edge["amount_msat"])),
    )


def charge(q, p):
    return q + p["base"] + q * p["ppm"] // 1_000_000


def fits(q, p):
    return p and p["minimum"] <= q <= p["maximum"]


def hop(node, channel, q, delay):
    return dict(id=node, channel=channel, amount_msat=q, delay=delay, style="tlv")


class _Incoming:
    """One immutable market snapshot per allocation. Avoidance and limits vary per search."""
    def __init__(self, owner, edges, excluded):
        blocked = {owner} | excluded
        self.by_destination = defaultdict(list)
        for e in edges:
            if (e.get("active") and e.get("public")
                    and not blocked.intersection((e["source"], e["destination"], e["short_channel_id"]))):
                leg = (e["short_channel_id"], e["destination"])
                self.by_destination[e["destination"]].append((e["source"], leg, e))
        self.policies = {}

    def terms(self, edge):
        # The same directed edge can be visited thousands of times in one estimate.
        key = id(edge)
        if key not in self.policies:
            self.policies[key] = policy(edge)
        return self.policies[key]


def circular(owner, channels, edges, source, dest, amount, excluded, avoid=frozenset(), risk=None, caps=None, hints=None):
    a, b = channels[source], channels[dest]
    if a["peer"] == b["peer"] or not a["usable"] or not b["usable"]:
        raise ValueError("Select two online, normal channels with different peers.")
    if any(excluded.intersection((r["peer"], r["id"], r["scid"], r["output"])) for r in (a, b)):
        raise ValueError("Protected channel or peer.")
    if sum(c["peer"] == b["peer"] for c in channels.values()) > 1:
        raise ValueError("Parallel return channels cannot guarantee the selected destination.")
    p = b["back"]
    if not p or not fits(amount, p) or b["receive"] < amount or amount <= 0:
        raise ValueError("Insufficient receivable liquidity or missing return policy / HTLC limit.")
    incoming = edges if isinstance(edges, _Incoming) else _Incoming(owner, edges, excluded)
    # Label-setting backwards from the return peer. Retain the highest-ranked
    # feasible path discovered per node within the delay and hop bounds.
    queue = [(0, charge(amount, p), 21 + p["delay"], b["peer"], (), [hop(owner, b["scid"], amount, 21)])]
    seen = set()
    while queue:
        rank, q, delay, key, ids, route = heappop(queue)
        if key in seen or delay > 2016 or len(route) >= 20:
            continue
        seen.add(key)
        if key == a["peer"]:
            if q > a["spend"] or not fits(q, a["policy"]):
                raise ValueError("Insufficient spendable liquidity including fees, or outgoing HTLC limit.")
            return dict(
                source=source,
                dest=dest,
                amount=amount,
                fee=q - amount,
                route=[hop(key, a["scid"], q, delay)] + route,
            )
        for k, leg, e in incoming.by_destination.get(key, ()):
            if k in seen or leg in avoid:
                continue
            edge = incoming.terms(e)
            if fits(q, edge):
                scid = leg[0]
                if caps and leg in caps and q > caps[leg]:
                    if hints is not None:
                        # Deduct downstream fees and recheck the new quote before use.
                        hints.add((amount - (q - caps[leg])) // 1000 * 1000)
                    continue
                heappush(
                    queue,
                    (
                        rank + (risk.get(leg, 2) if risk is not None else 0),
                        charge(q, edge),
                        delay + edge["delay"],
                        k,
                        (scid,) + ids,
                        [hop(key, scid, q, delay)] + route,
                    ),
                )
    raise ValueError("No active circular path found at this amount. Public liquidity is unknown.")


def direction(h):
    return h["channel"], h["id"]


def route_key(m):
    return tuple(direction(h) for h in m["route"])


def fee_order(m):
    return Fraction(m["fee"], m["amount"]), -m["amount"], m["source"], m["dest"]


class Routing:
    """Evidence from confirmed outcomes only. Keys include the forwarding direction."""

    def __init__(self, history, priority="reliable", exclude_failed=True, retry_pct=25):
        self.reliable = priority == "reliable"
        self.disabled = set()
        self.caps = {}
        self.paths = {}
        self.risk = {}
        for attempt in history:
            if attempt.get("result") == "settled":
                for leg in route_key(attempt)[1:-1]:
                    self.risk.setdefault(leg, 1)
                continue
            if attempt.get("result", "failed") != "failed":
                continue
            path = route_key(attempt)
            self.paths[path] = min(self.paths.get(path, attempt["amount"]), attempt["amount"])
            if not attempt.get("edge"):
                continue
            leg = tuple(attempt["edge"])
            diag = attempt.get("diagnostic", {})
            if diag.get("failcodename") == "WIRE_CHANNEL_DISABLED" or diag.get("failcode") == 0x1014:
                self.disabled.add(leg)
                continue
            self.risk[leg] = 8
            if exclude_failed:
                # The amount forwarded includes downstream fees. A smaller delivery
                # can still require MORE at this hop than the previous failure.
                forwarded = attempt["route"][path.index(leg)]["amount_msat"]
                cap = forwarded * retry_pct // 100
                self.caps[leg] = min(cap, self.caps.get(leg, cap))

    def order(self, m):
        if not self.reliable:
            return fee_order(m)
        return (sum(self.risk.get(k, 2) for k in route_key(m)[1:-1]), *fee_order(m))


def alternative(graph, src, dst, q, excluded, policy, reduced, reliable, hints):
    avoid = set(policy.disabled)
    if not reduced:
        avoid.update(policy.caps)
    stack = [frozenset(avoid)]
    tried = set()
    candidates = []
    while stack and len(tried) < 16:
        banned = stack.pop()
        if banned in tried:
            continue
        tried.add(banned)
        try:
            m = circular(*graph, src, dst, q, excluded, banned,
                         policy.risk if reliable else None, policy.caps, hints)
        except ValueError:
            if len(tried) == 1:
                raise
            continue
        key = route_key(m)
        if q < policy.paths.get(key, q + 1):
            candidates.append(m)
        else:
            stack.extend(banned | {edge} for edge in key[1:-1])
    if not candidates:
        raise ValueError("Recently failed path at this amount.")
    return min(candidates, key=policy.order if reliable else fee_order)


def quote(graph, src, dst, room, need, excluded, budget, minimum, failures, max_ppm=None):
    """Prefer a full clean route. Never relax the fee or failed-hop caps."""
    policy = failures if isinstance(failures, Routing) else Routing(failures)
    start = min(room, need) // 1000 * 1000
    reason = "Remaining amount below the minimum part."
    # Try clean routes before falling back to reduced previously failed legs.
    for reduced in ([False, True] if policy.caps else [False]):
        q = start
        refinements = 0
        while q >= minimum:
            hints = set()
            next_q = q // 2000 * 1000
            for reliable in ([True, False] if policy.reliable else [False]):
                try:
                    move = alternative(graph, src, dst, q, excluded, policy, reduced, reliable, hints)
                except ValueError as exc:
                    reason = str(exc)
                    audit.route_failure(src,dst,q,budget,reduced,reliable,exc)
                    continue
                if move["fee"] > budget:
                    reason = "Cumulative maximum fee would be exceeded."
                elif max_ppm is not None and move["fee"] * 1_000_000 > q * max_ppm:
                    reason = "Maximum fee rate would be exceeded."
                elif q + move["fee"] > room:
                    reason = "Insufficient source after fees."
                    next_q = max(next_q, (room - move["fee"]) // 1000 * 1000)
                else:
                    audit.part(src,dst,q,budget,reduced,reliable,"quoted",move)
                    return move
                audit.route_failure(src,dst,q,budget,reduced,reliable,reason,move)
            if q == minimum:
                break
            if hints and refinements < 4:
                next_q = max(next_q, max(hints))
                refinements += 1
            q = max(minimum, next_q)
    raise ValueError(reason)


def allocation(graph, src, dst, room, need, excluded, budget, minimum, failures, rounds, max_ppm=None):
    """Estimate a pair budget using the same part quoting rules as execution."""
    parts = []
    for _ in range(rounds):
        try:
            part = quote(graph, src, dst, room, need, excluded, budget, minimum, failures, max_ppm)
        except ValueError:
            if not parts:
                raise
            break
        parts.append(part)
        need -= part["amount"]
        room -= part["amount"] + part["fee"]
        budget -= part["fee"]
        if min(need, room) < minimum:
            break
    return dict(
        source=src,
        dest=dst,
        route=parts[0]["route"],
        amount=sum(x["amount"] for x in parts),
        fee=sum(x["fee"] for x in parts),
        parts=parts,
    )


def auto_balance(channels, selected, low, high):
    """Round the eligible local share half up and stay strictly inside the band."""
    if not 0 <= low < high - 1 < 100:
        raise ValueError("Leave at least one whole percentage point inside the thresholds.")
    rows = [channels[k] for k in selected]
    if not rows or any(not c["capacity"] or c["owned"] is None for c in rows):
        raise ValueError("Auto target requires known channel balances and capacities.")
    capacity = sum(c["capacity"] for c in rows)
    share = (100 * sum(c["owned"] for c in rows) + capacity // 2) // capacity
    target = max(low + 1, min(high - 1, share))
    limits = {}
    for key in selected:
        c = channels[key]
        delta = c["owned"] - c["capacity"] * target // 100
        available = (c["spend"] if delta > 0 else c["receive"]) or 0
        limits[key] = min(abs(delta), available) * 95 // 100
    return dict(target=target, share=share, limits=limits)


def distribute(
    owner,
    channels,
    edges,
    excluded,
    low,
    high,
    target,
    limit,
    selected=None,
    minimum=1000,
    failures=(),
    rounds=1,
    limits=None,
    channel_limit=None,
    max_ppm=None,
    *, _allocate=None,
):
    """Only an out-of-band channel can trigger a move. Neither end crosses target."""
    if not 0 <= low < target < high <= 100:
        raise ValueError("Use lower threshold < target < upper threshold.")
    policy = failures if isinstance(failures, Routing) else Routing(failures)
    spent = {}

    def allowance(src):
        return limit if channel_limit is None else min(limit, channel_limit - spent.get(src, 0))

    audit.search_start(locals())
    def candidate(graph,src,dst,room,need,excluded,budget,*args):
        try:
            result=(_allocate or allocation)(graph,src,dst,room,need,excluded,budget,*args)
        except ValueError as exc:
            audit.record_pair(src,dst,room,need,budget,None,policy,exc)
            raise
        audit.record_pair(src,dst,room,need,budget,result,policy)
        return result

    sources, sinks, skipped, triggered = {}, {}, [], {}
    for key, c in sorted(channels.items()):
        if selected is not None and key not in selected:
            continue
        total, owned = c["capacity"], c["owned"]
        if not total or owned is None:
            continue
        pct = owned * 100
        delta = owned - total * target // 100
        outside = pct < low * total or pct > high * total
        if outside:
            triggered[key] = delta
        room = min(abs(delta), (c["spend"] if delta > 0 else c["receive"]) or 0)
        if limits is not None:
            room = min(room, limits[key])
        if not c["usable"] or room < 1000:
            if outside:
                skipped.append(c["scid"] + " · no usable liquidity")
        else:
            (sources if delta > 0 else sinks)[key] = room
    graph = owner, channels, edges if _allocate else _Incoming(owner, edges, excluded)
    moves = []
    candidates = []
    for src in sources:
        for dst in sinks:
            if src not in triggered and dst not in triggered:
                continue
            try:
                m = candidate(
                    graph, src, dst, sources[src], sinks[dst], excluded, allowance(src), minimum, policy, rounds, max_ppm
                )
                candidates.append(m)
            except ValueError as exc:
                skipped.append(channels[src]["scid"] + " → " + channels[dst]["scid"] + " · " + str(exc))
    # Refresh quotes affected by earlier matches.
    while candidates:
        m = min(candidates, key=policy.order)
        candidates.remove(m)
        src, dst = m["source"], m["dest"]
        if min(sources[src], sinks[dst]) < minimum:
            continue
        q = m["amount"]
        if q + m["fee"] > sources[src] or q > sinks[dst] or m["fee"] > allowance(src):
            try:
                candidates.append(
                    candidate(
                        graph, src, dst, sources[src], sinks[dst], excluded, allowance(src), minimum, policy, rounds, max_ppm
                    )
                )
            except ValueError as exc:
                skipped.append(channels[src]["scid"] + " → " + channels[dst]["scid"] + " · " + str(exc))
            continue
        moves.append(m)
        sources[src] -= q + m["fee"]
        sinks[dst] -= q
        limit -= m["fee"]
        spent[src] = spent.get(src, 0) + m["fee"]
        if src in triggered:
            triggered[src] -= q + m["fee"]
        if dst in triggered:
            triggered[dst] += q
    audit.search_end(moves,sources,sinks,triggered)
    if not moves:
        raise ValueError(skipped[0] if skipped else "No complementary channels outside this band.")
    return (
        moves,
        skipped,
        sum(max(0, d) for d in triggered.values()),
        sum(max(0, -d) for d in triggered.values()),
    )
