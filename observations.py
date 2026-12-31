"""Private per-profile health ledger. No access to the command journal."""

import tempfile
import os, stat, hashlib, fcntl, shutil, sqlite3, threading, time
from pathlib import Path
from contextlib import contextmanager, closing

INTERVAL = 60
RESERVE = 64 * 1024 * 1024
WINDOW = 180 * 86400


class Binding(Exception):
    pass


class Storage(Exception):
    pass


def sample(cfg, previous):
    """No daemon writes. Verify every connection and checkpoint each new CLN process."""
    if cfg.get("backend") == "lnd":
        import lnd

        client = lnd.Client(cfg["socket"], cfg["node"])
        if client.fingerprint != cfg["certificate"]:
            raise Binding()
        try:
            info = client.identity()
        except ValueError as exc:
            if str(exc).startswith(
                (
                    "LND node identity changed",
                    "Requires XBT Lightning Fork",
                    "Wrong XBT checkpoint",
                )
            ):
                raise Binding() from None
            raise
        return info["blockheight"], bool(info["synced"]), None
    if cfg.get("backend", "cln") != "cln":
        raise Binding()
    from inventory import Native
    import bridge

    try:
        rpc = Native(cfg)
    except ValueError as exc:
        if "Wrong node" in str(exc):
            raise Binding() from None
        raise
    key = (rpc.scope, rpc.path.stat().st_ino)
    if (
        previous != key
        and rpc.read("getrawblockbyheight", {"height": 961640}).get("blockhash")
        != bridge.CHECKPOINT
    ):
        raise Binding()
    chain = rpc.read("getchaininfo")
    if chain["chain"] != "main":
        raise Binding()
    height = rpc.info["blockheight"]
    synced = (
        chain["ibd"] is False
        and height == chain["headercount"] == chain["blockcount"] > 961640
        and not any(k.startswith("warning") for k in rpc.info)
    )
    return height, synced, key


def migrate(db, profile):
    db.execute(
        "create table state(profile text primary key, mode text, revision integer, heartbeat integer, success integer, error text, first integer, cadence integer)"
    )
    db.execute(
        "insert into state values(?, 'disabled',0,null,null,null,null,null)", (profile,)
    )
    db.execute(
        "create table sources(source text primary key,epoch integer,cursor integer)"
    )
    db.execute("insert into sources values('health',0,0)")
    db.execute(
        "create table sessions(epoch integer primary key,start integer,stop integer,reason text)"
    )
    db.execute(
        "create table gaps(id integer primary key,start integer,stop integer,reason text)"
    )
    db.execute(
        "create table checks(id integer primary key,epoch integer,at integer,duration integer,height integer,synced integer,error text)"
    )
    db.execute("create index retention on checks(at)")
    db.execute("pragma user_version=1")


def batch(db, source, epoch, cursor, insert):
    """Called inside a writer transaction. The batch and checkpoint share fate."""
    insert(db)
    if (
        db.execute(
            "update sources set cursor=? where source=? and epoch=? and cursor<?",
            (cursor, source, epoch, cursor),
        ).rowcount
        != 1
    ):
        raise Storage("Checkpoint changed")


def space(home):
    free = shutil.disk_usage(home).free
    if free < RESERVE:
        raise Storage("Low disk space. Keep at least 64 MiB free.")
    return free


def diagnosis(exc):
    if isinstance(exc, Storage):
        return str(exc)
    if isinstance(exc, Binding):
        return "Profile binding mismatch. Verify the configured node."
    if isinstance(exc, sqlite3.Error):
        if "locked" in str(exc):
            return "Observation database busy. Retry shortly."
        return "Cannot read or migrate observations. Preserve the files and check database integrity."
    return "Check private observation file permissions and free space."


