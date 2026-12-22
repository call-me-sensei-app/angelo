# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OpenCode in Angelo's own chat. A synthetic ACP subprocess uses the real authenticated MCP listener."""

import suite_isolation  # noqa: F401  First. No user account or provider.

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
import host_waits
from antigravity_fixtures import Context, isolate_policy_sources
from fake_acp_agent import Credentials, Launcher, carbon_options
from angelo_agent import cli_runtime, managed_policy, opencode_provider as oc, provider_registry, providers
from angelo_agent.authentication import NativeAuthentication
from angelo_agent.connections import ConnectionStore
from angelo_agent.protocol import RpcError

HELLO = {"protocolVersion": 1, "agentInfo": {"name": "OpenCode", "version": "1.19.6"},
         "agentCapabilities": {"loadSession": True, "mcpCapabilities": {"http": True}}}


def setUpModule():
    unittest.addModuleCleanup(isolate_policy_sources())


class OpenCode(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.ctx = Context(directory, "opencode-test")
        self.ctx.workspace = Path(directory)
        self.ctx.state.update(provider="opencode")
        self.ctx.turn_attachments, self.ctx.references = [], []
        self.ctx.allowed_tools = {"angelo_inspect_scene"}
        self.ctx.turn_options = {"model": "second/model", "effort": "medium"}
        self.ctx.state["options"] = self.ctx.turn_options
        self.ctx.settings.update(opencode_agent="plan")
        self.calls = []

        def request(identity, name, arguments, respond, **kwargs):
            self.calls.append((name, arguments, kwargs.get("delivery_owner")))
            respond({"ok": True, "objects": []})

        self.ctx.request_tool = request
        signed = Credentials(shared=True)
        signed.sign_in(None, "test")
        self.launch = Launcher(signed, initialize_result=HELLO, models=carbon_options(
            models=["first/model", "second/model"], modes=("build", "plan"), mode="build"))
        self.enterContext(patch.object(cli_runtime, "launch", self.launch))
        self.enterContext(patch.object(cli_runtime, "find_executable", return_value="/example/bin/opencode"))
        self.enterContext(patch.object(managed_policy, "current", return_value=managed_policy.Policy()))
        self.provider = oc.OpenCodeProvider(self.ctx, self.ctx.settings)
        self.addCleanup(self.provider.close)

    def connect(self):
        self.ctx.state["native_id"] = self.provider.connect()
        return self.launch.agents[-1]

    def test_registry_and_connection_have_no_key_or_sign_in_command(self):
        self.assertIs(providers.provider_type("opencode"), oc.OpenCodeProvider)
        self.assertTrue(provider_registry.person_turns_only("opencode"))
        self.assertFalse(provider_registry.uses_key("opencode"))
        self.assertFalse(provider_registry.is_native_signin("opencode"))
        record = ConnectionStore(self.ctx.workspace).add("OPENCODE", "LOCAL")
        self.assertEqual(record["mode"], "opencode")
        self.assertEqual(ConnectionStore(self.ctx.workspace).records[record["id"]], record)
        auth = NativeAuthentication()
        with self.assertRaises(ValueError):
            auth.start("opencode", {}, self.ctx.workspace, api_key="never-a-key")
        auth.start("opencode", {}, self.ctx.workspace, identity=record["id"])
        host_waits.until(lambda: not auth.running, pump=auth.pump)
        self.assertEqual(auth.status[record["id"]], "Connected to OpenCode")
        self.assertFalse(self.launch.commands)

    def test_explicit_missing_executable_never_uses_another_installation(self):
        with patch.object(cli_runtime, "_chosen", (("opencode", str(self.ctx.workspace / "absent")),)):
            with self.assertRaises(RpcError):
                self.connect()
        self.assertFalse(self.launch.commands)

    def test_discovery_advertises_only_the_local_catalog_without_a_tool_server_or_prompt(self):
        with patch.dict(os.environ, {"OPENCODE_PERMISSION": "unsafe", "ANTHROPIC_API_KEY": "not-shared"}):
            models = self.provider.list_models()
        agent = self.launch.agents[-1]
        self.assertEqual([m["id"] for m in models], ["first/model", "second/model"])
        self.assertTrue(models[0]["default"])
        self.assertNotIn("ANTHROPIC_API_KEY", agent.env)
        self.assertEqual(json.loads(agent.env["OPENCODE_PERMISSION"])["*"], "deny")
        self.assertEqual(self.launch.commands[0][1:], ["acp", "--pure"])
        self.assertEqual([r["method"] for r in agent.received], ["initialize", "session/new"])
        self.assertFalse(agent.tools_seen)

    def test_selection_and_chat_stream_use_the_native_controller_once_per_call(self):
        agent = self.connect()
        session = self.ctx.state["native_id"]
        self.assertEqual([o["currentValue"] for o in agent.sessions[session]["options"]],
                         ["second/model", "plan", "medium"])

        def answer(cli, sid, params, reply):
            cli.notify("another-session", {"sessionUpdate": "agent_message_chunk",
                                          "content": {"type": "text", "text": "stale"}})
            cli.notify(sid, {"sessionUpdate": "tool_call", "toolCallId": "call-1", "title": "private tool arguments"})
            for name in ("angelo_inspect_scene", "angelo_inspect_scene", "not_allowed"):
                cli._mcp_post(cli.sessions[sid]["mcp"][0], {"jsonrpc": "2.0", "method": "tools/call",
                              "id": name, "params": {"name": name, "arguments": {}}})
            for part in ("All ", "done."):
                cli.notify(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": part}})
            reply({"stopReason": "end_turn"})

        agent.turn = answer
        self.assertEqual(self.provider.run(session, "Look at this scene"), "completed")
        self.assertEqual([name for name, _, _ in self.calls], ["angelo_inspect_scene"] * 2)
        self.assertIsNone(self.calls[0][-1])   # The host's own inspection.
        self.assertFalse(self.calls[1][-1].current())   # The MCP turn ended with its terminal answer.
        self.assertFalse(self.provider._tool_turn(self.provider._tools))
        self.assertEqual([d["text"] for k, d in self.ctx.events if k == "delta"], ["All ", "done."])
        self.assertEqual([d["text"] for k, d in self.ctx.events if k == "message_complete"], ["All done."])
        self.assertIn("status", dict(self.ctx.events))
        self.assertNotIn("private tool arguments", str(self.ctx.events))
        self.assertNotIn("Antigravity", str(agent.received))

    def test_no_fallback_on_changed_model_agent_or_effort(self):
        for field in ("model", "opencode_agent", "effort"):
            options = self.ctx.settings if field == "opencode_agent" else self.ctx.turn_options
            with self.subTest(field=field), patch.dict(options, {field: "low" if field == "model" else "ultra"}):
                with self.assertRaisesRegex(RpcError, "no longer offers"):
                    self.provider.connect()
                self.assertFalse(self.provider.running())
        self.assertFalse(self.calls)

    def test_adaptive_effort_works_when_the_selected_model_has_no_variants(self):
        from angelo_agent.chat_settings import prepare_turn_options
        self.launch.options["models"] = carbon_options(models=["second/model"], modes=("build", "plan"),
                                                        mode="build", thinking=())
        self.ctx.state["options"] = {"model": "second/model", "effort": "auto"}
        self.ctx.turn_options = prepare_turn_options(self.ctx, self.ctx.state["options"], "opencode", text="Hi")
        agent = self.connect()
        self.assertEqual(len(agent.sessions[self.ctx.state["native_id"]]["options"]), 2)
        self.ctx.state["options"]["effort"] = "high"
        with self.assertRaisesRegex(RpcError, "no longer offers"):
            self.provider.connect()

    def test_runtime_context_preserves_unpinned_effort_across_resolved_turn(self):
        # The real controller resolves adaptive effort before RuntimeContext.begin.
        from angelo_agent.controller import Controller
        directory = self.enterContext(tempfile.TemporaryDirectory())
        host = Controller(directory, settings=dict(self.ctx.settings))
        self.addCleanup(host.close)
        host.state.update(provider="opencode", options={"model": "second/model", "effort": ""})
        host._submitted_options = dict(host.state["options"])
        host.turn_options = {"model": "second/model", "effort": "medium"}
        host._persons_send = True
        context = host.runtime_context()
        context.emit = self.ctx.emit
        context.request_tool = self.ctx.request_tool
        self.launch.options["models"] = carbon_options(models=["second/model"], modes=("build", "plan"),
                                                        mode="build", thinking=())
        provider = oc.OpenCodeProvider(context, host.settings)
        self.addCleanup(provider.close)
        # A user changing the next turn must not change this request's pin.
        host._submitted_options["effort"] = "high"
        try:
            session = provider.connect()
        except RpcError as error:
            self.fail(f"Unpinned effort was rejected: {error}")
        self.assertTrue(session)
        self.assertEqual(context.state["options"]["effort"], "medium")
        self.assertEqual(len(self.launch.agents[-1].sessions[session]["options"]), 2)

    def test_runtime_context_distinguishes_auto_and_explicit_effort(self):
        from angelo_agent.controller import Controller
        cases = (
            ("auto-no-variants", "auto", "medium", (), None, False),
            ("unpinned-default-variants", "", "medium", ("low", "medium", "high"), "medium", False),
            ("explicit-supported", "high", "high", ("low", "medium", "high"), "high", False),
            ("explicit-unsupported", "high", "high", ("low", "medium"), None, True),
            ("explicit-no-variants", "medium", "medium", (), None, True),
        )
        for name, submitted, resolved, levels, expected, rejected in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                host = Controller(directory, settings=dict(self.ctx.settings))
                provider = None
                try:
                    host.state.update(provider="opencode", options={"model": "second/model", "effort": submitted})
                    host._submitted_options = dict(host.state["options"])
                    host.turn_options = {"model": "second/model", "effort": resolved}
                    host._persons_send = True
                    context = host.runtime_context()
                    context.emit = self.ctx.emit
                    context.request_tool = self.ctx.request_tool
                    self.launch.options["models"] = carbon_options(models=["second/model"], modes=("build", "plan"),
                                                                    mode="build", thinking=levels)
                    provider = oc.OpenCodeProvider(context, host.settings)
                    # Future UI choices cannot modify the request-owned copy.
                    host._submitted_options["effort"] = "low"
                    if rejected:
                        with self.assertRaisesRegex(RpcError, "no longer offers"):
                            provider.connect()
                    else:
                        session = provider.connect()
                        options = self.launch.agents[-1].sessions[session]["options"]
                        effort = next((o["currentValue"] for o in options if o["id"] == "thinking"), None)
                        self.assertEqual(effort, expected)
                finally:
                    if provider:
                        provider.close()
                    host.close()

    def test_runtime_context_captures_each_new_request_not_previous_pin(self):
        from angelo_agent.controller import Controller
        with tempfile.TemporaryDirectory() as directory:
            host = Controller(directory, settings=dict(self.ctx.settings))
            try:
                host.state.update(provider="opencode", options={"model": "second/model", "effort": ""})
                host._submitted_options = dict(host.state["options"])
                host.turn_options = {"model": "second/model", "effort": "medium"}
                first = host.runtime_context()
                self.assertEqual(first.submitted_options["effort"], "")
                host._submitted_options = {"model": "second/model", "effort": "high"}
                self.assertEqual(first.submitted_options["effort"], "")
                host._request_generation += 1  # A new request invalidates the old fence.
                second = host.runtime_context()
                self.assertIsNot(first, second)
                self.assertFalse(first.request_fence.matches(host))
                self.assertTrue(second.request_fence.matches(host))
                self.assertEqual(first.submitted_options["effort"], "")
                self.assertEqual(second.submitted_options["effort"], "high")
            finally:
                host.close()

    def test_permission_requests_are_never_native_approvals(self):
        self.assertEqual(oc._request("session/request_permission", {})[1]["outcome"]["outcome"], "cancelled")
        for method in ("fs/read_text_file", "terminal/create"):
            self.assertEqual(oc._request(method, {})[:2], ("error", -32601))

    def test_stopped_turn_cannot_dispatch_or_append_text(self):
        agent = self.connect()
        done = threading.Event()

        def answer(cli, sid, params, reply):
            self.provider.stop()
            host_waits.until(lambda: cli.cancels)
            cli._mcp_post(cli.sessions[sid]["mcp"][0], {"jsonrpc": "2.0", "method": "tools/call", "id": 7,
                          "params": {"name": "angelo_inspect_scene", "arguments": {}}})
            cli.notify(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "late"}})
            done.set()
            reply({"stopReason": "cancelled"})

        agent.turn = answer
        self.assertEqual(self.provider.run(self.ctx.state["native_id"], "Stop", observation={}), "interrupted")
        self.assertTrue(done.is_set())
        self.assertFalse(self.calls)
        self.assertFalse(self.provider.running())
        self.assertNotIn("late", str(self.ctx.events))

    def test_person_policy_and_worker_checks_precede_launch(self):
        for field, value in (("_persons_send", False), ("hosted_in_worker", True)):
            with patch.object(self.ctx, field, value, create=True), self.assertRaises(RpcError):
                self.provider.connect()
        with patch.object(oc, "personal_refusal_now", return_value="policy refused"), self.assertRaises(RpcError):
            self.provider.connect()
        self.assertFalse(self.launch.commands)

    def test_unknown_session_and_raw_error_do_not_leak_cli_text(self):
        self.ctx.state["native_id"] = "unavailable"
        with self.assertRaises(oc.ContextLost):
            self.provider.connect()
        self.ctx.state["native_id"] = None
        agent = self.connect()
        agent._on_session_prompt = lambda identity, params: agent._error(identity, 123, "private details")
        with self.assertRaisesRegex(RpcError, "opencode auth login") as caught:
            self.provider.run(self.ctx.state["native_id"], "Go", observation={})
        self.assertNotIn("private details", str(caught.exception))
