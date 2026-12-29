# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive Live Curve↔Mesh sync, Live X-Mirror symmetry, and Crown Parting tracking.

Follows Angelo's strict edit-tool safety contract:
- ``_mark_live_dirty`` (``depsgraph_update_post``) NEVER mutates ``bpy.data``; it only marks
  affected live walls dirty and schedules a one-shot ``edit_tool_hold.guarded`` rebuild timer.
- Rebuilds update mesh data in-place so existing materials, outline modifiers, vertex groups,
  and collections stay intact while the artist edits curve control points or modifier extras.
"""

import json

import bpy
from bpy.app.handlers import persistent
from mathutils import Vector

from . import (
    hair_sculpt_branch_math as hbranch,
    hair_sculpt_core as core,
    hair_sculpt_extrude as extrude,
    hair_sculpt_profiles as hprof,
    scene_homes,
)
from .hair_sculpt_spec import LIVE_META_PROP, SCALP_REF_PROP, WALL_META_PROP, WALL_TAG
from .refusal_codes import RefusalError

_DIRTY_WALLS = set()   # (scene_name, wall_name)
_TIMER = None
_REBUILDING = False


def read_live_recipe(obj):
    """Return the parsed live-wall recipe dict stored on ``obj``, or ``None``."""
    if obj is None or obj.type != 'MESH':
        return None
    raw = obj.get(LIVE_META_PROP)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (ValueError, TypeError):
        return None


def write_live_recipe(obj, recipe):
    """Store a JSON-serializable live hair-wall recipe on ``obj``."""
    obj[LIVE_META_PROP] = json.dumps(recipe, sort_keys=True)


def is_wall_live(obj):
    rec = read_live_recipe(obj)
    return bool(rec and rec.get('live'))


def attach_live_recipe(
    wall_obj, curve_names, *, scalp_name='', collision_names=(), parting_name='',
    mirror_x=False, mirror_partner='', live=True, params=None,
):
    """Attach a non-destructive live rebuild recipe to ``wall_obj``."""
    rec = {
        'live': bool(live),
        'curve_names': [str(n) for n in curve_names],
        'scalp_name': str(scalp_name or ''),
        'collision_names': [str(n) for n in (collision_names or ())],
        'parting_name': str(parting_name or ''),
        'mirror_x': bool(mirror_x),
        'mirror_partner': str(mirror_partner or ''),
        'params': dict(params or {}),
    }
    write_live_recipe(wall_obj, rec)
    return rec


def set_wall_live_mode(wall_obj, live):
    """Toggle ``wall_obj`` between Live (curve-driven) and Baked (frozen mesh)."""
    rec = read_live_recipe(wall_obj)
    if rec is None:
        raise RefusalError(f'Hair wall {wall_obj.name!r} has no source curves for Live mode', code='VALIDATION')
    rec['live'] = bool(live)
    write_live_recipe(wall_obj, rec)
    return rec


def _resolve_scene_colliders(scene, scalp_name, collision_names, depsgraph=None):
    colliders, seen = [], set()
    scalp = scene.objects.get(scalp_name) if scalp_name else None
    if scalp is not None and scalp.type == 'MESH' and scalp.data is not None:
        colliders.append(scalp)
        seen.add(scalp.session_uid)
    for cname in collision_names or ():
        cobj = scene.objects.get(cname)
        if cobj is not None and cobj.type == 'MESH' and cobj.data is not None and cobj.session_uid not in seen:
            colliders.append(cobj)
            seen.add(cobj.session_uid)
    bvh = core.build_multi_world_bvh(colliders, depsgraph=depsgraph) if colliders else None
    wf = core.head_world_frame(scalp or (colliders[0] if colliders else None), depsgraph=depsgraph) if colliders else None
    return scalp, bvh, (wf['center'] if wf else None), (wf['radii'] if wf else None)


def _sample_recipe_curves(scene, rec, ref_center=None):
    params = rec.get('params') or {}
    samples_v = int(params.get('samples_v', 14))
    curves_world = []
    for cname in rec.get('curve_names') or ():
        cobj = scene.objects.get(cname)
        if cobj is None or cobj.type != 'CURVE':
            continue
        pts = core.sample_curve_world(cobj, samples_v=samples_v)
        curves_world.append(pts)
    if not curves_world:
        return []
    part_name = rec.get('parting_name') or ''
    if part_name:
        pobj = scene.objects.get(part_name)
        if pobj is not None and pobj.type == 'CURVE':
            part_pts = core.sample_curve_world(pobj, samples_v=16)
            curves_world = [
                hbranch.snap_curve_root_to_parting(c, part_pts, ref_center=ref_center) for c in curves_world
            ]
    return curves_world


def _replace_mesh_inplace(target_obj, built_obj):
    """Copy geometry, UVs, and custom split normals from ``built_obj`` into ``target_obj`` preserving materials/mods."""
    dst_mesh = target_obj.data
    src_mesh = built_obj.data
    if abs(target_obj.matrix_world.to_3x3().determinant()) < 1e-8:
        bpy.data.objects.remove(built_obj, do_unlink=True)
        if src_mesh.users == 0 and src_mesh.name in bpy.data.meshes:
            bpy.data.meshes.remove(src_mesh)
        return
    mw_inv = target_obj.matrix_world.inverted()
    src_verts = [tuple(mw_inv @ v.co) for v in src_mesh.vertices]
    src_faces = [tuple(p.vertices) for p in src_mesh.polygons]
    uv_layer = src_mesh.uv_layers.active
    src_uvs = []
    for poly in src_mesh.polygons:
        if uv_layer is not None:
            src_uvs.append(tuple(tuple(uv_layer.data[li].uv) for li in poly.loop_indices))
        else:
            src_uvs.append(tuple((0.0, 0.0) for _ in poly.loop_indices))

    saved_mats = list(dst_mesh.materials)
    core._populate_mesh_from_quads(dst_mesh, src_verts, src_faces, src_uvs)
    if src_mesh.has_custom_normals and hasattr(src_mesh, 'corner_normals') and len(src_mesh.corner_normals) == len(dst_mesh.loops):
        m3_inv_t = mw_inv.to_3x3()
        cns = []
        for cn in src_mesh.corner_normals:
            nv = m3_inv_t @ Vector(cn.vector)
            cns.append(tuple(nv.normalized()) if nv.length > 1e-6 else (0.0, 0.0, 1.0))
        dst_mesh.normals_split_custom_set(cns)
    dst_mesh.materials.clear()
    for m in saved_mats:
        dst_mesh.materials.append(m)
    dst_mesh.update()

    # Copy wall metadata while keeping LIVE_META_PROP intact.
    if WALL_META_PROP in built_obj:
        target_obj[WALL_META_PROP] = built_obj[WALL_META_PROP]
    # Clean up temporary built object & mesh datablock.
    bpy.data.objects.remove(built_obj, do_unlink=True)
    if src_mesh.users == 0 and src_mesh.name in bpy.data.meshes:
        bpy.data.meshes.remove(src_mesh)


def _sync_mirror_partner(scene, wall_obj, rec, curves_world, bvh, ref_center, head_radii):
    """Build or update the X-mirrored twin mesh for ``wall_obj``."""
    cx = float(ref_center[0]) if ref_center is not None else 0.0
    m_curves = hprof.mirror_curves_x(curves_world, center_x=cx)
    params = dict(rec.get('params') or {})
    if len(m_curves) == 1 and float(params.get('single_spine_width', 0.0)) > 1e-6:
        params['roll_deg'] = -float(params.get('roll_deg', 0.0))
    built_m, _info = core.build_wall_object(
        '_AngeloMirrorTmp', m_curves, scalp_bvh=bvh, ref_center=ref_center,
        crown_normal_radii=head_radii, **params,
    )
    partner_name = rec.get('mirror_partner') or ''
    partner = scene.objects.get(partner_name) if partner_name else None
    if partner is not None and partner.type == 'MESH' and partner.data is not None:
        _replace_mesh_inplace(partner, built_m)
    else:
        col = scene_homes.home(scene, getattr(wall_obj, 'users_collection', ()))
        new_name = extrude.unique_name(bpy.data.objects, f'{wall_obj.name[:54]}_Mirror')
        built_m.name = new_name
        built_m.data.name = new_name
        if wall_obj.get(SCALP_REF_PROP):
            built_m[SCALP_REF_PROP] = wall_obj[SCALP_REF_PROP]
        for m in wall_obj.data.materials:
            built_m.data.materials.append(m)
        col.objects.link(built_m)
        rec['mirror_partner'] = built_m.name
        write_live_recipe(wall_obj, rec)
        partner = built_m
    return partner


def rebuild_live_wall(wall_obj, scene=None, depsgraph=None, *, force=False):
    """Rebuild a live hair wall (and its X-mirror twin if enabled) from its source curves."""
    global _REBUILDING
    scene = scene or bpy.context.scene
    if scene is None or wall_obj is None or wall_obj.type != 'MESH' or wall_obj.data is None:
        return None
    rec = read_live_recipe(wall_obj)
    if rec is None or (not force and not rec.get('live')):
        return None
    if getattr(wall_obj, 'mode', 'OBJECT') != 'OBJECT' or getattr(wall_obj.data, 'is_editmode', False):
        return None

    scalp, bvh, ref_center, head_radii = _resolve_scene_colliders(
        scene, rec.get('scalp_name', ''), rec.get('collision_names', ()), depsgraph=depsgraph,
    )
    curves_world = _sample_recipe_curves(scene, rec, ref_center=ref_center)
    if not curves_world:
        return None
    params = dict(rec.get('params') or {})
    if len(curves_world) == 1 and float(params.get('single_spine_width', 0.0)) <= 1e-6 and float(params.get('split_end_v', 0.0)) <= 1e-6:
        return None

    _REBUILDING = True
    try:
        built, info = core.build_wall_object(
            '_AngeloLiveTmp', curves_world, scalp_bvh=bvh, ref_center=ref_center,
            crown_normal_radii=head_radii, **params,
        )
        _replace_mesh_inplace(wall_obj, built)
        partner_name = ''
        if rec.get('mirror_x'):
            partner = _sync_mirror_partner(scene, wall_obj, rec, curves_world, bvh, ref_center, head_radii)
            partner_name = partner.name if partner is not None else ''
        return {'object': wall_obj.name, 'mirror_partner': partner_name, **info}
    finally:
        _REBUILDING = False


def _referenced_live_walls(scene, updated_names):
    """Return names of live walls in ``scene`` whose source curves or parting curves are in ``updated_names``."""
    out = []
    for obj in scene.objects:
        if obj.type != 'MESH' or not obj.get(WALL_TAG):
            continue
        rec = read_live_recipe(obj)
        if not rec or not rec.get('live'):
            continue
        deps = set(rec.get('curve_names') or ())
        if rec.get('parting_name'):
            deps.add(rec['parting_name'])
        if deps & updated_names:
            out.append(obj.name)
    return out


def _flush_dirty_walls():
    global _TIMER
    _TIMER = None
    if _REBUILDING or not _DIRTY_WALLS:
        return None
    pending = list(_DIRTY_WALLS)
    _DIRTY_WALLS.clear()
    for scene_name, wall_name in pending:
        scene = bpy.data.scenes.get(scene_name)
        if scene is None:
            continue
        wall = scene.objects.get(wall_name)
        if wall is None:
            continue
        try:
            rebuild_live_wall(wall, scene=scene)
        except (RefusalError, ValueError, RuntimeError, ReferenceError):
            continue
    return None


def _schedule_flush():
    global _TIMER
    from . import edit_tool_hold
    if _TIMER is None or not bpy.app.timers.is_registered(_TIMER):
        _TIMER = edit_tool_hold.guarded(_flush_dirty_walls)
        bpy.app.timers.register(_TIMER, first_interval=0.05)


@persistent
def _mark_live_dirty(scene, depsgraph):
    """Flag-only depsgraph marker: NEVER mutates scene; schedules guarded timer when live hair curves move."""
    if _REBUILDING or scene is None or depsgraph is None:
        return
    curves = getattr(getattr(bpy, "data", None), "curves", None)
    if curves is not None and len(curves) == 0:
        return
    updated_curves = set()
    for upd in depsgraph.updates:
        orig = getattr(upd.id, 'original', upd.id)
        if orig is None:
            continue
        if isinstance(orig, bpy.types.Object) and orig.type == 'CURVE':
            updated_curves.add(orig.name)
        elif isinstance(orig, bpy.types.Curve):
            for obj in scene.objects:
                if obj.type == 'CURVE' and obj.data == orig:
                    updated_curves.add(obj.name)
    if not updated_curves:
        return
    hits = _referenced_live_walls(scene, updated_curves)
    if not hits:
        return
    for wname in hits:
        _DIRTY_WALLS.add((scene.name, wname))
    _schedule_flush()


@persistent
def _on_load_pre(*_args):
    clear_live_state()


def clear_live_state():
    """Discard queued rebuilds and unregister any pending live hair timer."""
    global _TIMER
    _DIRTY_WALLS.clear()
    if _TIMER is not None:
        try:
            if bpy.app.timers.is_registered(_TIMER):
                bpy.app.timers.unregister(_TIMER)
        except (ValueError, RuntimeError):
            pass
        _TIMER = None


def register():
    if _mark_live_dirty not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_mark_live_dirty)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    clear_live_state()
    if _mark_live_dirty in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_mark_live_dirty)
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
