# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Antigravity ACP transport: framing that fails closed, bounded writes, the handshake, the configuration Angelo
requires and the boundary on the agent's tools, and Angelo's loopback tool server."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import json
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import host_waits
import machine_clock
from fake_acp_agent import Credentials, FakeAgent, carbon_options
from angelo_agent import antigravity_rpc as rpc
from angelo_agent import antigravity_session as session
from angelo_agent import gemini_subscription as gemini
from angelo_agent.antigravity_mcp import ALWAYS_LOAD, ToolServer, run_call
from angelo_agent.antigravity_rpc import DISCONNECTED, MALFORMED, TIMEOUT, AcpConnection, AcpEnded, AcpError


def agent(signed=True, **options):
    credentials = Credentials()
    fake = FakeAgent(credentials, {"HOME": "/home/a"}, **options)
    if signed:
        credentials.sign_in("/home/a", "oauth-personal")
    return fake, AcpConnection(fake, on_request=lambda m, p: ("error", -32601, "no")).start()


def wait_for(predicate):
    """``predicate()`` once true: waits on the work itself, capped only against a hang (``host_waits.until``)."""
    return host_waits.until(predicate)


class Framing(unittest.TestCase):
    def test_requests_match_their_answers_and_errors_carry_the_code(self):
        fake, connection = agent()
        self.addCleanup(connection.close)
        self.assertEqual(connection.request("initialize", {}, host_waits.CAP_S)["protocolVersion"], 1)
        with self.assertRaises(AcpError) as raised:
            connection.request("no/such", {}, host_waits.CAP_S)
        self.assertEqual(raised.exception.code, -32601)
        self.assertTrue(connection.alive())

    def test_every_malformed_line_ends_the_connection_and_fails_the_waiting_request(self):
        lines = [b"not json\n", b"[1, 2]\n", b"\xff\xfe{}\n",
                 json.dumps({"jsonrpc": "1.0", "id": 1, "result": {}}).encode() + b"\n",
                 json.dumps({"jsonrpc": "2.0", "id": 99, "result": {}}).encode() + b"\n",   # never sent
                 json.dumps({"jsonrpc": "2.0", "id": 1}).encode() + b"\n",                  # neither result nor error
                 json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}, "error": {}}).encode() + b"\n",   # both
                 json.dumps({"jsonrpc": "2.0", "id": 1, "error": []}).encode() + b"\n",    # not an error object
                 json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": "x", "message": "m"}}).encode() + b"\n",
                 json.dumps({"jsonrpc": "2.0", "id": [1], "result": {}}).encode() + b"\n",  # an array id
                 json.dumps({"jsonrpc": "2.0", "id": True, "result": {}}).encode() + b"\n",  # true is not 1
                 json.dumps({"jsonrpc": "2.0", "method": 7}).encode() + b"\n",
                 json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}).encode(),            # no line end
                 b"x" * (rpc.LINE_LIMIT + 2) + b"\n"]
        for line in lines:
            with self.subTest(line=line[:40]):
                fake = FakeAgent(Credentials(), {"HOME": "/h"})
                fake._on_initialize = lambda identity, params, line=line, fake=fake: (
                    fake.send_raw(line), fake.send_raw(b"") if not line.endswith(b"\n") else None)
                connection = AcpConnection(fake).start()
                with self.assertRaises(AcpEnded) as raised:
                    connection.request("initialize", {}, host_waits.CAP_S)
                self.assertEqual(raised.exception.reason, MALFORMED)
                self.assertTrue(wait_for(lambda fake=fake: fake.terminated))
                with self.assertRaises(AcpEnded):
                    connection.request("initialize", {}, host_waits.CAP_S)

    def test_the_end_of_output_is_a_disconnect(self):
        fake = FakeAgent(Credentials(), {"HOME": "/h"})
        fake._on_initialize = lambda identity, params: fake._end()
        connection = AcpConnection(fake).start()
        with self.assertRaises(AcpEnded) as raised:
            connection.request("initialize", {}, host_waits.CAP_S)
        self.assertEqual(raised.exception.reason, DISCONNECTED)

    def test_a_late_answer_after_a_deadline_is_dropped_not_malformed(self):
        fake = FakeAgent(Credentials(), {"HOME": "/h"})
        held = []
        fake._on_initialize = lambda identity, params: held.append(identity)
        connection = AcpConnection(fake).start()
        self.addCleanup(connection.close)
        with self.assertRaises(AcpEnded) as raised:
            connection.request("initialize", {}, 0.2)
        self.assertEqual(raised.exception.reason, TIMEOUT)
        fake._result(held[0], {"late": True})
        time.sleep(0.2)   # window: a late answer must not end the connection once the reader has seen it
        self.assertTrue(connection.alive())

    def test_a_child_that_stops_reading_ends_without_blocking_anyone(self):
        fake = FakeAgent(Credentials(), {"HOME": "/h"})
        fake.stdin.block = threading.Event()
        self.addCleanup(fake.stdin.block.set)
        with patch.object(rpc, "WRITE_SECONDS", 0.3):
            connection = AcpConnection(fake).start()
            started = machine_clock.start(self)
            ticket = connection.send("initialize", {})   # Queued: the caller never waits on the pipe.
            queued = connection.send("session/new", {})
            connection.notify("session/cancel", {})
            started.assert_within(0.2)
            with self.assertRaises(AcpEnded) as raised:
                connection.wait(ticket, host_waits.CAP_S)
            with self.assertRaises(AcpEnded) as behind:
                connection.wait(queued, host_waits.CAP_S)
        self.assertEqual(raised.exception.reason, TIMEOUT)
        self.assertTrue(raised.exception.written)    # Its write had begun: it may have reached the child.
        self.assertFalse(behind.exception.written)   # Never started: certainly not delivered.
        fake.stdin.block.set()                       # The begun write finishes; nothing queued starts after the end.
        time.sleep(0.2)   # window: nothing queued may be written once the connection has ended
        self.assertEqual([m.get("method") for m in fake.received], ["initialize"])

    def test_short_writes_are_finished_before_the_message_counts_as_sent(self):
        fake = FakeAgent(Credentials(), {"HOME": "/h"})
        whole, write = [], fake.stdin.write

        def short(data):   # A pipe that takes at most 7 bytes a call.
            data = bytes(data)
            whole.append(data[:7])
            if b"".join(whole).endswith(b"\n"):
                write(b"".join(whole))
                whole.clear()
            return min(len(data), 7)
        fake.stdin.write = short
        connection = AcpConnection(fake).start()
        self.addCleanup(connection.close)
        ticket = connection.send("initialize", {})
        self.assertTrue(connection.wait_sent(ticket, host_waits.CAP_S))
        self.assertEqual(connection.wait(ticket, host_waits.CAP_S)["protocolVersion"], 1)

    def test_a_request_the_client_cannot_answer_ends_the_connection(self):
        fake = FakeAgent(Credentials(), {"HOME": "/h"})

        def boom(method, params):
            raise RuntimeError("unreadable")
        connection = AcpConnection(fake, on_request=boom).start()
        fake.ask("session/request_permission", {})
        self.assertTrue(wait_for(lambda: connection.ended == MALFORMED))


