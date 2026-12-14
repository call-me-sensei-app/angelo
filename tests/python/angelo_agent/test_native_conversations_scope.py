# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Conversations list opens on this file's chats, and every chat records the file it works on.

Why: a chat list belongs to a profile (one ``ANGELO_STATE_DIR``), not to a .blend, so a window that opens another
file still shows every chat that profile ever made. The record carries its ``document`` and the list filters on it, with All
chats a click away; a search still covers every chat. Contract: doc/angelo/agent_chat.rst, "Editor and conversations".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import os
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import conversations, conversations_delete, conversations_layout as layout  # noqa: E402
from angelo_agent.sessions import SessionCollection, SessionStore  # noqa: E402

DOC = str(Path("D:/Work/Project/chair.blend"))
OTHER = str(Path("D:/Work/Other/scene.blend"))


def record(identity, updated, document=None):
    item = {"id": identity, "title": identity.upper(), "provider": "codex_subscription", "updated": updated}
    if document:
        item["document"] = document
    return item


class SameDocumentTests(unittest.TestCase):
    def test_the_same_file_as_written_with_host_case_semantics(self):
        self.assertTrue(layout.same_document("/work/chair.blend", "\\work\\chair.blend"))
        self.assertTrue(layout.same_document("D:/Work/Project/chair.blend", DOC))
        self.assertEqual(layout.same_document("d:/work/project/CHAIR.blend", DOC), os.name == "nt")
        self.assertFalse(layout.same_document(DOC, OTHER))
        self.assertFalse(layout.same_document(None, DOC))
        self.assertFalse(layout.same_document(DOC, ""))


class RowTests(unittest.TestCase):
    def found(self, scope="file", document=DOC, matches=None, records=None):
        records = records if records is not None else [record("a", 3, DOC), record("b", 2, OTHER), record("c", 1)]
        return layout.rows(records, matches, {}, scope=scope, document=document, now=time.time())

    def test_the_file_scope_lists_only_this_files_chats(self):
        found = self.found()
        self.assertEqual(found[0]["kind"], "scope")
        self.assertEqual(found[0]["scope"], "file")
        self.assertEqual([row["record"]["id"] for row in found if row["kind"] == "chat"], ["a"])

    def test_all_chats_lists_every_chat(self):
        found = self.found(scope="all")
        self.assertEqual([row["record"]["id"] for row in found if row["kind"] == "chat"], ["a", "b", "c"])

    def test_a_chat_with_no_recorded_file_is_not_this_files(self):
        found = self.found(records=[record("c", 1)])
        self.assertEqual([row["kind"] for row in found][:2], ["scope", "new"])
        self.assertEqual(found[-1]["kind"], "note")
        self.assertEqual(found[-1]["label"], layout.NO_FILE_CHATS)

    def test_a_search_covers_every_chat_and_hides_the_scope(self):
        found = self.found(matches=[(record("b", 2, OTHER), "a snippet")])
        kinds = [row["kind"] for row in found]
        self.assertNotIn("scope", kinds, "a search is how an older chat is found: it is never filtered")
        self.assertEqual([row["record"]["id"] for row in found if row["kind"] == "chat"], ["b"])

    def test_the_scope_row_is_a_keyboard_stop(self):
        found = self.found()
        self.assertIn(0, layout.stops(found))


class RecordTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.collection = SessionCollection(self.directory)
        self.identity = self.collection.active

    def test_the_record_carries_the_file_the_chat_works_on(self):
        state = SessionStore(self.directory, self.identity).load()
        state["document_file"] = {"id": None, "path": DOC, "scene": "Scene", "file": None}
        self.collection.update(state)
        self.assertEqual(self.collection.records[self.identity]["document"], DOC)
        self.collection.save()
        again = SessionCollection(self.directory)
        self.assertEqual(again.records[self.identity]["document"], DOC)

    def test_a_chat_saved_before_the_record_carried_it_is_filled_in_once(self):
        identity = str(uuid.uuid4())
        state = SessionStore(self.directory, identity).new()
        state["document_file"] = {"id": None, "path": DOC, "scene": "Scene", "file": None}
        SessionStore(self.directory, identity).save(state)
        (self.directory / "conversations.json").write_text(json.dumps(
            {"version": 1, "active": identity,
             "sessions": [{"id": identity, "title": "Old chat", "provider": "codex_subscription", "updated": 1.0}]}),
            encoding="utf-8")
        opened = SessionCollection(self.directory)
        self.assertEqual(opened.records[identity]["document"], DOC, "read from the chat's own base line")
        opened.save()
        saved = json.loads((self.directory / "conversations.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["sessions"][0]["document"], DOC, "and the list keeps it")

    def test_index_recovery_fills_document_before_the_first_file_scope(self):
        state = SessionStore(self.directory, self.identity).load()
        state["document_file"] = {"id": None, "path": DOC, "scene": "Scene", "file": None}
        SessionStore(self.directory, self.identity).save(state)
        self.collection.path.write_text("{broken index", encoding="utf-8")
        opened = SessionCollection(self.directory)
        self.assertEqual(opened.records[self.identity]["document"], DOC)
        found = layout.rows(opened.ordered(), None, {}, scope="file", document=DOC)
        self.assertEqual([row["id"] for row in found if row["kind"] == "chat"], [self.identity])

    def test_undo_restores_file_scope_without_waiting_for_a_restart(self):
        state = SessionStore(self.directory, self.identity).load()
        state["document_file"] = {"id": None, "path": DOC, "scene": "Scene", "file": None}
        SessionStore(self.directory, self.identity).save(state)
        self.collection.update(state)
        conversations.delete(self.directory, self.collection.records[self.identity])
        self.collection.records.pop(self.identity)
        ui = SimpleNamespace(_sessions=self.collection, state_directory=lambda: self.directory)
        with mock.patch.object(conversations_delete, "search_index"):
            restored = conversations_delete.restore(ui, self.identity, switch=mock.Mock())
        self.assertEqual(restored["document"], DOC)
        found = layout.rows(self.collection.ordered(), None, {}, scope="file", document=DOC)
        self.assertEqual([row["id"] for row in found if row["kind"] == "chat"], [self.identity])
        self.assertTrue((self.directory / "sessions" / (self.identity + ".json")).exists())

    def test_a_record_without_a_readable_file_is_left_unscoped(self):
        identity = str(uuid.uuid4())
        SessionStore(self.directory, identity).save(SessionStore(self.directory, identity).new())
        (self.directory / "conversations.json").write_text(json.dumps(
            {"version": 1, "active": identity,
             "sessions": [{"id": identity, "title": "Old", "provider": "codex_subscription", "updated": 1.0}]}),
            encoding="utf-8")
        opened = SessionCollection(self.directory)
        self.assertIsNone(opened.records[identity].get("document"))
        self.assertEqual([row["record"]["id"] for row in
                          layout.rows(opened.ordered(), None, {}, scope="file", document=DOC, now=time.time())
                          if row["kind"] == "chat"], [])


if __name__ == "__main__":
    unittest.main()
