"""Offline Lightning Fork boundary and shared dashboard tests."""

import json
from pathlib import Path
import tempfile
import time
import unittest

import lnd
from graph import circular

A, B, C = ["02" + x * 64 for x in "abc"]
TX = "1" * 64
POINT = TX + ":0"
P = dict(
    min_htlc="1",
    max_htlc_msat="500000000",
    fee_base_msat="1000",
    fee_rate_milli_msat="20",
    time_lock_delta=40,
    disabled=False,
)


class Fixture(lnd.Client):
    def __init__(self):
        self.pin = A
        self.sent = []
        self.edges = []
        self.raw = []
        for i, (a, b) in enumerate(((A, B), (A, C), (B, C)), 1):
            chan = lnd.numeric(f"980000x1x{i}")
            self.edges.append(
                dict(
                    channel_id=chan,
                    node1_pub=a,
                    node2_pub=b,
                    capacity="500000",
                    node1_policy=P,
                    node2_policy=P,
                )
            )
            if a == A:
                self.raw.append(
                    dict(
                        chan_id=chan,
                        channel_point=str(i) * 64 + ":0",
                        remote_pubkey=b,
                        capacity="500000",
                        private=False,
                        local_balance="200000",
                        remote_balance="299000",
                        local_constraints=dict(chan_reserve_sat="2000"),
                        remote_constraints=dict(chan_reserve_sat="2000"),
                        active=True,
                        initiator=True,
                        splice_status="ok",
                        pending_splice=None,
                    )
                )

    def identity(self):
        return dict(
            id=A, blockheight=990000, alias="Lab", synced=True, version=lnd.VERSION, backend="lnd"
        )

    def addresses(self):
        return {"local"}

    def call(self, path, data=None, **kwargs):
        if path == "/v1/switch":
            return {"forwarding_events": []}
        if path == "/v1/channels/pending":
            return dict(pending_open_channels=getattr(self, "pending_rows", []))
        if path == "/v1/channels":
            return dict(channels=self.raw)
        if path.startswith("/v1/utxos"):
            return dict(
                utxos=[
                    dict(
                        outpoint=dict(txid_str="9" * 64, output_index=0),
                        amount_sat="3000000",
                        pk_script="0014" + "4" * 40,
                        confirmations=8,
                    )
                ]
            )
        if path.startswith("/v1/transactions"):
            return dict(transactions=[])
        if path.startswith("/v1/graph"):
            return dict(nodes=[dict(pub_key=x, alias=x[0:5]) for x in (A, B, C)], edges=self.edges)
        if path == "/v1/peers":
            return dict(peers=[dict(pub_key=B), dict(pub_key=C)])
        if path.startswith("/v1/invoices?"):
            return dict(invoices=[])
        if path.startswith("/v1/payments?"):
            return dict(payments=[])
        if path.startswith("/v2/wallet/estimatefee"):
            return dict(sat_per_kw=500)
        self.sent.append((path, data))
        if path == "/v1/channels/batch":
            return dict(pending_channels=[dict(txid=lnd.enc(bytes.fromhex(TX)))] * 2)
        return {}


