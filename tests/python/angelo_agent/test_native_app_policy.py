# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What an organization lets external AI apps do (AllowExternalApps, ExternalApps, AllowExternalAppSteering) and whether
add-ons may accept connections (AllowAddOnServers). Contract: doc/angelo/enterprise_policy.rst, "External AI apps"."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import os
import socket
import sys
import tempfile
import types
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import app_policy, managed_policy  # noqa: E402
from angelo_agent.managed_policy import Policy  # noqa: E402
from angelo_agent.team_view import org_policy  # noqa: E402
from test_native_external_agent import AgentFixture, LISTENER, TurnProvider  # noqa: E402

LOOK_ONLY = Policy(allow_external_app_steering=False)


class KeyTests(unittest.TestCase):
    def setUp(self):
        managed_policy.reset(Policy())
        self.addCleanup(managed_policy.reset)

    def test_the_keys_default_to_today_and_a_managed_source_sets_them(self):
        self.assertEqual((Policy().allow_external_apps, Policy().external_app_kinds, Policy().allow_external_app_steering,
                          Policy().allow_add_on_servers), (True, None, True, True))
        policy = managed_policy.combine([("p", {"AllowExternalApps": False, "ExternalApps": ["Codex", "claude_code"],
                                                "AllowExternalAppSteering": "no", "AllowAddOnServers": 0})])
        self.assertEqual((policy.allow_external_apps, policy.external_app_kinds, policy.allow_external_app_steering,
                          policy.allow_add_on_servers), (False, ("codex", "claude_code"), False, False))
        self.assertEqual(policy.problems, ())

    def test_the_app_list_reads_every_policy_form_and_never_widens(self):
        self.assertEqual(app_policy.parse_apps("codex, cursor vscode"), (("codex", "cursor", "vscode"), False))
        self.assertEqual(app_policy.parse_apps(("other",)), (("other",), False), "REG_MULTI_SZ arrives as a list")
        self.assertEqual(app_policy.parse_apps([]), ((), False), "an empty list allows no app")
        self.assertEqual(app_policy.parse_apps(["codex", "Kodex"]), (("codex",), True), "a typo is left out")
        self.assertEqual(app_policy.parse_apps(7), ((), True), "not a list: no app")
        policy = managed_policy.combine([("p", {"ExternalApps": ["kodex"]})])
        self.assertEqual(policy.external_app_kinds, ())
        self.assertIn("ExternalApps", policy.problems, "reported, and applied restrictively")
        bad = managed_policy.combine([("p", {"AllowExternalApps": "maybe", "AllowAddOnServers": "maybe"})])
        self.assertFalse(bad.allow_external_apps or bad.allow_add_on_servers)

    def test_the_policy_file_may_turn_them_off_but_never_names_apps(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "policy.json")
            path.write_text(json.dumps({"AllowExternalApps": False, "AllowExternalAppSteering": False,
                                        "AllowAddOnServers": False, "ExternalApps": ["codex"]}))
            policy = managed_policy.load("linux", {"ANGELO_POLICY_FILE": str(path)}, read_json=lambda p: (
                None if p == managed_policy.LINUX_FILE else managed_policy._read_json(p)))
        self.assertFalse(policy.allow_external_apps or policy.allow_external_app_steering or policy.allow_add_on_servers)
        self.assertIsNone(policy.external_app_kinds)
        self.assertIn("ExternalApps", policy.ignored)

    def test_the_organization_narrows_and_the_lists_meet(self):
        machine = Policy(external_app_kinds=("claude_code", "codex"))
        organization = org_policy({"externalApps": ["codex", "cursor"], "allowExternalAppSteering": False,
                                   "allowAddOnServers": False})
        combined = managed_policy.with_organization(machine, organization)
        self.assertEqual(combined.external_app_kinds, ("codex",), "only an app both allow")
        self.assertFalse(combined.allow_external_app_steering or combined.allow_add_on_servers)
        self.assertTrue(combined.allow_external_apps)
        self.assertTrue({"externalApps", "allowExternalAppSteering", "allowAddOnServers"} <= combined.organization_keys)
        self.assertEqual(managed_policy.with_organization(Policy(), org_policy({})).external_app_kinds, None)
        self.assertEqual(managed_policy.with_organization(Policy(allow_external_apps=False),
                                                         org_policy({"allowExternalApps": True})).allow_external_apps,
                         False, "the organization can't widen the machine policy")
        self.assertEqual(org_policy({"externalApps": "codex"})["externalApps"], ("codex",))
        self.assertEqual(org_policy({"externalApps": {"x": 1}})["externalApps"], (), "unreadable: no app")

    def test_several_managed_sources_narrow_a_switch_or_the_app_list_never_widen_it(self):
        # Break-it review 1ba66edb0e0, N5: HKLM over HKCU (or the macOS device file over the user's) no longer lets the
        # first source's allow beat a later source's off; keys that name something still take the first source's.
        policy = managed_policy.combine([
            ("hklm", {"AllowAddOnServers": 1, "AllowVoice": 0, "ExternalApps": ["codex", "cursor"],
                      "AdminContact": "it@first.example", "RequireAskForEdits": 0}),
            ("hkcu", {"AllowAddOnServers": 0, "AllowVoice": 1, "ExternalApps": ["cursor", "vscode"],
                      "AdminContact": "it@second.example", "RequireAskForEdits": 1})])
        self.assertEqual((policy.allow_add_on_servers, policy.allow_voice, policy.external_app_kinds,
                          policy.admin_contact, policy.require_ask_for_edits),
                         (False, False, ("cursor",), "it@first.example", True))
        self.assertEqual(policy.sources, ("hklm", "hkcu"))
        typo = managed_policy.combine([("hklm", {"AllowExternalApps": True}), ("hkcu", {"AllowExternalApps": "maybe"})])
        self.assertFalse(typo.allow_external_apps, "an unusable value later applies restrictively too")
        self.assertEqual(typo.problems, ("AllowExternalApps",))

    def test_the_combination_is_built_once_while_neither_policy_changes(self):
        organization = {"allowExternalApps": True, "externalApps": ("codex",), "adminContact": ""}
        managed_policy.set_organization_source(lambda: dict(organization))
        first = managed_policy.current()
        self.assertIs(managed_policy.current(), first, "an equal organization policy: the same object")
        organization["externalApps"] = ("cursor",)
        self.assertEqual(managed_policy.current().external_app_kinds, ("cursor",))
        managed_policy.reset(Policy(allow_voice=False))
        managed_policy.set_organization_source(lambda: dict(organization))
        self.assertFalse(managed_policy.current().allow_voice, "a new machine policy is combined again")


