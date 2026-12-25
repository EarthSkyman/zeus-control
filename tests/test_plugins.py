import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import plugins


class PluginTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.s = SimpleNamespace(owner="node",caps={},channels={
            i:dict(peer=i,owned=x,capacity=100) for i,x in enumerate((5,25,50,75,90))})
        self.rev = 0

    def change(self,op,**kwargs):
        out = plugins.manage(self.db,self.s,dict(node="node",action="plugin_change",
            plugin="liquidity-band",revision=self.rev,confirm=True,operation=op,**kwargs))
        self.rev = out["revision"]
        return out

    def test_signature(self):
        raw = json.loads(plugins.SEED)
        raw["signature"] = "00"*64
        with self.assertRaises(ValueError):
            self.change("catalog",catalog=json.dumps(raw))
        with self.assertRaises(ValueError):
            self.change("catalog",catalog=plugins.SEED)
        with self.assertRaises(ValueError):
            self.change("catalog",catalog="bad")
        self.assertEqual(self.rev,0)

    def test_update(self):
        self.change("install")
        self.assertEqual(self.change("enable")["panels"][0]["values"],
                         dict(below=1,inside=3,above=1,local_percent=49))
        self.change("configure",threshold=10)
        new = plugins.decode(plugins.SEED)
        new["sequence"] += 1
        new["packages"][0]["version"]="2.0.0"
        with patch.object(plugins,"decode",return_value=new):
            self.assertEqual(self.change("catalog",catalog="fixture")["plugins"][0]["update"],"2.0.0")
        out = self.change("update")
        self.assertFalse(out["panels"])
        self.assertEqual(out["plugins"][0]["threshold"],10)
        self.change("enable")
        self.change("remove",keep=True)
        self.assertEqual(self.change("install")["plugins"][0]["threshold"],10)

    def test_restore(self):
        self.change("install")
        out = self.change("enable")
        self.change("remove")
        restored = self.change("restore",backup=json.dumps(out["backup"]))
        self.assertTrue(restored["plugins"][0]["installed"])
        self.assertFalse(restored["panels"])

    def test_boundaries(self):
        self.change("install")
        for t in (0,50,True):
            with self.assertRaises(ValueError):
                self.change("configure",threshold=t)
        self.rev=0
        with self.assertRaises(ValueError):
            self.change("enable")
        self.assertFalse(plugins.panels(self.db,self.s))
        self.assertFalse(plugins.compatible(dict(api=2,backends=["cln"]),self.s))
        self.assertFalse(plugins.compatible(dict(api=1,backends=["lnd"]),self.s))
