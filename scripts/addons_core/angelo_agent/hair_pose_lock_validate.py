# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig validation, identity resolution, and lock metadata for Hair Pose Lock."""

import json
import math
import uuid

from . import hair_sculpt_math as hmath
from .hair_sculpt_spec import POSE_BAKED_PROP, POSE_LOCK_PROP
from .refusal_codes import RefusalError

UNSUPPORTED_DEFORM_MODS = frozenset({
    'LATTICE', 'MESH_DEFORM', 'SURFACE_DEFORM', 'HOOK', 'SIMPLE_DEFORM',
    'CLOTH', 'SOFT_BODY', 'WAVE', 'CAST', 'WARP', 'DISPLACE', 'SHRINKWRAP',
    'CURVE', 'NODES', 'CORRECTIVE_SMOOTH', 'LAPLACIANDEFORM', 'SMOOTH',
    'LAPLACIANSMOOTH', 'SKIN', 'SOLIDIFY', 'SUBSURF', 'MULTIRES',
})
ALLOWED_PASSIVE_MODS = frozenset({
    'ARMATURE', 'DATA_TRANSFER', 'WEIGHTED_NORMAL', 'NORMAL_EDIT', 'MASK', 'UV_PROJECT', 'UV_WARP',
})


def require_local_object(obj, label='Object'):
    """Refuse linked or library-overridden objects and datablocks before mutation."""
    if obj is None:
        raise RefusalError(f'{label} is missing', code='VALIDATION')
    if getattr(obj, 'library', None) is not None or getattr(obj, 'override_library', None) is not None:
        raise RefusalError(
            f'{label} {obj.name!r} is linked or library-overridden; make it local first',
            code='VALIDATION',
        )
    data = getattr(obj, 'data', None)
    if data is not None and (getattr(data, 'library', None) is not None
                             or getattr(data, 'override_library', None) is not None):
        raise RefusalError(
            f'{label} data on {obj.name!r} is linked or library-overridden; make it local first',
            code='VALIDATION',
        )


def _mat4_from_mathutils(mat):
    return tuple(tuple(float(mat[r][c]) for c in range(4)) for r in range(4))


def has_active_armature(obj):
    return obj is not None and any(
        m.type == 'ARMATURE' and m.show_viewport and m.object is not None for m in obj.modifiers
    )


def has_deform_weights(obj, arm_obj):
    if obj is None or obj.type != 'MESH' or obj.data is None or arm_obj is None or arm_obj.data is None:
        return False
    deform = {b.name for b in arm_obj.data.bones if b.use_deform}
    vidx = {vg.index for vg in obj.vertex_groups if vg.name in deform}
    return bool(vidx) and any(g.group in vidx and g.weight > 1e-7 for v in obj.data.vertices for g in v.groups)


def is_already_bound(obj, arm_obj, lock_id=None):
    if obj is None:
        return False
    if has_active_armature(obj):
        return True
    if lock_id and obj.get(POSE_BAKED_PROP) == lock_id:
        return True
    return has_deform_weights(obj, arm_obj)


def _check_no_bbones(arm_obj):
    for bone in arm_obj.data.bones:
        if bone.use_deform and int(getattr(bone, 'bbone_segments', 1)) > 1:
            raise RefusalError(
                f'Pose Lock does not support segmented B-Bone deform bone {bone.name!r} '
                f'(bbone_segments={bone.bbone_segments})',
                code='UNSUPPORTED',
            )


def validate_pose_lock_rig(target_mesh, arm_obj):
    """Validate that ``target_mesh`` + ``arm_obj`` form an invertible LBS deform stack."""
    require_local_object(arm_obj, 'Armature')
    require_local_object(target_mesh, 'Target mesh')
    if arm_obj.type != 'ARMATURE' or arm_obj.data is None:
        raise RefusalError('Pose Lock requires a character rig (armature)', code='VALIDATION')
    if target_mesh.type != 'MESH' or target_mesh.data is None or not len(target_mesh.data.vertices):
        raise RefusalError('Pose Lock requires a skinned character mesh', code='VALIDATION')
    if target_mesh.parent_type == 'BONE':
        raise RefusalError(
            f'Pose Lock needs a skin modifier on {target_mesh.name!r} instead of direct bone parenting',
            code='UNSUPPORTED',
        )
    sk = target_mesh.data.shape_keys
    if sk is not None and not getattr(sk, 'use_relative', True):
        raise RefusalError(
            f'Pose Lock does not support absolute shape keys on {target_mesh.name!r}',
            code='UNSUPPORTED',
        )

    arm_mods = [m for m in target_mesh.modifiers if m.type == 'ARMATURE' and m.show_viewport]
    matching = [m for m in arm_mods if m.object == arm_obj]
    if not matching:
        raise RefusalError(f'{target_mesh.name!r} is not skinned to rig {arm_obj.name!r}', code='VALIDATION')
    if len(arm_mods) > 1:
        raise RefusalError(
            f'Pose Lock only supports a single active Armature modifier on {target_mesh.name!r}',
            code='UNSUPPORTED',
        )
    arm_mod = matching[0]
    if arm_mod.use_deform_preserve_volume:
        raise RefusalError(
            f'Turn off Preserve Volume on {arm_mod.name!r} before using Pose Lock',
            code='UNSUPPORTED',
        )
    if not arm_mod.use_vertex_groups or arm_mod.use_bone_envelopes:
        raise RefusalError(
            f'Pose Lock requires Vertex Groups enabled and Bone Envelopes disabled on {arm_mod.name!r}',
            code='UNSUPPORTED',
        )
    for mod in target_mesh.modifiers:
        if not mod.show_viewport or mod is arm_mod:
            continue
        if mod.type == 'SOLIDIFY' and getattr(mod, 'material_offset', 0) > 0:
            continue  # Inverted-hull outline modifier does not change base skin vertices.
        if mod.type not in ALLOWED_PASSIVE_MODS:
            raise RefusalError(
                f'Disable modifier {mod.name!r} on {target_mesh.name!r} while baking Pose Lock',
                code='UNSUPPORTED',
            )
    if not any(b.use_deform for b in arm_obj.data.bones):
        raise RefusalError(f'Rig {arm_obj.name!r} has no deform bones', code='VALIDATION')
    _check_no_bbones(arm_obj)
    return arm_mod


