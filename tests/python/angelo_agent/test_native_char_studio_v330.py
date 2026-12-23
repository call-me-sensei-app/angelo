# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host test suite for Angelo v3.3.0 Character Anatomy, Skinning & Textile Studio (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import ast
import math
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

try:
    import numpy as np  # noqa: E402
    HAS_NUMPY = True
except ImportError:
    np = None
    HAS_NUMPY = False

from angelo_agent import (  # noqa: E402
    action_catalog,
    char_measure_math as cmeas,
    char_sculpt_math as csculpt,
    char_skin_reduce_math as cskin,
    char_slice_math as cslice,
    char_studio_card as ccard,
    char_studio_spec as cspec,
    garment_textile_math as tmath,
)
from angelo_agent.action_schema_types import _validate  # noqa: E402

PURE_IMPORT_MODULES = (
    "angelo_agent.char_studio_spec",
    "angelo_agent.char_slice_math",
    "angelo_agent.char_measure_math",
    "angelo_agent.char_sculpt_math",
    "angelo_agent.char_skin_reduce_math",
    "angelo_agent.garment_textile_math",
    "angelo_agent.char_studio_card",
)
ALL_STUDIO_FILES = tuple(
    ADDON_PARENT / "angelo_agent" / name
    for name in (
        "char_studio_spec.py",
        "char_slice_math.py",
        "char_measure_math.py",
        "char_sculpt_math.py",
        "char_skin_reduce_math.py",
        "garment_textile_math.py",
        "char_studio_ops.py",
        "garment_textile_ops.py",
        "char_studio_card.py",
        "char_studio_ui.py",
    )
)


def _make_synthetic_humanoid(height=1.70, with_hanging_arms=True):
    """Build a clean synthetic upright humanoid point/edge mesh for anthropometric & pinning tests."""
    verts = []
    edges = []

    def _add_tube(z_vals, rx_vals, ry_vals, cx=0.0, cy=0.0, segs=24):
        base = len(verts)
        for zi, z in enumerate(z_vals):
            rx, ry = rx_vals[zi], ry_vals[zi]
            for s in range(segs):
                th = 2.0 * math.pi * s / segs
                verts.append((cx + rx * math.cos(th), cy + ry * math.sin(th), z))
        for zi in range(len(z_vals)):
            r0 = base + zi * segs
            for s in range(segs):
                edges.append((r0 + s, r0 + (s + 1) % segs))
                if zi + 1 < len(z_vals):
                    edges.append((r0 + s, r0 + segs + s))

    # Torso + neck + head from crotch (0.47H) to crown (1.0H)
    torso_z = [height * f for f in (0.47, 0.515, 0.56, 0.615, 0.695, 0.735, 0.80, 0.82, 0.855, 0.88, 0.94, 1.00)]
    torso_rx = [0.165, 0.175, 0.145, 0.125, 0.140, 0.160, 0.195, 0.205, 0.055, 0.075, 0.085, 0.045]
    torso_ry = [0.115, 0.125, 0.105, 0.095, 0.110, 0.128, 0.115, 0.105, 0.052, 0.082, 0.095, 0.050]
    _add_tube(torso_z, torso_rx, torso_ry, cx=0.0, cy=0.0)

    # Left and right legs + feet from z=0 to crotch
    leg_z = [height * f for f in (0.0, 0.03, 0.055, 0.14, 0.215, 0.285, 0.36, 0.415, 0.46)]
    leg_rx = [0.045, 0.048, 0.036, 0.048, 0.056, 0.052, 0.068, 0.078, 0.080]
    leg_ry = [0.115, 0.095, 0.038, 0.048, 0.058, 0.054, 0.070, 0.080, 0.082]
    for sign in (1.0, -1.0):
        _add_tube(leg_z, leg_rx, leg_ry, cx=sign * 0.095, cy=0.0)

    # Hanging A-pose arms separated from torso by ~6 cm at waist/hip to test X-lobe isolation!
    if with_hanging_arms:
        arm_z = [height * f for f in (0.45, 0.55, 0.65, 0.74, 0.81)]
        arm_r = [0.036, 0.038, 0.042, 0.045, 0.048]
        for sign in (1.0, -1.0):
            _add_tube(arm_z, arm_r, arm_r, cx=sign * 0.28, cy=0.0, segs=12)

    return np.asarray(verts, dtype=np.float64), np.asarray(edges, dtype=np.int32)


