# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Gemini subscription against the Antigravity CLI's own ``initialize`` replies (2.2.0 live proof, 2026-12-01).

agy 1.5.21 sends no ``mcpCapabilities`` (and a snake_case copy of several fields), so a handshake that required the
advertisement refused every connection before the sign-in. Angelo now proves HTTP tools by behaviour: a server that
says nothing is accepted, and its session must connect to Angelo's tool server (MCP ``initialize``, admitted with the
session's token) within ``TOOLS_SECONDS`` of the session's answer, else the request fails with nothing sent
(``NO_TOOLS``). A server that says ``http`` is false is refused (``NO_HTTP_TOOLS``); spellings that disagree are
refused (``PROTOCOL``). ``CAPTURED_1_5_21`` is agy 1.5.21's reply, captured in a throwaway home with no sign-in (no
account data in it); ``DOCUMENTED`` is the shape the earlier gates ran with (ACP's documented ``mcpCapabilities``)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import copy
import threading
from types import SimpleNamespace
import json
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
import host_waits  # noqa: E402
import machine_clock  # noqa: E402
from antigravity_fixtures import Accounts, Context  # noqa: E402
from fake_acp_agent import Credentials, FakeAgent  # noqa: E402
from angelo_agent import antigravity_home as homes  # noqa: E402
from angelo_agent import antigravity_session as session  # noqa: E402
from angelo_agent import gemini_subscription as gemini  # noqa: E402
from angelo_agent.antigravity_mcp import ToolServer  # noqa: E402
from angelo_agent.antigravity_provider import AntigravityProvider  # noqa: E402
from angelo_agent.antigravity_rpc import AcpConnection  # noqa: E402
from angelo_agent.protocol import RpcError  # noqa: E402

CAPTURED_1_5_21 = json.loads('''{"protocolVersion":1,"agentCapabilities":{"loadSession":true,"load_session":true,
"promptCapabilities":{"image":true,"audio":false,"embeddedContext":true},"sessionCapabilities":{"resume":{},"close":{},
"load":{},"list":{},"additionalDirectories":{}},"session_capabilities":{"resume":{},"close":{},"load":{},"list":{},
"additionalDirectories":{}},"auth":{"logout":{}},"_meta":{"antigravity":{"tier":true,"systemPrompt":{"append":true}}}},
"agentInfo":{"name":"Antigravity ACP Server","version":"1.5.21"},"authMethods":[{"id":"oauth-personal",
"name":"Log in with Google","description":"Log in with your Google account"},{"id":"oauth-business",
"name":"Log in with Gemini Enterprise","description":"Log in with your Gemini Enterprise account"},
{"id":"gemini-api-key","name":"Gemini API key","description":"Use an API key with Gemini Developer API"},
{"id":"agent-platform","name":"Gemini Enterprise Agent Platform",
"description":"Use Gemini Enterprise Agent Platform (formerly Vertex AI) with Application Default Credentials"}]}''')
DOCUMENTED = {"protocolVersion": 1,
              "agentCapabilities": {"loadSession": True, "promptCapabilities": {"image": True},
                                    "mcpCapabilities": {"http": True}, "auth": {"logout": {}}},
              "authMethods": [{"id": "oauth-personal", "name": "Log in with Google"},
                              {"id": "oauth-business", "name": "Log in with Gemini Enterprise"},
                              {"id": "gemini-api-key", "name": "Gemini API key"}]}
REPLIES = {"agy 1.5.21 (captured)": CAPTURED_1_5_21, "documented (earlier gates)": DOCUMENTED}


def setUpModule():
    global _restore_policy_sources
    from antigravity_fixtures import isolate_policy_sources
    _restore_policy_sources = isolate_policy_sources()


def tearDownModule():
    _restore_policy_sources()


def handshake(reply):
    connection = AcpConnection(FakeAgent(Credentials(), {"HOME": "/h"}, initialize_result=copy.deepcopy(reply))).start()
    try:
        return session.initialize(connection)
    finally:
        connection.close()


def with_capabilities(reply, **fields):
    reply = copy.deepcopy(reply)
    reply["agentCapabilities"].update(fields)
    return reply


class Handshake(unittest.TestCase):
    def test_each_cli_reply_is_accepted(self):
        for name, reply in REPLIES.items():
            with self.subTest(name):
                self.assertEqual(handshake(reply), reply)

    def test_a_server_that_says_it_cant_take_http_tools_is_refused(self):
        silent = copy.deepcopy(CAPTURED_1_5_21)
        cases = {"camelCase": with_capabilities(silent, mcpCapabilities={"http": False, "sse": True}),
                 "snake_case": with_capabilities(silent, mcp_capabilities={"http": False}),
                 "not a yes": with_capabilities(silent, mcpCapabilities={"http": "true"}),
                 "snake_case capabilities": dict({k: v for k, v in silent.items() if k != "agentCapabilities"},
                                                 agent_capabilities={"mcp_capabilities": {"http": False}})}
        for name, reply in cases.items():
            with self.subTest(name), self.assertRaises(session.Refused) as raised:
                handshake(reply)
            self.assertEqual(raised.exception.reason, gemini.NO_HTTP_TOOLS)

    def test_spellings_that_disagree_are_refused_never_guessed(self):
        reply = with_capabilities(DOCUMENTED, mcp_capabilities={"http": False})
        with self.assertRaises(session.Refused) as raised:
            handshake(reply)
        self.assertEqual(raised.exception.reason, gemini.PROTOCOL)
        with self.assertRaises(session.Refused):
            session.field({"loadSession": True, "load_session": False}, "loadSession")
        self.assertIs(session.field({"load_session": True}, "loadSession"), True)
        self.assertIs(session.field(CAPTURED_1_5_21["agentCapabilities"], "loadSession"), True)
        for camel, snake in ((True, 1), ({"http": True}, {"http": 1}), (0, False), ([1], [True])):   # As JSON.
            with self.subTest(camel=camel, snake=snake), self.assertRaises(session.Refused):
                session.field({"mcpCapabilities": camel, "mcp_capabilities": snake}, "mcpCapabilities")
        self.assertEqual(session.field({"mcpCapabilities": {"http": True}, "mcp_capabilities": {"http": True}},
                                       "mcpCapabilities"), {"http": True})

    def test_no_refusal_tells_the_person_to_update_the_cli(self):
        for text in gemini.MESSAGES:
            self.assertNotIn("agy update", text)

    def test_only_a_client_with_the_sessions_token_counts_as_connected(self):
        server = ToolServer("angelo", tools=lambda: [], calls=lambda *args: None).start()
        self.addCleanup(server.close)
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).encode("utf-8")
        url = server.descriptor()["url"]
        stranger = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(stranger, timeout=10)
        self.assertEqual(refused.exception.code, 403)
        self.assertFalse(server.connected.is_set())
        own = urllib.request.Request(url, data=body, method="POST", headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + server.token})
        with urllib.request.urlopen(own, timeout=10) as answer:
            self.assertEqual(answer.status, 200)
        host_waits.until(server.connected.is_set, what="the proof, recorded once the answer was written")

    def test_only_a_well_formed_initialize_is_the_proof(self):
        for identity, params in ((None, {}), ({"x": 1}, {}), (True, {}), (1, "not an object"), ("a", [])):
            with self.subTest(identity=identity, params=params):
                server = ToolServer("angelo", tools=lambda: [], calls=lambda *args: None).start()
                self.addCleanup(server.close)
                message = {"jsonrpc": "2.0", "id": identity, "method": "initialize", "params": params}
                own = urllib.request.Request(server.descriptor()["url"], data=json.dumps(message).encode("utf-8"),
                                             method="POST", headers={"Content-Type": "application/json",
                                                                     "Authorization": "Bearer " + server.token})
                try:
                    urllib.request.urlopen(own, timeout=10).close()
                except urllib.error.HTTPError:
                    pass
                self.assertFalse(server.connected.is_set())


