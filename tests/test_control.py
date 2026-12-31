"""Offline checks with fabricated channels, no node access."""

import fcntl
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from graph import circular, directory, distribute
from manager import Manager, connect, receipt
from native import Snapshot, funding, peer_only_splice


def edge(a="A", b="B", key="ab", ppm=0):
    return dict(
        public=True,
        active=True,
        source=a,
        destination=b,
        amount_msat=100000000,
        short_channel_id=key,
        fee_per_millionth=ppm,
        base_fee_millisatoshi=10,
        delay=5,
    )


def channel(k, pct):
    policy = dict(minimum=1, maximum=100000000, base=10, ppm=0, delay=8)
    return dict(
        id=k,
        peer=k.upper(),
        scid="0" + k,
        output="tx:" + k,
        capacity=100000000,
        owned=pct * 1000000,
        spend=pct * 1000000,
        receive=(100 - pct) * 1000000,
        usable=True,
        back=policy,
        policy=policy,
        paid=0,
    )


class Forwarding(unittest.TestCase):
    @patch("native.capabilities", return_value={})
    def test_retained_forwards(self, _caps):
        rows = []
        def rpc(method, **params):
            return dict(outputs=[], transactions=[], channels=[], nodes=[], peers=[],
                        chainmoves=[], forwards=rows, perkw={"opening": 253})

        info = dict(id="owner", alias="test", blockheight=5, version="test")
        self.assertEqual(Snapshot(rpc, info, set()).routing, dict(revenue=0, volume=0))
        rows.extend([dict(status="settled", out_channel="old", fee_msat=12345, out_msat=123450000),
                     dict(status="failed", out_msat=1000), dict(status="local_failed")])
        view = Snapshot(rpc, info, set()).public(None, {})
        self.assertEqual(view["routing"], dict(revenue=12345, volume=123450000))
        self.assertEqual(view["forwards"], dict(settled=1, failed=1, local_failed=1))


