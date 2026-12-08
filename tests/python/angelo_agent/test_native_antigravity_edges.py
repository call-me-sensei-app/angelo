# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Gemini subscription's interleavings, each driven with a barrier (doc/angelo/ai_providers.rst, "Gemini
subscription"): a tool call whose headers are bound before the turn's final answer and whose body arrives after it,
a sign-in made inside a sweep's empty-folder window, a folder that can't be listed, a policy source whose presence
can't be confirmed, option lists that change after settlement, explicit null arguments, a revocation racing a
reconnect, sign-out, and a process that exits before its session is published. Nothing starts Angelo or the CLI."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import host_waits
from antigravity_fixtures import Accounts, Context, Direct
from angelo_agent import antigravity_home as homes
from angelo_agent import antigravity_signin
from angelo_agent import gemini_subscription as gemini
from angelo_agent import policy_cache
from angelo_agent.antigravity_provider import AntigravityProvider
from angelo_agent.antigravity_session import Boundary
from angelo_agent.antigravity_turns import _Turn
from angelo_agent.claude_transport import ClaudeRequest
from angelo_agent.protocol import TransportClosed

NAMES = ["angelo_inspect_scene"]
WELCOME_MODULES = ("angelo_agent.chat_welcome", "angelo_agent.quick_connect")


class Provider(Accounts):
    def setUp(self):
        super().setUp()
        self.sign_in()
        self.launcher.agents.clear()
        self.context = Context(self.directory, self.identity)
        self.provider = AntigravityProvider(self.context, self.context.settings)
        self.addCleanup(self.provider.close)

    def test_a_call_bound_before_the_final_answer_whose_body_comes_after_it_is_refused(self):
        # The production prompt path: the CLI binds an HTTP tool call, then answers the prompt (the reader runs the
        # prompt's own hook, which closes the turn's delivery), and only then sends the call's body.
        session, owner = self.provider.connect(), ClaudeRequest(self.context)
        home = str(homes.home(self.directory, self.identity))
        agent = [a for a in self.launcher.agents if a.home == home][-1]
        self.provider._direct = Direct(owner)
        server = self.provider._tools
        bound, real, closers, results, bindings = threading.Event(), server._admit, [], [], []
        checked = threading.Event()   # The late response was read: only then may the prompt's waiter wake.

        def admit(own):   # The server's own binding, as each request arrives (before its body).
            answer = real(own)
            bindings.append((answer, self.provider._active))
            bound.set()
            return answer
        server._admit = admit
        connection, real_wait = self.provider._connection, self.provider._connection.wait

        def wait(ticket, seconds):   # _turn's ``finally`` (which also closes delivery) can't run first.
            self.assertTrue(checked.wait(host_waits.CAP_S), "the late response was read before the prompt ended")
            return real_wait(ticket, seconds)
        connection.wait = wait
        real_end = self.provider._end_delivery

        def end_delivery(turn):
            closers.append(threading.current_thread().name)
            return real_end(turn)
        self.provider._end_delivery = end_delivery

        def turn(agent, session_id, params, reply):
            try:
                delivery = self.provider._active.delivery
                body = json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                   "params": {"name": "angelo_inspect_scene", "arguments": {}}}).encode()
                head = ("POST %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: Bearer %s\r\n"
                        "Content-Type: application/json\r\nContent-Length: %d\r\n\r\n"
                        % (server.path, server.port, server.token, len(body))).encode()
                with socket.create_connection(("127.0.0.1", server.port), timeout=host_waits.CAP_S) as sock:
                    sock.sendall(head)
                    self.assertTrue(bound.wait(host_waits.CAP_S), "the headers were bound")
                    (turn_bound, active), = bindings
                    self.assertIsNotNone(turn_bound)
                    self.assertIs(turn_bound, active)   # Bound to the exact turn running, before its final answer.
                    reply({"stopReason": "end_turn"})   # The final answer, read by the reader.
                    host_waits.until(lambda: not delivery.current(), what="delivery closing on the final answer")
                    sock.sendall(body)
                    data = b""
                    while b"\r\n\r\n" not in data or not data.rstrip().endswith(b"}"):
                        chunk = sock.recv(65536)
                        if not chunk:
                            break
                        data += chunk
                results.append(json.loads(data.split(b"\r\n\r\n", 1)[1])["result"])
            finally:   # Whatever happened here, the prompt's waiter is released.
                checked.set()
        agent.turn = turn
        try:
            self.provider._turn(session, "Go", owner=owner)
            host_waits.until(lambda: results, what="the late call's answer")
        finally:
            self.provider._direct = None
        self.assertTrue(results[0]["isError"])
        self.assertEqual(closers[:1], ["AngeloAcpReader"])   # The prompt's own hook, on the reader's thread.
        self.assertEqual((self.provider._boundary._served, self.provider._seen_calls), ({}, {}))

    def test_a_prompt_queues_only_through_the_boundary_of_the_connection_it_validated(self):
        # r9: a close that detaches the boundary right after the prompt's ownership check, with a check that failed
        # meanwhile, must not let the prompt queue unguarded on that transport.
        session, owner = self.provider.connect(), ClaudeRequest(self.context)
        boundary, real_current, prompts = self.provider._boundary, self.provider._current, []
        agent = [a for a in self.launcher.agents if a.home == str(homes.home(self.directory, self.identity))][-1]
        agent.turn = lambda agent, session_id, params, reply: (prompts.append(params), reply({"stopReason": "end_turn"}))

        def current(own, connection=None):
            answer = real_current(own, connection)
            if connection is not None and self.provider._active is None:   # The queueing check (_turn_request).
                self.provider._boundary = None   # The close's detach, under the same lock, right after the check...
                boundary._broken = True          # ...after a check of this connection failed.
            return answer
        with patch.object(self.provider, "_current", current), self.assertRaises(Exception) as raised:
            self.provider._turn(session, "Go", owner=owner)
        self.assertEqual(str(raised.exception), gemini.NOT_KEPT)
        self.assertEqual(prompts, [])

    def test_a_stale_revocation_never_closes_a_process_serving_a_newer_generation(self):
        self.provider.connect()
        current, other = self.provider.generation(), "0" * 32
        self.provider.close(other)   # Another generation's revocation, decided under the lock.
        self.assertNotEqual(current, other)
        self.assertTrue(self.provider.running())
        self.provider.close(current)
        self.assertFalse(self.provider.running())

    def test_sign_out_ends_every_session_of_the_connection(self):
        self.provider.connect()
        antigravity_signin.sign_out(self.settings, self.directory)
        self.assertFalse(self.provider.running())

    def test_a_process_that_exits_during_the_last_check_is_never_published(self):
        real = AntigravityProvider._isolated_or_refuse
        calls = []

        def check(provider, *args):
            calls.append(1)
            answer = real(provider, *args)
            if len(calls) == 2:   # The second check: the session's process exits meanwhile.
                provider._connection.process.terminate()
                host_waits.until(lambda: not provider._connection.alive(), what="the process ending")
            return answer
        with patch.object(AntigravityProvider, "_isolated_or_refuse", check), self.assertRaises(TransportClosed):
            self.provider.connect()
        self.assertNotIn("native_session", [kind for kind, _ in self.context.events])


