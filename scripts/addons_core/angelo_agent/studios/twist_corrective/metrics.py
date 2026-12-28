# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quantitative LBS deformation diagnostics & validation battery for Twist Chains and Corrective Bones."""

from __future__ import annotations

import math

import bpy
from mathutils import Matrix, Vector

from ... import game_rig_names, skeleton_profiles, twist_limits
from .drivers import _restore_pose_basis, _save_pose_basis, audit_native_drivers
from .hierarchy import (
    TAG_ROLE,
    compute_body_frame,
    detect_hinge_bend_direction,
    detect_stale_and_donor_warnings,
    discover_limbs,
    read_bone_meta,
    resolve_org_or_role_bone,
    safe_role_map,
)
from .ramp_math import (
    MIN_PRUNE_WEIGHT,
    compute_ring_twist_metrics,
    predicted_radius_retention,
    signed_tetra_volume,
    v_cross,
    v_dot,
    v_len,
    v_norm,
    v_scale,
    v_sub,
)


def _eval_mesh_positions_arm(depsgraph, mesh_obj, arm_obj):
    """Evaluate deformed mesh positions into ``arm_obj`` local space."""
    ev = mesh_obj.evaluated_get(depsgraph)
    tmp = ev.to_mesh()
    try:
        to_arm = arm_obj.matrix_world.inverted_safe() @ mesh_obj.matrix_world
        pts = [tuple(to_arm @ v.co) for v in tmp.vertices]
        tmp.calc_loop_triangles()
        tris = [(t.vertices[0], t.vertices[1], t.vertices[2]) for t in tmp.loop_triangles]
        return pts, tris
    finally:
        ev.to_mesh_clear()


def audit_mesh_influences(mesh_obj, arm_obj, max_influences=4):
    """Inspect deform weight counts, normalization error, and unpruned sub-1/255 weights."""
    deform = {b.name for b in arm_obj.data.bones if b.use_deform}
    dg = {g.index: g.name for g in mesh_obj.vertex_groups if g.name in deform}
    max_inf = 0
    over_cap = 0
    max_sum_err = 0.0
    sub_quant = 0
    unweighted = 0
    hist = {}
    for v in mesh_obj.data.vertices:
        ws = [float(g.weight) for g in v.groups if g.group in dg and g.weight > 1e-7]
        k = len(ws)
        hist[str(k)] = hist.get(str(k), 0) + 1
        if k == 0:
            unweighted += 1
            continue
        if k > max_inf:
            max_inf = k
        if k > max_influences:
            over_cap += 1
        s = sum(ws)
        err = abs(s - 1.0)
        if err > max_sum_err:
            max_sum_err = err
        if k > 1 and any(w < MIN_PRUNE_WEIGHT - 1e-6 for w in ws):
            sub_quant += 1
    return {
        "mesh": mesh_obj.name,
        "vertices": len(mesh_obj.data.vertices),
        "max_influences": int(max_inf),
        "over_cap_vertices": int(over_cap),
        "max_weight_sum_error": round(float(max_sum_err), 6),
        "unpruned_sub_255_vertices": int(sub_quant),
        "unweighted_vertices": int(unweighted),
        "histogram": hist,
        "ok": (over_cap == 0) and (max_sum_err < 1e-4) and (sub_quant == 0),
    }


def audit_game_rig_hierarchy(arm_obj, engine="UE5"):
    """Verify via ``game_rig_names.plan`` that twist/corrective bones preserve direct parent rules and have zero collisions."""
    eng_key = "UNREAL" if str(engine or "UE5").upper() == "UE5" else str(engine).upper()
    if eng_key not in skeleton_profiles.PROFILES:
        eng_key = "UNREAL"
    profile = skeleton_profiles.PROFILES[eng_key]
    roles = safe_role_map(arm_obj)
    bones = [b.name for b in arm_obj.data.bones]
    parents = {b.name: (b.parent.name if b.parent else None) for b in arm_obj.data.bones}
    deform = {b.name for b in arm_obj.data.bones if b.use_deform}
    if not deform:
        return {"engine": eng_key, "ok": False, "reason": "No deform bones"}
    template = skeleton_profiles.UE_SKELETON if profile.exact_names else None
    plan = game_rig_names.plan(bones, parents, deform, roles, profile, template)
    parent_by_name = {e["name"]: e["parent"] for e in plan["bones"]}
    tagged_tc = {b.name for b in arm_obj.data.bones if b.get(TAG_ROLE) in ("twist", "corrective")}
    all_collisions = [n for n in plan["notes"] if "renamed" in n and "uses that name" in n]
    tc_collisions = [
        n for n in all_collisions
        if any(f"renamed {bn} " in n for bn in tagged_tc)
    ]
    direct_checks = {}
    if eng_key == "UNREAL":
        for child, expected_parent in (
            ("hand_l", "lowerarm_l"), ("hand_r", "lowerarm_r"),
            ("lowerarm_l", "upperarm_l"), ("lowerarm_r", "upperarm_r"),
            ("calf_l", "thigh_l"), ("calf_r", "thigh_r"),
            ("foot_l", "calf_l"), ("foot_r", "calf_r"),
        ):
            if child in parent_by_name and expected_parent in parent_by_name:
                direct_checks[f"{child}<-{expected_parent}"] = (parent_by_name[child] == expected_parent)
    ok = (len(tc_collisions) == 0) and all(direct_checks.values())
    return {
        "engine": eng_key,
        "deform_bones": len(deform),
        "direct_parent_checks": direct_checks,
        "name_collisions": tc_collisions,
        "unrelated_skeleton_collisions": [n for n in all_collisions if n not in tc_collisions],
        "ok": bool(ok),
    }


