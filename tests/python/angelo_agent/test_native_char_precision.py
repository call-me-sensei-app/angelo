# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for the Character Modeling Precision Pack (Lane L3, no Blender required).

Covers:
1. Dependency-free NO_NUMPY_OK importability of ``char_precision_spec`` and ``char_precision_card``.
2. Centripetal Catmull-Rom Set Flow curvature accuracy on curved circular arcs.
3. Quaternion geodesic distance (antipodal invariance), multi-pose regularized RBF weight exactness
   (1.0 at each authored pose, 0.0 at rest, smooth intermediate blend), exact inverse-LBS rest-space
   corrective math, and L<->R X-mirror delta transfer.
4. 5-View orthographic silhouette rasterization, IoU, outline mm error, and 3D IN/OUT gap detection.
5. ``CharPrecisionCard`` LTR & RTL layout geometry, collapsed height <= 535 px, disclosures, and actions.
6. Closed typed schemas, references, kind notes, learn routes, and cross-field refusals for all 4 verbs.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import math
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from host_test_policy import required_skip  # noqa: E402
from angelo_agent import card_kit as kit, char_precision_card as card_mod, char_precision_spec as spec  # noqa: E402
from angelo_agent import kind_notes, learn_routes, ui_text  # noqa: E402
from angelo_agent.action_catalog import (  # noqa: E402
    affected_references,
    resource_dependencies,
    validate_operation,
    written_references,
)
from test_native_cloth_refit import VIEW  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None

OBJ_HERO = "doc:object:hero_mesh"
OBJ_ARM = "doc:object:hero_arm"
OBJ_REF = "doc:object:hero_ref"
OBJ_POSED = "doc:object:hero_posed"


