# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's tools for an Antigravity session: an MCP server inside Angelo, reached over loopback HTTP. No bpy.

Contract: doc/angelo/ai_providers.rst, "Gemini subscription". ACP lets a client name the MCP servers a session uses
(``session/new`` ``mcpServers``); this one is ``{"type": "http", "name": "angelo", "url": ..., "headers": [...]}``
(``antigravity_cli.SERVER``).
It speaks MCP's Streamable HTTP transport in its plainest form: each JSON-RPC message is one POST, a request is
answered with one ``application/json`` body and a notification with 202; there is no event stream (GET is 405).

Who may call: the server listens on 127.0.0.1 only, at a random path, and every request must carry the session's
random bearer token (compared in constant time), a loopback ``Host`` and no browser ``Origin``. A request without all
of them is answered 403 and reaches nothing. The token lives only in this process and in the child's ``session/new``
request; it is never written to disk.

What a call does: ``tools/list`` is ``claude_direct_schema.tool_list`` (the request's allowed tools, marked to load at
once: ``antigravity/alwaysLoad``); ``tools/call`` runs through ``claude_direct.DirectRequest`` exactly as on Claude's
direct route: validation, ``Controller.request_tool`` (Angelo's approval card, Undo, journaling, script consent),
one call at a time in arrival order, the same result presentation. Each HTTP request is bound to the turn current
when it arrives (``admit``, given this server, before its body is read: only the current process's server binds a
turn), and the provider runs it only while that same turn and its process are current, once per call id
(``antigravity_provider``). A whole body must have arrived within ``READ_SECONDS``, checked once more after the last
read; JSON-RPC batches are refused (MCP 2025-06-18 has none). A reply's bookkeeping (``worker_news``) is taken from a
copy and acknowledged only once the reply was written.
"""

import hmac
import json
import queue
import secrets
import threading

from . import worker_news

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")   # MCP revisions this server answers in, newest first.
BODY_LIMIT = 8 * 1024 * 1024
READ_SECONDS = 30
ALWAYS_LOAD = "antigravity/alwaysLoad"   # Antigravity CLI 1.3.3+: the agent gets the tool directly.


def _error(text):
    return {"content": [{"type": "text", "text": json.dumps({"error": text}, separators=(",", ":"))}], "isError": True}


def _short_description(text, limit=160):
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    sentence = clean.split(". ", 1)[0]
    if 20 <= len(sentence) < limit:
        return sentence + "."
    return clean[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def _coerce_arguments(name, arguments):
    if not isinstance(name, str) or not isinstance(arguments, dict):
        return arguments
    from . import schema_dialects, tool_specs
    coerced, _warnings = schema_dialects.coerce_direct_arguments(name, arguments, tool_specs.TOOL_MAP)
    return coerced


class ToolServer:
    """One session's tool server. ``calls`` is the provider's ``tool_call(identity, name, arguments)`` and ``tools``
    its ``tool_list()``; both run on the server's request threads."""

    def __init__(self, server_name, *, tools, calls, admit=lambda server: None):
        self.server_name, self._tools, self._calls, self._admit = server_name, tools, calls, admit
        self.token, self.path = secrets.token_urlsafe(32), "/mcp/" + secrets.token_urlsafe(16)
        self._httpd, self._url = None, None
        self._lock = threading.Lock()
        self.connected, self.listed = threading.Event(), threading.Event()   # The client's MCP initialize, tools/list.
        self.offered = False   # Its descriptor went to a session request: a later session attempt gets a fresh server.
        self.served = frozenset()   # The tool names of the last tools/list answer this server wrote (``proved``).
        self.publishing = threading.Lock()   # One proving answer written and published at a time (``proved``).

    def start(self):
        _Server = _server_class()
        httpd = _Server(("127.0.0.1", 0), _handler(self))
        try:
            threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True,
                             name="AngeloAntigravityTools").start()
        except RuntimeError:
            httpd.server_close()
            raise
        with self._lock:
            self._httpd = httpd
            self._url = "http://127.0.0.1:%d%s" % (httpd.server_address[1], self.path)   # Kept after a close.
        return self

    @property
    def port(self):
        return self._httpd.server_address[1] if self._httpd is not None else None

    def descriptor(self):
        """The ``mcpServers`` entry of ``session/new`` (ACP ``McpServerHttp``)."""
        return {"type": "http", "name": self.server_name, "url": self._url,   # The same once closed: nothing answers.
                "headers": [{"name": "Authorization", "value": "Bearer " + self.token}]}

    def close(self):
        with self._lock:
            httpd, self._httpd = self._httpd, None
        if httpd is not None:
            threading.Thread(target=httpd.shutdown, daemon=True).start()
            httpd.server_close()

    # Admission ---------------------------------------------------------------------------------------------------

    def admitted(self, method, path, headers):
        """Whether one HTTP request may reach the server (module docstring)."""
        if method != "POST" or path != self.path or headers.get("Origin") is not None:
            return False
        host = (headers.get("Host") or "").strip().lower()
        if host not in ("127.0.0.1:%d" % self.port, "localhost:%d" % self.port):
            return False
        offered = (headers.get("Authorization") or "").strip()
        return hmac.compare_digest(offered.encode("utf-8", "replace"), ("Bearer " + self.token).encode("utf-8"))

    # JSON-RPC ---------------------------------------------------------------------------------------------------

    def message(self, message, turn=None):
        """The JSON-RPC answer to one message, or None for a notification (or a response the client sent);
        ``turn`` is the one the HTTP request was bound to as it arrived."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        method, identity = message.get("method"), message.get("id")
        if not isinstance(method, str):
            return None   # A response or a malformed notification: nothing to answer.
        if "result" in message or "error" in message or ("params" in message and not isinstance(
                message["params"], dict)):   # A request that is also a response, or with unreadable params.
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        if "id" not in message:
            return None   # notifications/initialized, notifications/cancelled: nothing to do.
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in PROTOCOLS else PROTOCOLS[0]
            return _result(identity, {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
                                      "serverInfo": {"name": self.server_name, "version": "1"}})
        if method == "ping":
            return _result(identity, {})
        if method == "tools/list":
            if isinstance(identity, bool) or not isinstance(identity, (str, int)):
                return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
            from . import plan_kinds, schema_dialects, tool_specs, v330_tools_registry
            direct_deferred = plan_kinds.DEFERRED_TOOLS - v330_tools_registry.V330_NAMES
            tools = []
            for tool in self._tools():
                safe = dict(tool)
                name = safe.get("name")
                is_core = name not in direct_deferred
                canonical_desc = (tool_specs.TOOL_MAP.get(name) or {}).get("description") or ""
                desc = (canonical_desc or safe.get("description") or "") if is_core else (safe.get("description") or canonical_desc)
                if desc:
                    safe["description"] = _short_description(desc)
                if isinstance(safe.get("inputSchema"), dict):
                    schema = schema_dialects.gemini_safe_schema(safe["inputSchema"])
                    safe["inputSchema"] = (schema_dialects.preserve_compact_descriptions(schema, max_len=72, root=True)
                                           if is_core else schema)
                if is_core:
                    safe["_meta"] = dict(safe.get("_meta") or {}, **{ALWAYS_LOAD: True})
                tools.append(safe)
            return _result(identity, {"tools": tools})
        if method == "tools/call":
            name, arguments = params.get("name"), params.get("arguments")
            if arguments is None:   # Omitted: a call with no arguments (MCP).
                arguments = {}
            if not isinstance(arguments, dict):   # Never run as something it wasn't sent as (r36 NIT 2).
                return {"jsonrpc": "2.0", "id": identity, "error": {"code": -32602, "message": "Invalid params"}}
            # When bound to AntigravityProvider, preserve wire arguments for Boundary.served rawInput correlation;
            # run_call() coerces immediately before DirectRequest.call / validate_call.
            if not hasattr(getattr(self._calls, "__self__", None), "_boundary"):
                arguments = _coerce_arguments(name, arguments)
            try:
                value = self._calls(identity, name, arguments, turn)
            except Exception as error:   # noqa: BLE001 - every call is answered; the error is the result.
                value = _error("This call did not run: %s." % type(error).__name__)
            return _result(identity, value)
        return {"jsonrpc": "2.0", "id": identity, "error": {"code": -32601, "message": "Method not found"}}


    @staticmethod
    def proving(message):
        """Whether ``message``'s written answer can prove something (``proved``): it is then written and published
        under ``publishing``, so two answers never publish out of their write order."""
        return isinstance(message, dict) and message.get("method") in ("initialize", "tools/list")

    def proved(self, message, answer):
        """After ``answer`` to ``message`` was written to an admitted client: a well-formed MCP ``initialize`` (a
        string or integer id, an object of params) is the proof a session reached Angelo's tools (``connected``); a
        ``tools/list`` answer publishes exactly the tool names it carried (``served``, ``listed``)."""
        if not isinstance(message, dict):
            return
        identity = message.get("id")
        if isinstance(identity, bool) or not isinstance(identity, (str, int)):
            return
        if message.get("method") == "initialize" and isinstance(message.get("params"), dict):   # Explicit params.
            self.connected.set()
        elif message.get("method") == "tools/list":
            result = answer.get("result") if isinstance(answer, dict) else None
            tools = result.get("tools") if isinstance(result, dict) else None
            if isinstance(tools, list):
                self.served = frozenset(t["name"] for t in tools if isinstance(t, dict) and isinstance(t.get("name"),
                                                                                                         str))
                self.listed.set()


_SERVER_CLS = None


def _server_class():
    global _SERVER_CLS
    if _SERVER_CLS is None:
        from http.server import ThreadingHTTPServer

        class _Server(ThreadingHTTPServer):
            daemon_threads = True

            def server_bind(self):
                from . import addon_servers
                # Angelo's own server: AllowAddOnServers never refuses it. Only this exact class, its own handler and a
                # loopback port (as team_signin's): a subclass or another handler an add-on brings is an add-on's server.
                if (type(self) is _Server and getattr(self.RequestHandlerClass, "angelo_tool_server", False) is True
                        and self.server_address == ("127.0.0.1", 0)):
                    addon_servers.permit(self.socket)
                super().server_bind()

        _SERVER_CLS = _Server
    return _SERVER_CLS


def _result(identity, value):
    return {"jsonrpc": "2.0", "id": identity, "result": value}


def _handler(server):
    from http.server import BaseHTTPRequestHandler
    class Handler(BaseHTTPRequestHandler):
        angelo_tool_server = True
        protocol_version = "HTTP/1.1"
        server_version = "Angelo"
        timeout = READ_SECONDS   # A body that does not arrive in time ends the request (socket timeout).

        def log_message(self, *_args):   # Never Blender's console: a path or header could carry the token.
            return

        def _plain(self, code):
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):   # noqa: N802 - http.server's naming
            self._plain(403 if not server.admitted("POST", self.path, self.headers) else 405)

        do_DELETE = do_PUT = do_PATCH = do_GET   # noqa: N815

        def do_POST(self):   # noqa: N802
            if not server.admitted("POST", self.path, self.headers):
                return self._plain(403)
            turn = server._admit(server)   # Bound now, before the body, to this server's own process.
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                return self._plain(400)
            if length <= 0 or length > BODY_LIMIT:
                return self._plain(413 if length > BODY_LIMIT else 400)
            body = self._body(length)
            if body is None:
                return self._plain(400)   # Short, or not complete within READ_SECONDS: nothing is dispatched.
            try:
                from .antigravity_rpc import _finite, _no_constant, _unique_members
                message = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_members,
                                     parse_constant=_no_constant, parse_float=_finite)   # As on ACP.
            except (ValueError, UnicodeDecodeError):
                return self._answer({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            if isinstance(message, list):
                return self._answer({"jsonrpc": "2.0", "id": None, "error": {"code": -32600,
                                                                             "message": "Batches are not supported"}})
            answer = server.message(message, turn)
            if answer is None:
                return self._plain(202)
            if not server.proving(message):
                self._answer(answer)
                return
            with server.publishing:   # Written and published together, in write order.
                if self._answer(answer) and "error" not in answer:
                    server.proved(message, answer)

        def _body(self, length):
            """Exactly ``length`` bytes, all within ``READ_SECONDS`` from the first: else None."""
            import time
            deadline, parts, received = time.monotonic() + READ_SECONDS, [], 0
            while received < length:
                if time.monotonic() > deadline:
                    return None
                try:
                    chunk = self.rfile.read1(min(65536, length - received))
                except OSError:
                    return None
                if not chunk:
                    return None
                parts.append(chunk)
                received += len(chunk)
            return b"".join(parts) if time.monotonic() <= deadline else None   # A last read past it counts too.

        def _answer(self, payload):
            news = []
            result = payload.get("result") if isinstance(payload, dict) else None
            if isinstance(result, dict) and worker_news.CARRY in result:   # A copy: the cached result keeps it.
                news.append(result[worker_news.CARRY])
                payload = dict(payload, result={k: v for k, v in result.items() if k != worker_news.CARRY})
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
            except OSError:
                return False   # The agent hung up: what it carried is told again with a later reply (worker_news).
            for item in news:
                worker_news.acknowledge(item)
            return True
    return Handler


def run_call(state, identity, name, arguments):
    """One ``tools/call`` on a request's ``claude_direct.DirectRequest``: run once per call id, in arrival order,
    and wait for its result (a repeat delivery of the same id gets the same answer)."""
    arguments = _coerce_arguments(name, arguments)
    box = queue.SimpleQueue()
    key = ("call", identity)
    if state.admit(key, box.put):
        ticket = state.arrived()
        try:
            value = state.call(name, arguments, ticket)
        except Exception as error:   # noqa: BLE001 - every call is answered; the error is the result.
            value = _error(state.why(error))
        finally:
            state.left()
        state.answered(key, value)
    return box.get()
