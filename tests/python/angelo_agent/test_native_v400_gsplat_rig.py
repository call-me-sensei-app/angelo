# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Animated Mesh-to-3DGS & Triangle-Bound Splat Studio (no Blender)."""

import suite_isolation  # noqa: F401

import ast
import json
import math
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_signature_card as asc,
    action_v400_registry as v4r,
    agent_catalog_examples as ex,
    agent_catalog_ux,
    card_keep_clear,
    external_mcp_tools,
    feature_guide,
    game_dev_card,
    gsplat_edit_ops as gops,
    v330_tools_registry,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.studios.gsplat_rig import sampler_math as sm, spec as gs_spec  # noqa: E402


def _make_grid_mesh(nx=8, ny=8, size=2.0):
    xs = np.linspace(-size * 0.5, size * 0.5, nx + 1)
    ys = np.linspace(-size * 0.5, size * 0.5, ny + 1)
    verts = []
    uvs = []
    for j, y in enumerate(ys):
        for i, x in enumerate(xs):
            verts.append([x, y, 0.0])
            uvs.append([i / nx, j / ny])
    tris = []
    for j in range(ny):
        for i in range(nx):
            v00 = j * (nx + 1) + i
            v10 = v00 + 1
            v01 = v00 + (nx + 1)
            v11 = v01 + 1
            tris.append([v00, v10, v11])
            tris.append([v00, v11, v01])
    return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.int64), np.asarray(uvs, dtype=np.float32)


def _make_bent_box_mesh():
    """Unit cube (12 tris, sharp 90-degree edges) for curvature & Voronoi tests."""
    verts = np.array([
        [-0.5, -0.5, -0.5], [0.5, -0.5, -0.5], [0.5, 0.5, -0.5], [-0.5, 0.5, -0.5],
        [-0.5, -0.5, 0.5], [0.5, -0.5, 0.5], [0.5, 0.5, 0.5], [-0.5, 0.5, 0.5],
    ], dtype=np.float64)
    tris = np.array([
        [0, 2, 1], [0, 3, 2],
        [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4],
        [2, 3, 7], [2, 7, 6],
        [1, 2, 6], [1, 6, 5],
        [3, 0, 4], [3, 4, 7],
    ], dtype=np.int64)
    return verts, tris


class PureModuleAndSchemaTests(unittest.TestCase):
    def test_pure_modules_import_zero_bpy_and_schema_validates_all_ops(self):
        for rel in ("studios/gsplat_rig/spec.py", "studios/gsplat_rig/sampler_math.py", "studios/gsplat_rig/card_section.py"):
            tree = ast.parse((ADDON / rel).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    self.assertFalse({"bpy", "bmesh", "mathutils"} & {a.name for a in node.names}, rel)
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotIn(node.module, {"bpy", "bmesh", "mathutils"}, rel)

        self.assertIn("gsplat_rig_ops", action_catalog.ACTION_SCHEMAS)
        min_ex = ex.minimal_example_for_action("gsplat_rig_ops")
        canon = action_catalog.validate_operation(min_ex)
        self.assertEqual(canon["parameters"]["operation"], "INSPECT")

        # Read-only allow-list: INSPECT is read-only; mutating operations are NOT.
        self.assertTrue(ex.is_read_only_operation(min_ex))
        for op in gs_spec.GSPLAT_RIG_OPS:
            if op == "INSPECT":
                continue
            self.assertFalse(ex.is_read_only_operation({"kind": "gsplat_rig_ops", "target": None, "parameters": {"operation": op}}))

        # Canonical rule rejections
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "gsplat_rig_ops", "target": "scn:0",
                "parameters": {"operation": "BAKE_4DGS_SEQUENCE", "target_object": "Scan", "frame_start": 30, "frame_end": 10},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "gsplat_rig_ops", "target": "scn:0",
                "parameters": {"operation": "BAKE_4DGS_SEQUENCE", "target_object": "Scan", "frame_start": 1, "frame_end": 2500},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "gsplat_rig_ops", "target": "scn:0",
                "parameters": {"operation": "MESH_TO_ANIMATED_SPLATS", "target_object": "Mesh", "min_stretch": 0.9, "max_stretch": 0.5},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "gsplat_rig_ops", "target": "scn:0",
                "parameters": {"operation": "BIND_CAPTURED_SPLATS", "target_object": "Scan"},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "gsplat_rig_ops", "target": "scn:0",
                "parameters": {"operation": "REMOVE"},  # Missing explicit target_object
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "gsplat_rig_ops", "target": "scn:0",
                "parameters": {"operation": "MESH_TO_ANIMATED_SPLATS", "target_object": "Mesh", "alias": "bad alias!"},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "gsplat_rig_ops", "target": "scn:0",
                "parameters": {"operation": "INSPECT", "unknown_field": 1},
            })

        # stated() preserves ONLY explicitly supplied fields (zero default-clobbering on UPDATE_RIG_PARAMS!)
        upd_c = action_catalog.validate_operation({
            "kind": "gsplat_rig_ops", "target": "scn:0",
            "parameters": {"operation": "UPDATE_RIG_PARAMS", "target_object": "Splat", "opacity_mult": 0.7},
        })
        self.assertEqual(set(upd_c["parameters"].keys()), {"operation", "target_object", "opacity_mult"})
        opt_c = action_catalog.validate_operation({
            "kind": "gsplat_rig_ops", "target": "scn:0",
            "parameters": {"operation": "OPTIMIZE_SPLATS", "target_object": "Splat"},
        })
        self.assertNotIn("target_splats", opt_c["parameters"])
        bind_c = action_catalog.validate_operation({
            "kind": "gsplat_rig_ops", "target": "scn:0",
            "parameters": {"operation": "BIND_CAPTURED_SPLATS", "target_object": "Scan", "source_mesh": "Body"},
        })
        self.assertNotIn("relight", bind_c["parameters"])