def _make_synthetic_foot():
    """Build a dense standalone foot grid (length 24 cm along -Y, width 9.5 cm, height 9 cm)."""
    xs = np.linspace(-0.0475, 0.0475, 19)
    ys = np.linspace(-0.12, 0.12, 29)  # -0.12 = toes, +0.12 = heel
    zs = np.linspace(0.0, 0.09, 9)
    verts = []
    for x in xs:
        for y in ys:
            for z in zs:
                # Carve approximate sole + dorsal dome
                t = (0.12 - y) / 0.24
                max_z = 0.09 * (1.0 - 0.68 * (t ** 1.3))
                if z <= max_z + 0.005:
                    verts.append((x, y, z))
    v = np.asarray(verts, dtype=np.float64)
    edges = np.array([[i, i + 1] for i in range(len(v) - 1)], dtype=np.int32)
    return v, edges


class TestHygieneAndContracts(unittest.TestCase):
    def test_no_numpy_and_no_blender_at_import(self):
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            + "".join(f"import {m}\n" for m in PURE_IMPORT_MODULES)
            + "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"NO_NUMPY_OK failed:\n{proc.stderr}")
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_spdx_line_limits_and_no_star_imports(self):
        for path in ALL_STUDIO_FILES:
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertLessEqual(len(lines), 500, f"{path.name} has {len(lines)} lines (>500)")
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", lines[0])
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", lines[1])
            for node in ast.walk(ast.parse(text, filename=str(path))):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(any(a.name == "*" for a in node.names), f"star import in {path.name}")

    def test_schemas_registered_and_rules_enforce_invariants(self):
        for kind in cspec.CHAR_STUDIO_SCHEMAS:
            self.assertIn(kind, action_catalog.ACTION_SCHEMAS)
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "garment_fit_map", "target": "scn:00000000000000000000000000000001:1",
                "parameters": {"contact_near_mm": 12.0, "contact_far_mm": 8.0},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "char_skin_reduce", "target": "scn:00000000000000000000000000000001:1",
                "parameters": {"max_influences": 6, "candidate_limit": 4},
            })
        # Audit regressions: char_measure is read-only (no written_references), refit_armature removed,
        # textile preset params nullable, fit_map rejects self-body & CONTACT/clearance without body/inners.
        tgt = "scn:00000000000000000000000000000001:1"
        self.assertEqual(tuple(action_catalog.written_references({"kind": "char_measure", "target": tgt, "parameters": {}})), ())
        self.assertNotIn("refit_armature", cspec.CHAR_PROPORTION_SCULPT_SCHEMA["properties"])
        for opt_k in ("yarn_pitch_mm", "relief", "roughness_base", "sheen"):
            self.assertIsNone(cspec.GARMENT_TEXTILE_BAKE_SCHEMA["properties"][opt_k]["default"])
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({"kind": "garment_fit_map", "target": tgt, "parameters": {"body_object": tgt}})
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({"kind": "garment_fit_map", "target": tgt, "parameters": {"mode": "CONTACT"}})
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({"kind": "garment_fit_map", "target": tgt, "parameters": {"mode": "STRAIN", "apply_chord_clearance": True}})
        # Work budget accounting scales with resolution^2 and skin QP subsets.
        w_lo = cspec.char_studio_work_counts("garment_textile_bake", {"resolution": 128}, (1000, 2000, 1000))
        w_hi = cspec.char_studio_work_counts("garment_textile_bake", {"resolution": 2048}, (1000, 2000, 1000))
        self.assertGreater(w_hi[0], w_lo[0] * 100)
        w_skin = cspec.char_studio_work_counts("char_skin_reduce", {"candidate_limit": 16, "max_influences": 4, "pose_samples": 16}, (1000, 2000, 1000))
        self.assertGreater(w_skin[0], 100_000)


