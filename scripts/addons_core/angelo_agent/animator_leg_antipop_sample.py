# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-pass pose sampling, FK bend hints, and 2-bone FK leg writeback for Soft Leg Anti-Pop."""

from mathutils import Vector

from . import animator_leg_antipop_math as leg_math, ik_controls, ik_soft, rig_pose_write
from .animator_leg_antipop_io import _active_spans, _write_channel_spans
from .animator_leg_antipop_rig import _fk_chain_bones, _is_ancestor, _pose_and_inv, _validate_armature_scale
from .refusal_codes import RefusalError


def _bone_rest_and_pose_lengths(armature, leg, mw, pose_mats=None):
    """Compute per-frame pose-scaled upper & lower leg lengths (respecting Pose Mode rig scaling)."""
    db = armature.data.bones
    u_name, l_name, e_name = leg["upper"], leg["lower"], leg["end"]
    du, dl = db[u_name], db[l_name]
    if leg.get("end_is_lower_tail"):
        rest_l1_arm = (dl.head_local - du.head_local).length
        rest_l2_arm = (dl.tail_local - dl.head_local).length
    else:
        de = db[e_name]
        rest_l1_arm = (dl.head_local - du.head_local).length
        rest_l2_arm = (de.head_local - dl.head_local).length
    w_scale = max(mw.to_3x3().to_scale())
    if pose_mats is not None:
        su, sl = max(pose_mats[u_name].to_scale()), max(pose_mats[l_name].to_scale())
    else:
        su, sl = max(armature.pose.bones[u_name].matrix.to_scale()), max(armature.pose.bones[l_name].matrix.to_scale())
    return max(rest_l1_arm * w_scale * su, 1e-6), max(rest_l2_arm * w_scale * sl, 1e-6)


def _sample_ik_target_world(armature, leg, mw):
    """Exact requested world-space ankle position for an IK leg (handles foot-roll & head_tail)."""
    sub = leg.get("ik_subtarget") or leg.get("effector")
    if sub and sub in armature.pose.bones:
        pb_sub = armature.pose.bones[sub]
        ht = float(leg.get("ik_head_tail", 0.0))
        return (mw @ pb_sub.head) if abs(ht) <= 1e-6 else (mw @ pb_sub.head.lerp(pb_sub.tail, ht))
    return mw @ (armature.pose.bones[leg["lower"]].tail if leg.get("end_is_lower_tail") else armature.pose.bones[leg["end"]].head)


