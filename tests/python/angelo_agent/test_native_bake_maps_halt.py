# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A texture set that fails mid-way never ends while Blender still bakes into its scratch data (job_bake_maps).

From the 2.2.0 bake review (S1): a shared set's merge failed on its thread while the next target baked; the step that
completed started another bake, ``_poll_bakes`` returned None and the manager finished the job, whose clean-up then
freed the scratch image, the emit graphs and the cage under a running Cycles bake. Now: no bake starts once a step, a
merge or a write failed; the runner never reports its end while Blender's bake job runs; a bake in flight when the set
can no longer be published is stopped; and a runner released while a bake still runs puts its scratch data back only
once that bake has ended. On a stand-in ``bpy``; the GUI suites bake for real.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from addon_stand_in_import import import_against_stand_ins  # noqa: E402


class Native:
    """Stand-in for the scene's progress display and a worker that can be stopped."""

    def __init__(self, progress):
        self.value, self.stopped = progress, 0

    def progress(self, scene, job_type):
        return self.value

    def stop(self, scene, job_type):
        self.stopped += 1


class HaltTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bpy = mock.MagicMock()
        (cls.module,) = import_against_stand_ins(cls.bpy, ["job_bake_maps"])

    def runner(self, failure=None, write_error=None, merge_error=None, baking=None):
        cls = self.module.TextureSetRunner
        runner = cls.__new__(cls)
        runner.__dict__.update(
            queue=[(0, SimpleNamespace(key="AO"))], failure=failure, stop_requested=False, stopped_bake=False,
            writer=SimpleNamespace(error=write_error, busy=lambda: False, pump=lambda: None, progress=lambda: 0.0,
                                   release_bake=lambda: None),
            atlas=None if merge_error is None else SimpleNamespace(error=merge_error, pump=lambda *a: False,
                                                                     close=lambda: None),
            run=baking, job_type="OBJECT_BAKE", receipt=None, total=2, done=1,
            handlers=(), checks=[], notes={"images": ["Angelo Bake"]}, pool=None, chain=lambda: None)
        runner.scene = SimpleNamespace(name="Scene")   # Through the runner's SceneAttribute, as Runner sets it.
        return runner

    def test_no_bake_starts_after_a_failure(self):
        for fields in ({"failure": RuntimeError("merge")}, {"write_error": OSError("disk full")},
                       {"merge_error": MemoryError()}):
            with self.subTest(**{key: type(value).__name__ for key, value in fields.items()}):
                runner = self.runner(**fields)
                with mock.patch.object(runner, "_invoke", side_effect=AssertionError("a bake started")):
                    runner._next()
                self.assertIsNone(runner.run)
                self.assertEqual(len(runner.queue), 1)   # Left for the failure to discard, never baked.

    def test_the_job_never_ends_while_blender_still_bakes(self):
        native = Native(0.4)
        runner = self.runner(failure=RuntimeError("merge"), baking=SimpleNamespace(index=0))
        with mock.patch.object(self.module.lifecycle, "worker_running", lambda _runner: native.value is not None):
            self.assertIsNotNone(runner._writing(3.0))   # Its scratch image is still Cycles'.
            native.value = None
            runner.run = None
            self.assertIsNone(runner._writing(3.0))      # Ended: nothing runs, nothing waits.

    def test_a_bake_in_flight_is_stopped_once_the_set_cannot_be_published(self):
        native = Native(0.4)
        runner = self.runner(merge_error=MemoryError(), baking=SimpleNamespace(index=0, wrote=lambda: True))
        runner.__dict__.update(_check_output_path=lambda: None, identity="failed-set", watching_inputs=True)
        running = True

        def input_control(job, action):
            self.assertEqual(job, runner.identity)
            if action == "STOP":
                native.stop(None, None)
            return running if action == "RUNNING" else True

        with mock.patch.object(self.module, "native", lambda: native), \
                mock.patch.object(self.module.lifecycle, "_input_control", side_effect=input_control) as control:
            state = runner._poll_bakes()
            running = False
            self.module.lifecycle.check_inputs(runner)
            self.assertEqual(control.call_args_list, [mock.call(runner.identity, "RUNNING"),
                                                      mock.call(runner.identity, "STOP")])
        self.assertIsNotNone(state)
        self.assertEqual(native.stopped, 1)
        self.assertFalse(runner.stop_requested, "the internal stop leaves the writer error as the outcome")

    def test_set_can_chain_and_poll_past_an_unrelated_scene_worker(self):
        run = SimpleNamespace(index=0, wrote=lambda: True)
        runner = self.runner(baking=run)
        runner.__dict__.update(identity="owned-set", watching_inputs=True, outcome="complete",
                               _check_output_path=lambda: None, _complete_step=mock.Mock(), deadline_at=60)
        native = mock.Mock()
        native.progress.return_value = 0.4   # Another bake in this scene, so the display alone looks busy.
        with mock.patch.object(self.module, "native", return_value=native), \
                mock.patch.object(self.module.lifecycle, "check_inputs"), \
                mock.patch.object(self.module.lifecycle, "_input_control",
                                  side_effect=lambda job, action: action == "STOP") as control:
            self.assertIsNone(runner._chain())
            self.assertIsNotNone(runner._poll_bakes())
            self.assertTrue(runner.pause_budget(1))
            runner.run = None
            runner.stop()
        self.assertEqual(runner._complete_step.call_count, 2)
        self.assertTrue(runner.stop_requested)
        self.assertEqual(control.call_args_list, [mock.call(runner.identity, "RUNNING")] * 3 +
                         [mock.call(runner.identity, "STOP")])
        self.assertEqual(native.mock_calls, [])

    def test_finish_and_startup_unwind_leave_the_tag_with_the_drain_timer(self):
        class Scene(dict):
            name, samples = "Baking scene", 32

            def __init__(self):
                super().__init__()
                self.session_uid = suite_isolation.next_session_uid()

        settings = self.module.lifecycle.job_settings
        for ending in ("finish", "_undo_start"):
            with self.subTest(ending=ending):
                native, timers = Native(0.4), []
                runner = self.runner(baking=SimpleNamespace(index=0))
                scene = runner.scene = Scene()
                runner.staging = runner.moved = None
                runner._finish = lambda stopped: ("cancelled", "", {})
                runner.overrides = settings.Overrides(scene, "j1")
                runner.overrides.apply({"samples": 1})
                runner.overrides.note(self.module.steps.NOTES_KEY, runner.notes)
                saved_tag = scene[settings.TAG]
                with mock.patch.object(self.module.lifecycle, "worker_running", lambda _runner: native.value is not None), \
                        mock.patch.object(self.module.lifecycle, "stop_inputs", lambda _runner: native.stop(None, None)), \
                        mock.patch.object(self.module.steps, "restore_notes", return_value=None) as restore, \
                        mock.patch.object(self.module.bpy.data, "scenes", [scene]), \
                        mock.patch.object(self.module.bpy.app.timers, "register",
                                          lambda function, **_kwargs: timers.append(function)), \
                        mock.patch.object(self.module.edit_tool_hold, "guarded", lambda function, **kwargs: function), \
                        mock.patch.object(self.module.bpy.app.timers, "is_registered", lambda function: False):
                    runner.finish(True) if ending == "finish" else runner._undo_start()
                    self.assertEqual(native.stopped, 1)
                    self.assertEqual(len(timers), 1)
                    self.assertEqual(timers[0](), 0.05)
                    self.assertEqual(settings.restore_tags(), [])   # Undo's load recovery must wait too.
                    self.assertIsNone(runner.overrides)
                    self.assertEqual((scene[settings.TAG], scene.samples), (saved_tag, 1))
                    with self.assertRaises(self.module.JobRequestError) as refused:
                        settings.Overrides(scene, "j2")
                    self.assertEqual(refused.exception.code, "RECOVERY_REQUIRED")
                    settings.Overrides(Scene(), "j3")  # The drain owns only the original scene.
                    restore.assert_not_called()
                    native.value = None
                    self.assertIsNone(timers[0]())
                restore.assert_called_once_with(runner.notes, scene, recover=False)
                self.assertNotIn(settings.TAG, scene)
                self.assertEqual(scene.samples, 32)
                settings.Overrides(scene, "j2")  # Another job can take ownership now.

    def test_live_partial_cleanup_keeps_the_failed_entries(self):
        class Scene(dict):
            name = "Bake recovery fixture"

        scene = Scene()
        lifecycle, steps = self.module.lifecycle, self.module.steps
        overrides = lifecycle.job_settings.Overrides(scene, "j5")
        notes = dict(steps.new_notes(), graphs=[{"material": 1}, {"material": 2}])
        overrides.note(steps.NOTES_KEY, notes)
        with mock.patch.object(steps.graph, "restore", side_effect=[None, RuntimeError("could not restore")]), \
                mock.patch.object(steps.scratch, "remove_scratch", return_value=[]):
            lifecycle.restore_after(lambda: scene, notes, overrides)
        settings = lifecycle.job_settings
        self.assertNotIn(settings.TAG, scene)
        pending = json.loads(scene[settings.RECOVERY_EVIDENCE])["j5"][0][steps.NOTES_KEY]
        self.assertEqual(notes["graphs"], [{"material": 1}])
        self.assertEqual(pending, notes)

    def test_a_retried_setting_can_disturb_one_already_restored(self):
        class Scene:
            size = 0
            _quality = 0

            @property
            def quality(self):
                return self._quality

            @quality.setter
            def quality(self, value):
                if self.size == 0:
                    raise ValueError("Size must be restored first")
                self._quality = value
                self.size = 0

        scene = Scene()
        self.assertEqual(self.module.lifecycle.job_settings.put_back(scene, {"size": 8, "quality": 2}), [])
        self.assertEqual((scene.size, scene.quality), (8, 2))



