# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pixel Art's arithmetic and the agent's declaration (pixel_art_math, pixel_art_ops; doc/angelo/pixel_art.rst),
without Blender.

Covered: palettes (every distinct colour when few, at most the count otherwise, the same on every run, colours the
texture really has, a small accent kept beside large areas, memory bounded), nearest colours in OKLab, hex palettes
and their refusals, texture sizes from area and density, the island snap and corner snap, density spread ignoring
slivers, UV to texel for single and tiled images, brush footprints, lines, Pixel Perfect corners, the checks the
agent reads, the .gpl file, and the ``pixel_art`` declaration registering through the shared contract. Inputs vary
in size, colour and shape on purpose so no rule fits one case.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib.util
import math
import random
import sys
import tracemalloc
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import pixel_art_math as pam, pixel_art_ops  # noqa: E402


def _image(seed, regions, size=64):
    """A texture of a few flat regions plus noise: what a bake of a stylized model gives."""
    rng = np.random.default_rng(seed)
    base = rng.random((regions, 3))
    owner = rng.integers(0, regions, (size, size))
    return np.clip(base[owner].reshape(-1, 3) + rng.normal(0, 0.02, (size * size, 3)), 0, 1)


class Palettes(unittest.TestCase):
    def test_few_colours_are_kept_exactly(self):
        colours = np.array([[1, 0, 0], [0, 1, 0], [0, 0, 1]] * 50, dtype=float)
        result = pam.palette(colours, 8)
        self.assertEqual(sorted(map(tuple, result)), sorted({(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)}))

    def test_count_bound_and_determinism_across_inputs(self):
        for seed, regions, count in ((1, 12, 8), (2, 40, 32), (3, 300, 64), (4, 7, 2)):
            colours = _image(seed, regions)
            first, second = pam.palette(colours, count), pam.palette(colours.copy(), count)
            self.assertLessEqual(len(first), count)
            np.testing.assert_array_equal(first, second)
            keys = {tuple(c) for c in pam.to_bytes(colours)}
            self.assertTrue(all(tuple(c) in keys for c in first), "palette colours come from the texture")

    def test_a_small_accent_keeps_its_own_colour(self):
        for seed, accent in ((5, (1.0, 0.85, 0.0)), (6, (0.9, 0.0, 0.6)), (7, (0.0, 0.9, 0.9))):
            rng = np.random.default_rng(seed)
            body = np.clip(rng.normal(0.35, 0.08, (20000, 3)) * (1.0, 0.8, 0.6), 0, 1)
            colours = np.vstack([body, np.tile(accent, (40, 1))])   # 0.2% of the texels.
            result = pam.palette(colours, 8)
            self.assertLess(np.abs(result - accent).max(axis=1).min(), 0.02)

    def test_memory_stays_bounded(self):
        colours = np.random.default_rng(8).random((200000, 3))
        tracemalloc.start()
        pam.palette(colours, 256)
        _current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.assertLess(peak, 400 * 2 ** 20)

    def test_refused_counts(self):
        for count in (0, 1, 257):
            with self.assertRaises(ValueError):
                pam.palette(np.zeros((4, 3)), count)
        with self.assertRaises(ValueError):
            pam.palette(np.zeros((0, 3)), 4)