def _sample_leg_state(scene, armature, rig_info, frames, *, need_controls=False, need_fk=False, force_scene_eval=False):
    """Single-pass evaluation collecting joints, pose-scaled lengths, targets, and optional controls."""
    leg_specs = rig_info["legs"]
    pelvis_ctrl = rig_info["pelvis_ctrl"]
    db = armature.data.bones
    pb = armature.pose.bones

    plain_reader = None
    has_switchable = any(leg.get("angelo_limb") is not None or leg.get("ik_con_name") is not None for leg in leg_specs)
    if not force_scene_eval and rig_info["rig_mode"] == "FK" and not has_switchable and rig_pose_write.PlainPoses.plain(armature):
        plain_reader = rig_pose_write.PlainPoses(armature)

    fk_capable_sides = {
        leg["side"] for leg in leg_specs
        if leg["mode"] == "FK" or leg.get("angelo_limb") is not None or leg.get("ik_con_name") is not None
    }
    fk_chain_bones = set()
    if need_fk:
        for leg in leg_specs:
            if leg["side"] not in fk_capable_sides:
                continue
            for leaf in _fk_chain_bones(leg):
                cur = db[leaf].parent if leaf in db else None
                while cur is not None:
                    fk_chain_bones.add(cur.name)
                    if cur.name == pelvis_ctrl:
                        break
                    cur = cur.parent

    rest_bend_thigh_local = {}
    mw0_inv3 = armature.matrix_world.inverted_safe().to_3x3()
    fwd_arm = (mw0_inv3 @ rig_info["forward_world"]).normalized()
    for leg in leg_specs:
        u_h = db[leg["upper"]].head_local
        l_h = db[leg["lower"]].head_local
        e_h = db[leg["lower"]].tail_local if leg.get("end_is_lower_tail") else db[leg["end"]].head_local
        sp = e_h - u_h
        along = sp.normalized() if sp.length > 1e-9 else Vector((0.0, 0.0, -1.0))
        bend_arm = (l_h - u_h) - along * (l_h - u_h).dot(along)
        bend_sign = -1.0 if leg.get("kind") == "ARM" else 1.0
        bend_arm = bend_arm.normalized() if bend_arm.length > 1e-4 * max(sp.length, 1e-6) else (fwd_arm * bend_sign)
        rest_bend_thigh_local[leg["side"]] = (db[leg["upper"]].matrix_local.inverted_safe().to_3x3() @ bend_arm).normalized()

    hip_tracks = {leg["side"]: [] for leg in leg_specs}
    knee_tracks = {leg["side"]: [] for leg in leg_specs}
    ankle_tracks = {leg["side"]: [] for leg in leg_specs}
    target_ankle_tracks = {leg["side"]: [] for leg in leg_specs}
    live_soft_tracks = {leg["side"]: [] for leg in leg_specs}
    live_soft_strengths = {leg["side"]: [] for leg in leg_specs}
    live_soft_params = {leg["side"]: [] for leg in leg_specs}
    frame_modes = {leg["side"]: [] for leg in leg_specs}
    upper_lens = {leg["side"]: [] for leg in leg_specs}
    lower_lens = {leg["side"]: [] for leg in leg_specs}
    pelvis_rows, fk_ancestors_rows, mw_rows = [], [], []
    eff_rows = {leg["side"]: [] for leg in leg_specs}
    fk_rows = {leg["side"]: [] for leg in leg_specs}
    fk_base_locals = {}
    if need_fk:
        for leg in leg_specs:
            if leg["side"] in fk_capable_sides:
                for bn in _fk_chain_bones(leg):
                    if bn in pb and bn not in fk_base_locals:
                        fk_base_locals[bn] = []
    rest_ankle_z = {leg["side"]: None for leg in leg_specs}

    for idx, f in enumerate(frames):
        pose_mats = None
        if plain_reader is not None:
            pose_mats = plain_reader(f)
            mw = armature.matrix_world.copy()
        else:
            scene.frame_set(f)
            mw = armature.matrix_world.copy()

        if idx == 0 or plain_reader is None:
            _validate_armature_scale(mw, armature.name)
        mw_rows.append(mw)

        if idx == 0:
            for leg in leg_specs:
                e_rest = db[leg["lower"]].tail_local if leg.get("end_is_lower_tail") else db[leg["end"]].head_local
                rest_ankle_z[leg["side"]] = float((mw @ e_rest).z)

        if need_controls and pelvis_ctrl:
            if pose_mats is not None:
                mat_w = mw @ pose_mats[pelvis_ctrl]
                rest_p = rig_pose_write.rest_in_parent(db[pelvis_ctrl])
                parent_n = db[pelvis_ctrl].parent.name if db[pelvis_ctrl].parent else None
                parent_w = (mw @ pose_mats[parent_n] @ rest_p) if parent_n else (mw @ db[pelvis_ctrl].matrix_local)
                pelvis_rows.append((mat_w, parent_w.inverted()))
            else:
                pelvis_rows.append(_pose_and_inv(armature, pelvis_ctrl, mw))

        if need_fk and fk_chain_bones:
            if pose_mats is not None:
                fk_ancestors_rows.append({bn: pose_mats[bn].copy() for bn in fk_chain_bones})
            else:
                fk_ancestors_rows.append({bn: pb[bn].matrix.copy() for bn in fk_chain_bones})
        if need_fk and fk_base_locals:
            for bn in fk_base_locals:
                p_b = pb[bn]
                fk_base_locals[bn].append({
                    "loc": tuple(float(v) for v in p_b.location),
                    "rotation_quaternion": tuple(float(v) for v in p_b.rotation_quaternion),
                    "rotation_euler": tuple(float(v) for v in p_b.rotation_euler),
                    "rotation_axis_angle": tuple(float(v) for v in p_b.rotation_axis_angle),
                })

        for leg in leg_specs:
            side = leg["side"]
            # Classify actual IK/FK switch state on this frame (never use terminal IK constraint on Angelo rigs).
            if plain_reader is None and leg.get("angelo_limb") is not None:
                sw_cons = ik_controls.switches(armature, leg["angelo_limb"])
                sw_vals = [(0.0 if c.mute else float(c.influence)) for c in sw_cons]
                f_mode = leg_math.classify_ik_fk_frame(sw_vals)
            elif plain_reader is None and leg.get("ik_owner") and leg.get("ik_con_name"):
                con = pb[leg["ik_owner"]].constraints.get(leg["ik_con_name"])
                c_val = 0.0 if (con is None or con.mute) else float(con.influence)
                f_mode = leg_math.classify_ik_fk_frame([c_val])
            else:
                f_mode = "FK"
            frame_modes[side].append(f_mode)

            l1_f, l2_f = _bone_rest_and_pose_lengths(armature, leg, mw, pose_mats=pose_mats)
            upper_lens[side].append(l1_f)
            lower_lens[side].append(l2_f)

            if pose_mats is not None:
                m_u, m_l, m_e = pose_mats[leg["upper"]], pose_mats[leg["lower"]], pose_mats[leg["end"]]
                h_w, k_w = mw @ m_u.translation, mw @ m_l.translation
                a_w = mw @ (m_l @ Vector((0.0, db[leg["lower"]].length, 0.0))) if leg.get("end_is_lower_tail") else (mw @ m_e.translation)
            else:
                h_w, k_w = mw @ pb[leg["upper"]].head, mw @ pb[leg["lower"]].head
                a_w = mw @ (pb[leg["lower"]].tail if leg.get("end_is_lower_tail") else pb[leg["end"]].head)

            hip_tracks[side].append(tuple(h_w))
            knee_tracks[side].append(tuple(k_w))
            ankle_tracks[side].append(tuple(a_w))

            if f_mode == "IK" and (leg.get("ik_subtarget") or leg.get("effector")):
                raw_tgt = _sample_ik_target_world(armature, leg, mw)
                target_ankle_tracks[side].append(tuple(raw_tgt))
                s_tgt_name = leg.get("soft_target")
                if s_tgt_name and s_tgt_name in pb and leg.get("effector") in pb:
                    epb = pb[leg["effector"]]
                    w_i = max(0.0, min(1.0, float(epb.get(ik_soft.PROP_STRENGTH, 0.0))))
                    s_i = float(epb.get(ik_soft.PROP_RATIO, leg_math.DEFAULT_SOFT_RATIO))
                    m_i = float(epb.get(ik_soft.PROP_MAX, leg_math.DEFAULT_MAX_RATIO))
                    # Mirror the C driver's exact invalid-range guard (m <= s or m > 1 -> unsoftened w=0).
                    if s_i < 0.0 or m_i <= s_i or m_i > 1.0:
                        w_i = 0.0
                    live_soft_tracks[side].append(tuple(mw @ pb[s_tgt_name].head))
                    live_soft_strengths[side].append(w_i)
                    live_soft_params[side].append((w_i, s_i, m_i))
                else:
                    live_soft_tracks[side].append(tuple(raw_tgt))
                    live_soft_strengths[side].append(0.0)
                    live_soft_params[side].append((0.0, leg_math.DEFAULT_SOFT_RATIO, leg_math.DEFAULT_MAX_RATIO))
            else:
                target_ankle_tracks[side].append(tuple(a_w))
                live_soft_tracks[side].append(tuple(a_w))
                live_soft_strengths[side].append(0.0)
                live_soft_params[side].append((0.0, leg_math.DEFAULT_SOFT_RATIO, leg_math.DEFAULT_MAX_RATIO))

            if need_controls and leg.get("effector") and leg["effector"] in pb:
                eff_rows[side].append(_pose_and_inv(armature, leg["effector"], mw))
            if need_fk and side in fk_capable_sides:
                fk_u, fk_l, fk_e = _fk_chain_bones(leg)
                m_u_w = mw @ (pose_mats[fk_u] if pose_mats is not None else pb[fk_u].matrix)
                m_l_w = mw @ (pose_mats[fk_l] if pose_mats is not None else pb[fk_l].matrix)
                m_e_w = mw @ (pose_mats[fk_e] if pose_mats is not None else pb[fk_e].matrix)
                fk_rows[side].append({
                    "hip_w": h_w, "knee_w": k_w, "ankle_w": a_w,
                    "m_u_w": m_u_w, "m_l_w": m_l_w, "m_e_w": m_e_w,
                    "rest_bend_w": (m_u_w.to_3x3() @ rest_bend_thigh_local[side]).normalized(),
                })

    return {
        "hip_tracks": hip_tracks, "knee_tracks": knee_tracks, "ankle_tracks": ankle_tracks,
        "target_ankle_tracks": target_ankle_tracks,
        "live_soft_tracks": live_soft_tracks,
        "live_soft_strengths": live_soft_strengths,
        "live_soft_params": live_soft_params,
        "frame_modes": frame_modes,
        "upper_lens": upper_lens, "lower_lens": lower_lens,
        "pelvis_rows": pelvis_rows, "eff_rows": eff_rows, "fk_rows": fk_rows,
        "fk_base_locals": fk_base_locals,
        "fk_ancestors_rows": fk_ancestors_rows, "mw_rows": mw_rows, "rest_ankle_z": rest_ankle_z,
    }


