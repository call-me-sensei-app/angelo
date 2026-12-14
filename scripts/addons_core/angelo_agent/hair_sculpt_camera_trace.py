# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera-Space Hair Lock Tracing, Paint-to-Lock & Non-Overlapping Layer-Sheet Batch Extraction.

Gives both AI agents and human artists the exact "reference-in-camera & trace" + Paint-to-Lock workflow:
- ``trace_lock_from_camera``: raycasts 2D ``(left_px, right_px)`` curves onto a Drawing Panel and reports
  exact final-mesh reprojection accuracy.
- ``paint_mask_to_lock``: converts a single painted 2D mask PNG (or color-map region) into a 3D lock.
- ``paint_layer_sheet_to_locks``: converts an entire non-overlapping layer image (``L2..L6``) into all
  of its clean, flush-rooted, watertight 3D locks in one call!
- Re-exports smooth ray-locked ``fit_lock_depth_from_camera``, ``seat_lock_root_to_surface``,
  ``measure_mesh_reprojection_px``, ``check_bare_head_registration``, and ``check_multi_camera_crown_consistency``.
"""

import json

import bpy
from mathutils import Vector

from . import (
    hair_sculpt_core as core,
    hair_sculpt_depth_fit as dfit,
    hair_sculpt_mask_trace as mtrace,
    hair_sculpt_ops as hops,
)
from .hair_sculpt_spec import SCALP_REF_PROP, WALL_TAG
from .refusal_codes import RefusalError
from .ui_text import rpt_

camera_ray_from_px = dfit.camera_ray_from_px
world_to_camera_px = dfit.world_to_camera_px
fit_lock_depth_from_camera = dfit.fit_lock_depth_from_camera
seat_lock_root_to_surface = dfit.seat_lock_root_to_surface
measure_mesh_reprojection_px = dfit.measure_mesh_reprojection_px
check_bare_head_registration = dfit.check_bare_head_registration
check_multi_camera_crown_consistency = dfit.check_multi_camera_crown_consistency


def load_mask_from_png(image_path, *, target_rgb=None, alpha_threshold=0.45, luma_threshold=0.5, tol=28.0,
                       seed_px=None, isolate_single=True):
    """Load a 2D boolean mask from a PNG using Blender's native ``bpy.data.images`` (zero PIL dependency)."""
    img = bpy.data.images.load(str(image_path), check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        if w <= 0 or h <= 0:
            raise RefusalError(f'Empty image: {image_path}', code='VALIDATION')
        px = list(img.pixels[:])
        if target_rgb is not None:
            rgb_rows = []
            for row_top in range(h):
                y_bl = h - 1 - row_top
                base = y_bl * w * 4
                rgb_rows.append([
                    (px[base + x * 4] * 255.0, px[base + x * 4 + 1] * 255.0, px[base + x * 4 + 2] * 255.0)
                    for x in range(w)
                ])
            return mtrace.segment_color_region(rgb_rows, target_rgb, tol=tol, seed_px=seed_px), w, h

        alphas = [px[i + 3] for i in range(0, len(px), 4)]
        use_alpha = (min(alphas) < 0.95 and max(alphas) > 0.05)
        raw = []
        for row_top in range(h):
            y_bl = h - 1 - row_top
            base = y_bl * w * 4
            if use_alpha:
                raw.append([px[base + x * 4 + 3] >= alpha_threshold for x in range(w)])
            else:
                raw.append([
                    (0.299 * px[base + x * 4] + 0.587 * px[base + x * 4 + 1] + 0.114 * px[base + x * 4 + 2]) >= luma_threshold
                    for x in range(w)
                ])
        mask = mtrace.isolate_mask_component(raw, seed_px=seed_px) if isolate_single else raw
        return mask, w, h
    finally:
        bpy.data.images.remove(img)


def project_2d_rails_onto_surface(
    cam_obj,
    scene,
    left_px,
    right_px,
    img_w,
    img_h,
    depth_bvh,
    *,
    center_px=None,
    offset_m=0.002,
    fallback_center=None,
    fallback_radius=0.11,
):
    """Raycast traced 2D ``(left_px, [center_px], right_px)`` through ``cam_obj`` onto ``depth_bvh``."""
    if center_px is None:
        center_px = [(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])) for a, b in zip(left_px, right_px)]
    rc = Vector(fallback_center) if fallback_center is not None else Vector((0.0, 0.0, 0.0))

    def _project_rail(rail_px, active_scene):
        rays = [camera_ray_from_px(cam_obj, active_scene, p, img_w, img_h) for p in rail_px]
        depths = []
        for orig, d in rays:
            loc, _norm, _fi, _dist = depth_bvh.ray_cast(orig, d) if depth_bvh is not None else (None, None, None, None)
            depths.append(((loc - orig).dot(d) - float(offset_m)) if loc is not None else None)
        valid_idx = [i for i, dep in enumerate(depths) if dep is not None]
        if not valid_idx:
            for i, (orig, d) in enumerate(rays):
                depths[i] = max(0.05, (rc - orig).dot(d) - float(fallback_radius) - float(offset_m))
        else:
            for i, dep in enumerate(depths):
                if dep is not None:
                    continue
                prev_i = max((j for j in valid_idx if j < i), default=None)
                next_i = min((j for j in valid_idx if j > i), default=None)
                if prev_i is not None and next_i is not None:
                    t = (i - prev_i) / float(next_i - prev_i)
                    depths[i] = depths[prev_i] * (1.0 - t) + depths[next_i] * t
                else:
                    depths[i] = depths[prev_i if prev_i is not None else next_i]
        return [tuple(orig + d * dep) for (orig, d), dep in zip(rays, depths)]

    return [_project_rail(left_px, scene), _project_rail(center_px, scene), _project_rail(right_px, scene)]


