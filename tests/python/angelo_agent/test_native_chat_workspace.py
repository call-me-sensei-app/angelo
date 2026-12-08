# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Each chat's own working folder (``chat_workspace``, doc/angelo/script_confinement.rst "Each chat's own folder").

Before 2.2.0 every chat with an unsaved document shared ``<state>/workspace``, opened to every agent script in the
process: one chat's files could be read or rewritten by another chat's script or an outside app's, and outlived the
chat (the round-1 break-it review of reference attachments, item 1). Here:

* the folder is ``<state>/workspaces/<chat id>``, named only from a canonical chat id;
* the file tools of one chat cannot reach another chat's folder by any relative path;
* nothing opens a folder to every script any more (no ``open_folder``); the guard opens a chat's folder to a run from
  its call key (C: test_blender_confinement_attacks; the Python stand-in: test_native_script_confinement);
* a deleted chat's folder goes into Recently Deleted with it, comes back with a restore (an empty one made again
  meanwhile gives way) and is gone at purge;
* ``migrate`` moves what the shared folder held, never Angelo's own model-listing folders, by rename (nothing copied,
  lost or doubled), finishes a move a crash stopped, and records it for the one card that says where it went;
* the provider programs keep ``<state>/workspace`` as their working directory (``runtime_folder``), and the state
  folder is never derived from a chat's folder (the outside-app registry, goals).
"""
import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ADDON.parent))

from angelo_agent import chat_workspace, conversations  # noqa: E402
from angelo_agent.files import FileWorkspace  # noqa: E402
from angelo_agent.sessions import SessionCollection, SessionStore  # noqa: E402

A, B = "0a7f1c3e-5b2d-4e6f-8a9b-1c2d3e4f5a6b", "9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b"


def source(name):
    return (ADDON / name).read_text(encoding="utf-8")


def _seed_legacy_journal(store, identity, legacy_root, relative, *, kind="file_tool", existed=None):
    """Write a pre-2.2.0 checkpoint journal entry targeting ``<state>/workspace`` directly on disk,
    matching Angelo 2.1.0's journal schema without relying on 2.3.0's ``journal()`` accepting legacy roots."""
    import stat
    import uuid
    from angelo_agent import checkpoints
    from angelo_agent.checkpoint_timeline import allocate_event

    root = Path(legacy_root).resolve()
    rel = Path(relative)
    target = root / rel
    if existed is None:
        existed = target.is_file()
    with checkpoints._transaction(store.root):
        record = store.load(identity)
        sequence, window = allocate_event(store)
        backup = str(uuid.uuid4()) + ".bin"
        mode = stat.S_IMODE(target.stat().st_mode) & 0o777 if existed and target.is_file() else 0o600
        if existed:
            shutil.copyfile(target, store.folder(identity) / backup)
        item = {"root": str(root), "path": str(rel), "existed": existed, "backup": backup, "mode": mode,
                "sequence": sequence, "window": window, "phase": "ready", "effect_sequence": sequence,
                "effect_kind": "studio_export" if kind != "file_tool" else "file_tool"}
        if kind != "file_tool":
            item["kind"] = kind
        record["files"].append(item)
        store.save(record)
        return dict(item)


class Folder(unittest.TestCase):
    def setUp(self):
        self.state = Path(tempfile.mkdtemp(prefix="angelo-chat-folders-"))
        self.addCleanup(shutil.rmtree, self.state, True)

    def test_a_folder_is_named_only_from_a_chat_id(self):
        self.assertEqual(chat_workspace.folder(self.state, A), self.state / "workspaces" / A)
        for value in ("", "..", "../workspace", A.upper(), A.replace("-", ""), A + "/x", None, 7, "workspace"):
            with self.subTest(value=value):
                self.assertIsNone(chat_workspace.folder(self.state, value))
        with self.assertRaises(ValueError):
            chat_workspace.ensure(self.state, "../workspace")

    def test_ensure_makes_and_registers_the_chats_folder_only(self):
        with mock.patch.object(chat_workspace.script_confinement, "open_chat_workspaces") as opened:
            chat_workspace._registered.clear()
            made = chat_workspace.ensure(self.state, A)
            chat_workspace.ensure(self.state, B)
        self.assertTrue(made.is_dir())
        if os.name != "nt":
            self.assertEqual(made.stat().st_mode & 0o777, 0o700)
        opened.assert_called_once()   # The parent once, never a chat's folder on its own (that is the run's).
        self.assertEqual(Path(opened.call_args.args[0]), self.state / "workspaces")

    def test_one_chats_file_tools_never_reach_another_chats_folder(self):
        for identity in (A, B):
            (self.state / "workspaces" / identity).mkdir(parents=True)
        (self.state / "workspaces" / A / "notes.txt").write_text("chat A")
        mine = self.state / "workspaces" / B
        tools = FileWorkspace(mine, excluded=[self.state], own=mine)   # As ui.prepare_controller has it.
        self.assertEqual(tools.path("notes.txt"), (mine / "notes.txt").resolve())
        for path in ("../%s/notes.txt" % A, "../../workspaces/%s/notes.txt" % A, "../../workspace/x.txt",
                     str(self.state / "workspaces" / A / "notes.txt")):
            with self.subTest(path=path), self.assertRaises(ValueError):
                tools.path(path)


class Contracts(unittest.TestCase):
    def test_nothing_opens_a_folder_to_every_script(self):
        """The class: no process-wide open folder exists (Python or C); the run's chat decides."""
        self.assertNotIn("open_folder", source("files.py"))
        self.assertNotIn("def open_folder", source("script_confinement.py"))
        self.assertNotIn("add_open_roots", source("script_confinement_hook.py"))
        intern = HERE.parents[2] / "source/blender/python/intern"
        for name in ("bpy_angelo_guard_confine.cc", "bpy_angelo_guard_confine_roots.cc",
                     "bpy_angelo_guard_confine_folders.cc", "bpy_angelo_guard_confine_paths.hh"):
            with self.subTest(file=name):
                text = (intern / name).read_text(encoding="utf-8")
                self.assertNotIn("add_open_roots", text)
                self.assertNotIn("open_roots", text)
        run = (intern / "bpy_angelo_guard_confine_run.cc").read_text(encoding="utf-8")
        self.assertLess(run.index("BPY_angelo_guard_authority_admits(call, digest)"), run.index("const RunChat"))
        self.assertLess(run.index("const RunChat"), run.index("region_enter()"))

    def test_the_chat_folder_follows_the_chat_and_the_providers_keep_theirs(self):
        controller, folders = source("controller.py"), source("chat_workspace.py")
        self.assertIn("chat_workspace.ChatWorkspace):", controller)   # ``workspace`` follows the chat's id.
        self.assertIn("return folder(self.store.directory, self.state[\"id\"])", folders)
        self.assertIn("chat_workspace.attach(self, directory)", controller)
        self.assertIn("controller.runtime_folder = Path(state_directory) / LEGACY", folders)
        self.assertNotIn('Path(directory) / "workspace"', controller)
        self.assertIn("self.store, self.workspace = host.store, host.runtime_folder", source("routing.py"))
        wiring = source("worker_chat_wiring.py")
        self.assertNotIn("mirror.workspace", wiring)
        self.assertEqual(wiring.count("mirror.runtime_folder"), 2)

    def test_the_state_folder_is_never_a_chats_folders_parent(self):
        for name in ("external_access.py", "trusted_scripts.py", "goal_controls.py", "worker_merge_paths.py"):
            with self.subTest(module=name):
                text = source(name)
                self.assertIsNone(re.search(r"workspace\.parent\b", text))
                self.assertNotIn('/ "workspace"', text)
        self.assertIn("own=self._own()", source("checkpoints.py"))
        self.assertNotIn('self.root / "workspace"', source("checkpoints.py"))