class Homes(Accounts):
    def test_a_sign_in_made_inside_the_sweeps_empty_folder_window_survives(self):
        self.sign_in()
        old = homes.generation(self.directory, self.identity)
        with patch.object(homes, "_remove", return_value=False):
            homes.retire(self.directory, self.identity)   # A broad cleanup request, written down.
        homes._remove(Path(homes.connection_folder(self.directory, self.identity)) / old)   # Its generation goes.
        made, real, fence, arrived = [], homes._remove, homes.fence, threading.Event()

        def contender_fence(state_dir, connection_id):   # The new sign-in has reached the fence (and waits there).
            if made and threading.current_thread() is made[0]:
                arrived.set()
            return fence(state_dir, connection_id)

        def remove(path):
            if Path(path).name == self.identity and not made:   # Removing the empty parent: a new sign-in starts.
                worker = threading.Thread(target=lambda: made.append(homes.new_home(self.directory, self.identity)),
                                          daemon=True)
                made.append(worker)
                worker.start()
                self.assertTrue(arrived.wait(host_waits.CAP_S))   # At the fence before the parent goes.
            return real(path)
        with patch.object(homes, "_remove", remove), patch.object(homes, "fence", contender_fence):
            homes.sweep(self.directory)
        made[0].join(host_waits.CAP_S)   # It waited for the sweep's fence, then made its home.
        generation, _home = made[1]
        self.assertIn(generation, homes.generations(self.directory, self.identity))

    def test_a_folder_that_cannot_be_listed_keeps_its_note_and_its_parent(self):
        self.sign_in()
        with patch.object(homes, "_remove", return_value=False):
            homes.retire(self.directory, self.identity)
        with patch.object(homes, "_names", return_value=None):
            homes.sweep(self.directory)
        self.assertTrue(Path(homes.connection_folder(self.directory, self.identity)).is_dir())
        self.assertTrue(homes._read_note(self.directory, self.identity)["all"])


    def test_a_fence_that_cannot_be_taken_never_reads_as_the_mark_gone(self):
        from contextlib import contextmanager
        self.sign_in()
        generation = homes.generation(self.directory, self.identity)

        @contextmanager
        def unopenable(*_args):   # Its lock file's folder is missing: FileNotFoundError, as from an absent mark.
            raise FileNotFoundError(2, "No such file or directory")
            yield
        with patch.object(homes, "fence", unopenable):
            self.assertFalse(homes.forget_mark(self.directory, self.identity, generation))
            self.assertFalse(homes.forget_mark(self.directory, self.identity))
            with patch.object(homes, "refuse", return_value=False):   # The note couldn't be written either.
                self.assertFalse(antigravity_signin._withdraw(self.identity, self.directory, generation))
        self.assertEqual(homes._raw_mark(self.directory, self.identity)["generation"], generation)
        self.assertTrue(homes.forget_mark(self.directory, self.identity, generation))   # Fence held: removed...
        self.assertTrue(homes.forget_mark(self.directory, self.identity, generation))   # ...and absent is gone.

    def test_a_retry_note_written_by_the_retirement_counts_without_reading_it_again(self):
        self.sign_in()
        generation = homes.generation(self.directory, self.identity)
        with patch.object(homes, "refuse", return_value=False), patch.object(homes, "forget_mark", return_value=False), \
                patch.object(homes, "_remove", return_value=False), \
                patch.object(antigravity_signin, "_note_names", return_value=False):   # A reader holds it now.
            self.assertTrue(antigravity_signin._withdraw(self.identity, self.directory, generation))
        self.assertIn(generation, homes._read_note(self.directory, self.identity)["generations"])