class SamplerAndTriangleRigMathTests(unittest.TestCase):
    def test_triangle_frames_orthonormality_and_degenerate_fallback(self):
        p0 = np.array([[0.0, 0.0, 0.0], [1.0, 2.0, 3.0], [0.0, 0.0, 0.0]])
        p1 = np.array([[2.0, 0.0, 0.0], [1.0, 2.0, 3.0], [0.0, 3.0, 0.0]])
        p2 = np.array([[0.5, 1.5, 0.0], [1.0, 2.0, 3.0], [0.0, 0.0, 2.0]])
        R, q, areas, metrics, nrm = sm.triangle_frames(p0, p1, p2)
        self.assertEqual(R.shape, (3, 3, 3))
        self.assertEqual(q.shape, (3, 4))
        self.assertTrue(np.isfinite(R).all() and np.isfinite(q).all() and np.isfinite(metrics).all())
        R_rt = sm.quat_to_mat3_batch(q)
        self.assertLess(float(np.max(np.abs(R_rt - R))), 1e-5)
        self.assertAlmostEqual(float(areas[0]), 1.5, places=6)
        self.assertAlmostEqual(float(areas[1]), 0.0, places=6)  # Degenerate handled cleanly

    def test_sobel_detail_map_and_adaptive_sampling_cluster_on_features(self):
        # 64x64 texture: left half flat skin, right half sharp high-contrast brow/freckle stripes
        rgba = np.zeros((64, 64, 4), dtype=np.float32)
        rgba[:, :, :] = [0.85, 0.72, 0.62, 1.0]
        for y in range(4, 60, 4):
            rgba[y:y + 2, 36:62, :3] = [0.12, 0.06, 0.04]
        det = sm.compute_image_detail_map(rgba)
        self.assertGreater(float(det[:, 38:60].mean()), float(det[:, 4:28].mean()) * 10.0)

        verts, tris, uvs = _make_grid_mesh(nx=8, ny=8, size=2.0)
        tri_uvs = uvs[tris]  # (T, 3, 2)
        c_uv = tri_uvs.mean(axis=1)
        tri_det = np.maximum(
            np.maximum(sm.sample_image_bilinear(det, tri_uvs[:, 0, :]), sm.sample_image_bilinear(det, tri_uvs[:, 1, :])),
            np.maximum(sm.sample_image_bilinear(det, tri_uvs[:, 2, :]), sm.sample_image_bilinear(det, c_uv)),
        )

        def _color_fn(chosen, a_b, u_b, v_b):
            tu = tri_uvs[chosen]
            uv_pts = a_b[:, None] * tu[:, 0, :] + u_b[:, None] * tu[:, 1, :] + v_b[:, None] * tu[:, 2, :]
            return sm.sample_image_bilinear(rgba[:, :, :3], uv_pts), sm.sample_image_bilinear(det, uv_pts)

        adapt = sm.sample_mesh_to_animated_splats(
            verts, tris, tri_colors_fn=_color_fn, tri_detail_scores=tri_det,
            target_splats=4000, sampling_mode="ADAPTIVE", seed=7,
        )
        unif = sm.sample_mesh_to_animated_splats(
            verts, tris, tri_colors_fn=_color_fn, tri_detail_scores=tri_det,
            target_splats=4000, sampling_mode="UNIFORM", seed=7,
        )
        self.assertEqual(len(adapt["positions"]), 4000)
        # Adaptive puts far more splats on textured right half than uniform (~50%)
        adapt_right = float(np.mean(adapt["positions"][:, 0] > 0.12))
        unif_right = float(np.mean(unif["positions"][:, 0] > 0.12))
        self.assertGreater(adapt_right, 0.65)
        self.assertAlmostEqual(unif_right, 0.44, delta=0.06)

        # Silhouette sharpness shrinks radii on sharp ridges/boundaries vs silhouette_sharpness=0
        cube_v, cube_t = _make_bent_box_mesh()
        soft = sm.sample_mesh_to_animated_splats(cube_v, cube_t, target_splats=600, silhouette_sharpness=0.0, seed=5)
        sharp = sm.sample_mesh_to_animated_splats(cube_v, cube_t, target_splats=600, silhouette_sharpness=1.0, seed=5)
        self.assertLess(float(np.mean(sharp["scales"][:, 0])), float(np.mean(soft["scales"][:, 0])))
        # Determinism check
        adapt2 = sm.sample_mesh_to_animated_splats(
            verts, tris, tri_colors_fn=_color_fn, tri_detail_scores=tri_det,
            target_splats=4000, sampling_mode="ADAPTIVE", seed=7,
        )
        self.assertTrue(np.array_equal(adapt["positions"], adapt2["positions"]))

    def test_voronoi_closest_point_and_captured_bind_with_wigner_d_sh_and_elbow_clamp(self):
        # Single triangle in XY plane; test all 7 Voronoi regions
        p0 = np.tile([0.0, 0.0, 0.0], (7, 1))
        p1 = np.tile([2.0, 0.0, 0.0], (7, 1))
        p2 = np.tile([0.0, 2.0, 0.0], (7, 1))
        pts = np.array([
            [-1.0, -1.0, 0.5],   # Vertex A
            [3.0, -0.5, 0.5],    # Vertex B
            [-0.5, 3.0, 0.5],    # Vertex C
            [1.0, -1.0, 0.5],    # Edge AB
            [-1.0, 1.0, 0.5],    # Edge AC
            [2.0, 2.0, 0.5],     # Edge BC -> (1, 1, 0)
            [0.5, 0.5, 1.2],     # Interior -> (0.5, 0.5, 0)
        ])
        closest, u, v, dist = sm.closest_point_on_triangles(pts, p0, p1, p2)
        expected = np.array([
            [0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 2.0, 0.0],
            [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [1.0, 1.0, 0.0], [0.5, 0.5, 0.0],
        ])
        self.assertLess(float(np.max(np.abs(closest - expected))), 1e-6)
        self.assertTrue(np.all((u >= 0.0) & (v >= 0.0) & (u + v <= 1.0 + 1e-6)))

        # Bind captured splats (with off-surface offsets + random L1 SH bands) to mesh
        verts, tris, _uvs = _make_grid_mesh(nx=3, ny=3, size=2.0)
        rng = np.random.default_rng(13)
        n = 120
        sp_pos = np.column_stack([rng.uniform(-0.9, 0.9, n), rng.uniform(-0.9, 0.9, n), rng.uniform(0.02, 0.25, n)]).astype(np.float32)
        sp_rot = rng.normal(size=(n, 4)).astype(np.float32)
        sp_rot /= np.linalg.norm(sp_rot, axis=1, keepdims=True)
        sp_sc = rng.uniform(0.02, 0.08, (n, 3)).astype(np.float32)
        sh_bands = [rng.normal(0.0, 0.4, (n, 3)).astype(np.float32) for _ in range(3)]

        bind = sm.bind_captured_splats_to_mesh(sp_pos, sp_rot, sp_sc, verts, tris)
        # Rest pose reconstruction must be exact!
        ev_rest = sm.evaluate_triangle_bound_splats(
            verts, bind["v0"], bind["v1"], bind["v2"], bind["bary"], bind["local_offset"],
            bind["local_rot"], bind["rest_scale"], bind["rest_metric"], bind["local_normal"],
            rest_tri_rot_inv=bind["rest_tri_rot_inv"], rest_sh_bands=sh_bands, rotate_sh_l1=True,
        )
        self.assertLess(float(np.max(np.linalg.norm(ev_rest["positions"] - sp_pos, axis=1))), 1e-5)
        self.assertLess(float(np.max(np.abs(ev_rest["scales"] - sp_sc))), 1e-5)
        for k in range(3):
            self.assertLess(float(np.max(np.abs(ev_rest["sh_l1"][k] - sh_bands[k]))), 1e-5)

        # Rigid 90 deg rotation around Z + translation: verify Wigner-D L1 SH matches gsplat_edit_ops.rotate_sh_band1!
        ang = math.pi / 2.0
        Rz = np.array([[math.cos(ang), -math.sin(ang), 0.0],
                       [math.sin(ang), math.cos(ang), 0.0],
                       [0.0, 0.0, 1.0]])
        t_shift = np.array([1.5, -0.7, 0.4])
        v_rot = verts @ Rz.T + t_shift
        ev_rot = sm.evaluate_triangle_bound_splats(
            v_rot, bind["v0"], bind["v1"], bind["v2"], bind["bary"], bind["local_offset"],
            bind["local_rot"], bind["rest_scale"], bind["rest_metric"], bind["local_normal"],
            rest_tri_rot_inv=bind["rest_tri_rot_inv"], rest_sh_bands=sh_bands, rotate_sh_l1=True,
        )
        expected_pos = sp_pos @ Rz.T + t_shift
        self.assertLess(float(np.max(np.linalg.norm(ev_rot["positions"] - expected_pos, axis=1))), 1e-4)
        sh_ref = gops.rotate_sh_band1(np.stack(sh_bands, axis=1), Rz)
        for k in range(3):
            self.assertLess(float(np.max(np.abs(ev_rot["sh_l1"][k] - sh_ref[:, k, :]))), 1e-5)

        # Sharp elbow bend stress test: stretch X by 6x and squash Y to 0.05x
        v_extreme = verts.copy()
        v_extreme[:, 0] *= 6.0
        v_extreme[:, 1] *= 0.05
        ev_ext = sm.evaluate_triangle_bound_splats(
            v_extreme, bind["v0"], bind["v1"], bind["v2"], bind["bary"], bind["local_offset"],
            bind["local_rot"], bind["rest_scale"], bind["rest_metric"], bind["local_normal"],
            deform_scale_mode="ANISOTROPIC", min_stretch=0.45, max_stretch=2.2,
        )
        ratios = ev_ext["scales"] / sp_sc
        self.assertTrue(np.isfinite(ratios).all())
        self.assertGreaterEqual(float(ratios.min()), 0.45 - 1e-4)
        self.assertLessEqual(float(ratios.max()), 2.2 + 1e-4)

        # RIGID mode keeps rest scale untouched even under extreme deformation
        ev_rigid = sm.evaluate_triangle_bound_splats(
            v_extreme, bind["v0"], bind["v1"], bind["v2"], bind["bary"], bind["local_offset"],
            bind["local_rot"], bind["rest_scale"], bind["rest_metric"], bind["local_normal"],
            deform_scale_mode="RIGID",
        )
        self.assertLess(float(np.max(np.abs(ev_rigid["scales"] - sp_sc))), 1e-5)

    def test_optimize_splats_protects_high_detail_and_dilates_flat_survivors(self):
        rng = np.random.default_rng(9)
        n_flat, n_det = 800, 400
        # Overcrowded flat patch vs high-detail feature patch
        pos_flat = np.column_stack([rng.uniform(0.0, 0.3, n_flat), rng.uniform(0.0, 0.3, n_flat), np.zeros(n_flat)])
        pos_det = np.column_stack([rng.uniform(1.0, 1.3, n_det), rng.uniform(0.0, 0.3, n_det), np.zeros(n_det)])
        pos = np.vstack([pos_flat, pos_det]).astype(np.float32)
        op = np.full(n_flat + n_det, 0.95, dtype=np.float32)
        op[:20] = 0.005  # Below min_opacity -> pruned
        sc = np.tile([0.02, 0.02, 0.003], (n_flat + n_det, 1)).astype(np.float32)
        heat = np.concatenate([np.zeros(n_flat), np.ones(n_det)]).astype(np.float32)

        kept, dilate = sm.optimize_splat_indices(pos, op, sc, density_heat=heat, reduction_ratio=0.5, preserve_detail_weight=0.9)
        det_kept_rate = float(np.mean(kept >= n_flat) * len(kept) / n_det)
        flat_kept_rate = float(np.mean(kept < n_flat) * len(kept) / n_flat)
        self.assertGreater(det_kept_rate, flat_kept_rate * 1.5)
        self.assertTrue(np.all(op[kept] >= 0.03))
        # Flat survivors dilate more than detail survivors
        self.assertGreater(float(dilate[kept < n_flat].mean()), float(dilate[kept >= n_flat].mean()))

        # Orientation-independent surfel dilation expands the two largest axes even when axis 0 is thinnest!
        sc_thin_x = np.array([[0.002, 0.04, 0.05], [0.05, 0.002, 0.04], [0.04, 0.05, 0.002]], dtype=np.float32)
        dil_out = sm.dilate_two_largest_axes(sc_thin_x, np.array([1.5, 1.5, 1.5], dtype=np.float32))
        self.assertAlmostEqual(float(dil_out[0, 0]), 0.002, places=6)
        self.assertAlmostEqual(float(dil_out[0, 1]), 0.06, places=5)
        self.assertAlmostEqual(float(dil_out[1, 1]), 0.002, places=6)
        self.assertAlmostEqual(float(dil_out[2, 2]), 0.002, places=6)

    def test_sub_mm_voronoi_color_space_local_stretch_unbound_mask_and_spz_v2_rub(self):
        # 1. Sub-millimeter Voronoi interior accuracy (1 mm, 5 mm, 10 mm triangles -> u = v = 1/3, NEVER collapsed!)
        for scale_m in (1e-3, 5e-3, 1e-2):
            p0 = np.array([[0.0, 0.0, 0.0]])
            p1 = np.array([[scale_m, 0.0, 0.0]])
            p2 = np.array([[0.0, scale_m, 0.0]])
            pt = np.array([[scale_m / 3.0, scale_m / 3.0, scale_m * 0.2]])
            c, u, v, d = sm.closest_point_on_triangles(pt, p0, p1, p2)
            self.assertAlmostEqual(float(u[0]), 1.0 / 3.0, places=5, msg=f"scale={scale_m}")
            self.assertAlmostEqual(float(v[0]), 1.0 / 3.0, places=5, msg=f"scale={scale_m}")
            self.assertAlmostEqual(float(d[0]), scale_m * 0.2, places=6, msg=f"scale={scale_m}")

        # 2. Exact IEC 61966-2-1 linear <-> sRGB round-trip
        lin = np.array([[0.0, 0.0031308, 0.18, 0.5, 1.0]], dtype=np.float32)
        srgb = sm.linear_to_srgb(lin)
        self.assertAlmostEqual(float(srgb[0, 2]), 0.461356, places=4)
        self.assertLess(float(np.max(np.abs(sm.srgb_to_linear(srgb) - lin))), 1e-5)

        # 3. UV == 1.0 preserved without wrapping to 0.0 + EXTEND / CLIP extension modes
        img = np.zeros((4, 4, 3), dtype=np.float32)
        img[:, 0, 0] = 0.1  # left edge u=0
        img[:, 3, 0] = 0.9  # right edge u=1
        s_one = sm.sample_image_bilinear(img, np.array([[1.0, 0.5]], dtype=np.float32), extension="REPEAT")
        self.assertAlmostEqual(float(s_one[0, 0]), 0.9, places=4)
        s_clip = sm.sample_image_bilinear(img, np.array([[1.5, 0.5]], dtype=np.float32), extension="CLIP")
        self.assertAlmostEqual(float(s_clip[0, 0]), 0.0, places=4)

        # 4. Local-axis projection of anisotropic stretch on a 90-deg Z-rotated captured splat
        verts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
        tris = np.array([[0, 1, 2]], dtype=np.int64)
        # Splat rotated +90 deg around Z: local X aligns with triangle B (Y), local Y aligns with -T (-X)
        q90 = np.array([[math.sqrt(0.5), 0.0, 0.0, math.sqrt(0.5)]], dtype=np.float32)
        sp_pos = np.array([[0.25, 0.25, 0.0]], dtype=np.float32)
        sp_sc = np.array([[0.10, 0.05, 0.01]], dtype=np.float32)
        bind = sm.bind_captured_splats_to_mesh(sp_pos, q90, sp_sc, verts, tris)
        # Stretch triangle X (T) by 2.0x, keep Y (B) at 1.0x -> splat local Y should stretch 2x, local X stays 1x!
        v_str = verts.copy()
        v_str[:, 0] *= 2.0
        ev_s = sm.evaluate_triangle_bound_splats(
            v_str, bind["v0"], bind["v1"], bind["v2"], bind["bary"], bind["local_offset"],
            bind["local_rot"], bind["rest_scale"], bind["rest_metric"], bind["local_normal"],
            deform_scale_mode="ANISOTROPIC", min_stretch=0.25, max_stretch=3.0,
        )
        self.assertAlmostEqual(float(ev_s["scales"][0, 0]), 0.10, places=4)  # local X along B (1x)
        self.assertAlmostEqual(float(ev_s["scales"][0, 1]), 0.10, places=4)  # local Y along -T (0.05 * 2 = 0.10)

        # 5. Unbound mask freezes distant splats when max_bind_distance is set with prune_unbound=False
        pos2 = np.array([[0.25, 0.25, 0.0], [0.25, 0.25, 5.0]], dtype=np.float32)
        rot2 = np.tile([1.0, 0.0, 0.0, 0.0], (2, 1)).astype(np.float32)
        sc2 = np.tile([0.05, 0.05, 0.01], (2, 1)).astype(np.float32)
        b2 = sm.bind_captured_splats_to_mesh(pos2, rot2, sc2, verts, tris, max_bind_distance=0.5, prune_unbound=False)
        self.assertEqual(b2["bound_mask"].tolist(), [True, False])
        v_moved = verts + np.array([10.0, 0.0, 0.0])
        ev2 = sm.evaluate_triangle_bound_splats(
            v_moved, b2["v0"], b2["v1"], b2["v2"], b2["bary"], b2["local_offset"],
            b2["local_rot"], b2["rest_scale"], b2["rest_metric"], b2["local_normal"],
            bound_mask=b2["bound_mask"], rest_positions=pos2, rest_rotations=rot2,
        )
        self.assertAlmostEqual(float(ev2["positions"][0, 0]), 10.25, places=4)  # Bound splat moved
        self.assertAlmostEqual(float(ev2["positions"][1, 0]), 0.25, places=4)   # Unbound splat stayed frozen!

        # 6. Spec-compliant Niantic SPZ v2 (COLOR_SCALE=0.15, RFU<->RUB coords, SH bands 1..3 rotation!)
        rng = np.random.default_rng(123)
        n_sp = 32
        p_bl = rng.uniform(-2.0, 2.0, (n_sp, 3)).astype(np.float32)
        rgb_srgb = rng.uniform(0.05, 0.95, (n_sp, 3)).astype(np.float32)
        base_bl = np.column_stack([(rgb_srgb - 0.5) / gops.SH_C0, rng.uniform(0.2, 0.95, n_sp)]).astype(np.float32)
        sc_bl = rng.uniform(0.01, 0.3, (n_sp, 3)).astype(np.float32)
        q_bl = rng.normal(size=(n_sp, 4)).astype(np.float32)
        q_bl /= np.linalg.norm(q_bl, axis=1, keepdims=True)
        sh15 = [rng.uniform(-0.6, 0.6, (n_sp, 3)).astype(np.float32) for _ in range(15)]
        with tempfile.TemporaryDirectory() as td:
            spz_p = Path(td) / "spec_sh3.spz"
            res = gops.write_spz_v2(str(spz_p), p_bl, base_bl, sc_bl, q_bl, sh_bands=sh15)
            self.assertEqual(res["sh_degree"], 3)
            rt = gops.read_spz_v2(str(spz_p))
            self.assertLess(float(np.max(np.abs(rt["positions"] - p_bl))), 1e-3)
            self.assertLess(float(np.max(np.abs(rt["radiance_base"][:, :3] - base_bl[:, :3]))), 0.03)
            self.assertLess(float(np.max(np.abs(rt["radiance_base"][:, 3] - base_bl[:, 3]))), 0.01)
            q_dot = np.abs(np.sum(rt["rotations"] * q_bl, axis=1))
            self.assertGreater(float(q_dot.min()), 0.995)
            self.assertEqual(len(rt["sh_bands"]), 15)
            for k in range(15):
                self.assertLess(float(np.max(np.abs(rt["sh_bands"][k] - sh15[k]))), 0.02, f"SH band {k}")


class StagedPreviewAndDiscoveryParityTests(unittest.TestCase):
    def test_staged_preview_isolation_path_guard_and_linked_refusal(self):
        mesh = SimpleNamespace(name="HeroHead", type="MESH", library=None, override_library=None, data=SimpleNamespace(name="HeroHead", library=None))
        linked_pc = SimpleNamespace(name="LinkedScan", type="POINTCLOUD", library="lib.blend", override_library=None, data=SimpleNamespace(name="LinkedScan", library=None))
        pc = SimpleNamespace(name="ScanCloud", type="POINTCLOUD", library=None, override_library=None, data=SimpleNamespace(name="ScanCloud", library=None))
        scene = SimpleNamespace(objects={"HeroHead": mesh, "LinkedScan": linked_pc, "ScanCloud": pc})
        ctx = SimpleNamespace(scene=scene, objects=scene.objects, aliases={}, extras={}, track_id="trk-1", is_live_card=False)

        # Staged MESH_TO_ANIMATED_SPLATS returns PREVIEW receipt and registers $alias
        rec = v4r.v400_apply_scene_or_create_kernel(ctx, {
            "kind": "gsplat_rig_ops", "target": None,
            "parameters": {"operation": "MESH_TO_ANIMATED_SPLATS", "target_object": "HeroHead", "alias": "head_splat"},
        })
        self.assertTrue(rec["ok"] and rec["preview_only"] and not rec["scene_changed"])
        self.assertIsNone(rec["measured"])
        self.assertEqual(ctx.extras["v400_planned_aliases"]["head_splat"], "HeroHead_Anim3DGS")
        self.assertEqual(ctx.aliases, {})

        # Linked PointCloud refused on mutating BIND_CAPTURED_SPLATS
        with self.assertRaises(RefusalError) as err:
            v4r.v400_apply_scene_or_create_kernel(ctx, {
                "kind": "gsplat_rig_ops", "target": None,
                "parameters": {"operation": "BIND_CAPTURED_SPLATS", "target_object": "LinkedScan", "source_mesh": "HeroHead"},
            })
        self.assertEqual(err.exception.code, "READ_ONLY")

        # Path traversal refused on BAKE_4DGS_SEQUENCE output_dir when server confinement is active
        from angelo_agent import v300_path_guard
        with tempfile.TemporaryDirectory() as td, v300_path_guard.server_confinement(td):
            with self.assertRaises(RefusalError):
                v4r.v400_apply_scene_or_create_kernel(ctx, {
                    "kind": "gsplat_rig_ops", "target": None,
                    "parameters": {"operation": "BAKE_4DGS_SEQUENCE", "target_object": "ScanCloud", "output_dir": "../../etc/evil"},
                })

    def test_discovery_surfaces_and_game_dev_card_gsplat_tab(self):
        # Feature guide & scope=FEATURE / scope=ACTION discovery
        by_id = {g.id: g for g in feature_guide.GUIDES}
        self.assertIn("gsplat_rig", by_id)
        self.assertIn("gsplat_rig_ops", by_id["gsplat_rig"].agent)
        self.assertIn("gsplat_rig_ops", by_id["splat_mesh"].agent)

        for q in ("3dgs", "4dgs", "splat", "kiri", "spz", "playcanvas", "niantic", "ply", "gaussianavatars", "splatting", "nerf"):
            f_res = v330_tools_registry.execute_catalog_search({"query": q, "scope": "FEATURE", "limit": 5})
            self.assertIn("gsplat_rig", [m["id"] for m in f_res["matches"]], f"FEATURE search missed {q}")
            a_res = agent_catalog_ux.search_action_catalog(q, scope="ACTION", limit=6)
            self.assertIn("gsplat_rig_ops", [m["kind"] for m in a_res["matches"]], f"ACTION search missed {q}")

        # Signature card classifies gsplat_rig_ops cleanly & includes chooser line + priority params & note
        self.assertEqual(asc.classify_domain("gsplat_rig_ops"), "Rigging, Bones & Weights")
        sig = asc.render_signature_card(include_mcp=False)
        self.assertIn("gsplat_rig_ops", sig)
        self.assertIn("UPDATE_RIG_PARAMS only changes supplied keys", sig)

        # MCP deferred payload stays <= 16,500 B
        deferred_bytes = len(json.dumps(external_mcp_tools.app_tools("deferred"), separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        self.assertLessEqual(deferred_bytes, 16500)

        # GameDevCard 4th tab (GSPLAT): presets, live rig tuning, 2-click destructive remove, dedicated 4DGS output & frames!
        class _Src:
            def __init__(self, has_rig=False):
                self.calls = []
                self.has_rig = has_rig

            def snapshot(self):
                return game_dev_card.Snapshot(
                    "HeroHead", "", "/proj/Exports/GameDev", card_keep_clear.NOTHING,
                    splat_name="HeroHead_Anim3DGS", splat_count=35000, splat_bound_mesh="HeroHead",
                    splat_has_rig=self.has_rig, splat_heatmap_on=False, splat_topology_ok=True,
                    splat_sh_degree=1, mesh_has_uv=True, mesh_tex_count=2,
                    scene_frame_start=1, scene_frame_end=48, default_gs_output_dir="/proj/Exports/4DGS",
                )

            def apply(self, action, params, _host=None):
                self.calls.append((action, dict(params)))
                return (True, "success", f"ran {action}", "")

        class _Host:
            def redraw(self):
                pass

            def close(self, _why):
                pass

        src = _Src(has_rig=True)
        card = game_dev_card.GameDevCard(src)
        card.select_target_tab("gsplat_rig")
        self.assertEqual(card.tab, "GSPLAT")
        v0 = card.version()
        self.assertEqual(card.gs_output_field.text, "/proj/Exports/4DGS")
        self.assertEqual((card.gs_frame_start, card.gs_frame_end), (1, 48))
        card.act("gs_preset", "65000", _Host())
        self.assertEqual(card.gs_target_splats, 65000)
        card.act("gs_sampling", "CURVATURE_ONLY", _Host())
        card.act("gs_scale_mode", "ISOTROPIC", _Host())  # Triggers live gs_update_rig when rigged!
        card.act("gs_export_fmt", "PLY", _Host())
        card.act("toggle_gs_rig", None, _Host())
        card.act("toggle_gs_relight", None, _Host())
        card.act("toggle_gs_hide_src", None, _Host())
        self.assertNotEqual(v0, card.version())
        # 2-click destructive remove safety
        card.act("gs_remove", None, _Host())
        self.assertTrue(card.gs_confirm_remove)
        self.assertNotIn("gs_remove", [c[0] for c in src.calls])
        card.act("gs_remove", None, _Host())
        self.assertFalse(card.gs_confirm_remove)
        for act in ("gs_mesh_to_anim", "gs_bind_captured", "gs_heatmap", "gs_optimize", "gs_unbind", "gs_export_4dgs"):
            card.act(act, None, _Host())
        self.assertEqual(
            [c[0] for c in src.calls],
            ["gs_update_rig", "gs_remove", "gs_mesh_to_anim", "gs_bind_captured", "gs_heatmap", "gs_optimize", "gs_unbind", "gs_export_4dgs"],
        )


if __name__ == "__main__":
    unittest.main()
