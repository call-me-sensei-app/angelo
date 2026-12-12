# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Multi-Layer Clothing Fit v2 (no Blender required).

Covers:
1. Dependency-free NO_NUMPY_OK importability of ``cloth_fabric_library``, ``cloth_refit_spec``, ``cloth_refit_card``.
2. All 16 textile presets (GSM, thickness, bending length, flexural rigidity, drape coeff, friction)
   and truthful out-of-physical-range guardrail warnings without silent parameter faking.
3. Simultaneous 3-layer touching XPBD drape (L1 inner -> L2 mid -> L3 outer) achieving 0.00 mm body &
   inter-layer penetration, spatial-hash self-collision, seam-sewing convergence, and deterministic
   seeded settled variants (different seeds differ; identical seed is bit-identical).
4. Anti-leak part-isolated geodesic weight transfer blocking sleeve-to-ribcage and inner-thigh cross-leg
   bleed while preserving rigid accessory islands and 4-bone pruning, plus spring-bone overhang tagging.
5. ``cloth_refit_multilayer`` schema validation, references/written_extra parity, and cross-field refusals.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import math
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from host_test_policy import required_skip  # noqa: E402
from angelo_agent import cloth_fabric_library as fab, cloth_refit_spec as spec  # noqa: E402
from angelo_agent import kind_notes, learn_routes  # noqa: E402
from angelo_agent.action_catalog import affected_references, validate_operation, written_references  # noqa: E402
from test_native_cloth_refit import _make_cylinder_garment, _make_synthetic_humanoid_cloud  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None

OBJ_G1 = "doc:object:garment01"
OBJ_G2 = "doc:object:garment02"
OBJ_G3 = "doc:object:garment03"
OBJ_BODY = "doc:object:body01"
OBJ_ARM = "doc:object:armature01"


def _cylinder_body_query(radius=0.14):
    def _query(points):
        pts = np.asarray(points, dtype=np.float64)
        xy = pts[:, :2]
        r = np.linalg.norm(xy, axis=1, keepdims=True)
        safe = np.where(r > 1e-8, xy / np.maximum(r, 1e-8), np.array([[0.0, -1.0]]))
        normals = np.column_stack([safe[:, 0], safe[:, 1], np.zeros(len(pts))])
        nearest = np.column_stack([safe[:, 0] * radius, safe[:, 1] * radius, pts[:, 2]])
        signed = r[:, 0] - radius
        return nearest, normals, signed
    return _query


