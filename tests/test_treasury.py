"""Accounting must remain useful without optional native history."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from earnings import earnings
from lnd import Client


def move(tag, tx, t, value, splice=False):
    row = dict(account_id="a", primary_tag=tag, timestamp=t, utxo=tx + ":0",
               extra_tags=["splice"] if splice else [])
    if tag == "channel_open":
        row["credit_msat"] = value
    else:
        row.update(spending_txid=tx, debit_msat=value)
    return row


class Treasury(unittest.TestCase):
    def setUp(self):
        self.open = move("channel_open", "a", 100, 100000)
        self.s = SimpleNamespace(
            moves=[self.open], channels={"a": {}}, opening_costs={"a": (500, 100000)},
            forward_history=[dict(status="settled", fee_msat=750, received_time=111)])
        self.data = {"bkpr-listincome": dict(income_events=[]), "listinvoices": dict(invoices=[]),
                     "listsendpays": dict(payments=[])}

    def calculate(self):
        with patch("earnings.time.time", return_value=200):
            return earnings(lambda m, **kw: self.data[m], [], "me", self.s)

    def test_no_sql(self):
        del self.data["bkpr-listincome"]
        e = self.calculate()
        self.assertTrue(e["bookkeeperUnavailable"])
        self.assertEqual((e["revenue"], e["opening"], e["deployed"]), (750, 500, 100000))
        self.assertEqual(e["history"][-1], [111, 750, None, None])
        self.assertIsNone(e["net"])
        self.assertIsNone(e["cost"])

    def test_splice_uses_delta_and_close_removes_principal(self):
        self.s.moves = [move("channel_open", "b", 125, 80050), self.open,
                        move("channel_close", "b", 125, 60050, True),
                        move("channel_close", "c", 150, 50000, True),
                        move("channel_open", "c", 150, 40000)]
        e = self.calculate()
        self.assertEqual((e["capital"], e["deployed"], e["average"]), (100000, 110000, 110000))
        self.assertEqual(e["net"], 250)
        self.s.moves.append(move("channel_close", "d", 175, 70000))
        self.s.channels.clear()
        e = self.calculate()
        self.assertEqual((e["capital"], e["deployed"], e["average"]), (100000, 0, 82500))

    def test_batch_waiting_for_lockin(self):
        self.s.opening_costs["a"] = (500, 150000)
        self.s.channels["b"] = dict(confirmed=True, output="a:1", capacity=50000, origin="local")
        e = self.calculate()
        self.assertEqual((e["capital"], e["deployed"], e["average"]), (150000, 150000, 150000))
        self.s.channels["b"]["confirmed"] = False
        self.assertIsNone(self.calculate()["average"])

    def test_missing_evidence(self):
        self.s.moves = None
        self.s.txs = {"a": {}}
        e = self.calculate()
        self.assertIsNone(e["deployed"])
        self.assertIsNone(e["net"])
        self.assertEqual(e["revenue"], 750)
        self.assertFalse(e["bookkeeperUnavailable"])
        self.s.moves = [self.open]
        self.data["listsendpays"]["payments"] = [dict(status="complete", destination="me", payment_hash="x")]
        self.assertIn("rebalance", self.calculate()["partial"])

    def test_lnd_partial(self):
        def missing():
            raise ValueError("unavailable")
        client = SimpleNamespace(payments=missing, transactions={"t": dict(total_fees=5, time_stamp=100)},
                                 channels={i: dict(initiator=i != 2, channel_point=f"t:{i}", capacity=100)
                                           for i in range(3)})
        e = Client.earnings(client, self.s, [], [])
        self.assertEqual((e["capital"], e["opening"], e["revenue"]), (200000, 5000, 750))
        self.assertIn("capital", e["partial"])
        self.assertIsNone(e["net"])
        self.assertIsNone(e["average"])

    def test_period_carries_capital_and_excludes_prior_unknowns(self):
        self.data["listsendpays"]["payments"] = [dict(status="complete", destination="me",
                                                    payment_hash="x", created_at=105)]
        self.assertEqual(self.calculate()["unmatched"], 1)
        with patch("earnings.time.time", return_value=200):
            e = earnings(lambda m, **kw: self.data[m], [], "me", self.s, since=110)
        self.assertEqual((e["average"], e["opening"], e["net"]), (100000, 0, 750))
        self.assertFalse(e["uncertain"])

    def test_missing_sql_diagnostic(self):
        del self.data["bkpr-listincome"]
        self.data["help"] = dict(help=[dict(command="bkpr-listincome")])
        e = self.calculate()
        self.assertEqual(e["missing"], ["SQL"])
        self.assertEqual(e["known"][-1], [111, 750, 500, 250])
        self.assertIsNone(e["net"])

    @patch("settings.lnd_unit", return_value=12)
    @patch("settings.subprocess.run")
    def test_managed_lnd_review(self, run, unit):
        import sqlite3
        import tempfile
        from pathlib import Path
        from settings import lnd_change, lnd_options
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"enabled").touch()
            conf = root/"lnd.conf"
            conf.write_text("[Application Options]\nalias=Lab\n[Bitcoin]\nbitcoin.mainnet=true\n")
            client = SimpleNamespace(root=root, home=root, identity=lambda: dict(id="me", alias="Lab"))
            self.assertTrue(lnd_options(client, True)[0][0]["locked"])
            db = sqlite3.connect(":memory:")
            db.execute("CREATE TABLE jobs(body TEXT)")
            def change(**kw):
                return lnd_change(client, kw, SimpleNamespace(owner="me"), db)
            args = dict(action="setting", key="alias", value="Other")
            with self.assertRaises(ValueError):
                change(**dict(args, value="Other\nfoo=bar"))
            change(**args, id=change(**args)["id"])
            self.assertIn("alias=Other", conf.read_text())
            args = dict(action="setting", key="minchansize", value=50000)
            change(**args, id=change(**args)["id"])
            self.assertIn("minchansize=50000", conf.read_text())
            self.assertIn("[Bitcoin]\nbitcoin.mainnet=true", conf.read_text())
            token = change(action="restart")["id"]
            change(action="restart", id=token, confirm="RESTART")
            with self.assertRaises(ValueError):
                change(action="restart", id=token, confirm="RESTART")
            self.assertEqual(run.call_args.args[0][-2:], ["restart", "zeus-lnd.service"])
            db.close()

    def test_bookkeeper_recovers_without_double_counting(self):
        def entry(tag, debit, credit=0):
            return dict(tag=tag, debit_msat=debit, credit_msat=credit, payment_id="x", timestamp=120)
        events = self.data["bkpr-listincome"]["income_events"]
        events.append(entry("rebalance_fee", 30))
        self.data["listsendpays"]["payments"] = [
            dict(status="complete", destination="me", payment_hash="x", amount_msat=500,
                 amount_sent_msat=515, created_at=120) for _ in range(2)]
        e = self.calculate()
        self.assertEqual((e["rebalance"], e["recovered"], e["net"]), (30, 1, 220))
        events[:] = [entry("invoice", 1000), entry("invoice", 0, 1000), entry("invoice_fee", 30)]
        self.assertEqual(self.calculate()["rebalance"], 30)
        self.data["listinvoices"]["invoices"] = [dict(payment_hash="x", status="paid")]
        self.assertEqual(self.calculate()["rebalance"], 30)
        events[-1]["debit_msat"] = 31
        self.assertIsNone(self.calculate()["net"])
