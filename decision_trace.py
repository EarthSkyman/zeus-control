"""OBS-05. Project at the producer boundary. No I/O or financial calls in hooks."""

import ast
import contextvars
import functools
import hashlib
import itertools
import json
import math
import time

VERSION = "OBS-05.1"
_ctx = contextvars.ContextVar("decision", default=None)
_serial = itertools.count()
PARAMS = """model progressive interpolation jointFit jointPoints baseAdjustment ppmAdjustment deviation steepness central outbound lowerBand upperBand evidence limit low high floor ceiling target intervalHours intervalMinutes windowHours limitSpeed stepPercent baseStep ppmStep
compensate minimum maximum fee daily weekly reserve horizon days cooldown roi ppm interval hours batch
amount rate max maxfee max_ppm channel_limit margin auto auto_target rounds memory retry_pct exclude_failed
seconds verify_seconds sat base enabled sequential capChannel capRate channelLimit maxPpm autoTarget
autoTime verifySeconds retryPct excludeFailed revision due start checked reset spare request demand owned
capacity fee_msat change nextBase nextPpm spend receive usable private trigger target_ratio priority
allow_source allow_destination max_amount max_fee_ppm incoming outgoing revenue count shortage paid""".split()
ACTIONS = set(
    """advanced_fee_preview advanced_fee_save advanced_fee_exclude advanced_fee_enable advanced_fee_disable advanced_fee_batch
fee_preview fee_save fee_exclude fee_enable fee_disable fee_force fee_batch save_data_exclusions
save_rebalance_profile stop_rebalance stop_advanced force_rebalance cancel_rebalance strategy economic_save economic_simulate
economic_lab review execute estimate safety""".split()
)
CHANGES = ACTIONS - set(
    "advanced_fee_preview advanced_fee_batch fee_preview fee_force fee_batch economic_simulate economic_lab review execute estimate force_rebalance cancel_rebalance".split()
)
REASONS = {
    "protected channel or peer",
    "offline",
    "funding change in flight",
    "Too few independent offers",
    "Private, protected or inactive",
    "Zero fee protected",
    "Excluded",
    "Fee updates unavailable",
    "Incomplete policy",
    "Outbound balance unavailable",
    "Cooling down",
    "Outside scope",
    "Unchanged",
    "Rebalance unavailable",
    "Incomplete balance or pending HTLC",
    "Outside hard limits",
    "Insufficient estimated return",
    "No complementary channels outside this band.",
    "Insufficient endpoint liquidity for requested transfer.",
    "No active circular path found at this amount. Public liquidity is unknown.",
    "Maximum fee rate would be exceeded.",
    "Cumulative maximum fee would be exceeded.",
    "Remaining amount below the minimum part.",
    "Insufficient source after fees.",
}


def reason(x):
    return str(x) if str(x) in REASONS else "guard refused or unavailable"


def numeric(obj, keys=PARAMS):
    return {
        k: obj[k]
        for k in keys
        if k in obj and (obj[k] is None or type(obj[k]) in (int, bool, float) and math.isfinite(obj[k]))
    }