def compute_armature_bone_matrices(arm_obj, det_eps=1e-6):
    """Return ``{bone_name: mat4_world}`` LBS skinning matrices for every deform bone."""
    require_local_object(arm_obj, 'Armature')
    _check_no_bbones(arm_obj)
    m_arm = arm_obj.matrix_world.copy()
    det_arm = m_arm.to_3x3().determinant()
    if not math.isfinite(det_arm) or abs(det_arm) < det_eps:
        raise RefusalError(f'Rig {arm_obj.name!r} has zero scale; restore a positive scale first', code='VALIDATION')
    m_arm_inv = m_arm.inverted()

    bone_mats = {}
    for bone in arm_obj.data.bones:
        if not bone.use_deform:
            continue
        pb = arm_obj.pose.bones.get(bone.name)
        if pb is None:
            continue
        rest_mat = bone.matrix_local
        if abs(rest_mat.to_3x3().determinant()) < det_eps:
            raise RefusalError(f'Bone {bone.name!r} has zero rest scale and cannot be inverted', code='VALIDATION')
        chan_mat = pb.matrix @ rest_mat.inverted()
        world_mat = m_arm @ chan_mat @ m_arm_inv
        w_tuple = _mat4_from_mathutils(world_mat)
        det = hmath.mat3_det(w_tuple)
        if not math.isfinite(det) or abs(det) < det_eps:
            raise RefusalError(
                f'Bone {bone.name!r} is scaled to zero; restore non-zero bone scale before Pose Lock',
                code='VALIDATION',
            )
        bone_mats[bone.name] = w_tuple
    if not bone_mats:
        raise RefusalError(f'Rig {arm_obj.name!r} has no active deform bones', code='VALIDATION')
    return bone_mats


def lock_pose(scene, target_mesh, arm_obj):
    """Snapshot the active character rig's posed LBS matrices onto ``scene``."""
    if scene is None:
        raise RefusalError('Pose Lock requires an active scene', code='VALIDATION')
    validate_pose_lock_rig(target_mesh, arm_obj)
    bone_mats = compute_armature_bone_matrices(arm_obj)
    lock_id = uuid.uuid4().hex
    payload = {
        'lock_id': lock_id,
        'armature': arm_obj.name,
        'armature_uid': int(arm_obj.session_uid),
        'armature_data_uid': int(arm_obj.data.session_uid),
        'target_mesh': target_mesh.name,
        'target_mesh_uid': int(target_mesh.session_uid),
        'bone_names': sorted(bone_mats.keys()),
        'bone_count': len(bone_mats),
        'bone_matrices': {k: [list(r) for r in m] for k, m in bone_mats.items()},
    }
    scene[POSE_LOCK_PROP] = json.dumps(payload, sort_keys=True)
    return {
        'locked': True,
        'lock_id': lock_id,
        'armature': arm_obj.name,
        'target_mesh': target_mesh.name,
        'bone_count': len(bone_mats),
    }


def read_pose_lock(scene):
    """Read active Pose Lock metadata from ``scene``, or return None."""
    if scene is None or POSE_LOCK_PROP not in scene:
        return None
    raw = scene.get(POSE_LOCK_PROP)
    if not isinstance(raw, str):
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if (not isinstance(data, dict)
            or not isinstance(data.get('armature'), str) or not data['armature']
            or not isinstance(data.get('target_mesh'), str) or not data['target_mesh']
            or not isinstance(data.get('bone_matrices'), dict) or not data['bone_matrices']):
        return None
    return data


def resolve_pose_lock_objects(scene, lock_data):
    """Resolve locked ``(arm_obj, target_mesh)`` verifying ``session_uid`` identity & bones."""
    if scene is None or not isinstance(lock_data, dict):
        return None, None
    arm_uid = lock_data.get('armature_uid')
    arm_data_uid = lock_data.get('armature_data_uid')
    target_uid = lock_data.get('target_mesh_uid')
    if isinstance(arm_uid, int):
        arm = next((o for o in scene.objects if o.type == 'ARMATURE' and int(o.session_uid) == arm_uid), None)
        if arm is None or arm.data is None:
            return None, None
        if isinstance(arm_data_uid, int) and int(arm.data.session_uid) != arm_data_uid:
            return None, None
    else:
        arm = scene.objects.get(lock_data.get('armature', ''))
        if arm is None or arm.type != 'ARMATURE' or arm.data is None:
            return None, None
    if isinstance(target_uid, int):
        target = next((o for o in scene.objects if o.type == 'MESH' and int(o.session_uid) == target_uid), None)
    else:
        target = scene.objects.get(lock_data.get('target_mesh', ''))
    if target is None or target.type != 'MESH' or target.data is None:
        return None, None
    deform = {b.name for b in arm.data.bones if b.use_deform}
    req_bones = lock_data.get('bone_names') or list(lock_data.get('bone_matrices', ()))
    if not req_bones or any(bn not in deform for bn in req_bones):
        return None, None
    return arm, target


def clear_pose_lock(scene):
    if scene is not None and POSE_LOCK_PROP in scene:
        del scene[POSE_LOCK_PROP]
