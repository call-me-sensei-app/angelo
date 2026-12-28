# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side regression tests for Angelo 4.0.0 clothing/tailoring fixes (Issues 12a-12h)."""

import importlib.util
import math
import sys
import types
import unittest
from pathlib import Path

import numpy as np

ADDON_ROOT = Path(__file__).resolve().parents[3] / "scripts" / "addons_core" / "angelo_agent"


def _ensure_pkg():
    if "angelo_agent" not in sys.modules:
        pkg = types.ModuleType("angelo_agent")
        pkg.__path__ = [str(ADDON_ROOT)]
        sys.modules["angelo_agent"] = pkg


def _load(name):
    _ensure_pkg()
    full = f"angelo_agent.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, ADDON_ROOT / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_body_frame(height=1.72, sh_hx=0.195, rx_scale=1.0, ry_scale=1.0):
    """Build a synthetic BodyFrame with realistic elliptical torso & 3-point arm polyline."""
    z0 = 0.0
    z_sh = z0 + 0.815 * height
    z_nk = z0 + 0.855 * height
    z_wa = z0 + 0.59 * height
    z_hp = z0 + 0.51 * height
    z_cr = z0 + 0.465 * height
    upper_l = 0.175 * height
    fore_l = 0.165 * height
    ang = 0.68
    arm_paths = {}
    arm_radii = {}
    for side, sgn in (("l", 1.0), ("r", -1.0)):
        sh = np.array([sgn * sh_hx, 0.0, z_sh], dtype=np.float64)
        el = sh + np.array([sgn * math.cos(ang) * upper_l, 0.008, -math.sin(ang) * upper_l], dtype=np.float64)
        wr = el + np.array([sgn * math.cos(ang + 0.12) * fore_l, -0.025, -math.sin(ang + 0.12) * fore_l], dtype=np.float64)
        arm_paths[side] = np.vstack([sh, el, wr])
        arm_radii[side] = np.array([0.056, 0.046, 0.034], dtype=np.float64) * (height / 1.72) * rx_scale

    def sample_slice(z_vals):
        zv = np.asarray(z_vals, dtype=np.float64).reshape(-1)
        t = np.clip((zv - z0) / max(height, 0.5), 0.0, 1.0)
        rx = np.where(t > 0.82, 0.062, np.where(t > 0.66, sh_hx * 0.96, np.where(t > 0.54, sh_hx * 0.78, sh_hx * 0.92))) * rx_scale
        ry = np.where(t > 0.82, 0.060, np.where(t > 0.66, sh_hx * 0.68, np.where(t > 0.54, sh_hx * 0.58, sh_hx * 0.66))) * ry_scale
        return np.zeros_like(zv), np.zeros_like(zv), rx, ry

    return types.SimpleNamespace(
        height=height, center_x=0.0, center_y=0.0, z_min=z0, z_max=height,
        z_crotch=z_cr, z_hip=z_hp, z_waist=z_wa, z_shoulder=z_sh, z_neck=z_nk,
        shoulder_half_x=sh_hx * rx_scale, arm_angle_l=ang, arm_angle_r=ang,
        arm_y_l=0.0, arm_y_r=0.0, arm_paths=arm_paths, arm_radii=arm_radii,
        orient=None, sample_slice=sample_slice,
    )


def _make_two_strip_mesh(gap_m=0.05):
    """Build two 4x5 cloth panels separated horizontally by ``gap_m`` with seam pairs along inner edge."""
    nx, ny = 4, 5
    verts, tris, edges = [], [], []
    for side, x0 in ((0, -0.12 - 0.5 * gap_m), (1, 0.5 * gap_m)):
        base = len(verts)
        for j in range(ny):
            for i in range(nx):
                verts.append([x0 + (i / (nx - 1)) * 0.12, 0.0, 0.8 + (j / (ny - 1)) * 0.16])
        for j in range(ny - 1):
            for i in range(nx - 1):
                a, b, c, d = base + j * nx + i, base + j * nx + i + 1, base + (j + 1) * nx + i + 1, base + (j + 1) * nx + i
                tris.extend(((a, b, c), (a, c, d)))
                edges.extend(((a, b), (b, c), (c, a), (c, d), (d, a)))
    e_arr = np.unique(np.sort(np.asarray(edges, dtype=np.int32), axis=1), axis=0)
    seams = np.array([[j * nx + (nx - 1), nx * ny + j * nx] for j in range(ny)], dtype=np.int32)
    return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.int32), e_arr, seams


