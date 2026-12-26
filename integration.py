"""Automatic local configuration integration for a verified native CLN process."""
import json
import os
from pathlib import Path
import stat

import bundled
from native import need
from settings import persist


def owned(path, directory=False):
    st = path.lstat()
    return (st.st_uid == os.getuid() and not st.st_mode & 0o022 and
            (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1))


def target(path, scope, network, configs):
    """Only integrate into the same local operator's native CLN config."""
    if scope[1] != os.getuid() or not (Path("/proc")/str(scope[0])/"root").samefile("/"):
        return None
    explicit = configs.get("conf", {}).get("value_str")
    base = configs.get("lightning-dir", {}).get("value_str")
    if explicit:
        dest = Path(explicit)
    elif base and Path(base).is_absolute() and (Path(base)/network).resolve() == path.parent:
        dest = path.parent/"config"
    else:
        return None
    if not dest.is_absolute() or dest.resolve() != dest or not owned(dest.parent, True):
        return None
    if dest.is_symlink() or (dest.exists() and not owned(dest)):
        return None
    return dest if os.access(dest.parent,os.W_OK) else None


def initial():
    # An empty overlay preserves CLN's plugin defaults. It never writes exclusions
    # until the user explicitly disables a plugin.
    return bundled.render({},json.dumps(dict(instance="",active=[],enabled=[],changed=[],managed=[])))


def attach(dest, options):
    need(owned(dest.parent, True) and owned(options) and options != dest, "Unsafe include location.")
    need(str(options).isprintable(), "Invalid include path.")
    line = "include "+str(options)
    exists = dest.exists()
    need(not dest.is_symlink() and (not exists or owned(dest)), "Unsafe CLN configuration.")
    original = dest.read_bytes() if exists else b""
    lines = original.decode().splitlines()
    if line in lines:
        need(lines.count(line)==1,"Duplicate Zeus include.")
        return
    need(not any(x.startswith("include ") and x.endswith("/zeus-control/options.conf") for x in lines),
         "Another Zeus installation already manages this node.")
    if exists:
        backup = options.parent/"config.before-zeus"
        if not backup.exists():
            persist(backup,original.decode(),gid=-1)
        need(backup.read_bytes()==original,"CLN config changed since the previous setup.")
    text = original.decode()+("\n" if original and not original.endswith(b"\n") else "")+line+"\n"
    need(not dest.is_symlink() and (dest.exists()==exists) and (not exists or dest.read_bytes()==original),
         "CLN configuration changed during setup.")
    persist(dest,text,gid=-1)


def inventory(scope, plugins, configs, options):
    paths = [Path(p["name"]) for p in plugins if p["active"]]
    active = {p.name for p in paths}
    dirs = {p.parent for p in paths if p.is_absolute() and p.parent.name=="plugins" and
            p.parent.parent.name=="c-lightning"}
    installed = active | {n for n in bundled.PROFILES if any(
        (d/n).is_file() and os.access(d/n,os.X_OK) for d in dirs)}
    external, conflicts = set(),set()
    for k,c in configs.items():
        def outside(src):
            return src not in (None,"default","setconfig transient") and not src.startswith(str(options)+":")
        if outside(c.get("source")) or any(outside(src) for src in c.get("sources",[])):
            external.add(k)
            if k in bundled.OWNERS:
                conflicts.add(bundled.OWNERS[k])
        if k=="disable-plugin":
            conflicts.update(Path(v).name for v,src in zip(c["values_str"],c["sources"]) if outside(src))
    return active,dict(instance=bundled.instance(scope[0]),gid=-1,installed=installed,
                       external=external,conflicts=conflicts)


def host_binding(cfg):
    updated = dict(cfg)
    updated["settings_host"] = updated.pop("pending_settings_host")
    return updated


class HostOptions:
    """Optional Linux host integration for a CLN in a separate filesystem."""
    def __init__(self, path, node):
        self.socket, self.node = path, node
        info = self.request("read")
        self.pid, self.service = info["pid"], info["service"]
        self.text = info["text"]
        self.site = dict(instance=info["instance"], installed=set(info["installed"]),
                         gid=-1, conflicts=set(), external=set(info["external"]))

    def request(self, action, **args):
        import socket
        import struct
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(105 if action == "restart" else 5)
            conn.connect(self.socket)
            _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            need(uid == 0, "Settings service must be owned by the host.")
            conn.sendall(json.dumps(dict(node=self.node, action=action, **args)).encode() + b"\n")
            with conn.makefile("rb") as stream:
                reply = json.loads(stream.readline(262144))
        need(reply.get("ok") is True, "Host settings changed or unavailable. Refresh Node Settings.")
        return reply

    def read_text(self):
        return self.text

    def apply(self, action, **args):
        result = self.request(action, instance=self.site["instance"],
                              before=bundled.fingerprint(self.text), **args)
        if action == "save":
            self.text = result["text"]
