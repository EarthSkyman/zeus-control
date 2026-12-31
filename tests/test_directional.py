"""Settlement-time accounting via the authenticated availability page."""

import json
import unittest
from unittest.mock import patch

import evidence as ev
import history_recovery
import test_econ
import test_econ11
from live_store import NS


def part(sec, amount, incoming=False, start=None):
    return (start or sec - 1, sec, 2 if incoming else 1, 3 if incoming else 2, amount, "settled")


class Directional(unittest.TestCase):
    def setUp(self):
        self.h = h = test_econ.Comparison()
        h.setUp()
        self.addCleanup(h.doCleanups)

    def read(self, **kw):
        report = self.h.ask(flowOffset=0, **kw)
        f = report["flow"]
        row = next(x for x in f["rows"] if x["key"] == self.h.r["channel"])
        return f, row

    def test_fifo_cross_counterparty_and_unchanged_wait(self):
        h = self.h
        h.setup_case(
            [
                part(10, 60000, True),
                part(20, 50000),
                part(25, 20000),
                part(40, 58000, True),
                part(50, 30000, True),
                part(60, 70000),
            ]
        )
        original = h.ask()
        current = h.ask(flowOffset=0)
        f = current.pop("flow")
        for r in (original, current):
            for k in ("known", "disk"):
                r.pop(k, None)
        self.assertEqual(original["comparison"], current["comparison"])
        self.assertEqual((f["fees"], f["parts"], f["residual"]), (12000, 6, 0))
        self.assertEqual(f["incoming"] - f["outgoing"], 12000)
        _, row = self.read()
        self.assertEqual((row["eligible"], row["offset"], row["remaining"]), (140000, 70000, 70000))
        self.assertEqual([x["msat"] for x in f["ledger"][3]["matches"]], [50000, 10000])
        self.assertEqual(f["ledger"][4]["matches"][0]["elapsed"], 25 * NS)
        empty = next(x for x in f["rows"] if not x["outParts"] + x["inParts"])
        self.assertIsNone(empty["share"])
        self.assertFalse(empty["partial"])
        self.assertNotIn("flow", h.ask(operation="support"))

    def test_carry_cutoff_half_open_overlap_and_later_revision(self):
        h = self.h
        h.setup_case([part(50, 50000, start=10), part(100, 30000, True)])
        scope = ev.digest([1, h.w.binding, 1])
        with h.m.transaction() as db:
            history_recovery.schema(db, scope)
            ref, body, seen = db.execute(
                "select ref,body,seen from live_parts order by seen"
            ).fetchone()
            for i, identity in enumerate((ref, "c:more", "c:later")):
                db.execute(
                    "insert into recovery_evidence values(?,?,'forwards',?,?,'native only',?,?)",
                    (
                        str(i),
                        ev.digest([scope, identity]),
                        identity,
                        seen - 1,
                        body,
                        seen + i * 40 * NS,
                    ),
                )
        f, _ = self.read(
            start=str(h.a + 40 * NS), end=str(h.a + 100 * NS), known=str(h.a + 105 * NS)
        )
        self.assertEqual((f["overlaps"], f["parts"], f["carry"], f["fees"]), (1, 2, 2, 4000))
        self.assertEqual(self.read()[0]["parts"], 4)

    def test_gap_tie_and_unknown_time(self):
        h = self.h
        h.setup_case(
            [
                part(10, 20000),
                part(30, 10000, True),
                part(50, 10000),
                part(50, 9000, True),
                part(70, 6000),
                (74, None, 1, 2, 8000, "settled"),
                part(80, 4000, True),
            ]
        )
        h.gap("liquidity", 19, 21)
        f, row = self.read()
        self.assertEqual((row["offset"], f["untimed"], f["parts"]), (0, 1, 6))
        self.assertTrue(row["partial"])
        self.assertEqual(f["ledger"][2]["outReason"], "unordered tie")
        self.assertEqual(f["ledger"][3]["inReason"], "unordered tie")

    def test_filter_removes_only_selected_leg(self):
        h = self.h
        h.setup_case([part(10, 40000)])
        note = dict(
            start=h.a,
            end=int(h.r["end"]),
            type="channel",
            key=h.r["channel"],
            purpose="test",
            revision=1,
            origin="manual",
            confidence="confirmed",
            exclude=True,
        )
        with patch.object(ev, "effective", return_value=[note]):
            gross, row = self.read()
            filtered, empty = self.read(filter="tests")
        self.assertEqual((row["outgoing"], gross["residual"]), (40000, 0))
        self.assertEqual(
            (empty["outgoing"], filtered["incoming"], filtered["filtered"], filtered["residual"]),
            (0, 42000, 1, 40000),
        )
        self.assertTrue(filtered["ledger"][0]["outHidden"])

    def test_ambiguous_generation_and_missing_amount(self):
        h = self.h
        h.setup_case([part(150, 40000), part(300, 6000, True)], ambiguous=True)
        with h.m.transaction() as db:
            db.execute(
                "update live_parts set body=json_set(body,'$.in_msat',null,'$.fee_msat',null) where ref='c:1'"
            )
        f, row = self.read()
        self.assertEqual((f["unlinked"], f["missing"], f["unknownFees"]), (1, 1, 1))
        self.assertTrue(row["partial"])
        self.assertIsNone(row["share"])

    def test_linked_payment_interrupts_offset(self):
        h = self.h
        h.setup_case([part(30, 50000000), part(180, 30000000, True)])
        test_econ11.prep(h, 110, "settled", native_start=90, settled=105)
        f, row = self.read()
        self.assertEqual((row["offset"], f["fees"]), (0, 4000))
        jobs = [x for x in f["timeline"] if x["kind"] == "linked transfer"]
        self.assertEqual([(x["principal"], x["paid"]) for x in jobs], [(40000000, 7000)])

    def test_release_and_failure_classes(self):
        h = self.h
        h.setup_case(
            [(80, 81, 1, 2, 50000, "failed"), (120, 121, 1, 2, 50000, "local_failed")], lock=True
        )
        f, row = self.read()
        bracket = next(x for x in f["timeline"] if x.get("recovered"))
        self.assertEqual(bracket["signals"], ["temporary lock release"])
        self.assertEqual(
            (bracket["delta"]["owned"], bracket["removed"], row["offset"]), (0, 40000000, 0)
        )
        self.assertEqual([x["kind"] for x in f["ledger"]], ["failed", "local_failed"])

    def test_revision_known_only_after_cutoff(self):
        h = self.h
        h.setup_case([(10, None, 1, 2, 90000, "offered")])
        import live_store as ls

        with h.m.transaction() as db:
            x = json.loads(db.execute("select body from live_parts").fetchone()[0])
            x.update(status="settled", resolution=h.a + 100 * NS, fee_msat=2000)
            ls.accept(db, ls.state(db, h.w.binding), "c:0", x, h.a + 201 * NS, "fixture")
        earlier, _ = self.read(end=str(h.a + 200 * NS), known=str(h.a + 200 * NS))
        self.assertEqual((earlier["parts"], earlier["ledger"][0]["kind"]), (0, "offered"))
        self.assertEqual(self.read(end=str(h.a + 200 * NS))[0]["parts"], 1)

    def test_funding_change_while_in_flight(self):
        h = self.h
        h.setup_case([part(95, 8000, start=50)])
        with h.m.transaction() as db:
            db.execute(
                "update live_channels set body=json_set(body,'$.generation','other') where start>=? and json_extract(body,'$.scid')='1x1x2'",
                (h.a + 60 * NS,),
            )
        f, row = self.read()
        self.assertEqual((row["outgoing"], f["unlinked"], f["fees"]), (0, 1, 2000))
        self.assertFalse(f["ledger"][0]["eligible"])

    def test_interruption_without_payment_and_paged_parts(self):
        h = self.h
        h.setup_case(
            [part(10, 10000), part(60, 5000, True)] + [part(100 + i, 1000) for i in range(45)]
        )
        h.gap("forwards", 30, 33)
        f, row = self.read()
        self.assertEqual((row["offset"], f["records"], len(f["ledger"])), (0, 47, 40))
        next_page = h.ask(flowOffset=40)["flow"]
        self.assertEqual(next_page["rows"], f["rows"])
        self.assertEqual(len(next_page["ledger"]), 7)
        self.assertLess(int(f["ledger"][-1]["at"]), int(next_page["ledger"][0]["at"]))
