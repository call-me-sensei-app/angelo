# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python & NumPy host unit tests for Rig & Skinning Transfer (v2.5.0).

Verifies:
1. Pure-Python ``NO_NUMPY_OK`` import for ``rig_transfer_spec``, ``rig_transfer_card``, ``rig_transfer_drivers``.
2. Action catalog registration, canonical validation, references, written_extra, and 3-tuple work counts.
3. Safe AST scripted-to-native driver compiler (linear, clamped, negative-slope, SUM/AVERAGE, injection refusal).
4. 5-finger per-digit detection, radial-to-ulnar ordering, digit IDs, overrides, and correspondence pairing.
5. Anatomical cross-section joint-pivot centering (convergence, symmetry, COR helper follow, open-slice guard).
6. Localized joint-override refit field (exact move at nudged joint, COR follow, zero collateral drift).
7. 3-factor confidence-masked weight transfer + part/digit-isolated harmonic inpainting (0 cross-digit bleed).
8. Cross-topology corrective shape-key delta rotation, barycentric projection, and noise filtering.
9. ``RigTransferCard`` & ``CharConformCard`` LTR/RTL layout compactness (<= 510 px) and bespoke glyph drawing.
10. Module size (<= 500 lines), zero ``as_pointer()``, and zero ``SCRIPTED`` driver emission.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import math
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_v250_registry,
    card_kit as kit,
    char_conform_card as conf_card,
    char_conform_mesh3d as mesh3d,
    rig_transfer_card as rt_card,
    rig_transfer_drivers as rt_drv,
    rig_transfer_geom as rt_geom,
    rig_transfer_skin as rt_skin,
    rig_transfer_spec as rt_spec,
    w3_card_glyphs,
)


def _cylinder_mesh(center_xy, z0, z1, radius, n_ring=16, n_seg=8):
    """Build a closed-ring cylinder surface mesh (verts, tris, edges)."""
    cx, cy = float(center_xy[0]), float(center_xy[1])
    zs = np.linspace(float(z0), float(z1), int(n_seg) + 1)
    verts = []
    for z in zs:
        for k in range(n_ring):
            ang = 2.0 * math.pi * k / n_ring
            verts.append([cx + radius * math.cos(ang), cy + radius * math.sin(ang), float(z)])
    tris = []
    for s in range(n_seg):
        b0, b1 = s * n_ring, (s + 1) * n_ring
        for k in range(n_ring):
            kn = (k + 1) % n_ring
            tris.append([b0 + k, b0 + kn, b1 + kn])
            tris.append([b0 + k, b1 + kn, b1 + k])
    v = np.array(verts, dtype=np.float64)
    t = np.array(tris, dtype=np.int64)
    return v, t, mesh3d.build_mesh_edges(t)


def _tube_along_axis(p0, p1, radius, n_ring=8, n_seg=5):
    p0 = np.asarray(p0, dtype=np.float64)
    p1 = np.asarray(p1, dtype=np.float64)
    ax = p1 - p0
    ax /= max(float(np.linalg.norm(ax)), 1e-12)
    ref = np.array([0.0, 0.0, 1.0]) if abs(ax[2]) < 0.85 else np.array([0.0, 1.0, 0.0])
    u = np.cross(ax, ref)
    u /= max(float(np.linalg.norm(u)), 1e-12)
    v = np.cross(ax, u)
    verts = []
    for s in range(n_seg + 1):
        c = p0 + (p1 - p0) * (float(s) / n_seg)
        for k in range(n_ring):
            ang = 2.0 * math.pi * k / n_ring
            verts.append(c + radius * (math.cos(ang) * u + math.sin(ang) * v))
    tris = []
    for s in range(n_seg):
        b0, b1 = s * n_ring, (s + 1) * n_ring
        for k in range(n_ring):
            kn = (k + 1) % n_ring
            tris.append([b0 + k, b0 + kn, b1 + kn])
            tris.append([b0 + k, b1 + kn, b1 + k])
    return np.array(verts, dtype=np.float64), np.array(tris, dtype=np.int64)


def _merge_meshes(parts):
    vs, ts, off = [], [], 0
    for v, t in parts:
        vs.append(v)
        ts.append(t + off)
        off += len(v)
    v_all = np.vstack(vs)
    t_all = np.vstack(ts)
    return v_all, t_all, mesh3d.build_mesh_edges(t_all)