class ClothV400TailoringTests(unittest.TestCase):
    """Covers Issues 12a-12h end-to-end on the host without requiring Blender."""

    def test_12a_seam_audit_and_closure_over_body_dat(self):
        qa = _load("garment_quality_audit")
        dsc = _load("deformable_solver_core")
        il = _load("garment_interlining")

        verts, tris, edges, seams = _make_two_strip_mesh(gap_m=0.06)
        sids = ["center_seam"] * len(seams)
        pre = qa.audit_seam_closure(verts, seams, seam_ids=sids, max_allowed_mm=8.0)
        self.assertFalse(pre["all_closed"])
        self.assertEqual(pre["unclosed_seams"][0]["id"], "center_seam")
        self.assertAlmostEqual(pre["max_seam_gap_mm"], 60.0, delta=0.5)

        # Verify panels slide smoothly tangentially over a flat body plane (no Zeno body-DAT freeze!).
        def body_plane(pts):
            p = np.asarray(pts, dtype=np.float64)
            near = p.copy()
            near[:, 1] = -0.004
            nrm = np.tile(np.array([0.0, 1.0, 0.0]), (len(p), 1))
            sd = p[:, 1] - near[:, 1]
            return near, nrm, sd

        sess = dsc.DeformableSimSession(
            verts, tris, edges, role="CLOTH", loose_stitch_edges=seams,
            fabric_preset="WOOL_GABARDINE", gravity_z=0.0,
            self_collision=True, enable_dat=True, body_thickness_mm=4.0,
            stitch_stiffness=2500.0, compute_backend="NUMPY", optimizer_mode="ANALYTICAL",
        )
        try:
            res = il.step_session_until_settled(
                sess, max_frames=18, dt=1.0 / 24.0, substeps=4, iterations=6,
                body_query=body_plane, stitch_tol_mm=4.0, min_gravity_frames=2,
            )
            post = qa.audit_seam_closure(sess.pos, seams, seam_ids=sids, max_allowed_mm=8.0)
            self.assertTrue(post["all_closed"], f"Expected closed seam, got {post} (res={res})")
            self.assertLess(post["max_seam_gap_mm"], 4.0)
        finally:
            sess.close()

    def test_12b_settle_until_rest_converges(self):
        dsc = _load("deformable_solver_core")
        il = _load("garment_interlining")

        nx, ny = 6, 6
        verts = np.array([[i * 0.05, 0.0, 1.0 + j * 0.05] for j in range(ny) for i in range(nx)], dtype=np.float64)
        tris, edges = [], []
        for j in range(ny - 1):
            for i in range(nx - 1):
                a, b, c, d = j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i
                tris.extend(((a, b, c), (a, c, d)))
                edges.extend(((a, b), (b, c), (c, a), (c, d), (d, a)))
        tris = np.asarray(tris, dtype=np.int32)
        edges = np.unique(np.sort(np.asarray(edges, dtype=np.int32), axis=1), axis=0)
        top_pins = list(range((ny - 1) * nx, ny * nx))

        sess = dsc.DeformableSimSession(
            verts, tris, edges, role="CLOTH", fabric_preset="WOOL_GABARDINE",
            pin_indices=top_pins, air_damping=0.25, self_collision=True, self_friction=0.35,
            enable_dat=True, strain_limit=1.06, compute_backend="NUMPY", optimizer_mode="ANALYTICAL",
        )
        try:
            sr = il.step_session_until_settled(
                sess, max_frames=45, dt=1.0 / 24.0, substeps=4, iterations=6,
                settle_tol_mm=0.6, consec_frames=3, min_gravity_frames=6,
                settle_damping=0.55, vel_sleep_eps=0.012,
            )
            self.assertTrue(sr["settled"], f"Cloth failed to settle: {sr}")
            self.assertLessEqual(sr["max_frame_disp_mm"], 0.6)
        finally:
            sess.close()

    def test_12c_soft_anchors_and_fold_hinge_weights(self):
        dsc = _load("deformable_solver_core")
        il = _load("garment_interlining")

        nx, ny = 5, 5
        verts = np.array([[i * 0.05, 0.0, 1.0 + j * 0.05] for j in range(ny) for i in range(nx)], dtype=np.float64)
        tris, edges = [], []
        for j in range(ny - 1):
            for i in range(nx - 1):
                a, b, c, d = j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i
                tris.extend(((a, b, c), (a, c, d)))
                edges.extend(((a, b), (b, c), (c, a), (c, d), (d, a)))
        tris = np.asarray(tris, dtype=np.int32)
        edges = np.unique(np.sort(np.asarray(edges, dtype=np.int32), axis=1), axis=0)
        top_row = list(range((ny - 1) * nx, ny * nx))
        bot_row = list(range(nx))

        # Soft-anchored top row holds height far better than unanchored free-fall while bot row drapes.
        aw = np.zeros(len(verts), dtype=np.float64)
        aw[top_row] = 0.65
        s_anc = dsc.DeformableSimSession(
            verts, tris, edges, role="CLOTH", fabric_preset="WOOL_GABARDINE",
            anchor_weights=aw, anchor_targets=verts.copy(), attach_stiffness=800.0,
            self_collision=False, enable_dat=False, compute_backend="NUMPY", optimizer_mode="ANALYTICAL",
        )
        s_free = dsc.DeformableSimSession(
            verts, tris, edges, role="CLOTH", fabric_preset="WOOL_GABARDINE",
            self_collision=False, enable_dat=False, compute_backend="NUMPY", optimizer_mode="ANALYTICAL",
        )
        try:
            for _ in range(8):
                s_anc.step_frame(dt=1.0 / 24.0, substeps=4, iterations=6, has_floor=False)
                s_free.step_frame(dt=1.0 / 24.0, substeps=4, iterations=6, has_floor=False)
            drop_anc = float(verts[top_row, 2].mean() - s_anc.pos[top_row, 2].mean())
            drop_free = float(verts[top_row, 2].mean() - s_free.pos[top_row, 2].mean())
            self.assertLess(drop_anc, 0.025, f"Anchored shoulder slumped too far: {drop_anc:.4f} m")
            self.assertGreater(drop_free, drop_anc * 5.0)
            self.assertGreater(float(verts[bot_row, 2].mean() - s_anc.pos[bot_row, 2].mean()), 0.0)
        finally:
            s_anc.close()
            s_free.close()

        # Verify fold hinge weight boost & interlining profiles
        hinges = np.array([[0, 6, 1, 5], [2, 8, 3, 7]], dtype=np.int32)
        base_w = np.array([1.0, 1.0], dtype=np.float32)
        boosted = il.apply_fold_hinge_weights(hinges, base_w, {(1, 5): 16.0})
        self.assertAlmostEqual(float(boosted[0]), 16.0, places=4)
        self.assertAlmostEqual(float(boosted[1]), 1.0, places=4)
        self.assertGreater(il.INTERLINING_PROFILES["HEAVY_CANVAS_COLLAR"]["bend_mult"], 10.0)
        self.assertGreater(il.INTERLINING_PROFILES["SHOULDER_PAD"]["anchor_weight"], 0.3)

    def test_12d_tailored_blocks_and_pattern_graph_jacket(self):
        spec = _load("garment_studio_spec")
        p2d = _load("garment_patterns_2d")
        tmpl = _load("garment_pattern_templates")

        self.assertFalse(spec.get_block_spec("COLLARED_SHIRT").is_open_front)
        self.assertTrue(spec.get_block_spec("COLLARED_SHIRT").has_collar)
        self.assertTrue(spec.get_block_spec("TAILORED_BLAZER").has_collar)

        frame = _make_body_frame(1.80)
        shirt = p2d.draft_parametric_garment(frame, "COLLARED_SHIRT", quad_density_cm=2.4)
        self.assertIn("Front_Panel", shirt.panel_names)
        self.assertIn("Collar_Panel", shirt.panel_names)
        self.assertNotIn("Front_Left_Panel", shirt.panel_names)
        self.assertIsNotNone(shirt.fold_edge_angles)
        self.assertIsNotNone(shirt.stiff_scale)

        blazer = p2d.draft_parametric_garment(frame, "TAILORED_BLAZER", quad_density_cm=2.4)
        for req in ("Front_Left_Panel", "Front_Right_Panel", "Lapel_Left", "Lapel_Right", "Collar_Panel", "Sleeve_Left", "Sleeve_Right"):
            self.assertIn(req, blazer.panel_names)
        self.assertIsNotNone(blazer.button_pairs)
        self.assertGreaterEqual(len(blazer.button_pairs), 2)
        self.assertIsNotNone(blazer.fold_edge_angles)
        self.assertGreater(len(blazer.fold_edge_angles), 10)
        self.assertIsNotNone(blazer.bend_scale)
        self.assertGreater(float(np.max(blazer.bend_scale)), 4.0)

        jg = tmpl.build_template_graph("TAILORED_JACKET", body_frame=frame)
        self.assertEqual(len(jg["panels"]), 6)
        p_by_id = {p["id"]: p for p in jg["panels"]}
        self.assertEqual(p_by_id["Collar"]["placement"], "COLLAR")
        self.assertEqual(p_by_id["Collar"]["interlining"], "HEAVY_CANVAS_COLLAR")
        self.assertEqual(p_by_id["Front_L"]["interlining"], "TAILORED_CANVAS")
        seam_kinds = {s["id"]: s.get("seam_kind", "STITCH") for s in jg["seams"]}
        self.assertEqual(seam_kinds["lapel_fold_l"], "FOLD")
        self.assertEqual(seam_kinds["lapel_fold_r"], "FOLD")
        self.assertEqual(seam_kinds["collar_crease"], "FOLD")
        self.assertEqual(seam_kinds["front_buttons"], "BUTTONS")
        self.assertTrue(tmpl.validate_pattern_graph_structure(jg, strict_winding=True)["valid"])

    def test_12e_all_four_templates_grade_to_body_frame(self):
        tmpl = _load("garment_pattern_templates")
        petite = _make_body_frame(height=1.54, sh_hx=0.165, rx_scale=0.88, ry_scale=0.88)
        tall = _make_body_frame(height=1.88, sh_hx=0.220, rx_scale=1.10, ry_scale=1.08)

        expected_counts = {"PULLOVER_HOODIE": 11, "TAILORED_JACKET": 6, "PLEATED_DRESS": 4, "CARGO_PANTS": 6}
        for name, cnt in expected_counts.items():
            g_s = tmpl.build_template_graph(name, body_frame=petite)
            g_l = tmpl.build_template_graph(name, body_frame=tall)
            self.assertEqual(len(g_s["panels"]), cnt)
            self.assertEqual(len(g_l["panels"]), cnt)
            self.assertTrue(tmpl.validate_pattern_graph_structure(g_s, strict_winding=True)["valid"], name)
            self.assertTrue(tmpl.validate_pattern_graph_structure(g_l, strict_winding=True)["valid"], name)
            # Total 2D bounding span of primary panels must grow significantly for the larger body.
            area_s = sum(
                (max(p[0] for p in pn["outline_mm"]) - min(p[0] for p in pn["outline_mm"]))
                * (max(p[1] for p in pn["outline_mm"]) - min(p[1] for p in pn["outline_mm"]))
                for pn in g_s["panels"]
            )
            area_l = sum(
                (max(p[0] for p in pn["outline_mm"]) - min(p[0] for p in pn["outline_mm"]))
                * (max(p[1] for p in pn["outline_mm"]) - min(p[1] for p in pn["outline_mm"]))
                for pn in g_l["panels"]
            )
            self.assertGreater(area_l, area_s * 1.25, f"{name} did not grade to body: small={area_s:.0f}, large={area_l:.0f}")

    def test_12f_long_sleeves_placed_at_full_arm_length(self):
        pl = _load("garment_pattern_placement")
        frame = _make_body_frame(height=1.84, sh_hx=0.20)
        # 620 mm long sleeve (would have been squashed to 0.22*1.84 = 405 mm previously!)
        us = np.linspace(-0.18, 0.18, 9)
        vs = np.linspace(0.0, 0.62, 13)
        uu, vv = np.meshgrid(us, vs)
        pts_2d = np.column_stack([uu.ravel(), vv.ravel()])
        placed = pl.place_panel_3d(pts_2d, {"placement": "ARM_L", "layer_order": 3}, frame)
        top_c = placed[vv.ravel() > 0.60].mean(axis=0)
        bot_c = placed[vv.ravel() < 0.02].mean(axis=0)
        span_mm = float(np.linalg.norm(bot_c - top_c) * 1000.0)
        self.assertGreater(span_mm, 550.0, f"Long sleeve was squashed: span_mm={span_mm:.1f}")
        wrist = frame.arm_paths["l"][-1]
        self.assertLess(float(np.linalg.norm(bot_c - wrist) * 1000.0), 80.0, "Sleeve cuff missed wrist")

        # Cuff panel spawns near wrist end, not elbow!
        cuff_2d = np.column_stack([np.linspace(-0.12, 0.12, 5).repeat(3), np.tile(np.linspace(0.0, 0.07, 3), 5)])
        cuff_3d = pl.place_panel_3d(cuff_2d, {"placement": "CUFF_L", "layer_order": 3}, frame)
        self.assertLess(float(np.linalg.norm(cuff_3d.mean(axis=0) - wrist) * 1000.0), 90.0)

    def test_12g_damage_audit_spikes_uv_stretch_and_relax(self):
        qa = _load("garment_quality_audit")

        nx, ny = 6, 6
        verts = np.array([[i * 0.02, 0.0, j * 0.02] for j in range(ny) for i in range(nx)], dtype=np.float64)
        uvs = np.array([[i * 0.02, j * 0.02] for j in range(ny) for i in range(nx)], dtype=np.float64)
        tris, edges = [], []
        for j in range(ny - 1):
            for i in range(nx - 1):
                a, b, c, d = j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i
                tris.extend(((a, b, c), (a, c, d)))
                edges.extend(((a, b), (b, c), (c, a), (c, d), (d, a)))
        tris = np.asarray(tris, dtype=np.int32)
        edges = np.unique(np.sort(np.asarray(edges, dtype=np.int32), axis=1), axis=0)
        rest_l = np.linalg.norm(verts[edges[:, 1]] - verts[edges[:, 0]], axis=1)

        clean = qa.audit_mesh_damage(verts, tris, edges, rest_lens=rest_l, uv_tris_m=uvs[tris])
        self.assertTrue(clean["ok"], clean)

        # Inject a 90 mm popped vertex spike at interior vertex (2, 2) -> idx 14.
        spiked = verts.copy()
        spiked[14, 1] += 0.090
        bad = qa.audit_mesh_damage(spiked, tris, edges, rest_lens=rest_l, uv_tris_m=uvs[tris])
        self.assertFalse(bad["ok"])
        codes = {it["code"] for it in bad["issues"]}
        self.assertIn("SPIKE_DETECTED", codes)
        self.assertIn("EXCESSIVE_STRETCH", codes)
        self.assertIn(14, bad["spikes"]["spike_verts"])

        relaxed, n_fix = qa.relax_post_pushout_spikes(spiked, edges, rest_l, max_edge_ratio=2.2, iters=4)
        self.assertGreater(n_fix, 0)
        self.assertLess(abs(float(relaxed[14, 1])), 0.025)

    def test_12h_fine_quad_density_below_1_2cm(self):
        p2d = _load("garment_patterns_2d")
        frame = _make_body_frame(1.75)
        at_old_min = p2d.draft_parametric_garment(frame, "TAILORED_BLAZER", quad_density_cm=1.2)
        fine = p2d.draft_parametric_garment(frame, "TAILORED_BLAZER", quad_density_cm=0.7)
        self.assertGreater(len(fine.quads), len(at_old_min.quads) * 1.4, (len(at_old_min.quads), len(fine.quads)))


if __name__ == "__main__":
    unittest.main()
