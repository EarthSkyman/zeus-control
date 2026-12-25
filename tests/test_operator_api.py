"""Loopback HTTP and real MCP stdio against offline CLN and LND adapters."""
import http.client
import json
import os
from contextlib import closing
import sqlite3
import time
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import manager
import operator_api as api
import test_install
import test_lnd
import web


class Operator(unittest.TestCase):
    def start(self, backend):
        if backend=="cln":
            t=test_install.Install()
            t.setUp()
            self.addCleanup(t.doCleanups)
            t.start()
            self.host,self.token,self.home,self.node=t.host,t.token,t.base,test_install.PIN
        else:
            t=test_lnd.LightningFork()
            t.setUp()
            self.addCleanup(t.doCleanups)
            self.home,self.node=t.home,test_lnd.A
            self.token=secrets.token_urlsafe(32)
            (t.home/"token").write_text(self.token)
            mock=patch("web.site",return_value=t.m)
            mock.start()
            self.addCleanup(mock.stop)
            server=web.setup(t.home,{"node":self.node},0)
            server.monitor=None
            self.host=server.host
            threading.Thread(target=server.serve_forever,args=(.01,),daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        return t

    def send(self,name,params=None,key=None,status=200,**extra):
        c=http.client.HTTPConnection(self.host,timeout=10)
        try:
            headers={"Content-Type":"application/json"}
            if key:
                headers["Authorization"]="Bearer "+key
            if name=="dashboard":
                path="/api"
                headers["Origin"]="http://"+self.host
            else:
                path=api.PREFIX+name
            c.request("GET" if params is None else "POST",path,
                      None if params is None else json.dumps(params),headers|extra)
            r=c.getresponse()
            body=r.read()
            self.assertEqual(r.status,status,(name,r.status,body[:180] if r.status!=200 else b""))
            self.assertEqual(r.getheader("Cache-Control"),"no-store")
            return json.loads(body) if body else {}
        finally:
            c.close()

    def admin(self,op,**kw):
        return self.send("dashboard",dict(action="api_keys",operation=op,**kw),self.token)

    def issue(self,mode="read"):
        return self.admin("create",label="Tools",mode=mode,confirm=mode=="full")

    def test_auth(self):
        self.start("lnd")
        self.assertEqual(self.admin("list"),{"keys":[]})
        self.assertIn("error",self.admin("create",label="x",mode="full"))
        self.assertIn("error",self.admin("create",label="x",mode="admin"))
        read=self.issue()
        token=read["token"]
        db=api.key_file(self.home)
        self.assertEqual(db.stat().st_mode & 0o777,0o600)
        self.assertNotIn(token.encode(),db.read_bytes())
        self.assertNotIn(token,json.dumps(self.admin("list")))
        self.assertIsNone(api.mode_for(self.home,"different",token))
        self.send("view",{},status=401)
        self.send("view",{},self.token,401)
        self.send("dashboard",dict(action="api_keys",operation="list"),token,403)
        self.send("view",{},token,403,Origin="http://"+self.host)
        self.send("view",{},token,403,Host="invalid")
        self.send("api_keys",{},token,404)
        self.send("view",{"action":"execute"},token,400)
        self.send("strategy_status",{"node":self.node,"kind":"fees","operation":"run"},token,400)
        self.send("view",{"liveTraffic":1},token,400)
        self.send("view",[],token,400)
        self.send("view",{"earnings_since":-1},token,400)
        self.send("network_map",{"node":"wrong"},token,400)
        for name,(_,_,read_only,_) in api.COMMANDS.items():
            if not read_only:
                self.send(name,{},token,403)
        self.admin("revoke",id=read["id"])
        self.send("openapi.json",key=token,status=401)
        self.send("view",{},token,401)

    def test_query_cannot_advance_pending_work(self):
        t=self.start("lnd")
        read=self.issue()["token"]
        full=self.issue("full")["token"]
        view=self.send("view",{},read)
        channel=view["channels"][0]["id"]
        result=self.send("review",dict(args=dict(kind="fees",ids=[channel],base=12,ppm=10)),full)
        self.assertIn("id",result)
        self.send("execute",dict(id=result["id"]),read,403)
        job=dict(id="pending",kind="open",status="pending",message="Checking",created=int(time.time()),
                 node=self.node,plan={},queue={"ids":[channel],"approved":0,"expires":0},group=1,groups=2)
        with closing(sqlite3.connect(self.home/"control.sqlite")) as db,db:
            db.execute("INSERT INTO jobs VALUES(?,?)",(job["id"],json.dumps(job)))
        with patch.object(t.m,"reconcile") as reconcile,patch.object(t.m,"stop_queue") as stop:
            for key in (read,full):
                current=self.send("view",{},key)
                self.assertTrue(current["pending"])
                self.assertEqual(current["operation_issues"][0]["id"],"pending")
                self.assertNotIn("queue",current["operation_issues"][0])
                self.send("fee_preview",{"node":self.node},key)
            reconcile.assert_not_called()
            stop.assert_not_called()
        self.assertEqual(t.x.sent,[])

    def mcp(self,key,calls):
        path=self.home/"key"
        path.write_text(key+"\n")
        path.chmod(0o600)
        messages=[dict(id=1,method="initialize",params={"protocolVersion":"2025-06-18"}),
                  dict(method="notifications/initialized"),dict(id=2,method="tools/list")]
        for n,(name,args) in enumerate(calls,3):
            messages.append(dict(id=n,method="tools/call",params=dict(name=name,arguments=args)))
        script=Path(web.__file__).parent/"static/zeus_mcp.py"
        proc=subprocess.run([sys.executable,"-IBS",script,"--port",self.host.split(":")[1],"--key-file",path],
            text=True,capture_output=True,timeout=30,check=True,
            input="".join(json.dumps(dict(m,jsonrpc="2.0"))+"\n" for m in messages))
        self.assertNotIn(key,proc.stdout+proc.stderr)
        results=list(map(json.loads,proc.stdout.splitlines()))
        self.assertEqual([r["id"] for r in results],list(range(1,len(calls)+3)))
        self.assertEqual(results[0]["result"]["protocolVersion"],"2025-06-18")
        return results[1:]

    def exercise(self,backend):
        t=self.start(backend)
        node=self.node
        read=self.issue()["token"]
        full=self.issue("full")["token"]
        for key,mode in ((read,"read"),(full,"full")):
            spec=self.send("openapi.json",key=key)
            self.assertEqual(spec,api.openapi(mode))
            self.assertEqual(self.send("view",{},key)["node"],node)
            self.assertIn("defaults",self.send("strategy_status",dict(node=node,kind="fees"),key))
        state=self.send("plugin_list",dict(node=node),read)
        self.assertTrue(state["runner"]["isolated"])
        self.assertFalse(state["runner"]["executable"])
        self.assertEqual(state["panels"],[])
        self.assertTrue(state["plugins"][0]["compatible"])
        for op in ("install","configure","enable","disable","remove"):
            args=dict(operation=op,node=node,plugin="liquidity-band",revision=state["revision"],confirm=True,threshold=15)
            self.send("plugin_change",args,read,status=403)
            state=self.send("plugin_change",args,full)
            self.assertEqual(bool(state["panels"]),op=="enable")
            if op=="enable":
                self.assertEqual(self.send("view",{},read)["plugin_panels"][0]["threshold"],15)
        self.send("transaction_history",dict(node=node,kind="forward",hours=1,days=7),read)
        self.send("market_statistics",dict(node=node,mode="all",days=7),read)
        self.send("rebalance_logs",dict(outcome="statistics"),read)
        self.send("network_map",dict(node=node),read)
        self.send("fee_batch_status",dict(node=node),read)
        self.send("system_status",{},read)
        options=self.send("economic_status",dict(node=node),read)["options"]
        self.assertIsInstance(self.send("economic_lab",dict(options=options),read),list)
        for kind in ("fees","rebalance"):
            state=self.send("strategy_status",dict(node=node,kind=kind),read)
            draft=dict(node=node,kind=kind,config=state["defaults"])
            self.send("strategy_preview",draft,read)
            self.send("strategy_save",dict(draft,revision=state["revision"]),full)
        preview=self.send("fee_preview",dict(node=node,target=33.5),read)
        config=dict(manager.FEE_DEFAULTS,node=node,revision=preview["profile"]["revision"],target=38)
        self.send("fee_save",config,full)
        self.send("fee_save",config,full,400)
        self.assertEqual(self.send("fee_preview",dict(node=node),read)["profile"]["target"],38)
        self.send("execute",dict(id="missing"),full,400)
        self.send("review",dict(args={"kind":"shift"}),full,400)
        tools,view,denied,bad=self.mcp(read,[("zeus_view",{}),("zeus_safety",{"enabled":False}),
                                             ("zeus_view",{"action":"safety"})])
        self.assertEqual(json.loads(view["result"]["content"][0]["text"])["node"],node)
        self.assertTrue(all(x["annotations"]["readOnlyHint"] for x in tools["result"]["tools"]))
        self.assertEqual(denied["error"]["code"],-32602)
        self.assertTrue(bad["result"]["isError"])
        config.update(revision=config["revision"]+1,target=43)
        tools,save,preview=self.mcp(full,[("zeus_fee_save",config),("zeus_fee_preview",dict(node=node))])
        self.assertEqual(len(tools["result"]["tools"]),len(api.COMMANDS))
        self.assertFalse(save["result"]["isError"])
        self.assertEqual(json.loads(preview["result"]["content"][0]["text"])["profile"]["target"],43)
        challenge=self.send("safety",dict(enabled=False),full)
        self.assertIn("id",challenge)
        self.assertTrue(self.send("view",{},read)["safe"])
        if backend=="lnd":
            self.assertEqual(t.x.sent,[])
        else:
            self.assertFalse({"fundchannel","setchannel","sendpay"} & set(t.server.calls))

    @unittest.skipIf(os.getuid()==0,"Installer requires non-root")
    def test_cln(self):
        self.exercise("cln")

    def test_lnd(self):
        self.exercise("lnd")
