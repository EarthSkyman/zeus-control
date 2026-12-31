"""Offline upgrade and rollback checks with extracted source trees and disposable Unix RPC."""

from pathlib import Path
import subprocess
import tempfile
import sqlite3
import os
import sys
import hashlib
import control
import decision_store
import live_fields
from unittest.mock import patch

import test_install

ROOT = test_install.ROOT
# Run with extracted release directories and optionally a prior private profile build.
# This check is independent of the development repository's commit history.
def populate(old, path, mode, interrupted, name):
    # Execute only the pinned predecessor's isolated fixture in its own tree.
    subprocess.run(
        [
            sys.executable,
            "-IBS",
            "-c",
            """
import sys,sqlite3
sys.path[:0]=['.','tests']
import test_history_recovery as h,test_observations as o
t=h.History()
t.setUp()
try:
    t.setup()
    t.populate(130)
    choice=sys.argv[1]
    mode="running" if choice=="market-off" else choice
    if mode!='disabled':
        t.start()
        if mode=='paused':t.req('pause',1)
    if int(sys.argv[2]):
        with t.assertRaises(h.hr.Stop):t.persist(t.plan(),True)
    else:t.persist(t.plan())
    run=h.hr.checkpoint(t.w)
    assert run['cursor']==(h.hr.BATCH if int(sys.argv[2]) else run['total'])
    assert t.req()['mode']==mode
    t.w.close()
    t.m.close()
    if mode!='disabled':
        u=o.Health()
        u.setUp()
        t.addCleanup(u.doCleanups)
        u.home=t.home
        u.new()
        u.start()
        if mode=='paused':u.request('pause',revision=1)
    with sqlite3.connect(t.m.path) as src,sqlite3.connect(sys.argv[3]) as dest:src.backup(dest)
    if mode!="disabled" and sys.argv[4] in ("OBS-05","OBS-05.1","OBS-06.1","OBS-07.1", "preview"):
        import decision_store,live_fields
        with sqlite3.connect(sys.argv[3]) as db:
            binding,epoch=db.execute("select binding,epoch from live_state").fetchone()
            decision_store.migrate(db,live_fields.digest([1,binding,epoch]))
            if sys.argv[4] in ("OBS-06.1","OBS-07.1", "preview"):
                import market_store
                scope=live_fields.digest([1,binding,epoch])
                market_store.migrate(db,scope)
                market_store.record(db,"graph",1,60,{"edge":{"capacity":10}},cursor=3)
                db.execute("update market_state set enabled=?,rev=3,start=1",(choice!="market-off",))
                db.execute("create table forward_checks(known integer primary key, through integer)")
                db.execute("insert into forward_checks values(1,1)")
            if sys.argv[4] in ("OBS-05.1","OBS-06.1","OBS-07.1", "preview"):
                db.execute("update decision_state set enabled=?,rev=1,start=1",(mode!="disabled",))
                db.execute("create table decision_scan(name text primary key,body text not null)")
                db.execute("insert into decision_scan values('journal',?)",('{"offset":512,"job":"synthetic"}',))
                if sys.argv[4] in ("OBS-07.1", "preview"):
                    import evidence
                    evidence.record_poll(db,"journal",1,1,1,True)
                db.execute("insert into own_activity values('journal','fixture',null,1,1,'{}')")
            db.execute("insert into decision_feeds values('journal','1',1,null,1,null,null)")
finally:t.doCleanups()
""",
            mode,
            str(interrupted),
            str(path),
            name,
        ],
        cwd=old,
        check=True,
        timeout=30,
    )


def snapshot(path):
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        assert db.execute("pragma integrity_check").fetchall() == [("ok",)]
        return hashlib.sha256(repr(list(db.iterdump())).encode()).digest()


def command_digest(tree):
    """Compare disposable command transcripts, normalizing generated labels."""
    return subprocess.check_output(
        [
            sys.executable,
            "-IBS",
            "-c",
            """
import sys,json,hashlib
sys.path[:0]=['.','tests']
from test_control import Commands
from test_simple_fees import SimpleFees
transcript=[]
for cls,method in ((SimpleFees,"test_force"),(Commands,"test_split_cumulative_fee_cap"),(Commands,"test_safety_confirmation_and_stale_review")):
    test=cls(method)
    test.setUp()
    try:
        getattr(test,method)()
        calls=getattr(test,"calls",getattr(test,"sent",[]))
        labels={}
        for call in calls:
            for field in ("payment_hash","label"):
                if field in call:call[field]=labels.setdefault(call[field],len(labels))
        transcript.append((method,calls))
    finally:test.doCleanups()
print(hashlib.sha256(json.dumps(transcript,sort_keys=True).encode()).hexdigest())
""",
        ],
        cwd=tree,
        timeout=20,
    )


