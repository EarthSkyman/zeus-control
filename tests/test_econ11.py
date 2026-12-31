"""Authenticated, disposable single-node timing and cost regressions."""

import unittest, json, time
from unittest.mock import patch
import test_econ as fixture
from test_econ import X, NS
import evidence as ev


def at(h, sec):
    return h.a + sec * NS


def prep(h, sec, result="prepared", actor="operator", native_start=None, settled=None):
    scope = ev.digest([1, h.w.binding, 1])
    part = dict(
        source=ev.digest([scope, "channel", "1" * 64]), dest=ev.digest([scope, "channel", "2" * 64])
    )
    t = at(h, sec)
    d = dict(scope=scope, job="j", part=part, actor=actor, result=result, receipt="r", payment="p")
    if result == "settled":
        d.update(actualCost=7000, delivered=40000000)
    with h.m.transaction() as db:
        db.execute(
            "insert into decisions(at,ingested,kind,run,body) values(?,?,'job','run',?)",
            (t, t + 1, json.dumps(d)),
        )
        if native_start is not None:
            start = at(h, native_start)
            for src in ("journal", "payments"):
                row = dict(
                    src=src, ref=src, status="settled", payment="p", at=start, amount=40000000, fee=7000
                )
                if src == "journal":
                    row.update(job="j", receipt="r", at=t - 1)
                else:
                    row.update(settledAt=at(h, settled), group=1, part=0)
                db.execute(
                    "insert into own_activity values(?,?,'p',?,?,?)",
                    (src, src, row["at"], t + 2, json.dumps(row)),
                )


