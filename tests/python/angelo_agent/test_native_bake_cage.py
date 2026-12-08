# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A high-to-low bake's ray distances measured from the meshes (``bake_cage``), without Blender.

Contract: doc/angelo/long_jobs.rst, "High to low" (measured distances). Blender casts each texel's ray from the
target's surface pushed out by the extrusion, back along its normal, as far as the maximum ray distance, and bakes
the first source surface it meets. What it should meet is the sources' outer surface, so at each sample point the
need is measured along the normal: outward to where the point leaves every source volume it is inside (parts that
overlap, as kitbashed high-poly parts do, count as one), or inward to the first source surface when the point is
outside them. Boxes give closed forms on every face.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from addon_stand_in_import import import_against_stand_ins

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import bake_cage  # noqa: E402
from angelo_agent.game_ready_metrics import Geometry  # noqa: E402

# A box's triangles, wound so every face's normal points out.
BOX_TRIS = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
            (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
FEW = 2048   # Samples: the reference caster below is NumPy; the application's is Blender's BVH.


def box(half=(1.0, 1.0, 1.0), center=(0.0, 0.0, 0.0)):
    x, y, z = half
    corners = [(-x, -y, -z), (x, -y, -z), (x, y, -z), (-x, y, -z), (-x, -y, z), (x, -y, z), (x, y, z), (-x, y, z)]
    return Geometry(np.asarray(corners) + np.asarray(center), BOX_TRIS)


class Caster:
    """Every hit of a ray on the sources' triangles (Moller-Trumbore), as ``bake_cage.separation`` asks for."""

    def __init__(self, *sources):
        corners = np.concatenate([source.corners().astype(np.float64) for source in sources])
        self.a, self.e1, self.e2 = corners[:, 0], corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]
        self.normal = np.cross(self.e1, self.e2)
        # As the host does: each source alone; each crossing names its closed piece (None: an open piece's).
        self.pieces = bake_cage.crossing_pieces([(s.positions, s.tris) for s in sources])
        self.calls = 0
        self.reaches = set()

    def __call__(self, origin, direction, reach):
        self.calls += 1
        self.reaches.add(reach)
        return self.cast(origin, direction, reach)

    def cast(self, origin, direction, reach):
        p = np.cross(direction, self.e2)
        det = (self.e1 * p).sum(1)
        ok = np.abs(det) > 1e-12
        inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
        s = origin - self.a
        u = (s * p).sum(1) * inv
        q = np.cross(s, self.e1)
        v = (q * direction).sum(1) * inv
        t = (self.e2 * q).sum(1) * inv
        limit = np.inf if reach is None else reach   # None: to the end of the sources.
        hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-9) & (t <= limit)
        found = np.flatnonzero(hit)
        order = np.argsort(t[found], kind="stable")
        out = []
        for i in order:   # One crossing where a ray meets a shared edge (two triangles at one distance), as the BVH.
            distance, piece = float(t[found[i]]), self.pieces[found[i]]
            if out and abs(distance - out[-1][0]) <= 1e-9 and piece == out[-1][1]:
                continue
            out.append((distance, piece))
        return out


def measure(target, *sources, samples=FEW, **options):
    return bake_cage.separation(target, Caster(*sources), samples=samples, **options)


def grid(half=20):
    """A flat, upward plane of unit quads from -half to half (vertices at whole numbers)."""
    side = 2 * half + 1
    xs, ys = np.meshgrid(np.arange(side) - half, np.arange(side) - half, indexing="ij")
    positions = np.stack([xs.ravel(), ys.ravel(), np.zeros(side * side)], axis=1).astype(np.float64)
    tris = []
    for i in range(side - 1):
        for j in range(side - 1):
            a, b, c, d = i * side + j, (i + 1) * side + j, (i + 1) * side + j + 1, i * side + j + 1
            tris += [(a, b, c), (a, c, d)]
    return Geometry(positions, tris)


class VertexCageTests(unittest.TestCase):
    """A cage where one extrusion leaves points out (doc/angelo/long_jobs.rst, "Automatic cage"): a thin slab over a
    dense plane, and one narrow part rising 4 units over one vertex, rarer than the extrusion's quantile."""

    def setUp(self):
        self.low = grid()
        self.sources = (box((20.0, 20.0, 0.05)), box((0.5, 0.5, 2.0), (0.0, 0.0, 2.0)))
        self.normals = np.tile([0.0, 0.0, 1.0], (len(self.low.positions), 1))

    def test_the_single_extrusion_leaves_the_tall_part_out(self):
        result = measure(self.low, *self.sources)
        self.assertLess(result["extrusion"], 1.0)
        self.assertGreater(result["missed_share"], 0.0)

    def test_the_cage_reaches_it_and_stays_low_elsewhere(self):
        offsets, facts = bake_cage.vertex_cage(self.low, self.normals, Caster(*self.sources), samples=FEW)
        self.assertEqual(facts["missed_share"], 0.0)
        self.assertEqual(facts["covered_vertex_share"], 1.0)
        centre = int(np.flatnonzero((np.abs(self.low.positions[:, :2]).sum(1) == 0))[0])
        self.assertGreaterEqual(offsets[centre], 4.0)
        far = np.abs(self.low.positions[:, :2]).max(1) >= 3
        low, high = self.low.bounds()
        slab = 0.05 * bake_cage.MARGIN + bake_cage.FLOOR * float(np.linalg.norm(high - low))
        self.assertLessEqual(float(offsets[far].max()), slab + 1e-9)   # Only the tall part's own ring is lifted.
        self.assertGreater(facts["ray_distance"], facts["largest_offset"])

    def test_the_cage_is_kept_only_when_it_misses_fewer_of_the_same_points(self):
        # The single extrusion's misses are counted over the cage check's own points: the cage is kept where it misses
        # fewer, and dropped where one extrusion already reaches every covered point.
        single = measure(self.low, *self.sources, samples=FEW)
        pushed = (single["extrusion"], single["ray_distance"])
        offsets, facts = bake_cage.vertex_cage(self.low, self.normals, Caster(*self.sources), samples=FEW,
                                               single=pushed)
        self.assertIsNotNone(offsets)
        self.assertEqual(facts["missed_share"], 0.0)
        offsets, facts = bake_cage.vertex_cage(self.low, self.normals, Caster(*self.sources), samples=FEW,
                                               single=(10.0, 20.0))   # Reaches the tall part too: no better.
        self.assertIsNone(offsets)

    def test_nothing_covered_gives_no_cage(self):
        offsets, facts = bake_cage.vertex_cage(self.low, self.normals, Caster(box((1, 1, 1), (100, 0, 0))))
        self.assertIsNone(offsets)
        self.assertEqual(facts["covered_vertex_share"], 0.0)


