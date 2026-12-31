# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Direct mathematical Multi-Pivot bake & inspector (zero helper objects, BASE or OFFSET_LAYER)."""

import math

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from . import (
    anim_channels,
    anim_offset_layer as aol,
    anim_offset_math as om,
    animator_leg_antipop_io as anti_io,
    animator_pivot_bank as pbank,
    animator_pivot_core as pcore,
    animator_pivot_math as pmath,
    animator_pivot_session as psess,
)
from .refusal_codes import RefusalError


def _target_bounds_world(target_obj, bone_name=""):
    """Collect representative world-space bounding corners for pivot suggestions."""
    if target_obj.type == "ARMATURE" and bone_name:
        pb = target_obj.pose.bones.get(bone_name)
        if pb is None:
            return [], (0.0, 0.0, 0.0)
        mw = target_obj.matrix_world
        head_w = mw @ pb.head
        tail_w = mw @ pb.tail
        r = max(0.03, (tail_w - head_w).length * 0.25)
        corners = [
            (head_w.x - r, head_w.y - r, min(head_w.z, tail_w.z) - r * 0.5),
            (head_w.x + r, head_w.y + r, max(head_w.z, tail_w.z) + r * 0.5),
            (tail_w.x - r, tail_w.y - r, min(head_w.z, tail_w.z) - r * 0.5),
            (tail_w.x + r, tail_w.y + r, max(head_w.z, tail_w.z) + r * 0.5),
        ]
        return corners, (float(head_w.x), float(head_w.y), float(head_w.z))
    if hasattr(target_obj, "bound_box") and target_obj.bound_box:
        mw = target_obj.matrix_world
        corners = [tuple(mw @ Vector(c)) for c in target_obj.bound_box]
        pos = mw.translation
        return corners, (float(pos.x), float(pos.y), float(pos.z))
    pos = target_obj.matrix_world.translation
    return [], (float(pos.x), float(pos.y), float(pos.z))


def inspect_multi_pivot(scene, target_obj, *, bone_name="", view_layer=None):
    """Read-only inspection: active live Multi-Pivot sessions plus suggested contact pivots."""
    vl = view_layer or scene.view_layers[0]
    vl.update()
    corners, pos = _target_bounds_world(target_obj, bone_name=bone_name)
    low_bn = str(bone_name or "").lower()
    is_foot = any(tok in low_bn for tok in ("foot", "ankle", "toe", "leg", "足"))
    suggestions = pmath.suggest_contact_pivots(corners, pos, is_foot=is_foot)
    sessions = []
    for base in psess.list_active_pivot_sessions(scene):
        tgt = base.get("angelo_pivot_target")
        sessions.append({
            "session_base": base.name,
            "target_object": tgt.name if tgt is not None else "",
            "bone_name": str(base.get("angelo_pivot_bone") or ""),
            "pivots": [p.name for p in psess._session_pivots(base)],
        })
    bank_info = pbank.inspect_pivot_bank(scene, target_obj, bone_name=bone_name, view_layer=vl)
    return {
        "target_object": target_obj.name,
        "bone_name": bone_name or "",
        "active_sessions": sessions,
        "suggested_pivots": suggestions,
        "active_bank_pivot": bank_info["active_pivot"],
        "bank_pivots": bank_info["pivots"],
    }


def _wanted_paths_for_target(target_obj, bone_name=""):
    ent = target_obj.pose.bones[bone_name] if (target_obj.type == "ARMATURE" and bone_name) else target_obj
    esc = bpy.utils.escape_identifier(bone_name) if bone_name else ""
    prefix = f'pose.bones["{esc}"].' if bone_name else ""
    rpath = pcore._rot_data_path(ent)
    return {prefix + "location", prefix + rpath}, prefix + "location", prefix + rpath


