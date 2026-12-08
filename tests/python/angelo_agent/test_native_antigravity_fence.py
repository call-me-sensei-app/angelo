# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Gemini subscription across Angelo processes and attempts (doc/angelo/ai_providers.rst, "Gemini subscription"):
the connection's fence held by another process, revocation of exactly the generation that was checked, a retry note
that can't be read, calls correlated with their own turn and arguments, full configuration lists, Carbon by its id,
callbacks of a retired process, a writer that can't start, ownership checked before a call claims credit, the
thinking level a session never verified, the policy read fresh at admission and publication, the sign-in lock never
held across a Cancel callback, and a sweep limited to the generations its note lists. Nothing starts Angelo or the
CLI; one test starts a plain Python child that holds an OS lock."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import json
import os
import subprocess
import sys
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import host_waits
from fake_acp_agent import Credentials, FakeAgent, carbon_options
from antigravity_fixtures import Accounts, Context, Direct
from angelo_agent import antigravity_home as homes
from angelo_agent import antigravity_rpc as rpc
from angelo_agent import antigravity_signin, managed_policy
from angelo_agent import gemini_subscription as gemini
from angelo_agent import policy_cache
from angelo_agent.antigravity_provider import AntigravityProvider
from angelo_agent.antigravity_rpc import AcpConnection, AcpEnded
from angelo_agent.antigravity_session import Boundary, carbon_choice
from angelo_agent.antigravity_turns import _Turn
from angelo_agent.chat_settings import clean_options
from angelo_agent.claude_transport import ClaudeRequest
from angelo_agent.protocol import RpcError
from angelo_agent.storage import private_profile

NAMES = ["angelo_inspect_scene", "angelo_scene_verify"]
HOLDER = """
import os, sys
path = sys.argv[1]
handle = open(path, "a+b")
if os.name == "nt":
    import msvcrt
    handle.seek(0)
    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
else:
    import fcntl
    fcntl.flock(handle, fcntl.LOCK_EX)
print("held", flush=True)
sys.stdin.readline()
"""


REAL_LOAD = managed_policy.load   # Before any fixture replaces it (``antigravity_fixtures.Accounts``).

class Fence(Accounts):
    def test_another_process_holding_the_fence_holds_back_the_marks_publication(self):
        self.sign_in()
        generation, _home = homes.new_home(self.directory, self.identity)   # Made first: it takes the fence too.
        family = Path(private_profile(Path(self.directory) / homes.FAMILY))
        child = subprocess.Popen([sys.executable, "-I", "-c", HOLDER, str(family / ("%s.lock" % self.identity))],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.wait, host_waits.CAP_S)
        self.addCleanup(child.stdin.close)
        self.assertEqual(child.stdout.readline().strip(), "held")
        written = []
        thread = threading.Thread(target=lambda: written.append(
            homes.write_mark(self.directory, self.identity, generation)), daemon=True)
        thread.start()
        thread.join(0.3)   # window: another Angelo holds the fence, so the mark must not be written yet
        self.assertEqual(written, [])
        child.stdin.write("\n")
        child.stdin.flush()
        thread.join(host_waits.CAP_S)
        self.assertEqual(homes.generation(self.directory, self.identity), generation)

    def test_the_fence_is_reentrant_on_its_own_thread(self):
        with homes.fence(self.directory, self.identity), homes.fence(self.directory, self.identity):
            self.sign_in()   # Publication takes the fence again inside: it never waits on itself.
        self.assertTrue(antigravity_signin.signed_in_here(self.directory, self.identity))


