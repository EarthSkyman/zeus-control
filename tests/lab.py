"""Fresh ephemeral XBT lab. Run through tests/lab.sh only."""

import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from earnings import earnings
from manager import Manager
from settings import Settings, render

base = Path.cwd()
assert os.geteuid() != 0 and set(os.listdir("/sys/class/net")) == {"lo"}
assert base.parent == Path("/run") and base.name.startswith("zc-check-")
cln = os.environ["LAB_CLN"]
procs = []


def btc(*args):
    out = (
        subprocess.check_output(
            [os.environ["LAB_CLI"], "-regtest", "-datadir=" + str(base), *map(str, args)],
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        .decode()
        .strip()
    )
    try:
        return json.loads(out)
    except ValueError:
        return out


def rpc(i, method, **params):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(45)
        s.connect(str(base / str(i) / "regtest/lightning-rpc"))
        s.sendall(json.dumps(dict(id=1, jsonrpc="2.0", method=method, params=params)).encode() + b"\n\n")
        data = bytearray()
        while not data.endswith(b"\n\n"):
            chunk = s.recv(65536)
            assert chunk
            data.extend(chunk)
        reply = json.loads(data)
        if "error" in reply:
            err = reply["error"]
            raise ValueError(method + " " + str(err["code"]) + " " + str(err["message"])[:130])
        return reply["result"]


def wait(test, n=260):
    for _ in range(n):
        try:
            if test():
                return
        except (OSError, subprocess.CalledProcessError):
            pass
        time.sleep(0.25)
    raise RuntimeError("lab timeout " + str(test))


def mine(n=6):
    btc("generatetoaddress", n, btc("getnewaddress"))
    h = btc("getblockcount")
    wait(lambda: all(rpc(i, "getinfo")["blockheight"] == h for i in range(4)))


def run():
    (base / "bitcoin.conf").write_text("""server=1
listen=0
dnsseed=0
discover=0
listenonion=0
txindex=1
dbcache=64
par=1
fallbackfee=0.0002
debuglogfile=0
[regtest]
connect=0
testactivationheight=blake2b@1
""")
    procs.append(
        subprocess.Popen(
            [os.environ["LAB_DAEMON"], "-datadir=" + str(base), "-regtest"], stdout=subprocess.DEVNULL
        )
    )
    wait(lambda: btc("getblockchaininfo")["chain"] == "regtest")
    assert not btc("getpeerinfo")
    btc("generatetodescriptor", 1, "raw(51)")
    assert btc("getdeploymentinfo")["blake2b"] == dict(height=1, active=True)
    assert len(btc("getblockheader", btc("getblockhash", 1), "false")) == 328
    btc("createwallet", "control")
    for i in range(4):
        path = base / str(i)
        path.mkdir()
        options = {"autoconnect-seeker-peers": 150, "funding-confirms": 3}
        if i == 3:
            options.update(
                {
                    "log-timestamps": True,
                    "message-padding": True,
                    "cltv-final": 18,
                    "cltv-delta": 34,
                    "require-confirmed-inputs": True,
                    "max-concurrent-htlcs": 30,
                    "funding-confirms": 3,
                    "fee-base": 1000,
                    "fee-per-satoshi": 10,
                    "disable-mpp": True,
                }
            )
        (path / "options.conf").write_text(render(options))
        (path / "config").write_text(f"""alias=Control-{i}
include {path}/options.conf
bind-addr=127.0.0.1:{29001 + i}
bitcoin-cli={os.environ["LAB_CLI"]}
bitcoin-datadir={base}
bitcoin-rpcconnect=127.0.0.1
disable-plugin=commando
disable-plugin=clnrest
disable-plugin=cln-grpc
disable-plugin=exposesecret
disable-plugin=cln-currencyrate
disable-plugin=recklessrpc
disable-plugin=cln-lsps-service
""")
        procs.append(
            subprocess.Popen(
                [cln, "--network=regtest", "--lightning-dir=" + str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
    wait(lambda: all(rpc(i, "getinfo")["network"] == "regtest" for i in range(4)))
    ids = [rpc(i, "getinfo")["id"] for i in range(4)]
    assert all(int(rpc(i, "getinfo")["our_features"]["init"], 16) & (1 << 512) for i in range(4))
    assert (
        rpc(0, "listconfigs", config="autoconnect-seeker-peers")["configs"]["autoconnect-seeker-peers"][
            "value_int"
        ]
        == 150
    )
    rpc(0, "setconfig", config="min-capacity-sat", val="12000", transient=True)
    assert (
        rpc(0, "listconfigs", config="min-capacity-sat")["configs"]["min-capacity-sat"]["value_int"] == 12000
    )
    print("isolated XBT, startup include and live update verified")
    mine(110)
    for i in range(4):
        btc("sendtoaddress", rpc(i, "newaddr")["bech32"], "0.12")
    mine()
    for i, j in [(0, 1), (0, 2), (0, 3), (1, 3), (2, 3)]:
        rpc(i, "connect", id=ids[j], host="127.0.0.1", port=29001 + j)

    import bridge

    sockpath = base / "0/regtest/lightning-rpc"

    def primary(method, **args):
        if method in ("close", "fundchannel", "multifundchannel", "splicein", "spliceout"):
            return bridge.bounded_request(sockpath, (procs[1].pid, os.geteuid()), method, args)
        return rpc(0, method, **args)

    from types import SimpleNamespace

    identity_scope = SimpleNamespace(owner=ids[0])
    admin = Settings(
        primary,
        lambda *a: None,
        base / "0/options.conf",
        Path(__file__).resolve().parents[1] / "options.json",
    )
    from contextlib import closing

    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("create table jobs(body text)")
        for k, v in {
            "min-capacity-sat": 13000,
            "askrene-timeout": 12,
            "askrene-max-threads": 3,
            "xpay-handle-pay": False,
            "xpay-slow-mode": True,
            "autoclean-cycle": 3700,
            "autoclean-networkevents-age": 0,
        }.items():
            args = dict(action="setting", key=k, value=v)
            token = admin.change(args, identity_scope, db)["id"]
            admin.change(dict(args, id=token), identity_scope, db)
            assert admin.saved()[k] == v
            print("verified", k)

    def identity():
        info = primary("getinfo")
        assert info["network"] == "regtest" and info["id"] == ids[0]
        return info

    def handle(action, **args):
        return Manager(base, primary, identity, set(), None).handle(dict(action=action, **args))

    def execute(**args):
        q = handle("review", args=args)
        print("review", args["kind"], q["plan"].get("total_sat"), q["plan"].get("fee"))
        try:
            r = handle("execute", id=q["id"])
        except ValueError:
            second = handle("review", args=args)["plan"]
            print(
                "changes",
                [k for k in second if q["plan"][k] != second[k]],
                [(x["amount"], x["fee"]) for x in q["plan"].get("moves", [])],
                [(x["amount"], x["fee"]) for x in second.get("moves", [])],
            )
            raise
        print("receipt", r["status"], r.get("done"), r["message"], r.get("details", [])[:1])
        try:
            handle("execute", id=q["id"])
            raise AssertionError("duplicate accepted")
        except ValueError:
            pass
        return r

    def normal():
        return all(
            c["state"] == "CHANNELD_NORMAL" for i in range(4) for c in rpc(i, "listpeerchannels")["channels"]
        )

    def opened(peers, partial=False):
        result = execute(
            kind="open",
            partial=partial,
            connect_seconds=9,
            window=120,
            legs=[dict(peer=ids[i], sat=500000) for i in peers],
        )
        assert result.get("txid")
        snap = Manager(base, primary, identity, set(), None).snapshot()
        assert snap.opening_costs[result["txid"]] == (result["fee"], result["funded_sat"] * 1000)
        e = earnings(primary, handle("view")["history"], ids[0], snap)
        assert e["opening"] == sum(v[0] for v in snap.opening_costs.values())
        assert e["capital"] == sum(v[1] for v in snap.opening_costs.values())
        assert handle("view")["safe"]
        if partial:
            token = handle("safety", enabled=False)["id"]
            assert handle("safety", enabled=False, id=token)["safe"] is False
            assert handle("view")["pending"]
            mine(1)
            wait(lambda: not handle("view")["pending"])
            v = handle("view")
            print("after one block", v["activating"], v["safe"], [c["state"] for c in v["channels"]])
            assert v["activating"] and not v["safe"]
            c = next(x for x in v["channels"] if x["state"] == "CHANNELD_AWAITING_LOCKIN")
            print("confirmed pending fee eligibility", c["fee_eligible"])
            assert execute(kind="fees", ids=[c["id"]], base=112, ppm=13)["status"] == "settled"
        else:
            mine(1)
            token = handle("safety", enabled=False)["id"]
            handle("safety", enabled=False, id=token)
            wait(lambda: not handle("view")["pending"])
            assert handle("view")["activating"] == 1
            r = execute(kind="shift", source=channels[ids[2]], dest=channels[ids[3]], sat=10000, maxfee=50000)
            assert r["status"] == "settled"
            print("independent rebalance during lock-in verified")
        assert handle("safety", enabled=True)["safe"] and handle("view")["pending"]
        mine()
        wait(normal)
        h = next(x for x in handle("view")["history"] if x["kind"] == "open")
        print("verified", h["status"], h["fee"], h["change"])
        tx = btc("getrawtransaction", result["txid"], 2)
        assert h["status"] == ("partial" if partial else "settled")
        assert h["done"] == len(peers) - int(partial) and h["funded_sat"] == h["done"] * 500000
        if partial:
            [d] = h["rejections"]
            assert d["minimum_sat"] == 999999 and d["peer"] == ids[3] and "below 999999sat" in d["reason"]
            assert any(ids[3] in d and "failed" in d for d in h["details"])
        assert round(tx["fee"] * 1e11) == h["fee"]

    if sys.argv[1:] == ["close"]:
        for size in (500000, 250000):
            rpc(0, "fundchannel", id=ids[1], amount=size)
            mine(8)
            wait(normal)
        v = handle("view")
        target, other = sorted(v["channels"], key=lambda c: c["capacity"])
        assert target["peer"] == other["peer"] == ids[1]
        print("close eligibility", target["close_block"])
        review = handle("review", args=dict(kind="close", id=target["id"]))
        result = handle("execute", id=review["id"], confirm="CLOSE")
        print(result)
        assert result["status"] == "pending"
        mine(2)
        time.sleep(2)
        v = handle("view")
        print(v["history"][0], [(c["state"], c["closure"]) for c in v["channels"]])
        assert v["history"][0]["status"] == "settled"
        assert v["history"][0]["proceeds"] + v["history"][0]["mining_fee"] == target["capacity"]
        assert any(c["id"] == other["id"] and c["usable"] for c in v["channels"])
        try:
            handle("execute", id=review["id"], confirm="CLOSE")
            raise AssertionError("duplicate accepted")
        except ValueError:
            pass
        print("PASS exact cooperative close, wallet credit and parallel channel")
        return

    if sys.argv[1:] == ["receive"]:
        rpc(1, "fundchannel", id=ids[0], amount=500000)
        mine(8)
        wait(normal)
        args = dict(id="a"*32, sat=1234, description="Lightning test")
        first = handle("receive", **args)
        assert first["status"] == "unpaid" and first == handle("receive", **args)
        assert [first] == handle("view")["invoices"]
        assert rpc(1, "pay", bolt11=first["bolt11"])["status"] == "complete"
        [paid] = handle("view")["invoices"]
        assert paid["received"] == 1234000 and paid["status"] == "paid" and not paid["bolt11"]
        print("PASS receive, repeated request, paid and hidden invoice")
        return

    if sys.argv[1:] == ["splice"]:
        rpc(0, "fundchannel", id=ids[1], amount=500000)
        mine(8)
        wait(normal)
        [c] = handle("view")["channels"]
        opening = c["mining_sat"]
        fees = 0
        for direction in ("in", "out"):
            before = c["capacity"]
            result = execute(kind="splice", direction=direction, id=c["id"], sat=50000)
            assert result["status"] == "pending" and result["txid"] and result["fee"] is None
            assert handle("view")["splicing"]
            wait(lambda: result["txid"] in btc("getrawmempool"))
            mine(8)
            wait(normal)
            wait(lambda: not handle("view")["pending"])
            v = handle("view")
            [c] = v["channels"]
            r = v["history"][0]
            assert r["status"] == "settled" and r["txid"] == result["txid"]
            tx = btc("getrawtransaction", r["txid"], 2)
            assert r["fee"] == round(tx["fee"] * 1e11)
            fees += r["fee"]
            assert c["capacity"] == before + (50000000 if direction == "in" else -50000000 - r["fee"])
            e = earnings(
                primary, v["history"], ids[0], Manager(base, primary, identity, set(), None).snapshot()
            )
            print(
                "verified splice", direction, c["capacity"], r["fee"], e["opening"], e["splice"], e["capital"]
            )
            assert e["opening"] == opening * 1000 and e["splice"] == fees and e["capital"] == 500000000
            assert c["mining_sat"] == opening and c["splice_paid"] == fees
        return

    rpc(3, "setconfig", config="min-capacity-sat", val="999999", transient=True)
    for peers in ([3], [3, 2]):
        result = execute(
            kind="open",
            partial=False,
            connect_seconds=9,
            window=120,
            legs=[dict(peer=ids[i], sat=500000) for i in peers],
        )
        assert result["status"] == "failed", result["message"]
        [d] = result["rejections"]
        assert d["peer"] == ids[3] and d["minimum_sat"] == 999999 and d["usable"]
        assert "funding 500000sat" in d["reason"]
        print("verified minimum", len(peers), d["minimum_sat"])
        for i in peers:
            rpc(0, "connect", id=ids[i], host="127.0.0.1", port=29001 + i)
    opened([1, 2, 3], True)
    rpc(3, "setconfig", config="min-capacity-sat", val="10000", transient=True)
    for i in [1, 2]:
        rpc(i, "fundchannel", id=ids[3], amount=2000000)
    rpc(3, "fundchannel", id=ids[0], amount=2000000)
    mine(8)
    wait(normal)
    snap = handle("view")
    channels = {c["peer"]: c["id"] for c in snap["channels"]}
    assert execute(kind="fees", ids=[channels[ids[1]]], base=111, ppm=12)["status"] == "settled"
    assert execute(kind="fees", ids=list(channels.values()), base=100, ppm=15)["status"] == "settled"

    def gossip():
        return (
            len(
                [
                    e
                    for e in primary("listchannels")["channels"]
                    if e["source"] in ids[1:3] and e["destination"] == ids[3] and e["active"]
                ]
            )
            == 2
        )

    wait(gossip, 240)
    args = dict(kind="shift", source=channels[ids[1]], dest=channels[ids[3]], sat=50000, auto=True)
    estimate = handle("estimate", args=args)
    assert estimate["maxfee"] == (estimate["fee"] * 125 + 99) // 100
    print("live estimate", estimate)
    r = execute(**args)
    assert r["fee"] == estimate["fee"] <= estimate["maxfee"]
    assert r["status"] == "settled"
    wait(lambda: all(not c.get("htlcs") for i in range(4) for c in rpc(i, "listpeerchannels")["channels"]))
    r = execute(kind="balance", low=25, high=75, target=50, maxfee=100000)
    assert r["done"] >= 1
    # Drain a public middle edge out of sight of the managed node.
    wait(lambda: all(not c.get("htlcs") for i in range(4) for c in rpc(i, "listpeerchannels")["channels"]))
    (mid,) = rpc(1, "listpeerchannels", id=ids[3])["channels"]
    drain = mid["spendable_msat"] - 50000000
    inv = rpc(3, "invoice", amount_msat=drain, label="drain", description="isolated failure test", cltv=18)
    rpc(
        1,
        "sendpay",
        payment_hash=inv["payment_hash"],
        payment_secret=inv["payment_secret"],
        bolt11=inv["bolt11"],
        route=[dict(id=ids[3], channel=mid["short_channel_id"], amount_msat=drain, delay=21, style="tlv")],
    )
    rpc(1, "waitsendpay", payment_hash=inv["payment_hash"], timeout=20)
    r = execute(kind="shift", source=channels[ids[1]], dest=channels[ids[3]], sat=100000, maxfee=50000)
    print("depleted", r["status"], r.get("moved"), r["fee"], r["details"])
    assert (
        r["status"] == "partial"
        and 0 < r["moved"] < 50000000
        and r["fee"] <= 50000
        and not handle("view")["pending"]
    )
    assert any("Failed route" in x for x in r["details"])
    wait(lambda: all(not c.get("htlcs") for i in range(4) for c in rpc(i, "listpeerchannels")["channels"]))
    # Add a more expensive but liquid alternative via the fourth node.
    rpc(1, "connect", id=ids[2], host="127.0.0.1", port=29003)
    rpc(1, "fundchannel", id=ids[2], amount=500000)
    mine(8)
    wait(normal)
    wait(
        lambda: any(
            x["source"] == ids[1] and x["destination"] == ids[2] and x["active"]
            for x in primary("listchannels")["channels"]
        )
    )
    r = execute(
        kind="shift",
        source=channels[ids[1]],
        dest=channels[ids[3]],
        sat=75000,
        maxfee=50000,
        memory=0,
        seconds=300,
    )
    print("alternate", r["details"])
    assert r["status"] == "settled" and r["moved"] == 75000000 and r["fee"] <= 50000
    assert any("Failed route" in x for x in r["details"]) and not handle("view")["pending"]
    opened([1])
    v = handle("view")
    e = earnings(primary, v["history"], ids[0], Manager(base, primary, identity, set(), None).snapshot())
    print("earnings", e)
    assert e["capital"] == 1500000000 and e["rebalance"] == sum(
        j["fee"] for j in v["history"] if j["kind"] in ("balance", "shift")
    )
    assert e["opening"] == sum(j["fee"] for j in v["history"] if j["kind"] == "open")
    print("verified", len(v["channels"]), "channels including duplicate counterparty")
    new = next(c for c in v["channels"] if c["peer"] == ids[1] and c["id"] != channels[ids[1]])
    before = sum(c["owned"] for c in v["channels"]) + sum(w["amount"] for w in v["wallet"])
    rpc(1, "close", id=new["id"])
    mine(2)

    def settled():
        state = handle("view")
        return any(c["id"] == new["id"] and c["closure"] == "settled" for c in state["channels"])

    wait(settled)
    v = handle("view")
    after = sum(c["owned"] for c in v["channels"] if not c["closure"]) + sum(w["amount"] for w in v["wallet"])
    e = earnings(primary, v["history"], ids[0], Manager(base, primary, identity, set(), None).snapshot())
    assert 0 < before - after == e["closing"] < new["owned"]
    print("PASS remote cooperative closure, principal counted once, fee msat", before - after)


try:
    run()
finally:
    for proc in reversed(procs):
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=25)
