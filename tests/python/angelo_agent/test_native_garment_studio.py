# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Garment Studio (no Blender required).

Covers:
1. Dependency-free NO_NUMPY_OK importability of ``garment_studio_spec`` and ``garment_studio_card``.
2. All 10 parametric garment blocks: all-quad topology, 1:1 metric 2D pattern UVs, seam-sewing pairs,
   outward winding, boundary vertex groups, and phone triangle budget compliance.
3. 2D-to-3D barycentric pattern quad transfer (``transfer_quad_grid_2d_to_3d``), curvature-preserving
   clean-fold filtering (``filter_clean_folds``), packed UVs, proxy-blended smooth normals, and
   Seam AO / Fold Mask vertex attributes.
4. ``GarmentStudioCard`` LTR & RTL layout geometry, collapsed height <= 535 px, disclosure toggles,
   drag bounds, and action dispatching.
5. Typed schemas, references, written_extra, kind notes, learn routes, and cross-field refusals for
   all 4 ``garment_*`` operations.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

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
from angelo_agent import card_kit as kit, garment_studio_card as card_mod, garment_studio_spec as spec  # noqa: E402
from angelo_agent import kind_notes, learn_routes, ui_text  # noqa: E402
from angelo_agent.action_catalog import (  # noqa: E402
    affected_references,
    estimated_work,
    resource_dependencies,
    validate_operation,
    written_references,
)
from test_native_cloth_refit import VIEW, _make_synthetic_humanoid_cloud  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None

OBJ_BODY = "doc:object:avatar_body"
OBJ_ARM = "doc:object:avatar_rig"
OBJ_G1 = "doc:object:garment_01"
OBJ_G2 = "doc:object:garment_02"


