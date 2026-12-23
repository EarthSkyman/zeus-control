"""Synthetic economics fixtures. No network or node services."""
import json
import sqlite3
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import economics as eco
from manager import Manager, monitor_rebalance
from test_control import channel, edge


class Forecast(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.m = Manager(home.name, self.fail, lambda: {"id":"Z"}, set(), "")
        self.now = int(time.time())
        self.s = SimpleNamespace(owner="Z", channels={"a":channel("a",90),"b":channel("b",5)},
            edges=[edge()], excluded=set(), info={}, caps={"rebalance":True},
            forward_history=[dict(status="settled",received_time=self.now-300, in_htlc_id=i,
                in_channel="0a",out_channel="0b",out_msat=50000000,fee_msat=25000) for i in range(5)])
        self.s.channels["b"]["policy"] = dict(self.s.channels["b"]["policy"], ppm=500)
        self.m.snapshot = lambda:self.s

    def simulate(self, revision=0):
        return self.m.handle(dict(action="economic_simulate", node="Z", revision=revision))["latest"]

    def save(self, revision=0, enabled=True, **options):
        return self.m.handle(dict(action="economic_save", node="Z", revision=revision, enabled=enabled,
                                  options=dict(eco.DEFAULTS, **options)))

    def test_dedup_and_cost(self):
        self.simulate()
        r = self.simulate()
        self.assertEqual(r["periods"][0]["payments"], 5)
        self.assertEqual(r["periods"][0]["revenue"], 125000)
        self.assertEqual(len(r["offers"]), 1)
        offer = r["offers"][0]
        self.assertEqual(offer["fee"], 20)
        self.assertEqual(offer["net"], offer["gross"]-offer["fee"])
        self.assertEqual(offer["amount"], 53333000)
        self.assertEqual(r["channels"][0]["incoming"], 250125000)

    def test_review_refresh(self):
        offer = self.simulate()["offers"][0]
        r = dict(action="review", args=dict(kind="shift",adaptive=True),
                 economic=dict(offer,node="Z",revision=0))
        result = self.m.handle(r)
        self.assertEqual(result["plan"]["rounds"],1)
        self.assertEqual(result["plan"]["maxfee"], offer["fee"])
        self.s.channels["b"]["spend"] = 80000000
        with self.assertRaisesRegex(ValueError, "changed"):
            self.m.handle(r)

    def test_limits(self):
        for rev, options in enumerate([dict(ppm=0),dict(fee=0),dict(daily=0),dict(weekly=0),
                                       dict(evidence=100),dict(minimum=90000)]):
            self.save(rev,**options)
            self.assertFalse(self.simulate(rev+1)["offers"])

    def test_exclusion(self):
        self.s.excluded.add("B")
        self.assertFalse(self.simulate()["offers"])
        self.s.excluded.clear()
        self.s.channels["b"]["htlcs"]=1
        self.assertFalse(self.simulate()["offers"])

    def test_current_price_caps_historical_yield(self):
        self.s.channels["b"]["policy"].update(ppm=0,base=0)
        self.assertFalse(self.simulate()["offers"])

    def test_natural_refill(self):
        self.s.forward_history += [dict(f,in_channel="0b",out_channel="0a") for f in self.s.forward_history]
        self.assertFalse(self.simulate()["offers"])

    def test_unusable_records_and_duplicates(self):
        self.s.forward_history += [dict(status="failed"),dict(status="settled"),self.s.forward_history[0]]
        r=self.simulate()
        self.assertEqual((r["skipped"],r["periods"][0]["payments"]),(1,5))

    def test_budget_and_cooldown(self):
        self.simulate()
        attempt=dict(result="settled",amount=1000000,fee=4000,at=self.now-100,
                     route=[dict(channel="0a"),dict(channel="0b")])
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            db.execute("INSERT INTO jobs VALUES (?,?)", ("j",json.dumps(dict(node="Z",kind="shift",
                       status="partial",attempts=[attempt,dict(attempt,result="failed")]))))
        r=self.simulate()
        self.assertEqual(r["remaining"],96000)
        self.assertFalse(r["offers"])
        self.assertEqual(r["channels"][1]["paid"],4000)
        self.save(cooldown=0)
        self.assertTrue(self.simulate(1)["offers"])

    def test_isolation_and_expiry(self):
        self.simulate()
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            self.assertFalse(eco.dashboard(db,"other",self.now)["history"])
            self.assertEqual(eco.observed(db,"other",self.now,30)[1][0]["payments"],0)
            eco.prune(db,db.execute("SELECT MAX(at) FROM economic_samples").fetchone()[0]+eco.KEEP+1)
            for name in ("economic_runs","economic_events"):
                self.assertEqual(db.execute("SELECT COUNT(*) FROM "+name).fetchone()[0],0)

    def test_no_payment_or_simple_profile_on_tick(self):
        self.save()
        tick=lambda:monitor_rebalance(self.m.home,"Z",lambda:self.m)
        with patch("economics.time.time",return_value=self.now+5):
            tick()
            tick()
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM economic_runs").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],0)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='rebalance_profiles'").fetchone())
        self.save(1,False)
        monitor_rebalance(self.m.home,"Z",lambda:self.fail("disabled tick"))

    def test_invalid_changes(self):
        for options in [dict(days=181),dict(interval=True),dict(maximum=1),dict(other=10)]:
            with self.assertRaises(ValueError):
                self.save(**options)
        self.save()
        with self.assertRaises(ValueError):
            self.save()

    def test_synthetic_cases(self):
        results=eco.scenarios(eco.DEFAULTS)
        self.assertGreater(results[0]["net"],0)
        self.assertFalse(any(x["net"] for x in results[1:]))

    def test_walk_forward(self):
        clock = patch("economics.time.time", return_value=self.now)
        clock.start()
        self.addCleanup(clock.stop)
        # A future burst cannot affect the forecast made at the cut.
        early = self.now-37*eco.DAY
        self.s.forward_history=[dict(status="settled",received_time=early,in_channel="0a",out_channel="0b",
                                    out_msat=150000000,fee_msat=0)]
        initial = self.simulate()["replay"]
        self.assertEqual(initial["windows"],1)
        self.assertEqual(initial["error"],7000000)
        self.s.forward_history.append(dict(self.s.forward_history[0],received_time=self.now-1,out_msat=8000000))
        result = self.simulate()["replay"]
        self.assertEqual((result["error"],result["baseline"]), (1000000,8000000))

    def test_revision_invalidates_previous_payment_review(self):
        offer = self.simulate()["offers"][0]
        result = self.m.handle(dict(action="review", args=dict(kind="shift",adaptive=True),
                                    economic=dict(offer,node="Z",revision=0)))
        self.save(enabled=False,weekly=0)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.m.handle(dict(action="execute",id=result["id"]))

    def test_pending_open_prevents_background_sampling(self):
        self.save()
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            db.execute("INSERT INTO jobs VALUES (?,?)", ("j",json.dumps(dict(status="pending",kind="open"))))
        monitor_rebalance(self.m.home,"Z",lambda:self.fail("pending operation"))

    def test_no_backfill_or_raw_payment_material(self):
        self.s.forward_history.append(dict(self.s.forward_history[0],received_time=self.now-eco.KEEP-1))
        self.s.forward_history[0]["payment_hash"]="MUST-NOT-BE-SAVED"
        self.simulate()
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM economic_events").fetchone()[0],5)
            self.assertNotIn("MUST-NOT-BE-SAVED",str(list(db.iterdump())))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM economic_samples").fetchone()[0],1)
            eco.prune(db,self.now+eco.KEEP+1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM economic_samples").fetchone()[0],0)

    def automatic(self, **kw):
        self.m.sync = lambda info: True
        return self.m.handle(dict(dict(action="economic_save", node="Z", revision=0, mode="automatic",
                                     authorize_payments=True, options=eco.DEFAULTS), **kw))

    def test_explicit_authorization_and_modes(self):
        for bad in (dict(authorize_payments=False), dict(mode="on"), dict(mode=2)):
            with self.assertRaises(ValueError):
                self.automatic(**bad)
        self.assertEqual(self.save()["mode"], "simulation")
        self.assertEqual(self.save(1,False)["mode"], "off")

    def test_simple_and_advanced_cannot_both_spend(self):
        import test_control
        request = dict(action="save_rebalance_profile", node="Z", revision=0,
                       profile=test_control.Commands.simple_profile(self), authorize_payments=True)
        self.automatic()
        with self.assertRaisesRegex(ValueError, "Advanced"):
            self.m.handle(request)
        self.m.handle(dict(action="stop_advanced",node="Z"))
        self.m.handle(request)
        with self.assertRaisesRegex(ValueError, "Simple"):
            self.automatic(revision=2)

    def test_background_payment_and_reconciliation(self):
        self.automatic()
        calls = []
        def rpc(method, **params):
            calls.append(method)
            if method == "invoice":
                return dict(payment_hash="test",payment_secret="test",bolt11="test")
            if method == "listsendpays":
                if calls.count(method) == 1:
                    return dict(payments=[])
                return dict(payments=[dict(payment_hash="test",status="complete",destination="Z",
                                           amount_msat=53333000,amount_sent_msat=53333020)])
            if method == "listinvoices":
                return dict(invoices=[dict(payment_hash="test",status="paid",amount_received_msat=53333000)])
            self.assertIn(method, ("sendpay","waitsendpay"))
            return {}
        self.m.rpc = rpc
        tick = lambda: monitor_rebalance(self.m.home, "Z", lambda:self.m)
        self.assertEqual(tick()["status"],"pending")
        self.m.handle(dict(action="stop_advanced", node="Z"))
        tick()
        tick()
        result = self.m.handle(dict(action="economic_status", node="Z"))
        self.assertEqual(result["mode"],"off")
        self.assertEqual(result["payments"][0]["fee"],20)
        self.assertEqual(calls.count("sendpay"),1)

    def test_stop_before_send(self):
        self.automatic()
        def rpc(method, **params):
            self.assertEqual(method,"invoice")
            self.m.handle(dict(action="stop_advanced", node="Z"))
            return dict(payment_hash="test",payment_secret="test",bolt11="test")
        self.m.rpc = rpc
        result=monitor_rebalance(self.m.home, "Z", lambda:self.m)
        self.assertEqual(result["fee"],0)

    def test_automatic_hold(self):
        self.automatic()
        self.s.forward_history=[]
        monitor_rebalance(self.m.home,"Z",lambda:self.m)
        status=self.m.handle(dict(action="economic_status",node="Z"))
        self.assertEqual(status["payments"],[])
        self.assertEqual(status["latest"]["offers"],[])

    def test_automatic_rechecks_forecast_and_claims_interval(self):
        state = self.automatic()
        self.assertEqual(state["mode"],"automatic")
        reads = []
        def snapshot():
            reads.append(1)
            if len(reads)>1:
                self.s.channels["b"]["spend"] = 80000000
            return self.s
        self.m.snapshot = snapshot
        with self.assertRaisesRegex(ValueError, "changed"):
            monitor_rebalance(self.m.home,"Z",lambda:self.m)
        monitor_rebalance(self.m.home,"Z",lambda:self.fail("duplicate tick"))
        self.assertEqual(self.m.handle(dict(action="economic_status", node="Z"))["payments"],[])

    def test_market_history(self):
        def stats(days=30,mode="all"):
            return self.m.handle(dict(action="market_statistics",node="Z",days=days,mode=mode))
        self.assertIsNone(stats()["total"]["success"])
        def part(amount,fee,**extra):
            return dict(dict(result="settled",route=[dict(channel="0a"),dict(channel="0b")],
                             amount=amount,fee=fee,at=self.now-10),**extra)
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            def add(name,attempts,**extra):
                job=dict(dict(node="Z",kind="shift",created=self.now-100,status="partial",attempts=attempts),**extra)
                db.execute("INSERT INTO jobs VALUES (?,?)",(name,json.dumps(job)))
            add("simple",[part(1000000,100),part(3000000,0),part(1,90,result="failed")],schedule_revision=1)
            add("manual",[part(1000000,200,at=None),part(1,1,result="prepared")])
            add("old",[part(1000000,800,at=self.now-40*eco.DAY,route=[dict(channel="old")])],advanced_revision=1)
            add("other",[part(1,1)],node="other")
            add("review",[part(1,1)],status="review")
        report=stats()
        self.assertEqual(report["total"],stats()["total"])
        self.assertEqual((report["approximate"],report["unknown"]),(1,1))
        self.assertEqual(len(report["channels"]),1)
        c=report["channels"][0]
        self.assertEqual(c,dict(report["total"],scid="0b"))
        self.assertEqual((c["real"],c["cost"],c["net"],c["median"],c["p90"]),(500,60,440,100,200))
        self.assertEqual((c["samples"],c["failed"],c["success"]),(3,1,75))
        simple=stats(mode="simple")["total"]
        self.assertEqual((simple["fees"],simple["median"],simple["cost"]),(100,50,25))
        self.assertEqual(stats(mode="manual")["total"]["fees"],200)
        self.assertEqual(stats(180,"advanced")["total"]["fees"],800)
        self.assertEqual(len(stats(180)["channels"]),2)
        with self.assertRaises(ValueError):
            stats(200)
        with self.assertRaises(ValueError):
            stats(mode="unknown")

    def test_fee_market(self):
        self.s.edges = [
            dict(edge("C","B","cb",10),base_fee_millisatoshi=1000,amount_msat=900000000),
            dict(edge("D","B","db",30),htlc_maximum_msat=50000000),
            edge("B","E","be",45),edge("Z","B","zb",1000),edge("B","Z","bz",999),
            dict(edge("X","B"),public=False),dict(edge("Y","B"),active=False)]
        self.s.channels["b"]["policy"]["ppm"]=10
        result=eco.fee_market(self.s)
        b=result["rows"][1]
        self.assertEqual((b["inbound"],b["outbound"],b["lower"],b["upper"]),(20,45,15,25))
        self.assertEqual((b["weighted"],b["rank"],b["offers"]),(10,25,2))
        self.assertEqual((b["effective10000"],b["effective100000"]),(70.5,20))
        self.assertIsNone(b["effective1000000"])
        self.assertIsNone(result["rows"][0]["rank"])
        self.s.channels["parallel"]=dict(self.s.channels["b"],id="parallel")
        self.assertEqual(eco.fee_market(self.s)["total"]["offers"],2)

    def test_fee_collection_without_schedules(self):
        self.simulate()
        tick=lambda:eco.collect_fees(self.m.home,"Z",lambda:self.m)
        with patch("economics.time.time",return_value=self.now):
            tick()
            eco.collect_fees(self.m.home,"Z",lambda:self.fail("same hour"))
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            report=eco.fee_series(db,"Z","b",self.now-86400,self.now)
            self.assertEqual(report["count"],1)
            self.assertEqual(report["points"][0]["own"],500)
            self.assertEqual(eco.fee_series(db,"other","b",0,self.now)["count"],0)
            future=self.now+eco.KEEP+1
            eco.record_fees(db,"Z",eco.fee_market(self.s),future)
            self.assertEqual(db.execute("SELECT min(at) FROM fee_history").fetchone()[0],future)
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0],0)
