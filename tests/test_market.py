"""Private synthetic OBS-06 cases. No daemon or production fixture."""

import unittest, json, time, sqlite3, base64
from unittest.mock import patch
from types import SimpleNamespace
import test_live, test_control, test_simple_fees
import market, market_store as store, market_fields as fields, refill, decision_trace as trace, observations, live
from live_store import NS
from live_fields import digest

A = test_live.PIN
B = "03" + "b" * 64


def edge(n=1, reverse=False, stamp=9):
    return dict(
        test_control.edge(B if reverse else A, A if reverse else B, f"1x1x{n}"),
        direction=int(reverse),
        last_update=stamp,
        features="0102",
        description="PRIVATE",
    )


def fixture():
    p = dict(min=1, max=500000000, enabled=True)
    c = dict(ready=True, locks=[], capacity=500000000, sending=p, receiving=p)
    rooms = {
        "d": dict(c, generation="d", out=400000000, **{"in": 100000000}),
        "r": dict(c, generation="r", out=100000000, **{"in": 400000000}),
    }
    facts = dict(
        at=100 * NS,
        sample=99 * NS,
        principal=150000000,
        cost=7000,
        donor="d",
        through=120 * NS,
        exact=True,
        linked=True,
        **{"return": "r"},
    )

    def part(i, reverse):
        return dict(
            at=(101 + i) * NS,
            end=(101 + i) * NS + 1,
            incoming="r" if reverse else None,
            outgoing=None if reverse else "r",
            out=49999000 if reverse else 50000000,
            fee=1000,
            **{"in": 50000000 if reverse else 50001000},
        )

    return facts, rooms, lambda order: [part(i, x) for i, x in enumerate(order)]


class Waiting(unittest.TestCase):
    def test_equal_totals(self):
        f, c, parts = fixture()
        first = refill.compare(f, c, parts([0] * 5 + [1] * 5), 120 * NS)
        self.assertEqual(
            first["estimate"], dict(channel="r", side="sending", at=103 * NS, size=50000000, fee=1000)
        )
        self.assertEqual(len(first["steps"]), 3)
        alt = refill.compare(f, c, parts([0, 1] * 5), 120 * NS)
        self.assertEqual(alt["stop"], "no observed dependency through cutoff")
        self.assertEqual(len(alt["steps"]), 10)

    def test_donor(self):
        f, c, parts = fixture()
        x = parts([1])[0]
        x["incoming"] = "d"
        x["in"] = 150000001
        x["out"] = 149999001
        r = refill.compare(f, c, [x], 120 * NS)
        self.assertEqual(r["estimate"]["side"], "receiving")
        self.assertEqual(r["steps"][0]["rooms"][0]["actual"], 250007000)

    def test_uncertainty(self):
        f, c, parts = fixture()
        for a in (dict(f, sample=1), dict(f, linked=False), dict(f, exact=False), dict(f, cost=None)):
            self.assertEqual(refill.compare(a, c, [], 120 * NS)["estimate"], "unknown")
        for reason in ("monitor gap", "other own activity", "conflicting observed state"):
            self.assertEqual(
                refill.compare(f, c, [dict(at=102 * NS - 1, stop=reason), *parts([0] * 3)], 120 * NS)[
                    "stop"
                ],
                reason,
            )
        for change in (dict(locks=[1]), dict(ready=False), dict(generation=None), dict(sending=None)):
            self.assertEqual(
                refill.compare(f, dict(c, r=dict(c["r"], **change)), parts([0]), 120 * NS)["estimate"],
                "unknown",
            )
        self.assertEqual(refill.compare(f, c, parts([0]) * 2, 120 * NS)["stop"], "unresolved ordering")


