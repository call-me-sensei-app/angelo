# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decals without Blender (doc/angelo/decals.rst): the projection, the library's art, the placement description,
the checks and the typed-operation declaration.

Covered: clipping is exact (areas, barycentric weights that rebuild every corner, UVs) on flat, tilted, folded and
curved surfaces of different sizes; the lift keeps every face its distance off its triangle, also over creases;
faces turned away are left out; ``coverage`` measures overhang; the art is drawn at any size with sane normals and
alpha; ``resolve`` finds items by id and by words; ``validate`` refuses the first wrong thing; the checks read the
facts; ``decal_place`` registers through ``wrapped_ops``. Surfaces and sizes vary on purpose so no rule fits one.
``test_blender_decals.py`` proves the objects, materials, verification, bake and speed in Blender.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import decal_art as art, decal_geometry as geo, decal_ops as ops, decal_spec as spec  # noqa: E402


def grid_surface(nx, ny, size=1.0, height=lambda x, y: 0.0):
    """Triangles of a (nx x ny) grid over [-size/2, size/2]^2 at z = height(x, y)."""
    xs, ys = np.linspace(-size / 2, size / 2, nx + 1), np.linspace(-size / 2, size / 2, ny + 1)
    tris = []
    for i in range(nx):
        for j in range(ny):
            a, b = (xs[i], ys[j]), (xs[i + 1], ys[j])
            c, d = (xs[i + 1], ys[j + 1]), (xs[i], ys[j + 1])
            p = [np.array((x, y, height(x, y))) for x, y in (a, b, c, d)]
            tris += [(p[0], p[1], p[2]), (p[0], p[2], p[3])]
    return np.array(tris)


def facing_box(center, normal, size, angle=0.0):
    return geo.box_matrix(np.asarray(center, float), geo.frame(center, normal, angle=angle), size)


def polygon_area_xy(patch, box):
    inverse = np.linalg.inv(box)
    local = patch.surface @ inverse[:3, :3].T + inverse[:3, 3]
    total = 0.0
    for start, count in zip(patch.loop_start, patch.loop_total):
        pts = local[patch.corner_vertex[start:start + count], :2]
        x, y = pts[:, 0], pts[:, 1]
        total += 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))
    return total


