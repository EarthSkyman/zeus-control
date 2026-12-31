"""Settlement-time accounting and observed replenishment. No node or journal writes."""

import obs_codec as codec
from bisect import bisect_right
from collections import Counter, defaultdict, deque
from itertools import groupby
import json

from availability import AGE, merge, ratio
from live_fields import digest
from waiting import Windows, snapshot

PAGE = 40


def ledger(db, scope, epoch, a, b, known):
    """One native identity at the cutoff. Never add stream or index copies."""
    from evidence import bounded, exists

    events = {}
    overlaps = conflicts = volume = 0

    def add(identity, body, seen, source, conflict=False):
        nonlocal overlaps, conflicts, volume
        volume += len(body)
        if volume > 48 << 20:
            raise OverflowError
        f = json.loads(body)
        if (f.get("known") or seen) > known:
            return
        if identity in events:
            overlaps += 1
            prev = events[identity]
            conflict |= any(
                prev.get(k) != f.get(k) and None not in (prev.get(k), f.get(k))
                for k in (
                    "receipt",
                    "incoming",
                    "outgoing",
                    "resolution",
                    "fee_msat",
                    "out_msat",
                    "in_msat",
                )
            ) or (
                prev["status"] in ("failed", "settled", "local_failed")
                and f["status"] in ("failed", "settled", "local_failed")
                and prev["status"] != f["status"]
            )
            if conflict or prev.get("conflict"):
                prev["conflict"] = True
                return
            if prev["status"] in ("failed", "settled", "local_failed") or f["status"] not in (
                "failed",
                "settled",
                "local_failed",
            ):
                return
        events[identity] = dict(f, seen=seen, source=source, conflict=conflict)

    for i, ref, seen, body in bounded(
        db.execute(
            "select id,ref,seen,body from live_parts where epoch=? and first<=? and seen>=? and ref not like 's:%'",
            (epoch, known, a),
        ),
        120000,
    ):
        if seen > known:
            old = db.execute(
                "select at,body from live_history where part=? and at<=? order by id desc limit 1",
                (i, known),
            ).fetchone()
            if not old:
                continue
            seen, body = old
        add(digest([scope, ref]), body, seen, "live")
    if (
        exists(db, "recovery_scope")
        and db.execute("select 1 from recovery_scope where scope=?", (scope,)).fetchone()
    ):
        for fact, body, seen, reason in bounded(
            db.execute(
                """select fact,body,imported,reason from recovery_evidence
            where src='forwards' and imported<=? and at>=? and at<? order by imported,id""",
                (known, a, b),
            )
        ):
            add(fact, body, seen, "recovered", reason == "conflict")
    result = []
    for f in events.values():
        end = f.get("resolution")
        receipt = f.get("receipt")
        if end and (end > known or receipt and end < receipt):
            end = None
        stamp = end or receipt or f.get("native") or f["seen"]
        if not a <= stamp < b and not (not end and (receipt or 0) < a <= f["seen"] < b):
            continue
        if f["conflict"]:
            conflicts += 1
        result.append((stamp, end, f))
    return sorted(result, key=lambda x: x[0]), overlaps, conflicts


class Channels:
    def __init__(self, changes):
        self.by_name = defaultdict(list)
        self.by_key = defaultdict(list)
        self.work = 0
        for lo, hi, c in changes:
            self.by_key[c["key"]].append((lo, hi, c))
            for name in set([c.get("scid"), *c.get("aliases", []), c["ref"]]):
                if name:
                    self.by_name[name].append((lo, hi, c))
        self.presence = {
            k: Windows(merge((lo, hi) for lo, hi, _ in rows)) for k, rows in self.by_key.items()
        }

    def resolve(self, name, start, end):
        # Require continuous, unique ownership of the alias throughout the part.
        rows = self.by_name.get(name, ())
        self.work += len(rows)
        if self.work > 3000000:
            raise OverflowError
        key = None
        edge = start
        for lo, hi, c in rows:
            if hi <= start:
                continue
            if lo > end:
                break
            if not c["key"] or (key and key != c["key"]) or (key and lo != edge) or lo > edge:
                return None
            key, edge = c["key"], hi
        if not key or edge <= end:
            return None
        return key

    def sample(self, key, t):
        rows = self.by_key.get(key, ())
        i = bisect_right(rows, t, key=lambda x: x[0]) - 1
        if i < 0 or rows[i][1] <= t or i and rows[i - 1][1] > t:
            return None
        return rows[i][2]