class Colours(unittest.TestCase):
    def test_nearest_is_the_perceptual_one(self):
        palette = np.array([[0.0, 0.0, 0.0], [1.0, 1.0, 1.0], [0.5, 0.0, 0.0]])
        self.assertEqual(list(pam.nearest([[0.05, 0.05, 0.05], [0.95, 0.9, 0.92], [0.6, 0.1, 0.1]], palette)),
                         [0, 1, 2])
        rng = np.random.default_rng(9)
        colours, palette = rng.random((5000, 3)), rng.random((17, 3))
        lab, plab = pam.oklab(colours), pam.oklab(palette)
        brute = ((lab[:, None] - plab[None]) ** 2).sum(axis=2).argmin(axis=1)
        np.testing.assert_array_equal(pam.nearest(colours, palette), brute)

    def test_quantize_uses_only_the_palette(self):
        palette = pam.to_bytes(np.random.default_rng(10).random((6, 3)))
        out = pam.quantize(np.random.default_rng(11).random((999, 3)), palette)
        self.assertTrue(all(tuple(c) in {tuple(p) for p in palette} for c in out))

    def test_hex(self):
        self.assertEqual(pam.parse_hex("#ff0000, 00FF00;#0000ff"), [(1.0, 0, 0), (0, 1.0, 0), (0, 0, 1.0)])
        self.assertEqual(pam.parse_hex(""), [])
        for bad in ("#ff00", "#gg0000", "ff00000", "red"):
            with self.assertRaises(ValueError):
                pam.parse_hex(bad)
        with self.assertRaises(ValueError):
            pam.parse_hex(" ".join(["#000000"] * 257))
        self.assertEqual(pam.to_hex((0.1, 0.5, 1.0)), "#1a80ff")

    def test_srgb_round_trip(self):
        values = np.linspace(0, 1, 101)
        np.testing.assert_allclose(pam.linear_to_srgb(pam.srgb_to_linear(values)), values, atol=1e-9)

    def test_palette_rec709_midtones(self):
        rgb = np.array([[128, 64, 192], [245, 1, 118]]) / 255
        linear = pam.palette_to_linear(rgb)
        self.assertAlmostEqual(linear[0, 0], 0.2158605001)
        np.testing.assert_array_equal(pam.palette_from_linear(linear), rgb)