def _build_leg_tracks(legs, sample, frames):
    return [
        {
            "name": leg["side"],
            "hips": sample["hip_tracks"][leg["side"]],
            "knees": sample["knee_tracks"][leg["side"]],
            "ankles": sample["ankle_tracks"][leg["side"]],
            "target_ankles": sample["target_ankle_tracks"][leg["side"]],
            "upper_len": sample["upper_lens"][leg["side"]][0],
            "lower_len": sample["lower_lens"][leg["side"]][0],
            "upper_lens": sample["upper_lens"][leg["side"]],
            "lower_lens": sample["lower_lens"][leg["side"]],
            "frame_numbers": frames,
        }
        for leg in legs
    ]


def _smooth_fk_bend_hints(fk_rows, upper_lens, lower_lens, *, jitter_damp=0.0, protected_mask=None):
    """Compute temporally continuous bend-plane hints for an FK limb across near-straight spans."""
    n = len(fk_rows)
    raw, conf = [None] * n, [0.0] * n
    axes = []
    for i, row in enumerate(fk_rows):
        h, k, a = row["hip_w"], row["knee_w"], row["ankle_w"]
        total = max(upper_lens[i] + lower_lens[i], 1e-6)
        span = a - h
        axis = span.normalized() if span.length > 1e-9 else Vector((0.0, 0.0, -1.0))
        axes.append(tuple(axis))
        perp = (k - h) - axis * (k - h).dot(axis)
        frac = perp.length / total
        if frac > 1e-5:
            raw[i] = perp.normalized()
            conf[i] = leg_math._smoothstep((frac - 0.005) / 0.025)

    prot = (
        [bool(protected_mask[i]) for i in range(n)]
        if (protected_mask is not None and len(protected_mask) >= n)
        else [False] * n
    )
    carried = [None] * n
    last_good = None
    for i in range(n):
        if prot[i]:
            last_good = None
            carried[i] = None
            continue
        if conf[i] >= 0.8 and raw[i] is not None:
            last_good = raw[i]
        carried[i] = last_good
    next_good = None
    for i in range(n - 1, -1, -1):
        if prot[i]:
            next_good = None
            carried[i] = None
            continue
        if conf[i] >= 0.8 and raw[i] is not None:
            next_good = raw[i]
        if carried[i] is None:
            carried[i] = next_good
        elif next_good is not None and conf[i] < 0.8:
            mid = carried[i] + next_good
            if mid.length > 1e-6:
                carried[i] = mid.normalized()

    hints = []
    for i, row in enumerate(fk_rows):
        fallback = carried[i] if carried[i] is not None else row["rest_bend_w"]
        if raw[i] is not None and conf[i] > 1e-4:
            vec = fallback.lerp(raw[i], conf[i])
            hints.append(vec.normalized() if vec.length > 1e-6 else fallback)
        else:
            hints.append(fallback)
    if float(jitter_damp or 0.0) > 1e-6 and n >= 5:
        smoothed = leg_math.smooth_bend_plane_vectors(
            axes, [tuple(v) for v in hints], jitter_damp=float(jitter_damp), protected_mask=protected_mask,
        )
        hints = [Vector(v).normalized() if Vector(v).length > 1e-6 else hints[i] for i, v in enumerate(smoothed)]
    return hints


