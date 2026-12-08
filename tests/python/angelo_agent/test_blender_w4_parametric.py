# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Factory-startup Blender 5.3 integration tests for Wave 4 Track W4-A parametric & hygiene ops.

Verifies live in Blender 5.3:
1. create_lathe: solid wineglass, hollow mug (thickness > 0), partial arc (< 2*pi), closed
   torus-like profile, X/Y/Z axis orientations, pole welding (0 duplicate pole verts),
   outward positive volume, sharp-angle auto-smooth and cylindrical UVMap.
2. create_sweep: CATMULL_ROM S-curve (proving ZERO 180-degree Bishop twist flip!), closed
   mitered rectangular molding frame, tapered I_BEAM, ARCH, L_ANGLE, hollow RING, custom
   concave profile_points + twist, watertight caps and perimeter/arc-length UVs.
3. mesh_cleanup: fixes inward-wound cube, unwelded duplicate verts, loose verts/edges,
   collinear zero-area degenerate tris, broken custom split normals, symmetrize, pure-BMesh
   AUTO_SMOOTH + WEIGHTED_NORMAL, and merge_distance=None skip.
4. mesh_bridge_fill: BRIDGE_LOOPS auto-pairing across 2 open cylinders with cuts/smooth/profile,
   quad GRID_FILL on 16-vert circular opening + odd-loop refusal, CAP_HOLES, SOLIDIFY_SHELL on
   open bowl -> watertight manifold shell, and POKE on selected faces.
5. Full end-to-end angelo_scene_program commit + Undo rollback safety + staged failure rollback.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
from pathlib import Path
import random
import uuid

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))

from angelo_agent import (  # noqa: E402
    action_boolean_ops,
    native_programs,
    scene_queries,
    tool_specs,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.action_kernels import StagedActionContext, apply_operation  # noqa: E402
from angelo_agent.legacy_names import PROGRAM_STAGE  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

assert '--factory-startup' in sys.argv and bpy.app.background

checks = []


def check(label, condition=True):
    assert condition, f'FAILED CHECK: {label}'
    checks.append(label)


def make_stage(name='W4 Stage'):
    scene = bpy.data.scenes.new(name)
    collection = bpy.data.collections.new(name + ' Collection')
    scene.collection.children.link(collection)
    scene[PROGRAM_STAGE[0]] = uuid.uuid4().hex
    return StagedActionContext(scene, collection)


def cleanup_stage(ctx):
    scene, collection = ctx.scene, ctx.collection
    for o in list(scene.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.data.scenes.remove(scene)
    if collection.name in bpy.data.collections:
        bpy.data.collections.remove(collection)


def run_op(ctx, kind, parameters, target=None):
    return apply_operation(ctx, validate_operation({'kind': kind, 'target': target, 'parameters': parameters}))


def signed_volume(mesh):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return bm.calc_volume()
    finally:
        bm.free()


def verify_finite_uvs(mesh, uv_name='UVMap'):
    layer = mesh.uv_layers.get(uv_name)
    if layer is None or len(layer.data) == 0:
        return False
    return all(math.isfinite(d.uv[0]) and math.isfinite(d.uv[1]) for d in layer.data)


def commit_program(window, args):
    bpy.context.view_layer.update()
    canonical = tool_specs.validate_call('angelo_scene_program', args)
    approved = native_programs.precondition(window, 'angelo_scene_program', canonical)
    job = native_programs.begin(window, 'angelo_scene_program', canonical, approved_obligations=approved.obligations)
    staged = {}
    for _ in range(4096):
        staged = job.poll()
        if staged.get('final') or staged.get('ready_to_commit'):
            break
    if staged.get('ready_to_commit'):
        bpy.ops.ed.undo_push(message='w4 parametric test')
        native_programs.commit_job(job.id)
        staged = job.result or staged
        if staged.get('status') == 'committed':
            bpy.ops.ed.undo_push(message='w4 parametric commit')
    bpy.context.view_layer.update()
    return staged


def run_lathe_tests():
    ctx = make_stage('Lathe Stage')
    try:
        # 1a. Solid wineglass: pole welding (ZERO duplicate pole verts), outward positive volume, UVs
        wineglass_profile = [
            [0.0, 0.0], [0.35, 0.0], [0.35, 0.03], [0.04, 0.08],
            [0.035, 0.55], [0.12, 0.65], [0.38, 0.9], [0.32, 1.3], [0.0, 1.3],
        ]
        res_wg = run_op(ctx, 'create_lathe', {
            'name': 'WineGlass', 'alias': 'wg', 'profile': wineglass_profile,
            'segments': 32, 'smooth': True, 'smooth_angle_deg': 35.0, 'generate_uv': True,
        })
        wg = ctx.resolve('$wg')
        pole_bot = [v for v in wg.data.vertices if math.hypot(v.co.x, v.co.y) <= 1e-5 and abs(v.co.z) < 1e-5]
        pole_top = [v for v in wg.data.vertices if math.hypot(v.co.x, v.co.y) <= 1e-5 and abs(v.co.z - 1.3) < 1e-5]
        inv_wg = action_boolean_ops.mesh_invariants(wg.data)
        check('lathe_wineglass_manifold_and_positive_vol',
              res_wg['is_manifold'] and inv_wg['watertight'] and signed_volume(wg.data) > 0.05)
        check('lathe_wineglass_zero_duplicate_poles', len(pole_bot) == 1 and len(pole_top) == 1)
        check('lathe_wineglass_cylindrical_uvs', res_wg['uv_map'] == 'UVMap' and verify_finite_uvs(wg.data))
        check('lathe_wineglass_dimensions', abs(res_wg['dimensions'][2] - 1.3) < 1e-4)

        # 1b. Hollow mug in 1 call (thickness=0.04): exact analytical hollow volume!
        mug_segs = 64
        res_mug = run_op(ctx, 'create_lathe', {
            'name': 'Mug', 'alias': 'mug',
            'profile': [[0.0, 0.0], [0.4, 0.0], [0.4, 0.9]],
            'segments': mug_segs, 'thickness': 0.04,
        })
        mug = ctx.resolve('$mug')
        inv_mug = action_boolean_ops.mesh_invariants(mug.data)
        poly_factor = mug_segs * 0.5 * math.sin(2.0 * math.pi / mug_segs)
        expected_mug_vol = poly_factor * (0.4**2 * 0.9 - 0.36**2 * 0.86)
        check('lathe_hollow_mug_watertight_exact_volume',
              res_mug['is_manifold'] and inv_mug['watertight']
              and abs(signed_volume(mug.data) - expected_mug_vol) < 1e-3)

        # 1c. Partial arc (180 degrees): watertight cut-plane caps & exact half-volume!
        res_half = run_op(ctx, 'create_lathe', {
            'name': 'HalfMug', 'alias': 'hmug',
            'profile': [[0.0, 0.0], [0.4, 0.0], [0.4, 0.9]],
            'segments': 32, 'angle': math.pi, 'thickness': 0.04, 'cap_ends': True,
        })
        hmug = ctx.resolve('$hmug')
        inv_half = action_boolean_ops.mesh_invariants(hmug.data)
        check('lathe_partial_arc_watertight_half_volume',
              res_half['is_manifold'] and inv_half['watertight']
              and abs(signed_volume(hmug.data) - 0.5 * expected_mug_vol) < 5e-3)

        # 1d. Closed torus-like profile around X axis -> genus=1 watertight positive volume
        ring_prof = [
            [1.0 + 0.25 * math.cos(2.0 * math.pi * k / 16), 0.25 * math.sin(2.0 * math.pi * k / 16)]
            for k in range(16)
        ]
        res_tor = run_op(ctx, 'create_lathe', {
            'name': 'LatheTorus', 'alias': 'ltor', 'profile': ring_prof,
            'segments': 32, 'axis': 'X', 'closed_profile': True,
        })
        ltor = ctx.resolve('$ltor')
        inv_tor = action_boolean_ops.mesh_invariants(ltor.data)
        check('lathe_closed_torus_genus1_axis_x',
              res_tor['is_manifold'] and inv_tor['watertight'] and inv_tor['genus'] == 1
              and signed_volume(ltor.data) > 0.5 and abs(res_tor['dimensions'][0] - 0.5) < 1e-3)

        # 1e. Excessive thickness refuses cleanly
        refused_thick = False
        try:
            run_op(ctx, 'create_lathe', {'profile': [[0.0, 0.0], [0.1, 0.0], [0.1, 0.5]], 'thickness': 0.5})
        except (ValueError, RefusalError):
            refused_thick = True
        check('lathe_excessive_thickness_refused', refused_thick)
    finally:
        cleanup_stage(ctx)


def run_sweep_tests():
    ctx = make_stage('Sweep Stage')
    try:
        # 2a. S-curve ribbon/RECT with CATMULL_ROM: proves ZERO 180-degree Bishop twist flip!
        s_path = [[0, 0, 0], [1, 1.2, 0], [2, 0, 0], [3, -1.2, 0], [4, 0, 0]]
        res_s = run_op(ctx, 'create_sweep', {
            'name': 'SCurve', 'alias': 'scurve', 'path': s_path,
            'interpolation': 'CATMULL_ROM', 'path_subdivisions': 6,
            'profile_preset': 'RECT', 'width': 0.3, 'height': 0.1,
            'cap_ends': True, 'generate_uv': True,
        })
        scurve = ctx.resolve('$scurve')
        inv_s = action_boolean_ops.mesh_invariants(scurve.data)
        # All vertices must stay strictly at Z = +/- 0.05 (ZERO twist flip through inflection!)
        zs = [abs(v.co.z) for v in scurve.data.vertices]
        # Verify top faces along entire S-curve all point strictly +Z (never flipped to -Z!)
        up_faces = [p for p in scurve.data.polygons if abs(p.normal.z) > 0.9]
        top_faces = [p for p in up_faces if p.center.z > 0.0]
        check('sweep_s_curve_zero_bishop_flip',
              res_s['is_manifold'] and inv_s['watertight'] and signed_volume(scurve.data) > 0.1
              and all(abs(z - 0.05) < 1e-4 for z in zs)
              and len(top_faces) >= 24 and all(p.normal.z > 0.99 for p in top_faces)
              and verify_finite_uvs(scurve.data))

        # 2b. Closed rectangular molding frame (LINEAR + CHAMFER_RECT): mitered corners, genus=1
        frame_path = [[0, 0, 0], [2.0, 0, 0], [2.0, 1.0, 0], [0, 1.0, 0]]
        res_fr = run_op(ctx, 'create_sweep', {
            'name': 'MoldingFrame', 'alias': 'frame', 'path': frame_path,
            'interpolation': 'LINEAR', 'closed_path': True,
            'profile_preset': 'CHAMFER_RECT', 'width': 0.2, 'height': 0.12,
        })
        frame = ctx.resolve('$frame')
        inv_fr = action_boolean_ops.mesh_invariants(frame.data)
        check('sweep_closed_mitered_frame_exact_bounds',
              res_fr['is_manifold'] and inv_fr['watertight'] and inv_fr['genus'] == 1
              and abs(res_fr['dimensions'][0] - 2.2) < 1e-3
              and abs(res_fr['dimensions'][1] - 1.2) < 1e-3
              and abs(res_fr['dimensions'][2] - 0.12) < 1e-3)

        # 2c. Tapered I_BEAM (concave ear-clipped caps!) + scale_curve
        res_ib = run_op(ctx, 'create_sweep', {
            'name': 'IBeam', 'alias': 'ibeam',
            'path': [[0, 0, 0], [0, 0, 1.5], [0, 0, 3.0]],
            'profile_preset': 'I_BEAM', 'width': 0.3, 'height': 0.4,
            'scale_curve': [1.5, 0.8, 1.2],
        })
        ibeam = ctx.resolve('$ibeam')
        inv_ib = action_boolean_ops.mesh_invariants(ibeam.data)
        check('sweep_tapered_ibeam_watertight_concave_caps',
              res_ib['is_manifold'] and inv_ib['watertight'] and signed_volume(ibeam.data) > 0.1)

        # 2d. ARCH, L_ANGLE, RING (hollow swept pipe, genus=1) and custom concave profile_points + twist
        for alias, extra in (
            ('arch', {'profile_preset': 'ARCH', 'width': 0.4, 'height': 0.5, 'profile_segments': 16}),
            ('langle', {'profile_preset': 'L_ANGLE', 'width': 0.3, 'height': 0.3}),
            ('ring', {'profile_preset': 'RING', 'radius': 0.2, 'wall_thickness': 0.04, 'profile_segments': 24}),
            ('custom', {
                'profile_points': [[-0.2, -0.2], [0.2, -0.2], [0.2, -0.1], [-0.1, -0.1],
                                   [-0.1, 0.1], [0.2, 0.1], [0.2, 0.2], [-0.2, 0.2]],
                'twist': math.pi / 2.0,
            }),
        ):
            res = run_op(ctx, 'create_sweep', dict(
                {'alias': alias, 'path': [[0, 0, 0], [1, 0, 0.5], [2, 0.5, 1.0]],
                 'interpolation': 'CATMULL_ROM', 'path_subdivisions': 4},
                **extra,
            ))
            obj = ctx.resolve('$' + alias)
            inv = action_boolean_ops.mesh_invariants(obj.data)
            expected_genus = 1 if alias == 'ring' else 0
            check(f'sweep_{alias}_watertight_uvs',
                  res['is_manifold'] and inv['watertight'] and inv['genus'] == expected_genus
                  and signed_volume(obj.data) > 0.01 and verify_finite_uvs(obj.data))
    finally:
        cleanup_stage(ctx)


def run_cleanup_tests():
    ctx = make_stage('Cleanup Stage')
    try:
        # 3a. Torture mesh: inward-wound cube with split/unwelded verts (24 verts), loose verts,
        # loose edge, collinear zero-area degenerate triangle, and broken custom split normals!
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'dirty', 'size': 2.0})
        dirty = ctx.resolve('$dirty')
        bm = bmesh.new()
        bm.from_mesh(dirty.data)
        bmesh.ops.reverse_faces(bm, faces=list(bm.faces))  # Invert ALL 6 faces inward!
        bmesh.ops.split_edges(bm, edges=list(bm.edges))    # Unweld all 6 faces -> 24 duplicate verts!
        # Add 2 loose verts
        bm.verts.new((5.0, 0.0, 0.0))
        bm.verts.new((5.5, 0.0, 0.0))
        # Add 1 loose wire edge
        le0 = bm.verts.new((6.0, 0.0, 0.0))
        le1 = bm.verts.new((7.0, 0.0, 0.0))
        bm.edges.new((le0, le1))
        # Add 1 collinear zero-area degenerate triangle
        d0 = bm.verts.new((8.0, 0.0, 0.0))
        d1 = bm.verts.new((9.0, 0.0, 0.0))
        d2 = bm.verts.new((10.0, 0.0, 0.0))
        bm.faces.new((d0, d1, d2))
        bm.to_mesh(dirty.data)
        bm.free()
        # Inject broken custom split normals
        dirty.data.normals_split_custom_set([(0.0, 0.0, 1.0)] * len(dirty.data.loops))
        check('cleanup_setup_has_custom_normals', dirty.data.has_custom_normals)

        res = run_op(ctx, 'mesh_cleanup', {
            'merge_distance': 0.001,
            'delete_loose': True,
            'dissolve_degenerate': True,
            'degenerate_dist': 0.001,
            'recalculate_normals': True,
            'clear_custom_normals': True,
            'shade_mode': 'AUTO_SMOOTH',
            'smooth_angle_deg': 35.0,
            'add_weighted_normal': True,
        }, '$dirty')
        check('cleanup_merged_verts', res['merged_verts'] == 16)
        check('cleanup_removed_loose', res['removed_loose_verts'] >= 4 and res['removed_loose_edges'] >= 1)
        check('cleanup_dissolved_degenerate', res['dissolved_degenerate'] >= 1)
        check('cleanup_repaired_inward_winding',
              res['was_inward_wound'] is True and res['flipped_faces'] == 6 and abs(res['signed_volume'] - 8.0) < 1e-4)
        check('cleanup_cleared_custom_normals', not dirty.data.has_custom_normals)
        check('cleanup_auto_smooth_and_weighted_normal',
              res['sharp_edges_marked'] == 12
              and all(not p.use_smooth is False for p in dirty.data.polygons)
              and res['is_manifold'] and res['non_manifold_edges'] == 0
              and any(m.type == 'WEIGHTED_NORMAL' and m.keep_sharp for m in dirty.modifiers))

        # 3b. Symmetrize POS_X_TO_NEG_X mirrors +X half-box into watertight symmetric cube
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'half', 'size': 1.0})
        half = ctx.resolve('$half')
        bm2 = bmesh.new()
        bm2.from_mesh(half.data)
        for v in bm2.verts:
            v.co.x += 0.5  # x in [0, 1]
        # Delete the x=0 interior face so symmetrize welds cleanly into a single 2x1x1 watertight box
        bm2.normal_update()
        mid_face = [f for f in bm2.faces if f.normal.x < -0.9][0]
        bmesh.ops.delete(bm2, geom=[mid_face], context='FACES')
        bm2.to_mesh(half.data)
        bm2.free()
        res_sym = run_op(ctx, 'mesh_cleanup', {'symmetrize': 'POS_X_TO_NEG_X'}, '$half')
        xs = [v.co.x for v in half.data.vertices]
        check('cleanup_symmetrize_pos_x_to_neg_x',
              res_sym['is_manifold'] and abs(min(xs) + 1.0) < 1e-4 and abs(max(xs) - 1.0) < 1e-4
              and abs(res_sym['signed_volume'] - 2.0) < 1e-3)

        # 3c. merge_distance=None skips vertex welding cleanly
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'nomerge', 'size': 2.0})
        nm = ctx.resolve('$nomerge')
        bm3 = bmesh.new()
        bm3.from_mesh(nm.data)
        bmesh.ops.split_edges(bm3, edges=list(bm3.edges))
        bm3.to_mesh(nm.data)
        bm3.free()
        res_nm = run_op(ctx, 'mesh_cleanup', {'merge_distance': None, 'recalculate_normals': False}, '$nomerge')
        check('cleanup_null_merge_skips', res_nm['merged_verts'] == 0 and len(nm.data.vertices) == 24)
    finally:
        cleanup_stage(ctx)