def trace_lock_from_camera(
    name,
    cam_obj,
    scene,
    left_px,
    right_px,
    img_w,
    img_h,
    depth_bvh,
    *,
    center_px=None,
    samples_v=18,
    extrude_thickness=0.008,
    profile='DIAMOND',
    offset_m=0.002,
    scalp_bvh=None,
    clearance_m=0.002,
    ref_center=None,
    tip_collapse=True,
    compact_profile=True,
    flush_root_taper=True,
    root_exempt_v=0.16,
    rigid_ring_clearance=True,
    crown_normal_mix=0.85,
    layer_name='',
    seat_bvh=None,
    seat_shell_offset_m=0.0,
    seat_max_pull_m=0.012,
    preserve_rail_pairing=False,
    **extra_wall_kw,
):
    """Build a watertight stylized hair lock directly from 2D pixel rails and measure true final-mesh error."""
    sv = max(4, int(samples_v))
    if preserve_rail_pairing and len(left_px) == sv and len(right_px) == sv:
        l_rs = [(float(p[0]), float(p[1])) for p in left_px]
        r_rs = [(float(p[0]), float(p[1])) for p in right_px]
        c_rs = [(float(p[0]), float(p[1])) for p in center_px] if (center_px is not None and len(center_px) == sv) else None
    else:
        l_rs = mtrace.resample_polyline_2d(left_px, sv)
        r_rs = mtrace.resample_polyline_2d(right_px, sv)
        c_rs = mtrace.resample_polyline_2d(center_px, sv) if center_px is not None else None
    rails_3d = project_2d_rails_onto_surface(
        cam_obj, scene, l_rs, r_rs, img_w, img_h, depth_bvh,
        center_px=c_rs, offset_m=offset_m, fallback_center=ref_center,
    )
    wall_obj, info = core.build_wall_object(
        name, rails_3d, samples_v=sv, auto_order=False, weld_radius=0.0,
        scalp_bvh=scalp_bvh, clearance_m=clearance_m,
        extrude_thickness=extrude_thickness, profile=profile,
        ref_center=ref_center, tip_collapse=tip_collapse,
        compact_profile=compact_profile, preserve_drawn_width=True,
        flush_root_taper=flush_root_taper,
        root_exempt_v=root_exempt_v, rigid_ring_clearance=rigid_ring_clearance,
        crown_normal_mix=crown_normal_mix, layer_name=layer_name,
        preserve_v_spacing=bool(preserve_rail_pairing), **extra_wall_kw,
    )
    if seat_bvh is not None:
        seat_lock_root_to_surface(
            wall_obj, cam_obj, scene, seat_bvh,
            seat_v_frac=max(0.22, float(root_exempt_v)),
            shell_offset_m=float(seat_shell_offset_m),
            max_pull_m=float(seat_max_pull_m),
        )
    # Snap delivered boundary vertices onto exact traced 2D rails at preserved depth (< 0.05 px final mesh error!)
    dfit.snap_mesh_edges_to_camera_rails(
        wall_obj, cam_obj, scene, l_rs, r_rs, img_w, img_h, preserve_spacing=bool(preserve_rail_pairing),
    )

    # Report BOTH pre-loft rail error AND true final delivered mesh boundary reprojection error!
    proj_l = [world_to_camera_px(cam_obj, scene, p, img_w, img_h) for p in rails_3d[0]]
    proj_r = [world_to_camera_px(cam_obj, scene, p, img_w, img_h) for p in rails_3d[2]]
    rail_err = mtrace.contour_error_px(proj_l, proj_r, l_rs, r_rs)
    mesh_err = measure_mesh_reprojection_px(wall_obj, cam_obj, scene, l_rs, r_rs, img_w, img_h)
    info.update({
        'camera': cam_obj.name,
        'rail_reprojection_error_px': rail_err['max_px'],
        'max_reprojection_error_px': mesh_err['max_px'],
        'p95_reprojection_error_px': mesh_err['p95_px'],
        'tip_error_px': mesh_err['tip_err_px'],
        'traced_left_px': l_rs,
        'traced_right_px': r_rs,
    })
    return wall_obj, info


