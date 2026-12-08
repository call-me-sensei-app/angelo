# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Factory-startup Blender regressions & benchmarks for v2.3.0 modeling ergonomics.

Covers:
1. Axis- and bound-relative semantic face/edge selectors (presets, coord ranges, between_faces, outer_rim).
2. Declarative spatial placement (object_align) and exact read-only inspection (mesh_section, mesh_clearance).
3. Strict-by-default MANIFOLD booleans, disjoint cutter batching, coplanar cleanup and rollback readback.
4. Forgiving schema aliases, bare selector shortcuts, parametric PIPE primitive and linear/radial patterns.
5. Incremental delta turn context on multi-object Blender scenes.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
from pathlib import Path
import time
import uuid

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))

from program_qa_helpers import commit_fixture_job  # noqa: E402
from angelo_agent import (  # noqa: E402
    action_boolean_ops,
    action_spatial,
    change_feed,
    native_programs,
    scene_queries,
    scene_validation,
    tool_specs,
    turn_context,
    turn_context_delta,
)
from angelo_agent.action_budget import _update_stage  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.action_kernels import StagedActionContext, apply_operation  # noqa: E402
from angelo_agent.legacy_names import PROGRAM_STAGE  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

assert '--factory-startup' in sys.argv and bpy.app.background

checks = []
benchmarks = {}


def check(label, condition=True):
    assert condition, f'FAILED CHECK: {label}'
    checks.append(label)


def commit_program(window, args, *, invalidate=True):
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message='w2 modeling test')
    if invalidate:
        scene_queries.invalidate()
    canonical = tool_specs.validate_call('angelo_scene_program', args)
    approved = native_programs.precondition(window, 'angelo_scene_program', canonical)
    job = native_programs.begin(window, 'angelo_scene_program', canonical, approved_obligations=approved.obligations)
    staged = {}
    for _ in range(4096):
        staged = job.poll()
        if staged.get('final') or staged.get('ready_to_commit'):
            break
    if staged.get('ready_to_commit'):
        commit_fixture_job(job)
        staged = job.result or staged
    bpy.context.view_layer.update()
    return staged


def make_stage(name='W2 Stage'):
    scene = bpy.data.scenes.new(name)
    collection = bpy.data.collections.new(name + ' Collection')
    scene.collection.children.link(collection)
    scene[PROGRAM_STAGE[0]] = uuid.uuid4().hex
    return StagedActionContext(scene, collection)


def cleanup_stage(ctx):
    scene = ctx.scene
    collection = ctx.collection
    objs = list(scene.objects)
    for o in objs:
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.data.scenes.remove(scene)
    if collection.name in bpy.data.collections:
        bpy.data.collections.remove(collection)


def run_op(ctx, kind, parameters, target=None):
    return apply_operation(ctx, validate_operation({'kind': kind, 'target': target, 'parameters': parameters}))


def mesh_volume(obj):
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        return abs(bm.calc_volume())
    finally:
        bm.free()


def run_selector_tests():
    ctx = make_stage('Selector Stage')
    try:
        # 1a. Cube extruded with bare "top" string shortcut + inset "max_z"
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'box', 'size': 2.0})
        box = ctx.resolve('$box')
        run_op(ctx, 'mesh_extrude', {'face_selector': 'top', 'translation': [0.0, 0.0, 1.0]}, '$box')
        inv = action_boolean_ops.mesh_invariants(box.data)
        lo, hi = action_spatial.world_bounds(box)
        check('selector_extrude_top_height', abs((hi[2] - lo[2]) - 3.0) < 1e-5 and inv['watertight'])

        f_before = len(box.data.polygons)
        run_op(ctx, 'mesh_inset', {'face_selector': 'max_z', 'thickness': 0.2}, '$box')
        check('selector_inset_max_z', len(box.data.polygons) == f_before + 4
              and action_boolean_ops.mesh_invariants(box.data)['watertight'])

        # 1b. Cylinder beveled with "top_rim" -> bottom vertices stay at exact Z=-1 ring
        run_op(ctx, 'create_primitive', {'primitive': 'CYLINDER', 'alias': 'cyl', 'r': 1.0, 'h': 2.0, 'segs': 24})
        cyl = ctx.resolve('$cyl')
        v_before = len(cyl.data.vertices)
        run_op(ctx, 'mesh_bevel', {'edge_selector': 'top_rim', 'offset': 0.1, 'segments': 2}, '$cyl')
        bot_verts = [v for v in cyl.data.vertices if abs(v.co.z + 1.0) < 1e-5]
        check('selector_bevel_top_rim', len(cyl.data.vertices) > v_before and len(bot_verts) == 24)

        # 1c. Pipe beveled with "outer_rim" -> inner bore stays strictly at r=0.5, z=+/-1
        run_op(ctx, 'create_primitive', {
            'primitive': 'PIPE', 'alias': 'pipe', 'outer_radius': 1.0, 'inner_radius': 0.5, 'depth': 2.0, 'segments': 32,
        })
        pipe = ctx.resolve('$pipe')
        run_op(ctx, 'mesh_bevel', {'edge_selector': 'outer_rim', 'offset': 0.08, 'segments': 2}, '$pipe')
        inner_top = [v for v in pipe.data.vertices
                     if abs(math.hypot(v.co.x, v.co.y) - 0.5) < 1e-4 and abs(v.co.z - 1.0) < 1e-4]
        outer_top = [v for v in pipe.data.vertices
                     if abs(math.hypot(v.co.x, v.co.y) - 1.0) < 1e-4 and abs(v.co.z - 1.0) < 1e-4]
        check('selector_outer_rim_excludes_inner_bore', len(inner_top) == 32 and len(outer_top) == 0)

        # 1d. between_faces ["top", "sides"] and "sharp:45" and coord_axis range
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'b2', 'size': 2.0})
        b2 = ctx.resolve('$b2')
        run_op(ctx, 'mesh_bevel', {'edge_selector': {'between_faces': ['top', 'sides']}, 'offset': 0.1, 'segments': 1}, '$b2')
        top_faces = [p for p in b2.data.polygons if p.normal.z > 0.99]
        check('selector_between_faces_top_sides', len(top_faces) == 1 and abs(top_faces[0].area - 1.8 * 1.8) < 1e-3)

        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'b3', 'size': 2.0})
        b3 = ctx.resolve('$b3')
        run_op(ctx, 'mesh_bevel', {'edge_selector': 'sharp:45', 'offset': 0.1, 'segments': 1}, '$b3')
        check('selector_sharp_deg_bevel', len(b3.data.polygons) == 6 + 12 + 8)

        # 1e. Coord range shortcut "z>0.5" + empty match refuses cleanly
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'b4', 'size': 2.0})
        b4 = ctx.resolve('$b4')
        run_op(ctx, 'mesh_extrude', {'face_selector': 'z>0.5', 'translation': [0.0, 0.0, 0.5]}, '$b4')
        lo4, hi4 = action_spatial.world_bounds(b4)
        check('selector_coord_range_shortcut', abs(hi4[2] - 1.5) < 1e-5)

        empty_refused = False
        try:
            run_op(ctx, 'mesh_extrude', {'face_selector': 'z>99', 'translation': [0.0, 0.0, 1.0]}, '$b4')
        except RefusalError:
            empty_refused = True
        check('selector_empty_refuses', empty_refused)
    finally:
        cleanup_stage(ctx)


