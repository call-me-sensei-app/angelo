# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OpenCode in Angelo chat, using the user's local CLI profile and the native ACP tool bridge."""

import json
import os
import re
import secrets
import subprocess
from pathlib import Path

from . import cli_runtime, opencode_session, owned_paths, policy_deny_read, policy_gate, runtime_environment
from . import steering_delivery, unsent_loss
from .antigravity_cli import launch_options
from .antigravity_mcp import ToolServer
from .antigravity_provider import AcpProvider
from .antigravity_rpc import AcpConnection, AcpEnded, AcpError
from .antigravity_session import stop_reason
from .antigravity_turns import TURN_SECONDS, Turns, _Turn
from .chat_settings import pinned_effort
from .cli_runtime import chosen
from .codex_connect import ContextLost
from .connection_access import personal_refusal_now
from .protocol import RpcError
from .provider_usage import record_runtime_round

DISCONNECTED = "OpenCode disconnected. Check the executable and update OpenCode in your terminal."
SIGN_IN = "OpenCode could not complete the request. Check your model and run opencode auth login."
NO_TOOLS = "OpenCode could not connect to Angelo's native tools. Check local connections and update OpenCode."
LOST = "This OpenCode session cannot be reopened. A new one will start."


def executable():
    configured = chosen("opencode").strip()
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
            raise RpcError("Choose an executable OpenCode file, or clear the path for automatic detection.")
    return cli_runtime.find_executable("opencode", chosen("opencode"))


def environment(program, server, agent):
    # No credential read or copy. OpenCode locates its existing profile itself. Restrict the agent's
    # tools to this process's authenticated bridge, including when the profile configures other tools.
    env = runtime_environment.without_loader(runtime_environment.inherited(os.environ))
    permission = {"*": "deny", server + "_angelo_*": "allow"}
    config = {"permission": permission, "share": "disabled", "autoupdate": False,
              "agent": {"title": {"disable": True}, "summary": {"disable": True},
                        agent: {"permission": permission}}}
    env.update(OPENCODE_CONFIG_CONTENT=json.dumps(config), OPENCODE_PERMISSION=json.dumps(permission),
               OPENCODE_DISABLE_AUTOUPDATE="true", OPENCODE_DISABLE_PROJECT_CONFIG="true",
               OPENCODE_DISABLE_CLAUDE_CODE="true", OPENCODE_DISABLE_EXTERNAL_SKILLS="true",
               OPENCODE_DISABLE_DEFAULT_PLUGINS="true")
    return cli_runtime.with_runtime_path(env, program)


def _cli_version(program, env):
    """OpenCode version from ``--version`` (v1: ``1.19.6``; v2: ``opencode v2.6.7``), or None when unreadable."""
    try:
        probe = cli_runtime.run_cli([program, "--version"], env=env, capture_output=True, text=True, timeout=10)
    except PermissionError as error:
        raise RpcError(str(error)) from error
    except (OSError, RpcError, subprocess.TimeoutExpired):
        return None
    if probe.returncode != 0:
        return None
    match = re.search(r"(?:^|[\sv/])(\d+)\.(\d+)\.(\d+)(?=[-+\s]|$)", (probe.stdout or "").strip())
    return tuple(map(int, match.groups())) if match else None


def launch_command(program, env):
    """ACP launch argv for ``program``: OpenCode 2.x removed ``--pure``; 1.x keeps ``--pure``."""
    version = _cli_version(program, env)
    if version is not None:
        if version < cli_runtime.RUNTIMES["opencode"]["floor"]:
            raise RpcError(cli_runtime.too_old_message("opencode", version))
        cli_runtime.note_newer("opencode", version)
        if version < (2, 0, 0):
            return [program, "acp", "--pure"]
    return [program, "acp"]


def _request(method, _params):
    # Never grant CLI file, shell or other actions over ACP. Native approval happens at request_tool.
    if method == "session/request_permission":
        return "result", {"outcome": {"outcome": "cancelled"}}
    return "error", -32601, "Method not found"


