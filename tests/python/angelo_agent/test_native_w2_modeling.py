# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for v2.3.0 modeling ergonomics, spatial ops, booleans and delta context."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import math
from pathlib import Path
import sys
import unittest
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_boolean_spec,
    action_catalog,
    action_ergonomics,
    action_recipes,
    action_selectors,
    action_spatial,
    change_feed,
    program_spec,
    turn_context,
    turn_context_delta,
    validation_spec,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from test_native_turn_context import Clock, FakeObject, make_window, object_id, queries  # noqa: E402


# --- Pure duck-typed BMesh/Mesh fixtures for selector tests ---

class _Vert:
    def __init__(self, index, co):
        self.index = index
        self.co = tuple(float(c) for c in co)


class _Poly:
    def __init__(self, index, verts, normal, area, mat_idx=0):
        self.index = index
        self.verts = tuple(verts)
        self.vertices = tuple(v.index for v in verts)
        cx = sum(v.co[0] for v in verts) / len(verts)
        cy = sum(v.co[1] for v in verts) / len(verts)
        cz = sum(v.co[2] for v in verts) / len(verts)
        self.center = (cx, cy, cz)
        self.normal = tuple(float(c) for c in normal)
        self.area = float(area)
        self.material_index = mat_idx

    def calc_center_median(self):
        return self.center

    def calc_area(self):
        return self.area


class _Edge:
    def __init__(self, index, v0, v1, link_faces=(), sharp=False):
        self.index = index
        self.verts = (v0, v1)
        self.vertices = (v0.index, v1.index)
        self.link_faces = list(link_faces)
        self.smooth = not sharp
        self.use_edge_sharp = sharp

    @property
    def is_boundary(self):
        return len(self.link_faces) == 1

    @property
    def is_manifold(self):
        return len(self.link_faces) == 2

    def calc_face_angle(self, fallback=0.0):
        if len(self.link_faces) != 2:
            return fallback
        n0, n1 = self.link_faces[0].normal, self.link_faces[1].normal
        dot = max(-1.0, min(1.0, n0[0] * n1[0] + n0[1] * n1[1] + n0[2] * n1[2]))
        return math.acos(dot)


class _FakeMesh:
    def __init__(self, verts, faces, edges):
        self.vertices = verts
        self.verts = verts
        self.polygons = faces
        self.faces = faces
        self.edges = edges
        self.attributes = {}


def _link_edges(verts, faces, edge_pairs, sharp_indices=()):
    by_pair = {}
    for face in faces:
        vs = face.vertices
        for k in range(len(vs)):
            a, b = vs[k], vs[(k + 1) % len(vs)]
            by_pair.setdefault((min(a, b), max(a, b)), []).append(face)
    edges = []
    for i, (a, b) in enumerate(edge_pairs):
        key = (min(a, b), max(a, b))
        edges.append(_Edge(i, verts[a], verts[b], by_pair.get(key, ()), sharp=(i in sharp_indices)))
    return edges


def _box_mesh(sx=2.0, sy=2.0, sz=2.0, offset=(0.0, 0.0, 0.0)):
    ox, oy, oz = offset
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
    coords = [
        (ox - hx, oy - hy, oz - hz), (ox + hx, oy - hy, oz - hz),
        (ox + hx, oy + hy, oz - hz), (ox - hx, oy + hy, oz - hz),
        (ox - hx, oy - hy, oz + hz), (ox + hx, oy - hy, oz + hz),
        (ox + hx, oy + hy, oz + hz), (ox - hx, oy + hy, oz + hz),
    ]
    verts = [_Vert(i, c) for i, c in enumerate(coords)]
    face_defs = [
        ((4, 5, 6, 7), (0, 0, 1), sx * sy),    # 0: top (+Z)
        ((0, 3, 2, 1), (0, 0, -1), sx * sy),   # 1: bottom (-Z)
        ((0, 1, 5, 4), (0, -1, 0), sx * sz),   # 2: front (-Y)
        ((2, 3, 7, 6), (0, 1, 0), sx * sz),    # 3: back (+Y)
        ((0, 4, 7, 3), (-1, 0, 0), sy * sz),   # 4: left (-X)
        ((1, 2, 6, 5), (1, 0, 0), sy * sz),    # 5: right (+X)
    ]
    faces = [_Poly(i, [verts[v] for v in vs], n, a) for i, (vs, n, a) in enumerate(face_defs)]
    edge_pairs = [
        (0, 1), (1, 2), (2, 3), (3, 0),  # 0..3: bottom horizontal
        (4, 5), (5, 6), (6, 7), (7, 4),  # 4..7: top horizontal
        (0, 4), (1, 5), (2, 6), (3, 7),  # 8..11: vertical
    ]
    edges = _link_edges(verts, faces, edge_pairs, sharp_indices=(4, 5, 6, 7))
    return _FakeMesh(verts, faces, edges)