class Projection(unittest.TestCase):
    def test_a_decal_inside_a_flat_surface_covers_its_whole_footprint(self):
        for cells, width, height, angle in ((1, 0.3, 0.2, 0.0), (7, 0.25, 0.4, 0.7), (20, 0.05, 0.05, 2.0)):
            tris = grid_surface(cells, cells)
            box = facing_box((0.05, -0.02, 0.0), (0, 0, 1), (width, height, 0.1), angle)
            patch = geo.project(tris, box, 1e-4)
            self.assertAlmostEqual(patch.coverage, 1.0, places=6)
            self.assertAlmostEqual(polygon_area_xy(patch, box), 1.0, places=6)
            self.assertTrue(np.all((patch.uv >= -1e-9) & (patch.uv <= 1 + 1e-9)))

    def test_barycentric_weights_rebuild_every_corner_exactly(self):
        tris = grid_surface(5, 3, 2.0, lambda x, y: 0.3 * math.sin(2 * x) * math.cos(3 * y))
        box = facing_box((0.2, 0.1, 0.0), (0.1, -0.2, 1.0), (0.9, 0.6, 1.0), 0.4)
        patch = geo.project(tris, box, 0.0)
        corners = patch.surface[patch.corner_vertex]
        rebuilt = geo.interpolate(tris, np.repeat(patch.face_triangle, patch.loop_total), patch.corner_bary)
        np.testing.assert_allclose(rebuilt, corners, atol=1e-9)
        rebuilt = geo.interpolate(tris, patch.vertex_triangle, patch.vertex_bary)
        np.testing.assert_allclose(rebuilt, patch.surface, atol=1e-9)

    def test_overhang_is_measured(self):
        tris = grid_surface(4, 4)   # [-0.5, 0.5]^2
        for shift, expected in ((0.5, 0.5), (0.45, 0.625), (0.6, 0.25)):
            box = facing_box((shift, 0.0, 0.0), (0, 0, 1), (0.4, 0.4, 0.2))
            patch = geo.project(tris, box, 1e-4)
            self.assertAlmostEqual(patch.coverage, expected, places=6)

    def test_lift_keeps_each_face_off_its_triangle_also_over_a_crease(self):
        # A ridge folded 60 degrees along x = 0 and a smooth bump: every lifted face sits ``offset`` above its source.
        for surface in (grid_surface(6, 6, 1.0, lambda x, y: -abs(x) * math.tan(math.radians(30))),
                        grid_surface(12, 12, 1.0, lambda x, y: 0.2 * math.exp(-8 * (x * x + y * y)))):
            offset = 2e-3
            box = facing_box((0.0, 0.0, 0.1), (0, 0, 1), (0.6, 0.6, 0.6))
            patch = geo.project(surface, box, offset)
            for face, (start, count) in enumerate(zip(patch.loop_start, patch.loop_total)):
                tri = surface[patch.face_triangle[face]]
                normal = np.cross(tri[1] - tri[0], tri[2] - tri[0])
                normal /= np.linalg.norm(normal)
                for vertex in patch.corner_vertex[start:start + count]:
                    distance = (patch.positions[vertex] - tri[0]) @ normal
                    self.assertGreaterEqual(distance, offset * (1 - 1e-6))
                    self.assertLessEqual(distance, offset * 2.0 + 1e-9)

    def test_faces_turned_away_are_left_out(self):
        slab = grid_surface(2, 2)
        back = slab[:, ::-1].copy()          # The same squares facing down.
        back[..., 2] -= 0.01                 # A thin panel's underside, inside the box's depth.
        box = facing_box((0, 0, 0), (0, 0, 1), (0.5, 0.5, 0.2))
        patch = geo.project(np.concatenate((slab, back)), box, 1e-4)
        self.assertTrue(np.all(patch.face_triangle < len(slab)))
        self.assertAlmostEqual(patch.coverage, 1.0, places=6)
        steep = geo.project(slab, facing_box((0, 0, 0), (1, 0, 0.1), (0.5, 0.5, 0.2)), 1e-4)
        self.assertTrue(steep.empty)          # 84 degrees off: more than the default 80.

    def test_a_curved_wrap_follows_the_surface(self):
        radius = 0.5
        angles = np.linspace(-1.2, 1.2, 49)
        ring = [(radius * math.sin(a), -radius * math.cos(a)) for a in angles]   # Facing -Y around the axis Z.
        tris = []
        for (x0, y0), (x1, y1) in zip(ring, ring[1:]):
            for z0, z1 in ((-0.3, 0.3),):
                a, b, c, d = (x0, y0, z0), (x1, y1, z0), (x1, y1, z1), (x0, y0, z1)
                tris += [(a, b, c), (a, c, d)]
        tris = np.array(tris, dtype=float)
        box = facing_box((0.0, -radius, 0.0), (0, -1, 0), (0.6, 0.3, 0.4))
        patch = geo.project(tris, box, 1e-3)
        self.assertAlmostEqual(patch.coverage, 1.0, places=6)
        distance = np.hypot(patch.positions[:, 0], patch.positions[:, 1])
        # Corners clipped by the box's sides lie on a chord: up to its sagitta (1.6e-4 here) inside the circle.
        self.assertTrue(np.all(distance > radius + 0.8e-3) and np.all(distance < radius + 1.1e-3))

    def test_box_edges_through_host_vertices_make_valid_faces(self):
        # Box sides exactly on grid lines and corners exactly on grid vertices: Sutherland-Hodgman keeps a corner on
        # a plane and cuts there too, which must never leave a face repeating a vertex (an invalid mesh face).
        for cells, size, centre in ((4, (0.5, 0.5, 0.2), (0.0, 0.0, 0.0)), (8, (0.25, 0.5, 0.1), (0.125, 0.0, 0.0)),
                                    (2, (1.0, 1.0, 0.5), (0.0, 0.0, 0.0))):
            patch = geo.project(grid_surface(cells, cells), facing_box(centre, (0, 0, 1), size), 1e-4)
            for start, count in zip(patch.loop_start, patch.loop_total):
                ring = patch.corner_vertex[start:start + count]
                self.assertGreaterEqual(count, 3)
                self.assertEqual(len(set(ring.tolist())), count)
            self.assertAlmostEqual(patch.coverage, 1.0, places=6)
            self.assertEqual(int(patch.loop_total.sum()), len(patch.corner_vertex))
            self.assertEqual(len(patch.corner_bary), len(patch.corner_vertex))
            self.assertEqual(int(patch.corner_vertex.max()) + 1, len(patch.positions))

    def test_bounds_prefilter_gives_the_same_patch(self):
        tris = grid_surface(30, 30, 3.0, lambda x, y: 0.2 * math.sin(3 * x + y))
        bounds = (tris.min(axis=1), tris.max(axis=1))
        for centre, normal, size, angle in (((0.4, -0.3, 0.1), (0.1, 0.2, 1.0), (0.5, 0.3, 0.4), 0.3),
                                            ((-1.2, 1.1, 0.0), (0, 0, 1), (0.9, 0.9, 0.6), 1.2)):
            box = facing_box(centre, normal, size, angle)
            whole, quick = geo.project(tris, box, 1e-3), geo.project(tris, box, 1e-3, bounds=bounds)
            np.testing.assert_allclose(quick.positions, whole.positions)
            np.testing.assert_array_equal(quick.face_triangle, whole.face_triangle)
            np.testing.assert_array_equal(quick.vertex_triangle, whole.vertex_triangle)
            self.assertAlmostEqual(quick.coverage, whole.coverage)

    def test_nothing_in_the_box_is_an_empty_patch(self):
        patch = geo.project(grid_surface(2, 2), facing_box((5, 5, 0), (0, 0, 1), (0.1, 0.1, 0.1)), 1e-4)
        self.assertTrue(patch.empty)
        self.assertEqual(patch.coverage, 0.0)

    def test_frame_is_a_rotation_with_its_z_on_the_normal(self):
        for normal in ((0, 0, 1), (0, 0, -1), (1, 2, 3), (0.0, 1.0, 1e-9)):
            rotation = geo.frame(None, normal, angle=0.3)
            np.testing.assert_allclose(rotation.T @ rotation, np.eye(3), atol=1e-12)
            np.testing.assert_allclose(rotation[:, 2], np.asarray(normal) / np.linalg.norm(normal), atol=1e-12)
            self.assertAlmostEqual(np.linalg.det(rotation), 1.0)

    def test_default_lift_grows_with_the_host_and_has_a_floor(self):
        self.assertAlmostEqual(geo.default_offset((0.1, 0.1), 10.0), 2e-3)
        self.assertEqual(geo.default_offset((0.001, 0.001), 0.001), 1e-5)