class Handshake(unittest.TestCase):
    def test_refusals_before_any_session(self):
        base = {"protocolVersion": 1, "agentCapabilities": {"mcpCapabilities": {"http": True}},
                "authMethods": [{"id": "oauth-personal"}]}
        cases = {gemini.PROTOCOL: [dict(base, protocolVersion=2)],
                 # Silent about HTTP tools is proven by the session's connection instead (test_native_gemini_cli_versions).
                 gemini.NO_HTTP_TOOLS: [dict(base, agentCapabilities={"mcpCapabilities": {"http": False}})],
                 gemini.NO_PERSONAL: [dict(base, authMethods=[{"id": "oauth-business"}, {"id": "gemini-api-key"}]),
                                      dict(base, authMethods=[{"id": "oauth-personal", "type": "terminal"}]),
                                      dict(base, authMethods=None)]}
        for reason, results in cases.items():
            for result in results:
                with self.subTest(result=result):
                    fake, connection = agent(initialize_result=result)
                    with self.assertRaises(session.Refused) as raised:
                        session.initialize(connection)
                    self.assertEqual(raised.exception.reason, reason)
                    connection.close()
        fake, connection = agent()
        request = session.initialize(connection) and fake.received[0]["params"]
        self.assertEqual(request["clientCapabilities"], {"fs": {"readTextFile": False, "writeTextFile": False},
                                                         "terminal": False})
        connection.close()

    def test_signed_out_is_sign_in_required_whatever_the_code(self):
        fake, connection = agent(signed=False)
        self.addCleanup(connection.close)
        with self.assertRaises(session.SignInRequired):
            session.new_session(connection, "/w", {})
        fake._on_session_new = lambda identity, params: fake._error(identity, -32603, "Authentication required.")
        with self.assertRaises(session.SignInRequired):
            session.new_session(connection, "/w", {})
        fake._on_session_new = lambda identity, params: fake._error(identity, -32603, "Internal error")
        with self.assertRaises(AcpError):
            session.new_session(connection, "/w", {})
        self.assertIsNone(session.stop_reason({"stopReason": ["end_turn"]}))
        self.assertIsNone(session.stop_reason({"stopReason": "done"}))
        self.assertEqual(session.stop_reason({"stopReason": "end_turn"}), "end_turn")


