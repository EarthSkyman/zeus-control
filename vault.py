"""Encrypted, versioned emergency kits. Never import state into a running node."""

import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import time
import tempfile

import bridge
from native import need
from provision import ROOT, owned, private, run, save

POLICY = ROOT / "backup.json"
FILES = ("hsm_secret", "emergency.recover")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def folder(value):
    p = Path(value)
    need(
        p.is_absolute() and p.resolve() == p and p.is_dir() and owned(p, True),
        "Select an existing, operator-owned folder without symbolic links or shared write permissions.",
    )
    return p


def local_file(p, limit=8 << 20):
    need(owned(p) and 0 < p.stat().st_size <= limit, "Invalid recovery file or unsafe permissions.")
    return p.read_bytes()


def snapshot(directory, node):
    values = {name: base64.b64encode(local_file(directory / name)).decode() for name in FILES}
    need(
        not (directory / "hsm_secret").stat().st_mode & 0o077, "Restrict the HSM file to the node owner."
    )
    return json.dumps(dict(format=1, node=node, files=values), sort_keys=True).encode()


def unpack(archive, key):
    need(
        key.name == "zeus-recovery.key" and owned(key) and not key.stat().st_mode & 0o077,
        "Use the original owner-only zeus-recovery.key.",
    )
    raw = run("/usr/bin/age", "-d", "-i", key, data=local_file(archive, 16 << 20))
    doc = json.loads(raw)
    need(
        doc["format"] == 1
        and re.fullmatch("0[23][a-f0-9]{64}", doc["node"])
        and set(doc["files"]) == set(FILES),
        "Unrecognized recovery kit.",
    )
    return doc


def configure(socket, node, target, keydir):
    need(not POLICY.exists(), "A backup plan is already configured.")
    scope = bridge.credentials(socket)
    need(
        scope[1] == os.getuid() and Path(f"/proc/{scope[0]}/cwd").samefile(socket.parent),
        "Automatic backup requires a local CLN daemon owned by this user with its native socket.",
    )
    bridge.check_node(bridge.bounded_request(socket, scope, "getinfo", {}), node)
    dest = folder(target)
    keys = folder(keydir)
    need(
        dest != keys and not dest.is_relative_to(keys) and not keys.is_relative_to(dest),
        "Use separate locations for the backup and recovery key.",
    )
    source = socket.parent
    need(
        owned(source, True) and not dest.is_relative_to(source) and not keys.is_relative_to(source),
        "Keep both copies outside the node directory.",
    )
    raw = snapshot(source, node)
    key = keys / "zeus-recovery.key"
    need(not key.exists(), "Use an empty key folder. Existing keys are never replaced.")
    run("/usr/bin/age-keygen", "-o", key)
    recipient = run("/usr/bin/age-keygen", "-y", key).decode().strip()
    plan = dict(
        node=node,
        source=str(source),
        destination=str(dest),
        recipient=recipient,
        hsm=digest(local_file(source / "hsm_secret")),
        marker=secrets.token_hex(16),
    )
    with (dest / (".zeus-" + plan["marker"])).open("xb") as f:
        f.write(node.encode())
    write_copy(plan, raw, key)
    return plan


def write_copy(plan, raw, key=None):
    dest = folder(plan["destination"])
    need(
        local_file(dest / (".zeus-" + plan["marker"])) == plan["node"].encode(),
        "The original backup volume is unavailable.",
    )
    data = run("/usr/bin/age", "-r", plan["recipient"], data=raw)
    name = time.strftime("zeus-%Y%m%d-%H%M%S-", time.gmtime()) + secrets.token_hex(5) + ".age"
    save(dest / name, data)
    need(local_file(dest / name, 16 << 20) == data, "Backup integrity check failed.")
    now = int(time.time())
    if key:
        need(unpack(dest / name, key) == json.loads(raw), "Recovery drill failed.")
        plan["verified"] = now
    plan.update(filename=name, checksum=digest(data), saved=now, content=digest(raw))
    save(POLICY, json.dumps(plan).encode())


def check(refresh=False, force=False):
    with (ROOT / "backup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        plan = json.loads(POLICY.read_text())
        src = Path(plan["source"])
        dest = folder(plan["destination"])
        need(
            local_file(dest / (".zeus-" + plan["marker"])) == plan["node"].encode(),
            "Wrong backup volume.",
        )
        raw = snapshot(src, plan["node"])
        need(
            digest(base64.b64decode(json.loads(raw)["files"]["hsm_secret"])) == plan["hsm"],
            "Node identity changed. Backup stopped.",
        )
        need(
            digest(local_file(dest / plan["filename"], 16 << 20)) == plan["checksum"],
            "Backup damaged or missing.",
        )
        if refresh and (force or digest(raw) != plan["content"]):
            write_copy(plan, raw)
        return dict(
            node=plan["node"],
            filename=plan["filename"],
            destination=str(dest),
            saved=plan["saved"],
            verified=plan["verified"],
            current=digest(raw) == plan["content"],
        )


def recover(archive, keydir, output):
    doc = unpack(Path(archive), folder(keydir) / "zeus-recovery.key")
    parent = folder(output)
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        kit = Path(tmp) / "kit"
        private(kit)
        for name in FILES:
            value = base64.b64decode(doc["files"][name], validate=True)
            need(value, "Empty recovery file.")
            save(kit / name, value)
        final = parent / ("zeus-recovered-" + secrets.token_hex(6))
        kit.rename(final)
    return dict(directory=str(final), node=doc["node"])
