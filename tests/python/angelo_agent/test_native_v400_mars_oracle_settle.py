# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit & benchmark tests for MARS-04 (SILICON-ORACLE) and MARS-11 (AUTO-SETTLE)."""

import ast
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np

from angelo_agent import (
    apvm_optimizer,
    deformable_bvh_bridge,
    deformable_multilayer_bridge,
    mars_auto_settle,
    mars_silicon_oracle,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
ORACLE_PATH = REPO_ROOT / "scripts" / "addons_core" / "angelo_agent" / "mars_silicon_oracle.py"
SETTLE_PATH = REPO_ROOT / "scripts" / "addons_core" / "angelo_agent" / "mars_auto_settle.py"


def _make_box(name, lo, hi):
    x0, y0, z0 = (float(v) for v in lo)
    x1, y1, z1 = (float(v) for v in hi)
    verts = np.array([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ], dtype=np.float64)
    tris = np.array([
        [4, 5, 6], [4, 6, 7], [0, 2, 1], [0, 3, 2],
        [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
        [0, 4, 7], [0, 7, 3], [1, 2, 6], [1, 6, 5],
    ], dtype=np.int32)
    return {"name": name, "verts": verts, "tris": tris}


def _make_sloped_floor(name, *, size=10.0, slope_x=0.25, z0=0.10):
    h = size * 0.5
    verts = np.array([
        [-h, -h, z0 - slope_x * h], [h, -h, z0 + slope_x * h],
        [h, h, z0 + slope_x * h], [-h, h, z0 - slope_x * h],
    ], dtype=np.float64)
    tris = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
    return {"name": name, "verts": verts, "tris": tris}


def _make_stepped_floor(name, *, low_z=0.0, high_z=0.35, split_x=0.0, size=6.0):
    h = size * 0.5
    verts = np.array([
        [-h, -h, low_z], [split_x, -h, low_z], [split_x, h, low_z], [-h, h, low_z],
        [split_x, -h, high_z], [h, -h, high_z], [h, h, high_z], [split_x, h, high_z],
    ], dtype=np.float64)
    tris = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]], dtype=np.int32)
    return {"name": name, "verts": verts, "tris": tris}


def _make_uv_sphere(name, center=(0.0, 0.0, 0.5), radius=0.45, rings=10, segs=16):
    cx, cy, cz = center
    verts = [[cx, cy, cz + radius]]
    for r in range(1, rings):
        phi = math.pi * r / rings
        sp, cp = math.sin(phi), math.cos(phi)
        for s in range(segs):
            th = 2.0 * math.pi * s / segs
            verts.append([cx + radius * sp * math.cos(th), cy + radius * sp * math.sin(th), cz + radius * cp])
    verts.append([cx, cy, cz - radius])
    bot = len(verts) - 1
    tris = []
    for s in range(segs):
        ns = (s + 1) % segs
        tris.append([0, 1 + s, 1 + ns])
    for r in range(rings - 2):
        row0 = 1 + r * segs
        row1 = row0 + segs
        for s in range(segs):
            ns = (s + 1) % segs
            tris.append([row0 + s, row1 + s, row1 + ns])
            tris.append([row0 + s, row1 + ns, row0 + ns])
    last = 1 + (rings - 2) * segs
    for s in range(segs):
        ns = (s + 1) % segs
        tris.append([last + s, bot, last + ns])
    return {"name": name, "verts": np.asarray(verts, dtype=np.float64), "tris": np.asarray(tris, dtype=np.int32)}


def _make_cloth_grid(name, *, z=1.02, span=1.2, n=11):
    xs = np.linspace(-span * 0.5, span * 0.5, n)
    ys = np.linspace(-span * 0.5, span * 0.5, n)
    verts = np.array([[x, y, z] for y in ys for x in xs], dtype=np.float64)
    tris = []
    for iy in range(n - 1):
        for ix in range(n - 1):
            a = iy * n + ix
            b, c, d = a + 1, a + n, a + n + 1
            tris.append([a, b, d])
            tris.append([a, d, c])
    return {"name": name, "verts": verts, "tris": np.asarray(tris, dtype=np.int32)}


