# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's MCP server for external AI apps: a stdio launcher over the local CLI socket.

An MCP client (Claude Code, Codex, Claude Desktop, Cursor, VS Code or any other) starts this with Angelo's bundled
Python in isolated mode::

    <Angelo Python> -I <Angelo scripts>/angelo/angelo_mcp.py --client claude-code

It speaks MCP's stdio transport (newline-delimited JSON-RPC 2.0 on stdin and stdout; nothing else is ever written to
stdout) and forwards each tool call to the running Angelo as an ``agent`` command over the private socket
(``cli_client``), proving both the launch token and the app's own key (``external_clients``). There is no TCP, UDP
or HTTP listener. The app works through Angelo's agent and never calls a tool: Angelo's MCP is an interface to
Angelo's own agent, which the app starts and supervises like a sub-session (doc/angelo/external_mcp.rst).

* ``tools/list``: the agent tools (``external_mcp_tools``), computed here, so a client that starts before Angelo still
  sees them; the tools themselves are ``external_mcp_agent.AgentTools`` (the long poll included).
* ``notifications/cancelled`` stops waiting and sends nothing more, as MCP requires; work already in Angelo goes on
  (only the person's Stop or ``angelo_stop`` stops it).

Pure standard library and no ``bpy``."""

import argparse
import difflib
import json
import os
import signal
import sys
import threading
from pathlib import Path

from . import agent_discovery_guides, cli_client, external_places
from . import external_cli_protocol as protocol
from .external_clients import AppRegistry, record_reported
from .external_mcp_agent import AgentTools
from .external_mcp_direct import DirectTools
from .external_mcp_hidden import HIDDEN_NAMES, HiddenTools
from . import external_mcp_tools as _mcp_tools
from .external_mcp_tools import AGENT_NAMES, CATALOG_TOOL_NAME, PART_NAMES, app_tools, mcp_mode

SERVER_NAME = "angelo"
SERVER_TITLE = "Angelo (Hyperbond Studio)"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_CANCELLED = 256   # Cancellations held for calls still open (each is dropped when its call ends).
NOT_CONNECTED = ("This app is not connected to Angelo. In Angelo open Preferences > AI Providers > External AI apps "
                 "and connect it, then retry.")


def _version():
    try:
        return ".".join(map(str, __import__(__package__).bl_info["version"]))
    except Exception:  # noqa: BLE001 - the version is display data only.
        return "1"


def _negotiate_mode(params):
    """Read optional client-negotiated MCP mode ('headless'/'compact'/'deferred'/'full') from initialize params."""
    if not isinstance(params, dict):
        return None
    caps = params.get("capabilities") if isinstance(params.get("capabilities"), dict) else {}
    exp = caps.get("experimental") if isinstance(caps.get("experimental"), dict) else {}
    exp_angelo = exp.get("angelo") if isinstance(exp.get("angelo"), dict) else {}
    angelo_cap = caps.get("angelo") if isinstance(caps.get("angelo"), dict) else {}
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    for raw in (exp_angelo.get("mode"), angelo_cap.get("mode"), exp.get("angeloMode"), exp.get("angelo_mcp_mode"),
                meta.get("angeloMode"), params.get("mode")):
        val = str(raw or "").strip().lower()
        if val in {"headless", "compact", "deferred", "full"}:
            return val
    return None


def _catalog_summary_text(result):
    """Concise human/agent one-line summary for MCP text content (full payload lives in structuredContent)."""
    if result.get("batch"):
        if isinstance(result.get("results"), dict):
            parts = [(_catalog_summary_text(sub) if isinstance(sub, dict) else f"{qk}: {', '.join(map(str, sub))}" if isinstance(sub, list) else str(sub))
                     for qk, sub in result["results"].items()]
            return "; ".join(p for p in parts if p) or "Batch catalog search completed."
        ref = result.get("full_ref")
        return f"Batch catalog search truncated (use SLICE {ref})." if ref else "Batch catalog search completed."
    if result.get("family_index"):
        return f"Action family index: {int(result.get('total_actions', 0))} actions across {int(result.get('domain_count', 0))} domains."
    matches = result.get("matches") or []
    scope = str(result.get("scope") or "ACTION").upper()
    if scope == "PROFILE":
        profs = result.get("profiles") or []
        names = ", ".join(p["profile"] if isinstance(p, dict) else str(p) for p in profs)
        return f"Studio profile pack(s): {names} ({int(result.get('action_count', len(profs)))} actions)."
    query = result.get("query", "")
    if scope == "FEATURE":
        total = int(result.get("total_features", len(matches)))
        names = ", ".join(str(m.get("id", m.get("kind", ""))) for m in matches[:10])
        return f"Found {len(matches)}/{total} features for {query!r}: {names}" if matches else f"Found 0/{total} features for {query!r}."
    if scope == "TOOL":
        total = int(result.get("total_tools", len(matches)))
        names = ", ".join(f"{m.get('name', m.get('kind', ''))}{' [via ' + m['call_via'] + ']' if m.get('call_via') else ''}" for m in matches[:10])
        unavail = result.get("unavailable_in_mode") or []
        u_note = f" Unavailable in mode: {unavail[0].get('tool')} -> {unavail[0].get('use_instead', '')}" if unavail else ""
        return (f"Found {len(matches)}/{total} tools for {query!r}: {names}.{u_note}" if matches
                else f"Found 0/{total} callable tools for {query!r}.{u_note}")
    if scope == "NODE_TYPE":
        total = int(result.get("total_matched", len(matches)))
        names = ", ".join(str(m.get("bl_idname", "")) for m in matches[:10])
        return f"Found {len(matches)}/{total} node types for {query!r}: {names}" if matches else f"Found 0/{total} node types for {query!r}."
    total = int(result.get("total_actions", 0))
    if not matches:
        return f"Found 0/{total} actions for {query!r}."
    kinds = ", ".join(str(m.get("kind", "")) for m in matches[:10])
    extra = f" (+{len(matches) - 10} more)" if len(matches) > 10 else ""
    mode_note = " [compact]" if result.get("compact") else ""
    q_part = f" for {query!r}" if query else ""
    return f"Found {len(matches)}/{total} actions{q_part}{mode_note}: {kinds}{extra}"


def _coerce_arguments(name, arguments):
    if not isinstance(name, str) or not isinstance(arguments, dict) or not arguments or name in HIDDEN_NAMES or name in AGENT_NAMES or name == _mcp_tools.CALL_TOOL_NAME:
        return arguments
    from . import schema_dialects
    if name == CATALOG_TOOL_NAME:
        from . import v330_tools_registry; tool_map = {CATALOG_TOOL_NAME: v330_tools_registry.CATALOG_SEARCH_TOOL}
    elif name in PART_NAMES:
        from .external_mcp_tools import PART_TOOLS; tool_map = {t["name"]: t for t in PART_TOOLS}
    elif name in _mcp_tools.DIRECT_NAMES:
        from . import tool_specs; tool_map = tool_specs.TOOL_MAP
    else: return arguments
    coerced, _warnings = schema_dialects.coerce_direct_arguments(name, arguments, tool_map)
    return coerced


class Server(AgentTools, DirectTools, HiddenTools):
    def __init__(self, client, state_directory, stdout=None, *, mode=None, profiles=()):
        self.client, self.state = client, Path(state_directory)
        self.stdout = stdout or sys.stdout
        self.mode = mode
        self.default_profiles = tuple(profiles or ())
        self._negotiated_mode = None
        self._protocol_version = None
        self._write_lock = threading.Lock()
        self._cancelled = set()
        self._delivery_hooks = {}
        self._transport_local = threading.local()
        self._lock = threading.Lock()

    def _active_mode(self):
        return self.mode if self.mode is not None else (self._negotiated_mode or mcp_mode())

    # Transport ------------------------------------------------------------------------------------

    def send(self, message, *, on_sent=None):
        line = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
        with self._write_lock:
            self.stdout.write(line + "\n")
            self.stdout.flush()
            if callable(on_sent):
                try:
                    on_sent()
                except Exception:  # noqa: BLE001
                    pass

    def serve(self, stdin=None):
        stdin = stdin or sys.stdin
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                self.send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                continue
            for item in message if isinstance(message, list) else [message]:
                self.dispatch(item)

    def dispatch(self, message):
        if not isinstance(message, dict):
            return
        method, identity = message.get("method"), message.get("id")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method is None:
            return   # A response to nothing we sent.
        if method == "notifications/cancelled":
            with self._lock:   # Bounded: a cancellation for no open call is dropped when its call ends or ages out.
                if len(self._cancelled) < MAX_CANCELLED:
                    self._cancelled.add(json.dumps(params.get("requestId")))
            return
        if identity is None:
            return   # notifications/initialized and the like.
        if method == "tools/call":
            try:
                threading.Thread(target=self._call, args=(identity, params), daemon=True, name="AngeloMcpCall").start()
            except RuntimeError as error:   # No thread to run it: answered as not run; the bridge keeps serving.
                self.send({"jsonrpc": "2.0", "id": identity,
                           "result": _text_error("Angelo's MCP launcher could not run this call: %s" % error)})
            return
        try:
            result = self.answer(method, params)
        except ValueError as err:
            return self.send({"jsonrpc": "2.0", "id": identity, "error": {"code": -32602, "message": str(err)}})
        except LookupError:
            return self.send({"jsonrpc": "2.0", "id": identity, "error": {"code": -32601, "message": "Method not found"}})
        self.send({"jsonrpc": "2.0", "id": identity, "result": result})

    # Answers ------------------------------------------------------------------------------------

    def connected(self):
        return AppRegistry(self.state).load().get(self.client) is not None

    def answer(self, method, params):
        if method == "initialize":
            requested = params.get("protocolVersion")
            try:   # The name the card shows for a connected app (MW-5); never in the way of the handshake.
                if self.connected():
                    record_reported(self.state, self.client, params.get("clientInfo"))
            except (OSError, PermissionError):
                pass
            if self.mode is None and mcp_mode() != "headless":
                negotiated = _negotiate_mode(params)
                if negotiated is not None:
                    self._negotiated_mode = negotiated
            active_mode = self._active_mode()
            text = app_tools(mode=active_mode, state_directory=self.state)["instructions"] if self.connected() else NOT_CONNECTED
            mismatch = cli_client.endpoint_mismatch(self.state) if self.connected() else ""
            if mismatch:   # Another Angelo build holds access: every call says so too (cli_client.connect).
                text = mismatch + "\n\n" + text
            negotiated_proto = requested if requested in PROTOCOLS else PROTOCOLS[0]
            self._protocol_version = negotiated_proto
            return {"protocolVersion": negotiated_proto,
                    "capabilities": {"tools": {"listChanged": False},
                                     "resources": {"listChanged": False},
                                     "experimental": {"angelo": {"mode": active_mode,
                                                                 "supportedModes": ["headless", "compact", "deferred", "full"]}}},
                    "serverInfo": {"name": SERVER_NAME, "title": SERVER_TITLE, "version": _version()},
                    "instructions": text}
        if method == "ping":
            return {}
        if method == "tools/list":
            active_mode = self._active_mode()
            return {"tools": app_tools(mode=active_mode, state_directory=self.state)["tools"] if self.connected() else []}
        if method == "resources/list":
            return {"resources": agent_discovery_guides.list_resources() if self.connected() else []}
        if method == "resources/read":
            if not self.connected():
                raise ValueError(NOT_CONNECTED)
            uri = str(params.get("uri") or "").strip()
            try:
                return agent_discovery_guides.read_resource(uri)
            except KeyError:
                raise ValueError(f"Unknown resource URI: {uri!r}")
        if method in {"prompts/list", "resources/templates/list"}:
            return {"prompts" if method == "prompts/list" else "resourceTemplates": []}
        if method == "logging/setLevel":
            return {}
        raise LookupError(method)

    def _cancelled_request(self, identity):
        with self._lock:
            return json.dumps(identity) in self._cancelled

    def _progress(self, params, count, message):
        token = (params.get("_meta") or {}).get("progressToken") if isinstance(params.get("_meta"), dict) else None
        if token is not None:
            self.send({"jsonrpc": "2.0", "method": "notifications/progress",
                       "params": {"progressToken": token, "progress": count, "message": message}})

    def _defer_transport_delivery(self):
        return bool(getattr(self._transport_local, "active", False))

    def _register_delivery_hook(self, identity, hook):
        if callable(hook):
            with self._lock:
                self._delivery_hooks[json.dumps(identity)] = hook

    def _pop_delivery_hook(self, key):
        with self._lock:
            return self._delivery_hooks.pop(key, None)

    def _sync_sent_delivery(self):
        """Wait for any in-flight stdout write and its ``on_sent`` read-delivery credit to finish."""
        with self._write_lock:
            pass

    def _call(self, identity, params):
        key = json.dumps(identity)
        self._transport_local.active = True
        try:
            result = self.call(identity, params)
        except Exception as error:  # noqa: BLE001 - every call is answered; the error is the result.
            result = _text_error("Angelo's MCP launcher failed: %s: %s" % (type(error).__name__, error))
        finally:
            self._transport_local.active = False
        hook = self._pop_delivery_hook(key)
        if result is not None and not self._cancelled_request(identity):
            self.send({"jsonrpc": "2.0", "id": identity, "result": result}, on_sent=hook)
        with self._lock:   # Its call ended: the cancellation is spent, so the set never grows past the open calls.
            self._cancelled.discard(key)

    def request(self, request, wait=0.0):
        """One request to Angelo over the private socket, proving this app's key; the envelope it answers."""
        key = AppRegistry(self.state).key(self.client)
        if key is None:
            return protocol.envelope("unavailable", NOT_CONNECTED)
        return cli_client.run(request, self.state, self.client, wait + cli_client.RESPONSE_MARGIN, key=key)

    def _catalog_search_call(self, arguments):
        from . import v330_tools_registry
        allowed_keys = set(v330_tools_registry.CATALOG_SEARCH_TOOL["inputSchema"]["properties"])
        try:
            validated = v330_tools_registry.validate_v330_tool(CATALOG_TOOL_NAME, arguments)
        except ValueError as err:
            msg = str(err)
            unknown = [k for k in (arguments if isinstance(arguments, dict) else {}) if k not in allowed_keys]
            if unknown:
                bad_key = unknown[0]
                hint = {
                    "ok": False,
                    "error_code": "UNKNOWN_PARAMETER",
                    "tool": CATALOG_TOOL_NAME,
                    "field": bad_key,
                    "received": bad_key,
                    "allowed_fields": sorted(allowed_keys),
                }
                close = difflib.get_close_matches(bad_key, sorted(allowed_keys), n=2, cutoff=0.4)
                if close:
                    hint["did_you_mean"] = close[0]
            else:
                hint = {"ok": False, "error_code": "VALIDATION_ERROR", "tool": CATALOG_TOOL_NAME, "message": msg}
            payload = {"code": "invalid", "message": msg, "recovery_hint": hint}
            return {"content": [{"type": "text", "text": msg}], "structuredContent": payload, "isError": True}
        from . import mcp_tool_routing as _mtr
        tctx = _mtr.mode_tool_catalog_context(self._active_mode()) if validated.get("scope") == "TOOL" else None
        result = v330_tools_registry.execute_catalog_search(validated, tool_context=tctx)
        if self._active_mode() == "headless":
            from . import coding_agent_dispatch, context_budget
            bg = self._get_background()
            st = coding_agent_dispatch.session_store(bg) if bg is not None else context_budget.default_store()
            explicit_lookup = bool(
                validated.get("include_schema") or validated.get("kinds")
                or validated.get("studios") or validated.get("profile")
            )
            cat_budget = (context_budget.EXPLICIT_CATALOG_MAX_BYTES if explicit_lookup
                          else context_budget.DEFAULT_CATALOG_MAX_BYTES)
            result = context_budget.compact_payload_to_budget(
                result, tag="angelo_action_catalog_search", max_bytes=cat_budget, store=st,
            )
        text = (json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                if (self._protocol_version and self._protocol_version < "2025-06-18")
                else _catalog_summary_text(result))
        return {"content": [{"type": "text", "text": text}], "structuredContent": result, "isError": False}

    def _unknown_tool_error(self, name):
        text = "Unknown tool %r: call tools/list for Angelo's available tools" % (name,)
        candidates = sorted(_mcp_tools.ALL_NAMES | {CATALOG_TOOL_NAME, _mcp_tools.CALL_TOOL_NAME})
        close = difflib.get_close_matches(str(name or ""), candidates, n=3, cutoff=0.4)
        hint = {
            "ok": False,
            "error_code": "UNKNOWN_TOOL",
            "tool": str(name or ""),
            "message": text,
        }
        if close:
            hint["did_you_mean"] = close[0]
            hint["suggestions"] = close
        try:
            from .agent_catalog_ux import format_self_healing_error, _collect_all_actions
            schemas, _notes, _sk = _collect_all_actions()
            if str(name or "") in schemas:
                action_hint = format_self_healing_error(str(name), "Run scene actions inside angelo_scene_program")
                hint["run_via"] = "angelo_scene_program"
                hint["minimal_example"] = {"mode": "APPLY", "operations": [action_hint["minimal_example"]]}
        except Exception:  # noqa: BLE001
            pass
        payload = {"code": "invalid", "message": text, "recovery_hint": hint}
        return {"content": [{"type": "text", "text": text}], "structuredContent": payload, "isError": True}

    def call(self, identity, params):
        from . import headless_zero_lifecycle as _hzl, schema_dialects as _sd
        name, arguments = params.get("name"), params.get("arguments")
        raw_args = arguments if isinstance(arguments, dict) else {}
        arguments = _coerce_arguments(name, raw_args)
        with _sd.skip_double_coercion(name, arguments):
            return self._call_dispatch(identity, name, arguments, params, _hzl)

    def _call_dispatch(self, identity, name, arguments, params, _hzl):
        from . import headless_mcp_contract as _hmc, mcp_tool_routing as _mtr
        if name == CATALOG_TOOL_NAME: return self._catalog_search_call(arguments)
        if name == _mtr.CALL_TOOL_NAME: return _mtr.dispatch_call_tool(self, identity, arguments, params=params)
        is_headless = self._active_mode() == "headless"
        if is_headless and name in _hmc.HEADLESS_TOOL_SET:
            scope = _hmc.acts_on(name)
        else:
            if name not in _mcp_tools.ALL_NAMES: return self._unknown_tool_error(name)
            scope = _hmc.acts_on(name)
            if is_headless and (scope in ("window", "parallel", "hidden_control") or name not in _mtr.headless_callable_tools()):
                return _mtr.headless_refusal_response(name, scope)
        arguments, auto_open_meta = _hzl.maybe_auto_open_session(self, name, arguments)
        if isinstance(auto_open_meta, dict) and auto_open_meta.get("error_result") is not None:
            return auto_open_meta["error_result"]
        if scope in ("window", "parallel") and (self._get_background() is not None or getattr(self, "_background_expired", False)):
            payload = {
                "code": "SESSION_MISMATCH",
                "message": (f"{name} acts on Angelo's desktop window, not the active background file session. "
                            "Use angelo_query / angelo_view for the open background file, or call angelo_close_file first."),
                "acts_on": scope,
                "active_session": "background",
            }
            return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}],
                    "structuredContent": payload, "isError": True}
        if name == "angelo_scene_program":
            from .agent_catalog_ux import is_pure_catalog_program, run_pure_catalog_program
            if is_pure_catalog_program(arguments):
                value = run_pure_catalog_program(arguments, tool_context=_mtr.mode_tool_catalog_context(self._active_mode()))
                summary = "; ".join(
                    _catalog_summary_text(op.get("result") or {}) for op in value.get("operation_results") or ()
                ) or "Catalog search completed."
                text = (json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                        if (self._protocol_version and self._protocol_version < "2025-06-18")
                        else summary)
                return _hzl.attach_auto_open_meta(
                    {"content": [{"type": "text", "text": text}], "structuredContent": value, "isError": False},
                    auto_open_meta,
                )
        if auto_open_meta is None:
            auto_open_meta = _hzl.maybe_auto_open_default_blank_session(self, name, arguments)
            if isinstance(auto_open_meta, dict) and auto_open_meta.get("error_result") is not None:
                return auto_open_meta["error_result"]
        if name in HIDDEN_NAMES:   # Angelo without its window (doc/angelo/mcp_headless_window.rst).
            result = self.hidden_tool(name, arguments)
            if result is not None:
                return _hzl.attach_auto_open_meta(result, auto_open_meta)
            name, arguments = "angelo_read", {"wait_seconds": 3}   # A decline is a row there: read it.
        if (is_headless and name in _hmc.HEADLESS_TOOL_SET) or name in PART_NAMES or (name not in AGENT_NAMES and name in _mcp_tools.DIRECT_NAMES):
            return _hzl.attach_auto_open_meta(self.direct(identity, name, arguments, params), auto_open_meta)
        return _hzl.attach_auto_open_meta(self.agent(identity, name, arguments, params), auto_open_meta)


