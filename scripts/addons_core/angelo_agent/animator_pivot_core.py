# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Temporary Pivot creation/transform/bake and shared world-matrix helpers for Angelo Animator Pack."""

import json
import math

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from . import anim_actions, anim_channels, anim_offset_math as om, animator_tools_math as tmath, rig_pose_write
from .refusal_codes import RefusalError

_TEMP_PIVOT_META = "angelo_temp_pivot_v1"
_ALLOWED_RIGID_CONSTRAINTS = frozenset({"CHILD_OF"})
_SESSION_CONSTRAINT_NAMES = frozenset({"Angelo_MultiPivot_Loc", "Angelo_MultiPivot_Rot"})


def _check_not_linked(obj):
    if obj is None:
        raise ValueError("Target object is required")
    for blk in (obj, getattr(obj, "data", None)):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise RefusalError(f"Object {obj.name!r} comes from a linked or overridden library", code="UNSUPPORTED")


def _rot_data_path(entity):
    mode = getattr(entity, "rotation_mode", "XYZ")
    if mode == "QUATERNION":
        return "rotation_quaternion"
    if mode == "AXIS_ANGLE":
        return "rotation_axis_angle"
    return "rotation_euler"


def _is_full_rigid_child_of(con):
    if con.type != "CHILD_OF" or getattr(con, "influence", 0.0) < 1.0 - 1e-6:
        return False
    for attr in ("use_location_x", "use_location_y", "use_location_z", "use_rotation_x", "use_rotation_y", "use_rotation_z"):
        if not getattr(con, attr, True):
            return False
    return True


def _guard_pivot_target(target_obj, bone_name="", *, allow_constraints=()):
    """Refuse connected bones, IK-chain deform bones, and non-rigid/partial constraints before pivoting."""
    _check_not_linked(target_obj)
    if target_obj.type != "ARMATURE" or not bone_name:
        allowed = set(allow_constraints or ())
        for con in getattr(target_obj, "constraints", ()):
            if con.name in allowed or getattr(con, "mute", False) or getattr(con, "influence", 0.0) <= 1e-6:
                continue
            if con.name in _SESSION_CONSTRAINT_NAMES and getattr(con, "target", None) is None:
                continue
            if _is_full_rigid_child_of(con):
                continue
            raise RefusalError(
                f"Object {target_obj.name!r} has active constraint {con.name!r} ({con.type}) that conflicts with pivot baking",
                code="UNSUPPORTED",
            )
        return
    pb = target_obj.pose.bones.get(bone_name)
    if pb is None:
        raise ValueError(f"Bone {bone_name!r} not found on armature {target_obj.name!r}")
    if getattr(pb.bone, "use_connect", False):
        raise RefusalError(
            f"CONNECTED_BONE: Pose bone {bone_name!r} is connected to its parent and ignores location transforms; "
            "pivot an unconnected root/IK effector bone or disconnect it first",
            code="VALIDATION",
        )
    if getattr(pb, "is_in_ik_chain", False):
        raise RefusalError(
            f"IK_CHAIN_BONE: Pose bone {bone_name!r} is driven by an active IK chain; "
            "pivot the IK effector/foot target bone instead",
            code="VALIDATION",
        )
    allowed = set(allow_constraints or ())
    for con in pb.constraints:
        if con.name in allowed or getattr(con, "mute", False) or getattr(con, "influence", 0.0) <= 1e-6:
            continue
        if con.name in _SESSION_CONSTRAINT_NAMES and getattr(con, "target", None) is None:
            continue
        if con.type in _ALLOWED_RIGID_CONSTRAINTS and _is_full_rigid_child_of(con):
            continue
        raise RefusalError(
            f"Pose bone {bone_name!r} has active constraint {con.name!r} ({con.type}) that conflicts with pivot baking",
            code="UNSUPPORTED",
        )


def _read_world_matrix(target_obj, bone_name=""):
    if target_obj.type == "ARMATURE" and bone_name:
        pb = target_obj.pose.bones.get(bone_name)
        if pb is None:
            raise ValueError(f"Bone {bone_name!r} not found on armature {target_obj.name!r}")
        return (target_obj.matrix_world @ pb.matrix).copy()
    return target_obj.matrix_world.copy()


def _read_world_rigid(target_obj, bone_name=""):
    """Return rigid ``(pos_tuple, quat_tuple)`` excluding scale (prevents shear on scaled rigs)."""
    m = _read_world_matrix(target_obj, bone_name=bone_name)
    loc, rot, _scl = m.decompose()
    q = rot.normalized()
    return (float(loc.x), float(loc.y), float(loc.z)), (float(q.w), float(q.x), float(q.y), float(q.z))