class Revocation(Accounts):
    def test_a_check_of_one_generation_never_revokes_a_newer_one(self):
        self.sign_in()
        checked = homes.generation(self.directory, self.identity)
        newer, _home = homes.new_home(self.directory, self.identity)
        homes.write_mark(self.directory, self.identity, newer)   # Another Angelo signed in meanwhile.
        antigravity_signin.invalidate(self.directory, self.identity, checked)
        self.assertEqual(homes.generation(self.directory, self.identity), newer)
        self.assertNotIn(checked, homes.generations(self.directory, self.identity))   # Gone: nothing to refuse.

    def test_a_generation_whose_mark_cannot_go_is_refused_anyway(self):
        self.sign_in()
        checked = homes.generation(self.directory, self.identity)
        with patch.object(homes, "forget_mark", return_value=False), patch.object(homes, "_remove",
                                                                                   return_value=False):
            antigravity_signin.invalidate(self.directory, self.identity, checked)
        self.assertIsNone(homes.read_mark(self.directory, self.identity))   # Its mark is still there: refused.

    def test_an_unreadable_note_never_lets_a_revocation_remove_a_newer_mark(self):
        self.sign_in()
        older = homes.generation(self.directory, self.identity)
        self.sign_in()
        newer = homes.generation(self.directory, self.identity)
        family = Path(private_profile(Path(self.directory) / homes.FAMILY))
        (family / ("%s.retry" % self.identity)).write_bytes(b"{not json")
        antigravity_signin.invalidate(self.directory, self.identity, older)
        self.assertEqual(homes._raw_mark(self.directory, self.identity)["generation"], newer)

    def test_a_policy_source_that_cannot_be_read_refuses(self):
        self.addCleanup(policy_cache.reset)
        policy = Path(self.directory) / "policy.json"
        policy.write_bytes(b"{not json")
        with patch.dict(os.environ, {"ANGELO_POLICY_FILE": str(policy)}), \
                patch.object(managed_policy, "load", REAL_LOAD):   # The fixture's stub reads no file at all.
            self.assertEqual(gemini.eligibility(fresh_policy=True), gemini.INDIVIDUAL_ONLY)
            self.assertEqual(gemini.eligibility(), gemini.INDIVIDUAL_ONLY)   # Until a fresh read says otherwise.
        self.assertIsNone(gemini.eligibility(fresh_policy=True))

    def test_a_note_that_cannot_be_read_refuses_every_generation(self):
        self.sign_in()
        family = Path(private_profile(Path(self.directory) / homes.FAMILY))
        (family / ("%s.retry" % self.identity)).write_bytes(b"{not json")
        self.assertIsNone(homes.read_mark(self.directory, self.identity))
        (family / ("%s.retry" % self.identity)).write_bytes(json.dumps({"generations": []}).encode())
        self.assertIsNotNone(homes.read_mark(self.directory, self.identity))

    def test_a_sweep_removes_only_the_generations_its_note_lists(self):
        self.sign_in()
        listed = homes.generation(self.directory, self.identity)
        with patch.object(homes, "_remove", return_value=False):
            homes.retire(self.directory, self.identity)   # The whole folder could not go: "all" plus what it held.
        later, _home = homes.new_home(self.directory, self.identity)   # A sign-in made since, by another Angelo.
        homes.sweep(self.directory)
        left = homes.generations(self.directory, self.identity)
        self.assertNotIn(listed, left)
        self.assertIn(later, left)