class StatedLimitPaths(Accounts):
    def test_an_unreadable_note_never_counts_a_revocation_as_recorded(self):
        self.sign_in()
        family = Path(homes._family_path(self.directory))
        (family / ("%s.retry" % self.identity)).write_bytes(b"{not json")
        self.assertFalse(homes.refuse(self.directory, self.identity, "a" * 32))

    def test_a_refused_generation_is_not_one_to_publish(self):
        self.sign_in()
        generation = homes.generation(self.directory, self.identity)
        self.assertTrue(homes.has_generation(self.directory, self.identity, generation))
        homes.refuse(self.directory, self.identity, generation)
        self.assertFalse(homes.has_generation(self.directory, self.identity, generation))

    def test_the_connect_card_shows_a_gemini_refusal_whole(self):
        import importlib
        import types
        bpy = types.ModuleType("bpy")   # The host has no Blender: just what quick_connect's module level needs.
        bpy.props = types.SimpleNamespace(IntProperty=lambda **_k: None, StringProperty=lambda **_k: None)
        bpy.types = types.SimpleNamespace(Operator=object)
        import host_file_modules
        kept = host_file_modules.kept_whole("quick_connect", report=lambda line: None)
        kept.__enter__()   # Imported here: every module it touched is put back as before, afterwards.
        self.addCleanup(kept.__exit__, None, None, None)
        with patch.dict(sys.modules, {"bpy": bpy, "bpy.props": bpy.props, "bpy.types": bpy.types}):
            quick_connect = importlib.import_module("angelo_agent.quick_connect")
        long = gemini.REVOKE_NOT_SAVED
        self.assertGreater(len(long), 160)
        self.assertEqual(gemini.own_refusal(long), long)
        self.assertIsNone(gemini.own_refusal("Some CLI error naming someone@example.com"))
        controller = SimpleNamespace(selection_models=[])
        catalogs = SimpleNamespace(errors={"r": long}, entries={})
        ui = SimpleNamespace(_controllers={"s": controller}, catalogs=lambda: catalogs,
                             choose_model_connection=lambda *a: None, connections=lambda: SimpleNamespace(records={}))
        item = {"session": "s", "bound": True, "record": "r", "created": False}
        quick_connect._bind(ui, item, {"id": "r", "mode": gemini.MODE})
        self.assertEqual((item["phase"], item["reason"]), ("failed", long))