def _apply_continuous_rotation(entity, prev_rot=None):
    """Keep quaternion hemisphere / Euler branch / axis-angle sign continuous with ``prev_rot``."""
    return rig_pose_write.continuous_rotation(entity, prev_rot)


def _solve_local_basis_for_world(target_obj, want_world, *, bone_name="", key_location=True, key_rotation=True, prev_rot=None):
    """Apply exact local basis transform on ``target_obj``/``bone_name`` preserving scale and rotation continuity."""
    cur_world = _read_world_matrix(target_obj, bone_name=bone_name)
    c_loc, c_rot, c_scl = cur_world.decompose()
    w_loc, w_rot, _w_scl = want_world.decompose()
    g_loc = w_loc if key_location else c_loc
    g_rot = w_rot if key_rotation else c_rot
    goal = Matrix.LocRotScale(g_loc, g_rot, c_scl)

    if target_obj.type == "ARMATURE" and bone_name:
        pb = target_obj.pose.bones[bone_name]
        old_scl = pb.scale.copy()
        m_basis_now = pb.matrix_basis.copy()
        pb.matrix_basis = m_basis_now @ cur_world.inverted_safe() @ goal
        pb.scale = old_scl
        next_prev = _apply_continuous_rotation(pb, prev_rot)
        return pb, next_prev

    old_scl = target_obj.scale.copy()
    target_obj.matrix_world = goal
    target_obj.scale = old_scl
    next_prev = _apply_continuous_rotation(target_obj, prev_rot)
    return target_obj, next_prev


def _write_key_to_bag(bag, entity, frame, *, bone_name="", key_location=True, key_rotation=True):
    """Insert keyframes explicitly into ``bag`` (never drifting onto whatever layer happens to be active)."""
    grp = bone_name if bone_name else "Object Transforms"
    prefix = f'pose.bones["{bone_name}"].' if bone_name else ""
    if key_location:
        dp = prefix + "location"
        loc = entity.location
        for ax in range(3):
            c = bag.fcurves.find(dp, index=ax) or bag.fcurves.new(dp, index=ax, group_name=grp)
            kp = c.keyframe_points.insert(float(frame), float(loc[ax]), options={"FAST"})
            kp.interpolation = "BEZIER"
            kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
            c.update()
    if key_rotation:
        rpath = _rot_data_path(entity)
        dp = prefix + rpath
        vals = getattr(entity, rpath)
        for ax in range(len(vals)):
            c = bag.fcurves.find(dp, index=ax) or bag.fcurves.new(dp, index=ax, group_name=grp)
            kp = c.keyframe_points.insert(float(frame), float(vals[ax]), options={"FAST"})
            kp.interpolation = "BEZIER"
            kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
            c.update()


def _write_world_matrix_and_key(
    target_obj,
    want_world,
    frame,
    *,
    bone_name="",
    key_location=True,
    key_rotation=True,
    blend=1.0,
    view_layer=None,
    prev_rot=None,
    bag=None,
):
    """Solve exact local basis transform to hit ``want_world`` (scale-safe, continuous rotation) and insert keys."""
    cur_world = _read_world_matrix(target_obj, bone_name=bone_name)
    alpha = max(0.0, min(1.0, float(blend)))
    if alpha < 1.0 - 1e-6:
        c_loc, c_rot, c_scl = cur_world.decompose()
        w_loc, w_rot, _ = want_world.decompose()
        goal = Matrix.LocRotScale(c_loc.lerp(w_loc, alpha), c_rot.slerp(w_rot, alpha), c_scl)
    else:
        goal = want_world.copy()

    ent, next_prev = _solve_local_basis_for_world(
        target_obj, goal, bone_name=bone_name,
        key_location=key_location, key_rotation=key_rotation, prev_rot=prev_rot,
    )
    if view_layer is not None:
        view_layer.update()
    if bag is not None:
        _write_key_to_bag(bag, ent, frame, bone_name=bone_name, key_location=key_location, key_rotation=key_rotation)
    else:
        if key_location:
            ent.keyframe_insert(data_path="location", frame=int(frame))
        if key_rotation:
            ent.keyframe_insert(data_path=_rot_data_path(ent), frame=int(frame))
    return next_prev


def _safe_target_slot(obj, live_name=None):
    """Find ``obj``'s own OBJECT Action slot without adopting another live object's slot."""
    ad = getattr(obj, "animation_data", None)
    if ad is None or ad.action is None:
        return None
    cur = getattr(ad, "action_slot", None)
    if cur is not None:
        return cur
    cand = anim_actions.auto_slot(ad.action, live_name or obj.name, getattr(ad, "last_slot_identifier", ""))
    if cand is None:
        return None
    for other in bpy.data.objects:
        if other == obj:
            continue
        o_ad = getattr(other, "animation_data", None)
        if o_ad is not None and o_ad.action == ad.action and getattr(o_ad, "action_slot", None) == cand:
            return None
    return cand