def _pipe_mesh(r_out=1.0, r_in=0.5, depth=2.0, segs=16):
    """Watertight all-quad hollow cylinder (duck-typed mesh for selector tests)."""
    hz = depth * 0.5
    verts = []
    for ring_idx, (r, z) in enumerate(((r_out, -hz), (r_out, hz), (r_in, -hz), (r_in, hz))):
        for i in range(segs):
            a = 2.0 * math.pi * i / segs
            verts.append(_Vert(ring_idx * segs + i, (r * math.cos(a), r * math.sin(a), z)))
    faces = []
    edge_pairs = []
    seen_pairs = set()

    def add_quad(vs, normal, area):
        idx = len(faces)
        faces.append(_Poly(idx, [verts[v] for v in vs], normal, area))
        for k in range(4):
            a, b = vs[k], vs[(k + 1) % 4]
            key = (min(a, b), max(a, b))
            if key not in seen_pairs:
                seen_pairs.add(key)
                edge_pairs.append(key)

    for i in range(segs):
        j = (i + 1) % segs
        mid_a = 2.0 * math.pi * (i + 0.5) / segs
        nx, ny = math.cos(mid_a), math.sin(mid_a)
        add_quad((i, j, segs + j, segs + i), (nx, ny, 0.0), 1.0)
        add_quad((2 * segs + j, 2 * segs + i, 3 * segs + i, 3 * segs + j), (-nx, -ny, 0.0), 1.0)
        add_quad((segs + i, segs + j, 3 * segs + j, 3 * segs + i), (0.0, 0.0, 1.0), 1.0)
        add_quad((2 * segs + i, 2 * segs + j, j, i), (0.0, 0.0, -1.0), 1.0)
    return _FakeMesh(verts, faces, _link_edges(verts, faces, edge_pairs))


def _box_triangles(lo, hi):
    """Outward-oriented (12, 3, 3) float64 triangles for an axis-aligned box."""
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    c = np.array([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ], dtype=np.float64)
    idx = np.array([
        [4, 5, 6], [4, 6, 7],  # +Z
        [0, 2, 1], [0, 3, 2],  # -Z
        [0, 1, 5], [0, 5, 4],  # -Y
        [2, 3, 7], [2, 7, 6],  # +Y
        [0, 4, 7], [0, 7, 3],  # -X
        [1, 2, 6], [1, 6, 5],  # +X
    ], dtype=np.int32)
    return c[idx]


def _pipe_triangles(r_out=1.0, r_in=0.5, depth=2.0, segs=48):
    """Outward-oriented watertight hollow cylinder triangles for exact section/clearance tests."""
    hz = depth * 0.5
    tris = []
    for i in range(segs):
        a0 = 2.0 * math.pi * i / segs
        a1 = 2.0 * math.pi * ((i + 1) % segs) / segs
        ob0 = [r_out * math.cos(a0), r_out * math.sin(a0), -hz]
        ob1 = [r_out * math.cos(a1), r_out * math.sin(a1), -hz]
        ot0 = [r_out * math.cos(a0), r_out * math.sin(a0), hz]
        ot1 = [r_out * math.cos(a1), r_out * math.sin(a1), hz]
        ib0 = [r_in * math.cos(a0), r_in * math.sin(a0), -hz]
        ib1 = [r_in * math.cos(a1), r_in * math.sin(a1), -hz]
        it0 = [r_in * math.cos(a0), r_in * math.sin(a0), hz]
        it1 = [r_in * math.cos(a1), r_in * math.sin(a1), hz]
        # Outer wall (+radial)
        tris.extend([[ob0, ob1, ot1], [ob0, ot1, ot0]])
        # Inner wall (-radial)
        tris.extend([[ib1, ib0, it0], [ib1, it0, it1]])
        # Top cap (+Z)
        tris.extend([[ot0, ot1, it1], [ot0, it1, it0]])
        # Bottom cap (-Z)
        tris.extend([[ib0, ib1, ob1], [ib0, ob1, ob0]])
    return np.asarray(tris, dtype=np.float64)


def _default_face_sel(**extra):
    base = {
        'normal': None, 'normal_angle': math.pi / 6, 'material_index': None,
        'face_set': None, 'area_min': 0, 'area_max': 10000000000,
        'preset': None, 'coord_axis': None, 'coord_min': None, 'coord_max': None,
    }
    base.update(extra)
    return base


def _default_edge_sel(**extra):
    base = {
        'angle_min': 0, 'angle_max': math.pi, 'boundary': 'ANY',
        'sharp': None, 'preset': None, 'between_faces': None,
    }
    base.update(extra)
    return base


