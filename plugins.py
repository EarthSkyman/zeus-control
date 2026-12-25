"""Optional data-only dashboard extensions. No imports or RPC from packages."""
import base64
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile

import plugin_runner

KEY = """-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAEkYm86n41xH9TbHh44C8GNMDxLelrXwkDI37Y3Qxh9k=
-----END PUBLIC KEY-----
"""
SEED = '{"payload": "eyJwYWNrYWdlcyI6W3siYXBpIjoxLCJiYWNrZW5kcyI6WyJjbG4iLCJsbmQiXSwiZGVzY3JpcHRpb24iOiJDb3VudCBjaGFubmVscyBieSBsb2NhbCBiYWxhbmNlLiBJbmNsdWRlcyBvZmZsaW5lIGNoYW5uZWxzIHdpdGgga25vd24gY2FwYWNpdHkuIENoYW5naW5nIHRoaXMgYmFuZCBkb2VzIG5vdCBjaGFuZ2UgcmViYWxhbmNlIHNldHRpbmdzLiIsImlkIjoibGlxdWlkaXR5LWJhbmQiLCJtZXRyaWNzIjpbImJlbG93IiwiaW5zaWRlIiwiYWJvdmUiLCJsb2NhbF9wZXJjZW50Il0sIm5hbWUiOiJMaXF1aWRpdHkgbW9uaXRvciIsInNsb3QiOiJhdXRvbWF0aW9uIiwidGhyZXNob2xkIjoyNSwidmVyc2lvbiI6IjEuMC4wIn1dLCJzZXF1ZW5jZSI6Mn0=", "signature": "54d193b32f19852c3640c5e9555f8b9b3b8194c415daa24fd09a23f4c0674f718ffbb37a09df0671fb9815c9fd463f0a6d6a7a02c9ef2b69e1cc2398fdc94b0c"}'
SLOTS = ("automation", "autoFees", "statistics", "records", "treasury", "map")
METRICS = ("below", "inside", "above", "local_percent", "channels", "online", "peers")


def check(ok, message="Invalid plugin catalog."):
    if not ok:
        raise ValueError(message)


def version(p):
    return tuple(map(int, p["version"].split(".")))


def validate(p):
    check(isinstance(p, dict) and set(p) == {
        "id","name","version","api","backends","slot","description","threshold","metrics"})
    check(re.fullmatch("[a-z][a-z0-9-]{0,39}", p["id"]))
    check(re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,6}){2}", p["version"]))
    for field, limit in (("name", 64), ("description", 320)):
        check(isinstance(p[field], str) and 0 < len(p[field]) <= limit and p[field].isprintable())
    check(p["slot"] in SLOTS and type(p["api"]) is int and p["api"] > 0)
    check(type(p["threshold"]) is int and 1 <= p["threshold"] <= 49)
    for field, allowed in (("backends", ("cln","lnd")), ("metrics", METRICS)):
        values = p[field]
        check(isinstance(values, list) and values and len(set(values)) == len(values)
              and set(values) <= set(allowed))


def decode(raw):
    check(isinstance(raw, str) and len(raw) <= 24000)
    try:
        envelope = json.loads(raw)
        body = base64.b64decode(envelope["payload"], validate=True)
        signature = bytes.fromhex(envelope["signature"])
        check(len(signature) == 64)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"key").write_text(KEY)
            (root/"data").write_bytes(body)
            (root/"sig").write_bytes(signature)
            subprocess.run(["/usr/bin/openssl","pkeyutl","-verify","-rawin","-pubin",
                            "-inkey","key","-in","data","-sigfile","sig"], cwd=root,
                           capture_output=True, check=True, timeout=4)
        doc = json.loads(body)
        check(type(doc["sequence"]) is int and doc["sequence"] > 0)
        rows = doc["packages"]
        check(isinstance(rows,list) and len(rows) <= 24)
        for p in rows:
            validate(p)
        check(len({p["id"] for p in rows}) == len(rows))
        return doc
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError, RecursionError):
        raise ValueError("Invalid catalog or signature. Existing plugins are unchanged.") from None


def compatible(p, s):
    return p["api"] == 1 and ("lnd" if s.caps.get("lnd") else "cln") in p["backends"]


def calculate(s, threshold):
    rows = [c for c in s.channels.values() if c.get("capacity") and c.get("owned") is not None]
    low = sum(c["owned"]*100 < c["capacity"]*threshold for c in rows)
    high = sum(c["owned"]*100 > c["capacity"]*(100-threshold) for c in rows)
    return dict(below=low, above=high, inside=len(rows)-low-high, channels=len(rows),
                online=sum(bool(c.get("online")) for c in rows), peers=len({c["peer"] for c in rows}),
                local_percent=round(100*sum(c["owned"] for c in rows)/sum(c["capacity"] for c in rows),2)
                if rows else None)