def run_spatial_tests():
    ctx = make_stage('W2 Stage')
    try:
        # 2a. Rotated & scaled stacking ON with gap + align_x/align_y
        run_op(ctx, 'create_primitive', {
            'primitive': 'CUBE', 'alias': 'base', 'size': 2.0,
            'location': [2.0, -1.0, 0.5], 'rotation': [0.0, 0.0, math.radians(30.0)], 'scale': [2.0, 1.5, 0.5],
        })
        run_op(ctx, 'create_primitive', {
            'primitive': 'CUBE', 'alias': 'top', 'size': 1.0,
            'location': [-5.0, 8.0, -3.0], 'rotation': [math.radians(25.0), math.radians(15.0), 0.0],
        })
        res = run_op(ctx, 'object_align', {
            'mode': 'on', 'reference': '$base', 'gap': 0.1, 'align_x': 'center', 'align_y': 'max',
        }, '$top')
        base, top = ctx.resolve('$base'), ctx.resolve('$top')
        b_lo, b_hi = action_spatial.world_bounds(base, ctx.view_layer.depsgraph)
        t_lo, t_hi = action_spatial.world_bounds(top, ctx.view_layer.depsgraph)
        check('align_on_rotated_scaled_z', abs(t_lo[2] - (b_hi[2] + 0.1)) < 1e-5)
        check('align_on_center_x', abs(0.5 * (t_lo[0] + t_hi[0]) - 0.5 * (b_lo[0] + b_hi[0])) < 1e-5)
        check('align_on_max_y', abs(t_hi[1] - b_hi[1]) < 1e-5)
        check('align_readback_bounds', abs(res['world_min'][2] - t_lo[2]) < 1e-5)

        # 2b. MIN/MAX alignment against numeric value & reference_edge
        run_op(ctx, 'object_align', {'mode': 'MIN', 'axis': 'Z', 'value': 0.0}, '$base')
        b_lo2, b_hi2 = action_spatial.world_bounds(base, ctx.view_layer.depsgraph)
        check('align_min_z_value_zero', abs(b_lo2[2]) < 1e-5)

        run_op(ctx, 'object_align', {
            'mode': 'MIN', 'axis': 'X', 'reference': '$base', 'reference_edge': 'MAX', 'gap': 0.25,
        }, '$top')
        t_lo2, _ = action_spatial.world_bounds(top, ctx.view_layer.depsgraph)
        check('align_min_x_to_ref_max_x', abs(t_lo2[0] - (b_hi2[0] + 0.25)) < 1e-5)

        # 2c. Parented object alignment under rotated/scaled parent
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'child', 'size': 1.0, 'location': [0, 0, 5]})
        run_op(ctx, 'parent_set', {'parent': '$base'}, '$child')
        run_op(ctx, 'object_align', {'mode': 'ON', 'reference': '$base', 'gap': 0.0}, '$child')
        child = ctx.resolve('$child')
        c_lo, _ = action_spatial.world_bounds(child, ctx.view_layer.depsgraph)
        b_lo3, b_hi3 = action_spatial.world_bounds(base, ctx.view_layer.depsgraph)
        check('align_parented_child_world_exact', abs(c_lo[2] - b_hi3[2]) < 1e-5)

        # 2d. Direct mesh_section & mesh_clearance exact checks
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'c1', 'size': 2.0, 'location': [0, 0, 0]})
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'c2', 'size': 2.0, 'location': [0, 0, 5]})
        run_op(ctx, 'object_align', {'mode': 'ON', 'reference': '$c1', 'gap': 0.0}, '$c2')
        c1, c2 = ctx.resolve('$c1'), ctx.resolve('$c2')
        sec_mid = action_spatial.mesh_section(c1, axis='Z', coord=0.0, depsgraph=ctx.view_layer.depsgraph)
        sec_top = action_spatial.mesh_section(c1, axis='Z', coord=1.0, depsgraph=ctx.view_layer.depsgraph)
        check('section_cube_mid', sec_mid['loop_count'] == 1 and abs(sec_mid['area'] - 4.0) < 1e-5
              and abs(sec_mid['perimeter'] - 8.0) < 1e-5)
        check('section_cube_coplanar_top_no_double_count',
              sec_top['loop_count'] == 1 and abs(sec_top['area'] - 4.0) < 1e-5)

        clr_flush = action_spatial.mesh_clearance(c1, c2, depsgraph=ctx.view_layer.depsgraph)
        check('clearance_flush_stacked', abs(clr_flush['min_distance']) < 1e-5
              and clr_flush['touching'] and not clr_flush['intersecting'])

        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'inner', 'size': 0.8, 'location': [0, 0, 0]})
        clr_in = action_spatial.mesh_clearance(c1, ctx.resolve('$inner'), depsgraph=ctx.view_layer.depsgraph)
        check('clearance_nested_containment', clr_in['intersecting'] and clr_in['contained'] == 'B_IN_A'
              and abs(clr_in['surface_distance'] - 0.6) < 1e-5)
    finally:
        cleanup_stage(ctx)

    # 2e. End-to-end angelo_scene_verify (scene_validation.verify) for mesh_section + mesh_clearance
    bpy.ops.wm.read_factory_settings(use_empty=True)
    window = bpy.context.window
    prog_res = commit_program(window, {
        'mode': 'APPLY',
        'operations': [
            {'kind': 'create_primitive', 'target': None, 'parameters': {
                'primitive': 'PIPE', 'alias': 'p', 'name': 'VerifyPipe',
                'outer_radius': 1.0, 'inner_radius': 0.5, 'depth': 2.0, 'segments': 64,
            }},
            {'kind': 'create_primitive', 'target': None, 'parameters': {
                'primitive': 'CUBE', 'alias': 'b', 'name': 'VerifyBlock',
                'size': 1.0, 'location': [3.0, 0.0, 0.0],
            }},
        ],
    })
    check('verify_setup_committed', prog_res['status'] == 'committed')
    p_obj = bpy.data.objects['VerifyPipe']
    b_obj = bpy.data.objects['VerifyBlock']
    p_handle, p_rev = scene_queries.object_handle(p_obj), scene_queries.object_revision(window, p_obj)
    b_handle, b_rev = scene_queries.object_handle(b_obj), scene_queries.object_revision(window, b_obj)
    expected_ring_area = 64 * 0.5 * math.sin(2.0 * math.pi / 64) * (1.0**2 - 0.5**2)
    v_res = scene_validation.execute(window, 'angelo_scene_verify', {
        'read_set': [{'handle': p_handle, 'revision': p_rev}, {'handle': b_handle, 'revision': b_rev}],
        'checks': [
            {'kind': 'mesh_section', 'target': p_handle, 'axis': 'Z', 'coord': 0.0,
             'expected_area': expected_ring_area, 'expected_loops': 2, 'tolerance': 1e-3},
            {'kind': 'mesh_clearance', 'target': p_handle, 'other': b_handle,
             'min_gap': 1.49, 'allow_intersecting': False},
        ],
    })
    check('scene_verify_spatial_checks_passed', v_res['passed'] is True
          and len(v_res['checks']) == 2 and all(c['passed'] for c in v_res['checks']))