class Configuration(unittest.TestCase):
    def _configure(self, options, effort="medium", fake_setup=None):
        fake, connection = agent(models=options)
        self.addCleanup(connection.close)
        if fake_setup:
            fake_setup(fake)
        identity, result = session.new_session(connection, "/w", {})
        return fake, session.configure(connection, identity, result, effort)

    def test_carbon_default_mode_and_effort_are_set_and_verified_together(self):
        _, (options, wanted) = self._configure(carbon_options(models=("gemini-4-neon", "gemini-4-carbon")), "high")
        self.assertEqual(wanted, {"model": "gemini-4-carbon", "mode": "default", "thinking": "high"})
        self.assertEqual({o["id"]: o["currentValue"] for o in options}, wanted)

    def test_carbon_is_one_choice_by_value_else_by_name(self):
        named = carbon_options(models=("m-1", "m-2"), names={"m-2": "Gemini 4 Carbon"})
        self.assertEqual(self._configure(named)[1][1]["model"], "m-2")
        grouped = carbon_options(models=("x",))
        grouped[0]["options"] = [{"group": "google", "name": "Google", "options": [
            {"value": "gemini_4_carbon", "name": "Carbon"}]}]
        self.assertEqual(self._configure(grouped)[1][1]["model"], "gemini_4_carbon")
        variant = carbon_options(models=("gemini-4-carbon-preview", "gemini-4-carbon"),
                                 names={"gemini-4-carbon-preview": "Gemini 4 Carbon"})   # The value wins.
        self.assertEqual(self._configure(variant)[1][1]["model"], "gemini-4-carbon")
        for models, names in ((("gemini-4-neon",), {}), (("gemini-4-carbon-preview", "gemini-4-carbon-lite"), {}),
                              (("gemini-4-argon", "gemini-3.1-pro"), {}), (("carbon",), {}),
                              (("gemini-4-carbon", "Gemini 4 Carbon"), {}),             # two values, one name
                              (("a", "b"), {"a": "Gemini 4 Carbon", "b": "gemini 4 carbon"}),
                              (("gemini-4-carbon-preview",), {"gemini-4-carbon-preview": "Gemini 4 Carbon"})):
            with self.subTest(models=models), self.assertRaises(session.Refused) as raised:
                self._configure(carbon_options(models=models, names=names))
            self.assertEqual(raised.exception.reason, gemini.NO_CARBON)

    def test_a_thinking_level_the_session_does_not_offer_is_refused_never_replaced(self):
        for effort, levels in (("high", ("low", "medium")), ("low", ("medium", "high"))):
            with self.subTest(effort=effort), self.assertRaises(session.Refused) as raised:
                self._configure(carbon_options(thinking=levels), effort)
            self.assertEqual(raised.exception.reason, gemini.EFFORT_UNAVAILABLE)

    def test_a_level_change_announced_before_its_answer_is_no_violation(self):
        violations, watch = [], None
        fake = FakeAgent(Credentials(), {"HOME": "/home/a"}, models=carbon_options())
        fake.credentials.sign_in("/home/a", "oauth-personal")
        connection = AcpConnection(fake, on_notification=lambda method, params: watch and watch.update(params["update"]),
                                   on_request=lambda m, p: ("error", -32601, "no")).start()
        self.addCleanup(connection.close)
        identity, result = session.new_session(connection, "/w", {})
        options, wanted = session.configure(connection, identity, result, "low")
        watch = session.Boundary(["angelo_inspect_scene"], "angelo", wanted,
                                 on_violation=lambda reason, fields: violations.append(reason))
        original = fake._on_session_set_config_option

        def announce_first(request, params):
            for option in fake.sessions[params["sessionId"]]["options"]:
                if option["id"] == params["configId"]:
                    option["currentValue"] = params["value"]
            fake.notify(params["sessionId"], {"sessionUpdate": "config_option_update",
                                              "configOptions": fake.sessions[params["sessionId"]]["options"]})
            time.sleep(0.05)
            original(request, params)
        fake._on_session_set_config_option = announce_first
        options, _ = session.apply_effort(connection, identity, options, "high", dict(wanted), watch)
        self.assertEqual({o["id"]: o["currentValue"] for o in options}["thinking"], "high")
        self.assertEqual(violations, [])
        watch.update({"sessionUpdate": "config_option_update",
                      "configOptions": [dict(o, currentValue="low") if o["id"] == "thinking" else o for o in options]})
        self.assertEqual(violations, [gemini.NOT_KEPT])   # Once settled, only the new level holds.

    def test_a_later_write_that_moves_an_earlier_value_is_refused(self):
        def reset_mode(fake):
            original = fake._on_session_set_config_option

            def answer(identity, params):
                if params["configId"] == "thinking":   # Acknowledges the level, puts the mode back to auto.
                    for option in fake.sessions[params["sessionId"]]["options"]:
                        if option["id"] == "mode":
                            option["currentValue"] = "auto"
                original(identity, params)
            fake._on_session_set_config_option = answer
        with self.assertRaises(session.Refused) as raised:
            self._configure(carbon_options(), "high", reset_mode)
        self.assertEqual(raised.exception.reason, gemini.NOT_KEPT)

    def test_a_server_that_does_not_keep_the_model_is_refused(self):
        def ignore(fake):
            fake._on_session_set_config_option = lambda i, p: fake._result(i, {"configOptions": carbon_options(
                current="gemini-4-neon", models=("gemini-4-neon", "gemini-4-carbon"))})
        with self.assertRaises(session.Refused) as raised:
            self._configure(carbon_options(current="gemini-4-neon", models=("gemini-4-neon", "gemini-4-carbon")),
                            "low", ignore)
        self.assertEqual(raised.exception.reason, gemini.NOT_KEPT)

    def test_modes_without_the_default_or_a_legacy_non_default_mode_are_refused(self):
        with self.assertRaises(session.Refused) as raised:
            self._configure(carbon_options(modes=("auto", "plan")))
        self.assertEqual(raised.exception.reason, gemini.NO_DEFAULT_MODE)
        for legacy, refused in (("auto", True), ("accept-edits", True), ("default", False)):
            with self.subTest(legacy=legacy):
                setup = lambda fake, legacy=legacy: setattr(fake, "legacy_mode", legacy)  # noqa: E731
                if refused:
                    with self.assertRaises(session.Refused):
                        self._configure(carbon_options(modes=None), fake_setup=setup)
                else:
                    self.assertEqual(self._configure(carbon_options(modes=None), fake_setup=setup)[1][1]["model"],
                                     "gemini-4-carbon")


