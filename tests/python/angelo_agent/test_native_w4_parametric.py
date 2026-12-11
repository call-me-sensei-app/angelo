# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side unit tests for Wave 4 Track W4-A parametric modeling & mesh hygiene ops (no bpy).

Covers:
1. Strict schema validation, ergonomic aliases/shortcuts, cross-field rules and work bounds
   for create_lathe, create_sweep, mesh_cleanup and mesh_bridge_fill.
2. Pure-math invariants in action_parametric_math:
   - Rotation-Minimizing Bishop frames on S-curves (ZERO 180-degree inflection twist flip!)
   - Closed-loop holonomy closure & clamped 90-degree corner mitering
   - Concave 2D ear-clipping triangulation (I_BEAM, L_ANGLE, ARCH, custom concave polygons)
   - Hollow vessel profile offsetting with exact wall/floor thickness and axis intersection
3. Deferred schema registration, derived checks, resource dependencies, lean budget stability
   (LEAN_PLAN_BUDGET_BYTES <= 2800 unchanged at 2664 B), and full program validation.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import json
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    action_mesh_hygiene_spec,
    action_parametric_math,
    action_parametric_spec,
    derived_checks,
    derived_geometry,
    kind_notes,
    plan_schema,
    program_names,
)
from angelo_agent.action_catalog import (  # noqa: E402
    CREATE_KINDS,
    INDEXED_KINDS,
    TOPOLOGY_KINDS,
    affected_references,
    catalog,
    estimated_work,
    resource_dependencies,
    validate_operation,
)
from angelo_agent.program_spec import validate_program  # noqa: E402
from angelo_agent.tool_specs import native_plan_schema  # noqa: E402
from plan_budgets import LEAN_PLAN_BUDGET_BYTES  # noqa: E402
import thread_work  # noqa: E402

OBJ = 'scn:' + 'a' * 32 + ':7'
REV = 'b' * 64