class RefusalTests(unittest.TestCase):
    def test_what_each_key_refuses(self):
        self.assertIsNone(app_policy.refusal(Policy(), "codex", "send"))
        self.assertIn("doesn't allow AI apps", app_policy.refusal(Policy(allow_external_apps=False), "codex", "read"))
        listed = Policy(external_app_kinds=("claude_code",))
        self.assertIsNone(app_policy.refusal(listed, "claude_code", "send"))
        self.assertIn("doesn't allow Codex", app_policy.refusal(listed, "codex"))
        self.assertIn("doesn't allow other MCP apps to connect", app_policy.refusal(listed, "other"))
        self.assertIn("doesn't allow other MCP apps to connect", app_policy.refusal(listed, None), "no record")
        for action in sorted(app_policy.LOOKING):
            self.assertIsNone(app_policy.refusal(LOOK_ONLY, "codex", action), action)
        for action in ("send", "settings_change", "new_chat", "open_file"):
            self.assertIn("only look", app_policy.refusal(LOOK_ONLY, "codex", action), action)
        self.assertTrue(app_policy.refusal(Policy(), "codex", None) is None)

    def test_looking_is_exactly_the_reads_and_stop_of_the_agent_channel(self):
        from angelo_agent.external_service import AGENT_ACTIONS
        self.assertTrue(app_policy.LOOKING <= AGENT_ACTIONS)
        self.assertEqual(AGENT_ACTIONS - app_policy.LOOKING, {"send", "new_chat"})
        self.assertEqual(app_policy.action_of({"action": "settings"}), "settings", "a settings read is looking")
        self.assertEqual(app_policy.action_of({"action": "settings", "effort": "high"}), "settings_change")
        # Break-it review 1ba66edb0e0, S1: an empty effort resets it to the model's default, so it changes something;
        # the test is external_settings.asks, the very one choose acts on.
        self.assertEqual(app_policy.action_of({"action": "settings", "effort": ""}), "settings_change")
        for payload in ({"model": "m"}, {"approval": "ASK"}, {"model": "m", "connection": "c"}):
            self.assertEqual(app_policy.action_of(dict(payload, action="settings")), "settings_change", payload)
        for payload in ({"model": ""}, {"approval": ""}, {"connection": "c"}):   # choose changes nothing for these.
            self.assertEqual(app_policy.action_of(dict(payload, action="settings")), "settings", payload)

    def test_the_refusal_names_whom_to_ask_and_keeps_its_template(self):
        from angelo_agent.display_text import Text
        why = app_policy.refusal(Policy(allow_external_apps=False, admin_contact="it@northwind.example"), "codex")
        self.assertIsInstance(why, Text)
        self.assertTrue(str(why).endswith("Contact your admin for access: it@northwind.example"))
        self.assertEqual(why.template, app_policy.REFUSED)

    def test_the_card_locks_what_the_policy_refuses(self):
        rows = [{"kind": "switch", "lines": [], "buttons": []},
                {"kind": "connection", "app": "codex", "lines": ["x"],
                 "buttons": [("Connect", "mcp_connect", "codex", "primary"),
                             ("Disconnect", "mcp_disconnect", "codex", "ghost")]},
                {"kind": "connection", "app": "claude_code", "lines": ["y"], "buttons": [("C", "mcp_copy", "c", "p")]}]
        locked = app_policy.lock_rows([dict(row) for row in rows], Policy(external_app_kinds=("claude_code",),
                                                                          allow_external_app_steering=False))
        self.assertEqual([b[1] for b in locked[1]["buttons"]], ["mcp_disconnect"], "only Disconnect is left")
        self.assertIn("doesn't allow Codex", locked[1]["lines"][0])
        self.assertEqual(locked[1]["lines"][1:], [app_policy.SET_UP_BEFORE], "says why Disconnect is there (MP-9)")
        self.assertEqual(locked[1]["chip"][1], "managed", "never Connected")
        self.assertEqual(locked[2]["buttons"], rows[2]["buttons"], "an allowed app keeps its buttons")
        self.assertIn("only look", locked[0]["facts"][0][1])

    def test_copy_setup_refuses_an_app_the_policy_refuses(self):
        from angelo_agent import external_copy
        managed_policy.reset(Policy(external_app_kinds=("codex",)))
        self.addCleanup(managed_policy.reset)
        with tempfile.TemporaryDirectory() as state:
            with self.assertRaises(PermissionError):
                external_copy.copy_setup(state, "cursor", "/python")
            self.assertFalse(Path(state, "mcp", "clients.json").exists(), "nothing was connected")

    def test_the_hidden_window_start_is_refused_with_the_reason(self):
        from angelo_agent import external_mcp_hidden, storage, team_org_policy
        from angelo_agent.external_clients import AppRegistry
        with tempfile.TemporaryDirectory() as state:
            name = AppRegistry(state).connect("codex")
            with mock.patch.object(managed_policy, "load", lambda **_readers: LOOK_ONLY), \
                    mock.patch.object(team_org_policy, "read_saved", lambda directory, console=None: None), \
                    mock.patch.object(storage, "connection_directory", lambda: state):
                self.assertIn("only look", external_mcp_hidden.policy_refusal(state, name))
            organization = org_policy({"externalApps": ["claude_code"]})
            with mock.patch.object(managed_policy, "load", lambda **_readers: Policy()), \
                    mock.patch.object(team_org_policy, "read_saved", lambda directory, console=None: organization), \
                    mock.patch.object(storage, "connection_directory", lambda: state):
                self.assertIn("doesn't allow Codex", external_mcp_hidden.policy_refusal(state, name),
                              "the organization's policy the window kept narrows too")
            with mock.patch.object(managed_policy, "load", lambda **_readers: Policy()), \
                    mock.patch.object(team_org_policy, "read_saved", lambda directory, console=None: None), \
                    mock.patch.object(storage, "connection_directory", lambda: state):
                self.assertIsNone(external_mcp_hidden.policy_refusal(state, name))
            # Break-it delta review M2: under a required team sign-in with no organization policy kept (signed out, a
            # deleted copy, an app's own MCP settings pointing the account store elsewhere), the strictest.
            with mock.patch.object(managed_policy, "load", lambda **_readers: Policy(require_team_sign_in=True)), \
                    mock.patch.object(team_org_policy, "read_saved", lambda directory, console=None: None), \
                    mock.patch.object(storage, "connection_directory", lambda: state):
                self.assertIsNotNone(external_mcp_hidden.policy_refusal(state, name), "nothing known: refused")
            managed_policy.reset(Policy(require_team_sign_in=True))
            managed_policy.set_organization_source(lambda: None)
            self.assertFalse(app_policy.app_allowed(managed_policy.current(), "codex"), "the window, signed out")
            managed_policy.set_organization_source(lambda: {"allowExternalApps": True})
            self.assertTrue(app_policy.app_allowed(managed_policy.current(), "codex"), "signed in: the organization's")
            from angelo_agent import team_org_policy
            no_policy = team_org_policy.signed_in_policy(types.SimpleNamespace(org_policy=None))
            managed_policy.set_organization_source(lambda: no_policy)
            self.assertEqual(no_policy, {})
            self.assertTrue(app_policy.app_allowed(managed_policy.current(), "codex"),
                            "signed in to an organization that sent no policy: known, it narrows nothing")
        managed_policy.reset()

    def test_the_kept_policy_is_read_as_the_window_reads_it(self):
        # Break-it delta review S2: the newer of the copy and a save still owed, only this console's.
        import json as json_module
        from angelo_agent import team_org_policy
        console = "https://console.example"

        def write(directory, name, stamp, policy, where=console):
            Path(directory, name).write_text(json_module.dumps({"console": where, "saved": stamp, "policy": policy}))
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(team_org_policy.read_saved(directory, console), "nothing kept")
            write(directory, team_org_policy.FILE, 1.0, {"allowExternalApps": True})
            write(directory, team_org_policy.PENDING, 2.0, {"allowExternalApps": False})
            self.assertFalse(team_org_policy.read_saved(directory, console)["allowExternalApps"], "the newer, owed")
            write(directory, team_org_policy.PENDING, 0.5, {"allowExternalApps": False})
            self.assertTrue(team_org_policy.read_saved(directory, console)["allowExternalApps"], "the copy is newer")
            self.assertIsNone(team_org_policy.read_saved(directory, "https://other.example"), "another console's")
            write(directory, team_org_policy.PENDING, 3.0, None)
            self.assertIsNone(team_org_policy.read_saved(directory, console), "a sign-out's forgetting, still owed")
            Path(directory, team_org_policy.PENDING).write_text("{damaged")
            self.assertFalse(team_org_policy.read_saved(directory, console)["allowExternalApps"], "damaged: strictest")


    def test_inside_a_hidden_angelo_an_app_refused_outright_can_only_close_it(self):
        # Break-it review 1ba66edb0e0, N4: the hidden session's own tools follow AllowExternalApps as drain does.
        from angelo_agent import external_mcp_hidden, storage, team_org_policy
        from angelo_agent.external_clients import AppRegistry

        class Hidden:
            opened, source, taken_over = True, Path("/tmp/scene.blend"), None

            def ticket(self, starting=False):   # HiddenWindow.ticket: the session a call binds to.
                return (1, self.source) if self.opened else None

            def phase_of(self, epoch):
                return "ready" if self.opened else None

            def close_if_overdue(self):
                return None

            def close(self, epoch=None):
                self.opened = False
                return "ended"

            def show(self, epoch=None):   # As HiddenWindow.show answers: what the app reported, and the file.
                return {"shown": True, "front": True, "file": self.source}

            def decline(self, card, epoch=None):
                raise AssertionError("refused before it reaches the hidden Angelo")

        with tempfile.TemporaryDirectory() as state:
            tools = external_mcp_hidden.HiddenTools()
            tools.state, tools.client, tools._hidden = state, AppRegistry(state).connect("codex"), Hidden()
            with mock.patch.object(team_org_policy, "read_saved", lambda directory, console=None: None), \
                    mock.patch.object(storage, "connection_directory", lambda: state):
                with mock.patch.object(managed_policy, "load", lambda **_readers: Policy(allow_external_apps=False)):
                    for name, arguments in (("angelo_show", {}), ("angelo_file_status", {}),
                                            ("angelo_answer_approval", {"answer": "decline", "card": "c"})):
                        self.assertIn("organization_policy", json.dumps(tools.hidden_tool(name, arguments)), name)
                    self.assertNotIn("organization_policy", json.dumps(tools.hidden_tool("angelo_close_file", {})))
                tools._hidden = Hidden()
                with mock.patch.object(managed_policy, "load", lambda **_readers: LOOK_ONLY):
                    self.assertNotIn("organization_policy", json.dumps(tools.hidden_tool("angelo_show", {})),
                                     "looking (show, status, decline) stays allowed")
            with mock.patch.object(managed_policy, "load", lambda **_readers: Policy(external_app_kinds=("other",))), \
                    mock.patch.object(team_org_policy, "read_saved", lambda directory, console=None: None), \
                    mock.patch.object(storage, "connection_directory", lambda: state):
                self.assertIsNotNone(external_mcp_hidden.policy_refusal(state, "not-connected", None),
                                     "an app with no record is no app kind, as drain reads it")
        managed_policy.reset()