class CharPrecisionSpecAndSchemaTests(unittest.TestCase):
    def test_bare_import_without_numpy(self):
        code = (
            "import sys; sys.path.insert(0, %r); sys.modules['numpy'] = None; "
            "from angelo_agent import char_precision_spec, char_precision_card; "
            "assert len(char_precision_spec.CHAR_PRECISION_SCHEMAS) == 4; "
            "assert char_precision_card.KIND == 'char_precision'"
        ) % str(ROOT / "scripts/addons_core")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_schemas_references_notes_and_refusals(self):
        op_flow = validate_operation({
            "kind": "mesh_set_flow",
            "target": OBJ_HERO,
            "parameters": {"edge_indices": [0, 1, 2], "strength": 1.0, "iterations": 2},
        })
        self.assertEqual(op_flow["parameters"]["index_scope"], "INITIAL")
        self.assertTrue(resource_dependencies(op_flow)["private_mesh"])

        op_ext = validate_operation({
            "kind": "mesh_smart_extrude",
            "target": OBJ_HERO,
            "parameters": {"face_indices": [0], "distance": 0.08},
        })
        self.assertEqual(op_ext["parameters"]["merge_threshold_mm"], 1.0)
        self.assertEqual(written_references(op_ext), (OBJ_HERO,))

        op_rbf = validate_operation({
            "kind": "pose_rbf_corrective",
            "target": OBJ_HERO,
            "parameters": {
                "armature": OBJ_ARM, "bone_name": "UpperArm.L", "source": OBJ_POSED,
                "shape_key_name": "Corr_Shoulder_L", "mirror_x": True,
            },
        })
        self.assertEqual(affected_references(op_rbf), (OBJ_HERO, OBJ_ARM, OBJ_POSED))

        op_aud = validate_operation({
            "kind": "ref_board_audit",
            "target": OBJ_HERO,
            "parameters": {"reference": OBJ_REF, "views": ["FRONT", "LEFT", "TOP"]},
        })
        self.assertEqual(affected_references(op_aud), (OBJ_HERO, OBJ_REF))

        bad_ops = [
            {"kind": "mesh_smart_extrude", "target": OBJ_HERO, "parameters": {"face_indices": [0], "distance": 0.0}},
            {"kind": "mesh_smart_extrude", "target": OBJ_HERO, "parameters": {"face_indices": [0], "distance": 0.1, "direction": [0, 0, 0]}},
            {"kind": "pose_rbf_corrective", "target": OBJ_HERO, "parameters": {"bone_name": "   "}},
            {"kind": "pose_rbf_corrective", "target": OBJ_HERO, "parameters": {"armature": OBJ_HERO, "bone_name": "Arm.L"}},
            {"kind": "ref_board_audit", "target": OBJ_HERO, "parameters": {"reference": OBJ_HERO}},
        ]
        for bad in bad_ops:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation(bad)

        for kind in spec.CHAR_PRECISION_KINDS:
            self.assertTrue(kind_notes.note(kind), kind)
            self.assertIn(kind, learn_routes.answered())


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class CharPrecisionMathTests(unittest.TestCase):
    def test_catmull_rom_flow_fits_circular_arc_without_flattening(self):
        from angelo_agent.poly_flow_extrude import compute_catmull_rom_flow_point

        r = 0.20
        angles = (-0.6, -0.2, 0.2, 0.6)
        pts = [(r * math.cos(a), r * math.sin(a), 0.0) for a in angles]
        mid = compute_catmull_rom_flow_point(*pts)
        # True arc midpoint is at angle 0.0 -> (0.20, 0.0, 0.0); linear chord would flatten to 0.1960 m.
        linear_x = 0.5 * (pts[1][0] + pts[2][0])
        self.assertGreater(float(mid[0]), linear_x + 0.003)
        self.assertAlmostEqual(float(mid[0]), r, delta=0.001)
        self.assertAlmostEqual(float(mid[1]), 0.0, delta=1e-6)

    def test_pose_space_rbf_exact_multi_pose_inverse_lbs_and_mirror(self):
        from angelo_agent.pose_space_rbf import (
            compute_rest_space_corrective,
            mirror_corrective_deltas_x,
            mirror_quat_x,
            quat_geodesic_angle,
            solve_rbf_weights,
        )

        # Antipodal invariance: q and -q represent the exact same rotation (0 rad apart)
        q_raise = [math.cos(math.radians(45)), 0.0, 0.0, math.sin(math.radians(45))]
        q_fwd = [math.cos(math.radians(45)), math.sin(math.radians(45)), 0.0, 0.0]
        self.assertAlmostEqual(quat_geodesic_angle(q_raise, [-c for c in q_raise]), 0.0, places=6)
        self.assertAlmostEqual(quat_geodesic_angle([1, 0, 0, 0], q_raise), math.radians(90), places=5)

        # Multi-pose RBF weights: 0 at rest, ~1.0 at own pose, ~0 at orthogonal pose, smooth in between
        for kernel in spec.RBF_KERNELS:
            w_rest = solve_rbf_weights([q_raise, q_fwd], [1, 0, 0, 0], kernel=kernel, radius_rad=0.8)
            w_p1 = solve_rbf_weights([q_raise, q_fwd], q_raise, kernel=kernel, radius_rad=0.8)
            w_p2 = solve_rbf_weights([q_raise, q_fwd], q_fwd, kernel=kernel, radius_rad=0.8)
            q_mid = np.array(q_raise) + np.array(q_fwd)
            w_mid = solve_rbf_weights([q_raise, q_fwd], q_mid, kernel=kernel, radius_rad=0.8)
            with self.subTest(kernel=kernel):
                self.assertTrue(np.allclose(w_rest, [0.0, 0.0], atol=1e-5))
                self.assertGreater(float(w_p1[0]), 0.99)
                self.assertLess(float(w_p1[1]), 0.02)
                self.assertGreater(float(w_p2[1]), 0.99)
                self.assertLess(float(w_p2[0]), 0.02)
                self.assertGreater(float(w_mid[0]), 0.15)
                self.assertGreater(float(w_mid[1]), 0.15)

        # Exact inverse LBS round-trip: M * (rest + delta) == posed_target
        rest = np.array([[0.2, 0.0, 1.4], [-0.2, 0.0, 1.4], [0.0, -0.1, 1.3]], dtype=np.float64)
        theta = math.radians(60.0)
        c, s = math.cos(theta), math.sin(theta)
        M = np.array([[c, -s, 0.0, 0.05], [s, c, 0.0, -0.02], [0.0, 0.0, 1.0, 0.01], [0, 0, 0, 1]], dtype=np.float64)
        mats = np.repeat(M[None, :, :], len(rest), axis=0)
        sculpt_posed = (rest @ M[:3, :3].T + M[:3, 3]) + np.array([[0.015, -0.008, 0.005], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]])
        deltas = compute_rest_space_corrective(rest, sculpt_posed, mats)
        reconstructed = ((rest + deltas) @ M[:3, :3].T + M[:3, 3])
        self.assertTrue(np.allclose(reconstructed, sculpt_posed, atol=1e-8))

        # L<->R X-mirroring maps vertex 0 (+0.2) onto vertex 1 (-0.2) with negated X delta
        mir_d, matched = mirror_corrective_deltas_x(rest, deltas)
        self.assertEqual(matched, 1)
        self.assertAlmostEqual(float(mir_d[1, 0]), -float(deltas[0, 0]), places=6)
        self.assertAlmostEqual(float(mir_d[1, 1]), float(deltas[0, 1]), places=6)
        self.assertAlmostEqual(float(mir_d[1, 2]), float(deltas[0, 2]), places=6)
        mq = mirror_quat_x(q_raise)
        self.assertAlmostEqual(float(mq[3]), -float(q_raise[3]), places=6)

    def test_five_view_ortho_silhouette_audit_and_gap_detection(self):
        from angelo_agent.ref_board_overlay import audit_meshes_five_views

        # Build a clean symmetric box mesh centered at origin
        verts = np.array([
            [-0.2, -0.15, 0.0], [0.2, -0.15, 0.0], [0.2, 0.15, 0.0], [-0.2, 0.15, 0.0],
            [-0.2, -0.15, 0.5], [0.2, -0.15, 0.5], [0.2, 0.15, 0.5], [-0.2, 0.15, 0.5],
        ], dtype=np.float64)
        tris = np.array([
            [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
            [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
            [1, 2, 6], [1, 6, 5], [3, 0, 4], [3, 4, 7],
        ], dtype=np.int32)

        # Identical reference => 1.000 IoU and 0.0 mm error on all 5 views
        exact = audit_meshes_five_views(verts, tris, verts, tris, resolution=96)
        self.assertTrue(exact["passed"])
        self.assertAlmostEqual(exact["min_iou"], 1.0, places=4)
        self.assertAlmostEqual(exact["worst_p95_mm"], 0.0, places=3)
        self.assertEqual(len(exact["gaps_in"]), 0)
        self.assertEqual(len(exact["gaps_out"]), 0)

        # Expand +X side by +6 cm => asymmetric gap detected with OUT markers
        deformed = verts.copy()
        deformed[deformed[:, 0] > 0.0, 0] += 0.06
        diff = audit_meshes_five_views(deformed, tris, verts, tris, resolution=96, iou_min=0.95)
        self.assertFalse(diff["passed"])
        self.assertLess(diff["views"]["FRONT"]["iou"], 0.92)
        self.assertGreater(len(diff["gaps_out"]), 0)

    def test_export_pre_review_audit_sheet_expands_tilde_before_require_writable(self):
        from angelo_agent import owned_paths, ref_board_overlay as ref_ov

        seen = []

        def _deny(path):
            seen.append(path)
            raise PermissionError("blocked")

        report = {"mode": "SELF_SYMMETRY", "min_iou": 1.0, "worst_p95_mm": 0.0, "tri_count": 12, "passed": True}
        with mock.patch.object(owned_paths, "require_writable", side_effect=_deny):
            with self.assertRaises(PermissionError):
                ref_ov.export_pre_review_audit_sheet(None, report, out_path="~/angelo_tilde_audit.json")
        self.assertEqual(len(seen), 1)
        expected = Path(os.path.abspath(os.path.expanduser("~/angelo_tilde_audit.json")))
        self.assertEqual(Path(seen[0]), expected)
        self.assertFalse(str(seen[0]).startswith("~"))


class CharPrecisionCardTests(unittest.TestCase):
    def tearDown(self):
        card_mod.SESSION["collapsed"] = None
        card_mod.SESSION["anchor"] = None

    def _source(self, mesh="HeroHead", ref="HeroRef", arm="HeroRig", overlay=False):
        calls = []
        snap = card_mod.Snapshot(mesh_name=mesh, ref_name=ref, armature_name=arm, tri_count=6400, overlay_active=overlay)
        return SimpleNamespace(
            snapshot=lambda: snap,
            apply=lambda action, opts, _h: (calls.append((action, dict(opts))), (True, "success", "OK", ""))[1],
            calls=calls,
        )

    def test_card_ltr_rtl_compact_height_and_disclosures(self):
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
        src = self._source()
        card = card_mod.CharPrecisionCard(src)

        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertLessEqual(plan.card[3], 535.0, "Collapsed card too tall: %.1f" % plan.card[3])
                actions = plan.hit_actions()
                for act in ("retopo_draw", "set_flow", "flow_connect", "smart_extrude", "toggle_rbf", "toggle_audit", "done"):
                    self.assertIn(act, actions)

        card.act("flow_connect", None, host)
        self.assertEqual(src.calls[-1][0], "flow_connect")

        card.act("toggle_rbf", None, host)
        card.act("kernel", "MULTIQUADRIC", host)
        card.act("capture_rbf", None, host)
        self.assertEqual(src.calls[-1][0], "capture_rbf")
        self.assertEqual(src.calls[-1][1]["kernel"], "MULTIQUADRIC")

        card.act("toggle_audit", None, host)
        card.act("run_audit", None, host)
        self.assertEqual(src.calls[-1][0], "run_audit")
        card.act("polish_hair_layers", None, host)
        self.assertEqual(src.calls[-1][0], "polish_hair_layers")
        card.act("load_ref_images", None, host)
        self.assertEqual(src.calls[-1][0], "load_ref_images")
        card.act("export_audit_sheet", None, host)
        self.assertEqual(src.calls[-1][0], "export_audit_sheet")


if __name__ == "__main__":
    unittest.main()