class Art(unittest.TestCase):
    def test_every_item_draws_at_any_size(self):
        for item in spec.LIBRARY:
            for width, height in ((64, 64), (96, 37), (200, 25)):
                rgba = art.draw(item.id, width, height)
                self.assertEqual(rgba.shape, (height, width, 4), item.id)
                self.assertTrue(np.all(np.isfinite(rgba)) and rgba.min() >= 0.0 and rgba.max() <= 1.0, item.id)
                self.assertGreater(rgba[..., 3].max(), 0.5, item.id)   # Something is drawn.
                self.assertLess(rgba[..., 3].mean(), 0.999 if item.kind != "NORMAL" else 1.01, item.id)

    def test_normal_maps_are_unit_and_flat_away_from_relief(self):
        for item in [i for i in spec.LIBRARY if i.kind == "NORMAL"]:
            rgba = art.draw(item.id, 128, 64)
            n = rgba[..., :3] * 2 - 1
            np.testing.assert_allclose(np.linalg.norm(n, axis=-1), 1.0, atol=1e-6)
            self.assertTrue(np.all(n[..., 2] > 0.0), item.id)   # Never facing into the surface.
            self.assertGreater(np.abs(n[..., :2]).max(), 0.2, item.id)   # Some relief.

    def test_every_library_item_has_art_and_one_kind(self):
        drawn = set(art.NORMAL) | set(art.IMAGE) | set(art.MASK)
        self.assertEqual({item.id for item in spec.LIBRARY}, drawn)
        self.assertEqual(len(spec.BY_ID), len(spec.LIBRARY))
        for item in spec.LIBRARY:
            self.assertIn(item.kind, spec.KINDS)
            self.assertEqual(item.kind == "MATERIAL", bool(item.preset), item.id)