def _text_error(text):
    return {"content": [{"type": "text", "text": text}], "isError": True}


def utf8_stdio(streams=None):
    """MCP's stdio is UTF-8 JSON-RPC, one message per ``\n``-ended line, whatever the locale. Python picks the locale's
    encoding for pipes (Windows: the ANSI code page, e.g. cp1252, which ``-I`` keeps since it ignores PYTHONUTF8 and
    PYTHONIOENCODING): a prompt's non-ASCII text arrived garbled there, and a reply character outside the code page
    ended the launcher. Text-mode Windows would also turn ``\n`` into ``\r\n``."""
    stdin, stdout, stderr = streams or (sys.stdin, sys.stdout, sys.stderr)
    for stream, options in ((stdin, {"encoding": "utf-8", "errors": "replace"}),
                            (stdout, {"encoding": "utf-8", "errors": "strict", "newline": "\n"}),
                            (stderr, {"encoding": "utf-8", "errors": "backslashreplace"})):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(**options)


def main(argv=None, environ=None):
    environ = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(prog="angelo-mcp", description="Angelo's MCP server (stdio) for external AI apps.")
    parser.add_argument("--client", required=True, help="this app's name as connected in Angelo (e.g. claude-code)")
    parser.add_argument("--state-dir", help="Angelo agent state directory (default: as the angelo CLI finds it)")
    parser.add_argument("--mode", choices=("headless", "compact", "deferred", "full"), default=None,
                        help="MCP tool discovery mode (default: ANGELO_MCP_MODE env or 'compact')")
    parser.add_argument("--profile", default=None,
                        help="Optional comma-separated studio profiles pre-attached on open_file (e.g. anime,environment)")
    options = parser.parse_args(argv)
    if not protocol.valid_label(options.client):
        parser.error("--client must be 1-32 characters from [A-Za-z0-9._-]")
    state = Path(options.state_dir) if options.state_dir else cli_client.default_state_directory(environ)
    # The account store and console the person's window uses, never the app's settings' (external_places): this check,
    # the hidden Angelo it may start (its environment is this one) and every policy read below.
    external_places.follow(state, environ)
    utf8_stdio()
    # MCP owns stdout: anything stray must go to stderr, never into the JSON-RPC stream.
    stdout, sys.stdout = sys.stdout, sys.stderr
    pinned_mode = options.mode or (mcp_mode(environ) if str(environ.get("ANGELO_MCP_MODE", "") or "").strip() else None)
    from . import studio_profiles
    default_profiles = (studio_profiles.parse_profile_names(options.profile)[0] if options.profile
                        else studio_profiles.env_default_profiles(environ))
    server = Server(options.client, state, stdout=stdout, mode=pinned_mode, profiles=default_profiles)
    server.state_override = state if options.state_dir else None   # A hidden Angelo it starts uses this folder too.
    prev_signals = []
    if threading.current_thread() is threading.main_thread():
        def _terminate(_signum, _frame): raise SystemExit(0)
        for sig_name in ("SIGTERM", "SIGBREAK"):
            if (sig := getattr(signal, sig_name, None)) is not None:
                try: prev_signals.append((sig, signal.signal(sig, _terminate)))
                except (OSError, ValueError): pass
    try:
        server.serve(sys.stdin)
    except SystemExit:
        pass
    finally:
        server.end_sessions()   # Flush deferred .blend edits on EOF, SIGTERM (macOS/Linux), or SIGBREAK (Windows).
        for sig, prev in prev_signals:
            try: signal.signal(sig, prev)
            except (OSError, ValueError): pass
    return 0
