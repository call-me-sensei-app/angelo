# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A newer Blender base's first launch moves the earlier version's agent state over without loss.

Dependency-free. An earlier version's profile is written by the real stores under ``<product>/5.2/config/angelo-agent``
(so every recorded absolute path, token and journal root is what that build produced), then carried into
``<product>/5.3``. The break-it cases: a crash or a full disk mid-move, an earlier partial copy, two installs side by
side (another Angelo open, two first launches at once), links, retained sign-in profiles and Windows path lengths.
``test_blender_version_carry_over.py`` repeats it with the app (the release gate).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import errno
import gc
import json
import ntpath
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import uuid
import weakref
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from snapshot_fixtures import blend_v1, scene_blocks  # noqa: E402
import host_waits  # noqa: E402
import platform_env  # noqa: E402
from startup_heap import startup_heap  # noqa: E402
from platform_env import link_text  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402
from angelo_agent.checkpoint_filesystem import anchored_files_supported  # noqa: E402
from angelo_agent import (carry_over_moves, carry_over_processes as processes, carry_over_records,  # noqa: E402
                          folder_moves, session_group_commit, session_journal, session_lease,
                          sessions as sessions_module, settings_import, state_paths, storage,
                          version_carry_over as carry)
from angelo_agent.checkpoints import CheckpointStore  # noqa: E402
from angelo_agent.files import FileWorkspace  # noqa: E402
from angelo_agent.references import ReferenceStore  # noqa: E402
from angelo_agent.sessions import SessionCollection, SessionStore, read_transcript  # noqa: E402
from angelo_agent.snapshot_ingest import ingest_snapshot  # noqa: E402
from angelo_agent.task_memory import new_memory, scope_token  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + bytes(64)
ALONE = lambda: False   # noqa: E731 - no other Angelo runs
UNREADABLE = environment_skip(
    "POSIX permissions as an ordinary user (Windows keeps only a read-only bit; root reads anything)")


def inventory(folder):
    """{relative path: bytes or link target} of every file and link under ``folder``."""
    found = {}
    for path in sorted(Path(folder).rglob("*")) if Path(folder).exists() else ():
        if path.is_symlink():
            found[str(path.relative_to(folder))] = ("link", os.readlink(path))
        elif path.is_file() and path.name != "checkpoint.lock":
            found[str(path.relative_to(folder))] = path.read_bytes()
    return found



# Leases as the operating system holds them ------------------------------------------------------------------------
# The rename cases below judge a lease by its descriptor and its OS lock, never by ``session_lease._held``: a record
# dropped while its descriptor stays open would still keep a folder from moving on NTFS.

def lease_files(root):
    """Every lease file under ``root``."""
    return sorted(Path(root).rglob("*.lease")) if Path(root).is_dir() else []


