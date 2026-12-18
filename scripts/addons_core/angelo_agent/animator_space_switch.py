# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-pop Space Switcher and Action Layer per-bone/collection masking for Blender 5.3."""

import math
import re

try:
    import bpy
    from mathutils import Matrix
except ImportError:
    bpy = None
    Matrix = None

from .animator_layer_mask import (
    _BONE_PATH_RE,
    _check_not_linked_armature,
    _fcurves,
    _resolve_collection_bones,
    _target_layer_fcurves,
    apply_layer_bone_mask,
    list_action_layers,
    list_bone_collections,
)
from .animator_pack_spec import (
    MAX_SPACE_SWITCH_FRAMES,
    SPACE_CONSTRAINT_PREFIX,
    SPACE_CONSTRAINT_TITLE,
    filter_bones_by_mask,
)
from .refusal_codes import RefusalError

_SAFE_SLOT_RE = re.compile(r"[^0-9A-Za-z_.\-]+")


def _is_space_constraint(con):
    return getattr(con, "type", "") == "CHILD_OF" and (
        con.name == SPACE_CONSTRAINT_TITLE or str(con.name).startswith(SPACE_CONSTRAINT_PREFIX)
    )


def space_constraint_name(space_type, parent_bone=None, target_obj=None, target_name=None):
    """Build a distinct, deterministic per-target CHILD_OF constraint name (<= 63 chars)."""
    st = str(space_type or "WORLD").upper()
    if st == "WORLD":
        return None
    if st == "ROOT":
        slot = f"ROOT_{parent_bone or 'Root'}"
    elif st == "BONE":
        slot = f"BONE_{parent_bone or 'Bone'}"
    elif st == "OBJECT":
        raw = target_name or (getattr(target_obj, "name", "") if target_obj is not None else "") or "Object"
        slot = f"OBJ_{raw}"
    elif st == "CAMERA":
        raw = target_name or (getattr(target_obj, "name", "") if target_obj is not None else "") or "Camera"
        slot = f"CAM_{raw}"
    else:
        slot = st
    safe = _SAFE_SLOT_RE.sub("_", str(slot)).strip("_") or st
    return f"{SPACE_CONSTRAINT_PREFIX}{safe}"[:63]


def _armature_slot_channelbags(armature):
    """Yield ONLY channelbags belonging to ``armature``'s assigned Action slot (never sibling rigs)."""
    ad = armature.animation_data
    if ad is None or ad.action is None:
        return
    action = ad.action
    layers = getattr(action, "layers", None)
    if not layers:
        return
    slot = getattr(ad, "action_slot", None)
    slot_handle = getattr(ad, "action_slot_handle", None)
    if slot_handle is None and slot is not None:
        slot_handle = getattr(slot, "handle", None)
    for ly in layers:
        for st in getattr(ly, "strips", ()):
            bags = list(getattr(st, "channelbags", ()))
            if slot is None and slot_handle is None:
                if len(bags) == 1:
                    yield bags[0]
                continue
            for cb in bags:
                cb_slot = getattr(cb, "slot", None)
                cb_handle = getattr(cb, "slot_handle", None)
                if cb_handle is None and cb_slot is not None:
                    cb_handle = getattr(cb_slot, "handle", None)
                if (slot is not None and cb_slot == slot) or (
                    slot_handle is not None and cb_handle == slot_handle
                ):
                    yield cb


def _armature_slot_fcurves(armature):
    """Yield F-Curves belonging strictly to ``armature``'s own Action slot."""
    ad = armature.animation_data
    if ad is None or ad.action is None:
        return
    if getattr(ad.action, "layers", None):
        for cb in _armature_slot_channelbags(armature):
            yield from cb.fcurves
    elif hasattr(ad.action, "fcurves"):
        yield from ad.action.fcurves


def _constraint_influence_path(pbone, con_name):
    esc_b = pbone.name.replace('"', '\\"')
    esc_c = str(con_name).replace('"', '\\"')
    return f'pose.bones["{esc_b}"].constraints["{esc_c}"].influence'


