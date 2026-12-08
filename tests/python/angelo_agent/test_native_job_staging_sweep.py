# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A hidden staging folder whose clean-up a quit cut short goes at the next start (``job_staging_sweep``).

The 2.2.0 audit's abandon race (P2): a Bake Maps set abandoned while a writer still writes hands its staging to a
clean-up thread (``bake_maps_lifecycle.abandon``); its record ended at once without the path, so a quit before the
writer ended left the hidden ``.angelo-job-<id>`` folder, and no later start removed it. The orchestrator's ruling:
sweep, at startup and off the main thread, the staging no job record references, inside Angelo's folders, only by
our name and only when no live process holds it. Here, with real files, a real job store and the real document-close
path on this host: a quit mid-race leaves the folder; the next start removes it; a later one forgets the entry. Kept:
a failed publication's maps (a record that references its staging), a folder whose clean-up's process still runs,
and a folder of our name without this job's marker. POSIX for the file checks.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

import host_waits  # Waits on the sweep's own end, capped only against a hang.

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "scripts/addons_core"), str(HERE)]
from host_test_policy import environment_skip  # noqa: E402

POSIX = unittest.skipIf(os.name == "nt", environment_skip("POSIX descriptors; Windows has its own suites"))


def _ended_pid():
    """A process id that ran and ended: the quit Angelo whose clean-up thread never finished."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


@POSIX
class SweepTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="angelo-staging-sweep-")
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root, self.state = base / "workspace", base / "state"
        self.root.mkdir()
        self.state.mkdir()
        self.bpy = mock.MagicMock()
        handlers = ModuleType("bpy.app.handlers")
        handlers.persistent = lambda function: function
        app = ModuleType("bpy.app")
        app.handlers = handlers
        patch = mock.patch.dict(sys.modules, {"bpy": self.bpy, "bpy.types": self.bpy.types,
                                              "bpy.props": self.bpy.props, "bpy.app": app,
                                              "bpy.app.handlers": handlers})
        # Fresh modules, held for the whole test: the lazy imports in _end and _reconcile meet these same modules and
        # the stand-in, as ``import_against_stand_ins`` does for one import. All put back at the end.
        package = importlib.import_module("angelo_agent")
        before = {name: value for name, value in vars(package).items() if isinstance(value, ModuleType)}
        patch.start()
        self.addCleanup(patch.stop)
        for name in [name for name in sys.modules if name.startswith("angelo_agent.")]:
            del sys.modules[name]
        for name in before:
            delattr(package, name)

        def put_back():
            for name, value in list(vars(package).items()):
                if isinstance(value, ModuleType) and before.get(name) is not value:
                    delattr(package, name)
            for name, value in before.items():
                setattr(package, name, value)
        self.addCleanup(put_back)
        (self.lifecycle, self.manager_module, self.store_module, self.ui, self.outputs, self.sweep,
         self.guard_work, files) = (importlib.import_module("angelo_agent." + name) for name in (
             "bake_maps_lifecycle", "job_manager", "job_store", "job_ui", "job_outputs", "job_staging_sweep",
             "guard_work", "files"))
        self.files = files.FileWorkspace(self.root)

    def staging(self, identity, name):
        output = self.outputs.admit_output(self.files, "Texture sets/%s" % name)
        staging = self.outputs.Staging(self.root, output, identity).create()
        (staging.path / ("%s_AO.png" % name)).write_bytes(b"\x89PNG ao")
        return staging

    def record(self, identity, **fields):
        record = self.store_module.new_record(identity, "chat", "call", {"kind": "BAKE_MAPS", "output": "maps",
                                                                         "minutes": 5.0}, now=1.0)
        record.update(fields)
        return record

    def saved(self):
        return {item["id"]: item for item in json.loads((self.state / "jobs.json").read_text())["jobs"]}

    def restart(self):
        """The next start: a fresh store and manager, reconciled as ``job_ui.manager`` does, its sweep awaited."""
        threads = []
        real = self.sweep.start

        def start(store, **kwargs):
            thread = real(store, **kwargs)
            threads.append(thread)
            return thread
        with mock.patch.object(self.sweep, "start", start):
            self.ui._reconcile(self.manager_module.JobManager(self.store_module.JobStore(self.state)))
        for thread in [thread for thread in threads if thread is not None]:
            host_waits.until(lambda: not thread.is_alive(), what="the startup sweep's thread")
        self.assertTrue(threads, "the start sweeps")
        return self.saved()

    def quit_mid_race(self, identity, staging):
        """A set's document closed while its writer still writes; the app quits before the clean-up thread ran."""
        go, quit_ = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        self.addCleanup(quit_.set)
        pool = self.guard_work.Pool(1, "test-sweep")
        self.addCleanup(pool.shutdown, wait=False)
        started = threading.Event()
        pool.submit(lambda: (started.set(), go.wait(host_waits.CAP_S)))
        started.wait(host_waits.CAP_S)
        runner = SimpleNamespace(stop_requested=False, pool=pool, atlas=None, staging=staging, retained=None)
        runner.abandon = lambda: self.lifecycle.abandon(runner)
        store = self.store_module.JobStore(self.state)
        store.add(self.record(identity, status="running", detail={"staging": str(staging.path)}))
        jobs = self.manager_module.JobManager(store)
        jobs.runners[identity], jobs.running = runner, identity
        with mock.patch.object(self.lifecycle.guard_work, "EXIT_JOIN_SECONDS", 0.05), \
                mock.patch.object(self.lifecycle, "_discard_when_written",
                                  lambda pool, staging: quit_.wait(host_waits.CAP_S)):   # window: the quit cuts it.
            jobs.document_closed()
        self.assertIsNone(runner.staging, "the clean-up thread's")
        staging._chain.close()   # The process ended: nothing is held any more.
        return self.saved()[identity]

    def test_a_quit_mid_race_leaves_staging_the_next_start_removes(self):
        staging = self.staging("j9", "Crate")
        ended = self.quit_mid_race("j9", staging)
        self.assertEqual(ended["status"], "interrupted")
        self.assertNotIn("staging", ended["detail"])
        held = ended["detail"][self.sweep.KEY]
        self.assertEqual(held["path"], str(staging.path), "the path the record already held")
        self.assertTrue(staging.path.is_dir(), "left by the quit")
        # The quit process: ended. Its pid in the record stands for it (this test's own process still runs).
        jobs = json.loads((self.state / "jobs.json").read_text())
        jobs["jobs"][0]["detail"][self.sweep.KEY]["pid"] = _ended_pid()
        (self.state / "jobs.json").write_text(json.dumps(jobs))
        saved = self.restart()
        self.assertFalse(staging.path.exists(), "removed at the next start")
        self.assertIn(self.sweep.KEY, saved["j9"]["detail"], "kept until a start sees it gone")
        self.assertNotIn(self.sweep.KEY, self.restart()["j9"]["detail"], "then forgotten")

    def test_staging_the_sweep_must_keep(self):
        kept = self.staging("j10", "Kept")   # A failed publication's maps: its record references them.
        kept._chain.close()
        owned = self.staging("j11", "Owned")   # Its clean-up's process still runs (this one).
        owned._chain.close()
        foreign = self.root / "Texture sets/.angelo-job-j12"   # Our name, no marker: not a job's folder.
        foreign.mkdir()
        dead = _ended_pid()
        store = self.store_module.JobStore(self.state)
        store.add(self.record("j10", status="failed", detail={"staging": str(kept.path)}))
        store.add(self.record("j11", status="interrupted",
                              detail={self.sweep.KEY: {"path": str(owned.path), "pid": os.getpid()}}))
        store.add(self.record("j12", status="interrupted",
                              detail={self.sweep.KEY: {"path": str(foreign), "pid": dead}}))
        saved = self.restart()
        self.assertTrue((kept.path / "Kept_AO.png").is_file(), "a referenced staging is kept")
        self.assertEqual(saved["j10"]["detail"]["staging"], str(kept.path))
        self.assertTrue((owned.path / "Owned_AO.png").is_file(), "never under a live clean-up")
        self.assertIn(self.sweep.KEY, saved["j11"]["detail"], "tried again at a later start")
        self.assertTrue(foreign.is_dir(), "only a folder holding this job's marker")
        for staging in (kept, owned):
            self.assertTrue(self.outputs.discard_path(staging.path, staging.path.name.split("-")[-1]))

    def test_an_entry_is_never_trimmed_before_its_folder_is_seen_gone(self):
        record = self.record("j13", status="interrupted", detail={self.sweep.KEY: {"path": "/x", "pid": 1}})
        self.assertTrue(self.store_module._holds_files(record))


if __name__ == "__main__":
    unittest.main()
