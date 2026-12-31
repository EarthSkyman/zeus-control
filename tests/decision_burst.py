"""Disposable scheduled-decision burst benchmark. No live RPC or scheduler."""

import json
import os
import sys
import threading
import time
import tracemalloc

sys.path.insert(0, os.getcwd())
from test_decisions import Store


def check(total, reference=False):
    h = Store()
    h.setUp()
    try:
        h.enable()
        d = h.d
        batches = []
        flush = d.flush

        def timed():
            start = time.perf_counter()
            flush()
            batches.append((time.perf_counter() - start) * 1000)

        d.flush = timed
        tracemalloc.start()
        start = time.perf_counter()
        # Withhold the worker until the burst is enqueued, without holding a DB lock.
        for i in range(total):
            d.put(
                dict(
                    kind="route",
                    actor="scheduler",
                    run="fixture",
                    at=time.time_ns(),
                    sample="x" * 4500,
                    seq=i,
                )
            )
        sent = time.perf_counter()
        accepted, rejected = d.queue.qsize(), d.lost
        assert accepted + rejected == total
        worker = threading.Thread(target=d.write_loop, daemon=True)
        worker.start()
        try:
            while time.perf_counter() - sent < 8:
                with h.m.transaction(False) as db:
                    count = db.execute("select count(*) from decisions").fetchone()[0]
                    lost = db.execute("select lost from decision_state").fetchone()[0]
                if count == accepted and lost == rejected:
                    break
                time.sleep(0.005)
            elapsed = time.perf_counter() - sent
        finally:
            d.stop.set()
            worker.join(2)
        peak = tracemalloc.get_traced_memory()[1]
        with h.m.transaction(False) as db:
            seq = [
                json.loads(body)["seq"]
                for body, in db.execute("select body from decisions order by id")
            ]
        print(
            dict(
                events=total,
                accepted=accepted,
                persisted=count,
                lost=lost,
                produce_ms=round((sent - start) * 1000, 2),
                drain_ms=round(elapsed * 1000, 2),
                worst_flush_ms=round(max(batches), 2),
                peak_python_bytes=peak,
            )
        )
        assert not worker.is_alive() and seq == list(range(accepted)) and count + lost == total
        if not reference:
            assert count == total and not lost
    finally:
        tracemalloc.stop()
        h.doCleanups()


if __name__ == "__main__":
    for total in (215, 3000):
        check(total, "--reference" in sys.argv)
