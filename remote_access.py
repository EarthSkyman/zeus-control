"""Opt-in dashboard access over a Linux Tailscale interface. Setup stays local."""

import http.server
import ipaddress
import json
import secrets
import socket
import subprocess
import time

from native import need
import instances
import provision

POLICY = "remote-access.json"
TAILNET = ipaddress.ip_network("100.64.0.0/10")
ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError)


def tail(*args):
    return json.loads(subprocess.check_output(
        ["/usr/bin/tailscale", *args], timeout=4, stderr=subprocess.DEVNULL))


def ipv4(peer):
    return next((ip for ip in peer.get("TailscaleIPs") or []
                 if ipaddress.ip_address(ip) in TAILNET), None)


def inventory():
    status = tail("status", "--json")
    own = status["Self"]
    host = ipv4(own)
    need(status["BackendState"] == "Running" and host and own["ID"], "Connect Tailscale first.")
    peers = []
    for peer in (status.get("Peer") or {}).values():
        ip = ipv4(peer)
        if ip and peer.get("ID") and peer.get("UserID") and not peer.get("Tags") and not peer.get("Expired"):
            peers.append(dict(ip=ip, name=peer.get("HostName") or ip, online=bool(peer.get("Online")),
                              id=peer["ID"], user=peer["UserID"]))
    return dict(host=host, identity=own["ID"], peers=sorted(peers, key=lambda p: p["name"].lower()))


def verified(ip, identity):
    try:
        who = tail("whois", "--json", ip)
        node = who["Node"]
        return bool(node["StableID"] and node["User"] and
                    [node["StableID"], node["User"]] == identity and
                    who["UserProfile"]["ID"] == node["User"] and
                    not node.get("Tags") and not node.get("Expired") and
                    ip + "/32" in node["Addresses"])
    except ERRORS:
        return False


def policy(home):
    try:
        saved = json.loads((home / POLICY).read_bytes())
        need(isinstance(saved, dict) and isinstance(saved.get("devices"), dict)
             and saved.get("revision") and saved.get("devices") and saved.get("node")
             and isinstance(saved.get("host"), str) and ipaddress.ip_address(saved["host"]) in TAILNET
             and saved.get("identity"), "Invalid access settings.")
        return saved
    except FileNotFoundError:
        return {}


def describe(home, node, port, pid):
    """Called only by the authenticated Setup page, on demand."""
    result = dict(ready=False, active=False, peers=[], revision="", enabled=False)
    try:
        saved = policy(home)
        result.update(enabled=bool(saved), revision=saved.get("revision", ""))
    except ERRORS:
        result.update(enabled=True, revision="invalid", warning="Invalid access file. Disable access to reset it.")
        return result
    try:
        data = inventory()
    except FileNotFoundError:
        result["warning"] = "Install Tailscale on the node host and your devices, sign in, then refresh."
        return result
    except ERRORS:
        result["warning"] = "Check that Tailscale is connected on the node host, then refresh."
        return result
    host = data["host"]
    result.update(data, url=f"http://{host}:{port}/", ready=True)
    for peer in result["peers"]:
        peer["selected"] = saved.get("devices", {}).get(peer["ip"]) == [peer["id"], peer["user"]]
    if saved:
        matches = (saved.get("node"), saved.get("host"), saved.get("identity")) == (node, host, data["identity"])
        result["active"] = bool(matches and pid and instances.owns_listener(pid, port, host))
        result["count"] = len(saved.get("devices", {}))
    return result


def configure(home, node, port, req):
    need(req.get("confirm") is True and node and node == req.get("node"), "Confirm the current node.")
    try:
        saved = policy(home)
    except ERRORS:
        saved = {"revision": "invalid"}
    need(saved.get("revision", "") == req.get("revision"), "Access changed. Refresh and retry.")
    if req.get("devices") == []:
        (home / POLICY).unlink(missing_ok=True)
        return
    need((home / "password").is_file() and (home / "password").stat().st_size == 80, "Set a dashboard password first.")
    need(req.get("port") == port, "Dashboard port changed. Refresh and retry.")
    data = inventory()
    need(req.get("identity") == data["identity"] and req.get("host") == data["host"],
         "Tailscale host changed. Refresh and retry.")
    selected = req["devices"]
    need(isinstance(selected, list) and 1 <= len(selected) <= 32, "Select 1–32 devices.")
    devices = {}
    for peer in data["peers"]:
        ip = peer["ip"]
        identity = [peer["id"], peer["user"]]
        if [ip, *identity] in selected:
            need(verified(ip, identity), "Device verification failed. Refresh the device list.")
            devices[ip] = identity
    need(len(devices) == len(selected), "Device list changed. Refresh and retry.")
    if saved.get("host") != data["host"]:
        try:
            with socket.socket() as probe:
                bind(probe, data["host"], port)
        except OSError:
            raise ValueError("Cannot bind this dashboard port on tailscale0. Check the interface and port.") from None
    record = dict(node=node, host=data["host"], identity=data["identity"], devices=devices,
                  revision=secrets.token_hex(16))
    provision.save(home / POLICY, json.dumps(record).encode())


def bind(sock, host, port):
    need(ipaddress.ip_address(host) in TAILNET, "Invalid Tailscale address.")
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"tailscale0")
    sock.bind((host, port))


class Tailnet(http.server.ThreadingHTTPServer):
    remote = True
    daemon_threads = False
    timeout = .5

    def server_bind(self):
        bind(self.socket, *self.server_address)
        self.server_address = self.socket.getsockname()

    def verify_request(self, request, address):
        return address[0] in self.saved["devices"]

    def authorized(self, ip):
        identity = self.saved["devices"].get(ip)
        try:
            return bool(identity and verified(ip, identity) and policy(self.home) == self.saved
                        and (self.home / "password").stat().st_size == 80)
        except ERRORS:
            return False

    def handle_error(self, request, client_address):
        pass


def listen(local, home, node, stop):
    """One optional listener, sharing the dashboard's sessions and request handlers."""
    while not stop.is_set():
        try:
            saved = policy(home)
            if saved and saved.get("node") == node and (home / "password").stat().st_size == 80:
                data = inventory()
                host = data["host"]
                need((host, data["identity"]) == (saved["host"], saved["identity"]), "Host changed.")
                with Tailnet((host, local.server_port), local.RequestHandlerClass) as server:
                    server.home, server.saved = home, saved
                    server.host = f"{host}:{local.server_port}"
                    server.sessions, server.invoke = local.sessions, local.invoke
                    server.enable_settings = local.enable_settings
                    next_check = time.monotonic() + 30
                    while not stop.is_set() and policy(home) == saved:
                        if time.monotonic() >= next_check:
                            current = inventory()
                            if (current["host"], current["identity"]) != (host, saved["identity"]):
                                break
                            next_check = time.monotonic() + 30
                        server.handle_request()
                continue
        except ERRORS:
            # Tailscale down, unavailable, or a stale binding. Keep loopback working.
            pass
        stop.wait(1)