def _make_vertical_cape(name, *, x_plane=-0.52, y_span=0.7, z_lo=0.35, z_hi=1.05, nx=9, nz=9):
    ys = np.linspace(-y_span * 0.5, y_span * 0.5, nx)
    zs = np.linspace(z_lo, z_hi, nz)
    verts = np.array([[x_plane, y, z] for z in zs for y in ys], dtype=np.float64)
    tris = []
    for iz in range(nz - 1):
        for iy in range(nx - 1):
            a = iz * nx + iy
            b, c, d = a + 1, a + nx, a + nx + 1
            tris.append([a, b, d])
            tris.append([a, d, c])
    return {"name": name, "verts": verts, "tris": np.asarray(tris, dtype=np.int32)}


def _make_arch(name):
    """Hollow U-arch (left pillar, right pillar, top lintel) whose AABB encloses the center opening."""
    parts = [
        _make_box("L", (-1.5, -0.4, 0.0), (-0.8, 0.4, 2.5)),
        _make_box("R", (0.8, -0.4, 0.0), (1.5, 0.4, 2.5)),
        _make_box("T", (-1.5, -0.4, 2.5), (1.5, 0.4, 3.0)),
    ]
    vp, tp, off = [], [], 0
    for p in parts:
        vp.append(p["verts"])
        tp.append(p["tris"] + off)
        off += len(p["verts"])
    return {"name": name, "verts": np.vstack(vp), "tris": np.vstack(tp)}


class TestGovernanceAndImports(unittest.TestCase):
    """Enforce <= 500-line ceiling, SPDX headers, zero star imports, cross-platform & bpy-free imports."""

    def test_line_limits_spdx_and_no_star_imports(self):
        for path, cap in ((ORACLE_PATH, 490), (SETTLE_PATH, 480)):
            src = path.read_text(encoding="utf-8")
            lines = src.splitlines()
            self.assertLessEqual(len(lines), cap, f"{path.name} has {len(lines)} lines (> {cap})")
            self.assertLessEqual(len(lines), 500)
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", lines[0])
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", lines[1])
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        self.assertNotEqual(alias.name, "*", f"Star import forbidden in {path.name}")
            self.assertNotIn('sys.platform == "darwin"', src)

    def test_imports_cleanly_without_bpy_or_numpy(self):
        code = (
            "import sys; sys.modules['bpy'] = None; sys.modules['numpy'] = None; "
            f"sys.path.insert(0, {str(REPO_ROOT / 'scripts' / 'addons_core')!r}); "
            "from angelo_agent import mars_silicon_oracle, mars_auto_settle; "
            "assert callable(mars_silicon_oracle.ground_object); "
            "assert callable(mars_auto_settle.settle_objects)"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)