class TestPurePythonMath(unittest.TestCase):
    def test_convex_hull_perimeter_and_exact_simplex_qp_pure_python(self):
        # Square of side 2 has perimeter 8.0 and spans (2.0, 2.0).
        pts = [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0), (1.0, 1.0), (0.5, 1.2)]
        perim, wx, dy, cx, cy = cmeas.hull_perimeter_and_spans(pts)
        self.assertAlmostEqual(perim, 8.0, places=5)
        self.assertAlmostEqual(wx, 2.0, places=5)
        self.assertAlmostEqual(dy, 2.0, places=5)
        self.assertAlmostEqual(cx, 1.0, places=5)
        self.assertAlmostEqual(cy, 1.0, places=5)
        # Diagonal PSD Gram matrix G = diag(1, 2, 3, 4, 5, 6): optimal <=4 weights are proportional to 1/d_i on {0,1,2,3}.
        G = [[(float(i + 1) if i == j else 0.0) for j in range(6)] for i in range(6)]
        idx, w, val = cskin.best_four_simplex_qp(G, 6, max_k=4)
        self.assertEqual(idx, (0, 1, 2, 3))
        inv_sum = 1.0 + 0.5 + (1.0 / 3.0) + 0.25
        expected_val = 1.0 / inv_sum
        self.assertAlmostEqual(val, expected_val, places=9)
        self.assertAlmostEqual(sum(w), 1.0, places=9)
        self.assertAlmostEqual(tmath.chord_compensated_margin(1.5, 0.02), 0.0015 + 1.1 * 0.0004, places=7)