def run_boolean_tests_and_benchmark():
    ctx = make_stage('W2 Stage')
    try:
        # 3a. BOOLEAN modifier_add preserves Blender default EXACT; modifier_configure preserves existing solver
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'm_a', 'size': 2.0})
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'm_b', 'size': 1.0, 'location': [0.5, 0.0, 0.0]})
        run_op(ctx, 'modifier_add', {
            'name': 'BoolDefault', 'type': 'BOOLEAN', 'settings': {'operation': 'DIFFERENCE', 'operand': '$m_b'},
        }, '$m_a')
        mod = ctx.resolve('$m_a').modifiers['BoolDefault']
        check('boolean_modifier_default_exact', mod.solver == 'EXACT')

        run_op(ctx, 'modifier_configure', {
            'modifier': 'BoolDefault', 'type': 'BOOLEAN', 'settings': {'operand': '$m_b', 'solver': 'MANIFOLD'},
        }, '$m_a')
        run_op(ctx, 'modifier_configure', {
            'modifier': 'BoolDefault', 'type': 'BOOLEAN', 'settings': {'operand': '$m_b', 'operation': 'UNION'},
        }, '$m_a')
        check('boolean_modifier_configure_preserves_solver', mod.solver == 'MANIFOLD' and mod.operation == 'UNION')

        # 3b. 5-hole flange batched MANIFOLD boolean: 1 batch, watertight, genus=5, exact volume
        flange_r, flange_h, hole_r, bolt_r, segs = 2.0, 0.4, 0.2, 1.3, 32
        run_op(ctx, 'create_primitive', {
            'primitive': 'CYLINDER', 'alias': 'flange', 'radius': flange_r, 'depth': flange_h, 'segments': 64,
        })
        hole_refs = []
        for i in range(5):
            ang = 2.0 * math.pi * i / 5
            alias = f'hole_{i}'
            run_op(ctx, 'create_primitive', {
                'primitive': 'CYLINDER', 'alias': alias, 'radius': hole_r, 'depth': flange_h * 2.0,
                'segments': segs, 'location': [bolt_r * math.cos(ang), bolt_r * math.sin(ang), 0.0],
            })
            hole_refs.append('$' + alias)
        flange = ctx.resolve('$flange')
        v_flange = mesh_volume(flange)
        v_hole_slice = mesh_volume(ctx.resolve('$hole_0')) * 0.5  # cutter is 2x flange thickness
        res_batch = run_op(ctx, 'mesh_boolean', {
            'operation': 'DIFFERENCE', 'cutters': hole_refs, 'solver': 'MANIFOLD', 'strict_manifold': True,
        }, '$flange')
        inv = res_batch['invariants']
        check('boolean_5hole_single_batch', res_batch['batches'] == 1 and res_batch['cutter_count'] == 5)
        check('boolean_5hole_watertight_genus5',
              inv['watertight'] and inv['non_manifold_edges'] == 0 and inv['boundary_edges'] == 0 and inv['genus'] == 5)
        expected_vol = v_flange - 5.0 * v_hole_slice
        check('boolean_5hole_exact_volume', abs(inv['volume'] - expected_vol) < 1e-3)

        # 3c. Coplanar cleanup reduces extra coplanar faces while preserving exact volume & watertightness
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'u1', 'size': 2.0, 'location': [0, 0, 0]})
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'u2', 'size': 2.0, 'location': [1.0, 0, 0]})
        res_raw = run_op(ctx, 'mesh_boolean', {
            'operation': 'UNION', 'cutter': '$u2', 'cleanup_coplanar': False,
        }, '$u1')
        f_raw = len(ctx.resolve('$u1').data.polygons)

        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'u3', 'size': 2.0, 'location': [0, 0, 0]})
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'u4', 'size': 2.0, 'location': [1.0, 0, 0]})
        res_clean = run_op(ctx, 'mesh_boolean', {
            'operation': 'UNION', 'cutter': '$u4', 'cleanup_coplanar': True,
        }, '$u3')
        f_clean = len(ctx.resolve('$u3').data.polygons)
        check('boolean_cleanup_coplanar_preserves_volume_and_watertight',
              f_clean <= f_raw and res_clean['invariants']['watertight']
              and abs(res_clean['invariants']['volume'] - res_raw['invariants']['volume']) < 1e-4
              and abs(res_clean['invariants']['volume'] - 12.0) < 1e-4)

        # 3d. strict_manifold=True catches open/corrupt boolean result & rolls back staged mesh completely
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'solid', 'size': 2.0})
        run_op(ctx, 'create_primitive', {'primitive': 'PLANE', 'alias': 'open_cutter', 'size': 3.0})
        solid = ctx.resolve('$solid')
        before_verts = len(solid.data.vertices)
        before_faces = len(solid.data.polygons)
        before_vol = mesh_volume(solid)
        refused_open = False
        try:
            run_op(ctx, 'mesh_boolean', {
                'operation': 'DIFFERENCE', 'cutter': '$open_cutter', 'solver': 'FLOAT', 'strict_manifold': True,
            }, '$solid')
        except RefusalError:
            refused_open = True
        check('boolean_strict_manifold_catches_and_rolls_back',
              refused_open and len(solid.data.vertices) == before_verts
              and len(solid.data.polygons) == before_faces
              and abs(mesh_volume(solid) - before_vol) < 1e-6)

        # 3e. Operand transforms through apply_mesh_boolean (W-25 reviews of 66220d0dae4, 55b7ead2602): a thin,
        # full-rank cutter (a 0.01 slab) cuts; a collapsed one is refused as collapsed before its evaluated bounds are
        # read (a bounds sentinel), on the transform the stage update evaluates: an authored zero scale with a
        # modifier, and a Copy Scale constraint whose influence is set just before the call. The target is unchanged.
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'slab_tgt', 'size': 2.0})
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'slab', 'size': 3.0})
        ctx.resolve('$slab').scale = (1.0, 1.0, 0.01 / 3.0)
        bpy.context.view_layer.update()
        slab_target = ctx.resolve('$slab_tgt')
        v_before = mesh_volume(slab_target)
        res_thin = run_op(ctx, 'mesh_boolean', {'operation': 'DIFFERENCE', 'cutter': '$slab', 'solver': 'EXACT'},
                          '$slab_tgt')
        check('boolean_thin_cutter_cuts',
              res_thin['invariants']['watertight'] and abs(mesh_volume(slab_target) - (v_before - 4.0 * 0.01)) < 1e-3)
        bounds_read, real_bounds = [], action_boolean_ops.world_bounds

        def sentinel(obj, *args, **kwargs):
            bounds_read.append(obj.name)
            return real_bounds(obj, *args, **kwargs)
        flat_ok = True
        for label in ('authored', 'constraint'):
            run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'flat_tgt_' + label, 'size': 2.0})
            run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'flat_' + label, 'size': 1.0})
            flat = ctx.resolve('$flat_' + label)
            flat.modifiers.new('Bevel', 'BEVEL')
            if label == 'authored':
                flat.scale = (1.0, 1.0, 0.0)
                bpy.context.view_layer.update()
            else:
                squash = ctx.add_object(bpy.data.objects.new('W2 Squash', None))   # A staged member of its own.
                squash.scale = (1.0, 1.0, 0.0)
                constraint = flat.constraints.new('COPY_SCALE')
                constraint.target, constraint.influence = squash, 0.0
                _update_stage(ctx)   # The stage evaluated at zero influence: the cutter's matrix is full rank.
                constraint.influence = 1.0   # No update before the call: the stage update must evaluate it.
            flat_target = ctx.resolve('$flat_tgt_' + label)
            faces_before, bounds_read[:] = len(flat_target.data.polygons), []
            action_boolean_ops.world_bounds = sentinel
            try:
                run_op(ctx, 'mesh_boolean', {'operation': 'DIFFERENCE', 'cutter': '$flat_' + label}, '$flat_tgt_' + label)
                refusal = None
            except RefusalError as error:
                refusal = error
            finally:
                action_boolean_ops.world_bounds = real_bounds
            flat_ok = flat_ok and (refusal is not None and getattr(refusal, 'code', '') == 'VALIDATION'
                                   and 'collapsed' in str(refusal) and not bounds_read
                                   and len(flat_target.data.polygons) == faces_before)
        check('boolean_collapsed_cutter_refused_before_bounds', flat_ok)
    finally:
        cleanup_stage(ctx)

    # Quantitative Benchmark 1: 5-hole flange batched (1 MANIFOLD pass) vs 5 sequential single-cutter passes
    def _bench_flange(batched):
        c = make_stage('Bench Stage')
        try:
            run_op(c, 'create_primitive', {'primitive': 'CYLINDER', 'alias': 'fl', 'radius': 2.0, 'depth': 0.4, 'segments': 64})
            holes = []
            for i in range(5):
                ang = 2.0 * math.pi * i / 5
                al = f'h{i}'
                run_op(c, 'create_primitive', {
                    'primitive': 'CYLINDER', 'alias': al, 'radius': 0.2, 'depth': 0.8, 'segments': 48,
                    'location': [1.3 * math.cos(ang), 1.3 * math.sin(ang), 0.0],
                })
                holes.append('$' + al)
            t0 = time.perf_counter()
            if batched:
                run_op(c, 'mesh_boolean', {'operation': 'DIFFERENCE', 'cutters': holes, 'solver': 'MANIFOLD'}, '$fl')
            else:
                for h in holes:
                    run_op(c, 'mesh_boolean', {'operation': 'DIFFERENCE', 'cutter': h, 'solver': 'MANIFOLD'}, '$fl')
            return (time.perf_counter() - t0) * 1000.0
        finally:
            cleanup_stage(c)

    _bench_flange(True)
    _bench_flange(False)
    batched_ms = sorted(_bench_flange(True) for _ in range(5))[2]
    seq_ms = sorted(_bench_flange(False) for _ in range(5))[2]
    benchmarks['boolean_5hole_flange'] = {
        'batched_1pass_ms': round(batched_ms, 2),
        'sequential_5pass_ms': round(seq_ms, 2),
        'speedup': round(seq_ms / max(batched_ms, 1e-6), 2),
    }
    check('benchmark_batched_boolean_faster', seq_ms > batched_ms)


