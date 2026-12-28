# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Comprehensive Host Unit Tests for Angelo v4.0.0 Wave 3 (12 Studios + Vertex-ID Conform Guard + Shared Math)."""

import suite_isolation  # noqa: F401

from fractions import Fraction
import importlib
import json
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    np = None
    HAS_NUMPY = False

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_v400_registry as v400_reg,
    agent_catalog_data_v400 as cat_v400,
    agent_catalog_examples as cat_ex,
    char_conform_guard as cguard,
    char_conform_spec as cspec,
    shader_emit_unreal as ue_emit,
    studio_command_palette as pal,
)
from angelo_agent.studios._shared import (  # noqa: E402
    curve_frames,
    fingerprint,
    ransac_plane,
    robust,
    voxel_grid,
)
from angelo_agent.studios.bake_skew_cage import solver as bake_solver  # noqa: E402
from angelo_agent.studios.cad_sketcher import solver as cad_solver  # noqa: E402
from angelo_agent.studios.lookdev_turntable import solver as look_solver  # noqa: E402
from angelo_agent.studios.roads_facades import solver as road_solver  # noqa: E402
from angelo_agent.studios.storyboard_previs import solver as sb_solver  # noqa: E402
from angelo_agent.studios.vehicle_mech_rig import solver as veh_solver  # noqa: E402
from angelo_agent.studios.vram_relink import solver as vram_solver  # noqa: E402
if HAS_NUMPY:
    from angelo_agent.studios.botanical_growth import solver as bot_solver  # noqa: E402
    from angelo_agent.studios.gsplat_studio import solver as gs_solver  # noqa: E402
    from angelo_agent.studios.lidar_scan import solver as lidar_solver  # noqa: E402
    from angelo_agent.studios.vfx_matchmove import solver as vfx_solver  # noqa: E402
else:
    bot_solver = gs_solver = lidar_solver = vfx_solver = None
from angelo_agent.ui_shell.registry import default_registry  # noqa: E402

WAVE3_KINDS = (
    "vfx_matchmove_ops",
    "bake_skew_cage_ops",
    "cad_sketcher_ops",
    "vehicle_mech_rig_ops",
    "vram_relink_ops",
    "botanical_growth_ops",
    "roads_facades_ops",
    "storyboard_previs_ops",
    "lidar_scan_ops",
    "lookdev_turntable_ops",
    "shader_translate_ops",
    "gsplat_studio_ops",
)


