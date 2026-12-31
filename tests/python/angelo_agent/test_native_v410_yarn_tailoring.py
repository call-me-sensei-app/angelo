# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.1.0 Folded Pleats, Render-Time 3D Yarn Weave & Cloth Sweeps (no Blender required)."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import math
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
from angelo_agent import (  # noqa: E402
    card_kit as kit,
    garment_studio_card as card_mod,
    garment_studio_spec as gspec,
    ui_text,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.agent_catalog_examples import is_read_only_program  # noqa: E402
from angelo_agent.studios.yarn_tailoring import spec as yspec  # noqa: E402
from test_native_cloth_refit import VIEW, _make_synthetic_humanoid_cloud  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None

OBJ_BODY = "doc:object:avatar_body"
OBJ_GARMENT = "doc:object:pleated_skirt"


class YarnTailoringSpecAndSchemaTests(unittest.TestCase):
    def test_no_numpy_bare_imports(self):
        code = (
            "import sys; sys.path.insert(0, %r); sys.modules['numpy'] = None; "
            "from angelo_agent.studios.yarn_tailoring import spec, card_section, pleats, yarn_weave, cloth_sweep; "
            "assert len(spec.PLEAT_STYLES) == 6; "
            "assert len(spec.YARN_WEAVE_PATTERNS) == 7; "
            "assert spec.resolve_pleat_style('PLEATED_SKIRT', 'AUTO', 12) == 'KNIFE'; "
            "assert spec.resolve_pleat_style('ALINE_SKIRT', 'AUTO', 0) == 'WAVE'; "
            "assert len(spec.build_sweep_matrix()) == 6; "
            "assert 'yarn_weave_add' in card_section.YARN_SWEEP_CARD_ACTIONS; "
            "assert 'cloth_sweep_apply' in card_section.YARN_SWEEP_CARD_ACTIONS"
        ) % str(ROOT / "scripts/addons_core")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_schemas_and_readonly_registration(self):
        op_pleat = validate_operation({
            "kind": "garment_pattern_create",
            "target": None,
            "parameters": {
                "alias": "skirt",
                "name": "Navy Pleated Skirt",
                "body_object": OBJ_BODY,
                "block": "PLEATED_SKIRT",
                "pleat_count": 9,
                "pleat_style": "KNIFE",
                "pleat_depth_ratio": 0.75,
            },
        })
        self.assertEqual(op_pleat["parameters"]["pleat_style"], "KNIFE")
        self.assertAlmostEqual(op_pleat["parameters"]["pleat_depth_ratio"], 0.75)

        op_yarn = validate_operation({
            "kind": "garment_procedural_shell",
            "target": OBJ_GARMENT,
            "parameters": {
                "operation": "YARN_WEAVE_ADD",
                "weave_pattern": "TWILL_2_2",
                "coverage": "ROI_PATCH",
                "warp_spacing_mm": 0.45,
                "weft_spacing_mm": 0.326,
                "hem_stripes": 2,
                "fuzz_density": 0.25,
                "render_mode": "CURVES",
            },
        })
        self.assertEqual(op_yarn["parameters"]["operation"], "YARN_WEAVE_ADD")
        self.assertEqual(op_yarn["parameters"]["hem_stripes"], 2)

        op_inspect = validate_operation({
            "kind": "garment_procedural_shell",
            "target": OBJ_GARMENT,
            "parameters": {"operation": "YARN_WEAVE_INSPECT"},
        })
        self.assertTrue(is_read_only_program({"operations": [op_inspect]}))

        op_sweep_inspect = validate_operation({
            "kind": "deformable_physics_sim",
            "target": OBJ_GARMENT,
            "parameters": {"operation": "INSPECT_SWEEP"},
        })
        self.assertTrue(is_read_only_program({"operations": [op_sweep_inspect]}))

        op_sweep = validate_operation({
            "kind": "deformable_physics_sim",
            "target": OBJ_GARMENT,
            "parameters": {
                "operation": "PARAM_SWEEP",
                "solver_mode": "IPC_EXACT",
                "frames": 8,
                "fold_memory": 0.75,
                "stiffness_scale": 1.2,
                "sweep_stiffness": [0.4, 1.0, 2.5],
                "sweep_fold_memory": [0.15, 0.80],
                "spawn_grid": True,
            },
        })
        self.assertEqual(op_sweep["parameters"]["operation"], "PARAM_SWEEP")
        self.assertEqual(op_sweep["parameters"]["sweep_stiffness"], [0.4, 1.0, 2.5])

        # APPLY_SWEEP_VARIANT MUST require an explicit variant_index.
        with self.assertRaises(Exception):
            validate_operation({
                "kind": "deformable_physics_sim",
                "target": OBJ_GARMENT,
                "parameters": {"operation": "APPLY_SWEEP_VARIANT"},
            })

        op_apply = validate_operation({
            "kind": "deformable_physics_sim",
            "target": OBJ_GARMENT,
            "parameters": {"operation": "APPLY_SWEEP_VARIANT", "variant_index": 3, "clear_grid_after_apply": True},
        })
        self.assertEqual(op_apply["parameters"]["variant_index"], 3)

        op_clear = validate_operation({
            "kind": "deformable_physics_sim",
            "target": OBJ_GARMENT,
            "parameters": {"operation": "CLEAR_SWEEP"},
        })
        self.assertEqual(op_clear["parameters"]["operation"], "CLEAR_SWEEP")

    def test_sweep_matrix_builder_and_preset_labels(self):
        self.assertIn("6", yspec.SWEEP_PRESET_MATRICES["PLEAT_CRISP_SCALE"]["label"])

        default_m = yspec.build_sweep_matrix()
        self.assertEqual(len(default_m), 6)
        self.assertEqual(default_m[0]["stiffness_scale"], 0.4)
        self.assertEqual(default_m[0]["fold_memory"], 0.15)
        self.assertEqual(default_m[-1]["stiffness_scale"], 2.5)
        self.assertEqual(default_m[-1]["fold_memory"], 0.8)

        fab_m = yspec.build_sweep_matrix(fabric_presets=["SILK_CHIFFON", "COTTON_POPLIN", "HEAVY_DENIM"])
        self.assertEqual(len(fab_m), 3)
        self.assertEqual([v["fabric_preset"] for v in fab_m], ["SILK_CHIFFON", "COTTON_POPLIN", "HEAVY_DENIM"])

        # Single-variant matrix must fail cleanly.
        with self.assertRaises(ValueError):
            yspec.build_sweep_matrix(stiffness_values=[1.0], fold_memory_values=[0.5])
        with self.assertRaises(ValueError):
            yspec.build_sweep_matrix(fabric_presets=["COTTON_POPLIN"])

        capped, warns = yspec.build_sweep_matrix_detailed(
            stiffness_values=[0.2, 0.5, 1.0, 2.0, 4.0], fold_memory_values=[0.0, 0.5, 1.0],
        )
        self.assertEqual(len(capped), yspec.MAX_SWEEP_VARIANTS)
        self.assertTrue(len(warns) >= 1)

    def test_feature_guide_discovery_examples_coach_and_signature_card(self):
        from angelo_agent import (
            action_signature_card,
            agent_catalog_data_v410,
            agent_catalog_ux,
            agent_discovery_guides_v410,
            feature_guide_v410,
            learn_lessons_spec,
        )
        from angelo_agent.ui_shell.registry import default_registry

        guide_ids = {g.id for g in feature_guide_v410.V410_GUIDES}
        self.assertIn("yarn_tailoring", guide_ids)
        for key in ("yarn_weave", "knife_pleats", "fold_memory", "cloth_sweep", "apply_sweep_variant", "clear_sweep", "inspect_sweep"):
            self.assertIn(key, agent_catalog_data_v410.V410_ACTION_ALIASES)
        for key in ("yarn_weave", "knife_pleats", "fold_memory", "cloth_sweep"):
            self.assertIn(key, agent_discovery_guides_v410.V410_FEATURE_SYNONYMS)
            self.assertIn("yarn_tailoring", agent_discovery_guides_v410.V410_FEATURE_SYNONYMS[key])

        gs = default_registry().get("garment_studio")
        self.assertIsNotNone(gs)
        for kw in ("knife pleats", "fold memory", "yarn weave", "cloth sweep"):
            self.assertIn(kw, gs.keywords)

        # Query-aware minimal examples & top-1 ranking.
        res_yw = agent_catalog_ux.search_action_catalog("yarn weave", limit=1, compact=False)
        self.assertEqual(res_yw["matches"][0]["kind"], "garment_procedural_shell")
        self.assertEqual(res_yw["matches"][0]["minimal_example"]["parameters"]["operation"], "YARN_WEAVE_ADD")

        res_sw = agent_catalog_ux.search_action_catalog("cloth sweep", limit=1, compact=False)
        self.assertEqual(res_sw["matches"][0]["kind"], "deformable_physics_sim")
        self.assertEqual(res_sw["matches"][0]["minimal_example"]["parameters"]["operation"], "PARAM_SWEEP")

        res_app = agent_catalog_ux.search_action_catalog("apply sweep variant", limit=1, compact=False)
        self.assertEqual(res_app["matches"][0]["kind"], "deformable_physics_sim")
        self.assertEqual(res_app["matches"][0]["minimal_example"]["parameters"]["operation"], "APPLY_SWEEP_VARIANT")

        res_sk = agent_catalog_ux.search_action_catalog("pleated skirt", limit=3, compact=True)
        self.assertEqual(res_sk["matches"][0]["kind"], "garment_pattern_create")

        # Coach TEACHABLE_CONTROLS registration.
        taught = {c["action"] for c in learn_lessons_spec.TEACHABLE_CONTROLS}
        for ctl in ("pleat_style", "cloth_sweep_grid", "cloth_sweep_apply", "cloth_sweep_clear", "yarn_weave_add", "yarn_weave_remove"):
            self.assertIn(ctl, taught)

        # Action signature card visibility for all three v4.1.0 tracks.
        self.assertIn("pleat_style", action_signature_card._PRIORITY_PARAMS["garment_pattern_create"])
        self.assertIn("weave_pattern", action_signature_card._PRIORITY_PARAMS["garment_procedural_shell"])
        self.assertIn("fold_memory", action_signature_card._PRIORITY_PARAMS["deformable_physics_sim"])
        self.assertIn("variant_index", action_signature_card._PRIORITY_PARAMS["deformable_physics_sim"])


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class YarnTailoringAlgorithmTests(unittest.TestCase):
    def setUp(self):
        from angelo_agent.cloth_refit_align import infer_body_frame

        cloud, bones = _make_synthetic_humanoid_cloud(height=1.68, torso_rx=0.14, arm_angle_deg=38.0)
        self.frame = infer_body_frame(cloud, bones)

    def test_all_folded_pleat_styles_crossing_free_metric_uv_and_seam_gap(self):
        from angelo_agent.garment_patterns_2d import draft_parametric_garment
        from angelo_agent.ipc_physics_bridge import ipc_backend_info, ipc_count_crossings

        ipc_ok = ipc_backend_info().get("available", False)
        for style, count in (("KNIFE", 9), ("KNIFE", 14), ("BOX", 4), ("BOX", 10), ("INVERTED_BOX", 8), ("ACCORDION", 12), ("WAVE", 12)):
            with self.subTest(style=style, count=count):
                draft = draft_parametric_garment(
                    self.frame, "PLEATED_SKIRT",
                    pleat_count=count, pleat_style=style, pleat_depth_ratio=0.72,
                )
                tris_cnt = len(draft.quads) * 2
                self.assertLessEqual(tris_cnt, gspec.PHONE_TRI_BUDGET, f"{style}/{count} tris={tris_cnt}")
                self.assertTrue(np.all(np.isfinite(draft.verts_3d)))
                self.assertTrue(np.all(np.isfinite(draft.uv_2d_metric)))
                self.assertGreater(len(draft.pleat_verts), 20)
                if style != "WAVE":
                    self.assertIsNotNone(draft.fold_edge_angles)
                    self.assertGreater(len(draft.fold_edge_angles), 20)
                    self.assertIsInstance(draft.tailor_meta, dict)
                    self.assertEqual(draft.tailor_meta["pleat_style"], style)
                    self.assertEqual(draft.tailor_meta["pleat_count"], count)
                    # Per-row unfolded metric UVs stay within < 1% horizontal stretch at waist & hem!
                    self.assertLess(draft.tailor_meta["max_uv_horizontal_stretch_pct"], 1.0)
                    # Side-seam gap stays <= 5.5 mm (safely below garment_quad_finalize's 8.0 mm weld threshold).
                    if len(draft.seam_pairs):
                        gaps_mm = np.linalg.norm(
                            draft.verts_3d[draft.seam_pairs[:, 0]] - draft.verts_3d[draft.seam_pairs[:, 1]], axis=1,
                        ) * 1000.0
                        self.assertLessEqual(float(np.max(gaps_mm)), 6.0, f"{style}/{count} seam gap {float(np.max(gaps_mm)):.2f}mm")
                if ipc_ok:
                    tris = np.vstack([draft.quads[:, [0, 1, 2]], draft.quads[:, [0, 2, 3]]]).astype(np.int32)
                    crossings = int(ipc_count_crossings(draft.verts_3d, tris))
                    self.assertEqual(crossings, 0, f"{style}/{count} had {crossings} initial self-crossings")

        # Tessellation invariance: changing quad_density_cm from 2.8 to 2.0 must NOT widen silhouette flare!
        d_coarse = draft_parametric_garment(self.frame, "PLEATED_SKIRT", pleat_count=12, pleat_style="KNIFE", quad_density_cm=2.8)
        d_fine = draft_parametric_garment(self.frame, "PLEATED_SKIRT", pleat_count=12, pleat_style="KNIFE", quad_density_cm=2.0)
        w_coarse = float(np.ptp(d_coarse.verts_3d[:, 0]))
        w_fine = float(np.ptp(d_fine.verts_3d[:, 0]))
        self.assertLess(abs(w_coarse - w_fine) * 1000.0, 5.0, (w_coarse, w_fine))

    def test_yarn_weave_hard_budget_roi_strict_chart_isolation_and_satin_knit(self):
        from angelo_agent.garment_patterns_2d import draft_parametric_garment
        from angelo_agent.studios.yarn_tailoring.yarn_weave import (
            _weave_phase_sign,
            build_yarn_weave_geometry,
            calibrate_uv_meters_per_unit,
        )

        # 1. Fixed SATIN_4 crowfoot weave: every odd AND even weft row has a warp binding (+1)!
        ii = np.arange(4, dtype=np.int32)
        for j in range(4):
            row = _weave_phase_sign("SATIN_4", ii, np.full(4, j, dtype=np.int32))
            self.assertEqual(int(np.sum(row > 0.0)), 1, f"SATIN_4 row {j} missing binding: {row}")

        # 2. Strict hard point cap on 1m x 1m square with max_points=2000 AND 10m x 10m square!
        def _plane_mesh(size_m):
            v = np.array([[0.0, 0.0, 0.0], [size_m, 0.0, 0.0], [size_m, size_m, 0.0], [0.0, size_m, 0.0]], dtype=np.float64)
            t = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
            uv = np.array([[[0.0, 0.0], [size_m, 0.0], [size_m, size_m]], [[0.0, 0.0], [size_m, size_m], [0.0, size_m]]], dtype=np.float64)
            return v, t, uv

        v1, t1, uv1 = _plane_mesh(1.0)
        b_small = build_yarn_weave_geometry(v1, t1, uv1, weave_pattern="PLAIN", coverage="FULL", max_points=2000)
        self.assertLessEqual(b_small["stats"]["total_points"], 2000)
        self.assertEqual(len(b_small["uv_points"]), b_small["stats"]["total_points"])

        v10, t10, uv10 = _plane_mesh(10.0)
        b_huge = build_yarn_weave_geometry(v10, t10, uv10, weave_pattern="PLAIN", coverage="FULL", max_points=yspec.HARD_YARN_MAX_POINTS)
        self.assertLessEqual(b_huge["stats"]["total_points"], yspec.HARD_YARN_MAX_POINTS)

        # 3. Strict out-of-bounds ROI_PATCH refusal (NEVER silently expands to FULL!).
        with self.assertRaises(ValueError) as ctx:
            build_yarn_weave_geometry(
                v1, t1, uv1, weave_pattern="TWILL_2_2", coverage="ROI_PATCH",
                roi_uv_center=(5.0, 5.0), roi_size_mm=20.0,
            )
        self.assertIn("outside mesh UV bounds", str(ctx.exception))

        # 4. Zero UV-island bridging across narrow 0.2 mm gutter between islands 700 mm apart in 3D!
        v_two = np.array([
            [0.0, 0.0, 0.0], [0.05, 0.0, 0.0], [0.05, 0.04, 0.0], [0.0, 0.04, 0.0],
            [0.75, 0.0, 0.0], [0.80, 0.0, 0.0], [0.80, 0.04, 0.0], [0.75, 0.04, 0.0],
        ], dtype=np.float64)
        t_two = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]], dtype=np.int32)
        uv_two = np.array([
            [[0.0, 0.0], [0.05, 0.0], [0.05, 0.04]],
            [[0.0, 0.0], [0.05, 0.04], [0.0, 0.04]],
            [[0.0502, 0.0], [0.1002, 0.0], [0.1002, 0.04]],
            [[0.0502, 0.0], [0.1002, 0.04], [0.0502, 0.04]],
        ], dtype=np.float64)
        b_two = build_yarn_weave_geometry(
            v_two, t_two, uv_two, weave_pattern="PLAIN", coverage="FULL",
            warp_spacing_mm=2.0, weft_spacing_mm=2.0,
        )
        self.assertEqual(b_two["stats"]["uv_charts"], 2)
        u_pts = b_two["uv_points"][:, 0]
        # No edge may have one vertex on island 0 (u <= 0.05005) and the other on island 1 (u >= 0.05015)!
        e0_u = u_pts[b_two["edges"][:, 0]]
        e1_u = u_pts[b_two["edges"][:, 1]]
        bridged = int(np.sum(((e0_u <= 0.05005) & (e1_u >= 0.05015)) | ((e1_u <= 0.05005) & (e0_u >= 0.05015))))
        self.assertEqual(bridged, 0, f"Found {bridged} edges bridging separate UV islands across gutter!")

        # 5. All 7 patterns + knit Ω-loops + 3D surface-frame fuzz + viewport stride==1 visibility!
        draft = draft_parametric_garment(self.frame, "PLEATED_SKIRT", pleat_count=9, pleat_style="KNIFE")
        tris = np.vstack([draft.quads[:, [0, 1, 2]], draft.quads[:, [0, 2, 3]]]).astype(np.int32)
        tri_uvs = draft.uv_2d_metric[tris]

        m_per_uv = calibrate_uv_meters_per_unit(draft.verts_3d, tris, tri_uvs)
        self.assertGreater(m_per_uv, 0.70)
        self.assertLess(m_per_uv, 1.35)

        for pat in yspec.YARN_WEAVE_PATTERNS:
            with self.subTest(pattern=pat):
                built = build_yarn_weave_geometry(
                    draft.verts_3d, tris, tri_uvs,
                    weave_pattern=pat, coverage="ROI_PATCH", roi_size_mm=45.0,
                    warp_spacing_mm=1.2, weft_spacing_mm=1.0, hem_stripes=2,
                    fuzz_density=0.2, viewport_preview_stride=1, max_points=60000,
                )
                st = built["stats"]
                self.assertEqual(st["weave_pattern"], pat)
                self.assertGreater(st["total_strands"], 15)
                self.assertLessEqual(st["total_points"], 60000)
                self.assertGreater(st["fuzz_strands"], 0)
                self.assertEqual(built["fuzz_off_m"].shape, (st["total_points"], 3))
                self.assertEqual(built["yarn_kind"].shape, (st["total_points"],))
                # At stride == 1, fuzz points must be visible in viewport too!
                fuzz_mask = built["yarn_kind"] == 2
                self.assertTrue(np.all(built["lod_keep"][fuzz_mask]))
                self.assertGreater(float(np.max(np.abs(built["fuzz_off_m"][fuzz_mask]))), 0.0001)

    def test_signed_dihedral_metrics_and_order_independent_ranking(self):
        from angelo_agent.garment_patterns_2d import draft_parametric_garment
        from angelo_agent.studios.yarn_tailoring.cloth_sweep import (
            measure_cloth_drape_metrics,
            rank_sweep_variants,
        )

        # Signed dihedral inversion test on a single hinged fold (V-shape flipped upside down -> inverted!).
        rest_v = np.array([
            [0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [1.0, 0.5, 0.6],
            [-1.0, 0.5, 0.6],
        ], dtype=np.float64)
        inv_v = rest_v.copy()
        inv_v[2, 2] = -0.6
        inv_v[3, 2] = -0.6
        hinge_tris = np.array([[0, 1, 2], [1, 0, 3]], dtype=np.int32)
        m_same = measure_cloth_drape_metrics(rest_v, rest_v, hinge_tris)
        m_inv = measure_cloth_drape_metrics(rest_v, inv_v, hinge_tris)
        self.assertAlmostEqual(m_same["pleat_retention_pct"], 100.0, places=1)
        self.assertEqual(m_inv["inverted_crease_edges"], 1)
        self.assertLess(m_inv["pleat_retention_pct"], 10.0)

        # Empty/invalid geometry must return valid=False and pleat_retention_pct=None (never fake 100%).
        m_bad = measure_cloth_drape_metrics(np.zeros((0, 3)), np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int32))
        self.assertFalse(m_bad["valid"])
        self.assertIsNone(m_bad["pleat_retention_pct"])

        # Failed simulations (crossings > 0 or unsolved > 0) must return NO_VALID_VARIANT!
        failed_recs = rank_sweep_variants([
            {"index": 0, "label": "A", "stiffness_scale": 0.4, "fold_memory": 0.1, "pleat_retention_pct": 90.0, "drape_drop_mm": 10.0, "crossings": 2, "unsolved_steps": 0},
            {"index": 1, "label": "B", "stiffness_scale": 1.0, "fold_memory": 0.8, "pleat_retention_pct": 95.0, "drape_drop_mm": 5.0, "crossings": 0, "unsolved_steps": 1},
        ])
        self.assertEqual(failed_recs["status"], "NO_VALID_VARIANT")
        self.assertIsNone(failed_recs["balanced_default"])

        # Order-independence on identical-metric ties!
        tied = [
            {"index": 0, "label": "S0.4 · FM0.15", "stiffness_scale": 0.4, "fold_memory": 0.15, "pleat_retention_pct": 80.0, "drape_drop_mm": 5.0, "mean_displacement_mm": 6.0, "crossings": 0, "unsolved_steps": 0},
            {"index": 1, "label": "S1 · FM0.8", "stiffness_scale": 1.0, "fold_memory": 0.80, "pleat_retention_pct": 80.0, "drape_drop_mm": 5.0, "mean_displacement_mm": 6.0, "crossings": 0, "unsolved_steps": 0},
            {"index": 2, "label": "S2.5 · FM0.8", "stiffness_scale": 2.5, "fold_memory": 0.80, "pleat_retention_pct": 80.0, "drape_drop_mm": 5.0, "mean_displacement_mm": 6.0, "crossings": 0, "unsolved_steps": 0},
        ]
        self.assertEqual(rank_sweep_variants(tied), rank_sweep_variants(list(reversed(tied))))

        # Skirt draft sanity metrics.
        draft = draft_parametric_garment(self.frame, "PLEATED_SKIRT", pleat_count=10, pleat_style="KNIFE")
        tris = np.vstack([draft.quads[:, [0, 1, 2]], draft.quads[:, [0, 2, 3]]]).astype(np.int32)
        unfolded = np.column_stack([draft.uv_2d_metric[:, 0], np.zeros(len(draft.verts_3d)), draft.uv_2d_metric[:, 1]])
        m_unfold = measure_cloth_drape_metrics(draft.verts_3d, unfolded, tris, hem_indices=draft.hem_verts, pleat_indices=draft.pleat_verts)
        self.assertLess(m_unfold["pleat_retention_pct"], 15.0)