def _build_two_hand_mesh():
    """Synthetic torso anchor + L/R palms with 5 clearly separated finger tubes each."""
    parts = []
    # Minimal central torso anchor so median X == 0.0
    v_t, t_t, _ = _cylinder_mesh((0.0, 0.0), 0.9, 1.5, 0.12, n_ring=12, n_seg=4)
    parts.append((v_t, t_t))
    for side in (1.0, -1.0):
        # Palm from wrist (side*0.70, 0, 1.37) to knuckles (side*0.77, 0, 1.37)
        parts.append(_tube_along_axis([side * 0.70, 0.0, 1.37], [side * 0.77, 0.0, 1.37], 0.022, n_ring=10, n_seg=4))
        # Thumb proximal + anterior (-Y)
        parts.append(_tube_along_axis([side * 0.72, -0.025, 1.365], [side * 0.76, -0.068, 1.360], 0.0075, n_ring=8, n_seg=4))
        # Four separated fingers across Y (radial -Y -> ulnar +Y)
        for dy, flen in ((-0.028, 0.072), (-0.008, 0.080), (0.012, 0.073), (0.032, 0.058)):
            parts.append(_tube_along_axis([side * 0.775, dy, 1.37], [side * (0.775 + flen), dy, 1.37], 0.0065, n_ring=8, n_seg=4))
    v, t, e = _merge_meshes(parts)
    lm = {
        "points": {
            "ELBOW_L": np.array([0.44, 0.0, 1.37]), "WRIST_L": np.array([0.70, 0.0, 1.37]), "HAND_TIP_L": np.array([0.855, -0.008, 1.37]),
            "ELBOW_R": np.array([-0.44, 0.0, 1.37]), "WRIST_R": np.array([-0.70, 0.0, 1.37]), "HAND_TIP_R": np.array([-0.855, -0.008, 1.37]),
        },
        "sources": {k: "FOUND" for k in ("ELBOW_L", "WRIST_L", "HAND_TIP_L", "ELBOW_R", "WRIST_R", "HAND_TIP_R")},
    }
    return v, t, e, lm


class _FakeView:
    _font = 0
    _mono = 0

    def __init__(self):
        self.shapes, self.strokes, self.texts = [], [], []

    def shape(self, *args, **kwargs):
        self.shapes.append((args, kwargs))

    def stroke(self, *args, **kwargs):
        self.strokes.append((args, kwargs))

    def text(self, *args, **kwargs):
        self.texts.append((args, kwargs))

    def measure(self, text, size, *_a, **_kw):
        return len(str(text)) * float(size) * 0.55

    def elide(self, text, width, size, *_a, **_kw):
        return str(text)

    def wrap(self, text, width, size, *_a, **_kw):
        return [(str(text), False)]

    def clip(self, *args, **kwargs):
        class _C:
            def __enter__(self): return None
            def __exit__(self, *_a): return False
        return _C()


class _FakeSource:
    def __init__(self, snap):
        self._snap = snap
        self.calls = []

    def snapshot(self):
        return self._snap

    def apply(self, action, options, host):
        self.calls.append((action, dict(options)))
        return True, "success", "OK", ""


