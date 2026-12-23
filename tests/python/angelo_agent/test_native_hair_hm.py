# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host test suite for Angelo v3.3.0 Anime Hair HM & Live Ring Studio + upgraded Hair Texture v1.

Verifies NO_NUMPY_OK imports, schema/catalog validation, blend modes, HSV adjustment layers,
image layer sampling, jagged strokes, HM shadow channel isolation, proxy-free custom hair normals,
selective strand normal fixes, multi-channel HM maps, Live Ring shapes & layer compositing,
and Unity lilToon companion output.
"""

import suite_isolation  # noqa: F401

import subprocess
import sys
import time
import unittest
from pathlib import Path

import numpy as np

ADDON_PARENT = Path(__file__).resolve().parents[3] / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    hair_hm_math as hmath,
    hair_hm_spec as hspec,
    hair_strand_math as smath,
    hair_strip_uv_math as uvmath,
    hair_texture_math as tmath,
    hair_texture_spec as tspec,
    vrchat_companion as vrc,
)
from angelo_agent.action_catalog import affected_references, validate_operation  # noqa: E402
from test_native_hair_v330 import _build_full_hairstyle_fixture  # noqa: E402


class TestHairHMHostSuite(unittest.TestCase):
    def test_no_numpy_and_no_blender_in_pure_hm_modules(self):
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "from angelo_agent import hair_hm_spec, hair_hm_math, hair_v330_spec, hair_card, hair_card_sections, vrchat_companion\n"
            "assert 'hair_hm_studio' in hair_v330_spec.HAIR_V330_SCHEMAS\n"
            "assert 'hair_hm_generate_all' in hair_card.HairCard.scene_actions\n"
            "print('HM_NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"NO_NUMPY_OK failed:\n{proc.stderr}")
        self.assertIn("HM_NO_NUMPY_OK", proc.stdout)

    def test_hair_hm_studio_schema_and_references(self):
        op = validate_operation({
            "kind": "hair_hm_studio",
            "target": "doc:object:hair",
            "parameters": {
                "operation": "GENERATE_ALL",
                "head_object": "doc:object:head",
                "light_target": "$sun",
                "normal_mode": "HYBRID_ANIME",
                "shader_mode": "EEVEE_HM_CEL",
                "ring_preset": "DEFAULT",
                "base_color": [0.3, 0.2, 0.7, 1.0],
            },
        })
        self.assertEqual(op["parameters"]["operation"], "GENERATE_ALL")
        refs = affected_references(op)
        self.assertIn("doc:object:head", refs)
        self.assertIn("$sun", refs)

        # Reject bad enums and out-of-range values
        for bad in (
            {"operation": "BOGUS"},
            {"operation": "GENERATE_ALL", "normal_mode": "INVALID"},
            {"operation": "UPDATE_RING", "sections": 99},
            {"operation": "GENERATE_ALL", "base_color": [0.3, 0.2, 0.7]},  # must be RGBA!
        ):
            with self.assertRaises(ValueError):
                validate_operation({"kind": "hair_hm_studio", "target": "doc:object:hair", "parameters": bad})

    def test_upgraded_hair_texture_blend_hsv_image_jagged_and_hm_channel(self):
        stack = {"layers": [], "resolution": 128, "output_mode": "EMISSION_OVERLAY"}
        atlas = tmath.Atlas(128, 2)

        # 1. Base Fill + Multiply Blend + HSV Adjustment Layer
        tspec.edit(stack, validate_operation({
            "kind": "stylized_hair_texture", "target": "$h",
            "parameters": {"operation": "ADD", "layer": "Base",
                           "settings": {"layer_type": "FILL", "color": [0.8, 0.4, 0.2, 1.0]}},
        })["parameters"], 2)
        base_px = atlas.render(stack["layers"])

        tspec.edit(stack, validate_operation({
            "kind": "stylized_hair_texture", "target": "$h",
            "parameters": {"operation": "ADD", "layer": "MulTint",
                           "settings": {"layer_type": "FILL", "blend_mode": "MULTIPLY",
                                        "color": [0.5, 0.5, 1.0, 1.0]}},
        })["parameters"], 2)
        mul_px = atlas.render(stack["layers"])
        # Multiply should halve R & G while keeping B unchanged
        self.assertAlmostEqual(float(mul_px[32, 32, 0]), 0.4, places=3)
        self.assertAlmostEqual(float(mul_px[32, 32, 2]), float(base_px[32, 32, 2]), places=3)

        tspec.edit(stack, validate_operation({
            "kind": "stylized_hair_texture", "target": "$h",
            "parameters": {"operation": "ADD", "layer": "ShiftHue",
                           "settings": {"layer_type": "ADJUSTMENT", "hue_shift": 0.33, "sat_scale": 1.2, "val_scale": 1.1}},
        })["parameters"], 2)
        adj_px = atlas.render(stack["layers"])
        self.assertFalse(np.allclose(adj_px[32, 32, :3], mul_px[32, 32, :3]))
        self.assertAlmostEqual(float(adj_px[32, 32, 3]), 1.0, places=4)

        # 2. Image Layer bilinear sampling
        checker = np.zeros((16, 16, 4), dtype=np.float32)
        checker[:, :8] = [0.2, 0.9, 0.3, 1.0]
        checker[:, 8:] = [0.9, 0.2, 0.8, 1.0]
        tspec.edit(stack, validate_operation({
            "kind": "stylized_hair_texture", "target": "$h",
            "parameters": {"operation": "ADD", "layer": "TexLayer",
                           "settings": {"layer_type": "IMAGE", "image_name": "SplitImg", "opacity": 1.0}},
        })["parameters"], 2)
        img_px = atlas.render(stack["layers"], images={"SplitImg": checker})
        self.assertGreater(float(img_px[32, 10, 1]), 0.7)
        self.assertGreater(float(img_px[32, 54, 0]), 0.7)

        # 3. HM Shadow Channel (isolated from COLOR) + Jagged serrated stroke + Flip Last + Same-channel Anchor check
        tspec.edit(stack, validate_operation({
            "kind": "stylized_hair_texture", "target": "$h",
            "parameters": {"operation": "ADD", "layer": "BangShadow",
                           "settings": {"layer_type": "MARKS", "channel": "HM"}},
        })["parameters"], 2)
        tspec.edit(stack, validate_operation({
            "kind": "stylized_hair_texture", "target": "$h",
            "parameters": {"operation": "STROKE", "layer": "BangShadow",
                           "stroke": {"strand": 0, "mode": "TIP", "points": [[0.1, 0.5], [0.9, 0.5]],
                                      "hm_role": "SHADOW", "jagged": 0.75, "tilt": 0.3, "softness": 0.0}},
        })["parameters"], 2)
        # COLOR output must be unaffected by HM layer!
        np.testing.assert_array_equal(atlas.render(stack["layers"], images={"SplitImg": checker}), img_px)
        hm_px = atlas.render_hm(stack["layers"])
        # Tip side of strand 0 should have shadow value (~0.12) and alpha 1; strand 1 stays untouched alpha 0
        self.assertGreater(float(hm_px[-6, 32, 3]), 0.95)
        self.assertLess(float(hm_px[-6, 32, 0]), 0.25)
        self.assertAlmostEqual(float(hm_px[-6, 96, 3]), 0.0, places=5)
        # Jagged stroke should create a non-flat boundary across U!
        boundary_rows = [int(np.argmax(hm_px[:, x, 3] > 0.5)) for x in range(6, 58)]
        self.assertGreater(max(boundary_rows) - min(boundary_rows), 2)

        # Cross-channel anchor must be refused
        with self.assertRaises(ValueError):
            tspec.edit(stack, validate_operation({
                "kind": "stylized_hair_texture", "target": "$h",
                "parameters": {"operation": "ADD", "layer": "BadClip",
                               "settings": {"layer_type": "MARKS", "channel": "COLOR", "anchor": "BangShadow"}},
            })["parameters"], 2)

        # SET_OUTPUT toggles output_mode cleanly
        tspec.edit(stack, validate_operation({
            "kind": "stylized_hair_texture", "target": "$h",
            "parameters": {"operation": "SET_OUTPUT", "output_mode": "ALBEDO_FEED"},
        })["parameters"], 2)
        self.assertEqual(stack["output_mode"], "ALBEDO_FEED")

    def test_proxy_free_hair_normals_and_per_strand_fix(self):
        verts, faces = _build_full_hairstyle_fixture()
        analysis = smath.analyze_hair_mesh(verts, faces, head_center=(0.0, 0.0, 0.0), head_radii=(0.10, 0.11, 0.12))
        total_loops = sum(len(f) for f in faces)

        results = {}
        for mode in hspec.NORMAL_MODES:
            res = hmath.compute_hair_normals(verts, faces, analysis, mode=mode)
            self.assertEqual(len(res["loop_normals"]), total_loops)
            self.assertLessEqual(res["metrics"]["unit_len_err_max"], 1e-5)
            self.assertEqual(res["metrics"]["strand_count"], len(analysis.strands))
            results[mode] = res["loop_normals"]

        # Modes should produce meaningfully distinct normal distributions
        diffs = sum(1 for a, b in zip(results["SPHERICAL_DOME"], results["STRAND_SMOOTH"])
                    if abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2]) > 0.05)
        self.assertGreater(diffs, 20)

        # Selective FLIP on strand 0 only flips strand 0 loops!
        s0 = analysis.strands[0]
        fixed = hmath.fix_strand_normals(
            verts, faces, results["HYBRID_ANIME"], analysis,
            target_strand_ids=[s0.strand_id], action="FLIP",
        )
        self.assertEqual(fixed["metrics"]["affected_faces"], len(s0.face_indices))
        # Verify face 0 normal flipped sign while a face on another strand stayed identical
        self.assertAlmostEqual(fixed["loop_normals"][0][0], -results["HYBRID_ANIME"][0][0], places=4)
        self.assertAlmostEqual(fixed["loop_normals"][0][1], -results["HYBRID_ANIME"][0][1], places=4)
        self.assertEqual(fixed["loop_normals"][-1], results["HYBRID_ANIME"][-1])

    def test_hm_map_generation_and_painted_overlay_compositing(self):
        verts, faces = _build_full_hairstyle_fixture()
        analysis = smath.analyze_hair_mesh(verts, faces, head_center=(0.0, 0.0, 0.0), head_radii=(0.10, 0.11, 0.12))
        uv_res = uvmath.compute_strip_uvs(verts, faces, analysis, mode="STRIP")

        base = hmath.generate_hm_map(
            256, 256, verts, faces, uv_res["face_uvs"], analysis,
            strand_boxes=uv_res["strand_boxes"],
        )
        self.assertEqual(base["metrics"]["nan_count"], 0)
        self.assertGreater(base["metrics"]["r_max"] - base["metrics"]["r_min"], 0.10)
        self.assertTrue((base["hm_rgba"] >= 0.0).all() and (base["hm_rgba"] <= 1.0).all())

        # Painted HM overlay pushing upper half to shadow (0.08) and lower half untouched (alpha=0)
        ov = np.zeros((128, 128, 4), dtype=np.float32)
        ov[:64, :, 0:3] = 0.08
        ov[:64, :, 3] = 1.0
        with_ov = hmath.generate_hm_map(
            256, 256, verts, faces, uv_res["face_uvs"], analysis,
            strand_boxes=uv_res["strand_boxes"], hm_overlay_rgba=ov,
        )
        self.assertLess(float(with_ov["hm_rgba"][:100, :, 0].mean()), 0.12)
        np.testing.assert_allclose(with_ov["hm_rgba"][150:, :, 0], base["hm_rgba"][150:, :, 0], atol=1e-4)

    def test_live_ring_shapes_layer_compositing_and_speed(self):
        t0 = time.perf_counter()
        masks = {}
        for shape in hspec.RING_SHAPES:
            cfg = hspec.default_ring_layer("DEFAULT")
            cfg["shape"] = shape
            m = hmath.evaluate_ring_layer(256, 256, cfg)
            self.assertFalse(np.isnan(m).any())
            self.assertGreater(float(m.max()), 0.3, f"{shape} ring produced empty mask")
            masks[shape] = m
        # Different shapes must produce visibly distinct masks
        self.assertGreater(float(np.abs(masks["ZIGZAG"] - masks["CRYSTAL"]).mean()), 0.01)
        self.assertGreater(float(np.abs(masks["ZIGZAG"] - masks["SOFT_ARC"]).mean()), 0.01)

        # Composite 2 Ring Layers and test visibility toggle
        l1 = hspec.default_ring_layer("DEFAULT")
        l2 = hspec.default_ring_layer("STRONGER")
        both = hmath.composite_ring_layers(512, 512, [l1, l2])
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(both["metrics"]["visible_layers"], 2)
        self.assertEqual(both["metrics"]["nan_count"], 0)
        self.assertGreater(both["metrics"]["coverage_pct"], 2.0)
        self.assertLess(elapsed_ms, 1500.0, f"Live ring evaluation too slow: {elapsed_ms:.1f} ms")

        l2["visible"] = False
        only_l1 = hmath.composite_ring_layers(512, 512, [l1, l2])
        self.assertEqual(only_l1["metrics"]["visible_layers"], 1)
        self.assertGreater(float(both["ring_mask"].sum()), float(only_l1["ring_mask"].sum()))

    def test_unity_companion_includes_liltoon_hm_support(self):
        cs = vrc.generate_unity_companion_cs()
        for token in ("LilToonHints", "_ShadowBorder", "_ShadowBlur", "_ShadowColor"):
            self.assertIn(token, cs)


if __name__ == "__main__":
    unittest.main()
