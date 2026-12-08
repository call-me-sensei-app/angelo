# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ordered background group-commit session journal tests (`session_journal.GroupCommitWriter`).

Verifies:
- Rapid non-barrier appends coalesce into fewer fsync batches while preserving exact FIFO seq order.
- Synchronous flush guarantees before barrier saves, compact, leave, compact_if_due, load, and read.
- Full preservation of JournalTaken, flock, torn-tail recovery, and journal_left on write failure.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login (provider_isolation.py).

import json
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import session_journal, sessions  # noqa: E402
from angelo_agent.invocations import reserve_invocation  # noqa: E402
from angelo_agent.session_journal import JournalTaken  # noqa: E402
from angelo_agent.sessions import SessionStore  # noqa: E402


def make_row(index):
    return {"role": "user", "text": f"edit-{index}"}


class GroupCommitJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="angelo-gc-journal-")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.store = SessionStore(self.directory, str(uuid.uuid4()), async_commit=True)
        self.state = self.store.new("claude_subscription")

    def test_coalesces_rapid_non_barrier_appends_and_preserves_order(self):
        with patch.object(sessions, "VERIFY_JOURNAL", False):
            self.store.save(self.state, barrier=True)
            fsync_calls = []
            real_fsync = os.fsync

            def counted_fsync(fd):
                fsync_calls.append(fd)
                return real_fsync(fd)

            with patch.object(session_journal.os, "fsync", counted_fsync):
                for idx in range(60):
                    self.state["messages"].append(make_row(idx))
                    self.store.save(self.state, barrier=False)
                self.store.flush()

        # Coalescing reduces fsync calls well below the 60 appended records.
        self.assertGreater(len(fsync_calls), 0)
        self.assertLess(len(fsync_calls), 60)
        lines = self.store.path.read_bytes().splitlines()
        self.assertEqual(len(lines), 61)
        self.assertEqual([json.loads(line)["seq"] for line in lines[1:]], list(range(1, 61)))

        restored = SessionStore(self.directory, self.state["id"]).load()
        self.assertEqual(len(restored["messages"]), 60)
        self.assertEqual([m["text"] for m in restored["messages"]], [f"edit-{i}" for i in range(60)])

    def test_read_and_compact_and_barrier_save_flush_synchronously(self):
        with patch.object(sessions, "VERIFY_JOURNAL", False):
            self.store.save(self.state, barrier=True)
            for idx in range(10):
                self.state["messages"].append(make_row(idx))
                self.store.save(self.state, barrier=False)

            # session_journal.read() flushes pending group commits for that path.
            raw, info = session_journal.read(self.store.path)
            self.assertEqual(len(raw["messages"]), 10)
            self.assertEqual(info.records, 10)

            # Barrier save flushes prior non-barrier records first and syncs itself.
            self.state["messages"].append(make_row(10))
            self.store.save(self.state, barrier=False)
            self.state["messages"].append(make_row(11))
            self.store.save(self.state, barrier=True)
            self.assertEqual(len(self.store.path.read_bytes().splitlines()), 13)

            # Compact flushes and rewrites into a single base line readable by json.loads.
            self.state["messages"].append(make_row(12))
            self.store.save(self.state, barrier=False)
            self.store.compact(self.state)
            whole = json.loads(self.store.path.read_text(encoding="utf-8"))
            self.assertEqual(len(whole["messages"]), 13)

    def test_preserves_journal_taken_when_external_writer_modifies_file(self):
        with patch.object(sessions, "VERIFY_JOURNAL", False):
            self.store.save(self.state, barrier=True)
            self.state["messages"].append(make_row(0))
            self.store.save(self.state, barrier=False)
            self.store.flush()

            # Simulate another writer replacing the chat file on disk.
            other = json.loads(self.store.path.read_bytes().splitlines()[0])
            other["messages"].append({"role": "user", "text": "external-writer"})
            self.store.path.write_text(json.dumps(other) + "\n", encoding="utf-8")

            self.state["messages"].append(make_row(1))
            self.store.save(self.state, barrier=False)
            with self.assertRaises(JournalTaken):
                self.store.save(self.state, barrier=True)

            # External writer's content was NOT overwritten.
            disk = session_journal.read(self.store.path)[0]
            self.assertEqual(disk["messages"][-1]["text"], "external-writer")

    def test_torn_tail_after_group_commit_batch_recovers_cleanly(self):
        with patch.object(sessions, "VERIFY_JOURNAL", False):
            self.store.save(self.state, barrier=True)
            for idx in range(8):
                key = f"{self.state['id']}/call-{idx}"
                reserve_invocation(self.state, key, f"{idx:064x}", "('doc', 1)")
                self.state["messages"].append(make_row(idx))
                self.store.save(self.state, barrier=False)
            self.store.flush()

            data = self.store.path.read_bytes()
            self.store.path.write_bytes(data[:-7])  # Tear the final record line.
            raw, info = session_journal.read(self.store.path)
            self.assertTrue(info.torn)
            self.assertEqual(info.records, 7)
            self.assertEqual(len(raw["messages"]), 7)
            restored = SessionStore(self.directory, self.state["id"]).load()
            self.assertFalse(restored["invocations"]["closed"])

    def test_no_change_barrier_after_async_append_does_not_double_crc(self):
        with patch.object(sessions, "VERIFY_JOURNAL", False):
            self.store.save(self.state, barrier=True)
            self.state["messages"].append(make_row(0))
            self.store.save(self.state, barrier=False)
            self.store._writer._group_commit.wait_idle()
            # No-change barrier save flushes the completed async batch without folding its CRC twice.
            self.store.save(self.state, barrier=True)
            expected_crc = self.store._writer._crc_now()
            self.assertEqual(self.store._writer.crc, expected_crc)
            # Touch metadata (mtime) and force a rewrite: must match CRC instead of falsely raising JournalTaken.
            os.utime(self.store.path, (1, 1))
            self.store.compact(self.state)
            self.assertEqual(self.store.last_write, "rewrite")

    def test_interior_torn_batch_line_recovers_non_barrier_and_closes_on_ledger_tail(self):
        with patch.object(sessions, "VERIFY_JOURNAL", False):
            self.store.save(self.state, barrier=True)
            for idx in range(4):
                self.state["messages"].append(make_row(idx))
                self.store.save(self.state, barrier=False)
            self.store.flush()
            lines = self.store.path.read_bytes().split(b"\n")
            # Interior malformed JSON in a non-barrier batch (no ledger records after it): recovers as torn tail.
            torn_json = b"\n".join(lines[:2] + [b'{"seq": 2, "rows": {broken'] + lines[3:])
            self.store.path.write_bytes(torn_json)
            raw, info = session_journal.read(self.store.path)
            self.assertTrue(info.torn)
            self.assertEqual(info.records, 1)
            self.assertEqual(len(raw["messages"]), 1)
            restored = SessionStore(self.directory, self.state["id"]).load()
            self.assertFalse(restored["invocations"]["closed"])

            # Interior non-UTF-8 byte in a non-barrier batch: recovers as torn tail too.
            torn_utf8 = b"\n".join(lines[:2] + [b'{"seq": 2, "rows": "\xff\xfe"}'] + lines[3:])
            self.store.path.write_bytes(torn_utf8)
            raw, info = session_journal.read(self.store.path)
            self.assertTrue(info.torn)
            self.assertEqual(info.records, 1)

            # Interior malformed line followed by a ledger record MUST still fail closed (ValueError).
            ledger_tail = json.dumps({"seq": 4, "ledger": {"add": [[f"{self.state['id']}/c1", {}]]}}).encode("utf-8")
            corrupt_ledger = b"\n".join(lines[:2] + [b'{"seq": 2, broken'] + [ledger_tail, b""])
            self.store.path.write_bytes(corrupt_ledger)
            with self.assertRaises(ValueError):
                session_journal.read(self.store.path)

    def test_stale_async_error_does_not_abort_compact_leave_or_barrier_recovery(self):
        with patch.object(sessions, "VERIFY_JOURNAL", False):
            self.store.save(self.state, barrier=True)
            real_append = session_journal.append

            def fail_once(path, identity, data):
                err = OSError(28, "No space left on device")
                err.journal_left = (self.store._writer.expected, True)
                raise err

            with patch.object(session_journal, "append", side_effect=fail_once):
                self.state["messages"].append(make_row(0))
                self.store.save(self.state, barrier=False)
                self.store._writer._group_commit.wait_idle()

            # Disk recovered: barrier save, compact, and leave must all succeed via recovery rewrite.
            self.state["messages"].append(make_row(1))
            self.store.save(self.state, barrier=True)
            self.assertEqual(self.store.last_write, "rewrite")
            self.assertEqual(len(session_journal.read(self.store.path)[0]["messages"]), 2)

            with patch.object(session_journal, "append", side_effect=fail_once):
                self.state["messages"].append(make_row(2))
                self.store.save(self.state, barrier=False)
                self.store._writer._group_commit.wait_idle()
            self.store.compact(self.state)
            self.assertEqual(len(session_journal.read(self.store.path)[0]["messages"]), 3)

            with patch.object(session_journal, "append", side_effect=fail_once):
                self.state["messages"].append(make_row(3))
                self.store.save(self.state, barrier=False)
                self.store._writer._group_commit.wait_idle()
            self.store.leave(self.state)
            self.assertEqual(len(session_journal.read(self.store.path)[0]["messages"]), 4)
            self.assertIsNotNone(real_append)

    def test_worker_start_failure_and_drain_exception_never_deadlock(self):
        from angelo_agent import session_group_commit
        gc = session_group_commit.GroupCommitWriter(self.store.path)
        with patch.object(session_group_commit, "_schedule", side_effect=RuntimeError("thread cap")):
            with self.assertRaises(RuntimeError):
                gc.enqueue(("dev", 1, 0, 0, 0), b'{"seq": 1}\n')
        # Rollback left no stranded records, so flush returns immediately without deadlocking.
        completed, error = gc.flush(timeout=1.0)
        self.assertEqual(completed, [])
        self.assertIsNone(error)

        # Exception inside _drain_one_batch (e.g. non-bytes record failing b"".join) must not wedge _in_flight.
        with patch.object(sessions, "VERIFY_JOURNAL", False):
            self.store.save(self.state, barrier=True)
            gc2 = self.store._writer._ensure_group_commit()
            gc2.enqueue(self.store._writer._identity, object())  # Triggers TypeError inside b"".join(batch_records).
            completed2, err2 = gc2.flush(timeout=2.0)
            self.assertEqual(completed2, [])
            self.assertIsInstance(err2, TypeError)

    def test_save_if_owed_surfaces_background_failure_and_retries(self):
        from angelo_agent.controller import Controller
        from angelo_agent import tool_finalization
        with patch.object(sessions, "VERIFY_JOURNAL", False):
            controller = Controller(str(self.directory))
            self.addCleanup(controller.close)
            controller.set_document(("gc-owed", 1))
            controller.store.async_commit = True
            controller.save(barrier=True)

            def fail_async(path, identity, data):
                err = OSError(28, "No space left on device")
                err.journal_left = (controller.store._writer.expected, True)
                raise err

            with patch.object(session_journal, "append", side_effect=fail_async):
                controller.emit("message", {"role": "user", "text": "keep me"})
                controller.pump_events()
                controller._last_save -= 2.0
                tool_finalization.save_if_owed(controller, False)
                controller.store._writer._group_commit.wait_idle()

            # Next pump tick detects background write failure, marks _save_owed, sets warning, and retries once throttle allows.
            controller._last_save -= 2.0
            tool_finalization.save_if_owed(controller, False)
            self.assertEqual(controller.persistence_warning, "")
            self.assertFalse(controller._save_owed)
            disk = session_journal.read(controller.store.path)[0]
            self.assertTrue(any(m.get("text") == "keep me" for m in disk["messages"]))

    def test_invocation_admission_forces_sync_barrier_even_with_async_commit(self):
        with patch.object(sessions, "VERIFY_JOURNAL", False):
            self.store.save(self.state, barrier=True)
            key = f"{self.state['id']}/admit-1"
            reserve_invocation(self.state, key, "a" * 64, "('doc', 1)")
            # Even with barrier=False / async_commit=True, a ledger update forces synchronous write.
            self.store.save(self.state, barrier=False)
            gc = self.store._writer._group_commit
            self.assertTrue(gc is None or not gc.has_pending())
            raw, _ = session_journal.read(self.store.path)
            self.assertIn(key, raw["invocations"]["entries"])

    def test_ownership_handoff_and_release_drain_and_block_background_writes(self):
        from angelo_agent import worker_journal_owner
        from angelo_agent.worker_journal_owner import JournalReleased, OwnedSessionStore
        with patch.object(sessions, "VERIFY_JOURNAL", False):
            worker_store = OwnedSessionStore(self.directory, self.state["id"])
            worker_store.async_commit = True
            worker_store.save(self.state, barrier=True)
            self.state["messages"].append(make_row(0))
            worker_store.save(self.state, barrier=False)
            # release() drains pending async appends before setting released=True.
            worker_store.release()
            self.assertFalse(worker_store.owned)
            raw, _ = session_journal.read(worker_store.path)
            self.assertEqual(len(raw["messages"]), 1)
            with self.assertRaises(JournalReleased):
                worker_store.save(self.state, barrier=False)

            # hand_off() drains lead async writes and blocks further writes.
            sid = str(uuid.uuid4())
            lead_store = SessionStore(self.directory, sid, async_commit=True)
            lead_state = lead_store.new("claude_subscription")
            lead_store.save(lead_state, barrier=True)
            lead_state["messages"].append(make_row(7))
            lead_store.save(lead_state, barrier=False)
            worker_journal_owner.hand_off(sid, lambda: True)
            self.addCleanup(lambda: worker_journal_owner.close_answered(sid) if worker_journal_owner.hosted(sid) else None)
            raw_lead, _ = session_journal.read(lead_store.path)
            self.assertEqual(len(raw_lead["messages"]), 1)
            with self.assertRaises(session_journal.JournalHosted):
                lead_store.save(lead_state, barrier=False)


if __name__ == "__main__":
    unittest.main()
