# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Factory-startup Blender 5.3 live integration tests for Wave 4 Placement & Look-Dev Ops.

Verifies live in Blender 5.3 (both staged and end-to-end commit_program + Undo):
1. material_pbr_preset: all 20 procedural PBR presets (zero missing sockets, valid node links,
   zero use_nodes deprecation warnings, EEVEE Next raytrace refraction on transmissive presets,
   material_display_sync applied), overrides (3-float RGB color, wear, scale, bump_strength,
   emission_strength), bare-string face_selector="top", also multi-object assignment,
   shared=REFUSE vs shared=ALL_USERS commit & Undo rollback.
2. scene_studio_setup: read-only subjects framing across off-center & non-uniformly scaled meshes
   verified via bpy_extras.object_utils.world_to_camera_view over all 8 combined world AABB corners,
   seated cyclorama at subjects_min_z sized 6x span, 3 inverse-square AREA softboxes aimed at center,
   360-degree linear turntable pivot + keyframes + frame_end + midpoint orbit evaluation,
   AGX_PUNCHY color management + Undo rollback, and standalone CAMERA_ONLY mode.
3. object_place_on_surface: read-only BVH surface raycast dropping floating cube onto sloped/curved
   terrain with 0 gap (MIN_FOOTPRINT vs MAX_FOOTPRINT), lifting deeply sunk cube back onto terrain,
   aligning rock normal (align_normal=True & normal_blend=0.5) on a 30-degree ramp, mounting a wall
   sconce horizontally (direction=[1,0,0] with offset), clean NO_SURFACE_HIT refusal on miss without
   mutating target, and Undo rollback.
4. object_arrange: MIRROR_GEOMETRY on asymmetric L-bracket (positive [1,1,1] scale, positive signed
   volume = outward normals, exact reflected vertices, pivot_object read-only dependency,
   merge_into_target=True centerline weld with zero non-manifold edges & 2x volume), RING (OUTWARD
   & TANGENT, linked mesh sharing), ARC (INWARD), STACK (exact world-bounds gap on rotated/scaled
   box), and Undo rollback.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import argparse
from fnmatch import fnmatchcase
import json
import math
from pathlib import Path
import uuid
import warnings

import bmesh
import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Euler, Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))

from program_qa_helpers import commit_fixture_job  # noqa: E402
from angelo_agent import (  # noqa: E402
    action_pbr_spec,
    native_programs,
    scene_queries,
    scene_settings,
    tool_specs,
)
from angelo_agent.action_budget import _update_stage  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.action_kernels import StagedActionContext, apply_operation  # noqa: E402
from angelo_agent.action_spatial import world_bounds  # noqa: E402
from angelo_agent.legacy_names import PROGRAM_STAGE  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

assert '--factory-startup' in sys.argv and bpy.app.background

checks = []
summary = {}


def check(label, condition=True):
    assert condition, f'FAILED CHECK: {label}'
    checks.append(label)


def commit_program(window, args, *, invalidate=False):
    bpy.context.view_layer.update()
    if invalidate:
        scene_queries.invalidate()
    canonical = tool_specs.validate_call('angelo_scene_program', args)
    approved = native_programs.precondition(window, 'angelo_scene_program', canonical)
    job = native_programs.begin(
        window, 'angelo_scene_program', canonical, approved_obligations=approved.obligations,
    )
    staged = {}
    for _ in range(4096):
        staged = job.poll()
        if staged.get('final') or staged.get('ready_to_commit'):
            break
    if staged.get('ready_to_commit'):
        bpy.ops.ed.undo_push(message='w4 pre-commit baseline')
        commit_fixture_job(job)
        staged = job.result or staged
        # The commit operator's own Undo push, for a commit without settings writes. A settings commit publishes
        # its own step through native Undo (program_undo), so another push here would make it two.
        from angelo_agent.program_preimages import written_settings
        if staged.get('status') == 'committed' and not written_settings(job.program):
            bpy.ops.ed.undo_push(message='w4 committed')
    bpy.context.view_layer.update()
    return staged


def make_stage(name='W4 Stage'):
    scene = bpy.data.scenes.new(name)
    collection = bpy.data.collections.new(name + ' Collection')
    scene.collection.children.link(collection)
    scene[PROGRAM_STAGE[0]] = uuid.uuid4().hex
    sh = scene_settings.scene_handle(scene)
    return StagedActionContext(scene, collection, scene_handles=(sh,)), sh


def cleanup_stage(ctx):
    scene, collection = ctx.scene, ctx.collection
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.scenes.remove(scene)
    if collection.name in bpy.data.collections:
        bpy.data.collections.remove(collection)


def run_op(ctx, kind, parameters, target=None):
    return apply_operation(ctx, validate_operation({'kind': kind, 'target': target, 'parameters': parameters}))


def handle_of(window, name):
    obj = bpy.data.objects.get(name)
    assert obj is not None, f'Object {name!r} not found in bpy.data.objects'
    return {
        'handle': scene_queries.object_handle(obj),
        'revision': scene_queries.object_revision(window, obj),
    }


def signed_volume_and_nonmanifold(obj):
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bm.transform(obj.matrix_world)
        bm.normal_update()
        vol = bm.calc_volume(signed=True)
        non_manifold = sum(1 for e in bm.edges if not e.is_manifold)
        return vol, non_manifold
    finally:
        bm.free()


