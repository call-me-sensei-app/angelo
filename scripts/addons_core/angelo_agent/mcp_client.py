# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Streamable HTTP MCP client (JSON-RPC 2.0, protocol 2025-03-26) for official Media Studio providers.

Standard library only; no bpy. Speaks the official hosted MCP endpoints for providers that offer
subscription-billed OAuth access (Tripo Studio, Meshy, Magnific, Higgsfield, Scenario, fal).

Security boundaries:
* Every request targets an allowlisted public HTTPS host through ``studio_http._PinnedHTTPS`` (resolved
  public IP pinned on the socket with multi-IP fallback; no redirects or implicit proxy can see Bearer tokens).
* Credentials come from a refreshable ``token_provider`` and are scrubbed through ``provider_errors.sanitize``
  BEFORE truncation.
* Retries happen at most once on HTTP 401 (expired token) or HTTP 404 when ``Mcp-Session-Id`` was sent
  (expired session); 5xx, timeouts, and stateless 404s are never retried.
"""

import http.client
import json
import re
import select
import socket
import time
import uuid

from . import grant_guard as _grant_guard  # noqa: E402
from .provider_errors import MAX_ERROR_BODY, credential_values, error_detail, sanitize
from .studio_http import GenerationCancelled, GenerationError, _PinnedHTTPS, public_addresses, public_url
from .ui_text import n_

PROTOCOL_VERSION = "2025-03-26"
USER_AGENT = "Angelo-MediaStudio/0.1"
MAX_RESPONSE = 32 * 1024 * 1024
MAX_TOOL_PAGES = 16
_READ_SLICE_TIMEOUT = 2.0
_BEARER_RE = re.compile(r"\bBearer\s+\S+", re.IGNORECASE)
_URL_RE = re.compile(r"https://[^\s\"'<>)\]]+")
_TRAILING_PUNCT = ".,;:!?"


class McpError(GenerationError):
    """Sanitized MCP transport, protocol, or tool-execution failure."""

    def __init__(self, message, *, status=None, code=None, **fields):
        if status is not None and "status" not in fields:
            fields["status"] = status
        super().__init__(message, **fields)
        self.status = status
        self.code = code


class McpAuthError(McpError):
    """HTTP 401/invalid_token: triggers one token refresh before failing."""

class McpSessionExpired(McpError):
    """HTTP 404/400 session invalid: triggers one session re-initialize."""

def _clean_header_token(value, *, max_len=256):
    if not isinstance(value, str): return ""
    stripped = value.strip()
    if not stripped or len(stripped) > max_len or any(ord(c) < 33 or ord(c) > 126 for c in stripped): return ""
    return stripped

def _redact(text, token_provider=None, headers=None, *, max_len=300):
    secrets = tuple(dict.fromkeys(s for s in credential_values(headers or {}) if s))
    cleaned = sanitize(str(text or ""), secrets)
    if token_provider is not None and callable(getattr(token_provider, "redact", None)):
        cleaned = token_provider.redact(cleaned)
    cleaned = _BEARER_RE.sub("[REDACTED]", cleaned)
    return cleaned[:max_len].strip() if max_len else cleaned


def parse_sse_messages(raw):
    """Parse ``text/event-stream`` bytes into a list of decoded JSON-RPC dicts."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")
    messages, data_lines = [], []

    def flush():
        if not data_lines:
            return
        payload = "\n".join(data_lines).strip()
        data_lines.clear()
        if not payload or payload == "[DONE]":
            return
        try:
            parsed = json.loads(payload)
        except ValueError:
            return
        if isinstance(parsed, dict):
            messages.append(parsed)
        elif isinstance(parsed, list):
            messages.extend(item for item in parsed if isinstance(item, dict))

    for line in text.splitlines():
        if not line:
            flush()
        elif line.startswith("data:"):
            value = line[5:]
            data_lines.append(value[1:] if value.startswith(" ") else value)
    flush()
    return messages