class Launch(Accounts):
    """The sign-in and a chat's launch through the real provider against each reply."""

    def setUp(self):
        super().setUp()
        self.waiting = threading.Event()   # Set once a launch waits for its session's tool connection.
        real = AntigravityProvider._require_tools

        def require_tools(provider, *args, **kwargs):
            self.waiting.set()
            return real(provider, *args, **kwargs)
        patcher = patch.object(AntigravityProvider, "_require_tools", require_tools)
        patcher.start()
        self.addCleanup(patcher.stop)

    def provider(self, reply, tools_connect="before"):
        self.launcher.options.update(initialize_result=copy.deepcopy(reply), tools_connect=tools_connect,
                                     tools_gate=threading.Event() if tools_connect == "after" else None)
        self.assertEqual(self.sign_in(), (gemini.CONNECTED, True))   # The sign-in's handshake passed too.
        self.assertEqual(self.credentials.authenticated, ["oauth-personal"])   # The browser sign-in was asked for.
        self.launcher.agents.clear()
        context = Context(self.directory, self.identity)
        provider = AntigravityProvider(context, context.settings)
        self.addCleanup(provider.close)
        return provider

    def session_agent(self):
        home = str(homes.home(self.directory, self.identity))
        return [agent for agent in self.launcher.agents if agent.home == home][-1]

    def test_each_reply_signs_in_and_its_session_reaches_angelos_tools(self):
        for name, reply in REPLIES.items():
            for connect in ("before", "after"):   # Before its answer to session/new, or just after it.
                with self.subTest(name, connect=connect):
                    self.credentials.authenticated.clear()
                    self.credentials.signed.clear()
                    provider = self.provider(reply, connect)
                    self.waiting.clear()
                    threading.Thread(target=self.gate_after_wait, daemon=True).start()
                    provider.connect()
                    agent = self.session_agent()
                    self.assertIn(("initialize", 200), agent.tools_seen)
                    host_waits.until(lambda: ("tools/list", 200) in agent.tools_seen, what="the CLI's tools/list")
                    provider.close()

    def gate_after_wait(self):
        """An "after" CLI connects only once the launch waits for it, so the test proves the wait, not a race."""
        host_waits.until(self.waiting.is_set, what="the launch's wait")
        gate = self.launcher.options.get("tools_gate")
        if gate is not None:
            gate.set()

    def refused(self, provider, reason, seconds=0.5):
        with patch.object(session, "TOOLS_SECONDS", seconds), self.assertRaises(RpcError) as raised:
            provider.connect()
        self.assertEqual(raised.exception.i18n[0], reason)
        self.assertTrue(getattr(raised.exception, "message_not_sent", False))
        agent = self.session_agent()
        host_waits.until(lambda: agent.terminated, what="the refused process's end")
        self.assertFalse(provider.running())
        self.assertEqual([m for m in agent.received if m.get("method") == "session/prompt"], [])
        return agent

    def test_a_session_that_never_reaches_angelos_tools_is_refused_with_nothing_sent(self):
        for name, reply in REPLIES.items():   # Silent, and advertising http: true; neither is taken on its word.
            with self.subTest(name):
                self.credentials.authenticated.clear()
                self.credentials.signed.clear()
                agent = self.refused(self.provider(reply, "never"), gemini.NO_TOOLS)
                self.assertEqual(agent.tools_seen, [])

    def test_a_reopened_session_that_never_reaches_the_tools_is_refused(self):
        provider = self.provider(CAPTURED_1_5_21, "never")
        provider.controller.state["native_id"] = "sess-earlier"
        real = FakeAgent._on_session_load

        def load(agent, identity, params):   # A cold reopen of a session this home has: the CLI knows it.
            agent.sessions.setdefault(params.get("sessionId"), {"mcp": None, "options": copy.deepcopy(agent.options)})
            return real(agent, identity, params)
        with patch.object(FakeAgent, "_on_session_load", load):
            self.refused(provider, gemini.NO_TOOLS)

    def test_a_failed_reopens_proof_never_counts_for_the_new_session(self):
        from angelo_agent.codex_connect import ContextLost
        provider = self.provider(CAPTURED_1_5_21, "never")
        provider.controller.state["native_id"] = "sess-gone"

        def load(agent, identity, params):   # Connects to the tools it was given, then can't reopen the session.
            agent._connect_tools(params.get("mcpServers"))
            agent._error(identity, -32602, "Unknown session")
        with patch.object(FakeAgent, "_on_session_load", load), self.assertRaises(ContextLost):
            provider.connect()
        first = self.session_agent()
        self.assertIn(("initialize", 200), first.tools_seen)
        provider.controller.state["native_id"] = None   # The controller's retry: a new session on the same process.
        self.refused(provider, gemini.NO_TOOLS)

    def test_a_launch_ended_by_a_policy_during_the_wait_says_the_policy(self):
        provider = self.provider(CAPTURED_1_5_21, "never")
        deployed, real = threading.Event(), gemini.eligibility

        def eligibility(*args, **kwargs):
            return gemini.MACHINE_POLICY if deployed.is_set() else real(*args, **kwargs)

        def deploy():   # The policy poll (antigravity_provider.end_ineligible) once the launch waits on the tools.
            host_waits.until(self.waiting.is_set, what="the launch's wait for its tools")
            deployed.set()
            provider.close()
        with patch.object(gemini, "eligibility", eligibility):
            threading.Thread(target=deploy, daemon=True).start()
            started = machine_clock.start(self)
            self.refused(provider, gemini.MACHINE_POLICY, seconds=30)
        started.assert_within(20)   # Ended at the close, not at the deadline.

    def test_a_close_between_choosing_the_server_and_asking_says_the_policy(self):
        provider = self.provider(CAPTURED_1_5_21, "before")
        deployed, real_eligibility, real_tools = threading.Event(), gemini.eligibility, AntigravityProvider._session_tools

        def eligibility(*args, **kwargs):
            return gemini.MACHINE_POLICY if deployed.is_set() else real_eligibility(*args, **kwargs)

        def session_tools(provider, *args, **kwargs):   # The policy poll lands right after this attempt's server.
            tools = real_tools(provider, *args, **kwargs)
            deployed.set()
            provider.close()
            return tools
        with patch.object(gemini, "eligibility", eligibility), \
                patch.object(AntigravityProvider, "_session_tools", session_tools):
            self.refused(provider, gemini.MACHINE_POLICY)

    def ask_in_turn(self, provider, tool, before_ask=None):
        """One turn whose agent asks permission for Angelo's ``tool`` in the CLI 1.5.21 shape: Angelo's chosen option.
        ``before_ask(provider)`` runs in the turn just before the request (a test's change of state)."""
        from angelo_agent.claude_transport import ClaudeRequest
        session = provider.connect()
        agent, asked = self.session_agent(), {}

        def turn(agent, session_id, params, reply):
            if before_ask is not None:
                before_ask(provider)
            flat = "mcp_%s_%s" % (agent.sessions[session_id]["mcp"][0]["name"], tool)   # This launch's own server.
            asked["id"] = agent.ask("session/request_permission", {
                "sessionId": session_id, "options": [{"optionId": "yes", "kind": "allow_once"},
                                                     {"optionId": "no", "kind": "reject_once"}],
                "toolCall": {"toolCallId": "call_1", "kind": "other", "status": "pending",
                             "title": "Run " + flat, "name": flat}})
            host_waits.until(lambda: asked["id"] in agent.client_answers, what="Angelo's answer")
            reply({"stopReason": "end_turn"})
        agent.turn = turn
        provider._turn(session, "Go", owner=ClaudeRequest(provider.controller))
        return agent.client_answers[asked["id"]]["result"]["outcome"].get("optionId")

    def test_only_a_tool_this_sessions_server_listed_and_the_request_allows_is_allowed(self):
        from angelo_agent.claude_direct_schema import tool_list
        first, second = [tool["name"] for tool in tool_list()][:2]
        self.assertEqual(self.ask_in_turn(self.provider(CAPTURED_1_5_21), first), "yes")   # Listed and allowed.
        cases = {"allowed now, never listed": ([first], None, second),   # Listed under one set, then widened.
                 "listed, not allowed now": (None, [second], first),
                 "never listed at all": (None, None, first)}
        for name, (at_launch, later, tool) in cases.items():
            with self.subTest(name):
                self.credentials.authenticated.clear()
                self.credentials.signed.clear()
                provider = self.provider(CAPTURED_1_5_21, "initialize" if name == "never listed at all" else "before")
                provider.controller.allowed_tools = at_launch
                provider.connect()
                provider.controller.allowed_tools = later
                self.assertEqual(self.ask_in_turn(provider, tool), "no")
                provider.close()

    def test_a_grant_needs_the_prompt_written_and_its_request_still_current(self):
        cases = {"the request no longer current (the controller's Stop)":
                 lambda provider: setattr(provider, "_current", lambda owner, connection=None: False),
                 "the prompt's write not begun":
                 lambda provider: setattr(provider._active, "ticket", SimpleNamespace(waiter=SimpleNamespace(written=False)))}
        for name, change in cases.items():
            with self.subTest(name):
                self.credentials.authenticated.clear()
                self.credentials.signed.clear()
                provider = self.provider(CAPTURED_1_5_21)
                self.assertEqual(self.ask_in_turn(provider, "angelo_inspect_scene", change), "no")
                provider.close()

    def test_the_roster_is_read_where_no_list_answer_is_being_written(self):
        provider = self.provider(CAPTURED_1_5_21)
        holding, contended = threading.Event(), threading.Event()

        class Publishing:   # The server's publishing lock, telling when another thread waits for it.
            def __init__(self):
                self.lock = threading.Lock()

            def __enter__(self):
                if self.lock.locked():
                    contended.set()
                self.lock.acquire()

            def __exit__(self, *exc):
                self.lock.release()

        def replace_list(provider):   # A narrower tools/list answer is being written as the request arrives.
            tools = provider._tools
            tools.publishing = Publishing()

            def write():
                with tools.publishing:
                    holding.set()
                    host_waits.until(contended.is_set, what="the permission's read of the roster")
                    tools.served = frozenset()
            threading.Thread(target=write, daemon=True).start()
            host_waits.until(holding.is_set, what="the list write")
        self.assertEqual(self.ask_in_turn(provider, "angelo_inspect_scene", replace_list), "no")

    def test_a_revocation_that_ended_a_cold_launchs_probe_keeps_the_sign_in(self):
        """r35 #12: the poll ends every probe (end_all) without closing a provider that hasn't started, and
        eligibility returns before the probe's failure is judged: the sign-in stays."""
        from angelo_agent import antigravity_signin
        provider = self.provider(CAPTURED_1_5_21, "before")

        def isolated(*args, **kwargs):
            antigravity_signin.end_all()   # The revocation ended the probe; eligible again by the time it unwinds.
            raise RuntimeError("the probe's process was ended")
        with patch.object(antigravity_signin, "isolated", isolated), self.assertRaises(Exception) as raised:
            provider.connect()
        self.assertNotEqual((getattr(raised.exception, "i18n", None) or [None])[0], gemini.ISOLATION)
        self.assertTrue(antigravity_signin.signed_in_here(self.directory, self.identity))

    def test_a_revocation_that_ended_the_probe_keeps_the_sign_in_even_if_lifted_since(self):
        from angelo_agent import antigravity_signin
        provider = self.provider(CAPTURED_1_5_21, "before")

        def isolated(*args, **kwargs):   # The poll closed this launch while its probe ran; eligible again now.
            provider.close()
            raise RuntimeError("the probe's process was ended")
        with patch.object(antigravity_signin, "isolated", isolated), self.assertRaises(Exception) as raised:
            provider.connect()
        self.assertNotEqual((getattr(raised.exception, "i18n", None) or [None])[0], gemini.ISOLATION)
        self.assertTrue(antigravity_signin.signed_in_here(self.directory, self.identity))

    def post_tool_call(self, provider, tool="angelo_inspect_scene"):
        """An authenticated MCP tools/call on the session's own server, as the CLI makes it: the parsed answer."""
        tools = provider._tools
        body = json.dumps({"jsonrpc": "2.0", "id": 41, "method": "tools/call",
                           "params": {"name": tool, "arguments": {}}}).encode("utf-8")
        request = urllib.request.Request(tools.descriptor()["url"], data=body, method="POST", headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + tools.token})
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.loads(answer.read().decode("utf-8"))

    def test_the_tool_server_runs_nothing_outside_a_live_unstopped_turn(self):
        """Ruling (B) 3(a): a grant written late changes nothing, because Angelo's server itself refuses a call outside
        the live turn: after Stop, once the turn's final answer arrived, and with no turn; the control runs."""
        from angelo_agent.antigravity_turns import _Turn
        from angelo_agent.claude_transport import ClaudeRequest
        from antigravity_fixtures import Direct
        provider = self.provider(CAPTURED_1_5_21)
        provider.connect()
        owner = ClaudeRequest(provider.controller)
        provider._direct = direct = Direct(owner)
        outcomes = {}
        for case in ("live", "after Stop", "after its final answer", "no turn"):
            turn = _Turn(owner, provider._connection)
            provider._active = None if case == "no turn" else turn
            provider._boundary.new_turn()
            if case == "after Stop":
                turn.cancel_sent = True
            elif case == "after its final answer":
                turn.delivery.close()
            outcomes[case] = provider._tool_call(len(outcomes) + 1, "angelo_inspect_scene", {}, turn)["isError"]
        provider._active = None
        self.assertEqual(outcomes, {"live": False, "after Stop": True, "after its final answer": True,
                                    "no turn": True})
        self.assertEqual(direct.runs, 1)   # Only the live turn's call ran.
        self.assertTrue(self.post_tool_call(provider)["result"]["isError"])   # Over HTTP too, with no turn.

    def test_the_tool_server_refuses_a_tool_the_request_no_longer_allows(self):
        """Ruling (B) 3(b): after a narrower request, a call of the dropped tool earns no completion credit, and
        Angelo's direct route refuses to run it; the allowed tool's call, in the same admitted turn, is credited."""
        from unittest.mock import Mock
        from angelo_agent import claude_direct
        from angelo_agent.antigravity_turns import _Turn
        from angelo_agent.claude_direct_schema import tool_list
        from angelo_agent.claude_transport import ClaudeRequest
        from antigravity_fixtures import Direct
        first, second = [tool["name"] for tool in tool_list()][:2]
        provider = self.provider(CAPTURED_1_5_21)
        provider.connect()   # Listed with every tool.
        owner = ClaudeRequest(provider.controller)
        provider._direct = Direct(owner)
        turn = _Turn(owner, provider._connection)
        provider._active = turn
        try:
            provider._boundary.new_turn()
            provider.controller.allowed_tools = [second]   # Then a request that allows only another one.
            provider._tool_call(1, first, {}, turn)
            provider._tool_call(2, second, {}, turn)
        finally:
            provider._active = None
        self.assertNotIn(first, provider._boundary._served)
        self.assertIn(second, provider._boundary._served)   # The control: admitted and credited.
        request = claude_direct.DirectRequest(Mock(), SimpleNamespace(references=Mock(), allowed_tools=[second]),
                                              Mock(), Mock())
        request.current = lambda: True
        answer = request._call(first, {})
        self.assertTrue(answer["isError"])
        self.assertIn("did not run", json.dumps(answer))

    def test_a_request_after_the_turn_ended_or_was_stopped_is_refused(self):
        from angelo_agent.claude_transport import ClaudeRequest
        options = [{"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}]
        for when in ("after its final reply", "after Stop"):
            with self.subTest(when):
                self.credentials.authenticated.clear()
                self.credentials.signed.clear()
                provider = self.provider(CAPTURED_1_5_21)
                session = provider.connect()
                agent, asked = self.session_agent(), {}

                def turn(agent, session_id, params, reply, when=when, provider=provider):
                    tool_call = {"toolCallId": "call_late", "kind": "other", "status": "pending",
                                 "title": "Run mcp_angelo_angelo_inspect_scene",
                                 "name": "mcp_angelo_angelo_inspect_scene"}
                    if when == "after Stop":
                        provider.stop()
                    else:
                        reply({"stopReason": "end_turn"})
                    asked["id"] = agent.ask("session/request_permission", {"sessionId": session_id,
                                                                           "options": options, "toolCall": tool_call})
                    host_waits.until(lambda: asked["id"] in agent.client_answers, what="Angelo's answer")
                    if when == "after Stop":
                        reply({"stopReason": "cancelled"})
                agent.turn = turn
                try:
                    provider._turn(session, "Go", owner=ClaudeRequest(provider.controller))
                except Exception:   # noqa: BLE001 - a stopped turn may end as stopped: only the answer matters here.
                    pass
                host_waits.until(lambda: "id" in asked and asked["id"] in agent.client_answers,
                                 what="Angelo's answer to the late request")
                self.assertEqual(agent.client_answers[asked["id"]]["result"]["outcome"].get("optionId"), "no")
                provider.close()

    def test_a_revocation_during_the_isolation_probe_keeps_the_sign_in_and_says_why(self):
        from angelo_agent import antigravity_signin
        provider = self.provider(CAPTURED_1_5_21, "before")
        deployed, real = threading.Event(), gemini.eligibility

        def eligibility(*args, **kwargs):
            return gemini.MACHINE_POLICY if deployed.is_set() else real(*args, **kwargs)

        def isolated(*args, **kwargs):   # The poll ends the probe's process while it waits for an answer.
            deployed.set()
            raise RuntimeError("the probe's process was ended")
        with patch.object(gemini, "eligibility", eligibility), patch.object(antigravity_signin, "isolated", isolated):
            with self.assertRaises(RpcError) as raised:
                provider.connect()
        self.assertEqual(raised.exception.i18n[0], gemini.MACHINE_POLICY)
        self.assertTrue(antigravity_signin.signed_in_here(self.directory, self.identity))   # Not withdrawn.

    def test_the_sessions_boundary_matches_arguments_on_each_tools_declared_keys(self):
        provider = self.provider(CAPTURED_1_5_21)
        provider.connect()
        declared = provider._boundary._declared("angelo_create_cube")
        self.assertTrue(declared and {"name", "location", "size"} <= declared and "toolSummary" not in declared)

    def test_a_probe_refused_by_its_handshake_says_that_reason_not_isolation(self):
        provider = self.provider(DOCUMENTED, "before")
        self.launcher.options.update(initialize_result=with_capabilities(DOCUMENTED, mcpCapabilities={"http": False}))
        with self.assertRaises(RpcError) as raised:
            provider.connect()
        self.assertEqual(raised.exception.i18n[0], gemini.NO_HTTP_TOOLS)


if __name__ == "__main__":
    unittest.main()