class ParametricSpecTests(unittest.TestCase):
    def test_create_lathe_validation_aliases_defaults_and_refusals(self):
        op = validate_operation({
            'kind': 'create_lathe',
            'target': None,
            'parameters': {
                'name': 'WineGlass',
                'alias': 'glass',
                'profile': [[0.0, 0.0], [0.3, 0.0], [0.05, 0.4], [0.35, 1.0]],
                'segs': 24,
                'axis': 'z',
                't': 0.03,
                'pos': [1.0, 2.0, 0.0],
                'angle': 2.0 * math.pi + 1e-4,
            },
        })
        p = op['parameters']
        self.assertEqual(p['segments'], 24)
        self.assertEqual(p['axis'], 'Z')
        self.assertAlmostEqual(p['thickness'], 0.03)
        self.assertEqual(p['location'], [1.0, 2.0, 0.0])
        self.assertAlmostEqual(p['angle'], 2.0 * math.pi, places=6)
        self.assertTrue(p['cap_ends'])
        self.assertTrue(p['smooth'])
        self.assertAlmostEqual(p['smooth_angle_deg'], 35.0)
        self.assertTrue(p['generate_uv'])
        self.assertEqual(affected_references(op), ())
        work = estimated_work(op)
        self.assertGreater(work['faces'], 0)
        self.assertLess(work['vertices'], 100000)

        # Target omission auto-fills null for CREATE_KINDS
        op_notarget = validate_operation({
            'kind': 'create_lathe',
            'parameters': {'profile': [[0.0, 0.0], [0.5, 0.0], [0.5, 1.0]]},
        })
        self.assertIsNone(op_notarget['target'])

        # Refusals: negative radius, all-zero radius, thickness with closed_profile, too few closed pts
        for bad in (
            {'profile': [[-0.1, 0.0], [0.5, 1.0]]},
            {'profile': [[0.0, 0.0], [0.0, 1.0]]},
            {'profile': [[0.5, 0.0], [0.8, 0.0], [0.65, 0.3]], 'closed_profile': True, 'thickness': 0.05},
            {'profile': [[0.5, 0.0], [0.8, 1.0]], 'closed_profile': True},
            {'profile': [[0.5, 0.0]]},
            {'profile': [[0.5, 0.0], [0.5, 1.0]], 'segments': 2},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation({'kind': 'create_lathe', 'target': None, 'parameters': bad})

    def test_create_sweep_validation_mutual_exclusion_and_idempotency(self):
        path = [[0, 0, 0], [1, 0, 0], [2, 1, 0]]
        # Preset sweep with aliases & lowercase enums
        op = validate_operation({
            'kind': 'create_sweep',
            'target': None,
            'parameters': {
                'name': 'Beam', 'alias': 'beam', 'path': path,
                'interpolation': 'catmull_rom', 'path_subdivisions': 6,
                'profile_preset': 'i_beam', 'w': 0.3, 'h': 0.4,
                'scale_curve': [1.0, 1.2, 0.8], 'twist': math.pi,
            },
        })
        p = op['parameters']
        self.assertEqual(p['interpolation'], 'CATMULL_ROM')
        self.assertEqual(p['profile_preset'], 'I_BEAM')
        self.assertIsNone(p['profile_points'])
        self.assertAlmostEqual(p['width'], 0.3)
        self.assertAlmostEqual(p['height'], 0.4)
        self.assertGreater(estimated_work(op)['faces'], 0)

        # Custom profile_points without explicit profile_preset clears preset & is idempotent!
        custom_op = validate_operation({
            'kind': 'create_sweep',
            'target': None,
            'parameters': {
                'path': path,
                'profile_points': [[0.0, 0.0], [0.2, 0.0], [0.2, 0.1], [0.1, 0.1], [0.1, 0.2], [0.0, 0.2]],
            },
        })
        self.assertIsNone(custom_op['parameters']['profile_preset'])
        self.assertEqual(len(custom_op['parameters']['profile_points']), 6)
        self.assertEqual(validate_operation(custom_op), custom_op)

        # Refusals: explicit profile_preset + profile_points, both null, RING wall >= radius, closed < 3 pts, collinear profile
        for bad in (
            {'path': path, 'profile_preset': 'RECT', 'profile_points': [[0, 0], [1, 0], [0, 1]]},
            {'path': path, 'profile_preset': None, 'profile_points': None},
            {'path': path, 'profile_preset': 'RING', 'radius': 0.1, 'wall_thickness': 0.1},
            {'path': [[0, 0, 0], [1, 0, 0]], 'closed_path': True},
            {'path': [[0, 0, 0], [0, 0, 0]]},
            {'path': path, 'profile_points': [[0, 0], [1, 0], [2, 0]]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation({'kind': 'create_sweep', 'target': None, 'parameters': bad})


class ParametricMathTests(unittest.TestCase):
    def test_bishop_frames_zero_twist_flip_on_inflection_s_curve(self):
        # Planar S-curve in XY with a clear inflection point at x=2 (curvature changes sign!).
        ctrl = [(0.0, 0.0, 0.0), (1.0, 1.0, 0.0), (2.0, 0.0, 0.0), (3.0, -1.0, 0.0), (4.0, 0.0, 0.0)]
        pts = action_parametric_math.sample_path(ctrl, interpolation='CATMULL_ROM', subdivisions=8, closed=False)
        tangents, us, vs, arcs, miters = action_parametric_math.compute_bishop_frames(pts, closed=False)
        self.assertEqual(len(pts), 33)
        self.assertAlmostEqual(arcs[0], 0.0, places=6)
        self.assertAlmostEqual(arcs[-1], 1.0, places=6)
        for i in range(len(pts)):
            t, u, v = tangents[i], us[i], vs[i]
            # Right-handed orthonormal frame everywhere
            self.assertAlmostEqual(action_parametric_math._dot3(t, u), 0.0, places=6)
            self.assertAlmostEqual(action_parametric_math._dot3(t, v), 0.0, places=6)
            self.assertAlmostEqual(action_parametric_math._dot3(u, v), 0.0, places=6)
            uxv = action_parametric_math._cross3(u, v)
            self.assertAlmostEqual(action_parametric_math._dot3(uxv, t), 1.0, places=6)
            # ZERO 180-degree flip: V stays strictly aligned with +Z (+1.0) across the inflection point!
            self.assertGreater(v[2], 0.9999)
        for i in range(len(pts) - 1):
            self.assertGreater(action_parametric_math._dot3(vs[i], vs[i + 1]), 0.9999)
            self.assertGreater(action_parametric_math._dot3(us[i], us[i + 1]), 0.8)

    def test_bishop_closed_rectangle_exact_sqrt2_miter_and_zero_holonomy_seam(self):
        rect = [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (2.0, 1.0, 0.0), (0.0, 1.0, 0.0)]
        tangents, us, vs, arcs, miters = action_parametric_math.compute_bishop_frames(rect, closed=True)
        for i in range(4):
            self.assertAlmostEqual(vs[i][2], 1.0, places=6)
            self.assertAlmostEqual(miters[i][1], math.sqrt(2.0), places=5)
        # Non-planar 3D closed loop removes holonomy twist cleanly across closing edge!
        loop3d = [(0, 0, 0), (2, 0, 0), (2, 2, 1), (0, 2, 0.5), (-1, 1, -0.5)]
        pts3d = action_parametric_math.sample_path(loop3d, 'CATMULL_ROM', 6, closed=True)
        t3, u3, v3, _, _ = action_parametric_math.compute_bishop_frames(pts3d, closed=True)
        u_end, _ = action_parametric_math._transport_step(pts3d[-1], t3[-1], u3[-1], pts3d[0], t3[0])
        seam_cos = action_parametric_math._dot3(u_end, u3[0])
        self.assertGreater(seam_cos, 0.999)

    def test_concave_ear_clipping_triangulation_preserves_exact_area(self):
        base = {'profile_points': None, 'radius': 0.2, 'width': 0.4, 'height': 0.6,
                'wall_thickness': 0.04, 'profile_segments': 16}
        for preset in ('RECT', 'CHAMFER_RECT', 'ARCH', 'I_BEAM', 'L_ANGLE', 'CIRCLE'):
            with self.subTest(preset=preset):
                loop, inner = action_parametric_math.build_sweep_profile(dict(base, profile_preset=preset))
                self.assertIsNone(inner)
                expected_area = action_parametric_math.polygon_signed_area_2d(loop)
                self.assertGreater(expected_area, 0.0)
                tris = action_parametric_math.triangulate_polygon_2d(loop)
                self.assertEqual(len(tris), len(loop) - 2)
                tri_area = 0.0
                for ia, ib, ic in tris:
                    a = 0.5 * action_parametric_math._cross2d(loop[ia], loop[ib], loop[ic])
                    self.assertGreater(a, 0.0)
                    tri_area += a
                self.assertAlmostEqual(tri_area, expected_area, places=6)

    def test_hollow_lathe_profile_offset_exact_mug_and_tube(self):
        mug = [(0.0, 0.0), (0.4, 0.0), (0.4, 0.9)]
        curves, closed = action_parametric_math.offset_lathe_profile(mug, 0.04)
        self.assertFalse(closed)
        self.assertEqual(len(curves), 1)
        pts = curves[0]
        # Outer: (0,0), (0.4,0), (0.4,0.9); Inner reversed: (0.36,0.9), (0.36,0.04), (0,0.04)
        self.assertEqual(len(pts), 6)
        self.assertAlmostEqual(pts[3][0], 0.36, places=5)
        self.assertAlmostEqual(pts[3][1], 0.9, places=5)
        self.assertAlmostEqual(pts[4][0], 0.36, places=5)
        self.assertAlmostEqual(pts[4][1], 0.04, places=5)
        self.assertAlmostEqual(pts[5][0], 0.0, places=5)
        self.assertAlmostEqual(pts[5][1], 0.04, places=5)

        # Open tube (both ends r > 0) produces closed cross-section loop
        tube = [(0.5, 0.0), (0.5, 1.0)]
        t_curves, t_closed = action_parametric_math.offset_lathe_profile(tube, 0.05)
        self.assertTrue(t_closed)
        self.assertEqual(len(t_curves[0]), 4)

        # Collapsed thickness raises ValueError
        with self.assertRaises(ValueError):
            action_parametric_math.offset_lathe_profile([(0.0, 0.0), (0.1, 0.0), (0.1, 0.5)], 0.25)


class HygieneAndBridgeFillSpecTests(unittest.TestCase):
    def test_mesh_cleanup_defaults_nullable_merge_and_dynamic_mutations(self):
        # Omitted merge_distance / delete_loose / degenerate_dist stay absent so runtime distinguishes defaults vs authored!
        op_def = validate_operation({'kind': 'mesh_cleanup', 'target': OBJ, 'parameters': {}})
        p = op_def['parameters']
        self.assertNotIn('merge_distance', p)
        self.assertNotIn('delete_loose', p)
        self.assertNotIn('degenerate_dist', p)
        self.assertEqual(validate_operation(op_def), op_def)
        self.assertTrue(p['dissolve_degenerate'])
        self.assertTrue(p['recalculate_normals'])
        self.assertFalse(p['clear_custom_normals'])
        self.assertIsNone(p['symmetrize'])
        self.assertEqual(p['shade_mode'], 'KEEP')
        self.assertFalse(p['add_weighted_normal'])
        # Without add_weighted_normal, modifiers family is NOT mutated
        self.assertEqual(resource_dependencies(op_def)['mutates'], ['object', 'mesh'])

        # Explicit settings (including values matching schema default 0.0001 and delete_loose=True) survive idempotently!
        op_exp = validate_operation({'kind': 'mesh_cleanup', 'target': OBJ, 'parameters': {
            'merge_distance': 0.0001, 'delete_loose': True, 'degenerate_dist': 0.0001,
        }})
        self.assertAlmostEqual(op_exp['parameters']['merge_distance'], 0.0001)
        self.assertTrue(op_exp['parameters']['delete_loose'])
        self.assertAlmostEqual(op_exp['parameters']['degenerate_dist'], 0.0001)
        self.assertEqual(validate_operation(op_exp), op_exp)

        # Null merge_distance skips merge; lowercase enums canonicalize; add_weighted_normal includes modifiers
        op_full = validate_operation({
            'kind': 'mesh_cleanup',
            'target': OBJ,
            'parameters': {
                'merge_distance': None,
                'symmetrize': 'pos_x_to_neg_x',
                'shade_mode': 'auto_smooth',
                'smooth_angle_deg': 42.0,
                'add_weighted_normal': True,
            },
        })
        self.assertIsNone(op_full['parameters']['merge_distance'])
        self.assertEqual(op_full['parameters']['symmetrize'], 'POS_X_TO_NEG_X')
        self.assertEqual(op_full['parameters']['shade_mode'], 'AUTO_SMOOTH')
        self.assertIn('modifiers', resource_dependencies(op_full)['mutates'])
        # Symmetrize doubles work estimate
        w = estimated_work(op_full, {'vertices': 100, 'edges': 200, 'faces': 100})
        self.assertEqual(w['vertices'], 200)

    def test_mesh_bridge_fill_operations_shortcuts_and_cross_field_refusals(self):
        op_br = validate_operation({
            'kind': 'mesh_bridge_fill',
            'target': OBJ,
            'parameters': {'operation': 'bridge_loops', 'edge_selector': 'boundary', 'cuts': 3, 'smoothness': 0.5},
        })
        self.assertEqual(op_br['parameters']['operation'], 'BRIDGE_LOOPS')
        self.assertEqual(op_br['parameters']['edge_selector']['boundary'], 'ONLY')
        self.assertEqual(op_br['parameters']['index_scope'], 'INITIAL')

        op_gf = validate_operation({
            'kind': 'mesh_bridge_fill',
            'target': OBJ,
            'parameters': {'operation': 'grid_fill', 'edge_selector': 'top_rim', 'span': 4, 'offset': 2},
        })
        self.assertEqual(op_gf['parameters']['edge_selector']['preset'], 'TOP_RIM')

        op_sol = validate_operation({
            'kind': 'mesh_bridge_fill',
            'target': OBJ,
            'parameters': {'operation': 'solidify_shell', 'face_selector': 'top', 't': 0.08},
        })
        self.assertAlmostEqual(op_sol['parameters']['thickness'], 0.08)
        self.assertEqual(op_sol['parameters']['face_selector']['preset'], 'TOP')

        op_poke = validate_operation({
            'kind': 'mesh_bridge_fill',
            'target': OBJ,
            'parameters': {'operation': 'poke', 'face_selector': 'z>0.5'},
        })
        self.assertEqual(op_poke['parameters']['face_selector']['coord_axis'], 'Z')

        # Cross-field refusals
        for bad in (
            {'operation': 'BRIDGE_LOOPS', 'face_selector': 'top'},
            {'operation': 'GRID_FILL', 'face_indices': [0]},
            {'operation': 'CAP_HOLES', 'face_selector': 'bottom'},
            {'operation': 'SOLIDIFY_SHELL', 'edge_selector': 'boundary'},
            {'operation': 'POKE', 'edge_indices': [0, 1]},
            {'operation': 'SOLIDIFY_SHELL', 'thickness': 0.0},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation({'kind': 'mesh_bridge_fill', 'target': OBJ, 'parameters': bad})


class DeferredWiringAndProgramTests(unittest.TestCase):
    def test_registration_deferred_notes_derived_checks_and_lean_budget(self):
        new_kinds = ('create_lathe', 'create_sweep', 'mesh_cleanup', 'mesh_bridge_fill')
        for kind in new_kinds:
            with self.subTest(kind=kind):
                self.assertIn(kind, plan_schema.DEFERRED_ACTIONS)
                self.assertIn(kind, plan_schema.CLAUDE_DEFERRED_ACTIONS)
                self.assertIsNotNone(kind_notes.note(kind))
                self.assertIn('note', catalog(kind))
        self.assertTrue({'create_lathe', 'create_sweep'} <= CREATE_KINDS)
        self.assertTrue({'mesh_cleanup', 'mesh_bridge_fill'} <= TOPOLOGY_KINDS)
        self.assertIn('mesh_bridge_fill', INDEXED_KINDS)
        self.assertNotIn('mesh_cleanup', INDEXED_KINDS)
        self.assertTrue({'create_lathe', 'create_sweep'} <= derived_geometry.GEOMETRY_KEEPS)
        self.assertTrue({'create_lathe', 'create_sweep'} <= program_names._NAMED_CREATIONS)

        looked = plan_schema.lookup('ACTIONS', list(new_kinds))
        self.assertEqual([a['kind'] for a in looked['actions']], list(new_kinds))

        # LEAN_PLAN_BUDGET_BYTES <= 2800 stays tight (2685 B including deferred angelo_coach_guide).
        lean_bytes = len(json.dumps(native_plan_schema(lean=True), separators=(',', ':')).encode())
        self.assertLessEqual(lean_bytes, LEAN_PLAN_BUDGET_BYTES)
        self.assertEqual(lean_bytes, 2685)

        # Derived checks cover custom name + location for create_lathe and create_sweep
        prog = validate_program('angelo_scene_program', {
            'mode': 'APPLY',
            'write_set': [{'handle': OBJ, 'revision': REV}],
            'operations': [
                {'kind': 'create_lathe', 'target': None, 'parameters': {
                    'name': 'Goblet', 'alias': 'goblet', 'location': [1, 0, 0],
                    'profile': [[0.0, 0.0], [0.3, 0.0], [0.3, 0.8]], 'thickness': 0.02,
                }},
                {'kind': 'create_sweep', 'target': None, 'parameters': {
                    'name': 'Handle', 'alias': 'handle', 'location': [0, 1, 0],
                    'path': [[0, 0, 0], [0.5, 0, 0.2], [0.5, 0, 0.6]], 'profile_preset': 'CIRCLE',
                }},
                {'kind': 'mesh_cleanup', 'target': '$goblet', 'parameters': {
                    'shade_mode': 'AUTO_SMOOTH', 'add_weighted_normal': True,
                }},
                {'kind': 'mesh_bridge_fill', 'target': OBJ, 'parameters': {
                    'operation': 'CAP_HOLES', 'auto_boundary_loops': True,
                }},
            ],
        })
        self.assertEqual(len(prog['operations']), 4)
        checks = derived_checks.derive_checks(prog['operations'])
        names = {(c['target'], c['expected']) for c in checks if c['kind'] == 'object_name'}
        self.assertIn(('$goblet', 'Goblet'), names)
        self.assertIn(('$handle', 'Handle'), names)


class AuditC03RegressionTests(unittest.TestCase):
    def test_closed_sweep_seam_continuity_and_linear_subdivision(self):
        ring_path = [[0, 0, 0], [2, 0, 0], [2, 2, 0], [0, 2, 0]]
        # Closed path refuses mismatched start/end scale, non-periodic scale_curve, non-2pi twist
        for bad in (
            {'path': ring_path, 'closed_path': True, 'scale_start': 1.0, 'scale_end': 1.5},
            {'path': ring_path, 'closed_path': True, 'scale_curve': [1.0, 1.4, 0.8]},
            {'path': ring_path, 'closed_path': True, 'twist': math.pi},
            {'path': ring_path, 'closed_path': True, 'twist': 1.5 * math.pi},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation({'kind': 'create_sweep', 'target': None, 'parameters': bad})

        # Valid closed-path periodic scale_curve & full 2*pi multiple twist pass
        for good in (
            {'path': ring_path, 'closed_path': True, 'twist': 2.0 * math.pi},
            {'path': ring_path, 'closed_path': True, 'twist': -4.0 * math.pi},
            {'path': ring_path, 'closed_path': True, 'scale_curve': [1.0, 1.5, 1.0]},
        ):
            op = validate_operation({'kind': 'create_sweep', 'target': None, 'parameters': good})
            self.assertTrue(op['parameters']['closed_path'])

        # Sparse 2-point linear path with twist or scale_curve gets subdivided stations + accurate counts
        from angelo_agent import action_parametric_checks
        op_lin = validate_operation({'kind': 'create_sweep', 'target': None, 'parameters': {
            'path': [[0, 0, 0], [4, 0, 0]], 'interpolation': 'LINEAR',
            'twist': 2.0 * math.pi, 'scale_curve': [1.0, 2.0, 0.5, 1.0],
        }})
        raw_pts = action_parametric_math.sample_path(op_lin['parameters']['path'], 'LINEAR', 4, closed=False)
        pts = action_parametric_checks.subdivide_sweep_stations(
            raw_pts, closed=False, twist=op_lin['parameters']['twist'],
            scale_curve=op_lin['parameters']['scale_curve'],
        )
        self.assertGreaterEqual(len(pts), 13)
        self.assertGreaterEqual(estimated_work(op_lin)['vertices'], len(pts) * 16)

        # Dense Catmull-Rom 64-pt path x 16 subdivs (1009 stations) x 64-seg RING (128 profile verts = 129,152 verts)
        # MUST NOT be undercounted at preflight by capping at 512 stations!
        dense_path = [[float(i), math.sin(i * 0.2), 0.0] for i in range(64)]
        op_dense = validate_operation({'kind': 'create_sweep', 'target': None, 'parameters': {
            'path': dense_path, 'interpolation': 'CATMULL_ROM', 'path_subdivisions': 16,
            'profile_preset': 'RING', 'profile_segments': 64,
        }})
        w_dense = estimated_work(op_dense)
        self.assertEqual(w_dense['vertices'], 1009 * 128)
        self.assertGreater(w_dense['vertices'], 100000)
        sampled_dense = action_parametric_math.sample_path(dense_path, 'CATMULL_ROM', 16, closed=False)
        sub_dense = action_parametric_checks.subdivide_sweep_stations(sampled_dense, closed=False)
        self.assertEqual(len(sub_dense), 1009)
        self.assertEqual(action_parametric_checks.sweep_station_count(len(sampled_dense)), len(sub_dense))

        # SHOULD-4: Small-twist (twist=0.1) straight 2-point RECT sweep uses exact shared twist step rule (3 stations = 12 verts)!
        op_small_tw = validate_operation({'kind': 'create_sweep', 'target': None, 'parameters': {
            'path': [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]], 'interpolation': 'LINEAR',
            'profile_preset': 'RECT', 'twist': 0.1,
        }})
        raw_tw = action_parametric_math.sample_path(op_small_tw['parameters']['path'], 'LINEAR', 4, closed=False)
        sub_tw = action_parametric_checks.subdivide_sweep_stations(raw_tw, closed=False, twist=0.1)
        self.assertEqual(len(sub_tw), 3)
        self.assertEqual(estimated_work(op_small_tw)['vertices'], 12)

    def test_degenerate_reversing_collinear_and_float32_collapsed_paths_refused(self):
        for bad in (
            {'path': [[50000.0, 0.0, 0.0], [50000.0005, 0.0, 0.0], [50001.0, 0.0, 0.0]]},
            {'path': [[0.0, 0.0, 1000.0], [0.0, 0.0, 999.99999], [0.0, 0.0, 998.0]]},
            {'path': [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 0.0, 0.0]]},
            {'path': [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]},
            {'path': [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [2.0, 0.0, 0.0]], 'closed_path': True},
            # Self-intersecting bowtie & crossing polygon profiles
            {'path': [[0, 0, 0], [0, 0, 2]], 'profile_points': [[0, 0], [1, 1], [1, 0], [0, 1]]},
            {'path': [[0, 0, 0], [0, 0, 2]], 'profile_points': [[0, 0], [3, 2], [0, 2], [1, 0]]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation({'kind': 'create_sweep', 'target': None, 'parameters': bad})

    def test_triangulation_tiny_scale_and_256_vert_concave_performance(self):
        import time
        # Tiny 1e-6 radius 64-gon must yield exact 62 triangles and conserve area
        tiny = [(1e-6 * math.cos(2 * math.pi * i / 64), 1e-6 * math.sin(2 * math.pi * i / 64)) for i in range(64)]
        tris = action_parametric_math.triangulate_polygon_2d(tiny)
        self.assertEqual(len(tris), 62)
        expected_area = action_parametric_math.polygon_signed_area_2d(tiny)
        tri_area = sum(0.5 * action_parametric_math._cross2d(tiny[a], tiny[b], tiny[c]) for a, b, c in tris)
        self.assertAlmostEqual(tri_area / expected_area, 1.0, places=5)

        # Crossing polygon, invalid lathe offset, and invalid sweep path raise RefusalError(code='VALIDATION').
        from angelo_agent import action_parametric_checks
        from angelo_agent.refusal_codes import RefusalError
        with self.assertRaises(RefusalError) as ctx_cap:
            action_parametric_math.triangulate_polygon_2d([(0.0, 0.0), (3.0, 2.0), (0.0, 2.0), (1.0, 0.0)])
        self.assertEqual(ctx_cap.exception.code, 'VALIDATION')
        with self.assertRaises(RefusalError) as ctx_lathe:
            action_parametric_math.offset_lathe_profile([(0.0, 0.0), (0.5, 0.0), (0.0, 0.5), (0.5, 1.0)], 0.1)
        self.assertEqual(ctx_lathe.exception.code, 'VALIDATION')
        with self.assertRaises(RefusalError) as ctx_sweep:
            action_parametric_checks.validate_sweep_path_3d(
                [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 0.0)], closed=False,
            )
        self.assertEqual(ctx_sweep.exception.code, 'VALIDATION')
        sub_sq = [(0.0, 0.0), (0.5, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
        sub_tris = action_parametric_math.triangulate_polygon_2d(sub_sq)
        self.assertEqual(len(sub_tris), 3)
        sub_area = sum(0.5 * action_parametric_math._cross2d(sub_sq[a], sub_sq[b], sub_sq[c]) for a, b, c in sub_tris)
        self.assertAlmostEqual(sub_area, 1.0, places=6)

        # A concave star triangulates in quadratic work (O(n^2) reflex set). Counted, never timed (``thread_work``,
        # the machine_clock rule): doubling the star from 128 to 256 vertices makes 3.9 times the Python and C calls
        # as written (the ear and reflex checks are calls), a cubic triangulation about 8 times, so a growth above 5
        # fails on every machine alike. Calls, not instructions: the interpreter's adaptive specialization moves the
        # instruction count of one run with what ran before it (751,020 or 1,023,197 for the same 128-vertex star).
        def star(count):
            return [((1.0 if i % 2 == 0 else 0.45) * math.cos(2.0 * math.pi * i / count),
                     (1.0 if i % 2 == 0 else 0.45) * math.sin(2.0 * math.pi * i / count)) for i in range(count)]
        half_tris, half = thread_work.count(lambda: action_parametric_math.triangulate_polygon_2d(star(128)))
        s_tris, full = thread_work.count(lambda: action_parametric_math.triangulate_polygon_2d(star(256)))
        self.assertEqual(len(half_tris), 126)
        self.assertEqual(len(s_tris), 254)
        self.assertLessEqual(full.calls + full.c_calls, 5 * (half.calls + half.c_calls), (half, full))

    def test_lathe_meridian_pinch_angle_snap_and_accurate_edge_counts(self):
        # Angle snap near 2*pi (6.283 and 6.28 rad) closes cleanly to exact 2*pi; 6.0 stays partial
        for near_full in (6.283, 6.28):
            op_snap = validate_operation({'kind': 'create_lathe', 'target': None, 'parameters': {
                'profile': [[0.0, 0.0], [0.5, 0.0], [0.5, 1.0]], 'segments': 32, 'angle': near_full,
            }})
            self.assertAlmostEqual(op_snap['parameters']['angle'], 2.0 * math.pi, places=6)
        op_part = validate_operation({'kind': 'create_lathe', 'target': None, 'parameters': {
            'profile': [[0.0, 0.0], [0.5, 0.0], [0.5, 1.0]], 'segments': 32, 'angle': 6.0,
        }})
        self.assertAlmostEqual(op_part['parameters']['angle'], 6.0, places=6)

        # Exact edge count for 32-seg 2-ring solid lathe (>= 96 edges: 2*32 rings + 32 longitudinal)
        op_cyl = validate_operation({'kind': 'create_lathe', 'target': None, 'parameters': {
            'profile': [[0.5, 0.0], [0.5, 1.0]], 'segments': 32, 'cap_ends': False,
        }})
        self.assertGreaterEqual(estimated_work(op_cyl)['edges'], 96)

        # Open flat disk sheet with cap_ends=False allowed; capped radial disk (zero volume) refused!
        op_disk = validate_operation({'kind': 'create_lathe', 'target': None, 'parameters': {
            'profile': [[0.0, 0.0], [1.0, 0.0]], 'cap_ends': False,
        }})
        self.assertFalse(op_disk['parameters']['cap_ends'])

        # Miniature 1e-4 radius lathe succeeds with scale-relative pole epsilon
        op_mini = validate_operation({'kind': 'create_lathe', 'target': None, 'parameters': {
            'profile': [[0.0, 0.0], [1e-4, 0.0], [1e-4, 2e-4], [0.0, 2e-4]],
        }})
        self.assertIsNone(op_mini['target'])

        # Valid closed lathe profiles with one or more contiguous axis boundary segments (>= 2 pts each) are accepted!
        for valid_closed in (
            [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
            [[0.0, 0.0], [0.0, 0.5], [0.0, 1.0], [1.0, 1.0], [1.0, 0.0]],
            [[0.0, 0.0], [2.0, 0.0], [2.0, 3.0], [0.0, 3.0], [0.0, 2.0], [1.0, 2.0], [1.0, 1.0], [0.0, 1.0]],
        ):
            op_cl = validate_operation({'kind': 'create_lathe', 'target': None, 'parameters': {
                'profile': valid_closed, 'closed_profile': True,
            }})
            self.assertTrue(op_cl['parameters']['closed_profile'])

        # Refusals: interior axis pinch, isolated/split closed-profile axis touch, crossing meridian, zero-area disk
        for bad in (
            {'profile': [[0.0, 0.0], [0.5, 0.0], [0.0, 0.5], [0.5, 1.0], [0.0, 1.0]]},
            {'profile': [[1.0, 0.0], [0.0, 1.0], [1.0, 2.0]]},
            {'profile': [[0.0, 0.0], [1.0, 0.5], [1.0, -0.5]], 'closed_profile': True},
            {'profile': [[0.0, 0.0], [1.0, 0.0], [0.0, 0.5], [1.0, 1.0], [0.0, 1.0]], 'closed_profile': True},
            {'profile': [[0.0, 0.0], [1.0, 0.0]], 'cap_ends': True},
            {'profile': [[0.0, 0.0], [1.0, 0.0], [0.5, 1.0], [0.5, -0.5]]},
            {'profile': [[0.0, 0.0], [0.5, 0.0], [0.2, 0.0]], 'closed_profile': True},
            {'profile': [[0.0, 0.0], [0.5, 0.0], [0.05, 0.5], [0.5, 1.0]], 'thickness': 0.1},
            {'profile': [[1.0, 0.0], [0.1, 1.0], [1.0, 2.0]], 'thickness': 0.2},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation({'kind': 'create_lathe', 'target': None, 'parameters': bad})

    def test_hygiene_empty_selection_refusals_mode_params_and_cross_op_contracts(self):
        # Explicit empty selections refused (never broaden destructively)
        for bad in (
            {'operation': 'BRIDGE_LOOPS', 'edge_indices': []},
            {'operation': 'CAP_HOLES', 'edge_indices': []},
            {'operation': 'SOLIDIFY_SHELL', 'face_indices': []},
            {'operation': 'POKE', 'face_indices': []},
            {'operation': 'BRIDGE_LOOPS', 'auto_boundary_loops': False},
            {'operation': 'POKE', 'cuts': 2},
            {'operation': 'CAP_HOLES', 'thickness': 0.2},
            {'operation': 'GRID_FILL', 'twist_offset': 1},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation({'kind': 'mesh_bridge_fill', 'target': OBJ, 'parameters': bad})

        # Idempotent revalidation on canonical mesh_bridge_fill
        op_ok = validate_operation({'kind': 'mesh_bridge_fill', 'target': OBJ, 'parameters': {
            'operation': 'SOLIDIFY_SHELL', 'thickness': 0.05,
        }})
        self.assertEqual(validate_operation(op_ok), op_ok)

        # create_lathe & create_sweep are in _SLOTLESS_MAKERS (linked copies + uniform material allowed!)
        prog = validate_program('angelo_scene_program', {
            'mode': 'APPLY',
            'operations': [
                {'kind': 'create_lathe', 'target': None, 'parameters': {
                    'alias': 'cup', 'profile': [[0.0, 0.0], [0.3, 0.0], [0.3, 0.6]], 'thickness': 0.03,
                }},
                {'kind': 'object_duplicate', 'target': None, 'parameters': {
                    'source': '$cup', 'alias': 'cup2', 'linked': True,
                }},
                {'kind': 'material_pbr_preset', 'target': '$cup', 'parameters': {
                    'preset': 'CERAMIC', 'name': 'CupClay', 'also': ['$cup2'],
                }},
            ],
        })
        self.assertEqual(len(prog['operations']), 3)

        # FLESH colliders: None explicit clear is preserved (not stripped by without_nulls)
        flesh_clear = validate_operation({
            'kind': 'modifier_configure', 'target': OBJ,
            'parameters': {'modifier': 'Flesh', 'type': 'FLESH', 'settings': {'colliders': None}},
        })
        self.assertIn('colliders', flesh_clear['parameters']['settings'])
        self.assertIsNone(flesh_clear['parameters']['settings']['colliders'])
        self.assertEqual(validate_operation(flesh_clear), flesh_clear)

        # NIT & SHOULD-2: mesh_cleanup tool note exposes mesh-local adaptive tolerances, wire-only preservation, & nesting cap.
        from angelo_agent.action_mesh_hygiene_spec import HYGIENE_NOTES
        note = HYGIENE_NOTES['mesh_cleanup']
        self.assertIn('adaptive', note)
        self.assertIn('mesh-local', note)
        self.assertNotIn('sub-meter', note)
        self.assertIn('wire-only', note)
        self.assertIn('LIMIT_EXCEEDED', note)

        # Omitting colliders does not inject colliders: None
        flesh_keep = validate_operation({
            'kind': 'modifier_configure', 'target': OBJ,
            'parameters': {'modifier': 'Flesh', 'type': 'FLESH', 'settings': {'strength': 1.2}},
        })
        self.assertNotIn('colliders', flesh_keep['parameters']['settings'])


if __name__ == '__main__':
    unittest.main()