def lease_locked(lease):
    """True while some open descriptor holds the OS lock on ``lease`` (``session_lease._lock``'s), asked through a
    fresh descriptor of this test's own, as another process sees it."""
    descriptor = os.open(lease, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(descriptor, session_lease._LOCK_AT, os.SEEK_SET)
            try:
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            except PermissionError:   # The byte is locked through another handle.
                return True
            os.lseek(descriptor, session_lease._LOCK_AT, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            return False
        import fcntl
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        return False
    finally:
        os.close(descriptor)


def lease_descriptors(root):
    """``{lease file: (descriptor, (device, index))}`` for this process's leases under ``root``: where to look only;
    whether each is still open is the descriptor's own answer (``descriptor_open``)."""
    with session_lease._guard:
        held = {identity: lock.descriptor for identity, lock in session_lease._held.items()}
    found = {}
    for lease in lease_files(root):
        status = os.lstat(lease)
        identity = (status.st_dev, status.st_ino)
        if identity in held:
            found[lease] = (held[identity], identity)
    return found


def descriptor_open(descriptor, identity):
    """True while ``descriptor`` is open on the lease file ``identity`` names (a closed number reused for another
    file is not)."""
    try:
        status = os.fstat(descriptor)
    except OSError:
        return False
    return (status.st_dev, status.st_ino) == identity


def ntfs_rename(real, watched):
    """``folder_moves.move_entry`` as NTFS answers it: a folder with an open handle on a file inside is not renamed
    (WinError 5, even with FILE_SHARE_DELETE). Open means a lease the OS still holds locked, or one of the
    ``watched`` descriptors (``lease_descriptors``) still open on a lease inside."""
    def rename(source, target):
        plain = Path(str(source).removeprefix("\\\\?\\"))
        if plain.is_dir() and not plain.is_symlink():
            inside = lease_files(plain)
            if any(lease_locked(lease) for lease in inside) or any(
                    descriptor_open(*watched[lease]) for lease in inside if lease in watched):
                raise PermissionError(errno.EACCES, "[WinError 5] Access is denied", str(source), None, str(target))
        return real(source, target)
    return rename


def serve_last(store, state):
    """``store``'s writer is the last one the journal daemon dispatches: once nothing is queued, one background append
    of ``store``'s alone, then nothing queued again (an empty dispatch another chat left goes before it). Observed
    through a test callback on each dispatch, held weakly so the observation keeps no writer (or lease) alive."""
    def nothing_queued():
        with session_group_commit._dispatch_lock:
            return not session_group_commit._ready
    dispatched, real = [], session_group_commit.GroupCommitWriter._drain_one_batch

    def observed(writer):
        dispatched.append(weakref.ref(writer))
        return real(writer)

    host_waits.until(nothing_queued, what="the journal daemon's queue")
    with patch.object(session_group_commit.GroupCommitWriter, "_drain_one_batch", observed):
        state["messages"].append({"role": "user", "text": "served last"})
        with patch.object(sessions_module, "VERIFY_JOURNAL", False):
            store.save(state, barrier=False)
        store.flush()
        host_waits.until(nothing_queued, what="the journal daemon's queue")
        last = dispatched[-1]() if dispatched else None
    if last is not store._writer._group_commit:
        raise AssertionError("the journal daemon's last dispatch was another chat's")


def drop_in_cycle(folder):
    """A chat store of ``folder`` that wrote its chat, then dropped while a reference cycle still holds it: its lease
    stays open until a garbage collection (none while automatic GC is off) or the pre-rename sweep. First, every
    share a store dropped by count handed to the lease closer is released, so what stays open is only the cycle's."""
    host_waits.until(lambda: session_lease._closer_settled(time.monotonic()), what="the lease closer")
    store = SessionStore(folder, str(uuid.uuid4()))
    store.save(store.new("claude_subscription"))
    store.cycle = [store]


@unittest.skipUnless(anchored_files_supported(), environment_skip("descriptor-relative storage required"))
class VersionCarryOverTests(unittest.TestCase):
    def setUp(self):
        startup_heap(self)   # A rename's lease sweep collects only what this test made (startup_heap).
        self.temp = tempfile.TemporaryDirectory(prefix="angelo-carry-over-")
        self.addCleanup(self.temp.cleanup)
        self.product = Path(self.temp.name).resolve() / "Angelo"
        self.old_config, self.config = self.product / "5.2/config", self.product / "5.3/config"
        self.old, self.new = self.old_config / state_paths.STATE_FOLDER, self.config / state_paths.STATE_FOLDER
        self.session = str(uuid.uuid4())
        patcher = platform_env.cleared()   # No ANGELO_*/BLENDER_USER_* from the caller.
        patcher.start()
        self.addCleanup(patcher.stop)
        carry._ran = False

    def assertMovedAway(self):
        """Only the pointer and the person's choices for the earlier version stay in the old folder."""
        self.assertEqual(set(inventory(self.old)) - {carry.NOTE_NAME, *carry.LEFT_BEHIND}, set())

    def carry(self, environ=None, others=ALONE):
        return carry.carry_over(self.config, environ or {}, others_running=others)

    def seed(self, folder=None):
        """An earlier version's profile: a chat with brief, attachment and native context, a deduplicated snapshot
        with a file journal, a background job and a worker chat that name places in the folder, preferences beside."""
        folder = folder or self.old
        store = CheckpointStore(folder, self.session)
        data = blend_v1(scene_blocks(objects=8, array_bytes=256 * 1024))
        workspace = folder / "workspace"
        workspace.mkdir(parents=True, mode=0o700)
        (workspace / "notes.md").write_text("before the request")
        record, path = store.reserve(str(workspace / "scratch.blend"))
        path.write_bytes(data)
        record = store.complete(record["id"])
        ingest_snapshot(store, record["id"])
        # Seed a pre-2.2.0 shared-workspace journal entry directly (2.3.0 journal() rejects legacy <state>/workspace).
        from test_native_chat_workspace import _seed_legacy_journal
        _seed_legacy_journal(store, record["id"], workspace, "notes.md")
        (workspace / "notes.md").write_text("written by the agent")
        source = Path(self.temp.name) / "reference.png"
        source.write_bytes(PNG)
        attached = ReferenceStore(folder, self.session).import_images([source])[0]
        chats = SessionCollection(folder)
        # Its first-use bootstrap loads and saves a chat through stores it drops, each lease share handed to the
        # closer: none is left before going on (the closer drops a lease's record and closes its descriptor together).
        host_waits.until(lambda: not lease_descriptors(folder / session_lease.FOLDER),
                         what="the index bootstrap's leases closing")
        sessions = SessionStore(folder, self.session)
        state = sessions.new("claude_subscription")
        memory = new_memory(str(folder.resolve()))
        memory["brief"]["objective"] = "Keep the earlier version's brief"
        state.update(native_id=str(uuid.uuid4()), task_memory=memory, updated=time.time() - 60,
                     messages=[{"role": "user", "text": "Look at this", "references": [attached]}],
                     runtime_sessions={"claude_subscription": {"native_id": str(uuid.uuid4()), "synced_length": 1,
                                                               "toolset_version": 40}})
        sessions.save(state)
        session_lease.release(sessions)   # Closed now, as the earlier version closes it: no share waits for the closer.
        chats.update(state)
        chats.save()
        (folder / "jobs.json").write_text(json.dumps({"version": 1, "jobs": [{"id": "j1", "detail": {
            "staging": str(folder / "workspace/render-staging"),
            "recovery": {"root": str(folder / "workspace"), "output": str(Path(self.temp.name) / "elsewhere.png")}}}]}))
        (folder / "worker-chats.json").write_text(json.dumps({"c1": str(folder / "parallel/lead/w1/part.blend")}))
        (folder / "intro.json").write_text(json.dumps({"seen": True, "choice": "skip"}))
        (folder.parent / "userpref.blend").write_bytes(b"BLENDER-v502 preferences")
        return record, data, attached

    # The ordinary update -----------------------------------------------------------------------------------------

    def test_moves_everything_by_rename_and_every_recorded_identity_still_works(self):
        record, data, attached = self.seed()
        before = inventory(self.old)
        snapshot = next(self.old.glob("snapshot-store/**/*.bin"), None) or next(
            p for p in self.old.rglob("*") if p.is_file() and p.stat().st_size > 64 * 1024)
        inode = snapshot.stat().st_ino
        result = self.carry()
        self.assertEqual(result.status, "migrated", result.message)
        self.assertMovedAway()
        self.assertEqual(set(inventory(self.new)), set(before))
        moved = self.new / snapshot.relative_to(self.old)
        self.assertEqual(moved.stat().st_ino, inode, "moved, never copied")
        self.assertEqual((self.old_config / "userpref.blend").read_bytes(), b"BLENDER-v502 preferences",
                         "the earlier version keeps its own preferences")
        written = carry.read_record(self.config)
        self.assertEqual((written["status"], written["from"], written["from_version"]), ("done", str(self.old), "5.2"))
        # Chat, brief, attachment; a native context started in the old working folder is never resumed.
        state = SessionStore(self.new, self.session).load()
        self.assertEqual(state["task_memory"]["brief"]["objective"], "Keep the earlier version's brief")
        self.assertEqual(state["task_memory"]["scope"]["profile"], scope_token(str(self.new.resolve())))
        self.assertIsNone(state["native_id"])
        self.assertEqual(state["runtime_sessions"], {})
        self.assertEqual(state["messages"][0]["text"], "Look at this", "the history is kept for the fresh context")
        stored = state["messages"][0]["references"][0]
        self.assertEqual(ReferenceStore(self.new, self.session).checked_path(stored).read_bytes(), PNG)
        self.assertIn(self.session, SessionCollection(self.new).records)
        # Snapshots restore byte for byte and the file journal follows the moved workspace.
        store = CheckpointStore(self.new, self.session)
        self.assertEqual(store.recovery_copy(record["id"])[1].read_bytes(), data)
        plan = store.restore_plan(record["id"])
        self.assertEqual([str(target) for target, _b, _e in plan], [str(self.new / "workspace/notes.md")])
        self.assertEqual(store.restore_since(record["id"]), 1)
        self.assertEqual((self.new / "workspace/notes.md").read_text(), "before the request")
        self.assertEqual(store.inspect()["issues"], [])
        # Every other record that named a place in the old folder follows; a path elsewhere stays.
        jobs = json.loads((self.new / "jobs.json").read_text())["jobs"][0]["detail"]
        self.assertEqual(jobs["staging"], str(self.new / "workspace/render-staging"))
        self.assertEqual(jobs["recovery"]["root"], str(self.new / "workspace"))
        self.assertEqual(jobs["recovery"]["output"], str(Path(self.temp.name) / "elsewhere.png"))
        self.assertEqual(json.loads((self.new / "worker-chats.json").read_text()),
                         {"c1": str(self.new / "parallel/lead/w1/part.blend")})

    def test_a_chat_used_after_the_move_resumes_its_new_native_context(self):
        self.seed()
        self.assertEqual(self.carry().status, "migrated")
        sessions = SessionStore(self.new, self.session)
        state = sessions.load()
        state.update(native_id="started-after-the-move", updated=time.time() + 1)
        sessions.save(state)
        self.assertEqual(SessionStore(self.new, self.session).load()["native_id"], "started-after-the-move")

    def test_the_newest_earlier_version_of_any_number_is_the_source(self):
        self.seed(self.product / "4.5/config/angelo-agent")
        self.seed(self.product / "5.1/config/angelo-agent")
        (self.product / "5.4/config/angelo-agent/sessions").mkdir(parents=True)   # Newer: never a source.
        (self.product / "5.2/config").mkdir(parents=True)                       # Holds no state: skipped.
        (self.product / "notes").mkdir()
        result = self.carry()
        self.assertEqual(result.status, "migrated", result.message)
        self.assertEqual(carry.read_record(self.config)["from_version"], "5.1")
        self.assertTrue((self.product / "4.5/config/angelo-agent/sessions").is_dir(), "only the newest moves")
        self.assertTrue((self.product / "5.4/config/angelo-agent/sessions").is_dir())

    def test_nothing_found_is_no_verdict_an_earlier_state_found_later_still_comes(self):
        self.assertEqual(self.carry().status, "nothing")
        self.assertIsNone(carry.read_record(self.config))
        self.seed()   # A disk attached again, or Angelo 1.0 installed later.
        self.assertEqual(self.carry().status, "migrated")

    def test_explicit_folders_are_never_carried(self):
        self.seed()
        for variable in ("ANGELO_STATE_DIR", "BLENDER_USER_CONFIG", "BLENDER_USER_RESOURCES"):
            with self.subTest(variable=variable):
                self.assertEqual(self.carry({variable: "/elsewhere"}).status, "isolated")
        flat = Path(self.temp.name) / "config"
        self.assertEqual(carry.carry_over(flat, {}, others_running=ALONE).status, "nothing")
        self.assertTrue((self.old / "sessions").is_dir())
        self.assertFalse(self.config.exists())

    # Break-it cases ----------------------------------------------------------------------------------------------

    def test_a_crash_or_full_disk_mid_move_resumes_without_loss(self):
        self.seed()
        self.new.mkdir(parents=True)   # Per-entry moves, so the failure lands between renames.
        (self.new / "updates.json").write_text("{}")
        before = inventory(self.old)
        real, calls = folder_moves.move_entry, []

        def failing(source, target):
            calls.append(source)
            if len(calls) == 3:
                raise OSError(errno.ENOSPC, "No space left on device")
            real(source, target)

        with patch.object(folder_moves, "move_entry", failing):
            stopped = self.carry()
        self.assertEqual(stopped.status, "failed")
        self.assertIn("Nothing was deleted", stopped.message)
        self.assertEqual(carry.read_record(self.config)["status"], "moving")
        merged = {**inventory(self.old), **inventory(self.new)}
        self.assertTrue(set(before) <= set(merged), "every file is in one of the two folders")
        with patch.object(carry_over_records, "update", return_value=(0, ["jobs.json"])):   # A full disk for records.
            self.assertEqual(self.carry().status, "migrated")
        self.assertEqual(carry.read_record(self.config)["pending"], ["jobs.json"], "named until it is rewritten")
        self.assertEqual(self.carry().status, "nothing", "a later launch rewrites it quietly")
        self.assertEqual(carry.read_record(self.config)["status"], "done")
        self.assertEqual(carry.read_record(self.config)["pending"], [])
        self.assertMovedAway()
        after = inventory(self.new)
        for name in before:
            if not name.endswith(".json"):
                self.assertEqual(after[name], before[name], name)
        self.assertEqual(SessionStore(self.new, self.session).load()["task_memory"]["brief"]["objective"],
                         "Keep the earlier version's brief")

    def test_a_full_disk_before_the_first_rename_moves_nothing(self):
        self.seed()
        before = inventory(self.old)
        with patch.object(carry, "write_record", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            result = self.carry()
        self.assertEqual(result.status, "failed")
        self.assertEqual(inventory(self.old), before)
        self.assertFalse(self.new.exists())

    def test_an_earlier_partial_copy_is_merged_and_the_old_side_of_a_clash_is_kept(self):
        """Blender's own import ran first (from a build without this module) and stopped part-way, then that build
        wrote a new chat and changed one file."""
        self.seed()
        shutil.copytree(self.old / "sessions", self.new / "sessions")
        shutil.copy2(self.old / "conversations.json", self.new / "conversations.json")
        (self.new / "intro.json").write_text(json.dumps({"seen": True, "choice": "tour"}))
        newer = SessionStore(self.new, str(uuid.uuid4()))
        newer_state = newer.new("codex_subscription")
        newer.save(newer_state)
        chats = SessionCollection(self.new)
        chats.update(newer_state)
        chats.save()
        del newer   # The next launch: this one's stores are gone (a live one's lease refuses the move).
        listed = set(SessionCollection(self.old).records)
        result = self.carry()
        self.assertEqual(result.status, "migrated", result.message)
        self.assertIn("earlier copies replaced by their originals", result.message)
        self.assertEqual(json.loads((self.new / "intro.json").read_text())["choice"], "tour", "the newer side wins")
        kept = self.new / "kept-from-5.2"
        self.assertEqual(json.loads((kept / "intro.json").read_text())["choice"], "skip", "never lost")
        self.assertEqual(set(SessionCollection(self.new).records), listed | {newer_state["id"]},
                         "both versions' chats are listed")
        self.assertTrue((self.new / "checkpoints").is_dir())
        self.assertMovedAway()

    def test_another_angelo_open_defers_and_this_session_uses_the_earlier_folder(self):
        self.seed()
        before = inventory(self.old)
        deferred = self.carry(others=lambda: True)
        self.assertEqual(deferred.status, carry.DEFERRED)
        self.assertIn("Quit every Angelo", deferred.message)
        self.assertEqual(carry.deferred_source, self.old, "this session works on the earlier folder in place")
        self.assertEqual(inventory(self.old), before)
        self.assertIsNone(carry.read_record(self.config))
        self.assertFalse(self.new.exists(), "the new folder gains no state of its own")
        self.assertEqual(self.carry().status, "migrated")

    def test_a_deferred_launch_works_on_the_earlier_folder_in_this_process_only(self):
        self.seed()
        with patch.object(carry, "_others_running", lambda: True), patch.object(carry, "last_result", None), \
                patch.object(state_paths, "session_redirect", None):
            result = carry.carry_over_on_startup(self.config)
            self.assertEqual(result.status, carry.DEFERRED)
            self.assertEqual(state_paths.session_redirect, self.old)
            self.assertNotIn("ANGELO_STATE_DIR", os.environ, "never carried to a child or an updated app")
            self.assertTrue(state_paths.earlier_state_folders(self.old, {}), "the default folder's behaviour stays")
            again = carry.carry_over_on_startup(self.config)   # A preference read registers the add-on again.
            self.assertEqual(again.status, carry.DEFERRED, "the launch's own result is kept for its notice")
        self.assertEqual(self.carry().status, "migrated", "the next launch with no other Angelo moves it all")

    def test_registering_again_keeps_this_launchs_result(self):
        self.seed()
        with patch.object(carry, "_others_running", ALONE), patch.object(carry, "last_result", None):
            self.assertEqual(carry.carry_over_on_startup(self.config).status, "migrated")
            self.assertEqual(carry.carry_over_on_startup(self.config).status, "migrated")
            self.assertEqual(carry.carry_over(self.config, {}, ALONE).status, "nothing")

    def test_only_another_angelo_counts_never_this_ones_children(self):
        rows = [(1, 0, "launchd"), (500, 1, "Angelo"), (501, 500, "Angelo"), (502, 501, "codex"), (503, 500, "Angelo")]
        self.assertFalse(processes.others_of(rows, "/Applications/Angelo.app/Contents/MacOS/Angelo", 500),
                         "Cycles' GPU listing and workers are this Angelo's own")
        self.assertTrue(processes.others_of(rows + [(900, 1, "Angelo")], "/x/Angelo.app/Contents/MacOS/Angelo", 500))
        windows = [(4, 0, "System"), (10, 4, "Angelo.exe"), (11, 4, "ANGELO.EXE"), (12, 4, "Angelo-launcher.exe")]
        self.assertTrue(processes.others_of(windows, "C:\\Program Files\\Angelo\\Angelo.exe", 10))
        self.assertFalse(processes.others_of(windows[:1] + windows[2:3], "C:\\Program Files\\Angelo\\Angelo.exe", 11))
        bpy = type(sys)("bpy")
        bpy.app = type("App", (), {"binary_path": "/Applications/Angelo.app/Contents/MacOS/Angelo"})()
        with patch.dict(sys.modules, {"bpy": bpy}):
            with patch.object(processes, "process_table", side_effect=OSError("The process list read as empty")):
                self.assertTrue(carry._others_running(), "an unreadable list counts as another Angelo")
            with patch.object(processes, "process_table", return_value=[(os.getpid(), 1, "Angelo")]):
                self.assertFalse(carry._others_running())
        self.assertTrue(any(pid == os.getpid() for pid, _parent, _name in processes.process_table()),
                        "this platform's list includes this process")

    def test_two_questions_two_lists_folder_safety_and_the_desktop(self):
        """Break-it SHOULD-3 and delta2 S3/S4: the same user's Angelo in another Windows session keeps the folder from
        moving but never denies the desktop's hidden start; another account's never counts; a list that can't be read
        is said as such."""
        from angelo_agent import headless_window
        rows = [(4, 0, "System"), (10, 4, "Angelo.exe"), (12, 4, "Angelo.exe"), (13, 4, "Angelo.exe")]
        # 10: this user, another session (an SSH worker); 12: another account; 13: unreadable owner.
        owners = {10: True, 12: False, 13: None}
        with patch.object(processes, "angelo_image", return_value=True), \
                patch.object(processes, "same_user", side_effect=owners.get):
            self.assertTrue(processes.others_of(rows[:2], "C:\\A\\Angelo.exe", 99, processes.users_angelo),
                            "folder safety: this user in any session")
            self.assertFalse(processes.others_of(rows[:1] + rows[2:3], "C:\\A\\Angelo.exe", 99, processes.users_angelo),
                             "another account's Angelo never holds this account's folder")
            self.assertTrue(processes.others_of(rows[:1] + rows[3:], "C:\\A\\Angelo.exe", 99, processes.users_angelo),
                            "an owner that can't be read fails closed")
        with patch.object(processes, "windows_table", return_value=rows), \
                patch.object(processes, "this_session_pids", return_value={4}), \
                patch.object(processes, "angelo_image", return_value=True):
            self.assertEqual(processes.process_table("win32"), rows, "every process, for folder safety")
            self.assertFalse(headless_window._others_running("C:\\A\\Angelo.exe", "win32"),
                             "the desktop: only this session's")
        with patch.object(processes, "windows_table", return_value=rows), \
                patch.object(processes, "this_session_pids", side_effect=OSError(5, "denied")):
            with self.assertRaises(headless_window.HeadlessUnavailable) as caught:
                headless_window._others_running("C:\\A\\Angelo.exe", "win32")
            self.assertEqual(caught.exception.code, "process_list_unreadable", "never an Angelo that isn't there")
        install = Path(tempfile.mkdtemp(prefix="angelo-install-"))
        self.addCleanup(shutil.rmtree, install, True)
        (install / "5.3" / "scripts" / "modules").mkdir(parents=True)
        (install / "5.3" / "scripts" / "modules" / "angelo_identity.json").write_text("{}")
        other = Path(tempfile.mkdtemp(prefix="other-tool-"))
        self.addCleanup(shutil.rmtree, other, True)
        from angelo_agent import process_identity
        for image, expected in ((str(install / "Angelo.exe"), True), (str(other / "Angelo.exe"), False), ("", True)):
            with self.subTest(image=image), patch.object(process_identity, "_windows_executable", return_value=image):
                self.assertEqual(processes.angelo_image(1234), expected, "unreadable counts: it fails closed")
        if os.name == "nt":   # The live lists: this process is in its own session's, and is its own user's.
            self.assertIn(os.getpid(), processes.this_session_pids())
            self.assertIs(processes.same_user(os.getpid()), True)

    def test_a_move_already_under_way_finishes_with_renames_only_while_another_angelo_runs(self):
        self.seed()
        self.new.mkdir(parents=True)
        (self.new / "intro.json").write_text("{}")
        real, calls = folder_moves.move_entry, []

        def stop_once(source, target):
            calls.append(source)
            if len(calls) == 2:
                raise OSError(errno.ENOSPC, "No space left on device")
            real(source, target)
        with patch.object(folder_moves, "move_entry", stop_once):
            self.assertEqual(self.carry().status, "failed")
        with patch.object(folder_moves, "move_entry", side_effect=OSError(errno.EXDEV, "cross")):
            self.assertEqual(self.carry(others=lambda: True).status, "failed", "never copied while another runs")
        self.assertEqual(self.carry(others=lambda: True).status, "migrated")

    def test_two_first_launches_at_once_move_once(self):
        self.seed()
        self.config.mkdir(parents=True)
        with carry.exclusive(self.config / carry.LOCK, 1), patch.object(carry, "LOCK_WAIT", 0.2):
            self.assertEqual(self.carry().status, carry.DEFERRED)
        self.assertTrue((self.old / "sessions").is_dir())
        self.assertEqual(self.carry().status, "migrated")
        self.assertEqual(self.carry().status, "nothing")

    def test_links_move_as_links_and_are_never_followed(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("not Angelo's")
        self.seed()
        (self.old / "workspace/linked").symlink_to(outside, target_is_directory=True)
        self.new.mkdir(parents=True)
        (self.new / "workspace").mkdir()
        (self.new / "workspace/linked").symlink_to(Path(self.temp.name), target_is_directory=True)
        self.assertEqual(self.carry().status, "migrated")
        self.assertEqual(link_text(self.new / "kept-from-5.2/workspace/linked"), str(outside))
        self.assertEqual(link_text(self.new / "workspace/linked"), str(Path(self.temp.name)))
        self.assertEqual((outside / "secret.txt").read_text(), "not Angelo's")
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["secret.txt"])

    def test_a_linked_state_folder_moves_as_its_link(self):
        elsewhere = Path(self.temp.name) / "big-disk/angelo-agent"
        self.seed(elsewhere)
        self.old_config.mkdir(parents=True)
        self.old.symlink_to(elsewhere, target_is_directory=True)
        self.assertEqual(self.carry().status, "migrated")
        self.assertTrue(self.new.is_symlink())
        self.assertEqual(link_text(self.new), str(elsewhere))
        self.assertTrue((elsewhere / "sessions").is_dir())

    def test_native_sign_in_profiles_never_move_and_keep_resolving(self):
        self.seed()
        identity = str(uuid.uuid4())
        for family in state_paths.NATIVE_PROFILES:
            (self.old / family / identity).mkdir(parents=True)
            (self.old / family / identity / "auth.json").write_text("{}")
        result = self.carry()
        self.assertEqual(result.status, "migrated", result.message)
        self.assertEqual(len(result.retained), 2)
        self.assertEqual(sorted(p.name for p in self.old.iterdir() if p.name != "intro.json"), sorted(
            state_paths.NATIVE_PROFILES +
                                                                               (carry.NOTE_NAME,)))
        for family in state_paths.NATIVE_PROFILES:
            self.assertEqual(storage.native_profile_directory(self.new, family, identity), self.old / family / identity)
        self.assertEqual(storage.native_profile_directory(self.new, "claude-profile", "new-one"),
                         self.new / "claude-profile/new-one")
        self.assertEqual(self.carry().status, "nothing", "a folder holding only retained profiles is not a source")
        self.assertFalse(carry.holds_state(self.old))

    def test_a_retained_pre_rename_profile_of_an_earlier_version_keeps_resolving(self):
        legacy = self.old_config / state_paths.LEGACY_STATE_FOLDER / "codex-profile/codex_api"
        legacy.mkdir(parents=True)
        self.seed()
        self.assertEqual(self.carry().status, "migrated")
        self.assertEqual(storage.native_profile_directory(self.new, "codex-profile", "codex_api"), legacy)

    def test_a_brief_from_any_other_profile_is_still_dropped(self):
        self.seed()
        # On disk as another profile left it (a save here would already clean it: sessions._cleaned_memory).
        path = SessionStore(self.old, self.session).path
        state = read_transcript(path)
        state["task_memory"]["scope"]["profile"] = scope_token("/some/other/profile")
        path.write_text(json.dumps(state))
        self.assertEqual(read_transcript(path)["task_memory"]["brief"]["objective"], "Keep the earlier version's brief")
        result = self.carry()
        self.assertEqual(result.status, "migrated", result.message)
        self.assertTrue((self.new / "sessions" / (self.session + ".json")).is_file(), "the chat did not come over")
        self.assertEqual(SessionStore(self.new, self.session).load()["task_memory"]["brief"]["objective"], "")

    def test_windows_paths_use_the_extended_length_form(self):
        with patch.object(carry_over_moves, "os") as fake:
            fake.name, fake.path = "nt", ntpath
            deep = "C:\\Users\\a\\AppData\\Roaming\\Angelo\\5.3\\config\\angelo-agent\\" + "x\\" * 140 + "f.bin"
            self.assertEqual(carry_over_moves.long_path(deep), "\\\\?\\" + deep)
            self.assertEqual(carry_over_moves.long_path("\\\\server\\share\\a"), "\\\\?\\UNC\\server\\share\\a")
            self.assertEqual(carry_over_moves.long_path("\\\\?\\C:\\a"), "\\\\?\\C:\\a")

    def test_every_filesystem_call_of_a_move_uses_the_long_form(self):
        """No plain path reaches the operating system: ``long_path`` gives an equivalent but different spelling
        (Windows' own ``\\\\?\\`` form; on POSIX, where it changes nothing, a ``//`` stand-in), and every call the
        merge makes must receive that spelling."""
        self.seed()
        shutil.copytree(self.old / "sessions", self.new / "sessions")
        (self.new / "intro.json").write_text("{}")
        names = ("lstat", "listdir", "rename", "replace", "unlink", "link", "makedirs", "rmdir")
        seen, real = [], {name: getattr(os, name) for name in names}

        def spy(name):
            def call(path, *args, **kwargs):
                seen.append((name, os.fspath(path)))
                if name in {"rename", "replace", "link"}:
                    seen.append((name, os.fspath(args[0])))
                return real[name](path, *args, **kwargs)
            return call
        if os.name == "nt":   # "//C:\\..." names no file there: the real form, which the product sends.
            spelled, prefix = carry_over_moves.long_path, "\\\\?\\"
        else:
            spelled, prefix = (lambda path: "//" + os.path.abspath(str(path)).lstrip("/")), "//"
        session_lease.release_for_migration()   # Direct Mover test (bypasses carry_over()); release seed's leases first.
        mover, top = carry_over_moves.Mover(self.new / "kept-from-5.2"), sorted(os.listdir(self.old))
        with patch.object(carry_over_moves, "long_path", spelled), patch.multiple(
                os, **{name: spy(name) for name in names}):
            mover.merge_top(self.old, self.new, top)
        self.assertGreater(mover.copies + mover.moved + mover.kept, 3)
        plain = [(name, path) for name, path in seen if not path.startswith(prefix)]
        self.assertEqual(plain, [])

    def test_r1_both_sides_with_their_own_snapshots_keep_each_store_whole(self):
        """A build without the carry-over used the new folder (its own chat and snapshot): the snapshot system is
        one unit, so the one modified last stays whole and the other is kept whole, never mixed."""
        record, data, _ = self.seed()
        old_chat, new_chat = self.session, str(uuid.uuid4())
        time.sleep(0.05)
        self.session = new_chat
        newer, newer_data, _ = self.seed(self.new)
        self.session = old_chat
        result = self.carry()
        self.assertEqual(result.status, "migrated", result.message)
        kept = self.new / "kept-from-5.2"
        self.assertTrue((kept / "snapshot-store").is_dir() and (kept / "checkpoints").is_dir(), "one unit kept whole")
        units = {old_chat: (record, data), new_chat: (newer, newer_data)}
        here = {path.name for path in (self.new / "checkpoints").iterdir()}
        self.assertEqual(len(here & set(units)), 1, "never two stores mixed in one folder")
        for chat, (snapshot, content) in units.items():
            root = self.new if chat in here else kept
            store = CheckpointStore(root, chat)
            self.assertEqual(store.recovery_copy(snapshot["id"])[1].read_bytes(), content, "restores where it is")
        self.assertEqual(CheckpointStore(self.new, next(iter(here & set(units)))).inspect()["issues"], [])
        self.assertTrue(set(SessionCollection(self.new).records) >= {old_chat, new_chat}, "both chats are listed")

    def test_r2_a_finished_copy_gives_way_to_the_originals(self):
        record, data, _ = self.seed()
        shutil.copytree(self.old, self.new, symlinks=True)   # Blender's own copy_prev of the state (copy2).
        original = next(p for p in self.old.rglob("*.json") if "sessions" in p.parts)
        inode = original.stat().st_ino
        self.assertEqual(self.carry().status, "migrated")
        self.assertEqual((self.new / original.relative_to(self.old)).stat().st_ino, inode, "the original's identity")
        store = CheckpointStore(self.new, self.session)
        self.assertEqual(store.recovery_copy(record["id"])[1].read_bytes(), data)
        self.assertEqual(store.inspect()["issues"], [])
        self.assertFalse((self.new / "kept-from-5.2").exists(), "nothing clashed")

    def test_r3_an_interrupted_copy_of_a_chat_gives_way_to_the_whole_one(self):
        self.seed()
        (self.new / "sessions").mkdir(parents=True)
        source = self.old / "sessions" / (self.session + ".json")
        raw = source.read_bytes()
        (self.new / "sessions" / source.name).write_bytes(raw[: len(raw) // 2])
        self.assertEqual(self.carry().status, "migrated")
        state = SessionStore(self.new, self.session).load()
        self.assertEqual(state["messages"][0]["text"], "Look at this")
        self.assertEqual((self.new / "sessions" / source.name).read_bytes(), raw)

    def test_r4_a_chat_continued_in_the_earlier_version_after_a_copy_wins(self):
        self.seed()
        shutil.copytree(self.old, self.new, symlinks=True)
        sessions = SessionStore(self.old, self.session)
        state = sessions.load()
        state["messages"].append({"role": "user", "text": "Later, in Angelo 1.0"})
        state["updated"] = time.time()
        sessions.save(state)
        del sessions   # The next launch: this one's stores are gone (a live one's lease refuses the move).
        self.assertEqual(self.carry().status, "migrated")
        texts = [m.get("text") for m in SessionStore(self.new, self.session).load()["messages"]]
        self.assertIn("Later, in Angelo 1.0", texts)

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, UNREADABLE)
    def test_r5_an_unreadable_earlier_folder_is_never_taken_for_none(self):
        self.seed()
        os.chmod(self.product, 0o300)
        try:
            result = self.carry()
        finally:
            os.chmod(self.product, 0o700)
        self.assertEqual(result.status, "failed")
        self.assertIsNone(carry.read_record(self.config))
        self.assertEqual(self.carry().status, "migrated")

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, UNREADABLE)
    def test_an_unreadable_record_is_never_taken_for_a_damaged_one(self):
        self.seed()
        self.carry()
        (self.old / "sessions").mkdir(parents=True)   # Angelo 1.0 used again after the move.
        os.chmod(self.config / carry.RECORD, 0)
        try:
            self.assertEqual(self.carry().status, "failed")
        finally:
            os.chmod(self.config / carry.RECORD, 0o600)
        self.assertFalse(list(self.config.glob(carry.RECORD + ".damaged-*")))
        self.assertEqual(self.carry().status, "nothing", "once per version")
        self.assertTrue((self.old / "sessions").is_dir())

    def test_a_newer_angelos_record_is_left_alone(self):
        self.seed()
        self.config.mkdir(parents=True)
        newer = json.dumps({"version": carry.RECORD_VERSION + 1, "status": "merged", "into": str(self.new)})
        (self.config / carry.RECORD).write_text(newer)
        self.assertEqual(self.carry().status, "nothing")
        self.assertEqual((self.config / carry.RECORD).read_text(), newer)
        self.assertTrue((self.old / "sessions").is_dir())

    def test_a_linked_user_folder_path_finishes(self):
        real = Path(self.temp.name) / "real-home"
        (real / "Angelo").mkdir(parents=True)
        linked = Path(self.temp.name) / "linked-home"
        linked.symlink_to(real, target_is_directory=True)
        self.product = linked / "Angelo"
        self.old_config, self.config = self.product / "5.2/config", self.product / "5.3/config"
        self.old, self.new = self.old_config / "angelo-agent", self.config / "angelo-agent"
        record, data, _ = self.seed()
        self.assertEqual(self.carry().status, "migrated")
        self.assertEqual(CheckpointStore(self.new.resolve(), self.session).recovery_copy(record["id"])[1].read_bytes(),
                         data)
        self.assertIsNotNone(state_paths.carry_over_record(self.new), "the record is found by either spelling")

    def test_a_store_started_afresh_never_hides_the_whole_history(self):
        record, data, _ = self.seed()
        (self.new / "checkpoint-seal").mkdir(parents=True)
        (self.new / "checkpoint-seal/key").write_bytes(os.urandom(32))   # Newer, but nearly empty.
        self.assertEqual(self.carry().status, "migrated")
        self.assertEqual(CheckpointStore(self.new, self.session).recovery_copy(record["id"])[1].read_bytes(), data)
        self.assertTrue((self.new / "kept-from-5.2/checkpoint-seal/key").is_file())

    def test_a_chat_that_was_already_here_keeps_its_native_context(self):
        self.seed()
        here = SessionStore(self.new, str(uuid.uuid4()))
        state = here.new("claude_subscription")
        state.update(native_id="started-here", updated=time.time() - 30)
        here.save(state)
        del here   # The next launch: this one's stores are gone (a live one's lease refuses the move).
        result = self.carry()
        self.assertEqual(result.status, "migrated", result.message)
        self.assertTrue((self.new / "sessions" / (self.session + ".json")).is_file(), "the chat did not come over")
        self.assertEqual(SessionStore(self.new, state["id"]).load()["native_id"], "started-here")
        self.assertIsNone(SessionStore(self.new, self.session).load()["native_id"])

    def test_r6_a_damaged_record_is_kept_aside_and_the_move_finishes(self):
        self.seed()
        self.config.mkdir(parents=True)
        (self.config / carry.RECORD).write_text('{"status": "movi')
        self.assertEqual(self.carry().status, "migrated")
        self.assertTrue(list(self.config.glob(carry.RECORD + ".damaged-*")))

    def test_r7_a_linked_folder_and_an_existing_kept_folder(self):
        elsewhere = Path(self.temp.name) / "big/angelo-agent"
        self.seed(elsewhere)
        self.old_config.mkdir(parents=True)
        self.old.symlink_to(elsewhere, target_is_directory=True)
        (self.new / "kept-from-5.2").mkdir(parents=True)
        (self.new / "conversations.json").write_text(json.dumps({"version": 1, "sessions": []}))
        result = self.carry()
        self.assertEqual(result.status, "migrated", result.message)
        self.assertIn(self.session, SessionCollection(self.new).records)

    def test_r8_a_linked_folder_merges_into_existing_state_through_its_link(self):
        elsewhere = Path(self.temp.name) / "big/angelo-agent"
        record, data, _ = self.seed(elsewhere)
        self.old_config.mkdir(parents=True)
        self.old.symlink_to(elsewhere, target_is_directory=True)
        self.new.mkdir(parents=True)
        (self.new / "conversations.json").write_text(json.dumps({"version": 1, "sessions": []}))
        self.assertEqual(self.carry().status, "migrated")
        self.assertIn(self.session, SessionCollection(self.new).records)
        self.assertEqual(CheckpointStore(self.new, self.session).recovery_copy(record["id"])[1].read_bytes(), data)
        self.assertTrue(self.old.is_symlink(), "the link itself is left as it was")

    def test_a_move_to_another_disk_is_copied_verified_then_removed(self):
        record, data, _ = self.seed()
        before = inventory(self.old)
        real, calls = folder_moves.move_entry, []

        def cross(source, target):
            calls.append(source)
            raise OSError(errno.EXDEV, "Invalid cross-device link")

        with patch.object(folder_moves, "move_entry", cross):
            self.assertEqual(self.carry().status, "migrated")
        self.assertTrue(calls)
        self.assertMovedAway()
        after = inventory(self.new)
        for name, content in before.items():
            if not name.endswith(".json"):
                self.assertEqual(after[name], content, name)
        self.assertFalse(list(self.config.rglob(carry_over_moves.CARRYING + "*")))
        self.assertEqual(CheckpointStore(self.new, self.session).recovery_copy(record["id"])[1].read_bytes(), data)
        self.assertIs(folder_moves.move_entry, real)

    def test_a_place_inside_a_retained_profile_is_never_rewritten(self):
        self.seed()
        (self.old / "codex-profile/x").mkdir(parents=True)
        (self.old / "pointers.json").write_text(json.dumps({"profile": str(self.old / "codex-profile/x"),
                                                            "work": str(self.old / "workspace")}))
        result = self.carry()
        self.assertEqual(result.status, "migrated", result.message)
        moved = json.loads((self.new / "pointers.json").read_text())
        self.assertEqual(moved, {"profile": str(self.old / "codex-profile/x"), "work": str(self.new / "workspace")})

    def gc_disabled(self):
        """Automatic cyclic GC off for this test: a dropped store in a cycle keeps its lease until a collection."""
        was_enabled = gc.isenabled()
        gc.collect()
        gc.disable()
        self.addCleanup(lambda: gc.enable() if was_enabled else None)

    def fixture_home(self):
        """A home of this fixture's own, every per-user folder variable inside it: registration's real migrations
        (``data_migration``) look nowhere else."""
        home = Path(self.temp.name) / "home"
        home.mkdir(exist_ok=True)
        return {"HOME": str(home), "USERPROFILE": str(home), "APPDATA": str(home / "AppData/Roaming"),
                "LOCALAPPDATA": str(home / "AppData/Local"), "XDG_STATE_HOME": str(home / ".local/state"),
                "XDG_DATA_HOME": str(home / ".local/share"), "XDG_CONFIG_HOME": str(home / ".config")}

    @contextlib.contextmanager
    def addon_with_real_migrations(self, calls):
        """``angelo_agent`` as Blender registers it, every module stubbed but the three startup migrations, under a
        fixture-local home, with this launch's carry-over not run yet and no other Angelo open."""
        from types import SimpleNamespace
        import angelo_agent
        from angelo_agent import data_migration, state_migration
        from test_native_own_addon_register import OwnAddonTests, Recorder

        fake_bpy = SimpleNamespace(
            app=SimpleNamespace(background=True, handlers=SimpleNamespace(load_post=[], persistent=lambda fn: fn)),
            utils=SimpleNamespace(user_resource=lambda kind: str(self.config)),
        )
        real = {"data_migration", "version_carry_over", "state_migration"}
        stubs = {name: Recorder(calls, name) for name in OwnAddonTests.MODULES if name not in real}
        stubs["product_env"].deprecated_in_use = lambda: []
        modules = {"bpy": fake_bpy, "_console_angelo": None, "_console_angelo_genai": None,
                   "angelo_agent.update_restart": Recorder(calls, "update_restart"),
                   **{"angelo_agent." + name: stub for name, stub in stubs.items()}}
        missing = object()
        with platform_env.cleared(self.fixture_home(), ANGELO_HEADLESS="0"), \
                patch.dict(sys.modules, modules), \
                patch.object(carry, "_ran", False), patch.object(carry, "last_result", None), \
                patch.object(carry, "_others_running", lambda: False), \
                patch.object(data_migration, "last_result", None), patch.object(state_migration, "last_result", None):
            before = {name: getattr(angelo_agent, name, missing) for name in stubs}
            for name, stub in stubs.items():
                setattr(angelo_agent, name, stub)
            try:
                yield angelo_agent
            finally:
                for name, value in before.items():
                    if value is missing:
                        delattr(angelo_agent, name)
                    else:
                        setattr(angelo_agent, name, value)

    def bounded(self, function, what):
        """``function()`` on a thread of its own: a hang (a lock a finalizer waits on) fails within the cap."""
        outcome = {}

        def run():
            try:
                function()
            except BaseException as exc:
                outcome["error"] = exc

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(timeout=host_waits.CAP_S)
        self.assertFalse(worker.is_alive(), what + " hung")
        if "error" in outcome:
            raise outcome["error"]

    def released_at_cleanup(self, *stores):
        """Before the temporary folder goes (NTFS refuses removing a folder with a file open in it): every queue of
        ``stores`` drained first (a pending batch pins its store, and a queued write can take a released lease
        again), then each surviving store's lease released and the garbage collected; then, waited for within the cap,
        every lease descriptor that was open under the product folder is closed and no lease there is OS-locked. Weak
        references only, so the test's own drops still decide when each store goes."""
        held = [(weakref.ref(store), weakref.ref(store._writer)) for store in stores]

        def release():
            for _store, writer in held:
                group = getattr(writer(), "_group_commit", None)
                if group is not None:
                    self.assertTrue(group.wait_idle(host_waits.CAP_S), "a chat's queued writes did not drain")
                group = None
            opened = lease_descriptors(self.product)
            for store, writer in held:
                for alive in (store(), writer()):
                    if alive is not None:
                        session_lease.release(alive)
                alive = None
            gc.collect()
            descriptors = list(opened.values())

            def closed():
                return (not any(descriptor_open(*one) for one in descriptors)
                        and not any(lease_locked(lease) for lease in lease_files(self.product)))
            host_waits.until(closed, what="every lease under the product folder closed before it is removed")

        self.addCleanup(release)

    def stream(self, *chats, count=25):
        """Each ``(store, state)`` saves ``count`` non-barrier background appends, interleaved."""
        with patch.object(sessions_module, "VERIFY_JOURNAL", False):
            for idx in range(count):
                for store, state in chats:
                    state["messages"].append({"role": "user", "text": f"stream-{idx}"})
                    store.save(state, barrier=False)

    def test_dropped_session_stores_release_leases_before_windows_directory_rename(self):
        """Windows refuses renaming a folder (WinError 5) while any file inside it has an open handle, even with
        FILE_SHARE_DELETE. Right before a migration renames folders, ``carry_over`` calls
        ``session_lease.release_for_migration()``, so uncollected stores from earlier tests or an add-on
        disable/re-enable never block the rename even with automatic cyclic GC disabled. Judged by the descriptors
        and the OS locks themselves; a chat this process still has open elsewhere keeps its lease."""
        self.gc_disabled()
        elsewhere = Path(self.temp.name).resolve() / "elsewhere"
        elsewhere.mkdir(mode=0o700)
        bystander = SessionStore(elsewhere, str(uuid.uuid4()))
        bystander.save(bystander.new("claude_subscription"))
        kept = session_lease.lease_path(bystander.path)
        kept_descriptor = lease_descriptors(elsewhere)[kept]

        def carried(pointers=None):
            drop_in_cycle(self.old)
            abandoned = lease_descriptors(self.old)
            # With automatic GC off, the store dropped in a cycle still holds an open, locked lease until carry()
            # sweeps it.
            self.assertTrue(abandoned, "a store dropped in a cycle should hold an uncollected lease under gc.disable()")
            self.assertTrue(all(descriptor_open(*held) and lease_locked(lease) for lease, held in abandoned.items()))
            with patch.object(folder_moves, "move_entry", ntfs_rename(folder_moves.move_entry, abandoned)):
                result = self.carry()
            self.assertEqual(result.status, "migrated", result.message)
            self.assertEqual([lease for lease, held in abandoned.items() if descriptor_open(*held)], [])
            self.assertEqual([lease for lease in lease_files(self.new) if lease_locked(lease)], [])
            self.assertTrue(descriptor_open(*kept_descriptor) and lease_locked(kept), "only unowned leases close")

        self.seed()
        carried()

        # Also exercise the per-entry rename path (retained profile -> leases/ renamed directly, then pointers.json).
        self.old = self.product / "5.4/config" / state_paths.STATE_FOLDER
        self.config = self.product / "5.5/config"
        self.new = self.config / state_paths.STATE_FOLDER
        self.seed(self.old)
        (self.old / "codex-profile/x").mkdir(parents=True)
        (self.old / "pointers.json").write_text(json.dumps({"work": str(self.old / "workspace")}))
        carried()
        self.assertEqual(json.loads((self.new / "pointers.json").read_text()), {"work": str(self.new / "workspace")})
        session_lease.release(bystander)
        self.assertFalse(lease_locked(kept))

    def test_first_registration_rename_after_settled_background_saves_closes_unowned_leases(self):
        """The first registration's carry-over renames the earlier version's folder after two chats there streamed
        background saves, settled before it: one closed (``session_lease.release``, as ``Controller.close`` on
        disable) and the last the journal daemon dispatched, one dropped unclosed in a cycle. The real
        ``angelo_agent.register()`` path, under the NTFS rename rule, finishes and leaves no lease open. Coverage
        limits: ``serve_last`` counts a synchronous-fallback drain as a dispatch, and the direct
        ``release_for_migration`` check above can also pass by garbage collection alone when the lease closer
        releases first (the closer is not gated before ``_guard``), and since chat B is released before the
        migration and chat A's descriptor is the one checked, a daemon retaining its last writer can still pass."""
        self.gc_disabled()

        # A still-live store's lease is preserved by release_for_migration(); only unowned leases close.
        self.seed()
        drop_in_cycle(self.old)
        dropped = lease_descriptors(self.old)
        self.assertTrue(dropped)
        live_keep = SessionStore(self.old, str(uuid.uuid4()))
        live_keep.save(live_keep.new("claude_subscription"))
        live_lease = session_lease.lease_path(live_keep.path)
        live = lease_descriptors(self.old)[live_lease]
        session_lease.release_for_migration()
        self.assertEqual([lease for lease, held in dropped.items() if descriptor_open(*held)], [])
        self.assertTrue(descriptor_open(*live) and lease_locked(live_lease))
        session_lease.release(live_keep)
        self.assertFalse(descriptor_open(*live) or lease_locked(live_lease))
        del live_keep

        # Two real chats streaming non-barrier background group-commit saves in the earlier version's folder.
        chat_a = SessionStore(self.old, str(uuid.uuid4()), async_commit=True)
        chat_b = SessionStore(self.old, str(uuid.uuid4()), async_commit=True)
        self.released_at_cleanup(chat_a, chat_b)
        state_a = chat_a.new("claude_subscription")
        state_b = chat_b.new("claude_subscription")
        with patch.object(sessions_module, "VERIFY_JOURNAL", False):
            chat_a.save(state_a, barrier=True)
            chat_b.save(state_b, barrier=True)
        self.stream((chat_a, state_a), (chat_b, state_b))
        chat_a.flush()
        chat_b.flush()
        # The daemon's last dispatch is chat_b's, by name (a writer the daemon keeps would keep its lease).
        serve_last(chat_b, state_b)
        abandoned = lease_descriptors(self.old)[session_lease.lease_path(chat_a.path)]
        self.assertTrue(descriptor_open(*abandoned))
        session_lease.release(chat_b)
        cycle = [chat_a, chat_b]
        cycle.append(cycle)
        del chat_a, chat_b, cycle, state_a, state_b
        self.assertTrue(descriptor_open(*abandoned), "chat_a is dropped in a cycle, its lease still open")

        calls = []
        with self.addon_with_real_migrations(calls) as addon:
            watched = lease_descriptors(self.old)
            with patch.object(folder_moves, "move_entry", ntfs_rename(folder_moves.move_entry, watched)):
                self.bounded(addon.register, "angelo_agent.register() during migration lease cleanup")
            self.assertIsNotNone(carry.last_result)
            self.assertEqual(carry.last_result.status, "migrated", carry.last_result.message)
            self.assertIn("ui.register", calls)
        self.assertFalse(descriptor_open(*abandoned))
        self.assertEqual([lease for lease in lease_files(self.new) if lease_locked(lease)], [])
        session_group_commit.flush_all()

    def test_a_second_registration_with_no_work_never_flushes_or_sweeps(self):
        """Disable and re-enable (register, unregister, register) with automatic GC on while two chats stream
        background saves and one of them is dropped in a cycle: the second registration has nothing to move, so it
        never calls ``flush_all()`` (a finalizer waiting on ``_by_path_lock`` deadlocked it there) nor the
        pre-rename sweep. Known limit: coverage of a queued B write reacquiring after explicit release is
        timing-dependent."""
        was_enabled = gc.isenabled()
        gc.enable()
        self.addCleanup(lambda: None if was_enabled else gc.disable())
        self.seed()   # The first registration moves an earlier version's state: its one sweep.
        sweeps, flushes, calls = [], [], []
        real_sweep = session_lease.release_for_migration

        def sweep():
            sweeps.append(threading.current_thread().name)
            return real_sweep()

        def refused_flush(*args, **kwargs):
            flushes.append(threading.current_thread().name)
            raise AssertionError("flush_all() was called during a registration")

        with self.addon_with_real_migrations(calls) as addon, \
                patch.object(session_lease, "release_for_migration", sweep):
            self.bounded(addon.register, "the first registration")
            self.assertEqual(carry.last_result.status, "migrated", carry.last_result.message)
            self.assertEqual(len(sweeps), 1)

            # This version's chats stream background saves; the add-on is disabled with work still queued.
            chat_a = SessionStore(self.new, str(uuid.uuid4()), async_commit=True)
            chat_b = SessionStore(self.new, str(uuid.uuid4()), async_commit=True)
            self.released_at_cleanup(chat_a, chat_b)
            state_a = chat_a.new("claude_subscription")
            state_b = chat_b.new("claude_subscription")
            with patch.object(sessions_module, "VERIFY_JOURNAL", False):
                chat_a.save(state_a, barrier=True)
                chat_b.save(state_b, barrier=True)
            self.stream((chat_a, state_a), (chat_b, state_b))
            self.bounded(addon.unregister, "the add-on's unregister()")
            session_lease.release(chat_b)
            cycle = [chat_a, chat_b]
            cycle.append(cycle)
            del chat_a, chat_b, cycle

            with patch.object(session_group_commit, "flush_all", refused_flush), \
                    patch.object(session_journal, "flush_all", refused_flush):
                self.bounded(addon.register, "the second registration")
            self.assertEqual(flushes, [], "a registration with nothing to move never flushes the journals")
            self.assertEqual(len(sweeps), 1, "a registration with nothing to move never sweeps leases")
            self.assertEqual(carry.last_result.status, "migrated", "the session keeps its first result")
            self.assertEqual(calls.count("ui.register"), 2)
        gc.collect()
        session_group_commit.flush_all()

    def test_release_for_migration_runs_only_when_a_rename_actually_happens(self):
        """Normal no-work, isolated, and deferred launches never run the migration GC/lease sweep."""
        from angelo_agent import data_migration, state_migration

        calls = []
        real_release = session_lease.release_for_migration

        def counted():
            calls.append(1)
            return real_release()

        with patch.object(session_lease, "release_for_migration", counted):
            self.assertEqual(carry.carry_over(self.config, environ={"ANGELO_STATE_DIR": str(self.new)}).status, "isolated")
            self.assertEqual(carry.carry_over(self.config, environ={}, others_running=lambda: False).status, "nothing")
            self.assertEqual(data_migration.migrate_legacy_data(environ={"ANGELO_CONNECTIONS_DIR": str(self.new)}).status, "isolated")
            self.assertEqual(state_migration.migrate_state_folder(self.config, environ={"ANGELO_STATE_DIR": str(self.new)}).status, "isolated")
            self.assertEqual(state_migration.migrate_state_folder(self.config, environ={}).status, "nothing")
            self.assertEqual(calls, [])

            self.seed()
            self.assertEqual(carry.carry_over(self.config, environ={}, others_running=lambda: True).status, carry.DEFERRED)
            self.assertEqual(calls, [])

            self.assertEqual(carry.carry_over(self.config, environ={}, others_running=lambda: False).status, "migrated")
            self.assertEqual(len(calls), 1)

            self.assertEqual(carry.carry_over(self.config, environ={}, others_running=lambda: False).status, "nothing")
            self.assertEqual(len(calls), 1)

    # Beside the move ---------------------------------------------------------------------------------------------

    def test_the_settings_copy_leaves_the_state_and_its_records_out(self):
        self.seed()
        (self.old_config / state_paths.CARRY_OVER_RECORD).write_text("{}")
        (self.old_config / carry.LOCK).write_text("")
        (self.old_config / "startup.blend").write_bytes(b"BLENDER startup")
        # A Vulkan start that failed with the earlier version's build and driver says nothing about this one.
        (self.old_config / settings_import.GPU_STARTUP_RECORD).write_text("vulkan failed\n")
        (self.old.parent.parent / settings_import.BACKUP_FOLDER).mkdir()
        (self.old.parent.parent / "scripts/addons").mkdir(parents=True)
        # A relink a crash stopped: its twin reaches the state too, and is no setting either.
        twin = carry.links.twin_of(self.old)
        twin.symlink_to(self.old, target_is_directory=True)
        target = Path(self.temp.name) / "copy"
        root = self.old.parent.parent
        shutil.copytree(root, target, symlinks=True, ignore=settings_import.previous_ignore(root))
        self.assertEqual(sorted(p.name for p in (target / "config").iterdir()), ["startup.blend", "userpref.blend"])
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["config", "scripts"])

    def test_earlier_state_folders_name_every_place_the_state_lived(self):
        (self.product / "5.1").mkdir(parents=True)
        (self.product / "5.2").mkdir(parents=True)
        (self.product / "6.0").mkdir(parents=True)
        self.config.mkdir(parents=True)
        moved = Path(self.temp.name).resolve() / "moved/from/angelo-agent"   # A full path on every platform.
        (self.config / state_paths.CARRY_OVER_RECORD).write_text(json.dumps(
            {"status": "done", "from": str(moved), "into": str(self.new), "at": 5.0, "chats": ["c1"]}))
        found = state_paths.earlier_state_folders(self.new, {})
        self.assertEqual(found, [self.config / "toonlab-agent",   # This version's pre-rename folder first.
                                 moved, moved.parent / "toonlab-agent",
                                 self.old, self.old_config / "toonlab-agent",
                                 self.product / "5.1/config/angelo-agent", self.product / "5.1/config/toonlab-agent"])
        self.assertEqual(state_paths.carried_chats(self.new), {"c1": 5.0})
        self.assertEqual(state_paths.earlier_state_folders(self.new, {"ANGELO_STATE_DIR": "/x"}), [])


class UpdateNoticeTests(unittest.TestCase):
    """The first launch's one notice (``version_carry_over_ui.notice_text``) for every outcome."""

    def setUp(self):
        bpy = type(sys)("bpy")
        bpy.context = type("Context", (), {"preferences": None})()
        bpy.app = type("App", (), {"handlers": type("Handlers", (), {"exit_pre": [], "persistent": staticmethod(
            lambda function: function)})()})()
        patcher = patch.dict(sys.modules, {"bpy": bpy, "addon_utils": type(sys)("addon_utils")})
        patcher.start()
        self.addCleanup(patcher.stop)
        sys.path.insert(0, str(ROOT / "scripts/modules"))
        for name in ("angelo_agent.version_carry_over_ui", "angelo_agent.settings_import_apply"):
            sys.modules.pop(name, None)
            self.addCleanup(sys.modules.pop, name, None)
        from angelo_agent import version_carry_over_ui
        self.ui = version_carry_over_ui
        patch.object(carry, "last_kept_folder", None).start()
        self.addCleanup(patch.stopall)

    def notice(self, status, outcome=None):
        return self.ui.notice_text(folder_moves.MigrationResult(status, "details"), outcome)

    def test_each_outcome_says_what_happened(self):
        imported = {"app": "Angelo", "version": "5.2", "failed": [], "errors": []}
        icon, title, body, calm = self.notice("migrated", imported)
        self.assertEqual((icon, calm), ("check", True))
        self.assertIn("is ready", title)
        self.assertEqual(body, self.ui.READY_ALL)
        self.assertEqual(self.notice("migrated")[2], self.ui.READY_CHATS)
        self.assertEqual(self.notice("nothing", imported)[2], self.ui.READY_SETTINGS)
        self.assertIsNone(self.notice("nothing"), "a launch with nothing to bring says nothing")
        self.assertIsNone(self.notice("isolated"))
        self.assertEqual(self.notice(carry.DEFERRED, imported)[1:3], (self.ui.WAITING_TITLE, self.ui.WAITING_BODY))
        self.assertEqual(self.notice("failed")[1:3], (self.ui.STOPPED_TITLE, self.ui.STOPPED_BODY))
        self.assertEqual(self.notice("migrated", dict(imported, exception="boom"))[0], "alert")

    def test_kept_items_and_add_ons_that_did_not_load_are_named(self):
        carry.last_kept_folder = "kept-from-5.2"
        icon, _title, body, calm = self.notice("migrated", {"failed": ["Broken Tool"], "errors": []})
        self.assertEqual((icon, calm), ("alert", False))
        self.assertIn("kept-from-5.2", body)
        self.assertIn("Broken Tool", body)


if __name__ == "__main__":
    unittest.main()
