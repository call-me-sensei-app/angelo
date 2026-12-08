# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stop delivers what a staged program's teardown kept as the document's (AUD-PB-01 Codex r9): the delivered result
names it with partial changes possible and makes no clean-state claim, through the controller's own Stop path."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from host_waits import CAP_S  # noqa: E402  A completion wait's cap: only a hang reaches it.

import ast
import os
import subprocess
import sys
import threading
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agent_runtime_fixtures import AgentRuntimeFixture, Backend, HANDLE, program
from angelo_agent import stage_recheck, task_memory
from angelo_agent import deferred_stage_cleanup
from angelo_agent.controller import Controller, ToolDispatchBudget
from angelo_agent.program_jobs import PreviewStore, ProgramError, ProgramJob, WriterBusyError, WriterLease
from angelo_agent.program_storage import ProgramStorageMixin
from angelo_agent.sessions import SessionCollection, SessionStore


class StopReportsKeptTests(AgentRuntimeFixture, unittest.TestCase):
    def seed_verified_memory(self, c):
        c.state = task_memory.on_verified_result(
            c.state, c.document, call_id="seed-read", tool="angelo_scene_object",
            result={"success": True, "object": HANDLE, "mesh_revision": "r1", "verified": {"object_count": 1}},
            profile_id=str(c.store.directory.resolve()), object_handles=(HANDLE,))
        self.assertFalse(c.state["task_memory"]["stale"])
        self.assertEqual([h["id"] for h in c.state["task_memory"]["verified_results"][0]["object_handles"]], [HANDLE])

    def assert_verified_memory_survived(self, c):
        mem = c.state["task_memory"]
        self.assertFalse(mem["stale"])
        seed = next(e for e in mem["verified_results"] if e["id"] == "seed-read")
        self.assertFalse(seed["stale"])
        self.assertEqual([h["id"] for h in seed["object_handles"]], [HANDLE])
        self.assertEqual(seed["summary"].get("mesh_revision"), "r1")

    def stop_with(self, kept=(), *, cleanup_error="", partial=False):
        answers, call = self.enqueue()
        job = self.ready()
        real_cancel = job.cancel

        def cancel():   # The teardown (stage_recheck) kept these as the document's, or could not prove them.
            result = real_cancel()
            if kept or cleanup_error or partial:
                result.pop("scene_changed", None)
                result["partial_changes_possible"] = True
            if kept:
                result.update(document_kept=list(kept), document_kept_count=len(kept))
            if cleanup_error:
                result.update(cleanup_error=cleanup_error, cleanup_warning=True)
            return result
        with patch.object(job, "cancel", side_effect=cancel):
            self.c.stop()
        self.assertEqual(len(answers), 1)
        return answers[0]

    def test_stop_names_what_the_teardown_kept(self):
        answer = self.stop_with(["ACTION QA Adopted"])
        self.assertTrue(answer["partial_changes_possible"])
        self.assertEqual(answer["document_kept"], ["ACTION QA Adopted"])
        self.assertEqual(answer["document_kept_count"], 1)
        self.assertNotIn("scene_changed", answer)

    def test_stop_with_nothing_kept_stays_clean(self):
        answer = self.stop_with([])
        self.assertFalse(answer["partial_changes_possible"])
        self.assertIs(answer.get("scene_changed"), False)
        self.assertNotIn("document_kept", answer)

    def test_stop_with_unproven_recheck_preserves_uncertainty_without_names(self):
        answer = self.stop_with(cleanup_error="Angelo could not check whether the open file uses 5 data-blocks, so they were left in the file", partial=True)
        self.assertTrue(answer["partial_changes_possible"])
        self.assertNotIn("scene_changed", answer)
        self.assertTrue(answer["staging_cleanup_failed"])
        self.assertIn("left in the file", answer["cleanup_error"])
        self.assertNotIn("document_kept", answer)

    def test_stop_with_real_unproven_error_preserves_structured_residue_count(self):
        answers, _call = self.enqueue()
        job = self.ready()
        unproven_stage = SimpleNamespace(extras={})
        job.stage = unproven_stage

        def fail_discard(stage):
            stage_recheck.unproven(stage, RuntimeError("user_map fault"), (1, 2, 3, 4, 5))
            raise stage_recheck.unproven_error(stage)

        with patch.object(job.backend, "discard", side_effect=fail_discard):
            self.c.stop()
        self.assertEqual(len(answers), 1)
        answer = answers[0]
        self.assertTrue(answer["partial_changes_possible"])
        self.assertNotIn("scene_changed", answer)
        self.assertTrue(answer["staging_cleanup_failed"])
        self.assertEqual(answer["temporary_ids_remaining"], 5)
        self.assertIn("left in the file", answer["cleanup_error"])
        self.assertNotIn("document_kept", answer)

        # Also prove ProgramJob.cancel() itself preserves temporary_ids_remaining from the cleanup error even without stage.extras.
        backend = Backend()
        job2 = ProgramJob(backend, program(), owner="chat", previews=PreviewStore(), writer=WriterLease())
        job2.poll()
        source_stage = SimpleNamespace(extras={"cleanup_unproven": "RuntimeError: fault", "cleanup_unproven_count": 3})
        err = stage_recheck.unproven_error(source_stage)
        with patch.object(backend, "discard", side_effect=err):
            cancelled = job2.cancel()
        self.assertEqual(cancelled["temporary_ids_remaining"], 3)
        self.assertTrue(cancelled["partial_changes_possible"])
        self.assertNotIn("scene_changed", cancelled)

    def test_deferred_voice_cleanup_carries_uncertainty_and_teardown_facts(self):
        cases = (
            ("kept", ["ACTION QA Adopted"], "", None),
            ("unproven", [], "Angelo could not check data-blocks, so they were left in the file", None),
            ("suspended_then_kept", ["MESH QA Suspended", "ACTION QA Late"], "", ["MESH QA Suspended"]),
            ("clean", [], "", None),
        )
        for label, kept, cleanup_error, pre_kept in cases:
            with self.subTest(case=label):
                c = self.new_controller()
                self.seed_verified_memory(c)
                answers, call = self.enqueue(c)
                job = self.ready(c)
                if pre_kept:
                    job.stage = SimpleNamespace(extras={"document_kept": list(pre_kept)})
                real_cancel = job.cancel

                def cancel():
                    result = real_cancel()
                    if kept or cleanup_error:
                        result.pop("scene_changed", None)
                        result["partial_changes_possible"] = True
                    if kept:
                        result.update(document_kept=list(kept), document_kept_count=len(kept))
                    if cleanup_error:
                        result.update(cleanup_error=cleanup_error, cleanup_warning=True)
                    return result
                worker = threading.Thread(target=lambda: c.cancel_tools("Voice ended; no queued change was applied"))
                worker.start()
                worker.join()
                try:
                    self.assertNotIn(call.id, c.pending)
                    self.assertNotIn(call.id, c.native_jobs)
                    self.assertEqual(len(answers), 1)
                    immediate = answers[0]
                    self.assertTrue(immediate["staging_cleanup_pending"])
                    self.assertTrue(immediate["partial_changes_possible"])
                    self.assertNotIn("scene_changed", immediate)
                    self.assertNotIn("No live edits", immediate.get("note", ""))
                    if pre_kept:
                        self.assertEqual(immediate["document_kept"], pre_kept)
                        self.assertEqual(immediate["document_kept_count"], len(pre_kept))
                finally:
                    with patch.object(job, "cancel", side_effect=cancel):
                        self.pump(c)
                c.pump_events()
                stored = c.state["results"][call.id]["result"]
                activity = next(m for m in c.state["messages"] if m.get("role") == "activity" and m.get("call_id") == call.id)["result"]
                for delivered in (stored, activity):
                    self.assertFalse(delivered["staging_cleanup_pending"])
                    if kept or cleanup_error:
                        self.assertTrue(delivered["partial_changes_possible"])
                        self.assertNotIn("scene_changed", delivered)
                        self.assertTrue(delivered.get("recovery_required"))
                    else:
                        self.assertFalse(delivered["partial_changes_possible"])
                        self.assertIs(delivered.get("scene_changed"), False)
                        self.assertNotIn("recovery_required", delivered)
                    if kept:
                        self.assertEqual(delivered["document_kept"], sorted(dict.fromkeys(kept)))
                        self.assertEqual(delivered["document_kept_count"], len(kept))
                    if cleanup_error:
                        self.assertTrue(delivered["staging_cleanup_failed"])
                        self.assertIn("left in the file", delivered["cleanup_error"])
                if kept or cleanup_error:
                    self.assertTrue(c.state["task_memory"]["stale"])
                    self.assertEqual(c.state["task_memory"]["verified_results"][0]["object_handles"], [])
                    self.assertIsNotNone(c.recovery_barrier.pending)
                    self.assertTrue(c.recovery_barrier.pending["holding"])
                else:
                    self.assert_verified_memory_survived(c)
                    self.assertIsNone(c.recovery_barrier.pending)

    def test_deferred_voice_cleanup_interleaving_before_journal_write(self):
        """MUST 1 interleaving A: UI consumes deferred cleanup before the worker exits cancel_tools."""
        for label, kept in (("clean", []), ("kept", ["ACTION QA Adopted"])):
            with self.subTest(case=label):
                c = self.new_controller()
                self.seed_verified_memory(c)
                answers, call = self.enqueue(c)
                job = self.ready(c)
                c.pump_events()
                real_cancel = job.cancel

                def cancel():
                    result = real_cancel()
                    if kept:
                        result.pop("scene_changed", None)
                        result.update(partial_changes_possible=True, document_kept=list(kept), document_kept_count=len(kept))
                    return result

                paused, resume = threading.Event(), threading.Event()
                real_redact = c.redact

                def hook_redact(text):
                    if threading.current_thread() is not threading.main_thread() and not paused.is_set():
                        paused.set()
                        resume.wait(timeout=CAP_S)
                    return real_redact(text)

                with patch.object(c, "redact", side_effect=hook_redact), \
                        patch.object(job, "cancel", side_effect=cancel):
                    worker = threading.Thread(target=lambda: c.cancel_tools("Voice ended; no queued change was applied"))
                    worker.start()
                    try:
                        self.assertTrue(paused.wait(timeout=CAP_S), "worker did not reach redact pause point")
                        # UI pumps cleanup while the worker is paused mid-cancellation.
                        self.pump(c)
                        c.pump_events()
                        self.assertEqual(c._native_cleanup, [])
                    finally:
                        resume.set()
                        worker.join(timeout=CAP_S)
                c.pump_events()
                stored = c.state["results"][call.id]["result"]
                activity = next(m for m in c.state["messages"] if m.get("role") == "activity" and m.get("call_id") == call.id)["result"]
                self.assertFalse(activity["staging_cleanup_pending"])
                self.assertFalse(stored["staging_cleanup_pending"])
                for delivered in (stored, activity):
                    if kept:
                        self.assertTrue(delivered["partial_changes_possible"])
                        self.assertEqual(delivered["document_kept"], kept)
                        self.assertNotIn("scene_changed", delivered)
                    else:
                        self.assertFalse(delivered["partial_changes_possible"])
                        self.assertIs(delivered.get("scene_changed"), False)
                        self.assertNotIn("recovery_required", delivered)
                if not kept:
                    self.assert_verified_memory_survived(c)

    def test_deferred_voice_cleanup_interleaving_before_activity_emit(self):
        """MUST 1 interleaving B: UI consumes deferred cleanup after worker revocation and before any late activity emit."""
        for label, kept in (("clean", []), ("kept", ["ACTION QA Late"])):
            with self.subTest(case=label):
                c = self.new_controller()
                self.seed_verified_memory(c)
                paused, resume = threading.Event(), threading.Event()
                answers = []

                def answer_cb(res):
                    answers.append(res)
                    if threading.current_thread() is not threading.main_thread() and not paused.is_set():
                        paused.set()
                        resume.wait(timeout=CAP_S)

                _, call = self.enqueue(c, callback=answer_cb)
                job = self.ready(c)
                c.pump_events()
                real_cancel = job.cancel

                def cancel():
                    result = real_cancel()
                    if kept:
                        result.pop("scene_changed", None)
                        result.update(partial_changes_possible=True, document_kept=list(kept), document_kept_count=len(kept))
                    return result

                real_emit = c.emit

                def hook_emit(kind, data=None):
                    if (kind == "activity" and threading.current_thread() is not threading.main_thread()
                            and not paused.is_set()):
                        paused.set()
                        resume.wait(timeout=CAP_S)
                    return real_emit(kind, data)

                with patch.object(c, "emit", side_effect=hook_emit), \
                        patch.object(job, "cancel", side_effect=cancel):
                    worker = threading.Thread(target=lambda: c.cancel_tools("Voice ended; no queued change was applied"))
                    worker.start()
                    try:
                        self.assertTrue(paused.wait(timeout=CAP_S), "worker did not reach pause point")
                        self.pump(c)
                        c.pump_events()
                        self.assertEqual(c._native_cleanup, [])
                    finally:
                        resume.set()
                        worker.join(timeout=CAP_S)
                c.pump_events()
                stored = c.state["results"][call.id]["result"]
                activity = next(m for m in c.state["messages"] if m.get("role") == "activity" and m.get("call_id") == call.id)["result"]
                self.assertFalse(activity["staging_cleanup_pending"])
                self.assertFalse(stored["staging_cleanup_pending"])
                for delivered in (stored, activity):
                    if kept:
                        self.assertTrue(delivered["partial_changes_possible"])
                        self.assertEqual(delivered["document_kept"], kept)
                        self.assertNotIn("scene_changed", delivered)
                    else:
                        self.assertFalse(delivered["partial_changes_possible"])
                        self.assertIs(delivered.get("scene_changed"), False)
                        self.assertNotIn("recovery_required", delivered)
                if not kept:
                    self.assert_verified_memory_survived(c)

    def test_deferred_cleanup_retry_then_clean_succeeds(self):
        """SHOULD 2: a transient deferred job.cancel() exception followed by a clean cancel settles cleanly."""
        c = self.new_controller()
        self.seed_verified_memory(c)
        answers, call = self.enqueue(c)
        job = self.ready(c)
        c.pump_events()
        real_cancel = job.cancel
        attempts = [0]

        def flaky_cancel():
            attempts[0] += 1
            if attempts[0] == 1:
                raise RuntimeError("transient discard error")
            return real_cancel()

        worker = threading.Thread(target=lambda: c.cancel_tools("Voice ended; no queued change was applied"))
        worker.start()
        worker.join()
        with patch.object(job, "cancel", side_effect=flaky_cancel):
            self.pump(c)
            c.pump_events()
            self.assertEqual(len(c._native_cleanup), 1)
            mid_stored = c.state["results"][call.id]["result"]
            self.assertTrue(mid_stored["staging_cleanup_pending"])
            self.assertTrue(mid_stored["partial_changes_possible"])
            self.assertNotIn("scene_changed", mid_stored)
            self.pump(c)
            c.pump_events()
        self.assertEqual(c._native_cleanup, [])
        stored = c.state["results"][call.id]["result"]
        activity = next(m for m in c.state["messages"] if m.get("role") == "activity" and m.get("call_id") == call.id)["result"]
        for delivered in (stored, activity):
            self.assertFalse(delivered["staging_cleanup_pending"])
            self.assertFalse(delivered["partial_changes_possible"])
            self.assertIs(delivered.get("scene_changed"), False)
            self.assertNotIn("cleanup_pending", delivered)
            self.assertNotIn("staging_cleanup_failed", delivered)
            self.assertNotIn("cleanup_retry_error", delivered)
            self.assertNotIn("recovery_required", delivered)
            self.assertNotIn("next safe UI tick", delivered.get("note", ""))
        self.assert_verified_memory_survived(c)
        self.assertIsNone(c.recovery_barrier.pending)

        # Also exercise the direct record_deferred_cleanup fallback (deferred=None): retry failure then clean cancel.
        host = SimpleNamespace(
            state={"results": {"cid": {"phase": "completed", "result": {
                "error_code": "CANCELLED", "staging_cleanup_pending": True, "partial_changes_possible": True,
                "note": deferred_stage_cleanup._DEFERRED_CLEANUP_NOTE}}}},
            request_checkpoint=None,
        )
        fake_job = SimpleNamespace(invocation_id="cid")
        deferred_stage_cleanup.record_deferred_cleanup(host, fake_job, {"cleanup_retry_error": "transient"}, pending=True)
        mid = host.state["results"]["cid"]["result"]
        self.assertTrue(mid["staging_cleanup_pending"])
        self.assertEqual(mid["cleanup_retry_error"], "transient")
        self.assertNotIn("cleanup_pending", mid)
        self.assertNotIn("staging_cleanup_failed", mid)
        deferred_stage_cleanup.record_deferred_cleanup(host, fake_job, {"cancelled": True, "scene_changed": False,
                                                                        "partial_changes_possible": False})
        done = host.state["results"]["cid"]["result"]
        self.assertFalse(done["staging_cleanup_pending"])
        self.assertFalse(done["partial_changes_possible"])
        self.assertIs(done["scene_changed"], False)
        self.assertNotIn("cleanup_retry_error", done)
        self.assertNotIn("next safe UI tick", done.get("note", ""))

    def test_retained_preview_and_discard_carry_late_adoption_facts(self):
        """SHOULD 3: suspension-recorded document_kept survives into the PREVIEW result and its Discard receipt."""
        class LateAdoptionStage(dict):
            def __init__(self):
                super().__init__()
                self.extras = {}

        backend = Backend()
        backend.create_stage = lambda _binding: LateAdoptionStage()

        def retain_stage(stage):
            stage.extras["document_kept"] = ["MESH QA Late"]
            return stage

        backend.retain_stage = retain_stage
        previews = PreviewStore()
        job = ProgramJob(backend, program(mode="PREVIEW"), owner="chat", previews=previews, writer=WriterLease())
        result = None
        while not job.closed:
            result = job.poll()
        self.assertEqual(result["status"], "preview")
        self.assertTrue(result["partial_changes_possible"])
        self.assertNotIn("scene_changed", result)
        self.assertEqual(result["document_kept"], ["MESH QA Late"])
        self.assertEqual(result["document_kept_count"], 1)
        self.assertIsNone(job.completion_obligations())

        discarded = previews.discard(result["preview_id"], "chat")
        self.assertEqual(discarded["status"], "discarded")
        self.assertTrue(discarded["partial_changes_possible"])
        self.assertNotIn("scene_changed", discarded)
        self.assertEqual(discarded["document_kept"], ["MESH QA Late"])
        self.assertEqual(discarded["document_kept_count"], 1)

    def test_verified_rollback_with_kept_ids_still_supplies_recovery_guidance(self):
        class KeptStage(dict):
            def __init__(self):
                super().__init__()
                self.extras = {"document_kept": ["MESH QA Keyed"]}

        backend = Backend()
        backend.create_stage = lambda _binding: KeptStage()
        backend.verify_rollback = lambda _stage: None
        backend.apply = lambda _stage, _op: (_ for _ in ()).throw(RuntimeError("staged engine fault"))
        job = ProgramJob(backend, program(), owner="chat", previews=PreviewStore(), writer=WriterLease())
        result = None
        while not job.closed:
            result = job.poll()
        self.assertTrue(result["rollback_verified"])
        self.assertTrue(result["partial_changes_possible"])
        self.assertNotIn("scene_changed", result)
        self.assertEqual(result["document_kept"], ["MESH QA Keyed"])
        self.assertEqual(result["document_kept_count"], 1)
        self.assertIn("recovery", result)
        self.assertIn("snapshot", result["recovery"])

    def test_voice_end_during_job_startup_does_not_strand_writer_lease(self):
        """MUST 1 window A: voice end while UI is inside start_native_job retires the job via settled accounting."""
        for label, kept in (("clean", []), ("kept", ["ACTION QA Startup"])):
            with self.subTest(case=label):
                c = self.new_controller()
                self.seed_verified_memory(c)
                answers, call = self.enqueue(c, identity="startup-" + label)
                # First pump approves the call (AUTO_BOUNDED -> approve_tool) and immediately invokes _pump_native_jobs.
                started, resume = threading.Event(), threading.Event()
                created_jobs = []
                real_start = self.executor.start_native_job

                def slow_start(name, arguments, *, invocation_id=None, approved_obligations=None):
                    job = real_start(name, arguments, invocation_id=invocation_id)
                    real_cancel = job.cancel

                    def cancel():
                        res = real_cancel()
                        if kept:
                            res.pop("scene_changed", None)
                            res.update(partial_changes_possible=True, document_kept=list(kept), document_kept_count=len(kept))
                        return res

                    job.cancel = cancel
                    created_jobs.append(job)
                    started.set()
                    resume.wait(timeout=CAP_S)
                    return job

                with patch.object(self.executor, "start_native_job", side_effect=slow_start):
                    worker = threading.Thread(target=lambda: (
                        started.wait(timeout=CAP_S),
                        c.cancel_tools("Voice ended; no queued change was applied"),
                        resume.set(),
                    ))
                    worker.start()
                    try:
                        self.pump(c, commit=False)
                    finally:
                        started.set()
                        resume.set()
                        worker.join(timeout=CAP_S)
                c.pump_events()
                self.assertEqual(len(created_jobs), 1)
                try:
                    self.assertIsNone(self.writer.owner, "writer lease must not be stranded after startup revocation")
                finally:
                    if self.writer.owner in created_jobs:
                        created_jobs[0].cancel()
                self.assertNotIn(call.id, c.native_jobs)
                self.assertNotIn(call.id, c.pending)
                self.assertEqual(c._native_cleanup, [])
                self.assertEqual(len(answers), 1)
                stored = c.state["results"][call.id]["result"]
                activity = next(m for m in c.state["messages"] if m.get("role") == "activity" and m.get("call_id") == call.id)["result"]
                for delivered in (stored, activity):
                    self.assertFalse(delivered["staging_cleanup_pending"])
                    if kept:
                        self.assertTrue(delivered["partial_changes_possible"])
                        self.assertEqual(delivered["document_kept"], kept)
                        self.assertNotIn("scene_changed", delivered)
                    else:
                        self.assertFalse(delivered["partial_changes_possible"])
                        self.assertIs(delivered.get("scene_changed"), False)
                        self.assertNotIn("recovery_required", delivered)
                if kept:
                    self.assertTrue(c.state["task_memory"]["stale"])
                    self.assertIsNotNone(c.recovery_barrier.pending)
                    c.recovery_barrier.clear()
                else:
                    self.assert_verified_memory_survived(c)
                    self.assertIsNone(c.recovery_barrier.pending)
                # Subsequent staged edit must not wait on a stranded writer lease.
                next_answers, _next_call = self.enqueue(c, identity="after-" + label, location=[4, 5, 6])
                self.ready(c)
                self.pump(c)
                self.assertEqual(len(next_answers), 1)
                self.assertTrue(next_answers[0]["success"])
                self.assertIsNone(self.writer.owner)

    def test_voice_end_between_worker_lookups_blocks_late_startup_and_races(self):
        """MUST 1 window B: once worker sees no job in defer_native_finish, UI cannot start a job before pending.pop."""
        c = self.new_controller()
        self.seed_verified_memory(c)
        answers, call = self.enqueue(c, identity="between-lookups")
        # Approve via real AUTO_BOUNDED pump while WriterBusyError prevents initial job creation.
        with patch.object(self.executor, "start_native_job", side_effect=WriterBusyError("busy")):
            self.pump(c, commit=False)
        c.pump_events()
        self.assertTrue(call.authorized and call.staging)
        self.assertNotIn(call.id, c.native_jobs)

        paused, resume = threading.Event(), threading.Event()
        real_discard = c._discard_native_job

        def hook_discard(target_call):
            if threading.current_thread() is not threading.main_thread() and not paused.is_set():
                paused.set()
                resume.wait(timeout=CAP_S)
            return real_discard(target_call)

        start_count = [0]
        real_start = self.executor.start_native_job

        def count_start(name, arguments, *, invocation_id=None, approved_obligations=None):
            start_count[0] += 1
            return real_start(name, arguments, invocation_id=invocation_id)

        with patch.object(c, "_discard_native_job", side_effect=hook_discard), \
                patch.object(self.executor, "start_native_job", side_effect=count_start):
            worker = threading.Thread(target=lambda: c.cancel_tools("Voice ended; no queued change was applied"))
            worker.start()
            try:
                self.assertTrue(paused.wait(timeout=CAP_S), "worker did not reach pause point between lookups")
                # UI tries to start the call while worker is between defer_native_finish and _discard_native_job.
                self.pump(c, commit=False)
            finally:
                resume.set()
                worker.join(timeout=CAP_S)
        # Drain any cleanup if a buggy base queued raw job.
        self.pump(c, commit=False)
        c.pump_events()
        self.assertEqual(start_count[0], 0, "UI must not start a ProgramJob after worker revoked the call")
        self.assertIsNone(self.writer.owner)
        self.assertEqual(c._native_cleanup, [])
        self.assertNotIn(call.id, c.native_jobs)
        self.assertNotIn(call.id, c.pending)
        self.assertEqual(len(answers), 1)
        stored = c.state["results"][call.id]["result"]
        activity = next(m for m in c.state["messages"] if m.get("role") == "activity" and m.get("call_id") == call.id)["result"]
        for delivered in (stored, activity):
            self.assertFalse(delivered.get("staging_cleanup_pending", False))
            self.assertFalse(delivered["partial_changes_possible"])
            self.assertIs(delivered.get("scene_changed"), False)
        self.assert_verified_memory_survived(c)

    def test_close_before_cleanup_tick_settles_receipt_and_activity_across_reload(self):
        """MUST 2: quitting Blender before the next cleanup tick settles journal and activity rows before compact save."""
        for label, pre_cancelled, kept in (
            ("unregister_then_close_clean", True, []),
            ("direct_close_clean", False, []),
            ("unregister_then_close_kept", True, ["ACTION QA ShutdownKept"]),
        ):
            with self.subTest(case=label):
                c = self.new_controller()
                self.seed_verified_memory(c)
                session_id = c.state["id"]
                _answers, call = self.enqueue(c, identity="close-" + label)
                job = self.ready(c)
                c.pump_events()
                real_cancel = job.cancel

                def cancel():
                    res = real_cancel()
                    if kept:
                        res.pop("scene_changed", None)
                        res.update(partial_changes_possible=True, document_kept=list(kept), document_kept_count=len(kept))
                    return res

                job.cancel = cancel
                worker = threading.Thread(target=lambda: c.cancel_tools("Voice ended; no queued change was applied"))
                worker.start()
                worker.join(timeout=CAP_S)
                self.assertEqual(len(c._native_cleanup), 1)
                # Simulate native_programs.unregister() cancelling the job before ui stops pump and closes controller.
                if pre_cancelled:
                    job.cancel()
                    self.assertTrue(job.closed)
                # Close WITHOUT running another pump() or pump_events() tick.
                c.close()
                self.controllers.remove(c)
                try:
                    self.assertIsNone(self.writer.owner)
                    self.assertEqual(c._native_cleanup, [])
                finally:
                    if not job.closed:
                        job.cancel()
                if kept:
                    self.assertTrue(c.state["task_memory"]["stale"])
                else:
                    self.assert_verified_memory_survived(c)
                # Reload from disk as a reopened Blender session would.
                reloaded = Controller(self.directory.name, session_id=session_id)
                self.controllers.append(reloaded)
                record = reloaded.state["results"][call.id]
                self.assertEqual(record["phase"], "completed")
                stored = record["result"]
                self.assertNotIn("interrupted", stored)
                self.assertNotIn("journal_phase", stored)
                self.assertTrue(stored["cancelled"])
                self.assertFalse(stored["staging_cleanup_pending"])
                activity_row = next(m for m in reloaded.state["messages"]
                                    if m.get("role") == "activity" and m.get("call_id") == call.id)
                self.assertEqual(activity_row["status"], "failed")
                activity = activity_row["result"]
                self.assertFalse(activity["staging_cleanup_pending"])
                self.assertTrue(activity["cancelled"])
                from angelo_agent import crash_resume
                self.assertEqual(crash_resume._group(activity_row, record, False), "maybe" if kept else "not_run")
                for delivered in (stored, activity):
                    if kept:
                        self.assertTrue(delivered["partial_changes_possible"])
                        self.assertEqual(delivered["document_kept"], kept)
                        self.assertNotIn("scene_changed", delivered)
                    else:
                        self.assertFalse(delivered["partial_changes_possible"])
                        self.assertIs(delivered.get("scene_changed"), False)

    def test_main_thread_stop_inline_cancel_exception_then_clean_retry_preserves_memory(self):
        """SHOULD 1: main-thread Stop whose inline job.cancel() raises routes through settled accounting."""
        c = self.new_controller()
        self.seed_verified_memory(c)
        answers, call = self.enqueue(c, identity="main-stop-retry")
        job = self.ready(c)
        c.pump_events()
        real_cancel = job.cancel
        attempts = [0]

        def flaky_cancel():
            attempts[0] += 1
            if attempts[0] == 1:
                raise RuntimeError("transient inline stop cancel fault")
            return real_cancel()

        with patch.object(job, "cancel", side_effect=flaky_cancel):
            c.stop()
            c.pump_events()
            self.assertEqual(len(answers), 1)
            self.assertTrue(answers[0]["staging_cleanup_pending"])
            self.assertTrue(answers[0]["partial_changes_possible"])
            self.assertEqual(answers[0]["cleanup_retry_error"], "transient inline stop cancel fault")
            self.assertNotIn("cleanup_error", answers[0])
            self.assertEqual(len(c._native_cleanup), 1)
            self.assertIsNone(c.recovery_barrier.pending)
            # Second UI tick retries job.cancel() cleanly.
            self.pump(c)
            c.pump_events()
        self.assertEqual(attempts[0], 2)
        self.assertEqual(c._native_cleanup, [])
        self.assertIsNone(self.writer.owner)
        stored = c.state["results"][call.id]["result"]
        activity = next(m for m in c.state["messages"] if m.get("role") == "activity" and m.get("call_id") == call.id)["result"]
        for delivered in (stored, activity):
            self.assertFalse(delivered["staging_cleanup_pending"])
            self.assertFalse(delivered["partial_changes_possible"])
            self.assertIs(delivered.get("scene_changed"), False)
            self.assertNotIn("cleanup_error", delivered)
            self.assertNotIn("cleanup_retry_error", delivered)
            self.assertNotIn("staging_cleanup_failed", delivered)
            self.assertNotIn("recovery_required", delivered)
        self.assert_verified_memory_survived(c)
        self.assertIsNone(c.recovery_barrier.pending)

    def test_evaluation_guard_teardown_warning_never_settles_with_clean_flags_or_live_handles(self):
        """SHOULD 2: tripped evaluation guard during discard() carries partial_changes_possible through deferred settlement."""
        class StorageBackend(ProgramStorageMixin, Backend):
            def _remove_stage_ids(self, stage, keep):
                pass

        storage_backend = StorageBackend()
        tripped_stage = SimpleNamespace(
            bundle=None,
            extras={},
            _pending_violation=("Staging evaluated the person's object \"Cube\" outside the private stage.", "INTERNAL_ERROR", True),
        )
        with self.assertRaises(ProgramError) as raised:
            storage_backend.discard(tripped_stage)
        self.assertTrue(raised.exception.partial_changes_possible)

        # Now verify full deferred voice cancel -> UI settlement with a tripped evaluation guard in discard().
        c = self.new_controller()
        self.seed_verified_memory(c)
        _answers, call = self.enqueue(c, identity="guard-tripwire")
        job = self.ready(c)
        c.pump_events()
        tripped_stage2 = SimpleNamespace(
            bundle=None,
            extras={},
            _pending_violation=("Staging evaluated the person's object \"Cube\" outside the private stage.", "INTERNAL_ERROR", True),
        )
        job.stage = tripped_stage2
        worker = threading.Thread(target=lambda: c.cancel_tools("Voice ended; no queued change was applied"))
        worker.start()
        worker.join(timeout=CAP_S)
        with patch.object(job.backend, "discard", side_effect=storage_backend.discard):
            self.pump(c)
        c.pump_events()
        stored = c.state["results"][call.id]["result"]
        activity = next(m for m in c.state["messages"] if m.get("role") == "activity" and m.get("call_id") == call.id)["result"]
        for delivered in (stored, activity):
            self.assertFalse(delivered["staging_cleanup_pending"])
            self.assertTrue(delivered["partial_changes_possible"])
            self.assertNotIn("scene_changed", delivered)
            self.assertTrue(delivered["cleanup_warning"])
            self.assertTrue(delivered["staging_cleanup_failed"])
            self.assertIn("Staging evaluated", delivered["cleanup_error"])
            self.assertTrue(delivered.get("recovery_required"))
        self.assertTrue(c.state["task_memory"]["stale"])
        self.assertEqual(c.state["task_memory"]["verified_results"][0]["object_handles"], [])
        self.assertIsNotNone(c.recovery_barrier.pending)
        self.assertTrue(c.recovery_barrier.pending["holding"])

    def test_late_deferred_cleanup_keeps_handoff_checkpoint_and_fences_later_request_recovery(self):
        """SHOULD 3: late cleanup cannot attach to a later request's checkpoint or open a hold in the later request."""
        for label, first_cp, change_doc in (
            ("later_request_with_old_checkpoint", "cp-request-1", False),
            ("later_request_without_old_checkpoint", None, False),
            ("changed_document_same_generation", "cp-doc-1", True),
        ):
            with self.subTest(case=label):
                c = self.new_controller()
                c.request_checkpoint = first_cp
                _answers, call = self.enqueue(c, identity="late-fence-" + label)
                job = self.ready(c)
                c.pump_events()
                real_cancel = job.cancel

                def kept_cancel():
                    res = real_cancel()
                    res.pop("scene_changed", None)
                    res.update(partial_changes_possible=True, document_kept=["ACTION QA Late"], document_kept_count=1)
                    return res

                worker = threading.Thread(target=lambda: c.cancel_tools("Voice ended; no queued change was applied"))
                worker.start()
                worker.join(timeout=CAP_S)
                self.assertEqual(len(c._native_cleanup), 1)
                if change_doc:
                    c.document = ("document", 2)
                    c.request_checkpoint = "cp-doc-2"
                else:
                    # Start a later request in the same chat with a fresh snapshot.
                    c._begin_metrics(new_request=True)
                    c.checkpoint_factory = lambda: {"id": "cp-request-2"}
                    c._initial_request_checkpoint()
                    self.assertEqual(c.request_checkpoint, "cp-request-2")
                self.assertIsNone(c.recovery_barrier.pending)
                with patch.object(job, "cancel", side_effect=kept_cancel):
                    deferred_stage_cleanup.retire_native_cleanup(c, ToolDispatchBudget(seconds=60))
                c.pump_events()
                stored = c.state["results"][call.id]["result"]
                activity = next(m for m in c.state["messages"] if m.get("role") == "activity" and m.get("call_id") == call.id)["result"]
                for delivered in (stored, activity):
                    self.assertFalse(delivered["staging_cleanup_pending"])
                    self.assertTrue(delivered["partial_changes_possible"])
                    self.assertEqual(delivered["document_kept"], ["ACTION QA Late"])
                    self.assertEqual(delivered.get("request_checkpoint"), first_cp)
                    self.assertNotEqual(delivered.get("request_checkpoint"), "cp-request-2")
                    self.assertNotEqual(delivered.get("request_checkpoint"), "cp-doc-2")
                    self.assertNotIn("recovery_required", delivered)
                self.assertIsNone(c.recovery_barrier.pending, "late cleanup must not open a hold on a later request/document")

    def test_empty_or_exhausted_retire_native_cleanup_does_not_acquire_lock(self):
        """NIT 1: empty queue and exhausted budget return False without acquiring host.lock."""
        acquisitions = [0]

        class CountingLock:
            def __enter__(self):
                acquisitions[0] += 1
                return self

            def __exit__(self, *_args):
                return False

        host = SimpleNamespace(lock=CountingLock(), _native_cleanup=[])
        self.assertFalse(deferred_stage_cleanup.retire_native_cleanup(host, ToolDispatchBudget(seconds=60)))
        self.assertEqual(acquisitions[0], 0)
        host._native_cleanup.append(object())
        exhausted = ToolDispatchBudget(seconds=60, max_executions=1)
        exhausted.executions = 1
        self.assertFalse(deferred_stage_cleanup.retire_native_cleanup(host, exhausted))
        self.assertEqual(acquisitions[0], 0)

    def test_deferred_stage_cleanup_imports_cleanly_in_fresh_interpreter(self):
        """NIT 2: importing angelo_agent.deferred_stage_cleanup first must not fail with a circular import."""
        addon_root = str(Path(__file__).resolve().parents[3] / "scripts/addons_core")
        env = dict(os.environ, PYTHONPATH=addon_root + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""))
        proc = subprocess.run(
            [sys.executable, "-c", "import angelo_agent.deferred_stage_cleanup as m; assert m.NOT_DEFERRED is not None"],
            env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=f"fresh import failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")

    def test_close_overlapping_voice_handoff_settles_and_reloads(self):
        """F4 r3 MUST: shutdown snapshots cleanup unconditionally under host.lock and settles outside it on overlap."""
        for label, pre_cancelled, kept in (
            ("unregister_then_close_clean", True, []),
            ("direct_close_clean", False, []),
            ("unregister_then_close_kept", True, ["ACTION QA OverlapKept"]),
        ):
            with self.subTest(case=label):
                c = self.new_controller()
                self.seed_verified_memory(c)
                session_id = c.state["id"]
                _answers, call = self.enqueue(c, identity="overlap-close-" + label)
                job = self.ready(c)
                c.pump_events()

                paused, resume = threading.Event(), threading.Event()
                cancel_lock_depths = []

                class OverlapLock:
                    def __init__(self, inner):
                        self._inner = inner
                        self.main_depth = 0
                        self.in_close = False
                        self.release_worker = False

                    def __enter__(self):
                        if self.release_worker and threading.current_thread() is threading.main_thread():
                            resume.set()
                        self._inner.acquire()
                        if threading.current_thread() is threading.main_thread():
                            self.main_depth += 1
                        return self

                    def __exit__(self, *args):
                        if threading.current_thread() is threading.main_thread():
                            self.main_depth -= 1
                        self._inner.release()
                        return False

                    def __getattr__(self, name):
                        return getattr(self._inner, name)

                overlap_lock = OverlapLock(c.lock)
                c.lock = overlap_lock

                if kept:
                    class _StageWithExtras(dict):
                        def __init__(self, initial):
                            super().__init__(initial)
                            self.extras = {}

                    job.stage = _StageWithExtras(job.stage or {})
                    real_discard = job.backend.discard

                    def discard_with_kept(stage):
                        real_discard(stage)
                        stage.extras["document_kept"] = list(kept)

                    job.backend.discard = discard_with_kept

                real_cancel = job.cancel

                def cancel():
                    if overlap_lock.in_close:
                        cancel_lock_depths.append(overlap_lock.main_depth)
                    return real_cancel()

                job.cancel = cancel

                real_make_deferred = deferred_stage_cleanup._make_deferred

                def hook_make_deferred(*args, **kwargs):
                    if threading.current_thread() is not threading.main_thread() and not paused.is_set():
                        paused.set()
                        resume.wait(timeout=CAP_S)
                    return real_make_deferred(*args, **kwargs)

                worker = threading.Thread(target=lambda: c.cancel_tools("Voice ended; no queued change was applied"))
                overlap_started = threading.Event()
                from angelo_agent import pending_delivery
                real_sweep = pending_delivery.sweep_folder_admissions

                def hook_sweep(host, cancellation=None):
                    res = real_sweep(host, cancellation)
                    if host is c and not overlap_started.is_set():
                        overlap_started.set()
                        worker.start()
                        self.assertTrue(paused.wait(timeout=CAP_S),
                                        "worker did not pause between pending.pop and queue append")
                        # Exact overlap window: worker popped pending under host.lock, has not appended cleanup yet.
                        self.assertNotIn(call.id, c.pending)
                        self.assertEqual(c._native_cleanup, [])
                        if pre_cancelled:
                            job.cancel()
                            self.assertTrue(job.closed)
                        overlap_lock.in_close = True
                        overlap_lock.release_worker = True
                    return res

                with patch.object(deferred_stage_cleanup, "_make_deferred", side_effect=hook_make_deferred), \
                        patch.object(pending_delivery, "sweep_folder_admissions", side_effect=hook_sweep):
                    try:
                        c.close()
                    finally:
                        resume.set()
                        if worker.is_alive() or overlap_started.is_set():
                            worker.join(timeout=CAP_S)
                        if not job.closed:
                            job.cancel()
                self.controllers.remove(c)
                self.assertEqual(c._native_cleanup, [])
                self.assertIsNone(self.writer.owner)
                self.assertEqual(cancel_lock_depths, [0], "shutdown cleanup must settle outside host.lock")
                self.assertEqual(job.backend.discards, 1)
                if kept:
                    self.assertTrue(c.state["task_memory"]["stale"])
                else:
                    self.assert_verified_memory_survived(c)
                reloaded = Controller(self.directory.name, session_id=session_id)
                self.controllers.append(reloaded)
                record = reloaded.state["results"][call.id]
                self.assertEqual(record["phase"], "completed")
                stored = record["result"]
                self.assertNotIn("interrupted", stored)
                self.assertNotIn("journal_phase", stored)
                self.assertTrue(stored["cancelled"])
                self.assertFalse(stored["staging_cleanup_pending"])
                activity_row = next(m for m in reloaded.state["messages"]
                                    if m.get("role") == "activity" and m.get("call_id") == call.id)
                self.assertEqual(activity_row["status"], "failed")
                activity = activity_row["result"]
                self.assertFalse(activity["staging_cleanup_pending"])
                self.assertTrue(activity["cancelled"])
                from angelo_agent import crash_resume
                self.assertEqual(crash_resume._group(activity_row, record, False), "maybe" if kept else "not_run")
                for delivered in (stored, activity):
                    if kept:
                        self.assertTrue(delivered["partial_changes_possible"])
                        self.assertEqual(delivered["document_kept"], kept)
                        self.assertNotIn("scene_changed", delivered)
                    else:
                        self.assertFalse(delivered["partial_changes_possible"])
                        self.assertIs(delivered.get("scene_changed"), False)

    def _run_new_chat_ui_route(self, old):
        """Exercise the real ANGELO_OT_new_chat -> create_session -> show_session route from ui.py."""
        sessions = SessionCollection(self.directory.name)
        sessions.update(old.state)
        sessions.activate(old.state["id"])
        controllers = {old.state["id"]: old}
        reports = []

        class StubOperator:
            def report(self, level, msg):
                reports.append((level, msg))

        ui_source = (Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent/ui.py").read_text(encoding="utf-8")
        wanted = {"show_session", "create_session", "ANGELO_OT_new_chat"}
        body = [node for node in ast.parse(ui_source).body
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in wanted]
        self.assertEqual({node.name for node in body}, wanted)

        ui_ns = {
            "__name__": "angelo_agent.ui",
            "__package__": "angelo_agent",
            "Operator": StubOperator,
            "error_message": str,
            "_controller": old,
            "_controllers": controllers,
            "_sessions": sessions,
            "_drafts": {},
            "_memory_keys": {},
            "remember_draft": lambda _ctrl: None,
            "remember_preferred_mode": lambda _mode: None,
            "console_spaces": lambda: (),
            "console": SimpleNamespace(_versions={}),
            "find_connection": lambda _id: None,
            "connection_ready": lambda _record: False,
            "ready_connections": lambda: [],
            "preferences": lambda: None,
        }

        def get_controller():
            active = sessions.active
            ctrl = controllers.get(active)
            if ctrl is None:
                ctrl = Controller(self.directory.name, session_id=active)
                controllers[active] = ctrl
                self.controllers.append(ctrl)
            ui_ns["_controller"] = ctrl
            return ctrl

        ui_ns["get_controller"] = get_controller
        editor_types = types.ModuleType("angelo_agent.editor_types")
        editor_types.require_chat_draft_access = lambda: None
        editor_types.write_chat_draft = lambda _space, _draft: None
        with patch.dict(sys.modules, {"angelo_agent.editor_types": editor_types}):
            exec(compile(ast.Module(body=body, type_ignores=[]), "ui.py", "exec"), ui_ns)
            status = ui_ns["ANGELO_OT_new_chat"]().execute(None)
        self.assertEqual(status, {"FINISHED"}, msg=f"new_chat failed: {reports}")
        self.assertIn(old.state["id"], controllers)
        new_ctrl = ui_ns["_controller"]
        self.assertNotEqual(new_ctrl.state["id"], old.state["id"])
        return new_ctrl, sessions, controllers

    def test_new_chat_ui_route_repaired_later_settlement_and_preserves_active_background_turn(self):
        """F4 r4: New Chat saves outgoing chat immediately; next dispatch tick records queued cancellation & keeps active turns."""
        for label, kept in (("cancelled_clean", []), ("cancelled_kept", ["ACTION QA NewChatKept"])):
            with self.subTest(case=label):
                old = self.new_controller()
                self.seed_verified_memory(old)
                old_id = old.state["id"]
                _answers, call = self.enqueue(old, identity="new-chat-" + label)
                job = self.ready(old)
                old.pump_events()
                if kept:
                    class _StageWithExtras(dict):
                        def __init__(self, initial):
                            super().__init__(initial)
                            self.extras = {}

                    job.stage = _StageWithExtras(job.stage or {})
                    real_discard = job.backend.discard

                    def discard_with_kept(stage):
                        real_discard(stage)
                        stage.extras["document_kept"] = list(kept)

                    job.backend.discard = discard_with_kept
                worker = threading.Thread(target=lambda: old.cancel_tools("Voice ended; no queued change was applied"))
                worker.start()
                worker.join(timeout=CAP_S)
                self.assertEqual(len(old._native_cleanup), 1)
                try:
                    # Click New Chat BEFORE any tool pump or pump_events tick: saves outgoing chat immediately
                    # without settling queued deferred cleanup during show_session (respecting modal-edit holds & event order).
                    self._run_new_chat_ui_route(old)
                    self.assertEqual(len(old.store.path.read_text(encoding="utf-8").splitlines()), 1)
                    saved_on_leave = SessionStore(self.directory.name, old_id).load()
                    self.assertEqual(saved_on_leave["results"][call.id]["phase"], "staging")
                    self.assertEqual(old._native_cleanup, [job])
                    self.assertFalse(job.closed)
                    self.assertIs(self.writer.owner, job)
                    # Next dispatch tick records the cancellation receipt on disk and in the outgoing chat.
                    self.pump(old)
                    old.pump_events()
                    self.assertEqual(old._native_cleanup, [])
                    self.assertTrue(job.closed)
                    self.assertIsNone(self.writer.owner)
                finally:
                    if not job.closed:
                        job.cancel()
                if kept:
                    self.assertTrue(old.state["task_memory"]["stale"])
                else:
                    self.assert_verified_memory_survived(old)
                # Cancellation receipt is durable on disk right after the dispatch tick.
                disk_state = SessionStore(self.directory.name, old_id).load()
                record = disk_state["results"][call.id]
                self.assertEqual(record["phase"], "completed")
                stored = record["result"]
                self.assertNotIn("interrupted", stored)
                self.assertNotIn("journal_phase", stored)
                self.assertTrue(stored["cancelled"])
                self.assertFalse(stored["staging_cleanup_pending"])
                activity_row = next(m for m in old.state["messages"]
                                    if m.get("role") == "activity" and m.get("call_id") == call.id)
                self.assertEqual(activity_row["status"], "failed")
                activity = activity_row["result"]
                self.assertFalse(activity["staging_cleanup_pending"])
                self.assertTrue(activity["cancelled"])
                # Once the throttled activity save flushes, disk messages hold the settled activity row too.
                old._last_save -= 1.0
                old.pump_events()
                disk_after_flush = SessionStore(self.directory.name, old_id).load()
                disk_activity_row = next(m for m in disk_after_flush["messages"]
                                         if m.get("role") == "activity" and m.get("call_id") == call.id)
                self.assertEqual(disk_activity_row["status"], "failed")
                disk_activity = disk_activity_row["result"]
                self.assertFalse(disk_activity["staging_cleanup_pending"])
                self.assertTrue(disk_activity["cancelled"])
                for delivered in (stored, activity, disk_activity):
                    if kept:
                        self.assertTrue(delivered["partial_changes_possible"])
                        self.assertEqual(delivered["document_kept"], kept)
                        self.assertNotIn("scene_changed", delivered)
                    else:
                        self.assertFalse(delivered["partial_changes_possible"])
                        self.assertIs(delivered.get("scene_changed"), False)

        # Active background turn alone: New Chat must preserve the active turn, its staged job, and its queued events.
        with self.subTest(case="active_background_turn_only"):
            old = self.new_controller()
            active_answers, active_call = self.enqueue(old, identity="bg-active")
            active_job = self.ready(old)
            old.pump_events()
            old.emit("delta", {"item": "bg-stream", "text": "still working"})
            self._run_new_chat_ui_route(old)
            self.assertTrue(old.busy)
            self.assertIn(active_call.id, old.pending)
            self.assertIn(active_call.id, old.native_jobs)
            self.assertFalse(active_job.closed)
            self.assertIs(self.writer.owner, active_job)
            self.assertEqual(old.events.qsize(), 1)
            # Background turn completes cleanly on its next UI tick.
            self.pump(old)
            old.pump_events()
            self.assertEqual(len(active_answers), 1)
            self.assertTrue(active_answers[0]["success"])
            self.assertIsNone(self.writer.owner)

        # Cancelled older local=True work + newer active background turn: switch saves outgoing chat without reordering
        # events; next dispatch tick settles the older local cancellation while request fence preserves newer turn state.
        with self.subTest(case="cancelled_work_plus_active_background_turn"):
            old = self.new_controller()
            old_id = old.state["id"]
            _cancelled_answers, cancelled_call = self.enqueue(old, identity="bg-cancelled")
            cancelled_call.local = True
            cancelled_job = self.ready(old)
            old.pump_events()
            worker = threading.Thread(target=lambda: old.cancel_tools("Voice ended; no queued change was applied"))
            worker.start()
            worker.join(timeout=CAP_S)
            self.assertEqual(len(old._native_cleanup), 1)
            # Start a newer active turn in the same chat before clicking New Chat.
            old._begin_metrics(new_request=True)
            newer_metrics = old._request_metrics
            old.busy = True
            old.status = "Working"
            active_answers, active_call = self.enqueue(old, identity="bg-next-turn", location=[7, 8, 9])
            old.emit("delta", {"item": "bg-next-stream", "text": "active reply"})
            try:
                self._run_new_chat_ui_route(old)
                # Outgoing chat saved immediately; queued cancellation waits for next dispatch tick without touching events.
                self.assertEqual(len(old.store.path.read_text(encoding="utf-8").splitlines()), 1)
                self.assertEqual(old._native_cleanup, [cancelled_job])
                self.assertFalse(cancelled_job.closed)
                self.assertIs(self.writer.owner, cancelled_job)
                # Verify queued events remain untouched in exact FIFO order across New Chat.
                queued_events = []
                while not old.events.empty():
                    queued_events.append(old.events.get_nowait())
                self.assertEqual([(k, d.get("id") or d.get("item")) for k, d in queued_events],
                                 [("activity", active_call.id), ("delta", "bg-next-stream")])
                for item in queued_events:
                    old.events.put_nowait(item)
                # Next dispatch tick settles the older local=True cancellation; request fence preserves newer turn state.
                self.pump(old)
                self.assertEqual(old._native_cleanup, [])
                self.assertTrue(cancelled_job.closed)
                self.assertIsNone(self.writer.owner)
            finally:
                if not cancelled_job.closed:
                    cancelled_job.cancel()
            disk_state = SessionStore(self.directory.name, old_id).load()
            self.assertEqual(disk_state["results"][cancelled_call.id]["phase"], "completed")
            self.assertFalse(disk_state["results"][cancelled_call.id]["result"]["staging_cleanup_pending"])
            self.assertTrue(disk_state["results"][cancelled_call.id]["result"]["cancelled"])
            # Newer turn retains its busy flag, status, and active metrics despite older local=True completion.
            self.assertTrue(old.busy)
            self.assertEqual(old.status, "Working")
            self.assertIs(old._request_metrics, newer_metrics)
            self.assertFalse(newer_metrics.finished)
            self.assertNotIn("total_ms", old.timings)
            self.assertIn(active_call.id, old.pending)
            old.pump_events()
            cancelled_row = next(m for m in old.state["messages"]
                                 if m.get("role") == "activity" and m.get("call_id") == cancelled_call.id)
            self.assertEqual(cancelled_row["status"], "failed")
            self.assertFalse(cancelled_row["result"]["staging_cleanup_pending"])
            self.assertTrue(old.busy)
            self.assertEqual(old.status, "Working")
            self.assertFalse(newer_metrics.finished)
            self.ready(old)
            self.pump(old)
            old.pump_events()
            self.assertEqual(len(active_answers), 1)
            self.assertTrue(active_answers[0]["success"])
            self.assertIsNone(self.writer.owner)


if __name__ == "__main__":
    unittest.main()