class SemanticSelectorTests(unittest.TestCase):
    def test_all_face_presets_on_box(self):
        mesh = _box_mesh()
        expected = {
            'TOP': [0], 'BOTTOM': [1], 'FRONT': [2], 'BACK': [3], 'LEFT': [4], 'RIGHT': [5],
            'SIDES': [2, 3, 4, 5],
            'MAX_Z': [0], 'MIN_Z': [1], 'MAX_X': [5], 'MIN_X': [4], 'MAX_Y': [3], 'MIN_Y': [2],
        }
        for preset, want in expected.items():
            with self.subTest(preset=preset):
                got = [f.index for f in action_selectors.select_faces(mesh, _default_face_sel(preset=preset))]
                self.assertEqual(got, want)

    def test_coord_axis_ranges_and_slabs(self):
        mesh = _box_mesh(sx=2.0, sy=2.0, sz=4.0, offset=(0.0, 0.0, 2.0))  # Z in [0, 4]
        self.assertEqual([f.index for f in action_selectors.select_faces(mesh, _default_face_sel(coord_axis='Z', coord_min=3.5))], [0])
        self.assertEqual([f.index for f in action_selectors.select_faces(mesh, _default_face_sel(coord_axis='Z', coord_max=0.5))], [1])
        self.assertEqual(
            [f.index for f in action_selectors.select_faces(mesh, _default_face_sel(coord_axis='Z', coord_min=1.0, coord_max=3.0))],
            [2, 3, 4, 5],
        )
        self.assertEqual([f.index for f in action_selectors.select_faces(mesh, _default_face_sel(coord_axis='X', coord_min=0.5))], [5])

    def test_scale_invariant_bound_epsilon(self):
        for scale in (0.001, 2.0, 1000.0):
            with self.subTest(scale=scale):
                mesh = _box_mesh(scale, scale, scale, offset=(scale * 10.0, 0.0, scale * 5.0))
                self.assertEqual([f.index for f in action_selectors.select_faces(mesh, _default_face_sel(preset='MAX_Z'))], [0])
                self.assertEqual([f.index for f in action_selectors.select_faces(mesh, _default_face_sel(preset='MIN_Z'))], [1])
                self.assertEqual([e.index for e in action_selectors.select_edges(mesh, _default_edge_sel(preset='TOP_RIM'))], [4, 5, 6, 7])

    def test_edge_presets_and_between_faces(self):
        box = _box_mesh()
        self.assertEqual([e.index for e in action_selectors.select_edges(box, _default_edge_sel(preset='VERTICAL'))], [8, 9, 10, 11])
        self.assertEqual([e.index for e in action_selectors.select_edges(box, _default_edge_sel(preset='HORIZONTAL'))], [0, 1, 2, 3, 4, 5, 6, 7])
        self.assertEqual([e.index for e in action_selectors.select_edges(box, _default_edge_sel(preset='TOP_RIM'))], [4, 5, 6, 7])
        self.assertEqual([e.index for e in action_selectors.select_edges(box, _default_edge_sel(preset='BOTTOM_RIM'))], [0, 1, 2, 3])
        self.assertEqual(
            [e.index for e in action_selectors.select_edges(box, _default_edge_sel(
                between_faces=[_default_face_sel(preset='TOP'), _default_face_sel(preset='SIDES')]))],
            [4, 5, 6, 7],
        )
        # Outer rim on hollow pipe selects outer perimeter edges only (2 * segs), excluding inner bore edges.
        pipe = _pipe_mesh(r_out=1.0, r_in=0.5, depth=2.0, segs=16)
        outer = action_selectors.select_edges(pipe, _default_edge_sel(preset='OUTER_RIM'))
        self.assertEqual(len(outer), 32)
        for e in outer:
            for v in e.verts:
                r = math.hypot(v.co[0], v.co[1])
                self.assertAlmostEqual(r, 1.0, places=5)

    def test_empty_selection_refuses_and_validation_catches_invalid_combos(self):
        mesh = _box_mesh()
        with self.assertRaises(RefusalError):
            action_selectors.select_faces(mesh, _default_face_sel(coord_axis='Z', coord_min=10.0))
        with self.assertRaises(RefusalError):
            action_selectors.select_edges(mesh, _default_edge_sel(
                between_faces=[_default_face_sel(preset='TOP'), _default_face_sel(preset='BOTTOM')]))
        for bad in (
            _default_face_sel(coord_min=1.0),
            _default_face_sel(coord_axis='Z'),
            _default_face_sel(coord_axis='Z', coord_min=2.0, coord_max=1.0),
        ):
            with self.assertRaises(ValueError):
                action_selectors.validate_face_selector(bad)


