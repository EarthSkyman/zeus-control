"""Single-operator v1 API. Only the authenticated dashboard manages credentials."""
from contextlib import closing
from hashlib import sha256
import json
import os
import re
import secrets
import sqlite3
import time

PREFIX = "/api/v1/"
STR = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}
OBJ = {"type": "object"}
NODE = dict(STR, description="Local node public key returned by view.node")
ID = dict(STR, description="Identifier from the preceding response")
REV = dict(INT, description="Current saved revision. Refresh before changing settings.")
CONFIRM = dict(BOOL, description="Set true only after explicit operator approval.")
SAT = dict(INT, description="Whole satoshis")
MSAT = dict(INT, description="Millisatoshis")
PPM = dict(INT, description="Parts per million")


def enum(*choices):
    return {"type": "string", "enum": list(choices)}


def array(item):
    return {"type": "array", "items": item}


def obj(fields, required=""):
    schema = dict(type="object", properties=fields, additionalProperties=False)
    if required:
        schema["required"] = required.split()
    return schema


def catalog():
    """Only listed operations can be dispatched. Never forward a client-supplied action."""
    commands = {}

    def add(name, doc, required="", /, *, read=False, route=None, **fields):
        commands[name] = (doc, obj(fields, required), read, route or (name, None))

    add("view", "Read node identity, balances, channels, peers, settings, job history, operation_issues with recovery steps and automation state.",
        read=True, earnings_since=INT, liveTraffic=BOOL)
    add("progress", "Check an existing job without submitting it again.", "id", read=True, id=ID)
    add("network_map", "Read the live graph or an archived Unix timestamp. Use known for conditional refresh.",
        "node", read=True, node=NODE, at=INT, known=INT)
    add("map_settings", "Save graph sampling minutes and offline threshold in cycles.",
        "node minutes threshold", node=NODE, minutes=INT, threshold=INT, at=INT, known=INT)
    add("transaction_history", "Read retained history after data exclusions. Pages start at one. Reuse until across pages.",
        "node kind", read=True, node=NODE, kind=enum("forward","rebalance","failures","failed_rebalance",
        "prices","network","balances","forecasts","maps"), page=INT, days=INT, until=INT, channel=STR,
        hours=INT, payment=SAT, sort=STR, desc=BOOL, aliases=OBJ, replay=array(INT))
    add("save_data_exclusions", "Replace excluded peer public keys using transaction_history.exclusions.revision.",
        "node revision peers", node=NODE, revision=REV, peers=array(STR))
    add("market_statistics", "Read market pricing, activity and fee series. Days must be 1, 7, 30, 90 or 180.",
        "node days mode", read=True, node=NODE, days=INT, mode=enum("all","manual","simple","advanced"), channel=STR)
    add("rebalance_logs", "Read rebalance attempts or aggregate statistics. Day boundaries are Unix seconds.",
        "outcome", read=True, outcome=enum("settled","failed","unresolved","statistics"), page=INT,
        period=enum("week","day","24h"), start=INT, end=INT)
    add("plugin_list", "List dashboard plugins, worker isolation status, compatibility, settings and live read-only results.", "node", read=True, node=NODE)
    add("plugin_change", "Manage optional dashboard plugins after approval. Catalog takes signed JSON text. Install and update leave plugins disabled.",
        "node revision operation confirm", node=NODE, revision=REV, confirm=CONFIRM,
        backup=STR, operation=enum("catalog","restore","install","update","enable","disable","configure","remove"),
        plugin=STR, threshold=INT, keep=BOOL, catalog=STR)
    add("bolt12_list", "Check BOLT12 availability and list reusable offers, active lno1 codes and retained paid invoices in msat.",
        "node", read=True, node=NODE)
    add("bolt12_create", "Create a reusable public CLN BOLT12 offer. Omit sat for payer choice. Use bolt12_list for codes and receipts.",
        "node description", node=NODE, description=STR, sat=SAT)
    add("bolt12_disable", "Disable a Zeus offer by id after confirmation.",
        "node id confirm", node=NODE, id=ID, confirm=CONFIRM)
    add("receive", "Create a Lightning invoice. Use a fresh 32-character lowercase hex id per invoice.",
        "id sat", id=STR, sat=SAT, description=STR)
    add("connect", "Connect to an available peer.", "peer", peer=STR)
    add("reconnect", "Reconnect a channel peer.", "peer channel", peer=STR, channel=STR)
    add("safety", "Change Safe Mode. Disabling requires a second call with the returned id and operator consent.",
        "enabled", enabled=BOOL, id=ID)

    routing = dict(adaptive=BOOL, auto=BOOL, maxfee=MSAT, margin=INT, auto_time=BOOL, seconds=INT,
                   channel_limit={"type":["integer","null"]}, max_ppm={"type":["integer","null"]},
                   verify_seconds=INT, rounds=INT, memory=INT, minimum=SAT, priority=enum("reliable","cheapest"),
                   exclude_failed=BOOL, retry_pct=INT, auto_target=BOOL, low=INT, high=INT, target=INT,
                   source=STR, dest=STR, sat=SAT, ids=array(STR))
    operations = dict(routing, id=STR, force=BOOL, base=MSAT, ppm=PPM, direction=enum("in","out"),
                      override_hold=BOOL, mitigation=obj(dict(minimum=INT,proven_only=BOOL),"minimum proven_only"),
                      fallback=BOOL, partial=BOOL, override_minimum=BOOL,
                      connect_seconds=INT, window=INT, legs=array(obj(dict(peer=STR,sat=SAT),"peer sat")))
    add("estimate", "Estimate a shift or balance without paying. Set adaptive true, auto or maxfee, auto_time or seconds.",
        "args", read=True, args=obj(dict(routing,excludedPeers=array(STR),kind=enum("shift","balance")),"kind"))
    add("review", "Prepare a single-use plan. Inspect plan before execute. Open takes legs. Close takes id. "
        "Splice takes id or ids, direction and sat. Fees takes ids, base and ppm. Shift takes source, dest and sat. "
        "Balance takes low, high and target or auto_target. For both circular payments use adaptive true and auto or maxfee.",
        "args", args=obj(dict(operations,kind=enum("open","close","splice","fees","shift","balance")),"kind"), economic=OBJ)
    add("execute", "Execute one approved review within 180 seconds. Supply only id except for close (confirm CLOSE or FORCE CLOSE plus space and scid) "
        "and grouped splice (echo groups and approvals). Never retry automatically. Check progress on timeout.",
        "id", id=ID, confirm=STR, groups=array(INT), skip_verified=BOOL, fallback=BOOL, extra_fees=BOOL)
    add("cancel_groups", "Cancel remaining splice groups.", "id", id=ID)

    fees = dict(target={"type":"number","minimum":0,"maximum":100}, floor=PPM, ceiling=PPM, low=MSAT,
                high=MSAT, intervalHours=INT, windowHours=INT, limitSpeed=BOOL, stepPercent=INT,
                baseStep=MSAT, ppmStep=PPM, compensate=BOOL)
    add("fee_preview", "Read saved profile and preview eligible channels with optional overrides.",
        "node", read=True, node=NODE, **fees)
    add("fee_save", "Save a complete Simple Fees policy. Confirm changes to active automation.",
        "node revision "+" ".join(fees), node=NODE, revision=REV, confirm=CONFIRM, **fees)
    add("fee_enable", "Enable Simple Fees on all eligible channels under saved terms and turn off Advanced Fees.",
        "node revision confirm all_eligible", node=NODE, revision=REV, confirm=CONFIRM, all_eligible=BOOL, **fees)
    add("fee_disable", "Pause automatic fees and cancel any active batch.", "node", node=NODE)
    add("fee_exclude", "Change one peer or channel exclusion.", "node revision scope key exclude",
        node=NODE, revision=REV, scope=enum("channels","peers"), key=STR, exclude=BOOL)
    add("fee_size", "Add or remove a benchmark payment size.", "node sat", node=NODE, sat=SAT, remove=BOOL)
    add("fee_batch", "Queue saved fees using the ticket and reviewed time of a fresh preview.",
        "node revision ticket reviewed confirm", node=NODE, revision=REV, ticket=STR, reviewed=INT, confirm=CONFIRM)
    add("fee_batch_status", "Read current fee batch progress.", "node", read=True, node=NODE)
    add("fee_cancel", "Cancel remaining fee batch updates.", "node id", node=NODE, id=ID)
    add("fee_force", "Apply one approved quote. Terms are base, ppm, nextBase, nextPpm.",
        "node revision channel terms confirm", node=NODE, revision=REV, channel=STR, terms=array(INT), confirm=CONFIRM)

    profile = {k:BOOL for k in "enabled sequential autoTarget auto capChannel capRate excludeFailed autoTime".split()}
    profile.update({k:INT for k in ("interval low high target max margin channelLimit maxPpm verifySeconds "
                                   "retryPct seconds rounds minimum memory").split()})
    profile["priority"] = enum("reliable","cheapest")
    add("save_rebalance_profile", "Save Simple Rebalance. Interval in minutes. Enabling requires payment authorization.",
        "node revision profile", node=NODE, revision=REV, profile=obj(dict(profile, excludedPeers=array(STR)), " ".join(profile)), authorize_payments=CONFIRM)
    add("stop_rebalance", "Disable scheduled Simple Rebalance.", "node", node=NODE)
    add("force_rebalance", "Queue one paid run under saved limits.", "node revision confirm",
        node=NODE, revision=REV, confirm=CONFIRM)
    add("cancel_rebalance", "Cancel a queued one-time run before it starts.", "node revision", node=NODE, revision=REV, confirm=BOOL)
    add("economic_status", "Read advanced rebalance settings and forecast.", "node", read=True, node=NODE)
    add("economic_lab", "Evaluate economic scenarios.", "options", read=True, options=dict(OBJ,description="Complete economic_status.options."), node=NODE, revision=REV, mode=STR)
    add("economic_simulate", "Record an advanced simulation.", "node revision", node=NODE, revision=REV)
    add("economic_save", "Save advanced rebalance options and mode.", "node revision options mode",
        node=NODE, revision=REV, options=OBJ, mode=enum("off","simulation","automatic"), authorize_payments=CONFIRM)
    add("stop_advanced", "Stop advanced scheduling.", "node", node=NODE)

    for op, doc in {
        "status":"Read library, formula defaults and revision.", "preview":"Check formula and return proposed actions.",
        "replay":"Evaluate a strategy against retained channel history.", "pause":"Pause custom execution.",
        "save":"Save a strategy.", "delete":"Remove a saved strategy.", "enable":"Authorize recurring execution.",
        "run":"Authorize a single run."}.items():
        fields = dict(node=NODE, kind=enum("fees","rebalance"))
        if op not in ("status","pause"):
            fields.update(config=dict(OBJ,description="Complete config based on strategy_status.defaults."))
        if op=="replay":
            fields.update(days=INT, channel=STR)
        if op in ("save","delete","enable","run"):
            fields.update(revision=REV)
        if op in ("enable","run"):
            fields.update(confirm=CONFIRM, at=INT, token=STR)
        add("strategy_"+op, doc, " ".join(fields), read=op in ("status","preview","replay"), route=("strategy",op), **fields)
    approval = dict(id=ID, confirm=STR)
    add("setting", "Review a supported setting, then resubmit with returned id and ENABLE if risky.", "key",
        key=STR, value={}, reset=BOOL, **approval)
    add("plugin", "Review a bundled plugin change, then resubmit with returned id and ENABLE if risky.", "name enabled",
        name=STR, enabled=BOOL, fields=OBJ, **approval)
    add("restart", "Review a node restart. Inspect changes and channel_warnings for interrupted payments and close risks. Resubmit only after approval with id and RESTART.", **approval)
    system = dict(status="Read update and backup availability.", check="Check the release feed.",
                  review="Review an update and return warnings and digest.",
                  pause="Pause schedules before an update.", install="Start an approved update.",
                  verifyBackup="Check the configured backup.", createBackup="Create an approved backup.")
    for op, doc in system.items():
        fields = {}
        if op in ("review","pause","install"):
            fields.update(version=STR)
        if op in ("pause","install"):
            fields.update(digest=STR, confirm=CONFIRM, acceptRisk=BOOL)
        if op=="createBackup":
            fields.update(confirm=CONFIRM)
        add("system_"+op, doc+" Requires host support.",
            " ".join(k for k in fields if k!="acceptRisk"), read=op=="status", route=("system",op), **fields)
    return commands