class AuditRaces(Accounts):
    """The 2.2.0 audit's two sign-in-state races (audit-1201 #295), reproduced as it describes them."""

    def test_a_stale_status_check_never_invalidates_a_sign_in_made_during_it(self):
        self.sign_in()
        real, during = antigravity_signin.Launch.signed_in, []

        def signed_in(launch):
            if not launch.sign_in and not during:   # The old generation's check is running...
                during.append(True)
                self.sign_in()                      # ...when a new sign-in completes.
                return False                        # Then the old check fails.
            return real(launch)
        with patch.object(antigravity_signin.Launch, "signed_in", signed_in):
            antigravity_signin.status(self.settings, self.directory)
        newer = homes.binding(self.directory, self.identity)
        self.assertIsNotNone(newer)   # The newer mark and its home survive the stale check.
        self.assertTrue(antigravity_signin.signed_in_here(self.directory, self.identity))

    def test_revoking_an_older_generation_leaves_the_newer_ones_session_running(self):
        self.sign_in()
        older = homes.generation(self.directory, self.identity)
        self.sign_in()
        provider = AntigravityProvider(Context(self.directory, self.identity),
                                       {"connection_id": self.identity, "auth_directory": self.directory})
        self.addCleanup(provider.close)
        provider.connect()
        antigravity_signin.invalidate(self.directory, self.identity, older)
        self.assertTrue(provider.has_warm_runtime())
        antigravity_signin.invalidate(self.directory, self.identity, provider.generation())
        self.assertFalse(provider.running())

    def test_a_deferred_cleanup_then_a_successful_sign_in_keeps_the_new_one(self):
        self.sign_in()
        old = homes.generation(self.directory, self.identity)
        with patch.object(homes, "_remove", return_value=False):   # Windows: a file held open blocks removal.
            homes.retire(self.directory, self.identity)              # A broad cleanup request is written down.
        self.sign_in()   # A later sign-in succeeds.
        new = homes.generation(self.directory, self.identity)
        with patch.object(homes, "_remove", return_value=False):
            homes.sweep(self.directory)   # Still blocked: nothing of the new one is touched.
        homes.sweep(self.directory)       # Unblocked: only the old generation goes.
        self.assertEqual(homes.generation(self.directory, self.identity), new)
        self.assertEqual(homes.generations(self.directory, self.identity), [new])
        self.assertNotEqual(old, new)
        self.assertTrue(antigravity_signin.signed_in_here(self.directory, self.identity))


class StatedLimits(Accounts):
    """The two corners the 2.2.0 coordinator accepted as stated limits (doc "Known limits"), and what the person sees."""

    def test_e1_a_revocation_only_this_angelo_could_record_says_so_and_what_to_do(self):
        self.sign_in()
        credentials_gone = self.credentials.signed.clear   # The status check finds the home signed out...
        credentials_gone()
        with patch.object(homes, "_staged_write", side_effect=OSError("held")), \
                patch.object(homes, "forget_mark", return_value=False), \
                patch.object(homes, "_remove", return_value=False):   # ...and nothing can be changed on disk.
            with self.assertRaises(RpcError) as raised:
                antigravity_signin.status(self.settings, self.directory)
        self.assertEqual(raised.exception.i18n[0], gemini.REVOKE_NOT_SAVED)
        self.assertIsNone(homes.read_mark(self.directory, self.identity))   # This Angelo refuses it anyway.

    def test_e2_the_sign_in_whose_home_another_angelo_removed_says_to_try_again(self):
        from angelo_agent import authentication
        real = antigravity_signin.Launch.signed_out_exactly

        def removed_meanwhile(launch):
            answer = real(launch)
            if launch.sign_in:   # Another Angelo's sign-in of the same connection retires this one's home.
                homes.retire(self.directory, self.identity, [launch.home.name])
            return answer
        with patch.object(antigravity_signin.Launch, "signed_out_exactly", removed_meanwhile):
            text, logged_in = authentication.gemini_exchange(self.settings, self.directory, True)
        self.assertEqual((getattr(text, "template", None) or str(text), logged_in),
                         (gemini.SIGN_IN_FAILED, False))
        self.assertFalse(antigravity_signin.signed_in_here(self.directory, self.identity))