def _extract_json_objects(text):
    stripped = (text or "").strip()
    if not stripped:
        return []
    candidates = [stripped]
    candidates.extend(c.strip() for c in re.findall(r"```(?:json)?\s*([\s\S]*?)```", stripped) if c.strip())
    found = []
    for candidate in candidates:
        if not (candidate.startswith("{") or candidate.startswith("[")):
            continue
        try:
            obj = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(obj, dict):
            found.append(obj)
        elif isinstance(obj, list):
            found.extend(item for item in obj if isinstance(item, dict))
        if found:
            break
    return found


def extract_tool_payload(result, *, token_provider=None):
    """Normalize an MCP ``tools/call`` result into ``{structured, json_objects, texts, images, blobs, urls}``."""
    if not isinstance(result, dict):
        raise McpError(n_("The MCP server returned an invalid tool response"))
    texts, images, blobs, urls, json_objects = [], [], [], [], []
    structured = result.get("structuredContent") if isinstance(result.get("structuredContent"), dict) else None
    if structured is not None:
        json_objects.append(structured)
    for block in result.get("content") or ():
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text" and isinstance(block.get("text"), str):
            text = block["text"]
            texts.append(text)
            json_objects.extend(_extract_json_objects(text))
            urls.extend(u.rstrip(_TRAILING_PUNCT) for u in _URL_RE.findall(text))
        elif kind == "image" and isinstance(block.get("data"), str) and block["data"]:
            images.append({"data": block["data"], "mime": block.get("mimeType") or "image/png"})
        elif kind in {"resource", "resource_link"}:
            res = block.get("resource") if isinstance(block.get("resource"), dict) else block
            uri = res.get("uri") or res.get("url")
            if isinstance(uri, str) and uri.startswith("https://"):
                urls.append(uri.rstrip(_TRAILING_PUNCT))
            if isinstance(res.get("blob"), str) and res["blob"]:
                entry = {"data": res["blob"], "mime": res.get("mimeType") or "application/octet-stream"}
                blobs.append(entry)
                if entry["mime"].startswith("image/"):
                    images.append(entry)
            if isinstance(res.get("text"), str):
                texts.append(res["text"])
                json_objects.extend(_extract_json_objects(res["text"]))
    if result.get("isError") is True:
        # Redact BEFORE truncating so no secret straddling the limit leaks a partial prefix.
        raw_err = " ".join(t.strip() for t in texts if t.strip())
        parsed_err = error_detail(raw_err) if raw_err.startswith("{") else ""
        detail = _redact(parsed_err or raw_err, token_provider, max_len=300)
        raise McpError(detail or n_("The MCP provider rejected the request"))
    return {
        "structured": structured,
        "json_objects": json_objects,
        "texts": texts,
        "images": images,
        "blobs": blobs,
        "urls": list(dict.fromkeys(u for u in urls if u.startswith("https://"))),
    }


def _read_sse_stream(resp, *, req_id=None, on_sse_message=None, cancel=None, deadline=None):
    """Incrementally read SSE lines (>64 KiB safe), stopping immediately once ``req_id`` arrives."""
    collected, total, data_lines, pending = [], 0, [], b""

    def flush_event():
        if not data_lines:
            return False
        payload = "\n".join(data_lines).strip()
        data_lines.clear()
        if not payload or payload == "[DONE]":
            return False
        try:
            msg = json.loads(payload)
        except ValueError:
            return False
        if not isinstance(msg, dict):
            return False
        if on_sse_message is not None:
            on_sse_message(msg)
        if req_id is not None and msg.get("id") == req_id and ("result" in msg or "error" in msg):
            return True
        return False

    while True:
        if cancel is not None and cancel.is_set():
            raise GenerationCancelled(n_("Stopped before the MCP server finished"))
        if deadline is not None and time.monotonic() > deadline:
            raise McpError(n_("Couldn't reach the MCP server securely"))
        try:
            chunk = resp.readline(65536)
        except socket.timeout:
            continue
        if not chunk:
            if pending:
                line = pending.decode("utf-8", errors="replace").rstrip("\r\n")
                if line.startswith("data:"):
                    val = line[5:]
                    data_lines.append(val[1:] if val.startswith(" ") else val)
            flush_event()
            break
        total += len(chunk)
        if total > MAX_RESPONSE:
            raise McpError(n_("The MCP response exceeded the download limit"))
        collected.append(chunk)
        pending += chunk
        if not pending.endswith(b"\n"):
            continue
        line = pending.decode("utf-8", errors="replace").rstrip("\r\n")
        pending = b""
        if not line:
            if flush_event():
                break
        elif line.startswith("data:"):
            val = line[5:]
            data_lines.append(val[1:] if val.startswith(" ") else val)
    return b"".join(collected)


