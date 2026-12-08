# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Gemini subscription's boundaries between threads and processes (doc/angelo/ai_providers.rst, "Gemini
subscription"): write admission against the connection's end, answers seen in the wire's order, a leader that exits
while a descendant holds its output, the generation a process serves, the one credit an admitted tool call gives, the
boundary's memory of a completed call, configuration reported while it is set, Cancel against a published sign-in,
refusals that persist where cleanup is blocked, the mark read as a private regular file, and the policy read again
while work runs. Each test drives the real modules against ``fake_acp_agent``; nothing starts a process."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import os
import sys
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import host_waits
from fake_acp_agent import Credentials, FakeAgent, carbon_options
from host_test_policy import environment_skip
from antigravity_fixtures import Accounts, Context, Direct
from angelo_agent import antigravity_cli as cli
from angelo_agent import antigravity_home as homes
from angelo_agent import antigravity_provider, antigravity_session, antigravity_signin, managed_policy
from angelo_agent import antigravity_rpc as rpc
from angelo_agent import gemini_subscription as gemini
from angelo_agent import providers_page_model
from angelo_agent.antigravity_provider import AntigravityProvider
from angelo_agent.antigravity_rpc import TIMEOUT, AcpConnection, AcpEnded
from angelo_agent.antigravity_session import Boundary, Refused, SignInRequired, own_tool
from angelo_agent.antigravity_turns import _Turn
from angelo_agent.chat_settings import clean_options
from angelo_agent.claude_transport import ClaudeRequest
from angelo_agent.protocol import RpcError, TransportClosed

POSIX = os.name != "nt"
NAMES = ["angelo_inspect_scene", "angelo_scene_verify"]


class WriteAdmission(unittest.TestCase):
    def setUp(self):
        self.fake = FakeAgent(Credentials(), {"HOME": "/h"})
        self.fake.stdin.block = threading.Event()
        self.addCleanup(self.fake.stdin.block.set)
        self.connection = AcpConnection(self.fake).start()
        self.addCleanup(self.connection.close)

    def test_a_request_given_up_before_its_write_began_is_never_written(self):
        first = self.connection.send("initialize", {})
        host_waits.until(lambda: first.waiter.written, what="the first write beginning")
        second = self.connection.send("session/new", {})
        with self.assertRaises(AcpEnded) as raised:
            self.connection.wait(second, 0.05)
        self.assertEqual((raised.exception.reason, raised.exception.written), (TIMEOUT, False))
        self.fake.stdin.block.set()
        self.assertEqual(self.connection.wait(first, host_waits.CAP_S)["protocolVersion"], 1)
        self.assertFalse(self.connection.wait_sent(second))   # Settled as never begun: it stays unwritten.
        self.assertEqual([m.get("method") for m in self.fake.received], ["initialize"])

    def test_wait_sent_lasts_until_the_write_is_over(self):
        first = self.connection.send("initialize", {})
        second = self.connection.send("session/new", {})
        answers = []
        threading.Thread(target=lambda: answers.append(self.connection.wait_sent(second)), daemon=True).start()
        time.sleep(0.1)   # window: a write still queued behind a blocked one has not settled
        self.assertEqual(answers, [])
        self.fake.stdin.block.set()
        host_waits.until(lambda: answers, what="the queued write settling")
        self.assertEqual(answers, [True])
        self.assertTrue(self.connection.wait_sent(first))

    def test_the_answer_hook_runs_before_any_waiter_wakes_and_on_the_end(self):
        self.fake.stdin.block.set()
        seen = []
        ticket = self.connection.send("initialize", {}, on_answer=lambda waiter: seen.append(waiter.done.is_set()))
        self.connection.wait(ticket, host_waits.CAP_S)
        self.assertEqual(seen, [False])
        self.fake._on_initialize = lambda identity, params: None   # Never answered: the end calls the hook.
        ended = []
        ticket = self.connection.send("initialize", {}, on_answer=lambda waiter: ended.append(waiter.error))
        host_waits.until(lambda: ticket.waiter.sent.is_set(), what="the second request's write")
        self.connection.close()
        self.assertIsInstance(ended[0], AcpEnded)