def run_bridge_fill_tests():
    ctx = make_stage('BridgeFill Stage')
    try:
        # 4a. BRIDGE_LOOPS auto_boundary_loops=True across 2 open cylinders (4 loops total -> pairs closest cross-component!)
        run_op(ctx, 'create_primitive', {
            'primitive': 'CYLINDER', 'alias': 'cyl_a', 'radius': 0.8, 'depth': 0.6, 'segments': 16,
            'cap_ends': False, 'location': [0, 0, -0.8],
        })
        run_op(ctx, 'create_primitive', {
            'primitive': 'CYLINDER', 'alias': 'cyl_b', 'radius': 0.5, 'depth': 0.6, 'segments': 16,
            'cap_ends': False, 'location': [0, 0, 0.8],
        })
        run_op(ctx, 'object_join', {'sources': ['$cyl_b']}, '$cyl_a')
        res_br = run_op(ctx, 'mesh_bridge_fill', {
            'operation': 'BRIDGE_LOOPS', 'auto_boundary_loops': True,
            'cuts': 3, 'smoothness': 0.5, 'profile_factor': 0.25,
        }, '$cyl_a')
        check('bridge_loops_auto_pairs_and_cuts',
              res_br['created_faces'] == 16 * 4 and res_br['remaining_boundary_edges'] == 32)

        # 4b. GRID_FILL on 16-vert circular opening (top_rim -> 16 pure quads!) then auto bottom -> watertight!
        run_op(ctx, 'create_primitive', {
            'primitive': 'CYLINDER', 'alias': 'gfcyl', 'radius': 1.0, 'depth': 2.0, 'segments': 16, 'cap_ends': False,
        })
        gfcyl = ctx.resolve('$gfcyl')
        res_gf_top = run_op(ctx, 'mesh_bridge_fill', {
            'operation': 'GRID_FILL', 'edge_selector': 'top_rim',
        }, '$gfcyl')
        top_quads = [p for p in gfcyl.data.polygons if p.normal.z > 0.9]
        check('grid_fill_16vert_pure_quads',
              res_gf_top['created_faces'] == 16 and len(top_quads) == 16
              and all(len(p.vertices) == 4 for p in top_quads)
              and res_gf_top['remaining_boundary_edges'] == 16 and not res_gf_top['is_manifold'])
        res_gf_bot = run_op(ctx, 'mesh_bridge_fill', {
            'operation': 'GRID_FILL', 'auto_boundary_loops': True,
        }, '$gfcyl')
        check('grid_fill_auto_closes_manifold',
              res_gf_bot['created_faces'] == 16 and res_gf_bot['remaining_boundary_edges'] == 0
              and res_gf_bot['is_manifold'] and signed_volume(gfcyl.data) > 5.0)

        # Odd loop (7 verts) refuses cleanly for GRID_FILL without mutating staged mesh!
        run_op(ctx, 'create_primitive', {
            'primitive': 'CYLINDER', 'alias': 'odd_cyl', 'radius': 1.0, 'depth': 2.0, 'segments': 7, 'cap_ends': False,
        })
        odd_cyl = ctx.resolve('$odd_cyl')
        f_odd_before = len(odd_cyl.data.polygons)
        refused_odd = False
        try:
            run_op(ctx, 'mesh_bridge_fill', {'operation': 'GRID_FILL', 'auto_boundary_loops': True}, '$odd_cyl')
        except RefusalError as err:
            refused_odd = 'CAP_HOLES' in str(err)
        check('grid_fill_odd_loop_refused_and_unmodified',
              refused_odd and len(odd_cyl.data.polygons) == f_odd_before)

        # 4c. CAP_HOLES closes odd 7-vert cylinder cleanly into watertight manifold solid!
        res_cap = run_op(ctx, 'mesh_bridge_fill', {'operation': 'CAP_HOLES', 'auto_boundary_loops': True}, '$odd_cyl')
        check('cap_holes_closes_odd_cylinder',
              res_cap['created_faces'] == 2 and res_cap['remaining_boundary_edges'] == 0
              and res_cap['is_manifold'] and signed_volume(odd_cyl.data) > 4.0)

        # 4d. SOLIDIFY_SHELL turns open lathe bowl into watertight manifold shell!
        run_op(ctx, 'create_lathe', {
            'name': 'OpenBowl', 'alias': 'bowl',
            'profile': [[0.0, 0.0], [0.25, 0.02], [0.5, 0.25], [0.6, 0.55]],
            'segments': 32, 'cap_ends': False, 'thickness': 0.0,
        })
        bowl = ctx.resolve('$bowl')
        res_sol = run_op(ctx, 'mesh_bridge_fill', {
            'operation': 'SOLIDIFY_SHELL', 'thickness': 0.04,
        }, '$bowl')
        check('solidify_shell_bowl_watertight_manifold',
              res_sol['is_manifold'] and res_sol['remaining_boundary_edges'] == 0
              and res_sol['created_faces'] > 64 and signed_volume(bowl.data) > 0.01)

        # 4e. POKE on cube top face creates 4 tris, stays manifold with unchanged volume
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'pbox', 'size': 2.0})
        pbox = ctx.resolve('$pbox')
        res_poke = run_op(ctx, 'mesh_bridge_fill', {'operation': 'POKE', 'face_selector': 'top'}, '$pbox')
        check('poke_top_face_4_tris_manifold',
              res_poke['created_faces'] == 4 and len(pbox.data.polygons) == 9
              and res_poke['is_manifold'] and abs(signed_volume(pbox.data) - 8.0) < 1e-4)
    finally:
        cleanup_stage(ctx)