def run_pipe_patterns_and_ergonomics_tests():
    ctx = make_stage('W2 Stage')
    try:
        # 4a. Parametric PIPE: genus=1, watertight, all-quads, exact volume, zero booleans
        run_op(ctx, 'create_primitive', {
            'primitive': 'PIPE', 'alias': 'pipe', 'outer_radius': 1.0, 'inner_radius': 0.6, 'h': 2.0, 'segs': 32,
        })
        pipe = ctx.resolve('$pipe')
        inv = action_boolean_ops.mesh_invariants(pipe.data)
        all_quads = all(len(p.vertices) == 4 for p in pipe.data.polygons)
        expected_vol = 2.0 * 32 * 0.5 * math.sin(2.0 * math.pi / 32) * (1.0**2 - 0.6**2)
        check('pipe_watertight_genus1_all_quads',
              inv['watertight'] and inv['genus'] == 1 and all_quads and len(pipe.data.polygons) == 128)
        check('pipe_exact_volume', abs(inv['volume'] - expected_vol) < 1e-4)

        # 4b. pattern_linear: 4 cubes -> 4x faces & 4x volume
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'bar', 'size': 1.0})
        res_lin = run_op(ctx, 'pattern_linear', {'count': 4, 'offset': [2.0, 0.0, 0.0]}, '$bar')
        bar = ctx.resolve('$bar')
        inv_lin = action_boolean_ops.mesh_invariants(bar.data)
        check('pattern_linear_counts_and_volume',
              res_lin['vertices'] == 32 and res_lin['faces'] == 24 and len(bar.data.polygons) == 24
              and inv_lin['watertight'] and abs(inv_lin['volume'] - 4.0) < 1e-4)

        # 4c. pattern_radial: 5 bolt holes combined in one mesh -> single boolean pass on flange!
        run_op(ctx, 'create_primitive', {'primitive': 'CYLINDER', 'alias': 'plate', 'r': 2.0, 'h': 0.4, 'segs': 48})
        run_op(ctx, 'create_primitive', {
            'primitive': 'CYLINDER', 'alias': 'bolts', 'r': 0.2, 'h': 0.8, 'segs': 24, 'pos': [1.3, 0.0, 0.0],
        })
        run_op(ctx, 'pattern_radial', {'count': 5, 'axis': 'z', 'center': [0.0, 0.0, 0.0]}, '$bolts')
        res_rad_cut = run_op(ctx, 'mesh_boolean', {'operation': 'DIFFERENCE', 'cutter': '$bolts'}, '$plate')
        check('pattern_radial_single_pass_boolean',
              res_rad_cut['invariants']['watertight'] and res_rad_cut['invariants']['genus'] == 5)
    finally:
        cleanup_stage(ctx)

    # 4d. End-to-end angelo_scene_program with forgiving aliases & bare string selectors
    bpy.ops.wm.read_factory_settings(use_empty=True)
    res = commit_program(bpy.context.window, {
        'mode': 'APPLY',
        'operations': [
            {'kind': 'create_primitive', 'target': None, 'parameters': {
                'primitive': 'CYLINDER', 'alias': 'post', 'name': 'Post', 'r': 0.5, 'h': 2.0, 'segs': 24, 'pos': [0, 0, 1],
            }},
            {'kind': 'mesh_bevel', 'target': '$post', 'parameters': {
                'edge_selector': 'top_rim', 'offset': 0.05, 'segs': 2,
            }},
            {'kind': 'modifier_add', 'target': '$post', 'parameters': {
                'name': 'Solid', 'type': 'SOLIDIFY', 'settings': {'t': 0.02},
            }},
        ],
    })
    check('program_forgiving_ergonomics_commits',
          res['status'] == 'committed' and 'Post' in bpy.data.objects
          and abs(bpy.data.objects['Post'].modifiers['Solid'].thickness - 0.02) < 1e-6)

    # Quantitative Benchmark 3: semantic selector payload vs explicit index list on a 64-segment pipe
    explicit_rim = json.dumps({'edge_indices': list(range(64)), 'offset': 0.05, 'segments': 2}, separators=(',', ':'))
    semantic_rim = json.dumps({'edge_selector': 'top_rim', 'offset': 0.05, 'segments': 2}, separators=(',', ':'))
    between_rim = json.dumps({'edge_selector': {'between_faces': ['top', 'sides']}, 'offset': 0.05, 'segments': 2},
                             separators=(',', ':'))
    benchmarks['selector_payload'] = {
        'explicit_64_indices_bytes': len(explicit_rim),
        'semantic_top_rim_bytes': len(semantic_rim),
        'semantic_between_faces_bytes': len(between_rim),
        'top_rim_reduction_pct': round(100.0 * (1.0 - len(semantic_rim) / len(explicit_rim)), 1),
        'between_faces_reduction_pct': round(100.0 * (1.0 - len(between_rim) / len(explicit_rim)), 1),
    }