@unittest.skipIf(sys.platform == "win32", LISTENER)
class EnforcementTests(AgentFixture):
    """The real launcher, listener, host and controller (``test_native_external_agent.AgentFixture``)."""

    def refused(self, result, words):
        self.assertTrue(result["isError"], result)
        value = result["structuredContent"]
        self.assertEqual(value["code"], app_policy.REASON, value)
        self.assertIn(words, value["message"])
        # Break-it review 1ba66edb0e0, S4: everything in a tool's answer reaches the app's model, so nothing is
        # translated there; the person reads the reason in Angelo.
        self.assertNotIn("message_localized", json.dumps(result))
        return value

    def test_an_app_the_policy_refuses_is_answered_why_on_every_tool(self):
        managed_policy.reset(Policy(external_app_kinds=("codex",)))
        for tool, arguments in (("angelo_send", {"message": "Make a cube"}), ("angelo_read", {}),
                                ("angelo_scene", {}), ("angelo_settings", {})):
            with self.subTest(tool=tool):
                self.refused(self.call(tool, arguments), "doesn't allow Claude Code")
        managed_policy.reset(Policy(allow_external_apps=False))
        self.refused(self.call("angelo_status", {}), "doesn't allow AI apps")
        self.assertEqual(self.env.prepared, [], "nothing reached the agent")

    def test_while_apps_may_only_look_they_read_and_stop_but_never_give_work(self):
        self.env.provider = TurnProvider(self.release, script=False)
        self.assertFalse(self.call("angelo_send", {"message": "Make a cube"})["isError"])
        managed_policy.reset(LOOK_ONLY)
        self.refused(self.call("angelo_send", {"message": "Then a sphere"}), "only look")
        self.refused(self.call("angelo_settings", {"effort": "high"}), "only look")
        self.refused(self.call("angelo_new_chat"), "only look")
        self.assertFalse(self.call("angelo_settings")["isError"], "reading settings is looking")
        self.assertFalse(self.call("angelo_read", {})["isError"])
        self.assertFalse(self.call("angelo_scene")["isError"])
        self.assertFalse(self.call("angelo_stop")["isError"], "Stop is never refused")

    def test_an_app_that_may_only_look_never_starts_a_conversation_by_looking(self):
        # Break-it review 1ba66edb0e0, N3.
        from angelo_agent.external_host import ClientRegistry
        managed_policy.reset(LOOK_ONLY)
        for tool in ("angelo_scene", "angelo_settings", "angelo_window"):
            with self.subTest(tool=tool):
                self.assertFalse(self.call(tool)["isError"])
        self.assertNotIn(self.name, ClientRegistry(self.state).load(), "no conversation was made")
        managed_policy.reset(Policy())
        self.assertFalse(self.call("angelo_scene")["isError"])
        self.assertIn(self.name, ClientRegistry(self.state).load(), "steering allowed: looking starts one, as before")

    def test_waiting_app_messages_follow_the_policy_after_a_reload(self):
        # Break-it review 1ba66edb0e0, N6: the revocation mark lives on the controller; the policy itself is checked
        # too, so a conversation loaded again never sends what the app left waiting.
        from angelo_agent import external_access
        self.env.provider = TurnProvider(self.release, script=False)
        self.assertFalse(self.call("angelo_send", {"message": "Make a cube"})["isError"])
        controller = self.conversation()
        self.assertFalse(external_access.revoked(controller))
        managed_policy.reset(LOOK_ONLY)
        controller.external_revoked = False   # As a controller made again from its file.
        self.assertTrue(external_access.revoked(controller))
        self.assertFalse(external_access.revoked(controller, None), "looking (its live page) goes on: delta N2")
        managed_policy.reset(Policy(allow_external_apps=False))
        self.assertTrue(external_access.revoked(controller, None), "refused outright: not even its page")
        managed_policy.reset(Policy())
        self.assertFalse(external_access.revoked(controller))

    def test_a_policy_change_ends_the_apps_work_at_once(self):
        self.env.provider = TurnProvider(self.release, script=False)
        self.call("angelo_send", {"message": "Make a cube"})
        controller = self.conversation()
        self.until(lambda: self.env.provider.texts)
        self.call("angelo_send", {"message": "Then a sphere"})   # Queued behind the running turn.
        managed_policy.reset(LOOK_ONLY)
        self.until(lambda: not controller.turn_running())
        for _ in range(10):
            self.tick()
        self.assertEqual(len(self.env.provider.texts), 1, "what the app left waiting is never sent")
        self.assertTrue(any("only look" in str(row.get("text", "")) for row in controller.state["messages"]),
                        "the conversation says why")
        self.assertFalse(self.call("angelo_read", {})["isError"], "it may still look")
        managed_policy.reset(Policy(allow_external_apps=False))
        self.refused(self.call("angelo_read", {}), "doesn't allow AI apps")

    def test_a_policy_that_allows_again_lets_the_next_message_work(self):
        self.env.provider = TurnProvider(self.release, script=False)
        managed_policy.reset(Policy(allow_external_apps=False))
        self.host.pump()
        self.refused(self.call("angelo_send", {"message": "x"}), "doesn't allow AI apps")
        managed_policy.reset(Policy())
        sent = self.call("angelo_send", {"message": "Make a cube"})
        self.assertFalse(sent["isError"], sent)


if __name__ == "__main__":
    unittest.main()