def run_end_to_end_commit_and_undo_test():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = True
    window = bpy.context.window
    before_names = set(bpy.data.objects.keys())

    res = commit_program(window, {
        'mode': 'APPLY',
        'operations': [
            {'kind': 'create_lathe', 'target': None, 'parameters': {
                'name': 'LiveVase', 'alias': 'vase', 'location': [0, 0, 0],
                'profile': [[0.0, 0.0], [0.3, 0.0], [0.45, 0.4], [0.25, 0.85], [0.32, 1.0]],
                'segments': 32, 'thickness': 0.03,
            }},
            {'kind': 'mesh_cleanup', 'target': '$vase', 'parameters': {
                'shade_mode': 'AUTO_SMOOTH', 'smooth_angle_deg': 35.0, 'add_weighted_normal': True,
            }},
            {'kind': 'create_sweep', 'target': None, 'parameters': {
                'name': 'LiveRail', 'alias': 'rail', 'location': [2.0, 0, 0],
                'path': [[0, 0, 0], [1, 0.8, 0], [2, 0, 0], [3, -0.8, 0]],
                'interpolation': 'CATMULL_ROM', 'path_subdivisions': 5,
                'profile_preset': 'ARCH', 'width': 0.2, 'height': 0.25,
            }},
            {'kind': 'create_primitive', 'target': None, 'parameters': {
                'primitive': 'CYLINDER', 'alias': 'cap_cyl', 'name': 'LiveCapped',
                'radius': 0.5, 'depth': 1.0, 'segments': 16, 'cap_ends': False, 'location': [-2.0, 0, 0],
            }},
            {'kind': 'mesh_bridge_fill', 'target': '$cap_cyl', 'parameters': {
                'operation': 'GRID_FILL', 'auto_boundary_loops': True,
            }},
        ],
    })
    check('e2e_program_committed',
          res['status'] == 'committed'
          and {'LiveVase', 'LiveRail', 'LiveCapped'} <= set(bpy.data.objects.keys()))
    vase_obj = bpy.data.objects['LiveVase']
    rail_obj = bpy.data.objects['LiveRail']
    cap_obj = bpy.data.objects['LiveCapped']
    check('e2e_committed_invariants',
          action_boolean_ops.mesh_invariants(vase_obj.data)['watertight']
          and any(m.type == 'WEIGHTED_NORMAL' and m.keep_sharp for m in vase_obj.modifiers)
          and action_boolean_ops.mesh_invariants(rail_obj.data)['watertight']
          and action_boolean_ops.mesh_invariants(cap_obj.data)['watertight'])

    # Single Undo reverts all committed objects cleanly, and Redo restores them!
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    check('e2e_undo_reverts_cleanly', set(bpy.data.objects.keys()) == before_names)
    bpy.ops.ed.redo()
    bpy.context.view_layer.update()
    check('e2e_redo_restores_cleanly',
          {'LiveVase', 'LiveRail', 'LiveCapped'} <= set(bpy.data.objects.keys())
          and any(m.type == 'WEIGHTED_NORMAL' and m.keep_sharp for m in bpy.data.objects['LiveVase'].modifiers))


def _shell_volumes(mesh):
    from angelo_agent import action_mesh_winding
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        comps = action_mesh_winding.face_components(bm)
        return sorted(action_mesh_winding.component_volume_and_bounds(c)[0] for c in comps)
    finally:
        bm.free()