def actions(db, scope, a, b, known, channels, transfers):
    from decision_store import job_reader
    read_job = job_reader(db)
    from evidence import exists, bounded

    if not exists(db, "decision_state"):
        return []
    out = list(transfers.values())
    seen = set()
    for t, body in bounded(
        db.execute(
            "select at,body from decisions where kind='job' and at>=? and at<? and ingested<=? order by at,id",
            (a, b, known),
        )
    ):
        x = json.loads(read_job(body))
        if x.get("scope") != scope or x.get("purpose") == "fees":
            continue
        part = x.get("part") or {}
        state = x.get("result")
        key = (x.get("job"), x.get("receipt"), state)
        if all(key) and key in seen:
            continue
        seen.add(key)
        donor, dest = (channels.resolve(part.get(k), t, t) for k in ("source", "dest"))
        linked = bool(donor and dest and donor != dest and x.get("job") and x.get("receipt"))
        if state == "failed":
            continue
        if state == "settled" and x.get("payment") in transfers:
            continue
        out.append(
            dict(
                at=t,
                kind="possible intervention",
                keys=[donor, dest] if linked else [],
                state=state,
            )
        )
    for t, raw in bounded(
        db.execute(
            """select at,body from own_activity where src in ('journal','payments','invoices')
                   and at<? and seen<=? and (at>=? or seen>=?)""",
            (b, known, a, a),
        )
    ):
        x = json.loads(codec.activity(raw))
        if x.get("status") == "failed" or x.get("payment") in transfers:
            continue
        at = x.get("settledAt") or t
        if a <= at < b:
            out.append(
                dict(at=at, kind="own activity", state=x.get("status"), keys=[], source=x["src"])
            )
    return sorted(out, key=lambda x: x["at"])


def measure(row, events, breaks, covered, present, uncertain):
    """Consume older outflow once, FIFO. Discard outstanding lots at a boundary."""
    breaks_set = set(breaks)
    lots = deque()
    previous = None
    for t, group in groupby(events, key=lambda e: e["at"]):
        group = list(group)
        if previous is not None and (
            not covered.covers(previous, t)
            or not present.covers(previous, t)
            or uncertain.overlaps(previous, t + 1)
            or bisect_right(breaks, previous) != bisect_right(breaks, t)
        ):
            lots.clear()
        previous = t
        if (
            len(group) != 1
            or not group[0]["eligible"]
            or not covered.covers(t, t + 1)
            or t in breaks_set
            or uncertain.overlaps(t, t + 1)
        ):
            lots.clear()
            row["partial"] = True
            for event in group:
                leg = "out" if row["key"] == event["outKey"] else "in"
                event[leg + "Reason"] = (
                    "unordered tie"
                    if len(group) > 1
                    else ("unverified part" if not event["eligible"] else "gap or intervention")
                )
            continue
        event = group[0]
        if event["outKey"] == row["key"]:
            row["eligible"] += event["out"]
            lots.append([t, event["out"]])
        else:
            amount = event["in"]
            matches = []
            while lots and amount:
                origin, remaining = lots[0]
                used = min(amount, remaining)
                amount -= used
                lots[0][1] -= used
                row["offset"] += used
                matches.append(dict(outAt=origin, msat=used, elapsed=t - origin))
                if not lots[0][1]:
                    lots.popleft()
            if matches:
                event["matches"] = matches[:PAGE]
                event["matchedLots"] = len(matches)
                event["matched"] = event["in"] - amount
                event["elapsedRange"] = [matches[-1]["elapsed"], matches[0]["elapsed"]]
    row["remaining"] = row["eligible"] - row["offset"]
    row["share"] = ratio(row["offset"], row["eligible"])


def locks(c):
    return Counter(
        (x["amount"], x.get("expiry")) for x in c["locks"] if x.get("direction") == "out"
    )