class Correlation(unittest.TestCase):
    def watch(self):
        self.violations = []
        return Boundary(NAMES, "angelo", on_violation=lambda reason, fields: self.violations.append(reason))

    def report(self, watch, identity, status=None, **fields):
        update = dict({"sessionUpdate": "tool_call", "toolCallId": identity, "title": "angelo_inspect_scene",
                       "kind": "other", "name": "mcp_angelo_angelo_inspect_scene"}, **fields)   # The CLI's name.
        if status:
            update["status"] = status
        watch.update(update)

    def test_a_call_first_reported_in_an_earlier_turn_never_takes_this_turns_credit(self):
        watch = self.watch()
        watch.new_turn()
        self.report(watch, "a", "pending")
        watch.new_turn()
        watch.served("angelo_inspect_scene", {})
        self.report(watch, "a", "completed")
        self.assertEqual(self.violations, [gemini.NATIVE_TOOL_RAN])

    def test_a_completion_whose_arguments_differ_from_every_admitted_call_is_not_angelos(self):
        watch = self.watch()
        watch.new_turn()
        watch.served("angelo_inspect_scene", {"detail": 1})
        self.report(watch, "b", "completed", rawInput={"detail": 2})
        self.assertEqual(self.violations, [gemini.NATIVE_TOOL_RAN])
        watch = self.watch()
        watch.new_turn()
        watch.served("angelo_inspect_scene", {"detail": 1})
        self.report(watch, "b", "completed", rawInput={"detail": 1})
        self.assertEqual(self.violations, [])

    def test_reported_arguments_of_any_type_must_match_and_stay_the_same(self):
        watch = self.watch()
        watch.new_turn()
        watch.served("angelo_inspect_scene", {})
        self.report(watch, "c", "completed", rawInput=["different"])   # Not an object, still not those arguments.
        self.assertEqual(self.violations, [gemini.NATIVE_TOOL_RAN])
        watch = self.watch()
        watch.new_turn()
        watch.served("angelo_inspect_scene", {"detail": 1})
        self.report(watch, "c", "completed", rawInput={"detail": 1})
        watch.update({"sessionUpdate": "tool_call_update", "toolCallId": "c", "rawInput": {"detail": 2}})
        self.assertEqual(self.violations, [gemini.NATIVE_TOOL_RAN])   # A credited call that changes its arguments.

    def test_only_thinking_completes_without_being_angelos(self):
        watch = self.watch()
        watch.update({"sessionUpdate": "tool_call", "toolCallId": "m", "kind": "switch_mode", "status": "completed"})
        self.assertEqual(self.violations, [gemini.NATIVE_TOOL_RAN])

    def test_a_mode_that_first_appears_in_an_update_must_hold_the_default(self):
        watch = self.watch()
        watch.observe([{"id": "model", "category": "model", "currentValue": "gemini-4-carbon"}])
        watch.observe([{"id": "model", "category": "model", "currentValue": "gemini-4-carbon"},
                       {"id": "mode", "category": "mode", "currentValue": "auto"}])   # Added before settlement.
        self.assertFalse(watch.settle({"model": "gemini-4-carbon"}))

    def test_a_full_list_without_the_model_option_is_not_kept(self):
        watch = self.watch()
        watch.observe([{"id": "model", "currentValue": "gemini-4-carbon"}, {"id": "mode", "currentValue": "default"}])
        watch.observe([{"id": "mode", "currentValue": "default"}])   # The model option is gone.
        self.assertFalse(watch.settle({"model": "gemini-4-carbon"}))

    def test_a_carbon_name_on_another_models_id_is_not_carbon(self):
        option = {"id": "model", "type": "select", "options": [{"value": "gemini-4-neon", "name": "Gemini 4 Carbon"},
                                                              {"value": "gemini-4-flash", "name": "Flash"}]}
        self.assertIsNone(carbon_choice(option))
        option["options"][0]["value"] = "models/gemini-4-neon"   # A qualified id is that model too.
        self.assertIsNone(carbon_choice(option))
        option["options"][0]["value"] = "m-7"   # An opaque alias may be named Carbon.
        self.assertEqual(carbon_choice(option)["value"], "m-7")
        option["options"][0]["value"] = "models/gemini-4-carbon"   # Carbon by its own id, qualified.
        self.assertEqual(carbon_choice(option)["value"], "models/gemini-4-carbon")


