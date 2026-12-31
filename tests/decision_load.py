"""Reproducible, disposable OBS-05 writer benchmark and accelerated expiry check."""

from pathlib import Path
import statistics
import sys
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import decision_store as store, live, observations, test_live, test_simple_fees


def run(n=1000):
    t = test_simple_fees.SimpleFees()
    t.setUp()
    try:
        m = observations.Monitor(t.home, dict(node="Z"))
        t.addCleanup(m.close)
        worker = live.Live(m, lambda cfg: test_live.Node())
        t.addCleanup(worker.close)
        d = worker.decisions
        with patch.object(worker, "loop"):
            worker.change("start", 0, 1024)

        def preview(passive=False):
            return t.m.handle(dict(node="Z", action="fee_preview", passive=passive))["quotes"]

        expected = preview()
        for enabled in (False, True):
            if enabled:
                with patch.object(d, "launch"):
                    d.change("enable", 0)
                for _ in range(10):
                    preview(True)
                assert d.queue.empty()
                d.flush()
            start = m.secure()
            times = []
            flush = []
            for i in range(n):
                tic = time.perf_counter_ns()
                result = preview()
                times.append((time.perf_counter_ns() - tic) / 1e6)
                assert result == expected
                if i % 10 == 9 and enabled:
                    tic = time.perf_counter_ns()
                    d.flush()
                    flush.append((time.perf_counter_ns() - tic) / 1e6)
            print(
                "enabled",
                enabled,
                "previews",
                n,
                "ms p50/p95/p99",
                *[round(sorted(times)[int(n * q)], 3) for q in (0.50, 0.95, 0.99)],
                "flush p95 ms",
                round(sorted(flush)[int(0.95 * len(flush))], 3) if flush else None,
                "growth bytes",
                m.secure() - start,
                flush=True,
            )
        assert not t.calls
        with m.transaction(False) as db:
            assert db.execute("select count(*) from decisions").fetchone()[0] == 0
        # Exercise retention separately with real updates in the disposable fixture.
        t.test_force()
        while not d.queue.empty():
            d.flush()
        with m.transaction(False) as db:
            total, latest = db.execute("select count(*),max(at) from decisions").fetchone()
            assert total > 0 and not db.execute("select lost from decision_state").fetchone()[0]
        rounds = 0
        while True:
            rounds += 1
            with m.transaction() as db:
                store.prune(db, latest + store.WINDOW + 1)
                if not db.execute("select count(*) from decisions").fetchone()[0]:
                    break
            assert rounds <= total // 256 + 1
        print("expired", total, "in", rounds, "batches")
    finally:
        t.doCleanups()


if __name__ == "__main__":
    run()
