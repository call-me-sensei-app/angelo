# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Full Model -> Phone Model pipeline, expression welding,
painted-line protection, and cloth-to-bones pure-NumPy solvers (zero bpy)."""

import suite_isolation  # noqa: F401

import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    np = None
    HAS_NUMPY = False

from angelo_agent import device_budget
from angelo_agent.action_catalog import validate_operation
from angelo_agent.char_lod_spec import toposort_key_meta


def _make_grid_mesh(nx=12, ny=12, size=0.4):
    xs = np.linspace(-size * 0.5, size * 0.5, nx)
    ys = np.linspace(-size * 0.5, size * 0.5, ny)
    gx, gy = np.meshgrid(xs, ys)
    verts = np.column_stack([gx.ravel(), np.zeros(nx * ny), gy.ravel()])
    uv = np.column_stack([
        np.linspace(0.0, 1.0, nx)[np.tile(np.arange(nx), ny)],
        np.linspace(0.0, 1.0, ny)[np.repeat(np.arange(ny), nx)],
    ])
    tris = []
    for r in range(ny - 1):
        for c in range(nx - 1):
            a = r * nx + c
            tris.extend([[a, a + 1, a + nx], [a + 1, a + nx + 1, a + nx]])
    tris = np.asarray(tris, dtype=np.int32)
    return verts, tris, uv[tris]


def _make_skirt_cylinder(n_theta=24, n_z=10, r_top=0.14, r_bot=0.28, z_top=1.0, z_bot=0.55):
    thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)
    zs = np.linspace(z_top, z_bot, n_z)
    verts, edges = [], []
    for zi, z in enumerate(zs):
        frac = zi / max(n_z - 1, 1)
        r = r_top * (1.0 - frac) + r_bot * frac
        for th in thetas:
            verts.append([r * math.cos(th), r * math.sin(th), z])
    for zi in range(n_z):
        for ti in range(n_theta):
            a = zi * n_theta + ti
            b = zi * n_theta + ((ti + 1) % n_theta)
            edges.append([a, b])
            if zi + 1 < n_z:
                edges.append([a, (zi + 1) * n_theta + ti])
    return np.asarray(verts, dtype=np.float64), np.asarray(edges, dtype=np.int32)


class PhonePipelinePurePythonTests(unittest.TestCase):
    """Pure-Python contract checks (NO_NUMPY_OK)."""

    def test_char_lod_spec_new_v400_fields_and_toposort(self):
        canon = validate_operation({"kind": "char_lod_chain", "target": "HeroHead", "parameters": {}})
        p = canon["parameters"]
        self.assertTrue(p["protect_painted_lines"])
        self.assertTrue(p["preserve_outlines"])
        self.assertTrue(p["weld_expressions"])
        self.assertAlmostEqual(p["line_threshold"], 0.22, places=4)
        self.assertIsNone(p["line_weight_group"])

        ordered = toposort_key_meta([
            {"name": "Child", "relative_key": "Parent"},
            {"name": "Parent", "relative_key": "Basis"},
        ], "Basis")
        self.assertEqual([m["name"] for m in ordered], ["Parent", "Child"])
        with self.assertRaises(ValueError):
            toposort_key_meta([
                {"name": "A", "relative_key": "B"},
                {"name": "B", "relative_key": "A"},
            ], "Basis")

    def test_owned_addon_modules_strictly_within_495_lines(self):
        addon = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
        for fname in (
            "char_lod_spec.py", "char_lod_math.py", "char_lod_ops.py",
            "cloth_to_bones.py", "phone_model_pipeline.py",
        ):
            n_lines = len((addon / fname).read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(n_lines, 495, f"{fname} has {n_lines} lines (> 495)")


@unittest.skipUnless(HAS_NUMPY, "NumPy required for solver math tests")
class PhonePipelineNumpyTests(unittest.TestCase):
    """Comprehensive pure-NumPy tests for welding, painted lines, cloth-to-bones & phone budget math."""

    def test_expression_safe_welding_welds_uv_seams_and_keeps_morph_and_weight_splits(self):
        from angelo_agent.char_lod_math import weld_lod_vertices

        # Two quads sharing an edge at x=0.0:
        # - Vertices 1 and 4 sit at (0.00000049, 0, 0) and (0.00000051, 0, 0) (grid-boundary test, 2e-8 m apart!)
        #   with matching weights (within 1e-4) and matching morph deltas -> MUST weld!
        # - Vertices 2 and 5 sit at (0, 1, 0) with identical weights, EXCEPT eyeBlinkLeft delta differs
        #   (upper vs lower eyelid slit) -> MUST NOT weld!
        # - Vertices 6 and 7 sit at (1, 0, 0) with different bone weights -> MUST NOT weld!
        verts = np.array([
            [-1.0, 0.0, 0.0],            # 0
            [0.49e-6, 0.0, 0.0],         # 1 (seam match with 4)
            [0.0, 1.0, 0.0],             # 2 (upper lid)
            [-1.0, 1.0, 0.0],            # 3
            [0.51e-6, 0.0, 0.0],         # 4 (seam match with 1)
            [0.0, 1.0, 0.0],             # 5 (lower lid - different morph delta!)
            [1.0, 0.0, 0.0],             # 6 (bone 0 = 1.0)
            [1.0, 0.0, 0.0],             # 7 (bone 1 = 1.0 -> different weight!)
            [1.0, 1.0, 0.0],             # 8
        ], dtype=np.float64)
        tris = np.array([
            [0, 1, 2], [0, 2, 3],
            [4, 6, 8], [4, 8, 5],
            [7, 8, 5],
        ], dtype=np.int32)
        weights = [
            [(0, 1.0)],
            [(0, 0.60001), (1, 0.39999)],  # 1
            [(0, 1.0)],                    # 2
            [(0, 1.0)],
            [(0, 0.60002), (1, 0.39998)],  # 4 matches 1 at 1e-4 quantization!
            [(0, 1.0)],                    # 5
            [(0, 1.0)],                    # 6
            [(1, 1.0)],                    # 7 differs from 6!
            [(0, 1.0)],
        ]
        blink = np.zeros_like(verts)
        blink[2, 2] = -0.015  # Upper eyelid moves down
        blink[5, 2] = +0.005  # Lower eyelid moves up -> intentional split!
        blink[1, 1] = 0.004
        blink[4, 1] = 0.004   # Seam pair shares identical morph delta!

        # Pass distinct split_vids so welding exercises full position + weight + delta matching.
        res = weld_lod_vertices(
            verts, tris, split_vids=np.arange(len(verts), dtype=np.int64),
            vertex_weights=weights, key_deltas={"eyeBlinkLeft": blink},
        )
        self.assertEqual(res["welded_count"], 1)
        s2w = res["split_to_welded"]
        # 1 and 4 MUST weld to the same vertex!
        self.assertEqual(int(s2w[1]), int(s2w[4]))
        # 2 and 5 MUST NOT weld (different morph delta)!
        self.assertNotEqual(int(s2w[2]), int(s2w[5]))
        # 6 and 7 MUST NOT weld (different bone weights)!
        self.assertNotEqual(int(s2w[6]), int(s2w[7]))
        self.assertEqual(int(np.count_nonzero(res["tri_keep_mask"])), 5)

    def test_painted_line_detection_texture_vcol_group_crease_and_lock_preservation(self):
        from angelo_agent.char_lod_math import (
            build_line_vertex_lock,
            compute_painted_line_importance,
            simplify_mesh_fallback_numpy,
        )

        verts, tris, corner_uv = _make_grid_mesh(16, 16, size=0.3)
        # Light skin texture (64x64) with a crisp 2-px horizontal dark ink stroke across v=0.5!
        img = np.full((64, 64, 4), [0.88, 0.76, 0.68, 1.0], dtype=np.float32)
        img[31:33, 8:56, :3] = [0.05, 0.04, 0.05]

        imp_tex, st_tex = compute_painted_line_importance(
            len(verts), tris=tris, corner_uv=corner_uv, base_image_rgba=img, line_threshold=0.22,
        )
        self.assertGreater(st_tex["texture_line_verts"], 10)
        # Center-row vertices along the ink line must have high importance, while top/bottom skin stays 0!
        ink_row = np.abs(verts[:, 2]) < 0.025
        far_skin = np.abs(verts[:, 2]) > 0.10
        self.assertGreater(float(imp_tex[ink_row].mean()), 0.5)
        self.assertLess(float(imp_tex[far_skin].max()), 0.05)

        # Vertex color contrast + explicit line group + sharp edges all register cleanly.
        vcol = np.full((len(verts), 4), [0.9, 0.9, 0.9, 1.0], dtype=np.float32)
        vcol[0:4, :3] = [0.05, 0.05, 0.05]
        lg = np.zeros(len(verts), dtype=np.float32); lg[20:24] = 0.9
        imp_all, st_all = compute_painted_line_importance(
            len(verts), tris=tris, corner_uv=corner_uv, vertex_colors=vcol,
            line_group_weights=lg, sharp_edges=np.array([[40, 41]], dtype=np.int32), line_threshold=0.22,
        )
        self.assertGreater(st_all["vcol_line_verts"], 0)
        self.assertEqual(st_all["group_line_verts"], 4)
        self.assertEqual(st_all["crease_line_verts"], 2)
        self.assertGreaterEqual(float(imp_all[40]), 0.99)

        # Lock mask respects cap and preserves locked ink vertices during fallback reduction!
        lock = build_line_vertex_lock(imp_tex, ratio=0.35, lock_threshold=0.75, max_lock_fraction=0.25)
        self.assertIsNotNone(lock)
        self.assertLessEqual(int(np.count_nonzero(lock)), int(0.25 * len(verts)) + 1)
        lv, lt, lvids = simplify_mesh_fallback_numpy(verts, tris, 0.35, importance=imp_tex, lock_mask=lock)
        self.assertLess(len(lt), len(tris))
        locked_set = set(np.flatnonzero(lock > 0).tolist())
        retained_set = set(lvids.tolist())
        # Majority of locked ink-line vertices survive simplification intact.
        self.assertGreater(len(locked_set & retained_set) / max(len(locked_set), 1), 0.75)

    def test_cloth_to_bones_skirt_and_sleeves_weights_and_procrustes_fit(self):
        from angelo_agent.cloth_to_bones import (
            classify_cloth_free_mask,
            compute_cloth_bone_weights,
            fit_bone_rotations_procrustes,
            fit_cloth_bone_chains,
            infer_anchor_bone,
            kabsch_rotation,
            rotmat_to_quat_wxyz,
            segment_cloth_panels,
        )

        # 1. Skirt cylinder with pinned top waist and free hanging hem -> auto 4 chains x 3 bones!
        verts, edges = _make_skirt_cylinder(n_theta=24, n_z=10)
        pin_w = np.where(verts[:, 2] >= 0.94, 1.0, 0.0)
        ff, free_m, pin_m = classify_cloth_free_mask(verts, pin_weights=pin_w)
        self.assertTrue(np.any(pin_m) and np.any(free_m))

        bone_names = ["spine", "pelvis", "thigh.L", "thigh.R"]
        ex_w = np.zeros((len(verts), len(bone_names)), dtype=np.float64)
        ex_w[:, 1] = 1.0  # pelvis dominates waist
        anc = infer_anchor_bone(bone_names, ex_w, pin_m, verts)
        self.assertEqual(anc, "pelvis")

        panels = segment_cloth_panels(verts, edges, ff, num_chains=0)
        self.assertEqual(len(panels), 4)
        chains, smeta = fit_cloth_bone_chains(verts, panels, ff, anchor_bone=anc, bones_per_chain=3, prefix="Skirt")
        self.assertEqual(len(chains), 4)
        self.assertEqual(len(smeta), 4)
        for ch in chains:
            self.assertEqual(len(ch), 3)
            self.assertEqual(ch[0]["parent"], "pelvis")
            self.assertEqual(ch[1]["parent"], ch[0]["name"])
            for b in ch:
                self.assertGreater(float(np.linalg.norm(b["tail"] - b["head"])), 0.05)

        all_names, w_mat, wst = compute_cloth_bone_weights(
            verts, chains, ff, anchor_bone=anc, existing_bone_names=bone_names, existing_weights=ex_w, max_influences=4,
        )
        # Strictly <= 4 influences per vertex and normalized to 1.0!
        self.assertLessEqual(wst["max_influences"], 4)
        self.assertLess(wst["weight_sum_err"], 1e-6)
        self.assertTrue(np.allclose(w_mat.sum(axis=1), 1.0, atol=1e-6))
        # Pinned waist vertices stay anchored to pelvis (zero seam tear!).
        pelvis_col = all_names.index("pelvis")
        self.assertGreater(float(w_mat[pin_m, pelvis_col].mean()), 0.95)

        # 2. Disconnected left + right kimono sleeves -> auto 2 independent chains!
        sv_l, se_l = _make_skirt_cylinder(n_theta=10, n_z=6, r_top=0.06, r_bot=0.11, z_top=1.35, z_bot=0.95)
        sv_l[:, 0] += 0.35
        sv_r = sv_l.copy(); sv_r[:, 0] *= -1.0
        sl_v = np.vstack([sv_l, sv_r])
        sl_e = np.vstack([se_l, se_l + len(sv_l)])
        sl_ff, _, _ = classify_cloth_free_mask(sl_v)
        sl_panels = segment_cloth_panels(sl_v, sl_e, sl_ff, num_chains=0)
        self.assertEqual(len(sl_panels), 2)

        # 3. Kabsch SVD & multi-frame Procrustes rotation recovery on synthetic swung ribbon!
        ang = math.radians(28.0)
        R_gt = np.array([[1.0, 0.0, 0.0], [0.0, math.cos(ang), -math.sin(ang)], [0.0, math.sin(ang), math.cos(ang)]])
        pts_rest = np.array([[0.0, 0.0, -0.1], [0.05, 0.0, -0.2], [-0.05, 0.02, -0.3], [0.02, -0.02, -0.4]])
        R_est = kabsch_rotation(pts_rest, pts_rest @ R_gt.T)
        self.assertTrue(np.allclose(R_est, R_gt, atol=1e-6))
        self.assertAlmostEqual(float(np.linalg.det(R_est)), 1.0, places=6)
        q_est = rotmat_to_quat_wxyz(R_est)
        self.assertAlmostEqual(float(np.linalg.norm(q_est)), 1.0, places=6)

        # Rigid swing around first chain's root joint across 5 frames -> RMS fit error < 1e-4 m!
        ch0 = [chains[0]]
        cloth_cols = [all_names.index(b["name"]) for b in chains[0]]
        pivot = chains[0][0]["head"]
        frames_v = []
        for fi in range(5):
            a = math.radians(6.0 * fi)
            Rf = np.array([[1.0, 0.0, 0.0], [0.0, math.cos(a), -math.sin(a)], [0.0, math.sin(a), math.cos(a)]])
            frames_v.append(pivot[None, :] + (verts - pivot[None, :]) @ Rf.T)
        quats, fit_st = fit_bone_rotations_procrustes(verts, np.stack(frames_v, axis=0), ch0, w_mat[:, cloth_cols])
        self.assertEqual(quats.shape, (5, 3, 4))
        self.assertLess(fit_st["rms_fit_err_m"], 1e-4)
        self.assertTrue(np.allclose(np.linalg.norm(quats, axis=-1), 1.0, atol=1e-6))
        # Temporal continuity: adjacent frame quaternions stay in the same hemisphere!
        for fi in range(1, 5):
            for mi in range(3):
                self.assertGreaterEqual(float(np.dot(quats[fi, mi], quats[fi - 1, mi])), 0.0)
        # Child bones move rigidly with parent -> child local basis rotation stays near identity!
        self.assertGreater(float(abs(quats[-1, 1, 0])), 0.999)
        self.assertLess(float(abs(quats[-1, 0, 0])), 0.99)

    def test_phone_budget_allocation_texture_downscale_and_gpu_memory_summary(self):
        from angelo_agent.phone_model_pipeline import (
            allocate_triangle_budgets,
            compute_phone_budget_summary,
            downsample_rgba_numpy,
            plan_texture_downscale,
        )

        # Expression head mesh gets higher triangle retention ratio than non-expression dress!
        alloc = allocate_triangle_budgets([
            {"name": "HeroHead", "triangles": 30000, "has_expressions": True},
            {"name": "HeroDress", "triangles": 30000, "has_expressions": False},
        ], total_budget=25000)
        self.assertGreater(alloc["HeroHead"]["ratio"], alloc["HeroDress"]["ratio"])
        self.assertLessEqual(alloc["HeroHead"]["target_triangles"] + alloc["HeroDress"]["target_triangles"], 25000)

        # Under-budget meshes stay untouched (ratio=1.0).
        alloc_ok = allocate_triangle_budgets([{"name": "Small", "triangles": 4000}], total_budget=25000)
        self.assertEqual(alloc_ok["Small"]["ratio"], 1.0)

        # Aspect-preserving 4-px aligned downscale + anti-aliased RGBA resample.
        self.assertEqual(plan_texture_downscale(2048, 1024, 1024), (1024, 512, True))
        self.assertEqual(plan_texture_downscale(512, 512, 1024), (512, 512, False))
        src_img = np.full((64, 64, 4), [0.8, 0.7, 0.6, 1.0], dtype=np.float32)
        src_img[30:34, :, :3] = [0.05, 0.05, 0.05]
        ds = downsample_rgba_numpy(src_img, 16, 16)
        self.assertEqual(ds.shape, (16, 16, 4))
        self.assertTrue(np.all(np.isfinite(ds)))
        self.assertLess(float(ds[7:9, :, 0].mean()), 0.5)

        # Budget summary matches device_budget.texture_bytes exactly for ASTC & ETC2!
        summary = compute_phone_budget_summary(
            [
                {"name": "Head_Phone", "triangles": 12000, "vertices": 6500, "material_slots": 2, "outline_passes": 1, "max_influences": 4, "morph_targets": 24},
                {"name": "Skirt_Phone", "triangles": 8000, "vertices": 4200, "material_slots": 1, "outline_passes": 0, "max_influences": 4, "morph_targets": 0},
            ],
            [
                {"name": "Albedo", "width": 1024, "height": 1024, "role": "base_color", "has_alpha": True},
                {"name": "Normal", "width": 1024, "height": 1024, "role": "normal", "has_alpha": False},
            ],
            bone_count=68, max_bone_budget=128, triangle_budget=25000, max_texture_size=1024,
        )
        expected_astc = (
            device_budget.texture_bytes(1024, 1024, "ASTC_6x6", mips=True)
            + device_budget.texture_bytes(1024, 1024, "ASTC_4x4", mips=True)
        )
        expected_etc2 = 2 * device_budget.texture_bytes(1024, 1024, "ETC2_RGBA", mips=True)
        self.assertEqual(summary["texture_memory_astc_bytes"], expected_astc)
        self.assertEqual(summary["texture_memory_etc2_bytes"], expected_etc2)
        self.assertEqual(summary["triangles"], 20000)
        self.assertEqual(summary["draw_calls"], 4)  # 2 + 1 outline pass + 1
        self.assertEqual(summary["morph_targets"], 24)
        self.assertTrue(summary["within_triangle_budget"])
        self.assertTrue(summary["within_bone_budget"])
        self.assertTrue(summary["influences_within_limit"])
        self.assertEqual(summary["oversize_textures"], [])

    def test_p1_1_identity_fallback_under_budget_and_tiny_meshes(self):
        from angelo_agent.char_lod_math import build_fallback_payload, weld_lod_payload

        # 12-tri cube (<= 12 tris) and 4-tri tetrahedron both take ratio >= 0.995 identity path without TypeError!
        cube_v = np.array([
            [-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
            [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1],
        ], dtype=np.float64)
        cube_t = np.array([
            [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
            [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
            [0, 4, 7], [0, 7, 3], [1, 2, 6], [1, 6, 5],
        ], dtype=np.int32)
        tet_v = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=np.float64)
        tet_t = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]], dtype=np.int32)
        for v, t in ((cube_v, cube_t), (tet_v, tet_t)):
            ext = {
                "verts": v, "tris": t, "mat_idx": np.zeros(len(t), dtype=np.int32),
                "corner_nrm": np.tile(np.array([0.0, 0.0, 1.0], np.float32), (len(t), 3, 1)),
                "uv_layers": [{"name": "UVMap", "corner_uv": np.zeros((len(t), 3, 2), np.float32), "is_active": True}],
                "corner_colors": [], "vert_weights": [[(0, 1.0)] for _ in range(len(v))], "key_deltas": {},
            }
            payload, backend = build_fallback_payload(ext, 1.0, np.zeros(len(v), np.float32), None, False)
            self.assertEqual(backend, "identity_welded")
            self.assertEqual(payload["vids"].dtype, np.int64)
            self.assertTrue(np.array_equal(payload["vids"], np.arange(len(v), dtype=np.int64)))
            welded = weld_lod_payload(ext, payload)
            self.assertEqual(len(welded["tris"]), len(t))

    def test_p1_2_procrustes_zero_double_application_on_animated_anchor(self):
        from angelo_agent.cloth_to_bones import (
            classify_cloth_free_mask,
            compute_cloth_bone_weights,
            fit_bone_rotations_procrustes,
            fit_cloth_bone_chains,
            segment_cloth_panels,
        )

        verts, edges = _make_skirt_cylinder(n_theta=24, n_z=10)
        pin_w = np.where(verts[:, 2] >= 0.94, 1.0, 0.0)
        ff, _, _ = classify_cloth_free_mask(verts, pin_weights=pin_w)
        panels = segment_cloth_panels(verts, edges, ff, num_chains=4)
        chains, _ = fit_cloth_bone_chains(verts, panels, ff, anchor_bone="pelvis", bones_per_chain=3, prefix="Skirt")
        all_names, w_mat, _ = compute_cloth_bone_weights(verts, chains, ff, anchor_bone="pelvis", max_influences=4)
        cloth_names = [b["name"] for ch in chains for b in ch]
        cloth_cols = [all_names.index(bn) for bn in cloth_names]

        # Anchor (pelvis) translates AND rotates 45 deg while skirt moves rigidly with pelvis!
        frames_v, anchor_mats = [], []
        for fi in range(5):
            frac = fi / 4.0
            ang = math.radians(45.0 * frac)
            c, s = math.cos(ang), math.sin(ang)
            R_a = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
            t_a = np.array([0.40 * frac, -0.25 * frac, 0.12 * frac], dtype=np.float64)
            Af = np.eye(4, dtype=np.float64)
            Af[:3, :3], Af[:3, 3] = R_a, t_a
            anchor_mats.append(Af)
            frames_v.append(verts @ R_a.T + t_a[None, :])

        quats, fit_st = fit_bone_rotations_procrustes(
            verts, np.stack(frames_v, axis=0), chains, w_mat[:, cloth_cols],
            anchor_transforms=np.stack(anchor_mats, axis=0),
        )
        self.assertLess(fit_st["rms_fit_err_m"], 1e-6)
        # Every root AND child cloth bone local rotation MUST be identity (< 1e-4 rad) -> zero double motion!
        for fi in range(5):
            for mi in range(len(cloth_names)):
                q = quats[fi, mi]
                angle_rad = 2.0 * math.atan2(float(np.linalg.norm(q[1:])), abs(float(q[0])))
                self.assertLess(angle_rad, 1e-4, f"frame {fi} bone {mi} drifted by {angle_rad:.6f} rad")

        # Also verify pelvis 45 deg + local cloth swing 20 deg recovers ~20 deg (NOT 65 deg)!
        ch0 = [chains[0]]
        ch0_cols = [all_names.index(b["name"]) for b in chains[0]]
        a_pelvis, a_local = math.radians(45.0), math.radians(20.0)
        R_p = np.array([[math.cos(a_pelvis), -math.sin(a_pelvis), 0.0], [math.sin(a_pelvis), math.cos(a_pelvis), 0.0], [0.0, 0.0, 1.0]])
        t_p = np.array([0.3, -0.2, 0.1])
        Af_p = np.eye(4); Af_p[:3, :3], Af_p[:3, 3] = R_p, t_p
        R_loc = np.array([[1.0, 0.0, 0.0], [0.0, math.cos(a_local), -math.sin(a_local)], [0.0, math.sin(a_local), math.cos(a_local)]])
        h0 = chains[0][0]["head"]
        v_local = h0[None, :] + (verts - h0[None, :]) @ R_loc.T
        v_world = v_local @ R_p.T + t_p[None, :]
        q_mix, st_mix = fit_bone_rotations_procrustes(verts, v_world, ch0, w_mat[:, ch0_cols], anchor_transforms=Af_p)
        self.assertLess(st_mix["rms_fit_err_m"], 1e-4)
        q_root = q_mix[0, 0]
        got_ang = 2.0 * math.atan2(float(np.linalg.norm(q_root[1:])), abs(float(q_root[0])))
        self.assertAlmostEqual(got_ang, a_local, delta=1e-3)

    def test_p1_3_two_sided_coincident_back_faces_survive_weld(self):
        from angelo_agent.char_lod_math import weld_lod_vertices

        # Coincident two-sided skirt/hair card: front faces (+Z) and back faces (-Z) at identical positions,
        # identical bone weights, and identical morph deltas!
        front_v = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
        verts = np.vstack([front_v, front_v.copy()])
        tris = np.array([
            [0, 1, 2], [0, 2, 3],  # Front (+Z)
            [4, 6, 5], [4, 7, 6],  # Back (-Z, opposite winding!)
        ], dtype=np.int32)
        weights = [[(0, 1.0)] for _ in range(len(verts))]
        deltas = {"blink": np.full_like(verts, [0.0, 0.0, 0.01])}
        res = weld_lod_vertices(verts, tris, vertex_weights=weights, key_deltas=deltas)
        self.assertEqual(len(res["tris"]), 4)
        self.assertEqual(int(np.count_nonzero(res["tri_keep_mask"])), 4)
        self.assertEqual(len(res["verts"]), 8)
        face_sets = {frozenset(f.tolist()) for f in res["tris"]}
        self.assertEqual(len(face_sets), 4)

        # Two-sided sheet WITH a UV seam down both front and back: UV seams weld on each side while
        # front & back sheets remain strictly separate and all 4 triangles survive!
        seam_v = np.array([
            [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0],  # front left tri (0,1,2)
            [1.0, 0.0, 0.0], [2.0, 0.0, 0.0], [1.0, 1.0, 0.0],  # front right tri (3,4,5) -> 3->1, 5->2
            [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0],  # back left tri (6,8,7)
            [1.0, 0.0, 0.0], [2.0, 0.0, 0.0], [1.0, 1.0, 0.0],  # back right tri (9,11,10) -> 9->7, 11->8
        ], dtype=np.float64)
        seam_t = np.array([[0, 1, 2], [3, 4, 5], [6, 8, 7], [9, 11, 10]], dtype=np.int32)
        sres = weld_lod_vertices(seam_v, seam_t)
        self.assertEqual(len(sres["tris"]), 4)
        self.assertEqual(sres["welded_count"], 4)  # 2 front seam + 2 back seam welded; front/back kept separate!
        self.assertEqual(len({frozenset(f.tolist()) for f in sres["tris"]}), 4)

        # Face-collision guard even when normals are degenerate/non-opposing (e.g. collinear/zero normals)!
        deg_v = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0], [0, 0, 0], [1, 0, 0], [2, 0, 0]], dtype=np.float64)
        deg_t = np.array([[0, 1, 2], [3, 5, 4]], dtype=np.int32)
        dres = weld_lod_vertices(deg_v, deg_t)
        self.assertEqual(len(dres["tris"]), 2)
        self.assertEqual(len({frozenset(f.tolist()) for f in dres["tris"]}), 2)

    def test_p3_safe_bone_name_cjk_63_byte_limit_and_group_texture_cycle_safety(self):
        from angelo_agent.cloth_to_bones import _safe_bone_name, fit_cloth_bone_chains
        from angelo_agent.phone_model_pipeline import _iter_tex_image_nodes

        cjk_a = "春风十里华美古风汉服长裙摆飘带装饰外袍子甲款"
        cjk_b = "春风十里华美古风汉服长裙摆飘带装饰外袍子乙款"
        self.assertGreater(len(cjk_a.encode("utf-8")), 63)
        na = _safe_bone_name(cjk_a, 0, 0)
        nb = _safe_bone_name(cjk_b, 0, 0)
        na_dup = _safe_bone_name(cjk_a, 0, 0, extra_suffix="_p1")
        for nm in (na, nb, na_dup, _safe_bone_name("👘" * 20, 11, 4)):
            self.assertLessEqual(len(nm.encode("utf-8")), 63)
        self.assertNotEqual(na, nb)
        self.assertNotEqual(na, na_dup)
        verts, _ = _make_skirt_cylinder(n_theta=8, n_z=4)
        chains, _ = fit_cloth_bone_chains(verts, [np.arange(len(verts), dtype=np.int32)], np.linspace(0, 1, len(verts)), prefix=cjk_a)
        for ch in chains:
            for b in ch:
                self.assertLessEqual(len(b["name"].encode("utf-8")), 63)

        # Cycle-safe ShaderNodeGroup texture discovery (A -> B -> A + nested TEX_IMAGE).
        class _FakeNode:
            def __init__(self, ntype, image=None, node_tree=None):
                self.type, self.image, self.node_tree = ntype, image, node_tree
        class _FakeTree:
            def __init__(self, nodes=None): self.nodes = list(nodes or [])
        img1, img2 = object(), object()
        t_b = _FakeTree([_FakeNode("TEX_IMAGE", image=img2)])
        t_a = _FakeTree([_FakeNode("TEX_IMAGE", image=img1), _FakeNode("GROUP", node_tree=t_b)])
        t_b.nodes.append(_FakeNode("GROUP", node_tree=t_a))  # Intentional cycle!
        found = [nd.image for nd in _iter_tex_image_nodes(t_a)]
        self.assertEqual(found, [img1, img2])


if __name__ == "__main__":
    unittest.main()