class SeparationTests(unittest.TestCase):
    def test_a_source_outside_needs_extrusion(self):
        result = measure(box(), box((1.1, 1.1, 1.1)))
        self.assertEqual(result["covered_share"], 1.0)
        self.assertAlmostEqual(result["outward"], 0.1, places=5)
        self.assertEqual(result["inward"], 0.0)
        self.assertAlmostEqual(result["extrusion"], 0.1 * bake_cage.MARGIN, places=5)
        # Never 0 and always beyond the extrusion: Blender reads a maximum ray distance of 0 as "no limit", which
        # bakes surfaces far away.
        self.assertGreater(result["ray_distance"], result["extrusion"])
        self.assertEqual(result["missed_share"], 0.0)

    def test_a_source_inside_needs_reach_and_no_extrusion(self):
        result = measure(box(), box((0.85, 0.85, 0.85)))
        self.assertAlmostEqual(result["inward"], 0.15, places=5)
        self.assertEqual(result["extrusion"], 0.0)
        self.assertAlmostEqual(result["ray_distance"], 0.15 * bake_cage.MARGIN, places=5)

    def test_both_ways_add(self):
        # Wider along x, narrower along y and z: the x faces are 0.2 inside the source, the others 0.1 outside it.
        result = measure(box(), box((1.2, 0.9, 0.9)))
        self.assertAlmostEqual(result["outward"], 0.2, places=5)
        self.assertAlmostEqual(result["inward"], 0.1, places=5)
        self.assertAlmostEqual(result["extrusion"], 0.2 * bake_cage.MARGIN, places=5)
        self.assertAlmostEqual(result["ray_distance"], 0.3 * bake_cage.MARGIN, places=5)

    def test_overlapping_parts_are_one_surface(self):
        # Two slabs that overlap in the middle make the same outer box; their inner faces are never the surface.
        left, right = box((0.6, 1.1, 1.1), (-0.5, 0, 0)), box((0.6, 1.1, 1.1), (0.5, 0, 0))
        result = measure(box(), left, right)
        self.assertAlmostEqual(result["outward"], 0.1, places=5)
        self.assertEqual(result["missed_share"], 0.0)

    def test_a_part_that_rises_from_the_surface_is_its_outer_surface(self):
        # A shell 0.1 out and a block sunk into its top that rises 0.9 above the target's top face. Where the block
        # covers a quarter of the top face, the extrusion must reach its top. 0.9 is beyond REACH of this target
        # (0.866): the reach bounds only the search for a surface outside a point, never the walk out of one inside.
        self.assertGreater(0.9, bake_cage.REACH * 2.0 * np.sqrt(3.0))
        shell, block = box((1.1, 1.1, 1.1)), box((0.5, 0.5, 0.5), (0, 0, 1.4))
        result = measure(box(), shell, block)
        self.assertEqual(result["covered_share"], 1.0)
        self.assertAlmostEqual(result["outward"], 0.9, places=5)
        self.assertAlmostEqual(result["extrusion"], 0.9 * bake_cage.MARGIN, places=5)
        self.assertEqual(result["missed_share"], 0.0)

    def test_a_point_inside_is_covered_however_thick_the_source(self):
        # Every face 1.0 inside a source shell (beyond REACH): all covered, all needing 1.0 outward.
        result = measure(box(), box((2.0, 2.0, 2.0)))
        self.assertEqual(result["covered_share"], 1.0)
        self.assertAlmostEqual(result["outward"], 1.0, places=5)
        self.assertEqual(result["missed_share"], 0.0)

    def test_reach_bounds_only_the_inward_search(self):
        caster = Caster(box((1.1, 1.1, 1.1)))
        bake_cage.separation(box(), caster, samples=64)
        self.assertEqual(caster.reaches, {None})   # Every point is inside: the walk is never cut at the reach.
        caster = Caster(box((0.85, 0.85, 0.85)))
        bake_cage.separation(box(), caster, samples=64)
        bounded = [reach for reach in caster.reaches if reach is not None]   # Every point is outside: one search.
        self.assertIn(None, caster.reaches)
        self.assertEqual(len(bounded), 1)
        self.assertAlmostEqual(bounded[0], bake_cage.REACH * 2.0 * np.sqrt(3.0))

    def test_a_rare_spike_is_counted_not_followed(self):
        # The same block, small: a share of points under the quantile's tail. They are covered (inside the sources)
        # and reported as missed, never dropped from the accounting.
        shell, spike = box((1.1, 1.1, 1.1)), box((0.1, 0.1, 0.5), (0, 0, 1.4))   # 0.17% of the area
        result = measure(box(), shell, spike, samples=8192)
        self.assertEqual(result["covered_share"], 1.0)
        self.assertAlmostEqual(result["outward"], 0.1, places=5)
        self.assertGreater(result["missed_share"], 0.0)
        self.assertLessEqual(result["missed_share"], 1.0 - bake_cage.QUANTILE)

    def test_a_gap_stops_the_walk(self):
        # A shell 0.1 out, then open space, then a separate wall beyond it: the wall is another surface, never this
        # point's (a point in a crevice would otherwise reach across it).
        shell, wall = box((1.1, 1.1, 1.1)), box((2.0, 2.0, 0.1), (0, 0, 1.5))
        result = measure(box(), shell, wall)
        self.assertAlmostEqual(result["outward"], 0.1, places=5)

    def test_scale_free(self):
        small, large = measure(box(), box((1.2, 0.9, 0.9))), measure(box((50, 50, 50)), box((60, 45, 45)))
        for key in ("outward", "inward", "extrusion", "ray_distance"):
            self.assertAlmostEqual(large[key], small[key] * 50, places=3, msg=key)

    def test_a_source_out_of_reach_is_not_covered(self):
        result = measure(box(), box(center=(10, 0, 0)))
        self.assertEqual(result["covered_share"], 0.0)
        self.assertNotIn("extrusion", result)

    def test_partly_covered(self):
        # A source over only the target's +x half: the other half's points find nothing within reach.
        result = measure(box(), box((0.55, 1.1, 1.1), (0.55, 0, 0)))
        self.assertGreater(result["covered_share"], 0.3)
        self.assertLess(result["covered_share"], 0.8)
        self.assertIn("extrusion", result)

    def test_same_meshes_same_distances_and_rounded(self):
        first, second = measure(box(), box((1.2, 0.9, 0.9))), measure(box(), box((1.2, 0.9, 0.9)))
        self.assertEqual(first, second)
        for key in ("outward", "inward", "covered_share", "missed_share"):   # Facts: rounded as measured.
            self.assertEqual(first[key], round(first[key], 6), key)
        shown = bake_cage.shown(first)   # The distances keep every digit for Blender; the facts show them rounded.
        for key in ("extrusion", "ray_distance"):
            self.assertEqual(shown[key], round(first[key], 6), key)

    def test_casts_are_bounded(self):
        caster = Caster(box((1.1, 1.1, 1.1)))
        bake_cage.separation(box(), caster, samples=256)
        points = 256 + 8   # Samples add every vertex of the target.
        self.assertLessEqual(caster.calls, 2 * points)