class ConnectedChat(unittest.TestCase):
    """r9 MUST 1: the welcome's model card (``chat_welcome.model_card``) of a chat bound to a Gemini connection whose
    model list was refused. ``ui.model_catalog_notice`` joins errors under connection names, and another connection's
    models made the card "Choose a model": the sentence never reached the person whole."""

    @classmethod
    def setUpClass(cls):
        import importlib
        import types
        bpy = types.ModuleType("bpy")   # The host has no Blender: just what chat_welcome's imports need at load.
        bpy.types = SimpleNamespace(Operator=object)
        bpy.props = SimpleNamespace(StringProperty=lambda **_k: None, IntProperty=lambda **_k: None)
        fakes = {"bpy": bpy, "bpy.types": bpy.types, "bpy.props": bpy.props, "blf": SimpleNamespace(),
                 "gpu": SimpleNamespace(state=SimpleNamespace(blend_set=lambda mode: None))}
        from contextlib import ExitStack
        import host_file_modules
        cls.kept = ExitStack()   # Every product module the fakes' import touched is put back as before, afterwards.
        cls.kept.enter_context(host_file_modules.kept_whole("ConnectedChat", report=lambda line: None))
        with patch.dict(sys.modules, fakes):
            for name in WELCOME_MODULES:
                sys.modules.pop(name, None)
            cls.welcome = importlib.import_module("angelo_agent.chat_welcome")

    @classmethod
    def tearDownClass(cls):
        cls.kept.close()

    def card(self, errors, choices, models_error="", next_binding=None, loading=()):
        from angelo_agent.catalogs import ModelCatalogs
        catalog = ModelCatalogs(tempfile.gettempdir())
        catalog.errors.update(errors)
        catalog.loading.update(loading)
        records = [{"id": "g", "name": "Gemini"}, {"id": "o", "name": "Other"}]

        def notice(controller):   # As ui.model_catalog_notice joins them: under each connection's name.
            joined = [r["name"] + ": " + catalog.errors[r["id"]] for r in records if r["id"] in catalog.errors]
            from angelo_agent.chat_start_states import route_error
            return False, " · ".join(joined) or route_error(controller)
        controller = SimpleNamespace(selection_connection_id="g", selection_models=[], models_error=models_error,
                                     state={"options": {}}, models=[], selection_model="", _next_binding=next_binding,
                                     models_loading=False)
        ui = SimpleNamespace(connection_record=lambda c: {"id": "g", "method": "PERSONAL"}, catalogs=lambda: catalog,
                             model_catalog_notice=notice, model_choices=lambda c: list(choices))
        with patch("angelo_agent.chat_settings.selected_model", lambda c: None):
            return self.welcome.model_card(ui, controller, {"expanded": ()})

    def test_the_chats_own_refusal_shows_whole_even_when_another_connection_offers_models(self):
        for sentence in (gemini.NO_CARBON, gemini.REVOKE_NOT_SAVED):
            for choices in ([], [{"id": "m", "connection_id": "o"}]):
                card = self.card({"g": sentence, "o": "HTTP 500 from somewhere"}, choices)
                self.assertIsNotNone(card, (sentence, choices))
                self.assertEqual((card["body"], card["details"]), (sentence, None), choices)

    def test_the_chats_own_list_error_counts_too(self):
        card = self.card({}, [{"id": "m"}], models_error=gemini.NO_CARBON)
        self.assertEqual(card["body"], gemini.NO_CARBON)

    def test_a_list_error_of_the_route_being_left_is_not_the_next_connections(self):
        # r10: Gemini refused; the person picks another connection for the next request while its list loads.
        card = self.card({}, [], models_error=gemini.NO_CARBON, next_binding=("chatgpt", "o"))
        self.assertFalse(card and card["body"] == gemini.NO_CARBON)

    def test_choosing_another_connection_drops_the_list_error_of_the_one_left(self):
        import uuid
        from angelo_agent.controller import Controller
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        controller = Controller(folder.name)
        controller.set_document(("scratch", 1))
        controller.choose_connection(gemini.MODE, {"model": ""}, "", str(uuid.uuid4()), [], "")
        controller.models_error = gemini.NO_CARBON   # Gemini's list was refused.
        controller.choose_connection("claude_subscription", {"model": ""}, "", str(uuid.uuid4()), [], "")
        self.assertEqual(controller.models_error, "")

    def test_retry_shows_the_new_attempt_loading_not_the_last_refusal(self):
        # r11: Retry clears the catalog's copy and lists again; the chat's own copy of the refusal must not win.
        from angelo_agent import chat_start_states as states
        card = self.card({}, [], models_error=gemini.NO_CARBON, loading={"g"})
        self.assertEqual(card, states.model_card(states.LOADING))   # The new attempt, loading; no actions.
        self.assertEqual(card["actions"], ())

    def test_refresh_retires_the_last_attempts_error_in_the_shared_notice(self):
        # r12: Refresh models in the picker (same route) shows the new attempt, never the old refusal beside it.
        from angelo_agent import chat_start_states as states
        controller = SimpleNamespace(selection_connection_id="g", state={"connection_id": "g"}, _next_binding=None,
                                     models_loading=False, models_error=gemini.NO_CARBON)
        self.assertEqual(states.route_error(controller, {"g"}), "")
        self.assertEqual(states.route_error(controller), gemini.NO_CARBON)   # Not loading: the last attempt's.
        controller.models_loading = True   # Its own runtime lists again.
        self.assertEqual(states.route_error(controller), "")

    def test_the_notice_uses_the_shared_current_route_rule(self):
        import ast
        source = (HERE.parents[2] / "scripts/addons_core/angelo_agent/ui.py").read_text(encoding="utf-8")
        notice = next(node for node in ast.walk(ast.parse(source))
                      if isinstance(node, ast.FunctionDef) and node.name == "model_catalog_notice")
        calls = {ast.unparse(node.func) for node in ast.walk(notice) if isinstance(node, ast.Call)}
        self.assertIn("chat_start_states.route_error", calls)
        self.assertIn("chat_start_states.route_error(controller, catalog.loading)", ast.unparse(notice))
        self.assertNotIn("models_error", ast.unparse(notice))   # Never the raw copy, around the rule.

    def test_another_connections_refusal_or_a_provider_error_is_not_the_chats_own(self):
        card = self.card({"o": gemini.NO_CARBON}, [{"id": "m"}])   # Not the chat's connection: choose a model.
        self.assertNotEqual(card["body"], gemini.NO_CARBON)
        card = self.card({"g": "HTTP 500 from somewhere"}, [])
        self.assertIn("HTTP 500 from somewhere", card["details"])   # A provider's own text stays in Details.


