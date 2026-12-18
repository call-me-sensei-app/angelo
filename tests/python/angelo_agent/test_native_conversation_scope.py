# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Chat-list scoping ("This file" / "All chats") in ``conversation_scope``, ``conversations_layout``,
``conversations_popover``, ``sessions``, and ``conversations``. No Blender required."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import datetime
import json
import os
import sys
import tempfile
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest import mock

ADDONS = Path(__file__).resolve().parents[3] / "scripts/addons_core"
sys.path.insert(0, str(ADDONS))
from angelo_agent import (consent_cap, conversation_scope, conversations, conversations_layout as layout,  # noqa: E402
                          conversations_popover, session_journal, session_validation, sessions)


def _at(days_ago, hour=12):
    day = datetime.date.today() - datetime.timedelta(days=days_ago)
    return time.mktime(datetime.datetime(day.year, day.month, day.day, hour).timetuple())


class FakeView:
    def __init__(self):
        self.shapes = []
        self.texts = []

    def shape(self, x, y, w, h, color, radius=0):
        self.shapes.append((x, y, w, h, color, radius))

    def text(self, value, x, y, size=14, color=None, **kwargs):
        self.texts.append((value, x, y, size, color))

    def measure(self, text, size=14, font=0):
        return len(text) * 6.5 * (size / 12.0)

    def elide(self, text, width, size=14):
        return text


class DocumentMatchingTests(unittest.TestCase):
    def test_document_id_matches_across_renames_and_symlinks_and_rejects_replaced_file(self):
        doc_a = "a" * 32
        doc_b = "b" * 32
        rec_a = {"id": str(uuid.uuid4()), "document": "/work/old_name.blend", "document_id": doc_a}
        # Same document_id at a renamed path -> matches.
        self.assertTrue(conversation_scope.matches_open(rec_a, (doc_a, "/work/renamed.blend", "/work/renamed.blend")))
        # Different document_id at the EXACT same path (file replaced) -> does NOT match.
        self.assertFalse(conversation_scope.matches_open(rec_a, (doc_b, "/work/old_name.blend", "/work/old_name.blend")))
        # Unsaved scene matching by in-memory document_id -> matches.
        rec_unsaved = {"id": str(uuid.uuid4()), "document": "", "document_id": doc_a}
        self.assertTrue(conversation_scope.matches_open(rec_unsaved, (doc_a, "", "")))

    def test_legacy_path_fallback_matches_realpath_without_statting_recorded_path(self):
        legacy = {"id": str(uuid.uuid4()), "document": "/private/tmp/scene.blend"}
        with mock.patch("os.stat", side_effect=AssertionError("must never stat recorded paths")), \
                mock.patch("os.path.realpath", side_effect=AssertionError("must never realpath recorded paths")):
            self.assertTrue(conversation_scope.matches_open(
                legacy, ("c" * 32, "/tmp/scene.blend", "/private/tmp/scene.blend")))
            self.assertFalse(conversation_scope.matches_open(
                legacy, ("c" * 32, "/tmp/other.blend", "/private/tmp/other.blend")))
            self.assertFalse(conversation_scope.matches_open(
                {"id": str(uuid.uuid4()), "document": ""}, ("c" * 32, "/tmp/scene.blend", "/private/tmp/scene.blend")))

    def test_default_scope_saved_vs_unsaved(self):
        self.assertEqual(conversation_scope.default_scope(("a" * 32, "/work/chair.blend", "/work/chair.blend")), "file")
        self.assertEqual(conversation_scope.default_scope(("a" * 32, "", "")), "all")


