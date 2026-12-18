# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Temporary Pivot creation/transform/bake and shared world-matrix helpers for Angelo Animator Pack."""

import json
import math

import bpy
from mathutils import Euler, Matrix, Vector

from . import animator_tools_math as tmath

_TEMP_PIVOT_META = "angelo_temp_pivot_v1"


def _check_not_linked(obj):
    if obj is None:
        raise ValueError("Target object is required")
    for blk in (obj, getattr(obj, "data", None)):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise ValueError(f"Object {obj.name!r} comes from a linked or overridden library")


def _rot_data_path(entity):
    mode = getattr(entity, "rotation_mode", "XYZ")
    if mode == "QUATERNION":
        return "rotation_quaternion"
    if mode == "AXIS_ANGLE":
        return "rotation_axis_angle"
    return "rotation_euler"


def _read_world_matrix(target_obj, bone_name=""):
    if target_obj.type == "ARMATURE" and bone_name:
        pb = target_obj.pose.bones.get(bone_name)
        if pb is None:
            raise ValueError(f"Bone {bone_name!r} not found on armature {target_obj.name!r}")
        return (target_obj.matrix_world @ pb.matrix).copy()
    return target_obj.matrix_world.copy()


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
):
    """Solve exact local basis transform to hit ``want_world`` (even under parents/constraints) and insert keys."""
    cur_world = _read_world_matrix(target_obj, bone_name=bone_name)
    alpha = max(0.0, min(1.0, float(blend)))
    if alpha < 1.0 - 1e-6:
        pos = cur_world.translation.lerp(want_world.translation, alpha)
        rot = cur_world.to_quaternion().slerp(want_world.to_quaternion(), alpha)
        scl = cur_world.to_scale().lerp(want_world.to_scale(), alpha)
        goal = Matrix.LocRotScale(pos, rot, scl)
    else:
        goal = want_world.copy()

    if not key_location or not key_rotation:
        g_pos = goal.translation if key_location else cur_world.translation
        g_rot = goal.to_quaternion() if key_rotation else cur_world.to_quaternion()
        goal = Matrix.LocRotScale(g_pos, g_rot, cur_world.to_scale())

    if target_obj.type == "ARMATURE" and bone_name:
        pb = target_obj.pose.bones[bone_name]
        m_basis_now = pb.matrix_basis.copy()
        pb.matrix_basis = m_basis_now @ cur_world.inverted_safe() @ goal
        if view_layer is not None:
            view_layer.update()
        if key_location:
            pb.keyframe_insert(data_path="location", frame=int(frame))
        if key_rotation:
            pb.keyframe_insert(data_path=_rot_data_path(pb), frame=int(frame))
    else:
        target_obj.matrix_world = goal
        if view_layer is not None:
            view_layer.update()
        if key_location:
            target_obj.keyframe_insert(data_path="location", frame=int(frame))
        if key_rotation:
            target_obj.keyframe_insert(data_path=_rot_data_path(target_obj), frame=int(frame))


def _ensure_action_slot(obj):
    if obj.animation_data is None:
        obj.animation_data_create()
    ad = obj.animation_data
    created = None
    if ad.action is None:
        created = bpy.data.actions.new(f"{obj.name}_Action")
        ad.action = created
    if hasattr(ad, "action_slot") and ad.action is not None and ad.action_slot is None:
        slots = getattr(ad.action, "slots", None)
        if slots is not None:
            for sl in slots:
                if getattr(sl, "target_id_type", "OBJECT") == "OBJECT":
                    ad.action_slot = sl
                    break
            if ad.action_slot is None:
                ad.action_slot = slots.new(id_type="OBJECT", name=obj.name)
    return ad.action, created


