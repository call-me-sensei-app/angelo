# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Open-source self-hostable HTTP server orchestrating warm stateless & stateful Angelo workers.

Usage:
  python3 scripts/angelo/angelo_server.py --binary /path/to/Angelo --port 8420 --workers 2
"""

import argparse
import base64
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import mimetypes
import os
from pathlib import Path
import shutil
import signal
import sys
import threading
import urllib.parse


def _discover_addons_core():
    env_dir = os.environ.get("ANGELO_ADDONS_CORE", "").strip()
    if env_dir and (Path(env_dir) / "angelo_agent").is_dir():
        return Path(env_dir)
    here = Path(__file__).resolve()
    candidates = []
    if len(here.parents) > 1:
        candidates.append(here.parents[1] / "addons_core")
    candidates.append(here.parent / "addons_core")
    bases = [here.parent] + ([here.parents[1]] if len(here.parents) > 1 else [])
    for base in bases:
        candidates.extend(sorted(base.glob("*/scripts/addons_core"), reverse=True))
    for cand in candidates:
        if (cand / "angelo_agent").is_dir():
            return cand
    return (here.parents[1] if len(here.parents) > 1 else here.parent) / "addons_core"


ADDONS_CORE = _discover_addons_core()
if str(ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(ADDONS_CORE))

from angelo_agent import external_cli_protocol as protocol  # noqa: E402
from angelo_agent.headless_main import self_rss_mb  # noqa: E402
from angelo_agent.server_agent import (  # noqa: E402
    DEFAULT_AGENT_IDLE_SECONDS,
    DEFAULT_MAX_SESSIONS,
    DEFAULT_SESSION_IDLE_SECONDS,
    HeadlessSessionManager,
    MAX_PROMPT_CHARS,
    SessionBusyError,
    SharedCodexRuntime,
)
from angelo_agent.server_pool import (  # noqa: E402
    DEFAULT_HARD_WORKER_RSS_MB,
    DEFAULT_MAX_TOTAL_RSS_MB,
    DEFAULT_MAX_WORKER_RSS_MB,
    ServerPoolError,
    ServerWorkerPool,
)

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
from server_async_api import (  # noqa: E402
    AsyncJobManager,
    AsyncJobOverloadError,
    build_geonodes_recook_payload,
    build_openapi_schema,
)


MAX_HTTP_BODY_BYTES = 16 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 256 * 1024 * 1024
VALID_SERVER_MODES = frozenset({"stateless", "agent", "both"})
_PLACEHOLDER_TOKENS = frozenset({
    "change_me", "change-me", "changeme", "change_me_strong_bearer_token",
    "placeholder", "replace_me", "replace-me", "your-token-here", "your_token_here",
})
ROUTES = {
    "/v1/scene-program": "scene_program",
    "/v1/blockout-render": "blockout_render",
    "/v1/cloth-sim": "cloth_sim",
    "/v1/batch-rig-export": "batch_rig_export",
    "/v1/geonodes-recook": "geonodes_recook",
    "/v1/mesh-to-hair": "mesh_to_hair",
}


def _is_loopback_host(host):
    return str(host or "").strip().lower() in {"127.0.0.1", "localhost", "::1"}


def _validate_auth_token(token, *, non_loopback=False):
    clean = str(token or "").strip()
    if not clean:
        return ""
    low = clean.lower()
    if low in _PLACEHOLDER_TOKENS or low.startswith("change_me") or low.startswith("change-me"):
        raise ValueError(
            "Refusing to start with a placeholder auth token; generate a strong random bearer token"
        )
    if non_loopback and len(clean) < 16:
        raise ValueError(
            "Auth token for non-loopback binding must be at least 16 characters"
        )
    return clean


class AngeloHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address, pool, auth_token="", *, mode="both", sessions=None):
        eff_mode = str(mode or "both").strip().lower()
        if eff_mode not in VALID_SERVER_MODES:
            raise ValueError(f"Unsupported server mode {mode!r}; expected one of {sorted(VALID_SERVER_MODES)}")
        bind_host = str(server_address[0] if isinstance(server_address, tuple) else "")
        self.bind_loopback = _is_loopback_host(bind_host)
        self.auth_token = _validate_auth_token(auth_token, non_loopback=False)
        self.pool = pool
        self.jobs = AsyncJobManager(pool)
        self.mode = eff_mode
        self.sessions = sessions
        self._closing = False
        super().__init__(server_address, AngeloServerHandler)

    def server_close(self):
        self._closing = True
        try:
            self.jobs.close()
        except Exception:  # noqa: BLE001
            pass
        super().server_close()


class AngeloServerHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.request.settimeout(30.0)

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, status, payload, *, close=False):
        if close:
            self.close_connection = True
        body = json.dumps(payload, allow_nan=False).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if close:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_binary(self, status, data, content_type, *, extra_headers=None, close=False):
        if close:
            self.close_connection = True
        self.send_response(int(status))
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra_headers or {}).items():
            if v:
                self.send_header(str(k), str(v))
        if close:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def _resolve_recook_glb(self, out):
        """Locate a confined recooked ``.glb`` artifact inside the job workspace, if produced."""
        if not isinstance(out, dict):
            return None
        res = out.get("result") if isinstance(out.get("result"), dict) else {}
        job_dir = out.get("job_dir") or res.get("job_dir")
        if not job_dir:
            return None
        root = Path(job_dir).resolve()
        candidates = []
        for raw in (res.get("exported_path"), res.get("glb_path"), out.get("glb_path")):
            if raw:
                candidates.append(raw)
        prog_res = res.get("program_result") if isinstance(res.get("program_result"), dict) else {}
        if isinstance(prog_res.get("glb_path"), str):
            candidates.append(prog_res["glb_path"])
        for raw in candidates:
            try:
                p = Path(str(raw))
                cand = (p if p.is_absolute() else (root / p)).resolve()
            except (OSError, ValueError):
                continue
            if cand.is_relative_to(root) and cand.is_file() and cand.suffix.lower() == ".glb":
                return cand
        return None

    def _allowed_loopback_hosts(self):
        port = self.server.server_address[1]
        return {
            f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}",
            "127.0.0.1", "localhost", "[::1]",
        }

    def _host_ok(self):
        """Block DNS rebinding on loopback-bound servers across every HTTP method."""
        if not self.server.bind_loopback:
            return True
        host = (self.headers.get("Host") or "").strip().lower()
        return host in self._allowed_loopback_hosts()

    def _csrf_ok(self, require_json=False):
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            pu = urllib.parse.urlparse(origin)
            netloc = (pu.netloc or "").strip().lower()
            host = (self.headers.get("Host") or "").strip().lower()
            if self.server.bind_loopback:
                port = self.server.server_address[1]
                allowed_origins = {
                    f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}",
                }
                if origin.rstrip("/").lower() not in allowed_origins:
                    return False, "Cross-origin browser requests are forbidden"
            else:
                if not host or netloc != host or pu.scheme not in {"http", "https"}:
                    return False, "Cross-origin browser requests are forbidden"
        if require_json:
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype and ctype != "application/json":
                return False, "Content-Type must be application/json"
            if origin and ctype != "application/json":
                return False, "Browser POST requires Content-Type: application/json"
        return True, ""

    def _authorized(self):
        expected = self.server.auth_token
        if not expected:
            return True
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return False
        token = header[len("Bearer "):].strip()
        return hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))

    def _read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"ok": False, "error": "Invalid Content-Length", "error_code": "BAD_REQUEST"}, close=True)
            return None
        if length < 0 or length > MAX_HTTP_BODY_BYTES:
            self._send_json(413, {"ok": False, "error": "Payload too large", "error_code": "LIMIT_EXCEEDED"}, close=True)
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"), parse_constant=protocol._reject_constant)
        except Exception:
            self._send_json(400, {"ok": False, "error": "Invalid JSON body", "error_code": "BAD_JSON"})
            return None
        if not isinstance(payload, dict):
            self._send_json(400, {"ok": False, "error": "JSON body must be an object", "error_code": "BAD_REQUEST"})
            return None
        return payload

    def _route_preview(self, path):
        prefix = "/v1/preview/"
        if not path.startswith(prefix):
            return None
        rest = path[len(prefix):]
        if not rest:
            return None
        if "/" not in rest:
            return rest, "", True
        tok, subpath = rest.split("/", 1)
        return (tok, subpath, False) if tok else None

    def _preview_origin_ok(self):
        """Require same-origin ``Origin`` header on preview POST callbacks (matches ``web_preview_server``)."""
        if not self._host_ok():
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return False
        pu = urllib.parse.urlparse(origin)
        netloc = (pu.netloc or "").strip().lower()
        host = (self.headers.get("Host") or "").strip().lower()
        if self.server.bind_loopback:
            port = self.server.server_address[1]
            return origin.rstrip("/").lower() in {
                f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}",
            }
        return bool(host and netloc == host and pu.scheme in {"http", "https"})

    def _serve_confined_file(self, base_dir, raw_rel):
        rel = urllib.parse.unquote(str(raw_rel or "")).lstrip("/")
        if not rel or "\\" in rel or "\x00" in rel:
            self._send_json(400, {"ok": False, "error": "Invalid artifact path", "error_code": "BAD_REQUEST"})
            return
        parts = [seg for seg in rel.split("/") if seg]
        if not parts or any(seg in {".", ".."} or ":" in seg for seg in parts):
            self._send_json(400, {"ok": False, "error": "Invalid artifact path", "error_code": "BAD_REQUEST"})
            return
        root = Path(base_dir).resolve()
        cur = root
        for seg in parts:
            cur = cur / seg
            if cur.is_symlink() or getattr(cur, "is_junction", lambda: False)():
                self._send_json(404, {"ok": False, "error": "Artifact not found", "error_code": "NOT_FOUND"})
                return
        cand = cur.resolve()
        if not cand.is_relative_to(root) or not cand.is_file():
            self._send_json(404, {"ok": False, "error": "Artifact not found", "error_code": "NOT_FOUND"})
            return
        size = cand.stat().st_size
        if size > MAX_DOWNLOAD_BYTES:
            self._send_json(413, {"ok": False, "error": "Artifact exceeds download cap", "error_code": "LIMIT_EXCEEDED"})
            return
        ctype = mimetypes.guess_type(cand.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        with cand.open("rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def _health_payload(self):
        info = self.server.pool.health()
        pool_rss = float(info.get("total_rss_mb") or 0.0)
        session_rss = 0.0
        codex_rss = 0.0
        sup_rss = float(self_rss_mb() or 0.0)
        minimal = {
            "status": info.get("status", "degraded"),
            "mode": self.server.mode,
            "workers_alive": info.get("workers_alive", 0),
            "workers_starting": info.get("workers_starting", 0),
            "workers_idle": info.get("workers_idle", 0),
            "min_workers": info.get("min_workers", info.get("workers_target", 0)),
            "pool_rss_mb": round(pool_rss, 2),
            "supervisor_rss_mb": round(sup_rss, 2),
            "max_worker_rss_mb": float(info.get("max_worker_rss_mb") or 0.0),
            "hard_worker_rss_mb": float(info.get("hard_worker_rss_mb") or 0.0),
            "max_total_rss_mb": float(info.get("max_total_rss_mb") or 0.0),
            "jobs_queued_for_memory": int(info.get("jobs_queued_for_memory") or 0),
        }
        if info.get("last_boot_error"):
            minimal["last_boot_error"] = info["last_boot_error"]
        if self.server.sessions is not None:
            s_info = self.server.sessions.status()
            session_rss = float(s_info.get("total_session_rss_mb") or 0.0)
            codex_info = s_info.get("codex") or {}
            codex_rss = float(codex_info.get("rss_mb") or 0.0)
            minimal["active_sessions"] = s_info.get("active_sessions", 0)
            minimal["sessions_rss_mb"] = round(session_rss, 2)
            minimal["agent_available"] = bool(codex_info.get("available"))
            minimal["agent_running"] = bool(codex_info.get("running"))
            minimal["codex_rss_mb"] = round(codex_rss, 2)
        minimal["total_rss_mb"] = round(pool_rss + session_rss + codex_rss + sup_rss, 2)
        return minimal

    def do_HEAD(self):
        if not self._host_ok():
            self._send_json(403, {"ok": False, "error": "Invalid Host header", "error_code": "FORBIDDEN"}, close=True)
            return
        path = self.path.split("?", 1)[0]
        prev = self._route_preview(path)
        if prev is not None and self.server.sessions is not None:
            tok, subpath, needs_slash = prev
            site = self.server.sessions.get_preview(tok)
            if site is None:
                self._send_json(404, {"ok": False, "error": "Preview not found", "error_code": "NOT_FOUND"})
                return
            if needs_slash:
                self.send_response(302)
                self.send_header("Location", f"/v1/preview/{tok}/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            site.serve_http(self, subpath, head=True)
            return
        self._send_json(405, {"ok": False, "error": "Method not allowed", "error_code": "METHOD_NOT_ALLOWED"})

    def do_GET(self):
        if not self._host_ok():
            self._send_json(403, {"ok": False, "error": "Invalid Host header", "error_code": "FORBIDDEN"}, close=True)
            return
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            code = 503 if self.server._closing else 200
            self._send_json(code, {"status": "stopping" if self.server._closing else "alive", "mode": self.server.mode})
            return
        if path in ("/health", "/readyz"):
            minimal = self._health_payload()
            code = 200 if minimal["status"] == "ready" else 503
            self._send_json(code, minimal)
            return
        prev = self._route_preview(path)
        if prev is not None:
            if self.server.sessions is None:
                self._send_json(404, {"ok": False, "error": "Preview not enabled", "error_code": "NOT_FOUND"})
                return
            tok, subpath, needs_slash = prev
            site = self.server.sessions.get_preview(tok)
            if site is None:
                self._send_json(404, {"ok": False, "error": "Preview not found", "error_code": "NOT_FOUND"})
                return
            if needs_slash:
                self.send_response(302)
                self.send_header("Location", f"/v1/preview/{tok}/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            site.serve_http(self, subpath, head=False)
            return
        if not self._authorized():
            self._send_json(401, {"ok": False, "error": "Unauthorized", "error_code": "UNAUTHORIZED"})
            return
        if path == "/capabilities":
            routes = list(ROUTES.keys()) + ["/healthz", "/readyz", "/v1/jobs", "/v1/jobs/{job_id}/cancel",
                                            "/v1/jobs/{job_id}/files/{name}", "/v1/openapi.json", "/v1/catalog"]
            if self.server.sessions is not None:
                routes.extend([
                    "/v1/sessions", "/v1/sessions/{id}", "/v1/sessions/{id}/chat",
                    "/v1/sessions/{id}/tool", "/v1/sessions/{id}/export", "/v1/sessions/{id}/save",
                    "/v1/sessions/{id}/preview/refresh", "/v1/sessions/{id}/events",
                    "/v1/sessions/{id}/files/{name}", "/v1/preview/{token}/",
                ])
            body = {"ok": True, "mode": self.server.mode, "routes": sorted(routes), "pool": self.server.pool.health()}
            if self.server.sessions is not None:
                body["sessions"] = self.server.sessions.status()
            self._send_json(200, body)
            return
        if path == "/v1/openapi.json":
            self._send_json(200, build_openapi_schema(ROUTES))
            return
        if path == "/v1/catalog":
            qs = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            q = (qs.get("q") or [""])[0]
            try:
                lim = max(1, min(50, int((qs.get("limit") or ["8"])[0])))
            except ValueError:
                self._send_json(400, {"ok": False, "error": "Invalid limit parameter", "error_code": "BAD_REQUEST"})
                return
            from angelo_agent.agent_catalog_ux import search_action_catalog
            self._send_json(200, search_action_catalog(query=q, limit=lim))
            return
        if path == "/v1/sessions":
            if self.server.sessions is None:
                self._send_json(404, {"ok": False, "error": "Sessions not configured", "error_code": "NOT_FOUND"})
                return
            self._send_json(200, {
                "ok": True,
                "sessions": self.server.sessions.list_summaries(),
                "status": self.server.sessions.status(),
            })
            return
        if path.startswith("/v1/sessions/"):
            if self.server.sessions is None:
                self._send_json(404, {"ok": False, "error": "Sessions not configured", "error_code": "NOT_FOUND"})
                return
            rest = path[len("/v1/sessions/"):].strip("/")
            parts = [pt for pt in rest.split("/") if pt]
            if not parts:
                self._send_json(404, {"ok": False, "error": f"Unknown route: {path}", "error_code": "NOT_FOUND"})
                return
            sess = self.server.sessions.get(parts[0])
            if len(parts) >= 3 and parts[1] == "files":
                ws_dir = (
                    sess.session_dir if sess is not None
                    else (self.server.sessions.get_workspace_dir(parts[0])
                          if hasattr(self.server.sessions, "get_workspace_dir") else None)
                )
                if ws_dir is None:
                    self._send_json(404, {"ok": False, "error": "Session not found", "error_code": "NOT_FOUND"})
                    return
                self._serve_confined_file(ws_dir, "/".join(parts[2:]))
                return
            if sess is None:
                self._send_json(404, {"ok": False, "error": "Session not found", "error_code": "NOT_FOUND"})
                return
            if len(parts) == 1:
                self._send_json(200, {"ok": True, "session": sess.summary(), "scene": sess.state()})
                return
            if len(parts) == 2 and parts[1] == "events":
                try:
                    last_id = int((self.headers.get("Last-Event-ID") or "0").strip() or "0")
                except ValueError:
                    last_id = 0
                sess.stream_sse(self, max_wait_s=60.0, last_event_id=last_id)
                return
            self._send_json(404, {"ok": False, "error": f"Unknown route: {path}", "error_code": "NOT_FOUND"})
            return
        if path.startswith("/v1/jobs/"):
            rest = path[len("/v1/jobs/"):].strip("/")
            parts = [pt for pt in rest.split("/") if pt]
            if len(parts) == 2 and parts[1] == "events":
                jid = parts[0]
                snap = self.server.jobs.snapshot(jid)
                if snap is None:
                    self._send_json(404, {"ok": False, "error": "Job not found", "error_code": "NOT_FOUND"})
                    return
                self.close_connection = True
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                self.server.jobs.stream_sse(jid, self.wfile, max_wait_s=60.0)
                return
            if len(parts) == 3 and parts[1] == "files":
                jid = parts[0]
                snap = self.server.jobs.snapshot(jid)
                job_dir = None
                if isinstance(snap, dict) and isinstance(snap.get("result"), dict):
                    job_dir = snap["result"].get("job_dir")
                if not job_dir:
                    cand_dir = (self.server.pool.workspace_root / f"job-{jid}").resolve()
                    if cand_dir.is_relative_to(self.server.pool.workspace_root) and cand_dir.is_dir():
                        job_dir = str(cand_dir)
                if not job_dir:
                    self._send_json(404, {"ok": False, "error": "Job workspace not found", "error_code": "NOT_FOUND"})
                    return
                self._serve_confined_file(job_dir, parts[2])
                return
            if len(parts) == 1:
                snap = self.server.jobs.snapshot(parts[0])
                if snap is None:
                    self._send_json(404, {"ok": False, "error": "Job not found", "error_code": "NOT_FOUND"})
                else:
                    self._send_json(200, snap)
                return
            self._send_json(404, {"ok": False, "error": f"Unknown route: {path}", "error_code": "NOT_FOUND"})
            return
        self._send_json(404, {"ok": False, "error": f"Unknown route: {path}", "error_code": "NOT_FOUND"})

    def do_DELETE(self):
        if not self._host_ok():
            self._send_json(403, {"ok": False, "error": "Invalid Host header", "error_code": "FORBIDDEN"}, close=True)
            return
        if not self._authorized():
            self._send_json(401, {"ok": False, "error": "Unauthorized", "error_code": "UNAUTHORIZED"}, close=True)
            return
        ok_csrf, csrf_msg = self._csrf_ok(require_json=False)
        if not ok_csrf:
            self._send_json(403, {"ok": False, "error": csrf_msg, "error_code": "FORBIDDEN"}, close=True)
            return
        path, _, raw_qs = self.path.partition("?")
        qs = urllib.parse.parse_qs(raw_qs) if raw_qs else {}
        keep_ws = (qs.get("keep_workspace") or ["0"])[0].strip().lower() in {"1", "true", "yes"}
        if path.startswith("/v1/sessions/") and self.server.sessions is not None:
            sid = path[len("/v1/sessions/"):].strip("/")
            if "/" not in sid and sid:
                closed = self.server.sessions.close_session(sid, remove_workspace=not keep_ws)
                if not closed:
                    self._send_json(404, {"ok": False, "error": "Session not found", "error_code": "NOT_FOUND"})
                    return
                self._send_json(200, {"ok": True, "session_id": sid, "closed": True, "workspace_kept": keep_ws})
                return
        self._send_json(404, {"ok": False, "error": f"Unknown route: {path}", "error_code": "NOT_FOUND"})

    def _send_pool_error(self, exc):
        code = getattr(exc, "code", "WORKER_ERROR")
        status = (
            413 if code == "PAYLOAD_TOO_LARGE"
            else 400 if code == "INVALID_INPUT"
            else 507 if code == "MEMORY_LIMIT_EXCEEDED"
            else 503 if code in {"POOL_BUSY", "POOL_CLOSED"}
            else 504
        )
        body = {"ok": False, "error": str(exc), "error_code": code}
        if code == "MEMORY_LIMIT_EXCEEDED":
            body["retryable"] = False
            body["recovery_hint"] = (
                "Reduce mesh triangle count or resolution, or raise --hard-worker-rss-mb / "
                "ANGELO_SERVER_HARD_WORKER_RSS_MB."
            )
        elif code == "POOL_BUSY":
            body["retryable"] = True
            body["retry_after_seconds"] = 5
        self._send_json(status, body)

    def _handle_session_post(self, path):
        if self.server.sessions is None:
            self._send_json(404, {"ok": False, "error": "Sessions not configured", "error_code": "NOT_FOUND"}, close=True)
            return
        payload = self._read_json_body()
        if payload is None:
            return
        if path == "/v1/sessions":
            if bool(payload.get("agent", False)) and self.server.mode == "stateless":
                self._send_json(403, {
                    "ok": False,
                    "error": "Agentic sessions are disabled when server runs in stateless mode (use --mode both or agent, or pass agent=false)",
                    "error_code": "AGENT_DISABLED",
                })
                return
            try:
                sess = self.server.sessions.create(payload)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc), "error_code": "BAD_REQUEST"})
                return
            except ServerPoolError as exc:
                self._send_pool_error(exc)
                return
            except RuntimeError as exc:
                self._send_json(429, {"ok": False, "error": str(exc), "error_code": "LIMIT_EXCEEDED"})
                return
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc), "error_code": "INTERNAL_ERROR"})
                return
            self._send_json(201, {"ok": True, "session": sess.summary()})
            return

        rest = path[len("/v1/sessions/"):].strip("/")
        parts = [pt for pt in rest.split("/") if pt]
        if len(parts) < 2:
            self._send_json(404, {"ok": False, "error": f"Unknown route: {path}", "error_code": "NOT_FOUND"})
            return
        sess = self.server.sessions.get(parts[0])
        if sess is None:
            self._send_json(404, {"ok": False, "error": "Session not found", "error_code": "NOT_FOUND"})
            return
        action = "/".join(parts[1:])
        if action == "chat":
            if self.server.mode == "stateless" or not sess.enable_agent:
                self._send_json(403, {
                    "ok": False, "error": "Agent chat is disabled for this session/server mode",
                    "error_code": "AGENT_DISABLED",
                })
                return
            prompt = str(payload.get("prompt") or "").strip()
            if not prompt:
                self._send_json(400, {"ok": False, "error": "prompt is required", "error_code": "BAD_REQUEST"})
                return
            if len(prompt) > MAX_PROMPT_CHARS:
                self._send_json(413, {
                    "ok": False, "error": f"Prompt exceeds {MAX_PROMPT_CHARS} characters",
                    "error_code": "LIMIT_EXCEEDED",
                })
                return
            try:
                timeout_s = float(payload.get("timeout_seconds") or 240.0)
                out = sess.chat(prompt, model=str(payload.get("model") or ""), timeout=max(1.0, min(600.0, timeout_s)))
            except SessionBusyError as exc:
                self._send_json(409, {"ok": False, "error": str(exc), "error_code": "SESSION_BUSY"})
                return
            except TimeoutError as exc:
                self._send_json(504, {"ok": False, "error": str(exc), "error_code": "AGENT_TIMEOUT"})
                return
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc), "error_code": "AGENT_ERROR"})
                return
            out["preview_url"] = sess.summary().get("preview_url")
            self._send_json(200 if out.get("ok") else 422, out)
            return
        if action == "tool":
            tool_name = str(payload.get("tool") or "").strip()
            if not tool_name:
                self._send_json(400, {"ok": False, "error": "tool is required", "error_code": "BAD_REQUEST"})
                return
            args_obj = payload.get("arguments")
            if args_obj is not None and not isinstance(args_obj, dict):
                self._send_json(400, {"ok": False, "error": "arguments must be a JSON object", "error_code": "BAD_REQUEST"})
                return
            try:
                out = sess.run_tool(
                    tool_name, args_obj or {},
                    refresh_preview=bool(payload.get("refresh_preview", True)),
                )
            except ServerPoolError as exc:
                self._send_pool_error(exc)
                return
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc), "error_code": "INTERNAL_ERROR"})
                return
            out = dict(out)
            out["preview_url"] = sess.summary().get("preview_url")
            out["preview_version"] = sess.summary().get("preview_version")
            self._send_json(200 if out.get("ok") else 422, out)
            return
        if action == "export":
            try:
                target = payload.get("target")
                out = sess.export(
                    export_format=str(payload.get("export_format") or ("AUTO" if target else "GLB")),
                    output_path=payload.get("output_path"),
                    target=target,
                    selection_only=bool(payload.get("selection_only", False)),
                )
            except ServerPoolError as exc:
                self._send_pool_error(exc)
                return
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc), "error_code": "INTERNAL_ERROR"})
                return
            if isinstance(out, dict) and out.get("ok") and isinstance(out.get("result"), dict):
                rel = out["result"].get("relative_path")
                if rel:
                    encoded_rel = "/".join(urllib.parse.quote(seg, safe="") for seg in str(rel).split("/") if seg)
                    out = dict(out, result=dict(
                        out["result"],
                        download_url=f"/v1/sessions/{sess.session_id}/files/{encoded_rel}",
                        workspace_retention="deleted_on_close_unless_keep_workspace",
                    ))
            self._send_json(200 if out.get("ok") else 422, out)
            return
        if action == "save":
            try:
                out = sess.save(output_path=payload.get("output_path"))
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc), "error_code": "INTERNAL_ERROR"})
                return
            self._send_json(200 if out.get("ok") else 422, out)
            return
        if action == "preview/refresh":
            try:
                res = sess.refresh_preview(force=bool(payload.get("force", True)))
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc), "error_code": "INTERNAL_ERROR"})
                return
            self._send_json(200, {"ok": True, "preview": res, "session": sess.summary()})
            return
        self._send_json(404, {"ok": False, "error": f"Unknown route: {path}", "error_code": "NOT_FOUND"})

    def do_POST(self):
        if not self._host_ok():
            self._send_json(403, {"ok": False, "error": "Invalid Host header", "error_code": "FORBIDDEN"}, close=True)
            return
        path = self.path.split("?", 1)[0]
        prev = self._route_preview(path)
        if prev is not None:
            if self.server.sessions is None:
                self._send_json(404, {"ok": False, "error": "Preview not enabled", "error_code": "NOT_FOUND"}, close=True)
                return
            if not self._preview_origin_ok():
                self._send_json(403, {"ok": False, "error": "Cross-origin preview POST forbidden", "error_code": "FORBIDDEN"}, close=True)
                return
            tok, subpath, _needs_slash = prev
            site = self.server.sessions.get_preview(tok)
            if site is None:
                self._send_json(404, {"ok": False, "error": "Preview not found", "error_code": "NOT_FOUND"}, close=True)
                return
            site.receive_http(self, subpath)
            return
        if not self._authorized():
            self._send_json(401, {"ok": False, "error": "Unauthorized", "error_code": "UNAUTHORIZED"}, close=True)
            return
        ok_csrf, csrf_msg = self._csrf_ok(require_json=True)
        if not ok_csrf:
            self._send_json(403, {"ok": False, "error": csrf_msg, "error_code": "FORBIDDEN"}, close=True)
            return
        if path == "/v1/sessions" or path.startswith("/v1/sessions/"):
            self._handle_session_post(path)
            return
        if path.startswith("/v1/jobs/"):
            rest = path[len("/v1/jobs/"):].strip("/")
            parts = [pt for pt in rest.split("/") if pt]
            if len(parts) == 2 and parts[1] == "cancel":
                try:
                    clen = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    clen = 0
                if 0 < clen <= 4096:
                    self.rfile.read(clen)
                snap = self.server.jobs.cancel_job(parts[0])
                if snap is None:
                    self._send_json(404, {"ok": False, "error": "Job not found", "error_code": "NOT_FOUND"}, close=(clen > 4096))
                    return
                self._send_json(200, snap, close=(clen > 4096))
                return
            self._send_json(404, {"ok": False, "error": f"Unknown route: {path}", "error_code": "NOT_FOUND"}, close=True)
            return
        is_async_submit = (path == "/v1/jobs")
        op = ROUTES.get(path) if not is_async_submit else None
        if not is_async_submit and op is None:
            self._send_json(404, {"ok": False, "error": f"Unknown route: {path}", "error_code": "NOT_FOUND"}, close=True)
            return
        payload = self._read_json_body()
        if payload is None:
            return
        raw_timeout = payload.get("timeout_seconds")
        req_timeout = None
        if raw_timeout is not None:
            if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)):
                self._send_json(400, {"ok": False, "error": "timeout_seconds must be a positive number", "error_code": "BAD_REQUEST"})
                return
            req_timeout = float(raw_timeout)
            if not math.isfinite(req_timeout) or req_timeout <= 0.0:
                self._send_json(400, {"ok": False, "error": "timeout_seconds must be finite and positive", "error_code": "BAD_REQUEST"})
                return
            req_timeout = min(req_timeout, float(self.server.pool.job_timeout))
        cleanup_dir = bool(payload.get("cleanup_job_dir", False))
        if is_async_submit:
            job_op = str(payload.get("op") or "scene_program")
            if job_op not in set(ROUTES.values()):
                self._send_json(400, {"ok": False, "error": f"Unknown async op: {job_op}", "error_code": "BAD_REQUEST"})
                return
            raw_jp = payload.get("payload")
            if raw_jp is not None and not isinstance(raw_jp, dict):
                self._send_json(400, {"ok": False, "error": "'payload' must be a JSON object", "error_code": "BAD_REQUEST"})
                return
            job_payload = raw_jp if isinstance(raw_jp, dict) else payload
            try:
                if job_op == "geonodes_recook":
                    job_op = "scene_program"
                    job_payload = build_geonodes_recook_payload(job_payload)
                snap = self.server.jobs.submit(job_op, job_payload, timeout=req_timeout, cleanup_job_dir=cleanup_dir)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc), "error_code": "BAD_REQUEST"})
                return
            except AsyncJobOverloadError as exc:
                self._send_json(429, {"ok": False, "error": str(exc), "error_code": "QUEUE_FULL"})
                return
            self._send_json(202, snap)
            return
        is_recook = (op == "geonodes_recook")
        raw_recook_params = dict(payload.get("params") or {}) if (is_recook and isinstance(payload.get("params"), dict)) else {}
        accept_hdr = (self.headers.get("Accept") or "").lower()
        resp_fmt = str(payload.get("response_format") or "").strip().lower()
        want_raw_glb = is_recook and (
            resp_fmt == "glb"
            or ("model/gltf-binary" in accept_hdr and "application/json" not in accept_hdr)
            or ("application/octet-stream" in accept_hdr and "application/json" not in accept_hdr)
        )
        if is_recook:
            try:
                op = "scene_program"
                payload = build_geonodes_recook_payload(payload)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc), "error_code": "BAD_REQUEST"})
                return
        deferred_cleanup = is_recook and cleanup_dir
        out = None
        try:
            out = self.server.pool.submit(op, payload, timeout=req_timeout, cleanup_job_dir=(False if deferred_cleanup else cleanup_dir))
        except ServerPoolError as exc:
            self._send_pool_error(exc)
            return
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc), "error_code": "INTERNAL_ERROR"})
            return
        try:
            if is_recook and out.get("ok"):
                out = dict(out)
                out["params_updated"] = sorted(str(k) for k in raw_recook_params.keys())
                glb_p = self._resolve_recook_glb(out)
                if glb_p is not None:
                    size = glb_p.stat().st_size
                    if want_raw_glb:
                        if size > MAX_DOWNLOAD_BYTES:
                            self._send_json(413, {"ok": False, "error": "Artifact exceeds download cap", "error_code": "LIMIT_EXCEEDED"})
                            return
                        self._send_binary(
                            200, glb_p.read_bytes(), "model/gltf-binary",
                            extra_headers={"X-Angelo-Job-Id": str(out.get("job_id") or "")},
                        )
                        return
                    out["glb_path"] = str(glb_p)
                    out["glb_bytes"] = size
                    if bool(payload.get("return_glb_b64", True)) and size <= 16 * 1024 * 1024:
                        out["glb_b64"] = base64.b64encode(glb_p.read_bytes()).decode("ascii")
            if not out.get("ok") and op == "scene_program":
                try:
                    from angelo_agent.agent_catalog_ux import format_self_healing_error
                    ops_list = (payload.get("program") or {}).get("operations") or []
                    first_k = ops_list[0].get("kind", "") if ops_list and isinstance(ops_list[0], dict) else ""
                    first_p = ops_list[0].get("parameters") if ops_list and isinstance(ops_list[0], dict) else None
                    out["recovery_hint"] = format_self_healing_error(first_k, str(out.get("error", "")), first_p)
                except Exception:
                    pass
            self._send_json(200 if out.get("ok") else 422, out)
        finally:
            if deferred_cleanup and isinstance(out, dict):
                jd = out.get("job_dir") or (out.get("result") or {}).get("job_dir")
                if jd:
                    ws_root = Path(self.server.pool.workspace_root).resolve()
                    cand_dir = Path(jd).resolve()
                    if cand_dir != ws_root and cand_dir.is_relative_to(ws_root):
                        shutil.rmtree(cand_dir, ignore_errors=True)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Angelo headless HTTP server (stateless compute + agentic Codex sessions + live Three.js preview)")
    parser.add_argument("--binary", required=True, help="Path to Angelo headless executable")
    parser.add_argument("--host", default=os.environ.get("ANGELO_SERVER_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("ANGELO_SERVER_PORT", "8420")))
    parser.add_argument("--mode", choices=sorted(VALID_SERVER_MODES),
                        default=os.environ.get("ANGELO_SERVER_MODE", "both").strip().lower())
    parser.add_argument("--workers", type=int, default=int(os.environ.get("ANGELO_SERVER_WORKERS", "2")))
    raw_min = os.environ.get("ANGELO_SERVER_MIN_WORKERS", "").strip()
    parser.add_argument("--min-workers", type=int, default=int(raw_min) if raw_min else None,
                        help="Minimum always-warm stateless workers (0 = lazy scale-to-zero RAM)")
    parser.add_argument("--worker-idle-seconds", type=float,
                        default=float(os.environ.get("ANGELO_SERVER_IDLE_SECONDS", "0")))
    parser.add_argument("--max-worker-rss-mb", type=float,
                        default=float(os.environ.get("ANGELO_SERVER_MAX_WORKER_RSS_MB", str(DEFAULT_MAX_WORKER_RSS_MB))))
    parser.add_argument("--hard-worker-rss-mb", type=float,
                        default=float(os.environ.get("ANGELO_SERVER_HARD_WORKER_RSS_MB", str(DEFAULT_HARD_WORKER_RSS_MB))),
                        help="Hard in-flight RSS limit (MiB) per worker; kills runaway worker mid-job (0 = disabled)")
    parser.add_argument("--max-total-rss-mb", type=float,
                        default=float(os.environ.get("ANGELO_SERVER_MAX_TOTAL_RSS_MB", str(DEFAULT_MAX_TOTAL_RSS_MB))),
                        help="Queue additional concurrent jobs when combined live worker RSS reaches this MiB cap (0 = disabled)")
    parser.add_argument("--workspace", default=os.environ.get("ANGELO_SERVER_WORKSPACE"))
    parser.add_argument("--job-timeout", type=float, default=300.0)
    parser.add_argument("--max-jobs-per-worker", type=int, default=64)
    parser.add_argument("--allow-input-root", action="append", default=[])
    parser.add_argument("--auth-token", default=os.environ.get("ANGELO_SERVER_AUTH_TOKEN", ""))
    parser.add_argument("--allow-unauthenticated", action="store_true",
                        default=os.environ.get("ANGELO_SERVER_ALLOW_UNAUTHENTICATED", "") == "1")
    parser.add_argument("--codex-binary", default=os.environ.get("ANGELO_SERVER_CODEX_BINARY", ""))
    parser.add_argument("--agent-provider", default=os.environ.get("ANGELO_AGENT_PROVIDER", "auto"))
    parser.add_argument("--agent-model", default=os.environ.get("ANGELO_AGENT_MODEL", ""))
    parser.add_argument("--agent-base-url", default=os.environ.get("ANGELO_AGENT_BASE_URL", ""))
    parser.add_argument("--agent-idle-seconds", type=float,
                        default=float(os.environ.get("ANGELO_AGENT_IDLE_SECONDS", str(DEFAULT_AGENT_IDLE_SECONDS))))
    parser.add_argument("--max-sessions", type=int,
                        default=int(os.environ.get("ANGELO_SERVER_MAX_SESSIONS", str(DEFAULT_MAX_SESSIONS))))
    parser.add_argument("--session-idle-seconds", type=float,
                        default=float(os.environ.get("ANGELO_SERVER_SESSION_IDLE_SECONDS", str(DEFAULT_SESSION_IDLE_SECONDS))))
    return parser.parse_args(argv)


def serve(args):
    non_loopback = not _is_loopback_host(args.host)
    try:
        clean_token = _validate_auth_token(args.auth_token, non_loopback=non_loopback)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    if non_loopback and not clean_token and not getattr(args, "allow_unauthenticated", False):
        raise SystemExit(
            "Refusing to bind non-loopback host without --auth-token / ANGELO_SERVER_AUTH_TOKEN "
            "(pass --allow-unauthenticated to explicitly opt out)."
        )
    mode = str(getattr(args, "mode", "both") or "both").strip().lower()
    min_workers = getattr(args, "min_workers", None)
    if min_workers is None and mode == "agent":
        min_workers = 0
    pool = ServerWorkerPool(
        binary=args.binary,
        workers=args.workers,
        min_workers=min_workers,
        worker_idle_seconds=getattr(args, "worker_idle_seconds", 0.0),
        max_worker_rss_mb=getattr(args, "max_worker_rss_mb", DEFAULT_MAX_WORKER_RSS_MB),
        hard_worker_rss_mb=getattr(args, "hard_worker_rss_mb", DEFAULT_HARD_WORKER_RSS_MB),
        max_total_rss_mb=getattr(args, "max_total_rss_mb", DEFAULT_MAX_TOTAL_RSS_MB),
        workspace_root=args.workspace,
        allowed_input_roots=args.allow_input_root,
        job_timeout=args.job_timeout,
        max_jobs_per_worker=args.max_jobs_per_worker,
    )
    sessions = None
    httpd = None
    try:
        pool.start()
        codex_rt = None
        if mode in {"agent", "both"}:
            codex_rt = SharedCodexRuntime(
                codex_binary=getattr(args, "codex_binary", "") or None,
                binary_hint=args.binary,
                provider=getattr(args, "agent_provider", "auto"),
                model=getattr(args, "agent_model", ""),
                base_url=getattr(args, "agent_base_url", ""),
                idle_seconds=getattr(args, "agent_idle_seconds", DEFAULT_AGENT_IDLE_SECONDS),
            )
        sessions = HeadlessSessionManager(
            binary=args.binary,
            workspace_root=pool.workspace_root,
            allowed_input_roots=args.allow_input_root,
            codex_runtime=codex_rt,
            allow_agent=(mode in {"agent", "both"}),
            max_sessions=getattr(args, "max_sessions", DEFAULT_MAX_SESSIONS),
            session_idle_seconds=getattr(args, "session_idle_seconds", DEFAULT_SESSION_IDLE_SECONDS),
            max_worker_rss_mb=getattr(args, "max_worker_rss_mb", DEFAULT_MAX_WORKER_RSS_MB),
            hard_worker_rss_mb=getattr(args, "hard_worker_rss_mb", DEFAULT_HARD_WORKER_RSS_MB),
            job_timeout=args.job_timeout,
        )
        httpd = AngeloHTTPServer(
            (args.host, args.port), pool, auth_token=clean_token, mode=mode, sessions=sessions,
        )
        stop_event = threading.Event()

        def _stop(_sig, _frame):
            stop_event.set()
            threading.Thread(target=httpd.shutdown, daemon=True).start()

        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, _stop)
            signal.signal(signal.SIGINT, _stop)
        httpd.serve_forever()
    finally:
        if httpd is not None:
            httpd.server_close()
        if sessions is not None:
            sessions.close()
        pool.close()


def main(argv=None):
    serve(parse_args(argv))


if __name__ == "__main__":
    main()