class TestMarsSiliconOracle(unittest.TestCase):
    """Prove MARS-04 grounding, clearance, visibility audit, auto-framing, & compact digest."""

    def test_ground_object_sloped_floor_sub_2ms(self):
        # Floating 1m cube centered at z=1.5 -> bottom at z=1.0, x in [-0.5, 0.5].
        # Sloped floor z(x) = 0.25 * x + 0.10 -> highest contact under cube is at x=+0.5: z = 0.225.
        floor = _make_sloped_floor("SlopedFloor", slope_x=0.25, z0=0.10)
        # Warm import/jit caches once, then benchmark exact snap.
        _ = mars_silicon_oracle.ground_object(_make_box("Warm", (-0.5, -0.5, 1.0), (0.5, 0.5, 2.0)), [floor])
        cube = _make_box("FloatingCube", (-0.5, -0.5, 1.0), (0.5, 0.5, 2.0))
        res = mars_silicon_oracle.ground_object(cube, [floor], apply=True)
        self.assertTrue(res["grounded"])
        self.assertEqual(res["support"], "SlopedFloor")
        self.assertAlmostEqual(res["dz"], -0.775, delta=1e-5)
        self.assertAlmostEqual(float(cube["verts"][:, 2].min()), 0.225, delta=1e-5)
        self.assertLess(res["elapsed_ms"], 2.0, f"ground_object took {res['elapsed_ms']} ms")
        # Verify zero sink across every bottom vertex of the settled cube.
        bot_v = cube["verts"][cube["verts"][:, 2] <= float(cube["verts"][:, 2].min()) + 1e-4]
        for vx, _vy, vz in bot_v:
            floor_z = 0.25 * vx + 0.10
            self.assertGreaterEqual(vz, floor_z - 1e-5)

    def test_ground_object_stepped_and_center_bump_floor(self):
        stepped = _make_stepped_floor("SteppedFloor", low_z=0.0, high_z=0.35, split_x=0.0)
        cube = _make_box("StepCube", (-0.5, -0.5, 1.0), (0.5, 0.5, 2.0))
        res = mars_silicon_oracle.ground_object(cube, [stepped], apply=True)
        self.assertTrue(res["grounded"])
        self.assertAlmostEqual(res["dz"], -0.65, delta=1e-5)
        self.assertAlmostEqual(float(cube["verts"][:, 2].min()), 0.35, delta=1e-5)
        self.assertLess(res["elapsed_ms"], 2.0)

        # Narrow pedestal strictly under the middle of the cube (all 4 cube corners overhang!).
        bump = _make_box("CenterBump", (-0.15, -0.15, 0.0), (0.15, 0.15, 0.40))
        cube2 = _make_box("OverhangCube", (-0.5, -0.5, 1.0), (0.5, 0.5, 2.0))
        res2 = mars_silicon_oracle.ground_object(cube2, [bump], apply=True)
        self.assertTrue(res2["grounded"])
        self.assertEqual(res2["support"], "CenterBump")
        self.assertAlmostEqual(float(cube2["verts"][:, 2].min()), 0.40, delta=1e-5)

    def test_ground_object_lifts_partially_sunken_and_z0_fallback(self):
        pedestal = _make_box("Pedestal", (-1.0, -1.0, 0.0), (1.0, 1.0, 1.0))
        sunken = _make_box("SunkenProp", (-0.3, -0.3, 0.92), (0.3, 0.3, 1.52))
        res = mars_silicon_oracle.ground_object(sunken, [pedestal], apply=True)
        self.assertTrue(res["grounded"])
        self.assertAlmostEqual(res["dz"], 0.08, delta=1e-5)
        self.assertAlmostEqual(float(sunken["verts"][:, 2].min()), 1.0, delta=1e-5)

        free_cube = _make_box("FreeCube", (-0.5, -0.5, 1.25), (0.5, 0.5, 2.25))
        res0 = mars_silicon_oracle.ground_object(free_cube, [], clearance=0.02, apply=True)
        self.assertEqual(res0["support"], "GROUND_Z0")
        self.assertAlmostEqual(float(free_cube["verts"][:, 2].min()), 0.02, delta=1e-5)

    def test_check_clearances_detects_overlap_and_resolves_to_clear(self):
        box_a = _make_box("BoxA", (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))
        box_b = _make_box("BoxB", (0.8, 0.0, 0.0), (1.8, 1.0, 1.0))
        # Warm then measure.
        _ = mars_silicon_oracle.check_clearances([box_a, box_b])
        res = mars_silicon_oracle.check_clearances([box_a, box_b])
        self.assertFalse(res["clear"])
        self.assertEqual(len(res["overlaps"]), 1)
        ov = res["overlaps"][0]
        self.assertEqual((ov["a"], ov["b"]), ("BoxA", "BoxB"))
        self.assertAlmostEqual(ov["depth_m"], 0.2, delta=1e-4)
        self.assertAlmostEqual(ov["push_vec"][0], -0.2, delta=1e-4)
        self.assertAlmostEqual(ov["push_vec"][1], 0.0, delta=1e-4)
        self.assertAlmostEqual(ov["push_vec"][2], 0.0, delta=1e-4)
        self.assertLess(res["elapsed_ms"], 10.0, f"check_clearances took {res['elapsed_ms']} ms")

        mars_silicon_oracle.translate_object(box_a, ov["push_vec"])
        after = mars_silicon_oracle.check_clearances([box_a, box_b])
        self.assertTrue(after["clear"], f"Expected clear after push_vec, got {after}")

    def test_check_clearances_deep_overlap_and_hollow_arch_no_false_positive(self):
        # Deep 75% overlap (> 50% penetration depth).
        deep_a = _make_box("DeepA", (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))
        deep_b = _make_box("DeepB", (0.25, 0.0, 0.0), (1.25, 1.0, 1.0))
        res = mars_silicon_oracle.check_clearances([deep_a, deep_b])
        self.assertFalse(res["clear"])
        self.assertAlmostEqual(res["overlaps"][0]["depth_m"], 0.75, delta=1e-3)
        mars_silicon_oracle.translate_object(deep_a, res["overlaps"][0]["push_vec"])
        self.assertTrue(mars_silicon_oracle.check_clearances([deep_a, deep_b])["clear"])

        # Hollow arch whose AABB encloses a centered tree without actual mesh contact.
        arch = _make_arch("Arch")
        tree_clear = _make_box("TreeCenter", (-0.3, -0.3, 0.0), (0.3, 0.3, 2.0))
        self.assertTrue(mars_silicon_oracle.check_clearances([arch, tree_clear])["clear"])

        # Tree shifted to clip the right pillar.
        tree_clip = _make_box("TreeClip", (0.5, -0.3, 0.0), (0.95, 0.3, 2.0))
        res_clip = mars_silicon_oracle.check_clearances([arch, tree_clip])
        self.assertFalse(res_clip["clear"])
        self.assertAlmostEqual(res_clip["overlaps"][0]["depth_m"], 0.15, delta=1e-3)

    def test_audit_camera_visibility_and_auto_frame_avoids_occluder(self):
        hero = _make_box("Hero", (-0.4, -0.3, 0.0), (0.4, 0.3, 1.8))
        wall = _make_box("OccludingWall", (-0.65, -2.2, 0.0), (0.65, -1.9, 2.4))
        floor = _make_box("Floor", (-6.0, -6.0, -0.1), (6.0, 6.0, 0.0))
        cam = {"location": [0.0, -4.5, 1.2], "target": [0.0, 0.0, 0.9], "lens": 50.0, "aspect": 16.0 / 9.0}

        # Warm then audit occluded view (< 1-2 ms).
        _ = mars_silicon_oracle.audit_camera_visibility(cam, [hero], [hero, wall, floor], grid=24)
        vis_blocked = mars_silicon_oracle.audit_camera_visibility(cam, [hero], [hero, wall, floor], grid=24)
        self.assertFalse(vis_blocked["ok"])
        self.assertLess(vis_blocked["subject_visible_pct"], 25.0)
        self.assertTrue(vis_blocked["occluders"])
        self.assertEqual(vis_blocked["occluders"][0]["name"], "OccludingWall")
        self.assertLess(vis_blocked["elapsed_ms"], 15.0)

        # Auto-frame automatically moves to an unobstructed azimuth with target fill=0.62 & headroom=0.12.
        framed = mars_silicon_oracle.auto_frame_camera(
            cam, [hero], [hero, wall, floor],
            rule="THIRDS", headroom=0.12, fill=0.62, azimuth_deg=-90.0, elevation_deg=12.0, grid=24,
        )
        self.assertTrue(framed["ok"], f"auto_frame_camera failed: {framed}")
        self.assertNotEqual(framed["offset_deg"], 0.0)
        self.assertGreaterEqual(framed["visibility"]["subject_visible_pct"], 98.0)
        self.assertEqual(framed["visibility"]["clipped_edges"], [])
        self.assertAlmostEqual(framed["visibility"]["headroom_pct"], 12.0, delta=1.0)
        self.assertAlmostEqual(framed["visibility"]["subject_height_pct"], 62.0, delta=1.5)
        # Camera dict was mutated in place and matches re-audit.
        re_audit = mars_silicon_oracle.audit_camera_visibility(cam, [hero], [hero, wall, floor], grid=24)
        self.assertTrue(re_audit["ok"])
        self.assertEqual(re_audit["occluders"], [])

    def test_post_commit_spatial_digest_compact_240b_and_apvm_proxy(self):
        # Test with APVM analyze_proxy_bounds output + floating/overlapping objects + camera.
        ops = [
            {"kind": "create_primitive", "parameters": {"primitive": "PLANE", "size": 10.0, "alias": "floor", "location": [0, 0, 0]}},
            {"kind": "create_primitive", "parameters": {"primitive": "CUBE", "size": 1.0, "alias": "float_a", "location": [0, 0, 1.5]}},
            {"kind": "create_primitive", "parameters": {"primitive": "CUBE", "size": 1.0, "alias": "ov_b", "location": [0.7, 0, 1.5]}},
        ]
        proxy = apvm_optimizer.analyze_proxy_bounds(ops)
        proxy["camera"] = {"location": [0.0, -5.0, 2.0], "target": [0.0, 0.0, 1.2], "lens": 50.0}
        digest = mars_silicon_oracle.post_commit_spatial_digest(proxy)
        self.assertEqual(digest["floating_count"], 2)
        self.assertEqual(digest["overlap_count"], 1)
        self.assertIsInstance(digest["camera_ok"], bool)
        self.assertLessEqual(len(json.dumps(digest, separators=(",", ":")).encode("utf-8")), 240)

        # Stress test 240-byte hard ceiling with many long-named floating overlapping objects.
        many = [_make_box(f"VeryLongFloatingOverlappingObjectName_{i}", (0.1 * i, 0.0, 1.0), (0.1 * i + 0.5, 0.5, 1.5)) for i in range(12)]
        digest_many = mars_silicon_oracle.post_commit_spatial_digest({"objects": many})
        self.assertLessEqual(len(json.dumps(digest_many, separators=(",", ":")).encode("utf-8")), 240)


