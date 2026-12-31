"""Private ECON-01 synthetic dashboard and native-unit fixtures."""

import json, time, unittest
from unittest.mock import patch
import test_availability as fixture
import test_live
from live_store import NS
import live_fields, live_store as ls, evidence as ev, waiting

X = 100000000


class Comparison(unittest.TestCase):
    setUp = fixture.Hour.setUp
    req = fixture.Hour.req
    start = fixture.Hour.start
    ask = fixture.Hour.ask
    bracket = fixture.Hour.bracket
    gap = fixture.Hour.gap

    def setup_case(
        self, events=(), short=((60, 240),), length=3900, lock=False, price_change=False, ambiguous=False
    ):
        self.start()
        self.a = int(time.time() - length - 50) * NS
        self.r = fixture.query(self.w, self.a)
        self.r.update(end=str(self.a + length * NS), amount=str(X), low="10000000", high="150000000")
        with self.m.transaction() as db:
            db.execute("update live_state set boundary=?,since=?", (self.a, self.a))
            s = ls.state(db, self.w.binding)
            for sec in range(0, length, 60):
                at = self.a + sec * NS
                small = any(a <= sec < b for a, b in short)
                c = fixture.channel(2, 80000000 if small else 120000000)
                c["owned"] = 120000000 if lock else c["outbound"]
                if lock and small:
                    c["locks"] = [dict(direction="out", amount=40000000)]
                left, exit, parallel = map(fixture.channel, (1, 3, 4))
                exit["local"]["base"] = 2000
                parallel["local"]["base"] = 3000
                if ambiguous and sec == 120:
                    parallel["aliases"] = ["1x1x2"]
                if price_change and sec >= 120:
                    c["local"]["ppm"] = 10
                for item in (left, c, exit, parallel):
                    item["slots"][1] = None
                    item["inbound"] = 200000000
                ls.record(db, [left, c, exit, parallel], at - 1, at, "periodic", None, True)
            for i, (at, done, src, dst, amount, status) in enumerate(events):
                t = self.a + at * NS
                x = dict(
                    receipt=t,
                    native=t,
                    resolution=self.a + done * NS if done else None,
                    incoming=f"1x1x{src}",
                    outgoing=f"1x1x{dst}",
                    status=status,
                    out_msat=amount,
                    in_msat=amount + 2000 if amount else None,
                    fee_msat=2000 if status == "settled" else None,
                )
                ls.accept(db, s, "c:" + str(i), x, (x["resolution"] or t) + 1, "fixture")
        self.r["channel"] = ev.digest(
            [ev.digest([1, self.w.binding, 1]), "funding", fixture.channel(2)["generation"]]
        )
        self.bracket()

    def demo(self):
        self.setup_case(
            [
                (30, 215, 2, 3, 39998000, "settled"),
                (262, 263, 1, 2, X, "failed"),
                (700, 701, 1, 2, X, "failed"),
                (810, 811, 2, 3, 39998000, "settled"),
                (1450, 1451, 1, 2, X, "failed"),
            ],
            short=((60, 240), (600, 840), (1320, 1500)),
        )
        return self.ask()

    def test_population(self):
        r = self.demo()
        c = r["comparison"]
        self.assertEqual(
            (
                c["full"]["n"],
                c["full"]["counts"]["restored"],
                c["full"]["counts"]["attempt"],
                c["full"]["counts"]["unresolved"],
            ),
            (3, 1, 1, 1),
        )
        self.assertEqual(c["full"]["lower"], dict(numerator=1, denominator=3))
        self.assertEqual(c["full"]["upper"], dict(numerator=2, denominator=3))
        self.assertEqual(c["full"], c["selected"])
        self.assertEqual(self.ask(offset=25)["comparison"], c)
        self.assertEqual(r["elapsed"]["feasible"], 0)
        self.assertEqual(r["elapsed"]["unknown"], 3300 * NS)
        self.assertEqual(sum(map(int, c["room"].values())), 3900 * NS)
        self.assertEqual(c["room"]["short"], 600 * NS)
        self.assertEqual(r["episodes"][0]["delta"]["spendable"], 40000000)
        self.assertTrue(r["movements"][0]["earlierPending"])
        self.assertEqual(r["movements"][0]["quote"], 2000)
        self.assertIn(3000, [x["quote"] for x in r["movements"][0]["parallel"]])
        self.assertNotIn(
            "comparison",
            ev.request(
                self.w, {k: v for k, v in (self.r | dict(side="in")).items() if k not in ("low", "high")}
            ),
        )
        low = self.ask(amount="10000000")["comparison"]
        self.assertEqual(low["room"]["short"], 0)
        self.assertIsNone(low["full"]["lower"])
        for bad in (dict(low="0"), dict(high="9"), dict(side="in"), dict(low=1)):
            with self.assertRaises(ValueError):
                ev.request(self.w, self.r | bad)
        self.assertNotIn("movements", self.ask(operation="support"))

    def test_locks(self):
        self.setup_case(lock=True)
        e = self.ask()["episodes"][0]
        self.assertEqual(e["delta"], dict(outstanding=-40000000, owned=0, spendable=40000000))
        self.assertIn("disposition unknown", e["signals"][0])
        self.assertEqual(e["first"], "restored")

    def test_settled_lock(self):
        self.setup_case([(15, 210, 1, 2, 40000000, "settled")], lock=True)
        r = self.ask()
        self.assertIn("outgoing settlement", r["episodes"][0]["signals"])
        self.assertEqual(r["episodes"][0]["reverseParts"], 0)

    def test_size_order(self):
        self.setup_case([(85, 86, 1, 2, 30000000, "failed"), (265, 266, 1, 2, 140000000, "failed")])
        r = self.ask()
        self.assertEqual(r["episodes"][0]["first"], "unresolved")
        self.assertFalse(r["episodes"][0]["restoredForPart"])
        self.assertFalse(r["attempts"][0]["exceedsInitial"])
        self.assertEqual(self.ask(high=str(X))["episodes"][0]["first"], "restored")

    def test_unknown_amount(self):
        self.setup_case([(100, 101, 1, 2, None, "local_failed")])
        r = self.ask()
        self.assertEqual(r["comparison"]["unknownAmounts"], 1)
        self.assertEqual(r["episodes"][0]["first"], "unresolved")
        self.assertIsNone(r["expenses"]["net"])

    def test_unknown_amount_after_restoration(self):
        self.setup_case([(265, 266, 1, 2, None, "local_failed"), (280, 281, 1, 2, X, "failed")])
        self.r.pop("low")
        self.r.pop("high")
        for band in ({}, dict(low="50000000", high="150000000")):
            with self.subTest(band=band):
                r = self.ask(**band)
                e = r["episodes"][0]
                self.assertEqual(e["restored"], str(self.a + 240 * NS))
                self.assertEqual(e["delta"]["spendable"], 40000000)
                self.assertEqual(e["first"], "unresolved")
                self.assertEqual(e["selectedFirst"], "unresolved")
                self.assertEqual(e["reason"], "unknown amount or timing")
                self.assertIsNone(e["fitAtRestoration"])
                self.assertIsNone(e["restoredForPart"])
                self.assertEqual(e["nextAttempt"]["at"], str(self.a + 265 * NS))
                for key in ("amount", "inBand", "fitsBefore", "exceedsInitial"):
                    self.assertIsNone(e["nextAttempt"][key])
                c = r["comparison"]
                self.assertEqual((c["attempts"], c["unknownAmounts"], c["inBand"]), (2, 1, 1))
                self.assertEqual(c["full"], c["selected"])
                self.assertEqual(c["full"]["counts"]["unresolved"], 1)
                self.assertEqual(c["full"]["lower"], dict(numerator=0, denominator=1))
                self.assertEqual(c["full"]["upper"], dict(numerator=1, denominator=1))
                self.assertEqual(self.ask(offset=25, **band)["comparison"], c)
                self.assertNotIn("episodes", self.ask(operation="support", **band))

    def test_unknown_amount_does_not_change_later_restoration(self):
        self.setup_case(
            [(265, 266, 1, 2, None, "local_failed"), (865, 866, 1, 2, X, "failed")],
            short=((60, 240), (600, 840)),
            length=7 * 3600,
        )
        r = self.ask()
        self.assertEqual([e["first"] for e in r["episodes"]], ["unresolved", "restored"])
        self.assertIs(r["episodes"][1]["fitAtRestoration"], True)
        self.assertIs(r["episodes"][1]["restoredForPart"], True)
        self.assertEqual(r["comparison"]["room"]["short"], 420 * NS)
        self.assertEqual(r["comparison"]["full"]["n"], 2)

    def test_price(self):
        self.setup_case(price_change=True)
        e = self.ask()["episodes"][0]
        self.assertIsNotNone(e["restored"])
        self.assertIn("price", e["reason"])

    def test_gap(self):
        self.setup_case()
        self.gap("forwards", 85, 120)
        self.assertIn("coverage", self.ask()["episodes"][0]["reason"])
        self.gap("liquidity", 130, 170)
        r = self.ask()
        self.assertEqual(r["comparison"]["full"]["leftCensored"], 1)
        self.assertIsNone(r["episodes"][0]["restored"])
        self.assertGreater(r["comparison"]["room"]["unknown"], 0)

    def test_alias(self):
        self.setup_case(ambiguous=True)
        self.assertEqual(self.ask()["comparison"]["room"]["unknown"], 60 * NS)

    def test_neither(self):
        self.setup_case(short=((60, 4000),))
        r = self.ask()
        self.assertEqual(r["episodes"][0]["first"], "neither")
        self.assertEqual(self.ask(end=str(self.a + 300 * NS))["episodes"][0]["first"], "unresolved")
        with patch.object(self.w, "fork", True):
            self.assertIn("receipt", self.ask()["episodes"][0]["reason"])

    def test_filters_and_cutoff(self):
        r = self.demo()
        note = dict(
            start=self.r["start"],
            end=str(self.a + 450 * NS),
            type="channel",
            key=self.r["channel"],
            origin="manual",
            confidence="confirmed",
            purpose="test",
            exclude=True,
            active=True,
        )
        ev.request(
            self.w,
            dict(
                action="availability", operation="edit", revision=0, node=self.w.cfg["node"], note=note
            ),
        )
        selected = self.ask(filter="tests")
        self.assertEqual(selected["comparison"]["full"], r["comparison"]["full"])
        self.assertEqual(selected["comparison"]["selected"]["n"], 2)
        self.assertEqual(
            self.ask(filter="tests", known=str(r["known"]))["comparison"]["selected"]["n"], 3
        )
        self.assertEqual(r["gross"]["fees"], selected["gross"]["fees"])
        self.assertEqual(selected["expenses"]["net"], r["expenses"]["net"])
        self.assertEqual(selected["comparison"]["room"], r["comparison"]["room"])

    def test_projected_units(self):
        a = live_fields.project_channel(
            dict(
                test_live.ch(),
                spendable_msat=80000000,
                to_us_msat=120000000,
                max_accepted_htlcs=12,
                htlcs=[dict(direction="out", amount_msat=40000000)],
            )
        )
        self.assertEqual(a["slots"], [12, None])
        self.assertEqual(
            waiting.snapshot(a), dict(spendable=80000000, owned=120000000, outstanding=40000000)
        )

    def test_manual_paid(self):
        self.setup_case()
        scope = ev.digest([1, self.w.binding, 1])
        t = self.a + 101 * NS
        with self.m.transaction() as db:
            part = dict(
                source=ev.digest([scope, "channel", "1" * 64]),
                dest=ev.digest([scope, "channel", "2" * 64]),
            )
            d = dict(
                scope=scope,
                job="j",
                part=part,
                actor="operator",
                result="settled",
                receipt="r",
                payment="p",
                actualCost=7000,
            )
            db.execute(
                "insert into decisions(at,ingested,kind,run,body) values(?,?,'job','run',?)",
                (t, t + 1, json.dumps(d)),
            )
            j = dict(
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
            db.execute("insert into own_activity values('journal','j','p',?,?,?)", (t, t, json.dumps(j)))
        r = self.ask()
        self.assertEqual(r["episodes"][0]["first"], "intervention")
        self.assertTrue(r["interventions"][0]["manual"])
        self.assertEqual(r["expenses"]["linkedCost"], 7000)

    def test_manual_competes_before_paid_return(self):
        self.setup_case()
        scope = ev.digest([1, self.w.binding, 1])
        part = dict(
            source=ev.digest([scope, "channel", "1" * 64]), dest=ev.digest([scope, "channel", "2" * 64])
        )
        with self.m.transaction() as db:
            for sec, result in [(101, "prepared"), (225, "settled")]:
                t = self.a + sec * NS
                d = dict(
                    scope=scope,
                    job="j",
                    part=part,
                    actor="operator",
                    result=result,
                    receipt="r",
                    payment="p",
                    actualCost=7000,
                    delivered=40000000,
                )
                db.execute(
                    "insert into decisions(at,ingested,kind,run,body) values(?,?,'job','run',?)",
                    (t, t + 1, json.dumps(d)),
                )
            j = dict(
                src="journal",
                ref="j",
                job="j",
                status="settled",
                payment="p",
                receipt="r",
                at=t,
                amount=40000000,
                fee=7000,
            )
            db.execute("insert into own_activity values('journal','j','p',?,?,?)", (t, t, json.dumps(j)))
        r = self.ask()
        self.assertEqual(r["episodes"][0]["first"], "intervention")
        self.assertEqual(r["episodes"][0]["signals"], ["paid refill"])
        self.assertEqual(sum(m.get("cost", 0) for m in r["interventions"]), 7000)
        self.assertEqual(r["expenses"]["linkedCost"], 7000)

    def test_cutoff_corrected_outcome(self):
        self.setup_case([(120, None, 1, 2, X, "offered")])
        b = int(self.r["end"])
        with self.m.transaction() as db:
            db.execute(
                "update live_parts set status='failed',seen=?,body=json_set(body,'$.status','failed','$.resolution',?,'$.known',?) where id=1",
                (b + 5, b - 1, b + 5),
            )
        earlier = self.ask(known=str(b + 2))
        later = self.ask()
        self.assertEqual(earlier["attempts"][0]["status"], "offered")
        self.assertEqual(later["attempts"][0]["status"], "failed")
        self.assertEqual(earlier["comparison"]["full"], later["comparison"]["full"])
        self.assertIsNone(earlier["expenses"]["net"])

    def test_equal_totals_different_order(self):
        self.setup_case([(190, 215, 2, 3, 39998000, "settled"), (265, 266, 1, 2, X, "failed")])
        first = self.ask()
        self.assertEqual(first["episodes"][0]["first"], "restored")
        with self.m.transaction() as db:
            t = self.a + 100 * NS
            db.execute(
                "update live_parts set first=?,seen=?,body=json_set(body,'$.native',?,'$.receipt',?,'$.resolution',?,'$.known',?) where id=2",
                (t + NS + 1, t + NS + 1, t, t, t + NS, t + NS + 1),
            )
        second = self.ask()
        self.assertEqual(second["episodes"][0]["first"], "attempt")
        for key in ("elapsed", "gross", "outcomes", "reconciliation"):
            self.assertEqual(first[key], second[key])
        self.assertEqual(first["comparison"]["room"], second["comparison"]["room"])
        self.assertEqual(first["movements"], second["movements"])

    def test_pending_before_range(self):
        self.setup_case([(10, 210, 2, 3, 39998000, "settled")])
        r = self.ask(start=str(self.a + 20 * NS))
        self.assertEqual(r["episodes"][0]["reverseParts"], 1)
        self.assertIsNone(r["movements"][0]["quote"])
        self.assertTrue(r["movements"][0]["earlierPending"])
        self.assertEqual(r["reconciliation"]["nodeLive"]["parts"], 0)

    def test_ties_and_partial(self):
        self.setup_case([(240, 241, 1, 2, X, "failed"), (240, 242, 1, 2, X, "failed")])
        r = self.ask()
        self.assertEqual(r["comparison"]["attempts"], 2)
        self.assertEqual(r["comparison"]["timingUnknown"], 2)
        self.assertEqual(r["episodes"][0]["first"], "unresolved")
        with self.m.transaction() as db:
            db.execute("delete from forward_checks where through=?", (self.a + 120 * NS,))
        self.assertIn("coverage", self.ask()["episodes"][0]["reason"])

    def test_no_intervention_visibility(self):
        self.setup_case()
        with self.m.transaction() as db:
            db.execute("delete from poll_spans where name='journal'")
        r = self.ask()
        self.assertEqual(r["episodes"][0]["first"], "unresolved")
        self.assertEqual(r["episodes"][0]["signals"], ["unexplained"])
        self.assertIsNone(r["expenses"]["net"])
        self.assertIsNone(r["rate"])

    def test_prior_wrong_scope(self):
        self.setup_case()
        with self.assertRaises(ValueError):
            ev.request(self.w, self.r | dict(node="wrong"))
        self.assertNotIn("comparison", self.ask(operation="support"))

    def test_unallocated_and_pending(self):
        self.setup_case([(130, None, 1, 2, X, "offered")])
        with self.m.transaction() as db:
            for n in (1, 2):
                at = self.a + (70 + n) * NS
                x = dict(
                    src="payments",
                    at=at,
                    ref=str(n),
                    payment="same",
                    group=n,
                    status="failed" if n == 1 else "settled",
                    fee=1000,
                )
                db.execute(
                    "insert into own_activity values('payments',?,'same',?,?,?)",
                    (str(n), at, at, json.dumps(x)),
                )
        r = self.ask()
        self.assertEqual(r["comparison"]["retryAttempts"], 1)
        self.assertEqual(r["expenses"]["unassigned"], 1000)
        self.assertEqual(r["unresolvedOutcomes"], 1)
        self.assertIsNone(r["expenses"]["net"])
        self.assertEqual(r["episodes"][0]["first"], "unresolved")