class WindowTests(unittest.TestCase):
    """Each bake's automatic cage and AO settings come from the job's own window (2.2.0 bake review, S2): a timer's
    context is Blender's first window, which may show another scene or view layer, so a cage linked there could not be
    found by the job's bake."""

    @classmethod
    def setUpClass(cls):
        cls.bpy = mock.MagicMock()
        (cls.module,) = import_against_stand_ins(cls.bpy, ["job_bake_maps"])

    runner = HaltTests.runner   # The same planted runner the halt cases use.

    def test_each_step_runs_in_the_jobs_window(self):
        import contextlib

        class Scene(dict):
            def __init__(self, name, view_layers, samples):
                super().__init__()
                self.name = name
                self.view_layers = list(view_layers)
                self.cycles = SimpleNamespace(samples=samples)

        default_layer = SimpleNamespace(name="DefaultLayer")
        job_layer = SimpleNamespace(name="JobLayer")
        other_layer = SimpleNamespace(name="OtherLayer")
        job_scene = Scene("Job scene", [default_layer, job_layer], samples=128)
        other_scene = Scene("Other scene", [other_layer], samples=64)
        window = SimpleNamespace(scene=other_scene, view_layer=other_layer)

        win_members = {"window", "scene", "workspace", "screen", "area", "space_data", "region", "region_data"}
        override_calls, depsgraph_witness, cage_witness = [], [], []
        depsgraph_token = object()

        class _FakeContext:
            def __init__(self):
                self.window = SimpleNamespace(scene=other_scene, view_layer=other_layer)
                self._scene = other_scene
                self._members = {}

            @property
            def scene(self):
                return self._members.get("scene", self._scene)

            @property
            def view_layer(self):
                layer = self._members.get("view_layer")
                if self.scene is None:
                    return None
                if layer is not None and layer in self.scene.view_layers:
                    return layer
                return self.scene.view_layers[0]

            @contextlib.contextmanager
            def temp_override(self, **kwargs):
                override_calls.append(dict(kwargs))
                saved = (self.window, self._scene, self._members)
                merged = dict(self._members, **kwargs)
                if "window" in kwargs:
                    win = kwargs["window"]
                    self.window = win
                    if win is not None:
                        self._scene = win.scene
                    merged = {k: v for k, v in merged.items() if k not in win_members}
                self._members = merged
                try:
                    yield
                finally:
                    self.window, self._scene, self._members = saved

            def evaluated_depsgraph_get(self):
                depsgraph_witness.append((self.window, self.scene, self.view_layer, self.scene.cycles.samples))
                return depsgraph_token

        bpy = mock.MagicMock()
        ctx = _FakeContext()
        bpy.context = ctx
        bpy.data.scenes = [job_scene, other_scene]
        bpy.data.window_managers = [SimpleNamespace(windows=[window])]
        steps, lifecycle, job_settings = import_against_stand_ins(
            bpy, ["bake_maps_steps", "bake_maps_lifecycle", "job_settings"])

        def fake_bake_cage_for(depsgraph, target, sources, measured, scale, *, scene, records):
            cage_witness.append((ctx.window, ctx.scene, ctx.view_layer, ctx.scene.cycles.samples, scene))
            return None

        cage_host = SimpleNamespace(
            bake_cage_for=mock.Mock(side_effect=fake_bake_cage_for),
            Changed=type("Changed", (Exception,), {}),
        )
        plan = SimpleNamespace(target=object(), destinations=[], tiles=(), cage=None, measured={"cage": True},
                               scale=1.0, sources=[object()], view_layer=job_layer)
        run = steps.StepRun(plan, SimpleNamespace(from_sources=True, bake_type="NORMAL", samples=16), (32, 32),
                            steps.new_notes(), window=window, scene=job_scene)
        runner = SimpleNamespace(run=run, scene=job_scene, notes=run.notes,
                                 overrides=job_settings.Overrides(job_scene, "step-window"),
                                 watching_inputs=False)
        with mock.patch.object(sys.modules["angelo_agent"], "bake_cage_host", cage_host, create=True), \
                mock.patch.object(steps, "scratch_image", return_value=object()), \
                mock.patch.object(steps, "hold_scratch"), \
                mock.patch.object(steps.targets, "TargetNodes") as nodes, \
                mock.patch.object(steps, "restore_notes") as restore:
            nodes.return_value.records = []
            lifecycle.prepare_step(runner)
            window.scene = SimpleNamespace(name="Another scene")
            run.undo()
        nodes.return_value.apply.assert_called_once_with(job_scene)
        self.assertEqual(override_calls, [{"window": window}, {"scene": job_scene, "view_layer": job_layer}])
        self.assertEqual(depsgraph_witness, [(window, job_scene, job_layer, 16)])
        self.assertEqual(cage_witness, [(window, job_scene, job_layer, 16, job_scene)])
        cage_host.bake_cage_for.assert_called_once_with(
            depsgraph_token, plan.target, plan.sources, plan.measured, plan.scale,
            scene=job_scene, records=run.notes["objects"],
        )
        restore.assert_called_once_with(run.notes, job_scene, recover=False)
        addon = HERE.parents[2] / "scripts/addons_core/angelo_agent"
        tree = ast.parse((addon / "bake_maps_steps.py").read_text(encoding="utf-8"))
        prepare = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "prepare")
        body = ast.unparse(prepare)
        self.assertLess(body.index("self._still_measured(plan)"), body.index("ao_settings("))

    def test_a_closed_window_ends_the_step_never_another_windows_scene(self):
        """The step holds the job's window by identity (live_target): once it closed, or a load freed it, the step
        raises ``Gone`` (the job fails, its data put back) instead of baking in whatever window the context shows."""
        steps, live_target = import_against_stand_ins(mock.MagicMock(), ["bake_maps_steps", "live_target"])
        self.assertIsInstance(steps.StepRun.__dict__["window"], live_target.WindowAttribute)
        run = steps.StepRun.__new__(steps.StepRun)
        run.windowed, run.__dict__["_live_window"] = True, lambda: None   # Held, then gone.
        with self.assertRaises(live_target.Gone):
            run._context()
        run.windowed = False   # No window asked for: the context as it is.
        with run._context():
            pass

    def test_a_stopped_bakes_restore_timer_holds_the_scene_by_identity(self):
        """``restore_after`` reads its scene through a ``scene_ref``: a scene a load freed is gone (None), never read,
        and what the bake added is put back at once."""
        (job,) = import_against_stand_ins(mock.MagicMock(), ["job_bake_maps"])
        notes = {"images": []}
        with mock.patch.object(job.steps, "restore_notes") as restore:
            self.assertIsNone(job.lifecycle.restore_after(lambda: None, notes, None))
        restore.assert_called_once_with(notes, None, recover=False)   # The timer only owns the original job's data.

    def test_a_copy_refusal_can_be_retried_and_the_watch_is_retired_on_cleanup(self):
        lifecycle = self.module.lifecycle
        runner = self.runner()
        runner.identity, runner.watching_inputs = "j-copy", True
        restorer = mock.Mock(side_effect=[False, True])
        with mock.patch.dict(lifecycle._copy_restorers, {runner.identity: lifecycle.guard_work.work(restorer)}), \
                mock.patch.object(lifecycle, "_input_control", side_effect=RuntimeError("file changed")):
            self.assertFalse(lifecycle.copy_cleanup(runner.identity))
            self.assertTrue(lifecycle.copy_cleanup(runner.identity))
            with self.assertRaisesRegex(RuntimeError, "file changed"):
                lifecycle.close_inputs(runner)
            self.assertFalse(lifecycle.copy_cleanup(runner.identity))
            self.assertFalse(runner.watching_inputs)

    def test_copy_cleanup_refuses_raw_unwrapped_callable(self):
        lifecycle = self.module.lifecycle
        raw = mock.Mock(return_value=True)
        with mock.patch.dict(lifecycle._copy_restorers, {"j-raw": raw}):
            self.assertFalse(lifecycle.copy_cleanup("j-raw"))
        raw.assert_not_called()

    def test_copy_requires_settings_to_be_clean_and_keeps_unrestored_values_for_retry(self):
        class Scene(dict):
            samples = 32

        lifecycle = self.module.lifecycle
        scene = Scene()
        overrides = lifecycle.job_settings.Overrides(scene, "copy-settings")
        overrides.apply({"samples": 1})
        notes = self.module.steps.new_notes()
        with mock.patch.object(lifecycle.job_settings, "put_back", return_value=["samples"]):
            self.assertFalse(lifecycle.restore_before_copy(scene, notes, overrides))
            self.assertIn(lifecycle.job_settings.TAG, scene)
            self.assertEqual(overrides.originals, {"samples": 32})
        self.assertTrue(lifecycle.restore_before_copy(scene, notes, overrides))
        self.assertNotIn(lifecycle.job_settings.TAG, scene)
        self.assertEqual(scene.samples, 32)

    def test_multitile_lighting_reserves_every_private_destination(self):
        steps = self.module.steps
        maps = ("LIGHT:DIFFUSE:COLOR", "LIGHT:GLOSSY:DIRECT", "LIGHT:COMBINED:EMIT")
        plan = SimpleNamespace(tiles=tuple(range(1001, 1009)))
        step = self.module.bake_maps_plan.Step(maps, steps.LIGHTS, False, 8)
        destinations = len(maps) + 2  # Coverage and projection hits have private buffers too.
        texels = 256 * 128 * len(plan.tiles)
        baked_arrays = steps.BAKE_IMAGE_BYTES + steps.BAKE_PASS_BYTES * (destinations - 1)
        read_back = (len(maps) * 3 + 2) * steps.ARRAY_BYTES
        self.assertEqual(steps.step_bytes(plan, step, (256, 128)),
                         texels * (baked_arrays + read_back + destinations * steps.WRITE_COPY_BYTES))