def sheet(half, z, up=True):
    """A flat square sheet (open) at height ``z``, wound to face +Z (``up``) or -Z."""
    positions = np.array([(-half, -half, z), (half, -half, z), (half, half, z), (-half, half, z)], dtype=np.float64)
    tris = [(0, 1, 2), (0, 2, 3)] if up else [(0, 2, 1), (0, 3, 2)]
    return Geometry(positions, tris)


class NormalCoverageTests(unittest.TestCase):
    """A high-to-low tangent normal map's coverage is not measured: Blender fills its missed texels with the opaque
    neutral normal, so its alpha says baked everywhere. The facts say so instead of implying full coverage."""

    def plan(self, channels):
        from types import SimpleNamespace
        return SimpleNamespace(extrusion=0.1, ray_distance=0.2, cage=None, measured=None, channels=channels)

    def test_a_normal_map_says_its_coverage_is_not_measured(self):
        from angelo_agent import bake_maps_facts
        facts = bake_maps_facts.reached(self.plan(["BASE_COLOR", "NORMAL"]), {})
        self.assertEqual(facts["normal_coverage"]["measured"], False)
        self.assertNotIn("normal_coverage", bake_maps_facts.reached(self.plan(["BASE_COLOR"]), {}))


class OpenPieceTests(unittest.TestCase):
    """An open piece bounds no volume and Blender's bake ray meets it from either side: two-sided, whichever way it is
    wound (a mirrored sheet's winding turns, its surface does not). Closed pieces keep inside and outside."""

    def test_closed_and_open_pieces(self):
        self.assertTrue(bake_cage.closed_triangles(box().positions, box().tris).all())
        self.assertFalse(bake_cage.closed_triangles(grid(2).positions, grid(2).tris).any())
        # A box split along a seam (its top's corners duplicated): still closed, welded by position.
        cube = box()
        positions = np.concatenate([cube.positions, cube.positions[4:]])
        tris = np.asarray(cube.tris).copy()
        tris[2:4] += 4   # The top's two triangles use the copies.
        self.assertTrue(bake_cage.closed_triangles(positions, tris).all())
        # A box and a sheet in one mesh: each piece by itself.
        plate = sheet(3.0, 5.0)
        both = bake_cage.closed_triangles(np.concatenate([cube.positions, plate.positions]),
                                          np.concatenate([np.asarray(cube.tris), np.asarray(plate.tris) + 8]))
        self.assertEqual(both.tolist(), [True] * 12 + [False] * 2)
        # A box with one face missing is open.
        self.assertFalse(bake_cage.closed_triangles(cube.positions, np.asarray(cube.tris)[2:]).any())
        # A card doubled in place on the same corners (each copy its own vertices), either winding: every welded
        # edge joins two triangles, but it encloses nothing and a ray meets both copies as one crossing: open.
        card = np.array([[-1.0, -1.0, 0.0], [1.0, -1.0, 0.0], [0.0, 1.0, 0.0]])
        for second in ([3, 4, 5], [3, 5, 4]):
            with self.subTest(second=second):
                self.assertFalse(bake_cage.closed_triangles(np.concatenate([card, card]),
                                                            np.array([[0, 1, 2], second])).any())
        # Real volumes stay closed: inside out, one face turned, thin, and two in one mesh.
        flipped = np.asarray(cube.tris).copy()
        self.assertTrue(bake_cage.closed_triangles(cube.positions, flipped[:, ::-1]).all())
        flipped[5] = flipped[5][::-1]
        self.assertTrue(bake_cage.closed_triangles(cube.positions, flipped).all())
        thin = box((1.0, 1.0, 1e-3))
        self.assertTrue(bake_cage.closed_triangles(thin.positions, thin.tris).all())
        far = box()
        self.assertTrue(bake_cage.closed_triangles(np.concatenate([cube.positions, far.positions + 50.0]),
                                                   np.concatenate([np.asarray(cube.tris),
                                                                   np.asarray(far.tris) + 8])).all())

    def test_a_sheet_above_is_reached_whichever_way_it_faces(self):
        for up in (True, False):
            with self.subTest(up=up):
                result = measure(sheet(2.0, 0.0), sheet(3.0, 0.1, up=up))
                self.assertEqual(result["covered_share"], 1.0)
                self.assertAlmostEqual(result["outward"], 0.1, places=5)
                self.assertAlmostEqual(result["extrusion"], 0.1 * bake_cage.MARGIN, places=5)

    def test_a_sheet_below_is_reached_inward_whichever_way_it_faces(self):
        for up in (True, False):
            with self.subTest(up=up):
                result = measure(sheet(2.0, 0.0), sheet(3.0, -0.2, up=up))
                self.assertEqual(result["covered_share"], 1.0)
                self.assertEqual(result["extrusion"], 0.0)
                self.assertAlmostEqual(result["inward"], 0.2, places=5)

    def test_the_nearer_of_a_sheet_ahead_and_a_surface_inward(self):
        result = measure(sheet(2.0, 0.0), sheet(3.0, 0.3, up=False), sheet(3.0, -0.1))
        self.assertAlmostEqual(result["inward"], 0.1, places=5)
        self.assertEqual(result["extrusion"], 0.0)
        result = measure(sheet(2.0, 0.0), sheet(3.0, 0.1, up=False), sheet(3.0, -0.3))
        self.assertAlmostEqual(result["outward"], 0.1, places=5)

    def test_a_sheet_never_makes_a_point_inside(self):
        # A closed shell 0.1 out with a sheet inside it at 0.05: the point is inside the shell, its outer surface counts.
        result = measure(box(), box((1.1, 1.1, 1.1)), sheet(0.5, 1.05))
        self.assertAlmostEqual(result["outward"], 0.1, places=5)

    def test_a_sheet_beyond_a_separate_part_is_not_reached(self):
        # A closed part ahead across open space, then a sheet: the gap rule holds (a sheet first ahead only).
        result = measure(sheet(2.0, 0.0), box((3.0, 3.0, 0.1), (0, 0, 1.0)), sheet(3.0, 2.0))
        self.assertEqual(result["covered_share"], 0.0)