class SharedMathFoundationTests(unittest.TestCase):
    @unittest.skipUnless(HAS_NUMPY, "requires numpy")
    def test_robust_huber_tukey_gnc_and_gric(self):
        self.assertEqual(robust.huber_weight(0.5, 1.0), 1.0)
        self.assertAlmostEqual(robust.huber_weight(2.0, 1.0), 0.5)
        self.assertEqual(robust.tukey_weight(5.0, 4.0), 0.0)
        self.assertGreater(robust.tukey_weight(1.0, 4.0), 0.8)
        self.assertEqual(robust.gnc_weight(0.1, 1.0, 10.0), 1.0)
        # Outliers suppressed by GNC-IRLS linear fit
        rng = np.random.default_rng(7)
        xs = np.linspace(0.0, 10.0, 30)
        A = np.column_stack([xs, np.ones_like(xs)])
        b = 2.0 * xs + 1.0 + rng.normal(0.0, 0.02, size=len(xs))
        b[0] += 50.0
        b[-1] -= 60.0
        coef, w = robust.gnc_irls_linear_np(A, b, sigma=0.2)
        self.assertAlmostEqual(float(coef[0]), 2.0, places=1)
        self.assertAlmostEqual(float(coef[1]), 1.0, places=1)
        self.assertEqual(float(w[0]), 0.0)
        self.assertEqual(float(w[-1]), 0.0)

    @unittest.skipUnless(HAS_NUMPY, "requires numpy")
    def test_ransac_plane_and_2d_component_splitting(self):
        rng = np.random.default_rng(42)
        # Two disjoint coplanar walls at y = 0: x in [0, 3] and x in [10, 13]
        w1 = np.column_stack([rng.uniform(0, 3, 120), np.zeros(120), rng.uniform(0, 3, 120)])
        w2 = np.column_stack([rng.uniform(10, 13, 120), np.zeros(120), rng.uniform(0, 3, 120)])
        floor = np.column_stack([rng.uniform(0, 5, 150), rng.uniform(0, 5, 150), np.zeros(150)])
        pts = np.vstack([w1, w2, floor])
        planes = ransac_plane.extract_multi_planes_np(pts, max_planes=6, dist_thresh_m=0.05, min_inliers=30, min_area_m2=0.5, seed=7)
        classes = [p["class"] for p in planes]
        self.assertIn("FLOOR", classes)
        walls = [p for p in planes if p["class"] == "WALL"]
        self.assertGreaterEqual(len(walls), 2)
        # Verify refitted component corners have ZERO multi-component offset (x in [0,3] and [10,13])
        xs_ranges = sorted((min(c[0] for c in w["corners"]), max(c[0] for c in w["corners"])) for w in walls[:2])
        self.assertLess(abs(xs_ranges[0][0] - 0.0), 0.4)
        self.assertLess(abs(xs_ranges[0][1] - 3.0), 0.4)
        self.assertLess(abs(xs_ranges[1][0] - 10.0), 0.4)
        self.assertLess(abs(xs_ranges[1][1] - 13.0), 0.4)

    def test_curve_frames_rmf_and_cusp_detection(self):
        # S-curve with inflection point should keep RMF normal pointing +Z without flipping
        pts = [(t, math.sin(t * 0.5), 0.0) for t in (4.0 * math.pi * i / 39.0 for i in range(40))]
        res, _s, length = curve_frames.resample_polyline_arc_length(pts, count=40)
        self.assertGreater(length, 12.0)
        frames = curve_frames.compute_rmf_frames(res)
        self.assertTrue(all(n[2] > 0.9 for _t, n, _b in frames))
        # Closed 3D loop holonomy twist closure aligns first & last frame normals
        loop = [(math.cos(a), math.sin(a), 0.3 * math.sin(2.0 * a)) for a in (2.0 * math.pi * i / 32.0 for i in range(32))]
        loop.append(loop[0])
        cframes = curve_frames.compute_rmf_frames(loop, closed=True)
        n0, n1 = cframes[0][1], cframes[-1][1]
        self.assertGreater(n0[0] * n1[0] + n0[1] * n1[1] + n0[2] * n1[2], 0.95)
        tight = [(math.cos(a) * 1.5, math.sin(a) * 1.5, 0.0) for a in (math.pi * i / 19.0 for i in range(20))]
        cusp = curve_frames.check_ribbon_cusp(tight, half_width_m=2.0)
        self.assertTrue(cusp["has_cusp"])

    @unittest.skipUnless(HAS_NUMPY, "requires numpy")
    def test_voxel_grid_downsample_and_sor(self):
        rng = np.random.default_rng(7)
        cluster = rng.normal(0.0, 0.15, size=(300, 3))
        floaters = np.array([[10.0, 10.0, 10.0], [-12.0, 8.0, 5.0], [1e6, -9.0, 4.0]])
        pts = np.vstack([cluster, floaters])
        ds, _, _ = voxel_grid.voxel_downsample_np(pts, voxel_size=0.1)
        self.assertLess(len(ds), len(pts))
        keep, _nb, _thr = voxel_grid.voxel_sor_mask_np(pts, voxel_size=0.15, min_neighbors=3)
        self.assertFalse(bool(keep[-1]))
        self.assertFalse(bool(keep[-2]))
        self.assertFalse(bool(keep[-3]))
        self.assertGreater(float(keep[:-3].mean()), 0.85)

    def test_safe_ast_math_and_path_guards(self):
        v = fingerprint.resolve_variable_dag({"w": "50mm", "h": "w * 0.6 + 5mm", "diag": "sqrt(w**2 + h**2)", "s90": "sind(90)", "c180": "cosd(180)"})
        self.assertAlmostEqual(v["w"], 50.0)
        self.assertAlmostEqual(v["h"], 35.0)
        self.assertAlmostEqual(v["diag"], math.hypot(50.0, 35.0), places=4)
        self.assertAlmostEqual(v["s90"], 1.0, places=5)
        self.assertAlmostEqual(v["c180"], -1.0, places=5)
        # Reject code execution, huge exponents & cycles
        with self.assertRaises(ValueError):
            fingerprint.safe_eval_math_expr("__import__('os').system('echo bad')")
        with self.assertRaises(ValueError):
            fingerprint.safe_eval_math_expr("10 ** 1000")
        with self.assertRaises(ValueError):
            fingerprint.resolve_variable_dag({"a": "b + 1", "b": "a + 1"})
        # Reject Windows reserved names, NTFS ADS, control chars & traversal
        for bad in ("../secret.png", "C:/Windows/win.ini", "tex/CON.png", "tex/file.", "tex/foo:ads.png", "tex/a\x00b.png", "tex/a\nb.png", "tex/bad|name.png"):
            with self.assertRaises(ValueError):
                fingerprint.validate_safe_rel_path(bad)
        self.assertEqual(fingerprint.validate_safe_rel_path("textures\\albedo.png"), "textures/albedo.png")


