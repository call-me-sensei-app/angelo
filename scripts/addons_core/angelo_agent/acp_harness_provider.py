# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local ACP coding-agent harnesses in Angelo chat (DeepSeek Harness, Qwen Code, MiniMax Code, Kimi Code). No bpy."""

import os
import secrets
from pathlib import Path

from . import acp_harness_session as harness_session
from . import acp_harness_specs as specs
from . import cli_runtime, owned_paths, policy_deny_read, policy_gate, steering_delivery, unsent_loss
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


def executable(mode):
    spec = specs.spec_for(mode)
    cli = spec["cli"]
    configured = chosen(cli).strip()
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
            raise RpcError(f"Choose an executable {spec['name']} file, or clear the path for automatic detection.")
    return cli_runtime.find_executable(cli, chosen(cli))


def _request(method, _params):
    # Never grant CLI file, shell or other actions over ACP. Native approval happens at Controller.request_tool.
    if method == "session/request_permission":
        return "result", {"outcome": {"outcome": "cancelled"}}
    return "error", -32601, "Method not found"


def _agent_matches(mode, hello):
    expected = specs.spec_for(mode)["agent_names"]
    name = ((hello.get("agentInfo") or {}).get("name") or "").strip().lower()
    return bool(name) and name in expected


def _resume_method(capabilities):
    """ACP session restore RPC supported by the server: ``session/load`` or ``session/resume``, or None."""
    if capabilities.get("loadSession") is True:
        return "session/load"
    session_caps = capabilities.get("sessionCapabilities")
    if isinstance(session_caps, dict) and session_caps.get("resume") is not None:
        return "session/resume"
    return None