def _all_transform_paths_for_target(bone_name=""):
    esc = bpy.utils.escape_identifier(bone_name) if bone_name else ""
    prefix = f'pose.bones["{esc}"].' if bone_name else ""
    return {
        prefix + "location",
        prefix + "rotation_euler",
        prefix + "rotation_quaternion",
        prefix + "rotation_axis_angle",
    }


def _restore_entity_local(ent, rot_attr, loc_tuple, rot_tuple, scl_tuple):
    """Restore an object or pose bone's local transform properties cleanly across all rotation modes."""
    ent.location = loc_tuple
    setattr(ent, rot_attr, rot_tuple)
    ent.scale = scl_tuple


def _write_and_verify_goals(
    scene,
    target_obj,
    bone_name,
    frames,
    goal_whole,
    goal_half,
    *,
    output_mode="BASE",
    layer_name="Multi-Pivot",
    key_location=True,
    key_rotation=True,
    mute_constraints=(),
    view_layer=None,
    live_name=None,
    interpolation="BEZIER",
    already_muted_token=None,
    key_mode="DENSE",
    knot_frames=None,
    max_slip_mm=pmath.DEFAULT_SPARSE_SLIP_MM,
    contact_specs=None,
):
    """Solve exact local transforms for ``goal_whole``, write to BASE or OFFSET_LAYER, and verify whole + half frames.

    When ``key_mode == 'SPARSE_FIT'``, writes only seed knot frames plus adaptively refined midpoint frames
    until actual Blender-evaluated whole + half-frame origin AND contact-pivot errors meet ``max_slip_mm`` and
    ``0.5 deg`` (falling back to verified dense keys cleanly if sparse refinement cannot satisfy tolerance).
    """
    vl = view_layer or scene.view_layers[0]
    omode = str(output_mode or "BASE").upper()
    if omode not in pmath.OUTPUT_MODES:
        raise ValueError(f"Unsupported output_mode {output_mode!r}")
    kmode = str(key_mode or "DENSE").upper()
    if kmode not in pmath.PIVOT_KEY_MODES:
        raise ValueError(f"Unsupported key_mode {key_mode!r}")
    slip_tol_mm = max(0.05, min(20.0, float(max_slip_mm or pmath.DEFAULT_SPARSE_SLIP_MM)))

    ent = target_obj.pose.bones[bone_name] if (target_obj.type == "ARMATURE" and bone_name) else target_obj
    if ent is None:
        raise ValueError(f"Bone {bone_name!r} not found")
    wanted_paths, loc_dp, rot_dp = _wanted_paths_for_target(target_obj, bone_name=bone_name)
    ad = getattr(target_obj, "animation_data", None)
    if ad is not None and getattr(ad, "use_tweak_mode", False):
        raise RefusalError("Exit NLA tweak mode before baking Multi-Pivot", code="VALIDATION")
    if ad is not None and getattr(ad, "use_nla", True) and any(
        not getattr(t, "mute", False) and len(getattr(t, "strips", ())) for t in getattr(ad, "nla_tracks", ())
    ):
        raise RefusalError(
            "Active NLA tracks play with or suppress the Action; mute or bake NLA tracks first",
            code="UNSUPPORTED",
        )
    if ad is not None:
        driven = [d.data_path for d in getattr(ad, "drivers", ()) if d.data_path in wanted_paths]
        if driven:
            raise RefusalError(f"Channel {driven[0][:80]} is driven by a Driver", code="UNSUPPORTED")

    muted = []
    action = None
    created_action = None
    orig_frame = int(scene.frame_current)
    orig_sub = float(getattr(scene, "frame_subframe", 0.0))
    rot_attr = pcore._rot_data_path(ent)
    saved_loc = tuple(float(v) for v in ent.location)
    saved_rot = tuple(float(v) for v in getattr(ent, rot_attr))
    saved_scl = tuple(float(v) for v in ent.scale)
    journal = []
    mute_token = already_muted_token
    warnings = []
    base_anchors_added = 0
    all_xform_paths = _all_transform_paths_for_target(bone_name=bone_name)

    def _rollback_all():
        aol.replay_journal(journal)
        if mute_token is not None and action is not None:
            aol.restore_layer_state(action, mute_token)
        if created_action is not None:
            try:
                if target_obj.animation_data is not None and target_obj.animation_data.action == created_action:
                    target_obj.animation_data.action = None
                if created_action.users == 0:
                    bpy.data.actions.remove(created_action)
            except Exception:
                pass
        _restore_entity_local(ent, rot_attr, saved_loc, saved_rot, saved_scl)

    try:
        for c in ent.constraints:
            if c.name in mute_constraints:
                muted.append((c, bool(c.mute)))
                c.mute = True

        action, created_action = pcore._ensure_action_slot(target_obj, live_name=live_name)
        slot = getattr(target_obj.animation_data, "action_slot", None)
        if omode == "OFFSET_LAYER":
            warnings.extend(aol.preflight_offset_layer(action, slot, target_obj, layer_name, psess.OWNER_TAG, all_xform_paths))
            if mute_token is None:
                mute_token = aol.mute_owned_layer_for_sampling(action, layer_name, psess.OWNER_TAG)
        else:
            layers = list(getattr(action, "layers", ()))
            if anim_channels.solo_set(layers):
                raise RefusalError(
                    "An Animation Layer is soloed on this Action; un-solo layers before baking Multi-Pivot onto Base",
                    code="VALIDATION",
                )
            for lyr in layers[1:]:
                if not anim_channels.layer_plays(lyr, False):
                    continue
                lbag = anim_channels.layer_bag(lyr, slot) if slot is not None else None
                if lbag is not None:
                    for c in lbag.fcurves:
                        if c.data_path in wanted_paths and anim_channels.curve_plays(c, target_obj):
                            raise RefusalError(
                                f"Playing Action Layer {lyr.name!r} above Base animates {c.data_path!r}; "
                                "use output_mode='OFFSET_LAYER' or mute upper layers first",
                                code="VALIDATION",
                            )
            bag_check = anim_channels.absolute_channelbag(target_obj, ensure=False, slot=slot)
            if bag_check is not None:
                for c in bag_check.fcurves:
                    if c.data_path in wanted_paths:
                        if c.lock:
                            raise RefusalError(f"F-Curve {c.data_path} is locked", code="VALIDATION")
                        if c.mute:
                            raise RefusalError(f"F-Curve {c.data_path} is muted", code="VALIDATION")
                        if any(not m.mute for m in c.modifiers):
                            raise RefusalError(f"F-Curve {c.data_path} has active F-Modifier", code="UNSUPPORTED")

        # Pass 1 (pure read): capture true base local channels (including animated scale) before mutating `ent`.
        base_loc_by_f = {}
        base_rot_by_f = {}
        base_scl_by_f = {}
        tgt_loc_by_f = {}
        tgt_rot_by_f = {}
        prev_rot = None
        rot_mode = ent.rotation_mode
        for f in frames:
            scene.frame_set(f)
            vl.update()
            base_loc_by_f[f] = tuple(float(v) for v in ent.location)
            base_rot_by_f[f] = tuple(float(v) for v in getattr(ent, rot_attr))
            base_scl_by_f[f] = tuple(float(v) for v in ent.scale)

        # Pass 2 (solve & restore): solve each frame against the true base pose, then restore `ent` so
        # unkeyed static channels never leak solved values from frame f into frame f+1 or anchor_value.
        for f in frames:
            scene.frame_set(f)
            _restore_entity_local(ent, rot_attr, base_loc_by_f[f], base_rot_by_f[f], base_scl_by_f[f])
            vl.update()
            goal_m = psess._rigid_to_matrix(goal_whole[f])
            _, prev_rot = pcore._solve_local_basis_for_world(
                target_obj, goal_m, bone_name=bone_name,
                key_location=key_location, key_rotation=key_rotation, prev_rot=prev_rot,
            )
            tgt_loc_by_f[f] = tuple(float(v) for v in ent.location)
            tgt_rot_by_f[f] = tuple(float(v) for v in getattr(ent, rot_attr))
            _restore_entity_local(ent, rot_attr, saved_loc, saved_rot, saved_scl)

        # Restore original local channels at anchor frame before anchor_value reads unkeyed defaults.
        scene.frame_set(frames[0])
        _restore_entity_local(ent, rot_attr, base_loc_by_f[frames[0]], base_rot_by_f[frames[0]], base_scl_by_f[frames[0]])
        vl.update()

        grp = bone_name if bone_name else "Object Transforms"
        first_w_res = None
        w_res = None
        deltas_by_f = {}
        if omode == "OFFSET_LAYER" and key_rotation:
            prev_delta_rot = None
            for f in frames:
                bl, tl = base_rot_by_f[f], tgt_rot_by_f[f]
                if rot_mode == "QUATERNION":
                    d = om.quaternion_offset_delta(bl, tl)
                    if prev_delta_rot is not None:
                        dot = sum(a * b for a, b in zip(d, prev_delta_rot))
                        if dot < 0.0:
                            d = (-d[0], -d[1], -d[2], -d[3])
                    if d[0] < -1e-6 and "LONG_ARC_QUAT_INFLUENCE" not in warnings:
                        warnings.append("LONG_ARC_QUAT_INFLUENCE")
                    deltas_by_f[f] = d
                    prev_delta_rot = d
                elif rot_mode == "AXIS_ANGLE":
                    deltas_by_f[f] = om.axis_angle_offset_delta(bl, tl)
                else:
                    if prev_delta_rot is not None:
                        ref_eul = Euler(
                            (bl[0] + prev_delta_rot[0], bl[1] + prev_delta_rot[1], bl[2] + prev_delta_rot[2]),
                            rot_mode,
                        )
                    else:
                        ref_eul = Euler(bl, rot_mode)
                    t_compat = Euler(tl, rot_mode).to_quaternion().to_euler(rot_mode, ref_eul)
                    d = om.euler_offset_delta(bl, tuple(t_compat))
                    deltas_by_f[f] = d
                    prev_delta_rot = d

        def _write_selected_frames(sel_frames, *, is_retry=False):
            nonlocal w_res, first_w_res, base_anchors_added
            if is_retry and journal:
                # Atomically restore true pre-operation curves/layers/anchors before re-writing refined keys.
                aol.replay_journal(journal)
                journal.clear()
                scene.frame_set(frames[0])
                _restore_entity_local(
                    ent, rot_attr, base_loc_by_f[frames[0]], base_rot_by_f[frames[0]], base_scl_by_f[frames[0]],
                )
                vl.update()
            if omode == "BASE":
                bag = anim_channels.absolute_channelbag(target_obj, ensure=True, slot=slot)
                if key_location:
                    for ax in range(3):
                        series = [(sel_frames, [tgt_loc_by_f[f][ax] for f in sel_frames])]
                        anti_io._write_channel_spans(
                            bag, grp, loc_dp, ax, series, base_loc_by_f[frames[0]][ax],
                            preserve_exterior_constant=True, journal=journal, interpolation=interpolation,
                        )
                if key_rotation:
                    n_comp = len(tgt_rot_by_f[frames[0]])
                    for ax in range(n_comp):
                        series = [(sel_frames, [tgt_rot_by_f[f][ax] for f in sel_frames])]
                        anti_io._write_channel_spans(
                            bag, grp, rot_dp, ax, series, base_rot_by_f[frames[0]][ax],
                            preserve_exterior_constant=True, journal=journal, interpolation=interpolation,
                        )
            else:
                entries = []
                if key_location:
                    for ax in range(3):
                        pairs = [(f, om.location_offset_delta(base_loc_by_f[f], tgt_loc_by_f[f])[ax]) for f in sel_frames]
                        entries.append((grp, loc_dp, ax, pairs))
                if key_rotation:
                    n_comp = len(tgt_rot_by_f[frames[0]])
                    for ax in range(n_comp):
                        pairs = [(f, deltas_by_f[f][ax]) for f in sel_frames]
                        entries.append((grp, rot_dp, ax, pairs))
                w_res = aol.write_offset_layer_channels(
                    target_obj, action, slot, layer_name, psess.OWNER_TAG, entries,
                    anchor_frame=frames[0], clear_range=(frames[0], frames[-1]),
                    clear_paths=all_xform_paths,
                    interpolation=interpolation, journal=journal,
                )
                if first_w_res is None:
                    first_w_res = w_res
                base_anchors_added = int(w_res["base_anchors_added"])

        c_specs = list(contact_specs or ())

        def _contact_err_mm(actual_rigid, goal_rigid, t_val):
            if not c_specs:
                return 0.0
            worst = 0.0
            tf = float(t_val)
            for t0, t1, p_local in c_specs:
                if t0 - 1e-6 <= tf <= t1 + 1e-6:
                    pa = pmath.rigid_transform_point(actual_rigid, p_local)
                    pg = pmath.rigid_transform_point(goal_rigid, p_local)
                    d_mm = math.sqrt(
                        (pa[0] - pg[0]) ** 2 + (pa[1] - pg[1]) ** 2 + (pa[2] - pg[2]) ** 2
                    ) * 1000.0
                    if d_mm > worst:
                        worst = d_mm
            return worst

        def _measure_all_errors():
            m_pos = m_rot = m_h_pos = m_h_rot = 0.0
            m_tol = 0.1
            err_w, err_h = {}, {}
            eval_w_by_time = {}
            for f in frames:
                scene.frame_set(f)
                vl.update()
                act_m = pcore._read_world_matrix(target_obj, bone_name=bone_name)
                act_loc, act_q, _ = act_m.decompose()
                act_rigid = (
                    (float(act_loc.x), float(act_loc.y), float(act_loc.z)),
                    (float(act_q.w), float(act_q.x), float(act_q.y), float(act_q.z)),
                )
                eval_w_by_time[f] = act_rigid
                want_m = psess._rigid_to_matrix(goal_whole[f])
                pe, re_deg = pcore._measure_world_error_mm(act_m, want_m)
                ce = _contact_err_mm(act_rigid, goal_whole[f], f)
                eff_pe = max(pe, ce)
                err_w[f] = (eff_pe, re_deg)
                m_pos = max(m_pos, eff_pe)
                m_rot = max(m_rot, re_deg)
                m_tol = max(m_tol, om.position_tolerance_m(goal_whole[f][0]) * 1000.0)
            for f, want_h in (goal_half or {}).items():
                scene.frame_set(f, subframe=0.5)
                vl.update()
                act_m = pcore._read_world_matrix(target_obj, bone_name=bone_name)
                act_loc, act_q, _ = act_m.decompose()
                act_rigid = (
                    (float(act_loc.x), float(act_loc.y), float(act_loc.z)),
                    (float(act_q.w), float(act_q.x), float(act_q.y), float(act_q.z)),
                )
                eval_w_by_time[f + 0.5] = act_rigid
                want_m = psess._rigid_to_matrix(want_h)
                pe, re_deg = pcore._measure_world_error_mm(act_m, want_m)
                ce = _contact_err_mm(act_rigid, want_h, f + 0.5)
                eff_pe = max(pe, ce)
                err_h[f] = (eff_pe, re_deg)
                m_h_pos = max(m_h_pos, eff_pe)
                m_h_rot = max(m_h_rot, re_deg)
            return m_pos, m_rot, m_h_pos, m_h_rot, m_tol, err_w, err_h, eval_w_by_time

        last_written_frames = []
        if kmode == "SPARSE_FIT" and len(frames) > 2:
            selected_frames = pbank.select_sparse_seed_frames(frames, knot_frames=knot_frames)
            for refine_round in range(12):
                _write_selected_frames(selected_frames, is_retry=(refine_round > 0))
                last_written_frames = list(selected_frames)
                max_pos_mm, max_rot_deg, max_half_pos_mm, max_half_rot_deg, max_pos_tol_mm, err_w, err_h, eval_w_by_time = _measure_all_errors()
                eff_slip_lim = max(max_pos_tol_mm, slip_tol_mm)
                if (
                    max_pos_mm <= eff_slip_lim
                    and max_rot_deg <= 0.5
                    and max_half_pos_mm <= eff_slip_lim
                    and max_half_rot_deg <= 0.5
                ):
                    break
                added = pbank.choose_midpoint_refinements(
                    frames, selected_frames, err_w, err_h,
                    max_pos_mm=eff_slip_lim, max_rot_deg=0.5,
                )
                if not added or len(selected_frames) >= len(frames):
                    break
                selected_frames = sorted(set(selected_frames) | set(added))
            # If SPARSE_FIT exhausted rounds or adjacent half-frame slip still exceeds tolerance, do a verified dense fallback.
            eff_slip_lim = max(max_pos_tol_mm, slip_tol_mm)
            sparse_failed = (
                max_pos_mm > eff_slip_lim
                or max_rot_deg > 0.5
                or max_half_pos_mm > eff_slip_lim
                or max_half_rot_deg > 0.5
            )
            if sparse_failed and len(last_written_frames) < len(frames):
                _write_selected_frames(list(frames), is_retry=True)
                last_written_frames = list(frames)
                max_pos_mm, max_rot_deg, max_half_pos_mm, max_half_rot_deg, max_pos_tol_mm, err_w, err_h, eval_w_by_time = _measure_all_errors()
                warnings.append("SPARSE_FIT_DENSE_FALLBACK")
        else:
            last_written_frames = list(frames)
            _write_selected_frames(last_written_frames, is_retry=False)
            max_pos_mm, max_rot_deg, max_half_pos_mm, max_half_rot_deg, max_pos_tol_mm, _err_w, _err_h, eval_w_by_time = _measure_all_errors()

        if omode == "OFFSET_LAYER":
            aol.restore_after_verify(action, w_res or first_w_res, mute_token)

        if kmode == "SPARSE_FIT":
            eff_pos_tol_mm = max(max_pos_tol_mm, slip_tol_mm)
            eff_rot_tol_deg = 0.5
            half_pos_tol_mm = eff_pos_tol_mm
            half_rot_tol_deg = 0.5
        else:
            eff_pos_tol_mm = max_pos_tol_mm
            eff_rot_tol_deg = 0.25
            half_pos_tol_mm = max(2.0, eff_pos_tol_mm * 5.0)
            half_rot_tol_deg = 2.0
        if max_pos_mm > eff_pos_tol_mm:
            warnings.append("VERIFY_POS_ERR")
        if max_rot_deg > eff_rot_tol_deg:
            warnings.append("VERIFY_ROT_ERR")
        if max_half_pos_mm > half_pos_tol_mm:
            warnings.append("HALF_FRAME_POS_DRIFT")
        if max_half_rot_deg > half_rot_tol_deg:
            warnings.append("HALF_FRAME_ROT_DRIFT")
        if "VERIFY_POS_ERR" in warnings or "VERIFY_ROT_ERR" in warnings:
            verdict = "FAILED"
            # Transactional rollback: failed verification never leaves corrupted curves behind.
            _rollback_all()
            created_action = None
            rolled_back = True
        elif "HALF_FRAME_POS_DRIFT" in warnings or "HALF_FRAME_ROT_DRIFT" in warnings:
            verdict = "PARTIAL"
            rolled_back = False
        else:
            verdict = "SOLVED"
            rolled_back = False
    except Exception:
        _rollback_all()
        for c, was in muted:
            c.mute = was
        scene.frame_set(orig_frame, subframe=orig_sub)
        vl.update()
        raise
    finally:
        for c, was in muted:
            c.mute = was
        scene.frame_set(orig_frame, subframe=orig_sub)
        vl.update()

    key_mode_used = "DENSE" if ("SPARSE_FIT_DENSE_FALLBACK" in warnings or kmode != "SPARSE_FIT") else "SPARSE_FIT"
    return {
        "verdict": verdict,
        "rolled_back": rolled_back,
        "target_object": target_obj.name,
        "bone_name": bone_name or "",
        "output_mode": omode,
        "key_mode": kmode,
        "key_mode_requested": kmode,
        "key_mode_used": key_mode_used,
        "layer_name": layer_name if omode == "OFFSET_LAYER" else "",
        "base_anchors_added": int(base_anchors_added),
        "frames_baked": len(frames),
        "keys_written": 0 if rolled_back else len(last_written_frames),
        "max_err_mm": round(max_pos_mm, 4),
        "max_rot_err_deg": round(max_rot_deg, 4),
        "half_frame_max_err_mm": round(max_half_pos_mm, 4),
        "half_frame_max_rot_deg": round(max_half_rot_deg, 4),
        "pos_tol_mm": round(eff_pos_tol_mm, 4),
        "warnings": warnings,
        "created_action": created_action,
        "_eval_w_by_time": eval_w_by_time,
    }


