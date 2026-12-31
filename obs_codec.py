"""Lossless observation storage. All writes use the caller's observation transaction."""

import hashlib
import json
import re
import struct
import zlib
from functools import lru_cache

from decision_trace import digest, encode

MAX = 16 << 20
POLICY = ("enforced", "local", "remote_policy", "gossip_in", "gossip_out")


def exists(db, name):
    return db.execute("select 1 from sqlite_master where type='table' and name=?", (name,)).fetchone()


def install(db):
    # Older collectors must refuse a mixed database rather than skip packed rows.
    db.execute("update live_state set version=2 where version=1")
    for sql in (
        "create table if not exists event_peers(id integer primary key,peer blob unique,uses integer default 0)",
        "create table if not exists channel_refs(id integer primary key,ref text unique)",
        "create table if not exists check_blocks(first integer primary key,last integer,body blob)",
        "create table if not exists channel_blocks(id integer primary key,body blob)",
        "create table if not exists market_blocks(id integer primary key,feed text,body blob)",
    ):
        db.execute(sql)
    if exists(db, "market_events"):
        db.execute("""create trigger if not exists event_use after insert on market_events
            when typeof(new.body)='blob' begin
            update event_peers set uses=uses+1 where id=new.peer;
            end""")
        db.execute("""create trigger if not exists event_drop after delete on market_events
            when typeof(old.body)='blob' begin
            update event_peers set uses=uses-1 where id=old.peer;
            delete from event_peers where id=old.peer and uses=0;
            end""")


def inflate(blob, limit=MAX):
    z = zlib.decompressobj()
    raw = z.decompress(blob, limit + 1)
    if len(raw) > limit or not z.eof or z.unused_data:
        raise ValueError("Invalid observation block")
    return raw


def seal(raw, level=3):
    return hashlib.sha256(raw).digest() + zlib.compress(raw, level)


def open_block(blob):
    raw = inflate(blob[32:], MAX * 2)
    if hashlib.sha256(raw).digest() != blob[:32]:
        raise ValueError("Observation checksum mismatch")
    return raw


def binary(key):
    return bytes.fromhex(key) if key and re.fullmatch("[0-9a-f]{64}", key) else key


def text(key):
    return key.hex() if isinstance(key, bytes) else key


def activity(raw):
    return inflate(raw).decode() if isinstance(raw, bytes) else raw


def compress_activity(row):
    src, ref, payment, at, seen, raw = row
    if isinstance(raw, str) and len(raw) <= MAX:
        data = raw.encode()
        if len(data) <= MAX:
            compressed = zlib.compress(data, 6)
            if len(compressed) < len(data) and activity(compressed) == raw:
                raw = compressed
    return src, binary(ref), binary(payment), at, seen, raw


def dictionary_id(db, table, column, value):
    row = db.execute(f"select id from {table} where {column}=?", (value,)).fetchone()
    if row:
        return row[0]
    return db.execute(f"insert into {table}({column}) values(?)", (value,)).lastrowid


# Compact events store a type byte, attempt flag, duration and reason.
# Only the native event feed can reproduce a key from its index.
KINDS = ("ping", "connect", "connect_fail", "disconnect", "online sample", "offline sample")


def event_key(key, index):
    if type(index) is int and 0 < index < 2**63 and digest(["events", index]) == key:
        return struct.pack(">Q", index)
    return binary(key)


def event_body(peer, at, raw, key):
    if isinstance(raw, str):
        return raw, key
    kind, flag, duration = struct.unpack(">BBq", raw[:10])
    index = None
    if len(key) == 8:
        index, = struct.unpack(">Q", key)
        key = digest(["events", index])
    else:
        key = text(key)
    return encode(dict(peer=peer, at=at, kind=KINDS[kind], index=index,
                       attempt=(None, False, True)[flag], reason=raw[10:].decode(),
                       durationNs=None if duration == -1 else duration)), key