def brackets(channels, target, samples, events, acts, covered, a, b, amount, uncertain):
    times = [x["at"] for x in events]
    activity = [x["at"] for x in acts]
    prior = None
    for t in samples:
        c = channels.sample(target, t)
        if not c:
            prior = None
            continue
        point = snapshot(c)
        prev, prior = prior, (t, c, point)
        if t < a or t >= b:
            continue
        if (
            not prev
            or prev[0] >= t
            or t - prev[0] > AGE
            or prev[0] < a
            or not channels.presence[target].covers(prev[0], t)
        ):
            yield dict(at=t, kind="sample", **point)
            continue
        lo, old, last = prev
        parts = events[bisect_right(times, lo) : bisect_right(times, t)]
        jobs = acts[bisect_right(activity, lo) : bisect_right(activity, t)]
        settled = [f for f in parts if f["kind"] == "settled"]
        changed = [
            name
            for name in ("connected", "state", "reserves", "limits", "slots", "local", "enforced")
            if c.get(name) != old.get(name)
        ]
        if (
            last == point
            and not parts
            and not jobs
            and not changed
            and old.get("locks") == c.get("locks")
        ):
            continue
        delta = {k: point[k] - last[k] if None not in (point[k], last[k]) else None for k in point}
        added = removed = None
        if delta["outstanding"] is not None:
            added = sum(x * n for (x, _), n in (locks(c) - locks(old)).items())
            removed = sum(x * n for (x, _), n in (locks(old) - locks(c)).items())
        clean = (
            covered.covers(lo, t)
            and not uncertain.overlaps(lo, t + 1)
            and all(
                f["eligible"] and not f.get("inHidden") and not f.get("outHidden") for f in settled
            )
        )
        net = sum((f["in"] or 0) if f["inKey"] == target else -(f["out"] or 0) for f in settled)
        residual = delta["owned"] - net if clean and delta["owned"] is not None else None
        causes = []
        if clean:
            if any(f["inKey"] == target for f in settled):
                causes.append("settled inflow")
            if any(f["outKey"] == target for f in settled):
                causes.append("settled outflow")
            if (delta["outstanding"] or 0) < 0 and delta["owned"] == 0:
                causes.append("temporary lock release")
            if any(j["kind"] == "linked transfer" for j in jobs):
                causes.append("linked intervention")
        if (
            not clean
            or residual != 0
            or changed
            or any(j["kind"] != "linked transfer" for j in jobs)
            or not causes
        ):
            causes.append("unresolved change")
        recovered = (
            None
            if None in (last["spendable"], point["spendable"])
            else last["spendable"] < amount <= point["spendable"]
        )
        yield dict(
            at=t,
            kind="balance bracket",
            recovered=recovered,
            start=lo,
            before=last,
            **point,
            delta=delta,
            added=added,
            removed=removed,
            forwardedNet=net,
            residual=residual,
            signals=causes,
            constraints=changed,
            covered=clean,
        )


