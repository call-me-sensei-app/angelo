# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded native Claude stdio initialization and process/turn ownership.

Claude Code's native initialize handler and its bundled Agent SDK accept
``jsonSchema`` and ``systemPrompt`` on stdin (inspected in 2.1.258; ``systemPrompt``
probed on 2.1.292 and 2.1.301, ``prompt_fields``). Keep both out of argv; an older CLI may silently ignore unknown initialize fields, so
a launch requires the floor in ``cli_runtime.RUNTIMES``, which follows Claude
Code's releases and is launch-checked on each (doc/angelo/ai_providers.rst,
"Claude Code's range"). No SDK dependency or MCP is used.
"""

import re
import subprocess
import threading
import uuid
from dataclasses import dataclass, field

from .claude_stream import RoundStream
from .cli_runtime import RUNTIMES, run_cli, too_old_message
from .protocol import RpcError
from .provider_usage import ClaudeProcessUsage
from .request_fences import RequestFence
from .turn_activity import TurnActivity


MINIMUM_VERSION = RUNTIMES["claude"]["floor"]  # The tested range lives in cli_runtime.
# Far below CreateProcessW's 32767 UTF-16-unit limit, including its terminator.
# This applies on every host so schema/instruction regressions are testable.
COMMAND_BUDGET = 8192
# A control answer comes at once; without one the session is relaunched with the request's --effort instead.
EFFORT_SECONDS = 10.0


def require_supported_runtime(executable, env):
    """Version-only probe: never authenticate, initialize a session or infer.

    Below the floor, or unreadable, the launch is refused with the runtime
    update notice (``cli_runtime.too_old_message``): the version found and how
    to update, as for Codex.
    """
    try:
        probe = run_cli([executable, "--version"], env=env,
                        capture_output=True, text=True, timeout=10)
    except PermissionError as error:   # Refused before it started: said as it is, never as "too old".
        raise RpcError(str(error)) from error
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RpcError(too_old_message("claude")) from error
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+) \(Claude Code\)", probe.stdout.strip())
    version = tuple(map(int, match.groups())) if match and probe.returncode == 0 else None
    if version is None or version < MINIMUM_VERSION:
        raise RpcError(too_old_message("claude", version))
    return version


def windows_command_units(command):
    """Account for Python's actual Windows quoting and non-BMP Unicode."""
    return len(subprocess.list2cmdline(command).encode("utf-16-le")) // 2 + 1


def check_command_budget(command):
    if windows_command_units(command) > COMMAND_BUDGET:
        raise RpcError("Claude launch arguments exceed Angelo's safe Windows "
                       "command-line budget. Check executable/model settings; "
                       "schema and instructions must use native stdin initialization.")


def prompt_fields(instructions):
    """Angelo's instructions as the session's whole system prompt, rebuilt on every request (no snapshot).

    ``systemPrompt`` replaces Claude Code's own coding-CLI prompt (about 5.2 KB: a terminal, file paths, coding
    style, Claude model IDs) instead of following it, as ``appendSystemPrompt`` did; Claude Code still opens every
    request with its billing block and one identity line of its own, whichever field is sent.
    """
    return {"systemPrompt": [instructions], "systemPromptSnapshot": False}


def initialization_request(schema, instructions):
    """The complete unchanged schema, not a narrowed or prompt-only substitute."""
    return {"type": "control_request", "request_id": "angelo-init", "request": {
        "subtype": "initialize", "hooks": None, "jsonSchema": schema, **prompt_fields(instructions)}}


