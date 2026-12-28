# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Multi-View Hair Lock Tracing & Side-by-Side Turnaround Compare."""

import suite_isolation  # noqa: F401

import math
from pathlib import Path
import subprocess
import sys
import unittest

import numpy as np

HERE = Path(__file__).resolve().parent
ADDON_PARENT = HERE.parents[2] / "scripts/addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from angelo_agent import (  # noqa: E402
    hair_card,
    hair_multiview_math as mvmath,
    hair_multiview_spec as mvspec,
    hair_sculpt_math as hmath,
    hair_sculpt_spec_spline3d as s3d,
    hair_turnaround_render as trend,
    ref_board_overlay as ref_ov,
)
from angelo_agent.action_catalog import (  # noqa: E402
    ACTION_SCHEMAS,
    affected_references,
    estimated_work,
    resource_dependencies,
    validate_operation,
)

HEAD_PTR = "scn:" + "a" * 32 + ":10"
CAM_A = "scn:" + "a" * 32 + ":20"
CAM_B = "scn:" + "a" * 32 + ":21"
HAIR_PTR = "scn:" + "a" * 32 + ":30"


def _make_sphere_mesh(center, radius, lat=12, lon=18):
    verts, tris = [], []
    cx, cy, cz = center
    for i in range(lat + 1):
        phi = -0.5 * math.pi + math.pi * (i / float(lat))
        cp, sp = math.cos(phi), math.sin(phi)
        for j in range(lon):
            th = 2.0 * math.pi * (j / float(lon))
            verts.append((cx + radius * cp * math.cos(th), cy + radius * cp * math.sin(th), cz + radius * sp))
    for i in range(lat):
        for j in range(lon):
            jn = (j + 1) % lon
            a, b = i * lon + j, i * lon + jn
            c, d = (i + 1) * lon + jn, (i + 1) * lon + j
            tris.append((a, b, c))
            tris.append((a, c, d))
    return np.array(verts, dtype=np.float64), np.array(tris, dtype=np.int64)