def run_audit_c03_regression_tests():
    """Live Blender regression & held-out tests for all C03 audit findings."""
    import time
    ctx = make_stage('W4 Audit C03 Stage')

    def _add_staged(name, mesh, alias):
        ctx.track_id(mesh)
        obj = ctx.track_id(bpy.data.objects.new(name, mesh))
        ctx.add_object(obj, alias)
        return obj

    try:
        # 1. Bipolar hollow lathe (both ends on axis): outer +V, inner -V, net = V_out - V_in!
        r_egg = run_op(ctx, 'create_lathe', {
            'name': 'HollowEgg', 'alias': 'egg',
            'profile': [[0.0, 0.0], [0.8, 0.25], [1.0, 0.8], [0.8, 1.35], [0.0, 1.6]],
            'segments': 32, 'thickness': 0.15,
        })
        egg_obj = ctx.resolve('$egg')
        egg_vols = _shell_volumes(egg_obj.data)
        egg_net = sum(egg_vols)
        check('c03_hollow_bipolar_lathe_cavity_inward_volume',
              len(egg_vols) == 2 and egg_vols[0] < -0.2 and egg_vols[1] > 1.0
              and abs(egg_net - (egg_vols[1] + egg_vols[0])) < 1e-4
              and 0.0 < egg_net < egg_vols[1]
              and abs(r_egg['volume'] - egg_net) < 1e-3
              and action_boolean_ops.mesh_invariants(egg_obj.data)['watertight'])

        # 2. Closed RING sweep: inner bore normals inward, net volume = V_out - V_in!
        r_ring = run_op(ctx, 'create_sweep', {
            'name': 'ClosedPipe', 'alias': 'cpipe',
            'path': [[2, 0, 0], [0, 2, 0], [-2, 0, 0], [0, -2, 0]],
            'interpolation': 'CATMULL_ROM', 'path_subdivisions': 6, 'closed_path': True,
            'profile_preset': 'RING', 'radius': 0.3, 'wall_thickness': 0.1, 'profile_segments': 16,
        })
        ring_obj = ctx.resolve('$cpipe')
        ring_vols = _shell_volumes(ring_obj.data)
        ring_net = sum(ring_vols)
        check('c03_closed_ring_sweep_cavity_inward_volume',
              len(ring_vols) == 2 and ring_vols[0] < -0.5 and ring_vols[1] > 1.5
              and 0.0 < ring_net < ring_vols[1]
              and abs(r_ring['volume'] - ring_net) < 1e-2
              and action_boolean_ops.mesh_invariants(ring_obj.data)['watertight'])

        # 3. SOLIDIFY_SHELL on closed cube keeps inner cavity inward (net = 8 - 1.6^3 = 3.904)!
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'size': 2.0, 'alias': 'hcube', 'name': 'HollowCube'})
        run_op(ctx, 'mesh_bridge_fill', {'operation': 'SOLIDIFY_SHELL', 'thickness': 0.2}, target='$hcube')
        hc_obj = ctx.resolve('$hcube')
        hc_vols = _shell_volumes(hc_obj.data)
        hc_net = sum(hc_vols)
        check('c03_solidify_closed_shell_cavity_inward',
              len(hc_vols) == 2 and hc_vols[0] < -3.5 and hc_vols[1] > 7.5
              and abs(hc_net - (8.0 - 1.6 ** 3)) < 0.05)

        # 4. Translation-invariant winding at (50000, 50000, 50000): outward stays outward, inverted repaired, hollow preserved!
        far_mesh = bpy.data.meshes.new('FarCube')
        bm = bmesh.new()
        try:
            bmesh.ops.create_cube(bm, size=1.0)
            for v in bm.verts:
                v.co.x += 50000.0
                v.co.y += 50000.0
                v.co.z += 50000.0
            bm.to_mesh(far_mesh)
        finally:
            bm.free()
        far_obj = _add_staged('FarCube', far_mesh, 'farcube')
        r_far = run_op(ctx, 'mesh_cleanup', {'recalculate_normals': True, 'merge_distance': None}, target='$farcube')
        far_vols = _shell_volumes(far_obj.data)
        check('c03_far_origin_outward_preserved',
              r_far['flipped_faces'] == 0 and len(far_vols) == 1 and abs(far_vols[0] - 1.0) < 1e-3)

        # Invert FarCube and verify cleanup repairs it back to +1.0!
        bm = bmesh.new()
        try:
            bm.from_mesh(far_obj.data)
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
            bm.to_mesh(far_obj.data)
        finally:
            bm.free()
        r_far_fix = run_op(ctx, 'mesh_cleanup', {'recalculate_normals': True, 'merge_distance': None}, target='$farcube')
        check('c03_far_origin_inverted_repaired',
              r_far_fix['flipped_faces'] == 6 and abs(_shell_volumes(far_obj.data)[0] - 1.0) < 1e-3)

        # Translate HollowCube vertices to (50000, 50000, 50000) and run mesh_cleanup -> cavity stays inward!
        bm = bmesh.new()
        try:
            bm.from_mesh(hc_obj.data)
            for v in bm.verts:
                v.co.x += 50000.0
                v.co.y += 50000.0
                v.co.z += 50000.0
            bm.to_mesh(hc_obj.data)
        finally:
            bm.free()
        run_op(ctx, 'mesh_cleanup', {'recalculate_normals': True, 'merge_distance': None}, target='$hcube')
        hc_far_vols = _shell_volumes(hc_obj.data)
        check('c03_far_origin_hollow_cavity_preserved',
              len(hc_far_vols) == 2 and hc_far_vols[0] < -3.5 and hc_far_vols[1] > 7.5)

        # 5. High-valence 64-gon + 20-face non-manifold fan edge runs fast (< 0.5s)
        hv_mesh = bpy.data.meshes.new('HighValence')
        bm = bmesh.new()
        try:
            ring = [bm.verts.new((math.cos(2 * math.pi * i / 64), math.sin(2 * math.pi * i / 64), 0.0)) for i in range(64)]
            bm.faces.new(ring)
            a = bm.verts.new((3.0, 0.0, 0.0))
            b = bm.verts.new((3.0, 0.0, 1.0))
            for k in range(20):
                ang = 2 * math.pi * k / 20.0
                c = bm.verts.new((3.0 + 0.5 * math.cos(ang), 0.5 * math.sin(ang), 0.5))
                bm.faces.new((a, b, c))
            bm.to_mesh(hv_mesh)
        finally:
            bm.free()
        hv_obj = _add_staged('HighValence', hv_mesh, 'hv')
        t0 = time.perf_counter()
        run_op(ctx, 'mesh_cleanup', {'recalculate_normals': True, 'merge_distance': None}, target='$hv')
        check('c03_high_valence_nonmanifold_fast', (time.perf_counter() - t0) < 0.5)

        # 6. Wire-only mesh: omitted delete_loose preserves wires; explicit delete_loose=True deletes them!
        def _make_wire(name, alias):
            wm = bpy.data.meshes.new(name)
            wbm = bmesh.new()
            try:
                vs = [wbm.verts.new((i * 0.5, 0.0, 0.0)) for i in range(5)]
                for i in range(4):
                    wbm.edges.new((vs[i], vs[i + 1]))
                wbm.to_mesh(wm)
            finally:
                wbm.free()
            return _add_staged(name, wm, alias)

        wire_omitted = _make_wire('WireOnlyDefault', 'wire')
        wire_explicit = _make_wire('WireOnlyExplicit', 'wire_exp')
        run_op(ctx, 'mesh_cleanup', {}, target='$wire')
        run_op(ctx, 'mesh_cleanup', {'delete_loose': True}, target='$wire_exp')
        check('c03_wire_only_omitted_preserves_explicit_deletes',
              len(wire_omitted.data.vertices) == 5 and len(wire_omitted.data.edges) == 4
              and len(wire_explicit.data.vertices) == 0 and len(wire_explicit.data.edges) == 0)

        # 7. Millimeter part with genuinely default-sensitive 0.00005 (< 0.0001) vertex pair:
        # omitted merge_distance preserves the 0.00005 detail; explicit merge_distance=0.0001 merges it!
        def _make_mini_gap(name, alias):
            mm = bpy.data.meshes.new(name)
            mbm = bmesh.new()
            try:
                bmesh.ops.create_cube(mbm, size=0.001)
                e0 = next(iter(mbm.edges))
                bmesh.ops.bevel(mbm, geom=[e0], offset=0.000035, segments=1, affect='EDGES', clamp_overlap=True)
                mbm.normal_update()
                mbm.to_mesh(mm)
            finally:
                mbm.free()
            return _add_staged(name, mm, alias)

        mini_omitted = _make_mini_gap('MiniDefault', 'mini')
        mini_explicit = _make_mini_gap('MiniExplicit', 'mini_exp')
        v_mini_init = len(mini_omitted.data.vertices)
        r_mini_def = run_op(ctx, 'mesh_cleanup', {}, target='$mini')
        r_mini_exp = run_op(ctx, 'mesh_cleanup', {'merge_distance': 0.0001}, target='$mini_exp')
        check('c03_miniature_omitted_preserves_explicit_merges',
              r_mini_def['merged_verts'] == 0 and len(mini_omitted.data.vertices) == v_mini_init
              and r_mini_exp['merged_verts'] >= 2 and len(mini_explicit.data.vertices) < v_mini_init)

        # 8. Symmetrize with merge_distance=0.0 welds flush half-box cleanly and strips coplanar cap!
        half_m = bpy.data.meshes.new('HalfSym')
        bm = bmesh.new()
        try:
            bmesh.ops.create_cube(bm, size=1.0)
            for v in bm.verts:
                v.co.x += 0.5  # x in [0, 1], cap face lies at x = 0!
            bm.to_mesh(half_m)
        finally:
            bm.free()
        half_o = _add_staged('HalfSym', half_m, 'halfsym')
        run_op(ctx, 'mesh_cleanup', {'symmetrize': 'POS_X_TO_NEG_X', 'merge_distance': 0.0}, target='$halfsym')
        inv_sym = action_boolean_ops.mesh_invariants(half_o.data)
        check('c03_symmetrize_zero_merge_welds_and_strips_cap',
              inv_sym['watertight'] and inv_sym['non_manifold_edges'] == 0
              and abs(signed_volume(half_o.data) - 2.0) < 1e-3)

        # 9. Authored sharp edges preserved by SMOOTH & AUTO_SMOOTH; stale custom normals auto-cleared; no duplicate WN!
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'size': 1.0, 'alias': 'sharpc', 'name': 'SharpCube'})
        sc_obj = ctx.resolve('$sharpc')
        sc_obj.data.edges[0].use_edge_sharp = True
        sc_obj.data.normals_split_custom_set([(0.0, 0.0, 1.0)] * len(sc_obj.data.loops))
        r_sh = run_op(ctx, 'mesh_cleanup', {'shade_mode': 'SMOOTH', 'add_weighted_normal': True}, target='$sharpc')
        r_sh2 = run_op(ctx, 'mesh_cleanup', {'shade_mode': 'AUTO_SMOOTH', 'add_weighted_normal': True}, target='$sharpc')
        wn_mods = [m for m in sc_obj.modifiers if m.type == 'WEIGHTED_NORMAL']
        check('c03_sharp_preserved_custom_cleared_and_single_wn',
              sc_obj.data.edges[0].use_edge_sharp is True
              and r_sh['custom_normals_cleared'] is True
              and sc_obj.data.attributes.get('custom_normal') is None
              and len(wn_mods) == 1 and r_sh2['weighted_normal_modifier'] == wn_mods[0].name)

        # 10. Explicit 1-loop BRIDGE_LOOPS and interior non-boundary edge loop refuse with VALIDATION (not UNKNOWN)!
        run_op(ctx, 'create_primitive', {'primitive': 'CYLINDER', 'segments': 8, 'cap_ends': False, 'alias': 'ocyl', 'name': 'OCyl'})
        err_code_1 = None
        try:
            run_op(ctx, 'mesh_bridge_fill', {
                'operation': 'BRIDGE_LOOPS', 'edge_selector': {'preset': 'TOP_RIM'},
            }, target='$ocyl')
        except RefusalError as exc:
            err_code_1 = exc.code
        check('c03_bridge_single_loop_refused_validation', err_code_1 == 'VALIDATION')

        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'size': 1.0, 'alias': 'closedb', 'name': 'ClosedB'})
        err_code_2 = None
        try:
            run_op(ctx, 'mesh_bridge_fill', {
                'operation': 'CAP_HOLES', 'edge_indices': [0, 1, 2, 3],
            }, target='$closedb')
        except RefusalError as exc:
            err_code_2 = exc.code
        check('c03_cap_interior_edges_refused_validation', err_code_2 == 'VALIDATION')

        # 11. Automatic no-op CAP_HOLES on closed cube does NOT bump topology_versions!
        step_before = ctx.topology_versions.get(ctx.resolve('$closedb'), 0)
        r_noop = run_op(ctx, 'mesh_bridge_fill', {'operation': 'CAP_HOLES', 'auto_boundary_loops': True}, target='$closedb')
        step_after = ctx.topology_versions.get(ctx.resolve('$closedb'), 0)
        check('c03_cap_holes_noop_preserves_topology_step',
              r_noop['created_faces'] == 0 and step_after == step_before)

        # 12. Self-folding hairpin miter sweep refused with VALIDATION!
        err_fold = None
        try:
            run_op(ctx, 'create_sweep', {
                'name': 'BadFold', 'alias': 'badfold',
                'path': [[0, 0, 0], [1, 0, 0], [0.2, 0.05, 0]],
                'profile_preset': 'CIRCLE', 'radius': 0.5,
            })
        except RefusalError as exc:
            err_fold = exc.code
        check('c03_self_folding_sweep_refused_validation', err_fold == 'VALIDATION')

        # 12b. Held-out: mesh_cleanup clears stale custom_normal on merge topology change even with shade_mode=KEEP!
        dup_m = bpy.data.meshes.new('DupCustom')
        bm = bmesh.new()
        try:
            bmesh.ops.create_cube(bm, size=1.0)
            bmesh.ops.split_edges(bm, edges=list(bm.edges))
            bm.to_mesh(dup_m)
        finally:
            bm.free()
        dup_m.normals_split_custom_set([(0.0, 0.0, 1.0)] * len(dup_m.loops))
        dup_o = _add_staged('DupCustom', dup_m, 'dupcustom')
        r_dup = run_op(ctx, 'mesh_cleanup', {
            'merge_distance': 0.001, 'recalculate_normals': False, 'shade_mode': 'KEEP',
        }, target='$dupcustom')
        check('c03_custom_normals_cleared_on_merge_topology_change',
              r_dup['merged_verts'] > 0 and r_dup['custom_normals_cleared'] is True
              and dup_o.data.attributes.get('custom_normal') is None)

        # 12c. Held-out: open RING sweep (cap_ends=False) preserves inner bore inward normals!
        run_op(ctx, 'create_sweep', {
            'name': 'OpenRingPipe', 'alias': 'openring',
            'path': [[0, 0, 0], [0, 0, 2]],
            'profile_preset': 'RING', 'radius': 0.5, 'wall_thickness': 0.15,
            'profile_segments': 16, 'cap_ends': False,
        })
        or_obj = ctx.resolve('$openring')
        inner_inward = outer_outward = 0
        for poly in or_obj.data.polygons:
            c = poly.center
            rad = Vector((c.x, c.y, 0.0))
            if rad.length < 0.42:
                if poly.normal.dot(rad.normalized()) < -0.9:
                    inner_inward += 1
            else:
                if poly.normal.dot(rad.normalized()) > 0.9:
                    outer_outward += 1
        check('c03_open_ring_sweep_inner_bore_inward', inner_inward >= 16 and outer_outward >= 16)

        # 12d. Held-out: explicit 3-loop BRIDGE_LOOPS & loop+dangling edge refused with VALIDATION;
        # bounded KDTree auto-pairing across 300 triangular loops in 2 components runs fast & pairs closest!
        m3 = bpy.data.meshes.new('ThreeLoops')
        bm = bmesh.new()
        try:
            for z_off in (0.0, 1.0, 2.0):
                bmesh.ops.create_circle(bm, cap_ends=False, radius=0.4, segments=6,
                                        matrix=Matrix.Translation((0.0, 0.0, z_off)))
            bm.to_mesh(m3)
        finally:
            bm.free()
        o3 = _add_staged('ThreeLoops', m3, 'three_loops')
        err_3l = None
        try:
            run_op(ctx, 'mesh_bridge_fill', {
                'operation': 'BRIDGE_LOOPS', 'edge_indices': list(range(len(o3.data.edges))),
            }, target='$three_loops')
        except RefusalError as exc:
            err_3l = exc.code
        check('c03_bridge_3_loops_refused_validation', err_3l == 'VALIDATION')

        # r2 SHOULD-3: Two tightly-clustered connected sheets (Component A: 15x20=300 holes at z=0,
        # Component B: 7x7=49 holes at z>=0.35 directly above A's hole (4,5)) where BOTH winning loops have >32
        # closer neighbors in their own component (<0.34 < 0.35) so the first KD-tree pass finds ZERO cross-component
        # pairs and the winning endpoints MUST come from the fallback search!
        from angelo_agent.action_mesh_loops import auto_pair_boundary_loops
        m_kd = bpy.data.meshes.new('ManyLoopsKD')
        bm = bmesh.new()
        try:
            nx, ny, sp_a = 15, 20, 0.06
            cx_win, cy_win = (4 + 0.5) * sp_a, (5 + 0.5) * sp_a
            grid_a = [[bm.verts.new((ix * sp_a, iy * sp_a, 0.0)) for iy in range(ny + 1)] for ix in range(nx + 1)]
            for ix in range(nx):
                cx = (ix + 0.5) * sp_a
                for iy in range(ny):
                    cy = (iy + 0.5) * sp_a
                    a, b, c, d = grid_a[ix][iy], grid_a[ix + 1][iy], grid_a[ix + 1][iy + 1], grid_a[ix][iy + 1]
                    h0 = bm.verts.new((cx - 0.01, cy - 0.01, 0.0))
                    h1 = bm.verts.new((cx + 0.01, cy - 0.01, 0.0))
                    h2 = bm.verts.new((cx, cy + 0.01, 0.0))
                    bm.faces.new((a, b, h1, h0))
                    bm.faces.new((b, c, h2, h1))
                    bm.faces.new((c, d, h2))
                    bm.faces.new((d, a, h0, h2))
            # Component B: 7x7 connected sheet (49 holes + outer loop) with spacing 0.04 (max own-diameter 0.34 < 0.35),
            # gently dished upward so center hole (3,3) sits at exact z=0.35 directly over A's hole (4,5)!
            nb, sp_b = 7, 0.04
            bx0, by0 = cx_win - 3.5 * sp_b, cy_win - 3.5 * sp_b
            def _bz(x, y):
                return 0.35 + 0.35 * ((x - cx_win) ** 2 + (y - cy_win) ** 2)
            grid_b = [[bm.verts.new((bx0 + ix * sp_b, by0 + iy * sp_b, _bz(bx0 + ix * sp_b, by0 + iy * sp_b)))
                       for iy in range(nb + 1)] for ix in range(nb + 1)]
            for ix in range(nb):
                cx = bx0 + (ix + 0.5) * sp_b
                for iy in range(nb):
                    cy = by0 + (iy + 0.5) * sp_b
                    a, b, c, d = grid_b[ix][iy], grid_b[ix + 1][iy], grid_b[ix + 1][iy + 1], grid_b[ix][iy + 1]
                    zb = 0.35 if (ix == 3 and iy == 3) else _bz(cx, cy)
                    h0 = bm.verts.new((cx - 0.01, cy - 0.01, zb))
                    h1 = bm.verts.new((cx + 0.01, cy - 0.01, zb))
                    h2 = bm.verts.new((cx, cy + 0.01, zb))
                    bm.faces.new((a, b, h1, h0))
                    bm.faces.new((b, c, h2, h1))
                    bm.faces.new((c, d, h2))
                    bm.faces.new((d, a, h0, h2))
            bm.normal_update()
            bm.to_mesh(m_kd)
            bm.verts.index_update()
            bm.edges.index_update()
            kd_stats = {}
            auto_pair_boundary_loops(bm, stats=kd_stats)
        finally:
            bm.free()
        kd_obj = _add_staged('ManyLoopsKD', m_kd, 'many_kd')
        polys_before = len(kd_obj.data.polygons)
        r_kd = run_op(ctx, 'mesh_bridge_fill', {'operation': 'BRIDGE_LOOPS', 'auto_boundary_loops': True},
                      target='$many_kd')
        bridge_verts = set()
        for poly in kd_obj.data.polygons[polys_before:]:
            for vi in poly.vertices:
                co = kd_obj.data.vertices[vi].co
                bridge_verts.add((round(co.x, 3), round(co.y, 3), round(co.z, 3)))
        expected_endpoints = {
            (round(cx_win - 0.01, 3), round(cy_win - 0.01, 3), 0.0),
            (round(cx_win + 0.01, 3), round(cy_win - 0.01, 3), 0.0),
            (round(cx_win, 3), round(cy_win + 0.01, 3), 0.0),
            (round(cx_win - 0.01, 3), round(cy_win - 0.01, 3), 0.35),
            (round(cx_win + 0.01, 3), round(cy_win - 0.01, 3), 0.35),
            (round(cx_win, 3), round(cy_win + 0.01, 3), 0.35),
        }
        check('c03_auto_bridge_300_loops_kdtree_fallback_endpoints_and_work_bound',
              r_kd['created_faces'] == 3
              and kd_stats['first_pass_cross_pairs'] == 0
              and kd_stats['fallback_components'] == 2
              and kd_stats['pair_evaluations'] < 15000
              and bridge_verts == expected_endpoints)
    finally:
        cleanup_stage(ctx)

    # 13. Live commit REINDEXED_DEPENDENTS guard for vertex-parented child under mesh_cleanup!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    window = bpy.context.window
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
    parent_cube = bpy.context.active_object
    parent_cube.name = 'VertParent'
    # Add a loose vertex so mesh_cleanup changes vertex count/topology!
    bm = bmesh.new()
    try:
        bm.from_mesh(parent_cube.data)
        bm.verts.new((2.0, 0.0, 0.0))
        bm.to_mesh(parent_cube.data)
    finally:
        bm.free()
    bpy.ops.object.empty_add(type='PLAIN_AXES', location=(0, 0, 1))
    child_emp = bpy.context.active_object
    child_emp.name = 'VertChild'
    child_emp.parent = parent_cube
    child_emp.parent_type = 'VERTEX'
    child_emp.parent_vertices = (0, 0, 0)
    bpy.context.view_layer.update()

    def _handle_of(win, obj):
        return {'handle': scene_queries.object_handle(obj), 'revision': scene_queries.object_revision(win, obj)}

    scene_queries.invalidate()
    vp = _handle_of(window, parent_cube)
    res_vp = commit_program(window, {
        'mode': 'APPLY',
        'write_set': [vp],
        'operations': [{'kind': 'mesh_cleanup', 'target': vp['handle'], 'parameters': {'delete_loose': True}}],
    })
    check('c03_vertex_parent_reindex_refused_at_commit',
          res_vp.get('status') == 'failed' and 'REINDEXED_DEPENDENTS' in res_vp.get('error', ''))

    # 14. Live FLESH colliders: None clear AND oversized collider collection budget refusal!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    window = bpy.context.window
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
    body = bpy.context.active_object
    body.name = 'FleshBody'
    col_small = bpy.data.collections.new('SmallCols')
    bpy.context.scene.collection.children.link(col_small)
    bpy.ops.mesh.primitive_cube_add(size=0.5, location=(2, 0, 0))
    c_small = bpy.context.active_object
    col_small.objects.link(c_small)
    col_big = bpy.data.collections.new('HugeCols')
    bpy.context.scene.collection.children.link(col_big)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, location=(4, 0, 0))
    c_big = bpy.context.active_object
    sub = c_big.modifiers.new('Sub', 'SUBSURF')
    sub.levels = 6  # Exceeds MAX_SUBDIVISION_LEVELS!
    col_big.objects.link(c_big)
    bpy.context.view_layer.update()

    scene_queries.invalidate()
    bh = _handle_of(window, body)

    # Add FLESH with SmallCols, then clear with colliders=None in the same program!
    res_f1 = commit_program(window, {
        'mode': 'APPLY',
        'write_set': [bh],
        'operations': [
            {'kind': 'modifier_add', 'target': bh['handle'], 'parameters': {
                'type': 'FLESH', 'name': 'Flesh', 'settings': {'colliders': 'SmallCols', 'strength': 1.0},
            }},
            {'kind': 'modifier_configure', 'target': bh['handle'], 'parameters': {
                'modifier': 'Flesh', 'type': 'FLESH', 'settings': {'colliders': None},
            }},
        ],
    })
    check('c03_flesh_add_and_clear_colliders_none_ok',
          res_f1['status'] == 'committed'
          and 'Flesh' in body.modifiers
          and body.modifiers['Flesh'].collection is None)

    # Now try adding/configuring FLESH with HugeCols (subsurf levels=6) -> refused LIMIT_EXCEEDED before evaluation!
    scene_queries.invalidate()
    bh3 = _handle_of(window, body)
    # Flesh's typed route refuses it at admission: native_programs.precondition itself raises the exact refusal
    # (never a later stage reporting the same code), and the live pointer stays clear (reviews of 46484ba7a97 and
    # a4ea29ae04e, SHOULD).
    bpy.context.view_layer.update()
    canonical = tool_specs.validate_call('angelo_scene_program', {
        'mode': 'APPLY',
        'write_set': [bh3],
        'operations': [
            {'kind': 'modifier_configure', 'target': bh3['handle'], 'parameters': {
                'modifier': 'Flesh', 'type': 'FLESH', 'settings': {'colliders': 'HugeCols'},
            }},
        ],
    })
    try:
        native_programs.precondition(window, 'angelo_scene_program', canonical)
        admission = None
    except RefusalError as error:
        admission = error.code
    refused_at_admission = admission == 'LIMIT_EXCEEDED' and body.modifiers['Flesh'].collection is None
    check('c03_flesh_oversized_collider_budget_refused' + ('' if refused_at_admission else ' (got %r)' % admission),
          refused_at_admission)