def make_asymmetric_l_bracket(name='LBracket', flush_x_zero=False):
    """Build a watertight asymmetric L-shaped bracket mesh with outward normals."""
    mesh = bpy.data.meshes.new(name + '_Mesh')
    bm = bmesh.new()
    try:
        x0 = 0.0 if flush_x_zero else 0.5
        # Planar-faced asymmetric L-profile in XY extruded along Z (strictly asymmetric in X and Y).
        profile = [
            (x0, 0.0),
            (x0 + 1.0, 0.0),
            (x0 + 1.0, 0.3),
            (x0 + 0.35, 0.3),
            (x0 + 0.35, 1.2),
            (x0, 1.2),
        ]
        bot = [bm.verts.new((x, y, 0.0)) for x, y in profile]
        top = [bm.verts.new((x, y, 0.5)) for x, y in profile]
        bm.faces.new(list(reversed(bot)))
        bm.faces.new(top)
        n = len(profile)
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((bot[i], bot[j], top[j], top[i]))
        bm.normal_update()   # New faces have no normals yet: recalc_face_normals reads them (suite_fixtures).
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def test_1_material_pbr_preset():
    """Verify all 20 PBR presets, wear/overrides, face_selector, also, shared policy & Undo."""
    ctx, _sh = make_stage('PBR Stage')
    try:
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'box', 'size': 1.0})
        box = ctx.resolve('$box')

        # 1a. Every single one of the 20 presets builds cleanly in Blender 5.3.
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always', DeprecationWarning)
            for preset in action_pbr_spec.PBR_PRESETS:
                res = run_op(ctx, 'material_pbr_preset', {
                    'preset': preset,
                    'slot': 0,
                    'wear': 0.35,
                }, '$box')
                mat = box.material_slots[res['slot']].material
                tree = mat.node_tree
                bsdf = next((n for n in tree.nodes if n.bl_idname == 'ShaderNodeBsdfPrincipled'), None)
                out = next((n for n in tree.nodes if n.bl_idname == 'ShaderNodeOutputMaterial'), None)
                check(f'pbr_{preset}_valid_graph',
                      bsdf is not None and out is not None
                      and len(tree.links) >= 1
                      and all(link.is_valid for link in tree.links)
                      and res['nodes'] == len(tree.nodes)
                      and res['links'] == len(tree.links))
                # Verify material_display_sync updated viewport attributes
                check(f'pbr_{preset}_display_synced',
                      0.0 <= mat.metallic <= 1.0 and 0.0 <= mat.roughness <= 1.0
                      and all(0.0 <= c <= 1.0 for c in mat.diffuse_color))
                # Verify EEVEE Next raytrace refraction on transmissive presets
                if preset in ('GLASS_CLEAR', 'GLASS_FROSTED', 'WATER'):
                    check(f'pbr_{preset}_eevee_refraction',
                          getattr(mat, 'use_raytrace_refraction', False) is True
                          and getattr(mat, 'surface_render_method', None) == 'DITHERED'
                          and bsdf.inputs['Transmission Weight'].default_value > 0.85)
                if preset == 'EMISSIVE_NEON':
                    check('pbr_EMISSIVE_NEON_emission',
                          bsdf.inputs['Emission Strength'].default_value >= 5.0)
        use_nodes_warns = [w for w in caught if 'use_nodes' in str(w.message)]
        check('pbr_no_use_nodes_deprecation', len(use_nodes_warns) == 0)
        summary['pbr_presets_verified'] = len(action_pbr_spec.PBR_PRESETS)

        # 1b. Bare-string face_selector="top", 3-float RGB color, secondary_color, wear & also.
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'base', 'size': 1.0, 'location': [3, 0, 0]})
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'twin', 'size': 1.0, 'location': [5, 0, 0]})
        run_op(ctx, 'material_pbr_preset', {'preset': 'STONE', 'name': 'BaseStone'}, '$base')
        top_res = run_op(ctx, 'material_pbr_preset', {
            'preset': 'GOLD',
            'name': 'TopGold',
            'color': [0.95, 0.72, 0.2],  # 3-float RGB auto-promoted via ergonomics!
            'secondary_color': [0.55, 0.4, 0.12],
            'wear': 0.65,
            'scale': 2.5,
            'bump_strength': 0.25,
            'face_selector': 'top',
            'also': ['$twin'],
        }, '$base')
        base_obj, twin_obj = ctx.resolve('$base'), ctx.resolve('$twin')
        top_faces = [p for p in base_obj.data.polygons if p.material_index == top_res['slot']]
        other_faces = [p for p in base_obj.data.polygons if p.material_index == 0]
        check('pbr_face_selector_top_and_also',
              top_res['assigned_faces'] == 1
              and len(top_faces) == 1 and top_faces[0].normal.z > 0.9
              and len(other_faces) == 5
              and twin_obj.material_slots[0].material == base_obj.material_slots[top_res['slot']].material)
    finally:
        cleanup_stage(ctx)

    # 1c. Live commit_program + shared=REFUSE vs shared=ALL_USERS + Undo rollback!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    win = bpy.context.window
    prog1 = commit_program(win, {
        'mode': 'APPLY',
        'operations': [
            {'kind': 'create_primitive', 'target': None, 'parameters': {
                'primitive': 'CUBE', 'name': 'HeroA', 'alias': 'a', 'location': [0, 0, 0.5],
            }},
            {'kind': 'create_primitive', 'target': None, 'parameters': {
                'primitive': 'CUBE', 'name': 'HeroB', 'alias': 'b', 'location': [2, 0, 0.5],
            }},
            {'kind': 'material_pbr_preset', 'target': '$a', 'parameters': {
                'preset': 'CAR_PAINT', 'name': 'SharedPaint', 'color': [0.85, 0.05, 0.08],
                'wear': 0.1, 'also': ['$b'],
            }},
        ],
    })
    check('pbr_live_commit_shared_creation',
          prog1['status'] == 'committed'
          and bpy.data.objects['HeroA'].material_slots[0].material == bpy.data.objects['HeroB'].material_slots[0].material
          and bpy.data.objects['HeroA'].material_slots[0].material.name == 'SharedPaint')

    ha = handle_of(win, 'HeroA')
    hb = handle_of(win, 'HeroB')

    # Editing SharedPaint on HeroA with default shared=REFUSE MUST refuse cleanly!
    res_refused = commit_program(win, {
        'mode': 'APPLY',
        'write_set': [ha],
        'operations': [
            {'kind': 'material_pbr_preset', 'target': ha['handle'], 'parameters': {
                'preset': 'CHROME', 'name': 'SharedPaint',
            }},
        ],
    })
    check('pbr_live_shared_refuse_guard',
          res_refused.get('status') == 'failed'
          and 'NODE_TREE_SHARED' in res_refused.get('error', '')
          and res_refused.get('scene_changed') is False)

    # Editing SharedPaint with shared=ALL_USERS updates BOTH HeroA and HeroB in place, and Undo restores it!
    prog2 = commit_program(win, {
        'mode': 'APPLY',
        'write_set': [ha, hb],
        'operations': [
            {'kind': 'material_pbr_preset', 'target': ha['handle'], 'parameters': {
                'preset': 'CHROME', 'name': 'SharedPaint', 'shared': 'ALL_USERS', 'roughness': 0.04,
            }},
        ],
    })
    mat_after = bpy.data.objects['HeroA'].material_slots[0].material
    check('pbr_live_shared_all_users_commit',
          prog2['status'] == 'committed'
          and mat_after == bpy.data.objects['HeroB'].material_slots[0].material
          and mat_after.metallic > 0.95 and mat_after.roughness < 0.08)

    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    mat_undone = bpy.data.objects['HeroA'].material_slots[0].material
    check('pbr_live_undo_restores_previous_shader',
          mat_undone is not None and mat_undone.metallic < 0.9)


