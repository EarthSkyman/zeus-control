"""Native CLBOSS smoke test against an isolated offline Core Lightning fixture.
Run from control/portable with a locally built plugin path as the only argument.
"""

import subprocess, tempfile, threading, socket, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import full_auto as f

A = "02" + "11" * 32
B = "03" + "22" * 32
args = f.start_args(f.DEFAULTS, {A: ["lnfee", "close"], B: ["open", "balance"]})
opts = {k: v for k, v in args.items() if k.startswith("clboss-")}
seen = set()


def serve_rpc():
    conn, _ = s.accept()
    for raw in conn.makefile("rb"):
        if not raw.strip():
            continue
        q = json.loads(raw)
        if "id" not in q:
            continue
        method = q["method"]
        seen.add(method)
        results = {
            "getinfo": dict(
                id="02" + "33" * 32, version="v26.06.10-blake2b.4", blockheight=980000, network="bitcoin"
            ),
            "listconfigs": dict(configs={"offline": dict(set=True)}),
            "help": dict(help=[]),
            "listpeerchannels": dict(channels=[]),
            "listpeers": dict(peers=[]),
            "listnodes": dict(nodes=[]),
            "feerates": dict(perkw=dict(opening=500)),
            "listfunds": dict(channels=[], outputs=[]),
            "listchannels": dict(channels=[]),
            "listforwards": dict(forwards=[]),
            "listpays": dict(pays=[]),
            "listinvoices": dict(invoices=[]),
            "listsendpays": dict(payments=[]),
        }
        ans = (
            dict(result=results[method])
            if method in results
            else dict(error=dict(code=-32601, message="Unknown command"))
        )
        conn.sendall((json.dumps(dict(jsonrpc="2.0", id=q["id"], **ans)) + "\n\n").encode())


def serve():
    try:
        serve_rpc()
    except (BrokenPipeError, ConnectionResetError):
        pass  # The plugin closes the RPC socket during teardown.


def req(i, op, params):
    p.stdin.write(json.dumps(dict(id=i, method=op, jsonrpc="2.0", params=params)) + "\n\n")
    p.stdin.flush()
    for raw in p.stdout:
        if not raw.strip():
            continue
        ans = json.loads(raw)
        if ans.get("id") == i:
            assert "result" in ans, ans
            return ans["result"]
        if ans.get("params", {}).get("level") in ("warn", "error", "unusual"):
            print(ans["params"]["message"][:160], flush=True)
    raise RuntimeError(op)


with tempfile.TemporaryDirectory() as td, socket.socket(socket.AF_UNIX) as s:
    s.bind(td + "/lightning-rpc")
    s.listen()
    threading.Thread(target=serve, daemon=True).start()
    p = subprocess.Popen(
        [str(Path(sys.argv[1]).resolve())], cwd=td, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    try:
        man = req(1, "getmanifest", {})
        declared = {o["name"][7:]: o["default"] for o in man["options"]}
        assert declared == dict(f.DEFAULTS, **{"zeus-exclude": ""})
        print("manifest passed", flush=True)
        for o in man["options"]:
            if o["type"] != "string" and o["name"] in opts:
                opts[o["name"]] = json.loads(opts[o["name"]])
        req(
            2,
            "init",
            dict(
                options=opts,
                configuration={"lightning-dir": td, "network": "bitcoin", "rpc-file": "lightning-rpc"},
            ),
        )
        print("init passed", flush=True)
        status = req(3, "clboss-status", {})
        assert status["info"]["version"] == "v0.17.4"
        assert status["zeus_auto_open"] is False
        assert not seen.intersection({"multifundchannel", "fundchannel"})
        assert status["unmanaged"][A] == "close, lnfee" and status["unmanaged"][B] == "balance, open"
        req(4, "clboss-unmanage", dict(nodeid=A, tags="balance"))
        status = req(5, "clboss-status", {})
        assert status["unmanaged"][A] == "balance, close, lnfee"
        assert status.get("boltz_swaps") == {}
        print("exclusions and XBT provider isolation passed")
    finally:
        assert not seen.intersection(("sendpay", "fundchannel", "multifundchannel", "setchannel", "close"))
        p.terminate()
        p.wait()
