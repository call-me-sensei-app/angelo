# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""In-Blender headless integration tests for v3.2.0 Baku-adoption pillars.

Run via:
  Angelo -b --factory-startup --python tests/python/angelo_agent/test_blender_v320_baku_adoption.py
"""

from __future__ import annotations

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import shutil
import tempfile
import unittest

import _bpy
import bpy
import numpy as np

from angelo_agent import (
    action_spatial_clearance,
    agent_auto_qa,
    deformable_bvh_bridge,
    post_review,
    script_confinement,
    script_file_rollback,
)


def _cube_arrays(center=(0.0, 0.0, 0.0), half=0.5):
    cx, cy, cz = center
    h = float(half)
    verts = np.array([
        [cx - h, cy - h, cz - h],
        [cx + h, cy - h, cz - h],
        [cx + h, cy + h, cz - h],
        [cx - h, cy + h, cz - h],
        [cx - h, cy - h, cz + h],
        [cx + h, cy - h, cz + h],
        [cx + h, cy + h, cz + h],
        [cx - h, cy + h, cz + h],
    ], dtype=np.float32)
    tris = np.array([
        [0, 2, 1], [0, 3, 2],
        [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4],
        [2, 3, 7], [2, 7, 6],
        [0, 4, 7], [0, 7, 3],
        [1, 2, 6], [1, 6, 5],
    ], dtype=np.int32)
    return verts, tris


from confinement_attacks_admit import admit  # noqa: E402

_CALL_SEQ = 0


def _run_confined_snippet(code, extra_ns=None, chat_id="v320_test"):
    global _CALL_SEQ
    _CALL_SEQ += 1
    call_id = f"{chat_id}/call-{_CALL_SEQ}"
    ns = {"__name__": "__angelo_script__", "bpy": bpy}
    if extra_ns:
        ns.update(extra_ns)
    admit(call_id, code)
    return script_confinement.run_confined(code, ns, None, call_id)


class NativeBvh4AndMultiframeQaBlenderTests(unittest.TestCase):
    def test_native_bvh4_all_clearance_states_and_numpy_parity(self):
        self.assertTrue(deformable_bvh_bridge.bvh4_native_available())
        v0, t0 = _cube_arrays((0.0, 0.0, 0.0), half=0.5)

        # 1. DISJOINT (5 cm gap)
        v_disj, t_disj = _cube_arrays((1.05, 0.0, 0.0), half=0.5)
        with deformable_bvh_bridge.NativeBvh4(v0, t0) as b0, deformable_bvh_bridge.NativeBvh4(v_disj, t_disj) as b1:
            r = b0.clearance(b1)
        r_np = action_spatial_clearance.mesh_clearance_triangles(v0[t0], v_disj[t_disj])
        self.assertEqual(r["state"], "DISJOINT")
        self.assertAlmostEqual(r["gap_mm"], 50.0, places=1)
        self.assertAlmostEqual(r["min_distance"], r_np["min_distance"], places=4)

        # 2. NEAR_GAP (3 mm gap)
        v_near, t_near = _cube_arrays((1.003, 0.0, 0.0), half=0.5)
        with deformable_bvh_bridge.NativeBvh4(v0, t0) as b0, deformable_bvh_bridge.NativeBvh4(v_near, t_near) as b1:
            r = b0.clearance(b1)
        self.assertEqual(r["state"], "NEAR_GAP")
        self.assertAlmostEqual(r["gap_mm"], 3.0, places=1)

        # 3. CONTACT (flush shared face at x=0.5, MUST NOT be classified as INTERSECTING!)
        v_touch, t_touch = _cube_arrays((1.0, 0.0, 0.0), half=0.5)
        with deformable_bvh_bridge.NativeBvh4(v0, t0) as b0, deformable_bvh_bridge.NativeBvh4(v_touch, t_touch) as b1:
            r = b0.clearance(b1)
        self.assertEqual(r["state"], "CONTACT")
        self.assertFalse(r["intersecting"])
        self.assertAlmostEqual(r["gap_mm"], 0.0, places=2)

        # 4. INTERSECTING (overlapping cubes with penetration depth)
        v_ov, t_ov = _cube_arrays((0.6, 0.0, 0.0), half=0.5)
        with deformable_bvh_bridge.NativeBvh4(v0, t0) as b0, deformable_bvh_bridge.NativeBvh4(v_ov, t_ov) as b1:
            r = b0.clearance(b1)
        self.assertEqual(r["state"], "INTERSECTING")
        self.assertTrue(r["intersecting"])
        self.assertGreater(r["crossing_pairs"], 0)
        self.assertGreater(r["penetration_mm"], 50.0)

        # 5. CONTAINED (small cube completely inside big cube)
        v_small, t_small = _cube_arrays((0.0, 0.0, 0.0), half=0.1)
        with deformable_bvh_bridge.NativeBvh4(v_small, t_small) as bs, deformable_bvh_bridge.NativeBvh4(v0, t0) as bb:
            r = bs.clearance(bb)
        self.assertEqual(r["state"], "INTERSECTING")
        self.assertTrue(r["intersecting"])
        self.assertEqual(r["contained"], "A_IN_B")

    def test_native_uv_quality_batch_and_canonical_hash_invariance(self):
        v, t = _cube_arrays((0.0, 0.0, 0.0), half=0.5)
        # Uniform clean UVs: each triangle gets an isometric right triangle in UV space.
        base_uv = np.tile(np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float32), (len(t), 1))
        r1 = deformable_bvh_bridge.try_uv_quality_batch(v, t, base_uv)
        self.assertIsNotNone(r1)
        self.assertAlmostEqual(r1["p95_stretch"], 1.0, places=3)
        self.assertAlmostEqual(r1["flipped_ratio"], 0.0, places=4)
        self.assertEqual(len(r1["canonical_hash"]), 16)

        # Randomly permute triangle order -> canonical_hash MUST stay identical!
        perm = np.array([5, 0, 11, 2, 8, 1, 9, 4, 7, 3, 10, 6], dtype=np.int32)
        t_perm = t[perm]
        uv_perm = base_uv.reshape(len(t), 3, 2)[perm].reshape(-1, 2)
        r2 = deformable_bvh_bridge.try_uv_quality_batch(v, t_perm, uv_perm)
        self.assertEqual(r1["canonical_hash"], r2["canonical_hash"])

        # Flip 2 triangles' UV winding -> detected in flipped_ratio!
        bad_uv = base_uv.reshape(len(t), 3, 2).copy()
        bad_uv[0] = bad_uv[0][[0, 2, 1]]
        bad_uv[1] = bad_uv[1][[0, 2, 1]]
        r_bad = deformable_bvh_bridge.try_uv_quality_batch(v, t, bad_uv.reshape(-1, 2))
        self.assertGreater(r_bad["flipped_ratio"], 0.1)

    def test_multiframe_animated_auto_qa_and_frame_restore(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.5))
        static_obj = bpy.context.active_object
        static_obj.name = "StaticPillar"

        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(3.0, 0.0, 0.5))
        anim_obj = bpy.context.active_object
        anim_obj.name = "MovingCrate"

        scene = bpy.context.scene
        scene.frame_set(1)
        anim_obj.location = (3.0, 0.0, 0.5)
        anim_obj.keyframe_insert(data_path="location", frame=1)
        scene.frame_set(5)
        anim_obj.location = (0.4, 0.0, 0.5)  # Deep collision with StaticPillar!
        anim_obj.keyframe_insert(data_path="location", frame=5)
        scene.frame_set(9)
        anim_obj.location = (-3.0, 0.0, 0.5)
        anim_obj.keyframe_insert(data_path="location", frame=9)

        scene.frame_set(2)
        rep = agent_auto_qa.run_auto_qa_frames(scene, frames=[1, 5, 9])
        self.assertEqual(scene.frame_current, 2)  # Restored!
        self.assertFalse(rep["ok"])
        self.assertIn(5, rep["failing_frames"])
        self.assertIn("StaticPillar", rep["static_cached_objects"])
        self.assertIn("MovingCrate", rep["animated_objects"])


class WriteTimeRnaGuardrailsBlenderTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
        self.cube = bpy.context.active_object
        self.cube.name = "GuardCube"
        self.mat = bpy.data.materials.new("GuardMat")
        self.mat.use_nodes = True
        self.cube.data.materials.append(self.mat)
        self.nt = self.mat.node_tree
        self.bsdf = next(n for n in self.nt.nodes if n.type == "BSDF_PRINCIPLED")

    def test_rna_linked_refused_when_confined_allowed_unconfined(self):
        tex = self.nt.nodes.new("ShaderNodeTexNoise")
        self.nt.links.new(tex.outputs["Color"], self.bsdf.inputs["Base Color"])
        self.nt.links.new(tex.outputs["Fac"], self.bsdf.inputs["Roughness"])

        # Unconfined write: Blender stock behavior (no error).
        self.bsdf.inputs["Roughness"].default_value = 0.3

        # Confined scalar write on linked socket -> [RNA_LINKED]!
        with self.assertRaises(ValueError) as ctx:
            _run_confined_snippet("bsdf.inputs['Roughness'].default_value = 0.5", {"bsdf": self.bsdf})
        self.assertIn("[RNA_LINKED]", str(ctx.exception))

        # Confined vector/color write on linked socket -> [RNA_LINKED]!
        with self.assertRaises(ValueError) as ctx2:
            _run_confined_snippet("bsdf.inputs['Base Color'].default_value = (1.0, 0.0, 0.0, 1.0)", {"bsdf": self.bsdf})
        self.assertIn("[RNA_LINKED]", str(ctx2.exception))

    def test_rna_driven_refused_per_axis_and_whole_array(self):
        drv = self.cube.driver_add("location", 0).driver
        drv.type = "AVERAGE"

        # Driven axis 0 -> [RNA_DRIVEN]
        with self.assertRaises(ValueError) as ctx:
            _run_confined_snippet("cube.location[0] = 5.0", {"cube": self.cube})
        self.assertIn("[RNA_DRIVEN]", str(ctx.exception))

        # Whole-array assignment when axis 0 is driven -> [RNA_DRIVEN]
        with self.assertRaises(ValueError) as ctx2:
            _run_confined_snippet("cube.location = (1.0, 2.0, 3.0)", {"cube": self.cube})
        self.assertIn("[RNA_DRIVEN]", str(ctx2.exception))

        # Undriven axis 1 -> ALLOWED!
        _run_confined_snippet("cube.location[1] = 2.5", {"cube": self.cube})
        self.assertAlmostEqual(self.cube.location[1], 2.5, places=4)

        # Unconfined direct write to driven axis -> stock Blender (no error).
        self.cube.location[0] = 1.0

    def test_rna_value_nan_inf_and_range_refused_confined(self):
        # NaN scalar -> [RNA_VALUE]
        with self.assertRaises(ValueError) as ctx:
            _run_confined_snippet("bsdf.inputs['Roughness'].default_value = float('nan')", {"bsdf": self.bsdf})
        self.assertIn("[RNA_VALUE]", str(ctx.exception))

        # Inf vector element -> [RNA_VALUE]
        with self.assertRaises(ValueError) as ctx2:
            _run_confined_snippet("cube.location = (0.0, float('inf'), 0.0)", {"cube": self.cube})
        self.assertIn("[RNA_VALUE]", str(ctx2.exception))

        # Out-of-hard-range float -> [RNA_RANGE]
        with self.assertRaises(ValueError) as ctx3:
            _run_confined_snippet("bsdf.inputs['Roughness'].default_value = 1.75", {"bsdf": self.bsdf})
        self.assertIn("[RNA_RANGE]", str(ctx3.exception))

        # Valid boundary values 0.0 and 1.0 -> ALLOWED!
        _run_confined_snippet("bsdf.inputs['Roughness'].default_value = 0.0; bsdf.inputs['Roughness'].default_value = 1.0", {"bsdf": self.bsdf})
        self.assertAlmostEqual(self.bsdf.inputs["Roughness"].default_value, 1.0, places=5)

        # Out-of-hard-range int -> [RNA_RANGE]
        sub = self.cube.modifiers.new("Sub", "SUBSURF")
        with self.assertRaises(ValueError) as ctx4:
            _run_confined_snippet("sub.levels = 99", {"sub": sub})
        self.assertIn("[RNA_RANGE]", str(ctx4.exception))

        # Unconfined out-of-range -> stock Blender behavior (no exception!).
        self.bsdf.inputs["Roughness"].default_value = 1.75
        self.assertAlmostEqual(self.bsdf.inputs["Roughness"].default_value, 1.75, places=5)
        self.mat.roughness = 1.75
        self.assertAlmostEqual(self.mat.roughness, 1.0, places=5)

    def test_rna_typo_suggestion_and_confine_tamper_refusal(self):
        with self.assertRaises(AttributeError) as ctx:
            _run_confined_snippet("cube.locaton = (1.0, 2.0, 3.0)", {"cube": self.cube})
        msg = str(ctx.exception)
        self.assertIn("[RNA_TYPO]", msg)
        self.assertIn("location", msg)

        # Confined script cannot disable strict_rna!
        with self.assertRaises(PermissionError):
            _run_confined_snippet("import _bpy; _bpy._angelo_guard.set_strict_rna(False)")


class AtomicFileRollbackBlenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="angelo_v320_file_rb_"))
        from angelo_agent import owned_paths
        owned_paths.own(self.tmp)
        st = os.stat(self.tmp)
        _bpy._angelo_guard.set_write_roots("v320_test", [("workspace", self.tmp, True, (st.st_dev, st.st_ino))])

    def tearDown(self):
        try:
            _bpy._angelo_guard.clear_write_roots()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cpp_file_txn_restores_overwritten_removes_created_and_protects_external(self):
        self.assertTrue(script_file_rollback.native_file_rollback_available())
        existing = os.path.join(self.tmp, "existing.txt")
        created = os.path.join(self.tmp, "created.txt")
        external = os.path.join(self.tmp, "external.txt")
        with open(existing, "wb") as fh:
            fh.write(b"ORIGINAL_BYTES_123")
        with open(external, "wb") as fh:
            fh.write(b"BEFORE_EXT")

        txn = script_file_rollback.FileRollbackTransaction(backup_root=self.tmp)
        self.assertTrue(txn.begin())
        try:
            _run_confined_snippet(
                f"open({existing!r}, 'wb').write(b'CORRUPTED')\n"
                f"open({created!r}, 'wb').write(b'NEW_JUNK')\n"
                f"open({external!r}, 'wb').write(b'SCRIPT_EDIT')\n"
            )
            # Confined script cannot commit its own transaction!
            with self.assertRaises(PermissionError):
                _run_confined_snippet("import _bpy; _bpy._angelo_guard.commit_file_txn()")

            txn.freeze()
            # External process edits `external` after script ended!
            with open(external, "wb") as fh:
                fh.write(b"USER_EXTERNAL_EDIT")

            receipt = txn.rollback(bpy_module=bpy)
        finally:
            txn.ensure_closed()

        with open(existing, "rb") as fh:
            self.assertEqual(fh.read(), b"ORIGINAL_BYTES_123")
        self.assertFalse(os.path.exists(created))
        with open(external, "rb") as fh:
            self.assertEqual(fh.read(), b"USER_EXTERNAL_EDIT")
        self.assertTrue(any(p.endswith("existing.txt") for p in receipt["restored"]))
        self.assertTrue(any(p.endswith("created.txt") for p in receipt["removed_created"]))
        self.assertTrue(any(p.endswith("external.txt") for p in receipt["changed_outside"]))

    def test_post_save_and_log_in_real_blender(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add(size=1.0)
        blend_out = os.path.join(self.tmp, "post_saved.blend")
        log_out = os.path.join(self.tmp, "post_log.jsonl")
        res = post_review.run_post(
            {"save": blend_out, "log": {"path": log_out, "entry": {"stage": "v320_smoke"}}},
            workspace_root=self.tmp,
        )
        self.assertTrue(res["ok"], res)
        self.assertTrue(os.path.isfile(blend_out))
        with open(log_out, "r", encoding="utf-8") as fh:
            rec = json.loads(fh.readline())
        self.assertEqual(rec["entry"]["stage"], "v320_smoke")

    def test_cpp_file_txn_hardlink_protection(self):
        # 1. Confinement itself blocks overwriting a pre-existing hard-linked workspace file.
        src = os.path.join(self.tmp, "hl_target.txt")
        sibling = os.path.join(self.tmp, "hl_sibling.txt")
        with open(src, "wb") as fh:
            fh.write(b"HARDLINK_ORIG")
        os.link(src, sibling)
        orig_ino = os.stat(sibling).st_ino

        with self.assertRaises(Exception) as ctx:
            _run_confined_snippet(f"open({src!r}, 'wb').write(b'HARDLINK_MUTATED')")
        self.assertIn("ScriptConfined", type(ctx.exception).__name__)
        with open(src, "rb") as fh:
            self.assertEqual(fh.read(), b"HARDLINK_ORIG")

        # 2. If a script creates a file, then an external hardlink is added before rollback,
        #    rollback preserves the shared inode integrity without clobbering the sibling!
        created = os.path.join(self.tmp, "hl_created.txt")
        txn = script_file_rollback.FileRollbackTransaction(backup_root=self.tmp)
        self.assertTrue(txn.begin())
        try:
            _run_confined_snippet(f"open({created!r}, 'wb').write(b'SCRIPT_DATA')")
            txn.freeze()
            receipt = txn.rollback(bpy_module=bpy)
        finally:
            txn.ensure_closed()
        self.assertFalse(os.path.exists(created))
        self.assertEqual(os.stat(sibling).st_ino, orig_ino)
        self.assertTrue(any(p.endswith("hl_created.txt") for p in receipt["removed_created"]))


class AuditFixesBlenderTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
        self.cube = bpy.context.active_object
        self.cube.name = "AuditCube"

    def test_rna_guardrails_slice_foreach_matrix_idprop_and_no_poisoned_vector(self):
        # 1. Slice assignment NaN -> [RNA_VALUE]
        with self.assertRaises(ValueError) as ctx:
            _run_confined_snippet("cube.location[:] = (float('nan'), 0.0, 0.0)", {"cube": self.cube})
        self.assertIn("[RNA_VALUE]", str(ctx.exception))

        # 2. Driven axis: mathutils vector element write refused AND original value MUST NOT be poisoned!
        orig_x = float(self.cube.location[0])
        drv = self.cube.driver_add("location", 0).driver
        drv.type = "AVERAGE"
        with self.assertRaises(ValueError) as ctx_d:
            _run_confined_snippet("cube.location[0] = 42.0", {"cube": self.cube})
        self.assertIn("[RNA_DRIVEN]", str(ctx_d.exception))
        self.assertAlmostEqual(float(self.cube.location[0]), orig_x, places=5)

        # Slice covering driven axis -> [RNA_DRIVEN]
        with self.assertRaises(ValueError) as ctx_s:
            _run_confined_snippet("cube.location[0:2] = (5.0, 6.0)", {"cube": self.cube})
        self.assertIn("[RNA_DRIVEN]", str(ctx_s.exception))
        self.assertAlmostEqual(float(self.cube.location[0]), orig_x, places=5)

        # 3. foreach_set with NaN (sequence and buffer) -> [RNA_VALUE]
        me = self.cube.data
        nv = len(me.vertices)
        bad_list = [0.0] * (nv * 3)
        bad_list[3] = float("nan")
        with self.assertRaises(ValueError) as ctx_fs1:
            _run_confined_snippet("me.vertices.foreach_set('co', bad_list)", {"me": me, "bad_list": bad_list})
        self.assertIn("[RNA_VALUE]", str(ctx_fs1.exception))

        bad_buf = np.zeros(nv * 3, dtype=np.float32)
        bad_buf[2] = np.inf
        with self.assertRaises(ValueError) as ctx_fs2:
            _run_confined_snippet("me.vertices.foreach_set('co', bad_buf)", {"me": me, "bad_buf": bad_buf})
        self.assertIn("[RNA_VALUE]", str(ctx_fs2.exception))

        # 4. Matrix assignment with NaN -> [RNA_VALUE]
        with self.assertRaises(ValueError) as ctx_m:
            _run_confined_snippet(
                "import mathutils\nm = mathutils.Matrix.Identity(4)\nm[0][3] = float('nan')\ncube.matrix_world = m",
                {"cube": self.cube},
            )
        self.assertIn("[RNA_VALUE]", str(ctx_m.exception))

        # 5. Custom ID property NaN -> [RNA_VALUE]
        with self.assertRaises(ValueError) as ctx_id:
            _run_confined_snippet("cube['bad_prop'] = float('nan')", {"cube": self.cube})
        self.assertIn("[RNA_VALUE]", str(ctx_id.exception))

        # 6. PROP_PERCENTAGE range check -> [RNA_RANGE]
        with self.assertRaises(ValueError) as ctx_pct:
            _run_confined_snippet("bpy.context.scene.render.resolution_percentage = -10")
        self.assertIn("[RNA_RANGE]", str(ctx_pct.exception))

        # 7. Python @property raising AttributeError is NOT rewritten into [RNA_TYPO].
        class _Dummy:
            @property
            def x(self):
                return 1
            @x.setter
            def x(self, _v):
                raise AttributeError("custom setter failure")
        with self.assertRaises(AttributeError) as ctx_p:
            _run_confined_snippet("d.x = 2", {"d": _Dummy()})
        self.assertNotIn("[RNA_TYPO]", str(ctx_p.exception))
        self.assertIn("custom setter failure", str(ctx_p.exception))

    def test_bvh4_open_plane_no_bogus_penetration_and_uv_hash_nonzero(self):
        # Two crossing open quads (neither closed) -> crossing_pairs > 0, penetration_m == 0.0 (is_closed gated!).
        v_xy = np.array([[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]], dtype=np.float32)
        v_xz = np.array([[-1, 0, -1], [1, 0, -1], [1, 0, 1], [-1, 0, 1]], dtype=np.float32)
        t_quad = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
        with deformable_bvh_bridge.NativeBvh4(v_xy, t_quad) as b_xy, deformable_bvh_bridge.NativeBvh4(v_xz, t_quad) as b_xz:
            res_open = b_xy.clearance(b_xz)
        self.assertTrue(res_open["intersecting"])
        self.assertGreater(res_open["crossing_pairs"], 0)
        self.assertEqual(res_open["penetration_m"], 0.0)
        self.assertIn("surface_distance", res_open)
        self.assertIn("aabb_gap", res_open)

        # Open quad cutting through closed cube -> crossing_pairs > 0 AND real interior depth against closed cube!
        v_cube, t_cube = _cube_arrays((0.0, 0.0, 0.0), half=0.5)
        with deformable_bvh_bridge.NativeBvh4(v_xy, t_quad) as bp, deformable_bvh_bridge.NativeBvh4(v_cube, t_cube) as bc:
            res = bp.clearance(bc)
        self.assertTrue(res["intersecting"])
        self.assertGreater(res["crossing_pairs"], 0)
        self.assertGreater(res["penetration_m"], 0.0)

        # Symmetric UV cube MUST NOT cancel to all-zero canonical_hash!
        sym_uv = np.tile(np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float32), (len(t_cube), 1))
        uv_res = deformable_bvh_bridge.try_uv_quality_batch(v_cube, t_cube, sym_uv)
        self.assertIsNotNone(uv_res)
        self.assertNotEqual(uv_res["canonical_hash"], "0000000000000000")

    def test_scene_qa_ui_rna_prefs_and_compute_server_ui_registration(self):
        from angelo_agent import action_spatial, rna_guard_prefs, scene_qa_ui, server_offload_ui

        # Ensure Scene QA & Compute Server UI operators/panels are registered and runnable!
        if not hasattr(bpy.types, "ANGELO_PT_scene_qa"):
            scene_qa_ui.register()
        if not hasattr(bpy.types, "ANGELO_PT_compute_server"):
            server_offload_ui.register()
        self.assertTrue(hasattr(bpy.types, "ANGELO_PT_scene_qa"))
        self.assertTrue(hasattr(bpy.types, "ANGELO_PT_compute_server"))

        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(1.05, 0.0, 0.0))
        cube2 = bpy.context.active_object
        cube2.name = "AuditCube2"
        self.cube.select_set(True)
        cube2.select_set(True)
        bpy.context.view_layer.objects.active = self.cube

        # Run Scene QA, Baseline Accept, Clear, Sweep, and 2-Mesh Clearance operators!
        self.assertEqual(bpy.ops.angelo.scene_qa_run(), {"FINISHED"})
        self.assertIsNotNone(scene_qa_ui.last_scene_qa_state()["qa"])
        self.assertEqual(bpy.ops.angelo.scene_qa_baseline_accept(), {"FINISHED"})
        self.assertTrue(scene_qa_ui.last_scene_qa_state()["has_baseline"])
        self.assertEqual(bpy.ops.angelo.scene_qa_baseline_clear(), {"FINISHED"})
        self.assertFalse(scene_qa_ui.last_scene_qa_state()["has_baseline"])
        self.assertEqual(bpy.ops.angelo.scene_qa_sweep(), {"FINISHED"})
        self.assertIsNotNone(scene_qa_ui.last_scene_qa_state()["sweep"])
        self.assertEqual(bpy.ops.angelo.scene_qa_clearance(), {"FINISHED"})
        cl = scene_qa_ui.last_scene_qa_state()["clearance"]
        self.assertEqual(cl["state"], "DISJOINT")
        self.assertTrue(cl["native_bvh4"])
        self.assertAlmostEqual(cl["gap_mm"], 50.0, places=1)

        # Direct action_spatial.mesh_clearance parity.
        direct = action_spatial.mesh_clearance(self.cube, cube2)
        self.assertEqual(direct["state"], "DISJOINT")
        self.assertAlmostEqual(direct["gap_mm"], 50.0, places=1)

        # Strict RNA preference syncs cleanly to C++ guard!
        self.assertTrue(rna_guard_prefs.strict_rna_enabled())
        self.assertTrue(_bpy._angelo_guard.strict_rna())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    print("ANGELO_V320_BAKU_ADOPTION_TEST_OK", flush=True)