def test_2_scene_studio_setup():
    """Verify projective framing, cyclorama, softboxes, 360 turntable, AgX, CAMERA_ONLY & Undo."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    win = bpy.context.window
    scene = bpy.context.scene
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.frame_start = 1
    scene.frame_current = 1
    scene.frame_end = 250
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'

    # Create two off-center, non-uniformly scaled subjects (placed ONLY in read_set later!).
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(3.5, -2.0, 1.5))
    sub_a = bpy.context.active_object
    sub_a.name = 'HeroMain'
    sub_a.scale = (2.4, 1.2, 1.8)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.6, location=(5.2, -1.2, 2.6))
    sub_b = bpy.context.active_object
    sub_b.name = 'HeroAccent'
    bpy.context.view_layer.update()

    depsgraph = bpy.context.evaluated_depsgraph_get()
    lo_a, hi_a = world_bounds(sub_a, depsgraph, require_geometry=True)
    lo_b, hi_b = world_bounds(sub_b, depsgraph, require_geometry=True)
    comb_min = [min(lo_a[i], lo_b[i]) for i in range(3)]
    comb_max = [max(hi_a[i], hi_b[i]) for i in range(3)]
    comb_center = Vector([0.5 * (comb_min[i] + comb_max[i]) for i in range(3)])
    comb_span = max(comb_max[i] - comb_min[i] for i in range(3))

    scene_queries.invalidate()
    scn_info = scene_settings.observe(win)
    ra = handle_of(win, 'HeroMain')
    rb = handle_of(win, 'HeroAccent')
    sub_a_mat_before = sub_a.matrix_world.copy()
    actions_before = set(bpy.data.actions.keys())
    mats_before = set(bpy.data.materials.keys())
    lights_before = set(bpy.data.lights.keys())
    cams_before = set(bpy.data.cameras.keys())

    # Subjects are ONLY in read_set; scene handle is in write_set!
    prog = commit_program(win, {
        'mode': 'APPLY',
        'read_set': [ra, rb],
        'write_set': [{'handle': scn_info['handle'], 'revision': scn_info['revision']}],
        'operations': [
            {'kind': 'scene_studio_setup', 'target': scn_info['handle'], 'parameters': {
                'subjects': [ra['handle'], rb['handle']],
                'preset': 'PRODUCT_STUDIO',
                'lens': 50.0,
                'azimuth_deg': 35.0,
                'elevation_deg': 22.0,
                'fill_ratio': 0.72,
                'make_active_camera': True,
                'camera_name': 'HeroStudioCam',
                'camera_alias': 'hcam',
                'backdrop': 'CYCLORAMA',
                'backdrop_color': [0.82, 0.84, 0.86],  # 3-float RGB auto-promoted!
                'include_lights': True,
                'turntable_frames': 72,
                'color_management': 'AGX_PUNCHY',
                'prefix': 'HeroRig',
            }},
        ],
    })
    check('studio_live_commit_ok', prog['status'] == 'committed')
    check('studio_subjects_untouched', (bpy.data.objects['HeroMain'].matrix_world - sub_a_mat_before).to_translation().length < 1e-6)

    cam = bpy.data.objects['HeroStudioCam']
    cyc = bpy.data.objects['HeroRig_Cyclorama']
    pivot = bpy.data.objects['HeroRig_TurntablePivot']
    lights = [bpy.data.objects[f'HeroRig_{role}'] for role in ('KeySoftbox', 'FillSoftbox', 'RimSoftbox')]

    check('studio_active_camera_and_lens',
          scene.camera == cam and abs(cam.data.lens - 50.0) < 1e-5)

    # Exact full-orbit projective framing verification over all 8 combined world AABB corners!
    corners = [
        Vector((x, y, z))
        for x in (comb_min[0], comb_max[0])
        for y in (comb_min[1], comb_max[1])
        for z in (comb_min[2], comb_max[2])
    ]
    orbit_fills = []
    all_inside = True
    for fr in (1, 13, 19, 25, 37, 55):
        scene.frame_set(fr)
        bpy.context.view_layer.update()
        ndcs = [world_to_camera_view(scene, cam, c) for c in corners]
        xs = [p.x for p in ndcs]
        ys = [p.y for p in ndcs]
        zs = [p.z for p in ndcs]
        if not (all(0.01 < x < 0.99 for x in xs) and all(0.01 < y < 0.99 for y in ys)
                and all(z > cam.data.clip_start for z in zs)):
            all_inside = False
        orbit_fills.append(max(max(xs) - min(xs), max(ys) - min(ys)))
    scene.frame_set(1)
    bpy.context.view_layer.update()
    actual_fill = max(orbit_fills)
    summary['studio_projected_fill'] = round(actual_fill, 4)
    check('studio_all_8_corners_inside_frustum', all_inside)
    check('studio_fill_ratio_accurate', abs(actual_fill - 0.72) < 0.025)

    # Cyclorama seated just below subjects_min_z (z-fighting offset) and sized >= 6x subject span!
    depsgraph = bpy.context.evaluated_depsgraph_get()
    cyc_lo, cyc_hi = world_bounds(cyc, depsgraph, require_geometry=True)
    cyc_xy_span = max(cyc_hi[0] - cyc_lo[0], cyc_hi[1] - cyc_lo[1])
    check('studio_cyclorama_seated_and_sized',
          (comb_min[2] - max(5e-4, 2e-4 * comb_span)) <= cyc_lo[2] < comb_min[2]
          and cyc_xy_span >= 5.5 * comb_span
          and len(cyc.data.materials) == 1)

    # Softbox AREA lights aimed at subject center with positive energy and parented to turntable pivot.
    for lobj in lights:
        to_center = (comb_center - lobj.matrix_world.translation).normalized()
        aim_dir = (lobj.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
        check(f'studio_light_{lobj.name}_aimed',
              lobj.data.type == 'AREA' and lobj.data.energy > 0.0 and aim_dir.dot(to_center) > 0.99)

    # Seamless 360-degree linear turntable keyframes (render 1..72, terminal 2pi key at 73) + full rig orbit!
    check('studio_turntable_parent_and_frame_end',
          cam.parent == pivot
          and cyc.parent == pivot
          and all(lobj.parent == pivot for lobj in lights)
          and (pivot.location - comb_center).length < 1e-4
          and scene.frame_end == 72)
    action = pivot.animation_data.action
    from angelo_agent.action_object import _fcurves
    rot_z_fc = next(fc for fc in _fcurves(action) if fc.data_path == 'rotation_euler' and fc.array_index == 2)
    kps = rot_z_fc.keyframe_points
    check('studio_turntable_linear_360_keys',
          len(kps) == 2
          and abs(kps[0].co[0] - 1.0) < 1e-4 and abs(kps[0].co[1] - 0.0) < 1e-4
          and abs(kps[1].co[0] - 73.0) < 1e-4 and abs(kps[1].co[1] - 2.0 * math.pi) < 1e-4
          and all(kp.interpolation == 'LINEAR' for kp in kps))
    cam_pos_start = cam.matrix_world.translation.copy()
    scene.frame_set(37)  # Midpoint: 180-deg orbit around comb_center in XY!
    bpy.context.view_layer.update()
    cam_pos_mid = cam.matrix_world.translation.copy()
    offset_start = Vector((cam_pos_start.x - comb_center.x, cam_pos_start.y - comb_center.y, 0.0))
    offset_mid = Vector((cam_pos_mid.x - comb_center.x, cam_pos_mid.y - comb_center.y, 0.0))
    # Verify unobstructed line-of-sight at 180 deg (cyclorama wall rotated behind subject, NEVER blocks camera!)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    ray_dir = (comb_center - cam_pos_mid).normalized()
    hit_ok, _loc, _nrm, _idx, hit_obj, _mat = scene.ray_cast(depsgraph, cam_pos_mid, ray_dir)
    lights_aimed_180 = all(
        ((lobj.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
         .dot((comb_center - lobj.matrix_world.translation).normalized()) > 0.99)
        for lobj in lights
    )
    check('studio_turntable_midpoint_180_orbit',
          (offset_start + offset_mid).length < 1e-3
          and abs(cam_pos_start.z - cam_pos_mid.z) < 1e-4
          and hit_ok and hit_obj != cyc
          and lights_aimed_180)

    # AgX color management committed.
    check('studio_agx_punchy_applied',
          scene.view_settings.view_transform == 'AgX'
          and scene.view_settings.look == 'AgX - Punchy')

    # Undo rollback restores camera, frame_end, color management, and inventories ALL datablocks cleanly!
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    scene = bpy.context.scene
    win = bpy.context.window
    check('studio_undo_rollback_complete',
          scene.camera is None
          and scene.frame_end == 250
          and scene.view_settings.view_transform == 'Standard'
          and scene.view_settings.look == 'None'
          and 'HeroStudioCam' not in bpy.data.objects
          and 'HeroRig_Cyclorama' not in bpy.data.objects
          and 'HeroRig_TurntablePivot' not in bpy.data.objects
          and set(bpy.data.actions.keys()) == actions_before
          and set(bpy.data.materials.keys()) == mats_before
          and set(bpy.data.lights.keys()) == lights_before
          and set(bpy.data.cameras.keys()) == cams_before)

    # CAMERA_ONLY standalone mode creates ONLY the camera (no lights, no backdrop, no pivot),
    # and camera_alias is usable by follow-up operations in the same program.
    scene_queries.invalidate()
    scn_info = scene_settings.observe(win)
    ra = handle_of(win, 'HeroMain')
    count_before = len(bpy.data.objects)
    prog_cam = commit_program(win, {
        'mode': 'APPLY',
        'read_set': [ra],
        'write_set': [{'handle': scn_info['handle'], 'revision': scn_info['revision']}],
        'operations': [
            {'kind': 'scene_studio_setup', 'target': scn_info['handle'], 'parameters': {
                'subjects': [ra['handle']],
                'preset': 'CAMERA_ONLY',
                'camera_name': 'OnlyCam',
                'camera_alias': 'ocam',
                'fill_ratio': 0.65,
                'lens': 85.0,
            }},
            {'kind': 'property_set', 'target': '$ocam', 'parameters': {
                'values': {'data.dof.use_dof': True},
            }},
        ],
    })
    check('studio_camera_only_standalone_and_alias',
          prog_cam['status'] == 'committed'
          and len(bpy.data.objects) == count_before + 1
          and 'OnlyCam' in bpy.data.objects
          and scene.camera == bpy.data.objects['OnlyCam']
          and bpy.data.objects['OnlyCam'].data.dof.use_dof is True)

    # DRAMATIC_RIM + FLOOR_ONLY builds a flat floor seated at min_z and 3 rim-heavy softboxes.
    scene_queries.invalidate()
    scn_info = scene_settings.observe(win)
    ra = handle_of(win, 'HeroMain')
    prog_rim = commit_program(win, {
        'mode': 'APPLY',
        'read_set': [ra],
        'write_set': [{'handle': scn_info['handle'], 'revision': scn_info['revision']}],
        'operations': [
            {'kind': 'scene_studio_setup', 'target': scn_info['handle'], 'parameters': {
                'subjects': [ra['handle']],
                'preset': 'DRAMATIC_RIM',
                'camera_name': 'RimCam',
                'backdrop': 'FLOOR_ONLY',
                'prefix': 'Rim',
            }},
        ],
    })
    rim_floor = bpy.data.objects.get('Rim_Floor')
    check('studio_dramatic_rim_floor_only',
          prog_rim['status'] == 'committed'
          and rim_floor is not None
          and len(rim_floor.data.polygons) == 1
          and (lo_a[2] - 5e-4) <= rim_floor.location.z < lo_a[2]
          and bpy.data.objects['Rim_RimSoftbox'].data.energy > bpy.data.objects['Rim_FillSoftbox'].data.energy)


def test_3_object_place_on_surface():
    """Verify BVH surface drop, sunk lift, slope normal alignment, horizontal wall mount, miss refusal & Undo."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    win = bpy.context.window

    # Build 30-degree sloped ramp along +X (plane z = x * tan(30 deg), spanning x in [-4, 4], y in [-4, 4]).
    slope_deg = 30.0
    slope_rad = math.radians(slope_deg)
    ramp_mesh = bpy.data.meshes.new('RampMesh')
    bm = bmesh.new()
    try:
        for ix in range(9):
            x = -4.0 + ix
            z = x * math.tan(slope_rad)
            for iy in range(9):
                y = -4.0 + iy
                bm.verts.new((x, y, z))
        bm.verts.ensure_lookup_table()
        for ix in range(8):
            for iy in range(8):
                a = ix * 9 + iy
                bm.faces.new((bm.verts[a], bm.verts[a + 9], bm.verts[a + 10], bm.verts[a + 1]))
        bm.normal_update()   # New faces have no normals yet: recalc_face_normals reads them (suite_fixtures).
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(ramp_mesh)
        ramp_mesh.update()
    finally:
        bm.free()
    ramp = bpy.data.objects.new('TerrainRamp', ramp_mesh)
    bpy.context.scene.collection.objects.link(ramp)

    # Curved dome terrain z = 0.8 * cos(0.35 * r) for curved-surface drop verification.
    hill_mesh = bpy.data.meshes.new('CurvedHillMesh')
    bm = bmesh.new()
    try:
        for ix in range(17):
            x = -4.0 + 0.5 * ix
            for iy in range(17):
                y = -4.0 + 0.5 * iy
                z = 0.8 * math.cos(0.35 * math.hypot(x, y))
                bm.verts.new((x, y, z))
        bm.verts.ensure_lookup_table()
        for ix in range(16):
            for iy in range(16):
                a = ix * 17 + iy
                bm.faces.new((bm.verts[a], bm.verts[a + 17], bm.verts[a + 18], bm.verts[a + 1]))
        bm.normal_update()   # New faces have no normals yet: recalc_face_normals reads them (suite_fixtures).
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(hill_mesh)
        hill_mesh.update()
    finally:
        bm.free()
    hill = bpy.data.objects.new('CurvedHill', hill_mesh)
    bpy.context.scene.collection.objects.link(hill)

    # Vertical wall at x = 5.0 facing -X (normal (-1, 0, 0)), spanning y in [-3, 3], z in [0, 4].
    bpy.ops.mesh.primitive_plane_add(size=6.0, location=(5.0, 0.0, 2.0), rotation=(0.0, math.radians(-90.0), 0.0))
    wall = bpy.context.active_object
    wall.name = 'EastWall'

    # Targets: floating cube, MAX_FOOTPRINT cube, curved-hill cube, deeply sunk cube, rock, half-blend rock, sconce, miss!
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(1.0, 0.0, 5.0))
    float_cube = bpy.context.active_object
    float_cube.name = 'FloatCube'

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(1.0, -2.0, 5.0))
    max_fp_cube = bpy.context.active_object
    max_fp_cube.name = 'MaxFpCube'

    bpy.ops.mesh.primitive_cube_add(size=0.8, location=(1.0, 1.0, 5.0))
    hill_cube = bpy.context.active_object
    hill_cube.name = 'HillCube'

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-1.0, 0.0, -3.0))
    sunk_cube = bpy.context.active_object
    sunk_cube.name = 'SunkCube'

    bpy.ops.mesh.primitive_ico_sphere_add(radius=0.5, subdivisions=2, location=(0.5, 1.5, 4.0))
    rock = bpy.context.active_object
    rock.name = 'SlopeRock'

    bpy.ops.mesh.primitive_ico_sphere_add(radius=0.5, subdivisions=2, location=(-0.5, 1.5, 4.0))
    half_rock = bpy.context.active_object
    half_rock.name = 'HalfBlendRock'

    bpy.ops.mesh.primitive_cube_add(size=0.4, location=(2.0, 0.0, 2.0))
    sconce = bpy.context.active_object
    sconce.name = 'WallSconce'

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(20.0, 20.0, 3.0))
    miss_cube = bpy.context.active_object
    miss_cube.name = 'MissCube'
    bpy.context.view_layer.update()

    r_ramp = handle_of(win, 'TerrainRamp')
    r_hill = handle_of(win, 'CurvedHill')
    r_wall = handle_of(win, 'EastWall')
    w_float = handle_of(win, 'FloatCube')
    w_maxfp = handle_of(win, 'MaxFpCube')
    w_hill = handle_of(win, 'HillCube')
    w_sunk = handle_of(win, 'SunkCube')
    w_rock = handle_of(win, 'SlopeRock')
    w_hrock = handle_of(win, 'HalfBlendRock')
    w_sconce = handle_of(win, 'WallSconce')
    w_miss = handle_of(win, 'MissCube')

    float_loc_before = float_cube.location.copy()

    # Commit all 7 valid placements in ONE program with ramp, hill & wall ONLY in read_set!
    prog = commit_program(win, {
        'mode': 'APPLY',
        'read_set': [r_ramp, r_hill, r_wall],
        'write_set': [w_float, w_maxfp, w_hill, w_sunk, w_rock, w_hrock, w_sconce],
        'operations': [
            # 3a. Drop floating cube onto 30-deg ramp with MIN_FOOTPRINT (base never floats!)
            {'kind': 'object_place_on_surface', 'target': w_float['handle'], 'parameters': {
                'surface': r_ramp['handle'], 'contact_mode': 'MIN_FOOTPRINT',
            }},
            # 3b. Drop floating cube onto 30-deg ramp with MAX_FOOTPRINT (zero penetration + positive air gap!)
            {'kind': 'object_place_on_surface', 'target': w_maxfp['handle'], 'parameters': {
                'surface': r_ramp['handle'], 'contact_mode': 'MAX_FOOTPRINT',
            }},
            # 3c. Drop floating cube onto curved dome terrain with MIN_FOOTPRINT (0 gap)
            {'kind': 'object_place_on_surface', 'target': w_hill['handle'], 'parameters': {
                'surface': r_hill['handle'], 'contact_mode': 'MIN_FOOTPRINT',
            }},
            # 3d. Lift deeply sunk cube back onto ramp via ray_start_offset
            {'kind': 'object_place_on_surface', 'target': w_sunk['handle'], 'parameters': {
                'surface': r_ramp['handle'], 'contact_mode': 'CENTER', 'ray_start_offset': 5.0,
            }},
            # 3e. Align rock normal to 30-deg ramp (flush seated + aligned local +Z)
            {'kind': 'object_place_on_surface', 'target': w_rock['handle'], 'parameters': {
                'surface': r_ramp['handle'], 'contact_mode': 'MIN_FOOTPRINT',
                'align_normal': True, 'normal_blend': 1.0, 'up_axis': 'Z',
            }},
            # 3f. Half-blend normal alignment (15 deg tilt on 30 deg slope!)
            {'kind': 'object_place_on_surface', 'target': w_hrock['handle'], 'parameters': {
                'surface': r_ramp['handle'], 'contact_mode': 'MIN_FOOTPRINT',
                'align_normal': True, 'normal_blend': 0.5, 'up_axis': 'Z',
            }},
            # 3g. Mount wall sconce horizontally onto EastWall at x=5.0 with offset=0.05!
            {'kind': 'object_place_on_surface', 'target': w_sconce['handle'], 'parameters': {
                'surface': r_wall['handle'], 'direction': [1.0, 0.0, 0.0],
                'contact_mode': 'MIN_FOOTPRINT', 'offset': 0.05,
            }},
        ],
    })
    check('place_live_commit_ok', prog['status'] == 'committed')
    results = prog['operation_results']

    # 3a check: FloatCube (size 1, x=1 -> x in [0.5, 1.5]): lowest ramp z under footprint is at x=0.5 -> 0.5*tan(30).
    expected_float_z = 0.5 * math.tan(slope_rad) + 0.5
    check('place_float_cube_min_footprint_zero_gap',
          abs(float_cube.location.z - expected_float_z) < 1e-3
          and results[0]['footprint_gap'] < 1e-4)

    # 3b check: MaxFpCube rests at highest ramp point x=1.5 (zero penetration), reporting exact air gap tan(30)!
    expected_maxfp_z = 1.5 * math.tan(slope_rad) + 0.5
    check('place_max_footprint_zero_penetration_and_gap_reported',
          abs(max_fp_cube.location.z - expected_maxfp_z) < 1e-3
          and abs(results[1]['footprint_gap'] - math.tan(slope_rad)) < 1e-3)

    # 3c check: HillCube seated on curved hill with 0 gap and bottom at lowest sampled hill corner!
    check('place_curved_hill_zero_gap',
          results[2]['footprint_gap'] < 1e-4 and 0.4 < hill_cube.location.z < 1.2)

    # 3d check: SunkCube lifted from z=-3.0 to ramp center height at x=-1.0 (-1.0*tan(30)) + 0.5!
    expected_sunk_z = (-1.0) * math.tan(slope_rad) + 0.5
    check('place_sunk_cube_lifted_onto_terrain',
          abs(sunk_cube.location.z - expected_sunk_z) < 1e-3
          and results[3]['moved_distance'] > 2.5)

    # 3e check: SlopeRock local +Z matches ramp normal (-sin(30), 0, cos(30)) AND flush (footprint_gap ~ 0)!
    expected_normal = Vector((-math.sin(slope_rad), 0.0, math.cos(slope_rad))).normalized()
    rock_up = (rock.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    angle_err = rock_up.angle(expected_normal)
    check('place_rock_aligned_to_slope_normal',
          angle_err < 1e-3 and results[4]['footprint_gap'] < 1e-4)

    # 3f check: HalfBlendRock tilted halfway (15 deg from +Z)!
    hrock_up = (half_rock.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    check('place_rock_half_normal_blend',
          abs(hrock_up.angle(Vector((0.0, 0.0, 1.0))) - 0.5 * slope_rad) < 1e-3)

    # 3g check: WallSconce (size 0.4, half=0.2) flush on x=5.0 wall with offset=0.05 -> max_x = 4.95 -> center_x = 4.75!
    check('place_wall_sconce_horizontal_with_offset',
          abs(sconce.location.x - 4.75) < 1e-3
          and abs(sconce.location.y - 0.0) < 1e-4
          and abs(sconce.location.z - 2.0) < 1e-4)

    # 3e. Miss case refuses cleanly (NO_SURFACE_HIT) without mutating MissCube!
    miss_loc_before = miss_cube.location.copy()
    res_miss = commit_program(win, {
        'mode': 'APPLY',
        'read_set': [r_ramp],
        'write_set': [w_miss],
        'operations': [
            {'kind': 'object_place_on_surface', 'target': w_miss['handle'], 'parameters': {
                'surface': r_ramp['handle'],
            }},
        ],
    })
    check('place_miss_refuses_cleanly_without_mutation',
          res_miss.get('status') == 'failed'
          and 'NO_SURFACE_HIT' in res_miss.get('error', '')
          and res_miss.get('scene_changed') is False
          and (miss_cube.location - miss_loc_before).length < 1e-6)

    # 3f. Undo restores FloatCube back to its original pre-drop location!
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    check('place_undo_restores_location',
          (bpy.data.objects['FloatCube'].location - float_loc_before).length < 1e-5)


def test_4_object_arrange():
    """Verify MIRROR_GEOMETRY (+pivot +merge weld), RING (OUTWARD/TANGENT), ARC (INWARD), STACK & Undo."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    win = bpy.context.window

    bracket = make_asymmetric_l_bracket('LBracket', flush_x_zero=False)
    half_bracket = make_asymmetric_l_bracket('HalfBracket', flush_x_zero=True)
    vol_src, nm_src = signed_volume_and_nonmanifold(bracket)
    vol_half, nm_half = signed_volume_and_nonmanifold(half_bracket)
    check('arrange_source_brackets_valid', vol_src > 0.1 and nm_src == 0 and vol_half > 0.1 and nm_half == 0)

    # Pivot empty at x = 2.0 for pivot_object read-only mirror test.
    bpy.ops.object.empty_add(type='PLAIN_AXES', location=(2.0, 0.0, 0.0))
    pivot_empty = bpy.context.active_object
    pivot_empty.name = 'MirrorPivot'

    # Pointer arrow mesh for RING/ARC orientation tests (tip along local +X).
    bpy.ops.mesh.primitive_cube_add(size=0.4, location=(0.0, 0.0, 0.0))
    ring_src = bpy.context.active_object
    ring_src.name = 'RingPost'

    bpy.ops.mesh.primitive_cube_add(size=0.4, location=(0.0, 0.0, 0.0))
    tan_src = bpy.context.active_object
    tan_src.name = 'TanPost'

    bpy.ops.mesh.primitive_cube_add(size=0.4, location=(0.0, 0.0, 0.0))
    arc_src = bpy.context.active_object
    arc_src.name = 'ArcPost'

    # Non-uniformly scaled & rotated box for STACK world-bounds gap test!
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    stack_src = bpy.context.active_object
    stack_src.name = 'StackCrate'
    stack_src.scale = (1.4, 0.9, 0.7)
    stack_src.rotation_euler = Euler((math.radians(25.0), math.radians(15.0), 0.0), 'XYZ')
    bpy.context.view_layer.update()

    r_bracket = handle_of(win, 'LBracket')
    r_pivot = handle_of(win, 'MirrorPivot')
    w_half = handle_of(win, 'HalfBracket')
    w_ring = handle_of(win, 'RingPost')
    w_tan = handle_of(win, 'TanPost')
    w_arc = handle_of(win, 'ArcPost')
    r_stack = handle_of(win, 'StackCrate')

    # 4a. Mirror copy across X=0 (bracket read-only!), pivot_object mirror across X=2, and merge_into_target=True!
    prog_m = commit_program(win, {
        'mode': 'APPLY',
        'read_set': [r_bracket, r_pivot],
        'write_set': [w_half],
        'operations': [
            {'kind': 'object_arrange', 'target': None, 'parameters': {
                'sources': [r_bracket['handle']], 'mode': 'MIRROR_GEOMETRY',
                'axis': 'X', 'plane_coord': 0.0,
            }},
            {'kind': 'object_arrange', 'target': None, 'parameters': {
                'sources': [r_bracket['handle']], 'mode': 'MIRROR_GEOMETRY',
                'axis': 'X', 'pivot_object': r_pivot['handle'],
            }},
            {'kind': 'object_arrange', 'target': None, 'parameters': {
                'sources': [w_half['handle']], 'mode': 'MIRROR_GEOMETRY',
                'axis': 'X', 'plane_coord': 0.0, 'merge_into_target': True,
            }},
        ],
    })
    check('arrange_mirror_commit_ok', prog_m['status'] == 'committed')

    mir_name_0 = prog_m['operation_results'][0]['parts'][0]['first']
    mir_name_p = prog_m['operation_results'][1]['parts'][0]['first']
    mir_0 = bpy.data.objects[mir_name_0]
    mir_p = bpy.data.objects[mir_name_p]

    # Verify positive [1,1,1] scale, outward normals (positive signed volume), exact reflected world verts!
    vol_m0, nm_m0 = signed_volume_and_nonmanifold(mir_0)
    src_xs = sorted(round((bracket.matrix_world @ v.co).x, 4) for v in bracket.data.vertices)
    m0_xs = sorted(round((mir_0.matrix_world @ v.co).x, 4) for v in mir_0.data.vertices)
    mp_xs = sorted(round((mir_p.matrix_world @ v.co).x, 4) for v in mir_p.data.vertices)
    check('arrange_mirror_positive_scale_and_outward_normals',
          all(abs(s - 1.0) < 1e-5 for s in mir_0.scale)
          and abs(vol_m0 - vol_src) < 1e-4 and vol_m0 > 0.0 and nm_m0 == 0
          and m0_xs == sorted(-x for x in src_xs))
    check('arrange_mirror_pivot_object_plane',
          mp_xs == sorted(round(4.0 - x, 4) for x in src_xs))

    # Verify merge_into_target welded centerline cleanly (2x positive volume, 0 non-manifold edges, positive scale)!
    vol_merged, nm_merged = signed_volume_and_nonmanifold(half_bracket)
    check('arrange_mirror_merge_welds_centerline_manifold',
          all(abs(s - 1.0) < 1e-5 for s in half_bracket.scale)
          and abs(vol_merged - 2.0 * vol_half) < 1e-4
          and nm_merged == 0)

    # 4b. RING (OUTWARD & TANGENT), ARC (INWARD), and STACK (exact world-bounds gap)!
    prog_r = commit_program(win, {
        'mode': 'APPLY',
        'read_set': [r_stack],
        'write_set': [w_ring, w_tan, w_arc],
        'operations': [
            {'kind': 'object_arrange', 'target': None, 'parameters': {
                'sources': [w_ring['handle']], 'mode': 'RING', 'count': 6,
                'axis': 'Z', 'center': [0.0, 0.0, 0.0], 'radius': 2.5, 'orient': 'OUTWARD',
            }},
            {'kind': 'object_arrange', 'target': None, 'parameters': {
                'sources': [w_tan['handle']], 'mode': 'RING', 'count': 4,
                'axis': 'Z', 'center': [0.0, 0.0, 0.0], 'radius': 2.0, 'orient': 'TANGENT',
            }},
            {'kind': 'object_arrange', 'target': None, 'parameters': {
                'sources': [w_arc['handle']], 'mode': 'ARC', 'count': 4,
                'axis': 'Z', 'center': [0.0, 0.0, 0.0], 'radius': 3.0,
                'start_angle_deg': 0.0, 'sweep_angle_deg': 180.0, 'orient': 'INWARD',
            }},
            {'kind': 'object_arrange', 'target': None, 'parameters': {
                'sources': [r_stack['handle']], 'mode': 'STACK', 'count': 4,
                'axis': 'Z', 'gap': 0.15, 'align': 'MIN',
            }},
        ],
    })
    check('arrange_ring_arc_stack_commit_ok', prog_r['status'] == 'committed')

    # Verify RING OUTWARD: 6 instances spaced at 60 deg, radius 2.5, local +X pointing radially outward, linked data!
    ring_objs = [ring_src] + [bpy.data.objects[f'RingPost.{i:03d}'] for i in range(1, 6)]
    for idx, obj in enumerate(ring_objs):
        th = math.radians(60.0 * idx)
        exp_pos = Vector((2.5 * math.cos(th), 2.5 * math.sin(th), 0.0))
        exp_x = Vector((math.cos(th), math.sin(th), 0.0))
        local_x = (obj.matrix_world.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized()
        check(f'arrange_ring_outward_{idx}',
              (obj.location - exp_pos).length < 1e-4
              and local_x.dot(exp_x) > 0.999
              and obj.data == ring_src.data)

    # Verify RING TANGENT: 4 instances spaced at 90 deg, local +X pointing CCW tangent (-sin, cos, 0)!
    tan_objs = [tan_src] + [bpy.data.objects[f'TanPost.{i:03d}'] for i in range(1, 4)]
    for idx, obj in enumerate(tan_objs):
        th = math.radians(90.0 * idx)
        exp_tan = Vector((-math.sin(th), math.cos(th), 0.0))
        local_x = (obj.matrix_world.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized()
        check(f'arrange_ring_tangent_{idx}', local_x.dot(exp_tan) > 0.999)

    # Verify ARC INWARD: 4 instances at 0, 60, 120, 180 deg facing toward center!
    arc_objs = [arc_src] + [bpy.data.objects[f'ArcPost.{i:03d}'] for i in range(1, 4)]
    for idx, obj in enumerate(arc_objs):
        th = math.radians(60.0 * idx)
        exp_pos = Vector((3.0 * math.cos(th), 3.0 * math.sin(th), 0.0))
        exp_in = Vector((-math.cos(th), -math.sin(th), 0.0))
        local_x = (obj.matrix_world.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized()
        check(f'arrange_arc_inward_{idx}',
              (obj.location - exp_pos).length < 1e-4 and local_x.dot(exp_in) > 0.999)

    # Verify STACK exact world-bounds gap == 0.15 across all 4 rotated/scaled copies!
    depsgraph = bpy.context.evaluated_depsgraph_get()
    stack_objs = [stack_src] + [bpy.data.objects[f'StackCrate.{i:03d}'] for i in range(1, 4)]
    stack_bounds = [world_bounds(obj, depsgraph, require_geometry=True) for obj in stack_objs]
    for i in range(3):
        actual_gap = stack_bounds[i + 1][0][2] - stack_bounds[i][1][2]
        check(f'arrange_stack_exact_gap_{i}', abs(actual_gap - 0.15) < 1e-4)

    # Verify Undo removes RING/ARC/STACK copies cleanly!
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    check('arrange_undo_removes_copies',
          'RingPost.001' not in bpy.data.objects and 'StackCrate.001' not in bpy.data.objects)


def test_5_audit_c04_regression_tests():
    """Live Blender regression & held-out tests for AUD-OPS-03 studio & non-wear PBR fixes."""
    # --- 5A. AUD-OPS-03: Studio negative elevation, render border, miniature scale ---
    bpy.ops.wm.read_factory_settings(use_empty=True)
    win = bpy.context.window
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.5))
    unit = bpy.context.active_object
    unit.name = 'UnitSubj'
    bpy.ops.mesh.primitive_cube_add(size=0.0005, location=(2.0, 0.0, 0.00025))
    mini = bpy.context.active_object
    mini.name = 'MiniSubj'
    bpy.context.view_layer.update()

    def _scene_binding(window):
        info = scene_settings.observe(window)
        return {'handle': info['handle'], 'revision': info['revision']}

    scene_queries.invalidate()
    sc = _scene_binding(win)
    r_unit = handle_of(win, 'UnitSubj')
    r_mini = handle_of(win, 'MiniSubj')

    # Negative elevation placing camera under backdrop floor refused!
    res_neg_el = commit_program(win, {
        'mode': 'APPLY', 'read_set': [r_unit], 'write_set': [sc],
        'operations': [{'kind': 'scene_studio_setup', 'target': sc['handle'], 'parameters': {
            'subjects': [r_unit['handle']], 'elevation_deg': -15.0, 'backdrop': 'CYCLORAMA',
        }}],
    })
    check('c04_ops03_negative_elevation_below_floor_refused',
          res_neg_el.get('status') == 'failed' and 'below the opaque backdrop floor' in res_neg_el.get('error', ''))

    # Active render border refused!
    bpy.context.scene.render.use_border = True
    bpy.context.scene.render.border_min_x = 0.2
    bpy.context.scene.render.border_max_x = 0.8
    bpy.context.view_layer.update()
    sc_b = _scene_binding(win)
    res_border = commit_program(win, {
        'mode': 'APPLY', 'read_set': [r_unit], 'write_set': [sc_b],
        'operations': [{'kind': 'scene_studio_setup', 'target': sc_b['handle'], 'parameters': {
            'subjects': [r_unit['handle']], 'preset': 'CAMERA_ONLY',
        }}],
    })
    check('c04_ops03_render_border_refused',
          res_border.get('status') == 'failed' and 'use_border' in res_border.get('error', ''))
    bpy.context.scene.render.use_border = False
    bpy.context.view_layer.update()

    # Miniature 0.0005 cube at elevation 0 with cyclorama succeeds with accurate 0.72 fill!
    sc_m = _scene_binding(win)
    res_mini = commit_program(win, {
        'mode': 'APPLY', 'read_set': [r_mini], 'write_set': [sc_m],
        'operations': [{'kind': 'scene_studio_setup', 'target': sc_m['handle'], 'parameters': {
            'subjects': [r_mini['handle']], 'elevation_deg': 0.0, 'fill_ratio': 0.72,
            'backdrop': 'CYCLORAMA', 'prefix': 'MiniRig', 'camera_name': 'MiniCam',
        }}],
    })
    check('c04_ops03_miniature_subject_elevation_zero_ok',
          res_mini['status'] == 'committed'
          and abs(res_mini['operation_results'][0]['projected_fill'] - 0.72) < 0.02)

    # --- 5B. Non-wear PBR: Glass -> Steel resets use_raytrace_refraction and explicit bump_strength=0 ---
    bpy.ops.wm.read_factory_settings(use_empty=True)
    win = bpy.context.window
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-4.0, 0.0, 0.0))
    pbr_obj = bpy.context.active_object
    pbr_obj.name = 'PbrAuditCube'
    bpy.context.view_layer.update()

    w_pbr = handle_of(win, 'PbrAuditCube')
    res_s = commit_program(win, {
        'mode': 'APPLY',
        'read_set': [],
        'write_set': [w_pbr],
        'operations': [
            # PBR: Glass -> Steel resets use_raytrace_refraction, and bump_strength=0 suppresses bump even with wear!
            {'kind': 'material_pbr_preset', 'target': w_pbr['handle'], 'parameters': {
                'preset': 'GLASS_CLEAR', 'name': 'SwapMat', 'wear': 0.00001,
            }},
            {'kind': 'material_pbr_preset', 'target': w_pbr['handle'], 'parameters': {
                'preset': 'STEEL_BRUSHED', 'name': 'SwapMat', 'wear': 0.5, 'bump_strength': 0.0,
            }},
        ],
    })
    check('c04_pbr_swap_commit_ok', res_s['status'] == 'committed')

    # Glass -> Steel resets use_raytrace_refraction=False AND bump_strength=0 suppresses Normal link!
    swap_mat = bpy.data.materials['SwapMat']
    bsdf = next(n for n in swap_mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    check('c04_pbr_refraction_reset_and_explicit_zero_bump',
          (not getattr(swap_mat, 'use_raytrace_refraction', False))
          and (not bsdf.inputs['Normal'].is_linked))


def test_6_q0_0010_regression_tests():
    """Live Blender 5.3 studio regression tests: border clear, frame_step=2 turntable, Japanese CAMERA_ONLY."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    win = bpy.context.window
    scene = bpy.context.scene
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.5))
    subj = bpy.context.active_object
    subj.name = 'StudioSubj'
    scene.render.use_border = True
    scene.render.border_min_x = 0.2
    scene.render.border_max_x = 0.8
    scene.render.border_min_y = 0.2
    scene.render.border_max_y = 0.8
    scene.frame_start = 1
    scene.frame_end = 100
    scene.frame_step = 2
    bpy.context.view_layer.update()

    def _sc_bind():
        scene_queries.invalidate()
        info = scene_settings.observe(win)
        return {'handle': info['handle'], 'revision': info['revision']}

    sc0 = _sc_bind()
    r_sub = handle_of(win, 'StudioSubj')
    # Clear border to [0, 1] -> setup 25-frame turntable -> Japanese CAMERA_ONLY in ONE program!
    res_st = commit_program(win, {
        'mode': 'APPLY',
        'read_set': [r_sub],
        'write_set': [sc0],
        'operations': [
            {'kind': 'property_set', 'target': sc0['handle'], 'parameters': {
                'values': {
                    'render.border_min_x': 0.0, 'render.border_max_x': 1.0,
                    'render.border_min_y': 0.0, 'render.border_max_y': 1.0,
                },
            }},
            {'kind': 'scene_studio_setup', 'target': sc0['handle'], 'parameters': {
                'subjects': [r_sub['handle']], 'preset': 'CAMERA_ONLY',
                'camera_name': 'StepTTCam', 'prefix': 'StepTT', 'turntable_frames': 25,
            }},
            {'kind': 'scene_studio_setup', 'target': sc0['handle'], 'parameters': {
                'subjects': [r_sub['handle']], 'preset': 'CAMERA_ONLY',
                'camera_name': 'JpCam', 'prefix': 'あ' * 17, 'make_active_camera': False,
            }},
        ],
    })
    check('q0_must4_must5_must6_studio_commit_ok', res_st['status'] == 'committed')
    rendered_frames = list(range(scene.frame_start, scene.frame_end + 1, scene.frame_step))
    pivot = bpy.data.objects['StepTT_TurntablePivot']
    angles = []
    for fr in rendered_frames:
        scene.frame_set(fr)
        bpy.context.view_layer.update()
        angles.append(float(pivot.rotation_euler.z))
    expected_step = 2.0 * math.pi / 25.0
    deltas = [angles[k + 1] - angles[k] for k in range(len(angles) - 1)]
    wrap_delta = 2.0 * math.pi - angles[-1] + angles[0]
    check('q0_must4_border_cleared_in_same_program',
          abs(scene.render.border_min_x) < 1e-5 and abs(scene.render.border_max_x - 1.0) < 1e-5)
    check('q0_must5_turntable_frame_step_and_uniform_seam',
          scene.frame_step == 1 and len(rendered_frames) == 25
          and all(abs(d - expected_step) < 1e-4 for d in deltas)
          and abs(wrap_delta - expected_step) < 1e-4)
    check('q0_must6_japanese_51byte_prefix_camera_only_created', 'JpCam' in bpy.data.objects)

    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    scene = bpy.context.scene
    check('q0_must5_undo_restores_frame_step_2', scene.frame_step == 2 and scene.frame_end == 100)