def compact_event(db, row):
    ident, seen, at, peer, raw, key = row
    x = json.loads(raw)
    duration = x.get("durationNs")
    if (x.get("kind") not in KINDS or not isinstance(x.get("reason"), str)
            or not isinstance(peer, str) or not re.fullmatch("[0-9a-f]{64}(?:[0-9a-f]{2})?", peer)
            or (duration is not None and (type(duration) is not int or not 0 <= duration < 2**63))
            or x.get("attempt") not in (True, False, None)):
        return row
    handle = event_key(key, x.get("index"))
    if not isinstance(handle, bytes):
        return row
    body = struct.pack(">BBq", KINDS.index(x["kind"]), (None, False, True).index(x.get("attempt")),
                       -1 if duration is None else duration) + x["reason"].encode()
    if event_body(peer, at, body, handle) != (raw, key):
        return row
    peer_id = dictionary_id(db, "event_peers", "peer", bytes.fromhex(peer))
    return ident, seen, at, peer_id, body, handle


def events(db, suffix="", args=()):
    peers = {}
    for i, seen, at, peer, body, key in db.execute("select * from market_events " + suffix, args):
        if isinstance(body, bytes):
            if peer not in peers:
                peers[peer] = db.execute("select peer from event_peers where id=?", (peer,)).fetchone()[0].hex()
            peer = peers[peer]
        raw, key = event_body(peer, at, body, key)
        yield i, seen, at, peer, raw, key


def insert_event(db, seen, event, raw, key):
    # An index replay can straddle the migration. Check both encodings.
    handle = event_key(key, event.get("index"))
    if db.execute("select 1 from market_events where uniqueKey in (?,?)", (key, handle)).fetchone():
        return 0
    row = (None, seen, event["at"], event["peer"], raw, key)
    if db.execute("select 1 from sqlite_master where name='event_use'").fetchone():
        row = compact_event(db, row)
    db.execute("insert into market_events values(?,?,?,?,?,?)", row)
    return 1


def check_rows(blob):
    a = b = 0
    for da, db in struct.iter_unpack(">qq", open_block(blob)):
        a += da
        b += db
        yield a, b


def checks(db, low, high):
    if exists(db, "check_blocks"):
        for blob, in db.execute("select body from check_blocks where first<=? and last>=? order by first",
                                (high, low)):
            for pair in check_rows(blob):
                if low <= pair[0] <= high:
                    yield pair
    for t, through in db.execute("select known,through from forward_checks where known between ? and ? order by known",
                                 (low, high)):
        yield t, through


def latest(db, at):
    row = db.execute("select known,through from forward_checks where known<=? order by known desc limit 1",
                     (at,)).fetchone()
    if row or not exists(db, "check_blocks"):
        return row
    block = db.execute("select body from check_blocks where first<=? order by first desc limit 1", (at,)).fetchone()
    return max((pair for pair in check_rows(block[0]) if pair[0] <= at), default=None) if block else None


def add_check(db, now, through):
    # On a backwards clock step, rewrite at most one block and preserve the original first observation.
    if exists(db, "check_blocks"):
        last = db.execute("select max(first) from check_blocks").fetchone()[0]
        if last is not None:
            row = db.execute("select first,last,body from check_blocks where first<=? order by first desc limit 1",
                             (now,)).fetchone()
            if row is None:
                row = db.execute("select first,last,body from check_blocks order by first limit 1").fetchone()
            if row[0] != last or now <= row[1]:
                items = dict(check_rows(row[2]))
                items.setdefault(now, through)
                rows = sorted(items.items())
                db.execute("delete from check_blocks where first=?", (row[0],))
                if len(rows) > 128:
                    write_checks(db, rows[:64])
                    rows = rows[64:]
                write_checks(db, rows)
                return
    db.execute("insert or ignore into forward_checks values(?,?)", (now, through))


def pack_checks(db):
    rows = [tuple(r) for r in db.execute("select * from forward_checks order by known limit 128")]
    if len(rows) < 128:
        return False
    write_checks(db, rows)
    db.execute("delete from forward_checks where known<=?", (rows[-1][0],))
    return True


def expire_checks(db, cutoff):
    for first, last, blob in db.execute(
        "select * from check_blocks where first<? order by first limit 8", (cutoff,)
    ).fetchall():
        db.execute("delete from check_blocks where first=?", (first,))
        if last >= cutoff:
            write_checks(db, [row for row in check_rows(blob) if row[0] >= cutoff])


