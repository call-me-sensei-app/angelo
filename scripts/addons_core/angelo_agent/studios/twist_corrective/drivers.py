# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3.1 C-evaluated twist & corrective drivers, pose probes, and visual Action baking."""

from __future__ import annotations

import math

import bpy
from mathutils import Matrix, Quaternion, Vector

from ... import driver_rules, rig_pose_write, twist_limits
from ...rig_edit import scene_time, set_time, use_action
from .hierarchy import TAG_ROLE, bone_has_keyframes, driver_bone_name
from .ramp_math import (
    build_cone_trigger_expr,
    build_planar_trigger_expr,
    build_twist_driver_expr,
    v_dot,
    v_norm,
)


def _clear_fmodifiers(fcurve):
    for mod in list(fcurve.modifiers):
        fcurve.modifiers.remove(mod)


def _add_transform_var(drv, name, arm_obj, bone_name, transform_type, rotation_mode="SWING_TWIST_Y"):
    var = drv.variables.new()
    var.name = name
    var.type = "TRANSFORMS"
    tgt = var.targets[0]
    tgt.id = arm_obj
    tgt.bone_target = bone_name
    tgt.transform_type = transform_type
    tgt.rotation_mode = rotation_mode
    tgt.transform_space = "LOCAL_SPACE"
    return var


def _verify_native_driver(arm_obj, fcurve):
    """Fail closed unless Blender evaluates ``fcurve`` in C with zero Python."""
    drv = fcurve.driver
    if bool(getattr(drv, "use_self", False)):
        raise RuntimeError(f"Driver on {fcurve.data_path} unexpectedly enabled use_self")
    if not bool(getattr(drv, "is_simple_expression", False)):
        raise RuntimeError(
            f"Blender rejected simple expression on {fcurve.data_path}: {drv.expression!r}"
        )
    prob = driver_rules.problem(fcurve, arm_obj)
    if prob is not None:
        raise RuntimeError(f"driver_rules refused {fcurve.data_path}: {prob}")


def _child_alignment(arm_obj, seg_name, read_child_name):
    """Return ``(aligned_bool, seg_axis_in_child_rest_tuple)`` for twist projection."""
    sb = arm_obj.data.bones[seg_name]
    cb = arm_obj.data.bones[read_child_name]
    s_y = sb.matrix_local.to_3x3().col[1].normalized()
    c_rot = cb.matrix_local.to_3x3().normalized()
    c_y = c_rot.col[1].normalized()
    cos_a = max(-1.0, min(1.0, float(s_y.dot(c_y))))
    angle_deg = math.degrees(math.acos(cos_a))
    # Express segment Y axis in child's rest local frame: C^T * s_y
    a_local = c_rot.transposed() @ s_y
    a_tuple = v_norm((float(a_local.x), float(a_local.y), float(a_local.z)), (0.0, 1.0, 0.0))
    return angle_deg < 2.0, a_tuple