class StartupAndLazyBackfillTests(unittest.TestCase):
    def test_session_collection_init_performs_zero_session_file_reads(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            (root / "sessions").mkdir()
            sid = str(uuid.uuid4())
            doc_id = "1" * 32
            chat = {
                "version": 1, "id": sid, "provider": "codex_subscription", "updated": time.time(),
                "messages": [], "results": {}, "invocations": {"version": 1, "closed": False, "entries": {}},
                "document_file": {"id": doc_id, "path": "/proj/hero.blend", "scene": "Scene", "file": None},
            }
            (root / "sessions" / f"{sid}.json").write_text(json.dumps(chat), encoding="utf-8")
            # Legacy conversations.json without "document" or "document_id".
            (root / "conversations.json").write_text(json.dumps({
                "version": 1, "active": sid,
                "sessions": [{"id": sid, "title": "Hero", "provider": "codex_subscription", "updated": 100}],
            }), encoding="utf-8")
            with mock.patch.object(session_journal, "read", side_effect=AssertionError("no startup reads")):
                col = sessions.SessionCollection(root)
            self.assertNotIn("document", col.records[sid])

            # First lazy backfill reads the legacy chat once and persists both document & document_id.
            updated = conversation_scope.backfill(col)
            self.assertEqual(updated, 1)
            self.assertEqual(col.records[sid]["document"], "/proj/hero.blend")
            self.assertEqual(col.records[sid]["document_id"], doc_id)

            # Second backfill reads ZERO files (even after reloading SessionCollection from disk).
            col2 = sessions.SessionCollection(root)
            self.assertEqual(col2.records[sid]["document"], "/proj/hero.blend")
            self.assertEqual(col2.records[sid]["document_id"], doc_id)
            with mock.patch.object(session_journal, "read", side_effect=AssertionError("must not re-read")):
                self.assertEqual(conversation_scope.backfill(col2), 0)

    def test_backfill_marks_unsaved_legacy_chat_empty_and_reads_appended_journal(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            (root / "sessions").mkdir()
            sid_unsaved = str(uuid.uuid4())
            sid_journal = str(uuid.uuid4())
            doc_id = "2" * 32
            base_unsaved = {"version": 1, "id": sid_unsaved, "provider": "codex_subscription", "updated": 100,
                            "messages": []}
            (root / "sessions" / f"{sid_unsaved}.json").write_text(json.dumps(base_unsaved), encoding="utf-8")
            # Chat whose document_file was appended in a later journal record (not in base JSON).
            store = sessions.SessionStore(root, sid_journal)
            state = store.new()
            state["id"] = sid_journal
            store.save(state)
            state["document_file"] = {"id": doc_id, "path": "/proj/journaled.blend", "scene": "Scene", "file": None}
            store.save(state)
            self.assertEqual(store.last_write, "append", "second save appends a journal record")
            (root / "conversations.json").write_text(json.dumps({
                "version": 1, "active": sid_journal,
                "sessions": [
                    {"id": sid_unsaved, "title": "Unsaved", "provider": "codex_subscription", "updated": 100},
                    {"id": sid_journal, "title": "Journaled", "provider": "codex_subscription", "updated": 200},
                ],
            }), encoding="utf-8")

            col = sessions.SessionCollection(root)
            self.assertEqual(conversation_scope.backfill(col), 2)
            self.assertEqual(col.records[sid_unsaved]["document"], "")
            self.assertNotIn("document_id", col.records[sid_unsaved])
            self.assertEqual(col.records[sid_journal]["document"], "/proj/journaled.blend")
            self.assertEqual(col.records[sid_journal]["document_id"], doc_id)

            # Never re-reads the unsaved legacy chat on subsequent opens.
            with mock.patch.object(session_journal, "read", side_effect=AssertionError("unsaved already stamped")):
                self.assertEqual(conversation_scope.backfill(col), 0)

    def test_index_record_validation_and_delete_undo_preserve_scope(self):
        sid = str(uuid.uuid4())
        doc_id = "3" * 32
        valid = session_validation.index_record({
            "id": sid, "title": "Lamp", "provider": "codex_subscription", "updated": 100,
            "document": "/proj/lamp.blend", "document_id": doc_id,
        })
        self.assertEqual(valid["document"], "/proj/lamp.blend")
        self.assertEqual(valid["document_id"], doc_id)
        # Invalid document_id or surrogate document string is dropped safely.
        bad = session_validation.index_record({
            "id": sid, "title": "Bad", "provider": "codex_subscription", "updated": 100,
            "document": "\ud800", "document_id": "not-32-hex",
        })
        self.assertNotIn("document", bad)
        self.assertNotIn("document_id", bad)

        # Delete -> Restore preserves document & document_id so Undo keeps "This file" membership.
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            (root / "sessions").mkdir()
            (root / "sessions" / f"{sid}.json").write_text(json.dumps({"version": 1, "id": sid, "messages": []}),
                                                           encoding="utf-8")
            conversations.delete(root, valid)
            listed = conversations.entries(root)
            self.assertEqual(listed[0]["record"]["document"], "/proj/lamp.blend")
            self.assertEqual(listed[0]["record"]["document_id"], doc_id)
            restored = conversations.restore(root, sid)
            self.assertEqual(restored["record"]["document"], "/proj/lamp.blend")
            self.assertEqual(restored["record"]["document_id"], doc_id)


class LayoutPopoverAndKeyboardTests(unittest.TestCase):
    def test_scope_filtering_empty_states_and_search_ignores_scope(self):
        now = _at(0, 18)
        doc_a, doc_b = "a" * 32, "b" * 32
        rec_a = {"id": "a", "title": "Chair", "updated": _at(0), "document": "/work/chair.blend", "document_id": doc_a}
        rec_b = {"id": "b", "title": "Table", "updated": _at(0), "document": "/work/table.blend", "document_id": doc_b}
        open_a = (doc_a, "/work/chair.blend", "/work/chair.blend")
        open_c = ("c" * 32, "/work/new.blend", "/work/new.blend")

        # Scope "file" keeps only chats matching open_a.
        rows_file = layout.rows([rec_a, rec_b], None, {"scope": "file"}, now=now, open_doc=open_a)
        self.assertEqual([(r["kind"], r.get("id")) for r in rows_file],
                         [("scope", None), ("new", None), ("heading", None), ("chat", "a")])
        self.assertEqual([rows_file[i]["kind"] for i in layout.stops(rows_file)], ["scope", "new", "chat"])

        # Scope "all" shows both.
        rows_all = layout.rows([rec_a, rec_b], None, {"scope": "all"}, now=now, open_doc=open_a)
        self.assertEqual([r["id"] for r in rows_all if r["kind"] == "chat"], ["a", "b"])

        # Scope "file" with no matching chats shows NO_FILE_CHATS note.
        rows_empty_file = layout.rows([rec_a, rec_b], None, {"scope": "file"}, now=now, open_doc=open_c)
        self.assertEqual([(r["kind"], r.get("label")) for r in rows_empty_file],
                         [("scope", None), ("new", None), ("note", conversation_scope.NO_FILE_CHATS)])

        # Scope "all" with zero chats shows NO_CHATS note.
        rows_empty_all = layout.rows([], None, {"scope": "all"}, now=now, open_doc=open_c)
        self.assertEqual([(r["kind"], r.get("label")) for r in rows_empty_all],
                         [("scope", None), ("new", None), ("note", conversation_scope.NO_CHATS)])

        # Search hides scope row and returns matches across all files.
        rows_search = layout.rows([rec_a, rec_b], [(rec_b, "table snippet")], {"scope": "file"}, now=now, open_doc=open_a)
        self.assertEqual([r["kind"] for r in rows_search], ["chat"])
        self.assertEqual(rows_search[0]["id"], "b")

    def test_scope_chips_are_disjoint_in_ltr_and_rtl_and_register_hits(self):
        rect = (13.0, 400.0, 390.0, float(layout.SCOPE))
        left, right = conversation_scope.chip_rects(rect)
        region_w = 500
        for scale in (0.7, 1.0, 1.25, 1.5, 2.0):
            for rtl in (False, True):
                boxes = []
                for x, y, w, h in (left, right):
                    bx = (region_w - (x + w) * scale) if rtl else (x * scale)
                    boxes.append(consent_cap.inward(bx, y * scale, w * scale, h * scale, exact=False))
                self.assertTrue(all(boxes))
                ax, ay, aw, ah = boxes[0]
                bx, by, bw, bh = boxes[1]
                overlaps = ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah
                self.assertFalse(overlaps, f"scale={scale} rtl={rtl} {boxes}")

        view = FakeView()
        state = {"popup_hits": []}
        popup = {"scope": "file", "hover": None}
        conversation_scope.draw_row(
            view, state, popup, rect, (0, 0, 500, 600), 500, 600,
            conversations_popover._hit, conversations_popover._lit,
        )
        self.assertEqual([(action, val) for _, action, val in state["popup_hits"]],
                         [("popup_conversations_scope", "file"), ("popup_conversations_scope", "all")])

    def test_keyboard_toggles_scope_when_focused_on_scope_row(self):
        from angelo_agent.ui_kit_field import FieldState

        popup = {
            "conversations": True, "page": "list", "scope": "file", "search": FieldState(editing=True),
            "rows": [{"kind": "scope", "id": None, "scope": "file"}, {"kind": "new", "id": None}],
            "cursor": 0, "keyboard": True, "deleted": [],
        }
        state = {"popover": popup}
        ctx = types.SimpleNamespace(window_manager=types.SimpleNamespace(clipboard=""))
        ctrl = types.SimpleNamespace(state={"id": "c1"}, selection_connection_id="conn")

        def ev(kind):
            return types.SimpleNamespace(type=kind, value="PRESS", ctrl=False, oskey=False, shift=False,
                                         alt=False, unicode="")

        with mock.patch.object(conversations_popover, "dispatch",
                               side_effect=lambda c, ctl, st, act, val: conversation_scope.apply_scope(st["popover"], val)) as disp:
            conversations_popover.key(ctx, ctrl, state, ev("RET"))
            self.assertEqual(popup["scope"], "all")
            self.assertEqual(popup["cursor"], 0)
            conversations_popover.key(ctx, ctrl, state, ev("LEFT_ARROW"))
            self.assertEqual(popup["scope"], "file")
            conversations_popover.key(ctx, ctrl, state, ev("RIGHT_ARROW"))
            self.assertEqual(popup["scope"], "all")
            conversations_popover.key(ctx, ctrl, state, ev("SPACE"))
            self.assertEqual(popup["scope"], "file")
            self.assertEqual(disp.call_count, 4)


if __name__ == "__main__":
    unittest.main()