def _read_body_cancelable(resp, *, cancel=None, deadline=None):
    chunks, total = [], 0
    while True:
        if cancel is not None and cancel.is_set():
            raise GenerationCancelled(n_("Stopped before the MCP server finished"))
        if deadline is not None and time.monotonic() > deadline:
            raise McpError(n_("Couldn't reach the MCP server securely"))
        try:
            part = resp.read(65536)
        except socket.timeout:
            continue
        if not part:
            break
        total += len(part)
        if total > MAX_RESPONSE:
            raise McpError(n_("The MCP response exceeded the download limit"))
        chunks.append(part)
    return b"".join(chunks)


def _plain_error(raw, headers):
    text = raw[:MAX_ERROR_BODY].decode("utf-8", errors="replace").strip() if raw else ""
    if not text or text.startswith("<"):
        return ""
    return _redact(" ".join(text.split()), None, headers, max_len=200)


def _extract_cookies(raw_cookies, jar):
    items = raw_cookies if isinstance(raw_cookies, (list, tuple)) else ([raw_cookies] if isinstance(raw_cookies, str) else ())
    for entry in items:
        name, sep, val = str(entry or "").split(";", 1)[0].strip().partition("=")
        name, val = name.strip(), val.strip()
        if sep and name and len(name) <= 64 and len(val) <= 1024 and len(jar) < 16:
            if not any(ord(c) < 33 or ord(c) > 126 or c in ";," for c in name + val):
                jar[name] = val


