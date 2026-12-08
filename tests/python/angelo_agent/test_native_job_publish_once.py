# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A job's output is published once; a publication that raised fails its job, never publishes again.

Maintainer's second audit of F5final16 (P1-6): a Bake Maps set with a baked material publishes from its poll
(``_check_step``). When that publication raised (``ClaimLeft``, or an ``OSError`` whose rollback left files
published), the manager took it as a poll error without telling the runner, then finished the job as complete:
``_finish`` published again under the next free name, with only the files left in staging, and reported done. Now:

* a ``job_outputs.Staging`` publishes once: a second publication after a success or a failure, or with files a
  rollback left published, is refused (``ONCE``);
* the manager hands a poll's exception to a runner that reads ``failure``, which then ends failed, saying why, and
  publishes nothing (``job_manager._poll_running``; ``job_bake_maps.TextureSetRunner._finish``).
Real files on this host (POSIX), a stand-in ``bpy`` for the runner.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import errno
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "scripts/addons_core"), str(HERE)]
from addon_stand_in_import import import_against_stand_ins  # noqa: E402
from angelo_agent import job_manager, job_output_links, job_outputs  # noqa: E402
from angelo_agent.files import FileWorkspace  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402


@unittest.skipIf(os.name == "nt", environment_skip("POSIX staging; the Windows backend has its own suites"))
class StagingOnce(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="angelo-publish-once-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "workspace"
        self.root.mkdir()
        self.files = FileWorkspace(self.root)

    def staging(self, identity):
        output = job_outputs.admit_output(self.files, "Texture sets/Crate maps")
        staging = job_outputs.Staging(self.root, output, identity).create()
        (staging.path / "Crate_AO.png").write_bytes(b"\x89PNG ao")
        (staging.path / "Crate_Normal.png").write_bytes(b"\x89PNG normal")
        self.addCleanup(staging.discard)
        return staging

    def outputs(self):
        return sorted(entry.name for entry in (self.root / "Texture sets").iterdir()
                      if not entry.name.startswith(job_outputs.STAGING_PREFIX))

    def test_a_second_publication_after_a_success_is_refused(self):
        staging = self.staging("once-a")
        staging.publish_folder()
        with self.assertRaises(OSError) as raised:
            staging.publish_folder()
        self.assertEqual((raised.exception.errno, raised.exception.strerror), (errno.EALREADY, job_outputs.ONCE))
        self.assertEqual(self.outputs(), ["Crate maps"], "never a second, suffixed copy")

    def test_a_publication_that_failed_is_never_tried_again(self):
        staging = self.staging("once-b")
        real, calls = job_outputs._link_tree, []

        def fails_once(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise OSError(errno.EIO, "Input/output error")
            return real(*args, **kwargs)
        with mock.patch.object(job_outputs, "_link_tree", fails_once):
            with self.assertRaises(OSError):
                staging.publish_folder()
            with self.assertRaises(OSError) as raised:
                staging.publish_folder()
        self.assertEqual(raised.exception.errno, errno.EALREADY)
        self.assertEqual(calls, [1], "the second publication never ran")
        self.assertEqual(self.outputs(), [], "nothing published, under any name")

    def test_files_a_rollback_left_published_refuse_any_publication(self):
        staging = self.staging("once-c")
        staging.left_published = ["Texture sets/Crate maps/Crate_AO.png"]
        with self.assertRaises(OSError) as raised:
            staging.publish_file("Crate_AO.png")
        self.assertEqual(raised.exception.errno, errno.EALREADY)
        self.assertIn("Crate_AO.png", raised.exception.filename)
        self.assertEqual(self.outputs(), [])


class PollFailure(unittest.TestCase):
    """The manager hands a poll's exception to the runner before it finishes the job."""

    def poll_running(self, runner):
        manager = job_manager.JobManager.__new__(job_manager.JobManager)
        manager.runners, manager.clock = {"job": runner}, lambda: 0.0
        record = {"id": "job", "kind": "EXPORT", "status": "running", "detail": {}}

        class Finished(BaseException):
            pass

        def finish(stopped):
            runner.finished_with = (stopped, getattr(runner, "failure", "absent"))
            raise Finished()   # What finish returns is the runner's own business (below).
        runner.finish = finish
        with mock.patch.object(job_manager, "_angelo_started", contextlib.nullcontext), \
                self.assertRaises(Finished):
            manager._poll_running(record)
        return record

    def test_a_runner_that_reads_its_failure_finishes_on_it(self):
        error = job_output_links.ClaimLeft(errno.EIO, "A failed publication's empty claim may remain", "Crate_AO.png")

        def poll():
            raise error
        runner = SimpleNamespace(poll=poll, failure=None)
        record = self.poll_running(runner)
        self.assertEqual(runner.finished_with, (False, error))
        self.assertIn("empty claim", record["detail"]["poll_error"])

    def test_an_earlier_failure_stands_and_a_runner_without_one_is_left_as_it_is(self):
        earlier = RuntimeError("the merge failed")
        runner = SimpleNamespace(poll=mock.Mock(side_effect=OSError(28, "full")), failure=earlier)
        self.poll_running(runner)
        self.assertIs(runner.finished_with[1], earlier)
        bare = SimpleNamespace(poll=mock.Mock(side_effect=OSError(28, "full")))
        self.poll_running(bare)
        self.assertEqual(bare.finished_with, (False, "absent"), "a runner that does not read one gets none")


@unittest.skipIf(os.name == "nt", environment_skip("POSIX staging; the Windows backend has its own suites"))
class TextureSetEnd(unittest.TestCase):
    """A Bake Maps set whose publication raised, from poll (a baked material) or from finish (none), to the job's
    end, through the real manager path and a real staging folder: failed saying why, published once, its maps kept
    and named."""

    @classmethod
    def setUpClass(cls):
        (cls.module,) = import_against_stand_ins(mock.MagicMock(), ["job_bake_maps"])

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="angelo-publish-end-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "workspace"
        self.root.mkdir()
        output = job_outputs.admit_output(FileWorkspace(self.root), "Texture sets/Crate maps")
        self.staging = job_outputs.Staging(self.root, output, "publish-end").create()
        self.addCleanup(self.staging.discard)
        for name in ("Crate_AO.png", "Crate_Normal.png"):
            (self.staging.path / name).write_bytes(b"\x89PNG " + name.encode())

    def runner(self, material=True):
        """A finished set: with a baked material its publication runs from poll (``_check_step``), without from
        finish; either way through ``bake_maps_lifecycle.publish``, as ``_publish_set`` does."""
        cls = self.module.TextureSetRunner
        runner = cls.__new__(cls)
        runner.__dict__.update(receipt=None, stop_requested=False, failure=None, request={"material": material},
                               writer=SimpleNamespace(error=None, busy=lambda: False, results={},
                                                      release_bake=lambda: None, pump=lambda: None),
                               atlas=None, stopped_bake=False, done=1, total=1, queue=[], plans=[], overrides=None,
                               moved=None, staging=self.staging, pool=None, published=None, run=None,
                               job_type="OBJECT_BAKE", handlers=(), checks=[], notes={"images": []},
                               chain=lambda: None)
        runner.overrides = SimpleNamespace(restore=lambda: ["render.engine"])   # A setting Blender kept changed.
        runner.scene = SimpleNamespace(name="Scene")   # Through the runner's SceneAttribute (test_native_bake_maps_halt).
        attempts, real = [], self.staging.publish_folder

        def publish_folder():   # Every publication attempt of the staging, counted.
            attempts.append(1)
            return real()
        self.staging.publish_folder = publish_folder
        publish = lambda: self.module.lifecycle.publish(runner, {})   # noqa: E731  (_publish_set's own call)
        runner._publish_set = publish
        runner.poll = publish if material else (lambda: None)   # From poll (_check_step), or the job just ends.
        return runner, attempts

    def end(self, runner):
        manager = job_manager.JobManager.__new__(job_manager.JobManager)
        manager.runners, manager.clock, manager.running = {"job": runner}, lambda: 0.0, "job"
        record, ended = {"id": "job", "kind": "BAKE_MAPS", "status": "running", "detail": {}}, []
        manager._end = lambda record, status, reason, receipt, retained=None: ended.append((status, reason, receipt))
        from angelo_agent import job_deadline
        with mock.patch.object(job_manager, "_angelo_started", contextlib.nullcontext), \
                mock.patch.object(job_manager, "_device_used", lambda record, runner: None), \
                mock.patch.object(job_deadline, "observe_memory", lambda record, runner: None), \
                mock.patch.object(job_deadline, "ended_by_budget", lambda record: False):
            manager._poll_running(record)
        self.assertEqual(len(ended), 1)
        return ended[0]

    def test_a_claim_left_fails_the_job_and_keeps_the_maps(self):
        claim = job_output_links.ClaimLeft(errno.EIO, "A failed publication's empty claim may remain", "Crate_AO.png")

        def link_tree(source, made, *args, **kwargs):   # The move left its claim in the folder it made.
            os.close(os.open("Crate_AO.png", os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=made))
            raise claim
        runner, attempts = self.runner()
        with mock.patch.object(job_outputs, "_link_tree", link_tree):
            status, reason, receipt = self.end(runner)
        self.assertEqual(status, "failed")
        self.assertIn("ClaimLeft", reason)
        self.assertEqual(len(attempts), 1, "published once")
        self.assertEqual(sorted(p.name for p in self.staging.path.iterdir() if p.name.endswith(".png")),
                         ["Crate_AO.png", "Crate_Normal.png"], "the baked maps are kept")
        self.assertIn("kept_folder", receipt, "the staged maps are kept, named, for Open")
        self.assertEqual(receipt.get("left_published"), ["Texture sets/Crate maps"],
                         "the folder its claim stayed in is named (job_output_once, Staging.unpublish)")
        self.assertEqual(receipt.get("unrestored"), ["render.engine"], "the settings notice survives the failure")
        self.assertNotEqual(receipt["note"], job_manager.NOT_PUBLISHED, "never 'nothing was published'")

    def test_a_transient_error_reopening_staging_fails_the_job_and_keeps_the_maps(self):
        """The publication's own check of the staging folder failed once (an I/O error read as moved folders): never
        the moved path, which discards the staging (review of d9a3c8277e7)."""
        real, calls = self.staging.verify, []

        def verify():
            calls.append(1)
            if len(calls) == 1:
                raise job_outputs.OutputMoved(job_outputs.MOVED)
            return real()
        self.staging.verify = verify
        runner, attempts = self.runner()
        status, reason, receipt = self.end(runner)
        self.assertEqual(status, "failed")
        self.assertIn("OutputMoved", reason)
        self.assertEqual(len(attempts), 1, "published once")
        self.assertEqual(sorted(p.name for p in self.staging.path.iterdir() if p.name.endswith(".png")),
                         ["Crate_AO.png", "Crate_Normal.png"], "the baked maps are kept")
        self.assertIn("kept_folder", receipt)

    def test_without_a_material_a_transient_error_still_keeps_the_maps(self):
        """Published from finish (no baked material): the same retention, never the moved path's discard (review of
        5af4bf7e9ec)."""
        real, calls = self.staging.verify, []

        def verify():
            calls.append(1)
            if len(calls) == 1:
                raise job_outputs.OutputMoved(job_outputs.MOVED)
            return real()
        self.staging.verify = verify
        runner, attempts = self.runner(material=False)
        status, reason, receipt = self.end(runner)
        self.assertEqual((status, len(attempts)), ("failed", 1))
        self.assertIn("OutputMoved", reason)
        self.assertEqual(sorted(p.name for p in self.staging.path.iterdir() if p.name.endswith(".png")),
                         ["Crate_AO.png", "Crate_Normal.png"], "the baked maps are kept")
        self.assertIn("kept_folder", receipt)


class KeptOutputs(unittest.TestCase):
    def test_a_staging_folder_that_cannot_be_listed_is_kept_never_taken_for_empty(self):
        """A failed listing (EIO on a removable volume) is not "nothing to keep": the clean-up that followed listed
        it again and could delete the maps (review of 0f4e773eac8)."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        staging = SimpleNamespace(folder=object(), root=root, path=root / "Texture sets" / ".angelo-job-x")
        released = []
        from angelo_agent import checkpoint_filesystem as cf, job_recovery
        with mock.patch.object(cf, "list_names", mock.Mock(side_effect=OSError(errno.EIO, "Input/output error"))), \
                mock.patch.object(job_recovery, "release", released.append):
            self.assertEqual(job_manager.kept_outputs(staging), "Texture sets/.angelo-job-x")
        self.assertEqual(released, [staging])
        with mock.patch.object(cf, "list_names", lambda folder: [job_outputs.MARKER]), \
                mock.patch.object(job_recovery, "release", released.append):
            self.assertIsNone(job_manager.kept_outputs(staging), "shown empty: nothing to keep")


if __name__ == "__main__":
    unittest.main()