class PublishGateTests(unittest.TestCase):
    """Publication links every file in the job's staging, so it waits for every write to be complete and closed. A
    poll that raised while an encoder was mid-write let the manager finish the job, which published the open file;
    with the writers daemon threads, a quit then could leave that link truncated for good (review of c3e302c142e)."""

    @classmethod
    def setUpClass(cls):
        cls.bpy = mock.MagicMock()
        (cls.module,) = import_against_stand_ins(cls.bpy, ["job_bake_maps"])

    runner = HaltTests.runner

    def finishing(self, busy, results, channels=("AO",)):
        runner = self.runner()
        runner.__dict__.update(queue=[], done=2, plans=[SimpleNamespace(channels=list(channels), sources=())],
                               request={}, check_facts={})
        runner.writer = SimpleNamespace(error=None, busy=lambda: busy, results=results)
        published = []
        runner._publish_set = lambda: published.append(True) or ({}, {})
        runner._discard = lambda status, reason, receipt: (status, reason, receipt)
        return runner, published

    def test_a_write_still_running_is_never_published(self):
        runner, published = self.finishing(busy=True, results={0: ([], {})})
        self.assertFalse(runner._succeeded())
        self.assertEqual(runner._finish(False)[0], "failed")
        self.assertEqual(published, [])

    def test_a_target_without_its_written_files_is_never_published(self):
        runner, published = self.finishing(busy=False, results={})
        self.assertFalse(runner._writes_complete())
        self.assertEqual(runner._finish(False)[0], "failed")
        self.assertEqual(published, [])

    def test_the_bake_check_step_does_not_publish_while_a_write_runs(self):
        """With material=True the set is published from the poll itself (the bake check's step)."""
        runner, published = self.finishing(busy=True, results={0: ([], {})})
        runner.__dict__.update(request={"material": True}, made=None, checks=[])
        self.assertIsNone(runner._check_step())
        self.assertEqual(published, [])

    def test_an_abandoned_set_stops_its_writers_and_closes_its_pools(self):
        runner, published = self.finishing(busy=True, results={})
        closed, discarded = [], []
        runner.pool = SimpleNamespace(shutdown=lambda **kw: closed.append(("pool", kw)),
                                      join=lambda seconds: True)   # guard_work.Pool: its writers ended.
        runner.atlas = SimpleNamespace(close=lambda: closed.append(("atlas", {})))
        runner.staging = SimpleNamespace(discard=lambda: discarded.append(True))
        runner.abandon()
        self.assertTrue(runner.stop_requested)
        self.assertEqual(closed, [("pool", {"wait": False, "cancel_futures": True}), ("atlas", {})])
        self.assertIsNone(runner.pool)
        self.assertEqual((discarded, published), ([True], []))

    def test_a_complete_set_is_published(self):
        runner, published = self.finishing(busy=False, results={0: ([], {})})
        self.assertTrue(runner._succeeded())
        self.assertEqual(runner._finish(False)[0], "done")
        self.assertEqual(published, [True])


