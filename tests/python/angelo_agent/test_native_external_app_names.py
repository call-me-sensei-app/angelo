# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the person reads about a connected app names the app ("Claude Code"), never its connection label
("claude-code"); a connection the person named keeps that name. And the Windows check reads ``angelo_show``'s answer.

2.2.0 billed Windows run (Claude Code on a Windows test machine): the External conversation's first row read
"External: claude-code" and its notice "MCP app 'claude-code' works with Angelo's agent here", while its switcher tab
already read "External: Claude Code" (``external_app_names``). The same run's check read no answer from
``angelo_show``: it searched the ``json.dumps`` of a tool result's content, a JSON string, for ``"shown"`` and found
only escaped quotes. Real host, launcher and controller (``AgentFixture``) for the first; the check's own parser, fed
the shapes Claude Code's stream-json writes, for the second.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent.external_app_names import LABEL, DEFAULT_CLIENT, conversation_title, display_name  # noqa: E402
from angelo_agent.external_clients import AppRegistry  # noqa: E402
from angelo_agent.external_requests import ClientRegistry  # noqa: E402
from test_native_external_agent import LISTENER, AgentFixture, TurnProvider  # noqa: E402

SHOW = {"shown": True, "front": False, "file": "C:\\proof\\proof.blend", "next": "Angelo's window is up."}
TRUE = dict(SHOW, front=True)   # What a window up and in front is told.


class DisplayNameTests(unittest.TestCase):
    def test_the_named_apps_are_the_policy_s_app_kinds(self):
        """One list of app kinds (app_policy.APPS, the organization policy's ExternalApps): every kind has a name and
        a default label, in that order, and the registry checks records against the same list."""
        from angelo_agent import app_policy, external_clients
        from angelo_agent.external_app_names import APP_NAMES
        self.assertEqual(tuple(APP_NAMES), app_policy.APPS)
        self.assertEqual(tuple(DEFAULT_CLIENT), app_policy.APPS)
        self.assertIs(external_clients.APPS, app_policy.APPS)

    def test_every_default_label_reads_as_its_app(self):
        for app, label in DEFAULT_CLIENT.items():
            if app != "other":   # A plain MCP app's label is the only name it has.
                with self.subTest(app=app):
                    self.assertNotEqual(display_name(label), label)
        self.assertEqual(display_name("claude-code"), "Claude Code")
        self.assertEqual(display_name("my-studio-bot"), "my-studio-bot")   # The person's own name stays theirs.
        self.assertEqual(display_name(None), "")

    def test_one_rule_and_no_two_connections_share_a_name(self):
        """Break-it delta3 NIT-4: the record's app decides, so a connection named like another app says what it is."""
        from angelo_agent import external_cli_protocol
        from angelo_agent.external_agent import app_name
        self.assertEqual(LABEL.pattern, external_cli_protocol.LABEL.pattern)
        cases = {("claude-code", "claude_code"): "Claude Code", ("cc-2", "claude_code"): "cc-2",
                 ("codex", "other"): "codex (MCP app)", ("Cursor", "other"): "Cursor (MCP app)",
                 ("mcp-app", "other"): "mcp-app", ("studio-bot", "other"): "studio-bot",
                 ("codex", None): "Codex", ("Codex", None): "Codex", ("Claude Code", None): "Claude Code"}
        for (label, app), name in cases.items():
            with self.subTest(label=label, app=app):
                self.assertEqual(display_name(label, app), name)
                self.assertEqual(display_name(name), name, "naming a name again never changes it")
                self.assertEqual(app_name(label, {"app": app} if app else None), name)
        self.assertNotEqual(display_name("codex", "codex"), display_name("codex", "other"))
        self.assertEqual(display_name("codex", "cli"), "codex", "a local CLI client's label is its own name")

    def test_a_reported_name_that_reads_as_a_known_app_says_it_is_another(self):
        from angelo_agent.external_app_names import reported_name
        self.assertEqual(reported_name("Claude Code"), "Claude Code (MCP app)")
        self.assertEqual(reported_name("codex"), "codex (MCP app)")
        self.assertEqual(reported_name("Zed"), "Zed")
        self.assertEqual(reported_name(None), "")

    def test_the_busy_launch_names_the_holder_as_its_conversation(self):
        from angelo_agent import headless_window_lock as lock
        self.assertEqual(lock._named({"app": "codex", "kind": "other"}), "codex (MCP app)")
        self.assertEqual(lock._named({"app": "claude-code", "kind": "claude_code"}), "Claude Code")
        self.assertEqual(lock._named({"app": "claude-code"}), "Claude Code")   # A record from before ``kind``.
        self.assertIsNone(lock._named({}))

    def test_a_title_names_the_app(self):
        self.assertEqual(conversation_title({"request_kind": "external_session", "client": "codex",
                                             "app": "codex"}), "External: Codex")
        self.assertEqual(conversation_title({"request_kind": "external_session", "client": "codex"}),
                         "External: codex", "a row from before the app was recorded keeps its saved label")
        self.assertEqual(conversation_title({"text": "Make a cube"}), "Make a cube")
        self.assertEqual(conversation_title({"request_kind": "external_session", "client": "codex", "app": "other"}),
                         "External: codex (MCP app)")