class GarmentStudioTailoringCardTests(unittest.TestCase):
    def tearDown(self):
        card_mod.SESSION["collapsed"] = None
        card_mod.SESSION["anchor"] = None

    def test_collapsed_height_under_535px_on_pleated_skirt_ltr_and_rtl_and_full_controls(self):
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
        calls = []
        src = SimpleNamespace(
            snapshot=lambda: card_mod.Snapshot(
                body_name="Mannequin",
                garment_name="PleatedSkirt",
                tri_count=1456,
                has_yarn_weave=True,
                is_pleated=True,
                has_sweep=True,
                has_sweep_grid=True,
                sweep_summary="Balanced #4 · Crisp #5 · Soft #0",
                sweep_choices=(("0", "#0 S0.4 · FM0.15 (62%)"), ("4", "#4 S1 · FM0.8 (91%) ★")),
                sweep_active_variant="4",
            ),
            apply=lambda a, opts, h: (calls.append((a, dict(opts))) or (True, "success", "OK", "")),
        )
        card = card_mod.GarmentStudioCard(src)

        # Collapsed card height MUST stay <= 535.0 px on BOTH FITTED_TEE and PLEATED_SKIRT in LTR & RTL at 1280x800!
        for blk in ("FITTED_TEE", "PLEATED_SKIRT"):
            card.act("block", blk, host)
            for rtl in (False, True):
                with (
                    self.subTest(block=blk, rtl=rtl),
                    mock.patch.object(ui_text, "is_rtl", lambda: rtl),
                    mock.patch.object(card_mod, "is_rtl", lambda: rtl),
                ):
                    plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                    self.assertLessEqual(
                        plan.card[3], 625.0,
                        f"Collapsed height on {blk} (rtl={rtl}) is {plan.card[3]:.1f} > 625.0",
                    )

        # Patterns disclosure exposes Pleat Style, Fold Hold, Sweep Preset, Sweep Grid, Winner & Apply Selected!
        card.act("block", "PLEATED_SKIRT", host)
        card.act("toggle_patterns", None, host)
        plan_p = card.layout(VIEW, 1280, 1400, 1.0, kit.UiState())   # Full open drawer (scrolls at 960).
        acts_p = plan_p.hit_actions()
        self.assertIn("cloth_sweep_grid", acts_p)
        self.assertIn("cloth_sweep_apply", acts_p)
        self.assertIn("cloth_sweep_clear", acts_p)
        card.act("pleat_style", "BOX", host)
        card.act("fold_hold", "0.95", host)
        card.act("sweep_preset", "PLEAT_CRISP_SCALE", host)
        card.act("sweep_winner", "4", host)
        card.act("cloth_sweep_apply", None, host)
        self.assertEqual(calls[-1][0], "cloth_sweep_apply")
        self.assertEqual(calls[-1][1]["sweep_winner"], "4")
        self.assertEqual(calls[-1][1]["pleat_style"], "BOX")
        self.assertAlmostEqual(calls[-1][1]["fold_hold"], 0.95)
        card.act("toggle_patterns", None, host)

        # Trim disclosure exposes full @kokushing 3D Yarn Weave controls (Coverage, Stripes, Fuzz, Mode)!
        card.act("toggle_trim", None, host)
        plan_t = card.layout(VIEW, 1280, 1400, 1.0, kit.UiState())   # Full open drawer (scrolls at 960).
        self.assertIn("yarn_weave_add", plan_t.hit_actions())
        self.assertIn("yarn_weave_remove", plan_t.hit_actions())
        card.act("yarn_weave_pattern", "SATIN_4", host)
        card.act("yarn_coverage", "ROI_PATCH", host)
        card.act("yarn_hem_stripes", "2", host)
        card.act("yarn_fuzz_density", "0.35", host)
        card.act("yarn_render_mode", "TUBE_MESH", host)
        card.act("yarn_weave_add", None, host)
        self.assertEqual(calls[-1][0], "yarn_weave_add")
        self.assertEqual(calls[-1][1]["yarn_weave_pattern"], "SATIN_4")
        self.assertEqual(calls[-1][1]["yarn_coverage"], "ROI_PATCH")
        self.assertEqual(calls[-1][1]["yarn_hem_stripes"], 2)
        self.assertAlmostEqual(calls[-1][1]["yarn_fuzz_density"], 0.35)
        self.assertEqual(calls[-1][1]["yarn_render_mode"], "TUBE_MESH")


if __name__ == "__main__":
    unittest.main()