def boundary(violations):
    return session.Boundary(["angelo_inspect_scene", "angelo_scene_verify"], "angelo",
                            {"model": "gemini-4-carbon", "mode": "default"},
                            on_violation=lambda reason, fields: violations.append((reason, fields)))


class ToolBoundary(unittest.TestCase):
    OPTIONS = [{"optionId": "a1", "kind": "allow_once"}, {"optionId": "a2", "kind": "allow_always"},
               {"optionId": "r1", "kind": "reject_once"}, {"optionId": "r2", "kind": "reject_always"}]

    def test_a_permission_is_allowed_once_only_for_exactly_this_sessions_own_tool(self):
        """Maintainer ruling 2026-12-01 ("Yes, Angelo's tools only"; amends (B)): allow once only an exact match of a
        tool this session listed on Angelo's server; everything else is rejected, as before. The full matrix is in
        test_native_gemini_permissions."""
        violations = []
        watch = boundary(violations)
        own = watch.permission({"toolCall": {"toolCallId": "c1", "title": "Run mcp_angelo_angelo_inspect_scene",
                                             "name": "mcp_angelo_angelo_inspect_scene", "kind": "other"},
                                "options": self.OPTIONS}, ["angelo_inspect_scene"])
        self.assertEqual(own[1]["outcome"], {"outcome": "selected", "optionId": "a1"})   # Once, never always.
        for title, kind in (("angelo_inspect_scene", "other"), ("mcp__angelo__angelo_inspect_scene", "execute"),
                            ("Run git status", "execute"), ("", "edit")):
            with self.subTest(title=title, kind=kind):
                answer = watch.permission({"toolCall": {"toolCallId": "x", "title": title, "kind": kind},
                                           "options": self.OPTIONS})
                self.assertEqual(answer[1]["outcome"], {"outcome": "selected", "optionId": "r1"})
        allow_only = [o for o in self.OPTIONS if o["kind"].startswith("allow")]
        self.assertEqual(watch.permission({"toolCall": {}, "options": allow_only})[1],
                         {"outcome": {"outcome": "cancelled"}})
        self.assertEqual(watch.permission({"toolCall": {"toolCallId": "c2", "name": "mcp_angelo_angelo_scene_verify"},
                                           "options": [o for o in allow_only if o["kind"] == "allow_always"]},
                                          ["angelo_scene_verify"])[1],
                         {"outcome": {"outcome": "cancelled"}})   # Only "always" offered: never granted.

    def test_a_completion_is_angelos_only_when_angelo_served_that_call(self):
        violations = []
        watch = boundary(violations)
        watch.served("angelo_inspect_scene")
        watch.update({"sessionUpdate": "tool_call", "toolCallId": "1", "title": "angelo/angelo_inspect_scene",
                      "kind": "other", "status": "completed", "name": "mcp_angelo_angelo_inspect_scene"})
        watch.update({"sessionUpdate": "tool_call", "toolCallId": "2", "kind": "think", "status": "completed"})
        watch.update({"sessionUpdate": "tool_call", "toolCallId": "3", "title": "Read a", "kind": "read",
                      "status": "failed"})
        self.assertEqual(violations, [])
        watch.update({"sessionUpdate": "tool_call", "toolCallId": "4", "title": "angelo/angelo_inspect_scene",
                      "kind": "other", "status": "completed", "name": "mcp_angelo_angelo_inspect_scene"})
        # Named as Angelo's, but nothing was served.
        self.assertEqual([v[0] for v in violations], [gemini.NATIVE_TOOL_RAN])

    def test_a_status_only_update_keeps_the_calls_first_report_and_a_credited_call_cannot_change(self):
        violations = []
        watch = boundary(violations)
        watch.update({"sessionUpdate": "tool_call", "toolCallId": "1", "title": "angelo/angelo_inspect_scene",
                      "kind": "other", "status": "pending", "name": "mcp_angelo_angelo_inspect_scene"})
        watch.served("angelo_inspect_scene")
        watch.update({"sessionUpdate": "tool_call_update", "toolCallId": "1", "status": "completed"})
        watch.update({"sessionUpdate": "tool_call_update", "toolCallId": "1", "status": "completed"})   # Repeated.
        self.assertEqual(violations, [])
        watch.update({"sessionUpdate": "tool_call_update", "toolCallId": "1", "kind": "execute",
                      "title": "Run make", "status": "completed"})   # The same id, now a native action.
        self.assertEqual([v[0] for v in violations], [gemini.NATIVE_TOOL_RAN])

    def test_an_answer_counts_only_in_the_turn_it_was_delivered(self):
        violations = []
        watch = boundary(violations)
        watch.served("angelo_inspect_scene")
        watch.new_turn()
        watch.update({"sessionUpdate": "tool_call", "toolCallId": "1", "title": "angelo/angelo_inspect_scene",
                      "kind": "other", "status": "completed"})
        self.assertEqual([v[0] for v in violations], [gemini.NATIVE_TOOL_RAN])

    def test_every_native_kind_that_completes_is_a_violation(self):
        for kind, title in (("execute", "angelo_inspect_scene"), ("edit", "notes.md"), ("fetch", "x.com"),
                            ("read", "a"), ("delete", "b"), ("move", "c"), ("search", "d"), ("other", "browser"),
                            (None, "unknown")):
            with self.subTest(kind=kind):
                violations = []
                watch = boundary(violations)
                watch.served("angelo_inspect_scene")   # Served, yet a native kind is never Angelo's.
                watch.update({"sessionUpdate": "tool_call_update", "toolCallId": "n", "title": title,
                              "kind": kind, "status": "completed"})
                self.assertEqual([v[0] for v in violations], [gemini.NATIVE_TOOL_RAN])

    def test_moving_a_kept_value_during_a_session_is_a_violation(self):
        for update in ({"sessionUpdate": "config_option_update",
                        "configOptions": carbon_options(current="gemini-4-neon", mode="default")},
                       {"sessionUpdate": "config_option_update",
                        "configOptions": carbon_options(current="gemini-4-carbon", mode="auto")},
                       {"sessionUpdate": "current_mode_update", "currentModeId": "accept-edits"}):
            with self.subTest(update=update):
                violations = []
                watch = boundary(violations)
                watch.update({"sessionUpdate": "config_option_update",
                              "configOptions": carbon_options(current="gemini-4-carbon", mode="default")})
                self.assertEqual(violations, [])
                watch.update(update)
                self.assertEqual([v[0] for v in violations], [gemini.NOT_KEPT])