COMMANDS = catalog()


def openapi(mode):
    paths = {}
    for name,(doc,schema,read,_) in COMMANDS.items():
        if mode=="read" and not read:
            continue
        output = array(OBJ) if name=="economic_lab" else OBJ
        post = dict(operationId=name, summary=doc, **{"x-read-only":read},
                    requestBody={"required":True, "content":{"application/json":{"schema":schema}}},
                    responses={"200":{"description":"Zeus operation result","content":{"application/json":{
                        "schema":output}}},
                        "default":{"description":"Rejected or unavailable","content":{"application/json":{
                            "schema":obj({"error":STR},"error")}}}})
        paths[PREFIX+name] = {"post":post}
    return dict(openapi="3.1.0", info=dict(title="Zeus Control", version="1.4.0"),
                components={"securitySchemes":{"apiKey":{"type":"http","scheme":"bearer"}}},
                security=[{"apiKey":[]}], paths=paths)


def key_file(home):
    return home / "operator-keys.sqlite"


def manage(home, node, request):
    """Dashboard session only. Store a verifier of a random 256-bit bearer, never its plaintext."""
    op = request.get("operation")
    if op == "schema":
        return openapi("full")
    path = key_file(home)
    if op == "list" and not path.exists():
        return {"keys":[]}
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS keys(
            node TEXT, id TEXT PRIMARY KEY, label TEXT, mode TEXT, created INTEGER, verifier TEXT UNIQUE)""")
        db.execute("BEGIN IMMEDIATE")
        if op == "list":
            rows = db.execute("SELECT id,label,mode,created FROM keys WHERE node=? ORDER BY created DESC", (node,))
            return {"keys":[dict(id=i,label=l,mode=m,created=t) for i,l,m,t in rows]}
        if op == "revoke":
            if db.execute("DELETE FROM keys WHERE node=? AND id=?", (node,request.get("id"))).rowcount != 1:
                raise ValueError("Key already removed or unknown.")
            return {"revoked":True}
        label, mode = request.get("label"), request.get("mode")
        if (op!="create" or mode not in ("read","full") or not isinstance(label,str)
                or not label.strip() or len(label)>60 or not label.isprintable()
                or (mode=="full" and request.get("confirm") is not True)):
            raise ValueError("Check the key name, access and confirmation.")
        if db.execute("SELECT count(*) FROM keys WHERE node=?", (node,)).fetchone()[0]>=64:
            raise ValueError("Revoke an unused key first.")
        token = "zc1_" + secrets.token_urlsafe(32)
        key_id = secrets.token_hex(8)
        db.execute("INSERT INTO keys VALUES(?,?,?,?,?,?)",
                   (node,key_id,label.strip(),mode,int(time.time()),sha256(token.encode()).hexdigest()))
        return {"id":key_id, "token":token}


def mode_for(home, node, token):
    path = key_file(home)
    if not isinstance(token,str) or not re.fullmatch(r"zc1_[A-Za-z0-9_-]{43}",token) or not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        row = db.execute("SELECT mode FROM keys WHERE node=? AND verifier=?",
                         (node,sha256(token.encode()).hexdigest())).fetchone()
        return row[0] if row and row[0] in ("read","full") else None


def validate(value, schema):
    """Validate the transport shape. Native business rules remain in the manager."""
    kind = schema.get("type")
    actual = {bool:"boolean",int:"integer",float:"number",str:"string",list:"array",
              dict:"object",type(None):"null"}.get(type(value))
    if kind=="number" and actual=="integer":
        actual="number"
    if kind and actual not in (kind if isinstance(kind,list) else [kind]):
        raise ValueError("Invalid parameter type.")
    if "minimum" in schema and not schema["minimum"] <= value <= schema["maximum"]:
        raise ValueError("Parameter out of range.")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError("Invalid parameter choice.")
    if kind=="object" and "properties" in schema:
        fields = schema["properties"]
        if value.keys()-fields.keys() or set(schema.get("required",()))-value.keys():
            raise ValueError("Unknown or missing parameters. Check the operation schema.")
        for k,v in value.items():
            validate(v,fields[k])
    if kind=="array":
        for v in value:
            validate(v,schema["items"])


def dispatch(home, node, request, invoke):
    if request.get("action")=="api_keys":
        return manage(home,node,request)
    if "_v1" not in request:
        return invoke(request,False)
    mode = mode_for(home,node,request.get("credential"))
    if not mode:
        return {"apiStatus":401,"error":"Invalid or revoked API key."}
    name = request["_v1"]
    if name=="openapi.json":
        return openapi(mode)
    if name not in COMMANDS:
        return {"apiStatus":404,"error":"Unknown operation."}
    _,schema,read,(action,operation) = COMMANDS[name]
    if not read and mode!="full":
        return {"apiStatus":403,"error":"Full control required."}
    args = request["params"]
    validate(args,schema)
    command = dict(args,action=action)
    if operation:
        command["operation"]=operation
    return invoke(command,read)


def endpoint(handler):
    """Called before browser auth, only for /api/v1/. No cookie, session or Origin fallback."""
    def send(code, **body):
        handler.send(json.dumps(body,allow_nan=False).encode(), "application/json", code)

    headers = handler.headers
    if (handler.server.host != headers.get("Host") or not handler.server.host.startswith("127.0.0.1:")
            or len(headers.get_all("Host", []))!=1 or "Origin" in headers or "Transfer-Encoding" in headers):
        return send(403,error="Local API clients only.")
    auth = headers.get_all("Authorization",[])
    if len(auth)!=1 or not re.fullmatch(r"Bearer zc1_[A-Za-z0-9_-]{43}",auth[0]):
        return send(401,error="API key required.")
    name = handler.path[len(PREFIX):]
    name = {"donation_create":"bolt12_create", "donation_disable":"bolt12_disable"}.get(name,name)
    try:
        if handler.command=="GET" and name=="openapi.json":
            params = {}
        elif handler.command=="POST" and name in COMMANDS:
            if headers.get_content_type()!="application/json" or len(headers.get_all("Content-Length",[]))!=1:
                return send(400,error="Expected a length-delimited JSON object.")
            size = int(headers["Content-Length"])
            if not 0<size<=64000:
                return send(413,error="Expected 1 to 64000 bytes.")
            raw = handler.rfile.read(size)
            if len(raw)!=size:
                raise ValueError
            params = json.loads(raw.decode("utf8"))
            if not isinstance(params,dict):
                raise ValueError
        else:
            return send(404,error="Unknown API path or method.")
        wire = json.dumps(dict(_v1=name,credential=auth[0][7:],params=params),
                          ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()
        if len(wire)>65535:
            return send(413,error="Request too large.")
    except (ValueError,RecursionError):
        return send(400,error="Invalid JSON request.")
    try:
        result = json.loads(handler.server.invoke(wire))
        if isinstance(result,dict) and "error" in result:
            return send(result.get("apiStatus",400),error=result["error"])
        handler.send(json.dumps(result,allow_nan=False).encode(),"application/json")
    except (ValueError,TypeError,RecursionError,OSError,sqlite3.Error):
        send(502,error="Result unavailable. Check progress before any new request.")
