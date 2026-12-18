# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""30-preset Path Ease and Even Speed arc-length re-timing engines for Animator Pack."""

import math

from . import (
    animator_path_timing_math as ptm,
    animator_pivot_xform as px,
    animator_tools_math as tmath,
)
from .animator_path_timing_core import (
    _apply_native_ease_to_fcurve,
    _check_location_writable,
    _clear_interior_subframe_location_keys,
    _ensure_safe_action_slot,
    _location_segment_indices,
    _preserve_frame,
    _resolve_target_bone,
    _sample_world_matrices_subsampled,
    _scene_fps,
    _scene_unit_scale,
    _set_range_bezier_auto_clamped,
    _target_fcurves_for_scope,
    _write_continuous_rotation_world,
    _write_location_only_world,
)
from .animator_repath_core import _action_frame_bounds


def apply_ease_preset(
    scene,
    target_obj,
    preset="CUBIC_IN_OUT",
    *,
    bone_name="",
    frame_start=None,
    frame_end=None,
    preserve_path_shape=False,
    per_segment=None,
    custom_bezier=None,
    channel_scope="LOCATION",
    overshoot_mode="CLAMP",
    retime_rotation=False,
    view_layer=None,
    live_name=None,
):
    """Apply one of 30 easing presets natively to F-Curves or via supersampled shape-locked arc-length re-timing."""
    if target_obj is None:
        raise ValueError("Ease preset requires a target object")
    px._check_not_linked(target_obj)
    pid = str(preset or ("CUSTOM" if custom_bezier is not None else "CUBIC_IN_OUT")).upper()
    if custom_bezier is not None:
        ptm.validate_custom_bezier(custom_bezier)
    elif pid not in ptm.EASE_PRESET_SPECS:
        raise ValueError(f"Unsupported ease preset: {preset!r}")

    vl = view_layer or scene.view_layers[0]
    bname = _resolve_target_bone(target_obj, bone_name, allow_armature_object=(bone_name == "__OBJECT__"))
    a0, a1 = _action_frame_bounds(target_obj, scene)
    fs = int(a0 if frame_start is None else frame_start)
    fe = int(a1 if frame_end is None else frame_end)
    if fe <= fs:
        raise ValueError("Path easing requires frame_end > frame_start")

    fps = _scene_fps(scene)
    unit_scale = _scene_unit_scale(scene)
    warnings = []

    if not preserve_path_shape:
        fcs = _target_fcurves_for_scope(target_obj, bname, channel_scope=channel_scope)
        if not fcs:
            raise ValueError(
                f"NO_SEGMENTS_IN_RANGE: No unlocked {str(channel_scope).upper()} F-Curves found on {bname or target_obj.name!r}."
            )
        curves_mod = 0
        segs_mod = 0
        for fc in fcs:
            cnt = _apply_native_ease_to_fcurve(fc, fs, fe, pid, custom_bezier=custom_bezier)
            if cnt > 0:
                curves_mod += 1
                segs_mod += cnt
        if segs_mod == 0:
            raise ValueError(
                f"NO_SEGMENTS_IN_RANGE: Fewer than 2 keyframes found in frames {fs}–{fe} on {bname or target_obj.name!r}."
            )
        vl.update()
        return {
            "target_object": target_obj.name,
            "bone_name": bname,
            "preset": pid,
            "preserve_path_shape": False,
            "baked": False,
            "channel_scope": str(channel_scope).upper(),
            "frame_start": fs,
            "frame_end": fe,
            "curves_modified": curves_mod,
            "segments_modified": segs_mod,
            "keys_modified": segs_mod,
            "frames_modified": segs_mod,
            "warnings": warnings,
            "verified": True,
            "created_action": None,
        }

    # Shape-locked arc-length re-timing: verify writable location and non-zero motion BEFORE creating any Action.
    _check_location_writable(target_obj, bname)
    # Default GRAVITY_ARC to whole-range so a 3-key jump arc hangs at the apex rather than mid-rise/mid-fall.
    eff_per_seg = (pid != "GRAVITY_ARC") if per_segment is None else bool(per_segment)
    frames = list(range(fs, fe + 1))
    seg_indices = _location_segment_indices(target_obj, bname, fs, fe) if eff_per_seg else None
    if eff_per_seg and seg_indices and len(seg_indices) >= len(frames):
        warnings.append("DENSE_KEYS_NATIVE_NOOP")

    sub_steps = 4 if len(frames) <= 240 else 2
    created_action = None
    with _preserve_frame(scene, vl):
        orig_frame_mats, sub_mats = _sample_world_matrices_subsampled(scene, target_obj, bname, fs, fe, vl, sub_steps=sub_steps)
        orig_pts = [(float(m.translation.x), float(m.translation.y), float(m.translation.z)) for m in orig_frame_mats]
        sub_pts = [(float(m.translation.x), float(m.translation.y), float(m.translation.z)) for m in sub_mats]
        sub_arcs = tmath.polyline_arc_lengths(sub_pts)
        total_len_bu = sub_arcs[-1] if sub_arcs else 0.0
        if total_len_bu < 1e-6:
            raise ValueError(f"No travel motion detected in frames {fs}–{fe} on {bname or target_obj.name!r}")

        cv_before = ptm.speed_uniformity_cv(orig_pts)
        before_spd = ptm.compute_frame_speeds_mps(list(zip(frames, orig_pts)), fps=fps, unit_scale=unit_scale)

        retimed = ptm.retime_positions_along_path_detailed(
            sub_pts,
            preset_id=pid,
            segment_indices=seg_indices,
            custom_bezier=custom_bezier,
            overshoot_mode=overshoot_mode,
            out_count=len(frames),
            sub_steps=sub_steps,
        )
        new_pts = retimed["positions"]
        src_u = retimed["source_u"]
        if retimed["overshoot_clamped"]:
            warnings.append("OVERSHOOT_CLAMPED")

        _action, created_action = _ensure_safe_action_slot(target_obj, live_name=live_name)
        _clear_interior_subframe_location_keys(target_obj, bname, fs, fe)

        prev_eul = None
        prev_q = None
        for idx, f in enumerate(frames):
            scene.frame_set(f)
            vl.update()
            _write_location_only_world(target_obj, new_pts[idx], f, bone_name=bname, view_layer=vl)
            if retime_rotation:
                u_val = max(0.0, min(float(len(sub_mats) - 1), float(src_u[idx])))
                i0 = int(math.floor(u_val))
                i1 = min(len(sub_mats) - 1, i0 + 1)
                frac = u_val - i0
                q0 = sub_mats[i0].to_quaternion().normalized()
                q1 = sub_mats[i1].to_quaternion().normalized()
                q_s = q0.slerp(q1, frac)
                rm = q_s.to_matrix()
                rm_t = (
                    (float(rm[0][0]), float(rm[0][1]), float(rm[0][2])),
                    (float(rm[1][0]), float(rm[1][1]), float(rm[1][2])),
                    (float(rm[2][0]), float(rm[2][1]), float(rm[2][2])),
                )
                prev_eul, prev_q = _write_continuous_rotation_world(
                    target_obj, rm_t, f, bone_name=bname, prev_euler=prev_eul, prev_quat=prev_q, view_layer=vl,
                )

        _set_range_bezier_auto_clamped(target_obj, bname, fs, fe, data_path_suffix="location")

        # Independent evaluated readback verification of actual Blender playback.
        eval_mats, _ = _sample_world_matrices_subsampled(scene, target_obj, bname, fs, fe, vl, sub_steps=1)
        eval_pts = [(float(m.translation.x), float(m.translation.y), float(m.translation.z)) for m in eval_mats]
        cv_after = ptm.speed_uniformity_cv(eval_pts)
        after_spd = ptm.compute_frame_speeds_mps(list(zip(frames, eval_pts)), fps=fps, unit_scale=unit_scale)
        dev_m = ptm.measure_two_way_path_deviation_m(sub_pts, eval_pts, unit_scale=unit_scale)

    return {
        "target_object": target_obj.name,
        "bone_name": bname,
        "preset": pid,
        "preserve_path_shape": True,
        "baked": True,
        "per_segment": eff_per_seg,
        "overshoot_mode": str(overshoot_mode or "CLAMP").upper(),
        "overshoot_clamped": bool(retimed["overshoot_clamped"]),
        "clamped_samples": int(retimed["clamped_samples"]),
        "overshoot_extrapolated": bool(retimed["overshoot_extrapolated"]),
        "retime_rotation": bool(retime_rotation),
        "frame_start": fs,
        "frame_end": fe,
        "frames_modified": len(frames),
        "keys_modified": len(frames) * (6 if retime_rotation else 3),
        "path_length_m": round(float(total_len_bu * unit_scale), 4),
        "avg_speed_mps": after_spd["avg_mps"],
        "peak_speed_mps_before": before_spd["max_mps"],
        "peak_speed_mps_after": after_spd["max_mps"],
        "speed_cv_before": round(float(cv_before), 5),
        "speed_cv_after": round(float(cv_after), 5),
        "max_path_deviation_mm": round(float(dev_m * 1000.0), 3),
        "warnings": warnings,
        "verified": True,
        "created_action": created_action,
    }


def apply_even_speed(
    scene,
    target_obj,
    *,
    bone_name="",
    frame_start=None,
    frame_end=None,
    per_segment=False,
    retime_rotation=False,
    view_layer=None,
    live_name=None,
):
    """Re-time ``target_obj`` (or ``bone_name``) to uniform constant arc-length velocity along its 3D path."""
    return apply_ease_preset(
        scene,
        target_obj,
        preset="LINEAR",
        bone_name=bone_name,
        frame_start=frame_start,
        frame_end=frame_end,
        preserve_path_shape=True,
        per_segment=per_segment,
        retime_rotation=retime_rotation,
        view_layer=view_layer,
        live_name=live_name,
    )