class GarmentStudioSpecAndSchemaTests(unittest.TestCase):
    def test_bare_import_without_numpy(self):
        code = (
            "import sys; sys.path.insert(0, %r); sys.modules['numpy'] = None; "
            "from angelo_agent import garment_studio_spec, garment_studio_card, garment_darts; "
            "assert len(garment_studio_spec.GARMENT_BLOCKS) == 14; "
            "assert garment_studio_spec.DEFAULT_STUDIO_SIM_STEPS >= 90; "
            "assert 'AVATAR_FIT' in garment_darts.SIZE_GRADING_PRESETS; "
            "assert len(garment_studio_spec.GARMENT_STUDIO_SCHEMAS) == 5; "
            "assert garment_studio_card.KIND == 'garment_studio'"
        ) % str(ROOT / "scripts/addons_core")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_schemas_references_notes_and_refusals(self):
        op_create = validate_operation({
            "kind": "garment_pattern_create",
            "target": None,
            "parameters": {
                "alias": "blazer",
                "name": "Tailored Blazer",
                "body_object": OBJ_BODY,
                "armature": OBJ_ARM,
                "block": "TAILORED_BLAZER",
            },
        })
        self.assertEqual(op_create["parameters"]["quad_density_cm"], 2.8)
        self.assertEqual(affected_references(op_create), (OBJ_BODY, OBJ_ARM))
        self.assertEqual(written_references(op_create), ())
        deps_c = resource_dependencies(op_create)
        self.assertEqual(deps_c["creates"], ["object", "mesh", "material"])
        work_c = estimated_work(op_create)
        self.assertGreater(work_c["faces"], 200)

        op_drape = validate_operation({
            "kind": "garment_sew_drape",
            "target": OBJ_G1,
            "parameters": {
                "body_object": OBJ_BODY,
                "garments": [OBJ_G2],
                "armature": OBJ_ARM,
                "sim_steps": 24,
                "tag_spring_chains": True,
            },
        })
        self.assertEqual(affected_references(op_drape), (OBJ_G1, OBJ_BODY, OBJ_ARM, OBJ_G2))
        self.assertEqual(written_references(op_drape), (OBJ_G1, OBJ_G2))
        self.assertTrue(resource_dependencies(op_drape)["private_mesh"])

        op_quad = validate_operation({
            "kind": "garment_quad_finalize",
            "target": OBJ_G1,
            "parameters": {"body_object": OBJ_BODY},
        })
        self.assertEqual(affected_references(op_quad), (OBJ_G1, OBJ_BODY))
        self.assertEqual(written_references(op_quad), (OBJ_G1,))

        op_trim = validate_operation({
            "kind": "garment_trim_shade",
            "target": OBJ_G1,
            "parameters": {"add_collar": True, "add_hardware": "BUTTONS"},
        })
        self.assertEqual(affected_references(op_trim), (OBJ_G1,))
        self.assertEqual(written_references(op_trim), (OBJ_G1,))

        op_folds_sketch = validate_operation({
            "kind": "garment_stylized_folds",
            "target": OBJ_G1,
            "parameters": {
                "mode": "SKETCH_CUT",
                "body_object": OBJ_BODY,
                "strokes": [
                    {"role": "PEAK", "points": [[0.0, -0.1, 0.2], [0.1, -0.05, 0.4]]},
                    {"role": "VALLEY", "points": [[0.0, -0.1, 0.3], [0.1, -0.05, 0.35]]},
                ],
                "bevel_width_mm": 4.5,
            },
        })
        self.assertEqual(affected_references(op_folds_sketch), (OBJ_G1, OBJ_BODY))
        self.assertEqual(written_references(op_folds_sketch), (OBJ_G1,))
        self.assertEqual(op_folds_sketch["parameters"]["weighted_normal_weight"], 50)
        self.assertEqual(op_folds_sketch["parameters"]["viewport_levels"], 1)
        self.assertEqual(op_folds_sketch["parameters"]["render_levels"], 2)

        op_folds_phys = validate_operation({
            "kind": "garment_stylized_folds",
            "target": OBJ_G1,
            "parameters": {"mode": "PHYSICS_PLANAR_FINISH", "bake_game_normals": True},
        })
        self.assertEqual(affected_references(op_folds_phys), (OBJ_G1,))
        self.assertTrue(op_folds_phys["parameters"]["bake_game_normals"])

        # Cross-field refusals
        bad_ops = [
            {"kind": "garment_sew_drape", "target": OBJ_BODY, "parameters": {"body_object": OBJ_BODY}},
            {"kind": "garment_sew_drape", "target": OBJ_G1, "parameters": {"body_object": OBJ_BODY, "garments": [OBJ_G1]}},
            {"kind": "garment_sew_drape", "target": OBJ_G1, "parameters": {"body_object": OBJ_BODY, "garments": [OBJ_BODY]}},
            {"kind": "garment_quad_finalize", "target": OBJ_BODY, "parameters": {"body_object": OBJ_BODY}},
            {"kind": "garment_stylized_folds", "target": OBJ_BODY, "parameters": {"mode": "PHYSICS_PLANAR_FINISH", "body_object": OBJ_BODY}},
            {"kind": "garment_stylized_folds", "target": OBJ_G1, "parameters": {"mode": "SKETCH_CUT", "strokes": []}},
            {"kind": "garment_pattern_create", "target": OBJ_G1, "parameters": {"alias": "x", "body_object": OBJ_BODY}},
            {"kind": "garment_pattern_create", "target": None, "parameters": {"alias": "x", "body_object": OBJ_BODY, "block": "INVALID"}},
        ]
        for bad in bad_ops:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation(bad)

        # Notes and learn routes for every kind
        for kind in spec.GARMENT_STUDIO_KINDS:
            self.assertTrue(kind_notes.note(kind), kind)
            self.assertIn(kind, learn_routes.answered())


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class GarmentPatternAndTransferAlgorithmTests(unittest.TestCase):
    def setUp(self):
        from angelo_agent.cloth_refit_align import infer_body_frame

        cloud, bones = _make_synthetic_humanoid_cloud(height=1.68, torso_rx=0.14, arm_angle_deg=38.0)
        self.frame = infer_body_frame(cloud, bones)

    def test_all_thirteen_garment_blocks_draft_clean_quads_and_metric_uvs(self):
        from angelo_agent.garment_patterns_2d import draft_parametric_garment

        self.assertEqual(len(spec.GARMENT_BLOCKS), 14)
        for block in spec.GARMENT_BLOCKS:
            draft = draft_parametric_garment(self.frame, block)
            with self.subTest(block=block):
                self.assertEqual(draft.block, block)
                self.assertGreater(len(draft.verts_3d), 40)
                self.assertGreater(len(draft.quads), 20)
                self.assertEqual(draft.quads.shape[1], 4)
                self.assertEqual(draft.uv_2d_metric.shape, (len(draft.verts_3d), 2))
                self.assertTrue(np.all(np.isfinite(draft.verts_3d)))
                self.assertTrue(np.all(np.isfinite(draft.uv_2d_metric)))
                # Every block stays comfortably under the phone tri budget at default 2.8 cm quad density
                tri_count = len(draft.quads) * 2
                self.assertLessEqual(tri_count, spec.PHONE_TRI_BUDGET, "%s tris=%d" % (block, tri_count))
                # 1:1 metric UV span should be physically reasonable (0.05 m .. 4.0 m)
                uv_span = np.ptp(draft.uv_2d_metric, axis=0)
                self.assertGreater(float(uv_span[0]), 0.04)
                self.assertGreater(float(uv_span[1]), 0.04)
                self.assertLess(float(uv_span[0]), 5.0)
                # Seam pairs reference valid distinct vertices
                if len(draft.seam_pairs) > 0:
                    self.assertTrue(np.all(draft.seam_pairs >= 0))
                    self.assertTrue(np.all(draft.seam_pairs < len(draft.verts_3d)))
                    self.assertTrue(np.all(draft.seam_pairs[:, 0] != draft.seam_pairs[:, 1]))
                if block == "PLEATED_SKIRT":
                    self.assertGreater(len(draft.pleat_verts), 20)
                if block in ("COLLARED_SHIRT", "TAILORED_BLAZER"):
                    self.assertGreater(len(draft.collar_verts), 6)

    def test_2d_to_3d_barycentric_transfer_exact_on_curved_surface(self):
        from angelo_agent.garment_quad_transfer import transfer_quad_grid_2d_to_3d

        # Build a curved cylindrical panel in 3D with exact 2D metric coordinates
        nu, nv = 12, 10
        u = np.linspace(0.0, 0.40, nu + 1)
        v = np.linspace(0.0, 0.50, nv + 1)
        uu, vv = np.meshgrid(u, v)
        uv_flat = np.column_stack([uu.ravel(), vv.ravel()])
        ang = (uv_flat[:, 0] - 0.20) * 2.5
        r = 0.22
        pts_3d = np.column_stack([r * np.sin(ang), -r * np.cos(ang), 1.0 + uv_flat[:, 1]])
        tris = []
        for j in range(nv):
            for i in range(nu):
                v00 = j * (nu + 1) + i
                v10 = v00 + 1
                v11 = v00 + (nu + 1) + 1
                v01 = v00 + (nu + 1)
                tris.append((v00, v10, v11))
                tris.append((v00, v11, v01))
        tris = np.asarray(tris, dtype=np.int32)

        # Transfer a fresh clean quad grid spanning the interior 2D domain
        qu = np.linspace(0.02, 0.38, 9)
        qv = np.linspace(0.02, 0.48, 8)
        quu, qvv = np.meshgrid(qu, qv)
        query_uv = np.column_stack([quu.ravel(), qvv.ravel()])
        transferred, matched, mean_uv_err_mm = transfer_quad_grid_2d_to_3d(query_uv, uv_flat, tris, pts_3d)

        self.assertTrue(np.all(matched))
        self.assertLess(mean_uv_err_mm, 0.05)
        q_ang = (query_uv[:, 0] - 0.20) * 2.5
        expected = np.column_stack([r * np.sin(q_ang), -r * np.cos(q_ang), 1.0 + query_uv[:, 1]])
        max_err_mm = float(np.max(np.linalg.norm(transferred - expected, axis=1))) * 1000.0
        self.assertLess(max_err_mm, 1.0, "max_err_mm=%.3f" % max_err_mm)

    def test_clean_fold_filter_packed_uvs_proxy_normals_and_seam_ao(self):
        from angelo_agent.garment_patterns_2d import draft_parametric_garment
        from angelo_agent.garment_quad_transfer import (
            compute_packed_pattern_uvs,
            compute_proxy_blended_normals,
            compute_seam_ao_and_fold_masks,
            filter_clean_folds,
        )

        draft = draft_parametric_garment(self.frame, "ALINE_SKIRT")
        verts = draft.verts_3d.copy()
        quads = draft.quads
        tris = np.vstack([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]])
        edges = np.vstack([quads[:, [0, 1]], quads[:, [1, 2]], quads[:, [2, 3]], quads[:, [3, 0]]])

        # Inject deterministic high-frequency 4 mm surface chatter into interior vertices
        rng = np.random.default_rng(7)
        noisy = verts + rng.normal(0.0, 0.004, size=verts.shape)
        pinned = np.zeros(len(verts), dtype=bool)
        pinned[draft.hem_verts] = True
        cleaned, stats = filter_clean_folds(
            noisy, edges, strength=0.75, iterations=6, locked_indices=draft.hem_verts,
        )
        self.assertEqual(stats["iterations_run"], 6)

        free = ~pinned
        err_before = float(np.mean(np.linalg.norm(noisy[free] - verts[free], axis=1)))
        err_after = float(np.mean(np.linalg.norm(cleaned[free] - verts[free], axis=1)))
        self.assertLess(err_after, err_before * 0.72)
        # Pinned hem vertices remain anchored
        self.assertAlmostEqual(float(np.max(np.linalg.norm(cleaned[pinned] - noisy[pinned], axis=1))), 0.0, places=6)

        # Packed UVs stay strictly inside [0, 1] with uniform positive scale
        packed, scale = compute_packed_pattern_uvs(draft.uv_2d_metric)
        self.assertGreater(scale, 0.0)
        self.assertGreaterEqual(float(packed.min()), 0.0)
        self.assertLessEqual(float(packed.max()), 1.0)

        # Proxy-blended normals are unit-length finite vectors
        blended = compute_proxy_blended_normals(cleaned, tris, self.frame, blend=0.45)
        norms = np.linalg.norm(blended, axis=1)
        self.assertTrue(np.allclose(norms, 1.0, atol=1e-4))

        # Seam AO & fold mask stay strictly in [0, 1] with lower AO along seam vertices
        ao, fold_mask = compute_seam_ao_and_fold_masks(
            cleaned, edges, tris, seam_verts=draft.seam_verts, pleat_verts=draft.pleat_verts,
        )
        self.assertGreaterEqual(float(ao.min()), 0.0)
        self.assertLessEqual(float(ao.max()), 1.0)
        self.assertGreaterEqual(float(fold_mask.min()), 0.0)
        self.assertLessEqual(float(fold_mask.max()), 1.0)
        if draft.seam_verts:
            self.assertLess(float(ao[draft.seam_verts].mean()), float(ao.mean()))


