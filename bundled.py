"""Startup profiles for the optional plugins in the pinned XBT distribution."""
import hashlib
import json
import re
from pathlib import Path

from native import need

MARK = "# Zeus bundled plugins "
# Each field has a CLN option name, input kind or choices, and optional default.
UINT = 2**32-1
SAT = 2100000000000000
PROFILES = {
    "funder": ("Automatic channel funding", "Can spend wallet funds automatically on incoming channels. A matching percentage applies to the peer contribution for ordinary opens. New leases can require separate rates.", {
        "experimental-dual-fund": True,
        "funder-policy": ["fixed", "match", "available"],
        "funder-policy-mod": (0, SAT),
        "funder-lease-requests-only": True,
        "funder-min-their-funding": (10000, SAT),
        "funder-max-their-funding": (UINT, SAT),
        "funder-per-channel-min": (10000, SAT),
        "funder-per-channel-max": (UINT, SAT),
        "funder-reserve-tank": (0, SAT),
        "funder-fund-probability": (100, 100),
        "funder-fuzz-percent": (0, 100),
        "lease-fee-base-sat": (None, UINT),
        "lease-fee-basis": (None, 65535),
        "lease-funding-weight": (None, 65535),
        "channel-fee-max-base-msat": (None, UINT),
        "channel-fee-max-proportional-thousandths": (None, 65535),
    }),
    "offers": ("BOLT 12 offers", "Invoice requests may connect directly to other nodes.", {"fetchinvoice-noconnect":False}),
    "keysend": ("Keysend", "Accept unsolicited payments without invoices.", {}),
    "cln-currencyrate": ("Currency rates", "Rate requests can disclose activity to external servers.", {
        "currencyrate-add-source":"lines", "currencyrate-disable-source":"lines"}),
    "cln-grpc": ("gRPC", "Exposes a network API with access to the node. Check listener and certificate security.", {
        "grpc-host":"text","grpc-port":(9736,65535),"grpc-msg-buffer-size":(1024,UINT)}),
    "clnrest": ("REST API", "Exposes node RPCs over HTTP. Check authentication, CORS and TLS.", {
        "clnrest-host":"text","clnrest-port":(None,65535),"clnrest-protocol":["https","http"],
        "clnrest-certs":"text","clnrest-cors-origins":"lines","clnrest-csp":"text","clnrest-swagger-root":"text"}),
    "commando": ("Commando", "Allows remote RPCs over Lightning with runes.", {}),
    "recklessrpc": ("Reckless RPC", "Can install or remove plugins. The required external tools may be absent from the service sandbox.", {}),
    "wss-proxy": ("WebSocket proxy", "Opens a listener. Requires a valid bind address and TLS certificate directory.", {
        "wss-bind-addr":"text","wss-certs":"text"}),
    "cln-lsps-client": ("LSPS client", "Enables experimental liquidity requests.", {}),
    "cln-lsps-service": ("LSPS2 service", "Provides liquidity to peers and can commit funds. Preserve the promise secret.", {
        "experimental-lsps2-promise-secret":"password"}),
    "exposesecret": ("Wallet recovery RPC", "Enables an RPC that can reveal the wallet seed. Anyone with sufficient RPC access and this passphrase can take the funds.", {
        "exposesecret-passphrase":"password"}),
}
FLAGS = {"cln-lsps-service":"experimental-lsps2-service","cln-lsps-client":"experimental-lsps-client"}
OWNERS = {k:name for name, (_, _, fields) in PROFILES.items() for k in fields if k!="experimental-dual-fund"}
OWNERS.update({v:k for k,v in FLAGS.items()})
SECRETS = {k for k,name in OWNERS.items() if PROFILES[name][2].get(k)=="password"}
OPTIONAL = {"wss-proxy", *FLAGS.keys()} - {"cln-lsps-service"}


def default(spec):
    return spec[0] if isinstance(spec,(tuple,list)) else spec if type(spec) is bool else ""


