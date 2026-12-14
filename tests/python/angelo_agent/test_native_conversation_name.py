# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A chat's name: what each kind of first request gives it, and the person's own name surviving a restart.

``conversation_name`` names a chat by the request it worked on (the person's, a connected app's task, a worker's
brief), never by Angelo's own requests or by the frame around an app's message; ``conversation_title`` keeps the name
a person gave it in the chat's own file, and ``conversations.rename`` writes that name and brings the automatic one
back when it is emptied. Every name here is under the chat list's own limits (``conversation_title.LIMIT`` columns as
characters, and the Conversations popover's title column), so a listed name is never cut by the record validator.

Two Angelo windows share one state folder (``session_lease``): the chat's file is the one that holds it open, so a
name set in the other window shows at once and is written when that writer lets go (``conversations.owed``).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import errno
import io
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import conversation_name as names  # noqa: E402
from angelo_agent import conversation_title, conversations, external_transcript  # noqa: E402
from angelo_agent.session_journal import JournalHosted  # noqa: E402
from angelo_agent.session_lease import JournalLeased  # noqa: E402
from angelo_agent.sessions import SessionCollection, SessionStore  # noqa: E402

APP = "example-client"


def name_of_rows(rows):
    return names.name_of(names.source_row(rows))


class ShortenTests(unittest.TestCase):
    """The name a piece of text gives: short text as written, a long one its first sentence, then its first clause."""

    def test_a_short_request_is_its_own_name(self):
        for text in ("Make a cube", "Make a cube.", "  \n\n Make   a  cube \n", "把球的名称改成 Rock"):
            with self.subTest(text=text):
                self.assertEqual(names.shorten(text), "Make a cube" if "cube" in text else "把球的名称改成 Rock")

    def test_a_long_request_is_its_first_clause(self):
        self.assertEqual(names.shorten("请把单位设置成米，1 unit = 1 m"), "请把单位设置成米")
        self.assertEqual(names.shorten("你好，请帮我把这个场景里的所有材质改成红色，谢谢"),
                         "请帮我把这个场景里的所有材质改成红色")
        self.assertEqual(names.shorten("Make it blue. Then save the file and close it."), "Make it blue")
        self.assertEqual(names.shorten("UV Editor。把 UV 展开并打包"), "把 UV 展开并打包")

    def test_a_clause_too_short_to_name_a_chat_is_skipped_not_glued_on(self):
        # A greeting or a one-word remark before the request names nothing; the request does.
        self.assertEqual(names.shorten("你好"), "你好")
        self.assertEqual(names.shorten("好的，请你帮我检查一下这个角色的手臂绑定"), "请你帮我检查一下这个角色的手臂绑定")

    def test_a_request_with_no_break_is_cut_to_the_columns_the_list_shows(self):
        for text in ("Build a stone bridge across the river with pillars, railings and lamps, then light it at dusk.",
                     "把这个场景里所有的材质都改成红色并且保持金属度为零",
                     "https://example.com/" + "a" * 200):
            with self.subTest(text=text[:40]):
                name = names.shorten(text)
                self.assertTrue(name.endswith(names.ELLIPSIS), name)
                self.assertLessEqual(names._units(name), names.BUDGET + 1, name)
                self.assertLessEqual(len(name), conversation_title.LIMIT, name)

    def test_a_cut_never_lands_inside_a_latin_word(self):
        name = names.shorten("Build a stone bridge across the river with pillars")
        self.assertTrue(name.startswith("Build a stone bridge"), name)
        self.assertTrue(name.endswith(" " + names.ELLIPSIS) or name.endswith(names.ELLIPSIS), name)
        self.assertNotIn(" pil", name)

    def test_mixed_cjk_and_latin_cut_measures_columns_not_char_index(self):
        # 12 CJK chars = 24 columns (>= BUDGET//2 = 22), followed by English words past 44 columns.
        name = names.shorten("请把场景里面所有的金属材质 build a stone bridge across the river")
        self.assertTrue(name.endswith(names.ELLIPSIS), name)
        self.assertNotIn(" brid", name, "must cut at space boundary using display columns, not char index")
        self.assertLessEqual(names._units(name), names.BUDGET + 1, name)

    def test_a_number_is_never_split_at_its_point_or_comma(self):
        for text in ("Increase the scale by 1.5 and keep the position", "Set 1,000 subdivisions and keep them even"):
            with self.subTest(text=text):
                self.assertIn("1.5" if "." in text else "1,000", names.shorten(text))
        self.assertNotEqual(names.shorten("Increase the scale by 1.5 and keep the position"), "Increase the scale by 1")

    def test_a_name_never_stops_inside_brackets_or_after_a_bracket_or_colon(self):
        # The contents of a parenthetical read as one phrase; an introducer before a colon is part of the request.
        self.assertEqual(names.shorten("检查模型（边缘要平整、表面要连续）后保存，请跑一遍"),
                         "检查模型（边缘要平整、表面要连续）后保存")
        self.assertEqual(names.shorten("只做一件事：从正上方查看立方体"),
                         "只做一件事：从正上方查看立方体")
        self.assertEqual(names.shorten("按参考图（车不能压实线、车道要连续）改了一版，请跑一遍"),
                         "按参考图（车不能压实线、车道要连续）改了一版")
        self.assertEqual(names.shorten("只做一件事：用 angelo_view 从正上方拍叉口"),
                         "只做一件事：用 angelo_view 从正上方拍叉口")
        self.assertEqual(names.shorten("Task: build a chair"), "Task: build a chair")
        self.assertFalse(names.shorten("把这个场景里所有的材质都改成红色（保持金属度为零）").endswith("（…"))

    def test_markdown_a_request_carries_is_not_part_of_its_name(self):
        self.assertEqual(names.shorten("不改场景：把**所有红色材质**列出来"), "不改场景：把所有红色材质列出来")
        self.assertEqual(names.shorten("检查模型（见 `sample.py`）"), "检查模型（见 sample.py）")
        self.assertEqual(names.shorten("不改场景：把**所有沿 A 南侧的长白线**列出来"), "不改场景：把所有沿 A 南侧的长白线列出来")
        self.assertEqual(names.shorten("改两处标线（都在 `kit/viaduct_kit.py` 里）"), "改两处标线（都在 kit/viaduct_kit.py 里）")
        self.assertEqual(names.shorten("Multiply 2 * 3 and keep the result"), "Multiply 2 * 3 and keep the result")

    def test_a_paste_is_named_by_its_first_line_or_its_code(self):
        self.assertEqual(names.shorten("```python\nimport bpy\n\nprint('hi')\n```"), "import bpy")
        self.assertEqual(names.shorten("# Fix the lighting"), "Fix the lighting")
        self.assertEqual(names.shorten("> 把灯光调暖"), "把灯光调暖")
        self.assertEqual(names.shorten("```\n```"), "")

    def test_nothing_printable_names_nothing(self):
        for text in ("", "   ", None, 5, []):
            with self.subTest(text=text):
                self.assertEqual(names.shorten(text), "")
        self.assertEqual(names.shorten("、，。"), "")

    def test_the_columns_count_a_wide_character_twice(self):
        self.assertEqual(names._units("Make"), 4)
        self.assertEqual(names._units("房间"), 4)
        self.assertEqual(names._units("a房"), 3)