def run_q0_0010_regression_tests():
    """Live Blender 5.3 regression tests for Q0-0010 MUSTs 7, 9, 10, 11, 12 and 13."""
    from angelo_agent import action_mesh_winding, scene_queries

    def _handle_of(win, obj):
        return {'handle': scene_queries.object_handle(obj), 'revision': scene_queries.object_revision(win, obj)}

    # --- MUST 7: Live no-op CAP_HOLES preserves datablock identity and linked-duplicate sharing! ---
    bpy.ops.wm.read_factory_settings(use_empty=True)
    win = bpy.context.window
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
    dup_a = bpy.context.active_object
    dup_a.name = 'LinkedClosedA'
    dup_b = bpy.data.objects.new('LinkedClosedB', dup_a.data)
    dup_b.location = (2.0, 0.0, 0.0)
    bpy.context.scene.collection.objects.link(dup_b)
    bpy.context.view_layer.update()
    orig_mesh = dup_a.data
    orig_ptr = orig_mesh.as_pointer()
    orig_uid = orig_mesh.session_uid
    scene_queries.invalidate()
    ha = _handle_of(win, dup_a)
    res_noop = commit_program(win, {
        'mode': 'APPLY',
        'write_set': [ha],
        'operations': [{'kind': 'mesh_bridge_fill', 'target': ha['handle'], 'parameters': {
            'operation': 'CAP_HOLES', 'auto_boundary_loops': True,
        }}],
    })
    check('q0_must7_cap_holes_noop_preserves_linked_datablock_sharing',
          res_noop['status'] == 'committed'
          and res_noop['operation_results'][0]['created_faces'] == 0
          and dup_a.data is dup_b.data
          and dup_a.data == orig_mesh
          and dup_a.data.as_pointer() == orig_ptr
          and dup_a.data.session_uid == orig_uid
          and 'isolated_shared_data' not in res_noop)

    # --- MUST 9 & MUST 10: Perforated bracket + intersecting closed insert; 10,000 disjoint cubes bounded work! ---
    ctx = make_stage('Q0-0010 Winding Stage')
    try:
        def _add_staged(name, mesh, alias):
            obj = bpy.data.objects.new(name, mesh)
            ctx.track_id(mesh)
            ctx.add_object(obj, alias)
            return obj

        # Perforated square bracket (outer 4x4x1, central square hole 2x2x1) + intersecting closed insert:
        # Insert spans x in [-0.4, 1.6], y in [-0.2, 0.2], z in [-0.3, 0.3] -> bounds inside bracket [-2,2]^2x[-0.5,0.5],
        # largest face center at x=0.6? Wait: put insert x in [0.4, 1.8] so center x=1.1 is INSIDE bracket wall [1,2]
        # while its left end x=0.4 protrudes into the central hole [-1, 1]!
        bm_bi = bmesh.new()
        m_bi = bpy.data.meshes.new('BracketAndInsert')
        try:
            # Build perforated square frame via 4 extruded border quads around central hole [-1, 1]^2
            outer = [(-2.0, -2.0), (2.0, -2.0), (2.0, 2.0), (-2.0, 2.0)]
            inner = [(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)]
            ob = [bm_bi.verts.new((x, y, -0.5)) for x, y in outer]
            ot = [bm_bi.verts.new((x, y, 0.5)) for x, y in outer]
            ib = [bm_bi.verts.new((x, y, -0.5)) for x, y in inner]
            it = [bm_bi.verts.new((x, y, 0.5)) for x, y in inner]
            for k in range(4):
                kn = (k + 1) % 4
                bm_bi.faces.new((ob[k], ob[kn], ot[kn], ot[k]))
                bm_bi.faces.new((ib[kn], ib[k], it[k], it[kn]))
                bm_bi.faces.new((ot[k], ot[kn], it[kn], it[k]))
                bm_bi.faces.new((ib[k], ib[kn], ob[kn], ob[k]))
            # Intersecting closed insert: bounds inside bracket, center x=1.2 inside bracket wall [1,2], end x=0.4 in hole!
            ins = bmesh.ops.create_cube(
                bm_bi, size=1.0,
                matrix=Matrix.Translation((1.2, 0.0, 0.0)) @ Matrix.Diagonal((1.4, 0.3, 0.4, 1.0)),
            )
            bm_bi.normal_update()   # recalc_face_normals reads the face normals.
            bmesh.ops.recalc_face_normals(bm_bi, faces=bm_bi.faces)
            bm_bi.normal_update()
            bm_bi.to_mesh(m_bi)
        finally:
            bm_bi.free()
        bi_obj = _add_staged('BracketAndInsert', m_bi, 'bracket_ins')
        run_op(ctx, 'mesh_cleanup', {'recalculate_normals': True, 'merge_distance': None}, target='$bracket_ins')
        bm_chk = bmesh.new()
        try:
            bm_chk.from_mesh(bi_obj.data)
            vols = sorted(action_mesh_winding.component_volume_and_bounds(c)[0]
                          for c in action_mesh_winding.face_components(bm_chk))
        finally:
            bm_chk.free()
        check('q0_must9_intersecting_insert_preserves_outward_winding',
              len(vols) == 2 and vols[0] > 0.1 and vols[1] > 10.0)

        # MUST 10a: 10,000 disjoint cubes (80,000 verts) -> sub-quadratic AABB BVH (< 0.2% of 99.99M pairs, 0 BVH tests)!
        bm_10k = bmesh.new()
        try:
            tmpl_c = bmesh.new()
            try:
                bmesh.ops.create_cube(tmpl_c, size=0.4)
                tmpl_c.verts.index_update()
                c_coords = [tuple(v.co) for v in tmpl_c.verts]
                c_faces = [[v.index for v in f.verts] for f in tmpl_c.faces]
            finally:
                tmpl_c.free()
            for idx in range(10000):
                ox, oy, oz = (idx % 25) * 1.0, ((idx // 25) % 25) * 1.0, (idx // 625) * 1.0
                vs = [bm_10k.verts.new((x + ox, y + oy, z + oz)) for x, y, z in c_coords]
                for idxs in c_faces:
                    bm_10k.faces.new([vs[i] for i in idxs])
            stats_10k = {}
            action_mesh_winding.repair_closed_shell_windings(bm_10k, stats=stats_10k)
        finally:
            bm_10k.free()
        check('q0_must10_10k_disjoint_cubes_subquadratic_zero_bvh',
              stats_10k['shells'] == 10000 and stats_10k['bvh_tests'] == 0 and stats_10k['leaf_checks'] < 200000)

        # MUST 10b: 1,000 unequal-volume disjoint cubes -> spatial 3D AABB BVH stays far below quadratic (999,000)!
        bm_1k = bmesh.new()
        try:
            for idx in range(1000):
                ix, iy, iz = idx % 10, (idx // 10) % 10, idx // 100
                sz = 0.25 + 0.35 * ((idx % 17) / 16.0)
                bmesh.ops.create_cube(bm_1k, size=sz, matrix=Matrix.Translation((ix * 2.0, iy * 2.0, iz * 2.0)))
            stats_1k = {}
            action_mesh_winding.repair_closed_shell_windings(bm_1k, stats=stats_1k)
        finally:
            bm_1k.free()
        check('q0_must10_1k_unequal_cubes_aabb_bvh_subquadratic',
              stats_1k['shells'] == 1000 and stats_1k['bvh_tests'] == 0 and stats_1k['leaf_checks'] < 25000)

        # r2 MUST-4: Concentric boxes (2.0 & 1.8) with inner cavity wound inward and 1 outer face opposite
        # the volume reference corner flipped (pre-recalc outer volume 8/3 < 5.832) MUST keep inner cavity inward!
        bm_cav = bmesh.new()
        m_cav = bpy.data.meshes.new('MixedOuterCavity')
        try:
            bmesh.ops.create_cube(bm_cav, size=2.0)
            outer_faces = list(bm_cav.faces)
            bmesh.ops.recalc_face_normals(bm_cav, faces=outer_faces)
            # Flip the outer face farthest from outer_faces[0]'s first vertex (volume origin) so pre-recalc vol = 8/3!
            ref_v = next(iter(outer_faces[0].verts)).co.copy()
            opp_face = max(outer_faces, key=lambda f: (f.calc_center_median() - ref_v).length_squared)
            bmesh.ops.reverse_faces(bm_cav, faces=[opp_face])
            inner_res = bmesh.ops.create_cube(bm_cav, size=1.8)
            inner_verts = set(inner_res['verts'])
            inner_faces = [f for f in bm_cav.faces if all(v in inner_verts for v in f.verts)]
            bmesh.ops.recalc_face_normals(bm_cav, faces=inner_faces)
            bmesh.ops.reverse_faces(bm_cav, faces=inner_faces)  # Valid inward cavity (-5.832)
            pre_outer_vol = action_mesh_winding.component_volume_and_bounds(outer_faces)[0]
            pre_inner_vol = action_mesh_winding.component_volume_and_bounds(inner_faces)[0]
            bm_cav.normal_update()
            bm_cav.to_mesh(m_cav)
        finally:
            bm_cav.free()
        cav_obj = _add_staged('MixedOuterCavity', m_cav, 'mixed_outer_cav')
        r_cav = run_op(ctx, 'mesh_cleanup', {'recalculate_normals': True, 'merge_distance': None},
                       target='$mixed_outer_cav')
        bm_chk2 = bmesh.new()
        try:
            bm_chk2.from_mesh(cav_obj.data)
            cav_vols = sorted(action_mesh_winding.component_volume_and_bounds(c)[0]
                              for c in action_mesh_winding.face_components(bm_chk2))
        finally:
            bm_chk2.free()
        check('r2_must4_mixed_outer_winding_preserves_inner_cavity_inward',
              abs(pre_outer_vol) < abs(pre_inner_vol) and pre_inner_vol < -5.8
              and len(cav_vols) == 2 and abs(cav_vols[0] + 5.832) < 1e-2 and abs(cav_vols[1] - 8.0) < 1e-2
              and r_cav['flipped_faces'] == 1 and not r_cav['was_inward_wound'])

        # r2 SHOULD-2a: 92 concentric boxes exceed 4096 containment-pair cap and mesh_cleanup preserves LIMIT_EXCEEDED!
        bm_92 = bmesh.new()
        m_92 = bpy.data.meshes.new('Concentric92')
        try:
            for k in range(92):
                bmesh.ops.create_cube(bm_92, size=0.1 + 0.05 * k)
            bm_92.normal_update()
            bm_92.to_mesh(m_92)
        finally:
            bm_92.free()
        _add_staged('Concentric92', m_92, 'conc_92')
        err_92 = None
        try:
            run_op(ctx, 'mesh_cleanup', {'recalculate_normals': True, 'merge_distance': None}, target='$conc_92')
        except RefusalError as exc:
            err_92 = exc.code
        check('r2_should2_concentric_92_preserves_limit_exceeded_through_cleanup', err_92 == 'LIMIT_EXCEEDED')

        # r2 SHOULD-2b: Candidate-heavy concentric subdivided shells cache each BVH once (bvh_builds <= shells)
        # and enforce the bounded triangle-work cap (LIMIT_EXCEEDED) on dense stacks!
        bm_ok_sph = bmesh.new()
        try:
            for k in range(8):
                bmesh.ops.create_icosphere(bm_ok_sph, subdivisions=2, radius=0.2 + 0.15 * k)
            st_sph = {}
            action_mesh_winding.repair_closed_shell_windings(bm_ok_sph, stats=st_sph)
        finally:
            bm_ok_sph.free()
        bm_dense_sph = bmesh.new()
        err_tri_cap = None
        try:
            tmpl = bmesh.new()
            try:
                bmesh.ops.create_icosphere(tmpl, subdivisions=4, radius=1.0)
                tmpl.verts.index_update()
                t_coords = [tuple(v.co) for v in tmpl.verts]
                t_faces = [[v.index for v in f.verts] for f in tmpl.faces]
            finally:
                tmpl.free()
            for k in range(40):
                rad = 0.2 + 0.1 * k
                vs = [bm_dense_sph.verts.new((x * rad, y * rad, z * rad)) for x, y, z in t_coords]
                for idxs in t_faces:
                    bm_dense_sph.faces.new([vs[idx] for idx in idxs])
            try:
                action_mesh_winding.repair_closed_shell_windings(bm_dense_sph)
            except RefusalError as exc:
                err_tri_cap = exc.code
        finally:
            bm_dense_sph.free()
        check('r2_should2_candidate_heavy_cached_bvh_and_tri_work_cap',
              st_sph['shells'] == 8 and st_sph['bvh_tests'] == 28
              and st_sph['bvh_builds'] <= 8 and st_sph['tri_work'] > 0
              and err_tri_cap == 'LIMIT_EXCEEDED')

        # r3 MUST-4: Hollow L-shaped bracket with concave n-gon cavity caps whose vertex-average center lies
        # in the missing L quadrant (outside the outer shell) MUST keep its inset cavity wound inward!
        outer_l = [(0.0, 0.0), (2.0, 0.0), (2.0, 0.8), (0.8, 0.8), (0.8, 2.0), (0.0, 2.0)]
        inner_l = [(0.15, 0.15), (1.85, 0.15), (1.85, 0.65), (0.65, 0.65), (0.65, 1.85), (0.15, 1.85)]
        def _add_extruded_ngon_shell(bm_t, poly_2d, z0, z1, flip=False):
            bot = [bm_t.verts.new((x, y, z0)) for x, y in poly_2d]
            top = [bm_t.verts.new((x, y, z1)) for x, y in poly_2d]
            faces = [bm_t.faces.new(list(reversed(bot))), bm_t.faces.new(top)]
            m_p = len(poly_2d)
            for idx_p in range(m_p):
                jn = (idx_p + 1) % m_p
                faces.append(bm_t.faces.new((bot[idx_p], bot[jn], top[jn], top[idx_p])))
            if flip:
                bmesh.ops.reverse_faces(bm_t, faces=faces)
            return faces

        bm_l = bmesh.new()
        m_l = bpy.data.meshes.new('HollowConcaveL')
        try:
            _add_extruded_ngon_shell(bm_l, outer_l, 0.0, 1.0, flip=False)
            inner_l_faces = _add_extruded_ngon_shell(bm_l, inner_l, 0.15, 0.85, flip=True)
            # Confirm largest inner face median center lies in the missing quadrant (> 0.8, > 0.8) outside outer_l!
            l_cap_center = max(inner_l_faces, key=lambda f: f.calc_area()).calc_center_median()
            bm_l.normal_update()
            bm_l.to_mesh(m_l)
        finally:
            bm_l.free()
        l_obj = _add_staged('HollowConcaveL', m_l, 'hollow_concave_l')
        run_op(ctx, 'mesh_cleanup', {'recalculate_normals': True, 'merge_distance': None}, target='$hollow_concave_l')
        bm_l_chk = bmesh.new()
        try:
            bm_l_chk.from_mesh(l_obj.data)
            l_vols = sorted(action_mesh_winding.component_volume_and_bounds(c)[0]
                            for c in action_mesh_winding.face_components(bm_l_chk))
        finally:
            bm_l_chk.free()
        check('r3_must4_concave_l_cavity_stays_inward_after_cleanup',
              l_cap_center.x > 0.8 and l_cap_center.y > 0.8
              and len(l_vols) == 2 and l_vols[0] < -0.5 and l_vols[1] > 2.0)

        # r3 MUST-5: Default staged mesh_cleanup on 10,000 cubes (60,000 faces, half inverted) MUST call
        # native recalc_face_normals ONCE and batch reverse_faces (not O(C * F) per-component scans)!
        m_10k_clean = bpy.data.meshes.new('Cubes10kCleanup')
        bm_10k_c = bmesh.new()
        try:
            tmpl_c = bmesh.new()
            try:
                bmesh.ops.create_cube(tmpl_c, size=0.4)
                tmpl_c.verts.index_update()
                c_coords = [tuple(v.co) for v in tmpl_c.verts]
                c_faces = [[v.index for v in f.verts] for f in tmpl_c.faces]
            finally:
                tmpl_c.free()
            for idx in range(10000):
                ox, oy, oz = (idx % 25) * 1.0, ((idx // 25) % 25) * 1.0, (idx // 625) * 1.0
                vs = [bm_10k_c.verts.new((x + ox, y + oy, z + oz)) for x, y, z in c_coords]
                for idxs in c_faces:
                    f_verts = [vs[i] for i in (reversed(idxs) if idx % 2 == 1 else idxs)]
                    bm_10k_c.faces.new(f_verts)
            bm_10k_c.normal_update()
            bm_10k_c.to_mesh(m_10k_clean)
        finally:
            bm_10k_c.free()
        obj_10k = _add_staged('Cubes10kCleanup', m_10k_clean, 'cubes_10k_clean')
        recalc_calls = reverse_calls = 0
        orig_recalc = bmesh.ops.recalc_face_normals
        orig_reverse = bmesh.ops.reverse_faces
        def _count_recalc(*a, **kw):
            nonlocal recalc_calls
            recalc_calls += 1
            return orig_recalc(*a, **kw)
        def _count_reverse(*a, **kw):
            nonlocal reverse_calls
            reverse_calls += 1
            return orig_reverse(*a, **kw)
        bmesh.ops.recalc_face_normals = _count_recalc
        bmesh.ops.reverse_faces = _count_reverse
        try:
            r_10k = run_op(ctx, 'mesh_cleanup', {
                'recalculate_normals': True, 'merge_distance': None, 'dissolve_degenerate': False,
            }, target='$cubes_10k_clean')
        finally:
            bmesh.ops.recalc_face_normals = orig_recalc
            bmesh.ops.reverse_faces = orig_reverse
        check('r3_must5_staged_cleanup_10k_cubes_single_recalc_and_batched_reverse',
              recalc_calls == 1 and reverse_calls <= 1 and r_10k['flipped_faces'] == 30000
              and len(obj_10k.data.polygons) == 60000)

        # r3 SHOULD-1 & r4 SHOULD-3: Heavily intersecting dense shells cap every native BVHTree.overlap query
        # pre-allocation (<= 4096 tri product AND <= 4096 returned pairs)!
        orig_bvh_cls = action_mesh_winding.BVHTree
        ov_metrics = {'calls': 0, 'max_tri_product': 0, 'max_pairs': 0}

        class _InstrumentedBVH:
            def __init__(self, inner, n_tris):
                self._inner = inner
                self._n_tris = n_tris

            @classmethod
            def FromPolygons(cls, verts, polys, **kw):
                return cls(orig_bvh_cls.FromPolygons(verts, polys, **kw), len(polys))

            def overlap(self, other):
                ov_metrics['calls'] += 1
                ov_metrics['max_tri_product'] = max(ov_metrics['max_tri_product'], self._n_tris * other._n_tris)
                res = self._inner.overlap(other._inner)
                ov_metrics['max_pairs'] = max(ov_metrics['max_pairs'], len(res))
                return res

            def ray_cast(self, *args, **kw):
                return self._inner.ray_cast(*args, **kw)

        bm_ov = bmesh.new()
        try:
            res_out = bmesh.ops.create_icosphere(bm_ov, subdivisions=3, radius=1.0)
            for v in res_out['verts']:
                if v.co.x > 0.75 and abs(v.co.y) < 0.25 and abs(v.co.z) < 0.25:
                    v.co.x = 0.55  # Local inward dent: outer AABB still encloses inner, but surfaces intersect!
            bmesh.ops.create_icosphere(bm_ov, subdivisions=3, radius=0.72)
            st_ov = {}
            action_mesh_winding.BVHTree = _InstrumentedBVH
            try:
                action_mesh_winding.repair_closed_shell_windings(bm_ov, stats=st_ov)
            finally:
                action_mesh_winding.BVHTree = orig_bvh_cls
        finally:
            bm_ov.free()
        check('r3_should1_intersecting_dense_shells_bounded_overlap_reject',
              st_ov['shells'] == 2 and st_ov['overlap_rejected'] == 1 and st_ov['tri_work'] > 0
              and ov_metrics['calls'] >= 1
              and ov_metrics['max_tri_product'] <= 4096 and ov_metrics['max_pairs'] <= 4096)

        # r4 MUST-3: Thin hollow enclosure with 32x256 quad grids on broad faces MUST succeed well within
        # the 1.5M triangle work budget before rotation, after diagonal 3D rotation, AND after shuffling face order,
        # while capping every native BVHTree.overlap call to <= 4096 pre-allocation pairs!
        def _build_thin_enclosure(nx=32, ny=256, rotate=False, shuffle_faces=False):
            bm_e = bmesh.new()
            def _add_shell(lx, ly, lz, inset):
                x0, x1 = -lx * 0.5 + inset, lx * 0.5 - inset
                y0, y1 = -ly * 0.5 + inset, ly * 0.5 - inset
                z0, z1 = -lz * 0.5 + inset, lz * 0.5 - inset
                bot = [[bm_e.verts.new((x0 + (x1 - x0) * i / nx, y0 + (y1 - y0) * j / ny, z0))
                        for j in range(ny + 1)] for i in range(nx + 1)]
                top = [[bm_e.verts.new((x0 + (x1 - x0) * i / nx, y0 + (y1 - y0) * j / ny, z1))
                        for j in range(ny + 1)] for i in range(nx + 1)]
                quads = []
                for i in range(nx):
                    for j in range(ny):
                        quads.append((bot[i][j], bot[i][j + 1], bot[i + 1][j + 1], bot[i + 1][j]))
                        quads.append((top[i][j], top[i + 1][j], top[i + 1][j + 1], top[i][j + 1]))
                for i in range(nx):
                    quads.append((bot[i][0], bot[i + 1][0], top[i + 1][0], top[i][0]))
                    quads.append((bot[i + 1][ny], bot[i][ny], top[i][ny], top[i + 1][ny]))
                for j in range(ny):
                    quads.append((bot[0][j + 1], bot[0][j], top[0][j], top[0][j + 1]))
                    quads.append((bot[nx][j], bot[nx][j + 1], top[nx][j + 1], top[nx][j]))
                if shuffle_faces:
                    random.Random(42 + int(inset * 1000)).shuffle(quads)
                for q in quads:
                    bm_e.faces.new(q)
            _add_shell(4.0, 4.0, 0.2, 0.0)
            _add_shell(4.0, 4.0, 0.2, 0.03)
            if rotate:
                bmesh.ops.rotate(bm_e, cent=(0.0, 0.0, 0.0),
                                 matrix=Euler((0.55, 0.65, 0.75), 'XYZ').to_matrix(), verts=list(bm_e.verts))
            bm_e.normal_update()
            return bm_e

        for enc_tag, rot_flag, shuf_flag in (
            ('unrotated', False, False),
            ('rotated_diag', True, False),
            ('rotated_shuffled', True, True),
        ):
            bm_enc = _build_thin_enclosure(32, 256, rotate=rot_flag, shuffle_faces=shuf_flag)
            enc_ov = {'calls': 0, 'max_tri_product': 0, 'max_pairs': 0}

            class _EncBVH:
                def __init__(self, inner, n_tris):
                    self._inner = inner
                    self._n_tris = n_tris

                @classmethod
                def FromPolygons(cls, verts, polys, **kw):
                    return cls(orig_bvh_cls.FromPolygons(verts, polys, **kw), len(polys))

                def overlap(self, other):
                    enc_ov['calls'] += 1
                    enc_ov['max_tri_product'] = max(enc_ov['max_tri_product'], self._n_tris * other._n_tris)
                    res = self._inner.overlap(other._inner)
                    enc_ov['max_pairs'] = max(enc_ov['max_pairs'], len(res))
                    return res

                def ray_cast(self, *args, **kw):
                    return self._inner.ray_cast(*args, **kw)

            st_enc = {}
            try:
                action_mesh_winding.BVHTree = _EncBVH
                try:
                    action_mesh_winding.repair_closed_shell_windings(bm_enc, recalc_per_component=True, stats=st_enc)
                finally:
                    action_mesh_winding.BVHTree = orig_bvh_cls
                enc_vols = sorted(action_mesh_winding.component_volume_and_bounds(c)[0]
                                  for c in action_mesh_winding.face_components(bm_enc))
            finally:
                bm_enc.free()
            check(f'r4_must3_thin_enclosure_32x256_spatial_bvh_{enc_tag}',
                  st_enc['shells'] == 2 and st_enc['overlap_rejected'] == 0
                  and st_enc['tri_work'] < 1_500_000
                  and enc_ov['max_tri_product'] <= 4096 and enc_ov['max_pairs'] <= 4096
                  and len(enc_vols) == 2 and enc_vols[0] < -2.0 and enc_vols[1] > 3.0)

        # --- MUST 12: Valid closed lathes with 1 axis run ---
        r_cl = run_op(ctx, 'create_lathe', {
            'name': 'ClosedAxisCyl', 'alias': 'closed_cyl',
            'profile': [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
            'closed_profile': True, 'segments': 32,
        })
        cl_obj = ctx.resolve('$closed_cyl')
        inv_cl = action_boolean_ops.mesh_invariants(cl_obj.data)
        loose_cl = sum(1 for v in cl_obj.data.vertices if not any(v.index in p.vertices for p in cl_obj.data.polygons))
        check('q0_must12_closed_lathe_contiguous_axis_capped_cylinder',
              r_cl['is_manifold'] and inv_cl['watertight'] and inv_cl['non_manifold_edges'] == 0
              and loose_cl == 0 and abs(signed_volume(cl_obj.data) - math.pi) < 0.05)

        r_cl3 = run_op(ctx, 'create_lathe', {
            'name': 'ClosedAxisCyl3', 'alias': 'closed_cyl3',
            'profile': [[0.0, 0.0], [0.0, 0.5], [0.0, 1.0], [1.0, 1.0], [1.0, 0.0]],
            'closed_profile': True, 'segments': 24,
        })
        cl3_obj = ctx.resolve('$closed_cyl3')
        loose_cl3 = sum(1 for v in cl3_obj.data.vertices if not any(v.index in p.vertices for p in cl3_obj.data.polygons))
        check('q0_must12_closed_lathe_3pt_axis_run_no_loose_verts',
              r_cl3['is_manifold'] and loose_cl3 == 0 and abs(signed_volume(cl3_obj.data) - math.pi) < 0.06)

        # r2 SHOULD-4: Small-twist (0.1 rad) 2-point RECT sweep builds exact 12 verts matching estimated_work!
        from angelo_agent.action_catalog import estimated_work as _est_work, validate_operation as _val_op
        tw_op = _val_op({'kind': 'create_sweep', 'target': None, 'parameters': {
            'name': 'SmallTwistRect', 'alias': 'small_tw_rect',
            'path': [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]], 'interpolation': 'LINEAR',
            'profile_preset': 'RECT', 'twist': 0.1,
        }})
        run_op(ctx, 'create_sweep', tw_op['parameters'])
        tw_obj = ctx.resolve('$small_tw_rect')
        check('r2_should4_small_twist_rect_sweep_exact_estimated_verts',
              len(tw_obj.data.vertices) == 12 and _est_work(tw_op)['vertices'] == 12)
    finally:
        cleanup_stage(ctx)

    # --- MUST 11: Flesh collider (32x32 subdivided grid) + level-2 Subsurf AFTER Flesh on low-poly body succeeds! ---
    bpy.ops.wm.read_factory_settings(use_empty=True)
    win = bpy.context.window
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
    f_body = bpy.context.active_object
    f_body.name = 'FleshLowBody'
    col_grid = bpy.data.collections.new('GridCols')
    bpy.context.scene.collection.children.link(col_grid)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=33, y_subdivisions=33, size=2.0, location=(3.0, 0.0, 0.0))
    f_grid = bpy.context.active_object
    f_grid.name = 'ColliderGrid32'
    f_grid_sub = f_grid.modifiers.new('ColSub', 'SUBSURF')
    f_grid_sub.levels = 2
    col_grid.objects.link(f_grid)
    bpy.context.view_layer.update()

    scene_queries.invalidate()
    bh_low = _handle_of(win, f_body)
    res_flesh_sub = commit_program(win, {
        'mode': 'APPLY',
        'write_set': [bh_low],
        'operations': [
            {'kind': 'modifier_add', 'target': bh_low['handle'], 'parameters': {
                'type': 'FLESH', 'name': 'Flesh', 'settings': {'colliders': 'GridCols', 'strength': 1.0},
            }},
            {'kind': 'modifier_add', 'target': bh_low['handle'], 'parameters': {
                'type': 'SUBSURF', 'name': 'BodySub', 'settings': {'levels': 2, 'render_levels': 2},
            }},
        ],
    })
    check('q0_must11_flesh_collider_not_multiplied_by_downstream_subsurf',
          res_flesh_sub['status'] == 'committed'
          and [m.type for m in f_body.modifiers] == ['FLESH', 'SUBSURF']
          and f_body.modifiers['Flesh'].collection == col_grid)   # Still the live GridCols, not a stage copy.

    # --- MUST 13: Dense 64-pt Catmull-Rom x 16 subdiv x 64-seg RING sweep refused at preflight before allocation! ---
    dense_path = [[float(i), math.sin(i * 0.2), 0.0] for i in range(64)]
    ctx_pre = make_stage('Q0-0010 Preflight Stage')
    err_code = None
    orig_bmesh_new = bmesh.new
    bmesh_called = False
    def _forbid_bmesh_new(*args, **kwargs):
        nonlocal bmesh_called
        bmesh_called = True
        return orig_bmesh_new(*args, **kwargs)
    try:
        meshes_before = len(bpy.data.meshes)
        bmesh.new = _forbid_bmesh_new
        try:
            run_op(ctx_pre, 'create_sweep', {
                'name': 'TooDenseSweep', 'path': dense_path,
                'interpolation': 'CATMULL_ROM', 'path_subdivisions': 16,
                'profile_preset': 'RING', 'profile_segments': 64,
            })
        except RefusalError as exc:
            err_code = exc.code
        finally:
            bmesh.new = orig_bmesh_new
        meshes_after = len(bpy.data.meshes)
    finally:
        cleanup_stage(ctx_pre)
    check('q0_must13_dense_catmull_rom_sweep_refused_at_preflight_before_alloc',
          err_code == 'LIMIT_EXCEEDED' and (not bmesh_called) and meshes_after == meshes_before)


def run_r2_must5_full_multi_run_lathe_test():
    """Independently runnable multi-axis-run hollow lathe stage (r2 MUST-5a / r4 SHOULD-3)."""
    from angelo_agent import action_mesh_winding
    multi_prof = [[0.0, 0.0], [2.0, 0.0], [2.0, 3.0], [0.0, 3.0],
                  [0.0, 2.0], [1.0, 2.0], [1.0, 1.0], [0.0, 1.0]]
    ctx_m = make_stage('MultiRun Full Stage')
    try:
        r_multi = run_op(ctx_m, 'create_lathe', {
            'name': 'ClosedMultiRunHollow', 'alias': 'closed_multi',
            'profile': multi_prof, 'closed_profile': True, 'segments': 32,
        })
        multi_obj = ctx_m.resolve('$closed_multi')
        inv_multi = action_boolean_ops.mesh_invariants(multi_obj.data)
        loose_multi = sum(1 for v in multi_obj.data.vertices
                          if not any(v.index in p.vertices for p in multi_obj.data.polygons))
        bm_mc = bmesh.new()
        try:
            bm_mc.from_mesh(multi_obj.data)
            m_vols = sorted(action_mesh_winding.component_volume_and_bounds(c)[0]
                            for c in action_mesh_winding.face_components(bm_mc))
        finally:
            bm_mc.free()
        check('r2_must5_closed_lathe_multi_axis_runs_outer_and_cavity',
              r_multi['is_manifold'] and inv_multi['watertight'] and inv_multi['non_manifold_edges'] == 0
              and loose_multi == 0 and len(m_vols) == 2
              and abs(m_vols[0] + math.pi) < 0.15 and abs(m_vols[1] - 12.0 * math.pi) < 0.6
              and abs(signed_volume(multi_obj.data) - 11.0 * math.pi) < 0.6)
    finally:
        cleanup_stage(ctx_m)


def run_r2_must5_partial_3pt_orphan_test():
    """Independently runnable 3-point axis-run partial lathe orphan-pole stage (r2 MUST-5b / r4 SHOULD-3)."""
    ctx_p3 = make_stage('Partial3Pt Stage')
    try:
        run_op(ctx_p3, 'create_lathe', {
            'name': 'Partial3PtAxisRun', 'alias': 'partial_3pt',
            'profile': [[0.0, 0.0], [0.0, 0.5], [0.0, 1.0], [1.0, 1.0], [1.0, 0.0]],
            'closed_profile': True, 'angle': math.pi, 'cap_ends': False, 'segments': 16,
        })
        p3_obj = ctx_p3.resolve('$partial_3pt')
        loose_p3 = sum(1 for v in p3_obj.data.vertices
                       if not any(v.index in p.vertices for p in p3_obj.data.polygons))
        check('r2_must5_partial_rev_3pt_axis_run_no_orphan_pole', loose_p3 == 0 and len(p3_obj.data.polygons) > 0)
    finally:
        cleanup_stage(ctx_p3)


def run_r3_must6_uncapped_hollow_lathe_test():
    """Independently runnable uncapped partial hollow lathe opposite-wall stage (r3 MUST-6 / r4 SHOULD-3)."""
    multi_prof = [[0.0, 0.0], [2.0, 0.0], [2.0, 3.0], [0.0, 3.0],
                  [0.0, 2.0], [1.0, 2.0], [1.0, 1.0], [0.0, 1.0]]
    ctx_uncap = make_stage('Uncapped Hollow Lathe Stage')
    try:
        for tag, prof in (('ccw', multi_prof), ('cw', list(reversed(multi_prof)))):
            run_op(ctx_uncap, 'create_lathe', {
                'name': f'PartialHollow_{tag}', 'alias': f'ph_{tag}',
                'profile': prof, 'closed_profile': True, 'angle': math.pi, 'cap_ends': False, 'segments': 16,
            })
            ph_obj = ctx_uncap.resolve(f'$ph_{tag}')
            outer_dots, inner_dots = [], []
            for poly in ph_obj.data.polygons:
                if abs(poly.normal.z) > 0.5:
                    continue
                rad = Vector((poly.center.x, poly.center.y, 0.0))
                r_len = rad.length
                if r_len > 1.5:
                    outer_dots.append(Vector(poly.normal).dot(rad / r_len))
                elif 0.5 < r_len < 1.5:
                    inner_dots.append(Vector(poly.normal).dot(rad / r_len))
            check(f'r3_must6_uncapped_partial_hollow_lathe_opposite_walls_{tag}',
                  len(outer_dots) >= 16 and len(inner_dots) >= 16
                  and min(outer_dots) > 0.9 and max(inner_dots) < -0.9)
    finally:
        cleanup_stage(ctx_uncap)


def run_r4_must2_tapered_sleeve_collinear_test():
    """Independently runnable uncapped tapered sleeve winding test (CCW/CW + collinear point invariance)."""
    base_prof = [[2.0, 0.0], [0.2, 3.0], [0.19, 3.0], [1.99, 0.0]]
    sub_prof = [[2.0, 0.0], [0.2, 3.0], [0.19, 3.0], [1.09, 1.5], [1.99, 0.0]]
    ctx_ts = make_stage('Tapered Sleeve Collinear Stage')
    try:
        for tag, prof in (
            ('base_ccw', base_prof), ('base_cw', list(reversed(base_prof))),
            ('collinear_ccw', sub_prof), ('collinear_cw', list(reversed(sub_prof))),
        ):
            run_op(ctx_ts, 'create_lathe', {
                'name': f'TaperSleeve_{tag}', 'alias': f'ts_{tag}',
                'profile': prof, 'closed_profile': True, 'angle': math.pi, 'cap_ends': False, 'segments': 16,
            })
            obj_ts = ctx_ts.resolve(f'$ts_{tag}')
            outer_dots, inner_dots = [], []
            for poly in obj_ts.data.polygons:
                if abs(poly.normal.z) > 0.9:
                    continue
                rad = Vector((poly.center.x, poly.center.y, 0.0))
                r_est = rad.length / math.cos(math.pi / 32.0)
                r_mid = 1.995 - 0.6 * poly.center.z
                dot_v = Vector(poly.normal).dot(rad.normalized())
                if r_est > r_mid:
                    outer_dots.append(dot_v)
                else:
                    inner_dots.append(dot_v)
            check(f'r4_must2_uncapped_tapered_sleeve_winding_{tag}',
                  len(outer_dots) >= 16 and len(inner_dots) >= 16
                  and min(outer_dots) > 0.8 and max(inner_dots) < -0.8)
    finally:
        cleanup_stage(ctx_ts)


def run_r6_miniature_sleeve_lathe_test():
    """Independently runnable millimetre-scale uncapped lathe sleeve winding test (both orders)."""
    mini_prof = [[0.001, 0.0], [0.0009, 0.0], [0.0009, 0.001], [0.001, 0.001]]
    ctx_mm = make_stage('Miniature Sleeve Lathe Stage')
    try:
        for tag, prof in (('ccw', mini_prof), ('cw', list(reversed(mini_prof)))):
            run_op(ctx_mm, 'create_lathe', {
                'name': f'MiniSleeve_{tag}', 'alias': f'mm_{tag}',
                'profile': prof, 'closed_profile': True, 'angle': math.pi, 'cap_ends': False, 'segments': 16,
            })
            obj_mm = ctx_mm.resolve(f'$mm_{tag}')
            outer_dots, inner_dots = [], []
            for poly in obj_mm.data.polygons:
                if abs(poly.normal.z) > 0.5:
                    continue
                rad = Vector((poly.center.x, poly.center.y, 0.0))
                dot_v = Vector(poly.normal).dot(rad.normalized())
                if rad.length > 0.00095:
                    outer_dots.append(dot_v)
                else:
                    inner_dots.append(dot_v)
            check(f'r6_miniature_2mm_uncapped_sleeve_winding_{tag}',
                  len(outer_dots) >= 16 and len(inner_dots) >= 16
                  and min(outer_dots) > 0.9 and max(inner_dots) < -0.9)
    finally:
        cleanup_stage(ctx_mm)


_INDEPENDENT_SUITES = (
    run_lathe_tests,
    run_sweep_tests,
    run_cleanup_tests,
    run_bridge_fill_tests,
    run_end_to_end_commit_and_undo_test,
    run_audit_c03_regression_tests,
    run_q0_0010_regression_tests,
    run_r2_must5_full_multi_run_lathe_test,
    run_r2_must5_partial_3pt_orphan_test,
    run_r3_must6_uncapped_hollow_lathe_test,
    run_r4_must2_tapered_sleeve_collinear_test,
    run_r6_miniature_sleeve_lathe_test,
)
_failures = []
for _fn in _INDEPENDENT_SUITES:
    try:
        _fn()
    except Exception as _exc:
        _failures.append(f'{_fn.__name__}: {_exc}')
assert not _failures, 'FAILED SUITES:\n' + '\n'.join(_failures)

print('ANGELO_W4_PARAMETRIC_TEST_OK', json.dumps({
    'count': len(checks),
    'checks': checks,
    'paid_requests': 0,
}))
