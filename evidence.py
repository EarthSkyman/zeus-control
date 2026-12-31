"""Authenticated local analysis. Independent read-only WAL snapshot per request."""

import obs_codec as codec
import json, re, time, sqlite3, threading
from collections import defaultdict
from contextlib import closing
from bisect import bisect_right
from availability import assess, merge, ratio, AGE, DAY
from live_store import NS, transport, state
from live_fields import digest
import decision_store as ds, market_store as ms, refill, waiting

LIMIT = 50000
READERS = threading.BoundedSemaphore(2)


def require(ok):
    if not ok:
        raise ValueError("Check profile, revision, selection and UTC dates.")


def exists(db, t):
    return db.execute("select 1 from sqlite_master where name=? and type='table'", (t,)).fetchone()


def bounded(cursor, n=LIMIT):
    for i, r in enumerate(cursor):
        if i >= n:
            raise OverflowError()
        yield r


def poll_limit(name):
    return int((ds.PERIOD.get(name, 60) * 1.5 + 1) * NS)


def record_poll(db, name, session, revision, now, complete):
    # A single latest cursor cannot distinguish an idle feed from an outage.
    db.execute(
        """create table if not exists poll_spans(id integer primary key,name text,session integer,revision integer,start integer,stop integer,ok integer)"""
    )
    db.execute("create index if not exists poll_recent on poll_spans(name,id)")
    db.execute("create index if not exists poll_expiry on poll_spans(stop)")
    last = db.execute(
        "select * from poll_spans where name=? order by id desc limit 1", (name,)
    ).fetchone()
    if (
        last
        and last["session"] == session
        and last["revision"] == revision
        and last["ok"] == complete
        and 0 < now - last["stop"] <= poll_limit(name)
    ):
        db.execute("update poll_spans set stop=? where id=?", (now, last["id"]))
    else:
        db.execute(
            "insert into poll_spans(name,session,revision,start,stop,ok) values(?,?,?,?,?,?)",
            (name, session, revision, now, now, complete),
        )
    db.execute(
        "delete from poll_spans where id in (select id from poll_spans where stop<? limit 16)",
        (now - 180 * DAY,),
    )


def notes(db, scope):
    if not exists(db, "analysis_notes"):
        return []
    return [
        dict(json.loads(body), revision=rev, evaluated=t)
        for rev, t, body in bounded(
            db.execute("select rev,at,body from analysis_notes where scope=? order by rev", (scope,)),
            1000,
        )
    ]


def effective(history, revision):
    latest = {}
    for n in history:
        if n["revision"] <= revision:
            latest[n["type"], n["key"], n["start"], n["end"]] = n
    return [n for n in sorted(latest.values(), key=lambda x: x["revision"]) if n["active"]]


def ns(value):
    require(isinstance(value, str) and re.fullmatch("[0-9]{1,19}", value))
    return int(value)


def edit(w, r):
    n = r["note"]
    require(
        type(n) == dict
        and set(n)
        == {"type", "key", "start", "end", "origin", "purpose", "confidence", "exclude", "active"}
    )
    require(
        n["type"] in ("owner", "job", "channel")
        and n["origin"] in ("manual", "external controller", "unknown", "dashboard")
        and n["purpose"] in ("test", "operating", "unknown")
        and n["confidence"] in ("confirmed", "estimated", "unknown")
        and type(n["active"]) == type(n["exclude"]) == bool
    )
    n = dict(n, start=ns(n["start"]), end=ns(n["end"]))
    require(
        0 < n["start"] < n["end"] < 2**63
        and (n["type"] == "owner" or n["end"] - n["start"] <= 180 * DAY)
    )
    with w.m.transaction(create=not w.m.path.exists()) as db:
        s = state(db, w.binding)
        scope = digest([1, w.binding, s["epoch"] if s else 1])
        w.room(s["budget"] if s else 1024)
        history = notes(db, scope)
        require(len(history) == r["revision"] < 1000)
        if n["type"] == "owner" and n["active"]:
            require(
                re.fullmatch("0[23][a-f0-9A-F]{64}", n["key"])
                and n["key"].lower() != w.cfg["node"].lower()
            )
            n["key"] = digest([scope, "hop", n["key"].lower()])
        else:
            require(re.fullmatch("[0-9a-f]{64}", n["key"]))
        if not n["active"]:
            require(
                any(
                    all(old[k] == n[k] for k in ("key", "type", "start", "end"))
                    for old in effective(history, len(history))
                )
            )
        db.execute(
            "create table if not exists analysis_notes(scope text,rev integer,at integer,body text,primary key(scope,rev)) without rowid"
        )
        db.execute(
            "insert into analysis_notes values(?,?,?,?)",
            (scope, len(history) + 1, time.time_ns(), json.dumps(n)),
        )
    return dict(revision=len(history) + 1)


def spans(times, age):
    last = None
    for t in times:
        if last is not None and 0 < t - last <= age:
            yield last, t
        last = t


