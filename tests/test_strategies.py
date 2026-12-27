"""Offline strategies, using the same adapters as the dashboard."""
import fcntl
import sqlite3
import time
import unittest
import formulas
import strategies as st
import test_control
import test_lnd
import test_simple_fees


class Strategies(unittest.TestCase):
    def fixture(self,cls):
        x=cls()
        self.addCleanup(x.doCleanups)
        x.setUp()
        self.m=x.m
        self.node=x.m.identity()["id"]
        return x

    def send(self,op,**kwargs):
        return self.m.handle(dict(action="strategy",operation=op,node=self.node,kind=self.kind,**kwargs))

    def stage(self,kind,**updates):
        self.kind=kind
        cfg=dict(st.defaults(kind),scope="all",**updates)
        state=self.send("save",config=cfg,revision=0)
        self.assertFalse(state["enabled"])
        preview=self.send("preview",config=cfg)
        self.assertTrue(preview["actions"],preview["rows"])
        return dict(config=cfg,revision=1,token=preview["token"],at=preview["at"],confirm=True)

    def test_custom_boundaries(self):
        for kind,fields in st.FIELDS.items():
            cfg = dict(st.defaults(kind),scope=[str(i) for i in range(501)])
            cfg.update({k:v[2] for k,v in fields.items()})
            st.validate(cfg,kind)
            for k in fields:
                with self.subTest(field=k),self.assertRaises(ValueError):
                    st.validate(dict(cfg,**{k:cfg[k]+1}),kind)
        formula=formulas.Program("base = 1\nppm = count(history.ppm, 365d)","fees")
        self.assertEqual(formula.run({}, {})["ppm"],0)

    def test_numeric_only(self):
        for bad in ["open(1)","channel.__class__","(1).__class__","2**3","lambda:1","1/0",
                    "average(history.ppm,0d)","[1]","1e999","x","sum(history.ppm,7d)"]:
            with self.assertRaises(ValueError):
                formulas.Program("base = 1\nppm = "+bad,"fees").run({}, {})
        p=formulas.Program("base = 7\nppm = weighted_average(routing.earned_ppm, 7d) if channel.ratio < 0.5 else 1","fees")
        self.assertEqual(p.run({"channel.ratio":0.2},{("routing.earned_ppm",7):[(2,3),(6,1)]})["ppm"],3)

    def test_cln_fee(self):
        x=self.fixture(test_simple_fees.SimpleFees)
        auth=self.stage("fees",source="base = 1\nppm = 10000")
        self.assertFalse(x.calls)
        with self.assertRaises(ValueError):
            self.send("run",**dict(auth,token="stale"))
        result=self.send("run",**auth)
        self.assertEqual(result["log"][0][-1],"settled")
        self.assertEqual((x.calls[0]["feebase"],x.calls[0]["feeppm"]),(200,100))
        with self.assertRaises(ValueError):
            self.send("run",**auth)
        self.assertEqual(len(x.calls),1)

    def test_cln_high_custom_fees(self):
        x=self.fixture(test_simple_fees.SimpleFees)
        auth=self.stage("fees",source="base = 2000000\nppm = 100000",high=3000000,
                        ceiling=250000,batch=1000,hours=800,cooldown=900)
        self.send("run",**auth)
        self.assertEqual((x.calls[0]["feebase"],x.calls[0]["feeppm"]),(2000000,100000))

    def test_pause(self):
        x=self.fixture(test_simple_fees.SimpleFees)
        z=self.send("enable",**self.stage("fees"))
        self.assertTrue(z["enabled"])
        self.assertFalse(x.calls)
        with sqlite3.connect(x.home/"control.sqlite") as db:
            with self.assertRaises(ValueError):
                st.inactive(db,self.node,"fees")
            db.execute("UPDATE strategies SET due=1")
        st.monitor(x.home,self.node,lambda:self.m)
        self.assertEqual(len(x.calls),1)
        self.send("pause")
        self.assertFalse(self.send("status")["enabled"])

    def test_busy_before_write(self):
        x=self.fixture(test_simple_fees.SimpleFees)
        with (x.home/"writer.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            self.assertEqual(self.m.handle(dict(action="fee_force")),dict(busy=True))
        self.assertFalse(x.calls)

    def test_replay(self):
        x=self.fixture(test_simple_fees.SimpleFees)
        cfg=self.stage("fees")["config"]
        with sqlite3.connect(x.home/"control.sqlite") as db:
            st.capture(db,x.s,int(time.time()))
        report=self.send("replay",config=cfg,channel="b",days=365)
        self.assertEqual(report["usable"],1)

    def test_cln_rebalance(self):
        x=self.fixture(test_control.Commands)
        x.simulated_transfer(["complete"],setup_only=True)
        self.m.sync=lambda info:True
        auth=self.stage("rebalance")
        self.assertFalse(x.calls)
        result=self.send("run",**auth)
        self.assertEqual(result["log"][0][-1],"settled",result)
        self.assertEqual(len(x.calls),1)

    def test_lnd_fee(self):
        x=self.fixture(test_lnd.LightningFork).x
        for i,k in enumerate("de",4):
            x.edges.append(dict(x.edges[2],node2_pub="02"+k*64,channel_id=test_lnd.lnd.numeric(f"980000x1x{i}")))
        old=x.call
        def call(path,data=None,**kw):
            if path=="/v1/chanpolicy":
                x.edges[0]["node1_policy"]=dict(test_lnd.P,fee_base_msat=data["base_fee_msat"],fee_rate_milli_msat=str(data["fee_rate_ppm"]))
            return old(path,data,**kw)
        x.call=call
        z=self.send("run",**self.stage("fees",source="base = 300\nppm = 9000",ceiling=20000))
        self.assertEqual(z["log"][0][-1],"settled")
        self.assertEqual(x.edges[0]["node1_policy"]["fee_rate_milli_msat"],"9000")

    def test_lnd_rebalance(self):
        self.lnd_transfer(False)

    def test_lnd_force_simple(self):
        self.lnd_transfer(True)

    def lnd_transfer(self, simple):
        x=self.fixture(test_lnd.LightningFork).x
        x.raw[0].update(local_balance="450000",remote_balance="49000")
        x.raw[1].update(local_balance="50000",remote_balance="449000")
        if simple:
            profile=dict(test_control.Commands().simple_profile(),enabled=False,maxPpm=2**36,channelLimit=2**35,rounds=20,seconds=1800)
            self.m.handle(dict(action="save_rebalance_profile",node=self.node,revision=0,profile=profile))
            self.m.handle(dict(action="force_rebalance",node=self.node,revision=1,confirm=True))
        else:
            auth=self.stage("rebalance",amount=50000000,rate=50000,fee=2000000,daily=30000000)
        self.assertFalse(x.sent)
        old=x.call
        events=[]
        def call(path,data=None,**kw):
            if path=="/v1/invoices":
                events.append(data)
                return dict(r_hash=test_lnd.lnd.enc(bytes(32)),payment_addr=test_lnd.lnd.enc(bytes(32)),payment_request="fixture")
            if path=="/v2/router/route/send":
                from test_live_progress import check_external_reader
                check_external_reader(self.m.home,"lnd","Simple" if simple else "Custom")
                events.append(data)
                return {}
            return old(path,data,**kw)
        x.call=call
        x.invoices=lambda:[] if not events else [dict(label=events[0]["memo"].splitlines()[0],
            status="paid" if len(events)>1 else "unpaid",payment_hash="00"*32,payment_secret="00"*32,
            amount_msat=int(events[0]["value_msat"]),amount_received_msat=int(events[0]["value_msat"]))]
        x.payments=lambda:[] if len(events)<2 else [dict(payment_hash="00"*32,status="complete",destination=test_lnd.A,
            amount_msat=int(events[0]["value_msat"]),amount_sent_msat=int(events[1]["route"]["total_amt_msat"]))]
        if simple:
            import manager
            result=manager.monitor_rebalance(self.m.home,self.node,lambda:self.m)
            self.assertEqual(result["status"],"settled")
            self.assertIsNone(manager.monitor_rebalance(self.m.home,self.node,lambda:self.m))
        else:
            z=self.send("run",**auth)
            self.assertEqual(z["log"][0][-1],"settled",z["log"])
        self.assertEqual(len(events),2)

    def test_batch_and_protection(self):
        x=self.fixture(test_simple_fees.SimpleFees)
        x.s.channels["c"]=dict(x.s.channels["b"],id="c",scid="0c")
        x.s.channels["d"]=dict(x.s.channels["b"],id="d",scid="0d",policy=dict(x.s.channels["b"]["policy"],base=0))
        def rpc(method,**args):
            if method=="setchannel":
                x.calls.append(args)
                return {}
            p=x.calls[-1]
            return dict(channels=[dict(channel_id=p["id"],updates=dict(local=dict(
                fee_base_msat=p["feebase"],fee_proportional_millionths=p["feeppm"])))])
        self.m.rpc=rpc
        z=self.send("run",**self.stage("fees"))
        self.assertEqual(z["queue"],1)
        with sqlite3.connect(x.home/"control.sqlite") as db:
            db.execute("UPDATE strategies SET due=1")
        st.monitor(x.home,self.node,lambda:self.m)
        self.assertEqual([x["id"] for x in x.calls],["b","c"])
        self.assertFalse(self.send("status")["queue"])

    def test_stop_before_dispatch(self):
        x=self.fixture(test_control.Commands)
        x.simulated_transfer(["complete"],setup_only=True)
        self.m.sync=lambda info:True
        auth=self.stage("rebalance")
        def guard(method,kw,begin):
            if method=="sendpay":
                self.send("pause")
            begin()
            return self.m.rpc(method,**kw)
        self.m.guarded=guard
        self.send("run",**auth)
        self.assertFalse(x.calls)

    def test_filtered_events(self):
        x=self.fixture(test_simple_fees.SimpleFees)
        self.kind="fees"
        cfg=dict(st.defaults("fees"),scope="all",source="base = 1\nppm = count(routing.volume, 7d)")
        x.s.forward_history=[dict(status="settled",received_time=time.time()-60,in_channel="1x1x2",
                                  out_channel="0b",out_msat=1000000,fee_msat=1,in_msat=1000001)]
        def count():
            return self.send("preview",config=cfg)["rows"][0]["trace"]["ppm"]
        with sqlite3.connect(x.home/"control.sqlite") as db:
            st.ec.schema(db)
            db.execute("INSERT INTO economic_events VALUES(?,?,?,?,?,?,?)",("Z","fixture",int(time.time())-10,"1x1x2","0b",1000000,1))
        self.assertGreater(count(),0)
        with sqlite3.connect(x.home/"control.sqlite") as db:
            db.execute("""INSERT INTO data_exclusions VALUES('Z',1,'["B"]')""")
        self.assertEqual(count(),0)