def turn(angle, axis):
    c, s = np.cos(angle), np.sin(angle)
    i, j = [(1, 2), (2, 0), (0, 1)][axis]
    m = np.eye(3)
    m[i, i], m[i, j], m[j, i], m[j, j] = c, -s, s, c
    return m


class TargetScaleTests(unittest.TestCase):
    """Blender pushes a texel out by the extrusion in the target's own space and casts in the scene's. Under a
    similarity (uniform scale, rotation, mirror) the push is along the world normal, ``s`` per unit: the extrusion is
    exact in the target's units. Under anything else no single extrusion fits: refused, never a wrong number."""

    SIMILAR = {"unit": np.eye(3), "uniform_x2": np.eye(3) * 2.0, "uniform_x0.25": np.eye(3) * 0.25,
               "turned": turn(0.7, 2) @ turn(0.3, 0), "mirror": np.diag([-1.0, 1.0, 1.0]),
               "turned_mirrored_x0.5": turn(1.1, 1) @ np.diag([1.0, -1.0, 1.0]) * 0.5}

    def test_similarity_transforms_measure_exactly(self):
        for name, basis in self.SIMILAR.items():
            with self.subTest(name):
                scale = np.linalg.svd(basis, compute_uv=False).mean()
                result = measure(sheet(2.0, 0.0), sheet(3.0, 0.1), basis=basis)
                self.assertAlmostEqual(result["outward"], 0.1, places=5)   # The world need.
                self.assertAlmostEqual(result["extrusion"], 0.1 / scale * bake_cage.MARGIN, places=5)
                # One unit of extrusion moves the start ``scale`` along the world normal: the push is the need.
                self.assertAlmostEqual(result["extrusion"] * scale, 0.1 * bake_cage.MARGIN, places=5)
                self.assertGreater(result["ray_distance"], 0.1 * bake_cage.MARGIN)
                self.assertEqual(result["missed_share"], 0.0)

    def test_a_non_uniform_scale_is_refused_not_measured(self):   # The negative control.
        result = measure(sheet(2.0, 0.0), sheet(3.0, 0.1), basis=np.diag([2.0, 1.0, 1.0]))
        self.assertEqual(result, {"refused": bake_cage.NON_UNIFORM})

    def test_held_out_transforms(self):
        parent_only = np.diag([1.0, 1.0, 3.0]) @ np.eye(3)                # A parent's scale, the object's own unit.
        negative = np.diag([-1.0, 2.0, 1.0])                              # A mirror that is also non-uniform.
        sheared = np.diag([2.0, 1.0, 1.0]) @ turn(np.pi / 4, 2)          # A turned child under a scaled parent.
        nearly = np.diag([1.0, 1.0, 1.0 + 1e-6]) @ turn(0.4, 1)           # Within SIMILAR: uniform.
        for name, basis, refused in (("parent_only", parent_only, True), ("negative", negative, True),
                                     ("shear", sheared, True), ("nearly_uniform", nearly, False)):
            with self.subTest(name):
                self.assertEqual(bake_cage.uniform_scale(basis) is None, refused)
                result = measure(sheet(2.0, 0.0), sheet(3.0, 0.1), basis=basis)
                self.assertEqual("refused" in result, refused)
        self.assertIsNone(bake_cage.uniform_scale(np.diag([1.0, 1.0, 1.0 + 2 * bake_cage.SIMILAR])))
        self.assertIsNone(bake_cage.uniform_scale(np.diag([1.0, 1.0, 0.0])))   # Collapsed.
        for bad in (np.nan, np.inf, -np.inf):   # Not finite: refused, never raised (svd raises on such a matrix).
            with self.subTest(bad=bad):
                self.assertIsNone(bake_cage.uniform_scale(np.diag([1.0, bad, 1.0])))


