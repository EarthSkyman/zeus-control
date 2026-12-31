"""Offline pricing, schedule isolation and native fee submission fixtures."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import advanced_fees as af
import economics
import joint_fit
import lnd
import manager
import readiness
from test_control import channel, edge
from test_lnd import A, B, Fixture, P


def crossing_market(snapshot, key="b"):
    """Different competitors win at small and large amounts on a 1.5M sat channel."""
    capacity = 1_500_000_000
    c = snapshot.channels[key]
    c.update(capacity=capacity, owned=495_000_000, spend=495_000_000, receive=1_005_000_000)
    c["policy"].update(maximum=capacity, base=942, ppm=4)
    prices = [(950,11), (500,8), (1073,2), (1050,5), (900,1), (950,10), (1100,3)]
    snapshot.edges = [dict(edge(a,"B",a,ppm), base_fee_millisatoshi=base, amount_msat=3*capacity)
                      for a,(base,ppm) in zip("CDEFGHI",prices)]


class Pricing(unittest.TestCase):
    def test_price_ranks_split_tied_weight(self):
        samples = [(1000, [(5, 1), (10, 2), (15, 5)], 3)]
        self.assertEqual(economics.fitted_fee_ranks(samples, 0, 10), [25])
        self.assertEqual(economics.fitted_fee_ranks(samples, 0, 0), [0])
        self.assertEqual(economics.fitted_fee_ranks(samples, 16, 0), [100])

    def test_examples(self):
        offers = [dict(base=b, ppm=p, minimum=1, maximum=10**14, capacity=c*10**6, source=str(i))
                  for i, (b, p, c) in enumerate([(0,100,200), (100,50,500), (500,10,2000),
                    (1000,5,1000), (0,200,200), (200,25,500), (50,80,200), (2000,1,2000),
                    (300,40,1000), (800,20,500)])]
        for cap, three, nine in [(10000, (500,10,3), (488,23,9)), (200000, (478,31,3), (546,13,9)),
                                  (1000000, (543,16,3), (614,6,9)), (2000000, (558,11,3), (643,8,6)),
                                  (10000000, (709,14,2), (977,6,4))]:
            c = dict(policy=dict(base=1, ppm=1, minimum=1, maximum=10**14), capacity=cap*1000)
            for model, result in [(3, three), (9, nine)]:
                q = economics.market_quote(c, offers, 50, 2**32-1, 0, 0, 2**32-1, model=model)
                self.assertEqual((q["nextBase"], q["nextPpm"], len(q["points"])), result)

    def test_power_and_clipping(self):
        for power, delta in [(0.5, 20*0.5**0.5), (1, 10), (2, 5), (4, 1.25), (1.7, 20*0.5**1.7)]:
            cfg = dict(af.DEFAULTS, progressive=True, target=40, steepness=power)
            for r, p in [(0,60), (25,60), (37.5,40+delta), (50,40), (62.5,40-delta), (75,20), (100,20)]:
                self.assertAlmostEqual(economics.adjusted_percentile(r, cfg, [25,75]), p)
        cfg.update(target=75, deviation=90)
        self.assertEqual([economics.adjusted_percentile(r, cfg, [10,70]) for r in (0,40,100)], [100,75,0])
        for change in (dict(progressive=False), dict(deviation=0)):
            self.assertEqual(economics.adjusted_percentile(0, dict(cfg, **change), [10,70]), 75)

    def test_screenshot_crossover_and_crossed_anchors(self):
        def charges(base, ppm):
            return [base + sat * ppm // 1000 for sat in (15000, 150000)]
        self.assertEqual(charges(942, 4), [1002, 1542])
        self.assertEqual(charges(1073, 1), [1088, 1223])
        pair = [dict(base=942, ppm=4), dict(base=1073, ppm=1)]
        economics.order_anchors(pair)
        self.assertEqual([a["base"] for a in pair], [1008, 1008])
        triple = [dict(base=942, ppm=4), dict(base=1000, ppm=3), dict(base=1073, ppm=5)]
        economics.order_anchors(triple)
        self.assertEqual([(a["base"], a["ppm"]) for a in triple], [(1000,4),(1000,3),(1000,3)])
        for anchors in (pair, triple):
            amounts = [charges(*economics.interpolate_fees(anchors,i/100)) for i in range(100,-101,-1)]
            for series in zip(*amounts):
                self.assertEqual(list(series), sorted(series,reverse=True))

    def test_interpolation_uses_power_for_each_component(self):
        pair = [dict(base=1200, ppm=20), dict(base=400, ppm=4)]
        triple = [pair[0], dict(base=600, ppm=12), pair[1]]
        for gamma, weight in [(0.5, 0.5), (1, 0.25), (2, 0.0625), (4, 1/256)]:
            cfg = dict(af.DEFAULTS, progressive=True, steepness=gamma)
            self.assertEqual(economics.liquidity_weight(32.5,cfg,[10,70]), weight)
            self.assertEqual(economics.interpolate_fees(pair,weight),
                             (round(800+400*weight),round(12+8*weight)))
            self.assertEqual(economics.interpolate_fees(triple,weight),
                             (round(600+600*weight),round(12+8*weight)))
            self.assertEqual(economics.interpolate_fees(triple,-weight),
                             (round(600-200*weight),round(12-8*weight)))

    def test_monotonic_fit_pools_conflicts_and_pins_odd_center(self):
        self.assertEqual(economics.decreasing_fit([10, 2, 4, 9, 0, 3]), [10, 5, 5, 5, 2, 2])
        points = [dict(base=x, ppm=y) for x,y in zip([4,7,9,1,7], [8,7,5,8,2])]
        economics.order_anchors(points)
        self.assertEqual([a["base"] for a in points], [9,9,9,4,4])
        self.assertEqual([a["ppm"] for a in points], [8,7,5,5,2])
        self.assertEqual(economics.interpolate_fees(points, -.25), (6,5))
        even = [dict(base=x, ppm=1) for x in (100,70,30,20)]
        self.assertEqual(economics.interpolate_fees(even, 0), (50,1))

    def test_even_percentile_spacing_and_inverse_power(self):
        for power in (0.5, 1, 1.37, 2, 4):
            cfg = dict(af.DEFAULTS, progressive=True, target=40, steepness=power)
            for n in range(1,16):
                points = list(economics.interpolation_points(n, cfg, [12,67]))
                self.assertEqual(len(points), n)
                for i,(r,p) in enumerate(points):
                    self.assertAlmostEqual(p, 60 - 40*i/(n-1) if n>1 else 40)
                    self.assertAlmostEqual(p, economics.adjusted_percentile(r, cfg, [12,67]))
                if n%2:
                    self.assertEqual(points[n//2], (39.5,40))

    def test_validation(self):
        for data in [dict(steepness=x) for x in (0,-1,None,False,float('nan'),float('inf'))] + [
                dict(baseAdjustment=-100.01), dict(ppmAdjustment=True), dict(baseAdjustment=None),
                dict(ppmAdjustment=float("inf")), dict(baseAdjustment=float("nan")), dict(ppmAdjustment="5"),
                dict(target=101), dict(deviation=-1), dict(progressive=1), dict(model=6),
                dict(jointFit=1), dict(jointFit=None), dict(jointPoints=True), dict(jointPoints=1.5),
                dict(jointPoints=0), dict(jointPoints=16), dict(jointPoints="8"), dict(jointPoints=None),
                dict(interpolation=True), dict(interpolation=-1), dict(interpolation=16),
                dict(interpolation="2"), dict(interpolation=3.0), dict(interpolation=None),
                dict(lowerBand=-1), dict(upperBand=101), dict(lowerBand=75), dict(upperBand=12),
                dict(lowerBand=True), dict(upperBand=66.5), dict(lowerBand=None), dict(upperBand="90"),
                dict(intervalMinutes=-1), dict(intervalMinutes=60), dict(intervalMinutes=True),
                dict(intervalMinutes=1.5), dict(intervalHours=-1), dict(intervalHours=0.5),
                dict(intervalHours=af.MAX_HOURS, intervalMinutes=59), dict(windowHours=0),
                dict(floor=101), dict(intervalHours=0), dict(high=-1)]:
            with self.assertRaises(ValueError):
                af.settings(dict(af.DEFAULTS, **data))


class Advanced(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home = Path(root.name)
        self.calls = []
        self.s = SimpleNamespace(owner="Z", channels={"b":channel("b",35)},
            edges=[dict(edge(a,"B",a,10*i), base_fee_millisatoshi=100*i, amount_msat=10**9)
                   for i,a in enumerate("CDEFG",1)], caps={"fees":True}, info={}, excluded=set())
        self.m = manager.Manager(self.home, self.rpc, lambda:{"id":"Z"}, [], "")
        self.m.snapshot = lambda:self.s
        self.m.sync = lambda info:True

    def rpc(self, method, **args):
        if method=="setchannel":
            self.calls.append(args)
            return {}
        self.assertEqual(method,"listpeerchannels")
        p = self.calls[-1]
        return dict(channels=[dict(channel_id=p["id"],updates=dict(local=dict(
            fee_base_msat=p["feebase"],fee_proportional_millionths=p["feeppm"])))])

    def send(self, action, **args):
        return self.m.handle(dict(node="Z",action=action,**args))

    def preview(self, **args):
        return self.send("advanced_fee_preview", **args)

    def enable(self, **extra):
        p = self.preview()
        args = dict(af.settings(p["profile"]), revision=p["profile"]["revision"], band=p["band"],
                    confirm=True, all_eligible=True)
        return self.send("advanced_fee_enable", **dict(args, **extra))

    def queue(self):
        p = self.preview()
        return self.send("advanced_fee_batch", revision=p["profile"]["revision"],
                         ticket=p["ticket"], reviewed=p["reviewed"], confirm=True)

    def test_independent_profiles_and_two_way_switch(self):
        self.send("fee_save", revision=0, **dict(manager.FEE_DEFAULTS, target=8, ceiling=999, intervalHours=3))
        self.send("fee_exclude",revision=1,scope="peers",key="B",exclude=True)
        self.send("fee_enable",revision=2,confirm=True,all_eligible=True)
        def simple():
            return self.send("fee_preview")["profile"]
        original = simple()
        self.assertTrue(original["enabled"])
        with patch.object(manager, "fee_profile", side_effect=AssertionError), patch.object(
                economics, "simple_quote", side_effect=AssertionError):
            p = self.preview()
            self.assertEqual(af.settings(p["profile"]), af.DEFAULTS)
            self.assertEqual(p["profile"]["peers"], [])
            self.assertTrue(p["quotes"][0]["change"])
            self.send("advanced_fee_save",revision=0,**dict(af.DEFAULTS, target=41, model=9, progressive=True))
            self.send("advanced_fee_exclude",revision=1,scope="channels",key="b",exclude=True)
            with self.assertRaises(ValueError):
                self.enable(confirm=False)
        self.assertEqual(simple(),original)
        with patch.object(af,"persist",side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                self.enable()
        self.assertEqual(simple(),original)
        self.enable()
        self.assertEqual(simple(),dict(original,enabled=False,due=None))
        advanced = self.preview()["profile"]
        self.assertEqual(advanced["channels"],["b"])
        self.assertTrue(advanced["enabled"])
        self.send("fee_enable",revision=3,confirm=True,all_eligible=True)
        self.assertEqual(self.preview()["profile"],dict(advanced,enabled=False,due=None))
        self.assertEqual(simple()["peers"], ["B"])
        self.send("fee_disable")
        self.assertFalse(self.send("advanced_fee_status")["enabled"])
        self.enable()
        self.send("advanced_fee_disable")
        self.assertFalse(simple()["enabled"])
        self.assertFalse(self.preview()["profile"]["enabled"])
        self.assertFalse(self.calls)

    def test_graph_ranks_use_final_fees_and_only_selected_channel(self):
        cfg = dict(af.DEFAULTS, model=9, target=52, low=0, floor=0)
        plain = self.preview(**cfg)["quotes"][0]
        self.assertNotIn("curveRanks", plain)
        q = self.preview(curveChannel="b", **cfg)["quotes"][0]
        self.assertEqual((q["nextBase"], q["nextPpm"]), (plain["nextBase"], plain["nextPpm"]))
        self.assertEqual(len(q["curveRanks"]), len(q["curve"]))
        for ranks in q["curveRanks"]:
            self.assertEqual(len(ranks), 9)
            for rank in ranks:
                self.assertAlmostEqual(rank, 50)
        cfg.update(floor=100, ceiling=100, low=500, high=500)
        q = self.preview(curveChannel="b", **cfg)["quotes"][0]
        self.assertEqual(q["percentile"], 52)
        self.assertEqual(q["curveRanks"][0], [100]*9)
        self.assertFalse(self.calls)

    def test_post_fit_adjustments(self):
        for mode in ({}, dict(progressive=True), dict(progressive=True, interpolation=5),
                     dict(progressive=True, jointFit=True)):
            cfg = dict(af.DEFAULTS, model=9, floor=0, low=0, compensate=True, **mode)
            before = self.preview(curveChannel="b", **cfg)["quotes"][0]
            self.assertNotIn("curveBefore", before)
            q = self.preview(curveChannel="b", **dict(cfg, baseAdjustment=-12.5, ppmAdjustment=7))["quotes"][0]
            self.assertEqual(q.get("anchors"), before.get("anchors"))
            self.assertEqual(q["points"], before["points"])
            self.assertEqual([list(pair) for pair in q["curveBefore"]], [pt[2:] for pt in before["curve"]])
            for raw, final in zip(before["curve"], q["curve"]):
                r, p, b, v = raw
                self.assertEqual(final, [r, p, (7*b+7)//8, (107*v+99)//100])
                if r == q["outbound"]:
                    self.assertEqual(final[2:], [q["nextBase"], q["nextPpm"]])
            self.assertNotEqual(before["curveRanks"], q["curveRanks"])
        self.assertEqual(economics.fee_adjuster(7, 0, 1000)(100), 107)
        self.assertEqual(economics.fee_adjuster(-100, 1, 1000)(999), 1)
        self.assertEqual(economics.fee_adjuster(125, 0, 120)(100), 120)
        self.assertFalse(self.calls)

    def test_adjusted_schedule_and_allowances(self):
        cfg = dict(af.DEFAULTS, low=0, floor=0, target=52, baseAdjustment=-12.5, ppmAdjustment=7)
        limited = self.preview(**dict(cfg, limitSpeed=True, baseAdjustment=100))["quotes"][0]
        self.assertEqual((limited["nextBase"], limited["nextPpm"]), (60, 2))
        self.send("advanced_fee_save", revision=0, **cfg)
        self.enable()
        q = self.preview()["quotes"][0]
        self.assertEqual((q["nextBase"], q["nextPpm"]), (263, 33))
        af.monitor_advanced_fees(self.home,"Z",lambda:self.m)
        self.assertEqual((self.calls[0]["feebase"], self.calls[0]["feeppm"]), (263, 33))

    def test_legacy_profile_defaults_to_original_fit(self):
        cfg = dict(af.DEFAULTS, progressive=True, model=9)
        self.send("advanced_fee_save",revision=0,**cfg)
        expected = self.preview(curveChannel="b")
        with closing(sqlite3.connect(self.home/"control.sqlite")) as db, db:
            db.execute("UPDATE advanced_fees SET body=json_remove(body,'$.interpolation','$.lowerBand','$.upperBand','$.ppmAdjustment','$.baseAdjustment','$.intervalMinutes')")
        actual = self.preview(curveChannel="b")
        self.assertEqual(actual["profile"], expected["profile"])
        self.assertEqual(actual["quotes"], expected["quotes"])
        for mode in (1, 2, 3, 10, 15):
            for fixed in (dict(progressive=False),dict(deviation=0)):
                self.assertEqual(self.preview(curveChannel="b",interpolation=mode,**fixed)["quotes"],
                                 self.preview(curveChannel="b",interpolation=0,**fixed)["quotes"])

    def test_pre_joint_profile_and_draft(self):
        cfg = dict(af.DEFAULTS, progressive=True, interpolation=5)
        self.send("advanced_fee_save",revision=0,**cfg)
        with closing(sqlite3.connect(self.home/"control.sqlite")) as db, db:
            db.execute("UPDATE advanced_fees SET body=json_remove(body,'$.jointFit','$.jointPoints')")
        before = self.preview()
        self.assertFalse(before["profile"]["jointFit"])
        self.assertEqual(before["profile"]["jointPoints"], 8)
        self.assertEqual(len(before["quotes"][0]["anchors"]), 5)
        self.assertEqual(len(self.preview(jointFit=True)["quotes"][0]["anchors"]), 8)
        self.assertEqual(before["profile"], self.preview()["profile"])
        for off in (dict(progressive=False), dict(deviation=0)):
            self.assertEqual(self.preview(jointFit=True,**off)["quotes"], self.preview(**off)["quotes"])

    def test_joint_fit_order_and_rank_error(self):
        crossing_market(self.s)
        cfg = dict(af.DEFAULTS, progressive=True, target=40, steepness=2, floor=1, ceiling=100,
                   compensate=True, low=1, high=10000, jointFit=True)
        for model in (3,9):
            cfg["model"] = model
            for n in range(1,16):
                q = self.preview(curveChannel="b",**dict(cfg,jointPoints=n))["quotes"][0]
                self.assertEqual(len(q["anchors"]),n)
                self.assertIn([q["outbound"],q["percentile"],q["nextBase"],q["nextPpm"]],q["curve"])
                self.assertEqual((q["nextBase"],q["nextPpm"]),
                                 economics.interpolate_fees(q["anchors"],economics.liquidity_weight(33,cfg,[25,75])))
                if n==1:
                    self.assertEqual(len({tuple(pt[2:]) for pt in q["curve"]}),1)
                for a,b in zip(q["curve"],q["curve"][1:]):
                    self.assertTrue(a[2]>=b[2] and a[3]>=b[3])
                    for sat in (1,15000,34197,150000,1500000):
                        self.assertGreaterEqual(a[2]+sat*a[3]//1000,b[2]+sat*b[3]//1000)
                for a,b in zip(q["curveRanks"],q["curveRanks"][1:]):
                    self.assertTrue(all(x>=y for x,y in zip(a,b)))
                if n==8:
                    def loss(row):
                        return sum(abs(rank-pt[1]) for pt,ranks in zip(row["curve"],row["curveRanks"])
                                   if 25<=pt[0]<=75 for rank in ranks)
                    legacy = self.preview(curveChannel="b", **dict(cfg,jointFit=False,interpolation=n))["quotes"][0]
                    self.assertLess(loss(q), loss(legacy))
        self.assertFalse(self.calls)

    def test_joint_fit_budget_and_bounds(self):
        crossing_market(self.s)
        cfg = dict(af.DEFAULTS, progressive=True, model=9, jointFit=True, limitSpeed=True, target=30,
                   deviation=80, steepness=1.37, lowerBand=12, upperBand=67, stepPercent=0, baseStep=9, ppmStep=1, floor=1, low=0, high=2000)
        policy = self.preview()["profile"]
        for compensate in (False,True):
            for n in (1,8,15):
                q = af.preview(self.s,policy,dict(cfg,compensate=compensate,jointPoints=n),10,"b")[0]
                for r,p,b,v in q["curve"]:
                    self.assertTrue(933<=b<=951 and 3<=v<=5)
                if n>1:
                    self.assertEqual(q["curve"][-1][2:],[933,3])
        policy["budgets"] = {"b":dict(base=0,ppm=0,start=1)}
        q = af.preview(self.s,policy,cfg,10,"b")[0]
        self.assertEqual({tuple(pt[2:]) for pt in q["curve"]},{(942,4)})

    def test_joint_fit_rank_index(self):
        offers = [(1,3.0),(2,2.0),(2,7.0),(3,1.0)]
        samples = [(s,offers,3) for s in (1000,15001,333333)]
        books = [joint_fit._book(s,p) for s,p,_ in samples]
        for b in (0,1,2,3,7,9,100):
            for r in (0,1,2,3,11):
                for a,c in zip(joint_fit._ranks(books,b,r),economics.fitted_fee_ranks(samples,b,r)):
                    self.assertAlmostEqual(a,c)

    def test_joint_fit_preview_matches_batch(self):
        self.check_joint_execution(True)

    def test_joint_fit_preview_matches_schedule(self):
        self.check_joint_execution(False)

    def check_joint_execution(self, manual):
        cfg = dict(af.DEFAULTS,model=9,progressive=True,target=40,jointFit=True,compensate=True,low=1,floor=1)
        self.send("advanced_fee_save",revision=0,**cfg)
        q = self.preview(curveChannel="b")["quotes"][0]
        if manual:
            self.queue()
        else:
            self.enable()
        af.monitor_advanced_fees(self.home,"Z",lambda:self.m)
        self.assertEqual(len(q["anchors"]),8)
        self.assertEqual(len(self.calls),1)
        for call in self.calls:
            self.assertEqual((call["feebase"],call["feeppm"]),(q["nextBase"],q["nextPpm"]))

    def test_interpolated_quotes_are_ordered_for_all_sizes(self):
        crossing_market(self.s)
        cfg = dict(af.DEFAULTS, model=9, progressive=True, target=40, steepness=2,
                   floor=1, ceiling=100, low=1, high=10000)
        def reversals(q):
            def rises(sat):
                prices = [b+sat*v//1000 for r,p,b,v in q["curve"]]
                return any(y>x for x,y in zip(prices,prices[1:]))
            return [sat for sat,_ in q["points"] if rises(sat)]
        original = self.preview(curveChannel="b",**cfg)["quotes"][0]
        self.assertEqual(reversals(original), [1500,7500,15000])
        for model in (3,9):
            cfg["model"] = model
            for mode in range(1,16):
                cfg["interpolation"] = mode
                with patch.object(economics,"fit_quote",wraps=economics.fit_quote) as fit:
                    q = self.preview(curveChannel="b",**cfg)["quotes"][0]
                self.assertLessEqual(fit.call_count, mode)
                self.assertEqual(len(q["anchors"]), mode)
                self.assertFalse(reversals(q))
                for i in (2,3):
                    sequence = [pt[i] for pt in q["curve"]]
                    self.assertEqual(sequence, sorted(sequence,reverse=True))
                for i in range(model):
                    ranks = [r[i] for r in q["curveRanks"]]
                    self.assertEqual(ranks,sorted(ranks,reverse=True))
                points = {r:(b,v) for r,p,b,v in q["curve"]}
                self.assertEqual(points[0],points[25])
                self.assertEqual(points[100],points[75])
                for a in q["anchors"]:
                    self.assertEqual(points[a["outbound"]], (a["base"],a["ppm"]))
                if mode==1:
                    self.assertEqual(len(set(points.values())),1)
                self.assertEqual((q["nextBase"],q["nextPpm"]),points[q["outbound"]])
                for r in (0,25,33,50,73,75,100):
                    self.s.channels["b"]["owned"] = r*15_000_000
                    check = self.preview(**cfg)["quotes"][0]
                    self.assertNotIn("curve",check)
                    self.assertEqual(points[r],(check["nextBase"], check["nextPpm"]))
                if mode%2:
                    center = self.preview(**dict(cfg,progressive=False))["quotes"][0]
                    self.assertEqual(points[50],(center["nextBase"],center["nextPpm"]))
                    if model==9 and mode==3:
                        self.assertEqual(q["anchors"][0]["original"],[993,7])
        self.assertFalse(self.calls)

    def test_interpolated_limits_and_nonstandard_band(self):
        crossing_market(self.s)
        cfg = dict(af.DEFAULTS, model=9, progressive=True, target=42, deviation=80, steepness=1.37, lowerBand=12, upperBand=67,
                   floor=0, ceiling=20, low=0, high=2000, limitSpeed=True, stepPercent=0, baseStep=9, ppmStep=1)
        for mode in (2,3,4,9,14,15):
            for compensate in (False,True):
                cfg.update(interpolation=mode,compensate=compensate)
                q = af.preview(self.s,self.preview()["profile"],cfg,10,"b")[0]
                self.assertEqual([q["anchors"][i]["outbound"] for i in (0,-1)], [12,67])
                if mode%2:
                    self.assertEqual(q["anchors"][mode//2]["outbound"],39.5)
                self.assertEqual(q["anchors"][0]["percentile"],100)
                self.assertEqual(q["anchors"][-1]["percentile"],0)
                for r,p,b,v in q["curve"]:
                    self.assertTrue(933<=b<=951 and 3<=v<=5)
        self.s.edges = self.s.edges[:2]
        self.assertIn("Too few",self.preview(curveChannel="b",**cfg)["quotes"][0]["reason"])

    def test_two_point_batch_applies_preview(self):
        self.check_interpolated_execution(2)

    def test_three_point_schedule_applies_preview(self):
        self.check_interpolated_execution(3)

    def test_fifteen_point_schedule_applies_preview(self):
        self.check_interpolated_execution(15)

    def check_interpolated_execution(self, mode):
        cfg = dict(af.DEFAULTS, model=9, progressive=True, target=40, steepness=2, interpolation=mode,
                   floor=0, low=0)
        self.send("advanced_fee_save",revision=0,**cfg)
        q = self.preview(curveChannel="b")["quotes"][0]
        self.assertEqual(len(q["anchors"]),mode)
        if mode in (2,3):
            self.assertEqual((q["nextBase"],q["nextPpm"]),(258,26) if mode==2 else (260,26))
        if mode==2:
            self.queue()
        else:
            self.enable()
        af.monitor_advanced_fees(self.home,"Z",lambda:self.m)
        self.assertEqual(len(self.calls),1)
        self.assertEqual((self.calls[0]["feebase"],self.calls[0]["feeppm"]),(q["nextBase"],q["nextPpm"]))

    def test_band_graph_and_current_quote(self):
        with closing(sqlite3.connect(self.home/"control.sqlite")) as db, db:
            manager.rebalance_profile(db,"Z")
            db.execute("INSERT INTO rebalance_profiles VALUES ('Z',1,?,NULL,NULL)",
                       (json.dumps(dict(low=10, high=90, enabled=False)),))
        cfg = dict(af.DEFAULTS, target=40, progressive=True, steepness=2, model=9, low=0, floor=0)
        self.assertEqual(self.preview(**cfg)["band"], [25,75])
        cfg.update(lowerBand=20, upperBand=60)
        self.s.channels["b"].update(spend=0,owned=35_123_456)
        p = self.preview(curveChannel="b", **cfg)
        self.assertEqual(p["band"], [20,60])
        q = p["quotes"][0]
        self.assertEqual(len(q["points"]),9)
        self.assertEqual(q["outbound"],35.123456)
        points = {r:(v,b,ppm) for r,v,b,ppm in q["curve"]}
        self.assertEqual(points[q["outbound"]], (q["percentile"],q["nextBase"],q["nextPpm"]))
        self.assertEqual([points[r][0] for r in (0,20,30,40,60,100)], [60,60,45,40,20,20])
        for r in (0,20,36,49,60,100):
            self.s.channels["b"]["owned"] = r*10**6
            check = self.preview(**cfg)["quotes"][0]
            self.assertEqual(points[r], (check["percentile"],check["nextBase"],check["nextPpm"]))
        self.assertEqual(self.preview()["profile"]["revision"],0)
        self.assertFalse(self.calls)
        self.send("advanced_fee_save",revision=0,**cfg)
        with self.assertRaises(ValueError):
            self.enable(band=[25,75])

    def test_saved_thresholds_survive_rebalance_changes_and_active_edits(self):
        cfg = dict(af.DEFAULTS, progressive=True, jointFit=True, model=9, floor=0, low=0)
        self.send("advanced_fee_save", revision=0, **cfg)
        self.enable()
        cfg.update(lowerBand=12, upperBand=67)
        with self.assertRaises(ValueError):
            self.send("advanced_fee_save", revision=2, confirm=True, band=[25,75], **cfg)
        self.send("advanced_fee_save", revision=2, confirm=True, band=[12,67], **cfg)
        before = self.preview(curveChannel="b")
        self.assertEqual(before["band"], [12,67])
        q = before["quotes"][0]
        self.assertEqual([q["anchors"][i]["outbound"] for i in (0,-1)], [12,67])
        with closing(sqlite3.connect(self.home/"control.sqlite")) as db, db:
            manager.rebalance_profile(db,"Z")
            db.execute("INSERT INTO rebalance_profiles VALUES ('Z',1,?,NULL,NULL)",
                       (json.dumps(dict(low=30, high=80, enabled=False)),))
        self.assertEqual(self.preview(curveChannel="b")["quotes"], before["quotes"])
        self.assertEqual(self.preview(lowerBand=0,upperBand=100)["band"], [0,100])
        self.assertEqual(self.preview()["band"], [12,67])
        af.monitor_advanced_fees(self.home,"Z",lambda:self.m)
        self.assertEqual((self.calls[0]["feebase"],self.calls[0]["feeppm"]),(q["nextBase"],q["nextPpm"]))

    def test_channel_protection(self):
        channel_b = self.s.channels["b"]
        channel_b["owned"] = None
        self.assertIn("Outbound", self.preview(progressive=True)["quotes"][0]["reason"])
        self.assertTrue(self.preview()["quotes"][0]["change"])
        channel_b["policy"].update(base=0,ppm=0)
        self.assertIn("protected", self.preview()["quotes"][0]["reason"])
        channel_b["policy"].update(base=2)
        self.s.edges = self.s.edges[:2]
        self.assertIn("Too few",self.preview(model=9)["quotes"][0]["reason"])

    def test_minute_review_schedule(self):
        cfg = dict(af.DEFAULTS, intervalHours=0, intervalMinutes=30)
        self.send("advanced_fee_save", revision=0, **cfg)
        self.enable()
        af.monitor_advanced_fees(self.home,"Z",lambda:self.m)
        p = self.preview()["profile"]
        start = p["checked"]["b"]
        self.assertEqual(p["due"], start + 1800)
        self.assertEqual(len(self.calls), 1)
        with patch("advanced_fees.time.time", return_value=start+30):
            cfg.update(intervalMinutes=1)
            self.send("advanced_fee_save", revision=2, confirm=True, **cfg)
            af.monitor_advanced_fees(self.home,"Z",lambda:self.m)
            self.assertEqual(self.preview()["profile"]["due"], start+60)
            self.assertEqual(len(self.calls), 1)
        with patch("advanced_fees.time.time", return_value=start+60):
            af.monitor_advanced_fees(self.home,"Z",lambda:self.m)
            self.assertEqual(self.preview()["profile"]["due"], start+120)
            self.assertEqual(len(self.calls), 2)
            cfg.update(intervalHours=1, intervalMinutes=15)
            self.send("advanced_fee_save", revision=3, confirm=True, **cfg)
            af.monitor_advanced_fees(self.home,"Z",lambda:self.m)
            self.assertEqual(self.preview()["profile"]["due"], start+60+4500)
            self.assertEqual(len(self.calls), 2)

    def test_schedule_and_allowances(self):
        self.send("advanced_fee_save",revision=0,**dict(af.DEFAULTS,model=9,progressive=True,limitSpeed=True,
            low=0, floor=0, intervalHours=3, windowHours=48))
        self.enable()
        q = self.preview(curveChannel="b")["quotes"][0]
        self.assertEqual((q["nextBase"],q["nextPpm"]), (60,2))
        self.assertFalse(self.calls)
        for _ in range(2):
            af.monitor_advanced_fees(self.home,"Z",lambda:self.m)
        self.assertEqual(len(self.calls),1)
        self.assertEqual((self.calls[0]["feebase"],self.calls[0]["feeppm"]),(60,2))
        p = self.preview()["profile"]
        self.assertEqual(p["due"],p["checked"]["b"]+10800)
        self.assertEqual(p["budgets"]["b"]["ppm"],0)
        self.assertEqual(self.send("fee_preview")["profile"]["checked"],{})
        with closing(sqlite3.connect(self.home/"control.sqlite")) as db, db:
            self.assertEqual(readiness.schedules(db,"Z",pause=True),["Advanced Fees"])
        self.assertFalse(self.preview()["profile"]["enabled"])
        self.assertEqual(self.preview()["profile"]["budgets"],p["budgets"])

    def test_only_auto_schedule_switches(self):
        self.enable()
        batch = self.queue()
        self.send("fee_enable", revision=0, confirm=True, all_eligible=True)
        self.assertEqual(self.send("advanced_fee_status"), dict(enabled=False, batch=batch))
        self.assertEqual(self.send(af.TICK), {})
        self.assertFalse(self.calls)
        self.send("advanced_fee_cancel", id=batch["id"])
        self.assertTrue(self.send("fee_preview")["profile"]["enabled"])

    def test_rollback_guard(self):
        import control
        with patch.object(control,"HOME",self.home):
            self.enable()
            with self.assertRaisesRegex(ValueError, "Advanced Fees"):
                control.check_rollback()
            self.send("advanced_fee_disable")
            batch = self.queue()
            with self.assertRaisesRegex(ValueError, "Advanced Fees batch"):
                control.check_rollback()
            self.send("advanced_fee_cancel", id=batch["id"])
            control.check_rollback()

    def test_batch_and_stale_terms(self):
        self.queue()
        self.send("fee_exclude",revision=0,scope="peers",key="B",exclude=True)
        self.assertTrue(self.send("advanced_fee_status")["batch"]["active"])
        self.s.channels["b"]["policy"]["base"] += 1
        af.monitor_advanced_fees(self.home,"Z",lambda:self.m)
        self.assertFalse(self.calls)
        self.assertEqual(self.preview()["batch"]["skipped"],1)
        self.queue()
        af.monitor_advanced_fees(self.home,"Z",lambda:self.m)
        self.assertEqual(self.preview()["batch"]["done"],1)
        self.assertFalse(self.preview()["profile"]["enabled"])
        self.assertEqual(len(self.calls),1)
        self.queue()
        with closing(sqlite3.connect(self.home/"control.sqlite")) as db, db:
            self.assertEqual(readiness.schedules(db,"Z",pause=True),["Advanced Fees batch"])
        self.assertFalse(self.preview()["batch"]["active"])

    def test_lnd(self):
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
        cfg = dict(af.DEFAULTS, model=9, progressive=True)
        p=m.handle(dict(action="advanced_fee_preview",node=A,**cfg))
        q=next(c for c in p["quotes"] if c["peer"]==B)
        self.assertTrue(q["change"])
        m.handle(dict(action="advanced_fee_save",node=A,revision=0,**cfg))
        m.handle(dict(action="advanced_fee_enable",node=A,revision=1,band=p["band"],
                      confirm=True,all_eligible=True,**cfg))
        self.assertFalse(x.sent)
        result=m.handle(dict(action=af.TICK,node=A))
        self.assertEqual(result["status"],"settled")
        self.assertEqual([c[0] for c in x.sent],["/v1/chanpolicy"])
