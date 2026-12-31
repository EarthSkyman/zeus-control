"""Single-operator dashboard with optional device-bound Tailscale access."""

import access
import operator_api
import http.server
import json
import secrets
import sqlite3
import socket
import economics
import subprocess
import threading
import time
import advanced_fees
from manager import monitor_rebalance, monitor_fees, TICK
from pathlib import Path

import integration
from bridge import site, discover
from native import need

ROOT = Path(__file__).resolve().parent
ASSETS = {
    "/": ("index.html", "text/html"),
    "/zeus_mcp.py": ("zeus_mcp.py", "text/plain"),
    "/app.js": ("app.js", "application/javascript"),
    "/app.css": ("app.css", "text/css"),
}


class UI(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def send(self, body=b"", kind="text/plain", code=200):
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; connect-src 'self' https://raw.githubusercontent.com/EarthSkyman/zeus-control-plugins/main/catalog.json; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def remote_allowed(self):
        h = self.headers
        return (h.get_all("Host") == [self.server.host] and "Transfer-Encoding" not in h
                and self.server.authorized(self.client_address[0]))

    def do_GET(self):
        if getattr(self.server, "remote", False) and (
            self.path not in ("/", "/app.css", "/app.js") or not self.remote_allowed()
        ):
            return self.send(code=403)
        if self.path.startswith(operator_api.PREFIX):
            return operator_api.endpoint(self)
        if self.headers.get("Host") != self.server.host or self.path not in ASSETS:
            return self.send(code=404)
        name, mime = ASSETS[self.path]
        body = (ROOT / "static" / name).read_bytes()
        self.send(body, mime)

    def do_POST(self):
        remote = getattr(self.server, "remote", False)
        if remote and (self.path not in ("/api", "/login") or not self.remote_allowed()
                       or self.headers.get_all("Origin") != ["http://" + self.server.host]
                       or self.headers.get_all("Content-Type") != ["application/json"]
                       or len(self.headers.get_all("Content-Length", [])) != 1):
            return self.send(code=403)
        if self.path.startswith(operator_api.PREFIX):
            return operator_api.endpoint(self)
        login=self.path=="/login" and hasattr(self.server,"sessions")
        auth=self.headers.get("Authorization","").encode()
        if (
            (self.path != "/api" and not login)
            or self.headers.get("Host") != self.server.host
            or self.headers.get("Origin") != "http://" + self.server.host
            or self.headers.get("Content-Type") != "application/json"
            or (not login and (remote or not secrets.compare_digest(auth,b"Bearer "+self.server.token))
                and not (hasattr(self.server,"sessions") and auth.startswith(b"Bearer ") and self.server.sessions.valid(auth[7:])))
        ):
            return self.send(code=403)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n < 65536:
                raise ValueError
            raw = self.rfile.read(n)
            if b"\n" in raw or len(raw) != n:
                raise ValueError
            if login:
                try:
                    request = json.loads(raw)
                    need(isinstance(request, dict), "Invalid sign-in.")
                    if "enable_settings" in request:
                        if (set(request) != {"enable_settings", "current", "node", "confirm"}
                                or request["confirm"] is not True):
                            return self.send(code=400)
                        try:
                            with self.server.sessions.reauthenticate(request["enable_settings"], request["current"]):
                                try:
                                    self.server.enable_settings(dict(node=request["node"], confirm=True))
                                except (KeyError, ValueError, TypeError):
                                    return self.send(code=409)
                        except access.SessionExpired:
                            return self.send(code=401)
                        except (OSError, sqlite3.Error, subprocess.SubprocessError):
                            return self.send(code=503)
                        return self.send(b"{}", "application/json")
                    if "change_password" in request:
                        if set(request) != {"change_password", "current", "new", "repeat"}:
                            return self.send(code=400)
                        try:
                            self.server.sessions.change_password(
                                request["change_password"], request["current"],
                                request["new"], request["repeat"]
                            )
                        except access.SessionExpired:
                            return self.send(code=401)
                        except OSError:
                            return self.send(code=503)
                        return self.send(b"{}", "application/json")
                    if "logout" in request:
                        self.server.sessions.logout(request["logout"], request.get("everywhere", False))
                        return self.send(b"{}", "application/json")
                    value = self.server.sessions.login(request["password"], request.get("remember", False))
                except (KeyError,ValueError,TypeError,OSError):
                    return self.send(code=403)
                return self.send(json.dumps(dict(token=value)).encode(),"application/json")
            if remote:
                request = json.loads(raw)
                if (not isinstance(request, dict) or request.get("action") == "api_keys"
                        or "_v1" in request):
                    return self.send(code=403)
            reply = self.server.invoke(raw)
        except ValueError:
            return self.send(code=400)
        except OSError:
            return self.send(code=502)
        self.send(reply, "application/json")


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = False

    next_check = 0
    worker = None
    monitor = None

    def server_close(self):
        if hasattr(self, "live"):self.live.close()
        if hasattr(self, "collection"):
            self.collection.close()
        if hasattr(self, "remote_stop"):
            self.remote_stop.set()
            self.remote_worker.join()
        super().server_close()

    def service_actions(self):
        super().service_actions()
        # Some node accounts cannot initiate TCP connections even on loopback.
        # Only the updater listens here. Never accept commands on this channel.
        probe = getattr(self, "health_socket", None)
        if probe and probe.exists():
            try:
                with socket.socket(socket.AF_UNIX) as sock:
                    sock.settimeout(0.5)
                    sock.connect(str(probe))
                    sock.sendall(ROOT.name.encode() + b"\n" + (ROOT / "static/index.html").read_bytes())
            except OSError:
                pass
        if not self.monitor or (self.worker and self.worker.is_alive()):
            return
        now = time.monotonic()
        regular = now >= self.next_check
        if not regular and not self.wake.is_set():
            return
        if regular:
            self.next_check = now + 30
        # Coalesce notifications. The database, never the wakeup, authorizes work.
        self.wake.clear()
        self.worker = threading.Thread(target=self.monitor, args=(regular,), daemon=True)
        self.worker.start()

    def handle_error(self, request, client_address):
        # Do not log request data or RPC exceptions.
        pass


def invoke(home, cfg, raw, collection=None, live_reader=None, wake=None):
    try:
        # Setup or the dashboard can opt a running CLN dashboard into settings management.
        # Accept only that transition, never a different socket, node or service.
        if cfg.get("manage_options") is False and cfg.get("backend") != "lnd" and not cfg.get("settings_host"):
            current = json.loads((home / "config.json").read_text())
            include = current.get("include_config")
            if cfg.get("pending_settings_host"):
                if current == integration.host_binding(cfg):
                    cfg = current
            elif include and current == dict(cfg, manage_options=True, include_config=include):
                cfg = current
        request = json.loads(raw)
        need(type(request) is dict, "Invalid request.")
        if request.get("action")=="availability":
            need(live_reader is not None, "Observation store unavailable.")
            import evidence
            try:
                return json.dumps(dict(analysis=evidence.request(live_reader,request)),allow_nan=False).encode()
            except Exception:
                raise ValueError("Check local evidence, profile, revision and UTC dates.") from None
        if request.get("action")=="market_history":
            need(live_reader is not None, "Observation store unavailable.")
            try:
                return json.dumps(dict(market=live_reader.market.request(request)),allow_nan=False).encode()
            except Exception:
                raise ValueError("Check profile, date, consent and observation storage.") from None
        if request.get("action")=="decision_history":
            need(live_reader is not None, "Decisions unavailable.")
            try:
                result=live_reader.decisions.request(request)
                return json.dumps(dict(decisions=result),allow_nan=False).encode()
            except Exception:
                raise ValueError("Decision evidence unavailable. Check consent, profile and storage.") from None
        if request.get("action")=="history_recovery":
            need(live_reader is not None, "Recovery unavailable.")
            return json.dumps(dict(recovery=live_reader.recovery.request(request)),allow_nan=False).encode()
        if request.get("action")=="live_observations":
            need(live_reader is not None, "Live observations unavailable.")
            return json.dumps(dict(live=live_reader.request(request)),allow_nan=False).encode()
        if request.get("action") == "collection_health":
            need(collection is not None, "Collection unavailable.")
            return json.dumps(dict(health=collection.request(request)),allow_nan=False).encode()
        if request.get("action")=="history_inventory":
            import inventory
            return json.dumps(inventory.request(home,cfg,request),allow_nan=False).encode()
        def run(request, query):
            if request.get("action") == "review" and request["args"].get("kind") in ("balance", "shift"):
                need(request["args"].get("adaptive") is True, "Reload to review adaptive routing limits.")
            if request.get("action") == "system":
                import updater
                result = updater.dashboard(home, cfg, request)
                if request.get("operation") == "status":
                    import inventory
                    preview = inventory.badge(home)
                    if preview:
                        result["preview"] = preview
                return result
            manager = site(cfg, home)
            manager.api_query = query
            answer = manager.handle(request)
            if (wake is not None and not query and
                    request.get("action") in ("force_rebalance", "fee_batch", "fee_enable", "fee_save",
                                              "advanced_fee_batch", "advanced_fee_enable", "advanced_fee_save")
                    and not answer.get("busy")):
                wake.set()
            if request.get("action") == "view":
                answer["recovery_configured"] = bool(manager.verify_timeout)
                if Path("/usr/bin/zeus-setup").is_file():
                    root=home.parent/"zeus-system"
                    answer["system"]={"backup":"No recent backup check","update":None}
                    try:
                        record=json.loads((root/"backup-health.json").read_text())
                        if record.get("node")==cfg["node"] and 0<=time.time()-record["checked"]<180:
                            answer["system"]["backup"]="Recovery kit verified on disk"
                    except (OSError,ValueError,TypeError,KeyError,AttributeError):
                        pass
                    try:
                        answer["system"]["update"]=json.loads((root/"latest.json").read_text()).get("version")
                    except (OSError,ValueError,TypeError,AttributeError):
                        pass
                answer.setdefault("can_restart", bool(cfg.get("service")))
                answer.setdefault("manage_options", bool(cfg.get("manage_options") or
                                                        getattr(manager.settings, "host", None)))
                if getattr(manager, "settings_unavailable", False):
                    answer["settings_unavailable"] = True
                elif (cfg.get("manage_options") is False and cfg.get("backend") != "lnd"
                      and not cfg.get("settings_host") and not cfg.get("include_config")
                      and (home / "password").is_file()):
                    if cfg.get("pending_settings_host"):
                        answer["settings_opt_in"] = "host"
                    else:
                        try:
                            if discover(cfg):
                                answer["settings_opt_in"] = "local"
                        except (OSError, ValueError, KeyError, TypeError):
                            pass
            return answer

        answer = operator_api.dispatch(home, cfg.get("node",""), request, run)
    except ValueError as exc:
        answer = {"error": str(exc)[:240]}
    except (KeyError, AttributeError, IndexError, TypeError):
        answer = {"error": "Unsupported request or native reply. Check operation history."}
    except (OSError, sqlite3.Error, subprocess.SubprocessError):
        answer = {"error": "Node or journal unavailable. Check progress before any new request."}
    return json.dumps(answer, allow_nan=False, separators=(",", ":")).encode()


def setup(home, cfg, port):
    import readiness
    readiness.check_previous_installation(home)
    token = (home / "token").read_bytes().strip()
    need(len(token) == 43, "Invalid token file.")
    server = Server(("127.0.0.1", port), UI)
    server.host = "127.0.0.1:" + str(server.server_port)
    server.token = token
    server.sessions=access.Sessions(home/"password", cfg.get("node", ""))
    def enable_settings(req):
        import control
        need(home == control.HOME, "Wrong installation.")
        control.enable_settings(req, expected=cfg)
    server.enable_settings = enable_settings
    import observations
    server.collection = observations.Monitor(home,cfg)
    import live
    server.live = live.Live(server.collection)
    server.wake = threading.Event()
    server.invoke = lambda raw: invoke(home, cfg, raw, server.collection, server.live, server.wake)
    def check(regular=True):
        if regular:
            check_queue()
        try:
            if monitor_fees(home, cfg["node"], lambda: site(cfg, home), regular=regular):
                server.wake.set()
        except (sqlite3.Error, OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass
        try:
            if advanced_fees.monitor_advanced_fees(home, cfg["node"], lambda: site(cfg, home)):
                server.wake.set()
        except (sqlite3.Error, OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass
        try:
            if regular:
                economics.collect_fees(home, cfg["node"], lambda: site(cfg, home))
            monitor_rebalance(home, cfg["node"], lambda: site(cfg, home), queued_only=not regular)
        except (sqlite3.Error, OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass  # Retry next tick without logging private node data.

    def check_queue():
        try:
            journal = home / "control.sqlite"
            if journal.is_file():
                db = sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True)
                try:
                    queued = db.execute("SELECT 1 FROM jobs WHERE json_extract(body,'$.queue') IS NOT NULL LIMIT 1").fetchone()
                finally:
                    db.close()
                if queued:
                    site(cfg, home).handle(dict(action=TICK))
        except (sqlite3.Error, OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass

    if cfg.get("backend")=="lnd":
        import lnd
        lnd.watch(home,cfg,server)
    server.health_socket = home / "update-health.sock"
    server.monitor = check
    import remote_access
    server.remote_stop = threading.Event()
    server.remote_worker = threading.Thread(target=remote_access.listen,
        args=(server, home, cfg.get("node"), server.remote_stop), daemon=True)
    server.remote_worker.start()
    return server