class TestMultiViewHairMath(unittest.TestCase):
    def test_no_numpy_no_bpy_pure_imports(self):
        code = (
            "import builtins, sys\n"
            "real_import = builtins.__import__\n"
            "def guarded(name, *a, **kw):\n"
            "    top = name.split('.')[0]\n"
            "    if top in ('numpy', 'bpy', 'bmesh', 'mathutils'):\n"
            "        raise ImportError('blocked ' + name)\n"
            "    return real_import(name, *a, **kw)\n"
            "builtins.__import__ = guarded\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "from angelo_agent import hair_multiview_math, hair_multiview_spec\n"
            "assert 'hair_multiview_trace' in hair_multiview_spec.HAIR_MULTIVIEW_SCHEMAS\n"
            "assert 'hair_turnaround_compare' in hair_multiview_spec.HAIR_MULTIVIEW_SCHEMAS\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_turnaround_bases_match_ref_board_overlay(self):
        for view_key in ("front", "back", "left", "right", "top"):
            rx, ux, tc, ld = mvmath.angle_camera_basis(view_key)
            ref_rx, ref_ux, ref_tc = ref_ov._VIEW_BASES[view_key]
            for a, b in zip(rx, ref_rx):
                self.assertAlmostEqual(a, b, places=6)
            for a, b in zip(ux, ref_ux):
                self.assertAlmostEqual(a, b, places=6)
            for a, b in zip(tc, ref_tc):
                self.assertAlmostEqual(a, b, places=6)
            # Right-handed basis & look_dir = -toward_cam
            cr = hmath.v_cross(rx, ux)
            for a, b in zip(cr, tc):
                self.assertAlmostEqual(a, b, places=6)
            for a, b in zip(ld, tc):
                self.assertAlmostEqual(a, -b, places=6)

        cid, yaw, _lbl, is_top = mvmath.normalize_angle_id("3/4_left")
        self.assertEqual((cid, yaw, is_top), ("FRONT_LEFT", 45.0, False))
        cid2, yaw2, _lbl2, is_top2 = mvmath.normalize_angle_id("060")
        self.assertEqual((cid2, yaw2, is_top2), ("YAW_060", 60.0, False))
        # P0-2: idempotent custom yaw, signed degrees, distinct fractional IDs
        self.assertEqual(mvmath.normalize_angle_id(cid2), (cid2, yaw2, _lbl2, is_top2))
        rx30, ux30, tc30, _ = mvmath.angle_camera_basis(mvmath.normalize_angle_id("30")[0])
        self.assertAlmostEqual(hmath.v_len(rx30), 1.0, places=6)
        self.assertAlmostEqual(hmath.v_len(tc30), 1.0, places=6)
        self.assertEqual(mvmath.normalize_angle_id("-45")[0], "FRONT_RIGHT")
        self.assertEqual(mvmath.normalize_angle_id("-30")[0], "YAW_330")
        c102 = mvmath.normalize_angle_id("10.2")
        c104 = mvmath.normalize_angle_id("10.4")
        self.assertEqual(c102[0], "YAW_010P2")
        self.assertEqual(c104[0], "YAW_010P4")
        self.assertNotEqual(c102[0], c104[0])
        self.assertEqual(mvmath.normalize_angle_id(c102[0]), c102)
        self.assertEqual(mvmath.normalize_angle_id(c104[0]), c104)

    def test_parallel_rays_refused_and_mixed_res_and_partial_only_and_widths(self):
        center, scale = (0.0, 0.0, 1.55), 0.36
        target = (0.04, -0.02, 1.58)
        # P1-2: parallel FRONT + BACK and near-parallel 0° + 5° rays MUST raise ValueError
        r_front = mvmath.ortho_ray_from_px(mvmath.project_ortho_px(target, 512, 512, "FRONT", center, scale), 512, 512, "FRONT", center, scale)
        r_back = mvmath.ortho_ray_from_px(mvmath.project_ortho_px(target, 512, 512, "BACK", center, scale), 512, 512, "BACK", center, scale)
        r_5deg = mvmath.ortho_ray_from_px(mvmath.project_ortho_px(target, 512, 512, "5", center, scale), 512, 512, "5", center, scale)
        with self.assertRaises(ValueError):
            mvmath.triangulate_rays_nd([r_front, r_back])
        with self.assertRaises(ValueError):
            mvmath.triangulate_rays_nd([r_front, r_5deg])

        # P1-3: mismatched image heights (512px vs 1024px) must NOT match raw pixel Y via epipolar shortcut
        ctrl = [(0.02, -0.05, 1.66), (0.06, -0.02, 1.58), (0.07, 0.03, 1.48)]
        gt = s3d.catmull_rom_3d(ctrl, samples=16, centripetal=True)
        pts_512 = [mvmath.project_ortho_px(p, 512, 512, "FRONT", center, scale) for p in gt]
        pts_1024 = [mvmath.project_ortho_px(p, 1024, 1024, "LEFT", center, scale) for p in gt]
        tr_mixed = [
            {"view": "FRONT", "center_px": pts_512, "epi_y_key": ("ORTHO", 1.73, 1.37, 512)},
            {"view": "LEFT", "center_px": pts_1024, "epi_y_key": ("ORTHO", 1.73, 1.37, 1024)},
        ]
        al_m, _ = mvmath.match_multiview_traces_2d(tr_mixed, samples_v=14, correspondence="AUTO")
        # At midpoint, LEFT y should be near 512 (middle of 1024), NOT dragged to 256 (middle of 512)!
        self.assertGreater(al_m[1]["center_px"][7][1], 420.0)

        # P1-4 & P1-5: partial-only trace sets ([0, 0.7] + [0.3, 1.0]) + non-pinching partial widths + tip_collapse=False
        gt_us = [i / 15.0 for i in range(16)]
        p_a = [mvmath.project_ortho_px(p, 512, 512, "FRONT", center, scale) for p, u in zip(gt, gt_us) if u <= 0.71]
        p_b = [mvmath.project_ortho_px(p, 512, 512, "LEFT", center, scale) for p, u in zip(gt, gt_us) if u <= 0.71]
        p_c = [mvmath.project_ortho_px(p, 512, 512, "FRONT", center, scale) for p, u in zip(gt, gt_us) if u >= 0.29]
        p_d = [mvmath.project_ortho_px(p, 512, 512, "LEFT", center, scale) for p, u in zip(gt, gt_us) if u >= 0.29]
        tr_part = [
            {"view": "FRONT", "center_px": p_a, "widths_px": [20.0] * len(p_a), "t_range": [0.0, 0.7]},
            {"view": "LEFT", "center_px": p_b, "t_range": [0.0, 0.7]},
            {"view": "FRONT", "center_px": p_c, "t_range": [0.3, 1.0]},
            {"view": "LEFT", "center_px": p_d, "t_range": [0.3, 1.0]},
        ]
        al_p, _ = mvmath.match_multiview_traces_2d(tr_part, samples_v=12, correspondence="ARC_LENGTH", tip_collapse=True)
        # Trace 0 ends at t1=0.7 -> last in-range width must stay ~20 px, NOT pinched to 0!
        valid_w0 = [w for w in al_p[0]["widths_px"] if w is not None]
        self.assertGreater(min(valid_w0), 18.0)
        # Verify tip_collapse=False preserves full tip width on a [0, 1] trace
        al_no_pinch, _ = mvmath.match_multiview_traces_2d(
            [{"view": "FRONT", "center_px": pts_512, "widths_px": [20.0] * len(pts_512)},
             {"view": "LEFT", "center_px": pts_1024}],
            samples_v=12, correspondence="ARC_LENGTH", tip_collapse=False,
        )
        self.assertGreater(al_no_pinch[0]["widths_px"][-1], 18.0)

    def test_triangulate_2_to_5_views_exact_and_huber_outlier_resistant(self):
        center, scale = (0.0, 0.0, 1.55), 0.36
        target = (0.062, -0.041, 1.585)
        angles = ("FRONT", "FRONT_LEFT", "LEFT", "BACK", "TOP")
        rays = []
        for ang in angles:
            px = mvmath.project_ortho_px(target, 512, 512, ang, center, scale)
            rays.append(mvmath.ortho_ray_from_px(px, 512, 512, ang, center, scale))

        # 2-view parity with triangulate_ray_pair_3d
        p2, mean2, max2, _ = mvmath.triangulate_rays_nd([rays[0], rays[2]])
        p2_ref, gap_ref = s3d.triangulate_ray_pair_3d(rays[0][0], rays[0][1], rays[2][0], rays[2][1])
        self.assertLess(hmath.v_dist(p2, target), 1e-6)
        self.assertLess(hmath.v_dist(p2, p2_ref), 1e-6)
        self.assertAlmostEqual(mean2, gap_ref * 0.5, places=6)
        self.assertLess(max2, 1e-6)

        # 5-view exact intersection
        p5, mean5, max5, _ = mvmath.triangulate_rays_nd(rays)
        self.assertLess(hmath.v_dist(p5, target), 1e-6)
        self.assertLess(mean5, 1e-6)
        self.assertLess(max5, 1e-6)

        # Huber outlier resistance: corrupt BACK view by +28 mm along X while 3 views agree exactly
        bad_orig = (rays[3][0][0] + 0.028, rays[3][0][1], rays[3][0][2])
        corrupt_rays = [rays[0], rays[1], rays[2], (bad_orig, rays[3][1])]
        p_l2, _, _, _ = mvmath.triangulate_rays_nd(corrupt_rays, huber_iters=0)
        p_huber, _, _, _ = mvmath.triangulate_rays_nd(corrupt_rays, huber_iters=4)
        self.assertLess(hmath.v_dist(p_huber, target), hmath.v_dist(p_l2, target))
        self.assertLess(hmath.v_dist(p_huber, target), 0.005)

    def test_partial_visibility_t_range_and_deforeshortened_widths(self):
        center, scale = (0.0, 0.0, 1.55), 0.40
        # Curved side lock wrapping from front-left temple past the ear toward the back
        ctrl = [
            (0.035, -0.065, 1.69), (0.078, -0.052, 1.62), (0.095, -0.005, 1.54),
            (0.088, 0.042, 1.47), (0.064, 0.068, 1.41),
        ]
        gt_spine = s3d.catmull_rom_3d(ctrl, samples=20, centripetal=True)
        gt_us = [i / 19.0 for i in range(20)]

        def _slice_proj(ang, t0, t1, w_scale):
            pts = [mvmath.project_ortho_px(p, 512, 512, ang, center, scale) for p, u in zip(gt_spine, gt_us) if t0 - 1e-6 <= u <= t1 + 1e-6]
            ws = [24.0 * w_scale * (1.0 - 0.85 * ((i / max(len(pts) - 1, 1)) ** 1.4)) for i in range(len(pts))]
            return {"view": ang, "center_px": pts, "widths_px": ws, "t_range": [t0, t1]}

        # Front sees root->mid (0..0.65), 3/4 sees full (0..1), Left sees full (0..1), Back sees mid->tip (0.4..1)
        traces = [
            _slice_proj("FRONT", 0.0, 0.65, 0.55),
            _slice_proj("FRONT_LEFT", 0.0, 1.0, 1.00),
            _slice_proj("LEFT", 0.0, 1.0, 0.85),
            _slice_proj("BACK", 0.40, 1.0, 0.50),
        ]
        aligned, _us = mvmath.match_multiview_traces_2d(traces, samples_v=18, correspondence="AUTO")
        ring_rays = [[] for _ in range(18)]
        app_w = [[] for _ in range(18)]
        px_to_m = scale / 512.0
        for al in aligned:
            ang = al["orig"]["view"]
            for ri in range(18):
                pt2 = al["center_px"][ri]
                if pt2 is not None and al["ring_weights"][ri] > 0.0:
                    o, d = mvmath.ortho_ray_from_px(pt2, 512, 512, ang, center, scale)
                    ring_rays[ri].append((o, d, al["ring_weights"][ri]))
                    if al["widths_px"] and al["widths_px"][ri] is not None:
                        app_w[ri].append(al["widths_px"][ri] * px_to_m)

        solved = mvmath.solve_multiview_spine_and_widths(
            ring_rays, apparent_widths_m=app_w, smooth_passes=1, max_turn_deg=35.0,
        )
        self.assertEqual(len(solved["spine_3d"]), 18)
        self.assertLess(solved["mean_ray_gap_mm"], 1.5)
        # De-foreshortened root width recovers full un-foreshortened 3/4 breadth (~24 px * px_to_m = 18.75 mm), not 50% foreshortened
        self.assertGreater(solved["widths_m"][0], 0.016)
        self.assertAlmostEqual(solved["widths_m"][-1], 0.0, places=6)

    def test_turnaround_sheet_crops(self):
        crops = mvmath.resolve_turnaround_sheet_crops(["FRONT", "FRONT_LEFT", "LEFT", "BACK"], 1600, 500)
        self.assertEqual(crops["FRONT"], (0, 0, 400, 500))
        self.assertEqual(crops["FRONT_LEFT"], (400, 0, 800, 500))
        self.assertEqual(crops["LEFT"], (800, 0, 1200, 500))
        self.assertEqual(crops["BACK"], (1200, 0, 1600, 500))

        custom = mvmath.resolve_turnaround_sheet_crops(None, 1000, 500, custom_rects={"front": [0.0, 0.1, 0.5, 0.9]})
        self.assertEqual(custom["FRONT"], (0, 50, 500, 450))


class TestTurnaroundRenderAndSchemas(unittest.TestCase):
    def test_shaded_ortho_render_and_side_by_side_png_composition(self):
        head_v, head_t = _make_sphere_mesh((0.0, 0.0, 1.55), 0.10)
        hair_v, hair_t = _make_sphere_mesh((0.02, -0.02, 1.59), 0.115)
        groups = [
            {"verts": head_v, "tris": head_t, "albedo": (0.86, 0.80, 0.76), "is_target": False},
            {"verts": hair_v, "tris": hair_t, "albedo": (0.42, 0.56, 0.74), "is_target": True},
        ]
        center, half_ext = trend.compute_turnaround_bounds(groups, padding_ratio=0.15)
        mm_per_px = (2.0 * half_ext * 1000.0) / 159.0

        tiles = []
        for ang in ("FRONT", "FRONT_LEFT", "LEFT", "BACK"):
            img, tgt_mask, all_mask = trend.render_shaded_ortho_view(groups, ang, center, half_ext, resolution=160)
            self.assertEqual(img.shape, (160, 160, 4))
            self.assertGreater(int(np.count_nonzero(tgt_mask)), 1200)
            self.assertGreater(int(np.count_nonzero(all_mask)), 1500)

            # Self-comparison against reference silhouette -> IoU ~ 1.0, p95 ~ 0 mm
            ref_mask = trend.extract_foreground_mask_u8(img)
            self_m = trend.score_silhouette_masks(all_mask, ref_mask, mm_per_px)
            self.assertGreater(self_m["iou"], 0.95)
            self.assertLess(self_m["p95_mm"], 2.0)

            # Shifted reference produces measurable under/over pixels and outline diff tile
            shifted_ref = np.roll(ref_mask, 12, axis=1)
            shift_m = trend.score_silhouette_masks(all_mask, shifted_ref, mm_per_px)
            self.assertLess(shift_m["iou"], 0.85)
            self.assertGreater(shift_m["under_pixels"], 100)
            self.assertGreater(shift_m["over_pixels"], 100)

            diff_u8 = trend.build_outline_diff_panel(img, all_mask, shifted_ref)
            pair_3 = trend.compose_turnaround_pair(img, img, ang, metrics=shift_m, diff_u8=diff_u8, has_reference=True)
            self.assertEqual(pair_3.shape, (160 + trend.HEADER_H, 160 * 3 + trend.GAP_PX * 2, 4))
            tiles.append(pair_3)

        sheet = trend.compose_turnaround_sheet(tiles)
        png = trend.encode_rgba_png(sheet)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(png), 2000)

    def test_schemas_validation_and_hair_card_wiring(self):
        self.assertIn("hair_multiview_trace", ACTION_SCHEMAS)
        self.assertIn("hair_turnaround_compare", ACTION_SCHEMAS)

        op_trace = validate_operation({
            "kind": "hair_multiview_trace",
            "target": None,
            "parameters": {
                "name": "Bangs_L",
                "alias": "bangs_l",
                "head_object": HEAD_PTR,
                "traces": [
                    {"view": "FRONT", "camera": CAM_A, "center_px": [[220, 120], [210, 260]]},
                    {"view": "LEFT", "camera": CAM_B, "center_px": [[260, 120], [280, 260]]},
                ],
            },
        })
        self.assertEqual(op_trace["parameters"]["profile"], "FLAT_RIBBON")
        self.assertEqual(op_trace["parameters"]["extrude_thickness"], 0.0)
        self.assertEqual(set(affected_references(op_trace)), {HEAD_PTR, CAM_A, CAM_B})
        self.assertEqual(resource_dependencies(op_trace)["creates"], ["object", "mesh"])
        work = estimated_work(op_trace, {"vertices": 0, "edges": 0, "faces": 0})
        self.assertGreater(work["vertices"], 20)
        self.assertGreater(work["faces"], 10)

        # Reject < 2 views, bad t_range, and bad angle token
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "hair_multiview_trace", "target": None,
                "parameters": {"traces": [{"view": "FRONT", "center_px": [[0, 0], [10, 10]]}]},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "hair_multiview_trace", "target": None,
                "parameters": {"traces": [
                    {"view": "FRONT", "center_px": [[0, 0], [10, 10]], "t_range": [0.8, 0.2]},
                    {"view": "LEFT", "center_px": [[0, 0], [10, 10]]},
                ]},
            })
        SCENE_PTR = "scn:" + "a" * 32 + ":scene"
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "hair_turnaround_compare", "target": SCENE_PTR,
                "parameters": {"angles": ["NOT_AN_ANGLE"]},
            })

        op_cmp = validate_operation({
            "kind": "hair_turnaround_compare", "target": SCENE_PTR,
            "parameters": {"target_objects": [HAIR_PTR], "context_objects": [HEAD_PTR], "angles": ["FRONT", "0", "045", "3/4_left", "LEFT"]},
        })
        self.assertEqual(op_cmp["parameters"]["angles"], ["FRONT", "FRONT_LEFT", "LEFT"])
        self.assertIsNone(op_trace["parameters"]["traces"][0]["img_w"])
        self.assertIsNone(op_trace["parameters"]["traces"][0]["img_h"])
        self.assertEqual(set(affected_references(op_cmp)), {SCENE_PTR, HAIR_PTR, HEAD_PTR})
        self.assertIn("hair_tag_trace_view", hair_card.HairCard.scene_actions)
        self.assertIn("hair_multiview_trace", hair_card.HairCard.scene_actions)
        self.assertIn("hair_turnaround_split", hair_card.HairCard.scene_actions)
        self.assertIn("hair_turnaround_next", hair_card.HairCard.scene_actions)
        self.assertIn("hair_turnaround_export", hair_card.HairCard.scene_actions)

        # P2 #6 shape_key_add consistency: omitted value clamps into [slider_min, slider_max] and survives re-validation!
        sk_clamp = validate_operation({
            "kind": "shape_key_add", "target": HAIR_PTR,
            "parameters": {"name": "RaisedMin", "slider_min": 1.5, "slider_max": 2.0},
        })
        self.assertAlmostEqual(sk_clamp["parameters"]["value"], 1.5, places=6)
        sk_reval = validate_operation(sk_clamp)
        self.assertAlmostEqual(sk_reval["parameters"]["value"], 1.5, places=6)
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "shape_key_add", "target": HAIR_PTR,
                "parameters": {"name": "ExplicitBad", "value": 0.0, "slider_min": 0.25, "slider_max": 1.0},
            })

    def test_nonsquare_white_bg_and_transparent_png_masking_and_bbox_alignment(self):
        # P0-4: 128x256 white-background panel with dark centered hair silhouette must NOT mask white paper
        panel_white = np.full((256, 128, 4), 255, dtype=np.uint8)
        panel_white[60:200, 44:84, :3] = (45, 55, 85)
        raw_mask = trend.extract_foreground_mask_u8(panel_white)
        lb_mask = trend.fit_mask_letterbox(raw_mask, 160, 160)
        self.assertFalse(bool(lb_mask[10, 80]))
        self.assertTrue(bool(lb_mask[80, 80]))
        fg_frac = float(np.count_nonzero(lb_mask)) / float(lb_mask.size)
        self.assertLess(fg_frac, 0.20)
        self.assertGreater(fg_frac, 0.05)

        # P0-4: pale/white hair on transparent PNG preserves alpha mask when extracted before letterboxing
        panel_alpha = np.zeros((160, 160, 4), dtype=np.uint8)
        panel_alpha[40:120, 50:110, :3] = (242, 242, 246)
        panel_alpha[40:120, 50:110, 3] = 255
        alpha_mask = trend.fit_mask_letterbox(trend.extract_foreground_mask_u8(panel_alpha), 160, 160)
        self.assertTrue(bool(alpha_mask[80, 80]))
        self.assertFalse(bool(alpha_mask[10, 10]))

        # P2 #2: empty ref mask yields iou=0.0 and p95_mm=None (never fake 0.0 mm) and composes cleanly
        empty_m = trend.score_silhouette_masks(alpha_mask, np.zeros_like(alpha_mask), 1.0)
        self.assertEqual(empty_m["iou"], 0.0)
        self.assertIsNone(empty_m["p95_mm"])
        self.assertIsNone(empty_m["mean_mm"])
        pair_empty = trend.compose_turnaround_pair(panel_white, panel_alpha, "FRONT", metrics=empty_m, has_reference=True)
        self.assertEqual(pair_empty.shape, (160 + trend.HEADER_H, 160 * 2 + trend.GAP_PX, 4))

        # P1-1 / P1-A: shared-scale bbox alignment returns aligned mask AND high fit IoU even when margins differ
        small_box = np.zeros((160, 160), dtype=bool)
        small_box[50:110, 60:100] = True
        big_box = np.zeros((160, 160), dtype=bool)
        big_box[20:140, 40:120] = True
        aligned_mask, aligned = trend.align_and_score_bbox_masks(small_box, big_box, 1.0)
        self.assertEqual(aligned_mask.shape, small_box.shape)
        self.assertGreater(aligned["bbox_aligned_iou"], 0.95)
        pair_unreg = trend.compose_turnaround_pair(
            panel_white, panel_alpha, "FRONT", metrics={**aligned, "iou": 0.4, "p95_mm": 8.0},
            has_reference=True, registration="UNREGISTERED_CANVAS",
        )
        self.assertEqual(pair_unreg.shape, (160 + trend.HEADER_H, 160 * 2 + trend.GAP_PX, 4))


if __name__ == "__main__":
    unittest.main()