def sources(db, s, a, b, now, samples, gaps, policy_gaps, known, forward_gaps, forward, coverage):
    out = []

    def add(name, status, old, ok, period, actual, windows, **extra):
        merged = merge((max(t, a), min(u, b)) for t, u in windows)
        if name in ("journal", "payments"):
            coverage[name] = merged
        if name == "forwards":
            if len(merged) > 50000:
                raise OverflowError()
            forward.extend(merged)
        covered = sum(u - t for t, u in merged)
        lag = now - ok if ok else None
        if status == "current" and period and (lag is None or lag > (period * 2 + 10) * NS):
            status = "stale"
        out.append(
            dict(
                source=name,
                status=status,
                oldest=old,
                firstReliable=merged[0][0] if merged else None,
                lastSuccess=ok,
                targetSeconds=period,
                actualSeconds=actual,
                lagNs=lag,
                coveredNs=covered,
                unknownNs=b - a - covered,
                elapsedNs=b - a,
                **extra,
            )
        )

    h = db.execute("select * from state").fetchone()
    checks = db.execute(
        "select at,epoch,error from checks where at>=? and at<? order by at", (a // NS - 90, b // NS + 1)
    )

    def health():
        last = None
        for t, epoch, err in bounded(checks, 350000):
            if last and last[1] == epoch and not err and 0 < t - last[0] <= 90:
                yield last[0] * NS, t * NS
            last = None if err else (t, epoch)

    old = db.execute("select min(at) from checks").fetchone()[0]
    add(
        "health",
        h["error"] or ("current" if h["mode"] == "running" else h["mode"]),
        old and old * NS,
        h["success"] and h["success"] * NS,
        60,
        h["cadence"],
        health(),
    )
    for f in db.execute("select * from live_feeds"):
        name = f["name"]
        windows = []
        if name in ("liquidity", "policy"):
            interruptions = gaps if name == "liquidity" else merge(sorted(gaps + policy_gaps))
            j = 0
            for t in samples:
                while j < len(interruptions) and interruptions[j][1] <= t:
                    j += 1
                if j == len(interruptions) or interruptions[j][0] > t:
                    windows.append(
                        (t, min(t + AGE, interruptions[j][0] if j < len(interruptions) else b))
                    )
            old = db.execute("select min(at) from live_samples").fetchone()[0]
        elif name == "forwards":
            old = db.execute("select min(seen) from live_parts").fetchone()[0]
            if exists(db, "forward_checks"):

                def horizons():
                    j = 0
                    for left, right in spans(
                        (
                            t
                            for _, t in bounded(
                                codec.checks(db, a - 8 * NS, min(known, b + 8 * NS)),
                                3500000,
                            )
                        ),
                        7500000000,
                    ):
                        while j < len(forward_gaps) and forward_gaps[j][1] <= left:
                            j += 1
                        if j == len(forward_gaps) or forward_gaps[j][0] >= right:
                            yield left, right

                windows = horizons()
        else:
            continue
        p = json.loads(f["progress"])
        add(
            name,
            (
                s["mode"]
                if s["mode"] != "running"
                else f["issue"] or p.get("uncertain") or ("current" if f["ok"] else "idle")
            ),
            old,
            f["ok"],
            5 if name == "forwards" else 60,
            f["cadence"],
            windows,
            catchingUp=f["issue"] == "catching up",
        )
    if exists(db, "decision_state"):
        on = db.execute("select enabled from decision_state").fetchone()[0]
        for f in db.execute("select * from decision_feeds"):
            name = f["name"]
            windows = (
                db.execute(
                    "select start,stop from poll_spans where name=? and ok and start<? and stop>? order by start",
                    (name, b, a),
                )
                if exists(db, "poll_spans")
                else []
            )
            status = (
                "off"
                if not on
                else (
                    "paused"
                    if s["mode"] != "running"
                    else f["issue"] or ("catching up" if f["backlog"] else "current")
                )
            )
            oldest = db.execute(
                "select min(at) from own_activity where src=? and seen<=?", (name, known)
            ).fetchone()[0]
            success = (
                db.execute(
                    "select max(case when stop<=? then stop else start end) from poll_spans where name=? and ok and start<=?",
                    (known, name, known),
                ).fetchone()[0]
                if exists(db, "poll_spans")
                else None
            )
            # A compressed run spanning the cutoff proves a check within one
            # maximum step before it, but never a check exactly at the cutoff.
            # Only credit the guaranteed prefix. No interpolated timestamps.
            supported = []
            compressed = False
            for lo, hi in bounded(windows):
                if hi > known:
                    compressed = True
                    hi = max(lo, known - poll_limit(name))
                supported.append((lo, hi))
            if name == "journal" and exists(db, "journal_sweeps"):
                # Legacy compressed runs keep their original cutoff rule.
                # A paginated sweep is visible only after its final page.
                scope = digest([1, s["binding"], s["epoch"]])
                last = db.execute(
                    "select max(known) from journal_sweeps where scope=? and known<=?", (scope, known)
                ).fetchone()[0]
                success = max(success or 0, last or 0) or None
                supported.extend(tuple(pair) for pair in bounded(db.execute(
                    """select start,through from journal_sweeps
                       where scope=? and known<=? and start<? and through>?""",
                    (scope, known, b, a),
                ), 60000))
                supported.sort()
            add(
                name,
                status,
                oldest,
                success,
                ds.PERIOD.get(name, 60),
                f["cadence"] / NS if f["cadence"] else None,
                supported,
                compressedCutoff=compressed,
            )
    if exists(db, "market_state"):
        on = db.execute("select enabled from market_state").fetchone()[0]
        for f in db.execute("select * from market_feed"):
            name = f["name"]
            old, last = db.execute(
                "select min(at),max(case when full then at end) from market_log where feed=?", (name,)
            ).fetchone()

            def complete():
                prev = None
                for t, full in bounded(
                    db.execute(
                        "select at,full from market_log where feed=? and at>=? and at<? order by at,id",
                        (name, a - 1800 * NS, b),
                    ),
                    350000,
                ):
                    if full and prev and t - prev <= min(f["period"] * 1.5, 900) * NS:
                        yield prev, t
                    prev = t if full else None

            add(
                name,
                "off" if not on else "paused" if s["mode"] != "running" else f["status"],
                old,
                last,
                f["period"],
                f["cadence"] / NS if f["cadence"] else None,
                complete(),
                encodedWrites=f["bytes"],
                gaps=f["gaps"],
            )
    for table, label in (("decision_state", "decisions"), ("market_state", "market")):
        if not exists(db, table):
            add(label, "off", None, None, None, None, [])
        elif not db.execute(
            "select 1 from " + ("decision_feeds" if label == "decisions" else "market_feed") + " limit 1"
        ).fetchone():
            add(
                label,
                "idle" if db.execute("select enabled from " + table).fetchone()[0] else "off",
                None,
                None,
                None,
                None,
                [],
            )
    return out


def activity_window(db, scope, q, changes, study):
    """Resolve retained identities and time bounds before slicing the ledger.

    own_age indexes creation, not settlement. A job observation is an upper
    bound, never a native completion. A missing payment ID cannot join sources.
    """
    a, b, known = q["start"], q["end"], q["known"]
    rows, jobs, times, uncertainties = [], [], {}, []
    settled, observations = defaultdict(list), {}
    anonymous, prepared, conflicts = [], {}, set()
    volume = late = orphan_cost = 0

    read_job = ds.job_reader(db)

    def count_bytes(raw):
        nonlocal volume
        volume += len(raw)
        if volume > 32 << 20:
            raise OverflowError()

    for at, raw in bounded(
        db.execute(
            "select at,body from decisions where kind='job' and at<=? and ingested<=? order by at,id",
            (known, known),
        )
    ):
        raw = read_job(raw)
        count_bytes(raw)
        d = json.loads(raw)
        require(d["scope"] == scope)
        key = d.get("payment")
        receipt = (d.get("job"), d.get("receipt"))
        if d.get("result") == "prepared" and all(receipt):
            part = d.get("part") or {}
            prepared.setdefault(receipt, (at, (part.get("source"), part.get("dest"))))
        if d.get("result") == "settled" and key:
            part = d.get("part") or {}
            identity = (receipt, part.get("source"), part.get("dest"), d.get("actualCost"))
            if key in observations and observations[key][1] != identity:
                conflicts.add(key)
            observations.setdefault(key, (at, identity, d))
        if a <= at < b or d.get("result") == "settled":
            jobs.append((at, d))

    # Intersect possible settlements with the selected funding generation.
    # An unscoped payment cannot be excluded on the basis of channel identity.
    periods = defaultdict(list)
    if study is not None:
        for lo, hi, c in changes:
            if c["key"] == study.target:
                periods[c["ref"]].append((max(a, lo), min(b, hi)))
    periods = {k: merge(sorted(v)) for k, v in periods.items()}
    work = 0

    def possible(earliest, latest, reason, endpoints=(), overlap=None):
        nonlocal work
        lo, hi = max(a, earliest or a), min(b, latest + 1)
        if hi <= lo:
            return
        windows = [(lo, hi)]
        if study is not None and endpoints and all(endpoints):
            windows = []
            for ref in set(endpoints):
                spans = periods.get(ref, ())
                work += len(spans)
                if work > 2000000:
                    raise OverflowError()
                windows.extend((max(lo, t), min(hi, u)) for t, u in spans if t < hi and u > lo)
        if study is not None:
            study.settlement_ranges.extend(windows)
        uncertainties.append(
            dict(
                earliest=earliest,
                latest=latest,
                reason=reason,
                affectsGeneration=bool(windows) if study is not None else None,
                possibleOverlapMsat=overlap,
            )
        )

    for raw, seen, t, key, src in bounded(
        db.execute(
            """select body,seen,at,payment,src from own_activity where
           (at>=? and at<?) or (src in ('payments','journal') and at<=?
           and (seen<=? or at<?))""",
            (a, b, known, known, b),
        )
    ):
        raw, key = codec.activity(raw), codec.text(key)
        count_bytes(raw)
        if seen > known:
            # The prior version is unavailable. Do not inspect its replacement.
            late += 1
            if study is not None and src in ("payments", "journal"):
                study.settlement_ranges.append((max(a, t) if src == "payments" else a, b))
            continue
        x = json.loads(raw)
        require(key == x.get("payment") and src == x["src"])
        if src in ("payments", "journal") and x["status"] == "settled":
            x["_seen"] = seen
            if key:
                settled[key].append(x)
            else:
                anonymous.append(x)
            continue
        if src == "payments" and x["status"] in ("pending", "unknown", "unresolved"):
            possible(t, known, "pending payment")
        if a <= t < b:
            rows.append(x)

    def resolution(x):
        stamp = x.get("settledAt")
        if stamp and x["at"] <= stamp <= x["_seen"]:
            return stamp

    # Index every retained unkeyed native part, including parts outside the
    # page. Temporal disjointness can rule out overlap, never prove a join.
    missing = []
    for x in anonymous:
        if x["src"] != "payments":
            continue
        exact = resolution(x)
        lo, hi = (exact, exact) if exact else (x["at"], x["_seen"])
        missing.append((lo, hi + 1))
        if not exact:
            possible(lo, hi, "native completion absent")
        if a <= hi < b:
            rows.append(x)
    unkeyed = waiting.Windows(merge(sorted(missing)))
    for x in anonymous:
        if x["src"] == "journal":
            # Never synthesize a join for a journal row without identity.
            possible(None, min(x["at"], x["_seen"]), "journal identity absent", overlap=x.get("fee"))
            if a <= x["at"] < b:
                rows.append(x)

    for key in sorted(set(settled) | set(observations)):
        group = settled.get(key, [])
        native = [x for x in group if x["src"] == "payments"]
        journal = [x for x in group if x["src"] == "journal"]
        if native and all(resolution(x) for x in native):
            when = max(resolution(x) for x in native)
            if a <= when < b:
                times[key] = when
                rows.extend(group)
            continue

        # Bounds are inclusive. No native creation means no inferred lower
        # bound unless the same job or preparation provides one.
        starts = [x["at"] for x in native]
        ends = [min(x["at"], x["_seen"]) for x in journal]
        if native:
            ends.append(max(x["_seen"] for x in native))
        endpoints = ()
        fee = None
        receipts = {(x.get("job"), x.get("receipt")) for x in journal}
        if key in observations:
            at, (receipt, src, dst, fee), d = observations[key]
            receipts.add(receipt)
            ends.append(at)
            if key not in conflicts:
                endpoints = (src, dst)
                for field in ("started", "created"):
                    if d.get(field):
                        starts.append(int(d[field]) * NS)
        if len(receipts) == 1 and key not in conflicts:
            receipt = next(iter(receipts))
            if receipt in prepared:
                begin, route = prepared[receipt]
                starts.append(begin)
                if not endpoints:
                    endpoints = route
                elif endpoints != route:
                    endpoints = ()
        elif len(receipts) > 1:
            endpoints = ()
        lo = max(starts, default=None)
        hi = min(ends)
        if lo and lo > hi:
            lo, hi = None, max(ends)
            endpoints = ()
        if hi < a or (lo and lo >= b):
            continue
        if not native and unkeyed.overlaps(lo or 0, hi + 1):
            # Keep the native subtotal. The overlapping observation has
            # neither an independent charge nor an attributable receipt.
            amounts = {x.get("fee") for x in journal if x.get("fee") is not None}
            amount = next(iter(amounts)) if len(amounts) == 1 else fee
            possible(lo, hi, "possible duplicate observation", endpoints, amount)
            continue
        reason = (
            "native completion absent"
            if native
            else "journal observation" if journal else "job confirmation"
        )
        possible(lo, hi, reason, endpoints)
        # Undated fees enter the known subtotal once at observation. The
        # interval above can affect earlier queries without moving the fee.
        if a <= hi < b:
            rows.extend(group)
            if not group and key not in conflicts:
                orphan_cost += fee or 0
    return rows, times, late, uncertainties, orphan_cost, jobs


def expenses(db, scope, q, changes, notes, report, study, transfers=None):
    a, b = q["start"], q["end"]
    if not ds.state(db, scope):
        return dict(status="decision evidence unavailable", net=None)
    rows, settled_times, late, uncertainties, orphan_cost, decisions = activity_window(
        db, scope, q, changes, study
    )
    payment_keys = {x.get("payment") for x in rows if x["status"] == "settled"}
    hints = {}
    visits = set()
    jobs = {}
    forked = set()
    manual = {}
    delivered = {}
    for at, d in decisions:
        if not a <= at < b and (d.get("result") != "settled" or d.get("payment") not in payment_keys):
            continue
        k = d.get("job")
        if not k:
            continue
        tag = next(
            (
                n
                for n in reversed(notes)
                if n["type"] == "job" and n["key"] == k and n["start"] <= at < n["end"]
            ),
            {},
        )
        part = d.get("part") or {}
        if (
            study is not None
            and d.get("result") == "prepared"
            and (d.get("actor") == "operator" or tag.get("origin") == "manual")
            and d.get("receipt")
            and a <= at < b
        ):
            manual.setdefault(d["receipt"], (at, part.get("source"), part.get("dest")))
        for hop in part.get("route", []):
            if any(
                n["type"] == "owner" and n["key"] == hop.get("node") and n["start"] <= at < n["end"]
                for n in notes
            ):
                visits.add(k)
        jobs[k] = dict(
            job=k, at=at, result=d.get("result"), ownedVisit=k in visits, annotation=tag.get("revision")
        )
        if d.get("result") == "settled" and d.get("payment"):
            key = d["payment"]
            delivered[key] = d.get("delivered")
            hint = (k, d.get("receipt"), part.get("source"), part.get("dest"), d.get("actualCost"))
            if key in hints and hints[key][1] != hint:
                forked.add(key)
            hints.setdefault(
                key,
                (at, hint, tag or {"origin": "manual" if d.get("actor") == "operator" else "unknown"}),
            )
    chain = [x for x in rows if x["src"] in ("chainmoves", "wallet")]
    lightning = ds.account(x for x in rows if x["src"] not in ("chainmoves", "wallet"))
    lightning["totals"]["gross"] += orphan_cost
    # An incomplete journal join must not erase a verified native subtotal.
    # Reuse the same multipart validation without accepting a conflicting link.
    missing = [
        x
        for x in rows
        if x["src"] == "payments"
        and x["status"] == "settled"
        and x.get("payment") not in lightning["links"]
    ]
    if missing:
        native = ds.account(x for x in missing if x.get("payment"))
        lightning["totals"]["gross"] += native["totals"]["gross"] + sum(
            x.get("fee") or 0 for x in missing if not x.get("payment")
        )
    tx = ms.reconstruct(db, "transactions", b - 1)[0] if chain and exists(db, "market_state") else {}
    fees = ms.chain(chain, tx)["totals"]
    cost = filtered = 0
    linked = []
    refs = {
        (x.get("payment"), x.get("job"), x.get("receipt"))
        for x in rows
        if x["src"] == "journal" and x["status"] == "settled"
    }
    if (len(hints) + len(manual)) * len(changes) > 2000000:
        raise OverflowError()
    episodes = report["shortages"]
    starts = [e["start"] for e in episodes]
    matched = set()
    if study is not None:
        for receipt, (at, src, dst) in manual.items():
            endpoints = [
                {c["key"] for lo, hi, c in changes if lo <= at < hi and c["ref"] == ref}
                for ref in (src, dst)
            ]
            keys = set.union(*endpoints)
            if study.target in keys and not (
                all(len(part) == 1 for part in endpoints) and len(keys) == 2 and None not in keys
            ):
                study.uncertain.append(at)
            elif study.target in keys:
                study.action(
                    at, "manual preparation", manual=True, role="attempt", receiptVerified=False
                )
    for key, v in lightning["links"].items():
        if key not in hints or key in forked:
            continue
        at, (job, receipt, src, dst, fee), tag = hints[key]
        if not receipt or (key, job, receipt) not in refs or fee != v["cost"]:
            continue

        recorded = at
        at = settled_times.get(key, recorded)
        if not a <= at < b:
            continue

        def find(x):
            found = [c["key"] for lo, hi, c in changes if lo <= at < hi and c["ref"] == x]
            return found[0] if len(found) == 1 else None

        donor, dest = find(src), find(dst)
        if transfers is not None and donor and dest and donor != dest and key in settled_times:
            transfers[key] = dict(
                at=at,
                kind="linked transfer",
                keys=[donor, dest],
                principal=delivered[key],
                paid=fee,
                state="settled",
                job=job,
            )
        if study is not None and donor and dest and donor != dest:
            matched.add(key)
            if study.target in (donor, dest):
                study.action(
                    at,
                    "paid refill" if fee else "own transfer",
                    cost=fee,
                    manual=tag.get("origin") == "manual",
                    recordedAt=recorded,
                    principalTransfer=delivered[key],
                    timeBasis=(
                        "payment resolution"
                        if key in settled_times
                        else "job observation · resolution unknown"
                    ),
                    timingUncertain=key not in settled_times,
                    role="return" if study.target == dest else "donor",
                    receiptVerified=True,
                )
        # Refill return is the outgoing side. Principal stays a transfer.
        main, counter = (donor, dest) if q["side"] == "in" else (dest, donor)
        if main != q["channel"] or not counter:
            continue
        pos = bisect_right(starts, at) - 1
        exact = not q["other"] or counter == q["other"]
        if pos >= 0 and at < episodes[pos]["end"]:
            item = episodes[pos]
            item["linkedRefills"] += 1
            item["pairRefills"] += int(exact)
            item["manualRefills"] += int(tag.get("origin") == "manual")
            item["ownedVisits"] += int(job in visits)
        if not exact:
            continue
        cost += fee
        kept = not (
            q["filter"] == "tests"
            and (tag.get("purpose") == "test" or v["test"] is True)
            or q["filter"] == "excluded"
            and (tag.get("exclude") or v["excluded"] is True)
            or q["filter"] == "owned"
            and job in visits
        )
        if kept:
            filtered += fee
        linked.append(dict(at=at, recordedAt=recorded, fee=fee, job=job, kept=kept))
    if study is not None:
        target_refs = {c["ref"] for _, _, c in changes if c["key"] == study.target}
        for x in rows:
            if x["src"] not in ("payments", "journal"):
                continue
            if x["src"] == "payments":
                if x.get("payment"):
                    for t in x.get("attempts", []):
                        if t.get("index") is not None:
                            study.linked_attempts.add((x["payment"], t["index"]))
                    if x.get("group") is not None:
                        study.groups.setdefault(x["payment"], set()).add(x["group"])
            if x.get("payment") not in matched and x["status"] != "failed":
                study.unlinked += 1
                # Undated payments already contribute their entire possible
                # interval, including portions outside the observation page.
                stamp = settled_times.get(x.get("payment"))
                if not x.get("payment") and x["src"] == "payments":
                    stamp = x.get("settledAt")
                if stamp:
                    # An observed job can rule out this generation without
                    # proving enough to allocate a fee to a channel.
                    key = x.get("payment")
                    if key in hints and key not in forked:
                        endpoints = hints[key][1][2:4]
                        if all(endpoints) and not target_refs.intersection(endpoints):
                            continue
                    study.uncertain.append(stamp)
        study.retries = sum(max(0, len(groups) - 1) for groups in study.groups.values())
    totals = lightning["totals"]
    gross = totals["gross"] + fees["gross"]
    unresolved = (
        sum(totals[k] + fees[k] for k in ("unknown", "unallocated", "ambiguous", "provisional"))
        + fees["unknownFee"]
        + late
        + len(uncertainties)
    )
    required = {"forwards", *ds.PERIOD}
    covered = {f["source"] for f in report["sources"] if not f["unknownNs"]}
    gaps = (
        exists(db, "decision_gaps")
        and db.execute(
            "select 1 from decision_gaps where scope=? and start<? and stop>=?", (scope, b, a)
        ).fetchone()
    )
    complete = required <= covered and not (
        unresolved
        or gross != cost
        or (
            cost
            and report["reconciliation"]["directionAllSizes"] != report["reconciliation"]["selection"]
        )
        or not report["reconciliation"]["matched"]
        or gaps
        or report["unresolvedOutcomes"]
        or report["unresolvedScope"]
        or report["gross"]["unknownFees"]
        or report["backfill"]["rows"]
    )
    # Full elapsed time, irrespective of how much was feasible.
    net = ratio((report["gross"]["fees"] - cost) * DAY, 1000 * (b - a)) if complete else None
    return dict(
        status="observed" if complete else "known subtotal only",
        nodeGross=gross,
        linkedCost=cost,
        filteredCost=filtered,
        unassigned=gross - cost,
        unresolved=unresolved,
        lateOrCorrected=late,
        timingUncertain=len(uncertainties),
        uncertainties=uncertainties,
        possibleOverlapMsat=sum(item["possibleOverlapMsat"] or 0 for item in uncertainties),
        possibleOverlapCount=sum(
            item["reason"] in ("possible duplicate observation", "journal identity absent")
            for item in uncertainties
        ),
        lightning=totals,
        chain=fees,
        jobs=list(jobs.values()),
        linked=linked,
        net=net,
        receipts=sum(x["src"] == "invoices" for x in rows),
        sends=sum(x["src"] == "payments" for x in rows),
    )


def load_channels(db, scope, a, b):
    changes = []
    options = {}
    read = codec.channel_reader(db)
    for row, start, stop, raw in bounded(
        db.execute(
            "select id,start,stop,body from live_channels where start<? and (stop is null or stop>?) order by start,id",
            (b, a),
        ),
        30000,
    ):
        c = json.loads(read(row, raw))
        key = digest([scope, "funding", c["generation"]]) if c.get("generation") else None
        c.update(
            row=row,
            key=key,
            owner=digest([scope, "hop", c["peer"]]) if c.get("peer") else None,
            ref=digest([scope, "channel", c.get("channel_id") or c.get("generation")]),
        )
        if key:
            options[key] = (c.get("scid") or "unannounced") + " · " + key[:10]
        changes.append((start, stop or b, c))
    return changes, options


def records(db, s, a, b, known, carried):
    result = []
    later = 0
    size = 0
    for i, first, seen, body, ref in bounded(
        db.execute(
            "select id,first,seen,body,ref from live_parts where epoch=? and first<=? and seen>=? order by seen,id",
            (s["epoch"], known, a),
        ),
        120000,
    ):
        if seen > known:
            prior = db.execute(
                "select at,body from live_history where part=? and at<=? order by id desc limit 1",
                (i, known),
            ).fetchone()
            if not prior:
                continue
            seen, body = prior
        size += len(body)
        if size > 48 << 20:
            raise OverflowError()
        f = json.loads(body)
        t = f.get("receipt") or f.get("native") or first
        if not a <= t < b:
            if (
                t < a
                and f.get("receipt")
                and f["status"] == "settled"
                and not ref.startswith("s:")
                and a <= (f.get("resolution") or 0) < b
            ):
                if len(carried) >= LIMIT:
                    raise OverflowError()
                carried.append((t, dict(f, seen=seen)))
            continue
        # The fork stream is not a second settlement ledger.
        if ref.startswith("s:") and f["status"] == "settled":
            later += 1
            continue
        if seen >= b:
            later += 1
        initial = f["status"]
        if first != seen:
            original = db.execute(
                "select body from live_history where part=? and at<=? order by id limit 1",
                (i, known),
            ).fetchone()
            initial = json.loads(original[0])["status"] if original else None
        result.append(
            (t, dict(f, first=first, seen=seen, initialStatus=initial, revised=first != seen))
        )
        if len(result) > LIMIT:
            raise OverflowError()
    return result, later


def analysis(db, w, s, scope, q, history, now, flow_offset=None):
    a, b = q["start"], q["end"]
    known = q["known"]
    changes, options = load_channels(db, scope, a, b)
    notes_now = effective(history, q["revision"])
    samples = []
    bad = []
    missing_policy = []
    for started, t, ok in bounded(
        db.execute(
            "select started,at,policies from live_samples where at>=? and at<? order by at,id",
            (a - AGE, b),
        ),
        400000,
    ):
        if started > t:
            bad.append([t, t + 1])
        if not ok:
            missing_policy.append([t, t + 1])
        samples.append(t)
    gapinfo = [
        dict(feed=k, start=t, end=u, reason=r)
        for k, t, u, r in bounded(
            db.execute(
                "select feed,start,stop,reason from live_gaps where start<? and coalesce(stop,?)>? order by start",
                (b, b, a - AGE),
            ),
            10000,
        )
    ]
    gaps = merge(
        sorted(bad + [[g["start"], g["end"] or b] for g in gapinfo if g["feed"] == "liquidity"])
    )
    policy_gaps = merge(
        sorted(missing_policy + [[g["start"], g["end"] or b] for g in gapinfo if g["feed"] == "policy"])
    )
    verified = []
    for at, raw in bounded(
        db.execute("select at,body from live_verified where at>=? and at<?", (a - AGE, b))
    ):
        v = json.loads(raw)
        if v.get("available", at) <= known:
            verified.append((at, v.get("channel")))
    carried = []
    parts, late = records(db, s, a, b, known, carried)
    base = dict(
        options=options,
        amounts=sorted({f["out_msat"] for _, f in parts if f.get("out_msat")}),
        revision=len(history),
        history=history,
        known=known,
        range=[a, b],
        budget=s["budget"],
    )
    if not q["channel"]:
        if not options:
            if flow_offset is not None:
                import directional

                base["flow"] = directional.report(
                    db, s, scope, q, notes_now, samples, [], gaps, flow_offset
                )
            return dict(base, status="No retained funding generations")
        q["channel"] = next(iter(options))
    require(q["channel"] != q["other"])
    base["simpleSizes"] = sorted(
        {
            c["capacity"] // (1000 * d) * 1000
            for _, _, c in changes
            if c["key"] == q["channel"]
            for d in (1000, 100, 10)
            if (c.get("capacity") or 0) >= 1000 * d
        }
    )
    forward = []
    coverage = {"forwards": forward, "payments": [], "journal": []}
    study = waiting.Study(q, w.fork, coverage) if q["side"] == "out" else None
    feeds = sources(
        db,
        s,
        a,
        b,
        now,
        samples,
        gaps,
        policy_gaps,
        known,
        merge((g["start"], g["end"] or b) for g in gapinfo if g["feed"] == "forwards"),
        forward,
        coverage,
    )
    report = assess(
        q, changes, samples, gaps, verified, parts, notes_now, scope, w.fork, policy_gaps, forward, study
    )
    report.update(
        base,
        selection=q,
        gaps=[g for g in gapinfo if (g["end"] or b) > a],
        lateOrStream=late,
        sources=feeds,
    )
    if exists(db, "decision_gaps"):
        report["gaps"].extend(
            dict(feed="decisions", start=t, end=u, reason=reason)
            for t, u, reason in bounded(
                db.execute(
                    "select start,stop,reason from decision_gaps where scope=? and start<? and stop>? order by start",
                    (scope, b, a),
                ),
                10000,
            )
        )
    report["backfill"] = dict(rows=0)
    if exists(db, "recovery_scope"):
        require(db.execute("select scope from recovery_scope").fetchone()[0] == scope)
        count, facts, disputed = db.execute(
            """select count(*),count(distinct fact),sum(reason in ('conflict','ambiguous multiset')) from recovery_evidence where at>=? and at<? and imported<=? and src='forwards'""",
            (a, b, known),
        ).fetchone()
        report["backfill"] = dict(
            rows=count,
            distinctFacts=facts,
            disputed=disputed or 0,
            basis="Node backfill by native evidence time · separate from live totals",
        )

    def ledger(events):
        return dict(
            parts=len(events),
            amountMsat=sum(x or 0 for x, y in events),
            feeMsat=sum(y or 0 for x, y in events),
            unknownFees=sum(y is None for x, y in events),
        )

    # Recount the retained authoritative population independently of alignment.
    expected = ledger(
        [(f.get("out_msat"), f.get("fee_msat")) for _, f in parts if f["status"] == "settled"]
    )
    aliases = defaultdict(list)
    lookup = changes
    if study is not None and carried:
        lookup, _ = load_channels(db, scope, min(t for t, _ in carried), b)
    for lo, hi, c in lookup:
        for name in (c.get("scid"), *c.get("aliases", [])):
            if name:
                aliases[name].append((lo, hi, c["key"]))
    work = 0

    def resolve(name, t):
        nonlocal work
        spans = aliases[name]
        i = bisect_right(spans, t, key=lambda v: v[0])
        work += i
        if work > 2000000:
            raise OverflowError()
        keys = {key for lo, hi, key in spans[:i] if t < hi}
        return keys.pop() if len(keys) == 1 else None

    if study is not None:
        for t, f in carried:
            study.part(
                t,
                f,
                resolve(f.get("incoming"), t),
                resolve(f.get("outgoing"), t),
                {},
                lambda k: None,
                lambda k: False,
                True,
            )
        study.confirm(resolve)
    selected = []
    direction = []
    for t, f in parts:
        if f["status"] != "settled":
            continue
        main, other = ("incoming", "outgoing") if q["side"] == "in" else ("outgoing", "incoming")
        if resolve(f.get(main), t) == q["channel"] and (
            not q["other"] or resolve(f.get(other), t) == q["other"]
        ):
            direction.append((f.get("out_msat"), f.get("fee_msat")))
            if f.get("out_msat") == q["amount"]:
                selected.append(direction[-1])
    actual = ledger(selected)
    report["reconciliation"] = dict(
        nodeLive=expected,
        directionAllSizes=ledger(direction),
        selection=actual,
        matched=(actual["parts"], actual["amountMsat"], actual["feeMsat"])
        == (report["gross"]["parts"], report["gross"]["msat"], report["gross"]["fees"]),
        basis="Current retained live facts by receipt, or native time if missing. Stream settlements and historical links separate.",
    )
    for source in report["sources"]:
        if source["source"] == "forwards":
            source.update(unresolved=report["unresolvedScope"], backfill=report["backfill"]["rows"])
    transfers = {} if flow_offset is not None else None
    report["expenses"] = expenses(db, scope, q, changes, notes_now, report, study, transfers)
    report["netReason"] = (
        "pending or unknown forward outcome" if report["unresolvedOutcomes"] else None
    )
    if report["netReason"]:
        report["expenses"].update(net=None, status="known subtotal only · " + report["netReason"])
    for item in report["shortages"]:
        labels = []
        if item["linkedRefills"]:
            labels.append("paid")
        if item["ownedParts"]:
            labels.append("adjacent owned")
        if item["ownedVisits"]:
            labels.append("owned route visit")
        if item["manualParts"] or item["manualRefills"]:
            labels.append("manual")
        if item["reverseParts"] or not labels:
            labels.append("unknown cause")
        item["activity"] = labels
        item["mixed"] = len(labels) > 1
    block = report["firstBlock"]
    if block:
        block["linkedRefills"] = next(
            (
                e["linkedRefills"]
                for e in report["shortages"]
                if block["start"] <= e["start"] < block["end"]
            ),
            0,
        )
    if exists(db, "market_state"):
        ms.state(db, scope)
        report["market"] = dict(
            db.execute(
                "select feed,max(at) from market_log where at<? and full group by feed", (b,)
            ).fetchall()
        )
    replay = refill.unknown("LND receipt order unavailable" if w.fork else "decision writer pending")
    if not w.fork and not w.decisions.lost and w.decisions.queue.empty():
        try:
            replay = refill.report(db, scope, b - 1)
        except (KeyError, ValueError, TypeError, IndexError, ArithmeticError):
            replay = refill.unknown("incomplete evidence")
    f = replay.get("facts")
    if f:
        match = [
            c["key"]
            for lo, hi, c in changes
            if lo <= f["sample"] < hi and c["ref"] == f["donor" if q["side"] == "in" else "return"]
        ]
        other = [
            c["key"]
            for lo, hi, c in changes
            if lo <= f["sample"] < hi and c["ref"] == f["return" if q["side"] == "in" else "donor"]
        ]
        if match != [q["channel"]] or q["other"] and other != [q["other"]] or not a <= f["at"] < b:
            replay = refill.unknown("latest refill outside selection")
        elif isinstance(replay.get("estimate"), dict):
            replay["elapsedNs"] = replay["estimate"]["at"] - f["at"]
    if study is not None:
        study.guarded = study.guarded or bool(w.decisions.lost or not w.decisions.queue.empty())
        report.update(
            comparison=study.finish(report),
            episodes=study.episodes,
            attempts=study.events,
            movements=study.movements,
            interventions=study.actions,
        )
    report["waiting"] = {k: v for k, v in replay.items() if k != "steps"}
    if flow_offset is not None:
        import directional

        try:
            report["flow"] = directional.report(
                db,
                s,
                scope,
                q,
                notes_now,
                samples,
                forward,
                gaps,
                flow_offset,
                transfers,
                report["expenses"].get("uncertainties", []),
            )
        except OverflowError:
            report["flow"] = dict(limited=True)
    return report


def page(out, offset):
    out["counts"] = {}
    for k in (
        "events",
        "episodes",
        "attempts",
        "movements",
        "interventions",
        "shortages",
        "intervals",
        "gaps",
        "history",
        "amounts",
        "sources",
        "jobs",
        "linked",
        "uncertainties",
        "options",
    ):
        root = out.get("expenses", {}) if k in ("jobs", "linked", "uncertainties") else out
        if k not in root:
            continue
        x = root[k]
        if k == "options":
            if len(x) > 2000:
                raise OverflowError()
            continue
        out["counts"][k] = len(x)
        root[k] = x[offset : offset + 25]
    return out


def support(out):
    episode = out.get("firstShortage") or {}
    summary = {
        k: episode[k]
        for k in (
            "shortfall",
            "knownMsat",
            "missingAmounts",
            "reverseParts",
            "linkedRefills",
            "unresolvedTiming",
        )
        if k in episode
    }
    if episode:
        summary["restored"] = episode["restoredAt"] is not None
    return dict(
        shortage=summary,
        net=out.get("expenses", {}).get("net"),
        **{
            k: out.get(k)
            for k in (
                "elapsed",
                "coverage",
                "rate",
                "ppm",
                "gross",
                "outcomes",
                "aligned",
                "unaligned",
                "independentMissing",
                "firstMissing",
                "unresolvedScope",
                "unresolvedOutcomes",
                "netReason",
                "intensity",
                "reverseParts",
            )
        },
    )


def request(w, r):
    require(
        w.cfg.get("node")
        and r.get("node") == w.cfg["node"]
        and type(r.get("revision")) == int
        and r["revision"] >= 0
    )
    common = {"action", "node", "operation", "revision"}
    op = r["operation"]
    if op == "edit":
        require(set(r) == common | {"note"})
        return edit(w, r)
    flow_offset = r.get("flowOffset")
    if "flowOffset" in r:
        require(op == "page" and type(flow_offset) == int and 0 <= flow_offset <= 500000)
        common.add("flowOffset")
    band = {"low", "high"} if "low" in r or "high" in r else set()
    require(
        op in ("page", "support")
        and set(r)
        == common
        | band
        | {"channel", "other", "amount", "start", "end", "side", "known", "filter", "offset"}
    )
    now = time.time_ns()
    q = dict(
        r, start=ns(r["start"]), end=ns(r["end"]), known=ns(r["known"]) or now, amount=ns(r["amount"])
    )
    require(
        0 < q["amount"] <= 2100000000000000000
        and q["side"] in ("in", "out")
        and q["filter"] in ("all", "tests", "excluded", "owned")
        and type(q["offset"]) == int
        and 0 <= q["offset"] <= 500000
    )
    if band:
        q.update(low=ns(r["low"]), high=ns(r["high"]))
        require(q["side"] == "out" and 0 < q["low"] <= q["high"] <= 2100000000000000000)
    require(all(v == "" or re.fullmatch("[a-f0-9]{64}", v) for v in (q["channel"], q["other"])))
    require(
        now - 180 * DAY - 60 * NS <= q["start"] < q["end"] <= q["known"] <= now
        and q["end"] - q["start"] <= 180 * DAY
    )
    for k in common - {"revision"}:
        q.pop(k)
    if not w.m.path.exists():
        return dict(status="No observations yet", revision=0, history=[])
    if not READERS.acquire(False):
        return dict(status="Analysis busy · retry later")
    try:
        # Never hold the collector lock while scanning historical evidence.
        physical = w.m.secure()
        with closing(sqlite3.connect(w.m.path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
            db.row_factory = sqlite3.Row
            deadline = time.monotonic() + 8
            db.set_progress_handler(lambda: int(time.monotonic() > deadline), 5000)
            db.execute("pragma trusted_schema=off")
            db.execute("begin")
            require(db.execute("select profile from state").fetchone()[0] == w.m.profile)
            s = state(db, w.binding)
            scope = digest([1, w.binding, s["epoch"] if s else 1])
            history = [n for n in notes(db, scope) if n["evaluated"] <= q["known"]]
            if not s:
                return transport(
                    dict(
                        status="No live observations",
                        revision=len(history),
                        history=history,
                        activeRevisions=[n["revision"] for n in effective(history, len(history))],
                    )
                )
            if q["revision"] == 0 and not r["known"].strip("0"):
                q["revision"] = len(history)
            require(q["revision"] <= len(history))
            out = analysis(db, w, s, scope, q, history, now, flow_offset)
            out["activeRevisions"] = [n["revision"] for n in effective(history, len(history))]
            if op == "support":
                return transport(support(out))
            out["disk"] = dict(
                physicalBytes=physical,
                dbBytes=w.m.path.stat().st_size,
                walBytes=sum(p.stat().st_size for p in w.m.home.glob("observations.sqlite-wal")),
                basis="Current files including indexes and sidecars. Encoded writes do not predict daily growth.",
            )
            return transport(page(out, q["offset"]))
    except (OverflowError, sqlite3.OperationalError):
        return dict(status="Read limit or busy store · narrow the UTC interval", limited=True)
    finally:
        READERS.release()
