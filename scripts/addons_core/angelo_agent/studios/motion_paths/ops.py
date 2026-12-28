# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender dispatch for ``motion_path_ops`` (Editable 3D Motion Paths on Blender 5.3 ChannelBags)."""

from __future__ import annotations

import json
import time
import numpy as np

from .._shared.fcurve_io import ensure_fcurve, find_fcurve, has_drivers_on_path
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .path_math import (
    compute_arc_metrics,
    even_arc_length_sample_dense,
    normalize_3d_handle_times,
    retime_frame_numbers,
    smooth_spatial_arc,
)
from .spec import MOTION_PATH_SCHEMA

_ALLOWED_MOTION_PATH_KEYS = frozenset(MOTION_PATH_SCHEMA["properties"].keys())


def _resolve_target(context, p):
    scene = context.scene
    tname = p.get("target")
    obj = scene.objects.get(tname) if tname else getattr(context, "active_object", None)
    if obj is None:
        return None, "", "", None
    req_bone = str(p.get("bone") or "").strip()
    bone = req_bone
    if obj.type == "ARMATURE":
        if not bone and getattr(obj.data, "bones", None) and obj.data.bones.active is not None:
            bone = obj.data.bones.active.name
        if bone and bone not in obj.pose.bones:
            return obj, bone, "", f"Pose bone {bone!r} not found on armature '{obj.name}'"
    data_path = f"pose.bones[{json.dumps(bone)}].location" if (obj.type == "ARMATURE" and bone) else "location"
    return obj, bone, data_path, None


def _static_local_location(obj, bone):
    if obj.type == "ARMATURE" and bone and bone in obj.pose.bones:
        loc = obj.pose.bones[bone].location
        return (float(loc.x), float(loc.y), float(loc.z))
    loc = obj.location
    return (float(loc.x), float(loc.y), float(loc.z))


def _is_target_constrained_or_driven(obj, bone, data_path):
    if has_drivers_on_path(obj, data_path):
        return True, "Target location is driven by animation drivers (read-only)"
    cons = obj.pose.bones[bone].constraints if (obj.type == "ARMATURE" and bone and bone in obj.pose.bones) else obj.constraints
    for c in cons:
        if not getattr(c, "mute", False) and float(getattr(c, "influence", 1.0)) > 0.0 and c.type in {"IK", "COPY_LOCATION", "COPY_TRANSFORMS", "CHILD_OF", "FOLLOW_PATH"}:
            return True, f"Target is controlled by active constraint '{c.name}' ({c.type}); bake or mute constraint first"
    return False, ""


def _read_xyz_keys(obj, bone, data_path, frame_start=None, frame_end=None):
    """Read synchronized keyframe frames and local 3D positions (falling back to static channel value, NOT 0.0!)."""
    fcs = [find_fcurve(obj, data_path, ax) for ax in range(3)]
    static_loc = _static_local_location(obj, bone)
    frame_set = set()
    for fc in fcs:
        if fc is not None:
            for kp in fc.keyframe_points:
                fr = round(float(kp.co.x), 3)
                if frame_start is not None and fr < float(frame_start) - 1e-3:
                    continue
                if frame_end is not None and fr > float(frame_end) + 1e-3:
                    continue
                frame_set.add(fr)
    frames = sorted(frame_set)
    pts = []
    for fr in frames:
        xyz = [float(fcs[ax].evaluate(fr)) if fcs[ax] is not None else static_loc[ax] for ax in range(3)]
        pts.append(xyz)
    return frames, np.array(pts, dtype=np.float64) if pts else np.zeros((0, 3), dtype=np.float64), fcs, static_loc


