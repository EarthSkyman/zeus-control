"""Lossless upgrade, mixed history, interruption and expiry with synthetic records."""
import sqlite3
import unittest
import zlib

import decision_store
import live_store as live
import market_store as market
import obs_codec as codec
import observations

T = 1798621200000000007


class Compact(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("pragma trusted_schema=off")
        live.migrate(db, "test", 2048, T)
        market.migrate(db, "test")
        decision_store.migrate(db, "test")
        db.execute("create table forward_checks(known integer primary key, through integer)")
        db.commit()

    def migrate(self, now=None):
        db = self.db
        codec.install(db)
        for table in codec.TABLES:
            cursor = None
            while True:
                cursor = codec.compact(db, table, cursor, now)
                if cursor is None:
                    break

    def test_scans(self):
        db = self.db
        checks = [(T + 10*i, T + 3*i - 1) for i in range(260)]
        db.executemany("insert into forward_checks values(?,?)", checks)
        self.migrate()
        self.assertEqual(list(codec.checks(db, T, T+3000)), checks)
        for i in (0, 127, 128, 255, 257):
            self.assertEqual(tuple(codec.latest(db, T+10*i+1)), checks[i])
        codec.add_check(db, T+10, T)
        codec.add_check(db, T+5, T-1)
        checks.insert(1, (T+5, T-1))
        self.assertEqual(list(codec.checks(db, T, T+3000)), checks)
        codec.expire_checks(db, T+1279)
        self.assertIsNone(codec.latest(db, T+1279))
        self.assertEqual(list(codec.checks(db, T, T+3000)), checks[129:])

    def test_events(self):
        db = self.db
        e = dict(peer="ab"*32, at=T, kind="ping", reason="unknown", durationNs=8888888888888,
                 index=42, attempt=False)
        sample = dict(e, index=None, attempt=None, kind="online sample", durationNs=None)
        other = dict(e, index=43, extra="future")
        market.record(db, "events", T, 15, events=[e, sample, other])
        before = list(codec.events(db, "order by id"))
        report = market.reliability(db, T)
        self.migrate()
        market.record(db, "events", T+1, 15, events=[e, sample, other])
        self.assertEqual(list(codec.events(db, "order by id")), before)
        self.assertEqual(market.reliability(db, T+1), report)
        self.assertEqual(db.execute("select uses from event_peers").fetchone()[0], 2)
        live.roll_oldest(db, "market_events", {"pings": 3}, 0)
        self.assertEqual([x[0] for x in codec.events(db)], [2])
        db.execute("delete from market_events")
        self.assertEqual(db.execute("select count(*) from event_peers").fetchone()[0], 0)

    def test_channel_blocks(self):
        db = self.db
        for n in range(45):
            ch = dict(generation="abc", scid="1x1x1", aliases=[], outbound=n,
                      inbound=44-n, local=dict(base=1001, ppm=7), enforced=None)
            live.record(db, [ch], T+n, T+n, "test", 0, True)
        before = list(map(tuple, db.execute("select * from live_channels order by id")))
        db.commit()
        with self.assertRaises(RuntimeError), db:
            self.migrate()
            raise RuntimeError()
        self.assertEqual(list(map(tuple, db.execute("select * from live_channels order by id"))), before)
        self.assertEqual(live.state(db, "test")["version"], 1)
        self.migrate(T+45)
        self.migrate()
        read = codec.channel_reader(db)
        self.assertEqual([(i, codec.channel_ref(db, ref), a, b, read(i, body))
                          for i, ref, a, b, body in db.execute("select * from live_channels order by id")], before)
        self.assertEqual(live.associated(db, "1x1x1", T+31)["outbound"], 31)
        self.assertEqual(live.associated(db, "1x1x1", T+44), ch)
        live.prune(db, T + live.WINDOW*live.NS + 17)
        self.assertIsNone(live.associated(db, "1x1x1", T+15))
        self.assertEqual(live.associated(db, "1x1x1", T+16)["outbound"], 16)
        db.execute("update channel_blocks set body=zeroblob(50)")
        with self.assertRaises((ValueError, zlib.error)):
            live.associated(db, "1x1x1", T+16)

    def test_market(self):
        db = self.db
        for i in range(65):
            market.record(db, "graph", T+i, 60, {"a": {"sourceTime": T+i}})
        before = [market.reconstruct(db, "graph", T+i) for i in range(65)]
        self.migrate(T+65)
        self.assertEqual([market.reconstruct(db, "graph", T+i) for i in range(65)], before)
        market.expire(db, T+15+market.WINDOW)
        self.assertEqual(market.reconstruct(db, "graph", T+64), before[-1])
        size = db.execute("pragma page_count").fetchone()[0]*4096
        report = observations.storage_report(db, size, T)
        group = next(r for r in report["rows"] if r["label"] == "Market snapshots")
        self.assertEqual(group["size"], sum(r[1] for r in group["parts"]))

    def test_payments(self):
        db = self.db
        row = ("journal", "ab"*32, "12"*32, T, T+1, codec.encode(dict(fee=101, hops=["ff"*32]*10)))
        db.execute("insert into own_activity values(?,?,?,?,?,?)", row)
        self.migrate()
        self.migrate()
        s, r, p, a, t, b = db.execute("select * from own_activity where payment=?",
                                     (codec.binary(row[2]),)).fetchone()
        self.assertIsInstance(b, bytes)
        self.assertEqual((s, codec.text(r), codec.text(p), a, t, codec.activity(b)), row)

    def test_ledger_and_samples(self):
        db = self.db
        state = live.state(db, "test")
        for i, status in enumerate(("settled", "failed", "local_failed")):
            part = dict(receipt=T+i, resolution=T+10+i, status=status, incoming="a", outgoing="b",
                        fee_msat=511 if not i else None, attempt=dict(beforeStart=T-1, outbound=1257))
            live.accept(db, state, "c:"+str(i), part, T+12, "native")
        db.execute("insert into live_verified(at,body) values(?,?)", (T, '{"base":17,"ppm":120}'))
        live.record(db, [], T, T+1, "test", 0, True)

        def protected():
            return [list(map(tuple, db.execute("select * from "+table+" order by id")))
                    for table in ("live_parts", "live_history", "live_samples", "live_verified")]

        before = protected()
        self.assertEqual(len(before[0]), 3)
        self.migrate()
        self.assertEqual(protected(), before)