def _recompute_fk_leg_matrices(mw, leg_sample, pelvis_delta_w, ankle_goal_w, l1, l2, hint_w):
    """Return updated armature-space matrices ``{upper, lower, end}`` for a 2-bone FK leg."""
    hip_orig_w, knee_orig_w, ankle_orig_w = leg_sample["hip_w"], leg_sample["knee_w"], leg_sample["ankle_w"]
    m_u_w, m_l_w, m_e_w = leg_sample["m_u_w"], leg_sample["m_l_w"], leg_sample["m_e_w"]

    hip_new_w = hip_orig_w + pelvis_delta_w
    knee_new_t, ankle_reached_t = leg_math.solve_two_bone_knee_pos(
        tuple(hip_new_w), tuple(ankle_goal_w), l1, l2, tuple(hint_w),
    )
    knee_new_w, ankle_reached_w = Vector(knee_new_t), Vector(ankle_reached_t)

    q_u = (knee_orig_w - hip_orig_w).normalized().rotation_difference((knee_new_w - hip_new_w).normalized())
    m_u_new_w = q_u.to_matrix().to_4x4() @ m_u_w.to_3x3().to_4x4()
    m_u_new_w.translation = hip_new_w

    q_l = (ankle_orig_w - knee_orig_w).normalized().rotation_difference((ankle_reached_w - knee_new_w).normalized())
    m_l_new_w = q_l.to_matrix().to_4x4() @ m_l_w.to_3x3().to_4x4()
    m_l_new_w.translation = knee_new_w

    m_e_new_w = m_e_w.copy()
    m_e_new_w.translation = ankle_reached_w

    mw_inv = mw.inverted_safe()
    return {"upper": mw_inv @ m_u_new_w, "lower": mw_inv @ m_l_new_w, "end": mw_inv @ m_e_new_w}