def validate(name, fields, previous):
    specs=PROFILES[name][2]
    need(type(fields) is dict and fields.keys()==specs.keys(), "Review every plugin field.")
    out={}
    for k,spec in specs.items():
        v=fields[k]
        error="Invalid "+k
        if isinstance(spec,tuple):
            need((v is None and spec[0] is None) or (type(v) is int and 0<=v<=spec[1]),error)
            if k in ("grpc-port","clnrest-port","grpc-msg-buffer-size"):
                need(v,error)
        elif isinstance(spec,list):
            need(v in spec,error)
        elif type(spec) is bool:
            need(type(v) is bool,error)
        else:
            need(type(v) is str and len(v)<=4096,error)
            if spec=="password" and not v:
                v=previous.get(k,"")
            for line in v.split("\n") if spec=="lines" else [v]:
                need(line.isprintable() and line==line.strip() and (line or not v),error)
            if k=="experimental-lsps2-promise-secret":
                need(re.fullmatch("[a-fA-F0-9]{64}",v),error)
            if k in ("exposesecret-passphrase","wss-bind-addr"):
                need(v,error)
        out[k]=v
    if name=="funder":
        policy=out["funder-policy"]
        need(out["funder-policy-mod"] <= {"fixed":SAT,"available":100,"match":200}[policy],
             "Match accepts 0–200%. Available accepts 0–100%.")
        for low,high in (("min-their-funding","max-their-funding"),("per-channel-min","per-channel-max")):
            need(out["funder-"+low]<=out["funder-"+high],"Minimum exceeds maximum.")
    return out


def render(profiles, stamp):
    lines=[MARK+stamp]
    managed = json.loads(stamp).get("managed", PROFILES)
    for name in sorted(managed):
        need(name in PROFILES, "Unexpected plugin name.")
        if name not in profiles:
            if name not in OPTIONAL or "managed" in json.loads(stamp):
                lines.append("disable-plugin="+name)
            continue
        if name in FLAGS:
            lines.append(FLAGS[name])
        for k,v in profiles[name].items():
            if k=="experimental-dual-fund" or v is None or v=="":
                continue
            if k=="fetchinvoice-noconnect":
                if v:
                    lines.append(k)
                continue
            for part in (str(v).lower() if type(v) is bool else str(v)).split("\n"):
                lines.append(k+"="+part)
    return "\n".join(lines)+"\n"


def parse(block):
    header,*lines=block.splitlines()
    stamp=header[len(MARK):]
    disabled={s.split("=",1)[1] for s in lines if s.startswith("disable-plugin=")}
    enabled=set(PROFILES)-disabled-OPTIONAL
    if FLAGS["cln-lsps-client"] in lines:
        enabled.add("cln-lsps-client")
    if any(s.startswith("wss-bind-addr=") for s in lines):
        enabled.add("wss-proxy")
    if "managed" in json.loads(stamp):
        enabled &= set(json.loads(stamp)["managed"])
    profiles={}
    for name in enabled:
        fields={}
        for k,spec in PROFILES[name][2].items():
            vals=[s[len(k)+1:] for s in lines if s.startswith(k+"=")]
            if not vals:
                fields[k]=True if k in lines else default(spec)
            elif isinstance(spec,tuple) or type(spec) is bool:
                fields[k]=json.loads(vals[0])
            else:
                fields[k]="\n".join(vals)
        profiles[name]=validate(name,fields,{})
    need(render(profiles,stamp)==block,"Unexpected plugin configuration.")
    return profiles,stamp


def fingerprint(text):
    return hashlib.sha256(text.encode()).hexdigest()


def instance(pid):
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()+"-"+str(pid)+"-"+Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[1].split()[19]


def public(fields):
    return {k:("Stored" if v else "") if k in SECRETS else v for k,v in fields.items()}


def profiles_view(profiles, active, installed, dual, pending):
    rows=[]
    for name,(title,warning,specs) in PROFILES.items():
        values={k:default(spec) for k,spec in specs.items()}
        values.update(profiles.get(name,{}))
        if name=="funder" and name in profiles:
            values["experimental-dual-fund"]=dual
        rows.append(dict(name=name,title=title,warning=warning,fields=specs,values=public(values),
                         enabled=name in profiles,available=name in installed,active=name in active,
                         pending=name in pending,flag=FLAGS.get(name)))
    return rows