class LightningFork(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name)
        (self.home / "enabled").touch()
        self.x = Fixture()
        self.m = lnd.LightningManager(self.x, self.home, "local")

    def test_data_history(self):
        original=self.x.call
        def call(path,*args,**kw):
            if path=="/v1/switch":
                return dict(forwarding_events=[dict(chan_id_in=lnd.numeric("980000x1x1"),chan_id_out=lnd.numeric("4x5x6"),
                    amt_in_msat="5001",amt_out_msat="5000",fee_msat="1",timestamp_ns=str(time.time_ns()-5000000000))])
            return original(path,*args,**kw)
        self.x.call=call
        log=self.m.handle(dict(action="transaction_history",node=A,kind="forward"))
        self.assertEqual(log["rows"][0]["path"],["980000x1x1","4x5x6"])
        self.assertEqual((log["fees"],log["volume"]),(1,5000))
        live=dict(action="view",liveTraffic=True)
        self.assertEqual(self.m.handle(live)["liveTraffic"]["rows"][0]["path"],log["rows"][0]["path"])
        self.m.handle(dict(action="save_data_exclusions",node=A,revision=0,peers=[B]))
        filtered=self.m.handle(dict(action="transaction_history",node=A,kind="forward",until=log["until"]))
        self.assertEqual((filtered["hidden"],filtered["count"]),(1,0))
        self.assertFalse(self.m.handle(live)["liveTraffic"]["rows"])
        self.assertFalse(self.x.sent)

    def test_fee_sizes(self):
        self.m.handle(dict(action="fee_size", node=A, sat=25000))
        self.m.handle(dict(action="fee_size", node=A, sat=50000))
        market = self.m.handle(dict(action="market_statistics", node=A, days=1, mode="all"))["market"]
        self.assertEqual(market["custom"],[25000,50000])
        self.assertIsNotNone(market["total"]["ourRate25000"])
        self.assertIsNotNone(market["total"]["fixedinbound"])
        self.assertEqual(self.x.sent, [])

    def test_view_and_map(self):
        v = self.m.handle(dict(action="view"))
        self.assertTrue(v["safe"])
        self.assertFalse(v["caps"]["batch_splice"])
        self.assertEqual(len(v["channels"]), 2)
        self.assertTrue(v["earnings"]["uncertain"])
        self.assertEqual(v["channels"][0]["spend"], 198000000)
        graph = self.m.handle(dict(action="network_map", node=A))
        self.assertEqual(len(graph["nodes"]), 3)
        channels = self.m.handle(dict(action="view"))["channels"]
        self.assertEqual([c["availability"] for c in channels], [dict(enabled=1,samples=1)]*2)
        self.assertEqual(self.x.sent, [])

    def test_available_node_uptime(self):
        peer = "02" + "d"*64
        self.x.edges.append(dict(self.x.edges[-1], node2_pub=peer,
            channel_id=lnd.numeric("980000x1x4"), node1_policy=dict(P,disabled=True)))
        def candidate():
            return next(p for p in self.m.handle(dict(action="view"))["peers"] if p["peer"]==peer)
        self.assertNotIn("availability",candidate())
        self.m.handle(dict(action="network_map",node=A))
        self.assertEqual(candidate()["availability"],dict(enabled=0,samples=1))
        self.assertEqual(self.x.sent, [])

    def test_exact_route(self):
        s = self.m.snapshot()
        a, b = s.channels
        q = circular(A, s.channels, s.edges, a, b, 10000000, set())
        r = lnd.route(q["route"], 990000, "00" * 32)
        self.assertEqual(int(r["total_fees_msat"]), q["fee"])
        self.assertEqual(sum(int(h["fee_msat"]) for h in r["hops"]), q["fee"])
        self.assertEqual(lnd.scid(r["hops"][-1]["chan_id"]), "980000x1x2")
        self.assertEqual(r["hops"][-1]["mpp_record"]["total_amt_msat"], "10000000")
        self.assertEqual(r["hops"][-1]["expiry"], 990027)
        with self.assertRaises(lnd.NotSubmitted):
            self.x.guarded("sendpay", dict(route=[dict(id=B)]), self.fail)
        self.assertFalse(self.x.sent)

    def test_explicit_refusal(self):
        exc = lnd.Refused("chan size of 0.00300000 BTC is below min chan size of 0.10000000 BTC")
        self.assertEqual(exc.rejection["minimum_sat"], 10000000)
        self.assertNotIn("reason", exc.rejection)

    def test_simulation(self):
        report = self.m.handle(dict(action="economic_simulate", node=A, revision=0))
        self.assertIn("latest", report)
        self.assertEqual(self.x.sent, [])

    def test_batch(self):
        self.m.snapshot()
        body = dict(destinations=[dict(id=k, amount=100000) for k in (B, C)], feerate="500perkw")
        out = self.x.guarded("multifundchannel", body, lambda: None)
        self.assertEqual(out["txid"], TX)
        self.assertEqual(len(self.x.sent), 1)
        self.assertEqual(self.x.sent[0][1]["sat_per_vbyte"], "2")
        body["destinations"].pop()
        with self.assertRaises(lnd.NotSubmitted):
            self.x.guarded("multifundchannel", body, self.fail)
        self.assertEqual(len(self.x.sent), 1)

    def test_pending_open(self):
        self.x.pending_rows = [
            dict(
                channel=dict(
                    channel_point=TX + ":3", remote_node_pub=B, capacity="123000", local_balance="122000"
                )
            )
        ]
        c = self.m.snapshot().channels[lnd.cid(self.x.pending_rows[0]["channel"])]
        self.assertFalse(c["usable"])
        self.assertTrue(c["inflight"])

    def test_changed_estimate_stops_before_submission(self):
        self.m.snapshot()
        key = next(iter(self.x.channels))
        self.x.call = lambda *args: dict(
            amount_sat="10000", fee_sat="200", new_capacity_sat="489800", sat_per_vbyte="2"
        )
        q = self.x.estimate(key, "out", 10000, 500)
        self.assertEqual(q["capacity"], 489800000)
        q["fee"] = 199
        with self.assertRaises(lnd.NotSubmitted):
            self.x.guarded("spliceout", dict(channel=key, amount="10000", rate=500, quote=q), self.fail)

    def test_pending_splice(self):
        self.x.raw[0].update(pending_splice={"txid": TX}, splice_status="pending")
        c = self.m.snapshot().channels[lnd.cid(self.x.raw[0])]
        self.assertFalse(c["usable"])
        self.assertFalse(c["splice_supported"])
        self.assertTrue(c["inflight"])

    def test_observed_only(self):
        e = dict(
            event_type="FORWARD",
            link_fail_event={},
            incoming_channel_id=12,
            incoming_htlc_id=7,
            outgoing_channel_id=30,
            outgoing_htlc_id=19,
            timestamp_ns=time.time_ns(),
        )
        for _ in range(2):
            lnd.failures(self.home, A, e)
        self.assertEqual(len(lnd.failures(self.home, A)), 1)
        self.assertEqual(lnd.failures(self.home, B), [])
        self.assertEqual(self.m.handle(dict(action="view"))["forwards"]["failed"], 1)


