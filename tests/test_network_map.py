"""Network observations and route recovery using only synthetic data."""
import json
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import economics as eco
from manager import Manager
from test_control import channel, edge


class NetworkMap(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.m = Manager(home.name, self.fail, lambda: {"id":"Z"}, set(), "")
        self.s = SimpleNamespace(owner="Z", channels={"a":channel("a",90)},
            edges=[edge("A","B"),edge("B","A"),edge("A","B","parallel"),
                   dict(edge("B","C","private"),public=False),edge("Z","A","0a")],
            info={"alias":"Home"},peers={"A":{"alias":"Alpha"}},connected=set())
        self.m.snapshot = lambda:self.s
        self.db = sqlite3.connect(self.m.home/"control.sqlite")
        self.addCleanup(self.db.close)
        eco.map_schema(self.db)
        self.now = 1800000000

    def read(self,action="network_map",**kw):
        with patch("economics.time.time",return_value=self.now):
            return self.m.handle(dict(action=action,node="Z",**kw))

    def test_availability_per_observed_cycle(self):
        def stats():
            return eco.availability(self.db, "Z", self.now)
        self.s.edges[0]["active"] = False
        self.read()
        eco.record_map(self.db, self.s, self.now)
        self.assertEqual(stats()["B"], dict(enabled=1, samples=1))
        self.assertNotIn("C", stats())  # private
        self.assertNotIn("Z", stats())
        self.assertFalse(eco.availability(self.db,"other",self.now))
        self.now += 3600
        self.s.edges[2]["active"] = False
        self.s.connected.add("B")
        eco.record_map(self.db,self.s,self.now)
        self.assertEqual(stats()["B"], dict(enabled=1,samples=2))
        self.now += 3600
        self.s.edges = [edge("B","A"),dict(edge("A","B"),active=None)]
        eco.record_map(self.db,self.s,self.now)
        self.assertEqual(stats()["B"], dict(enabled=1,samples=2))
        self.now += 30*eco.DAY
        self.assertFalse(stats())
        self.s.edges = [dict(edge("A","B"),active=False)]
        eco.record_map(self.db,self.s,self.now)
        self.assertEqual(stats()["B"], dict(enabled=0,samples=1))

    def test_direct_history_backfill_and_parallel_channels(self):
        def stats():
            return eco.availability(self.db, "Z", self.now, direct=True)
        self.s.channels["second"] = dict(self.s.channels["a"],id="second",scid="parallel2")
        self.read()
        # Simulate a previous release with a map but no uptime tables.
        self.db.execute("DROP TABLE connection_cycles")
        self.db.execute("DROP TABLE peer_connections")
        self.assertEqual(stats(), {})
        eco.map_schema(self.db)
        self.now += 3600
        self.s.connected.add("A")
        eco.record_map(self.db,self.s,self.now)
        for _ in range(2):
            eco.backfill_connections(self.db,"Z",self.now)
        self.assertEqual(stats(), {"A":dict(enabled=1,samples=2)})
        self.assertEqual(self.read()["nodes"]["A"]["missed"],0)
        self.s.connected.clear()
        self.now += 3600
        eco.record_map(self.db,self.s,self.now)
        self.assertEqual(stats()["A"],dict(enabled=1,samples=3))
        self.assertEqual(self.read()["nodes"]["A"]["missed"],1)
        self.now += 30*eco.DAY
        self.assertFalse(stats())
        eco.record_map(self.db,self.s,self.now)
        self.assertEqual(stats()["A"],dict(enabled=0,samples=1))

    def test_map_scores(self):
        eco.schema(self.db)
        self.db.execute("CREATE TABLE jobs(id TEXT,body TEXT)")
        self.s.forward_history=[dict(status="settled",received_time=self.now-1,
            in_channel="other",out_channel="0a",out_msat=100000,fee_msat=130)]
        attempts=[dict(at=self.now-age,amount=100000,fee=50,result=result,route=[dict(channel="second")])
                  for age,result in [(1,"settled"),(2,"failed"),(31*eco.DAY,"settled")]]
        self.db.execute("INSERT INTO jobs VALUES('job',?)",(json.dumps(dict(node="Z",kind="balance",
            status="complete",attempts=attempts)),))
        self.db.commit()
        self.s.edges.extend([edge("Z","A","second"),edge("Z","C","third")])
        nodes=self.read()["nodes"]
        self.assertGreater(nodes["Z"]["central"],0)
        self.assertEqual(nodes["Z"]["profit"],80)
        self.assertEqual(nodes["A"]["profit"],80)
        self.assertNotIn("profit",nodes["B"])
        self.assertNotIn("profit",nodes["C"])

    def test_graph_scope_and_cache(self):
        result = self.read()
        self.assertEqual(set(result["nodes"]),{"Z","A","B"})
        self.assertEqual(len(result["edges"]),3)
        self.assertEqual(result["nodes"]["A"]["alias"],"Alpha")
        self.assertNotIn("missed",result["nodes"]["B"])
        self.assertEqual((result["minutes"],result["threshold"]),(60,6))
        self.m.snapshot = self.fail
        self.assertEqual(result,self.read())
        self.assertNotIn("edges",self.read(known=self.now))
        self.read("map_settings",minutes=30,threshold=2)
        self.assertEqual(self.read()["minutes"],30)
        with self.assertRaises(ValueError):
            self.read("map_settings",minutes=0,threshold=1)
        with self.assertRaises(ValueError):
            self.m.handle(dict(action="network_map",node="X"))

    def test_history_retention_and_streaks(self):
        self.read()
        eco.record_map(self.db,self.s,self.now+20)
        self.assertEqual(len(self.read()["times"]),1)
        for i in range(1,7):
            eco.record_map(self.db,self.s,self.now+i*3600)
        self.assertEqual(self.read()["nodes"]["A"]["missed"],7)
        self.s.connected.add("A")
        self.s.edges = self.s.edges[2:]
        eco.record_map(self.db,self.s,self.now+7*3600)
        self.assertEqual(self.read()["nodes"]["A"]["missed"],0)
        self.assertNotIn("ab", self.read()["edges"])
        self.assertIn("ab",self.read(at=self.now)["edges"])
        old=self.now
        self.now += eco.KEEP + 1
        eco.record_map(self.db,self.s,self.now)
        with self.assertRaises(ValueError):
            self.read(at=old)
        self.assertFalse(self.db.execute("SELECT 1 FROM network_maps WHERE at=?",(old,)).fetchone())

    def test_legacy_recovery_whitelist(self):
        self.db.execute("CREATE TABLE jobs(id TEXT,body TEXT)")
        route=[dict(channel="0a",id="A",amount_msat=105,extra="discard"),
               dict(channel="0b",id="Z",amount_msat=100)]
        job=dict(node="Z",attempts=[dict(label="l",route=route)])
        self.db.execute("INSERT INTO jobs VALUES('run',?)",(json.dumps(job),))
        row=(self.now,json.dumps(dict(run="run",path=["0a","0b"])),"l")
        result=eco.map_attempts(self.db,"Z",[row])[0]
        self.assertEqual(result["hops"],[["A",105],["Z",100]])
        self.assertNotIn("hops",eco.map_attempts(self.db,"other",[row])[0])
