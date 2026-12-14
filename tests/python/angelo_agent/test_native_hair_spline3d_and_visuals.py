# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python unit tests for Angelo 2.4.0's 3D spline locks, joint root solve, parting dip, and outlines."""

import suite_isolation  # noqa: F401

import math
import unittest

import numpy as np

from angelo_agent import (
    hair_sculpt_math as hmath,
    hair_sculpt_spec_refs as srefs,
    hair_sculpt_spec_runner as runner,
    hair_sculpt_spec_spline3d as s3d,
    hair_sculpt_spec_visuals as svis,
)


class TestSpline3DMath(unittest.TestCase):
    def test_catmull_rom_3d_endpoints_and_tip_bias(self):
        ctrl = [(0.0, 0.0, 0.22), (0.04, -0.02, 0.14), (0.07, -0.01, 0.05), (0.05, 0.02, 0.02)]
        uniform = s3d.catmull_rom_3d(ctrl, samples=16, tip_bias=0.0)
        biased = s3d.catmull_rom_3d(ctrl, samples=16, tip_bias=0.5)
        self.assertEqual(len(uniform), 16)
        self.assertEqual(uniform[0], ctrl[0])
        self.assertEqual(uniform[-1], ctrl[-1])
        self.assertEqual(biased[0], ctrl[0])
        self.assertEqual(biased[-1], ctrl[-1])
        # Tip bias concentrates more samples near the tip (smaller last segment length)
        self.assertLess(hmath.v_dist(biased[-2], biased[-1]), hmath.v_dist(uniform[-2], uniform[-1]))

    def test_triangulate_perpendicular_rays_exact_intersection(self):
        # Front ortho ray along +Y at (x=0.05, z=0.12), Left ortho ray along -X at (y=-0.03, z=0.12)
        pt, gap = s3d.triangulate_ray_pair_3d(
            (0.05, -1.0, 0.12), (0.0, 1.0, 0.0),
            (1.0, -0.03, 0.12), (-1.0, 0.0, 0.0),
        )
        self.assertAlmostEqual(gap, 0.0, places=6)
        self.assertAlmostEqual(pt[0], 0.05, places=6)
        self.assertAlmostEqual(pt[1], -0.03, places=6)
        self.assertAlmostEqual(pt[2], 0.12, places=6)

    def test_solve_joint_root_preserves_mid_tip_and_avoids_kinks(self):
        ctrl = [
            (0.02, -0.02, 0.23), (0.05, -0.03, 0.19), (0.08, -0.04, 0.12),
            (0.09, -0.03, 0.04), (0.07, -0.01, 0.01),
        ]
        spine = s3d.catmull_rom_3d(ctrl, samples=18)
        widths = s3d.sample_scalar_profile([0.012, 0.020, 0.018, 0.0], 18, tip_zero=True)
        root_frame = {
            'p0': (0.010, -0.030, 0.215),
            'p1': (0.010, -0.010, 0.217),
            'n_mid': (0.0, 0.0, 1.0),
            'side_dir': (1.0, 0.0, 0.0),
            'clearance_m': 0.002,
        }
        new_pts, new_ws, root_u = s3d.solve_joint_root_spine_3d(
            spine, widths, root_frame, blend_v=0.30, arch_m=0.011, preserve_mid_tip=True,
        )
        self.assertIsNotNone(root_u)
        self.assertGreaterEqual(new_ws[0], 0.012)
        # Lower half (mid-to-tip curls) must have ZERO drift!
        for i in range(9, 18):
            self.assertAlmostEqual(hmath.v_dist(new_pts[i], spine[i]), 0.0, places=6)
        # Crown takeoff rises above root_ctr (concave dip -> pillow arch!) and has zero sharp kinks (< 35 deg)
        self.assertGreater(max(p[2] for p in new_pts[1:7]), new_pts[0][2] + 0.0025)
        bends = []
        for i in range(1, 9):
            a = hmath.v_norm(hmath.v_sub(new_pts[i], new_pts[i - 1]))
            b = hmath.v_norm(hmath.v_sub(new_pts[i + 1], new_pts[i]))
            bends.append(math.degrees(math.acos(max(-1.0, min(1.0, hmath.v_dot(a, b))))))
        self.assertLess(max(bends), 35.0)

    def test_epipolar_matching_eliminates_diagonal_skew(self):
        # Diagonal front bang (y=80..260) paired with steeper profile (y=80..260)
        pa = [(280.0 - 15.0 * i, 80.0 + 30.0 * i) for i in range(7)]
        pb = [(210.0 - 2.0 * i, 80.0 + 30.0 * i) for i in range(7)]
        matched = s3d.match_secondary_epipolar_2d(pa, pb)
        self.assertEqual(len(matched), len(pa))
        for a, b in zip(pa, matched):
            self.assertAlmostEqual(a[1], b[1], places=5)

    def test_build_spline_3d_rails_curl_and_twist_no_collapse(self):
        # Tight 3D C-curl sweeping down and tucking inward with twist
        ctrl = [
            (0.02, -0.01, 0.22), (0.07, -0.03, 0.16), (0.09, -0.03, 0.08),
            (0.08, -0.01, 0.02), (0.05, 0.01, 0.01), (0.03, 0.00, 0.03),
        ]
        spine = s3d.catmull_rom_3d(ctrl, samples=16)
        widths = s3d.sample_scalar_profile([0.016, 0.022, 0.018, 0.0], 16, tip_zero=True)
        twists = [0.0, 10.0, 35.0, 55.0]
        left, ctr, right = s3d.build_spline_3d_rails(
            spine, widths, twists_deg=twists, ref_center=(0.0, 0.0, 0.10),
        )
        self.assertEqual(len(left), 16)
        # Root keeps full breadth, tip closes to 0
        self.assertGreater(hmath.v_dist(left[0], right[0]), 0.014)
        self.assertAlmostEqual(hmath.v_dist(left[-1], right[-1]), 0.0, places=5)
        # Every interior ring has positive non-collapsed width
        for i in range(1, 14):
            self.assertGreater(hmath.v_dist(left[i], right[i]), 0.004)


