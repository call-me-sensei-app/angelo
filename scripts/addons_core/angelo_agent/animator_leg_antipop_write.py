# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Key-time resolution, OFFSET Action Layer output, sparse/current-frame writers & verification for Soft Leg Anti-Pop."""

import math
from mathutils import Euler, Vector

from . import anim_channels, anim_offset_layer as aol, anim_offset_math as om, animator_leg_antipop_math as leg_math
from .animator_leg_antipop_io import _active_spans, _snapshot_curve, _write_channel_spans


def collect_key_times(armature, slot, data_paths, f0, f1, *, exclude_layers=()):
    """Sorted unique float keyframe times in ``[f0, f1]`` across playing layers (excluding ``exclude_layers``)."""
    anim = getattr(armature, "animation_data", None)
    action = getattr(anim, "action", None) if anim is not None else None
    if action is None or slot is None:
        return []
    excluded = {str(n) for n in (exclude_layers or ()) if n}
    wanted = set(data_paths or ())
    soloed = anim_channels.solo_set(action.layers)
    times = {}
    for layer in action.layers:
        if layer.name in excluded or not anim_channels.layer_plays(layer, soloed):
            continue
        bag = anim_channels.layer_bag(layer, slot)
        if bag is None:
            continue
        for curve in bag.fcurves:
            if wanted and curve.data_path not in wanted:
                continue
            for kp in curve.keyframe_points:
                fx = float(kp.co.x)
                if float(f0) - 1e-4 <= fx <= float(f1) + 1e-4:
                    times[round(fx, 4)] = fx
    return [times[k] for k in sorted(times.keys())]


def neighbor_guard_frames(armature, slot, data_paths, target_f, ramp_frames, *, exclude_layers=()):
    """Find nearest existing keys before/after ``target_f`` (or ``±ramp_frames``) and detect dense neighbors."""
    anim = getattr(armature, "animation_data", None)
    action = getattr(anim, "action", None) if anim is not None else None
    tf = float(target_f)
    before = after = None
    dense_adj = False
    if action is not None and slot is not None:
        excluded = {str(n) for n in (exclude_layers or ()) if n}
        wanted = set(data_paths or ())
        soloed = anim_channels.solo_set(action.layers)
        for layer in action.layers:
            if layer.name in excluded or not anim_channels.layer_plays(layer, soloed):
                continue
            bag = anim_channels.layer_bag(layer, slot)
            if bag is None:
                continue
            for curve in bag.fcurves:
                if wanted and curve.data_path not in wanted:
                    continue
                for kp in curve.keyframe_points:
                    fx = float(kp.co.x)
                    if fx < tf - 1e-4:
                        if before is None or fx > before:
                            before = fx
                        if tf - fx <= 1.05:
                            dense_adj = True
                    elif fx > tf + 1e-4:
                        if after is None or fx < after:
                            after = fx
                        if fx - tf <= 1.05:
                            dense_adj = True
    ramp = max(2.0, float(ramp_frames))
    max_span = max(8.0, ramp * 2.0)
    g_before = max(before, tf - max_span) if before is not None else (tf - ramp)
    g_after = min(after, tf + max_span) if after is not None else (tf + ramp)
    return [g_before, g_after], dense_adj


def time_in_active_mask(t, frames, mask):
    """Return True if float time ``t`` falls on or directly adjacent to an active popping frame."""
    if not frames:
        return False
    f0 = float(frames[0])
    idx = int(round(float(t) - f0))
    for cand in (idx, int(math.floor(float(t) - f0)), int(math.ceil(float(t) - f0))):
        if 0 <= cand < len(mask) and mask[cand]:
            return True
    return False


def write_sparse_base_channel(bag, group_name, data_path, axis, key_pairs, *, journal=None):
    """Insert or update specific ``(frame, value)`` keyframes in ``bag`` without erasing surrounding sparse keys."""
    if not key_pairs:
        return
    curve = bag.fcurves.find(data_path, index=axis)
    if curve is None:
        curve = bag.fcurves.new(data_path, index=axis)
        if hasattr(bag, "groups"):
            curve.group = bag.groups.get(group_name) or bag.groups.new(group_name)
        if journal is not None:
            journal.append(("remove_curve", bag, curve))
    elif journal is not None:
        journal.append(("restore_curve", curve, _snapshot_curve(curve)))
    for fr, val in key_pairs:
        kp = curve.keyframe_points.insert(float(fr), float(val), options={"FAST"})
        kp.interpolation = "BEZIER"
        kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
    curve.update()