@unittest.skipUnless(HAS_NUMPY, "requires numpy")
class TestAnthropometricAndSculptMath(unittest.TestCase):
    def test_convex_hull_and_arm_isolated_waist_girth(self):
        v_arms, e_arms = _make_synthetic_humanoid(height=1.70, with_hanging_arms=True)
        v_noarms, e_noarms = _make_synthetic_humanoid(height=1.70, with_hanging_arms=False)
        rep_a = cmeas.compute_anthropometric_report(v_arms, e_arms)
        rep_n = cmeas.compute_anthropometric_report(v_noarms, e_noarms)

        self.assertAlmostEqual(rep_a["measurements"]["height_cm"], 170.0, delta=0.5)
        # Hanging A-pose arms MUST NOT inflate waist or hip girth!
        self.assertAlmostEqual(rep_a["measurements"]["waist_cm"], rep_n["measurements"]["waist_cm"], delta=0.5)
        self.assertAlmostEqual(rep_a["measurements"]["hip_cm"], rep_n["measurements"]["hip_cm"], delta=0.5)
        # Expected ellipse perimeter at waist (rx=12.5cm, ry=9.5cm) ~ 69.3 cm.
        self.assertAlmostEqual(rep_a["measurements"]["waist_cm"], 69.3, delta=2.0)
        self.assertLess(rep_a["symmetry"]["mean_mm"], 0.5)
        # Canonical cameras present with valid feet pitch >= 0.41 rad and mirrored left/right yaw.
        cams = rep_a["camera_presets"]
        for key in cspec.CANONICAL_CAMERA_PRESETS:
            self.assertIn(key, cams)
            self.assertEqual(len(cams[key]["location"]), 3)
        fl = cams["FOOT_L"]
        dz = fl["location"][2] - fl["look_at"][2]
        dh = math.hypot(fl["location"][0] - fl["look_at"][0], fl["location"][1] - fl["look_at"][1])
        self.assertGreaterEqual(math.atan2(dz, dh), 0.41)

    def test_topological_slicing_isolates_flush_arms_and_touching_crossed_legs(self):
        # Build triangulated humanoid tubes where arms sit only 0.5 mm from torso AND thighs touch/overlap X!
        verts, edges, tris = [], [], []

        def _add_tube(cx, cy, z0, z1, rx, ry, segs=24, rings=10):
            base = len(verts)
            for ri in range(rings):
                z = z0 + (z1 - z0) * (ri / (rings - 1))
                for si in range(segs):
                    ang = 2.0 * math.pi * si / segs
                    verts.append((cx + rx * math.cos(ang), cy + ry * math.sin(ang), z))
            for ri in range(rings):
                for si in range(segs):
                    a = base + ri * segs + si
                    b = base + ri * segs + (si + 1) % segs
                    edges.append((a, b))
                    if ri + 1 < rings:
                        c = base + (ri + 1) * segs + si
                        d = base + (ri + 1) * segs + (si + 1) % segs
                        edges.append((a, c))
                        tris.append((a, b, d))
                        tris.append((a, d, c))

        # Torso (waist rx=0.125, ry=0.095 -> girth ~69.3 cm), arms pressed 0.5 mm away (cx = +/-0.1605, rx=0.035)!
        _add_tube(0.0, 0.0, 0.80, 1.48, 0.125, 0.095)
        _add_tube(0.1605, 0.0, 0.72, 1.38, 0.035, 0.035)
        _add_tube(-0.1605, 0.0, 0.72, 1.38, 0.035, 0.035)
        # Head above neck.
        _add_tube(0.0, 0.0, 1.48, 1.70, 0.08, 0.09)
        # Two legs pressed 0.5 mm apart at thigh (rx=0.075, cx=+/-0.0755 -> touching gap < 1 mm!).
        _add_tube(0.0755, 0.0, 0.0, 0.79, 0.075, 0.075)
        _add_tube(-0.0755, 0.0, 0.0, 0.79, 0.075, 0.075)

        v = np.asarray(verts, dtype=np.float64)
        e = np.asarray(edges, dtype=np.int32)
        t = np.asarray(tris, dtype=np.int32)
        rep = cmeas.compute_anthropometric_report(v, e, tris=t, include_extremities=False, include_cameras=False)
        # Torso waist MUST remain ~69.3 cm (uncontaminated by flush 0.5 mm arms!).
        self.assertAlmostEqual(rep["measurements"]["waist_cm"], 69.3, delta=1.2)
        # Each thigh (r=7.5 cm -> girth ~47.1 cm) MUST stay separate despite 0.5 mm inner gap!
        self.assertAlmostEqual(rep["measurements"]["thigh_cm"], 47.1, delta=1.5)
        # Crotch detected accurately at ~79-80 cm even with zero visible X air gap!
        self.assertAlmostEqual(rep["measurements"]["inseam_cm"], 79.5, delta=3.5)

    def test_woodbury_measurement_pinning_converges(self):
        v, e = _make_synthetic_humanoid(height=1.70, with_hanging_arms=True)
        lm = cmeas.infer_landmarks(v, e)
        targets = {"height_cm": 164.0, "waist_cm": 63.0, "hip_cm": 92.0}
        new_v, _solved, rec = csculpt.solve_pinned_proportions(v, e, lm, {}, targets, iterations=5, damping=0.05)
        self.assertLess(rec["max_error_mm"], 4.0, f"Pinning failed to converge cleanly: {rec}")
        self.assertAlmostEqual(float(np.min(new_v[:, 2])), float(np.min(v[:, 2])), delta=1e-4)

    def test_foot_plantar_squash_and_nail_bed_detail(self):
        v, e = _make_synthetic_foot()
        new_v, stats = csculpt.deform_extremity_detail(v, e, {
            "region": "FEET",
            "plantar_load": 0.85,
            "ground_z": 0.0,
            "grip": 0.20,
            "arch_lift": 0.40,
            "toe_groove_strength": 0.60,
            "nail_bed_depth": 0.70,
            "cuticle_ridge": 0.50,
        })
        self.assertGreater(stats["modified_vertices"], 100)
        self.assertGreater(stats["max_displacement_mm"], 0.5)
        # Ground plane clamp respected: no vertex pushed below ground_z=0.
        self.assertGreaterEqual(float(np.min(new_v[:, 2])), -1e-9)
        # Higher grip reduces lateral plantar bulge compared to low grip.
        low_grip_v, _ = csculpt.deform_extremity_detail(v, e, {"region": "FEET", "plantar_load": 0.9, "grip": 0.0})
        hi_grip_v, _ = csculpt.deform_extremity_detail(v, e, {"region": "FEET", "plantar_load": 0.9, "grip": 1.0})
        self.assertGreater(float(np.ptp(low_grip_v[:, 0])), float(np.ptp(hi_grip_v[:, 0])))
        # Audit regressions: standalone side='RIGHT' tags FOOT_R, and high ground_z never crushes dorsum.
        rv, rstats = csculpt.deform_extremity_detail(v, e, {"region": "FEET", "side": "RIGHT", "plantar_load": 0.7, "ground_z": 0.06})
        self.assertEqual(rstats["regions"], ["FOOT_R"])
        self.assertAlmostEqual(float(np.max(rv[:, 2])), float(np.max(v[:, 2])), delta=0.015)

    def test_facing_axis_symmetry_thigh_hand_isolation_and_closed_loop_slicing(self):
        v, e = _make_synthetic_humanoid(height=1.70, with_hanging_arms=True)
        rep_ref = cmeas.compute_anthropometric_report(v, e, facing_axis="-Y")
        # Rotate humanoid to +Y (180 deg), +X (+90 deg), and -X (-90 deg): measures & L/R must stay consistent!
        for axis, deg in (("+Y", 180.0), ("+X", 90.0), ("-X", -90.0)):
            rad = math.radians(deg)
            c, s = math.cos(rad), math.sin(rad)
            vr = v.copy()
            vr[:, 0] = c * v[:, 0] - s * v[:, 1]
            vr[:, 1] = s * v[:, 0] + c * v[:, 1]
            rep_r = cmeas.compute_anthropometric_report(vr, e, facing_axis=axis)
            self.assertAlmostEqual(rep_r["measurements"]["waist_cm"], rep_ref["measurements"]["waist_cm"], delta=1.2)
            self.assertAlmostEqual(rep_r["measurements"]["hip_cm"], rep_ref["measurements"]["hip_cm"], delta=1.2)
            fl, fr = rep_r["camera_presets"]["FOOT_L"]["look_at"], rep_r["camera_presets"]["FOOT_R"]["look_at"]
            if axis == "+Y":
                self.assertLess(fl[0], fr[0])  # Facing +Y: anatomical left is -X
            elif axis == "+X":
                self.assertGreater(fl[1], fr[1])  # Facing +X: anatomical left is +Y
        # Bilateral symmetry on 5,000-vert reversed-order mirrored mesh must be ~0.0 mm (no subsampling bias).
        rng = np.random.default_rng(42)
        half = np.column_stack([rng.uniform(0.02, 0.30, 2500), rng.uniform(-0.15, 0.15, 2500), rng.uniform(0.0, 1.7, 2500)])
        mir = half[::-1].copy()
        mir[:, 0] *= -1.0
        sym = cmeas.measure_bilateral_symmetry_mm(np.vstack([half, mir]))
        self.assertLess(sym["mean_mm"], 1e-4)
        self.assertLess(sym["max_mm"], 1e-4)
        # Thigh scaling MUST NOT drag hanging A-pose arms (|x| > 0.145H), and arm_thickness MUST NOT stretch Z!
        lm = cmeas.infer_landmarks(v, e)
        v_thigh = csculpt.deform_body_proportions(v, lm, {"thigh_scale": 1.35})
        arm_mask = np.abs(v[:, 0]) > 0.145 * 1.70
        self.assertGreater(int(np.count_nonzero(arm_mask)), 20)
        self.assertLess(float(np.max(np.linalg.norm(v_thigh[arm_mask] - v[arm_mask], axis=1))), 1e-6)
        v_arm = csculpt.deform_body_proportions(v, lm, {"arm_thickness": 1.30})
        self.assertAlmostEqual(float(np.ptp(v_arm[arm_mask, 2])), float(np.ptp(v[arm_mask, 2])), delta=1e-4)
        # Small 35 cm full figurine must NOT be misclassified as a standalone foot.
        v_fig = v * (0.35 / 1.70)
        _, fig_stats = csculpt.deform_extremity_detail(v_fig, e, {"region": "FEET", "plantar_load": 0.5})
        self.assertEqual(len(fig_stats["regions"]), 2)
        # Closed loop preferred over open 2-triangle shard at same Z in char_slice_math.
        ring_v = np.array([
            (0.1, 0.0, 0.0), (0.0, 0.1, 0.0), (-0.1, 0.0, 0.0), (0.0, -0.1, 0.0),
            (0.1, 0.0, 1.0), (0.0, 0.1, 1.0), (-0.1, 0.0, 1.0), (0.0, -0.1, 1.0),
            (0.5, 0.0, 0.0), (0.6, 0.0, 0.0), (0.55, 0.0, 1.0),  # stray open shard
        ], dtype=np.float64)
        ring_t = np.array([
            (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
            (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7),
            (8, 9, 10),
        ], dtype=np.int32)
        loops = cslice.slice_loops_at_z(ring_v, np.zeros((0, 2), dtype=np.int32), 0.5, tris=ring_t)
        self.assertEqual(len(loops), 1)
        self.assertGreaterEqual(len(loops[0]), 4)


@unittest.skipUnless(HAS_NUMPY, "requires numpy")
class TestMotionFittedSkinReduction(unittest.TestCase):
    def test_best_four_simplex_qp_is_globally_optimal(self):
        rng = np.random.default_rng(1234)
        for _ in range(15):
            n = 9
            A = rng.normal(size=(24, n))
            G = A.T @ A + 0.05 * np.eye(n)
            idx, w, val = cskin.best_four_simplex_qp(G.tolist(), n, max_k=4)
            self.assertLessEqual(len(idx), 4)
            self.assertAlmostEqual(sum(w), 1.0, places=9)
            self.assertTrue(all(x >= -1e-12 for x in w))
            # Verify against 150 random feasible <=4-bone simplex weights.
            for _t in range(150):
                sub = rng.choice(n, size=4, replace=False)
                rw = rng.dirichlet(np.ones(4))
                full = np.zeros(n)
                full[sub] = rw
                cand_val = float(full @ G @ full)
                self.assertLessEqual(val, cand_val + 1e-8)

    def test_motion_fitted_beats_naive_top_four_truncation(self):
        rng = np.random.default_rng(77)
        n_verts, n_bones, n_poses = 24, 8, 12
        rest = rng.uniform(-0.3, 0.3, size=(n_verts, 3))
        # Build articulated rotation+translation deltas where bones 4..7 carry large shared swing motion.
        deltas = np.zeros((n_poses, n_bones, 3, 4), dtype=np.float64)
        for p in range(n_poses):
            ang = 0.55 * math.sin(2.0 * math.pi * (p + 1) / n_poses)
            for b in range(n_bones):
                c, s = math.cos(ang * (0.3 + 0.15 * b)), math.sin(ang * (0.3 + 0.15 * b))
                R = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]]) - np.eye(3)
                deltas[p, b, :, :3] = R
                deltas[p, b, :, 3] = [0.02 * b * s, 0.01 * c, 0.015 * math.sin(ang + b)]
        # Every vertex has 7 active weights (strictly > 4).
        vw = []
        for vi in range(n_verts):
            raw = np.array([0.24, 0.21, 0.18, 0.14, 0.10, 0.08, 0.05])
            bones = [(vi + j) % n_bones for j in range(7)]
            vw.append(list(zip(bones, raw.tolist())))

        new_vw, stats = cskin.reduce_skin_weights_motion_fitted(
            rest, vw, deltas, max_influences=4, regularization=0.05,
        )
        self.assertEqual(stats["vertices_reduced"], n_verts)
        self.assertEqual(stats["max_influences_before"], 7)
        self.assertLessEqual(stats["max_influences_after"], 4)
        self.assertLess(stats["rms_pose_error_mm"], stats["naive_rms_pose_error_mm"])
        self.assertGreater(stats["improvement_pct"], 5.0)
        for pairs in new_vw:
            self.assertLessEqual(len(pairs), 4)
            self.assertAlmostEqual(sum(w for _, w in pairs), 1.0, places=5)

    def test_only_over_limit_fit_strength_and_regularization_safety(self):
        rng = np.random.default_rng(99)
        n_bones, n_poses = 8, 10
        rest = rng.uniform(-0.2, 0.2, size=(6, 3))
        deltas = rng.normal(scale=0.05, size=(n_poses, n_bones, 3, 4))
        # Vertex 0 is compliant with unnormalized weights [(0, 0.2), (1, 0.3)]; vertices 1..5 have 7 bones.
        vw = [[(0, 0.2), (1, 0.3)]] + [
            [(j, w) for j, w in enumerate((0.25, 0.20, 0.16, 0.14, 0.10, 0.09, 0.06))]
            for _ in range(5)
        ]
        out_fit0, st0 = cskin.reduce_skin_weights_motion_fitted(
            rest, vw, deltas, max_influences=4, fit_strength=0.0, regularization=0.01, only_over_limit=True,
        )
        out_fit1, st1 = cskin.reduce_skin_weights_motion_fitted(
            rest, vw, deltas, max_influences=4, fit_strength=1.0, regularization=0.01, only_over_limit=True,
        )
        # Compliant vertex 0 MUST stay completely untouched (no re-normalization, modified_mask=False)!
        self.assertEqual(out_fit1[0], [(0, 0.2), (1, 0.3)])
        self.assertFalse(st1["modified_mask"][0])
        self.assertEqual(st1["vertices_reduced"], 5)
        # fit_strength=0 matches naive truncation; fit_strength=1 strictly beats it!
        self.assertAlmostEqual(st0["rms_pose_error_mm"], st0["naive_rms_pose_error_mm"], places=4)
        self.assertLess(st1["rms_pose_error_mm"], st1["naive_rms_pose_error_mm"])
        # Even under heavy regularization, unweighted pose error guard prevents regression worse than naive.
        _out_reg, st_reg = cskin.reduce_skin_weights_motion_fitted(
            rest, vw, deltas, max_influences=4, fit_strength=1.0, regularization=25.0, only_over_limit=True,
        )
        self.assertLessEqual(st_reg["rms_pose_error_mm"], st_reg["naive_rms_pose_error_mm"] + 1e-4)


