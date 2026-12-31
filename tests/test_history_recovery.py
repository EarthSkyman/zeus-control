"""Isolated retrospective recovery fixtures. Never connect to a daemon."""

import unittest, sqlite3, json, time, threading
from unittest.mock import patch
import test_live as base, history_recovery as hr
from test_live import NS, part, live


class History(unittest.TestCase):
    setUp = base.Tests.setUp
    start = base.Tests.start
    req = base.Tests.req

    def setup(self):
        self.at = int(time.time()) - 20000
        self.end = int(time.time()) - 10
        self.db = sqlite3.connect(self.home / "control.sqlite")
        self.addCleanup(self.db.close)
        self.db.executescript(
            "create table economic_events(node,ref,at,incoming,outgoing,volume,fee);create table jobs(id,body);create table simple_attempts(node,label,outcome,at,detail)"
        )
        self.node.read = self.read

    def read(self, method, q):
        if method == "wait":
            return {q["indexname"]: self.node.top}
        if method == "listforwards":
            k = q["index"] + "_index"
            return dict(
                forwards=sorted(
                    [x for x in self.node.rows if x.get(k, 0) >= q["start"]],
                    key=lambda x: x[k],
                )[: q["limit"]]
            )
        if method == "/v1/switch":
            i = q["index_offset"]
            return dict(
                forwarding_events=self.node.rows[i : i + 400], last_offset_index=i + 400
            )
        raise NotImplementedError

    def plan(self, groups=("forwards",)):
        self.db.commit()
        p = hr.Plan(self.w, self.at, self.end, list(groups))
        self.addCleanup(p.close)
        p.scan()
        return p

    def populate(self, n):
        self.node.top = n
        for i in range(1, n + 1):
            status = (
                "settled" if i <= 180 else "failed" if i <= 1489 else "local_failed"
            )
            x = dict(
                part(self.at + (i + 1) // 2, status, i),
                in_htlc_id=i,
                updated_index=i,
                in_msat=530,
            )
            if status == "local_failed":
                x.pop("out_msat")
                x["failcode"] = 7
            else:
                x["resolved_time"] = x["received_time"] + 1
            self.node.rows.append(x)
            if status == "settled":
                self.db.execute(
                    "insert into economic_events values(?,?,?,?,?,?,?)",
                    (
                        base.PIN,
                        hr.legacy(x, False),
                        x["received_time"],
                        x["in_channel"],
                        x["out_channel"],
                        500,
                        30,
                    ),
                )

    def persist(self, p, stop=None, resume=False):
        e = threading.Event()
        hr.persist(
            p,
            dict(start=p.start, end=p.end, groups=p.groups),
            e,
            lambda *a: e.set() if stop else None,
            resume,
        )

    def test_shape(self):
        self.setup()
        self.populate(1749)
        self.start()
        p = self.plan()
        s = p.sources["forwards"]
        self.assertEqual(s["states"], dict(settled=180, failed=1309, local_failed=260))
        self.assertEqual(s["counts"]["exact reference"], 180)
        self.assertEqual(s["missing"], dict(out_msat=260, resolution=260))
        self.assertEqual(s["fee"], "5400")
        self.assertEqual(p.sources["economic_events"]["fee"], "5400")
        self.assertEqual(p.result["facts"], 1749)
        self.assertEqual(p.result["detail"], 180)
        for source in p.sources.values():
            self.assertEqual(sum(source["counts"].values()), source["examined"])
        self.assertFalse(hr.checkpoint(self.w))
        with self.assertRaises(hr.Stop):
            self.persist(p, True)
        self.assertEqual(hr.checkpoint(self.w)["cursor"], hr.BATCH)
        self.persist(self.plan(), resume=True)
        self.assertEqual(hr.checkpoint(self.w)["status"], "complete")
        again = self.plan()
        self.assertEqual((again.result["facts"], again.result["links"]), (0, 0))
        self.assertEqual(self.req()["parts"], [])
        self.assertEqual(
            self.db.execute("select count(*) from economic_events").fetchone()[0], 180
        )

    def test_full_scratch_cannot_publish_partial_preview(self):
        self.setup()
        self.populate(3)
        self.db.commit()
        p = hr.Plan(self.w, self.at, self.end, list(hr.GROUPS))
        self.addCleanup(p.close)
        pages = p.db.execute("pragma page_count").fetchone()[0]
        p.db.execute(f"pragma max_page_count={pages + 2}")
        def overflow():
            self.assertGreater(p.db.execute("select count(*) from plan").fetchone()[0], 0)
            p.db.execute("insert into staging values(-1,zeroblob(262144),'test')")
        with patch.object(p, "lifecycle", overflow), self.assertRaises(hr.Limit):
            p.scan()
        self.assertFalse(hasattr(p, "result"))
        with self.assertRaises(hr.Drift):
            p.finish()
        self.assertFalse(hr.checkpoint(self.w))

    def test_compressed_mixed_recovery_preserves_previous_import(self):
        self.setup()
        self.populate(5)
        self.db.execute("create table fee_history(node,channel,hour,at,metrics)")
        metrics = json.dumps({key + str(size): size for key in hr.SIZED
                              for size in range(1000, 1010)})
        self.db.executemany("insert into fee_history values(?,?,?,?,?)",
                            [(base.PIN, str(i), 1, self.at, metrics) for i in range(120)])
        with patch.object(hr, "scratch_body", lambda raw: raw):
            original = self.plan(hr.GROUPS)
            with self.assertRaises(hr.Stop):
                self.persist(original, stop=True)
        with self.w.m.transaction(False) as db:
            prior = [tuple(row) for row in db.execute("select * from recovery_evidence")]
        retry = self.plan(hr.GROUPS)
        self.assertEqual(original.token, retry.token)
        self.assertEqual(retry.result["links"], retry.rows - len(prior))
        self.assertEqual(retry.db.execute(
            "select count(*) from plan where typeof(body)='blob'").fetchone()[0], 120)
        self.persist(retry, resume=True)
        with self.w.m.transaction(False) as db:
            rows = {tuple(row) for row in db.execute("select * from recovery_evidence")}
            self.assertTrue(set(prior).issubset(rows))
            self.assertEqual(len(rows), retry.rows)
            self.assertEqual(db.execute(
                "select count(*) from recovery_evidence where typeof(body)!='text'").fetchone()[0], 0)
        again = self.plan(hr.GROUPS)
        self.assertEqual((again.result["links"], again.result["facts"]), (0, 0))

    def test_multiset(self):
        self.setup()
        self.populate(4)
        self.db.execute("update economic_events set ref=rowid")
        p = self.plan()
        self.assertEqual(
            p.sources["economic_events"]["counts"]["ambiguous multiset"], 4
        )
        self.assertEqual(p.result["facts"], 4)
        self.db.execute("update economic_events set volume=600")
        q = self.plan()
        self.assertNotEqual(p.token, q.token)
        self.assertEqual(q.sources["forwards"]["fee"], "0")

    def test_attempts(self):
        self.setup()
        rows = []
        for i in range(8204):
            a = dict(
                run="run",
                label=str(i),
                amount=500,
                result="settled",
                at=self.at + i,
                fee=7,
            )
            rows.append(a)
            self.db.execute(
                "insert into simple_attempts values(?,?,?,?,?)",
                (base.PIN, str(i), "settled", self.at + i, json.dumps(a)),
            )
        rows.extend(
            dict(label=str(i + 8204), result="prepared", amount=500) for i in range(8)
        )
        j = dict(
            id="run", kind="balance", attempts=rows, node=base.PIN, created=self.at
        )
        self.db.execute("insert into jobs values(1,?)", (json.dumps(j),))
        p = self.plan(("attempts",))
        self.assertEqual(p.result["attempts"], dict(settled=8204, unresolved=8))
        self.assertEqual(p.result["paid"], str(8204 * 7))
        self.assertEqual(p.sources["jobs"]["counts"]["linked attempt"], 8204)

    def test_lnd(self):
        self.setup()
        self.w.fork = self.node.lnd = True
        self.node.rows = [
            dict(
                timestamp_ns=str((self.at + 1) * NS + 42),
                chan_id_in=1,
                chan_id_out=2,
                amt_out_msat=500,
                fee_msat=0,
            )
        ] * 403
        p = self.plan()
        self.assertEqual(p.result["facts"], 403)
        self.assertEqual(p.sources["failures"]["status"], "unavailable")
        self.assertEqual(p.sources["forwards"]["fee"], "0")

    def test_guards(self):
        self.setup()
        self.populate(2)
        with self.assertRaises(ValueError):
            self.w.recovery.request(dict(node="other", operation="preview"))
        with self.assertRaises(ValueError):
            self.w.recovery.request(
                dict(node=base.PIN, operation="import", token="bad")
            )
        p = self.plan()
        with (
            patch.object(live, "HEADROOM", 2**62),
            self.assertRaises(live.health.Storage),
        ):
            self.persist(p)
        self.assertFalse(self.m.path.exists())
        self.start()
        with self.assertRaises(hr.Drift):
            self.persist(p)

    def test_pause(self):
        self.setup()
        self.populate(2)
        self.start()
        with self.m.transaction() as db:
            db.execute(
                "insert into live_gaps(feed,start,stop,reason) values('forwards',?,?,'paused')",
                ((self.at + 2) * NS, (self.at + 4) * NS),
            )
        p = self.plan()
        self.assertEqual(p.sources["forwards"]["counts"]["pause or uncertain span"], 2)

    def test_changed(self):
        self.setup()
        self.populate(1)
        self.node.rows[0]["status"] = "offered"
        before = self.plan()
        self.node.rows[0]["status"] = "settled"
        self.assertNotEqual(before.token, self.plan().token)

    def test_worker_permission_and_restart(self):
        self.setup()
        self.populate(120)
        self.db.commit()
        api = self.w.recovery

        def call(op, **kw):
            return api.request(dict(operation=op, node=base.PIN, **kw))

        def wait():
            for _ in range(500):
                if not api.busy:
                    return call("status")
                time.sleep(0.01)
            self.fail("worker did not finish")

        args = dict(start=self.at, end=self.end, groups=["forwards"])
        call("preview", **args)
        review = wait()["review"]
        self.assertFalse(self.m.path.exists())
        self.node.rows[0]["fee_msat"] = 800
        call("import", token=review["token"])
        self.assertIn("changed", wait()["status"])
        self.assertFalse(self.m.path.exists())
        call("preview", **args)
        review = wait()["review"]
        call("import", token=review["token"])
        self.assertIn("complete", wait()["status"])
        self.assertEqual(self.req()["mode"], "disabled")
        call("preview", **args)
        self.assertEqual(wait()["review"]["links"], 0)

    def test_mid_scan(self):
        self.setup()
        self.populate(1)
        self.node.rows[0].update(status="offered")

        def resolve(name, q):
            if name == "listforwards" and q["index"] == "updated":
                self.node.rows[0].update(status="settled")
            return self.read(name, q)

        self.node.read = resolve
        p = self.plan()
        self.assertEqual(p.sources["forwards"]["counts"]["exact reference"], 1)
        self.persist(p)
        self.node.top = 0
        with self.assertRaises(hr.Drift):
            self.plan()

    def test_atomic_failure(self):
        self.setup()
        self.populate(2)
        self.start()
        p = self.plan()
        with (
            patch.object(hr, "prune", side_effect=sqlite3.OperationalError()),
            self.assertRaises(sqlite3.OperationalError),
        ):
            self.persist(p)
        self.assertIsNone(hr.checkpoint(self.w))
        with self.m.transaction(False) as db:
            self.assertFalse(hr.exists(db, "recovery_evidence"))
        with sqlite3.connect(self.m.path) as db:
            db.execute("begin immediate")
            with self.assertRaises(sqlite3.OperationalError):
                self.persist(p)

    def test_unavailable(self):
        self.setup()
        self.db.execute("drop table economic_events")
        self.node.top = 5
        p = self.plan()
        self.assertEqual(p.sources["economic_events"]["status"], "unavailable")
        self.assertIn("partial", p.sources["forwards"]["status"])

    def test_old_legacy_and_late(self):
        self.setup()
        self.populate(2)
        self.node.rows.pop()
        self.node.top = 1
        p = self.plan()
        self.assertEqual(
            p.sources["economic_events"]["counts"]["index only · unconfirmed"], 1
        )
        self.assertEqual(p.sources["forwards"]["fee"], "30")

    def test_support(self):
        self.setup()
        self.db.execute("create table fee_history(node,channel,hour,at,metrics)")
        self.db.execute(
            "insert into fee_history values(?,?,?,?,?)",
            (
                base.PIN,
                "private",
                1,
                self.at,
                json.dumps(dict(base=0, own=10, unknown="PRIVATE")),
            ),
        )
        p = self.plan(("support",))
        self.assertEqual(p.sources["fee_history"]["examined"], 1)
        self.assertNotIn("PRIVATE", p.db.execute("select body from plan").fetchone()[0])

    def window(self, a, b, groups=("forwards",)):
        self.db.commit()
        p = hr.Plan(self.w, self.at + a, self.at + b, list(groups))
        self.addCleanup(p.close)
        p.scan()
        return p

    def test_partial_day_replay_and_final_totals(self):
        self.setup()
        day = int(time.time()) // hr.DAY - 2
        self.at = day * hr.DAY
        for table in hr.DAILY:
            self.db.execute(f"create table {table}(node,day,peer,enabled,samples)")
            self.db.execute(f"insert into {table} values(?,?,?,?,?)",
                            (base.PIN, day, "A", 2, 3))
        groups = ("support",)
        first = self.window(0, 3600, groups)
        self.assertEqual(first.result["facts"], 2)
        self.persist(first)
        for table in hr.DAILY:
            self.db.execute(f"update {table} set samples=5")
        self.assertEqual(self.window(0, 3600, groups).result["links"], 0)
        self.db.execute("insert into peer_connections values(?,?,?,?,?)",
                        (base.PIN, day, "B", 2, 3))
        final = self.window(0, hr.DAY, groups)
        self.assertEqual((final.result["facts"], final.result["links"], final.result["detail"]),
                         (1, 3, 2))
        self.persist(final)
        self.assertEqual(self.window(0, hr.DAY, groups).result["links"], 0)
        with self.w.m.transaction(False) as db:
            self.assertEqual(tuple(db.execute(
                "select count(*),count(distinct fact) from recovery_evidence"
            ).fetchone()), (5, 3))

    def test_historical_sizes_and_accounting(self):
        self.setup()
        self.db.execute("create table fee_history(node,channel,hour,at,metrics)")
        values = {k + "1234567": i for i, k in enumerate(hr.SIZED)}
        values.update(fixedweighted=100, probRank1234567=None, own=0,
                      ourRate1234567="secret", privateLabel="secret")
        for channel, metrics in [
            ("c", values),
            ("@network", {"1234567": dict(median=9, effective=2.5, p25=0, p50=None)}),
        ]:
            self.db.execute("insert into fee_history values(?,?,?,?,?)",
                            (base.PIN, channel, 1, self.at, json.dumps(metrics)))
        p = self.plan(("support",))
        stats = p.sources["fee_history"]["fields"]["1234567"]
        self.assertEqual(stats["ourRate"], dict(available=1, excluded=1, preserved=0, missing=0))
        self.assertEqual(stats["probRank"]["missing"], 1)
        self.assertEqual(stats["network.median"]["preserved"], 1)
        samples = {}
        for at, raw in p.db.execute("select at,body from plan where src='fee_history'"):
            raw = hr.original_body(raw)
            self.assertEqual(at, self.at * NS)
            self.assertNotIn("secret", raw)
            self.assertNotIn("privateLabel", raw)
            row = json.loads(raw)
            samples[row["scope"]] = row["sample"]
        self.assertEqual(samples["benchmark"]["1234567"]["effective"], 2.5)
        self.assertIsNone(samples["benchmark"]["1234567"]["p50"])
        self.assertEqual(samples["channel"]["effective1234567"], 0)
        self.assertEqual(samples["channel"]["fixedweighted"], 100)
        self.assertEqual(samples["channel"]["capRank1234567"], values["capRank1234567"])

    def test_inputs_and_balances(self):
        inputs = {k: i / 4 for i, k in enumerate(hr.INPUTS)}
        inputs["channel.remote_balance"] = None
        row = hr.project_sample("strategy_samples", dict(channel="private", inputs=json.dumps(inputs)))
        self.assertEqual(row["sample"], inputs)
        row = hr.project_sample("economic_samples", dict(balances='{"1x2x3":[1001,5000,900,0,10]}'))
        self.assertEqual(row["balance_msat"]["1x2x3"], dict(local=1001, remote=3999, capacity=5000))

    def test_receipt_identity_survives_expiry_and_reappearance(self):
        self.setup()
        a = dict(run="r", label="a", result="settled", at=self.at, amount=42, fee=1)
        row = (base.PIN, "a", "settled", self.at, json.dumps(a))
        j = dict(id="r", node=base.PIN, kind="balance", created=self.at, attempts=[a])
        self.db.execute("insert into jobs values(1,?)", (json.dumps(j),))
        self.db.execute("insert into simple_attempts values(?,?,?,?,?)", row)
        self.persist(self.plan(("attempts",)))
        self.db.execute("delete from simple_attempts")
        self.assertEqual(self.plan(("attempts",)).result["links"], 0)
        self.db.execute("insert into simple_attempts values(?,?,?,?,?)", row)
        self.assertEqual(self.plan(("attempts",)).result["links"], 0)

    def test_receipt_then_resolution(self):
        self.setup()
        self.populate(1)
        self.node.rows[0]["resolved_time"] = self.at + 35
        first = self.window(0, 20)
        early = json.loads(first.db.execute("select body from plan where src='forwards'").fetchone()[0])
        self.assertEqual(early["status"], "unknown")
        for k in ("resolution", "fee_msat", "updated", "side", "code"):
            self.assertIsNone(early[k])
        self.assertFalse(first.db.execute("select 1 from plan where src='economic_events'").fetchone())
        self.persist(first)
        later = self.window(20, 40)
        self.assertEqual(later.sources["forwards"]["fee"], "30")
        self.assertEqual(later.result["facts"], 0)
        self.persist(later)
        self.assertEqual(self.window(20, 40).result["links"], 0)
        self.assertEqual(self.window(0, 40).result["newparts"], 0)
        with hr.reader(self.m.path) as db:
            self.assertEqual(db.execute("select count(*) from recovery_evidence where src='forwards' and json_extract(body,'$.status')='settled'").fetchone()[0], 1)

    def test_four_way_ambiguity(self):
        self.setup()
        self.populate(4)
        for x in self.node.rows:
            x.update(received_time=self.at+1, resolved_time=self.at+2)
        self.db.execute("update economic_events set at=?,ref=rowid", (self.at+1,))
        p = self.plan()
        self.assertEqual(p.result["native"], 4)
        self.assertEqual(p.result["ambiguous"], 4)
        self.assertEqual(p.result["newparts"], 0)
        self.assertEqual(p.sources["forwards"]["counts"]["ambiguous multiset"], 4)
        self.assertEqual(p.result["facts"], 4)

    def test_split_hour_and_overlap(self):
        self.setup()
        self.at = self.at // 3600 * 3600
        def read(method, q):
            if method == "listnetworkevents":
                return dict(networkevents=[dict(type="ping", peer_id="peer", created_index=i,
                                                created_at=self.at+t)
                                           for i,t in enumerate((1, 10, 20, 30), 1)])
            return self.read(method, q)
        self.node.read = read
        for a,b,n in [(0,20,2), (10,25,1), (20,40,1), (0,40,0), (10,30,0)]:
            p = self.window(a,b,("support",))
            self.assertEqual(p.sources["networkevents"]["pings"]["additional"], n)
            if n:
                self.persist(p)
            else:
                self.assertEqual(p.result["links"], 0)
        with hr.reader(self.m.path) as db:
            self.assertEqual(tuple(db.execute("select count(distinct fact),sum(json_extract(body,'$.count')) from recovery_evidence where src='networkevents'").fetchone()), (1,4))

    def test_large_existing_store_and_obs04_checkpoint(self):
        self.setup()
        self.populate(1)
        p = self.plan()
        row = p.db.execute("select * from plan where src='forwards'").fetchone()
        at = json.loads(row["body"])["native"]
        old = hr.digest([row["key"], row["body"], row["fact"], row["reason"], at])
        with self.m.transaction(create=True) as db:
            hr.schema(db, p.scope)
            db.execute("insert into recovery_evidence values(?,?,?,?,?,?,?,?)",
                       (old,row["fact"],"forwards",row["key"],at,row["reason"],row["body"],at))
            db.execute("insert into recovery_run values(1,'old',?,1,2,'interrupted')",
                       (json.dumps(dict(start=self.at,end=self.end,groups=["forwards"])),))
            # Loading the synthetic historical fixture can exceed the normal write budget.
            # All subsequent recovery operations open fresh, time-limited connections.
            db.set_progress_handler(None, 0)
            db.execute("""with recursive n(i) as (values(1) union all select i+1 from n where i<200000)
                          insert into recovery_evidence select i,i,'test','k',?,'test','{}',? from n""", (at,at))
        q = self.plan()
        self.assertEqual(q.result["links"], 1)
        self.assertEqual(hr.checkpoint(self.w)["token"], "old")
        status = self.w.recovery.request(dict(node=base.PIN, operation="status"))
        self.assertNotIn("resume", status)
        self.assertEqual(status["repreview"]["groups"], ["forwards"])
        with self.assertRaises(hr.Drift):
            self.persist(q, resume=True)
        self.persist(q)
        self.assertEqual(self.plan().result["links"], 0)
        with hr.reader(self.m.path) as db:
            self.assertEqual(db.execute("select count(*) from recovery_evidence").fetchone()[0], 200002)
            self.assertEqual(db.execute("select body from recovery_evidence where id=?", (old,)).fetchone()[0], row["body"])

    def test_obs04_job_expiry_during_mixed_import(self):
        self.setup()
        a = dict(run="r", label="a", result="settled", at=self.at, amount=42, fee=1)
        j = dict(id="r", node=base.PIN, kind="balance", created=self.at, attempts=[a])
        self.db.execute("insert into jobs values(1,?)", (json.dumps(j),))
        p = self.plan(("attempts",))
        x = p.db.execute("select * from plan where src='jobs'").fetchone()
        old = hr.digest([x["key"], x["body"], x["fact"], "linked attempt", x["at"]])
        with self.m.transaction(create=True) as db:
            hr.schema(db, p.scope)
            db.execute("insert into recovery_evidence values(?,?,?,?,?,?,?,?)",
                       (old,x["fact"],"jobs",x["key"],x["at"],"linked attempt",x["body"],x["at"]))
        self.assertEqual(self.plan(("attempts",)).result["links"], 0)
        self.db.execute("insert into simple_attempts values(?,?,?,?,?)",
                        (base.PIN, "a", "settled", self.at, json.dumps(a)))
        self.persist(self.plan(("attempts",)))
        with hr.reader(self.m.path) as db:
            self.assertEqual(db.execute("select count(*) from recovery_evidence where src='jobs'").fetchone()[0], 1)
