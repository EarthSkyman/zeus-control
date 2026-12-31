"""Cross-version synthetic profile driver. Run against installed files only."""

from pathlib import Path
import sys, sqlite3, time, json
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
import live, observations, decision_store, decision_trace as trace
from live_store import NS

PIN = "02" + "a" * 64
A, B = "1" * 64, "2" * 64


class Adapter:
    lnd = False
    rows = []

    def read(self, name, params=None):
        if name == "wait":
            return {params["indexname"]: len(self.rows)}
        if name == "listforwards":
            return dict(
                forwards=[
                    r
                    for r in self.rows
                    if params["start"] <= r[params["index"] + "_index"]
                    and params.get("status", "settled") == "settled"
                ]
            )
        if name == "listchannels":
            return dict(channels=[])
        if name == "listpeerchannels":
            policy = dict(htlc_minimum_msat=1, htlc_maximum_msat=500000000, disabled=False)
            return dict(
                channels=[
                    dict(
                        channel_id=k,
                        funding_txid=k,
                        funding_outnum=0,
                        peer_id=PIN,
                        short_channel_id=f"1x1x{i}",
                        total_msat=500000000,
                        to_us_msat=out,
                        spendable_msat=out,
                        receivable_msat=500000000 - out,
                        peer_connected=True,
                        htlcs=[],
                        state="CHANNELD_NORMAL",
                        updates=dict(local=policy, remote=policy),
                    )
                    for i, k, out in [(1, A, 400000000), (2, B, 100000000)]
                ]
            )
        raise AssertionError(name)


@trace.boundary
def synthetic(profile, request):
    a = dict(
        source=A,
        dest=B,
        amount=150000000,
        fee=7000,
        hash="d" * 64,
        label="fixture",
        route=[dict(amount_msat=150007000), dict(amount_msat=150000000)],
        result="settled",
        at=base + 4,
    )
    trace.plan_result(dict(kind="shift", moves=[dict(a, parts=[a])]))
    clock.return_value = (base + 4) * NS
    j = dict(node=PIN, id="test", kind="shift", attempts=[a], status="settled")
    with sqlite3.connect(profile.home / "control.sqlite") as db:
        db.execute("create table jobs(id text primary key,body text)")
        db.execute("insert into jobs values(?,?)", (j["id"], json.dumps(j)))
    trace.job(j, "settled")


def main(mode, home):
    global clock, base
    base = int(time.time()) + 5
    rpc = Adapter()
    with (
        patch.object(live.Live, "loop"),
        patch.object(decision_store.Collector, "launch"),
        patch.object(time, "time_ns", return_value=base * NS) as clock,
    ):
        m = observations.Monitor(home, dict(node=PIN))
        w = live.Live(m, lambda cfg: rpc)
        try:
            d = w.decisions
            if mode == "old":
                w.change("start", 0, 1024)
                d.change("enable", 0)
                w.snapshot(w.session)
                w.poll(w.session)
                d.loss("queue full")
                d.flush()
                return
            assert d.active() and d.revision == 1
            if mode == "verify":
                with m.transaction(False) as db:
                    assert db.execute("select count(*) from live_parts").fetchone()[0] == 3
                    assert db.execute("select count(*) from decision_gaps").fetchone()[0]
                return
            d.flush()
            clock.return_value = (base + 1) * NS
            w.snapshot(w.session)
            w.poll(w.session)
            clock.return_value = (base + 2) * NS
            w.snapshot(w.session)
            clock.return_value = (base + 3) * NS
            synthetic(m, dict(action="shift"))
            d.flush()
            d.poll("journal")
            for i in range(1, 4):
                rpc.rows.append(
                    dict(
                        created_index=i,
                        updated_index=i,
                        status="settled",
                        in_channel="1x1x3",
                        out_channel="1x1x2",
                        in_msat=50001000,
                        out_msat=50000000,
                        fee_msat=1000,
                        received_time=base + 4 + i,
                        resolved_time=base + 4 + i + 0.1,
                    )
                )
            clock.return_value = (base + 8) * NS
            w.poll(w.session)
            result = w.market.request(
                dict(action="market_history", operation="page", node=PIN, offset=0, at=0)
            )["refill"]
            assert result["stop"] == "first observed dependency", result
            assert int(result["estimate"]["at"]) == (base + 7) * NS
            report = d.request(
                dict(
                    action="decision_history",
                    operation="page",
                    node=PIN,
                    amount=1,
                    before=0,
                    filter="all",
                )
            )
            assert report["costs"]["totals"]["gross"] == 7000 and report["lost"] >= 2
            assert not w.market.enabled
            print("OBS-05.1 installed hook, journal, live collector and dashboard replay passed")
        finally:
            w.close()
            m.close()


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
