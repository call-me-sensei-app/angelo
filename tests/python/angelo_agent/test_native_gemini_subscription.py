# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Gemini subscription connection end to end on the host: its registry entry and record, the provider's launch
and turn lifecycle against a scripted ``agy acp`` (success, permissions, a native tool, Stop, refusal, a malformed
answer, a disconnect), and every refusal before launch."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import sys
import tempfile
import threading
import unittest
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import host_waits
import update_fixtures
from fake_acp_agent import Credentials, Launcher, carbon_options
from angelo_agent import antigravity_cli as cli
from angelo_agent import antigravity_home as homes
from angelo_agent import antigravity_provider, antigravity_signin, cli_runtime, first_run
from angelo_agent import gemini_subscription as gemini
from angelo_agent import (managed_policy, provider_registry, providers_page_model, remote_features, update_check,
                          update_feed, update_state)
from angelo_agent.antigravity_provider import AntigravityProvider
from angelo_agent.chat_settings import clean_options
from angelo_agent.claude_transport import ClaudeRequest
from angelo_agent.codex_connect import ContextLost
from angelo_agent.connections import ConnectionStore
from angelo_agent.protocol import RpcError, TransportClosed
from angelo_agent.providers import ClaudeProvider, CodexProvider, provider_type
from angelo_agent.runtime_plan import Plans
from angelo_agent.team_view import AccountView, SIGNED_IN


