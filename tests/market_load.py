"""Synthetic local benchmark. No sockets."""

import sqlite3, sys, time, json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import market_store as s, market_fields as f
from test_market import edge, NS


def run(n=10001):
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        s.migrate(db, "fixture")
        begin = time.monotonic()
        values = {}
        for i in range(n):
            x = f.edge("fixture", edge(i + 1))
            values[f.digest([x["generation"], x["source"]])] = x
        scan = time.monotonic()
        s.record(db, "graph", NS, 300, values)
        written = time.monotonic()
        k = next(iter(values))
        values[k] = dict(values[k], capacity=200000000)
        s.record(db, "graph", 301 * NS, 300, values)
        delta = time.monotonic()
        v = s.reconstruct(db, "graph", 301 * NS)[0]
        read = time.monotonic()
        assert len(v) == n and v[k]["capacity"] == 200000000
        print(
            n,
            "projection/checkpoint/delta/reconstruct ms",
            *[
                round((b - a) * 1000, 1)
                for a, b in [(begin, scan), (scan, written), (written, delta), (delta, read)]
            ],
            "compressed bytes",
            list(x[0] for x in db.execute("select length(body) from market_log order by id")),
        )
        s.expire(db, s.WINDOW + 2 * s.DAY)
        assert len(s.reconstruct(db, "graph", 2 * s.DAY)[0]) == n
        print("expiry verified", round((time.monotonic() - read) * 1000, 1), "ms")


if __name__ == "__main__":
    run()