class ProbeAndPrecisionTests(unittest.TestCase):
    def test_flat_polygons_are_probed_along_their_polygon_normal(self):
        # A warped quad's triangles lean 45 degrees; Blender pushes a flat polygon along its polygon normal (+Z here),
        # straight up to a narrow strip. Probed along the triangles' own normals the strip is missed.
        tilted_target = Geometry(np.array([(-0.3, -0.3, -0.3), (0.3, -0.3, 0.3), (0.3, 0.3, 0.3), (-0.3, 0.3, -0.3)]),
                                 [(0, 1, 2), (0, 2, 3)])
        strip = Geometry(np.array([(-0.02, -1.0, 0.8), (0.02, -1.0, 0.8), (0.02, 1.0, 0.8), (-0.02, 1.0, 0.8)]),
                         [(0, 1, 2), (0, 2, 3)])
        upward = np.tile([0.0, 0.0, 1.0], (2, 1))
        along_polygon = measure(tilted_target, strip, faces=upward)
        along_triangles = measure(tilted_target, strip)
        self.assertGreater(along_polygon["covered_share"], 0.0)
        self.assertEqual(along_triangles["covered_share"], 0.0)

    def test_distances_keep_every_digit_and_facts_round(self):
        # A target scaled 10,000 times with a sheet 1 mm above it needs about 1.1e-7 of its own units: rounding to
        # six places would hand Blender 0 ("no push").
        result = measure(sheet(2.0, 0.0), sheet(3.0, 0.001), basis=np.eye(3) * 1e4)
        self.assertAlmostEqual(result["extrusion"], 0.001 * bake_cage.MARGIN / 1e4, delta=1e-12)
        self.assertGreater(result["extrusion"], 0.0)
        self.assertEqual(bake_cage.shown(result)["extrusion"], 0.0)   # Display only.

    def test_an_unfinished_walk_measures_nothing(self):
        def too_many(*_args):
            raise bake_cage.TooManyCrossings()
        self.assertEqual(bake_cage.separation(sheet(2.0, 0.0), too_many, samples=64),
                         {"refused": bake_cage.UNMEASURABLE})
        offsets, facts = bake_cage.vertex_cage(grid(2), np.tile([0.0, 0.0, 1.0], (25, 1)), too_many, samples=64)
        self.assertIsNone(offsets)
        self.assertEqual(facts["refused"], bake_cage.UNMEASURABLE)


class NearerSurfaceTests(unittest.TestCase):
    def test_an_open_piece_ahead_nearer_than_any_inward_surface_is_the_surface(self):
        # An open sheet 0.25 outward, another 0.3125 inward that a tolerant walk may still return past the bound it
        # was given: the nearer one, outward, is the surface (an extrusion), never the farther inward one.
        def hits(origin, direction, reach):
            return [(0.25, None)] if direction[2] > 0 else [(0.3125, None)]
        self.assertEqual(bake_cage._need(hits, np.zeros(3), np.array([0.0, 0.0, 1.0]), 1.0), (0.25, 0.0))

        def nearer_inward(origin, direction, reach):
            return [(0.25, None)] if direction[2] > 0 else [(0.125, None)]
        self.assertEqual(bake_cage._need(nearer_inward, np.zeros(3), np.array([0.0, 0.0, 1.0]), 1.0), (0.0, 0.125))


class InsideOutPieceTests(unittest.TestCase):
    """Containment by parity per closed piece: an inside-out (reverse-wound) piece holds what it encloses, and is a
    surface met from outside like any other."""

    @staticmethod
    def inside_out(geometry):
        return Geometry(geometry.positions, np.asarray(geometry.tris)[:, ::-1])

    def test_a_point_inside_an_inside_out_box_is_inside(self):
        shell = self.inside_out(box((2.0, 2.0, 0.5)))
        self.assertEqual(bake_cage._need(Caster(shell), np.zeros(3), np.array([0.0, 0.0, 1.0]), 1.0), (0.5, 0.0))

    def test_the_nearest_inward_surface_whatever_its_winding(self):
        # Above: an open sheet at 2. Below: an inside-out closed box from -3 to -1, its top 1 away: the nearer.
        sheet_above = Geometry(np.array([(-5.0, -5.0, 2.0), (5.0, -5.0, 2.0), (5.0, 5.0, 2.0), (-5.0, 5.0, 2.0)]),
                               [(0, 1, 2), (0, 2, 3)])
        below = self.inside_out(box((2.0, 2.0, 1.0), (0.0, 0.0, -2.0)))
        self.assertEqual(bake_cage._need(Caster(sheet_above, below), np.zeros(3), np.array([0.0, 0.0, 1.0]), 3.0),
                         (0.0, 1.0))


