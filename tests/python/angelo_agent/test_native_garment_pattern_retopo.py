# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests (no Blender required) covering all v2.5.0 Garment Pattern I/O, 2D Flat Retopo,
Procedural Body-Shell Garments, Unified Cloth/Soft-Body DAT Physics, and ST-kNN VT/EE Collision.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import hashlib
import os
import subprocess
import sys
import tempfile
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
    cloth_fabric_library as fabrics,
    deformable_solver_spec as dsim_spec,
    garment_pattern_parsers as parsers,
    garment_pattern_spec as gpat_spec,
    garment_procedural_spec as gproc_spec,
    garment_studio_card as card_mod,
    kind_notes,
    learn_routes,
    ui_text,
)
from angelo_agent.action_catalog import affected_references, validate_operation  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None

OBJ_BODY = "doc:object:avatar_body"
OBJ_BODY2 = "doc:object:avatar_body_tall"
OBJ_G1 = "doc:object:garment_01"


class PurePythonContractsAndParsersTests(unittest.TestCase):
    def test_no_numpy_ok_for_all_new_specs_and_parsers(self):
        code = (
            "import sys; sys.path.insert(0, %r); sys.modules['numpy'] = None; "
            "from angelo_agent import garment_pattern_spec, garment_pattern_parsers, "
            "garment_procedural_spec, deformable_solver_spec, garment_studio_card, cloth_fabric_library; "
            "assert len(cloth_fabric_library.FABRIC_PRESETS) == 16; "
            "assert len(deformable_solver_spec.SOFT_BODY_PRESETS) == 8; "
            "assert garment_pattern_parsers.parse_length_expression('1cm + 2mm') == 0.012; "
            "assert garment_studio_card.KIND == 'garment_studio'"
        ) % str(ROOT / "scripts/addons_core")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_length_expression_and_dxf_svg_roundtrip(self):
        self.assertAlmostEqual(parsers.parse_length_expression("1cm + 2mm"), 0.012, places=5)
        self.assertAlmostEqual(parsers.parse_length_expression("2.5in - 3.5mm"), 0.060, places=4)

        sample_pieces = [{
            "name": "FrontBodice",
            "outline": [(0.0, 0.0), (0.28, 0.0), (0.30, 0.42), (0.0, 0.44)],
            "internal_lines": [[(0.14, 0.05), (0.14, 0.22)]],
            "notches": [(0.0, 0.22), (0.29, 0.22)],
        }]
        dxf_txt = parsers.export_dxf_patterns(sample_pieces, unit="mm")
        parsed = parsers.parse_dxf_patterns(dxf_txt, unit="mm")
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["name"], "FrontBodice")
        self.assertEqual(len(parsed[0]["outline"]), 4)
        self.assertEqual(len(parsed[0]["internal_lines"]), 1)
        self.assertEqual(len(parsed[0]["notches"]), 2)

        svg_out = parsers.export_svg_pattern(sample_pieces, unit="mm")
        svg_rt = parsers.parse_svg_patterns(svg_out, unit="mm")
        self.assertEqual(len(svg_rt), 1)
        self.assertEqual(svg_rt[0]["name"], "FrontBodice")
        self.assertEqual(len(svg_rt[0]["outline"]), 4)
        self.assertEqual(len(svg_rt[0]["internal_lines"]), 1)
        self.assertEqual(len(svg_rt[0]["notches"]), 2)

        svg_txt = (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<g id="Sleeve"><path d="M 0 0 L 220 0 Q 240 160 200 340 L 20 340 Z"/>'
            '<line x1="110" y1="20" x2="110" y2="300"/>'
            '<circle id="notch_cap" cx="110" cy="4" r="3"/></g>'
            '<rect id="Pocket" x="300" y="0" width="90" height="110"/>'
            '<ellipse id="CollarPad" cx="500" cy="60" rx="40" ry="20"/>'
            '</svg>'
        )
        svg_pieces = parsers.parse_svg_patterns(svg_txt, unit="mm")
        self.assertEqual(len(svg_pieces), 3)
        sleeve = next(p for p in svg_pieces if p["name"] == "Sleeve")
        self.assertGreaterEqual(len(sleeve["outline"]), 6)
        self.assertEqual(len(sleeve["internal_lines"]), 1)
        self.assertEqual(len(sleeve["notches"]), 1)

    def test_all_four_new_verbs_schemas_notes_routes_and_refusals(self):
        good_ops = [
            {"kind": "garment_pattern_tools", "target": OBJ_G1, "parameters": {"operation": "ADD_DART", "dart_width_mm": 22.0}},
            {"kind": "garment_pattern_tools", "target": OBJ_G1, "parameters": {"operation": "CREATE_PRIMITIVE", "primitive_shape": "ELLIPSE", "width_mm": 240.0, "height_mm": 320.0}},
            {"kind": "garment_pattern_tools", "target": OBJ_G1, "parameters": {"operation": "CLONE_PATTERN", "sew_to_source": True}},
            {"kind": "garment_pattern_tools", "target": OBJ_G1, "parameters": {"operation": "MIRROR_COPY", "mirror_plane": "LR"}},
            {"kind": "garment_pattern_tools", "target": OBJ_G1, "parameters": {"operation": "MEASURE_EASE", "body_object": OBJ_BODY, "size_chart": "ANIME_STANDARD"}},
            {"kind": "garment_pattern_tools", "target": OBJ_G1, "parameters": {"operation": "AUTO_ARRANGE", "body_object": OBJ_BODY, "guide_region": "TORSO"}},
            {"kind": "garment_flat_retopo", "target": OBJ_G1, "parameters": {"operation": "FULL_2D_RETOPO", "spacing_mm": 24.0}},
            {"kind": "garment_procedural_shell", "target": OBJ_G1, "parameters": {"operation": "ADD_ZIPPER", "zipper_open": 0.45}},
            {"kind": "garment_procedural_shell", "target": OBJ_G1, "parameters": {"operation": "RETARGET_BODY_SHAPE", "body_object": OBJ_BODY, "target_body_object": OBJ_BODY2}},
            {"kind": "deformable_physics_sim", "target": OBJ_G1, "parameters": {"operation": "SIMULATE_TIMELINE", "role": "SOFT_BODY", "soft_body_preset": "SQUISHY_RUBBER", "colliders": [OBJ_BODY]}},
            {"kind": "wrinkle_tension_maps", "target": OBJ_G1, "parameters": {"operation": "FULL_PIPELINE", "compress_frame": 10, "stretch_frame": 20, "region_gains": [1.4, 1.0, 0.8, 0.5]}},
            {"kind": "garment_stylized_folds", "target": OBJ_G1, "parameters": {"mode": "BEVEL_SELECTED", "bevel_width_mm": 5.0}},
        ]
        for op in good_ops:
            v = validate_operation(op)
            self.assertEqual(v["kind"], op["kind"])
        self.assertEqual(
            affected_references(validate_operation(good_ops[8])),
            (OBJ_G1, OBJ_BODY, OBJ_BODY2),
        )
        for sz in ("XS", "S", "M", "L", "XL", "ANIME_STANDARD"):
            self.assertIn(sz, gpat_spec.STANDARD_SIZE_CHARTS)
        with self.assertRaises(TypeError):
            gpat_spec.STANDARD_SIZE_CHARTS["M"] = {}
        with self.assertRaises(TypeError):
            gpat_spec.STANDARD_SIZE_CHARTS["M"]["waist"] = 999.0

        bad_ops = [
            {"kind": "garment_pattern_tools", "target": OBJ_G1, "parameters": {"operation": "AUTO_ARRANGE"}},
            {"kind": "garment_pattern_tools", "target": OBJ_BODY, "parameters": {"operation": "DIAGNOSE_CLOTH", "body_object": OBJ_BODY}},
            {"kind": "garment_flat_retopo", "target": OBJ_G1, "parameters": {"operation": "SYNC_3D_MIRROR", "guide_object": OBJ_G1}},
            {"kind": "garment_procedural_shell", "target": OBJ_G1, "parameters": {"operation": "RETARGET_BODY_SHAPE", "body_object": OBJ_BODY}},
            {"kind": "garment_procedural_shell", "target": OBJ_BODY, "parameters": {"operation": "HIDE_COVERED_BODY"}},
            {"kind": "deformable_physics_sim", "target": OBJ_G1, "parameters": {"operation": "SIMULATE_TIMELINE", "role": "COLLIDER"}},
            {"kind": "deformable_physics_sim", "target": OBJ_G1, "parameters": {"operation": "SIMULATE_TIMELINE", "colliders": [OBJ_G1]}},
        ]
        for bad in bad_ops:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation(bad)

        for kind in (
            *gpat_spec.GARMENT_PATTERN_KINDS,
            *gproc_spec.GARMENT_PROCEDURAL_KINDS,
            *dsim_spec.DEFORMABLE_KINDS,
        ):
            self.assertTrue(kind_notes.note(kind), kind)
            self.assertIn(kind, learn_routes.answered())

    def test_garment_studio_card_compact_height_and_new_disclosures(self):
        calls = []
        src = SimpleNamespace(
            snapshot=lambda: card_mod.Snapshot(body_name="Avatar", garment_name="Jacket", tri_count=1900),
            apply=lambda act, opts, _h: (calls.append((act, dict(opts))), (True, "success", "OK", ""))[1],
        )
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
        card = card_mod.GarmentStudioCard(src)
        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertLessEqual(plan.card[3], 625.0, "Collapsed GarmentStudioCard too tall: %.1f" % plan.card[3])   # Kit rhythm (4.1.0).
                for act in ("toggle_patterns", "toggle_flat_retopo", "toggle_folds", "toggle_wrinkles", "toggle_trim"):
                    self.assertIn(act, plan.hit_actions())

        card.act("toggle_patterns", None, host)
        plan_p = card.layout(VIEW, 1280, 1400, 1.0, kit.UiState())   # Full open drawer (scrolls at 800).
        for act in ("import_pattern", "export_pattern", "extract_patterns", "pattern_edit_apply", "auto_arrange", "live_drape", "body_shell", "dat_physics"):
            self.assertIn(act, plan_p.hit_actions())
        card.act("toggle_patterns", None, host)

        card.act("toggle_flat_retopo", None, host)
        plan_r = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        for act in ("retopo_prepare", "retopo_build", "retopo_sync", "retopo_finalize", "retopo_bake_maps"):
            self.assertIn(act, plan_r.hit_actions())
        card.act("toggle_flat_retopo", None, host)

        card.act("toggle_trim", None, host)
        plan_t = card.layout(VIEW, 1280, 1400, 1.0, kit.UiState())   # Full open drawer (scrolls at 800).
        for act in ("proc_edge_grow", "proc_zipper", "proc_rips", "proc_hide_body"):
            self.assertIn(act, plan_t.hit_actions())


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class StKnnAndDeformablePhysicsHostTests(unittest.TestCase):
    def _two_sheets(self, z_gap=0.004):
        xs = np.linspace(0.0, 0.2, 5)
        ys = np.linspace(0.0, 0.2, 5)
        g = np.stack(np.meshgrid(xs, ys, indexing="ij"), axis=-1).reshape(-1, 2)
        n1 = len(g)
        v1 = np.column_stack([g, np.full(n1, 0.20)])
        v2 = np.column_stack([g, np.full(n1, 0.20 + z_gap)])
        verts = np.vstack([v1, v2])
        tris, edges = [], []
        for base in (0, n1):
            for i in range(4):
                for j in range(4):
                    a = base + i * 5 + j
                    b, c, d = a + 1, a + 5, a + 6
                    tris.append((a, b, d))
                    tris.append((a, d, c))
                    edges.extend([(a, b), (a, c), (b, d), (c, d)])
        return verts, np.asarray(tris, dtype=np.int32), np.asarray(edges, dtype=np.int32)

    def test_st_knn_exact_primitives_top4_and_cfl_self_healing(self):
        from angelo_agent.cloth_st_knn import (
            SpatioTemporalKnnDetector,
            point_triangle_closest,
            segment_segment_closest,
        )

        # Exact Voronoi point-triangle distance
        d2, q, bary = point_triangle_closest(
            np.array([0.25, 0.25, 0.05]),
            np.array([0.0, 0.0, 0.0]), np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]),
        )
        self.assertAlmostEqual(d2, 0.0025, places=6)
        self.assertAlmostEqual(sum(bary), 1.0, places=6)

        # Exact parallel-safe segment-segment distance
        ed2, s, t, _c1, _c2 = segment_segment_closest(
            np.array([0.0, 0.0, 0.0]), np.array([1.0, 0.0, 0.0]),
            np.array([0.5, -0.5, 0.01]), np.array([0.5, 0.5, 0.01]),
        )
        self.assertAlmostEqual(ed2, 0.0001, places=6)
        self.assertAlmostEqual(s, 0.5, places=4)
        self.assertAlmostEqual(t, 0.5, places=4)

        verts, tris, _edges = self._two_sheets(z_gap=0.004)
        det = SpatioTemporalKnnDetector(verts, tris, query_radius=0.01, hash_stride=3)
        r0 = det.detect(verts)
        self.assertTrue(r0["hash_refreshed"])
        self.assertGreater(len(r0["vt_pairs"]), 10)
        self.assertGreater(len(r0["ee_pairs"]), 4)

        # Small move (< 0.5*r): amortized temporal reuse (no hash rebuild on step 1)
        verts_small = verts.copy()
        verts_small[:, 2] += 0.001
        r1 = det.detect(verts_small)
        self.assertFalse(r1["hash_refreshed"])
        self.assertFalse(r1["cfl_triggered"])
        self.assertGreater(len(r1["vt_pairs"]), 10)

        # Fast flick (> 0.5*r): CFL self-healing forces immediate hash refresh!
        verts_fast = verts_small.copy()
        verts_fast[:, 0] += 0.02
        r2 = det.detect(verts_fast)
        self.assertTrue(r2["cfl_triggered"])
        self.assertTrue(r2["hash_refreshed"])

        # Coarse 25 cm triangles must still detect close VT/EE contacts without dropping faces (B18)
        coarse_v = np.array([
            [0.0, 0.0, 0.0], [0.25, 0.0, 0.0], [0.25, 0.25, 0.0], [0.0, 0.25, 0.0],
            [0.05, 0.05, 0.004], [0.30, 0.05, 0.004], [0.30, 0.30, 0.004], [0.05, 0.30, 0.004],
        ], dtype=np.float64)
        coarse_t = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]], dtype=np.int32)
        det_c = SpatioTemporalKnnDetector(coarse_v, coarse_t, query_radius=0.012, hash_stride=1)
        rc = det_c.detect(coarse_v)
        self.assertGreater(len(rc["vt_pairs"]), 0, "Coarse 25 cm triangle VT contact missed!")

    def test_deformable_soft_body_cloth_tearing_plasticity_pc2_and_safe_npz(self):
        from angelo_agent.deformable_solver_core import DeformableSimSession
        from angelo_agent.deformable_solver_utils import (
            FULL_NN_KEYS,
            blender_to_yup,
            build_tet_cage,
            eval_tet_skinning,
            load_neural_step_weights,
            write_pc2_point_cache,
            yup_to_blender,
        )

        # Exact orthogonal Z-up <-> Y-up round-trip
        pts = np.array([[1.0, 2.0, 3.0], [-0.5, 0.2, 1.4]])
        self.assertTrue(np.allclose(yup_to_blender(blender_to_yup(pts)), pts, atol=1e-12))

        # Volumetric tet cage & exact skinning recovery on a unit cube surface
        cube_v = np.array([[x, y, z] for x in (0.0, 0.2) for y in (0.0, 0.2) for z in (0.3, 0.5)])
        cage = build_tet_cage(cube_v, resolution=2)
        self.assertEqual(len(cage["tets"]), 2 * 2 * 2 * 5)
        skinned = eval_tet_skinning(cage["verts"], cage["tets"], cage["skin_tet"], cage["skin_bary"])
        self.assertTrue(np.allclose(skinned, cube_v, atol=1e-6))

        # Soft-body simulation drops under gravity without exploding
        cube_tris = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5]], dtype=np.int32)
        sb = DeformableSimSession(cube_v, cube_tris, np.zeros((0, 2), dtype=np.int32), role="SOFT_BODY", soft_body_preset="SQUISHY_RUBBER", tet_resolution=2)
        res_sb = sb.step_frame(dt=1.0 / 24.0, substeps=2, iterations=4)
        self.assertEqual(res_sb["tet_count"], 40)
        self.assertTrue(np.all(np.isfinite(sb.current_surface_positions())))

        # Cloth simulation with tearing + plasticity + safe .npz learned step weights + .pc2 export
        verts, tris, edges = self._two_sheets(z_gap=0.004)
        with tempfile.TemporaryDirectory() as td:
            h = 16
            rng = np.random.default_rng(42)
            npz_path = Path(td) / "test_step_weights.npz"
            np.savez(
                npz_path,
                enc_w=(rng.normal(0, 0.05, (9, h))).astype(np.float32), enc_b=np.zeros(h, dtype=np.float32),
                msg_w=(rng.normal(0, 0.05, (h, h))).astype(np.float32), msg_b=np.zeros(h, dtype=np.float32),
                mlp1_w=(rng.normal(0, 0.05, (h, h * 2))).astype(np.float32), mlp1_b=np.zeros(h * 2, dtype=np.float32),
                mlp2_w=(rng.normal(0, 0.05, (h * 2, h))).astype(np.float32), mlp2_b=np.zeros(h, dtype=np.float32),
                dir_w=(rng.normal(0, 0.05, (h, 3))).astype(np.float32), dir_b=np.zeros(3, dtype=np.float32),
                scale_w=(rng.normal(0, 0.01, (h, 3))).astype(np.float32), scale_b=np.zeros(3, dtype=np.float32),
            )
            good_sha = hashlib.sha256(npz_path.read_bytes()).hexdigest()
            # Unconfined temp path outside ANGELO_STATE_DIR/ANGELO_LIBRARY_DIR/assets must be rejected (B3).
            with self.assertRaises(ValueError):
                load_neural_step_weights(npz_path, expected_sha256=good_sha)
            with mock.patch.dict(os.environ, {"ANGELO_STATE_DIR": td}):
                loaded = load_neural_step_weights(npz_path, expected_sha256=good_sha)
                self.assertEqual(loaded["_sha256"], good_sha)
                with self.assertRaises(ValueError):
                    load_neural_step_weights(npz_path, expected_sha256="0" * 64)
                # Corrupted 1D bias shape in a 24-tensor archive must raise ValueError with "Incompatible shape" (B3).
                bad24 = Path(td) / "bad_bias_24.npz"
                w = 16
                bad_tensors = {
                    "input_encoder.0.weight": np.zeros((w, 9), np.float32), "input_encoder.0.bias": np.zeros((1,), np.float32),
                    "input_encoder.2.weight": np.zeros((w, w), np.float32), "input_encoder.2.bias": np.zeros((w,), np.float32),
                    "blocks.0.norm1.weight": np.ones((w,), np.float32), "blocks.0.norm1.bias": np.zeros((w,), np.float32),
                    "blocks.0.projection.weight": np.zeros((w, w), np.float32), "blocks.0.projection.bias": np.zeros((w,), np.float32),
                    "blocks.0.norm2.weight": np.ones((w,), np.float32), "blocks.0.norm2.bias": np.zeros((w,), np.float32),
                    "blocks.0.mlp.0.weight": np.zeros((4 * w, w), np.float32), "blocks.0.mlp.0.bias": np.zeros((4 * w,), np.float32),
                    "blocks.0.mlp.2.weight": np.zeros((w, 4 * w), np.float32), "blocks.0.mlp.2.bias": np.zeros((w,), np.float32),
                    "output_norm.weight": np.ones((w,), np.float32), "output_norm.bias": np.zeros((w,), np.float32),
                    "direction_head.0.weight": np.zeros((w, w), np.float32), "direction_head.0.bias": np.zeros((w,), np.float32),
                    "direction_head.2.weight": np.zeros((3, w), np.float32), "direction_head.2.bias": np.zeros((3,), np.float32),
                    "scale_head.0.weight": np.zeros((w, w), np.float32), "scale_head.0.bias": np.zeros((w,), np.float32),
                    "scale_head.2.weight": np.zeros((3, w), np.float32), "scale_head.2.bias": np.zeros((3,), np.float32),
                }
                self.assertEqual(set(bad_tensors), set(FULL_NN_KEYS))
                np.savez(bad24, **bad_tensors)
                with self.assertRaisesRegex(ValueError, "Incompatible shape"):
                    load_neural_step_weights(bad24)

            cloth = DeformableSimSession(
                verts, tris, edges, role="CLOTH", pin_indices=[0, 4],
                enable_dat=True, enable_plasticity=True, enable_tearing=True, tear_stretch_ratio=1.15,
                weights_npz=loaded,
            )
            # Stretch one vertex strongly to trigger real physical tearing
            cloth.pos[20] += np.array([0.0, 0.0, -0.18])
            res_c = cloth.step_frame(dt=1.0 / 24.0, substeps=2, iterations=3)
            self.assertGreater(res_c["torn_faces"], 0)

            pc2_info = write_pc2_point_cache(Path(td) / "cloth.pc2", np.stack([verts, cloth.pos], axis=0))
            self.assertEqual(pc2_info["frames"], 2)
            self.assertEqual(pc2_info["verts"], len(verts))
            self.assertTrue((Path(td) / "cloth.pc2").read_bytes().startswith(b"POINTCACHE2\x00"))


if __name__ == "__main__":
    unittest.main()