class LeaderExit(unittest.TestCase):
    def test_a_leader_that_exits_while_its_output_stays_open_ends_the_connection(self):
        fake = FakeAgent(Credentials(), {"HOME": "/h"})
        self.addCleanup(fake.stdout.lines.put, b"")   # The test's own end: the reader still waiting stops.
        with patch.object(rpc, "LEADER_POLL", 0.01), patch.object(rpc, "LEADER_GRACE", 0.05):
            connection = AcpConnection(fake).start()
            self.addCleanup(connection.close)
            fake._on_initialize = lambda identity, params: None   # Never answered: a request waiting on the agent.
            ticket = connection.send("initialize", {})
            fake.returncode = 0   # The leader exited; a descendant still holds its output (no end of output).
            with self.assertRaises(AcpEnded) as raised:
                connection.wait(ticket, host_waits.CAP_S)
        self.assertEqual(raised.exception.reason, rpc.DISCONNECTED)


class CallMemory(unittest.TestCase):
    def watch(self):
        self.violations = []
        return Boundary(NAMES, "angelo", {"model": "gemini-4-carbon"},
                        on_violation=lambda reason, fields: self.violations.append(reason))

    def test_a_credited_call_that_later_reports_a_native_kind_ends_the_turn(self):
        watch = self.watch()
        watch.served("angelo_inspect_scene")
        watch.update({"sessionUpdate": "tool_call", "toolCallId": "c1", "title": "angelo_inspect_scene",
                      "kind": "other", "status": "completed", "name": "mcp_angelo_angelo_inspect_scene"})
        self.assertEqual(self.violations, [])
        watch.update({"sessionUpdate": "tool_call_update", "toolCallId": "c1", "kind": "execute"})   # No status.
        self.assertEqual(self.violations, [gemini.NATIVE_TOOL_RAN])

    def test_a_completed_thinking_call_that_becomes_a_native_tool_ends_the_turn(self):
        watch = self.watch()
        watch.update({"sessionUpdate": "tool_call", "toolCallId": "t", "kind": "think", "status": "completed"})
        self.assertEqual(self.violations, [])
        watch.update({"sessionUpdate": "tool_call_update", "toolCallId": "t", "kind": "execute", "title": "ls"})
        self.assertEqual(self.violations, [gemini.NATIVE_TOOL_RAN])

    def test_a_title_and_a_tool_name_that_disagree_name_nobody(self):
        call = {"kind": "other", "title": "angelo_inspect_scene"}
        self.assertIsNone(own_tool(call, NAMES, "angelo"))   # A title alone names nothing (ruling B, r37 SHOULD 1).
        self.assertEqual(own_tool(dict(call, name="mcp_angelo_angelo_inspect_scene"), NAMES, "angelo"),
                         "angelo_inspect_scene")
        for meta in ({"toolName": "run_shell_command"}, {"toolName": "angelo_scene_verify"},
                     {"toolName": "angelo_inspect_scene", "name": "run_shell_command"}):
            with self.subTest(meta=meta):
                self.assertIsNone(own_tool(dict(call, _meta=meta), NAMES, "angelo"))
        self.assertEqual(own_tool(dict(call, _meta={"toolName": "mcp__angelo__angelo_inspect_scene"}), NAMES,
                                  "angelo"), "angelo_inspect_scene")
        self.assertEqual(own_tool({"kind": "other", "title": "Inspecting the scene",
                                   "_meta": {"toolName": "angelo_inspect_scene"}}, NAMES, "angelo"),
                         "angelo_inspect_scene")

    def test_one_admitted_call_credits_one_completion(self):
        watch = self.watch()
        watch.served("angelo_inspect_scene")
        for identity in ("c1", "c2"):
            watch.update({"sessionUpdate": "tool_call", "toolCallId": identity, "title": "angelo_inspect_scene",
                          "kind": "other", "status": "completed"})
        self.assertEqual(self.violations, [gemini.NATIVE_TOOL_RAN])   # The second completion had no admitted call.