def apply_multi_pivot_chain(
    scene,
    target_obj,
    pivots,
    *,
    bone_name="",
    frame_start=None,
    frame_end=None,
    base_motion="HOLD",
    falloff_frames=0,
    output_mode="BASE",
    key_mode="DENSE",
    max_slip_mm=pmath.DEFAULT_SPARSE_SLIP_MM,
    layer_name="Multi-Pivot",
    key_location=True,
    key_rotation=True,
    view_layer=None,
    live_name=None,
):
    """Apply an ordered chain of clamped rigid pivots to ``target_obj``/``bone_name`` with zero helper objects.

    Each pivot entry may supply explicit ``at`` coordinates OR ``bank_name`` (resolved from the
    target's persistent Pivot Bank). Supports ``key_mode='DENSE' | 'SPARSE_FIT'``.
    """
    pcore._guard_pivot_target(target_obj, bone_name=bone_name)
    if not pivots:
        raise ValueError("MULTI_PIVOT_APPLY requires at least one pivot")
    if len(pivots) > pmath.MAX_MULTI_PIVOTS:
        raise RefusalError(f"Too many pivots ({len(pivots)} > {pmath.MAX_MULTI_PIVOTS})", code="LIMIT_EXCEEDED")

    resolved_pivots = pbank.resolve_bank_pivots_for_chain(target_obj, pivots, bone_name=bone_name)
    all_k_frames = []
    for p_idx, pv in enumerate(resolved_pivots):
        p_frames = [float(k["frame"]) for k in pv.get("keys", ())]
        if len(set(round(f, 4) for f in p_frames)) < 2:
            raise ValueError(f"Pivot #{p_idx + 1} requires at least 2 distinct keyframes")
        all_k_frames.extend(p_frames)
    rel = max(0, int(falloff_frames or 0))
    fs = int(math.floor(min(all_k_frames)) if frame_start is None else frame_start)
    fe_default = int(math.ceil(max(all_k_frames))) + rel
    fe = int(fe_default if frame_end is None else max(int(frame_end), fe_default))
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")
    if (fe - fs + 1) > pmath.MAX_PIVOT_FRAMES:
        raise RefusalError(
            f"FRAME_BUDGET_EXCEEDED: Multi-Pivot frame range ({fe - fs + 1}) exceeds {pmath.MAX_PIVOT_FRAMES} frames",
            code="LIMIT_EXCEEDED",
        )

    vl = view_layer or scene.view_layers[0]
    frames = list(range(fs, fe + 1))
    sample_frames = list(range(fs, fe + 2))
    omode = str(output_mode or "BASE").upper()
    target_layer = layer_name or "Multi-Pivot"
    pre_mute_token = None
    act_now = target_obj.animation_data.action if getattr(target_obj, "animation_data", None) else None
    slot_now = getattr(target_obj.animation_data, "action_slot", None) if getattr(target_obj, "animation_data", None) else None
    try:
        if omode == "OFFSET_LAYER" and act_now is not None:
            aol.preflight_offset_layer(act_now, slot_now, target_obj, target_layer, psess.OWNER_TAG, _all_transform_paths_for_target(bone_name=bone_name))
            pre_mute_token = aol.mute_owned_layer_for_sampling(act_now, target_layer, psess.OWNER_TAG)
        m0 = psess._sample_target_m0(scene, target_obj, bone_name, sample_frames, vl)
    except Exception:
        if pre_mute_token is not None and act_now is not None:
            aol.restore_layer_state(act_now, pre_mute_token)
        raise

    eval_times = list(frames) + [f + 0.5 for f in frames[:-1]]
    w_by_time, c_frames, meta = pmath.evaluate_pivot_chain(
        m0, resolved_pivots, eval_times, base_motion=base_motion, falloff_frames=rel,
    )
    goal_whole = {f: w_by_time[f] for f in frames}
    goal_half = {f: w_by_time[f + 0.5] for f in frames[:-1]}

    # Build non-sliding contact specs so SPARSE_FIT and verification measure ACTUAL baked contact slip.
    contact_specs = []
    for c_j, pv in zip(c_frames, resolved_pivots):
        ks = sorted(pv.get("keys") or (), key=lambda k: float(k["frame"]))
        if len(ks) < 2:
            continue
        if any(any(abs(float(v)) > 1e-6 for v in (k.get("slide") or (0.0, 0.0, 0.0))) for k in ks):
            continue
        contact_specs.append((float(ks[0]["frame"]), float(ks[-1]["frame"]), c_j[0]))

    is_pure_linear = (rel == 0) and all(str(p.get("ease") or "SMOOTH").upper() == "LINEAR" for p in resolved_pivots)
    res = _write_and_verify_goals(
        scene, target_obj, bone_name, frames, goal_whole, goal_half,
        output_mode=omode, layer_name=target_layer,
        key_location=key_location, key_rotation=key_rotation,
        view_layer=vl, live_name=live_name,
        interpolation=("LINEAR" if is_pure_linear else "BEZIER"),
        already_muted_token=pre_mute_token,
        key_mode=key_mode,
        knot_frames=all_k_frames,
        max_slip_mm=max_slip_mm,
        contact_specs=contact_specs,
    )
    eval_w = res.pop("_eval_w_by_time", None) or w_by_time
    slip_mm = pmath.measure_contact_slip_mm(eval_w, c_frames, resolved_pivots)
    warnings = list(res.get("warnings") or ())
    verdict = str(res.get("verdict") or "SOLVED")
    if rel == 0 and (meta["exit_step_mm"] > 1.0 or meta["exit_step_deg"] > 1.0):
        warnings.append("EXIT_STEP")
        if verdict == "SOLVED":
            verdict = "PARTIAL"
    res.update({
        "verdict": verdict,
        "warnings": warnings,
        "pivot_count": len(resolved_pivots),
        "base_motion": str(base_motion or "HOLD").upper(),
        "contact_slip_mm": slip_mm,
        "exit_step_mm": meta["exit_step_mm"],
        "exit_step_deg": meta["exit_step_deg"],
    })
    return res