def _rel_init_floor():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    win = bpy.context.window
    bpy.ops.mesh.primitive_plane_add(size=20.0, location=(0.0, 0.0, 0.0))
    bpy.context.active_object.name = 'RelFloor'
    return win


def _rel_drop(win, target_name, extra_reads, contact_mode='MIN_FOOTPRINT'):
    scene_queries.invalidate()
    r_flr_i = handle_of(win, 'RelFloor')
    reads_i = [r_flr_i] + [handle_of(win, n) for n in extra_reads]
    w_i = handle_of(win, target_name)
    return commit_program(win, {
        'mode': 'APPLY', 'read_set': reads_i, 'write_set': [w_i],
        'operations': [{'kind': 'object_place_on_surface', 'target': w_i['handle'], 'parameters': {
            'surface': r_flr_i['handle'], 'contact_mode': contact_mode, 'align_normal': False,
        }}],
    })


def _rel_unmuted_world(obj, lim):
    lim.mute = True
    bpy.context.view_layer.update()
    pos = obj.matrix_world.translation.copy()
    lim.mute = False
    bpy.context.view_layer.update()
    return pos


def _rel_min_world_z(obj):
    return min((obj.matrix_world @ v.co).z for v in obj.data.vertices)


def test_7a_rel_placement_unparented_x_cap():
    """Direct unparented move preserves stored X=4 when world X is capped at 3."""
    win = _rel_init_floor()
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(4.0, 0.0, 3.0))
    c_x4 = bpy.context.active_object
    c_x4.name = 'RelDropX4'
    con_x = c_x4.constraints.new('LIMIT_LOCATION')
    con_x.owner_space = 'WORLD'
    con_x.use_max_x, con_x.max_x = True, 3.0
    bpy.context.view_layer.update()

    res_x4 = _rel_drop(win, 'RelDropX4', [])
    uncon_x4 = _rel_unmuted_world(c_x4, con_x)
    check('rel_placement_preserves_unrelated_stored_x4',
          res_x4['status'] == 'committed'
          and abs(c_x4.location.x - 4.0) < 1e-4 and abs(uncon_x4.x - 4.0) < 1e-4
          and abs(c_x4.location.z - 0.5) < 1e-4)


