"""Offline checks with fabricated channels, no node access."""

import fcntl
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from graph import circular, directory, distribute
from manager import Manager, connect, receipt
from native import Snapshot, funding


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
        self.m = Manager(d.name, self.rpc, lambda: None, set(), "unused")
        self.m.snapshot = lambda: self.s

    def rpc(self, method, **args):
        if method == "listpeers":
            return dict(peers=[dict(id="A", connected=True)])
        if method == "fundchannel":
            self.sent.append(args)
            raise TimeoutError()
        self.fail(method)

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

    def test_auto_estimates_frozen_and_read_only(self):
        self.s.channels = {"a": channel("a", 90), "b": channel("b", 10)}
        self.s.edges = [edge()]
        self.s.edges[0]["base_fee_millisatoshi"] = 11
        self.args = dict(kind="shift", source="a", dest="b", sat=50000, auto=True)

        def preview(**kwargs):
            return self.m.handle(dict(action="estimate", args=dict(self.args, **kwargs)))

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
        import sqlite3

        from contextlib import closing

        with closing(sqlite3.connect(self.m.home / "control.sqlite")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)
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

    def test_off_does_not_authorize_restart_or_pending_routing(self):
        self.m.handle(dict(action="execute", id=self.review()))
        self.evidence()
        self.s.channels["channel"].update(state="CHANNELD_AWAITING_LOCKIN", usable=False, spend=100000000)
        self.s.channels["b"] = dict(channel("b", 10), state="CHANNELD_NORMAL", output="other:0")
        self.s.edges = [edge()]
        self.mode_off()
        self.m.settings = SimpleNamespace(change=lambda *a: self.fail("settings bypass"))
        for action in ("restart", "setting"):
            with self.assertRaisesRegex(ValueError, "activation"):
                self.m.handle(dict(action=action))
        with self.assertRaisesRegex(ValueError, "normal"):
            self.m.handle(
                dict(
                    action="review",
                    args=dict(kind="shift", source="channel", dest="b", sat=10000, maxfee=500),
                )
            )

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
        self.reviewed = self.review()
        return self.m.handle(dict(action="execute", id=self.reviewed))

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
        for k, v in [("rounds", 0), ("rounds", 11), ("minimum", -1), ("memory", 1441)]:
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
        for seconds in (9, 901, True):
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
        self.args = dict(kind="shift", source="a", dest="b", sat=100, maxfee=100)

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

    def change(self, **args):
        return self.settings.change(args, self.s, self.db)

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
