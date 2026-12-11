# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Viewport modal action helpers for Curve Brush, Anchor Brush, Screen-Space Scissors, and Loop-Guide Disc."""

import math

import bpy
from bpy_extras import view3d_utils
from mathutils import Vector

from . import (
    hair_sculpt_branch_math as hbranch,
    hair_sculpt_core as core,
    hair_sculpt_curve_ops as curve_ops,
    hair_sculpt_draw as draw_mod,
    hair_sculpt_live as hlive,
    hair_sculpt_mesh_brush as mbrush,
    hair_sculpt_ops as hops,
    scene_homes,
)
from .hair_sculpt_spec import GUIDE_TAG, SCALP_REF_PROP, WALL_TAG
from .refusal_codes import RefusalError
from .ui_text import rpt_


def _seg_intersect_2d(a0, a1, b0, b1):
    """Return parametric ``t in [0, 1]`` on segment ``(b0, b1)`` where it crosses ``(a0, a1)``, else ``None``."""
    ax, ay = a1[0] - a0[0], a1[1] - a0[1]
    bx, by = b1[0] - b0[0], b1[1] - b0[1]
    denom = ax * by - ay * bx
    if abs(denom) < 1e-8:
        return None
    dx, dy = b0[0] - a0[0], b0[1] - a0[1]
    s = (dx * by - dy * bx) / denom
    t = (dx * ay - dy * ax) / denom
    if 0.0 <= s <= 1.0 and 0.0 <= t <= 1.0:
        return t
    return None


def cut_curves_by_screen_line(context, p0_2d, p1_2d, *, keep_lower=True):
    """Slice every visible Angelo hair guide curve whose 2D screen projection crosses ``(p0_2d, p1_2d)``."""
    region, rv3d = context.region, context.region_data
    if region is None or rv3d is None:
        return 0
    cut_names = []
    for obj in list(context.scene.objects):
        if obj.type != 'CURVE' or not obj.get(GUIDE_TAG):
            continue
        pts = core.sample_curve_world(obj, samples_v=20)
        scr = [view3d_utils.location_3d_to_region_2d(region, rv3d, Vector(p)) for p in pts]
        hit_idx, hit_u = None, 0.0
        for i in range(len(pts) - 1):
            if scr[i] is None or scr[i + 1] is None:
                continue
            t = _seg_intersect_2d(p0_2d, p1_2d, (scr[i].x, scr[i].y), (scr[i + 1].x, scr[i + 1].y))
            if t is not None:
                hit_idx, hit_u = i, t
                break
        if hit_idx is None:
            continue
        mid = tuple(pts[hit_idx][a] + (pts[hit_idx + 1][a] - pts[hit_idx][a]) * hit_u for a in range(3))
        upper = pts[:hit_idx + 1] + [mid]
        lower = [mid] + pts[hit_idx + 1:]
        curve_ops.rewrite_curve_points(obj, upper)
        cut_names.append(obj.name)
        if keep_lower and len(lower) >= 2:
            col = hops._home_collection(context, obj)
            nm = hops._unique_name(bpy.data.objects, f'{obj.name[:55]}_Cut')
            c2, _s = core.create_guide_curve(nm, lower, weld_radius=0.0)
            col.objects.link(c2)
    if cut_names:
        curve_ops.rebuild_referencing_walls(context.scene, cut_names)
    return len(cut_names)


def apply_viewport_curve_brush(context, stroke_3d, *, radius=0.08, island_mask=True, scalp=None):
    """Apply Nyanneco-style shape-preserving Curve Brush to the active hair wall (with island auto-mask)."""
    target = context.active_object
    if target is None or target.type != 'MESH' or not target.get(WALL_TAG):
        walls = [o for o in context.scene.objects if o.type == 'MESH' and o.get(WALL_TAG)]
        if not walls or not stroke_3d:
            return None
        probe = Vector(stroke_3d[0])
        target = min(walls, key=lambda w: min((w.matrix_world @ v.co - probe).length for v in w.data.vertices))
    bvh = core.build_world_bvh(scalp) if scalp is not None else None
    ref_c = core.head_world_center(scalp) if scalp is not None else None
    return mbrush.apply_mesh_brush_to_object(
        target, 'CURVE_BRUSH', stroke_pts=stroke_3d, radius=radius, strength=0.90,
        island_mask=island_mask, collider_bvh=bvh, offset_m=0.0025, ref_center=ref_c,
    )