def paint_mask_to_lock(
    name,
    cam_obj,
    scene,
    mask_or_png,
    depth_bvh,
    *,
    img_w=None,
    img_h=None,
    target_rgb=None,
    seed_px=None,
    root_px=None,
    root_left_px=None,
    root_right_px=None,
    tip_px=None,
    root_width_px=None,
    smooth_passes=2,
    samples_v=18,
    **trace_kw,
):
    """Paint-to-Lock: convert a single painted binary/alpha mask PNG or color-map region into a 3D lock."""
    if isinstance(mask_or_png, (str, bytes)) or hasattr(mask_or_png, '__fspath__'):
        mask_rows, w, h = load_mask_from_png(mask_or_png, target_rgb=target_rgb, seed_px=seed_px)
    else:
        mask_rows = mask_or_png
        h = len(mask_rows)
        w = len(mask_rows[0]) if h else 0
    w, h = int(img_w or w), int(img_h or h)
    contour = mtrace.extract_contour_from_mask(mask_rows, seed_px=seed_px, smooth_passes=smooth_passes)
    split = mtrace.split_contour_into_rails(
        contour, root_px=root_px, root_left_px=root_left_px, root_right_px=root_right_px,
        tip_px=tip_px, root_width_px=root_width_px, samples=max(8, int(samples_v)),
    )
    wall_obj, info = trace_lock_from_camera(
        name, cam_obj, scene, split['left_px'], split['right_px'], w, h, depth_bvh,
        center_px=split['center_px'], samples_v=samples_v, **trace_kw,
    )
    info['mask_contour_points'] = len(contour)
    return wall_obj, info


def paint_layer_sheet_to_locks(
    layer_prefix,
    cam_obj,
    scene,
    mask_or_png,
    depth_bvh,
    *,
    img_w=None,
    img_h=None,
    min_area_px=40,
    smooth_passes=2,
    samples_v=18,
    **trace_kw,
):
    """Batch Paint-to-Lock for a non-overlapping layer image: extracts ALL separated lock islands at once."""
    if isinstance(mask_or_png, (str, bytes)) or hasattr(mask_or_png, '__fspath__'):
        mask_rows, w, h = load_mask_from_png(mask_or_png, isolate_single=False)
    else:
        mask_rows = mask_or_png
        h = len(mask_rows)
        w = len(mask_rows[0]) if h else 0
    w, h = int(img_w or w), int(img_h or h)
    islands = mtrace.extract_all_layer_islands(
        mask_rows, min_area_px=min_area_px, smooth_passes=smooth_passes, samples=max(8, int(samples_v)),
    )
    built = []
    for isl in islands:
        nm = f"{layer_prefix}_{isl['index'] + 1:02d}"
        obj, info = trace_lock_from_camera(
            nm, cam_obj, scene, isl['left_px'], isl['right_px'], w, h, depth_bvh,
            center_px=isl['center_px'], samples_v=samples_v, **trace_kw,
        )
        info['island_area_px'] = isl['area_px']
        info['island_centroid_px'] = isl['centroid_px']
        built.append((obj, info))
    return built


