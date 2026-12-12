# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Targeted host regression tests for all v2.4.0 RC1 L2 clothing-refit audit findings.

Runs with host Python (no Blender required) and verifies:
- L2-02/L2-03/L2-04 + Astra L2-06: Basis shape_key_name refusal in spec & validation
- L2-05: Per-garment default mask group & modifier naming
- L2-07: Staged cloth_refit_clipping_fix refusal for undeclared/non-owned/linked armatures
- L2-09 + Astra L2-12 + Neon L2-02: True XPBD stiffness/bend responsiveness, NaN/Inf guards, scale epsilons
- L2-10 + Astra L2-16: Collinear/zero-area triangle frame rejection & centroid translation fallback
- L2-12 + Astra L2-10: Subframe preservation & frame-first conditional frame_set in restore_pose
- L2-15 + Astra L2-02 + Neon INT-02: Anti-OOM dense memory bound, sparse top-K smoothing, work_counts scaling
- L2-16 + Neon L2-05: OverflowError -> LIMIT_EXCEEDED and face-less body refusal in staged kernels
- L2-20: preserve_rigid_islands schema & UI bridge forwarding
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import math
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from host_test_policy import required_skip  # noqa: E402
from angelo_agent import cloth_refit_spec as spec  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None

OBJ_GARM = "doc:object:garment01"
OBJ_BODY = "doc:object:body01"
OBJ_ARM = "doc:object:armature01"