class WriterStart(unittest.TestCase):
    def test_a_write_that_cannot_get_its_thread_settles_as_never_written(self):
        fake = FakeAgent(Credentials(), {"HOME": "/h"})
        real = threading.Thread

        class NoWriter(real):
            def start(self):
                if self.name == "AngeloAcpWrite":
                    raise RuntimeError("can't start new thread")
                return super().start()
        with patch.object(rpc.threading, "Thread", NoWriter):
            connection = AcpConnection(fake).start()
            self.addCleanup(connection.close)
            ticket = connection.send("initialize", {})
            self.assertFalse(connection.wait_sent(ticket, host_waits.CAP_S))
            with self.assertRaises(AcpEnded) as raised:
                connection.wait(ticket, host_waits.CAP_S)
        self.assertIs(raised.exception.written, False)


class EarlyAnswer(unittest.TestCase):
    def test_an_answer_to_a_request_not_yet_written_ends_the_connection_and_settles_it(self):
        fake = FakeAgent(Credentials(), {"HOME": "/h"})
        fake.stdin.block = threading.Event()
        self.addCleanup(fake.stdin.block.set)
        connection = AcpConnection(fake).start()
        self.addCleanup(connection.close)
        first = connection.send("initialize", {})
        host_waits.until(lambda: first.waiter.written, what="the first write beginning")
        queued = connection.send("session/new", {})
        fake._result(queued.identity, {})   # Answered while it is still queued behind the blocked write.
        self.assertFalse(connection.wait_sent(queued, host_waits.CAP_S))
        with self.assertRaises(AcpEnded) as raised:
            connection.wait(queued, host_waits.CAP_S)
        self.assertEqual((raised.exception.reason, raised.exception.written), (rpc.MALFORMED, False))


