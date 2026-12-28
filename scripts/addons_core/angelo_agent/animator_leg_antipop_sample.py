# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-pass pose sampling, FK bend hints, and 2-bone FK leg writeback for Soft Leg Anti-Pop."""

from mathutils import Vector

from . import animator_leg_antipop_math as leg_math, ik_controls, rig_pose_write
from .animator_leg_antipop_io import _active_spans, _write_channel_spans
from .animator_leg_antipop_rig import _is_ancestor, _pose_and_inv, _validate_armature_scale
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
    if not force_scene_eval and rig_info["rig_mode"] == "FK" and rig_pose_write.PlainPoses.plain(armature):
        plain_reader = rig_pose_write.PlainPoses(armature)

    fk_chain_bones = set()
    if need_fk:
        for leg in leg_specs:
            if leg["mode"] != "FK":
                continue
            for leaf in (leg["upper"], leg["lower"], leg["end"]):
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
        bend_arm = bend_arm.normalized() if bend_arm.length > 1e-4 * max(sp.length, 1e-6) else fwd_arm
        rest_bend_thigh_local[leg["side"]] = (db[leg["upper"]].matrix_local.inverted_safe().to_3x3() @ bend_arm).normalized()

    hip_tracks = {leg["side"]: [] for leg in leg_specs}
    knee_tracks = {leg["side"]: [] for leg in leg_specs}
    ankle_tracks = {leg["side"]: [] for leg in leg_specs}
    target_ankle_tracks = {leg["side"]: [] for leg in leg_specs}
    upper_lens = {leg["side"]: [] for leg in leg_specs}
    lower_lens = {leg["side"]: [] for leg in leg_specs}
    pelvis_rows, fk_ancestors_rows, mw_rows = [], [], []
    eff_rows = {leg["side"]: [] for leg in leg_specs}
    fk_rows = {leg["side"]: [] for leg in leg_specs}
    fk_base_locals = {}
    if need_fk:
        for leg in leg_specs:
            if leg["mode"] == "FK":
                for bn in (leg["upper"], leg["lower"], leg["end"]):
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
            if plain_reader is None and leg["mode"] == "ANGELO_IK" and leg.get("angelo_limb"):
                sw_cons = ik_controls.switches(armature, leg["angelo_limb"])
                infl = max((float(c.influence) for c in sw_cons if not c.mute), default=0.0)
                if infl <= 0.5:
                    raise RefusalError(
                        f"{side} leg IK/FK switch turns off at frame {f}; split the range at the IK/FK switch frame",
                        code="UNSUPPORTED",
                    )
            elif plain_reader is None and leg["mode"] == "EXTERNAL_IK" and leg.get("ik_owner") and leg.get("ik_con_name"):
                con = pb[leg["ik_owner"]].constraints.get(leg["ik_con_name"])
                if con is None or con.mute or con.influence <= 0.5:
                    raise RefusalError(
                        f"{side} leg IK constraint {leg['ik_con_name']!r} turns off at frame {f}; "
                        "split the range at the IK/FK switch frame",
                        code="UNSUPPORTED",
                    )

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

            if leg["mode"] in ("ANGELO_IK", "EXTERNAL_IK"):
                target_ankle_tracks[side].append(tuple(_sample_ik_target_world(armature, leg, mw)))
                if need_controls and leg.get("effector"):
                    eff_rows[side].append(_pose_and_inv(armature, leg["effector"], mw))
            else:
                target_ankle_tracks[side].append(tuple(a_w))
                if need_fk:
                    m_u_w = mw @ (pose_mats[leg["upper"]] if pose_mats is not None else pb[leg["upper"]].matrix)
                    m_l_w = mw @ (pose_mats[leg["lower"]] if pose_mats is not None else pb[leg["lower"]].matrix)
                    m_e_w = mw @ (pose_mats[leg["end"]] if pose_mats is not None else pb[leg["end"]].matrix)
                    fk_rows[side].append({
                        "hip_w": h_w, "knee_w": k_w, "ankle_w": a_w,
                        "m_u_w": m_u_w, "m_l_w": m_l_w, "m_e_w": m_e_w,
                        "rest_bend_w": (m_u_w.to_3x3() @ rest_bend_thigh_local[side]).normalized(),
                    })

    return {
        "hip_tracks": hip_tracks, "knee_tracks": knee_tracks, "ankle_tracks": ankle_tracks,
        "target_ankle_tracks": target_ankle_tracks, "upper_lens": upper_lens, "lower_lens": lower_lens,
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


def _smooth_fk_bend_hints(fk_rows, upper_lens, lower_lens):
    """Compute temporally continuous bend-plane hints for an FK leg across near-straight spans."""
    n = len(fk_rows)
    raw, conf = [None] * n, [0.0] * n
    for i, row in enumerate(fk_rows):
        h, k, a = row["hip_w"], row["knee_w"], row["ankle_w"]
        total = max(upper_lens[i] + lower_lens[i], 1e-6)
        span = a - h
        axis = span.normalized() if span.length > 1e-9 else Vector((0.0, 0.0, -1.0))
        perp = (k - h) - axis * (k - h).dot(axis)
        frac = perp.length / total
        if frac > 1e-5:
            raw[i] = perp.normalized()
            conf[i] = leg_math._smoothstep((frac - 0.005) / 0.025)

    carried = [None] * n
    last_good = None
    for i in range(n):
        if conf[i] >= 0.8 and raw[i] is not None:
            last_good = raw[i]
        carried[i] = last_good
    next_good = None
    for i in range(n - 1, -1, -1):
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


def _collect_fk_leg_targets(armature, frames, sample, fk_legs, fk_writes, pelvis_ctrl, stance_by_side):
    """Solve dense per-frame FK bone local transforms without mutating curves; returns ``(targets_by_bone, spans)``."""
    fk_deltas, soft_ankles_map, fk_mask = fk_writes
    spans = _active_spans(fk_mask, pad=1)
    hints_by_side = {
        leg["side"]: _smooth_fk_bend_hints(
            sample["fk_rows"][leg["side"]], sample["upper_lens"][leg["side"]], sample["lower_lens"][leg["side"]],
        )
        for leg in fk_legs
    }
    keyed_bones = []
    for leg in fk_legs:
        for bn in (leg["upper"], leg["lower"], leg["end"]):
            if bn not in keyed_bones:
                keyed_bones.append(bn)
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
            for leg in fk_legs:
                side = leg["side"]
                row = sample["fk_rows"][side][idx]
                l1_f, l2_f = sample["upper_lens"][side][idx], sample["lower_lens"][side][idx]
                if soft_ankles_map is not None:
                    ankle_goal = Vector(soft_ankles_map[side][idx])
                else:
                    w_fk = float(stance_by_side[side][idx])
                    ankle_goal = row["ankle_w"] + d_w * (1.0 - w_fk)
                mats = _recompute_fk_leg_matrices(mw, row, d_w, ankle_goal, l1_f, l2_f, hints_by_side[side][idx])
                des[leg["upper"]], des[leg["lower"]] = mats["upper"], mats["lower"]
                if not leg.get("end_is_lower_tail"):
                    des[leg["end"]] = mats["end"]
                if sample["fk_ancestors_rows"]:
                    mw_inv = mw.inverted_safe()
                    orig_u_inv = (mw_inv @ row["m_u_w"]).inverted_safe()
                    orig_l_inv = (mw_inv @ row["m_l_w"]).inverted_safe()
                    for anc_name, anc_mat in sample["fk_ancestors_rows"][idx].items():
                        if anc_name in (leg["upper"], leg["lower"], leg["end"]):
                            continue
                        if _is_ancestor(armature, leg["lower"], anc_name):
                            des[anc_name] = mats["lower"] @ (orig_l_inv @ anc_mat)
                        elif _is_ancestor(armature, leg["upper"], anc_name):
                            des[anc_name] = mats["upper"] @ (orig_u_inv @ anc_mat)
            rig_pose_write.write(armature, des, f, keyed=keyed_bones, keys=fk_collector)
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
        entry = {"rot_path": rpath}
        if not pb.bone.use_connect:
            loc_cols = [
                {int(round(fr)): val for fr, val in fk_collector.points.get((loc_dp, ax, bn), ())}
                for ax in range(3)
            ]
            if all(len(c) == len(frames) for c in loc_cols):
                entry["location"] = [tuple(loc_cols[ax][f] for ax in range(3)) for f in frames]
        rot_cols = [
            {int(round(fr)): val for fr, val in fk_collector.points.get((rot_dp, ax, bn), ())}
            for ax in range(n_r)
        ]
        if all(len(c) == len(frames) for c in rot_cols):
            entry[rpath] = [tuple(rot_cols[ax][f] for ax in range(n_r)) for f in frames]
        by_bone[bn] = entry
    return by_bone, spans


def _write_fk_leg_spans(
    armature, bag, frames, sample, fk_legs, fk_writes, pelvis_ctrl, stance_by_side,
    *, preserve_const=False, journal=None,
):
    """Batch-solve and flush FK leg bone rotation/location spans with twist-bone and exterior preservation."""
    fk_deltas, soft_ankles_map, fk_mask = fk_writes
    spans = _active_spans(fk_mask, pad=1)
    hints_by_side = {
        leg["side"]: _smooth_fk_bend_hints(
            sample["fk_rows"][leg["side"]], sample["upper_lens"][leg["side"]], sample["lower_lens"][leg["side"]],
        )
        for leg in fk_legs
    }
    fk_collector = rig_pose_write.Keys(armature, scale=False)
    keyed_bones = []
    for leg in fk_legs:
        for bn in (leg["upper"], leg["lower"], leg["end"]):
            if bn not in keyed_bones:
                keyed_bones.append(bn)
    saved_pose = {
        bn: (
            armature.pose.bones[bn].location.copy(),
            armature.pose.bones[bn].rotation_quaternion.copy(),
            armature.pose.bones[bn].rotation_euler.copy(),
            tuple(armature.pose.bones[bn].rotation_axis_angle),
        )
        for bn in keyed_bones
    }
    try:
        for s, e in spans:
            for idx in range(s, e + 1):
                f = frames[idx]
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
                for leg in fk_legs:
                    side = leg["side"]
                    row = sample["fk_rows"][side][idx]
                    l1_f, l2_f = sample["upper_lens"][side][idx], sample["lower_lens"][side][idx]
                    if soft_ankles_map is not None:
                        ankle_goal = Vector(soft_ankles_map[side][idx])
                    else:
                        w_fk = float(stance_by_side[side][idx])
                        ankle_goal = row["ankle_w"] + d_w * (1.0 - w_fk)
                    mats = _recompute_fk_leg_matrices(mw, row, d_w, ankle_goal, l1_f, l2_f, hints_by_side[side][idx])
                    des[leg["upper"]], des[leg["lower"]] = mats["upper"], mats["lower"]
                    if not leg.get("end_is_lower_tail"):
                        des[leg["end"]] = mats["end"]
                    if sample["fk_ancestors_rows"]:
                        mw_inv = mw.inverted_safe()
                        orig_u_inv = (mw_inv @ row["m_u_w"]).inverted_safe()
                        orig_l_inv = (mw_inv @ row["m_l_w"]).inverted_safe()
                        for anc_name, anc_mat in sample["fk_ancestors_rows"][idx].items():
                            if anc_name in (leg["upper"], leg["lower"], leg["end"]):
                                continue
                            if _is_ancestor(armature, leg["lower"], anc_name):
                                des[anc_name] = mats["lower"] @ (orig_l_inv @ anc_mat)
                            elif _is_ancestor(armature, leg["upper"], anc_name):
                                des[anc_name] = mats["upper"] @ (orig_u_inv @ anc_mat)
                rig_pose_write.write(armature, des, f, keyed=keyed_bones, keys=fk_collector)
    finally:
        for bn, (loc0, q0, e0, aa0) in saved_pose.items():
            pb_b = armature.pose.bones[bn]
            pb_b.location, pb_b.rotation_quaternion, pb_b.rotation_euler, pb_b.rotation_axis_angle = loc0, q0, e0, aa0

    for (data_path, axis, group), pts_all in fk_collector.points.items():
        if data_path.endswith(".location") and armature.data.bones[group].use_connect:
            continue
        pts_by_f = {int(round(fr)): val for fr, val in pts_all}
        series = [
            (frames[s:e + 1], [pts_by_f[frames[i]] for i in range(s, e + 1)])
            for s, e in spans if all(frames[i] in pts_by_f for i in range(s, e + 1))
        ]
        if series:
            loc0, q0, e0, aa0 = saved_pose[group]
            if data_path.endswith(".location"):
                static_fk = float(loc0[axis])
            elif data_path.endswith(".rotation_quaternion"):
                static_fk = float(q0[axis])
            elif data_path.endswith(".rotation_axis_angle"):
                static_fk = float(aa0[axis])
            else:
                static_fk = float(e0[axis])
            _write_channel_spans(
                bag, group, data_path, axis, series, static_fk,
                preserve_exterior_constant=preserve_const, journal=journal,
            )
    return [[frames[s], frames[e]] for s, e in spans]