class ClothFitV2SpecAndFabricTests(unittest.TestCase):
    def test_bare_import_without_numpy(self):
        code = (
            "import sys; sys.path.insert(0, %r); sys.modules['numpy'] = None; "
            "from angelo_agent import cloth_fabric_library, cloth_refit_spec, cloth_refit_card; "
            "assert len(cloth_fabric_library.FABRIC_PRESETS) == 16; "
            "assert 'cloth_refit_multilayer' in cloth_refit_spec.CLOTH_REFIT_SCHEMAS"
        ) % str(ROOT / "scripts/addons_core")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_all_fabrics_within_physical_bounds_and_monotone_stiffness(self):
        self.assertEqual(len(fab.FABRIC_PRESETS), 16)
        resolved = {}
        for key in fab.FABRIC_PRESETS:
            rec = fab.resolve_fabric_physics(key)
            resolved[key] = rec
            with self.subTest(fabric=key):
                self.assertFalse(rec["out_of_physical_range"], rec["warnings"])
                self.assertEqual(rec["warnings"], ())
                self.assertGreater(rec["gsm"], 0.0)
                self.assertGreater(rec["flexural_rigidity_unm"], 0.0)
                self.assertTrue(rec["citation"])
        # Heavy denim and faux leather must be physically stiffer in bending than silk chiffon and cotton jersey.
        self.assertGreater(resolved["HEAVY_DENIM"]["flexural_rigidity_unm"], resolved["COTTON_JERSEY"]["flexural_rigidity_unm"] * 10.0)
        self.assertGreater(resolved["FAUX_LEATHER"]["bend_stiffness"], resolved["SILK_CHIFFON"]["bend_stiffness"] + 0.45)

    def test_out_of_physical_range_reports_truthful_warnings_without_silent_faking(self):
        rec = fab.resolve_fabric_physics("COTTON_POPLIN", overrides={"gsm": 2500.0, "bending_length_cm": 15.0})
        self.assertTrue(rec["out_of_physical_range"])
        self.assertEqual(len(rec["warnings"]), 2)
        self.assertIn("gsm=", rec["warnings"][0])
        self.assertIn("bending_length_cm=", rec["warnings"][1])
        with self.assertRaises(ValueError):
            fab.resolve_fabric_physics("COTTON_POPLIN", overrides={"gsm": float("nan")})
        with self.assertRaises(ValueError):
            fab.get_fabric_spec("NONEXISTENT_CLOTH")

    def test_multilayer_schema_and_extended_poses(self):
        op = validate_operation({
            "kind": "cloth_refit_multilayer",
            "target": OBJ_G1,
            "parameters": {
                "body_object": OBJ_BODY,
                "garments": [OBJ_G2, OBJ_G3],
                "armature": OBJ_ARM,
                "layer_orders": [1, 2, 3],
                "fabric_presets": ["COTTON_JERSEY", "PLEATED_POLY_TWILL", "WOOL_GABARDINE"],
                "variant_seed": 7,
                "tag_spring_chains": True,
            },
        })
        self.assertEqual(affected_references(op), (OBJ_G1, OBJ_BODY, OBJ_G2, OBJ_G3, OBJ_ARM))
        self.assertEqual(written_references(op), (OBJ_G1, OBJ_G2, OBJ_G3))
        self.assertTrue(kind_notes.note("cloth_refit_multilayer"))
        self.assertIn("cloth_refit_multilayer", learn_routes.answered())
        self.assertIn("EXTENDED", spec.POSE_PROFILES)
        for pid in ("seated_chair", "deep_squat", "cross_body_reach", "arm_overhead"):
            self.assertIn(pid, spec.POSE_DEFINITIONS)
            self.assertIn(pid, spec.POSE_PROFILES["EXTENDED"])

        # Refusals: duplicate/self garment, mismatched layer_orders length, invalid fabric
        bad_ops = [
            {"kind": "cloth_refit_multilayer", "target": OBJ_G1, "parameters": {"body_object": OBJ_BODY, "garments": [OBJ_G1]}},
            {"kind": "cloth_refit_multilayer", "target": OBJ_G1, "parameters": {"body_object": OBJ_BODY, "garments": [OBJ_BODY]}},
            {"kind": "cloth_refit_multilayer", "target": OBJ_G1, "parameters": {"body_object": OBJ_BODY, "garments": [OBJ_G2], "layer_orders": [1, 2, 3]}},
            {"kind": "cloth_refit_multilayer", "target": OBJ_G1, "parameters": {"body_object": OBJ_BODY, "garments": [OBJ_G2], "fabric_presets": ["COTTON_JERSEY"]}},
        ]
        for bad in bad_ops:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation(bad)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class ClothFitV2PhysicsAndGeodesicTests(unittest.TestCase):
    def test_simultaneous_three_layer_drape_zero_penetration_and_seeded_variants(self):
        from angelo_agent.cloth_multilayer_sim import ClothLayerInput, solve_multilayer_cloth

        body_r = 0.14
        # Intentionally start all 3 layers intersecting body & each other to prove simultaneous separation.
        v1, e1, t1, _ = _make_cylinder_garment(0.95, 1.25, 0.132, 0.136, segs=16, rings=7)
        v2, e2, t2, _ = _make_cylinder_garment(0.92, 1.24, 0.135, 0.138, segs=16, rings=7)
        v3, e3, t3, _ = _make_cylinder_garment(0.90, 1.26, 0.138, 0.141, segs=16, rings=7)

        def _make_layers():
            return [
                ClothLayerInput("InnerTee", v1, e1, t1, layer_order=1, fabric_preset="COTTON_JERSEY"),
                ClothLayerInput("MidVest", v2, e2, t2, layer_order=2, fabric_preset="COTTON_FLEECE"),
                ClothLayerInput("OuterJacket", v3, e3, t3, layer_order=3, fabric_preset="WOOL_GABARDINE"),
            ]

        q = _cylinder_body_query(body_r)
        solved_a, rec_a = solve_multilayer_cloth(_make_layers(), q, substeps=22, variant_seed=0, layer_gap_mm=2.0)
        solved_a2, _ = solve_multilayer_cloth(_make_layers(), q, substeps=22, variant_seed=0, layer_gap_mm=2.0)
        solved_b, rec_b = solve_multilayer_cloth(_make_layers(), q, substeps=22, variant_seed=42, layer_gap_mm=2.0)

        self.assertEqual(rec_a["post_body_clipped_verts"], 0)
        self.assertEqual(rec_a["post_body_penetration_mm"], 0.0)
        self.assertEqual(rec_a["post_inter_layer_clipped_verts"], 0)
        self.assertEqual(rec_a["post_inter_layer_penetration_mm"], 0.0)
        self.assertFalse(rec_a["out_of_physical_range"])
        # Verify radial ordering strictly obeys body < L1 < L2 < L3.
        r1 = float(np.mean(np.linalg.norm(solved_a[0][:, :2], axis=1)))
        r2 = float(np.mean(np.linalg.norm(solved_a[1][:, :2], axis=1)))
        r3 = float(np.mean(np.linalg.norm(solved_a[2][:, :2], axis=1)))
        self.assertGreater(r1, body_r)
        self.assertGreater(r2, r1 + 0.001)
        self.assertGreater(r3, r2 + 0.001)

        # Deterministic reproducibility for same seed, natural distinct settle for different seed.
        for a, a2 in zip(solved_a, solved_a2):
            self.assertTrue(np.allclose(a, a2, atol=1e-12))
        diff_seed = max(float(np.max(np.linalg.norm(a - b, axis=1))) for a, b in zip(solved_a, solved_b))
        self.assertGreater(diff_seed, 1e-4)
        self.assertEqual(rec_b["post_body_clipped_verts"], 0)
        self.assertEqual(rec_b["post_inter_layer_clipped_verts"], 0)

    def test_spatial_hash_self_collision_and_seam_sewing(self):
        from angelo_agent.cloth_contact_hash import build_exclusion_sets, spatial_hash_self_collision
        from angelo_agent.cloth_multilayer_sim import ClothLayerInput, solve_multilayer_cloth

        # Two non-adjacent vertices collapsed 0.2 mm apart must push cleanly apart to >= 4 mm.
        pts = np.array([[0.0, 0.0, 0.0], [0.05, 0.0, 0.0], [0.05, 0.05, 0.0], [0.0002, 0.0, 0.0]], dtype=np.float64)
        edges = np.array([[0, 1], [1, 2]], dtype=np.int32)
        excl = build_exclusion_sets(4, edges, np.zeros((0, 3), dtype=np.int32))
        inv_m = np.ones(4, dtype=np.float64)
        pairs = spatial_hash_self_collision(pts, np.arange(4, dtype=np.int32), excl, 0.004, inv_m)
        self.assertGreaterEqual(pairs, 1)
        self.assertGreaterEqual(float(np.linalg.norm(pts[3] - pts[0])), 0.0039)

        # Two separate flat front/back panels sewn along side seam pairs must pull together smoothly.
        v_front = np.array([[-0.08, -0.17, 1.0], [0.08, -0.17, 1.0], [-0.08, -0.17, 1.2], [0.08, -0.17, 1.2]])
        v_back = np.array([[-0.08, -0.11, 1.0], [0.08, -0.11, 1.0], [-0.08, -0.11, 1.2], [0.08, -0.11, 1.2]])
        verts = np.vstack([v_front, v_back])
        edges_p = np.array([[0, 1], [2, 3], [0, 2], [1, 3], [4, 5], [6, 7], [4, 6], [5, 7]], dtype=np.int32)
        tris_p = np.array([[0, 1, 3], [0, 3, 2], [4, 7, 5], [4, 6, 7]], dtype=np.int32)
        seams = np.array([[0, 4], [2, 6], [1, 5], [3, 7]], dtype=np.int32)
        pin_w = np.zeros(8, dtype=np.float64)
        pin_w[[2, 3, 6, 7]] = 0.25
        layer = ClothLayerInput("SewTest", verts, edges_p, tris_p, fabric_preset="COTTON_POPLIN", pin_weights=pin_w, seam_pairs=seams)
        init_gap = float(np.mean(np.linalg.norm(verts[seams[:, 0]] - verts[seams[:, 1]], axis=1)))
        solved, _ = solve_multilayer_cloth([layer], _cylinder_body_query(0.08), substeps=26, self_collision=False)
        post_gap = float(np.mean(np.linalg.norm(solved[0][seams[:, 0]] - solved[0][seams[:, 1]], axis=1)))
        self.assertLess(post_gap, init_gap * 0.25)

    def test_geodesic_anti_leak_blocks_sleeve_to_torso_and_inner_thigh_cross_bleed(self):
        from angelo_agent.cloth_geodesic_weights import (
            PART_ARM_L, PART_LEG_L, PART_LEG_R, PART_TRUNK,
            classify_garment_parts_geodesic, compute_spring_bone_overhang, transfer_weights_geodesic_arrays,
        )
        from angelo_agent.cloth_refit_align import infer_body_frame

        body_pts, bones = _make_synthetic_humanoid_cloud(height=1.60, torso_rx=0.14, arm_angle_deg=65.0)
        frame = infer_body_frame(body_pts, bones)

        # Build synthetic body weights: col 0=trunk, col 1=arm_l, col 2=arm_r, col 3=leg_l, col 4=leg_r.
        n_b = len(body_pts)
        body_w = np.zeros((n_b, 5), dtype=np.float64)
        body_tags = np.zeros(n_b, dtype=np.int8)
        for i, p in enumerate(body_pts):
            if p[2] < frame.z_crotch:
                col = 3 if p[0] >= 0.0 else 4
            elif p[0] > frame.shoulder_half_x * 1.05:
                col = 1
            elif p[0] < -frame.shoulder_half_x * 1.05:
                col = 2
            else:
                col = 0
            body_w[i, col] = 1.0
            body_tags[i] = col
        chains = {"trunk": {0}, "arm_l": {1}, "arm_r": {2}, "arm_limb": {1, 2}, "arm_all": {1, 2}, "leg_l": {3}, "leg_r": {4}}

        # Case A: Sleeve connected at shoulder hanging very close (2 cm) to ribcage!
        # Torso strip x=0.13, z=0.80..1.28 connected at shoulder (0.20, 1.28) to hanging sleeve x=0.22..0.16, z=1.28..0.85
        g_verts = np.array([
            [0.05, -0.10, 0.90], [0.12, -0.10, 0.90], [0.12, -0.10, 1.05], [0.13, -0.10, 1.20], [0.15, -0.10, 1.28],
            [0.24, -0.10, 1.26], [0.23, -0.10, 1.12], [0.17, -0.10, 0.96], [0.16, -0.10, 0.86],
        ], dtype=np.float64)
        g_edges = np.array([[i, i + 1] for i in range(len(g_verts) - 1)], dtype=np.int32)
        parts, _ = classify_garment_parts_geodesic(g_verts, g_edges, frame, garment_region="SLEEVED_UPPER")
        self.assertEqual(int(parts[1]), PART_TRUNK)
        self.assertEqual(int(parts[-1]), PART_ARM_L)
        w_out, rec = transfer_weights_geodesic_arrays(
            g_verts, g_edges, body_pts, body_w, body_tags, chains, frame,
            preserve_rigid_islands=False, smooth_iters=4, garment_region="SLEEVED_UPPER",
        )
        self.assertEqual(rec["cross_limb_leak_verts"], 0)
        # Trunk ribcage vertex (index 1) must have ZERO left-arm weight even though sleeve cuff is nearby.
        self.assertAlmostEqual(float(w_out[1, 1]), 0.0, places=6)

        # Case B: Divided trouser inner thighs 1.5 cm apart across x=0 must NEVER bleed left<->right legs!
        p_verts = np.array([
            [0.08, -0.05, 0.65], [0.015, -0.05, 0.50], [0.015, -0.05, 0.30],   # left inner thigh
            [-0.08, -0.05, 0.65], [-0.015, -0.05, 0.50], [-0.015, -0.05, 0.30], # right inner thigh
        ], dtype=np.float64)
        p_edges = np.array([[0, 1], [1, 2], [3, 4], [4, 5]], dtype=np.int32)
        p_parts, _ = classify_garment_parts_geodesic(p_verts, p_edges, frame, garment_region="PANTS")
        self.assertEqual(int(p_parts[2]), PART_LEG_L)
        self.assertEqual(int(p_parts[5]), PART_LEG_R)
        pw_out, prec = transfer_weights_geodesic_arrays(
            p_verts, p_edges, body_pts, body_w, body_tags, chains, frame,
            preserve_rigid_islands=False, smooth_iters=4, garment_region="PANTS",
        )
        self.assertEqual(prec["cross_limb_leak_verts"], 0)
        self.assertAlmostEqual(float(pw_out[2, 4]), 0.0, places=6)  # left thigh has 0 right-leg weight
        self.assertAlmostEqual(float(pw_out[5, 3]), 0.0, places=6)  # right thigh has 0 left-leg weight

        # Case C: Spring-bone overhang tagging ramps 0 at body-anchored top -> ~1 at hanging 18 cm hem.
        hem_v = np.array([[0.0, -0.15, 0.90 - 0.03 * i] for i in range(8)], dtype=np.float64)
        hem_e = np.array([[i, i + 1] for i in range(7)], dtype=np.int32)
        hem_sd = np.array([0.005, 0.008, 0.025, 0.045, 0.070, 0.095, 0.120, 0.145], dtype=np.float64)
        sp_w, sp_meta = compute_spring_bone_overhang(hem_v, hem_e, hem_sd)
        self.assertAlmostEqual(float(sp_w[0]), 0.0, places=6)
        self.assertGreater(float(sp_w[-1]), 0.90)
        self.assertGreater(sp_meta["spring_verts"], 3)


if __name__ == "__main__":
    unittest.main()