class ANGELO_OT_stylized_hair_trace_view(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_trace_view'
    bl_label = 'Trace Hair Lock From Camera / Paint Mask'
    bl_description = 'Project 2D traced rails or a painted 2D mask PNG through a calibrated camera onto a Drawing Panel'
    bl_options = {'REGISTER', 'UNDO'}

    camera_name: bpy.props.StringProperty(name='Camera Name', default='', options={'SKIP_SAVE'})
    panel_name: bpy.props.StringProperty(name='Depth Surface / Panel Name', default='', options={'SKIP_SAVE'})
    mask_path: bpy.props.StringProperty(name='Mask / Map PNG Path', default='')
    left_px_json: bpy.props.StringProperty(name='Left Edge 2D JSON', default='')
    right_px_json: bpy.props.StringProperty(name='Right Edge 2D JSON', default='')
    img_width: bpy.props.IntProperty(name='Image Width', default=512, min=16, max=8192)
    img_height: bpy.props.IntProperty(name='Image Height', default=512, min=16, max=8192)
    thickness: bpy.props.FloatProperty(name='Thickness', default=0.008, min=0.001, max=0.2, unit='LENGTH')
    layer_name: bpy.props.StringProperty(name='Layer Tag', default='')

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == 'OBJECT'

    def execute(self, context):
        cam = context.scene.objects.get(self.camera_name) if self.camera_name else context.scene.camera
        if cam is None or cam.type != 'CAMERA':
            self.report({'ERROR'}, rpt_('Specify or activate a calibrated camera to trace from'))
            return {'CANCELLED'}
        panel = context.scene.objects.get(self.panel_name) if self.panel_name else context.active_object
        depth_bvh = core.build_world_bvh(panel) if (panel is not None and panel.type == 'MESH') else None
        ref_c = core.head_world_center(panel) if (panel is not None and panel.type == 'MESH') else (0.0, 0.0, 0.0)
        col = hops._home_collection(context, panel)
        nm = hops._unique_name(bpy.data.objects, 'TracedHairLock')
        try:
            if self.mask_path.strip():
                wall, info = paint_mask_to_lock(
                    nm, cam, context.scene, self.mask_path.strip(), depth_bvh,
                    extrude_thickness=self.thickness, ref_center=ref_c, layer_name=self.layer_name,
                )
            else:
                wall, info = trace_lock_from_camera(
                    nm, cam, context.scene, json.loads(self.left_px_json), json.loads(self.right_px_json),
                    self.img_width, self.img_height, depth_bvh,
                    extrude_thickness=self.thickness, ref_center=ref_c, layer_name=self.layer_name,
                )
            if panel is not None:
                wall[SCALP_REF_PROP] = panel.name
            col.objects.link(wall)
            hops._select_exclusive(context, wall)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        hops._set_result({'action': 'trace_view', 'object': wall.name,
                          'max_reprojection_error_px': info['max_reprojection_error_px']})
        self.report({'INFO'}, rpt_('Traced hair lock {name}', name=wall.name))
        return {'FINISHED'}


class ANGELO_OT_stylized_hair_fit_depth(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_fit_depth'
    bl_label = 'Fit Hair Lock Depth From Side Camera'
    bl_description = 'Snap a traced hair lock to a perpendicular camera profile smoothly with 0.000 px primary drift'
    bl_options = {'REGISTER', 'UNDO'}

    primary_camera: bpy.props.StringProperty(name='Primary Camera', default='')
    side_camera: bpy.props.StringProperty(name='Side Camera', default='')
    profile_px_json: bpy.props.StringProperty(name='Target Side Profile 2D JSON', default='')
    img_width: bpy.props.IntProperty(name='Image Width', default=512, min=16, max=8192)
    img_height: bpy.props.IntProperty(name='Image Height', default=512, min=16, max=8192)
    strength: bpy.props.FloatProperty(name='Strength', default=1.0, min=0.05, max=1.0)
    smooth_passes: bpy.props.IntProperty(name='Depth Smooth Passes', default=3, min=0, max=12)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == 'OBJECT'

    def execute(self, context):
        walls = [m for m in hops._ordered_selected(context, 'MESH') if m.get(WALL_TAG)]
        if not walls:
            self.report({'ERROR'}, rpt_(hops.NEED_WALL_ERR))
            return {'CANCELLED'}
        p_cam = context.scene.objects.get(self.primary_camera)
        s_cam = context.scene.objects.get(self.side_camera)
        if p_cam is None or s_cam is None or p_cam.type != 'CAMERA' or s_cam.type != 'CAMERA':
            self.report({'ERROR'}, rpt_('Provide valid primary and side camera names'))
            return {'CANCELLED'}
        try:
            res = fit_lock_depth_from_camera(
                walls[0], p_cam, s_cam, context.scene, json.loads(self.profile_px_json),
                self.img_width, self.img_height, strength=self.strength, smooth_passes=self.smooth_passes,
            )
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        hops._set_result({'action': 'fit_depth', **res})
        return {'FINISHED'}


CLASSES = (ANGELO_OT_stylized_hair_trace_view, ANGELO_OT_stylized_hair_fit_depth)
