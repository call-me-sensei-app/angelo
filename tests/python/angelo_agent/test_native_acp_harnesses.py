# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local ACP coding harnesses (DeepSeek Harness, Qwen Code, MiniMax Code, Kimi Code) in Angelo chat and External MCP."""

import suite_isolation  # noqa: F401  First. No user account or provider.

import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
import host_waits
from antigravity_fixtures import Context, isolate_policy_sources
from fake_acp_agent import Credentials, FakeAgent, Launcher, carbon_options
from angelo_agent import (
    acp_harness_provider as hp,
    acp_harness_session as hs,
    acp_harness_specs as specs,
    app_marks,
    app_policy,
    cli_runtime,
    external_app_names,
    external_setup,
    external_setup_harnesses,
    managed_policy,
    provider_registry,
    providers,
)
from angelo_agent.authentication import NativeAuthentication
from angelo_agent.connections import ConnectionStore
from angelo_agent.external_setup import SetupError
from angelo_agent.protocol import RpcError

PYTHON = "/Applications/Angelo.app/Contents/Resources/5.3/python/bin/python3.13"


def setUpModule():
    unittest.addModuleCleanup(isolate_policy_sources())


class ResumeFakeAgent(FakeAgent):
    """Extends ``FakeAgent`` with ACP ``session/resume`` support (DeepSeek Harness v0.3.0-rc.4)."""

    def _on_session_resume(self, identity, params):
        if not self._signed(identity):
            return
        session = params.get("sessionId")
        if session not in self.sessions:
            return self._error(identity, -32602, "Unknown session")
        self.sessions[session]["mcp"] = params.get("mcpServers")
        self._answer_session(
            identity,
            params.get("mcpServers"),
            {"sessionId": session, "configOptions": self.sessions[session]["options"]},
        )


class ResumeLauncher(Launcher):
    def __call__(self, command, *, env, cwd=None, **_kwargs):
        self.commands.append(list(command))
        agent = ResumeFakeAgent(self.credentials, env, **self.options)
        agent.cwd = cwd
        agent.cwd_at_start = sorted(os.listdir(cwd)) if cwd else None
        self.agents.append(agent)
        return agent


def dsh_options():
    """Provider-grouped DeepSeek Harness ``configOptions`` shape."""
    return [
        {
            "id": "model",
            "name": "Model",
            "category": "model",
            "type": "select",
            "currentValue": "deepseek/deepseek-chat",
            "options": [
                {
                    "group": "deepseek",
                    "name": "DeepSeek",
                    "options": [
                        {"value": "deepseek/deepseek-chat", "name": "DeepSeek Chat"},
                        {"value": "deepseek/deepseek-reasoner", "name": "DeepSeek Reasoner"},
                    ],
                },
            ],
        },
        {
            "id": "reasoning_effort",
            "name": "Reasoning Effort",
            "category": "thought_level",
            "type": "select",
            "currentValue": "medium",
            "options": [
                {"value": "low", "name": "Low"},
                {"value": "medium", "name": "Medium"},
                {"value": "high", "name": "High"},
            ],
        },
    ]


def minimax_options():
    """MiniMax Code ``configOptions`` shape (``permissionMode``, ``model``, ``thinkingEffort``)."""
    return [
        {
            "id": "permissionMode",
            "name": "Permission Mode",
            "category": "mode",
            "type": "select",
            "currentValue": "yolo",
            "options": [{"value": "ask", "name": "Ask"}, {"value": "yolo", "name": "Yolo"}],
        },
        {
            "id": "model",
            "name": "Model",
            "category": "model",
            "type": "select",
            "currentValue": "MiniMax-M2.5",
            "options": [
                {"value": "MiniMax-M2.5", "name": "MiniMax M2.5"},
                {"value": "MiniMax-M2.5-Highspeed", "name": "MiniMax M2.5 Highspeed"},
            ],
        },
        {
            "id": "thinkingEffort",
            "name": "Thinking Effort",
            "category": "thought_level",
            "type": "select",
            "currentValue": "medium",
            "options": [
                {"value": "low", "name": "Low"},
                {"value": "medium", "name": "Medium"},
                {"value": "high", "name": "High"},
            ],
        },
    ]