def claude_session(executable, context, native_id=None, default_model=None):
    """``(command, initialize)``: one Claude Code session's arguments and its stdin initialization.

    The schema and instructions travel in the initialization request, never on
    the command line. The provider and the unbilled prompt probe
    (``tests/python/angelo_agent/claude_prompt_probe.py``) both build a launch here.
    """
    from . import claude_direct, debug_thinking
    from .chat_settings import clean_options, request_effort
    from .claude_text import NO_WEB_SEARCH
    from .tool_specs import native_plan_schema
    options = context.turn_options or clean_options(context.state.get("options"))
    from .web_search_access import native_tools as chat_native_tools
    native_tools = ",".join(chat_native_tools(context))   # Without WebSearch once the organization turned it off.
    direct = claude_direct.enabled(context)   # Opt-in: Angelo's tools as direct calls instead of one plan per round.
    # A context's own base (Studio's prompt editor) is its whole prompt: none of the chat agent's base, plan or
    # direct-tools text, which describe scenes, sculpting and views it can't touch (test_native_studio_editor_prompt).
    base = getattr(context, "base_instructions", None)
    web = "" if "WebSearch" in native_tools.split(",") else NO_WEB_SEARCH
    from . import claude_direct_text, claude_plan_guidance, plan_schema
    lean = plan_schema.lean_schema_enabled()
    allowed = getattr(context, "allowed_tools", None)   # Each block only where the chat has its tools (tool_guidance).
    if base is not None:
        agent, plan_tail = "", ""
    elif direct:
        agent, plan_tail = claude_direct_text.for_tools(allowed), ""
    else:
        agent, plan_tail = claude_plan_guidance.plan_parts(allowed, lean=lean)
    from .agent_guidance import lead_guidance   # A lead chat's parallel workers, only while they are on.
    from .claude_text import claude_base, claude_tail   # A worker lacks the tail's tools: after what all share.
    tail = "" if base is not None else claude_tail(allowed) + plan_tail
    instructions = ((claude_base(allowed) + web if base is None else base) + getattr(context, "instructions", "") + agent
                    + (tail + lead_guidance(context) if base is None else ""))
    initialize = (claude_direct.initialization_request(instructions) if direct else
                  initialization_request(native_plan_schema(getattr(context, "allowed_tools", None), lean=lean), instructions))
    model = options["model"] or default_model
    if not model:   # A catalog with exactly one model has it chosen (chat_settings.selected_model): run that one.
        from .chat_settings import selected_model
        chosen = selected_model(context, options) if hasattr(context, "models") else None
        model = chosen["id"] if chosen and not chosen.get("runtime_default_alias") else ""
    if options["fast"] and not (model and (model.split("[", 1)[0] == "opus" or any(x in model for x in ("opus-5", "opus-4-8")))):
        raise RpcError("Select a supported Opus model before enabling Claude Fast mode; no automatic model switch is allowed")
    # Diagnostic runs only (debug_thinking.py): the thinking summaries a harness reads to find where a miss began.
    values = {"tools": native_tools, "direct": direct, "fast": options["fast"], "model": model or "",
              "effort": request_effort(context, options, "claude"),
              "thinking": bool(debug_thinking.claude_arguments(context)),
              "resume": native_id or "", "gateway": gateway_session(context),
              "overrides": model_overrides(context.state.get("provider")),
              "window_200k": window_unknown(context.state.get("provider"), model or "")}
    return claude_arguments(executable, values), initialize


def model_overrides(mode):
    """An organization endpoint's mapped Claude models, as Claude Code's ``modelOverrides`` (endpoint_connections)."""
    from .endpoint_connections import claude_model_overrides
    return claude_model_overrides(mode)


def window_unknown(mode, model):
    """Whether this launch's model needs Claude Code's 200K window kept (``endpoint_connections.claude_window_unknown``)."""
    from .endpoint_connections import claude_window_unknown
    return claude_window_unknown(mode, model)


def gateway_session(context):
    """Whether a session runs on a team connection, whose WebFetch goes through the gateway (``team_network``)."""
    from .provider_registry import TEAM_MODES, spec_for
    mode = (getattr(context, "state", None) or {}).get("provider")
    return mode in TEAM_MODES and spec_for(mode)["runtime"] == "claude"


def check_access(mode, api_key, executable, env, local=False):
    """A Claude chat's key and sign-in before it starts, or ``RpcError``. In a worker chat Angelo runs it with its own
    key and login (``runtime.probe`` ``check_access``, ``local``): the worker never reads either."""
    import json
    from . import runtime_relay, team_runtime
    if runtime_relay.relayed() and not local:
        answer = runtime_relay.probe("check_access")
        if answer.get("ready") is not True:
            raise RpcError(str(answer.get("message") or "Angelo could not confirm this chat's Claude access"))
        return
    if mode == "claude_api" and not api_key:
        raise RpcError("Add or load a Claude API key in Preferences > AI Providers")
    if mode == "claude_team" and not api_key:
        raise RpcError(team_runtime.SIGN_IN)
    from .provider_registry import is_endpoint, spec_for
    if is_endpoint(mode):
        from .endpoint_connections import is_personal, needs_key, removed_message
        spec = spec_for(mode)
        if spec["removed"]:
            raise RpcError(removed_message(mode))
        if needs_key(spec["credential"]) and not api_key:
            raise RpcError(team_runtime.PERSONAL_ENDPOINT_KEY if is_personal(mode) else team_runtime.ENDPOINT_KEY)
    if mode == "claude_subscription":
        check = run_cli([executable, "auth", "status"], env=dict(env), capture_output=True, text=True, timeout=30)
        try:
            authentication = json.loads(check.stdout)
        except ValueError:
            authentication = {}
        if not subscription_signed_in(authentication):
            raise RpcError("Claude Code is not signed into a subscription. Run: claude auth login --claudeai, then reconnect")