class Texture(unittest.TestCase):
    def test_side_holds_the_area_at_the_fill(self):
        for area, density in ((6.0, 32.0), (0.01, 16.0), (40.0, 64.0), (2.5, 10.0)):
            side = pam.texture_side(area, density)
            self.assertEqual(side & (side - 1), 0)
            self.assertGreaterEqual(side * side * pam.FILL, area * density * density - 1e-6)
            self.assertTrue(side == pam.MIN_TEXTURE or (side / 2) ** 2 * pam.FILL < area * density * density)
        with self.assertRaises(ValueError):
            pam.texture_side(1e6, 512.0)
        with self.assertRaises(ValueError):
            pam.texture_side(0.0, 32.0)

    def test_texture_search_refuses_non_finite_and_overflowing_sizes(self):
        for args in ((float("inf"), 8), (float("nan"), 8), (1, float("inf")), (1, float("nan")),
                     (1e308, 4096), (2, 16, float("nan")), (2, 16, 0.0)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                pam.texture_side(*args)

    def test_snaps(self):
        rng = random.Random(12)
        for _ in range(50):
            side = rng.choice((16, 64, 256, 1024))
            u, v = rng.random(), rng.random()
            du, dv = pam.snap_offset(u, v, side, side)
            self.assertLessEqual(max(abs(du), abs(dv)) * side, 0.5 + 1e-9)
            self.assertAlmostEqual((u + du) * side, round((u + du) * side), places=6)
        corners = pam.snap_corners([[0.26, 0.74], [0.1, 0.9]], 4, 4)
        np.testing.assert_allclose(corners, [[0.25, 0.75], [0.0, 1.0]])

    def test_dilate_spreads_only_existing_colours(self):
        rng = np.random.default_rng(15)
        for size, islands in ((16, 3), (40, 9), (64, 20)):
            mask = np.zeros((size, size), dtype=bool)
            rgb = np.zeros((size, size, 3))
            colours = pam.to_bytes(rng.random((islands, 3)))
            for k in range(islands):
                y, x = rng.integers(0, size - 4, 2)
                mask[y:y + 3, x:x + 3] = True
                rgb[y:y + 3, x:x + 3] = colours[k]
            grown, grown_mask = pam.dilate(rgb, mask, 2)
            self.assertTrue((grown[mask] == rgb[mask]).all(), "set texels never change")
            palette = {tuple(c) for c in colours}
            self.assertTrue(all(tuple(c) in palette for c in grown[grown_mask]))
            near = np.zeros_like(mask)   # Every texel within two rings (Chebyshev) of a set one is set.
            for y, x in np.argwhere(mask):
                near[max(0, y - 2):y + 3, max(0, x - 2):x + 3] = True
            self.assertTrue((grown_mask == near).all())
            writable = rgb.astype(np.float32)
            filled, in_place = pam.dilate(writable, mask, 2, in_place=True)
            self.assertIs(filled, writable)
            np.testing.assert_array_equal(filled, grown.astype(np.float32))
            np.testing.assert_array_equal(in_place, near)

    def test_density_spread_ignores_slivers(self):
        uv = [0.01] * 100 + [1e-9]          # 100 faces at one density and a sliver far off it.
        world = [1.0] * 100 + [1e-4]
        spread = pam.density_spread(uv, world, 320)
        self.assertAlmostEqual(spread["low"], 32.0)
        self.assertAlmostEqual(spread["high"], 32.0)
        self.assertEqual(pam.density_spread([0.0], [0.0], 64), {"low": 0.0, "high": 0.0, "mean": 0.0})


class Preview(unittest.TestCase):
    def test_the_preview_shows_the_texels_the_islands_use(self):
        """2.2.0 UI/UX audit PX-10: islands packed in the lower half were drawn small under an empty band."""
        alpha = np.zeros((128, 128), dtype=np.float32)
        alpha[0:60, 3:125] = 1.0
        alpha[70, 64] = 0.5   # A lone texel still counts.
        self.assertEqual(pam.used_bounds(alpha), (0, 71, 3, 125))
        self.assertEqual(pam.used_bounds(np.zeros((16, 32))), (0, 16, 0, 32))   # Nothing used: the whole texture.
        full = np.ones((8, 8))
        self.assertEqual(pam.used_bounds(full), (0, 8, 0, 8))


class Pencil(unittest.TestCase):
    def test_tile_coordinates_follow_the_canvas(self):
        for uv in ((0.0, 0.0), (0.5, 0.25), (math.nextafter(1.0, 0.0), 0.97)):
            self.assertEqual(pam.tile_at(uv, tiled=False, repeat=False), (0, (0, 0), uv))
        for uv in ((1.0, 0.5), (0.25, 1.0), (-0.01, 0.9), (0.25, -1.0), (5.0, -3.0)):
            self.assertIsNone(pam.tile_at(uv, tiled=False, repeat=False))
        self.assertEqual(pam.tile_at((1.25, -0.25), tiled=False, repeat=True), (0, (1, -1), (0.25, 0.75)))
        self.assertEqual(pam.tile_at((2.5, 1.5), tiled=True, repeat=False), (1013, (2, 1), (0.5, 0.5)))
        for uv in ((-0.5, 0.5), (10, 0.5), (0.5, -0.5), (float("nan"), 0), (0, float("inf"))):
            self.assertIsNone(pam.tile_at(uv, tiled=True, repeat=True))

    def test_islands_use_both_endpoints_of_a_shared_mesh_edge(self):
        # Two quads share edge 1 with opposite winding. A disconnected triangle overlaps their UVs.
        vertices = [0, 1, 4, 3, 1, 2, 5, 4, 6, 7, 8]
        edges = [0, 1, 2, 3, 4, 5, 6, 1, 7, 8, 9]
        starts = [0, 4, 8]
        uvs = [(0, 0), (1, 0), (1, 1), (0, 1), (1, 0), (2, 0), (2, 1), (1, 1), (0, 0), (1, 0), (1, 1)]
        labels = pam.edge_islands(vertices, edges, starts, uvs)
        self.assertEqual(labels[0], labels[1])
        self.assertNotEqual(labels[0], labels[2])
        uvs[7] = (1.125, 1)   # The lower UV endpoint still touches, but the edge is split.
        self.assertEqual(len(set(pam.edge_islands(vertices, edges, starts, uvs))), 3)

    def test_non_manifold_edge_joins_every_face_in_each_matching_uv_group(self):
        vertices = np.array([0, 1, 2, 1, 0, 3, 0, 1, 4, 1, 0, 5, 0, 1, 6, 7], dtype=np.int32)
        edges = np.array([0, 1, 2, 0, 3, 4, 0, 5, 6, 0, 7, 8, 0, 9, 10, 11], dtype=np.int32)
        starts = np.array([0, 3, 6, 9, 12], dtype=np.int32)
        uvs = [(0, 0), (1, 0), (1, 2), (1, 0), (0, 0), (1, -2), (0, 0), (1, 1), (2, 1),
               (1, 1), (0, 0), (-1, 1), (0, 0), (1, 0), (2, 2), (-1, 2)]
        labels = pam.edge_islands(vertices, edges, starts, np.array(uvs))
        self.assertEqual(labels[0], labels[1])
        self.assertEqual(labels[0], labels[4])
        self.assertEqual(labels[2], labels[3])
        self.assertNotEqual(labels[0], labels[2])
        self.assertEqual(pam.edge_islands([], [], [], []).size, 0)

    def test_footprints(self):
        for size in range(1, 9):
            for cx, cy in ((3.5, 3.5), (10.2, 7.9), (0.6, 100.4)):
                block = pam.footprint(cx, cy, size)
                self.assertEqual(len(set(block)), size * size)
                xs, ys = [p[0] for p in block], [p[1] for p in block]
                centre = ((min(xs) + max(xs) + 1) / 2, (min(ys) + max(ys) + 1) / 2)
                self.assertLessEqual(max(abs(centre[0] - cx), abs(centre[1] - cy)), 0.5 + 1e-9)
                tip = pam.footprint(cx, cy, size, round_tip=True)
                self.assertTrue(set(tip) <= set(block))
                if size >= 3:
                    self.assertLess(len(tip), size * size)
        self.assertEqual(pam.footprint(5.7, 2.1, 1), [(5, 2)])
        for size in range(1, 9):
            for round_tip in (False, True):
                coords = (0.1, 6.9, size, round_tip)
                self.assertEqual(pam.footprint(*coords, bounds=(11, 7)),
                                 [(x, y) for x, y in pam.footprint(*coords) if 0 <= x < 11 and 0 <= y < 7])

    def test_outline_is_the_border_of_the_texels(self):
        for size in range(1, 7):
            block = pam.footprint(10.5, 3.5, size)
            edges = pam.outline(block)
            self.assertEqual(len(edges), 4 * size)   # A square block: its perimeter in texel sides.
            corners = {p for edge in edges for p in edge}
            xs, ys = [p[0] for p in corners], [p[1] for p in corners]
            self.assertEqual((max(xs) - min(xs), max(ys) - min(ys)), (size, size))
        plus = pam.footprint(5.5, 5.5, 3, round_tip=True)
        self.assertEqual(len(plus), 5)
        self.assertEqual(len(pam.outline(plus)), 12)
        degree = {}
        for edge in pam.outline(pam.footprint(8.2, 8.9, 6, round_tip=True)):   # A closed border: two edges a corner.
            for point in edge:
                degree[point] = degree.get(point, 0) + 1
        self.assertTrue(all(count == 2 for count in degree.values()))

    def test_lines_are_connected_and_end_to_end(self):
        rng = random.Random(13)
        for _ in range(200):
            a = (rng.randint(-20, 20), rng.randint(-20, 20))
            b = (rng.randint(-20, 20), rng.randint(-20, 20))
            points = pam.line(a, b)
            self.assertEqual((points[0], points[-1]), (a, b))
            self.assertEqual(len(points), max(abs(b[0] - a[0]), abs(b[1] - a[1])) + 1)
            self.assertTrue(all(max(abs(p[0] - q[0]), abs(p[1] - q[1])) == 1 for p, q in zip(points, points[1:])))

    def test_pixel_perfect_drops_corners_only(self):
        perfect = pam.PixelPerfect()
        painted, restored = [], []
        for texel in ((0, 0), (1, 0), (1, 1), (2, 1), (2, 2), (2, 2), (3, 2)):
            more, back = perfect.add(texel)
            painted += more
            restored += back
        self.assertEqual(restored, [(1, 0), (2, 1)])
        self.assertEqual(perfect.path, [(0, 0), (1, 1), (2, 2), (3, 2)])
        straight = pam.PixelPerfect()
        self.assertEqual(sum(len(straight.add((x, 0))[1]) for x in range(10)), 0)
        rng = random.Random(14)   # Random walks that cross themselves: what is painted is exactly what is kept.
        for _ in range(100):
            walk, perfect, canvas = [(0, 0)], pam.PixelPerfect(), set()
            for _step in range(60):
                x, y = walk[-1]
                walk.append((x + rng.choice((-1, 0, 1)), y + rng.choice((-1, 0, 1))))
            for texel in walk:
                more, back = perfect.add(texel)
                canvas.difference_update(back)
                canvas.update(more)
            self.assertEqual(canvas, set(perfect.path))

    def test_a_new_pixel_perfect_segment_keeps_texels_from_the_earlier_one(self):
        history = pam.PixelPerfect()
        history.add((5, 5))
        history.add((6, 5))
        history.break_path()
        self.assertEqual(history.add((6, 6)), ([(6, 6)], []))
        history.break_path()
        history.add((5, 5))
        history.add((6, 5))
        self.assertEqual(history.add((6, 6)), ([(6, 6)], []))   # The other segment also painted (6, 5).


class PencilStroke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Load the real stroke planner with its Blender imports stubbed. No scene or writer is needed for joins.
        def rec709_color(rgb):
            return NS(from_scene_linear_to_srgb=lambda: pam.linear_to_srgb(rgb),
                      from_srgb_to_scene_linear=lambda: pam.srgb_to_linear(rgb))

        bindings = {
            "bpy": NS(app=NS(handlers=NS(persistent=lambda function: function))),
            "bpy_extras": NS(view3d_utils=None),
            "mathutils": NS(Vector=None, Color=rec709_color),
            "mathutils.bvhtree": NS(BVHTree=None),
            "mathutils.interpolate": NS(poly_3d_calc=None),
            "_bpy": NS(),
        }
        spec = importlib.util.spec_from_file_location("angelo_agent._pencil_host_test",
                                                     Path(pam.__file__).with_name("pixel_art_paint.py"))
        cls.pencil = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, bindings):
            spec.loader.exec_module(cls.pencil)

    def stroke(self, size=1, *, dimensions=(31, 19)):
        image = NS(size=dimensions, source="GENERATED")
        return self.pencil.Stroke(image, size, False, True, (0.5, 0.25, 0.75))

    def test_corner_tracking_breaks_on_an_off_mesh_hit_or_new_island(self):
        for break_kind in ("gap", "island"):
            stroke = self.stroke()
            stroke.actions(stroke.canvas.hit((4.2 / 31, 5.2 / 19)), 1)
            stroke.actions(stroke.canvas.hit((5.2 / 31, 5.2 / 19)), 1)
            if break_kind == "gap":
                self.assertEqual(stroke.actions(None, None), {})
            island = 1 if break_kind == "gap" else 2
            self.assertEqual(stroke.actions(stroke.canvas.hit((5.2 / 31, 6.2 / 19)), island),
                             {0: [((5, 6), True)]}, break_kind)

    def test_tiles_use_separate_corner_tracking_and_their_own_dimensions(self):
        tiles = [NS(number=1001, size=(17, 23)), NS(number=1003, size=(25, 13))]
        stroke = self.pencil.Stroke(NS(tiles=tiles, source="TILED"), 1, False, True, (0.5, 0.25, 0.75))
        stroke.texels_for((4.2 / 17, 5.2 / 23))
        stroke.texels_for((5.2 / 17, 5.2 / 23))
        self.assertEqual(stroke.texels_for((2 + 5.2 / 25, 6.2 / 13)), {1003: [((5, 6), True)]})
        self.assertEqual(stroke.texels_for((5.2 / 17, 6.2 / 23)), {1001: [((5, 6), True)]})
        self.assertEqual(stroke.canvas.hit((2.9, 0.97)).size, (25, 13))
        with self.assertRaisesRegex(self.pencil.PaintRefusal, self.pencil.NO_BUFFER):
            stroke.canvas.hit((1.25, 0.5))

    def test_a_long_jump_and_a_repeat_boundary_make_separate_footprints(self):
        stroke = self.stroke()
        stroke.texels_for((0.1, 0.1))
        self.assertEqual(stroke.texels_for((0.6, 0.75)), {0: [((18, 14), True)]})

        stroke = self.stroke(dimensions=(5, 3))
        self.assertEqual(stroke.texels_for((0.9, 0.5)), {0: [((4, 1), True)]})
        self.assertEqual(stroke.texels_for((1.1, 0.5)), {0: [((0, 1), True)]})

    def test_a_repeated_display_uses_the_wrapped_seed_for_fill_and_pencil(self):
        stroke = self.stroke(dimensions=(13, 9))
        uv = (1.25, -0.5)
        context = NS(space_data=NS(type="IMAGE_EDITOR", show_repeat=False))
        self.assertIsNone(self.pencil.TexelCanvas(stroke.image, self.pencil.repeats(context)).hit(uv))
        context.space_data.show_repeat = True
        hit = self.pencil.TexelCanvas(stroke.image, self.pencil.repeats(context)).hit(uv)
        self.assertEqual((hit.origin, hit.texel), ((1, -1), (3, 4)))
        self.assertEqual(stroke.actions(hit, None), {0: [((3, 4), True)]})
        writer = NS(fill=Mock())
        with patch.object(self.pencil, "texels", writer):
            stroke.fill(hit)
        writer.fill.assert_called_once_with(stroke.image, 0, 3, 4, stroke.colour)

    def test_buffer_refusals_use_the_hit_tile_and_writer_format_check(self):
        image = NS(source="TILED", tiles=[NS(number=1003, size=(19, 11))])
        canvas = self.pencil.TexelCanvas(image, repeat=True)
        with self.assertRaisesRegex(self.pencil.PaintRefusal, self.pencil.NO_BUFFER):
            canvas.hit((0.6, 0.4))   # 1001 is absent, even though Blender can alias it to the first tile.
        read = Mock(side_effect=ValueError("only four-channel float images can be painted"))
        with patch.object(self.pencil, "texels", NS(read=read)):
            with self.assertRaisesRegex(self.pencil.PaintRefusal, self.pencil.NO_BUFFER):
                canvas.read(canvas.hit((2.6, 0.4)))
        read.assert_called_once_with(image, 1003, 11, 4)

        viewer = NS(source="VIEWER", size=(19, 11))
        with self.assertRaisesRegex(self.pencil.PaintRefusal, self.pencil.NO_BUFFER):
            self.pencil.TexelCanvas(viewer, repeat=True).hit((0.6, 0.4))

    def test_a_writer_error_after_the_undo_step_is_consumed_is_a_stroke_refusal(self):
        stroke = self.stroke()
        writer = NS(paint=Mock(side_effect=ValueError("the stroke is gone; begin a new stroke")),
                    is_open=lambda: False)
        with patch.object(self.pencil, "texels", writer):
            with self.assertRaisesRegex(self.pencil.PaintRefusal, self.pencil.STROKE_ENDED):
                stroke.apply({0: ([(2, 3)], [])})

    def test_joins_carry_fractional_hits_including_within_one_texel(self):
        stroke = self.stroke(2)
        start = stroke.canvas.hit((4.25 / 31, 5.25 / 19))
        end = stroke.canvas.hit((7.75 / 31, 5.75 / 19))
        np.testing.assert_allclose(list(self.pencil.joined_positions(start, end)),
                                   [(5 + 5 / 12, 5 + 5 / 12), (6 + 7 / 12, 5 + 7 / 12), end.position])
        self.assertIn(((3, 4), True), stroke.actions(start, None)[0])
        same_texel = stroke.canvas.hit((4.75 / 31, 5.75 / 19))
        self.assertEqual(stroke.actions(same_texel, None)[0],
                         [((4, 5), True), ((5, 5), True), ((4, 6), True), ((5, 6), True)])

    def test_brush_and_unified_colors_round_trip_through_the_pencil_boundary(self):
        display = (67 / 255, 128 / 255, 194 / 255)
        linear = pam.srgb_to_linear(display)
        unified, brush = NS(use_unified_color=True, color=(0.0,) * 3), NS(color=(0.0,) * 3)
        paint = NS(palette=None, brush=brush, unified_paint_settings=unified)
        context = NS(tool_settings=NS(image_paint=paint))
        for use_unified, target in ((True, unified), (False, brush)):
            unified.use_unified_color = use_unified
            self.pencil.take(context, (*display, 1.0))
            np.testing.assert_allclose(target.color, linear)
            np.testing.assert_allclose(self.pencil.ink(context), display)