def build_pelvis_offset_entries(armature, pelvis_ctrl, frames, deltas, pelvis_rows, active_mask, *, key_times=None):
    """Build local-space location delta entries ``L^-1 @ d_world`` for the pelvis control."""
    dp = armature.pose.bones[pelvis_ctrl].path_from_id("location")
    local_deltas = []
    for (_p_w, p_inv), d_w in zip(pelvis_rows, deltas):
        p_inv3 = p_inv.to_3x3()
        dv = p_inv3 @ Vector(d_w)
        local_deltas.append((float(dv.x), float(dv.y), float(dv.z)))

    entries = []
    if key_times is not None:
        for ax in range(3):
            series = [local_deltas[i][ax] for i in range(len(frames))]
            pairs = [(t, om.lerp_series_at_time(frames, series, t)) for t in key_times]
            entries.append((pelvis_ctrl, dp, ax, pairs))
        ranges = [[int(round(key_times[0])), int(round(key_times[-1]))]] if key_times else []
        return entries, ranges

    spans = _active_spans(active_mask, pad=1)
    for ax in range(3):
        pairs = [(frames[i], local_deltas[i][ax]) for s, e in spans for i in range(s, e + 1)]
        entries.append((pelvis_ctrl, dp, ax, pairs))
    return entries, [[frames[s], frames[e]] for s, e in spans]


def build_effector_offset_entries(
    armature, eff_name, frames, soft_ankles, orig_ankles, eff_rows, leg_mask, *, key_times=None,
):
    """Build local-space location delta entries ``L^-1 @ (soft - orig)`` for a foot effector."""
    dp = armature.pose.bones[eff_name].path_from_id("location")
    local_deltas = []
    for (e_w, e_inv), s_a, o_a in zip(eff_rows, soft_ankles, orig_ankles):
        d_w = Vector(s_a) - Vector(o_a)
        dv = e_inv.to_3x3() @ d_w
        local_deltas.append((float(dv.x), float(dv.y), float(dv.z)))

    entries = []
    if key_times is not None:
        for ax in range(3):
            series = [local_deltas[i][ax] for i in range(len(frames))]
            pairs = [(t, om.lerp_series_at_time(frames, series, t)) for t in key_times]
            entries.append((eff_name, dp, ax, pairs))
        ranges = [[int(round(key_times[0])), int(round(key_times[-1]))]] if key_times else []
        return entries, ranges

    spans = _active_spans(leg_mask, pad=1)
    for ax in range(3):
        pairs = [(frames[i], local_deltas[i][ax]) for s, e in spans for i in range(s, e + 1)]
        entries.append((eff_name, dp, ax, pairs))
    return entries, [[frames[s], frames[e]] for s, e in spans]


