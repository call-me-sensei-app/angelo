# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 staged kernels for ``object_place_on_surface`` and ``object_arrange``."""

import math

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

from . import action_batch as _batch, batch_spec, mesh_transform, mesh_buffers
from .action_budget import _update_stage
from .action_context import _check_counts, _mesh, _readback
from .action_object_management import _extras, _membership
from .action_placement_spec import (
    arrange_angles_deg, arrange_copies, arrange_instance_count, arrange_moves_sources,
)
from .action_schema_types import MAX_EVALUATED_VERTICES, MAX_OPERATIONS, MAX_VERTICES
from .action_spatial import world_bounds
from .program_fields import remap_parent
from .program_names import copy_name_taken, current_name, occupied, rename_new_object
from .refusal_codes import RefusalError
from .validation_reader import deformed as _is_deformed

_AXIS_IDX = {'X': 0, 'Y': 1, 'Z': 2}
_UP_VECS = {
    'X': Vector((1.0, 0.0, 0.0)), 'Y': Vector((0.0, 1.0, 0.0)), 'Z': Vector((0.0, 0.0, 1.0)),
    '-X': Vector((-1.0, 0.0, 0.0)), '-Y': Vector((0.0, -1.0, 0.0)), '-Z': Vector((0.0, 0.0, -1.0)),
}
_RING_BASIS = {
    'Z': (Vector((1.0, 0.0, 0.0)), Vector((0.0, 1.0, 0.0)), Vector((0.0, 0.0, 1.0))),
    'Y': (Vector((0.0, 0.0, 1.0)), Vector((1.0, 0.0, 0.0)), Vector((0.0, 1.0, 0.0))),
    'X': (Vector((0.0, 1.0, 0.0)), Vector((0.0, 0.0, 1.0)), Vector((1.0, 0.0, 0.0))),
}