class ResolutionTests(unittest.TestCase):
    def test_a_distance_under_the_resolution_where_the_scene_lies_is_too_fine(self):
        # A million units out single precision steps 1/16: under RESOLVE of those steps a distance can't be told
        # from rounding. Zero is no push. The same distance near the origin is fine.
        step = float(np.spacing(np.float32(1e6)))
        self.assertEqual(step, 0.0625)
        limit = bake_cage.RESOLVE * step
        self.assertTrue(bake_cage.below_resolution([limit / 2], 1e6))
        self.assertFalse(bake_cage.below_resolution([limit * 2, 0.0], 1e6))
        self.assertFalse(bake_cage.below_resolution([limit / 2], 1.0))
        self.assertFalse(bake_cage.below_resolution([0.0], 1e6))
        self.assertTrue(bake_cage.below_resolution([5.0, limit / 4], -1e6))   # Any one distance; either sign.


class TouchingPieceTests(unittest.TestCase):
    def test_a_card_touching_a_closed_slab_leaves_it_closed(self):
        slab = box((2.0, 2.0, 0.1))
        self.assertTrue(bake_cage.closed_triangles(slab.positions, slab.tris).all())
        positions = np.concatenate([slab.positions, np.array([(2.0, 2.0, 0.1), (3.0, 2.0, 0.1), (3.0, 3.0, 0.1)])])
        tris = np.concatenate([np.asarray(slab.tris), [(8, 9, 10)]])   # Sharing only the slab's corner.
        closed = bake_cage.closed_triangles(positions, tris)
        self.assertEqual(closed.tolist(), [True] * 12 + [False])
        # A target inside the slab, nearer its underside than its top, still leaves it through the top (the card in
        # the same source mesh, as one object).
        result = measure(sheet(1.0, -0.05), Geometry(positions, tris))
        self.assertAlmostEqual(result["outward"], 0.15, places=5)