class ToolServerTests(unittest.TestCase):
    def setUp(self):
        self.calls, self.turn = [], object()
        tools = lambda: [{"name": "angelo_inspect_scene", "inputSchema": {"type": "object"}}]  # noqa: E731
        self.server = ToolServer("angelo", tools=tools, admit=lambda server: self.turn,
                                 calls=lambda i, n, a, t: self.calls.append((i, n, a, t)) or {"content": [],
                                                                                             "isError": False})
        self.server.start()
        self.addCleanup(self.server.close)
        self.url = self.server.descriptor()["url"]

    def post(self, body, headers=None, url=None, method="POST"):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url or self.url, data=data, method=method, headers=dict(
            {"Content-Type": "application/json", "Authorization": "Bearer " + self.server.token}, **(headers or {})))
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            return error.code, None

    def test_descriptor_is_loopback_http_with_a_bearer_header(self):
        descriptor = self.server.descriptor()
        self.assertEqual(descriptor["type"], "http")
        self.assertTrue(descriptor["url"].startswith("http://127.0.0.1:"))
        self.assertEqual(descriptor["headers"], [{"name": "Authorization", "value": "Bearer " + self.server.token}])

    def test_only_the_session_itself_reaches_the_tools(self):
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        self.assertEqual(self.post(message, {"Authorization": "Bearer wrong"})[0], 403)
        self.assertEqual(self.post(message, {"Authorization": ""})[0], 403)
        self.assertEqual(self.post(message, {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.post(message, url=self.url.rsplit("/", 1)[0] + "/other")[0], 403)
        self.assertEqual(self.post(message, {"Host": "evil.example:%d" % self.server.port})[0], 403)
        self.assertEqual(self.post(None, method="GET")[0], 405)
        self.assertEqual(self.calls, [])

    def test_mcp_methods_bind_each_call_to_the_turn_current_when_it_arrived(self):
        status, answer = self.post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                    "params": {"protocolVersion": "2025-03-26"}})
        self.assertEqual((status, answer["result"]["protocolVersion"]), (200, "2025-03-26"))
        self.assertEqual(self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})[0], 202)
        tools = self.post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})[1]["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["angelo_inspect_scene"])
        self.assertIs(tools[0]["_meta"][ALWAYS_LOAD], True)
        result = self.post({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                            "params": {"name": "angelo_inspect_scene", "arguments": {"a": 1}}})[1]
        self.assertEqual(result["result"], {"content": [], "isError": False})
        self.assertEqual(self.calls, [(3, "angelo_inspect_scene", {"a": 1}, self.turn)])
        batch = self.post([{"jsonrpc": "2.0", "id": 4, "method": "tools/list"}])[1]
        self.assertEqual(batch["error"]["code"], -32600)

    def test_a_repeated_call_id_runs_once(self):
        class State:
            def __init__(self):
                self.ran, self._answers, self._waiting = 0, {}, {}

            def admit(self, key, respond):
                if key in self._answers:
                    respond(self._answers[key])
                    return False
                self._waiting.setdefault(key, []).append(respond)
                return len(self._waiting[key]) == 1

            def arrived(self):
                return 0

            def call(self, name, arguments, ticket):
                self.ran += 1
                return {"content": [{"type": "text", "text": name}], "isError": False}

            def left(self):
                pass

            def answered(self, key, value):
                self._answers[key] = value
                for respond in self._waiting.pop(key, []):
                    respond(value)
        state = State()
        first = run_call(state, 7, "angelo_inspect_scene", {})
        second = run_call(state, 7, "angelo_inspect_scene", {})
        self.assertEqual((state.ran, first, second), (1, second, first))


if __name__ == "__main__":
    unittest.main()