def _keyframe_space_influence(
    armature, pbone, con, frame_start, frame_end, *, active_value=1.0, before_value=0.0, after_value=0.0,
):
    """Keyframe CHILD_OF influence to ``active_value`` across ``[frame_start, frame_end]`` while preserving boundaries."""
    fs, fe = int(frame_start), int(frame_end)
    target_dp = _constraint_influence_path(pbone, con.name)
    for fc in _armature_slot_fcurves(armature):
        if fc.data_path == target_dp:
            pts = fc.keyframe_points
            for idx in range(len(pts) - 1, -1, -1):
                fx = float(pts[idx].co.x)
                if fs + 1e-4 < fx < fe - 1e-4:
                    pts.remove(pts[idx], fast=True)
            fc.update()

    for f, val in ((fs - 1, before_value), (fs, active_value), (fe, active_value), (fe + 1, after_value)):
        con.influence = float(val)
        con.keyframe_insert(data_path="influence", frame=f)
    con.influence = float(active_value)

    for fc in _armature_slot_fcurves(armature):
        if fc.data_path == target_dp:
            for kp in fc.keyframe_points:
                if int(round(kp.co.x)) in (fs - 1, fs, fe, fe + 1):
                    kp.interpolation = "CONSTANT"
            fc.update()


def _clear_space_influence_fcurves(armature, pbone, con_name=None):
    ad = armature.animation_data
    if ad is None or ad.action is None:
        return
    names = [con_name] if con_name else [SPACE_CONSTRAINT_TITLE]
    targets = {_constraint_influence_path(pbone, n) for n in names if n}
    if getattr(ad.action, "layers", None):
        for cb in _armature_slot_channelbags(armature):
            for fc in list(cb.fcurves):
                if fc.data_path in targets:
                    cb.fcurves.remove(fc)
    elif hasattr(ad.action, "fcurves"):
        for fc in list(ad.action.fcurves):
            if fc.data_path in targets:
                ad.action.fcurves.remove(fc)


def _prune_inactive_space_constraints(armature, pbone):
    """Remove Angelo space constraints that have zero active influence anywhere on the timeline."""
    for con in list(pbone.constraints):
        if not _is_space_constraint(con):
            continue
        dp = _constraint_influence_path(pbone, con.name)
        has_active = False
        found_curve = False
        for fc in _armature_slot_fcurves(armature):
            if fc.data_path == dp:
                found_curve = True
                if any(abs(float(kp.co.y)) > 1e-4 for kp in fc.keyframe_points):
                    has_active = True
                    break
        if not has_active and (found_curve or abs(float(con.influence)) <= 1e-4):
            _clear_space_influence_fcurves(armature, pbone, con.name)
            pbone.constraints.remove(con)


def _ensure_action_and_slot(armature):
    if armature.animation_data is None:
        armature.animation_data_create()
    ad = armature.animation_data
    created = None
    if ad.action is None:
        created = bpy.data.actions.new(f"{armature.name}_Action")
        ad.action = created
    if hasattr(ad, "action_slot") and ad.action is not None and ad.action_slot is None:
        slots = getattr(ad.action, "slots", None)
        if slots is not None:
            for sl in slots:
                if getattr(sl, "target_id_type", "OBJECT") == "OBJECT":
                    ad.action_slot = sl
                    break
            if ad.action_slot is None:
                ad.action_slot = slots.new(id_type="OBJECT", name=armature.name)
    return ad.action, created


def _find_root_bone_name(armature):
    for bone in armature.data.bones:
        if bone.parent is None:
            return bone.name
    return armature.data.bones[0].name if armature.data.bones else ""


def _configure_space_constraint(
    armature, pbone, space_type, parent_bone=None, target_obj=None, *, constraint_name=None, target_name=None,
):
    """Create or reuse a distinct per-target CHILD_OF constraint without overwriting sibling targets."""
    st = str(space_type or "WORLD").upper()
    if st == "WORLD":
        return None

    if st == "ROOT":
        root_name = parent_bone or _find_root_bone_name(armature)
        if root_name == pbone.name:
            raise ValueError("Cannot space-switch a bone to itself")
        cname = constraint_name or space_constraint_name(st, parent_bone=root_name)
        target, subtarget = armature, root_name
    elif st == "BONE":
        if not parent_bone or parent_bone not in armature.pose.bones:
            raise ValueError(f"Unknown parent bone for space switch: {parent_bone!r}")
        if parent_bone == pbone.name:
            raise ValueError("Cannot space-switch a bone to itself")
        cname = constraint_name or space_constraint_name(st, parent_bone=parent_bone)
        target, subtarget = armature, parent_bone
    elif st == "OBJECT":
        if target_obj is None:
            raise ValueError("OBJECT space switch requires a target object")
        cname = constraint_name or space_constraint_name(st, target_obj=target_obj, target_name=target_name)
        target, subtarget = target_obj, ""
    elif st == "CAMERA":
        if target_obj is None:
            raise ValueError("CAMERA space switch requires an active scene camera or camera target")
        cname = constraint_name or space_constraint_name(st, target_obj=target_obj, target_name=target_name)
        target, subtarget = target_obj, ""
    else:
        raise ValueError(f"Unsupported space_type: {space_type!r}")

    con = pbone.constraints.get(cname)
    if con is None:
        con = pbone.constraints.new("CHILD_OF")
        con.name = cname
    con.influence = 1.0
    con.target = target
    con.subtarget = subtarget
    if Matrix is not None:
        con.inverse_matrix = Matrix.Identity(4)
    return con