class OpenCodeProvider(AcpProvider, Turns):
    model_text = ("You are running inside Angelo through OpenCode. Use only the host's angelo_ tools. "
                  "Never use shell, web or file tools. Respect Angelo's approval and review decisions.\n\n")

    def _admit(self, context, turn):
        host = getattr(context, "host", context)
        if cli_runtime.relay is not None or getattr(host, "remote_executor", None) or getattr(host, "hosted_in_worker", False):
            raise RpcError("Use OpenCode in Angelo's own chat.")
        if turn and getattr(host, "_persons_send", None) is not True:
            raise RpcError("Only a message you send in Angelo chat can start an OpenCode turn.")
        refusal = personal_refusal_now()
        if refusal is not None:
            raise RpcError(refusal)
        decision = policy_deny_read.require("opencode", context.workspace, projects=policy_gate.chat_folders(context))
        policy_deny_read.notify_skipped(context, decision)

    def _tool_list(self):
        from .claude_direct_schema import tool_list
        return tool_list(getattr(self.controller, "allowed_tools", None))

    def _notification(self, method, params, connection):
        if method != "session/update" or not isinstance(params, dict):
            return
        update = params.get("update")
        with self._lock:
            turn = self._active
            if (turn is None or turn.connection is not connection or not self._current(turn.owner, connection)
                    or turn.cancel_sent or not turn.delivery.current() or params.get("sessionId") != self._session
                    or not isinstance(update, dict)):
                return   # Includes session/load replay and any retired process's reports.
            delta = turn.text.update(update)
            if delta:
                self._emit(turn.owner, "delta", {"item": "claude-assistant", "text": delta})
            elif update.get("sessionUpdate") in {"tool_call", "tool_call_update"}:
                # Display progress only. The controller owns tool names, results, approvals and Undo.
                status = {"completed": "OpenCode tool finished", "failed": "OpenCode tool failed"}
                self._emit(turn.owner, "status", {"text": status.get(update.get("status"), "OpenCode is using a tool…")})

    def _open(self, context, native, turn):
        with self._lock:
            epoch = self._epoch
        program = executable()
        agent = self.settings.get("opencode_agent") or "build"
        workspace = Path(context.workspace).resolve() / "opencode"
        owned_paths.require_writable(workspace).mkdir(mode=0o700, parents=True, exist_ok=True)
        name = "ang" + secrets.token_hex(4)
        env = environment(program, name, agent)
        process = cli_runtime.launch(launch_command(program, env), env=env,
                                     cwd=str(workspace), **launch_options())
        connection = AcpConnection(process, on_request=_request, process_group=True,
                                   on_notification=lambda method, params: self._notification(method, params, connection))
        with self._lock:
            if epoch != self._epoch:
                connection.close()
                raise RpcError(DISCONNECTED)
            self._starting = connection
        connection.start()
        hello = connection.request("initialize", {"protocolVersion": 1, "clientCapabilities": {}}, 30)
        if (not isinstance(hello, dict) or hello.get("protocolVersion") != 1
                or (hello.get("agentInfo") or {}).get("name", "").lower() != "opencode"):
            raise RpcError(DISCONNECTED)
        capabilities = hello.get("agentCapabilities") or {}
        params = {"cwd": str(workspace), "mcpServers": []}
        tools = None
        if turn:
            if (capabilities.get("mcpCapabilities") or {}).get("http") is not True:
                raise RpcError(NO_TOOLS)
            tools = ToolServer(name, tools=self._tool_list, calls=self._tool_call, admit=self._tool_turn).start()
            with self._lock:
                if self._epoch != epoch:
                    tools.close()
                    raise RpcError(DISCONNECTED)
                self._tools = tools
            params["mcpServers"].append(tools.descriptor())
        if native:
            if capabilities.get("loadSession") is not True:
                raise ContextLost(LOST)
            try:
                result = connection.request("session/load", dict(params, sessionId=native), 60)
            except AcpError:
                raise ContextLost(LOST) from None
        else:
            result = connection.request("session/new", params, 60)
        values = opencode_session.options(result)
        session = result.get("sessionId", native)
        if not isinstance(session, str) or not session or (native and native != session):
            raise RpcError(DISCONNECTED)
        if tools and not (tools.connected.wait(5) and tools.listed.wait(5) and tools.served):
            raise RpcError(NO_TOOLS)
        with self._lock:
            if epoch != self._epoch or not connection.alive():
                raise RpcError(DISCONNECTED)
            self._connection, self._starting, self._session = connection, None, session
            self._images = (capabilities.get("promptCapabilities") or {}).get("image") is True
            self._model_images = self._images
            self._options, self._fresh, self._seen_calls = values, not native, {}

    def list_models(self):
        self.connect(turn=False)
        return opencode_session.catalog(self._options, self._images)

    def connect(self, *, turn=True):
        context = self.controller
        native = context.state.get("native_id") if turn else None
        try:
            self._admit(context, turn)
            if (not self.has_warm_runtime() or self._session != native or (turn and self._tools is None)):
                self.close()
                self._open(context, native, turn)
            if turn:
                choice = dict(context.turn_options or context.state.get("options") or {})
                choice["model"] = choice.get("model") or context.settings.get("model")
                self._options, model = opencode_session.configure(
                    self._connection, self._session, self._options, self.settings.get("opencode_agent") or "build", choice,
                    pinned=pinned_effort(getattr(context, "submitted_options", context.state.get("options"))))
                models = opencode_session.catalog(self._options, self._images)
                self._model_images = next((m["images"] for m in models if m["id"] == model), self._images)
                context.emit("native_session", {"id": self._session, "model": model})
                context.emit("models", {"models": models})
            return self._session
        except (AcpEnded, AcpError, OSError) as error:
            self.close()
            raise RpcError(SIGN_IN if isinstance(error, AcpError) else DISCONNECTED) from None
        except Exception:
            self.close()
            raise

    def _turn(self, native_id, text, references=(), *, owner, direct=None, steers=()):
        context = owner.controller
        self._admit(context, True)
        if references and not (self._images and getattr(self, "_model_images", self._images)):
            raise RpcError("This OpenCode session does not accept images.")
        blocks, opening = self._prompt_blocks(context, text, references)
        with self._wire, self._lock:
            connection = self._connection
            if not self._current(owner):
                return None
            if not connection or not connection.alive() or native_id != self._session or not self._tools:
                raise RpcError(DISCONNECTED)
            turn = self._active = _Turn(owner, connection)
            try:
                turn.ticket = connection.send("session/prompt", {"sessionId": self._session, "prompt": blocks},
                                              on_answer=lambda _waiter: self._end_delivery(turn))
            except AcpEnded:
                self._active = None
                turn.delivery.close()
                raise RpcError(DISCONNECTED) from None
            if opening:
                self._fresh = False
        try:
            unsent_loss.written(context)
            if connection.wait_sent(turn.ticket):
                record_runtime_round(context)
            steering_delivery.shown(context, steers)
            result = connection.wait(turn.ticket, TURN_SECONDS)
        except (AcpEnded, AcpError) as error:
            if turn.cancel_sent or not self._current(owner):
                return None
            raise RpcError(SIGN_IN if isinstance(error, AcpError) else DISCONNECTED) from None
        finally:
            turn.delivery.close()
            with self._lock:
                if self._active is turn:
                    self._active = None
            if turn.cancel_sent:
                self.close()
        reason = stop_reason(result)
        if turn.cancel_sent or reason == "cancelled" or not self._current(owner):
            return None
        if reason != "end_turn":
            raise RpcError("OpenCode stopped before finishing the reply. Check your provider and model limits.")
        turn.result = {"result": turn.text.text()}
        return turn