class Wave3StudioSolversTests(unittest.TestCase):
    @unittest.skipUnless(HAS_NUMPY, "requires numpy")
    def test_vfx_matchmove_free_tripod_and_overscan(self):
        # Synthetic 3D points in OpenCV (+X right, +Y down, +Z forward) projected to Blender bottom-left UV (v = 1 - py/H)
        rng = np.random.default_rng(11)
        pts3d = np.column_stack([rng.uniform(-2.0, 2.0, 20), rng.uniform(-1.2, 1.2, 20), rng.uniform(5.0, 9.0, 20)])
        pts3d[0] = np.array([0.0, -1.0, 6.0])  # top of image (Y_cv < 0 -> v > 0.5)
        pts3d[1] = np.array([0.0, 1.0, 6.0])   # bottom of image (Y_cv > 0 -> v < 0.5)
        K = vfx_solver.build_camera_matrix(35.0, 36.0, 1920, 1080)
        tracks = []
        for f in range(1, 7):
            t_cam = np.array([-0.25 * (f - 1), 0.02 * (f - 1), 0.0])
            for tid, X in enumerate(pts3d):
                Xc = X + t_cam
                px = K[0, 0] * (Xc[0] / Xc[2]) + K[0, 2]
                py = K[1, 1] * (Xc[1] / Xc[2]) + K[1, 2]
                tracks.append({"track_id": f"T{tid:02d}", "frame": f, "u": float(px / 1920.0), "v": float(1.0 - py / 1080.0)})
        # Inject one sliding outlier track
        for obs in tracks:
            if obs["track_id"] == "T19" and obs["frame"] >= 3:
                obs["u"] += 0.08 * obs["frame"]
        res = vfx_solver.solve_matchmove_tracks(tracks, width_px=1920, height_px=1080, focal_mm=35.0, mode="FREE")
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "FREE")
        self.assertLess(res["rms_px"], 2.0)
        self.assertTrue(any(q["id"] == "T19" for q in res["quarantined"]))
        # Top-of-frame track T00 (v > 0.5) reconstructs above T01 (v < 0.5) in OpenCV camera Y (Y_cv[T00] < Y_cv[T01])
        self.assertLess(res["bundles"]["T00"][1], res["bundles"]["T01"][1])
        # Radial distortion k1=-0.15 solve with undistortion + distorted BA
        dist_tracks = []
        for f in range(1, 6):
            t_cam = np.array([-0.22 * (f - 1), 0.0, 0.0])
            for tid, X in enumerate(pts3d[:16]):
                Xc = X + t_cam
                xn, yn = Xc[0] / Xc[2], Xc[1] / Xc[2]
                r2 = xn * xn + yn * yn
                rad = 1.0 + (-0.15) * r2
                px = K[0, 0] * (xn * rad) + K[0, 2]
                py = K[1, 1] * (yn * rad) + K[1, 2]
                dist_tracks.append({"track_id": f"D{tid:02d}", "frame": f, "u": float(px / 1920.0), "v": float(1.0 - py / 1080.0)})
        dres = vfx_solver.solve_matchmove_tracks(dist_tracks, width_px=1920, height_px=1080, focal_mm=35.0, k1=-0.15, mode="FREE")
        self.assertTrue(dres["ok"])
        self.assertLess(dres["rms_px"], 1.5)
        # Tripod pure rotation with non-contiguous frames -> GRIC picks TRIPOD cleanly
        t_tracks = []
        for idx_f, f in enumerate((1, 5, 11, 19)):
            ang = 0.05 * idx_f
            R = np.array([[math.cos(ang), 0.0, math.sin(ang)], [0.0, 1.0, 0.0], [-math.sin(ang), 0.0, math.cos(ang)]])
            for tid, X in enumerate(pts3d):
                Xc = R @ X
                px = K[0, 0] * (Xc[0] / Xc[2]) + K[0, 2]
                py = K[1, 1] * (Xc[1] / Xc[2]) + K[1, 2]
                t_tracks.append({"track_id": f"T{tid:02d}", "frame": f, "u": float(px / 1920.0), "v": float(1.0 - py / 1080.0)})
        tres = vfx_solver.solve_matchmove_tracks(t_tracks, width_px=1920, height_px=1080, focal_mm=35.0, mode="AUTO")
        self.assertEqual(tres["mode"], "TRIPOD")
        self.assertEqual(sorted(tres["camera_poses"].keys()), [1, 5, 11, 19])
        # Overscan > 1.0 for barrel distortion
        ov = vfx_solver.compute_overscan_factor(1920, 1080, 28.0, 36.0, k1=-0.12)
        self.assertGreater(ov["overscan_factor"], 1.01)

    @unittest.skipUnless(HAS_NUMPY, "requires numpy")
    def test_bake_skew_cage_matcher_and_corner_rays(self):
        m = bake_solver.match_low_high_names(["Barrel_LOW", "barrel_high_01", "Barrel_High_02.001", "Bolt_lp", "Bolt_hp", "Dup_low", "Dup_lo", "Cafe\u0301_low", "Caf\u00e9_high", "Panel_low_1", "Panel_high_1"])
        self.assertEqual(len(m["pairs"]), 4)
        self.assertEqual(len(m["ambiguous"]), 1)
        # Per-corner ray direction blend at s=0 gives smooth normal, s=1 gives exact face normal
        ns = np.array([[0.70710678, 0.70710678, 0.0], [0.70710678, 0.70710678, 0.0]])
        nf = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
        dirs = bake_solver.compute_corner_skew_directions_np(ns, nf, np.array([1.0, 1.0]))
        self.assertAlmostEqual(float(dirs[0, 0]), 1.0, places=5)
        self.assertAlmostEqual(float(dirs[1, 1]), 1.0, places=5)

    @unittest.skipUnless(HAS_NUMPY, "requires numpy")
    def test_cad_sketcher_constraint_solver_and_svd_dof(self):
        sketch = {
            "variables": {"W": "60mm", "H": "W * 0.5"},
            "points": [
                {"id": "p0", "x_mm": 0.0, "y_mm": 0.0, "fixed": True},
                {"id": "p1", "x_mm": 50.0, "y_mm": 4.0},
                {"id": "p2", "x_mm": 52.0, "y_mm": 25.0},
                {"id": "p3", "x_mm": 2.0, "y_mm": 28.0},
            ],
            "entities": [
                {"id": "l0", "type": "LINE", "p0": "p0", "p1": "p1"},
                {"id": "l1", "type": "LINE", "p0": "p1", "p1": "p2"},
                {"id": "l2", "type": "LINE", "p0": "p2", "p1": "p3"},
                {"id": "l3", "type": "LINE", "p0": "p3", "p1": "p0"},
            ],
            "constraints": [
                {"id": "c0", "type": "HORIZONTAL", "entities": ["l0"]},
                {"id": "c1", "type": "VERTICAL", "entities": ["l1"]},
                {"id": "c2", "type": "HORIZONTAL", "entities": ["l2"]},
                {"id": "c3", "type": "VERTICAL", "entities": ["l3"]},
                {"id": "c4", "type": "DISTANCE", "entities": ["p0", "p1"], "expr": "W"},
                {"id": "c5", "type": "DISTANCE", "entities": ["p1", "p2"], "expr": "H"},
            ],
        }
        res = cad_solver.solve_sketch_2d(sketch)
        self.assertTrue(res["ok"])
        self.assertEqual(res["dof"], 0)
        self.assertLess(res["residual"], 1e-4)
        pmap = {p["id"]: (p["x_mm"], p["y_mm"]) for p in res["sketch"]["points"]}
        self.assertAlmostEqual(pmap["p2"][0], 60.0, places=3)
        self.assertAlmostEqual(pmap["p2"][1], 30.0, places=3)
        # Contradictory distance -> OVER with conflict diagnostic
        sketch["constraints"].append({"id": "c_bad", "type": "DISTANCE", "entities": ["p0", "p1"], "value": 99.0})
        bad = cad_solver.solve_sketch_2d(sketch)
        self.assertEqual(bad["status"], "OVER")
        self.assertTrue(len(bad["conflicts"]) >= 1)

    def test_vehicle_ackermann_spin_and_gear_phase(self):
        det = veh_solver.detect_vehicle_roles([
            {"name": "Car_Chassis", "center": [0, 0, 0.8], "dims": [1.8, 4.2, 1.2]},
            {"name": "Steering_Wheel", "center": [-0.35, 0.4, 1.05], "dims": [0.35, 0.12, 0.35]},
            {"name": "Wheel_FL.001", "center": [-0.8, 1.3, 0.35], "dims": [0.25, 0.7, 0.7]},
            {"name": "Wheel_FR", "center": [0.8, 1.3, 0.35], "dims": [0.25, 0.7, 0.7]},
            {"name": "Wheel_RL", "center": [-0.8, -1.3, 0.35], "dims": [0.25, 0.7, 0.7]},
            {"name": "Wheel_RR", "center": [0.8, -1.3, 0.35], "dims": [0.25, 0.7, 0.7]},
        ])
        self.assertEqual(det["wheel_count"], 4)
        self.assertNotIn("Steering_Wheel", [w.get("name") for w in det["roles"].values() if isinstance(w, dict)])
        self.assertAlmostEqual(det["wheelbase_m"], 2.6, places=2)
        dl, dr, err = veh_solver.ackermann_angles_rad(0.25, 2.6, 1.6)
        self.assertGreater(dl, dr)  # inner left wheel turns sharper than outer right wheel
        self.assertLess(err, 0.1)
        # Signed subframe wheel spin reverses cleanly
        ang = veh_solver.integrate_wheel_spin_subframe([(0, 0, 0), (0, 1, 0), (0, 0, 0)], [(0, 1, 0)] * 3, 0.5)
        self.assertAlmostEqual(ang[1], 2.0, places=5)
        self.assertAlmostEqual(ang[2], 0.0, places=5)
        # Involute gear even vs odd z2: verify a valley midpoint of gear 2 sits at contact angle pi for BOTH!
        for z2 in (40, 41):
            gp = veh_solver.involute_gear_phase_rad(20, z2, 0.0)
            valleys = [math.atan2(math.sin(gp["phase_rad"] + (k + 0.5) * 2.0 * math.pi / z2 - math.pi),
                                  math.cos(gp["phase_rad"] + (k + 0.5) * 2.0 * math.pi / z2 - math.pi)) for k in range(z2)]
            self.assertLess(min(abs(v) for v in valleys), 1e-4)
        g_even = veh_solver.involute_gear_phase_rad(20, 40, 0.0)
        g_odd = veh_solver.involute_gear_phase_rad(20, 41, 0.0)
        self.assertNotAlmostEqual(g_even["phase_rad"], g_odd["phase_rad"], places=3)

    def test_vram_header_reader_and_estimator(self):
        with tempfile.TemporaryDirectory() as td:
            png = Path(td) / "test.png"
            # Minimal valid PNG header with 4096x4096 RGB 8-bit IHDR
            png.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sIIBBBBB", 13, b"IHDR", 4096, 4096, 8, 2, 0, 0, 0))
            hdr = vram_solver.read_image_header_info(png)
            self.assertEqual((hdr["width"], hdr["height"], hdr["channels"]), (4096, 4096, 3))
        # Cycles pads RGB to 4ch -> 64 MB; EEVEE adds 33% mipmaps -> ~85.3 MB
        cyc = vram_solver.estimate_image_vram_mb(4096, 4096, channels=3, bit_depth=8, colorspace="sRGB", engine="CYCLES")
        eev = vram_solver.estimate_image_vram_mb(4096, 4096, channels=3, bit_depth=8, colorspace="sRGB", engine="EEVEE")
        self.assertAlmostEqual(cyc, 64.0, places=2)
        self.assertGreater(eev, 84.0)

    @unittest.skipUnless(HAS_NUMPY, "requires numpy")
    def test_botanical_growth_and_pivot_painter2(self):
        res = bot_solver.grow_botanical_strands(mode="TREE", strand_count=4, steps=20, seed=7)
        self.assertGreaterEqual(res["strand_count"], 4)
        pp2 = bot_solver.encode_pivot_painter2_buffers(res["strands"])
        self.assertEqual(pp2["encoding"], "EXACT_FLOAT16_SAFE")
        self.assertEqual(len(pp2["uv2_centers"]), res["strand_count"])
        # Verify >2048 switches automatically to exact non-subnormal float32 index + power-of-two height
        many = [{"id": f"s{i}", "parent_id": "s0" if i else None, "depth": 1, "points": [[0, 0, 0], [0, 0, 1]]} for i in range(2100)]
        pp2_big = bot_solver.encode_pivot_painter2_buffers(many)
        self.assertEqual(pp2_big["encoding"], "FLOAT32_EXACT_INDEX")
        self.assertEqual(pp2_big["height"] & (pp2_big["height"] - 1), 0)
        self.assertEqual(float(pp2_big["pivot_rgba"][0, 1, 3]), 0.0)
        self.assertEqual(float(pp2_big["pivot_rgba"][0, 0, 3]), 0.0)

    def test_roads_and_railclone_facades(self):
        nodes = [
            {"id": "n0", "position": [-20, 0, 0]}, {"id": "n1", "position": [0, 0, 0]},
            {"id": "n2", "position": [20, 0, 0]}, {"id": "n3", "position": [0, 20, 0]},
        ]
        edges = [
            {"id": "e0", "start": "n0", "end": "n1"},
            {"id": "e1", "start": "n1", "end": "n2"},
            {"id": "e2", "start": "n1", "end": "n3"},
        ]
        net = road_solver.solve_road_network(nodes, edges)
        self.assertEqual(net["intersections"]["T"], 1)
        # Curved uphill road maintains zero banking roll (horizontal cross-sections)
        uphill = road_solver.solve_road_network(
            [{"id": "a", "position": [0, 0, 0]}, {"id": "b", "position": [20, 20, 4]}],
            [{"id": "e0", "start": "a", "end": "b", "waypoints": [[10, 0, 2]]}],
        )
        for _t, _n, right_v in uphill["ribbons"][0]["frames"]:
            self.assertAlmostEqual(float(right_v[2]), 0.0, places=5)
        # RailClone facade inserts FILLER when stretch exceeds tight tolerance
        fac = road_solver.plan_modular_facade_layout([(0, 0), (10.5, 0)], closed=False, floors=3, start_len_m=0.8, repeat_len_m=2.4, end_len_m=0.8, stretch_tol_pct=2.0)
        self.assertGreaterEqual(fac["fillers"], 3)

    def test_storyboard_rational_fps_and_drop_frame_smpte(self):
        rf23976 = sb_solver.rational_fps(24, 1.001)
        self.assertEqual(rf23976, Fraction(24000, 1001))
        self.assertFalse(sb_solver.is_drop_frame_fps(rf23976))
        rf2997 = sb_solver.rational_fps(30, 1.001)
        self.assertTrue(sb_solver.is_drop_frame_fps(rf2997))
        # Frame 1800 in 29.97 DF jumps past :00 and :01 -> 00:01:00;02
        self.assertEqual(sb_solver.format_smpte_timecode(1800, rf2997), "00:01:00;02")
        self.assertEqual(sb_solver.format_smpte_timecode(1800, Fraction(30, 1)), "00:01:00:00")

    @unittest.skipUnless(HAS_NUMPY, "requires numpy")
    def test_lidar_las_float64_georeference_and_e57_pages(self):
        with tempfile.TemporaryDirectory() as td:
            # Build a real binary LAS 1.2 file at UTM northing 4,500,000 m!
            las_p = Path(td) / "utm_tile.las"
            hdr = bytearray(227)
            hdr[0:4] = b"LASF"
            struct.pack_into("<BB", hdr, 24, 1, 2)
            struct.pack_into("<I", hdr, 96, 227)
            hdr[104] = 0
            struct.pack_into("<H", hdr, 105, 20)
            struct.pack_into("<I", hdr, 107, 4)
            struct.pack_into("<ddd", hdr, 131, 0.001, 0.001, 0.001)
            struct.pack_into("<ddd", hdr, 155, 500000.0, 4500000.0, 100.0)
            struct.pack_into("<dddddd", hdr, 179, 500005.0, 500000.0, 4500005.0, 4500000.0, 103.0, 100.0)
            body = bytearray()
            for x, y, z in ((0, 0, 0), (5000, 0, 0), (5000, 5000, 0), (0, 5000, 3000)):
                rec = bytearray(20)
                struct.pack_into("<iii", rec, 0, x, y, z)
                body.extend(rec)
            las_p.write_bytes(bytes(hdr) + bytes(body))
            loaded = lidar_solver.load_lidar_points_float64(las_p)
            self.assertEqual(loaded["points_kept"], 4)
            self.assertEqual(loaded["origin"], [500000.0, 4500000.0, 100.0])
            self.assertLess(loaded["precision_mm"], 0.01)  # sub-millimeter precision (zero UTM float jitter!)
            # Streaming ASCII .xyz reader handles comma/semicolon delimiters and ignores signed normals
            xyz_p = Path(td) / "scan.xyz"
            xyz_p.write_text("# header\n1.0,2.0,3.0,255,128,0\n4.0;5.0;6.0;0;128;255\n7.0 8.0 9.0 -0.5 0.0 0.8\n", encoding="utf-8")
            xyz_hdr = lidar_solver.inspect_lidar_file(xyz_p)
            self.assertEqual(xyz_hdr["format"], "XYZ")
            xyz_data = lidar_solver.load_lidar_points_float64(xyz_p)
            self.assertEqual(xyz_data["points_kept"], 3)
            # E57 XXE entity rejection
            e57_p = Path(td) / "evil.e57"
            xml_evil = b"<?xml version='1.0'?><!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]><e57Root/>"
            e57_hdr = bytearray(48)
            e57_hdr[0:8] = b"ASTM-E57"
            struct.pack_into("<IIQQQQ", e57_hdr, 8, 1, 0, 48 + len(xml_evil) + 4, 48, len(xml_evil), 1024)
            e57_p.write_bytes(bytes(e57_hdr) + xml_evil + b"\x00\x00\x00\x00")
            with self.assertRaises(ValueError):
                lidar_solver.inspect_lidar_file(e57_p)

    def test_lookdev_macbeth_double_tonemap_and_turntable(self):
        self.assertEqual(len(look_solver.MACBETH_24_LINEAR_REC709), 24)
        # Neutral ramp (patches 19..24 -> indices 18..23) is strictly monotonically decreasing in linear luminance
        neutrals = [look_solver.MACBETH_24_LINEAR_REC709[i][1] for i in range(18, 24)]
        for a, b in zip(neutrals, neutrals[1:]):
            self.assertGreater(a, b)
        self.assertAlmostEqual(neutrals[3][0], 0.19, delta=0.03)  # Neutral 5 (~18-20% linear)
        self.assertTrue(look_solver.check_double_tonemap("KODAK_2383", "AgX"))
        self.assertFalse(look_solver.check_double_tonemap("NEUTRAL_ACES", "AgX"))
        sched = look_solver.turntable_schedule(1, 72)
        self.assertEqual(sched["key_end_frame"], 73)
        self.assertEqual(sched["render_end_frame"], 72)
        self.assertAlmostEqual(sched["deg_per_frame"], 5.0)

    def test_shader_translate_ue5_injection_safe(self):
        fake_ir = {
            "uid": "mat_1",
            "name": "Bad'); import os; os.system('pwn'); #",
            "topology_hash": "abc123",
            "parameters": {"base_color": [0.2, 0.4, 0.8], "roughness": 0.35, "metallic": 1.0},
            "nodes": {"n1": {"type": "TEX_NOISE"}},
            "socket_fidelity": {"base_color": "compiled", "roughness": "native"},
        }
        payload = ue_emit.emit_unreal_material_payload(fake_ir)
        self.assertEqual(payload["classification"]["normal_convention"], "DIRECTX_NEG_Y")
        self.assertIn("json.loads(", payload["ue5_python_recipe"])
        self.assertIn("if __name__ == '__main__':", payload["ue5_python_recipe"])
        self.assertIn("set_editor_property", payload["ue5_python_recipe"])
        self.assertIn("save_loaded_asset", payload["ue5_python_recipe"])
        self.assertNotIn("AngeloUE_Noise3(WorldPosCm * 0.01)", payload["code"])
        self.assertIn("AngeloUE_Noise3(WorldPosCm)", payload["code"])
        self.assertIn("return", payload["custom_node_body"])
        # Ensure emitted Python script parses cleanly as valid Python AST with zero code injection!
        import ast
        ast.parse(payload["ue5_python_recipe"])

    @unittest.skipUnless(HAS_NUMPY, "requires numpy")
    def test_gsplat_cleanup_sh0_and_lasso(self):
        srgb_mid = np.array([[0.0, 0.0, 0.0]])  # f_dc=0 -> sRGB 0.5 -> linear ~0.214
        lin = gs_solver.decode_sh0_to_linear_np(srgb_mid)
        self.assertAlmostEqual(float(lin[0, 0]), 0.21404, places=3)
        inside = gs_solver.points_in_polygon_2d_np([(0.5, 0.5), (0.9, 0.9)], [(0.2, 0.2), (0.7, 0.2), (0.7, 0.7), (0.2, 0.7)])
        self.assertEqual(inside.tolist(), [True, False])

    @unittest.skipUnless(HAS_NUMPY, "requires numpy")
    def test_char_conform_kabsch_rigid_recovery(self):
        rng = np.random.default_rng(7)
        P = rng.normal(0.0, 1.0, size=(30, 3))
        ang = 0.7
        R_true = np.array([[math.cos(ang), -math.sin(ang), 0.0], [math.sin(ang), math.cos(ang), 0.0], [0.0, 0.0, 1.0]])
        t_true = np.array([0.3, -0.5, 1.2])
        Q = P @ R_true.T + t_true[None, :]
        R_est, t_est = cguard.kabsch_rigid_transform_np(P, Q)
        self.assertAlmostEqual(float(np.linalg.det(R_est)), 1.0, places=5)
        self.assertLess(float(np.max(np.abs(R_est - R_true))), 1e-6)
        self.assertLess(float(np.max(np.abs(t_est - t_true))), 1e-6)


