# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV Layout's job driver (uv_layout_job.Layout) without Blender: uv_layout and _bpy._angelo_jobs stood in.

Covered: a pack starts, waits while its job runs, and the layout finishes when the steps end; a stop asks the job
to stop and puts the meshes back once it has ended; a fault ends it failed the same way, and a layout whose
meshes are gone ends at once; and nothing touches mesh data while any job holds the
interface lock (a render started mid-layout): no next step, no finish and no restore until the lock is gone
(break-it brief, 2026-11-15).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import contextlib
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ADDON.parent))
from angelo_agent import uv_layout_refusals as refusals  # noqa: E402


class FakeLayout(types.ModuleType):
    """uv_layout's surface the job driver uses, recording each call."""

    def __init__(self, packs):
        super().__init__("angelo_agent.uv_layout")
        self.packs, self.calls = packs, []

    def begin(self, objects, spec):
        self.calls.append("begin")
        return dict(spec), list(objects), "state"

    def verify_state(self, state):
        self.calls.append("verify")

    def steps(self, objects, spec):
        for k in range(self.packs):
            self.calls.append("step")
            yield {"scale": True, "merge": False, "done": k, "tiles": self.packs}
        self.calls.append("receipt")
        return {"tiles": [1001]}

    def pack(self, spec, step, job=False):
        self.calls.append("pack-job" if job else "pack")

    def finish(self, state, restore, *, meshes_gone=False):
        self.calls.append("finish-gone" if meshes_gone else "finish-restore" if restore else "finish")
        return []


class FakeJobs:
    def __init__(self):
        self.running, self.stops = False, 0

    def progress(self, scene, job):
        return 0.5 if self.running else None

    def stop(self, scene, job):
        self.stops += 1
        return self.running


def forget():
    """Drop the stand-in and the driver bound to it: from sys.modules and from the package's attributes."""
    import angelo_agent
    for name in ("uv_layout", "uv_layout_job"):
        sys.modules.pop("angelo_agent." + name, None)
        angelo_agent.__dict__.pop(name, None)


def driver(packs):
    forget()
    fake = FakeLayout(packs)
    sys.modules["angelo_agent.uv_layout"] = fake
    uv_layout_job = importlib.import_module("angelo_agent.uv_layout_job")
    jobs = FakeJobs()
    uv_layout_job._jobs = lambda: jobs
    return uv_layout_job.Layout(["Plates"], {"packer": "QUALITY"}), fake, jobs


