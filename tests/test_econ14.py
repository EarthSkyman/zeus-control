"""Private ECON-01.4. Use the actual collector and authenticated analysis path."""

import json
import sqlite3
import unittest
from unittest.mock import patch

import test_decisions
import test_econ
from test_econ import NS, X


class Sweeps(unittest.TestCase):
    def prepare(self, sizes=(0,) * 64, missing=False):
        h = test_econ.Comparison()
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.setup_case(
            [(265, 266, 1, 2, None if missing else X, "local_failed" if missing else "failed")]
        )
        h.paid = h.a // NS
        test_decisions.Store.jobs(h, sizes)
        self.h, self.d = h, h.w.decisions
        with h.m.transaction() as db:
            self.d.scope, self.d.revision = db.execute(
                "select scope,rev from decision_state"
            ).fetchone()
            self.d.start = h.a
            db.execute("delete from decision_feeds where name='journal'")
            db.execute("delete from poll_spans where name='journal'")
        h.r.pop("low")
        h.r.pop("high")

    def page(self, sec, more):
        with patch("decision_store.time.time_ns", return_value=self.h.a + sec * NS):
            self.assertEqual(self.d.poll("journal"), more)

    def cycle(self, sec):
        self.page(sec, True)
        self.page(sec + 1, False)

    def intervals(self):
        with self.h.m.transaction(False) as db:
            return [
                tuple((t - self.h.a) // NS for t in r)
                for r in db.execute("select start,through,known from journal_sweeps order by id")
            ]

    def inspect(self, cutoff, covered, reason):
        for opts in ({}, dict(low="50000000", high="150000000")):
            r = self.h.ask(end=str(self.h.a + 280 * NS), known=str(self.h.a + cutoff), **opts)
            feed = next(f for f in r["sources"] if f["source"] == "journal")
            self.assertEqual(int(feed["coveredNs"]), covered * NS)
            self.assertEqual(r["episodes"][0]["first"], reason)
            self.assertTrue(r["episodes"][0]["restored"])

    def test_exact_page_and_cutoff(self):
        self.prepare()
        self.cycle(0)
        self.page(301, True)
        self.inspect(302 * NS - 1, 0, "unresolved")
        self.page(302, False)
        self.cycle(603)
        self.assertEqual(self.intervals(), [(0, 0, 1), (0, 301, 302), (301, 603, 604)])
        self.inspect(302 * NS - 1, 0, "unresolved")
        self.inspect(302 * NS, 280, "restored")

    def test_split_and_earlier_job_write(self):
        self.prepare([1, 513])
        self.cycle(0)
        self.page(301, True)
        self.h.jobs_data[0]["attempts"][0].update(result="settled", fee=7)
        test_decisions.Store.save_job(self.h, 0)
        self.page(302, False)
        self.assertEqual(self.intervals()[-1], (0, 301, 302))
        self.assertEqual(len(test_decisions.Store.evidence(self.h)), 514)
        self.assertFalse(
            any(json.loads(x)["fee"] for x in test_decisions.Store.evidence(self.h).values())
        )
        self.cycle(603)
        self.cycle(905)
        rows = test_decisions.Store.evidence(self.h)
        self.assertEqual(
            (len(rows), sum(json.loads(x)["fee"] or 0 for x in rows.values())), (514, 7)
        )

    def test_failure_breaks_chain_and_recovers(self):
        self.prepare()
        self.cycle(0)
        self.page(301, True)
        with patch("decision_store.journal", side_effect=sqlite3.OperationalError()):
            self.page(302, False)
        self.page(303, False)
        self.cycle(310)
        self.cycle(611)
        self.assertEqual(self.intervals(), [(0, 0, 1), (310, 310, 311), (310, 611, 612)])
        self.inspect(612 * NS, 0, "unresolved")

    def test_busy_page_retains_backlog_and_retries_without_certifying_suffix(self):
        self.prepare()
        self.cycle(0)
        self.page(301, True)
        with patch("decision_store.journal", side_effect=sqlite3.OperationalError("locked")):
            for sec, delay in [(302, 2), (304, 5), (309, 15), (324, None)]:
                self.page(sec, False)
                self.assertEqual(self.d.journal_retry, delay)
                with self.h.m.transaction(False) as db:
                    row = db.execute(
                        "select cursor,backlog,issue from decision_feeds where name='journal'"
                    ).fetchone()
                    self.assertEqual(tuple(row[:2]), ("64", 1))
                    self.assertTrue(row["issue"])
        self.page(624, False)
        self.assertEqual(self.d.journal_retry, 1)
        self.assertEqual(self.intervals(), [(0, 0, 1)])
        self.cycle(625)
        self.assertIsNone(self.d.journal_retry)
        self.assertEqual(self.d.journal_failures, 0)
        self.cycle(926)
        self.assertEqual(self.intervals(), [(0, 0, 1), (625, 625, 626), (625, 926, 927)])

    def test_commit_failure_invalidates_anchor(self):
        self.prepare()
        self.cycle(0)
        self.page(301, True)
        with self.h.m.transaction() as db:
            db.execute(
                "create trigger fail before insert on journal_sweeps begin select raise(abort,'full'); end"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.page(302, False)
        with self.h.m.transaction() as db:
            self.assertEqual(
                tuple(
                    db.execute(
                        "select cursor,backlog from decision_feeds where name='journal'"
                    ).fetchone()
                ),
                ("64", 1),
            )
            db.execute("drop trigger fail")
        self.page(303, False)
        self.cycle(310)
        self.assertEqual(self.intervals(), [(0, 0, 1), (310, 310, 311)])

    def test_session_and_clock_breaks(self):
        self.prepare()
        self.cycle(0)
        self.page(301, True)
        with self.h.m.transaction() as db:
            db.execute("update live_state set session=session+1")
        self.h.w.session += 1
        self.page(302, False)
        self.cycle(310)
        self.cycle(305)
        self.cycle(320)
        self.page(330, True)
        self.page(360, False)
        self.cycle(365)
        self.assertEqual(
            self.intervals(), [(0, 0, 1), (310, 310, 311), (320, 320, 321), (365, 365, 366)]
        )

    def test_invalid_page_and_consent_revision(self):
        self.prepare([0] * 64 + [1])
        self.cycle(0)
        self.page(301, True)
        with sqlite3.connect(self.h.path) as db:
            db.execute("update jobs set body='{}' where id='64'")
        self.page(302, False)
        self.assertEqual(self.intervals(), [(0, 0, 1)])
        test_decisions.Store.save_job(self.h, 64)
        self.page(303, False)
        self.cycle(310)
        with self.h.m.transaction() as db:
            db.execute("update decision_state set rev=rev+1")
        self.d.revision += 1
        self.cycle(320)
        self.cycle(800)
        self.assertEqual(
            self.intervals(), [(0, 0, 1), (310, 310, 311), (320, 320, 321), (800, 800, 801)]
        )

    def test_missing_amount_after_recovery(self):
        self.prepare(missing=True)
        self.cycle(0)
        self.cycle(301)
        self.inspect(302 * NS, 280, "unresolved")