def _fk_spans_for_limb(fk_mask, modes_list):
    """Build per-limb FK index spans padded by at most 1 ONLY into adjacent FK frames (never IK or BLEND)."""
    n = len(fk_mask)
    spans = []
    i = 0
    while i < n:
        if not fk_mask[i]:
            i += 1
            continue
        s = i
        if s > 0 and (modes_list is None or modes_list[s - 1] == "FK"):
            s -= 1
        j = i
        while j < n and fk_mask[j]:
            j += 1
        e = j - 1
        if e + 1 < n and (modes_list is None or modes_list[e + 1] == "FK"):
            e += 1
        if spans and s <= spans[-1][1] + 1:
            # Merge only when no non-FK frame separates the two spans.
            gap_ok = modes_list is None or all(modes_list[k] == "FK" for k in range(spans[-1][1] + 1, s))
            if gap_ok:
                spans[-1] = (spans[-1][0], max(spans[-1][1], e))
            else:
                spans.append((s, e))
        else:
            spans.append((s, e))
        i = j
    return spans


def _collect_fk_leg_targets(
    armature, frames, sample, fk_legs, fk_writes, pelvis_ctrl, stance_by_side,
    *, fk_frame_masks=None, jitter_damp=0.0, protected_by_side=None,
):
    """Solve per-limb FK bone local transforms without mutating curves; returns ``(targets_by_bone, spans_by_bone)``.

    Never solves or writes evaluated IK/BLEND world matrices into FK channels: non-active and boundary
    guard frames always preserve exact sampled original local channel values from ``sample['fk_base_locals']``.
    """
    fk_deltas, soft_ankles_map, fk_mask = fk_writes
    hints_by_side = {
        leg["side"]: _smooth_fk_bend_hints(
            sample["fk_rows"][leg["side"]], sample["upper_lens"][leg["side"]], sample["lower_lens"][leg["side"]],
            jitter_damp=jitter_damp,
            protected_mask=(protected_by_side or {}).get(leg["side"]),
        )
        for leg in fk_legs
    }
    keyed_bones = []
    spans_by_bone = {}
    mask_by_bone = {}
    for leg in fk_legs:
        side = leg["side"]
        l_mask = fk_frame_masks[side] if (fk_frame_masks is not None and side in fk_frame_masks) else fk_mask
        l_spans = _fk_spans_for_limb(l_mask, sample.get("frame_modes", {}).get(side))
        fk_u, fk_l, fk_e = _fk_chain_bones(leg)
        bones = (fk_u, fk_l) if leg.get("end_is_lower_tail") else (fk_u, fk_l, fk_e)
        for bn in bones:
            if bn not in keyed_bones:
                keyed_bones.append(bn)
            spans_by_bone[bn] = l_spans
            mask_by_bone[bn] = l_mask
    saved_pose = {
        bn: (
            armature.pose.bones[bn].location.copy(),
            armature.pose.bones[bn].rotation_quaternion.copy(),
            armature.pose.bones[bn].rotation_euler.copy(),
            tuple(armature.pose.bones[bn].rotation_axis_angle),
        )
        for bn in keyed_bones
    }
    fk_collector = rig_pose_write.Keys(armature, scale=False)
    try:
        for idx, f in enumerate(frames):
            d_w = Vector(fk_deltas[idx])
            mw = sample["mw_rows"][idx]
            d_arm = mw.inverted_safe().to_3x3() @ d_w
            des = {}
            if sample["fk_ancestors_rows"]:
                for anc_name, anc_mat in sample["fk_ancestors_rows"][idx].items():
                    m_adj = anc_mat.copy()
                    if pelvis_ctrl and (anc_name == pelvis_ctrl or _is_ancestor(armature, pelvis_ctrl, anc_name)):
                        m_adj.translation = m_adj.translation + d_arm
                    des[anc_name] = m_adj
            frame_keyed = []
            for leg in fk_legs:
                side = leg["side"]
                l_mask = fk_frame_masks[side] if (fk_frame_masks is not None and side in fk_frame_masks) else fk_mask
                if not l_mask[idx]:
                    continue
                fk_u, fk_l, fk_e = _fk_chain_bones(leg)
                row = sample["fk_rows"][side][idx]
                l1_f, l2_f = sample["upper_lens"][side][idx], sample["lower_lens"][side][idx]
                if soft_ankles_map is not None and side in soft_ankles_map:
                    ankle_goal = Vector(soft_ankles_map[side][idx])
                else:
                    w_fk = float(stance_by_side[side][idx])
                    ankle_goal = row["ankle_w"] + d_w * (1.0 - w_fk)
                limb_d_w = d_w if leg.get("kind", "LEG") == "LEG" or (pelvis_ctrl and _is_ancestor(armature, pelvis_ctrl, fk_u)) else Vector((0.0, 0.0, 0.0))
                mats = _recompute_fk_leg_matrices(mw, row, limb_d_w, ankle_goal, l1_f, l2_f, hints_by_side[side][idx])
                des[fk_u], des[fk_l] = mats["upper"], mats["lower"]
                frame_keyed.extend([fk_u, fk_l])
                if not leg.get("end_is_lower_tail"):
                    des[fk_e] = mats["end"]
                    frame_keyed.append(fk_e)
                if sample["fk_ancestors_rows"]:
                    mw_inv = mw.inverted_safe()
                    orig_u_inv = (mw_inv @ row["m_u_w"]).inverted_safe()
                    orig_l_inv = (mw_inv @ row["m_l_w"]).inverted_safe()
                    for anc_name, anc_mat in sample["fk_ancestors_rows"][idx].items():
                        if anc_name in (fk_u, fk_l, fk_e):
                            continue
                        if _is_ancestor(armature, fk_l, anc_name):
                            des[anc_name] = mats["lower"] @ (orig_l_inv @ anc_mat)
                        elif _is_ancestor(armature, fk_u, anc_name):
                            des[anc_name] = mats["upper"] @ (orig_u_inv @ anc_mat)
            if frame_keyed:
                rig_pose_write.write(armature, des, f, keyed=frame_keyed, keys=fk_collector)
    finally:
        for bn, (loc0, q0, e0, aa0) in saved_pose.items():
            pb_b = armature.pose.bones[bn]
            pb_b.location, pb_b.rotation_quaternion, pb_b.rotation_euler, pb_b.rotation_axis_angle = loc0, q0, e0, aa0

    by_bone = {}
    for bn in keyed_bones:
        pb = armature.pose.bones[bn]
        rpath = rig_pose_write.ROTATION_PATH.get(pb.rotation_mode, "rotation_euler")
        n_r = 4 if pb.rotation_mode in ("QUATERNION", "AXIS_ANGLE") else 3
        loc_dp = pb.path_from_id("location")
        rot_dp = pb.path_from_id(rpath)
        base_rows = sample["fk_base_locals"].get(bn) or []
        b_mask = mask_by_bone[bn]
        entry = {"rot_path": rpath}
        if not pb.bone.use_connect:
            loc_cols = [
                {int(round(fr)): val for fr, val in fk_collector.points.get((loc_dp, ax, bn), ())}
                for ax in range(3)
            ]
            locs_out = []
            for idx, f in enumerate(frames):
                if b_mask[idx] and all(f in c for c in loc_cols):
                    locs_out.append(tuple(loc_cols[ax][f] for ax in range(3)))
                elif idx < len(base_rows):
                    locs_out.append(base_rows[idx]["loc"])
                else:
                    locs_out.append(tuple(float(v) for v in saved_pose[bn][0]))
            entry["location"] = locs_out
        rot_cols = [
            {int(round(fr)): val for fr, val in fk_collector.points.get((rot_dp, ax, bn), ())}
            for ax in range(n_r)
        ]
        rots_out = []
        for idx, f in enumerate(frames):
            if b_mask[idx] and all(f in c for c in rot_cols):
                rots_out.append(tuple(rot_cols[ax][f] for ax in range(n_r)))
            elif idx < len(base_rows):
                rots_out.append(base_rows[idx][rpath])
            else:
                fb = saved_pose[bn][1] if rpath == "rotation_quaternion" else (
                    saved_pose[bn][3] if rpath == "rotation_axis_angle" else saved_pose[bn][2]
                )
                rots_out.append(tuple(float(v) for v in fb))
        entry[rpath] = rots_out
        by_bone[bn] = entry
    return by_bone, spans_by_bone