class ClothRefitSpecAndStagedRegressionTests(unittest.TestCase):
    def test_basis_shape_key_name_refused(self):
        with self.assertRaises(ValueError):
            spec.refit_shape_key_name("Hero", "Basis")
        with self.assertRaises(ValueError):
            spec.refit_shape_key_name("Hero", "  Basis  ")
        for kind in ("cloth_refit_avatar", "cloth_refit_export_toggle"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                validate_operation({
                    "kind": kind,
                    "target": OBJ_GARM,
                    "parameters": {"body_object": OBJ_BODY, "shape_key_name": "Basis"},
                })

    def test_per_garment_mask_defaults_and_work_counts(self):
        self.assertEqual(spec.mask_group_name("Shirt"), "angelo_covered_Shirt")
        self.assertEqual(spec.mask_group_name("Pants"), "angelo_covered_Pants")
        self.assertEqual(spec.mask_modifier_name(None, garment_name="Shirt"), "angelo_hide_Shirt")
        self.assertEqual(spec.mask_modifier_name(None, garment_name="Pants"), "angelo_hide_Pants")
        self.assertEqual(spec.mask_group_name("Shirt", "custom_grp"), "custom_grp")
        self.assertEqual(spec.mask_modifier_name("custom_mod", garment_name="Shirt"), "custom_mod")

        # Schema defaults leave mask_group=None (per-garment) and expose preserve_rigid_islands
        op_clip = validate_operation({
            "kind": "cloth_refit_clipping_fix",
            "target": OBJ_GARM,
            "parameters": {"body_object": OBJ_BODY},
        })
        self.assertIsNone(op_clip["parameters"]["mask_group"])
        self.assertTrue(op_clip["parameters"]["preserve_rigid_islands"])

        op_exp = validate_operation({
            "kind": "cloth_refit_export_toggle",
            "target": OBJ_GARM,
            "parameters": {"body_object": OBJ_BODY},
        })
        self.assertIsNone(op_exp["parameters"]["mask_group"])

        # Neon INT-02: cloth_refit_work_counts reflects real work scaling (not a no-op)
        base = (1000, 2000, 1000)
        v_low, _, _ = spec.cloth_refit_work_counts("cloth_refit_avatar", {"sim_steps": 0, "transfer_weights": False}, base)
        v_hi, _, _ = spec.cloth_refit_work_counts("cloth_refit_avatar", {"sim_steps": 60, "weight_smooth_iters": 20, "transfer_weights": True}, base)
        self.assertEqual(v_low, 1000)
        self.assertGreater(v_hi, v_low * 8)
        self.assertEqual(spec.MAX_SIM_SUBSTEPS, 180)
        v_long, _, _ = spec.cloth_refit_work_counts(
            "cloth_refit_avatar", {"sim_steps": 180, "weight_smooth_iters": 20, "transfer_weights": True}, base)
        self.assertGreater(v_long, v_hi)

        vc_std, _, _ = spec.cloth_refit_work_counts("cloth_refit_clipping_fix", {"pose_profile": "LOWER_BODY", "max_iterations": 2}, base)
        vc_full, _, _ = spec.cloth_refit_work_counts(
            "cloth_refit_clipping_fix",
            {"pose_profile": "FULL", "frame_start": 1, "frame_end": 21, "frame_step": 5, "max_iterations": 12},
            base,
        )
        self.assertGreater(vc_full, vc_std * 2)

        ve_min, _, _ = spec.cloth_refit_work_counts("cloth_refit_export_toggle", {"sync_body_shape_keys": False, "mask_covered_body": False}, base)
        ve_sync, _, _ = spec.cloth_refit_work_counts("cloth_refit_export_toggle", {"sync_body_shape_keys": True, "mask_covered_body": True}, base)
        self.assertGreater(ve_sync, ve_min)

    def test_l2_07_staged_clipping_refuses_unowned_or_linked_armature_and_overflow(self):
        fake_bpy = types.ModuleType("bpy")
        fake_bpy.types = SimpleNamespace(Operator=object, Object=object, Mesh=object, Armature=object)
        fake_bpy.props = SimpleNamespace(
            StringProperty=lambda **kw: None, BoolProperty=lambda **kw: None,
            FloatVectorProperty=lambda **kw: None,
            FloatProperty=lambda **kw: None, IntProperty=lambda **kw: None, EnumProperty=lambda **kw: None,
        )
        fake_bpy.utils = SimpleNamespace(register_class=lambda c: None, unregister_class=lambda c: None, escape_identifier=lambda s: s)
        fake_mathutils = types.ModuleType("mathutils")
        fake_mathutils.Vector = lambda *a: a
        fake_mathutils.Matrix = lambda *a: a
        fake_mathutils.Euler = lambda *a: a
        fake_mathutils.Quaternion = lambda *a: a
        fake_bmesh = types.ModuleType("bmesh")
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "mathutils": fake_mathutils, "bmesh": fake_bmesh}):
            import importlib
            for mod_name in ("angelo_agent.action_cloth_refit_ops", "angelo_agent.action_budget", "angelo_agent.action_context"):
                sys.modules.pop(mod_name, None)
            kops = importlib.import_module("angelo_agent.action_cloth_refit_ops")

            def _fake_mesh_obj(name, n_verts=16, n_polys=8, arm_mod=None, library=None):
                mods = [SimpleNamespace(type="ARMATURE", object=arm_mod)] if arm_mod is not None else []
                data = SimpleNamespace(
                    vertices=[None] * n_verts, polygons=[None] * n_polys,
                    shape_keys=None, library=library, override_library=None,
                )
                return SimpleNamespace(
                    name=name, type="MESH", data=data, modifiers=mods, parent=None,
                    library=library, override_library=None, session_uid=hash(name) & 0xFFFF,
                )

            live_arm = SimpleNamespace(
                name="LiveRig", type="ARMATURE",
                data=SimpleNamespace(library=None, override_library=None),
                library=None, override_library=None, session_uid=777,
            )
            linked_arm = SimpleNamespace(
                name="LinkedRig", type="ARMATURE",
                data=SimpleNamespace(library="lib.blend", override_library=None),
                library="lib.blend", override_library=None, session_uid=888,
            )
            garment = _fake_mesh_obj("StageShirt")
            body = _fake_mesh_obj("StageBody", arm_mod=live_arm)
            body_linked = _fake_mesh_obj("StageBodyL", arm_mod=linked_arm)
            body_faceless = _fake_mesh_obj("FaceLessBody", n_verts=16, n_polys=0)

            def _ctx(objs_map, owned):
                return SimpleNamespace(
                    resolve=lambda ref: objs_map[ref],
                    owned_ids=list(owned),
                    scene=SimpleNamespace(),
                    view_layer=SimpleNamespace(depsgraph=SimpleNamespace()),
                    extras={"live_names": {OBJ_GARM: "Shirt", OBJ_BODY: "Body"}},
                )

            op_no_arm = validate_operation({
                "kind": "cloth_refit_clipping_fix", "target": OBJ_GARM,
                "parameters": {"body_object": OBJ_BODY},
            })
            op_with_arm = validate_operation({
                "kind": "cloth_refit_clipping_fix", "target": OBJ_GARM,
                "parameters": {"body_object": OBJ_BODY, "armature": OBJ_ARM},
            })

            with mock.patch.object(kops, "_mesh", lambda *a, **kw: None), \
                 mock.patch.object(kops, "_require_private_keys", lambda *a, **kw: None), \
                 mock.patch.object(kops, "_update_stage", lambda *a, **kw: None), \
                 mock.patch.object(kops, "_modifier_bound", lambda *a, **kw: None), \
                 mock.patch.object(kops, "_readback", lambda o, op, **kw: kw), \
                 mock.patch.object(kops, "detect_and_fix_clipping") as mock_clip:

                # 1. arm=None on rigged body -> live_arm NOT in owned_ids -> REFUSED before detect_and_fix_clipping!
                ctx_borrowed = _ctx({OBJ_BODY: body}, owned=[garment, body])
                with self.assertRaises(RefusalError) as cm:
                    kops.apply_cloth_refit_clipping_fix(ctx_borrowed, garment, op_no_arm)
                self.assertEqual(cm.exception.code, "UNSUPPORTED")
                mock_clip.assert_not_called()

                # 2. Linked armature declared -> REFUSED
                ctx_linked = _ctx({OBJ_BODY: body_linked, OBJ_ARM: linked_arm}, owned=[garment, body_linked, linked_arm])
                with self.assertRaises(RefusalError) as cm2:
                    kops.apply_cloth_refit_clipping_fix(ctx_linked, garment, op_with_arm)
                self.assertEqual(cm2.exception.code, "UNSUPPORTED")
                mock_clip.assert_not_called()

                # 3. Face-less body -> REFUSED with VALIDATION
                ctx_fl = _ctx({OBJ_BODY: body_faceless}, owned=[garment, body_faceless])
                with self.assertRaises(RefusalError) as cm3:
                    kops.apply_cloth_refit_clipping_fix(ctx_fl, garment, op_no_arm)
                self.assertEqual(cm3.exception.code, "VALIDATION")
                mock_clip.assert_not_called()

                # 4. Owned local armature declared -> ADMITTED, per-garment live mask names & preserve_rigid_islands forwarded
                mock_clip.return_value = {"clean": True, "masked_body_vertices": 0}
                ctx_owned = _ctx({OBJ_BODY: body, OBJ_ARM: live_arm}, owned=[garment, body, live_arm])
                kops.apply_cloth_refit_clipping_fix(ctx_owned, garment, op_with_arm)
                mock_clip.assert_called_once()
                kw = mock_clip.call_args.kwargs
                self.assertEqual(kw["mask_group"], "angelo_covered_Shirt")
                self.assertEqual(kw["mask_modifier"], "angelo_hide_Shirt")
                self.assertTrue(kw["preserve_rigid_islands"])

                # 5. OverflowError -> LIMIT_EXCEEDED
                mock_clip.side_effect = OverflowError("budget exceeded")
                with self.assertRaises(RefusalError) as cm4:
                    kops.apply_cloth_refit_clipping_fix(ctx_owned, garment, op_with_arm)
                self.assertEqual(cm4.exception.code, "LIMIT_EXCEEDED")

    def test_l2_12_restore_pose_subframe_and_conditional_frame_set(self):
        from angelo_agent.cloth_refit_poses import restore_pose, snapshot_pose

        events = []

        class _CopyVal:
            def __init__(self, v):
                self.v = v
            def copy(self):
                return _CopyVal(self.v)

        class _FakePB:
            def __init__(self, name):
                self.name = name
                self._loc = _CopyVal((0.0, 0.0, 0.0))
                self.rotation_mode = "XYZ"
                self.rotation_quaternion = _CopyVal((1.0, 0.0, 0.0, 0.0))
                self.rotation_euler = _CopyVal((0.7, 0.0, 0.0))
                self.rotation_axis_angle = (0.0, 0.0, 1.0, 0.0)
                self.scale = _CopyVal((1.0, 1.0, 1.0))

            @property
            def location(self):
                return self._loc

            @location.setter
            def location(self, val):
                events.append(("pose_restore", self.name))
                self._loc = val

        pb = _FakePB("chest")

        class _Bones(list):
            def get(self, name):
                return pb if name == "chest" else None

        arm = SimpleNamespace(pose=SimpleNamespace(bones=_Bones([pb])))

        class _FakeScene:
            frame_current = 10
            frame_subframe = 0.5
            def frame_set(self, frame, subframe=0.0):
                events.append(("frame_set", frame, subframe))
                self.frame_current = frame
                self.frame_subframe = subframe

        scene = _FakeScene()
        saved = snapshot_pose(arm, scene)
        self.assertEqual(saved[1], (10, 0.5))

        # No frame change -> frame_set MUST NOT be called (preserves unkeyed pose edits!)
        restore_pose(arm, scene, saved, restore_frame=False)
        self.assertEqual([e[0] for e in events], ["pose_restore"])
        self.assertEqual((scene.frame_current, scene.frame_subframe), (10, 0.5))

        # Frame changed -> frame_set MUST run FIRST with exact subframe, THEN pose restore!
        events.clear()
        scene.frame_current = 20
        scene.frame_subframe = 0.0
        restore_pose(arm, scene, saved, restore_frame=True)
        self.assertEqual(events[0], ("frame_set", 10, 0.5))
        self.assertEqual(events[1], ("pose_restore", "chest"))
        self.assertEqual((scene.frame_current, scene.frame_subframe), (10, 0.5))

    def test_l2_20_ui_bridge_forwards_preserve_rigid_islands(self):
        fake_ops = []
        fake_bpy = types.ModuleType("bpy")
        fake_bpy.types = SimpleNamespace(Operator=object)
        fake_bpy.props = SimpleNamespace(
            StringProperty=lambda **kw: None, BoolProperty=lambda **kw: None,
            FloatVectorProperty=lambda **kw: None,
            FloatProperty=lambda **kw: None, IntProperty=lambda **kw: None, EnumProperty=lambda **kw: None,
        )
        fake_bpy.ops = SimpleNamespace(
            angelo=SimpleNamespace(
                cloth_refit=lambda *a, **kw: fake_ops.append(("refit", kw)) or {"FINISHED"},
                cloth_refit_clipping=lambda *a, **kw: fake_ops.append(("clipping", kw)) or {"FINISHED"},
                cloth_refit_export=lambda *a, **kw: fake_ops.append(("export", kw)) or {"FINISHED"},
            )
        )
        fake_bpy.utils = SimpleNamespace(register_class=lambda c: None, unregister_class=lambda c: None)
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            import importlib
            sys.modules.pop("angelo_agent.cloth_refit_ui", None)
            cloth_refit_ui = importlib.import_module("angelo_agent.cloth_refit_ui")
            opts = {
                "align_mode": "AUTO", "fit_preset": "STANDARD", "match_rest_pose": True,
                "transfer_weights": True, "preserve_rigid_islands": False,
                "fix_mode": "HYBRID", "export_mode": "BOTH",
                "sync_body_shape_keys": True, "mask_covered_body": True,
            }
            cloth_refit_ui._invoke_op("fix_clipping", opts, "Shirt", "Body", has_armature=True)
            self.assertFalse(fake_ops[-1][1]["preserve_rigid_islands"])


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class ClothRefitMathRegressionTests(unittest.TestCase):
    def test_l2_09_xpbd_stiffness_sliders_and_nan_guards(self):
        from angelo_agent.cloth_refit_sim import solve_cloth_refit

        # Build a hanging cloth sheet pinned at top row, stretched by collision cylinder
        nx, nz = 6, 8
        verts = []
        for iz in range(nz):
            for ix in range(nx):
                verts.append([(ix - (nx - 1) * 0.5) * 0.05, -0.10, 0.8 + iz * 0.05])
        verts = np.asarray(verts, dtype=np.float64)
        edges, tris = [], []
        for iz in range(nz):
            for ix in range(nx):
                i = iz * nx + ix
                if ix + 1 < nx:
                    edges.append((i, i + 1))
                if iz + 1 < nz:
                    edges.append((i, i + nx))
                if ix + 1 < nx and iz + 1 < nz:
                    tris.append((i, i + 1, i + nx + 1))
                    tris.append((i, i + nx + 1, i + nx))
        edges = np.asarray(edges, dtype=np.int32)
        tris = np.asarray(tris, dtype=np.int32)
        pin_w = np.zeros(len(verts), dtype=np.float64)
        pin_w[-nx:] = 1.0  # Pin top row

        # Push middle vertices outward via curved body bump so stretch & bend stiffness actually resist
        def bump_sdf(points):
            pts = np.asarray(points, dtype=np.float64)
            c = np.array([0.0, -0.02, 0.98])
            diff = pts - c
            d = np.linalg.norm(diff, axis=1)
            safe = np.maximum(d, 1e-8)
            norms = diff / safe[:, None]
            rad = 0.16
            nearest = c + norms * rad
            return nearest, norms, d - rad

        v_soft, r_soft = solve_cloth_refit(
            verts, edges, tris, bump_sdf, pin_weights=pin_w,
            clearance_mm=2.0, stiffness=0.05, bend_stiffness=0.05, sim_steps=20,
        )
        v_stiff, r_stiff = solve_cloth_refit(
            verts, edges, tris, bump_sdf, pin_weights=pin_w,
            clearance_mm=2.0, stiffness=1.0, bend_stiffness=0.05, sim_steps=20,
        )
        # Stiff cloth must preserve edge lengths substantially better than soft cloth
        self.assertLess(r_stiff["edge_strain_mean"], r_soft["edge_strain_mean"] * 0.85)
        self.assertGreater(float(np.max(np.linalg.norm(v_stiff - v_soft, axis=1))), 0.004)

        # Bend stiffness must also meaningfully affect solved geometry
        v_floppy, _ = solve_cloth_refit(
            verts, edges, tris, bump_sdf, pin_weights=pin_w,
            clearance_mm=2.0, stiffness=0.5, bend_stiffness=0.0, sim_steps=20,
        )
        v_crisp, _ = solve_cloth_refit(
            verts, edges, tris, bump_sdf, pin_weights=pin_w,
            clearance_mm=2.0, stiffness=0.5, bend_stiffness=1.0, sim_steps=20,
        )
        self.assertGreater(float(np.max(np.linalg.norm(v_crisp - v_floppy, axis=1))), 0.002)

        # Astra L2-12: NaN input vertex MUST raise ValueError (never silently report 0 clips!)
        bad_verts = verts.copy()
        bad_verts[3, 1] = float("nan")
        with self.assertRaises(ValueError):
            solve_cloth_refit(bad_verts, edges, tris, bump_sdf, sim_steps=4)

        # Non-finite body_query output MUST raise ValueError
        def bad_sdf(points):
            n_q, nm_q, s_q = bump_sdf(points)
            s_q = s_q.copy()
            s_q[0] = float("nan")
            return n_q, nm_q, s_q

        with self.assertRaises(ValueError):
            solve_cloth_refit(verts, edges, tris, bad_sdf, sim_steps=4)

    def test_l2_10_collinear_triangle_frame_and_island_preservation(self):
        from angelo_agent.cloth_refit_align import _tri_frame_checked, apply_rigid_islands, bind_rigid_islands

        # Vertical collinear triangle (Astra L2-16 repro): must flag invalid AND return orthonormal basis
        origin, basis, ok = _tri_frame_checked(
            np.array([0.0, 0.0, 0.0]),
            np.array([0.0, 0.0, 1.0]),
            np.array([0.0, 0.0, 2.0]),
        )
        self.assertFalse(ok)
        np.testing.assert_allclose(basis.T @ basis, np.eye(3), atol=1e-9)
        self.assertAlmostEqual(float(np.linalg.det(basis)), 1.0, places=6)

        # Cloth with 1 collinear vertical triangle nearest the accessory + 1 valid triangle nearby
        verts = np.array([
            # Collinear vertical tri (0, 1, 2) near accessory
            [0.0, 0.0, 0.0], [0.0, 0.0, 0.5], [0.0, 0.0, 1.0],
            # Valid tri (3, 4, 5)
            [0.2, 0.0, 0.0], [0.4, 0.0, 0.0], [0.2, 0.2, 0.0],
            # Rigid accessory (6, 7)
            [0.02, 0.0, 0.5], [0.04, 0.02, 0.5],
        ], dtype=np.float64)
        tris = np.array([[0, 1, 2], [3, 4, 5]], dtype=np.int32)
        cloth_mask = np.array([True, True, True, True, True, True, False, False], dtype=bool)
        islands = [[6, 7]]

        bindings = bind_rigid_islands(verts, tris, cloth_mask, islands)
        self.assertEqual(tuple(bindings[0][1]), (3, 4, 5))  # Skipped collinear tri!
        v_copy = verts.copy()
        apply_rigid_islands(v_copy, bindings)
        np.testing.assert_allclose(v_copy[6], verts[6], atol=1e-9)
        np.testing.assert_allclose(v_copy[7], verts[7], atol=1e-9)

        # Even if ONLY collinear triangles exist (or host degenerates at apply time), island MUST NOT collapse!
        only_bad = np.array([[0, 1, 2]], dtype=np.int32)
        bad_bindings = bind_rigid_islands(verts, only_bad, cloth_mask, islands)
        v_moved = verts.copy()
        v_moved[:3, 0] += 0.5  # Translate host
        apply_rigid_islands(v_moved, bad_bindings)
        # Rigid internal separation preserved (no collapse to same point!)
        sep_before = float(np.linalg.norm(verts[7] - verts[6]))
        sep_after = float(np.linalg.norm(v_moved[7] - v_moved[6]))
        self.assertAlmostEqual(sep_after, sep_before, places=9)
        np.testing.assert_allclose(v_moved[6], verts[6] + np.array([0.5, 0.0, 0.0]), atol=1e-9)

    def test_l2_15_dense_oom_guard_and_sparse_4096_bones(self):
        from angelo_agent.cloth_refit_weight_math import (
            _check_dense_budget,
            prune_and_normalize_sparse,
            smooth_weights_sparse,
            unify_rigid_islands_sparse,
        )

        # Astra L2-02: 150,000 verts x 4,096 bones MUST be rejected before allocation with OverflowError!
        with self.assertRaises(OverflowError):
            _check_dense_budget(150_000, 4096, factor=3)

        # Sparse (N, K) pipeline handles bone indices up to 4,095 with tiny O(N*K) memory!
        n, k = 64, 8
        g_idx = np.full((n, k), -1, dtype=np.int32)
        g_val = np.zeros((n, k), dtype=np.float64)
        for i in range(n):
            base_bone = (i * 60) % 4080
            for j in range(6):
                g_idx[i, j] = base_bone + j
                g_val[i, j] = float(6 - j)
            g_val[i] /= g_val[i].sum()
        edges = np.array([(i, i + 1) for i in range(n - 1)], dtype=np.int32)
        cloth_mask = np.ones(n, dtype=bool)
        cloth_mask[-4:] = False
        islands = [[n - 4, n - 3, n - 2, n - 1]]
        verts = np.zeros((n, 3), dtype=np.float64)

        sm_i, sm_v = smooth_weights_sparse(g_idx, g_val, edges, cloth_mask=cloth_mask, iterations=4)
        sm_i, sm_v = unify_rigid_islands_sparse(sm_i, sm_v, verts, islands)
        fin_i, fin_v = prune_and_normalize_sparse(sm_i, sm_v, max_influences=4)

        self.assertEqual(fin_i.shape, (n, 4))
        self.assertLess(float(np.max(np.abs(fin_v.sum(axis=1) - 1.0))), 1e-6)
        # Rigid island rows are identical
        for vi in islands[0][1:]:
            np.testing.assert_array_equal(fin_i[vi], fin_i[islands[0][0]])
            np.testing.assert_allclose(fin_v[vi], fin_v[islands[0][0]], atol=1e-9)

    def test_p0_1_region_classification_a_pose_blouse_skirt_pants(self):
        from angelo_agent.cloth_refit_rigid import classify_garment_region

        def _tube_ring_mesh(rings_xyz):
            verts, edges = [], []
            n_seg = len(rings_xyz[0])
            for r_i, ring in enumerate(rings_xyz):
                base = len(verts)
                verts.extend(ring)
                for k in range(n_seg):
                    edges.append((base + k, base + (k + 1) % n_seg))
                    if r_i > 0:
                        edges.append((base - n_seg + k, base + k))
            return np.asarray(verts, dtype=np.float64), np.asarray(edges, dtype=np.int32)

        def _append_mesh(v_list, e_list, nv, ne):
            off = sum(len(v) for v in v_list)
            v_list.append(nv)
            e_list.append(ne + off)

        # 1. A-pose sleeved blouse whose cuffs widen downward past torso width
        bl_v, bl_e = [], []
        torso_rings = [
            [(0.14 * np.cos(2 * np.pi * k / 16), 0.10 * np.sin(2 * np.pi * k / 16), 0.90 + 0.05 * r) for k in range(16)]
            for r in range(11)
        ]
        _append_mesh(bl_v, bl_e, *_tube_ring_mesh(torso_rings))
        for sign in (-1.0, 1.0):
            s_rings = []
            for r in range(9):
                t = r / 8.0
                cx, cz = sign * (0.16 + 0.30 * t), 1.36 - 0.36 * t
                s_rings.append([(cx + 0.05 * np.cos(2 * np.pi * k / 10), 0.05 * np.sin(2 * np.pi * k / 10), cz) for k in range(10)])
            _append_mesh(bl_v, bl_e, *_tube_ring_mesh(s_rings))
        res_bl = classify_garment_region(np.vstack(bl_v), np.vstack(bl_e))
        self.assertEqual(res_bl["region"], "SLEEVED_UPPER")

        # 2. Pleated flare skirt (single central hollow cone spanning center)
        sk_rings = [
            [((0.14 + 0.16 * (1.0 - r / 8.0)) * np.cos(2 * np.pi * k / 20),
              (0.11 + 0.14 * (1.0 - r / 8.0)) * np.sin(2 * np.pi * k / 20),
              0.48 + 0.055 * r) for k in range(20)]
            for r in range(9)
        ]
        sk_v, sk_e = _tube_ring_mesh(sk_rings)
        res_sk = classify_garment_region(sk_v, sk_e)
        self.assertEqual(res_sk["region"], "SKIRT")

        # 3. Pants (waistband + two disjoint legs with empty center)
        pa_v, pa_e = [], []
        waist_rings = [
            [(0.17 * np.cos(2 * np.pi * k / 16), 0.11 * np.sin(2 * np.pi * k / 16), 0.78 + 0.05 * r) for k in range(16)]
            for r in range(5)
        ]
        _append_mesh(pa_v, pa_e, *_tube_ring_mesh(waist_rings))
        for sign in (-1.0, 1.0):
            leg_rings = [
                [(sign * 0.095 + 0.06 * np.cos(2 * np.pi * k / 12), 0.06 * np.sin(2 * np.pi * k / 12), 0.10 + 0.08 * r) for k in range(12)]
                for r in range(9)
            ]
            _append_mesh(pa_v, pa_e, *_tube_ring_mesh(leg_rings))
        res_pa = classify_garment_region(np.vstack(pa_v), np.vstack(pa_e))
        self.assertEqual(res_pa["region"], "PANTS")

    def test_p0_2_unrigged_a_pose_trunk_framing_excludes_arms(self):
        from angelo_agent.cloth_refit_frame import infer_body_frame

        pts = []
        # Legs (0.0 .. 0.78), torso (0.78 .. 1.38), narrow neck (1.38 .. 1.46), head (1.46 .. 1.70)
        for z in np.linspace(0.0, 0.76, 20):
            for sign in (-1.0, 1.0):
                for k in range(12):
                    a = 2 * np.pi * k / 12
                    pts.append((sign * 0.09 + 0.055 * np.cos(a), 0.055 * np.sin(a), z))
        for z in np.linspace(0.78, 1.36, 20):
            rx = 0.15 if z < 0.92 else (0.12 if z < 1.12 else 0.16)
            for k in range(16):
                a = 2 * np.pi * k / 16
                pts.append((rx * np.cos(a), 0.10 * np.sin(a), z))
        for z in np.linspace(1.38, 1.46, 5):
            for k in range(12):
                a = 2 * np.pi * k / 12
                pts.append((0.05 * np.cos(a), 0.05 * np.sin(a), z))
        for z in np.linspace(1.48, 1.70, 10):
            r = 0.09 * np.sin(np.pi * (z - 1.46) / 0.25)
            for k in range(12):
                a = 2 * np.pi * k / 12
                pts.append((max(r, 0.02) * np.cos(a), max(r, 0.02) * np.sin(a), z))
        # Wide downward A-pose arms whose wrists reach |x| = 0.54 at z = 0.88 (waist/hip level!)
        for sign in (-1.0, 1.0):
            for t in np.linspace(0.0, 1.0, 18):
                cx, cz = sign * (0.18 + 0.36 * t), 1.35 - 0.47 * t
                for k in range(8):
                    a = 2 * np.pi * k / 8
                    pts.append((cx + 0.035 * np.cos(a), 0.035 * np.sin(a), cz))

        frame = infer_body_frame(np.asarray(pts, dtype=np.float64), bones=None)
        # Shoulder height MUST stay near actual shoulder (~1.35m), never locked onto wrists (~0.88m)!
        self.assertGreater(frame.z_shoulder, 1.24)
        self.assertLess(frame.z_shoulder, 1.42)
        # Arm-excluded trunk half-width at hip/waist MUST stay <= 0.22m (never wrist span 0.54m!)
        _, _, wrx, _ = frame.sample_slice([0.90, 1.05])
        self.assertLess(float(np.max(wrx)), 0.22)

    def test_p2_1_rigid_island_filters_loose_verts(self):
        from angelo_agent.cloth_refit_rigid import detect_rigid_islands

        # Main cloth grid (25 verts) + 1 real 8-vert cube button + 5 loose 1-vert specks
        verts, edges = [], []
        for r in range(5):
            for c in range(5):
                verts.append((c * 0.1, 0.0, r * 0.1))
                if c > 0:
                    edges.append((r * 5 + c - 1, r * 5 + c))
                if r > 0:
                    edges.append(((r - 1) * 5 + c, r * 5 + c))
        btn_off = len(verts)
        for dx in (0.0, 0.015):
            for dy in (0.0, 0.015):
                for dz in (0.0, 0.015):
                    verts.append((0.2 + dx, -0.02 + dy, 0.2 + dz))
        for a, b in ((0, 1), (0, 2), (0, 4), (1, 3), (1, 5), (2, 3), (2, 6), (3, 7), (4, 5), (4, 6), (5, 7), (6, 7)):
            edges.append((btn_off + a, btn_off + b))
        for s in range(5):
            verts.append((0.05 * s, 0.05, 0.05))  # Loose 1-vert specks (no edges)

        _mask, islands = detect_rigid_islands(np.asarray(verts, dtype=np.float64), np.asarray(edges, dtype=np.int32))
        self.assertEqual(len(islands), 1)
        self.assertEqual(len(islands[0]), 8)


if __name__ == "__main__":
    unittest.main()