class Corrections(unittest.TestCase):
    setUp = fixture.Comparison.setUp
    start = fixture.Comparison.start
    req = fixture.Comparison.req
    bracket = fixture.Comparison.bracket
    setup_case = fixture.Comparison.setup_case
    ask = fixture.Comparison.ask

    def window(self, a=0, b=3900, **kw):
        return self.ask(start=str(at(self, a)), end=str(at(self, b)), **kw)

    def test_journal_cutoff(self):
        self.setup_case()
        with self.m.transaction() as db:
            db.execute("update poll_spans set stop=start where name='journal'")

        def query(t, offset=0):
            return self.window(b=280, known=str(at(self, t)), offset=offset)

        before = query(281)
        with self.m.transaction() as db:
            ev.record_poll(db, "journal", 1, 1, at(self, 300), True)
        pinned = query(281)
        self.assertEqual(pinned["comparison"]["full"], before["comparison"]["full"])
        self.assertEqual(query(281, 25)["comparison"]["full"], before["comparison"]["full"])
        self.assertEqual(pinned["episodes"][0]["first"], "unresolved")
        self.assertIsNone(pinned["expenses"]["net"])
        self.assertEqual(query(301)["episodes"][0]["first"], "restored")
        with self.m.transaction() as db:
            for t in range(600, 3901, 300):
                ev.record_poll(db, "journal", 1, 1, at(self, t), True)
        self.assertEqual(query(281)["episodes"][0]["first"], "unresolved")
        self.assertEqual(query(901)["episodes"][0]["first"], "restored")

    def test_payment_cutoff_and_gap(self):
        self.setup_case()
        with self.m.transaction() as db:
            db.execute("update poll_spans set stop=? where name!='payments'", (at(self, 240),))
        r = self.window(b=240, known=str(at(self, 241)))
        source = next(f for f in r["sources"] if f["source"] == "payments")
        self.assertGreater(int(source["unknownNs"]), 0)
        self.assertIsNone(r["expenses"]["net"])
        with self.m.transaction() as db:
            db.execute("update poll_spans set stop=? where name='payments'", (at(self, 100),))
            ev.record_poll(db, "payments", 1, 1, at(self, 120), True)
            ev.record_poll(db, "payments", 1, 1, at(self, 125), True)
        self.assertEqual(self.ask()["episodes"][0]["first"], "unresolved")

    def paid(self):
        self.setup_case(short=((60, 180),))
        prep(self, 183, "settled", "scheduler", 10, 171)

    def test_resolution_windows(self):
        self.paid()
        for a, b in [(0, 3900), (30, 3900), (0, 181), (30, 181)]:
            with self.subTest(a=a, b=b):
                r = self.window(a, b)
                self.assertEqual(r["episodes"][0]["first"], "unresolved")
                c = r["expenses"]
                self.assertEqual((c["nodeGross"], c["linkedCost"]), (7000, 7000))
                self.assertEqual(c["lightning"]["transfers"], 1)
                self.assertTrue(c["net"] is None or int(c["net"]["numerator"]) < 0)
                (action,) = r["interventions"]
                self.assertEqual(
                    (int(action["at"]), int(action["recordedAt"])), (at(self, 171), at(self, 183))
                )
        self.assertEqual(
            [self.window(a, b)["expenses"]["nodeGross"] for a, b in [(0, 171), (171, 181), (181, 3900)]],
            [0, 7000, 0],
        )

    def test_midnight(self):
        midnight = int(time.time() // 86400) * 86400 - 86400
        with patch.object(time, "time", return_value=midnight + 3950 - 150):
            self.paid()
            self.assertEqual(self.window(0, 150)["expenses"]["nodeGross"], 0)
            self.assertEqual(self.window(150, 3900)["expenses"]["nodeGross"], 7000)

    def test_late_link(self):
        self.paid()
        r = self.window(30, 181, known=str(at(self, 182)))
        self.assertFalse(r["interventions"])
        self.assertIsNone(r["expenses"]["net"])
        self.assertEqual(r["expenses"]["nodeGross"], 0)
        with self.m.transaction() as db:
            db.execute("delete from own_activity where src='journal'")
        r = self.window(30, 181)
        self.assertIsNone(r["expenses"]["net"])
        self.assertEqual(r["expenses"]["unassigned"], 7000)
        self.assertEqual(r["episodes"][0]["first"], "unresolved")

    def test_unlinked(self):
        self.paid()
        with self.m.transaction() as db:
            db.execute("delete from decisions")
            db.execute("delete from own_activity where src='journal'")
        r = self.window(30, 181)
        self.assertEqual(r["episodes"][0]["first"], "unresolved")
        self.assertEqual(r["expenses"]["nodeGross"], 7000)
        self.assertIsNone(r["expenses"]["net"])

    def test_journal_only(self):
        self.paid()
        with self.m.transaction() as db:
            db.execute("delete from own_activity where src='payments'")
        r = self.ask()
        self.assertTrue(r["expenses"].get("timingUncertain"))
        self.assertIsNone(r["expenses"]["net"])
        self.assertEqual(r["episodes"][0]["first"], "unresolved")

    def test_manual(self):
        self.setup_case()
        for sec, expected in [(60, "unresolved"), (240, "unresolved"), (101, "intervention")]:
            with self.subTest(sec=sec):
                with self.m.transaction() as db:
                    db.execute("delete from decisions")
                prep(self, sec)
                r = self.ask()
                self.assertEqual(r["episodes"][0]["first"], expected)
                self.assertEqual(len(r["interventions"]), 1)
                self.assertEqual(r["expenses"]["nodeGross"], 0)

    def note(self, start=0, kind="channel"):
        self.setup_case([(100, 101, 1, 2, X, "failed")])
        src = ev.digest([ev.digest([1, self.w.binding, 1]), "funding", "1" * 64 + ":0"])
        key = src if kind == "channel" else "03" + "c" * 64
        if kind == "owner":
            with self.m.transaction() as db:
                db.execute(
                    "update live_channels set body=json_set(body,'$.peer',?) where json_extract(body,'$.scid')='1x1x1'",
                    (key,),
                )
        note = dict(
            start=str(at(self, start)),
            end=self.r["end"],
            type=kind,
            key=key,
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
        return src

    def test_pair(self):
        src = self.note()
        base = self.ask(other=src)
        for mode in ("excluded", "tests"):
            r = self.ask(other=src, filter=mode)
            c = r["comparison"]
            self.assertEqual(c["full"]["counts"]["attempt"], 1)
            self.assertEqual(c["selected"]["n"], 0)
            self.assertIsNone(c["selected"]["lower"])
            self.assertIsNone(c["selected"]["upper"])
            self.assertEqual(c["room"], base["comparison"]["room"])
            self.assertEqual(r["expenses"], base["expenses"])
            self.assertEqual(self.ask(filter=mode)["comparison"]["selected"]["n"], 1)
        self.assertEqual(self.ask(other=src)["comparison"], base["comparison"])

    def test_mid_episode(self):
        r = self.ask(other=self.note(90), filter="excluded")
        self.assertEqual(r["comparison"]["selected"]["counts"]["unresolved"], 1)

    def test_owner(self):
        src = self.note(kind="owner")
        self.assertEqual(self.ask(other=src, filter="owned")["comparison"]["selected"]["n"], 0)
        self.assertEqual(self.ask(filter="owned")["comparison"]["selected"]["n"], 1)

    def test_absent(self):
        self.setup_case()
        r = self.ask(other="f" * 64)
        self.assertEqual(r["comparison"]["selected"]["n"], 0)
        self.assertEqual(int(r["episodes"][0]["restored"]), at(self, 240))

    def test_tied_pages(self):
        self.setup_case([(265, 266, 1, 2, x, "failed") for x in [X] * 25 + [140000000]])
        r = self.ask()
        self.assertEqual(r["episodes"][0]["first"], "unresolved")
        self.assertIn("tie", r["episodes"][0]["reason"])
        self.assertEqual(r["comparison"]["ties"], 26)
        second = self.ask(offset=25)
        self.assertEqual(r["comparison"], second["comparison"])
        self.assertFalse(second["attempts"][0]["fitsBefore"])

    def test_tied_reversed(self):
        self.setup_case([(265, 266, 1, 2, x, "failed") for x in (140000000, X)])
        r = self.ask()
        self.assertEqual(r["comparison"]["ties"], 2)
        self.assertEqual(r["episodes"][0]["first"], "unresolved")
        self.assertIn("tie", r["episodes"][0]["reason"])
        self.assertEqual(int(r["episodes"][0]["restored"]), at(self, 240))

    def test_distinct(self):
        self.setup_case([(265, 267, 1, 2, X, "failed"), (266, 267, 1, 2, 140000000, "failed")])
        self.assertEqual(self.ask()["episodes"][0]["first"], "restored")

    def test_competing_tie(self):
        self.setup_case([(101, 103, 1, 2, X, "failed")])
        prep(self, 101)
        self.assertEqual(self.ask()["episodes"][0]["first"], "unresolved")

    def test_conflicting_journal(self):
        self.paid()
        with self.m.transaction() as db:
            db.execute("update own_activity set body=json_set(body,'$.fee',123) where src='journal'")
        r = self.window(30, 181)
        self.assertEqual(r["expenses"]["unassigned"], 7000)
        self.assertIsNone(r["expenses"]["net"])
        self.assertEqual(r["episodes"][0]["first"], "unresolved")

    def test_missing_identity(self):
        self.paid()
        with self.m.transaction() as db:
            db.execute("delete from own_activity where src='journal'")
            db.execute("update own_activity set payment=null,body=json_set(body,'$.payment',null)")
        r = self.window(30, 181)
        self.assertEqual(r["expenses"]["unassigned"], 7000)
        self.assertIsNone(r["expenses"]["net"])
        self.assertEqual(r["episodes"][0]["first"], "unresolved")

    def test_same_size_tie(self):
        self.setup_case([(265, 266, 1, 2, X, "failed")] * 2)
        r = self.ask()
        self.assertEqual(r["comparison"]["ties"], 2)
        self.assertEqual(r["episodes"][0]["first"], "restored")

    def test_pending_created_before_range(self):
        self.paid()
        with self.m.transaction() as db:
            db.execute("delete from decisions")
            db.execute("delete from own_activity where src='journal'")
            db.execute(
                "update own_activity set body=json_set(body,'$.status','pending','$.settledAt',null)"
            )
        r = self.window(30, 181)
        self.assertIsNone(r["expenses"]["net"])
        self.assertEqual(r["episodes"][0]["first"], "unresolved")

    def test_decision_without_projections(self):
        self.paid()
        with self.m.transaction() as db:
            db.execute("delete from own_activity")
        r = self.ask()
        self.assertIsNone(r["expenses"]["net"])
        self.assertEqual(r["expenses"]["unassigned"], 7000)
        self.assertEqual(r["episodes"][0]["first"], "unresolved")