def test_7b_rel_placement_child_of_trans_limit():
    """Translated Child Of + Limit Location preserves unmuted X=3.2 and drops cleanly to Z=0.5."""
    win = _rel_init_floor()
    co_trans = bpy.data.objects.new('RelChildOfTrans', None)
    bpy.context.scene.collection.objects.link(co_trans)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(2.2, 0.0, 3.0))
    c_co_lim = bpy.context.active_object
    c_co_lim.name = 'RelChildOfLimCube'
    con_co1 = c_co_lim.constraints.new('CHILD_OF')
    con_co1.target = co_trans
    con_co1.inverse_matrix = Matrix.Identity(4)
    ll_co1 = c_co_lim.constraints.new('LIMIT_LOCATION')
    ll_co1.owner_space = 'WORLD'
    ll_co1.use_max_x, ll_co1.max_x = True, 3.0
    co_trans.location = (1.0, 0.0, 0.0)
    bpy.context.view_layer.update()

    res_co1 = _rel_drop(win, 'RelChildOfLimCube', ['RelChildOfTrans'])
    con_co1_pos = c_co_lim.matrix_world.translation.copy()
    uncon_co1 = _rel_unmuted_world(c_co_lim, ll_co1)
    check('rel_placement_child_of_trans_limit_preserves_x',
          res_co1['status'] == 'committed'
          and abs(con_co1_pos.x - 3.0) < 1e-4 and abs(con_co1_pos.z - 0.5) < 1e-4
          and abs(uncon_co1.x - 3.2) < 1e-4 and abs(uncon_co1.y) < 1e-4
          and abs(c_co_lim.location.x - 2.2) < 1e-4 and abs(c_co_lim.location.y) < 1e-4)