def subscription_signed_in(authentication):
    """Whether ``claude auth status``'s JSON says a working subscription sign-in: the rule a chat starts by, and the
    bench's sign-in check (final_runs_report.probe_sign_in)."""
    return bool(isinstance(authentication, dict) and authentication.get("loggedIn")
                and authentication.get("subscriptionType")
                and authentication.get("authMethod") in {"claude.ai", "oauth", "oauth_token"})


def claude_arguments(executable, values):
    """A session's command from its launch values (``claude_session``); Angelo rebuilds a worker's launch here."""
    import json
    from . import claude_direct, debug_thinking, team_network
    allowed_tools = values["tools"] + ("," + claude_direct.ALLOW_RULE if values["direct"] else "")
    # A team session's WebFetch goes through its gateway (team_network.settings); no other session sets hooks.
    settings = {"fastMode": values["fast"], "hooks": {},
                **team_network.settings(values.get("gateway", False), values.get("hooks_blocked"))}
    if values.get("overrides"):   # A gateway's names for the Claude models they are: their real context windows.
        settings["modelOverrides"] = dict(values["overrides"])
    if values.get("window_200k"):   # A model Claude Code can't place: its old 200K, never an assumed 1M.
        settings["env"] = {WINDOW_200K: "1"}
    # Never --bare: its built-in tools are only shell and file tools (runtime_environment.require_angelo_profile).
    command = [executable, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
               "--verbose", "--include-partial-messages", "--tools", values["tools"], "--allowedTools", allowed_tools,
               "--strict-mcp-config", "--permission-mode", "dontAsk", "--setting-sources", "",
               "--disable-slash-commands", "--settings", json.dumps(settings),
               "--mcp-config", '{"mcpServers":{}}',
               # The working directory, date and other per-machine lines leave the system prompt (Claude Code
               # moves them to the first user message), so the plan schema, the system prompt and Angelo's
               # appended instructions stay one byte-identical cached prefix across chats, days and installs.
               "--exclude-dynamic-system-prompt-sections"]
    command += (["--model", values["model"]] if values["model"] else []) + ["--effort", values["effort"]]
    command += ["--thinking-display", debug_thinking.DISPLAY] if values["thinking"] else []
    command += ["--resume=" + values["resume"]] if values["resume"] else []
    return command


_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/\[\]-]{0,127}")
WINDOW_200K = "CLAUDE_CODE_DISABLE_1M_CONTEXT"
_OVERRIDE_TARGET = re.compile(r"[\x21-\x7e]{1,200}")   # A server's own model name (custom_endpoints.model_name).


def _overrides(settings):
    """The ``modelOverrides`` of a launch's settings, or None when they are not ones Angelo writes."""
    import json
    try:
        value = json.loads(settings or "{}").get("modelOverrides", {})
    except (ValueError, AttributeError):
        return None
    if not isinstance(value, dict) or len(value) > 8 or not all(
            isinstance(k, str) and _MODEL.fullmatch(k) and isinstance(v, str) and _OVERRIDE_TARGET.fullmatch(v)
            for k, v in value.items()):
        return None
    return value
_RESUME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,127}")


def launch_values(arguments):
    """The launch values of a session's arguments (``claude_arguments`` without the executable), or ``RpcError``.

    Exactly the arguments ``claude_arguments`` builds for the values found: any other flag, value or order is
    refused, so a worker can ask Angelo only for a launch this module could have built (``runtime_service``).
    """
    from .chat_settings import CLAUDE_EFFORTS
    arguments = list(arguments)

    def after(flag):
        return arguments[arguments.index(flag) + 1] if flag in arguments[:-1] else None
    tools = after("--tools") or ""
    values = {"tools": tools, "direct": (after("--allowedTools") or "") != tools,
              "fast": '"fastMode": true' in (after("--settings") or ""), "model": after("--model") or "",
              "effort": after("--effort") or "", "thinking": "--thinking-display" in arguments,
              "resume": next((part[len("--resume="):] for part in arguments if part.startswith("--resume=")), ""),
              "gateway": '"skipWebFetchPreflight": true' in (after("--settings") or ""),
              "overrides": _overrides(after("--settings")),
              "window_200k": '"%s": "1"' % WINDOW_200K in (after("--settings") or "")}
    # A worker built the hook settings from its own reading of the administrator's Claude Code policy; rebuild the same
    # form here (the host decides the launch it runs from its own reading: runtime_plan).
    values["hooks_blocked"] = False if values["gateway"] else None
    sound = (values["overrides"] is not None
             and set(filter(None, tools.split(","))) <= {"WebSearch", "WebFetch"} and values["effort"] in CLAUDE_EFFORTS
             and (not values["model"] or _MODEL.fullmatch(values["model"]))
             and (not values["resume"] or _RESUME.fullmatch(values["resume"])))
    if not sound or claude_arguments("", values)[1:] != arguments:
        raise RpcError("The Claude launch is not one Angelo builds")
    return values