class GuidedSetup(unittest.TestCase):
    def test_local_knots(self):
        from unittest.mock import patch
        import backend, provision

        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            (home / ".cookie").write_text("__cookie__:local-test")
            args = dict(confirm=True, alias="Node A", datadir=d, port="8332", network="local")
            info = dict(chain="main", initialblockdownload=False, pruned=False, blocks=961641)
            publishers = [
                dict(type="pubrawblock", address="tcp://127.0.0.1:28332"),
                dict(type="pubrawtx", address="tcp://127.0.0.1:28333"),
            ]

            def replies(*items):
                conn.return_value.getresponse.return_value.read.side_effect = [
                    json.dumps({"result": r}).encode() for r in items
                ]

            with (
                patch.object(Path, "home", return_value=home),
                patch.object(Path, "is_file", return_value=True),
                patch("http.client.HTTPConnection") as conn,
                patch.object(provision, "service") as service,
            ):
                conn.return_value.getresponse.return_value.status = 200
                replies(info, "wrong")
                with self.assertRaises(ValueError):
                    provision.create_lnd(args)
                replies(info, backend.CHECKPOINT, publishers[:1])
                with self.assertRaises(ValueError):
                    provision.create_lnd(args)
                service.assert_not_called()
                self.assertFalse((home / ".lnd").exists())
                replies(info, backend.CHECKPOINT, publishers)
                provision.create_lnd(args)
                conf = (home / ".lnd/lnd.conf").read_text()
                self.assertNotIn("local-test", conf)
                self.assertIn("restlisten=127.0.0.1:8080", conf)
                self.assertIn("bitcoind.zmqpubrawblock=tcp://127.0.0.1:28332", conf)
                service.assert_called_with("enable", "--now", "zeus-lnd.service")
                with self.assertRaises(ValueError):
                    provision.create_lnd(args)