def build_fk_offset_entries(
    armature, frames, fk_targets_by_bone, fk_base_locals, spans, *, key_times=None, fk_eligible_by_bone=None,
):
    """Convert per-bone FK target transforms + base locals into exact OFFSET layer channel entries.

    ``spans`` may be either a ``dict[bone_name -> [(s, e), ...]]`` (per-limb) or a flat span list.
    """
    entries = []
    f0 = float(frames[0]) if frames else 0.0
    for bn, target_map in fk_targets_by_bone.items():
        pb = armature.pose.bones[bn]
        rot_mode = pb.rotation_mode
        base_rows = fk_base_locals.get(bn) or []
        if len(base_rows) != len(frames):
            continue
        b_spans = spans.get(bn, ()) if isinstance(spans, dict) else spans
        if key_times is not None:
            elig = (fk_eligible_by_bone or {}).get(bn)
            if elig is not None:
                b_key_times = [
                    t for t in key_times
                    if 0 <= int(round(float(t) - f0)) < len(elig) and elig[int(round(float(t) - f0))]
                ]
            else:
                b_key_times = list(key_times)
            if not b_key_times:
                continue
        else:
            b_key_times = None
            if not b_spans:
                continue

        # Location (if bone is not connected)
        if not pb.bone.use_connect and "location" in target_map:
            dp_loc = pb.path_from_id("location")
            t_locs = target_map["location"]
            d_locs = [om.location_offset_delta(base_rows[i]["loc"], t_locs[i]) for i in range(len(frames))]
            for ax in range(3):
                if b_key_times is not None:
                    ser = [d_locs[i][ax] for i in range(len(frames))]
                    pairs = [(t, om.lerp_series_at_time(frames, ser, t)) for t in b_key_times]
                else:
                    pairs = [(frames[i], d_locs[i][ax]) for s, e in b_spans for i in range(s, e + 1)]
                entries.append((bn, dp_loc, ax, pairs))

        rkey = target_map.get("rot_path")
        if rkey and rkey in target_map:
            dp_rot = pb.path_from_id(rkey)
            t_rots = target_map[rkey]
            d_rots = []
            prev_d = None
            for i in range(len(frames)):
                bl = base_rows[i][rkey]
                tl = t_rots[i]
                if rot_mode == "QUATERNION":
                    d = om.quaternion_offset_delta(bl, tl)
                    if prev_d is not None and sum(a * b for a, b in zip(d, prev_d)) < 0.0:
                        d = (-d[0], -d[1], -d[2], -d[3])
                    d_rots.append(d)
                    prev_d = d
                elif rot_mode == "AXIS_ANGLE":
                    d_rots.append(om.axis_angle_offset_delta(bl, tl))
                else:
                    if prev_d is not None:
                        ref_eul = Euler((bl[0] + prev_d[0], bl[1] + prev_d[1], bl[2] + prev_d[2]), rot_mode)
                    else:
                        ref_eul = Euler(bl, rot_mode)
                    t_compat = Euler(tl, rot_mode).to_quaternion().to_euler(rot_mode, ref_eul)
                    d = om.euler_offset_delta(bl, tuple(t_compat))
                    d_rots.append(d)
                    prev_d = d
            n_ax = len(d_rots[0])
            if rot_mode == "QUATERNION" and b_key_times is not None:
                interp_qs = [om.interpolate_quat_series_at_time(frames, d_rots, t) for t in b_key_times]
                for ax in range(4):
                    entries.append((bn, dp_rot, ax, [(t, q[ax]) for t, q in zip(b_key_times, interp_qs)]))
            else:
                for ax in range(n_ax):
                    if b_key_times is not None:
                        ser = [d_rots[i][ax] for i in range(len(frames))]
                        pairs = [(t, om.lerp_series_at_time(frames, ser, t)) for t in b_key_times]
                    else:
                        pairs = [(frames[i], d_rots[i][ax]) for s, e in b_spans for i in range(s, e + 1)]
                    entries.append((bn, dp_rot, ax, pairs))
    return entries


def suggested_key_frames_from_metrics(metrics, written_frames_set, limit=8):
    """Suggest unkeyed frames where pops or hyperextension remain."""
    cand = sorted(
        (set(metrics.get("pop_frame_numbers") or ()) | set(metrics.get("hyperextended_frame_numbers") or ()))
        - set(written_frames_set or ())
    )
    return [int(f) for f in cand[:limit]]


def evaluate_sparse_residuals(after_metrics, written_int_frames, max_foot_drift_m, mode):
    """Split dense post-solve diagnostics into written-frame pass/fail vs between-key residual warnings."""
    written = set(int(f) for f in (written_int_frames or ()))
    all_pops = set(after_metrics.get("pop_frame_numbers") or ())
    all_hyp = set(after_metrics.get("hyperextended_frame_numbers") or ())
    between_pops = sorted((all_pops | all_hyp) - written)
    written_issues = sorted((all_pops | all_hyp) & written)
    extra_warnings = []
    if between_pops:
        extra_warnings.append("SPARSE_RESIDUAL_POPS")
    if mode != "SOFT_IK_EFFECTOR" and max_foot_drift_m > 0.005 and between_pops:
        extra_warnings.append("SPARSE_INBETWEEN_DRIFT")
    return written_issues, between_pops[:leg_math.MAX_DIAGNOSTIC_FRAMES], extra_warnings