class Driving(unittest.TestCase):
    def tearDown(self):
        forget()

    def test_a_pack_runs_as_a_job_and_the_layout_finishes(self):
        layout, fake, jobs = driver(1)
        self.assertEqual(layout.advance("scene", False)[0], "PACKING")
        self.assertEqual(fake.calls, ["begin", "verify", "step", "pack-job"])
        jobs.running = True
        self.assertEqual(layout.advance("scene", False), ("PACKING", 0.5))
        jobs.running = False
        self.assertEqual(layout.advance("scene", False), ("DONE", 1.0))
        self.assertEqual(fake.calls[-2:], ["receipt", "finish"])
        self.assertEqual(layout.receipt, {"tiles": [1001]})

    def test_nothing_touches_the_meshes_while_any_job_locks_the_interface(self):
        layout, fake, jobs = driver(2)
        layout.advance("scene", False)   # The first pack starts.
        before = list(fake.calls)
        for _ in range(3):   # Its job has ended, but a render now holds the lock.
            self.assertEqual(layout.advance("scene", True)[0], "PACKING")
        self.assertEqual(fake.calls, before, "no next step while another job holds the interface lock")
        self.assertEqual(layout.advance("scene", False)[0], "PACKING")
        self.assertEqual(fake.calls[-2:], ["step", "pack-job"])

    def test_a_stop_restores_only_after_the_job_and_any_lock_are_gone(self):
        layout, fake, jobs = driver(2)
        layout.advance("scene", False)
        jobs.running = True
        layout.stop("scene")
        self.assertEqual(jobs.stops, 1)
        self.assertEqual(layout.advance("scene", False)[0], "PACKING")   # The job is still ending.
        jobs.running = False
        self.assertEqual(layout.advance("scene", True)[0], "PACKING")    # Ended, but the interface is locked.
        self.assertNotIn("finish-restore", fake.calls)
        self.assertEqual(layout.advance("scene", False)[0], "STOPPED")
        self.assertEqual(fake.calls[-1], "finish-restore")
        self.assertNotIn("receipt", fake.calls)

    def test_a_fault_ends_failed_and_restores_once_the_pack_has_ended(self):
        layout, fake, jobs = driver(2)
        layout.advance("scene", False)
        jobs.running = True
        layout.fail("scene", "the pack could not start")
        self.assertEqual(jobs.stops, 1, "the running pack is asked to stop")
        self.assertEqual(layout.advance("scene", False)[0], "PACKING")
        jobs.running = False
        self.assertEqual(layout.advance("scene", False)[0], "FAILED")
        self.assertEqual(fake.calls[-1], "finish-restore")
        self.assertEqual(layout.error, "the pack could not start")
        self.assertNotIn("receipt", fake.calls)

    def test_abandon_ends_at_once_with_or_without_putting_back(self):
        layout, fake, jobs = driver(2)
        layout.advance("scene", False)
        layout.abandon("the object was removed")
        self.assertEqual(fake.calls[-1], "finish-gone")
        self.assertEqual(layout.advance("scene", False)[0], "FAILED")
        layout, fake, jobs = driver(2)
        layout.advance("scene", False)
        layout.abandon("a second fault", restore=True)
        self.assertEqual(fake.calls[-1], "finish-restore")

    def test_a_layout_whose_settings_could_not_be_put_back_ends_failed_never_done(self):
        """Review r4 M1: the packs finished, but finish (the person's sync and unwrap settings) raised: FAILED, with
        no receipt, both at once and on every later read."""
        layout, fake, jobs = driver(1)

        def finish(state, restore, *, meshes_gone=False):   # Every mesh went back.
            fake.calls.append("finish")
            error = ValueError("settings refused")
            error.unrestored = []
            raise error

        fake.finish = finish
        layout.objects = [types.SimpleNamespace(name="Plates")]   # What _close names when its cleanup failed.
        layout.advance("scene", False)
        self.assertEqual(layout.advance("scene", False), ("FAILED", 1.0))
        self.assertIsNone(layout.receipt)
        self.assertEqual(layout.error, "settings refused")   # No mesh named as left behind: all went back.
        self.assertEqual(layout.unrestored, [])
        self.assertEqual(layout.advance("scene", False)[0], "FAILED")

    def test_the_modal_reports_the_translated_refusal_then_the_cleanup_failure(self):
        layout, fake, _jobs = driver(2)
        refusal = refusals.Refusal(refusals.CHANGED, name="Plates")
        cleanup = ValueError("settings refused")
        cleanup.unrestored = []
        fake.pack = mock.Mock(side_effect=refusal)
        fake.finish = mock.Mock(side_effect=cleanup)
        tree = ast.parse((ADDON / "uv_layout_ui.py").read_text(encoding="utf-8"))
        runner = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ANGELO_OT_uv_layout_run")
        modal = next(n for n in runner.body if isinstance(n, ast.FunctionDef) and n.name == "modal")
        ns = {"uv_layout_refusals": refusals,
              "uv_layout_context": types.SimpleNamespace(native=lambda _layer, _objs: contextlib.nullcontext()),
              "edit_tool_hold": types.SimpleNamespace(running=lambda: False)}
        exec(compile(ast.Module(body=[modal], type_ignores=[]), "uv_layout_ui.py", "exec"), ns)
        operator = types.SimpleNamespace(
            _layout=layout, _timer=object(), _end=mock.Mock(), report=mock.Mock(),
            _run=types.SimpleNamespace(scene_ref=lambda: "scene", view_layer_ref=lambda: "layer"))
        manager = types.SimpleNamespace(is_interface_locked=False, event_timer_remove=mock.Mock())
        context = types.SimpleNamespace(scene="scene", window_manager=manager)
        translated = "Plates wurde während des UV-Layouts geändert"
        with mock.patch.object(refusals, "rpt_", return_value=translated) as translate:
            result = ns["modal"](operator, context, types.SimpleNamespace(type="TIMER"))
        self.assertEqual(result, {"CANCELLED"})
        translate.assert_called_once_with(refusals.CHANGED, name="Plates")
        self.assertEqual(operator.report.call_args_list, [mock.call({"ERROR"}, translated),
                                                          mock.call({"WARNING"}, "settings refused")])
        self.assertIs(layout.failure, refusal)
        self.assertEqual(layout.error, f"{refusal}; cleanup failed: settings refused")
        self.assertEqual(layout.unrestored, [])

    def test_the_modal_reports_actual_uv_mode_and_undo_state_on_late_mode_exit_failure(self):
        layout, _fake, jobs = driver(1)
        layout.advance("scene", False)
        jobs.running = False
        tree = ast.parse((ADDON / "uv_layout_ui.py").read_text(encoding="utf-8"))
        runner = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ANGELO_OT_uv_layout_run")
        modal = next(n for n in runner.body if isinstance(n, ast.FunctionDef) and n.name == "modal")
        snap_tree = ast.parse((ADDON / "uv_layout_snapshot.py").read_text(encoding="utf-8"))
        late_fn = next(n for n in snap_tree.body if isinstance(n, ast.FunctionDef) and n.name == "late_exit_report")
        snap_ns = {}
        exec(compile(ast.Module(body=[late_fn], type_ignores=[]), "uv_layout_snapshot.py", "exec"), snap_ns)
        ns = {"uv_layout_refusals": refusals,
              "uv_layout_context": types.SimpleNamespace(native=lambda _layer, _objs: contextlib.nullcontext()),
              "uv_layout_snapshot": types.SimpleNamespace(late_exit_report=snap_ns["late_exit_report"]),
              "edit_tool_hold": types.SimpleNamespace(running=lambda: False)}
        exec(compile(ast.Module(body=[modal], type_ignores=[]), "uv_layout_ui.py", "exec"), ns)
        operator = types.SimpleNamespace(
            _layout=layout, _timer=object(),
            _run=types.SimpleNamespace(scene_ref=lambda: "scene", view_layer_ref=lambda: "layer"),
            _end=mock.Mock(return_value="UV Layout: Object Mode could not be restored for Plates"),
            report=mock.Mock())
        manager = types.SimpleNamespace(is_interface_locked=False, event_timer_remove=mock.Mock())
        context = types.SimpleNamespace(scene="scene", window_manager=manager)
        result = ns["modal"](operator, context, types.SimpleNamespace(type="TIMER"))
        self.assertEqual(result, {"CANCELLED"})
        operator.report.assert_called_once()
        kind, text = operator.report.call_args.args
        self.assertEqual(kind, {"ERROR"})
        self.assertIn("Object Mode could not be restored", text)
        self.assertIn("packed UVs remain in Edit Mode", text)
        self.assertIn("no layout Undo step", text)