def test_7c_rel_placement_child_of_short_drop():
    """Translated Child Of short 0.0006 drops (free and with Limit Location) move cleanly to Z=0.5."""
    win = _rel_init_floor()
    co_trans = bpy.data.objects.new('RelChildOfTrans', None)
    bpy.context.scene.collection.objects.link(co_trans)

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.5, 0.0, 0.5006))
    c_co_short = bpy.context.active_object
    c_co_short.name = 'RelChildOfShortDropCube'
    con_co3 = c_co_short.constraints.new('CHILD_OF')
    con_co3.target = co_trans
    con_co3.inverse_matrix = Matrix.Identity(4)

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(2.2, 0.0, 0.5006))
    c_co_short_lim = bpy.context.active_object
    c_co_short_lim.name = 'RelChildOfShortDropLimCube'
    con_co4 = c_co_short_lim.constraints.new('CHILD_OF')
    con_co4.target = co_trans
    con_co4.inverse_matrix = Matrix.Identity(4)
    ll_co4 = c_co_short_lim.constraints.new('LIMIT_LOCATION')
    ll_co4.owner_space = 'WORLD'
    ll_co4.use_max_x, ll_co4.max_x = True, 3.0
    co_trans.location = (1.0, 0.0, 0.0)
    bpy.context.view_layer.update()

    res_co3 = _rel_drop(win, 'RelChildOfShortDropCube', ['RelChildOfTrans'])
    res_co4 = _rel_drop(win, 'RelChildOfShortDropLimCube', ['RelChildOfTrans'])
    con_co4_pos = c_co_short_lim.matrix_world.translation.copy()
    uncon_co4 = _rel_unmuted_world(c_co_short_lim, ll_co4)
    check('rel_placement_child_of_short_drop_moves_cleanly',
          res_co3['status'] == 'committed'
          and abs(c_co_short.matrix_world.translation.z - 0.5) < 1e-5
          and abs(c_co_short.location.z - 0.5) < 1e-5
          and res_co4['status'] == 'committed'
          and abs(con_co4_pos.x - 3.0) < 1e-4 and abs(con_co4_pos.z - 0.5) < 1e-5
          and abs(uncon_co4.x - 3.2) < 1e-4 and abs(c_co_short_lim.location.z - 0.5) < 1e-5)