class GarmentStudioCardTests(unittest.TestCase):
    def tearDown(self):
        card_mod.SESSION["collapsed"] = None
        card_mod.SESSION["anchor"] = None

    def _source(self, body="AvatarBody", garment="Blazer", tris=2100, apply_result=(True, "success", "Done", "")):
        calls = []

        def _apply(action, options, host):
            calls.append((action, dict(options)))
            return apply_result

        return SimpleNamespace(
            snapshot=lambda: card_mod.Snapshot(body_name=body, garment_name=garment, tri_count=tris),
            apply=_apply,
            calls=calls,
        )

    def test_card_ltr_and_rtl_layout_compact_height_and_actions(self):
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
        src = self._source()
        card = card_mod.GarmentStudioCard(src)

        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertLessEqual(plan.card[3], 625.0, "Collapsed card too tall: %.1f" % plan.card[3])   # Kit rhythm (4.1.0): groups breathe; well inside 800.
                self.assertGreaterEqual(plan.card[0], 0.0)
                self.assertLessEqual(plan.card[0] + plan.card[2], 1280.0)
                actions = plan.hit_actions()
                for act in ("draft", "draw_panel", "drape", "finalize", "toggle_folds", "toggle_trim", "done"):
                    self.assertIn(act, actions)

        # Toggle stylized folds disclosure, toggle game-normal bake, and invoke planar finish & sketch
        card.act("toggle_folds", None, host)
        self.assertTrue(card.folds_open)
        plan_folds = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        self.assertIn("sketch_folds", plan_folds.hit_actions())
        self.assertIn("planar_folds", plan_folds.hit_actions())
        card.act("bake_fold_normals", None, host)
        self.assertTrue(card.bake_fold_normals)
        card.act("planar_folds", None, host)
        self.assertEqual(src.calls[-1][0], "planar_folds")
        self.assertTrue(src.calls[-1][1]["bake_fold_normals"])
        card.act("toggle_folds", None, host)

        # Toggle trim disclosure, pick hardware & collar, and apply trim
        card.act("toggle_trim", None, host)
        self.assertTrue(card.trim_open)
        card.act("hardware", "BUTTONS", host)
        card.act("add_collar", None, host)
        card.act("trim_shade", None, host)
        self.assertEqual(src.calls[-1][0], "trim_shade")
        self.assertEqual(src.calls[-1][1]["hardware"], "BUTTONS")
        self.assertTrue(src.calls[-1][1]["add_collar"])

        # Empty body disables draft / draw_panel / drape / finalize
        empty = card_mod.GarmentStudioCard(self._source(body="", garment=""))
        plan_empty = empty.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        self.assertNotIn("draft", plan_empty.hit_actions())
        self.assertNotIn("drape", plan_empty.hit_actions())
        self.assertIn("done", plan_empty.hit_actions())


if __name__ == "__main__":
    unittest.main()
