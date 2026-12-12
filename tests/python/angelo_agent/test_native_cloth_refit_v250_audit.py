# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Comprehensive host unit tests verifying EVERY P0/P1 fix from the 4-way Clothing Autofit v2.5.0 audit."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
ADDONS = ROOT / "scripts" / "addons_core"
if str(ADDONS) not in sys.path:
    sys.path.insert(0, str(ADDONS))


def _make_cylinder(radius, z_lo, z_hi, cx=0.0, cy=0.0, n_seg=24, n_rings=10, flip=False):
    import numpy as np

    verts = []
    for r in range(n_rings):
        z = z_lo + (z_hi - z_lo) * (r / max(1, n_rings - 1))
        for s in range(n_seg):
            ang = 2.0 * math.pi * s / n_seg
            verts.append((cx + radius * math.cos(ang), cy + radius * math.sin(ang), z))
    edges, tris = [], []
    for r in range(n_rings):
        for s in range(n_seg):
            a = r * n_seg + s
            b = r * n_seg + ((s + 1) % n_seg)
            edges.append((a, b))
            if r + 1 < n_rings:
                c = (r + 1) * n_seg + s
                d = (r + 1) * n_seg + ((s + 1) % n_seg)
                edges.append((a, c))
                if flip:
                    tris.append((a, d, b))
                    tris.append((a, c, d))
                else:
                    tris.append((a, b, d))
                    tris.append((a, d, c))
    return (
        np.asarray(verts, dtype=np.float64),
        np.asarray(edges, dtype=np.int32),
        np.asarray(tris, dtype=np.int32),
    )


def _make_two_thigh_body_query(r_leg=0.075, x_off=0.095, z_lo=0.0, z_hi=0.80):
    import numpy as np

    def _query(pts):
        p = np.asarray(pts, dtype=np.float64)
        dl = np.hypot(p[:, 0] - x_off, p[:, 1]) - r_leg
        dr = np.hypot(p[:, 0] + x_off, p[:, 1]) - r_leg
        use_l = dl <= dr
        cx = np.where(use_l, x_off, -x_off)
        rx = p[:, 0] - cx
        ry = p[:, 1]
        rad = np.maximum(np.hypot(rx, ry), 1e-8)
        nx, ny = rx / rad, ry / rad
        nz = np.zeros_like(nx)
        near = np.column_stack([cx + nx * r_leg, ny * r_leg, np.clip(p[:, 2], z_lo, z_hi)])
        norm = np.column_stack([nx, ny, nz])
        sd = np.where(use_l, dl, dr)
        return near, norm, sd

    return _query


def _make_humanoid_verts_and_bones(yaw_deg=0.0, arm_angle_deg=35.0):
    import numpy as np

    v_parts = []
    # Trunk cylinder (z: 0.78..1.42)
    tv, _, _ = _make_cylinder(0.13, 0.78, 1.42, n_seg=20, n_rings=10)
    tv[:, 1] *= 0.78
    v_parts.append(tv)
    # Head (z: 1.48..1.70)
    hv, _, _ = _make_cylinder(0.08, 1.48, 1.70, n_seg=14, n_rings=6)
    v_parts.append(hv)
    # Two legs (z: 0.0..0.78)
    for sx in (1.0, -1.0):
        lv, _, _ = _make_cylinder(0.065, 0.0, 0.78, cx=sx * 0.085, n_seg=14, n_rings=10)
        v_parts.append(lv)
        # Foot pointing toward -Y (canonical front)
        fv = np.array([[sx * 0.085, -0.14, 0.02], [sx * 0.085, -0.12, 0.04], [sx * 0.085, 0.04, 0.02]])
        v_parts.append(fv)
    # Two arms
    ang = math.radians(arm_angle_deg)
    for sx in (1.0, -1.0):
        pts = []
        for k in range(10):
            u = k / 9.0
            ax = sx * (0.16 + u * 0.45 * math.cos(ang))
            az = 1.38 - u * 0.45 * math.sin(ang)
            for s in range(10):
                th = 2.0 * math.pi * s / 10
                pts.append((ax, 0.04 * math.cos(th), az + 0.04 * math.sin(th)))
        v_parts.append(np.asarray(pts, dtype=np.float64))

    verts = np.vstack(v_parts)
    bones = [
        {"name": "b_root", "head": (0.0, 0.0, 0.84), "tail": (0.0, 0.0, 0.96), "parent": None, "deform": True},
        {"name": "b_mid", "head": (0.0, 0.0, 0.96), "tail": (0.0, 0.0, 1.15), "parent": "b_root", "deform": True},
        {"name": "b_up", "head": (0.0, 0.0, 1.15), "tail": (0.0, 0.0, 1.38), "parent": "b_mid", "deform": True},
        {"name": "b_nk", "head": (0.0, 0.0, 1.38), "tail": (0.0, 0.0, 1.48), "parent": "b_up", "deform": True},
        {"name": "b_hd", "head": (0.0, 0.0, 1.48), "tail": (0.0, 0.0, 1.68), "parent": "b_nk", "deform": True},
    ]
    for tag, sx in (("a", 1.0), ("b", -1.0)):
        sh = (sx * 0.16, 0.0, 1.38)
        el = (sx * (0.16 + 0.24 * math.cos(ang)), 0.0, 1.38 - 0.24 * math.sin(ang))
        wr = (sx * (0.16 + 0.46 * math.cos(ang)), 0.0, 1.38 - 0.46 * math.sin(ang))
        bones.extend([
            {"name": "cl_" + tag, "head": (sx * 0.04, 0.0, 1.38), "tail": sh, "parent": "b_up", "deform": True},
            {"name": "ua_" + tag, "head": sh, "tail": el, "parent": "cl_" + tag, "deform": True},
            {"name": "fa_" + tag, "head": el, "tail": wr, "parent": "ua_" + tag, "deform": True},
            {"name": "th_" + tag, "head": (sx * 0.085, 0.0, 0.80), "tail": (sx * 0.085, 0.0, 0.42), "parent": "b_root", "deform": True},
            {"name": "sh_" + tag, "head": (sx * 0.085, 0.0, 0.42), "tail": (sx * 0.085, 0.0, 0.04), "parent": "th_" + tag, "deform": True},
        ])
    if abs(yaw_deg) > 1e-6:
        rad = math.radians(yaw_deg)
        c, s = math.cos(rad), math.sin(rad)
        rot = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        verts = verts @ rot.T
        for b in bones:
            h = np.asarray(b["head"]) @ rot.T
            t = np.asarray(b["tail"]) @ rot.T
            b["head"] = (float(h[0]), float(h[1]), float(h[2]))
            b["tail"] = (float(t[0]), float(t[1]), float(t[2]))
    return verts, bones