class Agent(unittest.TestCase):
    FACTS = {"uv_map": "PixelArt", "image": "Crate Pixels", "size": [64, 64], "nearest": True, "faces_outside": 0,
             "density_px_per_m": {"low": 28.0, "high": 36.5, "mean": 32.0},
             "island_density_px_per_m": {"low": 31.9, "high": 32.2, "mean": 32.0}, "colours_used": 20,
             "texels_covered": 128, "texels_painted": 128}

    def test_checks(self):
        checks = pixel_art_ops.checks_from_facts(self.FACTS, 32.0, 32)
        self.assertTrue(all(c["passed"] for c in checks), checks)
        self.assertEqual({c["name"] for c in checks}, {"has_pixel_uv_map", "has_texture", "nearest_sampling",
                                                       "faces_in_texture", "valid_uv_layout", "visible_texels",
                                                       "even_texel_density", "texel_stretch", "palette_limit"})
        for change, failing in (({"nearest": False}, "nearest_sampling"), ({"colours_used": 40}, "palette_limit"),
                                ({"faces_outside": 2}, "faces_in_texture"),
                                ({"collapsed_faces": 1}, "valid_uv_layout"),
                                ({"texels_painted": 0}, "visible_texels"),
                                ({"island_density_px_per_m": {"low": 29.0, "high": 32.0}}, "even_texel_density"),
                                ({"density_px_per_m": {"low": 20.0, "high": 32.0}}, "texel_stretch")):
            result = {c["name"]: c["passed"] for c in pixel_art_ops.checks_from_facts(dict(self.FACTS, **change),
                                                                                         32.0, 32)}
            self.assertFalse(result[failing], change)
        missing = pixel_art_ops.checks_from_facts({"uv_map": None, "image": None}, 32.0, 32)
        self.assertEqual([c["passed"] for c in missing], [False, False])

    def test_turn_checks_read_the_snapshots(self):
        base = {"vertices": 8, "edges": 12, "faces": 6, "triangles": 12}
        before = {"target": {"base": base}}
        after = {"target": {"base": dict(base), "pixel_art": self.FACTS}}
        self.assertTrue(all(c["passed"] for c in pixel_art_ops.pixel_art_checks({}, before, after)))
        fixed = pixel_art_ops.pixel_art_checks({"palette": "#000000 #ffffff"}, before, after)
        self.assertFalse({c["name"]: c["passed"] for c in fixed}["palette_limit"])   # 20 used, 2 allowed.
        self.assertEqual(set(pixel_art_ops.pixel_art_receipt(after)),
                         {"size", "island_density_px_per_m", "density_px_per_m", "colours_used", "texels_painted",
                          "nearest"})

    def test_fixed_palette_checks_membership_with_the_setup_parser(self):
        allowed = "#808080; #abcdef"
        facts = dict(self.FACTS, colours_used=2, sampled_colours=["#808080", "#abcdef"])
        checks = pixel_art_ops.checks_from_facts(facts, palette=allowed)
        self.assertTrue(all(check["passed"] for check in checks), checks)
        facts["sampled_colours"][1] = "#123456"
        checks = pixel_art_ops.checks_from_facts(facts, palette=allowed)
        self.assertFalse(checks[-1]["passed"])

    def test_gimp_palette(self):
        text = pixel_art_ops.gimp_palette("Crate\nX", [(1.0, 0.0, 0.0), (0.1, 0.2, 0.3)])
        lines = text.splitlines()
        self.assertEqual(lines[:4], ["GIMP Palette", "Name: CrateX", "Columns: 8", "#"])
        self.assertEqual(lines[4], "255   0   0\t#ff0000")
        self.assertEqual(len(lines), 6)
        colours = pixel_art_ops.colours_of(np.array([[1, 1, 1, 1], [0, 0, 0, 1], [0.5, 0.5, 0.5, 0.0],
                                                     [1, 1, 1, 1]], dtype=float))
        self.assertEqual(colours, [(0.0, 0.0, 0.0), (1.0, 1.0, 1.0)])

    def test_declaration_registers(self):
        from angelo_agent import wrapped_ops
        operations = wrapped_ops.register(pixel_art_ops.WRAPPED_OPS, job_kinds=frozenset(), taken=set())
        self.assertIn("pixel_art", operations)
        self.assertEqual(set(pixel_art_ops.PARAMETERS["properties"]),
                         set(operations["pixel_art"]["map"]))
        self.assertIsNone(wrapped_ops.admit("pixel_art", {"triangles": 10}, {}, operations))

    def test_pixel_paint_alt_lmb_passes_through_with_emulate_3_button(self):
        """P0 #9a: Alt+LMB passes through to Blender orbit when Emulate 3 Button Mouse is enabled."""
        fake_bpy = NS(
            types=NS(Operator=object, WorkSpaceTool=object),
            props=NS(EnumProperty=lambda **k: None, IntProperty=lambda **k: None, FloatProperty=lambda **k: None,
                     BoolProperty=lambda **k: None, StringProperty=lambda **k: None),
        )
        fake_pp = NS(MODES=(("PENCIL", "Pencil", ""),), texels=None, NO_NATIVE="no native")
        fake_pa = NS(DEFAULTS={"density": 32.0, "colours": 32}, Refusal=RuntimeError, NOT_MESH="not mesh",
                     RESOLUTIONS=(("AUTO", "Auto", ""),), SNAP_MODES=(("ISLANDS", "Islands", ""),))
        stubs = {
            "bpy": fake_bpy, "angelo_agent.pixel_art_paint": fake_pp, "angelo_agent.pixel_art": fake_pa,
            "angelo_agent.pixel_art_card": NS(), "angelo_agent.pixel_art_cursor": NS(),
            "angelo_agent.pixel_art_history": NS(start_painting=lambda *a: None),
            "angelo_agent.pixel_art_thumbnail": NS(),
            "angelo_agent.pixel_art_export": NS(ANGELO_OT_pixel_art_export=object),
        }
        with patch.dict(sys.modules, stubs):
            sys.modules.pop("angelo_agent.pixel_art_ui", None)
            from angelo_agent import pixel_art_ui
            op = object.__new__(pixel_art_ui.ANGELO_OT_pixel_paint)
            op.report = lambda *_a: None
            ctx_on = NS(preferences=NS(inputs=NS(use_mouse_emulate_3_button=True)))
            ctx_off = NS(preferences=NS(inputs=NS(use_mouse_emulate_3_button=False)))
            alt_only = NS(alt=True, ctrl=False, shift=False)
            ctrl_alt = NS(alt=True, ctrl=True, shift=False)
            self.assertEqual(op.invoke(ctx_on, alt_only), {"PASS_THROUGH"})
            self.assertEqual(op.invoke(ctx_off, alt_only), {"CANCELLED"})
            self.assertEqual(op.invoke(ctx_on, ctrl_alt), {"CANCELLED"})
        sys.modules.pop("angelo_agent.pixel_art_ui", None)


if __name__ == "__main__":
    unittest.main()