class Description(unittest.TestCase):
    def test_resolve_by_id_and_words(self):
        cases = {"rivet": "rivet", "warning sticker": "warning_sign", "panel lines": "panel_line",
                 "some rusty patches": "rust_patch", "high voltage label": "voltage_sign", "hex bolts": "bolt_hex",
                 "grime streaks running down": "grime_streaks", "air intake vents": "vent", "xyzzy": None,
                 "": None, "the": None}
        for text, expected in cases.items():
            found = spec.resolve(text)
            self.assertEqual(found.id if found else None, expected, text)

    def test_validate_fills_defaults_and_refuses_the_first_wrong_thing(self):
        full = spec.validate({"decal": "bolt", "size": 0.05})
        self.assertEqual(full["item"].id, "bolt_hex")
        self.assertEqual(full["size"], [0.05, 0.05])
        self.assertEqual(full["finish"], "HOST")
        for bad, words in (({"decal": "nothing like it"}, "no library decal"), ({"decal": "rivet", "size": [0, 1]},
                           "size"), ({"decal": "rivet", "towards": [0, 0, 0]}, "zero vector"),
                           ({"decal": "rivet", "material": "Steel"}, "material decals only"),
                           ({"decal": "rivet", "columns": 30, "rows": 30}, "more than"),
                           ({"decal": "rivet", "colour": 1}, "unknown key"),
                           ({"decal": "rivet", "opacity": 2}, "opacity")):
            with self.assertRaises(spec.Refused) as caught:
                spec.validate(bad)
            self.assertIn(words, str(caught.exception))

    def test_copies_are_centred_on_the_offset(self):
        full = spec.validate({"decal": "rivet", "columns": 3, "rows": 2, "spacing": [0.1, 0.2], "offset": [1, 2]})
        offsets = spec.copy_offsets(full, (0.05, 0.05))
        self.assertEqual(len(offsets), 6)
        np.testing.assert_allclose(np.mean(offsets, axis=0), (1, 2))
        self.assertAlmostEqual(offsets[1][0] - offsets[0][0], 0.1)


FACTS = {"name": "Decal", "item": "rivet", "host": "Hull", "layer": 0, "lift_m": 1e-4, "vertices": 9, "faces": 8,
         "coverage": 1.0, "lift_min": 0.99, "lift_max": 1.4, "normal_error_deg": 0.2, "same_layer_overlaps": []}


class Checks(unittest.TestCase):
    def test_a_good_decal_passes_every_check(self):
        self.assertTrue(all(c["passed"] for c in ops.decal_checks(FACTS)))

    def test_each_fault_fails_its_own_check(self):
        for change, failing in (({"faces": 0}, "decal_made"), ({"lift_min": -0.5}, "sits_on_surface"),
                                ({"lift_max": 9.0}, "sits_on_surface"), ({"normal_error_deg": 12.0}, "shading_matches"),
                                ({"coverage": 0.6}, "fully_on_surface"),
                                ({"same_layer_overlaps": ["Other"]}, "no_decal_fighting")):
            failed = [c["name"] for c in ops.decal_checks(dict(FACTS, **change)) if not c["passed"]]
            self.assertEqual(failed, [failing], change)

    def test_placement_checks_compare_the_host_and_count_the_decals(self):
        host = {"vertices": 8, "faces": 6, "loops": 24, "uv_maps": ["UVMap"], "materials": ["M"], "modifiers": []}
        after = {"host": dict(host), "decals": [FACTS, dict(FACTS, name="Decal.001")]}
        checks = ops.placement_checks({"columns": 2}, {"host": host, "decals": []}, after)
        self.assertTrue(all(c["passed"] for c in checks))
        after["host"] = dict(host, uv_maps=["UVMap", "Extra"])
        names = [c["name"] for c in ops.placement_checks({"columns": 2}, {"host": host}, after) if not c["passed"]]
        self.assertEqual(names, ["host_unchanged"])

    def test_operator_properties_map_to_the_description(self):
        full = spec.validate(ops.to_spec({"decal": "rust", "size": [0.0, 0.0], "finish": "AUTO"}))
        self.assertIsNone(full["at"])
        self.assertIsNone(full["size"])
        self.assertEqual(full["item"].preset, "RUST")