class ConfigurationOrder(unittest.TestCase):
    def watch(self):
        self.violations = []
        return Boundary(NAMES, "angelo", on_violation=lambda reason, fields: self.violations.append(reason))

    def test_a_value_reported_before_configuration_settled_refuses_it(self):
        watch = self.watch()
        watch.observe([{"id": "model", "currentValue": "gemini-4-carbon"}])   # The setter's answer.
        watch.observe([{"id": "model", "currentValue": "gemini-4-neon"}])     # A fallback announced after it.
        self.assertEqual(self.violations, [])   # Nothing was wanted yet.
        self.assertFalse(watch.settle({"model": "gemini-4-carbon"}))

    def test_narrowing_a_level_checks_the_latest_reported_value(self):
        watch = self.watch()
        self.assertTrue(watch.settle({"thinking": "low"}))
        watch.expect("thinking", {"low", "high"})
        watch.observe([{"id": "thinking", "currentValue": "high"}])   # The setter's answer.
        watch.observe([{"id": "thinking", "currentValue": "low"}])    # The old level announced after it.
        self.assertEqual(self.violations, [])
        watch.expect("thinking", {"high"})
        self.assertEqual(self.violations, [gemini.NOT_KEPT])

    def test_a_chosen_level_on_a_session_without_levels_is_refused(self):
        for chosen in (True, False):
            with self.subTest(chosen=chosen):
                fake = FakeAgent(Credentials(), {"HOME": "/h"}, models=carbon_options(thinking=None))
                fake.credentials.sign_in("/h", "oauth-personal")
                connection = AcpConnection(fake).start()
                self.addCleanup(connection.close)
                identity, result = antigravity_session.new_session(connection, "/w", {"type": "http"})
                if chosen:
                    with self.assertRaises(Refused) as raised:
                        antigravity_session.configure(connection, identity, result, "high", chosen=True)
                    self.assertEqual(raised.exception.reason, gemini.EFFORT_UNAVAILABLE)
                else:
                    antigravity_session.configure(connection, identity, result, "high", chosen=False)

    def test_only_the_protocols_own_code_counts_as_signed_out_evidence(self):
        for answer, exact in (((-32000, "Authentication required"), True),
                              ((-32603, "Internal error: authentication required"), False)):
            with self.subTest(answer=answer):
                connection = AcpConnection(FakeAgent(Credentials(), {"HOME": "/h"}, signed_out=answer)).start()
                self.addCleanup(connection.close)
                with self.assertRaises(SignInRequired) as raised:
                    antigravity_session.new_session(connection, "/w", {"type": "http"})
                self.assertIs(raised.exception.exact, exact)


class SignInOwnership(Accounts):
    def test_a_cancel_before_the_page_applies_the_sign_in_withdraws_its_mark(self):
        self.assertEqual(self.sign_in(), (gemini.CONNECTED, True))
        generation = homes.generation(self.directory, self.identity)
        antigravity_signin.end_attempts(self.identity)   # Cancel after sign_in returned, before pump applied it.
        self.assertFalse(antigravity_signin.signed_in_here(self.directory, self.identity))
        self.assertNotIn(generation, homes.generations(self.directory, self.identity))

    def test_once_applied_a_late_cancel_keeps_the_sign_in(self):
        self.sign_in()
        antigravity_signin.settle(self.identity, keep=True)
        antigravity_signin.end_attempts(self.identity)
        self.assertTrue(antigravity_signin.signed_in_here(self.directory, self.identity))

    def test_applied_as_cancelled_it_withdraws_the_mark(self):
        self.sign_in()
        antigravity_signin.settle(self.identity, keep=False)
        self.assertFalse(antigravity_signin.signed_in_here(self.directory, self.identity))

    def test_the_isolation_probe_runs_under_its_connection_so_cancel_ends_it(self):
        registered = []
        original = antigravity_signin.Launch.__enter__

        def enter(launch):
            registered.append(launch.connection_id)
            return original(launch)
        with patch.object(antigravity_signin.Launch, "__enter__", enter):
            self.sign_in()
        self.assertEqual(set(registered), {self.identity})   # The sign-in's own process and its probes alike.

    def test_a_home_that_is_signed_out_only_by_another_answer_refuses_the_sign_in(self):
        self.launcher.options["signed_out"] = (-32603, "Internal error: authentication required")
        with self.assertRaises(RpcError) as raised:
            self.sign_in()
        self.assertEqual(raised.exception.i18n[0], gemini.ISOLATION)
        self.assertEqual(self.credentials.authenticated, [])   # The browser never opened.

    def test_a_status_check_that_cannot_find_the_cli_revokes_the_sign_in(self):
        self.sign_in()
        with patch.object(cli, "find", side_effect=RpcError("not found")), self.assertRaises(RpcError):
            antigravity_signin.status(self.settings, self.directory)
        self.assertFalse(antigravity_signin.signed_in_here(self.directory, self.identity))