def _ensure_action_slot(obj, live_name=None):
    if obj.animation_data is None:
        obj.animation_data_create()
    ad = obj.animation_data
    created = None
    if ad.action is None:
        created = bpy.data.actions.new(f"{live_name or obj.name}_Action")
        ad.action = created
    if hasattr(ad, "action_slot") and ad.action is not None and ad.action_slot is None:
        cand = _safe_target_slot(obj, live_name=live_name)
        if cand is not None:
            ad.action_slot = cand
        elif hasattr(ad.action, "slots"):
            ad.action_slot = ad.action.slots.new(id_type="OBJECT", name=live_name or obj.name)
    return ad.action, created


def _measure_world_error_mm(actual_world, want_world):
    """Measure exact position error (mm) and geodesic rotation error (deg) via ``2*atan2(||v||, |w|)``."""
    a_loc, a_rot, _ = actual_world.decompose()
    w_loc, w_rot, _ = want_world.decompose()
    pos_err_mm = (a_loc - w_loc).length * 1000.0
    qa = (float(a_rot.w), float(a_rot.x), float(a_rot.y), float(a_rot.z))
    qw = (float(w_rot.w), float(w_rot.x), float(w_rot.y), float(w_rot.z))
    rot_err_deg = om.quat_angle_deg(qa, qw)
    return pos_err_mm, rot_err_deg