def install_twist_drivers(arm_obj, build_info, *, overwrite_keyed=False):
    """Install native C simple-expression Y-twist drivers on each twist child bone.

    Skips bones that already carry keyed animation unless ``overwrite_keyed=True``.
    Returns ``{installed: [...], skipped_keyed: [...], expressions: {bone: expr}}``.
    """
    seg_name = build_info["segment"]
    child_name = build_info.get("child")
    reader_bone = build_info.get("reader_bone")
    read_child = reader_bone or child_name
    mode = str(build_info.get("mode", "DISTAL")).upper()

    child_aligned = True
    child_axis_in_c = (0.0, 1.0, 0.0)
    if mode in ("DISTAL", "BOTH") and read_child and read_child in arm_obj.data.bones:
        child_aligned, child_axis_in_c = _child_alignment(arm_obj, seg_name, read_child)

    installed = []
    skipped_keyed = []
    expressions = {}

    for tname, t_val in build_info.get("twist_children") or ():
        if not overwrite_keyed and bone_has_keyframes(arm_obj, tname):
            skipped_keyed.append(tname)
            continue
        pb = arm_obj.pose.bones[tname]
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = (0.0, 0.0, 0.0)
        try:
            pb.driver_remove("rotation_euler", 1)
        except Exception:
            pass
        expr, var_names = build_twist_driver_expr(
            t_val, mode, child_aligned=child_aligned, child_axis_in_c=child_axis_in_c,
        )
        fc = pb.driver_add("rotation_euler", 1)
        _clear_fmodifiers(fc)
        drv = fc.driver
        drv.type = "SCRIPTED"
        drv.use_self = False
        if "ti" in var_names:
            _add_transform_var(drv, "ti", arm_obj, seg_name, "ROT_Y", "SWING_TWIST_Y")
        if "to" in var_names and read_child:
            _add_transform_var(drv, "to", arm_obj, read_child, "ROT_Y", "SWING_TWIST_Y")
        elif any(v in var_names for v in ("w", "x", "y", "z")) and read_child:
            for vn, tt in (("w", "ROT_W"), ("x", "ROT_X"), ("y", "ROT_Y"), ("z", "ROT_Z")):
                if vn in var_names:
                    _add_transform_var(drv, vn, arm_obj, read_child, tt, "QUATERNION")
        drv.expression = expr
        _verify_native_driver(arm_obj, fc)
        installed.append(tname)
        expressions[tname] = expr

    return {
        "installed": installed,
        "skipped_keyed": skipped_keyed,
        "expressions": expressions,
        "child_aligned": child_aligned,
    }


def _save_pose_basis(arm_obj):
    """Save exact raw PoseBone transform properties (preserves Euler >180 deg, quat sign, axis-angle, scale)."""
    return {
        pb.name: (
            pb.location.copy(),
            pb.rotation_mode,
            pb.rotation_euler.copy(),
            pb.rotation_quaternion.copy(),
            tuple(pb.rotation_axis_angle),
            pb.scale.copy(),
        )
        for pb in arm_obj.pose.bones
    }


def _restore_pose_basis(arm_obj, saved, view_layer=None):
    for name, st in saved.items():
        pb = arm_obj.pose.bones.get(name)
        if pb is not None:
            loc, rmode, reul, rquat, raa, scl = st
            pb.location = loc
            pb.rotation_mode = rmode
            pb.rotation_euler = reul
            pb.rotation_quaternion = rquat
            pb.rotation_axis_angle = raa
            pb.scale = scl
    if view_layer is not None:
        view_layer.update()


def _bone_local_twist_rad(arm_obj, bone_name):
    pb = arm_obj.pose.bones.get(bone_name)
    if pb is None:
        return 0.0
    local_m = arm_obj.convert_space(pose_bone=pb, matrix=pb.matrix, from_space="POSE", to_space="LOCAL")
    q = local_m.to_quaternion().normalized()
    return float(twist_limits.twist_angle((q.w, q.x, q.y, q.z)))