def run_delta_context_tests_and_benchmark():
    change_feed.clear()
    turn_context_delta.clear()

    def _measure_scene(n_objs, chat_id, native_id):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        mesh_data = bpy.data.meshes.new('BoxData')
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bm.to_mesh(mesh_data)
        bm.free()
        created = []
        for i in range(n_objs):
            o = bpy.data.objects.new(f'Part_{i:02d}', mesh_data.copy())
            o.location = (float(i * 2), 0.0, 0.0)
            bpy.context.scene.collection.objects.link(o)
            created.append(o)
        bpy.context.view_layer.update()
        bpy.context.view_layer.objects.active = created[0]
        created[0].select_set(True)

        t0 = turn_context.prepare(bpy.context.window, chat_id, message='Inspect Part_00')
        b0 = len(json.dumps(t0.observation, separators=(',', ':')))
        t0.commit(native_id=native_id)

        t1 = turn_context.prepare(bpy.context.window, chat_id, message='Move Part_00 up', native_id=native_id)
        b1 = len(json.dumps(t1.observation, separators=(',', ':')))
        check(f'delta_{n_objs}_emitted',
              t1.observation.get('delta') is True
              and t1.observation.get('unchanged_summary') == f'unchanged: {n_objs - 1} objects'
              and [e['name'] for e in t1.observation['objects']] == ['Part_00'])
        t1.commit(native_id=native_id)

        # Modify Part_15, delete Part_05, mention Part_18
        created[15].location = (30.0, 4.0, 2.0)
        bpy.data.objects.remove(created[5], do_unlink=True)
        bpy.context.view_layer.update()
        t2 = turn_context.prepare(
            bpy.context.window, chat_id, message='Check Part_18 dimensions', native_id=native_id,
        )
        by_name = {e['name']: e for e in t2.observation['objects']}
        check(f'delta_{n_objs}_tracks_mod_rem_mention',
              t2.observation.get('delta') is True
              and by_name.get('Part_15', {}).get('modified') is True
              and by_name.get('Part_18', {}).get('mentioned') is True
              and [r['name'] for r in t2.observation.get('removed_objects', [])] == ['Part_05'])
        t2.commit(native_id=native_id)

        # Rebased turn restores full context
        t3 = turn_context.prepare(
            bpy.context.window, chat_id, message='Rebased', native_id=native_id, rebased=True,
        )
        check(f'delta_{n_objs}_rebased_full', 'delta' not in t3.observation and 'revision_note' in t3.observation)
        return {
            'turn0_full_bytes': b0,
            'turn1_delta_bytes': b1,
            'turn0_est_tokens': round(b0 / 4.0, 1),
            'turn1_est_tokens': round(b1 / 4.0, 1),
            'reduction_pct': round(100.0 * (1.0 - b1 / b0), 1),
        }

    benchmarks['delta_context_50_objects'] = _measure_scene(50, 'chat-bl-50', 'sess-bl-50')
    benchmarks['delta_context_25_objects'] = _measure_scene(25, 'chat-bl-25', 'sess-bl-25')
    check('benchmark_delta_50_savings', benchmarks['delta_context_50_objects']['reduction_pct'] > 45.0)
    check('benchmark_delta_25_savings', benchmarks['delta_context_25_objects']['reduction_pct'] > 70.0)