def _local_to_world_mat_current(dg, obj, bone):
    """Evaluate exact channel-local -> world matrix for ``obj`` / pose bone at current scene depsgraph frame."""
    from mathutils import Matrix

    eval_obj = obj.evaluated_get(dg)
    if eval_obj.type == "ARMATURE" and bone and bone in eval_obj.pose.bones:
        pb = eval_obj.pose.bones[bone]
        if pb.parent is not None:
            parent_world = eval_obj.matrix_world @ pb.parent.matrix
            rel_rest = pb.parent.bone.matrix_local.inverted_safe() @ pb.bone.matrix_local
            return parent_world @ rel_rest
        return eval_obj.matrix_world @ pb.bone.matrix_local
    if eval_obj.parent is not None:
        return eval_obj.parent.matrix_world @ eval_obj.matrix_parent_inverse
    return Matrix.Identity(4)


def _eval_l2w_for_frames(scene, obj, bone, frames):
    """Evaluate per-frame local-to-world matrices so animated parents & posed rigs convert accurately."""
    import bpy
    from mathutils import Matrix

    if not frames:
        return []
    # Fast path: unparented non-armature objects always have identity local->world for location channels!
    if obj.type != "ARMATURE" and obj.parent is None:
        ident = Matrix.Identity(4)
        return [ident] * len(frames)

    orig_frame = int(scene.frame_current)
    orig_sub = float(getattr(scene, "frame_subframe", 0.0))
    mats = []
    try:
        for fr in frames:
            fi = int(math.floor(float(fr)))
            sf = max(0.0, min(0.9999, float(fr) - fi))
            scene.frame_set(fi, subframe=sf)
            dg = bpy.context.evaluated_depsgraph_get()
            mats.append(_local_to_world_mat_current(dg, obj, bone).copy())
    finally:
        scene.frame_set(orig_frame, subframe=orig_sub)
    return mats


def _snapshot_key_metadata(fcs, frames):
    """Preserve existing interpolation & handle styles/offsets per axis and frame."""
    meta = [{} for _ in range(3)]
    for ax, fc in enumerate(fcs):
        if fc is None:
            continue
        for fr in frames:
            kp = next((k for k in fc.keyframe_points if abs(float(k.co.x) - fr) < 1e-2), None)
            if kp is not None:
                meta[ax][fr] = {
                    "interp": str(kp.interpolation),
                    "hl_type": str(kp.handle_left_type),
                    "hr_type": str(kp.handle_right_type),
                    "hl_dx": float(kp.handle_left[0] - kp.co.x),
                    "hl_dy": float(kp.handle_left[1] - kp.co.y),
                    "hr_dx": float(kp.handle_right[0] - kp.co.x),
                    "hr_dy": float(kp.handle_right[1] - kp.co.y),
                }
    return meta


import math  # noqa: E402