def probe_twist_chain(view_layer, arm_obj, source_bone_name, node_names, *, probe_deg=60.0, segment_bone_name=None):
    """Pose ``source_bone_name`` by ``+probe_deg`` around the segment's twist axis and measure each node's twist fraction.

    Saves and restores every PoseBone's ``matrix_basis``.
    Returns ``{ok, source, probe_deg, measured_deg: {bone: deg}, fractions: {bone: frac}}``.
    """
    pb_src = arm_obj.pose.bones.get(source_bone_name)
    if pb_src is None:
        return {"ok": False, "source": source_bone_name, "probe_deg": probe_deg, "measured_deg": {}, "fractions": {}}
    seg_name = segment_bone_name or (node_names[0] if node_names else source_bone_name)
    seg_b = arm_obj.data.bones.get(seg_name)
    src_b = arm_obj.data.bones.get(source_bone_name)
    saved = _save_pose_basis(arm_obj)
    try:
        # Reset to rest first for clean delta measurement
        for pb in arm_obj.pose.bones:
            pb.matrix_basis = Matrix.Identity(4)
        if view_layer is not None:
            view_layer.update()
        base_twists = {nm: _bone_local_twist_rad(arm_obj, nm) for nm in node_names}

        rad = math.radians(float(probe_deg))
        # Rotate source bone around segment's Y axis mapped into source bone's local rest space
        if seg_b is not None and src_b is not None and seg_b.name != src_b.name:
            seg_y_arm = seg_b.matrix_local.to_3x3().col[1].normalized()
            axis_in_src = (src_b.matrix_local.to_3x3().transposed() @ seg_y_arm).normalized()
            pb_src.matrix_basis = Matrix.Rotation(rad, 4, axis_in_src)
        else:
            pb_src.matrix_basis = Matrix.Rotation(rad, 4, "Y")
        if view_layer is not None:
            view_layer.update()

        # Measure cumulative twist of each node relative to the segment's parent frame (handles both DISTAL & PROXIMAL)
        ref_parent = seg_b.parent if seg_b is not None else None
        measured_deg = {}
        fractions = {}
        for nm in node_names:
            pb = arm_obj.pose.bones.get(nm)
            b = arm_obj.data.bones.get(nm)
            if pb is None or b is None:
                measured_deg[nm] = 0.0
                fractions[nm] = 0.0
                continue
            if ref_parent is not None and ref_parent.name in arm_obj.pose.bones:
                p_pose = arm_obj.pose.bones[ref_parent.name].matrix
                p_rest = ref_parent.matrix_local
                rel_rest = p_rest.inverted_safe() @ b.matrix_local
                rel_pose = p_pose.inverted_safe() @ pb.matrix
                delta_m = rel_rest.inverted_safe() @ rel_pose
                q = delta_m.to_quaternion().normalized()
                ang = float(twist_limits.twist_angle((q.w, q.x, q.y, q.z)))
            else:
                ang = _bone_local_twist_rad(arm_obj, nm) - base_twists.get(nm, 0.0)
            measured_deg[nm] = round(math.degrees(ang), 3)
            fractions[nm] = round(max(0.0, min(1.0, ang / rad if abs(rad) > 1e-6 else 0.0)), 4)

        max_span = max(fractions.values()) - min(fractions.values()) if len(fractions) >= 2 else 0.0
        return {
            "ok": max_span > 0.05,
            "source": source_bone_name,
            "probe_deg": float(probe_deg),
            "measured_deg": measured_deg,
            "fractions": fractions,
        }
    finally:
        _restore_pose_basis(arm_obj, saved, view_layer)


