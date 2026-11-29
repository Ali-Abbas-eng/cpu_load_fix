"""Local HTTP API + dashboard files, bound to 127.0.0.1 only.

API calls need the token from api.json (readable only by admins/root and the installing user).
"""
import hmac
import json
import mimetypes
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .ai import providers
from .ai.changes import ChangeError
from .ai.llm import LlmError
from .engine import EXIT_RESTART, EXIT_STOP
from .history import build_report, build_sessions
from .paths import WEB_DIR
from .storage import now_iso


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def make_server(engine, port, token, internal_secret=None):
    routes = []

    def route(method, pattern):
        def deco(fn):
            routes.append((method, pattern.strip("/").split("/"), fn))
            return fn
        return deco

    ai = engine.ai

    # ------------------------------------------------------------------ core
    @route("GET", "/api/status")
    def status(q, b):
        s = engine.status()
        s["samples"] = list(engine.samples)[-int(q.get("samples", 600)):]
        return s

    @route("GET", "/api/levels")
    def levels(q, b):
        return engine.levels()

    @route("GET", "/api/history")
    def history(q, b):
        sessions = build_sessions(engine.events.read())
        for s in sessions:
            s["current"] = s["sid"] == engine.sid
        return list(reversed(sessions))[: int(q.get("limit", 500))]

    @route("GET", "/api/session/{sid}")
    def session(q, b, sid):
        return [e for e in engine.events.read() if e.get("sid") == sid]

    @route("GET", "/api/events")
    def events(q, b):
        evs = engine.events.read()
        if q.get("type"):
            types = set(q["type"].split(","))
            evs = [e for e in evs if e.get("type") in types]
        return list(reversed(evs[-int(q.get("limit", 500)):]))

    @route("GET", "/api/notices")
    def notices(q, b):
        after = int(q.get("after", 0))
        return [n for n in list(engine.notices) if n["seq"] > after]

    @route("GET", "/api/report")
    def report(q, b):
        return {"text": build_report(build_sessions(engine.events.read()), engine.state, engine.settings)}

    @route("GET", "/api/settings")
    def get_settings(q, b):
        from .config import Settings
        return {"values": engine.settings.to_dict(), "descriptions": Settings.DESCRIPTIONS, "bounds": Settings.BOUNDS,
                "logical_cpus": engine.mon.n if engine.mon else None, "data_dir": str(engine.p.root)}

    @route("PUT", "/api/settings")
    def put_settings(q, b):
        try:
            diff = engine.update_settings(b or {}, source="dashboard")
        except ValueError as e:
            raise ApiError(400, str(e))
        return {"changed": diff, "values": engine.settings.to_dict()}

    @route("POST", "/api/level")
    def set_level(q, b):
        return {"level": engine.set_level(b["cores"], b["percent"], "manual (dashboard)")}

    @route("POST", "/api/escalate")
    def escalate(q, b):
        return {"level": engine.escalate((b or {}).get("reason", "manual (dashboard)"))}

    @route("POST", "/api/stepdown")
    def stepdown(q, b):
        return {"level": engine.step_down((b or {}).get("reason", "manual (dashboard)"))}

    @route("POST", "/api/freeze")
    def freeze(q, b):
        return {"level": engine.manual_freeze()}

    @route("POST", "/api/pause")
    def pause(q, b):
        engine.pause((b or {}).get("minutes", 30))
        return {"paused_until": engine.state.paused_until}

    @route("POST", "/api/resume")
    def resume(q, b):
        engine.resume()
        return {}

    @route("POST", "/api/prompt")
    def prompt(q, b):
        engine.resolve_prompt(bool((b or {}).get("was_freeze", True)))
        return {}

    @route("POST", "/api/service/stop")
    def stop(q, b):
        engine.shutdown("user_exit", EXIT_STOP)
        return {"stopping": True}

    @route("POST", "/api/service/restart")
    def restart(q, b):
        engine.shutdown("restart", EXIT_RESTART)
        return {"restarting": True}

    @route("POST", "/api/internal/shutdown")
    def internal_shutdown(q, b, internal=True):
        reason = (b or {}).get("reason", "os_shutdown")
        if reason == "os_shutdown":
            engine.os_session_ending("os_shutdown")
        else:
            engine.shutdown(reason, EXIT_STOP)
        return {}

    # ------------------------------------------------------------------ AI
    @route("GET", "/api/ai/providers")
    def ai_providers(q, b):
        return providers.public_list()

    @route("GET", "/api/ai/config")
    def ai_config(q, b):
        return ai.public_config()

    @route("PUT", "/api/ai/config")
    def ai_put_config(q, b):
        try:
            return ai.update_config(dict(b or {}))
        except ValueError as e:
            raise ApiError(400, str(e))

    @route("POST", "/api/ai/models")
    def ai_models(q, b):
        b = b or {}
        try:
            return ai.test_connection({k: b[k] for k in ("provider", "model", "base_url") if k in b}, b.get("api_key"))
        except LlmError as e:
            raise ApiError(400, str(e))

    @route("POST", "/api/ai/run")
    def ai_run(q, b):
        try:
            return {"id": ai.start_run("manual", (b or {}).get("prompt", ""), manual=True)}
        except RuntimeError as e:
            raise ApiError(409, str(e))

    @route("GET", "/api/ai/runs")
    def ai_runs(q, b):
        return ai.runs(int(q.get("limit", 50)))

    @route("GET", "/api/ai/runs/{rid}")
    def ai_get_run(q, b, rid):
        r = ai.get_run(rid)
        if not r:
            raise ApiError(404, "no such run")
        return r

    @route("POST", "/api/ai/runs/{rid}/cancel")
    def ai_cancel(q, b, rid):
        ai.cancel(rid)
        return {}

    @route("GET", "/api/ai/changes")
    def ai_changes(q, b):
        return ai.changes.list()

    @route("GET", "/api/ai/changes/{cid}")
    def ai_change(q, b, cid):
        c = ai.changes.get(cid)
        if not c:
            raise ApiError(404, "no such change")
        return c

    @route("POST", "/api/ai/changes/{cid}/{action}")
    def ai_change_action(q, b, cid, action):
        try:
            if action == "approve":
                ai.changes.apply(cid, by="user")
                engine.shutdown("restart", EXIT_RESTART)
                return {"restarting": True}
            if action == "reject":
                ai.changes.reject(cid)
                return {}
            if action == "revert":
                ai.changes.revert(cid)
                engine.shutdown("restart", EXIT_RESTART)
                return {"restarting": True}
        except ChangeError as e:
            raise ApiError(409, str(e))
        raise ApiError(404, "unknown action")

    @route("GET", "/api/ai/followups")
    def ai_followups(q, b):
        return ai.followups()

    @route("DELETE", "/api/ai/followups/{fid}")
    def ai_del_followup(q, b, fid):
        ai.delete_followup(fid)
        return {}

    # ------------------------------------------------------------------ handler

    def match(method, path):
        parts = path.strip("/").split("/")
        for m, pat, fn in routes:
            if m != method or len(pat) != len(parts):
                continue
            kw = {}
            for a, p in zip(pat, parts):
                if a.startswith("{"):
                    kw[a[1:-1]] = p
                elif a != p:
                    break
            else:
                return fn, kw
        return None, None

    class Handler(BaseHTTPRequestHandler):
        server_version = "CpuLoadKeeper"
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, status, body, ctype="application/json; charset=utf-8", extra=None):
            data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _host_ok(self):
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost", "[::1]")

        def _handle(self, method):
            if not self._host_ok():   # blocks DNS-rebinding attacks from web pages
                return self._send(403, {"error": "forbidden host"})
            u = urlparse(self.path)
            if not u.path.startswith("/api/"):
                return self._static(u.path) if method == "GET" else self._send(405, {"error": "method"})
            fn, kw = match(method, u.path)
            if not fn:
                return self._send(404, {"error": "not found"})
            if u.path.startswith("/api/internal/"):
                if not internal_secret or not hmac.compare_digest(self.headers.get("X-Internal", ""), internal_secret):
                    return self._send(403, {"error": "forbidden"})
            elif not hmac.compare_digest(self.headers.get("X-Auth-Token", ""), token):
                return self._send(401, {"error": "unauthorized"})
            q = {k: v[-1] for k, v in parse_qs(u.query).items()}
            body = None
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                try:
                    body = json.loads(self.rfile.read(n).decode("utf-8"))
                except ValueError:
                    return self._send(400, {"error": "invalid JSON"})
            try:
                return self._send(200, fn(q, body, **kw))
            except ApiError as e:
                return self._send(e.status, {"error": str(e)})
            except (KeyError, TypeError, ValueError) as e:
                return self._send(400, {"error": f"bad request: {e}"})
            except Exception as e:
                engine.events.append("error", engine.sid, where=f"api {u.path}", message=f"{type(e).__name__}: {e}")
                return self._send(500, {"error": f"{type(e).__name__}: {e}"})

        def _static(self, path):
            name = "index.html" if path in ("/", "") else path.lstrip("/")
            f = (WEB_DIR / name).resolve()
            if WEB_DIR.resolve() not in f.parents or not f.is_file():
                return self._send(404, {"error": "not found"})
            ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
                ctype += "; charset=utf-8"
            csp = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                   "script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
            self._send(200, f.read_bytes(), ctype, {"Content-Security-Policy": csp})

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_PUT(self):
            self._handle("PUT")

        def do_DELETE(self):
            self._handle("DELETE")

    class Server(ThreadingHTTPServer):
        # Python's HTTP server sets SO_REUSEADDR, which on Windows lets a second process bind a port that is
        # already in use - requests then reach the wrong program. Bind exclusively so a busy port is detected
        # and the next free port is used instead.
        allow_reuse_address = False

        def server_bind(self):
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

        def handle_error(self, request, client_address):
            import sys
            if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
                return          # the dashboard window was closed mid-request - not worth a traceback
            super().handle_error(request, client_address)

    mimetypes.add_type("application/javascript", ".js")
    mimetypes.add_type("image/svg+xml", ".svg")
    srv = Server(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    return srv
