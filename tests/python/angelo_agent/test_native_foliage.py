# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo Foliage Studio (``foliage_spec``, ``foliage_gen_spec``, ``foliage_program``).

Runs without Blender: verifies palette normalization, group sorting, multi-species mix shares, independent
per-species sample counts, Unreal-style erase-to-target-density, quaternion Z-offset, lasso polygon selection,
reapply math, border-seeded flood-fill cutout (protecting pink/magenta blooms!), block-max-pooled part
segmentation, un-premultiplied PBR maps, grounded Z>=0 botanical meshes, upfront pricing, and v3.0.0 schemas.
"""

import suite_isolation  # noqa: F401  First: never sees real provider accounts.

import ast
import math
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_catalog,
    foliage_gen_spec,
    foliage_program,
    foliage_spec,
    input_policy,
    studio_command_palette,
)


class FoliageSpecTests(unittest.TestCase):
    def test_palette_round_trip_and_unique_seeds(self):
        species = [
            {"name": "Poppy", "objects": ["Poppy_A"], "mix_weight": 3.0, "density": 5.0, "z_offset": -0.03},
            {"name": "Poppy", "objects": ["Poppy_B"], "mix_weight": 1.0, "density": 2.0, "slope_max": 35.0},
            {"name": "Wheat", "objects": ["Wheat_A"], "enabled": False, "use_height": True,
             "height_min": 1.0, "height_max": 12.0},
        ]
        loaded = foliage_spec.load_palette(foliage_spec.dump_palette(species))
        self.assertEqual(len(loaded), 3)
        layers = foliage_spec.palette_to_scatter_layers(loaded)
        self.assertEqual([l["name"] for l in layers], ["Poppy", "Poppy 2", "Wheat"])
        self.assertIn("slope", layers[1]["rules"])
        self.assertIn("height", layers[2]["rules"])
        self.assertEqual(len({l["seed"] for l in layers}), 3)

    def test_mix_shares_and_percentages_sum_to_100(self):
        species = [
            {"name": "A", "enabled": True, "mix_weight": 1.0},
            {"name": "B", "enabled": True, "mix_weight": 1.0},
            {"name": "C", "enabled": True, "mix_weight": 1.0},
            {"name": "Off", "enabled": False, "mix_weight": 50.0},
        ]
        shares = foliage_spec.mix_shares(species)
        self.assertEqual(len(shares), 3)
        self.assertAlmostEqual(sum(s for _, s in shares), 1.0, places=6)
        pcts = foliage_spec.mix_percentages(species)
        self.assertEqual(sum(pcts.values()), 100)
        self.assertNotIn(3, pcts)

    def test_species_sample_counts_independent_vs_override(self):
        rng = np.random.default_rng(7)
        palette = [
            foliage_spec.normalize_species({"name": "DenseGrass", "density": 20.0, "mix_weight": 1.0}, 0),
            foliage_spec.normalize_species({"name": "RareTree", "density": 1.0, "mix_weight": 1.0}, 1),
        ]
        shares = foliage_spec.mix_shares(palette)
        indep, capped, _ = foliage_spec.species_sample_counts(palette, shares, 10.0, None, False, rng)
        self.assertFalse(capped)
        d_indep = dict(indep)
        self.assertGreater(d_indep[0], d_indep[1] * 8)
        over, _, _ = foliage_spec.species_sample_counts(palette, shares, 10.0, 10.0, True, rng)
        d_over = dict(over)
        self.assertAlmostEqual(d_over[0], d_over[1], delta=25)

    def test_sort_palette_by_group_and_resolve_species(self):
        palette = [
            foliage_spec.normalize_species({"name": "Tree", "group": "Canopy"}, 0),
            foliage_spec.normalize_species({"name": "Poppy", "group": "Flowers"}, 1),
            foliage_spec.normalize_species({"name": "Clover", "group": ""}, 2),
        ]
        sorted_pal, remap = foliage_spec.sort_palette_by_group(palette)
        self.assertEqual([sp["name"] for sp in sorted_pal], ["Tree", "Poppy", "Clover"])
        self.assertEqual(remap, {0: 0, 1: 1, 2: 2})
        self.assertEqual(foliage_spec.resolve_species_index(sorted_pal, "Poppy"), 1)
        self.assertEqual(foliage_spec.resolve_species_index(sorted_pal, 2), 2)

    def test_allocate_samples_respects_weights(self):
        rng = np.random.default_rng(42)
        alloc = dict(foliage_spec.allocate_samples(2000, [(0, 0.75), (2, 0.25)], rng))
        self.assertEqual(alloc[0] + alloc[2], 2000)
        self.assertGreater(alloc[0], 1350)
        self.assertLess(alloc[0], 1650)

    def test_unreal_erase_to_target_density(self):
        self.assertAlmostEqual(foliage_spec.effective_erase_strength(50, 10.0, 0.0, 0.8), 0.8)
        self.assertAlmostEqual(foliage_spec.effective_erase_strength(100, 10.0, 4.0, 1.0), 0.6)
        self.assertEqual(foliage_spec.effective_erase_strength(20, 10.0, 4.0, 1.0), 0.0)

    def test_z_offset_and_rotated_up_axis(self):
        pos = np.array([[0.0, 0.0, 1.0], [2.0, 0.0, 1.0]])
        nrm = np.array([[0.0, 0.0, 1.0], [1.0, 0.0, 0.0]])
        world_sink = foliage_spec.apply_z_offset(pos, nrm, -0.1, align=0.0)
        self.assertAlmostEqual(world_sink[0, 2], 0.9)
        self.assertAlmostEqual(world_sink[1, 2], 0.9)
        normal_sink = foliage_spec.apply_z_offset(pos, nrm, -0.1, align=1.0)
        self.assertAlmostEqual(normal_sink[1, 0], 1.9, places=5)
        self.assertAlmostEqual(normal_sink[1, 2], 1.0, places=5)
        q = foliage_spec.align_quaternion_np(nrm, 1.0)
        up = foliage_spec.rotated_up_axis(q)
        np.testing.assert_allclose(up[1], [1.0, 0.0, 0.0], atol=1e-5)

    def test_lasso_contains_square(self):
        poly = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
        inside = foliage_spec.lasso_contains([(5.0, 5.0), (15.0, 5.0), (-1.0, 2.0), (2.0, 9.0)], poly)
        self.assertEqual(inside.tolist(), [True, False, False, True])

    def test_reapply_attributes_and_remap(self):
        rng = np.random.default_rng(7)
        rot = np.tile(np.array([1.0, 0.0, 0.0, 0.0]), (4, 1))
        scl = np.ones(4)
        nrm = np.tile(np.array([0.0, 0.0, 1.0]), (2, 1))
        spec = foliage_spec.normalize_species({"scale_min": 2.0, "scale_max": 3.0, "align": 0.5, "tilt": 15.0})
        new_rot, new_scl = foliage_spec.reapply_attributes(rot, scl, [1, 3], nrm, spec, rng, blend=1.0)
        self.assertAlmostEqual(new_scl[0], 1.0)
        self.assertTrue(2.0 <= new_scl[1] <= 3.0 and 2.0 <= new_scl[3] <= 3.0)
        np.testing.assert_allclose(np.linalg.norm(new_rot, axis=1), 1.0, atol=1e-6)
        remapped, keep = foliage_spec.remap_layer_indices([0, 1, 2, 1, 0], {0: 0, 2: 1})
        self.assertEqual(keep.tolist(), [True, False, True, False, True])
        self.assertEqual(remapped[keep].tolist(), [0, 1, 0])


class FoliageGenSpecTests(unittest.TestCase):
    def _synthetic_magenta_atlas(self, size=128):
        img = np.zeros((size, size, 4), dtype=np.float32)
        img[:, :, 0], img[:, :, 1], img[:, :, 2], img[:, :, 3] = 1.0, 0.0, 1.0, 1.0
        s = size / 128.0
        img[int(16 * s):int(52 * s), int(16 * s):int(48 * s), :3] = (0.35, 0.62, 0.94)
        img[int(18 * s):int(50 * s), int(72 * s):int(108 * s), :3] = (0.30, 0.58, 0.90)
        img[int(70 * s):int(116 * s), int(14 * s):int(54 * s), :3] = (0.18, 0.55, 0.16)
        img[int(72 * s):int(118 * s), int(70 * s):int(112 * s), :3] = (0.20, 0.58, 0.19)
        return img

    def test_border_flood_protects_interior_pink_bloom(self):
        # Pink flower surrounded by green calyx on a magenta background: exterior keyed, interior pink kept!
        img = np.zeros((96, 96, 4), dtype=np.float32)
        img[:, :, 0], img[:, :, 1], img[:, :, 2], img[:, :, 3] = 1.0, 0.0, 1.0, 1.0
        img[20:76, 20:76, :3] = (0.18, 0.55, 0.16)   # Green outer ring
        img[32:64, 32:64, :3] = (0.95, 0.15, 0.85)   # Interior vibrant pink/magenta petal
        out = foliage_gen_spec.extract_alpha_and_defringe(img, bg_mode="AUTO")
        self.assertLess(float(out[0, 0, 3]), 0.05)
        self.assertGreater(float(out[48, 48, 3]), 0.95)

    def test_magenta_key_defringe_and_block_max_pool_segmentation(self):
        atlas = self._synthetic_magenta_atlas(256)
        # Add a thin 2px vertical green stem that strided downsampling could skip!
        atlas[140:230, 127:129, :3] = (0.15, 0.50, 0.14)
        recipe = foliage_gen_spec.analyze_photo_locally(atlas, name="Blue Poppy")
        self.assertEqual(recipe["shape"], "FLOWER")
        defringed = foliage_gen_spec.extract_alpha_and_defringe(atlas, bg_mode="AUTO")
        self.assertLess(float(defringed[0, 0, 3]), 0.05)
        self.assertGreater(float(defringed[60, 60, 3]), 0.95)
        # 10-pass defringe bleeds blue outward into adjacent transparent margin (2px above y=32)
        edge_px = defringed[30, 60, :3]
        self.assertLess(float(edge_px[0]), 0.5)
        self.assertGreater(float(edge_px[2]), 0.7)
        parts = foliage_gen_spec.segment_atlas_parts(defringed, min_area_frac=0.0002)
        kinds = [p["kind"] for p in parts]
        self.assertIn("PETAL", kinds)
        self.assertIn("LEAF", kinds)
        self.assertIn("STEM", kinds)

    def test_pbr_maps_unpremultiplied_and_all_four_plant_shapes(self):
        atlas = self._synthetic_magenta_atlas(96)
        defringed = foliage_gen_spec.extract_alpha_and_defringe(atlas, bg_mode="AUTO")
        pbr = foliage_gen_spec.derive_pbr_maps(defringed)
        self.assertEqual(set(pbr), {"normal", "roughness", "transmission"})
        for key, arr in pbr.items():
            self.assertEqual(arr.shape, (96, 96, 4), key)
            self.assertGreaterEqual(float(arr.min()), 0.0)
            self.assertLessEqual(float(arr.max()), 1.0)
        # Transmission RGB stays bright (not premultiplied to 0) on defringed edge pixels!
        self.assertGreater(float(pbr["transmission"][15, 30, 2]), 0.2)
        np.testing.assert_allclose(pbr["normal"][0, 0, :3], (0.5, 0.5, 1.0), atol=1e-4)

        parts = foliage_gen_spec.segment_atlas_parts(defringed)
        for shape in ("FLOWER", "GRASS", "FERN", "SHRUB"):
            recipe = foliage_gen_spec.analyze_photo_locally(atlas, name=shape, shape_hint=shape)
            mesh = foliage_gen_spec.assemble_botanical_plant(recipe, parts, budget="MEDIUM", seed=1)
            self.assertGreater(mesh["tris"], 80, shape)
            self.assertGreaterEqual(float(mesh["verts"][:, 2].min()), -1e-5, shape)
            self.assertEqual(len(mesh["face_mat_indices"]), len(mesh["faces"]))
            if shape in {"FLOWER", "GRASS", "SHRUB"}:
                self.assertIn(1, mesh["face_mat_indices"], f"{shape} needs opaque stem material")
            if shape == "SHRUB":
                # Shrub foliage cards must reach above 40% of total height (on branches, not only base)
                self.assertGreater(float(mesh["verts"][:, 2].max()), 0.5)

    def test_cost_estimation_honors_flow_prices(self):
        usd_local, desc_local = foliage_gen_spec.estimate_foliage_cost(local_only=True)
        self.assertEqual(usd_local, 0.0)
        self.assertIn("Local", desc_local)
        img_m = {"mode": "gemini_images_api", "id": "gemini-3.1-flash-image"}
        mesh_m = {"mode": "meshy_api", "id": "meshy-t3-preview"}
        usd_atlas, _ = foliage_gen_spec.estimate_foliage_cost(img_m, mesh_m, use_volumetric=False)
        usd_both, _ = foliage_gen_spec.estimate_foliage_cost(img_m, mesh_m, use_volumetric=True)
        self.assertAlmostEqual(usd_atlas, 0.101, places=3)
        self.assertAlmostEqual(usd_both, 0.501, places=3)


class FoliageIntegrationContractTests(unittest.TestCase):
    def test_foliage_brush_is_classified_as_holding_tool(self):
        self.assertIn("angelo.foliage_brush", input_policy.HOLDING_TOOLS)

    def test_command_palette_discovers_foliage_studio(self):
        hits = studio_command_palette.search_studio_commands("foliage photo")
        self.assertTrue(any(h["id"] == "foliage_studio" for h in hits))

    def test_v300_foliage_actions_registered_and_validated(self):
        self.assertIn("foliage_studio", action_catalog.ACTION_SCHEMAS)
        self.assertIn("foliage_generate", action_catalog.ACTION_SCHEMAS)
        H = "scn:" + "a" * 32 + ":1"
        ok_op = {"kind": "foliage_studio", "target": H, "parameters": {"operation": "DESCRIBE"}}
        action_catalog.validate_operation(ok_op)
        bad_paint = {"kind": "foliage_studio", "target": H, "parameters": {"operation": "PAINT_STROKE", "path_points": []}}
        with self.assertRaises(ValueError):
            action_catalog.validate_operation(bad_paint)
        gen_op = {"kind": "foliage_generate", "target": H, "parameters": {"photo_path": "/tmp/plant.png", "shape": "FLOWER"}}
        action_catalog.validate_operation(gen_op)
        self.assertEqual(foliage_program.foliage_references(
            {"kind": "foliage_studio", "parameters": {"surface_object": "Ground", "plant_objects": ["Poppy"]}}),
            ["Ground", "Poppy"])

    def test_every_foliage_operator_has_explicit_bl_description(self):
        for fname in ("foliage_brush.py", "foliage_ops.py", "foliage_stroke.py"):
            tree = ast.parse((ADDON / fname).read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.ClassDef) and "_OT_" in node.name:
                    assigns = {t.id for stmt in node.body if isinstance(stmt, ast.Assign)
                               for t in stmt.targets if isinstance(t, ast.Name)}
                    self.assertIn("bl_description", assigns, f"{fname}:{node.name}")


if __name__ == "__main__":
    unittest.main()