@unittest.skipUnless(HAS_NUMPY, "requires numpy")
class TestGarmentTextileAndFitMapMath(unittest.TestCase):
    def test_all_eight_textile_presets_and_directx_flip(self):
        for wtype in cspec.WEAVE_TYPES:
            out = tmath.bake_textile_pbr_maps({"weave_type": wtype, "resolution": 128, "hem_stripes": 2})
            for k in ("BASE_COLOR", "NORMAL", "ROUGHNESS", "AO", "OPACITY", "ORM"):
                arr = out[k]
                self.assertTrue(np.all(np.isfinite(arr)), f"Non-finite in {wtype}/{k}")
            # Normals should be unit-length after remapping [0,1] -> [-1,1].
            n_vec = out["NORMAL"] * 2.0 - 1.0
            n_len = np.linalg.norm(n_vec, axis=-1)
            self.assertAlmostEqual(float(np.mean(n_len)), 1.0, delta=0.02)
            if wtype in ("HOSIERY_SHEER", "LACE_FLORAL"):
                self.assertTrue(out["meta"]["uses_alpha"])
                self.assertLess(out["meta"]["mean_alpha"], 0.95)
        gl = tmath.bake_textile_pbr_maps({"weave_type": "TWILL_DENIM", "resolution": 64, "normal_format": "OPENGL"})
        dx = tmath.bake_textile_pbr_maps({"weave_type": "TWILL_DENIM", "resolution": 64, "normal_format": "DIRECTX"})
        # OpenGL +Y vs DirectX -Y flips G around 0.5.
        self.assertAlmostEqual(float(np.mean(np.abs((gl["NORMAL"][..., 1] - 0.5) + (dx["NORMAL"][..., 1] - 0.5)))), 0.0, delta=1e-4)

    def test_sheer_strain_coverage_and_fit_map_math(self):
        cov = tmath.compute_sheer_strain_coverage(np.array([-0.10, 0.0, 0.25]), coverage=0.70, clarity=0.60)
        self.assertGreater(cov[0], cov[1])  # compression thickens coverage
        self.assertLess(cov[2], cov[1])     # tensile stretch thins coverage
        prox = tmath.compute_contact_proximity(np.array([0.002, 0.0075, 0.015]), near_mm=5.0, far_mm=10.0)
        self.assertAlmostEqual(float(prox[0]), 1.0, places=5)
        self.assertAlmostEqual(float(prox[1]), 0.5, places=5)
        self.assertAlmostEqual(float(prox[2]), 0.0, places=5)
        colors = tmath.compute_fit_map_colors(np.array([-0.12, 0.0, 0.20]), prox, mode="COMBINED")
        self.assertEqual(colors.shape, (3, 4))
        self.assertAlmostEqual(tmath.chord_compensated_margin(1.5, 0.02), 0.0015 + 1.1 * 0.0004, places=7)

    def test_textile_audit_fixes_seamless_presets_normals_hem_alpha_and_edge_strain(self):
        # 1. Preset defaults respected when roughness_base=None (Satin stays glossy ~0.30, not 0.72).
        satin = tmath.bake_textile_pbr_maps({"weave_type": "SATIN", "resolution": 256, "roughness_base": None, "relief": None})
        self.assertLess(float(np.mean(satin["ROUGHNESS"])), 0.45)
        # 2. Seamless wrap continuity (row 0 vs row -1, col 0 vs col -1) holds for ALL 8 weaves at default pitches!
        for wtype in cspec.WEAVE_TYPES:
            baked = tmath.bake_textile_pbr_maps({"weave_type": wtype, "resolution": 256})
            h = baked["AO"]
            row_diff = float(np.mean(np.abs(h[0, :] - h[-1, :])))
            col_diff = float(np.mean(np.abs(h[:, 0] - h[:, -1])))
            self.assertLess(row_diff, 0.12, f"V seam discontinuity in {wtype}: {row_diff}")
            self.assertLess(col_diff, 0.12, f"U seam discontinuity in {wtype}: {col_diff}")
        # 3. Normal slope is resolution-invariant between 256px and 512px.
        n256 = tmath.bake_textile_pbr_maps({"weave_type": "PLAIN_WEAVE", "resolution": 256})["NORMAL"][..., 0]
        n512 = tmath.bake_textile_pbr_maps({"weave_type": "PLAIN_WEAVE", "resolution": 512})["NORMAL"][..., 0]
        ratio = float(np.std(n512)) / max(1e-6, float(np.std(n256)))
        self.assertGreater(ratio, 0.75)
        self.assertLess(ratio, 1.35)
        # 4. Hem stripes raise opacity on sheer/lace weaves via source-over alpha, and unit_coverage_alpha avoids squaring.
        lace_plain = tmath.bake_textile_pbr_maps({"weave_type": "LACE_FLORAL", "resolution": 128, "hem_stripes": 0})
        lace_hem = tmath.bake_textile_pbr_maps({"weave_type": "LACE_FLORAL", "resolution": 128, "hem_stripes": 3})
        self.assertGreater(float(np.mean(lace_hem["OPACITY"])), float(np.mean(lace_plain["OPACITY"])) + 0.01)
        hos_def = tmath.bake_textile_pbr_maps({"weave_type": "HOSIERY_SHEER", "resolution": 128, "sheer_coverage": 0.68})
        hos_unit = tmath.bake_textile_pbr_maps({"weave_type": "HOSIERY_SHEER", "resolution": 128, "sheer_coverage": 0.68, "unit_coverage_alpha": True})
        self.assertGreater(float(np.mean(hos_unit["OPACITY"])), 0.70)
        self.assertGreater(float(np.mean(hos_unit["OPACITY"])), float(np.mean(hos_def["OPACITY"])) * 1.35)
        # 5. compute_vertex_edge_strain keeps peak magnitude at endpoint 0 even when a low-strain edge touches it later!
        rest_v = np.array([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], dtype=np.float64)
        cur_v = np.array([(0.0, 0.0, 0.0), (1.5, 0.0, 0.0), (0.0, 1.01, 0.0)], dtype=np.float64)
        edges = np.array([(0, 1), (2, 0)], dtype=np.int32)
        st = tmath.compute_vertex_edge_strain(cur_v, edges, rest_verts=rest_v)
        self.assertAlmostEqual(float(st[0]), 0.50, places=4)


