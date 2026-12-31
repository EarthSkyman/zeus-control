import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import inventory as inv
import web


class Node:
    lnd = False

    def __init__(self, cfg):
        self.lnd = cfg.get("backend") == "lnd"

    def read(self, method, params=None):
        if method == "listconfigs":
            return {"configs": {}}
        if method == "listforwards":
            return {
                "forwards": [
                    dict(
                        status="settled",
                        received_time=101.2,
                        in_channel="1x1x1",
                        out_channel="2x2x2",
                        out_msat=10,
                        fee_msat=2,
                        payment_hash="SECRET",
                    )
                ]
                * 2
                + [
                    dict(status="settled", received_time=110),
                    dict(status="local_failed", received_time=102, failcode=7),
                    dict(status="failed", received_time=103),
                ]
            }
        if method == "listnetworkevents":
            return {
                "networkevents": [
                    dict(type=k, timestamp=104, peer_id="SECRET")
                    for k in ("ping", "disconnect")
                ]
            }
        if method == "listpeerchannels":
            return {"channels": [dict(peer_id="same", alias=k) for k in ["old", "new"]]}
        if method == "/v1/switch":
            return {
                "forwarding_events": [
                    dict(
                        timestamp_ns="101200000000",
                        chan_id_in="1",
                        chan_id_out="2",
                        amt_out_msat="10",
                        fee_msat="2",
                    )
                ]
            }
        if method == "listsendpays":
            raise PermissionError()
        if method == "listinvoices":
            raise TimeoutError()
        raise NotImplementedError()


class Inventory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.cfg = {"node": "owner"}
        self.path = self.home / "control.sqlite"
        db = sqlite3.connect(self.path)
        db.executescript("""
        create table economic_events(node,ref,at,incoming,outgoing,volume,fee);
        insert into economic_events values('owner','legacy',101,'1x1x1','2x2x2',10,2);
        insert into economic_events values('other','other',101,'1x1x1','2x2x2',10,2);
        create table jobs(id,body);
        create table simple_attempts(node,label,outcome,at,detail);
        create table fee_history(node,channel,hour,at);
        insert into fee_history values('owner','a',0,100),('owner','b',0,101);
        """)
        db.execute(
            "insert into jobs values(1,?)",
            (
                json.dumps(
                    dict(
                        node="owner",
                        id="j",
                        created=100,
                        kind="balance",
                        status="finished",
                        attempts=[
                            dict(label="SECRET", amount=45, at=102, result="settled"),
                            dict(label="SECRET2", amount=4, result="prepared"),
                        ],
                    )
                ),
            ),
        )
        db.execute(
            "insert into simple_attempts values('owner','SECRET','settled',105,?)",
            (json.dumps(dict(run="j", amount=45)),),
        )
        db.commit()
        db.close()

    def scan(self, **kw):
        return inv.scan(self.home, self.cfg, 1, 86400, Node, **kw)

    def test_inventory(self):
        before = self.path.read_bytes()
        r = self.scan()
        self.assertEqual(self.scan(), r)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(list(self.home.iterdir()), [self.path])
        by = {x["name"]: x for x in r["sources"]}
        self.assertEqual(by["payments"]["status"], "denied")
        self.assertEqual(by["invoices"]["status"], "incomplete")
        self.assertEqual(by["network_maps"]["status"], "unsupported")
        self.assertEqual(
            by["Open and pending"]["details"]["Peers with multiple channels"], 1
        )
        self.assertEqual(by["Rebalance overlap"]["details"]["In both logs"], 1)
        self.assertEqual(by["Rebalance overlap"]["details"]["unresolved"], 1)
        self.assertEqual(by["fee_history"]["details"]["Distinct sampled hours"], 1)
        self.assertEqual(by["forwards"]["details"]["failed"], 1)
        self.assertEqual(by["forwards"]["details"]["local_failed"], 1)
        self.assertEqual(r["recovery"]["Already recorded · matching parts"], 1)
        self.assertEqual(r["recovery"]["Potential additions · observed surplus"], 1)
        self.assertEqual(r["recovery"]["Ambiguous or conflicting · overlaps"], 2)
        self.assertEqual(r["recovery"]["Unavailable · missing match fields"], 1)

    def test_lnd(self):
        self.cfg["backend"] = "lnd"
        file = self.home / "forward-failures.sqlite"
        db = sqlite3.connect(file)
        db.executescript(
            "create table failures(node,ref,stamp,src,dst);insert into failures values('owner','a',101000000000,1,2);"
        )
        db.close()
        before = file.read_bytes()
        by = {x["name"]: x for x in self.scan()["sources"]}
        self.assertEqual(by["failures"]["count"], 1)
        self.assertEqual(by["forwards"]["details"]["settled"], 1)
        self.assertEqual(file.read_bytes(), before)

        class Pages:
            lnd = True

            def read(self, path, q=None):
                return (
                    {"forwarding_events": [{}] * 500, "last_offset_index": 500}
                    if not q["index_offset"]
                    else {"forwarding_events": [{}]}
                )

        self.assertEqual(len(list(inv.pages(Pages(), "forwards", 0, 200))), 501)

    def test_snapshot(self):
        facts = self.scan(save=True)
        self.assertNotIn("SECRET", json.dumps(facts))
        with patch("shutil.disk_usage") as disk:
            disk.return_value.free = 0
            with self.assertRaises(OSError):
                inv.preserve(self.home, facts)
        with patch("os.rename", side_effect=OSError):
            with self.assertRaises(OSError):
                inv.preserve(self.home, facts)
        self.assertEqual(list(self.home.iterdir()), [self.path])
        result = inv.preserve(self.home, facts)
        self.assertEqual(result["status"], "Verified")
        with self.assertRaises(FileExistsError):
            inv.preserve(self.home, facts)
        self.scan()
        self.assertEqual(result, inv.snapshot_status(self.home))
        path = self.home / inv.SNAP / "facts.json"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        path.write_bytes(b"bad")
        self.assertIn("failed", inv.snapshot_status(self.home)["status"])

    def test_isolation(self):
        req = dict(action="history_inventory", node="owner", refresh=True)
        for arg in ({"node": "other"}, {"days": 999}, {"_v1": True}):
            self.assertIn(
                "error",
                json.loads(web.invoke(self.home, self.cfg, json.dumps(req | arg))),
            )
        stop = threading.Event()

        def fail(*args):
            stop.wait(2)
            raise TimeoutError()

        with patch.object(inv, "scan", side_effect=fail) as scanner:
            for i in range(3):
                self.assertTrue(inv.request(self.home, self.cfg, req)["running"])
            stop.set()
            for _ in range(60):
                r = inv.request(self.home, self.cfg, dict(node="owner"))
                if not r["running"]:
                    break
                time.sleep(0.01)
            self.assertEqual(scanner.call_count, 1)
            self.assertIn("failed", r["message"])
