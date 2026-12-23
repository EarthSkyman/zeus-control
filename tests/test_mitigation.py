"""Full scheduler only. Synthetic multi-channel journal and native responses."""
import time
import unittest

import manager
import test_control


class Mitigation(unittest.TestCase):
    def setUp(self):
        f = self.f = test_control.Commands()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.adaptive_fixture(13)
        self.ids = f.args["ids"]
        self.args = dict(f.args, mitigation=dict(minimum=5, proven_only=False))
        self.now = int(time.time())

    def outcome(self, ids, age, codes=None):
        at = self.now - age
        legs = [dict(peer=self.f.s.channels[k]["peer"]) for k in ids]
        return dict(kind="splice", node=self.f.s.owner, started=at, plan=dict(replacements=legs),
                    status="settled" if codes is None else "failed", recovered_at=at,
                    phase="verified" if codes is None else "aborted", abort_peers=codes or {})

    def plan(self, rows=(), **changes):
        return manager.plan(self.f.s, dict(self.args, **changes), rows)

    def execute(self, n):
        q = self.f.m.handle(dict(action="review", args=dict(self.args, ids=self.ids[:n])))
        return dict(action="execute", id=q["id"], groups=q["plan"]["groups"],
                    fallback=False, extra_fees=True, skip_verified=True)

    def test_persistent_evidence_and_opt_out(self):
        old = self.outcome(self.ids[:6], 1000000)
        refusal = self.outcome(self.ids, 800000, {"A":"incompatible"})
        rows = [old, refusal, dict(old, node="other", started=self.now)]
        p = self.plan(rows)
        self.assertEqual(p["groups"], [5,7])
        self.assertEqual(p["cohorts"], ["proven","unknown"])
        self.assertEqual(p["ids"], self.ids[1:])
        self.assertEqual(p["max_transactions"], 2)
        self.assertEqual(self.plan(rows, mitigation=dict(minimum=5, proven_only=True))["ids"], self.ids[1:6])
        self.assertEqual(manager.plan(self.f.s, self.f.args, rows)["ids"], self.ids)
        rows.append(self.outcome(self.ids[:2], 100))
        self.assertEqual(self.plan(rows)["groups"], [6,7])

    def test_timeout_and_reliability(self):
        slow = self.outcome(self.ids[:12], 90000, {"A":"timeout"})
        p = self.plan([slow], ids=self.ids[:12])
        self.assertEqual(p["groups"], [6,6])
        self.assertEqual(p["ids"][-1], self.ids[0])
        self.assertEqual(self.plan([dict(slow,started=0)], ids=self.ids[:12])["groups"], [12])

    def test_strict_and_invalid_options(self):
        for changes in (dict(fallback=True), dict(mitigation=None), dict(ids=self.ids[:4]),
                        dict(partial=False,adaptive=False), dict(ids=self.ids[:2],adaptive=False),
                        dict(mitigation=dict(minimum=1, proven_only=True)),
                        dict(mitigation=dict(minimum=5, proven_only=1))):
            with self.assertRaises(ValueError):
                self.plan(**changes)
        self.assertEqual(self.plan(ids=self.ids[:5],partial=False,adaptive=False)["minimum"],5)
        self.assertEqual(self.plan(mitigation=dict(minimum=8,proven_only=False))["groups"], [12])

    def test_narrowed_before_first_dispatch(self):
        cmd = self.execute(5)
        self.f.s.channels[self.ids[0]]["online"] = False
        with self.assertRaisesRegex(ValueError, "minimum"):
            self.f.m.handle(cmd)
        self.assertFalse(self.f.sent)

    def test_retry_respects_minimum(self):
        self.f.m.handle(self.execute(5))
        self.f.codes = {"A":"refused"}
        self.f.adaptive_tick()
        self.assertEqual(len(self.f.sent),1)

    def test_retry_at_minimum(self):
        self.f.m.handle(self.execute(6))
        self.f.codes = {"A":"refused"}
        self.f.adaptive_tick()
        self.assertEqual([(m,len(p["ids"])) for m,p in self.f.sent],
                         [("wallet_batch",6),("wallet_batch",5)])

    def test_timeout_reduces_retry_without_extra_group(self):
        self.f.m.handle(self.execute(12))
        self.f.codes = {"A":"timeout"}
        self.f.adaptive_tick()
        self.assertEqual([p["ids"] for _,p in self.f.sent], [self.ids[:12],self.ids[1:7]])

    def test_queue_skips_shrunken_group(self):
        self.f.m.handle(self.execute(13))
        for key in self.ids[-2:]:
            self.f.s.channels[key]["online"] = False
        self.f.codes = {"A":"refused"}
        self.f.adaptive_tick()
        self.assertEqual([p["ids"] for _,p in self.f.sent], [self.ids[:7],self.ids[1:7]])