class SpatialPlacementAndInspectionTests(unittest.TestCase):
    def test_object_align_validation_and_delta_math(self):
        op = action_catalog.validate_operation({
            'kind': 'object_align', 'target': '$top',
            'parameters': {'mode': 'on', 'reference': '$base', 'gap': 0.05, 'align_x': 'center', 'align_y': 'max'},
        })
        self.assertEqual(op['parameters']['mode'], 'ON')
        self.assertEqual(op['parameters']['align_x'], 'CENTER')
        self.assertEqual(op['parameters']['align_y'], 'MAX')
        self.assertEqual(action_catalog.affected_references(op), ('$top', '$base'))
        delta = action_spatial.compute_align_delta(
            [1.0, 1.0, 0.0], [3.0, 3.0, 2.0], op['parameters'],
            ref_min=[0.0, 0.0, 0.0], ref_max=[10.0, 10.0, 4.0],
        )
        # X: ref_center(5) - target_center(2) = 3; Y: ref_max(10) - target_max(3) = 7; Z: ref_max(4)+0.05 - target_min(0) = 4.05
        self.assertAlmostEqual(delta[0], 3.0, places=6)
        self.assertAlmostEqual(delta[1], 7.0, places=6)
        self.assertAlmostEqual(delta[2], 4.05, places=6)

        op_val = action_catalog.validate_operation({
            'kind': 'object_align', 'target': '$box',
            'parameters': {'mode': 'min', 'axis': 'z', 'value': 0.0},
        })
        self.assertEqual(action_spatial.compute_align_delta([0, 0, -1.5], [2, 2, 0.5], op_val['parameters']), [0.0, 0.0, 1.5])

        for bad_params in (
            {'mode': 'ON'},  # missing reference
            {'mode': 'ON', 'reference': '$a', 'value': 1.0},
            {'mode': 'MIN', 'axis': 'Z'},  # neither reference nor value
            {'mode': 'MIN', 'axis': 'Z', 'reference': '$a', 'value': 1.0},  # both
            {'mode': 'MIN', 'reference': '$a'},  # missing axis
            {'mode': 'MIN', 'axis': 'X', 'reference': '$self'},  # self-reference
            {'mode': 'MIN', 'axis': 'X', 'value': 0.0, 'align_x': 'CENTER'},
        ):
            with self.subTest(bad_params=bad_params), self.assertRaises(ValueError):
                action_catalog.validate_operation({'kind': 'object_align', 'target': '$self', 'parameters': bad_params})

    def test_mesh_section_exact_and_coplanar_no_double_count(self):
        cube = _box_triangles((-1, -1, -1), (1, 1, 1))
        # Mid-plane slice at Z=0
        mid = action_spatial.mesh_section_triangles(cube, axis='Z', coord=0.0)
        self.assertEqual(mid['loop_count'], 1)
        self.assertAlmostEqual(mid['area'], 4.0, places=5)
        self.assertAlmostEqual(mid['perimeter'], 8.0, places=5)
        self.assertEqual(mid['size'], [2.0, 2.0])

        # Exact coplanar top face at Z=1.0: half-open slicing must NOT double-count!
        top = action_spatial.mesh_section_triangles(cube, axis='Z', coord=1.0)
        self.assertEqual(top['loop_count'], 1)
        self.assertAlmostEqual(top['area'], 4.0, places=5)
        self.assertAlmostEqual(top['perimeter'], 8.0, places=5)

        # Off-mesh slice
        empty = action_spatial.mesh_section_triangles(cube, axis='Z', coord=5.0)
        self.assertEqual(empty['loop_count'], 0)
        self.assertEqual(empty['area'], 0.0)

        # X and Y slices
        sx = action_spatial.mesh_section_triangles(cube, axis='X', coord=0.0)
        self.assertAlmostEqual(sx['area'], 4.0, places=5)
        sy = action_spatial.mesh_section_triangles(cube, axis='Y', coord=0.0)
        self.assertAlmostEqual(sy['area'], 4.0, places=5)

        # Hollow pipe section: exact ring area pi*(R_out^2 - R_in^2) with 2 loops (outer + inner hole)
        pipe = _pipe_triangles(r_out=1.0, r_in=0.5, depth=2.0, segs=64)
        psec = action_spatial.mesh_section_triangles(pipe, axis='Z', coord=0.0)
        self.assertEqual(psec['loop_count'], 2)
        expected_area = 64 * 0.5 * math.sin(2.0 * math.pi / 64) * (1.0**2 - 0.5**2)
        self.assertAlmostEqual(psec['area'], expected_area, places=4)

    def test_mesh_clearance_separated_flush_intersecting_and_contained(self):
        a = _box_triangles((0, 0, 0), (2, 2, 2))
        # Separated along X by 1.5
        b_sep = _box_triangles((3.5, 0, 0), (5.5, 2, 2))
        r_sep = action_spatial.mesh_clearance_triangles(a, b_sep)
        self.assertAlmostEqual(r_sep['min_distance'], 1.5, places=5)
        self.assertAlmostEqual(r_sep['aabb_gap'], 1.5, places=5)
        self.assertFalse(r_sep['intersecting'])
        self.assertIsNone(r_sep['contained'])

        # Flush stacked on top (Z=2): min_distance=0, touching=True, intersecting=False
        b_flush = _box_triangles((0, 0, 2), (2, 2, 4))
        r_flush = action_spatial.mesh_clearance_triangles(a, b_flush)
        self.assertAlmostEqual(r_flush['min_distance'], 0.0, places=5)
        self.assertTrue(r_flush['touching'])
        self.assertFalse(r_flush['intersecting'])

        # Overlapping volume
        b_ov = _box_triangles((1, 0, 0), (3, 2, 2))
        r_ov = action_spatial.mesh_clearance_triangles(a, b_ov)
        self.assertEqual(r_ov['min_distance'], 0.0)
        self.assertTrue(r_ov['intersecting'])

        # Strict containment: small box fully inside large box (disjoint surfaces!)
        b_in = _box_triangles((0.5, 0.5, 0.5), (1.5, 1.5, 1.5))
        r_in = action_spatial.mesh_clearance_triangles(a, b_in)
        self.assertTrue(r_in['intersecting'])
        self.assertEqual(r_in['contained'], 'B_IN_A')
        self.assertAlmostEqual(r_in['surface_distance'], 0.5, places=5)
        self.assertEqual(r_in['min_distance'], 0.0)

        r_rev = action_spatial.mesh_clearance_triangles(b_in, a)
        self.assertTrue(r_rev['intersecting'])
        self.assertEqual(r_rev['contained'], 'A_IN_B')

    def test_spatial_verification_checks_and_references(self):
        c1 = validation_spec.validate_check({
            'kind': 'mesh_section', 'target': '$pipe', 'axis': 'Z', 'coord': 0.0,
            'expected_area': 2.35, 'expected_loops': 2,
        })
        self.assertEqual(validation_spec.check_references(c1), ('$pipe',))
        c2 = validation_spec.validate_check({
            'kind': 'mesh_clearance', 'target': '$a', 'other': {'object': '$b'},
            'min_gap': 0.01, 'allow_intersecting': False,
        })
        self.assertEqual(c2['other'], '$b')
        self.assertEqual(validation_spec.check_references(c2), ('$a', '$b'))


