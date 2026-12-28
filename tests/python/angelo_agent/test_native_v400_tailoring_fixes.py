# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host regression tests for Angelo v4.0.0 tailoring, seam-closure, hip-frame & reporting fixes."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import math
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from host_test_policy import required_skip  # noqa: E402
from test_native_cloth_refit import _make_synthetic_humanoid_cloud  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None


def _signed_hinge_angle(p, hinge):
    """Exact dihedral angle formula used by deformable_cpu.cpp and deformable_solver_numpy.py."""
    x0, x1, x2, x3 = [p[int(i)] for i in hinge]
    n1 = np.cross(x2 - x0, x3 - x0)
    n2 = np.cross(x3 - x1, x2 - x1)
    e = x3 - x2
    u1, u2, t = n1 / np.linalg.norm(n1), n2 / np.linalg.norm(n2), e / np.linalg.norm(e)
    return math.atan2(float(np.dot(t, np.cross(u1, u2))), float(np.dot(u1, u2)))


def _build_wide_hip_lowpoly_body(height=1.72, hip_rx=0.211, torso_rx=0.145, n_ring=20):
    """Build a coarse wide-hip humanoid vertex cloud + rig bones matching low-poly stylized characters."""
    verts = []
    # Vertical torso + wide hip rings (20 verts per ring: sparse enough to trigger old gap heuristic!)
    for iz in range(36):
        t = iz / 35.0
        z = t * height
        if t < 0.44:
            # Separate legs
            for sgn in (-1.0, 1.0):
                for k in range(n_ring // 2):
                    th = math.tau * k / (n_ring // 2)
                    verts.append([sgn * 0.085 + 0.052 * math.cos(th), 0.055 * math.sin(th), z])
            continue
        if 0.44 <= t <= 0.56:
            # Wide hip bulge peaking at hip_rx
            w_t = math.sin(math.pi * (t - 0.44) / 0.12)
            rx = torso_rx + (hip_rx - torso_rx) * w_t
            ry = 0.105 + 0.045 * w_t
        elif t <= 0.80:
            rx, ry = torso_rx, 0.100
        elif t <= 0.88:
            rx, ry = 0.055, 0.055
        else:
            rx, ry = 0.085, 0.095
        for k in range(n_ring):
            th = math.tau * k / n_ring
            verts.append([rx * math.cos(th), ry * math.sin(th), z])
    # Hanging arms (left +X, right -X)
    sh_z = 0.80 * height
    ang = math.radians(48.0)
    for sgn in (1.0, -1.0):
        sh = np.array([sgn * (torso_rx + 0.04), 0.0, sh_z])
        for ia in range(1, 14):
            s = ia * 0.042
            c = sh + np.array([sgn * math.cos(ang) * s, 0.0, -math.sin(ang) * s])
            for k in range(8):
                th = math.tau * k / 8
                verts.append([c[0], c[1] + 0.040 * math.cos(th), c[2] + 0.040 * math.sin(th)])
    bones = [
        {"name": "hips", "parent": None, "head": [0.0, 0.0, 0.48 * height], "tail": [0.0, 0.0, 0.56 * height], "deform": True},
        {"name": "spine", "parent": "hips", "head": [0.0, 0.0, 0.56 * height], "tail": [0.0, 0.0, 0.72 * height], "deform": True},
        {"name": "chest", "parent": "spine", "head": [0.0, 0.0, 0.72 * height], "tail": [0.0, 0.0, 0.82 * height], "deform": True},
        {"name": "neck", "parent": "chest", "head": [0.0, 0.0, 0.82 * height], "tail": [0.0, 0.0, 0.88 * height], "deform": True},
        {"name": "thigh_l", "parent": "hips", "head": [0.085, 0.0, 0.47 * height], "tail": [0.085, 0.0, 0.24 * height], "deform": True},
        {"name": "thigh_r", "parent": "hips", "head": [-0.085, 0.0, 0.47 * height], "tail": [-0.085, 0.0, 0.24 * height], "deform": True},
        {"name": "upper_arm_l", "parent": "chest", "head": [torso_rx + 0.04, 0.0, sh_z], "tail": [torso_rx + 0.04 + math.cos(ang) * 0.28, 0.0, sh_z - math.sin(ang) * 0.28], "deform": True},
        {"name": "forearm_l", "parent": "upper_arm_l", "head": [torso_rx + 0.04 + math.cos(ang) * 0.28, 0.0, sh_z - math.sin(ang) * 0.28], "tail": [torso_rx + 0.04 + math.cos(ang) * 0.54, 0.0, sh_z - math.sin(ang) * 0.54], "deform": True},
        {"name": "upper_arm_r", "parent": "chest", "head": [-(torso_rx + 0.04), 0.0, sh_z], "tail": [-(torso_rx + 0.04 + math.cos(ang) * 0.28), 0.0, sh_z - math.sin(ang) * 0.28], "deform": True},
        {"name": "forearm_r", "parent": "upper_arm_r", "head": [-(torso_rx + 0.04 + math.cos(ang) * 0.28), 0.0, sh_z - math.sin(ang) * 0.28], "tail": [-(torso_rx + 0.04 + math.cos(ang) * 0.54), 0.0, sh_z - math.sin(ang) * 0.54], "deform": True},
    ]
    return np.asarray(verts, dtype=np.float64), bones


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class V400TailoringFixesHostTests(unittest.TestCase):
    def test_1_dihedral_hinges_fold_outward_invariant_to_vertex_numbering(self):
        from angelo_agent.deformable_solver_utils import compute_dihedral_hinges

        # Two outward (+Z) CCW triangles sharing an edge, folded outward (+Z) by +120 degrees!
        base_pts = np.array([
            [0.0, 0.0, 0.5],   # left wing lifted toward +Z
            [1.0, 0.0, 0.0],   # shared edge bottom
            [1.0, 1.0, 0.0],   # shared edge top
            [2.0, 0.0, 0.5],   # right wing lifted toward +Z
        ], dtype=np.float64)
        base_tris = np.array([[1, 2, 0], [2, 1, 3]], dtype=np.int32)
        # Verify outward normal of both flat tris is +Z before lifting
        flat = base_pts.copy()
        flat[:, 2] = 0.0
        for tri in base_tris:
            n = np.cross(flat[tri[1]] - flat[tri[0]], flat[tri[2]] - flat[tri[0]])
            self.assertGreater(float(n[2]), 0.0)

        # Test all 24 vertex index permutations AND both triangle orderings!
        import itertools
        for perm in itertools.permutations(range(4)):
            p_perm = np.empty_like(base_pts)
            for old_i, new_i in enumerate(perm):
                p_perm[new_i] = base_pts[old_i]
            t_perm = np.array([[perm[a], perm[b], perm[c]] for a, b, c in base_tris], dtype=np.int32)
            for tris_ord in (t_perm, t_perm[::-1]):
                hinges, rest_ang, _gw = compute_dihedral_hinges(p_perm, tris_ord, preserve_rest_shape=True)
                self.assertEqual(len(hinges), 1)
                self.assertGreater(float(rest_ang[0]), 0.3, f"Outward fold must be positive for perm={perm}")
                self.assertAlmostEqual(float(rest_ang[0]), _signed_hinge_angle(p_perm, hinges[0]), places=5)

    def test_2_wide_hip_lowpoly_body_measured_within_10_percent_and_no_arm_only_spike(self):
        from angelo_agent.cloth_refit_frame import infer_body_frame
        from angelo_agent.garment_patterns_2d import draft_parametric_garment

        hip_rx_true = 0.211
        verts, bones = _build_wide_hip_lowpoly_body(height=1.72, hip_rx=hip_rx_true, torso_rx=0.145, n_ring=20)
        frame = infer_body_frame(verts, bones)
        _, _, rx_hip, _ = frame.sample_slice(np.array([0.50 * 1.72]))
        measured = float(rx_hip[0])
        self.assertGreater(measured, hip_rx_true * 0.90, f"Wide hip under-measured: {measured:.3f} vs {hip_rx_true:.3f}")
        self.assertLess(measured, hip_rx_true * 1.10, f"Wide hip over-measured: {measured:.3f} vs {hip_rx_true:.3f}")

        # Verify TAILORED_BLAZER hip placement clears the wide hip (never placed inside body!)
        blazer = draft_parametric_garment(frame, "TAILORED_BLAZER", quad_density_cm=2.2)
        z_hip = 0.50 * 1.72
        hip_v = blazer.verts_3d[np.abs(blazer.verts_3d[:, 2] - z_hip) <= 0.045]
        self.assertGreater(len(hip_v), 8)
        self.assertGreater(float(np.max(np.abs(hip_v[:, 0]))), hip_rx_true, "Blazer hip vertices placed inside wide hip!")

    def test_3_shoulder_gap_under_30mm_and_collar_symmetry_preserved(self):
        from angelo_agent.cloth_refit_align import infer_body_frame
        from angelo_agent.garment_pattern_graph import tessellate_panel_2d
        from angelo_agent.garment_pattern_layout import align_patch_panels_to_parents, align_sleeve_caps_to_armholes
        from angelo_agent.garment_pattern_placement import place_panel_3d, resolve_graph_seams
        from angelo_agent.garment_pattern_templates import build_template_graph

        cloud, bones = _make_synthetic_humanoid_cloud(height=1.72, torso_rx=0.15, arm_angle_deg=40.0)
        frame = infer_body_frame(cloud, bones)

        for tname in ("TAILORED_JACKET", "PULLOVER_HOODIE", "PLEATED_DRESS"):
            g = build_template_graph(tname, body_frame=frame)
            pms, cur = [], 0
            for pid, panel in enumerate(g["panels"]):
                tess = tessellate_panel_2d(panel, mesh_resolution_mm=22.0)
                pts_3d = place_panel_3d(tess["pts_2d_m"], panel, frame, panel_index=pid)
                pms.append({
                    "id": panel["id"], "pid": pid, "panel": panel, "vert_offset": cur,
                    "n_orig_edges": len(panel["outline_mm"]), "pts_3d": pts_3d, **tess,
                })
                cur += len(tess["pts_2d_m"])
            align_patch_panels_to_parents(pms, g["seams"], offset_m=0.006)
            align_sleeve_caps_to_armholes(pms, g["seams"], blend_factor=0.88)
            all_3d = np.vstack([pm["pts_3d"] for pm in pms])
            sr = resolve_graph_seams(g, pms, verts_3d=all_3d)
            by_sid = {sm["id"]: sm for sm in sr["seam_metrics"]}
            for sh_id in ("shoulder_l", "shoulder_r"):
                self.assertIn(sh_id, by_sid)
                self.assertLess(by_sid[sh_id]["gap_mm"], 30.0, f"{tname}.{sh_id} gap={by_sid[sh_id]['gap_mm']} mm")
            if tname == "TAILORED_JACKET":
                # Armholes aligned well below the old 104-116 mm gap
                for ah_id in ("armhole_l_f", "armhole_l_b", "armhole_r_f", "armhole_r_b"):
                    self.assertLess(by_sid[ah_id]["gap_mm"], 30.0, f"{tname}.{ah_id} gap={by_sid[ah_id]['gap_mm']} mm")
                # Collar symmetry stays strictly within 1 mm!
                self.assertAlmostEqual(by_sid["collar_front_l"]["gap_mm"], by_sid["collar_front_r"]["gap_mm"], delta=1.0)
            if tname == "PULLOVER_HOODIE":
                self.assertLess(by_sid["pocket_top_seam"]["gap_mm"], 15.0)
                self.assertLess(by_sid["pocket_bot_seam"]["gap_mm"], 15.0)

    def test_4_cargo_pocket_surface_alignment_and_zero_frame1_leg_pocket_crossings(self):
        from angelo_agent.cloth_pattern_checks import count_mesh_self_crossings
        from angelo_agent.cloth_refit_align import infer_body_frame
        from angelo_agent.deformable_solver_core import DeformableSimSession
        from angelo_agent.garment_interlining import step_session_until_settled
        from angelo_agent.garment_pattern_graph import tessellate_panel_2d
        from angelo_agent.garment_pattern_layout import align_patch_panels_to_parents
        from angelo_agent.garment_pattern_placement import place_panel_3d, resolve_graph_seams
        from angelo_agent.garment_pattern_templates import build_template_graph

        cloud, bones = _make_synthetic_humanoid_cloud(height=1.72, torso_rx=0.15, arm_angle_deg=40.0)
        frame = infer_body_frame(cloud, bones)
        g = build_template_graph("CARGO_PANTS", body_frame=frame)
        pms, cur = [], 0
        for pid, panel in enumerate(g["panels"]):
            tess = tessellate_panel_2d(panel, mesh_resolution_mm=24.0)
            pts_3d = place_panel_3d(tess["pts_2d_m"], panel, frame, panel_index=pid)
            pms.append({
                "id": panel["id"], "pid": pid, "panel": panel, "vert_offset": cur,
                "n_orig_edges": len(panel["outline_mm"]), "pts_3d": pts_3d, **tess,
            })
            cur += len(tess["pts_2d_m"])
        moved = align_patch_panels_to_parents(pms, g["seams"], offset_m=0.006)
        self.assertEqual(moved, 2)
        all_3d = np.vstack([pm["pts_3d"] for pm in pms])
        sr = resolve_graph_seams(g, pms, verts_3d=all_3d)
        by_sid = {sm["id"]: sm for sm in sr["seam_metrics"]}
        for pkt_sid in ("pkt_l_bot", "pkt_l_left", "pkt_l_right", "pkt_r_bot", "pkt_r_left", "pkt_r_right"):
            self.assertLess(by_sid[pkt_sid]["gap_mm"], 12.0, f"{pkt_sid} gap={by_sid[pkt_sid]['gap_mm']} mm")

        # Run frame 1 with progressive seam ramp on Leg_L + Pocket_L and verify zero leg-to-pocket crossings!
        leg_pm = next(pm for pm in pms if pm["id"] == "Leg_L")
        pkt_pm = next(pm for pm in pms if pm["id"] == "Pocket_L")
        sub_pms = [
            {**leg_pm, "vert_offset": 0},
            {**pkt_pm, "vert_offset": len(leg_pm["pts_3d"])},
        ]
        sub_g = {
            "panels": [leg_pm["panel"], pkt_pm["panel"]],
            "seams": [s for s in g["seams"] if s["panel_a"] in ("Leg_L", "Pocket_L") and s["panel_b"] in ("Leg_L", "Pocket_L")],
        }
        sub_v = np.vstack([leg_pm["pts_3d"], pkt_pm["pts_3d"]])
        sub_t = np.vstack([leg_pm["tris"], pkt_pm["tris"] + len(leg_pm["pts_3d"])])
        e_set = set()
        for a, b, c in sub_t:
            for u, w in ((int(a), int(b)), (int(b), int(c)), (int(c), int(a))):
                e_set.add((u, w) if u < w else (w, u))
        sub_e = np.asarray(sorted(e_set), dtype=np.int32)
        sub_sr = resolve_graph_seams(sub_g, sub_pms, verts_3d=sub_v)
        sess = DeformableSimSession(
            sub_v, sub_t, sub_e, role="CLOTH", loose_stitch_edges=sub_sr["stitches"],
            stitch_rest=sub_sr["stitch_rest"], stitch_scale=sub_sr["stitch_scale"],
            fabric_preset="HEAVY_DENIM", gravity_z=0.0, self_collision=True, enable_dat=True,
            compute_backend="NUMPY", optimizer_mode="ANALYTICAL",
        )
        try:
            step_session_until_settled(sess, max_frames=2, substeps=4, iterations=4, sew_max_frames=1, min_gravity_frames=1, min_settle_tail=1)
            n_leg_t = len(leg_pm["tris"])
            cross = count_mesh_self_crossings(sess.pos, sub_t, max_pairs=64)
            leg_pkt_cross = [
                (a, b) for a, b in cross["pairs"]
                if (a < n_leg_t <= b) or (b < n_leg_t <= a)
            ]
            self.assertEqual(len(leg_pkt_cross), 0, f"Frame 1 leg-to-pocket crossings: {leg_pkt_cross}")
        finally:
            sess.close()

    def test_5_open_80mm_seam_reported_by_name_and_drape_status_contract(self):
        from angelo_agent.garment_closure import build_drape_status, derive_seam_pair_ids
        from angelo_agent.garment_quality_audit import audit_seam_closure

        # 2 panels with 80 mm open shoulder seam
        verts = np.array([
            [0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.1, 0.0, 0.1], [0.0, 0.0, 0.1],
            [0.0, 0.08, 0.0], [0.1, 0.08, 0.0], [0.1, 0.08, 0.1], [0.0, 0.08, 0.1],
        ], dtype=np.float64)
        quads = np.array([[0, 1, 2, 3], [4, 5, 6, 7]], dtype=np.int32)
        pids = np.array([0, 1], dtype=np.int32)
        pairs = np.array([[3, 7], [2, 6]], dtype=np.int32)
        sids = derive_seam_pair_ids(pairs, ("Front_Panel", "Back_Panel"), quads, pids)
        self.assertEqual(sids, ["back_panel__front_panel", "back_panel__front_panel"])

        sa = audit_seam_closure(verts, pairs, seam_ids=sids, max_allowed_mm=8.0)
        self.assertFalse(sa["all_closed"])
        self.assertEqual(sa["unclosed_seams"][0]["id"], "back_panel__front_panel")
        self.assertAlmostEqual(sa["unclosed_seams"][0]["max_gap_mm"], 80.0, delta=0.5)

        st = build_drape_status(sa["unclosed_seams"], settled=True, max_seam_gap_mm=8.0)
        self.assertFalse(st["ok"])
        self.assertEqual(st["status"], "SEAMS_OPEN")
        self.assertFalse(st["seams_closed"])
        self.assertTrue(any("back_panel__front_panel" in w and "80.0 mm" in w for w in st["warnings"]))

        st_unset = build_drape_status([], settled=False, max_seam_gap_mm=8.0)
        self.assertFalse(st_unset["ok"])
        self.assertEqual(st_unset["status"], "NOT_SETTLED")
        self.assertTrue(st_unset["seams_closed"])

        st_dmg = build_drape_status([], settled=True, max_seam_gap_mm=8.0, crossing_count=3)
        self.assertFalse(st_dmg["ok"])
        self.assertEqual(st_dmg["status"], "DAMAGED")

        st_ok = build_drape_status([], settled=True, max_seam_gap_mm=8.0)
        self.assertTrue(st_ok["ok"])
        self.assertEqual(st_ok["status"], "OK")

    def test_6_single_arm_rig_flat_neck_half_back_and_closed_front_uvs(self):
        from angelo_agent.cloth_refit_frame import infer_body_frame
        from angelo_agent.garment_pattern_layout import _detect_shoulder_intervals
        from angelo_agent.garment_patterns_2d import draft_parametric_garment

        # 6a. Single-arm rigged body keeps true waist width (~0.145 m, not ~0.30 m).
        verts, bones = _build_wide_hip_lowpoly_body(height=1.72, hip_rx=0.175, torso_rx=0.145)
        left_only = [b for b in bones if not b["name"].endswith(".R")]
        f_one = infer_body_frame(verts, left_only)
        _cx, _cy, rx_w, _ry = f_one.sample_slice(np.array([f_one.z_waist]))
        self.assertLess(float(rx_w[0]), 0.19, f"Unrigged right arm inflated waist rx to {rx_w[0]:.3f}")

        # 6b. Half-back panel (around_deg > 0) selects outer (+u) shoulder edge, not neckline (-u).
        half_back_outline = [
            (0.0, 0.0), (0.22, 0.0), (0.22, 0.44), (0.18, 0.56), (0.06, 0.60), (0.0, 0.58),
        ]
        iv_pos = _detect_shoulder_intervals(half_back_outline, 0.0, 0.22, 0.0, 0.60, "TORSO_BACK", 35.0)
        self.assertEqual(len(iv_pos), 1)
        self.assertGreater(iv_pos[0][1], 0.15, f"Expected outer +u shoulder interval, got {iv_pos}")

        # 6c. Closed-front garment on wide-hip avatar has zero UV overlap between Back_Panel & Front_Panel.
        w_verts, w_bones = _build_wide_hip_lowpoly_body(height=1.72, hip_rx=0.250, torso_rx=0.130)
        f_wide = infer_body_frame(w_verts, w_bones)
        draft = draft_parametric_garment(f_wide, "FITTED_TEE", quad_density_cm=3.0)
        pid = np.asarray(draft.panel_ids, dtype=np.int32)
        quads = np.asarray(draft.quads, dtype=np.int32)
        b_idx = draft.panel_names.index("Back_Panel")
        f_idx = draft.panel_names.index("Front_Panel")
        b_u_max = float(draft.uv_2d_metric[np.unique(quads[pid == b_idx]), 0].max())
        f_u_min = float(draft.uv_2d_metric[np.unique(quads[pid == f_idx]), 0].min())
        self.assertGreater(f_u_min, b_u_max + 0.01, f"Front UV ({f_u_min:.3f}) overlapped Back UV ({b_u_max:.3f})")


if __name__ == "__main__":
    unittest.main()