class Declaration(unittest.TestCase):
    def test_decal_place_registers_through_the_shared_pattern(self):
        from angelo_agent import wrapped_op_modules, wrapped_ops
        self.assertIn("decal_ops", wrapped_op_modules.MODULES)
        registered = wrapped_ops.register(ops.WRAPPED_OPS)   # Not a typed kind already.
        self.assertIn("decal_place", registered)
        self.assertEqual(set(ops.PARAMETERS["properties"]), set(ops.PARAMETERS_DEFAULTS))

    def test_the_bound_comes_from_a_measured_point_that_fits(self):
        """Break-it S6: each limit is a size measured on every platform whose p95 fit the shared turn budget there,
        with the other measure at its own limit (nothing extrapolated), and a larger one was over it on some platform."""
        from angelo_agent import wrapped_op_budget as budget
        copies, tris = ops.BOUND["copies"], ops.BOUND["copy_triangles"] // ops.BOUND["copies"]
        self.assertEqual(ops.BOUND["copy_triangles"], copies * tris)
        self.assertGreaterEqual(set(ops.BOUND_TIMINGS), {"linux", "windows"})
        for platform, rows in ops.BOUND_TIMINGS.items():
            fits = {(t, c): p95 for t, c, p95 in rows}
            self.assertLessEqual(fits[(tris, copies)], budget.TURN_BUDGET_S, platform)
        self.assertTrue(any(t == tris and c > copies and p > budget.TURN_BUDGET_S
                            for rows in ops.BOUND_TIMINGS.values() for t, c, p in rows))

    def test_a_call_over_the_bound_is_refused_with_its_levers(self):
        from angelo_agent import refusal_codes, wrapped_op_budget as budget
        declaration = ops.WRAPPED_OPS[0]
        self.assertIsNone(budget.admit(declaration, ops.measured(120, 32768), {}))
        self.assertIsNone(budget.admit(declaration, ops.measured(11, 328050), {}))
        for copies, tris in ((121, 1000), (20, 328050)):   # Too many copies; too much host for the copies.
            with self.assertRaises(refusal_codes.RefusalError) as refused:
                budget.admit(declaration, ops.measured(copies, tris), {})
            self.assertEqual(refused.exception.code, "LIMIT_EXCEEDED")
            self.assertIn("columns, rows", str(refused.exception))

    def test_decal_place_draw_skips_other_regions(self):
        """P0 #8: decal placement preview draws only in the invoking region (by session_uid)."""
        import types
        from unittest import mock
        draws = []
        fake_shader = types.SimpleNamespace(uniform_float=lambda *a: None)
        fake_gpu = types.SimpleNamespace(
            state=types.SimpleNamespace(blend_set=lambda *a: None),
            shader=types.SimpleNamespace(from_builtin=lambda *a: fake_shader),
        )
        fake_batch = types.SimpleNamespace(
            batch_for_shader=lambda *a, **k: types.SimpleNamespace(draw=lambda s: draws.append(s)))
        prop = lambda **k: None   # noqa: E731
        fake_props = types.SimpleNamespace(
            BoolProperty=prop, CollectionProperty=prop, EnumProperty=prop, FloatProperty=prop,
            FloatVectorProperty=prop, IntProperty=prop, StringProperty=prop,
        )
        fake_bpy = types.SimpleNamespace(
            types=types.SimpleNamespace(Operator=object, PropertyGroup=object, OperatorFileListElement=object),
            props=fake_props,
            context=types.SimpleNamespace(region=types.SimpleNamespace(session_uid=11, width=800, height=600)),
        )
        fake_view3d = types.SimpleNamespace()
        stubs = {
            "bpy": fake_bpy, "bpy.props": fake_props, "bpy.types": fake_bpy.types,
            "gpu": fake_gpu, "gpu_extras": types.SimpleNamespace(batch=fake_batch),
            "gpu_extras.batch": fake_batch, "bpy_extras": types.SimpleNamespace(view3d_utils=fake_view3d),
            "bpy_extras.view3d_utils": fake_view3d,
            "angelo_agent.decal": types.SimpleNamespace(),
            "angelo_agent.decal_images": types.SimpleNamespace(),
            "angelo_agent.decal_material": types.SimpleNamespace(),
            "angelo_agent.decal_preview": types.SimpleNamespace(),
            "angelo_agent.decal_sources": types.SimpleNamespace(),
            "angelo_agent.decal_props": types.SimpleNamespace(USE_CHOICES=(), MASKS=()),
            "angelo_agent.decal_verify": types.SimpleNamespace(),
        }
        with mock.patch.dict(sys.modules, stubs):
            sys.modules.pop("angelo_agent.decal_tool", None)
            from angelo_agent import decal_tool
            tool = object.__new__(decal_tool.ANGELO_OT_decal_place)
            tool._region_uid = 11
            tool.hit = (None, np.zeros(3), np.array((0.0, 0.0, 1.0)))
            tool.scale, tool.turn, tool.preview = 1.0, 0.0, None
            tool.item = types.SimpleNamespace(aspect=1.0)
            # Other viewport region: must return early without drawing.
            fake_bpy.context.region = types.SimpleNamespace(session_uid=22, width=800, height=600)
            tool._draw()
            self.assertEqual(draws, [])
            # Invoking viewport region: draws normally.
            fake_bpy.context.region = types.SimpleNamespace(session_uid=11, width=800, height=600)
            tool._draw()
            self.assertEqual(len(draws), 1)
        sys.modules.pop("angelo_agent.decal_tool", None)


if __name__ == "__main__":
    unittest.main()