class TestPartingDipAndVisuals(unittest.TestCase):
    def test_measure_parting_dip_distinguishes_concave_vs_flat(self):
        parting = [(0.0, -0.05, 0.21), (0.0, 0.05, 0.21)]
        rc, radii = (0.0, 0.0, 0.10), (0.09, 0.10, 0.11)
        flat_pts = []
        dip_pts = []
        for x_mm in range(-40, 41, 4):
            x = x_mm * 0.001
            for y_mm in range(-40, 41, 10):
                y = y_mm * 0.001
                # Flat convex dome (higher in center than sides)
                r_flat = 0.138 - 0.003 * (abs(x) / 0.04) ** 2
                z_flat = rc[2] + math.sqrt(max(1e-5, r_flat ** 2 - x * x - y * y))
                flat_pts.append((x, y, z_flat))
                # Deep concave valley at x=0 with twin crown pillows at |x|=24mm
                dip = 0.012 * math.exp(-((x / 0.012) ** 2))
                pillow = 0.005 * math.exp(-(((abs(x) - 0.024) / 0.012) ** 2))
                r_dip = 0.135 - dip + pillow
                z_dip = rc[2] + math.sqrt(max(1e-5, r_dip ** 2 - x * x - y * y))
                dip_pts.append((x, y, z_dip))
        m_flat = svis.measure_parting_dip_from_points(flat_pts, parting, rc, radii)
        m_dip = svis.measure_parting_dip_from_points(dip_pts, parting, rc, radii)
        self.assertFalse(m_flat['has_visible_dip'])
        self.assertLessEqual(m_flat['dip_mm'], 0.5)
        self.assertTrue(m_dip['has_visible_dip'])
        self.assertGreaterEqual(m_dip['dip_mm'], 8.0)

    def test_composite_id_outlines_and_inferred_badge(self):
        cel = np.full((64, 64, 4), (0.4, 0.2, 0.15, 1.0), dtype=np.float32)
        idp = np.ones((64, 64, 4), dtype=np.float32)
        idp[16:48, 16:32, :3] = (0.9, 0.2, 0.2)
        idp[16:48, 32:48, :3] = (0.2, 0.8, 0.3)
        outlined = svis.composite_id_outlines(cel, idp, color_rgb=(0.05, 0.02, 0.01), strength=0.8)
        # Outer silhouette contour at x=16 is bold ink; inner seam at x=31 is delicate crease; interior x=24 untouched!
        self.assertLess(outlined[30, 16, 0], 0.16)
        self.assertLess(outlined[30, 31, 0], 0.28)
        self.assertGreater(outlined[30, 31, 0], outlined[30, 16, 0])
        self.assertAlmostEqual(float(outlined[30, 24, 0]), 0.4, places=4)
        badged = svis.stamp_inferred_badge(np.ones((128, 128, 4), dtype=np.float32), 'INFERRED')
        # Top-left pill region darkened with bright text pixels
        self.assertLess(float(badged[8, 8, 0]), 0.4)

    def test_validate_preflight_and_mirror_audit_spline3d(self):
        spec = {
            'head_object': 'Face | Matsuri',
            'cameras': {'000': '000 | Front', '090': '090 | Left'},
            'layers': [{
                'name': 'L6_OuterTop',
                'max_width_px': 28,
                'locks': [
                    {
                        'id': 'S_L', 'mode': 'spline_3d', 'view': '000',
                        'points_xyz': [[0.03, -0.05, 0.20], [0.06, -0.06, 0.12], [0.05, -0.05, 0.04]],
                        'widths_px': [16, 22, 0],
                    },
                    {
                        'id': 'S_R', 'mode': 'spline_3d', 'view': '000',
                        'points_xyz': [[-0.03, -0.05, 0.20], [-0.06, -0.06, 0.12], [-0.05, -0.05, 0.04]],
                        'widths_px': [16, 22, 0],
                    },
                ],
            }],
        }
        v = runner.validate_hair_spec(spec)
        self.assertEqual(v, {'layers': 1, 'locks': 2})
        pf = runner.preflight_spec_widths(spec)
        self.assertEqual(pf['L6_OuterTop']['violations'], [])
        mir = srefs.audit_left_right_mirroring(spec)
        self.assertEqual(mir['mirrored_pair_count'], 1)

    def test_crown_root_gap_hard_gate_scalp_valley_only(self):
        base = {
            'bare_head_intact': True, 'anatomy_intersecting_locks': 0, 'total_tris': 8000,
            'native': {'boundary_edges': 0, 'uv_degenerate_faces': 0},
            'mirror_audit': {'mirrored_pair_count': 0},
        }
        # Legacy layered mode keeps backwards compatibility when crown roots sit on outer guide_bvh
        legacy = dict(base, root_hygiene={
            'seat_mode': 'layered', 'floating_root_locks': 0, 'pinched_root_locks': 0,
            'protruding_root_tabs': 0, 'sharp_takeoff_kinks': 0, 'max_root_gap_mm': 1.1,
            'crown_root_gap_mm': 14.6, 'pole_pileup_count': 4,
        })
        self.assertTrue(srefs.evaluate_spec_hard_gates(legacy)['passed'])
        # scalp_valley must fail when crown_root_gap_mm exceeds 4.5 mm and name offending locks
        sv_bad = dict(base, root_hygiene={
            'seat_mode': 'scalp_valley', 'floating_root_locks': 0, 'pinched_root_locks': 0,
            'protruding_root_tabs': 0, 'sharp_takeoff_kinks': 0, 'max_root_gap_mm': 0.0,
            'crown_root_gap_mm': 5.1, 'crown_gap_details': [{'id': 'L4_BobMantle_01', 'gap_mm': 5.1}],
            'pole_pileup_count': 4,
        })
        res_bad = srefs.evaluate_spec_hard_gates(sv_bad)
        self.assertFalse(res_bad['passed'])
        self.assertTrue(any('L4_BobMantle_01:5.1mm' in f for f in res_bad['failures']))
        sv_ok = dict(base, root_hygiene={
            'seat_mode': 'scalp_valley', 'floating_root_locks': 0, 'pinched_root_locks': 0,
            'protruding_root_tabs': 0, 'sharp_takeoff_kinks': 0, 'max_root_gap_mm': 1.7,
            'crown_root_gap_mm': 2.3, 'crown_gap_details': [], 'pole_pileup_count': 6,
        })
        self.assertTrue(srefs.evaluate_spec_hard_gates(sv_ok)['passed'])

    def test_nu5_rails_blend_root_and_closed_manifold_sculpted_sheet(self):
        from collections import Counter
        from angelo_agent import hair_sculpt_spec_sheets as ssheets

        spine = [(0.02 + 0.01 * i, -0.08 - 0.01 * math.sin(i * 0.4), 0.22 - 0.02 * i) for i in range(10)]
        ws = [0.024, 0.036, 0.042, 0.044, 0.042, 0.038, 0.032, 0.024, 0.014, 0.0]
        rails5 = ssheets.build_spline_3d_rails_nu(spine, ws, cross_sections=5, arch_ratio=0.16, ref_center=(0.0, 0.0, 0.11))
        self.assertEqual(len(rails5), 5)
        self.assertTrue(all(len(r) == 10 for r in rails5))
        # Mid-left / mid-right rails lie strictly between outer edge and raised center ridge!
        base_mid = tuple(0.5 * (rails5[0][3][a] + rails5[4][3][a]) for a in range(3))
        ctr_h = math.dist(rails5[2][3], base_mid)
        ml_base = tuple(0.5 * (rails5[0][3][a] + base_mid[a]) for a in range(3))
        ml_h = math.dist(rails5[1][3], ml_base)
        self.assertGreater(ctr_h, 0.002)
        self.assertAlmostEqual(ml_h / ctr_h, 0.81, places=2)

        # Blend flow mode seats root cleanly while preserving sculpted curve shape
        rframe = {'p0': (0.015, -0.08, 0.215), 'p1': (0.025, -0.08, 0.215), 'n_mid': (0.0, 0.0, 1.0), 'side_dir': (1.0, 0.0, 0.0), 'clearance_m': 0.0015}
        b_pts, _b_ws, _u = s3d.solve_joint_root_spine_3d(spine, ws, rframe, blend_v=0.32, arch_m=0.006, flow_mode='blend')
        self.assertAlmostEqual(b_pts[0][2], 0.2165, places=4)
        self.assertEqual(b_pts[-1], spine[-1])

        # HoYoverse-style 4-strand sculpted_sheet must be a STRICTLY CLOSED 2-MANIFOLD mesh!
        strands = []
        for s in range(4):
            ang = math.radians(-30 + 20 * s)
            strands.append([
                (0.015 + 0.095 * math.sin(ang) * (0.25 + 0.75 * t),
                 0.095 * math.cos(ang) * (0.25 + 0.75 * t),
                 0.22 - 0.20 * t + (0.015 if t > 0.85 else 0.0))
                for t in (0.0, 0.25, 0.55, 0.82, 1.0)
            ])
        sheet = ssheets.build_sculpted_sheet_data(strands, split_v=0.58, samples_v=14, subdiv_u=2, strand_relief_m=0.0025, ref_center=(0.0, 0.0, 0.11))
        sheet_flat = ssheets.build_sculpted_sheet_data(strands, split_v=0.58, samples_v=14, subdiv_u=2, strand_relief_m=0.0, ref_center=(0.0, 0.0, 0.11))
        self.assertEqual(sheet['tip_count'], 4)
        self.assertGreater(len(sheet['root_vert_indices']), 8)
        # Sculpted strand wave relief lifts mid-strand crests visibly above flat sheet while keeping root flush
        max_delta = max(math.dist(a, b) for a, b in zip(sheet['verts'], sheet_flat['verts']))
        self.assertGreater(max_delta, 0.002)
        self.assertLess(max(math.dist(sheet['verts'][i], sheet_flat['verts'][i]) for i in sheet['root_vert_indices']), 1e-6)
        undir, directed = Counter(), Counter()
        for poly in sheet['faces']:
            self.assertEqual(len(set(poly)), len(poly))
            for i in range(len(poly)):
                a, b = poly[i], poly[(i + 1) % len(poly)]
                undir[(min(a, b), max(a, b))] += 1
                directed[(a, b)] += 1
        self.assertTrue(all(c == 2 for c in undir.values()), 'sculpted_sheet has open or non-manifold edges!')
        self.assertTrue(all(directed[(b, a)] == 1 for (a, b) in directed), 'sculpted_sheet has inconsistent winding!')

        # Validation accepts sculpted_sheet
        spec_sh = {
            'head_object': 'Face | Matsuri',
            'cameras': {'000': '000 | Front', '180': '180 | Back'},
            'layers': [{'name': 'L4_Mid3_BobShell', 'locks': [{'id': 'L4_Sheet', 'mode': 'sculpted_sheet', 'view': '180', 'strands': [{'points_xyz': c} for c in strands]}]}],
        }
        self.assertEqual(runner.validate_hair_spec(spec_sh), {'layers': 1, 'locks': 1})

        # Configurable inner_ratio softens inner seam ink cleanly
        cel = np.full((64, 64, 4), (0.4, 0.3, 0.25, 1.0), dtype=np.float32)
        idp = np.ones((64, 64, 4), dtype=np.float32)
        idp[16:48, 16:32, :3] = (0.8, 0.2, 0.2)
        idp[16:48, 32:48, :3] = (0.2, 0.8, 0.3)
        soft = svis.composite_id_outlines(cel, idp, color_rgb=(0.05, 0.02, 0.01), strength=0.8, inner_ratio=0.25)
        bold = svis.composite_id_outlines(cel, idp, color_rgb=(0.05, 0.02, 0.01), strength=0.8, inner_ratio=0.58)
        self.assertGreater(float(soft[30, 31, 0]), float(bold[30, 31, 0]))
        self.assertAlmostEqual(float(soft[30, 16, 0]), float(bold[30, 16, 0]), places=5)

    def test_three_selectable_construction_methods_contract(self):
        import json
        from angelo_agent import (
            action_catalog,
            hair_sculpt_spec as hspec,
            hair_sculpt_spec_refs as srefs,
            hair_sculpt_spec_runner as runner,
        )
        from angelo_agent.refusal_codes import RefusalError

        self.assertEqual(hspec.HAIR_CONSTRUCTION_METHODS, ('HYBRID_SHEETS', 'SCULPTED_SHEETS', 'LAYERED_CLUMPS'))
        self.assertTrue(hspec.construction_method_preset('SCULPTED_SHEETS')['paint_over_ready'])
        self.assertEqual(hspec.construction_method_preset('SCULPTED_SHEETS')['default_strand_relief_mm'], 0.0)
        self.assertGreater(hspec.construction_method_preset('HYBRID_SHEETS')['default_strand_relief_mm'], 1.0)
        self.assertEqual(hspec.construction_method_preset('LAYERED_CLUMPS')['default_cross_sections'], 5)

        base_spec = {
            'head_object': 'Face | Matsuri',
            'cameras': {'000': '000 | Front', '180': '180 | Back'},
            'layers': [{
                'name': 'L4_Crown',
                'locks': [
                    {'id': 'Sheet_A', 'mode': 'sculpted_sheet', 'strands': [
                        {'points_xyz': [[0.0, 0.0, 0.2], [0.0, 0.1, 0.0]]},
                        {'points_xyz': [[0.05, 0.0, 0.2], [0.05, 0.1, 0.0]]},
                    ]},
                    {'id': 'Clump_A', 'mode': 'spline_3d', 'points_xyz': [[0.0, 0.0, 0.2], [0.0, 0.1, 0.0]], 'widths_px': [20, 10]},
                ],
            }],
        }
        # Legacy specs without construction_method stay completely untouched.
        self.assertIs(srefs.apply_construction_method_defaults(base_spec), base_spec)

        # Method B (SCULPTED_SHEETS) defaults smooth paint-over sheets (relief=0, softer inner lines).
        spec_b = dict(base_spec, construction_method='sculpted_sheets')
        self.assertEqual(runner.validate_hair_spec(spec_b), {'layers': 1, 'locks': 2})
        resolved_b = srefs.apply_construction_method_defaults(spec_b)
        self.assertEqual(resolved_b['construction_method'], 'SCULPTED_SHEETS')
        self.assertTrue(resolved_b['render_turntable_8view'])
        self.assertEqual(resolved_b['material']['outline']['inner_edge_ratio'], 0.25)
        self.assertEqual(resolved_b['layers'][0]['locks'][0]['strand_relief_mm'], 0.0)
        self.assertEqual(resolved_b['layers'][0]['locks'][1]['cross_sections'], 5)

        # Method C (HYBRID_SHEETS) defaults sculpted wave relief on sheets while respecting explicit overrides.
        spec_c = dict(base_spec, construction_method='HYBRID_SHEETS', material={'outline': {'inner_edge_ratio': 0.42}})
        resolved_c = srefs.apply_construction_method_defaults(spec_c)
        self.assertEqual(resolved_c['material']['outline']['inner_edge_ratio'], 0.42)
        self.assertEqual(resolved_c['layers'][0]['locks'][0]['strand_relief_mm'], 1.8)

        # Invalid construction_method rejected cleanly at both spec and scene-program validation layers.
        with self.assertRaises(RefusalError):
            runner.validate_hair_spec(dict(base_spec, construction_method='NOODLE_SOUP'))

        op = {
            'kind': 'stylized_hair_spec',
            'target': None,
            'parameters': {
                'head_object': 'obj:1',
                'cameras': ['obj:2', 'obj:3'],
                'camera_views': ['000', '180'],
                'construction_method': 'SCULPTED_SHEETS',
                'spec_json': json.dumps(base_spec),
            },
        }
        validated = action_catalog.validate_operation(op)
        self.assertEqual(validated['parameters']['construction_method'], 'SCULPTED_SHEETS')
        rules_text = '\n'.join(srefs.build_spec_iteration_rules())
        for token in ('LAYERED_CLUMPS', 'SCULPTED_SHEETS', 'HYBRID_SHEETS', 'paint'):
            self.assertIn(token, rules_text)

    def test_map_extractor_fragment_audit_and_edge_rails_spline3d(self):
        import numpy as np
        from angelo_agent import hair_sculpt_spec_map as smap, hair_sculpt_spec_runner as runner

        # 1. Exact 2D edge rails -> spline_3d center + widths + validation + depth profile
        c_px, w_px, lp, rp = smap.rails_px_to_center_widths(
            [[100, 50], [90, 120], [85, 200]],
            [[130, 50], [122, 120], [95, 200]],
            samples_v=10,
        )
        self.assertEqual(len(c_px), 10)
        self.assertAlmostEqual(w_px[0], 30.0, places=2)
        self.assertEqual(w_px[-1], 0.0)
        spec_r = {
            'head_object': 'Head', 'cameras': {'000': 'Cam0'},
            'layers': [{'name': 'L6_Mid', 'locks': [{'id': 'EdgeLock', 'mode': 'spline_3d', 'view': '000',
                                                     'left_px': [[100, 50], [85, 200]], 'right_px': [[130, 50], [95, 200]]}]}],
        }
        self.assertEqual(runner.validate_hair_spec(spec_r), {'layers': 1, 'locks': 1})
        pf = runner.preflight_spec_widths(spec_r)
        self.assertGreater(pf['L6_Mid']['worst_px'], 20.0)
        lifted = smap.apply_radial_depth_profile([(0.0, -0.10, 0.05), (0.0, -0.10, 0.0)], [0.0, 10.0], (0.0, 0.0, 0.0))
        self.assertAlmostEqual(lifted[0][1], -0.10, places=5)
        self.assertAlmostEqual(lifted[1][1], -0.11, places=5)

        # 2. ID-matte fragment audit catches sideways slicing (Lock B cutting Lock A into 2 pieces!)
        img = np.ones((128, 128, 4), dtype=np.float32)
        # Purple lock (53, 37, 168) runs vertically x=40..58, y=10..110; Green lock (79, 224, 49) slices across y=48..66!
        img[10:110, 40:58, :3] = (53 / 255.0, 37 / 255.0, 168 / 255.0)
        img[48:66, 20:90, :3] = (79 / 255.0, 224 / 255.0, 49 / 255.0)
        legend = {
            'UnderLock': {'layer': 'L6', 'rgb_255': [53, 37, 168]},
            'SlicerLock': {'layer': 'L7', 'rgb_255': [79, 224, 49]},
        }
        frag = smap.audit_id_matte_fragments({'000': img}, legend)
        self.assertEqual(frag['sliced_lock_count'], 1)
        self.assertEqual(frag['sliced_locks'][0]['lock'], 'UnderLock')
        self.assertEqual(frag['sliced_locks'][0]['sliced_by'], 'SlicerLock')
        # Marking allows_crossing moves it to expected_crossings instead of unexpected slice.
        frag_ok = smap.audit_id_matte_fragments({'000': img}, legend, allows_crossing_ids=['UnderLock'])
        self.assertEqual(frag_ok['sliced_lock_count'], 0)
        self.assertEqual(frag_ok['expected_crossing_count'], 1)
        # Auto-detects Blender Standard sRGB-encoded ID renders + separates sculpted_sheet under-shells.
        srgb_u = smap._linear_to_srgb_255([53, 37, 168])
        srgb_s = smap._linear_to_srgb_255([79, 224, 49])
        img_srgb = np.ones((128, 128, 4), dtype=np.float32)
        img_srgb[10:110, 40:58, :3] = tuple(c / 255.0 for c in srgb_u)
        img_srgb[48:66, 20:90, :3] = tuple(c / 255.0 for c in srgb_s)
        frag_srgb = smap.audit_id_matte_fragments({'000': img_srgb}, legend)
        self.assertEqual(frag_srgb['color_space'], 'srgb')
        self.assertEqual(frag_srgb['sliced_lock_count'], 1)
        self.assertEqual(frag_srgb['sliced_locks'][0]['lock'], 'UnderLock')
        frag_shell = smap.audit_id_matte_fragments({'000': img_srgb}, legend, under_shell_ids=['UnderLock'])
        self.assertEqual(frag_shell['sliced_lock_count'], 0)
        self.assertEqual(frag_shell['under_shell_occlusion_count'], 1)

        # 3. Multicolor map extractor segments colored locks & detects T-junction over/under order
        m = np.ones((128, 128, 4), dtype=np.float32)
        m[10:115, 25:48, :3] = (0.95, 0.45, 0.10)  # Continuous orange lock (y=10..115)
        m[30:85, 50:72, :3] = (0.15, 0.85, 0.25)   # Terminating green neighbor (y=30..85, 2px ink gap)
        m[10:115, 48:50, :3] = (0.02, 0.02, 0.02)  # Dark ink border
        ext = smap.extract_map_lock_guides(m, min_area_px=100, samples=8)
        self.assertEqual(ext['region_count'], 2)
        self.assertTrue(any(e['over'] == 'map_lock_00' and e['under'] == 'map_lock_01' for e in ext['overlap_edges']))

    def test_anime_comb_hair_shader_config_is_character_agnostic(self):
        from angelo_agent import hair_sculpt_spec_shader as sshader

        # Legacy strand_uv preserves low emission default & zero AO unless opted in.
        leg = sshader.parse_anime_hair_shader_cfg({'highlight_mode': 'strand_uv', 'highlight_emission': 0.24})
        self.assertEqual(leg['mode'], 'strand_uv')
        self.assertAlmostEqual(leg['cel_emission_mix'], 0.24, places=4)
        self.assertEqual(leg['ao_strength'], 0.0)

        # Upgraded anime_comb enables view-consistent cel mix, AO, fibers & auto-interpolates any hair color!
        blonde = sshader.parse_anime_hair_shader_cfg({
            'highlight_mode': 'anime_comb',
            'base_rgb': [0.55, 0.42, 0.14],
            'shadow_rgb': [0.28, 0.19, 0.06],
            'highlight_rgb': [0.95, 0.86, 0.52],
        })
        self.assertEqual(blonde['mode'], 'anime_comb')
        self.assertGreaterEqual(blonde['cel_emission_mix'], 0.70)
        self.assertGreater(blonde['ao_strength'], 0.5)
        self.assertGreater(blonde['fiber_strength'], 0.1)
        # Secondary highlight automatically lies strictly between base_rgb and highlight_rgb for any hair color
        for ch in range(3):
            self.assertGreater(blonde['secondary_highlight_rgb'][ch], blonde['base_rgb'][ch])
            self.assertLess(blonde['secondary_highlight_rgb'][ch], blonde['highlight_rgb'][ch])

    def test_map_structure_fidelity_catches_one_side_slab_and_asymmetry(self):
        import numpy as np
        from angelo_agent import hair_sculpt_spec_map as smap

        # Character-agnostic reference map: 3 locks on Left half (x=8..62) AND 3 locks on Right half (x=66..120).
        ref = np.ones((128, 128, 4), dtype=np.float32)
        cols_ref = [(0.95, 0.15, 0.15), (0.15, 0.90, 0.25), (0.15, 0.45, 0.95),
                    (0.95, 0.75, 0.10), (0.85, 0.15, 0.90), (0.10, 0.85, 0.85)]
        xs = [(8, 25), (27, 44), (46, 63), (65, 82), (84, 101), (103, 120)]
        for (x0, x1), c in zip(xs, cols_ref):
            ref[14:114, x0:x1, :3] = c

        # Case 1 (one-side fix!): Left has 3 touching distinct locks, Right is ONE giant slab swallowing 3 ref locks!
        built_asym = np.ones((128, 128, 4), dtype=np.float32)
        leg_cols = {'L1': [220, 40, 40], 'L2': [40, 210, 60], 'L3': [40, 90, 220],
                    'R_Slab': [220, 170, 40], 'R2': [190, 40, 210], 'R3': [40, 200, 200]}
        legend = {k: {'layer': 'L6', 'mode': 'spline_3d', 'rgb_255': v} for k, v in leg_cols.items()}
        touch_xs = [(8, 26), (26, 45), (45, 64), (64, 83), (83, 102), (102, 120)]
        for k, (x0, x1) in zip(('L1', 'L2', 'L3'), touch_xs[:3]):
            built_asym[14:114, x0:x1, :3] = tuple(c / 255.0 for c in leg_cols[k])
        built_asym[14:114, 64:120, :3] = tuple(c / 255.0 for c in leg_cols['R_Slab'])

        res_bad = smap.audit_map_structure_fidelity({'000': built_asym}, {'000': ref}, legend, min_ref_region_px=800, edge_tol_px=6)
        v0 = res_bad['per_view']['000']
        self.assertGreaterEqual(res_bad['total_slab_merges'], 1)
        self.assertEqual(v0['slab_merges'][0]['built_lock'], 'R_Slab')
        self.assertEqual(v0['slab_merges'][0]['half'], 'right')
        self.assertEqual(v0['slab_merges'][0]['swallowed_ref_count'], 3)
        self.assertGreater(v0['left_boundary_recall'], v0['right_boundary_recall'] + 0.4)
        self.assertGreater(res_bad['worst_asymmetry_gap'], 0.4)

        # Case 2 (both sides properly articulated!): 0 slab merges & symmetric high boundary recall!
        built_sym = built_asym.copy()
        for k, (x0, x1) in zip(('R_Slab', 'R2', 'R3'), touch_xs[3:]):
            built_sym[14:114, x0:x1, :3] = tuple(c / 255.0 for c in leg_cols[k])
        res_ok = smap.audit_map_structure_fidelity({'000': built_sym}, {'000': ref}, legend, min_ref_region_px=800, edge_tol_px=6)
        self.assertEqual(res_ok['total_slab_merges'], 0)
        self.assertLess(res_ok['worst_asymmetry_gap'], 0.15)
        self.assertGreater(res_ok['mean_boundary_recall'], 0.85)

    def test_cross_view_clump_pairing_and_nb3_clump_map_model_selector(self):
        from angelo_agent import hair_sculpt_spec_map as smap, hair_sculpt_spec_refs as srefs

        # 1. Cross-view RGB pairing matches Front/Back clumps to orthogonal Side profiles & computes topological ranks
        guides = {
            '000': {
                'regions': [
                    {'id': 'f_over', 'area_px': 2500, 'rgb_255': [238, 41, 57], 'bbox_px': [120, 60, 200, 260],
                     'sweep_deg': -25.0, 'median_width_px': 28.0, 'left_px': [[120, 60], [110, 260]], 'right_px': [[160, 60], [130, 260]], 'center_px': [[140, 60], [120, 260]]},
                    {'id': 'f_under', 'area_px': 2000, 'rgb_255': [226, 165, 35], 'bbox_px': [170, 80, 240, 250],
                     'sweep_deg': -30.0, 'median_width_px': 22.0, 'left_px': [[170, 80], [160, 250]], 'right_px': [[200, 80], [180, 250]], 'center_px': [[185, 80], [170, 250]]},
                ],
                'overlap_edges': [{'over': 'f_over', 'under': 'f_under', 'shared_samples': 40, 'kind': 't_junction'}],
            },
            '270': {
                'regions': [
                    {'id': 'r_hero', 'area_px': 2800, 'rgb_255': [238, 42, 57], 'bbox_px': [310, 62, 365, 258],
                     'sweep_deg': -2.0, 'median_width_px': 34.0, 'left_px': [[310, 62], [312, 258]], 'right_px': [[365, 62], [345, 258]], 'center_px': [[338, 62], [328, 258]]},
                ],
                'overlap_edges': [],
            },
        }
        paired = smap.pair_cross_view_map_locks(guides, max_rgb_dist=20, min_y_overlap=0.5)
        self.assertGreaterEqual(paired['paired_multiview_clumps'], 2)
        f_bp = [b for b in paired['blueprints'] if b['ref_id'] == 'f_over'][0]
        self.assertEqual(f_bp['side_view'], '270')
        self.assertEqual(f_bp['side_ref_id'], 'r_hero')
        self.assertEqual(f_bp['suggested_layer_rank'], 1)
        self.assertEqual(f_bp['over_neighbors'], ['f_under'])

        # 2. Clump-map model selector prefers Nano Banana 3 8K edit_mode when connected
        conns = [
            {'id': 'oai', 'mode': 'openai_images_api', 'models': ['gpt-image-2.5-sunburst'], 'state': 'ready'},
            {'id': 'gem', 'mode': 'gemini_images_api', 'models': ['gemini-nano-banana-3', 'gemini-3-pro-image'], 'state': 'ready'},
        ]
        sel = srefs.select_clump_map_image_model(conns)
        self.assertEqual(sel['model'], 'gemini-nano-banana-3')
        self.assertEqual(sel['resolution'], '8K')
        self.assertTrue(sel['edit_mode'])
        self.assertIn('PIXEL-LOCKED', srefs.build_clump_color_id_edit_prompt('Heroine'))

    def test_centripetal_pchip_fairing_and_silhouette_smoothness_gate(self):
        from angelo_agent import (
            hair_sculpt_spec_refs as srefs,
            hair_sculpt_spec_smooth as ssmooth,
            hair_sculpt_spec_spline3d as s3d,
        )

        # 1. Centripetal Catmull-Rom + curvature-adaptive resampling tames unevenly spaced curly wisp points
        uneven_hook = [
            (0.0, 0.0, 0.14), (0.01, 0.0, 0.10), (0.02, 0.0, 0.04),
            (0.022, 0.002, 0.004), (0.018, 0.004, 0.0), (0.010, 0.005, 0.006),
        ]
        pts_smooth = s3d.catmull_rom_3d(uneven_hook, samples=22, curvature_adapt=0.6)
        turns_smooth = ssmooth.polyline_turn_angles_deg(pts_smooth)
        self.assertEqual(len(pts_smooth), 22)
        self.assertLess(max(turns_smooth), 34.0)

        # 2. Monotone PCHIP scalar profile is C1 smooth and never overshoots control-point bounds
        zig_depths = [-1.5, 4.5, -1.5, 4.5]
        pchip_vals = s3d.sample_scalar_profile(zig_depths, 25, smooth_pchip=True)
        self.assertGreaterEqual(min(pchip_vals), min(zig_depths) - 1e-6)
        self.assertLessEqual(max(pchip_vals), max(zig_depths) + 1e-6)
        # Slope reverses smoothly (no sharp 1-step spike at knot)
        diffs = [pchip_vals[i + 1] - pchip_vals[i] for i in range(len(pchip_vals) - 1)]
        second_diffs = [abs(diffs[i + 1] - diffs[i]) for i in range(len(diffs) - 1)]
        self.assertLess(max(second_diffs), 0.75)

        # 2b. Taubin curve fairing eliminates corrugated alternating micro-wiggles while keeping endpoints exact
        corrugated = [(0.003 * (1 if i % 2 else -1), 0.0, 0.14 - 0.01 * i) for i in range(15)]
        smoothed_t = ssmooth.smooth_polyline_taubin(corrugated, passes=10)
        self.assertEqual(smoothed_t[0], corrugated[0])
        self.assertEqual(smoothed_t[-1], corrugated[-1])
        self.assertLess(max(ssmooth.polyline_turn_angles_deg(smoothed_t)), 0.35 * max(ssmooth.polyline_turn_angles_deg(corrugated)))

        # 3. Selective fairing smooths a 100-deg noisy corner while leaving an already-smooth arc untouched
        kinky = [(0.0, 0.0, 0.10), (0.0, 0.0, 0.06), (0.0, 0.0, 0.02), (0.002, 0.0, 0.0), (0.006, 0.0, 0.012), (0.014, 0.0, 0.026)]
        faired = ssmooth.fair_polyline_3d(kinky, max_turn_deg=26.0)
        self.assertEqual(faired[0], kinky[0])
        self.assertEqual(faired[-1], kinky[-1])
        self.assertLessEqual(max(ssmooth.polyline_turn_angles_deg(faired)), 27.0)

        gentle = [(0.0, 0.0, 0.10 - 0.02 * i) for i in range(6)]
        self.assertEqual(ssmooth.fair_polyline_3d(gentle, max_turn_deg=26.0), gentle)

        # 4. Whole-lock silhouette smoothness audit + Gate #10 catch a lower-half wisp kink and pass smooth wisps
        bad_rings = {
            'Outer Wisp L': {
                'layer': 'L8_OuterAiryWisps',
                'center': kinky,
                'left': [(p[0] - 0.003, p[1], p[2]) for p in kinky],
                'right': [(p[0] + 0.003, p[1], p[2]) for p in kinky],
            }
        }
        sm_bad = ssmooth.audit_rings_curvature_smoothness(bad_rings)
        self.assertEqual(sm_bad['kink_lock_count'], 1)
        self.assertGreater(sm_bad['worst_ctr_bend_deg'], 80.0)
        gate_bad = srefs.evaluate_spec_hard_gates({'silhouette_smoothness': sm_bad})
        self.assertFalse(gate_bad['passed'])
        self.assertEqual(gate_bad['checked_gates'], 10)
        self.assertTrue(any('silhouette_kink_locks' in f for f in gate_bad['failures']))

        good_rings = {
            'Outer Wisp L': {
                'layer': 'L8_OuterAiryWisps',
                'center': faired,
                'left': [(p[0] - 0.003, p[1], p[2]) for p in faired],
                'right': [(p[0] + 0.003, p[1], p[2]) for p in faired],
            }
        }
        sm_ok = ssmooth.audit_rings_curvature_smoothness(good_rings)
        self.assertEqual(sm_ok['kink_lock_count'], 0)
        gate_ok = srefs.evaluate_spec_hard_gates({'silhouette_smoothness': sm_ok})
        self.assertTrue(gate_ok['passed'])

    def test_starter_spec_compiler_palette_topology_and_scrunchie_manifold(self):
        import numpy as np
        from angelo_agent import hair_sculpt_spec_compile as scomp, hair_sculpt_spec_runner as runner

        # 1. Hair mask works on bright silver hair (lum > 0.65) AND excludes neutral grey scrunchie (#808080)
        bare = np.ones((128, 128, 4), dtype=np.float32)
        bare[28:116, 40:88, :3] = (0.86, 0.72, 0.64)  # Bare head skin
        orig_silver = bare.copy()
        orig_silver[12:70, 28:100, :3] = (0.74, 0.72, 0.74)  # Bright silver-ash short hair!
        m_silver = scomp.extract_orig_hair_mask(orig_silver, bare_rgba=bare)
        self.assertGreater(int(m_silver[14:35, 34:94].sum()), 600)
        self.assertEqual(int(m_silver[90:110, 50:78].sum()), 0)

        pal_silver = scomp.sample_hair_palette_from_plates({'000': orig_silver}, bare_rgbas={'000': bare})
        self.assertEqual(pal_silver['highlight_mode'], 'anime_comb')
        self.assertGreater(pal_silver['base_rgb'][0], 0.40)  # Bright silver linear RGB
        self.assertLess(pal_silver['shadow_rgb'][0], pal_silver['base_rgb'][0])

        # 2. Ponytail map with neutral grey tie (#808080) + rear ponytail locks -> detected & compiled cleanly
        map_000 = np.ones((128, 128, 4), dtype=np.float32)
        map_000[28:116, 40:88, :3] = (0.78, 0.78, 0.78)  # Grey bare head
        map_000[14:64, 30:56, :3] = (0.95, 0.15, 0.15)   # Red left bang
        map_000[14:64, 60:92, :3] = (0.15, 0.85, 0.25)   # Green right bang
        map_090 = np.ones((128, 128, 4), dtype=np.float32)
        map_090[28:116, 30:78, :3] = (0.78, 0.78, 0.78)  # Grey bare profile
        map_090[16:34, 70:84, :3] = (0.50, 0.50, 0.50)   # Neutral grey scrunchie!
        map_090[16:64, 24:50, :3] = (0.95, 0.15, 0.15)   # Red matching bang
        map_090[18:106, 86:118, :3] = (0.92, 0.20, 0.70) # Pink ponytail cascade behind skull!
        orig_pony = bare.copy()
        orig_pony[14:106, 24:118, :3] = (0.36, 0.22, 0.16)
        m_pony = scomp.extract_orig_hair_mask(orig_pony, bare_rgba=bare, map_rgba=map_090)
        self.assertEqual(int(m_pony[22:28, 74:80].sum()), 0)  # Scrunchie excluded from hair mask!
        self.assertGreater(int(m_pony[30:96, 90:114].sum()), 800)

        topo = scomp.detect_hair_topology({'000': orig_pony, '090': orig_pony}, {'000': bare, '090': bare}, {'000': map_000, '090': map_090})
        self.assertTrue(topo['is_ponytail'])
        self.assertEqual(topo['kind'], 'ponytail')

        # 3. Scrunchie mesh is strictly closed 2-manifold (every undirected edge shared by 2 faces)
        sc = scomp.build_scrunchie_mesh_data((0.0, 0.09, 1.62), (0.0, 0.7, 0.7), seg_u=24, seg_v=8)
        self.assertEqual(len(sc['faces']), len(sc['face_uvs']))
        edge_cnt = {}
        for f in sc['faces']:
            for a, b in zip(f, f[1:] + f[:1]):
                k = (min(a, b), max(a, b))
                edge_cnt[k] = edge_cnt.get(k, 0) + 1
        self.assertTrue(all(v == 2 for v in edge_cnt.values()))

        # 4. Compiled starter spec validates cleanly with head-relative Z=1.60 and smooth_curve=True
        hf = {'center': [0.0, -0.02, 1.60], 'radii': [0.08, 0.095, 0.11]}
        spec = scomp.compile_starter_spec_from_maps(
            {'000': map_000, '090': map_090},
            source_blend='Char.blend', output_blend='Out.blend', head_object='Head',
            anatomy_colliders=['Head'], cameras={'000': 'Cam0', '090': 'Cam90'},
            head_frame=hf, orig_rgbas={'000': orig_pony, '090': orig_pony},
            bare_rgbas={'000': bare, '090': bare}, max_tris=12000, img_w=128, img_h=128, min_area_px=120,
        )
        res = runner.validate_hair_spec(spec)
        self.assertGreaterEqual(res['locks'], 2)
        self.assertAlmostEqual(spec['scalp_cap']['hairline_front_z'], 1.60 + 0.11 * 0.44, places=3)
        self.assertTrue(spec.get('tie_anchors'))
        self.assertTrue(all(lk.get('smooth_curve') for lay in spec['layers'] for lk in lay['locks']))

    def test_spline3d_smooth_crown_flick_and_swept_hairline_no_edge_flip(self):
        import math
        from angelo_agent import hair_sculpt_spec_smooth as ssmooth, hair_sculpt_spec_spline3d as s3d

        # 1. Wide (34 mm) curved crown ribbon crossing rad_len 0.10..0.55 must have silky edges (no frame snap or V-notch)
        rc = (0.0, 0.0, 0.0)
        crown_ctrl = [
            (0.008, 0.005, 0.102),
            (0.028, 0.012, 0.104),
            (0.056, 0.010, 0.096),
            (0.082, -0.008, 0.074),
            (0.098, -0.032, 0.042),
            (0.106, -0.056, 0.012),
        ]
        spine = s3d.catmull_rom_3d(crown_ctrl, samples=16, curvature_adapt=0.45)
        ws = [w * 0.001 for w in s3d.sample_scalar_profile([14.0, 34.0, 34.0, 26.0, 12.0, 0.0], 16, tip_zero=True, smooth_pchip=True)]
        left_3d, ctr_3d, right_3d = s3d.build_spline_3d_rails(spine, ws, ref_center=rc, smooth_pchip=True)
        sm = ssmooth.audit_rings_curvature_smoothness({
            'GenericCrownFlick': {'layer': 'L6', 'center': ctr_3d, 'left': left_3d, 'right': right_3d}
        })
        self.assertEqual(sm['kink_lock_count'], 0)
        self.assertLess(sm['worst_edge_bend_deg'], 34.0)

        # 2. Symmetrical swept-back temple gathers must NEVER flip edge-on even with near-collinear root_u_dir
        for sgn in (-1.0, 1.0):
            sweep_ctrl = [
                (sgn * 0.078, -0.064, 0.028 + 0.004 * k)
                if k == 0 else (
                    sgn * (0.078 + 0.014 * math.sin(math.pi * k / 11.0) - 0.060 * (k / 11.0) ** 1.7),
                    -0.064 + 0.092 * (k / 11.0),
                    0.028 + 0.058 * (k / 11.0),
                )
                for k in range(12)
            ]
            w_sweep = [w * 0.001 for w in s3d.sample_scalar_profile([10.0, 34.0, 34.0, 26.0, 8.0, 0.0], 12, tip_zero=True, smooth_pchip=True)]
            l_s, c_s, r_s = s3d.build_spline_3d_rails(
                sweep_ctrl, w_sweep, ref_center=rc,
                root_u_dir=(sgn * -0.22, -0.97, 0.0), root_blend_v=0.28, smooth_pchip=True,
            )
            # Mid-temple ring (ring 3): width lies mostly in Z (flat on temple), NOT protruding sideways in X!
            dx_mm = abs(l_s[3][0] - r_s[3][0]) * 1000.0
            dz_mm = abs(l_s[3][2] - r_s[3][2]) * 1000.0
            self.assertLess(dx_mm, 14.0)
            self.assertGreater(dz_mm, 20.0)
            self.assertGreater(dz_mm, dx_mm * 1.6)
            max_abs_x = max(max(abs(p[0]) for p in rail) for rail in (l_s, c_s, r_s))
            self.assertLess(max_abs_x, 0.098)


if __name__ == '__main__':
    unittest.main()