def _rot_data_path(pbone):
    mode = getattr(pbone, "rotation_mode", "QUATERNION")
    if mode == "QUATERNION":
        return "rotation_quaternion"
    if mode == "AXIS_ANGLE":
        return "rotation_axis_angle"
    return "rotation_euler"


def _capture_bone_local(pbone, rot_path):
    loc = tuple(float(c) for c in pbone.location)
    rot = tuple(float(c) for c in getattr(pbone, rot_path))
    return loc, rot


def _write_bone_local_and_key(pbone, rot_path, saved, frame, *, key_location=True, key_rotation=True):
    loc, rot = saved
    if key_location:
        pbone.location = loc
        pbone.keyframe_insert(data_path="location", frame=int(frame))
    if key_rotation:
        setattr(pbone, rot_path, rot)
        pbone.keyframe_insert(data_path=rot_path, frame=int(frame))


def _capture_bone_exteriors(armature, pbone, rot_path, fs, fe, key_location, key_rotation):
    if bpy is None:
        return []
    try:
        from . import motion_seam
    except ImportError:
        return []
    esc_b = pbone.name.replace('"', '\\"')
    wanted = set()
    if key_location:
        wanted.add(f'pose.bones["{esc_b}"].location')
    if key_rotation:
        wanted.add(f'pose.bones["{esc_b}"].{rot_path}')
    exteriors = []
    for fc in _armature_slot_fcurves(armature):
        if fc.data_path not in wanted or not len(fc.keyframe_points):
            continue
        if not hasattr(fc.keyframe_points, "foreach_get"):
            continue
        if any(not m.mute for m in getattr(fc, "modifiers", ())):
            continue
        try:
            exteriors.append(motion_seam.Exterior(fc, fs - 1, fe + 1))
        except Exception:
            pass
    return exteriors


def _set_boundary_step_interpolation(armature, pbone, rot_path, fs, fe, key_location, key_rotation):
    esc_b = pbone.name.replace('"', '\\"')
    wanted = set()
    if key_location:
        wanted.add(f'pose.bones["{esc_b}"].location')
    if key_rotation:
        wanted.add(f'pose.bones["{esc_b}"].{rot_path}')
    step_frames = {int(fs) - 1, int(fe)}
    for fc in _armature_slot_fcurves(armature):
        if fc.data_path not in wanted:
            continue
        for kp in fc.keyframe_points:
            if int(round(kp.co.x)) in step_frames:
                kp.interpolation = "CONSTANT"
        fc.update()


