"""Server-only processing after the single approving request has returned."""
import fcntl
import json
import threading
import time
import sqlite3
import unittest
from unittest.mock import patch

import advanced_fees
import lnd
import manager
import readiness
import web
import test_simple_fees
from test_lnd import A, B, C, Fixture, P


def enqueue(client,node):
    preview=client.handle(dict(action="fee_preview",node=node))
    request=dict(action="fee_batch",node=node,revision=preview["profile"]["revision"],
                 reviewed=preview["reviewed"],ticket=preview["ticket"],confirm=True)
    return request,client.handle(request)


class FeeBatch(unittest.TestCase):
    def setUp(self):
        x=test_simple_fees.SimpleFees()
        self.addCleanup(x.doCleanups)
        x.setUp()
        self.home,self.s=x.home,x.s
        self.calls=[]
        self.s.channels["c"]=dict(self.s.channels["b"],id="c",scid="0c")

    def fresh(self):
        def rpc(method,**kwargs):
            if method=="setchannel":
                self.calls.append(kwargs["id"])
                return {}
            self.assertEqual(method,"listpeerchannels")
            return dict(channels=[dict(channel_id=self.calls[-1],updates=dict(local=dict(
                fee_base_msat=200,fee_proportional_millionths=20)))])
        m=manager.Manager(self.home,rpc,lambda:{"id":"Z"},[],"")
        m.snapshot=lambda:self.s
        m.sync=lambda info:True
        return m

    def status(self):
        return self.fresh().handle(dict(action="fee_batch_status",node="Z"))

    def advance(self):
        manager.monitor_fees(self.home,"Z",self.fresh)

    def enable_schedule(self, prefix):
        preview = self.fresh().handle(dict(action=prefix+"preview", node="Z"))
        settings = {}
        if prefix == "advanced_fee_":
            settings = dict(advanced_fees.settings(preview["profile"]), band=preview["band"])
        self.fresh().handle(dict(action=prefix+"enable", node="Z", all_eligible=True,
                                 revision=preview["profile"]["revision"], confirm=True, **settings))

    def test_due_channels_progress_together_and_respect_cooldowns(self):
        self.enable_schedule("fee_")
        self.advance()
        self.assertEqual(self.calls, ["b", "c"])
        self.advance()
        self.assertEqual(self.calls, ["b", "c"])

    def test_advanced_due_channels_progress_together_and_respect_cooldowns(self):
        self.enable_schedule("advanced_fee_")
        advanced_fees.monitor_advanced_fees(self.home, "Z", self.fresh)
        self.assertEqual(self.calls, ["b", "c"])
        advanced_fees.monitor_advanced_fees(self.home, "Z", self.fresh)
        self.assertEqual(self.calls, ["b", "c"])

    def test_stop_between_verified_writes(self):
        self.enable_schedule("fee_")
        with patch("manager.time.sleep", side_effect=lambda _: self.fresh().handle(
                dict(action="fee_disable", node="Z"))):
            self.advance()
        self.advance()
        self.assertEqual(self.calls, ["b"])

    def test_wakeup_only_after_success_and_between_regular_checks(self):
        with web.Server(("127.0.0.1", 0), web.UI) as server:
            server.next_check = time.monotonic() + 30
            server.wake = threading.Event()
            runs = []
            server.monitor = runs.append
            request = dict(action="fee_enable", node="Z", all_eligible=True, revision=0, confirm=True)
            with patch("web.site", side_effect=lambda *_: self.fresh()):
                def send(req):
                    return json.loads(web.invoke(self.home, dict(node="Z"), json.dumps(req), wake=server.wake))
                self.assertIn("error", send(dict(request, revision=99)))
                self.assertFalse(server.wake.is_set())
                self.assertNotIn("error", send(request))
                self.assertTrue(server.wake.is_set())
            server.service_actions()
            server.worker.join()
            server.service_actions()
            self.assertEqual(runs, [False])
            self.assertFalse(self.calls)

    def test_advanced_stop_between_verified_writes(self):
        self.enable_schedule("advanced_fee_")
        with patch("manager.time.sleep", side_effect=lambda _: self.fresh().handle(
                dict(action="advanced_fee_disable", node="Z"))):
            advanced_fees.monitor_advanced_fees(self.home, "Z", self.fresh)
        advanced_fees.monitor_advanced_fees(self.home, "Z", self.fresh)
        self.assertEqual(self.calls, ["b"])

    def test_advanced_rechecks_sync_between_channels(self):
        self.enable_schedule("advanced_fee_")
        with patch("manager.time.sleep", side_effect=lambda _: self.s.info.update(warning_sync="sync")):
            advanced_fees.monitor_advanced_fees(self.home, "Z", self.fresh)
        self.assertEqual(self.calls, ["b"])

    def test_cln_browser_gone_busy_and_duplicate(self):
        req,batch=enqueue(self.fresh(),"Z")
        self.assertEqual(batch["total"],2)
        self.assertNotIn("items",batch)
        with self.assertRaises(ValueError):
            self.fresh().handle(req)
        with (self.home/"writer.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            self.advance()
            self.assertTrue(self.status()["active"])
        self.assertFalse(self.calls)
        self.advance()
        self.advance()
        self.assertEqual(self.calls,["b","c"])
        self.assertEqual(self.status()["done"],2)
        self.assertFalse(self.status()["active"])
        with self.assertRaises(ValueError):
            self.fresh().handle(req)

    def test_cancel_after_first_channel(self):
        _,batch=enqueue(self.fresh(),"Z")
        self.fresh().handle(dict(action=manager.BATCH_TICK,node="Z"))
        self.fresh().handle(dict(action="fee_cancel",node="Z",id=batch["id"]))
        self.advance()
        self.assertEqual(self.calls,["b"])
        self.assertFalse(self.status()["active"])

    def test_synchronization_and_stale(self):
        enqueue(self.fresh(),"Z")
        self.s.info["warning_sync"]="sync"
        self.advance()
        self.assertFalse(self.calls)
        self.s.info.clear()
        self.s.excluded.add("b")
        self.advance()
        self.assertEqual(self.calls,["c"])
        self.assertEqual(self.status()["skipped"],1)

    def test_update_pause(self):
        enqueue(self.fresh(),"Z")
        with sqlite3.connect(self.home/"control.sqlite") as db:
            self.assertIn("Manual fee batch",readiness.schedules(db,"Z",True))
        self.advance()
        self.assertFalse(self.calls)
        self.assertFalse(self.status()["active"])

    def test_crash_after_settlement(self):
        enqueue(self.fresh(),"Z")
        with patch.object(manager,"batch_receipt",side_effect=RuntimeError),self.assertRaises(RuntimeError):
            self.advance()
        self.assertEqual(self.calls,["b"])
        self.advance()
        self.assertEqual(self.calls,["b","c"])
        self.assertEqual(self.status()["done"],2)

    def test_uncertain_never_replayed(self):
        enqueue(self.fresh(),"Z")
        with patch.object(manager.Manager,"check_fee",return_value=False):
            self.advance()
        self.assertFalse(self.status()["active"])
        self.advance()
        self.assertEqual(self.calls,["b"])

    def test_lnd_browser_gone(self):
        x=Fixture()
        (self.home/"enabled").touch()
        for i,peer in enumerate((B,C),1):
            for j,k in enumerate("de"):
                x.edges.append(dict(x.edges[2],node1_pub=peer,node2_pub="02"+k*64,
                                    channel_id=lnd.numeric(f"980000x1x{10*i+j}")))
        old=x.call
        def call(path,data=None,**kwargs):
            if path=="/v1/chanpolicy":
                cp=data["chan_point"]
                edge=next(e for e,r in zip(x.edges,x.raw) if lnd.point(r["channel_point"])==cp)
                edge["node1_policy"]=dict(P,fee_base_msat=data["base_fee_msat"],fee_rate_milli_msat=str(data["fee_rate_ppm"]))
            return old(path,data,**kwargs)
        x.call=call
        def factory():
            return lnd.LightningManager(x,self.home,"local")
        _,batch=enqueue(factory(),A)
        self.assertEqual(batch["total"],2)
        self.assertFalse(x.sent)
        manager.monitor_fees(self.home,A,factory)
        status=factory().handle(dict(action="fee_batch_status",node=A))
        self.assertEqual(status["done"],2)
        self.assertEqual([x[0] for x in x.sent],["/v1/chanpolicy"]*2)

    def test_ninety_channels_across_worker_passes(self):
        template=self.s.channels["b"]
        self.s.channels={str(i):dict(template,id=str(i),scid=str(i)+"x1x0") for i in range(90)}
        _,batch=enqueue(self.fresh(),"Z")
        self.assertEqual(batch["total"],90)
        self.advance()
        # A pass stops after 12 writes or four seconds, whichever comes first.
        done=self.status()["done"]
        self.assertTrue(1 <= done <= 12)
        while done < 90:
            self.advance()
            current=self.status()["done"]
            self.assertTrue(1 <= current-done <= 12)
            done=current
        self.assertEqual(self.status()["done"],90)
        self.assertEqual(len(set(self.calls)),90)
        self.assertEqual(len(self.calls),90)

    def test_expired_and_changed_terms(self):
        req,batch=enqueue(self.fresh(),"Z")
        with patch("manager.time.time",return_value=batch["expires"]+1):
            self.advance()
        self.assertFalse(self.status()["active"])
        self.assertFalse(self.calls)
        preview=self.fresh().handle(dict(action="fee_preview",node="Z"))
        self.s.excluded.add("b")
        with self.assertRaises(ValueError):
            self.fresh().handle(dict(req,ticket=preview["ticket"],reviewed=preview["reviewed"]))