def install_corrective_drivers(view_layer, arm_obj, corr_spec):
    """Install native C simple-expression drivers for a corrective bone and run a mandatory live pose probe.

    ``corr_spec`` keys:
      ``bone``, ``read_bone``, ``pose_probe_bone``, ``trigger_kind`` ('PLANAR'|'CONE'),
      ``n_c`` / ``t_c``, ``a0_rad`` / ``a1_rad`` (or ``outer_rad`` / ``inner_rad``),
      ``out_of_plane_k`` (optional), ``push_m``, ``scale_xz``, ``k_probe_local`` (unit rotation axis in probe bone space).
    """
    bname = corr_spec["bone"]
    read_bone = corr_spec["read_bone"]
    pb = arm_obj.pose.bones[bname]
    pb.rotation_mode = "XYZ"
    pb.location = (0.0, 0.0, 0.0)
    pb.rotation_euler = (0.0, 0.0, 0.0)
    pb.scale = (1.0, 1.0, 1.0)

    trigger_kind = str(corr_spec["trigger_kind"]).upper()
    push_m = float(corr_spec.get("push_m", 0.0))
    scale_xz = float(corr_spec.get("scale_xz", 0.0))

    def _make_expr(scale_coeff, base_offset=None):
        if trigger_kind == "CONE":
            return build_cone_trigger_expr(
                corr_spec["t_c"],
                corr_spec["outer_rad"],
                corr_spec["inner_rad"],
                scale_coeff=scale_coeff,
                base_offset=base_offset,
            )
        return build_planar_trigger_expr(
            corr_spec["n_c"],
            corr_spec["a0_rad"],
            corr_spec["a1_rad"],
            out_of_plane_k=corr_spec.get("out_of_plane_k"),
            scale_coeff=scale_coeff,
            base_offset=base_offset,
        )

    installed = {}
    channels = [("location", 1, push_m, None)]
    if abs(scale_xz) > 1e-6:
        channels.append(("scale", 0, scale_xz, 1.0))
        channels.append(("scale", 2, scale_xz, 1.0))

    for dpath, idx, sc, bo in channels:
        try:
            pb.driver_remove(dpath, idx)
        except Exception:
            pass
        expr, var_names = _make_expr(sc, base_offset=bo)
        fc = pb.driver_add(dpath, idx)
        _clear_fmodifiers(fc)
        drv = fc.driver
        drv.type = "SCRIPTED"
        drv.use_self = False
        for vn, tt in (("w", "ROT_W"), ("x", "ROT_X"), ("y", "ROT_Y"), ("z", "ROT_Z")):
            if vn in var_names:
                _add_transform_var(drv, vn, arm_obj, read_bone, tt, "QUATERNION")
        drv.expression = expr
        _verify_native_driver(arm_obj, fc)
        installed[f"{dpath}[{idx}]"] = expr

    # Mandatory live depsgraph probe: verify rest identity (== 0) and active trigger response
    probe_result = _probe_corrective_driver(view_layer, arm_obj, corr_spec, push_m)
    return {"drivers": installed, "probe": probe_result}


def _probe_corrective_driver(view_layer, arm_obj, corr_spec, push_m):
    bname = corr_spec["bone"]
    probe_bone_name = corr_spec.get("pose_probe_bone") or corr_spec["read_bone"]
    pb_corr = arm_obj.pose.bones[bname]
    pb_src = arm_obj.pose.bones.get(probe_bone_name)
    saved = _save_pose_basis(arm_obj)
    try:
        for pb in arm_obj.pose.bones:
            pb.matrix_basis = Matrix.Identity(4)
        if view_layer is not None:
            view_layer.update()
        rest_loc_y = float(pb_corr.location.y)

        # Pose probe bone into the active trigger zone
        active_loc_y = rest_loc_y
        tip_aligned = True
        if pb_src is not None:
            k_loc = Vector(corr_spec.get("k_probe_local", (1.0, 0.0, 0.0)))
            if k_loc.length < 1e-6:
                k_loc = Vector((1.0, 0.0, 0.0))
            else:
                k_loc.normalize()
            test_rad = float(corr_spec.get("probe_test_rad", math.radians(85.0)))
            # Measure tip motion at small +5 deg probe to verify sign
            rest_tip = pb_src.tail.copy()
            pb_src.matrix_basis = Matrix.Rotation(math.radians(5.0), 4, k_loc)
            if view_layer is not None:
                view_layer.update()
            small_delta = pb_src.tail - rest_tip
            n_arm = corr_spec.get("n_arm")
            if n_arm is not None and small_delta.length > 1e-6:
                tip_aligned = float(small_delta.normalized().dot(Vector(n_arm))) > 0.1

            # Full trigger pose
            pb_src.matrix_basis = Matrix.Rotation(test_rad, 4, k_loc)
            if view_layer is not None:
                view_layer.update()
            active_loc_y = float(pb_corr.location.y)

        rest_ok = abs(rest_loc_y) < 1e-6
        fires_ok = (abs(push_m) < 1e-6) or (active_loc_y * push_m > 0.0 and abs(active_loc_y) > 0.05 * abs(push_m))
        return {
            "rest_loc_y": round(rest_loc_y, 6),
            "active_loc_y": round(active_loc_y, 6),
            "rest_identity_ok": bool(rest_ok),
            "trigger_fires_ok": bool(fires_ok),
            "tip_direction_ok": bool(tip_aligned),
        }
    finally:
        _restore_pose_basis(arm_obj, saved, view_layer)