class PersistentRefusal(Accounts):
    def test_a_generation_that_could_not_go_is_refused_while_its_mark_stays(self):
        self.sign_in()
        generation = homes.generation(self.directory, self.identity)
        with patch.object(homes, "_remove", return_value=False):
            self.assertFalse(homes.retire(self.directory, self.identity, [generation]))
        self.assertIsNone(homes.read_mark(self.directory, self.identity))   # The mark names it: refused anyway.
        other = uuid.uuid4().hex
        with patch.object(homes, "_remove", return_value=False):
            homes.retire(self.directory, self.identity, [other])
        self.assertEqual(homes.refused(self.directory, self.identity), {generation, other})   # Merged, never lost.

    def test_where_even_the_note_cannot_be_written_this_process_refuses_it(self):
        self.sign_in()
        generation = homes.generation(self.directory, self.identity)
        with patch.object(homes, "_remove", return_value=False), \
                patch.object(homes, "_staged_write", side_effect=OSError("held")):
            homes.retire(self.directory, self.identity, [generation])
        self.assertIsNone(homes.read_mark(self.directory, self.identity))

    def test_the_sweep_replaces_a_note_only_after_its_retry(self):
        self.sign_in()
        generation = homes.generation(self.directory, self.identity)
        with patch.object(homes, "_remove", return_value=False):
            homes.retire(self.directory, self.identity, [generation])
            homes.sweep(self.directory)   # Still held: the note stays, listing it.
        self.assertIn(generation, homes.refused(self.directory, self.identity))
        homes.sweep(self.directory)
        self.assertEqual(homes.refused(self.directory, self.identity), set())
        self.assertNotIn(generation, homes.generations(self.directory, self.identity))


@unittest.skipUnless(POSIX, environment_skip("POSIX file modes and FIFOs; Windows checks the mark's access list"))
class PrivateMark(Accounts):
    def mark(self):
        return Path(homes.connection_folder(self.directory, self.identity)) / homes.MARK

    def test_a_mark_another_account_could_change_is_not_angelos(self):
        self.sign_in()
        os.chmod(self.mark(), 0o664)
        self.assertIsNone(homes.read_mark(self.directory, self.identity))
        os.chmod(self.mark(), 0o600)
        self.assertIsNotNone(homes.read_mark(self.directory, self.identity))

    def test_a_fifo_named_like_the_mark_never_blocks_the_read(self):
        self.sign_in()
        os.unlink(self.mark())
        os.mkfifo(self.mark(), 0o600)
        answers = []
        threading.Thread(target=lambda: answers.append(homes.read_mark(self.directory, self.identity)),
                         daemon=True).start()
        host_waits.until(lambda: answers, what="the mark read")
        self.assertEqual(answers, [None])


