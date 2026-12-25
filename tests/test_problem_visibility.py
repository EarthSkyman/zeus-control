"""Outstanding receipts are independent of the recent activity window."""
import json
import sqlite3
import unittest

import manager
import test_control
import test_lnd


class Problems(unittest.TestCase):
    def backend(self, case):
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.m.handle(dict(action="view"))
        return case.m

    def append(self, service, *jobs):
        with sqlite3.connect(service.home / "control.sqlite") as db:
            db.executemany("INSERT INTO jobs(id,body) VALUES(?,?)",
                           [(job["id"], json.dumps(job)) for job in jobs])
        db.close()

    def test_old_opening_blocks_until_verified_without_resending(self):
        cln = test_control.Commands()
        service = self.backend(cln)
        key = cln.review()
        service.handle(dict(action="execute", id=key))
        self.append(service, *(dict(id=str(n), node="Z", kind="fees", created=n,
                                  status="settled", plan={}, done=1, count=1) for n in range(13)))
        view = service.handle(dict(action="view"))
        self.assertTrue(view["pending"])
        self.assertEqual(len(view["history"]), 13)
        self.assertEqual(view["history"][-1]["id"], key)
        issue, = view["operation_issues"]
        self.assertEqual((issue["scope"],issue["id"],issue["references"]), ("blocking",key,["A"]))
        self.assertIn("Do not resubmit", issue["next_step"])
        with self.assertRaisesRegex(ValueError, key):
            cln.review()
        cln.evidence()
        view = service.handle(dict(action="view"))
        self.assertFalse(view["pending"])
        self.assertEqual(view["operation_issues"], [])
        self.assertEqual(len(view["history"]), 12)
        self.assertEqual(len(cln.sent), 1)

    def test_lnd_unknown_funding_and_close_both_remain_visible(self):
        fixture = test_lnd.LightningFork()
        service = self.backend(fixture)
        fields = dict(node=test_lnd.A, created=1, status="pending", phase="uncertain",
                      done=0, count=1, details=[], message="Unconfirmed")
        self.append(service,
                    dict(fields, id="one", kind="open", plan=dict(legs=[dict(peer=test_lnd.B)])),
                    dict(fields, id="two", kind="close", plan=dict(ids=["missing"],output="test:0")))
        result = service.handle(dict(action="view"))
        self.assertEqual([x["id"] for x in result["operation_issues"]], ["two","one"])
        self.assertTrue(result["pending"])
        self.assertFalse(fixture.x.sent)

    def test_diagnostic_projection_omits_payment_secrets(self):
        snap = test_control.Commands()
        self.backend(snap)
        job = dict(kind="balance", id="job", message="Checking", attempts=[
            dict(source="one", dest="two", route=["secret"], hash="secret")],
            label="secret", preimage="secret", plan={"moves":["secret"]})
        issue = manager.operation_issue(job, snap.s, "isolated")
        self.assertEqual(issue["references"], ["one","two"])
        self.assertNotIn("secret", json.dumps(issue))
        self.assertIn("Do not repeat", issue["next_step"])
        self.assertIn("unsent", manager.operation_guidance(dict(job,queue={"ids":["x"]})))
        self.assertIn("14 msat and 2 ppm", manager.operation_guidance(
            dict(kind="fees",plan=dict(base=14,ppm=2))))