def run_w2a_audit_regressions():
    from angelo_agent import action_selectors
    from angelo_agent.action_budget import _update_stage
    ctx = make_stage('W2A Audit Stage')
    try:
        # 1. Mirrored target & mirrored cutter booleans (single + batched, MANIFOLD + EXACT)
        for solver in ('MANIFOLD', 'EXACT'):
            run_op(ctx, 'create_primitive', {
                'primitive': 'CUBE', 'alias': f'mt_{solver}', 'size': 2.0, 'scale': [-1.0, 1.0, 1.0],
            })
            run_op(ctx, 'create_primitive', {
                'primitive': 'CUBE', 'alias': f'mc_{solver}', 'size': 1.0, 'location': [0.5, 0.0, 0.0],
                'scale': [1.0, -1.0, 1.0],
            })
            res_m = run_op(ctx, 'mesh_boolean', {
                'operation': 'DIFFERENCE', 'cutter': f'$mc_{solver}', 'solver': solver, 'strict_manifold': True,
            }, f'$mt_{solver}')
            mt = ctx.resolve(f'$mt_{solver}')
            check(f'boolean_mirrored_{solver}_exact_volume',
                  res_m['invariants']['watertight'] and abs(mesh_volume(mt) - 7.0) < 1e-2)

        # 2. Non-manifold target: omitted solver auto-falls back to EXACT; explicit MANIFOLD refuses cleanly
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'open_tgt', 'size': 2.0})
        run_op(ctx, 'mesh_delete', {'face_selector': 'top', 'mode': 'FACES'}, '$open_tgt')
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'open_cut', 'size': 1.0, 'location': [0.5, 0.0, 0.0]})
        refused_nm = False
        try:
            run_op(ctx, 'mesh_boolean', {'operation': 'DIFFERENCE', 'cutter': '$open_cut', 'solver': 'MANIFOLD'}, '$open_tgt')
        except RefusalError as err:
            refused_nm = 'BOOLEAN_NON_MANIFOLD_INPUT' in str(err)
        check('boolean_explicit_manifold_refuses_nonmanifold', refused_nm)
        res_auto = run_op(ctx, 'mesh_boolean', {'operation': 'DIFFERENCE', 'cutter': '$open_cut'}, '$open_tgt')
        check('boolean_auto_fallback_exact_on_nonmanifold',
              res_auto['solver'] == 'EXACT' and len(ctx.resolve('$open_tgt').data.polygons) > 0)

        # 3. Weighted target preserves vertex_groups + multi-material cutter remaps material_index
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'w_tgt', 'size': 2.0})
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'w_cut', 'size': 1.0, 'location': [0.5, 0.0, 0.0]})
        wt, wc = ctx.resolve('$w_tgt'), ctx.resolve('$w_cut')
        vg = wt.vertex_groups.new(name='KeepGroup')
        vg.add([0, 1, 2, 3], 0.8, 'REPLACE')
        mat_a = ctx.track_id(bpy.data.materials.new('MatA'))
        mat_b = ctx.track_id(bpy.data.materials.new('MatB'))
        wt.data.materials.append(mat_a)
        wt.data.materials.append(mat_b)
        wc.data.materials.append(mat_b)
        for p in wc.data.polygons:
            p.material_index = 0
        run_op(ctx, 'mesh_boolean', {'operation': 'DIFFERENCE', 'cutter': '$w_cut', 'solver': 'EXACT'}, '$w_tgt')
        check('boolean_preserves_vg_and_remaps_material',
              wt.vertex_groups.get('KeepGroup') is not None
              and any(p.material_index == 1 for p in wt.data.polygons))

        # 4. Single-plane TrimByPlane stays isolated (not merged into solid batch)
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'pl_tgt', 'size': 2.0})
        run_op(ctx, 'create_primitive', {'primitive': 'PLANE', 'alias': 'pl_cut', 'size': 4.0, 'location': [0.0, 0.0, 0.2]})
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'sol_cut', 'size': 0.4, 'location': [0.8, 0.8, -0.5]})
        res_mix = run_op(ctx, 'mesh_boolean', {
            'operation': 'DIFFERENCE', 'cutters': ['$pl_cut', '$sol_cut'], 'solver': 'EXACT',
        }, '$pl_tgt')
        check('boolean_plane_cutter_isolated_pass', res_mix['batches'] == 2)

        # 5. cleanup_coplanar refuses when .sculpt_face_set is present
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'fs_tgt', 'size': 2.0})
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'fs_cut', 'size': 1.0, 'location': [0.5, 0.0, 0.0]})
        fs_tgt = ctx.resolve('$fs_tgt')
        fs_tgt.data.attributes.new('.sculpt_face_set', 'INT', 'FACE')
        refused_fs = False
        try:
            run_op(ctx, 'mesh_boolean', {
                'operation': 'DIFFERENCE', 'cutter': '$fs_cut', 'cleanup_coplanar': True,
            }, '$fs_tgt')
        except RefusalError as err:
            refused_fs = 'sculpt_face_set' in str(err)
        check('boolean_cleanup_refuses_sculpt_face_set', refused_fs)

        # 6. Offset flush-contact clearance (intersecting=False) & disconnected-component containment (intersecting=True)
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'fl_a', 'size': 1.0, 'location': [0.0, 0.0, 0.0]})
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'fl_b', 'size': 1.0, 'location': [0.5, 0.0, 1.0]})
        _update_stage(ctx)
        dg = ctx.view_layer.depsgraph
        fl_res = action_spatial.mesh_clearance(ctx.resolve('$fl_a'), ctx.resolve('$fl_b'), depsgraph=dg)
        check('clearance_offset_flush_not_intersecting',
              fl_res['intersecting'] is False and abs(fl_res['min_distance']) < 1e-4)

        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'two_comp', 'size': 2.0, 'location': [0.0, 0.0, 0.0]})
        run_op(ctx, 'pattern_linear', {'count': 2, 'offset': [6.0, 0.0, 0.0]}, '$two_comp')
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'tiny_in', 'size': 0.2, 'location': [6.0, 0.0, 0.0]})
        _update_stage(ctx)
        dg2 = ctx.view_layer.depsgraph
        c2 = action_spatial.mesh_clearance(ctx.resolve('$two_comp'), ctx.resolve('$tiny_in'), depsgraph=dg2)
        check('clearance_disconnected_component_containment', c2['intersecting'] is True)

        # 7. Open-sheet section reports closed=False
        run_op(ctx, 'create_primitive', {'primitive': 'PLANE', 'alias': 'open_sh', 'size': 2.0, 'rotation': [math.pi / 2, 0, 0]})
        _update_stage(ctx)
        dg3 = ctx.view_layer.depsgraph
        sec_open = action_spatial.mesh_section(ctx.resolve('$open_sh'), 'Z', 0.0, depsgraph=dg3)
        check('section_open_sheet_not_closed', sec_open['closed'] is False and len(sec_open['open_chains']) >= 1)

        # 8. Large-offset thin box at Z=65536 selects ONLY top face for MAX_Z
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'far_box', 'size': 1.0, 'scale': [1.0, 1.0, 0.01]})
        far_mesh = ctx.resolve('$far_box').data
        for v in far_mesh.vertices:
            v.co.z = 65536.0 + (0.005 if v.co.z > 0 else -0.005)
        sel_max_z = validate_operation({'kind': 'mesh_delete', 'target': '$far_box', 'parameters': {'face_selector': 'max_z'}})['parameters']['face_selector']
        top_only = action_selectors.select_faces(far_mesh, sel_max_z)
        check('selector_large_offset_thin_box_max_z', len(top_only) == 1)

        # 9. Strict z>0 vs inclusive z>=0 on grid at z=0
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'half_box', 'size': 2.0, 'location': [0, 0, 0]})
        hb_mesh = ctx.resolve('$half_box').data
        for v in hb_mesh.vertices:
            v.co.z += 1.0  # vertices at z=0 and z=2; bottom face at z=0, sides at z=1, top at z=2
        sel_gt = validate_operation({'kind': 'mesh_delete', 'target': '$half_box', 'parameters': {'face_selector': 'z>0'}})['parameters']['face_selector']
        sel_ge = validate_operation({'kind': 'mesh_delete', 'target': '$half_box', 'parameters': {'face_selector': 'z>=0'}})['parameters']['face_selector']
        f_gt = action_selectors.select_faces(hb_mesh, sel_gt)
        f_ge = action_selectors.select_faces(hb_mesh, sel_ge)
        check('selector_strict_gt_vs_ge', len(f_gt) == 5 and len(f_ge) == 6)

        # 10. PIPE float32 wall collapse refused
        refused_pipe = False
        try:
            run_op(ctx, 'create_primitive', {
                'primitive': 'PIPE', 'alias': 'bad_pipe', 'outer_radius': 1000.0, 'inner_radius': 999.99999,
            })
        except RefusalError:
            refused_pipe = True
        check('pipe_float32_collapse_refused', refused_pipe)

        # 11. Parent aligned to own child refuses and restores staged location
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'par_a', 'size': 1.0, 'location': [0, 0, 5]})
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'ch_b', 'size': 1.0, 'location': [0, 0, 0]})
        par_a, ch_b = ctx.resolve('$par_a'), ctx.resolve('$ch_b')
        ch_b.parent = par_a
        refused_pc = False
        try:
            run_op(ctx, 'object_align', {'axis': 'Z', 'mode': 'MIN', 'reference': '$ch_b', 'reference_edge': 'MAX'}, '$par_a')
        except RefusalError:
            refused_pc = True
        check('align_parent_to_child_refuses_and_restores', refused_pc and abs(par_a.location.z - 5.0) < 1e-5)
    finally:
        cleanup_stage(ctx)

    # 12. Existing committed object object_align APPLY + Undo + keyed-location refusal
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = True
    win = bpy.context.window
    setup = commit_program(win, {
        'mode': 'APPLY',
        'operations': [
            {'kind': 'create_primitive', 'target': None, 'parameters': {
                'primitive': 'CUBE', 'alias': 'ex', 'name': 'ExistingBox', 'size': 2.0, 'location': [0, 0, 5],
            }},
        ],
    })
    check('align_existing_setup_ok', setup['status'] == 'committed')
    ex_obj = bpy.data.objects['ExistingBox']
    ex_h, ex_rev = scene_queries.object_handle(ex_obj), scene_queries.object_revision(win, ex_obj)
    res_al = commit_program(win, {
        'mode': 'APPLY',
        'write_set': [{'handle': ex_h, 'revision': ex_rev}],
        'operations': [
            {'kind': 'object_align', 'target': ex_h, 'parameters': {'axis': 'Z', 'mode': 'MIN', 'value': 0.0}},
        ],
    }, invalidate=False)
    check('align_existing_object_commits_live',
          res_al['status'] == 'committed' and abs(bpy.data.objects['ExistingBox'].location.z - 1.0) < 1e-4)

    # Key location on ExistingBox -> object_align alongside a frame change must refuse FRAME_ANIMATED!
    from angelo_agent import scene_settings
    live_ex = bpy.data.objects['ExistingBox']
    live_ex.keyframe_insert(data_path='location', frame=1)
    bpy.context.view_layer.update()
    scene_queries.invalidate()
    ex_h2, ex_rev2 = scene_queries.object_handle(live_ex), scene_queries.object_revision(win, live_ex)
    scn_obs = scene_settings.observe(win)
    refused_keyed = False
    try:
        res_keyed = commit_program(win, {
            'mode': 'APPLY',
            'write_set': [
                {'handle': ex_h2, 'revision': ex_rev2},
                {'handle': scn_obs['handle'], 'revision': scn_obs['revision']},
            ],
            'operations': [
                {'kind': 'object_align', 'target': ex_h2, 'parameters': {'axis': 'Z', 'mode': 'MIN', 'value': 3.0}},
                {'kind': 'property_set', 'target': scn_obs['handle'], 'parameters': {'values': {'frame_current': 2}}},
            ],
        }, invalidate=False)
        refused_keyed = res_keyed['status'] != 'committed'
    except Exception as err:
        refused_keyed = 'FRAME_ANIMATED' in str(err)
    check('align_keyed_location_with_frame_move_refused', refused_keyed)


run_selector_tests()
run_spatial_tests()
run_boolean_tests_and_benchmark()
run_pipe_patterns_and_ergonomics_tests()
run_delta_context_tests_and_benchmark()
run_w2a_audit_regressions()

print('ANGELO_W2_MODELING_TEST_OK', json.dumps({
    'count': len(checks),
    'checks': checks,
    'benchmarks': benchmarks,
    'paid_requests': 0,
}))