class ProviderRaces(Accounts):
    def setUp(self):
        super().setUp()
        self.sign_in()
        self.launcher.agents.clear()
        self.context = Context(self.directory, self.identity)
        self.provider = AntigravityProvider(self.context, self.context.settings)
        self.addCleanup(self.provider.close)

    def connected(self):
        session = self.provider.connect()
        home = str(homes.home(self.directory, self.identity))
        agent = [a for a in self.launcher.agents if a.home == home][-1]
        return session, agent, ClaudeRequest(self.context)

    def test_a_newer_sign_in_ends_the_process_instead_of_sending_to_it(self):
        session, agent, owner = self.connected()
        generation, _home = homes.new_home(self.directory, self.identity)   # Another Angelo signed in again.
        homes.write_mark(self.directory, self.identity, generation)
        with self.assertRaises(TransportClosed) as raised:
            self.provider._turn(session, "Go", owner=owner)
        self.assertTrue(raised.exception.message_not_sent)
        self.assertEqual([m for m in agent.received if m.get("method") == "session/prompt"], [])
        host_waits.until(lambda: agent.terminated, what="the old process ending")

    def test_a_replayed_call_id_never_credits_and_a_retry_credits_once(self):
        session, agent, owner = self.connected()
        boundary = self.provider._boundary
        self.provider._direct = direct = Direct(owner)
        first = _Turn(owner, self.provider._connection)
        self.provider._active = first
        try:
            boundary.new_turn()
            self.assertFalse(self.provider._tool_call(7, "angelo_inspect_scene", {}, first)["isError"])
            self.assertFalse(self.provider._tool_call(7, "angelo_inspect_scene", {}, first)["isError"])   # Retry.
            self.assertEqual((boundary._served, direct.runs), ({"angelo_inspect_scene": [{}]}, 1))
            second = _Turn(owner, self.provider._connection)
            self.provider._active = second
            boundary.new_turn()
            self.assertTrue(self.provider._tool_call(7, "angelo_inspect_scene", {}, second)["isError"])   # Replay.
            self.assertEqual(boundary._served, {})
        finally:
            self.provider._active = self.provider._direct = None
            first.delivery.close()

    def test_a_listener_of_another_process_binds_no_turn(self):
        session, agent, owner = self.connected()
        turn = _Turn(owner, self.provider._connection)
        self.provider._active = turn
        try:
            self.assertIs(self.provider._tool_turn(self.provider._tools), turn)
            self.assertIsNone(self.provider._tool_turn(object()))   # An ended process's server.
        finally:
            self.provider._active = None
            turn.delivery.close()

    def test_the_turns_queued_work_closes_with_the_prompts_answer_hook(self):
        # The reader runs the hook before any waiter wakes (WriteAdmission); here: the prompt's hook is what closes
        # the turn's delivery owner, while the turn is still running and its thread has not returned.
        session, agent, owner = self.connected()
        connection, hooks, states = self.provider._connection, [], []
        send = connection.send

        def spy(method, params, on_answer=None):
            if method == "session/prompt":
                hooks.append(on_answer)
            return send(method, params, on_answer=on_answer)

        def turn(agent, session, params, reply):
            delivery = self.provider._active.delivery
            states.append(delivery.current())
            hooks[0](None)
            states.append(delivery.current())
            reply({"stopReason": "end_turn"})
        agent.turn = turn
        with patch.object(connection, "send", spy):
            self.provider._turn(session, "Go", owner=owner)
        self.assertEqual(states, [True, False])

    def test_a_missing_level_keeps_the_runtime_through_the_controller(self):
        self.launcher.options["models"] = carbon_options(thinking=("medium", "high"))
        self.context.turn_options = clean_options({"effort": "medium"})
        session, agent, owner = self.connected()
        self.context.turn_options = clean_options({"effort": "low"})
        with self.assertRaises(RpcError) as raised:
            self.provider._turn(session, "Go", owner=owner)
        self.assertIs(raised.exception.keep_runtime, True)

    def test_while_work_runs_the_machine_policy_is_read_again_at_most_every_interval(self):
        self.connected()
        managed_policy.load.reset_mock()
        antigravity_provider._policy_read[0] = 0.0
        antigravity_provider.end_ineligible()
        antigravity_provider.end_ineligible()
        self.assertEqual(managed_policy.load.call_count, gemini.LOADS)   # One checked read.
        self.provider.close()
        managed_policy.load.reset_mock()
        antigravity_provider._policy_read[0] = 0.0
        self.assertEqual(antigravity_provider.end_ineligible(), 0)
        managed_policy.load.assert_not_called()   # Nothing runs: nothing is read.

    def test_an_initialize_error_never_reaches_the_chat_in_the_agents_words(self):
        original = self.launcher.__call__

        home = str(homes.home(self.directory, self.identity))

        def launch(command, **kwargs):
            agent = original(command, **kwargs)
            if agent.home == home:   # The session's process; its isolation probes answer as usual.
                agent._on_initialize = lambda i, params: agent._error(i, -32603, "quota of a@example.com")
            return agent
        with patch("angelo_agent.cli_runtime.launch", launch), self.assertRaises(RpcError) as raised:
            self.provider.connect()
        self.assertEqual(raised.exception.i18n[0], gemini.PROTOCOL)
        self.assertNotIn("example.com", str(raised.exception))


class FeedVisibility(unittest.TestCase):
    def test_the_canvas_and_its_fallback_hide_a_feed_disabled_record_alike(self):
        store = SimpleNamespace(records={"a": {"mode": gemini.MODE}, "b": {"mode": "claude_subscription"}})
        ui = SimpleNamespace(state_directory=lambda: "/state")
        for shown in (True, False):
            with self.subTest(shown=shown), patch.object(providers_page_model, "enabled_in_feed", return_value=shown):
                modes = [r["mode"] for r in providers_page_model.visible_records(ui, store)]
                self.assertEqual(modes, [gemini.MODE, "claude_subscription"] if shown else ["claude_subscription"])


def setUpModule():   # This computer's own policy sources are never these tests' (antigravity_fixtures).
    global _restore_policy_sources
    from antigravity_fixtures import isolate_policy_sources
    _restore_policy_sources = isolate_policy_sources()


def tearDownModule():
    _restore_policy_sources()


if __name__ == "__main__":
    unittest.main()
