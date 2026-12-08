# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The bake writers' pool and a job's output, from the maintainer's second audit of F5final16 (P2 and P3 items).

* a quit cancels pool work not yet started, and the atlas merge (in memory only) never spends the writers' shared
  quit budget (``guard_work.close_at_exit``; ``bake_maps_atlas_job``);
* a set that ends unpublished waits for its writers before its staging goes, and keeps the staging (named) when one
  is still writing past the bound (``bake_maps_lifecycle.abandon``; before: the discard raced a writer);
* a scene deleted mid-bake never stops ``_release`` (``bake_maps_lifecycle.still_baking``);
* a claim is removed only while it is a plain file of one link (``job_output_claim``);
* what a failed publication leaves is named by its workspace path, never reported gone (``job_output_once``,
  ``Staging.unpublish``);
* ``Pool.submit`` never queues a job behind ``shutdown``'s end markers, and a pool whose thread could not start
  ends the ones that did; a raising ``fstat`` never leaks the source metadata's handle (P3).
Each check fails on 6434e7ca097. Real files and threads on this host; POSIX for the file checks.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import errno
import os
import sys
import tempfile
import threading
import unittest
import weakref
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import host_waits  # Waits on the work's own signal, capped only against a hang.

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "scripts/addons_core"), str(HERE)]
from angelo_agent import exclusive_rename, guard_work, job_output_claim, job_output_links, job_outputs  # noqa: E402
from angelo_agent.files import FileWorkspace  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402

POSIX = unittest.skipIf(os.name == "nt", environment_skip("POSIX descriptors; Windows has its own suites"))