class PolicyPresence(unittest.TestCase):
    def test_a_policy_file_whose_folder_cannot_be_searched_counts_as_unreadable(self):
        import builtins
        real = builtins.open

        def opening(path, *args, **kwargs):
            if str(path).endswith("policy.json"):
                raise PermissionError(13, "search denied")
            return real(path, *args, **kwargs)
        self.addCleanup(policy_cache.reset)
        with patch.dict(os.environ, {"ANGELO_POLICY_FILE": "/somewhere/policy.json"}), patch("builtins.open", opening):
            self.assertTrue(gemini._checked_read()[1])

    def test_a_policy_unreadable_only_during_the_reload_refuses_until_a_clean_read(self):
        from angelo_agent import managed_policy, remote_features
        from angelo_agent.team_view import AccountView
        folder = tempfile.mkdtemp(prefix="angelo policy ")
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        self.addCleanup(policy_cache.reset)
        self.addCleanup(managed_policy.reload)   # This machine's own policy again afterwards.
        policy = Path(folder) / "policy.json"
        policy.write_bytes(b"{}")
        real_load, real_read, during = managed_policy.load, managed_policy._read_json, []

        def load(**kwargs):   # The reload itself.
            during.append(True)
            try:
                return real_load(**kwargs)
            finally:
                during.pop()

        def read_json(path, failed=None, observe=None):   # Unreadable only during the reload; readable around it.
            if during and str(path) == str(policy):
                if failed is not None:
                    failed(path)
                if observe is not None:
                    observe(path, None, os.path.normcase(os.path.realpath(path)))
                return None
            return real_read(path, failed=failed, observe=observe)
        with patch.dict(os.environ, {"ANGELO_POLICY_FILE": str(policy)}), \
                patch.object(remote_features, "enabled", return_value=True), \
                patch.object(gemini, "_live_team", return_value=AccountView()):
            with patch.object(managed_policy, "load", load), patch.object(managed_policy, "_read_json", read_json):
                snapshot, unverified = gemini._checked_read()   # Every load completes: a snapshot, unverified.
                self.assertTrue(unverified)
                self.assertIsInstance(snapshot, managed_policy.Policy)
                self.assertEqual(gemini.eligibility(fresh_policy=True), gemini.INDIVIDUAL_ONLY)
            self.assertEqual(gemini.eligibility(), gemini.INDIVIDUAL_ONLY)   # Latched: "managed (unverified)".
            self.assertIsNone(gemini.eligibility(fresh_policy=True))         # A fully clean read confirms it.

    def test_a_registry_key_that_refuses_to_open_counts_as_unreadable(self):
        from angelo_agent import policy_windows

        def registry(error):
            def open_key(*_args):
                raise error
            return SimpleNamespace(HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2, KEY_READ=1, OpenKey=open_key,
                                   CloseKey=lambda key: None)
        for error, expected in ((PermissionError("denied"), ["HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER"]),
                                (FileNotFoundError("none"), [])):
            failed = []
            policy_windows.sources("SOFTWARE\\\\Policies", registry(error), failed.append)
            self.assertEqual(failed, expected)