class _NoOps:
    def __getattr__(self, name):
        raise AssertionError(f"restore path must not touch bpy.ops.{name}")


class RestoreWithoutContextTests(unittest.TestCase):
    """Restore/copy-cleanup paths must never invoke bpy.ops without a valid scene/window context."""

    @classmethod
    def setUpClass(cls):
        cls.bpy = mock.MagicMock()
        with mock.patch.dict(sys.modules, {"bmesh": mock.MagicMock(), "mathutils": mock.MagicMock(),
                                           "bpy_extras": mock.MagicMock()}):
            cls.lifecycle, cls.bakes, cls.caches = import_against_stand_ins(
                cls.bpy, ["bake_maps_lifecycle", "job_bakes", "job_bake_caches"])

    def _no_context_bpy(self, timers):
        return SimpleNamespace(
            ops=_NoOps(),
            context=SimpleNamespace(window=None, scene=None, view_layer=None,
                                    temp_override=mock.MagicMock()),
            app=SimpleNamespace(timers=SimpleNamespace(
                register=lambda fn, **kw: timers.append(fn),
                is_registered=lambda fn: False,
                unregister=lambda fn: None)),
            data=SimpleNamespace(scenes=[], images=[], materials=[], objects=[], meshes=[], node_groups=[]),
        )

    def _fake_bpy_module(self, handler):
        mod = ModuleType("_bpy")
        mod._angelo_jobs = SimpleNamespace(bake_inputs=handler)
        return mod

    def test_restore_for_copy_uses_native_control_without_ops_or_context(self):
        class Scene(dict):
            name, samples = "Staged", 32
            session_uid = suite_isolation.next_session_uid()
            view_layers = ()

        calls, timers = [], []
        scene = Scene()
        overrides = self.lifecycle.job_settings.Overrides(scene, "j-copy-ctx")
        overrides.apply({"samples": 1})
        runner = SimpleNamespace(
            identity="j-copy-ctx", scene=scene, window=None, layer=None, watching_inputs=False,
            failure=None, stop_requested=False, run=object(), writer=SimpleNamespace(error=None, release_bake=mock.Mock()),
            notes=self.lifecycle.steps.new_notes(), overrides=overrides,
        )

        def bake_inputs(job, action, **kw):
            calls.append((job, action, kw))
            return action == "OPEN"

        fake_bpy = self._no_context_bpy(timers)
        with mock.patch.dict(sys.modules, {"_bpy": self._fake_bpy_module(bake_inputs)}), \
                mock.patch.object(self.lifecycle, "bpy", fake_bpy), \
                mock.patch.object(self.lifecycle.edit_tool_hold, "guarded", lambda fn, **kw: fn):
            try:
                self.lifecycle.open_inputs(runner)
                self.assertTrue(self.lifecycle.copy_cleanup(runner.identity))
            finally:
                self.lifecycle._copy_restorers.pop(runner.identity, None)
        self.assertEqual(calls, [
            ("j-copy-ctx", "OPEN", {"scene": scene}),
            ("j-copy-ctx", "RUNNING", {}),
            ("j-copy-ctx", "CANCELLED", {}),
        ])
        self.assertEqual(scene.samples, 32)
        self.assertIsNone(runner.run)
        self.assertIsNone(runner.overrides)
        self.assertEqual(getattr(runner.failure, "code", None), "STALE_REVISION")
        runner.writer.release_bake.assert_called_once()

    def test_restore_texture_for_copy_uses_native_control_without_ops_or_context(self):
        class Scene(dict):
            name, samples = "TexStaged", 64
            session_uid = suite_isolation.next_session_uid()
            view_layers = ()

        calls, timers = [], []
        scene = Scene()
        overrides = self.lifecycle.job_settings.Overrides(scene, "j-tex-copy")
        overrides.apply({"samples": 4})
        nodes = SimpleNamespace(restore=mock.Mock(return_value=[]))
        runner = SimpleNamespace(
            identity="j-tex-copy", scene=scene, window=None, layer=None, watching_inputs=True,
            nodes=nodes, created_id=None, images=(), destination_evidence={},
            auto_notes=self.lifecycle.steps.new_notes(), overrides=overrides,
            _rollback=mock.Mock(return_value=True),
        )

        def bake_inputs(job, action, **kw):
            calls.append((job, action, kw))
            if action == "DESTINATIONS":
                scene["_angelo_bake_destinations"] = ()
                return True
            return False

        fake_bpy = self._no_context_bpy(timers)
        with mock.patch.dict(sys.modules, {"_bpy": self._fake_bpy_module(bake_inputs)}), \
                mock.patch.object(self.lifecycle, "bpy", fake_bpy):
            self.assertTrue(self.lifecycle.restore_texture_for_copy(runner))
        self.assertEqual(calls, [
            ("j-tex-copy", "RUNNING", {}),
            ("j-tex-copy", "DESTINATIONS", {}),
            ("j-tex-copy", "COMMITTED", {}),
        ])
        self.assertEqual(scene.samples, 64)
        self.assertIsNone(runner.nodes)
        self.assertIsNone(runner.overrides)
        runner._rollback.assert_called_once()

    def test_restore_texture_for_copy_preserves_committed_single_bake_unless_cancelled(self):
        class Scene(dict):
            name, samples = "CommittedTex", 64
            session_uid = suite_isolation.next_session_uid()
            view_layers = ()

        for cancelled in (False, True):
            calls, timers = [], []
            scene = Scene()
            image = SimpleNamespace(
                name="BakedResult", session_uid=4242, use_fake_user=True,
                angelo_pixel_revision=7, angelo_source_revision=3,
            )
            created_id = {"uid": 4242, "name": "BakedResult"}
            overrides = self.lifecycle.job_settings.Overrides(scene, "j-tex-commit")
            overrides.apply({"samples": 4})
            nodes = SimpleNamespace(restore=mock.Mock(return_value=[]))
            runner = SimpleNamespace(
                identity="j-tex-commit", scene=scene, window=None, layer=None, watching_inputs=True,
                nodes=nodes, created_id=created_id, images=[image], destination_evidence={},
                auto_notes=self.lifecycle.steps.new_notes(), overrides=overrides,
                _rollback=mock.Mock(return_value=True),
            )

            def bake_inputs(job, action, **kw):
                calls.append((job, action, kw))
                if action == "DESTINATIONS":
                    scene["_angelo_bake_destinations"] = (4242, 7, 3, 1)
                    return True
                if action == "COMMITTED":
                    return True
                if action == "CANCELLED":
                    return cancelled
                return False

            fake_bpy = self._no_context_bpy(timers)
            restore_before_copy = mock.Mock(return_value=True)
            with mock.patch.dict(sys.modules, {"_bpy": self._fake_bpy_module(bake_inputs)}), \
                    mock.patch.object(self.lifecycle, "bpy", fake_bpy), \
                    mock.patch.object(self.lifecycle.bake_maps_held, "resolve", return_value=image), \
                    mock.patch.object(self.lifecycle.bake_maps_held, "release", return_value=True) as release, \
                    mock.patch.object(self.lifecycle, "restore_before_copy", restore_before_copy):
                self.assertTrue(self.lifecycle.restore_texture_for_copy(runner))
            release.assert_called_once_with(image, created_id, scene)
            if not cancelled:
                runner._rollback.assert_not_called()
                self.assertTrue(image.use_fake_user)
                self.assertIsNone(restore_before_copy.call_args.kwargs["created"])
                self.assertIs(runner.created_id, created_id)
            else:
                runner._rollback.assert_called_once()
                self.assertFalse(image.use_fake_user)
                self.assertIs(restore_before_copy.call_args.kwargs["created"], created_id)

    def test_single_bake_open_and_finish_preserve_commit_and_honor_stop_and_destination_edit(self):
        class Scene(dict):
            name = "SingleCommitScene"
            session_uid = suite_isolation.next_session_uid()
            view_layers = ()

        for mode in ("done", "stop", "dest-edited"):
            calls = []
            scene = Scene()
            image = SimpleNamespace(
                name="SingleTarget", session_uid=9001,
                angelo_pixel_revision=11 if mode != "dest-edited" else 12,
                angelo_source_revision=5,
            )

            def bake_inputs(job, action, **kw):
                calls.append((job, action, kw))
                if action == "OPEN_SINGLE":
                    return True
                if action == "DESTINATIONS":
                    scene["_angelo_bake_destinations"] = (9001, 11, 5, 1)
                    return True
                if action == "COMMITTED":
                    return True
                if action in {"STAGE", "RESUME", "CLOSE"}:
                    return True
                return False

            runner = self.bakes.TextureBakeRunner.__new__(self.bakes.TextureBakeRunner)
            runner.identity = "j-single-" + mode
            runner.scene = scene
            runner.window = runner.layer = None
            runner.watching_inputs = False
            runner.images = [image]
            runner.snapshots = [(image, [0.25])]
            runner.reload = []
            runner.created = runner.created_id = runner.created_revisions = None
            runner.nodes = runner.overrides = runner.auto_notes = runner.rollback_note = None
            runner.output = runner.staging = runner.moved = None
            runner.destination_evidence = {}
            runner.input_refusal = ""
            runner.request = {"bake_type": "EMIT"}
            runner._release = mock.Mock()
            runner._rollback = mock.Mock(side_effect=lambda: setattr(runner, "rollback_note", "rolled_back") or True)
            runner._remove_created = mock.Mock()
            runner._outputs = mock.Mock(return_value=[{"image": "img", "name": image.name, "map": "EMIT"}])

            with mock.patch.dict(sys.modules, {
                "_bpy": self._fake_bpy_module(bake_inputs),
                "angelo_agent.bake_maps_lifecycle": self.lifecycle,
            }), \
                    mock.patch.object(self.lifecycle, "bpy", self._no_context_bpy([])), \
                    mock.patch.object(self.bakes.Runner, "finish",
                                      lambda self_r, stopped: self_r._finish(stopped)):
                try:
                    self.lifecycle.open_inputs(runner, single=True)
                    status, reason, receipt = runner.finish(stopped=(mode == "stop"))
                finally:
                    self.lifecycle._copy_restorers.pop(runner.identity, None)

            self.assertEqual(calls[0], (runner.identity, "OPEN_SINGLE", {"scene": scene}))
            if mode == "done":
                self.assertEqual(status, "done")
                self.assertEqual(reason, "")
                runner._rollback.assert_not_called()
                self.assertNotIn("VERIFY", [a for _j, a, _k in calls])
            elif mode == "stop":
                self.assertEqual(status, "cancelled")
                self.assertTrue(runner._rollback.called)
                self.assertEqual(runner.rollback_note, "rolled_back")
            else:
                self.assertEqual(status, "failed")
                self.assertEqual(receipt.get("error_code"), "STALE_REVISION")
                self.assertTrue(runner._rollback.called)
                self.assertEqual(runner.rollback_note, "rolled_back")

    def test_defer_restore_before_copy_and_timer_use_native_control_without_ops(self):
        class Scene(dict):
            name, samples = "DeferStaged", 16
            session_uid = suite_isolation.next_session_uid()

        calls, timers = [], []
        scene = Scene()
        overrides = self.lifecycle.job_settings.Overrides(scene, "j-defer")
        overrides.apply({"samples": 2})
        runner = SimpleNamespace(
            identity="j-defer", scene=scene, watching_inputs=True,
            notes=self.lifecycle.steps.new_notes(), overrides=overrides,
        )

        def bake_inputs(job, action, **kw):
            calls.append((job, action, kw))
            return action in {"STOP", "CLOSE"}

        fake_bpy = self._no_context_bpy(timers)
        with mock.patch.dict(sys.modules, {"_bpy": self._fake_bpy_module(bake_inputs)}), \
                mock.patch.object(self.lifecycle, "bpy", fake_bpy), \
                mock.patch.object(self.lifecycle.edit_tool_hold, "guarded", lambda fn, **kw: fn):
            try:
                self.lifecycle.defer_restore(runner)
                self.assertTrue(self.lifecycle.copy_cleanup(runner.identity))
                self.assertIsNone(timers[0]())
            finally:
                self.lifecycle._copy_restorers.pop(runner.identity, None)
        self.assertEqual([action for _job, action, _kw in calls], ["STOP", "RUNNING", "RUNNING", "CLOSE"])
        self.assertEqual(scene.samples, 16)
        self.assertNotIn(self.lifecycle.job_settings.TAG, scene)

    def test_abandon_texture_uses_native_control_without_ops_or_context(self):
        class Scene(dict):
            name, samples = "AbandonStaged", 24
            session_uid = suite_isolation.next_session_uid()

        calls, timers = [], []
        scene = Scene()
        overrides = self.lifecycle.job_settings.Overrides(scene, "j-abandon")
        overrides.apply({"samples": 1})
        runner = SimpleNamespace(
            identity="j-abandon", scene=scene, watching_inputs=True, overrides=overrides,
            nodes=None, notes={}, destination_evidence={},
            _rollback=mock.Mock(return_value=True),
            _release=mock.Mock(), _remove_created=mock.Mock(),
        )

        def bake_inputs(job, action, **kw):
            calls.append((job, action, kw))
            if action == "DESTINATIONS":
                scene["_angelo_bake_destinations"] = ()
            return True

        fake_bpy = self._no_context_bpy(timers)
        with mock.patch.dict(sys.modules, {"_bpy": self._fake_bpy_module(bake_inputs)}), \
                mock.patch.object(self.lifecycle, "bpy", fake_bpy):
            self.lifecycle.abandon_texture(runner)
        self.assertEqual([action for _job, action, _kw in calls],
                         ["DRAIN", "DESTINATIONS", "STAGE", "RESUME", "CLOSE"])
        self.assertEqual(scene.samples, 24)
        self.assertFalse(runner.watching_inputs)

    def test_sibling_job_restore_paths_require_a_scene_before_calling_operators(self):
        import contextlib

        poison_bpy = SimpleNamespace(ops=_NoOps(), context=SimpleNamespace(temp_override=mock.MagicMock()))

        physics = self.bakes.PhysicsBakeRunner.__new__(self.bakes.PhysicsBakeRunner)
        physics.window = physics.scene = physics.layer = None
        physics.caches = [SimpleNamespace(is_baked=True)]

        sim = self.bakes.SimulationBakeRunner.__new__(self.bakes.SimulationBakeRunner)
        sim.window = sim.scene = sim.layer = None
        sim.disk, sim.target = False, SimpleNamespace(name="Cube")

        with mock.patch.object(self.bakes, "bpy", poison_bpy), \
                mock.patch.object(self.caches, "bpy", poison_bpy):
            physics._free_own()
            self.assertEqual(sim._finish(True)[0], "cancelled")
            self.caches.forget_partial(None, SimpleNamespace(modifiers={}, session_uid=1), [{"modifier": "M", "bakes": []}])
        poison_bpy.context.temp_override.assert_not_called()

        # Model CTX_wm_window_set: passing window= (including None) drops scene in the same temp_override
        # and leaves the surviving window's scene active unless a nested override rebinds scene + view_layer.
        win_members = {"window", "scene", "workspace", "screen", "area", "space_data", "region", "region_data"}

        def _make_scene(name):
            layer = SimpleNamespace(name=name + "Layer")
            return SimpleNamespace(name=name, view_layers=[layer]), layer

        live_scene, live_layer = _make_scene("Live")
        other_scene, other_layer = _make_scene("Other")
        surviving_window = SimpleNamespace(scene=other_scene, view_layer=other_layer)
        override_calls, op_contexts = [], []

        class _FakeContext:
            def __init__(self):
                self.window = surviving_window
                self._scene = other_scene
                self._members = {}
                self.window_manager = SimpleNamespace(is_interface_locked=False, windows=[surviving_window])

            @property
            def scene(self):
                return self._members.get("scene", self._scene)

            @property
            def view_layer(self):
                layer = self._members.get("view_layer")
                if self.scene is None:
                    return None
                if layer is not None and layer in self.scene.view_layers:
                    return layer
                return self.scene.view_layers[0]

            @contextlib.contextmanager
            def temp_override(self, **kwargs):
                override_calls.append(dict(kwargs))
                saved = (self.window, self._scene, self._members)
                merged = dict(self._members, **kwargs)
                if "window" in kwargs:
                    win = kwargs["window"]
                    self.window = win
                    if win is not None:
                        self._scene = win.scene
                    merged = {k: v for k, v in merged.items() if k not in win_members}
                self._members = merged
                try:
                    yield
                finally:
                    self.window, self._scene, self._members = saved

        ctx = _FakeContext()

        def _record(op_name):
            def _fn(*args, **kwargs):
                op_contexts.append((op_name, ctx.window, ctx.scene, ctx.view_layer, kwargs))
                return {"FINISHED"}
            return _fn

        fake_ops = SimpleNamespace(
            ptcache=SimpleNamespace(free_bake=_record("ptcache.free_bake")),
            object=SimpleNamespace(
                simulation_nodes_cache_delete=_record("simulation_nodes_cache_delete"),
                geometry_node_bake_delete_single=_record("geometry_node_bake_delete_single"),
            ),
        )
        ok_bpy = SimpleNamespace(ops=fake_ops, context=ctx)

        physics.scene, physics.layer = live_scene, live_layer
        sim.scene, sim.layer = live_scene, live_layer
        modifier = SimpleNamespace(name="Nodes", bake_directory="/tmp/staged")
        disk_target = SimpleNamespace(modifiers={"Nodes": modifier}, session_uid=77)
        disk_entries = [{"modifier": "Nodes", "bakes": [{"index": 0, "id": 3, "frames": [1, 5]}]}]

        with mock.patch.object(self.bakes, "bpy", ok_bpy), \
                mock.patch.object(self.caches, "bpy", ok_bpy):
            physics._free_own()
            self.assertEqual(sim._finish(True)[0], "cancelled")
            self.caches.forget_partial(None, disk_target, disk_entries, scene=live_scene, view_layer=live_layer)

        # Never combine window= with scene= or view_layer= in one temp_override call.
        for kwargs in override_calls:
            self.assertFalse("window" in kwargs and ({"scene", "view_layer"} & set(kwargs)), kwargs)
        # Every cleanup operator ran against live_scene + live_layer (never other_scene).
        self.assertEqual([name for name, *_ in op_contexts], [
            "ptcache.free_bake",
            "simulation_nodes_cache_delete",
            "geometry_node_bake_delete_single",
        ])
        for op_name, win_val, scene_val, layer_val, _kw in op_contexts:
            self.assertIsNone(win_val, op_name)
            self.assertIs(scene_val, live_scene, op_name)
            self.assertIs(layer_val, live_layer, op_name)
        self.assertEqual(modifier.bake_directory, "")

    def test_source_class_invariants_no_restore_operators_and_null_scene_guard(self):
        root = HERE.parents[2]
        lifecycle_src = (root / "scripts/addons_core/angelo_agent/bake_maps_lifecycle.py").read_text(encoding="utf-8")
        tree = ast.parse(lifecycle_src)
        ops_funcs = []
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Attribute) and sub.value.attr == "ops":
                        ops_funcs.append(node.name)
        self.assertEqual(ops_funcs, ["invoke_step"], "only invoke_step (behind admitted_window) may touch bpy.ops")

        card_src = (root / "scripts/addons_core/angelo_agent/bake_maps_card.py").read_text(encoding="utf-8")
        self.assertNotIn("ANGELO_OT_bake_maps_restore_for_copy", card_src)

        bake_cc = (root / "source/blender/editors/object/object_bake_api.cc").read_text(encoding="utf-8")
        self.assertNotIn("OBJECT_OT_angelo_bake_inputs", bake_cc)
        self.assertNotIn("ANGELO_OT_bake_maps_restore_for_copy", bake_cc)

        ctx_cc = (root / "source/blender/blenkernel/intern/context.cc").read_text(encoding="utf-8")
        idx = ctx_cc.index("ViewLayer *CTX_data_view_layer(const bContext *C)")
        body = ctx_cc[idx:idx + 1200]
        self.assertIn("if (scene == nullptr)", body)
        self.assertLess(body.index("if (scene == nullptr)"), body.index('ctx_data_pointer_verify(C, "view_layer"'))

        # r10 MUST 2: single-image commit latched under publish lock; watch opened via OPEN_SINGLE / queried via COMMITTED.
        self.assertIn('action == "OPEN_SINGLE"', bake_cc)
        self.assertIn('action == "COMMITTED"', bake_cc)
        commit_idx = bake_cc.index("static bool angelo_commit_tiles(BakeAPIRender &bkr)")
        commit_body = bake_cc[commit_idx:commit_idx + 2400]
        self.assertIn("committed.store(true", commit_body)

        # r10 NIT 1: relock_start is stamped strictly after evaluation_lock.emplace (acquisition to release).
        relock_block_idx = bake_cc.index("if (!evaluation_lock && bkr->inputs)")
        relock_block = bake_cc[relock_block_idx:relock_block_idx + 250]
        self.assertLess(
            relock_block.index("evaluation_lock.emplace(bkr->angelo_wm_job);"),
            relock_block.index("relock_start ="),
        )
        self.assertNotIn("relock_start =", bake_cc[relock_block_idx - 120:relock_block_idx])

        # r10 SHOULD 1: known-limit line documents editor copy paths that can proceed after bake recovery refuses.
        long_jobs_rst = (root / "doc/angelo/long_jobs.rst").read_text(encoding="utf-8")
        for phrase in ("Collection Duplicate", "Make Single User", "Material New from an existing material",
                       "Make Local", "library-override"):
            self.assertIn(phrase, long_jobs_rst)

        # r13 MUST (cage rename): post-invoke transform guard uses captured custom_cage_object, never BLI_findstring;
        # every BLI_findstring in object_bake_api.cc sits strictly inside invoke/exec init functions.
        tc_start = bake_cc.index("static bool angelo_bake_transforms_check(")
        tc_end = bake_cc.index("static bool bake_object_check(", tc_start)
        tc_body = bake_cc[tc_start:tc_end]
        self.assertIn("bkr->custom_cage_object", tc_body)
        self.assertNotIn("BLI_findstring", tc_body)
        init_ranges = []
        for start_sig, end_sig in (
            ("static void angelo_passes_parse(", "static bool angelo_passes_check("),
            ("static void bake_init_api_data(", "static void bake_hold_native_inputs("),
        ):
            s = bake_cc.index(start_sig)
            e = bake_cc.index(end_sig, s)
            init_ranges.append((s, e))
        pos = 0
        found_findstring = 0
        while (pos := bake_cc.find("BLI_findstring", pos)) != -1:
            found_findstring += 1
            self.assertTrue(any(s <= pos < e for s, e in init_ranges),
                            f"post-invoke BLI_findstring at offset {pos} in object_bake_api.cc")
            pos += len("BLI_findstring")
        self.assertGreater(found_findstring, 0)

        # r13 SHOULD (commit-to-teardown sync): post-commit hold seam is gated behind --enable-event-simulate.
        self.assertIn('action == "HOLD_AFTER_COMMIT"', bake_cc)
        self.assertIn('action == "RELEASE_AFTER_COMMIT"', bake_cc)
        hold_idx = bake_cc.index('if (action == "HOLD_AFTER_COMMIT")')
        self.assertIn("G_FLAG_EVENT_SIMULATE", bake_cc[hold_idx:hold_idx + 220])
        jobs_cc = (root / "source/blender/python/intern/bpy_angelo_jobs.cc").read_text(encoding="utf-8")
        jobs_idx = jobs_cc.index('STREQ(action, "HOLD_AFTER_COMMIT")')
        self.assertIn('require_event_simulate("bake_inputs")', jobs_cc[jobs_idx:jobs_idx + 220])

    def test_lib_remap_drains_bake_before_clearing_changed_links(self):
        """BKE_libblock_remap_multiple_locked must drain any running bake holding a remapped ID (with Main unlocked)
        strictly before clearing remap_changed_links() and running libblock_remap_data(), so nested teardown remaps
        cannot poison the outer remap's instancing-cycle repair."""
        root = HERE.parents[2]
        remap_cc = (root / "source/blender/blenkernel/intern/lib_remap.cc").read_text(encoding="utf-8")
        start = remap_cc.index("void BKE_libblock_remap_multiple_locked(")
        end = remap_cc.index("void BKE_libblock_remap_multiple_raw(", start)
        body = remap_cc[start:end]
        unlock_idx = body.index("BKE_main_unlock(bmain);")
        drain_idx = body.index("bake_before_id_edit(bmain, *old_id, BakeInputEdit::Remap);")
        lock_idx = body.index("BKE_main_lock(bmain);")
        clear_idx = body.index("remap_changed_links_clear();")
        remap_idx = body.index("libblock_remap_data(")
        fix_idx = body.index("BKE_main_collections_instancing_cycles_fix(")
        self.assertLess(unlock_idx, drain_idx)
        self.assertLess(drain_idx, lock_idx)
        self.assertLess(lock_idx, clear_idx)
        self.assertLess(clear_idx, remap_idx)
        self.assertLess(remap_idx, fix_idx)
        self.assertIn("&remap_changed_links()", body[fix_idx:fix_idx + 240])


if __name__ == "__main__":
    unittest.main()