class BooleanSpecAndBatchingTests(unittest.TestCase):
    def test_mesh_boolean_validation_and_defaults(self):
        op = action_catalog.validate_operation({
            'kind': 'mesh_boolean', 'target': '$plate',
            'parameters': {'cutters': ['$h1', '$h2', '$h3']},
        })
        p = op['parameters']
        self.assertEqual(p['operation'], 'DIFFERENCE')
        self.assertIsNone(p['solver'])
        self.assertFalse(p['cleanup_coplanar'])
        self.assertTrue(p['strict_manifold'])
        self.assertEqual(action_catalog.affected_references(op), ('$plate', '$h1', '$h2', '$h3'))

        for bad in (
            {},  # neither cutter nor cutters
            {'cutter': '$h1', 'cutters': ['$h2']},  # both
            {'cutters': []},  # empty list
            {'cutter': '$plate'},  # self cutter
            {'cutters': [f'$h{i}' for i in range(17)]},  # > 16
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                action_catalog.validate_operation({'kind': 'mesh_boolean', 'target': '$plate', 'parameters': bad})

    def test_disjoint_cutter_batching(self):
        # 5 flange holes spaced on a circle -> all pairwise disjoint -> 1 batch!
        disjoint = [((i * 2.0, 0, -1), (i * 2.0 + 0.5, 0.5, 1)) for i in range(5)]
        self.assertEqual(action_boolean_spec.group_disjoint_cutters(disjoint, 'DIFFERENCE'), [[0, 1, 2, 3, 4]])
        self.assertEqual(action_boolean_spec.group_disjoint_cutters(disjoint, 'UNION'), [[0, 1, 2, 3, 4]])
        # INTERSECT is never batched
        self.assertEqual(action_boolean_spec.group_disjoint_cutters(disjoint, 'INTERSECT'), [[0], [1], [2], [3], [4]])
        # 2 overlapping + 1 disjoint -> 2 batches
        mixed = [((0, 0, 0), (2, 2, 2)), ((1, 0, 0), (3, 2, 2)), ((10, 0, 0), (12, 2, 2))]
        batches = action_boolean_spec.group_disjoint_cutters(mixed, 'DIFFERENCE')
        self.assertEqual(batches, [[0, 2], [1]])


class ErgonomicsPipeAndPatternTests(unittest.TestCase):
    def test_bare_string_face_and_edge_selector_shortcuts(self):
        op_face = action_catalog.validate_operation({
            'kind': 'mesh_extrude', 'target': '$box',
            'parameters': {'face_selector': 'top', 'translation': [0, 0, 1]},
        })
        self.assertEqual(op_face['parameters']['face_selector']['preset'], 'TOP')

        op_gt = action_catalog.validate_operation({
            'kind': 'mesh_extrude', 'target': '$box',
            'parameters': {'face_selector': 'z>0.5', 'translation': [0, 0, 0.5]},
        })
        self.assertEqual(op_gt['parameters']['face_selector']['coord_axis'], 'Z')
        self.assertAlmostEqual(op_gt['parameters']['face_selector']['coord_min'], 0.5)
        self.assertIsNone(op_gt['parameters']['face_selector']['coord_max'])

        op_slab = action_catalog.validate_operation({
            'kind': 'mesh_inset', 'target': '$box',
            'parameters': {'face_selector': '0.2<=z<=0.8', 'thickness': 0.1},
        })
        fs = op_slab['parameters']['face_selector']
        self.assertEqual((fs['coord_axis'], fs['coord_min'], fs['coord_max']), ('Z', 0.2, 0.8))

        op_edge = action_catalog.validate_operation({
            'kind': 'mesh_bevel', 'target': '$box',
            'parameters': {'edge_selector': 'top_rim', 'offset': 0.05, 'segs': 3},
        })
        self.assertEqual(op_edge['parameters']['edge_selector']['preset'], 'TOP_RIM')
        self.assertAlmostEqual(op_edge['parameters']['offset'], 0.05)
        self.assertEqual(op_edge['parameters']['segments'], 3)

        op_sharp = action_catalog.validate_operation({
            'kind': 'mesh_bevel', 'target': '$box',
            'parameters': {'edge_selector': 'sharp:45', 'offset': 0.02},
        })
        self.assertAlmostEqual(op_sharp['parameters']['edge_selector']['angle_min'], math.radians(45.0), places=6)

        op_between = action_catalog.validate_operation({
            'kind': 'mesh_bevel', 'target': '$box',
            'parameters': {'edge_selector': {'between_faces': ['top', 'sides']}, 'offset': 0.02},
        })
        pair = op_between['parameters']['edge_selector']['between_faces']
        self.assertEqual((pair[0]['preset'], pair[1]['preset']), ('TOP', 'SIDES'))

    def test_forgiving_aliases_and_strict_conflict_or_unknown_refusal(self):
        # Aliases work on primitives, transforms, modifiers, programs and recipes
        cyl = action_catalog.validate_operation({
            'kind': 'create_primitive', 'target': None,
            'parameters': {'primitive': 'CYLINDER', 'alias': 'col', 'r': 0.4, 'h': 3.0, 'segs': 24, 'pos': [1, 2, 0]},
        })
        self.assertEqual(cyl['parameters']['radius'], 0.4)
        self.assertEqual(cyl['parameters']['depth'], 3.0)
        self.assertEqual(cyl['parameters']['segments'], 24)
        self.assertEqual(cyl['parameters']['location'], [1, 2, 0])

        mod = action_catalog.validate_operation({
            'kind': 'modifier_add', 'target': '$col',
            'parameters': {'name': 'B', 'type': 'BEVEL', 'settings': {'w': 0.05, 'segs': 2}},
        })
        self.assertEqual(mod['parameters']['settings'], {'width': 0.05, 'segments': 2})

        sol = action_catalog.validate_operation({
            'kind': 'modifier_add', 'target': '$col',
            'parameters': {'name': 'S', 'type': 'SOLIDIFY', 'settings': {'t': 0.1}},
        })
        self.assertEqual(sol['parameters']['settings'], {'thickness': 0.1})

        # Full program validation accepts aliases & bare string selectors seamlessly
        prog = program_spec.validate_program({
            'mode': 'APPLY',
            'operations': [
                {'kind': 'create_primitive', 'target': None,
                 'parameters': {'primitive': 'CYLINDER', 'alias': 'c', 'r': 1.0, 'h': 2.0}},
                {'kind': 'mesh_bevel', 'target': '$c',
                 'parameters': {'edge_selector': 'top_rim', 'offset': 0.05, 'segs': 2}},
            ],
        })
        self.assertEqual(prog['operations'][0]['parameters']['radius'], 1.0)
        self.assertEqual(prog['operations'][1]['parameters']['edge_selector']['preset'], 'TOP_RIM')

        # Recipe parameters accept forgiving aliases
        rec = action_recipes.validate_parameters('bevel-and-shade', {'w': 0.03, 'segs': 3})
        self.assertEqual(rec['width'], 0.03)
        self.assertEqual(rec['segments'], 3)

        # Conflicting alias + canonical field MUST refuse
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                'kind': 'create_primitive', 'target': None,
                'parameters': {'primitive': 'CYLINDER', 'r': 0.4, 'radius': 0.5},
            })
        # Inapplicable alias (r on CUBE) MUST refuse
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                'kind': 'create_primitive', 'target': None,
                'parameters': {'primitive': 'CUBE', 'r': 1.0},
            })
        # Genuinely unknown key MUST refuse
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                'kind': 'create_primitive', 'target': None,
                'parameters': {'primitive': 'CUBE', 'not_a_field': 1},
            })
        # Malformed shortcuts MUST refuse
        for bad_sel in ('', 'unknown_preset', 'z>nan', 'sharp:250'):
            with self.subTest(bad_sel=bad_sel), self.assertRaises(ValueError):
                action_ergonomics.canonicalize_face_selector(bad_sel) if 'sharp' not in bad_sel else action_ergonomics.canonicalize_edge_selector(bad_sel)

    def test_pipe_and_pattern_validation_and_work_estimates(self):
        pipe = action_catalog.validate_operation({
            'kind': 'create_primitive', 'target': None,
            'parameters': {'primitive': 'PIPE', 'alias': 'p', 'outer_radius': 1.0, 'inner_radius': 0.7, 'h': 2.5, 'segs': 32},
        })
        self.assertEqual(pipe['parameters']['depth'], 2.5)
        self.assertEqual(pipe['parameters']['segments'], 32)
        work = action_catalog.estimated_work(pipe)
        self.assertEqual(work['vertices'], 128)
        self.assertEqual(work['faces'], 128)

        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                'kind': 'create_primitive', 'target': None,
                'parameters': {'primitive': 'PIPE', 'outer_radius': 0.5, 'inner_radius': 0.5},
            })

        pl = action_catalog.validate_operation({
            'kind': 'pattern_linear', 'target': '$p',
            'parameters': {'count': 4, 'offset': [1.0, 0.0, 0.0]},
        })
        self.assertEqual(action_catalog.estimated_work(pl, {'vertices': 8, 'faces': 6})['faces'], 24)
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                'kind': 'pattern_linear', 'target': '$p',
                'parameters': {'count': 3, 'offset': [0, 0, 0]},
            })

        pr = action_catalog.validate_operation({
            'kind': 'pattern_radial', 'target': '$p',
            'parameters': {'count': 6, 'axis': 'z', 'center': [0, 0, 0]},
        })
        self.assertEqual(pr['parameters']['axis'], 'Z')
        self.assertEqual(action_catalog.estimated_work(pr, {'vertices': 8, 'faces': 6})['vertices'], 48)