def _measure_world_error_mm(actual_world, want_world):
    pos_err_mm = (actual_world.translation - want_world.translation).length * 1000.0
    q_a = actual_world.to_quaternion().normalized()
    q_w = want_world.to_quaternion().normalized()
    dot = max(-1.0, min(1.0, abs(q_a.dot(q_w))))
    rot_err_deg = math.degrees(2.0 * math.acos(dot))
    return pos_err_mm, rot_err_deg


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
    _check_not_linked(target_obj)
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
        bpy.data.objects.remove(existing, do_unlink=True)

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
):
    """Transform ``target_obj`` (or ``bone_name``) rigidly around ``pivot_xyz`` across frames with smooth falloff."""
    _check_not_linked(target_obj)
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
    _action, created_action = _ensure_action_slot(target_obj)
    try:
        for f in frames:
            scene.frame_set(f)
            vl.update()
            m_orig = _read_world_matrix(target_obj, bone_name=bone_name)
            w = tmath.range_falloff_weight(f, fs, fe, falloff_frames=falloff_frames)
            r_w = Euler((drot.x * w, drot.y * w, drot.z * w), "XYZ").to_matrix().to_4x4()
            t_piv = Matrix.Translation(piv)
            t_loc = Matrix.Translation(dloc * w)
            saved_want[f] = t_loc @ t_piv @ r_w @ t_piv.inverted() @ m_orig

        for f in frames:
            scene.frame_set(f)
            vl.update()
            _write_world_matrix_and_key(
                target_obj, saved_want[f], f, bone_name=bone_name,
                key_location=key_location, key_rotation=key_rotation, view_layer=vl,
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

    return {
        "target_object": target_obj.name,
        "bone_name": bone_name or "",
        "pivot_xyz": [round(float(c), 5) for c in piv],
        "frames_baked": len(frames),
        "max_err_mm": round(max_err_mm, 4),
        "max_rot_err_deg": round(max_rot_deg, 4),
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
    """Bake an animated or posed temporary pivot empty's world delta back onto its bound bone/object."""
    if pivot_obj is None or _TEMP_PIVOT_META not in pivot_obj:
        raise ValueError("Selected object is not an Angelo Temporary Pivot")
    meta = json.loads(pivot_obj[_TEMP_PIVOT_META])
    target_obj = bpy.data.objects.get(meta["target_object"])
    if target_obj is None:
        raise ValueError(f"Temp pivot target {meta['target_object']!r} no longer exists")
    _check_not_linked(target_obj)
    bone_name = str(meta.get("bone_name") or "")
    m_piv_init_inv = Matrix(meta["initial_matrix"]).inverted_safe()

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
    try:
        for f in frames:
            scene.frame_set(f)
            vl.update()
            m_orig = _read_world_matrix(target_obj, bone_name=bone_name)
            delta_m = pivot_obj.matrix_world.copy() @ m_piv_init_inv
            w = tmath.range_falloff_weight(f, fs, fe, falloff_frames=falloff_frames)
            if w < 1.0 - 1e-6:
                pos = Vector((0.0, 0.0, 0.0)).lerp(delta_m.translation, w)
                rot = Matrix.Identity(3).to_quaternion().slerp(delta_m.to_quaternion(), w)
                delta_w = Matrix.LocRotScale(pos, rot, Vector((1.0, 1.0, 1.0)))
            else:
                delta_w = delta_m
            saved_want[f] = delta_w @ m_orig

        for f in frames:
            scene.frame_set(f)
            vl.update()
            _write_world_matrix_and_key(target_obj, saved_want[f], f, bone_name=bone_name, view_layer=vl)

        max_err_mm = 0.0
        for f in frames:
            scene.frame_set(f)
            vl.update()
            pe, _ = _measure_world_error_mm(_read_world_matrix(target_obj, bone_name=bone_name), saved_want[f])
            max_err_mm = max(max_err_mm, pe)
    finally:
        scene.frame_set(orig_frame)
        vl.update()

    piv_name = pivot_obj.name
    if cleanup and pivot_obj.name in bpy.data.objects:
        bpy.data.objects.remove(pivot_obj, do_unlink=True)

    return {
        "pivot_object": piv_name,
        "target_object": target_obj.name,
        "bone_name": bone_name,
        "frames_baked": len(frames),
        "max_err_mm": round(max_err_mm, 4),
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