class SourceTests(unittest.TestCase):
    """Which row names a chat: the request it worked on, never Angelo's own or a steer."""

    def test_the_persons_first_request_names_it(self):
        rows = [{"role": "system", "text": "Welcome"}, {"role": "user", "text": "Make a cube"},
                {"role": "user", "text": "Now make it red"}]
        self.assertEqual(name_of_rows(rows), "Make a cube")

    def test_a_later_request_never_renames_the_chat(self):
        rows = [{"role": "user", "text": "Make a cube"}, {"role": "user", "text": "Now make it red"}]
        self.assertEqual(name_of_rows(rows), "Make a cube")

    def test_a_steer_names_nothing(self):
        rows = [{"role": "user", "text": "also make it blue", "steer": True}, {"role": "user", "text": "Make a cube"}]
        self.assertEqual(name_of_rows(rows), "Make a cube")

    def test_angelos_own_requests_name_nothing(self):
        rows = [{"role": "user", "text": "The worker finished its part", "request_kind": "angelo_event",
                 "parts": ["1"]},
                {"role": "user", "text": "Keep going until it matches", "request_kind": "angelo_goal", "parts": []}]
        self.assertIsNone(names.source_row(rows))
        self.assertEqual(name_of_rows(rows), "")

    def test_a_plan_cards_go_is_named_by_the_persons_notes_never_by_the_quoted_plan(self):
        quoted = {"role": "user", "text": "Approach one, as the plan quotes it", "plan_choice":
                  {"call_id": "c1", "approach": 0, "title": "Booleans", "edited": False}}
        self.assertEqual(name_of_rows([quoted]), "")
        notes = dict(quoted, plan_choice={"call_id": "c1", "approach": 0, "title": "Booleans", "edited": False,
                                          "notes": "use six bays"})
        self.assertEqual(name_of_rows([notes]), "use six bays")

    def test_an_apps_task_names_its_chat_without_angelos_frame(self):
        framed = external_transcript.framed(APP, "Build a wooden chair with four legs")
        rows = [{"role": "user", "text": "External: " + APP, "request_kind": "external_session", "client": APP},
                {"role": "system", "text": "MCP app 'example-client' works with Angelo's agent here."},
                {"role": "user", "text": framed, "request_kind": "external_task", "client": APP}]
        self.assertEqual(name_of_rows(rows), "Build a wooden chair with four legs")

    def test_a_chat_an_app_opened_with_nothing_sent_keeps_the_apps_line(self):
        rows = [{"role": "user", "text": "External: " + APP, "request_kind": "external_session", "client": APP},
                {"role": "system", "text": "MCP app 'example-client' works with Angelo's agent here."}]
        self.assertEqual(name_of_rows(rows), "External: " + APP)

    def test_external_session_preserves_display_app_name(self):
        rows = [{"role": "user", "text": "External: claude-code", "request_kind": "external_session",
                 "client": "claude-code", "app": "claude_code"}]
        self.assertEqual(name_of_rows(rows), "External: Claude Code")
        other = [{"role": "user", "text": "External: codex", "request_kind": "external_session",
                  "client": "codex", "app": "other"}]
        self.assertEqual(name_of_rows(other), "External: codex (MCP app)")

    def test_a_workers_brief_names_its_chat(self):
        rows = [{"role": "user", "text": "Build the railings for the bridge, part 2 of 3",
                 "request_kind": "worker_brief"}]
        self.assertEqual(name_of_rows(rows), "Build the railings for the bridge")

    def test_a_name_is_never_cut_by_the_chat_lists_own_limit(self):
        rows = [{"role": "user", "text": "请" * 400}]
        name = name_of_rows(rows)
        self.assertTrue(name)
        self.assertLessEqual(len(name), conversation_title.LIMIT)
        self.assertLessEqual(names._units(name), names.BUDGET + 1)


