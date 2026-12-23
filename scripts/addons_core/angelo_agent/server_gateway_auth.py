# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-static-key loopback LLM gateway auth forwarder for hosted ``angelo-server`` (NO_NUMPY_OK).

In hosted multi-user deployments (e.g. Angelo Cloud on GCP Cloud Run or Alibaba Cloud FC 3.0),
containers MUST NOT hold static org LLM API keys in environment variables. Instead, the regional
edge proxy forwards a short-lived per-request gateway token via ``X-Angelo-Agent-Token`` on
``POST /v1/sessions/{id}/chat``.

This module runs a tiny loopback-only HTTP forwarder on ``127.0.0.1:<ephemeral>`` with per-session
slot isolation (``/slot/<idx>/...``) so a single shared ``codex app-server`` process can serve
concurrent sessions without cross-tenant token races, while keeping real tokens strictly in RAM
for the duration of one turn and pinning every upstream call to the operator's HTTPS gateway URL.
"""

from __future__ import annotations

import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import ssl
import threading
import urllib.parse

REQUEST_TOKEN_HEADER = "X-Angelo-Agent-Token"
MAX_AGENT_TOKEN_LEN = 4096
MAX_GATEWAY_SLOTS = 32
MAX_PROXY_BODY_BYTES = 64 * 1024 * 1024

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_HOP_BY_HOP = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "trailers", "transfer-encoding", "upgrade", "host", "content-length",
})
_STRIP_REQ_AUTH = frozenset({
    "authorization", "x-goog-api-key", "x-api-key", "x-angelo-agent-token",
})


class GatewaySlotsBusyError(RuntimeError):
    """Raised when every loopback gateway auth slot is active or quarantined."""


def validate_upstream_base_url(raw_url):
    """Validate and parse the operator-configured LLM gateway URL.

    Allows ``https://`` for any non-empty host, and plain ``http://`` strictly for loopback
    addresses (``127.0.0.1``, ``localhost``, ``::1``) used in local/test harnesses.
    """
    text = str(raw_url or "").strip()
    if not text:
        raise ValueError("ANGELO_AGENT_BASE_URL (--agent-base-url) is required when request-token auth is enabled")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        raise ValueError("ANGELO_AGENT_BASE_URL contains control characters")
    parsed = urllib.parse.urlparse(text)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").strip()
    if not host:
        raise ValueError("ANGELO_AGENT_BASE_URL must include a hostname")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("ANGELO_AGENT_BASE_URL must not embed credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("ANGELO_AGENT_BASE_URL must not contain a query string or fragment")
    if scheme == "https":
        port = parsed.port or 443
    elif scheme == "http" and host.lower() in _LOOPBACK_HOSTS:
        port = parsed.port or 80
    else:
        raise ValueError(
            "ANGELO_AGENT_BASE_URL must use https:// (plain http:// is allowed only for loopback tests)"
        )
    if port < 1 or port > 65535:
        raise ValueError("ANGELO_AGENT_BASE_URL port out of range")
    base_path = (parsed.path or "").rstrip("/")
    clean = f"{scheme}://{host}:{port}{base_path}"
    return {
        "scheme": scheme, "host": host, "port": port,
        "base_path": base_path, "clean_url": clean,
    }


def validate_agent_token(raw_token):
    """Strictly validate a per-request gateway token (printable ASCII, bounded length)."""
    tok = str(raw_token or "").strip()
    if not tok:
        raise ValueError(f"Missing {REQUEST_TOKEN_HEADER} token")
    if len(tok) > MAX_AGENT_TOKEN_LEN:
        raise ValueError(f"{REQUEST_TOKEN_HEADER} exceeds maximum length ({MAX_AGENT_TOKEN_LEN})")
    if any(ord(ch) < 0x21 or ord(ch) > 0x7E for ch in tok):
        raise ValueError(f"{REQUEST_TOKEN_HEADER} contains invalid characters")
    return tok


def redact_secret(text, secret):
    """Remove any occurrence of ``secret`` from ``text`` before returning errors or logs."""
    out = str(text or "")
    sec = str(secret or "")
    if sec and sec in out:
        out = out.replace(sec, "[REDACTED]")
    return out


def default_auth_mode(provider, upstream_host):
    """Choose upstream auth header: ``x-goog-api-key`` only for direct Google Gemini API."""
    prov = str(provider or "").strip().lower()
    host = str(upstream_host or "").strip().lower()
    if prov == "gemini" and host == "generativelanguage.googleapis.com":
        return "x-goog-api-key"
    return "bearer"


def build_gateway_proxy(provider, base_url, *, slots=8, environ=None, request_timeout=600.0):
    """Build a ``LocalGatewayAuthProxy`` for hosted per-request token forwarding."""
    env = os.environ if environ is None else environ
    raw_url = str(base_url or env.get("ANGELO_AGENT_BASE_URL") or "").strip()
    parsed = validate_upstream_base_url(raw_url)
    mode = default_auth_mode(provider, parsed["host"])
    return LocalGatewayAuthProxy(
        raw_url, slots=slots, auth_mode=mode, request_timeout=request_timeout,
    )


def _join_upstream_path(base_path, suffix_path, query):
    """Safely join ``suffix_path`` onto pinned ``base_path`` without traversal or scheme tricks."""
    raw = str(suffix_path or "")
    if "\\" in raw or "\x00" in raw or "\r" in raw or "\n" in raw:
        raise ValueError("Invalid proxy path")
    decoded = urllib.parse.unquote(raw)
    if any(seg in {"..", "."} for seg in decoded.split("/")):
        raise ValueError("Path traversal rejected by gateway proxy")
    clean_suffix = "/" + raw.lstrip("/") if raw else ""
    joined = (base_path + clean_suffix) or "/"
    if not joined.startswith("/"):
        joined = "/" + joined
    if query:
        if any(ch in query for ch in ("\r", "\n", "\x00")):
            raise ValueError("Invalid query string")
        return f"{joined}?{query}"
    return joined


class _GatewayLoopbackServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, proxy):
        self.gateway_proxy = proxy
        super().__init__(("127.0.0.1", 0), _GatewayForwardHandler)

    def server_bind(self):
        try:
            from . import addon_servers
        except ImportError:
            addon_servers = None
        if (
            addon_servers is not None
            and type(self) is _GatewayLoopbackServer
            and self.RequestHandlerClass is _GatewayForwardHandler
            and self.server_address == ("127.0.0.1", 0)
        ):
            addon_servers.permit(self.socket)
        super().server_bind()


class _GatewayForwardHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send_err(self, status, message):
        body = json.dumps({"error": {"message": str(message)}}).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _check_loopback_secret(self):
        expected = self.server.gateway_proxy.proxy_secret.encode("utf-8")
        auth = str(self.headers.get("Authorization") or "").strip()
        cand = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not cand:
            cand = str(self.headers.get("x-goog-api-key") or "").strip()
        if not cand:
            return False
        return hmac.compare_digest(cand.encode("utf-8"), expected)

    def _forward(self):
        proxy = self.server.gateway_proxy
        if not self._check_loopback_secret():
            self._send_err(401, "Unauthorized local gateway proxy caller")
            return
        raw_path, _, query = self.path.partition("?")
        if not raw_path.startswith("/slot/"):
            self._send_err(404, "Unknown gateway proxy route")
            return
        rest = raw_path[len("/slot/"):]
        slot_str, _, tail = rest.partition("/")
        if not slot_str.isdigit():
            self._send_err(400, "Invalid gateway slot")
            return
        slot_idx = int(slot_str)
        token = proxy.token_for_slot(slot_idx)
        if not token:
            self._send_err(401, "No active per-request gateway token for slot")
            return
        try:
            target_path = _join_upstream_path(proxy.upstream["base_path"], tail, query)
        except ValueError as exc:
            self._send_err(400, str(exc))
            return

        body = b""
        te = str(self.headers.get("Transfer-Encoding") or "").strip().lower()
        if te:
            self._send_err(411, "Chunked Transfer-Encoding is not supported on local gateway proxy; send Content-Length")
            return
        raw_clen = self.headers.get("Content-Length")
        if raw_clen is not None:
            try:
                clen = int(raw_clen)
            except ValueError:
                self._send_err(400, "Invalid Content-Length")
                return
            if clen < 0 or clen > MAX_PROXY_BODY_BYTES:
                self._send_err(413, "Request body exceeds gateway proxy limit")
                return
            if clen > 0:
                body = self.rfile.read(clen)
                if len(body) != clen:
                    self._send_err(400, "Truncated request body")
                    return

        conn_nominated = {
            tok.strip().lower()
            for tok in str(self.headers.get("Connection") or "").split(",")
            if tok.strip()
        }
        fwd_headers = {}
        for k, v in self.headers.items():
            low = k.lower()
            if low in _HOP_BY_HOP or low in _STRIP_REQ_AUTH or low in conn_nominated:
                continue
            fwd_headers[k] = v
        if proxy.auth_mode == "x-goog-api-key":
            fwd_headers["x-goog-api-key"] = token
        else:
            fwd_headers["Authorization"] = f"Bearer {token}"
        if body or self.command in {"POST", "PUT", "PATCH"}:
            fwd_headers["Content-Length"] = str(len(body))

        conn = None
        headers_sent = False
        try:
            if proxy.upstream["scheme"] == "https":
                ctx = proxy.ssl_context or ssl.create_default_context()
                conn = http.client.HTTPSConnection(
                    proxy.upstream["host"], proxy.upstream["port"],
                    timeout=proxy.request_timeout, context=ctx,
                )
            else:
                conn = http.client.HTTPConnection(
                    proxy.upstream["host"], proxy.upstream["port"],
                    timeout=proxy.request_timeout,
                )
            conn.request(self.command, target_path, body=body, headers=fwd_headers)
            resp = conn.getresponse()
            self.close_connection = True
            self.send_response(resp.status, resp.reason)
            resp_conn_nom = {
                tok.strip().lower()
                for tok in str(resp.getheader("Connection") or "").split(",")
                if tok.strip()
            }
            for hk, hv in resp.getheaders():
                low = hk.lower()
                if low in _HOP_BY_HOP or low in resp_conn_nom or low == "set-cookie":
                    continue
                self.send_header(hk, hv)
            self.send_header("Connection", "close")
            self.end_headers()
            headers_sent = True
            reader = getattr(resp, "read1", None) or resp.read
            while True:
                chunk = reader(8192)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except Exception as exc:  # noqa: BLE001
            self.close_connection = True
            if not headers_sent:
                try:
                    self._send_err(502, redact_secret(f"Upstream gateway error: {exc}", token))
                except OSError:
                    pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass

    do_GET = _forward
    do_POST = _forward
    do_PUT = _forward
    do_PATCH = _forward
    do_DELETE = _forward


class LocalGatewayAuthProxy:
    """Slot-isolated loopback proxy injecting ephemeral per-turn gateway tokens in RAM only."""

    def __init__(self, upstream_base_url, *, slots=8, auth_mode="bearer",
                 request_timeout=600.0, ssl_context=None):
        self.upstream = validate_upstream_base_url(upstream_base_url)
        self.slots = max(1, min(MAX_GATEWAY_SLOTS, int(slots or 8)))
        self.auth_mode = "x-goog-api-key" if auth_mode == "x-goog-api-key" else "bearer"
        self.request_timeout = max(5.0, float(request_timeout or 600.0))
        self.ssl_context = ssl_context
        self.proxy_secret = secrets.token_urlsafe(32)
        self._lock = threading.Lock()
        self._server = None
        self._thread = None
        self._closed = False
        self._slot_owner = {}   # slot_idx -> session_id
        self._slot_tokens = {}  # slot_idx -> active turn token (RAM only, wiped after turn)
        self._slot_active = set()
        self._slot_quarantined = set()  # slots whose turn timed out; never reused until reset/restart

    @property
    def port(self):
        with self._lock:
            return self._server.server_address[1] if self._server is not None else 0

    def ensure_started(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("LocalGatewayAuthProxy is closed")
            if self._server is not None:
                return self._server.server_address[1]
            srv = _GatewayLoopbackServer(self)
            t = threading.Thread(target=srv.serve_forever, daemon=True, name="AngeloGatewayAuthProxy")
            t.start()
            self._server = srv
            self._thread = t
            return srv.server_address[1]

    def slot_provider_name(self, slot_idx):
        return f"gateway_slot_{int(slot_idx)}"

    def slot_base_url(self, slot_idx):
        port = self.ensure_started()
        return f"http://127.0.0.1:{port}/slot/{int(slot_idx)}"

    def provider_overrides(self, *, wire_api="responses"):
        """Build Codex ``-c model_providers.gateway_slot_<i>.*`` overrides for all slots."""
        port = self.ensure_started()
        wire = "gemini" if wire_api == "gemini" else "responses"
        out = {}
        for i in range(self.slots):
            pfx = f"model_providers.gateway_slot_{i}"
            out[f"{pfx}.name"] = json.dumps(f"Angelo Gateway Slot {i}")
            out[f"{pfx}.base_url"] = json.dumps(f"http://127.0.0.1:{port}/slot/{i}")
            out[f"{pfx}.wire_api"] = json.dumps(wire)
            out[f"{pfx}.requires_openai_auth"] = "false"
            out[f"{pfx}.supports_websockets"] = "false"
            if wire == "gemini":
                out[f"{pfx}.env_http_headers.x-goog-api-key"] = '"ANGELO_AGENT_API_KEY"'
                out[f"{pfx}.stream_idle_timeout_ms"] = "120000"
                out[f"{pfx}.stream_max_retries"] = "3"
            else:
                out[f"{pfx}.env_key"] = '"ANGELO_AGENT_API_KEY"'
        return out

    def acquire_turn_slot(self, session_id, raw_token):
        """Pin ``raw_token`` in RAM to a dedicated, non-quarantined slot for ``session_id`` for one turn."""
        token = validate_agent_token(raw_token)
        sid = str(session_id or "")
        with self._lock:
            if self._closed:
                raise RuntimeError("LocalGatewayAuthProxy is closed")
            chosen = None
            for idx in range(self.slots):
                if (self._slot_owner.get(idx) == sid
                        and idx not in self._slot_active
                        and idx not in self._slot_quarantined):
                    chosen = idx
                    break
            if chosen is None:
                for idx in range(self.slots):
                    if (idx not in self._slot_owner
                            and idx not in self._slot_active
                            and idx not in self._slot_quarantined):
                        chosen = idx
                        break
            if chosen is None:
                for idx in range(self.slots):
                    if idx not in self._slot_active and idx not in self._slot_quarantined:
                        chosen = idx
                        break
            if chosen is None:
                raise GatewaySlotsBusyError("All hosted gateway auth slots are busy or quarantined; retry shortly")
            self._slot_owner[chosen] = sid
            self._slot_active.add(chosen)
            self._slot_tokens[chosen] = token
            return chosen, self.slot_provider_name(chosen)

    def release_turn_slot(self, slot_idx):
        """Immediately wipe the ephemeral turn token from RAM once the turn completes."""
        with self._lock:
            self._slot_tokens.pop(int(slot_idx), None)
            self._slot_active.discard(int(slot_idx))

    def quarantine_slot(self, slot_idx):
        """Wipe token and quarantine a slot after turn timeout so late Codex retries can never use another user's token."""
        idx = int(slot_idx)
        with self._lock:
            self._slot_tokens.pop(idx, None)
            self._slot_active.discard(idx)
            self._slot_owner.pop(idx, None)
            self._slot_quarantined.add(idx)

    def clear_quarantine(self):
        """Clear quarantined slots after the shared Codex process restarts onto a new generation."""
        with self._lock:
            self._slot_quarantined.clear()

    def redact_all_active_tokens(self, text):
        """Redact every currently active turn token from ``text`` (guards broadcast runtime errors)."""
        out = str(text or "")
        with self._lock:
            tokens = list(self._slot_tokens.values())
        for tok in tokens:
            out = redact_secret(out, tok)
        return out

    def release_session(self, session_id):
        """Release sticky slot ownership when a session parks or closes."""
        sid = str(session_id or "")
        with self._lock:
            for idx in list(self._slot_owner):
                if self._slot_owner.get(idx) == sid and idx not in self._slot_active:
                    self._slot_owner.pop(idx, None)
                    self._slot_tokens.pop(idx, None)

    def token_for_slot(self, slot_idx):
        idx = int(slot_idx)
        with self._lock:
            if idx not in self._slot_active or idx in self._slot_quarantined:
                return ""
            return self._slot_tokens.get(idx, "")

    def close(self):
        with self._lock:
            self._closed = True
            self._slot_tokens.clear()
            self._slot_owner.clear()
            self._slot_active.clear()
            self._slot_quarantined.clear()
            srv, self._server = self._server, None
            t, self._thread = self._thread, None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                srv.server_close()
            except Exception:  # noqa: BLE001
                pass
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
