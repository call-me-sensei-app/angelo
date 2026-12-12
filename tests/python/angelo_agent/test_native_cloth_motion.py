# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host regressions for DAT cloth mass, moving colliders and held poses."""

import suite_isolation  # noqa: F401  First: isolate provider state.

import unittest
from unittest.mock import patch

from host_test_policy import required_skip

try:
    import numpy as np
except ImportError:
    np = None


def _panel(size):
    vertices = np.array([(i / (size - 1), .015, 1. - j / (size - 1))
                         for i, j in np.ndindex(size, size)])
    faces = [[i * size + j + k for k in offsets]
             for i, j in np.ndindex(size - 1, size - 1)
             for offsets in ((0, 1, size + 1), (0, size + 1, size))]
    return vertices, np.array(faces)


class _Plane:
    """Analytic substitute for the native body BVH, normal along positive Y."""

    def __init__(self, vertices, _faces):
        self.y = vertices[0, 1]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def query(self, points, **kwargs):
        near = points.copy()
        near[:, 1] = self.y
        return near, np.tile([0., 1., 0.], (len(points), 1)), points[:, 1] - self.y


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class ClothMotionTests(unittest.TestCase):
    def test_hem_support_recovers_a_bent_edge_without_locking_its_pose(self):
        from angelo_agent.cloth_fabric_library import get_fabric_spec
        from angelo_agent.deformable_solver_hem import build_hem

        # Unmarked fluted sleeve. The entire mesh can translate and rotate.
        rows, n = 25, 48
        t = np.arange(n) * 2 * np.pi / n
        r = .085 + .008 * np.sin(4 * t)
        vertices = np.array([(r[j]*np.cos(t[j]), r[j]*np.sin(t[j]), i * .012)
                             for i, j in np.ndindex(rows, n)])
        grid = np.arange(len(vertices)).reshape(rows, n)
        a = grid[:-1].ravel()
        b = np.roll(grid[:-1], -1, axis=1).ravel()
        tris = np.vstack([np.stack([a, b, b+n], 1), np.stack([a, b+n, a+n], 1)])
        edges = np.vstack([np.stack([a, b], 1), np.stack([a, a+n], 1),
                           np.stack([grid[-1], np.roll(grid[-1], -1)], 1)])
        depth = vertices[:, 2]
        pins = depth == 0

        def hem(key, support=1., paint=None):
            length = get_fabric_spec(key).bending_length_cm * .01
            return build_hem(None, vertices, tris, edges, pins, depth, np.ones(len(vertices)),
                             length, support, paint)

        self.assertIsNone(hem("WOOL_GABARDINE", 0.))
        transform = np.array([[0., 0., 1.], [1., 0., 0.], [0., 1., 0.]])
        moved = vertices @ transform + [1.4, -.1, .42]

        def deviation(key, support=1., paint=None):
            constraint = hem(key, support, paint)
            points = moved.copy()
            constraint.project(points, 1. / 120.)
            np.testing.assert_allclose(points, moved, atol=1.e-10)
            points[-1, 0] += .02
            constraint.project(points, 1. / 120.)
            np.testing.assert_array_equal(points[pins], moved[pins])
            return np.linalg.norm(points[-1] - moved[-1])

        gauze = deviation("SILK_CHIFFON")
        self.assertLess(gauze, .02)
        self.assertGreater(deviation("SILK_CHIFFON", paint=np.full(len(vertices), .25)), gauze)
        self.assertLess(deviation("SILK_CHIFFON", 3.), gauze)
        self.assertLess(deviation("HEAVY_DENIM"), gauze)
        self.assertLess(deviation("JACKET_LEATHER"), gauze)

    def test_partial_pin_does_not_turn_a_flat_panel_perimeter_into_a_hem(self):
        from angelo_agent.deformable_solver_hem import _rim_vertices
        from types import SimpleNamespace

        vertices, faces = _panel(8)
        pins = vertices[:, 2] == 1.
        self.assertFalse(_rim_vertices(None, faces, pins))
        group = SimpleNamespace(index=3)
        weight = SimpleNamespace(group=3, weight=1.)
        verts = [SimpleNamespace(index=i, groups=[weight] if i in {0, 61, 62} else [])
                 for i in range(len(vertices))]
        mesh = SimpleNamespace(data=SimpleNamespace(vertices=verts), vertex_groups={"angelo_hem": group})
        self.assertEqual(_rim_vertices(mesh, faces, pins), [61, 62])

    def test_moving_contact_load_is_shared_with_neighboring_hem_edges(self):
        from angelo_agent.deformable_solver_hem import HemSupport

        # A crease over a moving plane. Projecting only the middle vertex
        # stretches both incident edges and risks a sharp spike.
        points = np.array([[-.01, .003, 0.], [0., .001, 0.], [.01, .003, 0.],
                           [-.01, .003, .01], [0., .001, .01], [.01, .003, .01]])
        edges = np.array([[0, 1], [1, 2], [3, 4], [4, 5], [0, 3], [1, 4], [2, 5]])
        hem = HemSupport(points, np.ones(6), [(list(range(6)), np.zeros(6))], .02, None, edges)
        # Starting from the rest crease, a convex contact at the center
        # pushes into the fabric while both sides are still clear.
        class Ridge:
            @staticmethod
            def query(x, **kwargs):
                sd = x[:, 1] - np.where(np.abs(x[:, 0]) < .005, .004, -.005)
                return None, np.tile([0., 1., 0.], (len(x), 1)), sd

        def strain(x):
            return np.max(np.abs(np.linalg.norm(x[hem.i] - x[hem.j], axis=1) / hem.lengths - 1.))

        separate = points.copy()
        separate[[1, 4], 1] = .007
        hem.resolve_contact(points, Ridge(), .003, .02)
        self.assertLess(strain(points), strain(separate))
        self.assertGreater(points[1, 1], .0065)
        self.assertGreater(points[0, 1], .003)

    def test_rest_shape_and_saved_hem_controls_on_coupled_panels(self):
        from types import SimpleNamespace
        from angelo_agent.cloth_fabric_settings import save_settings
        from angelo_agent.deformable_solver_core import DeformableSimSession
        from angelo_agent.deformable_solver_motion import MovingCloth

        vertices, triangles = _panel(12)
        vertices *= .35
        n, t = len(vertices), len(triangles)
        tags = [SimpleNamespace(index=i, groups=[SimpleNamespace(group=0, weight=1.)] if i >= n-12 else [])
                for i in range(n)]

        class Mesh(dict):
            vertices = tags

        obj, other = [SimpleNamespace(data=Mesh(), vertex_groups={"angelo_hem": SimpleNamespace(index=0)})
                      for _ in range(2)]
        targets = [(obj, 0, n, 0, t), (other, n, 2*n, t, 2*t)]
        faces = np.vstack((triangles, triangles+n))
        edges = np.unique(np.sort(np.vstack([faces[:, [k-1, k]] for k in range(3)]), axis=1), axis=0)
        sim = DeformableSimSession(
            np.vstack((vertices, vertices + (0., .02, 0.))), faces, edges,
            pin_indices=[*range(12), *range(n, n+12)], compute_backend="NUMPY",
        )
        self.addCleanup(sim.close)
        self.assertFalse(MovingCloth(sim, targets).hems)
        save_settings(obj, "HEAVY_DENIM", {"hem_support": 0.})
        save_settings(other, "WOOL_GABARDINE", {})
        solver = MovingCloth(sim, targets, "AUTO", np.ones(n*2))
        self.assertEqual([panel for panel, _ in solver.hems], [slice(n, 2*n)])
        self.assertEqual(len(MovingCloth(sim, targets, "JACKET_LEATHER").hems), 2)
        sim.preserve_rest_shape = False
        self.assertFalse(MovingCloth(sim, targets).hems)

    def test_learned_step_cannot_add_energy_at_rest_or_reverse_descent(self):
        from angelo_agent.deformable_solver_motion import limit_learned_step

        gradient = np.array([[0., 0., 0.], [1., 2., 0.], [0., -3., 4.], [0., 0., 1.]])
        prediction = np.array([[.01, .02, .03], [5., 10., 2.], [1., 0., 0.], [0., 0., -.006]])
        step = limit_learned_step(prediction, gradient, np.array([0., 1., 0., 100.]))
        np.testing.assert_array_equal(step[0], np.zeros(3))
        self.assertTrue(np.all(np.sum(gradient[1:] * step[1:], axis=1) < 0.))
        self.assertLessEqual(np.linalg.norm(step, axis=1).max(), .06 + 1e-9)
        np.testing.assert_allclose(step[-1], prediction[-1])

    def test_square_metre_has_same_mass_at_any_resolution(self):
        from angelo_agent.deformable_solver_motion import cloth_vertex_masses

        for size in (2, 10, 48):
            with self.subTest(size=size):
                vertices, faces = _panel(size)
                masses = cloth_vertex_masses(vertices, faces, 120., np.ones(len(vertices)))
                self.assertTrue(np.all(masses > 0.))
                self.assertAlmostEqual(masses.sum(), .120)
                if size == 2:
                    np.testing.assert_allclose(masses, [.04, .02, .02, .04])

    def test_independent_density_and_gsm_on_coupled_targets(self):
        from angelo_agent.deformable_solver_motion import cloth_vertex_masses

        panel, tris = _panel(2)
        vertices = np.vstack([panel, panel * 2.])
        faces = np.vstack([tris, tris + 4])
        masses = cloth_vertex_masses(vertices, faces, np.repeat([120., 620.], 4), np.repeat([1., .5], 4))
        self.assertAlmostEqual(masses[:4].sum(), .120)
        self.assertAlmostEqual(masses[4:].sum(), 4. * .620 * .5)

    def test_triangle_spanning_knee_with_clear_vertices(self):
        from angelo_agent.deformable_solver_motion import _surface_clearance

        class Sphere:
            @staticmethod
            def query(points, **kwargs):
                radii = np.linalg.norm(points, axis=1)
                normals = points / radii[:, None]
                return normals * .010, normals, radii - .010

        # The shortest edge cuts through the knee. Estimated smoothing moves it
        # outward, but the boundary still needs to clear the original edge.
        panel = np.array([[-.02, .008, 0.], [.02, .008, 0.], [0., .008, .061]])
        self.assertGreater(Sphere.query(panel)[2].min(), .002)
        self.assertLess(Sphere.query(panel[:2].mean(axis=0, keepdims=True))[2][0], 0.)
        _surface_clearance(panel, np.array([[0, 1, 2]]), np.array([True, True, False]),
                           Sphere(), .002, .02, np.tile([0., .01, 0.], (3, 1)))
        self.assertGreaterEqual(Sphere.query(panel[:2].mean(axis=0, keepdims=True))[2][0], .002 - 1e-8)
        np.testing.assert_array_equal(panel[2], [0., .008, .061])

    def test_subdivision_can_move_a_clear_face_inside_the_contact_margin(self):
        from angelo_agent.deformable_solver_motion import _surface_clearance

        panel, faces = _panel(2)
        panel[:, 1] = .0035
        inset = np.tile([0., -.0025, 0.], (len(panel), 1))
        plane = _Plane(np.zeros_like(panel), faces)
        _surface_clearance(panel, faces, np.ones(4, dtype=bool), plane, .003, .02, inset)
        np.testing.assert_allclose(plane.query(panel + inset)[2], .003)

    def test_open_hem_limit_can_cross_a_shin_with_clear_control_edges(self):
        from angelo_agent.deformable_solver_motion import _boundary_stencils, _project_boundary

        class Shin:
            @staticmethod
            def query(points, **kwargs):
                radii = np.linalg.norm(points, axis=1)
                normals = points / radii[:, None]
                return normals * .040, normals, radii - .040

        # The ordered hem follows 0-1-2-3. The diagonal 0-2 is internal.
        controls = _boundary_stencils(np.array([[0, 1, 2], [0, 2, 3]]))
        self.assertEqual(controls.shape, (4, 4))
        self.assertIn([0, 1, 2, 3], controls.tolist())
        panel = np.array([[-.100, -.045, 0.], [-.03, .043, 0.], [.03, .043, 0.], [.100, -.045, 0.]])
        pinned = panel[[0, 3]].copy()
        # The cubic B-spline midpoint uses weights 1:23:23:1.
        weights = np.array([[1., 23., 23., 1.]]) / 48.
        self.assertGreater(Shin.query(panel[1:3].mean(axis=0, keepdims=True))[2][0], .002)
        self.assertLess(Shin.query(weights @ panel)[2][0], 0.)
        _project_boundary(panel, controls, np.array([False, True, True, False]), Shin(), .002, .02)
        self.assertGreater(Shin.query(weights @ panel)[2][0], .001)
        np.testing.assert_array_equal(panel[[0, 3]], pinned)

    def test_pinned_auto_preserves_explicit_optimizers_and_custom_weights(self):
        from angelo_agent import deformable_solver_motion as motion
        from angelo_agent.deformable_solver_core import DeformableSimSession

        panel, faces = _panel(2)
        sim = DeformableSimSession(
            np.vstack([panel, panel + (0., .01, 0.)]), np.vstack([faces, faces + 4]),
            [(0, 1), (2, 3), (4, 5), (6, 7)], pin_indices=[0, 4],
            compute_backend="NUMPY", optimizer_mode="ANALYTICAL",
        )
        self.addCleanup(sim.close)
        targets = [(None, 0, 4, 0, 2), (None, 4, 8, 2, 4)]
        with patch.object(motion, "bvh_native_available", return_value=True), patch.object(sim, "native", object()):
            for requested, custom, expected in (("AUTO", False, "ANALYTICAL"), ("AUTO", True, "AUTO"),
                                                ("NEURAL", False, "NEURAL"), ("ANALYTICAL", False, "ANALYTICAL")):
                for layers in ([(None, 0, 8, 0, 4)], targets):
                    with self.subTest(requested=requested, custom=custom, layers=len(layers)):
                        sim.optimizer_mode = requested
                        solver = motion.moving_cloth_solver(sim, layers, [object()], 4, custom)
                        self.assertIsInstance(solver, motion.MovingCloth)
                        self.assertEqual(sim.optimizer_mode, expected)

    def test_local_fold_limit_uses_connected_edges_and_keeps_pins_fixed(self):
        from angelo_agent import deformable_solver_motion as motion
        from angelo_agent.deformable_solver_core import DeformableSimSession

        panel, faces = _panel(2)
        edges = [(0, 1), (2, 3), (0, 2), (1, 3)]
        sim = DeformableSimSession(panel, faces, edges, pin_indices=[0, 1],
                                   compute_backend="NUMPY", optimizer_mode="ANALYTICAL")
        self.addCleanup(sim.close)
        solver = motion.MovingCloth(sim, [(None, 0, 4, 0, 2)])
        # Shear without changing any of the four edge lengths.
        sim.pos[2:] += (.8, 0., .4)
        solver._limit_strain(sim.pos, 12)
        np.testing.assert_array_equal(sim.pos[:2], panel[:2])
        self.assertGreater(np.linalg.norm(sim.pos[1] - sim.pos[2]), 1.)
        pairs, _ = motion._fold_limits(panel, np.array([(0, 1), (2, 3)]))
        self.assertEqual(len(pairs), 0)

    def test_tension_spans_follow_sewn_edges_and_allow_slack(self):
        from angelo_agent.deformable_solver_tension import spread_tension, tension_spans

        # Two parallel strips, closer than one rest edge. The vertex
        # numbering and edge order differ from the order along each strip.
        rest = np.array([(x, y, 0.) for x in range(9) for y in (0., .01)])
        edges = np.array([(i + 2, i) for i in reversed(range(16))])
        inv = np.ones(len(rest))
        inv[0] = 0.
        stretch = np.zeros(len(edges))
        stretch[edges[:, 1] == 4] = .2
        spans = tension_spans(rest, edges, np.ones(len(edges)), stretch, inv)
        a, b, limit, _ = spans[0]
        self.assertEqual(set(zip(a, b)), {(0, 16), (1, 17)})
        self.assertAlmostEqual(limit[a == 0].item(), 8.2)
        self.assertAlmostEqual(limit[a == 1].item(), 8.)
        slack = rest * .6
        unchanged = slack.copy()
        spread_tension(slack, spans)
        np.testing.assert_array_equal(slack, unchanged)
        pulled = rest.copy()
        pulled[16, 0] += 2.
        spread_tension(pulled, spans)
        self.assertLess(pulled[16, 0], 9.)
        np.testing.assert_array_equal(pulled[0], rest[0])
        np.testing.assert_array_equal(pulled[1::2], rest[1::2])

    def test_tension_stops_at_turn_and_ambiguous_fork(self):
        from angelo_agent.deformable_solver_tension import tension_spans

        for ends in ([(0., 1., 0.)], [(1., .1, 0.), (1., -.1, 0.)]):
            rest = np.array([(-1., 0., 0.), (0., 0., 0.)] + ends)
            edges = np.array([(1, j) for j in range(len(rest)) if j != 1])
            spans = tension_spans(rest, edges, np.ones(len(edges)), np.zeros(len(edges)), np.ones(len(rest)))
            self.assertEqual(spans, [])

    def test_contact_relaxation_redistributes_strain_and_respects_the_surface(self):
        from angelo_agent.deformable_solver_tension import relax_contact

        points = np.array([[0., .003, 0.], [.012, .001, 0.], [.025, .002, 0.]])
        initial = points.copy()
        local = (np.array([0, 1]), np.array([1, 2]), np.array([.010, .010]), np.array([0., .5]))
        plane = _Plane(np.zeros((1, 3)), None)
        relax_contact(points, local, np.array([False, True, True]), plane, .003, .02, 8)
        np.testing.assert_array_equal(points[0], initial[0])
        self.assertGreaterEqual(points[:, 1].min(), .003 - 1.e-9)
        self.assertLess(np.linalg.norm(np.diff(points, axis=0), axis=1).max(), .011)

    def test_contact_sampling_uses_local_swept_triangles_and_caps_teleports(self):
        from angelo_agent.deformable_solver_motion import _contact_steps

        cloth, _ = _panel(2)
        floor = np.array([[-3, -.05, -3], [4, -.05, -3], [0, -.05, 5]])
        faces = np.array([[0, 1, 2]])
        for offset, travel, expected in ((0, .1, 17), (20, .1, 4), (0, .01, 4), (0, 2., 32)):
            start = floor + (offset, 0., 0.)
            end = start + (0., travel, 0.)
            self.assertEqual(_contact_steps(start, end, faces, cloth, .003, 4), expected)

    def test_output_correction_preserves_velocity_pins_and_slack(self):
        from angelo_agent import deformable_solver_motion as motion
        from angelo_agent.deformable_solver_core import DeformableSimSession

        rest, faces = _panel(3)
        ends = np.arange(9).reshape(3, 3)
        edges = [(a, b) for grid in (ends, ends.T) for row in grid for a, b in zip(row, row[1:])]
        sim = DeformableSimSession(rest, faces, edges, pin_indices=[0, 1, 2],
                                   compute_backend="NUMPY", optimizer_mode="ANALYTICAL")
        self.addCleanup(sim.close)
        solver = motion.MovingCloth(sim, [(None, 0, 9, 0, len(faces))])
        surface = _Plane(np.zeros((1, 3)), None)
        slack = solver._finish_surface(sim.current_surface_positions(), surface, 6)
        np.testing.assert_array_equal(slack, rest)
        sim.pos[-1, 0] += .20
        sim.vel[-1, 0] = 1.2
        before, velocity = sim.pos.copy(), sim.vel.copy()
        result = solver._finish_surface(sim.current_surface_positions(), surface, 6)
        a, b = sim.edges.T
        self.assertLess(np.max(np.linalg.norm(result[a] - result[b], axis=1) / sim.rest_lens), 1.06)
        np.testing.assert_array_equal(result[:3], rest[:3])
        np.testing.assert_array_equal(sim.pos, before)
        np.testing.assert_array_equal(sim.vel, velocity)

    def test_output_extends_only_a_converging_tension_solve(self):
        from angelo_agent import deformable_solver_motion as motion
        from angelo_agent.deformable_solver_core import DeformableSimSession

        rest, faces = _panel(2)
        sim = DeformableSimSession(rest, faces, [(0, 1), (0, 2), (1, 3), (2, 3)],
                                   compute_backend="NUMPY", optimizer_mode="ANALYTICAL")
        self.addCleanup(sim.close)
        solver = motion.MovingCloth(sim, [(None, 0, 4, 0, len(faces))])
        for factor, expected in ((1., 2), (.95, 6), (.25, 1)):
            # Simulate a blocked, slowly relaxing or immediately resolved pull.
            def relax(points, iterations):
                points[:, 0] *= factor

            pulled = rest.copy()
            pulled[:, 0] *= 4.
            with patch.object(solver, "_limit_strain", side_effect=relax) as project, \
                    patch.object(solver, "_contact") as contact:
                solver._finish_surface(pulled, None, 1)
                self.assertEqual(project.call_count, expected)
                self.assertEqual(contact.call_count, expected)

    def test_output_finish_protects_the_seam_but_not_disconnected_fabric(self):
        from angelo_agent import deformable_solver_motion as motion
        from angelo_agent.deformable_solver_core import DeformableSimSession

        panel, faces = _panel(2)
        rest = np.vstack((panel * .01, panel * .01 + (0., .001, 0.)))
        edges = [(0, 1), (2, 3), (0, 2), (1, 3), (4, 5), (6, 7), (4, 6), (5, 7)]
        sim = DeformableSimSession(rest, np.vstack((faces, faces + 4)), edges, pin_indices=[0, 1],
                                   compute_backend="NUMPY", optimizer_mode="ANALYTICAL")
        self.addCleanup(sim.close)
        solver = motion.MovingCloth(sim, [(None, 0, 8, 0, 4)])
        sim.pos[[3, 7], 0] += .004
        surface = _Plane(np.array([[0., -1., 0.]]), None)
        result = solver._finish_surface(sim.current_surface_positions(), surface, 6)
        np.testing.assert_allclose(result[:4], sim.pos[:4])
        self.assertLess(np.linalg.norm(result[7] - result[6]), .011)

    def test_contact_and_attachment_survive_a_held_pose(self):
        from angelo_agent import deformable_solver_motion as motion
        from angelo_agent.deformable_solver_core import DeformableSimSession

        vertices, faces = _panel(2)
        edges = [(0, 1), (2, 3), (0, 2), (1, 3), (0, 3)]
        sim = DeformableSimSession(
            vertices, faces, edges, pin_indices=[0, 2], self_collision=False, body_thickness_mm=3.,
            compute_backend="NUMPY", optimizer_mode="ANALYTICAL",
        )
        self.addCleanup(sim.close)
        solver = motion.MovingCloth(sim, [(None, 0, 4, 0, 2)])
        collider = vertices.copy()

        def advance(y):
            collider[:, 1] = y
            solver.set_collider_mesh(collider.copy(), faces)
            solver.step_frame(dt=1/30, substeps=3, iterations=6, has_floor=False)

        with patch.object(motion, "NativeBvh", _Plane), patch.object(sim, "set_collider_mesh") as uploads:
            advance(0.)
            advance(.012)
            np.testing.assert_allclose([call.args[0][0, 1] for call in uploads.call_args_list],
                                       [0., .004, .008, .012])
            for _ in range(4):
                # A residual stretch and a penetrating vertex must be corrected
                # even when the next collider sample has identical coordinates.
                sim.pos[1, 1] = .010
                sim.pos[[1, 3], 2] -= .10
                advance(.012)
                np.testing.assert_array_equal(sim.pos[[0, 2]], vertices[[0, 2]])
                self.assertGreaterEqual(sim.pos[1, 1], .015 - 1e-8)
                self.assertGreater(sim.pos[[1, 3], 2].min(), -.03)
            np.testing.assert_allclose(uploads.call_args_list[-1].args[0], collider)
            self.assertEqual(uploads.call_count, 8)


if __name__ == "__main__":
    unittest.main()
