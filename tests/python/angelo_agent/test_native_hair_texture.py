# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent checks for strand isolation, editable layer semantics and the typed entry point."""

import suite_isolation  # noqa: F401

from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import hair_texture_math as paint, hair_texture_spec as spec  # noqa: E402
from angelo_agent.action_catalog import resource_dependencies, validate_operation  # noqa: E402
from angelo_agent.derived_geometry import GEOMETRY_KEEPS  # noqa: E402

KIND = "stylized_hair_texture"
RED, BLUE = [1, 0, 0, 1], [0, 0, 1, 1]


def action(op, **params):
    return validate_operation({"kind": KIND, "target": "$wall", "parameters": {"operation": op, **params}})


class HairTextureTests(unittest.TestCase):
    def setUp(self):
        self.stack = {"layers": [], "resolution": 256}
        self.atlas = paint.Atlas(256, 2)

    def apply(self, op, **params):
        return spec.edit(self.stack, action(op, **params)["parameters"], 2)

    def stroke(self, points, layer="Marks", **kwargs):
        self.apply("STROKE", layer=layer, stroke={"points": points, "softness": 0, **kwargs})

    def pixels(self):
        return self.atlas.render(self.stack["layers"])

    def test_action_and_bounds(self):
        self.assertIn(KIND, GEOMETRY_KEEPS)
        dep = resource_dependencies(action("ADD", settings={"layer_type": "GRADIENT"}))
        self.assertEqual(set(dep["mutates"]), {"object", "mesh", "materials", "images"})
        for params in ({"stroke": {"points": [[0.1, 0.2]]}},
                       {"stroke": {"points": [[0, 0], [1.3, 0.8]]}},
                       {"stroke": {"points": [[0, 0], [1, 0]], "strand": 256}},
                       {"stroke": {"points": [[0, 0], [1, 0]], "radius": float("nan")}},
                       {"stroke": {"points": [[0, 0], [1, 0]], "mode": "LOOP"}},
                       {"stroke": {"points": [[0, 0]] * (spec.MAX_POINTS + 1)}}, {}):
            with self.assertRaises(ValueError):
                action("STROKE", **params)
        with self.assertRaises(ValueError):
            action("ADD", settings={"layer_type": "GRADIENT", "start": 0.8, "end": 0.5})

    def test_shared_edge_reversed_winding_uv_seams_and_coincident_islands(self):
        faces = [range(i, i + 4) for i in (0, 4, 8)]
        vertices = [0, 1, 2, 3, 3, 2, 4, 5, 6, 7, 8, 9]
        uv = [(0, 1), (3, 1), (3, 2), (0, 2), (0, 2), (3, 2), (3, 4), (0, 4)] * 2
        ids, local, count = paint.split_strands(faces, vertices, uv[:12], set())
        self.assertEqual(count, 2)
        np.testing.assert_array_equal(ids, [0] * 8 + [1] * 4)
        self.assertAlmostEqual(local[3, 1], 1 / 3)
        self.assertEqual(local[11, 1], 1)
        coords = self.atlas.coordinates(ids, local)
        self.assertGreater(coords[8, 0], coords[1, 0])
        self.assertEqual(paint.split_strands(faces, vertices, uv[:12], {(2, 3)})[2], 3)
        uv[4] = (0.1, 2)
        self.assertEqual(paint.split_strands(faces, vertices, uv[:12], set())[2], 3)

    def test_partial_backwards_zigzag_extends_to_sides_and_flips(self):
        self.stroke([[0.8, 0.2], [0.5, 0.75], [0.1, 0.25]], color=RED)
        result = self.pixels()
        np.testing.assert_array_equal(result[128, [0, 64, 125, 161], 3], [1, 0, 1, 0])
        self.assertTrue(np.all(result[-1, :128, 0] == 1))
        self.assertFalse(result[:, 128:].any())
        self.apply("FLIP_LAST")
        np.testing.assert_array_equal(self.pixels()[:, :128, 3], 1 - result[:, :128, 3])
        self.apply("UNDO_LAST")
        self.assertFalse(self.pixels().any())

    def test_cached_stroke_flip_and_undo_match_full_rebuild(self):
        self.apply("ADD", layer="Root", settings={"layer_type": "GRADIENT", "variation": 0.3})
        self.stroke([[0.2, 0.6], [0.8, 0.2]], color=RED)
        self.apply("ADD", layer="Shine", settings={"anchor": "Marks"})
        self.stroke([[0.5, 0.2], [0.5, 0.9]], "Shine", color=BLUE, strand=1, mode="LINE")
        result = self.pixels()
        for op in ("STROKE", "FLIP_LAST", "UNDO_LAST"):
            extra = {"stroke": {"points": [[0.1, 0.5], [0.75, 0.6]], "strand": 1}} if op == "STROKE" else {}
            strand = self.apply(op, **extra)
            self.assertEqual(strand, 1)
            result = self.atlas.render(self.stack["layers"], previous=result, strand=strand)
            np.testing.assert_array_equal(result, self.pixels())
        self.assertIsNone(self.apply("FLIP_LAST", resolution=512))

    def test_collapsed_caps_do_not_consume_strand_limit(self):
        faces = [range(i, i + 3) for i in range(0, 3 * (spec.MAX_STRANDS + 1), 3)]
        uv = [(0, 0), (1, 0), (0.5, 1)] + [(0, 1)] * (3 * spec.MAX_STRANDS)
        ids, _, count = paint.split_strands(faces, range(len(uv)), uv, set())
        self.assertEqual(count, 1)
        self.assertTrue(np.all(ids[3:] == -1))

    def test_anchor_is_live_and_clips_brush_after_edits(self):
        self.stroke([[0.1, 0.5], [0.9, 0.5]], color=RED)
        self.apply("ADD", layer="Paint", settings={"anchor": "Marks"})
        self.stroke([[0.5, 0.2], [0.5, 0.9]], "Paint", color=BLUE, radius=0.1, mode="LINE")
        result = self.pixels()
        np.testing.assert_array_equal(result[175, 64], BLUE)
        self.assertFalse(result[90, 64].any())
        self.apply("FLIP_LAST")
        np.testing.assert_array_equal(self.pixels()[90, 64], BLUE)
        self.apply("UPDATE", settings={"visible": False})
        self.assertFalse(self.pixels().any())
        with self.assertRaises(ValueError):
            self.apply("MOVE", to_index=1)

    def test_black_mask_loop_reveal_and_hide_on_gradient(self):
        self.apply("ADD", layer="Ramp", settings={"layer_type": "GRADIENT", "color": RED, "end_color": BLUE,
                                                  "mask": "BLACK", "axis": "ACROSS", "opacity": 0.5})
        self.stroke([[0.1, 0.3], [0.9, 0.3], [0.9, 0.7], [0.1, 0.7]], "Ramp", target="REVEAL", mode="LOOP")
        self.stroke([[0.5, 0.5]], "Ramp", target="HIDE", mode="LINE", radius=0.1)
        result = self.pixels()
        self.assertFalse(result[128, 64].any())
        self.assertFalse(result[:60].any())
        self.assertGreater(result[128, 100, 2], result[128, 100, 0])
        self.assertAlmostEqual(result[128, 100, 3], 0.5)
        self.apply("UPDATE", layer="Ramp", settings={"axis": "STRAND", "mask": "WHITE"})
        np.testing.assert_allclose(self.pixels()[0, 45], [1, 0, 0, 0.5])
        np.testing.assert_allclose(self.pixels()[-1, 45], [0, 0, 1, 0.5])

    def test_seeded_variation_and_no_erase_bleed(self):
        self.apply("ADD", layer="Base", settings={"layer_type": "FILL", "variation": 0.7, "seed": 79})
        base = self.pixels()
        self.assertFalse(np.allclose(base[0, 0], base[0, 130]))
        self.stroke([[0, 0.5], [1, 0.5]])
        self.stroke([[0, 0.5], [1, 0.5]], target="ERASE")
        np.testing.assert_array_equal(self.pixels(), base)

    def test_height_gradient_uses_one_range_across_two_locks(self):
        self.apply("ADD", layer="Tone", settings={"layer_type": "GRADIENT", "axis": "HEIGHT",
                                                 "color": RED, "end_color": BLUE})
        ids = np.repeat([0, 1], 4)
        local = np.array([(0, 0), (1, 0), (1, 1), (0, 1)] * 2, dtype=np.float32)
        tris = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]])
        z = np.array([1, 1, 0, 0, 0, 0, -1, -1], dtype=np.float32)
        heights = self.atlas.height_map(ids, local, tris, z)
        pixels = self.atlas.render(self.stack["layers"], heights=heights)
        np.testing.assert_allclose(pixels[2, 56], RED, atol=1e-5)
        np.testing.assert_allclose(pixels[-3, 56], pixels[2, 158], atol=1e-5)
        np.testing.assert_allclose(pixels[-3, 158], BLUE, atol=1e-5)
        with self.assertRaises(ValueError):
            self.atlas.height_map(ids, local, tris, z * 0)

    def test_bounds_pathological_brush_replay_before_allocating(self):
        self.stroke([[0, 0], [1, 1]] * 100, mode="LINE")
        with self.assertRaisesRegex(ValueError, "shorter"):
            paint.Atlas(2048, 1).render(self.stack["layers"])


if __name__ == "__main__":
    unittest.main()