def apply_motion_path_ops(context, operation):
    """Execute ``motion_path_ops`` live via Blender 5.3 ChannelBags."""
    import bpy
    from mathutils import Vector

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    key_err = validate_allowed_keys(p, _ALLOWED_MOTION_PATH_KEYS, "motion_path_ops")
    if key_err is not None:
        return key_err
    op = str(p.get("operation") or "SAMPLE_PATH").upper()
    scene = context.scene

    obj, bone, data_path, bone_err = _resolve_target(context, p)
    if obj is None:
        return make_error_receipt("motion_path_ops", "NOT_FOUND", "Target object not found", field="target")
    if bone_err is not None:
        return make_error_receipt("motion_path_ops", "NOT_FOUND", bone_err, field="bone")

    if op == "SAMPLE_PATH":
        fs = p.get("frame_start")
        fe = p.get("frame_end")
        key_frames, key_local, fcs, static_loc = _read_xyz_keys(obj, bone, data_path, fs, fe)
        if not key_frames:
            f0 = int(fs) if fs is not None else int(scene.frame_start)
            f1 = int(fe) if fe is not None else min(int(scene.frame_end), f0 + 24)
            sample_frames = list(range(f0, max(f0, f1) + 1))
        else:
            f0 = int(fs) if fs is not None else int(round(key_frames[0]))
            f1 = int(fe) if fe is not None else int(round(key_frames[-1]))
            sample_frames = list(range(f0, max(f0, f1) + 1))

        sample_l2w = _eval_l2w_for_frames(scene, obj, bone, sample_frames)
        sample_world = []
        for fr, l2w in zip(sample_frames, sample_l2w):
            loc_l = Vector((
                float(fcs[0].evaluate(fr)) if fcs[0] is not None else static_loc[0],
                float(fcs[1].evaluate(fr)) if fcs[1] is not None else static_loc[1],
                float(fcs[2].evaluate(fr)) if fcs[2] is not None else static_loc[2],
            ))
            wp = l2w @ loc_l
            sample_world.append([round(float(wp.x), 5), round(float(wp.y), 5), round(float(wp.z), 5)])

        key_l2w = _eval_l2w_for_frames(scene, obj, bone, key_frames)
        key_world = []
        for fr, kl, l2w in zip(key_frames, key_local, key_l2w):
            wp = l2w @ Vector((float(kl[0]), float(kl[1]), float(kl[2])))
            key_world.append({"frame": fr, "world": [round(float(wp.x), 5), round(float(wp.y), 5), round(float(wp.z), 5)]})

        locked, lock_reason = _is_target_constrained_or_driven(obj, bone, data_path)
        metrics = compute_arc_metrics(sample_world, sample_frames, max_speeds_returned=128)
        return make_measured_receipt(
            "motion_path_ops", op,
            measured={
                "target": obj.name,
                "bone": bone or None,
                "data_path": data_path,
                "editable": not locked,
                "read_only_reason": lock_reason or None,
                "frame_start": f0,
                "frame_end": f1,
                "key_count": len(key_world),
                "keys": key_world,
                "sample_count": len(sample_world),
                **metrics,
            },
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SET_DISPLAY":
        show = bool(p.get("show_overlay", True))
        show_handles = bool(p.get("show_handles", True))
        overlay_available = not bool(bpy.app.background)
        if overlay_available:
            try:
                from ... import animator_trails_ghost as tg
                if show:
                    fs = int(p["frame_start"]) if p.get("frame_start") is not None else int(scene.frame_start)
                    fe = int(p["frame_end"]) if p.get("frame_end") is not None else int(scene.frame_end)
                    res = tg.sample_bone_motion_trail(
                        scene, obj, bone_name=bone, frame_start=fs, frame_end=fe,
                        view_layer=context.view_layer, space=str(p.get("space") or "WORLD"),
                    )
                    tg.install_ghost_overlay(trail=res)
                    tg.set_speed_labels_enabled(bool(p.get("show_frame_numbers", True)))
                else:
                    tg.clear_ghost_overlay()
            except Exception as err:
                return make_error_receipt("motion_path_ops", "OVERLAY_ERROR", f"Failed to update motion path overlay: {err}")
        obj["angelo_motion_path_display"] = show
        obj["angelo_motion_path_show_handles"] = show_handles
        return make_measured_receipt(
            "motion_path_ops", op,
            measured={
                "target": obj.name, "bone": bone or None,
                "show_overlay": show, "show_handles": show_handles,
                "overlay_available": overlay_available,
            },
            changed=[{"name": obj.name, "type": obj.type}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    locked, lock_reason = _is_target_constrained_or_driven(obj, bone, data_path)
    if locked:
        return make_error_receipt("motion_path_ops", "READ_ONLY", lock_reason, field="target")

    if op == "EDIT_KEY":
        fr = p.get("frame")
        if fr is None:
            fr = int(scene.frame_current)
        fr_f = float(fr)
        wp = p.get("world_position")
        hl = p.get("handle_left_world")
        hr = p.get("handle_right_world")
        if wp is None and hl is None and hr is None:
            return make_error_receipt("motion_path_ops", "VALIDATION", "EDIT_KEY requires world_position, handle_left_world, or handle_right_world", field="world_position")

        existing_frames, _, existing_fcs, static_loc = _read_xyz_keys(obj, bone, data_path)
        prev_f = max((f for f in existing_frames if f < fr_f - 1e-3), default=None)
        next_f = min((f for f in existing_frames if f > fr_f + 1e-3), default=None)
        t_left, t_right = normalize_3d_handle_times(fr_f, prev_f, next_f)

        l2w = _eval_l2w_for_frames(scene, obj, bone, [fr_f])[0]
        w2l = l2w.inverted_safe()
        loc_l = w2l @ Vector(wp) if wp is not None else None
        hl_l = w2l @ Vector(hl) if hl is not None else None
        hr_l = w2l @ Vector(hr) if hr is not None else None
        handles_normalized = False

        for ax in range(3):
            fc = ensure_fcurve(obj, data_path, index=ax, action_name=f"{obj.name}_MotionPath")
            kp = next((k for k in fc.keyframe_points if abs(float(k.co.x) - fr_f) < 1e-2), None)
            if kp is None:
                val = float(loc_l[ax]) if loc_l is not None else (float(existing_fcs[ax].evaluate(fr_f)) if existing_fcs[ax] is not None else static_loc[ax])
                kp = fc.keyframe_points.insert(fr_f, val)
                kp.interpolation = "BEZIER"
            elif loc_l is not None:
                kp.co_ui = (fr_f, float(loc_l[ax]))
            if hl_l is not None or hr_l is not None:
                kp.interpolation = "BEZIER"
                kp.handle_left_type = "FREE"
                kp.handle_right_type = "FREE"
                if hl_l is not None:
                    kp.handle_left = (t_left, float(hl_l[ax]))
                if hr_l is not None:
                    kp.handle_right = (t_right, float(hr_l[ax]))
                handles_normalized = True
            fc.update()

        warnings = [{"code": "HANDLES_TIME_NORMALIZED", "t_left": round(t_left, 3), "t_right": round(t_right, 3)}] if handles_normalized else []
        return make_measured_receipt(
            "motion_path_ops", op,
            measured={"target": obj.name, "bone": bone or None, "frame": fr_f, "world_position": wp, "handles_normalized": handles_normalized},
            changed=[{"name": obj.name, "type": obj.type}],
            warnings=warnings,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    frames, local_pts, fcs, static_loc = _read_xyz_keys(obj, bone, data_path, p.get("frame_start"), p.get("frame_end"))
    if len(frames) < 2:
        return make_error_receipt("motion_path_ops", "VALIDATION", f"Need at least 2 location keyframes on '{obj.name}' for {op}", field="target")

    l2w_list = _eval_l2w_for_frames(scene, obj, bone, frames)
    world_pts = np.array(
        [tuple(l2w @ Vector((float(pt[0]), float(pt[1]), float(pt[2])))) for l2w, pt in zip(l2w_list, local_pts)],
        dtype=np.float64,
    )
    before_metrics = compute_arc_metrics(world_pts, frames, max_speeds_returned=128)
    key_meta = _snapshot_key_metadata(fcs, frames)
    existing_axes = [ax for ax in range(3) if fcs[ax] is not None]

    if op == "SMOOTH_ARC":
        new_world = smooth_spatial_arc(
            world_pts,
            strength=float(p.get("strength", 0.5)),
            iterations=int(p.get("iterations", 3)),
            pin_endpoints=bool(p.get("pin_endpoints", True)),
        )
        new_frames = list(frames)
        src_frames_order = list(frames)
    elif op == "EVEN_SPACING":
        # Sample dense Blender Bezier F-Curves so curved arcs are preserved instead of chord-flattened!
        n_dense = max(64, len(frames) * 16)
        dense_f = np.linspace(float(frames[0]), float(frames[-1]), n_dense)
        dense_l2w = _eval_l2w_for_frames(scene, obj, bone, dense_f.tolist())
        dense_w = np.empty((n_dense, 3), dtype=np.float64)
        for i, (fr, l2w) in enumerate(zip(dense_f, dense_l2w)):
            lv = Vector((
                float(fcs[0].evaluate(float(fr))) if fcs[0] is not None else static_loc[0],
                float(fcs[1].evaluate(float(fr))) if fcs[1] is not None else static_loc[1],
                float(fcs[2].evaluate(float(fr))) if fcs[2] is not None else static_loc[2],
            ))
            dense_w[i] = tuple(l2w @ lv)
        new_world = even_arc_length_sample_dense(dense_w, dense_f, frames)
        new_frames = list(frames)
        src_frames_order = list(frames)
    elif op == "RETIME":
        retimed = retime_frame_numbers(
            frames,
            curve=str(p.get("retime_curve") or "EASE_IN_OUT"),
            new_start=p.get("new_frame_start"),
            new_end=p.get("new_frame_end"),
        )
        # Sort ascending by new frame so REVERSE and non-monotonic ranges keep valid sorted curves & finite speeds!
        paired = sorted(zip(retimed, world_pts, frames), key=lambda item: item[0])
        new_frames = [item[0] for item in paired]
        new_world = np.array([item[1] for item in paired], dtype=np.float64)
        src_frames_order = [item[2] for item in paired]
    else:
        return make_error_receipt("motion_path_ops", "UNSUPPORTED_OP", f"Unknown motion_path_ops op: {op}", field="operation")

    # Guard against retiming onto frames occupied by untouched out-of-range keys!
    old_set = set(frames)
    if op == "RETIME":
        for ax in existing_axes:
            fc = fcs[ax]
            untouched_frames = [
                round(float(kp.co.x), 3) for kp in fc.keyframe_points
                if not any(abs(float(kp.co.x) - f) < 1e-2 for f in old_set)
            ]
            for nf in new_frames:
                if any(abs(nf - uf) < 1e-2 for uf in untouched_frames):
                    return make_error_receipt(
                        "motion_path_ops", "FRAME_COLLISION",
                        f"Retimed keyframe at frame {nf} collides with an existing keyframe outside the edited range.",
                        field="new_frame_start",
                    )

    # Convert back to local space using per-frame evaluated matrices at the destination frames!
    dst_l2w_list = _eval_l2w_for_frames(scene, obj, bone, new_frames)
    new_local = [
        l2w.inverted_safe() @ Vector((float(wp[0]), float(wp[1]), float(wp[2])))
        for l2w, wp in zip(dst_l2w_list, new_world)
    ]

    # Write ONLY existing keyed axes (or axes whose local value actually changed from static_loc) so unkeyed axes never jump to 0!
    axes_to_write = list(existing_axes)
    for ax in range(3):
        if ax not in axes_to_write:
            if any(abs(float(nl[ax]) - static_loc[ax]) > 1e-5 for nl in new_local):
                axes_to_write.append(ax)

    for ax in axes_to_write:
        fc = ensure_fcurve(obj, data_path, index=ax, action_name=f"{obj.name}_MotionPath")
        to_rem = [kp for kp in list(fc.keyframe_points) if any(abs(float(kp.co.x) - f) < 1e-2 for f in old_set)]
        for kp in reversed(to_rem):
            fc.keyframe_points.remove(kp)
        for fr_new, nl, fr_orig in zip(new_frames, new_local, src_frames_order):
            kp = fc.keyframe_points.insert(float(fr_new), float(nl[ax]))
            md = key_meta[ax].get(fr_orig)
            if md is not None:
                kp.interpolation = md["interp"]
                kp.handle_left_type = md["hl_type"]
                kp.handle_right_type = md["hr_type"]
                if md["hl_type"] in {"FREE", "ALIGNED"}:
                    kp.handle_left = (float(fr_new) + md["hl_dx"], float(nl[ax]) + md["hl_dy"])
                if md["hr_type"] in {"FREE", "ALIGNED"}:
                    kp.handle_right = (float(fr_new) + md["hr_dx"], float(nl[ax]) + md["hr_dy"])
            else:
                kp.interpolation = "BEZIER"
        fc.update()

    after_metrics = compute_arc_metrics(new_world, new_frames, max_speeds_returned=128)
    return make_measured_receipt(
        "motion_path_ops", op,
        measured={
            "target": obj.name,
            "bone": bone or None,
            "keys_modified": len(new_frames),
            "axes_written": axes_to_write,
            "before": before_metrics,
            "after": after_metrics,
        },
        changed=[{"name": obj.name, "type": obj.type}],
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )
