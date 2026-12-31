"""Descriptive one-node waiting evidence. No database or command dependencies."""

from bisect import bisect_left, bisect_right
from collections import Counter
from availability import quote, ratio, merge, NS

HOUR = 3600 * NS
OUTCOMES = ("restored", "attempt", "intervention", "neither", "unresolved")


def population(rows):
    counts = Counter({k: 0 for k in OUTCOMES})
    censored = 0
    for e in rows:
        if e["priorSufficient"] is None:
            censored += 1
        else:
            counts[e["first"]] += 1
    n = sum(counts.values())
    r = counts["restored"]
    return dict(
        n=n,
        leftCensored=censored,
        counts=counts,
        lower=ratio(r, n),
        upper=ratio(r + counts["unresolved"], n),
    )


def fits(room, amount):
    return None if room is None or amount is None else room >= amount


def snapshot(c):
    locks = c.get("locks")
    outgoing = None
    if locks is not None and all(
        l.get("direction") in ("in", "out") and l.get("amount") is not None for l in locks
    ):
        outgoing = sum(l["amount"] for l in locks if l["direction"] == "out")
    return dict(spendable=c["outbound"], owned=c.get("owned"), outstanding=outgoing)


def prices(c):
    p = c.get("enforced") or {}
    if None in (p.get("base"), p.get("ppm")):
        p = c.get("local") or c.get("gossip_out") or {}
    if None not in (p.get("base"), p.get("ppm")):
        return p["base"], p["ppm"]


