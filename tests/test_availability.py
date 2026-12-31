"""OBS-07 single-profile acceptance using the real local writer and read handlers."""

import json, time, unittest, sqlite3
from unittest.mock import patch
import test_live, test_market, availability as av, evidence as ev, live_fields, live_store as ls, web
from live_store import NS
from live_fields import digest


def channel(i, room=100000000):
    p = dict(
        base=1000, ppm=0, disabled=False, minimum=1, maximum=500000000, inbound_base=0, inbound_ppm=0
    )
    return dict(
        generation=str(i) * 64 + ":0",
        channel_id=str(i) * 64,
        scid=f"1x1x{i}",
        peer=test_market.B,
        aliases=[],
        connected=True,
        state="CHANNELD_NORMAL",
        locks=[],
        slots=[12, 13],
        limits=[500000000] * 2,
        outbound=room,
        inbound=100000000,
        local=p,
        remote_policy=p,
        capacity=500000000,
    )


def populate(w, t):
    with w.m.transaction() as db:
        s = ls.state(db, w.binding)
        db.execute("update live_state set boundary=?,since=?", (t, t))
        s["boundary"] = t
        for sec in range(0, 3000, 60):
            at = t + sec * NS
            ls.record(
                db,
                [channel(1), channel(2, 0 if 600 <= sec < 1800 else 100000000), channel(3)],
                at - 1,
                at,
                "periodic",
                None,
                True,
            )
        for i, sec in enumerate((101, 701, 1799, 1801, 3100), 1):
            at = t + sec * NS
            x = dict(
                incoming="1x1x1",
                outgoing="1x1x2",
                receipt=at,
                native=at,
                resolution=at + 1,
                status="settled",
                in_msat=10001000,
                out_msat=10000000,
                fee_msat=1000,
            )
            if sec == 1799:
                x.update(incoming="1x1x2", outgoing="1x1x1")
            if sec == 701:
                x.update(status="failed")
            ls.accept(db, s, "c:" + str(i), x, at + 2, "fixture")
        db.execute(
            "insert into live_gaps(feed,start,stop,reason) values('liquidity',?,?,?)",
            (t + 3000 * NS, t + 3600 * NS, "paused"),
        )


def query(w, t):
    return dict(
        node=w.cfg["node"],
        action="availability",
        operation="page",
        start=str(t),
        end=str(t + 3600 * NS),
        known="0",
        revision=0,
        channel="",
        other="",
        amount="10000000",
        side="out",
        filter="all",
        offset=0,
    )