def check(name, old, mode="disabled", interrupted=0):
    case = test_install.Install()
    try:
        case.setUp()
        with patch.object(test_install, "ROOT", old):
            case.cli()
        current = case.base / "current"
        config = case.base / "config.json"
        original = (current / "control.py").read_bytes()
        binding = config.read_bytes()
        path = case.base / "observations.sqlite"
        if name in ("OBS-04.1", "OBS-05", "OBS-05.1", "OBS-06.1", "OBS-07.1", "preview"):
            populate(old, path, mode, interrupted, name)
            initial = snapshot(path)

        def replay(stage):
            subprocess.run(
                [sys.executable, "-IBS", str(ROOT / "tests/refill_upgrade.py"), stage, driver.name],
                cwd=current,
                check=True,
                timeout=15,
            )

        if name == "OBS-05.1" and mode == "running":
            driver = tempfile.TemporaryDirectory()
            case.addCleanup(driver.cleanup)
            replay("old")
        for index, op in enumerate(("update", "rollback", "update")):
            case.cli(op)
            if op == "rollback":
                case.assertEqual((current / "control.py").read_bytes(), original)
                if name == "OBS-04":
                    case.assertEqual(
                        (current / "history_recovery.py").read_bytes(),
                        (old / "history_recovery.py").read_bytes(),
                    )
            else:
                for file in ("history_recovery.py", "static/app.js"):
                    case.assertEqual((current / file).read_bytes(), (ROOT / file).read_bytes())
                for file in control.FILES:
                    case.assertEqual((current / file).read_bytes(), (ROOT / file).read_bytes())
                for file in RETIRED:
                    case.assertFalse((current / file).exists())
                subprocess.run(
                    [
                        sys.executable,
                        "-IBS",
                        "-c",
                        "import sys;sys.path.insert(0,'.');import decision_store,decision_trace,web,control,live,market,market_fields,market_store,refill,evidence,availability,waiting",
                    ],
                    cwd=current,
                    check=True,
                    timeout=10,
                )
            if name in ("OBS-06.1", "OBS-07.1", "preview"):
                case.assertEqual(snapshot(path), initial)
                if op == "rollback":
                    for file in control.FILES:
                        if (old / file).is_file():
                            case.assertEqual((current / file).read_bytes(), (old / file).read_bytes())
                    for file in RETIRED:
                        case.assertEqual((current / file).exists(), (old / file).exists())
            if name == "OBS-05.1":
                if mode == "running" and op == "update":
                    replay("verify" if index else "new")
                case.assertEqual(snapshot(path), initial)
                if index == 0 and mode != "disabled":
                    import market_store

                    with sqlite3.connect(path) as db:
                        db.execute("begin immediate")
                        market_store.migrate(
                            db, db.execute("select scope from decision_state").fetchone()[0]
                        )
                        market_store.record(db, "graph", 1, 60, {"edge": {"capacity": 10}})
                    initial = snapshot(path)
                if op == "rollback":
                    case.assertFalse((current / "market.py").exists())
            if name == "OBS-05":
                case.assertEqual(snapshot(path), initial)
                if index == 0:
                    with sqlite3.connect(path) as db:
                        db.execute(
                            "create table decision_scan(name text primary key,body text not null)"
                        )
                        db.execute(
                            "insert into decision_scan values('journal',?)",
                            ('{"offset":512,"job":"synthetic"}',),
                        )
                    initial = snapshot(path)
                if op == "rollback":
                    case.assertEqual(
                        (current / "decision_store.py").read_bytes(),
                        (old / "decision_store.py").read_bytes(),
                    )
            if name == "OBS-04.1":
                case.assertEqual(snapshot(path), initial)
                if index == 0 and mode != "disabled":
                    with sqlite3.connect(path) as db:
                        db.execute("begin immediate")
                        binding_id, epoch = db.execute("select binding,epoch from live_state").fetchone()
                        scope = live_fields.digest([1, binding_id, epoch])
                        decision_store.migrate(db, scope)
                        db.execute(
                            "insert into decisions(at,ingested,kind,run,body) values(1,1,'fixture','synthetic','{}')"
                        )
                    initial = snapshot(path)
                if op == "rollback":
                    case.assertFalse((current / "decision_store.py").exists())
            case.assertEqual(config.read_bytes(), binding)
        case.assertFalse(set(case.server.calls) & test_install.bridge.WRITES)
        print(name, mode, interrupted, "install, update, rollback, update passed", flush=True)
    finally:
        case.doCleanups()


RETIRED = ("optimizer.py", "automatic.py", "exploration.py", "joint.py", "shadow.py", "liquidity_model.py")

if __name__ == "__main__":
    fixtures = Path(os.environ.get("OBS_FIXTURES", ROOT.parents[1] / "fixtures"))
    for minor in range(1, 7):
        tag = f"v0.{minor}.0-beta"
        check(tag, fixtures / tag)
    for patch_level in (1, 2):
        tag = f"v0.6.{patch_level}-beta"
        check(tag, fixtures / tag)
    for minor in range(4):
        tag = f"v1.{minor}.0"
        check(tag, fixtures / tag)
    if os.environ.get("PREVIOUS_PREVIEW"):
        old = Path(os.environ["PREVIOUS_PREVIEW"]).resolve()
        assert command_digest(old) == command_digest(ROOT)
        for mode in ("running", "paused", "market-off"):
            check("preview", old, mode)