class Study:
    """Consume the existing availability sweep. Each receipt belongs to one generation."""

    def __init__(self, q, fork, coverage):
        self.q = q
        self.fork = fork
        self.coverage = coverage
        self.target = q["channel"]
        self.x = q["amount"]
        self.low = q.get("low", self.x)
        self.high = q.get("high", self.x)
        self.elapsed = Counter(sufficient=0, short=0, unknown=0)
        self.causes = Counter()
        self.episodes = []
        self.current = None
        self.prior = None
        self.events = []
        self.ties = 0
        self.movements = []
        self.actions = []
        self.breaks = []
        self.price = None
        self.generation_checks = []
        self.work = 0
        self.ambiguous = 0
        self.hidden = []
        self.absent = []
        self.uncertain = []
        self.settlement_ranges = []
        self.unlinked = 0
        self.linked_attempts = set()
        self.groups = {}
        self.retries = 0
        self.guarded = False

    def tick(self, t, u, last, latest, c, reason, kept, present):
        # Native room is already net. Lock deltas describe the samples only.
        if not present:
            self.absent.append((t, u))
        if not kept:
            self.hidden.append((t, u))
        price = prices(c) if c and not reason else None
        changed = price is None or self.price != price
        if changed:
            self.breaks.append(t)
        self.price = price
        if reason:
            self.elapsed["unknown"] += u - t
            self.causes[reason] += u - t
            self.prior = None
            if self.current:
                self.current.update(stop=reason, end=t)
                self.current = None
            return
        enough = c["outbound"] >= self.x
        self.elapsed["sufficient" if enough else "short"] += u - t
        if enough:
            if self.current:
                e = self.current
                e.update(
                    restored=t,
                    end=t,
                    after=snapshot(c),
                    stop="sufficient sample",
                    minimumWaitNs=e["lastShort"] - e["start"],
                    maximumWaitNs=t - e["priorSufficient"] if e["priorSufficient"] is not None else None,
                )
                self.current = None
            self.prior = latest
            return
        if not self.current:
            self.current = dict(
                start=t,
                firstShort=last,
                priorSufficient=self.prior,
                deficit=self.x - c["outbound"],
                initial=c["outbound"],
                restored=None,
                after=None,
                kept=kept,
                present=present,
                openingChange=changed,
                stop="cutoff",
                end=self.q["end"],
                price=price,
            )
            self.episodes.append(self.current)
        self.current.update(lastShort=latest, before=snapshot(c))
        self.prior = None

    def part(self, t, f, a, b, valid, trusted, excluded, tied):
        target = self.target
        amt = f.get("out_msat")
        receipt = f.get("receipt")
        resolution = f.get("resolution")
        status = f["status"]
        if not b and (amt is None or self.low <= amt <= self.high):
            self.ambiguous += 1
            self.uncertain.append(t)
        if target not in (a, b):
            return
        reliable = bool(
            receipt == t
            and not tied
            and not f.get("across_pause")
            and not f.get("out_of_order")
            and not f.get("in_flight")
        )
        if (
            t >= self.q["start"]
            and b == target
            and (not self.q["other"] or a == self.q["other"] or not a)
        ):
            c = trusted(target)
            room = c.get("outbound") if reliable and c else None
            if tied:
                self.ties += 1
            self.events.append(
                dict(
                    at=t,
                    receipt=receipt,
                    known=f.get("seen"),
                    amount=amt,
                    status=status,
                    resolution=resolution,
                    tied=tied,
                    roomBefore=room,
                    ordered=reliable and bool(a and a != b),
                    inBand=None if amt is None else self.low <= amt <= self.high,
                    kept=not (excluded(a) or excluded(b)),
                    fitsBefore=fits(room, amt),
                )
            )
        if status != "settled" or not resolution or resolution >= self.q["end"]:
            return
        if (
            not receipt
            or not a
            or not b
            or a == b
            or receipt >= resolution
            or f.get("across_pause")
            or resolution > f.get("seen", self.q["known"])
        ):
            self.ambiguous += 1
            return
        reverse = a == target

        def fee(k):
            if not reliable or not amt:
                return None
            need = quote(trusted(a) or {}, trusted(k) or {}, amt, self.fork)
            return need - amt if need is not None else None

        parallels = []
        if reverse and b in valid and valid[b].get("peer"):
            for k, c in valid.items():
                if k not in (a, b) and c.get("peer") == valid[b]["peer"]:
                    self.work += 1
                    if self.work > 50000:
                        raise OverflowError()
                    state = trusted(k)
                    room = state.get("outbound") if reliable and state else None
                    parallels.append(
                        dict(
                            generation=k,
                            quote=fee(k),
                            room=room,
                            fits=room >= amt if room is not None and amt else None,
                        )
                    )
        self.generation_checks.append((f["incoming"], a, f["outgoing"], b))
        self.movements.append(
            dict(
                receipt=receipt,
                resolution=resolution,
                known=f.get("seen"),
                reverse=reverse,
                exit=b,
                amount=amt,
                entering=f.get("in_msat"),
                fee=f.get("fee_msat"),
                quote=fee(b),
                parallel=parallels,
            )
        )

    def confirm(self, resolve):
        confirmed = []
        for m, (incoming, a, outgoing, b) in zip(self.movements, self.generation_checks):
            t = m["resolution"]
            if resolve(incoming, t) == a and resolve(outgoing, t) == b:
                confirmed.append(m)
            else:
                self.ambiguous += 1
        self.movements = confirmed

    def action(self, at, kind, **details):
        self.actions.append(dict(at=at, kind=kind, **details))

    def classify(self, e, events, actions, limit, selected):
        start = e["start"]
        horizon = start + HOUR
        restored = e["restored"]
        # No receipt may serve two starts. Check only up to the first competing
        # event, or require the entire hour for a "neither" observation.
        candidates = []
        group = []
        for f in events:
            if group and f["at"] != group[0]["at"]:
                break
            if selected and not f["kept"] or f["inBand"] is False:
                continue
            if f["amount"] is not None and f["amount"] <= e["initial"]:
                continue
            group.append(f)
        nextpart = group[0] if len(group) == 1 else None
        if group:
            stamp = group[0]["at"]
            if any(not f["ordered"] or f["amount"] is None for f in group):
                reason = (
                    "tied timestamps"
                    if len(group) > 1 or group[0]["tied"]
                    else "unknown amount or timing"
                )
                candidates.append((stamp, "unresolved", reason))
            else:
                candidates.append((stamp, "attempt", "exceeded opening short room"))
        if not selected:
            e["nextAttempt"] = nextpart
            e["simultaneousAttempts"] = len(group) if len(group) > 1 else 0
            e["restoredForPart"] = None
            if nextpart and restored and nextpart["at"] > restored:
                e["restoredForPart"] = nextpart["fitsBefore"]
                e["fitAtRestoration"] = fits(e["after"]["spendable"], nextpart["amount"])
        if restored and restored < horizon:
            candidates.append((restored, "restored", "first sufficient observation"))
        for item in actions:
            # Operator activity is independently observable. A scheduled
            # confirmation alone cannot date an intervention after onset.
            if item.get("timingUncertain") and not item.get("manual"):
                continue
            if item["at"] < horizon:
                candidates.append((item["at"], "intervention", item["kind"]))
        candidates.sort()
        t, first, why = candidates[0] if candidates else (horizon, "neither", "covered horizon")
        if e["priorSufficient"] is None:
            return "unresolved", "left-censored start"
        if self.fork:
            return "unresolved", "receipt order unavailable"
        if e["price"] is None:
            return "unresolved", "missing prior price"
        if e["openingChange"]:
            return "unresolved", "price changed at start"
        if t >= limit and limit < horizon:
            return "unresolved", e["stop"]
        if t > self.q["end"]:
            return "unresolved", "insufficient follow-up"
        through = min(t + 1, horizon)
        if self.coverage["absent"].overlaps(start, through):
            return "unresolved", "counterpart unavailable"
        if selected and self.coverage["hidden"].overlaps(start, through):
            return "unresolved", "filter interrupted follow-up"
        for name in ("forwards", "payments", "journal"):
            if not self.coverage[name].covers(start, through):
                return "unresolved", name + " coverage incomplete"
        if self.guarded or self.coverage["decisions"].overlaps(start, through):
            return "unresolved", "decision evidence incomplete"
        if first != "intervention" and self.coverage["settlements"].overlaps(start, through):
            return "unresolved", "possible settlement during follow-up"
        if self.coverage["uncertain"].overlaps(start, through):
            return "unresolved", "ambiguous scope or own movement"
        i = bisect_right(self.breaks, start)
        if i < len(self.breaks) and self.breaks[i] < through:
            return "unresolved", "price or generation changed"
        if len(candidates) > 1 and candidates[1][0] == t or t == start:
            return "unresolved", "tied timestamps"
        if first in ("attempt", "intervention") and restored and e["lastShort"] <= t <= restored:
            return "unresolved", "inside restoration bracket"
        if first == "attempt" and any(f["fitsBefore"] is not False for f in group):
            return "unresolved", "request already fits or lacks fresh room"
        if first == "restored" and group:
            if any(not f["ordered"] or f["amount"] is None for f in group):
                return "unresolved", (
                    "tied receipts with uncertain timing"
                    if len(group) > 1
                    else "unknown amount or timing"
                )
            supported = {f["amount"] <= self.x or f["fitsBefore"] is True for f in group}
            if len(supported) > 1:
                return "unresolved", "tied receipts with different size support"
            if False in supported:
                return "unresolved", "larger size not supported before receipt"
        return first, why

    def finish(self, report):
        for k, windows in (
            ("settlements", self.settlement_ranges),
            ("hidden", self.hidden),
            ("absent", self.absent),
            ("uncertain", [(t, t + 1) for t in self.uncertain]),
            ("decisions", [(g["start"], g["end"]) for g in report["gaps"] if g["feed"] == "decisions"]),
        ):
            self.coverage[k] = merge(sorted(windows))
        self.coverage = {k: Windows(v) for k, v in self.coverage.items()}
        self.movements.sort(key=lambda m: m["resolution"])
        self.actions.sort(key=lambda m: m["at"])
        times = [r["resolution"] for r in self.movements]
        receipts = [r["at"] for r in self.events]
        # Count tied parts before pagination. Keep individual prior size checks.
        counts = Counter(receipts)
        counts.update(action["at"] for action in self.actions)
        for f in self.events:
            if counts[f["at"]] > 1 and not f["tied"]:
                f["tied"] = True
                self.ties += 1
        paid = [r["at"] for r in self.actions]
        for i, e in enumerate(self.episodes):
            start = e["start"]
            nextstart = self.episodes[i + 1]["start"] if i + 1 < len(self.episodes) else self.q["end"]
            limit = min(nextstart, self.q["end"] if e["restored"] else e["end"])
            until = min(limit, start + HOUR)
            events = self.events[bisect_left(receipts, start) : bisect_left(receipts, until)]
            actions = self.actions[bisect_left(paid, start) : bisect_left(paid, limit)]
            for f in events:
                f["episode"] = i + 1
                f["exceedsInitial"] = f["amount"] > e["initial"] if f["amount"] is not None else None
            e["first"], e["reason"] = self.classify(e, events, actions, limit, False)
            e["selectedFirst"], e["selectionReason"] = self.classify(e, events, actions, limit, True)
            e["number"] = i + 1
            e["attemptCount"] = len(events)
            e["followUpEnd"] = until
            e["selectedAttempts"] = sum(x["kept"] for x in events)
            e["competingActions"] = sum(item["at"] < until for item in actions)
            if not e["restored"]:
                continue
            lo, hi = e["lastShort"], e["restored"]
            delta = {
                k: e["after"][k] - v if v is not None and e["after"][k] is not None else None
                for k, v in e["before"].items()
            }
            moves = self.movements[bisect_right(times, lo) : bisect_left(times, hi)]
            for m in moves:
                m["episode"] = i + 1
                m["earlierPending"] = m["receipt"] < lo
            reverse = [r for r in moves if r["reverse"]]
            interventions = [a for a in actions if lo < a["at"] < hi]
            signals = []
            if reverse:
                signals.append("reverse flow observed")
            if not self.coverage["forwards"].covers(lo, hi):
                signals.append("incomplete movement coverage")
            ambiguous = bool(
                bisect_left(times, hi) != bisect_right(times, hi)
                or bisect_left(times, lo) != bisect_right(times, lo)
            )
            if ambiguous:
                signals.append("settlement tied with sample")
            if self.coverage["uncertain"].overlaps(lo, hi):
                signals.append("unresolved movement")
            if len(moves) > len(reverse):
                signals.append("outgoing settlement")
            if (delta["outstanding"] or 0) < 0:
                signals.append("outgoing locks decreased · disposition unknown")
            signals.extend(sorted({a["kind"] for a in interventions}))
            e.update(
                delta=delta,
                signals=signals or ["unexplained"],
                mixed=len(signals) > 1,
                reverseParts=len(reverse),
                interventions=len(interventions),
                reverseKnownFees=sum(r["fee"] or 0 for r in reverse),
                missingFees=sum(r["fee"] is None for r in reverse),
                reverseKnownMsat=sum(r["entering"] or 0 for r in reverse),
                missingAmounts=sum(r["entering"] is None for r in reverse),
            )
        selected = [dict(e, first=e["selectedFirst"]) for e in self.episodes if e["kept"]]
        elapsed = sum(self.elapsed.values())
        assert elapsed == self.q["end"] - self.q["start"]
        return dict(
            room=self.elapsed,
            observedFraction=ratio(self.elapsed["sufficient"], elapsed - self.elapsed["unknown"]),
            unknownReasons=self.causes,
            mainUnknown=next(iter(self.causes.most_common(1)), [None])[0],
            full=population(e for e in self.episodes if e["present"]),
            selected=population(selected),
            horizonNs=HOUR,
            low=self.low,
            high=self.high,
            attempts=len(self.events),
            inBand=sum(x["inBand"] is True for x in self.events),
            receipts=sum(bool(x["receipt"]) for x in self.events),
            unknownAmounts=sum(x["amount"] is None for x in self.events),
            timingUnknown=sum(not x["ordered"] for x in self.events),
            ambiguous=self.ambiguous,
            outcomes=Counter(x["status"] for x in self.events),
            retryAttempts=self.retries,
            linkedNativeAttempts=len(self.linked_attempts),
            ties=self.ties,
            unlinkedOwn=self.unlinked,
        )


class Windows:
    def __init__(self, windows):
        self.windows = windows
        self.starts = [t for t, u in windows]

    def covers(self, a, b):
        i = bisect_right(self.starts, a) - 1
        return i >= 0 and self.windows[i][1] >= b

    def overlaps(self, a, b):
        i = bisect_left(self.starts, b) - 1
        return i >= 0 and self.windows[i][1] > a
