# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 runtime & staged kernel for Live Eye Motion, World-Target Gaze & Auto-Blink."""

import math

import bpy
from mathutils import Euler, Matrix, Vector
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .cloth_refit_weights import find_body_armature
from .face_eye_anim import (
    clear_eye_constraints as _clear_eye_constraints,
    clear_owned_eye_fcurves as _clear_owned_eye_fcurves,
    install_eye_constraints as _install_eye_constraints,
    prepare_owner_action as _prepare_owner_action,
    sample_existing_sk_curve as _sample_existing_sk_curve,
    source_handle as _source_handle,
    write_fcurve_samples as _write_fcurve_samples,
)
from .face_eye_math import (
    compose_blink_probabilistic,
    generate_blink_timeline,
    generate_micro_saccades,
    solve_per_eye_gaze,
)
from .refusal_codes import RefusalError

_ARKIT_LOOK_KEYS = (
    "eyeLookInLeft", "eyeLookOutLeft", "eyeLookUpLeft", "eyeLookDownLeft",
    "eyeLookInRight", "eyeLookOutRight", "eyeLookUpRight", "eyeLookDownRight",
)
_ARKIT_BLINK_KEYS = ("eyeBlinkLeft", "eyeBlinkRight")
_EYE_L_PATTERNS = ("eye.l", "eye_l", "lefteye", "left_eye", "def-eye.l", "eyeball.l", "eyeball_l")
_EYE_R_PATTERNS = ("eye.r", "eye_r", "righteye", "right_eye", "def-eye.r", "eyeball.r", "eyeball_r")
_HEAD_PATTERNS = ("head", "def-head", "mixamorig:head", "cc_base_head")


def _find_bone_by_patterns(arm, patterns):
    if arm is None or arm.type != "ARMATURE" or arm.data is None:
        return None
    for pat in patterns:
        for b in arm.pose.bones:
            if b.name.lower() == pat:
                return b.name
    for pat in patterns:
        for b in arm.pose.bones:
            low = b.name.lower()
            if pat in low and "lid" not in low and "brow" not in low and "socket" not in low:
                return b.name
    return None


def _detect_eye_topology(obj, arm):
    """Inspect rig/mesh to avoid double-applying eyelid-follow or conflicting with Face Control Board."""
    sk = obj.data.shape_keys if (obj is not None and obj.type == "MESH" and obj.data) else None
    kb = sk.key_blocks if sk is not None else {}
    has_arkit_look = all(k in kb for k in _ARKIT_LOOK_KEYS)
    has_arkit_blink = all(k in kb for k in _ARKIT_BLINK_KEYS)
    # Detect whether eyeLook* shape keys are driven by Angelo Face Control Board or external drivers.
    driven_look = False
    driven_blink = False
    if sk is not None and sk.animation_data and sk.animation_data.drivers:
        for fc in sk.animation_data.drivers:
            dp = getattr(fc, "data_path", "")
            if any(f'["{k}"]' in dp for k in _ARKIT_LOOK_KEYS):
                driven_look = True
            if any(f'["{k}"]' in dp for k in _ARKIT_BLINK_KEYS):
                driven_blink = True

    eye_l = _find_bone_by_patterns(arm, _EYE_L_PATTERNS)
    eye_r = _find_bone_by_patterns(arm, _EYE_R_PATTERNS)
    head_bone = _find_bone_by_patterns(arm, _HEAD_PATTERNS)
    has_bones = bool(eye_l and eye_r)

    # Angelo face_rig_shapes.py bakes eyelid follow directly into eyeLookUp/DownLeft/Right!
    built_in_lid_follow = bool(obj is not None and (obj.get("angelo_face_rig_v1") or obj.get("angelo_face_shapes_v1")))
    if not built_in_lid_follow and has_arkit_look and sk is not None and len(obj.data.vertices) >= 16:
        # Check if eyeLookDownLeft moves vertices above the eye center (eyelid region) by checking span vs eyeBlinkLeft.
        basis = sk.reference_key or sk.key_blocks[0]
        n = len(basis.data)
        b_co = np.empty(n * 3, dtype=np.float32)
        basis.data.foreach_get("co", b_co)
        b_co = b_co.reshape(n, 3)
        d_co = np.empty(n * 3, dtype=np.float32)
        kb["eyeLookDownLeft"].data.foreach_get("co", d_co)
        d_delta = np.linalg.norm(d_co.reshape(n, 3) - b_co, axis=1)
        if has_arkit_blink:
            bl_co = np.empty(n * 3, dtype=np.float32)
            kb["eyeBlinkLeft"].data.foreach_get("co", bl_co)
            bl_mask = np.linalg.norm(bl_co.reshape(n, 3) - b_co, axis=1) > 1e-4
            if np.any(bl_mask) and float(np.mean(d_delta[bl_mask] > 1e-4)) > 0.25:
                built_in_lid_follow = True

    return {
        "has_arkit_look": has_arkit_look,
        "has_arkit_blink": has_arkit_blink,
        "driven_look": driven_look,
        "driven_blink": driven_blink,
        "eye_l_bone": eye_l,
        "eye_r_bone": eye_r,
        "head_bone": head_bone,
        "has_eye_bones": has_bones,
        "built_in_lid_follow": built_in_lid_follow,
    }