def panels(db, s):
    try:
        row = db.execute("SELECT state FROM dashboard_plugins WHERE node=?", (s.owner,)).fetchone()
        items = json.loads(row[0])["installed"].values() if row else []
    except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return []
    result = []
    for item in items:
        try:
            p = item["package"]
            validate(p)
            if item["enabled"] and compatible(p,s):
                values = calculate(s,item["threshold"])
                result.append(dict(name=p["name"], slot=p["slot"], threshold=item["threshold"],
                                   values={k:values[k] for k in p["metrics"]}))
        except (ValueError, KeyError, TypeError, ArithmeticError):
            continue
    return result


def manage(db, s, r):
    check(r.get("node") == s.owner, "Node changed.")
    writing = r["action"] == "plugin_change"
    with db:
        if writing:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS dashboard_plugins(node TEXT PRIMARY KEY,state TEXT NOT NULL)")
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dashboard_plugins'").fetchone()
        row = exists and db.execute("SELECT state FROM dashboard_plugins WHERE node=?", (s.owner,)).fetchone()
        state = json.loads(row[0]) if row else dict(revision=0, installed={}, saved={}, catalog=decode(SEED))
        installed, saved = state["installed"], state["saved"]
        catalog = state["catalog"]
        available = {p["id"]:p for p in catalog["packages"]}
        if writing:
            check(r.get("confirm") is True and r.get("revision") == state["revision"],
                  "Confirm against the latest plugin list.")
            op, key = r.get("operation"), r.get("plugin")
            if op == "catalog":
                new = decode(r.get("catalog"))
                check(new["sequence"] > catalog["sequence"], "Catalog already current or newer.")
                for p in new["packages"]:
                    for old in (available.get(p["id"]), installed.get(p["id"],{}).get("package")):
                        check(not old or p == old or version(p)>version(old), "Plugin version conflict.")
                state["catalog"] = catalog = new
                available = {p["id"]:p for p in catalog["packages"]}
            elif op == "restore":
                backup = json.loads(r.get("backup") or "{}")
                check(isinstance(backup,dict) and backup.get("format") == 1
                      and isinstance(backup.get("plugins"),list), "Invalid plugin settings.")
                for record in backup["plugins"]:
                    check(isinstance(record,dict) and isinstance(record.get("id"),str))
                    name, n = record["id"], record.get("threshold")
                    p = available.get(name)
                    check(p and p["version"] == record.get("version") and compatible(p,s)
                          and type(n) is int and 1 <= n <= 49,
                          "Matching compatible versions are required. No settings restored.")
                    installed[name] = dict(package=p,enabled=False,threshold=n)
                    saved.pop(name,None)
            elif op in ("install","update"):
                p = available.get(key)
                check(p and compatible(p,s), "Incompatible or missing plugin.")
                if op == "install":
                    check(key not in installed, "Already installed.")
                    installed[key] = dict(package=p, enabled=False, threshold=saved.pop(key,p["threshold"]))
                else:
                    check(key in installed and version(p)>version(installed[key]["package"]), "No upgrade.")
                    installed[key].update(package=p, enabled=False)
            else:
                check(key in installed, "Plugin is not installed.")
                item = installed[key]
                if op == "remove":
                    if r.get("keep") is True:
                        saved[key] = item["threshold"]
                    del installed[key]
                elif op == "configure":
                    n = r.get("threshold")
                    check(type(n) is int and 1 <= n <= 49, "Choose 1–49%.")
                    item["threshold"] = n
                else:
                    check(op in ("enable","disable") and (op=="disable" or compatible(item["package"],s)),
                          "Unsupported operation or incompatible plugin.")
                    item["enabled"] = op=="enable"
            state["revision"] += 1
            db.execute("INSERT OR REPLACE INTO dashboard_plugins VALUES (?,?)", (s.owner,json.dumps(state)))
    result = []
    for key in sorted(set(installed)|set(available)):
        item = installed.get(key,{})
        p = item.get("package") or available[key]
        candidate = available.get(key)
        ok = compatible(p,s)
        update = candidate and compatible(candidate,s) and version(candidate)>version(p)
        result.append(dict(p, installed=bool(item), compatible=ok, enabled=bool(ok and item.get("enabled")),
                           threshold=item.get("threshold",saved.get(key,p["threshold"])),
                           update=candidate["version"] if update else None))
    backup = dict(format=1,plugins=[dict(id=p["id"],version=p["version"],threshold=p["threshold"],
                                          enabled=p["enabled"]) for p in result if p["installed"]])
    return dict(revision=state["revision"],sequence=state["catalog"]["sequence"],
                plugins=result,panels=panels(db,s),backup=backup,runner=plugin_runner.status())