def _http_post(url, body, headers, *, allowed_hosts, timeout=120, on_sse_message=None, cancel=None, req_id=None):
    """Pinned-IP HTTPS POST to an allowlisted MCP endpoint; supports JSON and cancelable streaming SSE."""
    parsed = public_url(url)
    if parsed.hostname not in allowed_hosts:
        raise McpError(n_("This MCP server host is not admitted"))
    try:
        addresses = public_addresses(parsed.hostname)
    except GenerationError:
        raise McpError(n_("Couldn't reach the MCP server securely")) from None
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    deadline = time.monotonic() + timeout
    sent_session = bool(headers.get("Mcp-Session-Id"))
    last_err = None
    for address in addresses:
        conn = _PinnedHTTPS(parsed.hostname, address, min(timeout, 15.0))
        try:
            conn.connect()
        except OSError as err:
            conn.close()
            last_err = err
            continue
        try:
            if conn.sock is not None:
                conn.sock.settimeout(max(5.0, deadline - time.monotonic()))
            conn.request("POST", path, body=body, headers=headers)
            if cancel is not None and conn.sock is not None:
                while not (getattr(conn.sock, "pending", lambda: 0)()):
                    if cancel.is_set():
                        raise GenerationCancelled(n_("Stopped before the MCP server finished"))
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        raise McpError(n_("Couldn't reach the MCP server securely"))
                    ready, _, _ = select.select([conn.sock], [], [], min(0.5, rem))
                    if ready:
                        break
            resp = conn.getresponse()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            raw_cookies = resp.headers.get_all("Set-Cookie") if hasattr(resp.headers, "get_all") else None
            if raw_cookies:
                resp_headers["set-cookie"] = tuple(raw_cookies)
            status = resp.status
            if status == 202:
                resp.read(4096); return status, resp_headers, b""
            if status == 401:
                err_raw = resp.read(MAX_ERROR_BODY + 1)
                detail = error_detail(err_raw, credential_values(headers), status) or _plain_error(err_raw, headers)
                raise McpAuthError(detail or n_("Sign-in expired; reconnect in AI Providers"), status=401)
            if status in (400, 404) and sent_session:
                err_raw = resp.read(MAX_ERROR_BODY + 1)
                detail = error_detail(err_raw, credential_values(headers), status) or _plain_error(err_raw, headers)
                if status == 404 or "session" in detail.lower():
                    raise McpSessionExpired(detail or n_("MCP session expired"), status=status)
                raise McpError(detail or n_("The MCP provider rejected the request (HTTP {status})"), status=status)
            if status not in (200, 201):
                err_raw = resp.read(MAX_ERROR_BODY + 1)
                detail = error_detail(err_raw, credential_values(headers), status) or _plain_error(err_raw, headers)
                raise McpError(detail or n_("The MCP provider rejected the request (HTTP {status})"), status=status)
            content_type = resp_headers.get("content-type", "").lower()
            if "text/event-stream" in content_type:
                data = _read_sse_stream(resp, req_id=req_id, on_sse_message=on_sse_message, cancel=cancel, deadline=deadline)
            else:
                data = _read_body_cancelable(resp, cancel=cancel, deadline=deadline)
            return status, resp_headers, data
        except (McpError, GenerationCancelled):
            raise
        except (OSError, http.client.HTTPException, ValueError):
            raise McpError(n_("Couldn't reach the MCP server securely")) from None
        finally:
            conn.close()
    raise McpError(n_("Couldn't reach the MCP server securely")) from last_err