HELLO_BY_MODE = {
    "deepseek_harness": {
        "protocolVersion": 1,
        "agentInfo": {"name": "deepseek-harness-acp", "version": "0.3.0-rc.5"},
        "agentCapabilities": {
            "promptCapabilities": {"image": False},
            "mcpCapabilities": {"http": True},
            "sessionCapabilities": {"close": {}, "list": {}, "resume": {}},
        },
    },
    "qwen_code": {
        "protocolVersion": 1,
        "agentInfo": {"name": "qwen-code", "version": "0.31.1"},
        "agentCapabilities": {
            "loadSession": True,
            "promptCapabilities": {"image": True},
            "mcpCapabilities": {"http": True, "sse": True},
        },
    },
    "minimax_code": {
        "protocolVersion": 1,
        "agentInfo": {"name": "minimax-code", "version": "0.9.2"},
        "agentCapabilities": {
            "loadSession": True,
            "promptCapabilities": {"image": True},
            "mcpCapabilities": {"http": True, "sse": True},
        },
    },
    "kimi_code": {
        "protocolVersion": 1,
        "agentInfo": {"name": "Kimi Code CLI", "version": "2.11.0"},
        "agentCapabilities": {
            "loadSession": True,
            "promptCapabilities": {"image": True},
            "mcpCapabilities": {"http": True, "sse": True},
        },
    },
}


class HarnessRegistryAndAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)

    def test_all_four_harnesses_register_as_keyless_person_only_local_providers(self):
        expected_classes = {
            "deepseek_harness": hp.DeepSeekHarnessProvider,
            "qwen_code": hp.QwenCodeProvider,
            "minimax_code": hp.MiniMaxCodeProvider,
            "kimi_code": hp.KimiCodeProvider,
        }
        store = ConnectionStore(self.workspace)
        auth = NativeAuthentication()
        with patch.object(cli_runtime, "find_executable", side_effect=lambda cli, *_a: f"/example/bin/{cli}"), \
                patch.object(cli_runtime, "launch", side_effect=AssertionError("must not spawn on auth check")):
            for mode in specs.HARNESS_MODES:
                spec = specs.spec_for(mode)
                with self.subTest(mode=mode):
                    self.assertIs(providers.provider_type(mode), expected_classes[mode])
                    self.assertTrue(provider_registry.person_turns_only(mode))
                    self.assertFalse(provider_registry.uses_key(mode))
                    self.assertFalse(provider_registry.is_native_signin(mode))
                    self.assertEqual(provider_registry.billing_label(mode), provider_registry.LOCAL_CLI_ACCOUNT)
                    record = store.add(spec["provider"], "LOCAL")
                    self.assertEqual(record["mode"], mode)
                    self.assertEqual(store.records[record["id"]], record)
                    with self.assertRaises(ValueError):
                        auth.start(mode, {}, self.workspace, api_key="never-a-key")
                    auth.start(mode, {}, self.workspace, identity=record["id"])
                    host_waits.until(lambda: not auth.running, pump=auth.pump)
                    self.assertEqual(auth.status[record["id"]], spec["connect_status"])

    def test_explicit_missing_executable_never_falls_back(self):
        for mode in specs.HARNESS_MODES:
            cli = specs.spec_for(mode)["cli"]
            with self.subTest(mode=mode), \
                    patch.object(cli_runtime, "_chosen", ((cli, str(self.workspace / "missing-bin")),)):
                with self.assertRaises(RpcError):
                    hp.executable(mode)