def _head_and_eye_world_pose(obj, arm, topo):
    """Estimate head frame (right, forward, up) and world eye positions for the current frame."""
    if arm is not None and topo["eye_l_bone"] and topo["eye_r_bone"]:
        mw = arm.matrix_world
        el = np.array(mw @ arm.pose.bones[topo["eye_l_bone"]].head, dtype=np.float64)
        er = np.array(mw @ arm.pose.bones[topo["eye_r_bone"]].head, dtype=np.float64)
        right = er - el
        rn = float(np.linalg.norm(right))
        right = (right / rn) if rn > 1e-6 else np.array([1.0, 0.0, 0.0])
        if topo["head_bone"]:
            hb = arm.pose.bones[topo["head_bone"]]
            hm = mw @ hb.matrix
            up = np.array((hm.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized(), dtype=np.float64)
        else:
            up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        forward = np.cross(up, right)
        fn = float(np.linalg.norm(forward))
        forward = (forward / fn) if fn > 1e-6 else np.array([0.0, -1.0, 0.0])
        # Ensure forward matches armature -Y if orthogonal check inverted it.
        arm_fwd = np.array((mw.to_3x3() @ Vector((0.0, -1.0, 0.0))).normalized(), dtype=np.float64)
        if float(np.dot(forward, arm_fwd)) < 0.0:
            forward = -forward
            right = -right
        return right, forward, up, el, er

    # Fallback from mesh world bounding box (works for ARKit head meshes with no eye bones).
    mw = obj.matrix_world
    corners = np.array([mw @ Vector(c) for c in obj.bound_box], dtype=np.float64)
    cmin, cmax = corners.min(axis=0), corners.max(axis=0)
    span = np.maximum(cmax - cmin, 1e-4)
    center = 0.5 * (cmin + cmax)
    fwd = np.array((mw.to_3x3() @ Vector((0.0, -1.0, 0.0))).normalized(), dtype=np.float64)
    up = np.array((mw.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized(), dtype=np.float64)
    right = np.cross(fwd, up)
    rn = max(float(np.linalg.norm(right)), 1e-6)
    right = right / rn
    eye_z = cmin[2] + 0.84 * span[2]
    ipd = min(0.064, 0.22 * span[0])
    mid = np.array([center[0], center[1], eye_z]) + fwd * (0.35 * span[1])
    return right, fwd, up, mid - right * (0.5 * ipd), mid + right * (0.5 * ipd)


def compute_eye_motion_plan(scene, obj, arm, params, *, target_obj=None):
    """Evaluate world-target gaze + micro-saccades + blinks across frame range without mutating live scene."""
    op = str(params.get("operation") or "FULL_EYE_LIVE").upper()
    topo = _detect_eye_topology(obj, arm)
    fs = int(params["frame_start"]) if params.get("frame_start") is not None else int(scene.frame_start)
    fe = int(params["frame_end"]) if params.get("frame_end") is not None else int(scene.frame_end)
    if fe < fs:
        raise RefusalError("face_eye_motion requires frame_end >= frame_start", code="VALIDATION")
    frames = np.arange(fs, fe + 1, dtype=np.int32)
    fps = float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)

    if op == "CLEAR_EYE_MOTION":
        return {"operation": op, "topology": topo, "frames": frames.tolist(), "fps": fps}

    do_gaze = op in ("FULL_EYE_LIVE", "GAZE_TRACK")
    do_blink = op in ("FULL_EYE_LIVE", "AUTO_BLINK")
    write_mode = str(params.get("write_mode") or "KEYFRAMES").upper()

    if do_gaze and not (topo["has_eye_bones"] or (topo["has_arkit_look"] and not topo["driven_look"])):
        if topo["driven_look"]:
            raise RefusalError(
                "face_eye_motion: eyeLook* shape keys are already driven by a Face Control Board / drivers; "
                "use eyeball bones or clear conflicting drivers first",
                code="VALIDATION",
            )
        raise RefusalError(
            "face_eye_motion: target requires ARKit eyeLook* shape keys or left/right eye bones",
            code="VALIDATION",
        )
    if do_blink and not topo["has_arkit_blink"]:
        if op == "AUTO_BLINK":
            raise RefusalError("face_eye_motion AUTO_BLINK requires eyeBlinkLeft and eyeBlinkRight shape keys", code="VALIDATION")
        do_blink = False
    if do_blink and topo["driven_blink"]:
        raise RefusalError("face_eye_motion: eyeBlinkLeft/Right are already driven by external drivers", code="VALIDATION")

    # Resolve target position per frame (live object world matrix or static target_world).
    eff_tgt_obj = target_obj
    if eff_tgt_obj is None and params.get("use_active_camera"):
        eff_tgt_obj = scene.camera
    static_tgt = np.asarray(params["target_world"], dtype=np.float64) if params.get("target_world") is not None else None
    if do_gaze and write_mode == "CONSTRAINTS":
        if not topo["has_eye_bones"]:
            raise RefusalError("face_eye_motion write_mode='CONSTRAINTS' requires left/right eye bones", code="VALIDATION")
        if eff_tgt_obj is None:
            raise RefusalError("face_eye_motion write_mode='CONSTRAINTS' requires target_object or use_active_camera=True", code="VALIDATION")

    sac = generate_micro_saccades(
        len(frames), fps,
        amplitude_deg=float(params.get("saccade_amplitude_deg", 1.4)) if do_gaze else 0.0,
        interval_sec=float(params.get("saccade_interval_sec", 1.35)),
        seed=int(params.get("seed", 37)),
    )

    # Sample evaluated head frame, world eye positions, and target world position PER FRAME
    # so animated/parented/constrained heads AND targets track accurately!
    saved_frame = scene.frame_current
    saved_sub = getattr(scene, "frame_subframe", 0.0)
    arkit_tracks = {k: np.zeros(len(frames), dtype=np.float64) for k in _ARKIT_LOOK_KEYS}
    bone_angles = np.zeros((len(frames), 4), dtype=np.float64)  # [yl, pl, yr, pr]
    gaze_jumps = np.zeros(len(frames), dtype=np.float64)
    behind_frames = 0
    vergence_max = 0.0

    if do_gaze:
        try:
            for i, fr in enumerate(frames):
                if len(frames) > 1:
                    scene.frame_set(int(fr))
                right, fwd, up, el_i, er_i = _head_and_eye_world_pose(obj, arm, topo)
                if eff_tgt_obj is not None:
                    tgt_i = np.array(eff_tgt_obj.matrix_world.translation, dtype=np.float64)
                elif static_tgt is not None:
                    tgt_i = static_tgt
                else:
                    tgt_i = 0.5 * (el_i + er_i) + fwd * 2.0
                g = solve_per_eye_gaze(
                    right, fwd, up, el_i, er_i, tgt_i,
                    max_yaw_deg=float(params.get("max_yaw_deg", 32.0)),
                    max_pitch_up_deg=float(params.get("max_pitch_up_deg", 22.0)),
                    max_pitch_down_deg=float(params.get("max_pitch_down_deg", 28.0)),
                    saccade_offset_rad=(sac[i, 0], sac[i, 1]),
                )
                bone_angles[i] = (g["left_yaw_rad"], g["left_pitch_rad"], g["right_yaw_rad"], g["right_pitch_rad"])
                for k in _ARKIT_LOOK_KEYS:
                    arkit_tracks[k][i] = g["arkit"][k]
                if g["behind_head"]:
                    behind_frames += 1
                vergence_max = max(vergence_max, abs(g["vergence_deg"]))
                if i > 0:
                    dy = math.degrees(bone_angles[i, 0] - bone_angles[i - 1, 0])
                    dp = math.degrees(bone_angles[i, 1] - bone_angles[i - 1, 1])
                    gaze_jumps[i] = math.hypot(dy, dp)
        finally:
            if len(frames) > 1:
                scene.frame_set(saved_frame, subframe=saved_sub)

    blink_l = np.zeros(len(frames), dtype=np.float64)
    blink_r = np.zeros(len(frames), dtype=np.float64)
    blink_events = []
    if do_blink:
        bl_life, blink_events = generate_blink_timeline(
            len(frames), fps,
            rate_per_min=float(params.get("blink_rate_per_min", 15.0)),
            double_blink_prob=float(params.get("double_blink_prob", 0.14)),
            gaze_jumps_deg=gaze_jumps if do_gaze else None,
            gaze_blink_coupling=bool(params.get("gaze_blink_coupling", True)),
            seed=int(params.get("seed", 37)),
        )
        # Non-doubled eyelid follow when eyeball bones drive gaze (and ARKit look shapes don't already move lids).
        lid_follow = float(params.get("eyelid_follow", 0.70))
        lid_add_l = np.zeros(len(frames), dtype=np.float64)
        lid_add_r = np.zeros(len(frames), dtype=np.float64)
        if do_gaze and topo["has_eye_bones"] and not topo["built_in_lid_follow"] and lid_follow > 0.0:
            max_dn = math.radians(float(params.get("max_pitch_down_deg", 28.0)))
            lid_add_l = np.clip(-bone_angles[:, 1] / max(max_dn, 1e-4), 0.0, 1.0) * (0.32 * lid_follow)
            lid_add_r = np.clip(-bone_angles[:, 3] / max(max_dn, 1e-4), 0.0, 1.0) * (0.32 * lid_follow)
        life_l = compose_blink_probabilistic(bl_life, lid_add_l)
        life_r = compose_blink_probabilistic(bl_life, lid_add_r)
        sk = obj.data.shape_keys if (obj is not None and obj.type == "MESH" and obj.data) else None
        if bool(params.get("compose_existing_blink", True)) and sk is not None:
            cap_l = _sample_existing_sk_curve(sk, "eyeBlinkLeft", frames)
            cap_r = _sample_existing_sk_curve(sk, "eyeBlinkRight", frames)
            blink_l = compose_blink_probabilistic(cap_l, life_l)
            blink_r = compose_blink_probabilistic(cap_r, life_r)
        else:
            blink_l, blink_r = life_l, life_r

    # Choose driver channel cleanly: NEVER drive both eye bones and eyeLook* shape keys simultaneously!
    gaze_driver = "NONE"
    if do_gaze:
        gaze_driver = "EYEBALL_BONES" if topo["has_eye_bones"] else "ARKIT_SHAPES"

    return {
        "operation": op,
        "write_mode": write_mode,
        "gaze_driver": gaze_driver,
        "do_gaze": do_gaze,
        "do_blink": do_blink,
        "topology": topo,
        "frames": frames.tolist(),
        "fps": fps,
        "bone_angles": bone_angles.tolist(),
        "arkit_tracks": {k: v.tolist() for k, v in arkit_tracks.items()},
        "blink_l": blink_l.tolist(),
        "blink_r": blink_r.tolist(),
        "blink_events": len(blink_events),
        "behind_head_frames": behind_frames,
        "max_vergence_deg": round(vergence_max, 3),
        "target_name": eff_tgt_obj.name if eff_tgt_obj is not None else None,
        "max_yaw_deg": float(params.get("max_yaw_deg", 32.0)),
        "max_pitch_up_deg": float(params.get("max_pitch_up_deg", 22.0)),
        "max_pitch_down_deg": float(params.get("max_pitch_down_deg", 28.0)),
    }


def apply_eye_motion_plan_live(scene, obj, arm, plan, *, target_obj=None,
                               copy_existing_actions=False, created_actions_out=None):
    """Apply a computed eye-motion plan onto live Blender datablocks (F-curves and/or constraints)."""
    topo = plan["topology"]
    op = plan["operation"]
    eye_bones = [b for b in (topo.get("eye_l_bone"), topo.get("eye_r_bone")) if b]
    sk = obj.data.shape_keys if (obj is not None and obj.type == "MESH" and obj.data) else None
    if op == "CLEAR_EYE_MOTION":
        removed = _clear_eye_constraints(arm, eye_bones)
        cleared_fc = _clear_owned_eye_fcurves(arm) + _clear_owned_eye_fcurves(sk)
        return {"cleared_constraints": removed, "cleared_fcurves": cleared_fc, "eye_bones": eye_bones}

    frames = np.asarray(plan["frames"], dtype=np.float64)
    actions_touched = []
    constraints_installed = []

    if plan["do_gaze"] and plan["write_mode"] == "CONSTRAINTS":
        constraints_installed = _install_eye_constraints(
            arm, eye_bones, target_obj,
            plan["max_yaw_deg"], plan["max_pitch_up_deg"], plan["max_pitch_down_deg"],
        )
    elif plan["do_gaze"] and plan["gaze_driver"] == "EYEBALL_BONES" and arm is not None:
        act, bag = _prepare_owner_action(
            arm, f"{arm.name}_EyeGaze", "OBJECT", "EyeGaze",
            copy_existing=copy_existing_actions, created_actions_out=created_actions_out,
        )
        ang = np.asarray(plan["bone_angles"], dtype=np.float64)
        for bname, y_col, p_col in ((topo["eye_l_bone"], 0, 1), (topo["eye_r_bone"], 2, 3)):
            pb = arm.pose.bones[bname]
            pb.rotation_mode = "XYZ"
            dp = f'pose.bones["{bpy.utils.escape_identifier(bname)}"].rotation_euler'
            _write_fcurve_samples(bag, dp, 0, frames, ang[:, p_col])
            _write_fcurve_samples(bag, dp, 2, frames, -ang[:, y_col])
        actions_touched.append(act.name)

    write_sk_gaze = plan["do_gaze"] and plan["write_mode"] != "CONSTRAINTS" and plan["gaze_driver"] == "ARKIT_SHAPES"
    if (write_sk_gaze or plan["do_blink"]) and sk is not None:
        act, bag = _prepare_owner_action(
            sk, f"{obj.name}_EyeMotion", "KEY", "EyeMotion",
            copy_existing=copy_existing_actions, created_actions_out=created_actions_out,
        )
        if write_sk_gaze:
            for k, vals in plan["arkit_tracks"].items():
                if k in sk.key_blocks:
                    _write_fcurve_samples(bag, f'key_blocks["{k}"].value', 0, frames, np.asarray(vals, dtype=np.float64))
        if plan["do_blink"]:
            for k, arr in (("eyeBlinkLeft", plan["blink_l"]), ("eyeBlinkRight", plan["blink_r"])):
                if k in sk.key_blocks:
                    _write_fcurve_samples(bag, f'key_blocks["{k}"].value', 0, frames, np.asarray(arr, dtype=np.float64))
        actions_touched.append(act.name)

    return {"actions": actions_touched, "constraints_installed": constraints_installed, "eye_bones": eye_bones}


def apply_face_eye_motion(context, obj, operation):
    """Staged / live kernel for ``face_eye_motion``."""
    p = operation["parameters"]
    scene = context.scene
    if obj.type == "ARMATURE":
        arm = obj
        mesh_obj = None
    else:
        _mesh(context, obj, readonly=False)
        mesh_obj = obj
        arm_ref = p.get("armature")
        arm = (context.resolve(arm_ref) if (arm_ref and hasattr(context, "resolve")) else None) or find_body_armature(obj)
    tgt_ref = p.get("target_object")
    tgt_obj = (context.resolve(tgt_ref) if (tgt_ref and hasattr(context, "resolve")) else (scene.objects.get(tgt_ref) if tgt_ref else None))
    use_cam = bool(tgt_obj is None and p.get("use_active_camera"))
    if use_cam:
        tgt_obj = scene.camera

    plan = compute_eye_motion_plan(scene, mesh_obj or obj, arm, p, target_obj=tgt_obj)
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v330_character_commits", []).append({
            "kind": "face_eye_motion",
            "obj_ref": operation.get("target") or _source_handle(context, obj),
            "arm_ref": p.get("armature") or (_source_handle(context, arm) if arm is not None else None),
            "target_ref": p.get("target_object") or (None if use_cam else (_source_handle(context, tgt_obj) if tgt_obj is not None else None)),
            "use_active_camera": use_cam,
            "plan": plan,
        })
    else:
        apply_eye_motion_plan_live(scene, mesh_obj or obj, arm, plan, target_obj=tgt_obj)

    _update_stage(context)
    return _readback(obj, operation, face_eye_motion={
        "operation": plan["operation"],
        "gaze_driver": plan.get("gaze_driver", "NONE"),
        "write_mode": plan.get("write_mode", "KEYFRAMES"),
        "frames": len(plan["frames"]),
        "blink_events": int(plan.get("blink_events", 0)),
        "behind_head_frames": int(plan.get("behind_head_frames", 0)),
        "max_vergence_deg": float(plan.get("max_vergence_deg", 0.0)),
        "built_in_eyelid_follow_detected": bool(plan["topology"].get("built_in_lid_follow", False)),
        "eye_bones": [b for b in (plan["topology"].get("eye_l_bone"), plan["topology"].get("eye_r_bone")) if b],
    })