# Include each index with its owning table. Only these public category labels
# leave the database, never SQL names, peers, payment identifiers or record bodies.
STORAGE_TYPES = {
    "decisions": "Decision records",
    "job_batches": "Compressed job updates",
    "fee_calculations": "Shared fee calculations",
    "recovery_evidence": "Recovered history",
    "event_peers": "Network events",
    "channel_refs": "Channel balances and policies",
    "channel_blocks": "Channel balances and policies",
    "check_blocks": "Forwarding checks",
    "market_blocks": "Market snapshots",
    "market_events": "Network events",
    "market_log": "Market snapshots",
    "market_changes": "Market changes",
    "live_channels": "Channel balances and policies",
    "live_samples": "Liquidity samples",
    "live_verified": "Verified fees",
    "live_parts": "Forwarding attempts",
    "live_history": "Forwarding status history",
    "own_activity": "Own activity",
    "shadow_days": "Forecasts",
    "shadow_opt": "Forecasts",
    "journal_sweeps": "Journal reconciliation",
    "forward_checks": "Forwarding checks",
    "checks": "Collection health",
    "sessions": "Collection health",
    "gaps": "Collection health",
    "live_gaps": "Collection gaps",
    "decision_gaps": "Collection gaps",
    "poll_spans": "Collection timing",
}
# These fields are fixed by the schema. Never use a request value in a query.
STORAGE_DETAILS = {
    "live_parts": ("status", "offered,settled,failed,local_failed,unknown"),
    "fee_calculations": ("kind", "advanced fee,simple fee"),
    "decisions": ("kind", """route,route summary,advanced fee,simple fee,job,fee selection,fee skip,fee review,inputs,
        advanced,plan,current fee,verification,manual fee,custom rebalance,custom fees,skip,
        request,revision,forecast,shift,custom skip,custom selection,pair"""),
    "recovery_evidence": ("src", """chainmoves,channel history,channelmoves,connection_cycles,
        data_channels,economic_events,economic_runs,economic_samples,fee_catalog,fee_history,
        forwards,invoices,jobs,network_availability,network_maps,networkevents,payments,
        peer_connections,simple_attempts,strategy_samples"""),
    "market_log": ("feed", "events,graph,learned,nodes,peers,transactions"),
    "own_activity": ("src", "chainmoves,channelmoves,invoices,journal,payments"),
}
STORAGE_LABELS = {
    "settled": "Settled forwards", "local_failed": "Failed locally", "failed": "Failed downstream",
    "route summary": "Route search summaries",
    "route": "Route calculations", "advanced fee": "Advanced Fees", "simple fee": "Simple Fees",
    "job": "Job updates", "chainmoves": "On-chain movements", "channelmoves": "Channel movements",
    "networkevents": "Network events", "learned": "Routing evidence", "graph": "Network graph",
}


def storage_report(db, total, at):
    """Count allocated SQLite pages once, then split mixed tables by payload bytes."""
    page = db.execute("pragma page_size").fetchone()[0]
    pages = db.execute("pragma page_count").fetchone()[0]
    free = db.execute("pragma freelist_count").fetchone()[0] * page
    groups = {}
    def add(label, size, index=0):
        group = groups.setdefault(label, dict(label=label, size=0, indexes=0, parts=[]))
        group["size"] += size
        group["indexes"] += index

    detail_tables = []
    for name, kind, size in db.execute("""
        select coalesce(s.tbl_name,stat.name),s.type,stat.pgsize
        from dbstat as stat left join sqlite_schema s on s.name=stat.name
        where stat.aggregate=1"""):
        add(STORAGE_TYPES.get(name, "Database structure and tracking"), size,
            size if kind == "index" else 0)
        if kind == "table" and name in STORAGE_DETAILS:
            detail_tables.append(name)
    allocated = sum(g["size"] for g in groups.values())
    if not allocated or allocated + free > pages * page or pages * page > total:
        raise ValueError("Database size changed during measurement. Refresh the breakdown.")
    if free:
        add("Reusable database pages", free)
    # The snapshot may include pages that are still in the WAL. Only count
    # bytes beyond that snapshot here, otherwise new pages would appear twice.
    if total > allocated + free:
        add("SQLite working files and overhead", total - allocated - free)
    result = dict(total=total, at=at, rows=sorted(groups.values(), key=lambda g: -g["size"]))
    for table in sorted(detail_tables):
        field, labels = STORAGE_DETAILS[table]
        allowed = {key.strip() for key in labels.split(",")}
        counts = {}
        records = {}
        # Stream lengths instead of sorting potentially large private bodies in a temp file.
        try:
            sql = f"select {field},length(cast(body as blob)),1 from {table}"
            if table == "market_log" and db.execute("select 1 from sqlite_master where name='market_blocks'").fetchone():
                sql = """select feed,case when typeof(body)='blob' then length(body) else 0 end,1 from market_log
                         union all select feed,length(body),0 from market_blocks"""
            for key, size, count in db.execute(sql):
                label = (STORAGE_LABELS.get(key, key.replace("_", " ").capitalize())
                         if key in allowed else "Other records")
                counts[label] = counts.get(label, 0) + (size or 0)
                records[label] = records.get(label, 0) + count
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_INTERRUPT:
                raise
            result["limited"] = True
            break
        group = groups[STORAGE_TYPES[table]]
        if counts:
            overhead = group["size"] - group["indexes"] - sum(counts.values())
            counts["Record fields and page space"] = overhead
            if group["indexes"]:
                counts["Indexes"] = group["indexes"]
            group["parts"] = [(label, counts[label], records.get(label))
                              for label in sorted(counts, key=counts.get, reverse=True)]
    return result


