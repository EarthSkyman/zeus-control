"""Optional local, read-only corroboration for multi-channel splices."""
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import subprocess

from manager import negotiation_aborted, readiness_timeout, native_refusal
from native import need


def configure(manager, scope, check):
    cli = os.getenv("ZEUS_BITCOIN_CLI")
    if not cli:
        return
    need(Path(cli).is_absolute() and os.access(cli, os.X_OK), "Invalid Knots CLI path.")

    def proof(outputs, block=None, height=None):
        info = manager.identity()
        if not manager.sync(info) or (height is not None and height != info["blockheight"]):
            return False
        tip = manager.rpc("getrawblockbyheight", height=info["blockheight"])["blockhash"]
        if not re.fullmatch("[0-9a-f]{64}", tip):
            return False
        for key, amount in outputs.items():
            if not re.fullmatch(r"[a-f0-9]{64}:[0-9]{1,10}", key):
                return False
            raw = subprocess.check_output(
                [cli, "-rpcconnect=127.0.0.1", "-rpcclienttimeout=5", "gettxout", *key.split(":"), "true"],
                stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=7,
            )
            coin = json.loads(raw or b"null", parse_float=Decimal)
            if (not coin or coin["bestblock"] != tip or coin["confirmations"] < 1
                    or (amount is not None and coin["value"] * 100_000_000_000 != amount)
                    or (block is not None and coin["confirmations"] != height - block + 1)):
                return False
        return bool(outputs)

    def verify_change(change, height, block):
        try:
            return 0 < block <= height and proof(change, block, height)
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
            return False

    def verify_timeout(job):
        p = job["plan"]
        ids = p["ids"]
        if not all(re.fullmatch("[0-9a-f]{64}", k) for k in ids) or not check(ids):
            return False
        findings = abort_evidence(scope, job)
        if findings is None:
            return False
        outputs = dict(job.get("recovery_wallet", p["wallet"]))
        outputs.update({leg["output"]: leg["capacity"] for leg in p["replacements"]})
        if not proof(outputs) or not check(ids):
            return False
        job["abort_peers"] = findings
        return True

    manager.verify_timeout = verify_timeout
    manager.abort_history = lambda job: abort_evidence(scope, job)
    manager.verify_change = verify_change


def abort_evidence(scope, job, prefix=""):
    p = job["plan"]
    ids = p["ids"]
    refused = native_refusal(job)
    pattern = ("Finished processing confirmed stfu|Peer initiated tx_abort|We got TX_ABORT ack|"
               "Peer connection lost|Abort requested with no splice in progress" if refused else
               "Finished processing confirmed stfu|channeld sent STFU mode timed out")
    # Scope the journal before the line cap. Only the CLN logger prefix
    # identifies a participant, never a peer ID quoted in the message.
    peers = {leg["peer"] for leg in p["replacements"]}
    if not peers or not all(re.fullmatch("[0-9a-f]{66}", peer) for peer in peers):
        return None
    if not re.fullmatch(r"[a-zA-Z0-9._ -]{0,32}", prefix):
        return None
    pattern = ("^" + re.escape(prefix) + r"\S+ INFO +(?:" + "|".join(sorted(peers)) +
               r")(?:-channeld)?-chan#[0-9]+: .*(?:" + pattern + ")")
    end = job["started"] + (360 if refused else 900)
    if job.get("recovered_at"):
        end = min(end, job["recovered_at"] + 1)
    limit = (6 if refused else 3) * len(ids)
    lines = subprocess.check_output([
        "/usr/bin/journalctl", "--boot", "_UID=" + str(scope[1]), "_COMM=lightningd", "_PID=" + str(scope[0]),
        "--since=@" + str(job["started"]), "--output=cat", "--no-pager",
        "--grep=" + pattern, "--until=@" + str(end),
        "--reverse", "--lines=" + str(limit + 1),
    ], text=True, stderr=subprocess.DEVNULL, timeout=5).splitlines()
    if len(lines) > limit or any(not line.startswith(prefix) for line in lines):
        return None
    lines = [line[len(prefix):] for line in lines]
    if refused:
        findings = {}
        if negotiation_aborted(reversed(lines), p, job["started"], findings):
            return findings
    elif readiness_timeout(reversed(lines), p["replacements"], job["started"]):
        return {}
    return None