def zero_pop_space_switch(
    scene,
    armature,
    bone_name,
    space_type="WORLD",
    parent_bone=None,
    target_obj=None,
    frame_start=1,
    frame_end=24,
    frame_step=1,
    key_location=True,
    key_rotation=True,
    mask_preset="ALL",
    view_layer=None,
    constraint_name=None,
    target_name=None,
):
    """Switch a pose bone's parent/constraint space across frames with < 0.1 mm world-space pop."""
    if armature is None or armature.type != "ARMATURE":
        raise ValueError("Zero-pop space switch requires an ARMATURE object")
    _check_not_linked_armature(armature)
    pbone = armature.pose.bones.get(bone_name)
    if pbone is None:
        raise ValueError(f"Bone {bone_name!r} not found on armature {armature.name!r}")

    fs, fe = int(frame_start), int(frame_end)
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")
    if (fe - fs + 1) > MAX_SPACE_SWITCH_FRAMES:
        raise RefusalError(
            f"Space switch frame range ({fe - fs + 1} frames) exceeds limit ({MAX_SPACE_SWITCH_FRAMES} frames)",
            code="LIMIT_EXCEEDED",
        )

    vl = view_layer or scene.view_layers[0]
    orig_frame = int(scene.frame_current)
    frames = list(range(fs, fe + 1, max(1, int(frame_step))))
    if fe not in frames:
        frames.append(fe)
    rot_path = _rot_data_path(pbone)

    # 1. Capture exterior Bezier tangents, pre-switch boundary transforms/influences, and world matrices.
    exteriors = _capture_bone_exteriors(armature, pbone, rot_path, fs, fe, key_location, key_rotation)
    boundary_local = {}
    boundary_infl = {}
    saved_world = {}
    try:
        for bf in (fs - 1, fe + 1):
            scene.frame_set(bf)
            vl.update()
            boundary_local[bf] = _capture_bone_local(pbone, rot_path)
            boundary_infl[bf] = {c.name: float(c.influence) for c in pbone.constraints if _is_space_constraint(c)}

        for f in frames:
            scene.frame_set(f)
            vl.update()
            saved_world[f] = (armature.matrix_world @ pbone.matrix).copy()

        # 2. Ensure Action/slot, create/update per-target constraint, and key all space constraint influences.
        _action, created_action = _ensure_action_and_slot(armature)
        resolved_target = target_obj
        if str(space_type).upper() == "CAMERA" and resolved_target is None:
            resolved_target = getattr(scene, "camera", None)
        con = _configure_space_constraint(
            armature, pbone, space_type, parent_bone=parent_bone, target_obj=resolved_target,
            constraint_name=constraint_name, target_name=target_name,
        )
        if con is not None:
            _keyframe_space_influence(
                armature, pbone, con, fs, fe,
                active_value=1.0,
                before_value=boundary_infl[fs - 1].get(con.name, 0.0),
                after_value=boundary_infl[fe + 1].get(con.name, 0.0),
            )
        active_con_name = con.name if con is not None else None
        for other in list(pbone.constraints):
            if (active_con_name is not None and other.name == active_con_name) or not _is_space_constraint(other):
                continue
            _keyframe_space_influence(
                armature, pbone, other, fs, fe,
                active_value=0.0,
                before_value=boundary_infl[fs - 1].get(other.name, 0.0),
                after_value=boundary_infl[fe + 1].get(other.name, 0.0),
            )
        if con is None:
            _prune_inactive_space_constraints(armature, pbone)
        vl.update()

        # 3. Pin original pre-switch transforms at fs - 1 and fe + 1 so curves outside [fs, fe] never drift.
        for bf in (fs - 1, fe + 1):
            scene.frame_set(bf)
            _write_bone_local_and_key(
                pbone, rot_path, boundary_local[bf], bf,
                key_location=key_location, key_rotation=key_rotation,
            )

        # 4. Write compensated local pose transforms & insert keyframes on every sampled frame in [fs, fe].
        for f in frames:
            scene.frame_set(f)
            vl.update()
            m_now_world = (armature.matrix_world @ pbone.matrix).copy()
            m_basis_now = pbone.matrix_basis.copy()
            pbone.matrix_basis = m_basis_now @ m_now_world.inverted() @ saved_world[f]
            vl.update()
            if key_location:
                pbone.keyframe_insert(data_path="location", frame=f)
            if key_rotation:
                pbone.keyframe_insert(data_path=rot_path, frame=f)

        for ext in exteriors:
            ext.restore()
        _set_boundary_step_interpolation(armature, pbone, rot_path, fs, fe, key_location, key_rotation)

        # 5. Measure true post-switch world-space trajectory pop empirically.
        max_pop_m = 0.0
        max_rot_deg = 0.0
        for f in frames:
            scene.frame_set(f)
            vl.update()
            now_world = armature.matrix_world @ pbone.matrix
            pos_err = (now_world.translation - saved_world[f].translation).length
            q_now = now_world.to_quaternion().normalized()
            q_ref = saved_world[f].to_quaternion().normalized()
            dot = max(-1.0, min(1.0, abs(q_now.dot(q_ref))))
            rot_err = math.degrees(2.0 * math.acos(dot))
            max_pop_m = max(max_pop_m, pos_err)
            max_rot_deg = max(max_rot_deg, rot_err)

        mask_summary = apply_layer_bone_mask(armature, preset=mask_preset) if (mask_preset and mask_preset != "ALL") else None
    finally:
        scene.frame_set(orig_frame)
        vl.update()

    return {
        "armature": armature.name,
        "bone_name": bone_name,
        "space_type": space_type,
        "parent_bone": parent_bone,
        "constraint_name": con.name if con is not None else "",
        "frames_keyed": len(frames),
        "max_pop_mm": round(max_pop_m * 1000.0, 4),
        "max_rot_err_deg": round(max_rot_deg, 4),
        "created_action": created_action,
        "mask": mask_summary,
    }