class Wave3RegistryAndContractParityTests(unittest.TestCase):
    def test_all_12_wave3_kinds_registered_and_host_tabs_capped_at_6(self):
        reg = default_registry()
        # Opus 5.6 XHigh CI gate: every host card must stay at <= 6 tabs and <= 69 floating cards
        for core in reg.core():
            self.assertLessEqual(len(core.tabs), 6, f"Host studio {core.id} exceeded 6-tab ergonomic cap ({len(core.tabs)})")
        self.assertLessEqual(len(list(ADDON.glob("*_card.py"))), 69)

        for kind in WAVE3_KINDS:
            self.assertIn(kind, v400_reg.V400_SCHEMAS)
            self.assertIn(kind, v400_reg.V400_SCENE_KINDS)
            self.assertIn(kind, v400_reg.V400_MUTATIONS)
            self.assertIn(kind, v400_reg.V400_NOTES)
            self.assertIn(kind, cat_ex._MINIMAL_PARAM_OVERRIDES)
            self.assertIn(kind, cat_ex.READ_ONLY_OP_VALUES)
            self.assertIn(kind, cat_v400.V400_ROUTING_HINTS)

        # Character conform REPAIR_PROXY & guard_broken_topology present
        self.assertIn("REPAIR_PROXY", cspec.CONFORM_OPERATIONS)
        self.assertIn("guard_broken_topology", cspec.CHAR_CONFORM_SCHEMAS["character_conform"]["properties"])

        # Cross-DCC palette search resolves new Wave 3 synonyms
        for q, expected in (
            ("syntheyes", "light_mixer"),
            ("fusion 360", "arch_bim_kit"),
            ("railclone", "pro_scene"),
            ("storyboard pro", "takes"),
            ("cloudcompare", "arch_bim_kit"),
        ):
            hits = [c["id"] for c in pal.search_studio_commands(q)]
            self.assertIn(expected, hits, f"Palette search {q!r} missed {expected!r} (got {hits})")

    def test_audit_parity_discovery_rules_mcp_and_host_cards(self):
        from angelo_agent import (
            action_schemas,
            agent_discovery_guides,
            arch_cad_card,
            pro_scene_card,
            system_readiness,
            v30_pipeline_card,
        )
        # 1. Every Wave 3 action name appears within the non-truncated 360-char FEATURE guide snippet
        for kind, query in (
            ("vfx_matchmove_ops", "matchmove"),
            ("lookdev_turntable_ops", "halation"),
            ("storyboard_previs_ops", "storyboard"),
            ("vram_relink_ops", "vram"),
            ("cad_sketcher_ops", "sketcher"),
            ("lidar_scan_ops", "lidar"),
            ("roads_facades_ops", "roads"),
            ("vehicle_mech_rig_ops", "vehicle"),
            ("botanical_growth_ops", "vines"),
            ("bake_skew_cage_ops", "bake_cage"),
            ("shader_translate_ops", "shader_translate"),
            ("gsplat_studio_ops", "gsplat"),
        ):
            res = agent_discovery_guides.search_feature_catalog(query=query, limit=6)
            joined = " ".join(m["agent"] for m in res["matches"])
            self.assertIn(kind, joined, f"scope=FEATURE({query!r}) truncated or missed {kind}")

        # 2. Zero dangling route in roads_facades notes
        self.assertIn("terrain_erosion_sim", v400_reg.V400_NOTES["roads_facades_ops"])
        self.assertIn("terrain_erosion_sim", action_schemas.OPERATION_SCHEMAS)

        # 3. System readiness exposes lidar_laz backend
        comp = system_readiness.components_readiness()
        self.assertIn("lidar_laz", comp["optional_backends"])
        self.assertIsInstance(comp["optional_backends"]["lidar_laz"]["available"], bool)

        # 4. Spec rules reject invalid Wave 3 calls before staging
        rules = v400_reg.v400_spec_rules()
        with self.assertRaises(ValueError):
            rules["vehicle_mech_rig_ops"]({"parameters": {"operation": "BAKE_DRIVE", "frame_start": 10, "frame_end": 5}}, {})
        with self.assertRaises(ValueError):
            rules["shader_translate_ops"]({"parameters": {"operation": "EXPORT_BUNDLE", "output_dir": None}}, {})
        with self.assertRaises(ValueError):
            rules["lidar_scan_ops"]({"parameters": {"operation": "IMPORT", "filepath": None}}, {})
        with self.assertRaises(ValueError):
            rules["vram_relink_ops"]({"parameters": {"operation": "COLLECT_PROJECT", "bundle_dir": None}}, {})

        # 5. Headless server MCP allows LiDAR & 3DGS upload extensions
        import importlib.util
        mcp_spec = importlib.util.spec_from_file_location("angelo_server_mcp", ROOT / "scripts/angelo/angelo_server_mcp.py")
        mcp_mod = importlib.util.module_from_spec(mcp_spec)
        mcp_spec.loader.exec_module(mcp_mod)
        for ext in (".las", ".laz", ".e57", ".xyz", ".pts", ".spz"):
            self.assertIn(ext, mcp_mod._ALLOWED_UPLOAD_EXTS)

        # 6. Pure-Python host card state invariants
        class _DummySrc:
            def snapshot(self):
                return arch_cad_card.Snapshot(cloud_name="Room_LiDAR")
        ac = arch_cad_card.ArchCadCard(_DummySrc())
        ac.tab = "CAD_BIM"
        ac.set_picked_file("/tmp/part.step")
        ac.tab = "SCAN"
        ac.set_picked_file("/tmp/room.las")
        self.assertEqual(ac.file_field.text, "/tmp/part.step")
        self.assertEqual(ac.scan_field.text, "/tmp/room.las")
        self.assertIn("gs_commit", v30_pipeline_card.V30PipelineCard.scene_actions)
        self.assertEqual(v30_pipeline_card.Snapshot(splat_name="Splat01").splat_name, "Splat01")
        self.assertIn("urban_grade", pro_scene_card.ProSceneCard.scene_actions)

    def test_no_numpy_ok_specs_and_emitters(self):
        # Verify all Wave 3 spec.py files + shader_emit_unreal import cleanly without numpy or bpy
        saved_np = sys.modules.get("numpy")
        saved_bpy = sys.modules.get("bpy")
        try:
            sys.modules["numpy"] = None
            sys.modules["bpy"] = None
            for mod_name in (
                "angelo_agent.shader_emit_unreal",
                "angelo_agent.studios._shared.robust",
                "angelo_agent.studios._shared.curve_frames",
                "angelo_agent.studios._shared.fingerprint",
                "angelo_agent.studios.vfx_matchmove.spec",
                "angelo_agent.studios.bake_skew_cage.spec",
                "angelo_agent.studios.cad_sketcher.spec",
                "angelo_agent.studios.vehicle_mech_rig.spec",
                "angelo_agent.studios.vram_relink.spec",
                "angelo_agent.studios.botanical_growth.spec",
                "angelo_agent.studios.roads_facades.spec",
                "angelo_agent.studios.storyboard_previs.spec",
                "angelo_agent.studios.lidar_scan.spec",
                "angelo_agent.studios.lookdev_turntable.spec",
                "angelo_agent.studios.shader_translate.spec",
                "angelo_agent.studios.gsplat_studio.spec",
            ):
                if mod_name in sys.modules:
                    del sys.modules[mod_name]
                importlib.import_module(mod_name)
        finally:
            if saved_np is not None:
                sys.modules["numpy"] = saved_np
            else:
                sys.modules.pop("numpy", None)
            if saved_bpy is not None:
                sys.modules["bpy"] = saved_bpy
            else:
                sys.modules.pop("bpy", None)


if __name__ == "__main__":
    unittest.main()