def context_fence(controller):
    fence = getattr(controller, "request_fence", None)
    host = getattr(controller, "host", controller)
    if fence is None and hasattr(host, "_request_generation"):
        fence = RequestFence.capture(host)
    return fence


@dataclass(frozen=True)
class ClaudeRequest:
    """Immutable per-run authority; rebinding a provider cannot replace it."""

    controller: object
    host: object = field(init=False)
    fence: object = field(init=False)
    epoch: object = field(init=False)
    generation: object = field(init=False)

    def __post_init__(self):
        host = getattr(self.controller, "host", self.controller)
        fence = context_fence(self.controller)
        object.__setattr__(self, "host", host)
        object.__setattr__(self, "fence", fence)
        # A delayed worker can reach this constructor after the host advances;
        # its captured context's fence remains the authority, not today's host.
        object.__setattr__(self, "epoch", fence.epoch if isinstance(fence, RequestFence) else getattr(host, "_epoch", None))
        object.__setattr__(self, "generation", fence.generation if isinstance(fence, RequestFence) else getattr(host, "_request_generation", None))

    def owns_request(self):
        return (not self.controller.cancelled
                and not getattr(self.host, "_closing", False)
                and getattr(self.host, "_epoch", None) == self.epoch
                and getattr(self.host, "_request_generation", None) == self.generation)

    def same_request(self, other):
        return (isinstance(other, ClaudeRequest) and self.controller is other.controller
                and self.fence == other.fence and self.epoch == other.epoch
                and self.generation == other.generation)


class ClaudeTurn:
    """One waiter, never recycled for a subsequent host request or model round."""

    def __init__(self, owner):
        self.owner = owner if isinstance(owner, ClaudeRequest) else ClaudeRequest(owner)
        self.controller = self.owner.controller
        self.done = threading.Event()
        self.result = None
        self.error = None
        self.accepted = False  # First API response acknowledging this input, never the local stdin write.
        # Every StructuredOutput call of this turn the runtime accepted, by
        # tool_use id, in order: it returns only the last one
        # (plan_validation.superseded_plans).
        self.structured_outputs = {}
        # Signs of life and what the round streamed (turn_activity, claude_stream).
        self.activity = TurnActivity()
        self.stream = RoundStream(getattr(self.controller, "record_running_usage", None), self.count_retry,
                                  self.count_streamed)
        # This round's WebSearch calls: one that fails because the organization turned web search off is noted.
        from .web_search_access import Searches
        self.searches = Searches(self.note_web_search_off)

    def owns_request(self):
        return self.owner.owns_request()

    def note_web_search_off(self):
        """A search failed because the organization turned web search off: the next turn relaunches without it."""
        from .web_search_access import record_off
        record_off(self.controller)

    def count_retry(self, kind):
        """Claude Code retried an API request of this turn: the receipt counts it (``claude_stream.retry_kind``)."""
        from .codex_attempts import receipt_count
        from .codex_retry import COUNTS
        receipt_count(self.controller, COUNTS[kind])

    def count_streamed(self, chars):
        """Characters this turn streamed, for the chat's live token count (``usage_meter.streamed``)."""
        from .usage_meter import streamed
        host = getattr(self.controller, "host", self.controller)
        streamed(getattr(host, "_request_metrics", None), chars)