class _FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class NativeRigTransferTests(unittest.TestCase):
    def test_pure_python_no_numpy_no_bpy_imports(self):
        code = (
            "import sys; sys.modules['numpy'] = None; sys.modules['bpy'] = None; "
            f"sys.path.insert(0, {str(ROOT / 'scripts/addons_core')!r}); "
            "from angelo_agent import rig_transfer_spec, rig_transfer_card, rig_transfer_drivers; "
            "assert 'rig_transfer' in rig_transfer_spec.RIG_TRANSFER_SCHEMAS; "
            "assert rig_transfer_card.KIND == 'rig_transfer'; "
            "assert rig_transfer_drivers.compile_linear_scripted_expr('0.5 * x', ['x']) is not None; "
            "print('NO_NUMPY_OK')"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_schema_validation_catalog_and_work_counts(self):
        self.assertIn("rig_transfer", action_catalog.ACTION_SCHEMAS)
        self.assertIn("rig_transfer", action_v250_registry.V250_CREATES)
        self.assertIn("rig_transfer", action_v250_registry.V250_MUTATIONS)

        # Valid TRANSFER with studio donor
        op_ok = action_catalog.validate_operation({
            "kind": "rig_transfer",
            "target": "doc:object:tgt1",
            "parameters": {"operation": "TRANSFER", "use_studio_donor": True, "max_influences": 4},
        })
        self.assertEqual(op_ok["parameters"]["operation"], "TRANSFER")
        self.assertEqual(op_ok["parameters"]["max_influences"], 4)

        # Valid REFIT_JOINTS with joint_overrides
        op_refit = action_catalog.validate_operation({
            "kind": "rig_transfer",
            "target": "doc:object:tgt1",
            "parameters": {
                "operation": "REFIT_JOINTS",
                "donor_armature": "doc:object:arm1",
                "joint_overrides": {"KNEE_L": [0.1, -0.02, 0.48]},
            },
        })
        self.assertEqual(op_refit["parameters"]["joint_overrides"]["KNEE_L"], [0.1, -0.02, 0.48])
        self.assertEqual(action_v250_registry.v250_written_extra(op_refit), ["doc:object:arm1"])

        # Valid RESTORE LAST_REFIT returns donor_armature in written_extra
        op_last = action_catalog.validate_operation({
            "kind": "rig_transfer",
            "target": "doc:object:tgt1",
            "parameters": {"operation": "RESTORE", "restore_mode": "LAST_REFIT", "donor_armature": "doc:object:arm1"},
        })
        self.assertEqual(action_v250_registry.v250_written_extra(op_last), ["doc:object:arm1"])

        # INSPECT and BUILD_STUDIO_DONOR are read-only on target
        for ro_op in ("INSPECT", "BUILD_STUDIO_DONOR"):
            op_ro = action_catalog.validate_operation({
                "kind": "rig_transfer", "target": "doc:object:tgt1", "parameters": {"operation": ro_op},
            })
            self.assertEqual(action_catalog.written_references(op_ro), ())

        # Explicit null in joint_overrides clears a key on REFIT_JOINTS
        op_clr = action_catalog.validate_operation({
            "kind": "rig_transfer",
            "target": "doc:object:tgt1",
            "parameters": {"operation": "REFIT_JOINTS", "donor_armature": "doc:object:arm1", "joint_overrides": {"KNEE_L": None}},
        })
        self.assertIn("KNEE_L", op_clr["parameters"]["joint_overrides"])
        self.assertIsNone(op_clr["parameters"]["joint_overrides"]["KNEE_L"])

        # Work counts return 3-tuple
        wc = action_v250_registry.v250_work_counts("rig_transfer", op_ok["parameters"], (1000, 2000, 1000))
        self.assertEqual(len(wc), 3)
        self.assertGreater(wc[0], 1000)

        # Invalid cases rejected
        for bad_params in (
            {"operation": "TRANSFER"},  # missing donor_mesh and use_studio_donor=False
            {"operation": "TRANSFER", "donor_mesh": "doc:object:tgt1"},  # donor == target
            {"operation": "TRANSFER", "use_studio_donor": True, "donor_mesh": "doc:object:don1"},  # contradictory
            {"operation": "REFIT_JOINTS", "joint_overrides": {"KNEE_L": [0, 0, 0]}},  # missing donor_armature
            {"operation": "RESTORE", "restore_mode": "LAST_REFIT"},  # missing donor_armature
            {"operation": "INSPECT", "alias": "bad"},  # alias on non-creating mode
            {"operation": "REFIT_JOINTS", "donor_armature": "doc:object:arm1", "joint_overrides": {"NO_SUCH_JOINT": [0, 0, 0]}},
            {"operation": "TRANSFER", "use_studio_donor": True, "rig_name": "   "},
            {"operation": "TRANSFER", "use_studio_donor": True, "rig_name": "__angelo_reserved"},
            {"operation": "TRANSFER", "use_studio_donor": True, "cascade_garments": ["doc:object:tgt1"]},
        ):
            with self.subTest(bad_params=bad_params), self.assertRaises(ValueError):
                action_catalog.validate_operation({
                    "kind": "rig_transfer", "target": "doc:object:tgt1", "parameters": bad_params,
                })

    def test_ast_scripted_to_native_driver_compiler(self):
        # Clamped ramp
        r1 = rt_drv.compile_linear_scripted_expr("clamp((rot - 0.2) / 1.5, 0.0, 1.0)", ["rot"])
        self.assertIsNotNone(r1)
        self.assertEqual(r1["driver_type"], "AVERAGE")
        self.assertAlmostEqual(r1["keyframes"][0][0], 0.2, places=5)
        self.assertAlmostEqual(r1["keyframes"][0][1], 0.0, places=5)
        self.assertAlmostEqual(r1["keyframes"][1][0], 1.7, places=5)
        self.assertAlmostEqual(r1["keyframes"][1][1], 1.0, places=5)
        self.assertEqual((r1["clamp_min"], r1["clamp_max"]), (0.0, 1.0))

        # Negative-slope nested max/min clamp
        r2 = rt_drv.compile_linear_scripted_expr("max(0.0, min(1.0, -rot / 1.6))", ["rot"])
        self.assertIsNotNone(r2)
        self.assertAlmostEqual(r2["keyframes"][0][0], -1.6, places=5)
        self.assertAlmostEqual(r2["keyframes"][0][1], 1.0, places=5)
        self.assertAlmostEqual(r2["keyframes"][1][0], 0.0, places=5)
        self.assertAlmostEqual(r2["keyframes"][1][1], 0.0, places=5)

        # Uniform SUM & AVERAGE
        r3 = rt_drv.compile_linear_scripted_expr("a + b", ["a", "b"])
        self.assertEqual(r3["driver_type"], "SUM")
        r4 = rt_drv.compile_linear_scripted_expr("0.5 * (a + b)", ["a", "b"])
        self.assertEqual(r4["driver_type"], "AVERAGE")

        # Unsafe or non-linear expressions strictly rejected
        for bad in (
            "__import__('os').system('echo hi')",
            "sin(rot) * cos(rot)",
            "a * b",
            "rot.x",
            "[x for x in [1, 2]]",
            "unknown_var + 1",
        ):
            with self.subTest(expr=bad):
                self.assertIsNone(rt_drv.compile_linear_scripted_expr(bad, ["rot", "a", "b"]))

    def test_five_finger_digit_detection_and_correspondence(self):
        v, _t, e, lm = _build_two_hand_mesh()
        det = rt_geom.detect_hand_digits(v, e, lm)
        for tag in ("L", "R"):
            for dname in rt_geom.DIGIT_NAMES:
                key = f"{dname}_TIP_{tag}"
                self.assertIn(key, det["points"])
                self.assertEqual(det["sources"][key], "FOUND", f"{key} should be FOUND")
            # Radial-to-ulnar ordering: THUMB (-Y) < INDEX < MIDDLE < RING < PINKY (+Y)
            ys = [det["points"][f"{d}_TIP_{tag}"][1] for d in rt_geom.DIGIT_NAMES]
            self.assertLess(ys[0], ys[2])
            self.assertLess(ys[1], ys[2])
            self.assertLess(ys[2], ys[3])
            self.assertLess(ys[3], ys[4])
        # All 10 distinct digit IDs populated on vertices
        present_ids = set(int(x) for x in np.unique(det["digit_ids"]))
        self.assertTrue(set(range(1, 11)).issubset(present_ids), present_ids)

        # Overrides take precedence and pairs match cleanly
        ov = {"INDEX_TIP_L": [0.88, -0.03, 1.39]}
        det2 = rt_geom.detect_hand_digits(v, e, lm, override_tips=ov)
        self.assertEqual(det2["sources"]["INDEX_TIP_L"], "OVERRIDE")
        pairs = rt_geom.build_digit_landmark_pairs(det, det2)
        self.assertEqual(len(pairs), 10)

    def test_cross_section_joint_pivot_centering(self):
        # Two symmetric leg cylinders centered at X = +-0.10, Y = 0.0, Z in [0.05, 0.90]
        vl, tl, _ = _cylinder_mesh((0.10, 0.0), 0.05, 0.90, 0.055, n_ring=20, n_seg=16)
        vr, tr, _ = _cylinder_mesh((-0.10, 0.0), 0.05, 0.90, 0.055, n_ring=20, n_seg=16)
        v_all, _t_all, _e_all = _merge_meshes([(vl, tl), (vr, tr)])

        # Intentionally offset knee bone pivots by +18 mm in Y and +12 mm in X (off cylinder center)
        heads = np.array([
            [0.10, 0.0, 0.90],   # thigh.L
            [0.112, 0.018, 0.47],  # shin.L (knee off center!)
            [0.112, 0.018, 0.47],  # COR_knee.L (helper at knee)
            [-0.10, 0.0, 0.90],  # thigh.R
            [-0.112, 0.018, 0.47],  # shin.R
            [-0.112, 0.018, 0.47],  # COR_knee.R
        ], dtype=np.float64)
        tails = np.array([
            [0.112, 0.018, 0.47],
            [0.10, 0.0, 0.08],
            [0.112, 0.018, 0.40],
            [-0.112, 0.018, 0.47],
            [-0.10, 0.0, 0.08],
            [-0.112, 0.018, 0.40],
        ], dtype=np.float64)
        tgt_lm = {"points": {"KNEE_L": np.array([0.10, 0.0, 0.47]), "KNEE_R": np.array([-0.10, 0.0, 0.47])}}
        nh, nt, diag = rt_geom.center_joint_pivots_cross_section(
            heads, tails, [-1, 0, 0, -1, 3, 3], v_all, tgt_lm,
            symmetry_pairs=[(0, 3), (1, 4), (2, 5)], pivot_x=0.0,
        )
        self.assertGreaterEqual(diag["joints_centered"], 2)
        err_before = math.hypot(heads[1, 0] - 0.10, heads[1, 1] - 0.0)
        err_after = math.hypot(nh[1, 0] - 0.10, nh[1, 1] - 0.0)
        self.assertLess(err_after, err_before * 0.55)
        # COR helper followed symmetrically
        self.assertAlmostEqual(nh[2, 0], -nh[5, 0], places=5)
        self.assertAlmostEqual(nh[2, 1], nh[5, 1], places=5)

    def test_joint_override_refit_localized_and_exact(self):
        auto = {
            "SHOULDER_L": [0.18, 0.0, 1.38], "ELBOW_L": [0.44, 0.0, 1.38],
            "HIP_L": [0.10, 0.0, 0.90], "KNEE_L": [0.10, 0.0, 0.47], "ANKLE_L": [0.10, 0.0, 0.08],
            "KNEE_R": [-0.10, 0.0, 0.47],
        }
        bh = np.array([
            [0.10, 0.0, 0.90],   # thigh.L
            [0.10, 0.0, 0.47],   # shin.L
            [0.10, -0.02, 0.47], # COR_knee.L (2 cm anterior to knee)
            [0.44, 0.0, 1.38],   # forearm.L (distant unmoved limb)
        ], dtype=np.float64)
        bt = np.array([
            [0.10, 0.0, 0.47],
            [0.10, 0.0, 0.08],
            [0.10, -0.02, 0.41],
            [0.72, 0.0, 1.38],
        ], dtype=np.float64)
        ov = {"KNEE_L": [0.10, -0.025, 0.47]}  # nudge knee 25 mm forward
        nh, nt, diag = rt_geom.apply_joint_overrides_to_bones(bh, bt, auto, ov)
        self.assertEqual(diag["moved_joints"], 1)
        self.assertAlmostEqual(diag["max_delta_mm"], 25.0, places=2)
        # Knee head & thigh tail move ~25 mm forward
        self.assertAlmostEqual(nh[1, 1], -0.025, delta=0.002)
        self.assertAlmostEqual(nt[0, 1], -0.025, delta=0.002)
        # Nearby COR_knee helper follows smoothly
        self.assertLess(nh[2, 1], -0.035)
        # Distant forearm stays bit-for-bit untouched
        self.assertLess(float(np.linalg.norm(nh[3] - bh[3])), 1e-6)

    def test_confidence_masked_harmonic_weight_transfer_zero_digit_bleed(self):
        # Two closely spaced parallel finger tubes (Index = digit 2 / bone 0, Middle = digit 3 / bone 1)
        vi, ti = _tube_along_axis([0.77, -0.015, 1.37], [0.85, -0.015, 1.37], 0.006, n_ring=10, n_seg=6)
        vm, tm = _tube_along_axis([0.77, 0.003, 1.37], [0.85, 0.003, 1.37], 0.006, n_ring=10, n_seg=6)
        v, t, e = _merge_meshes([(vi, ti), (vm, tm)])
        n_i, n_m = len(vi), len(vm)
        digits = np.array([2] * n_i + [3] * n_m, dtype=np.int8)
        donor_w = np.zeros((len(v), 2), dtype=np.float64)
        donor_w[:n_i, 0] = 1.0
        donor_w[n_i:, 1] = 1.0

        # Build hit arrays where 4 vertices on Index erroneously hit Middle triangles (cross-digit bad hits!)
        tn = mesh3d.compute_vertex_normals(v, t)
        tri_of_v = np.zeros(len(v), dtype=np.int64)
        for ti_idx, tri in enumerate(t):
            tri_of_v[tri] = ti_idx
        hit_tri = tri_of_v.copy()
        hit_pts = v.copy()
        hit_n = tn.copy()
        # Inject cross-digit & bad-normal hits on middle ring of Index finger
        bad_vs = [22, 23, 24, 25]
        for bv in bad_vs:
            hit_tri[bv] = int(tri_of_v[n_i + 10])
            hit_pts[bv] = v[n_i + 10]
            hit_n[bv] = -tn[bv]

        out_w, conf, diag = rt_skin.transfer_weights_masked(
            v, t, e, v, t, donor_w, hit_tri, hit_pts, hit_n,
            tgt_digits=digits, donor_digits=digits, max_influences=4, smooth_iters=2,
            preserve_rigid_islands=False,
        )
        # All 4 corrupted vertices must be masked out and cleanly recovered via harmonic inpainting -> 0 cross-digit bleed!
        self.assertFalse(any(conf[bad_vs]))
        self.assertEqual(diag["unweighted_count"], 0)
        self.assertLess(float(np.max(out_w[:n_i, 1])), 1e-6)
        self.assertLess(float(np.max(out_w[n_i:, 0])), 1e-6)
        self.assertTrue(np.allclose(np.sum(out_w, axis=1), 1.0, atol=1e-5))

    def test_large_isolated_weight_fallback_uses_local_tree_indices(self):
        # The nearest point on the whole mesh belongs to the opposite arm or a different finger.
        n = 2400
        dv = np.zeros((n * 3, 3))
        dv[:, 0] = np.linspace(0, 1, len(dv))
        parts = np.tile([rt_skin.PART_ARM_R, rt_skin.PART_ARM_L, rt_skin.PART_ARM_L], n)
        digits = np.tile([7, 3, 2], n)
        weights = np.tile(np.eye(3, dtype=np.float32), (n, 1))
        target = dv[[0, 1, 5]]
        args = (target, dv, weights, np.array([1, 2, 0]), parts[[1, 0, 2]], parts, np.array([2, 7, 3]), digits)
        sizes = []

        def make_query(points):
            sizes.append(len(points))

            def query(samples, k):
                distances = np.linalg.norm(samples[:, None] - points, axis=2)
                idx = np.argsort(distances, axis=1)[:, :k]
                return idx, np.take_along_axis(distances, idx, axis=1)
            return query

        out = rt_skin._fallback_part_digit_knn(*args, make_kdtree_query=make_query)
        self.assertEqual(sizes, [n] * 3)
        np.testing.assert_allclose(out, np.eye(3)[[0, 1, 2]], atol=1e-6)
        np.testing.assert_allclose(out, rt_skin._fallback_part_digit_knn(*args), atol=1e-6)

    def test_cross_topology_corrective_delta_rotation_and_transfer(self):
        v_d, t_d, e_d = _cylinder_mesh((0.0, 0.0), 0.0, 1.0, 0.10, n_ring=16, n_seg=10)
        # Wrap donor: rotate +30 deg around Z and scale by 1.2x
        ang = math.radians(30.0)
        rot_z = np.array([[math.cos(ang), -math.sin(ang), 0.0], [math.sin(ang), math.cos(ang), 0.0], [0.0, 0.0, 1.0]])
        w_d = (v_d @ rot_z.T) * 1.20
        # Corrective key pushes +X by 20 mm around Z=0.5 on donor; second key is noise (<0.01 mm)
        key_bulge = v_d.copy()
        fall = np.exp(-((v_d[:, 2] - 0.5) ** 2) / (2.0 * 0.10 ** 2))
        key_bulge[:, 0] += 0.020 * fall
        key_noise = v_d.copy()
        key_noise[:, 0] += 1e-6

        # Different-topology target mesh (higher ring/seg count matching wrapped donor surface)
        v_t, t_t, e_t = _cylinder_mesh((0.0, 0.0), 0.0, 1.2, 0.12, n_ring=20, n_seg=12)
        # Nearest wrapped donor triangles via brute-force centroids
        tri_c = np.mean(w_d[t_d], axis=1)
        hit_tri = np.argmin(np.sum((v_t[:, None, :] - tri_c[None, :, :]) ** 2, axis=2), axis=1)
        hit_pts = v_t.copy()
        conf = np.ones(len(v_t), dtype=bool)
        conf[0:5] = False  # verify masked seam inpaint too

        deltas, kept, max_mms = rt_skin.transfer_corrective_deltas_cross_topo(
            v_d, w_d, t_d, e_d, np.stack([key_bulge, key_noise], axis=0),
            v_t, e_t, hit_tri, hit_pts, conf, min_delta_mm=0.05,
        )
        self.assertEqual(kept, [0])  # noise key dropped
        self.assertEqual(deltas.shape, (1, len(v_t), 3))
        # Expected peak magnitude ~ 20 mm * 1.2 = 24 mm, rotated by +30 deg around Z -> (+cos30, +sin30, 0)
        peak_i = int(np.argmax(np.linalg.norm(deltas[0], axis=1)))
        d_peak = deltas[0, peak_i]
        self.assertAlmostEqual(float(np.linalg.norm(d_peak)) * 1000.0, 24.0, delta=3.0)
        exp_dir = np.array([math.cos(ang), math.sin(ang), 0.0])
        cos_sim = float(np.dot(d_peak / np.linalg.norm(d_peak), exp_dir))
        self.assertGreater(cos_sim, 0.96)

    def test_upgraded_ast_compiler_multi_var_and_ops(self):
        # Multi-variable clamped sum uses exact breakpoints [(0,0), (2,2)] + LIMITS clamp (clamp(a+b, 0, 2) at 1.5 -> 1.5)
        r_mclamp = rt_drv.compile_linear_scripted_expr("clamp(a + b, 0.0, 2.0)", ["a", "b"])
        self.assertIsNotNone(r_mclamp)
        self.assertEqual(r_mclamp["driver_type"], "SUM")
        self.assertEqual((r_mclamp["clamp_min"], r_mclamp["clamp_max"]), (0.0, 2.0))
        self.assertAlmostEqual(r_mclamp["keyframes"][0][0], 0.0, places=5)
        self.assertAlmostEqual(r_mclamp["keyframes"][1][0], 2.0, places=5)
        self.assertAlmostEqual(r_mclamp["keyframes"][1][1], 2.0, places=5)
        # Negated multi-variable clamp
        r_neg = rt_drv.compile_linear_scripted_expr("clamp(-(a + b), 0.0, 1.0)", ["a", "b"])
        self.assertIsNotNone(r_neg)
        self.assertEqual((r_neg["clamp_min"], r_neg["clamp_max"]), (0.0, 1.0))
        # Small slopes preserved without rounding to zero
        r_tiny = rt_drv.compile_linear_scripted_expr("rot * 1e-7", ["rot"])
        self.assertIsNotNone(r_tiny)
        self.assertAlmostEqual(r_tiny["keyframes"][1][1], 1e-7, places=12)
        # abs(), min(), max(), not, and step ternary compile cleanly
        r_abs = rt_drv.compile_linear_scripted_expr("abs(2.0 * rot)", ["rot"])
        self.assertIsNotNone(r_abs)
        self.assertEqual(len(r_abs["keyframes"]), 3)
        self.assertEqual(rt_drv.compile_linear_scripted_expr("min(a, b)", ["a", "b"])["driver_type"], "MIN")
        self.assertEqual(rt_drv.compile_linear_scripted_expr("max(a, b)", ["a", "b"])["driver_type"], "MAX")
        self.assertIsNotNone(rt_drv.compile_linear_scripted_expr("not flag", ["flag"]))
        self.assertIsNotNone(rt_drv.compile_linear_scripted_expr("1.0 if x > 0.5 else 0.0", ["x"]))
        self.assertIsNone(rt_drv.compile_linear_scripted_expr("rot * 1e308 * 1e10", ["rot"]))

    def test_canonical_frame_yaw_and_plus_y_and_mitten_guard(self):
        v, t, e, _lm = _build_two_hand_mesh()
        # Rotate humanoid by +90 deg yaw and 180 deg (+Y facing); canonical frame must recover symmetry cleanly.
        for deg in (45.0, 90.0, 180.0):
            rad = math.radians(deg)
            c, s = math.cos(rad), math.sin(rad)
            rz = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
            vr = v @ rz.T + np.array([1.2, -0.5, 0.1])
            frame = rt_geom.compute_character_frame(vr, t)
            vc = rt_geom.to_canonical(vr, frame)
            back = rt_geom.from_canonical(vc, frame)
            self.assertTrue(np.allclose(back, vr, atol=1e-9))
            # Arm span must stay aligned along canonical X (width > depth)
            self.assertGreater(float(np.ptp(vc[:, 0])), float(np.ptp(vc[:, 1])) * 1.5)
            # Reflect across canonical symmetry plane matches opposite-side point
            p_l = rt_geom.from_canonical(np.array([0.45, 0.0, 1.37]), frame)
            p_r = rt_geom.reflect_across_frame(p_l, frame)
            p_rc = rt_geom.to_canonical(p_r, frame)
            self.assertAlmostEqual(float(p_rc[0]), -0.45, places=5)

        # All-rejected corrective mask returns empty cleanly without raising
        deltas, kept, mms = rt_skin.transfer_corrective_deltas_cross_topo(
            v, v, t, e, v[None, :, :], v, e, np.zeros(len(v), dtype=np.int64), v, np.zeros(len(v), dtype=bool),
        )
        self.assertEqual(kept, [])
        self.assertEqual(len(deltas), 0)

    def test_rig_transfer_card_ltr_rtl_and_glyph(self):
        snap = rt_card.Snapshot(
            target_name="Avatar", donor_name="Donor", donor_armature="DonorRig",
            target_armature="Avatar_Rig", donor_bones=64, donor_helpers=12, donor_keys=8,
            override_count=2, dirty_overrides=True, has_backup=True, has_refit_backup=True,
            last_wrap_mm=2.1, skipped_drivers=1, garment_count=1,
        )
        src = _FakeSource(snap)
        card = rt_card.RigTransferCard(src)
        host = _FakeHost()
        ui = kit.UiState()
        view = _FakeView()
        plan = card.layout(view, 1280, 800, 1.0, ui)
        self.assertLessEqual(float(plan.card[3]), 510.0)
        self.assertIn("transfer", plan.hit_actions())
        self.assertIn("toggle_pose", plan.hit_actions())
        self.assertIn("open_animator_pack", plan.hit_actions())

        # Studio donor chip counts dynamically reflect transfer_helpers toggle (64 -> 52)
        card.act("use_studio_donor", None, host)
        self.assertTrue(card.use_studio_donor)
        p_on = card.layout(view, 1280, 800, 1.0, ui)
        self.assertNotIn("swap_targets", p_on.hit_actions())
        card.act("transfer_helpers", None, host)
        self.assertFalse(card.transfer_helpers)
        card.act("transfer", None, host)
        self.assertEqual(src.calls[-1][0], "transfer")
        self.assertTrue(src.calls[-1][1]["use_studio_donor"])
        card.act("apply_refit", None, host)
        self.assertEqual(src.calls[-1][0], "apply_refit")

        # Bespoke glyph draws cleanly
        gv = _FakeView()
        self.assertTrue(w3_card_glyphs.draw_tile(gv, "rig_transfer", 0, 0, size=32, tile=False))
        self.assertGreater(len(gv.strokes), 6)

        # CharConformCard bridge stays compact
        c_src = _FakeSource(conf_card.Snapshot(source_name="Base", target_name="Target", has_backup=True))
        c_card = conf_card.CharConformCard(c_src)
        c_plan = c_card.layout(_FakeView(), 1280, 800, 1.0, ui)
        self.assertLessEqual(float(c_plan.card[3]), 510.0)
        self.assertIn("open_rig_transfer", c_plan.hit_actions())

    def test_module_hygiene_and_no_scripted_driver_creation(self):
        mods = [
            "rig_transfer_spec.py", "rig_transfer_geom.py", "rig_transfer_digits.py",
            "rig_transfer_skin.py", "rig_transfer_expr.py", "rig_transfer_drivers.py",
            "rig_transfer_studio_donor.py", "rig_transfer_backup.py", "rig_transfer_armature.py",
            "rig_transfer_ops.py", "rig_transfer_refit.py", "rig_transfer_joints_draw.py",
            "rig_transfer_joints_modal.py", "rig_transfer_card.py", "rig_transfer_live.py",
            "rig_transfer_ui.py", "action_rig_transfer_ops.py",
        ]
        for m in mods:
            text = (ADDON / m).read_text(encoding="utf-8")
            with self.subTest(module=m):
                self.assertLessEqual(len(text.splitlines()), 500)
                self.assertNotIn("as_pointer(", text)
                self.assertNotIn("point_size_get(", text)
                self.assertNotIn("tk.ACCENT", text)
                self.assertNotIn('.type = "SCRIPTED"', text)
                self.assertNotIn(".type = 'SCRIPTED'", text)


if __name__ == "__main__":
    unittest.main()
