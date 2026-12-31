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
    ik_controls,
    ik_soft,
)
from .animator_leg_antipop_io import (
    MAX_ANTIPOP_FRAMES,
    _active_spans,
    _all_antipop_writable_paths,
    _detect_exterior_pins,
    _ensure_action_and_safe_slot,
    _live_name,
    _preflight_actual_writes,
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
    _fk_chain_bones,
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


def _resolve_limb_ends_for_soft_ik(armature, legs="BOTH", limb_scope="LEGS"):
    """Return set of limb end bone names matching ``(legs, limb_scope)`` on Angelo IK limbs."""
    l_scope = str(limb_scope or "LEGS").upper()
    if l_scope not in leg_math.LIMB_SCOPES:
        raise ValueError(f"Unsupported limb_scope {limb_scope!r}; expected one of {leg_math.LIMB_SCOPES}")
    legs_scope = str(legs or "BOTH").upper()
    if legs_scope not in leg_math.LEG_SCOPES:
        raise ValueError(f"Unsupported legs scope {legs!r}; expected one of {leg_math.LEG_SCOPES}")
    selected_sides = set(("Left", "Right") if legs_scope == "BOTH" else (("Left",) if legs_scope == "LEFT" else ("Right",)))
    states = ik_controls.limb_states(armature)
    ends = set()
    for st in states:
        role = str(st.get("role") or "")
        kind = str(st.get("kind") or "")
        if l_scope == "LEGS" and kind != "LEG":
            continue
        if l_scope == "ARMS" and kind != "ARM":
            continue
        if not any(role.startswith(sd) for sd in selected_sides) and legs_scope != "BOTH":
            continue
        ends.add(st["end"])
    return ends


def manage_live_soft_ik(
    armature,
    *,
    operation="LIVE_SOFT_IK_INSPECT",
    legs="BOTH",
    limb_scope="LEGS",
    strength=1.0,
    soft_ratio=leg_math.DEFAULT_SOFT_RATIO,
    max_ratio=leg_math.DEFAULT_MAX_RATIO,
):
    """Install, update, inspect, or remove live cycle-free Simple-Expression Soft-IK on Angelo IK limbs."""
    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        raise ValueError("Live Soft-IK requires an ARMATURE object")
    if armature.mode == "EDIT":
        raise RefusalError("Exit Edit Mode before configuring Live Soft-IK", code="VALIDATION")
    op = str(operation or "LIVE_SOFT_IK_INSPECT").upper()
    if op not in ("LIVE_SOFT_IK_INSPECT", "LIVE_SOFT_IK_SET", "LIVE_SOFT_IK_REMOVE"):
        raise ValueError(
            f"Unsupported Live Soft-IK operation {operation!r}; "
            "expected 'LIVE_SOFT_IK_INSPECT', 'LIVE_SOFT_IK_SET', or 'LIVE_SOFT_IK_REMOVE'"
        )
    ends = _resolve_limb_ends_for_soft_ik(armature, legs=legs, limb_scope=limb_scope)
    if op == "LIVE_SOFT_IK_INSPECT":
        return {
            "operation": op,
            "limb_scope": str(limb_scope or "LEGS").upper(),
            "legs": str(legs or "BOTH").upper(),
            "limbs": ik_soft.soft_ik_status(armature, ends=ends),
        }
    if op == "LIVE_SOFT_IK_REMOVE":
        if not ends:
            raise RefusalError(
                f"No matching Angelo IK limbs found for limb_scope={str(limb_scope or 'LEGS').upper()!r}, "
                f"legs={str(legs or 'BOTH').upper()!r}; refusing to remove unrelated limbs",
                code="VALIDATION",
            )
        res = ik_soft.remove_soft_ik(armature, ends=ends)
        return {
            "operation": op,
            "limb_scope": str(limb_scope or "LEGS").upper(),
            "legs": str(legs or "BOTH").upper(),
            **res,
            "limbs": ik_soft.soft_ik_status(armature, ends=ends),
        }
    if not ends:
        raise RefusalError(
            "No matching Angelo IK limbs found; add IK controls first (angelo.add_ik_controls)",
            code="VALIDATION",
        )
    res = ik_soft.install_soft_ik(
        armature, ends=ends, strength=strength, soft_ratio=soft_ratio, max_ratio=max_ratio,
    )
    return {
        "operation": op,
        "limb_scope": str(limb_scope or "LEGS").upper(),
        "legs": str(legs or "BOTH").upper(),
        **res,
    }


def _build_switch_protection(frame_modes_list):
    """Return ``(protected_mask, spans, has_switch, has_blend)`` for one limb's per-frame modes."""
    n = len(frame_modes_list)
    prot = [False] * n
    has_blend = False
    has_switch = False
    for i, m in enumerate(frame_modes_list):
        if m == "BLEND":
            prot[i] = True
            has_blend = True
        if i > 0 and frame_modes_list[i] != frame_modes_list[i - 1]:
            has_switch = True
            prot[i] = True
            prot[i - 1] = True
    return prot, has_switch, has_blend


def inspect_leg_knee_pop(
    scene,
    armature,
    *,
    frame_start=None,
    frame_end=None,
    legs="BOTH",
    limb_scope="LEGS",
    soft_ratio=leg_math.DEFAULT_SOFT_RATIO,
    max_ratio=leg_math.DEFAULT_MAX_RATIO,
    pelvis_bone="",
    left_foot_bone="",
    right_foot_bone="",
    view_layer=None,
):
    """Pure read-only diagnostic pass for straight-limb popping (zero mutations, zero Action creation)."""
    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        raise ValueError("Soft Leg Anti-Pop requires an ARMATURE object")
    if armature.mode == "EDIT":
        raise RefusalError("Exit Edit Mode before inspecting leg knee pops", code="VALIDATION")
    legs_scope = str(legs or "BOTH").upper()
    if legs_scope not in leg_math.LEG_SCOPES:
        raise ValueError(f"Unsupported legs scope {legs!r}; expected one of {leg_math.LEG_SCOPES}")
    l_scope = str(limb_scope or "LEGS").upper()
    if l_scope not in leg_math.LIMB_SCOPES:
        raise ValueError(f"Unsupported limb_scope {limb_scope!r}; expected one of {leg_math.LIMB_SCOPES}")
    rs, rm, _, _ = leg_math.clamp_soft_params(soft_ratio, max_ratio)
    if not (leg_math.MIN_SOFT_RATIO <= rs <= leg_math.MAX_SOFT_RATIO):
        raise ValueError(f"soft_ratio must be in [{leg_math.MIN_SOFT_RATIO}, {leg_math.MAX_SOFT_RATIO}]")
    if not (rs < rm <= leg_math.MAX_MAX_RATIO):
        raise ValueError(f"max_ratio must be > soft_ratio and <= {leg_math.MAX_MAX_RATIO}")

    f0, f1 = _resolve_frame_bounds(scene, armature, frame_start, frame_end)
    rig_info = _resolve_leg_rig(
        armature, legs_scope=legs_scope, pelvis_bone=pelvis_bone,
        left_foot_bone=left_foot_bone, right_foot_bone=right_foot_bone, solve_mode="SOFT_IK_EFFECTOR",
        limb_scope=l_scope,
    )
    try:
        rig_info = _resolve_leg_rig(
            armature, legs_scope=legs_scope, pelvis_bone=pelvis_bone,
            left_foot_bone=left_foot_bone, right_foot_bone=right_foot_bone, solve_mode="AUTO",
            limb_scope=l_scope,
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
    switch_spans = {
        leg["side"]: leg_math.segment_ik_fk_states(sample["frame_modes"][leg["side"]], frames)
        for leg in rig_info["selected_legs"]
    }
    live_soft_active = any(
        max(sample["live_soft_strengths"][leg["side"]], default=0.0) > 1e-4
        for leg in rig_info["selected_legs"]
    )
    needs_softening = (
        metrics["max_target_extension_ratio"] > rs + 1e-4
        or metrics["hyperextended_frames"] > 0
        or metrics["pop_frames"] > 0
    )
    return {
        "operation": "INSPECT",
        "verdict": "NEEDS_SOFTENING" if needs_softening else "CLEAN",
        "rig_mode": rig_info["rig_mode"],
        "limb_scope": l_scope,
        "pelvis_bone": rig_info["pelvis_ctrl"] or "",
        "legs_resolved": _legs_resolved_summary(rig_info),
        "switch_spans": switch_spans,
        "live_soft_ik_active": bool(live_soft_active),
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
            "solve_mode": "AUTO" if (rig_info["pelvis_ctrl"] and l_scope != "ARMS") else "SOFT_IK_EFFECTOR",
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
        if leg.get("kind", "LEG") != "LEG":
            continue
        side = leg["side"]
        b_ank, b_tgt = sample["ankle_tracks"][side], sample["target_ankle_tracks"][side]
        a_ank, a_tgt = verify_ankles[side], verify_targets[side]
        w_list = stance_by_side[side]
        modes_list = sample.get("frame_modes", {}).get(side)
        for i in verify_indices:
            if w_list[i] < 0.5:
                continue
            is_ik_frame = (modes_list[i] == "IK") if modes_list else (leg["mode"] in ("ANGELO_IK", "EXTERNAL_IK"))
            if is_ik_frame:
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
    limb_scope="LEGS",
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
    jitter_damp=leg_math.DEFAULT_JITTER_DAMP,
    pelvis_bone="",
    left_foot_bone="",
    right_foot_bone="",
    view_layer=None,
    staged_context=None,
    target_ref=None,
):
    """Eliminate limb popping, hyperextension, and optional micro-jitter across ``[frame_start, frame_end]``."""
    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        raise ValueError("Soft Leg Anti-Pop requires an ARMATURE object")

    legs_scope = str(legs or "BOTH").upper()
    if legs_scope not in leg_math.LEG_SCOPES:
        raise ValueError(f"Unsupported legs scope {legs!r}; expected one of {leg_math.LEG_SCOPES}")
    l_scope = str(limb_scope or "LEGS").upper()
    if l_scope not in leg_math.LIMB_SCOPES:
        raise ValueError(f"Unsupported limb_scope {limb_scope!r}; expected one of {leg_math.LIMB_SCOPES}")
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
    j_damp = max(0.0, min(1.0, float(jitter_damp or 0.0)))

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
        limb_scope=l_scope,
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
    clear_pelvis = (mode != "SOFT_IK_EFFECTOR") and any(lg.get("kind", "LEG") == "LEG" for lg in selected_legs)
    scoped_clear_paths = _all_antipop_writable_paths(
        armature, rig_info, selected_only=True, include_pelvis=clear_pelvis,
    ) | wanted_paths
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
    has_fk = any(
        leg["mode"] == "FK" or leg.get("angelo_limb") is not None or leg.get("ik_con_name") is not None
        for leg in all_legs
    )

    created_action = None
    journal = []
    mute_token = None
    offset_write_res = None
    extra_warnings = list(preflight_warnings)
    base_anchors_added = 0
    suggested_key_frames = []
    written_int_frames = []
    switch_spans = {}
    live_soft_active = False

    try:
        if o_mode == "OFFSET_LAYER" and orig_action is not None:
            mute_token = aol.mute_owned_layer_for_sampling(orig_action, target_layer, leg_math.ANTIPOP_OWNER_TAG)

        sample = _sample_leg_state(
            scene, armature, rig_info, frames, need_controls=True, need_fk=has_fk,
            force_scene_eval=(o_mode == "OFFSET_LAYER"),
        )
        before_metrics = leg_math.detect_knee_pops(_build_leg_tracks(selected_legs, sample, frames), fps=fps)

        stance_by_side = {}
        protected_by_side = {}
        any_blend_preserved = False
        for leg in all_legs:
            side = leg["side"]
            modes_list = sample["frame_modes"][side]
            prot, _has_sw, has_bl = _build_switch_protection(modes_list)
            protected_by_side[side] = prot
            if has_bl:
                any_blend_preserved = True
            switch_spans[side] = leg_math.segment_ik_fk_states(modes_list, frames)
            if leg.get("kind", "LEG") == "ARM":
                stance_by_side[side] = [0.0] * len(frames)
            else:
                avg_len = (sum(sample["upper_lens"][side]) + sum(sample["lower_lens"][side])) / max(len(frames), 1)
                stance_by_side[side] = leg_math.infer_leg_stance_weights(
                    sample["target_ankle_tracks"][side], avg_len, fps=fps, contact_mode=c_mode,
                    rest_ankle_z=sample["rest_ankle_z"][side], hip_pts=sample["hip_tracks"][side],
                )
        if any_blend_preserved:
            extra_warnings.append("IK_FK_BLEND_PRESERVED")
        live_soft_active = any(
            max(sample["live_soft_strengths"][leg["side"]], default=0.0) > 1e-4
            for leg in selected_legs
        )
        # Verify sampled SoftTarget matches predicted live Soft-IK response when active.
        for leg in selected_legs:
            side = leg["side"]
            if not leg.get("soft_target"):
                continue
            lp_seq = sample["live_soft_params"][side]
            for i in range(len(frames)):
                w_i, s_i, m_i = lp_seq[i]
                if w_i <= 1e-4 or sample["frame_modes"][side][i] != "IK":
                    continue
                tot_i = max(sample["upper_lens"][side][i] + sample["lower_lens"][side][i], 1e-6)
                raw_r = (Vector(sample["target_ankle_tracks"][side][i]) - Vector(sample["hip_tracks"][side][i])).length / tot_i
                pred_r = ik_soft.soft_ik_effective_ratio(raw_r, w_i, s_i, m_i)
                obs_r = (Vector(sample["live_soft_tracks"][side][i]) - Vector(sample["hip_tracks"][side][i])).length / tot_i
                if abs(obs_r - pred_r) > 0.025:
                    if "LIVE_SOFT_IK_MISMATCH" not in extra_warnings:
                        extra_warnings.append("LIVE_SOFT_IK_MISMATCH")
                    break

        frames_adjusted = 0
        max_pelvis_drop_m = max_effector_shift_m = 0.0
        capped_frame_nums, infeasible_frame_nums = [], []
        active_mask = [False] * len(frames)
        pelvis_active_mask = [False] * len(frames)
        effectors_to_write = {}
        ik_soft_ankles_by_side = {}
        fk_soft_ankles_by_side = {}
        fk_frame_masks = {}
        fk_legs_active = []
        deltas = [(0.0, 0.0, 0.0)] * len(frames)
        fk_writes = pelvis_locs = None

        all_leg_only = [lb for lb in all_legs if lb.get("kind", "LEG") == "LEG"]
        selected_leg_only = [lb for lb in selected_legs if lb.get("kind", "LEG") == "LEG"]
        pelvis_protected = [
            any(protected_by_side[lg["side"]][i] for lg in all_leg_only)
            for i in range(len(frames))
        ] if all_leg_only else [False] * len(frames)

        # 1. Pelvis pass (legs only, AUTO / PELVIS_3D; arms NEVER pull pelvis).
        if mode != "SOFT_IK_EFFECTOR" and selected_leg_only and pelvis_ctrl:
            leg_inputs = []
            live_soft_by_leg = []
            for leg in selected_leg_only:
                side = leg["side"]
                modes_list = sample["frame_modes"][side]
                # Pelvis solves IK frames (and pure-FK legs when all frames are FK); protect shared switch/blend frames.
                all_fk_leg = all(m == "FK" for m in modes_list)
                w_pelvis = []
                for idx in range(len(frames)):
                    if pelvis_protected[idx]:
                        w_pelvis.append(0.0)
                    elif modes_list[idx] == "IK" or all_fk_leg:
                        w_pelvis.append(stance_by_side[side][idx])
                    else:
                        w_pelvis.append(0.0)
                leg_inputs.append((
                    sample["hip_tracks"][side], sample["target_ankle_tracks"][side],
                    sample["upper_lens"][side], sample["lower_lens"][side], w_pelvis,
                ))
                live_soft_by_leg.append(sample["live_soft_params"][side])
            deltas, diag = leg_math.solve_pelvis_antipop_offsets(
                leg_inputs, fps=fps, soft_ratio=rs, max_ratio=rm, strength=alpha,
                max_drop_ratio=drop_cap, solve_mode=mode, pin_start=pin_start, pin_end=pin_end,
                return_diagnostics=True, protected_mask=pelvis_protected,
                live_soft_by_leg=live_soft_by_leg, jitter_damp=j_damp,
            )
            capped_frame_nums = [frames[i] for i in diag["capped_frames"][:leg_math.MAX_DIAGNOSTIC_FRAMES]]
            infeasible_frame_nums = [frames[i] for i in diag["infeasible_frames"][:leg_math.MAX_DIAGNOSTIC_FRAMES]]
            for idx, d_vec in enumerate(deltas):
                if pelvis_protected[idx]:
                    deltas[idx] = (0.0, 0.0, 0.0)
                    continue
                mag = math.sqrt(d_vec[0] * d_vec[0] + d_vec[1] * d_vec[1] + d_vec[2] * d_vec[2])
                if mag > 1e-6:
                    pelvis_active_mask[idx] = active_mask[idx] = True
                    max_pelvis_drop_m = max(max_pelvis_drop_m, mag)
            if any(pelvis_active_mask):
                pelvis_locs = [p_inv @ (p_w.translation + Vector(d_vec)) for (p_w, p_inv), d_vec in zip(sample["pelvis_rows"], deltas)]

        # 2. Effector & FK spans (handles SOFT_IK_EFFECTOR legs, all ARMS, and FK spans in mixed IK/FK clips).
        any_pelvis_drop = any(pelvis_active_mask)
        for leg in all_legs:
            side = leg["side"]
            is_arm = leg.get("kind", "LEG") == "ARM"
            modes_list = sample["frame_modes"][side]
            prot = protected_by_side[side]
            has_ik_frames = any(m == "IK" for m in modes_list)
            has_fk_frames = any(m == "FK" for m in modes_list)

            # Determine shifted limb root positions (arms above pelvis inherit pelvis translation deltas).
            inherits_pelvis = bool(pelvis_ctrl) and (
                not is_arm or _is_ancestor(armature, pelvis_ctrl, leg["upper"])
            )
            if inherits_pelvis and any_pelvis_drop:
                root_pts = [
                    (h[0] + deltas[i][0], h[1] + deltas[i][1], h[2] + deltas[i][2])
                    for i, h in enumerate(sample["hip_tracks"][side])
                ]
            else:
                root_pts = sample["hip_tracks"][side]

            # 2a. IK effector softening for SOFT_IK_EFFECTOR legs OR selected arms.
            if leg["selected"] and has_ik_frames and (mode == "SOFT_IK_EFFECTOR" or is_arm):
                base_w = (
                    [1.0] * len(frames) if is_arm
                    else leg_math.effector_soft_weights(stance_by_side[side], contact_mode=c_mode)
                )
                eff_w = [
                    (0.0 if (modes_list[i] != "IK" or prot[i]) else base_w[i])
                    for i in range(len(frames))
                ]
                soft_ends = leg_math.solve_effector_soft_ik(
                    root_pts, sample["target_ankle_tracks"][side],
                    sample["upper_lens"][side], sample["lower_lens"][side],
                    weights=eff_w, fps=fps, soft_ratio=rs, max_ratio=rm, strength=alpha,
                    pin_start=pin_start, pin_end=pin_end,
                    live_soft_params=sample["live_soft_params"][side],
                    jitter_damp=j_damp, protected_mask=prot,
                )
                eff_mask = [False] * len(frames)
                for idx in range(len(frames)):
                    shift = (Vector(soft_ends[idx]) - Vector(sample["target_ankle_tracks"][side][idx])).length
                    if shift > 1e-6:
                        eff_mask[idx] = active_mask[idx] = True
                        max_effector_shift_m = max(max_effector_shift_m, shift)
                if any(eff_mask) and leg.get("effector") and sample["eff_rows"][side]:
                    ik_soft_ankles_by_side[side] = soft_ends
                    locs = [
                        eff_inv @ (eff_w_m.translation + (Vector(soft_ends[idx]) - Vector(sample["target_ankle_tracks"][side][idx])))
                        for idx, (eff_w_m, eff_inv) in enumerate(sample["eff_rows"][side])
                    ]
                    effectors_to_write[side] = (leg["effector"], locs, eff_mask)

            # 2b. FK spans: pure-FK limbs, FK legs needing pelvis follow (including mixed IK/FK!), or FK sub-spans.
            if has_fk_frames and sample["fk_rows"][side]:
                all_fk_leg = all(m == "FK" for m in modes_list)
                need_pelvis_fk_follow = (not is_arm) and (mode != "SOFT_IK_EFFECTOR") and any_pelvis_drop
                fk_need_mask = [False] * len(frames)
                if leg["selected"] and (mode == "SOFT_IK_EFFECTOR" or is_arm or not all_fk_leg):
                    # Direct 2-bone FK softening on FK frames (hoisted weight table avoids quadratic work).
                    eff_soft_w_all = (
                        None if (is_arm or not all_fk_leg)
                        else leg_math.effector_soft_weights(stance_by_side[side], contact_mode=c_mode)
                    )
                    fk_w = [
                        (0.0 if (modes_list[i] != "FK" or prot[i]) else (
                            1.0 if (is_arm or not all_fk_leg) else eff_soft_w_all[i]
                        ))
                        for i in range(len(frames))
                    ]
                    fk_soft_ends = leg_math.solve_effector_soft_ik(
                        root_pts, sample["ankle_tracks"][side],
                        sample["upper_lens"][side], sample["lower_lens"][side],
                        weights=fk_w, fps=fps, soft_ratio=rs, max_ratio=rm, strength=alpha,
                        pin_start=pin_start, pin_end=pin_end,
                        jitter_damp=j_damp, protected_mask=prot,
                    )
                    any_fk_shift = False
                    for idx in range(len(frames)):
                        if modes_list[idx] != "FK" or prot[idx]:
                            continue
                        shift = (Vector(fk_soft_ends[idx]) - Vector(sample["ankle_tracks"][side][idx])).length
                        if shift > 1e-6:
                            fk_need_mask[idx] = active_mask[idx] = True
                            any_fk_shift = True
                            max_effector_shift_m = max(max_effector_shift_m, shift)
                    if any_fk_shift:
                        fk_soft_ankles_by_side[side] = fk_soft_ends
                if need_pelvis_fk_follow:
                    for idx in range(len(frames)):
                        if pelvis_active_mask[idx] and modes_list[idx] == "FK" and not prot[idx]:
                            fk_need_mask[idx] = True
                if any(fk_need_mask):
                    fk_frame_masks[side] = fk_need_mask
                    fk_legs_active.append(leg)

        if fk_legs_active:
            combined_fk_mask = [any(fk_frame_masks[lg["side"]][i] for lg in fk_legs_active) for i in range(len(frames))]
            fk_writes = (deltas, fk_soft_ankles_by_side if fk_soft_ankles_by_side else None, combined_fk_mask)
        frames_adjusted = sum(1 for on in active_mask if on)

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
            # Post-sample writability guard on the ACTUAL bones/paths before creating any Action or mutating curves.
            _preflight_actual_writes(
                armature, rig_info,
                write_pelvis=(pelvis_locs is not None and bool(pelvis_ctrl)),
                effectors_to_write=effectors_to_write,
                fk_legs_active=fk_legs_active,
                staged_context=staged_context, target_ref=target_ref,
                output_mode=o_mode, layer_name=target_layer,
            )
            action, created_action = _ensure_action_and_safe_slot(armature, live_name, staged_context=staged_context)
            slot = getattr(armature.animation_data, "action_slot", None)
            preserve_const = pin_start or pin_end or (f0 > int(scene.frame_start)) or (f1 < int(scene.frame_end))
            fk_eligible_by_bone = {}
            for lg in fk_legs_active:
                lg_elig = [m == "FK" for m in sample["frame_modes"][lg["side"]]]
                for bn in _fk_chain_bones(lg):
                    fk_eligible_by_bone[bn] = lg_elig

            if o_mode == "OFFSET_LAYER":
                offset_entries = []
                if pelvis_locs is not None and pelvis_ctrl:
                    p_entries, p_ranges = aw.build_pelvis_offset_entries(
                        armature, pelvis_ctrl, frames, deltas, sample["pelvis_rows"], pelvis_active_mask,
                        key_times=key_times_union,
                    )
                    offset_entries.extend(p_entries)
                    adjusted_ranges.extend(p_ranges)
                for side, (eff_name, _locs, leg_mask) in effectors_to_write.items():
                    e_entries, e_ranges = aw.build_effector_offset_entries(
                        armature, eff_name, frames, ik_soft_ankles_by_side[side], sample["target_ankle_tracks"][side],
                        sample["eff_rows"][side], leg_mask, key_times=key_times_union,
                    )
                    offset_entries.extend(e_entries)
                    adjusted_ranges.extend(e_ranges)
                if fk_writes is not None:
                    fk_targets, fk_spans_by_bone = _collect_fk_leg_targets(
                        armature, frames, sample, fk_legs_active, fk_writes, pelvis_ctrl, stance_by_side,
                        fk_frame_masks=fk_frame_masks, jitter_damp=j_damp, protected_by_side=protected_by_side,
                    )
                    offset_entries.extend(aw.build_fk_offset_entries(
                        armature, frames, fk_targets, sample["fk_base_locals"], fk_spans_by_bone,
                        key_times=key_times_union, fk_eligible_by_bone=fk_eligible_by_bone,
                    ))
                    if not adjusted_ranges:
                        for b_spans in fk_spans_by_bone.values():
                            for s, e in b_spans:
                                rng = [frames[s], frames[e]]
                                if rng not in adjusted_ranges:
                                    adjusted_ranges.append(rng)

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
                        spans = _active_spans(pelvis_active_mask, pad=1)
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
                        fk_ranges = _write_fk_leg_spans(
                            armature, bag, frames, sample, fk_legs_active, fk_writes, pelvis_ctrl, stance_by_side,
                            preserve_const=preserve_const, journal=journal,
                            fk_frame_masks=fk_frame_masks, jitter_damp=j_damp, protected_by_side=protected_by_side,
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
                        fk_targets, _fk_spans = _collect_fk_leg_targets(
                            armature, frames, sample, fk_legs_active, fk_writes, pelvis_ctrl, stance_by_side,
                            fk_frame_masks=fk_frame_masks, jitter_damp=j_damp, protected_by_side=protected_by_side,
                        )
                        for bn, tmap in fk_targets.items():
                            pb_fk = armature.pose.bones[bn]
                            rkey = tmap.get("rot_path")
                            dp_r = pb_fk.path_from_id(rkey)
                            fk_paths = {dp_r}
                            dp_l = pb_fk.path_from_id("location") if (not pb_fk.bone.use_connect and "location" in tmap) else None
                            if dp_l:
                                fk_paths.add(dp_l)
                            b_times = [float(target_cur_frame)] if k_mode == "CURRENT_FRAME" else aw.collect_key_times(armature, slot, fk_paths, f0, f1)
                            elig = fk_eligible_by_bone.get(bn)
                            if elig is not None:
                                b_times = [
                                    t for t in b_times
                                    if 0 <= int(round(float(t) - float(frames[0]))) < len(elig)
                                    and elig[int(round(float(t) - float(frames[0])))]
                                ]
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
            "ONE_FRAME_SPIKE", "PLANTED_FOOT_DRIFT", "LIVE_SOFT_IK_MISMATCH",
        )):
            verdict = "PARTIAL"
        else:
            verdict = "SOLVED"

        return {
            "operation": "APPLY", "verdict": verdict, "warnings": warnings,
            "layer_cleared": bool(layer_cleared),
            "rig_mode": rig_mode, "limb_scope": l_scope, "solve_mode": mode, "contact_mode": c_mode,
            "output_mode": o_mode, "key_mode": k_mode, "layer_name": target_layer if o_mode == "OFFSET_LAYER" else "",
            "jitter_damp": round(j_damp, 4),
            "switch_spans": switch_spans,
            "live_soft_ik_active": bool(live_soft_active),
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