def encode(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(x):
    return hashlib.sha256(encode(x).encode()).hexdigest()


def ref(kind, value):
    if value is not None:
        if kind == "payment" and isinstance(value, str):
            value = value.lower()
        return digest([_ctx.get()["sink"].scope, kind, value])


def quiet(fn):
    @functools.wraps(fn)
    def hook(*args, **kw):
        ctx = _ctx.get()
        if ctx is not None:
            try:
                return fn(*args, **kw)
            except Exception:
                ctx["sink"].loss("projection")

    return hook


@quiet
def note(kind, why, **data):
    ctx = _ctx.get()
    # A review may also reconcile a prior payment. Preserve those updates.
    if ctx.get("review_only") and not ctx.get("raw") and kind not in ("job", "outcome", "verification"):
        return
    ctx["sink"].put(
        dict(
            version=VERSION,
            run=ctx["run"],
            actor=ctx["actor"],
            mode=ctx["mode"],
            revision=ctx.get("revision"),
            strategy=ctx.get("strategy"),
            kind=kind,
            reason=why,
            at=time.time_ns(),
            passive=ctx.get("passive", False),
            **data,
        )
    )


def settings(x):
    out = numeric(x)
    for k in ("channels", "peers", "excludedPeers", "ids", "scope"):
        if isinstance(x.get(k), list):
            out[k] = sorted(ref("peer" if k in ("peers", "excludedPeers") else "channel", v) for v in x[k])
    for k in ("config", "profile", "options", "args"):
        if isinstance(x.get(k), dict):
            out[k] = settings(x[k])
    if x.get("key"):
        out["excludedRef"] = ref("peer" if x.get("scope") == "peers" else "channel", x["key"])
        out["exclude"] = x.get("exclude") is True
    if "source" in x:
        out["sourceRef"] = ref("source", x["source"])
    for k in ("priority", "clock", "mode"):
        if x.get(k) in (
            "reliable",
            "cheapest",
            "automatic",
            "manual",
            "sequential",
            "fixed",
            "simulation",
        ):
            out[k] = x[k]
    return out


@quiet
def revision(mode, profile, rev=None):
    ctx = _ctx.get()
    data = settings(profile)
    if mode in ("Simple fees", "Advanced fees"):
        for k in ("revision", "due", "checked"):
            data.pop(k, None)
    ctx.update(revision=ref("settings", [mode, rev, data]), strategy=mode)
    if "review" not in ctx:
        note("inputs", "effective settings", settings=data, number=rev)


@quiet
def finished(request, result, failed):
    ctx = _ctx.get()
    review = ctx.pop("review", None)
    if review and review["evaluated"]:
        if failed:
            outcome = "review failed"
        elif review["verified"]:
            outcome = "change verified"
        elif review["selected"]:
            outcome = "change unverified"
        else:
            outcome = review.pop("stop", None) or ("no change" if review["checked"] else "no selection")
        note("fee review", outcome, **review)
    summary = ctx.pop("route_summary", None)
    if summary:
        note("route summary", "search interrupted" if failed else "route search", **summary)
    action = request.get("action")
    if type(action) is not str or action not in ACTIONS:
        return
    op = request.get("operation")
    if action == "strategy" and op in ("status", "replay"):
        return
    if _ctx.get().get("committed"):
        return
    if failed:
        note("skip", "request refused", action=action)
    elif action in CHANGES and (
        action != "strategy" or op in ("save", "enable", "delete", "pause", "run")
    ):
        data = settings(request)
        if isinstance(result, dict):
            for k in ("profile", "options"):
                if isinstance(result.get(k), dict):
                    data[k] = settings(result[k])
            if action == "save_data_exclusions":
                data = settings(result)
        new = result.get("revision") if isinstance(result, dict) else None
        if action in ("economic_save", "stop_advanced"):
            name = "Advanced simulation"
        elif action in ("save_rebalance_profile", "stop_rebalance"):
            name = "Simple rebalance"
        elif action == "strategy" and request.get("kind") in ("fees", "rebalance"):
            name = "Custom " + request["kind"]
        else:
            name = action
        if new is None and type(request.get("revision")) == int:
            new = request["revision"] + 1
        config = data.get("options", data.get("profile", data.get("config", data)))
        _ctx.get().update(revision=ref("settings", [name, new, config]), strategy=name)
        note(
            "revision",
            "committed",
            action=action,
            settings=data,
            operation=op if op in ("save", "enable", "delete", "pause", "run") else None,
            number=new if type(new) is int else None,
            fingerprint=ref("settings", [action, data, new]),
        )
    else:
        note("request", "returned", action=action)


def boundary(fn):
    """Do not wrap the financial call in an error handler or repeat it."""

    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            import live

            scheduled = fn.__name__.startswith("monitor_")
            home = args[0] if scheduled else args[0].home
            worker = live._registry.get(str(home))
            sink = getattr(worker, "decisions", None)
            if sink is None or not sink.active():
                token = None
            else:
                r = {} if scheduled else args[1] if len(args) > 1 else kwargs.get("request", {})
                action = r.get("action")
                actor = "scheduler" if scheduled or type(action) != str else "operator"
                if not scheduled and getattr(args[0], "api_query", False):
                    actor = "integration"
                mode = (
                    action
                    if type(action) == str and action in ACTIONS
                    else "schedule" if actor == "scheduler" else "passive"
                )
                preview = action in ("fee_preview", "advanced_fee_preview", "estimate")
                review_only = (
                    action == "review" and isinstance(r.get("args"), dict)
                    and r["args"].get("kind") in ("balance", "shift")
                ) or (
                    action == "strategy" and r.get("kind") == "rebalance"
                    and r.get("operation") in ("preview", "replay")
                ) or action in ("economic_simulate", "economic_lab")
                # Formula fixtures can inspect the raw projection in memory.
                # A dashboard preview has no persistent audit context.
                raw = getattr(sink, "raw_quotes", False)
                token = _ctx.set(None if preview and not raw else dict(
                        raw=raw,
                        review_only=review_only,
                        sink=sink,
                        actor=actor,
                        mode=mode,
                        passive=preview and r.get("passive") is True,
                        run=digest([sink.scope, time.time_ns(), next(_serial)]),
                    )
                )
        except Exception:
            token = None
        if token is None:
            return fn(*args, **kwargs)
        try:
            result = fn(*args, **kwargs)
        except BaseException:
            finished(r, None, True)
            raise
        else:
            finished(r, result, False)
            return result
        finally:
            _ctx.reset(token)

    return run


def quote(base, ppm, amount):
    if not all(type(v) is int and v >= 0 for v in (base, ppm, amount)):
        return None
    return base + amount * ppm // 1_000_000


def sized(policy, amount):
    cost = quote(policy.get("base"), policy.get("ppm"), amount)
    return dict(
        msat=cost, effectivePpm=cost * 1_000_000 / amount if cost is not None and amount else None
    )


def steps(c, group, options, budget):
    import economics as ec

    own = c["policy"]
    out = []
    for sat in ec.fee_sizes(c["capacity"], options.get("model", 3)):
        q = sat * 1000
        row = dict(sat=sat, eligible=bool(sat and own["minimum"] <= q <= own["maximum"]))
        out.append(row)
        if not row["eligible"]:
            row["reason"] = "zero or own HTLC limits"
            continue
        prices, n, effective = ec.hybrid_prices(group, sat)
        row.update(participants=n, effective=effective, offers=[])
        for i, p in enumerate(group):
            why = (
                "capacity"
                if p["capacity"] <= q
                else "HTLC limits" if not p["minimum"] <= q <= p["maximum"] else "included"
            )
            item = dict(index=i, reason=why)
            if why == "included":
                item.update(weight=(p["capacity"] - q) / math.sqrt(p["capacity"]), **sized(p, q))
            row["offers"].append(item)
        if n >= 3 and effective >= 2 - 1e-9:
            target = ec.weighted_price(prices, options["target"])
            row.update(target=target, ties=sum(v == target for v, _ in prices))
        else:
            row["reason"] = "insufficient independent offers"
    return out


@quiet
def fee(channel, c, group, options, budget, row):
    ctx = _ctx.get()
    if ctx.get("raw"):
        return fee_detail(channel, c, group, options, budget, row)
    review = ctx.get("review")
    if review is None:
        return
    review["evaluated"] += 1
    fit = ctx.pop("fit", None)
    if row.get("reason"):
        reasons = review["skips"]
        why = reason(row["reason"])
        reasons[why] = reasons.get(why, 0) + 1
    elif row.get("change"):
        # Keep references only until selection. Project the offers once, after
        # verification. Copy the allowance before the scheduler consumes it.
        ctx.setdefault("candidates", {})[channel] = (
            c, group, options, dict(budget) if budget else None, row, fit
        )


def fee_detail(channel, c, group, options, budget, row):
    ctx = _ctx.get()
    data = dict(
        channel=ref("channel", channel),
        generation=ref("generation", [channel, c.get("scid")]),
        current=numeric(c.get("policy") or {}),
        capacity=c.get("capacity"),
        options=numeric(options),
    )
    ctx.setdefault("generations", {})[channel] = data["generation"]
    if "confidence" not in row:
        note("fee skip", reason(row.get("reason")), **data)
        return
    if len(group) > 512:
        ctx["sink"].loss("offer limit")
        note("fee skip", "missing offers · limit", **data)
        return
    offers = [dict(numeric(p), source=ref("peer", p["source"])) for p in group]
    data["targets"] = row.get("points", [])
    data["rejected"] = ctx.get("rejected", {}).get(c.get("peer"), [])
    data["limits"] = []
    data["tieBreak"] = (
        "feasibility, squared loss, base, ppm"
        if options["target"] and "nextBase" in row
        else "inapplicable"
    )
    if "anchors" in row:
        data["anchors"] = row["anchors"]
        data["tieBreak"] = ("joint rank error, distance to reference" if options.get("jointFit")
                            else "ordered anchors, nearest integer")
    if "nextBase" in row:
        for field, out, lo, hi in (
            ("base", "nextBase", "low", "high"),
            ("ppm", "nextPpm", "floor", "ceiling"),
        ):
            v = row[out]
            if v == options[lo]:
                data["limits"].append(field + " floor")
            if v == options[hi]:
                data["limits"].append(field + " ceiling")
            if budget is not None and (options["target"] or "anchors" in row):
                if abs(v - data["current"][field]) == budget[field]:
                    data["limits"].append(field + " remaining step")
    data["stepSource"] = (
        "inapplicable"
        if not budget or (not options["target"] and "anchors" not in row)
        else "remaining window" if "reset" in row else "larger of absolute or percent"
    )
    expected = numeric(row, ["nextBase", "nextPpm", "change"])
    note(
        "advanced fee" if "model" in options else "simple fee",
        row.get("reason") or ("adjust" if row["change"] else "unchanged"),
        offers=offers,
        budget=numeric(budget) if budget else None,
        fit=ctx.pop("fit", None) if options["target"] and expected else None,
        expected=expected,
        reset=row.get("reset"),
        **data,
    )


def route(m):
    return [
        dict(
            channel=ref("scid", h.get("channel")),
            node=ref("hop", h.get("id")),
            **numeric(h, ["amount_msat", "delay"]),
        )
        for h in m.get("route", [])[:32]
    ]


def movement(m):
    return dict(
        source=ref("channel", m.get("source")),
        dest=ref("channel", m.get("dest")),
        route=route(m),
        **numeric(m, ["amount", "fee", "net", "gross", "opportunity"]),
    )


@quiet
def job(j, stage):
    if j.get("kind") not in ("fees", "balance", "shift"):
        return
    if stage == "review" and j["kind"] in ("balance", "shift"):
        return
    a = (j.get("attempts") or [{}])[-1]
    ctx = _ctx.get()
    timing = numeric(j, ["started", "created"])
    start = timing.get("started") or timing.get("created")
    x = dict(
        elapsedMs=int((time.time() - start) * 1000) if start else None,
        job=ref("job", j["id"]),
        purpose=j["kind"],
        attempt=len(j.get("attempts", [])),
        method=j.get("method") if j.get("method") in ("invoice", "sendpay", "setchannel") else None,
        channel=ref("channel", j.get("current")) if j["kind"] == "fees" else None,
        policy=numeric(j.get("plan", {}), ["base", "ppm"]),
        part=movement(a),
        result=a.get("result") if a.get("result") in ("prepared", "settled", "failed") else "unresolved",
        payment=ref("payment", a.get("hash")),
        outcome=(
            j.get("status")
            if j.get("status") in ("settled", "partial", "pending", "review", "failed", "blocked")
            else "unknown"
        ),
        **numeric(
            j,
            [
                "moved",
                "fee",
                "done",
                "created",
                "started",
                "schedule_revision",
                "custom_revision",
                "advanced_revision",
            ],
        ),
    )
    if a:
        x["part"].update(numeric(a, ["cycle", "pair", "at"]))
        x["receipt"] = (
            digest([ctx["sink"].scope, "attempt", j["id"], a["label"]]) if a.get("label") else None
        )
        x["failure"] = numeric(a.get("diagnostic", {}), ["failcode", "erring_direction", "erring_index"])
        x["delivered"] = numeric(a, ["amount"]).get("amount") if a.get("result") == "settled" else None
        x["actualCost"] = numeric(a, ["fee"]).get("fee") if a.get("result") == "settled" else None
    x["phase"] = (
        j.get("phase")
        if j.get("phase") in ("dispatching", "submitted", "verified", "uncertain", "prepared")
        else None
    )
    if j.get("kind") == "fees" and j.get("current"):
        x["generation"] = ctx.get("generations", {}).get(j["current"])
    note("job", stage, **x)


@quiet
def plan_result(p):
    if p.get("kind") == "fees":
        note(
            "manual fee",
            "policy requested",
            channels=[ref("channel", k) for k in p["ids"]],
            options=numeric(p, ["base", "ppm"]),
            expected=dict(nextBase=p["base"], nextPpm=p["ppm"]),
        )
    elif _ctx.get().get("raw") and p.get("kind") in ("shift", "balance"):
        if p["kind"] == "shift":
            m = p["moves"][0]
            note(
                "shift",
                "quoted parts",
                quotes=[movement(x) for x in m["parts"][:128]],
                truncated=len(m["parts"]) > 128,
                options=numeric(p),
                expected=[m["amount"], m["fee"]],
            )
        note(
            "plan",
            "reviewed estimate",
            options=settings(p),
            moves=[movement(m) for m in p["moves"][:64]],
            omittedCount=len(p.get("omitted", [])),
            skipped=len(p.get("skipped", [])),
        )


@quiet
def part(src, dst, q, budget, reduced, reliable, why, m=None):
    ctx = _ctx.get()
    if ctx["mode"] in ("estimate", "review"):
        return
    # A refused candidate can have a computed path. Only an accepted quote
    # counts as quoted. Actual attempts and hops come from the job journal.
    stats = ctx.setdefault("route_summary", dict(candidates=0, quoted=0, reduced=0, reasons={}))
    stats["candidates"] += 1
    stats["reduced"] += int(bool(reduced))
    if why == "quoted":
        stats["quoted"] += 1
    else:
        reasons = stats["reasons"]
        reasons[why] = reasons.get(why, 0) + 1


@quiet
def begin_search(mode, channels, settings_in, selected, limits=None):
    ctx = _ctx.get()
    ctx.pop("search", None)
    if not ctx.get("raw"):
        # Only in-memory formula fixtures project complete search trees.
        return
    if len(channels) > 512:
        ctx["sink"].loss("channel limit")
        return
    ranks = {k: str(i).zfill(5) for i, k in enumerate(sorted(channels))}
    models = {
        ranks[k]: dict(
            numeric(c), channel=ref("channel", k), generation=ref("generation", [k, c.get("scid")])
        )
        for k, c in channels.items()
    }
    ctx["search"] = dict(
        kind=mode,
        ranks=ranks,
        models=models,
        options=numeric(settings_in),
        selected=[ranks[k] for k in selected],
        limits={ranks[k]: v for k, v in (limits or {}).items()},
        quotes=[],
    )


@quiet
def pair(src, dst, room, need, budget, m, why, risk=0):
    s = _ctx.get().get("search")
    if not s:
        return
    if len(s["quotes"]) >= 256:
        s["truncated"] = True
        return
    s["quotes"].append(
        dict(
            source=s["ranks"][src],
            dest=s["ranks"][dst],
            room=room,
            need=need,
            budget=budget,
            at=time.time_ns(),
            risk=risk,
            reason=why,
            move=movement(m) if m else None,
        )
    )


@quiet
def end_search(moves, eligible):
    s = _ctx.get().pop("search", None)
    if not s:
        return
    ranks = s.pop("ranks")
    result = [[ranks[m["source"]], ranks[m["dest"]], m["amount"], m["fee"]] for m in moves]
    n = len(ranks)
    seen = {(q["source"], q["dest"]) for q in s["quotes"]}
    now = time.time_ns()
    for x in s["quotes"]:
        x["ageNs"] = now - x["at"]
    note(
        s.pop("kind"),
        "selected" if moves else "hold",
        theoretical=n * (n - 1),
        eligible=eligible,
        examined=len(seen),
        quoted=sum(q["move"] is not None for q in s["quotes"]),
        omitted=max(0, eligible - len(seen)),
        expected=result,
        **s,
    )


def planned(fn):
    @functools.wraps(fn)
    def wrapped(*a, **kw):
        try:
            p = fn(*a, **kw)
        except ValueError as exc:
            refused(exc)
            raise
        plan_result(p)
        return p

    return wrapped


@quiet
def refused(exc):
    note("skip", reason(exc))


@quiet
def record_pair(src, dst, room, need, budget, m, policy, exc=None):
    risk = policy.order(m)[0] if m and policy.reliable else 0
    pair(src, dst, room, need, budget, m, reason(exc) if exc else "quoted", risk)


@quiet
def search_start(local):
    channels = local["channels"]
    begin_search(
        "balance",
        channels,
        local,
        local["selected"] if local["selected"] is not None else channels,
        local["limits"],
    )


@quiet
def search_end(moves, sources, sinks, triggered):
    eligible = len(sources) * len(sinks) - len(sources.keys() - triggered.keys()) * len(
        sinks.keys() - triggered.keys()
    )
    end_search(moves, eligible)


@quiet
def advanced_start(models, cfg, remaining):
    begin_search("advanced", {m["id"]: m for m in models}, dict(cfg, limit=remaining), [])


@quiet
def advanced_end(offers, sources, targets):
    end_search(
        offers,
        len(sources) * len(targets) - len({m["id"] for m in sources} & {m["id"] for m in targets}),
    )


@quiet
def custom(kind, cfg, program, row, events, now, last):
    import formulas

    # Strip comments, free variable names and labels. Keep only the validated
    # arithmetic grammar, replacing intermediate names by positional registers.
    registers = {}

    def expr(n):
        if isinstance(n, ast.Constant):
            return ["constant", n.value]
        if isinstance(n, (ast.Attribute, ast.Name)):
            name = formulas.key(n)
            if name in registers:
                return ["register", registers[name]]
            if name not in formulas.VARIABLES and name not in formulas.SERIES:
                raise ValueError
            return ["input", name]
        if isinstance(n, ast.IfExp):
            return ["if", expr(n.test), expr(n.body), expr(n.orelse)]
        if isinstance(n, ast.Call):
            name = formulas.key(n.func)
            if name not in formulas.AGG and name not in formulas.FUNCS:
                raise ValueError
            return [name, *map(expr, n.args)]
        if isinstance(n, ast.Compare):
            return [type(n.ops[0]).__name__, expr(n.left), expr(n.comparators[0])]
        args = (
            n.values
            if isinstance(n, ast.BoolOp)
            else [n.operand] if isinstance(n, ast.UnaryOp) else [n.left, n.right]
        )
        return [type(n.op).__name__, *map(expr, args)]

    ops = []
    for name, n in program.lines:
        ops.append(expr(n))
        registers[name] = len(ops) - 1
    series = {}
    if sum(len(events[row["scid"], k]) for k, d in program.windows) > 2048:
        _ctx.get()["sink"].loss("series limit")
        return
    for k, d in program.windows:
        series[k + "/" + str(d)] = [
            (x, w) for at, x, w in events[row["scid"], k] if now - d * 86400 < at <= now
        ]
    note(
        "custom " + kind,
        reason(row["reason"]) if row.get("reason") else "candidate",
        channel=ref("channel", row["id"]),
        generation=ref("generation", [row["id"], row.get("scid")]),
        options=numeric(cfg),
        values=numeric(row.get("inputs", {}), formulas.VARIABLES),
        operations=ops,
        outputs={
            k: i
            for k, i in registers.items()
            if k in {line.split()[0] for line in formulas.DEFAULT[kind].splitlines()}
        },
        series=series,
        checked=last,
        now=now,
        expected=row.get("result"),
    )


def replay_custom(e):
    import formulas

    values = []
    operators = {k.__name__: v for k, v in formulas.OPS.items()}
    operators.update(Not=lambda a: not a, USub=lambda a: -a, UAdd=lambda a: +a)

    def calc(x):
        op, *args = x
        if op == "constant":
            return formulas.bounded(args[0])
        if op == "register":
            return values[args[0]]
        if op == "input":
            val = e["values"][args[0]]
            if val is None:
                raise KeyError(args[0])
            return val
        if op == "if":
            return calc(args[1] if calc(args[0]) else args[2])
        if op == "And":
            return all(map(calc, args))
        if op == "Or":
            return any(map(calc, args))
        if op in formulas.AGG:
            rows = e["series"][args[0][1] + "/" + str(args[1][1])]
            a = [v for v, w in rows]
            if op == "count":
                return len(a)
            if op == "percentile":
                return sorted(a)[max(0, math.ceil(len(a) * calc(args[2]) / 100) - 1)]
            if op == "weighted_average":
                return sum(v * w for v, w in rows) / sum(w for v, w in rows)
            return sum(a) if op == "sum" else sum(a) / len(a)
        fn = formulas.FUNCS[op][1] if op in formulas.FUNCS else operators[op]
        return formulas.bounded(fn(*map(calc, args)))

    for op in e["operations"]:
        values.append(calc(op))
    t = {k: values[i] for k, i in e["outputs"].items()}
    cfg = e["options"]
    if e["kind"] == "custom fees":
        return [
            max(cfg[a], min(cfg[b], math.floor(t[k] + 0.5)))
            for k, a, b in (("base", "low", "high"), ("ppm", "floor", "ceiling"))
        ]
    v = e["values"]
    delta = v["channel.local_balance"] - v["channel.capacity"] * t["target_ratio"]
    room = min(abs(delta), t["max_amount"], cfg["amount"])
    room = (
        min(room, v["channel.spendable"]) * t["allow_source"]
        if delta > 0
        else -min(room, v["channel.receivable"]) * t["allow_destination"]
    )
    return [int(room), min(int(t["max_fee_ppm"]), cfg["rate"])]


def replay_search(e):
    import graph, economics
    from fractions import Fraction

    if e.get("truncated"):
        raise KeyError("ordered quotes beyond limit")
    q = iter(e["quotes"])

    def read(src, dst, room, need, budget):
        x = next(q, None)
        if not x or [src, dst, room, need, budget] != [
            x[k] for k in ("source", "dest", "room", "need", "budget")
        ]:
            raise KeyError("matching ordered quote")
        if not x["move"]:
            raise ValueError("no route")
        return dict(x["move"], source=src, dest=dst, risk=x["risk"])

    cfg = e["options"]
    if e["kind"] == "advanced":

        def find(a, b, size, budget):
            return read(a["id"], b["id"], a["spare"], size, budget)

        moves = economics.evaluate(
            [dict(m, id=k) for k, m in e["models"].items()], cfg, cfg["limit"], find
        )[0]
    else:

        class Order(graph.Routing):
            def order(self, m):
                return m["risk"], Fraction(m["fee"], m["amount"]), -m["amount"], m["source"], m["dest"]

        def allocate(g, src, dst, room, need, excluded, budget, *unused):
            return read(src, dst, room, need, budget)

        try:
            moves = graph.distribute(
                None,
                {k: dict(m, scid=k) for k, m in e["models"].items()},
                [],
                set(),
                cfg["low"],
                cfg["high"],
                cfg["target"],
                cfg["limit"],
                e["selected"],
                cfg["minimum"],
                Order([]),
                cfg["rounds"],
                e["limits"] or None,
                cfg["channel_limit"],
                cfg["max_ppm"],
                _allocate=allocate,
            )[0]
        except ValueError:
            moves = []
    if next(q, None):
        raise KeyError("quote order")
    return [[m["source"], m["dest"], m["amount"], m["fee"]] for m in moves]


def replay(e):
    """Fixed local arithmetic only. Never resolve a reference against current state."""
    import economics

    token = _ctx.set(None)
    try:
        if e["version"] != VERSION:
            raise KeyError("supported formula version")
        k = e["kind"]
        if k in ("simple fee", "advanced fee"):
            o = e["options"]
            curve = None
            if k == "advanced fee" and o["progressive"] and o["deviation"]:
                curve = (o["outbound"], dict(o, target=o["central"]), (o["lowerBand"], o["upperBand"]))
                if economics.adjusted_percentile(*curve) != o["target"]:
                    return dict(status="mismatch")
            r = economics.market_quote(
                dict(policy=e["current"], capacity=e["capacity"]),
                e["offers"],
                o["target"],
                o["ceiling"],
                o["floor"],
                o["low"],
                o["high"],
                e["budget"],
                o["compensate"],
                model=o.get("model", 3), curve=curve, include_graph=False,
                adjustments=(o.get("baseAdjustment", 0), o.get("ppmAdjustment", 0)),
            )
            if r.get("anchors") != e.get("anchors"):
                return dict(status="mismatch")
            result = numeric(r, ["nextBase", "nextPpm", "change"])
            if encode(r.get("points", [])) != encode(e["targets"]):
                return dict(status="mismatch")
            if not result and r.get("reason") != e["reason"]:
                return dict(status="mismatch")
        elif k == "manual fee":
            result = dict(nextBase=e["options"]["base"], nextPpm=e["options"]["ppm"])
        elif k == "shift":
            if e["truncated"]:
                raise KeyError("all quoted parts")
            result = [0, 0]
            for part in e["quotes"]:
                hops = part["route"]
                if not hops:
                    raise KeyError("hop amounts")
                result[0] += hops[-1]["amount_msat"]
                result[1] += hops[0]["amount_msat"] - hops[-1]["amount_msat"]
        elif k == "custom selection":
            result = choose_custom(e)
        elif k in ("custom fees", "custom rebalance"):
            result = replay_custom(e)
        elif k in ("balance", "advanced"):
            result = replay_search(e)
        else:
            return dict(status="inapplicable")
        return dict(status="exact" if result == e["expected"] else "mismatch", result=result)
    except KeyError as exc:
        return dict(status="missing", missing=str(exc.args[0]))
    except (ValueError, TypeError, ArithmeticError, IndexError, RecursionError):
        return dict(status="missing", missing="valid arithmetic inputs")
    finally:
        _ctx.reset(token)


@quiet
def selected(rows, due, selected):
    ctx = _ctx.get()
    review = ctx.get("review")
    if review is None:
        return
    review.update(checked=True, due=len(due), outside=len(rows)-len(due),
                  unchanged=sum(not x["change"] for x in due), selected=bool(selected))
    candidates = ctx.pop("candidates", {})
    if selected:
        key = selected["id"]
        ctx["selected"] = key, candidates.get(key)
        ctx.setdefault("generations", {})[key] = ref("generation", [key, selected.get("scid")])


@quiet
def custom_rows(kind, cfg, program, rows, events, now, z):
    for row in rows:
        if row.get("invalid") or "result" not in row:
            note("custom skip", reason(row.get("reason")), channel=ref("channel", row["id"]))
        else:
            custom(kind, cfg, program, row, events, now, z["checked"].get(row["id"]))


@quiet
def fit(data):
    ctx = _ctx.get()
    ctx["fit"] = dict(
        bounds=numeric(data, ["left", "right", "bottom", "top"]), fitted=[data["base"], data["ppm"]]
    )


@quiet
def route_failure(src, dst, q, budget, reduced, reliable, exc, m=None):
    part(src, dst, q, budget, reduced, reliable, reason(exc), m)


@quiet
def verify_policy(j):
    job(j, "locally verified")


@quiet
def manual_inputs(s, args):
    if args.get("kind") not in ("fees", "shift", "balance"):
        return
    ctx = _ctx.get()
    if not ctx.get("revision"):
        revision("manual", args)
    if args["kind"] == "fees":
        for key in args.get("ids", [])[:512]:
            c = s.channels.get(key, {})
            ctx.setdefault("generations", {})[key] = ref("generation", [key, c.get("scid")])
            note(
                "current fee",
                "review input",
                channel=ref("channel", key),
                generation=ref("generation", [key, c.get("scid")]),
                current=numeric(c.get("policy") or {}),
            )


@quiet
def rejected_offer(edge, why):
    ctx = _ctx.get()
    peers = ctx.setdefault("rejected", {})
    peer = edge.get("destination")
    group = peers.setdefault(peer, [])
    if len(group) < 128:
        group.append(
            dict(
                peer=ref("peer", edge.get("source")),
                reason=why,
                **numeric(
                    edge,
                    [
                        "amount_msat",
                        "htlc_minimum_msat",
                        "htlc_maximum_msat",
                        "fee_per_millionth",
                        "base_fee_millisatoshi",
                    ],
                ),
            )
        )
    elif len(group) == 128:
        group.append(dict(reason="additional rejections omitted"))
        ctx["sink"].loss("rejected offer limit")


@quiet
def fee_revision(profile, options=None, committed=False, enabled=None):
    ctx = _ctx.get()
    if options is not None and not ctx.get("raw") and ctx["mode"] in ("schedule", "fee_force"):
        ctx["review"] = dict(evaluated=0, checked=False, selected=False, verified=False,
                             due=0, outside=0, unchanged=0, skips={})
    data = dict(profile, **(options or {}))
    if enabled is not None:
        data["enabled"] = enabled
    rev = profile["revision"] + int(committed)
    data["revision"] = rev
    revision("Advanced fees" if "model" in data else "Simple fees", data, rev)
    if committed:
        _ctx.get()["committed"] = True
        note("revision", "committed", settings=settings(data), number=rev)


@quiet
def advanced_inputs(models, cfg, paid, reserved, remaining):
    note(
        "forecast",
        "simulation only",
        dailyPaid=paid[1],
        weeklyPaid=paid[7],
        reserved=reserved,
        remaining=remaining,
        options=numeric(cfg),
        exclusions=[
            dict(channel=ref("channel", m["id"]), reason=reason(m["reason"]))
            for m in models[:512]
            if m.get("reason")
        ],
    )


@quiet
def advanced_reason(why):
    if _ctx.get().get("search"):
        _ctx.get()["search"]["quotes"][-1]["reason"] = why


@quiet
def custom_begin(active, fee, used, cap):
    if not _ctx.get().get("raw"):
        return
    _ctx.get()["custom"] = dict(
        dailyReserved=used,
        fee=fee,
        cap=cap,
        quotes=[],
        candidates=[
            dict(
                channel=ref("channel", x["id"]),
                peer=ref("peer", x["peer"]),
                priority=x["trace"]["priority"],
                trigger=x["trace"]["trigger"],
                room=x["result"][0],
                rate=x["result"][1],
            )
            for x in active[:512]
        ],
        truncated=len(active) > 512,
    )


@quiet
def custom_quote(a, b, amount, plan=None):
    if not _ctx.get().get("raw"):
        return
    _ctx.get()["custom"]["quotes"].append(
        dict(
            source=ref("channel", a["id"]),
            dest=ref("channel", b["id"]),
            sat=amount,
            at=time.time_ns(),
            delivered=plan["moves"][0]["amount"] if plan else None,
            fee=plan["fee"] if plan else None,
        )
    )


@quiet
def custom_end(actions):
    info = _ctx.get().pop("custom", None)
    if info is None:
        return
    rows = info["candidates"]
    donors = [x for x in rows if x["room"] > 0]
    dest = [x for x in rows if x["room"] < 0]
    from collections import Counter

    eligible = 0
    for triggered in (True, False):
        subset = [x for x in dest if triggered or x["trigger"]]
        peers = Counter(x["peer"] for x in subset)
        eligible += sum(
            len(subset) - peers[x["peer"]] for x in donors if bool(x["trigger"]) == triggered
        )
    result = [
        [ref("channel", a["source"]), ref("channel", a["dest"]), a["sat"], a["estimated_msat"]]
        for a in actions
    ]
    note(
        "custom selection",
        "first full quote" if actions else "hold",
        expected=result,
        theoretical=len(rows) * (len(rows) - 1),
        eligible=eligible,
        examined=len(info["quotes"]),
        quoted=sum(x["fee"] is not None for x in info["quotes"]),
        omitted=eligible - len(info["quotes"]),
        **info,
    )


def choose_custom(e):
    if e["truncated"]:
        raise KeyError("complete candidate set")
    rows = sorted(e["candidates"], key=lambda x: -x["priority"])
    quotes = iter(e["quotes"])
    checks = 0
    if e["fee"] < 0 or (e["fee"] == 0 and e["cap"] > 0):
        return []
    for a in rows:
        if a["room"] <= 0:
            continue
        for b in rows:
            if a["peer"] == b["peer"] or not (a["trigger"] or b["trigger"]):
                continue
            sat = min(a["room"] - (e["fee"] + 999) // 1000, -b["room"])
            if sat <= 0:
                continue
            x = next(quotes, None)
            if not x or [a["channel"], b["channel"], sat] != [x["source"], x["dest"], x["sat"]]:
                raise KeyError("ordered custom quote")
            if x["delivered"] == sat * 1000:
                return [[a["channel"], b["channel"], sat, x["fee"]]]
            checks += 1
            if checks >= 10:
                return []
    return []


@quiet
def approval(j):
    if j.get("kind") not in ("balance", "fees", "shift"):
        return
    ctx = _ctx.get()
    if not ctx.get("revision") or "advanced_revision" in j or j.get("economic"):
        revision(
            (
                "Advanced execution"
                if "advanced_revision" in j or j.get("economic")
                else "manual execution"
            ),
            j.get("args", {}),
            j.get("advanced_revision"),
        )
    job(j, "approved")


@quiet
def job_failure(j, why):
    if j.get("kind") in ("balance", "shift", "fees"):
        note("outcome", why, job=ref("job", j["id"]), attempt=len(j.get("attempts", [])))


@quiet
def stop_reason(why):
    if "review" in _ctx.get():
        _ctx.get()["review"]["stop"] = why
    else:
        note("skip", why)


@quiet
def inputs_for_shift(s, args, room, need, budget):
    a, b = args["source"], args["dest"]
    note(
        "pair",
        "requested shift",
        source=ref("channel", a),
        dest=ref("channel", b),
        donor=numeric(s.channels[a]),
        destination=numeric(s.channels[b]),
        room=room,
        requested=need,
        remaining=budget,
        options=settings(args),
        theoretical=1,
        eligible=1,
        examined=1,
    )


@quiet
def quoted_policy(j, key, x):
    note(
        "verification",
        "locally verified",
        job=ref("job", j["id"]),
        channel=ref("channel", key),
        actual=numeric(x, ["fee_base_msat", "fee_proportional_millionths"]),
    )
    ctx = _ctx.get()
    selected, candidate = ctx.pop("selected", (None, None))
    if key == selected and candidate:
        c, group, options, budget, row, fit = candidate
        if (row["nextBase"], row["nextPpm"]) == (
            x["fee_base_msat"], x["fee_proportional_millionths"]
        ):
            ctx["review"]["verified"] = True
            ctx["fit"] = fit
            fee_detail(key, c, group, options, budget, row)