class Hour(unittest.TestCase):
    setUp = test_live.Tests.setUp
    start = test_live.Tests.start
    req = test_live.Tests.req

    def setup_hour(self):
        self.start()
        self.a = int(time.time() - 3700) * NS
        populate(self.w, self.a)
        self.r = query(self.w, self.a)
        options = list(self.ask()["options"])
        self.r.update(channel=options[1], other=options[0])

    def ask(self, **kw):
        raw = json.dumps(self.r | kw).encode()
        return json.loads(web.invoke(self.home, self.cfg, raw, self.m, self.w))["analysis"]

    def projected(self):
        slots = live_fields.project_channel(dict(test_live.ch(), max_accepted_htlcs=12))["slots"]
        self.assertEqual(slots, [12, None])
        with self.m.transaction() as db:
            db.execute(
                "update live_channels set body=json_set(body,'$.slots',json(?))", (json.dumps(slots),)
            )
            f = json.loads(db.execute("select body from live_parts where id=3").fetchone()[0])
            t = self.a + 2500 * NS
            f.update(receipt=t, native=t, resolution=t + 1, known=t + 2)
            db.execute(
                "insert into live_parts(epoch,ref,first,seen,status,body) values(1,'c:extra',?,?,'settled',?)",
                (t + 2, t + 2, json.dumps(f)),
            )

    def gap(self, name, start, end):
        with self.m.transaction() as db:
            db.execute(
                "insert into live_gaps(feed,start,stop,reason) values(?,?,?,'pause')",
                (name, self.a + start * NS, self.a + end * NS),
            )

    def test_projected_room(self):
        self.setup_hour()
        self.projected()
        r = self.ask()
        e = r["firstShortage"]
        self.assertEqual(
            (int(e["start"]), int(e["lastShort"]), int(e["restoredAt"])),
            tuple(self.a + i * NS for i in (600, 1740, 1800)),
        )
        self.assertEqual((e["reverseParts"], e["knownMsat"], r["reverseParts"]), (1, 10001000, 2))
        self.assertEqual(r["firstBlock"]["reverseParts"], 1)
        safe = self.ask(operation="support")["shortage"]
        self.assertEqual((safe["reverseParts"], safe["restored"]), (1, True))
        self.assertNotIn("start", safe)
        self.assertIsNone(r["firstBlock"]["nextFeasible"])
        self.assertEqual(r["elapsed"]["feasible"], 0)
        self.assertIsNone(r["rate"])
        with self.m.transaction() as db:
            db.execute(
                "update live_parts set body=json_set(body,'$.outgoing','1x1x3','$.in_msat',null) where id=3"
            )
        e = self.ask()["firstShortage"]
        self.assertEqual((e["pairParts"], e["reverseParts"], e["missingAmounts"]), (0, 1, 1))
        with self.m.transaction() as db:
            db.execute(
                "update live_parts set body=json_set(body,'$.resolution',?) where id=3",
                (self.a + 3601 * NS,),
            )
        e = self.ask()["firstShortage"]
        self.assertEqual((e["reverseParts"], e["unresolvedTiming"]), (0, 1))
        self.gap("liquidity", 910, 1010)
        e = self.ask()["shortages"]
        self.assertEqual(len(e), 2)
        self.assertIsNone(e[0]["restoredAt"])
        self.assertEqual(int(e[1]["restoredAt"]), self.a + 1800 * NS)

    def test_receive_and_disconnect(self):
        self.setup_hour()
        with self.m.transaction() as db:
            db.execute(
                "update live_channels set body=json_set(body,'$.inbound',10000999,'$.connected',json('false')) where json_extract(body,'$.outbound')=0"
            )
        r = self.ask(side="in")
        e = r["firstShortage"]
        self.assertEqual((e["shortfall"], e["required"], e["knownMsat"]), (1, 10001000, 0))
        self.assertIn("receive disconnected", e["conditions"])
        with self.m.transaction() as db:
            db.execute("update live_parts set body=json_set(body,'$.status','settled') where id=2")
        self.assertEqual(self.ask(side="in")["firstShortage"]["knownMsat"], 10000000)
        self.assertEqual(int(e["restoredAt"]), self.a + 1800 * NS)
        self.gap("policy", 900, 1000)
        self.assertIsNone(self.ask(side="in")["firstShortage"]["restoredAt"])
        with self.m.transaction() as db:
            db.execute("update live_channels set body=json_remove(body,'$.local.base')")
        self.assertIsNone(self.ask(side="in")["firstShortage"])

    def test_second_shortage_and_price(self):
        self.setup_hour()
        with self.m.transaction() as db:
            c = channel(2, 0)
            ls.record(
                db,
                [channel(1), c, channel(3)],
                self.a + 2400 * NS - 1,
                self.a + 2400 * NS,
                "periodic",
                None,
                True,
            )
            db.execute(
                "delete from live_samples where at=? and id=(select max(id) from live_samples)",
                (self.a + 2400 * NS,),
            )
        episodes = self.ask()["shortages"]
        self.assertEqual(len(episodes), 2)
        self.assertEqual(int(episodes[1]["start"]), self.a + 2400 * NS)
        with self.m.transaction() as db:
            db.execute(
                "update live_channels set body=json_set(body,'$.inbound',0) where ref=?",
                (channel(1)["generation"],),
            )
            db.execute(
                "update live_channels set body=json_set(body,'$.local.base',2000) where start=?",
                (self.a + 600 * NS,),
            )
        r = self.ask(side="in", channel=self.r["other"], other=self.r["channel"])
        self.assertEqual(r["firstShortage"]["stop"], "price changed")
        self.assertIsNone(r["firstShortage"]["restoredAt"])

    def test_predecessor_pause(self):
        self.setup_hour()
        for name in ("policy", "liquidity"):
            self.gap(name, 80, 95)
            for start in (70, 95, 96):
                r = self.ask(start=str(self.a + start * NS), end=str(self.a + 120 * NS))
                source = next(f for f in r["sources"] if f["source"] == name)
                self.assertEqual(r["aligned"], 0)
                self.assertEqual(r["elapsed"]["feasible"], 10 * NS if start == 70 else 0)
                self.assertEqual(source["coveredNs"], r["elapsed"]["feasible"])
                self.assertIsNone(r["events"][0]["quotedIngress"])
            with self.m.transaction() as db:
                db.execute("delete from live_gaps where reason='pause'")

    def test_rate_intersection(self):
        self.setup_hour()
        self.bracket()
        self.gap("forwards", 0, 600)
        for start in (0, 200):
            r = self.ask(start=str(self.a + start * NS), end=str(self.a + 600 * NS))
            self.assertIsNone(r["rate"])
            self.assertEqual(r["intensity"]["eligibleNs"], 0)
            self.assertEqual(r["gross"]["fees"], 0 if start else 1000)
        r = self.ask()
        self.assertEqual((r["intensity"]["count"], r["intensity"]["eligibleNs"]), (1, 1200 * NS))
        self.assertEqual(sum(f["rateCounted"] for f in r["events"]), 1)
        self.assertEqual(
            sum(int(v["end"]) - int(v["start"]) for v in r["intervals"] if v["rateEligible"]), 1200 * NS
        )
        self.assertEqual(
            self.ask(start=str(self.a + 2000 * NS), end=str(self.a + 2100 * NS))["rate"]["numerator"], 0
        )
        with self.m.transaction() as db:
            db.execute("delete from forward_checks where through=?", (self.a + 1805 * NS,))
        self.assertEqual(self.ask()["intensity"]["count"], 0)

    def test_history_and_stream(self):
        self.setup_hour()
        self.bracket()
        with self.m.transaction() as db:
            db.execute(
                "insert into live_parts(epoch,ref,first,seen,status,body) select epoch,'s:mirror',first,seen,status,body from live_parts where id=1"
            )
            db.execute("update live_parts set body=json_set(body,'$.receipt',null) where id=1")
        with patch.object(self.w, "fork", True):
            r = self.ask()
        self.assertEqual(r["gross"]["fees"], 3000)
        self.assertIsNone(r["rate"])
        self.assertEqual(r["intensity"]["reason"], "receipt order unavailable")

    def test_pending_cutoff(self):
        self.setup_hour()
        self.bracket()
        b = int(self.r["end"])
        with self.m.transaction() as db:
            ev.ms.migrate(db, digest([1, self.w.binding, 1]))
            db.execute("update market_state set enabled=1")
            db.execute(
                "update live_parts set status='offered',body=json_set(body,'$.status','offered','$.fee_msat',null,'$.resolution',null,'$.known',null) where id in (1,3)"
            )
            db.execute(
                "update live_history set body=(select body from live_parts where id=1) where part=1"
            )
        r = self.ask()
        self.assertEqual(
            (r["unresolvedOutcomes"], r["unresolvedScope"], r["gross"]["fees"]), (1, 0, 2000)
        )
        self.assertIsNone(r["expenses"]["net"])
        self.assertEqual(self.ask(operation="support")["netReason"], r["netReason"])
        with self.m.transaction() as db:
            db.execute(
                "update live_parts set status='failed',seen=?,body=json_set(body,'$.status','failed','$.resolution',?,'$.known',?) where id=1",
                (b + NS, b - 1, b + NS),
            )
        later = self.ask()
        self.assertEqual(later["unresolvedOutcomes"], 0)
        self.assertTrue(later["events"][0]["laterKnowledge"])
        self.assertIsNotNone(later["expenses"]["net"])
        pinned = self.ask(known=str(b + 2))
        self.assertEqual(pinned["outcomes"], r["outcomes"])
        self.assertIsNone(pinned["expenses"]["net"])
        with self.m.transaction() as db:
            db.execute("update live_parts set body=json_set(body,'$.out_msat',null) where id=1")
        self.assertIsNone(self.ask()["expenses"]["net"])

    def test_selected_hours(self):
        self.setup_hour()
        self.bracket()
        before = self.ask()
        self.assertEqual(before["intensity"]["count"], 2)

        def edit(rev, start, end, kind="channel", key=None, active=True):
            note = dict(
                type=kind,
                key=key or self.r["channel"],
                start=str(self.a + start * NS),
                end=str(self.a + end * NS),
                origin="manual",
                purpose="test",
                confidence="confirmed",
                exclude=True,
                active=active,
            )
            ev.request(
                self.w,
                dict(
                    action="availability",
                    node=self.w.cfg["node"],
                    operation="edit",
                    revision=rev,
                    note=note,
                ),
            )

        edit(0, 0, 600)
        edit(1, 100, 500)
        edit(2, 0, 3600, "job")
        for mode in ("tests", "excluded"):
            r = self.ask(filter=mode)
            self.assertEqual(r["intensity"]["eligibleNs"], 1200 * NS)
            self.assertEqual(int(r["rate"]["numerator"]), 3 * int(r["rate"]["denominator"]))
            self.assertEqual(r["expenses"]["net"], before["expenses"]["net"])
            self.assertEqual(r["gross"]["fees"], 3000)
            self.assertEqual(r["elapsed"], before["elapsed"])
            for kw in (dict(offset=25), dict(operation="support")):
                self.assertEqual(self.ask(filter=mode, **kw)["intensity"], r["intensity"])
        edit(3, 0, 600, active=False)
        edit(4, 100, 500, active=False)
        self.assertEqual(self.ask(filter="tests")["rate"], before["rate"])
        edit(5, 0, 600, "owner", test_market.B)
        self.assertEqual(self.ask(filter="owned")["intensity"]["eligibleNs"], 1200 * NS)
        edit(6, 0, 3600, key=self.r["other"])
        self.assertIsNone(self.ask(filter="tests")["rate"])
        r = self.ask(filter="tests", other="")
        self.assertEqual((r["intensity"]["eligibleNs"], r["intensity"]["count"]), (1800 * NS, 0))

    def test_hour(self):
        self.setup_hour()
        r = self.ask()
        self.assertEqual(r["elapsed"], dict(feasible=1800 * NS, blocked=1200 * NS, unknown=600 * NS))
        self.assertIsNone(r["rate"])
        self.bracket()
        r = self.ask()
        self.assertEqual(r["rate"]["numerator"], 4 * r["rate"]["denominator"])
        self.assertEqual((r["aligned"], r["unaligned"], r["outcomes"]["failed"]), (2, 1, 1))
        self.assertEqual(
            (r["firstBlock"]["reverseParts"], int(r["firstBlock"]["nextFeasible"])),
            (1, self.a + 1800 * NS),
        )
        self.assertEqual(r["gross"]["fees"], 3000)
        self.assertTrue(r["reconciliation"]["matched"])
        self.assertEqual(self.ask(other="")["elapsed"], r["elapsed"])
        self.assertIsNone(self.ask(amount="500000000")["rate"])
        self.assertIsNone(self.ask(amount="1234")["ppm"])
        self.assertFalse(self.w.decisions.enabled or self.w.market.enabled)
        self.assertNotIn(test_market.B, json.dumps(r))

    def test_revision(self):
        self.setup_hour()
        before = self.ask()

        def edit(n, rev):
            return ev.request(
                self.w,
                dict(
                    action="availability", node=self.cfg["node"], operation="edit", revision=rev, note=n
                ),
            )

        note = dict(
            start=self.r["start"],
            end=self.r["end"],
            type="owner",
            key=test_market.B,
            origin="manual",
            confidence="confirmed",
            purpose="unknown",
            exclude=False,
            active=True,
        )
        edit(note, 0)
        with self.assertRaises(ValueError):
            edit(note, 0)
        self.assertEqual(self.ask(filter="owned")["aligned"], 0)
        note.update(type="channel", key=self.r["channel"], purpose="test", exclude=True)
        edit(note, 1)
        for option in ("tests", "excluded"):
            r = self.ask(filter=option)
            self.assertEqual(r["aligned"], 0)
            self.assertEqual(r["gross"]["fees"], before["gross"]["fees"])
            self.assertEqual(r["elapsed"], before["elapsed"])
        edit(dict(note, active=False), 2)
        self.assertEqual(self.ask(filter="tests")["aligned"], 2)
        self.assertEqual(self.ask(filter="tests", revision=2)["aligned"], 0)
        redacted = json.dumps(self.ask(operation="support"))
        for secret in (
            self.r["channel"],
            test_market.B,
            "1x1x1",
            "job",
            "owner",
            "annotation",
            "revision",
        ):
            self.assertNotIn(secret, redacted)
        for bad in (dict(node=test_market.B), dict(_v1=True), dict(amount="0"), dict(start="1")):
            with self.assertRaises(ValueError):
                ev.request(self.w, self.r | bad)

    def test_ties_and_splice(self):
        self.setup_hour()
        with self.m.transaction() as db:
            db.execute(
                "insert into live_samples(started,at,reason,delay,policies) values(?,?,'test',0,1)",
                (self.a + 60 * NS - 1, self.a + 60 * NS),
            )
        self.assertEqual(self.ask()["aligned"], 1)
        with self.m.transaction() as db:
            db.execute(
                "update live_channels set stop=? where ref=? and stop is null",
                (self.a + 2000 * NS, channel(2)["generation"]),
            )
            c = channel(4)
            c["scid"] = "1x1x2"
            db.execute(
                "insert into live_channels(ref,start,body) values(?,?,?)",
                (c["generation"], self.a + 2000 * NS, json.dumps(c)),
            )
        self.assertEqual(self.ask()["gross"]["parts"], 2)

    def test_alias_and_visibility(self):
        self.setup_hour()
        with self.m.transaction() as db:
            db.execute(
                "update live_channels set body=json_set(body,'$.aliases',json_array('1x1x1')) where ref=?",
                (channel(3)["generation"],),
            )
        r = self.ask()
        self.assertEqual(r["aligned"], 0)
        self.assertGreater(r["unresolvedScope"], 0)
        self.assertTrue(r["reconciliation"]["matched"])
        with self.m.transaction() as db:
            db.execute("update live_samples set policies=0")
        r = self.ask()
        self.assertEqual(r["elapsed"]["blocked"], 1200 * NS)
        self.assertEqual(r["elapsed"]["feasible"], 0)
        with self.m.transaction() as db:
            db.execute("delete from live_samples where at>?", (self.a,))
            db.execute("update live_samples set policies=1")
        self.assertEqual(self.ask()["elapsed"]["feasible"], 90 * NS)

    def test_poll_spans(self):
        self.start()
        with self.m.transaction() as db:
            for sec, ok, session in [
                (1, True, 1),
                (6, True, 1),
                (11, False, 1),
                (16, True, 1),
                (21, True, 2),
            ]:
                ev.record_poll(db, "payments", session, 1, sec * NS, ok)
            self.assertEqual(
                db.execute("select sum(stop-start) from poll_spans where ok").fetchone()[0], 5 * NS
            )
            ev.record_poll(db, "payments", 2, 1, 180 * av.DAY + 22 * NS, True)
            self.assertEqual(db.execute("select count(*) from poll_spans").fetchone()[0], 1)

    def bracket(self):
        a = self.a
        b = int(self.r["end"])
        with self.m.transaction() as db:
            ev.ds.migrate(db, digest([1, self.w.binding, 1]))
            db.execute("update decision_state set enabled=1")
            db.execute("create table forward_checks(known integer primary key,through integer)")
            db.executemany(
                "insert into forward_checks values(?,?)", ((t + 1, t) for t in range(a, b + 1, 5 * NS))
            )
            for name in ev.ds.PERIOD:
                db.execute("insert into decision_feeds values(?,'',?,0,0,'',0)", (name, b))
                for t in range(a, b + 1, ev.ds.PERIOD[name] * NS):
                    ev.record_poll(db, name, 1, 1, t, True)

    def test_net_requires_bracketing(self):
        self.setup_hour()
        self.bracket()
        b = int(self.r["end"])
        net = self.ask()["expenses"]["net"]
        self.assertEqual(int(net["numerator"]), 72 * int(net["denominator"]))
        self.assertIsNone(self.ask(known=str(b))["expenses"]["net"])
        with self.m.transaction() as db:
            db.execute("delete from poll_spans where name='payments'")
        self.assertIsNone(self.ask()["expenses"]["net"])

    def test_verified_correction_and_limits(self):
        self.setup_hour()
        a = self.a
        with self.m.transaction() as db:
            t = a + 100 * NS
            db.execute(
                "insert into live_verified(at,body) values(?,?)",
                (t, json.dumps(dict(channel="2" * 64, available=t))),
            )
            db.execute("update live_history set body=json_set(body,'$.status','offered') where part=1")
            db.execute("update live_parts set seen=seen+100 where id=1")
        out = self.ask()
        self.assertEqual(out["aligned"], 1)
        self.assertEqual(out["events"][0]["initialStatus"], "offered")
        self.assertEqual(out["events"][0]["outcome"], "settled")
        self.assertEqual(self.ask(offset=25)["gross"], out["gross"])
        with patch.object(ev, "bounded", side_effect=OverflowError):
            self.assertTrue(self.ask()["limited"])

    def test_waiting(self):
        self.start()
        d = self.w.decisions
        with patch.object(d, "launch"):
            d.change("enable", 0)
        t = d.start + 10 * NS
        with self.m.transaction() as db:
            test_market.seed(db, d.scope, t)
        self.r = query(self.w, t - 2 * NS)
        self.r.update(end=str(t + 10 * NS + 1), channel=digest([d.scope, "funding", "r"]))
        with patch.object(ev.time, "time_ns", return_value=t + 12 * NS):
            out = self.ask()
        self.assertEqual(out["waiting"]["elapsedNs"], 3 * NS)
        self.assertEqual(out["expenses"]["linkedCost"], 7000)
        with patch.object(ev.time, "time_ns", return_value=t + 12 * NS):
            with self.m.transaction() as db:
                c = channel(3)
                db.execute(
                    "insert into live_channels(ref,start,body) values(?,?,?)",
                    (c["generation"], t - 2 * NS, json.dumps(c)),
                )
            alternate = self.ask(amount="150000000", other=digest([d.scope, "funding", c["generation"]]))
            episode = alternate["firstShortage"]
            self.assertEqual(
                (episode["linkedRefills"], episode["pairRefills"], episode["manualRefills"]), (1, 0, 1)
            )
            self.assertEqual(alternate["expenses"]["linkedCost"], 0)
            all_sides = self.ask(amount="150000000")
            self.assertEqual(all_sides["firstShortage"]["linkedRefills"], 1)
            self.assertEqual(all_sides["waiting"]["elapsedNs"], 3 * NS)
        self.assertIsNone(out["expenses"]["net"])

    def test_command_parity(self):
        import test_simple_fees

        outcomes = []
        self.setup_hour()
        for state in ("off", "on", "backlog", "failure"):
            t = test_simple_fees.SimpleFees()
            t.setUp()
            self.addCleanup(t.doCleanups)
            if state == "on":
                gross = self.ask()["gross"]
            if state == "backlog":
                with self.m.transaction() as db:
                    db.execute("update live_feeds set issue='catching up' where name='forwards'")
                self.assertEqual(self.ask()["gross"], gross)
            if state == "failure":
                with patch.object(ev, "analysis", side_effect=sqlite3.OperationalError):
                    self.assertTrue(self.ask()["limited"])
                self.assertEqual(self.ask()["gross"], gross)
            t.test_force()
            outcomes.append(t.calls)
        self.assertTrue(all(x == outcomes[0] for x in outcomes))


