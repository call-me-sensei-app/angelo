# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Delete keeps live and saved project dependencies, and rolls a failed move all the way back."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from machine_clock import assert_cost

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import chat_workspace, chat_workspace_retention, conversations  # noqa: E402
from angelo_agent import conversations_delete, document_identity  # noqa: E402
from angelo_agent.sessions import SessionCollection  # noqa: E402


class DeleteWorkspace(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="angelo-delete-workspace-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.state = self.root / "state"
        self.state.mkdir()
        collection = SessionCollection(self.state)
        previous = collection.active
        self.chat = collection.create()
        collection.activate(previous)
        self.record = collection.records[self.chat]
        self.ui = SimpleNamespace(_sessions=collection, _controllers={}, _drafts={},
                                  state_directory=lambda: self.state)
        self.workspace = chat_workspace.folder(self.state, self.chat)
        self.workspace.mkdir(parents=True)
        self.texture = self.workspace / "texture.png"
        self.texture.write_bytes(b"linked texture")
        self.entry_folder = self.state / conversations.TRASH / self.chat

    def delete(self, paths, *, document="", scans=1):
        blend_paths = mock.Mock(return_value=[str(path) for path in paths])
        bpy = SimpleNamespace(data=SimpleNamespace(filepath=document),
                              utils=SimpleNamespace(blend_paths=blend_paths))
        with mock.patch.dict(sys.modules, bpy=bpy):
            entry = conversations_delete.delete(self.ui, self.chat, switch=mock.Mock())
        self.assertEqual(blend_paths.call_args_list, [mock.call(absolute=True)] * scans)
        self.assertNotIn(self.chat, self.ui._sessions.records)
        return entry

    def test_linked_texture_stays_through_delete_and_expiry(self):
        entry = self.delete([self.texture])
        self.assertTrue(entry[chat_workspace.KEPT_FOR_DOCUMENT])
        self.assertTrue(entry[chat_workspace.LEFT])
        self.assertFalse(chat_workspace.kept_for_document(self.workspace))
        self.assertEqual(self.texture.read_bytes(), b"linked texture")
        self.assertEqual(conversations.purge(self.state, now=entry["deleted"], keep_days=0,
                                             keep_workspace=lambda path: path == self.workspace), 0)
        # A later save permanently protects the link even once this document closes.
        chat_workspace.keep_saved_document(self.state, SimpleNamespace(
            utils=SimpleNamespace(blend_paths=lambda **_: [str(self.texture)])))
        self.assertEqual(conversations.purge(self.state, now=entry["deleted"], keep_days=0), 1)
        self.assertFalse(self.entry_folder.exists())
        self.assertEqual(self.texture.read_bytes(), b"linked texture")

    def test_saved_texture_stays_after_closing_the_project_and_purging_the_chat(self):
        unrelated = chat_workspace.folder(self.state, self.ui._sessions.active)
        unrelated.mkdir()
        project = str(self.root / "project.blend")
        blend_paths = mock.Mock(return_value=[str(self.texture)])
        bpy = SimpleNamespace(data=SimpleNamespace(filepath=project, scenes=()),
                              utils=SimpleNamespace(blend_paths=blend_paths))
        self.ui.bpy, self.ui._document_serial = bpy, "saved project"
        with mock.patch.multiple(document_identity, _saving=project, _open=(None, None, "", None)):
            document_identity.after_save(self.ui)
        blend_paths.assert_called_once_with(absolute=True)
        self.assertTrue(self.workspace.with_suffix("." + chat_workspace.KEPT_FOR_DOCUMENT).is_file())
        self.assertFalse(chat_workspace.kept_for_document(unrelated))

        entry = self.delete([], document=str(self.root / "other.blend"), scans=0)
        self.assertTrue(entry[chat_workspace.KEPT_FOR_DOCUMENT])
        self.assertEqual(conversations.purge(self.state, now=entry["deleted"], keep_days=0), 1)
        self.assertFalse(self.entry_folder.exists())
        self.assertEqual(self.texture.read_bytes(), b"linked texture")

    def test_save_without_chat_folders_skips_the_dependency_scan(self):
        chat_workspace.parent(self.root).mkdir()
        blend_paths = mock.Mock()
        chat_workspace.keep_saved_document(self.root, SimpleNamespace(utils=SimpleNamespace(blend_paths=blend_paths)))
        blend_paths.assert_not_called()

    def test_save_copy_keeps_its_links_without_moving_the_open_document(self):
        original, copy = str(self.root / "original.blend"), str(self.root / "copies" / "copy.blend")
        # With remapping disabled, a // link in the copy is relative to the copy's folder.
        path = "//" + os.path.relpath(self.texture, Path(copy).parent).replace(os.sep, "/")
        blend_paths = mock.Mock(side_effect=[[], [path]])
        bpy = SimpleNamespace(data=SimpleNamespace(filepath=original), utils=SimpleNamespace(blend_paths=blend_paths))
        self.ui.bpy = bpy
        stamp = ("open", "document", original, None)
        with mock.patch.multiple(document_identity, _saving=copy, _open=stamp):
            document_identity.after_save(self.ui)
            self.assertEqual(document_identity._open, stamp)
        self.assertEqual(blend_paths.call_args_list, [mock.call(absolute=True), mock.call(local=True)])
        entry = self.delete([], document=original, scans=0)
        self.assertTrue(entry[chat_workspace.KEPT_FOR_DOCUMENT])
        self.assertEqual(conversations.purge(self.state, now=entry["deleted"], keep_days=0), 1)
        self.assertEqual(self.texture.read_bytes(), b"linked texture")

    def test_private_copy_skips_the_dependency_scan(self):
        blend_paths = mock.Mock(return_value=[str(self.texture)])
        self.ui.bpy = SimpleNamespace(data=SimpleNamespace(filepath=""), utils=SimpleNamespace(blend_paths=blend_paths))
        with mock.patch.object(document_identity, "_saving", str(self.state / "private.blend")):
            document_identity.after_save(self.ui)
        blend_paths.assert_not_called()
        self.assertFalse(chat_workspace.kept_for_document(self.workspace))

    def test_failed_keep_is_retried_from_a_pending_marker_at_startup(self):
        keep = self.workspace.with_suffix("." + chat_workspace.KEPT_FOR_DOCUMENT)
        pending = keep.with_suffix(keep.suffix + ".pending")
        touch = chat_workspace_retention._touch_record

        def fail_keep(path):
            if path == keep:
                raise PermissionError("keep is temporarily unwritable")
            touch(path)

        bpy = SimpleNamespace(utils=SimpleNamespace(blend_paths=lambda **_: [str(self.texture)]))
        with mock.patch.object(chat_workspace_retention, "_unwritten", set()):
            with mock.patch.object(chat_workspace_retention, "_touch_record", side_effect=fail_keep):
                chat_workspace.keep_saved_document(self.state, bpy)
            self.assertFalse(keep.exists())
            self.assertTrue(pending.is_file())
        self.assertTrue(chat_workspace.kept_for_document(self.workspace))   # No memory survives a restart.
        chat_workspace.migrate_at_start(self.state, background=False)
        self.assertTrue(keep.is_file())
        self.assertFalse(pending.exists())
        entry = self.delete([], scans=0)
        self.assertTrue(entry[chat_workspace.KEPT_FOR_DOCUMENT])

    def test_shutdown_retries_when_both_keep_writes_failed(self):
        keep = self.workspace.with_suffix("." + chat_workspace.KEPT_FOR_DOCUMENT)
        pending = keep.with_suffix(keep.suffix + ".pending")
        bpy = SimpleNamespace(utils=SimpleNamespace(blend_paths=lambda **_: [str(self.texture)]))
        with mock.patch.object(chat_workspace_retention, "_unwritten", set()):
            with mock.patch.object(chat_workspace_retention, "_touch_record", side_effect=PermissionError) as touch:
                chat_workspace.keep_saved_document(self.state, bpy)
            self.assertEqual(touch.call_args_list, [mock.call(keep), mock.call(pending)])
            self.assertTrue(chat_workspace.kept_for_document(self.workspace))
            self.assertFalse(keep.exists())
            self.assertFalse(pending.exists())
            chat_workspace_retention._retry_unwritten()
        self.assertTrue(keep.is_file())

    def test_save_uses_the_registered_alias_and_does_not_probe_dependencies(self):
        alias = self.root / "state-alias" / "workspaces"
        paths = [str(alias / self.chat / self.texture.name), "//offline-host/share/map.exr", "/net/offline/map.exr"]
        bpy = SimpleNamespace(utils=SimpleNamespace(blend_paths=lambda **_: paths))
        with mock.patch.object(chat_workspace_retention, "_keep_alias", return_value=str(alias)), \
                mock.patch.object(os.path, "realpath", side_effect=AssertionError("looked up a dependency")):
            chat_workspace.keep_saved_document(self.state, bpy)
        self.assertTrue(chat_workspace.kept_for_document(self.workspace))

    def test_remote_workspace_parent_keeps_links_without_a_dependency_lookup(self):
        target = str(self.root / "project.blend")
        blend_paths = mock.Mock(return_value=["//offline/share/map.exr", str(self.texture)])
        self.ui.bpy = SimpleNamespace(data=SimpleNamespace(filepath=target), utils=SimpleNamespace(blend_paths=blend_paths))
        with mock.patch.object(chat_workspace_retention, "_keep_alias", return_value=None), \
                mock.patch.object(os.path, "realpath", side_effect=AssertionError("resolved a dependency")):
            self.assertTrue(chat_workspace.saved_document(self.ui, target))
        other = SimpleNamespace(data=SimpleNamespace(filepath=str(self.root / "other.blend")),
                                utils=SimpleNamespace(blend_paths=lambda **_: []))
        with mock.patch.dict(sys.modules, bpy=other):
            entry = conversations_delete.delete(self.ui, self.chat, switch=mock.Mock())
        conversations.settle(self.state, {}, keep_workspace=lambda _: False)
        self.assertEqual(conversations.purge(self.state, now=entry["deleted"], keep_days=0), 1)
        self.assertEqual(self.texture.read_bytes(), b"linked texture")
        blend_paths.assert_called_once_with(absolute=True)
        self.assertTrue(chat_workspace.kept_for_document(self.workspace))
        self.assertTrue(entry[chat_workspace.KEPT_FOR_DOCUMENT])

    def test_confined_save_captures_paths_before_the_document_changes(self):
        target = str(self.root / "saved.blend")
        blend_paths = mock.Mock(return_value=[str(self.texture)])
        self.ui.bpy = SimpleNamespace(data=SimpleNamespace(filepath=target), utils=SimpleNamespace(blend_paths=blend_paths))
        self.ui.state_directory = lambda **_: self.state
        with mock.patch.object(chat_workspace_retention, "_saved_links", {}), \
                mock.patch.object(chat_workspace_retention.script_confinement, "confined", return_value=True) as confined:
            with mock.patch.object(chat_workspace_retention, "_write_keep") as write:
                self.assertTrue(chat_workspace.saved_document(self.ui, target))
                chat_workspace_retention.flush_saved_documents(self.state)
                write.assert_not_called()
            blend_paths.return_value = []
            self.ui.bpy.data.filepath = str(self.root / "other.blend")
            confined.return_value = False
            chat_workspace_retention.flush_saved_documents(self.state)
        blend_paths.assert_called_once_with(absolute=True)
        self.assertTrue(chat_workspace.kept_for_document(self.workspace))

    def test_a_failed_flush_leaves_the_snapshot_for_the_next_tick(self):
        target = str(self.root / "captured.blend")
        snapshot = {str(self.texture)}
        with mock.patch.object(chat_workspace_retention, "_saved_links", {target: snapshot}) as saved:
            with mock.patch.object(chat_workspace_retention, "_keep_links", side_effect=RuntimeError("not ready")):
                with self.assertRaisesRegex(OSError, "not ready"):
                    chat_workspace_retention.flush_saved_documents(self.state, strict=True)
            self.assertEqual(saved, {target: snapshot})
            chat_workspace_retention.flush_saved_documents(self.state)
            self.assertEqual(saved, {})
        self.assertTrue(chat_workspace.kept_for_document(self.workspace))

    def test_a_target_that_keeps_failing_never_stops_the_pump_or_the_other_targets(self):
        """The pump flushes before any dispatch: a flush that raised on every tick stopped the agent."""
        broken, healthy = str(self.root / "broken.blend"), str(self.root / "healthy.blend")
        real = chat_workspace_retention._keep_links
        calls = []

        def keep(root, alias, paths):
            calls.append(paths())
            if paths() is broken_paths:
                raise ValueError("unexpected path")
            return real(root, alias, paths)

        broken_paths, healthy_paths = {str(self.root / "elsewhere.exr")}, {str(self.texture)}
        self.addCleanup(chat_workspace_retention._flush_failed.clear)
        with mock.patch.object(chat_workspace_retention, "_saved_links",
                               {broken: broken_paths, healthy: healthy_paths}) as saved, \
                mock.patch.object(chat_workspace_retention, "_keep_links", side_effect=keep), \
                self.assertLogs(chat_workspace_retention.__name__, level="WARNING") as logs:
            for _tick in range(3):
                chat_workspace_retention.flush_saved_documents(self.state)
            self.assertEqual(saved, {broken: broken_paths})
        self.assertEqual(len([line for line in logs.output if "broken.blend" in line]), 1)
        self.assertTrue(chat_workspace.kept_for_document(self.workspace))

    def test_shutdown_retries_unwritten_keeps_even_if_flushing_snapshots_raises(self):
        record = self.workspace.with_suffix("." + chat_workspace.KEPT_FOR_DOCUMENT)
        with mock.patch.object(chat_workspace_retention, "_unwritten", {record}) as pending, \
                mock.patch.object(chat_workspace_retention, "flush_saved_documents", side_effect=RuntimeError("no UI")):
            with self.assertLogs(chat_workspace_retention.__name__, level="ERROR"):
                chat_workspace_retention._retry_unwritten()
            self.assertEqual(pending, set())
        self.assertTrue(record.is_file())

    def test_delete_records_a_keep_for_a_saved_project_even_without_its_save_handler(self):
        entry = self.delete([self.texture], document=str(self.root / "saved.blend"))
        self.assertTrue(entry[chat_workspace.KEPT_FOR_DOCUMENT])
        self.assertNotIn(chat_workspace.LEFT, entry)
        self.assertTrue(chat_workspace.kept_for_document(self.workspace))
        conversations.settle(self.state, {}, keep_workspace=lambda _: False)
        self.assertEqual(conversations.purge(self.state, now=entry["deleted"], keep_days=0), 1)
        self.assertTrue(self.texture.is_file())

    def test_open_document_checks_the_entire_lexical_list_before_resolving(self):
        alias = self.root / "state-alias" / "workspaces"
        paths = [str(self.root / "ordinary-texture.exr"), str(alias / self.chat / self.texture.name)]
        with mock.patch.object(chat_workspace_retention, "_keep_alias", return_value=str(alias)), \
                mock.patch.object(os.path, "realpath", side_effect=AssertionError("resolved before checking the alias")):
            self.assertTrue(chat_workspace.referenced_by(self.workspace, paths))

    def test_a_failed_workspace_listing_still_keeps_a_named_dependency(self):
        bpy = SimpleNamespace(utils=SimpleNamespace(blend_paths=lambda **_: [str(self.texture)]))
        with mock.patch.object(os, "scandir", side_effect=PermissionError("cannot list workspace parent")):
            chat_workspace.keep_saved_document(self.state, bpy)
        entry = self.delete([], scans=0)
        self.assertTrue(entry[chat_workspace.KEPT_FOR_DOCUMENT])
        self.assertEqual(conversations.purge(self.state, now=entry["deleted"], keep_days=0), 1)
        self.assertTrue(self.texture.is_file())

    def test_local_resolution_failure_is_cached_and_remote_dependencies_are_skipped(self):
        offline = str(self.root / "automounted" / "texture.exr")
        ordinary = str(self.root / "local-texture.exr")
        blend_paths = mock.Mock(return_value=["//offline/share/map.exr", offline, ordinary])
        bpy = SimpleNamespace(utils=SimpleNamespace(blend_paths=blend_paths), data=SimpleNamespace(filepath=""))
        guard = SimpleNamespace(workspace_keep_alias=os.fspath, workspace_dependency_is_remote=lambda path: path == offline)
        self.addCleanup(chat_workspace_retention.reset_document_protection)
        with mock.patch.dict(sys.modules, bpy=bpy, _bpy=SimpleNamespace(_angelo_guard=guard)), \
                mock.patch.object(os.path, "realpath", side_effect=OSError("volume unavailable")) as resolve:
            self.assertTrue(chat_workspace.document_protection()(self.workspace))
            self.assertTrue(chat_workspace.document_protection()(self.workspace))
            resolve.assert_called_once_with(ordinary)
            blend_paths.return_value = [offline]
            self.assertFalse(chat_workspace.document_protection()(self.workspace))
            resolve.assert_called_once_with(ordinary)

    def test_save_matches_ten_thousand_external_paths_without_resolving_them(self):
        paths = [str(self.root / "textures" / f"texture-{index}.exr") for index in range(10_000)]
        bpy = SimpleNamespace(utils=SimpleNamespace(blend_paths=lambda **_: paths))
        with mock.patch.object(os.path, "realpath", side_effect=AssertionError("looked up a dependency")):
            assert_cost(self, lambda: chat_workspace.keep_saved_document(self.state, bpy), 0.050)
        self.assertFalse(chat_workspace.kept_for_document(self.workspace))

    def test_first_delete_check_after_document_change_resolves_ten_thousand_local_paths(self):
        paths = [str(self.root / "textures" / f"local-{index}.exr") for index in range(10_000)]
        data = SimpleNamespace(filepath=str(self.root / "old.blend"))
        blend_paths = mock.Mock(return_value=[])
        bpy = SimpleNamespace(data=data, utils=SimpleNamespace(blend_paths=blend_paths))
        resolved, bindings = [], []
        realpath = os.path.realpath

        class Guard:
            workspace_keep_alias = staticmethod(os.fspath)

            @property
            def workspace_dependency_is_remote(self):
                bindings.append(True)
                return lambda path: False

        def resolve(path):
            resolved.append(os.fspath(path))
            return realpath(path)

        self.addCleanup(chat_workspace_retention.reset_document_protection)
        revision = 0

        def first_delete_check():
            nonlocal revision
            revision += 1
            data.filepath = str(self.root / f"changed-{revision}.blend")
            resolved.clear()
            bindings.clear()
            return chat_workspace.document_protection(keep_saved=True)(self.workspace)

        with mock.patch.dict(sys.modules, bpy=bpy, _bpy=SimpleNamespace(_angelo_guard=Guard())), \
                mock.patch.object(os.path, "realpath", resolve):
            self.assertFalse(chat_workspace.document_protection()(self.workspace))
            blend_paths.return_value = paths
            budget = 1.0 if os.name == "nt" else 0.50
            self.assertFalse(assert_cost(self, first_delete_check, budget))
            self.assertEqual(resolved, paths + [str(self.workspace)])
            self.assertEqual(len(bindings), 1)
            self.assertFalse(chat_workspace.document_protection(keep_saved=True)(self.workspace))
            self.assertEqual(len(resolved), len(paths) + 1)

    def test_a_saved_document_that_names_nothing_there_lets_the_folder_go_with_its_chat(self):
        """Only what the open document names keeps a folder in place: deleting chats while working on a saved
        project otherwise kept every deleted chat's folder for good and said so each time."""
        entry = self.delete([], document=str(self.state / "project.blend"))
        self.assertNotIn(chat_workspace.KEPT_FOR_DOCUMENT, entry)
        self.assertFalse(self.workspace.exists())
        self.assertTrue((self.entry_folder / "workspaces" / self.chat / self.texture.name).is_file())

    def test_a_failed_dependency_scan_keeps_the_folder(self):
        blend_paths = mock.Mock(side_effect=RuntimeError("scan failed"))
        bpy = SimpleNamespace(data=SimpleNamespace(filepath=""), utils=SimpleNamespace(blend_paths=blend_paths))
        with mock.patch.dict(sys.modules, bpy=bpy):
            entry = conversations_delete.delete(self.ui, self.chat, switch=mock.Mock())
        self.assertTrue(entry[chat_workspace.KEPT_FOR_DOCUMENT])
        self.assertTrue(self.texture.is_file())

    def test_an_unsaved_link_can_release_a_workspace_after_the_document_closes(self):
        entry = self.delete([self.texture])
        self.assertTrue(entry[chat_workspace.LEFT])
        self.assertFalse(chat_workspace.kept_for_document(self.workspace))
        conversations.settle(self.state, {}, keep_workspace=lambda _path: False)
        self.assertFalse(self.workspace.exists())
        self.assertTrue((self.entry_folder / "workspaces" / self.chat / self.texture.name).is_file())

    def test_similarly_spelled_sibling_does_not_keep_an_unreferenced_folder(self):
        sibling = self.workspace.with_name(self.workspace.name + "-other")
        entry = self.delete([sibling / self.texture.name])
        self.assertNotIn(chat_workspace.KEPT_FOR_DOCUMENT, entry)
        self.assertFalse(self.workspace.exists())
        self.assertTrue((self.entry_folder / "workspaces" / self.chat / self.texture.name).is_file())

    def test_settle_leaves_a_referenced_workspace_that_failed_to_move(self):
        replace = conversations.shared_replace.replace

        def busy(source, destination):
            if source == self.workspace:
                raise PermissionError("workspace is busy")
            return replace(source, destination)

        with mock.patch.object(conversations.shared_replace, "replace", side_effect=busy):
            entry = conversations.delete(self.state, self.record, now=1)
        self.assertTrue(entry[chat_workspace.LEFT])
        def referenced(folder):
            return folder == self.workspace

        conversations.settle(self.state, {}, keep_workspace=referenced)
        self.assertEqual(conversations.purge(self.state, now=10**9, keep_workspace=referenced), 0)
        chat_workspace.keep_saved_document(self.state, SimpleNamespace(
            utils=SimpleNamespace(blend_paths=lambda **_: [str(self.texture)])))
        conversations.purge(self.state, now=10**9)
        self.assertFalse(self.entry_folder.exists())
        self.assertTrue(self.texture.is_file())

    def test_failed_entry_commit_puts_the_workspace_and_transcript_back(self):
        write_entry = conversations._write_entry

        def fail_final_write(path, entry):
            if not entry["recovery"]:
                raise OSError("could not commit the Recently Deleted entry")
            return write_entry(path, entry)

        with mock.patch.object(conversations, "_write_entry", side_effect=fail_final_write):
            with self.assertRaisesRegex(OSError, "could not commit"):
                conversations.delete(self.state, self.record)
        self.assertEqual(self.texture.read_bytes(), b"linked texture")
        self.assertTrue((self.state / "sessions" / (self.chat + ".json")).is_file())
        self.assertFalse(self.entry_folder.exists())


if __name__ == "__main__":
    unittest.main()
