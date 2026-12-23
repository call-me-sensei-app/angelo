# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What Angelo says to and accepts from the Antigravity ACP server: handshake, sign-in, configuration, the boundary.

Contract: doc/angelo/ai_providers.rst, "Gemini subscription". Protocol: Agent Client Protocol v1
(agentclientprotocol.com, read 2026-11-30) as Google's "Other editors (ACP)" page describes ``agy acp``. No bpy.

* **Handshake** (``initialize``): protocol version 1, no file-system or terminal capability offered (the agent gets no
  client file or shell access), and the server must offer the personal Google sign-in (``PERSONAL``, of the agent
  type); anything else is refused. HTTP MCP servers (Angelo's tools: ``antigravity_mcp``) are proven by behaviour,
  not by the advertisement: a server that says ``http`` is false is refused here, and one that says nothing (Antigravity
  CLI 1.5.21 sends no ``mcpCapabilities``) is accepted only once it has actually connected to Angelo's tool server
  after ``session/new`` or ``session/load`` (``antigravity_launch``, ``TOOLS_SECONDS``; else ``NO_TOOLS``). Field
  names are read in ACP's camelCase or the snake_case copy a server may also send (``field``); spellings that
  disagree are refused.
* **Sign-in** (``authenticate``): only ``PERSONAL``, only after the person's click (``antigravity_signin``). A
  session that needs a sign-in fails with ``SignInRequired`` (ACP's ``Authentication required``, code -32000).
* **Configuration** (``configure``, ``apply_model``, and ``apply_effort``): the session's model option set to the
  requested Gemini 4 model itself (Gemini 4 Carbon or Gemini 4 Neon via ``model_choice``: the one choice whose value
  matches, else the one whose name matches; none or several refuse), the mode to the default mode (asks before acting)
  whether the server reports it as a config option or as the older ``modes`` field, and the thinking level to the
  request's effort (including ``xhigh`` on Gemini 4 Neon). After the last write every value is
  checked together against what the server reports; anything else refuses the session. The boundary watches the
  session's configuration from the moment it exists, so an update the server sends between a setter's answer and the
  end of configuration counts too; whenever Angelo narrows what an option may hold, the latest value the server
  reported is checked again. A later update that moves the model, mode or level away ends the turn (``Boundary``).
  A thinking level the session doesn't offer is refused (never a silent other level); a session that offers no levels
  at all runs at the CLI's own level only when the person chose none.
* **The boundary** (``Boundary``, ``own_tool``): in ``antigravity_boundary``, re-exported here.
"""

import re
import threading

from .antigravity_boundary import HARMLESS_KINDS, OWN_KINDS, Boundary, own_tool  # noqa: F401  (their home)
from .antigravity_rpc import AcpError

PROTOCOL_VERSION = 1
AUTH_REQUIRED = -32000
PERSONAL = "oauth-personal"
CARBON = "gemini-4-carbon"
NEON = "gemini-4-neon"
ADMITTED_GEMINI_MODELS = (CARBON, NEON)
DEFAULT_MODE = "default"
CLIENT_CAPABILITIES = {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}
HANDSHAKE_SECONDS, SESSION_SECONDS, SIGN_IN_SECONDS, OPTION_SECONDS = 60, 120, 600, 60
TOOLS_SECONDS = 20   # After the session's answer: the CLI must have connected to Angelo's tool server by then.
_UNSET = object()
EFFORT_LEVELS = ("low", "medium", "high", "xhigh")
MODEL_EFFORT_LEVELS = {
    CARBON: ("low", "medium", "high"),
    NEON: ("low", "medium", "high", "xhigh"),
}
_EFFORT_ALIASES = {"xhigh": ("xhigh", "extra-high")}
STOP_REASONS = frozenset({"end_turn", "max_tokens", "max_turn_requests", "refusal", "cancelled"})
class Refused(RuntimeError):
    """The server or session is not one Angelo may use: ``reason`` is a message id (``gemini_subscription``)."""

    def __init__(self, reason, **fields):
        super().__init__(reason)
        self.reason, self.fields = reason, fields


class SignInRequired(Refused):
    """``exact``: the server answered ACP's own "Authentication required" (code -32000), the only answer that counts
    as a home being signed out when that is the evidence (``antigravity_signin``'s isolation check)."""

    def __init__(self, reason, exact=False, **fields):
        super().__init__(reason, **fields)
        self.exact = exact


def normalized(text):
    return re.sub(r"[\s_\-]+", "-", text.strip().lower()) if isinstance(text, str) else ""


def field(mapping, name, default=None):
    """``mapping[name]`` in ACP's camelCase, or the snake_case copy a server may send instead or as well (Antigravity
    CLI 1.5.21 sends both). Two spellings that disagree raise ``Refused(PROTOCOL)``: never a guess between them."""
    from . import gemini_subscription as text
    if not isinstance(mapping, dict):
        return default
    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
    camel_value, snake_value = mapping.get(name, _UNSET), mapping.get(snake, _UNSET) if snake != name else _UNSET
    if camel_value is not _UNSET and snake_value is not _UNSET and _json(camel_value) != _json(snake_value):
        raise Refused(text.PROTOCOL)   # Compared as JSON: true and 1 are not the same answer.
    value = camel_value if camel_value is not _UNSET else snake_value
    return default if value is _UNSET else value


def _json(value):
    import json
    try:
        return json.dumps(value, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError):
        return object()   # Not JSON: equal to nothing.


def advertises_http(result):
    """True or False when the server says whether it takes HTTP MCP servers, None when it says nothing."""
    capabilities = field(result, "agentCapabilities")
    mcp = field(capabilities, "mcpCapabilities") if isinstance(capabilities, dict) else None
    if not isinstance(mcp, dict) or "http" not in mcp:
        return None
    return mcp["http"] is True


def initialize(connection):
    """The server's initialize result, refused unless it is protocol 1, offers ``PERSONAL`` and doesn't say it can't
    take HTTP MCP servers (module docstring: a silent one is proven by its connection instead)."""
    from . import gemini_subscription as text
    result = connection.request("initialize", {"protocolVersion": PROTOCOL_VERSION,
                                               "clientCapabilities": CLIENT_CAPABILITIES,
                                               "clientInfo": {"name": "angelo", "title": "Angelo", "version": "2"}},
                                HANDSHAKE_SECONDS)
    if not isinstance(result, dict) or field(result, "protocolVersion") != PROTOCOL_VERSION:
        raise Refused(text.PROTOCOL)
    methods = field(result, "authMethods")
    methods = methods if isinstance(methods, list) else []
    if not any(isinstance(m, dict) and m.get("id") == PERSONAL and m.get("type", "agent") == "agent" for m in methods):
        raise Refused(text.NO_PERSONAL)
    if advertises_http(result) is False:
        raise Refused(text.NO_HTTP_TOOLS)
    return result


def send_authenticate(connection):
    """Queue the personal Google sign-in in the browser (the server opens it): its ticket, waited on for
    ``SIGN_IN_SECONDS``. Only ever ``PERSONAL``."""
    return connection.send("authenticate", {"methodId": PERSONAL})


def signed_out(error):
    return isinstance(error, AcpError) and (error.code == AUTH_REQUIRED or "authentication required" in str(error).lower())


def new_session(connection, cwd, mcp_server, on_answer=None):
    """``(session id, result)`` of a new session with Angelo's MCP server; SignInRequired when not signed in.
    ``on_answer`` (``AcpConnection.send``'s) sees the answer in the wire's order: before any update that follows it."""
    from . import gemini_subscription as text
    try:
        result = connection.wait(connection.send("session/new", {"cwd": str(cwd), "mcpServers": [mcp_server]},
                                                 on_answer=on_answer), SESSION_SECONDS)
    except AcpError as error:
        if signed_out(error):
            raise SignInRequired(text.SIGN_IN, exact=error.code == AUTH_REQUIRED) from error
        raise
    if not isinstance(result, dict) or not isinstance(result.get("sessionId"), str) or not result["sessionId"]:
        raise Refused(text.PROTOCOL)
    return result["sessionId"], result


def _choices(option):
    """The flat ``{value, name}`` choices of a select option (groups flattened)."""
    found = []
    for entry in option.get("options") or ():
        if isinstance(entry, dict) and isinstance(entry.get("options"), list):
            found += [item for item in entry["options"] if isinstance(item, dict)]
        elif isinstance(entry, dict):
            found.append(entry)
    return [item for item in found if isinstance(item.get("value"), str)]


def option_of(options, category):
    """The one select option of ``category`` (or with that id), in the server's order; None if there is none."""
    for option in options if isinstance(options, list) else ():
        if (isinstance(option, dict) and option.get("type") == "select" and isinstance(option.get("id"), str)
                and category in (option.get("category"), option.get("id"))):
            return option
    return None


def model_id(value):
    """A model value's own id: normalized, its last path segment (``models/gemini-4-carbon`` is ``gemini-4-carbon``)."""
    return normalized(value).rsplit("/", 1)[-1]


def model_choice(option, target_model=CARBON):
    """The model choice matching ``target_model`` (``gemini-4-carbon`` or ``gemini-4-neon``), else None."""
    target = model_id(target_model) or CARBON
    if target not in ADMITTED_GEMINI_MODELS:
        return None
    choices = _choices(option) if option else []
    by_value = {c["value"] for c in choices if model_id(c["value"]) == target}
    if len(by_value) == 1:
        return next(c for c in choices if c["value"] in by_value)
    if by_value:
        return None
    by_name = {c["value"] for c in choices if normalized(c.get("name")) == target
               and not model_id(c["value"]).startswith("gemini-")}
    return next(c for c in choices if c["value"] in by_name) if len(by_name) == 1 else None


def carbon_choice(option):
    """The model choice that is Gemini 4 Carbon itself (kept for compatibility)."""
    return model_choice(option, CARBON)


def neon_choice(option):
    """The model choice that is Gemini 4 Neon itself."""
    return model_choice(option, NEON)


def _set(connection, session_id, option, value, boundary=None):
    """Set ``option`` to ``value``; the server's full option list after it (checked together by ``_verify``). The
    ``boundary`` takes the answer's values as the latest the server reported, in the wire's order."""
    from . import gemini_subscription as text

    def observe(waiter):
        reported = waiter.result.get("configOptions") if isinstance(waiter.result, dict) else None
        if boundary is not None and isinstance(reported, list):
            boundary.observe(reported)
    result = connection.wait(connection.send("session/set_config_option", {"sessionId": session_id,
                                                                           "configId": option["id"], "value": value},
                                             on_answer=observe), OPTION_SECONDS)
    after = result.get("configOptions") if isinstance(result, dict) else None
    if not isinstance(after, list):
        raise Refused(text.PROTOCOL)
    return after


def _legacy_mode(result):
    modes = result.get("modes") if isinstance(result, dict) else None
    return modes if isinstance(modes, dict) and "currentModeId" in modes else None


def _verify(options, wanted, legacy=None):
    """Every wanted ``{option id: value}`` as the server reports it now; a legacy mode, if any, the default."""
    from . import gemini_subscription as text
    for identity, value in wanted.items():
        current = next((o for o in options if isinstance(o, dict) and o.get("id") == identity), None)
        if current is None or current.get("currentValue") != value:
            raise Refused(text.NOT_KEPT)
    if legacy is not None and normalized(legacy.get("currentModeId")) != DEFAULT_MODE:
        raise Refused(text.NO_DEFAULT_MODE)


def _no_model_error(target_model):
    from . import gemini_subscription as text
    if target_model == CARBON:
        return Refused(text.NO_CARBON)
    safe = re.sub(r"[^a-z0-9._-]", "", str(target_model or ""))[:64] or CARBON
    return Refused(text.NO_MODEL, model=safe)


def configure(connection, session_id, result, effort, chosen=True, boundary=None, requested_model=CARBON):
    """Requested Gemini 4 model (Carbon or Neon), default mode and ``effort``, verified after the last write."""
    from . import gemini_subscription as text
    options = result.get("configOptions") if isinstance(result.get("configOptions"), list) else []
    model = option_of(options, "model")
    target_model = model_id(requested_model) or CARBON
    selected = model_choice(model, target_model)
    if selected is None:
        raise _no_model_error(target_model)
    wanted = {model["id"]: selected["value"]}
    if model.get("currentValue") != selected["value"]:
        options = _set(connection, session_id, model, selected["value"], boundary)
    mode = option_of(options, "mode")
    legacy = _legacy_mode(result)
    if mode is not None:
        default = next((c for c in _choices(mode) if normalized(c["value"]) == DEFAULT_MODE), None)
        if default is None:
            raise Refused(text.NO_DEFAULT_MODE)
        wanted[mode["id"]] = default["value"]
        if mode.get("currentValue") != default["value"]:
            options = _set(connection, session_id, mode, default["value"], boundary)
    elif legacy is None:
        pass   # No mode at all: the CLI's settings (antigravity_cli.settings, agentMode "") decide it.
    options, thinking = apply_effort(connection, session_id, options, effort, wanted, chosen=chosen,
                                     boundary=boundary, settling=True, target_model=target_model)
    _verify(options, wanted, None if mode is not None else legacy)
    return options, wanted


def apply_model(connection, session_id, options, requested_model, wanted, boundary=None):
    """Switch a warm session's model option to ``requested_model`` (Carbon or Neon) and verify it."""
    model = option_of(options, "model")
    target_model = model_id(requested_model) or CARBON
    selected = model_choice(model, target_model)
    if selected is None:
        raise _no_model_error(target_model)
    previous = wanted.get(model["id"])
    wanted[model["id"]] = selected["value"]
    if model.get("currentValue") != selected["value"]:
        if boundary is not None:
            boundary.expect(model["id"], {previous, selected["value"]} - {None})
        options = _set(connection, session_id, model, selected["value"], boundary)
        _verify(options, wanted)
        if boundary is not None:
            boundary.expect(model["id"], {selected["value"]})
    return options


def _active_model(options, wanted, target_model=None):
    if target_model:
        resolved = model_id(target_model)
        if resolved in ADMITTED_GEMINI_MODELS:
            return resolved
    model = option_of(options, "model")
    if model is not None:
        raw = wanted.get(model["id"]) or model.get("currentValue")
        if raw:
            resolved = model_id(raw)
            if resolved in ADMITTED_GEMINI_MODELS:
                return resolved
    return None


def _matches_effort(choice, effort):
    accepted = _EFFORT_ALIASES.get(effort, (effort,))
    return normalized(choice["value"]) in accepted or normalized(choice.get("name")) in accepted


def apply_effort(connection, session_id, options, effort, wanted, boundary=None, chosen=True, settling=False,
                 target_model=None):
    """Set the thinking level for ``effort`` where the session offers levels (``wanted`` gains it); a level the
    session doesn't offer refuses (never a silent other level), and so does a session with no levels at all when the
    person ``chosen`` a level (without a choice it runs at the CLI's own). Every wanted value is verified after the
    write; a ``boundary`` accepts the old or the new level while the change is in flight, then only the new one,
    checked against the latest the server reported. ``(options, thinking or None)``."""
    from . import gemini_subscription as text
    thinking = option_of(options, "thought_level")
    if effort not in EFFORT_LEVELS:
        return options, thinking
    active = _active_model(options, wanted, target_model)
    if effort not in MODEL_EFFORT_LEVELS.get(active, EFFORT_LEVELS):
        raise Refused(text.EFFORT_UNAVAILABLE)
    if thinking is None:
        if chosen:
            raise Refused(text.EFFORT_UNAVAILABLE)
        return options, thinking
    level = next((c for c in _choices(thinking) if _matches_effort(c, effort)), None)
    if level is None:
        raise Refused(text.EFFORT_UNAVAILABLE)
    previous = wanted.get(thinking["id"])
    wanted[thinking["id"]] = level["value"]
    if thinking.get("currentValue") != level["value"]:
        if boundary is not None and not settling:   # During configuration nothing is wanted yet (``settle``).
            boundary.expect(thinking["id"], {previous, level["value"]})
        options = _set(connection, session_id, thinking, level["value"], boundary)
        _verify(options, wanted)
        if boundary is not None and not settling:
            boundary.expect(thinking["id"], {level["value"]})
    return options, thinking


class TurnText:
    """The agent's reply of one turn, from its ``agent_message_chunk`` updates (text blocks only)."""

    def __init__(self):
        self._parts, self._lock = [], threading.Lock()

    def update(self, update):
        if update.get("sessionUpdate") != "agent_message_chunk":
            return None
        content = update.get("content") if isinstance(update.get("content"), dict) else {}
        if content.get("type") != "text" or not isinstance(content.get("text"), str):
            return None
        with self._lock:
            self._parts.append(content["text"])
        return content["text"]

    def text(self):
        with self._lock:
            return "".join(self._parts)


def stop_reason(result):
    """The turn's ``stopReason`` when it is one ACP defines, else None (a malformed prompt answer)."""
    reason = result.get("stopReason") if isinstance(result, dict) else None
    return reason if isinstance(reason, str) and reason in STOP_REASONS else None