class History(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        store.migrate(self.db, "scope")

    def test_asof(self):
        d = self.db
        store.record(d, "graph", 1, 60, {"a": {"sourceTime": 1}, "b": {}})
        store.record(d, "graph", 2, 60, {"a": {"sourceTime": 2}}, False)
        self.assertEqual(len(store.reconstruct(d, "graph", 2)[0]), 2)
        store.record(d, "graph", 3, 60, {"a": {"sourceTime": 1}})
        self.assertEqual(store.reconstruct(d, "graph", 3)[0]["a"]["sourceTime"], 2)
        store.record(d, "graph", 4, 60, {"a": {"sourceTime": 3}})
        self.assertEqual(len(store.reconstruct(d, "graph", 4)[0]), 1)
        self.assertEqual(store.reconstruct(d, "graph", 1)[0]["a"]["sourceTime"], 1)
        store.record(d, "graph", 2, 60, {})
        self.assertEqual(d.execute("select status from market_feed").fetchone()[0], "clock break")
        self.assertRaises(ValueError, store.state, d, "other")

    def test_expiry(self):
        d = self.db
        store.record(d, "graph", 1, 60, {"a": {"sourceTime": 1}})
        cut = store.DAY * 2
        store.record(d, "graph", cut + 1, 60, {"b": {}})
        d.commit()
        original = store.reconstruct(d, "graph", cut)[0]
        with self.assertRaises(RuntimeError), d:
            store.expire(d, cut + store.WINDOW)
            raise RuntimeError()
        self.assertEqual(d.execute("select min(at) from market_log").fetchone()[0], 1)
        store.expire(d, cut + store.WINDOW)
        self.assertEqual(store.reconstruct(d, "graph", cut)[0], original)
        self.assertEqual(list(store.reconstruct(d, "graph", cut + 1)[0]), ["b"])

    def test_retention_batches(self):
        d = self.db
        for i in range(1, 520):
            store.record(d, "graph", i, 60, {"a": {"sourceTime": i}})
        now = store.WINDOW + 600
        self.assertTrue(store.expire(d, now))
        self.assertFalse(store.expire(d, now))
        self.assertEqual(d.execute("select count(*) from market_log").fetchone()[0], 1)
        self.assertEqual(store.reconstruct(d, "graph", 600)[0]["a"]["sourceTime"], 519)

    def test_peer(self):
        d = self.db
        store.record(d, "peers", 1, 60, {"a": {"online": True}})
        store.record(d, "peers", 2, 60, issue="denied")
        self.assertTrue(store.reconstruct(d, "peers", 2)[0]["a"]["online"])
        store.record(d, "peers", 3, 60, {})
        self.assertFalse(store.reconstruct(d, "peers", 3)[0]["a"]["online"])
        e = fields.event(
            "s",
            dict(
                type="ping", peer_id=A, created_index=1, timestamp=1, duration_nsec=5, reason="PRIVATE"
            ),
            0,
        )
        store.record(d, "events", 4 * NS, 15, events=[e, e])
        self.assertEqual(store.reliability(d, 4 * NS)["pings"][0]["count"], 1)
        self.assertFalse(store.reliability(d, 2 * NS)["pings"])

    def test_graph(self):
        raw = [edge(), edge(1, True), edge(2), edge()]
        rpc = SimpleNamespace(lnd=False, read=lambda m: dict(channels=raw))
        result, ok = fields.graph("s", rpc)
        self.assertTrue(ok)
        self.assertEqual(len(result), 3)
        self.assertFalse(set(result) & set(fields.graph("t", rpc)[0]))
        self.assertNotIn(A, json.dumps(result))
        self.assertNotIn("PRIVATE", json.dumps(result))
        raw.append({})
        self.assertFalse(fields.graph("s", rpc)[1])

    def test_lnd(self):
        enc = lambda v: base64.b64encode(bytes.fromhex(v)).decode()
        data = {
            "/v1/graph?include_unannounced=true": dict(
                edges=[
                    dict(
                        channel_id=str(2**55),
                        node1_pub=A,
                        node2_pub=B,
                        chan_point="f" * 64 + ":1",
                        capacity="300",
                        node1_policy=dict(inbound_fee_base_msat=-3),
                    )
                ]
            ),
            "/v2/router/mc": dict(
                pairs=[dict(node_from=enc(A), node_to=enc(B), history=dict(fail_amt_msat="500"))]
            ),
            "/v2/router/mccfg": dict(config=dict(bimodal=dict(decay_time=42))),
        }
        rpc = SimpleNamespace(lnd=True, read=data.__getitem__)
        g, ok = fields.graph("s", rpc)
        self.assertTrue(ok)
        self.assertEqual(len(g), 2)
        self.assertEqual(next(iter(g.values()))["terms"]["inbound_base"], -3)
        b = next(iter(fields.learned("s", rpc).values()))
        self.assertEqual((b["failure"], b["decaySeconds"]), (500, 42))
        self.assertEqual(
            fields.event("s", dict(pub_key=A, type="PEER_ONLINE"), 99, True)["kind"], "connect"
        )

    def test_directional_learned(self):
        raw = dict(
            layers=[
                dict(
                    layer="PRIVATE",
                    constraints=[dict(short_channel_id_dir="1x1x1/0", timestamp=5, maximum_msat=1000)],
                    biases=[dict(short_channel_id_dir="1x1x1/0", bias=-1, description="PRIVATE")],
                )
            ]
        )
        data = fields.learned("s", SimpleNamespace(lnd=False, read=lambda m: raw))
        self.assertNotIn("PRIVATE", json.dumps(data))
        db = self.db
        db.execute("create table decisions(at integer,kind text,body text,ingested integer)")
        p = fields.edge("s", edge())
        store.record(db, "graph", 1, 60, {"edge": p})
        store.record(db, "learned", 2, 300, data)
        store.record(db, "learned", 4, 300, {})
        x = dict(
            scope="s",
            kind="route",
            run="test",
            offer=dict(route=[dict(channel=p["scid"], node=p["hop"])]),
        )
        db.execute("insert into decisions values(3,'route',?,3)", (json.dumps(x),))
        self.assertEqual(len(market.routes(db, 6, "s")[0]["links"]), 2)
        self.assertEqual(market.routes(db, 2, "s"), [])

    def test_migration_abort(self):
        with sqlite3.connect(":memory:") as d:
            with self.assertRaises(RuntimeError), d:
                d.execute("begin immediate")
                store.migrate(d, "fixture")
                raise RuntimeError()
            self.assertFalse(store.state(d, "fixture"))

    def test_chain(self):
        def wallet(k, status="settled", fee=7, **kw):
            return dict(src="wallet", tx=k, status=status, fee=fee, inputs=[1], owned=True, at=NS, **kw)

        a = wallet("new", test=True, excluded=True)
        result = store.chain([wallet("old", "provisional"), a, a, wallet("rev", "reversed")], {})
        self.assertEqual(result["totals"]["gross"], 7)
        self.assertEqual(result["totals"]["replaced"], 1)
        self.assertEqual(store.chain([a, wallet("conflict")], {})["totals"]["gross"], 0)
        self.assertEqual(store.chain([wallet("r", "reversed")], {})["totals"]["reversed"], 1)
        self.assertEqual(store.chain([wallet("p", "provisional")], {})["totals"]["provisional"], 1)

    def test_shared(self):
        t = {"t": dict(inputs=[1, 2], outputs=9000, height=1)}
        g = [
            dict(
                tx="t",
                account=i,
                kind="splice",
                point=i,
                value=5000,
                opener=True,
                spent=True,
                src="chainmoves",
                at=NS,
            )
            for i in [1, 2]
        ]
        r = store.chain(g + g, t)
        self.assertEqual((r["totals"]["gross"], r["recent"][0]["accounts"]), (1000, 2))
        g[0]["foreign"] = True
        self.assertEqual(store.chain(g, t)["totals"]["unallocatedMsat"], 1000)

    def test_backoff(self):
        self.assertEqual(
            [market.interval("graph", n, f) for n, f in [(10000, 0), (10001, 0), (5, 1), (5, 2)]],
            [60, 300, 300, 900],
        )
        self.assertEqual(market.interval("graph", 1, 0, True), 900)


class Profile(unittest.TestCase):
    setUp = test_live.Tests.setUp
    start = test_live.Tests.start
    req = test_live.Tests.req

    def setup_profile(self):
        self.start()
        self.a = self.w.market
        with patch.object(self.a, "launch"):
            self.a.change("enable", 0)

    def page(self):
        return self.a.request(dict(action="market_history", operation="page", node=A, at=0, offset=0))

    def test_consent(self):
        a = self.w.market
        for extra in (dict(confirm=False), dict(confirm=True, node=B), dict(confirm=True, _v1=True)):
            self.assertRaises(
                ValueError,
                a.request,
                dict(action="market_history", node=A, operation="enable", revision=0) | extra,
            )
        self.assertFalse(a.active())
        self.assertFalse(self.m.path.exists())
        self.setup_profile()
        self.assertFalse(self.w.decisions.active())
        self.assertRaises(ValueError, a.change, "disable", 0)
        other = market.Market(self.w)
        with patch.object(other, "launch"):
            other.attach()
        self.assertTrue(other.active())
        self.req("pause", 1)
        self.assertFalse(a.active())
        a.change("disable", 1)
        self.assertFalse(a.enabled)

    def test_real_writer(self):
        self.setup_profile()
        self.node.read = lambda method: dict(channels=[edge()])
        self.a.poll("graph")
        self.assertEqual(self.page()["directions"], 1)
        self.node.read = lambda method: (_ for _ in ()).throw(PermissionError("PRIVATE"))
        self.a.poll("graph")
        p = self.page()
        self.assertEqual(p["quality"], "denied")
        self.assertNotIn("PRIVATE", json.dumps(p))
        with patch.object(self.m, "secure", return_value=900 << 20):
            self.a.poll("graph")
        self.assertEqual(self.page()["quality"], "storage pressure")

    def test_queue(self):
        self.setup_profile()
        for i in range(140):
            self.a.push(
                self.a.ticket(), "peers", dict(type="PEER_OFFLINE", pub_key=A, address="PRIVATE")
            )
        self.assertEqual(self.a.pending.qsize(), 128)
        self.assertIn("peers", self.a.lost)
        self.a.drain()
        p = self.page()
        self.assertNotIn("PRIVATE", json.dumps(p))
        self.assertEqual(len(p["reliability"]["events"]), 12)

    def test_high_volume(self):
        self.setup_profile()
        d = self.w.decisions
        with patch.object(d, "launch"):
            d.change("enable", 0)
        t = time.time_ns()
        with self.m.transaction() as db:
            db.executemany(
                "insert into own_activity values('payments',?,?,?,?,?)",
                (
                    (
                        str(i),
                        str(i),
                        t,
                        t,
                        json.dumps(
                            dict(
                                src="payments",
                                payment=str(i),
                                ref=str(i),
                                at=t,
                                status="settled",
                                fee=7,
                                excluded=True,
                            )
                        ),
                    )
                    for i in range(12001)
                ),
            )
        out = d.request(
            dict(action="decision_history", operation="page", filter="all", amount=1, before=0, node=A)
        )
        self.assertFalse(out["limited"])
        self.assertEqual(out["costs"]["totals"]["gross"], 84007)
        self.assertEqual(sum(out["costs"]["days"].values()), 84007)

    def test_correction(self):
        self.setup_profile()
        d = self.w.decisions
        with patch.object(d, "launch"):
            d.change("enable", 0)
        x = dict(
            created_index=1,
            status="pending",
            created_at=time.time(),
            amount_msat=100,
            payment_hash="e" * 64,
        )
        self.node.read = lambda *a: dict(payments=[x])
        d.poll("payments")
        x.update(status="complete", amount_sent_msat=103)
        d.poll("payments")
        self.assertEqual(self.page()["corrections"][0]["previous"]["status"], "pending")

    def test_chain_report(self):
        self.setup_profile()
        d = self.w.decisions
        with patch.object(d, "launch"):
            d.change("enable", 0)
        t = time.time()
        a = "a" * 64
        b = "b" * 64
        moves = [
            dict(
                created_index=1,
                timestamp=t,
                utxo=a + ":0",
                spending_txid=b,
                primary_tag="withdrawal",
                extra_tags=[],
                output_msat=11000,
                blockheight=5,
                account_id="private",
            )
        ]
        data = dict(
            listchainmoves=dict(chainmoves=moves),
            listtransactions=dict(
                transactions=[
                    dict(
                        hash=b,
                        inputs=[dict(txid=a, index=0)],
                        outputs=[dict(amount_msat=10000)],
                        blockheight=5,
                    )
                ]
            ),
        )
        self.node.read = lambda method, *args: data[method]
        for i in range(2):
            d.poll("chainmoves")
            self.a.poll("transactions")
        out = d.request(
            dict(action="decision_history", operation="page", filter="all", amount=1, before=0, node=A)
        )
        self.assertEqual(out["costs"]["totals"]["gross"], 1000)
        self.assertNotIn(a, json.dumps(out))
        self.assertNotIn(b, json.dumps(out))

    def test_command_control(self):
        outcomes = []
        for state in ("disabled", "enabled", "backlog", "failure"):
            t = test_simple_fees.SimpleFees()
            t.setUp()
            self.addCleanup(t.doCleanups)
            m = observations.Monitor(t.home, dict(node="Z"))
            self.addCleanup(m.close)
            w = live.Live(m, lambda cfg: test_live.Node())
            self.addCleanup(w.close)
            with (
                patch.object(w, "loop"),
                patch.object(w.market, "launch"),
                patch.object(w.decisions, "launch"),
            ):
                w.change("start", 0, 1024)
                if state != "disabled":
                    w.market.change("enable", 0)
                    w.decisions.change("enable", 0)
            if state == "backlog":
                for _ in range(150):
                    w.market.push(w.market.ticket(), "peers", dict(type="PEER_OFFLINE", pub_key=A))
            if state == "failure":
                with patch.object(w, "room", side_effect=observations.Storage("disk full")):
                    self.assertRaises(observations.Storage, w.market.poll, "peers")
            t.test_force()
            outcomes.append(t.calls)
        self.assertTrue(all(row == outcomes[0] for row in outcomes))

    def test_linked_report(self):
        self.setup_profile()
        d = self.w.decisions
        with patch.object(d, "launch"):
            d.change("enable", 0)
        t = d.start + 10 * NS
        with self.m.transaction() as db:
            seed(db, d.scope, t)
            out = refill.report(db, d.scope, t + 10 * NS)
            self.assertEqual(out["estimate"]["at"], t + 3 * NS)
            self.assertEqual(out["facts"]["cost"], 7000)
            self.assertEqual(refill.report(db, d.scope, t - 1)["estimate"], "unknown")
            db.execute(
                "insert into live_gaps(feed,start,reason) values('forwards',?,'gap')", (t + NS // 2,)
            )
            self.assertEqual(refill.report(db, d.scope, t + 10 * NS)["stop"], "monitor gap")
            db.execute("delete from own_activity")
            self.assertEqual(refill.report(db, d.scope, t + 10 * NS)["stop"], "unverified settled cost")


def seed(db, scope, t):
    f, c, parts = fixture()
    prior = t - 2 * NS
    ids = []
    for i, k in enumerate(("d", "r"), 1):
        key = str(i) * 64
        ids.append(digest([scope, "channel", key]))
        p = dict(minimum=1, maximum=500000000, disabled=False)
        x = dict(
            channel_id=key,
            scid=f"1x1x{i}",
            generation=k,
            connected=True,
            state="CHANNELD_NORMAL",
            locks=[],
            capacity=c[k]["capacity"],
            outbound=c[k]["out"],
            inbound=c[k]["in"],
            gossip_out=p,
            gossip_in=p,
        )
        db.execute("insert into live_channels(ref,start,body) values(?,?,?)", (k, prior, json.dumps(x)))
    db.execute(
        "insert into live_samples(started,at,reason,delay,policies) values(?,?,'fixture',0,1)",
        (prior - 1, prior),
    )
    db.execute("update live_feeds set ok=?", (t + 10 * NS,))
    db.execute("create table if not exists forward_checks(known integer primary key, through integer)")
    db.execute("insert into forward_checks values(?,?)",(t+10*NS,t+10*NS))
    p = dict(
        source=ids[0], dest=ids[1], route=[dict(amount_msat=150007000), dict(amount_msat=150000000)]
    )
    for at, e in [
        (t - NS, dict(kind="shift", quotes=[p], expected=[150000000, 7000], truncated=False)),
        (
            t,
            dict(
                kind="job",
                result="settled",
                job="j",
                payment="p",
                receipt="r",
                part=p,
                delivered=150000000,
                actualCost=7000,
            ),
        ),
    ]:
        e.update(
            scope=scope,
            version=trace.VERSION,
            run="run",
            at=at,
            reason="fixture",
            actor="operator",
            mode="fixture",
        )
        db.execute(
            "insert into decisions(at,ingested,kind,run,body) values(?,?,?,'run',?)",
            (at, at, e["kind"], json.dumps(e)),
        )
    a = dict(
        src="journal",
        ref="j",
        job="j",
        status="settled",
        payment="p",
        receipt="r",
        at=t,
        amount=150000000,
        fee=7000,
    )
    db.execute("insert into own_activity values('journal','j','p',?,?,?)", (t, t, json.dumps(a)))
    for i, x in enumerate(parts([0] * 5)):
        when = t + (i + 1) * NS
        body = dict(
            receipt=when,
            resolution=when + 1,
            status="settled",
            incoming="1x1x3",
            outgoing="1x1x2",
            in_msat=x["in"],
            out_msat=x["out"],
            fee_msat=x["fee"],
        )
        db.execute(
            "insert into live_parts(epoch,ref,first,seen,status,body) values(1,?,?,?,'settled',?)",
            (str(i), when, when + 1, json.dumps(body)),
        )