class Constraints(unittest.TestCase):
    def test_crossing(self):
        a, b = channel(1), channel(2)
        a["inbound"] = 10000999
        self.assertEqual(av.pair(a, b, 10000000)[0], "blocked")
        self.assertEqual(av.pair(a, b, 10000000, measured=10000999)[0], "feasible")
        self.assertEqual(av.pair(a, b, 10000000, measured=10001000)[0], "blocked")
        a["slots"][0] = None
        self.assertEqual(av.pair(a, b, 10000000)[0], "blocked")
        a["inbound"] += 1
        self.assertEqual(av.pair(a, b, 10000000)[0], "unknown")
        self.assertEqual(av.union([av.pair(a, b, 10000000), ("blocked", [], 1)], True)[0], "unknown")
        self.assertEqual(av.union([av.pair(a, b, 10000000), ("feasible", [], 1)], False)[0], "feasible")

    def test_cln(self):
        a = live_fields.project_channel(
            dict(
                test_live.ch(),
                our_max_htlc_value_in_flight_msat=2000,
                their_max_htlc_value_in_flight_msat=5000,
                max_accepted_htlcs=1,
            )
        )
        a["remote_policy"] = a["local"] = channel(1)["local"]
        a["outbound"] = 3000
        self.assertEqual(av.side(a, False, 1500, False)[1], ["send slot limit"])
        self.assertIn("receive in-flight limit", av.side(a, True, 2001, False)[0])
        a["locks"] = [dict(direction="in", amount=1500)]
        self.assertIn("receive slots exhausted", av.side(a, True, 1, False)[0])
        self.assertIn("receive in-flight limit", av.side(a, True, 501, False)[0])

    def test_lnd(self):
        c = dict(chan_reserve_sat=2, max_pending_amt_msat=5000, max_accepted_htlcs=1, min_htlc_msat=1)
        a = live_fields.project_channel(
            dict(
                channel_point="b" * 64 + ":1",
                active=True,
                local_balance=7,
                remote_balance=10,
                local_constraints=c,
                remote_constraints=dict(c, max_accepted_htlcs=2),
                pending_htlcs=[dict(incoming=False, amount=1)],
            ),
            True,
        )
        a["local"] = a["remote_policy"] = dict(channel(1)["local"], inbound_ppm=-1001)
        self.assertEqual(av.quote(a, a, 1001, True), 1999)
        self.assertIn("send slots exhausted", av.side(a, False, 3000, True)[0])
        self.assertFalse(av.side(a, True, 3000, True)[0])
        self.assertEqual(a["outbound"], 5000)
