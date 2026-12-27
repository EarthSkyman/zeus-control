"""Offline-only checks for automatic policy changes."""
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace

import economics
import manager
import readiness
from test_control import channel, edge
from test_lnd import A,B,P,Fixture
import lnd
from pathlib import Path


class SimpleFees(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name)
        self.calls = []
        self.m = manager.Manager(self.home,self.rpc,lambda:{"id":"Z"},[],"")
        self.s = SimpleNamespace(owner="Z",channels={"b":channel("b",50)},
            edges=[dict(edge(a,"B",a,20),base_fee_millisatoshi=100) for a in "CDE"],
            caps={"fees":True},info={},excluded=set())
        self.m.snapshot = lambda:self.s
        self.m.sync = lambda info:True

    def rpc(self,method,**args):
        if method=="setchannel":
            self.calls.append(args)
            return {}
        self.assertEqual(method,"listpeerchannels")
        p = self.calls[-1]
        return dict(channels=[dict(channel_id="b",updates=dict(local=dict(
            fee_base_msat=p["feebase"],fee_proportional_millionths=p["feeppm"])))])

    def test_weights(self):
        group = [dict(capacity=c,minimum=1,maximum=c,ppm=p,base=0)
                 for c,p in ((20000000,10),(20000000,20),(60000000,40))]
        w = economics.competition(group,10000,20)
        self.assertEqual((w["cap50"],w["prob50"],w["capRank"]),(40,20,30))
        self.assertAlmostEqual(w["probRank"],100*0.75/(1+5/6))
        self.assertAlmostEqual(w["liquidity"],15000+35000/1.2)
        self.assertEqual(w["capital"],100000)
        self.assertIsNone(economics.competition(group,60000)["prob50"])
        self.assertEqual(economics.fit_prices([(10000,110),(100000,20),(1000000,11)],500),(1000,10))
        market=economics.fee_market(self.s,[1234])
        with sqlite3.connect(":memory:") as db:
            economics.fee_schema(db)
            economics.record_fees(db,"Z",market,10000)
            self.assertEqual(economics.fee_series(db,"Z","b",0,11000)["points"][0]["cap251234"],
                             market["total"]["effective1234"])

    def test_network_history(self):
        self.s.edges.extend([edge("X","Y","xy",5),dict(edge("A","X"),active=False),dict(edge("X","A"),public=False)])
        market=economics.fee_market(self.s,[12500])
        self.assertEqual(market["network"]["12500"]["policies"],4)
        self.assertEqual(market["total"]["count12500"],3)
        with sqlite3.connect(":memory:") as db:
            economics.fee_schema(db)
            economics.record_fees(db,"Z",market,10000)
            self.assertEqual(economics.fee_series(db,"Z","@network",0,11000)["points"][0]["12500"],market["network"]["12500"])

    def test_full_policy_range(self):
        top = 2**32-1
        for e in self.s.edges:
            e["fee_per_millionth"] = 25000
        settings = dict(manager.FEE_DEFAULTS,intervalHours=9000,windowHours=18000,
                        low=0,high=top,floor=6000,ceiling=top,limitSpeed=True,
                        ppmStep=top,baseStep=top,stepPercent=200)
        self.m.handle(dict(action="fee_save",node="Z",revision=0,**settings))
        for compensate in (True,False):
            view = self.m.handle(dict(action="fee_preview",node="Z",**dict(settings,compensate=compensate)))
            self.assertEqual(view["profile"]["ceiling"],top)
            q = view["quotes"][0]
            self.assertEqual((q["nextBase"],q["nextPpm"]),(100,25000))
        for field in ("baseStep","ppmStep","high","ceiling"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                manager.fee_config(dict(settings,**{field:top+1}))
        frozen = dict(settings,stepPercent=0,baseStep=0,ppmStep=0)
        self.assertEqual(economics.fee_allowance(dict(base=75,ppm=500),manager.fee_config(frozen)),
                         dict(base=0,ppm=0))
        self.assertEqual(economics.fit_prices([(1000,top),(10000,top)],top),(0,top))

    def test_fee_fit_matches_enumeration_with_msat_truncation(self):
        points = [(127,7458.3),(2023,6419.75),(15010,6150.5)]
        for above in (False,True):
            def score(rate):
                return economics.fit_prices(points,rate,rate,20,900,above)
            def loss(pair):
                b,r = pair
                gaps = [(b+s*r//1000)*1000/s-t for s,t in points]
                return (above and min(gaps)<0,sum((g/(1+t))**2 for g,(_,t) in zip(gaps,points)),b,r)
            expected = min(map(score,range(3000,12001)),key=loss)
            self.assertEqual(economics.fit_prices(points,12000,3000,20,900,above),expected)

    def test_draft_limits_and_save(self):
        def preview(**args):
            return self.m.handle(dict(action="fee_preview",node="Z",**args))
        for bad in (dict(compensate=1),dict(limitSpeed=1),dict(baseStep=-1),dict(ppmStep=-1),dict(stepPercent=2**53),dict(intervalHours=0),dict(windowHours=2**53),dict(intervalHours=1.5),dict(target=101),dict(target=-1),dict(target=True),dict(floor=101),dict(high=199),dict(low=-1)):
            with self.assertRaises(ValueError):
                preview(**bad)
        draft=dict(manager.FEE_DEFAULTS,intervalHours=3,windowHours=48,target=37.5,low=55,high=55,floor=7,ceiling=7)
        q=preview(**draft)["quotes"][0]
        self.assertEqual((q["nextBase"],q["nextPpm"]),(55,7))
        self.assertEqual(preview()["profile"]["target"],50)
        request=dict(action="fee_save",node="Z",revision=0,**draft)
        self.m.handle(request)
        self.assertEqual(preview()["profile"]["target"],37.5)
        with self.assertRaises(ValueError):
            self.m.handle(request)
        self.assertFalse(self.calls)
        q=preview(target=0,low=0,floor=0)["quotes"][0]
        self.assertEqual((q["nextBase"],q["nextPpm"]),(0,0))
        q=preview(target=100)["quotes"][0]
        self.assertAlmostEqual(q["points"][-1][1],31)
        self.assertEqual(economics.weighted_price([(0,1),(10,3)],25.1),10)

    def test_concentration_and_progress(self):
        self.s.edges[0]["amount_msat"]=1000000000000
        self.assertEqual(manager.fee_preview(self.s,50,100)[0]["confidence"],"Low")
        self.s.edges[0]["amount_msat"]=100000000
        for e in self.s.edges:
            e.update(base_fee_millisatoshi=60000,fee_per_millionth=60)
        self.s.channels["b"]["policy"].update(base=200,ppm=10)
        q=manager.fee_preview(self.s,50,100,limitSpeed=True)[0]
        self.assertTrue(q["change"])
        self.assertLessEqual(q["nextBase"],250)

    def test_legacy_and_active_draft(self):
        import json
        with sqlite3.connect(self.home/"control.sqlite") as db:
            manager.fee_profile(db,"Z")
            db.execute("INSERT INTO simple_fees VALUES ('Z',1,1,1,?)",
                       (json.dumps(dict(target=75,ceiling=500,peers=["X"],channels=[],checked={})),))
        preview = self.m.handle(dict(action="fee_preview",node="Z"))["profile"]
        self.assertFalse(preview["enabled"])
        self.assertEqual(preview["peers"],["X"])
        self.assertEqual(manager.fee_config(preview),manager.FEE_DEFAULTS)
        self.m.handle(dict(action="fee_enable",node="Z",all_eligible=True,revision=2,confirm=True))
        draft=dict(manager.FEE_DEFAULTS,target=99)
        result=self.m.handle(dict(draft,action="fee_preview",node="Z"))
        self.assertEqual(result["profile"]["target"],50)
        request=dict(draft,action="fee_save",node="Z",revision=3)
        with self.assertRaises(ValueError):
            self.m.handle(request)
        self.m.handle(dict(request,confirm=True))
        result=self.m.handle(dict(action="fee_preview",node="Z"))
        self.assertEqual(result["profile"]["target"],99)
        self.assertTrue(result["profile"]["enabled"])
        self.assertFalse(self.calls)

    def test_hourly_reviews_share_window(self):
        from unittest.mock import patch
        for e in self.s.edges:
            e.update(base_fee_millisatoshi=60000,fee_per_millionth=60)
        policy=self.s.channels["b"]["policy"]
        policy.update(base=200,ppm=10)
        def run(action,**args):
            return self.m.handle(dict(action=action,node="Z",**args))
        start=1800000000
        with patch("manager.time.time",return_value=start) as clock:
            run("fee_save",revision=0,**dict(manager.FEE_DEFAULTS,limitSpeed=True))
            run("fee_enable",revision=1,all_eligible=True,confirm=True)
            run(manager.FEE_TICK)
            profile=run("fee_preview")["profile"]
            self.assertEqual(profile["due"],start+86400)
            self.assertEqual(profile["budgets"]["b"],dict(start=start,base=0,ppm=0))
            policy.update(base=250,ppm=12)
            run("fee_save",revision=2,confirm=True,**dict(manager.FEE_DEFAULTS,intervalHours=1,limitSpeed=True))
            run(manager.FEE_TICK)
            self.assertEqual(run("fee_preview")["profile"]["due"],start+3600)
            clock.return_value=start+3600
            run("fee_disable")
            run("fee_enable",revision=run("fee_preview")["profile"]["revision"],all_eligible=True,confirm=True)
            self.assertTrue(run("fee_preview",windowHours=1)["quotes"][0]["change"])
            run(manager.FEE_TICK)
            self.assertEqual(len(self.calls),1)
            self.assertEqual(run("fee_preview")["profile"]["checked"]["b"],start+3600)
            clock.return_value=start+86400
            run(manager.FEE_TICK)
            self.assertEqual(len(self.calls),2)

    def test_force_skips_timer(self):
        self.s.channels["b"]["policy"].update(base=200,ppm=20)
        self.m.handle(dict(action="fee_enable",node="Z",all_eligible=True,revision=0,confirm=True))
        self.m.handle(dict(action=manager.FEE_TICK,node="Z"))
        self.assertFalse(self.calls)
        for e in self.s.edges:
            e.update(base_fee_millisatoshi=60000,fee_per_millionth=60)
        view=self.m.handle(dict(action="fee_preview",node="Z"))
        self.assertGreater(view["profile"]["due"],manager.time.time())
        q=view["quotes"][0]
        self.assertEqual(self.m.handle(dict(action="fee_force",node="Z",channel="b",revision=1,
            confirm=True,terms=[200,20,q["nextBase"],q["nextPpm"]]))["status"],"settled")

    def test_direct_and_limited(self):
        import json
        for e in self.s.edges:
            e.update(base_fee_millisatoshi=1000,fee_per_millionth=1)
        self.s.channels["b"]["policy"].update(base=50,ppm=10)
        settings=dict(manager.FEE_DEFAULTS,low=1,high=5000,floor=1)
        def preview(**args):
            q=self.m.handle(dict(settings,action="fee_preview",node="Z",**args))["quotes"][0]
            return q["nextBase"],q["nextPpm"]
        self.assertEqual(preview(),(1000,1))
        self.assertEqual(preview(limitSpeed=True,stepPercent=0,baseStep=111)[0],161)
        with sqlite3.connect(self.home/"control.sqlite") as db:
            manager.fee_profile(db,"Z")
            old=dict(settings,checked={"b":int(manager.time.time())},peers=[],channels=[],budgets={})
            for k in ("compensate","limitSpeed","stepPercent","ppmStep","baseStep"):
                del old[k]
            db.execute("INSERT INTO simple_fees VALUES ('Z',1,5,?,?)",
                       (int(manager.time.time())+86400,json.dumps(old)))
            self.assertTrue(manager.fee_profile(db,"Z")["limitSpeed"])
            self.assertFalse(manager.fee_profile(db,"Z")["compensate"])
        self.m.handle(dict(settings,action="fee_save",node="Z",revision=5,confirm=True))
        manager.monitor_fees(self.home,"Z",lambda:self.m)
        self.assertEqual((self.calls[0]["feebase"],self.calls[0]["feeppm"]),(1000,1))

    def test_force(self):
        self.m.handle(dict(manager.FEE_DEFAULTS,action="fee_save",node="Z",revision=0,limitSpeed=True))
        q=self.m.handle(dict(action="fee_preview",node="Z"))["quotes"][0]
        r=dict(action="fee_force",node="Z",channel="b",revision=1,confirm=True,
               terms=[q[k] for k in ("base","ppm","nextBase","nextPpm")])
        for bad in (dict(confirm=False),dict(revision=0),dict(terms=[]),dict(channel="other")):
            with self.assertRaises(ValueError):
                self.m.handle(dict(r,**bad))
        self.assertFalse(self.calls)
        self.assertEqual(self.m.handle(r)["status"],"settled")
        p=self.m.handle(dict(action="fee_preview",node="Z"))["profile"]
        self.assertFalse(p["enabled"])
        self.assertIsNone(p["due"])
        self.assertIn("b",p["budgets"])
        self.s.channels["b"]["policy"].update(base=200,ppm=10)
        for e in self.s.edges:
            e.update(base_fee_millisatoshi=60000,fee_per_millionth=60)
        q=self.m.handle(dict(action="fee_preview",node="Z"))["quotes"][0]
        self.assertFalse(q["change"])
        self.assertEqual(len(self.calls),1)
        self.m.handle(dict(action="fee_exclude",node="Z",scope="channels",key="b",exclude=True,revision=1))
        with self.assertRaises(ValueError):
            self.m.handle(dict(r,revision=2))

    def test_compensation(self):
        self.s.channels["b"]["capacity"]=110000000
        for e in self.s.edges:
            e.update(base_fee_millisatoshi=1000,fee_per_millionth=1)
        settings=dict(manager.FEE_DEFAULTS,target=25,low=1,floor=1)
        def preview(**edits):
            q=self.m.handle(dict(settings,node="Z",action="fee_preview",**edits))["quotes"][0]
            return q["nextBase"],q["nextPpm"]
        self.assertEqual(preview(),(500,1))
        self.assertEqual(preview(compensate=True),(500,50))
        self.assertEqual(preview(high=5000,floor=50),(1000,50))
        self.assertEqual(preview(low=0,high=0),(0,1))
        self.assertEqual(preview(limitSpeed=True,baseStep=50),(60,1))
        self.assertFalse(self.calls)
        self.m.handle(dict(settings,node="Z",action="fee_save",revision=0,compensate=True))
        self.m.handle(dict(node="Z",action="fee_enable",revision=1,confirm=True,all_eligible=True))
        self.m.handle(dict(node="Z",action=manager.FEE_TICK))
        self.assertEqual((self.calls[0]["feebase"],self.calls[0]["feeppm"]),(500,50))

    def test_schedule(self):
        preview=self.m.handle(dict(action="fee_preview",node="Z"))
        q=preview["quotes"][0]
        self.assertEqual((q["nextBase"],q["nextPpm"]),(200,20))
        self.assertEqual([x[0] for x in q["points"]],[100,1000,10000])
        self.assertFalse(preview["profile"]["enabled"])
        r=dict(action="fee_enable",node="Z",target=50,ceiling=100,revision=0,all_eligible=True)
        with self.assertRaises(ValueError):
            self.m.handle(r)
        self.m.handle(dict(r,confirm=True))
        self.assertFalse(self.calls)
        self.s.info["warning_sync"]="sync"
        manager.monitor_fees(self.home,"Z",lambda:self.m)
        self.assertFalse(self.calls)
        self.s.info.clear()
        manager.monitor_fees(self.home,"Z",lambda:self.m)
        self.assertEqual(len(self.calls),1)
        with sqlite3.connect(self.home/"control.sqlite") as db:
            self.assertEqual(db.execute("SELECT json_extract(body,'$.status') FROM jobs").fetchone()[0],"settled")
            db.execute("UPDATE simple_fees SET due=0")
        manager.monitor_fees(self.home,"Z",lambda:self.m)
        self.assertEqual(len(self.calls),1)
        with sqlite3.connect(self.home/"control.sqlite") as db:
            self.assertEqual(readiness.schedules(db,"Z",True),["Simple Fees"])
        manager.monitor_fees(self.home,"Z",lambda:self.fail("paused"))

    def test_persistent_exclusions(self):
        def exclude(scope,key,revision,value=True):
            self.m.handle(dict(action="fee_exclude",node="Z",scope=scope,key=key,revision=revision,exclude=value))
        exclude("peers","B",0)
        self.s.channels["new"]=dict(self.s.channels.pop("b"),id="new")
        self.m.handle(dict(action="fee_enable",node="Z",all_eligible=True,revision=1,confirm=True))
        manager.monitor_fees(self.home,"Z",lambda:self.m)
        self.assertFalse(self.calls)
        exclude("peers","B",2,False)
        exclude("channels","new",3)
        self.assertEqual(self.m.handle(dict(action="fee_preview",node="Z"))["quotes"][0]["reason"],"Excluded")
        exclude("channels","new",4,False)
        self.s.channels["new"]["policy"].update(base=0,ppm=0)
        self.assertEqual(self.m.handle(dict(action="fee_preview",node="Z"))["quotes"][0]["reason"],"Zero fee protected")

    def test_exclusions(self):
        for key in ("private","closure","inflight"):
            self.s.channels["b"][key]=True
            self.assertIn("reason",manager.fee_preview(self.s,25,200)[0])
            del self.s.channels["b"][key]
        self.s.excluded.add("B")
        self.assertIn("reason",manager.fee_preview(self.s,50,200)[0])
        self.s.excluded.clear()
        self.s.edges.pop()
        self.assertIn("reason",manager.fee_preview(self.s,75,200)[0])

    def test_lnd_force(self):
        self.test_lnd(manual=True)

    def test_lnd(self,manual=False):
        x=Fixture()
        (self.home/"enabled").touch()
        m=lnd.LightningManager(x,self.home,"local")
        for i,k in enumerate("de",4):
            x.edges.append(dict(x.edges[2],node2_pub="02"+k*64,channel_id=lnd.numeric(f"980000x1x{i}")))
        for e in x.edges[2:]:
            e["node2_policy"]=dict(P,fee_base_msat="500",fee_rate_milli_msat="5")
        old=x.call
        def call(path,data=None,**kw):
            if path=="/v1/chanpolicy":
                x.edges[0]["node1_policy"]=dict(P,fee_base_msat=data["base_fee_msat"],fee_rate_milli_msat=str(data["fee_rate_ppm"]))
            return old(path,data,**kw)
        x.call=call
        q=next(c for c in m.handle(dict(action="fee_preview",node=A))["quotes"] if c["peer"]==B)
        self.assertTrue(q["change"])
        self.assertLessEqual(q["nextBase"],500)
        self.assertTrue(economics.fee_market(m.snapshot())["network"]["10000"]["policies"])
        if manual:
            result=m.handle(dict(action="fee_force",node=A,channel=q["id"],revision=0,confirm=True,
                                 terms=[q[k] for k in ("base","ppm","nextBase","nextPpm")]))
            self.assertEqual(result["status"],"settled")
            self.assertEqual([c[0] for c in x.sent],["/v1/chanpolicy"])
            return
        m.handle(dict(manager.FEE_DEFAULTS,action="fee_save",node=A,limitSpeed=True,intervalHours=6,windowHours=48,revision=0))
        m.handle(dict(action="fee_enable",node=A,target=50,ceiling=100,all_eligible=True,revision=1,confirm=True))
        self.assertFalse(x.sent)
        result=m.handle(dict(action=manager.FEE_TICK,node=A))
        self.assertEqual(result["status"],"settled")
        self.assertEqual([c[0] for c in x.sent],["/v1/chanpolicy"])
        view=m.handle(dict(action="fee_preview",node=A))
        profile=view["profile"]
        self.assertEqual(profile["due"],profile["checked"][q["id"]]+6*3600)
        self.assertEqual(next(r for r in view["quotes"] if r["id"]==q["id"])["reset"],
                         profile["checked"][q["id"]]+48*3600)
        m.handle(dict(action="fee_disable",node=A))
        self.assertFalse(m.handle(dict(action="fee_preview",node=A))["profile"]["enabled"])