class PoolTests(unittest.TestCase):
    def test_a_quit_cancels_work_not_yet_started(self):
        pool, go = guard_work.Pool(1, "test-quit", join_at_exit=True), threading.Event()
        self.addCleanup(go.set)
        running = pool.submit(go.wait, host_waits.CAP_S)
        queued = pool.submit(lambda: "ran")
        with mock.patch.object(guard_work, "_JOINED_AT_EXIT", weakref.WeakSet([pool])), \
                mock.patch.object(guard_work, "_EXIT_THREADS", weakref.WeakSet()):
            guard_work.close_at_exit(0)
        self.assertTrue(queued.cancelled(), "work not started never starts at quit")
        go.set()
        self.assertTrue(running.result(timeout=host_waits.CAP_S), "the work in hand ends")

    def test_the_atlas_merge_never_spends_the_quit_budget(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/bake_maps_atlas_job.py").read_text(encoding="utf-8")
        self.assertIn('guard_work.Pool(1, "angelo-bake-atlas")', source)
        self.assertNotIn("join_at_exit=True", source)

    def test_a_submit_racing_shutdown_never_leaves_its_future_pending(self):
        """``submit``'s check and its queueing are one step: a shutdown that lands while the item is made either
        comes first (the submit is refused) or after (the job runs); never a job behind the end markers."""
        pool = guard_work.Pool(1, "test-race")
        self.addCleanup(pool.shutdown, wait=False)
        entered, release, outcome = threading.Event(), threading.Event(), []
        real = guard_work.work

        def slow(*args, **kwargs):
            entered.set()
            release.wait(host_waits.CAP_S)
            return real(*args, **kwargs)

        def submit():
            try:
                outcome.append(pool.submit(lambda: "ran"))
            except RuntimeError as error:
                outcome.append(error)
        with mock.patch.object(guard_work, "work", slow):
            thread = threading.Thread(target=submit)
            thread.start()
            entered.wait(host_waits.CAP_S)
            pool.shutdown(wait=False)
            release.set()
            thread.join(host_waits.CAP_S)
        host_waits.until(lambda: outcome and (isinstance(outcome[0], RuntimeError) or outcome[0].done()),
                         what="the racing submit's outcome")

    def test_a_cancelled_futures_callback_may_use_the_same_pool(self):
        """Drained futures are cancelled outside the pool's lock: a callback that submits to or shuts down the same
        pool never deadlocks (review of 89ff62345db)."""
        pool, go = guard_work.Pool(1, "test-reenter"), threading.Event()
        self.addCleanup(go.set)
        pool.submit(go.wait, host_waits.CAP_S)
        queued, outcome = pool.submit(lambda: "ran"), []

        def reenter(_future):
            try:
                pool.submit(lambda: None)
            except RuntimeError as error:
                outcome.append(str(error))
            pool.shutdown(wait=False)
        queued.add_done_callback(reenter)
        stopper = threading.Thread(target=pool.shutdown, kwargs={"wait": False, "cancel_futures": True}, daemon=True)
        stopper.start()
        stopper.join(host_waits.CAP_S)
        self.assertFalse(stopper.is_alive(), "the shutdown returned")
        self.assertTrue(queued.cancelled())
        self.assertEqual(outcome, ["cannot schedule new futures after shutdown"])

    def test_a_pool_whose_thread_cannot_start_ends_the_ones_that_did(self):
        real, started = threading.Thread.start, []

        def start(thread):
            if thread.name.startswith("test-partial") and started:
                raise RuntimeError("can't start new thread")
            real(thread)
            started.append(thread)
        with mock.patch.object(threading.Thread, "start", start), self.assertRaises(RuntimeError):
            guard_work.Pool(3, "test-partial")
        self.assertEqual(len(started), 1)
        host_waits.until(lambda: not started[0].is_alive(), what="the started worker's end")


class AbandonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from addon_stand_in_import import import_against_stand_ins
        (cls.lifecycle,) = import_against_stand_ins(mock.MagicMock(), ["bake_maps_lifecycle"])

    def runner(self, job):
        pool = guard_work.Pool(1, "test-abandon")
        self.addCleanup(pool.shutdown, wait=False)
        discarded = threading.Event()
        runner = SimpleNamespace(stop_requested=False, pool=pool, atlas=None,
                                 staging=SimpleNamespace(discard=discarded.set, discarded=discarded))
        started = threading.Event()

        def writer():
            started.set()
            return job(runner)
        pool.submit(writer)
        started.wait(host_waits.CAP_S)
        return runner, pool

    def test_it_waits_for_a_writer_that_stops_at_its_next_band(self):
        def job(runner):   # As bake_maps_write.encode_one: it reads the stop between bands.
            while not runner.stop_requested:
                threading.Event().wait(0.001)   # window: one band of rows between two looks at the stop.
        runner, pool = self.runner(job)
        staging = runner.staging
        self.assertIs(self.lifecycle.abandon(runner), True)
        self.assertFalse(any(thread.is_alive() for thread in pool._threads), "nothing writes once it returns")
        self.assertIs(runner.staging, staging, "the runner still discards it")
        self.assertFalse(staging.discarded.is_set())

    def test_a_writer_still_writing_past_the_bound_hands_the_staging_to_its_clean_up(self):
        """Not discarded under the writer, and not left without an owner: the clean-up thread discards it once the
        writer ends; a repeated abandon discards nothing (review of 89ff62345db)."""
        go = threading.Event()
        self.addCleanup(go.set)
        runner, _pool = self.runner(lambda runner: go.wait(host_waits.CAP_S))
        staging = runner.staging
        with mock.patch.object(self.lifecycle.guard_work, "EXIT_JOIN_SECONDS", 0.05):   # window: it never stops.
            self.assertIs(self.lifecycle.abandon(runner), False)
        self.assertIsNone(runner.staging, "the runner discards nothing now")
        self.assertIs(self.lifecycle.abandon(runner), True, "a repeated abandon: nothing left to wait for")
        self.assertFalse(staging.discarded.is_set(), "never under the writer")
        go.set()
        host_waits.until(staging.discarded.is_set, what="the clean-up's discard once the writer ended")

    def test_a_clean_up_that_cannot_start_leaves_the_runner_owning_the_staging(self):
        go = threading.Event()
        self.addCleanup(go.set)
        runner, pool = self.runner(lambda runner: go.wait(host_waits.CAP_S))
        staging = runner.staging
        with mock.patch.object(self.lifecycle.guard_work, "EXIT_JOIN_SECONDS", 0.05), \
                mock.patch.object(self.lifecycle.threading.Thread, "start",
                                  mock.Mock(side_effect=RuntimeError("can't start new thread"))):   # window: never stops.
            self.assertIs(self.lifecycle.abandon(runner), False)
        self.assertEqual((runner.staging, runner.pool), (staging, pool), "still the runner's: never dropped")
        self.assertEqual(staging.cleanup_error.errno, errno.EBUSY)
        self.assertFalse(staging.discarded.is_set(), "never under the writer")

    def test_a_runner_without_a_live_watch_has_no_worker_to_drain(self):
        runner = SimpleNamespace(run=object(), watching_inputs=False)
        with mock.patch.object(self.lifecycle, "_input_control") as control:
            self.assertIs(self.lifecycle.still_baking(runner), False)
        control.assert_not_called()

    def test_cleanup_waits_only_for_its_worker_even_without_a_scene_pointer(self):
        runner = SimpleNamespace(run=object(), watching_inputs=True, identity="own-bake", scene=None)
        worker = "own-bake"
        with mock.patch.object(self.lifecycle, "_input_control",
                               side_effect=lambda job, action: job == worker) as control:
            self.assertIs(self.lifecycle.still_baking(runner), True)
            worker = "later-bake"
            self.assertIs(self.lifecycle.still_baking(runner), False)
        self.assertEqual(control.call_args_list, [mock.call(runner.identity, "RUNNING")] * 2)


@POSIX
class OutputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="angelo-job-hygiene-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "workspace"
        self.root.mkdir()
        self.files = FileWorkspace(self.root)

    def staging(self, identity):
        output = job_outputs.admit_output(self.files, "Texture sets/Crate maps")
        staging = job_outputs.Staging(self.root, output, identity).create()
        (staging.path / "Crate_AO.png").write_bytes(b"\x89PNG ao")
        self.addCleanup(staging.discard)
        return staging

    def stray_then(self, error):
        """A ``_link_tree`` that leaves something of its own in the folder it publishes into, then raises."""
        def link_tree(source, made, *args, **kwargs):
            os.close(os.open("stray", os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=made))
            raise error
        return mock.patch.object(job_outputs, "_link_tree", link_tree)

    def test_a_folder_a_failed_publication_could_not_remove_is_named(self):
        staging = self.staging("hygiene-a")
        with self.stray_then(OSError(errno.EIO, "Input/output error")), self.assertRaises(OSError):
            staging.publish_folder()
        self.assertEqual(staging.left_published, ["Texture sets/Crate maps"], "never reported all gone")

    def claim(self, place):
        error = job_output_links.ClaimLeft(errno.EIO, "A failed publication's empty claim may remain", place[-1])
        error.place = place   # As job_output_links.publish_entry sets it.
        return error

    def test_a_claim_left_in_a_folder_names_its_workspace_path(self):
        staging = self.staging("hygiene-b")
        with self.stray_then(self.claim(("Crate maps", "Crate_AO.png"))), \
                self.assertRaises(job_output_links.ClaimLeft) as raised:
            staging.publish_folder()
        self.assertEqual(raised.exception.filename, "Texture sets/Crate maps/Crate_AO.png")
        self.assertEqual(staging.left_published, ["Texture sets/Crate maps"], "the folder holding it, once")

    def test_a_claim_left_at_a_flat_output_name_is_named(self):
        """A single file: no made entry records the name its claim stays at (review of 89ff62345db)."""
        output = job_outputs.admit_output(self.files, "Renders/still.png")
        staging = job_outputs.Staging(self.root, output, "hygiene-flat").create()
        self.addCleanup(staging.discard)
        (staging.path / "still.png").write_bytes(b"\x89PNG still")

        def publish_entry(source, name, target, new_name, *args, **kwargs):
            os.close(os.open(new_name, os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=target))   # The claim it left.
            raise self.claim((new_name,))
        with mock.patch.object(job_outputs, "_publish_entry", publish_entry), \
                self.assertRaises(job_output_links.ClaimLeft) as raised:
            staging.publish_file("still.png")
        self.assertEqual(raised.exception.filename, "Renders/still.png")
        self.assertEqual(staging.left_published, ["Renders/still.png"])

    def test_a_rollback_that_meets_a_vanished_entry_rechecks_the_one_it_removes(self):
        """Something inside it vanished (a FileNotFoundError from the walk), the entry itself is still there: named,
        never reported gone (review of 89ff62345db)."""
        staging = self.staging("hygiene-c")
        staging.publish_folder()
        with mock.patch.object(job_outputs, "remove_made", mock.Mock(side_effect=FileNotFoundError(2, "vanished"))):
            self.assertIs(staging.unpublish(), False)
        self.assertEqual(staging.left_published, ["Texture sets/Crate maps"])


@POSIX
class ClaimTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        (base / "staging").mkdir()
        (base / "output").mkdir()
        (base / "staging" / "Crate_AO.png").write_bytes(b"\x89PNG staged")
        self.base = base
        self.source = os.open(base / "staging", os.O_RDONLY)
        self.target = os.open(base / "output", os.O_RDONLY)
        self.addCleanup(os.close, self.source)
        self.addCleanup(os.close, self.target)

    def refused(self, *_args):
        raise exclusive_rename.Unsupported()

    def test_a_claim_with_another_link_is_never_removed(self):
        """Another name for the claim's file (a hard link made meanwhile): removing this name is not only ours to do."""
        def replace(*_args):
            os.link(self.base / "output" / "Crate_AO.png", self.base / "elsewhere")
            raise OSError(errno.EIO, "Input/output error")
        with mock.patch.object(exclusive_rename, "rename", self.refused), \
                mock.patch.object(job_output_links, "replace_in_held_folder", replace), \
                self.assertRaises(job_output_links.ClaimLeft):
            job_output_links._move(self.source, "Crate_AO.png", self.target, "Crate_AO.png")
        self.assertTrue((self.base / "output" / "Crate_AO.png").exists(), "kept and named, never removed")

    def test_a_raising_fstat_never_leaks_the_metadata_handle(self):
        (self.base / "staging" / "._Crate_AO.png").write_bytes(b"\x00\x05\x16\x07 metadata")
        fds = lambda: len(os.listdir("/proc/self/fd")) if os.path.isdir("/proc/self/fd") else None  # noqa: E731
        if fds() is None:
            self.skipTest(environment_skip("/proc/self/fd counts open handles on Linux"))
        real = job_output_links.partner

        def partner(folder, name):
            return os.stat(self.base / "staging" / "._Crate_AO.png") if folder == self.source else real(folder, name)

        def fstat(fd):
            raise OSError(errno.EIO, "Input/output error")
        before = fds()
        with mock.patch.object(job_output_links, "partner", partner), \
                mock.patch.object(job_output_links.os, "fstat", fstat), self.assertRaises(OSError):
            job_output_links._move(self.source, "Crate_AO.png", self.target, "Crate_AO.png")
        self.assertEqual(fds(), before)


if __name__ == "__main__":
    unittest.main()
