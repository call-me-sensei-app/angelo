# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The group-commit queue's own guarantees behind ``test_native_journal_handle_release``: a dropped queue leaves the
registry without waiting for its lock, a failed result or pin leaves the queue settled, a stored error keeps no
frames, and one file has one key whichever spelling named it.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login (provider_isolation.py).

import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
import host_waits  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402
from angelo_agent import session_group_commit, session_group_registry, session_lease, sessions  # noqa: E402
from angelo_agent.sessions import SessionStore  # noqa: E402


class QueueTests(unittest.TestCase):
    """The group-commit queue's own guarantees."""

    def test_a_finalizer_that_meets_the_registry_locked_defers_its_prune(self):
        """A queue freed while this thread holds the registry's lock (a reference dropped there, or a collection an
        allocation there started) never waits for that lock: its key is swept at the next registry access."""
        registry = session_group_registry
        path = os.path.join(tempfile.gettempdir(), "angelo-never-written-%s.json" % uuid.uuid4())
        queue = session_group_commit.GroupCommitWriter(path)
        key = queue._path_key
        with registry._by_path_lock:
            del queue   # Its finalizer runs here, on the thread that holds the lock: it would hang waiting for it.
        self.assertIn(key, registry._stale)
        registry._registered()
        self.assertNotIn(key, registry._by_path)
        self.assertNotIn(key, registry._stale)

    def test_a_queue_dropped_by_its_last_reference_leaves_no_bucket(self):
        """The finalizer may run before the set drops its dead member: the bucket is judged by its live members."""
        registry = session_group_registry
        path = os.path.join(tempfile.gettempdir(), "angelo-never-written-%s.json" % uuid.uuid4())
        queue = session_group_commit.GroupCommitWriter(path)
        key = queue._path_key
        self.assertIn(key, registry._by_path)
        del queue
        registry._registered()
        self.assertNotIn(key, registry._by_path)

    def test_a_result_that_cannot_be_published_still_frees_the_batch_s_claim_and_pin(self):
        """A failure publishing a written batch's result (MemoryError) is the queue's error: the drainer still lets
        its claim and the pin go, so the queue settles and a dropped store's lease can go."""
        class Full(list):
            def append(self, item):
                raise MemoryError("no room for the result")
        folder = tempfile.TemporaryDirectory(prefix="angelo-handles-")
        self.addCleanup(folder.cleanup)
        with patch.object(sessions, "VERIFY_JOURNAL", False):
            store = SessionStore(Path(folder.name), str(uuid.uuid4()), async_commit=True)
            state = store.new("claude_subscription")
            store.save(state)
            queue = store._writer._ensure_group_commit()   # Before any record: its result can never be published.
            queue._completed = Full()
            state["messages"].append({"role": "user", "text": "written, its result lost"})
            store.save(state, barrier=False)
            self.assertTrue(queue.wait_settled(host_waits.CAP_S), "the queue stayed busy after a publishing failure")
        self.assertIsInstance(queue._error, MemoryError)
        self.assertIsNone(queue._pin)
        self.assertFalse(queue._in_flight)
        queue._completed = []
        key = session_group_commit._path_key(folder.name)
        del store, state, queue

        def lease_open():
            with session_lease._guard:
                return any(session_group_commit.under(lock.key, key) for lock in session_lease._held.values())
        host_waits.until(lambda: not lease_open(), what="the dropped store's lease to be closed")

    def test_a_pin_that_cannot_be_made_leaves_the_queue_as_it_was(self):
        def refused():
            raise MemoryError("no room for the pin")
        queue = session_group_commit.GroupCommitWriter(os.path.join(tempfile.gettempdir(), "never-written.json"))
        queue._check_owner = refused
        with self.assertRaises(MemoryError):
            queue.enqueue(None, b"{}\n")
        self.assertEqual((list(queue._queue), queue.queued_seq, queue._pin, queue._disk_identity), ([], 0, None, None))

    def test_an_error_kept_for_a_later_save_holds_no_frames_through_cause_or_context(self):
        def cause():
            raise ValueError("cause")

        def raised():   # A cause (ValueError) and a different context (KeyError), each raised: each has frames.
            try:
                raise KeyError("context")
            except KeyError:
                try:
                    cause()
                except ValueError as caught:
                    first = caught
                raise OSError("the write") from first
        try:
            raised()
        except OSError as error:
            error.journal_left = ("identity", True)
            chain = (error, error.__cause__, error.__context__)
            self.assertIsInstance(chain[1], ValueError)
            self.assertIsInstance(chain[2], KeyError)
            self.assertTrue(all(link.__traceback__ is not None for link in chain))
            kept = session_group_commit._detached(error)
            self.assertIs(kept, error)
        self.assertEqual(kept.journal_left, ("identity", True))
        for link in (kept, kept.__cause__, kept.__context__):
            self.assertIsNone(link.__traceback__)


class PathKeyTests(unittest.TestCase):
    """One file has one key whichever spelling named it (``session_group_commit.plain``, ``under``)."""

    def test_windows_extended_prefixes(self):
        plain = session_group_commit.plain
        self.assertEqual(plain("\\\\?\\C:\\Users\\a\\angelo-agent"), "C:\\Users\\a\\angelo-agent")
        self.assertEqual(plain("\\\\?\\UNC\\server\\share\\x"), "\\\\server\\share\\x")
        self.assertEqual(plain("\\\\?\\unc\\server\\share\\x"), "\\\\server\\share\\x")
        guid = "\\\\?\\Volume{0b1f9e2a-0000-0000-0000-100000000000}\\x"
        self.assertEqual(plain(guid), guid)   # Its only spelling: never made a relative name.
        self.assertEqual(plain("C:\\plain"), "C:\\plain")

    def test_a_sibling_with_the_same_prefix_is_not_inside(self):
        under = session_group_commit.under
        root = os.path.join(os.sep, "a", "angelo-agent")
        self.assertTrue(under(os.path.join(root, "leases", "x.lease"), root))
        self.assertTrue(under(root, root))
        self.assertFalse(under(root + "-old" + os.sep + "x", root))

    @unittest.skipUnless(os.name == "nt", environment_skip("Windows' extended-length paths exist only there"))
    def test_both_spellings_of_one_folder_have_one_key(self):
        with tempfile.TemporaryDirectory() as folder:
            key = session_group_commit._path_key
            self.assertEqual(key("\\\\?\\" + os.path.abspath(folder)), key(folder))


if __name__ == "__main__":
    unittest.main()