def audit_action_twist_swing_risk(arm_obj, limbs_info, *, scene=None):
    """Scan active action frames (if any) for extreme twist (>170 deg) or swing (>150 deg) singularity risks."""
    ad = getattr(arm_obj, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    if act is None:
        return {"action": None, "max_twist_deg": 0.0, "max_swing_deg": 0.0, "warnings": []}
    f0, f1 = int(round(act.frame_range[0])), int(round(act.frame_range[1]))
    if f1 <= f0:
        return {"action": act.name, "max_twist_deg": 0.0, "max_swing_deg": 0.0, "warnings": []}

    scn = scene or bpy.context.scene
    old_f = int(scn.frame_current)
    old_sub = float(getattr(scn, "frame_subframe", 0.0))
    step = max(1, (f1 - f0) // 24)
    watched = {e["segment_bone"] for e in limbs_info} | {e["child_bone"] for e in limbs_info if e.get("child_bone")}
    max_tw = 0.0
    max_sw = 0.0
    try:
        for fr in range(f0, f1 + 1, step):
            scn.frame_set(fr)
            for bn in watched:
                pb = arm_obj.pose.bones.get(bn)
                if pb is None:
                    continue
                loc_m = arm_obj.convert_space(pose_bone=pb, matrix=pb.matrix, from_space="POSE", to_space="LOCAL")
                q = loc_m.to_quaternion().normalized()
                tw = abs(math.degrees(twist_limits.twist_angle((q.w, q.x, q.y, q.z))))
                # Swing angle: angle between rest Y and q*Y
                vy = max(-1.0, min(1.0, 1.0 - 2.0 * (q.x * q.x + q.z * q.z)))
                sw = math.degrees(math.acos(vy))
                if tw > max_tw:
                    max_tw = tw
                if sw > max_sw:
                    max_sw = sw
    finally:
        scn.frame_set(old_f, subframe=old_sub)

    warns = []
    if max_tw > 170.0:
        warns.append(f"Action {act.name!r} exceeds 170 deg axial twist ({max_tw:.1f} deg): risk of ±180 deg twist wrap pop.")
    if max_sw > 150.0:
        warns.append(f"Action {act.name!r} exceeds 150 deg joint swing ({max_sw:.1f} deg): near swing-twist singularity.")
    return {
        "action": act.name,
        "max_twist_deg": round(max_tw, 2),
        "max_swing_deg": round(max_sw, 2),
        "warnings": warns,
    }


def _toggle_preserve_volume(meshes, state=False):
    saved = []
    for mobj in meshes or ():
        for mod in mobj.modifiers:
            if mod.type == "ARMATURE":
                saved.append((mod, bool(mod.use_deform_preserve_volume)))
                mod.use_deform_preserve_volume = bool(state)
    return saved


def _restore_preserve_volume(saved):
    for mod, val in saved:
        try:
            mod.use_deform_preserve_volume = val
        except Exception:
            pass


def run_deform_validation(
    context,
    arm_obj,
    meshes,
    *,
    limbs=(),
    sides=(),
    design_twist_deg=80.0,
    max_influences=4,
    engine="UE5",
):
    """Run quantitative LBS deformation validation battery with Preserve Volume temporarily OFF.

    Saves and restores every PoseBone's ``matrix_basis`` and every Armature modifier's ``use_deform_preserve_volume``.
    """
    scene = getattr(context, "scene", None) or bpy.context.scene
    view_layer = getattr(context, "view_layer", None) or bpy.context.view_layer
    limbs_info = discover_limbs(arm_obj, limbs=limbs or ("ALL",), sides=sides or ("BOTH",))
    roles = safe_role_map(arm_obj)
    body_frame = compute_body_frame(arm_obj, roles)
    height = max(float(arm_obj.dimensions.z), 0.5)

    # Static audits first (no timeline/pose mutation yet)
    warnings, stale_bones, donor_euler, donor_sk = detect_stale_and_donor_warnings(arm_obj, meshes)
    inf_audits = [audit_mesh_influences(m, arm_obj, max_influences=max_influences) for m in (meshes or ())]
    drv_audit = audit_native_drivers(arm_obj)
    hier_audit = audit_game_rig_hierarchy(arm_obj, engine=engine)

    # Save unkeyed pose tweaks & Preserve Volume BEFORE any frame scrub or deformation probe!
    saved_pose = _save_pose_basis(arm_obj)
    saved_pv = _toggle_preserve_volume(meshes, False)
    twist_reports = []
    joint_reports = []
    rest_max_disp = 0.0
    risk_audit = {"action": None, "max_twist_deg": 0.0, "max_swing_deg": 0.0, "warnings": []}
    try:
        if not getattr(context, "is_read_only", False):
            risk_audit = audit_action_twist_swing_risk(arm_obj, limbs_info, scene=scene)
            warnings.extend(risk_audit["warnings"])
        # 1. Rest identity check
        for pb in arm_obj.pose.bones:
            pb.matrix_basis = Matrix.Identity(4)
        view_layer.update()
        deps = bpy.context.evaluated_depsgraph_get()
        rest_eval = {}
        for mobj in meshes or ():
            to_arm = arm_obj.matrix_world.inverted_safe() @ mobj.matrix_world
            authored = [tuple(to_arm @ v.co) for v in mobj.data.vertices]
            eval_pts, eval_tris = _eval_mesh_positions_arm(deps, mobj, arm_obj)
            rest_eval[mobj.name] = (eval_pts, eval_tris)
            if len(authored) == len(eval_pts):
                for a, b in zip(authored, eval_pts):
                    d = v_len(v_sub(a, b))
                    if d > rest_max_disp:
                        rest_max_disp = d

        # 2. Limb twist LBS battery (±design_twist_deg) across ALL bound meshes (P1 #16)
        tau_rad = math.radians(float(design_twist_deg))
        for mobj in meshes or ():
            if mobj.name not in rest_eval:
                continue
            rest_pts, _rest_tris = rest_eval[mobj.name]
            for entry in limbs_info:
                seg_name = entry["segment_bone"]
                chain = entry["existing"].get("bones") or [seg_name]
                mode_stored = entry["existing"].get("mode")
                if mode_stored:
                    mode = str(mode_stored).upper()
                else:
                    mode = str(entry["default_mode"]).upper()
                    # Infer DISTAL vs PROXIMAL for adopted/existing chains by probing child vs segment
                    if len(chain) >= 2 and entry.get("child_bone") and entry["child_bone"] in arm_obj.pose.bones:
                        from .drivers import probe_twist_chain
                        p_c = probe_twist_chain(view_layer, arm_obj, entry["child_bone"], chain, probe_deg=30.0, segment_bone_name=seg_name)
                        p_s = probe_twist_chain(view_layer, arm_obj, seg_name, chain, probe_deg=30.0, segment_bone_name=seg_name)
                        span_c = max(p_c["fractions"].values()) - min(p_c["fractions"].values()) if p_c["fractions"] else 0.0
                        span_s = max(p_s["fractions"].values()) - min(p_s["fractions"].values()) if p_s["fractions"] else 0.0
                        if span_c > 0.15 and span_s > 0.15:
                            mode = "BOTH"
                        elif span_c > span_s + 0.05:
                            mode = "DISTAL"
                        elif span_s > span_c + 0.05:
                            mode = "PROXIMAL"

                # Collect limb patch vertices (chain + segment share >= 0.5)
                chain_gids = {mobj.vertex_groups[bn].index for bn in set(chain) | {seg_name} if bn in mobj.vertex_groups}
                if not chain_gids:
                    continue
                seg_b = arm_obj.data.bones[seg_name]
                head = tuple(seg_b.head_local)
                tail = tuple(seg_b.tail_local)
                seg_vec = v_sub(tail, head)
                seg_len = max(v_len(seg_vec), 1e-5)
                d_hat = v_scale(seg_vec, 1.0 / seg_len)

                patch_ids = []
                patch_us = []
                for v in mobj.data.vertices:
                    share = sum(g.weight for g in v.groups if g.group in chain_gids)
                    if share >= 0.5:
                        u_val = v_dot(v_sub(rest_pts[v.index], head), d_hat) / seg_len
                        if 0.0 <= u_val <= 1.0:
                            patch_ids.append(v.index)
                            patch_us.append(u_val)
                if len(patch_ids) < 6:
                    continue

                # Pose twist according to mode: DISTAL -> child (+tau), PROXIMAL -> segment (+tau),
                # BOTH -> segment (+tau/2) + child (+tau/2) so total tau_in + tau_out == design_twist_deg!
                for pb in arm_obj.pose.bones:
                    pb.matrix_basis = Matrix.Identity(4)
                child_nm = entry.get("child_bone")
                seg_y_arm = seg_b.matrix_local.to_3x3().col[1].normalized()
                if mode == "BOTH" and child_nm and child_nm in arm_obj.pose.bones:
                    pose_bone_nm = f"{seg_name}+{child_nm}"
                    arm_obj.pose.bones[seg_name].matrix_basis = Matrix.Rotation(0.5 * tau_rad, 4, "Y")
                    cb_data = arm_obj.data.bones[child_nm]
                    ax_c = (cb_data.matrix_local.to_3x3().transposed() @ seg_y_arm).normalized()
                    arm_obj.pose.bones[child_nm].matrix_basis = Matrix.Rotation(0.5 * tau_rad, 4, ax_c)
                elif mode == "DISTAL" and child_nm and child_nm in arm_obj.pose.bones:
                    pose_bone_nm = child_nm
                    cb_data = arm_obj.data.bones[child_nm]
                    ax_c = (cb_data.matrix_local.to_3x3().transposed() @ seg_y_arm).normalized()
                    arm_obj.pose.bones[child_nm].matrix_basis = Matrix.Rotation(tau_rad, 4, ax_c)
                else:
                    pose_bone_nm = seg_name
                    if seg_name not in arm_obj.pose.bones:
                        continue
                    arm_obj.pose.bones[seg_name].matrix_basis = Matrix.Rotation(tau_rad, 4, "Y")
                view_layer.update()
                deps = bpy.context.evaluated_depsgraph_get()
                posed_pts, _ = _eval_mesh_positions_arm(deps, mobj, arm_obj)

                sub_rest = [rest_pts[i] for i in patch_ids]
                sub_posed = [posed_pts[i] for i in patch_ids]
                m_res = compute_ring_twist_metrics(sub_rest, sub_posed, head, tail, patch_us, tau_rad, num_bins=8)
                n_intervals = max(1, len(chain) - 1) if len(chain) >= 2 else 1
                pred_rad = predicted_radius_retention(design_twist_deg, n_intervals)
                twist_reports.append({
                    "mesh": mobj.name,
                    "limb": entry["limb"],
                    "side": entry["side"],
                    "segment": seg_name,
                    "mode": mode,
                    "chain_bones": chain,
                    "pose_bone": pose_bone_nm,
                    "twist_deg": float(design_twist_deg),
                    "predicted_min_radius": round(pred_rad, 4),
                    "has_bbones": bool(entry["existing"].get("has_bbones", False)),
                    **m_res,
                    "pass_uniformity": m_res["ring_uniformity"] <= 0.03,
                    "pass_linearity": (m_res["linearity_error"] <= 0.08) and m_res["monotonic"],
                    "pass_radius": m_res["min_radius_retention"] >= (pred_rad - 0.015),
                })

        # 3. Joint flexion volume & inner-crease check on best-weighted mesh per joint
        eval_meshes = [m for m in (meshes or ()) if m.name in rest_eval]
        if eval_meshes:
            def _pick_joint_mesh(p_name, c_name):
                best_m = eval_meshes[0]
                best_score = -1.0
                for mobj in eval_meshes:
                    gids = {mobj.vertex_groups[bn].index for bn in (p_name, c_name) if bn in mobj.vertex_groups}
                    if not gids:
                        continue
                    score = sum(g.weight for v in mobj.data.vertices for g in v.groups if g.group in gids)
                    if score > best_score:
                        best_score = score
                        best_m = mobj
                return best_m

            joint_tests = []
            for side in ("L", "R"):
                sp = "Left" if side == "L" else "Right"
                for label, p_role, c_role, deg, hint in (
                    ("ELBOW", sp + "UpperArm", sp + "LowerArm", 110.0, body_frame["forward"]),
                    ("KNEE", sp + "UpperLeg", sp + "LowerLeg", 110.0, v_scale(body_frame["forward"], -1.0)),
                    ("HIP", "Hips", sp + "UpperLeg", 100.0, body_frame["forward"]),
                ):
                    pb_n, cb_n = roles.get(p_role), roles.get(c_role)
                    if pb_n and cb_n and cb_n in arm_obj.pose.bones:
                        p_org = resolve_org_or_role_bone(arm_obj, pb_n)
                        c_org = resolve_org_or_role_bone(arm_obj, cb_n)
                        if c_org in arm_obj.pose.bones:
                            joint_tests.append((label, side, p_org, c_org, deg, hint))

            for label, side, p_org, c_org, bend_deg, hint in joint_tests:
                jmesh = _pick_joint_mesh(p_org, c_org)
                rest_pts, rest_tris = rest_eval[jmesh.name]
                n_arm, k_arm, _beta, _src = detect_hinge_bend_direction(arm_obj, p_org, c_org, hint, body_frame)
                cb = arm_obj.data.bones[c_org]
                j_center = tuple(cb.head_local)
                seg_l = max(float(cb.length), 0.05)
                band_r = 0.45 * seg_l
                band_tris = [
                    t for t in rest_tris
                    if v_len(v_sub(rest_pts[t[0]], j_center)) <= band_r
                    or v_len(v_sub(rest_pts[t[1]], j_center)) <= band_r
                    or v_len(v_sub(rest_pts[t[2]], j_center)) <= band_r
                ]
                if len(band_tris) < 4:
                    continue
                vol_rest = signed_tetra_volume(rest_pts, band_tris, j_center)
                if vol_rest < 1e-9:
                    continue

                for pb in arm_obj.pose.bones:
                    pb.matrix_basis = Matrix.Identity(4)
                rot_loc = cb.matrix_local.to_3x3().normalized().transposed() @ Vector(k_arm)
                if rot_loc.length > 1e-6:
                    rot_loc.normalize()
                    arm_obj.pose.bones[c_org].matrix_basis = Matrix.Rotation(math.radians(bend_deg), 4, rot_loc)
                    view_layer.update()
                    deps = bpy.context.evaluated_depsgraph_get()
                    posed_pts, _ = _eval_mesh_positions_arm(deps, jmesh, arm_obj)
                    vol_posed = signed_tetra_volume(posed_pts, band_tris, j_center)
                    vol_ratio = vol_posed / vol_rest
                    joint_reports.append({
                        "mesh": jmesh.name,
                        "joint": label,
                        "side": side,
                        "bone": c_org,
                        "bend_deg": bend_deg,
                        "volume_retention": round(float(vol_ratio), 4),
                        "pass_volume": vol_ratio >= 0.90,
                    })
    finally:
        _restore_preserve_volume(saved_pv)
        _restore_pose_basis(arm_obj, saved_pose, view_layer)

    rest_ok = rest_max_disp < (1e-5 * height)
    all_inf_ok = all(a["ok"] for a in inf_audits)
    all_twist_ok = all(r["pass_uniformity"] and r["pass_linearity"] and r["pass_radius"] for r in twist_reports) if twist_reports else True
    all_volume_ok = all(j["pass_volume"] for j in joint_reports) if joint_reports else True
    has_correctives = any(b.get(TAG_ROLE) == "corrective" for b in arm_obj.data.bones)
    overall_ok = (
        rest_ok and all_inf_ok and drv_audit["all_native"] and hier_audit["ok"]
        and all_twist_ok and (all_volume_ok if has_correctives else True)
    )

    return {
        "ok": bool(overall_ok),
        "twist_ok": bool(all_twist_ok),
        "volume_ok": bool(all_volume_ok),
        "lbs_preserve_volume_disabled_for_test": True,
        "rest_identity_max_disp_m": round(float(rest_max_disp), 7),
        "rest_identity_ok": bool(rest_ok),
        "twist_limbs": twist_reports,
        "joint_bends": joint_reports,
        "influences": inf_audits,
        "native_drivers": drv_audit,
        "game_rig_hierarchy": hier_audit,
        "action_risk": risk_audit,
        "stale_bones": stale_bones,
        "donor_euler_helpers": donor_euler,
        "donor_shape_keys": donor_sk,
        "warnings": warnings,
    }


__all__ = (
    "audit_action_twist_swing_risk",
    "audit_game_rig_hierarchy",
    "audit_mesh_influences",
    "run_deform_validation",
)