class ClothAutofitV250AuditTests(unittest.TestCase):
    def test_native_bvh_and_surface_index_exact_signed_dist(self):
        import numpy as np
        from angelo_agent.cloth_contact_hash import MeshSurfaceIndex
        from angelo_agent.deformable_bvh_bridge import bvh_native_available, try_create_native_bvh

        # Unit cube [-0.5, 0.5]^3
        v = np.array([
            [-0.5, -0.5, -0.5], [0.5, -0.5, -0.5], [0.5, 0.5, -0.5], [-0.5, 0.5, -0.5],
            [-0.5, -0.5, 0.5], [0.5, -0.5, 0.5], [0.5, 0.5, 0.5], [-0.5, 0.5, 0.5],
        ], dtype=np.float64)
        t = np.array([
            [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
            [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
            [0, 4, 7], [0, 7, 3], [1, 2, 6], [1, 6, 5],
        ], dtype=np.int32)
        pts = np.array([
            [0.8, 0.0, 0.0],     # +0.3 outside face
            [0.2, 0.0, 0.0],     # -0.3 inside
            [0.8, 0.8, 0.8],     # outside corner (+sqrt(0.27))
            [-0.4, -0.35, -0.30],  # -0.1 inside near unique face x=-0.5
        ], dtype=np.float64)

        idx_py = MeshSurfaceIndex(v, t, use_native=False)
        n_py, ti_py, _b_py, d_py, h_py = idx_py.query_closest(pts, max_search_r=2.0)
        self.assertTrue(np.all(h_py))
        self.assertAlmostEqual(float(d_py[0]), 0.3, places=4)
        self.assertAlmostEqual(float(d_py[2]), math.sqrt(0.27), places=4)

        if bvh_native_available():
            with try_create_native_bvh(v, t) as nb:
                near, _nrm, sd, ti, bary = nb.query(pts, max_radius=0.0, return_tri=True, return_bary=True)
                self.assertAlmostEqual(float(sd[0]), 0.3, places=4)
                self.assertAlmostEqual(float(sd[1]), -0.3, places=4)
                self.assertAlmostEqual(float(sd[2]), math.sqrt(0.27), places=4)
                self.assertAlmostEqual(float(sd[3]), -0.1, places=4)
                self.assertTrue(np.allclose(np.sum(bary, axis=1), 1.0, atol=1e-4))
                self.assertTrue(np.allclose(near, n_py, atol=1e-4))
                self.assertTrue(np.all(ti >= 0))

    def test_bsd_inner_thigh_no_normal_flip_and_48mm_deep_inversion(self):
        import numpy as np
        from angelo_agent.cloth_contact_hash import MeshSurfaceIndex
        from angelo_agent.cloth_fit_metrics import (
            measure_inter_layer_penetration_bsd,
            project_layer_separation_bsd,
        )
        from angelo_agent.cloth_multilayer_sim import ClothLayerInput, solve_multilayer_cloth

        # 1. Two parallel thighs: medial inner-thigh surface has body normal pointing TOWARD midline (opposite garment centroid!).
        bq = _make_two_thigh_body_query(r_leg=0.075, x_off=0.095)
        iv_l, ie_l, it_l = _make_cylinder(0.085, 0.15, 0.70, cx=0.095, n_seg=24, n_rings=8)
        ov_l, oe_l, ot_l = _make_cylinder(0.080, 0.15, 0.70, cx=0.095, n_seg=24, n_rings=8)  # 5 mm behind inner on ALL sides incl. medial!
        idx = MeshSurfaceIndex(iv_l, it_l)
        try:
            cl0, mp0, _pd0 = measure_inter_layer_penetration_bsd(ov_l, idx, bq)
            self.assertEqual(cl0, len(ov_l))
            self.assertAlmostEqual(mp0, 5.0, delta=0.5)
            ox = ov_l.copy()
            project_layer_separation_bsd(ox, np.arange(len(ox), dtype=np.int32), ot_l, iv_l, idx, 0.003, bq, friction=0.0)
            cl1, mp1, _pd1 = measure_inter_layer_penetration_bsd(ox, idx, bq)
            self.assertEqual(cl1, 0)
            self.assertEqual(mp1, 0.0)
            # Medial inner-thigh vertices (x < 0.095) must have moved TOWARD midline (smaller x, outward from thigh), NEVER into thigh!
            _, _, sd_after = bq(ox)
            self.assertGreater(float(np.min(sd_after)), 0.011)
        finally:
            idx.close()

        # 2. Deep 48mm inversion (previously silently masked as 0 by `sd > -0.045` cutoff!)
        def _cyl_bq(pts):
            p = np.asarray(pts, dtype=np.float64)
            r = np.maximum(np.hypot(p[:, 0], p[:, 1]), 1e-8)
            nx, ny = p[:, 0] / r, p[:, 1] / r
            near = np.column_stack([nx * 0.12, ny * 0.12, p[:, 2]])
            return near, np.column_stack([nx, ny, np.zeros_like(nx)]), r - 0.12

        iv, ie, it = _make_cylinder(0.180, 0.2, 0.8, n_seg=24, n_rings=8)
        ov, oe, ot = _make_cylinder(0.132, 0.2, 0.8, n_seg=24, n_rings=8)  # 48 mm behind inner!
        idx2 = MeshSurfaceIndex(iv, it)
        try:
            cl_deep, mp_deep, _ = measure_inter_layer_penetration_bsd(ov, idx2, _cyl_bq)
            self.assertGreater(cl_deep, 0)
            self.assertGreater(mp_deep, 46.0)
        finally:
            idx2.close()

        solved, rec = solve_multilayer_cloth(
            [
                ClothLayerInput(name="Inner", verts=iv, edges=ie, tris=it, layer_order=1),
                ClothLayerInput(name="Outer", verts=ov, edges=oe, tris=ot, layer_order=2),
            ],
            _cyl_bq,
            substeps=16,
            layer_gap_mm=2.0,
        )
        self.assertGreater(rec["pre_inter_layer_penetration_mm"], 46.0)
        self.assertEqual(rec["post_inter_layer_clipped_verts"], 0)
        self.assertEqual(rec["post_body_clipped_verts"], 0)

    def test_equal_layer_order_separation(self):
        import numpy as np
        from angelo_agent.cloth_multilayer_sim import ClothLayerInput, solve_multilayer_cloth

        def _cyl_bq(pts):
            p = np.asarray(pts, dtype=np.float64)
            r = np.maximum(np.hypot(p[:, 0], p[:, 1]), 1e-8)
            nx, ny = p[:, 0] / r, p[:, 1] / r
            return np.column_stack([nx * 0.12, ny * 0.12, p[:, 2]]), np.column_stack([nx, ny, np.zeros_like(nx)]), r - 0.12

        a_v, a_e, a_t = _make_cylinder(0.130, 0.2, 0.7, n_seg=20, n_rings=8)
        b_v, b_e, b_t = _make_cylinder(0.1305, 0.2, 0.7, n_seg=20, n_rings=8)  # Same layer_order=1, 0.5 mm apart!
        solved, rec = solve_multilayer_cloth(
            [
                ClothLayerInput(name="LayerA", verts=a_v, edges=a_e, tris=a_t, layer_order=1),
                ClothLayerInput(name="LayerB", verts=b_v, edges=b_e, tris=b_t, layer_order=1),
            ],
            _cyl_bq,
            substeps=12,
            layer_gap_mm=2.0,
        )
        self.assertEqual(rec["post_inter_layer_clipped_verts"], 0)
        ra = float(np.median(np.hypot(solved[0][:, 0], solved[0][:, 1])))
        rb = float(np.median(np.hypot(solved[1][:, 0], solved[1][:, 1])))
        self.assertGreater(abs(rb - ra), 0.0018)

    def test_right_arm_role_and_yawed_avatar_90_180_with_rigid_button(self):
        import numpy as np
        from angelo_agent.cloth_refit_align import align_garment_profile_free, infer_body_frame
        from angelo_agent.cloth_refit_sim import solve_cloth_refit

        for yaw in (0.0, 90.0, 180.0):
            bv, bones = _make_humanoid_verts_and_bones(yaw_deg=yaw, arm_angle_deg=35.0)
            frame = infer_body_frame(bv, bones)
            # Both left & right upper arms resolved accurately regardless of yaw!
            self.assertIn("upper_arm_l", frame.bone_roles)
            self.assertIn("upper_arm_r", frame.bone_roles)
            self.assertNotEqual(frame.bone_roles["upper_arm_l"], frame.bone_roles["upper_arm_r"])
            if yaw != 0.0:
                self.assertFalse(frame.orient.is_canonical)

            # Create canonical garment torso + rigid 4-vert button island in front of chest, then align to yawed avatar
            gv, ge, gt = _make_cylinder(0.15, 0.90, 1.36, n_seg=20, n_rings=8)
            btn_idx0 = len(gv)
            btn = np.array([
                [0.0, -0.165, 1.15], [0.014, -0.165, 1.15],
                [0.014, -0.165, 1.164], [0.0, -0.165, 1.164],
            ], dtype=np.float64)
            btn_edges = np.array([
                [btn_idx0, btn_idx0 + 1], [btn_idx0 + 1, btn_idx0 + 2],
                [btn_idx0 + 2, btn_idx0 + 3], [btn_idx0 + 3, btn_idx0],
            ], dtype=np.int32)
            gv_all = np.vstack([gv, btn])
            ge_all = np.vstack([ge, btn_edges])
            btn_diag0 = float(np.linalg.norm(btn[2] - btn[0]))

            aligned, info, cmask, islands, bindings = align_garment_profile_free(
                gv_all, ge_all, gt, frame, align_mode="AUTO", preserve_rigid_islands=True,
            )
            self.assertEqual(len(islands), 1)
            btn_diag1 = float(np.linalg.norm(aligned[btn_idx0 + 2] - aligned[btn_idx0]))
            self.assertAlmostEqual(btn_diag1, btn_diag0, delta=1e-4)

            # Solve against a matching yawed trunk cylinder SDF -> 0 clips & button stays rigid!
            def _trunk_bq(pts, o=frame.orient):
                pc = o.to_canonical(pts)
                r = np.maximum(np.hypot(pc[:, 0], pc[:, 1]), 1e-8)
                nx, ny = pc[:, 0] / r, pc[:, 1] / r
                nc = np.column_stack([nx * 0.13, ny * 0.13, pc[:, 2]])
                nrm_c = np.column_stack([nx, ny, np.zeros_like(nx)])
                return o.from_canonical(nc), o.from_canonical_vecs(nrm_c), r - 0.13

            solved, srec = solve_cloth_refit(
                aligned, ge_all, gt, _trunk_bq,
                cloth_mask=cmask, rigid_islands=islands, rigid_bindings=bindings,
                clearance_mm=3.0, sim_steps=8,
            )
            self.assertEqual(srec["post_clipped_verts"], 0)
            btn_diag2 = float(np.linalg.norm(solved[btn_idx0 + 2] - solved[btn_idx0]))
            self.assertAlmostEqual(btn_diag2, btn_diag0, delta=1e-4)

    def test_shorts_sleeved_dress_detached_boot_and_hood_extrapolation(self):
        import numpy as np
        from angelo_agent.cloth_refit_align import align_garment_profile_free, infer_body_frame
        from angelo_agent.cloth_refit_rigid import classify_garment_region

        bv, bones = _make_humanoid_verts_and_bones(yaw_deg=0.0, arm_angle_deg=35.0)
        frame = infer_body_frame(bv, bones)

        # 1. Shorts (2 bifurcated short legs, height = 0.30 m) must NOT stretch down to ankles (z ~ 0.05)!
        l1, e1, t1 = _make_cylinder(0.08, 0.55, 0.85, cx=0.09, n_seg=14, n_rings=6)
        l2, e2, t2 = _make_cylinder(0.08, 0.55, 0.85, cx=-0.09, n_seg=14, n_rings=6)
        waist, ew, tw = _make_cylinder(0.16, 0.84, 0.96, n_seg=18, n_rings=4)
        n1, n2 = len(l1), len(l2)
        sh_v = np.vstack([l1, l2, waist])
        sh_e = np.vstack([e1, e2 + n1, ew + n1 + n2])
        sh_t = np.vstack([t1, t2 + n1, tw + n1 + n2])
        aligned_sh, sh_info, _, _, _ = align_garment_profile_free(sh_v, sh_e, sh_t, frame, align_mode="AUTO")
        self.assertEqual(sh_info["region"], "PANTS")
        self.assertGreater(float(aligned_sh[:, 2].min()), 0.40)

        # 2. Sleeved floor-length dress (tall trunk + wide upper sleeves) classifies as SLEEVED_DRESS!
        dv, de, dt = _make_cylinder(0.15, 0.15, 1.40, n_seg=20, n_rings=14)
        sl_l, sel, _ = _make_cylinder(0.055, 1.05, 1.36, cx=0.36, n_seg=10, n_rings=6)
        sl_r, ser, _ = _make_cylinder(0.055, 1.05, 1.36, cx=-0.36, n_seg=10, n_rings=6)
        nd, nl = len(dv), len(sl_l)
        dress_v = np.vstack([dv, sl_l, sl_r])
        dress_e = np.vstack([de, sel + nd, ser + nd + nl])
        reg = classify_garment_region(dress_v, dress_e)
        self.assertEqual(reg["region"], "SLEEVED_DRESS")

        # 3. Detached boot below waist must NOT be rotated as a sleeve!
        top_v, top_e, top_t = _make_cylinder(0.15, 0.95, 1.38, n_seg=16, n_rings=6)
        boot_v, boot_e, boot_t = _make_cylinder(0.07, 0.05, 0.25, cx=0.32, n_seg=10, n_rings=4)
        n_top = len(top_v)
        comb_v = np.vstack([top_v, boot_v])
        comb_e = np.vstack([top_e, boot_e + n_top])
        comb_t = np.vstack([top_t, boot_t + n_top])
        from angelo_agent.cloth_refit_align import _match_sleeves_to_target
        before_boot = comb_v[n_top:].copy()
        _match_sleeves_to_target(comb_v, np.ones(len(comb_v), dtype=bool), frame, garment_edges=comb_e)
        self.assertLess(float(np.max(np.abs(comb_v[n_top:] - before_boot))), 1e-6)

        # 4. Hood extending above source z_max extrapolates cleanly instead of flattening to target z_max!
        hood_v, hood_e, hood_t = _make_cylinder(0.14, 1.00, 1.82, n_seg=16, n_rings=10)
        aligned_h, _, _, _, _ = align_garment_profile_free(hood_v, hood_e, hood_t, frame, source_frame=frame, align_mode="AUTO")
        self.assertGreater(float(aligned_h[:, 2].max()), frame.z_max + 0.05)

    def test_skirt_center_seam_ipose_arms_all_banned_and_vectorized_smooth(self):
        import numpy as np
        from angelo_agent.cloth_geodesic_seeds import PART_ARM_L, PART_ARM_R, PART_LEG_L, PART_LEG_R, PART_TRUNK
        from angelo_agent.cloth_geodesic_weights import (
            _build_weighted_graph,
            classify_garment_parts_geodesic,
            enforce_part_isolation_dense,
            enforce_part_isolation_sparse,
            multi_source_geodesic,
            single_pass_voronoi_geodesic,
        )
        from angelo_agent.cloth_refit_align import infer_body_frame
        from angelo_agent.cloth_refit_weight_math import prune_and_normalize_sparse, smooth_weights_sparse

        bv, bones = _make_humanoid_verts_and_bones(yaw_deg=0.0, arm_angle_deg=72.0)  # Near-hanging I-pose!
        frame = infer_body_frame(bv, bones)

        # 1. Single-tube skirt below crotch must have ZERO PART_LEG_L / PART_LEG_R split!
        sk_v, sk_e, _ = _make_cylinder(0.18, 0.35, 0.95, n_seg=24, n_rings=10)
        sk_parts, _ = classify_garment_parts_geodesic(sk_v, sk_e, frame, garment_region="SKIRT")
        self.assertFalse(np.any((sk_parts == PART_LEG_L) | (sk_parts == PART_LEG_R)))
        self.assertTrue(np.all(sk_parts == PART_TRUNK))

        # 2. Hanging I-pose sleeves get seeded into ARM_L / ARM_R using bone geometry!
        sh_v, sh_e, _ = _make_cylinder(0.14, 0.85, 1.38, n_seg=20, n_rings=8)
        ang = math.radians(72.0)
        sl_v, sl_e, _ = _make_cylinder(0.055, 0.96, 1.36, cx=0.16 + 0.22 * math.cos(ang), n_seg=12, n_rings=6)
        n_sh = len(sh_v)
        g_v = np.vstack([sh_v, sl_v])
        g_e = np.vstack([sh_e, sl_e + n_sh])
        parts_i, _ = classify_garment_parts_geodesic(g_v, g_e, frame, garment_region="SLEEVED_UPPER", bones=bones)
        self.assertGreater(int(np.count_nonzero(parts_i == PART_ARM_L)), 0)

        # 3. Single-pass Voronoi matches multi-pass Dijkstra exactly!
        adj = _build_weighted_graph(sk_v, sk_e)
        seeds = {0: [0, 1], 1: [len(sk_v) - 1, len(sk_v) - 2]}
        owner, _md = single_pass_voronoi_geodesic(adj, seeds, len(sk_v))
        d0 = multi_source_geodesic(adj, seeds[0])
        d1 = multi_source_geodesic(adj, seeds[1])
        expected = np.where(d0 <= d1, 0, 1).astype(np.int8)
        self.assertTrue(np.array_equal(owner, expected))

        # 4. All-banned row NEVER fails open to banned arm bone!
        chains = {"arm_l": {1}, "arm_r": {2}, "arm_limb": {1, 2}, "arm_all": {1, 2}, "leg_l": {3}, "leg_r": {4}, "trunk": {0}}
        w_dense = np.array([[0.0, 1.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0, 0.0]], dtype=np.float64)
        pts2 = np.array([[0.0, 0.0, 0.90], [0.0, 0.0, 0.92]], dtype=np.float64)
        parts2 = np.array([PART_TRUNK, PART_TRUNK], dtype=np.int8)
        w_iso = enforce_part_isolation_dense(w_dense, pts2, parts2, chains, frame, is_lower=True)
        self.assertEqual(float(w_iso[0, 1]), 0.0)
        self.assertAlmostEqual(float(w_iso[0, 0]), 1.0, places=5)

        gi = np.array([[1, -1, -1, -1], [0, -1, -1, -1]], dtype=np.int32)
        gv = np.array([[1.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]], dtype=np.float64)
        si, sv = enforce_part_isolation_sparse(gi, gv, pts2, parts2, chains, frame, is_lower=True)
        self.assertNotIn(1, si[0].tolist())
        self.assertEqual(int(si[0, 0]), 0)

        # 5. Vectorized smooth_weights_sparse & prune_and_normalize_sparse maintain row-sum = 1.0
        n_v = len(sk_v)
        sp_i = np.full((n_v, 6), -1, dtype=np.int32)
        sp_v = np.zeros((n_v, 6), dtype=np.float64)
        sp_i[:, 0] = np.where(sk_v[:, 0] >= 0.0, 0, 3)
        sp_v[:, 0] = 1.0
        sm_i, sm_v = smooth_weights_sparse(sp_i, sp_v, sk_e, iterations=4, lam=0.45)
        pr_i, pr_v = prune_and_normalize_sparse(sm_i, sm_v, max_influences=4)
        self.assertEqual(pr_i.shape, (n_v, 4))
        self.assertTrue(np.allclose(np.sum(pr_v, axis=1), 1.0, atol=1e-5))

    def test_double_walled_lining_pin_targets_and_snug_no_hem_flare(self):
        import numpy as np
        from angelo_agent.cloth_refit_sim import solve_cloth_refit

        def _cyl_bq(pts):
            p = np.asarray(pts, dtype=np.float64)
            r = np.maximum(np.hypot(p[:, 0], p[:, 1]), 1e-8)
            nx, ny = p[:, 0] / r, p[:, 1] / r
            return np.column_stack([nx * 0.14, ny * 0.14, p[:, 2]]), np.column_stack([nx, ny, np.zeros_like(nx)]), r - 0.14

        # 1. Double-walled garment: inner lining (flipped normals!) penetrating body by 8 mm + outer shell 6 mm outside
        in_v, in_e, in_t = _make_cylinder(0.132, 0.90, 1.30, n_seg=20, n_rings=8, flip=True)
        out_v, out_e, out_t = _make_cylinder(0.138, 0.90, 1.30, n_seg=20, n_rings=8, flip=False)
        n_in = len(in_v)
        dw_v = np.vstack([in_v, out_v])
        dw_e = np.vstack([in_e, out_e + n_in])
        dw_t = np.vstack([in_t, out_t + n_in])

        solved_dw, rec_dw = solve_cloth_refit(dw_v, dw_e, dw_t, _cyl_bq, clearance_mm=3.0, sim_steps=12)
        self.assertGreater(rec_dw["lining_verts_detected"], n_in // 2)
        self.assertEqual(rec_dw["post_clipped_verts"], 0)
        r_in = np.hypot(solved_dw[:n_in, 0], solved_dw[:n_in, 1])
        r_out = np.hypot(solved_dw[n_in:, 0], solved_dw[n_in:, 1])
        # Lining pushed OUTWARD (r_in >= 0.142) and outer shell preserved thickness outside lining!
        self.assertGreater(float(np.min(r_in)), 0.142)
        self.assertGreater(float(np.median(r_out - r_in)), 0.005)

        # 2. Pinned collar starting 6 mm INSIDE body must not be tugged back inside by pin_targets!
        sv, se, st = _make_cylinder(0.134, 0.90, 1.30, n_seg=20, n_rings=8)
        pins = np.where(sv[:, 2] >= 1.24, 1.0, 0.0)
        solved_p, rec_p = solve_cloth_refit(sv, se, st, _cyl_bq, pin_weights=pins, clearance_mm=3.0, sim_steps=16)
        self.assertEqual(rec_p["post_clipped_verts"], 0)

        # 3. SNUG fit (ease_mm=0.0) on TORSO_TOP must NOT flare the bottom hem by 10 mm!
        tv, te, tt = _make_cylinder(0.143, 0.90, 1.30, n_seg=20, n_rings=8)
        solved_snug, _ = solve_cloth_refit(
            tv, te, tt, _cyl_bq, clearance_mm=2.0, ease_mm=0.0, sim_steps=12, garment_region="TORSO_TOP",
        )
        hem_m = solved_snug[:, 2] <= 0.95
        hem_sd = np.hypot(solved_snug[hem_m, 0], solved_snug[hem_m, 1]) - 0.14
        self.assertLess(float(np.median(hem_sd)), 0.0045)

    def test_progression_hat_curves_and_unicode_slug_collision(self):
        from angelo_agent.cloth_refit_correctives import compute_progression_hat_points, eval_hat_curve
        from angelo_agent.cloth_refit_spec import sanitize_slug

        angles = [
            ("stride_step", math.radians(44.0)),
            ("crouch_bend", math.radians(52.0)),
            ("seated_chair", math.radians(86.0)),
            ("deep_squat", math.radians(104.0)),
        ]
        hats = compute_progression_hat_points(angles)
        # Exact 1.0 on target pose and 0.0 on all other poses in progression (ZERO stacking!)
        for k_tgt, rad_tgt in angles:
            for k_other, pts in hats.items():
                val = eval_hat_curve(pts, rad_tgt)
                self.assertAlmostEqual(val, 1.0 if k_other == k_tgt else 0.0, places=5)
        # Partition of unity everywhere between first and last pose!
        for deg in (48.0, 65.0, 79.0, 95.0, 115.0):
            s = sum(eval_hat_curve(pts, math.radians(deg)) for pts in hats.values())
            self.assertAlmostEqual(s, 1.0, places=5)

        # Unicode/CJK slugs never collide; ASCII slugs stay clean & unchanged
        self.assertNotEqual(sanitize_slug("シャツ"), sanitize_slug("コート"))
        self.assertEqual(sanitize_slug("HeroAvatar"), "HeroAvatar")
        self.assertEqual(sanitize_slug("Shirt.001"), "Shirt_001")

    def test_bare_python_no_numpy_imports_all_cloth_modules(self):
        mods = [
            "angelo_agent.cloth_refit_spec",
            "angelo_agent.cloth_refit_pose_spec",
            "angelo_agent.cloth_fabric_library",
            "angelo_agent.cloth_refit_orient",
            "angelo_agent.cloth_refit_frame",
            "angelo_agent.cloth_refit_rigid",
            "angelo_agent.cloth_refit_align",
            "angelo_agent.cloth_refit_query",
            "angelo_agent.cloth_fit_metrics",
            "angelo_agent.cloth_refit_sim",
            "angelo_agent.cloth_contact_hash",
            "angelo_agent.cloth_multilayer_sim",
            "angelo_agent.cloth_geodesic_seeds",
            "angelo_agent.cloth_geodesic_weights",
            "angelo_agent.cloth_refit_weight_smooth",
            "angelo_agent.cloth_refit_weight_math",
            "angelo_agent.cloth_refit_state",
            "angelo_agent.cloth_refit_rollback",
            "angelo_agent.cloth_refit_transaction",
            "angelo_agent.cloth_refit_correctives",
            "angelo_agent.cloth_st_knn",
            "angelo_agent.cloth_aniso_cage",
            "angelo_agent.cloth_clipping_skin",
            "angelo_agent.deformable_bvh_bridge",
            "angelo_agent.deformable_multilayer_bridge",
            "angelo_agent.deformable_native_bridge",
        ]
        code = (
            "import sys; sys.modules['numpy'] = None; "
            f"sys.path.insert(0, {str(ADDONS)!r}); "
            + "".join(f"import {m}; " for m in mods)
            + "print('NO_NUMPY_ALL_OK')"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_ALL_OK", proc.stdout)

    def test_stiff_wool_jacobi_xpbd_never_blows_up(self):
        import numpy as np
        from angelo_agent.cloth_multilayer_sim import ClothLayerInput, solve_multilayer_cloth

        def _cyl_q(r_body):
            def _q(pts):
                p = np.asarray(pts, dtype=np.float64)
                rad = np.hypot(p[:, 0], p[:, 1])
                nx = np.where(rad > 1e-8, p[:, 0] / np.maximum(rad, 1e-8), 1.0)
                ny = np.where(rad > 1e-8, p[:, 1] / np.maximum(rad, 1e-8), 0.0)
                nrm = np.column_stack([nx, ny, np.zeros_like(nx)])
                near = np.column_stack([nx * r_body, ny * r_body, p[:, 2]])
                return near, nrm, rad - r_body
            return _q

        v, e, t = _make_cylinder(0.145, 0.85, 1.35, n_seg=20, n_rings=12)
        lyr = ClothLayerInput(name="StiffWool", verts=v, edges=e, tris=t, layer_order=2, fabric_preset="WOOL_GABARDINE")
        solved, rec = solve_multilayer_cloth([lyr], _cyl_q(0.15), substeps=24, self_collision=True)
        self.assertTrue(np.all(np.isfinite(solved[0])))
        self.assertLess(float(np.max(np.abs(solved[0]))), 5.0)
        self.assertEqual(rec["post_body_clipped_verts"], 0)

    def test_infer_bone_roles_excludes_cor_helper_and_sided_hips(self):
        from angelo_agent.cloth_refit_frame import infer_bone_roles

        bones = [
            {"name": "pelvis", "head": (0.0, 0.0, 0.90), "tail": (0.0, 0.0, 1.00), "parent": None, "deform": True},
            {"name": "COR_hip.L", "head": (0.02, 0.0, 0.89), "tail": (0.02, 0.0, 0.95), "parent": "pelvis", "deform": True},
            {"name": "thigh.L", "head": (0.09, 0.0, 0.88), "tail": (0.09, 0.0, 0.45), "parent": "pelvis", "deform": True},
            {"name": "thigh.R", "head": (-0.09, 0.0, 0.88), "tail": (-0.09, 0.0, 0.45), "parent": "pelvis", "deform": True},
            {"name": "spine", "head": (0.0, 0.0, 1.00), "tail": (0.0, 0.0, 1.18), "parent": "pelvis", "deform": True},
            {"name": "chest", "head": (0.0, 0.0, 1.18), "tail": (0.0, 0.0, 1.38), "parent": "spine", "deform": True},
            {"name": "neck", "head": (0.0, 0.0, 1.38), "tail": (0.0, 0.0, 1.50), "parent": "chest", "deform": True},
            {"name": "head", "head": (0.0, 0.0, 1.50), "tail": (0.0, 0.0, 1.72), "parent": "neck", "deform": True},
        ]
        roles = infer_bone_roles(bones, 0.0, 1.72, 0.0, 0.0)
        self.assertEqual(roles["hips"], "pelvis")
        self.assertEqual(roles["spine"], "spine")
        self.assertEqual(roles["thigh_l"], "thigh.L")
        self.assertEqual(roles["thigh_r"], "thigh.R")

    def test_anisotropic_warp_weft_grain_and_proxy_cage(self):
        import numpy as np
        from angelo_agent.cloth_aniso_cage import (
            build_proxy_cage, compute_anisotropic_edge_alphas,
            get_fabric_grain_ratios, reconstruct_from_proxy_cage,
        )
        from angelo_agent.cloth_refit_sim import solve_cloth_refit

        def _cyl_q(r_body):
            def _q(pts):
                p = np.asarray(pts, dtype=np.float64)
                rad = np.hypot(p[:, 0], p[:, 1])
                nx = np.where(rad > 1e-8, p[:, 0] / np.maximum(rad, 1e-8), 1.0)
                ny = np.where(rad > 1e-8, p[:, 1] / np.maximum(rad, 1e-8), 0.0)
                return np.column_stack([nx * r_body, ny * r_body, p[:, 2]]), np.column_stack([nx, ny, np.zeros_like(nx)]), rad - r_body
            return _q

        # Exact warp (V), weft (U), and 45-degree bias stiffness calibration check
        verts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 1.0]], dtype=np.float64)
        uvs = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0], [1.0, 1.0]], dtype=np.float64)
        edges = np.array([[0, 2], [0, 1], [0, 3]], dtype=np.int32)  # warp, weft, 45-deg bias
        alphas = compute_anisotropic_edge_alphas(verts, edges, 1.0, fabric_preset="SILK_CHARMEUSE", uv_coords=uvs)
        wk, fk, bk = get_fabric_grain_ratios("SILK_CHARMEUSE")
        self.assertAlmostEqual(float(alphas[0]), 1.0 / wk, places=5)
        self.assertAlmostEqual(float(alphas[1]), 1.0 / fk, places=5)
        self.assertAlmostEqual(float(alphas[2]), 1.0 / bk, places=5)
        # Silk bias must be much more compliant (larger alpha) than silk warp!
        self.assertGreater(float(alphas[2]), float(alphas[0]) * 4.0)

        # Proxy-cage solve on dense cylinder mesh with rigid translation fidelity + 0-clip refit
        v, e, t = _make_cylinder(0.145, 0.80, 1.35, n_seg=32, n_rings=20)
        cage = build_proxy_cage(v, e, t, target_verts=120)
        self.assertLess(cage.proxy_vert_count, len(v))
        shifted = reconstruct_from_proxy_cage(cage, cage.proxy_verts + np.array([0.05, -0.02, 0.03]), orig_verts=v)
        self.assertLess(float(np.max(np.abs(shifted - (v + np.array([0.05, -0.02, 0.03]))))), 1e-6)

        solved, rec = solve_cloth_refit(
            v, e, t, _cyl_q(0.16), clearance_mm=3.0, sim_steps=12,
            drape_mode="PATTERN_PRESERVING", fabric_preset="DENIM_TWILL", pattern_verts=v,
            proxy_cage_threshold=200,
        )
        self.assertTrue(rec.get("proxy_cage_used"))
        self.assertEqual(rec["post_clipped_verts"], 0)
        self.assertIn("warp_strain_mean", rec)

    def test_dq_inverse_skinning_and_modifier_stack_scatter(self):
        import numpy as np
        from angelo_agent.cloth_clipping_skin import (
            build_topo_stack_base_binding, decompose_bone_rot_scale,
            invert_dq_skinning_jacobians, invert_push_via_one_ring_jacobian,
            scatter_eval_push_to_base,
        )

        # Two bones rotated +60 deg and -60 deg around Z (120-deg candy-wrapper twist):
        # At 50/50 weight, exact DQ blend has 0-deg rotation with det(R) == +1.0 (unlike LBS which shrinks to cos(60)=0.5!).
        a = math.radians(60.0)
        R1 = np.array([[math.cos(a), -math.sin(a), 0.0], [math.sin(a), math.cos(a), 0.0], [0.0, 0.0, 1.0]])
        R2 = np.array([[math.cos(-a), -math.sin(-a), 0.0], [math.sin(-a), math.cos(-a), 0.0], [0.0, 0.0, 1.0]])
        bone_dq = {0: decompose_bone_rot_scale(R1), 1: decompose_bone_rot_scale(R2)}
        j_inv = invert_dq_skinning_jacobians(
            np.array([0], dtype=np.int32),
            lambda _vi: [(0, 0.5), (1, 0.5)],
            bone_dq,
        )
        self.assertAlmostEqual(float(np.linalg.det(j_inv[0])), 1.0, places=5)
        self.assertLess(float(np.max(np.abs(j_inv[0] - np.eye(3)))), 1e-5)

        # 1-ring empirical deformation-gradient inverse on a 90-deg Z-rotated grid sheet
        v_r, e_r, _t_r = _make_cylinder(0.20, 0.0, 0.4, n_seg=8, n_rings=4)
        R90 = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
        v_e = v_r @ R90.T
        pw = np.zeros_like(v_r)
        pw[10] = np.array([0.0, 0.01, 0.0])  # +Y in rotated world => +X in rest local
        rl = invert_push_via_one_ring_jacobian(v_r, v_e, e_r, pw, np.eye(3))
        self.assertAlmostEqual(float(rl[10, 0]), 0.01, places=4)
        self.assertLess(abs(float(rl[10, 1])), 1e-4)

        # Mirror-axis modifier stack scatter reflects X pushes back onto base side
        base_v = np.array([[0.2, 0.0, 0.0], [0.3, 0.0, 0.0], [0.25, 0.1, 0.0]], dtype=np.float64)
        base_t = np.array([[0, 1, 2]], dtype=np.int32)
        eval_v = np.vstack([base_v, np.column_stack([-base_v[:, 0], base_v[:, 1:]])])
        bind = build_topo_stack_base_binding(base_v, base_t, eval_v, mirror_axes=(True, False, False))
        pe = np.zeros_like(eval_v)
        pe[3] = np.array([-0.02, 0.0, 0.0])  # Push mirrored vert outward (-X) -> base vert pushes outward (+X)!
        pb = scatter_eval_push_to_base(bind, pe)
        self.assertGreater(float(pb[0, 0]), 0.015)

    def test_visual_qa_regressions_shoulder_taper_profile_align_and_sliver_skip(self):
        import numpy as np
        from angelo_agent.cloth_refit_align import align_garment_profile_free, infer_body_frame
        from angelo_agent.cloth_refit_rigid import bind_rigid_islands
        from angelo_agent.garment_patterns_2d import draft_parametric_garment

        # 1. Shoulder seam taper closes front-to-back shoulder pairs well within weld gate (< 5.5 cm, never 18.4 cm!)
        bv, bones = _make_humanoid_verts_and_bones(yaw_deg=0.0, arm_angle_deg=45.0)
        frame = infer_body_frame(bv, bones)
        pat = draft_parametric_garment(frame, "TAILORED_BLAZER", open_front=True, quad_density_cm=2.2)
        z_hi = float(pat.verts_3d[:, 2].max())
        sh_dists = [
            float(np.linalg.norm(pat.verts_3d[int(a)] - pat.verts_3d[int(b)]))
            for a, b in pat.seam_pairs
            if pat.verts_3d[int(a), 2] > z_hi - 0.025 and pat.verts_3d[int(b), 2] > z_hi - 0.025
        ]
        self.assertGreater(len(sh_dists), 0)
        self.assertLess(max(sh_dists), 0.055, f"Shoulder seam gap too wide: {max(sh_dists):.4f} m")

        # 2. Per-slice profile alignment onto own body (source_frame=None) preserves slim sleeves (no kimono bloat!)
        edges = []
        tris = []
        for q in pat.quads:
            q0, q1, q2, q3 = int(q[0]), int(q[1]), int(q[2]), int(q[3])
            edges.extend(((q0, q1), (q1, q2), (q2, q3), (q3, q0)))
            tris.extend(((q0, q1, q2), (q0, q2, q3)))
        e_arr = np.asarray(edges, dtype=np.int32)
        t_arr = np.asarray(tris, dtype=np.int32)
        raw_x_span = float(pat.verts_3d[:, 0].max() - pat.verts_3d[:, 0].min())
        aln, _info, _, _, _ = align_garment_profile_free(pat.verts_3d, e_arr, t_arr, frame, align_mode="AUTO")
        aln_x_span = float(aln[:, 0].max() - aln[:, 0].min())
        self.assertLess(aln_x_span / max(raw_x_span, 1e-4), 1.15, f"Sleeve span bloated: {aln_x_span:.3f} vs {raw_x_span:.3f}")

        # 3. bind_rigid_islands skips 2 mm rolled-hem sliver triangles in favor of full-size cloth quads
        grid_v, _ge, grid_t = _make_cylinder(0.16, 0.80, 1.20, n_seg=12, n_rings=4)
        n_main = len(grid_v)
        # Add 2 tiny rolled-hem sliver triangles right at (0.0, -0.16, 1.00) + a rigid button right outside them
        sliv_v = np.array([
            [0.0, -0.162, 1.000], [0.002, -0.162, 1.000], [0.001, -0.161, 1.002],
        ], dtype=np.float64)
        btn_v = np.array([
            [0.0, -0.166, 1.000], [0.006, -0.166, 1.000], [0.003, -0.166, 1.006], [0.003, -0.168, 1.003],
        ], dtype=np.float64)
        all_v = np.vstack([grid_v, sliv_v, btn_v])
        sliv_tri = np.array([[n_main, n_main + 1, n_main + 2]], dtype=np.int32)
        all_t = np.vstack([grid_t, sliv_tri])
        cmask = np.ones(len(all_v), dtype=bool)
        btn_idx = list(range(n_main + 3, n_main + 7))
        cmask[btn_idx] = False
        bindings = bind_rigid_islands(all_v, all_t, cmask, [btn_idx])
        self.assertEqual(len(bindings), 1)
        bound_tri = bindings[0][1]
        self.assertTrue(all(int(vi) < n_main for vi in bound_tri), f"Button bound to sliver tri {bound_tri}")


if __name__ == "__main__":
    unittest.main()
