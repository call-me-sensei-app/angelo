# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 staged kernel for ``scene_studio_setup``.

Creates an exact projectively framed hero camera over all 8 combined subject world AABB
corners (full-orbit safe on turntable), an optional seated cyclorama or floor backdrop
offset slightly below ``subjects_min_z`` to avoid z-fighting, inverse-square camera-relative
AREA softboxes, an optional seamless linear 360-degree turntable rig rotating camera +
lights + backdrop together, and optional AgX color management — all on disposable staged
IDs with full commit/rollback/Undo fidelity.
"""

import math

import bmesh
import bpy
from mathutils import Matrix, Vector

from . import material_display_sync as display
from .action_budget import _update_stage
from .action_object import _fcurves
from .action_spatial import world_bounds
from .action_studio_spec import (
    COLOR_MANAGEMENT_TARGETS,
    STUDIO_PRESET_CONFIGS,
    compute_softbox_specs,
    compute_studio_framing,
)
from .program_names import name_created
from .refusal_codes import RefusalError

_BLENDER_MAXFRAME = 1048574


def _combined_subject_bounds(subjects, depsgraph):
    """Exact combined evaluated world AABB across all subject objects."""
    bmin = [math.inf, math.inf, math.inf]
    bmax = [-math.inf, -math.inf, -math.inf]
    for obj in subjects:
        lo, hi = world_bounds(obj, depsgraph, require_geometry=False)
        for i in range(3):
            bmin[i] = min(bmin[i], lo[i])
            bmax[i] = max(bmax[i], hi[i])
    if any(not math.isfinite(v) for v in (*bmin, *bmax)):
        raise RefusalError('scene_studio_setup subjects have non-finite world bounds', code='VALIDATION')
    return bmin, bmax


def _register_object(context, obj, wanted_name, alias=None):
    context.add_object(obj, alias)
    alias_ref = ('$' + alias) if alias else None
    committed = name_created(context, obj, wanted_name, alias_ref, bpy.data.objects.get)
    if committed != wanted_name:
        raise RefusalError(
            f'scene_studio_setup NAME_TAKEN: object {wanted_name!r} already exists; '
            f'choose a different camera_name or prefix',
            code='VALIDATION',
        )
    return committed


def _build_backdrop_material(context, name, rgba):
    mat = context.track_id(bpy.data.materials.new(name))
    if mat.node_tree is None:
        mat.use_nodes = True
    context.owned_ids.add(mat.node_tree)
    tree = mat.node_tree
    tree.nodes.clear()
    bsdf = tree.nodes.new('ShaderNodeBsdfPrincipled')
    bsdf.name = bsdf.label = 'Principled BSDF'
    bsdf.inputs['Base Color'].default_value = tuple(float(c) for c in rgba)
    bsdf.inputs['Metallic'].default_value = 0.0
    bsdf.inputs['Roughness'].default_value = 0.88
    bsdf.inputs['Specular IOR Level'].default_value = 0.2
    out = tree.nodes.new('ShaderNodeOutputMaterial')
    out.name = out.label = 'Material Output'
    tree.links.new(bsdf.outputs['BSDF'], out.inputs['Surface'])
    display.sync(mat, display.CREATED)
    return mat


def _build_backdrop_mesh(context, name, mode, size):
    """Build a seated studio floor or smooth curved L-sweep cyclorama at local Z=0."""
    mesh = context.track_id(bpy.data.meshes.new(name))
    bm = bmesh.new()
    try:
        half_w = 0.5 * size
        if mode == 'FLOOR_ONLY':
            v0 = bm.verts.new((-half_w, -half_w, 0.0))
            v1 = bm.verts.new((half_w, -half_w, 0.0))
            v2 = bm.verts.new((half_w, half_w, 0.0))
            v3 = bm.verts.new((-half_w, half_w, 0.0))
            bm.faces.new((v0, v1, v2, v3))
        else:
            # Smooth L-sweep profile in YZ plane: flat floor -> quarter-circle cove -> vertical wall.
            # Winding (+X) x (profile tangent) points +Z on floor and -Y (toward camera) on wall.
            y_front = -0.5 * size
            y_cove_start = 0.30 * size
            r_cove = 0.24 * size
            z_top = 0.75 * size
            cove_steps = 16
            profile = [(y_front, 0.0), (y_cove_start, 0.0)]
            for step in range(1, cove_steps + 1):
                theta = (0.5 * math.pi) * (step / cove_steps)
                profile.append((
                    y_cove_start + r_cove * math.sin(theta),
                    r_cove * (1.0 - math.cos(theta)),
                ))
            profile.append((y_cove_start + r_cove, z_top))

            width_segs = 8
            cols = []
            for ix in range(width_segs + 1):
                x = -half_w + size * (ix / width_segs)
                cols.append([bm.verts.new((x, y, z)) for y, z in profile])
            for ix in range(width_segs):
                c0, c1 = cols[ix], cols[ix + 1]
                for iy in range(len(profile) - 1):
                    face = bm.faces.new((c0[iy], c1[iy], c1[iy + 1], c0[iy + 1]))
                    face.smooth = True
        bm.normal_update()
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()
    return mesh


def _track_pivot_action(context, pivot):
    anim = getattr(pivot, 'animation_data', None)
    action = getattr(anim, 'action', None) if anim is not None else None
    if action is not None and action not in context.owned_ids:
        context.track_id(action)
    return action


def _setup_turntable(context, rig_children, framing, prefix, frames):
    """Create pivot Empty at subject center, parent full rig (camera/lights/backdrop), and key linear 360 spin."""
    f_start = int(context.scene.frame_start)
    f_key_end = f_start + int(frames)
    f_render_end = f_key_end - 1
    if f_key_end > _BLENDER_MAXFRAME:
        raise RefusalError(
            f'scene_studio_setup turntable end frame {f_key_end} exceeds Blender MAXFRAME ({_BLENDER_MAXFRAME})',
            code='VALIDATION',
        )

    pivot_name = f'{prefix}_TurntablePivot'
    pivot = context.track_id(bpy.data.objects.new(pivot_name, None))
    pivot.empty_display_type = 'PLAIN_AXES'
    pivot.empty_display_size = max(1e-3, framing['radius'] * 0.25)
    pivot_center = Vector(framing['center'])
    pivot.location = pivot_center
    pivot.rotation_mode = 'XYZ'
    pivot.rotation_euler = (0.0, 0.0, 0.0)
    committed_pivot = _register_object(context, pivot, pivot_name)

    for child in rig_children:
        world_pos = Vector(child.location)
        child.parent = pivot
        child.parent_type = 'OBJECT'
        child.matrix_parent_inverse = Matrix.Identity(4)
        child.location = world_pos - pivot_center

    with bpy.context.temp_override(scene=context.scene, view_layer=context.view_layer):
        action = None
        try:
            pivot.rotation_euler = (0.0, 0.0, 0.0)
            if not pivot.keyframe_insert(data_path='rotation_euler', frame=f_start):
                raise RefusalError('scene_studio_setup failed to insert turntable start keyframe',
                                   code='INTERNAL_ERROR')
            action = _track_pivot_action(context, pivot)
            pivot.rotation_euler = (0.0, 0.0, 2.0 * math.pi)
            if not pivot.keyframe_insert(data_path='rotation_euler', frame=f_key_end):
                raise RefusalError('scene_studio_setup failed to insert turntable end keyframe',
                                   code='INTERNAL_ERROR')
        finally:
            action = _track_pivot_action(context, pivot) or action
        if action is not None:
            for fcurve in _fcurves(action):
                if fcurve.data_path == 'rotation_euler':
                    for kp in fcurve.keyframe_points:
                        kp.interpolation = 'LINEAR'
        t = max(0.0, min(1.0, (float(context.scene.frame_current) - f_start) / max(1, f_key_end - f_start)))
        pivot.rotation_euler = (0.0, 0.0, 2.0 * math.pi * t)
        pivot.update_tag(refresh={'TIME'})
    prev_end = int(context.scene.frame_end)
    prev_step = int(getattr(context.scene, 'frame_step', 1))
    context.scene.frame_end = f_render_end
    context.scene.frame_step = 1
    return committed_pivot, f_start, f_render_end, f_key_end, prev_end, prev_step


def _apply_color_management(scene, mode):
    if mode == 'KEEP':
        return
    vt, look = COLOR_MANAGEMENT_TARGETS[mode]
    try:
        scene.view_settings.view_transform = vt
        scene.view_settings.look = look
    except (TypeError, ValueError) as error:
        raise RefusalError(
            f'scene_studio_setup color_management {mode!r} is unavailable in this OCIO configuration: {error}',
            code='UNSUPPORTED',
        ) from None
    if scene.view_settings.view_transform != vt or scene.view_settings.look != look:
        raise RefusalError(
            f'scene_studio_setup could not retain color_management {mode!r} ({vt!r} / {look!r})',
            code='UNSUPPORTED',
        )


def _border_cropped(render):
    return (
        float(getattr(render, 'border_min_x', 0.0)) > 1e-5
        or float(getattr(render, 'border_max_x', 1.0)) < 1.0 - 1e-5
        or float(getattr(render, 'border_min_y', 0.0)) > 1e-5
        or float(getattr(render, 'border_max_y', 1.0)) < 1.0 - 1e-5
    )


def _check_render_border(context):
    render = context.scene.render
    if getattr(render, 'use_border', False) and _border_cropped(render):
        raise RefusalError(
            'scene_studio_setup cannot guarantee framing fill_ratio while render.use_border crops the frame; '
            'disable use_border or reset border bounds to [0, 1] first',
            code='VALIDATION',
        )


def apply_scene_studio_setup(context, operation):
    """Staged kernel for ``scene_studio_setup``."""
    if operation['target'] not in getattr(context, 'scene_handles', ()):
        raise RefusalError('scene_studio_setup edits the bound scene: pass the scene handle as target',
                           code='VALIDATION')
    params = operation['parameters']
    render = context.scene.render
    _check_render_border(context)

    subjects = [context.resolve(ref) for ref in params['subjects']]
    _update_stage(context)
    depsgraph = context.view_layer.depsgraph
    bmin, bmax = _combined_subject_bounds(subjects, depsgraph)

    res_x = float(render.resolution_x) * float(getattr(render, 'pixel_aspect_x', 1.0))
    res_y = float(render.resolution_y) * float(getattr(render, 'pixel_aspect_y', 1.0))
    has_turntable = params['turntable_frames'] is not None
    framing = compute_studio_framing(
        bmin, bmax,
        lens=params['lens'],
        azimuth_deg=params['azimuth_deg'],
        elevation_deg=params['elevation_deg'],
        fill_ratio=params['fill_ratio'],
        res_x=res_x,
        res_y=res_y,
        turntable=has_turntable,
    )
    if any(not math.isfinite(v) or abs(v) > 100000.0 for v in framing['camera_location']):
        raise RefusalError('scene_studio_setup framed camera location exceeds finite scene bounds', code='VALIDATION')

    preset = params['preset']
    has_backdrop = preset != 'CAMERA_ONLY' and params['backdrop'] != 'NONE'
    floor_eps = max(1e-6, 1e-4 * framing['span'])
    floor_z = bmin[2] - floor_eps
    if has_backdrop and framing['camera_location'][2] <= floor_z + floor_eps:
        raise RefusalError(
            f'scene_studio_setup camera z ({framing["camera_location"][2]:.4f}) is at or below the opaque '
            f'backdrop floor ({floor_z:.4f}); raise elevation_deg or set backdrop="NONE"',
            code='VALIDATION',
        )
    if has_turntable and int(context.scene.frame_start) + int(params['turntable_frames']) > _BLENDER_MAXFRAME:
        raise RefusalError(
            f'scene_studio_setup turntable end frame exceeds Blender MAXFRAME ({_BLENDER_MAXFRAME})',
            code='VALIDATION',
        )

    cam_name = params['camera_name']
    cam_data = context.track_id(bpy.data.cameras.new(cam_name))
    cam_data.type = 'PERSP'
    cam_data.lens = float(params['lens'])
    cam_data.sensor_fit = 'AUTO'
    cam_data.sensor_width = 36.0
    cam_data.sensor_height = 24.0
    cam_data.clip_start = float(framing['clip_start'])
    cam_data.clip_end = float(framing['clip_end'])
    cam_obj = context.track_id(bpy.data.objects.new(cam_name, cam_data))
    cam_obj.location = framing['camera_location']
    cam_obj.rotation_mode = 'XYZ'
    cam_obj.rotation_euler = framing['camera_rotation']
    committed_cam = _register_object(context, cam_obj, cam_name, params['camera_alias'])
    if params['make_active_camera']:
        context.scene.camera = cam_obj

    prefix = params['prefix']
    rig_children = [cam_obj]
    backdrop_name = None
    if has_backdrop:
        horiz_dist = framing['distance'] * math.cos(math.radians(float(params['elevation_deg'])))
        backdrop_size = max(6.0 * framing['span'], 2.4 * horiz_dist)
        bd_label = f'{prefix}_{"Cyclorama" if params["backdrop"] == "CYCLORAMA" else "Floor"}'
        bd_mesh = _build_backdrop_mesh(context, bd_label, params['backdrop'], backdrop_size)
        rgba = params['backdrop_color'] or STUDIO_PRESET_CONFIGS[preset]['backdrop_color']
        bd_mat = _build_backdrop_material(context, f'{prefix}_BackdropMat', rgba)
        bd_mesh.materials.append(bd_mat)
        bd_obj = context.track_id(bpy.data.objects.new(bd_label, bd_mesh))
        bd_obj.location = (framing['center'][0], framing['center'][1], floor_z)
        bd_obj.rotation_mode = 'XYZ'
        bd_obj.rotation_euler = (0.0, 0.0, math.radians(float(params['azimuth_deg'])))
        backdrop_name = _register_object(context, bd_obj, bd_label)
        rig_children.append(bd_obj)

    light_names = []
    if preset != 'CAMERA_ONLY' and params['include_lights']:
        specs = compute_softbox_specs(
            framing['center'], framing['radius'], framing['distance'],
            params['azimuth_deg'], preset, prefix,
        )
        for spec in specs:
            ldata = context.track_id(bpy.data.lights.new(spec['name'], 'AREA'))
            ldata.shape = 'RECTANGLE'
            ldata.size = float(spec['size'])
            ldata.size_y = float(spec['size_y'])
            ldata.energy = float(spec['energy'])
            ldata.color = tuple(spec['color'])
            ldata.use_shadow = True
            lobj = context.track_id(bpy.data.objects.new(spec['name'], ldata))
            lobj.location = spec['location']
            lobj.rotation_mode = 'XYZ'
            lobj.rotation_euler = spec['rotation']
            light_names.append(_register_object(context, lobj, spec['name']))
            rig_children.append(lobj)

    turntable = None
    if has_turntable:
        pivot_name, f_start, f_render_end, f_key_end, prev_end, prev_step = _setup_turntable(
            context, rig_children, framing, prefix, params['turntable_frames'],
        )
        turntable = {
            'pivot': pivot_name, 'frame_start': f_start, 'frame_end': f_render_end,
            'frame_step': 1, 'key_end': f_key_end,
        }
        if prev_end > f_render_end:
            turntable['previous_frame_end'] = prev_end
        if prev_step != 1:
            turntable['previous_frame_step'] = prev_step

    _apply_color_management(context.scene, params['color_management'])
    if preset == 'JEWELRY_MACRO' and hasattr(context.scene, 'cycles'):
        cyc = context.scene.cycles
        cyc.max_bounces = max(int(getattr(cyc, 'max_bounces', 12)), 24)
        cyc.transmission_bounces = max(int(getattr(cyc, 'transmission_bounces', 12)), 24)
        cyc.glossy_bounces = max(int(getattr(cyc, 'glossy_bounces', 4)), 16)
    _update_stage(context)
    eval_cam_loc = cam_obj.matrix_world.translation

    return {
        'kind': 'scene_studio_setup',
        'target': operation['target'],
        'preset': preset,
        'camera': committed_cam,
        'camera_alias': ('$' + params['camera_alias']) if params['camera_alias'] else None,
        'active_camera': bool(params['make_active_camera']),
        'camera_location': [round(float(v), 6) for v in eval_cam_loc],
        'camera_distance': round(framing['distance'], 6),
        'projected_fill': round(framing['projected_fill'], 4),
        'subjects_center': [round(v, 6) for v in framing['center']],
        'subjects_min_z': round(bmin[2], 6),
        'backdrop': backdrop_name,
        'lights': light_names,
        'turntable': turntable,
        'view_transform': context.scene.view_settings.view_transform,
        'look': context.scene.view_settings.look,
    }