class PiecesEquivalenceTests(unittest.TestCase):
    """Fast vertex-welding and 1D packed-key paths in ``bake_cage.pieces`` match the 2D ``np.unique`` reference."""

    @staticmethod
    def _reference_pieces(positions, tris):
        tris = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
        if not len(tris):
            return np.zeros(0, dtype=bool), np.zeros(0, dtype=np.int64)
        _u, weld = np.unique(np.asarray(positions, dtype=np.float64).reshape(-1, 3), axis=0, return_inverse=True)
        corners = weld.reshape(-1)[tris]
        edges = np.sort(corners[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
        _p, edge_id, counts = np.unique(edges, axis=0, return_inverse=True, return_counts=True)
        edge_id = edge_id.reshape(-1)
        owner = np.repeat(np.arange(len(tris)), 3)
        order = np.argsort(edge_id, kind="stable")
        shared = edge_id[order][1:] == edge_id[order][:-1]
        links = np.stack([owner[order][:-1][shared], owner[order][1:][shared]], axis=1)
        label = bake_cage._pieces(len(tris), links)
        open_piece = np.zeros(len(tris), dtype=bool)
        open_piece[label[owner[counts[edge_id] != 2]]] = True
        _f, face_id, face_counts = np.unique(np.sort(corners, axis=1), axis=0, return_inverse=True, return_counts=True)
        open_piece[label[face_counts[face_id.reshape(-1)] > 1]] = True
        return ~open_piece[label], label

    def _assert_matches(self, positions, tris):
        expected_closed, expected_label = self._reference_pieces(positions, tris)
        got_closed, got_label = bake_cage.pieces(positions, tris)
        self.assertEqual(got_closed.dtype, np.bool_)
        self.assertEqual(got_label.dtype, np.int64)
        np.testing.assert_array_equal(got_closed, expected_closed)
        np.testing.assert_array_equal(got_label, expected_label)
        return got_closed, got_label

    def test_signed_zero_nan_doubled_card_open_closed_and_empty_match_reference(self):
        # Empty meshes (with and without vertices).
        self._assert_matches(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64))
        self._assert_matches([(0.0, 0.0, 0.0)], [])

        # UV-seam-split box with mixed -0.0 and +0.0 coordinates: signed zeros must weld and keep the piece closed.
        slab = box((1.0, 1.0, 1.0), (1.0, 1.0, 1.0))   # Corners include exact 0.0 coordinates.
        split_pos = slab.positions[np.asarray(slab.tris).reshape(-1)].copy()
        split_pos[::2] = np.where(split_pos[::2] == 0.0, -0.0, split_pos[::2])
        split_tris = np.arange(len(split_pos), dtype=np.int64).reshape(-1, 3)
        closed, label = self._assert_matches(split_pos, split_tris)
        self.assertTrue(closed.all())
        self.assertEqual(set(label.tolist()), {0})

        # Doubled card (same winding and reversed winding): open despite every edge count == 2.
        card_pos = np.array([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 1.0, 0.0)])
        doubled_rev = [(0, 1, 2), (0, 2, 1)]
        doubled_same = [(0, 1, 2), (1, 2, 0)]
        for tris in (doubled_rev, doubled_same):
            closed, _label = self._assert_matches(card_pos, tris)
            self.assertFalse(closed.any())

        # Mixed closed box + open sheet + touching-corner card + degenerate repeated-vertex triangle.
        mixed_pos = np.concatenate([
            slab.positions,
            np.array([(2.0, 2.0, 2.0), (3.0, 2.0, 2.0), (3.0, 3.0, 2.0)]),
            np.array([(-5.0, -5.0, 0.0), (-4.0, -5.0, 0.0), (-4.0, -4.0, 0.0), (-5.0, -4.0, 0.0)]),
        ])
        mixed_tris = np.concatenate([
            np.asarray(slab.tris),
            [(8, 9, 10), (11, 12, 13), (11, 13, 14), (11, 11, 12)],
        ])
        closed, _label = self._assert_matches(mixed_pos, mixed_tris)
        self.assertEqual(closed.tolist(), [True] * 12 + [False] * 4)

        # NaN coordinate exercises the np.unique(axis=0) fallback in _weld_vertices.
        nan_pos = np.array([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, np.nan, 0.0), (0.0, np.nan, 0.0)])
        self._assert_matches(nan_pos, [(0, 1, 2), (0, 1, 3)])

    def test_packed_key_fallback_paths_and_int32_large_ids_match_reference(self):
        slab = box((1.0, 1.0, 1.0))
        pos = np.concatenate([slab.positions, np.array([(5.0, 0.0, 0.0), (6.0, 0.0, 0.0), (5.0, 1.0, 0.0)])])
        tris = np.concatenate([np.asarray(slab.tris), [(8, 9, 10), (8, 10, 9)]])
        expected_closed, expected_label = self._reference_pieces(pos, tris)
        for edge_limit, face_limit in ((0, bake_cage._FACE_PACK_LIMIT),
                                       (bake_cage._EDGE_PACK_LIMIT, 0),
                                       (0, 0)):
            with self.subTest(edge_limit=edge_limit, face_limit=face_limit), \
                    mock.patch.object(bake_cage, "_EDGE_PACK_LIMIT", edge_limit), \
                    mock.patch.object(bake_cage, "_FACE_PACK_LIMIT", face_limit):
                got_closed, got_label = bake_cage.pieces(pos, tris)
                np.testing.assert_array_equal(got_closed, expected_closed)
                np.testing.assert_array_equal(got_label, expected_label)

        # Direct boundary checks with int32 corner arrays: no int32 overflow when packing near the 2^31 / 2^21 limits.
        big_edge = np.array([[1_000_000, 1_000_001, 1_000_002], [1_000_002, 1_000_001, 1_000_000]], dtype=np.int32)
        for limit_n in (bake_cage._EDGE_PACK_LIMIT - 1, bake_cage._EDGE_PACK_LIMIT):
            e_id, e_cnt = bake_cage._unique_edges(big_edge, limit_n)
            self.assertEqual(e_cnt[e_id].tolist(), [2] * 6)
        big_face = np.array([[2_097_149, 2_097_150, 1], [1, 2_097_150, 2_097_149]], dtype=np.int32)
        for limit_n in (bake_cage._FACE_PACK_LIMIT - 1, bake_cage._FACE_PACK_LIMIT):
            f_id, f_cnt = bake_cage._unique_faces(big_face, limit_n)
            self.assertEqual(f_cnt[f_id].tolist(), [2, 2])


class _Float32Vector(tuple):
    """Stand-in for ``mathutils.Vector``: rounds components to IEEE-754 float32 like Blender's C Vector."""

    def __new__(cls, values=(0.0, 0.0, 0.0)):
        x, y, z = values
        return super().__new__(cls, (float(np.float32(x)), float(np.float32(y)), float(np.float32(z))))

    @property
    def x(self):
        return self[0]

    @property
    def y(self):
        return self[1]

    @property
    def z(self):
        return self[2]


class _PlaneStackTree:
    """Analytical stand-in for ``BVHTree`` over axis-aligned planes ``x = plane_x`` (strict ``< distance`` in f32)."""

    def __init__(self, planes, axis=0):
        self.planes = list(planes)
        self.axis = axis
        self.calls = []

    def ray_cast(self, start, way, distance=None):
        self.calls.append((tuple(start), tuple(way), distance))
        s = np.asarray(start, dtype=np.float64)
        w = np.asarray(way, dtype=np.float64)
        denom = w[self.axis]
        if denom == 0.0:
            return None, None, None, None
        limit = np.inf if distance is None else float(np.float32(distance))
        best = None
        for idx, coord in enumerate(self.planes):
            t = (coord - s[self.axis]) / denom
            if t >= 0.0 and t < limit:
                if best is None or t < best[0]:
                    hit = _Float32Vector(s + w * t)
                    best = (float(np.float32(t)), hit, _Float32Vector((1.0, 0.0, 0.0)), idx)
        if best is None:
            return None, None, None, None
        dist, hit, normal, idx = best
        return hit, normal, idx, dist


