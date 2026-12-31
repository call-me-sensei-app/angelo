# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform session continuity and session inheritance regression tests.

Covers the crash-recovery & session-continuity failure modes across macOS, Windows, and Linux:
1. Unstamped `.blend` file -> chat -> crash before Save -> reopen same file auto-rebinds (including
   legacy v4.0.x chats), stays visible in "This file", keeps crash-resume Continue & Restore working,
   and `File > Revert` rebinds cleanly; externally overwritten or no-inode unstamped files offer
   `CHANGED` instead of dead-ending; stamped files replaced by unstamped files still fail closed.
2. Multi-chat Angelo save ledger (`<state>/document-saves.json`): saving in Chat B rotates Blender's
   inode without falsely telling Chat A the file changed outside Angelo, while external replacements
   are still rejected and offered `CHANGED`.
3. Native C++ Auto Save / Last Session recovery bridge (`set_document_id` / `recovered_document`):
   both unsaved (`Untitled`) scenes and unstamped `.blend` files recovered via Auto Save or Last
   Session rebind waiting chats cleanly.
4. Cross-platform path normalization (macOS NFD vs NFC) in `document_identity` and `document_file_identity`.
5. Session inheritance (`session_inherit`): carries bounded, redacted goals, reply, Project Brief,
   planned steps, and crash journal summary into a new chat bound to the open file; strips
   `person_only` notices, secrets, and stale handles; arms `RecoveryBarrier.arm_continue`; round-trips
   through `SessionStore` with zero `HISTORY_WARNING`; and exposes "Continue in new chat" pills on
   all blocked/waiting/changed/offer notice cards.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import copy
import importlib
import json
import os
import sys
import tempfile
import types
import unicodedata
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from test_native_document_identity import Base, Scene, identity  # noqa: E402
from test_native_document_identity_breakit import Launch  # noqa: E402
from angelo_agent import (  # noqa: E402
    chat_workspace_retention,
    context_rebase,
    conversation_scope,
    conversations_layout,
    crash_resume,
    crash_resume_ui,
    document_continuity as continuity,
    document_file_identity,
    document_offer,
    document_scene,
    document_work,
    routing,
    session_inherit,
    session_inherit_payload,
    session_inherit_ui,
    sessions,
)
from angelo_agent.controller import Controller  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402


class ContinuityLaunch(Launch):
    """Launch fixture whose mock file_identity records OS generation evidence [size, mtime_ns], matching real os.stat."""

    def setUp(self):
        super().setUp()
        orig_ident = self.blender.file_identity

        def file_identity_with_gen(path):
            ident = orig_ident(path)
            if ident is not None:
                document_file_identity.note_gen(path, SimpleNamespace(st_size=4096, st_mtime_ns=ident[1] * 1_000_000_000))
            else:
                document_file_identity.note_gen(None, None)
            return ident

        self.blender.file_identity = file_identity_with_gen
        for name in ("file_identity", "saved_file_identity"):
            patcher = mock.patch.object(identity, name, file_identity_with_gen)
            patcher.start()
            self.addCleanup(patcher.stop)


class UnstampedBlendContinuityTests(ContinuityLaunch):
    """Opening an existing unstamped `.blend` (never saved in Angelo) and crashing before Save."""

    def open_unstamped(self, name="hero.blend"):
        path = self.blender.path(name)
        if path not in self.blender.disk:
            self.blender.disk[path] = [("Scene", {})]
        self.blender.open(name)
        return path

    def test_unstamped_file_crash_before_save_then_reopen_auto_rebinds(self):
        self.open_unstamped("hero.blend")
        self.assertNotIn(identity.PROPERTY, self.blender.ui.bpy.data.scenes[0], "open never mutates scene")
        chat = self.chat()
        generation = chat.state["task_memory"]["generation"]
        # Crash before Ctrl+S: hero.blend on disk still has NO _angelo_document_id.
        restored = self.quit_and_restore(chat)
        self.assertIsNotNone(restored.awaited_file, "waits on startup home file")
        self.blender.open("hero.blend")
        self.assert_bound(restored)
        self.assertIsNone(document_scene.refusal(restored))
        self.assertGreater(restored.state["task_memory"]["generation"], generation, "scene memory marked stale")
        self.assertNotIn(identity.PROPERTY, self.blender.ui.bpy.data.scenes[0], "reopen still never mutates scene")

    def test_legacy_v403_unstamped_chat_offers_confirmation_instead_of_silently_autobinding(self):
        """P0-4: legacy record lacking stamped/gen preserves uncertainty, offers CHANGED, and rebinds on Continue."""
        path = self.open_unstamped("legacy.blend")
        file_id = self.blender.file_identity(path)
        chat = self.chat()
        # Simulate a legacy v4.0.3 chat saved with a different random ephemeral ID, no stamped bit, and no gen.
        chat.state["document_file"] = {"id": "1" * 32, "path": path, "scene": "Scene", "file": file_id}
        restored = self.quit_and_restore(chat)
        self.blender.open("legacy.blend")
        self.assertIsNone(restored.document, "legacy record without stamped/gen must not silently auto-rebind")
        self.assertTrue(document_offer.standing(restored))
        self.assertEqual(document_offer.card(restored)[0], document_offer.CHANGED)
        self.assertTrue(document_offer.continue_with_open_file(restored, self.blender.ui))
        self.assert_bound(restored)

    def test_unstamped_file_revert_rebinds_instead_of_invalidating(self):
        self.open_unstamped("hero.blend")
        chat = self.chat()
        self.blender.open("hero.blend")   # File > Revert on an unstamped file.
        self.assert_bound(chat)

    def test_unstamped_file_externally_rewritten_offers_changed_never_autobinds(self):
        path = self.open_unstamped("hero.blend")
        chat = self.chat()
        restored = self.quit_and_restore(chat)
        # External tool replaces hero.blend on disk (new list -> new OS file_identity, still unstamped).
        self.blender.disk[path] = [("Scene", {})]
        self.blender.open("hero.blend")
        self.assertIsNone(restored.document, "never auto-binds to an externally rewritten file")
        self.assertIsNotNone(restored.awaited_file)
        self.assertTrue(document_offer.standing(restored))
        template, fields = document_offer.card(restored)
        self.assertEqual(template, document_offer.CHANGED)
        self.assertTrue(fields["file"].endswith("hero.blend"))
        self.assertTrue(document_offer.continue_with_open_file(restored, self.blender.ui))
        self.assert_bound(restored)

    def test_unstamped_file_on_no_inode_fs_offers_changed_never_autobinds(self):
        self.open_unstamped("fat_drive.blend")
        with mock.patch.object(identity, "file_identity", lambda _path: None):
            chat = self.chat()
            restored = self.quit_and_restore(chat)
            self.blender.open("fat_drive.blend")
            self.assertIsNone(restored.document)
            self.assertTrue(document_offer.standing(restored))
            self.assertEqual(document_offer.card(restored)[0], document_offer.CHANGED)
            self.assertTrue(document_offer.continue_with_open_file(restored, self.blender.ui))
        self.assert_bound(restored)

    def test_different_unstamped_file_still_invalidates_and_never_offers(self):
        self.open_unstamped("hero.blend")
        chat = self.chat()
        self.open_unstamped("other.blend")
        self.assert_invalidated(chat)
        # And for a waiting chat: opening a different unstamped file offers nothing.
        self.open_unstamped("hero.blend")
        waiting = self.quit_and_restore(self.chat())
        self.open_unstamped("other.blend")
        self.assertIsNone(waiting.document)
        self.assertFalse(document_offer.standing(waiting))

    def test_stamped_file_replaced_by_unstamped_file_fails_closed(self):
        self.blender.save("stool.blend")
        chat = self.chat()
        path = self.blender.path("stool.blend")
        # Replace stamped stool.blend with an unstamped file (no _angelo_document_id).
        self.blender.disk[path] = [("Scene", {})]
        self.blender.open("stool.blend")
        self.assert_invalidated(chat)

    def test_unstamped_chat_crash_resume_and_restore_work_after_reopen(self):
        self.open_unstamped("hero.blend")
        chat = self.chat()
        chat.state["messages"][-1][crash_resume.OPEN] = {"pid": 999999999, "run": "dead-run"}
        restored = self.quit_and_restore(chat)
        with mock.patch.object(crash_resume, "_alive", return_value=False):
            crash_resume_ui.offer(restored)
            self.assertFalse(crash_resume_ui.stands(restored), "cannot continue while waiting for its file")
            self.blender.open("hero.blend")
            self.assert_bound(restored)
            self.assertTrue(crash_resume_ui.stands(restored), "Continue stands immediately after reopen")
            operator = SimpleNamespace(report=mock.Mock())
            self.assertFalse(document_offer.refused(operator, restored), "Restore is unblocked")

    def test_unstamped_file_stays_visible_in_this_file_scope_after_crash(self):
        path = self.open_unstamped("hero.blend")
        chat = self.chat()
        rec = conversation_scope.stamp_record({"id": chat.state["id"], "title": "Hero"}, chat.state)
        self.assertEqual(rec["document"], path)
        self.assertNotIn("document_id", rec, "ephemeral unstamped ID must not be indexed")
        # Simulate crash & reopen of the same unstamped file (new random in-memory ID).
        self.quit_and_restore(chat)
        self.blender.open("hero.blend")
        open_doc = conversation_scope.open_document(self.blender.ui)
        self.assertIsNone(open_doc[0], "unstamped file uses path matching instead of ephemeral random ID")
        self.assertTrue(conversation_scope.matches_open(rec, open_doc))

    def test_stamped_chat_never_auto_rebinds_to_unstamped_even_after_ledger_eviction(self):
        """P0-3: explicit stamped=True fails closed even if document-saves.json was deleted/evicted."""
        self.blender.save("stamped.blend")
        chat = self.chat()
        self.assertTrue(chat.state["document_file"].get("stamped"))
        # Wipe the ledger completely so was_stamped() has no ledger record.
        ledger = Path(self.blender.ui.state_directory()) / continuity.FILE_NAME
        if ledger.exists():
            ledger.unlink()
        continuity._ledgers.clear()
        path = self.blender.path("stamped.blend")
        # Replace with an unstamped copy carrying the SAME file_identity (worst-case spoofing/overwrite).
        self.blender.disk[path] = [("Scene", {})]
        self.blender.open("stamped.blend")
        self.assert_invalidated(chat)

    def test_unstamped_in_place_rewrite_with_same_inode_offers_changed(self):
        """P1-3: same inode but changed [size, mtime_ns] generation never auto-rebinds an unstamped file."""
        path = self.blender.path("inplace.blend")
        self.blender.disk[path] = [("Scene", {})]
        read_meta = [path, 1, 77777, 1000, 100, 0]
        native = types.ModuleType("_bpy")
        native._angelo_saved = SimpleNamespace(
            set_document_id=lambda *args: None,
            recovered_document=lambda: None,
            saved_file=lambda: None,
            read_file=lambda: tuple(read_meta),
        )
        with mock.patch.dict(sys.modules, {"_bpy": native}), \
                mock.patch.object(identity, "loaded_file_identity",
                                  lambda p: document_file_identity.at_load(p, identity.file_identity, identity.same_file)):
            self.blender.open("inplace.blend")
            chat = self.chat()
            self.assertEqual(chat.state["document_file"].get("gen"), [1000, 100])
            restored = self.quit_and_restore(chat)
            # Reopen same inode (dev=1, ino=77777) with mutated [size, mtime_ns].
            read_meta[3], read_meta[4] = 2048, 999
            self.blender.open("inplace.blend")
        self.assertIsNone(restored.document, "in-place external rewrite must not auto-rebind")
        self.assertTrue(document_offer.standing(restored))
        self.assertEqual(document_offer.card(restored)[0], document_offer.CHANGED)

    def test_list_valued_document_id_property_never_raises_typeerror(self):
        """P2-7: unhashable list-valued _angelo_document_id custom property degrades cleanly to conflicting."""
        scene = Scene("Scene", {identity.PROPERTY: ["bad", "list"]})
        self.assertEqual(identity.stored_state([scene]), (None, "conflicting"))

    def test_file_a_to_b_and_back_to_a_automatically_rebinds_without_new_chat(self):
        """P1-6: switching File A -> File B -> File A automatically rebinds Chat A."""
        self.blender.save("file_a.blend")
        chat_a = self.chat()
        self.open_unstamped("file_b.blend")
        self.assertTrue(chat_a.document_invalid, "switched to another file")
        self.blender.open("file_a.blend")
        self.assertFalse(chat_a.document_invalid, "reopening File A must clear invalidation")
        self.assertEqual(chat_a.document, self.blender.ui.document_key())
        self.assertIsNone(chat_a.awaited_file)
        self.assertIsNone(document_scene.refusal(chat_a))

    def test_inplace_save_refreshes_waiting_offer_while_save_as_withdraws(self):
        """P2-5: in-place Save refreshes a standing offer; Save As withdraws it."""
        self.blender.save("orig.blend")
        restored = self.quit_and_restore(self.chat())
        # External overwrite triggers standing CHANGED offer.
        path = self.blender.path("orig.blend")
        self.blender.disk[path] = copy.deepcopy(self.blender.disk[path])
        self.blender.open("orig.blend")
        self.assertTrue(document_offer.standing(restored))
        # In-place Ctrl+S rotates inode; standing offer refreshes to the new file identity.
        self.blender.save("orig.blend")
        self.assertTrue(document_offer.standing(restored))
        self.assertEqual(restored.offered_file[2], self.blender.file_identity(path))
        # Save As to another path withdraws the standing offer.
        self.blender.save("copy.blend")
        self.assertFalse(document_offer.standing(restored))

    def test_nested_save_stack_and_save_post_fail_preserve_outer_state(self):
        """P2-6: nested stamp + _save_failed cleanly pops only the inner frame."""
        self.blender.save("outer.blend")
        chat = self.chat()
        before_len = len(identity._saving)
        outer_path = self.blender.path("outer.blend")
        identity.stamp(self.blender.ui, outer_path)
        identity.stamp(self.blender.ui, self.blender.path("inner.blend"))
        self.assertEqual(len(identity._saving), before_len + 2)
        identity._save_failed(self.blender.path("inner.blend"))
        self.assertEqual(len(identity._saving), before_len + 1)
        identity.after_save(self.blender.ui)
        self.assertEqual(len(identity._saving), before_len)
        self.assert_bound(chat)

    def test_conversation_scope_keeps_unstamped_chat_a_visible_after_chat_b_stamps(self):
        """P1-2: Chat A on unstamped file stays under This file after Chat B saves & stamps it."""
        path = self.open_unstamped("hero.blend")
        chat_a = self.session_chat()
        rec_a = conversation_scope.stamp_record({"id": chat_a.state["id"], "title": "Hero A"}, chat_a.state)
        self.assertNotIn("document_id", rec_a, "ephemeral unstamped ID must not be indexed in conversations.json")
        self.chats.remove(chat_a)
        self.blender.quit(chat_a)
        # Reopen hero.blend and stamp it via Chat B.
        self.blender.open("hero.blend")
        self.session_chat()
        self.blender.save("hero.blend")
        open_doc = conversation_scope.open_document(self.blender.ui)
        self.assertIsNotNone(open_doc[0], "file is now stamped")
        state_dir = self.blender.ui.state_directory()
        self.assertTrue(conversation_scope.matches_open(rec_a, open_doc, state_dir=state_dir))
        # A different previously stamped file at the same path still fails closed.
        foreign_stamped = {"id": "other", "document": path, "document_id": "f" * 32}
        self.assertFalse(conversation_scope.matches_open(foreign_stamped, open_doc, state_dir=state_dir))


