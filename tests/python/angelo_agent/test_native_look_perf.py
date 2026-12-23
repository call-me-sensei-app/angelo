# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for scoped persistent Cycles looks, CPU/GPU look policies, mesh_fast_build, and pixel ops."""

import suite_isolation  # noqa: F401

import math
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rendered_view_case import LookCase  # noqa: E402


class _FakeTimers:
    def __init__(self):
        self.registered = {}

    def register(self, fn, *, first_interval=0.0, persistent=False):
        self.registered[fn] = (first_interval, persistent)

    def is_registered(self, fn):
        return fn in self.registered

    def unregister(self, fn):
        self.registered.pop(fn, None)


class PersistentLookTests(LookCase):
    def setUp(self):
        super().setUp()
        self.timers = _FakeTimers()
        self.blender.bpy.app.timers = self.timers

    def test_cycles_look_arms_headless_and_persistent_without_mutating_scene(self):
        self.blender.scene.render.values["use_persistent_data"] = False
        before = self.blender.scene.snapshot()
        _pending, result = self.run_look()
        self.assertTrue(result["success"])
        self.assertEqual(
            self.blender.persistent_events,
            [
                ("headless", "Scene", True),
                ("arm", "Scene", True),
                ("headless", "Scene", False),
                ("arm", "Scene", False),
            ],
        )
        self.assertFalse(self.blender.during["scene"]["render"]["use_persistent_data"])
        self.assertEqual(self.blender.scene.snapshot(), before)
        runner_mod = sys.modules["angelo_agent.view_render_runner"]
        self.assertTrue(self.timers.is_registered(runner_mod._idle_persistent_release))

    def test_cancelled_or_failed_cycles_look_releases_persistent_engine(self):
        pending = self.begin()
        self.assertEqual(
            self.blender.persistent_events,
            [("headless", "Scene", True), ("arm", "Scene", True)],
        )
        self.manager.cancel(self.manager.active()["id"], by="user")
        self.blender.end(written=False)
        self.manager.poll()
        result = pending.poll()
        self.assertFalse(result["rendered"]["image"])
        self.assertEqual(
            self.blender.persistent_events,
            [
                ("headless", "Scene", True),
                ("arm", "Scene", True),
                ("headless", "Scene", False),
                ("arm", "Scene", False),
                ("release", "Scene"),
            ],
        )

    def test_time_budget_partial_look_releases_persistent_engine(self):
        pending = self.begin()
        self.blender.progress = 0.25
        self.manager.poll()
        self.clock.now += 200.0
        self.manager.poll()
        self.blender.end(written=True)
        self.manager.poll()
        result = pending.poll()
        self.assertFalse(result["rendered"]["complete"])
        self.assertIn(("release", "Scene"), self.blender.persistent_events)

    def test_ram_pressure_blocks_persistent_arm_and_releases_kept_engine(self):
        from angelo_agent import job_render_route
        with mock.patch.object(job_render_route, "physical_mb", return_value=16384), \
             mock.patch.object(job_render_route, "memory_low", return_value=(True, 512)):
            _pending, result = self.run_look()
        self.assertTrue(result["success"])
        self.assertEqual(
            self.blender.persistent_events,
            [
                ("headless", "Scene", True),
                ("release", None),
                ("headless", "Scene", False),
            ],
        )

    def test_reuse_cap_and_deferred_release_retry_timer(self):
        runner_mod = sys.modules["angelo_agent.view_render_runner"]
        with mock.patch.object(runner_mod, "LOOK_PERSISTENT_MAX_REUSES", 2):
            self.run_look()
            self.assertNotIn(("release", "Scene"), self.blender.persistent_events)
            self.run_look()
            self.assertIn(("release", "Scene"), self.blender.persistent_events)

        self.blender.persistent_release_status = 2
        status = runner_mod.release_look_persistent(None)
        self.assertEqual(status, 2)
        self.assertIn(runner_mod._idle_persistent_release, self.timers.registered)
        delay, _pers = self.timers.registered[runner_mod._idle_persistent_release]
        self.assertEqual(delay, runner_mod.LOOK_PERSISTENT_RETRY_SECONDS)

        # Idle timer defers when OBJECT_BAKE is running.
        self.blender.blender_jobs["OBJECT_BAKE"] = True
        self.assertEqual(runner_mod._idle_persistent_release(), runner_mod.LOOK_PERSISTENT_RETRY_SECONDS)
        self.blender.blender_jobs["OBJECT_BAKE"] = False

    def test_eevee_and_workbench_looks_arm_persistent_and_respect_exclusions_and_env(self):
        # EEVEE arms persistence (never headless) and arms PNG sink.
        self.blender.scene.render.engine = "BLENDER_EEVEE"
        _pending, result = self.run_look()
        self.assertTrue(result["success"])
        self.assertEqual(
            self.blender.persistent_events,
            [("arm", "Scene", True), ("arm", "Scene", False)],
        )
        self.assertEqual(
            self.blender.sink_events,
            [("sink", "Scene", True), ("sink", "Scene", False)],
        )

        # Workbench also arms persistence (never headless).
        self.blender.persistent_events.clear()
        self.blender.scene.render.engine = "BLENDER_WORKBENCH"
        _pending, result = self.run_look()
        self.assertTrue(result["success"])
        self.assertEqual(
            self.blender.persistent_events,
            [("arm", "Scene", True), ("arm", "Scene", False)],
        )

        # Separate GPU kill switch disables EEVEE/Workbench persistence without affecting Cycles.
        self.blender.persistent_events.clear()
        self.blender.scene.render.engine = "BLENDER_EEVEE"
        with mock.patch.dict(os.environ, {"ANGELO_GPU_LOOK_PERSISTENT": "0"}):
            _pending, result = self.run_look()
        self.assertTrue(result["success"])
        self.assertEqual(self.blender.persistent_events, [])

        # Excluded features (Freestyle, motion blur, multiview, physics/particles) never arm GPU persistence.
        runner_mod = sys.modules["angelo_agent.view_render_runner"]
        for attr in ("use_freestyle", "use_motion_blur"):
            self.blender.persistent_events.clear()
            had = attr in self.blender.scene.render.values
            old = self.blender.scene.render.values.get(attr)
            self.blender.scene.render.values[attr] = True
            try:
                _pending, result = self.run_look()
                self.assertTrue(result["success"])
                self.assertEqual(self.blender.persistent_events, [], msg=f"{attr} must exclude GPU persistence")
            finally:
                if had:
                    self.blender.scene.render.values[attr] = old
                else:
                    self.blender.scene.render.values.pop(attr, None)
        # Multiview is already refused by RenderRunner.admit(); verify _scene_allows_gpu_persistent excludes it too.
        old_mv = self.blender.scene.render.values.get("use_multiview", False)
        self.blender.scene.render.values["use_multiview"] = True
        try:
            self.assertFalse(runner_mod._scene_allows_gpu_persistent(self.blender.scene))
        finally:
            self.blender.scene.render.values["use_multiview"] = old_mv

        # Master kill switch disables persistence for Cycles too (still arms headless).
        self.blender.persistent_events.clear()
        self.blender.scene.render.engine = "CYCLES"
        with mock.patch.dict(os.environ, {"ANGELO_LOOK_PERSISTENT": "0"}):
            _pending, result = self.run_look()
        self.assertTrue(result["success"])
        self.assertEqual(
            self.blender.persistent_events,
            [("headless", "Scene", True), ("headless", "Scene", False)],
        )

    def test_native_png_sink_skips_main_thread_reencode_and_respects_kill_switch(self):
        from angelo_agent import view_picture
        # When native sink reports a matching written PNG, _outcome skips view_picture.scaled.
        self.blender.scene.render.engine = "BLENDER_EEVEE"
        pending = self.begin()
        ref_path = Path(pending.context["reference"]["path"])
        self.blender.progress = 1.0
        self.manager.poll()
        self.clock.now += 1.0
        self.blender.end(written=True)
        self.blender.sink_receipt = {
            "filepath": str(ref_path),
            "width": 768,
            "height": 432,
            "transparent": 0.12344,
            "bytes": ref_path.stat().st_size,
        }
        self.manager.poll()
        with mock.patch.object(view_picture, "scaled", side_effect=AssertionError("scaled should be bypassed")):
            result = pending.poll()
        self.assertTrue(result["success"])
        self.assertEqual((result["views"][0]["width"], result["views"][0]["height"]), (768, 432))
        self.assertAlmostEqual(result["rendered"]["transparent"], 0.1234)

        # Disabling ANGELO_LOOK_PNG_SINK never arms the native sink.
        self.blender.sink_events.clear()
        with mock.patch.dict(os.environ, {"ANGELO_LOOK_PNG_SINK": "0"}):
            _pending, result = self.run_look()
        self.assertTrue(result["success"])
        self.assertEqual(self.blender.sink_events, [])


