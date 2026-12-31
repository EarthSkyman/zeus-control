import unittest, sqlite3, json
from pathlib import Path
import test_inventory as old
import inventory


class Channels(old.Node):
    def read(self, method, params=None):
        if method == "listpeerchannels":
            return dict(
                channels=[
                    dict(
                        to_us_msat=0,
                        total_msat=5,
                        updates=dict(
                            local=dict(fee_base_msat=0, fee_proportional_millionths=0)
                        ),
                    ),
                    dict(to_us_msat=6, total_msat=5, fee_base_msat=1),
                    {},
                ]
            )
        if method == "/v1/channels":
            return dict(
                channels=[
                    dict(local_constraints={}, local_balance="0"),
                    dict(remote_balance=2),
                ]
            )
        return super().read(method, params)


class Corrections(unittest.TestCase):
    setUp = old.Inventory.setUp

    def read(self, end=86400):
        self.fact = inventory.scan(self.home, self.cfg, 1, end, Channels, True)
        self.by = {x["name"]: x for x in self.fact["coverage"]["sources"]}

    def test_cln(self):
        self.read()
        d = self.by["Open and pending"]["details"]
        self.assertEqual(
            [
                d[k]
                for k in (
                    "Local ownership",
                    "Derived remote share",
                    "With current policy terms",
                )
            ],
            [1, 1, 1],
        )

    def test_lnd(self):
        self.cfg["backend"] = "lnd"
        self.read()
        d = self.by["Open"]["details"]
        self.assertEqual(
            [
                d[k]
                for k in (
                    "Local ownership",
                    "Remote ownership",
                    "With current policy terms",
                )
            ],
            [1, 1, 0],
        )

    def test_window(self):
        self.read(172800)
        self.assertEqual(self.by["jobs"]["status"], "empty")
        self.read(86501)
        self.assertEqual(self.by["Rebalance overlap"]["count"], 1)

    def change(self, outcome="settled", duplicate=False, drop=False):
        db = sqlite3.connect(self.path)
        j = json.loads(db.execute("select body from jobs").fetchone()[0])
        for a in j["attempts"]:
            a["fee"] = 4
        if duplicate:
            j["attempts"].append(j["attempts"][0])
        db.execute("update jobs set body=?", (json.dumps(j),))
        db.execute(
            "update simple_attempts set outcome=?,detail=?",
            (outcome, json.dumps(dict(run="j", amount=45, fee=5))),
        )
        if drop:
            db.execute("delete from simple_attempts")
        db.commit()
        db.close()
        self.read()
        return self.fact["attempts"][0]

    def test_fee(self):
        a = self.change()
        self.assertTrue(a["conflict"])
        self.assertIsNone(a["fee_msat"])
        self.assertEqual([v["fee_msat"] for v in a["observations"]], [5, 4])

    def test_duplicate(self):
        self.assertTrue(self.change(duplicate=True)["ambiguous"])

    def test_outcome(self):
        self.assertIsNone(self.change("failed")["fee_msat"])

    def test_expiry(self):
        self.assertEqual(self.change(drop=True)["fee_msat"], 4)
        a = self.fact["attempts"][1]
        self.assertIsNone(a["fee_msat"])
        self.assertEqual(a["observations"][0]["quote_msat"], 4)

    def test_null(self):
        self.read()
        self.assertEqual(self.by["Rebalance overlap"]["details"]["Missing costs"], 1)
        self.assertNotIn("Rebalance overlap", self.fact["coverage"]["gaps"])

    def test_hours(self):
        self.read()
        self.assertEqual(self.by["fee_history"]["details"]["Internal missing hours"], 0)

    def test_layout(self):
        root = Path(__file__).resolve().parents[1] / "static"
        self.assertIn("#obsResults summary strong", (root / "app.css").read_text())
        self.assertIn("obsDays", (root / "index.html").read_text())
        self.assertIn("peer-hour", (root / "app.js").read_text())