class AngeloSaveLedgerTests(ContinuityLaunch):
    """Multi-chat saves rotate Blender's inode without triggering false 'changed outside Angelo'."""

    def test_save_in_second_chat_rotates_inode_without_false_external_change_warning(self):
        self.blender.save("stool.blend")
        chat_a = self.session_chat()
        file_1 = list(chat_a.state["document_file"]["file"])
        # Quit so chat_a is on disk (not in ui._controllers).
        self.chats.remove(chat_a)
        self.blender.quit(chat_a)
        # Reopen stool.blend and save via chat_b (rotates inode from file_1 -> file_2).
        self.blender.open("stool.blend")
        chat_b = self.session_chat()
        self.blender.save("stool.blend")
        file_2 = list(chat_b.state["document_file"]["file"])
        self.assertNotEqual(file_1, file_2, "Blender save writes a new file and renames it into place")
        # Now restore chat_a from disk while stool.blend (file_2) is open.
        restored_a = Controller(chat_a.store.directory, session_id=chat_a.store.session_id)
        self.chats.append(restored_a)
        identity.restore(restored_a, self.blender.ui)
        self.assert_bound(restored_a)
        self.assertEqual(restored_a.state["document_file"]["file"], file_2)

    def test_external_overwrite_after_angelo_save_still_rejected_and_offered(self):
        self.blender.save("stool.blend")
        chat_a = self.session_chat()
        self.chats.remove(chat_a)
        self.blender.quit(chat_a)
        # External tool overwrites stool.blend (same ID, unrecorded inode).
        path = self.blender.path("stool.blend")
        self.blender.disk[path] = copy.deepcopy(self.blender.disk[path])
        self.blender.open("stool.blend")
        restored_a = Controller(chat_a.store.directory, session_id=chat_a.store.session_id)
        self.chats.append(restored_a)
        identity.restore(restored_a, self.blender.ui)
        self.assertIsNone(restored_a.document, "external overwrite must never auto-bind")
        self.assertTrue(document_offer.standing(restored_a))
        self.assertEqual(document_offer.card(restored_a)[0], document_offer.CHANGED)

    def test_unverified_save_identity_clears_ledger_latest(self):
        self.blender.save("stool.blend")
        chat_a = self.session_chat()
        self.chats.remove(chat_a)
        self.blender.quit(chat_a)
        self.blender.open("stool.blend")
        native = types.ModuleType("_bpy")
        native._angelo_saved = SimpleNamespace(saved_file=lambda: None)
        with mock.patch.dict(sys.modules, {"_bpy": native}), \
                mock.patch.object(identity, "saved_file_identity", lambda _p: None):
            self.blender.save("stool.blend")
        # Reopen the file; ledger has latest=None so chat_a must NOT auto-rebind via ledger.
        path = self.blender.path("stool.blend")
        self.blender.disk[path] = copy.deepcopy(self.blender.disk[path])
        self.blender.open("stool.blend")
        restored_a = Controller(chat_a.store.directory, session_id=chat_a.store.session_id)
        self.chats.append(restored_a)
        identity.restore(restored_a, self.blender.ui)
        self.assertIsNone(restored_a.document)
        self.assertTrue(document_offer.standing(restored_a))

    def test_unstamped_chat_rebinds_after_another_chat_stamps_the_same_file(self):
        path = self.blender.path("hero.blend")
        self.blender.disk[path] = [("Scene", {})]
        self.blender.open("hero.blend")
        chat_a = self.session_chat()
        self.chats.remove(chat_a)
        self.blender.quit(chat_a)
        # Reopen unstamped hero.blend, start chat_b, and press Ctrl+S (stamps hero.blend!).
        self.blender.open("hero.blend")
        self.session_chat()
        self.blender.save("hero.blend")
        # Now restore chat_a (which held the pre-save unstamped file_identity): it should auto-rebind!
        restored_a = Controller(chat_a.store.directory, session_id=chat_a.store.session_id)
        self.chats.append(restored_a)
        identity.restore(restored_a, self.blender.ui)
        self.assert_bound(restored_a)

    def test_predecessor_chain_breaks_on_external_replacement_between_angelo_saves(self):
        """P0-4: X->Y (Angelo), external Y->Z, Angelo Z->W must NOT auto-rebind Chat A (at X) to W."""
        self.blender.save("stool.blend")
        chat_a = self.session_chat()
        self.chats.remove(chat_a)
        self.blender.quit(chat_a)
        # External tool replaces stool.blend (Y -> Z, same doc ID, unrecorded inode).
        path = self.blender.path("stool.blend")
        self.blender.disk[path] = copy.deepcopy(self.blender.disk[path])
        self.blender.open("stool.blend")
        # Another Angelo session saves Z -> W (ledger head was Y, loaded prev is Z != Y -> chain resets!).
        self.session_chat()
        self.blender.save("stool.blend")
        # Restoring Chat A (bound to X) must NOT bridge across the external edit Z into W.
        restored_a = Controller(chat_a.store.directory, session_id=chat_a.store.session_id)
        self.chats.append(restored_a)
        identity.restore(restored_a, self.blender.ui)
        self.assertIsNone(restored_a.document, "external replacement must break predecessor chain")
        self.assertTrue(document_offer.standing(restored_a))
        self.assertEqual(document_offer.card(restored_a)[0], document_offer.CHANGED)

    def test_save_as_isolates_destination_ledger_from_source_chain(self):
        """P1-8: Save As into dst.blend must not inherit src.blend's predecessor chain."""
        self.blender.save("src.blend")
        src_chat = self.session_chat()
        src_file = list(src_chat.state["document_file"]["file"])
        self.blender.save("dst.blend")   # Save As to a brand-new path.
        dst_path = self.blender.path("dst.blend")
        dst_file = self.blender.file_identity(dst_path)
        doc_id = src_chat.state["document_file"]["id"]
        self.assertFalse(
            continuity.saved_by_angelo(
                self.blender.ui.state_directory(), doc_id, dst_path, src_file, dst_file, identity.same_file,
            ),
            "Save As must isolate destination ledger chain from source file",
        )

    def test_ledger_long_chain_128bit_windows_ino_malformed_updated_and_draw_cache(self):
        """P0-2/P1-4/P1-9/P2-4/P2-8: >24 saves, 128-bit ino, NaN/huge updated, no raw os.replace, draw-safe cache."""
        state_dir = self.blender.ui.state_directory()
        doc_id = "a" * 32
        path = self.blender.path("long.blend")
        files = [[1, (1 << 120) + i, 0] for i in range(40)]
        self.assertTrue(continuity.valid_file(files[0]), "128-bit Windows file ID must be valid")
        self.assertIsNotNone(identity.clean_record({"id": doc_id, "path": path, "scene": "Scene", "file": files[0]}))
        for i in range(len(files)):
            prev = files[i - 1] if i > 0 else None
            continuity.record_save(state_dir, doc_id, path, prev, files[i], same_file=identity.same_file)
        self.assertTrue(continuity.saved_by_angelo(state_dir, doc_id, path, files[0], files[-1], identity.same_file))
        # Draw-safe cache: repeated reads hit memory without reading disk again.
        self.assertTrue(continuity.was_stamped(state_dir, doc_id, path))
        with mock.patch.object(continuity, "_read_ledger_disk", side_effect=AssertionError("must use snapshot cache")):
            self.assertTrue(continuity.was_stamped(state_dir, doc_id, path))
        # Malformed updated (huge float) never triggers OverflowError.
        ledger_path = Path(state_dir) / continuity.FILE_NAME
        raw = json.loads(ledger_path.read_text(encoding="utf-8"))
        raw["entries"]["bad"] = {"id": "b" * 32, "path": "/x", "updated": 1e308, "latest": [1, 2, 0], "chain": []}
        ledger_path.write_text(json.dumps(raw), encoding="utf-8")
        continuity._ledgers.clear()
        continuity.record_save(state_dir, doc_id, path, files[-1], [1, (1 << 120) + 99, 0], same_file=identity.same_file)
        # Removing ledger invalidates snapshot cache cleanly on reload.
        ledger_path.unlink()
        self.assertFalse(continuity.was_stamped(state_dir, doc_id, path, reload=True))
        # Source audit: zero raw os.replace fallback in document_continuity.py.
        src = (ROOT / "scripts/addons_core/angelo_agent/document_continuity.py").read_text(encoding="utf-8")
        self.assertNotIn("os.replace(", src)
        self.assertIn("owned_replace", src)
        self.assertIn("metadata_lock", src)


class RecoverySidecarBridgeTests(ContinuityLaunch):
    """Native C++ Auto Save & quit.blend document-identity sidecar bridge."""

    def test_sync_native_id_called_on_current_load_and_save(self):
        synced = []
        native = types.ModuleType("_bpy")
        native._angelo_saved = SimpleNamespace(
            set_document_id=lambda doc_id, *_rest: synced.append(doc_id),
            recovered_document=lambda: None,
            saved_file=lambda: None,
            read_file=lambda: None,
        )
        with mock.patch.dict(sys.modules, {"_bpy": native}):
            identity.current(self.blender.ui)
            self.blender.save("stool.blend")
            self.blender.open("stool.blend")
        self.assertGreaterEqual(len(synced), 2)
        # Sync native id check passes 3 args (doc_id, stamped, orig_file).
        self.assertTrue(all(isinstance(item, str) and len(item) == 32 for item in synced))

    def test_unsaved_scene_recovered_from_autosave_rebinds_waiting_chat(self):
        # Chat on an unsaved (Untitled) scene.
        chat = self.chat()
        unsaved_id = chat.state["document_file"]["id"]
        self.assertEqual(chat.state["document_file"]["path"], "")
        restored = self.quit_and_restore(chat)
        self.assertEqual(str(document_scene.refusal(restored)), identity.UNSAVED)
        # Simulate Recover Auto Save: Blender leaves bpy.data.filepath at the temp autosave path,
        # while the verified .angelo-doc sidecar reports (unsaved_id, "").
        autosave_path = str(Path(self.root.name) / "12345_autosave.blend")
        native = types.ModuleType("_bpy")
        native._angelo_saved = SimpleNamespace(
            set_document_id=lambda *args: None,
            recovered_document=lambda: (unsaved_id, "", False, None),
            saved_file=lambda: None,
            read_file=lambda: None,
        )
        with mock.patch.dict(sys.modules, {"_bpy": native}):
            self.blender._load(autosave_path, [Scene("Scene", {})])
        self.assert_bound(restored)
        self.assertEqual(identity.document_path(self.blender.ui), "")
        # A second chat loaded *after* Recover Auto Save also binds immediately on restore().
        later = Controller(restored.store.directory, session_id=restored.store.session_id)
        self.chats.append(later)
        identity.restore(later, self.blender.ui)
        self.assert_bound(later)
        # Saving the recovered unsaved scene transitions cleanly to a normal stamped file.
        self.blender.save("mug.blend")
        self.assertEqual(restored.state["document_file"]["id"], unsaved_id)
        self.assertEqual(restored.state["document_file"]["path"], self.blender.path("mug.blend"))

    def test_unstamped_blend_recovered_from_autosave_rebinds_chat(self):
        path = self.blender.path("hero.blend")
        self.blender.disk[path] = [("Scene", {})]
        self.blender.open("hero.blend")
        chat = self.chat()
        doc_id = chat.state["document_file"]["id"]
        restored = self.quit_and_restore(chat)
        # Recover Auto Save restores bpy.data.filepath = hero.blend and sidecar reports (doc_id, hero.blend).
        native = types.ModuleType("_bpy")
        native._angelo_saved = SimpleNamespace(
            set_document_id=lambda *args: None,
            recovered_document=lambda: (doc_id, path, False, None),
            saved_file=lambda: None,
            read_file=lambda: None,
        )
        with mock.patch.dict(sys.modules, {"_bpy": native}):
            self.blender._load(path, [Scene("Scene", {})])
        self.assert_bound(restored)
        self.assertEqual(identity.current(self.blender.ui), doc_id)

    def test_unstamped_blend_reopened_before_autosave_recovery_still_rebinds(self):
        """P1-7: 4-tuple receipt carries original file identity so unstamped reopen -> autosave still matches."""
        path = self.blender.path("hero.blend")
        self.blender.disk[path] = [("Scene", {})]
        self.blender.open("hero.blend")
        chat = self.chat()
        orig_file = list(chat.state["document_file"]["file"])
        restored = self.quit_and_restore(chat)
        # Another ephemeral doc_id was in memory when Auto Save wrote the receipt, carrying orig_file & orig_gen.
        other_ephemeral = "e" * 32
        native_orig = (path, orig_file[0], orig_file[1], 4096, orig_file[1] * 1_000_000_000, orig_file[2])
        native = types.ModuleType("_bpy")
        native._angelo_saved = SimpleNamespace(
            set_document_id=lambda *args: None,
            recovered_document=lambda: (other_ephemeral, path, False, native_orig),
            saved_file=lambda: None,
            read_file=lambda: None,
        )
        with mock.patch.dict(sys.modules, {"_bpy": native}):
            self.blender._load(path, [Scene("Scene", {})])
        self.assert_bound(restored)

    def test_remote_share_path_never_stats_during_recovery_resolve(self):
        """P2-2: recovery resolve must never stat UNC or OS-detected remote paths."""
        for remote in (r"\\nas\share\scene.blend", "//nas/share/scene.blend"):
            with mock.patch("os.stat", side_effect=AssertionError("must not stat remote share")):
                self.assertTrue(continuity._is_remote_path(remote), remote)
        native = types.ModuleType("_bpy")
        native._angelo_guard = SimpleNamespace(workspace_dependency_is_remote=lambda p: p.startswith("/mnt/nfs/"))
        with mock.patch.dict(sys.modules, {"_bpy": native}), \
                mock.patch("os.stat", side_effect=AssertionError("must not stat remote mount")):
            self.assertTrue(continuity._is_remote_path("/mnt/nfs/scene.blend"))

    def test_cpp_sidecar_wiring_and_confinement_guard(self):
        wm_api = (ROOT / "source/blender/windowmanager/WM_api.hh").read_text(encoding="utf-8")
        wm_files = (ROOT / "source/blender/windowmanager/intern/wm_files.cc").read_text(encoding="utf-8")
        wm_init = (ROOT / "source/blender/windowmanager/intern/wm_init_exit.cc").read_text(encoding="utf-8")
        creator_args = (ROOT / "source/creator/creator_args.cc").read_text(encoding="utf-8")
        bpy_saved = (ROOT / "source/blender/python/intern/bpy_angelo_saved.cc").read_text(encoding="utf-8")
        self.assertIn("WM_angelo_document_id_set(", wm_api)
        self.assertIn("WM_angelo_recovered_document(", wm_api)
        self.assertIn("WM_angelo_is_temp_recovery_file(", wm_api)
        # P0-1: Private 0700/0600 recovery-docs directory, XXH3 hash, O_NOFOLLOW & FILE_FLAG_OPEN_REPARSE_POINT.
        self.assertIn("recovery-docs", wm_files)
        self.assertIn("BLI_hash_xxh3_128", wm_files)
        self.assertIn("O_NOFOLLOW", wm_files)
        self.assertIn("FILE_FLAG_OPEN_REPARSE_POINT", wm_files)
        self.assertIn("BLO_angelo_last_read", wm_files)
        # P0-5: Untitled temp recovery clears bmain->filepath so Ctrl+S prompts instead of overwriting /tmp.
        self.assertIn("WM_angelo_is_temp_recovery_file(filepath)", wm_files)
        # P1-10: RAII recovery scope, owned autosave receipt_path (never calls appdir after exit), quit-written tracking.
        self.assertIn("AngeloScopedRecoveredDoc", wm_files)
        self.assertIn("WM_angelo_quit_written_note", wm_init)
        self.assertIn("receipt_path", wm_files)
        self.assertIn("wm_angelo_same_directory", wm_files)
        self.assertIn("wm_angelo_same_dir_or_file", wm_files)
        self.assertIn("wm_angelo_parse_receipt", wm_files)
        self.assertIn("wm_angelo_prune_stale_receipts", wm_files)
        self.assertIn("recovered_temp", wm_files)
        # P1-11 / Astra P1-2: CLI temp recovery validates receipt format & full FileIdentity before G_FILE_RECOVER_READ.
        self.assertIn("WM_angelo_has_recovery_receipt(", wm_api)
        self.assertIn("BLI_file_identity(filepath, &actual_identity)", wm_files)
        self.assertIn("WM_angelo_is_temp_recovery_file(filepath)", creator_args)
        self.assertIn("WM_angelo_has_recovery_receipt(filepath)", creator_args)
        self.assertIn("G_FILE_RECOVER_READ", creator_args)
        # Main-thread + script-confinement guards on both Python entrypoints.
        self.assertIn('{"set_document_id"', bpy_saved)
        self.assertIn('{"recovered_document"', bpy_saved)
        self.assertIn('"_bpy._angelo_saved.set_document_id"', bpy_saved)
        self.assertIn('"_bpy._angelo_saved.recovered_document"', bpy_saved)
        self.assertIn("BLI_thread_is_main()", bpy_saved)


class CrossPlatformCanonicalTests(unittest.TestCase):
    """Cross-platform path canonicalization (macOS NFD/NFC, Windows/Linux)."""

    def test_macos_nfd_and_nfc_paths_match_in_identity_and_file_identity(self):
        nfc = unicodedata.normalize("NFC", "/Users/me/デザイン/椅子.blend")
        nfd = unicodedata.normalize("NFD", "/Users/me/デザイン/椅子.blend")
        self.assertNotEqual(nfc, nfd)
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertEqual(identity._canonical(nfc), identity._canonical(nfd))
            self.assertEqual(document_file_identity._canonical(nfc), document_file_identity._canonical(nfd))
            self.assertEqual(continuity.canonical(nfc), continuity.canonical(nfd))
            self.assertEqual(chat_workspace_retention._path_key(nfc), chat_workspace_retention._path_key(nfd))

    def test_windows_extended_and_unc_paths_canonicalize_equivalently(self):
        with mock.patch.object(sys, "platform", "win32"):
            self.assertEqual(
                continuity.canonical(r"\\?\C:\Projects\Hero.blend"),
                continuity.canonical(r"c:\projects\hero.blend"),
            )
            self.assertEqual(
                continuity.canonical(r"\\?\UNC\Server\Share\Hero.blend"),
                continuity.canonical(r"\\server\share\hero.blend"),
            )

    def test_non_darwin_platforms_canonicalize_without_touching_disk(self):
        for platform in ("win32", "linux"):
            with mock.patch.object(sys, "platform", platform), \
                    mock.patch("os.stat", side_effect=AssertionError("must not stat")):
                self.assertTrue(continuity.canonical("/work/scene.blend").endswith("scene.blend"))