def write_checks(db, rows):
    prev = (0, 0)
    data = bytearray()
    for a, b in rows:
        data.extend(struct.pack(">qq", a-prev[0], b-prev[1]))
        prev = a, b
    blob = seal(data)
    if list(check_rows(blob)) != rows:
        raise ValueError("Forward check round trip failed")
    db.execute("insert into check_blocks values(?,?,?)", (rows[0][0], rows[-1][0], blob))


def channel_data(rows):
    # Split policy from liquidity inside each independently recoverable block.
    policies, states = {}, []
    for ident, ref, raw in rows:
        x = json.loads(raw)
        if isinstance(x, dict) and encode(x) == raw:
            policy = encode({k: x.pop(k) for k in POLICY if k in x})
            states.append([ident, ref, policies.setdefault(policy, len(policies)), x])
        else:
            states.append([ident, ref, None, raw])
    return seal(encode([list(policies), states]).encode())


def channel_rows(blob):
    policies, states = json.loads(open_block(blob))
    for ident, ref, k, state in states:
        if k is not None:
            state.update(json.loads(policies[k]))
            state = encode(state)
        yield ident, ref, state


def market_data(rows):
    return seal(b"".join(struct.pack(">QI", i, len(b)) + b for i, b in rows), 9)


def market_rows(blob):
    data = open_block(blob)
    offset = 0
    while offset < len(data):
        ident, n = struct.unpack_from(">QI", data, offset)
        offset += 12
        if n > MAX or offset+n > len(data):
            raise ValueError("Invalid market slot")
        yield ident, data[offset:offset+n]
        offset += n


def verified_block(kind, rows):
    pack, unpack = (channel_data, channel_rows) if kind == "channel" else (market_data, market_rows)
    blob = pack(rows)
    if list(unpack(blob)) != rows:
        raise ValueError("Observation round trip failed")
    return blob


def channel_reader(db):
    @lru_cache(maxsize=8)
    def block(k):
        blob, = db.execute("select body from channel_blocks where id=?", (k,)).fetchone()
        return {i: (ref, body) for i, ref, body in channel_rows(blob)}

    def read(ident, body):
        return block(int(body))[ident][1] if isinstance(body, bytes) else body
    return read


def channel_ref(db, ref):
    if isinstance(ref, bytes):
        return db.execute("select ref from channel_refs where id=?", (int(ref),)).fetchone()[0]
    return ref


def packed_ref(db, ref):
    if exists(db, "channel_refs"):
        r = db.execute("select id from channel_refs where ref=?", (ref,)).fetchone()
        if r:
            return str(r[0]).encode()
    return ref