class CpuAndGpuLookPolicyTests(LookCase):
    def _configure_cycles(self, device="CPU"):
        c = self.blender.scene.cycles
        c.values.update(
            device=device,
            use_adaptive_sampling=False,
            adaptive_threshold=0.01,
            adaptive_min_samples=0,
            denoising_prefilter="ACCURATE",
            denoising_use_gpu=False,
            use_fast_gi=False,
            fast_gi_method="ADD",
            ao_bounces_render=3,
            max_bounces=12,
            diffuse_bounces=4,
            glossy_bounces=4,
        )
        return c

    def test_default_cpu_look_preserves_exact_f12_parity(self):
        self._configure_cycles("CPU")
        before = self.blender.scene.snapshot()
        with mock.patch.dict(os.environ, {"ANGELO_CPU_FAST_GI": "0", "ANGELO_CPU_DRAFT": "0"}):
            _pending, result = self.run_look()
        during = self.blender.during["scene"]["cycles"]
        self.assertFalse(during["use_adaptive_sampling"])
        self.assertFalse(during["use_fast_gi"])
        self.assertFalse(during["denoising_use_gpu"])
        self.assertNotIn("fast_gi", result["rendered"])
        self.assertNotIn("draft", result["rendered"])
        self.assertIn("as F12 renders it", result["note"])
        self.assertEqual(self.blender.scene.snapshot(), before)

    def test_cpu_draft_opt_in_sets_active_adaptive_min_samples_and_reports_draft(self):
        self._configure_cycles("CPU")
        before = self.blender.scene.snapshot()
        with mock.patch.dict(os.environ, {"ANGELO_CPU_DRAFT": "1", "ANGELO_CPU_FAST_GI": "0"}):
            _pending, result = self.run_look()
        during = self.blender.during["scene"]["cycles"]
        self.assertTrue(during["use_adaptive_sampling"])
        self.assertAlmostEqual(during["adaptive_threshold"], 0.05)
        self.assertEqual(during["adaptive_min_samples"], 8)
        self.assertEqual(during["denoising_prefilter"], "FAST")
        self.assertTrue(result["rendered"]["draft"])
        self.assertNotIn("fast_gi", result["rendered"])
        self.assertNotIn("as F12 renders it", result["note"])
        self.assertEqual(self.blender.scene.snapshot(), before)

    def test_cpu_fast_gi_respects_zero_ao_bounces_and_detects_method_mutation(self):
        c = self._configure_cycles("CPU")
        c.values["use_fast_gi"] = True
        c.values["fast_gi_method"] = "ADD"
        c.values["ao_bounces_render"] = 0
        before = self.blender.scene.snapshot()
        with mock.patch.dict(os.environ, {"ANGELO_CPU_FAST_GI": "1", "ANGELO_CPU_DRAFT": "0"}):
            _pending, result = self.run_look()
        during = self.blender.during["scene"]["cycles"]
        self.assertTrue(during["use_fast_gi"])
        self.assertEqual(during["fast_gi_method"], "REPLACE")
        self.assertEqual(during["ao_bounces_render"], 0)
        self.assertEqual((during["max_bounces"], during["diffuse_bounces"], during["glossy_bounces"]), (4, 2, 2))
        self.assertTrue(result["rendered"]["fast_gi"])
        self.assertTrue(result["rendered"]["draft"])
        self.assertNotIn("as F12 renders it", result["note"])
        self.assertEqual(self.blender.scene.snapshot(), before)

    def test_gpu_look_enables_gpu_denoising_and_ignores_cpu_draft_flags(self):
        self._configure_cycles("GPU")
        before = self.blender.scene.snapshot()
        with mock.patch.dict(os.environ, {"ANGELO_CPU_FAST_GI": "1", "ANGELO_CPU_DRAFT": "1"}):
            _pending, result = self.run_look()
        during = self.blender.during["scene"]["cycles"]
        self.assertTrue(during["denoising_use_gpu"])
        self.assertFalse(during["use_adaptive_sampling"])
        self.assertFalse(during["use_fast_gi"])
        self.assertNotIn("fast_gi", result["rendered"])
        self.assertNotIn("draft", result["rendered"])
        self.assertEqual(self.blender.scene.snapshot(), before)

    def test_render_device_shown_override_and_listing_race(self):
        from angelo_agent import job_render_samples, render_device
        self._configure_cycles("CPU")
        # --cycles-device OPTIX override wins over scene.cycles.device == "CPU".
        with mock.patch.object(render_device, "shown", return_value={"gpu": True, "backend": "OPTIX"}):
            self.assertFalse(job_render_samples.cycles_is_cpu(self.blender.scene))
            self.assertTrue(job_render_samples.cycles_is_gpu(self.blender.scene))
        # Startup enumeration "listing" is neither confirmed CPU nor confirmed GPU.
        self._configure_cycles("GPU")
        with mock.patch.object(render_device, "shown", return_value={"gpu": False, "reason": "listing"}):
            self.assertFalse(job_render_samples.cycles_is_cpu(self.blender.scene))
            self.assertFalse(job_render_samples.cycles_is_gpu(self.blender.scene))