def test_7d_rel_placement_tilted_child_of_neg2():
    """Tilted Child Of (-2 deg about Y) + Limit Location max_x=3: CENTER drop preserves pre-limit X=4."""
    win = _rel_init_floor()
    co_tilt2 = bpy.data.objects.new('RelChildOfTiltNeg2', None)
    co_tilt2.rotation_euler = (0.0, math.radians(-2.0), 0.0)
    bpy.context.scene.collection.objects.link(co_tilt2)
    bpy.context.view_layer.update()
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    c_tilt2 = bpy.context.active_object
    c_tilt2.name = 'RelChildOfTiltNeg2Cube'
    con_t2 = c_tilt2.constraints.new('CHILD_OF')
    con_t2.target = co_tilt2
    con_t2.inverse_matrix = Matrix.Identity(4)
    c_tilt2.location = co_tilt2.matrix_world.inverted() @ Vector((4.0, 0.0, 3.0))
    ll_t2 = c_tilt2.constraints.new('LIMIT_LOCATION')
    ll_t2.owner_space = 'WORLD'
    ll_t2.use_max_x, ll_t2.max_x = True, 3.0
    bpy.context.view_layer.update()

    res_t2 = _rel_drop(win, 'RelChildOfTiltNeg2Cube', ['RelChildOfTiltNeg2'], contact_mode='CENTER')
    con_t2_pos = c_tilt2.matrix_world.translation.copy()
    t2_min_z = _rel_min_world_z(c_tilt2)
    uncon_t2 = _rel_unmuted_world(c_tilt2, ll_t2)
    check('rel_placement_tilted_child_of_neg2_preserves_x',
          res_t2['status'] == 'committed'
          and abs(con_t2_pos.x - 3.0) < 1e-4 and abs(t2_min_z) < 1e-4
          and abs(uncon_t2.x - 4.0) < 1e-4 and abs(uncon_t2.y) < 1e-4)