class SessionInheritTests(ContinuityLaunch):
    """Safe session inheritance (`session_inherit.inherit_into_new_chat`) and notice card pills."""

    def _wire_create_session(self):
        created_list = []

        def create_session(mode=None, connection_id=None):
            chat = Controller(str(Path(self.root.name) / "profile"), session_id=str(uuid.uuid4()))
            self.chats.append(chat)
            chat.set_document(self.blender.ui.document_key())
            self.blender.ui._controllers[chat.state["id"]] = chat
            created_list.append(chat)
            return chat

        self.blender.ui.create_session = create_session
        return created_list

    def test_inherit_carries_goals_reply_brief_plan_and_crash_journal_safely(self):
        self._wire_create_session()
        self.blender.save("stool.blend")
        source = self.session_chat()
        source.api_key = "sk-secret-999"
        source._script_consent = {"granted": True}
        source.state["native_id"] = "thread-old-123"
        source.state["messages"].extend([
            {"role": "assistant", "text": "Created the four walnut legs with key sk-secret-999."},
            {"role": "error", "person_only": True, "text": "PERSON ONLY OFFER NEVER LEAK"},
            {"role": "user", "text": "Bevel the seat edge by 3mm",
             crash_resume.OPEN: {"pid": 999999999, "run": "dead-run"}},
            {"role": "activity", "call_id": "c1", "tool": "angelo_scene_program",
             "arguments": {"description": "bevel seat"}, "status": "running", "result": {}},
        ])
        source.state["results"]["c1"] = {"phase": "execution_started", "result": {"interrupted": True}}
        source.state["task_memory"]["brief"]["objective"] = "Modern walnut stool"
        source.state["task_memory"]["brief"]["constraints"] = ["Keep height at 45cm"]
        source.state["task_memory"]["planned_steps"] = ["Bevel top edge"]
        source.state["task_memory"]["verified_results"] = [{"object_handle": "STALE_HANDLE_999"}]

        # Switch to a brand new file so source is invalidated.
        self.blender.new()
        self.assertTrue(source.document_invalid)
        source_messages_before = copy.deepcopy(source.state["messages"])

        with mock.patch.object(crash_resume, "_alive", return_value=False):
            inherited = session_inherit.inherit_into_new_chat(source, self.blender.ui)

        # Source chat untouched; new chat bound to the currently open file.
        self.assertEqual(source.state["messages"], source_messages_before)
        self.assertEqual(inherited.document, self.blender.ui.document_key())
        self.assertFalse(inherited.document_invalid)
        self.assertIsNone(inherited.awaited_file)
        self.assertIsNone(inherited.state.get("native_id"))
        self.assertIsNone(inherited._script_consent)
        self.assertTrue(inherited.state["task_memory"]["stale"])

        # Visible row is concise & translated; model_text carries bounded redacted handoff.
        self.assertEqual(len(inherited.state["messages"]), 1)
        row = inherited.state["messages"][0]
        self.assertEqual(row["role"], "system")
        self.assertEqual(row["i18n"][0], session_inherit.CONTINUED_FROM)
        model_seen, _ = routing.handoff(inherited.state["messages"])
        self.assertIn("Bevel the seat edge by 3mm", model_seen)
        # Cross-document inherit (stool.blend -> untitled) must NOT carry source's Project Brief.
        self.assertNotIn("Modern walnut stool", model_seen)
        self.assertNotIn("Keep height at 45cm", model_seen)
        self.assertIn("Bevel top edge", model_seen)
        self.assertIn("interrupted_turn", model_seen)
        self.assertIn("angelo_scene_program", model_seen)
        self.assertNotIn("sk-secret-999", model_seen)
        self.assertNotIn("PERSON ONLY OFFER NEVER LEAK", model_seen)
        self.assertNotIn("STALE_HANDLE_999", model_seen)

        # Round-trips through SessionStore with zero HISTORY_WARNING and persists session_handoff.
        reloaded = sessions.SessionStore(inherited.store.directory, inherited.state["id"]).load()
        self.assertEqual(len(reloaded["messages"]), 1)
        self.assertNotIn("could not be verified", reloaded["messages"][0]["text"])
        self.assertTrue(reloaded["session_handoff"]["inspection_required"])

        # RecoveryBarrier survives restarts & non-editing turns until a live scene read completes.
        inherited.recovery_barrier.clear()   # Simulates start of Turn 1 (still armed!).
        with self.assertRaises(RefusalError) as blocked:
            inherited.recovery_barrier.check("angelo_scene_program", {})
        self.assertEqual(blocked.exception.code, "RECOVERY_REQUIRED")
        # Turn 1 finishes without reading the scene; Turn 2 re-arms from persisted session_handoff before clear()!
        self.assertTrue(session_inherit.ensure_barrier(inherited))
        inherited.recovery_barrier.clear()
        with self.assertRaises(RefusalError) as blocked2:
            inherited.recovery_barrier.check("angelo_scene_program", {})
        self.assertEqual(blocked2.exception.code, "RECOVERY_REQUIRED")
        # Live scene read clears the barrier and persists inspection_required=False.
        inherited.recovery_barrier.read("angelo_inspect_scene", {}, {"ok": True})
        inherited.recovery_barrier.step()
        self.assertFalse(inherited.recovery_barrier.check("angelo_scene_program", {}))
        self.assertFalse(inherited.state["session_handoff"]["inspection_required"])
        self.assertFalse(session_inherit.ensure_barrier(inherited))

    def test_inherit_non_crash_barrier_uses_truthful_text_and_preserves_narrow_settings(self):
        """P0-B / NEW-P0-1 & P1-A / NEW-P1-1: preserves real READ_ONLY, ASK, and Plan Mode across save/load; persists seeded brief/steps."""
        from angelo_agent import approval_modes, grant_authority
        self._wire_create_session()
        self.blender.save("stool.blend")
        for mode_name, extra in (
            ("READ_ONLY", {}),
            ("ASK", {}),
            ("READ_ONLY", {"planning": True, "plan_return": "ASK"}),
        ):
            with self.subTest(approval=mode_name, extra=extra):
                source = self.session_chat()
                source.set_options(approval=mode_name, effort="high", fast=True, **extra)
                source.state["task_memory"]["brief"] = {
                    "objective": "Clean arch",
                    "units": {"system": "METRIC", "scale_length": 1.0},
                    "dimensions": [{"label": "width", "value": 2.5, "unit": "m"}],
                    "constraints": ["Manifold mesh"],
                }
                source.state["task_memory"]["planned_steps"] = ["Check bevels", "Apply materials"]
                source.attachments = [SimpleNamespace(id="a1")]
                source.context_folders = [SimpleNamespace(id="f1")]
                source._script_consent = {"granted": True}
                inherited = session_inherit.inherit_into_new_chat(source, self.blender.ui)
                # Real canonical approval key + C grant authority + persisted reload all stay narrow.
                self.assertEqual(inherited.state["options"]["approval"], mode_name)
                self.assertEqual(approval_modes.as_held(inherited.state)["approval"], mode_name)
                self.assertFalse(grant_authority.chat_in_auto(inherited.state["id"]))
                self.assertEqual(inherited.state["options"]["effort"], "high")
                self.assertTrue(inherited.state["options"]["fast"])
                if extra.get("planning"):
                    self.assertTrue(inherited.state["options"].get("planning"))
                    self.assertEqual(inherited.state["options"].get("plan_return"), "ASK")
                # Force an earlier save cache hit check: SessionStore.load() MUST preserve brief, dimensions & steps!
                reloaded = sessions.SessionStore(inherited.store.directory, inherited.state["id"]).load()
                self.assertEqual(reloaded["options"]["approval"], mode_name)
                self.assertEqual(reloaded["task_memory"]["brief"]["objective"], "Clean arch")
                self.assertEqual(reloaded["task_memory"]["brief"]["units"]["system"], "METRIC")
                self.assertEqual(reloaded["task_memory"]["brief"]["dimensions"],
                                 [{"label": "width", "value": 2.5, "unit": "m"}])
                self.assertEqual(reloaded["task_memory"]["planned_steps"], ["Check bevels", "Apply materials"])
                self.assertEqual(inherited.state["session_handoff"]["summary"]["dropped_access"],
                                 ["attachments", "context_folders", "script_consent"])
                # Non-crash barrier text is truthful (mentions continuing earlier conversation, not crashing).
                inherited.recovery_barrier.clear()   # Turn 1 start activates the armed inherit barrier.
                with self.assertRaises(RefusalError) as blocked:
                    inherited.recovery_barrier.check("angelo_scene_program", {})
                self.assertNotIn("crashed", str(blocked.exception).lower())
                self.assertIn("continued an earlier conversation", str(blocked.exception).lower())

    def test_inherit_refuses_busy_pending_worker_and_external_chats(self):
        """P1-5: busy, approval-pending, worker, hosted, and external MCP chats cannot be inherited."""
        self._wire_create_session()
        self.blender.save("stool.blend")
        chat = self.session_chat()
        chat.busy = True
        self.assertEqual(session_inherit.inherit_error(chat), session_inherit.BUSY_TO_INHERIT)
        chat.busy = False
        chat.pending = {"call_1": object()}
        self.assertEqual(session_inherit.inherit_error(chat), session_inherit.BUSY_TO_INHERIT)
        chat.pending = {}
        chat.external_client = "claude-code"
        self.assertEqual(session_inherit.inherit_error(chat), session_inherit.NOTHING_TO_INHERIT)
        chat.external_client = ""
        chat.hosted_in_worker = True
        self.assertEqual(session_inherit.inherit_error(chat), session_inherit.NOTHING_TO_INHERIT)

    def test_inherit_chained_handoff_a_to_b_to_c_and_context_rebase(self):
        """P2-9: A -> B -> C chained handoffs preserve A's context; holds_document_work(B) is True; context_rebase keeps it."""
        self._wire_create_session()
        self.blender.save("stool.blend")
        chat_a = self.session_chat()
        chat_a.state["messages"].append({"role": "user", "text": "Build an oak dining table"})
        chat_a.state["task_memory"]["brief"]["objective"] = "Oak dining table"
        chat_b = session_inherit.inherit_into_new_chat(chat_a, self.blender.ui)
        self.assertTrue(document_work.holds_document_work(chat_b), "system-only inherited chat holds document work")
        self.assertTrue(session_inherit.can_inherit(chat_b))
        chat_c = session_inherit.inherit_into_new_chat(chat_b, self.blender.ui)
        model_c, _ = routing.handoff(chat_c.state["messages"])
        self.assertIn("Build an oak dining table", model_c)
        self.assertIn("Oak dining table", model_c)
        rebased = context_rebase.seed(chat_b.state["messages"], handoff=chat_b.state.get("session_handoff"))
        self.assertIn("Build an oak dining table", rebased)

    def test_inherit_budget_always_valid_json_fail_closed_redactor_and_bidi_scrub(self):
        """P1-5: oversized payloads stay valid JSON within budget; throwing redact fails closed; BiDi/handles scrubbed."""
        huge = {
            "user_requests_newest_first": [f"Request {i} " + ("x" * 600) for i in range(12)],
            "project_brief": {"objective": "obj " * 100, "constraints": ["c" * 150 for _ in range(10)]},
            "planned_steps": ["step " * 40 for _ in range(12)],
            "last_assistant_reply": "reply " * 300,
        }
        fitted, encoded = session_inherit_payload.fit_summary_json(huge, 400)
        self.assertLessEqual(len(encoded), 400)
        self.assertEqual(json.loads(encoded), fitted)
        # Tiny budget degrades to empty JSON object cleanly.
        _, tiny = session_inherit_payload.fit_summary_json(huge, 10)
        self.assertEqual(json.loads(tiny), {})
        # Fail-closed redactor + BiDi & handle scrubbing.
        bad_source = SimpleNamespace(redact=mock.Mock(side_effect=RuntimeError("boom")))
        self.assertEqual(session_inherit_payload.sanitize_public(bad_source, "sk-1234567890abcdef", 100), "")
        cleaned = session_inherit_payload.sanitize_public(
            None, "Check \u202eobj_1234567890 at /Users/alice/secret.blend", 200,
        )
        self.assertNotIn("\u202e", cleaned)
        self.assertNotIn("obj_1234567890", cleaned)
        self.assertNotIn("/Users/alice/secret.blend", cleaned)

    def test_inherit_explicit_session_id_loads_unloaded_and_rejects_unknown(self):
        """P2-10: explicit session_id loads strictly read-only from disk and rejects unknown IDs instead of falling back."""
        self._wire_create_session()
        self.blender.save("stool.blend")
        chat = self.session_chat()
        chat.save()
        sid = chat.state["id"]
        self.blender.ui.state_directory = lambda: str(chat.store.directory)
        self.blender.ui._sessions = SimpleNamespace(records={sid: {"id": sid, "title": "Saved"}}, update=lambda *_: None, save=lambda: None)
        self.blender.ui._controllers.pop(sid, None)
        loaded = session_inherit.load_source_by_id(self.blender.ui, sid)
        self.assertEqual(loaded.state["id"], sid)
        with self.assertRaises(ValueError) as raised:
            session_inherit.load_source_by_id(self.blender.ui, "nonexistent-session-id")
        self.assertEqual(str(raised.exception), session_inherit.UNKNOWN_SOURCE)

    def test_conversations_popover_live_recovery_banner_and_info_details_card(self):
        """P1-12: Continue row under New chat in Conversations popover; live recovery banner; info card with Details."""
        from test_native_session_page_host import notices
        self._wire_create_session()
        self.blender.save("stool.blend")
        chat = self.session_chat()
        rows = conversations_layout.rows(
            [{"id": chat.state["id"], "title": "Stool", "updated": 1.0}],
            None, {"scope": "all", "can_inherit": True},
        )
        kinds = [r["kind"] for r in rows]
        self.assertEqual(kinds[:3], ["scope", "new", "continue"])
        # Live recovery banner on unsaved waiting chat shows Continue in new chat, Recover Auto Save…, New chat.
        chat.awaited_file = {"id": "a" * 32, "path": "", "scene": "Scene", "file": None}
        with notices() as chat_notices:
            from angelo_agent import ui_kit_status
            with mock.patch.object(ui_kit_status, "notice", return_value=(48, None)):
                banner = session_inherit_ui.recovery_banner_block(chat, 320, 12, 16, set())
        self.assertIsNotNone(banner)
        banner_actions = [a[0] for a in banner[1]["_notice_card"]["actions"]]
        self.assertEqual(banner_actions, [chat_notices.INHERIT_CHAT, chat_notices.RECOVER_AUTOSAVE, chat_notices.NEW_CHAT])
        # Inherited notice renders as info card with collapsed details.
        chat.awaited_file = None
        inherited = session_inherit.inherit_into_new_chat(chat, self.blender.ui)
        with notices() as chat_notices:
            info_card = chat_notices._card(inherited.state["messages"][0], "k0", True, self.blender.ui, inherited, set())
        self.assertEqual(info_card["kind"], "info")
        self.assertTrue(info_card["details"])
        self.assertFalse(info_card["expanded"])

    def test_crash_resume_lease_held_handles_os_pid_reuse_cross_platform(self):
        """P2-1: when this process holds the OS lease (lease_held=True), OS PID reuse does not suppress cut_off."""
        msgs = [{"role": "user", "text": "Bevel legs", crash_resume.OPEN: {"pid": os.getpid(), "run": "old-run"}}]
        self.assertEqual(crash_resume.cut_off(msgs, lease_held=True), 0)
        self.assertIsNone(crash_resume.cut_off(msgs, lease_held=False))

    def test_inherit_from_empty_chat_raises_translated_refusal(self):
        self._wire_create_session()
        empty = self.chat(work=False)
        self.assertFalse(session_inherit.can_inherit(empty))
        with self.assertRaises(ValueError) as raised:
            session_inherit.inherit_into_new_chat(empty, self.blender.ui)
        self.assertEqual(str(raised.exception), session_inherit.NOTHING_TO_INHERIT)

    def test_notice_cards_expose_continue_in_new_chat_across_all_blocked_states(self):
        from test_native_session_page_host import notices
        from angelo_agent.ui_text import notice
        self.blender.save("stool.blend")
        chat = self.chat()
        # Prepare a real standing offer before stubbing bpy (MagicMock().app.background is truthy).
        restored = self.quit_and_restore(self.chat())
        self.blender.copy("stool.blend", "stool copy.blend")
        self.blender.open("stool copy.blend")
        restored.pump_events()
        offer_row = next(m for m in restored.state["messages"]
                         if (m.get("i18n") or [None])[0] == document_offer.OFFER)

        with notices() as chat_notices:
            # 1. Invalidated chat: both document_scene.CHANGED and document_work.CHANGED offer Continue in new chat.
            chat.document_invalid = True
            for tmpl in (document_scene.CHANGED, document_work.CHANGED):
                card = chat_notices._card({"role": "system", **notice(tmpl)}, "k", True, self.blender.ui, chat, set())
                actions = [action for action, *_ in card["actions"]]
                self.assertEqual(actions, [chat_notices.INHERIT_CHAT, chat_notices.NEW_CHAT], tmpl)

            # 2. Waiting chat (no standing offer): AWAITING and UNSAVED offer Continue in new chat + New chat.
            chat.document_invalid = False
            chat.awaited_file = {"id": "a" * 32, "path": "/x/other.blend", "scene": "Scene", "file": None}
            chat.offered_file = None
            for msg in ({"role": "error", **notice(identity.AWAITING, file="other.blend")},
                        {"role": "error", **notice(identity.UNSAVED)}):
                card = chat_notices._card(msg, "k", True, self.blender.ui, chat, set())
                actions = [action for action, *_ in card["actions"]]
                self.assertEqual(actions, [chat_notices.INHERIT_CHAT, chat_notices.NEW_CHAT])

            # 3. Standing offer card: offers Continue AND Continue in new chat.
            card = chat_notices._card(offer_row, "k", True, self.blender.ui, restored, set())
            actions = [action for action, *_ in card["actions"]]
            self.assertEqual(actions, ["welcome_continue_file", chat_notices.INHERIT_CHAT])

        # 4. Once rebound: pills disappear.
        self.assertTrue(document_offer.continue_with_open_file(restored, self.blender.ui))
        with notices() as chat_notices:
            card_after = chat_notices._card(offer_row, "k", True, self.blender.ui, restored, set())
            self.assertEqual(card_after["actions"], ())