class HostCasterEquivalenceTests(unittest.TestCase):
    """Scalar ``bake_cage_host._caster`` matches the original NumPy ray walk bit-for-bit."""

    def setUp(self):
        bpy_mod = types.ModuleType("bpy")
        bpy_mod.types = types.ModuleType("bpy.types")
        bpy_mod.props = types.ModuleType("bpy.props")
        mathutils = types.ModuleType("mathutils")
        mathutils.Vector = _Float32Vector
        bvhtree = types.ModuleType("mathutils.bvhtree")
        bvhtree.BVHTree = object
        mathutils.bvhtree = bvhtree
        (self.host,) = import_against_stand_ins(
            bpy_mod, ["bake_cage_host"],
            extra_modules={"mathutils": mathutils, "mathutils.bvhtree": bvhtree},
        )

    def _reference_caster(self, tree, extent, pieces, touched=None):
        host = self.host

        def hits(origin, direction, reach):
            out = []
            o, w = np.asarray(origin, dtype=np.float64), np.asarray(direction, dtype=np.float64)
            way, base = _Float32Vector(direction), 0.0
            least = 1e-3 * extent
            while True:
                start = _Float32Vector(o + w * base)
                placed = np.asarray(start, dtype=np.float64)
                at = float((placed - o) @ w)
                if reach is None:
                    location, _normal, index, distance = tree.ray_cast(start, way)
                else:
                    near = float(np.abs(placed).max())
                    if at > reach + host.PRECISION * near:
                        break
                    left = max(reach - at, 0.0)
                    asked = np.nextafter(np.float32(left + 2.0 * host.PRECISION * (near + left)), np.float32(np.inf))
                    location, _normal, index, distance = tree.ray_cast(start, way, float(asked))
                if location is None:
                    break
                along = at + float(distance)
                if reach is not None and along > reach + host.PRECISION * max(near, max(abs(c) for c in location)):
                    break
                if len(out) == host.MAX_HITS:
                    raise host.bake_cage.TooManyCrossings()
                out.append((along, pieces[index]))
                if touched is not None:
                    touched.add(index)
                base = along + host._step(o + w * along, least)
            return out
        return hits

    def test_scalar_caster_matches_numpy_reference_across_scales_signs_and_reaches(self):
        diag = np.array([1.0, -0.5, 0.25])
        diag /= np.linalg.norm(diag)
        cases = (
            ("origin_bounded", (0.0, 0.0, 0.0), np.array([1.0, 0.0, 0.0]), [0.2, 0.5, 1.0, 1.5], 3.0, 1.0),
            ("origin_unbounded", (0.0, 0.0, 0.0), np.array([1.0, 0.0, 0.0]), [0.2, 0.5, 1.0, 1.5], 3.0, None),
            ("negative_mirrored", (10.0, -5.0, 2.0), -diag, [9.5, 8.0, 5.0, -2.0], 20.0, 15.0),
            ("large_round_up", (65535.0, 0.0, 0.0), np.array([1.0, 0.0, 0.0]),
             [65536.0, 65537.0, 65540.0, 65545.25], 200.0, 10.25),
            ("large_round_down", (66743.0, 0.0, 0.0), np.array([1.0, 0.0, 0.0]),
             [66744.0, 66746.5, 66750.0, 66755.0], 400.0, 11.9),
            ("huge_negative", (-1e6, 2e5, -3e5), np.array([-1.0, 0.0, 0.0]),
             [-1e6 - 1.0, -1e6 - 5.0, -1e6 - 20.0], 100.0, 10.0),
            ("exact_boundary_plus_eps", (0.0, 0.0, 0.0), np.array([1.0, 0.0, 0.0]),
             [1.0], 3.0, 1.0 + 2.0 ** -26),
        )
        for name, origin, direction, planes, extent, reach in cases:
            with self.subTest(name):
                pieces = [i if i % 2 == 0 else None for i in range(len(planes))]
                t_ref, t_got = _PlaneStackTree(planes), _PlaneStackTree(planes)
                touched_ref, touched_got = set(), set()
                ref = self._reference_caster(t_ref, extent, pieces, touched_ref)(origin, direction, reach)
                got = self.host._caster(t_got, extent, pieces, touched_got)(origin, direction, reach)
                self.assertEqual(got, ref)
                self.assertEqual(touched_got, touched_ref)
                self.assertEqual(t_got.calls, t_ref.calls)

    def test_scalar_caster_max_hits_and_step_helper_preserved(self):
        planes = [float(k + 1) for k in range(self.host.MAX_HITS + 1)]
        pieces = [None] * len(planes)
        tree = _PlaneStackTree(planes)
        hits = self.host._caster(tree, 400.0, pieces)
        self.assertEqual(len(hits((0.0, 0.0, 0.0), np.array([1.0, 0.0, 0.0]), float(self.host.MAX_HITS))),
                         self.host.MAX_HITS)
        with self.assertRaises(self.host.bake_cage.TooManyCrossings):
            hits((0.0, 0.0, 0.0), np.array([1.0, 0.0, 0.0]), None)
        self.assertEqual(self.host._step(np.array([10.0, -25.0, 3.0]), 0.1), self.host.STEP * 25.0)


class DefaultTests(unittest.TestCase):
    def test_measured_only_when_the_request_and_the_scene_leave_it_open(self):
        self.assertTrue(bake_cage.wanted({}, cage=None, scene_extrusion=0.0, scene_ray=0.0))
        self.assertFalse(bake_cage.wanted({"extrusion": 0.1}, cage=None, scene_extrusion=0.0, scene_ray=0.0))
        self.assertFalse(bake_cage.wanted({"ray_distance": 0.5}, cage=None, scene_extrusion=0.0, scene_ray=0.0))
        self.assertFalse(bake_cage.wanted({}, cage=object(), scene_extrusion=0.0, scene_ray=0.0))
        # The person's own bake settings, once changed from Blender's defaults, are theirs.
        self.assertFalse(bake_cage.wanted({}, cage=None, scene_extrusion=0.02, scene_ray=0.0))
        self.assertFalse(bake_cage.wanted({}, cage=None, scene_extrusion=0.0, scene_ray=0.3))


if __name__ == "__main__":
    unittest.main()
