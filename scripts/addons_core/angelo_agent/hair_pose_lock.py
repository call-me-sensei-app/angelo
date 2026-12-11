# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose Lock for Stylized Hair: exact per-vertex LBS rest<->posed mapping.

Locks/snapshots a character armature's posed bone transforms while authoring hair
curves/walls in posed viewport space, then maps authored hair vertices cleanly back
to rest-bind space via exact per-vertex linear-blend skinning (LBS) inverse matrices
and transfers normalized deform bone weights + ARMATURE modifier.
"""

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import hair_sculpt_math as hmath
from .hair_pose_lock_validate import (
    ALLOWED_PASSIVE_MODS,
    UNSUPPORTED_DEFORM_MODS,
    _mat4_from_mathutils,
    clear_pose_lock,
    compute_armature_bone_matrices,
    has_active_armature,
    has_deform_weights,
    is_already_bound,
    lock_pose,
    read_pose_lock,
    require_local_object,
    resolve_pose_lock_objects,
    validate_pose_lock_rig,
)
from .hair_sculpt_spec import POSE_BAKED_PROP
from .refusal_codes import RefusalError

__all__ = (
    'ALLOWED_PASSIVE_MODS', 'UNSUPPORTED_DEFORM_MODS', '_mat4_from_mathutils',
    'clear_pose_lock', 'compute_armature_bone_matrices', 'has_active_armature',
    'has_deform_weights', 'is_already_bound', 'lock_pose', 'read_pose_lock',
    'require_local_object', 'resolve_pose_lock_objects', 'validate_pose_lock_rig',
    'prepare_target_projection', 'plan_unpose_object', 'commit_unpose_plan', 'unpose_object_to_rest',
)


def _barycentric_on_tri(p, a, b, c):
    """Exact clamped barycentric weights (w0, w1, w2) of point ``p`` projected onto triangle (a, b, c)."""
    v0 = b - a
    v1 = c - a
    v2 = p - a
    d00 = v0.dot(v0)
    d01 = v0.dot(v1)
    d11 = v1.dot(v1)
    d20 = v2.dot(v0)
    d21 = v2.dot(v1)
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-12:
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = max(0.0, 1.0 - v - w)
    v = max(0.0, v)
    w = max(0.0, w)
    s = u + v + w
    if s <= 1e-12:
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    return (u / s, v / s, w / s)


def _extract_mesh_bone_weights(target_mesh, valid_bones):
    """Per-vertex normalized dict of ``{bone_name: weight}`` restricted to deform bones."""
    idx_to_bone = {vg.index: vg.name for vg in target_mesh.vertex_groups if vg.name in valid_bones}
    mesh = target_mesh.data
    vert_weights = []
    for vert in mesh.vertices:
        weights = {}
        for g in vert.groups:
            bname = idx_to_bone.get(g.group)
            if bname is not None and g.weight > 1e-7:
                weights[bname] = float(g.weight)
        total = sum(weights.values())
        if total > 1e-7:
            inv = 1.0 / total
            weights = {k: v * inv for k, v in weights.items()}
        vert_weights.append(weights)
    return vert_weights


def _target_rest_coords(target_mesh):
    """Evaluate active relative shape keys on ``target_mesh`` in local rest space."""
    mesh = target_mesh.data
    sk = mesh.shape_keys
    if sk is None or len(sk.key_blocks) <= 1:
        return [v.co.copy() for v in mesh.vertices]
    if getattr(target_mesh, 'show_only_shape_key', False) and target_mesh.active_shape_key is not None:
        active_kb = target_mesh.active_shape_key
        return [active_kb.data[i].co.copy() for i in range(len(mesh.vertices))]
    ref_kb = sk.reference_key or sk.key_blocks[0]
    coords = [ref_kb.data[i].co.copy() for i in range(len(mesh.vertices))]
    for kb in sk.key_blocks:
        if kb == ref_kb or kb.mute or abs(kb.value) <= 1e-7:
            continue
        rel = kb.relative_key or ref_kb
        val = float(kb.value)
        vg = target_mesh.vertex_groups.get(kb.vertex_group) if kb.vertex_group else None
        for i in range(len(coords)):
            w = val
            if vg is not None:
                try:
                    w *= float(vg.weight(i))
                except RuntimeError:
                    w = 0.0
            if w != 0.0:
                coords[i] = coords[i] + (kb.data[i].co - rel.data[i].co) * w
    return coords


_HEAD_BONE_TOKENS = ('head', 'neck', 'scalp', 'skull', 'cranium', 'hair', 'face', 'jaw')


def _is_head_bone_name(name):
    low = str(name).lower()
    return any(tok in low for tok in _HEAD_BONE_TOKENS)


def _filter_head_projection_tris(tris, vert_weights, bone_mats, *, bone_filter=None, restrict_to_head=True):
    """Restrict full-body Pose Lock projection to head/neck triangles so long hair never binds to arms/torso."""
    if bone_filter is not None:
        allowed = set(bone_filter) & set(bone_mats)
    elif restrict_to_head:
        head_bones = {bn for bn in bone_mats if _is_head_bone_name(bn)}
        non_head = set(bone_mats) - head_bones
        if not head_bones or not non_head:
            return tris, vert_weights
        allowed = head_bones
    else:
        return tris, vert_weights

    filtered_weights = []
    for wmap in vert_weights:
        sub = {bn: w for bn, w in wmap.items() if bn in allowed}
        total = sum(sub.values())
        if total > 1e-6:
            inv = 1.0 / total
            filtered_weights.append({bn: w * inv for bn, w in sub.items()})
        else:
            filtered_weights.append({})
    head_tris = [t for t in tris if any(filtered_weights[vi] for vi in t)]
    if not head_tris:
        return tris, vert_weights
    return head_tris, filtered_weights


def _build_posed_target_bvh(target_mesh, bone_mats, *, bone_filter=None, restrict_to_head=True):
    """Evaluate ``target_mesh`` triangles in posed world space via shape keys + exact LBS and build BVH."""
    mesh = target_mesh.data
    mesh.calc_loop_triangles()
    m_obj = target_mesh.matrix_world
    vert_weights = _extract_mesh_bone_weights(target_mesh, set(bone_mats))
    rest_coords = _target_rest_coords(target_mesh)
    posed_verts = []
    for v_idx, co in enumerate(rest_coords):
        p_rest_w = m_obj @ co
        wmap = vert_weights[v_idx]
        if wmap:
            m_lbs = hmath.lbs_compose_matrix([(w, bone_mats[bn]) for bn, w in wmap.items()])
            pw = hmath.mat4_transform_point(m_lbs, (p_rest_w.x, p_rest_w.y, p_rest_w.z))
            posed_verts.append(Vector(pw))
        else:
            posed_verts.append(p_rest_w)

    tris = [(int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2])) for lt in mesh.loop_triangles]
    if not tris:
        raise RefusalError(f'Target mesh {target_mesh.name!r} has no faces for Pose Lock projection', code='VALIDATION')
    proj_tris, proj_weights = _filter_head_projection_tris(
        tris, vert_weights, bone_mats, bone_filter=bone_filter, restrict_to_head=restrict_to_head,
    )
    return BVHTree.FromPolygons(posed_verts, proj_tris), posed_verts, proj_tris, proj_weights


def _interp_weights_for_point(p_world, bvh, posed_verts, tris, vert_weights):
    loc, _norm, tri_idx, _dist = bvh.find_nearest(Vector(p_world))
    if loc is None or tri_idx is None:
        raise RefusalError('Pose Lock could not project hair point onto posed target mesh', code='VALIDATION')
    i0, i1, i2 = tris[tri_idx]
    b0, b1, b2 = _barycentric_on_tri(loc, posed_verts[i0], posed_verts[i1], posed_verts[i2])
    blended = {}
    for vi, bw in ((i0, b0), (i1, b1), (i2, b2)):
        if bw <= 1e-8:
            continue
        for bname, w in vert_weights[vi].items():
            blended[bname] = blended.get(bname, 0.0) + bw * w
    total = sum(blended.values())
    if total <= 1e-6:
        raise RefusalError(
            'Pose Lock target region has zero deform bone weights; weight the head/scalp mesh first',
            code='VALIDATION',
        )
    inv = 1.0 / total
    return {k: v * inv for k, v in blended.items() if v * inv > 1e-6}


def _matrices_match(arm_obj, bone_mats, tol=1e-4):
    if getattr(arm_obj.data, 'pose_position', 'POSE') != 'POSE':
        return False
    try:
        live = compute_armature_bone_matrices(arm_obj)
    except RefusalError:
        return False
    for bn, mat in bone_mats.items():
        lmat = live.get(bn)
        if lmat is None or any(abs(lmat[r][c] - mat[r][c]) > tol for r in range(3) for c in range(4)):
            return False
    return True


def _measure_mesh_roundtrip_error(hair_obj, arm_obj, bone_mats, authored_world, eval_depsgraph=None):
    """Measure real roundtrip error via stored deform-bone weights AND evaluated depsgraph."""
    deform_names = {b.name for b in arm_obj.data.bones if b.use_deform}
    stored_w = _extract_mesh_bone_weights(hair_obj, deform_names)
    m_hair = hair_obj.matrix_world
    max_err = 0.0
    for v_idx, vert in enumerate(hair_obj.data.vertices):
        p_rest_w = m_hair @ vert.co
        wmap = stored_w[v_idx]
        if wmap and all(bn in bone_mats for bn in wmap):
            m_lbs = hmath.lbs_compose_matrix([(w, bone_mats[bn]) for bn, w in wmap.items()])
            p_fwd = Vector(hmath.mat4_transform_point(m_lbs, (p_rest_w.x, p_rest_w.y, p_rest_w.z)))
        else:
            p_fwd = p_rest_w
        max_err = max(max_err, (p_fwd - authored_world[v_idx]).length)

    dg = None
    if _matrices_match(arm_obj, bone_mats):
        if callable(eval_depsgraph):
            dg = eval_depsgraph()
        elif (bpy.context.view_layer is not None and bpy.context.scene is not None
              and '__angelo_program_stage__' not in bpy.context.scene
              and hair_obj.name in bpy.context.scene.objects):
            bpy.context.view_layer.update()
            dg = bpy.context.evaluated_depsgraph_get()
    if dg is not None:
        eval_hair = hair_obj.evaluated_get(dg)
        eval_mesh = eval_hair.to_mesh()
        try:
            if len(eval_mesh.vertices) == len(authored_world):
                emw = eval_hair.matrix_world
                for v in eval_mesh.vertices:
                    max_err = max(max_err, ((emw @ v.co) - authored_world[v.index]).length)
        finally:
            eval_hair.to_mesh_clear()
    return max_err


def prepare_target_projection(
    target_mesh, arm_obj, *, bone_matrices_override=None, bone_filter=None, restrict_to_head=True,
):
    """Validate rig and build posed target BVH once for single or batch unpose planning."""
    validate_pose_lock_rig(target_mesh, arm_obj)
    bone_mats = (
        {k: tuple(tuple(float(c) for c in row) for row in mat) for k, mat in bone_matrices_override.items()}
        if bone_matrices_override is not None else compute_armature_bone_matrices(arm_obj)
    )
    return bone_mats, _build_posed_target_bvh(
        target_mesh, bone_mats, bone_filter=bone_filter, restrict_to_head=restrict_to_head,
    )


def plan_unpose_object(
    hair_obj, target_mesh, arm_obj, *, bone_matrices_override=None, lock_id=None, target_cache=None,
):
    """Validate & compute all rest-space coordinates/weights for ``hair_obj`` without mutating it."""
    require_local_object(hair_obj, 'Hair object')
    bone_mats, bvh_pack = (
        target_cache if target_cache is not None else prepare_target_projection(
            target_mesh, arm_obj, bone_matrices_override=bone_matrices_override,
        )
    )
    if hair_obj.type not in ('MESH', 'CURVE') or hair_obj.data is None:
        raise RefusalError('Pose Lock unpose supports MESH and CURVE hair objects only', code='VALIDATION')
    if hair_obj.parent_type == 'BONE':
        raise RefusalError(
            f'Hair object {hair_obj.name!r} is bone-parented; unparent or object-parent before Pose Lock bake',
            code='UNSUPPORTED',
        )
    if has_active_armature(hair_obj) or (lock_id and hair_obj.get(POSE_BAKED_PROP) == lock_id):
        raise RefusalError(
            f'Hair object {hair_obj.name!r} is already bound or baked to rest pose',
            code='VALIDATION',
        )

    bvh, posed_verts, tris, vert_weights = bvh_pack
    m_hair = hair_obj.matrix_world.copy()
    if abs(m_hair.to_3x3().determinant()) < 1e-8:
        raise RefusalError(f'{hair_obj.name!r} has zero scale; apply positive scale before baking', code='VALIDATION')
    m_hair_inv = m_hair.inverted()

    if hair_obj.type == 'MESH':
        mesh = hair_obj.data
        if not len(mesh.vertices):
            raise RefusalError(f'Hair mesh {hair_obj.name!r} has no vertices', code='VALIDATION')
        authored_world, rest_locals, per_vert_weights = [], [], []
        for vert in mesh.vertices:
            pw = (m_hair @ vert.co).copy()
            pw_t = (float(pw.x), float(pw.y), float(pw.z))
            wmap = _interp_weights_for_point(pw_t, bvh, posed_verts, tris, vert_weights)
            w_mats = [(w, bone_mats[bn]) for bn, w in wmap.items()]
            try:
                p_rest_w = hmath.lbs_invert_point(pw_t, w_mats)
            except ValueError as err:
                raise RefusalError(str(err), code='VALIDATION') from None
            authored_world.append(pw)
            rest_locals.append(m_hair_inv @ Vector(p_rest_w))
            per_vert_weights.append(wmap)
        return {
            'kind': 'MESH', 'hair_obj': hair_obj, 'arm_obj': arm_obj, 'bone_mats': bone_mats,
            'lock_id': lock_id, 'authored_world': authored_world, 'rest_locals': rest_locals,
            'per_vert_weights': per_vert_weights,
        }

    # CURVE plan: validate and invert EVERY spline point & Bezier handle with det_eps before mutating.
    curve = hair_obj.data
    bezier_writes, poly_writes = [], []
    for spline in curve.splines:
        if spline.type == 'BEZIER':
            for bp in spline.bezier_points:
                pw = (m_hair @ bp.co).copy()
                pw_t = (float(pw.x), float(pw.y), float(pw.z))
                wmap = _interp_weights_for_point(pw_t, bvh, posed_verts, tris, vert_weights)
                w_mats = [(w, bone_mats[bn]) for bn, w in wmap.items()]
                try:
                    m_lbs, m_inv = hmath.lbs_invert_matrix(w_mats)
                except ValueError as err:
                    raise RefusalError(str(err), code='VALIDATION') from None
                p_rest_w = hmath.mat4_transform_point(m_inv, pw_t)
                hl_w = m_hair @ bp.handle_left
                hr_w = m_hair @ bp.handle_right
                hl_r = m_hair_inv @ Vector(hmath.mat4_transform_point(m_inv, (hl_w.x, hl_w.y, hl_w.z)))
                hr_r = m_hair_inv @ Vector(hmath.mat4_transform_point(m_inv, (hr_w.x, hr_w.y, hr_w.z)))
                bezier_writes.append((bp, m_hair_inv @ Vector(p_rest_w), hl_r, hr_r, pw, m_lbs))
        else:
            for pt in spline.points:
                pw = (m_hair @ Vector((pt.co[0], pt.co[1], pt.co[2]))).copy()
                pw_t = (float(pw.x), float(pw.y), float(pw.z))
                wmap = _interp_weights_for_point(pw_t, bvh, posed_verts, tris, vert_weights)
                w_mats = [(w, bone_mats[bn]) for bn, w in wmap.items()]
                try:
                    m_lbs, m_inv = hmath.lbs_invert_matrix(w_mats)
                except ValueError as err:
                    raise RefusalError(str(err), code='VALIDATION') from None
                p_rest_w = hmath.mat4_transform_point(m_inv, pw_t)
                poly_writes.append((pt, m_hair_inv @ Vector(p_rest_w), pw, m_lbs))
    total_pts = len(bezier_writes) + len(poly_writes)
    if total_pts == 0:
        raise RefusalError(f'Hair curve {hair_obj.name!r} has no control points', code='VALIDATION')
    return {
        'kind': 'CURVE', 'hair_obj': hair_obj, 'arm_obj': arm_obj, 'bone_mats': bone_mats,
        'lock_id': lock_id, 'bezier_writes': bezier_writes, 'poly_writes': poly_writes, 'points': total_pts,
    }


def commit_unpose_plan(plan, *, eval_depsgraph=None):
    """Apply a pre-validated unpose plan atomically and return its verified receipt."""
    hair_obj, arm_obj, bone_mats = plan['hair_obj'], plan['arm_obj'], plan['bone_mats']
    lock_id = plan['lock_id']
    if plan['kind'] == 'MESH':
        mesh = hair_obj.data
        for vert, co in zip(mesh.vertices, plan['rest_locals']):
            vert.co = co
        mesh.update()

        bone_vg_map = {}
        for v_idx, wmap in enumerate(plan['per_vert_weights']):
            for bname, w in wmap.items():
                bone_vg_map.setdefault(bname, []).append((v_idx, w))

        deform_names = {b.name for b in arm_obj.data.bones if b.use_deform}
        all_v = list(range(len(mesh.vertices)))
        for vg in list(hair_obj.vertex_groups):
            if vg.name in deform_names:
                if vg.name in bone_vg_map:
                    vg.remove(all_v)
                else:
                    hair_obj.vertex_groups.remove(vg)
        for bname, entries in bone_vg_map.items():
            vg = hair_obj.vertex_groups.get(bname) or hair_obj.vertex_groups.new(name=bname)
            for v_idx, w in entries:
                vg.add([v_idx], float(w), 'REPLACE')

        arm_mod = next((m for m in hair_obj.modifiers if m.type == 'ARMATURE' and m.object == arm_obj), None)
        if arm_mod is None:
            arm_mod = hair_obj.modifiers.new('HairPoseLockArmature', 'ARMATURE')
        arm_mod.object = arm_obj
        arm_mod.show_viewport = True
        arm_mod.use_vertex_groups = True
        arm_mod.use_bone_envelopes = False
        arm_mod.use_deform_preserve_volume = False
        if lock_id:
            hair_obj[POSE_BAKED_PROP] = lock_id
        max_err_m = _measure_mesh_roundtrip_error(
            hair_obj, arm_obj, bone_mats, plan['authored_world'], eval_depsgraph=eval_depsgraph,
        )
        return {
            'object': hair_obj.name, 'type': 'MESH', 'vertices': len(mesh.vertices),
            'vertex_groups': len(bone_vg_map), 'armature': arm_obj.name, 'modifier': arm_mod.name,
            'max_roundtrip_error_mm': round(max_err_m * 1000.0, 6),
        }

    m_hair = hair_obj.matrix_world
    max_err_m = 0.0
    for bp, rl, hl_r, hr_r, pw, m_lbs in plan['bezier_writes']:
        bp.co = rl
        bp.handle_left = hl_r
        bp.handle_right = hr_r
        stored_w = m_hair @ bp.co
        p_fwd = Vector(hmath.mat4_transform_point(m_lbs, (stored_w.x, stored_w.y, stored_w.z)))
        max_err_m = max(max_err_m, (p_fwd - pw).length)
    for pt, rl, pw, m_lbs in plan['poly_writes']:
        if len(pt.co) == 3:
            pt.co = (rl.x, rl.y, rl.z)
        else:
            pt.co = (rl.x, rl.y, rl.z, pt.co[3])
        stored_w = m_hair @ Vector((pt.co[0], pt.co[1], pt.co[2]))
        p_fwd = Vector(hmath.mat4_transform_point(m_lbs, (stored_w.x, stored_w.y, stored_w.z)))
        max_err_m = max(max_err_m, (p_fwd - pw).length)
    if lock_id:
        hair_obj[POSE_BAKED_PROP] = lock_id
    return {
        'object': hair_obj.name, 'type': 'CURVE', 'points': plan['points'],
        'armature': arm_obj.name, 'bound_armature_modifier': False,
        'max_roundtrip_error_mm': round(max_err_m * 1000.0, 6),
    }


def unpose_object_to_rest(
    hair_obj, target_mesh, arm_obj, *, bone_matrices_override=None, lock_id=None, eval_depsgraph=None,
):
    """Map a hair MESH or CURVE authored in posed space back to exact rest-bind space via LBS inverse."""
    plan = plan_unpose_object(
        hair_obj, target_mesh, arm_obj, bone_matrices_override=bone_matrices_override, lock_id=lock_id,
    )
    return commit_unpose_plan(plan, eval_depsgraph=eval_depsgraph)
