# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Soft Leg Anti-Pop runtime solver & read-only inspector for Blender 5.3 armatures."""

import math

import bpy
from mathutils import Vector

from . import (
    anim_channels,
    anim_offset_layer as aol,
    anim_offset_math as om,
    animator_leg_antipop_math as leg_math,
    animator_leg_antipop_write as aw,
)
from .animator_leg_antipop_io import (
    MAX_ANTIPOP_FRAMES,
    _active_spans,
    _all_antipop_writable_paths,
    _detect_exterior_pins,
    _ensure_action_and_safe_slot,
    _live_name,
    _preflight_write,
    _resolve_frame_bounds,
    _restore_curve,
    _safe_target_slot,
    _snapshot_curve,
    _writable_paths_for_solve,
    _write_channel_spans,
)
from .animator_leg_antipop_rig import (
    _CHAIN_FOLLOWERS,
    _LOCATION_BLOCKERS,
    _MECH_PREFIXES,
    _SIDES,
    _anatomical_foot_child,
    _has_active_constraint,
    _has_location_blocker,
    _is_ancestor,
    _is_ancestor_or_self,
    _is_mech_or_hidden,
    _legs_resolved_summary,
    _location_blocker_reason,
    _pose_and_inv,
    _resolve_chain_from_foot,
    _resolve_foot_effector,
    _resolve_leg_rig,
    _resolve_writable_pelvis,
    _trace_fk_writable_bone,
    _trace_ik_constraint,
    _validate_armature_scale,
)
from .animator_leg_antipop_sample import (
    _bone_rest_and_pose_lengths,
    _build_leg_tracks,
    _collect_fk_leg_targets,
    _recompute_fk_leg_matrices,
    _sample_ik_target_world,
    _sample_leg_state,
    _smooth_fk_bend_hints,
    _write_fk_leg_spans,
)
from .refusal_codes import RefusalError


def inspect_leg_knee_pop(
    scene,
    armature,
    *,
    frame_start=None,
    frame_end=None,
    legs="BOTH",
    soft_ratio=leg_math.DEFAULT_SOFT_RATIO,
    max_ratio=leg_math.DEFAULT_MAX_RATIO,
    pelvis_bone="",
    left_foot_bone="",
    right_foot_bone="",
    view_layer=None,
):
    """Pure read-only diagnostic pass for straight-leg knee popping (zero mutations, zero Action creation)."""
    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        raise ValueError("Soft Leg Anti-Pop requires an ARMATURE object")
    if armature.mode == "EDIT":
        raise RefusalError("Exit Edit Mode before inspecting leg knee pops", code="VALIDATION")
    legs_scope = str(legs or "BOTH").upper()
    if legs_scope not in leg_math.LEG_SCOPES:
        raise ValueError(f"Unsupported legs scope {legs!r}; expected one of {leg_math.LEG_SCOPES}")
    rs, rm, _, _ = leg_math.clamp_soft_params(soft_ratio, max_ratio)
    if not (leg_math.MIN_SOFT_RATIO <= rs <= leg_math.MAX_SOFT_RATIO):
        raise ValueError(f"soft_ratio must be in [{leg_math.MIN_SOFT_RATIO}, {leg_math.MAX_SOFT_RATIO}]")
    if not (rs < rm <= leg_math.MAX_MAX_RATIO):
        raise ValueError(f"max_ratio must be > soft_ratio and <= {leg_math.MAX_MAX_RATIO}")

    f0, f1 = _resolve_frame_bounds(scene, armature, frame_start, frame_end)
    rig_info = _resolve_leg_rig(
        armature, legs_scope=legs_scope, pelvis_bone=pelvis_bone,
        left_foot_bone=left_foot_bone, right_foot_bone=right_foot_bone, solve_mode="SOFT_IK_EFFECTOR",
    )
    try:
        rig_info = _resolve_leg_rig(
            armature, legs_scope=legs_scope, pelvis_bone=pelvis_bone,
            left_foot_bone=left_foot_bone, right_foot_bone=right_foot_bone, solve_mode="AUTO",
        )
    except (ValueError, RefusalError):
        pass

    frames = list(range(f0, f1 + 1))
    fps = float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)
    orig_frame = scene.frame_current
    orig_subframe = getattr(scene, "frame_subframe", 0.0)
    try:
        sample = _sample_leg_state(scene, armature, rig_info, frames, need_controls=False, need_fk=False)
    finally:
        scene.frame_set(orig_frame, subframe=orig_subframe)

    metrics = leg_math.detect_knee_pops(_build_leg_tracks(rig_info["selected_legs"], sample, frames), fps=fps)
    needs_softening = (
        metrics["max_target_extension_ratio"] > rs + 1e-4
        or metrics["hyperextended_frames"] > 0
        or metrics["pop_frames"] > 0
    )
    return {
        "operation": "INSPECT",
        "verdict": "NEEDS_SOFTENING" if needs_softening else "CLEAN",
        "rig_mode": rig_info["rig_mode"],
        "pelvis_bone": rig_info["pelvis_ctrl"] or "",
        "legs_resolved": _legs_resolved_summary(rig_info),
        "frame_start": f0, "frame_end": f1, "frames_evaluated": len(frames),
        "fps": round(fps, 3), "soft_ratio": round(rs, 4), "max_ratio": round(rm, 4),
        "max_extension_ratio": metrics["max_target_extension_ratio"],
        "max_evaluated_extension_ratio": metrics["max_evaluated_extension_ratio"],
        "hyperextended_frames": metrics["hyperextended_frames"],
        "pop_frames": metrics["pop_frames"], "flip_frames": metrics["flip_frames"],
        "max_knee_snap_deg": metrics["max_knee_snap_deg"],
        "max_knee_vel_deg_s": metrics["max_knee_vel_deg_s"],
        "worst_extension_frame": metrics["worst_extension_frame"],
        "worst_snap_frame": metrics["worst_snap_frame"],
        "pop_frame_numbers": metrics["pop_frame_numbers"],
        "hyperextended_frame_numbers": metrics["hyperextended_frame_numbers"],
        "flip_frame_numbers": metrics["flip_frame_numbers"],
        "per_leg": metrics["per_leg"],
        "recommended_settings": {
            "solve_mode": "AUTO" if rig_info["pelvis_ctrl"] else "SOFT_IK_EFFECTOR",
            "soft_ratio": round(rs, 3), "max_ratio": round(rm, 3), "contact_mode": "AUTO",
        },
    }


