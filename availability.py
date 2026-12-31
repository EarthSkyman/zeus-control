"""Read-only local HTLC feasibility. All amounts are msat and times are UTC ns."""

from collections import Counter, defaultdict
from bisect import bisect_right
from live_store import NS
from live_fields import digest

AGE = 90 * NS
DAY = 86400 * NS


def ratio(a, b):
    return dict(numerator=a, denominator=b) if b else None


def quote(incoming, outgoing, x, fork):
    p = outgoing.get("local") or outgoing.get("gossip_out") or {}
    price = outgoing.get("enforced") or {}
    if price.get("base") is None or price.get("ppm") is None:
        price = p
    if None in (price.get("base"), price.get("ppm")):
        return None
    fee = price["base"] + x * price["ppm"] // 1000000
    if fork:
        q = incoming.get("local") or {}
        base, rate = q.get("inbound_base"), q.get("inbound_ppm")
        if None in (base, rate):
            return None
        rate = max(-10000000, min(10000000, rate))
        fee = max(0, fee + base + (1 if rate >= 0 else -1) * (abs(rate) * (x + fee) // 1000000))
    return x + fee


def direction(c, inward, fork=False):
    """Resolve the enabled bit of a single co-sampled, directed CLN update."""
    local, graph = ("remote_policy", "gossip_in") if inward else ("local", "gossip_out")
    p, g = c.get(local), c.get(graph)
    if fork or not p or not g:
        return p or g or {}
    # live_fields.channels matches both endpoints and the SCID before recording
    # gossip. listpeerchannels.updates omits the disabled bit. Never borrow
    # acceptance from an older/different price, direction or HTLC range.
    if p.get("disabled") is True or g.get("disabled") is True:
        return dict(p, disabled=True)
    if p.get("disabled") is not None or g.get("disabled") is not False:
        return p
    fields = ("base", "ppm", "delta", "minimum", "maximum")
    if not all(type(p.get(k)) is int and p[k] == g.get(k) for k in fields):
        return p
    if p.get("updated") is not None and p["updated"] != g.get("updated"):
        return p
    return dict(p, disabled=False)


def side(c, inward, value, fork):
    blocked, missing = [], []
    prefix = "receive " if inward else "send "
    if not c:
        return [], [prefix + "generation"]
    if c.get("connected") is False:
        blocked.append("disconnected")
    elif c.get("connected") is not True:
        missing.append("connectivity")
    if c.get("state") in ("unknown", None):
        missing.append("readiness")
    elif c["state"] != ("open" if fork else "CHANNELD_NORMAL"):
        blocked.append("not ready")
    p = direction(c, inward, fork)
    if p.get("disabled") is True:
        blocked.append("disabled")
    elif p.get("disabled") is not False:
        missing.append("enabled flag")
    # CLN arrays are [our acceptance, theirs]. Fork local updates use LocalChanCfg.
    idx = int(inward if fork else not inward)
    locks = c.get("locks")
    if locks is None or any(not l.get("direction") for l in locks):
        missing.append("locks")
    else:
        active = [l for l in locks if l["direction"] == ("in" if inward else "out")]
        slots = c.get("slots", [None, None])[idx]
        limit = c.get("limits", [None, None])[idx]
        if slots is None:
            missing.append("slot limit")
        elif len(active) >= slots:
            blocked.append("slots exhausted")
        if limit is None or any(l.get("amount") is None for l in active):
            missing.append("in-flight limit")
        elif value is not None and sum(l["amount"] for l in active) + value > limit:
            blocked.append("in-flight limit")
    if value is None:
        missing.append("amount or price")
    else:
        room = c.get("inbound" if inward else "outbound")
        if room is None:
            missing.append("room")
        elif room < value:
            blocked.append("room")
        for field in ("minimum", "maximum"):
            v = p.get(field)
            if v is None:
                missing.append(field)
            elif value < v if field == "minimum" else value > v:
                blocked.append(field)
        if fork:
            v = c.get("minimums", [None, None])[idx]
            if v is None:
                missing.append("native minimum")
            elif value < v:
                blocked.append("native minimum")
    return [prefix + k for k in blocked], [prefix + k for k in missing]


def pair(a, b, x, fork=False, measured=None):
    need = measured if measured is not None else quote(a or {}, b or {}, x, fork)
    left, lacks = side(a, True, need, fork)
    right, gaps = side(b, False, x, fork)
    return (
        "blocked" if left or right else "unknown" if lacks or gaps else "feasible",
        left + right + lacks + gaps,
        need,
    )


def union(rows, complete):
    if any(s == "feasible" for s, _, _ in rows):
        return "feasible", []
    reasons = sorted({k for _, why, _ in rows for k in why})
    if rows and complete and all(s == "blocked" for s, _, _ in rows):
        return "blocked", reasons
    return "unknown", reasons + ([] if complete and rows else ["incomplete counterpart set"])


def merge(windows):
    result = []
    for a, b in windows:
        if b <= a:
            continue
        if result and result[-1][1] >= a:
            result[-1][1] = max(result[-1][1], b)
        else:
            result.append([a, b])
    return result


def assess(
    q,
    changes,
    samples,
    gaps,
    verified,
    parts,
    notes,
    scope,
    fork,
    policy_gaps=(),
    forward=(),
    study=None,
):
    start, end, x = q["start"], q["end"], q["amount"]
    target, other = q["channel"], q["other"]
    inward = q["side"] == "in"
    edges = defaultdict(list)
    bytime = defaultdict(list)
    breaks = defaultdict(list)
    seen = set()
    for lo, hi, c in changes:
        edges[max(start, lo)].append((True, c))
        if hi < end:
            edges[hi].append((False, c))
    for t, key in verified:
        breaks[max(t, start)].append((t, key))
    for t, f in parts:
        bytime[t].append(f)
    for left, right in [*gaps, *policy_gaps]:
        breaks[max(start, left)]
        breaks[right]
    # Only add freshness boundaries on a lapse or resumption.
    for i, t in enumerate(samples):
        if not i or t - samples[i - 1] > AGE or t == samples[i - 1]:
            breaks[max(t, start)]
        if i and samples[i - 1] == t:
            seen.add(t)
        if i and samples[i - 1] in seen:
            breaks[t]
        if i + 1 == len(samples) or samples[i + 1] - t > AGE:
            breaks[t + AGE]
    for t in [b for _, b in [*gaps, *policy_gaps]] + [v for v, _ in verified]:
        i = bisect_right(samples, t)
        if i < len(samples):
            breaks[samples[i]]
    breaks[start].sort(key=lambda row: row[0])
    boundaries = {t for note in notes if note["type"] != "job" for t in (note["start"], note["end"])}
    boundaries.update(t for window in forward for t in window)
    points = sorted(
        t
        for t in set(edges) | set(bytime) | set(breaks) | boundaries | {start, end}
        if start <= t <= end
    )
    state = {}
    blockers = {}
    elapsed = Counter(feasible=0, blocked=0, unknown=0)
    reasons = Counter()
    gross = Counter(parts=0, msat=0, fees=0)
    outcomes = Counter()
    missing = Counter()
    stages = ["generation", "price", "incoming", "outgoing", "timing", "attribution"]
    drops = Counter({s: 0 for s in stages})
    rows = []
    spans = []
    reverse = []
    aligned = unresolved = work = pending = 0
    selected_time = eligible = counted = covered_time = gross_count = fi = 0
    episodes = []
    episode = None
    previous = previous_need = None
    unordered = False

    # Funding and side stay fixed. A receiving threshold depends on the outgoing quote.
    def close_episode(stop, reason, restored=None):
        nonlocal episode
        episode.update(
            end=stop,
            stop=reason,
            restoredAt=stop if restored is not None else None,
            restoredRoom=restored,
        )
        episode = None

    gapindex = policyindex = 0
    for t, nxt in zip(points, points[1:]):
        for add, c in sorted(edges.get(t, []), key=lambda p: p[0]):
            if add:
                state[c["row"]] = c
            else:
                state.pop(c["row"], None)
        for stamp, key in breaks.get(t, []):
            blockers[key] = stamp
        i = bisect_right(samples, t)
        last = samples[i - 1] if i else None
        while gapindex < len(gaps) and gaps[gapindex][1] <= t:
            gapindex += 1
        good = (
            last is not None
            and last not in seen
            and t - last < AGE
            and not (gapindex < len(gaps) and gaps[gapindex][0] <= t)
        )
        if gapindex and (last is None or last < gaps[gapindex - 1][1]):
            good = False
        while policyindex < len(policy_gaps) and policy_gaps[policyindex][1] <= t:
            policyindex += 1
        stale_price = (policyindex < len(policy_gaps) and policy_gaps[policyindex][0] <= t) or (
            policyindex and (last is None or last < policy_gaps[policyindex - 1][1])
        )
        work += len(state) * (1 + len(bytime.get(t, ())))
        if work > 2000000:
            raise OverflowError()
        aliases = defaultdict(set)
        keyed = defaultdict(list)
        for c in state.values():
            keyed[c["key"]].append(c)
            for name in (c.get("scid"), *c.get("aliases", [])):
                if name:
                    aliases[name].add(c["key"])
        valid = {k: v[0] for k, v in keyed.items() if k and len(v) == 1}

        def trusted(k):
            c = valid.get(k)
            if not good or not c:
                return None
            if stale_price:
                return dict(
                    c, enforced=None, local=None, gossip_out=None, remote_policy=None, gossip_in=None
                )
            if blockers.get(c.get("channel_id"), -1) >= last:
                return dict(c, enforced=None, local=None, gossip_out=None)
            return c

        def match(name):
            keys = aliases.get(name, ())
            return next(iter(keys)) if len(keys) == 1 else None

        def order(k):
            return (target, k) if inward else (k, target)

        choices = [other] if other else [k for k in valid if k != target]
        estimates = [pair(trusted(a), trusted(b), x, fork) for a, b in map(order, choices)]
        complete = bool(other) or len(valid) == len(state)
        status, why = union(estimates, complete)
        if not good:
            status, why = "unknown", ["sample stale, tied or missing · check gaps"]
        elif (
            not other and not complete and side(trusted(target), inward, None if inward else x, fork)[0]
        ):
            status, why = "blocked", side(trusted(target), inward, None if inward else x, fork)[0]
        if (
            not other
            and not choices
            and target in valid
            and good
            and side(trusted(target), inward, None if inward else x, fork)[0]
        ):
            status, why = "blocked", side(trusted(target), inward, None if inward else x, fork)[0]
        work += len(notes)
        active = [n for n in notes if n["start"] <= t < n["end"]]
        owners = {n["key"] for n in active if n["type"] == "owner"}
        tags = {n["key"]: n for n in active if n["type"] == "channel"}

        def owned(k):
            return valid.get(k, {}).get("owner") in owners

        def excluded(k):
            tag = tags.get(k, {})
            return (
                q["filter"] == "tests"
                and tag.get("purpose") == "test"
                or q["filter"] == "excluded"
                and tag.get("exclude", False)
                or q["filter"] == "owned"
                and owned(k)
            )

        selected = (
            status == "feasible"
            and not excluded(target)
            and any(est[0] == "feasible" and not excluded(k) for k, est in zip(choices, estimates))
        )
        while fi < len(forward) and forward[fi][1] <= t:
            fi += 1
        observed = not fork and fi < len(forward) and forward[fi][0] <= t
        if status == "feasible" and observed:
            covered_time += nxt - t
        if selected:
            selected_time += nxt - t
            if observed:
                eligible += nxt - t

        c = trusted(target)
        room = c.get("inbound" if inward else "outbound") if c else None
        needs = {est[2] for est in estimates}
        need = x if not inward else next(iter(needs)) if complete and len(needs) == 1 else None
        ambiguous = (
            not c
            or (other and other not in valid)
            or any(
                len(aliases[name]) != 1
                for k in (target, other)
                if k in valid
                for name in (valid[k].get("scid"), *valid[k].get("aliases", []))
                if name
            )
        )
        reason = (
            "missing or stale sample"
            if not good
            else (
                "generation or alias ambiguous"
                if ambiguous
                else (
                    "missing room"
                    if room is None
                    else "missing or ambiguous price" if need is None else None
                )
            )
        )
        if study is not None:
            # Room is local to this funding generation even when a particular peer is absent.
            invalid = not c or any(
                len(aliases[name]) != 1 for name in (c.get("scid"), *c.get("aliases", [])) if name
            )
            issue = (
                "visibility or freshness"
                if not good
                else "generation or alias" if invalid else "missing spendable" if room is None else None
            )
            study.tick(
                t,
                nxt,
                last,
                samples[bisect_right(samples, nxt - 1) - 1] if good else None,
                c,
                issue,
                not excluded(target) and any(k in valid and not excluded(k) for k in choices),
                any(k in valid for k in choices),
            )
        if episode and (reason or episode["required"] != need):
            close_episode(t, reason or "price changed")
        if not reason and room < need:
            if not episode:
                episode = dict(
                    start=t,
                    observed=last,
                    ageNs=t - last,
                    side=q["side"],
                    required=need,
                    room=room,
                    shortfall=need - room,
                    priorSufficient=previous if need == previous_need else None,
                    conditions=why,
                    reverseParts=0,
                    pairParts=0,
                    knownMsat=0,
                    missingAmounts=0,
                    unresolvedTiming=0,
                    ownedParts=0,
                    ownedVisits=0,
                    manualParts=0,
                    linkedRefills=0,
                    pairRefills=0,
                    manualRefills=0,
                )
                if len(episodes) >= 50000:
                    raise OverflowError()
                episodes.append(episode)
            episode["lastShort"] = samples[bisect_right(samples, nxt - 1) - 1]
        elif episode:
            episode["remaining"] = why
            close_episode(t, "sufficient room observed", room)
        previous_need = need
        previous = samples[bisect_right(samples, nxt - 1) - 1] if not reason and room >= need else None
        elapsed[status] += nxt - t
        for constraint in why:
            reasons[constraint] += nxt - t
        if (
            spans
            and t not in boundaries
            and t not in edges
            and t not in breaks
            and spans[-1]["state"] == status
            and spans[-1]["why"] == why
        ):
            spans[-1]["end"] = nxt
        else:
            spans.append(
                dict(
                    start=t,
                    end=nxt,
                    state=status,
                    selectedFeasible=selected,
                    forwardCovered=observed,
                    rateEligible=selected and observed,
                    room=room,
                    required=need,
                    roomIssue=reason,
                    why=why,
                    quotedIngress=estimates[0][2] if other else None,
                )
            )
        for f in bytime.get(t, []):
            a, b = match(f.get("incoming")), match(f.get("outgoing"))
            if study is not None:
                study.part(t, f, a, b, valid, trusted, excluded, t == last or t in edges or t in breaks)
            main, counter = (a, b) if inward else (b, a)
            if (
                a
                and b
                and a != b
                and f.get("receipt") == t
                and counter == target
                and f["status"] == "settled"
            ):
                reverse.append(
                    dict(
                        at=t,
                        msat=f.get("out_msat" if inward else "in_msat"),
                        resolved=f.get("resolution"),
                        pair=not other or main == other,
                        adjacentOwned=owned(a) or owned(b),
                        manual=any(tags.get(k, {}).get("origin") == "manual" for k in (a, b)),
                    )
                )
            if main != target or (other and other != counter):
                if not main or not counter:
                    unresolved += 1
                continue
            amt, inc, fee = f.get("out_msat"), f.get("in_msat"), f.get("fee_msat")
            if not counter or main == counter:
                unresolved += 1
            if amt != x:
                if amt is None and counter and counter != main:
                    unresolved += 1
                continue
            outcome = f["status"]
            outcomes[outcome] += 1
            if outcome not in ("settled", "failed", "local_failed"):
                pending += 1
            adjacent = owned(a) or owned(b)
            tag = tags.get(target, {})
            keep = not (excluded(a) or excluded(b))
            if keep and outcome == "settled" and not f.get("receipt"):
                unordered = True
            left, right = trusted(a), trusted(b)
            timed = bool(
                f.get("receipt") == t
                and t != last
                and t not in edges
                and t not in breaks
                and not f.get("out_of_order")
                and not f.get("in_flight")
                and not f.get("across_pause")
                and f.get("resolution")
                and t <= f["resolution"] < end
            )
            actual = (
                pair(left, right, x, fork, inc)
                if inc is not None
                else ("unknown", ["missing ingress"], None)
            )
            priced = quote(left or {}, right or {}, x, fork)
            flags = [
                not a or not b or a == b,
                priced is None,
                not left or inc is None or any(z.startswith("receive") for z in actual[1]),
                not right or any(z.startswith("send") for z in actual[1]),
                not timed,
                not tag or tag.get("origin") == "unknown",
            ]
            absent = [k for k, flag in zip(stages, flags) if flag]
            missing.update(absent)
            if absent:
                drops[absent[0]] += 1
            ok = (
                outcome == "settled"
                and timed
                and status == "feasible"
                and actual[0] == "feasible"
                and priced is not None
                and pair(left, right, x, fork)[0] == "feasible"
                and fee is not None
                and inc - x == fee
                and a != b
            )
            if outcome == "settled":
                gross["parts"] += 1
                gross["msat"] += x
                if fee is None:
                    gross["unknownFees"] += 1
                else:
                    gross["fees"] += fee
                if ok:
                    gross["aligned"] += 1
                    gross_count += int(observed)
                    counted += int(observed and selected and keep)
                if keep:
                    gross["selected"] += 1
                    gross["selectedMsat"] += x
                    gross["selectedFees"] += fee or 0
                    aligned += int(ok)
            rows.append(
                dict(
                    at=t,
                    native=f.get("native"),
                    receipt=f.get("receipt"),
                    initialStatus=f.get("initialStatus"),
                    revised=f.get("revised"),
                    outcomeKnown=f.get("known"),
                    origin=f.get("origin"),
                    first=f.get("first"),
                    known=f.get("seen"),
                    resolution=f.get("resolution"),
                    outcome=outcome,
                    aligned=ok,
                    inMsat=inc,
                    outMsat=x,
                    fee=fee,
                    quotedIngress=priced,
                    actual=actual[0],
                    constraints=actual[1],
                    missing=absent,
                    adjacentOwned=adjacent,
                    rateCounted=bool(ok and keep and selected and observed),
                    laterKnowledge=f.get("seen", 0) >= end,
                    kept=bool(keep),
                    annotation=tag.get("revision"),
                    prior=last,
                )
            )
    first = next((dict(s) for s in spans if s["state"] == "blocked"), None)
    if first:
        for interval in spans:
            if interval["start"] == first["end"] and interval["state"] == "blocked":
                first["end"] = interval["end"]
        resumed = next(
            (s["start"] for s in spans if s["start"] >= first["end"] and s["state"] == "feasible"), None
        )
        first.update(
            duration=first["end"] - first["start"],
            nextFeasible=resumed,
            leftCensored=first["start"] == start,
            rightCensored=first["end"] != resumed,
        )
    if episode:
        close_episode(end, "cutoff")
    index = 0
    window_count = 0
    for r in reverse:
        resolved = r["resolved"]
        settled = resolved is not None and r["at"] <= resolved < end
        if settled:
            window_count += 1
        while index < len(episodes) and episodes[index]["end"] <= r["at"]:
            index += 1
        if index == len(episodes) or episodes[index]["start"] > r["at"]:
            continue
        item = episodes[index]
        if not settled or resolved >= item["end"]:
            item["unresolvedTiming"] += 1
            continue
        item["reverseParts"] += 1
        item["pairParts"] += int(r["pair"])
        item["ownedParts"] += int(r["adjacentOwned"])
        item["manualParts"] += int(r["manual"])
        if r["msat"] is None:
            item["missingAmounts"] += 1
        else:
            item["knownMsat"] += r["msat"]
    if first:
        item = next((e for e in episodes if first["start"] <= e["start"] < first["end"]), {})
        first.update(
            reverseParts=item.get("reverseParts", 0),
            reverseMsat=None if item.get("missingAmounts") else item.get("knownMsat"),
            roomRestoredAt=item.get("restoredAt"),
        )
    intensity = dict(
        eligibleNs=eligible,
        selectedNs=selected_time,
        missingNs=selected_time - eligible,
        grossEligibleNs=covered_time,
        grossCount=gross_count,
        count=counted,
        reason=(
            "receipt order unavailable"
            if fork or unordered
            else (
                "incomplete forward observations"
                if eligible < selected_time
                else "no selected feasible time" if not eligible else None
            )
        ),
    )
    return dict(
        elapsed=elapsed,
        coverage=ratio(elapsed["feasible"] + elapsed["blocked"], end - start),
        rate=None if unordered else ratio(counted * 3600 * NS, eligible),
        intensity=intensity,
        unresolvedOutcomes=pending,
        shortages=episodes,
        firstShortage=next(iter(episodes), None),
        ppm=(
            None
            if gross["unknownFees"]
            else ratio(1000000 * gross["selectedFees"], gross["selectedMsat"])
        ),
        gross=gross,
        aligned=aligned,
        unaligned=gross["parts"] - gross["aligned"],
        unresolvedScope=unresolved,
        firstBlock=first,
        reverseParts=window_count,
        outcomes=outcomes,
        independentMissing=missing,
        firstMissing=drops,
        reasonNs=reasons,
        events=rows,
        intervals=spans,
    )