def _ortho_frame(d_hat):
    ref = Vector((0.0, 0.0, 1.0)) if abs(d_hat.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    t1 = ref.cross(d_hat).normalized()
    return t1, d_hat.cross(t1).normalized()


def _world_points(obj, depsgraph):
    """Evaluated world vertices (or bound_box/origin fallback) as float64 (N, 3)."""
    if obj.type == 'MESH' and obj.data is not None:
        eval_obj, mesh = None, obj.data
        try:
            if _is_deformed(obj) and depsgraph is not None:
                eval_obj = obj.evaluated_get(depsgraph)
                mat, mesh = np.asarray(eval_obj.matrix_world, dtype=np.float64), eval_obj.to_mesh()
            else:
                mat = np.asarray(obj.matrix_world, dtype=np.float64)
            if mesh is not None and len(mesh.vertices) > 0:
                nv = len(mesh.vertices)
                if nv > MAX_VERTICES:
                    raise RefusalError('Target mesh exceeds vertex limit for surface placement', code='LIMIT_EXCEEDED')
                buf = np.empty(nv * 3, dtype=np.float32)
                mesh_buffers.read_positions(mesh, buf)
                pts = buf.reshape(-1, 3).astype(np.float64) @ mat[:3, :3].T + mat[:3, 3]
                if not np.isfinite(pts).all():
                    raise RefusalError('Target mesh has non-finite world coordinates', code='VALIDATION')
                return pts
        finally:
            if eval_obj is not None:
                eval_obj.to_mesh_clear()
    mat = np.asarray(obj.matrix_world, dtype=np.float64)
    corners = getattr(obj, 'bound_box', None)
    if corners:
        pts = np.asarray([tuple(c) for c in corners], dtype=np.float64) @ mat[:3, :3].T + mat[:3, 3]
        if np.isfinite(pts).all():
            return pts
    return np.asarray([mat[:3, 3]], dtype=np.float64)


def _surface_bvh(surface_obj, depsgraph):
    if surface_obj.type != 'MESH' or surface_obj.data is None:
        raise RefusalError('object_place_on_surface surface must be a MESH object', code='VALIDATION')
    eval_surface = surface_obj.evaluated_get(depsgraph)
    if mesh_transform.collapsed(eval_surface):
        raise RefusalError('object_place_on_surface surface has a collapsed or zero scale', code='VALIDATION')
    try:
        m_world = eval_surface.matrix_world.copy()
        m_inv = mesh_transform.inverse(m_world)
    except mesh_transform.SingularTransform as error:
        raise RefusalError('object_place_on_surface surface has a singular world transform', code='VALIDATION') from error
    return BVHTree.FromObject(eval_surface, depsgraph), m_world, m_inv, m_inv.transposed().to_3x3()


def _raycast_world(bvh, m_world, m_inv, n_mat, origin_w, d_hat):
    dir_l = m_inv.to_3x3() @ d_hat
    if dir_l.length < 1e-12:
        return None
    dir_l.normalize()
    loc_l, norm_l, _idx, _dist = bvh.ray_cast(m_inv @ origin_w, dir_l)
    if loc_l is None:
        return None
    hit_w = m_world @ loc_l
    norm_w = (n_mat @ norm_l).normalized()
    if norm_w.dot(d_hat) > 0.0:
        norm_w = -norm_w
    return hit_w, norm_w, hit_w.dot(d_hat)


def _sample_rays(pts, t1, t2, d_hat, contact_mode, ray_start_offset):
    us = pts @ np.asarray((t1.x, t1.y, t1.z), dtype=np.float64)
    vs = pts @ np.asarray((t2.x, t2.y, t2.z), dtype=np.float64)
    ss = pts @ np.asarray((d_hat.x, d_hat.y, d_hat.z), dtype=np.float64)
    u_min, u_max, v_min, v_max = float(us.min()), float(us.max()), float(vs.min()), float(vs.max())
    uvs = [(0.5 * (u_min + u_max), 0.5 * (v_min + v_max))]
    if contact_mode != 'CENTER' and (u_max - u_min > 1e-6 or v_max - v_min > 1e-6):
        uvs.extend([(u_min, v_min), (u_max, v_min), (u_min, v_max), (u_max, v_max)])
    return uvs, float(ss.min()) - float(ray_start_offset)


def _apply_world_delta_rot(obj, dq):
    if obj.parent is None and not len(getattr(obj, 'constraints', ())):
        cur_q = obj.rotation_quaternion.copy() if obj.rotation_mode == 'QUATERNION' else obj.rotation_euler.to_quaternion()
        obj.rotation_mode = 'XYZ'
        obj.rotation_euler = (dq @ cur_q).normalized().to_euler('XYZ')
        return
    try:
        eff_parent = obj.matrix_world @ obj.matrix_basis.inverted()
        loc, rot_q, scale = obj.matrix_world.decompose()
        new_basis = eff_parent.inverted() @ Matrix.LocRotScale(loc, (dq @ rot_q).normalized(), scale)
    except ValueError as error:
        raise RefusalError('object_place_on_surface cannot rotate through a singular parent frame',
                           code='VALIDATION') from error
    _batch._place(obj, new_basis)


def _apply_world_delta_loc(obj, delta_vec):
    if obj.parent is None and not len(getattr(obj, 'constraints', ())):
        cand = obj.location + delta_vec
    else:
        try:
            eff_parent = obj.matrix_world @ obj.matrix_basis.inverted()
            cand = obj.location + (eff_parent.to_3x3().inverted() @ delta_vec)
        except ValueError as error:
            raise RefusalError('object_place_on_surface cannot move through a singular parent frame',
                               code='VALIDATION') from error
    if any(not math.isfinite(v) or abs(v) > 100000.0 for v in cand):
        raise RefusalError('object_place_on_surface resulting location exceeds finite bounds', code='VALIDATION')
    obj.location = cand


def apply_object_place_on_surface(context, obj, operation):
    """Staged BVH raycast drop/lift/wall-mount kernel for ``object_place_on_surface``."""
    params = operation['parameters']
    surface_obj = context.resolve(params['surface'])
    if surface_obj == obj:
        raise RefusalError('object_place_on_surface surface resolves to the target itself', code='VALIDATION')

    _update_stage(context)
    depsgraph = context.view_layer.depsgraph
    bvh, m_world, m_inv, n_mat = _surface_bvh(surface_obj, depsgraph)

    d_hat = Vector(params['direction']).normalized()
    t1, t2 = _ortho_frame(d_hat)
    contact_mode, offset, ray_start_offset = params['contact_mode'], float(params['offset']), float(params['ray_start_offset'])

    prev = (obj.location.copy(), obj.rotation_mode, obj.rotation_euler.copy(),
            obj.rotation_quaternion.copy(), obj.scale.copy())
    old_world_pos = obj.matrix_world.translation.copy()

    def _cast_all(pts):
        uvs, s_start = _sample_rays(pts, t1, t2, d_hat, contact_mode, ray_start_offset)
        out = []
        for u, v in uvs:
            hit = _raycast_world(bvh, m_world, m_inv, n_mat, t1 * u + t2 * v + d_hat * s_start, d_hat)
            if hit is not None:
                out.append((u, v, hit[0], hit[1], hit[2]))
        return out

    try:
        pts = _world_points(obj, depsgraph)
        hits = _cast_all(pts)
        if not hits:
            raise RefusalError(
                'object_place_on_surface NO_SURFACE_HIT: ray cast from target along direction missed surface',
                code='VALIDATION',
            )
        avg_norm = sum((h[3] for h in hits), Vector((0.0, 0.0, 0.0)))
        avg_norm = avg_norm.normalized() if avg_norm.length > 1e-8 else hits[0][3]

        n_eff = -d_hat
        if params['align_normal'] and float(params['normal_blend']) > 1e-6:
            cur_up = (obj.matrix_world.decompose()[1] @ _UP_VECS[params['up_axis']]).normalized()
            _apply_world_delta_rot(obj, Quaternion().slerp(cur_up.rotation_difference(avg_norm), float(params['normal_blend'])))
            _update_stage(context)
            pts = _world_points(obj, context.view_layer.depsgraph)
            hits = _cast_all(pts) or hits
            aligned_up = (obj.matrix_world.decompose()[1] @ _UP_VECS[params['up_axis']]).normalized()
            if aligned_up.dot(d_hat) < -0.05:
                n_eff = aligned_up

        h_min = float((pts @ np.asarray((n_eff.x, n_eff.y, n_eff.z), dtype=np.float64)).min())
        denom, t1_n, t2_n = float(d_hat.dot(n_eff)), float(t1.dot(n_eff)), float(t2.dot(n_eff))
        shifts = [hit_s - ((h_min - u * t1_n - v * t2_n) / denom) - offset for u, v, _hp, _hn, hit_s in hits]

        if contact_mode == 'MIN_FOOTPRINT':
            chosen_idx = max(range(len(shifts)), key=shifts.__getitem__)
        elif contact_mode == 'MAX_FOOTPRINT':
            chosen_idx = min(range(len(shifts)), key=shifts.__getitem__)
        else:
            chosen_idx = 0
        chosen_shift = (sum(shifts) / len(shifts)) if contact_mode == 'AVERAGE' else shifts[chosen_idx]
        footprint_gap = max(0.0, max(shifts) - chosen_shift)

        _apply_world_delta_loc(obj, d_hat * chosen_shift)
        _update_stage(context)
        moved_distance = (obj.matrix_world.translation - old_world_pos).length
        rep_point, rep_norm = hits[chosen_idx][2], (avg_norm if params['align_normal'] else hits[chosen_idx][3])
    except Exception:
        obj.location, obj.rotation_mode, obj.rotation_euler, obj.rotation_quaternion, obj.scale = prev
        _update_stage(context)
        raise

    return _readback(
        obj, operation,
        hit_point=[round(float(v), 6) for v in rep_point],
        hit_normal=[round(float(v), 6) for v in rep_norm],
        moved_distance=round(float(moved_distance), 6),
        footprint_gap=round(float(footprint_gap), 6),
        hits=len(hits),
        location=[float(v) for v in obj.location],
        rotation=[float(v) for v in obj.rotation_euler],
    )


def _prepare_copies(context, params, sources, total):
    created = (total - 1) * len(sources)
    made = context.extras.get(_batch.COPIES, 0) + created
    if made > batch_spec.MAX_PROGRAM_COPIES:
        raise RefusalError(f'object_arrange PROGRAM_TOO_LARGE: {made} copies exceed limit {batch_spec.MAX_PROGRAM_COPIES}',
                           code='LIMIT_EXCEEDED')
    if _batch._evaluated(context, sources) * (total - 1) > MAX_OPERATIONS * MAX_EVALUATED_VERTICES:
        raise RefusalError('object_arrange EVALUATED_TOO_LARGE: copies exceed staged vertex budget', code='LIMIT_EXCEEDED')
    serial = context.extras.get(_batch.SERIAL, 0) + 1
    logical = [_batch._logical_name(context, ref, obj) for ref, obj in zip(params['sources'], sources)]
    numbering = batch_spec.unit_names(logical, total, copy_name_taken(context.extras, bpy.data.objects.get))
    names, aliases = [wanted for wanted, _ in numbering], []
    for part, ref in enumerate(params['sources']):
        taken = next((n for n in names[part] if len(n) > 63 or occupied(context.extras, n, bpy.data.objects.get)), None)
        if taken is not None:
            raise RefusalError(f'object_arrange NAME_TAKEN: copy name {taken[:64]!r} is taken or too long', code='VALIDATION')
        aliases.append(batch_spec.copy_aliases(ref, serial, part, total))
    if any(a in context.aliases for row in aliases for a in row):
        raise RefusalError('object_arrange ALIAS_TAKEN: a copy alias is already defined in this program', code='VALIDATION')
    return serial, made, logical, numbering, names, aliases


def _mirror_matrix(ax, plane_c):
    r_w = Matrix.Identity(4)
    r_w[ax][ax], r_w[ax][3] = -1.0, 2.0 * plane_c
    return r_w


def _mirror_merge(context, operation, sources, ax, plane_c):
    """Join true geometry-mirrored half directly into each source mesh and weld centerline."""
    writes, merged_info, r_w = {}, [], _mirror_matrix(ax, plane_c)
    for ref, src in zip(operation['parameters']['sources'], sources):
        if src.type != 'MESH' or src.data is None:
            raise RefusalError('object_arrange MIRROR_GEOMETRY requires MESH sources', code='VALIDATION')
        mesh = _mesh(context, src, topology=True)
        if mesh_transform.collapsed(src):
            raise RefusalError('object_arrange MIRROR_GEOMETRY source has a collapsed or zero scale', code='VALIDATION')
        m_w = src.matrix_world.copy()
        try:
            t_local = mesh_transform.inverse(m_w) @ r_w @ m_w
        except mesh_transform.SingularTransform as error:
            raise RefusalError('object_arrange MIRROR_GEOMETRY source has a singular transform', code='VALIDATION') from error
        if len(mesh.vertices) * 2 > MAX_VERTICES:
            raise RefusalError('object_arrange MIRROR_GEOMETRY merge exceeds native vertex limit', code='LIMIT_EXCEEDED')
        temp_mesh = mesh.copy()
        try:
            mesh_transform.bake(temp_mesh, t_local)
            bm = bmesh.new()
            try:
                bm.from_mesh(mesh)
                bm.from_mesh(temp_mesh)
                tol = 1e-4
                plane_faces = [f for f in bm.faces if all(abs((m_w @ v.co)[ax] - plane_c) <= tol for v in f.verts)]
                if plane_faces:
                    bmesh.ops.delete(bm, geom=plane_faces, context='FACES_ONLY')
                center_verts = [v for v in bm.verts if abs((m_w @ v.co)[ax] - plane_c) <= tol]
                if len(center_verts) >= 2:
                    bmesh.ops.remove_doubles(bm, verts=center_verts, dist=tol)
                bm.normal_update()
                _check_counts(len(bm.verts), len(bm.edges), len(bm.faces))
                bm.to_mesh(mesh)
                mesh.update()
            finally:
                bm.free()
        finally:
            bpy.data.meshes.remove(temp_mesh)
        context.topology_versions[src] = context.topology_versions.get(src, 0) + 1
        if not ref.startswith('$'):
            writes[ref] = ['object', 'mesh']
        merged_info.append({'source': current_name(context.extras, ref, src)[:64],
                            'vertices': len(mesh.vertices), 'faces': len(mesh.polygons)})
    result = {'kind': 'object_arrange', 'target': None, 'mode': 'MIRROR_GEOMETRY',
              'merged': True, 'instances': 1, 'created': 0, 'parts': merged_info}
    if writes:
        result['writes'] = writes
    return result


def _mirror_copy(context, operation, sources, ax, plane_c):
    """Create asymmetric geometry-mirrored copies with positive [1,1,1] scale and outward normals."""
    params = operation['parameters']
    for src in sources:
        if src.type != 'MESH' or src.data is None:
            raise RefusalError('object_arrange MIRROR_GEOMETRY requires MESH sources', code='VALIDATION')
        if mesh_transform.collapsed(src):
            raise RefusalError('object_arrange MIRROR_GEOMETRY source has a collapsed or zero scale', code='VALIDATION')
    serial, made, logical, _num, names, aliases = _prepare_copies(context, params, sources, 2)
    r_w = _mirror_matrix(ax, plane_c)
    sources_map, memberships = _extras(context, 'duplicate_sources', {}), _extras(context, 'memberships', {})
    members = [list(_membership(context, ref)) for ref in params['sources']]
    placed = _batch._copy_batch(context, sources, 1, False, planned=[names[p][0] for p in range(len(sources))])[0]
    for part, (src, copy_obj) in enumerate(zip(sources, placed)):
        wanted, ref, alias = names[part][0], params['sources'][part], aliases[part][0]
        if rename_new_object(context, copy_obj, wanted, alias, bpy.data.objects.get, requested=False) != wanted:
            raise RefusalError('object_arrange NAME_TAKEN: another object is named ' + repr(wanted[:64]), code='VALIDATION')
        m_src_w = src.matrix_world.copy()
        dst_origin = r_w @ m_src_w.translation
        mesh_transform.bake(copy_obj.data, Matrix.Translation(dst_origin).inverted() @ r_w @ m_src_w)
        copy_obj.parent, copy_obj.matrix_parent_inverse = None, Matrix.Identity(4)
        copy_obj.rotation_mode = 'XYZ'
        copy_obj.location, copy_obj.rotation_euler, copy_obj.scale = dst_origin, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
        context.add_copy(copy_obj, alias)
        sources_map[alias], memberships[alias] = ref, list(members[part])
    context.extras[_batch.SERIAL], context.extras[_batch.COPIES] = serial, made
    return {
        'kind': 'object_arrange', 'target': None, 'mode': 'MIRROR_GEOMETRY',
        'merged': False, 'instances': 2, 'created': len(sources), 'linked': False,
        'parts': [{'source': logical[p][:64], 'copies': 1, 'first': names[p][0],
                   'last': names[p][0], 'first_alias': aliases[p][0]} for p in range(len(sources))],
    }


def _arrange_ring_arc_stack(context, operation, sources, parents):
    params, mode = operation['parameters'], operation['parameters']['mode']
    total = arrange_instance_count(params)
    serial, made, logical, numbering, names, aliases = _prepare_copies(context, params, sources, total)
    matrices, frames, _above = _batch._unit_matrices(sources, parents)
    anchor, ax, transforms = matrices[0].to_translation(), _AXIS_IDX[params['axis']], []

    if mode in ('RING', 'ARC'):
        u_hat, v_hat, a_hat = _RING_BASIS[params['axis']]
        center = Vector(params['center'])
        r_vec = anchor - center
        h = r_vec.dot(a_hat)
        rad_vec = r_vec - a_hat * h
        r0 = rad_vec.length
        if params['radius'] is None and r0 < 1e-6:
            raise RefusalError(f'object_arrange {mode}: source lies on rotation axis with radius=null', code='VALIDATION')
        radius = float(params['radius']) if params['radius'] is not None else r0
        theta0 = math.atan2(rad_vec.dot(v_hat), rad_vec.dot(u_hat)) if r0 >= 1e-6 else 0.0
        angles = arrange_angles_deg(mode, total, params['start_angle_deg'], params['sweep_angle_deg'])
        orient_off = {'KEEP': None, 'OUTWARD': 0.0, 'INWARD': math.pi, 'TANGENT': 0.5 * math.pi}[params['orient']]
        for deg in angles:
            rel = math.radians(deg)
            th = rel if params['radius'] is not None else (theta0 + rel)
            pos = center + a_hat * h + (u_hat * math.cos(th) + v_hat * math.sin(th)) * radius
            rot_ang = 0.0 if orient_off is None else ((th if params['radius'] is not None else rel) + orient_off)
            transforms.append(Matrix.Translation(pos) @ Matrix.Rotation(rot_ang, 4, a_hat) @ Matrix.Translation(-anchor))
    else:  # STACK
        depsgraph = context.view_layer.depsgraph
        bmin, bmax = [math.inf] * 3, [-math.inf] * 3
        for obj in sources:
            lo, hi = world_bounds(obj, depsgraph, require_geometry=True)
            bmin, bmax = [min(a, b) for a, b in zip(bmin, lo)], [max(a, b) for a, b in zip(bmax, hi)]
        step = (bmax[ax] - bmin[ax]) + float(params['gap'])
        if abs(step) < 1e-6:
            raise RefusalError('object_arrange STACK step (span + gap) must be nonzero', code='VALIDATION')
        for index in range(total):
            delta = Vector((0.0, 0.0, 0.0))
            delta[ax] = step * index
            transforms.append(Matrix.Translation(delta))

    moves_src, writes = arrange_moves_sources(params), {}
    sources_map, linked_map = _extras(context, 'duplicate_sources', {}), _extras(context, 'linked_duplicates', {})
    memberships = _extras(context, 'memberships', {})
    members = [list(_membership(context, ref)) for ref in params['sources']]
    low, high = list(anchor), list(anchor)

    planned_names = [names[p][i] for i in range(total - 1) for p in range(len(sources))]
    copies = _batch._copy_batch(context, sources, total - 1, params['linked'], planned=planned_names)
    for index, xform in enumerate(transforms):
        if index:
            placed = copies[index - 1]
            for part, copy_obj in enumerate(placed):
                wanted, alias = names[part][index - 1], aliases[part][index - 1]
                if rename_new_object(context, copy_obj, wanted, alias, bpy.data.objects.get, requested=False) != wanted:
                    raise RefusalError('object_arrange NAME_TAKEN: another object is named ' + repr(wanted[:64]), code='VALIDATION')
                if parents[part] is not None:
                    remap_parent(copy_obj, placed[parents[part]])
        else:
            placed = sources
        world = [xform @ m for m in matrices]
        if index or moves_src:
            for part, obj in enumerate(placed):
                frame = frames[part] if parents[part] is None else world[parents[part]] @ sources[part].matrix_parent_inverse
                _batch._place(obj, frame.inverted() @ world[part])
        pos = world[0].to_translation()
        low, high = [min(a, b) for a, b in zip(low, pos)], [max(a, b) for a, b in zip(high, pos)]
        if index:
            for part, copy_obj in enumerate(placed):
                ref, alias = params['sources'][part], aliases[part][index - 1]
                context.add_copy(copy_obj, alias)
                sources_map[alias], memberships[alias] = ref, list(members[part])
                if params['linked']:
                    linked_map[alias] = ref
        elif moves_src:
            writes.update({ref: ['object', 'transforms'] for ref in params['sources'] if not ref.startswith('$')})

    context.extras[_batch.SERIAL], context.extras[_batch.COPIES] = serial, made
    result = {
        'kind': 'object_arrange', 'target': None, 'mode': mode,
        'instances': total, 'created': arrange_copies(params), 'linked': bool(params['linked']),
        'parts': [dict({'source': logical[p][:64], 'copies': total - 1, 'first': names[p][0],
                        'last': names[p][-1], 'first_alias': aliases[p][0]},
                       **({'stride': numbering[p][1]} if numbering[p][1] > 1 else {})) for p in range(len(sources))],
        'bounds': [[round(v, 6) for v in low], [round(v, 6) for v in high]],
    }
    if writes:
        result['writes'] = writes
    return result


def apply_object_arrange(context, operation):
    """Staged kernel for ``object_arrange`` (MIRROR_GEOMETRY, RING, ARC, STACK)."""
    params = operation['parameters']
    sources, parents = _batch._unit(context, params)
    _update_stage(context)
    if params['mode'] == 'MIRROR_GEOMETRY':
        ax = _AXIS_IDX[params['axis']]
        plane_c = (float(context.resolve(params['pivot_object']).matrix_world.translation[ax])
                   if params['pivot_object'] is not None else float(params['plane_coord']))
        if params['merge_into_target']:
            return _mirror_merge(context, operation, sources, ax, plane_c)
        return _mirror_copy(context, operation, sources, ax, plane_c)
    return _arrange_ring_arc_stack(context, operation, sources, parents)
