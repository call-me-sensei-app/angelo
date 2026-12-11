# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged refusal authority: fixable input, native invariants, and bounded work.

Production functions run against small stand-ins; these tests do not validate
Blender's operators, isolation, Undo, or native shape-key clamping.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace as NS
from unittest.mock import Mock, patch

from addon_stand_in_import import import_against_stand_ins

ADDON = Path(__file__).resolve().parents[3] / 'scripts/addons_core/angelo_agent'
sys.path.insert(0, str(ADDON.parent))
from angelo_agent.refusal_codes import RefusalError, refusal_code  # noqa: E402


def load_kernel(name, stubs):
    package = sys.modules['angelo_agent']
    before = dict(vars(package))
    spec = importlib.util.spec_from_file_location('angelo_agent._test_' + name, ADDON / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    try:
        for full_name in stubs:
            prefix, sep, attr = full_name.partition('.')
            if prefix == 'angelo_agent' and sep and '.' not in attr and attr in vars(package):
                delattr(package, attr)
        with patch.dict(sys.modules, stubs):
            spec.loader.exec_module(module)
    finally:
        for key in list(vars(package)):
            if key not in before:
                delattr(package, key)
        for key, value in before.items():
            if vars(package).get(key) is not value:
                setattr(package, key, value)
    return module


def context_stand_in(base=None, **overrides):
    """Stand-in for ``angelo_agent.action_context`` keeping every real helper unless overridden."""
    if base is None:
        base = load_kernel('action_context', {'bpy': NS(), 'numpy': NS(), 'mathutils': NS(Vector=tuple)})
    values = {name: value for name, value in vars(base).items() if not name.startswith('__')}
    values.update(overrides)
    return NS(**values)


class ShapeKey:
    name = 'Shape'
    slider_min = 0.
    slider_max = 1.

    def __init__(self, ignore=False):
        self.ignore, self.writes, self._value = ignore, 0, 0.

    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, value):
        self.writes += 1
        if not self.ignore:
            self._value = value


class ShapeKeyRefusalTests(unittest.TestCase):
    def setUp(self):
        context = context_stand_in(_mesh=lambda *args: None, _readback=lambda *args, **kwargs: kwargs)
        self.kernel = load_kernel('action_animation', {'bpy': NS(), 'angelo_agent.action_context': context})

    def apply(self, block, value, *, add=False):
        key = NS(key_blocks={'Shape': block} if not add else {}, reference_key=object(), animation_data=None)
        mesh = NS(vertices=[None] * 3, shape_keys=key)
        obj = NS(shape_key_add=lambda **kwargs: block)
        params = {'name': 'Shape', 'value': value, 'frame': None, 'slider_min': 0., 'slider_max': 1.}
        with patch.object(self.kernel, '_shape_keys', return_value=(mesh, key)):
            operation = {'parameters': params}
            return (self.kernel.add_shape_key if add else self.kernel.set_shape_key)(None, obj, operation)

    def test_out_of_range_add_and_set_are_correctable_before_value_assignment(self):
        for add in (False, True):
            with self.subTest(add=add):
                block = ShapeKey()
                with self.assertRaises(RefusalError) as raised:
                    self.apply(block, 2., add=add)
                self.assertEqual(refusal_code(raised.exception), 'VALIDATION')
                self.assertEqual(block.writes, 0)

    def test_in_range_ignored_write_is_an_internal_fault(self):
        for add in (False, True):
            with self.subTest(add=add):
                block = ShapeKey(ignore=True)
                with self.assertRaises(RefusalError) as raised:
                    self.apply(block, .5, add=add)
                self.assertEqual(refusal_code(raised.exception), 'INTERNAL_ERROR')
                self.assertEqual(block.writes, 1)

    def test_in_range_set_still_returns_the_written_value(self):
        block = ShapeKey()
        self.assertEqual(self.apply(block, .5)['value'], .5)
        self.assertEqual(block.writes, 1)


class StageGuardRefusalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kernel = load_kernel('action_context', {
            'bpy': NS(), 'numpy': NS(), 'mathutils': NS(Vector=tuple),
        })

    def test_unowned_data_never_becomes_an_input_correction(self):
        block = type('Block', (), {'library': None})()
        with self.assertRaises(RefusalError) as raised:
            self.kernel.StagedActionContext.require_private(NS(owned_ids=set()), block)
        self.assertEqual(refusal_code(raised.exception), 'INTERNAL_ERROR')

    def test_selected_index_outside_the_mesh_is_correctable(self):
        with self.assertRaises(RefusalError) as raised:
            self.kernel._selected([object()], [1])
        self.assertEqual(refusal_code(raised.exception), 'VALIDATION')

    def test_topology_generation_mismatch_requires_fresh_observation(self):
        obj = object()
        operation = {'kind': 'mesh_extrude', 'parameters': {
            'face_indices': [0], 'index_scope': 'CURRENT', 'topology_step': 1}}
        with self.assertRaises(RefusalError) as raised:
            self.kernel._guard_index_scope(NS(topology_versions={obj: 2}), obj, operation)
        self.assertEqual(refusal_code(raised.exception), 'STALE_REVISION')

    def test_existing_subdivision_limit_is_a_bounded_input_refusal(self):
        mesh = Mock(return_value=NS(loops=[None] * 24))
        context = context_stand_in(self.kernel, _mesh=mesh,
                                   _counts=lambda mesh: {'vertices': 8, 'edges': 12, 'faces': 6},
                                   _require_subdivision=lambda levels: None)
        kernel = load_kernel('action_budget', {
            'angelo_agent.action_context': context,
            'angelo_agent.action_node_graphs': NS(_node_parameters=lambda *args: {}),
        })
        obj = type('Object', (), {'modifiers': [NS(type='SUBSURF', levels=4, render_levels=4)]})()
        with self.assertRaises(RefusalError) as raised:
            kernel._modifier_bound(None, obj)
        self.assertEqual(refusal_code(raised.exception), 'LIMIT_EXCEEDED')
        mesh.assert_called_once_with(None, obj, readonly=True)

    def test_action_budget_loads_under_both_loaders_and_checks_collider_counts(self):
        kernel = load_kernel('action_budget', {
            'angelo_agent.action_context': context_stand_in(self.kernel, _require_subdivision=lambda levels: None),
            'angelo_agent.action_node_graphs': NS(_node_parameters=lambda *args: {}),
        })
        self.assertIs(kernel._check_counts, self.kernel._check_counts)
        oversized = NS(type='MESH', name='Collider', modifiers=[],
                       data=NS(vertices=[None] * (self.kernel.MAX_VERTICES + 1), edges=[], polygons=[], loops=[]))
        with self.assertRaisesRegex(RefusalError, 'Native base mesh topology exceeds') as raised:
            kernel.flesh_collider_work([oversized])
        self.assertEqual(refusal_code(raised.exception), 'LIMIT_EXCEEDED')

        fake_bpy = ModuleType('bpy')
        fake_bpy.types = ModuleType('bpy.types')
        fake_bpy.props = ModuleType('bpy.props')
        with patch.dict(sys.modules, {'numpy': NS(), 'mathutils': NS(Vector=tuple)}):
            context_mod, budget_mod = import_against_stand_ins(fake_bpy, ['action_context', 'action_budget'])
        self.assertIs(budget_mod._check_counts, context_mod._check_counts)


    def test_a_beveled_collider_is_charged_as_w4_charged_it(self):
        """Reviews of 46484ba7a97 (MUST 2) and d8a439be85a: a still collider with a small Bevel, a custom profile
        too (its points are in the revision), is charged by W4's bound (``bevel_factor``) and admitted; 9 segments
        or a Bevel that takes the colliders past the evaluated topology budget is refused before anything is
        staged."""
        kernel = load_kernel('action_budget', {
            'angelo_agent.action_context': context_stand_in(self.kernel, _require_subdivision=lambda levels: None),
            'angelo_agent.action_node_graphs': NS(_node_parameters=lambda *args: {}),
        })

        def collider(segments=2, profile='SUPERELLIPSE', vertices=8, edges=12, faces=6):
            bevel = NS(type='BEVEL', segments=segments, profile_type=profile, miter_outer='MITER_SHARP',
                       miter_inner='MITER_SHARP')
            return NS(type='MESH', name='Chair', modifiers=[bevel], data=NS(
                vertices=[None] * vertices, edges=[None] * edges, polygons=[None] * faces, loops=[None] * faces * 4))

        work, count = kernel.flesh_collider_work([collider()])
        self.assertEqual((work, count), (24 * kernel.bevel_factor(2), 1))
        with self.assertRaises(RefusalError) as raised:
            kernel.flesh_collider_work([collider(segments=9)])
        self.assertEqual(refusal_code(raised.exception), 'LIMIT_EXCEEDED')
        self.assertEqual(kernel.flesh_collider_work([collider(profile='CUSTOM')]), (24 * kernel.bevel_factor(2), 1))
        dense = collider(segments=8, vertices=6000, edges=12000, faces=6000)   # Within the base mesh limits alone.
        with self.assertRaisesRegex(RefusalError, 'BVHs exceed the evaluated topology budget') as raised:
            kernel.flesh_collider_work([dense])
        self.assertEqual(refusal_code(raised.exception), 'LIMIT_EXCEEDED')


    def test_a_still_colliders_stack_is_charged_by_r11s_bounds_in_order(self):
        """Reviews of a4ea29ae04e (MUST) and d8a439be85a (option A): a Mirror then a two-segment Bevel is charged both
        factors; a bisect is charged 4 more (cut and corner counts); Screw, Triangulate, Edge Split, Wireframe,
        Skin, Complex Solidify and the deform types are charged from Blender's output counts, Remesh (first in the
        stack) from the base mesh's local extents, a Surface from its grid; Multires, Geometry Nodes, Boolean, a
        Remesh after other modifiers, Array caps or fitting, Text and Metaball colliders are refused with reasons."""
        kernel = load_kernel('action_budget', {
            'angelo_agent.action_context': context_stand_in(self.kernel, _require_subdivision=lambda levels: None),
            'angelo_agent.action_node_graphs': NS(_node_parameters=lambda *args: {}),
        })

        def mod(kind, **values):
            return NS(type=kind, **values)

        def chair(*modifiers):
            return NS(type='MESH', name='Chair', modifiers=list(modifiers), dimensions=(1, 1, 1), data=NS(
                vertices=[None] * 8, edges=[None] * 12, polygons=[None] * 6, loops=[None] * 24))

        mirror = dict(use_axis=(True, False, False), use_bisect_axis=(False, False, False))
        bevel = mod('BEVEL', segments=2, profile_type='SUPERELLIPSE', miter_outer='MITER_SHARP',
                    miter_inner='MITER_SHARP')
        work, count = kernel.flesh_collider_work([chair(mod('MIRROR', **mirror), bevel)])
        self.assertEqual((work, count), (24 * 2 * kernel.bevel_factor(2), 1))
        cut = dict(mirror, use_bisect_axis=(True, False, False))
        self.assertEqual(kernel.flesh_collider_work([chair(mod('MIRROR', **cut))])[0], 24 * 2 * 4)
        self.assertEqual(kernel.flesh_collider_work([chair(mod('SOLIDIFY'), mod('WELD'))])[0], 24 * 4)
        about_other = mod('MIRROR', bl_rna=NS(properties=[NS(identifier='mirror_object', type='POINTER',
                                                                fixed_type=NS(identifier='Object'))]),
                          mirror_object=NS(name='Pivot'), **mirror)
        # A Mirror about another (still) object: its pivot is staged and fenced (program_flesh); the factor is the same.
        self.assertEqual(kernel.flesh_collider_work([chair(about_other)])[0], 24 * 2)
        capped = mod('ARRAY', fit_type='FIXED_COUNT', count=2, start_cap=NS(name='Cap'), end_cap=None)
        # Option A step 2 (review of d8a439be85a, MUSTs 3-4): every kind the typed budget admitted, each charged from
        # Blender's own output counts.
        factors = {'SCREW': (dict(steps=4, render_steps=4, iterations=1), 3 * 5),
                   'TRIANGULATE': ({}, 4), 'EDGE_SPLIT': ({}, 3), 'WIREFRAME': ({}, 16), 'SKIN': ({}, 5420),
                   'SOLIDIFY': (dict(solidify_mode='NON_MANIFOLD'), 16), 'WAVE': ({}, 1)}
        for kind, (values, factor) in factors.items():
            with self.subTest(admitted=kind):
                self.assertEqual(kernel.flesh_collider_work([chair(mod(kind, **values))])[0], 24 * factor)
        screw = mod('SCREW', steps=16, render_steps=64, iterations=2)   # The larger of the two step counts, iterated.
        self.assertEqual(kernel.flesh_collider_work([chair(screw)])[0], 24 * 3 * ((64 + 1) * 2 - 1))
        cube = [NS(co=(x, y, z)) for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)]

        def remeshed(*modifiers):
            obj = chair(*modifiers)
            obj.data.vertices = cube
            return obj

        voxel = mod('REMESH', mode='VOXEL', voxel_size=.5)
        self.assertEqual(kernel.flesh_collider_work([remeshed(voxel)])[0], 12 * (2 + 4) ** 3)   # Local extents.
        self.assertEqual(kernel.flesh_collider_work([remeshed(mod('REMESH', mode='SHARP', octree_depth=3))])[0],
                         12 * 9 ** 3)
        # tk-flesh4 MUST 2: each stack Blender evaluates is charged over its enabled modifiers, the larger kept: a
        # Remesh off in the viewport hands Subdivision the whole input there. A Remesh can pass its input through.
        hidden = mod('REMESH', mode='VOXEL', voxel_size=.5, show_viewport=False)
        subsurf = mod('SUBSURF', levels=2, render_levels=2)
        self.assertEqual(kernel.flesh_collider_work([remeshed(hidden, subsurf)])[0], 12 * 6 ** 3 * 16)
        dense = remeshed(hidden, subsurf)
        dense.data.polygons = [None] * 16000
        with self.assertRaisesRegex(RefusalError, 'topology budget'):   # The review's 16,000-quad proxy.
            kernel.flesh_collider_work([dense])
        # The first Voxel Remesh receives the state Blender evaluates from the shape keys (review tk-flesh7 MUST 3):
        # an unweighted sliding key keeps the cube's size, a stretch widens it, and a vertex-group-weighted key is
        # bounded by its sign (any weight from 0 to 1).
        basis = NS(data=cube)

        def keyed(shape, **block):
            obj = remeshed(voxel)
            obj.data.shape_keys = NS(use_relative=True, reference_key=basis, key_blocks=[basis, NS(
                data=[NS(co=shape(*vertex.co)) for vertex in cube], value=1.0, mute=False, relative_key=basis,
                **block)])
            return obj

        slide = lambda x, y, z: (x + 1.5, y, z)
        self.assertEqual(kernel.flesh_collider_work([keyed(slide)])[0], 12 * 6 ** 3)
        self.assertEqual(kernel.flesh_collider_work([keyed(lambda x, y, z: (3 * x, y, z))])[0], 12 * 10 * 6 * 6)
        self.assertEqual(kernel.flesh_collider_work([keyed(slide, vertex_group='Proxy')])[0], 12 * 9 * 6 * 6)
        # Review tk-flesh9 MUST 2: Show Shape Key and relative keys use actual vertex group weights and Blender's
        # missing-group full-weight fallback; a partial-weight key still spans the full blend, while uniform 1.0 or
        # missing-group weights keep a translated cube's unit size (96,000 at voxel 1/16).
        unit_cube = [NS(co=(x, y, z), groups=[]) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]
        unit_basis = NS(data=unit_cube)
        far_slide = lambda x, y, z: (x + 6.0, y, z)
        fine_voxel = mod('REMESH', mode='VOXEL', voxel_size=1.0 / 16.0)

        def weighted_locked(group_name, group_present=True, weights=None):
            verts = []
            for idx, v in enumerate(unit_cube):
                gs = [] if weights is None else [NS(group=0, weight=weights[idx])]
                verts.append(NS(co=v.co, groups=gs))
            obj = NS(type='MESH', name='Locked', modifiers=[fine_voxel],
                     vertex_groups=([NS(name=group_name, index=0)] if group_present else []),
                     show_only_shape_key=True,
                     data=NS(vertices=verts, edges=[None] * 12, polygons=[None] * 6, loops=[None] * 24))
            slide_block = NS(data=[NS(co=far_slide(*v.co)) for v in unit_cube], value=1.0, mute=False,
                             relative_key=unit_basis, vertex_group=group_name)
            obj.data.shape_keys = NS(use_relative=True, reference_key=unit_basis, key_blocks=[unit_basis, slide_block])
            obj.active_shape_key = slide_block
            return obj

        self.assertEqual(kernel.flesh_collider_work([weighted_locked('All', True, [1.0] * 8)])[0], 96000)
        self.assertEqual(kernel.flesh_collider_work([weighted_locked('Missing', False)])[0], 96000)
        self.assertEqual(kernel.flesh_collider_work([weighted_locked('EmptyDvert', True, None)])[0], 96000)
        partial = weighted_locked('Half', True, [1.0 if v.co[0] > 0 else 0.0 for v in unit_cube])
        with self.assertRaisesRegex(RefusalError, 'topology budget'):
            kernel.flesh_collider_work([partial])
        # Review tk-flesh8 MUST 2 (minimal stand-ins without vertex_groups fall back conservatively):
        locked = keyed(slide, vertex_group='Proxy')
        locked.show_only_shape_key, locked.active_shape_key = True, locked.data.shape_keys.key_blocks[1]
        self.assertEqual(kernel.flesh_collider_work([locked])[0], 12 * 9 * 6 * 6)
        locked.active_shape_key.vertex_group = ''
        self.assertEqual(kernel.flesh_collider_work([locked])[0], 12 * 6 ** 3)
        locked.active_shape_key.mute = True
        self.assertEqual(kernel.flesh_collider_work([locked])[0], 12 * 6 ** 3)
        legacy = remeshed(voxel)
        legacy.parent, legacy.parent_type = NS(name='Path'), ''   # A saved Curve deform parent RNA cannot name.
        with self.assertRaisesRegex(RefusalError, 'Voxel Remesh after'):
            kernel.flesh_collider_work([legacy])
        skinned = remeshed(voxel)
        skinned.parent, skinned.parent_type = NS(name='Rig'), 'ARMATURE'   # A virtual Armature deforms it first.
        with self.assertRaisesRegex(RefusalError, 'Voxel Remesh after') as raised:
            kernel.flesh_collider_work([skinned])
        self.assertEqual(refusal_code(raised.exception), 'UNSUPPORTED')
        # MUST 6: an octree Remesh holds its fixed grid after any bounded prefix.
        sharp = mod('REMESH', mode='SHARP', octree_depth=3)
        self.assertEqual(kernel.flesh_collider_work([remeshed(mod('MIRROR', **mirror), sharp)])[0], 12 * 9 ** 3)
        bad_curve = NS(name='BadCurve', type='CURVE', modifiers=[mod('SUBSURF')])
        refusals = [(capped, 'UNSUPPORTED', 'Array caps'),
                    (mod('ARRAY', fit_type='FIT_CURVE', fit_length=10.0, use_constant_offset=True,
                         constant_offset_displace=(1.0, 0.0, 0.0), curve=bad_curve), 'UNSUPPORTED', 'fitted'),
                    (mod('ARRAY', fit_type='FIXED_COUNT', count=2048), 'LIMIT_EXCEEDED', 'Array count'),
                    (mod('MULTIRES', levels=1), 'UNSUPPORTED', 'sculpt displacement'),
                    (mod('NODES'), 'UNSUPPORTED', 'Geometry Nodes'), (mod('BOOLEAN'), 'UNSUPPORTED', 'operands'),
                    (mod('OCEAN'), 'UNSUPPORTED', 'not supported')]
        for refused, code, words in refusals:
            with self.subTest(modifier=refused.type, code=code):
                with self.assertRaisesRegex(RefusalError, words) as raised:
                    kernel.flesh_collider_work([chair(refused)])
                self.assertEqual(refusal_code(raised.exception), code)
        # v2.4.0 Flesh unblocks: Voxel Remesh after an extent-bounded Mirror is now soundly bounded, while
        # Voxel Remesh after an extent-unbounded modifier (e.g. Displace) still refuses as UNSUPPORTED.
        self.assertGreater(kernel.flesh_collider_work([remeshed(mod('MIRROR', **mirror), voxel)])[0], 0)
        unbounded_displace = mod('DISPLACE', strength=1.0, mid_level=0.5, direction='NORMAL', space='LOCAL')
        with self.assertRaisesRegex(RefusalError, 'Remesh after other modifiers') as raised:
            kernel.flesh_collider_work([remeshed(unbounded_displace, voxel)])
        self.assertEqual(refusal_code(raised.exception), 'UNSUPPORTED')
        surface = NS(type='SURFACE', name='Sheet', modifiers=[], data=NS(splines=[NS(
            point_count_u=4, point_count_v=4, resolution_u=4, resolution_v=4)]))
        self.assertEqual(kernel.flesh_collider_work([surface]), (4 * 17 * 17 + 2 * 34 + 8, 1))
        def curve(modifiers=(), **data):
            fields = dict(bevel_object=None, taper_object=None, bevel_mode='ROUND', bevel_depth=0.05,
                          bevel_resolution=2, extrude=0.0, splines=[NS(type='POLY', points=[None] * 4,
                                                                         bezier_points=[], resolution_u=12)])
            fields.update(data)
            return NS(type='CURVE', name='Rail', modifiers=list(modifiers), data=NS(**fields))

        ring = 4 * 3 + 2   # A round bevel at resolution 2.
        self.assertEqual(kernel.flesh_collider_work([curve()]), (4 * 4 * (ring + 2) + 10 * ring + 8, 1))
        bezier = curve(splines=[NS(type='BEZIER', bezier_points=[None] * 3, points=[], resolution_u=12)])
        self.assertEqual(kernel.flesh_collider_work([bezier])[0], 4 * 37 * (ring + 2) + 10 * ring + 8)
        filled = curve(dimensions='2D', fill_mode='BOTH', bevel_depth=0.0)   # Self-crossing outlines: quadratic.
        self.assertEqual(kernel.flesh_collider_work([filled])[0], 4 * 4 * (1 + 2) + 10 + 8 + 24 * (4 + 4 * 3 // 2))
        # Review tk-flesh5 MUST 7: Sweep Line fills the outline samples (linear); Delaunay adds crossings per fill
        # group (one material's outlines), so two materials' outlines never pair. The review's 17-point SVG outline.
        outline = [NS(type='BEZIER', bezier_points=[None] * 17, points=[], resolution_u=12, material_index=0)]
        svg = curve(dimensions='2D', fill_mode='BOTH', bevel_depth=0.0, fill_solver='SWEEP_LINE', splines=outline)
        self.assertEqual(kernel.flesh_collider_work([svg])[0], 4 * 205 * 3 + 18 + 24 * 205)
        strips = [NS(type='POLY', points=[None] * 4, bezier_points=[], resolution_u=12, material_index=index % 2)
                  for index in range(4)]
        grouped = curve(dimensions='2D', fill_mode='BOTH', bevel_depth=0.0, fill_solver='CDT', splines=strips)
        self.assertEqual(kernel.flesh_collider_work([grouped])[0], 4 * (4 * 4 * 3 + 18) + 2 * 24 * (8 + 8 * 7 // 2))
        # MUST 6: each axis reads its own render resolution (Blender builds pntsu·resolu by pntsv·resolv points).
        for render_u, render_v in ((0, 64), (64, 0)):
            with self.subTest(render_u=render_u, render_v=render_v):
                patch_ = NS(type='SURFACE', name='Patch', modifiers=[], data=NS(
                    render_resolution_u=render_u, render_resolution_v=render_v, splines=[NS(
                        point_count_u=13, point_count_v=13, resolution_u=12, resolution_v=12)]))
                built = 4 * (13 * 12 - 1) * (13 * 64 - 1)   # Its render grid's quads, in loop-scale units.
                with self.assertRaisesRegex(RefusalError, 'topology budget'):
                    kernel.flesh_collider_work([patch_])
                self.assertGreaterEqual(kernel.surface_collider_work(patch_), built)
        for ignored in ('ARMATURE', 'LATTICE', 'GREASEPENCIL', 'CURVES', 'VOLUME', 'POINTCLOUD', 'EMPTY'):
            with self.subTest(ignored=ignored):   # MOD_flesh presses with none of them: skipped, never refused.
                self.assertEqual(kernel.flesh_collider_work([NS(type=ignored, name='Other', modifiers=[])]), (0, 0))
        # tk-flesh4 MUST 6: a bevel object's outline samples are each ring's points; a taper object adds none.
        outline = NS(type='CURVE', modifiers=[], data=NS(render_resolution_u=0, splines=[
            NS(type='BEZIER', bezier_points=[None] * 4, points=[], resolution_u=3, use_cyclic_u=True)]))
        profiled = curve(bevel_mode='OBJECT', bevel_object=outline, taper_object=outline)
        self.assertEqual(kernel.flesh_collider_work([profiled])[0], 4 * 4 * (13 + 2) + 10 * 13 + 8)
        # Review tk-flesh7 MUST 2: Fill Caps fills the profile at each end of an open path, each end its own fill
        # (Delaunay: crossings quadratic in the ring; Sweep Line: linear); a cyclic path has no ends.
        path = [NS(type='POLY', points=[None] * 4, bezier_points=[], resolution_u=12, use_cyclic_u=False)]
        sweep = 4 * 4 * (13 + 2) + 10 * 13 + 8
        for solver, cap in (('CDT', 24 * (13 + 13 * 12 // 2)), ('SWEEP_LINE', 24 * 13)):
            capped_profile = curve(bevel_mode='OBJECT', bevel_object=outline, use_fill_caps=True, fill_solver=solver,
                                   splines=path)
            with self.subTest(solver=solver):
                self.assertEqual(kernel.flesh_collider_work([capped_profile])[0], sweep + 2 * cap)
        ring_path = [NS(type='POLY', points=[None] * 4, bezier_points=[], resolution_u=12, use_cyclic_u=True)]
        self.assertEqual(kernel.flesh_collider_work([curve(bevel_mode='OBJECT', bevel_object=outline,
                                                           use_fill_caps=True, splines=ring_path)])[0], sweep)
        # Review tk-flesh9 MUST 3: a swept 2D curve emits only DL_SURF, never plain-path DL_POLY outlines. A closed
        # profile around a cyclic 2D path (a gasket) emits no fill outlines at all; open profile parts along cyclic
        # paths emit outlines grouped by material and fill side (BOTH = 2 sides, FRONT/BACK = 1 side).
        outline.data.splines[0].use_cyclic_u = True
        gasket = curve(bevel_mode='OBJECT', bevel_object=outline, dimensions='2D', fill_mode='BOTH', fill_solver='CDT',
                       splines=ring_path)
        self.assertEqual(kernel.flesh_collider_work([gasket])[0], sweep)
        # Review tk-flesh9 MUST 3 exact scenario: closed 4-point profile around cyclic 4-point Bezier path at res 64.
        quad_prof = NS(type='CURVE', modifiers=[], data=NS(render_resolution_u=0, extrude=0.0, bevel_depth=0.0, splines=[
            NS(type='POLY', points=[None] * 4, bezier_points=[], resolution_u=1, use_cyclic_u=True)]))
        dense_ring = [NS(type='BEZIER', bezier_points=[None] * 4, points=[], resolution_u=64, use_cyclic_u=True)]
        dense_gasket = curve(bevel_mode='OBJECT', bevel_object=quad_prof, dimensions='2D', fill_mode='BOTH',
                             fill_solver='CDT', splines=dense_ring)
        self.assertEqual(kernel.flesh_collider_work([dense_gasket])[0], 6216)
        # Open profile part on cyclic path: grouped by material and fill side (BOTH = 2*12, FRONT = 1*12).
        outline.data.splines[0].use_cyclic_u = False
        two_mats = [NS(type='POLY', points=[None] * 4, bezier_points=[], resolution_u=12, use_cyclic_u=True,
                       material_index=i) for i in (0, 1)]
        open_both = curve(bevel_mode='OBJECT', bevel_object=outline, dimensions='2D', fill_mode='BOTH',
                          fill_solver='CDT', splines=two_mats)
        open_front = curve(bevel_mode='OBJECT', bevel_object=outline, dimensions='2D', fill_mode='FRONT',
                           fill_solver='CDT', splines=two_mats)
        one_side = 12 * (4 + 4 * 3 // 2)
        self.assertEqual(kernel.flesh_collider_work([open_both])[0], 2 * sweep + 2 * (2 * one_side))
        self.assertEqual(kernel.flesh_collider_work([open_front])[0], 2 * sweep + 2 * one_side)
        for refused, words in ((curve(modifiers=[mod('SMOOTH')]), 'its modifiers'),
                               (curve(bevel_mode='OBJECT', bevel_object=NS(type='MESH', modifiers=[])),
                                'not a modifier-free Curve'),
                               (curve(taper_object=NS(type='CURVE', modifiers=[mod('SMOOTH')])),
                                'not a modifier-free Curve'),
                               (curve(bevel_mode='PROFILE'), 'profile bevel'),
                               (NS(type='FONT', name='Sign', modifiers=[]), 'only meshes, curves and surfaces'),
                               (NS(type='META', name='Blob', modifiers=[]), 'only meshes, curves and surfaces')):
            with self.subTest(curve=words):
                with self.assertRaisesRegex(RefusalError, words) as raised:
                    kernel.flesh_collider_work([refused])
                self.assertEqual(refusal_code(raised.exception), 'UNSUPPORTED')


    def test_what_colliders_read_is_charged_and_target_deforms_and_textures_admitted(self):
        """Opus collider review B4 and Q3 (option A step 3): Curve and Shrinkwrap are deforms (×1) with their targets
        staged; a Displace texture is admitted unless its image moves; what the colliders read is charged against
        the same budget: a target mesh by its stack, lattice points, bones, an Empty nothing."""
        kernel = load_kernel('action_budget', {
            'angelo_agent.action_context': context_stand_in(self.kernel, _require_subdivision=lambda levels: None),
            'angelo_agent.action_node_graphs': NS(_node_parameters=lambda *args: {}),
        })

        def mesh(name='Target', *modifiers, vertices=8):
            return NS(type='MESH', name=name, modifiers=list(modifiers), data=NS(
                vertices=[None] * vertices, edges=[None] * 12, polygons=[None] * 6, loops=[None] * 24))

        for kind in ('CURVE', 'SHRINKWRAP'):
            self.assertEqual(kernel.flesh_collider_work([mesh('Chair', NS(type=kind))])[0], 24)

        def texture(source):
            return NS(image=NS(source=source), bl_rna=NS(identifier='ImageTexture'))

        def displace(value):
            prop = NS(identifier='texture', type='POINTER', fixed_type=NS(identifier='Texture'))
            return NS(type='DISPLACE', texture=value, bl_rna=NS(properties=[prop]))

        value = texture('FILE')
        value.users = 1
        self.assertEqual(kernel.flesh_collider_work([mesh('Chair', displace(value))])[0], 24)
        moving = texture('MOVIE')
        moving.users = 1
        with self.assertRaisesRegex(RefusalError, 'moving image') as raised:
            kernel.flesh_collider_work([mesh('Chair', displace(moving))])
        self.assertEqual(refusal_code(raised.exception), 'UNSUPPORTED')
        lattice = NS(type='LATTICE', name='Cage', data=NS(points_u=4, points_v=4, points_w=4))
        rig = NS(type='ARMATURE', name='Rig', data=NS(bones=[None] * 20))
        empty = NS(type='EMPTY', name='Pivot')
        self.assertEqual(kernel.flesh_dependency_work([mesh('Target', NS(type='SUBSURF', levels=1, render_levels=1)),
                                                       lattice, rig, empty], 100), 100 + 24 * 4 + 64 + 20)
        for refused, words, code in ((mesh('Target', NS(type='NODES')), 'Geometry Nodes', 'UNSUPPORTED'),
                                     (NS(type='SPEAKER_X', name='Odd'), 'not supported', 'UNSUPPORTED'),
                                     (mesh('Huge', vertices=600000), 'exceed', 'LIMIT_EXCEEDED')):
            with self.subTest(dependency=refused.name):
                with self.assertRaisesRegex(RefusalError, words) as raised:
                    kernel.flesh_dependency_work([refused])
                self.assertEqual(refusal_code(raised.exception), code)


    def test_tracking_constraints_that_read_scene_defaults_are_found(self):
        """tk-flesh4 SHOULD 3: a Follow Track or Object Solver with no camera of its own projects through the scene
        camera, and any with the active clip reads the scene's clip; a private stage scene has neither, so admission
        names that constraint (object or bone). Explicit clip and camera pointers are ordinary dependencies."""
        from angelo_agent.action_flesh_dependencies import scene_default_reads

        def obj(*constraints, bone=()):
            return NS(constraints=list(constraints), pose=NS(bones=[NS(constraints=list(bone))]) if bone else None)

        explicit = NS(type='FOLLOW_TRACK', use_active_clip=False, camera=NS(name='Cam'))
        self.assertIsNone(scene_default_reads(obj(explicit, NS(type='COPY_LOCATION'))))
        self.assertIsNone(scene_default_reads(obj(NS(type='CAMERA_SOLVER', use_active_clip=False))))
        self.assertIsNone(scene_default_reads(obj(NS(type='FOLLOW_TRACK', use_active_clip=False, camera=NS(),
                                                     use_3d_position=False, frame_method='STRETCH'))))
        for implicit in (NS(type='FOLLOW_TRACK', use_active_clip=False, camera=None),
                         NS(type='FOLLOW_TRACK', use_active_clip=False, camera=NS(), use_3d_position=False,
                            frame_method='CROP'),
                         NS(type='OBJECT_SOLVER', use_active_clip=False, camera=None),
                         NS(type='CAMERA_SOLVER', use_active_clip=True)):
            with self.subTest(kind=implicit.type):
                self.assertIs(scene_default_reads(obj(explicit, implicit)), implicit)
                self.assertIs(scene_default_reads(obj(bone=(implicit,))), implicit)

    def test_step_four_bounds_hold_what_blender_builds(self):
        """Opus collider review A1, A2, A4, Q2 and R2 (option A step 4): Decimate Collapse is charged 4 (it
        triangulates first); a collider's Subdivision is held at its render levels; a custom profile with free or
        aligned handles is refused (their positions are not in the revision); mitered Bevels follow the derived
        constant from 6 segments; the body budget charges a bisect, Solidify, Triangulate and Collapse the same way,
        and a mirrored, solidified or triangulated body before Flesh is a bounded contact prefix."""
        mesh = Mock(return_value=NS(loops=[None] * 24))
        context = context_stand_in(self.kernel, _mesh=mesh, _counts=lambda mesh: {'vertices': 8, 'edges': 12, 'faces': 6},
                                   _require_subdivision=lambda levels: None)
        kernel = load_kernel('action_budget', {
            'angelo_agent.action_context': context,
            'angelo_agent.action_node_graphs': NS(_node_parameters=lambda *args: {}),
        })

        def chair(*modifiers):
            return NS(type='MESH', name='Chair', modifiers=list(modifiers), data=NS(
                vertices=[None] * 8, edges=[None] * 12, polygons=[None] * 6, loops=[None] * 24))

        collapse = NS(type='DECIMATE', decimate_type='COLLAPSE', ratio=.5)
        self.assertEqual(kernel.flesh_collider_work([chair(collapse)])[0], 24 * 4)
        planar = NS(type='DECIMATE', decimate_type='DISSOLVE', ratio=1.0)
        self.assertEqual(kernel.flesh_collider_work([chair(planar)])[0], 24)
        rendered = NS(type='SUBSURF', levels=1, render_levels=3)
        self.assertEqual(kernel.flesh_collider_work([chair(rendered)])[0], 24 * 4 ** 3)
        point = lambda kind: NS(handle_type_1=kind, handle_type_2='AUTO')
        for kind, refused in (('AUTO', False), ('VECTOR', False), ('FREE', True), ('ALIGN', True)):
            bevel = NS(type='BEVEL', segments=2, profile_type='CUSTOM', miter_outer='MITER_SHARP',
                       miter_inner='MITER_SHARP', custom_profile=NS(points=[point('AUTO'), point(kind)]))
            with self.subTest(handles=kind):
                if refused:
                    with self.assertRaisesRegex(RefusalError, 'free or aligned handles'):
                        kernel.flesh_collider_work([chair(bevel)])
                else:
                    self.assertEqual(kernel.flesh_collider_work([chair(bevel)])[0], 24 * kernel.bevel_factor(2))
        for segments in range(1, 9):
            with self.subTest(segments=segments):
                self.assertGreaterEqual(kernel.bevel_factor(segments, True), 7 * segments * segments / 3 + 3 * segments)
                self.assertGreaterEqual(kernel.bevel_factor(segments, True), 2 * (segments + 1) ** 2 + 4)
        body = type('Object', (), {'modifiers': [
            NS(type='MIRROR', use_axis=[True, False, False], use_bisect_axis=[True, False, False]),
            NS(type='SOLIDIFY', solidify_mode='EXTRUDE'), NS(type='TRIANGULATE'), collapse]})()
        self.assertEqual(kernel._modifier_bound(None, body), 24 * 2 * 4 * 4 * 4 * 4)
        self.assertEqual(kernel._modifier_bound(None, type('Object', (), {'modifiers': [
            NS(type='SOLIDIFY', solidify_mode='NON_MANIFOLD')]})()), 24 * 16)
        self.assertEqual(kernel._modifier_bound(None, type('Object', (), {'modifiers': [
            NS(type='SCREW', steps=4, render_steps=8, iterations=2, object=None)]})()), 24 * 3 * ((8 + 1) * 2 - 1))
        for prefix in ('MIRROR', 'MULTIRES', 'BEVEL', 'ARRAY', 'SOLIDIFY', 'TRIANGULATE'):
            with self.subTest(prefix=prefix):
                self.assertIn(prefix, kernel.FLESH_BOUNDED_PREFIX)
        # Review tk-flesh5 MUST 8: a free or aligned profile handle before Flesh is outside the body's revision.
        for kind, refused in (('AUTO', False), ('FREE', True), ('ALIGN', True)):
            bevel = NS(type='BEVEL', segments=2, profile_type='CUSTOM', miter_outer='MITER_SHARP',
                       miter_inner='MITER_SHARP', custom_profile=NS(points=[point('AUTO'), point(kind)]))
            for stack in ([bevel, NS(type='FLESH', collection=None)], [NS(type='FLESH', collection=None), bevel]):
                body = type('Object', (), {'modifiers': stack})()
                with self.subTest(handles=kind, flesh_first=stack[0].type == 'FLESH'):
                    if refused and stack[0] is bevel:
                        with self.assertRaisesRegex(RefusalError, 'free or aligned handles') as raised:
                            kernel._modifier_bound(None, body)
                        self.assertEqual(refusal_code(raised.exception), 'UNSUPPORTED')
                    else:
                        self.assertEqual(kernel._modifier_bound(None, body), 24 * kernel.bevel_factor(2))

    def test_contact_work_refusal_reports_charge_limit_collections_and_recovery(self):
        """Review tk-flesh9 MUST 4: a 50,000-unit body with 5 low-poly colliders fits topology but hits 8,250,000
        contact checks against 6,500,000; both retained stacks and prospective assignments (with hidden staged
        collection names) report the charge, limit, contributing collection(s), and recovery guidance."""
        mesh_obj = NS(loops=[None] * 50000)
        ctx_mod = context_stand_in(self.kernel, _mesh=lambda ctx, obj, readonly=False: mesh_obj,
                                   _counts=lambda mesh: {'vertices': 12500, 'edges': 25000, 'faces': 12500},
                                   _require_subdivision=lambda levels: None)
        kernel = load_kernel('action_budget', {
            'angelo_agent.action_context': ctx_mod,
            'angelo_agent.action_node_graphs': NS(_node_parameters=lambda *args: {}),
        })
        five = [NS(type='MESH', name=f'C{i}', modifiers=[], data=NS(
            vertices=[None] * 8, edges=[None] * 12, polygons=[None] * 6, loops=[None] * 24)) for i in range(5)]
        # Retained stack (live collection name) + shared stage accumulator [0, {}]:
        live_col = NS(name='Contact', all_objects=five)
        body = Mock(type='MESH', name='Body', modifiers=[NS(type='FLESH', collection=live_col)])
        live_ctx = NS(assert_staged=lambda obj: obj, flesh_members=lambda obj, mod: five)
        with self.assertRaises(RefusalError) as raised:
            kernel._modifier_bound(live_ctx, body, contact_checks=[0, {}])
        msg = str(raised.exception)
        self.assertEqual(refusal_code(raised.exception), 'LIMIT_EXCEEDED')
        for words in ('8,250,000', '6,500,000', "'Contact'", 'input density', 'collider count', 'script'):
            self.assertIn(words, msg)
        # Prospective assignment on stage (hidden private collection name mapped back to live 'Contact'):
        staged_col = NS(name='__angelo_clone_abcd1234_Contact', all_objects=five,
                        get=lambda key, default=None: 201 if key == '_angelo_stage_reference_uid' else default)
        staged_body = Mock(type='MESH', name='Body', modifiers=[NS(type='FLESH', collection=staged_col)])
        staged_ctx = NS(assert_staged=lambda obj: obj,
                        collider_binding=NS(memberships=(('Contact', 201, (), ()),)))
        with self.assertRaises(RefusalError) as raised2:
            kernel._modifier_bound(staged_ctx, staged_body, prospective=True)
        msg2 = str(raised2.exception)
        self.assertEqual(refusal_code(raised2.exception), 'LIMIT_EXCEEDED')
        self.assertNotIn('__angelo_clone_', msg2)
        for words in ('8,250,000', '6,500,000', "'Contact'", 'input density', 'collider count', 'script'):
            self.assertIn(words, msg2)

    def test_two_point_cyclic_poly_profile_charges_fill_outline(self):
        """Review tk-flesh10 SHOULD 1: Blender marks a 2-point cyclic POLY spline as open DL_SEGM (displist.cc:247),
        so sweeping it around a 2D cyclic path emits fill outlines, whereas a 3-point cyclic POLY gasket does not."""
        deps = load_kernel('action_flesh_dependencies', {})

        def make_curve(profile_points):
            prof_spline = NS(type='POLY', points=[None] * profile_points, use_cyclic_u=True, resolution_u=1)
            profile = NS(type='CURVE', modifiers=[], data=NS(splines=[prof_spline], extrude=0.0, bevel_depth=0.0))
            path_spline = NS(type='BEZIER', bezier_points=[None] * 4, use_cyclic_u=True, resolution_u=16,
                             material_index=0)
            path_data = NS(splines=[path_spline], dimensions='2D', fill_mode='BOTH', fill_solver='CDT',
                           bevel_mode='OBJECT', bevel_object=profile, taper_object=None, use_fill_caps=False,
                           bevel_depth=0.0, extrude=0.0, render_resolution_u=0)
            return NS(name='Gasket', type='CURVE', modifiers=[], data=path_data)

        closed_3 = deps.curve_collider_work(make_curve(3))
        open_2 = deps.curve_collider_work(make_curve(2))
        self.assertGreater(open_2, closed_3 + 40000,
                           "2-point cyclic POLY profile must charge 2D sweep fill outlines (DL_SEGM)")
        # Review tk-flesh11 SHOULD 2: 2-point cyclic BEZIER with VECTOR handles also emits 2 samples (DL_SEGM):
        def make_bezier_curve(handle_type):
            pts = [NS(handle_left_type=handle_type, handle_right_type=handle_type) for _ in range(2)]
            prof_spline = NS(type='BEZIER', bezier_points=pts, use_cyclic_u=True, resolution_u=4)
            profile = NS(type='CURVE', modifiers=[], data=NS(splines=[prof_spline], extrude=0.0, bevel_depth=0.0,
                                                             render_resolution_u=0))
            path_spline = NS(type='BEZIER', bezier_points=[None] * 4, use_cyclic_u=True, resolution_u=16,
                             material_index=0)
            path_data = NS(splines=[path_spline], dimensions='2D', fill_mode='BOTH', fill_solver='CDT',
                           bevel_mode='OBJECT', bevel_object=profile, taper_object=None, use_fill_caps=False,
                           bevel_depth=0.0, extrude=0.0, render_resolution_u=0)
            return NS(name='BezierGasket', type='CURVE', modifiers=[], data=path_data)

        self.assertGreater(deps.curve_collider_work(make_bezier_curve('VECTOR')),
                           deps.curve_collider_work(make_bezier_curve('AUTO')) + 40000)

    def test_bind_resolves_explicit_collection_link_by_uid(self):
        """Review tk-flesh10 SHOULD 2: explicit collection_link destinations resolve by UID, so linking into an
        unrelated local collection sharing a name with a linked collider child is not falsely refused."""
        class HashNS(NS):
            __hash__ = object.__hash__
            def as_pointer(self):
                return id(self)

        linked_child = HashNS(name='Shared', session_uid=101, library=object(), objects=[], children=[],
                              all_objects=[])
        local_unrelated = HashNS(name='Shared', session_uid=202, library=None, objects=[], children=[],
                                 all_objects=[])
        contact = HashNS(name='Contact', session_uid=100, library=None, objects=[], children=[linked_child],
                         all_objects=[])
        master = HashNS(name='Scene Collection', session_uid=1, library=None, objects=[],
                        children=[contact, local_unrelated], all_objects=[])
        scene = HashNS(name='Scene', collection=master,
                       render=HashNS(use_simplify=False, simplify_subdivision=6,
                                     simplify_subdivision_render=6, simplify_child_particles=1.0,
                                     simplify_child_particles_render=1.0,
                                     fps=24, fps_base=1.0, frame_map_old=100, frame_map_new=100))
        body = HashNS(name='Body', type='MESH', modifiers=[
            HashNS(type='FLESH', name='Flesh', collection=contact)])
        prop = HashNS(name='Prop', type='MESH', modifiers=[])
        orig = {'body': body, 'prop': prop}
        program_ok = {
            'write_set': [{'handle': 'prop'}],
            'operations': [{'kind': 'collection_link', 'target': 'prop',
                            'parameters': {'collection': 'Shared', 'mode': 'LINK', 'create': False}}],
        }
        program_bad = {
            'write_set': [{'handle': 'prop'}],
            'operations': [{'kind': 'collection_link', 'target': 'prop',
                            'parameters': {'collection': 'Contact', 'mode': 'LINK', 'create': False}}],
        }
        fake_bpy = HashNS(types=HashNS(), props=HashNS(),
                          data=HashNS(collections=[contact, linked_child, local_unrelated]))
        pf, pj, sl, aom, pcg = import_against_stand_ins(
            fake_bpy,
            ('program_flesh', 'program_jobs', 'stage_links', 'action_object_management', 'program_collection_guard'),
            {'mathutils': HashNS(Vector=tuple, Matrix=HashNS(Identity=lambda n: None), Euler=tuple)})
        pkg = sys.modules['angelo_agent']
        pkg_before = dict(vars(pkg))
        try:
            with patch.object(sl, 'available', return_value=True), \
                    patch.object(pf, '_geometry', return_value=()), \
                    patch.dict(sys.modules, {
                        'bpy': fake_bpy,
                        'angelo_agent.stage_links': sl,
                        'angelo_agent.action_object_management': aom,
                        'angelo_agent.program_collection_guard': pcg,
                    }):
                binding = pf.bind(scene, orig, program_ok, [10000, 100000], {})
                self.assertIsNotNone(binding)
                # Linking into the actual local protected collection 'Contact' still refuses:
                with self.assertRaises(pj.ProgramError):
                    pf.bind(scene, orig, program_bad, [10000, 100000], {})
        finally:
            for key in list(vars(pkg)):
                if key not in pkg_before:
                    delattr(pkg, key)
            for key, value in pkg_before.items():
                if vars(pkg).get(key) is not value:
                    setattr(pkg, key, value)

    def test_packed_mismatch_source_uses_files_and_cold_packed_meters_before_hashing(self):
        """Review tk-flesh10 MUST 1 & tk-flesh11 SHOULDs 1/3/4: count-mismatched packed UDIM and packed SEQUENCE
        fall back to disk stamps in _source, while a matching cold packed image meters headers BEFORE NATIVE.packed."""
        import hashlib, tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'mm.1001.png'
            p.write_bytes(b'hello')
            calls = []
            layout_ok = [False]
            native = NS(
                packed_layout_matches=lambda img: layout_ok[0],
                packed=lambda img: calls.append('packed') or [(1001, 0, 5, b'\x00' * 16)],
                holds=lambda img: False,
                meter=lambda img, user, frame, tiles, limit=-1: (
                    calls.append('meter'), (_ for _ in ()).throw(OverflowError('over budget'))),
                pixels=lambda *a: calls.append('pixels') or [],
            )
            fake_bpy = NS(
                types=NS(ID=type('ID', (), {})),
                props=NS(),
                data=NS(colorspace=NS(working_space='Linear')),
                path=NS(abspath=lambda raw, library=None: raw),
            )
            (ebi,) = import_against_stand_ins(fake_bpy, ('export_baked_images',))
            ebi.NATIVE = native
            img = NS(source='TILED', type='IMAGE', filepath=str(p), filepath_raw=str(p), library=None,
                     is_multiview=False, has_data=False, packed_files=[NS(size=5), NS(size=5)],
                     tiles=[NS(number=1001, is_generated_tile=False, generated_type='BLANK',
                               generated_color=(0, 0, 0, 1), generated_width=32, generated_height=32,
                               use_generated_float=False)])
            # 1) Count mismatch -> disk files, never calls packed:
            src = ebi._source(img, None, 1, [1001], None)
            self.assertEqual(src[-1][0], 'files')
            self.assertNotIn('packed', calls)
            # 2) Sequence with stale packed_files -> disk files even if packed_layout_matches returns True:
            layout_ok[0] = True
            seq = NS(source='SEQUENCE', type='IMAGE', filepath=str(p), filepath_raw=str(p), library=None,
                     is_multiview=False, has_data=False, packed_files=[NS(size=5)], tiles=[])
            seq_src = ebi._source(seq, None, 1, [0], None)
            self.assertEqual(seq_src[-1][0], 'files')
            self.assertNotIn('packed', calls)
            # 3) Matching packed layout -> _held meters headers BEFORE calling packed (tk-flesh11 SHOULD 4):
            with self.assertRaises(OverflowError):
                ebi._held(img, None, 1, hashlib.blake2b(digest_size=16), None, max_bytes=100)
            self.assertEqual(calls, ['meter'], 'Cold matching packed read must meter before hashing packed files')

    def test_pose_mode_is_allowed_by_flesh_mode_guards(self):
        """G5 & tk-flesh11 MUST 1: Pose Mode uses global Undo, resolves an unambiguous rig-driven mesh when only the
        rig is selected, and stays empty (for popup choice) when multiple driven meshes qualify."""
        class HashNS(NS):
            __hash__ = object.__hash__

        rig = HashNS(name='Rig', type='ARMATURE', mode='POSE', library=None, session_uid=1, modifiers=[])
        mesh_data = HashNS(is_editmode=False, library=None, override_library=None)
        body = HashNS(name='Body', type='MESH', mode='OBJECT', library=None, session_uid=2, data=mesh_data,
                      modifiers=[HashNS(type='ARMATURE', object=rig, show_viewport=True, show_render=True)])
        # Viewport-off, render-on baked reference mesh must still be ignored (tk-flesh13 MUST 2):
        disabled_ref = HashNS(name='BakedRef', type='MESH', mode='OBJECT', library=None, session_uid=3, data=mesh_data,
                              modifiers=[HashNS(type='ARMATURE', object=rig, show_viewport=False, show_render=True)])
        jacket = HashNS(name='1001', type='MESH', mode='OBJECT', library=None, session_uid=4, data=mesh_data,
                        modifiers=[HashNS(type='ARMATURE', object=rig, show_viewport=True, show_render=True)])
        local_chair = HashNS(name='Chair', type='MESH', mode='OBJECT', library=None, session_uid=10, data=mesh_data,
                             modifiers=[])
        linked_chair = HashNS(name='Chair', type='MESH', mode='OBJECT', library=HashNS(filepath='//chair_lib.blend'),
                              session_uid=20, data=mesh_data, modifiers=[])

        class FakeObjects(list):
            def get(self, key):
                if isinstance(key, tuple):
                    name, lib_path = key
                    return next((o for o in self if o.name == name
                                 and (getattr(o.library, 'filepath', None) if o.library else None) == lib_path), None)
                return next((o for o in self if o.name == key), None)

        fake_props = NS(StringProperty=lambda **k: None, FloatProperty=lambda **k: None,
                        BoolProperty=lambda **k: None, EnumProperty=lambda **k: None)
        fake_types = NS(Operator=object, Panel=object)
        objs_one = [rig, body, disabled_ref, local_chair, linked_chair]
        view_layer_one = NS(objects=type('ObjList', (list,), {'active': rig})(objs_one))
        ctx_one = NS(view_layer=view_layer_one, scene=NS(objects=objs_one),
                     selected_objects=[rig, local_chair, linked_chair], window=None)
        fake_bpy = NS(
            context=ctx_one,
            data=NS(objects=FakeObjects(objs_one + [jacket])),
            types=fake_types,
            props=fake_props,
            app=NS(translations=NS(pgettext_iface=lambda s: s, pgettext_rpt=lambda s: s)),
        )
        fb, fl = import_against_stand_ins(
            fake_bpy, ('flesh_body', 'flesh'),
            {'mathutils': NS(Vector=tuple), 'mathutils.bvhtree': NS(BVHTree=object)})
        self.assertIsNone(fl.editing(ctx_one))
        # Viewport-off Armature mesh is ignored; Body is unambiguously selected along with BOTH Chair identities:
        self.assertEqual(fl.selection(ctx_one), ([body], [local_chair, linked_chair]))
        offered = []

        class FakeLayout:
            def operator(self, idname, text='', translate=True):
                item = NS(idname=idname, text=text, translate=translate)
                offered.append(item)
                return item

        objs_two = [rig, body, disabled_ref, jacket, local_chair, linked_chair]
        view_layer_two = NS(objects=type('ObjList', (list,), {'active': rig})(objs_two))
        ctx_two = NS(view_layer=view_layer_two, scene=NS(objects=objs_two),
                     selected_objects=[rig, local_chair, linked_chair], window=None,
                     window_manager=NS(popup_menu=lambda draw, title='': draw(NS(layout=FakeLayout()), None)))
        self.assertEqual(fl.selection(ctx_two), ([], [local_chair, linked_chair]))
        op_inst = NS(bl_idname='angelo.flesh', body='', colliders='',
                     strength=-1.0, collider_influence=-1.0, card=False)
        self.assertEqual(fl.ANGELO_OT_flesh.invoke(op_inst, ctx_two, None), {'INTERFACE'})
        self.assertEqual({item.text for item in offered}, {'Body', '1001'})
        num_item = next(item for item in offered if item.text == '1001')
        self.assertFalse(hasattr(num_item, 'body_uid'))
        self.assertEqual(num_item.body, '["1001"]')
        self.assertEqual(num_item.colliders, '[["Chair", null], ["Chair", "//chair_lib.blend"]]')
        self.assertEqual(fl._named(num_item.body), [jacket])
        self.assertEqual(fl._named(num_item.colliders), [local_chair, linked_chair])
        fb.check_mode(NS(name='Rig', mode='POSE', data=NS(is_editmode=False)))
        with self.assertRaises(fb.Refused):
            fb.check_mode(NS(name='Body', mode='SCULPT', data=NS(is_editmode=False)))
        sculpt_ctx = NS(view_layer=NS(objects=[NS(name='Body', mode='SCULPT')]), window=None)
        self.assertEqual(fl.editing(sculpt_ctx), 'Body')


class InversionRefusalTests(unittest.TestCase):
    def setUp(self):
        context = context_stand_in(_mesh=lambda *args: None, _readback=lambda *args, **kwargs: kwargs,
                                   _set_initial_transform=lambda *args: None)
        self.kernel = load_kernel('action_object', {
            'bpy': NS(), 'mathutils': NS(Euler=tuple, Vector=tuple, Matrix=NS(Identity=lambda size: None)),
            'angelo_agent.action_context': context,
            'angelo_agent.action_budget': NS(_update_stage=lambda context: None),
            'angelo_agent.action_edit_context': NS(_edit_override=lambda *args: None),
        })

    def refusal(self, matrix, *, constraint):
        class Constraints(list):
            def get(self, name):
                return None

            def new(self, kind):
                return NS()

        obj = NS(parent=None, constraints=Constraints(), matrix_world=NS(copy=lambda: None))
        context = NS(resolve=lambda reference: NS(matrix_world=matrix))
        with patch.object(self.kernel, '_dependency_reaches', return_value=False):
            with self.assertRaises(RefusalError) as raised:
                if constraint:
                    params = {'target': '$parent', 'name': 'Child', 'type': 'CHILD_OF', 'influence': 1.,
                              'owner_space': 'WORLD', 'target_space': 'WORLD', 'settings': {
                                  'use_location': [True] * 3, 'use_rotation': [True] * 3,
                                  'use_scale': [True] * 3, 'set_inverse': True}}
                    self.kernel._constraint(context, obj, {'parameters': params})
                else:
                    self.kernel._parent(context, obj, {'parameters': {'parent': '$parent', 'keep_transform': True}})
        return raised.exception

    def test_singular_input_is_correctable_in_both_inverse_paths(self):
        def fail():
            raise ValueError('native inverse failed')

        for constraint in (False, True):
            with self.subTest(constraint=constraint):
                error = self.refusal(NS(inverted=fail, determinant=lambda: 0.), constraint=constraint)
                self.assertEqual(refusal_code(error), 'VALIDATION')
                self.assertIsInstance(error.__cause__, ValueError)

    def test_inversion_failure_without_exact_finite_zero_stays_unknown(self):
        def fail():
            raise ValueError('singular matrix')

        def missing():
            raise AttributeError('diagnostic unavailable')

        matrices = [NS(inverted=fail), NS(inverted=fail, determinant=missing)]
        matrices += [NS(inverted=fail, determinant=lambda value=value: value)
                     for value in (1., 1e-300, float('nan'), float('inf'), False, '0')]
        for constraint in (False, True):
            for matrix in matrices:
                with self.subTest(constraint=constraint, matrix=matrix):
                    self.assertEqual(refusal_code(self.refusal(matrix, constraint=constraint)), 'UNKNOWN')

    def test_existing_typed_error_is_not_reclassified_by_a_zero_determinant(self):
        def fail():
            raise RefusalError('native fault', code='INTERNAL_ERROR')

        for constraint in (False, True):
            matrix = NS(inverted=fail, determinant=lambda: 0.)
            self.assertEqual(refusal_code(self.refusal(matrix, constraint=constraint)), 'INTERNAL_ERROR')


if __name__ == '__main__':
    unittest.main()