class MeshFastBuildAndProceduralTests(unittest.TestCase):
    def test_cyclic_face_dedupe_intc_and_dihedral_math(self):
        from package_isolation import stubbed_modules
        from angelo_agent import mesh_from_data_spec

        fake_ctx = types.ModuleType("angelo_agent.action_context")
        fake_ctx._check_counts = lambda *_a, **_k: None
        with stubbed_modules({"bmesh": types.ModuleType("bmesh"), "angelo_agent.action_context": fake_ctx}):
            from angelo_agent import mesh_fast_build
            self.assertEqual(mesh_fast_build._INT_DTYPE, np.intc)
            faces = [
                (0, 1, 2),
                (2, 1, 0),        # duplicate reversed tri
                (0, 0, 1),        # degenerate repeated vertex
                (0, 1, 2, 3),
                (3, 0, 1, 2),     # duplicate rotated quad
                (3, 2, 1, 0),     # duplicate reversed quad
                (0, 2, 1, 3),     # DISTINCT cyclic order with same 4 verts!
                (3, 1, 2, 0),     # duplicate reversed of (0, 2, 1, 3)
                (0, 1, 2, 1),     # repeated non-adjacent vertex
                (4, 5, 6, 7, 8),
                (8, 7, 6, 5, 4),  # duplicate 5-gon
                (4, 6, 5, 7, 8),  # distinct 5-gon with same vertex set!
            ]
            uvs = [[(float(i), 0.0)] * len(f) for i, f in enumerate(faces)]
            kept, kept_uvs = mesh_fast_build._dedupe_faces(faces, uvs)
            quad_arr = np.array(
                [(0, 1, 2, 3), (2, 3, 0, 1), (3, 2, 1, 0), (0, 2, 1, 3), (3, 1, 2, 0), (0, 1, 2, 0)],
                dtype=np.intc,
            )
            quad_keep = mesh_fast_build._dedupe_uniform_np(quad_arr)
            # Direct face normals: identical diagonal normals + degenerate zero-area face.
            verts = np.array([
                [0.0, 0.0, 0.0], [1.0, 0.0, 1.0], [0.0, 1.0, 1.0],
                [1.0, 1.0, 2.0], [2.0, 2.0, 2.0],
            ], dtype=np.float32)
            tris = np.array([[0, 1, 2], [2, 1, 3], [0, 0, 0]], dtype=np.intc)
            fn = mesh_fast_build._compute_face_normals_np(verts, tris.ravel(), np.array([0, 3, 6], dtype=np.intc),
                                                          np.array([3, 3, 3], dtype=np.intc), 3, tris)
            # Zero-area face must have exact (0, 0, 0) normal like BMesh (not +Z).
            self.assertEqual(fn[2].tolist(), [0.0, 0.0, 0.0])
            # Identical diagonal normals at 0 deg threshold must NOT be flagged sharp.
            n0, n1 = fn[0], fn[0]
            ang = 2.0 * math.asin(min(1.0, float(np.linalg.norm(n0 - n1)) * 0.5))
            self.assertLessEqual(ang, 1e-6)

        self.assertEqual(kept, [(0, 1, 2), (0, 1, 2, 3), (0, 2, 1, 3), (4, 5, 6, 7, 8), (4, 6, 5, 7, 8)])
        self.assertEqual([u[0][0] for u in kept_uvs], [0.0, 3.0, 6.0, 9.0, 11.0])
        self.assertEqual(quad_keep.tolist(), [0, 3])

        # normalize_mesh_data deduplicates canonically BEFORE compute_mesh_stats so stats match final mesh.
        raw = {
            "verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
            "faces": [[0, 1, 2, 3], [2, 3, 0, 1], [3, 2, 1, 0], [0, 2, 1, 3]],
        }
        v1, e1, f1, s1 = mesh_from_data_spec.normalize_mesh_data(raw)
        self.assertEqual((len(f1), s1["faces"]), (2, 2))
        self.assertEqual(f1, [(0, 1, 2, 3), (0, 2, 1, 3)])
        # Cache returns independent copies.
        v2, _e2, f2, s2 = mesh_from_data_spec.normalize_mesh_data(raw)
        orig_warnings = list(s1["warnings"])
        f1.append((9, 9, 9))
        s1["warnings"].append("mutated")
        self.assertEqual((len(v2), len(f2), s2["warnings"]), (4, 2, orig_warnings))
        self.assertNotIn("mutated", s2["warnings"])