def audit_native_drivers(arm_obj):
    """Audit all drivers on Angelo-tagged twist/corrective bones via ``driver_rules.problem`` & ``is_simple_expression``."""
    ad = getattr(arm_obj, "animation_data", None)
    if ad is None or not ad.drivers:
        return {"checked": 0, "all_native": True, "failures": []}
    tagged = {b.name for b in arm_obj.data.bones if b.get(TAG_ROLE) in ("twist", "corrective")}
    if not tagged:
        return {"checked": 0, "all_native": True, "failures": []}
    checked = 0
    failures = []
    for fc in ad.drivers:
        bname = driver_bone_name(fc.data_path)
        if not bname or bname not in tagged:
            continue
        checked += 1
        drv = fc.driver
        prob = driver_rules.problem(fc, arm_obj)
        simple = (drv.type != "SCRIPTED") or bool(getattr(drv, "is_simple_expression", False))
        if prob is not None or not simple:
            failures.append({"bone": bname, "data_path": fc.data_path, "problem": prob, "is_simple": simple})
    return {"checked": checked, "all_native": len(failures) == 0, "failures": failures}


def bake_twist_and_correctives(scene, arm_obj, frame_start=None, frame_end=None, step=1, action_name=None):
    """Bake evaluated visual transforms of all deform bones (incl. twist & correctives) to a new Blender 5.3 Action.

    Returns ``{action, frames_baked, bones_baked, max_fidelity_error_m}``.
    """
    f0 = int(scene.frame_start if frame_start is None else frame_start)
    f1 = int(scene.frame_end if frame_end is None else frame_end)
    st = max(1, int(step))
    if f1 < f0:
        raise ValueError(f"BAKE requires frame_end ({f1}) >= frame_start ({f0})")

    deform_bones = [b.name for b in rig_pose_write.ordered(arm_obj) if b.use_deform]
    if not deform_bones:
        raise ValueError(f"Armature {arm_obj.name!r} has no deform bones to bake")

    old_time = scene_time(scene)
    saved_pose = _save_pose_basis(arm_obj)
    ad = arm_obj.animation_data
    old_act = ad.action if ad else None
    old_slot = getattr(ad, "action_slot", None) if ad else None
    old_slot_id = getattr(ad, "last_slot_identifier", "") if ad else ""
    old_use_nla = bool(getattr(ad, "use_nla", False)) if ad else False

    # Warn if any deform bone has a keyed non-deform parent (e.g. Rigify ORG/MCH hierarchy)
    bake_warnings = []
    deform_set = set(deform_bones)
    non_deform_parents = {
        arm_obj.data.bones[bn].parent.name
        for bn in deform_bones
        if arm_obj.data.bones[bn].parent is not None and arm_obj.data.bones[bn].parent.name not in deform_set
    }
    animated_nd_parents = [pn for pn in sorted(non_deform_parents) if bone_has_keyframes(arm_obj, pn)]
    if animated_nd_parents:
        bake_warnings.append(
            f"Deform bone(s) parented to animated non-deform parent(s) ({', '.join(animated_nd_parents[:4])}); "
            "exporting deform-only skeleton or baking with parent keys recommended."
        )

    # Pass 1: sample evaluated armature-space bone matrices from driven rig
    frames_list = list(range(f0, f1 + 1, st))
    if frames_list[-1] != f1:
        frames_list.append(f1)
    sampled = []
    baked_action = None
    succeeded = False
    max_trans_err = 0.0
    max_rot_err_deg = 0.0
    max_scale_err = 0.0
    try:
        for fr in frames_list:
            scene.frame_set(fr)
            mats = {bn: arm_obj.pose.bones[bn].matrix.copy() for bn in deform_bones if bn in arm_obj.pose.bones}
            sampled.append((fr, mats))

        # Create clean baked Action (preserving source action untouched!)
        out_name = str(action_name or f"{arm_obj.name}_TwistCorrective_Baked")
        baked_action = bpy.data.actions.new(out_name)
        baked_action.use_fake_user = True
        use_action(arm_obj, baked_action)

        # Write visual keys for every deform bone
        keys = rig_pose_write.Keys(arm_obj)
        for fr, mats in sampled:
            rig_pose_write.write(arm_obj, mats, fr, keys=keys)
        keys.flush()

        # Verify full 4x4 fidelity (translation, rotation angle, scale) with drivers, deform constraints, & NLA muted
        muted_drv = []
        if arm_obj.animation_data and arm_obj.animation_data.drivers:
            for fc in arm_obj.animation_data.drivers:
                if driver_bone_name(fc.data_path) in deform_set:
                    muted_drv.append((fc, fc.mute))
                    fc.mute = True
        muted_con = []
        for bn in deform_bones:
            pb = arm_obj.pose.bones.get(bn)
            if pb is not None:
                for con in pb.constraints:
                    muted_con.append((con, bool(con.mute)))
                    con.mute = True
        if arm_obj.animation_data is not None:
            arm_obj.animation_data.use_nla = False
        try:
            n_s = len(sampled)
            if n_s <= 32:
                check_idx = list(range(n_s))
            else:
                check_idx = sorted({int(round(i * (n_s - 1) / 31.0)) for i in range(32)})
            for idx in check_idx:
                fr, mats = sampled[idx]
                scene.frame_set(fr)
                for bn, target_m in mats.items():
                    pb = arm_obj.pose.bones.get(bn)
                    if pb is None:
                        continue
                    cur_m = pb.matrix
                    t_err = (cur_m.translation - target_m.translation).length
                    if t_err > max_trans_err:
                        max_trans_err = t_err
                    q_cur = cur_m.to_quaternion().normalized()
                    q_tgt = target_m.to_quaternion().normalized()
                    dot_q = max(-1.0, min(1.0, abs(float(q_cur.dot(q_tgt)))))
                    r_err = math.degrees(2.0 * math.acos(dot_q))
                    if r_err > max_rot_err_deg:
                        max_rot_err_deg = r_err
                    s_cur = cur_m.to_scale()
                    s_tgt = target_m.to_scale()
                    s_err = max(abs(s_cur[k] - s_tgt[k]) for k in range(3))
                    if s_err > max_scale_err:
                        max_scale_err = s_err
        finally:
            if arm_obj.animation_data is not None:
                arm_obj.animation_data.use_nla = old_use_nla
            for con, was_m in muted_con:
                con.mute = was_m
            for fc, was_muted in muted_drv:
                fc.mute = was_muted
        succeeded = True
    finally:
        if not succeeded and baked_action is not None:
            try:
                bpy.data.actions.remove(baked_action, do_unlink=True)
            except Exception:
                pass
        if arm_obj.animation_data is not None:
            arm_obj.animation_data.use_nla = old_use_nla
            arm_obj.animation_data.action = old_act
            if old_act is not None:
                try:
                    arm_obj.animation_data.action_slot = old_slot
                except Exception:
                    pass
            try:
                arm_obj.animation_data.last_slot_identifier = old_slot_id
            except Exception:
                pass
        _restore_pose_basis(arm_obj, saved_pose)
        set_time(scene, old_time)

    return {
        "action": baked_action.name,
        "frames_baked": len(sampled),
        "bones_baked": len(deform_bones),
        "max_fidelity_error_m": round(float(max_trans_err), 6),
        "max_rotation_error_deg": round(float(max_rot_err_deg), 4),
        "max_scale_error": round(float(max_scale_err), 6),
        "fidelity_ok": (max_trans_err < 1e-3 and max_rot_err_deg < 0.25 and max_scale_err < 1e-3),
        "warnings": bake_warnings,
        "note": "Baked action contains evaluated deform-bone local keys (no object-level root motion).",
    }


__all__ = (
    "audit_native_drivers",
    "bake_twist_and_correctives",
    "install_corrective_drivers",
    "install_twist_drivers",
    "probe_twist_chain",
)