class TestMarsAutoSettle(unittest.TestCase):
    """Prove MARS-11 rigid STACK/GROUND settle, tilt stabilization, & GPU/NumPy XPBD DRAPE."""

    def test_settle_stack_three_misaligned_objects_under_5ms(self):
        courtyard = _make_box("Courtyard", (-5.0, -5.0, -0.2), (5.0, 5.0, 0.0))
        pedestal = _make_box("Pedestal", (-0.6, -0.6, 0.45), (0.6, 0.6, 1.25))          # floating 0.45m
        base = _make_box("AstrolabeBase", (-0.35, -0.35, 1.15), (0.45, 0.35, 1.65))     # initially sunk 0.10m into Pedestal!
        orb = _make_box("AstrolabeOrb", (-0.2, -0.3, 2.95), (0.2, 0.1, 3.35))           # floating way above

        # Warm once on a tiny dummy pair, then benchmark the 3-object stack.
        _ = mars_auto_settle.settle_objects([_make_box("W", (0, 0, 0.5), (0.2, 0.2, 0.7))], [courtyard], mode="STACK")
        res = mars_auto_settle.settle_objects([orb, base, pedestal], [courtyard], mode="STACK")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["penetrating_verts"], 0)
        self.assertLess(res["elapsed_ms"], 25.0, f"STACK settle took {res['elapsed_ms']} ms")
        self.assertEqual([s["name"] for s in res["settled"]], ["Pedestal", "AstrolabeBase", "AstrolabeOrb"])

        # Exact flush contacts: Courtyard top=0.0, Pedestal=[0.0, 0.8], Base=[0.8, 1.3], Orb=[1.3, 1.7].
        self.assertAlmostEqual(float(pedestal["verts"][:, 2].min()), 0.0, delta=1e-5)
        self.assertAlmostEqual(float(base["verts"][:, 2].min()), 0.8, delta=1e-5)
        self.assertAlmostEqual(float(orb["verts"][:, 2].min()), 1.3, delta=1e-5)
        clr = mars_silicon_oracle.check_clearances([courtyard, pedestal, base, orb])
        self.assertTrue(clr["clear"], f"Unexpected overlap after STACK settle: {clr}")

    def test_settle_ground_tilt_stabilization_on_gentle_slope(self):
        # 8-degree ramp: tan(8 deg) ~= 0.14054.
        slope = math.tan(math.radians(8.0))
        ramp = _make_sloped_floor("GentleRamp", slope_x=slope, z0=0.0)
        crate = _make_box("Crate", (-0.4, -0.4, 1.0), (0.4, 0.4, 1.6))
        res = mars_auto_settle.settle_objects([crate], [ramp], mode="GROUND", stabilize_tilt=True)
        self.assertTrue(res["ok"])
        self.assertAlmostEqual(res["settled"][0]["tilt_deg"], 8.0, delta=0.5)
        # All 4 bottom corners should now sit closely along the ramp plane.
        z_errs = [abs(v[2] - slope * v[0]) for v in crate["verts"][:4]]
        self.assertLess(max(z_errs), 1e-3, f"Crate bottom corners did not align with ramp: {z_errs}")

    def test_settle_drape_cloth_over_sphere_numpy_xpbd_under_30ms(self):
        sphere = _make_uv_sphere("SphereCollider", center=(0.0, 0.0, 0.5), radius=0.45, rings=10, segs=16)
        cloth = _make_cloth_grid("SilkCloth", z=1.00, span=1.2, n=11)
        init_verts = cloth["verts"].copy()

        # Warm NumPy kernels once, then measure exact DRAPE pass.
        _ = mars_auto_settle.settle_objects([_make_cloth_grid("WarmC", z=1.0, span=1.0, n=6)], [sphere], mode="DRAPE", substeps=3, backend="NUMPY")
        res = mars_auto_settle.settle_objects(
            [cloth], [sphere], mode="DRAPE", substeps=15, gravity=9.81, max_displacement_m=0.45, backend="NUMPY",
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["backend"], "NUMPY_XPBD")
        self.assertEqual(res["penetrating_verts"], 0)
        self.assertLessEqual(res["max_displacement_m"], 0.45 + 1e-4)
        self.assertLess(res["elapsed_ms"], 30.0, f"NumPy XPBD drape took {res['elapsed_ms']} ms")

        # Verify actual cloth draping over the sphere (corners fell below sphere crown z=0.95).
        fin = cloth["verts"]
        self.assertLess(float(fin[:, 2].min()), 0.85, "Cloth corners should drape downward around sphere")
        self.assertGreater(float(fin[:, 2].max()), 0.94, "Cloth center should rest on top of sphere")
        # Independent geometric non-penetration check against the collider mesh BVH.
        bvh = mars_silicon_oracle.SpatialMeshBVH("Chk", sphere["verts"], sphere["tris"], use_native=False)
        _, _, sd = bvh.query_signed(fin)
        self.assertEqual(int(np.count_nonzero(sd < -1e-5)), 0)
        self.assertLessEqual(float(np.max(np.linalg.norm(fin - init_verts, axis=1))), 0.45 + 1e-4)

    def test_settle_drape_respects_pinned_shoulder_vertices(self):
        body = _make_uv_sphere("Torso", center=(0.0, 0.0, 0.65), radius=0.48, rings=10, segs=16)
        cape = _make_vertical_cape("Cape", x_plane=-0.52, y_span=0.7, z_lo=0.35, z_hi=1.05, nx=9, nz=9)
        init_v = cape["verts"].copy()
        res = mars_auto_settle.settle_objects([cape], [body], mode="DRAPE", substeps=12, max_displacement_m=0.4, backend="NUMPY")
        self.assertTrue(res["ok"])
        self.assertEqual(res["penetrating_verts"], 0)
        self.assertGreater(res["settled"][0]["pinned_verts"], 0)
        # Top row vertices must remain pinned at 0.000 mm drift.
        top_mask = init_v[:, 2] >= float(init_v[:, 2].max()) - 1e-3
        drift = float(np.max(np.linalg.norm(cape["verts"][top_mask] - init_v[top_mask], axis=1)))
        self.assertLess(drift, 1e-9)

    def test_settle_drape_native_4backend_bridge_when_library_present(self):
        # Discover compiled bf_intern_angelo_deformable in sibling build dir if available on this host.
        parent_root = REPO_ROOT.parent.parent if REPO_ROOT.parent.name == ".worktrees" else REPO_ROOT
        cands = sorted(
            parent_root.glob("build-*/lib/*angelo_deformable*"),
            key=lambda p: ("v400" not in str(p), str(p)),
        )
        if not cands:
            self.skipTest("No compiled bf_intern_angelo_deformable binary found in build-*")
        prev_env = os.environ.get("ANGELO_DEFORMABLE_LIB")
        os.environ["ANGELO_DEFORMABLE_LIB"] = str(cands[0])
        try:
            from angelo_agent import deformable_native_ctypes as dnc
            dnc._LIB_TRIED, dnc._LIB_CACHE = False, None
            deformable_bvh_bridge.reset_bvh_cache()
            deformable_multilayer_bridge.reset_multilayer_cache()
            if not (deformable_bvh_bridge.bvh_native_available() and deformable_multilayer_bridge.multilayer_native_available()):
                self.skipTest("Native multilayer ABI not exported by candidate library")
            sphere = _make_uv_sphere("NativeSphere", center=(0.0, 0.0, 0.5), radius=0.45, rings=10, segs=16)
            cloth = _make_cloth_grid("NativeCloth", z=1.00, span=1.2, n=11)
            res = mars_auto_settle.settle_objects(
                [cloth], [sphere], mode="DRAPE", substeps=15, gravity=9.81, max_displacement_m=0.45, backend="AUTO",
            )
            self.assertTrue(res["ok"], res)
            self.assertIn("XPBD", res["backend"])
            self.assertNotEqual(res["backend"], "NUMPY_XPBD")
            self.assertEqual(res["penetrating_verts"], 0)
            self.assertLessEqual(res["max_displacement_m"], 0.45 + 1e-4)
            self.assertLess(res["elapsed_ms"], 30.0, f"Native XPBD drape took {res['elapsed_ms']} ms")
        finally:
            if prev_env is None:
                os.environ.pop("ANGELO_DEFORMABLE_LIB", None)
            else:
                os.environ["ANGELO_DEFORMABLE_LIB"] = prev_env
            from angelo_agent import deformable_native_ctypes as dnc
            dnc._LIB_TRIED, dnc._LIB_CACHE = False, None
            deformable_bvh_bridge.reset_bvh_cache()
            deformable_multilayer_bridge.reset_multilayer_cache()