def _verify_post_solve(
    scene, armature, rig_info, frames, fps, sample, active_mask, stance_by_side, selected_legs, *, force_scene_eval=False,
):
    """Run apples-to-apples post-write verification and planted-foot drift measurement."""
    if len(frames) <= 160:
        verify_sample = _sample_leg_state(
            scene, armature, rig_info, frames, need_controls=False, need_fk=False, force_scene_eval=force_scene_eval,
        )
        after_metrics = leg_math.detect_knee_pops(_build_leg_tracks(selected_legs, verify_sample, frames), fps=fps)
        verify_indices = list(range(len(frames)))
        verify_ankles, verify_targets = verify_sample["ankle_tracks"], verify_sample["target_ankle_tracks"]
    else:
        v_spans = _active_spans(active_mask, pad=2)
        verify_indices = [i for s, e in v_spans for i in range(s, e + 1)]
        v_sample = _sample_leg_state(
            scene, armature, rig_info, [frames[i] for i in verify_indices],
            need_controls=False, need_fk=False, force_scene_eval=force_scene_eval,
        )
        keys_m = ("hip_tracks", "knee_tracks", "ankle_tracks", "target_ankle_tracks", "upper_lens", "lower_lens")
        merged = {k: {side: list(sample[k][side]) for side in sample[k]} for k in keys_m}
        for loc_idx, glob_idx in enumerate(verify_indices):
            for leg in selected_legs:
                side = leg["side"]
                for k in keys_m:
                    merged[k][side][glob_idx] = v_sample[k][side][loc_idx]
        after_metrics = leg_math.detect_knee_pops(_build_leg_tracks(selected_legs, merged, frames), fps=fps)
        verify_ankles, verify_targets = merged["ankle_tracks"], merged["target_ankle_tracks"]

    max_foot_drift_m = 0.0
    for leg in selected_legs:
        side = leg["side"]
        b_ank, b_tgt = sample["ankle_tracks"][side], sample["target_ankle_tracks"][side]
        a_ank, a_tgt = verify_ankles[side], verify_targets[side]
        w_list = stance_by_side[side]
        is_ik = leg["mode"] in ("ANGELO_IK", "EXTERNAL_IK")
        for i in verify_indices:
            if w_list[i] < 0.5:
                continue
            if is_ik:
                tgt_shift = (Vector(a_tgt[i]) - Vector(b_tgt[i])).length
                err_before = (Vector(b_ank[i]) - Vector(b_tgt[i])).length
                err_after = (Vector(a_ank[i]) - Vector(b_tgt[i])).length
                d = max(tgt_shift, max(0.0, err_after - err_before))
            else:
                d = (Vector(a_ank[i]) - Vector(b_ank[i])).length
            max_foot_drift_m = max(max_foot_drift_m, d)
    return after_metrics, max_foot_drift_m