def market_reader(db):
    @lru_cache(maxsize=1)
    def block(k):
        blob, = db.execute("select body from market_blocks where id=?", (k,)).fetchone()
        return dict(market_rows(blob))

    def read(ident, body):
        return block(body // 2)[ident] if type(body) is int else inflate(body)
    return read


def expire(db, kind, rows):
    # Prune individual slots with the corresponding history rows, even if a
    # cutoff bisects a block. Never leave a dangling or recycled reference.
    channel = kind == "channel"
    table = "live_channels" if channel else "market_log"
    by_block = {}
    expired_refs = set()
    for i, body in rows:
        if channel and isinstance(body, bytes):
            by_block.setdefault(int(body), set()).add(i)
        elif not channel and type(body) is int:
            by_block.setdefault(body // 2, set()).add(i)
    for k, ids in by_block.items():
        blob, = db.execute(f"select body from {kind}_blocks where id=?", (k,)).fetchone()
        original = list((channel_rows if channel else market_rows)(blob))
        if channel:
            expired_refs.update(ref for i, ref, _ in original if i in ids)
        kept = [x for x in original if x[0] not in ids]
        if len(kept) + len(ids) != len(original):
            raise ValueError("Inconsistent observation block")
        if kept:
            db.execute(f"update {kind}_blocks set body=? where id=?", (verified_block(kind, kept), k))
        else:
            db.execute(f"delete from {kind}_blocks where id=?", (k,))
    db.executemany(f"delete from {table} where id=?", ((r[0],) for r in rows))
    for k in expired_refs:
        db.execute("delete from channel_refs where id=? and not exists(select 1 from live_channels where ref=?)",
                   (k, str(k).encode()))


def pack_channels(db, rows):
    group = []
    for i, ref, start, stop, raw in rows:
        if len(raw) > 65536:
            continue
        key = dictionary_id(db, "channel_refs", "ref", ref)
        group.append((i, key, raw))
    if not group:
        return
    blob = verified_block("channel", group)
    k = db.execute("insert into channel_blocks(body) values(?)", (blob,)).lastrowid
    refs = {i: str(key).encode() for i, key, _ in group}
    db.executemany("delete from live_channels where id=?", ((i,) for i in refs))
    db.executemany("insert into live_channels values(?,?,?,?,?)",
                   ((i, refs[i], start, stop, str(k).encode())
                    for i, _, start, stop, _ in rows if i in refs))


def pack_market(db, feed, rows):
    group = []
    size = 0

    def flush():
        if group:
            blob = verified_block("market", group)
            k = db.execute("insert into market_blocks(feed,body) values(?,?)", (feed, blob)).lastrowid
            # Preserve the transaction history's original length(body)>12 filter.
            headers = [tuple(db.execute("select id,feed,at,base,status,full from market_log where id=?",
                                        (i,)).fetchone()) for i, _ in group]
            db.executemany("delete from market_log where id=?", ((i,) for i, _ in group))
            db.executemany("insert into market_log values(?,?,?,?,?,?,?)",
                           ((*header, 2*k + flags[header[0]]) for header in headers))
            group.clear()

    flags = {}
    for i, base, body in rows:
        raw = inflate(body)
        if base or size + len(raw) > 524288:
            flush()
            size = 0
        flags[i] = int(len(body) > 12)
        group.append((i, raw))
        size += len(raw)
    flush()


def compact(db, table, cursor, now=None):
    """One bounded maintenance step. Old rows remain readable between commits."""
    if not exists(db, table):
        return
    if table == "forward_checks":
        return True if pack_checks(db) else None
    if table == "own_activity":
        rows = db.execute("""select * from own_activity where (src,ref)>(?,?)
                            and typeof(ref)='text' order by src,ref limit 64""",
                          cursor or ("", "")).fetchall()
        for row in rows:
            packed = compress_activity(row)
            if packed != tuple(row):
                db.execute("delete from own_activity where src=? and ref=?", row[:2])
                db.execute("insert into own_activity values(?,?,?,?,?,?)", packed)
        return rows[-1][:2] if rows else None
    if table == "market_log":
        feed, at, ident = cursor or ("", -1, 0)
        rows = db.execute("""select id,base,body,at from market_log where feed=?
            and (at,id)>(?,?) and typeof(body)='blob' order by at,id limit 32""", (feed, at, ident))
        group = []
        first = None
        for i, base, body, at in rows:
            if first is None:
                first = at
            group.append((i, base, body))
            if len(body) > 65536:
                break
        # Leave a short recent tail to fill on the next maintenance pass.
        if group and (len(group) == 32 or now is None or now - first > 3600 * 10**9
                      or any(base or len(b) > 65536 for _, base, b in group)):
            pack_market(db, feed, group)
            return feed, at, group[-1][0]
        nxt = db.execute("select min(feed) from market_log where feed>?", (feed,)).fetchone()[0]
        return (nxt, -1, 0) if nxt else None
    if table == "live_channels":
        rows = db.execute("""select * from live_channels where id>? and stop is not null
            and typeof(body)='text' order by id limit 32""", (cursor or 0,)).fetchall()
        if rows and len(rows) < 32 and now and now - min(r[3] for r in rows) < 3600 * 10**9:
            return
        pack_channels(db, rows)
    elif table == "market_events":
        rows = db.execute("""select * from market_events where id>? and typeof(body)='text'
            order by id limit 256""", (cursor or 0,)).fetchall()
        packed = [compact_event(db, tuple(row)) for row in rows]
        db.executemany("delete from market_events where id=?", ((r[0],) for r in packed))
        db.executemany("insert into market_events values(?,?,?,?,?,?)", packed)
    else:
        raise ValueError("Unknown observation table")
    return rows[-1][0] if rows else None


TABLES = ("forward_checks", "live_channels", "market_events", "market_log", "own_activity")