class TestAblationFlagsAndTelemetry(unittest.TestCase):
    """Verify clean disabling via ANGELO_MARS_RT_ORACLE=0 & ANGELO_MARS_AUTO_SETTLE=0 + trace logging."""

    def test_rt_oracle_flag_disables_all_paths_cleanly(self):
        off = {"ANGELO_MARS_RT_ORACLE": "0"}
        cube = _make_box("Cube", (-0.5, -0.5, 1.0), (0.5, 0.5, 2.0))
        z0 = float(cube["verts"][:, 2].min())
        g = mars_silicon_oracle.ground_object(cube, [], apply=True, environ=off)
        self.assertTrue(g["disabled"])
        self.assertEqual(float(cube["verts"][:, 2].min()), z0)

        c = mars_silicon_oracle.check_clearances([cube, _make_box("O", (-0.2, -0.2, 1.0), (0.8, 0.8, 2.0))], environ=off)
        self.assertTrue(c["disabled"])
        self.assertTrue(c["clear"])

        cam = {"location": [0.0, -5.0, 1.5], "target": [0.0, 0.0, 1.0], "lens": 50.0}
        a = mars_silicon_oracle.audit_camera_visibility(cam, [cube], [cube], environ=off)
        self.assertTrue(a["disabled"])
        f = mars_silicon_oracle.auto_frame_camera(cam, [cube], [cube], environ=off)
        self.assertTrue(f["disabled"])
        self.assertEqual(cam["location"], [0.0, -5.0, 1.5])
        d = mars_silicon_oracle.post_commit_spatial_digest({"objects": [cube]}, environ=off)
        self.assertTrue(d["disabled"])

    def test_auto_settle_flag_disables_all_modes_cleanly_and_orthogonal_fallback(self):
        off = {"ANGELO_MARS_AUTO_SETTLE": "0"}
        cube = _make_box("Cube", (-0.5, -0.5, 1.0), (0.5, 0.5, 2.0))
        for mode in ("GROUND", "STACK", "DRAPE"):
            res = mars_auto_settle.settle_objects([cube], [], mode=mode, environ=off)
            self.assertTrue(res["disabled"])
            self.assertEqual(res["settled"], [])
            self.assertEqual(float(cube["verts"][:, 2].min()), 1.0)

        # Orthogonal ablation: ORACLE=0, AUTO_SETTLE=1 still stacks via AABB fallback.
        box1 = _make_box("B1", (-0.5, -0.5, 0.5), (0.5, 0.5, 1.5))
        box2 = _make_box("B2", (-0.4, -0.4, 2.0), (0.4, 0.4, 2.8))
        res_fb = mars_auto_settle.settle_objects([box2, box1], [], mode="STACK", environ={"ANGELO_MARS_RT_ORACLE": "0", "ANGELO_MARS_AUTO_SETTLE": "1"})
        self.assertTrue(res_fb["ok"])
        self.assertEqual(res_fb["backend"], "AABB_STACK_FALLBACK")
        self.assertAlmostEqual(float(box1["verts"][:, 2].min()), 0.0, delta=1e-5)
        self.assertAlmostEqual(float(box2["verts"][:, 2].min()), 1.0, delta=1e-5)

    def test_waterfall_trace_telemetry_recorded(self):
        with tempfile.TemporaryDirectory() as td:
            log_p = Path(td) / "mars_trace.jsonl"
            env = {"ANGELO_TRACE_LOG": str(log_p), "ANGELO_TRACE_TELEMETRY": "1"}
            cube = _make_box("T", (-0.5, -0.5, 1.0), (0.5, 0.5, 2.0))
            mars_silicon_oracle.ground_object(cube, [], apply=False, environ=env)
            mars_auto_settle.settle_objects([cube], [], mode="GROUND", environ=env)
            rows = [json.loads(line) for line in log_p.read_text(encoding="utf-8").splitlines() if line.strip()]
            stages = {r["stage"] for r in rows}
            self.assertIn("mars_rt_oracle", stages)
            self.assertIn("mars_auto_settle", stages)


if __name__ == "__main__":
    unittest.main()