class Graph(unittest.TestCase):
    def setUp(self):
        self.ch = {"a": channel("a", 90), "b": channel("b", 24)}
        self.args = ("Z", self.ch, [edge()])

    def test_outgoing_limit_shared_across_destinations(self):
        channels = {"a": channel("a", 95), "b": channel("b", 30), "c": channel("c", 30)}
        args = ("Z", channels, [edge(), edge("A", "C", "ac")], set(), 25, 75, 50, 1000)
        for limit, count in [(39, 1), (40, 2), (None, 2)]:
            moves = distribute(*args, channel_limit=limit)[0]
            self.assertEqual(len(moves), count)

    def test_part_rate_includes_base_fee(self):
        from graph import quote
        args = (self.args, "a", "b", 1000000, 100000, set(), 20, 100000, [])
        with self.assertRaisesRegex(ValueError, "fee rate"):
            quote(*args, max_ppm=199)
        self.assertEqual(quote(*args, max_ppm=200)["fee"], 20)

    def test_stats(self):
        public = [edge(ppm=50), edge("B", "A", ppm=10), edge("B", "Z", "bz", 30)]
        nodes = directory([], public, {"A"}, {"B"}, "Z")
        self.assertEqual(nodes["A"]["capacity"], 100000000)
        self.assertEqual(nodes["B"]["count"], 2)
        self.assertEqual(nodes["B"]["central"], 100)
        self.assertEqual(nodes["A"]["central"], 0)
        self.assertEqual(nodes["B"]["outgoing"], 20)
        self.assertEqual(nodes["B"]["incoming"], 50)
        self.assertEqual(nodes["A"]["online"], True)

    def test_choose_lower_cost_over_larger_surplus(self):
        self.ch["c"] = channel("c", 82)
        self.args[2][0]["fee_per_millionth"] = 100
        self.args[2].append(edge("C", "B", "cb"))
        moves, *_ = distribute(*self.args, set(), 25, 75, 50, 10000)
        self.assertEqual([m["source"] for m in moves], ["c"])

    def test_alternative_and_minimum(self):
        from graph import quote

        direct = circular(*self.args, "a", "b", 20000000, set())
        with self.assertRaises(ValueError):
            quote(self.args, "a", "b", 40000000, 20000000, set(), 1000, 20000000, [direct])
        self.args[2].extend([edge("A", "X", "ax"), edge("X", "B", "xb")])
        alt = quote(self.args, "a", "b", 40000000, 20000000, set(), 1000, 20000000, [direct])
        self.assertEqual([h["channel"] for h in alt["route"]], ["0a", "ax", "xb", "0b"])
        self.assertEqual(alt["fee"], 30)

    def test_priority_and_fee_fallback(self):
        from graph import quote, Routing
        self.args[2][:] = [edge(ppm=1000), edge("A", "X", "ax"), edge("X", "B", "xb")]
        def path(priority, budget=100000):
            m = quote(self.args, "a", "b", 40000000, 20000000, set(), budget, 20000000, Routing([], priority))
            return [h["channel"] for h in m["route"]]
        self.assertIn("ab", path("reliable"))
        self.assertIn("ax", path("cheapest"))
        self.assertIn("ax", path("reliable", 30))

    def test_history_and_direction_caps(self):
        from graph import quote, Routing
        failure = circular(*self.args, "a", "b", 40000000, set())
        failure.update(result="failed", edge=["ab","B"], diagnostic={"failcodename":"WIRE_TEMPORARY_CHANNEL_FAILURE"})
        def retry(history, amount, minimum=1000, **options):
            return quote(self.args, "a", "b", 60000000, amount, set(), 100000, minimum, Routing(history, **options))
        self.assertEqual(retry([failure], 20000000, retry_pct=60)["amount"], 20000000)
        m = retry([failure], 39999000)
        self.assertLessEqual(m["route"][1]["amount_msat"], 40000010 // 4)
        self.assertEqual(m["amount"], 9999000)
        with self.assertRaises(ValueError):
            retry([failure], 39999000, minimum=10000000)
        m.update(result="failed", edge=["ab","B"])
        again = retry([failure,m], 39999000)
        self.assertLessEqual(again["route"][1]["amount_msat"], m["route"][1]["amount_msat"] // 4)
        self.assertEqual(retry([failure],39999000,exclude_failed=False)["amount"],39999000)
        self.args[2].append(edge(key="second",ppm=100))
        self.assertEqual(retry([failure], 5000000)["route"][1]["channel"],"second")
        self.assertEqual(retry([failure], 40000000)["amount"],40000000)
        success = dict(retry([failure], 5000000), result="settled")
        self.assertEqual(retry([success], 5000000)["route"][1]["channel"],"second")
        self.assertEqual(retry([success], 5000000,priority="cheapest")["route"][1]["channel"],"ab")
        self.args[2].pop()
        failure["diagnostic"]["failcodename"]="WIRE_CHANNEL_DISABLED"
        with self.assertRaises(ValueError):
            retry([failure], 5000000, exclude_failed=False)
        self.args[2].append(edge("B","A","ab"))
        reverse = quote(self.args, "b", "a", 20000000, 5000000, set(), 1000, 1000, Routing([failure]))
        self.assertEqual(reverse["amount"],5000000)

    def test_threshold_is_not_target(self):
        moves, skipped, extra, gap = distribute(*self.args, set(), 25, 75, 50, 20)
        self.assertEqual((moves[0]["amount"], extra, gap), (26000000, 13999980, 0))
        self.assertFalse(skipped)
        with self.assertRaisesRegex(ValueError, "maximum fee"):
            distribute(*self.args, set(), 25, 75, 50, 19)

    def test_helper_and_boundaries(self):
        self.ch["a"] = channel("a", 75)
        self.assertEqual(distribute(*self.args, set(), 25, 75, 50, 50)[0][0]["amount"], 24999000)
        self.ch["b"] = channel("b", 25)
        with self.assertRaisesRegex(ValueError, "No complementary"):
            distribute(*self.args, set(), 25, 75, 50, 50)
        with self.assertRaisesRegex(ValueError, "threshold"):
            distribute(*self.args, set(), 25, 75, 76, 50)

    def test_index_preserves_direction_avoidance_and_failure_caps(self):
        from graph import _Incoming
        owner, channels, edges = self.args
        edges.extend([edge("A", "X", "ax"), edge("X", "B", "xb")])
        index = _Incoming(owner, edges, set())
        for avoided, caps, expected in [
            (set(), {}, "ab"),
            ({("ab", "B")}, {}, "ax"),
            (set(), {("ab", "B"): 10000}, "ax"),
            (set(), {("ab", "A"): 10000}, "ab"),
        ]:
            move = circular(owner, channels, index, "a", "b", 20000000, set(), avoided, caps=caps)
            self.assertEqual(move["route"][1]["channel"], expected)
        with self.assertRaises(ValueError):
            distribute(*self.args, {"ab", "X"}, 25, 75, 50, 1000)

    def test_route_guards(self):
        for excluded in [{"A"}, {"ab"}, {"0b"}, {"tx:a"}]:
            with self.assertRaises(ValueError):
                circular(*self.args, "a", "b", 50000, excluded)
        self.args[2][0]["active"] = False
        with self.assertRaisesRegex(ValueError, "No active"):
            circular(*self.args, "a", "b", 50000, set())
        self.ch["b"]["receive"] = 200
        with self.assertRaisesRegex(ValueError, "receivable"):
            circular(*self.args, "a", "b", 50000, set())

    def test_multipart_cap(self):
        self.ch["c"] = channel("c", 90)
        self.ch["b"] = channel("b", 0)
        self.args[2].append(edge("C", "B", "cb"))
        moves, skipped, _, gap = distribute(*self.args, set(), 25, 75, 50, 39)
        self.assertEqual(len(moves), 1)
        self.assertTrue(skipped and gap)


class Commands(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.sent = []
        self.s = SimpleNamespace(
            owner="Z",
            info={},
            rate=250,
            excluded=set(),
            connected={"A"},
            peers={"A": dict(online=True, alias="a")},
            wallet={
                "in:0": dict(
                    status="confirmed",
                    amount_msat=1000000000,
                    scriptpubkey="5120" + "00" * 32,
                    reserved=False,
                )
            },
            channels={},
            caps=dict(fund=True, batch=True, connect=True, rebalance=True),
            public=lambda *a: {},
            txs={},
        )
        self.args = dict(kind="open", legs=[dict(peer="A", sat=500000)])
        self.m = Manager(d.name, self.rpc, lambda: {"id": self.s.owner}, set(), "unused")
        self.m.snapshot = lambda: self.s

    def rpc(self, method, **args):
        if method == "listpeers":
            return dict(peers=[dict(id="A", connected=True)])
        if method == "fundchannel":
            self.sent.append(args)
            raise TimeoutError()
        self.fail(method)

    def test_live_traffic(self):
        import time
        now=time.time()
        f=dict(status="settled",received_time=now-2,in_channel="a",out_channel="b",out_msat=1000,fee_msat=2)
        self.s.forward_history=[f,dict(f,status="failed"),dict(f,in_htlc_id=2),dict(f,received_time=now-7200)]
        self.assertNotIn("liveTraffic",self.m.handle(dict(action="view")))
        req=dict(action="view",liveTraffic=True)
        feed=self.m.handle(req)["liveTraffic"]
        self.assertEqual(len(feed["rows"]),2)
        self.assertEqual(feed,self.m.handle(req)["liveTraffic"])
        self.assertEqual(feed["rows"][0]["path"],["a","b"])
        self.assertFalse(self.sent)

    def test_receive_recovers_lost_response_without_reissuing(self):
        request = dict(action="receive", id="a" * 32, sat=123, description="order")
        records = []

        def guarded(method, params, begin):
            self.assertEqual(method, "invoice")
            begin()
            records.append(dict(params, status="unpaid", expires_at=100, bolt11="ln-test", payment_preimage="private"))
            raise TimeoutError()

        def read(method, **params):
            self.assertEqual(method, "listinvoices")
            if params:
                self.assertEqual(params, {"label": "zc-receive-" + request["id"]})
                return dict(invoices=records)
            return dict(invoices=[dict(label="rebalance", bolt11="internal"), *records])

        self.m.guarded, self.m.rpc = guarded, read
        with self.assertRaises(TimeoutError):
            self.m.handle(request)
        inv = self.m.handle(request)
        self.assertEqual(inv["amount"], 123000)
        self.assertNotIn("payment_preimage", inv)
        self.assertEqual(self.m.handle(dict(action="view"))["invoices"], [inv])
        for status in ("paid", "expired"):
            records[0]["status"] = status
            self.assertIsNone(self.m.handle(request)["bolt11"])
        with self.assertRaises(ValueError):
            self.m.handle(dict(request, sat=456))
        records.clear()
        with self.assertRaises(ValueError):
            self.m.handle(request)
        self.assertFalse(records)

    def test_receive_invalid_input_and_pre_dispatch_guard(self):
        request = dict(action="receive", id="a" * 32, sat=1)
        for override in (dict(id="bad"), dict(sat=False), dict(sat=0), dict(sat=1.5),
                         dict(description="x"*121), dict(description="a\nb")):
            with self.assertRaises(ValueError):
                self.m.handle(dict(request, **override))

        def reject(method, params, begin):
            raise ValueError("unsynchronized")

        self.m.guarded = reject
        with self.assertRaisesRegex(ValueError, "unsynchronized"):
            self.m.handle(request)

    def review(self):
        return self.m.handle(dict(action="review", args=self.args))["id"]

    def evidence(self):
        self.s.coins = {**self.s.wallet, "tx:1": dict(amount_msat=499850000)}
        self.s.txs["tx"] = dict(
            hash="tx",
            blockheight=5,
            inputs=[dict(txid="in", index=0)],
            outputs=[dict(index=0, amount_msat=500000000), dict(index=1, amount_msat=499850000)],
        )
        self.s.channels["channel"] = dict(
            output="tx:0",
            origin="local",
            private=False,
            peer="A",
            capacity=500000000,
            state="CHANNELD_NORMAL",
        )

    def splice_fixture(self, direction="in"):
        key = "a" * 64
        c = channel(key, 90)
        c.update(
            peer="A",
            state="CHANNELD_NORMAL",
            online=True,
            confirmed=True,
            htlcs=0,
            splice_supported=True,
            output="old:0",
        )
        self.s.channels = {key: c}
        self.s.caps.update(splicein=True, spliceout=True)
        self.s.moves = []
        self.s.info["blockheight"] = 10
        self.args = dict(kind="splice", id=key, direction=direction, sat=20000)

        def rpc(method, **params):
            self.sent.append((method, params))
            raise TimeoutError()

        self.m.rpc = rpc
        return c

    def close_fixture(self):
        c = self.splice_fixture()
        c.update(output="b"*64 + ":1", closure=None, close_address="wallet", close_script="script",
                 wallet_close=True, scid="123x4x1")
        self.s.caps["close"] = True
        self.args = dict(kind="close", id=c["id"])
        return c

    def test_close_confirmation_and_pinned_terms(self):
        c = self.close_fixture()
        for key, value in (("online", False), ("wallet_close", False), ("confirmed", False),
                           ("lease", True), ("inflight", True), ("htlcs", 1), ("state", "ONCHAIN")):
            with patch.dict(c, {key: value}), self.assertRaises(ValueError):
                self.review()
        for extra in (dict(destination="external"), dict(unilateraltimeout=1), dict(id=c["peer"])):
            with patch.dict(self.args, extra), self.assertRaises(ValueError):
                self.review()
        cmd = dict(action="execute", id=self.review())
        with self.assertRaises(ValueError):
            self.m.handle(cmd)
        for key, value in (("owned", 0), ("close_address", "changed"), ("output", "b"*64 + ":2"),
                           ("htlcs", 1), ("peer", "changed")):
            with patch.dict(c, {key: value}), self.assertRaises(ValueError):
                self.m.handle(dict(cmd, confirm="CLOSE"))
        self.assertFalse(self.sent)

    def test_close_lost_reply_never_replayed(self):
        c = self.close_fixture()
        cmd = dict(action="execute", id=self.review(), confirm="CLOSE")
        self.assertEqual(self.m.handle(cmd)["status"], "pending")
        with self.assertRaises(ValueError):
            self.m.handle(cmd)
        c.update(closure="settled", state="ONCHAIN", usable=False)
        self.s.moves = [dict(account_id=c["id"], primary_tag="channel_close", utxo=c["output"],
                             spending_txid="tx", blockheight=10)]
        self.s.coins = {"tx:0": dict(amount_msat=89000000)}
        self.s.txs["tx"] = dict(blockheight=10, inputs=[dict(txid="b"*64, index=2)],
                                outputs=[dict(index=0, amount_msat=89000000, scriptPubKey="script"),
                                         dict(index=1, amount_msat=10000000, scriptPubKey="peer")])
        self.assertTrue(self.m.handle(dict(action="view"))["pending"])
        self.s.txs["tx"]["inputs"][0]["index"] = 1
        with patch.dict(self.s.moves[0], extra_tags=["splice"]):
            self.assertTrue(self.m.handle(dict(action="view"))["pending"])
        with patch.dict(self.s.coins, clear=True):
            self.assertTrue(self.m.handle(dict(action="view"))["pending"])
        r = self.m.handle(dict(action="view"))["history"][0]
        self.assertEqual((r["status"], r["proceeds"], r["mining_fee"]), ("settled", 89000000, 1000000))
        self.assertEqual(self.sent, [("close", dict(id=c["id"], unilateraltimeout=0))])

    def batch_fixture(self):
        c = self.splice_fixture()
        other = dict(c, id="b"*64, peer="B", scid="2x1x1", output="old:1")
        self.s.channels[other["id"]] = other
        self.s.caps["batch_splice"] = True
        self.args = dict(kind="splice", direction="in", sat=20000, ids=list(self.s.channels))
        return c, other

    def test_partial_splice_review(self):
        a, b = self.batch_fixture()
        c = dict(b, id="c"*64, output="old:2", peer="C", online=False)
        self.s.channels[c["id"]] = c
        self.args["ids"].append(c["id"])
        for partial in (False, 1, "true"):
            with patch.dict(self.args, partial=partial), self.assertRaises(ValueError):
                self.review()
        self.args["partial"] = True
        q = self.m.handle(dict(action="review", args=self.args))
        p = q["plan"]
        self.assertEqual(p["ids"], [a["id"], b["id"]])
        self.assertEqual(p["total_sat"], 40000)
        self.assertEqual(p["omitted"], [dict(id=c["id"], reason="offline")])
        c["online"] = True
        cmd = dict(action="execute", id=q["id"])
        r = self.m.handle(cmd)
        self.assertEqual(self.sent[0][1]["ids"], [a["id"], b["id"]])
        self.assertEqual(r["status"], "pending")
        self.assertIn("skipped", str(r["details"]))
        with self.assertRaises(ValueError):
            self.m.handle(cmd)
        self.assertEqual(len(self.sent), 1)

    def test_partial_changes_only_remove_approved_channels(self):
        a,b = self.batch_fixture()
        c = dict(b, id="c"*64, output="old:2", peer="C")
        self.s.channels[c["id"]] = c
        self.args.update(partial=True, ids=list(self.s.channels), direction="out")
        cmd = dict(action="execute", id=self.review())
        with patch.dict(b, htlcs=1), patch.dict(a, online=False), self.assertRaisesRegex(ValueError,"two eligible"):
            self.m.handle(cmd)
        with patch.dict(b, output="other:3"), self.assertRaisesRegex(ValueError,"funding changed"):
            self.m.handle(cmd)
        with patch.object(self.s, "rate", self.s.rate+1), self.assertRaisesRegex(ValueError,"Terms changed"):
            self.m.handle(cmd)
        self.assertFalse(self.sent)
        b["spend"] = 0
        r = self.m.handle(cmd)
        self.assertIn("Insufficient spendable", str(r["details"]))
        self.assertEqual(self.sent[0][1]["ids"], [a["id"], c["id"]])
        self.assertEqual(self.sent[0][1]["sat"], 20000)

    def test_partial_approval_htlc_preserves_boundaries(self):
        a,b = self.batch_fixture()
        for i in range(2, 94):
            key = f"{i:064x}"
            self.s.channels[key] = dict(b, id=key, output=f"old:{i}", peer=str(i),
                                        scid=f"2x1x{i}", online=i < 63)
        ids = list(self.s.channels)
        self.args.update(ids=ids, partial=True, sat=10000)
        q = self.m.handle(dict(action="review", args=self.args))
        a["htlcs"] = 1
        self.s.channels[ids[-1]]["online"] = True
        self.s.channels[ids[-2]]["htlcs"] = 1
        r = self.m.handle(dict(action="execute", id=q["id"], groups=[11,11,11,10,10,10]))
        self.assertEqual(self.sent[0][1]["ids"], ids[1:11])
        self.assertIn("HTLC", str(r["details"]))

    def test_series_late_htlc(self):
        from manager import TICK
        self.series_fixture()
        self.confirm_first()
        self.s.channels[self.args["ids"][8]]["htlcs"] = 1
        self.m.handle(dict(action=TICK))
        self.assertEqual(self.sent[1], self.args["ids"][7:8]+self.args["ids"][9:])

    def test_series_skip_empty_last(self):
        from manager import TICK
        self.series_fixture()
        self.confirm_first()
        for key in self.args["ids"][7:]:
            self.s.channels[key]["online"] = False
        self.m.handle(dict(action=TICK))
        self.assertEqual(len(self.sent),1)
        self.assertFalse(self.m.handle(dict(action="view"))["pending"])

    def test_partial_splice_single_or_none(self):
        a, b = self.batch_fixture()
        self.args.update(partial=True, direction="out")
        b["spend"] = 0
        p = self.m.handle(dict(action="review", args=self.args))["plan"]
        self.assertEqual(p["ids"], [a["id"]])
        self.assertNotIn("replacements", p)
        self.assertIn("Insufficient", p["omitted"][0]["reason"])
        a["lease"] = True
        with self.assertRaises(ValueError):
            self.review()
        self.assertFalse(self.sent)

    def test_large_partial_splice_explicit_approval(self):
        from native import batch_script
        a, b = self.batch_fixture()
        for i in range(2, 94):
            key = f"{i:064x}"
            self.s.channels[key] = dict(b, id=key, output=f"old:{i}", peer=str(i),
                                        scid=f"2x1x{i}", online=i < 65)
        self.args.update(ids=list(self.s.channels), partial=True, sat=10000)
        q = self.m.handle(dict(action="review", args=self.args))
        p = q["plan"]
        self.assertEqual(p["ids"], self.args["ids"][:65])
        self.assertEqual(len(p["omitted"]), 29)
        self.assertEqual(p["total_sat"], 650000)
        with self.assertRaises(ValueError):
            self.m.handle(dict(action="execute", id=q["id"]))
        self.assertFalse(self.sent)
        self.assertEqual(p["groups"],[11,11,11,11,11,10])
        self.m.handle(dict(action="execute", id=q["id"],groups=p["groups"]))
        self.assertNotIn("series",self.m.handle(dict(action="view")))
        [(method, params)] = self.sent
        self.assertEqual(method, "wallet_batch")
        self.assertEqual(params["ids"], p["ids"][:11])
        self.assertEqual(batch_script(**params).count("10000sat -> "), 11)

    def adaptive_fixture(self, count=5, fallback=False, direction="in"):
        a,b = self.batch_fixture()
        for i in range(2,count):
            key = f"{i:064x}"
            self.s.channels[key] = dict(b, id=key, peer=str(i), output=f"old:{i}", scid=f"2x1x{i}")
        for c in self.s.channels.values():
            c["inflight"] = False
        self.args.update(partial=True, adaptive=True, fallback=fallback, direction=direction,
                         ids=list(self.s.channels))
        self.m.sync = lambda _: True
        def submit(method, **params):
            self.sent.append((method, params))
            raise ValueError("CLN dev-splice (-32602) refused")
        self.m.rpc = submit
        self.codes = {}
        def proof(job):
            job["abort_peers"] = self.codes
            return True
        self.m.verify_timeout = proof
        q = self.m.handle(dict(action="review",args=self.args))
        return dict(action="execute", id=q["id"], groups=q["plan"]["groups"],
                    fallback=fallback, extra_fees=True, skip_verified=True)

    def adaptive_tick(self, elapsed=65):
        import time
        from manager import TICK
        with patch("manager.time.time", return_value=time.time()+elapsed):
            return self.m.handle(dict(action=TICK))

    def test_adaptive_no_fee_approval_or_escalation(self):
        cmd = self.adaptive_fixture()
        for changes in (dict(extra_fees=False), dict(extra_fees=1), dict(fallback=True),
                        dict(groups=[2,3]), dict(skip_verified=False)):
            with self.assertRaises(ValueError):
                self.m.handle(dict(cmd, **changes))
        self.assertFalse(self.sent)

    def test_adaptive_retry_only_survivors_and_limit(self):
        self.m.handle(self.adaptive_fixture())
        ids = self.args["ids"]
        with patch.object(self.m,"verify_timeout",return_value=False):
            self.adaptive_tick()
        self.assertEqual(len(self.sent),1)
        for i, peer in enumerate(("A","B","2"),1):
            self.codes = {peer:"incompatible"}
            self.adaptive_tick(i*65)
        self.assertEqual([x["ids"] for _,x in self.sent],[ids,ids[1:]])
        self.assertFalse(self.m.handle(dict(action="view"))["pending"])
        self.assertTrue(all(x["sat"]==20000 for _,x in self.sent))

    def test_adaptive_stop_unattributed(self):
        self.m.handle(self.adaptive_fixture(6, direction="out"))
        self.adaptive_tick()
        self.adaptive_tick(130)
        self.assertEqual(len(self.sent),1)
        self.assertTrue(all(method=="wallet_batch" for method,_ in self.sent))

    def test_adaptive_cooldown_no_fallback(self):
        self.m.handle(self.adaptive_fixture(2, fallback=True))
        self.codes = {"A":"cooldown"}
        self.adaptive_tick()
        self.assertEqual(self.sent[1], ("splicein",dict(channel=self.args["ids"][1],amount="20000")))

    def test_adaptive_cancel_and_rate_change(self):
        cmd = self.adaptive_fixture()
        self.m.handle(cmd)
        self.m.handle(dict(action="cancel_groups",id=cmd["id"]))
        self.codes = {"A":"incompatible"}
        self.adaptive_tick()
        self.assertEqual(len(self.sent),1)
        self.assertFalse(self.m.handle(dict(action="view"))["pending"])

    def test_adaptive_changed_rate_stops(self):
        self.m.handle(self.adaptive_fixture())
        self.s.rate += 1
        self.adaptive_tick()
        self.assertEqual(len(self.sent),1)
        self.assertFalse(self.m.handle(dict(action="view"))["pending"])

    def test_adaptive_memory(self):
        from manager import batch_plan
        import time
        self.adaptive_fixture(4)
        now = int(time.time())
        job = dict(node="Z",status="failed",phase="aborted",started=now,recovered_at=now,
                   abort_peers={"A":"incompatible","B":"cooldown"})
        ids = self.args["ids"]
        self.assertEqual(batch_plan(self.s,self.args,[job])["ids"], ids[2:])
        p = batch_plan(self.s,dict(self.args,fallback=True),[job])
        self.assertEqual(p["groups"],[2])
        self.assertEqual(p["ids"],ids[2:])
        with patch("manager.time.time",return_value=now+86401):
            self.assertEqual(batch_plan(self.s,self.args,[job])["ids"],ids[1:])
        with patch("manager.time.time",return_value=now+7*86400+1):
            self.assertEqual(batch_plan(self.s,self.args,[job])["ids"],ids)

    def series_fixture(self, refusal=False, skip=True):
        a,b = self.batch_fixture()
        for i in range(2, 13):
            key = f"{i:064x}"
            self.s.channels[key] = dict(b, id=key, output=f"old:{i}", peer=str(i), scid=f"2x1x{i}")
        for c in self.s.channels.values():
            c["inflight"] = False
        self.args.update(ids=list(self.s.channels), partial=True, sat=10000)
        q = self.m.handle(dict(action="review", args=self.args))
        self.assertEqual(q["plan"]["groups"], [7, 6])
        self.m.sync = lambda _: True
        def submit(method, **params):
            self.assertEqual(method, "wallet_batch")
            self.sent.append(params["ids"])
            if refusal and len(self.sent) == 1:
                raise ValueError("CLN dev-splice (-32602) · native refusal")
            return dict(txid=str(len(self.sent))*64)
        self.m.rpc = submit
        self.m.handle(dict(action="execute", id=q["id"], groups=[7,6], **({"skip_verified":True} if skip else {})))
        return q["id"]

    def test_skip_only_after_verified_abort(self):
        import time
        from manager import TICK
        self.series_fixture(refusal=True)
        self.m.verify_timeout = lambda _: False
        with patch("manager.time.time", return_value=time.time()+65):
            self.m.handle(dict(action=TICK))
            self.assertEqual(len(self.sent),1)
            self.m.verify_timeout = lambda _: True
            v = self.m.handle(dict(action="view"))
            self.assertEqual(v["history"][0]["phase"], "aborted")
            self.assertEqual(v["series"]["remaining"],6)
            self.assertEqual(len(self.sent),1)
            self.m.handle(dict(action=TICK))
            self.m.handle(dict(action=TICK))
            self.assertEqual(self.sent,[self.args["ids"][:7],self.args["ids"][7:]])

    def test_lost_abort_proof_stops_queue(self):
        import time
        from manager import TICK
        self.series_fixture(refusal=True)
        with patch("manager.time.time", return_value=time.time()+65):
            self.m.verify_timeout = lambda _: True
            self.assertIn("series",self.m.handle(dict(action="view")))
            self.m.verify_timeout = lambda _: False
            self.m.handle(dict(action=TICK))
            self.assertEqual(len(self.sent),1)
            self.assertNotIn("series",self.m.handle(dict(action="view")))

    def test_cancel_uncertain_series(self):
        import time
        from manager import TICK
        first = self.series_fixture(refusal=True)
        self.m.handle(dict(action="cancel_groups",id=first))
        self.m.verify_timeout = lambda _: True
        with patch("manager.time.time",return_value=time.time()+65):
            self.m.handle(dict(action=TICK))
            self.assertFalse(self.m.handle(dict(action="view"))["pending"])
        self.assertEqual(len(self.sent),1)

    def test_legacy_approval_stops_after_refusal(self):
        self.series_fixture(refusal=True, skip=False)
        self.assertNotIn("series",self.m.handle(dict(action="view")))
        self.assertEqual(len(self.sent),1)

    def confirm_first(self):
        self.s.info["blockheight"] = 20
        self.s.wallet = {"1"*64+":7":dict(status="confirmed", reserved=False, amount_msat=929800000)}
        self.s.coins = {**self.s.wallet, "in:0":dict(amount_msat=1000000000)}
        for i, key in enumerate(self.sent[0]):
            self.s.channels[key].update(output="1"*64+f":{i}", capacity=110000000)
        self.s.txs["1"*64] = dict(blockheight=20,
            inputs=[dict(txid="old",index=i) for i in range(7)]+[dict(txid="in",index=0)],
            outputs=[dict(index=i,amount_msat=v) for i,v in enumerate([110000000]*7+[929800000])])

    def locking_first(self):
        self.series_fixture()
        self.confirm_first()
        self.m.verify_change = lambda *_: True
        self.s.splice_candidates = {}
        for i, key in enumerate(self.sent[0]):
            self.s.channels[key].update(output=f"old:{i}", capacity=100000000,
                                        inflight=True, state="CHANNELD_AWAITING_SPLICE")
            self.s.splice_candidates[key] = dict(funding_txid="1"*64, funding_outnum=i,
                                                  total_funding_msat=110000000, splice_amount=10000)
        coin = next(iter(self.s.wallet.values()))
        coin["blockheight"] = 20
        return coin

    def test_confirmed_change_advances_once_without_settlement(self):
        from manager import TICK, splice_block
        self.locking_first()
        self.assertTrue(self.m.handle(dict(action="view"))["pending"])
        self.assertEqual(len(self.sent), 1)
        self.m.handle(dict(action=TICK))
        self.m.handle(dict(action=TICK))
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.sent[0] + self.sent[1], self.args["ids"])
        self.assertTrue(splice_block(self.s, self.s.channels[self.sent[1][0]]))
        view = self.m.handle(dict(action="view"))
        self.assertEqual([x["status"] for x in view["history"][:2]], ["pending", "pending"])
        self.assertEqual(view["history"][1]["done"], 0)
        for i, key in enumerate(self.sent[0]):
            self.s.channels[key].update(output="1"*64+f":{i}", capacity=110000000,
                                        inflight=False, state="CHANNELD_NORMAL")
        view = self.m.handle(dict(action="view"))
        self.assertEqual(view["history"][1]["status"], "settled")
        self.assertTrue(view["pending"])

    def test_early_change_requires_consistent_evidence(self):
        from manager import TICK
        coin = self.locking_first()
        with patch.object(self.m, "verify_change", return_value=False):
            self.assertFalse(self.m.handle(dict(action=TICK)))
            self.assertEqual(len(self.sent), 1)
        candidate = self.s.splice_candidates[self.sent[0][0]]
        tx = self.s.txs["1"*64]
        for obj, change in (
                (coin, dict(reserved=True)), (coin, dict(status="unconfirmed")),
                (coin, dict(blockheight=19)), (coin, dict(amount_msat=1)),
                (tx, dict(blockheight=0)), (tx, dict(blockheight=21)),
                (tx, dict(inputs=tx["inputs"][1:])), (tx, dict(outputs=tx["outputs"][:-1])),
                (candidate, dict(funding_txid="2"*64)), (candidate, dict(funding_outnum=1)),
                (candidate, dict(total_funding_msat=1)), (candidate, dict(splice_amount=0)),
                (self.s.channels[self.args["ids"][-1]], dict(inflight=True))):
            with self.subTest(change=change), patch.dict(obj, change):
                self.assertFalse(self.m.handle(dict(action=TICK)))
                self.assertEqual(len(self.sent), 1)
        self.m.handle(dict(action=TICK))
        self.assertEqual(len(self.sent), 2)

    def test_series_advance_only_once_after_proof(self):
        from manager import TICK
        first = self.series_fixture()
        self.assertFalse(self.m.handle(dict(action=TICK)))
        self.confirm_first()
        view = self.m.handle(dict(action="view"))
        self.assertEqual(view["series"]["remaining"],6)
        self.assertTrue(view["pending"])
        self.assertEqual(len(self.sent),1)
        with self.assertRaises(ValueError):
            self.m.handle(dict(action="execute",id=first,groups=[7,6]))
        self.m.handle(dict(action=TICK))
        self.m.handle(dict(action=TICK))
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.sent[0]+self.sent[1], self.args["ids"])

    def test_cancel_series_does_not_cancel_inflight(self):
        from manager import TICK
        first = self.series_fixture()
        self.m.handle(dict(action="cancel_groups",id=first))
        self.assertTrue(self.m.handle(dict(action="view"))["pending"])
        self.confirm_first()
        self.m.handle(dict(action=TICK))
        self.assertFalse(self.m.handle(dict(action="view"))["pending"])
        self.assertEqual(len(self.sent),1)

    def test_changed_series_stops(self):
        from manager import TICK
        self.series_fixture()
        self.confirm_first()
        self.s.channels[self.args["ids"][-1]]["output"] = "other:9"
        self.m.handle(dict(action=TICK))
        self.assertFalse(self.m.handle(dict(action="view"))["pending"])
        self.assertEqual(len(self.sent),1)

    def test_expired_series_stops(self):
        from manager import TICK
        import time
        self.series_fixture()
        self.confirm_first()
        with patch("manager.time.time",return_value=time.time()+86401):
            self.m.handle(dict(action=TICK))
        self.assertFalse(self.m.handle(dict(action="view"))["pending"])
        self.assertEqual(len(self.sent),1)

    def test_expired_splice_recovers_once_on_view(self):
        a, b = self.batch_fixture()
        for c in (a, b):
            c["inflight"] = False
        cmd = dict(action="execute", id=self.review())
        self.assertEqual(self.m.handle(cmd)["status"], "pending")
        self.m.sync = lambda _: True
        calls = []
        self.m.verify_timeout = lambda j: calls.append(j["id"]) or True
        self.assertTrue(self.m.handle(dict(action="view"))["pending"])
        self.assertFalse(calls)
        import time
        with patch("manager.time.time", return_value=time.time() + 610):
            for change in (dict(online=False), dict(inflight=True), dict(confirmed=False),
                           dict(capacity=1), dict(output="other:0"), dict(state="CHANNELD_AWAITING_SPLICE")):
                with patch.dict(b, change):
                    self.assertTrue(self.m.handle(dict(action="view"))["pending"])
            with patch.dict(self.s.wallet["in:0"], reserved=True):
                self.assertTrue(self.m.handle(dict(action="view"))["pending"])
            with patch.dict(self.s.txs, spent=dict(inputs=[dict(txid="old",index=0)])):
                self.assertTrue(self.m.handle(dict(action="view"))["pending"])
            self.assertFalse(calls)
            with patch.object(self.m, "verify_timeout", side_effect=ValueError("Busy")):
                self.assertTrue(self.m.handle(dict(action="view"))["pending"])
            for _ in range(2):
                v = self.m.handle(dict(action="view"))
                self.assertFalse(v["pending"] or v["splicing"])
                r = v["history"][0]
                self.assertEqual((r["status"],r["done"],r["fee"]), ("failed",0,0))
            self.assertEqual(calls, [cmd["id"]])
            with self.assertRaises(ValueError):
                self.m.handle(cmd)
        self.assertEqual(len(self.sent), 1)

    def test_timeout_preserves_ambiguous_jobs(self):
        a, b = self.batch_fixture()
        a["inflight"] = b["inflight"] = False
        p = self.m.handle(dict(action="review", args=self.args))["plan"]
        j = dict(plan=p, node="Z", started=1, phase="uncertain", method="wallet_batch", done=0)
        self.m.sync = lambda _: True
        self.m.verify_timeout = lambda _: True
        self.assertTrue(self.m.expired_batch(j, self.s))
        for change in (dict(txid="known"),dict(phase="submitted"),dict(method="splicein"),dict(done=1)):
            self.assertFalse(self.m.expired_batch(dict(j, **change), self.s))
        with patch.object(self.m, "sync", return_value=False):
            self.assertFalse(self.m.expired_batch(j, self.s))
        out = dict(j, plan=dict(p, direction="out", wallet={}))
        self.assertFalse(self.m.expired_batch(out, self.s))
        out["recovery_wallet"] = p["wallet"]
        self.assertTrue(self.m.expired_batch(out, self.s))

        def race(_):
            b["inflight"] = True
            return True
        self.m.verify_timeout = race
        self.assertFalse(self.m.expired_batch(j, self.s))

    def test_batch_splice_validation(self):
        from native import batch_script
        a, b = self.batch_fixture()
        for change in (dict(online=False), dict(lease=True), dict(htlcs=1), dict(splice_supported=False),
                       dict(inflight=True), dict(output=a["output"])):
            with patch.dict(b, change), self.assertRaises(ValueError):
                self.review()
        for change in (dict(ids=[a["id"]]*2), dict(sat=600000), dict(direction="bad"), dict(script="bad")):
            with patch.dict(self.args, change), self.assertRaises(ValueError):
                self.review()
        with self.assertRaises(ValueError):
            batch_script([a["id"], "b"*64 + "; 100% -> wallet"], "in", 20000, 253)
        cmd = dict(action="execute", id=self.review())
        b["output"] = "changed:1"
        with self.assertRaises(ValueError):
            self.m.handle(cmd)
        self.assertFalse(self.sent)

    def test_batch_splice_lost_reply(self):
        a, b = self.batch_fixture()
        cmd = dict(action="execute", id=self.review())
        self.assertEqual(self.m.handle(cmd)["status"], "pending")
        a.update(output="new:0", capacity=120000000)
        self.s.coins = {**self.s.wallet, "new:2": dict(amount_msat=959849000)}
        self.s.txs["new"] = dict(
            blockheight=10,
            inputs=[dict(txid="old", index=0), dict(txid="old", index=1), dict(txid="in", index=0)],
            outputs=[dict(index=i, amount_msat=v) for i, v in enumerate([120000000,120000000,959849000])],
        )
        self.assertTrue(self.m.handle(dict(action="view"))["pending"])
        with self.assertRaises(ValueError):
            self.m.handle(cmd)
        b.update(output="different:1", capacity=120000000)
        self.assertTrue(self.m.handle(dict(action="view"))["pending"])
        b["output"] = "new:1"
        with patch.dict(self.s.coins, {"new:2": dict(amount_msat=11)}):
            self.assertTrue(self.m.handle(dict(action="view"))["pending"])
        r = self.m.handle(dict(action="view"))["history"][0]
        self.assertEqual((r["status"],r["done"],r["fee"]), ("settled",2,151000))
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.sent[0][0],"wallet_batch")

    def test_splice_review(self):
        c = self.splice_fixture()
        for attr, bad in (
            ("confirmed", False),
            ("splice_supported", False),
            ("state", "CHANNELD_AWAITING_LOCKIN"),
            ("htlcs", 1),
            ("online", False),
            ("inflight", True),
        ):
            old = c.get(attr)
            c[attr] = bad
            with self.assertRaises(ValueError):
                self.review()
            c[attr] = old
        self.s.excluded = {"in:0"}
        with self.assertRaises(ValueError):
            self.review()
        self.s.excluded.clear()
        cmd = dict(action="execute", id=self.review())
        c["output"] = "other:0"
        with self.assertRaises(ValueError):
            self.m.handle(cmd)
        self.assertFalse(self.sent)

    def test_splice_lost_reply(self):
        c = self.splice_fixture()
        cmd = dict(action="execute", id=self.review())
        self.assertEqual(self.m.handle(cmd)["status"], "pending")
        with self.assertRaises(ValueError):
            self.m.handle(cmd)
        self.assertEqual(self.sent, [("splicein", dict(channel=c["id"], amount="20000"))])
        c.update(output="new:0", capacity=120000000)
        self.s.coins = {**self.s.wallet, "new:1": dict(amount_msat=979850000)}
        self.s.txs["new"] = dict(
            blockheight=10,
            inputs=[dict(txid="wrong", index=0), dict(txid="in", index=0)],
            outputs=[dict(index=0, amount_msat=120000000), dict(index=1, amount_msat=979850000)],
        )
        self.assertTrue(self.m.handle(dict(action="view"))["pending"])
        self.s.txs["new"]["inputs"][0]["txid"] = "old"
        r = self.m.handle(dict(action="view"))["history"][0]
        self.assertEqual((r["status"], r["fee"]), ("settled", 150000))
        self.assertEqual(len(self.sent), 1)

    def test_splice_rejection(self):
        self.splice_fixture()

        def refuse(method, **params):
            exc = ValueError("CLN refusal")
            exc.code = -32602
            raise exc

        self.m.rpc = refuse
        r = self.m.handle(dict(action="execute", id=self.review()))
        self.assertEqual(r["status"], "failed")
        self.assertFalse(self.m.handle(dict(action="view"))["pending"])

    def test_splice_features(self):
        from native import supports_splice

        for bit in (62, 63):
            self.assertTrue(supports_splice(hex(1 << bit)[2:]))
        for bits in (None, "", "malformed", "20", "010000000000000000"):
            self.assertFalse(supports_splice(bits))

    def test_splice_out_wallet_only(self):
        self.splice_fixture("out")
        for extra in (
            dict(destination="external"),
            dict(sat=90001),
            dict(sat=0),
            dict(sat="all"),
            dict(direction="script"),
        ):
            with self.assertRaises(ValueError):
                self.m.handle(dict(action="review", args=dict(self.args, **extra)))
        self.m.handle(dict(action="execute", id=self.review()))
        self.assertEqual(self.sent, [("spliceout", dict(channel=self.args["id"], amount="20000"))])

    def test_mismatch_and_changed_terms(self):
        k = self.review()
        with self.assertRaisesRegex(ValueError, "exact"):
            self.m.handle(dict(action="execute", id=k, amount=1))
        self.s.rate += 1
        with self.assertRaisesRegex(ValueError, "Terms changed"):
            self.m.handle(dict(action="execute", id=k))
        self.assertFalse(self.sent)

    def test_lost_reply_then_native_evidence(self):
        k = self.review()
        cmd = dict(action="execute", id=k)
        self.assertEqual(self.m.handle(cmd)["status"], "pending")
        with self.assertRaisesRegex(ValueError, "unresolved"):
            self.review()
        self.evidence()
        result = self.m.handle(dict(action="view"))["history"][0]
        self.assertEqual((result["status"], result["fee"], result["change"]), ("settled", 150000, 499850000))
        with self.assertRaisesRegex(ValueError, "already used"):
            self.m.handle(cmd)
        self.assertEqual(len(self.sent), 1)

    def batch(self):
        self.s.peers["B"] = dict(online=False, alias="b", addresses=[])
        self.args.update(partial=True)
        self.args["legs"].append(dict(peer="B", sat=100000))

    def test_partial_connection_loss_and_lost_receipt(self):
        self.batch()

        def rpc(method, **params):
            if method == "multifundchannel":
                self.sent.append(params)
                raise TimeoutError
            return self.rpc(method, **params)

        self.m.rpc = rpc
        cmd = dict(action="execute", id=self.review())
        r = self.m.handle(cmd)
        self.assertIn("No address", r["details"][0])
        self.assertEqual(self.sent[0]["minchannels"], 1)
        self.assertEqual(self.sent[0]["destinations"], [dict(id="A", amount=500000, announce=True)])
        self.evidence()
        v = self.m.handle(dict(action="view"))["history"][0]
        self.assertEqual(
            (v["status"], v["done"], v["count"], v["funded_sat"], v["fee"]), ("partial", 1, 2, 500000, 150000)
        )
        with self.assertRaises(ValueError):
            self.m.handle(cmd)
        self.assertEqual(len(self.sent), 1)

    def test_strict_or_unavailable_batch(self):
        self.batch()
        self.args["partial"] = False
        with self.assertRaisesRegex(ValueError, "no advertised"):
            self.review()
        self.args["partial"] = True
        self.s.excluded.add("B")
        with self.assertRaisesRegex(ValueError, "protected"):
            self.review()
        self.s.excluded.clear()
        self.s.connected.clear()
        self.s.peers["A"].update(online=False, addresses=[])
        r = self.m.handle(dict(action="execute", id=self.review()))
        self.assertEqual((r["status"], len(r["details"])), ("failed", 2))
        self.assertFalse(self.sent)

    def test_subset_evidence_is_exact(self):
        self.batch()
        p = funding(self.s, self.args["legs"], True)
        self.evidence()
        self.assertIsNone(receipt(self.s, dict(p, partial=False), None))
        self.assertIsNone(receipt(self.s, p, None, ["B"]))
        self.assertIsNone(receipt(self.s, p, None, ["A", "B"], ["B"]))
        self.s.channels["new"] = dict(output=None, peer="B", state="OPENINGD")
        self.assertIsNone(receipt(self.s, p, None))
        del self.s.channels["new"]
        self.assertTrue(receipt(self.s, p, None))
        self.s.channels["channel"]["capacity"] += 1
        self.assertIsNone(receipt(self.s, p, None))

    def test_advanced_routing_controls(self):
        self.s.channels = {"a": channel("a",90), "b": channel("b",10)}
        self.s.edges = [edge()]
        args = dict(kind="balance",low=25,high=75,target=50,maxfee=1000)
        def review(**opts):
            return self.m.handle(dict(action="review",args=dict(args,**opts)))["plan"]
        default = review()
        self.assertEqual(default["seconds"],600)
        self.assertEqual(default["routing"],dict(priority="reliable",exclude_failed=True,retry_pct=25))
        self.assertFalse(default["auto_time"])
        self.assertEqual(review(seconds=480)["seconds"],480)
        for opts in (dict(priority="other"),dict(retry_pct=0),dict(retry_pct=100),dict(auto_time=1),dict(exclude_failed=1)):
            with self.assertRaises(ValueError):
                review(**opts)
        for pairs,expected in [(1,600),(50,750),(72,900)]:
            with patch("manager.distribute",return_value=([dict(amount=1000,fee=1)]*pairs,[],0,0)):
                self.assertEqual(review(auto_time=True)["seconds"],expected)

    def test_auto_target_weighted_subset_and_bounds(self):
        from graph import auto_balance
        a, b = channel("a", 90), channel("b", 10)
        for k in ("capacity", "owned", "spend", "receive"):
            a[k] *= 3
        b["receive"] = 10000001
        channels = {"a": a, "b": b, "other": channel("other", 0)}
        def calc(low, high):
            return auto_balance(channels, ["a", "b"], low, high)
        self.assertEqual(calc(25, 75), dict(target=70, share=70, limits={"a": 57000000, "b": 9500000}))
        self.assertEqual(calc(25, 70)["target"], 69)
        self.assertEqual(calc(72, 90)["target"], 73)
        with self.assertRaises(ValueError):
            calc(69, 70)

    def test_auto_target_preview_and_approval(self):
        self.s.channels = {"a": channel("a", 90), "b": channel("b", 30),
                           "c": dict(channel("c", 1), online=False)}
        self.s.edges = [edge()]
        self.args = dict(kind="balance", low=25, high=75, maxfee=1000, auto_target=True)
        for mode in (False, True):
            q = self.m.handle(dict(action="estimate", args=dict(self.args, auto=mode)))
            self.assertEqual((q["target"], q["total_sat"]), (60, 28499))
        with self.assertRaises(ValueError):
            self.m.handle(dict(action="review", args=dict(self.args, auto_target=1)))
        reviewed = self.review()
        self.s.channels["a"] = channel("a", 80)
        with self.assertRaisesRegex(ValueError, "Terms changed"):
            self.m.handle(dict(action="execute", id=reviewed))

    def test_auto_target_fee_in_reserve(self):
        r = self.simulated_transfer(["complete"], kind="balance", low=25, high=75, auto_target=True)
        self.assertEqual((r["moved"], r["fee"]), (37999000, 20))
        self.assertLessEqual(r["moved"] + r["fee"], 38000000)

    def simple_profile(self):
        return dict(enabled=True, sequential=True, interval=15, low=25, high=75, target=50, autoTarget=False,
                       max=100000, auto=False, margin=25, capChannel=True, channelLimit=5000,
                       capRate=True, maxPpm=150, verifySeconds=30, priority="reliable",
                       excludeFailed=True, retryPct=25, autoTime=False, seconds=600,
                       rounds=5, minimum=10000, memory=30)

    def arm(self, **params):
        self.m.identity = lambda: {"id":"Z"}
        self.m.sync = lambda info: True
        req = dict(action="save_rebalance_profile", node="Z", revision=0,
                   profile=dict(self.simple_profile(), **params), authorize_payments=True)
        return self.m.handle(req)

    def test_large_simple_settings_survive_save_and_plan(self):
        opts = dict(interval=1441, max=2**40, margin=101, channelLimit=2**39, maxPpm=2**38,
                    verifySeconds=61, seconds=1000, rounds=30, memory=4320)
        self.arm(**opts)
        profile = self.m.handle(dict(action="view"))["rebalanceProfile"]["profile"]
        self.assertEqual(profile, dict(self.simple_profile(), **opts))
        self.s.channels = {"a": channel("a",90), "b": channel("b",10)}
        self.s.edges = [edge()]
        args = dict(kind="balance",low=25,high=75,target=50,maxfee=opts["max"],
                    channel_limit=opts["channelLimit"],max_ppm=opts["maxPpm"],
                    verify_seconds=61,seconds=1000,rounds=30,memory=4320)
        plan = self.m.handle(dict(action="review",args=args))["plan"]
        for key in ("maxfee","channel_limit","max_ppm","verify_seconds","seconds","rounds","memory"):
            self.assertEqual(plan[key],args[key])
        self.assertFalse(self.sent)

    def test_auto_rebalance_profile_is_node_scoped_and_never_dispatches(self):
        profile = self.simple_profile()
        req = dict(action="save_rebalance_profile", node="Z", revision=0, profile=profile)
        view = lambda: self.m.handle(dict(action="view"))["rebalanceProfile"]
        self.assertIsNone(view()["profile"])
        with self.assertRaises(ValueError):
            self.m.handle(req)
        saved = self.arm()
        self.assertEqual(view()["revision"], 1)
        self.assertEqual(view()["profile"], profile)
        for change in [dict(sequential=1), dict(interval=0), dict(interval=2**53), dict(enabled=1), dict(low=50),
                       dict(seconds=2**53), dict(max=-1), dict(ids=[])]:
            with self.assertRaises(ValueError):
                self.m.handle(dict(req, revision=1, authorize_payments=True, profile=dict(profile, **change)))
        self.assertEqual(view(), saved)
        self.s.owner = "other"
        self.assertIsNone(view()["profile"])
        self.assertFalse(self.sent)

    def test_old_profile_does_not_authorize_spending(self):
        import json, sqlite3
        from manager import monitor_rebalance
        self.arm()
        v=self.simple_profile()
        del v["interval"]
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            db.execute("UPDATE rebalance_profiles SET profile=?,checked=0", (json.dumps(v),))
        monitor_rebalance(self.m.home,"Z",lambda:self.fail("legacy activation"))
        self.assertFalse(self.m.handle(dict(action="view"))["rebalanceProfile"]["profile"]["enabled"])

    def test_sequential_waits_full_interval_after_settlement(self):
        from manager import monitor_rebalance
        due = self.arm()["next"]
        self.simulated_transfer(["complete"], setup_only=True)
        rpc = self.m.rpc
        with patch("manager.time.time", return_value=due) as clock:
            def delayed(method, **kwargs):
                if method == "waitsendpay":
                    clock.return_value = due + 40
                return rpc(method, **kwargs)
            self.m.rpc = delayed
            result = monitor_rebalance(self.m.home, "Z", lambda: self.m)
            self.assertEqual(result["status"], "settled")
            saved = self.m.handle(dict(action="view"))["rebalanceProfile"]
            self.assertEqual(saved["next"], due + 40 + 900)

    def test_schedule_legacy_defaults_sequential(self):
        import json, sqlite3
        due = self.arm()["next"]
        profile = self.simple_profile()
        del profile["sequential"]
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            db.execute("UPDATE rebalance_profiles SET profile=?", (json.dumps(profile),))
        saved = self.m.handle(dict(action="view"))["rebalanceProfile"]
        self.assertTrue(saved["profile"]["sequential"])
        self.assertEqual(saved["next"], due)

    def check_timing(self, sequential):
        from manager import monitor_rebalance
        due = self.arm(interval=1, sequential=sequential)["next"]
        self.simulated_transfer(["pending"], setup_only=True)
        tick = lambda: monitor_rebalance(self.m.home, "Z", lambda: self.m)
        view = lambda: self.m.handle(dict(action="view"))["rebalanceProfile"]
        with patch("manager.time.time", return_value=due+5):
            tick()
            saved = view()
            self.assertTrue(saved["running"])
            self.assertEqual(saved["next"], None if sequential else due+60)
        with patch("manager.time.time", return_value=due+80):
            tick()
            self.outcome = "complete"
            tick()
            saved = view()
            self.assertFalse(saved.get("running"))
            self.assertEqual(saved["next"], due+(140 if sequential else 120))
        with patch("manager.time.time", return_value=saved["next"]-1):
            self.assertIsNone(tick())
        self.assertEqual(len(self.calls), 1)

    def test_sequential_waits_for_reconciliation(self):
        self.check_timing(True)

    def test_fixed_skips_missed_slots(self):
        self.check_timing(False)

    def test_schedule_limits_retries_and_history(self):
        from manager import monitor_rebalance
        due = self.arm()["next"]
        self.simulated_transfer(["failed","complete","complete"], setup_only=True)
        tick=lambda:monitor_rebalance(self.m.home,"Z",lambda:self.m)
        with patch("manager.time.time",return_value=due-1):
            self.assertIsNone(tick())
        with patch("manager.time.time",return_value=due):
            result=tick()
            self.assertEqual(result["status"],"settled")
            self.assertIsNone(tick())
        self.assertEqual(len(self.calls),3)
        logs=lambda outcome:self.m.handle(dict(action="rebalance_logs",outcome=outcome))["total"]
        self.assertEqual([logs(k) for k in ("settled","failed","unresolved")],[2,1,0])
        self.assertEqual(result["fee"],40)

    def test_schedule_unknown_then_verified_and_stop(self):
        from manager import monitor_rebalance
        due = self.arm(interval=1)["next"]
        self.simulated_transfer(["pending"],setup_only=True)
        with patch("manager.time.time",return_value=due):
            monitor_rebalance(self.m.home,"Z",lambda:self.m)
        logs=lambda outcome:self.m.handle(dict(action="rebalance_logs",outcome=outcome))["total"]
        self.assertEqual(logs("unresolved"),1)
        self.m.handle(dict(action="stop_rebalance",node="Z"))
        self.outcome="complete"
        monitor_rebalance(self.m.home,"Z",lambda:self.m)
        self.assertEqual([logs("unresolved"),logs("settled")],[0,1])
        with patch("manager.time.time", return_value=due+5):
            stats = self.m.handle(dict(action="rebalance_logs", outcome="statistics", period="24h"))
            self.assertEqual((stats["settled"], stats["restored"], stats["untracked"]), (1, 2, 0))
        self.assertEqual(len(self.calls),1)

    def test_schedule_can_stop_before_send(self):
        from manager import monitor_rebalance,Manager
        due=self.arm()["next"]
        self.simulated_transfer([],setup_only=True)
        rpc=self.m.rpc
        def stop(method,**kw):
            if method=="invoice":
                Manager(self.m.home,rpc,self.m.identity,[],"").handle(dict(action="stop_rebalance",node="Z"))
            return rpc(method,**kw)
        self.m.rpc=stop
        with patch("manager.time.time",return_value=due):
            monitor_rebalance(self.m.home,"Z",lambda:self.m)
        self.assertEqual(self.calls,[])

    def test_scheduled_statistics(self):
        from manager import attempt_statistics, log_attempt, LOG_WINDOW
        import sqlite3, time
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        stats = lambda: attempt_statistics(db, "Z")
        self.assertEqual(stats(), dict(settled=0, failed=0, unresolved=0, moved=0, fees=0,
                                       channels=0, restored=0, untracked=0, planned=0, delivered=0))
        def add(label, result, owner="Z", age=0):
            attempt = dict(result=result, label=label, route=[dict(channel=c) for c in ("a", "via", "b")], amount=25000000, fee=1234,
                           cycle=1, pair=0, at=time.time()-age)
            log_attempt(db, dict(schedule_revision=1, id="run", attempts=[attempt], node=owner,
                                 method="sendpay", phase="submitted"))
        add("other", "settled", owner="Y")
        add("old", "prepared", age=LOG_WINDOW+60)
        add("pending", "prepared")
        add("paid", "settled", age=86401)
        for i in range(32):
            add(str(i), "failed")
        self.assertEqual(stats(), dict(settled=1, failed=32, unresolved=1, moved=25000000, fees=1234,
                                       channels=2, restored=0, untracked=1, planned=0, delivered=0))
        add("pending", "settled")
        self.assertEqual(stats(), dict(settled=2, failed=32, unresolved=0, moved=50000000, fees=2468,
                                       channels=2, restored=0, untracked=2, planned=0, delivered=0))
        with patch("manager.time.time", return_value=time.time()+LOG_WINDOW+1):
            self.assertFalse(any(stats().values()))


    def test_restored_band_and_calendar_windows(self):
        from manager import restored_endpoints, attempt_statistics, log_attempt
        import sqlite3
        channels = dict(a=dict(capacity=1000, owned=851), b=dict(capacity=1000, owned=150))
        move = dict(source="a", dest="b", route=[dict(channel="a"), dict(channel="b")],
                    amount=100, fee=1, cycle=1, pair=0, result="settled")
        band = dict(low=25, high=75)
        move["restored"] = restored_endpoints(channels, move, band)
        self.assertEqual(move["restored"], ["a", "b"])
        channels["a"]["owned"] = 750
        self.assertEqual(restored_endpoints(channels, move, band), ["b"])
        with sqlite3.connect(":memory:") as db, patch("manager.time.time", return_value=1000000):
            for at in (799999, 800000, 800100, 882800, 990000):
                log_attempt(db, dict(node="Z", id="run", schedule_revision=1,
                                     attempts=[dict(move, label=str(at), at=at)]))
            day = dict(period="day", start=800000, end=882800)
            selected = attempt_statistics(db, "Z", day)
            self.assertEqual((selected["settled"], selected["restored"], selected["fees"]), (2, 2, 2))
            self.assertEqual(attempt_statistics(db, "Z", dict(period="24h"))["settled"], 1)
            self.assertEqual(attempt_statistics(db, "Z")["settled"], 5)
            with self.assertRaises(ValueError):
                attempt_statistics(db, "Z", dict(day, end=700000))

    def test_planned_volume_counts_finished_scheduled_runs_once(self):
        from manager import attempt_statistics, LOG_WINDOW
        import sqlite3, time, json
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE jobs(body TEXT)")
            def run(planned, moved, **extra):
                job = dict(node="Z", schedule_revision=1, started=time.time(), status="partial",
                           plan=dict(total_sat=planned), moved=moved)
                job.update(extra)
                db.execute("INSERT INTO jobs VALUES (?)", (json.dumps(job),))
            run(100, 50000)
            run(300, 300000, status="settled")
            run(100, 0, status="failed")
            run(500, 30000, status="pending")
            run(500, 30000, node="other")
            run(500, 30000, schedule_revision=None)
            run(500, 30000, started=time.time()-LOG_WINDOW-10)
            totals = attempt_statistics(db, "Z")
            self.assertEqual((totals["planned"], totals["delivered"]), (500000, 350000))

    def test_attempt_pages_and_expiry(self):
        from manager import attempt_page,log_attempt
        import sqlite3,time
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        for i in range(63):
            m=dict(result="failed",label=str(i),route=[dict(channel="a")],amount=i,cycle=1,pair=0,
                   at=time.time()-(8*86400 if i==0 else 0))
            log_attempt(db,dict(schedule_revision=1,id="run",attempts=[m],node="Z"))
        page=lambda n:attempt_page(db,"Z",dict(outcome="failed",page=n))["rows"]
        self.assertEqual([len(page(i)) for i in (1,2,3)],[30,30,2])
        self.assertEqual(page(1)[0]["amount"],62)
        self.assertEqual(page(3)[-1]["amount"],1)

    def test_auto_estimates_frozen_and_read_only(self):
        self.s.channels = {"a": channel("a", 90), "b": channel("b", 10)}
        self.s.edges = [edge()]
        self.s.edges[0]["base_fee_millisatoshi"] = 11
        self.args = dict(kind="shift", source="a", dest="b", sat=50000, auto=True)

        def preview(**kwargs):
            return self.m.handle(dict(action="estimate", args=dict(self.args, **kwargs)))

        with (self.m.home / "writer.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            q = preview()
        self.assertEqual((q["fee"], q["maxfee"]), (21, 27))
        self.assertEqual(preview(margin=0)["maxfee"], 21)
        self.assertEqual(preview(margin=50)["maxfee"], 32)
        with self.assertRaises(ValueError):
            preview(margin=-1)
        with self.assertRaises(ValueError):
            preview(kind="open")
        with self.assertRaisesRegex(ValueError, "maximum fee"):
            preview(auto=False, maxfee=20)
        # A first estimate leaves even the journal schema untouched.
        self.assertFalse((self.m.home / "control.sqlite").exists())
        k = self.review()
        self.s.edges[0]["base_fee_millisatoshi"] = 0
        self.s.channels["b"]["back"]["base"] = 0
        self.assertEqual(preview()["maxfee"], 0)
        with self.assertRaisesRegex(ValueError, "Terms changed"):
            self.m.handle(dict(action="execute", id=k))

    def mode_off(self):
        token = self.m.handle(dict(action="safety", enabled=False))["id"]
        self.assertFalse(self.m.handle(dict(action="safety", enabled=False, id=token))["safe"])
        return token

    def test_safety_confirmation_and_stale_review(self):
        self.assertTrue(self.m.handle(dict(action="view"))["safe"])
        review = self.review()
        for bad in [dict(enabled=0), dict(enabled=False, id="wrong")]:
            with self.assertRaises(ValueError):
                self.m.handle(dict(action="safety", **bad))
        token = self.mode_off()
        with self.assertRaises(ValueError):
            self.m.handle(dict(action="execute", id=review))
        self.assertFalse(self.m.handle(dict(action="view"))["safe"])
        self.m.handle(dict(action="safety", enabled=True))
        with self.assertRaises(ValueError):
            self.m.handle(dict(action="safety", enabled=False, id=token))
        self.assertTrue(self.m.handle(dict(action="view"))["safe"])
        self.assertFalse(self.sent)

    def test_disable_confirmation_bound_to_node_and_time(self):
        with patch("manager.time.time", return_value=10):
            token = self.m.handle(dict(action="safety", enabled=False))["id"]
        confirm = dict(action="safety", enabled=False, id=token)
        with patch("manager.time.time", return_value=191), self.assertRaises(ValueError):
            self.m.handle(confirm)
        self.s.owner = "other"
        with patch("manager.time.time", return_value=11), self.assertRaises(ValueError):
            self.m.handle(confirm)
        self.assertTrue(self.m.handle(dict(action="view"))["safe"])

    def test_off_permits_settings_review_but_not_pending_routing(self):
        self.m.handle(dict(action="execute", id=self.review()))
        self.evidence()
        self.s.channels["channel"].update(state="CHANNELD_AWAITING_LOCKIN", usable=False, spend=100000000)
        self.s.channels["b"] = dict(channel("b", 10), state="CHANNELD_NORMAL", output="other:0")
        self.s.edges = [edge()]
        self.mode_off()
        self.m.settings = SimpleNamespace(change=lambda *a, **kw: kw["safe"])
        for action in ("restart", "setting"):
            self.assertFalse(self.m.handle(dict(action=action)))
        with self.assertRaisesRegex(ValueError, "normal"):
            self.m.handle(
                dict(
                    action="review",
                    args=dict(kind="shift", source="channel", dest="b", sat=10000, maxfee=500),
                )
            )

    def test_verified_peer_splice_does_not_unlock_its_own_channel(self):
        self.m.handle(dict(action="execute", id=self.review()))
        self.evidence()
        c = self.s.channels["channel"]
        state = "CHANNELD_AWAITING_SPLICE"
        event = dict(old_state="CHANNELD_NORMAL", new_state=state, cause="remote")
        raw = dict(state=state, state_changes=[event], inflight=[dict(splice_amount=0)])
        self.assertTrue(peer_only_splice(raw))
        c.update(state=state, confirmed=True, inflight=True, peer_only_splice=peer_only_splice(raw))
        view = lambda: self.m.handle(dict(action="view"))
        self.assertTrue(view()["pending"])
        self.mode_off()
        current = view()
        self.assertFalse(current["pending"])
        self.assertEqual((current["activating"], current["remoteSplices"]), (1, 1))
        with self.assertRaisesRegex(ValueError, "awaiting"):
            self.review()
        self.s.peers["B"] = dict(online=True, alias="b")
        self.s.wallet = {"tx:1": dict(self.s.wallet["in:0"], amount_msat=499850000)}
        self.args["legs"] = [dict(peer="B", sat=100000)]
        review = self.review()
        for bad in ([], [{}], [dict(splice_amount=False)], [dict(splice_amount=1)], raw["inflight"] * 2):
            self.assertFalse(peer_only_splice(dict(raw, inflight=bad)))
        for events in ([], [dict(event, cause="user")], [event, {}], [dict(event, old_state="UNKNOWN")]):
            c["peer_only_splice"] = peer_only_splice(dict(raw, state_changes=events))
            self.assertTrue(view()["pending"])
        with self.assertRaisesRegex(ValueError, "unresolved"):
            self.m.handle(dict(action="execute", id=review))
        c["peer_only_splice"] = True
        self.s.txs["tx"]["blockheight"] = 0
        self.assertTrue(view()["pending"])
        self.s.txs["tx"]["blockheight"] = 5
        c.update(state="CHANNELD_NORMAL", inflight=False, peer_only_splice=False)
        self.assertEqual(view()["activating"], 0)
        self.assertFalse(view()["pending"])
        self.assertEqual(len(self.sent), 1)

    def test_confirmed_activation_is_independent_only_while_verified(self):
        cmd = dict(action="execute", id=self.review())
        self.m.handle(cmd)
        self.mode_off()
        view = lambda: self.m.handle(dict(action="view"))
        self.assertTrue(view()["pending"])
        self.evidence()
        c = self.s.channels["channel"]
        c.update(
            state="CHANNELD_AWAITING_LOCKIN",
            online=True,
            confirmed=True,
            usable=False,
            policy={"base": 1},
            scid="tx",
        )
        self.s.info["blockheight"] = 5
        self.s.caps["fees"] = True
        fee = dict(action="review", args=dict(kind="fees", ids=["channel"], base=2, ppm=2))
        self.assertFalse(view()["pending"])
        self.assertEqual(view()["activating"], 1)
        with self.assertRaisesRegex(ValueError, "awaiting"):
            self.review()
        with self.assertRaises(ValueError):
            self.m.handle(cmd)
        k = self.m.handle(fee)["id"]
        self.s.txs["tx"]["blockheight"] = 0
        with self.assertRaisesRegex(ValueError, "unresolved"):
            self.m.handle(dict(action="execute", id=k))
        self.s.txs["tx"]["blockheight"] = 5
        c["inflight"] = True
        self.assertTrue(view()["pending"])
        c["inflight"] = False
        c["state"] = "ONCHAIN"
        self.assertTrue(view()["pending"])
        c["state"] = "CHANNELD_AWAITING_LOCKIN"
        self.s.excluded.add("A")
        with self.assertRaises(ValueError):
            self.m.handle(fee)
        self.s.excluded.clear()
        self.m.handle(dict(action="safety", enabled=True))
        self.assertTrue(view()["pending"])
        self.mode_off()
        self.s.coins.pop("tx:1")
        self.assertTrue(view()["pending"])
        self.assertEqual(len(self.sent), 1)

    def test_independent_actions_never_hide_unknown_funding(self):
        self.m.handle(dict(action="execute", id=self.review()))
        self.evidence()
        self.s.channels["channel"]["state"] = "CHANNELD_AWAITING_LOCKIN"
        self.mode_off()
        self.assertFalse(self.m.handle(dict(action="view"))["pending"])
        self.s.peers["B"] = dict(online=True, alias="b")
        self.s.connected.add("B")
        self.s.wallet = {"tx:1": dict(self.s.wallet["in:0"], amount_msat=499850000)}
        self.args = dict(kind="open", legs=[dict(peer="B", sat=100000)])
        self.m.rpc = (
            lambda method, **kw: dict(peers=[dict(id="B", connected=True)])
            if method == "listpeers"
            else self.rpc(method, **kw)
        )
        self.m.handle(dict(action="execute", id=self.review()))
        self.assertTrue(self.m.handle(dict(action="view"))["pending"])
        with self.assertRaisesRegex(ValueError, "unresolved"):
            self.review()
        self.assertEqual(len(self.sent), 2)

    def test_unrelated_change_or_peer(self):
        p = funding(self.s, self.args["legs"])
        self.evidence()
        self.assertIsNone(receipt(self.s, p, "other"))
        self.s.channels["channel"]["peer"] = "B"
        self.assertIsNone(receipt(self.s, p, None))
        self.s.channels["channel"]["peer"] = "A"
        del self.s.coins["tx:1"]
        self.assertIsNone(receipt(self.s, p, None))

    def test_reserved_and_expiry(self):
        with patch("manager.time.time", return_value=10):
            k = self.review()
        with self.assertRaisesRegex(ValueError, "expired"):
            self.m.handle(dict(action="execute", id=k))
        self.s.wallet["in:0"]["reserved"] = True
        with self.assertRaisesRegex(ValueError, "Insufficient"):
            self.review()

    def test_lock(self):
        with (self.m.home / "writer.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError, "running"):
                self.review()

    def test_failed_connection_no_funding(self):
        self.s.connected.clear()
        self.s.peers["A"].update(online=False, addresses=["test"])
        self.m.rpc = lambda method, **args: (_ for _ in ()).throw(ValueError("Timed out"))
        r = self.m.handle(dict(action="execute", id=self.review()))
        self.assertEqual(r["status"], "failed")
        self.assertIn("No funding submitted", r["message"])
        self.assertFalse(self.m.handle(dict(action="view"))["pending"])

    def test_feature_mismatch(self):
        self.s.info = dict(our_features=dict(init=hex(1 << 512)))
        with self.assertRaisesRegex(ValueError, "XBT"):
            connect(self.s, self.rpc, "A")

    def test_failed_payment_requires_corresponding_evidence(self):
        m = circular("Z", {"a": channel("a", 90), "b": channel("b", 24)}, [edge()], "a", "b", 100000, set())
        j = dict(current=0, label="test", hash="abc", plan=dict(moves=[m]), details=[])
        row = dict(status="failed", payment_hash="other")
        self.m.rpc = lambda method, **args: dict(
            payments=[row], invoices=[dict(status="unpaid", payment_hash="abc")]
        )
        self.assertFalse(self.m.check_payment(j))
        row["payment_hash"] = "abc"
        self.assertTrue(self.m.check_payment(j))
        self.assertIn("no fee paid", j["details"][0])

    def test_crash_before_dispatch_releases_without_retry(self):
        def crash(method, params, begin):
            raise SystemExit

        self.m.guarded = crash
        k = self.review()
        with self.assertRaises(SystemExit):
            self.m.handle(dict(action="execute", id=k))
        result = self.m.handle(dict(action="view"))
        self.assertFalse(result["pending"])
        self.assertEqual(result["history"][0]["status"], "blocked")
        self.assertFalse(self.sent)

    def test_crash_inside_dispatch_requires_receipt(self):
        def crash(method, params, begin):
            begin()
            raise SystemExit

        self.m.guarded = crash
        k = self.review()
        with self.assertRaises(SystemExit):
            self.m.handle(dict(action="execute", id=k))
        self.assertTrue(self.m.handle(dict(action="view"))["pending"])
        with self.assertRaisesRegex(ValueError, "unresolved"):
            self.review()
        self.evidence()
        result = self.m.handle(dict(action="view"))
        self.assertFalse(result["pending"])
        self.assertEqual(result["history"][0]["status"], "settled")

    def test_wait_timeout_then_verified_failure(self):
        r = self.simulated_transfer(["timeout", "failed", "complete", "complete"])
        self.assertEqual((r["status"], len(self.calls), r["fee"]), ("settled", 3, 40))

    def test_wait_expired_no_duplicate_send(self):
        r = self.simulated_transfer(["timeout", "timeout"], verify_seconds=13)
        self.assertEqual((r["status"], len(self.calls)), ("pending", 1))

    def test_channel_cap_on_split_retry(self):
        r = self.simulated_transfer(["failed", "complete"], channel_limit=39, auto=True)
        self.assertEqual((r["status"], len(self.calls), r["fee"]), ("partial", 2, 20))

    def test_payment_settings_validation(self):
        for args in [dict(verify_seconds=0), dict(verify_seconds=2**53), dict(max_ppm=-1),
                     dict(channel_limit=False), dict(channel_limit=0), dict(max_ppm=0)]:
            with self.assertRaises(ValueError):
                self.simulated_transfer([], **args)

    def simulated_transfer(self, outcomes, **params):
        self.s.channels = {"a": channel("a", 90), "b": channel("b", 10)}
        self.s.edges = [edge()]
        self.args = dict(kind="shift", source="a", dest="b", sat=60000, maxfee=1000)
        self.args.update(params)
        self.calls = []
        replies = iter(outcomes)

        def rpc(method, **kw):
            if method == "invoice":
                return dict(payment_hash=kw["label"], payment_secret="s", bolt11="b")
            if method == "sendpay":
                self.calls.append(kw)
                return {}
            if method == "waitsendpay":
                self.outcome = next(replies)
                if self.outcome == "timeout":
                    self.outcome = "pending"
                    exc = ValueError("waitsendpay timeout")
                    exc.code = 200
                    raise exc
                return {}
            if method in ("listsendpays", "listinvoices"):
                last = self.calls[-1]
                received = last["route"][-1]["amount_msat"]
                status = self.outcome
                return dict(
                    payments=[
                        dict(
                            payment_hash=last["payment_hash"],
                            status=status,
                            destination="Z",
                            amount_msat=received,
                            amount_sent_msat=last["route"][0]["amount_msat"],
                        )
                    ],
                    invoices=[
                        dict(
                            status="paid" if status == "complete" else "unpaid",
                            payment_hash=last["payment_hash"],
                            amount_received_msat=received,
                        )
                    ],
                )
            self.fail(method)

        self.m.rpc = rpc
        if params.get("setup_only"):
            return
        self.reviewed = self.review()
        return self.m.handle(dict(action="execute", id=self.reviewed))

    def test_confirmed_hop_failure_reduces_actual_dispatch(self):
        from manager import attribute
        def attributed(attempt, row):
            attribute(attempt, dict(row, erring_index=1, erring_channel="ab", erring_direction=0,
                                    failcodename="WIRE_TEMPORARY_CHANNEL_FAILURE"))
        with patch("manager.attribute", side_effect=attributed):
            r = self.simulated_transfer(["failed","complete"], rounds=2, memory=0)
        self.assertEqual((r["moved"],r["fee"]),(14999000,20))
        self.assertLessEqual(self.calls[1]["route"][1]["amount_msat"],self.calls[0]["route"][1]["amount_msat"]//4)

    def test_split_remainder_and_hashes(self):
        r = self.simulated_transfer(["failed", "complete", "complete"])
        self.assertEqual((r["status"], r["moved"], r["done"], r["fee"]), ("settled", 60000000, 1, 40))
        self.assertEqual([x["route"][-1]["amount_msat"] for x in self.calls], [60000000, 30000000, 30000000])
        self.assertEqual(len(set(x["payment_hash"] for x in self.calls)), 3)
        with self.assertRaises(ValueError):
            self.m.handle(dict(action="execute", id=self.reviewed))

    def test_settled_parts_never_replay_after_unknown(self):
        r = self.simulated_transfer(["failed", "complete", "pending"])
        self.assertEqual((r["status"], r["moved"], r["fee"]), ("pending", 30000000, 20))
        with self.assertRaisesRegex(ValueError, "unresolved"):
            self.review()
        self.outcome = "complete"
        r = self.m.handle(dict(action="view"))["history"][0]
        self.assertEqual((r["status"], r["moved"], r["fee"], len(self.calls)), ("settled", 60000000, 40, 3))

    def test_split_cumulative_fee_cap(self):
        r = self.simulated_transfer(["failed", "complete"], maxfee=39)
        self.assertEqual((r["status"], r["fee"], len(self.calls)), ("partial", 20, 2))

    def test_review_can_quote_several_parts_after_failure(self):
        self.simulated_transfer(["failed"], rounds=1)
        p = self.m.handle(dict(action="review", args=dict(self.args, rounds=5)))["plan"]
        self.assertEqual(p["total_sat"], 60000)
        self.assertEqual([x["amount"] for x in p["moves"][0]["parts"]], [30000000, 30000000])
        self.assertEqual(p["fee"], 40)

    def test_rounds_minimum_and_ttl(self):
        now = 100000
        with patch("manager.time.time", return_value=now):
            r = self.simulated_transfer(["failed"], rounds=1)
            self.assertEqual((r["status"], r["fee"], len(self.calls)), ("failed", 0, 1))
            self.assertEqual(self.m.handle(dict(action="review", args=self.args))["plan"]["total_sat"], 30000)
            self.assertEqual(
                self.m.handle(dict(action="review", args=dict(self.args, memory=0)))["plan"]["total_sat"],
                60000,
            )
        with patch("manager.time.time", return_value=now + 1801):
            self.assertEqual(self.m.handle(dict(action="review", args=self.args))["plan"]["total_sat"], 60000)
        for k, v in [("rounds", 0), ("rounds", 2**53), ("minimum", -1), ("memory", 2**53)]:
            with self.assertRaises(ValueError):
                self.m.handle(dict(action="review", args={**self.args, k: v}))

    def test_selected_endpoints_only(self):
        from manager import plan

        self.s.channels = {k: channel(k, p) for k, p in zip("abc", [90, 10, 100])}
        self.s.edges = [edge(), edge("C", "B", "cb")]
        args = dict(kind="balance", ids=["a", "b"], low=25, high=75, target=50, maxfee=100)
        self.assertEqual([(x["source"], x["dest"]) for x in plan(self.s, args)["moves"]], [("a", "b")])
        with self.assertRaises(ValueError):
            plan(self.s, dict(args, ids=["a"]))

    def test_temporary_sync_before_second_send(self):
        from manager import Syncing

        sends = []
        paused = []

        def guard(method, kw, begin):
            if method == "sendpay":
                if len(sends) == 1 and not paused:
                    paused.append(kw["payment_hash"])
                    raise Syncing("lagging")
                sends.append(kw["payment_hash"])
            begin()
            return self.m.rpc(method, **kw)

        self.m.guarded = guard
        self.m.sync = lambda info: True
        with patch("manager.time.sleep"):
            result = self.simulated_transfer(["failed", "complete", "complete"])
        self.assertEqual(
            (result["status"], len(set(sends)), len(sends), result["fee"]), ("settled", 3, 3, 40)
        )
        self.assertEqual(paused, [sends[1]])

    def test_sync_must_revalidate_inputs(self):
        from manager import Syncing

        self.m.sync = lambda info: True

        def guard(method, kw, begin):
            self.s.wallet["in:0"]["reserved"] = True
            raise Syncing("lagging")

        self.m.guarded = guard
        with patch("manager.time.sleep"):
            result = self.m.handle(dict(action="execute", id=self.review()))
        self.assertEqual(result["status"], "blocked")
        self.assertIn("Revalidation", result["message"])
        self.assertFalse(self.sent)

    def test_sync_wait_bounded(self):
        from manager import Syncing

        self.m.sync = lambda info: True

        def guard(*args):
            raise Syncing("delay")

        self.m.guarded = guard
        with patch("manager.time.sleep") as sleep:
            result = self.m.handle(dict(action="execute", id=self.review()))
        self.assertEqual((result["status"], sleep.call_count), ("blocked", 20))
        self.assertFalse(self.sent)

    def test_mixed_review_exact_subset(self):
        self.s.channels = {k: channel(k, p) for k, p in zip("abcd", (90, 10, 20, 50))}
        self.s.channels["c"].update(online=False, usable=False)
        self.s.excluded.add("D")
        self.s.caps["fees"] = True
        self.s.edges = [edge()]
        for args in (
            dict(kind="fees", base=1, ppm=2),
            dict(kind="balance", low=25, high=75, target=50, maxfee=100),
        ):
            q = self.m.handle(dict(action="review", args=dict(args, ids=list("abcd"))))
            p = q["plan"]
            self.assertEqual(p.get("eligible", p.get("ids")), ["a", "b"])
            self.assertEqual([x["id"] for x in p["omitted"]], ["c", "d"])
            self.s.channels["c"].update(online=True, usable=True)
            with self.assertRaisesRegex(ValueError, "Terms changed"):
                self.m.handle(dict(action="execute", id=q["id"]))
            self.s.channels["c"].update(online=False, usable=False)

    def test_one_reconnect_one_dispatch_and_readonly_progress(self):
        self.batch()
        self.s.peers["B"]["addresses"] = ["test"]
        attempts = []
        self.m.identity = lambda: {"id": "Z"}

        def rpc(method, **kw):
            if method == "connect":
                attempts.append(kw["id"])
                if len(attempts) == 1:
                    raise TimeoutError
                self.s.connected.add("B")
                return {}
            if method == "listpeers":
                return dict(peers=[dict(id=k, connected=True) for k in sorted(self.s.connected)])
            self.assertEqual(method, "multifundchannel")
            progress = self.m.handle(dict(action="progress", id=key))
            self.assertEqual(
                (progress["checked"], progress["connected"], progress["phase"]), (2, 2, "dispatching")
            )
            self.sent.append(kw)
            raise TimeoutError

        self.m.rpc = rpc
        key = self.review()
        self.assertEqual(self.m.handle(dict(action="execute", id=key))["status"], "pending")
        self.assertEqual((attempts, len(self.sent)), (["B", "B"], 1))
        with self.assertRaises(ValueError):
            self.m.handle(dict(action="execute", id=key))

    def test_attribution_is_direction_bound(self):
        from manager import attribute

        m = dict(route=[dict(id="A"), dict(id="B", channel="ab"), dict(id="Z")])
        error = dict(
            erring_channel="ab",
            erring_index=1,
            erring_direction=0,
            failcodename="WIRE_TEMPORARY_CHANNEL_FAILURE",
        )
        for changed in (dict(erring_index=2), dict(erring_direction=1), dict(erring_channel="ba")):
            attribute(m, dict(error, **changed))
            self.assertNotIn("edge", m)
        attribute(m, error)
        self.assertEqual(m["edge"], ("ab", "B"))

    def test_peer_splice_and_provisional_batch_accounting(self):
        from earnings import earnings
        from native import original_output

        self.evidence()
        s = self.s
        s.txs["new"] = dict(
            blockheight=7, inputs=[dict(txid="tx", index=0)], outputs=[dict(index=1, amount_msat=800000000)]
        )
        c = dict(opener="local", peer_id="A", total_msat=800000000, funding=dict(local_funds_msat=500000000))
        old = dict(
            primary_tag="channel_open",
            extra_tags=["opener"],
            peer_id="A",
            credit_msat=500000000,
            utxo="tx:0",
            output_msat=500000000,
            blockheight=5,
            timestamp=123,
        )
        close = dict(
            primary_tag="channel_close",
            extra_tags=["splice"],
            utxo="tx:0",
            spending_txid="new",
            output_msat=500000000,
            blockheight=7,
        )
        new = dict(old, utxo="new:1", output_msat=800000000, blockheight=7)
        s.moves = [new, old, close]

        def trace():
            return original_output(c, "new:1", s.moves, s.txs, s.coins, 7)

        self.assertEqual(trace(), ("tx:0", 500000000))
        for changes in (dict(extra_tags=[]), dict(blockheight=8), dict(utxo="tx:1")):
            s.moves = [old, new, dict(close, **changes)]
            self.assertIsNone(trace())
        s.moves = [old, new, close]
        s.txs["new"]["inputs"].append(dict(txid="in", index=0))
        self.assertIsNone(trace())
        s.opening_costs = {"tx": (150000, 500000000)}

        def rpc(*a, **kw):
            return dict(
                income_events=[
                    dict(tag="onchain_fee", txid="tx", debit_msat=500150000, credit_msat=0, timestamp=123)
                ],
                invoices=[],
                payments=[],
                forwards=[],
            )

        e = earnings(rpc, [], "Z", s)
        self.assertEqual((e["capital"], e["opening"], e["net"]), (500000000, 150000, -150000))

    def test_batch_timing_is_reviewed_and_bounded(self):
        from manager import plan

        self.batch()
        for key, bad in (
            ("window", 151),
            ("window", 9),
            ("connect_seconds", 21),
            ("connect_seconds", 0),
            ("window", True),
        ):
            with self.assertRaises(ValueError):
                plan(self.s, dict(self.args, **{key: bad}))
        self.args.update(window=145, connect_seconds=17)
        p = plan(self.s, self.args)
        self.assertEqual((p["connect_seconds"], p["window"]), (17, 145))

    def test_rebalance_timeout_bounds_and_no_send_after_deadline(self):
        for seconds in (0, 2**53, True):
            with self.assertRaises(ValueError):
                self.simulated_transfer([], seconds=seconds)
        clock = [0]

        def guard(method, kw, begin):
            begin()
            if method == "invoice":
                clock[0] += 601
            return self.m.rpc(method, **kw)

        self.m.guarded = guard
        with patch("manager.time.monotonic", side_effect=lambda: clock[0]):
            r = self.simulated_transfer([], seconds=600)
        self.assertEqual((r["status"], len(self.calls)), ("blocked", 0))

    def test_approved_long_rebalance(self):
        clock = [0]

        def guard(method, kw, begin):
            begin()
            if method == "invoice":
                clock[0] += 140
            return self.m.rpc(method, **kw)

        self.m.guarded = guard
        with patch("manager.time.monotonic", side_effect=lambda: clock[0]):
            r = self.simulated_transfer(["complete"], seconds=300)
        self.assertEqual((r["status"], r["remaining"], r["maxfee"] - r["fee"]), ("settled", 0, 980))

    def test_target_distinct_from_review(self):
        j = dict(
            kind="balance",
            status="partial",
            done=1,
            count=1,
            fee=4203,
            moved=100000000,
            plan=dict(total_sat=100000, maxfee=5000, shortfall=3000, surplus=0),
        )
        result = Manager.summary(j)
        self.assertEqual((result["status"], result["target"], result["remaining"]), ("settled", "Partial", 0))
        self.assertEqual(j["status"], "partial")
        self.assertEqual(Manager.summary(dict(j, status="pending"))["status"], "pending")

    def test_cooperative_closure_requires_wallet_evidence(self):
        from native import closure_state

        c = dict(state="ONCHAIN", to_us_msat=110000000, state_changes=[dict(new_state="CLOSINGD_COMPLETE")])
        move = dict(primary_tag="channel_close", utxo="old:0", spending_txid="new", blockheight=10)
        tx = dict(
            blockheight=10, inputs=[dict(txid="old", index=0)], outputs=[dict(index=0, amount_msat=109849000)]
        )
        coins = {"new:0": dict(amount_msat=109849000)}

        def check(wallet=coins, height=10):
            return closure_state(c, "old:0", [move], {"new": tx}, wallet, height)

        self.assertEqual(check(), "settled")
        self.assertEqual(check({}), "unresolved")
        self.assertEqual(check(height=9), "unresolved")
        c["state_changes"] = []
        self.assertEqual(check(), "unresolved")
        c["state"] = "CHANNELD_NORMAL"
        move["extra_tags"] = ["splice"]
        self.assertIsNone(check())

    def test_refusal_attributes_only_reported_leg(self):
        self.batch()
        self.s.connected.add("B")
        self.s.peers["B"]["online"] = True

        def rpc(method, **kwargs):
            if method == "listpeers":
                return dict(peers=[dict(id=k, connected=True) for k in ("A", "B")])
            if method == "listpeerchannels":
                return dict(channels=[])
            self.assertEqual(method, "multifundchannel")
            self.sent.append(kwargs)
            error = ValueError("below minimum")
            error.stage = "fundchannel_start"
            error.leg = 2
            raise error

        self.m.rpc = rpc
        r = self.m.handle(dict(action="execute", id=self.review()))
        self.assertEqual((r["status"], r["offered_count"], len(self.sent)), ("failed", 2, 1))
        self.assertIn("A · Unfunded", r["details"][0])
        self.assertIn("B · below minimum", r["details"][1])

    def test_refused_before_dispatch(self):
        from manager import NotSubmitted

        def block(method, args, begin):
            raise NotSubmitted("synchronizing")

        self.m.guarded = block
        self.s.caps["fees"] = True
        self.s.channels = {"a": channel("a", 90)}
        for args in [self.args, dict(kind="fees", ids=["a"], base=1, ppm=10)]:
            k = self.m.handle(dict(action="review", args=args))["id"]
            self.assertEqual(self.m.handle(dict(action="execute", id=k))["status"], "blocked")
            self.assertFalse(self.m.handle(dict(action="view"))["pending"])
            with self.assertRaises(ValueError):
                self.m.handle(dict(action="execute", id=k))
        self.assertFalse(self.sent)

    def test_batch_fee_block_after_one(self):
        from manager import NotSubmitted

        self.s.caps["fees"] = True
        self.s.channels = {k: channel(k, 50) for k in "ab"}
        self.s.info["warning_lightningd_sync"] = "lagging"

        def guard(method, args, begin):
            if args["id"] == "b":
                raise NotSubmitted("guard refused")
            begin()
            return {}

        self.m.guarded = guard
        self.m.rpc = lambda method, **kw: dict(
            channels=[
                dict(
                    channel_id="a", updates=dict(local=dict(fee_base_msat=1, fee_proportional_millionths=10))
                )
            ]
        )
        self.args = dict(kind="fees", ids=["a", "b"], base=1, ppm=10)
        r = self.m.handle(dict(action="execute", id=self.review()))
        self.assertEqual((r["status"], r["done"]), ("partial", 1))
        self.assertFalse(self.m.handle(dict(action="view"))["pending"])

    def test_send_guard_vs_lost_reply(self):
        from manager import NotSubmitted

        self.s.channels = {"a": channel("a", 90), "b": channel("b", 24)}
        self.s.edges = [edge()]
        self.args = dict(kind="shift", source="a", dest="b", sat=100, maxfee=100, max_ppm=200)

        def guard(method, args, begin):
            if method == "invoice":
                begin()
                return dict(payment_hash="abc", payment_secret="s", bolt11="b")
            if lost:
                begin()
                raise TimeoutError()
            raise NotSubmitted("sync")

        self.m.guarded = guard
        self.m.rpc = lambda method, **kw: dict(payments=[], invoices=[])
        for lost in [False, True]:
            r = self.m.handle(dict(action="execute", id=self.review()))
            self.assertEqual(r["status"], "pending" if lost else "blocked")
            self.assertEqual(self.m.handle(dict(action="view"))["pending"], lost)

    def test_fee_unknown_not_released(self):
        self.s.caps["fees"] = True
        self.s.channels = {"a": channel("a", 90)}
        self.args = dict(kind="fees", ids=["a"], base=1, ppm=10)

        def uncertain(method, args, begin):
            begin()
            raise ValueError("synchronizing")

        self.m.guarded = uncertain
        self.m.rpc = lambda method, **kw: dict(channels=[])
        self.assertEqual(self.m.handle(dict(action="execute", id=self.review()))["status"], "pending")
        self.assertTrue(self.m.handle(dict(action="view"))["pending"])


class SettingsTests(unittest.TestCase):
    def setUp(self):
        import sqlite3
        from pathlib import Path

        from settings import Settings

        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.folder = Path(d.name)
        opts = self.folder / "options.conf"
        opts.write_text("autoconnect-seeker-peers=150\n")
        self.db.execute("CREATE TABLE jobs (body TEXT)")
        self.s = SimpleNamespace(owner="Z", channels={}, wallet={})
        self.value = 10000

        def rpc(method, **kw):
            if method == "setconfig":
                self.assertTrue(kw["transient"])
                self.value = int(kw["val"])
                return {}
            return dict(
                configs={
                    "min-capacity-sat": dict(dynamic=True, value_int=self.value),
                    "autoconnect-seeker-peers": dict(value_int=10),
                },
                channels=[],
                payments=[],
            )

        self.settings = Settings(
            rpc, lambda *a: None, opts, Path(__file__).resolve().parents[1] / "options.json"
        )

    def change(self, safe=True, **args):
        return self.settings.change(args, self.s, self.db, safe=safe)

    def test_public_text_and_exact_amounts(self):
        cfg = {"alias": dict(value_str="Old"), "rgb": dict(value_str="abcdef"),
               "htlc-maximum-msat": dict(value_msat=2**64-1),
               "bitcoin-rpcpassword": dict(value_str="private-credential"),
               "ignore-fee-limits": dict(value_bool=False)}
        self.settings.rpc = lambda *a, **kw: dict(configs=cfg)
        self.settings.catalog["alias"]["default"] = "Old"
        self.settings.catalog["rgb"]["default"] = "abcdef"
        rows = {r["key"]: r for r in self.settings.view()}
        self.assertEqual(rows["alias"]["current"], "Old")
        self.assertEqual(rows["htlc-maximum-msat"]["current"], str(2**64-1))
        self.assertNotIn("private-credential", str(rows))
        self.assertTrue(rows["bitcoin-rpcpassword"]["reason"])
        for k,v in (("alias","Ä"*16), ("rgb","AABB11"), ("htlc-maximum-msat","9007199254740993")):
            args=dict(action="setting",key=k,value=v)
            self.change(**args,id=self.change(**args)["id"])
        saved = self.settings.saved()
        self.assertEqual(saved["alias"], "Ä"*16)
        self.assertEqual(saved["rgb"], "aabb11")
        self.assertEqual(saved["htlc-maximum-msat"], 9007199254740993)
        args=dict(action="setting",key="alias",reset=True)
        self.change(**args,id=self.change(**args)["id"])
        self.assertNotIn("alias", self.settings.saved())
        args=dict(action="setting",key="ignore-fee-limits",value=True)
        with self.assertRaisesRegex(ValueError, "Safe Mode"):
            self.settings.change(dict(args,safe=False), self.s, self.db)
        review=self.change(**args,safe=False)
        self.assertTrue(review["terms"]["risky"])
        with self.assertRaisesRegex(ValueError, "Safe Mode"):
            self.change(**args,id=review["id"],confirm="ENABLE")
        with self.assertRaises(ValueError):
            self.change(**args,id=review["id"],safe=False)
        self.assertNotIn("ignore-fee-limits", self.settings.saved())
        self.change(**args,id=review["id"],confirm="ENABLE",safe=False)
        with self.assertRaisesRegex(ValueError, "advanced"):
            self.change(action="restart")

    def test_omissions_and_protected_options(self):
        rows={r["key"]:r for r in self.settings.view()}
        self.assertEqual(rows["log-prefix"]["current"], "")
        self.assertTrue(rows["force-feerates"]["locked"])
        self.assertEqual(rows["help"]["mode"], "Maintenance")
        self.assertEqual(rows["fetchinvoice-noconnect"]["mode"], "Plugin unavailable")
        self.assertEqual(rows["bkpr-currency"]["mode"], "Plugin unavailable")
        for key in ("recover", "dev-crash-after", "bitcoin-rpcpassword", "wallet", "funder-policy"):
            with self.assertRaises(ValueError):
                self.change(action="setting", key=key, value=True, safe=False)
        args=dict(action="setting", key="log-prefix", value="XBT-Node")
        self.change(**args, id=self.change(**args)["id"])
        self.assertEqual(self.settings.saved()["log-prefix"], "XBT-Node")
        args["reset"]=True
        self.change(**args, id=self.change(**args)["id"])
        self.assertNotIn("log-prefix",self.settings.saved())

    def test_plugin_lifecycle(self):
        cfg={"fetchinvoice-noconnect":{"set":False}, "funder-fuzz-percent":{"value_int":0}}
        commands=[dict(command="currencyrate currency"),dict(command="bkpr-listincome")]
        def rpc(method, **params):
            if method=="setconfig":
                self.assertEqual(params,dict(config="bkpr-currency",val="USD",transient=True))
                cfg["bkpr-currency"]=dict(value_str=params["val"], dynamic=True)
            return dict(configs=cfg,help=commands)
        self.settings.rpc=rpc
        rows={r["key"]:r for r in self.settings.view()}
        self.assertTrue(rows["funder-fuzz-percent"]["locked"])
        self.assertEqual(rows["fetchinvoice-noconnect"]["mode"], "Startup")
        args=dict(action="setting",key="bkpr-currency",value="usd")
        self.change(**args,id=self.change(**args)["id"])
        self.assertEqual(self.settings.saved()["bkpr-currency"], "USD")
        args=dict(action="setting",key="fetchinvoice-noconnect",value=True)
        token=self.change(**args)["id"]
        cfg.clear()
        with self.assertRaises(ValueError):
            self.change(**args,id=token)

    def test_reject_invalid_extended_settings(self):
        from settings import render
        for key,v in (("log-prefix","test\nplugin=x"), ("force-feerates","1/1000"),
                      ("force-feerates","253/"*6+"253"), ("force-feerates","100001"),
                      ("bkpr-currency","USD\n"), ("funder-fuzz-percent",101), ("alias","Ä"*17), ("alias","a\nplugin=/tmp/test"), ("alias","\x00"),
                      ("alias",""), ("alias"," foo"), ("rgb","nothex"), ("log-level","io"),
                      ("min-emergency-msat", 550001), ("htlc-maximum-msat",str(2**64)),
                      ("payment-fronting-node","fake"), ("accept-htlc-tlv-type","1,abc"),
                      ("xpay-user-layer","L\nlog-file=/tmp/test"), ("always-use-proxy",False)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                render({key:v})
        with self.assertRaises(ValueError):
            render({"htlc-minimum-msat":10, "htlc-maximum-msat":9})

    @patch("settings.subprocess.check_output", return_value=b"123")
    def test_host_option_review(self, show):
        import integration
        from unittest.mock import patch
        initial = self.settings.path.read_text() + integration.initial()
        state = dict(text=initial, pid=123, service="fixture.service", instance="fixture",
                     installed=["offers"], external=[])
        def reply(action, **args):
            if action == "read":
                return state
            self.assertEqual(args["instance"], "fixture")
            self.assertEqual(args["before"], integration.bundled.fingerprint(state["text"]))
            if action == "save":
                state["text"] = args["text"]
            return state
        with patch.object(integration.HostOptions, "request", side_effect=reply) as send:
            host = integration.HostOptions("/run/fixture.sock", "Z")
            self.settings.host = self.settings.path = host
            self.settings.plugin_site = host.site
            self.settings.active_plugins = lambda: set()
            self.settings.service, self.settings.pid = host.service, host.pid
            for args in [dict(action="setting", key="min-capacity-sat", value=14000),
                         dict(action="setting", key="autoconnect-seeker-peers", value=30),
                         dict(action="plugin", name="offers", enabled=True, fields={"fetchinvoice-noconnect":False})]:
                review = self.change(safe=False, **args)
                self.change(safe=False, **args, id=review["id"], confirm="ENABLE")
            self.assertEqual(self.settings.saved()["min-capacity-sat"], 14000)
            self.assertEqual(self.settings.saved()["autoconnect-seeker-peers"], 30)
            self.assertTrue(any(p["enabled"] and p["name"]=="offers" for p in self.settings.plugins()))
            with self.assertRaises(ValueError):
                self.change(action="restart")
            token = self.change(action="restart",safe=False)["id"]
            self.change(action="restart",safe=False,id=token,confirm="RESTART")
            self.assertEqual([x.args[0] for x in send.call_args_list], ["read","save","save","save","restart"])

    def test_persistence_reset_and_replay(self):
        for key, value in [("min-capacity-sat", 15000), ("autoconnect-seeker-peers", 40)]:
            args = dict(action="setting", key=key, value=value)
            tok = self.change(**args)["id"]
            self.change(**args, id=tok)
            self.assertEqual(self.settings.saved()[key], value)
            with self.assertRaises(ValueError):
                self.change(**args, id=tok)
            args["reset"] = True
            self.change(**args, id=self.change(**args)["id"])
            self.assertNotIn(key, self.settings.saved())
        self.assertEqual(self.value, 10000)

    def test_reject_unsafe_values(self):
        for k, v in [
            ("bitcoin-cli", 1),
            ("autoconnect-seeker-peers", "10\nplugin=bad"),
            ("autoconnect-seeker-peers", -1),
            ("min-capacity-sat", True),
        ]:
            with self.assertRaises(ValueError):
                self.change(action="setting", key=k, value=v)

    def test_restart_retained_closures(self):
        from settings import check_restart

        resolved = "ONCHAIN:All outputs resolved: waiting 93 more blocks before forgetting channel"
        rows = [dict(channel_id=k, state="ONCHAIN", status=[resolved]) for k in ("a", "b")]
        rows.append(dict(channel_id="c", state="CHANNELD_NORMAL"))
        self.s.channels = {
            r["channel_id"]: dict(state=r["state"], htlcs=0,
                                  closure="settled" if r["state"] == "ONCHAIN" else None)
            for r in rows
        }
        payments = []

        def check():
            check_restart(self.s, lambda method: dict(channels=rows, payments=payments))

        check()
        for obj, key, value in (
            (rows[0], "status", []),
            (rows[0], "status", ["ONCHAIN:Tracking mutual close transaction"]),
            (self.s.channels["a"], "closure", "unresolved"),
            (rows[0], "inflight", [1]),
            (rows[2], "htlcs", [1, 2]),
            (self.s.channels["c"], "htlcs", 1),
            (rows[2], "state", "CHANNELD_AWAITING_SPLICE"),
            (rows[1], "channel_id", "a"),
        ):
            with self.subTest(key=key, value=value), patch.dict(obj, {key: value}):
                with self.assertRaises(ValueError):
                    check()
        payments.append(dict(status="pending"))
        with self.assertRaisesRegex(ValueError, "payments"):
            check()

    @patch("settings.subprocess.run")
    @patch("settings.subprocess.check_output", return_value=b"123")
    def test_restart_explicit_scoped_once(self, show, run):
        self.settings.service, self.settings.pid = "lightningd.service", 123
        args = dict(action="restart")
        with self.assertRaises(ValueError):
            self.change(**args, id=self.change(**args)["id"])
        run.assert_not_called()
        tok = self.change(**args)["id"]
        self.change(**args, id=tok, confirm="RESTART")
        with self.assertRaises(ValueError):
            self.change(**args, id=tok, confirm="RESTART")
        run.assert_called_once_with(
            ["/usr/bin/systemctl", "--no-ask-password", "restart", "lightningd.service"], check=True, timeout=100
        )
        self.s.wallet = {"x": dict(reserved=True)}
        with self.assertRaises(ValueError):
            self.change(**args)

    @patch("settings.subprocess.run")
    @patch("settings.subprocess.check_output", return_value=b"123")
    def test_unsafe_restart_requires_same_service_and_review(self, show, run):
        self.s.wallet = {"x": dict(reserved=True)}
        self.settings.service, self.settings.pid = "lightningd.service", 123
        token = self.change(action="restart", safe=False)["id"]
        show.return_value = b"456"
        with self.assertRaisesRegex(ValueError, "does not own"):
            self.change(action="restart", safe=False, id=token, confirm="RESTART")
        run.assert_not_called()
        show.return_value = b"123"
        self.change(action="restart", safe=False, id=token, confirm="RESTART")
        run.assert_called_once()

    @patch("settings.subprocess.run")
    @patch("settings.subprocess.check_output", return_value=b"123")
    def test_close_in_progress_restart_warning(self, show, run):
        self.settings.service, self.settings.pid = "lightningd.service", 123
        self.s.channels = {"abc": dict(state="CLOSINGD_SIGEXCHANGE", alias="Peer", htlcs=0)}
        rpc = self.settings.rpc
        self.settings.rpc = lambda method, **kw: (
            dict(channels=[dict(channel_id="abc", state="CLOSINGD_SIGEXCHANGE")])
            if method == "listpeerchannels" else rpc(method, **kw))
        with self.assertRaisesRegex(ValueError, "CLOSINGD_SIGEXCHANGE"):
            self.change(action="restart")
        args = dict(action="restart", safe=False)
        review = self.change(**args)
        self.assertEqual(review["terms"]["channel_warnings"][0]["state"], "CLOSINGD_SIGEXCHANGE")
        with self.assertRaises(ValueError):
            self.change(**args, id=review["id"], confirm="wrong")
        token = self.change(**args)["id"]
        self.s.channels["abc"]["htlcs"] = 1
        with self.assertRaises(ValueError):
            self.change(**args, id=token, confirm="RESTART")
        run.assert_not_called()
        self.change(**args, id=self.change(**args)["id"], confirm="RESTART")
        run.assert_called_once()

    def test_income(self):
        from earnings import earnings

        moves = [
            dict(primary_tag="channel_open", utxo="a:0", credit_msat=100000),
            dict(primary_tag="channel_open", utxo="b:0", credit_msat=0),
            dict(primary_tag="channel_close", spending_txid="c"),
            dict(primary_tag="channel_open", extra_tags=["splice"], utxo="d:0"),
        ]
        income = [dict(tag="deposit", credit_msat=200000)] + [
            dict(tag="onchain_fee", debit_msat=i * 1000, credit_msat=0, txid=k, timestamp=i)
            for i, k in enumerate("acd", 1)
        ]

        def rpc(*a, **kw):
            return dict(
                chainmoves=moves,
                income_events=income,
                forwards=[dict(status="settled", fee_msat=700, received_time=5)],
                invoices=[dict(status="paid", payment_hash="h")],
                payments=[
                    dict(
                        status="complete",
                        payment_hash="h",
                        destination="Z",
                        amount_sent_msat=2001,
                        amount_msat=2000,
                        created_at=5,
                    )
                ],
            )

        e = earnings(rpc, [], "Z")
        self.assertEqual(
            (e["capital"], e["closing"], e["splice"], e["cost"], e["net"]), (100000, 2000, 3000, 6001, -5301)
        )
