"""Network-disabled guest only. Drive the actual signed migration over loopback."""
import json
from pathlib import Path
import signal
import sqlite3
import subprocess
import urllib.request


def pending(owner, client, server):
    import lnd
    h = "f"*64
    j = dict(id="one", node=owner, status="pending", phase="submitted", started=1, created=1)
    if client:
        src = client.raw[0]
        src["pending_splice"] = dict(txid=h,initiator="INITIATOR_LOCAL",state="confirmed",
                                     confirmations=1,local_delta_sat="5000")
        plan = dict(ids=[lnd.cid(src)],peer=src["remote_pubkey"],output=src["channel_point"],
                    sat=5000,direction="in")
        return dict(j,kind="splice",plan=plan,txid=h,method="splicein")
    peer = "03"+"b"*64
    channels = [dict(channel_id=k,peer_id=p,short_channel_id=k+"1",funding_txid="1"*64,
                     funding_outnum=n,state="CHANNELD_NORMAL",total_msat=100000000,to_us_msat=50000000)
                for n,(k,p) in enumerate([("x",peer),("y","03"+"c"*64)])]
    channels[0]["htlcs"] = [dict(expiry=980100,payment_hash=h,direction="out",
                                  state="SENT_ADD_COMMIT",amount_msat=1001)]
    server.migration_evidence = dict(
        listpeerchannels=dict(channels=channels),
        listtransactions=dict(transactions=[dict(hash="1"*64,blockheight=970000,inputs=[],outputs=[])]),
        listinvoices=dict(invoices=[dict(payment_hash=h,status="expired",amount_msat=1000)]),
        listsendpays=dict(payments=[dict(created_at=123,payment_hash=h,status="pending",destination=owner,
                                         amount_msat=1000,amount_sent_msat=1001)]))
    attempt = dict(cycle=1,pair=0,result="prepared",source="x",dest="y",label="fixture",hash=h,
                   amount=1000,fee=1,route=[dict(id=peer,channel="x1"),dict(id=owner,channel="y1")])
    return dict(j,kind="balance",method="sendpay",label="fixture",current=0,hash=h,attempts=[attempt])


def force_close(owner, client, server):
    import lnd
    j = pending(owner, None, server)
    txid = "d"*64
    if client:
        src = client.raw.pop(0)
        dst = client.raw[0]
        row = dict(channel=dict(channel_point=src["channel_point"],remote_node_pub=src["remote_pubkey"]),
                   commitments=dict(local_txid=txid), closing_txid=txid, close_height=0)
        hops = [dict(chan_id=src["chan_id"],pub_key=src["remote_pubkey"]),
                dict(chan_id=dst["chan_id"],pub_key=owner)]
        j["attempts"][0].update(source=lnd.cid(src), dest=lnd.cid(dst),
            route=[dict(id=x["pub_key"],channel=lnd.scid(x["chan_id"])) for x in hops])
        original = client.call
        def call(path):
            if path == "/v1/channels/pending":
                return dict(waiting_close_channels=[row])
            if path.startswith("/v1/invoices?"):
                return dict(invoices=[dict(memo="fixture",creation_date="1",expiry="60",state="CANCELED",
                    r_hash=lnd.enc(bytes.fromhex(j["hash"])),value_msat="1000",payment_request="",payment_addr="")])
            if path.startswith("/v1/payments?"):
                route = dict(hops=hops,total_amt_msat="1001")
                return dict(payments=[dict(payment_hash=j["hash"],status="IN_FLIGHT",value_msat="1000",
                    fee_msat="1",creation_time_ns="1",htlcs=[dict(status="IN_FLIGHT",route=route)])])
            return original(path)
        client.call = call
    else:
        evidence = server.migration_evidence
        evidence["listpeerchannels"]["channels"][0].update(
            state="AWAITING_UNILATERAL",scratch_txid=txid,lost_state=False)
        evidence["listtransactions"]["transactions"].append(
            dict(hash=txid,blockheight=0,inputs=[dict(txid="1"*64,index=0)],outputs=[]))
    return j


def exercise(home,new,client,server):
    owner = json.loads((home/"config.json").read_text())["node"]
    with sqlite3.connect(home/"control.sqlite") as db:
        db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY,body TEXT NOT NULL)")
        db.execute("INSERT INTO jobs VALUES ('one',?)",(json.dumps(dict(
            id="one", node=owner, status="pending", kind="open", phase="dispatching")),))
        db.execute("CREATE TABLE economic_settings(node TEXT PRIMARY KEY,rev INTEGER,enabled INTEGER,options TEXT,due INTEGER)")
        db.execute("INSERT INTO economic_settings VALUES (?,1,1,'{}',100)",(owner,))
    proc = subprocess.Popen(["sh","/tmp/migrate-beta6.2.sh","--port","0","--no-browser"],
                            text=True,stdout=subprocess.PIPE,start_new_session=True)
    try:
        assert "Verified" in proc.stdout.readline()
        base, token = proc.stdout.readline().strip().split("/#")
        def post(action, **kw):
            data=json.dumps(dict(action=action,version=new,**kw)).encode()
            req=urllib.request.Request(base+"/api",data,headers={
                "Content-Type":"application/json","Authorization":"Bearer "+token,"Origin":base})
            with urllib.request.urlopen(req,timeout=60) as response:
                return json.load(response)
        assert post("status")["migration"]
        r=post("review")
        assert r["blocks"] and r["schedules"]
        assert "error" in post("update",confirm=True,digest=r["digest"],acceptRisk=True)
        assert not post("pause",node=owner,confirm=True)["schedules"]
        with db:
            body = json.dumps(pending(owner,client,server))
            db.execute("UPDATE jobs SET body=?", (body,))
        r=post("review")
        assert not r["blocks"] and not r["schedules"] and len(r["warnings"])==1, r
        assert "error" in post("update",confirm=True,digest=r["digest"])
        with db:
            body = json.dumps(force_close(owner,client,server))
            db.execute("UPDATE jobs SET body=?", (body,))
        assert "error" in post("update",confirm=True,digest=r["digest"],acceptRisk=True)
        r=post("review")
        assert not r["blocks"] and "mempool" in r["warnings"][0], r
        assert "error" in post("update",confirm=True,digest=r["digest"])
        response=post("update",confirm=True,digest=r["digest"],acceptRisk=True)
        assert response.get("installed")==new, response.get("error")
        assert db.execute("SELECT body FROM jobs").fetchone()==(body,)
    finally:
        import os
        os.killpg(proc.pid,signal.SIGTERM)
        proc.wait(timeout=5)
        db.close()