def apply_viewport_brush_step(
    context, center_3d, delta_3d, *, radius_m=0.045, mode='MOVE', island_mask=True, scalp=None,
):
    """Sculpt either hair guide curves (Anchor Brush) or active hair mesh walls in one interactive drag step."""
    ref_c = core.head_world_center(scalp) if scalp is not None else center_3d
    moved_curves = []
    for obj in context.scene.objects:
        if obj.type == 'CURVE' and obj.get(GUIDE_TAG):
            pts = core.sample_curve_world(obj, samples_v=16)
            if any(math.dist(p, center_3d) < radius_m for p in pts):
                new_pts = hbranch.sculpt_polyline_brush(
                    pts, center_3d, radius_m, mode=mode, delta=delta_3d, strength=0.65, ref_center=ref_c,
                )
                curve_ops.rewrite_curve_points(obj, new_pts)
                moved_curves.append(obj.name)
    if moved_curves:
        curve_ops.rebuild_referencing_walls(context.scene, moved_curves)
        return len(moved_curves)
    target = context.active_object
    if target is not None and target.type == 'MESH' and target.get(WALL_TAG):
        m_mode = 'RELAX' if mode == 'SMOOTH' else 'SHAPE_GRAB'
        bvh = core.build_world_bvh(scalp) if scalp is not None else None
        res = mbrush.apply_mesh_brush_to_object(
            target, m_mode, center=center_3d, radius=radius_m, delta=delta_3d,
            strength=0.65, island_mask=island_mask, collider_bvh=bvh, ref_center=ref_c,
        )
        return res['moved_verts']
    return 0


def apply_loop_guide_z(scene, z_val):
    """Insert horizontal loop-guide Z height into every live hair wall in ``scene`` and rebuild."""
    z = round(float(z_val), 4)
    updated = 0
    for obj in scene.objects:
        if obj.type != 'MESH' or not obj.get(WALL_TAG):
            continue
        rec = hlive.read_live_recipe(obj)
        if rec is None or not rec.get('live'):
            continue
        params = dict(rec.get('params') or {})
        zs = [float(v) for v in params.get('loop_guide_zs', ())]
        if not any(abs(v - z) < 0.004 for v in zs):
            zs.append(z)
        params['loop_guide_zs'] = sorted(zs, reverse=True)[:16]
        rec['params'] = params
        hlive.write_live_recipe(obj, rec)
        hlive.rebuild_live_wall(obj, scene=scene, force=True)
        updated += 1
    return updated


def execute_headless_draw(op, context):
    """Headless EXEC_DEFAULT path for ``angelo.stylized_hair_draw``."""
    if not op.points_json.strip():
        op.report({'ERROR'}, rpt_('Provide guide points or invoke in a 3D Viewport to draw'))
        return {'CANCELLED'}
    try:
        polylines = draw_mod.parse_headless_polylines(op.points_json)
    except RefusalError as error:
        op.report({'ERROR'}, str(error))
        return {'CANCELLED'}
    scene = context.scene
    scalp = draw_mod.find_scalp_in_scene(scene, getattr(context, 'active_object', None))
    depsgraph = context.evaluated_depsgraph_get() if scalp is not None else None
    scalp_bvh = core.build_world_bvh(scalp, depsgraph=depsgraph) if (scalp is not None and op.snap_scalp) else None
    ref_c = core.head_world_center(scalp, depsgraph=depsgraph) if scalp is not None else None
    col = scene_homes.home(scene, getattr(scalp, 'users_collection', ()) if scalp is not None else ())
    existing_objs, existing_lines = draw_mod.scene_guide_polylines(scene)
    created_curves, created_all, total_snaps = [], [], 0
    try:
        for line in polylines:
            c_obj, snaps = core.create_guide_curve(
                hops._unique_name(bpy.data.objects, 'HairGuide'), line, weld_curves=existing_lines,
                weld_radius=op.weld_radius, scalp_bvh=scalp_bvh,
                clearance_m=float(op.clearance_mm) * 0.001, ref_center=ref_c, snap_to_scalp=False)
            col.objects.link(c_obj)
            created_curves.append(c_obj); created_all.append(c_obj)
            existing_lines.append(core.sample_curve_world(c_obj, samples_v=op.samples_v))
            total_snaps += len(snaps)
        wall_name = ''
        if op.bridge_after or op.thicken_after:
            all_curves = existing_objs + created_curves if len(created_curves) < 2 else created_curves
            if len(all_curves) < 2:
                raise RefusalError('Bridging a hair wall requires at least 2 guide curves', code='VALIDATION')
            sampled = [core.sample_curve_world(c, samples_v=op.samples_v) for c in all_curves]
            wall_obj, _info = core.build_wall_object(
                hops._unique_name(bpy.data.objects, 'StylizedHairWall'), sampled, samples_v=op.samples_v,
                weld_radius=op.weld_radius, scalp_bvh=scalp_bvh,
                clearance_m=float(op.clearance_mm) * 0.001, extrude_thickness=0.0,
                profile=op.profile, ref_center=ref_c)
            if scalp is not None:
                wall_obj[SCALP_REF_PROP] = scalp.name
            col.objects.link(wall_obj); created_all.append(wall_obj)
            if op.thicken_after:
                core.extrude_wall_object(
                    wall_obj, thickness=op.thickness, profile=op.profile,
                    scalp_bvh=scalp_bvh, clearance_m=float(op.clearance_mm) * 0.001, ref_center=ref_c)
            wall_name = wall_obj.name; hops._select_exclusive(context, wall_obj)
    except (RefusalError, ValueError, RuntimeError) as error:
        draw_mod.remove_created_objects(created_all); op.report({'ERROR'}, str(error)); return {'CANCELLED'}
    hops._set_result({'action': 'draw', 'curves': [c.name for c in created_curves], 'snaps': total_snaps, 'wall': wall_name})
    op.report({'INFO'}, rpt_('Created stylized hair guides'))
    return {'FINISHED'}