def _write_fk_leg_spans(
    armature, bag, frames, sample, fk_legs, fk_writes, pelvis_ctrl, stance_by_side,
    *, preserve_const=False, journal=None, fk_frame_masks=None, jitter_damp=0.0, protected_by_side=None,
):
    """Batch-solve and flush per-limb FK rotation/location spans preserving exact original guard channels."""
    targets_by_bone, spans_by_bone = _collect_fk_leg_targets(
        armature, frames, sample, fk_legs, fk_writes, pelvis_ctrl, stance_by_side,
        fk_frame_masks=fk_frame_masks, jitter_damp=jitter_damp, protected_by_side=protected_by_side,
    )
    all_ranges = []
    for bn, tmap in targets_by_bone.items():
        b_spans = spans_by_bone.get(bn) or []
        if not b_spans:
            continue
        pb = armature.pose.bones[bn]
        base_rows = sample["fk_base_locals"].get(bn) or []
        for s, e in b_spans:
            rng = [frames[s], frames[e]]
            if rng not in all_ranges:
                all_ranges.append(rng)
        if not pb.bone.use_connect and "location" in tmap:
            dp_loc = pb.path_from_id("location")
            locs = tmap["location"]
            for ax in range(3):
                series = [(frames[s:e + 1], [float(locs[i][ax]) for i in range(s, e + 1)]) for s, e in b_spans]
                static_fk = float(base_rows[0]["loc"][ax]) if base_rows else float(pb.location[ax])
                _write_channel_spans(
                    bag, bn, dp_loc, ax, series, static_fk,
                    preserve_exterior_constant=preserve_const, journal=journal,
                )
        rkey = tmap.get("rot_path")
        if rkey and rkey in tmap:
            dp_rot = pb.path_from_id(rkey)
            rots = tmap[rkey]
            n_r = len(rots[0])
            for ax in range(n_r):
                series = [(frames[s:e + 1], [float(rots[i][ax]) for i in range(s, e + 1)]) for s, e in b_spans]
                static_fk = float(base_rows[0][rkey][ax]) if base_rows else float(getattr(pb, rkey)[ax])
                _write_channel_spans(
                    bag, bn, dp_rot, ax, series, static_fk,
                    preserve_exterior_constant=preserve_const, journal=journal,
                )
    return all_ranges