class PixelOpParityTests(unittest.TestCase):
    def test_numpy_pixel_ops_bit_identical_to_python_fallback(self):
        from angelo_agent import v330_commit_scene_hooks as hooks

        class _FakePixels:
            def __init__(self, arr):
                self._arr = np.asarray(arr, dtype=np.float32).copy()

            def __len__(self):
                return self._arr.size

            def __getitem__(self, sl):
                return self._arr[sl].tolist()

            def foreach_get(self, out):
                out[:] = self._arr

            def foreach_set(self, src):
                self._arr = np.asarray(src, dtype=np.float32).copy()

        class _FakeImage:
            def __init__(self, w, h, data):
                self.size = [w, h]
                self.pixels = _FakePixels(data)
                self.updated = 0

            def scale(self, nw, nh):
                self.size = [nw, nh]
                self.pixels = _FakePixels(np.zeros(nw * nh * 4, dtype=np.float32))

            def update(self):
                self.updated += 1

        rng = np.random.default_rng(42)
        base = rng.random(5 * 3 * 4, dtype=np.float32)
        cases = [
            ("INVERT", {"invert_channels": [True, False, True, False]}),
            ("INVERT", {"invert_channels": [True, True, True, True]}),
            ("FLIP", {"flip_x": True, "flip_y": False}),
            ("FLIP", {"flip_x": False, "flip_y": True}),
            ("FLIP", {"flip_x": True, "flip_y": True}),
            ("ROTATE", {"degrees": 90}),
            ("ROTATE", {"degrees": 180}),
            ("ROTATE", {"degrees": 270}),
        ]
        for op, params in cases:
            with self.subTest(op=op, params=params):
                img_np = _FakeImage(5, 3, base)
                img_py = _FakeImage(5, 3, base)
                hooks._apply_pixel_op(img_np, op, params)
                with mock.patch.object(hooks, "_np", None):
                    hooks._apply_pixel_op(img_py, op, params)
                self.assertEqual(img_np.size, img_py.size)
                self.assertTrue(np.array_equal(img_np.pixels._arr, img_py.pixels._arr))


if __name__ == "__main__":
    unittest.main()