def finish_api(restore_meshes, **extra):
    """Load the actual finish and synchronous driver without importing Blender's BMesh modules."""
    tree = ast.parse((ADDON / "uv_layout.py").read_text(encoding="utf-8"))
    names = {"finish", "_settings_back", "_noted", "run"}
    body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    ns = {"_restore": restore_meshes, "Refusal": refusals.Refusal, "CHANGED": refusals.CHANGED, **extra}
    exec(compile(ast.Module(body=body, type_ignores=[]), "uv_layout.py", "exec"), ns)
    return ns


class Finish(unittest.TestCase):
    def setUp(self):
        self.native = mock.Mock()
        patch = mock.patch.dict(sys.modules, {"_bpy": types.SimpleNamespace(_angelo_uv_inspect=self.native)})
        patch.start()
        self.addCleanup(patch.stop)
        self.scene, self.snapshot, self.unwrap = object(), object(), {"margin": 0.001}
        self.state = (False, self.unwrap, self.snapshot, lambda: self.scene)
        self.restore_meshes = mock.Mock(return_value=[])
        self.finish = finish_api(self.restore_meshes)["finish"]

    def test_finish_restores_the_scene_flag_natively_and_the_layout_selection(self):
        for restore in (True, False):
            with self.subTest(restore=restore):
                self.assertEqual(self.finish(self.state, restore), [])
        self.native.set_uv_select_sync.assert_has_calls([mock.call(self.scene, False)] * 2)
        self.native.set_unwrap_settings.assert_has_calls([mock.call(self.scene, self.unwrap)] * 2)
        self.assertEqual(self.restore_meshes.call_args_list, [mock.call(self.snapshot, restore_uvs=True),
                                                              mock.call(self.snapshot, restore_uvs=False)])

    def test_removed_meshes_still_get_their_settings_put_back(self):
        self.assertEqual(self.finish(self.state, restore=False, meshes_gone=True), [])
        self.restore_meshes.assert_not_called()
        self.native.set_uv_select_sync.assert_called_once_with(self.scene, False)

    def test_a_settings_failure_never_hides_a_mesh_failure(self):
        self.restore_meshes.side_effect = RuntimeError("meshes changed")
        self.native.set_uv_select_sync.side_effect = AttributeError("sync refused")
        with self.assertRaisesRegex(RuntimeError, "meshes changed") as raised:
            self.finish(self.state, restore=True)
        self.native.set_unwrap_settings.assert_called_once_with(self.scene, self.unwrap)
        self.assertEqual(raised.exception.__notes__, ["cleanup failed: sync refused"])

    def test_a_settings_failure_after_packing_rolls_back_uvs(self):
        self.restore_meshes.side_effect = [[], ["Plates"]]
        self.native.set_unwrap_settings.side_effect = ValueError("unwrap values refused")
        with self.assertRaisesRegex(ValueError, "unwrap values refused") as raised:
            self.finish(self.state, restore=False)
        self.assertEqual(raised.exception.unrestored, ["Plates"])
        self.assertEqual(self.restore_meshes.call_args_list, [mock.call(self.snapshot, restore_uvs=False),
                                                              mock.call(self.snapshot)])

    def test_a_selection_restore_failure_after_packing_rolls_back_uvs(self):
        self.restore_meshes.side_effect = [["Plates"], ["Plates"]]
        with self.assertRaises(refusals.Refusal) as raised:
            self.finish(self.state, restore=False)
        self.native.set_uv_select_sync.assert_called_once_with(self.scene, False)
        self.assertEqual(raised.exception.unrestored, ["Plates"])
        self.restore_meshes.assert_called_with(self.snapshot)

    def test_run_keeps_the_pack_refusal_when_its_cleanup_fails(self):
        refusal = refusals.Refusal(refusals.TOO_MANY_TILES, tiles=2)
        self.native.set_unwrap_settings.side_effect = ValueError("unwrap values refused")
        ns = finish_api(self.restore_meshes, pack=mock.Mock(side_effect=refusal),
                        steps=lambda objects, spec: iter([{"done": 0}]),
                        begin=lambda objects, spec: (spec, objects, self.state))
        with self.assertRaises(refusals.Refusal) as raised:
            ns["run"](["Plates"], {})
        self.assertIs(raised.exception, refusal)
        self.assertEqual(raised.exception.__notes__, ["cleanup failed: unwrap values refused"])


if __name__ == "__main__":
    unittest.main()
