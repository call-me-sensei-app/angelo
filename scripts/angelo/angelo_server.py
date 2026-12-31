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
import time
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

from angelo_agent import (  # noqa: E402
    cas_chunk_sync,
    external_cli_protocol as protocol,
    frame_store,
    server_gateway_auth,
    server_v320_routes,
)
from angelo_agent.headless_main import self_rss_mb  # noqa: E402
from angelo_agent.server_agent import (  # noqa: E402
    CheckpointInvalidError,
    DEFAULT_AGENT_IDLE_SECONDS,
    DEFAULT_MAX_SESSIONS,
    DEFAULT_SESSION_IDLE_SECONDS,
    HeadlessSessionManager,
    MAX_PROMPT_CHARS,
    SessionBusyError,
    SessionCapacityError,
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
MAX_UPLOAD_BYTES = 256 * 1024 * 1024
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
    "/v1/bake-maps": "bake_maps",
    "/v1/fluid-sim": "fluid_sim",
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

    def __init__(self, server_address, pool, auth_token="", *, mode="both", sessions=None,
                 allow_request_agent_token=False):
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
        self.allow_request_agent_token = bool(allow_request_agent_token)
        ws_root = Path(getattr(pool, "workspace_root", Path.cwd())).resolve()
        self.max_upload_bytes = MAX_UPLOAD_BYTES
        self.cas_store = cas_chunk_sync.CasChunkStore(ws_root / "_cas_chunks")
        self.frame_store = frame_store.FrameStore(ws_root / "_frame_store")
        self._conform_engines = {}
        self._conform_lock = threading.Lock()
        self._uploads_lock = threading.Lock()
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

    def _send_json(self, status, payload, *, close=False, extra_headers=None):
        if close:
            self.close_connection = True
        body = json.dumps(payload, allow_nan=False).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for hk, hv in (extra_headers or {}).items():
            if hv:
                self.send_header(str(hk), str(hv))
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
        if (self.headers.get("Transfer-Encoding") or "").strip():
            self._send_json(411, {"ok": False, "error": "Chunked Transfer-Encoding requires Content-Length", "error_code": "LENGTH_REQUIRED"}, close=True)
            return None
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
            gpu_info = s_info.get("gpu_pool") if isinstance(s_info.get("gpu_pool"), dict) else None
            gpu_rss = 0.0
            if gpu_info is not None:
                for rep in gpu_info.get("replicas") or ():
                    val = rep.get("rss_mb") if isinstance(rep, dict) else None
                    if isinstance(val, (int, float)):
                        gpu_rss += float(val)
            minimal["active_sessions"] = s_info.get("active_sessions", 0)
            minimal["parked_sessions"] = s_info.get("parked_sessions", 0)
            minimal["parked_bytes"] = s_info.get("parked_bytes", 0)
            minimal["cpu_author"] = bool(s_info.get("cpu_author", False))
            minimal["park_on_idle"] = bool(s_info.get("park_on_idle", False))
            minimal["sessions_rss_mb"] = round(session_rss, 2)
            minimal["agent_available"] = bool(codex_info.get("available"))
            minimal["agent_running"] = bool(codex_info.get("running"))
            minimal["codex_rss_mb"] = round(codex_rss, 2)
            if gpu_info is not None:
                minimal["gpu_pool"] = {
                    "gpu_slots": gpu_info.get("gpu_slots", 0),
                    "active_gpu_renders": gpu_info.get("active_gpu_renders", 0),
                    "max_gpu_sessions": gpu_info.get("max_gpu_sessions", 0),
                    "warm_gpu_workers": gpu_info.get("warm_gpu_workers", 0),
                    "total_gpu_renders": gpu_info.get("total_gpu_renders", 0),
                    "scene_cache_hits": gpu_info.get("scene_cache_hits", 0),
                    "crashes_isolated": gpu_info.get("crashes_isolated", 0),
                    "gpu_rss_mb": round(gpu_rss, 2),
                }
            minimal["total_rss_mb"] = round(pool_rss + session_rss + codex_rss + gpu_rss + sup_rss, 2)
        else:
            minimal["total_rss_mb"] = round(pool_rss + session_rss + codex_rss + sup_rss, 2)
        if getattr(self.server, "cas_store", None) is not None:
            cs = self.server.cas_store.stats()
            minimal["cas_chunks"] = int(cs.get("chunks") or 0)
            minimal["cas_dedup_hits"] = int(cs.get("dedup_hits") or 0)
        if getattr(self.server, "frame_store", None) is not None:
            fs = self.server.frame_store.stats()
            minimal["frame_store_entries"] = int(fs.get("entries") or 0)
            minimal["frame_store_bytes"] = int(fs.get("total_bytes") or 0)
            minimal["frame_store_hits"] = int(fs.get("hits") or 0)
        return minimal

    def _send_head_status(self, status):
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_HEAD(self):
        if not self._host_ok():
            self._send_json(403, {"ok": False, "error": "Invalid Host header", "error_code": "FORBIDDEN"}, close=True)
            return
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            self._send_head_status(503 if getattr(self.server, "_closing", False) else 200)
            return
        if path in {"/health", "/readyz"}:
            if getattr(self.server, "_closing", False):
                self._send_head_status(503)
                return
            st = self.server.pool.health().get("status")
            self._send_head_status(200 if st == "ready" else 503)
            return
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

    def _handle_pre_stop(self):
        peer = str((self.client_address[0] if self.client_address else "") or "")
        is_local = peer in {"127.0.0.1", "::1"}
        if not is_local and not self._authorized():
            self._send_json(401, {"ok": False, "error": "Unauthorized", "error_code": "UNAUTHORIZED"}, close=True)
            return
        self.server._closing = True
        summary = {"parked": 0, "skipped_busy": 0, "failed": 0}
        if self.server.sessions is not None:
            summary = self.server.sessions.park_all_active(deadline_s=6.0)
        self._send_json(200, {"ok": True, "stopping": True, **summary}, close=True)

    def do_GET(self):
        if not self._host_ok():
            self._send_json(403, {"ok": False, "error": "Invalid Host header", "error_code": "FORBIDDEN"}, close=True)
            return
        path = self.path.split("?", 1)[0]
        if path == "/pre-stop":
            self._handle_pre_stop()
            return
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
                                            "/v1/jobs/{job_id}/files/{name}", "/v1/openapi.json", "/v1/catalog",
                                            "/v1/uploads", "/v1/cas/missing", "/v1/cas/chunks/{sha256}",
                                            "/v1/cas/assemble", "/v1/frame-store/stats", "/v1/frame-store/clear",
                                            "/v1/conform", "/v1/conform/{project}/files/{name}"]
            if self.server.sessions is not None:
                routes.extend([
                    "/v1/sessions", "/v1/sessions/{id}", "/v1/sessions/{id}/chat",
                    "/v1/sessions/{id}/tool", "/v1/sessions/{id}/export", "/v1/sessions/{id}/save",
                    "/v1/sessions/{id}/park", "/v1/sessions/{id}/wake",
                    "/v1/sessions/{id}/preview/refresh", "/v1/sessions/{id}/events",
                    "/v1/sessions/{id}/files/{name}", "/v1/preview/{token}/",
                ])
            body = {
                "ok": True,
                "mode": self.server.mode,
                "routes": sorted(routes),
                "pool": self.server.pool.health(),
                "cas": self.server.cas_store.stats(),
                "frame_store": self.server.frame_store.stats(),
            }
            if self.server.sessions is not None:
                body["sessions"] = self.server.sessions.status()
            self._send_json(200, body)
            return
        if path == "/v1/frame-store/stats":
            server_v320_routes.handle_frame_store_stats(self)
            return
        if path.startswith("/v1/conform/"):
            rest = path[len("/v1/conform/"):].strip("/")
            parts = [pt for pt in rest.split("/") if pt]
            if len(parts) >= 3 and parts[1] == "files":
                server_v320_routes.handle_conform_file_get(self, parts[0], "/".join(parts[2:]))
                return
            self._send_json(404, {"ok": False, "error": f"Unknown route: {path}", "error_code": "NOT_FOUND"})
            return
        if path == "/v1/openapi.json":
            self._send_json(200, build_openapi_schema(ROUTES))
            return
        if path == "/v1/catalog":
            qs = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            q = (qs.get("q") or [""])[0]
            scope = str((qs.get("scope") or ["ACTION"])[0]).strip().upper()
            if scope not in ("ACTION", "TOOL", "NODE_TYPE", "FEATURE"):
                self._send_json(400, {"ok": False, "error": "Invalid scope parameter", "error_code": "BAD_REQUEST"})
                return
            fi_raw = str((qs.get("family_index") or [""])[0]).strip().lower()
            family_index = fi_raw in ("1", "true", "yes")
            inc_raw = str((qs.get("include_schema") or [""])[0]).strip().lower()
            include_schema = inc_raw in ("1", "true", "yes")
            category = (qs.get("category") or [None])[0]
            try:
                lim = max(1, min(50, int((qs.get("limit") or ["8"])[0])))
            except ValueError:
                self._send_json(400, {"ok": False, "error": "Invalid limit parameter", "error_code": "BAD_REQUEST"})
                return
            from angelo_agent.agent_catalog_ux import search_action_catalog
            from angelo_agent import mcp_tool_routing, v330_tools_registry
            cat_mode = str((qs.get("mode") or ["legacy"])[0]).strip().lower()
            comp_vals = qs.get("compact")
            compact_val = (str(comp_vals[0]).strip().lower() in ("1", "true", "yes")) if comp_vals else None
            if scope == "TOOL":
                tool_ctx = (mcp_tool_routing.mode_tool_catalog_context("headless", server_unified=True)
                            if cat_mode == "unified" else mcp_tool_routing.mode_tool_catalog_context("legacy", server_legacy=True))
            else:
                tool_ctx = None
            raw_queries = qs.get("queries")
            q_list = None
            if raw_queries:
                if len(raw_queries) == 1 and raw_queries[0].strip().startswith("["):
                    try:
                        parsed_q = json.loads(raw_queries[0])
                        if isinstance(parsed_q, list) and all(isinstance(x, str) and x.strip() for x in parsed_q):
                            q_list = [x.strip() for x in parsed_q[:8]]
                    except ValueError:
                        q_list = None
                else:
                    q_list = [x.strip() for x in raw_queries if isinstance(x, str) and x.strip()][:8]
            if q_list:
                batch_args = {"queries": q_list, "scope": scope, "limit": lim, "include_schema": include_schema}
                if category: batch_args["category"] = category
                if compact_val is not None: batch_args["compact"] = compact_val
                self._send_json(200, v330_tools_registry.execute_catalog_search(batch_args, tool_context=tool_ctx))
                return
            self._send_json(200, search_action_catalog(
                query=q, category=category, limit=lim, compact=compact_val, include_schema=include_schema,
                scope=scope, family_index=family_index, tool_context=tool_ctx,
            ))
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
                scene_info = (
                    sess.scene_state_if_awake()
                    if hasattr(sess, "scene_state_if_awake")
                    else (None if getattr(sess, "parked", False) else sess.state())
                )
                _, _, raw_qs = self.path.partition("?")
                qs = urllib.parse.parse_qs(raw_qs) if raw_qs else {}
                out_body = {"ok": True, "session": sess.summary(), "scene": scene_info}
                if (qs.get("include_history") or ["0"])[0].strip().lower() in {"1", "true", "yes"}:
                    out_body["history"] = list(getattr(sess, "history", ()))
                self._send_json(200, out_body)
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
            if len(parts) >= 3 and parts[1] == "files":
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
                self._serve_confined_file(job_dir, "/".join(parts[2:]))
                return
            if len(parts) == 1:
                _, _, raw_qs = self.path.partition("?")
                qs = urllib.parse.parse_qs(raw_qs) if raw_qs else {}
                try:
                    wait_s = max(0.0, min(55.0, float((qs.get("wait_seconds") or ["0"])[0] or "0")))
                except ValueError:
                    wait_s = 0.0
                snap = self.server.jobs.snapshot(parts[0], wait_seconds=wait_s) if wait_s > 0 else self.server.jobs.snapshot(parts[0])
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
            else 503 if code in {"POOL_BUSY", "POOL_CLOSED", "GPU_WORKER_FAILED"}
            else 504
        )
        body = {"ok": False, "error": str(exc), "error_code": code}
        if code == "GPU_WORKER_FAILED":
            body["retryable"] = True
            body["author_intact"] = bool(getattr(exc, "author_intact", True))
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

    def _send_session_error(self, exc, *, secret=""):
        msg = server_gateway_auth.redact_secret(str(exc), secret)
        if isinstance(exc, SessionCapacityError):
            self._send_json(
                429, {"ok": False, "error": msg, "error_code": "LIMIT_EXCEEDED", "retryable": True, "retry_after_seconds": 5},
                extra_headers={"Retry-After": "5"},
            )
            return True
        if isinstance(exc, server_gateway_auth.GatewaySlotsBusyError):
            self._send_json(
                429, {"ok": False, "error": msg, "error_code": "GATEWAY_SLOTS_BUSY", "retryable": True, "retry_after_seconds": 2},
                extra_headers={"Retry-After": "2"},
            )
            return True
        if isinstance(exc, CheckpointInvalidError):
            self._send_json(409, {"ok": False, "error": msg, "error_code": "CHECKPOINT_INVALID", "retryable": False})
            return True
        if isinstance(exc, SessionBusyError):
            self._send_json(409, {"ok": False, "error": msg, "error_code": "SESSION_BUSY", "retryable": True})
            return True
        return False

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
                self._resolve_upload_id_in_payload(payload)
                sess = self.server.sessions.create(payload)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc), "error_code": "BAD_REQUEST"})
                return
            except ServerPoolError as exc:
                self._send_pool_error(exc)
                return
            except RuntimeError as exc:
                if not self._send_session_error(exc):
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
        if action == "park":
            try:
                res = self.server.sessions.park_session(sess.session_id)
                self._send_json(200, res)
            except Exception as exc:
                if not self._send_session_error(exc):
                    self._send_json(500, {"ok": False, "error": str(exc), "error_code": "INTERNAL_ERROR"})
            return
        if action == "wake":
            try:
                status = self.server.sessions.wake_session(sess.session_id)
                self._send_json(200, {"ok": True, "session": status})
            except Exception as exc:
                if not self._send_session_error(exc):
                    self._send_json(500, {"ok": False, "error": str(exc), "error_code": "INTERNAL_ERROR"})
            return
        if action == "chat":
            if self.server.mode == "stateless" or not sess.enable_agent:
                self._send_json(403, {
                    "ok": False, "error": "Agent chat is disabled for this session/server mode",
                    "error_code": "AGENT_DISABLED",
                })
                return
            req_agent_token = str(self.headers.get(server_gateway_auth.REQUEST_TOKEN_HEADER) or "").strip()
            if req_agent_token and not self.server.allow_request_agent_token:
                self._send_json(403, {
                    "ok": False,
                    "error": (
                        "Per-request agent tokens are disabled on this server "
                        "(enable --allow-request-agent-token / ANGELO_AGENT_ALLOW_REQUEST_TOKEN=1)"
                    ),
                    "error_code": "REQUEST_TOKEN_DISABLED",
                })
                return
            if self.server.allow_request_agent_token:
                if not req_agent_token:
                    self._send_json(401, {
                        "ok": False,
                        "error": f"Missing {server_gateway_auth.REQUEST_TOKEN_HEADER} header for hosted agent turn",
                        "error_code": "AGENT_AUTH_REQUIRED",
                    })
                    return
                try:
                    req_agent_token = server_gateway_auth.validate_agent_token(req_agent_token)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc), "error_code": "BAD_REQUEST"})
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
                chat_kwargs = {"model": str(payload.get("model") or ""), "timeout": max(1.0, min(600.0, timeout_s))}
                if req_agent_token:
                    chat_kwargs["agent_token"] = req_agent_token
                out = sess.chat(prompt, **chat_kwargs)
            except PermissionError as exc:
                self._send_json(401, {
                    "ok": False,
                    "error": server_gateway_auth.redact_secret(str(exc), req_agent_token),
                    "error_code": "AGENT_AUTH_REQUIRED",
                })
                return
            except TimeoutError as exc:
                self._send_json(504, {
                    "ok": False,
                    "error": server_gateway_auth.redact_secret(str(exc), req_agent_token),
                    "error_code": "AGENT_TIMEOUT",
                })
                return
            except Exception as exc:
                if not self._send_session_error(exc, secret=req_agent_token):
                    self._send_json(500, {
                        "ok": False,
                        "error": server_gateway_auth.redact_secret(str(exc), req_agent_token),
                        "error_code": "AGENT_ERROR",
                    })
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
            call_args = dict(args_obj or {})
            try:
                if tool_name in ("angelo_session_load", "angelo_import_file"):
                    self._resolve_upload_id_in_payload(call_args)
                out = sess.run_tool(
                    tool_name, call_args,
                    refresh_preview=bool(payload.get("refresh_preview", True)),
                )
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc), "error_code": "BAD_REQUEST"})
                return
            except ServerPoolError as exc:
                self._send_pool_error(exc)
                return
            except Exception as exc:
                if not self._send_session_error(exc):
                    self._send_json(500, {"ok": False, "error": str(exc), "error_code": "INTERNAL_ERROR"})
                return
            out = dict(out)
            if out.get("ok") and isinstance(out.get("result"), dict):
                rel = out["result"].get("relative_path")
                if isinstance(rel, str) and rel and not rel.startswith("/") and ".." not in rel.split("/"):
                    encoded_rel = "/".join(urllib.parse.quote(seg, safe="") for seg in rel.split("/") if seg)
                    out["result"] = dict(out["result"], download_url=f"/v1/sessions/{sess.session_id}/files/{encoded_rel}")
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
                if not self._send_session_error(exc):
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
                if not self._send_session_error(exc):
                    self._send_json(500, {"ok": False, "error": str(exc), "error_code": "INTERNAL_ERROR"})
                return
            self._send_json(200 if out.get("ok") else 422, out)
            return
        if action == "preview/refresh":
            try:
                res = sess.refresh_preview(force=bool(payload.get("force", True)))
            except Exception as exc:
                if not self._send_session_error(exc):
                    self._send_json(500, {"ok": False, "error": str(exc), "error_code": "INTERNAL_ERROR"})
                return
            self._send_json(200, {"ok": True, "preview": res, "session": sess.summary()})
            return
        self._send_json(404, {"ok": False, "error": f"Unknown route: {path}", "error_code": "NOT_FOUND"})

    def _uploads_root(self):
        root = (Path(self.server.pool.workspace_root).resolve() / "_uploads").resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _sweep_uploads(self, *, ttl_seconds=3600.0, max_total_bytes=1024 * 1024 * 1024):
        """Expire stale uploads and enforce a bounded LRU disk quota on ``workspace/_uploads``."""
        with self.server._uploads_lock:
            root = self._uploads_root()
            now = time.time()
            entries = []
            total = 0
            for p in root.iterdir():
                if p.name.startswith(".angelo_") or not p.is_file():
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if now - st.st_mtime > ttl_seconds:
                    p.unlink(missing_ok=True)
                    continue
                entries.append((st.st_mtime, st.st_size, p))
                total += st.st_size
            if total > max_total_bytes:
                entries.sort(key=lambda item: item[0])
                for _mtime, sz, p in entries:
                    if total <= max_total_bytes:
                        break
                    p.unlink(missing_ok=True)
                    total -= sz

    def _handle_binary_upload(self):
        """Stream a large binary .blend/.glb/.usd file (up to 256 MiB) into confined workspace/_uploads."""
        import secrets
        if (self.headers.get("Transfer-Encoding") or "").strip():
            self._send_json(411, {"ok": False, "error": "Chunked Transfer-Encoding requires Content-Length", "error_code": "LENGTH_REQUIRED"}, close=True)
            return
        self._sweep_uploads()
        try:
            clen = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"ok": False, "error": "Invalid Content-Length", "error_code": "BAD_REQUEST"}, close=True)
            return
        if clen <= 0:
            self._send_json(400, {"ok": False, "error": "Empty upload body", "error_code": "BAD_REQUEST"}, close=True)
            return
        if clen > MAX_UPLOAD_BYTES:
            self._send_json(413, {"ok": False, "error": f"Upload exceeds {MAX_UPLOAD_BYTES} bytes", "error_code": "PAYLOAD_TOO_LARGE"}, close=True)
            return
        raw_ext = str(self.headers.get("X-Angelo-Ext") or ".blend").strip().lower()
        if raw_ext not in {
            ".blend", ".fbx", ".glb", ".gltf", ".usd", ".usdc", ".usda", ".usdz",
            ".obj", ".abc", ".stl", ".ply", ".step", ".stp", ".iges", ".igs", ".dxf", ".dwg", ".3dm", ".ifc",
        }:
            raw_ext = ".blend"
        uid = secrets.token_hex(16)
        dest = (self._uploads_root() / f"{uid}{raw_ext}").resolve()
        if not dest.is_relative_to(self._uploads_root()):
            self._send_json(400, {"ok": False, "error": "Invalid upload path", "error_code": "BAD_REQUEST"}, close=True)
            return
        remaining = clen
        written = 0
        try:
            with open(dest, "wb") as fh:
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    fh.write(chunk)
                    written += len(chunk)
                    remaining -= len(chunk)
        except OSError as exc:
            dest.unlink(missing_ok=True)
            self._send_json(500, {"ok": False, "error": str(exc), "error_code": "INTERNAL_ERROR"}, close=True)
            return
        if written != clen:
            dest.unlink(missing_ok=True)
            self._send_json(400, {"ok": False, "error": "Truncated upload stream", "error_code": "BAD_REQUEST"}, close=True)
            return
        self._sweep_uploads()
        self._send_json(201, {"ok": True, "upload_id": f"{uid}{raw_ext}", "bytes": written})

    def _resolve_upload_id_in_payload(self, payload):
        if not isinstance(payload, dict):
            return
        forbidden = [k for k in list(payload.keys()) if str(k).startswith("_staged_")]
        for k in forbidden:
            payload.pop(k, None)
        if forbidden:
            raise ValueError("Client payload must not contain internal '_staged_*' keys")
        self._sweep_uploads()
        uid = str(payload.pop("upload_id", "") or "").strip()
        if not uid:
            return
        if "/" in uid or "\\" in uid or ".." in uid:
            raise ValueError("Invalid upload_id")
        uploads = self._uploads_root()
        cand = (uploads / uid).resolve()
        if not cand.is_relative_to(uploads) or not cand.is_file():
            raise ValueError(f"Unknown or expired upload_id: {uid!r}")
        payload["_staged_upload_path"] = str(cand)
        payload["_staged_upload_ext"] = cand.suffix.lower()

    def do_PUT(self):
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
        path = self.path.split("?", 1)[0]
        if path.startswith("/v1/cas/chunks/"):
            sha = path[len("/v1/cas/chunks/"):].strip("/")
            server_v320_routes.handle_cas_put_chunk(self, sha)
            return
        self._send_json(404, {"ok": False, "error": f"Unknown route: {path}", "error_code": "NOT_FOUND"}, close=True)

    def do_POST(self):
        if not self._host_ok():
            self._send_json(403, {"ok": False, "error": "Invalid Host header", "error_code": "FORBIDDEN"}, close=True)
            return
        path = self.path.split("?", 1)[0]
        if path == "/pre-stop":
            self._handle_pre_stop()
            return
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
        if path == "/v1/uploads":
            ok_csrf, csrf_msg = self._csrf_ok(require_json=False)
            if not ok_csrf:
                self._send_json(403, {"ok": False, "error": csrf_msg, "error_code": "FORBIDDEN"}, close=True)
                return
            self._handle_binary_upload()
            return
        ok_csrf, csrf_msg = self._csrf_ok(require_json=True)
        if not ok_csrf:
            self._send_json(403, {"ok": False, "error": csrf_msg, "error_code": "FORBIDDEN"}, close=True)
            return
        if path == "/v1/cas/missing":
            server_v320_routes.handle_cas_missing(self)
            return
        if path == "/v1/cas/assemble":
            server_v320_routes.handle_cas_assemble(self)
            return
        if path == "/v1/frame-store/clear":
            server_v320_routes.handle_frame_store_clear(self)
            return
        if path == "/v1/conform":
            server_v320_routes.handle_conform_post(self)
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
            job_payload = dict(raw_jp if isinstance(raw_jp, dict) else payload)
            try:
                self._resolve_upload_id_in_payload(job_payload)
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
        try:
            self._resolve_upload_id_in_payload(payload)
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
    parser.add_argument("--persist-dir", default=os.environ.get("ANGELO_SERVER_PERSIST_DIR", ""),
                        help="Optional persistent volume root for parked checkpoints (_parked) & shader cache (keeps active scratch local)")
    parser.add_argument("--preview-frame-ancestors", default=os.environ.get("ANGELO_SERVER_PREVIEW_FRAME_ANCESTORS", ""),
                        help="Optional explicit https:// origins allowed to embed /v1/preview/<token>/ in an iframe (default: 'none')")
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
    parser.add_argument("--allow-request-agent-token", action="store_true",
                        default=os.environ.get("ANGELO_AGENT_ALLOW_REQUEST_TOKEN", "") == "1",
                        help="Accept ephemeral per-turn gateway tokens via X-Angelo-Agent-Token (no static LLM keys in env)")
    parser.add_argument("--agent-idle-seconds", type=float,
                        default=float(os.environ.get("ANGELO_AGENT_IDLE_SECONDS", str(DEFAULT_AGENT_IDLE_SECONDS))))
    parser.add_argument("--max-sessions", type=int,
                        default=int(os.environ.get("ANGELO_SERVER_MAX_SESSIONS", str(DEFAULT_MAX_SESSIONS))))
    parser.add_argument("--session-idle-seconds", type=float,
                        default=float(os.environ.get("ANGELO_SERVER_SESSION_IDLE_SECONDS", str(DEFAULT_SESSION_IDLE_SECONDS))))
    parser.add_argument("--cpu-author", action="store_true",
                        default=os.environ.get("ANGELO_SERVER_CPU_AUTHOR", "") == "1",
                        help="Keep session authoring workers CPU-only and isolate GPU renders into disposable GPU workers")
    parser.add_argument("--gpu-slots", type=int,
                        default=int(os.environ.get("ANGELO_SERVER_GPU_SLOTS", "2")),
                        help="Max concurrent active GPU renders/bakes in isolated GPU pool")
    parser.add_argument("--max-gpu-sessions", type=int,
                        default=int(os.environ.get("ANGELO_SERVER_MAX_GPU_SESSIONS", "3")),
                        help="Max warm disposable GPU render workers kept resident (LRU eviction)")
    parser.add_argument("--park-on-idle", action="store_true",
                        default=os.environ.get("ANGELO_SERVER_PARK_ON_IDLE", "") == "1",
                        help="Checkpoint idle sessions to disk and exit Blender instead of closing them")
    parser.add_argument("--park-on-shutdown", action="store_true",
                        default=os.environ.get("ANGELO_SERVER_PARK_ON_SHUTDOWN", "") == "1",
                        help="Auto-park active sessions on SIGTERM and preserve parked checkpoints across container restarts")
    parser.add_argument("--no-rehydrate-parked", action="store_true",
                        default=os.environ.get("ANGELO_SERVER_REHYDRATE_PARKED", "1") == "0",
                        help="Disable automatic discovery of parked session checkpoints from persistent storage on boot")
    parser.add_argument("--parked-ttl-seconds", type=float,
                        default=float(os.environ.get("ANGELO_SERVER_PARKED_TTL_SECONDS", "86400")),
                        help="Seconds before expired parked session checkpoints are collected (0 = never)")
    parser.add_argument("--max-parked-mb", type=float,
                        default=float(os.environ.get("ANGELO_SERVER_MAX_PARKED_MB", "4096")),
                        help="Max total disk MiB for parked session checkpoints (LRU eviction)")
    parser.add_argument("--shader-cache-dir",
                        default=os.environ.get("ANGELO_CACHE_DIR", ""),
                        help="Shared cross-platform shader/kernel cache directory for GPU workers")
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
    gpu_pool = None
    httpd = None
    try:
        pool.start()
        persist_root = str(getattr(args, "persist_dir", "") or "").strip() or None
        shader_dir = getattr(args, "shader_cache_dir", "") or (
            str(Path(persist_root) / "_shader_cache") if persist_root else None
        )
        if getattr(args, "cpu_author", False):
            from angelo_agent.server_gpu_pool import GpuRenderPool
            gpu_pool = GpuRenderPool(
                binary=args.binary,
                workspace_root=pool.workspace_root,
                allowed_input_roots=args.allow_input_root,
                gpu_slots=getattr(args, "gpu_slots", 2),
                max_gpu_sessions=getattr(args, "max_gpu_sessions", 3),
                max_worker_rss_mb=getattr(args, "max_worker_rss_mb", DEFAULT_MAX_WORKER_RSS_MB),
                hard_worker_rss_mb=getattr(args, "hard_worker_rss_mb", DEFAULT_HARD_WORKER_RSS_MB),
                job_timeout=args.job_timeout,
                shader_cache_dir=shader_dir,
            )
        allow_req_tok = bool(getattr(args, "allow_request_agent_token", False))
        codex_rt = None
        if mode in {"agent", "both"}:
            codex_rt = SharedCodexRuntime(
                codex_binary=getattr(args, "codex_binary", "") or None,
                binary_hint=args.binary,
                provider=getattr(args, "agent_provider", "auto"),
                model=getattr(args, "agent_model", ""),
                base_url=getattr(args, "agent_base_url", ""),
                idle_seconds=getattr(args, "agent_idle_seconds", DEFAULT_AGENT_IDLE_SECONDS),
                allow_request_token=allow_req_tok,
                gateway_slots=getattr(args, "max_sessions", DEFAULT_MAX_SESSIONS),
            )
        sessions = HeadlessSessionManager(
            binary=args.binary,
            workspace_root=pool.workspace_root,
            persist_root=persist_root,
            allowed_input_roots=args.allow_input_root,
            codex_runtime=codex_rt,
            allow_agent=(mode in {"agent", "both"}),
            preview_frame_ancestors=getattr(args, "preview_frame_ancestors", "") or None,
            max_sessions=getattr(args, "max_sessions", DEFAULT_MAX_SESSIONS),
            session_idle_seconds=getattr(args, "session_idle_seconds", DEFAULT_SESSION_IDLE_SECONDS),
            max_worker_rss_mb=getattr(args, "max_worker_rss_mb", DEFAULT_MAX_WORKER_RSS_MB),
            hard_worker_rss_mb=getattr(args, "hard_worker_rss_mb", DEFAULT_HARD_WORKER_RSS_MB),
            job_timeout=args.job_timeout,
            gpu_pool=gpu_pool,
            cpu_author=getattr(args, "cpu_author", False),
            park_on_idle=getattr(args, "park_on_idle", False),
            park_on_shutdown=getattr(args, "park_on_shutdown", False),
            rehydrate_parked=not bool(getattr(args, "no_rehydrate_parked", False)),
            parked_ttl_seconds=getattr(args, "parked_ttl_seconds", 86400.0),
            max_parked_bytes=int(max(0.0, float(getattr(args, "max_parked_mb", 4096.0))) * 1024 * 1024),
        )
        httpd = AngeloHTTPServer(
            (args.host, args.port), pool, auth_token=clean_token, mode=mode, sessions=sessions,
            allow_request_agent_token=allow_req_tok,
        )
        stop_event = threading.Event()

        def _stop(_sig, _frame):
            httpd._closing = True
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
        if gpu_pool is not None:
            gpu_pool.close()
        pool.close()


def main(argv=None):
    serve(parse_args(argv))


if __name__ == "__main__":
    main()
