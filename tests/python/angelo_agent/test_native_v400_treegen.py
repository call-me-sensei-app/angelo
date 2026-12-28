# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host, ABI, security, and cross-platform parity tests for Angelo v4.0.0 TreeGen Native Botany."""

import suite_isolation  # noqa: F401

import json
from pathlib import Path
import sys
import tempfile
import types
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import action_v400_registry as v4r  # noqa: E402
from angelo_agent.action_catalog import ACTION_SCHEMAS, validate_operation  # noqa: E402
from angelo_agent.agent_catalog_data import ACTION_ALIASES, ACTION_ROUTING_HINTS  # noqa: E402
from angelo_agent.agent_catalog_examples import READ_ONLY_OP_VALUES  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.studios.treegen import native as tg_native  # noqa: E402
from angelo_agent.studios.treegen import spec as tg_spec  # noqa: E402


class TestTreeGenSpecAndCatalog(unittest.TestCase):
    def test_schema_validation_rules_and_catalog_registration(self):
        self.assertIn("treegen_studio", ACTION_SCHEMAS)
        self.assertIn("treegen_studio", ACTION_ROUTING_HINTS)
        self.assertIn("treegen", ACTION_ALIASES)
        self.assertIn("botany", ACTION_ALIASES)
        self.assertIn("CATALOG", READ_ONLY_OP_VALUES["treegen_studio"][1])

        valid_ops = [
            {"operation": "CATALOG", "query": "Oak", "kind": "tree"},
            {"operation": "GROW_PLANT", "species": "English Oak", "height": 12.0, "habit": "old", "autumn": 0.6, "leaf_color": "#4e752d"},
            {"operation": "GROW_PLANT", "species": "Giant Bamboo", "num_settings": {"stemCount": 7, "stemThickness": 0.08, "branchCount": 4, "subBranches": 2, "bladeCount": 6, "bladeScale": 1.1}},
            {"operation": "EDIT_PLANT", "target_object": "Oak_1", "droop": 0.4, "resolution": 512},
            {"operation": "BAKE_LODS", "target_object": "Oak_1", "include_impostor": True},
            {"operation": "GROW_GROUND", "ground_preset": "meadow", "turf_quality": "LIGHT"},
            {"operation": "GENERATE_WATER", "water_metres": 32.0, "water_wind": 12.0},
            {"operation": "IMPORT_TREEGEN", "recipe_path": "/tmp/oak.treegen"},
        ]
        for params in valid_ops:
            out = validate_operation({"kind": "treegen_studio", "target": "doc:scene:0", "parameters": params})
            self.assertEqual(out["parameters"]["operation"], params["operation"])

        # Reject missing recipe_path, bad hex color, and unsupported settings
        for bad_params in (
            {"operation": "IMPORT_TREEGEN"},
            {"operation": "GROW_PLANT", "leaf_color": "not-a-hex"},
            {"operation": "GROW_PLANT", "num_settings": {"nonexistent_key": 1.0}},
            {"operation": "GROW_PLANT", "text_settings": {"nonexistent_key": "abc"}},
        ):
            with self.subTest(bad_params=bad_params), self.assertRaises(ValueError):
                validate_operation({"kind": "treegen_studio", "target": "doc:scene:0", "parameters": bad_params})

    def test_material_hash_geometry_reuse_and_lod_overrides(self):
        h1 = tg_spec.compute_material_hash("English Oak", 512, {"height": 10.0, "seed": 1}, {"habit": "natural"})
        h2 = tg_spec.compute_material_hash("English Oak", 512, {"height": 15.0, "seed": 9, "droop": 0.5}, {"habit": "natural", "detail": "closeup"})
        h3 = tg_spec.compute_material_hash("English Oak", 512, {"height": 10.0, "autumn": 0.8}, {"habit": "natural"})
        self.assertEqual(h1, h2)
        self.assertNotEqual(h1, h3)

        prev = {"species": "English Oak", "tex_hash": h1}
        nxt_geom = {"species": "English Oak", "tex_hash": h2}
        nxt_mat = {"species": "English Oak", "tex_hash": h3}
        self.assertTrue(tg_spec.can_reuse_textures(prev, nxt_geom, "tree"))
        self.assertFalse(tg_spec.can_reuse_textures(prev, nxt_mat, "tree"))
        self.assertFalse(tg_spec.can_reuse_textures(prev, nxt_geom, "flower"))

        l1_n, l1_t = tg_spec.lod_recipe_overrides({"density": 1.0, "leafSize": 0.25, "branches": 8}, {"detail": "closeup"}, 1)
        l2_n, l2_t = tg_spec.lod_recipe_overrides({"density": 1.0, "leafSize": 0.25, "branches": 8}, {"detail": "closeup"}, 2)
        self.assertEqual(l1_n["resolution"], 0.0)
        self.assertEqual(l2_n["resolution"], 0.0)
        self.assertEqual(l1_t["detail"], "balanced")
        self.assertEqual(l2_t["detail"], "balanced")
        self.assertLess(l2_n["curveRes"], l1_n["curveRes"])
        self.assertLess(l1_n["curveRes"], 1.0)
        self.assertLess(l2_n["ringRes"], l1_n["ringRes"])
        self.assertLess(l2_n["density"], l1_n["density"])
        self.assertGreater(l2_n["leafSize"], l1_n["leafSize"])

    def test_parse_treegen_recipe_json_and_staged_symlink_refusal(self):
        raw = json.dumps({"recipe": {"species": "Silver Birch", "height": 14, "habit": "old", "unknown": 999}})
        parsed = tg_spec.parse_treegen_recipe_json(raw)
        self.assertEqual(parsed["species"], "Silver Birch")
        self.assertEqual(parsed["num_settings"], {"height": 14.0})
        self.assertEqual(parsed["text_settings"], {"habit": "old"})

        with self.assertRaises(ValueError):
            tg_spec.parse_treegen_recipe_json("{}")
        with self.assertRaises(ValueError):
            tg_spec.parse_treegen_recipe_json("x" * (1024 * 1024 + 10))

        # Staged PREVIEW validation must refuse symlink recipe paths fail-closed.
        with tempfile.TemporaryDirectory() as td:
            real_f = Path(td) / "real.treegen"
            real_f.write_text(raw, encoding="utf-8")
            link_f = Path(td) / "link.treegen"
            link_f.symlink_to(real_f)
            staged_ctx = types.SimpleNamespace(track_id="trk_1", extras={}, objects={}, aliases={}, scene=None)
            with self.assertRaises(RefusalError):
                v4r.v400_apply_scene_or_create_kernel(
                    staged_ctx,
                    {"kind": "treegen_studio", "parameters": {"operation": "IMPORT_TREEGEN", "recipe_path": str(link_f)}},
                )

    def test_cross_platform_packaging_and_license_hygiene(self):
        self.assertTrue((ROOT / "extern/treegen/LICENSE").is_file())
        self.assertTrue((ROOT / "extern/treegen/README.blender").is_file())
        self.assertTrue((ROOT / "intern/angelo_treegen/THIRD_PARTY_NOTICES.md").is_file())
        shipped = (ROOT / "scripts/angelo/shipped_sources.py").read_text(encoding="utf-8")
        for lib_name in (
            "libbf_intern_angelo_treegen.dylib",
            "libbf_intern_angelo_treegen.so",
            "bf_intern_angelo_treegen.dll",
        ):
            self.assertIn(lib_name, shipped)
        creator = (ROOT / "source/creator/CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("bf_intern_angelo_treegen", creator)


class TestTreeGenNativeABI(unittest.TestCase):
    def setUp(self):
        self.lib = tg_native.load_native_library()
        if self.lib is None:
            self.skipTest("bf_intern_angelo_treegen native library not present in test environment")

    def test_catalog_and_species_search(self):
        st = tg_native.native_status()
        self.assertTrue(st["available"])
        self.assertEqual(st["abi_version"], 1)
        self.assertGreaterEqual(st["species_count"], 2137)

        kinds = {it["kind"] for it in tg_native.list_species()}
        self.assertTrue({"tree", "shrub", "flower", "fern", "crop", "grass", "nature", "rock"}.issubset(kinds))

        entry, sugg = tg_native.resolve_species_name("english oak")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["name"], "English Oak")
        self.assertEqual(entry["kind"], "tree")
        self.assertEqual(sugg, [])

        # ProcThreeTree v2.25.0 New Zealand & southern Africa additions + diacritic-folded ASCII lookup.
        nz_entry, nz_sugg = tg_native.resolve_species_name("Kakabeak")
        self.assertIsNotNone(nz_entry)
        self.assertEqual(nz_entry["name"], "Kākābeak")
        self.assertEqual(nz_sugg, [])
        poh_hits = tg_native.search_species(query="Pohutukawa", kind="ALL", limit=5)
        self.assertTrue(any(it["name"] == "Pōhutukawa" for it in poh_hits))

        missing, sugg2 = tg_native.resolve_species_name("Englsh Ook")
        self.assertIsNone(missing)
        self.assertIn("English Oak", sugg2)

    def test_grow_z_up_compaction_determinism_wind_and_pbr_maps(self):
        parts_a = tg_native.grow_plant("English Oak", {"seed": 42, "resolution": 256}, {"detail": "balanced"})
        parts_b = tg_native.grow_plant("English Oak", {"seed": 42, "resolution": 256}, {"detail": "balanced"})
        self.assertEqual(len(parts_a), 2)
        wood, leaf = parts_a[0], parts_a[1]
        self.assertFalse(wood["is_leaf"])
        self.assertTrue(leaf["is_leaf"])

        # Z-up coordinates: oak stands tall along +Z
        self.assertGreater(wood["bounds_max"][2], 4.0)
        self.assertGreater(leaf["bounds_max"][2], 4.0)

        # Deterministic across runs
        self.assertTrue(np.array_equal(wood["positions"], parts_b[0]["positions"]))
        self.assertTrue(np.array_equal(leaf["base_color"], parts_b[1]["base_color"]))

        # Normals are unit-length, wind_mask & wind_rgba are bounded in [0, 1]
        nlen = np.linalg.norm(wood["normals"], axis=1)
        self.assertTrue(np.allclose(nlen, 1.0, atol=1e-3))
        self.assertTrue(np.all((leaf["wind_mask"] >= 0.0) & (leaf["wind_mask"] <= 1.0)))
        self.assertEqual(leaf["wind_rgba"].shape, (leaf["vertex_count"], 4))
        self.assertTrue(np.all((leaf["wind_rgba"] >= 0.0) & (leaf["wind_rgba"] <= 1.0)))

        # Level-0 PBR maps: bark has no scatter, leaf has scatter + alpha cutout
        self.assertEqual(wood["base_color"].shape, (256, 256, 4))
        self.assertEqual(wood["orm"].shape, (256, 256, 4))
        self.assertIsNone(wood["scatter"])
        self.assertEqual(leaf["scatter"].shape, (256, 256, 4))
        self.assertLess(int(leaf["base_color"][:, :, 3].min()), 128)
        self.assertGreater(int(leaf["base_color"][:, :, 3].max()), 200)

        # Closeup mode compacts away orphaned leaf-card vertices (zero unreferenced vertices!)
        closeup = tg_native.grow_plant("Silver Birch", {"seed": 7, "resolution": 0}, {"detail": "closeup"})
        for pt in closeup:
            unique_referenced = int(np.unique(pt["indices"]).size)
            self.assertEqual(unique_referenced, pt["vertex_count"])

        # ProcThreeTree v2.25.0 broken/pollarded trees emit a 3rd cut-wood rings part (non-leaf, textured).
        pollarded = tg_native.grow_plant("English Oak", {"seed": 11, "resolution": 128}, {"habit": "pollarded"})
        self.assertEqual(len(pollarded), 3)
        self.assertFalse(pollarded[0]["is_leaf"])
        self.assertTrue(pollarded[1]["is_leaf"])
        self.assertFalse(pollarded[2]["is_leaf"])
        self.assertGreater(pollarded[2]["index_count"], 0)
        self.assertIsNotNone(pollarded[2]["base_color"])
        self.assertEqual(pollarded[2]["base_color"].ndim, 3)
        self.assertEqual(pollarded[2]["base_color"].shape[2], 4)
        self.assertGreaterEqual(pollarded[2]["base_color"].shape[0], 128)

    def test_ground_turf_soil_and_ocean_water(self):
        turf = tg_native.grow_turf("meadow", quality=0, is_round=True, metres=1.5)
        self.assertEqual(len(turf), 1)
        self.assertGreater(turf[0]["index_count"], 0)
        self.assertIsNotNone(turf[0]["wind_mask"])

        soil = tg_native.paint_soil("meadow", texels=128)
        self.assertEqual(soil[0]["base_color"].shape, (128, 128, 4))
        self.assertEqual(soil[0]["scatter"].shape, (128, 128, 4))

        water = tg_native.make_water(texels=128, metres=16.0, wind=10.0)
        self.assertAlmostEqual(water[0]["ior"], 1.333, places=2)
        self.assertEqual(water[0]["normal"].shape, (128, 128, 4))
        self.assertEqual(water[0]["orm"].shape, (128, 128, 4))
        self.assertEqual(water[0]["scatter"].shape, (128, 128, 4))

    def test_flip_v_normal_sign_delight_zero_and_bandpool_stress(self):
        import concurrent.futures

        # flip_v=True must flip rows AND negate tangent-space normal Y so bumps never invert vertically.
        p_noflip = tg_native.grow_plant("English Oak", {"seed": 3, "resolution": 128}, {"detail": "balanced"}, flip_v=False)
        p_flip = tg_native.grow_plant("English Oak", {"seed": 3, "resolution": 128}, {"detail": "balanced"}, flip_v=True)
        self.assertTrue(np.array_equal(p_noflip[0]["base_color"][::-1], p_flip[0]["base_color"]))
        ny0 = p_noflip[0]["normal"][::-1, :, 1].astype(np.float32) / 127.5 - 1.0
        ny1 = p_flip[0]["normal"][:, :, 1].astype(np.float32) / 127.5 - 1.0
        self.assertLess(float(np.abs(ny0 + ny1).max()), 0.03)

        # delight=0.0 must genuinely disable delighting (not fall back to default 1.0).
        p_delight = tg_native.grow_plant("English Oak", {"seed": 3, "resolution": 128}, {"detail": "balanced"}, delight=1.0)
        p_nodelight = tg_native.grow_plant("English Oak", {"seed": 3, "resolution": 128}, {"detail": "balanced"}, delight=0.0)
        self.assertFalse(np.array_equal(p_delight[0]["base_color"], p_nodelight[0]["base_color"]))

        # Stress BandPool under rapid back-to-back & concurrent multi-thread calls (ABA/UAF regression test).
        def _worker(seed):
            res = tg_native.grow_plant("Silver Birch", {"seed": seed, "resolution": 256}, {"detail": "balanced"})
            return res[0]["vertex_count"], res[1]["vertex_count"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            futs = [ex.submit(_worker, s) for s in range(1, 13)]
            counts = [f.result() for f in futs]
        self.assertTrue(all(a > 0 and b > 0 for a, b in counts))


if __name__ == "__main__":
    unittest.main()