class AfterSettlement(unittest.TestCase):
    def watch(self):
        self.violations = []
        return Boundary(NAMES, "angelo", on_violation=lambda reason, fields: self.violations.append(reason))

    def test_a_full_list_that_adds_an_unconfigured_mode_after_settlement_ends_it(self):
        watch = self.watch()
        watch.observe([{"id": "model", "category": "model", "currentValue": "gemini-4-carbon"}])
        self.assertTrue(watch.settle({"model": "gemini-4-carbon"}))
        watch.observe([{"id": "model", "category": "model", "currentValue": "gemini-4-carbon"},
                       {"id": "mode", "category": "mode", "currentValue": "auto"}])
        self.assertEqual(self.violations, [gemini.NOT_KEPT])

    def test_a_legacy_mode_change_is_judged_under_the_admission_lock(self):
        from angelo_agent import antigravity_session
        watch, entered, go, ran = self.watch(), threading.Event(), threading.Event(), []
        real = antigravity_session.normalized

        def normalized(value):   # The reader pauses while judging the mode.
            entered.set()
            go.wait(host_waits.CAP_S)
            return real(value)
        with patch.object(antigravity_session, "normalized", normalized):
            reader = threading.Thread(target=watch.update, args=({"sessionUpdate": "current_mode_update",
                                                                  "currentModeId": "auto"},), daemon=True)
            reader.start()
            self.assertTrue(entered.wait(host_waits.CAP_S))
            admitted, done = [], threading.Event()
            prompt = threading.Thread(target=lambda: (admitted.append(watch.admit(lambda: ran.append(1))),
                                                      done.set()), daemon=True)
            prompt.start()
            done.wait(0.3)   # window: an admission must not complete while the mode is being judged.
            go.set()
            reader.join(host_waits.CAP_S)
            prompt.join(host_waits.CAP_S)
        self.assertEqual((admitted, ran), ([False], []))
        self.assertEqual(self.violations, [gemini.NOT_KEPT])

    def test_a_failed_check_holds_before_its_violation_is_told(self):
        watch = self.watch()
        watch.observe([{"id": "model", "category": "model", "currentValue": "gemini-4-carbon"}])
        watch.settle({"model": "gemini-4-carbon"})
        with patch.object(watch, "_violate"):   # The reader pauses before telling anyone.
            watch.observe([{"id": "model", "category": "model", "currentValue": "gemini-4-carbon"},
                           {"id": "mode", "category": "mode", "currentValue": "auto"}])
        self.assertFalse(watch.holds())   # Publication and admission see it at once.

    def test_a_level_chosen_later_is_judged_against_the_latest_list(self):
        watch = self.watch()
        watch.observe([{"id": "model", "category": "model", "currentValue": "gemini-4-carbon"},
                       {"id": "think", "category": "thought_level", "currentValue": "low"}])
        self.assertTrue(watch.settle({"model": "gemini-4-carbon"}, chosen=False))
        self.assertTrue(watch.holds())
        self.assertFalse(watch.choose(True))   # Chosen now: a level Angelo never set can't run silently.

    def test_explicit_null_arguments_are_reported_arguments(self):
        watch = self.watch()
        watch.new_turn()
        watch.served("angelo_inspect_scene", {})
        watch.update({"sessionUpdate": "tool_call", "toolCallId": "n", "title": "angelo_inspect_scene",
                      "kind": "other", "status": "completed", "rawInput": None})
        self.assertEqual(self.violations, [gemini.NATIVE_TOOL_RAN])


def setUpModule():   # This computer's own policy sources are never these tests' (antigravity_fixtures).
    global _restore_policy_sources
    from antigravity_fixtures import isolate_policy_sources
    _restore_policy_sources = isolate_policy_sources()


def tearDownModule():
    _restore_policy_sources()


if __name__ == "__main__":
    unittest.main()