def soften_leg_knee_pop(
    scene,
    armature,
    *,
    frame_start=None,
    frame_end=None,
    legs="BOTH",
    soft_ratio=leg_math.DEFAULT_SOFT_RATIO,
    max_ratio=leg_math.DEFAULT_MAX_RATIO,
    strength=1.0,
    max_pelvis_drop_ratio=leg_math.DEFAULT_MAX_DROP_RATIO,
    solve_mode="AUTO",
    contact_mode="AUTO",
    output_mode="BASE",
    key_mode="DENSE",
    layer_name="",
    pin_boundaries=None,
    pelvis_bone="",
    left_foot_bone="",
    right_foot_bone="",
    view_layer=None,
    staged_context=None,
    target_ref=None,
):
    """Eliminate leg knee popping and hyperextension across ``[frame_start, frame_end]``."""
    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        raise ValueError("Soft Leg Anti-Pop requires an ARMATURE object")

    legs_scope = str(legs or "BOTH").upper()
    if legs_scope not in leg_math.LEG_SCOPES:
        raise ValueError(f"Unsupported legs scope {legs!r}; expected one of {leg_math.LEG_SCOPES}")
    mode = str(solve_mode or "AUTO").upper()
    if mode not in leg_math.SOLVE_MODES:
        raise ValueError(f"Unsupported solve_mode {solve_mode!r}; expected one of {leg_math.SOLVE_MODES}")
    c_mode = str(contact_mode or "AUTO").upper()
    if c_mode not in leg_math.CONTACT_MODES:
        raise ValueError(f"Unsupported contact_mode {contact_mode!r}; expected one of {leg_math.CONTACT_MODES}")
    o_mode = str(output_mode or "BASE").upper()
    if o_mode not in leg_math.OUTPUT_MODES:
        raise ValueError(f"Unsupported output_mode {output_mode!r}; expected one of {leg_math.OUTPUT_MODES}")
    k_mode = str(key_mode or "DENSE").upper()
    if k_mode not in leg_math.KEY_MODES:
        raise ValueError(f"Unsupported key_mode {key_mode!r}; expected one of {leg_math.KEY_MODES}")

    target_layer = str(layer_name or "").strip() or (leg_math.DEFAULT_ANTIPOP_LAYER if o_mode == "OFFSET_LAYER" else "")
    exclude_layers = (target_layer,) if o_mode == "OFFSET_LAYER" else ()

    rs, rm, alpha, drop_cap = leg_math.clamp_soft_params(soft_ratio, max_ratio, strength, max_pelvis_drop_ratio)
    if not (leg_math.MIN_SOFT_RATIO <= rs <= leg_math.MAX_SOFT_RATIO):
        raise ValueError(f"soft_ratio must be in [{leg_math.MIN_SOFT_RATIO}, {leg_math.MAX_SOFT_RATIO}]")
    if not (rs < rm <= leg_math.MAX_MAX_RATIO):
        raise ValueError(f"max_ratio must be > soft_ratio and <= {leg_math.MAX_MAX_RATIO}")
    if not (0.0 <= alpha <= 1.0):
        raise ValueError("strength must be in [0.0, 1.0]")
    if not (0.0 <= drop_cap <= leg_math.MAX_DROP_CAP):
        raise ValueError(f"max_pelvis_drop_ratio must be in [0.0, {leg_math.MAX_DROP_CAP}]")

    fps = float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)
    rig_info = _resolve_leg_rig(
        armature, legs_scope=legs_scope, pelvis_bone=pelvis_bone,
        left_foot_bone=left_foot_bone, right_foot_bone=right_foot_bone, solve_mode=mode,
    )
    preflight_warnings = _preflight_write(
        scene, armature, rig_info, mode,
        staged_context=staged_context, target_ref=target_ref,
        output_mode=o_mode, layer_name=target_layer,
    )

    rig_mode, pelvis_ctrl = rig_info["rig_mode"], rig_info["pelvis_ctrl"]
    all_legs, selected_legs = rig_info["legs"], rig_info["selected_legs"]
    live_name = _live_name(armature, staged_context, target_ref)
    wanted_paths = _writable_paths_for_solve(armature, rig_info, mode)
    scoped_clear_paths = _all_antipop_writable_paths(armature, rig_info, selected_only=True) | wanted_paths
    orig_action = armature.animation_data.action if armature.animation_data else None
    orig_slot = getattr(armature.animation_data, "action_slot", None) if armature.animation_data else None
    cand_slot = _safe_target_slot(armature, live_name, staged_context=staged_context)

    target_cur_frame = None
    if k_mode == "CURRENT_FRAME":
        explicit_single = frame_start is not None and (frame_end is None or int(frame_end) == int(frame_start))
        target_cur_frame = int(frame_start) if explicit_single else int(scene.frame_current)
        ctx_win = max(6, int(round(0.4 * fps)))
        b0, b1 = _resolve_frame_bounds(scene, armature, None, None, exclude_layers=exclude_layers)
        f0 = min(target_cur_frame, max(b0, target_cur_frame - ctx_win))
        f1 = max(target_cur_frame, min(b1, target_cur_frame + ctx_win))
    else:
        f0, f1 = _resolve_frame_bounds(scene, armature, frame_start, frame_end, exclude_layers=exclude_layers)
        if o_mode == "OFFSET_LAYER" and orig_action is not None and cand_slot is not None:
            f0, f1 = aol.existing_layer_island_bounds(orig_action, cand_slot, target_layer, scoped_clear_paths, f0, f1)
            if (f1 - f0 + 1) > MAX_ANTIPOP_FRAMES:
                raise RefusalError(
                    f"Expanded owned offset layer span ({f1 - f0 + 1} frames) exceeds limit ({MAX_ANTIPOP_FRAMES} frames)",
                    code="LIMIT_EXCEEDED",
                )

    if pin_boundaries is None:
        pin_start, pin_end = _detect_exterior_pins(
            armature, wanted_paths, f0, f1, scene, live_name,
            staged_context=staged_context, exclude_layers=exclude_layers,
        )
    else:
        pin_start = pin_end = bool(pin_boundaries)

    frames = list(range(f0, f1 + 1))
    orig_frame, orig_subframe = scene.frame_current, getattr(scene, "frame_subframe", 0.0)
    has_fk = any(leg["mode"] == "FK" for leg in all_legs)

    created_action = None
    journal = []
    mute_token = None
    offset_write_res = None
    extra_warnings = list(preflight_warnings)
    base_anchors_added = 0
    suggested_key_frames = []
    written_int_frames = []

    try:
        if o_mode == "OFFSET_LAYER" and orig_action is not None:
            mute_token = aol.mute_owned_layer_for_sampling(orig_action, target_layer, leg_math.ANTIPOP_OWNER_TAG)

        sample = _sample_leg_state(
            scene, armature, rig_info, frames, need_controls=True, need_fk=has_fk,
            force_scene_eval=(o_mode == "OFFSET_LAYER"),
        )
        before_metrics = leg_math.detect_knee_pops(_build_leg_tracks(selected_legs, sample, frames), fps=fps)

        stance_by_side = {}
        for leg in all_legs:
            side = leg["side"]
            avg_len = (sum(sample["upper_lens"][side]) + sum(sample["lower_lens"][side])) / max(len(frames), 1)
            stance_by_side[side] = leg_math.infer_leg_stance_weights(
                sample["target_ankle_tracks"][side], avg_len, fps=fps, contact_mode=c_mode,
                rest_ankle_z=sample["rest_ankle_z"][side], hip_pts=sample["hip_tracks"][side],
            )

        frames_adjusted = 0
        max_pelvis_drop_m = max_effector_shift_m = 0.0
        capped_frame_nums, infeasible_frame_nums = [], []
        active_mask = [False] * len(frames)
        effectors_to_write = {}
        soft_ankles_by_side = {}
        deltas = [(0.0, 0.0, 0.0)] * len(frames)
        fk_writes = pelvis_locs = None

        if mode == "SOFT_IK_EFFECTOR":
            for leg in selected_legs:
                side = leg["side"]
                eff_w_list = leg_math.effector_soft_weights(stance_by_side[side], contact_mode=c_mode)
                soft_ankles = leg_math.solve_effector_soft_ik(
                    sample["hip_tracks"][side], sample["target_ankle_tracks"][side],
                    sample["upper_lens"][side], sample["lower_lens"][side],
                    weights=eff_w_list, fps=fps, soft_ratio=rs, max_ratio=rm, strength=alpha,
                    pin_start=pin_start, pin_end=pin_end,
                )
                soft_ankles_by_side[side] = soft_ankles
                leg_mask = [False] * len(frames)
                for idx in range(len(frames)):
                    shift = (Vector(soft_ankles[idx]) - Vector(sample["target_ankle_tracks"][side][idx])).length
                    if shift > 1e-6:
                        leg_mask[idx] = active_mask[idx] = True
                        max_effector_shift_m = max(max_effector_shift_m, shift)
                if any(leg_mask) and leg["mode"] in ("ANGELO_IK", "EXTERNAL_IK") and leg.get("effector"):
                    locs = [
                        eff_inv @ (eff_w.translation + (Vector(soft_ankles[idx]) - Vector(sample["target_ankle_tracks"][side][idx])))
                        for idx, (eff_w, eff_inv) in enumerate(sample["eff_rows"][side])
                    ]
                    effectors_to_write[side] = (leg["effector"], locs, leg_mask)
            frames_adjusted = sum(1 for on in active_mask if on)
            if frames_adjusted > 0 and any(leg["mode"] == "FK" for leg in selected_legs):
                fk_writes = ([(0.0, 0.0, 0.0)] * len(frames), soft_ankles_by_side, active_mask)
        else:
            leg_inputs = [
                (sample["hip_tracks"][leg["side"]], sample["target_ankle_tracks"][leg["side"]],
                 sample["upper_lens"][leg["side"]], sample["lower_lens"][leg["side"]], stance_by_side[leg["side"]])
                for leg in selected_legs
            ]
            deltas, diag = leg_math.solve_pelvis_antipop_offsets(
                leg_inputs, fps=fps, soft_ratio=rs, max_ratio=rm, strength=alpha,
                max_drop_ratio=drop_cap, solve_mode=mode, pin_start=pin_start, pin_end=pin_end, return_diagnostics=True,
            )
            capped_frame_nums = [frames[i] for i in diag["capped_frames"][:leg_math.MAX_DIAGNOSTIC_FRAMES]]
            infeasible_frame_nums = [frames[i] for i in diag["infeasible_frames"][:leg_math.MAX_DIAGNOSTIC_FRAMES]]
            for idx, d_vec in enumerate(deltas):
                mag = math.sqrt(d_vec[0] * d_vec[0] + d_vec[1] * d_vec[1] + d_vec[2] * d_vec[2])
                if mag > 1e-6:
                    active_mask[idx] = True
                    frames_adjusted += 1
                    max_pelvis_drop_m = max(max_pelvis_drop_m, mag)
            if frames_adjusted > 0:
                pelvis_locs = [p_inv @ (p_w.translation + Vector(d_vec)) for (p_w, p_inv), d_vec in zip(sample["pelvis_rows"], deltas)]
                if has_fk:
                    fk_writes = (deltas, None, active_mask)

        # Resolve sparse / current-frame key targets BEFORE mutating or creating Actions/layers.
        key_times_union = None
        cur_guard_frames = None
        if frames_adjusted > 0 and k_mode == "CURRENT_FRAME":
            cur_idx = target_cur_frame - f0
            if not (0 <= cur_idx < len(active_mask) and active_mask[cur_idx]):
                frames_adjusted = 0
            else:
                ramp_f = max(2, int(round(leg_math.RAMP_SECONDS * fps)))
                cur_guard_frames, dense_adj = aw.neighbor_guard_frames(
                    armature, cand_slot, wanted_paths, target_cur_frame, ramp_f, exclude_layers=exclude_layers,
                )
                if o_mode == "BASE" and dense_adj:
                    extra_warnings.append("ONE_FRAME_SPIKE")
                key_times_union = [float(target_cur_frame)]
                written_int_frames = [int(target_cur_frame)]
                frames_adjusted = 1
        elif frames_adjusted > 0 and k_mode == "KEYFRAMES_ONLY":
            if o_mode == "OFFSET_LAYER":
                union_paths = set(wanted_paths)
                for leg in selected_legs:
                    eff = leg.get("effector")
                    if eff and eff in armature.pose.bones:
                        union_paths.add(armature.pose.bones[eff].path_from_id("location"))
            else:
                union_paths = set(wanted_paths)
            key_times_union = aw.collect_key_times(
                armature, cand_slot, union_paths, f0, f1, exclude_layers=exclude_layers,
            )
            has_key_in_pop = any(aw.time_in_active_mask(t, frames, active_mask) for t in key_times_union)
            if not has_key_in_pop:
                frames_adjusted = 0
                extra_warnings.append("NO_KEYS_IN_POP_SPANS")
                suggested_key_frames = aw.suggested_key_frames_from_metrics(before_metrics, set())
            else:
                written_int_frames = sorted({int(round(t)) for t in key_times_union if f0 <= int(round(t)) <= f1})
                frames_adjusted = len(key_times_union)

        adjusted_ranges = []
        layer_cleared = False
        if frames_adjusted == 0:
            if o_mode == "OFFSET_LAYER" and orig_action is not None and cand_slot is not None and "NO_KEYS_IN_POP_SPANS" not in extra_warnings:
                c0 = target_cur_frame if k_mode == "CURRENT_FRAME" else f0
                c1 = target_cur_frame if k_mode == "CURRENT_FRAME" else f1
                layer_cleared = aol.clear_layer_window(
                    orig_action, cand_slot, target_layer, leg_math.ANTIPOP_OWNER_TAG, scoped_clear_paths, c0, c1, journal=journal,
                )
                if aol.remove_owned_layer_if_empty(
                    orig_action, cand_slot, target_layer, leg_math.ANTIPOP_OWNER_TAG, journal=journal,
                ):
                    layer_cleared = True
                else:
                    aol.restore_layer_state(orig_action, mute_token)
            elif mute_token is not None:
                aol.restore_layer_state(orig_action, mute_token)
        else:
            action, created_action = _ensure_action_and_safe_slot(armature, live_name, staged_context=staged_context)
            slot = getattr(armature.animation_data, "action_slot", None)
            preserve_const = pin_start or pin_end or (f0 > int(scene.frame_start)) or (f1 < int(scene.frame_end))

            if o_mode == "OFFSET_LAYER":
                offset_entries = []
                if pelvis_locs is not None and pelvis_ctrl:
                    p_entries, p_ranges = aw.build_pelvis_offset_entries(
                        armature, pelvis_ctrl, frames, deltas, sample["pelvis_rows"], active_mask,
                        key_times=key_times_union,
                    )
                    offset_entries.extend(p_entries)
                    adjusted_ranges.extend(p_ranges)
                for side, (eff_name, _locs, leg_mask) in effectors_to_write.items():
                    e_entries, e_ranges = aw.build_effector_offset_entries(
                        armature, eff_name, frames, soft_ankles_by_side[side], sample["target_ankle_tracks"][side],
                        sample["eff_rows"][side], leg_mask, key_times=key_times_union,
                    )
                    offset_entries.extend(e_entries)
                    adjusted_ranges.extend(e_ranges)
                if fk_writes is not None:
                    fk_legs = [leg for leg in (selected_legs if mode == "SOFT_IK_EFFECTOR" else all_legs) if leg["mode"] == "FK"]
                    fk_targets, fk_spans = _collect_fk_leg_targets(armature, frames, sample, fk_legs, fk_writes, pelvis_ctrl, stance_by_side)
                    offset_entries.extend(aw.build_fk_offset_entries(
                        armature, frames, fk_targets, sample["fk_base_locals"], fk_spans, key_times=key_times_union,
                    ))
                    if not adjusted_ranges:
                        adjusted_ranges = [[frames[s], frames[e]] for s, e in fk_spans]

                clr = None if k_mode == "CURRENT_FRAME" else (f0, f1)
                anchor_f = target_cur_frame if k_mode == "CURRENT_FRAME" else f0
                scene.frame_set(anchor_f)
                if k_mode == "CURRENT_FRAME":
                    # Clear only conflicting non-written paths at target_cur_frame so mode-switching never stacks.
                    written_dps = {dp for _g, dp, _ax, _p in offset_entries}
                    stale_dps = scoped_clear_paths - written_dps
                    if stale_dps:
                        aol.clear_layer_window(
                            action, slot, target_layer, leg_math.ANTIPOP_OWNER_TAG,
                            stale_dps, target_cur_frame, target_cur_frame, journal=journal,
                        )
                offset_write_res = aol.write_offset_layer_channels(
                    armature, action, slot, target_layer, leg_math.ANTIPOP_OWNER_TAG, offset_entries,
                    anchor_frame=anchor_f, clear_range=clr,
                    clear_paths=(scoped_clear_paths if clr is not None else None),
                    guard_frames=cur_guard_frames, journal=journal,
                )
                base_anchors_added = offset_write_res["base_anchors_added"]
            else:
                bag = anim_channels.absolute_channelbag(armature, ensure=True)
                if k_mode == "DENSE":
                    if pelvis_locs is not None and pelvis_ctrl:
                        spans = _active_spans(active_mask, pad=1)
                        adjusted_ranges = [[frames[s], frames[e]] for s, e in spans]
                        dp = armature.pose.bones[pelvis_ctrl].path_from_id("location")
                        p_w0, p_inv0 = sample["pelvis_rows"][0]
                        static_pelvis = p_inv0 @ p_w0.translation
                        for axis in range(3):
                            series = [(frames[s:e + 1], [float(pelvis_locs[i][axis]) for i in range(s, e + 1)]) for s, e in spans]
                            _write_channel_spans(bag, pelvis_ctrl, dp, axis, series, float(static_pelvis[axis]), preserve_exterior_constant=preserve_const, journal=journal)

                    for side, (eff_name, locs, leg_mask) in effectors_to_write.items():
                        spans = _active_spans(leg_mask, pad=1)
                        adjusted_ranges.extend([[frames[s], frames[e]] for s, e in spans])
                        dp = armature.pose.bones[eff_name].path_from_id("location")
                        e_w0, e_inv0 = sample["eff_rows"][side][0]
                        static_eff = e_inv0 @ e_w0.translation
                        for axis in range(3):
                            series = [(frames[s:e + 1], [float(locs[i][axis]) for i in range(s, e + 1)]) for s, e in spans]
                            _write_channel_spans(bag, eff_name, dp, axis, series, float(static_eff[axis]), preserve_exterior_constant=preserve_const, journal=journal)

                    if fk_writes is not None:
                        fk_legs = [leg for leg in (selected_legs if mode == "SOFT_IK_EFFECTOR" else all_legs) if leg["mode"] == "FK"]
                        fk_ranges = _write_fk_leg_spans(
                            armature, bag, frames, sample, fk_legs, fk_writes, pelvis_ctrl, stance_by_side,
                            preserve_const=preserve_const, journal=journal,
                        )
                        if not adjusted_ranges:
                            adjusted_ranges = fk_ranges
                else:
                    # BASE + KEYFRAMES_ONLY (bone's own key times) or CURRENT_FRAME.
                    actual_written_times = set()
                    if pelvis_locs is not None and pelvis_ctrl:
                        dp = armature.pose.bones[pelvis_ctrl].path_from_id("location")
                        b_times = [float(target_cur_frame)] if k_mode == "CURRENT_FRAME" else aw.collect_key_times(armature, slot, {dp}, f0, f1)
                        if b_times:
                            adjusted_ranges.append([int(round(b_times[0])), int(round(b_times[-1]))])
                            actual_written_times.update(round(t, 4) for t in b_times)
                            for axis in range(3):
                                ser = [float(pelvis_locs[i][axis]) for i in range(len(frames))]
                                pairs = [(t, om.lerp_series_at_time(frames, ser, t)) for t in b_times]
                                aw.write_sparse_base_channel(bag, pelvis_ctrl, dp, axis, pairs, journal=journal)
                    for side, (eff_name, locs, _leg_mask) in effectors_to_write.items():
                        dp = armature.pose.bones[eff_name].path_from_id("location")
                        b_times = [float(target_cur_frame)] if k_mode == "CURRENT_FRAME" else aw.collect_key_times(armature, slot, {dp}, f0, f1)
                        if b_times:
                            adjusted_ranges.append([int(round(b_times[0])), int(round(b_times[-1]))])
                            actual_written_times.update(round(t, 4) for t in b_times)
                            for axis in range(3):
                                ser = [float(locs[i][axis]) for i in range(len(frames))]
                                pairs = [(t, om.lerp_series_at_time(frames, ser, t)) for t in b_times]
                                aw.write_sparse_base_channel(bag, eff_name, dp, axis, pairs, journal=journal)
                    if fk_writes is not None:
                        fk_legs = [leg for leg in (selected_legs if mode == "SOFT_IK_EFFECTOR" else all_legs) if leg["mode"] == "FK"]
                        fk_targets, _fk_spans = _collect_fk_leg_targets(armature, frames, sample, fk_legs, fk_writes, pelvis_ctrl, stance_by_side)
                        for bn, tmap in fk_targets.items():
                            pb_fk = armature.pose.bones[bn]
                            rkey = tmap.get("rot_path")
                            dp_r = pb_fk.path_from_id(rkey)
                            fk_paths = {dp_r}
                            dp_l = pb_fk.path_from_id("location") if (not pb_fk.bone.use_connect and "location" in tmap) else None
                            if dp_l:
                                fk_paths.add(dp_l)
                            b_times = [float(target_cur_frame)] if k_mode == "CURRENT_FRAME" else aw.collect_key_times(armature, slot, fk_paths, f0, f1)
                            if not b_times:
                                continue
                            adjusted_ranges.append([int(round(b_times[0])), int(round(b_times[-1]))])
                            actual_written_times.update(round(t, 4) for t in b_times)
                            if dp_l:
                                for axis in range(3):
                                    ser_l = [float(tmap["location"][i][axis]) for i in range(len(frames))]
                                    aw.write_sparse_base_channel(bag, bn, dp_l, axis, [(t, om.lerp_series_at_time(frames, ser_l, t)) for t in b_times], journal=journal)
                            if rkey == "rotation_quaternion":
                                iqs = [om.interpolate_quat_series_at_time(frames, tmap[rkey], t) for t in b_times]
                                for axis in range(4):
                                    aw.write_sparse_base_channel(bag, bn, dp_r, axis, [(t, q[axis]) for t, q in zip(b_times, iqs)], journal=journal)
                            else:
                                for axis in range(len(tmap[rkey][0])):
                                    ser = [float(tmap[rkey][i][axis]) for i in range(len(frames))]
                                    aw.write_sparse_base_channel(bag, bn, dp_r, axis, [(t, om.lerp_series_at_time(frames, ser, t)) for t in b_times], journal=journal)
                    frames_adjusted = len(actual_written_times)
                    written_int_frames = sorted({int(round(t)) for t in actual_written_times})
                    if frames_adjusted == 0:
                        extra_warnings.append("NO_KEYS_IN_POP_SPANS")
                        suggested_key_frames = aw.suggested_key_frames_from_metrics(before_metrics, set())

        if frames_adjusted == 0:
            after_metrics, max_foot_drift_m = before_metrics, 0.0
        else:
            verify_legs = all_legs if (fk_writes is not None and mode != "SOFT_IK_EFFECTOR") else selected_legs
            after_metrics, max_foot_drift_m = _verify_post_solve(
                scene, armature, rig_info, frames, fps, sample, active_mask, stance_by_side, verify_legs,
                force_scene_eval=(o_mode == "OFFSET_LAYER"),
            )
            if o_mode == "OFFSET_LAYER":
                aol.restore_after_verify(action, offset_write_res, mute_token)

        warnings = list(extra_warnings)
        if capped_frame_nums:
            warnings.append("PELVIS_DROP_CAPPED")
        if infeasible_frame_nums:
            warnings.append("INFEASIBLE_STANCE")
        if k_mode in ("KEYFRAMES_ONLY", "CURRENT_FRAME") and frames_adjusted > 0:
            written_issues, between_pops, sp_warns = aw.evaluate_sparse_residuals(
                after_metrics, written_int_frames, max_foot_drift_m, mode,
            )
            warnings.extend(sp_warns)
            if between_pops:
                suggested_key_frames = between_pops
            if written_issues:
                warnings.append("RESIDUAL_HYPEREXTENSION")
        else:
            if after_metrics["hyperextended_frames"] > 0:
                warnings.append("RESIDUAL_HYPEREXTENSION")
            if frames_adjusted > 0 and after_metrics["pop_frames"] > before_metrics["pop_frames"]:
                warnings.append("POP_REGRESSION")
        if after_metrics["flip_frames"] > before_metrics["flip_frames"]:
            warnings.append("KNEE_PLANE_FLIP")
        if mode != "SOFT_IK_EFFECTOR" and max_foot_drift_m > 0.005:
            warnings.append("PLANTED_FOOT_DRIFT")

        if frames_adjusted == 0:
            clean = (
                "NO_KEYS_IN_POP_SPANS" not in warnings
                and before_metrics["hyperextended_frames"] == 0
                and before_metrics["pop_frames"] == 0
                and before_metrics["max_target_extension_ratio"] <= rs + 1e-4
            )
            verdict = "CLEAN" if clean else "UNCHANGED"
        elif "KNEE_PLANE_FLIP" in warnings or (mode != "SOFT_IK_EFFECTOR" and max_foot_drift_m > 0.015 and k_mode == "DENSE"):
            verdict = "FAILED"
        elif any(w in warnings for w in (
            "PELVIS_DROP_CAPPED", "RESIDUAL_HYPEREXTENSION", "POP_REGRESSION",
            "INFEASIBLE_STANCE", "SPARSE_RESIDUAL_POPS", "SPARSE_INBETWEEN_DRIFT",
            "ONE_FRAME_SPIKE", "PLANTED_FOOT_DRIFT",
        )):
            verdict = "PARTIAL"
        else:
            verdict = "SOLVED"

        return {
            "operation": "APPLY", "verdict": verdict, "warnings": warnings,
            "layer_cleared": bool(layer_cleared),
            "rig_mode": rig_mode, "solve_mode": mode, "contact_mode": c_mode,
            "output_mode": o_mode, "key_mode": k_mode, "layer_name": target_layer if o_mode == "OFFSET_LAYER" else "",
            "base_anchors_added": int(base_anchors_added),
            "suggested_key_frames": suggested_key_frames[:leg_math.MAX_DIAGNOSTIC_FRAMES],
            "legs": legs_scope, "pelvis_bone": pelvis_ctrl or "", "legs_resolved": _legs_resolved_summary(rig_info),
            "frame_start": target_cur_frame if k_mode == "CURRENT_FRAME" else f0,
            "frame_end": target_cur_frame if k_mode == "CURRENT_FRAME" else f1,
            "frames_evaluated": len(frames), "frames_adjusted": int(frames_adjusted),
            "adjusted_ranges": adjusted_ranges[:leg_math.MAX_DIAGNOSTIC_FRAMES],
            "pin_start": bool(pin_start), "pin_end": bool(pin_end),
            "fps": round(fps, 3), "soft_ratio": round(rs, 4), "max_ratio": round(rm, 4),
            "max_pelvis_drop_mm": round(max_pelvis_drop_m * 1000.0, 2),
            "max_foot_drift_mm": round(max_foot_drift_m * 1000.0, 2),
            "max_effector_shift_mm": round(max_effector_shift_m * 1000.0, 2),
            "max_extension_before": before_metrics["max_target_extension_ratio"],
            "max_extension_after": after_metrics["max_target_extension_ratio"],
            "max_evaluated_extension_before": before_metrics["max_evaluated_extension_ratio"],
            "max_evaluated_extension_after": after_metrics["max_evaluated_extension_ratio"],
            "hyperextended_frames_before": before_metrics["hyperextended_frames"],
            "hyperextended_frames_after": after_metrics["hyperextended_frames"],
            "pop_frames_before": before_metrics["pop_frames"], "pop_frames_after": after_metrics["pop_frames"],
            "flip_frames_before": before_metrics["flip_frames"], "flip_frames_after": after_metrics["flip_frames"],
            "max_knee_snap_deg_before": before_metrics["max_knee_snap_deg"],
            "max_knee_snap_deg_after": after_metrics["max_knee_snap_deg"],
            "max_knee_vel_deg_s_before": before_metrics["max_knee_vel_deg_s"],
            "max_knee_vel_deg_s_after": after_metrics["max_knee_vel_deg_s"],
            "worst_extension_frame_before": before_metrics["worst_extension_frame"],
            "worst_extension_frame_after": after_metrics["worst_extension_frame"],
            "worst_snap_frame_before": before_metrics["worst_snap_frame"],
            "worst_snap_frame_after": after_metrics["worst_snap_frame"],
            "pop_frame_numbers_before": before_metrics["pop_frame_numbers"],
            "pop_frame_numbers_after": after_metrics["pop_frame_numbers"],
            "hyperextended_frame_numbers_before": before_metrics["hyperextended_frame_numbers"],
            "hyperextended_frame_numbers_after": after_metrics["hyperextended_frame_numbers"],
            "pelvis_drop_clamped_frames": capped_frame_nums, "infeasible_frames": infeasible_frame_nums,
            "per_leg_before": before_metrics["per_leg"], "per_leg_after": after_metrics["per_leg"],
            "created_action": created_action,
        }
    except Exception:
        aol.replay_journal(journal)
        if mute_token is not None and orig_action is not None:
            aol.restore_layer_state(orig_action, mute_token)
        if created_action is not None:
            try:
                if armature.animation_data is not None:
                    armature.animation_data.action = orig_action
                    if orig_slot is not None and orig_action is not None:
                        armature.animation_data.action_slot = orig_slot
                if created_action.users == 0:
                    bpy.data.actions.remove(created_action)
            except Exception:
                pass
        elif armature.animation_data is not None and orig_slot is None:
            try:
                armature.animation_data.action_slot = None
            except Exception:
                pass
        raise
    finally:
        scene.frame_set(orig_frame, subframe=orig_subframe)