class Monitor:
    def __init__(self, home, cfg, read=sample):
        self.home = home
        self.path = home / "observations.sqlite"
        self.cfg = cfg
        self.profile = hashlib.sha256(
            (cfg.get("backend", "cln") + "|" + cfg.get("node", "")).encode()
        ).hexdigest()
        self.read = read
        self.lock = threading.RLock()
        self.storage_lock = threading.Lock()
        self.wake = threading.Event()
        self.thread = None
        self.fd = None
        self.closed = False
        self.error = None
        self.active = False
        self.previous = None
        self.last_tick = None
        self.last_contact = None
        try:
            if os.path.lexists(self.path):
                with self.transaction(False) as db:
                    mode = db.execute("select mode from state").fetchone()[0]
                if mode == "running":
                    self.begin("restart")
        except Exception as exc:
            self.error = diagnosis(exc)

    def secure(self):
        info = self.home.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise PermissionError()
        size = 0
        for ext in ("", "-wal", "-shm", "-journal"):
            try:
                info = self.path.with_name(self.path.name + ext).lstat()
            except FileNotFoundError:
                continue
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or info.st_nlink != 1
            ):
                raise PermissionError()
            size += info.st_size
        return size

    @contextmanager
    def transaction(self, write=True, create=False):
        with self.lock:
            size = self.secure()
            if write:
                space(self.home)
            if create:
                if size or any(
                    os.path.lexists(str(self.path) + ext)
                    for ext in ("", "-wal", "-shm", "-journal")
                ):
                    raise Storage(
                        "Unexpected observation files. Inspect before starting."
                    )
                # Never expose a zero-version database. A crash before publication
                # leaves only a private staging directory, never a live file.
                with tempfile.TemporaryDirectory(
                    dir=self.home, prefix=".obs-init-"
                ) as tmp:
                    staged = Path(tmp) / self.path.name
                    staged.touch(mode=0o600)
                    with closing(sqlite3.connect(staged)) as init:
                        init.execute("pragma journal_mode=wal")
                        with init:
                            init.execute("begin immediate")
                            migrate(init, self.profile)
                    os.link(staged, self.path)
            with closing(
                sqlite3.connect(
                    self.path.as_uri() + ("?mode=rw" if write else "?mode=ro"),
                    uri=True,
                    timeout=0.25,
                    isolation_level=None,
                )
            ) as db:
                db.row_factory = sqlite3.Row
                deadline = time.monotonic() + 1
                db.set_progress_handler(lambda: int(time.monotonic() > deadline), 5000)
                db.execute("pragma trusted_schema=off")
                db.execute("begin immediate" if write else "begin")
                try:
                    if db.execute("pragma user_version").fetchone()[0] != 1:
                        raise Storage(
                            "Unsupported observation schema. Keep the database and check the dashboard version."
                        )
                    if (
                        db.execute("select profile from state").fetchall()[0][0]
                        != self.profile
                    ):
                        raise Binding()
                    yield db
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise

    def begin(self, op, revision=None):
        with self.lock:
            with self.transaction(
                create=op == "start" and not os.path.lexists(self.path)
            ) as db:
                row = db.execute("select * from state").fetchone()
                expected = {
                    "start": "disabled",
                    "restart": "running",
                    "resume": "paused",
                }
                if row["mode"] != expected[op] or (
                    op != "restart" and row["revision"] != revision
                ):
                    raise ValueError("Collection changed. Refresh health.")
                now = int(time.time())
                if op == "restart":
                    old = db.execute(
                        "select * from sessions order by epoch desc limit 1"
                    ).fetchone()
                    if old["reason"] is None:
                        db.execute(
                            "update sessions set reason='unclean exit' where epoch=?",
                            (old["epoch"],),
                        )
                        db.execute(
                            "insert into gaps(start,stop,reason) values(?,?,'unclean exit')",
                            (max(row["heartbeat"] or 0, old["start"]), now),
                        )
                db.execute(
                    "update gaps set stop=? where stop is null and reason in ('paused','dashboard stopped')",
                    (now,),
                )
                db.execute(
                    "update sources set epoch=epoch+1,cursor=0 where source='health'"
                )
                db.execute(
                    "insert into sessions(epoch,start) select epoch,? from sources where source='health'",
                    (now,),
                )
                db.execute(
                    "update state set mode='running',revision=revision+1,cadence=null"
                )
                if self.fd is None:
                    fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except OSError:
                        os.close(fd)
                        raise Storage("Another collector owns this profile.")
                    self.fd = fd
            self.active = True
            self.error = self.previous = self.last_tick = None
            self.wake.set()
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(
                    target=self.loop, name="Zeus health", daemon=True
                )
                self.thread.start()

    def stop(self, reason, revision=None):
        with self.lock:
            with self.transaction() as db:
                row = db.execute("select * from state").fetchone()
                if revision is not None and (
                    row["revision"] != revision
                    or row["mode"] not in ("running", "mismatch")
                ):
                    raise ValueError("Collection changed. Refresh health.")
                now = int(time.time())
                db.execute(
                    "update sessions set stop=?,reason=? where reason is null",
                    (now, reason),
                )
                db.execute("update gaps set stop=? where stop is null", (now,))
                db.execute("insert into gaps(start,reason) values(?,?)", (now, reason))
                if reason == "paused":
                    db.execute("update state set mode='paused',revision=revision+1")
            self.active = False
            self.error = None
            self.wake.set()

    def close(self):
        with self.lock:
            self.closed = True
            self.wake.set()
            try:
                if self.active:
                    self.stop("dashboard stopped")
            except Exception:
                pass
            self.active = False
        worker = self.thread
        if worker:
            worker.join(1)
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def loop(self):
        while True:
            with self.lock:
                if self.closed or not self.active:
                    self.thread = None
                    return
                self.wake.clear()
                started = time.monotonic()
            try:
                self.tick()
            except Exception as exc:
                with self.lock:
                    self.error = diagnosis(exc)
                    self.previous = None
            delay = INTERVAL - (time.monotonic() - started)
            self.wake.wait(delay if delay > 0 else INTERVAL)

    def tick(self):
        with self.lock:
            if self.closed or not self.active:
                return
            with self.transaction(False) as db:
                rev = db.execute("select revision from state").fetchone()[0]
            prev = self.previous
        t = time.monotonic()
        key = height = synced = error = None
        try:
            height, synced, key = self.read(self.cfg, prev)
            if type(height) != int or not 0 <= height < 2**32 or type(synced) != bool:
                raise ValueError()
        except Exception as exc:
            height = synced = key = None
            error = (
                "binding mismatch" if isinstance(exc, Binding) else "node unavailable"
            )
        now = int(time.time())
        duration = round((time.monotonic() - t) * 1000)
        with self.lock:
            if self.closed or not self.active:
                return
            with self.transaction() as db:
                r = db.execute("select * from state").fetchone()
                if rev != r["revision"] or r["mode"] != "running":
                    return
                epoch, cursor = db.execute(
                    "select epoch,cursor from sources where source='health'"
                ).fetchone()
                delta = (
                    round(t - self.last_tick) if self.last_tick is not None else None
                )
                last = r["heartbeat"]
                if delta is not None and (delta > 90 or abs(now - last - delta) > 10):
                    db.execute(
                        "insert into gaps(start,stop,reason) values(?,?,?)",
                        (
                            last,
                            now,
                            "clock change"
                            if abs(now - last - delta) > 10
                            else "missed checks",
                        ),
                    )
                if error:
                    if not db.execute(
                        "select 1 from gaps where stop is null"
                    ).fetchone():
                        db.execute(
                            "insert into gaps(start,reason) values(?,?)", (now, error)
                        )
                else:
                    db.execute("update gaps set stop=? where stop is null", (now,))
                batch(
                    db,
                    "health",
                    epoch,
                    cursor + 1,
                    lambda c: c.execute(
                        "insert into checks(epoch,at,duration,height,synced,error) values(?,?,?,?,?,?)",
                        (epoch, now, duration, height, synced, error),
                    ),
                )
                db.execute(
                    "update state set heartbeat=?,success=coalesce(?,success),first=coalesce(first,?),error=coalesce(?,error),cadence=?",
                    (now, None if error else now, now, error, delta),
                )
                if error == "binding mismatch":
                    db.execute("update state set mode='mismatch',revision=revision+1")
                    db.execute(
                        "update sessions set stop=?,reason='binding mismatch' where epoch=?",
                        (now, epoch),
                    )
                if delta is None or abs(now - last - delta) <= 10:
                    for table, col in [
                        ("checks", "at"),
                        ("sessions", "stop"),
                        ("gaps", "stop"),
                    ]:
                        db.execute(
                            f"delete from {table} where rowid in (select rowid from {table} where {col}<? limit 256)",
                            (now - WINDOW,),
                        )
            if not error:
                self.last_contact = time.monotonic()
            self.previous = key
            self.last_tick = t
            self.error = None
            if error == "binding mismatch":
                self.active = False

    def status(self):
        out = dict(
            status="disabled",
            mode="disabled",
            revision=0,
            bytes=self.secure(),
            free=shutil.disk_usage(self.home).free,
        )
        if os.path.lexists(self.path):
            with self.transaction(False) as db:
                r = dict(
                    db.execute(
                        "select mode,revision,first,heartbeat,success,error,cadence from state"
                    ).fetchone()
                )
                if r["mode"] not in ("running", "paused", "disabled", "mismatch"):
                    raise Storage("Invalid collection state")
                out.update(r, status=r["mode"])
                out["checks"], out["contacts"] = db.execute(
                    "select count(*),count(height) from checks"
                ).fetchone()
                out["intervals"] = db.execute("select count(*) from gaps").fetchone()[0]
                out["gaps"] = [
                    dict(x)
                    for x in db.execute(
                        "select id,start,stop,reason from gaps order by id desc limit 5"
                    )
                ]
                out["pauses"] = db.execute(
                    "select count(*) from gaps where reason='paused'"
                ).fetchone()[0]
                out["downtime"] = out["intervals"] - out["pauses"]
                for g in out["gaps"]:
                    g["raw_stop"] = g["stop"]
                    g["duration"] = None
                    if g["stop"] is not None:
                        if g["stop"] < g["start"] or g["reason"] == "clock change":
                            g["stop"] = None
                        elif g["reason"] != "unclean exit":
                            g["duration"] = g["stop"] - g["start"]
                session = db.execute(
                    "select start,stop from sessions order by epoch desc limit 1"
                ).fetchone()
                if session:
                    out.update(dict(session))
                item = db.execute(
                    "select height,synced,duration,error as failure from checks order by id desc limit 1"
                ).fetchone()
                if item:
                    out.update(dict(item))
                if r["success"] is not None:
                    out["age"] = int(time.time()) - r["success"]
                if r["mode"] == "running":
                    age = int(time.time()) - (
                        r["success"] if r["success"] is not None else out["start"]
                    )
                    if (
                        age > 90
                        or age < 0
                        or (
                            self.last_contact is not None
                            and time.monotonic() - self.last_contact > 90
                        )
                    ):
                        out["status"] = "stale"
                    elif (
                        not item
                        or item["failure"]
                        or not self.active
                        or self.last_tick is None
                    ):
                        out["status"] = "unavailable"
                    else:
                        out["status"] = "healthy" if item["synced"] else "degraded"
                if r["mode"] == "mismatch":
                    out["status"] = "binding mismatch"
        if self.error:
            out.update(status="unavailable", error=self.error)
        if out["free"] < RESERVE:
            out.update(
                status="unavailable", error="Low disk space. Keep at least 64 MiB free."
            )
        if out.get("status") == "binding mismatch":
            out["error"] = "Verify node identity, network and version before resuming."
        if out.get("error") == "node unavailable":
            out["error"] = (
                "Node unavailable. Check daemon, synchronization and local access."
            )
        return out

    def storage(self):
        # A separate bounded WAL reader leaves the collection and operation locks free.
        if not self.storage_lock.acquire(blocking=False):
            raise ValueError("A storage scan is already running.")
        try:
            if self.closed:
                raise ValueError("Dashboard closing.")
            if not self.secure():
                return dict(total=0, at=int(time.time()), rows=[])
            with closing(sqlite3.connect(self.path.as_uri()+"?mode=ro", uri=True, timeout=0.25)) as db:
                deadline = time.monotonic() + 12
                db.set_progress_handler(lambda: int(time.monotonic() > deadline), 5000)
                db.execute("pragma trusted_schema=off")
                db.execute("begin")
                if (db.execute("pragma user_version").fetchone()[0] != 1
                        or db.execute("select profile from state").fetchall() != [(self.profile,)]):
                    raise ValueError("Check the observation database and node profile.")
                return storage_report(db, self.secure(), int(time.time()))
        except (OSError, sqlite3.Error) as exc:
            if "no such table: dbstat" in str(exc) or "no such column: stat.aggregate" in str(exc):
                raise ValueError("This SQLite build cannot measure storage by data type.") from None
            raise ValueError("Storage scan unavailable or timed out. Try again later.") from None
        finally:
            self.storage_lock.release()

    def request(self, req):
        op = req.get("operation")
        fields = {"action", "operation", "node"}
        if op not in ("status", "storage"):
            fields.add("revision")
        if (
            not self.cfg.get("node")
            or req.get("node") != self.cfg["node"]
            or set(req) != fields
            or op not in ("start", "pause", "resume", "status", "storage")
        ):
            raise ValueError("Invalid collection request.")
        if op == "storage":
            return self.storage()
        with self.lock:
            if self.closed:
                raise ValueError("Dashboard closing.")
            try:
                if op != "status":
                    rev = req["revision"]
                    if type(rev) != int:
                        raise ValueError("Invalid revision.")
                    if op == "pause":
                        self.stop("paused", rev)
                    else:
                        if op == "start" and (
                            rev != 0
                            or (
                                os.path.lexists(self.path)
                                and self.path.stat().st_size == 0
                            )
                        ):
                            raise ValueError("Refresh collection health.")
                        self.begin(op, rev)
                return self.status()
            except ValueError:
                raise
            except Exception as exc:
                return dict(
                    status="binding mismatch"
                    if isinstance(exc, Binding)
                    else "unavailable",
                    error=diagnosis(exc),
                )