class TestCharStudioCardLogic(unittest.TestCase):
    def test_card_state_transitions_and_disclosures(self):
        calls = []

        class _FakeSource:
            def snapshot(self):
                return ccard.Snapshot(object_name="Hero", armature_name="HeroRig", tri_count=4200, measured_height_cm=168.0)

            def apply(self, action, _host, params=None):
                calls.append((action, dict(params or {})))
                return True, ccard.INFO_KIND, f"OK {action}", "detail"

        class _FakeHost:
            def __init__(self):
                self.closed = False
                self.redraws = 0

            def redraw(self):
                self.redraws += 1

            def close(self, _reason):
                self.closed = True

        card = ccard.CharStudioCard(_FakeSource())
        host = _FakeHost()
        card.act("toggle_prop", None, host)
        self.assertTrue(card.prop_open)
        card.act("measure", None, host)
        card.act("skin_reduce", None, host)
        card.act("bake_textile", None, host)
        self.assertEqual([c[0] for c in calls], ["measure", "skin_reduce", "bake_textile"])
        # Audit regression: apply_proportions sends height_cm=None unless user explicitly edited height slider,
        # and weave_type changes reset relief_dirty so preset relief is preserved.
        card.act("apply_proportions", None, host)
        self.assertIsNone(calls[-1][1]["height_cm"])
        card.act("slider_inc", "height_cm", host)
        card.act("apply_proportions", None, host)
        self.assertIsNotNone(calls[-1][1]["height_cm"])
        card.act("weave_type", "SATIN", host)
        card.act("bake_textile", None, host)
        self.assertIsNone(calls[-1][1]["relief"])
        card.act("done", None, host)
        self.assertTrue(host.closed)


if __name__ == "__main__":
    unittest.main()