def report(
    db, s, scope, q, notes, samples, forward, gaps, offset, transfers=None, uncertainties=()
):
    from evidence import load_channels

    a, b, target = q["start"], q["end"], q["channel"]
    raw, overlaps, conflicts = ledger(db, scope, s["epoch"], a, b, q["known"])
    earliest = min([a - AGE] + [f.get("receipt") or a for _, _, f in raw])
    changes, _ = load_channels(db, scope, earliest, b)
    channels = Channels(changes)
    valid = Windows(merge((t, t + AGE) for t in samples))
    gaps = Windows(gaps)
    # Segment boundaries include missed samples and explicit local gaps.
    spans = []
    for lo, hi in forward:
        i = max(0, bisect_right(valid.starts, lo) - 1)
        while i < len(valid.windows) and valid.windows[i][0] < hi:
            l, r = valid.windows[i]
            spans.append((max(lo, l), min(hi, r)))
            i += 1
    clean = []
    for lo, hi in merge(spans):
        i = max(0, bisect_right(gaps.starts, lo) - 1)
        while i < len(gaps.windows) and gaps.windows[i][0] < hi:
            l, r = gaps.windows[i]
            if l > lo:
                clean.append((lo, l))
            lo = max(lo, r)
            i += 1
        if lo < hi:
            clean.append((lo, hi))
    covered = Windows(clean)
    continuous = sum(hi - lo for lo, hi in clean)
    acts = actions(db, scope, a, b, q["known"], channels, transfers or {})
    boundaries = defaultdict(set)
    for act in acts:
        for k in act["keys"] or [None]:
            boundaries[k].add(act["at"])
    for lo, hi in gaps.windows:
        boundaries[None].update((lo, hi))
    uncertain = [(max(x["earliest"] or a, a), min(b, x["latest"] + 1)) for x in uncertainties]
    rows = {}
    streams = defaultdict(list)
    for lo, hi, c in changes:
        k = c["key"]
        if k and hi > a:
            rows[k] = dict(
                key=k,
                label=(c.get("scid") or "unannounced") + " · " + k[:10],
                incoming=0,
                outgoing=0,
                inParts=0,
                outParts=0,
                eligible=0,
                offset=0,
                partial=continuous < b - a or not channels.presence[k].covers(a, b),
            )
    fees = unknownFees = settled = carry = unlinked = untimed = missing = filtered = 0
    events = []
    if len(notes) * len(raw) > 2000000:
        raise OverflowError
    for stamp, end, f in raw:
        receipt = f.get("receipt")
        t0 = receipt or stamp
        status = f["status"]
        if f["conflict"]:
            status = "conflict"
        if status == "settled" and not end:
            untimed += 1
            status = "unknown settlement time"
        keys = [channels.resolve(f.get(k), t0, stamp) for k in ("incoming", "outgoing")]
        if keys[0] == keys[1]:
            keys = [None, None]
        inc, out, fee = f.get("in_msat"), f.get("out_msat"), f.get("fee_msat")
        event = dict(
            at=stamp,
            receipt=receipt,
            resolution=end,
            kind=status,
            source=f["source"],
            inKey=keys[0],
            outKey=keys[1],
            forwarded=out,
            fee=fee if status == "settled" else None,
            verified=fee is not None and out is not None and inc == out + fee,
            eligible=False,
            **{"in": inc, "out": out},
        )
        events.append(event)
        if status != "settled":
            if status in (
                "unknown settlement time",
                "conflict",
                "unknown",
                "interrupted",
                "offered",
            ):
                uncertain.append(
                    (
                        max(a, t0),
                        (
                            b
                            if status in ("unknown", "offered", "interrupted")
                            else min(b, max(stamp, f["seen"]) + 1)
                        ),
                    )
                )
                for k in keys:
                    boundaries[k].add(stamp)
                    if k in rows:
                        rows[k]["partial"] = True
            continue
        settled += 1
        carry += int(bool(receipt and receipt < a))
        fees += fee or 0
        unknownFees += int(fee is None)
        unlinked += int(not all(keys))
        missing += int(None in (inc, out))
        event["eligible"] = bool(
            all(keys)
            and receipt
            and event["verified"]
            and not f.get("across_pause")
            and not f.get("out_of_order")
            and not gaps.overlaps(t0, stamp + 1)
        )
        if not all(keys):
            boundaries[None].add(stamp)
        for k, amount, leg in zip(keys, (inc, out), ("in", "out")):
            if k not in rows:
                continue
            row = rows[k]
            channel = channels.sample(k, stamp)
            if not channel:
                continue
            hide = any(
                n["start"] <= stamp < n["end"]
                and (
                    n["type"] == "channel"
                    and n["key"] == k
                    and (
                        q["filter"] == "tests"
                        and n["purpose"] == "test"
                        or q["filter"] == "excluded"
                        and n["exclude"]
                    )
                    or q["filter"] == "owned"
                    and n["type"] == "owner"
                    and n["key"] == channel["owner"]
                )
                for n in notes
            )
            if hide:
                filtered += 1
                row["partial"] = True
                event[leg + "Hidden"] = True
                boundaries[k].add(stamp)
                continue
            row[leg + "Parts"] += 1
            row["incoming" if leg == "in" else "outgoing"] += amount or 0
            streams[k].append(event)
    if sum(len(v) for v in streams.values()) + len(rows) * len(boundaries[None]) > 2000000:
        raise OverflowError
    uncertain = Windows(merge(sorted(uncertain)))
    for k, row in rows.items():
        row["net"] = row["incoming"] - row["outgoing"]
        row["partial"] |= bool(unlinked or uncertain.windows)
        measure(
            row,
            streams[k],
            sorted(boundaries[None] | boundaries[k]),
            covered,
            channels.presence[k],
            uncertain,
        )
    incoming = sum(x["incoming"] for x in rows.values())
    outgoing = sum(x["outgoing"] for x in rows.values())
    selected = [f for f in events if target in (f["inKey"], f["outKey"])]
    activity = [x for x in acts if not x["keys"] or target in x["keys"]]
    history = list(
        brackets(
            channels, target, samples, selected, activity, covered, a, b, q["amount"], uncertain
        )
    )
    timeline = sorted(selected + activity + history, key=lambda f: f["at"])
    total = sum(hi - lo for lo, hi in forward)
    return dict(
        rows=list(rows.values()),
        incoming=incoming,
        outgoing=outgoing,
        fees=fees,
        parts=settled,
        residual=incoming - outgoing - fees,
        carry=carry,
        unlinked=unlinked,
        missing=missing,
        unknownFees=unknownFees,
        filtered=filtered,
        untimed=untimed,
        overlaps=overlaps,
        conflicts=conflicts,
        forwardNs=total,
        coveredNs=continuous,
        partial=bool(
            continuous < b - a
            or uncertain.windows
            or any(x["partial"] for x in rows.values())
            or missing
            or unlinked
            or untimed
            or conflicts
            or filtered
            or unknownFees
        ),
        timeline=timeline[offset : offset + PAGE],
        count=len(timeline),
        ledger=events[offset : offset + PAGE],
        records=len(events),
        offset=offset,
    )