class Registry(unittest.TestCase):
    def test_the_connection_is_a_coding_subscription_on_its_own_runtime_with_carbon_only(self):
        spec = provider_registry.spec_for(gemini.MODE)
        self.assertEqual((spec["group"], spec["provider"], spec["method"], spec["runtime"]),
                         (provider_registry.CODING, "GOOGLE", "SUBSCRIPTION", "antigravity"))
        self.assertEqual([m["id"] for m in spec["models"]], ["gemini-4-carbon", "gemini-4-neon"])
        self.assertEqual(provider_registry.runtime_kind(gemini.MODE), "antigravity")
        self.assertEqual(provider_registry.plan_terms(gemini.MODE)["note"], gemini.INDIVIDUAL_ONLY)
        self.assertNotIn("SUBSCRIPTION", provider_registry.methods(provider_registry.CODING, "GOOGLE"))
        self.assertEqual(provider_registry.registry_wire("gemini-4-carbon"), "gemini")   # gemini_api's entry first.
        self.assertIs(provider_type(gemini.MODE), AntigravityProvider)
        self.assertIs(provider_type("claude_subscription", CodexProvider, Mock), Mock)   # A caller's own name.
        self.assertIs(provider_type("codex_subscription"), CodexProvider)
        self.assertIs(provider_type("claude_subscription"), ClaudeProvider)

    def test_a_record_is_stored_and_read_back(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ConnectionStore(directory)
            with patch.object(managed_policy, "current", return_value=managed_policy.Policy()):
                record = store.add("GOOGLE", "SUBSCRIPTION")
            self.assertEqual((record["mode"], record["reuse_native"]), (gemini.MODE, False))
            self.assertIn(record["id"], ConnectionStore(directory).records)

    def test_worker_chats_never_launch_it(self):
        plans = Plans()
        plans.executable = Mock()
        for kind in ("codex", "claude", "antigravity"):
            with self.subTest(kind=kind), self.assertRaisesRegex(RpcError, "worker chat"):
                plans.plan({"provider_kind": kind}, SimpleNamespace(mode=gemini.MODE))
        plans.executable.assert_not_called()

    def test_connect_gemini_is_offered_only_when_found_and_eligible(self):
        self.assertIn(gemini.MODE, first_run.CONNECT)
        for installed, reason, offered in ((True, None, True), (False, None, False), (None, None, False),
                                           (True, gemini.INDIVIDUAL_ONLY, False)):
            with self.subTest(installed=installed, reason=reason), patch.object(gemini, "_installed", installed), \
                    patch.object(gemini, "eligibility", return_value=reason):
                self.assertIs(first_run.runtime_available(gemini.MODE, None), offered)

    def test_signed_feed_hides_the_notice_and_an_eligible_person_gets_connect_instead(self):
        seed, keys = update_fixtures.new_key()
        now = datetime(2026, 11, 30, tzinfo=timezone.utc)
        cached_feed = update_check.cached_feed
        with (tempfile.TemporaryDirectory() as directory,
              patch.object(update_feed, "load_keys", return_value=keys),
              patch.object(update_check, "cached_feed", side_effect=lambda state, keys: cached_feed(state, keys, now)),
              patch.object(gemini, "_installed", True)):
            ui = SimpleNamespace(state_directory=lambda: directory)
            self.addCleanup(remote_features.forget)
            for disabled in ([], [gemini.MODE], []):
                envelope = update_fixtures.envelope(update_fixtures.payload(disabled_features=disabled), seed)
                update_state.save(directory, replace(update_state.load(directory), envelope=envelope.decode("utf-8")))
                remote_features.forget()
                for team, row_expected in ((AccountView(), False), (AccountView(status=SIGNED_IN, seat=True), True)):
                    with self.subTest(disabled=disabled, team=team):
                        account = SimpleNamespace(view=lambda team=team: team)
                        row = providers_page_model.gemini_row(ui, managed_policy.Policy(), account)
                        self.assertEqual(row is not None, row_expected and not disabled)
                        if row is not None:
                            self.assertEqual(row["lines"], [gemini.INDIVIDUAL_ONLY])
                            self.assertNotIn("buttons", row)
                self.assertEqual(provider_registry.enabled_in_feed(gemini.MODE, directory), not disabled)


class Context:
    """The parts of ``routing.RuntimeContext`` (and its host) the provider reads: the person's own send."""

    def __init__(self, directory, identity):
        self.cancelled, self._epoch, self._persons_send = False, 1, True
        self.state = {"provider": gemini.MODE, "native_id": None, "options": {}, "messages": []}
        self.settings = {"connection_id": identity, "auth_directory": directory}
        self.store, self.turn_options, self.models = SimpleNamespace(directory=directory), None, []
        self.base_instructions, self.allowed_tools = "BASE INSTRUCTIONS", None
        self.events = []

    def emit(self, kind, data):
        self.events.append((kind, data))


class ProviderLifecycle(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="angelo accounts ")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.directory, ignore_errors=True))
        self.identity = str(uuid.uuid4())
        self.credentials = Credentials()
        self.launcher = Launcher(self.credentials)
        for patcher in (patch.object(cli, "find", return_value="/opt/agy/agy"),
                        patch.object(cli, "version", return_value=(1, 5, 16)),
                        patch.object(managed_policy, "current", return_value=managed_policy.Policy()),
                        patch("angelo_agent.remote_features.enabled", return_value=True),
                        patch.object(gemini, "_live_team", return_value=AccountView()),
                        patch("angelo_agent.cli_runtime.launch", self.launcher)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(antigravity_signin._revoked.clear)
        antigravity_signin.sign_in({"connection_id": self.identity, "auth_directory": self.directory}, self.directory)
        self.launcher.agents.clear()
        self.context = Context(self.directory, self.identity)
        self.provider = AntigravityProvider(self.context, self.context.settings)
        self.addCleanup(self.provider.close)

    def session_agent(self):
        home = str(homes.home(self.directory, self.identity))
        return [agent for agent in self.launcher.agents if agent.home == home][-1]

    def connected(self):
        session = self.provider.connect()
        return session, self.session_agent(), ClaudeRequest(self.context)

    def test_connect_pins_carbon_and_the_default_mode_and_checks_isolation_beside_it(self):
        session, agent, _ = self.connected()
        options = {o["id"]: o["currentValue"] for o in agent.sessions[session]["options"]}
        self.assertEqual((options["model"], options["mode"]), ("gemini-4-carbon", "default"))
        (descriptor,) = agent.sessions[session]["mcp"]
        self.assertEqual(descriptor["type"], "http")
        self.assertEqual(descriptor["name"], "angelo")   # Angelo's one server (antigravity_cli.SERVER).
        probes = [a for a in self.launcher.agents if a is not agent]
        self.assertEqual(len(probes), 2)   # Before and after the session started, each in a home nobody used.
        self.assertTrue(all(p.home != agent.home and p.terminated for p in probes))
        self.assertIn(("native_session", {"id": session, "model": "gemini-4-carbon"}), self.context.events)
        self.assertEqual(self.provider.connect(), session)   # Warm: the same process, the admission checks again.
        self.assertEqual(len(self.launcher.agents), 3)

    def test_a_shared_store_found_beside_the_launch_refuses_and_drops_the_sign_in(self):
        self.credentials.shared = True
        self.credentials.signed.add("*")
        with self.assertRaises(RpcError) as raised:
            self.provider.connect()
        self.assertEqual(raised.exception.i18n[0], gemini.ISOLATION)
        self.assertFalse(antigravity_signin.signed_in_here(self.directory, self.identity))

    def test_a_turn_returns_the_reply_and_the_first_prompt_carries_the_instructions(self):
        session, agent, owner = self.connected()
        turn = self.provider._turn(session, "Make a cube", owner=owner)
        self.assertEqual(turn.result, {"result": "Done."})
        prompts = [m for m in agent.received if m.get("method") == "session/prompt"]
        self.assertIn("BASE INSTRUCTIONS", prompts[0]["params"]["prompt"][0]["text"])
        self.assertEqual(prompts[0]["params"]["prompt"][-1], {"type": "text", "text": "Make a cube"})
        self.provider._turn(session, "Again", owner=owner)
        prompts = [m for m in agent.received if m.get("method") == "session/prompt"]
        self.assertEqual(prompts[1]["params"]["prompt"], [{"type": "text", "text": "Again"}])

    def test_the_first_prompt_names_angelos_tools_by_their_prefix_never_a_server_name(self):
        """The model is never told a server name (how the CLI qualifies a tool may change): it is told the prefix
        every one of Angelo's listed tools carries."""
        from angelo_agent.claude_direct_schema import tool_list
        session, agent, owner = self.connected()
        self.provider._turn(session, "Make a cube", owner=owner)
        text = [m for m in agent.received if m.get("method") == "session/prompt"][0]["params"]["prompt"][0]["text"]
        self.assertNotIn('"angelo"', text)
        self.assertNotIn("mcp_angelo", text)
        self.assertIn("angelo_<action>", text)
        self.assertTrue(all(tool["name"].startswith("angelo_") for tool in tool_list()))

    def test_geminis_full_instructions_name_no_mcp_server_form(self):
        """r38b: the instructions Gemini reads whole (no chat-supplied base) carry Claude's direct-tools text with this
        runtime's own sentence on how the tools reach it, never Claude Code's ``mcp__angelo__`` form or any other
        server-qualified name; Claude's own text is unchanged."""
        import re
        from angelo_agent import antigravity_turns, claude_direct_text
        for allowed in (None, ["angelo_inspect_scene"]):
            with self.subTest(allowed=allowed):
                context = SimpleNamespace(base_instructions=None, allowed_tools=allowed, instructions="",
                                          state={"messages": []}, settings={}, models=[])
                text = antigravity_turns.instructions(context)
                self.assertIsNone(re.search(r"mcp__?[A-Za-z]", text), re.findall(r".{40}mcp_.{40}", text))
                self.assertIn(antigravity_turns.REACH, text)
        self.assertIn(claude_direct_text.CLAUDE_REACH, claude_direct_text.for_tools(None))

    def test_a_changed_effort_is_applied_and_verified_before_the_next_prompt(self):
        session, agent, owner = self.connected()
        before = {o["id"]: o["currentValue"] for o in agent.sessions[session]["options"]}["thinking"]
        other = "low" if before != "low" else "medium"
        self.context.turn_options = clean_options({"effort": other})
        self.provider._turn(session, "Go", owner=owner)
        self.assertEqual({o["id"]: o["currentValue"] for o in agent.sessions[session]["options"]}["thinking"], other)

    def test_only_angelos_own_tool_is_allowed_through_a_permission_request(self):
        session, agent, owner = self.connected()
        own = "mcp_%s_angelo_inspect_scene" % agent.sessions[session]["mcp"][0]["name"]
        asked = {}

        def turn(agent, session, params, reply):
            options = [{"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}]
            for title, name, on in (("Run " + own, own, session), ("Run rm -rf build", None, session),
                                    ("Another session's", own, "sess-other")):
                tool_call = {"toolCallId": "id-" + title, "title": title, "kind": "other" if name else "execute"}
                tool_call.update({"name": name} if name else {})
                asked[title] = agent.ask("session/request_permission", {"sessionId": on, "options": options,
                                                                        "toolCall": tool_call})
            host_waits.until(lambda: len(agent.client_answers) >= 3, what="the client's three answers")
            reply({"stopReason": "end_turn"})
        agent.turn = turn
        self.provider._turn(session, "Go", owner=owner)
        picked = {title: agent.client_answers[i]["result"]["outcome"].get("optionId") for title, i in asked.items()}
        self.assertEqual(picked, {"Run " + own: "yes", "Run rm -rf build": "no", "Another session's": "no"})
        outside = agent.ask("session/request_permission", {   # Outside any turn: the same own tool, refused.
            "sessionId": session, "options": [{"optionId": "yes", "kind": "allow_once"},
                                              {"optionId": "no", "kind": "reject_once"}],
            "toolCall": {"toolCallId": "later", "kind": "other", "name": own}})
        host_waits.until(lambda: outside in agent.client_answers, what="the answer outside the turn")
        self.assertEqual(agent.client_answers[outside]["result"]["outcome"].get("optionId"), "no")

    def test_angelo_starts_the_cli_with_no_other_mcp_server_configured(self):
        """A regression test of what Angelo writes, not an isolation proof (stated limit, ai_providers.rst Known limits:
        a machine-wide CLI configuration or a mid-session write could still add a server). The server's name is the
        fixed "angelo" (coordinator ruling, 2026-12-02), so a foreign "angelo_angelo" server offering "inspect_scene"
        would flatten to Angelo's own ``mcp_angelo_angelo_inspect_scene``. Angelo's session names its server alone, the
        home's .gemini holds only Angelo's settings (no MCP configuration), and the workspace starts new and empty."""
        session, agent, _owner = self.connected()
        self.assertEqual([m["name"] for m in agent.sessions[session]["mcp"]], ["angelo"])
        self.assertEqual(agent.gemini_files_at_start, ["antigravity-cli/settings.json"])
        self.assertEqual(agent.cwd_at_start, [])
        self.assertEqual(sorted(agent.settings_at_start), sorted(cli.settings([])))   # Only Angelo's own keys.

    def test_each_launch_has_its_own_fresh_workspace_and_the_settings_trust_only_live_launches(self):
        settings_file = Path(homes.home(self.directory, self.identity)) / ".gemini" / "antigravity-cli" / "settings.json"
        def read():   # The CLI's settings as a reader sees them; mid-replace (Windows: a sharing refusal), not yet.
            try:
                return __import__("json").loads(settings_file.read_text("utf-8"))
            except (OSError, ValueError):
                return {"permissions": {"allow": None}, "trustedWorkspaces": None}
        workspaces = []
        for _ in range(2):
            session, agent, _owner = self.connected()
            workspace = Path(agent.cwd)
            workspaces.append(workspace)
            self.assertEqual(workspace.parent.name, "workspaces")
            self.assertEqual(agent.cwd_at_start, [])   # New and empty when the CLI started in it.
            for seen in (agent.settings_at_start, read()):   # At its start and while it runs: this launch only.
                self.assertEqual(seen["permissions"]["allow"], ["mcp(angelo/*)"])
                self.assertEqual(seen["trustedWorkspaces"], [str(workspace)])
            status = antigravity_signin.status(self.context.settings, self.directory)   # Same home, overlapping.
            self.assertEqual(status, (gemini.CONNECTED, False))
            probe = self.launcher.agents[-2]   # status's own launch in this home (the last is the isolation probe).
            self.assertEqual(probe.home, agent.home)
            self.assertEqual(sorted(probe.settings_at_start["trustedWorkspaces"]), sorted([str(workspace), probe.cwd]))
            host_waits.until(lambda: read()["trustedWorkspaces"] == [str(workspace)],
                             what="the status launch's workspace gone, the session's kept")
            self.provider.close()
            host_waits.until(lambda: read()["permissions"]["allow"] == [] and read()["trustedWorkspaces"] == [],
                             what="the ended launch's rules gone")
            self.assertFalse(workspace.exists())
            self.provider = AntigravityProvider(self.context, self.context.settings)
            self.addCleanup(self.provider.close)
        self.assertNotEqual(workspaces[0], workspaces[1])

    def test_a_native_tool_that_runs_stops_the_turn_and_ends_the_process(self):
        session, agent, owner = self.connected()

        def turn(agent, session, params, reply):
            agent.notify(session, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "Run ls",
                                   "kind": "execute", "status": "completed"})
        agent.turn = turn
        with self.assertRaises(RpcError) as raised:
            self.provider._turn(session, "Go", owner=owner)
        self.assertEqual(raised.exception.i18n[0], gemini.NATIVE_TOOL_RAN)
        self.assertTrue(wait_for(lambda: agent.terminated))   # Ended off the reader's thread (antigravity_rpc).

    def test_stop_cancels_a_running_turn_and_a_stop_before_the_prompt_keeps_it_unsent(self):
        session, agent, owner = self.connected()

        def turn(agent, session, params, reply):
            host_waits.until(lambda: agent.cancels, what="Stop's session/cancel")
            reply({"stopReason": "cancelled"})
        agent.turn = turn
        threading.Timer(0.2, self.provider.stop_request, args=(None,)).start()
        self.assertIsNone(self.provider._turn(session, "Go", owner=owner))
        self.assertEqual(agent.cancels, [session])
        sent = len([m for m in agent.received if m.get("method") == "session/prompt"])
        self.context.cancelled = True   # Stopped before the next prompt was queued: nothing is sent.
        self.assertIsNone(self.provider._turn(session, "Again", owner=owner))
        self.assertEqual(len([m for m in agent.received if m.get("method") == "session/prompt"]), sent)

    def test_refusal_limits_malformed_answers_and_disconnects_fail_with_their_reasons(self):
        cases = (({"stopReason": "refusal"}, gemini.REFUSAL, RpcError),
                 ({"stopReason": "max_turn_requests"}, gemini.LIMIT, RpcError),
                 ({"stopReason": "finished"}, gemini.MALFORMED, RpcError),
                 ({"stopReason": ["end_turn"]}, gemini.MALFORMED, RpcError),
                 (None, gemini.DISCONNECTED, TransportClosed))
        for answer, reason, error_type in cases:
            with self.subTest(answer=answer):
                self.provider.close()
                session, agent, owner = self.connected()
                agent.turn = (lambda a, s, p, reply, answer=answer: reply(answer) if answer is not None else a._end())
                with self.assertRaises(error_type) as raised:
                    self.provider._turn(session, "Go", owner=owner)
                self.assertEqual(raised.exception.i18n[0], reason)

    def test_a_saved_session_the_cli_cannot_load_is_a_lost_context(self):
        self.context.state["native_id"] = "sess-from-an-earlier-process"
        with self.assertRaises(ContextLost):
            self.provider.connect()
        self.context.state["native_id"] = None
        session = self.provider.connect()   # The controller's retry: a new session on the same process.
        self.assertIn(session, self.session_agent().sessions)

    def test_refusals_before_anything_starts(self):
        cases = ((lambda: antigravity_signin.antigravity_home.forget_mark(self.directory, self.identity),
                  gemini.SIGN_IN),
                 (lambda: setattr(self.context, "_persons_send", False), gemini.PERSON_ONLY),
                 (lambda: setattr(self.context, "_persons_send", None), gemini.PERSON_ONLY))
        for change, reason in cases:
            with self.subTest(reason=reason):
                change()
                with self.assertRaises(RpcError) as raised:
                    self.provider.connect()
                self.assertEqual((raised.exception.i18n[0], raised.exception.message_not_sent), (reason, True))
        self.context._persons_send = True
        with patch.object(gemini, "_live_team", return_value=AccountView(status=SIGNED_IN)), \
                self.assertRaises(RpcError) as raised:
            self.provider.connect()
        self.assertEqual(raised.exception.i18n[0], gemini.INDIVIDUAL_ONLY)
        for worker in ({"remote_executor": object()}, {"hosted_in_worker": True}):
            with self.subTest(worker=worker), self.assertRaisesRegex(RpcError, "worker chat"):
                for name, value in worker.items():
                    setattr(self.context, name, value)
                try:
                    self.provider.connect()
                finally:
                    for name in worker:
                        delattr(self.context, name)
        with patch.object(cli_runtime, "relay", object()), self.assertRaisesRegex(RpcError, "worker chat"):
            self.provider.connect()
        self.assertEqual(self.launcher.agents, [])

    def test_a_team_sign_in_or_policy_ends_running_sessions(self):
        session, agent, owner = self.connected()
        self.assertEqual(antigravity_provider.end_ineligible(), 0)   # Still eligible: nothing ends.
        with patch.object(gemini, "_live_team", return_value=AccountView(status=SIGNED_IN, seat=True)):
            self.assertGreaterEqual(antigravity_provider.end_ineligible(), 1)
        self.assertTrue(wait_for(lambda: agent.terminated))
        self.assertFalse(self.provider.has_warm_runtime())

    def test_with_no_process_running_ending_reads_nothing(self):
        # A provider that never started, or was closed, has nothing to end: the check never reads eligibility (the
        # update feed and the policy), whatever other connection's check called it.
        self.assertFalse(self.provider.running())
        with patch.object(gemini, "eligibility", side_effect=AssertionError("read")) as eligibility:
            self.assertEqual(antigravity_provider.end_ineligible(), 0)
        session, agent, owner = self.connected()
        self.assertTrue(self.provider.running())
        self.provider.close()
        self.assertFalse(self.provider.running())
        with patch.object(gemini, "eligibility", side_effect=AssertionError("read")) as eligibility:
            self.assertEqual(antigravity_provider.end_ineligible(), 0)
        eligibility.assert_not_called()

    def test_tool_calls_run_only_inside_their_own_turn_and_once(self):
        session, agent, owner = self.connected()
        self.assertTrue(self.provider._tool_call(1, "angelo_inspect_scene", {}, None)["isError"])   # No turn.
        stale = object()
        self.assertTrue(self.provider._tool_call(2, "angelo_inspect_scene", {}, stale)["isError"])  # Another turn.
        self.assertTrue(self.provider._tool_call(2, "angelo_inspect_scene", {}, stale)["isError"])  # Again.
        self.assertNotIn(2, self.provider._seen_calls)   # A refused call never claims its id for a real one.

    def test_an_agents_call_dispatches_only_while_its_own_turn_lives(self):
        session, agent, owner = self.connected()
        turn = self.provider._turn(session, "Go", owner=owner)
        self.assertFalse(turn.delivery.current())   # Ended with its turn: queued work of it never starts.
        self.context.request_tool = Mock(side_effect=AssertionError("dispatched after its turn"))
        antigravity_provider._calling.turn = turn
        try:
            answer = self.provider._native_call("angelo_inspect_scene", {}, owner=owner)
        finally:
            antigravity_provider._calling.turn = None
        self.assertIn("no longer owns", answer["error"])
        live = []

        def during(agent, session, params, reply):
            live.append(self.provider._active.delivery.current())
            agent._end()   # The process ends under the turn: its delivery owner closes with it.
        agent.turn = during
        with self.assertRaises(TransportClosed):
            self.provider._turn(session, "Go", owner=owner)
        self.assertEqual(live, [True])

    def test_a_thinking_level_carbon_lacks_refuses_the_message_and_keeps_the_session(self):
        self.launcher.options["models"] = carbon_options(thinking=("medium", "high"))
        self.context.turn_options = clean_options({"effort": "medium"})
        session, agent, owner = self.connected()
        self.context.turn_options = clean_options({"effort": "low"})
        with self.assertRaises(RpcError) as raised:
            self.provider._turn(session, "Go", owner=owner)
        self.assertEqual((raised.exception.i18n[0], raised.exception.message_not_sent),
                         (gemini.EFFORT_UNAVAILABLE, True))
        self.assertTrue(self.provider.has_warm_runtime())
        self.assertEqual([m for m in agent.received if m.get("method") == "session/prompt"], [])

    def test_astra01_neon_selection_priority_warm_reconciliation_and_refusal_text(self):
        # 1. Priority order: turn_options > state["options"] > context.model / state["model"] > carbon fallback.
        self.context.state["options"] = {"model": "gemini-4-neon"}
        self.assertEqual(self.provider._request_model(self.context), "gemini-4-neon")
        self.context.turn_options = {"model": "gemini-4-carbon"}
        self.assertEqual(self.provider._request_model(self.context), "gemini-4-carbon")
        self.context.turn_options = {"model": "gemini-4-neon"}
        self.assertEqual(self.provider._request_model(self.context), "gemini-4-neon")

        # 2. Cold connect honours selected gemini-4-neon.
        session, agent, owner = self.connected()
        options = {o["id"]: o["currentValue"] for o in agent.sessions[session]["options"]}
        self.assertEqual(options["model"], "gemini-4-neon")
        self.assertIn(("native_session", {"id": session, "model": "gemini-4-neon"}), self.context.events)

        # 3. Warm session reconciles model switch (Neon -> Carbon via connect, Carbon -> Neon via _turn).
        launches_before = len(self.launcher.agents)
        self.context.turn_options = {"model": "gemini-4-carbon"}
        self.assertEqual(self.provider.connect(), session)
        self.assertEqual(len(self.launcher.agents), launches_before)
        self.assertEqual({o["id"]: o["currentValue"] for o in agent.sessions[session]["options"]}["model"],
                         "gemini-4-carbon")
        self.context.turn_options = {"model": "gemini-4-neon"}
        self.provider._turn(session, "Go", owner=owner)
        self.assertEqual({o["id"]: o["currentValue"] for o in agent.sessions[session]["options"]}["model"],
                         "gemini-4-neon")

        # 4. Missing non-Carbon model names the actual requested model ID, not Carbon.
        self.provider.close()
        self.launcher.options["models"] = carbon_options(models=("gemini-4-carbon",))
        self.context.turn_options = {"model": "gemini-4-neon"}
        with self.assertRaises(RpcError) as raised:
            self.provider.connect()
        self.assertIn("gemini-4-neon", str(raised.exception))
        self.assertNotIn("Carbon", str(raised.exception))


def wait_for(predicate):
    """``predicate()`` once true: waits on the work itself, capped only against a hang (``host_waits.until``)."""
    return host_waits.until(predicate)


def setUpModule():   # This computer's own policy sources are never these tests' (antigravity_fixtures).
    global _restore_policy_sources
    from antigravity_fixtures import isolate_policy_sources
    _restore_policy_sources = isolate_policy_sources()


def tearDownModule():
    _restore_policy_sources()


if __name__ == "__main__":
    unittest.main()
