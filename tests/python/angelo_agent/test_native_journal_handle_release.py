# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No chat file of this process is open in a state folder while it moves, and a dropped store holds none at all.

A chat's lease (``session_lease``) is an open, locked file in the state folder. On Windows an open file refuses a
rename of every folder it is in, so carrying an earlier version's state over failed with "Access is denied" on
``angelo-agent\\leases`` (2.3.0's R0 VM CI on Windows: version_carry_over, version_return, carry_over_unfinished,
state_migration, user_folder_migration): the store and its writer held each other (the owner check, a bound
method), and the background group-commit queue held its writer's, its worker keeping the last queue in a local, so
a dropped store's lease waited for a garbage collection.

Two guarantees, each tested here with the cyclic collector off and a real folder rename (which Windows refuses
while any file in it is open; elsewhere the lease and reference checks prove the same):

* a dropped store frees its writer and lease by count, at once: no cycle, no queue and no stored error holds them;
  records it queued are written first, under its lease;
* a move (``folder_moves.move_all``, ``version_carry_over``) runs inside ``session_lease.moving``: every queued
  record under the folders is written first (a batch being written finishes), then the move goes only when no
  lease of this process is held there; a live store's lease is never closed under it, the move is refused
  (EBUSY) instead, as it is when a write is still going at the deadline, and nothing moves.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login (provider_isolation.py).

import errno
import gc
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
import weakref
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
import host_waits  # noqa: E402
from angelo_agent import (folder_moves, session_group_commit, session_group_registry, session_journal,  # noqa: E402
                          session_lease, sessions)
from angelo_agent.sessions import SessionStore  # noqa: E402
from angelo_agent.worker_journal_owner import OwnedSessionStore  # noqa: E402

WORKER = "AngeloJournalGroupCommit"
# Run by a second process: tries the lease's OS lock without waiting, prints "taken" (then lets it go) or "held".
TAKE = """import os, sys
lease, at = sys.argv[1], int(sys.argv[2])
descriptor = os.open(lease, os.O_RDWR | getattr(os, "O_BINARY", 0))
try:
    if os.name == "nt":
        import msvcrt
        os.lseek(descriptor, at, os.SEEK_SET)
        try:
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        except OSError:
            print("held")
        else:
            os.lseek(descriptor, at, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            print("taken")
    else:
        import fcntl
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("held")
        else:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            print("taken")
finally:
    os.close(descriptor)
"""


def another_process_locks(lease):
    """"taken" when a second process can take ``lease``'s OS lock now, "held" when an open descriptor holds it."""
    done = subprocess.run([sys.executable, "-I", "-c", TAKE, str(lease), str(session_lease._LOCK_AT)],
                          capture_output=True, text=True, timeout=host_waits.CAP_S)
    if done.returncode:
        raise AssertionError(done.stderr[-2000:])
    return done.stdout.strip()


class StateFolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="angelo-handles-")
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / "5.2" / "angelo-agent"
        self.folder.mkdir(parents=True)
        self.current = Path(self.temp.name) / "5.3" / "angelo-agent"
        if gc.isenabled():
            gc.disable()
            self.addCleanup(gc.enable)
        self.addCleanup(gc.collect)

    def gate_closer(self):
        """The lease closer's next release waits for ``gate`` (``closing`` set when it reaches it)."""
        gate, closing = threading.Event(), threading.Event()
        real = session_lease._release_locked

        def gated(identity, lock):
            if threading.current_thread().name == "AngeloLeaseCloser":
                closing.set()
                gate.wait(host_waits.CAP_S)
            return real(identity, lock)
        session_lease._release_locked = gated
        self.addCleanup(setattr, session_lease, "_release_locked", real)
        self.addCleanup(gate.set)
        return gate, closing

    def held(self):
        """Leases this process holds in the test's earlier folder."""
        root = session_group_commit._path_key(self.folder)
        with session_lease._guard:
            return sum(session_group_commit.under(lock.key, root) for lock in session_lease._held.values())

    def background(self):
        """Saves with ``barrier=False`` go to the group-commit queue (the host runner verifies every save, which
        writes it at once)."""
        verify = patch.object(sessions, "VERIFY_JOURNAL", False)
        verify.start()
        self.addCleanup(verify.stop)

    def gate_worker_writes(self):
        """The worker's next batch stops with its chat file open, after the open (``entered``), until ``gate``."""
        gate, entered = threading.Event(), threading.Event()
        real = session_journal._write_all

        def held_write(fd, data):
            if threading.current_thread().name == WORKER:
                entered.set()
                gate.wait(host_waits.CAP_S)
            return real(fd, data)
        session_journal._write_all = held_write
        self.addCleanup(setattr, session_journal, "_write_all", real)
        self.addCleanup(gate.set)
        return gate, entered

    def note_settling(self):
        """Set once a move waits for a queue (``GroupCommitWriter.wait_settled``)."""
        waiting = threading.Event()
        real = session_group_commit.GroupCommitWriter.wait_settled

        def noted(queue, timeout):
            waiting.set()
            return real(queue, timeout)
        session_group_commit.GroupCommitWriter.wait_settled = noted
        self.addCleanup(setattr, session_group_commit.GroupCommitWriter, "wait_settled", real)
        return waiting

    def queued_store(self, text):
        """A live store with a record ``text`` on the background queue."""
        store = SessionStore(self.folder, str(uuid.uuid4()), async_commit=True)
        state = store.new("claude_subscription")
        store.save(state)
        state["messages"].append({"role": "user", "text": text})
        store.save(state, barrier=False)
        self.assertIsNotNone(store._writer._group_commit, "the record never reached the background queue")
        return store, state

    def plan(self):
        return [(entry, self.current / entry.name) for entry in sorted(self.folder.iterdir())]

    def assert_moved(self):
        folder_moves.move_all(self.plan(), self.current)   # On Windows: refused while a file in it is open.
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertTrue((self.current / "sessions").is_dir())

    # -- a dropped store holds nothing ---------------------------------------------------------------------------

    def test_a_dropped_synchronous_store_frees_its_writer_and_lease_by_count(self):
        store = SessionStore(self.folder, str(uuid.uuid4()))
        store.save(store.new("claude_subscription"))
        self.assertEqual(self.held(), 1)
        writer = weakref.ref(store._writer)
        del store
        self.assertIsNone(writer(), "the chat's writer outlived its store (a reference cycle)")
        # Its finalizer hands the share to the lease closer, which releases it at once (never on this thread).
        host_waits.until(lambda: self.held() == 0, what="the dropped store's lease to be closed")
        self.assert_moved()

    def test_a_closed_chat_s_lease_is_released_before_its_close_returns(self):
        """``session_lease.release`` (a chat closed, ``Controller.close``) never waits for the closer: a second Angelo
        may take the chat the moment it is closed here."""
        gate, _closing = self.gate_closer()   # The closer releases nothing meanwhile.
        store = SessionStore(self.folder, str(uuid.uuid4()))
        store.save(store.new("claude_subscription"))
        lease = session_lease.lease_path(store.path)
        self.assertEqual(another_process_locks(lease), "held", "the open chat's lease was not held")
        session_lease.release(store)
        self.assertEqual(self.held(), 0, "the closed chat's lease waited for the closer")
        # The OS lock itself, as another Angelo sees it: never only this process's table.
        self.assertEqual(another_process_locks(lease), "taken", "the closed chat's descriptor still holds the lock")
        gate.set()
        del store

    def test_a_dropped_store_with_background_records_frees_them_once_written(self):
        self.background()
        store, state = self.queued_store("written in the background")
        queue, writer, path = store._writer._group_commit, weakref.ref(store._writer), store.path
        store.flush()
        self.assertGreater(queue.records_committed, 0)
        del store, state, queue
        host_waits.until(lambda: writer() is None and self.held() == 0,
                         what="the writer and its lease to go once its queue was written")
        self.assertIn(b"written in the background", path.read_bytes())
        self.assert_moved()

    def test_records_queued_as_the_store_is_dropped_are_written_under_its_lease_then_freed(self):
        self.background()
        gate, entered = self.gate_worker_writes()
        store, state = self.queued_store("queued as the store goes")
        path, writer = store.path, weakref.ref(store._writer)
        del store, state
        self.assertTrue(entered.wait(host_waits.CAP_S), "the background batch never started")
        self.assertIsNotNone(writer(), "a writer with records still to write was freed before writing them")
        self.assertEqual(self.held(), 1, "the lease went before the queued records were written")
        gate.set()
        host_waits.until(lambda: writer() is None and self.held() == 0, what="the writer to go once written")
        self.assertIn(b"queued as the store goes", path.read_bytes())

    def test_a_failed_background_batch_keeps_no_writer_alive(self):
        """Its error stays for the store to raise, without the frames that held the writer (and its lease)."""
        self.background()
        real = session_journal.append

        def refused(path, identity, data):
            if threading.current_thread().name == WORKER:
                raise session_journal.FileChanged("changed by another writer")
            return real(path, identity, data)
        with patch.object(session_journal, "append", refused):
            store, state = self.queued_store("never written")
            path, queue = store.path, store._writer._group_commit
            writer = weakref.ref(store._writer)
            self.assertTrue(queue.wait_settled(host_waits.CAP_S))
        self.assertIsInstance(queue._error, session_journal.FileChanged)
        self.assertIsNone(queue._error.__traceback__)
        del store, state, queue
        host_waits.until(lambda: writer() is None and self.held() == 0,
                         what="the writer and its lease to go after its batch failed")
        self.assertTrue(path.exists())

    def test_a_workers_store_frees_its_writer_by_count(self):
        store = OwnedSessionStore(self.folder, str(uuid.uuid4()))
        store.save(store.new("claude_subscription"))
        writer = weakref.ref(store._writer)
        del store
        self.assertIsNone(writer(), "a worker's store and its writer kept each other alive")

    # -- a move: queued writes settle, then it goes only with no lease of this process there, or it refuses -----

    def test_a_live_store_s_folder_is_not_moved_and_nothing_moves(self):
        """Its lease is never closed under it (another Angelo could take the chat mid-save): the move refuses."""
        store = SessionStore(self.folder, str(uuid.uuid4()))
        store.save(store.new("claude_subscription"))
        before = sorted(entry.name for entry in self.folder.iterdir())
        self.assertIn("leases", before)
        with self.assertRaises(OSError) as refused:
            folder_moves.move_all(self.plan(), self.current)
        self.assertEqual(refused.exception.errno, errno.EBUSY)
        self.assertEqual(refused.exception.moved, ())
        self.assertEqual(sorted(entry.name for entry in self.folder.iterdir()), before)
        self.assertEqual(self.held(), 1, "a refused move closed a live store's lease")
        session_lease.release(store)   # The chat closed here (``Controller.close``): the move goes.
        self.assert_moved()
        del store

    def test_a_batch_being_written_finishes_before_its_folder_moves(self):
        """Held out: the worker is mid-write, its file open, when the move starts; the store that queued it was
        dropped. The move waits for the batch, the writer and its lease go with it, then the folder moves."""
        self.background()
        gate, entered = self.gate_worker_writes()
        store, state = self.queued_store("written while the move waits")
        name = store.path.name
        del store, state
        self.assertTrue(entered.wait(host_waits.CAP_S), "the background batch never started")
        self.assertEqual(self.held(), 1)
        waiting = self.note_settling()
        opener = threading.Thread(target=lambda: waiting.wait(host_waits.CAP_S) and gate.set())
        opener.start()
        self.addCleanup(opener.join)
        self.assert_moved()
        self.assertTrue(waiting.is_set(), "the move never waited for the batch")
        self.assertIn(b"written while the move waits", (self.current / "sessions" / name).read_bytes())

    def test_a_batch_still_going_at_the_deadline_refuses_the_move_and_moves_nothing(self):
        self.background()
        gate, entered = self.gate_worker_writes()
        store, state = self.queued_store("still being written")
        path = store.path
        del store, state
        self.assertTrue(entered.wait(host_waits.CAP_S))
        before = sorted(entry.name for entry in self.folder.iterdir())
        with patch.object(session_lease, "MOVE_SETTLE_S", 0.2):   # window: the deadline itself is under test
            with self.assertRaises(OSError) as refused:
                folder_moves.move_all(self.plan(), self.current)
        self.assertEqual(refused.exception.errno, errno.EBUSY)
        self.assertEqual(refused.exception.moved, ())
        self.assertEqual(sorted(entry.name for entry in self.folder.iterdir()), before)
        self.assertEqual(list(self.current.iterdir()), [])
        gate.set()
        host_waits.until(lambda: self.held() == 0, what="the dropped store's lease to go once its batch is written")
        self.assertIn(b"still being written", path.read_bytes())
        self.assert_moved()


    def test_a_lease_release_still_going_at_the_deadline_refuses_the_move(self):
        """A dropped store's lease is still being closed (a slow close on the closer thread): the move waits for the
        closer under its deadline and refuses at it, moving nothing."""
        gate, closing = self.gate_closer()
        store = SessionStore(self.folder, str(uuid.uuid4()))
        store.save(store.new("claude_subscription"))
        del store
        self.assertTrue(closing.wait(host_waits.CAP_S), "the dropped store's lease never reached the closer")
        with patch.object(session_lease, "MOVE_SETTLE_S", 0.2):   # window: the deadline itself is under test
            with self.assertRaises(OSError) as refused:
                folder_moves.move_all(self.plan(), self.current)
        self.assertEqual(refused.exception.errno, errno.EBUSY)
        self.assertEqual(refused.exception.moved, ())
        gate.set()
        host_waits.until(lambda: self.held() == 0, what="the slow close to end")
        self.assert_moved()

    def test_a_writer_finalized_during_the_move_s_own_scan_never_holds_the_move(self):
        """A store dropped while the move scans the registry (its finalizer on the move's thread): the finalizer only
        hands the share to the closer, and with the close held the move refuses, at its deadline or before it (a
        share the closer took but has not yet marked: ``session_lease.moving``'s limits), and never waits on it."""
        gate, closing = self.gate_closer()
        store = SessionStore(self.folder, str(uuid.uuid4()))
        store.save(store.new("claude_subscription"))
        victims, real = [store], session_group_registry._registered
        del store

        def scan(timeout=-1):
            victims.clear()   # The store's last reference goes here, during the move's scan.
            return real(timeout)
        with patch.object(session_group_registry, "_registered", scan), \
                patch.object(session_lease, "MOVE_SETTLE_S", 0.3):   # window: the deadline itself is under test
            with self.assertRaises(OSError) as refused:
                folder_moves.move_all(self.plan(), self.current)
        self.assertEqual(refused.exception.errno, errno.EBUSY)   # Possibly early (session_lease.moving's limits).
        self.assertTrue(closing.wait(host_waits.CAP_S), "the finalized store's lease never reached the closer")
        gate.set()
        host_waits.until(lambda: self.held() == 0, what="the held close to end")
        self.assert_moved()

    def test_a_queue_lock_held_after_the_move_starts_waiting_never_holds_it_past_its_deadline(self):
        """The move polls with timed acquisitions: a thread that takes a queue's lock after the move saw the queue busy
        cannot keep the move past its deadline. The move's sleep after its busy look waits until the contender is
        inside the lock, and one clock that stands still serves the move from its deadline's start through the
        registry's budget to the queue's polls (a pause of the host anywhere in between spends nothing), so the
        move's next look is a timed acquisition, with time left and within the move's budget, of the lock the
        contender holds (recorded): never a deadline already spent. The acquisitions themselves wait in real time."""
        self.background()
        gate, entered = self.gate_worker_writes()
        store, state = self.queued_store("in flight while the lock is held")
        self.assertTrue(entered.wait(host_waits.CAP_S))
        queue, busy_seen, holding, let_go = (store._writer._group_commit, threading.Event(), threading.Event(),
                                             threading.Event())
        mover, tries = threading.get_ident(), []

        class Recorded:   # The queue's lock, each of the mover's acquisitions noted: (timeout, contended, taken).
            def __init__(self, lock):
                self.lock = lock

            def acquire(self, blocking=True, timeout=-1):
                contended = holding.is_set()
                taken = self.lock.acquire(blocking, timeout)
                if threading.get_ident() == mover:
                    tries.append((timeout, contended, taken))
                return taken

            def release(self):
                self.lock.release()

            def __enter__(self):
                return self.acquire()

            def __exit__(self, *_exc):
                self.release()
        self.addCleanup(setattr, queue, "_lock", queue._lock)
        queue._lock = Recorded(queue._lock)

        def hold():
            busy_seen.wait(host_waits.CAP_S)
            with queue._lock:
                holding.set()
                let_go.wait(host_waits.CAP_S)
        holder = threading.Thread(target=hold)
        holder.start()
        self.addCleanup(holder.join)
        self.addCleanup(let_go.set)
        self.addCleanup(busy_seen.set)   # On a failure before the busy look: the holder is never left waiting.

        class Clock:   # session_group_commit's own time: it stands still; its poll's sleep follows a busy look.
            now = time.monotonic()

            @staticmethod
            def monotonic():
                return Clock.now

            @staticmethod
            def sleep(_seconds):
                busy_seen.set()
                holding.wait(host_waits.CAP_S)

        class MoveClock:   # The same standing clock for the move's deadline and the registry's budget; real sleeps.
            monotonic = Clock.monotonic
            sleep = staticmethod(time.sleep)
        budget = 0.5
        with patch.object(session_group_commit, "time", Clock), \
                patch.object(session_lease, "time", MoveClock), \
                patch.object(session_group_registry, "time", MoveClock), \
                patch.object(session_lease, "MOVE_SETTLE_S", budget):   # window: the deadline itself is under test
            with self.assertRaises(OSError) as refused:
                folder_moves.move_all(self.plan(), self.current)
        self.assertEqual(refused.exception.errno, errno.EBUSY)
        self.assertTrue(holding.is_set(), "the contender never took the queue's lock")
        self.assertTrue(holder.is_alive(), "the move returned only after the contender let the lock go")
        contested = [timeout for timeout, contended, taken in tries if contended and not taken]
        self.assertTrue(contested and all(0 < timeout <= budget for timeout in contested),
                        "the move never waited, with time left within its budget, for the lock the contender held: %r"
                        % tries)
        let_go.set()
        gate.set()
        store.flush()
        del store, state

    def test_a_closer_that_cannot_start_takes_no_lease(self):
        """No thread can start: the lease file is never opened (a lease no closer could release would stay open).
        The fault is the failed save's alone: the retry runs with the real closer, which stays the one closer."""
        store = SessionStore(self.folder, str(uuid.uuid4()))
        state = store.new("claude_subscription")
        session_lease._ensure_closer()   # The real closer, running before the fault (never replaced by this test).
        running = session_lease._closer
        dead = threading.Thread(target=lambda: None)   # As if the closer had ended: one must start.
        with patch.object(session_lease, "_closer", dead), \
                patch.object(threading.Thread, "start", side_effect=RuntimeError("can't start new thread")), \
                patch.object(session_lease, "_open", wraps=session_lease._open) as opened:
            with self.assertRaises(RuntimeError):
                store.save(state)
        opened.assert_not_called()
        self.assertEqual(self.held(), 0)
        self.assertIs(session_lease._closer, running)
        store.save(state)   # The lease is taken (the running closer still the one closer); released below, in place.
        self.assertEqual(self.held(), 1)
        self.assertIs(session_lease._closer, running)
        session_lease.release(store)

    def test_a_lease_being_opened_refuses_the_move(self):
        """An open of a lease file not yet registered is counted (``session_lease._opened``): never missed."""
        lease = session_lease.lease_path(self.folder / "sessions" / (str(uuid.uuid4()) + ".json"))
        (self.folder / "sessions").mkdir()
        with session_lease._opened(lease):
            with self.assertRaises(OSError) as refused:
                folder_moves.move_all(self.plan(), self.current)
        self.assertEqual(refused.exception.errno, errno.EBUSY)
        self.assert_moved()


if __name__ == "__main__":
    unittest.main()