def _remove_object_and_own_action(obj):
    """Remove helper Empty and unlink/free any Action owned exclusively by it."""
    if obj is None:
        return
    ad = getattr(obj, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    if obj.name in bpy.data.objects:
        bpy.data.objects.remove(obj, do_unlink=True)
    if act is not None and act.name in bpy.data.actions and act.users == 0:
        bpy.data.actions.remove(act, do_unlink=True)


def create_temp_pivot(
    scene,
    target_obj,
    bone_name="",
    *,
    pivot_source="CURSOR",
    pivot_xyz=None,
    view_layer=None,
):
    """Create a temporary world-space pivot empty linked to ``target_obj`` (and optional ``bone_name``)."""
    _guard_pivot_target(target_obj, bone_name=bone_name)
    vl = view_layer or scene.view_layers[0]
    vl.update()
    cur_world = _read_world_matrix(target_obj, bone_name=bone_name)

    if pivot_xyz is not None:
        piv_pos = Vector((float(pivot_xyz[0]), float(pivot_xyz[1]), float(pivot_xyz[2])))
    elif str(pivot_source).upper() == "FLOOR":
        piv_pos = Vector((cur_world.translation.x, cur_world.translation.y, 0.0))
    elif str(pivot_source).upper() == "TARGET":
        piv_pos = cur_world.translation.copy()
    else:
        piv_pos = scene.cursor.location.copy()

    suffix = f"{target_obj.name}_{bone_name}" if bone_name else target_obj.name
    piv_name = f"{tmath.TEMP_PIVOT_PREFIX}{suffix}"
    existing = bpy.data.objects.get(piv_name)
    if existing is not None:
        _remove_object_and_own_action(existing)

    piv = bpy.data.objects.new(piv_name, None)
    piv.empty_display_type = "ARROWS"
    piv.empty_display_size = 0.25
    piv.location = piv_pos
    piv.rotation_mode = "XYZ"
    piv.rotation_euler = (0.0, 0.0, 0.0)
    scene.collection.objects.link(piv)
    vl.update()

    meta = {
        "target_object": target_obj.name,
        "bone_name": bone_name or "",
        "origin_frame": int(scene.frame_current),
        "initial_pos": [float(piv_pos.x), float(piv_pos.y), float(piv_pos.z)],
        "initial_matrix": [list(row) for row in piv.matrix_world],
    }
    piv[_TEMP_PIVOT_META] = json.dumps(meta, separators=(",", ":"))
    return {
        "pivot_object": piv.name,
        "target_object": target_obj.name,
        "bone_name": bone_name or "",
        "pivot_xyz": [round(float(c), 5) for c in piv_pos],
    }


def apply_temp_pivot_transform(
    scene,
    target_obj,
    *,
    bone_name="",
    pivot_xyz=(0.0, 0.0, 0.0),
    delta_location=(0.0, 0.0, 0.0),
    delta_rotation_euler_deg=(0.0, 0.0, 0.0),
    frame_start=1,
    frame_end=24,
    frame_step=1,
    falloff_frames=0,
    key_location=True,
    key_rotation=True,
    view_layer=None,
    live_name=None,
):
    """Transform ``target_obj`` (or ``bone_name``) rigidly around ``pivot_xyz`` across frames with smooth falloff."""
    _guard_pivot_target(target_obj, bone_name=bone_name)
    vl = view_layer or scene.view_layers[0]
    fs, fe = int(frame_start), int(frame_end)
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")
    step = max(1, int(frame_step))
    frames = list(range(fs, fe + 1, step))
    if fe not in frames:
        frames.append(fe)

    piv = Vector((float(pivot_xyz[0]), float(pivot_xyz[1]), float(pivot_xyz[2])))
    dloc = Vector((float(delta_location[0]), float(delta_location[1]), float(delta_location[2])))
    drot = Euler((
        math.radians(float(delta_rotation_euler_deg[0])),
        math.radians(float(delta_rotation_euler_deg[1])),
        math.radians(float(delta_rotation_euler_deg[2])),
    ), "XYZ")

    orig_frame = int(scene.frame_current)
    saved_want = {}
    _action, created_action = _ensure_action_slot(target_obj, live_name=live_name)
    bag = anim_channels.absolute_channelbag(target_obj, ensure=True)
    ent = target_obj.pose.bones[bone_name] if (target_obj.type == "ARMATURE" and bone_name) else target_obj
    prefix = f'pose.bones["{bone_name}"].' if bone_name else ""
    rpath = _rot_data_path(ent)
    had_loc = any(
        (fc := bag.fcurves.find(prefix + "location", index=ax)) is not None and len(fc.keyframe_points) > 0
        for ax in range(3)
    )
    had_rot = any(
        (fc := bag.fcurves.find(prefix + rpath, index=ax)) is not None and len(fc.keyframe_points) > 0
        for ax in range(len(getattr(ent, rpath)))
    )
    need_before_guard = fs > int(scene.frame_start)
    need_after_guard = fe < int(scene.frame_end)
    ext_before_m = ext_after_m = None
    try:
        if need_before_guard and ((key_location and not had_loc) or (key_rotation and not had_rot)):
            scene.frame_set(fs - 1)
            vl.update()
            ext_before_m = _read_world_matrix(target_obj, bone_name=bone_name)
        for f in frames:
            scene.frame_set(f)
            vl.update()
            m_orig = _read_world_matrix(target_obj, bone_name=bone_name)
            w = tmath.range_falloff_weight(f, fs, fe, falloff_frames=falloff_frames)
            r_w = Euler((drot.x * w, drot.y * w, drot.z * w), "XYZ").to_matrix().to_4x4()
            t_piv = Matrix.Translation(piv)
            t_loc = Matrix.Translation(dloc * w)
            saved_want[f] = t_loc @ t_piv @ r_w @ t_piv.inverted() @ m_orig
        if need_after_guard and ((key_location and not had_loc) or (key_rotation and not had_rot)):
            scene.frame_set(fe + 1)
            vl.update()
            ext_after_m = _read_world_matrix(target_obj, bone_name=bone_name)

        prev_rot = None
        if ext_before_m is not None:
            scene.frame_set(fs - 1)
            vl.update()
            prev_rot = _write_world_matrix_and_key(
                target_obj, ext_before_m, fs - 1, bone_name=bone_name,
                key_location=(key_location and not had_loc), key_rotation=(key_rotation and not had_rot),
                view_layer=vl, prev_rot=prev_rot, bag=bag,
            )
        for f in frames:
            scene.frame_set(f)
            vl.update()
            prev_rot = _write_world_matrix_and_key(
                target_obj, saved_want[f], f, bone_name=bone_name,
                key_location=key_location, key_rotation=key_rotation,
                view_layer=vl, prev_rot=prev_rot, bag=bag,
            )
        if ext_after_m is not None:
            scene.frame_set(fe + 1)
            vl.update()
            _write_world_matrix_and_key(
                target_obj, ext_after_m, fe + 1, bone_name=bone_name,
                key_location=(key_location and not had_loc), key_rotation=(key_rotation and not had_rot),
                view_layer=vl, prev_rot=prev_rot, bag=bag,
            )

        max_err_mm = max_rot_deg = 0.0
        for f in frames:
            scene.frame_set(f)
            vl.update()
            pe, re_deg = _measure_world_error_mm(_read_world_matrix(target_obj, bone_name=bone_name), saved_want[f])
            max_err_mm = max(max_err_mm, pe)
            max_rot_deg = max(max_rot_deg, re_deg)
    finally:
        scene.frame_set(orig_frame)
        vl.update()

    pos_tol_mm = om.position_tolerance_m(tuple(piv)) * 1000.0
    return {
        "target_object": target_obj.name,
        "bone_name": bone_name or "",
        "pivot_xyz": [round(float(c), 5) for c in piv],
        "frames_baked": len(frames),
        "max_err_mm": round(max_err_mm, 4),
        "max_rot_err_deg": round(max_rot_deg, 4),
        "pos_tol_mm": round(pos_tol_mm, 4),
        "created_action": created_action,
    }


def bake_temp_pivot(
    scene,
    pivot_obj,
    *,
    frame_start=None,
    frame_end=None,
    frame_step=1,
    falloff_frames=0,
    cleanup=True,
    view_layer=None,
):
    """Bake a temporary pivot Empty's transform back onto its target using pivot-centered falloff."""
    if pivot_obj is None or _TEMP_PIVOT_META not in pivot_obj:
        raise ValueError("Selected object is not an Angelo Temporary Pivot")
    meta = json.loads(pivot_obj[_TEMP_PIVOT_META])
    target_obj = bpy.data.objects.get(meta["target_object"])
    if target_obj is None:
        raise ValueError(f"Temp pivot target {meta['target_object']!r} no longer exists")
    bone_name = str(meta.get("bone_name") or "")
    _guard_pivot_target(target_obj, bone_name=bone_name)

    m_piv_init = Matrix(meta["initial_matrix"])
    p_init, q_init, _ = m_piv_init.decompose()
    q_init_inv = q_init.inverted()

    vl = view_layer or scene.view_layers[0]
    fs = int(scene.frame_start if frame_start is None else frame_start)
    fe = int(scene.frame_end if frame_end is None else frame_end)
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")
    step = max(1, int(frame_step))
    frames = list(range(fs, fe + 1, step))
    if fe not in frames:
        frames.append(fe)

    orig_frame = int(scene.frame_current)
    saved_want = {}
    _action, created_action = _ensure_action_slot(target_obj)
    bag = anim_channels.absolute_channelbag(target_obj, ensure=True)
    try:
        for f in frames:
            scene.frame_set(f)
            vl.update()
            m_orig = _read_world_matrix(target_obj, bone_name=bone_name)
            p_cur, q_cur, _ = pivot_obj.matrix_world.decompose()
            w = tmath.range_falloff_weight(f, fs, fe, falloff_frames=falloff_frames)
            # Pivot-centered falloff: rotate around p_init and translate by (p_cur - p_init) * w.
            q_delta = (q_cur @ q_init_inv).normalized()
            q_w = Quaternion((1.0, 0.0, 0.0, 0.0)).slerp(q_delta, w)
            d_slide = (p_cur - p_init) * w
            t_piv = Matrix.Translation(p_init)
            t_loc = Matrix.Translation(d_slide)
            saved_want[f] = t_loc @ t_piv @ q_w.to_matrix().to_4x4() @ t_piv.inverted() @ m_orig

        prev_rot = None
        for f in frames:
            scene.frame_set(f)
            vl.update()
            prev_rot = _write_world_matrix_and_key(
                target_obj, saved_want[f], f, bone_name=bone_name,
                view_layer=vl, prev_rot=prev_rot, bag=bag,
            )

        max_err_mm = max_rot_deg = 0.0
        for f in frames:
            scene.frame_set(f)
            vl.update()
            pe, re_deg = _measure_world_error_mm(_read_world_matrix(target_obj, bone_name=bone_name), saved_want[f])
            max_err_mm = max(max_err_mm, pe)
            max_rot_deg = max(max_rot_deg, re_deg)
    finally:
        scene.frame_set(orig_frame)
        vl.update()

    piv_name = pivot_obj.name
    if cleanup:
        _remove_object_and_own_action(pivot_obj)

    pos_tol_mm = om.position_tolerance_m(tuple(p_init)) * 1000.0
    return {
        "pivot_object": piv_name,
        "target_object": target_obj.name,
        "bone_name": bone_name,
        "frames_baked": len(frames),
        "max_err_mm": round(max_err_mm, 4),
        "max_rot_err_deg": round(max_rot_deg, 4),
        "pos_tol_mm": round(pos_tol_mm, 4),
        "cleaned_up": bool(cleanup),
        "created_action": created_action,
    }


def _find_temp_pivot_in_scene(scene, active_obj=None):
    if active_obj is not None and _TEMP_PIVOT_META in active_obj:
        return active_obj
    for obj in getattr(scene, "objects", ()):
        if _TEMP_PIVOT_META in obj:
            return obj
    return None