def test_7e_rel_placement_tilted_child_of_neg90_short_drop():
    """Tilted Child Of (-90 deg about Y) with 0.0006 floor gap: CENTER drop actually moves onto Z=0."""
    win = _rel_init_floor()
    co_tilt90 = bpy.data.objects.new('RelChildOfTiltNeg90', None)
    co_tilt90.rotation_euler = (0.0, math.radians(-90.0), 0.0)
    bpy.context.scene.collection.objects.link(co_tilt90)
    bpy.context.view_layer.update()
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    c_tilt90 = bpy.context.active_object
    c_tilt90.name = 'RelChildOfTiltNeg90ShortCube'
    con_t90 = c_tilt90.constraints.new('CHILD_OF')
    con_t90.target = co_tilt90
    con_t90.inverse_matrix = Matrix.Identity(4)
    c_tilt90.location = co_tilt90.matrix_world.inverted() @ Vector((0.0, 0.0, 0.5006))
    bpy.context.view_layer.update()

    res_t90 = _rel_drop(win, 'RelChildOfTiltNeg90ShortCube', ['RelChildOfTiltNeg90'], contact_mode='CENTER')
    t90_moved = res_t90['operation_results'][0]['moved_distance'] if res_t90['status'] == 'committed' else 0.0
    check('rel_placement_tilted_child_of_neg90_short_drop_moves',
          res_t90['status'] == 'committed'
          and t90_moved > 5e-4
          and abs(c_tilt90.matrix_world.translation.z - 0.5) < 1e-5)


def test_7f_rel_placement_rotated_parent_y_limit():
    """Pitched parent (+45 deg about Y) + Limit Location max_x=3: lands cleanly and preserves unmuted X=4."""
    win = _rel_init_floor()
    par_ry = bpy.data.objects.new('RelRotParY', None)
    par_ry.rotation_euler = (0.0, math.radians(45.0), 0.0)
    bpy.context.scene.collection.objects.link(par_ry)
    bpy.context.view_layer.update()
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    c_ry = bpy.context.active_object
    c_ry.name = 'RelRotParYLimCube'
    c_ry.parent = par_ry
    c_ry.location = par_ry.matrix_world.inverted() @ Vector((4.0, 0.0, 3.0))
    ll_ry = c_ry.constraints.new('LIMIT_LOCATION')
    ll_ry.owner_space = 'WORLD'
    ll_ry.use_max_x, ll_ry.max_x = True, 3.0
    bpy.context.view_layer.update()

    res_ry = _rel_drop(win, 'RelRotParYLimCube', ['RelRotParY'])
    con_ry_pos = c_ry.matrix_world.translation.copy()
    uncon_ry = _rel_unmuted_world(c_ry, ll_ry)
    exp_ry_z = 0.5 * math.sqrt(2.0)
    check('rel_placement_rotated_parent_y_limit_preserves_x',
          res_ry['status'] == 'committed'
          and abs(con_ry_pos.x - 3.0) < 1e-4 and abs(con_ry_pos.z - exp_ry_z) < 1e-4
          and abs(uncon_ry.x - 4.0) < 1e-4 and abs(uncon_ry.y) < 1e-4)


def test_7g_rel_placement_pitched_parent_xz_capped():
    """Pitched parent (+45 deg about Y) with world X and Z capped at 3: preserves pre-limit X=4."""
    win = _rel_init_floor()
    par_ry = bpy.data.objects.new('RelRotParY', None)
    par_ry.rotation_euler = (0.0, math.radians(45.0), 0.0)
    bpy.context.scene.collection.objects.link(par_ry)
    bpy.context.view_layer.update()
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    c_ry_xz = bpy.context.active_object
    c_ry_xz.name = 'RelRotParYLimXZCube'
    c_ry_xz.parent = par_ry
    c_ry_xz.location = par_ry.matrix_world.inverted() @ Vector((4.0, 0.0, 4.0))
    ll_ry_xz = c_ry_xz.constraints.new('LIMIT_LOCATION')
    ll_ry_xz.owner_space = 'WORLD'
    ll_ry_xz.use_max_x, ll_ry_xz.max_x = True, 3.0
    ll_ry_xz.use_max_z, ll_ry_xz.max_z = True, 3.0
    bpy.context.view_layer.update()
    # The lateral checks already hold before placement (X capped at 3 from the start): the cube must also come
    # down, or a committed no-op would pass (review-ag1-0307 NIT). The final gap is left to the other cases.
    z_before = c_ry_xz.matrix_world.translation.z

    res_ry_xz = _rel_drop(win, 'RelRotParYLimXZCube', ['RelRotParY'])
    con_ry_xz_pos = c_ry_xz.matrix_world.translation.copy()
    uncon_ry_xz = _rel_unmuted_world(c_ry_xz, ll_ry_xz)
    check('rel_placement_pitched_parent_xz_capped_preserves_x',
          res_ry_xz['status'] == 'committed'
          and abs(con_ry_xz_pos.x - 3.0) < 1e-4
          and abs(uncon_ry_xz.x - 4.0) < 1e-4 and abs(uncon_ry_xz.y) < 1e-4)
    check('rel_placement_pitched_parent_xz_capped_descends',
          res_ry_xz['status'] == 'committed' and con_ry_xz_pos.z < z_before - 1e-4)


_TESTS = (
    test_1_material_pbr_preset,
    test_2_scene_studio_setup,
    test_3_object_place_on_surface,
    test_4_object_arrange,
    test_5_audit_c04_regression_tests,
    test_6_q0_0010_regression_tests,
    test_7a_rel_placement_unparented_x_cap,
    test_7b_rel_placement_child_of_trans_limit,
    test_7c_rel_placement_child_of_short_drop,
    test_7d_rel_placement_tilted_child_of_neg2,
    test_7e_rel_placement_tilted_child_of_neg90_short_drop,
    test_7f_rel_placement_rotated_parent_y_limit,
    test_7g_rel_placement_pitched_parent_xz_capped,
)


def _parse_script_args(argv):
    script_argv = argv[argv.index('--') + 1:] if '--' in argv else []
    parser = argparse.ArgumentParser(
        prog='test_blender_w4_placement_lookdev.py',
        description='Run all or selected Wave 4 placement & look-dev Blender integration tests.',
    )
    parser.add_argument(
        '--only', action='append', default=[],
        help='Comma-separated or repeated test function name/glob (e.g. test_7d_rel_placement_tilted_child_of_neg2).',
    )
    parser.add_argument('--list', action='store_true', help='Print selectable test names and exit.')
    return parser.parse_args(script_argv)


def _select_tests(only_args):
    if not only_args:
        return list(_TESTS)
    patterns = [item.strip() for raw in only_args for item in raw.split(',') if item.strip()]
    if not patterns:
        raise ValueError('--only requires at least one non-empty test name or pattern')
    selected = []
    for pat in patterns:
        matched = [fn for fn in _TESTS if fnmatchcase(fn.__name__, pat)]
        if not matched:
            known = ', '.join(fn.__name__ for fn in _TESTS)
            raise ValueError(f'Unknown --only test selector {pat!r}; available: {known}')
        for fn in matched:
            if fn not in selected:
                selected.append(fn)
    return selected


def main(argv=None):
    args = _parse_script_args(sys.argv if argv is None else argv)
    if args.list:
        for fn in _TESTS:
            print(fn.__name__)
        return
    selected = _select_tests(args.only)
    failures = []
    for fn in selected:
        try:
            fn()
        except Exception as exc:
            failures.append(f'{fn.__name__}: {type(exc).__name__}: {exc}')
    assert not failures, 'FAILED TESTS:\n' + '\n'.join(failures)
    print('ANGELO_W4_PLACEMENT_LOOKDEV_OK', json.dumps({
        'count': len(checks),
        'selected': [fn.__name__ for fn in selected],
        'summary': summary,
        'checks': checks,
        'paid_requests': 0,
    }))


if __name__ == '__main__':
    main()