class ProviderOwnership(Accounts):
    def setUp(self):
        super().setUp()
        self.sign_in()
        self.launcher.agents.clear()
        self.context = Context(self.directory, self.identity)
        self.provider = AntigravityProvider(self.context, self.context.settings)
        self.addCleanup(self.provider.close)

    def connected(self):
        return self.provider.connect(), ClaudeRequest(self.context)

    def test_a_call_after_its_turns_final_answer_claims_nothing(self):
        session, owner = self.connected()
        self.provider._direct = Direct(owner)
        turn = _Turn(owner, self.provider._connection)
        self.provider._active = turn
        try:
            self.provider._boundary.new_turn()
            turn.delivery.close()   # The final answer was read; the waiting thread has not run yet.
            self.assertTrue(self.provider._tool_call(9, "angelo_inspect_scene", {}, turn)["isError"])
            self.assertEqual((self.provider._boundary._served, self.provider._seen_calls), ({}, {}))
        finally:
            self.provider._active = self.provider._direct = None

    def test_a_late_http_call_after_its_turns_final_answer_is_refused_through_the_real_server(self):
        session, owner = self.connected()
        self.provider._direct = Direct(owner)
        turn = _Turn(owner, self.provider._connection)
        self.provider._active = turn
        try:
            self.provider._boundary.new_turn()
            self.provider._end_delivery(turn)   # The final answer was read; the request's body is still coming.
            server = self.provider._tools
            body = json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                               "params": {"name": "angelo_inspect_scene", "arguments": {}}}).encode()
            request = urllib.request.Request(server.descriptor()["url"], data=body, method="POST", headers={
                "Authorization": "Bearer " + server.token, "Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=host_waits.CAP_S) as answer:
                result = json.loads(answer.read())["result"]
            self.assertTrue(result["isError"])
            self.assertEqual((self.provider._boundary._served, self.provider._seen_calls), ({}, {}))
        finally:
            self.provider._active = self.provider._direct = None

    def test_a_retired_processs_callbacks_reach_nothing(self):
        session, owner = self.connected()
        boundary = self.provider._boundary
        boundary.update = Mock()
        retired = object()
        self.provider._notification("session/update", {"sessionId": session, "update": {
            "sessionUpdate": "tool_call", "toolCallId": "x", "kind": "execute", "status": "completed"}}, retired)
        boundary.update.assert_not_called()
        answer = self.provider._request("session/request_permission", {"options": []}, retired)
        self.assertEqual(answer, ("result", {"outcome": {"outcome": "cancelled"}}))

    def test_a_session_is_never_warm_before_its_second_isolation_check(self):
        seen, real = [], AntigravityProvider._isolated_or_refuse

        def check(provider, *args):
            seen.append(provider._session)
            return real(provider, *args)
        with patch.object(AntigravityProvider, "_isolated_or_refuse", check):
            session, _owner = self.connected()
        self.assertEqual(seen, [None, None])   # Published only after both checks, under the fence.
        self.assertEqual(self.provider._session, session)

    def test_a_level_the_session_never_verified_is_refused_when_chosen_later(self):
        self.launcher.options["models"] = carbon_options(thinking=None)
        session, owner = self.connected()   # No choice: the CLI's own level.
        self.context.turn_options = clean_options({"effort": "high"})   # Now chosen, the same computed level.
        with self.assertRaises(RpcError) as raised:
            self.provider._turn(session, "Go", owner=owner)
        self.assertEqual((raised.exception.i18n[0], raised.exception.keep_runtime), (gemini.EFFORT_UNAVAILABLE, True))

    def test_a_policy_added_while_idle_refuses_the_next_launch_before_any_process(self):
        def fresh_only(fresh_policy=False, **_kwargs):
            return gemini.INDIVIDUAL_ONLY if fresh_policy else None
        with patch.object(gemini, "eligibility", side_effect=fresh_only), self.assertRaises(RpcError):
            self.provider.connect()
        self.assertEqual(self.launcher.agents, [])


class SignInLocks(Accounts):
    def test_no_cancel_callback_runs_under_the_sign_in_lock(self):
        held = []

        def cancelled():
            held.append(antigravity_signin._lock.locked())
            return False
        antigravity_signin.sign_in(self.settings, self.directory, cancelled)
        self.assertTrue(held)
        self.assertNotIn(True, held)

    def test_publication_never_waits_for_the_fence_holding_the_sign_in_lock(self):
        held, real = [], homes.fence

        def fence(state_dir, connection_id):   # Only a fence this thread doesn't hold yet can wait.
            waits = (str(state_dir), str(connection_id)) not in getattr(homes._held, "keys", set())
            held.append(waits and antigravity_signin._lock.locked())
            return real(state_dir, connection_id)
        with patch.object(homes, "fence", fence):
            self.sign_in()
        self.assertTrue(held)
        self.assertNotIn(True, held)

    def test_a_cancel_before_the_browser_request_is_queued_keeps_the_browser_closed(self):
        real = antigravity_signin.Launch.signed_out_exactly

        def then_cancel(launch):
            answer = real(launch)
            if launch.sign_in:
                antigravity_signin.end_attempts(self.identity)   # Cancel lands right before authenticate.
            return answer
        with patch.object(antigravity_signin.Launch, "signed_out_exactly", then_cancel), self.assertRaises(RpcError):
            self.sign_in()
        self.assertEqual(self.credentials.authenticated, [])

    def test_a_policy_that_cannot_be_read_at_publication_refuses_the_mark(self):
        def load(**_readers):   # Each fresh read (``gemini_subscription._checked_read``).
            if self.credentials.authenticated:   # After the browser sign-in: the policy can no longer be read.
                raise OSError("unreadable policy")
            return managed_policy.Policy()
        self.addCleanup(policy_cache.reset)
        with patch.object(managed_policy, "load", side_effect=load), self.assertRaises(RpcError):
            self.sign_in()
        self.assertFalse(antigravity_signin.signed_in_here(self.directory, self.identity))


def setUpModule():   # This computer's own policy sources are never these tests' (antigravity_fixtures).
    global _restore_policy_sources
    from antigravity_fixtures import isolate_policy_sources
    _restore_policy_sources = isolate_policy_sources()


def tearDownModule():
    _restore_policy_sources()


if __name__ == "__main__":
    unittest.main()