class McpClient:
    """Stateful Streamable HTTP MCP client bound to one provider URL and OAuth token provider."""

    def __init__(self, url, allowed_hosts, token_provider, *, transport=None, protocol_version=PROTOCOL_VERSION):
        self.url = url
        self.allowed_hosts = frozenset(allowed_hosts)
        self.tokens = token_provider
        self._transport = transport or _http_post
        self.protocol_version = _clean_header_token(protocol_version) or PROTOCOL_VERSION
        self.session_id, self._cookies = "", {}
        self.server_info, self.initialized, self._next_id = {}, False, 0

    def _headers(self, token):
        hdrs = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
                "User-Agent": USER_AGENT, "Authorization": f"Bearer {token}"}
        if self.initialized:
            hdrs["MCP-Protocol-Version"] = self.protocol_version
        if self.session_id:
            hdrs["Mcp-Session-Id"] = self.session_id
        if self._cookies:
            hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        return hdrs

    def _rpc(self, method, params=None, *, notification=False, on_progress=None, cancel=None, timeout=120):
        req_id = None
        payload = {"jsonrpc": "2.0", "method": method}
        if not notification:
            self._next_id += 1
            req_id = self._next_id
            payload["id"] = req_id
        if params is not None:
            payload["params"] = params
        raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        streamed_progress = False

        def handle_sse(msg):
            nonlocal streamed_progress
            if on_progress is not None and msg.get("method") == "notifications/progress":
                streamed_progress = True
                p = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                on_progress(p)

        def send(token):
            headers = self._headers(token)
            call_kwargs = dict(allowed_hosts=self.allowed_hosts, timeout=timeout,
                               on_sse_message=handle_sse if on_progress else None, cancel=cancel)
            if self._transport is _http_post:
                call_kwargs["req_id"] = req_id
            try:
                status, resp_headers, data = self._transport(self.url, raw_body, headers, **call_kwargs)
            except McpError as error:
                safe = _redact(str(error), self.tokens, headers)
                if safe != str(error):
                    raise type(error)(safe, status=error.status, code=error.code) from None
                raise
            sid = _clean_header_token(resp_headers.get("mcp-session-id"))
            if sid:
                self.session_id = sid
            _extract_cookies(resp_headers.get("set-cookie"), self._cookies)
            return status, resp_headers, data

        token = self.tokens.access_token()
        try:
            status, resp_headers, data = send(token)
        except McpAuthError:
            token = self.tokens.access_token(stale=token)
            status, resp_headers, data = send(token)

        if notification or status == 202 or not data:
            return {}
        content_type = resp_headers.get("content-type", "").lower()
        if "text/event-stream" in content_type:
            messages = parse_sse_messages(data)
            if on_progress is not None and not streamed_progress:
                for msg in messages:
                    if msg.get("method") == "notifications/progress":
                        p = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                        on_progress(p)
            reply = next((m for m in reversed(messages) if m.get("id") == req_id), None)
            if reply is None:
                reply = next((m for m in reversed(messages) if "result" in m or "error" in m), None)
            if reply is None:
                raise McpError(n_("The MCP server ended the stream without a response"))
        else:
            try:
                reply = json.loads(data)
            except (ValueError, UnicodeError):
                raise McpError(n_("The MCP server returned invalid JSON")) from None
            if isinstance(reply, list):
                reply = next((m for m in reply if isinstance(m, dict) and m.get("id") == req_id), None)
            if not isinstance(reply, dict):
                raise McpError(n_("The MCP server returned an invalid JSON-RPC envelope"))
        if "error" in reply and reply["error"] is not None:
            err = reply["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            safe = _redact(msg, self.tokens, max_len=300) if msg else ""
            raise McpError(safe or n_("The MCP provider returned an error"), code=err.get("code") if isinstance(err, dict) else None)
        return reply.get("result")

    def initialize(self, timeout=30):
        self.session_id, self.initialized = "", False
        self._cookies.clear()
        result = self._rpc(
            "initialize",
            {"protocolVersion": self.protocol_version, "capabilities": {}, "clientInfo": {"name": "Angelo", "version": "2.4.0"}},
            timeout=timeout,
        )
        if not isinstance(result, dict):
            raise McpError(n_("The MCP server failed to initialize"))
        self.server_info = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
        if (ver := _clean_header_token(result.get("protocolVersion"), max_len=32)):
            self.protocol_version = ver
        self.initialized = True
        try:
            self._rpc("notifications/initialized", notification=True, timeout=15)
        except McpError:
            pass
        return result

    def _ensure_initialized(self):
        if not self.initialized: self.initialize()

    def list_tools(self, timeout=30):
        self._ensure_initialized()
        tools, cursor = [], None
        for _ in range(MAX_TOOL_PAGES):
            params = {"cursor": cursor} if cursor else {}
            try:
                result = self._rpc("tools/list", params, timeout=timeout)
            except McpSessionExpired:
                self.initialize(timeout=timeout); result = self._rpc("tools/list", params, timeout=timeout)
            if not isinstance(result, dict): break
            batch = result.get("tools")
            if isinstance(batch, list):
                tools.extend(item for item in batch if isinstance(item, dict) and isinstance(item.get("name"), str))
            cursor = result.get("nextCursor")
            if not cursor or not isinstance(cursor, str): break
        return tools

    def call_tool(self, name, arguments=None, *, on_progress=None, cancel=None, timeout=300):
        self._ensure_initialized()
        params = {"name": name, "arguments": dict(arguments or {})}
        if on_progress is not None:
            params["_meta"] = {"progressToken": uuid.uuid4().hex}
        try:
            raw = self._rpc("tools/call", params, on_progress=on_progress, cancel=cancel, timeout=timeout)
        except McpSessionExpired:
            self.initialize()
            raw = self._rpc("tools/call", params, on_progress=on_progress, cancel=cancel, timeout=timeout)
        return extract_tool_payload(raw, token_provider=self.tokens)


_grant_guard.entry_methods(McpClient, "call_tool")