class HarnessConfinementAndTurnTests(unittest.TestCase):
    def _make_harness(self, mode, *, options=None):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        ctx = Context(directory, f"{mode}-test")
        ctx.workspace = Path(directory)
        ctx.state.update(provider=mode)
        ctx.turn_attachments, ctx.references = [], []
        ctx.allowed_tools = {"angelo_inspect_scene"}
        calls = []

        def request(identity, name, arguments, respond, **kwargs):
            calls.append((name, arguments, kwargs.get("delivery_owner")))
            respond({"ok": True, "objects": []})

        ctx.request_tool = request
        signed = Credentials(shared=True)
        signed.sign_in(None, "test")
        opts = options if options is not None else carbon_options(
            models=["first/model", "second/model"], modes=("default", "auto"), mode="auto")
        launch = ResumeLauncher(signed, initialize_result=HELLO_BY_MODE[mode], models=opts)
        provider = hp.PROVIDER_CLASSES[mode](ctx, ctx.settings)
        self.addCleanup(provider.close)
        return ctx, provider, launch, calls

    def test_deepseek_harness_confinement_grouped_catalog_and_session_resume(self):
        ctx, provider, launch, calls = self._make_harness("deepseek_harness", options=dsh_options())
        ctx.turn_options = {"model": "deepseek/deepseek-reasoner", "effort": "high"}
        ctx.state["options"] = ctx.turn_options
        with patch.object(cli_runtime, "launch", launch), \
                patch.object(cli_runtime, "find_executable", return_value="/example/bin/dsh"), \
                patch.object(managed_policy, "current", return_value=managed_policy.Policy()), \
                patch.dict(os.environ, {"DEEPSEEK_API_KEY": "secret", "ANTHROPIC_API_KEY": "secret"}):
            models = provider.list_models()
            self.assertEqual([m["id"] for m in models], ["deepseek/deepseek-chat", "deepseek/deepseek-reasoner"])
            self.assertTrue(models[0]["default"])
            self.assertEqual(models[0]["efforts"], ["low", "medium", "high"])
            self.assertFalse(models[0]["images"])

            agent = launch.agents[-1]
            self.assertNotIn("DEEPSEEK_API_KEY", agent.env)
            self.assertNotIn("ANTHROPIC_API_KEY", agent.env)
            self.assertEqual(agent.env["DO_NOT_TRACK"], "1")
            cmd = launch.commands[-1]
            self.assertEqual(cmd[:3], ["/example/bin/dsh", "--profile", "acp"])
            self.assertEqual(cmd[3], "--patch")
            patch_path = Path(cmd[4])
            self.assertTrue(patch_path.is_file())
            self.assertEqual(patch_path.parent, (ctx.workspace / "deepseek-harness").resolve())
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(patch_path.stat().st_mode), 0o600)
            patch_text = patch_path.read_text(encoding="utf-8")
            for plugin_id in specs.DSH_DISABLED_PLUGINS:
                self.assertIn(f"- id: {plugin_id}\n  disabled: true", patch_text)
            self.assertEqual([r["method"] for r in agent.received], ["initialize", "session/new"])
            self.assertFalse(agent.tools_seen)

            # Full turn + session/resume on an already-known session ID.
            sid = provider.connect()
            ctx.state["native_id"] = sid
            live = launch.agents[-1]
            self.assertEqual([o["currentValue"] for o in live.sessions[sid]["options"]],
                             ["deepseek/deepseek-reasoner", "high"])

            def answer(cli, session_id, params, reply):
                cli.notify(session_id, {"sessionUpdate": "tool_call", "toolCallId": "c1", "title": "secret args"})
                for name in ("angelo_inspect_scene", "angelo_inspect_scene", "not_allowed"):
                    cli._mcp_post(cli.sessions[session_id]["mcp"][0], {"jsonrpc": "2.0", "method": "tools/call",
                                  "id": name, "params": {"name": name, "arguments": {}}})
                cli.notify(session_id, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Hi!"}})
                reply({"stopReason": "end_turn"})

            live.turn = answer
            self.assertEqual(provider.run(sid, "Inspect scene"), "completed")
            self.assertEqual([name for name, _, _ in calls], ["angelo_inspect_scene"] * 2)
            self.assertNotIn("secret args", str(ctx.events))
            self.assertEqual([d["text"] for k, d in ctx.events if k == "message_complete"], ["Hi!"])

            # Images are refused when promptCapabilities.image is False.
            ctx.turn_attachments = [{"path": str(ctx.workspace / "img.png")}]
            try:
                with self.assertRaisesRegex(RpcError, "does not accept images"):
                    provider.run(sid, "Describe")
            finally:
                ctx.turn_attachments = []

            # Reopening a known session uses session/resume (DeepSeek Harness has no loadSession).
            saved_sessions = dict(live.sessions)
            orig_call = launch.__call__

            def seeded_launch(command, *, env, cwd=None, **kwargs):
                ag = orig_call(command, env=env, cwd=cwd, **kwargs)
                ag.sessions.update(saved_sessions)
                return ag

            provider.close()
            with patch.object(cli_runtime, "launch", seeded_launch):
                resumed = provider.connect()
            self.assertEqual(resumed, sid)
            self.assertIn("session/resume", [r["method"] for r in launch.agents[-1].received])
            self.assertNotIn("session/load", [r["method"] for r in launch.agents[-1].received])

            # Unknown session triggers session/resume and raises ContextLost cleanly.
            provider.close()
            ctx.state["native_id"] = "stale-session"
            with self.assertRaises(hp.ContextLost):
                provider.connect()
            self.assertEqual(launch.agents[-1].received[-1]["method"], "session/resume")

    def test_qwen_minimax_and_kimi_confinement_and_safety_pins(self):
        cases = (
            ("qwen_code", "qwen", None, {"model": "second/model", "effort": "high"}),
            ("minimax_code", "mcode", minimax_options(), {"model": "MiniMax-M2.5-Highspeed", "effort": "high"}),
            ("kimi_code", "kimi", None, {"model": "second/model", "effort": "medium"}),
        )
        for mode, cli, opts, turn_opts in cases:
            with self.subTest(mode=mode):
                ctx, provider, launch, _calls = self._make_harness(mode, options=opts)
                ctx.turn_options = dict(turn_opts)
                ctx.state["options"] = dict(turn_opts)
                with patch.object(cli_runtime, "launch", launch), \
                        patch.object(cli_runtime, "find_executable", return_value=f"/example/bin/{cli}"), \
                        patch.object(managed_policy, "current", return_value=managed_policy.Policy()), \
                        patch.dict(os.environ, {"OPENAI_API_KEY": "secret", "ANTHROPIC_API_KEY": "secret"}):
                    sid = provider.connect()
                agent = launch.agents[-1]
                cmd = launch.commands[-1]
                self.assertNotIn("OPENAI_API_KEY", agent.env)
                self.assertNotIn("ANTHROPIC_API_KEY", agent.env)
                self.assertEqual(agent.env["DO_NOT_TRACK"], "1")
                selected = {o["id"]: o["currentValue"] for o in agent.sessions[sid]["options"]}
                if mode == "qwen_code":
                    self.assertEqual(cmd[1:3], ["--acp", "--exclude-tools"])
                    self.assertEqual(set(cmd[3].split(",")), set(specs.QWEN_EXCLUDED_TOOLS))
                    self.assertEqual(selected["mode"], "default")
                    self.assertEqual(selected["model"], "second/model")
                elif mode == "minimax_code":
                    self.assertEqual(cmd[1:], ["acp", "--no-ptc"])
                    self.assertEqual(agent.env["MCODE_DISABLE_TELEMETRY"], "1")
                    self.assertEqual(selected["permissionMode"], "ask")
                    self.assertEqual(selected["model"], "MiniMax-M2.5-Highspeed")
                    self.assertEqual(selected["thinkingEffort"], "high")
                elif mode == "kimi_code":
                    self.assertEqual(cmd[1:], ["acp"])
                    self.assertEqual(set(agent.env["KIMI_CODE_TOOLS_DISABLED"].split(",")), set(specs.KIMI_DISABLED_TOOLS))
                    self.assertEqual(selected["mode"], "default")
                    self.assertEqual(selected["model"], "second/model")
                    self.assertEqual(selected["thinking"], "medium")

    def test_no_silent_fallback_permission_refusal_stop_and_guard_checks(self):
        ctx, provider, launch, calls = self._make_harness("qwen_code")
        ctx.turn_options = {"model": "missing/model", "effort": "medium"}
        ctx.state["options"] = ctx.turn_options
        with patch.object(cli_runtime, "launch", launch), \
                patch.object(cli_runtime, "find_executable", return_value="/example/bin/qwen"), \
                patch.object(managed_policy, "current", return_value=managed_policy.Policy()):
            with self.assertRaisesRegex(RpcError, "no longer offers"):
                provider.connect()
            self.assertFalse(provider.running())

            # Permission requests always cancel; fs/terminal methods are rejected with -32601.
            self.assertEqual(hp._request("session/request_permission", {})[1]["outcome"]["outcome"], "cancelled")
            for method in ("fs/read_text_file", "terminal/create"):
                self.assertEqual(hp._request(method, {})[:2], ("error", -32601))

            # Person-only, worker, and policy checks precede launch.
            before = len(launch.commands)
            ctx.turn_options = {"model": "second/model", "effort": "medium"}
            ctx.state["options"] = ctx.turn_options
            for field, value in (("_persons_send", False), ("hosted_in_worker", True)):
                with patch.object(ctx, field, value, create=True), self.assertRaises(RpcError):
                    provider.connect()
            with patch.object(hp, "personal_refusal_now", return_value="policy refused"), self.assertRaises(RpcError):
                provider.connect()
            self.assertEqual(len(launch.commands), before)

            # Stop cancels cleanly without dispatching late tools or appending late deltas.
            sid = provider.connect()
            agent = launch.agents[-1]
            done = threading.Event()

            def stopped_turn(cli, session_id, params, reply):
                provider.stop()
                host_waits.until(lambda: cli.cancels)
                cli._mcp_post(cli.sessions[session_id]["mcp"][0], {"jsonrpc": "2.0", "method": "tools/call",
                              "id": 9, "params": {"name": "angelo_inspect_scene", "arguments": {}}})
                cli.notify(session_id, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "late"}})
                done.set()
                reply({"stopReason": "cancelled"})

            agent.turn = stopped_turn
            self.assertEqual(provider.run(sid, "Stop", observation={}), "interrupted")
            self.assertTrue(done.is_set())
            self.assertFalse(calls)
            self.assertNotIn("late", str(ctx.events))

            # Raw ACP errors never leak internal text.
            ctx.state["native_id"] = None
            sid2 = provider.connect()
            agent2 = launch.agents[-1]
            agent2._on_session_prompt = lambda identity, params: agent2._error(identity, 500, "secret internal traceback")
            with self.assertRaisesRegex(RpcError, "qwen") as caught:
                provider.run(sid2, "Go", observation={})
            self.assertNotIn("secret internal traceback", str(caught.exception))

    def test_adaptive_effort_with_runtime_context_works_on_variant_free_harness_model(self):
        """Twin fix for PR #9 on ACP harnesses (DeepSeek/Qwen/MiniMax/Kimi)."""
        from types import SimpleNamespace
        from angelo_agent.routing import RuntimeContext
        opts = carbon_options(models=["plain/model"], modes=("default", "auto"), mode="auto", thinking=())
        ctx, _unused, launch, _calls = self._make_harness("qwen_code", options=opts)
        host = SimpleNamespace(
            _request_generation=0, _persons_send=True,
            state={"options": {"model": "plain/model", "effort": "auto"}},
            _submitted_options={"model": "plain/model", "effort": "auto"},
            store=None, runtime_folder=ctx.workspace, references=[], models=[], cancelled=False,
        )
        rc = RuntimeContext(host, "qwen_code", ctx.settings, "", "conn-q", 1)
        rc.begin({"model": "plain/model", "effort": "medium"}, [], [])
        rc.emit, rc._persons_send = ctx.emit, True
        rc.allowed_tools, rc.request_tool = ctx.allowed_tools, ctx.request_tool
        provider = hp.QwenCodeProvider(rc, ctx.settings)
        self.addCleanup(provider.close)
        with patch.object(cli_runtime, "launch", launch), \
                patch.object(cli_runtime, "find_executable", return_value="/example/bin/qwen"), \
                patch.object(managed_policy, "current", return_value=managed_policy.Policy()):
            sid = provider.connect()
            self.assertTrue(sid)
            host._submitted_options = {"model": "plain/model", "effort": "high"}
            rc.begin({"model": "plain/model", "effort": "high"}, [], [])
            with self.assertRaisesRegex(RpcError, "no longer offers"):
                provider.connect()


class ExternalMcpHarnessesTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="angelo-harness-mcp-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        self.state = self.home / "state"

    def test_json_harnesses_round_trip_with_900s_timeouts_and_env_overrides(self):
        cases = (
            ("qwen_code", {}, self.home / ".qwen/settings.json", "timeout"),
            ("minimax_code", {"MINIMAX_DATA_DIR": str(self.home / "mm-data")}, self.home / "mm-data/mcp.json", "timeout"),
            ("kimi_code", {"KIMI_CODE_HOME": str(self.home / "kimi-home")}, self.home / "kimi-home/mcp.json", "toolTimeoutMs"),
        )
        for app, environ, expected_path, timeout_key in cases:
            with self.subTest(app=app):
                self.assertEqual(external_setup.settings_file(app, home=self.home, environ=environ), expected_path)
                expected_path.parent.mkdir(parents=True, exist_ok=True)
                expected_path.write_text(json.dumps({"keep": True, "mcpServers": {"other": {"command": "x"}}}))
                self.assertTrue(external_setup.installed(app, home=self.home, environ=environ, which=lambda _: None))

                external_setup.connect(app, PYTHON, self.state, home=self.home, environ=environ, platform="darwin")
                data = json.loads(expected_path.read_text(encoding="utf-8"))
                self.assertTrue(data["keep"])
                self.assertIn("other", data["mcpServers"])
                entry = data["mcpServers"]["angelo"]
                self.assertEqual(entry["command"], PYTHON)
                self.assertEqual(entry[timeout_key], 900_000)
                self.assertTrue((expected_path.parent / (expected_path.name + ".angelo-backup")).is_file())
                self.assertTrue(external_setup.has_entry(app, home=self.home, environ=environ))
                self.assertEqual(external_setup.elsewhere(app, PYTHON, self.state, home=self.home, environ=environ), "")
                self.assertTrue(external_setup.disconnect(app, home=self.home, environ=environ, platform="darwin"))
                after = json.loads(expected_path.read_text(encoding="utf-8"))
                self.assertEqual(set(after["mcpServers"]), {"other"})
                self.assertFalse(external_setup.has_entry(app, home=self.home, environ=environ))

                snippet = json.loads(external_setup.snippet(app, PYTHON, self.state))
                self.assertEqual(snippet["mcpServers"]["angelo"][timeout_key], 900_000)

    def test_deepseek_harness_is_copy_setup_only_yaml_with_900s_timeout(self):
        environ = {"DSH_HOME": str(self.home / "custom-dsh")}
        self.assertEqual(
            external_setup.settings_file("deepseek_harness", home=self.home, environ=environ),
            self.home / "custom-dsh/profiles/web/cordis.patch.yml",
        )
        with self.assertRaises(SetupError):
            external_setup.connect("deepseek_harness", PYTHON, self.state, home=self.home, environ=environ)
        self.assertFalse(external_setup.disconnect("deepseek_harness", home=self.home, environ=environ))
        yaml_text = external_setup.snippet("deepseek_harness", PYTHON, self.state)
        self.assertIn("@deepseek-ai/dsh-mcp-client", yaml_text)
        self.assertIn("serverName: angelo", yaml_text)
        self.assertIn("transport: stdio", yaml_text)
        self.assertIn("toolCallTimeoutMs: 900000", yaml_text)
        self.assertIn(json.dumps(PYTHON), yaml_text)
        self.assertIn("--client", yaml_text)
        self.assertIn("deepseek-harness", yaml_text)

    def test_policy_names_glyphs_and_500_line_module_budget(self):
        for app in external_setup_harnesses.HARNESS_APPS:
            self.assertIn(app, app_policy.APPS)
            self.assertIn(app, external_app_names.APP_NAMES)
            self.assertIn(app, external_app_names.DEFAULT_CLIENT)
        for glyph in ("app_deepseek", "app_qwen", "app_minimax", "app_kimi"):
            self.assertIn(glyph, app_marks.APP_STROKES)
            self.assertTrue(app_marks.APP_STROKES[glyph])
        addon = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
        for name in (
            "acp_harness_specs.py", "acp_harness_session.py", "acp_harness_provider.py",
            "acp_harness_ui_text.py", "acp_harness_ui.py", "external_setup_harnesses.py",
        ):
            lines = len((addon / name).read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(lines, 500, f"{name} has {lines} lines (> 500)")


if __name__ == "__main__":
    unittest.main()
