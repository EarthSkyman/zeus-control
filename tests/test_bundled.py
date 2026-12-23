import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest

import bundled
from settings import Settings


class Bundles(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path=Path(d.name)/"options.conf"
        self.path.write_text(bundled.render({},json.dumps(dict(instance="",active=[],enabled=[],changed=[]))))
        self.scope=SimpleNamespace(owner="node")
        self.active=set()
        self.admin=Settings(lambda *a,**kw:dict(configs={"experimental-dual-fund":{"set":False}}),
                            lambda *a:None,self.path,Path(__file__).parents[1]/"options.json",
                            active_plugins=lambda:self.active,plugin_site=dict(instance="one",gid=os.getgid(),
                            installed=set(bundled.PROFILES)))
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE jobs (body TEXT)")

    def args(self,name="funder",**changes):
        p=next(x for x in self.admin.plugins() if x["name"]==name)
        return dict(action="plugin",name=name,enabled=True,fields=p["values"]|changes)

    def call(self,args,safe=False):
        return self.admin.change(args,self.scope,self.db,safe=safe)

    def commit(self,args):
        review=self.call(args)
        self.call(dict(args,id=review["id"],confirm="ENABLE"))
        return review

    def test_safety_and_review_binding(self):
        args=self.args(**{"funder-policy":"match","funder-policy-mod":30})
        original=self.path.read_text()
        with self.assertRaises(ValueError):
            self.call(args,True)
        token=self.call(args)["id"]
        with self.assertRaises(ValueError):
            self.call(dict(args,id=token))
        approved=dict(args,id=token,confirm="ENABLE")
        with self.assertRaises(ValueError):
            self.call(approved,True)
        with self.assertRaises(ValueError):
            self.call(dict(approved,fields=args["fields"]|{"funder-policy-mod":31}))
        self.assertEqual(self.path.read_text(),original)
        self.call(approved)
        self.assertIn("funder-policy-mod=30\n",self.path.read_text())
        self.assertIn("experimental-dual-fund\n",self.path.read_text())
        with self.assertRaises(ValueError):
            self.call(approved)
        self.commit(self.args("offers",**{"fetchinvoice-noconnect":True}))
        self.assertTrue(self.admin.plugins()[0]["pending"])
        self.assertEqual(self.admin.plugins()[0]["values"]["funder-policy-mod"],30)
        self.commit(dict(args,enabled=False))
        self.assertNotIn("funder-policy-mod",self.path.read_text())
        self.assertIn("disable-plugin=funder",self.path.read_text())

    def test_confidential_fields_and_boundaries(self):
        key="exposesecret-passphrase"
        secret="lab-only-passphrase"
        review=self.commit(self.args("exposesecret",**{key:secret}))
        self.assertNotIn(secret,str(review)+str(self.admin.plugins())+str(self.admin.view()))
        self.assertNotIn(secret,str(self.db.execute("select terms from config_reviews").fetchall()))
        self.assertEqual(self.path.stat().st_mode & 0o777,0o640)
        self.commit(self.args("keysend"))
        self.assertIn(secret,self.path.read_text())
        for bad in ["bad\nplugin=/tmp/other","bad\rvalue","bad\x00"]:
            with self.assertRaises(ValueError):
                self.call(self.args("exposesecret",**{key:bad}))
        with self.assertRaises(ValueError):
            self.call(dict(self.args(),name="../funder"))
        with self.assertRaises(ValueError):
            self.call(self.args(**{"funder-policy":"match","funder-policy-mod":201}))

    def test_each_profile_roundtrip(self):
        for p in self.admin.plugins():
            name=p["name"]
            values=p["values"]
            for key,v in {"experimental-lsps2-promise-secret":"1"*64,"exposesecret-passphrase":"test",
                          "clnrest-port":3010,"wss-bind-addr":"127.0.0.1:1234"}.items():
                if key in values:
                    values[key]=v
            expected={name:bundled.validate(name,values,{})}
            with self.subTest(name=name):
                self.assertEqual(bundled.parse(bundled.render(expected,"{}"))[0],expected)
