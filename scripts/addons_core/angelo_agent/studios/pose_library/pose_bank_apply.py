# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-rig Blender applier & biomechanical pose quality inspector for Angelo's 3D Starter Pose Bank.

Applies any canonical solved pose (single or duo) cleanly across Rigify, Google GNM Body v4.0,
VRM/VRoid, Mixamo, Unreal/Unity mannequins, and Angelo's Reference Studio mannequins using
rest-direction alignment (A-pose <-> T-pose invariant), standing-foot rest-slope preservation,
exact parent-chain basis conversion, 0-100% SLERP blending, automatic finger posing, and
support-plane grounding.
"""

from __future__ import annotations

import math
from typing import Any

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector
import numpy as np

from ... import rig_pose_write
from ...retarget import GROUND_ROLES, _rest_turn
from .pose_bank_math import (
    CANONICAL_HIP_HEIGHT_M,
    CANONICAL_REST_DIRS,
    ROLE_INDEX,
    ROLE_NAMES,
    solve_starter_pose,
)

# Canonical fallback aliases matching Studio Mannequin, GNM Body, Rigify, VRM, Mixamo & UE5/Unity
_FALLBACK_ROLE_ALIASES: dict[str, tuple[str, ...]] = {
    "Hips": ("hips", "pelvis", "root_hips", "mixamorig:hips", "bip01_pelvis"),
    "Spine": ("spine", "spine_01", "spine1", "mixamorig:spine"),
    "Chest": ("chest", "spine.001", "spine_02", "spine2", "mixamorig:spine1"),
    "UpperChest": ("upperchest", "upper_chest", "spine.002", "spine_03", "mixamorig:spine2"),
    "Neck": ("neck", "neck_01", "mixamorig:neck"),
    "Head": ("head", "mixamorig:head"),
    "LeftShoulder": ("clavicle.l", "shoulder.l", "leftshoulder", "clavicle_l", "mixamorig:leftshoulder"),
    "LeftUpperArm": ("upperarm.l", "upper_arm.l", "leftarm", "leftupperarm", "upperarm_l", "mixamorig:leftarm"),
    "LeftLowerArm": ("forearm.l", "lowerarm.l", "lower_arm.l", "leftforearm", "leftlowerarm", "lowerarm_l", "mixamorig:leftforearm"),
    "LeftHand": ("hand.l", "lefthand", "hand_l", "mixamorig:lefthand"),
    "RightShoulder": ("clavicle.r", "shoulder.r", "rightshoulder", "clavicle_r", "mixamorig:rightshoulder"),
    "RightUpperArm": ("upperarm.r", "upper_arm.r", "rightarm", "rightupperarm", "upperarm_r", "mixamorig:rightarm"),
    "RightLowerArm": ("forearm.r", "lowerarm.r", "lower_arm.r", "rightforearm", "rightlowerarm", "lowerarm_r", "mixamorig:rightforearm"),
    "RightHand": ("hand.r", "righthand", "hand_r", "mixamorig:righthand"),
    "LeftUpperLeg": ("thigh.l", "upperleg.l", "upper_leg.l", "leftupleg", "leftupperleg", "thigh_l", "mixamorig:leftupleg"),
    "LeftLowerLeg": ("shin.l", "lowerleg.l", "lower_leg.l", "calf.l", "leftleg", "leftlowerleg", "calf_l", "mixamorig:leftleg"),
    "LeftFoot": ("foot.l", "leftfoot", "foot_l", "mixamorig:leftfoot"),
    "LeftToes": ("toe.l", "toes.l", "ball.l", "lefttoebase", "lefttoes", "ball_l", "mixamorig:lefttoebase"),
    "RightUpperLeg": ("thigh.r", "upperleg.r", "upper_leg.r", "rightupleg", "rightupperleg", "thigh_r", "mixamorig:rightupleg"),
    "RightLowerLeg": ("shin.r", "lowerleg.r", "lower_leg.r", "calf.r", "rightleg", "rightlowerleg", "calf_r", "mixamorig:rightleg"),
    "RightFoot": ("foot.r", "rightfoot", "foot_r", "mixamorig:rightfoot"),
    "RightToes": ("toe.r", "toes.r", "ball.r", "righttoebase", "righttoes", "ball_r", "mixamorig:righttoebase"),
}

_UPPER_ROLES = frozenset({
    "Spine", "Chest", "UpperChest", "Neck", "Head",
    "LeftShoulder", "LeftUpperArm", "LeftLowerArm", "LeftHand",
    "RightShoulder", "RightUpperArm", "RightLowerArm", "RightHand",
})
_LOWER_ROLES = frozenset({
    "Hips", "LeftUpperLeg", "LeftLowerLeg", "LeftFoot", "LeftToes",
    "RightUpperLeg", "RightLowerLeg", "RightFoot", "RightToes",
})


def _norm_bone(name: str) -> str:
    return str(name or "").strip().lower().replace(" ", "")


def resolve_armature_roles(arm_obj) -> tuple[dict[str, str], Vector]:
    """Map canonical body roles onto ``arm_obj`` and estimate its rest facing vector (default -Y)."""
    roles: dict[str, str] = {}
    forward = Vector((0.0, -1.0, 0.0))

    # 1. Try Angelo's official layout-based skeleton_roles mapper first (handles Rigify/VRM/Mixamo/GNM/UE5).
    try:
        from ...game_rig import role_map
        mapping = role_map(arm_obj)
        if mapping is not None:
            for rname, bname in (getattr(mapping, "roles", None) or {}).items():
                if rname in ROLE_INDEX and bname in arm_obj.data.bones:
                    roles[rname] = bname
            fwd = getattr(mapping, "forward", None)
            if fwd is not None and len(fwd) == 3:
                fv = Vector((float(fwd[0]), float(fwd[1]), 0.0))
                if fv.length > 1e-4:
                    forward = fv.normalized()
    except Exception:
        pass

    # 2. Fill any remaining canonical roles by alias match (covers Studio Mannequin & simple armatures).
    by_norm = {_norm_bone(b.name): b.name for b in arm_obj.data.bones}
    by_strip = {_norm_bone(b.name).replace("mixamorig:", "").replace("def-", ""): b.name for b in arm_obj.data.bones}
    used = set(roles.values())
    for rname in ROLE_NAMES:
        if rname in roles:
            continue
        for alias in _FALLBACK_ROLE_ALIASES.get(rname, ()):
            cand = by_norm.get(alias) or by_strip.get(alias)
            if cand and cand not in used:
                roles[rname] = cand
                used.add(cand)
                break

    # Refine forward facing from left/right shoulder/hip vector when layout mapper didn't set it
    mw_rot = arm_obj.matrix_world.to_3x3()
    l_sh = roles.get("LeftUpperArm") or roles.get("LeftUpperLeg")
    r_sh = roles.get("RightUpperArm") or roles.get("RightUpperLeg")
    if l_sh and r_sh:
        pl = arm_obj.matrix_world @ arm_obj.data.bones[l_sh].head_local
        pr = arm_obj.matrix_world @ arm_obj.data.bones[r_sh].head_local
        left_vec = Vector((pl.x - pr.x, pl.y - pr.y, 0.0))
        if left_vec.length > 1e-4:
            # Left cross Up (+Z) points BACK (+Y for canonical -Y facing), so Up cross Left points FORWARD (-Y)!
            est_fwd = Vector((0.0, 0.0, 1.0)).cross(left_vec.normalized())
            if est_fwd.length > 1e-4 and est_fwd.dot(forward) < 0.5:
                # Check toes/feet to break 180-deg ambiguity cleanly
                lf = roles.get("LeftFoot")
                if lf:
                    fb = arm_obj.data.bones[lf]
                    fd = mw_rot @ (fb.tail_local - fb.head_local)
                    fd_xy = Vector((fd.x, fd.y, 0.0))
                    if fd_xy.length > 1e-3:
                        forward = est_fwd if est_fwd.dot(fd_xy) >= 0.0 else -est_fwd
    return roles, forward.normalized()


def _facing_rot_z(forward: Vector) -> Matrix:
    """World-Z rotation taking canonical forward (0, -1, 0) onto target ``forward``."""
    yaw = math.atan2(float(forward.x), float(-forward.y))
    return Matrix.Rotation(yaw, 3, "Z")


def _pb_local_quat(pb) -> Quaternion:
    mode = pb.rotation_mode
    if mode == "QUATERNION":
        return pb.rotation_quaternion.copy()
    if mode == "AXIS_ANGLE":
        ang, ax, ay, az = (float(v) for v in pb.rotation_axis_angle)
        axis = Vector((ax, ay, az))
        return Quaternion(axis.normalized(), ang) if axis.length > 1e-6 else Quaternion((1.0, 0.0, 0.0, 0.0))
    return pb.rotation_euler.to_quaternion()


def _measure_target_hip_height(arm_obj, roles: dict[str, str]) -> float:
    hips_bn = roles.get("Hips")
    if not hips_bn or hips_bn not in arm_obj.data.bones:
        return CANONICAL_HIP_HEIGHT_M
    mw = arm_obj.matrix_world
    hip_z = float((mw @ arm_obj.data.bones[hips_bn].head_local).z)
    low_z = min(
        min(float((mw @ b.head_local).z), float((mw @ b.tail_local).z))
        for b in arm_obj.data.bones
    )
    span = hip_z - low_z
    return span if 0.25 <= span <= 3.5 else CANONICAL_HIP_HEIGHT_M


def _driven_meshes(scene, arm_obj) -> list:
    out = []
    for obj in scene.objects:
        if obj.type != "MESH" or obj.data is None:
            continue
        if obj.parent == arm_obj or any(
            m.type == "ARMATURE" and getattr(m, "object", None) == arm_obj for m in obj.modifiers
        ):
            out.append(obj)
    return out


def _evaluated_lowest_mesh_z(scene, arm_obj, view_layer=None) -> float | None:
    meshes = _driven_meshes(scene, arm_obj)
    if not meshes:
        return None
    vl = view_layer or getattr(bpy.context, "view_layer", None)
    if vl is not None:
        vl.update()
        dg = vl.depsgraph
    else:
        dg = bpy.context.evaluated_depsgraph_get()
    min_z = 1e9
    for obj in meshes:
        try:
            ev = obj.evaluated_get(dg)
            me = ev.to_mesh()
            try:
                if len(me.vertices) == 0:
                    continue
                co = np.empty(len(me.vertices) * 3, dtype=np.float32)
                me.vertices.foreach_get("co", co)
                pts = co.reshape(-1, 3)
                mw = np.array(obj.matrix_world, dtype=np.float64)
                wz = pts[:, 0] * mw[2, 0] + pts[:, 1] * mw[2, 1] + pts[:, 2] * mw[2, 2] + mw[2, 3]
                min_z = min(min_z, float(wz.min()))
            finally:
                ev.to_mesh_clear()
        except Exception:
            for c in obj.bound_box:
                min_z = min(min_z, float((obj.matrix_world @ Vector(c)).z))
    return None if min_z > 1e8 else float(min_z)


def _lock_armature_ground(scene, arm_obj, roles, support: str, ground_z: float, blend: float, view_layer=None) -> float:
    hips_bn = roles.get("Hips")
    if not hips_bn or hips_bn not in arm_obj.pose.bones or support not in ("GROUND_FEET", "WALL_LEAN", "SEATED_FLOOR", "KNEELING", "LYING"):
        return 0.0
    mw_rot = arm_obj.matrix_world.to_3x3().normalized()
    low_z = _evaluated_lowest_mesh_z(scene, arm_obj, view_layer=view_layer)
    if low_z is None:
        return 0.0
    dz = float(ground_z) - low_z
    if abs(dz) > 0.0005:
        pb_h = arm_obj.pose.bones[hips_bn]
        rest_h = arm_obj.data.bones[hips_bn]
        h_rest_w = (mw_rot @ rest_h.matrix_local.to_3x3()).normalized()
        pb_h.location = pb_h.location + (h_rest_w.inverted() @ Vector((0.0, 0.0, dz * blend)))
        low_z_after = _evaluated_lowest_mesh_z(scene, arm_obj, view_layer=view_layer)
        if low_z_after is not None:
            return round((low_z_after - float(ground_z)) * 1000.0, 2)
    return round((low_z - float(ground_z)) * 1000.0, 2)


def _apply_single_solved_to_armature(
    scene,
    arm_obj,
    solved: dict[str, Any],
    *,
    blend_factor: float = 1.0,
    pose_scope: str = "FULL",
    bone_filter: set[str] | None = None,
    apply_hands: bool = True,
    lock_ground: bool = True,
    ground_z: float = 0.0,
    enforce_limits: bool = True,
    avoid_collisions: bool = True,
    install_constraints: bool = True,
    exempt_pairs: tuple[tuple[str, str], ...] = (),
    keyframe: bool = False,
    view_layer=None,
) -> dict[str, Any]:
    """Apply a single solved canonical pose onto ``arm_obj`` with exact cross-rig rest alignment & runtime guards."""
    from .pose_bank_guards import (
        clamp_armature_pose_rom,
        count_pose_rom_constraints,
        install_pose_rom_constraints,
        resolve_armature_collisions,
        set_rom_constraints_muted,
    )

    blend = max(0.0, min(1.0, float(blend_factor)))
    scope = str(pose_scope or "FULL").upper()
    roles, forward = resolve_armature_roles(arm_obj)
    if not roles:
        raise ValueError(f"Could not map humanoid bones on armature {arm_obj.name!r}")

    set_rom_constraints_muted(arm_obj, True)
    try:
        # Disable active IK switches on Angelo/Rigify rigs if applying full/limb pose so FK pose takes effect cleanly
        ik_switches_toggled = 0
        for pb in arm_obj.pose.bones:
            for prop_k in ("IK_FK", "ik_fk", "IK_Stretch"):
                if prop_k in pb and isinstance(pb[prop_k], (int, float)):
                    if prop_k.lower() == "ik_fk" and float(pb[prop_k]) < 0.5:
                        pb[prop_k] = 1.0
                        ik_switches_toggled += 1

        mw = arm_obj.matrix_world
        mw_rot = mw.to_3x3().normalized()
        mw_inv_rot = mw_rot.inverted()
        forward_w = (mw_rot @ forward).normalized()
        r_face = _facing_rot_z(forward_w)

        active_roles: dict[str, str] = {}
        for rname, bname in roles.items():
            if scope == "UPPER" and rname not in _UPPER_ROLES:
                continue
            if scope == "LOWER" and rname not in _LOWER_ROLES:
                continue
            if bone_filter and bname not in bone_filter:
                continue
            active_roles[rname] = bname

        rest_align: dict[str, Matrix] = {}
        for rname, bname in roles.items():
            rest_b = arm_obj.data.bones[bname]
            t_dir = mw_rot @ (rest_b.tail_local - rest_b.head_local)
            s_dir = r_face @ Vector(CANONICAL_REST_DIRS[rname].tolist())
            rest_align[rname] = _rest_turn(t_dir, s_dir, rname in GROUND_ROLES)

        for side in ("Left", "Right"):
            if f"{side}LowerArm" in rest_align and f"{side}Hand" in roles:
                rest_align[f"{side}Hand"] = rest_align[f"{side}LowerArm"].copy()

        wrot_arr = solved["world_rotations"]
        canon_world_mats: dict[str, Matrix] = {}
        has_upper_chest = "UpperChest" in roles
        for rname in ROLE_NAMES:
            rm = Matrix(wrot_arr[ROLE_INDEX[rname]].tolist())
            if rname == "Chest" and not has_upper_chest:
                rm_uc = Matrix(wrot_arr[ROLE_INDEX["UpperChest"]].tolist())
                rm = rm.to_quaternion().slerp(rm_uc.to_quaternion(), 0.72).to_matrix()
            canon_world_mats[rname] = rm

        bone_to_role = {bname: rname for rname, bname in active_roles.items()}

        posed_arm_rot: dict[str, Matrix] = {}
        bones_applied = 0
        hips_bn = active_roles.get("Hips")
        hip_scale = _measure_target_hip_height(arm_obj, roles) / CANONICAL_HIP_HEIGHT_M

        for rest_b in rig_pose_write.ordered(arm_obj):
            bname = rest_b.name
            pb = arm_obj.pose.bones[bname]
            parent_bn = rest_b.parent.name if rest_b.parent else None
            r_rest_local = rig_pose_write.rest_in_parent(rest_b).to_3x3()
            p_rot = posed_arm_rot[parent_bn] if (parent_bn and parent_bn in posed_arm_rot and rest_b.use_inherit_rotation) else Matrix.Identity(3)

            rname = bone_to_role.get(bname)
            if rname is not None:
                r_canon_w = canon_world_mats[rname]
                r_tgt_rest_w = (mw_rot @ rest_b.matrix_local.to_3x3()).normalized()
                r_desired_w = r_face @ r_canon_w @ r_face.inverted() @ rest_align[rname] @ r_tgt_rest_w
                r_desired_arm = (mw_inv_rot @ r_desired_w).normalized()

                ref_rot = p_rot @ r_rest_local
                basis_rot = (ref_rot.inverted() @ r_desired_arm).normalized()
                q_target = basis_rot.to_quaternion().normalized()
                q_prev = _pb_local_quat(pb)
                q_final = q_prev.slerp(q_target, blend) if blend < 0.9999 else q_target
                rig_pose_write._set_rotation(pb, q_final)
                posed_arm_rot[bname] = (ref_rot @ q_final.to_matrix()).normalized()
                bones_applied += 1
            else:
                q_cur = _pb_local_quat(pb)
                posed_arm_rot[bname] = (p_rot @ r_rest_local @ q_cur.to_matrix()).normalized()

        if hips_bn and scope in ("FULL", "LOWER"):
            pb_h = arm_obj.pose.bones[hips_bn]
            rest_h = arm_obj.data.bones[hips_bn]
            root_off_c = Vector(solved["root_offset"].tolist()) * hip_scale
            root_off_w = r_face @ root_off_c
            h_rest_w = (mw_rot @ rest_h.matrix_local.to_3x3()).normalized()
            loc_target = h_rest_w.inverted() @ root_off_w
            if blend < 0.9999:
                pb_h.location = pb_h.location.lerp(loc_target, blend)
            else:
                pb_h.location = loc_target

        hands_applied = []
        if apply_hands and scope in ("FULL", "UPPER") and blend >= 0.35:
            from ...ref_sandbox_ops import apply_hand_pose_to_armature
            for side_lbl, role_key, hp_key in (
                ("LEFT", "LeftHand", solved.get("hand_pose_l")),
                ("RIGHT", "RightHand", solved.get("hand_pose_r")),
            ):
                if not hp_key:
                    continue
                hand_bn = roles.get(role_key)
                if not hand_bn or hand_bn not in arm_obj.data.bones:
                    continue
                hand_children = [b for b in arm_obj.data.bones if b.parent is not None and b.parent.name == hand_bn]
                if len(hand_children) < 2:
                    continue
                try:
                    hrec = apply_hand_pose_to_armature(arm_obj, hand_pose=hp_key, hand_side=side_lbl)
                    hands_applied.extend(hrec.get("hands_posed") or ())
                except ValueError:
                    pass

        # Runtime AAOS ROM clamping & target-mesh collision de-penetration
        rom_clamped_bones: dict[str, float] = {}
        collision_info = {"pushes": 0, "partner_shifted_mm": 0.0, "remaining_collisions": 0, "max_penetration_mm": 0.0}
        if enforce_limits:
            rom_clamped_bones.update(clamp_armature_pose_rom(
                arm_obj, roles, pose_scope=scope, bone_filter=bone_filter, view_layer=view_layer,
            ))
        if avoid_collisions:
            collision_info = resolve_armature_collisions(
                scene, arm_obj, roles, exempt_pairs=exempt_pairs,
                pose_scope=scope, bone_filter=bone_filter, view_layer=view_layer,
            )
            if enforce_limits and collision_info["pushes"] > 0:
                rom_clamped_bones.update(clamp_armature_pose_rom(
                    arm_obj, roles, pose_scope=scope, bone_filter=bone_filter, view_layer=view_layer,
                ))

        ground_gap_mm = 0.0
        support = str(solved.get("support_mode") or "GROUND_FEET")
        if lock_ground and hips_bn and scope in ("FULL", "LOWER"):
            ground_gap_mm = _lock_armature_ground(scene, arm_obj, roles, support, ground_z, blend, view_layer=view_layer)
    finally:
        set_rom_constraints_muted(arm_obj, False)

    if install_constraints:
        install_pose_rom_constraints(arm_obj, roles)
    constraints_installed = count_pose_rom_constraints(arm_obj)

    if keyframe:
        fr = int(scene.frame_current)
        for bname in active_roles.values():
            pb = arm_obj.pose.bones[bname]
            dp = rig_pose_write.ROTATION_PATH.get(pb.rotation_mode, "rotation_euler")
            pb.keyframe_insert(data_path=dp, frame=fr)
            if bname == hips_bn:
                pb.keyframe_insert(data_path="location", frame=fr)

    if view_layer is not None:
        view_layer.update()

    return {
        "armature": arm_obj.name,
        "bones_applied": bones_applied,
        "mapped_roles": sorted(active_roles.keys()),
        "hands_posed": hands_applied,
        "ik_switches_toggled": ik_switches_toggled,
        "ground_gap_mm": ground_gap_mm,
        "hip_scale": round(float(hip_scale), 4),
        "rom_clamped_bones": rom_clamped_bones,
        "collision_pushes": collision_info["pushes"],
        "remaining_collisions": collision_info["remaining_collisions"],
        "max_penetration_mm": collision_info["max_penetration_mm"],
        "constraints_installed": constraints_installed,
    }


def apply_starter_pose_to_scene(
    scene,
    arm_obj,
    pose_id: str,
    *,
    partner_armature=None,
    blend_factor: float = 1.0,
    mirror: bool = False,
    pose_scope: str = "FULL",
    bone_filter: list[str] | None = None,
    apply_hands: bool = True,
    lock_ground: bool = True,
    ground_z: float = 0.0,
    position_partner: bool = True,
    enforce_limits: bool = True,
    avoid_collisions: bool = True,
    install_constraints: bool = True,
    keyframe: bool = False,
    view_layer=None,
) -> dict[str, Any]:
    """Apply any single or duo starter pose onto ``arm_obj`` (and optional ``partner_armature``) with full runtime guards."""
    from .pose_bank_data import get_starter_pose
    from .pose_bank_guards import (
        clamp_armature_pose_rom,
        install_pose_rom_constraints,
        resolve_armature_collisions,
        set_rom_constraints_muted,
    )

    spec = get_starter_pose(pose_id) or {}
    solved = solve_starter_pose(pose_id, mirror=mirror)
    bfilt = set(bone_filter or ()) or None

    def _mirrored_exempt(raw_ex):
        ex = tuple(raw_ex or ())
        if not mirror or not ex:
            return ex
        sw = lambda t: (t[:-2] + ("_r" if t.endswith("_l") else "_l")) if t.endswith(("_l", "_r")) else t
        return tuple((sw(a), sw(b)) for a, b in ex)

    if not solved["is_duo"]:
        rec = _apply_single_solved_to_armature(
            scene, arm_obj, solved, blend_factor=blend_factor, pose_scope=pose_scope,
            bone_filter=bfilt, apply_hands=apply_hands, lock_ground=lock_ground,
            ground_z=ground_z, enforce_limits=enforce_limits, avoid_collisions=avoid_collisions,
            install_constraints=install_constraints, exempt_pairs=_mirrored_exempt(spec.get("exempt")),
            keyframe=keyframe, view_layer=view_layer,
        )
        return {
            "pose_id": solved["pose_id"],
            "title": solved["title"],
            "category": solved["category"],
            "is_duo": False,
            "mirror": bool(mirror),
            "blend_factor": float(blend_factor),
            "prompt_description": solved["prompt_description"],
            "quality": solved["quality"],
            **rec,
        }

    # Duo pose: apply Actor A & Actor B, then run cross-actor mesh collision resolution & ROM locking!
    ex_a = _mirrored_exempt((spec.get("actor_a") or {}).get("exempt"))
    ex_b = _mirrored_exempt((spec.get("actor_b") or {}).get("exempt"))
    rec_a = _apply_single_solved_to_armature(
        scene, arm_obj, solved["actor_a"], blend_factor=blend_factor, pose_scope=pose_scope,
        bone_filter=bfilt, apply_hands=apply_hands, lock_ground=lock_ground,
        ground_z=ground_z, enforce_limits=enforce_limits, avoid_collisions=avoid_collisions,
        install_constraints=install_constraints, exempt_pairs=ex_a,
        keyframe=False, view_layer=view_layer,
    )
    rec_b = None
    duo_guard = {"pushes": 0, "partner_shifted_mm": 0.0, "remaining_collisions": 0, "max_penetration_mm": 0.0}
    if partner_armature is not None and partner_armature != arm_obj:
        roles_a, fwd_a = resolve_armature_roles(arm_obj)
        roles_b, fwd_b = resolve_armature_roles(partner_armature)
        if position_partner:
            scale_avg = 0.5 * (
                _measure_target_hip_height(arm_obj, roles_a)
                + _measure_target_hip_height(partner_armature, roles_b)
            ) / CANONICAL_HIP_HEIGHT_M
            fwd_a_w = (arm_obj.matrix_world.to_3x3().normalized() @ fwd_a).normalized()
            r_face_a = _facing_rot_z(fwd_a_w)
            off_w = r_face_a @ (Vector(solved["partner_offset"]) * scale_avg)
            partner_armature.location = arm_obj.matrix_world.translation + off_w
            yaw_a = math.atan2(float(fwd_a_w.x), float(-fwd_a_w.y))
            yaw_b_rest = math.atan2(float(fwd_b.x), float(-fwd_b.y))
            target_z = yaw_a + math.radians(float(solved["partner_yaw_deg"])) - yaw_b_rest
            e = partner_armature.rotation_euler.copy()
            e.z = target_z
            partner_armature.rotation_euler = e
            if view_layer is not None:
                view_layer.update()
        rec_b = _apply_single_solved_to_armature(
            scene, partner_armature, solved["actor_b"], blend_factor=blend_factor, pose_scope=pose_scope,
            bone_filter=bfilt, apply_hands=apply_hands, lock_ground=lock_ground,
            ground_z=ground_z, enforce_limits=enforce_limits, avoid_collisions=avoid_collisions,
            install_constraints=install_constraints, exempt_pairs=ex_b,
            keyframe=False, view_layer=view_layer,
        )
        # Cross-actor Actor A <-> Actor B mesh-calibrated collision resolution!
        if avoid_collisions:
            set_rom_constraints_muted(arm_obj, True)
            set_rom_constraints_muted(partner_armature, True)
            try:
                duo_guard = resolve_armature_collisions(
                    scene, arm_obj, roles_a,
                    partner_armature=partner_armature, partner_roles=roles_b,
                    exempt_pairs=ex_a, shared_hand_link=solved.get("shared_hand_link"),
                    pose_scope=pose_scope, bone_filter=bfilt, view_layer=view_layer,
                )
                if enforce_limits and duo_guard["pushes"] > 0:
                    clamp_armature_pose_rom(arm_obj, roles_a, pose_scope=pose_scope, bone_filter=bfilt, view_layer=view_layer)
                    clamp_armature_pose_rom(partner_armature, roles_b, pose_scope=pose_scope, bone_filter=bfilt, view_layer=view_layer)
                if lock_ground:
                    sup_a = str(solved["actor_a"].get("support_mode") or "GROUND_FEET")
                    sup_b = str(solved["actor_b"].get("support_mode") or "GROUND_FEET")
                    rec_a["ground_gap_mm"] = _lock_armature_ground(scene, arm_obj, roles_a, sup_a, ground_z, float(blend_factor), view_layer=view_layer)
                    rec_b["ground_gap_mm"] = _lock_armature_ground(scene, partner_armature, roles_b, sup_b, ground_z, float(blend_factor), view_layer=view_layer)
            finally:
                set_rom_constraints_muted(arm_obj, False)
                set_rom_constraints_muted(partner_armature, False)
            if install_constraints:
                install_pose_rom_constraints(arm_obj, roles_a)
                install_pose_rom_constraints(partner_armature, roles_b)

    if keyframe:
        fr = int(scene.frame_current)
        for cur_arm in ([arm_obj] + ([partner_armature] if (partner_armature is not None and partner_armature != arm_obj) else [])):
            cur_roles, _ = resolve_armature_roles(cur_arm)
            cur_hips = cur_roles.get("Hips")
            for bname in cur_roles.values():
                pb = cur_arm.pose.bones.get(bname)
                if pb is None:
                    continue
                dp = rig_pose_write.ROTATION_PATH.get(pb.rotation_mode, "rotation_euler")
                pb.keyframe_insert(data_path=dp, frame=fr)
                if bname == cur_hips:
                    pb.keyframe_insert(data_path="location", frame=fr)

    return {
        "pose_id": solved["pose_id"],
        "title": solved["title"],
        "category": "DUO",
        "is_duo": True,
        "mirror": bool(mirror),
        "blend_factor": float(blend_factor),
        "prompt_description": solved["prompt_description"],
        "quality": solved["quality"],
        "actor_a": rec_a,
        "actor_b": rec_b,
        "collision_pushes": rec_a["collision_pushes"] + (rec_b["collision_pushes"] if rec_b else 0) + duo_guard["pushes"],
        "partner_shifted_mm": duo_guard["partner_shifted_mm"],
        "remaining_collisions": duo_guard["remaining_collisions"],
        "max_penetration_mm": duo_guard["max_penetration_mm"],
        "constraints_installed": rec_a["constraints_installed"] + (rec_b["constraints_installed"] if rec_b else 0),
        "bones_applied": rec_a["bones_applied"] + (rec_b["bones_applied"] if rec_b else 0),
        "armature": arm_obj.name,
        "partner_armature": partner_armature.name if partner_armature is not None else "",
    }


def inspect_armature_pose_quality(
    scene,
    arm_obj,
    *,
    partner_armature=None,
    ground_z: float = 0.0,
    view_layer=None,
) -> dict[str, Any]:
    """Read-only biomechanical quality audit on any posed armature (CoM balance, ROM bends, mesh collisions, constraints, ground gap)."""
    from .ops import compute_com_and_support
    from .pose_bank_guards import audit_armature_collisions, audit_armature_rom, count_pose_rom_constraints

    if view_layer is not None:
        view_layer.update()
    com_info = compute_com_and_support(scene, arm_obj, create_overlay_objects=False)
    roles, _fwd = resolve_armature_roles(arm_obj)
    partner_roles = resolve_armature_roles(partner_armature)[0] if (partner_armature is not None and partner_armature != arm_obj) else None
    mw = arm_obj.matrix_world

    # Measure elbow & knee angles AND run signed canonical ROM audit (catches backward knees/elbows & owl necks!)
    joint_angles_deg: dict[str, float] = {}
    rom_issues: list[str] = audit_armature_rom(arm_obj, roles, view_layer=view_layer)
    for label, p_role, c_role, max_deg in (
        ("left_elbow", "LeftUpperArm", "LeftLowerArm", 156.0),
        ("right_elbow", "RightUpperArm", "RightLowerArm", 156.0),
        ("left_knee", "LeftUpperLeg", "LeftLowerLeg", 152.0),
        ("right_knee", "RightUpperLeg", "RightLowerLeg", 152.0),
    ):
        bp, bc = roles.get(p_role), roles.get(c_role)
        if not (bp and bc and bp in arm_obj.pose.bones and bc in arm_obj.pose.bones):
            continue
        pbp, pbc = arm_obj.pose.bones[bp], arm_obj.pose.bones[bc]
        vp = (mw @ pbp.tail) - (mw @ pbp.head)
        vc = (mw @ pbc.tail) - (mw @ pbc.head)
        if vp.length > 1e-4 and vc.length > 1e-4:
            ang = round(math.degrees(vp.angle(vc)), 1)
            joint_angles_deg[label] = ang
            if ang > max_deg:
                tag = f"{label}={ang}deg>{max_deg}deg"
                if not any(label.split("_")[1] in x for x in rom_issues):
                    rom_issues.append(tag)

    low_z = _evaluated_lowest_mesh_z(scene, arm_obj, view_layer=view_layer)
    if low_z is None:
        low_z = float(com_info["ground_z"])
    ground_gap_mm = round((low_z - float(ground_z)) * 1000.0, 2)

    col_audit = audit_armature_collisions(
        scene, arm_obj, roles,
        partner_armature=partner_armature, partner_roles=partner_roles,
        view_layer=view_layer,
    )

    return {
        "armature": arm_obj.name,
        "mapped_role_count": len(roles),
        "is_balanced": bool(com_info["is_balanced"]),
        "balance_margin_m": com_info["balance_margin_m"],
        "com_world": com_info["com_world"],
        "ground_gap_mm": ground_gap_mm,
        "joint_angles_deg": joint_angles_deg,
        "rom_issues": rom_issues,
        "rom_clean": len(rom_issues) == 0,
        "self_collision_count": col_audit["self_collision_count"],
        "mesh_penetration_count": col_audit["mesh_penetration_count"],
        "duo_collision_count": col_audit["duo_collision_count"],
        "total_collision_count": col_audit["total_collision_count"],
        "max_penetration_mm": col_audit["max_penetration_mm"],
        "collisions": col_audit["collisions"],
        "constraints_installed": count_pose_rom_constraints(arm_obj),
    }