def thicken_wall_modal(op, context):
    """Modal hotkey E handler: extrude thickness onto the active or last bridged hair wall."""
    scene = context.scene
    wall = scene.objects.get(op._last_wall) if op._last_wall else None
    if wall is None:
        active = getattr(context, 'active_object', None)
        if active is not None and active.type == 'MESH' and active.get(WALL_TAG):
            wall = active
    if wall is None:
        op.report({'WARNING'}, rpt_('Bridge or select a hair wall before pressing E'))
        return
    ref_name = wall.get(SCALP_REF_PROP, '')
    scalp = (scene.objects.get(ref_name) if ref_name else None) or op._session_scalp(context)
    depsgraph = context.evaluated_depsgraph_get() if (scalp is not None and scalp != wall) else None
    bvh = core.build_world_bvh(scalp, depsgraph=depsgraph) if depsgraph is not None else None
    ref_c = core.head_world_center(scalp, depsgraph=depsgraph) if depsgraph is not None else None
    try:
        core.extrude_wall_object(
            wall, thickness=op.thickness, profile=op.profile,
            scalp_bvh=bvh, clearance_m=float(op.clearance_mm) * 0.001, ref_center=ref_c)
        bpy.ops.ed.undo_push(message='Thicken Hair Wall')   # i18n: undo history entry, named in English
        op.report({'INFO'}, rpt_('Thickened hair wall {name}', name=wall.name))
    except RefusalError as error:
        op.report({'WARNING'}, str(error))


def make_braid_modal(op, context):
    """Modal hotkey B handler: generate a link-based quad braid along the latest guide curve."""
    scene = context.scene
    source = op._unbridged_names or op._guide_names
    curves = [scene.objects[n] for n in source if n in scene.objects and scene.objects[n].type == 'CURVE']
    if not curves:
        op.report({'WARNING'}, rpt_('Draw a guide curve before pressing B'))
        return
    scalp = op._session_scalp(context)
    depsgraph = context.evaluated_depsgraph_get() if scalp is not None else None
    col = scene_homes.home(scene, getattr(curves[-1], 'users_collection', ()))
    try:
        spine = core.sample_curve_world(curves[-1], samples_v=28)
        braid_obj, _info = core.build_braid_object(
            hops._unique_name(bpy.data.objects, 'StylizedHairBraid'), spine, profile=op.profile,
            scalp_bvh=core.build_world_bvh(scalp, depsgraph=depsgraph) if scalp is not None else None,
            ref_center=core.head_world_center(scalp, depsgraph=depsgraph) if scalp is not None else None)
        if scalp is not None:
            braid_obj[SCALP_REF_PROP] = scalp.name
        col.objects.link(braid_obj)
        hops._select_exclusive(context, braid_obj)
        bpy.ops.ed.undo_push(message='Generate Hair Braid')   # i18n: undo history entry, named in English
        op.report({'INFO'}, rpt_('Generated stylized hair braid {name}', name=braid_obj.name))
    except RefusalError as error:
        op.report({'WARNING'}, str(error))
