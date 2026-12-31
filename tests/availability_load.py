"""Private 180-day WAL benchmark with a concurrent disposable observation writer."""

from pathlib import Path
import sys, time, threading, resource, sqlite3, json

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_availability as fixture, evidence as ev
from live_store import NS
from availability import DAY


def run():
    case = fixture.Hour()
    case.setUp()
    try:
        case.start()
        w = case.w
        b = time.time_ns() - NS
        a = b - 180 * DAY
        with sqlite3.connect(w.m.path) as db:
            db.execute("update live_state set since=?,boundary=?", (a, a))
            for n in (1, 2):
                c = fixture.channel(n)
                db.execute(
                    "insert into live_channels(ref,start,body) values(?,?,?)",
                    (c["generation"], a, json.dumps(c)),
                )
            # Thirty short episodes between attempts. Native checks continue.
            for day in range(1, 180, 6):
                for sec, room in [(60, 8000000), (240, 120000000)]:
                    t = a + day * DAY + sec * NS
                    c = fixture.channel(1, room)
                    db.execute(
                        "update live_channels set stop=? where ref=? and stop is null",
                        (t, c["generation"]),
                    )
                    db.execute(
                        "insert into live_channels(ref,start,body) values(?,?,?)",
                        (c["generation"], t, json.dumps(c)),
                    )
            db.executemany(
                "insert into live_samples(started,at,reason,delay,policies) values(?,?,'periodic',0,1)",
                ((t - 1, t) for t in range(a, b, 60 * NS)),
            )
            db.execute("create table forward_checks(known integer primary key, through integer)")
            db.executemany(
                "insert into forward_checks values(?,?)", ((t, t - 1) for t in range(a, b, 5 * NS))
            )

            def part(i):
                t = a + (i * 600 + 1) * NS
                body = dict(
                    incoming="1x1x2",
                    outgoing="1x1x1",
                    receipt=t,
                    resolution=t + 1,
                    in_msat=10001000,
                    out_msat=10000000,
                    fee_msat=1000,
                    status="settled",
                )
                return str(i), t, t + 2, json.dumps(body)

            db.executemany(
                "insert into live_parts(epoch,ref,first,seen,status,body) values(1,?,?,?,'settled',?)",
                (part(i) for i in range(25920)),
            )
            db.commit()
            db.execute("pragma wal_checkpoint(truncate)")
        stop = threading.Event()
        latency = []

        def write():
            while not stop.wait(0.05):
                t = time.monotonic()
                with w.m.transaction() as db:
                    db.execute(
                        "insert into live_samples(started,at,reason,delay,policies) values(?,?,'periodic',0,1)",
                        (time.time_ns(), time.time_ns()),
                    )
                latency.append((time.monotonic() - t) * 1000)

        q = fixture.query(w, a)
        q.update(end=str(b), known=str(b))
        worker = threading.Thread(target=write)
        worker.start()
        try:
            t = time.monotonic()
            out = ev.request(w, q)
            duration = time.monotonic() - t
            assert out.get("aligned") == 25920, out.get("status")
            assert out["comparison"]["full"]["n"] == 30
            assert out["comparison"]["attempts"] == 25920
            assert len(out["episodes"]) == 25 and out["counts"]["episodes"] == 30
            assert out["intensity"]["count"] == 25920 and out["rate"]
            assert len(out["events"]) == 25 and out["counts"]["events"] == 25920
            print(
                "seconds",
                round(duration, 3),
                "RSS KiB",
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                "writes",
                len(latency),
                "worst ms",
                round(max(latency), 2),
                "WAL bytes",
                out["disk"]["walBytes"],
            )
        finally:
            stop.set()
            worker.join()
    finally:
        case.doCleanups()


if __name__ == "__main__":
    run()