class CollectionTests(unittest.TestCase):
    """The chat list's record: the automatic name, the person's own name, and the file both are read from."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.collection = SessionCollection(self.directory)
        self.identity = self.collection.active

    def chat(self, text):
        """The active chat holding ``text`` as its first request, saved and listed."""
        state = SessionStore(self.directory, self.identity).load()
        state["messages"] = [{"role": "user", "text": text}]
        SessionStore(self.directory, self.identity).save(state)
        self.collection.update(state)
        return state

    def title(self):
        return self.collection.records[self.identity]["title"]

    def test_a_new_chat_reads_new_chat(self):
        self.assertEqual(self.title(), "New chat")
        state = SessionStore(self.directory, self.identity).load()
        self.assertFalse(self.collection.update(state), "a chat with no request changes nothing")

    def test_the_first_request_names_the_chat_and_the_name_does_not_move(self):
        state = self.chat("你好，请帮我把这个场景里的所有材质改成红色，谢谢")
        self.assertEqual(self.title(), "请帮我把这个场景里的所有材质改成红色")
        self.assertFalse(self.collection.update(state), "the same row gives the same name, so nothing changed")
        state["messages"].append({"role": "user", "text": "再把灯调暖一点"})
        self.assertFalse(self.collection.update(state), "a later request never renames the chat")
        self.assertEqual(self.title(), "请帮我把这个场景里的所有材质改成红色")

    def test_a_persons_name_wins_and_is_saved_with_the_chat(self):
        state = self.chat("Make a cube")
        conversation_title.set_name(state, "Cube study")
        SessionStore(self.directory, self.identity).save(state)
        self.assertTrue(self.collection.update(state))
        self.assertEqual(self.title(), "Cube study")
        self.collection.save()
        self.assertEqual(SessionStore(self.directory, self.identity).load()["title"], "Cube study")
        self.assertEqual(SessionCollection(self.directory).records[self.identity]["title"], "Cube study")

    def test_an_emptied_name_brings_the_automatic_one_back(self):
        state = self.chat("Make a cube")
        conversation_title.set_name(state, "Cube study")
        SessionStore(self.directory, self.identity).save(state)
        self.collection.update(state)
        self.collection.save()
        self.assertEqual(conversations.rename(self.directory, self.collection, self.identity, ""), "Make a cube")
        self.assertEqual(self.title(), "Make a cube")
        self.assertIsNone(SessionStore(self.directory, self.identity).load()["title"])

    def test_rename_writes_the_name_the_list_shows_and_the_chat_keeps_it(self):
        self.chat("Make a cube")
        self.assertEqual(conversations.rename(self.directory, self.collection, self.identity, "Cube study"), "Cube study")
        self.assertEqual(self.title(), "Cube study")
        self.collection.save()
        again = SessionCollection(self.directory)
        self.assertEqual(again.records[self.identity]["title"], "Cube study")
        self.assertEqual(SessionStore(self.directory, self.identity).load()["title"], "Cube study")

    def test_rename_cleans_the_name_it_is_given(self):
        self.chat("Make a cube")
        self.assertEqual(conversations.rename(self.directory, self.collection, self.identity,
                                              "  Cube \n study  "), "Cube study")

    def test_a_name_this_build_does_not_keep_is_dropped_and_the_automatic_one_shows(self):
        state = self.chat("Make a cube")
        state["title"] = "x" * (conversation_title.LIMIT + 1)   # A later build's longer name, or a hand-edited file.
        self.collection.update(state)
        self.assertEqual(self.title(), "Make a cube")

    def test_an_apps_task_tells_its_sessions_apart(self):
        state = SessionStore(self.directory, self.identity).load()
        framed = external_transcript.framed(APP, "Build a wooden chair with four legs")
        state["messages"] = [{"role": "user", "text": "External: " + APP, "request_kind": "external_session",
                              "client": APP},
                             {"role": "user", "text": framed, "request_kind": "external_task", "client": APP}]
        SessionStore(self.directory, self.identity).save(state)
        self.collection.update(state)
        self.assertEqual(self.title(), "Build a wooden chair with four legs")
        # The task row names it from then on: the app's own line is only what it falls back to.
        state["messages"].pop()
        self.collection.update(state)
        self.assertEqual(self.title(), "External: " + APP)

    def test_a_worker_chats_brief_names_it(self):
        state = SessionStore(self.directory, self.identity).load()
        state["messages"] = [{"role": "user", "text": "Build the railings for the bridge, part 2 of 3",
                              "request_kind": "worker_brief"}]
        SessionStore(self.directory, self.identity).save(state)
        self.collection.update(state)
        self.assertEqual(self.title(), "Build the railings for the bridge")


class AutomaticNameCacheTests(unittest.TestCase):
    def test_repeated_collection_updates_do_not_reshorten_the_same_row(self):
        with tempfile.TemporaryDirectory() as directory:
            collection = SessionCollection(directory)
            state = SessionStore(directory, collection.active).load()
            state["messages"] = [{"role": "user", "text": "Build a stone bridge across the river with pillars"}]
            with mock.patch.object(names, "name_of", wraps=names.name_of) as named:
                collection.update(state)
                collection.update(state)
                named.assert_called_once_with(state["messages"][0])
            state["messages"] = [{"role": "user", "text": "Make a cube"}]
            collection.update(state)
            self.assertEqual(collection.records[state["id"]]["title"], "Make a cube")

    def test_collection_uses_the_official_external_display_name_before_a_task_arrives(self):
        with tempfile.TemporaryDirectory() as directory:
            collection = SessionCollection(directory)
            state = SessionStore(directory, collection.active).load()
            state["messages"] = [{"role": "user", "text": "External: claude-code",
                                  "request_kind": "external_session", "client": "claude-code", "app": "claude_code"}]
            collection.update(state)
            self.assertEqual(collection.records[state["id"]]["title"], "External: Claude Code")
            state["messages"].append({"role": "user", "text": external_transcript.framed("claude-code", "Make a cube"),
                                      "request_kind": "external_task", "client": "claude-code"})
            collection.update(state)
            self.assertEqual(collection.records[state["id"]]["title"], "Make a cube")


class HeldStore:
    """A chat's store while another live Angelo has the chat open (or a worker writes it): it refuses with ``error``
    until ``free``, then writes the chat's file as any save would."""

    def __init__(self, directory, identity, error=JournalLeased):
        self.directory, self.identity, self.error, self.free = directory, identity, error, False

    def save(self, state):
        if not self.free:
            raise self.error("Another Angelo has this chat open; this one writes nothing to it")
        SessionStore(self.directory, self.identity).save(state)