class IncrementalTurnContextDeltaTests(unittest.TestCase):
    def setUp(self):
        queries.invalidate()
        change_feed.clear()
        turn_context_delta.clear()
        self.addCleanup(change_feed.clear)
        self.addCleanup(turn_context_delta.clear)

    def _prepare(self, window, chat_id, message="", *, native_id=None, rebased=False):
        return turn_context.prepare(
            window, chat_id, clock=Clock(0.0), message=message, native_id=native_id, rebased=rebased,
        )

    def test_delta_context_lifecycle_and_token_savings_on_50_object_scene(self):
        objs = [object_id(FakeObject(100 + i, f"Part_{i:02d}", mesh=True)) for i in range(50)]
        for i, o in enumerate(objs):
            o.location = (float(i), 0.0, 0.0)
        win = make_window(objs, active=objs[0], selected=[objs[0]])

        # Turn 0 (no native_id yet): emits full observation, no delta flag
        t0 = self._prepare(win, "chat-50", message="Inspect Part_00")
        self.assertNotIn("delta", t0.observation)
        self.assertIn("revision_note", t0.observation)
        self.assertEqual(len(t0.observation["objects"]), 9)  # active + 8 fill rows
        full_bytes_50 = len(json.dumps(t0.observation, separators=(",", ":")))

        # Before commit(), Turn 1 still sees no prior snapshot -> emits full
        t_uncommitted = self._prepare(win, "chat-50", message="Again", native_id="sess-1")
        self.assertNotIn("delta", t_uncommitted.observation)

        t0.commit(native_id="sess-1")

        # Turn 1 continuing same native_id: unchanged scene -> delta with only active object!
        t1 = self._prepare(win, "chat-50", message="Now move Part_00 up", native_id="sess-1")
        self.assertTrue(t1.observation["delta"])
        self.assertEqual(t1.observation["unchanged_count"], 49)
        self.assertEqual(t1.observation["unchanged_summary"], "unchanged: 49 objects")
        self.assertEqual([e["name"] for e in t1.observation["objects"]], ["Part_00"])
        self.assertNotIn("revision_note", t1.observation)
        delta_bytes_50 = len(json.dumps(t1.observation, separators=(",", ":")))
        savings_50 = 1.0 - (delta_bytes_50 / full_bytes_50)
        self.assertGreater(savings_50, 0.45)
        t1.commit(native_id="sess-1")

        # Turn 2: modify Part_35, add Part_New, remove Part_12, mention Part_42 (read-only question!)
        objs[35].location = (35.0, 5.0, 2.0)
        objs.pop(12)
        new_obj = object_id(FakeObject(999, "Part_New", mesh=True))
        new_obj.location = (0.0, 0.0, 5.0)
        objs.append(new_obj)
        win2 = make_window(objs, active=objs[0], selected=[objs[0]])
        t2 = self._prepare(win2, "chat-50", message="What is the size of Part_42?", native_id="sess-1")
        self.assertTrue(t2.observation["delta"])
        by_name = {e["name"]: e for e in t2.observation["objects"]}
        self.assertIn("Part_00", by_name)
        self.assertTrue(by_name["Part_42"]["mentioned"])
        self.assertIn("object_revision", by_name["Part_42"])
        self.assertTrue(by_name["Part_35"]["modified"])
        self.assertIn("object_revision", by_name["Part_35"])
        self.assertTrue(by_name["Part_New"]["added"])
        self.assertEqual([r["name"] for r in t2.observation["removed_objects"]], ["Part_12"])
        self.assertTrue(t2.observation["removed_objects"][0]["handle"].startswith("scn:"))
        self.assertEqual(t2.observation["unchanged_summary"], "unchanged: 46 objects")
        t2.commit(native_id="sess-1")

        # Rebased turn MUST emit full context
        t_rebase = self._prepare(win2, "chat-50", message="Continue", native_id="sess-1", rebased=True)
        self.assertNotIn("delta", t_rebase.observation)
        self.assertIn("revision_note", t_rebase.observation)

        # New native_id MUST emit full context
        t_new_sess = self._prepare(win2, "chat-50", message="Continue", native_id="sess-2")
        self.assertNotIn("delta", t_new_sess.observation)

        # Epoch change MUST emit full context
        with mock.patch.object(queries, "document_epoch", return_value=str(queries.document_epoch()) + "-next"):
            t_epoch = self._prepare(win2, "chat-50", message="Continue", native_id="sess-1")
        self.assertNotIn("delta", t_epoch.observation)

        # Legacy call (native_id=None) ALWAYS emits full context
        t_legacy = self._prepare(win2, "chat-50", message="Legacy", native_id=None)
        self.assertNotIn("delta", t_legacy.observation)

    def test_delta_savings_on_25_object_scene_and_small_scene_full(self):
        # 25-object scene: Turn 0 lists all 25; Turn 1 delta lists only active -> > 70% byte reduction!
        objs25 = [object_id(FakeObject(200 + i, f"Item_{i:02d}", mesh=True)) for i in range(25)]
        for i, o in enumerate(objs25):
            o.location = (float(i), 0.0, 0.0)
        win25 = make_window(objs25, active=objs25[0], selected=[objs25[0]])
        t0 = self._prepare(win25, "chat-25")
        self.assertEqual(len(t0.observation["objects"]), 25)
        t0.commit(native_id="sess-25")
        t1 = self._prepare(win25, "chat-25", native_id="sess-25")
        self.assertTrue(t1.observation["delta"])
        self.assertEqual(len(t1.observation["objects"]), 1)
        b0 = len(json.dumps(t0.observation, separators=(",", ":")))
        b1 = len(json.dumps(t1.observation, separators=(",", ":")))
        self.assertGreater(1.0 - (b1 / b0), 0.70)

        # Small scene (< 8 objects) ALWAYS emits full context even on continuing turns
        small = [object_id(FakeObject(300 + i, f"Small_{i}", mesh=True)) for i in range(5)]
        win_s = make_window(small, active=small[0], selected=[small[0]])
        ts0 = self._prepare(win_s, "chat-small")
        ts0.commit(native_id="sess-small")
        ts1 = self._prepare(win_s, "chat-small", native_id="sess-small")
        self.assertNotIn("delta", ts1.observation)
        self.assertEqual(len(ts1.observation["objects"]), 5)

    def test_w2a_audit_regressions_align_spatial_selectors_ergonomics_and_delta(self):
        from types import SimpleNamespace
        from angelo_agent import (
            action_ergonomics,
            derived_checks,
            program_frames,
            turn_context_delta,
            validation_spec,
        )
        from angelo_agent.action_catalog import resource_dependencies, validate_operation
        obj_h = "scn:" + "a" * 32 + ":1"
        other_h = "scn:" + "a" * 32 + ":2"

        # 1. object_align mutates transforms AND registers location in unkeyed_writes
        align_op = validate_operation({
            "kind": "object_align", "target": obj_h, "parameters": {"axis": "Z", "mode": "MIN", "value": 0.0},
        })
        self.assertIn("transforms", resource_dependencies(align_op)["mutates"])
        self.assertIn((obj_h, "location"), program_frames.unkeyed_writes(align_op))

        # 2. Predicate-free spatial checks are rejected by check_defaults.complete / validation_spec
        with self.assertRaises(ValueError):
            validation_spec.validate_check({"kind": "mesh_section", "target": obj_h, "axis": "Z", "coord": 0.0})
        with self.assertRaises(ValueError):
            validation_spec.validate_check({
                "kind": "mesh_clearance", "target": obj_h, "other": other_h, "allow_intersecting": True,
            })

        # 3. Strict vs inclusive selector inequalities & sharp vs marked_sharp
        gt = action_ergonomics.canonicalize_face_selector("z>0.5")
        ge = action_ergonomics.canonicalize_face_selector("z>=0.5")
        lt = action_ergonomics.canonicalize_face_selector("z<0.5")
        slab = action_ergonomics.canonicalize_face_selector("0<z<1")
        self.assertTrue(gt.get("coord_min_exclusive"))
        self.assertFalse(ge.get("coord_min_exclusive", False))
        self.assertTrue(lt.get("coord_max_exclusive"))
        self.assertTrue(slab.get("coord_min_exclusive") and slab.get("coord_max_exclusive"))
        sharp = action_ergonomics.canonicalize_edge_selector("sharp")
        marked = action_ergonomics.canonicalize_edge_selector("marked_sharp")
        self.assertAlmostEqual(sharp["angle_min"], math.radians(30.0), places=5)
        self.assertTrue(marked["sharp"])

        # 4. ColorRamp dict stop validation rejects conflicting pos+position or extra keys
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "shader_nodes", "target": obj_h, "parameters": {
                    "nodes": [
                        {"id": "r", "type": "VAL_TO_RGB", "settings": {"stops": [
                            {"pos": 0.1, "position": 0.2, "color": [0, 0, 0, 1]},
                            {"pos": 1.0, "color": [1, 1, 1, 1]},
                        ]}},
                        {"id": "e", "type": "EMISSION"},
                        {"id": "o", "type": "OUTPUT_MATERIAL"},
                    ],
                    "links": [
                        {"from_node": "r", "from_socket": "Color", "to_node": "e", "to_socket": "Color"},
                        {"from_node": "e", "from_socket": "Emission", "to_node": "o", "to_socket": "Surface"},
                    ],
                },
            })

        # 5. pattern_linear / pattern_radial are in derived_checks._MESH_EDITS and accept angle=2*pi
        self.assertIn("pattern_linear", derived_checks._MESH_EDITS)
        self.assertIn("pattern_radial", derived_checks._MESH_EDITS)
        rad = validate_operation({
            "kind": "pattern_radial", "target": obj_h, "parameters": {"count": 4, "axis": "Z", "angle": 2.0 * math.pi},
        })
        self.assertAlmostEqual(rad["parameters"]["angle"], 2.0 * math.pi, places=5)

        # 6. Delta context: no None wildcard, failed delivery doesn't commit, 40 selected don't crowd out modified,
        # quaternion rotation detected, removed_objects budgeted <= 16384, ContextLost expands to full
        objs = [object_id(FakeObject(500 + i, f"Obj_{i:02d}", mesh=True)) for i in range(60)]
        for i, o in enumerate(objs):
            o.location = (float(i), 0.0, 0.0)
            o.rotation_mode = "QUATERNION"
            o.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        win = make_window(objs, active=objs[0], selected=objs[:40])

        # Turn 0 with native_id=None committed as None MUST NOT wildcard-match "sess-q"
        t_none = self._prepare(win, "chat-q", message="Init")
        t_none.commit()  # native_id=None
        t_wild = self._prepare(win, "chat-q", message="Next", native_id="sess-q")
        self.assertNotIn("delta", t_wild.observation)

        # Failed delivery (accepted=False) must NOT commit snapshot
        ctrl = SimpleNamespace(state={"id": "chat-q"}, _pending_turn=t_wild)
        turn_context_delta.finish_delivery(ctrl, accepted=False, native_id="sess-q", compacted=False)
        t_retry = self._prepare(win, "chat-q", message="Retry", native_id="sess-q")
        self.assertNotIn("delta", t_retry.observation)

        # Accepted delivery commits with exact native_id
        ctrl._pending_turn = t_retry
        turn_context_delta.finish_delivery(ctrl, accepted=True, native_id="sess-q", compacted=False)

        # Quaternion rotation edit on Obj_55 while 40 other objects are selected: Obj_55 MUST appear in delta!
        objs[55].rotation_quaternion = (0.7071, 0.0, 0.0, 0.7071)
        t_rot = self._prepare(win, "chat-q", message="Check scene", native_id="sess-q")
        self.assertTrue(t_rot.observation["delta"])
        by_name = {e["name"]: e for e in t_rot.observation["objects"]}
        self.assertIn("Obj_55", by_name)
        self.assertTrue(by_name["Obj_55"]["modified"])

        # ensure_full_if_needed / expand_to_full expands delta to full without bpy
        ctrl._pending_turn = t_rot
        expanded = turn_context_delta.ensure_full_if_needed(t_rot.observation, True, ctrl)
        self.assertNotIn("delta", expanded)
        self.assertIn("revision_note", expanded)

        # removed_objects budget trim keeps observation <= 16384 chars
        obs_big = {"delta": True, "objects": [], "removed_objects": [
            {"handle": f"scn:ep:{i}", "name": f"Deleted_Object_Name_{i:04d}_" + "x" * 40} for i in range(400)
        ]}
        sz = turn_context_delta.trim_removed(obs_big, 16384, lambda d: len(json.dumps(d, separators=(",", ":"))))
        self.assertLessEqual(sz, 16384)
        self.assertGreater(obs_big.get("removed_objects_omitted", 0), 0)

        # Compaction resets delta snapshot
        ctrl._pending_turn = t_rot
        turn_context_delta.finish_delivery(ctrl, accepted=True, native_id="sess-q", compacted=True)
        t_post_compact = self._prepare(win, "chat-q", message="After compact", native_id="sess-q")
        self.assertNotIn("delta", t_post_compact.observation)


if __name__ == "__main__":
    unittest.main()
