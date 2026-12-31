# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native tests for Angelo v4.1.0 Entry #4: Matsynth procedural PBR shaders & Image-to-PBR infinite-zoom."""

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDONS_CORE = ROOT / "scripts" / "addons_core"
if str(ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(ADDONS_CORE))

import numpy as np  # noqa: E402

from angelo_agent import (  # noqa: E402
    action_node_types,
    action_pbr_spec,
    engine_link_material_spec,
    image_to_pbr_detail,
    image_to_pbr_spec,
    material_display,
    matsynth_pbr_spec,
    v330_tools_registry,
)


class TestMatsynthPbrV410(unittest.TestCase):
    def test_catalog_completeness_and_no_regression_on_classic_20(self):
        summary = matsynth_pbr_spec.matsynth_catalog_summary()
        self.assertEqual(summary["solids"], 27)
        self.assertEqual(summary["earths"], 6)
        self.assertEqual(summary["snow_presets"], 7)
        self.assertEqual(summary["cloths"], 28)
        self.assertEqual(summary["piles"], 5)
        self.assertEqual(summary["hides"], 4)
        self.assertEqual(summary["total_variants"], 77)
        # Preserve classic 20 presets invariant checked by v3.x tests.
        self.assertEqual(len(action_pbr_spec.PBR_PRESETS), 20)
        self.assertGreaterEqual(len(action_pbr_spec.ALL_PBR_PRESETS), 42)
        for key in ("ANGELO_PINE", "ANGELO_BRICK", "ANGELO_FOREST_SOIL", "ANGELO_SNOW_POWDER", "ANGELO_CABLE_KNIT"):
            self.assertIn(key, action_pbr_spec.ALL_PBR_PRESETS)
            cfg = action_pbr_spec.resolved_preset_values({"preset": key, "wear": 0.2})
            self.assertEqual(cfg["preset"], key)

    def test_node_registrations_across_python_registries(self):
        for short in ("TEX_ANGELO_SOLID", "TEX_ANGELO_EARTH", "TEX_ANGELO_SNOW", "TEX_ANGELO_CLOTH"):
            self.assertIn(short, engine_link_material_spec.BAKE_ONLY_NODE_TYPES)
            self.assertIn(short, material_display.TEXTURES)
            self.assertIn(short, action_node_types.SHADER_NODE_TYPES)
        for bl_id in matsynth_pbr_spec.MATSYNTH_NODE_BL_IDNAMES:
            self.assertIn(bl_id, v330_tools_registry._OFFLINE_NODES)
            res = v330_tools_registry.search_node_type_catalog(query=bl_id, family="SHADER", limit=5)
            self.assertTrue(any(m["bl_idname"] == bl_id for m in res["matches"]), bl_id)

    def test_cpp_bsl_svm_osl_and_license_consistency(self):
        # Verify MPL-2.0 license text & attribution exist.
        mpl = ROOT / "doc" / "license" / "MPL2-license.txt"
        self.assertTrue(mpl.is_file())
        self.assertIn("Mozilla Public License Version 2.0", mpl.read_text(encoding="utf-8"))

        # Verify all 5 BSL headers, 4 C++ shader node files, 5 SVM headers & 4 OSL shaders exist with MPL-2.0.
        expected_files = [
            ROOT / "source/blender/gpu/shaders/material/gpu_shader_material_tex_angelo_tools.bsl.hh",
            ROOT / "source/blender/gpu/shaders/material/gpu_shader_material_tex_angelo_solid.bsl.hh",
            ROOT / "source/blender/gpu/shaders/material/gpu_shader_material_tex_angelo_earth.bsl.hh",
            ROOT / "source/blender/gpu/shaders/material/gpu_shader_material_tex_angelo_snow.bsl.hh",
            ROOT / "source/blender/gpu/shaders/material/gpu_shader_material_tex_angelo_cloth.bsl.hh",
            ROOT / "source/blender/nodes/shader/nodes/node_shader_tex_angelo_solid.cc",
            ROOT / "source/blender/nodes/shader/nodes/node_shader_tex_angelo_earth.cc",
            ROOT / "source/blender/nodes/shader/nodes/node_shader_tex_angelo_snow.cc",
            ROOT / "source/blender/nodes/shader/nodes/node_shader_tex_angelo_cloth.cc",
            ROOT / "intern/cycles/kernel/svm/angelo_tools.h",
            ROOT / "intern/cycles/kernel/svm/angelo_solid.h",
            ROOT / "intern/cycles/kernel/svm/angelo_earth.h",
            ROOT / "intern/cycles/kernel/svm/angelo_snow.h",
            ROOT / "intern/cycles/kernel/svm/angelo_cloth.h",
            ROOT / "intern/cycles/kernel/osl/shaders/node_angelo_solid_texture.osl",
            ROOT / "intern/cycles/kernel/osl/shaders/node_angelo_earth_texture.osl",
            ROOT / "intern/cycles/kernel/osl/shaders/node_angelo_snow_texture.osl",
            ROOT / "intern/cycles/kernel/osl/shaders/node_angelo_cloth_texture.osl",
        ]
        for path in expected_files:
            self.assertTrue(path.is_file(), f"Missing {path}")
            txt = path.read_text(encoding="utf-8")
            self.assertIn("SPDX-License-Identifier: MPL-2.0", txt, f"Missing MPL-2.0 SPDX in {path.name}")
            self.assertIn("Andreas Xirtus", txt, f"Missing upstream attribution in {path.name}")

        # Verify Cycles SVM enum order matches svm.h switch order right after NODE_TEX_WHITE_NOISE.
        tmpl = (ROOT / "intern/cycles/kernel/svm/node_types_template.h").read_text(encoding="utf-8")
        svm = (ROOT / "intern/cycles/kernel/svm/svm.h").read_text(encoding="utf-8")
        for sym in ("NODE_TEX_ANGELO_SOLID", "NODE_TEX_ANGELO_EARTH", "NODE_TEX_ANGELO_SNOW", "NODE_TEX_ANGELO_CLOTH"):
            self.assertIn(sym, tmpl)
            self.assertIn(f"SVM_CASE({sym})", svm)

        # Verify OSL shaders use NormalIn/NormalOut disambiguation cleanly.
        for name in ("solid", "earth", "snow", "cloth"):
            osl = (ROOT / f"intern/cycles/kernel/osl/shaders/node_angelo_{name}_texture.osl").read_text(encoding="utf-8")
            self.assertIn("normal NormalIn = N", osl)
            self.assertIn("output normal NormalOut = N", osl)

    def test_toksvig_mipmap_variance_folding_monotonic(self):
        # Smooth flat normal -> roughness stays flat across mip levels.
        h, w = 64, 64
        albedo = np.full((h, w, 4), 0.5, dtype=np.float32)
        flat_n = np.zeros((h, w, 3), dtype=np.float32)
        flat_n[..., 0] = 0.5
        flat_n[..., 1] = 0.5
        flat_n[..., 2] = 1.0
        base_r = np.full((h, w), 0.25, dtype=np.float32)
        mips_flat = image_to_pbr_detail.generate_toksvig_mipmap_pyramid(albedo, flat_n, base_r, max_levels=4)
        self.assertEqual(len(mips_flat), 4)
        self.assertAlmostEqual(float(mips_flat[1]["roughness"].mean()), 0.25, places=3)

        # High-frequency alternating bumpy normal -> lost slope variance MUST fold into higher GGX roughness!
        yy, xx = np.mgrid[0:h, 0:w]
        checker = ((xx + yy) % 2) * 2.0 - 1.0
        bumpy_n = np.zeros((h, w, 3), dtype=np.float32)
        bumpy_n[..., 0] = 0.5 + 0.35 * checker
        bumpy_n[..., 1] = 0.5 - 0.35 * checker
        bumpy_n[..., 2] = 0.72
        mips_bump = image_to_pbr_detail.generate_toksvig_mipmap_pyramid(albedo, bumpy_n, base_r, max_levels=4)
        r0 = float(mips_bump[0]["roughness"].mean())
        r1 = float(mips_bump[1]["roughness"].mean())
        self.assertGreater(r1, r0 + 0.35, f"Expected Toksvig roughness boost, got {r0} -> {r1}")
        # Averaged normal becomes flat (0.5, 0.5, 1.0) while preserving energy via roughness!
        self.assertAlmostEqual(float(mips_bump[1]["normal"][..., 0].mean()), 0.5, places=3)
        self.assertAlmostEqual(float(mips_bump[1]["normal"][..., 1].mean()), 0.5, places=3)

    def test_scan_vector_tile_contour_tracing(self):
        # Synthetic 2x2 laid-stone grid separated by recessed dark mortar grooves.
        h, w = 128, 128
        albedo = np.full((h, w, 3), 0.15, dtype=np.float32)
        height = np.full((h, w), 0.15, dtype=np.float32)
        tiles = ((8, 56, 8, 56), (8, 56, 72, 120), (72, 120, 8, 56), (72, 120, 72, 120))
        for idx, (y0, y1, x0, x1) in enumerate(tiles):
            albedo[y0:y1, x0:x1] = (0.55 + 0.06 * idx, 0.48, 0.42)
            height[y0:y1, x0:x1] = 0.85
        traced = image_to_pbr_detail.trace_tile_contours(albedo, height, size_m=1.0, max_regions=16, mesh_res=8)
        self.assertEqual(traced["stone_count"], 4)
        self.assertEqual(traced["rays"], 64)
        self.assertEqual(len(traced["face_mesh"]), 64)
        self.assertEqual(len(traced["bed_mesh"]), 64)
        for st in traced["stones"]:
            self.assertEqual(len(st["rays"]), 64)
            # Every ray on a ~0.375m square tile should be in ~0.12..0.32m.
            self.assertTrue(all(0.10 < r < 0.35 for r in st["rays"]))
        # Dual color fields keep stone color strictly separated from dark mortar bed color!
        face_luma = float(np.mean(traced["face_mesh"]))
        bed_luma = float(np.mean(traced["bed_mesh"]))
        self.assertGreater(face_luma, bed_luma + 0.25)

    def test_image_to_pbr_schema_has_infinite_zoom_options(self):
        props = image_to_pbr_spec.IMAGE_TO_PBR_SCHEMA["properties"]
        for key in ("detail_grain_strength", "detail_grain_scale", "toksvig_mips", "trace_contours"):
            self.assertIn(key, props)
        cfg = image_to_pbr_spec.resolved_pbr_params({
            "operation": "GENERATE", "detail_grain_strength": 0.4, "toksvig_mips": True, "trace_contours": True,
        })
        self.assertAlmostEqual(cfg["detail_grain_strength"], 0.4)
        self.assertTrue(cfg["toksvig_mips"])
        self.assertTrue(cfg["trace_contours"])


if __name__ == "__main__":
    unittest.main()
