"""No node or network access. Exercise the actual review and dispatch journal."""
import unittest
from unittest.mock import patch
import test_control
import manager


class ChannelRecovery(unittest.TestCase):
    def setUp(self):
        f = test_control.Commands()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f = f
        self.c = f.close_fixture()
        self.c.update(peer="02"+"d"*64, online=False, commitment="e"*64, delay=144, commitment_fee=285000)
        self.f.args["force"] = True
        self.s = f.s
        self.s.coins = {}

    def command(self):
        self.f.mode_off()
        return dict(action="execute", id=self.f.review(), confirm="FORCE CLOSE 123x4x1")

    def test_denials(self):
        with self.assertRaises(ValueError):
            self.f.review()
        cmd = self.command()
        for value in ("CLOSE", "FORCE CLOSE", "FORCE CLOSE 123x4x2"):
            with self.assertRaises(ValueError):
                self.f.m.handle(dict(cmd, confirm=value))
        for key, value in (("delay", 10), ("commitment", None), ("commitment", "a"*64), ("commitment_fee", 0), ("online", True), ("htlcs", 1),
                           ("lease", True), ("wallet_close", False), ("inflight", True),
                           ("confirmed", False), ("recovery_protected", True), ("state", "ONCHAIN")):
            with patch.dict(self.c,{key:value}), self.assertRaises(ValueError):
                self.f.m.handle(cmd)
        with patch.dict(self.s.caps, lnd=True), self.assertRaises(ValueError):
            self.f.review()
        with patch.dict(self.f.args, destination="external"), self.assertRaises(ValueError):
            self.f.review()
        self.assertFalse(self.f.sent)

    def test_verified_isolation_only(self):
        self.f.mode_off()
        self.s.excluded.add(self.c["peer"])
        self.c.update(htlcs=1)
        with self.assertRaises(ValueError):
            self.f.review()
        self.c.update(pending_transfer=dict(expiry=600,amount=1000))
        self.assertTrue(self.f.review())
        self.c["htlcs"]=2
        with self.assertRaises(ValueError):
            self.f.review()

    def test_change_during_guard(self):
        cmd = self.command()
        def guard(method, params, begin):
            self.assertEqual(method, "recover_close")
            self.c["online"]=True
            begin()
            self.fail("unexpected write")
        self.f.m.guarded=guard
        self.assertEqual(self.f.m.handle(cmd)["status"], "blocked")

    def test_timeout_and_wallet_evidence(self):
        cmd = self.command()
        self.assertEqual(self.f.m.handle(cmd)["status"], "pending")
        with self.assertRaises(ValueError):
            self.f.m.handle(cmd)
        self.assertEqual(self.f.sent,[("close",dict(id=self.c["id"],unilateraltimeout=1))])
        self.s.channels.clear()
        move=dict(account_id=self.c["id"],primary_tag="channel_close",utxo=self.c["output"],
                  spending_txid="tx",blockheight=9)
        self.s.moves=[move]
        self.s.txs["tx"]=dict(inputs=[dict(txid="b"*64,index=1)], blockheight=9,
                               outputs=[dict(index=0,amount_msat=99000),dict(index=1,amount_msat=1000)])
        def view():
            return self.f.m.handle(dict(action="view"))
        with patch.dict(move,extra_tags=["splice"]):
            self.assertTrue(view()["pending"])
        with patch.dict(move,utxo="wrong"):
            self.assertTrue(view()["pending"])
        self.assertFalse(view()["pending"])
        self.assertEqual(view()["recoveries"][0]["receipts"],0)
        self.s.txs["sweep"]=dict(inputs=[dict(txid="tx",index=0)],blockheight=10,
                                 outputs=[dict(index=0,amount_msat=95000)])
        self.s.coins["sweep:0"]=dict(status="confirmed",amount_msat=95000,blockheight=10,reserved=False)
        self.assertEqual(view()["recoveries"][0]["available"],95000)
        self.s.coins["sweep:0"]["status"]="spent"
        self.assertEqual(view()["recoveries"][0]["available"],0)
        self.s.txs["sweep"]["inputs"].append(dict(txid="other",index=1))
        self.assertEqual(view()["recoveries"][0]["receipts"],0)
        self.assertEqual(len(self.f.sent),1)

    def test_bridge_never_upgrades_regular_close(self):
        import bridge
        home = self.f.m.home
        (home/"enabled").touch()
        socket = home/"fake"
        socket.touch()
        cfg = dict(socket=str(socket), node="Z", uid=1, address="wallet")
        calls = []
        def fake(path,scope,method,params,*args):
            if method == "getinfo":
                return {}
            if method == "listaddresses":
                return dict(addresses=[dict(bech32="wallet")])
            calls.append((method,params))
            return {}
        with patch.object(bridge,"credentials",return_value=(0,1)), patch.object(bridge,"checkpoint"), \
                patch.object(bridge,"check_node"), patch.object(bridge,"synchronized",return_value=True), \
                patch.object(bridge,"bounded_request",side_effect=fake):
            m = bridge.site(cfg,home)
            params = dict(id=self.c["id"],unilateraltimeout=1)
            with self.assertRaises(ValueError):
                m.rpc("close", **params)
            with self.assertRaises(ValueError):
                m.rpc("recover_close", **params)
            for extra in (dict(destination="other"),dict(unilateraltimeout=0),dict(unilateraltimeout=True)):
                with self.assertRaises(ValueError):
                    m.guarded("recover_close",dict(params,**extra),lambda:self.fail("guard skipped"))
            m.guarded("recover_close",params.copy(),lambda:calls.append("approved"))
            self.assertEqual(calls,["approved",("close",params)])