class RenameWhileAnotherWindowTests(unittest.TestCase):
    """One state folder, two Angelo windows: the window that does not hold the chat open names it, and its file is
    written when the writer that holds it lets go."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.collection = SessionCollection(self.directory)
        self.identity = self.collection.active
        self.state = SessionStore(self.directory, self.identity).load()
        self.state["messages"] = [{"role": "user", "text": "Make a cube"}]
        SessionStore(self.directory, self.identity).save(self.state)
        self.collection.update(self.state)
        conversations._PENDING.clear()   # A waiting name never travels from one test to the next.
        self.addCleanup(conversations._PENDING.clear)

    def controller(self, error=JournalLeased):
        store = HeldStore(self.directory, self.identity, error)
        return SimpleNamespace(lock=threading.RLock(), state=self.state, store=store), store

    def test_a_chat_open_in_this_window_is_named_at_once_and_written_when_the_writer_lets_go(self):
        for error in (JournalLeased, JournalHosted):   # Another live Angelo, and a worker Blender writing it.
            with self.subTest(error=error.__name__):
                conversations._PENDING.clear()
                controller, store = self.controller(error)
                self.assertEqual(conversations.rename(self.directory, self.collection, self.identity, "Cube study",
                                                      controller), "Cube study")
                self.assertEqual(self.collection.records[self.identity]["title"], "Cube study", "shown at once")
                self.assertTrue(conversations.owed(self.identity))
                self.assertEqual(conversations.write_pending(), 0, "still held: the name keeps waiting")
                self.assertTrue(conversations.owed(self.identity))
                store.free = True
                self.assertEqual(conversations.write_pending(), 1)
                self.assertFalse(conversations.owed())
                self.assertEqual(SessionStore(self.directory, self.identity).load()["title"], "Cube study")

    def test_a_chat_open_in_another_window_keeps_its_name_there(self):
        with mock.patch.object(SessionStore, "save", side_effect=JournalLeased("held by another window")):
            with self.assertRaises(JournalLeased):
                conversations.rename(self.directory, self.collection, self.identity, "Cube study")
        self.assertEqual(self.collection.records[self.identity]["title"], "Make a cube")
        self.assertFalse(conversations.owed())

    def test_a_write_that_fails_for_another_reason_puts_the_name_back(self):
        controller, store = self.controller()
        store.save = mock.Mock(side_effect=OSError(errno.EIO, "I/O error"))
        with self.assertRaises(OSError):
            conversations.rename(self.directory, self.collection, self.identity, "Cube study", controller)
        self.assertNotIn("title", self.state, "a name the chat's file refused is not kept in its state")
        self.assertEqual(self.collection.records[self.identity]["title"], "Make a cube")

    def test_a_name_that_cannot_be_written_at_all_stops_waiting_and_is_not_counted(self):
        controller, store = self.controller()
        self.assertEqual(conversations.rename(self.directory, self.collection, self.identity, "Cube study",
                                              controller), "Cube study")
        store.save = mock.Mock(side_effect=OSError(errno.EIO, "I/O error"))
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(conversations.write_pending(), 0, "nothing was written")
        self.assertIn("could not be saved", printed.getvalue())
        self.assertFalse(conversations.owed(self.identity), "it stops waiting rather than retrying for good")
        self.assertEqual(self.collection.records[self.identity]["title"], "Cube study", "the list still shows it")

    def test_each_profile_names_its_own_chats(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        other = SessionCollection(Path(temporary.name).resolve())
        conversations.rename(self.directory, self.collection, self.identity, "Cube study")
        self.assertEqual(self.collection.records[self.identity]["title"], "Cube study")
        self.assertFalse(any(record["title"] == "Cube study" for record in other.records.values()),
                         "a profile's names stay in its own chat list")

    def test_deleting_a_chat_cancels_its_pending_rename(self):
        controller, store = self.controller()
        conversations.rename(self.directory, self.collection, self.identity, "Hero arch", controller)
        self.assertTrue(conversations.owed(self.identity))
        conversations.delete(self.directory, self.collection.records[self.identity])
        self.assertFalse(conversations.owed(self.identity))
        store.free = True
        self.assertEqual(conversations.write_pending(), 0, "deleted chat must not be resurrected by pending rename")
        self.assertFalse((self.directory / "sessions" / (self.identity + ".json")).exists())


if __name__ == "__main__":
    unittest.main()