@unittest.skipIf(sys.platform == "win32", LISTENER)
class ConversationTests(AgentFixture):
    def opened(self, name):
        """The rows the app's conversation opens with: its first send opens it (a read opens none). A connected
        provider (a stand-in turn, no script) so the send starts a turn rather than answering ``needs_connection``."""
        self.env.provider = TurnProvider(self.release, script=False)
        self.assertFalse(self.call("angelo_send", {"message": "Make a cube"}, name=name)["isError"])
        return self.env._controllers[ClientRegistry(self.state).load()[name]].state["messages"]

    def test_an_app_s_conversation_names_the_app(self):
        first, note = self.opened(self.name)[:2]
        self.assertEqual(self.name, "claude-code")
        self.assertEqual(first["text"], "External: Claude Code")
        self.assertEqual(first["client"], "claude-code")   # The label still routes the conversation.
        self.assertIn("'Claude Code'", note["text"])
        self.assertNotIn("claude-code", json.dumps(note))

    def test_a_connection_the_person_named_keeps_its_name(self):
        name = AppRegistry(self.state).connect("other", "studio-bot")   # A label: [A-Za-z0-9._-]{1,32}.
        first = self.opened(name)[0]
        self.assertEqual((name, first["text"]), ("studio-bot", "External: studio-bot"))

    def test_a_connection_named_like_another_app_says_what_it_is(self):
        name = AppRegistry(self.state).connect("other", "codex")
        first, note = self.opened(name)[:2]
        self.assertEqual((first["text"], first["app"]), ("External: codex (MCP app)", "other"))
        self.assertIn("'codex (MCP app)'", note["text"])
        self.assertEqual(conversation_title(first), first["text"])


def stream(*contents, error=False, show="mcp__angelo__angelo_show"):
    """Claude Code's stream-json: a call and its result for each of ``contents``, the last one ``show``'s, the others
    ``angelo_open_file``'s; ``error`` marks the show's result as an error."""
    lines = [{"type": "system", "session_id": "s"}]
    for index, content in enumerate(contents):
        name = show if index == len(contents) - 1 else "mcp__angelo__angelo_open_file"
        result = {"type": "tool_result", "tool_use_id": "t%d" % index, "content": content}
        if error and index == len(contents) - 1:
            result["is_error"] = True
        lines += [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t%d" % index,
                                                                    "name": name}]}},
                  {"type": "user", "message": {"content": [result]}}]
    return lines + [{"type": "result", "result": "done"}]


class ShowAnswerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import check_mcp_hidden_window_windows as check
        cls.answer = staticmethod(check.show_answer)

    def test_a_string_result_is_read(self):
        """Claude Code's shape (2.1.329): the open's answer, then the show's, each a JSON string."""
        self.assertEqual(self.answer(stream(json.dumps({"ok": True, "hidden": True}), json.dumps(SHOW))), SHOW)

    def test_a_text_block_result_is_read(self):
        self.assertEqual(self.answer(stream([{"type": "text", "text": json.dumps(SHOW)}])), SHOW)

    def test_only_angelo_show_s_own_result_is_its_answer(self):
        """Break-it delta3 NIT-5: an object with ``shown`` from any other call is never taken for the show's."""
        self.assertIsNone(self.answer(stream(json.dumps(SHOW), show="mcp__angelo__angelo_status")))
        self.assertEqual(self.answer(stream(json.dumps(TRUE), json.dumps(SHOW))), SHOW, "the open's never counts")

    def test_no_show_is_none(self):
        for content in (json.dumps({"ok": True}), "not json", None, [{"type": "tool_reference"}]):
            with self.subTest(content=content):
                found = self.answer(stream(content))
                self.assertTrue(found is None or "shown" not in found)

    def test_a_result_with_no_call_id_is_never_the_answer(self):
        lines = stream(json.dumps(SHOW))
        lines[-3]["message"]["content"][0].pop("id")   # The show's call, without an id;
        lines[-2]["message"]["content"][0].pop("tool_use_id")   # its result, without one too.
        self.assertIsNone(self.answer(lines))
        blank = stream(json.dumps(SHOW))   # Blank ids at both ends (Codex b54b5e18e7b NIT): never a match either.
        blank[-3]["message"]["content"][0]["id"] = ""
        blank[-2]["message"]["content"][0]["tool_use_id"] = ""
        self.assertIsNone(self.answer(blank))

    def test_an_error_result_is_never_the_answer(self):
        self.assertIsNone(self.answer(stream(json.dumps(SHOW), error=True)))


class ShowVerdictTests(unittest.TestCase):
    """The grader fails every answer that isn't what the screen shows, not only the parser's misses (break-it delta3)."""

    @classmethod
    def setUpClass(cls):
        import check_mcp_hidden_window_windows as check
        cls.check = check

    def verdict(self, told, visible=True, front=True, calls=("angelo_open_file", "angelo_show"), exit=0, error=False):
        lines = stream(None, json.dumps(told), error=error) if told is not None else stream(None, None)
        claude = {"exit": exit, "calls": list(calls), "show_result": self.check.show_answer(lines)}
        return self.check.show_truthful(claude, visible, front)

    def test_the_truth_passes_on_every_screen(self):
        for visible, front in ((True, True), (True, False), (False, False)):
            with self.subTest(visible=visible, front=front):
                self.assertTrue(self.verdict(dict(SHOW, shown=visible, front=front), visible, front))

    def test_a_wrong_answer_fails(self):
        self.assertFalse(self.verdict(dict(SHOW, shown=False, front=False)))   # Screen: up and in front.
        self.assertFalse(self.verdict(SHOW))   # front=False while it is in front.
        self.assertFalse(self.verdict(TRUE, visible=False, front=False))

    def test_a_missing_or_non_boolean_field_fails(self):
        for told in ({"shown": True}, {"front": True, "shown": None}, {"shown": "true", "front": True}):
            with self.subTest(told=told):
                self.assertFalse(self.verdict(told))
        self.assertFalse(self.verdict(None))   # No angelo_show answer at all.

    def test_an_error_result_fails(self):
        self.assertTrue(self.verdict(TRUE))
        self.assertFalse(self.verdict(TRUE, error=True))

    def test_no_show_call_or_a_failed_run_fails(self):
        self.assertTrue(self.verdict(TRUE))   # The same answer passes with the call made and the run ended well.
        self.assertFalse(self.verdict(TRUE, calls=("angelo_open_file",)))
        self.assertFalse(self.verdict(TRUE, exit=1))


if __name__ == "__main__":
    unittest.main()