class LocalAcpHarnessProvider(AcpProvider, Turns):
    """Shared ACP chat runtime for locally installed CLI harnesses."""

    harness_mode = ""
    model_text = ""

    def _spec(self):
        return specs.spec_for(self.harness_mode)

    def _disconnected(self):
        name = self._spec()["name"]
        return f"{name} disconnected. Check the executable and update {name} in your terminal."

    def _sign_in(self):
        spec = self._spec()
        return f"{spec['name']} could not complete the request. Check your model and sign in with {spec['login_hint']}."

    def _no_tools(self):
        name = self._spec()["name"]
        return f"{name} could not connect to Angelo's native tools. Check local connections and update {name}."

    def _lost(self):
        return f"This {self._spec()['name']} session cannot be reopened. A new one will start."

    def _admit(self, context, turn):
        host = getattr(context, "host", context)
        spec = self._spec()
        if cli_runtime.relay is not None or getattr(host, "remote_executor", None) or getattr(host, "hosted_in_worker", False):
            raise RpcError(f"Use {spec['name']} in Angelo's own chat.")
        if turn and getattr(host, "_persons_send", None) is not True:
            raise RpcError(f"Only a message you send in Angelo chat can start a {spec['name']} turn.")
        refusal = personal_refusal_now()
        if refusal is not None:
            raise RpcError(refusal)
        decision = policy_deny_read.require(spec["cli"], context.workspace, projects=policy_gate.chat_folders(context))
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
                name = self._spec()["name"]
                status = {"completed": f"{name} tool finished", "failed": f"{name} tool failed"}
                self._emit(turn.owner, "status", {"text": status.get(update.get("status"), f"{name} is using a tool…")})

    def _open(self, context, native, turn):
        with self._lock:
            epoch = self._epoch
        spec = self._spec()
        program = executable(self.harness_mode)
        workspace = Path(context.workspace).resolve() / spec["workspace_dir"]
        owned_paths.require_writable(workspace).mkdir(mode=0o700, parents=True, exist_ok=True)
        name = "ang" + secrets.token_hex(4)
        argv = specs.launch_command(self.harness_mode, program, workspace)
        env = specs.launch_environment(self.harness_mode, program)
        process = cli_runtime.launch(argv, env=env, cwd=str(workspace), **launch_options())
        connection = AcpConnection(process, on_request=_request, process_group=True,
                                   on_notification=lambda method, params: self._notification(method, params, connection))
        with self._lock:
            if epoch != self._epoch:
                connection.close()
                raise RpcError(self._disconnected())
            self._starting = connection
        connection.start()
        hello = connection.request("initialize", {"protocolVersion": 1, "clientCapabilities": {}}, 30)
        if not isinstance(hello, dict) or hello.get("protocolVersion") != 1 or not _agent_matches(self.harness_mode, hello):
            raise RpcError(self._disconnected())
        capabilities = hello.get("agentCapabilities") or {}
        params = {"cwd": str(workspace), "mcpServers": []}
        tools = None
        if turn:
            if (capabilities.get("mcpCapabilities") or {}).get("http") is not True:
                raise RpcError(self._no_tools())
            tools = ToolServer(name, tools=self._tool_list, calls=self._tool_call, admit=self._tool_turn).start()
            with self._lock:
                if self._epoch != epoch:
                    tools.close()
                    raise RpcError(self._disconnected())
                self._tools = tools
            params["mcpServers"].append(tools.descriptor())
        if native:
            restore = _resume_method(capabilities)
            if not restore:
                raise ContextLost(self._lost())
            try:
                result = connection.request(restore, dict(params, sessionId=native), 60)
            except AcpError:
                raise ContextLost(self._lost()) from None
        else:
            result = connection.request("session/new", params, 60)
        values = harness_session.options(self.harness_mode, result)
        session = result.get("sessionId", native)
        if not isinstance(session, str) or not session or (native and native != session):
            raise RpcError(self._disconnected())
        if tools and not (tools.connected.wait(5) and tools.listed.wait(5) and tools.served):
            raise RpcError(self._no_tools())
        with self._lock:
            if epoch != self._epoch or not connection.alive():
                raise RpcError(self._disconnected())
            self._connection, self._starting, self._session = connection, None, session
            self._images = (capabilities.get("promptCapabilities") or {}).get("image") is True
            self._model_images = self._images
            self._options, self._fresh, self._seen_calls = values, not native, {}

    def list_models(self):
        self.connect(turn=False)
        return harness_session.catalog(self.harness_mode, self._options, self._images)

    def connect(self, *, turn=True):
        context = self.controller
        native = context.state.get("native_id") if turn else None
        try:
            self._admit(context, turn)
            if not self.has_warm_runtime() or self._session != native or (turn and self._tools is None):
                self.close()
                self._open(context, native, turn)
            if turn:
                choice = dict(context.turn_options or context.state.get("options") or {})
                choice["model"] = choice.get("model") or context.settings.get("model")
                self._options, model = harness_session.configure(
                    self.harness_mode, self._connection, self._session, self._options, choice,
                    pinned=pinned_effort(getattr(context, "submitted_options", context.state.get("options"))))
                models = harness_session.catalog(self.harness_mode, self._options, self._images)
                self._model_images = next((m["images"] for m in models if m["id"] == model), self._images)
                self._model = model
                context.emit("native_session", {"id": self._session, "model": model})
                context.emit("models", {"models": models})
            return self._session
        except (AcpEnded, AcpError, OSError) as error:
            self.close()
            raise RpcError(self._sign_in() if isinstance(error, AcpError) else self._disconnected()) from None
        except Exception:
            self.close()
            raise

    def _turn(self, native_id, text, references=(), *, owner, direct=None, steers=()):
        context = owner.controller
        self._admit(context, True)
        if references and not (self._images and getattr(self, "_model_images", self._images)):
            raise RpcError(f"This {self._spec()['name']} session does not accept images.")
        blocks, opening = self._prompt_blocks(context, text, references)
        with self._wire, self._lock:
            connection = self._connection
            if not self._current(owner):
                return None
            if not connection or not connection.alive() or native_id != self._session or not self._tools:
                raise RpcError(self._disconnected())
            turn = self._active = _Turn(owner, connection)
            try:
                turn.ticket = connection.send("session/prompt", {"sessionId": self._session, "prompt": blocks},
                                              on_answer=lambda _waiter: self._end_delivery(turn))
            except AcpEnded:
                self._active = None
                turn.delivery.close()
                raise RpcError(self._disconnected()) from None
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
            raise RpcError(self._sign_in() if isinstance(error, AcpError) else self._disconnected()) from None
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
            name = self._spec()["name"]
            raise RpcError(f"{name} stopped before finishing the reply. Check your provider and model limits.")
        turn.result = {"result": turn.text.text()}
        return turn


class DeepSeekHarnessProvider(LocalAcpHarnessProvider):
    harness_mode = "deepseek_harness"
    model_text = specs.model_text("deepseek_harness")


class QwenCodeProvider(LocalAcpHarnessProvider):
    harness_mode = "qwen_code"
    model_text = specs.model_text("qwen_code")


class MiniMaxCodeProvider(LocalAcpHarnessProvider):
    harness_mode = "minimax_code"
    model_text = specs.model_text("minimax_code")


class KimiCodeProvider(LocalAcpHarnessProvider):
    harness_mode = "kimi_code"
    model_text = specs.model_text("kimi_code")


PROVIDER_CLASSES = {
    "deepseek_harness": DeepSeekHarnessProvider,
    "qwen_code": QwenCodeProvider,
    "minimax_code": MiniMaxCodeProvider,
    "kimi_code": KimiCodeProvider,
}
