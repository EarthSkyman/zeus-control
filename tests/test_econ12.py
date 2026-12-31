"""Authenticated waiting analysis with incomplete, retained synthetic projections."""

import json
import unittest
import test_econ11 as prior
from test_econ11 import at, prep
import evidence as ev


class Incomplete(unittest.TestCase):
    setUp = prior.Corrections.setUp
    start = prior.Corrections.start
    req = prior.Corrections.req
    bracket = prior.Corrections.bracket
    setup_case = prior.Corrections.setup_case
    ask = prior.Corrections.ask
    paid = prior.Corrections.paid
    window = prior.Corrections.window

    def hide(self, case):
        with self.m.transaction() as db:
            if case == "decision":
                db.execute("delete from own_activity")
            if case in ("journal", "undated", "native"):
                db.execute("delete from decisions")
                db.execute(
                    "delete from own_activity where src=?",
                    ("payments" if case == "journal" else "journal",),
                )
            if case == "undated":
                db.execute("update own_activity set body=json_set(body,'$.settledAt',null)")
            if case == "anonymous":
                db.execute(
                    "update own_activity set payment=null,body=json_set(body,'$.payment',null) where src='payments'"
                )

    def uncertain(self, r):
        self.assertEqual(int(r["episodes"][0]["restored"]), at(self, 180))
        for selection in ("full", "selected"):
            pop = r["comparison"][selection]
            self.assertEqual((pop["n"], pop["counts"]["unresolved"]), (1, 1))
        self.assertIsNone(r["expenses"]["net"])

    def test_decision(self):
        self.paid()
        self.hide("decision")
        left = self.window(30, 181)
        self.uncertain(left)
        self.assertEqual(left["expenses"]["nodeGross"], 0)
        self.assertEqual(self.window(181, 3900)["expenses"]["nodeGross"], 7000)
        self.assertEqual(int(left["expenses"]["uncertainties"][0]["latest"]), at(self, 183))

    def test_journal(self):
        self.paid()
        self.hide("journal")
        self.uncertain(self.ask())
        self.uncertain(self.window(30, 181))
        self.assertEqual(self.ask()["expenses"]["nodeGross"], 7000)
        self.assertEqual(self.ask()["expenses"]["lightning"]["transfers"], 1)

    def test_undated(self):
        self.paid()
        self.hide("undated")
        self.uncertain(self.ask())
        self.uncertain(self.window(30, 181))
        item = self.ask()["expenses"]["uncertainties"][0]
        self.assertEqual((int(item["earliest"]), int(item["latest"])), (at(self, 10), at(self, 183) + 2))
        self.assertEqual(self.window(0, 30)["expenses"]["nodeGross"], 0)

    def test_overlap(self):
        self.paid()
        self.hide("anonymous")
        full, left, right = self.ask(), self.window(30, 181), self.window(181, 3900)
        self.uncertain(full)
        self.uncertain(left)
        self.assertEqual([r["expenses"]["nodeGross"] for r in (full, left, right)], [7000, 7000, 0])
        for r in (full, left, right):
            c = r["expenses"]
            self.assertIsNone(c["net"])
            self.assertEqual(c["linkedCost"], 0)
            self.assertFalse(r["interventions"])
            self.assertEqual(c["possibleOverlapMsat"], 7000)
        self.assertEqual(full["expenses"], self.ask(filter="tests")["expenses"])
        self.assertNotIn("uncertainties", json.dumps(self.ask(operation="support")))

    def test_later_cutoff(self):
        self.paid()
        self.hide("anonymous")
        prior = self.window(30, 181, known=str(at(self, 183) + 1))
        self.assertEqual(prior["expenses"]["nodeGross"], 0)
        self.assertEqual(prior["expenses"]["possibleOverlapMsat"], 0)
        self.assertIsNone(prior["expenses"]["net"])
        current = self.window(30, 181, known=str(at(self, 183) + 2))
        self.assertEqual(current["expenses"]["nodeGross"], 7000)
        self.assertEqual(current["expenses"]["possibleOverlapMsat"], 7000)
        self.uncertain(current)

    def test_complete(self):
        self.paid()
        costs = [self.window(a, b)["expenses"] for a, b in [(0, 3900), (30, 181), (181, 3900)]]
        self.assertEqual([c["nodeGross"] for c in costs], [7000, 7000, 0])
        self.assertEqual(costs[1]["linkedCost"], 7000)
        self.assertLess(int(costs[1]["net"]["numerator"]), 0)
        self.assertEqual(costs[0]["lightning"]["transfers"], 1)
        self.assertEqual(self.ask()["episodes"][0]["first"], "unresolved")

    def duplicate_native(self, key):
        with self.m.transaction() as db:
            db.execute(
                """insert into own_activity select src,'another',?,at,seen,
                json_set(body,'$.ref','another','$.payment',?,'$.part',1) from own_activity where src='payments'""",
                (key, key),
            )

    def test_equal_verified_payments(self):
        self.paid()
        self.duplicate_native("second")
        r = self.ask()
        self.assertEqual(r["expenses"]["nodeGross"], 14000)
        self.assertEqual(r["expenses"]["linkedCost"], 7000)
        self.assertEqual(r["expenses"]["sends"], 2)

    def test_two_unkeyed_parts(self):
        self.paid()
        self.hide("anonymous")
        self.duplicate_native(None)
        r = self.ask()
        self.assertEqual(r["expenses"]["nodeGross"], 14000)
        self.assertEqual(r["expenses"]["linkedCost"], 0)
        self.assertEqual(r["expenses"]["possibleOverlapMsat"], 7000)

    def test_outside(self):
        self.setup_case(short=((60, 180),))
        prep(self, 48, "settled", "scheduler", 10, 40)
        self.hide("undated")
        r = self.ask()
        self.assertEqual(r["episodes"][0]["first"], "restored")
        c = self.window(50, 3900)["expenses"]
        self.assertIsNotNone(c["net"])
        self.assertEqual(c["nodeGross"], 0)

    def test_other_generation(self):
        self.paid()
        self.hide("decision")
        scope = ev.digest([1, self.w.binding, 1])
        with self.m.transaction() as db:
            db.execute(
                "update decisions set body=json_set(body,'$.part.dest',?)",
                (ev.digest([scope, "channel", "3" * 64]),),
            )
        self.assertEqual(self.ask()["episodes"][0]["first"], "restored")

    def test_two_episodes(self):
        self.setup_case(short=((60, 180), (600, 780)))
        prep(self, 183, "settled", "scheduler", 10, 171)
        self.hide("journal")
        self.assertEqual([e["first"] for e in self.ask()["episodes"]], ["unresolved", "restored"])

    def test_created_later(self):
        self.setup_case(short=((60, 180), (600, 780)))
        prep(self, 800, "settled", "scheduler", 610, 720)
        self.hide("undated")
        self.assertEqual([e["first"] for e in self.ask()["episodes"]], ["restored", "unresolved"])

    def test_prepared_later(self):
        self.setup_case(short=((60, 180), (600, 780)))
        prep(self, 620, "prepared", "scheduler")
        prep(self, 800, "settled", "scheduler", 630, 720)
        self.hide("decision")
        self.assertEqual([e["first"] for e in self.ask()["episodes"]], ["restored", "unresolved"])

    def test_distinct_earlier_journal(self):
        self.setup_case(short=((60, 180),))
        prep(self, 40, "settled", "scheduler", 10, 30)
        with self.m.transaction() as db:
            db.execute(
                """update own_activity set at=?,seen=?,payment=null,
            body=json_set(body,'$.payment',null,'$.at',?,'$.settledAt',?) where src='payments'""",
                (at(self, 200), at(self, 220), at(self, 200), at(self, 210)),
            )
        c = self.ask()["expenses"]
        self.assertEqual((c["nodeGross"], c["linkedCost"]), (14000, 7000))
        self.assertEqual(c["possibleOverlapMsat"], 0)

    def test_journal_with_preparation(self):
        self.setup_case(short=((60, 180), (600, 780)))
        prep(self, 620, "prepared", "scheduler")
        prep(self, 800, "settled", "scheduler", 630, 720)
        with self.m.transaction() as db:
            db.execute("delete from decisions where json_extract(body,'$.result')='settled'")
            db.execute("delete from own_activity where src='payments'")
        self.assertEqual([e["first"] for e in self.ask()["episodes"]], ["restored", "unresolved"])

    def test_verified_parts(self):
        self.paid()
        self.duplicate_native("p")
        with self.m.transaction() as db:
            db.execute(
                "update own_activity set body=json_set(body,'$.amount',80000000,'$.fee',14000) where src='journal'"
            )
            db.execute(
                "update decisions set body=json_set(body,'$.delivered',80000000,'$.actualCost',14000)"
            )
        c = self.ask()["expenses"]
        self.assertEqual((c["nodeGross"], c["linkedCost"], c["sends"]), (14000, 14000, 2))
        self.assertEqual(c["lightning"]["transfers"], 1)

    def test_orphan_with_unkeyed_charge(self):
        self.paid()
        self.hide("anonymous")
        with self.m.transaction() as db:
            db.execute("delete from own_activity where src='journal'")
        self.assertEqual(
            [self.window(a, b)["expenses"]["nodeGross"] for a, b in [(0, 3900), (30, 181), (181, 3900)]],
            [7000, 7000, 0],
        )

    def test_native_scope_without_journal(self):
        self.paid()
        scope = ev.digest([1, self.w.binding, 1])
        with self.m.transaction() as db:
            db.execute("delete from own_activity where src='journal'")
            db.execute(
                "update decisions set body=json_set(body,'$.part.dest',?)",
                (ev.digest([scope, "channel", "3" * 64]),),
            )
        r = self.ask()
        self.assertEqual(r["episodes"][0]["first"], "restored")
        self.assertEqual(r["expenses"]["unassigned"], 7000)

    def test_timing_pages(self):
        self.paid()
        self.hide("undated")
        with self.m.transaction() as db:
            for n in range(25):
                p = "extra" + str(n)
                db.execute(
                    "insert into own_activity select src,?,?,at,seen,json_set(body,'$.payment',?,'$.ref',?) from own_activity where ref='payments'",
                    (p, p, p, p),
                )
        r = self.ask()
        next_page = self.ask(offset=25)
        self.assertEqual(r["counts"]["uncertainties"], 26)
        self.assertEqual(len(next_page["expenses"]["uncertainties"]), 1)
        self.assertEqual(r["expenses"]["nodeGross"], 26 * 7000)
        self.assertEqual(next_page["comparison"], r["comparison"])

    def test_scheduled_confirmation_is_not_dispatch(self):
        self.setup_case(short=((60, 180),))
        prep(self, 101, "settled", "scheduler", 10, 95)
        with self.m.transaction() as db:
            db.execute("delete from own_activity where src='payments'")
        r = self.ask()
        self.uncertain(r)
        self.assertEqual(r["expenses"]["linkedCost"], 7000)
        self.assertTrue(r["interventions"][0]["timingUncertain"])
