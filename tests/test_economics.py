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

    def test_data_exclusions(self):
        import zlib
        peer="03"+"a"*64
        self.s.channels["a"].update(peer=peer,alias="Second node")
        def read(kind="forward"):
            return self.m.handle(dict(action="transaction_history",node="Z",kind=kind))
        save=dict(action="save_data_exclusions",node="Z",revision=0,peers=[peer])
        self.assertEqual(read()["count"],5)
        for bad in (dict(node="other"),dict(peers=["invalid"]),dict(revision=True)):
            with self.assertRaises(ValueError):
                self.m.handle(dict(save,**bad))
        self.m.handle(save)
        with self.assertRaises(ValueError):
            self.m.handle(save)
        event=self.s.forward_history[0]
        self.s.forward_history.extend([dict(event,in_channel="0b",out_channel="new"),
            dict(event,in_channel="old",out_channel="0b"),dict(event,in_channel="unknown",out_channel="0b"),
            dict(event,status="failed")])
        self.s.channels["new"]=dict(self.s.channels["a"],scid="new")
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            self.assertEqual(eco.data_filter(db,"Z")["peers"],[peer])
            self.assertEqual(eco.data_filter(db,"other")["peers"],[])
            graph=dict(edges={"old":[peer,"Z",1000]},nodes={peer:dict(alias="Old alias")})
            db.execute("INSERT INTO network_maps VALUES(?,?,?)",("Z",self.now-500,zlib.compress(json.dumps(graph).encode())))
            part=dict(result="settled",amount=1500,fee=5,route=[dict(id=peer,channel="elsewhere")])
            job=dict(node="Z",kind="balance",status="partial",created=self.now-10,
                     attempts=[part,dict(part,result="failed")])
            db.execute("INSERT INTO jobs VALUES (?,?)",("one",json.dumps(job)))
        log=read()
        self.assertEqual((log["hidden"],log["count"],log["fees"]),(7,1,25000))
        self.assertEqual(sum(p.get("events",0) for p in log["chart"]["points"]),1)
        for kind in ("failures","rebalance","failed_rebalance"):
            self.assertEqual(read(kind)["hidden"],1)
        self.assertIsNone(read("maps")["exclusions"])
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM economic_events").fetchone()[0],8)
        self.m.handle(dict(save,revision=1,peers=[]))
        self.assertEqual(read()["count"],8)
        self.assertEqual(read("rebalance")["count"],1)

    def test_history_archives(self):
        def read(kind,**extra):
            return self.m.handle(dict(action="transaction_history",node="Z",kind=kind,**extra))
        self.simulate()
        self.assertIn("0a",read("balances")["rows"][0]["values"])
        self.assertIn("volume",read("forecasts")["rows"][0]["values"])
        self.assertFalse(read("maps")["rows"])
        self.s.forward_history.append(dict(status="failed",received_time=self.now-10,in_channel="0a",out_channel="0b"))
        self.assertEqual(read("failures")["count"],1)
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            eco.record_fees(db,"Z",eco.fee_market(self.s),self.now-10)
            db.execute("INSERT INTO network_maps VALUES(?,?,?)",("Z",self.now-2,b"private"))
        self.assertEqual(read("maps")["rows"],[dict(at=self.now-2,values={})])
        self.assertEqual(read("prices",channel="a")["rows"][0]["values"]["scid"],"0a")
        self.assertIn("10000",read("network")["rows"][0]["values"])

    def test_chart_and_global_sort(self):
        def read(**args):
            return self.m.handle(dict(dict(action="transaction_history",node="Z",kind="forward",days=7,hours=1),**args))
        self.s.forward_history=[dict(self.s.forward_history[0],in_htlc_id=i,received_time=self.now-300-i,
             fee_msat=i,out_msat=1000+i,in_channel="0a" if i else "0b") for i in range(45)]
        self.s.forward_history.append(dict(self.s.forward_history[0],received_time=self.now-3700,fee_msat=91))
        log=read(sort="fee")
        self.assertEqual(log["rows"][0]["fee"],91)
        self.assertEqual(read(sort="fee",desc=False)["rows"][0]["fee"],0)
        self.assertEqual(read(sort="fee",page=2)["rows"][0]["fee"],15)
        self.assertEqual(read(sort="incoming",aliases={"0a":"Alpha","0b":"Zulu"})["rows"][0]["path"][0],"0b")
        points=log["chart"]["points"]
        self.assertEqual(len(points),168)
        self.assertEqual(points[-1]["events"],45)
        self.assertEqual(points[-2]["fee"],91)
        self.assertAlmostEqual(points[-1]["ppm"],990*1000000/45990)
        self.assertEqual(read(sort="amount",page=2,until=log["until"])["chart"],log["chart"])
        for bad in (dict(sort="hash"),dict(hours=0),dict(days=181),dict(desc=1)):
            with self.assertRaises(ValueError):
                read(**bad)

    def test_local_calendar_history(self):
        from datetime import datetime
        def epoch(iso):
            return int(datetime.fromisoformat(iso).timestamp())
        # Local midnight in Zagreb changes UTC offset across both DST transitions.
        for first,second,hours in (("2026-03-29T00:00+01:00","2026-03-30T00:00+02:00",23),
                                   ("2026-10-25T00:00+02:00","2026-10-26T00:00+01:00",25)):
            a,b = epoch(first),epoch(second)
            self.assertEqual(b-a,hours*3600)
            with sqlite3.connect(":memory:") as db:
                eco.schema(db)
                eco.data_schema(db)
                db.executemany("INSERT INTO economic_events VALUES ('Z',?,?,'a','b',1000,1)",
                               enumerate([a-1,a,b-1,b,b+300,b+301]))
                req = dict(node="Z",kind="forward",days=2,hours=24,timeZone="Europe/Zagreb")
                for elapsed,today in ((0,1),(300,2)):
                    end = b+elapsed
                    log = eco.transaction_history(db,"Z",dict(req,until=end),b+600)
                    self.assertEqual(log["chart"]["starts"],[a,b])
                    self.assertEqual([p["events"] for p in log["chart"]["points"]],[2,today])
                    self.assertEqual(log["volume"],sum(p["amount"] for p in log["chart"]["points"]))
                replay = eco.transaction_history(db,"Z",dict(req,replay=[b-1,b]),b+600)
                self.assertEqual([r["at"] for r in replay["rows"]],[b-1])
                with self.assertRaises(ValueError):
                    eco.transaction_history(db,"Z",dict(req,timeZone="Invalid/Zone"),b+600)

    def test_clock_hours_and_drilldown(self):
        from datetime import datetime
        hour = int(datetime.fromisoformat("2026-01-11T18:00+05:45").timestamp())
        with sqlite3.connect(":memory:") as db:
            eco.schema(db)
            eco.data_schema(db)
            rows = [(hour-1,2),(hour,3),(hour+3599,4),(hour+3600,5)]
            db.executemany("INSERT INTO economic_events VALUES ('Z',?,?,'a','b',1000,?)",
                           [(i,t,fee) for i,(t,fee) in enumerate(rows)])
            req = dict(node="Z",kind="forward",days=7,hours=1,timeZone="Asia/Kathmandu")
            for now in (hour+7200,hour+7300,hour+8999):
                log = eco.transaction_history(db,"Z",req,now)
                chart = log["chart"]
                self.assertEqual(chart["starts"][-3:],[hour,hour+3600,hour+7200])
                self.assertEqual(chart["stop"],hour+10800)
                self.assertEqual([p.get("fee",0) for p in chart["points"][-4:]],[2,7,5,0])
                self.assertEqual(log["fees"],14)
                detail = eco.transaction_history(db,"Z",dict(req,until=now,replay=[hour,hour+3600]),now)
                self.assertEqual([r["fee"] for r in detail["rows"]],[4,3])
                self.assertEqual(detail["fees"],chart["points"][-3]["fee"])

    def test_local_clock_changes(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        zone = "Europe/Zagreb"
        def epoch(iso):
            return int(datetime.fromisoformat(iso).timestamp())
        for day,offset,expected in (("2026-03-29","+01:00",[0,1,3,4,5]),
                                    ("2026-10-25","+02:00",[0,1,2,2,3])):
            a = epoch(day+"T00:00"+offset)
            bounds = eco.history_intervals(a,a+3*3600,1,1,zone)
            self.assertEqual([datetime.fromtimestamp(t,ZoneInfo(zone)).hour for t in bounds],expected)
            self.assertEqual(bounds,list(range(a,a+5*3600,3600)))
            for hours in (3,6,12,168):
                bounds = eco.history_intervals(a+100,a+2*86400,2,hours,zone)
                for t in bounds:
                    dt = datetime.fromtimestamp(t,ZoneInfo(zone))
                    self.assertEqual((dt.hour%hours,dt.minute,dt.second),(0,0,0))
                    if hours==168:
                        self.assertEqual(dt.weekday(),0)

    def test_chart_snapshots(self):
        self.m.handle(dict(action="transaction_history",node="Z",kind="network"))
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            for i,rate in enumerate((42,99)):
                data={"10000":dict(p50=rate),"100000":dict(p50=3)}
                db.execute("INSERT INTO fee_history VALUES(?,?,?,?,?)",("Z","@network",i,self.now-7200+i*3600,json.dumps(data)))
        log=self.m.handle(dict(action="transaction_history",node="Z",kind="network",days=3,hours=24,sort="p50",payment=10000))
        self.assertEqual(log["count"],4)
        self.assertEqual(log["rows"][0]["values"]["10000"]["p50"],99)
        self.assertEqual(log["chart"]["points"][-1]["p50"],99)
        self.assertEqual(log["chart"]["points"][0],{})

    def test_live_settlements(self):
        part=dict(result="settled",amount=1234000,hash="secret",at=self.now-1,
                  route=[dict(channel="0a",id="B"),dict(channel="0b",id="Z")])
        job=dict(id="job",kind="balance",status="pending",node="Z",
                 attempts=[part,dict(part,result="failed"),dict(part,result="prepared")])
        with sqlite3.connect(":memory:") as db:
            feed=eco.live_traffic(db,self.s,[job,dict(job,node="other")],self.now)
        transfers=[r for r in feed["rows"] if not r["forward"]]
        self.assertEqual([r["path"] for r in transfers],[["0a","0b"]])
        self.assertNotIn("secret",json.dumps(feed))

    def test_transaction_history(self):
        req=dict(action="transaction_history",node="Z",kind="forward")
        event=self.s.forward_history[0]
        self.s.forward_history += [dict(event,status="failed"),dict(event,received_time=self.now-181*86400)]
        self.s.forward_history += [dict(event,in_htlc_id=i,fee_msat=0) for i in range(5,32)]
        self.m.handle(req)
        page=self.m.handle(req)
        self.assertEqual((page["count"],page["fees"],page["pages"]),(32,125000,2))
        self.assertEqual(page["rows"][0]["path"],["0a","0b"])
        self.assertEqual(len(self.m.handle(dict(req,page=2,until=page["until"]))["rows"]),2)
        with self.assertRaises(ValueError):
            self.m.handle(dict(req,node="X"))
        at=self.now-90*86400
        part=dict(result="settled",amount=1234000,fee=12,hash="secret",
                  route=[dict(channel="0a",id="B",amount_msat=1234012),dict(channel="0b",id="Z",amount_msat=1234000)])
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            for i,extra in enumerate(({},dict(schedule_revision=1),dict(advanced_revision=2),dict(node="other"))):
                job=dict(node="Z",kind="balance",status="partial",created=at,attempts=[
                    part,dict(part,result="failed"),dict(part,result="prepared"),dict(part,at=at-100*86400)])
                job.update(extra)
                db.execute("INSERT INTO jobs VALUES (?,?)",(str(i),json.dumps(job)))
        history=self.m.handle(dict(req,kind="rebalance"))
        self.assertEqual({r["source"] for r in history["rows"]},{"simple","advanced","manual"})
        self.assertEqual((history["count"],history["fees"]),(3,36))
        self.assertTrue(history["rows"][0]["approximate"])
        self.assertNotIn("secret",json.dumps(history))
        replay=dict(req,kind="rebalance",desc=False)
        self.assertEqual(self.m.handle(dict(replay,replay=[int(at),int(at)+1]))["count"],3)
        self.assertEqual(self.m.handle(dict(replay,replay=[0,int(at)]))["count"],0)
        self.assertEqual(self.m.handle(dict(req,replay=[0,int(self.now)+60]))["pages"],1)
        with self.assertRaises(ValueError):
            self.m.handle(dict(req,replay=[2,1]))
        failed=self.m.handle(dict(req,kind="failed_rebalance"))
        self.assertEqual((failed["count"],failed["fees"],failed["volume"]),(3,0,0))
        self.assertIsNone(failed["rows"][0]["fee"])
        self.assertFalse(self.m.handle(dict(req,kind="rebalance",days=7))["rows"])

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

    def test_large_payment_reaches_review(self):
        for c in self.s.channels.values():
            for field in ("capacity","owned","spend","receive"):
                c[field] *= 100
            c["policy"]["maximum"] = c["back"]["maximum"] = c["capacity"]
        self.s.edges[0]["amount_msat"] *= 100
        for row in self.s.forward_history:
            row.update(out_msat=row["out_msat"]*100,fee_msat=row["fee_msat"]*100)
        self.save(interval=1,minimum=1500000,maximum=2500000,ppm=2**33,
                  daily=5000000,weekly=35000000,fee=20000,cooldown=720)
        offer = self.simulate(1)["offers"][0]
        self.assertEqual(offer["amount"],2500000*1000)
        review = self.m.handle(dict(action="review",args=dict(kind="shift",adaptive=True),
                                   economic=dict(offer,node="Z",revision=1)))["plan"]
        self.assertEqual((review["total_sat"],review["max_ppm"]),(2500000,2**33))

    def test_advanced_type_boundaries(self):
        maximums = {k:hi for k,(_,lo,hi) in eco.FIELDS.items()}
        for k,hi in maximums.items():
            with self.subTest(field=k), self.assertRaises(ValueError):
                eco.validate(dict(maximums,**{k:hi+1}))
        self.save(**maximums)
        self.assertEqual(self.simulate(1)["options"],maximums)

    def test_invalid_changes(self):
        for options in [dict(days=2**53),dict(interval=True),dict(maximum=1),dict(other=10)]:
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
        self.assertEqual((b["fixedinbound"],b["fixedweighted"],b["fixedoutbound"]),(505,1000,10))
        self.assertEqual((b["ourRate10000"],b["outRate10000"],b["rateRank10000"]),(11,46,0))
        self.assertIsNone(b["ourRate1000000"])
        self.assertIsNone(result["rows"][0]["rank"])
        self.s.channels["parallel"]=dict(self.s.channels["b"],id="parallel")
        self.assertEqual(eco.fee_market(self.s)["total"]["offers"],2)

    def test_saved_sizes_upgrade(self):
        with sqlite3.connect(self.m.home/"control.sqlite") as db:
            eco.fee_schema(db)
            db.execute("INSERT INTO fee_size VALUES ('Z',500000)")
            db.commit()
            for sat in (200000, 200000):
                self.m.handle(dict(action="fee_size",node="Z",sat=sat))
            self.assertEqual(eco.custom_sizes(db,"Z"), [200000,500000])
            self.assertEqual(eco.custom_sizes(db,"other"), [])
            eco.set_fee_size(db,"Z",500000,True)
            self.assertEqual(eco.custom_sizes(db,"Z"), [200000])
            for i in range(1,20):
                eco.set_fee_size(db,"Z",i)
            for sat in (20, 0, *eco.SIZES):
                with self.assertRaises(ValueError):
                    eco.set_fee_size(db,"Z",sat)
            self.assertEqual(len(eco.custom_sizes(db,"Z")),20)

    def test_custom_fee_history(self):
        def set_size(sat, node="Z"):
            self.m.handle(dict(action="fee_size", node=node, sat=sat))

        for invalid in (-1, True, 1.5, "12", 2100000000000001):
            with self.assertRaises(ValueError):
                set_size(invalid)
        with self.assertRaises(ValueError):
            set_size(20000, "other")
        for index, sat in enumerate((20000, 40000)):
            set_size(sat)
            with patch("economics.time.time",return_value=self.now-3600*(1-index)):
                eco.collect_fees(self.m.home, "Z", lambda:self.m)
        self.m.handle(dict(action="fee_size", node="Z", sat=20000, remove=True))
        report = self.m.handle(dict(action="market_statistics", node="Z", days=1, mode="all"))
        self.assertEqual(report["market"]["custom"], [40000])
        latest, earlier = report["series"]["points"]
        self.assertEqual(latest["effective20000"], earlier["effective20000"])
        self.assertNotIn("effective40000", earlier)
        self.assertEqual((earlier["effective20000"],latest["effective40000"]), (0.5,0.25))
        self.assertEqual(latest["outRate40000"],0.25)
        self.assertEqual(latest["fixedinbound"],10)
        self.assertEqual(latest["fixedrank"],50)
        for size in eco.SIZES:
            self.assertEqual(latest["effective"+str(size)],earlier["effective"+str(size)])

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