class Round2AuditRegressionTests(ContinuityLaunch):
    """Direct regression coverage for every Round-2 audit blocker and edge case."""

    def _wire_create_session_with_initial_save(self):
        def create_session(mode=None, connection_id=None):
            chat = Controller(str(Path(self.root.name) / "profile"), session_id=str(uuid.uuid4()))
            self.chats.append(chat)
            chat.set_document(self.blender.ui.document_key())
            chat.save()   # Mirrors ui.create_session(): populates SessionStore._memory identity cache!
            self.blender.ui._controllers[chat.state["id"]] = chat
            return chat
        self.blender.ui.create_session = create_session

    def test_defer_read_speculative_dry_run_never_clears_inspection_and_invokes_outside_lock(self):
        """NEW-P0-2: defer_read dry-run must not fire on_cleared; committed delivery fires outside barrier._lock."""
        self._wire_create_session_with_initial_save()
        self.blender.save("stool.blend")
        source = self.session_chat()
        inherited = session_inherit.inherit_into_new_chat(source, self.blender.ui)
        inherited.recovery_barrier.clear()
        # Speculative dry-run (not committed!) must keep inspection_required == True in RAM and on disk.
        _res, commit = inherited.recovery_barrier.defer_read("angelo_inspect_scene", {}, {"ok": True})
        self.assertTrue(inherited.state["session_handoff"]["inspection_required"])
        reloaded = sessions.SessionStore(inherited.store.directory, inherited.state["id"]).load()
        self.assertTrue(reloaded["session_handoff"]["inspection_required"])
        # Probe barrier._lock from a separate thread when on_cleared runs (RLock is reentrant on same thread!).
        import threading
        lock_held_during_cb = []
        orig_save = document_work.save_quietly
        def spy_save(ctrl):
            result = []
            def probe():
                acquired = ctrl.recovery_barrier._lock.acquire(blocking=False)
                if acquired:
                    ctrl.recovery_barrier._lock.release()
                result.append(not acquired)
            t = threading.Thread(target=probe)
            t.start()
            t.join(timeout=5.0)
            lock_held_during_cb.append(result[0])
            return orig_save(ctrl)
        with mock.patch.object(document_work, "save_quietly", side_effect=spy_save):
            commit()
        self.assertEqual(lock_held_during_cb, [False], "on_cleared callback must run after releasing barrier._lock")
        self.assertFalse(inherited.state["session_handoff"]["inspection_required"])
        reloaded_after = sessions.SessionStore(inherited.store.directory, inherited.state["id"]).load()
        self.assertFalse(reloaded_after["session_handoff"]["inspection_required"])

    def test_windows_unc_home_and_uri_paths_scrubbed_in_sanitize_clean_merge_and_rebase(self):
        """NEW-P0-3: Windows drives, UNC shares, ~/ and file:// URIs scrubbed everywhere including persisted handoffs."""
        samples = (
            (r"Load C:\Users\Alice\Secrets\hero.blend please", ("Alice", "Secrets", "hero.blend")),
            (r"Open \\fileserver\private\project\hero.blend", ("fileserver", "private", "hero.blend")),
            ("Open //fileserver/private/project/hero.blend", ("fileserver", "private", "hero.blend")),
            ("Check ~/private/secret_asset.blend for ref", ("private", "secret_asset.blend")),
            ("See file:///Users/alice/secret.blend now", ("alice", "secret.blend")),
        )
        for text, forbidden in samples:
            cleaned = session_inherit_payload.sanitize_public(None, text, 400)
            for token in forbidden:
                self.assertNotIn(token, cleaned, f"{token!r} leaked in {cleaned!r}")
        # Persisted handoff summary with raw paths is re-sanitized by clean_handoff, merge_prior_handoff & context_rebase.
        dirty = {
            "version": 1,
            "inspection_required": True,
            "summary": {"user_requests_newest_first": [r"Open C:\Users\Alice\secret.blend and \\nas\priv\x.blend"]},
        }
        cleaned_h = session_inherit.clean_handoff(dirty)
        self.assertNotIn("Alice", json.dumps(cleaned_h))
        self.assertNotIn("nas", json.dumps(cleaned_h))
        rebased = context_rebase.seed([], handoff=dirty)
        self.assertNotIn("Alice", rebased)
        self.assertNotIn("nas", rebased)

    def test_seed_task_memory_persists_after_initial_save_cache_and_filters_non_dict_dimensions(self):
        """NEW-P1-1 / P1-A: replacing task_memory dict bypasses SessionStore._memory identity cache; string dims dropped."""
        self._wire_create_session_with_initial_save()
        self.blender.save("stool.blend")
        source = self.session_chat()
        source.state["task_memory"]["brief"] = {
            "objective": "Persisted oak chair",
            "dimensions": ["invalid-plain-string", {"label": "seat_height", "value": 45.0, "unit": "cm"}],
            "constraints": ["Keep quad topology"],
        }
        source.state["task_memory"]["planned_steps"] = ["Add backrest", "UV unwrap"]
        inherited = session_inherit.inherit_into_new_chat(source, self.blender.ui)
        reloaded = sessions.SessionStore(inherited.store.directory, inherited.state["id"]).load()
        self.assertEqual(reloaded["task_memory"]["brief"]["objective"], "Persisted oak chair")
        self.assertEqual(reloaded["task_memory"]["brief"]["dimensions"],
                         [{"label": "seat_height", "value": 45.0, "unit": "cm"}])
        self.assertEqual(reloaded["task_memory"]["planned_steps"], ["Add backrest", "UV unwrap"])

    def test_read_only_load_source_by_id_no_disk_or_c_mutation_and_goal_status_filtering(self):
        """NEW-P1-5 / P2: load_source_by_id is strictly read-only, filters ended goals, excludes external, preserves secrets redaction."""
        from angelo_agent import approval_modes, goal_state, goal_store, grant_authority
        self._wire_create_session_with_initial_save()
        self.blender.save("stool.blend")
        chat = self.session_chat()
        chat.set_options(approval="READ_ONLY")
        chat.state["messages"].append({"role": "user", "text": "Use token super-secret-xyz for test"})
        chat.save()
        sid = chat.state["id"]
        state_dir = str(chat.store.directory)
        self.blender.ui.state_directory = lambda: state_dir
        # Add both an ended goal and an active goal in GoalStore.
        gstore = goal_store.GoalStore.shared(state_dir)
        ended_goal = goal_state.new("Finished lighting pass", goal_state.CHAT_BAR)
        ended_goal["status"] = goal_state.PASSED
        gstore.put(sid, ended_goal)
        self.assertEqual(session_inherit_payload.active_goal_objective(chat, chat.state, state_dir=state_dir), "")
        active_goal = goal_state.new("Finish oak bevel pass", goal_state.CHAT_BAR)
        gstore.put(sid, active_goal)
        self.assertEqual(session_inherit_payload.active_goal_objective(chat, chat.state, state_dir=state_dir),
                         "Finish oak bevel pass")
        # Unload chat and clear C approval_modes tracking; load_source_by_id must NOT mutate disk or C approval state.
        self.blender.ui._controllers.pop(sid, None)
        self.blender.ui._memory_keys = {"conn1": "super-secret-xyz"}
        self.blender.ui._sessions = SimpleNamespace(records={sid: {"id": sid, "title": "Saved"}}, update=lambda *_: None, save=lambda: None)
        with mock.patch.object(approval_modes, "held", side_effect=AssertionError("must not mutate C approval state")):
            loaded = session_inherit.load_source_by_id(self.blender.ui, sid)
        self.assertEqual(loaded.state["id"], sid)
        self.assertEqual(loaded.redact("key=super-secret-xyz"), "key=[REDACTED]")
        self.assertEqual(session_inherit_payload.active_goal_objective(loaded, loaded.state, state_dir=state_dir),
                         "Finish oak bevel pass")
        # Inherit from unloaded READ_ONLY chat stays READ_ONLY and does not grant Auto.
        inherited = session_inherit.inherit_into_new_chat(loaded, self.blender.ui)
        self.assertEqual(inherited.state["options"]["approval"], "READ_ONLY")
        self.assertFalse(grant_authority.chat_in_auto(inherited.state["id"]))

    def test_chained_crash_title_limit_localized_dropped_labels_and_banner_only_copy(self):
        """P2 / P2-4 / P3-2: A->B->C preserves crash uncertainty & dropped_access, avoids Continued: Continued:, caps title <= 64."""
        from angelo_agent import conversation_title
        from test_native_session_page_host import notices
        self._wire_create_session_with_initial_save()
        self.blender.save("stool.blend")
        chat_a = self.session_chat()
        long_title = "Very long furniture modeling task title " + ("x" * 60)
        conversation_title.set_name(chat_a.state, long_title)
        chat_a.attachments = [SimpleNamespace(id="a1")]
        chat_a.state["messages"].extend([
            {"role": "user", "text": "Bevel legs", crash_resume.OPEN: {"pid": 999999999, "run": "dead-r2"}},
            {"role": "activity", "call_id": "c1", "tool": "angelo_scene_program", "arguments": {}, "status": "running", "result": {}},
        ])
        chat_a.state["results"]["c1"] = {"phase": "execution_started", "result": {"interrupted": True}}
        with mock.patch.object(crash_resume, "_alive", return_value=False):
            chat_b = session_inherit.inherit_into_new_chat(chat_a, self.blender.ui)
        self.assertLessEqual(len(chat_b.state["title"]), conversation_title.LIMIT)
        self.assertIsNotNone(conversation_title.custom_title(chat_b.state["title"]))
        # Details uses human-friendly localized labels, never raw snake_case keys.
        details_b = session_inherit_ui.details_text(chat_b.state["session_handoff"]["summary"])
        self.assertIn("Attachments", details_b)
        self.assertNotIn("context_folders", details_b)
        # Chaining B -> C preserves crash uncertainty & dropped_access and does NOT stack "Continued: Continued:".
        chat_c = session_inherit.inherit_into_new_chat(chat_b, self.blender.ui)
        self.assertLessEqual(len(chat_c.state["title"]), conversation_title.LIMIT)
        self.assertFalse(chat_c.state["title"].startswith("Continued: Continued:"))
        self.assertTrue(chat_c.state["session_handoff"]["had_crash"])
        self.assertIn("interrupted_turn", chat_c.state["session_handoff"]["summary"])
        self.assertIn("attachments", chat_c.state["session_handoff"]["summary"].get("dropped_access", ()))
        # Recovery banner when can_inherit is False uses BANNER_*_ONLY copy (never promises carrying a summary).
        empty = self.chat(work=False)
        empty.awaited_file = {"id": "a" * 32, "path": "", "scene": "Scene", "file": None}
        with notices():
            from angelo_agent import ui_kit_status
            with mock.patch.object(ui_kit_status, "notice", return_value=(48, None)):
                banner = session_inherit_ui.recovery_banner_block(empty, 320, 12, 16, set())
        self.assertNotIn("carry a summary", banner[1]["_notice_card"]["body"])

    def test_ledger_byte_budget_missing_cache_corrupt_self_heal_pinned_survival_and_v1_no_bridge(self):
        """P1-B / NEW-P1-6 / P0-4: byte budget <= 512 KiB, 0-IO missing cache, invalidation, corrupt self-heal, pinned survival, v1 non-bridge."""
        state_dir = str(Path(self.root.name) / "ledger_stress")
        # 1. Missing-ledger cache: first lookup caches {}, subsequent lookups perform 0 disk reads.
        continuity._ledgers.clear()
        self.assertFalse(continuity.was_stamped(state_dir, "a" * 32, "/tmp/x.blend"))
        with mock.patch.object(continuity, "_read_ledger_disk", side_effect=AssertionError("missing ledger must be cached")):
            self.assertFalse(continuity.was_stamped(state_dir, "a" * 32, "/tmp/x.blend"))
        # 2. Pinned active-chat file survives >128 saves across cache clears & reloads.
        doc_id = "c" * 32
        path = str(Path(self.root.name) / "pinned.blend")
        pinned_file = [1, 1000, 1000]
        prev = None
        for i in range(140):
            cur = [1, 1000 + i, 1000 + i]
            continuity.record_save(state_dir, doc_id, path, prev, cur, same_file=identity.same_file,
                                   active_files=[pinned_file])
            prev = cur
        continuity._ledgers.clear()
        self.assertTrue(continuity.saved_by_angelo(state_dir, doc_id, path, pinned_file, prev, identity.same_file, reload=True))
        # 3. Failed refresh evicts stale cache; corrupt JSON self-heals on next record_save.
        ledger_path = Path(state_dir) / continuity.FILE_NAME
        ledger_path.write_text("{corrupt json", encoding="utf-8")
        self.assertEqual(continuity.refresh_ledger(state_dir), {})
        self.assertNotIn(state_dir, continuity._ledgers)
        continuity.record_save(state_dir, doc_id, path, None, [1, 9999, 9999], same_file=identity.same_file)
        self.assertTrue(continuity.was_stamped(state_dir, doc_id, path, reload=True))
        # 4. Strict byte budget: 100 entries x 128 chain items stays <= MAX_LEDGER_BYTES and re-reads cleanly.
        huge_entries = {}
        for e in range(100):
            k = f"{e:032x}:{'a' * 24}"
            huge_entries[k] = {
                "latest": [1, (1 << 120) + e, 9999999999999],
                "chain": [[1, (1 << 120) + j, 9999999999999] for j in range(128)],
                "pinned": [], "stamped": True, "upgraded_from": None, "upgraded_gen": None, "updated": float(e),
            }
        continuity._write_ledger_locked(state_dir, huge_entries)
        self.assertLessEqual(ledger_path.stat().st_size, continuity.MAX_LEDGER_BYTES)
        continuity._ledgers.clear()
        self.assertTrue(continuity.refresh_ledger(state_dir))
        # 5. Legacy v1 flat `known` history is NOT promoted to a continuous verified chain.
        v1_raw = {"version": 1, "entries": {
            continuity._entry_key(doc_id, path): {"latest": [1, 5, 5], "known": [[1, 1, 1], [1, 5, 5]], "updated": 1.0}
        }}
        cleaned_v1 = continuity._clean_entries(v1_raw)
        self.assertEqual(cleaned_v1[continuity._entry_key(doc_id, path)]["chain"], [[1, 5, 5]])
        # 6. Legacy record lacking stamped/gen fails closed against in-place edited unstamped file.
        self.assertFalse(continuity.same_document_match(
            "a" * 32, path, "b" * 32, path, [1, 5, 5], [1, 5, 5],
            same_file=identity.same_file, stamped=False, recorded_stamped=None,
            recorded_gen=None, incoming_gen=[4096, 1700000000],
        ))

    def test_failed_first_save_and_save_copy_restore_stamp_checkpoint_no_stack_leak_and_bidi_scrub(self):
        """P1-C / P2 / P3-03 / NEW-P1-6 / P2-5: stamp rollback, rec_stamped=False priority, checkpoint stack balance, BiDi scrub, A->B->A edited."""
        path = self.blender.path("unstamped.blend")
        self.blender.disk[path] = [("Scene", {})]
        self.blender.open("unstamped.blend")
        # 1. Checkpoint capture must NOT push onto identity._saving.
        before_len = len(identity._saving)
        self.blender.ui._capturing_checkpoint = True
        identity.stamp(self.blender.ui, str(Path(self.root.name) / "cp.blend"))
        self.blender.ui._capturing_checkpoint = False
        self.assertEqual(len(identity._saving), before_len)
        # 2. Failed first save restores scene PROPERTY cleanly (no phantom stamp left in memory!).
        identity.stamp(self.blender.ui, path)
        self.assertIn(identity.PROPERTY, self.blender.ui.bpy.data.scenes[0])
        with mock.patch.dict(sys.modules, {"angelo_agent.ui": self.blender.ui}):
            identity._save_failed(path)
        self.assertNotIn(identity.PROPERTY, self.blender.ui.bpy.data.scenes[0])
        self.assertEqual(len(identity._saving), before_len)
        # 3. Even if an Auto Save carried a stale stamp while receipt says rec_stamped=False, resolve_load stays unstamped.
        native = types.ModuleType("_bpy")
        native._angelo_saved = SimpleNamespace(
            set_document_id=lambda *args: None,
            recovered_document=lambda: ("a" * 32, path, False, (path, 1, 9, 0, 0, 9)),
            saved_file=lambda: None, read_file=lambda: None,
        )
        with mock.patch.dict(sys.modules, {"_bpy": native}):
            self.blender._load(path, [Scene("Scene", {identity.PROPERTY: "b" * 32})])
        self.assertFalse(identity.is_stamped(self.blender.ui))
        self.assertEqual(identity.current(self.blender.ui), "a" * 32)
        # 4. (0, 0) missing-generation sentinel in native_tuple maps to gen=None (not [0, 0]).
        _fid, fgen = document_file_identity.native_tuple((path, 1, 9, 0, 0, 9))
        self.assertIsNone(fgen)
        # 5. BiDi override characters are scrubbed in _display and document_offer._clean.
        self.assertNotIn("\u202e", identity._display("/tmp/evil\u202ednelb.blend"))
        self.assertNotIn("\u202e", document_offer._clean("evil\u202ednelb.blend"))
        # 6. A -> B -> A where A was externally edited posts CHANGED offer instead of staying stranded.
        self.blender.save("a.blend")
        chat_a = self.session_chat()
        self.blender.new()
        self.assertTrue(chat_a.document_invalid)
        a_path = self.blender.path("a.blend")
        self.blender.disk[a_path] = copy.deepcopy(self.blender.disk[a_path])   # New file identity -> external edit.
        self.blender.open("a.blend")
        self.assertFalse(chat_a.document_invalid)
        self.assertIsNotNone(chat_a.awaited_file)
        self.assertTrue(document_offer.standing(chat_a))
        self.assertEqual(document_offer.card(chat_a)[0], document_offer.CHANGED)

    def test_legacy_v40_unstamped_scope_matches_via_state_dir_and_concurrent_index_merge(self):
        """NEW-P1-6 / P1-F: legacy v4.0.x unstamped chat stays visible under This file; concurrent write_index merges."""
        from angelo_agent import agent_discovery_guides, session_kept
        path = self.blender.path("legacy.blend")
        self.blender.disk[path] = [("Scene", {})]
        self.blender.open("legacy.blend")
        orig_file = self.blender.file_identity(path)
        self.session_chat()
        self.blender.save("legacy.blend")
        open_doc = conversation_scope.open_document(self.blender.ui)
        state_dir = self.blender.ui.state_directory()
        # Legacy v4.0.x unstamped index record backfilled with its original OS file identity matches upgraded_from.
        legacy_rec = {"id": "legacy1", "document": path, "document_id": "d" * 32,
                      "document_stamped": False, "document_file": orig_file}
        self.assertTrue(conversation_scope.matches_open(legacy_rec, open_doc, state_dir=state_dir))
        # Foreign stamped chat (with or without explicit document_stamped, or with another file identity) fails closed.
        foreign_rec = {"id": "foreign1", "document": path, "document_id": "e" * 32, "document_stamped": True}
        foreign_legacy = {"id": "foreign2", "document": path, "document_id": "f" * 32}
        foreign_other_file = {"id": "foreign3", "document": path, "document_id": "9" * 32,
                              "document_stamped": False, "document_file": [1, 99999, 99999]}
        self.assertFalse(conversation_scope.matches_open(foreign_rec, open_doc, state_dir=state_dir))
        self.assertFalse(conversation_scope.matches_open(foreign_legacy, open_doc, state_dir=state_dir))
        self.assertFalse(conversation_scope.matches_open(foreign_other_file, open_doc, state_dir=state_dir))
        # Concurrent write_index preserves sessions added by another process while not resurrecting deleted chats.
        idx_dir = Path(self.root.name) / "concurrent_idx"
        (idx_dir / "sessions").mkdir(parents=True, exist_ok=True)
        idx_path = idx_dir / "conversations.json"
        id1, id2, id3 = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        (idx_dir / "sessions" / f"{id1}.json").write_text("{}", encoding="utf-8")
        (idx_dir / "sessions" / f"{id2}.json").write_text("{}", encoding="utf-8")
        # id3 has NO file in sessions/ (simulating deleted chat).
        self.assertIsNone(session_kept.write_index(idx_path, {
            "version": 1, "active": id1,
            "sessions": [
                {"id": id1, "title": "Chat 1", "provider": "codex_subscription", "updated": 1.0},
                {"id": id3, "title": "Deleted", "provider": "codex_subscription", "updated": 1.0},
            ],
        }))
        # Second process (with stale view containing only id2) writes: id1 is preserved, deleted id3 is NOT resurrected!
        self.assertIsNone(session_kept.write_index(idx_path, {
            "version": 1, "active": id2,
            "sessions": [{"id": id2, "title": "Chat 2", "provider": "codex_subscription", "updated": 2.0}],
        }))
        saved = json.loads(idx_path.read_text(encoding="utf-8"))
        saved_ids = {s["id"] for s in saved["sessions"]}
        self.assertEqual(saved_ids, {id1, id2})
        # Offline guide topic resolves cleanly.
        guide_text = agent_discovery_guides.render_guide("session-continuity")
        self.assertIn("angelo.inherit_chat", guide_text)

    def test_round3_quoted_space_paths_nan_missing_gen_brief_scope_external_label_and_merge_timestamps(self):
        """Round-3 blockers: space/quoted paths, NaN guard, affirmative same_gen, strict brief scope, external_label, merge timestamps, RTL title."""
        from angelo_agent import (
            agent_discovery_guides,
            cli_client,
            external_requests,
            goal_state,
            goal_store,
            session_kept,
            task_memory,
        )
        # 1. Astra P0-1 / Neon R3-P2-1: Quoted and unquoted whitespace-containing paths + ~user/ scrubbed completely.
        space_samples = (
            (r'Open "C:\Users\Jane Doe\Studio\cast.blend" now', ("Jane", "Doe", "Studio", "cast.blend")),
            (r"Load C:\Users\Alice Smith\My Docs\hero.blend please", ("Alice", "Smith", "Docs", "hero.blend")),
            (r"Load C:\Users\Alice\My Secret.blend please", ("Alice", "Secret.blend")),
            ('"file:///Users/Some One/forest.blend"', ("Some", "One", "forest.blend")),
            (r'Check "\\fileserver\My Share\Project One\hero.blend"', ("fileserver", "Share", "hero.blend")),
            (r"Open \\fileserver\My Share\Project One\hero.blend now", ("fileserver", "Share", "hero.blend")),
            ("Check ~alice/private/secret_asset.blend for ref", ("alice", "private", "secret_asset.blend")),
            ('Open "~/My Folder/cast.blend" please', ("Folder", "cast.blend")),
            ('Open "/Volumes/My Drive/cast.blend" please', ("Drive", "cast.blend")),
        )
        for text, forbidden in space_samples:
            cleaned = session_inherit_payload.sanitize_public(None, text, 400)
            for token in forbidden:
                self.assertNotIn(token, cleaned, f"{token!r} leaked in {cleaned!r}")
        # Prose words outside the path survive intact.
        self.assertIn("please", session_inherit_payload.sanitize_public(
            None, r"Load C:\Users\Alice Smith\My Docs\hero.blend please", 400))
        # Non-finite floats stripped in sanitize_summary / context_rebase.seed.
        rebased_nan = context_rebase.seed([], handoff={"summary": {"bad": float("nan"), "ok": 3}})
        self.assertNotIn("NaN", rebased_nan)

        # 2. Astra P0-2: Missing generation evidence NEVER authorizes automatic rebinding; offers CHANGED confirmation.
        self.assertFalse(continuity.same_gen(None, None))
        state_dir = str(Path(self.root.name) / "r3_gen")
        path = str(Path(self.root.name) / "gen_test.blend")
        self.assertFalse(continuity.same_document_match(
            "a" * 32, path, "b" * 32, path, [1, 5, 5], [1, 5, 5],
            same_file=identity.same_file, stamped=False, recorded_stamped=False,
            recorded_gen=None, incoming_gen=None,
        ))
        continuity.record_save(state_dir, "b" * 32, path, [1, 5, 5], [1, 6, 6],
                               same_file=identity.same_file, stamped=True,
                               was_previously_stamped=False, previous_gen=[4096, 1700])
        self.assertFalse(continuity.same_document_match(
            "a" * 32, path, "b" * 32, path, [1, 5, 5], [1, 6, 6],
            same_file=identity.same_file, stamped=True, state_dir=state_dir,
            recorded_stamped=None, recorded_gen=None, incoming_gen=[4096, 1800],
        ))
        self.assertTrue(continuity.elsewhere_match(
            {"id": "a" * 32, "path": path, "file": [1, 5, 5]}, "b" * 32, path, [1, 6, 6],
            same_file=identity.same_file, stamped=True, state_dir=state_dir, incoming_gen=[4096, 1800],
        ))

        # 3. Astra P1-1: Strict Project Brief scope isolation across all cross-doc boundary cases.
        self._wire_create_session_with_initial_save()
        self.blender.save("doc_a.blend")
        src_a = self.session_chat()
        src_a.state["task_memory"]["brief"]["objective"] = "Brief A"
        # 3a: Empty source path must NOT transfer brief onto a saved document.
        unsaved_src = {"document_file": {"id": "1" * 32, "path": "", "scene": "Scene", "file": None}}
        self.assertFalse(session_inherit._same_document_scope(unsaved_src, self.blender.ui))
        # 3b: Same path with conflicting IDs must NOT transfer brief.
        conflict_src = {"document_file": {"id": "2" * 32, "path": self.blender.path("doc_a.blend"),
                                          "scene": "Scene", "file": [1, 999, 999], "stamped": True}}
        self.assertFalse(session_inherit._same_document_scope(conflict_src, self.blender.ui))
        # 3c: Copied file retaining original ID at a DIFFERENT path must NOT transfer brief.
        self.blender.copy("doc_a.blend", "doc_a_copy.blend")
        self.blender.open("doc_a_copy.blend")
        self.assertFalse(session_inherit._same_document_scope(src_a.state, self.blender.ui))
        # 3d: Live bound controller with mismatched task_memory document scope omits brief.
        self.blender.open("doc_a.blend")
        live_bad = self.session_chat()
        live_bad.state["task_memory"] = task_memory.new_memory(
            str(live_bad.store.directory), ("other-load", 99999))
        live_bad.state["task_memory"]["brief"]["objective"] = "Foreign memory objective"
        brief_out, _ = session_inherit_payload.public_memory_summary(live_bad, live_bad.state)
        self.assertEqual(brief_out, {})

        # 4. Neon R3-P1-1 / Astra P1-3: Unloaded external CLI chat registered via external_label is excluded.
        ext_chat = self.session_chat()
        ext_chat.state["title"] = "Custom Saved Title"
        ext_chat.save()
        ext_sid = ext_chat.state["id"]
        ext_dir = str(ext_chat.store.directory)
        self.blender.ui.state_directory = lambda: ext_dir
        self.blender.ui._controllers.pop(ext_sid, None)
        self.blender.ui._sessions = SimpleNamespace(records={ext_sid: {"id": ext_sid, "title": "Ext"}}, update=lambda *_: None, save=lambda: None)
        with mock.patch.object(external_requests, "external_label", return_value="claude-cli"):
            loaded_ext = session_inherit.load_source_by_id(self.blender.ui, ext_sid)
            self.assertEqual(loaded_ext.state.get("title"), "Custom Saved Title")
            self.assertEqual(loaded_ext.external_client, "claude-cli")
            self.assertTrue(session_inherit._is_excluded_chat(loaded_ext))
            self.assertFalse(session_inherit.can_inherit(loaded_ext))

        # 5. Astra P1-4: Concurrent index merge preserves strictly newer metadata and drops deleted outgoing journals.
        idx_dir = Path(self.root.name) / "r3_idx"
        (idx_dir / "sessions").mkdir(parents=True, exist_ok=True)
        idx_path = idx_dir / "conversations.json"
        sid_keep, sid_del = str(uuid.uuid4()), str(uuid.uuid4())
        (idx_dir / "sessions" / f"{sid_keep}.json").write_text("{}", encoding="utf-8")
        # Process B writes newer timestamp 10 for sid_keep (sid_del already deleted from sessions/).
        self.assertIsNone(session_kept.write_index(idx_path, {
            "version": 1, "active": sid_keep,
            "sessions": [{"id": sid_keep, "title": "Newer Title", "provider": "codex_subscription", "updated": 10.0}],
        }))
        # Stale Process A attempts to write older timestamp 1 for sid_keep + deleted sid_del.
        self.assertIsNone(session_kept.write_index(idx_path, {
            "version": 1, "active": sid_del,
            "sessions": [
                {"id": sid_keep, "title": "Stale Title", "provider": "codex_subscription", "updated": 1.0},
                {"id": sid_del, "title": "Already Deleted", "provider": "codex_subscription", "updated": 5.0},
            ],
        }))
        merged_idx = json.loads(idx_path.read_text(encoding="utf-8"))
        by_id = {s["id"]: s for s in merged_idx["sessions"]}
        self.assertEqual(set(by_id), {sid_keep})
        self.assertEqual(by_id[sid_keep]["title"], "Newer Title")
        self.assertEqual(by_id[sid_keep]["updated"], 10.0)

        # 6. Arabic suffix title non-stacking, resolved crash non-forwarding, PROPOSED goal exclusion, remote load_pre skip.
        with mock.patch.object(session_inherit, "iface_", side_effect=lambda tmpl, **kw: f"{kw['title']} :ﺔﻌﺑﺎﺘﻣ" if "{title}" in tmpl else tmpl):
            t1 = session_inherit._inherited_title("Chair")
            t2 = session_inherit._inherited_title(t1)
            self.assertEqual(t1, t2)
        gstore = goal_store.GoalStore.shared(ext_dir)
        prop_goal = goal_state.new("Unapproved proposal", goal_state.CHAT_BAR, proposed=True)
        gstore.put(ext_sid, prop_goal)
        self.assertEqual(session_inherit_payload.active_goal_objective(None, {"id": ext_sid}, state_dir=ext_dir), "")
        with mock.patch("os.stat", side_effect=AssertionError("remote load_pre must not stat")):
            document_file_identity.reading(r"\\nas\share\scene.blend", os.stat)
        # 7. Discovery contract verification across catalog search and offline CLI guide.
        hits = agent_discovery_guides.search_feature_catalog("会话继承", limit=4)
        self.assertTrue(hits["matches"] and hits["matches"][0]["id"] == "session_inherit")
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_client.main(["--format", "text", "guide", "session-continuity"], environ={})
        self.assertEqual(rc, 0)
        self.assertIn("angelo.inherit_chat", buf.getvalue())

    def test_round4_multiword_paths_dict_keys_same_id_gen_brief_isolation_and_zero_redraw_io(self):
        """Round-4 blockers: multi-word/backtick/arbitrary-POSIX paths, allowlisted summary keys, 321-digit int,
        same-ID upgrade gen check, prior brief scope_mismatch block, zero redraw registry I/O, and state_dir precedence."""
        from angelo_agent import external_requests, goal_state, goal_store, task_memory
        # 1. Multi-word unquoted, backticked, and arbitrary-root quoted POSIX paths scrubbed completely.
        cases = (
            (r"Load C:\Users\Jane\OneDrive - Studio\NDA.blend please", ("Jane", "OneDrive", "Studio", "NDA.blend")),
            (r"Load C:\Users\Alice\OneDrive - Acme Corp\hero.blend please", ("Alice", "Acme", "Corp", "hero.blend")),
            (r"Load C:\Program Files (x86)\My Studio App\secret hero.blend please", ("Program", "Studio", "secret", "hero.blend")),
            ("Open /Users/Jane Mary Doe/My Cool Project/final hero model.blend now", ("Jane", "Mary", "Project", "model.blend")),
            ('Open "/work/Studio X/Client.blend" please', ("work", "Studio", "Client.blend")),
            ("Open /work/Studio X/Client.blend now", ("work", "Studio", "Client.blend")),
            (r"Load `C:\Users\Jane Doe\Studio\my final cast.blend` now", ("Jane", "Doe", "Studio", "cast.blend")),
        )
        for text, forbidden in cases:
            cleaned = session_inherit_payload.sanitize_public(None, text, 400)
            for token in forbidden:
                self.assertNotIn(token, cleaned, f"{token!r} leaked in {cleaned!r}")
        # 2. Synthetic path-bearing dict keys stripped; 321-digit int & malformed merge fields never raise.
        dirty_summary = {
            r"C:\secret\path\key": "leaked",
            "older_requests_omitted": "not-an-int",
            "dropped_access": 12345,
            "value": 10 ** 320,
            "user_requests_newest_first": ["Build chair"],
        }
        cleaned_s = session_inherit_payload.sanitize_summary(None, dirty_summary)
        self.assertNotIn("secret", json.dumps(cleaned_s))
        self.assertEqual(cleaned_s, {"user_requests_newest_first": ["Build chair"]})
        merged_s = session_inherit_payload.merge_prior_handoff(
            {"older_requests_omitted": "bad", "dropped_access": None}, dirty_summary, None)
        self.assertEqual(merged_s["user_requests_newest_first"], ["Build chair"])

        # 3. Same-ID first-stamp upgrade with conflicting generations must NOT auto-rebind (offers CHANGED).
        state_dir = str(Path(self.root.name) / "r4_same_id_gen")
        path = str(Path(self.root.name) / "same_id.blend")
        continuity.record_save(state_dir, "a" * 32, path, [1, 5, 5], [1, 6, 6],
                               same_file=identity.same_file, stamped=True,
                               was_previously_stamped=False, previous_gen=[4096, 1700])
        self.assertFalse(continuity.same_document_match(
            "a" * 32, path, "a" * 32, path, [1, 5, 5], [1, 6, 6],
            same_file=identity.same_file, stamped=True, state_dir=state_dir,
            recorded_stamped=False, recorded_gen=[4096, 9999], incoming_gen=[4096, 1800],
        ))
        self.assertTrue(continuity.elsewhere_match(
            {"id": "a" * 32, "path": path, "file": [1, 5, 5], "stamped": False, "gen": [4096, 9999]},
            "a" * 32, path, [1, 6, 6], same_file=identity.same_file, stamped=True,
            state_dir=state_dir, incoming_gen=[4096, 1800],
        ))

        # 4. Prior brief blocked on scope_mismatch; missing document_file & same-ID replaced file reject brief transfer.
        self._wire_create_session_with_initial_save()
        self.blender.save("scope_r4.blend")
        chat = self.session_chat()
        self.assertFalse(session_inherit._same_document_scope({}, self.blender.ui))
        # Externally replace scope_r4.blend (same ID, new inode -> same_document is False -> _same_document_scope is False).
        p4 = self.blender.path("scope_r4.blend")
        self.blender.disk[p4] = copy.deepcopy(self.blender.disk[p4])
        self.blender.open("scope_r4.blend")
        self.assertFalse(session_inherit._same_document_scope(chat.state, self.blender.ui))
        # Bound controller with scope_mismatch=True blocks BOTH live brief AND prior handoff brief.
        bound = self.session_chat()
        bound.state["task_memory"] = task_memory.new_memory(str(bound.store.directory), ("foreign-load", 99999))
        bound.state["task_memory"]["brief"]["objective"] = "Foreign live brief"
        bound.state["session_handoff"] = {"version": 1, "inspection_required": False,
                                          "summary": {"project_brief": {"objective": "Foreign prior brief"},
                                                      "interrupted_turn": {"cut_off_request": True, "done": ["old"]}}}
        _t, _m, summary_out, brief_out, *_ = session_inherit.build_handoff(bound, self.blender.ui, include_brief=True)
        self.assertEqual(brief_out, {})
        self.assertNotIn("project_brief", summary_out)
        self.assertNotIn("interrupted_turn", summary_out)
        # Rebase on a resolved handoff also strips obsolete interrupted_turn.
        rebased = context_rebase.seed([], handoff=bound.state["session_handoff"])
        self.assertNotIn("interrupted_turn", rebased)

        # 5. Live controller can_inherit() performs ZERO registry disk reads; PAUSED goals excluded from active_goal.
        with mock.patch.object(external_requests, "external_label", side_effect=AssertionError("no redraw registry I/O")):
            self.assertTrue(session_inherit.can_inherit(bound))
        gstore = goal_store.GoalStore.shared(str(bound.store.directory))
        paused = goal_state.new("Paused goal", goal_state.CHAT_BAR)
        paused["status"] = goal_state.PAUSED
        gstore.put(bound.state["id"], paused)
        self.assertEqual(session_inherit_payload.active_goal_objective(bound, bound.state, state_dir=str(bound.store.directory)), "")

        # 6. Neon R4-P2-2: mismatched chat.store.directory vs ui.state_directory() never crashes document_offer.post().
        self.blender.disk[self.blender.path("offer_r4.blend")] = [("Scene", {})]
        self.blender.open("offer_r4.blend")
        chat_o = self.session_chat()
        chat_o.awaited_file = copy.deepcopy(chat_o.state["document_file"])
        self.blender.disk[self.blender.path("offer_r4.blend")] = [("Scene", {})]
        self.blender.open("offer_r4.blend")
        self.blender.save("offer_r4.blend")
        document_offer.post(chat_o, self.blender.ui)   # Must not raise TypeError even though store dir != ui state_dir.
        self.assertTrue(document_offer.standing(chat_o))

    def test_round5_heldout_paths_linear_scaling_legacy_gen_unloaded_brief_and_registry_fail_closed(self):
        """Round-5 Neon + Astra blockers: Unicode/space/apostrophe/long/colon paths, O(N) scaling, omitted_counts &
        malformed summary safety, legacy missing-stamped upgrade gen check, unloaded brief isolation, fail-closed
        client registry (EACCES/corrupt/bad shape), chained active_goal suppression, and missing sessions/ dir merge."""
        import stat
        from angelo_agent import external_requests, kept_state, session_kept, task_memory

        # 1. Held-out Unicode, space/Unicode-WS roots, curly/ASCII apostrophes, versioned/long filenames, and colon paths.
        vectors = (
            ('Open "/工作/Client X/Maple.blend" now', ("工作", "Client", "Maple.blend")),
            ("Open /工作/Client X/Maple.blend now", ("工作", "Client", "Maple.blend")),
            ("Open /工作/Client X/Client\u2019s Draft/Maple.blend now", ("工作", "Client", "Draft", "Maple.blend")),
            ("Open /工作/Client\u00a0X/My\u3000Draft/Maple.blend now", ("工作", "Client", "Draft", "Maple.blend")),
            ("请查看/工作/Client X/My File.blend试试", ("工作", "Client", "File.blend")),
            ('Open "/Studio Jobs/Client X/Sparrow.blend" now', ("Studio", "Jobs", "Client", "Sparrow.blend")),
            ("Open /Studio Jobs/Client X/Sparrow.blend now", ("Studio", "Jobs", "Client", "Sparrow.blend")),
            ("Open /One Two Three Four Five Six/Client X/Sparrow.blend now", ("One", "Six", "Client", "Sparrow.blend")),
            ("Open '/Users/O'Connor/Client's Draft/Maple.blend' now", ("Connor", "Client", "Draft", "Maple.blend")),
            (r"Load C:\Users\Jane's Studio\NDA.blend please", ("Jane", "Studio", "NDA.blend")),
            ("Load /工作/Studio Jobs/O'Connor/Model v1.2a Confidential Draft.blend please",
             ("工作", "Studio", "Connor", "Confidential", "Draft.blend")),
            ("Load /work/Model_v1.2a Confidential Draft.blend now", ("work", "Model_v1.2a", "Confidential", "Draft.blend")),
            ("Load /work/Design.co Client X/Sparrow.blend now", ("work", "Design.co", "Client", "Sparrow.blend")),
            ("Load /work/Client X/Release v1.2.3a Build/Secret Draft.blend now",
             ("work", "Release", "Build", "Secret", "Draft.blend")),
            ("Load /work/Client X/Client.Co Project/Secret Draft.blend now",
             ("work", "Client.Co", "Project", "Secret", "Draft.blend")),
            ("Load /work/Client US/UK Confidential Draft.blend now",
             ("work", "US/UK", "Confidential", "Draft.blend")),
            ("Load /work/Three.js Projects/Sparrow.blend now",
             ("work", "Three.js", "Projects", "Sparrow.blend")),
            ("Load /work/Client X/Node.js App/Secret Draft.blend now",
             ("work", "Node.js", "App", "Secret", "Draft.blend")),
            (r"Load C:\Users\Alice\Node.js App\Secret Draft.blend now",
             ("Alice", "Node.js", "App", "Secret", "Draft.blend")),
            ("Load /work/Client.blend Backup/Secret.blend now",
             ("work", "Client.blend", "Backup", "Secret.blend")),
            ("Load /work/Client 2025/2026 NDA/Secret Draft.blend now",
             ("work", "2025/2026", "NDA", "Secret", "Draft.blend")),
            ("Load /work/Design.co Render Team/Secret.blend now",
             ("work", "Design.co", "Render", "Team", "Secret.blend")),
            ("Load /work/Design.co and Partners/Secret.blend now",
             ("work", "Design.co", "Partners", "Secret.blend")),
            ("Load /work/Model.v2 Confidential Draft.blend now",
             ("work", "Model.v2", "Confidential", "Draft.blend")),
            ("Load /work/Client.Co Confidential Draft.blend now",
             ("work", "Client.Co", "Confidential", "Draft.blend")),
            ("Load /work/Client X/Model.v2 Draft.blend now",
             ("work", "Model.v2", "Draft.blend")),
            ("Load /work/Client.co Update Pack/Secret.blend now",
             ("work", "Client.co", "Update", "Pack", "Secret.blend")),
            ("Load /work/Client.co, Ltd/Secret.blend now",
             ("work", "Client.co", "Ltd", "Secret.blend")),
            ("Load /work/Three.js and React/Secret.blend now",
             ("work", "Three.js", "React", "Secret.blend")),
            ("Load /work/Node.js for Mac/Secret.blend now",
             ("work", "Node.js", "Mac", "Secret.blend")),
            (r"Load C:\Work\Three.js Export Folder\Secret.blend now",
             ("Three.js", "Export", "Folder", "Secret.blend")),
            ("Load /work/Client.blend Save Files/Secret.blend now",
             ("Client.blend", "Save", "Files", "Secret.blend")),
            ("Load /work/Project (Three.js) Files/Secret.blend now",
             ("Three.js", "Files", "Secret.blend")),
            ("Load /work/Client.co (NDA) Team/Secret.blend now",
             ("Client.co", "NDA", "Team", "Secret.blend")),
            ("Load /work/Client.co - NDA Team/Secret.blend now",
             ("Client.co", "NDA", "Team", "Secret.blend")),
            (r"Load C:\Work\Client.co - NDA\Secret.blend now",
             ("Client.co", "NDA", "Secret.blend")),
            (r"Load C:\Work\Client.co (2026)\Secret.blend now",
             ("Client.co", "2026", "Secret.blend")),
            ("Load /work/Design.co 渲染 团队/保密 草稿.blend now",
             ("Design.co", "渲染", "团队", "保密", "草稿.blend")),
            ("Load /work/Design.co Studio Team/Secret Client Draft.blend now",
             ("Design.co", "Studio", "Team", "Secret", "Client", "Draft.blend")),
            ("Load /work/Design.co Render Team/secret draft.blend now",
             ("Design.co", "Render", "Team", "secret", "draft.blend")),
            ("Load /work/Design.co Render Team/Sub Dir/My Secret Draft.blend now",
             ("Design.co", "Render", "Sub", "Dir", "Secret", "Draft.blend")),
            ("Load /work/Client.Co 保密草稿.blend now", ("Client.Co", "保密草稿.blend")),
            ("Load /work/Three.js App/assets/textures/wood now",
             ("Three.js", "App", "assets", "textures", "wood")),
            ("See path:/work/Studio X/Client.blend please", ("work", "Studio", "Client.blend")),
            # Round-12/13 held-out P0 vectors: non-ASCII/accented/CJK/Cyrillic/Vietnamese, lowercase dirs, comma-org
            # POSIX & Windows, .v2/.Co tails, multi-word & nested parens, curly apostrophe, and glued CJK single-token.
            ("Load /work/Design.co Team/Secret_Café.blend now", ("Design.co", "Team", "Secret_Café", ".blend")),
            ("Load /work/Design.co München/Secret.blend now", ("Design.co", "München", "Secret.blend")),
            ("Load /work/Design.co Café Team/Secret.blend now", ("Design.co", "Café", "Team", "Secret.blend")),
            ("Load /work/Client.co München Studio/Secret.blend now", ("Client.co", "München", "Studio", "Secret.blend")),
            ("Load /work/Design.co 渲染 Team/Secret.blend now", ("Design.co", "渲染", "Team", "Secret.blend")),
            ("Load /work/Design.co 디자인 Team/Secret.blend now", ("Design.co", "디자인", "Team", "Secret.blend")),
            ("Load /work/Design.co 团队A/Secret.blend now", ("Design.co", "团队A", "Secret.blend")),
            ("Load /work/Design.co Москва Team/Secret.blend now", ("Design.co", "Москва", "Team", "Secret.blend")),
            ("Load /work/Design.co O\u2019Brien Secret.blend now", ("Design.co", "Brien", "Secret.blend")),
            ("Load /work/Client.co backup files/secret.blend now", ("Client.co", "backup", "files", "secret.blend")),
            ("Load /work/Design.co render team/secret.blend now", ("Design.co", "render", "team", "secret.blend")),
            ("Load /work/Design.co render Team/Secret.blend now", ("Design.co", "render", "Team", "Secret.blend")),
            ("Load /work/Three.js client projects/sparrow.blend now", ("Three.js", "client", "projects", "sparrow.blend")),
            ("Load /work/Client.co with Partners/Secret.blend now", ("Client.co", "Partners", "Secret.blend")),
            ("Load /work/Three.js for Web and Mobile/Secret.blend now", ("Three.js", "Web", "Mobile", "Secret.blend")),
            ("Load /work/Client.co, Inc. Team/Secret.blend now", ("Client.co", "Inc.", "Team", "Secret.blend")),
            ("Load /work/Client.co, LLC Team/Secret.blend now", ("Client.co", "LLC", "Team", "Secret.blend")),
            ("Load /work/Client.co, Inc. Team/Secret Draft.blend now", ("Client.co", "Inc.", "Team", "Secret", "Draft.blend")),
            (r"Load C:\Work\Client.co, Inc. Team\Secret.blend now", ("Client.co", "Inc.", "Team", "Secret.blend")),
            (r"Load C:\Work\Client.co, Ltd - NDA\Secret.blend now", ("Client.co", "Ltd", "NDA", "Secret.blend")),
            ("Load /work/Model.v2 secret draft.blend now", ("Model.v2", "secret", "draft.blend")),
            ("Load /work/Model.v1.2a secret draft.blend now", ("Model.v1.2a", "secret", "draft.blend")),
            ("Load /work/Client.Co secret draft.blend now", ("Client.Co", "secret", "draft.blend")),
            ("Load /work/Client.co (NDA 2026) Team/Secret.blend now", ("Client.co", "NDA", "2026", "Team", "Secret.blend")),
            ("Load /work/Client.co (Confidential NDA) Team/Secret.blend now", ("Client.co", "Confidential", "NDA", "Team", "Secret.blend")),
            ("Load /work/Client.co (Project Alpha Beta Gamma)/Secret.blend now", ("Client.co", "Project", "Gamma", "Secret.blend")),
            ("Load /work/(My Three.js) Team/Secret.blend now", ("Three.js", "Team", "Secret.blend")),
            ("请查看/工作/MyFile.blend试试", ("工作", "MyFile.blend")),
            ("请查看/工作/Client X/Secret.blend试试", ("工作", "Client", "Secret.blend")),
            # Round-13/14 held-out P0 vectors: UK FX acronyms, mid-token +Partners/-East, fullwidth comma inside
            # Windows dir, spaced filenames after dotted dirs, >=3-word lowercase dirs, native verb + non-Latin dir,
            # parenthesized slash dirs (2025/2026)/, and .v2 multi-token non-Latin filenames.
            ("Load /vault/Mira.co UK FX Team/Orchid.blend now", ("Mira.co", "UK", "FX", "Team", "Orchid.blend")),
            ("Load /vault/Orchid.co+Partners Team/Neptune.blend now", ("Orchid.co", "Partners", "Team", "Neptune.blend")),
            (r"Load C:\Art\Luna.co-East Team\Orchid.blend now", ("Luna.co", "East", "Team", "Orchid.blend")),
            (r"Load C:\Studio\Aurora.co final render team\Unreleased.glb now", ("Aurora.co", "final", "render", "team", "Unreleased.glb")),
            (r"Load C:\制作\春季，客户\秘密.blend now", ("制作", "春季", "客户", "秘密.blend")),
            ("Load /work/Design.co 渲染 Team/Secret Draft.blend now", ("Design.co", "渲染", "Team", "Secret", "Draft.blend")),
            ("Load /work/Design.co Москва Team/Secret Draft.blend now", ("Design.co", "Москва", "Team", "Secret", "Draft.blend")),
            ("Load /work/Design.co and Partners/Secret Draft.blend now", ("Design.co", "Partners", "Secret", "Draft.blend")),
            ("Load /work/Node.js for Mac/Secret Draft.blend now", ("Node.js", "Mac", "Secret", "Draft.blend")),
            ("Load /work/Client.co - NDA/Secret Draft.blend now", ("Client.co", "NDA", "Secret", "Draft.blend")),
            ("Load /work/Client.co old backup files/secret.blend now", ("Client.co", "old", "backup", "files", "secret.blend")),
            (r"Load C:\Work\Design.co old backup files\secret.blend now", ("Design.co", "old", "backup", "files", "secret.blend")),
            ("打开 /work/Client.co 保密项目 团队/Secret.blend", ("Client.co", "保密项目", "团队", "Secret.blend")),
            ("Открой /work/Design.co Москва Team/Secret.blend", ("Design.co", "Москва", "Team", "Secret.blend")),
            ("Load /work/Client.co (2025/2026)/Secret.blend now", ("Client.co", "2025", "2026", "Secret.blend")),
            ("Load /work/Client.co (A/B Test)/Secret.blend now", ("Client.co", "A/B", "Test", "Secret.blend")),
            ("Load /work/Model.v2 保密 草稿.blend now", ("Model.v2", "保密", "草稿.blend")),
            ("Load /work/Client.blend Backup/Hero.blend now", ("Client.blend", "Backup", "Hero.blend")),
            # Round-14/15 held-out P0 vectors (Neon P0-R14-1a..d + Astra P0-R14-1 & P0-R14-2 512-char boundary).
            ("Load /work/Node.js for Mac/app.js now", ("Node.js", "Mac", "app.js")),
            ("Load /work/Three.js client projects/sparrow.js now", ("Three.js", "client", "projects", "sparrow.js")),
            ("Load /work/Three.js Demo.blend now", ("Three.js", "Demo.blend")),
            ("Load /work/Client.Co My Long Confidential Draft.blend now", ("Client.Co", "Long", "Confidential", "Draft.blend")),
            ("/projects/Northwind.us Motion Lab/Ibis Draft.blend", ("Northwind.us", "Motion", "Lab", "Ibis", "Draft.blend")),
            ("/projects/Cedar.xyz Original Visual Design/Ibis.fbx", ("Cedar.xyz", "Original", "Visual", "Design", "Ibis.fbx")),
            ("/projects/Echo.blend Internal Renders/Ibis Draft.blend", ("Echo.blend", "Internal", "Renders", "Ibis", "Draft.blend")),
            (r"D:\Archive\Kepler.psd client copy\Ibis.blend", ("Archive", "Kepler.psd", "client", "copy", "Ibis.blend")),
            ("/projects/Lark.blend 東京 支社/Ibis.blend", ("Lark.blend", "東京", "支社", "Ibis.blend")),
            ("Load /work/Client.blend Save Files/Secret Draft.blend now", ("Client.blend", "Save", "Files", "Secret", "Draft.blend")),
            ("Load /work/Client.py backup files/secret.blend now", ("Client.py", "backup", "files", "secret.blend")),
            ("Load /work/My.psd 渲染 Team/Secret.blend now", ("My.psd", "渲染", "Team", "Secret.blend")),
            ("Load /vault/Acme.inc APAC VFX Team/Titan.blend now", ("Acme.inc", "APAC", "VFX", "Team", "Titan.blend")),
            (r"Load C:\制作\春季，客户 团队\秘密.blend now", ("制作", "春季", "客户", "团队", "秘密.blend")),
            ("Load /work/Client.co (2025/2026) Team/Secret.blend now", ("Client.co", "2025", "2026", "Team", "Secret.blend")),
            ("Load /work/Client.co (A/B) Team/Secret.blend now", ("Client.co", "A/B", "Team", "Secret.blend")),
            ("请查看/工作 秘密/MyFile.blend试试", ("工作", "秘密", "MyFile.blend")),
            ("打开/My Work/Hero.blend", ("Work", "Hero.blend")),
            ("请查看/Secret.blend试试", ("Secret.blend",)),
            ("/art/Client Name/" + ("assembly-12345678/" * 28) + "Private/Orchid.blend",
             ("Client", "assembly", "Private", "ivate", "Orchid.blend")),
            ("C:\\art\\Client Name\\" + ("assembly-12345678\\" * 28) + "Private\\Orchid.blend",
             ("Client", "assembly", "Private", "ivate", "Orchid.blend")),
            ("/art/Client " + ("a" * 600) + "/Secret.blend", ("Client", "aaaa", "Secret.blend")),
        )
        for text, forbidden in vectors:
            cleaned = session_inherit_payload.sanitize_public(None, text, 900)
            handoff = session_inherit.clean_handoff({"version": 1, "inspection_required": True,
                                                     "summary": {"user_requests_newest_first": [text]}})
            merged = session_inherit_payload.merge_prior_handoff({}, {"user_requests_newest_first": [text]}, None)
            rebased = context_rebase.seed([], handoff={"inspection_required": True,
                                                       "summary": {"user_requests_newest_first": [text]}})
            rebased_dec = json.loads(rebased[rebased.index("{"):])["inherited_context"]["user_requests_newest_first"][0]
            routed, _ = routing.handoff([{"role": "system", "text": "x", "model_text": cleaned}])
            routed_dec = json.loads(routed[routed.index("{"):])["text"]
            for stage in (cleaned, handoff["summary"]["user_requests_newest_first"][0],
                          merged["user_requests_newest_first"][0], rebased_dec, routed_dec):
                for tok in forbidden:
                    self.assertNotIn(tok, stage, f"{tok!r} leaked in stage from {text!r}")

        # 2. Zero ReDoS / O(N) on escaped-apostrophe & single-line quoted inputs; prose preserved after finished path.
        prose = session_inherit_payload.sanitize_public(
            None, "Open /work/a.blend and https://example.com/a/b and RGB/RGBA and 30/60", 400)
        self.assertNotIn("a.blend", prose)
        for keep in ("https://example.com/a/b", "RGB/RGBA", "30/60"):
            self.assertIn(keep, prose)
        prose2 = session_inherit_payload.sanitize_public(
            None, "Open /work/a.blend and RGB/RGBA and 30/60", 400)
        self.assertNotIn("a.blend", prose2)
        for keep in ("RGB/RGBA", "30/60"):
            self.assertIn(keep, prose2)
        # Trailing instructions survive after finished paths regardless of extension (.blend, .blend3, .uasset, .ma, .spp).
        for ext in ("blend", "blend3", "uasset", "ma", "tscn", "unity", "spp", "ktx2"):
            p_prohib = session_inherit_payload.sanitize_public(
                None, f"Open /work/scene.{ext} and do not use File/Save or export OBJ/FBX to overwrite the original", 400)
            self.assertNotIn(f"scene.{ext}", p_prohib)
            self.assertIn("and do not use File/Save or export OBJ/FBX to overwrite the original", p_prohib)
        prose4 = session_inherit_payload.sanitize_public(
            None, "Open /work/a.blend. Fix the bevel and export chair.fbx", 400)
        self.assertIn("Fix the bevel and export chair.fbx", prose4)
        prose5 = session_inherit_payload.sanitize_public(
            None, "打开 /work/scene.blend3 不要用 File/Save 覆盖", 400)
        self.assertNotIn("scene.blend3", prose5)
        self.assertIn("不要用 File/Save 覆盖", prose5)
        # Unambiguously bounded prohibitions & prose (multi-line, quoted, punctuated, bracketed, self-contained
        # parens, non-extension slashes/ratios/URLs on any extension) survive 100% intact across all 5 decoded stages.
        for msg, keep in (
            ("Open /work/a.blend at 1920/1080 and do not use File/Save to overwrite the original",
             "at 1920/1080 and do not use File/Save to overwrite the original"),
            ("打开 /work/scene.blend 不要导出 OBJ/FBX 也不要用 File/Save 覆盖原文件",
             "不要导出 OBJ/FBX 也不要用 File/Save 覆盖原文件"),
            ("Open /work/scene.blend — do not use File/Save or OBJ/FBX to overwrite the original",
             "do not use File/Save or OBJ/FBX to overwrite the original"),
            (r"Open C:\work\scene.blend — do not use File/Save or OBJ/FBX to overwrite the original",
             "do not use File/Save or OBJ/FBX to overwrite the original"),
            ("Open /work/Client X/My Scene.blend — never overwrite original.blend",
             "never overwrite original.blend"),
            ("Open /work/Client X/My Scene.blend. Do not use File/Save on Three.js to overwrite the original",
             "Do not use File/Save on Three.js to overwrite the original"),
            ("Open /work/scene.v2 and do not use File/Save to overwrite the original",
             "and do not use File/Save to overwrite the original"),
            ("Open /work/scene.v1.2 and do not use File/Save to overwrite the original",
             "and do not use File/Save to overwrite the original"),
            ("Open /work/a.blend.1 and do not use File/Save to overwrite the original",
             "and do not use File/Save to overwrite the original"),
            ("Open /work/archive.tar.gz.001 and do not use File/Save to overwrite the original",
             "and do not use File/Save to overwrite the original"),
            ("Open /work/scene.v1.2 16/9 16/9 RGB/RGBA", "16/9 16/9 RGB/RGBA"),
            ("Open /work/dir at 16/9 and keep 30/60", "at 16/9 and keep 30/60"),
            # Neon P1-R14-1a: multi-line boundaries preserved before path scrubbing in sanitize_public.
            ("Öffne /work/a.blend\nNie Backup/Original.blend überschreiben", "Nie Backup/Original.blend überschreiben"),
            ("Check /work/dir\nNever overwrite original.blend", "Never overwrite original.blend"),
            ("See '/work/a.blend\nNever overwrite backup/original.blend'", "Never overwrite backup/original.blend'"),
            ("Don't touch '/work/a.blend\nNever touch 'backup/original.blend'", "Never touch 'backup/original.blend'"),
            ("Open /work/a.blend\u2028Never overwrite backup/original.blend", "Never overwrite backup/original.blend"),
            # Fullwidth punctuation: hard stops (。) preserve trailing prose; comma + non-ext menu preserves File/Save.
            ("打开 /work/scene.blend。不要覆盖 original.blend", "不要覆盖 original.blend"),
            ("打开 /work/scene.blend。不要用 File/Save 覆盖 original.blend", "不要用 File/Save 覆盖 original.blend"),
            ("打开 /projects/wing.blend，不要用File/Save覆盖原文件", "不要用File/Save覆盖原文件"),
            ("打开 /projects/wing.blend。不要用File/Save覆盖原文件", "不要用File/Save覆盖原文件"),
            ("開く /projects/wing.blend、File/Saveを使わないでください", "File/Saveを使わないでください"),
            ("打开 /work/scene.blend。不要覆盖 原目录/原文件.blend", "不要覆盖 原目录/原文件.blend"),
            # Quoted, colon, semicolon, em-dash, and bracketed boundaries (both spaced and glued after .ext).
            ('Open "/work/a.blend" Never overwrite backup/original.blend', "Never overwrite backup/original.blend"),
            ("Open /work/a.blend: Do NOT use File/Save on original.blend to overwrite the original",
             "Do NOT use File/Save on original.blend to overwrite the original"),
            ("Open /work/a.blend: No File/Save on original.blend to overwrite the original",
             "No File/Save on original.blend to overwrite the original"),
            ("Open /work/a.blend: Never Overwrite Original.blend", "Never Overwrite Original.blend"),
            ("Open /work/a.blend:Never overwrite backup/original.blend", ":Never overwrite backup/original.blend"),
            ("Open /work/a.blend; never overwrite backup/original.blend", "never overwrite backup/original.blend"),
            ("Open /work/a.blend;never overwrite backup/original.blend", ";never overwrite backup/original.blend"),
            ("Open /work/a.blend—never overwrite backup/original.blend", "—never overwrite backup/original.blend"),
            ("Open (/work/Client X/My Scene.blend) Never Overwrite Original.blend", "Never Overwrite Original.blend"),
            ("Open (/work/Client X/My Long Scene.blend) Never Overwrite Original.blend", "Never Overwrite Original.blend"),
            ("Open (/work/Client X/My Scene.blend), Never Overwrite Original.blend", "Never Overwrite Original.blend"),
            ("Open [/work/Client X/My Scene.blend] Keep Original.blend untouched", "Keep Original.blend untouched"),
            ("Open (/work/Client X/My Scene.blend) DO NOT use File/Save on original.blend to overwrite the original",
             "DO NOT use File/Save on original.blend to overwrite the original"),
            ("Check (/work/dir) and do not overwrite backup/original.blend", "and do not overwrite backup/original.blend"),
            ("Open /work/a.blend (do not use File/Save)", "(do not use File/Save)"),
            (r"Open C:\work\a.blend" + "\n" + r"Never overwrite backup\original.blend", r"Never overwrite backup\original.blend"),
            ("Open /work/a.blend Never overwrite backup/original.blend; bevel the armrests to 4mm",
             "bevel the armrests to 4mm"),
            ("Load /work/Client.co, Inc. Team/Secret.blend. Then fix lighting", "Then fix lighting"),
            # Non-ASCII clean relative paths (no leading rooted path) stay intact across CJK/Cyrillic/Arabic/Vietnamese.
            ("请不要覆盖 原目录/Original.blend", "请不要覆盖 原目录/Original.blend"),
            ("Не трогай Резерв/Original.blend", "Не трогай Резерв/Original.blend"),
            ("لا تلمس النسخة/Original.blend", "لا تلمس النسخة/Original.blend"),
            ("Đừng ghi đè thư/gốc.blend", "Đừng ghi đè thư/gốc.blend"),
        ):
            out_m = session_inherit_payload.sanitize_public(None, msg, 400)
            handoff_m = session_inherit.clean_handoff({"version": 1, "inspection_required": True,
                                                       "summary": {"user_requests_newest_first": [msg]}})
            merged_m = session_inherit_payload.merge_prior_handoff({}, {"user_requests_newest_first": [msg]}, None)
            rebased_m = context_rebase.seed([], handoff={"inspection_required": True,
                                                         "summary": {"user_requests_newest_first": [msg]}})
            rebased_dec = json.loads(rebased_m[rebased_m.index("{"):])["inherited_context"]["user_requests_newest_first"][0]
            routed_m, _ = routing.handoff([{"role": "system", "text": "x", "model_text": out_m}])
            routed_dec = json.loads(routed_m[routed_m.index("{"):])["text"]
            for stage in (out_m, handoff_m["summary"]["user_requests_newest_first"][0],
                          merged_m["user_requests_newest_first"][0], rebased_dec, routed_dec):
                self.assertIn(keep, stage, f"lost {keep!r} in {stage!r}")
        # Ambiguous unquoted same-clause mixes fail closed with explicit disclosure and ZERO safety reversals.
        from angelo_agent import session_inherit_paths
        for msg, banned_dangle in (
            ("Open /projects/wing.Fbx Do not delete assets/hero.glb or overwrite the original",
             ("wing.Fbx", "hero.glb", "delete", "overwrite")),
            ("Open /projects/wing.Ma Never delete assets/bird.glb or overwrite the original",
             ("wing.Ma", "bird.glb", "delete", "overwrite")),
            ("Öffne /work/a.blend Nie Backup/Original.blend überschreiben",
             ("a.blend", "Original.blend", "überschreiben")),
            ("Öffne /work/a.blend Nicht Backup/Original.blend löschen", ("Original.blend", "löschen")),
            ("Öffne /work/a.blend Keine Assets/Hero.glb exportieren", ("Hero.glb", "exportieren")),
            ("Open /work/a.blend Keep Backup/Original.blend untouched", ("Original.blend", "untouched")),
            ("Open /work/a.blend backup/original.blend must not be overwritten", ("original.blend", "overwritten")),
            ("Open /work/Logo.ai Never export assets/hero.glb to production", ("Logo.ai", "hero.glb", "to production")),
            ("Open /work/A.Exr Never export assets/hero.glb to production", ("A.Exr", "hero.glb", "to production")),
            ("Open /work/A.Usd Never export assets/hero.glb to production", ("A.Usd", "hero.glb", "to production")),
            ("Open /work/Model.v1.2 DO NOT EXPORT Assets/Hero.glb to production", ("Hero.glb", "to production")),
            ("Open /work/a.blend.1 and do not overwrite backup/original.blend", ("a.blend.1", "original.blend", "overwrite")),
            ("Open /projects/dir Never delete assets/bird.glb or overwrite the original", ("bird.glb", "overwrite")),
            ("Open /projects/wing.v3.2 Never overwrite Original.blend", ("wing.v3.2", "Original.blend")),
            ("打开 /projects/wing.v3.2 不要覆盖 原图.blend", ("wing.v3.2", "原图.blend")),
            # Round-16 fail-closed regressions: fullwidth comma + file, parenthetical file, abbreviations, URL/2nd-path/quote/CJK-suffix mid-clause, nested parens, >16 spaced tokens.
            ("打开 /work/scene.blend，不要覆盖 original.blend", ("scene.blend", "original.blend")),
            ("打开 /work/scene.blend，不要覆盖 原目录/原文件.blend", ("scene.blend", "原目录", "原文件.blend")),
            ("请打开 /projects/春季，客户 团队/秘密.blend", ("春季", "客户", "团队", "秘密.blend")),
            (r"Open C:\projects\Blossom.co，Studio\Finch.blend", ("Blossom", "Studio", "Finch.blend")),
            ("Open /work/a.blend (Keep Original.blend untouched)", ("a.blend", "Original.blend", "untouched")),
            ("Open /work/a.blend (do not overwrite backup/original.blend)", ("a.blend", "original.blend", "overwrite")),
            ("Open /work/Client.co (Confidential (Internal))/Hero.blend", ("Client", "Confidential", "Internal", "Hero.blend")),
            ("Open /work/a.blend never overwrite i.e. backup/orig.blend", ("i.e.", "backup/orig.blend")),
            ("Open /work/a.blend never touch e.g. old/orig.blend or scene/main.blend", ("e.g.", "old/orig.blend", "scene/main.blend")),
            ("Open /work/a.blend do not export before 5 p.m. to out/final.blend", ("p.m.", "out/final.blend")),
            ("Open /work/a.blend never overwrite https://example.com/x.blend or backup/orig.blend", ("example.com", "backup/orig.blend")),
            ("Open /work/a.blend never overwrite backup/orig.blend or /work/b.blend", ("backup/orig.blend", "/work/b.blend")),
            ('Open /work/a.blend never overwrite "foo" backup/orig.blend', ('"foo"', "backup/orig.blend")),
            ("打开 /work/a.blend 别覆盖原文件.blend然后导出", ("原文件.blend", "然后导出")),
            ("Open /art/Client " + "Blue " * 18 + "Team/Hawk.blend", ("Client", "Team", "Hawk.blend")),
        ):
            out_fc = session_inherit_payload.sanitize_public(None, msg, 400)
            handoff_fc = session_inherit.clean_handoff({"version": 1, "inspection_required": True,
                                                        "summary": {"user_requests_newest_first": [msg]}})
            merged_fc = session_inherit_payload.merge_prior_handoff({}, {"user_requests_newest_first": [msg]}, None)
            rebased_fc = context_rebase.seed([], handoff={"inspection_required": True,
                                                          "summary": {"user_requests_newest_first": [msg]}})
            self.assertIn(session_inherit_payload.AMBIGUOUS_CONSTRAINT_GUIDANCE, rebased_fc)
            rebased_dec = json.loads(rebased_fc[rebased_fc.index("{"):])["inherited_context"]["user_requests_newest_first"][0]
            routed_fc, _ = routing.handoff([{"role": "system", "text": "x", "model_text": out_fc}])
            routed_dec = json.loads(routed_fc[routed_fc.index("{"):])["text"]
            for stage in (out_fc, handoff_fc["summary"]["user_requests_newest_first"][0],
                          merged_fc["user_requests_newest_first"][0], rebased_dec, routed_dec):
                self.assertIn(session_inherit_paths.AMBIGUOUS_OMITTED, stage, f"missing fail-closed marker in {stage!r}")
                for tok in banned_dangle:
                    self.assertNotIn(tok, stage, f"dangling/leaked {tok!r} in {stage!r}")
        for glued, kept_parts in (("请查看/工作/MyFile.blend试试", ("请查看", "试试")),
                                  ("请查看/工作 秘密/MyFile.blend试试", ("请查看", "试试")),
                                  ("请查看/Secret.blend试试", ("请查看", "试试")),
                                  ("请查看/工作/Client X/Secret.blend试试", ("请查看", "试试")),
                                  ("请查看/工作/Client.co 保密项目 团队/Secret.blend试试", ("请查看", session_inherit_paths.AMBIGUOUS_OMITTED))):
            out_g = session_inherit_payload.sanitize_public(None, glued, 400)
            for kp in kept_parts:
                self.assertIn(kp, out_g)
        # Round-16 clean redaction checks: nested parens without ext, )-Vault, ).blend, mid-token !/–, >512 spaces, quoted root files, BiDi marks, truncation marker preservation.
        for raw, banned, kept in (
            ("Open (/work/(Confidential (Internal))/Hero.blend)", ("Confidential", "Internal", "Hero.blend"), ("(", ")", session_inherit_paths.OMITTED)),
            ("Open /work/(Secret Project)-Vault/Wren.fbx", ("Secret", "Project", "Vault", "Wren.fbx"), (session_inherit_paths.OMITTED,)),
            ("Open /work/(Secret Project).blend", ("Secret", "Project", ".blend"), (session_inherit_paths.OMITTED,)),
            ("Open /work/Team!Private/Sapphire.usd", ("Team", "Private", "Sapphire.usd"), (session_inherit_paths.OMITTED,)),
            ("Open /work/Art–Division/Sapphire.usd", ("Art", "Division", "Sapphire.usd"), (session_inherit_paths.OMITTED,)),
            ("/art/Client" + " " * 512 + "Orders/Violet.blend", ("Client", "Orders", "Violet.blend"), (session_inherit_paths.OMITTED,)),
            ('Open "/Blue Petrel.blend" now', ("Blue", "Petrel.blend"), (session_inherit_paths.OMITTED, "now")),
            ("Fix \u061c\u200e\u200f\u202e lighting", ("\u061c", "\u200e", "\u200f", "\u202e"), ("Fix", "lighting")),
            (("A " * 460) + "Open /work/a.blend Never overwrite backup/orig.blend", ("backup/orig.blend",), (session_inherit_paths.AMBIGUOUS_OMITTED,)),
        ):
            cleaned_r16 = session_inherit_payload.sanitize_public(None, raw, 900)
            for b in banned:
                self.assertNotIn(b, cleaned_r16)
            for k in kept:
                self.assertIn(k, cleaned_r16)
        # Real 2-hop inherit_into_new_chat chain (A -> B -> C) with per-request JSON-decoded checks covering POSIX, CJK, and Windows.
        self._wire_create_session_with_initial_save()
        self.blender.save("chain_r15.blend")
        chat_a = self.session_chat()
        chat_a.state["messages"].extend([
            {"role": "user", "text": "Load /vault/Mira.co UK FX Team/Orchid.blend; 打开 /projects/wing.blend，不要用File/Save覆盖原文件"},
            {"role": "user", "text": r"Open C:\work\a.blend" + "\n" + r"Never overwrite backup\original.blend"},
            {"role": "user", "text": "Open /projects/wing.Fbx Do not delete assets/hero.glb or overwrite the original"},
        ])
        chat_b = session_inherit.inherit_into_new_chat(chat_a, self.blender.ui)
        chat_c = session_inherit.inherit_into_new_chat(chat_b, self.blender.ui)
        for hop in (chat_b, chat_c):
            seen_hop, _ = routing.handoff(hop.state["messages"])
            decoded_reqs, decoded_summary = [], {}
            for line in seen_hop.splitlines():
                if line.startswith("{"):
                    row = json.loads(line)
                    txt = row.get("text", "")
                    if "{" in txt:
                        decoded_summary = json.loads(txt[txt.index("{"):])
                        decoded_reqs = decoded_summary.get("user_requests_newest_first", [])
            self.assertEqual(len(decoded_reqs), 4)
            self.assertTrue(decoded_summary.get("ambiguous_clauses_omitted"))
            self.assertIn(session_inherit_paths.AMBIGUOUS_OMITTED, decoded_reqs[0])
            self.assertNotIn("overwrite the original", decoded_reqs[0])
            self.assertIn(r"Never overwrite backup\original.blend", decoded_reqs[1])
            self.assertNotIn(r"C:\work\a.blend", decoded_reqs[1])
            self.assertIn("不要用File/Save覆盖原文件", decoded_reqs[2])
            for leaked in ("Mira.co", "UK FX", "Orchid.blend", "/projects/wing.blend"):
                self.assertNotIn(leaked, decoded_reqs[2])
        # Ratio/slash preservation on /work/dir and /work/scene.v1.2, and machine-scaled linear O(N) cost checks.
        import machine_clock
        for pref in ("/work/a.blend ", "/work/scene.v1.2 ", "/work/dir "):
            self.assertEqual(session_inherit_paths._scrub_unquoted_paths(pref + "30/60 " * 200).count("30/60"), 200)
            self.assertEqual(session_inherit_paths._scrub_unquoted_paths(pref + "foo/bar " * 200).count("foo/bar"), 200)
        for label, fn, sample, budget in (
            ("unmatched_closers_40k", session_inherit_paths._scrub_unquoted_paths, "/a/b" + ")" * 40000, 0.15),
            ("dir_ratios_11k", session_inherit_paths._scrub_unquoted_paths, "/work/dir " + "30/60 " * 11000, 0.15),
            ("dotver_fail_10k", session_inherit_paths._scrub_unquoted_paths, "/work/a.v" + "1.1" * 10000 + "+", 0.15),
            ("dot_run_50k", session_inherit_paths._scrub_unquoted_paths, "/a/" + ".0" * 25000 + "!", 0.15),
            ("quoted_cr_40k", session_inherit_paths._scrub_quoted_paths, "'/a/b'\r" * 40000, 0.30),
            ("fw_comma_posix_4k", session_inherit_paths._scrub_unquoted_paths, "/a/b.fbx，" * 4000, 0.30),
            ("fw_comma_win_10k", session_inherit_paths._scrub_unquoted_paths, "C:\\a，b " * 10000, 0.30),
            ("glued_colons_20k", session_inherit_paths._scrub_unquoted_paths, "/work/" + "a.1:" * 20000, 0.30),
            ("semicolons_slash_20k", session_inherit_paths._scrub_unquoted_paths, "/work/a.blend " + ";" * 20000 + "/b", 0.15),
        ):
            self.assertIsInstance(machine_clock.assert_cost(self, lambda f=fn, s=sample: f(s), budget, label), str)
        # Zero ReDoS / O(N) on escaped apostrophes, CR-only multiline, single-line quotes, and long digit runs.
        for redos in ("See '/" + r"\'a" * 200 + "x", "See '//" + r"\'a" * 200 + "x",
                      "/a/b " * 4000, "'/a/b' " * 4000,
                      "/Model_v1." + ("0" * 10000) + ".blend", "/1." + ("0" * 10000) + ".blend",
                      "/Model.v" + ("0" * 10000) + ".blend"):
            self.assertIsInstance(session_inherit_payload.sanitize_public(None, redos, 400), str)
        self.assertIsInstance(session_inherit_payload._scrub_quoted_paths("'/a/b'\r" * 4000), str)
        self.assertIsNotNone(session_inherit.clean_handoff(
            {"version": 1, "inspection_required": True,
             "summary": {"user_requests_newest_first": ["See '//" + r"\'a" * 200 + "x"]}}))

        # 3. Neon P2-R5-1 & P2-R5-2 + Astra nits: omitted_counts preserved, malformed fields never crash, stale active_goal dropped.
        dirty = {
            "interrupted_turn": {"cut_off_request": True, "done": ["angelo_view"], "may_have_applied": [],
                                 "did_not_run": [], "omitted_counts": {"done": 3, "may_have_applied": 1, "bad": 9}},
            "last_assistant_reply": 123456,
            "planned_steps": [12345, "Valid step"],
            "older_requests_omitted": "bad",
            "user_requests_newest_first": [999, "Build chair"],
        }
        cleaned_sum = session_inherit_payload.sanitize_summary(None, dirty)
        self.assertEqual(cleaned_sum["interrupted_turn"]["omitted_counts"], {"done": 3, "may_have_applied": 1})
        self.assertNotIn("last_assistant_reply", cleaned_sum)
        self.assertEqual(cleaned_sum["planned_steps"], ["Valid step"])
        self.assertNotIn("older_requests_omitted", cleaned_sum)
        merged_clean = session_inherit_payload.merge_prior_handoff(
            dirty, {"active_goal": "Paused earlier goal", "planned_steps": ["Old step"]}, None)
        self.assertNotIn("active_goal", merged_clean)
        self.assertNotIn("last_assistant_reply", merged_clean)
        self.assertNotIn("older_requests_omitted", merged_clean)
        fitted, _enc = session_inherit_payload.fit_summary_json(merged_clean, 240)
        fitted_direct, _enc_direct = session_inherit_payload.fit_summary_json(dirty, 240)
        self.assertIsInstance(fitted_direct, dict)
        # Boundary count 10_000 stays valid (clamped <= 10_000) across budget trimming and subsequent re-sanitization.
        cap_fit, _ = session_inherit_payload.fit_summary_json(
            {"user_requests_newest_first": ["Req A " + ("x" * 120), "Req B " + ("y" * 120)],
             "older_requests_omitted": 10_000}, 180)
        self.assertEqual(cap_fit.get("older_requests_omitted"), 10_000)
        self.assertEqual(session_inherit_payload.sanitize_summary(None, cap_fit).get("older_requests_omitted"), 10_000)
        self.assertIsInstance(session_inherit_ui.details_text(fitted), str)
        self.assertIsInstance(session_inherit_ui.details_text(dirty), str)

        # 4. Astra P0-2 / Neon P1-R5-2: Legacy missing-stamped same-ID upgrade with conflicting OR missing gen requires CHANGED.
        state_dir = str(Path(self.root.name) / "r5_legacy_gen")
        path = str(Path(self.root.name) / "legacy_gen.blend")
        continuity.record_save(state_dir, "a" * 32, path, [1, 5, 5], [1, 6, 6],
                               same_file=identity.same_file, stamped=True,
                               was_previously_stamped=False, previous_gen=[4096, 1700])
        for rec_gen in ([4096, 9999], None):
            self.assertFalse(continuity.same_document_match(
                "a" * 32, path, "a" * 32, path, [1, 5, 5], [1, 6, 6],
                same_file=identity.same_file, stamped=True, state_dir=state_dir,
                recorded_stamped=None, recorded_gen=rec_gen, incoming_gen=[4096, 1800],
            ))
            self.assertTrue(continuity.elsewhere_match(
                {"id": "a" * 32, "path": path, "file": [1, 5, 5], "gen": rec_gen} if rec_gen else
                {"id": "a" * 32, "path": path, "file": [1, 5, 5]},
                "a" * 32, path, [1, 6, 6], same_file=identity.same_file, stamped=True,
                state_dir=state_dir, incoming_gen=[4096, 1800],
            ))
        # Inode rotation 10 -> 11 -> 10 still requires generation match for legacy missing-stamped upgraded_from!
        continuity.record_save(state_dir, "a" * 32, path, [1, 6, 6], [1, 5, 5],
                               same_file=identity.same_file, stamped=True, was_previously_stamped=True)
        self.assertFalse(continuity.same_document_match(
            "a" * 32, path, "a" * 32, path, [1, 5, 5], [1, 5, 5],
            same_file=identity.same_file, stamped=True, state_dir=state_dir,
            recorded_stamped=None, recorded_gen=None, incoming_gen=[4096, 1900],
        ))
        self.assertTrue(continuity.elsewhere_match(
            {"id": "a" * 32, "path": path, "file": [1, 5, 5]}, "a" * 32, path, [1, 5, 5],
            same_file=identity.same_file, stamped=True, state_dir=state_dir, incoming_gen=[4096, 1900],
        ))
        # Genuine legacy stamped chat (NOT upgraded_from) still auto-rebinds across Angelo saves.
        path_stamped = str(Path(self.root.name) / "legacy_already_stamped.blend")
        continuity.record_save(state_dir, "b" * 32, path_stamped, [1, 10, 10], [1, 11, 11],
                               same_file=identity.same_file, stamped=True, was_previously_stamped=True)
        self.assertTrue(continuity.same_document_match(
            "b" * 32, path_stamped, "b" * 32, path_stamped, [1, 10, 10], [1, 11, 11],
            same_file=identity.same_file, stamped=True, state_dir=state_dir,
            recorded_stamped=None, recorded_gen=None, incoming_gen=[4096, 1800],
        ))
        # End-to-end controller restore with missing `stamped` and conflicting generation posts CHANGED (no auto-rebind).
        self.blender.disk[self.blender.path("legacy_ctrl.blend")] = [("Scene", {})]
        self.blender.open("legacy_ctrl.blend")
        ctrl_legacy = self.session_chat()
        rec_before = copy.deepcopy(ctrl_legacy.state["document_file"])
        self.blender.save("legacy_ctrl.blend")
        self.blender.open("legacy_ctrl.blend")
        restored_legacy = self.chat(work=True)
        restored_legacy.document = None
        restored_legacy.state["document_file"] = {
            "id": identity.current(self.blender.ui),
            "path": rec_before["path"],
            "scene": "Scene",
            "file": rec_before["file"],
            "gen": [rec_before["gen"][0], rec_before["gen"][1] + 99999] if rec_before.get("gen") else [4096, 99999],
        }
        identity.restore(restored_legacy, self.blender.ui)
        self.assertIsNone(restored_legacy.document)
        self.assertIsNotNone(restored_legacy.awaited_file)
        self.assertTrue(document_offer.standing(restored_legacy))

        # 5. Astra P1-1 / Neon P1-R5-3: Unloaded chat with mismatched task_memory blocks BOTH live & prior project_brief.
        self._wire_create_session_with_initial_save()
        self.blender.save("unloaded_brief.blend")
        src = self.session_chat()
        src.state["messages"].append({"role": "user", "text": "Continue polishing handle"})
        src.state["task_memory"] = task_memory.new_memory(str(src.store.directory.resolve()), ("foreign-load", 88888))
        src.state["task_memory"]["brief"]["objective"] = "FOREIGN UNLOADED LIVE BRIEF"
        src.state["task_memory"]["planned_steps"] = ["FOREIGN UNLOADED STEP"]
        src.state["session_handoff"] = {
            "version": 1, "inspection_required": True, "had_crash": False,
            "summary": {"project_brief": {"objective": "FOREIGN UNLOADED PRIOR BRIEF"},
                        "planned_steps": ["FOREIGN PRIOR STEP"]},
        }
        src.save()
        src_sid = src.state["id"]
        src_dir = str(src.store.directory)
        self.blender.ui.state_directory = lambda: src_dir
        self.blender.ui._controllers.pop(src_sid, None)
        self.blender.ui._sessions = SimpleNamespace(records={src_sid: {"id": src_sid, "title": "Unloaded"}},
                                                    update=lambda *_: None, save=lambda: None)
        unloaded = session_inherit.load_source_by_id(self.blender.ui, src_sid)
        inherited = session_inherit.inherit_into_new_chat(unloaded, self.blender.ui)
        model_seen, _ = routing.handoff(inherited.state["messages"])
        self.assertEqual(inherited.state["task_memory"]["brief"]["objective"], "")
        self.assertEqual(inherited.state["task_memory"]["planned_steps"], [])
        self.assertNotIn("FOREIGN UNLOADED LIVE BRIEF", model_seen)
        self.assertNotIn("FOREIGN UNLOADED PRIOR BRIEF", model_seen)
        self.assertNotIn("FOREIGN UNLOADED STEP", model_seen)
        self.assertNotIn("FOREIGN PRIOR STEP", model_seen)
        # Incomplete foreign scope.project (missing project_revision) blocked BOTH via SessionStore.save() AND raw JSON!
        src2 = self.session_chat()
        src2.state["messages"].append({"role": "user", "text": "Refine bevel"})
        bad_mem = copy.deepcopy(src2.state["task_memory"])
        bad_mem["scope"]["project"] = "sha256:" + ("9" * 64)
        bad_mem["scope"]["project_revision"] = None
        bad_mem["brief"]["objective"] = "INCOMPLETE FOREIGN PROJECT BRIEF"
        bad_mem["planned_steps"] = ["INCOMPLETE FOREIGN STEP"]
        src2.state["task_memory"] = bad_mem
        src2.save()
        src2_sid = src2.state["id"]
        self.blender.ui._controllers.pop(src2_sid, None)
        self.blender.ui._sessions.records[src2_sid] = {"id": src2_sid, "title": "IncProj"}
        # 5a: After real SessionStore.save(), task_memory.clean_memory fails closed (foreign brief never persisted).
        unloaded2 = session_inherit.load_source_by_id(self.blender.ui, src2_sid)
        inh2 = session_inherit.inherit_into_new_chat(unloaded2, self.blender.ui)
        self.assertEqual(inh2.state["task_memory"]["brief"]["objective"], "")
        self.assertNotIn("INCOMPLETE FOREIGN PROJECT BRIEF", routing.handoff(inh2.state["messages"])[0])
        # 5b: Direct raw on-disk journal containing incomplete foreign scope.project + brief + prior brief is ALSO blocked!
        raw_jpath = Path(src_dir) / "sessions" / f"{src2_sid}.json"
        raw_j = json.loads(raw_jpath.read_text(encoding="utf-8").splitlines()[0])
        raw_j["task_memory"] = bad_mem
        raw_j["session_handoff"] = {"version": 1, "inspection_required": True, "had_crash": False,
                                    "summary": {"project_brief": {"objective": "RAW INCOMPLETE PRIOR BRIEF"},
                                                "planned_steps": ["RAW INCOMPLETE PRIOR STEP"]}}
        raw_jpath.write_text(json.dumps(raw_j) + "\n", encoding="utf-8")
        unloaded3 = session_inherit.load_source_by_id(self.blender.ui, src2_sid)
        self.assertEqual(unloaded3.state["task_memory"]["brief"]["objective"], "INCOMPLETE FOREIGN PROJECT BRIEF")
        inh3 = session_inherit.inherit_into_new_chat(unloaded3, self.blender.ui)
        seen3, _ = routing.handoff(inh3.state["messages"])
        self.assertEqual(inh3.state["task_memory"]["brief"]["objective"], "")
        self.assertEqual(inh3.state["task_memory"]["planned_steps"], [])
        self.assertNotIn("INCOMPLETE FOREIGN PROJECT BRIEF", seen3)
        self.assertNotIn("RAW INCOMPLETE PRIOR BRIEF", seen3)
        self.assertNotIn("RAW INCOMPLETE PRIOR STEP", seen3)

        # 6. Astra P1-3 / Neon P1-R5-1 / P2-R6-1: Single atomic read, blank label fails closed, EACCES/corrupt fail closed.
        reg_path = external_requests.ClientRegistry(src_dir).path
        reg_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            reg_path.write_text("{corrupt json", encoding="utf-8")
            self.assertEqual(session_inherit._external_label_checked(src_dir, src_sid), "external")
            self.assertTrue(session_inherit._is_excluded_chat(session_inherit.load_source_by_id(self.blender.ui, src_sid)))
            reg_path.write_text('{"version": 1, "clients": {"c": {"session_id": "not-a-uuid"}}}', encoding="utf-8")
            self.assertEqual(session_inherit._external_label_checked(src_dir, src_sid), "external")
            reg_path.write_text(json.dumps({"version": 1, "clients": {"": {"session_id": src_sid}}}), encoding="utf-8")
            self.assertEqual(session_inherit._external_label_checked(src_dir, src_sid), "external")
            reg_path.write_text('{"version": 1, "clients": {}}', encoding="utf-8")
            self.assertEqual(session_inherit._external_label_checked(src_dir, src_sid), "")
            # Single atomic read: alternating UNKNOWN then OK still fails closed on the single read!
            with mock.patch.object(kept_state, "read", side_effect=[(None, kept_state.UNKNOWN),
                                                                    ({"version": 1, "clients": {}}, kept_state.OK)]) as m_read:
                self.assertEqual(session_inherit._external_label_checked(src_dir, src_sid), "external")
                self.assertEqual(m_read.call_count, 1)
            if os.name != "nt" and os.geteuid() != 0:
                os.chmod(reg_path, 0)
                self.assertEqual(session_inherit._external_label_checked(src_dir, src_sid), "external")
                self.assertFalse(session_inherit.can_inherit(session_inherit.load_source_by_id(self.blender.ui, src_sid)))
        finally:
            if reg_path.exists():
                os.chmod(reg_path, stat.S_IRUSR | stat.S_IWUSR)
                reg_path.unlink()

        # 7. Astra nit: Missing sessions/ directory never resurrects stale metadata in _merge_concurrent_sessions.
        no_sess_dir = Path(self.root.name) / "no_sessions_dir"
        no_sess_dir.mkdir(parents=True, exist_ok=True)
        no_sess_idx = no_sess_dir / "conversations.json"
        ghost_id = str(uuid.uuid4())
        self.assertIsNone(session_kept.write_index(no_sess_idx, {
            "version": 1, "active": ghost_id,
            "sessions": [{"id": ghost_id, "title": "Ghost", "provider": "codex_subscription", "updated": 5.0}],
        }))
        self.assertEqual(json.loads(no_sess_idx.read_text(encoding="utf-8"))["sessions"], [])



if __name__ == "__main__":
    unittest.main()