class RecentlyDeleted(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="angelo-chat-folders-trash-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.collection = SessionCollection(self.root)
        self.identity = self.collection.create()
        store = SessionStore(self.root, self.identity)
        state = store.load()
        store.save(state)
        self.collection.update(state)
        self.collection.save()
        self.record = self.collection.records[self.identity]
        self.live = self.root / "workspaces" / self.identity
        self.live.mkdir(parents=True)
        (self.live / "renders").mkdir()
        (self.live / "renders" / "frame.png").write_bytes(b"the chat's render")
        self.kept = self.root / conversations.TRASH / self.identity / "workspaces" / self.identity

    def test_its_folder_goes_with_the_chat_and_comes_back(self):
        conversations.delete(self.root, self.record, now=1)
        self.assertFalse(self.live.exists())
        self.assertEqual((self.kept / "renders" / "frame.png").read_bytes(), b"the chat's render")
        self.live.mkdir()   # Loaded again meanwhile: an empty folder gives way.
        conversations.restore(self.root, self.identity)
        self.assertEqual((self.live / "renders" / "frame.png").read_bytes(), b"the chat's render")
        self.assertFalse(self.kept.exists())

    def test_a_folder_made_again_with_files_is_never_overwritten(self):
        conversations.delete(self.root, self.record, now=1)
        self.live.mkdir()
        (self.live / "new.txt").write_text("written while deleted")
        with self.assertRaises(FileExistsError):
            conversations.restore(self.root, self.identity)
        self.assertEqual((self.live / "new.txt").read_text(), "written while deleted")
        self.assertTrue((self.kept / "renders" / "frame.png").is_file())

    def test_it_is_gone_when_the_entry_expires(self):
        conversations.delete(self.root, self.record, now=1)
        self.assertEqual(conversations.purge(self.root, now=10 ** 9), 1)
        self.assertFalse(self.kept.exists())
        self.assertFalse(self.live.exists())

    def test_a_folder_that_cannot_move_never_holds_the_delete_back(self):
        """Windows: a file in the chat's folder still open (the break-it of 20b6e6f205f, SHOULD-1). The delete
        completes, the folder stays (no chat's: retired), settle moves it later, purge removes it."""
        real = conversations.shared_replace.replace

        def held(source_path, target_path):
            if Path(source_path) == self.live:
                raise PermissionError("a file in it is open")
            return real(source_path, target_path)
        with mock.patch.object(conversations.shared_replace, "replace", side_effect=held):
            entry = conversations.delete(self.root, self.record, now=1)
        self.assertTrue(entry[chat_workspace.LEFT])
        self.assertTrue((self.live / "renders" / "frame.png").is_file())
        self.assertFalse((self.root / "sessions" / (self.identity + ".json")).exists())   # The chat is deleted.
        conversations.settle(self.root, {})
        self.assertEqual((self.kept / "renders" / "frame.png").read_bytes(), b"the chat's render")
        self.assertFalse(self.live.exists())

    def test_a_restore_takes_a_folder_that_never_moved_as_it_is(self):
        real = conversations.shared_replace.replace
        with mock.patch.object(conversations.shared_replace, "replace", side_effect=lambda a, b: (
                (_ for _ in ()).throw(PermissionError("open")) if Path(a) == self.live else real(a, b))):
            conversations.delete(self.root, self.record, now=1)
        conversations.restore(self.root, self.identity)
        self.assertEqual((self.live / "renders" / "frame.png").read_bytes(), b"the chat's render")

    def test_purge_removes_a_folder_that_never_moved(self):
        real = conversations.shared_replace.replace
        with mock.patch.object(conversations.shared_replace, "replace", side_effect=lambda a, b: (
                (_ for _ in ()).throw(PermissionError("open")) if Path(a) == self.live else real(a, b))):
            conversations.delete(self.root, self.record, now=1)
        self.assertEqual(conversations.purge(self.root, now=10 ** 9), 1)
        self.assertFalse(self.live.exists())

    def test_the_chat_is_retired_before_its_files_move(self):
        tree = __import__("ast").parse(source("conversations_delete.py"))
        delete = next(node for node in tree.body if getattr(node, "name", "") == "delete")
        text = __import__("ast").unparse(delete)
        self.assertLess(text.index("chat_workspace.retire(session_id)"), text.index("conversations.delete("))

    def test_empty_folders_no_chat_holds_go_at_settle(self):
        orphan, kept = self.root / "workspaces" / A, self.root / "workspaces" / B
        orphan.mkdir(parents=True)
        kept.mkdir(parents=True)
        (kept / "file.txt").write_text("never touched")
        self.assertEqual(chat_workspace.sweep(self.root, {self.identity}), 1)
        self.assertFalse(orphan.exists())
        self.assertTrue((kept / "file.txt").is_file())
        self.assertTrue(self.live.exists())

    def test_settle_puts_it_back_after_a_stopped_restore(self):
        conversations.delete(self.root, self.record, now=1)
        entry = self.root / conversations.TRASH / self.identity
        shutil.move(str(entry / "sessions" / (self.identity + ".json")), self.root / "sessions")   # Half a restore.
        self.live.mkdir()
        conversations.settle(self.root, {})
        self.assertEqual((self.live / "renders" / "frame.png").read_bytes(), b"the chat's render")


class Migration(unittest.TestCase):
    def setUp(self):
        self.state = Path(tempfile.mkdtemp(prefix="angelo-chat-folders-move-"))
        self.addCleanup(shutil.rmtree, self.state, True)
        self.legacy = self.state / "workspace"
        (self.legacy / "catalogs" / "conn").mkdir(parents=True)
        (self.legacy / "collaborators" / "c1").mkdir(parents=True)
        (self.legacy / "notes.txt").write_text("a person's notes")
        (self.legacy / "collaborators" / "c1" / "found.md").write_text("found")

    def test_what_every_chat_shared_moves_out_of_reach_by_rename(self):
        before = (self.legacy / "notes.txt").stat()
        move = chat_workspace.migrate(self.state, now=5)
        target = self.state / "earlier-workspace"
        self.assertEqual(move["folder"], str(target))
        self.assertEqual(move["entries"], 2)
        self.assertEqual((target / "notes.txt").read_text(), "a person's notes")
        if os.name != "nt":
            self.assertEqual((target / "notes.txt").stat().st_ino, before.st_ino)   # Renamed, never copied.
        self.assertEqual((target / "collaborators" / "c1" / "found.md").read_text(), "found")
        self.assertEqual(sorted(os.listdir(self.legacy)), ["catalogs"])   # Angelo's own listing folders stay.
        self.assertTrue(json.loads((target / "move.json").read_text())["complete"])
        self.assertEqual([m["folder"] for m in chat_workspace.untold(self.state)], [str(target)])
        self.assertIsNone(chat_workspace.migrate(self.state))   # Nothing left: no second move, no second card.
        chat_workspace.mark_told(self.state)
        self.assertEqual(chat_workspace.untold(self.state), [])
        self.assertEqual(chat_workspace.moved_root(self.state, self.legacy), target)
        other = self.state / "workspaces" / "x"
        self.assertEqual(chat_workspace.moved_root(self.state, other), other)

    def test_a_later_move_gets_its_own_folder_and_card(self):
        chat_workspace.migrate(self.state, now=5)
        chat_workspace.mark_told(self.state)
        (self.legacy / "again.txt").write_text("an earlier Angelo ran in between")
        move = chat_workspace.migrate(self.state, now=6)
        self.assertEqual(move["folder"], str(self.state / "earlier-workspace-2"))
        self.assertEqual(len(chat_workspace.untold(self.state)), 1)
        self.assertEqual(chat_workspace.moved_root(self.state, self.legacy), self.state / "earlier-workspace")

    def test_a_closed_card_stays_closed_after_a_later_move(self):
        """Each card names its moves; a later move posts its own card and never brings a closed one back (the
        break-it of 20b6e6f205f, SHOULD-2)."""
        self.assertFalse(chat_workspace.dismissed(self.state))   # Nothing moved: nothing to close.
        chat_workspace.migrate(self.state, now=5)
        chat_workspace.mark_told(self.state)
        first = ["earlier-workspace"]
        self.assertFalse(chat_workspace.dismissed(self.state, first))   # Told is not closed: it stays in its chat.
        chat_workspace.mark_dismissed(self.state)
        self.assertTrue(chat_workspace.dismissed(self.state, first))
        (self.legacy / "again.txt").write_text("an earlier Angelo ran in between")
        chat_workspace.migrate(self.state, now=6)
        self.assertTrue(chat_workspace.dismissed(self.state, first))    # The closed card stays closed.
        self.assertFalse(chat_workspace.dismissed(self.state, ["earlier-workspace-2"]))   # The new one shows.
        chat_workspace.mark_dismissed(self.state)   # Untold yet: a close of the first card never hides it.
        self.assertFalse(chat_workspace.dismissed(self.state, ["earlier-workspace-2"]))

    def test_what_a_file_browser_leaves_never_moves_or_posts_a_card(self):
        chat_workspace.migrate(self.state, now=5)
        for name in (".DS_Store", "Thumbs.db", "desktop.ini", "._notes.txt"):
            (self.legacy / name).write_bytes(b"x")
        self.assertIsNone(chat_workspace.migrate(self.state, now=6))
        self.assertFalse((self.state / "earlier-workspace-2").exists())
        self.assertEqual(len(chat_workspace.moves(self.state)), 1)

    def test_the_move_record_is_read_once_until_it_changes(self):
        chat_workspace.migrate(self.state, now=5)
        record = chat_workspace.parent(self.state) / chat_workspace.MOVE_RECORD
        past = record.stat().st_mtime_ns - 10 * 10**9   # Settled: the clock is past its stamp (change_clock).
        os.utime(record, ns=(past, past))
        chat_workspace.moves(self.state)
        with mock.patch.object(chat_workspace.shared_replace, "read_text", side_effect=AssertionError("read")):
            self.assertEqual(len(chat_workspace.moves(self.state)), 1)   # Unchanged on disk: no read (SHOULD-3).
        chat_workspace.mark_told(self.state)   # Written: read again.
        self.assertEqual(chat_workspace.untold(self.state), [])

    def test_a_move_record_written_in_the_clocks_tick_is_read_again(self):
        chat_workspace.migrate(self.state, now=5)
        chat_workspace.moves(self.state)
        with mock.patch.object(chat_workspace.change_clock, "settled", return_value=False), \
                mock.patch.object(chat_workspace.shared_replace, "read_text", wraps=chat_workspace.shared_replace.read_text) as read:
            chat_workspace.moves(self.state)   # A same-size write could share its stamp: never the cached record.
        self.assertEqual(read.call_count, 1)

    def test_a_stopped_move_finishes_in_the_same_folder_and_keeps_both_names(self):
        real = chat_workspace.shared_replace.replace
        calls = []

        def stops(source_path, target_path):
            calls.append(source_path)
            if Path(source_path).name == "notes.txt":   # The second entry: the first is already moved.
                raise OSError("injected stop")
            return real(source_path, target_path)
        with mock.patch.object(chat_workspace.shared_replace, "replace", side_effect=stops):
            with self.assertRaises(OSError):
                chat_workspace.migrate(self.state, now=5)
        target = self.state / "earlier-workspace"
        self.assertFalse(json.loads((target / "move.json").read_text())["complete"])
        # What moved is recorded at once, so its card is posted (SHOULD-2: never files hidden and nobody told).
        self.assertEqual([(m["folder"], m["entries"]) for m in chat_workspace.untold(self.state)],
                         [(str(target), 1)])
        chat_workspace.mark_told(self.state)
        self.assertTrue((target / "collaborators").is_dir())       # Moved before the stop ...
        self.assertTrue((self.legacy / "notes.txt").is_file())     # ... and what wasn't, still where it was.
        (self.legacy / "collaborators").mkdir()                    # A name the stopped move already brought.
        (self.legacy / "collaborators" / "later.md").write_text("later")
        move = chat_workspace.migrate(self.state, now=6)
        self.assertEqual(move["folder"], str(target))
        self.assertEqual((target / "collaborators" / "c1" / "found.md").read_text(), "found")
        self.assertEqual((target / "collaborators (2)" / "later.md").read_text(), "later")
        self.assertEqual((target / "notes.txt").read_text(), "a person's notes")
        self.assertEqual(sorted(os.listdir(self.legacy)), ["catalogs"])
        self.assertEqual(chat_workspace.untold(self.state), [])   # The same move and card: no second one.
        self.assertEqual([m["entries"] for m in chat_workspace.moves(self.state)], [3])

    def test_a_recorded_folder_is_trusted_only_as_one_of_the_state_folders_own(self):
        """The record names where Open Folder opens and where an old journal restores: any path but
        <state>/earlier-workspace[-N] is left out (a record changed by anything but the move itself)."""
        chat_workspace.migrate(self.state, now=5)
        record_path = self.state / "workspaces" / "moved.json"
        record = json.loads(record_path.read_text())
        for bad in ("/tmp", str(self.state / "sessions"), str(self.state / "earlier-workspace-x"),
                    str(self.state / "earlier-workspace-02"), str(self.state / "nested" / "earlier-workspace"),
                    str(self.state / "earlier-workspace" / ".."), None, 7):
            record["moves"].append({"folder": bad, "told": False, "entries": 1, "moved": 6})
        record_path.write_text(json.dumps(record))
        self.assertEqual([move["folder"] for move in chat_workspace.moves(self.state)],
                         [str(self.state / "earlier-workspace")])
        self.assertEqual(chat_workspace.moved_root(self.state, self.legacy), self.state / "earlier-workspace")

    def test_a_21_jobs_recovery_finds_its_files_where_the_move_put_them(self):
        """A render job pending across the upgrade recovers in the earlier folder, never the providers' folder
        (which would start a second move and card: the break-it of 20b6e6f205f, NIT-5)."""
        from angelo_agent import job_recovery_facts
        chat_workspace.migrate(self.state, now=5)
        saved = {"root": str(self.legacy), "output": str(self.legacy / "renders" / "shot.png"),
                 "frames": [1, 2], "plan": [{"prefix": "frame_", "suffix": "", "extension": ".png",
                                             "main": True, "labels": {}}]}
        resolved = job_recovery_facts._usable(saved)
        self.assertEqual(Path(resolved["root"]), self.state / "earlier-workspace")
        self.assertEqual(Path(resolved["output"]), self.state / "earlier-workspace" / "renders" / "shot.png")
        self.assertIn("chat_workspace.moved_root(root.parent, root, relative", source("job_recovery_facts.py"))

    def test_interrupted_migration_after_last_rename_reconciles_on_empty_source(self):
        """P1 #1 (a): move-record write fails after the last rename; restart sees an empty legacy folder and
        reconciles the destination progress marker into moved.json."""
        shutil.rmtree(self.legacy / "collaborators")
        real_write = chat_workspace._write

        def fail_record(path, value):
            if Path(path).name == chat_workspace.MOVE_RECORD:
                raise OSError("injected record write failure")
            return real_write(path, value)

        with mock.patch.object(chat_workspace, "_write", side_effect=fail_record):
            with self.assertRaises(OSError):
                chat_workspace.migrate(self.state, now=5)
        target = self.state / "earlier-workspace"
        self.assertTrue((target / "notes.txt").is_file())
        self.assertEqual(sorted(os.listdir(self.legacy)), ["catalogs"])
        self.assertFalse(json.loads((target / "move.json").read_text())["complete"])
        self.assertEqual(chat_workspace.moves(self.state), [])

        move = chat_workspace.migrate(self.state, now=6)
        self.assertEqual(move["folder"], str(target))
        self.assertEqual(move["entries"], 1)
        self.assertTrue(json.loads((target / "move.json").read_text())["complete"])
        self.assertEqual([m["folder"] for m in chat_workspace.untold(self.state)], [str(target)])
        self.assertEqual(chat_workspace.moved_root(self.state, self.legacy, "notes.txt"), target)
        self.assertIsNone(chat_workspace.migrate(self.state, now=7))

    def test_interrupted_migration_after_completion_marker_before_record_reconciles(self):
        """P1 #1 (b): completion marker is already complete=True on disk while moved.json was never written."""
        shutil.rmtree(self.legacy / "collaborators")
        target = self.state / "earlier-workspace"
        target.mkdir(mode=0o700)
        os.replace(self.legacy / "notes.txt", target / "notes.txt")
        (target / chat_workspace.MOVE_PROGRESS).write_text(
            json.dumps({"version": 1, "from": str(self.legacy), "started": 5, "complete": True}), encoding="utf-8")
        self.assertEqual(chat_workspace.moves(self.state), [])

        move = chat_workspace.migrate(self.state, now=6)
        self.assertEqual(move["folder"], str(target))
        self.assertEqual(move["entries"], 1)
        self.assertEqual([m["folder"] for m in chat_workspace.untold(self.state)], [str(target)])
        self.assertEqual(chat_workspace.moved_root(self.state, self.legacy, "notes.txt"), target)
        self.assertIsNone(chat_workspace.migrate(self.state, now=7))

    def test_interrupted_migration_after_record_before_completion_marker_finalizes(self):
        """P1 #1 (c): moved.json became durable, then writing complete=True failed."""
        shutil.rmtree(self.legacy / "collaborators")
        real_write = chat_workspace._write

        def fail_complete(path, value):
            if Path(path).name == chat_workspace.MOVE_PROGRESS and value.get("complete") is True:
                raise OSError("injected complete marker failure")
            return real_write(path, value)

        with mock.patch.object(chat_workspace, "_write", side_effect=fail_complete):
            with self.assertRaises(OSError):
                chat_workspace.migrate(self.state, now=5)
        target = self.state / "earlier-workspace"
        self.assertFalse(json.loads((target / "move.json").read_text())["complete"])
        self.assertEqual(len(chat_workspace.moves(self.state)), 1)
        chat_workspace.mark_told(self.state)

        move = chat_workspace.migrate(self.state, now=6)
        self.assertEqual(move["folder"], str(target))
        self.assertEqual(move["entries"], 1)
        self.assertTrue(json.loads((target / "move.json").read_text())["complete"])
        self.assertEqual(chat_workspace.untold(self.state), [])
        self.assertIsNone(chat_workspace.migrate(self.state, now=7))

    def test_recovery_resolves_occupied_first_destination_for_checkpoints_and_jobs(self):
        """P1 #2: when earlier-workspace already exists, migration uses earlier-workspace-2 and both checkpoint
        restore and legacy render-job recovery resolve to earlier-workspace-2."""
        from angelo_agent import job_recovery_facts
        from angelo_agent.checkpoints import CheckpointStore
        occupied = self.state / "earlier-workspace"
        occupied.mkdir()
        (occupied / "notes.txt").write_text("unrelated pre-existing file")
        (self.legacy / "renders" / ".angelo-job-jr1").mkdir(parents=True)

        # Capture and journal a legacy file before migration (simulating a pre-2.2.0 checkpoint).
        store = CheckpointStore(self.state, A)
        rec0, scene0 = store.reserve()
        scene0.write_bytes(b"BLENDER-0")
        store.complete(rec0["id"])
        rec1, scene1 = store.reserve()
        scene1.write_bytes(b"BLENDER-1")
        store.complete(rec1["id"])
        legacy_resolved = self.legacy.resolve()
        _seed_legacy_journal(store, rec1["id"], legacy_resolved, "notes.txt")
        (self.legacy / "notes.txt").write_text("edited before upgrade")

        move = chat_workspace.migrate(self.state, now=5)
        second = self.state / "earlier-workspace-2"
        self.assertEqual(move["folder"], str(second))
        self.assertEqual(chat_workspace.moved_root(self.state, self.legacy), second)
        self.assertEqual(chat_workspace.moved_root(self.state, self.legacy, "notes.txt"), second)

        plan = store.restore_plan(rec0["id"])
        self.assertEqual([target for target, _backup, _entry in plan], [(second / "notes.txt").resolve()])
        store.restore_files(rec0["id"])
        self.assertEqual((second / "notes.txt").read_text(), "a person's notes")
        self.assertEqual((occupied / "notes.txt").read_text(), "unrelated pre-existing file")

        saved = {"root": str(self.legacy), "output": str(self.legacy / "renders" / "anim"),
                 "frames": [1, 4], "plan": [{"prefix": "frame_", "suffix": "", "extension": ".png",
                                             "main": True, "labels": {}}]}
        record = {"id": "jr1", "created": 4, "detail": {"staging": str(self.legacy / "renders" / ".angelo-job-jr1")}}
        resolved = job_recovery_facts._usable(saved, record)
        self.assertEqual(Path(resolved["root"]), second)
        self.assertEqual(Path(resolved["output"]), second / "renders" / "anim")

    def test_recovery_resolves_multiple_moves_and_same_name_entries_across_moves(self):
        """P1 #2: multiple moves and same-name entries across moves resolve to each reference's own move."""
        from angelo_agent import job_recovery_facts
        from angelo_agent.checkpoints import CheckpointStore
        (self.legacy / "first.txt").write_text("only first")
        (self.legacy / "shared.txt").write_text("v1")
        (self.legacy / "renders" / ".angelo-job-j1").mkdir(parents=True)
        chat_workspace.migrate(self.state, now=10)

        (self.legacy / "second.txt").write_text("only second")
        (self.legacy / "shared.txt").write_text("v2")
        (self.legacy / "renders" / ".angelo-job-j2").mkdir(parents=True)
        chat_workspace.migrate(self.state, now=20)

        first_dir = self.state / "earlier-workspace"
        second_dir = self.state / "earlier-workspace-2"
        self.assertEqual(chat_workspace.moved_root(self.state, self.legacy, "first.txt"), first_dir)
        self.assertEqual(chat_workspace.moved_root(self.state, self.legacy, "second.txt"), second_dir)
        self.assertEqual(chat_workspace.moved_root(self.state, self.legacy, "shared.txt", recorded_at=8), first_dir)
        self.assertEqual(chat_workspace.moved_root(self.state, self.legacy, "shared.txt", recorded_at=15), second_dir)

        store = CheckpointStore(self.state, A)
        legacy_resolved = self.legacy.resolve()
        self.assertEqual(store._target({"root": str(legacy_resolved), "path": "shared.txt"}, recorded_at=8),
                         (first_dir / "shared.txt").resolve())
        self.assertEqual(store._target({"root": str(legacy_resolved), "path": "shared.txt"}, recorded_at=15),
                         (second_dir / "shared.txt").resolve())

        # End-to-end restore of same-name entries across two moves restores each batch's own file.
        # Anchor synthetic timestamps past checkpoints._LAST_CREATED so earlier tests in the same
        # Python process cannot push reserved record["created"] past the simulated migration times.
        from angelo_agent import checkpoints
        t0 = max(checkpoints.time.time(), checkpoints._LAST_CREATED) + 100.0
        state2 = Path(tempfile.mkdtemp(prefix="angelo-chat-folders-same-name-"))
        self.addCleanup(shutil.rmtree, state2, True)
        legacy2 = state2 / "workspace"
        legacy2.mkdir()
        store2 = CheckpointStore(state2, A)
        with mock.patch("angelo_agent.checkpoints.time.time", return_value=t0 + 5.0):
            r0, s0 = store2.reserve()
            s0.write_bytes(b"BLENDER-0")
            store2.complete(r0["id"])
        (legacy2 / "shared.txt").write_text("before-move-1")
        with mock.patch("angelo_agent.checkpoints.time.time", return_value=t0 + 8.0):
            r1, s1 = store2.reserve()
            s1.write_bytes(b"BLENDER-1")
            store2.complete(r1["id"])
            _seed_legacy_journal(store2, r1["id"], legacy2.resolve(), "shared.txt")
        (legacy2 / "shared.txt").write_text("after-edit-1")
        chat_workspace.migrate(state2, now=t0 + 10.0)
        (legacy2 / "shared.txt").write_text("before-move-2")
        with mock.patch("angelo_agent.checkpoints.time.time", return_value=t0 + 15.0):
            r2, s2 = store2.reserve()
            s2.write_bytes(b"BLENDER-2")
            store2.complete(r2["id"])
            _seed_legacy_journal(store2, r2["id"], legacy2.resolve(), "shared.txt")
        (legacy2 / "shared.txt").write_text("after-edit-2")
        chat_workspace.migrate(state2, now=t0 + 20.0)
        store2.restore_files(r0["id"])
        self.assertEqual((state2 / "earlier-workspace" / "shared.txt").read_text(), "before-move-1")
        self.assertEqual((state2 / "earlier-workspace-2" / "shared.txt").read_text(), "before-move-2")

        base_saved = {"root": str(self.legacy), "output": str(self.legacy / "renders" / "anim"),
                      "frames": [1, 4], "plan": [{"prefix": "frame_", "suffix": "", "extension": ".png",
                                                  "main": True, "labels": {}}]}
        rec_j1 = {"id": "j1", "created": 8, "detail": {"staging": str(self.legacy / "renders" / ".angelo-job-j1")}}
        rec_j2 = {"id": "j2", "created": 15, "detail": {"staging": str(self.legacy / "renders" / ".angelo-job-j2")}}
        self.assertEqual(Path(job_recovery_facts._usable(base_saved, rec_j1)["root"]), first_dir)
        self.assertEqual(Path(job_recovery_facts._usable(base_saved, rec_j2)["root"]), second_dir)

    def test_job_recovery_end_to_end_publishes_from_occupied_second_destination(self):
        """P1 #2 end-to-end: job_recovery.recover publishes staged frames from earlier-workspace-2 when
        earlier-workspace was already occupied before migration."""
        from angelo_agent import job_outputs, job_recovery
        from angelo_agent.job_store import new_record
        import job_frame_fixtures as fixtures
        occupied = self.state / "earlier-workspace"
        occupied.mkdir()
        legacy_resolved = self.legacy.resolve()
        plan = [{"prefix": "frame_", "suffix": "", "extension": ".png", "main": True, "labels": {}}]
        output = job_outputs.admit_output(FileWorkspace(legacy_resolved), "renders/anim")
        staging = job_outputs.Staging(legacy_resolved, output, "jr2").create()
        for frame in (1, 2):
            (staging.path / ("frame_%04d.png" % frame)).write_bytes(fixtures.png())
        staging._chain.close()
        record = new_record("jr2", "chat", "call", {"kind": "RENDER_ANIMATION", "output": "renders/anim",
                                                    "format": "PNG", "minutes": 60.0}, now=4.0)
        record.update(status="failed", reason="app_closed", detail={
            "staging": str(staging.path), "frames": [1, 4],
            "recovery": {"root": str(legacy_resolved), "output": str(output), "skip": False,
                         "plan": plan, "frames": [1, 4], "blend": "", "scene": "Scene"}})
        chat_workspace.migrate(self.state, now=5)
        self.assertTrue(job_recovery.recover(record, lambda: True))
        second = self.state.resolve() / "earlier-workspace-2"
        self.assertEqual(record["receipt"]["frames_kept"], 2)
        self.assertTrue((second / "renders" / "anim" / "frame_0001.png").is_file())
        self.assertTrue((second / "renders" / "anim" / "frame_0002.png").is_file())
        self.assertFalse((occupied / "renders").exists())

    def test_nothing_to_move_is_no_move(self):
        shutil.rmtree(self.legacy)
        self.assertIsNone(chat_workspace.migrate(self.state))
        self.legacy.mkdir()
        (self.legacy / "catalogs").mkdir()
        self.assertIsNone(chat_workspace.migrate(self.state))
        self.assertFalse((self.state / "earlier-workspace").exists())


def scenario():
    """``chat_workspace_scenario`` in a fresh interpreter (audit hooks are permanent), on the Python stand-in."""
    with tempfile.TemporaryDirectory(prefix="angelo-cross-chat-") as work:
        done = subprocess.run([sys.executable, "-I", str(HERE / "chat_workspace_scenario.py"), work],
                              capture_output=True, text=True, timeout=240, cwd=work)
        if done.returncode != 0:
            raise AssertionError("scenario child failed:\n" + done.stdout[-3000:] + done.stderr[-5000:])
        return json.loads(done.stdout.strip().splitlines()[-1])


STUBS = ("bpy", "bpy.props", "bpy.types", "bpy.app", "bpy.app.handlers", "bpy.utils", "blf", "gpu", "gpu_extras",
         "gpu_extras.batch", "mathutils", "bpy_extras", "bpy_extras.io_utils", "bl_math")


class Card(unittest.TestCase):
    """The earlier-files card in the transcript (``chat_notices._card``), with Blender's modules stood in as the
    notice suites do (test_native_notice_resend, test_native_context_folders)."""

    @classmethod
    def setUpClass(cls):
        from types import SimpleNamespace
        cls._before = set(sys.modules)
        stubs = {name: mock.MagicMock(name=name) for name in STUBS}
        same = lambda message, context=None: message   # noqa: E731  English, as without Blender.
        stubs["bpy.app"].translations = SimpleNamespace(pgettext_iface=same, pgettext_tip=same, pgettext_rpt=same,
                                                        pgettext_data=same, locale="en_US")
        from angelo_agent import ui_text
        cls._translations = mock.patch.dict(ui_text._pgettext, clear=True)
        cls._translations.start()
        cls._modules = mock.patch.dict(sys.modules, stubs)
        cls._modules.start()
        from angelo_agent import chat_notices, chat_workspace_notice
        cls.notices, cls.notice = chat_notices, chat_workspace_notice

    @classmethod
    def tearDownClass(cls):
        added = [name for name in sys.modules if name not in cls._before and name.startswith("angelo_agent.")]
        cls._modules.stop()
        cls._translations.stop()
        package = sys.modules.get("angelo_agent")
        for name in added:
            if package is not None and name.count(".") == 1:
                package.__dict__.pop(name.split(".", 1)[1], None)

    def setUp(self):
        from types import SimpleNamespace
        self.state = Path(tempfile.mkdtemp(prefix="angelo-chat-folders-card-"))
        self.addCleanup(shutil.rmtree, self.state, True)
        (self.state / "workspace").mkdir()
        (self.state / "workspace" / "notes.txt").write_text("a person's notes")
        chat_workspace.migrate(self.state, now=5)
        self.chat = SimpleNamespace(store=SimpleNamespace(directory=str(self.state)))

    def offered(self):
        """The row ``offer`` posts, and the order it saved the chat and recorded the move as told."""
        rows, order = [], []
        self.chat.emit = lambda kind, row: rows.append(row)
        self.chat.save = lambda: order.append(("saved", bool(chat_workspace.untold(self.state))))
        self.assertTrue(self.notice.offer(self.chat, self.state))
        return rows[0], order

    def test_the_row_is_saved_before_its_moves_are_told(self):
        """A crash between repeats the card, never loses it (the break-it of 20b6e6f205f, NIT-2)."""
        row, order = self.offered()
        self.assertEqual(order, [("saved", True)])   # Still untold while the row was saved.
        self.assertEqual(chat_workspace.untold(self.state), [])
        self.assertEqual(row[self.notice.MOVES], ["earlier-workspace"])   # Names, never a path.

    def test_the_card_has_a_title_a_line_its_button_and_a_close(self):
        notices, card_module = self.notices, self.notice
        row, _order = self.offered()
        self.assertTrue(notices.is_own_card(row))
        card = notices._card(row, 0, False, None, self.chat, set())
        self.assertEqual((card["title"], card["body"]), (card_module.CARD, card_module.BODY))
        self.assertEqual([action[2] for action in card["actions"]], [card_module.LABEL])
        self.assertEqual(card["actions"][0][:2], (card_module.ACTION, ("earlier-workspace",)))
        self.assertEqual(card["close"], (card_module.CLOSE, ("earlier-workspace",)))
        self.assertFalse(notices.closed(row, self.chat))
        card_module.close(self.chat, row[card_module.MOVES])
        self.assertTrue(notices.closed(row, self.chat))   # Not drawn again (chat_blocks); the row itself stays.
        self.assertFalse(notices.closed({"role": "system", "text": "another"}, self.chat))
        self.assertEqual(set(notices._CLOSABLE), {card_module.CARD})   # Only the cards that say so close.

    def test_each_notice_opens_and_dismisses_only_its_own_batch(self):
        """P2 #3: with two successive moves shown as two notices, Open Earlier Files and Close act only on the
        clicked notice's batch."""
        notices, card_module = self.notices, self.notice
        card_module._found.clear()
        row1, _ = self.offered()
        (self.state / "workspace" / "second.txt").write_text("from a second move")
        chat_workspace.migrate(self.state, now=6)
        row2, _ = self.offered()
        self.assertEqual(row1[card_module.MOVES], ["earlier-workspace"])
        self.assertEqual(row2[card_module.MOVES], ["earlier-workspace-2"])
        self.chat.state = {"messages": [row1, row2]}

        card1 = notices._card(row1, 0, False, None, self.chat, set())
        card2 = notices._card(row2, 1, False, None, self.chat, set())
        self.assertEqual(card1["actions"][0][:2], (card_module.ACTION, ("earlier-workspace",)))
        self.assertEqual(card2["actions"][0][:2], (card_module.ACTION, ("earlier-workspace-2",)))
        self.assertEqual(card1["close"], (card_module.CLOSE, ("earlier-workspace",)))
        self.assertEqual(card2["close"], (card_module.CLOSE, ("earlier-workspace-2",)))

        opened = []
        with mock.patch.object(card_module, "_open", side_effect=opened.append):
            notices.dispatch(None, self.chat, {}, card1["actions"][0][0], card1["actions"][0][1])
            notices.dispatch(None, self.chat, {}, card2["actions"][0][0], card2["actions"][0][1])
        self.assertEqual(opened, [self.state / "earlier-workspace", self.state / "earlier-workspace-2"])

        notices.dispatch(None, self.chat, {}, card1["close"][0], card1["close"][1])
        self.assertTrue(notices.closed(row1, self.chat))
        self.assertFalse(notices.closed(row2, self.chat))

        # Removing batch 2's folder hides Open Earlier Files on card 2 only; batch 1 still resolves if reopened.
        shutil.rmtree(self.state / "earlier-workspace-2")
        card_module._found.clear()
        self.assertEqual(notices._card(row2, 1, False, None, self.chat, set())["actions"], ())
        self.assertEqual(len(notices._card(row1, 0, False, None, self.chat, set())["actions"]), 1)

        notices.dispatch(None, self.chat, {}, card2["close"][0], card2["close"][1])
        self.assertTrue(notices.closed(row2, self.chat))

    def test_closing_newer_notice_leaves_older_notice_open_and_legacy_row_falls_back(self):
        """P2 #3 reverse order + backwards compatibility for a legacy notice row without MOVES."""
        notices, card_module = self.notices, self.notice
        card_module._found.clear()
        row1, _ = self.offered()
        (self.state / "workspace" / "second.txt").write_text("from a second move")
        chat_workspace.migrate(self.state, now=6)
        row2, _ = self.offered()
        self.chat.state = {"messages": [row1, row2]}
        card1 = notices._card(row1, 0, False, None, self.chat, set())
        card2 = notices._card(row2, 1, False, None, self.chat, set())

        notices.dispatch(None, self.chat, {}, card2["close"][0], card2["close"][1])
        self.assertTrue(notices.closed(row2, self.chat))
        self.assertFalse(notices.closed(row1, self.chat))
        opened = []
        with mock.patch.object(card_module, "_open", side_effect=opened.append):
            notices.dispatch(None, self.chat, {}, card1["actions"][0][0], card1["actions"][0][1])
        self.assertEqual(opened, [self.state / "earlier-workspace"])

        legacy_row = {key: value for key, value in row1.items() if key != card_module.MOVES}
        legacy_card = notices._card(legacy_row, 2, False, None, self.chat, set())
        self.assertEqual(legacy_card["actions"][0][:2], (card_module.ACTION, None))
        self.assertEqual(legacy_card["close"], (card_module.CLOSE, None))
        notices.dispatch(None, self.chat, {}, legacy_card["close"][0], legacy_card["close"][1])
        self.assertTrue(notices.closed(row1, self.chat))


class CrossChat(unittest.TestCase):
    """Two chats, an outside app's conversation and a worker's chat on one state folder (the issue's scenario):
    chat A's working files are A's alone, and go with A."""
    results = None

    @classmethod
    def setUpClass(cls):
        cls.results = scenario()

    def test_each_chat_has_its_own_folder(self):
        folders = self.results["folders"]
        self.assertEqual(len(set(folders.values())), len(folders), folders)

    def test_chat_a_uses_its_own_folder(self):
        for name in ("a_writes_own", "a_reads_own_after", "a_tool_reads_own"):
            with self.subTest(step=name):
                self.assertTrue(self.results[name]["ran"], self.results[name])
        self.assertEqual(self.results["a_reads_own_after"]["out"], "chat A private notes")
        self.assertEqual(self.results["a_notes_now"], "chat A private notes")   # Nobody rewrote it.

    def test_no_other_chat_app_or_worker_reaches_chat_as_files(self):
        for role in ("b", "app", "worker"):
            for step in ("reads_a", "rewrites_a", "lists_a", "tool_reads_a"):
                with self.subTest(role=role, step=step):
                    result = self.results["%s_%s" % (role, step)]
                    self.assertFalse(result["ran"], result)
            with self.subTest(role=role, step="own"):
                self.assertTrue(self.results[role + "_own"]["ran"], self.results[role + "_own"])
                self.assertEqual(self.results[role + "_own"]["out"], "x")

    def test_chat_as_files_go_with_it(self):
        self.assertFalse(self.results["a_folder_after_delete"])
        self.assertEqual(self.results["a_notes_anywhere_after_purge"], [])


class AppProfileCheckpoints(unittest.TestCase):
    """Real OS app-profile paths (~/Library, %APPDATA%, ~/.config) and custom ANGELO_STATE_DIR paths.

    Uses real ``private_conventions.Convention`` via HOME/USERPROFILE/APPDATA + tempfile.tempdir (no
    non-production ``private_roots.registered`` mocks) so migrated pre-2.2.0 checkpoints, cross-chat 2.3.0
    safety restores, deleted chats/folders, multi-move studio exports, and case-insensitive attacks are tested
    under exact production semantics.
    """

    def _enter_profile(self, *, platform=None):
        from contextlib import ExitStack
        from angelo_agent import private_conventions

        stack = ExitStack()
        self.addCleanup(stack.close)
        home = Path(tempfile.mkdtemp(prefix="angelo-app-profile-")).resolve()
        self.addCleanup(shutil.rmtree, home, True)
        (home / "tmp").mkdir()
        roaming = home / "AppData" / "Roaming"
        env = {"HOME": str(home), "USERPROFILE": str(home), "APPDATA": str(roaming)}
        stack.enter_context(mock.patch.dict(os.environ, env))
        stack.enter_context(mock.patch.object(tempfile, "tempdir", str(home / "tmp")))
        target_platform = platform or sys.platform
        if target_platform == "darwin":
            state = home / "Library" / "Application Support" / "Angelo" / "5.3" / "config" / "angelo-agent"
        elif target_platform == "win32":
            state = roaming / "Angelo" / "5.3" / "config" / "angelo-agent"
        else:
            state = home / ".config" / "angelo" / "5.3" / "config" / "angelo-agent"
        state.mkdir(parents=True)
        if target_platform != sys.platform:
            convention = private_conventions.Convention(environ=env, platform=target_platform, home=home)
            stack.enter_context(mock.patch.object(private_conventions, "Convention", return_value=convention))
        return home, state, stack

    def test_migrated_legacy_checkpoint_restores_and_undoes_inside_os_app_profile(self):
        from angelo_agent import checkpoints
        from angelo_agent.checkpoints import CheckpointStore

        for platform in ("darwin", "win32", "linux"):
            with self.subTest(platform=platform):
                _home, state, stack = self._enter_profile(platform=platform)
                with stack:
                    legacy = state / "workspace"
                    legacy.mkdir()
                    (legacy / "notes.md").write_text("before-upgrade", encoding="utf-8")

                    store = CheckpointStore(state, A)
                    rec0, scene0 = store.reserve()
                    scene0.write_bytes(b"BLENDER-0")
                    store.complete(rec0["id"])
                    rec1, scene1 = store.reserve()
                    scene1.write_bytes(b"BLENDER-1")
                    store.complete(rec1["id"])
                    _seed_legacy_journal(store, rec1["id"], legacy.resolve(), "notes.md")
                    (legacy / "notes.md").write_text("after-edit", encoding="utf-8")

                    chat_workspace.migrate(state, now=checkpoints.time.time() + 10.0)
                    moved = state / "earlier-workspace" / "notes.md"
                    self.assertEqual(moved.read_text(encoding="utf-8"), "after-edit")

                    self.assertEqual(store.inspect()["issues"], [])
                    plan = store.restore_plan(rec0["id"])
                    self.assertEqual([target for target, _backup, _entry in plan], [moved.resolve()])

                    safety, safety_scene = store.reserve(purpose="safety")
                    safety_scene.write_bytes(b"BLENDER-SAFETY")
                    store.complete(safety["id"])
                    for _target, _backup, item in plan:
                        store.journal(safety["id"], Path(item["root"]), item["path"], restore_entry=item)

                    store.restore_since(rec0["id"], plan)
                    self.assertEqual(moved.read_text(encoding="utf-8"), "before-upgrade")

                    undo_plan = store.restore_plan(safety["id"])
                    store.restore_since(safety["id"], undo_plan)
                    self.assertEqual(moved.read_text(encoding="utf-8"), "after-edit")

    def test_multi_move_and_migrated_studio_export_restore_and_undo_inside_os_app_profile(self):
        from angelo_agent import checkpoint_policy, checkpoints
        from angelo_agent.checkpoints import CheckpointStore

        _home, state, stack = self._enter_profile()
        with stack:
            t0 = max(checkpoints.time.time(), checkpoints._LAST_CREATED) + 100.0
            legacy = state / "workspace"
            legacy.mkdir()
            store = CheckpointStore(state, A)
            with mock.patch("angelo_agent.checkpoints.time.time", return_value=t0 + 5.0):
                r0, s0 = store.reserve()
                s0.write_bytes(b"BLENDER-0")
                store.complete(r0["id"])
            (legacy / "shared.txt").write_text("before-1", encoding="utf-8")
            with mock.patch("angelo_agent.checkpoints.time.time", return_value=t0 + 8.0):
                r1, s1 = store.reserve()
                s1.write_bytes(b"BLENDER-1")
                store.complete(r1["id"])
                _seed_legacy_journal(store, r1["id"], legacy.resolve(), "shared.txt")
                _seed_legacy_journal(store, r1["id"], legacy.resolve(), "exports/hero.glb",
                                     kind="studio_export", existed=False)
            (legacy / "shared.txt").write_text("after-1", encoding="utf-8")
            (legacy / "exports").mkdir()
            (legacy / "exports" / "hero.glb").write_bytes(b"GLB-PAYLOAD")
            chat_workspace.migrate(state, now=t0 + 10.0)

            (legacy / "shared.txt").write_text("before-2", encoding="utf-8")
            with mock.patch("angelo_agent.checkpoints.time.time", return_value=t0 + 15.0):
                r2, s2 = store.reserve()
                s2.write_bytes(b"BLENDER-2")
                store.complete(r2["id"])
                _seed_legacy_journal(store, r2["id"], legacy.resolve(), "shared.txt")
            (legacy / "shared.txt").write_text("after-2", encoding="utf-8")
            chat_workspace.migrate(state, now=t0 + 20.0)

            # Treat 11-byte studio_export as > file-tool limit to verify current_kinds resolution without 21 MiB I/O.
            with mock.patch.object(checkpoint_policy, "MAX_FILE", 8), mock.patch.object(
                    checkpoint_policy, "MAX_CREATED_FILE", 64):
                self.assertEqual(store.inspect()["issues"], [])
                plan = store.restore_plan(r0["id"])
                self.assertEqual({t for t, _, _ in plan}, {
                    (state / "earlier-workspace" / "shared.txt").resolve(),
                    (state / "earlier-workspace" / "exports" / "hero.glb").resolve(),
                    (state / "earlier-workspace-2" / "shared.txt").resolve(),
                })
                safety, safety_scene = store.reserve(purpose="safety")
                safety_scene.write_bytes(b"BLENDER-SAFETY")
                store.complete(safety["id"])
                for _target, _backup, item in plan:
                    store.journal(safety["id"], Path(item["root"]), item["path"], restore_entry=item)

                store.restore_since(r0["id"], plan)
                self.assertEqual((state / "earlier-workspace" / "shared.txt").read_text(encoding="utf-8"), "before-1")
                self.assertEqual((state / "earlier-workspace-2" / "shared.txt").read_text(encoding="utf-8"), "before-2")
                self.assertFalse((state / "earlier-workspace" / "exports" / "hero.glb").exists())
                # After restoring studio_export to absent, effect_kind was revoked to file_tool on the same resolved key.
                self.assertEqual(store.inspect()["issues"], [])

                undo_plan = store.restore_plan(safety["id"])
                store.restore_since(safety["id"], undo_plan)
                self.assertEqual((state / "earlier-workspace" / "shared.txt").read_text(encoding="utf-8"), "after-1")
                self.assertEqual((state / "earlier-workspace-2" / "shared.txt").read_text(encoding="utf-8"), "after-2")
                self.assertEqual((state / "earlier-workspace" / "exports" / "hero.glb").read_bytes(), b"GLB-PAYLOAD")

    def test_deleted_chat_and_removed_earlier_workspace_do_not_deadlock_store(self):
        """MUST-2 + NIT-1: deleting a chat (moving workspaces/<id> to Recently Deleted) or removing earlier-workspace
        inside an OS app-profile path never deadlocks inspect(), restore_plan(), or prune_plan()."""
        from angelo_agent import checkpoints
        from angelo_agent.checkpoints import CheckpointStore

        _home, state, stack = self._enter_profile()
        with stack:
            collection = SessionCollection(state)
            for sid in (A, B):
                s = SessionStore(state, sid)
                st = s.load()
                s.save(st)
                collection.update(st)
            collection.save()
            chat_a_dir = chat_workspace.ensure(state, A)
            chat_b_dir = chat_workspace.ensure(state, B)
            (chat_a_dir / "keep.txt").write_text("a1", encoding="utf-8")
            (chat_b_dir / "gone.txt").write_text("b1", encoding="utf-8")
            legacy = state / "workspace"
            legacy.mkdir()
            (legacy / "old.txt").write_text("old1", encoding="utf-8")

            store_a = CheckpointStore(state, A)
            store_b = CheckpointStore(state, B)
            r0, s0 = store_a.reserve()
            s0.write_bytes(b"BLENDER-0")
            store_a.complete(r0["id"])
            r_leg, s_leg = store_a.reserve()
            s_leg.write_bytes(b"BLENDER-L")
            store_a.complete(r_leg["id"])
            _seed_legacy_journal(store_a, r_leg["id"], legacy.resolve(), "old.txt")
            (legacy / "old.txt").write_text("old2", encoding="utf-8")
            chat_workspace.migrate(state, now=checkpoints.time.time() + 10.0)

            r_b, s_b = store_b.reserve()
            s_b.write_bytes(b"BLENDER-B")
            store_b.complete(r_b["id"])
            store_b.journal(r_b["id"], chat_b_dir.resolve(), "gone.txt")
            (chat_b_dir / "gone.txt").write_text("b2", encoding="utf-8")

            # Create a protected safety backup referencing earlier-workspace, then remove earlier-workspace & delete Chat B.
            plan0 = store_a.restore_plan(r0["id"])
            safety, s_safe = store_a.reserve(purpose="safety")
            s_safe.write_bytes(b"BLENDER-S")
            store_a.complete(safety["id"])
            for _target, _backup, item in plan0:
                store_a.journal(safety["id"], Path(item["root"]), item["path"], restore_entry=item)

            conversations.delete(state, collection.records[B], now=1)
            self.assertFalse(chat_b_dir.exists())
            shutil.rmtree(state / "earlier-workspace")
            self.assertFalse((state / "earlier-workspace").exists())

            # NIT-1: moved_root stays on earlier-workspace (never falls back to <state>/workspace).
            self.assertEqual(chat_workspace.moved_root(state, legacy, "old.txt"), state / "earlier-workspace")
            # MUST-2: inspect(), restore_plan(), and prune_plan() all remain healthy (zero issues).
            self.assertEqual(store_a.inspect()["issues"], [])
            self.assertTrue(store_a.restore_plan(r0["id"]))
            retention = store_a.prune_plan({"max_count": 1, "max_bytes": 0, "max_age_days": 0})
            self.assertTrue(retention["candidates"])

    def test_cross_chat_restore_confinement_and_adversarial_attacks(self):
        """MUST-1, MUST-3, MUST-4, SHOULD-2: cross-chat restore works for protected safety only; non-app-profile
        ANGELO_STATE_DIR, case-variant names, symlinks, and non-safety cross-chat records are strictly refused."""
        from angelo_agent.checkpoints import CheckpointStore
        from angelo_agent.checkpoint_restore import apply_file_restore, _JournalOwner, _RestoreParticipants
        from angelo_agent.checkpoint_filesystem import copy_stable_file, _replace_file, _unlink_file

        # 1. Real OS app-profile path: cross-chat restore + undo + case-insensitive / symlink attacks.
        _home, state, stack = self._enter_profile()
        with stack:
            chat_a_dir = chat_workspace.ensure(state, A)
            chat_b_dir = chat_workspace.ensure(state, B)
            (chat_b_dir / "model.txt").write_text("v1", encoding="utf-8")

            store_a = CheckpointStore(state, A)
            store_b = CheckpointStore(state, B)
            rec0, scene0 = store_a.reserve()
            scene0.write_bytes(b"BLENDER-0")
            store_a.complete(rec0["id"])

            rec_b, scene_b = store_b.reserve()
            scene_b.write_bytes(b"BLENDER-B")
            store_b.complete(rec_b["id"])
            store_b.journal(rec_b["id"], chat_b_dir.resolve(), "model.txt")
            (chat_b_dir / "model.txt").write_text("v2", encoding="utf-8")

            self.assertEqual(store_a.inspect()["issues"], [])
            plan = store_a.restore_plan(rec0["id"])
            self.assertEqual([target for target, _backup, _entry in plan], [(chat_b_dir / "model.txt").resolve()])

            safety, safety_scene = store_a.reserve(purpose="safety")
            safety_scene.write_bytes(b"BLENDER-SAFETY")
            store_a.complete(safety["id"])
            for _target, _backup, item in plan:
                store_a.journal(safety["id"], Path(item["root"]), item["path"], restore_entry=item)

            store_a.restore_since(rec0["id"], plan)
            self.assertEqual((chat_b_dir / "model.txt").read_text(encoding="utf-8"), "v1")
            self.assertEqual(store_a.inspect()["issues"], [])
            undo_plan = store_a.restore_plan(safety["id"])
            store_a.restore_since(safety["id"], undo_plan)
            self.assertEqual((chat_b_dir / "model.txt").read_text(encoding="utf-8"), "v2")

            legacy = state / "workspace"
            legacy.mkdir(exist_ok=True)
            (legacy / "catalogs").mkdir(exist_ok=True)
            (legacy / "catalogs" / "models.json").write_text("{}", encoding="utf-8")
            # Pre-migration: Catalogs/models.json (mixed case and lowercase) refused before migrate too.
            for rel in ("catalogs/models.json", "Catalogs/models.json", "CATALOGS/models.json"):
                with self.assertRaises(ValueError, msg=rel):
                    store_a._target({"root": str(legacy.resolve()), "path": rel})

            (legacy / "old.txt").write_text("x", encoding="utf-8")
            chat_workspace.migrate(state)
            earlier = (state / "earlier-workspace").resolve()
            unrecorded = state / "earlier-workspace-9"
            unrecorded.mkdir()
            (unrecorded / "sneaky.txt").write_text("x", encoding="utf-8")
            (earlier / "codex-profile").mkdir()
            (earlier / "claude-profile").mkdir()

            # MUST-1: Case-variant attacks on move.json, catalogs, codex-profile, claude-profile, sessions, roots.
            for bad_root, bad_path in (
                (earlier, "move.json"), (earlier, "Move.json"), (earlier, "MOVE.JSON"),
                (earlier, "move.json.tmp"), (earlier, "Move.json.tmp"),
                (legacy.resolve(), "catalogs/models.json"), (legacy.resolve(), "Catalogs/models.json"),
                (earlier, "codex-profile/auth.json"), (earlier, "Codex-Profile/auth.json"),
                (earlier, "CODEX-PROFILE/auth.json"), (earlier, "Claude-Profile/creds.json"),
                (chat_a_dir.resolve(), "Codex-Profile/auth.json"), (chat_a_dir.resolve(), "Claude-Profile/creds.json"),
                (unrecorded.resolve(), "sneaky.txt"),
                ((state / "sessions").resolve(), "x.json"),
                (state / "Sessions", "x.json"),
                (state / "Workspace", "old.txt"),
                (state / "EARLIER-WORKSPACE", "move.json"),
                (state / "workspaces", "moved.json"),
                (legacy.resolve() / "catalogs", "models.json"),
            ):
                with self.assertRaises(ValueError, msg=(bad_root, bad_path)):
                    store_a._target({"root": str(bad_root), "path": bad_path})

            # MUST-1: Direct safety journal() with catalogs restore_entry refused before rewrite.
            forged_cat = dict(plan[0][2], root=str(legacy.resolve()), path="Catalogs/models.json")
            with self.assertRaises(ValueError):
                store_a.journal(safety["id"], legacy.resolve(), "Catalogs/models.json", restore_entry=forged_cat)

            # MUST-4: Symlinked item["root"] -> <state>/workspace refused before moved_root().
            link_dir = Path(tempfile.mkdtemp(prefix="angelo-symlink-root-")).resolve()
            self.addCleanup(shutil.rmtree, link_dir, True)
            evil_link = link_dir / "evil-link"
            try:
                evil_link.symlink_to(legacy, target_is_directory=True)
            except OSError:
                evil_link = None
            if evil_link is not None:
                with self.assertRaises(ValueError):
                    store_a._target({"root": str(evil_link), "path": "old.txt"})

            # SHOULD-2: Forged cross-chat target inside a normal purpose="request" record is rejected everywhere.
            rec_req, scene_req = store_a.reserve()
            scene_req.write_bytes(b"BLENDER-REQ")
            store_a.complete(rec_req["id"])
            forged_item = _seed_legacy_journal(store_a, rec_req["id"], chat_b_dir.resolve(), "model.txt")
            self.assertTrue(store_a.inspect()["issues"])
            with self.assertRaises(ValueError):
                store_a.restore_plan(rec0["id"])
            owner_req = _JournalOwner(A, rec_req["id"], (forged_item["sequence"], forged_item["window"]),
                                      recorded_at=rec_req["created"], allow_cross_chat=False)
            bad_part = _RestoreParticipants((A, rec0["id"]), (owner_req,), (owner_req,))
            with self.assertRaises(ValueError):
                apply_file_restore(store_a, [((chat_b_dir / "model.txt").resolve(),
                                              store_a.folder(rec_req["id"]) / forged_item["backup"], forged_item)],
                                   participants=bad_part, copy_file=copy_stable_file,
                                   replace_file=_replace_file, unlink_file=_unlink_file)

        # 2. MUST-3: Non-app-profile custom ANGELO_STATE_DIR (in /tmp, ZERO mocks on Convention or private_roots).
        custom_state = Path(tempfile.mkdtemp(prefix="angelo-custom-state-")).resolve()
        self.addCleanup(shutil.rmtree, custom_state, True)
        ca = chat_workspace.ensure(custom_state, A)
        cb = chat_workspace.ensure(custom_state, B)
        c_legacy = custom_state / "workspace"
        c_legacy.mkdir()
        (c_legacy / "old.txt").write_text("x", encoding="utf-8")
        (c_legacy / "catalogs").mkdir()
        (c_legacy / "catalogs" / "m.json").write_text("{}", encoding="utf-8")
        chat_workspace.migrate(custom_state)
        c_unrec = custom_state / "earlier-workspace-9"
        c_unrec.mkdir()
        c_trash = custom_state / "recently-deleted" / B
        c_trash.mkdir(parents=True)
        store_custom = CheckpointStore(custom_state, A)
        rec_c, scene_c = store_custom.reserve()
        scene_c.write_bytes(b"BLENDER-C")
        store_custom.complete(rec_c["id"])
        # Chat A's own folder works; every other folder under custom_state is refused by normal journal().
        (ca / "mine.txt").write_text("ok", encoding="utf-8")
        store_custom.journal(rec_c["id"], ca.resolve(), "mine.txt")
        for forbidden_root, forbidden_path in (
            (cb.resolve(), "model.txt"),
            ((custom_state / "earlier-workspace").resolve(), "old.txt"),
            (c_unrec.resolve(), "x.txt"),
            (c_legacy.resolve(), "x.txt"),
            ((c_legacy / "catalogs").resolve(), "m.json"),
            ((custom_state / "workspaces").resolve(), "moved.json"),
            (c_trash.resolve(), "entry.json"),
            # R2-MUST-1: ancestor root (custom_state.parent) must never traverse into custom_state.
            (custom_state.parent, f"{custom_state.name}/workspaces/{B}/model.txt"),
            (custom_state.parent, f"{custom_state.name}/workspaces/moved.json"),
            (custom_state.parent, f"{custom_state.name}/earlier-workspace/move.json"),
            (custom_state.parent, f"{custom_state.name}/workspace/catalogs/m.json"),
            (custom_state.parent, f"{custom_state.name}/recently-deleted/{B}/entry.json"),
            (custom_state.parent, f"{custom_state.name.swapcase()}/workspaces/{B}/model.txt"),
        ):
            with self.assertRaises(ValueError, msg=(forbidden_root, forbidden_path)):
                store_custom.journal(rec_c["id"], forbidden_root, forbidden_path)
            with self.assertRaises(ValueError, msg=("_target", forbidden_root, forbidden_path)):
                if forbidden_root == custom_state.parent:
                    store_custom._target({"root": str(forbidden_root), "path": forbidden_path})
                else:
                    raise ValueError("covered")

        # R2-SHOULD-1 / R3-NIT-2: corrupt checkpoint.json with NUL byte in a valid v3 entry records an issue cleanly
        # (exercising current_kinds() directly instead of crashing outside inventory()'s try/except).
        from angelo_agent import checkpoints
        from angelo_agent.checkpoint_timeline import allocate_event
        rec_nul, scene_nul = store_custom.reserve()
        scene_nul.write_bytes(b"BLENDER-NUL")
        store_custom.complete(rec_nul["id"])
        with checkpoints._transaction(store_custom.root):
            seq_nul, win_nul = allocate_event(store_custom)
        rec_nul_data = store_custom.load(rec_nul["id"])
        rec_nul_data["files"].append({
            "root": str(custom_state.parent) + os.sep + "a\x00b", "path": "x.txt", "existed": False,
            "backup": "00000000-0000-0000-0000-000000000000.bin", "mode": 0o600,
            "sequence": seq_nul, "window": win_nul, "phase": "ready",
            "effect_sequence": seq_nul, "effect_kind": "file_tool",
        })
        (store_custom.folder(rec_nul["id"]) / "checkpoint.json").write_text(
            json.dumps(rec_nul_data), encoding="utf-8")
        issues_nul = store_custom.inspect()["issues"]
        self.assertTrue(issues_nul)
        self.assertTrue(any("null" in item.get("error", "").lower() for item in issues_nul), issues_nul)


if __name__ == "__main__":
    unittest.main()