class ClaudeTransport:
    """Captured pipes and initialization state for exactly one native process."""

    def __init__(self, process, owner, *, resumed=False, native_id=None, effort=None):
        self.process = process
        self.owner = owner
        # The session it was launched for (``--resume``), and whether a turn ever ran on it: a session
        # launched before its request (runtime_prewarm) serves only a request for that same session.
        self.native_id, self.used = native_id, False
        self.lock = threading.RLock()
        self.close_lock = threading.Lock()
        self.retired = threading.Event()
        self.initialized = threading.Event()
        self.initialization_error = None
        self.initialization_response = {}
        self.turn = None
        self.interrupted = False
        # The session's reasoning effort: its --effort, then each change it acknowledged (``apply_effort``).
        self.effort = effort
        self._controls = {}   # request_id -> [Event, the control response]: Angelo's requests awaiting an answer.
        # Result usage is cumulative per process, so each process differences
        # its own consecutive results; a resumed one starts from restored totals.
        self.usage = ClaudeProcessUsage(resumed=resumed)

    def begin_turn(self, owner):
        with self.lock:
            if (not self.owner.same_request(owner) or not owner.owns_request()
                    or self.retired.is_set() or self.turn is not None):
                raise RpcError("Claude runtime is no longer available for this turn; reconnect")
            self.turn, self.used = ClaudeTurn(owner), True
            return self.turn

    def end_turn(self, turn):
        with self.lock:
            if self.turn is turn:
                self.turn = None

    def expect(self, request_id):
        """Register an Angelo control request before it is written; the waiter ``answer`` completes."""
        with self.lock:
            waiter = self._controls[request_id] = [threading.Event(), None]
            if self.retired.is_set():
                waiter[0].set()   # A retired session answers nothing.
            return waiter

    def answer(self, response):
        """Complete the waiter of the control request ``response`` answers; whether there was one."""
        with self.lock:
            waiter = self._controls.pop(response.get("request_id"), None)
        if waiter is not None:
            waiter[1] = response
            waiter[0].set()
        return waiter is not None

    def retire(self, reason, *, interrupted=False):
        with self.lock:
            self.retired.set()
            for waiter in self._controls.values():   # A request the process never answers fails at once.
                waiter[0].set()
            self._controls.clear()
            self.interrupted = self.interrupted or interrupted
            self.initialization_error = self.initialization_error or reason
            self.initialized.set()
            if self.turn is not None:
                if self.turn.result is None:
                    self.turn.error = reason
                self.turn.done.set()
                self.turn = None


def apply_effort(write, transport, effort, timeout=None):
    """Give a running session the next turn's reasoning effort; whether it now has ``effort``.

    Effort is a request parameter, not a launch match: Claude Code's SDK control
    handler changes a running session's level with ``apply_flag_settings``
    ``{effortLevel}`` (read in the 2.1.292 and 2.1.293 binaries, the floor of the
    gated range: it sets the session's effort, as ``/effort`` does), so a chat
    at another effort keeps its warm process. ``write(message)`` sends on the
    session's stdin. An error answer, none within ``timeout`` or a retired
    session gives False, and the caller relaunches with ``--effort``, as before.
    """
    if transport.effort == effort:
        return True
    request_id = "angelo-effort-" + uuid.uuid4().hex[:12]
    waiter = transport.expect(request_id)
    try:
        write({"type": "control_request", "request_id": request_id,
               "request": {"subtype": "apply_flag_settings", "settings": {"effortLevel": effort}}})
        answered = waiter[0].wait(EFFORT_SECONDS if timeout is None else timeout)
    except (RpcError, OSError, ValueError):
        answered = False
    if not answered or not isinstance(waiter[1], dict) or waiter[1].get("subtype") != "success":
        transport.answer({"request_id": request_id})   # Forget it: a late answer completes nothing.
        return False
    transport.effort = effort
    return True


def launch_options(controller):
    """The request's options a running session must have been launched with: all but effort (``apply_effort``)."""
    from .chat_settings import clean_options
    from .runtime_prewarm import launch_options as without_effort
    return without_effort(controller.turn_options or clean_options(controller.state.get("options")))


def session_effort(provider, transport, owner, controller):
    """``apply_effort`` on ``provider``'s session with the effort ``controller``'s request launches with (``--effort``)."""
    from .chat_settings import clean_options, request_effort
    options = controller.turn_options or clean_options(controller.state.get("options"))
    return apply_effort(lambda message: provider._write(message, transport, owner=owner), transport,
                        request_effort(controller, options, "claude"))


def discard_stderr(pipe):
    # Consume without retaining prompts, errors or an unbounded list of lines.
    for _ in pipe:
        pass


def close_process(process):
    """Close only the captured process, even when a newer one is already warm."""
    if process.poll() is not None:
        return
    try:
        process.stdin.close()
        process.wait(timeout=3)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        if process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
