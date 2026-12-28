# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 ChannelBag Slotted Action read/write, role resolution & raw-action integrity hashing."""

from __future__ import annotations

import hashlib
import json
import math

import numpy as np

from ..._shared.fcurve_io import ensure_channelbag, ensure_fcurve, iter_fcurves
from ..solve.quat import ensure_continuity, q_conj, q_from_matrix, q_mul, q_normalize, q_to_matrix

# Map camelCase canonical MoCap roles -> PascalCase skeleton_roles names used by Angelo retarget.py
CAMEL_TO_SKELETON_ROLE = {
    "hips": "Hips",
    "spine": "Spine",
    "spine1": "Spine1",
    "chest": "Chest",
    "upperChest": "UpperChest",
    "neck": "Neck",
    "head": "Head",
    "leftShoulder": "LeftShoulder",
    "leftUpperArm": "LeftUpperArm",
    "leftLowerArm": "LeftLowerArm",
    "leftHand": "LeftHand",
    "rightShoulder": "RightShoulder",
    "rightUpperArm": "RightUpperArm",
    "rightLowerArm": "RightLowerArm",
    "rightHand": "RightHand",
    "leftUpperLeg": "LeftUpperLeg",
    "leftLowerLeg": "LeftLowerLeg",
    "leftFoot": "LeftFoot",
    "leftToes": "LeftToes",
    "rightUpperLeg": "RightUpperLeg",
    "rightLowerLeg": "RightLowerLeg",
    "rightFoot": "RightFoot",
    "rightToes": "RightToes",
}
for _s_lo, _s_hi in (("left", "Left"), ("right", "Right")):
    # VRM 1.0 thumb uses Metacarpal -> Proximal -> Distal (keep Intermediate alias for older clips).
    for _seg in ("Metacarpal", "Proximal", "Intermediate", "Distal"):
        CAMEL_TO_SKELETON_ROLE[f"{_s_lo}Thumb{_seg}"] = f"{_s_hi}Thumb{_seg}"
    for _f in ("Index", "Middle", "Ring", "Little"):
        for _seg in ("Proximal", "Intermediate", "Distal"):
            CAMEL_TO_SKELETON_ROLE[f"{_s_lo}{_f}{_seg}"] = f"{_s_hi}{_f}{_seg}"


def resolve_armature_role_map(arm_obj, *, notes: list[str] | None = None) -> dict[str, str]:
    """Return ``{camel_role: bone_name}`` for ANY armature (Rigify, Studio Donor, GNM Body, Mixamo, VRM, custom)."""
    mapping: dict[str, str] = {}
    if arm_obj is None or getattr(arm_obj, "type", None) != "ARMATURE":
        return mapping

    # 1. Angelo's geometric role mapper (game_rig.role_map returns a 3-tuple: (roles, mapping, facts))!
    try:
        from ....game_rig import role_map
        from ....skeleton_facts import FactsError
        roles, _role_mapping, _facts = role_map(arm_obj)
        rev = {v: k for k, v in CAMEL_TO_SKELETON_ROLE.items()}
        for s_role, bname in (roles or {}).items():
            if bname in arm_obj.data.bones:
                camel = rev.get(s_role) or (s_role[0].lower() + s_role[1:] if s_role else s_role)
                mapping[camel] = bname
    except ImportError:
        pass
    except FactsError as exc:
        if notes is not None:
            notes.append(f"role_map_facts_skipped:{exc}")

    # 2. Check VRM humanoid config if present
    vrm_cfg = getattr(arm_obj.data, "angelo_vrm", None)
    if vrm_cfg is not None and hasattr(vrm_cfg, "humanoid"):
        for camel in CAMEL_TO_SKELETON_ROLE:
            if camel in mapping:
                continue
            bn = getattr(vrm_cfg.humanoid, camel, "")
            if bn and bn in arm_obj.data.bones:
                mapping[camel] = bn

    # 3. Direct / fuzzy bone-name fallback for simple custom/test/GNM armatures (never match twist helpers!)
    bone_names = [b for b in arm_obj.data.bones.keys() if "twist" not in b.lower()]
    lower_lookup = {b.lower(): b for b in bone_names}
    aliases = {
        "hips": ("hips", "pelvis", "root", "hip", "mixamorig:hips"),
        "spine": ("spine", "spine_1", "spine.001", "spine_01"),
        "chest": ("chest", "spine_2", "spine.002", "spine_02", "spine2"),
        "upperChest": ("upperchest", "spine_3", "spine.003", "spine_03"),
        "neck": ("neck",),
        "head": ("head",),
        "leftShoulder": ("shoulder.l", "leftshoulder", "left_shoulder", "clavicle.l"),
        "leftUpperArm": ("upper_arm.l", "leftupperarm", "left_arm", "upperarm_l", "arm.l", "l_upperarm"),
        "leftLowerArm": ("forearm.l", "leftlowerarm", "left_elbow", "lowerarm_l", "l_forearm"),
        "leftHand": ("hand.l", "lefthand", "left_hand", "hand_l", "l_hand"),
        "rightShoulder": ("shoulder.r", "rightshoulder", "right_shoulder", "clavicle.r"),
        "rightUpperArm": ("upper_arm.r", "rightupperarm", "right_arm", "upperarm_r", "arm.r", "r_upperarm"),
        "rightLowerArm": ("forearm.r", "rightlowerarm", "right_elbow", "lowerarm_r", "r_forearm"),
        "rightHand": ("hand.r", "righthand", "right_hand", "hand_r", "r_hand"),
        "leftUpperLeg": ("thigh.l", "leftupperleg", "left_leg", "thigh_l", "upleg.l", "l_thigh"),
        "leftLowerLeg": ("shin.l", "leftlowerleg", "left_knee", "calf_l", "l_shin"),
        "leftFoot": ("foot.l", "leftfoot", "left_foot", "foot_l", "l_foot"),
        "leftToes": ("toe.l", "lefttoes", "left_toe_base", "ball_l", "toes.l"),
        "rightUpperLeg": ("thigh.r", "rightupperleg", "right_leg", "thigh_r", "upleg.r", "r_thigh"),
        "rightLowerLeg": ("shin.r", "rightlowerleg", "right_knee", "calf_r", "r_shin"),
        "rightFoot": ("foot.r", "rightfoot", "right_foot", "foot_r", "r_foot"),
        "rightToes": ("toe.r", "righttoes", "right_toe_base", "ball_r", "toes.r"),
    }
    for camel, cands in aliases.items():
        if camel in mapping:
            continue
        for cand in cands:
            if cand in lower_lookup:
                mapping[camel] = lower_lookup[cand]
                break
        if camel not in mapping:
            for b in bone_names:
                bl = b.lower()
                if camel.lower() in bl:
                    mapping[camel] = b
                    break
    return mapping


def hash_action_fcurves(arm_obj) -> str:
    """Deterministic SHA-256 digest of all F-curve coordinates on ``arm_obj``'s active Action."""
    h = hashlib.sha256()
    fcs = sorted(iter_fcurves(arm_obj), key=lambda f: (f.data_path, int(f.array_index)))
    for fc in fcs:
        h.update(fc.data_path.encode("utf-8"))
        h.update(f":{int(fc.array_index)}:".encode("ascii"))
        n = len(fc.keyframe_points)
        if n:
            buf = np.empty(n * 2, dtype=np.float64)
            fc.keyframe_points.foreach_get("co", buf)
            h.update(np.round(buf, 6).tobytes())
    return h.hexdigest()


def duplicate_action_safely(arm_obj, *, suffix: str = "_Clean"):
    """Clone ``arm_obj``'s active Action so raw mocap remains intact; binds matching OBJECT slot explicitly."""
    ad = getattr(arm_obj, "animation_data", None)
    if ad is None or ad.action is None:
        return None
    raw_action = ad.action
    raw_action.use_fake_user = True
    orig_slot_id = getattr(getattr(ad, "action_slot", None), "identifier", None)
    new_act = raw_action.copy()
    new_act.name = f"{raw_action.name}{suffix}"
    ad.action = new_act
    # Explicitly bind matching OBJECT slot on the duplicated action
    slot = new_act.slots.get(orig_slot_id) if orig_slot_id else None
    if slot is None:
        slot = next((s for s in new_act.slots if getattr(s, "target_id_type", "OBJECT") == "OBJECT"), None)
    if slot is None:
        slot = new_act.slots.new(id_type="OBJECT", name=arm_obj.name)
    ad.action_slot = slot
    arm_obj["angelo_mocap_raw_action"] = raw_action.name
    return new_act


def write_fcurve_bulk(
    owner,
    data_path: str,
    index: int,
    frames: np.ndarray,
    values: np.ndarray,
    *,
    action_name: str | None = None,
    breakdown_frames=None,
):
    """Write ``(frames, values)`` into a Blender 5.3 ChannelBag F-Curve using bulk ``foreach_set``.

    If ``breakdown_frames`` is provided (boolean mask of length N or set/iterable of integer frame indices),
    matching keyframes are marked ``kp.type = 'BREAKDOWN'`` so artists can distinguish gap-held/interpolated keys.
    """
    fc = ensure_fcurve(owner, data_path, index=index, action_name=action_name)
    fr = np.asarray(frames, dtype=np.float64).ravel()
    va = np.asarray(values, dtype=np.float64).ravel()
    n = min(len(fr), len(va))
    if len(fc.keyframe_points):
        fc.keyframe_points.clear()
    if n <= 0:
        fc.update()
        return fc
    order = np.argsort(fr[:n])
    co = np.empty(n * 2, dtype=np.float64)
    co[0::2] = fr[order]
    co[1::2] = va[order]
    fc.keyframe_points.add(n)
    fc.keyframe_points.foreach_set("co", co)
    if breakdown_frames is not None:
        if isinstance(breakdown_frames, np.ndarray) and breakdown_frames.dtype == bool and len(breakdown_frames) >= n:
            bm = breakdown_frames[:n][order]
            for ki in np.flatnonzero(bm):
                fc.keyframe_points[int(ki)].type = "BREAKDOWN"
        else:
            bset = {int(round(float(x))) for x in breakdown_frames}
            if bset:
                fr_ord = fr[order]
                for ki in range(n):
                    if int(round(float(fr_ord[ki]))) in bset:
                        fc.keyframe_points[ki].type = "BREAKDOWN"
    fc.update()
    return fc


def read_armature_action_clip(
    scene,
    arm_obj,
    *,
    frame_start: int | None = None,
    frame_end: int | None = None,
) -> dict:
    """Sample pose-bone local quaternions (wxyz), bone world positions & root location over a frame range."""
    role_map = resolve_armature_role_map(arm_obj)
    fcs = iter_fcurves(arm_obj)
    if frame_start is None or frame_end is None:
        all_f = []
        for fc in fcs:
            for kp in fc.keyframe_points:
                all_f.append(int(round(kp.co[0])))
        if all_f:
            f0 = min(all_f) if frame_start is None else int(frame_start)
            f1 = max(all_f) if frame_end is None else int(frame_end)
        else:
            f0 = int(scene.frame_start) if frame_start is None else int(frame_start)
            f1 = int(scene.frame_end) if frame_end is None else int(frame_end)
    else:
        f0, f1 = int(frame_start), int(frame_end)
    if f1 < f0:
        f0, f1 = f1, f0
    frames = np.arange(f0, f1 + 1, dtype=np.float64)
    n = len(frames)

    bones = [pb.name for pb in arm_obj.pose.bones]
    quats = {bn: np.tile(np.array((1.0, 0.0, 0.0, 0.0), dtype=np.float64), (n, 1)) for bn in bones}
    arm_pose_quats = {bn: np.tile(np.array((1.0, 0.0, 0.0, 0.0), dtype=np.float64), (n, 1)) for bn in bones}
    locs = {bn: np.zeros((n, 3), dtype=np.float64) for bn in bones}
    world_heads = {bn: np.zeros((n, 3), dtype=np.float64) for bn in bones}
    world_tails = {bn: np.zeros((n, 3), dtype=np.float64) for bn in bones}

    orig_frame = scene.frame_current
    try:
        for idx, fr in enumerate(frames):
            scene.frame_set(int(round(fr)))
            mw = arm_obj.matrix_world
            for pb in arm_obj.pose.bones:
                if pb.rotation_mode == "QUATERNION":
                    q = pb.rotation_quaternion
                else:
                    q = pb.rotation_euler.to_quaternion()
                quats[pb.name][idx] = (float(q.w), float(q.x), float(q.y), float(q.z))
                qa = pb.matrix.to_quaternion()
                arm_pose_quats[pb.name][idx] = (float(qa.w), float(qa.x), float(qa.y), float(qa.z))
                locs[pb.name][idx] = (float(pb.location.x), float(pb.location.y), float(pb.location.z))
                wh = mw @ pb.head
                wt = mw @ pb.tail
                world_heads[pb.name][idx] = (float(wh.x), float(wh.y), float(wh.z))
                world_tails[pb.name][idx] = (float(wt.x), float(wt.y), float(wt.z))
    finally:
        scene.frame_set(orig_frame)

    for bn in bones:
        quats[bn] = ensure_continuity(quats[bn])
        arm_pose_quats[bn] = ensure_continuity(arm_pose_quats[bn])

    return {
        "frames": frames,
        "frame_start": f0,
        "frame_end": f1,
        "fps": float(scene.render.fps) / max(1e-6, float(scene.render.fps_base)),
        "role_map": role_map,
        "bones": bones,
        "quats": quats,
        "arm_pose_quats": arm_pose_quats,
        "locs": locs,
        "world_heads": world_heads,
        "world_tails": world_tails,
    }


def write_armature_action_clip(
    arm_obj,
    frames: np.ndarray,
    quats: dict[str, np.ndarray],
    locs: dict[str, np.ndarray] | None = None,
    *,
    action_name: str | None = None,
    create_new_action: bool = False,
    breakdown_frames=None,
):
    """Write bone quaternion & optional location trajectories to Blender 5.3 ChannelBag Action."""
    import bpy

    if create_new_action:
        ad = arm_obj.animation_data or arm_obj.animation_data_create()
        act = bpy.data.actions.new(name=action_name or f"{arm_obj.name}_MoCap")
        ad.action = act
        slot = act.slots.new(id_type="OBJECT", name=arm_obj.name)
        ad.action_slot = slot
    else:
        act, _slot, _bag = ensure_channelbag(arm_obj, action_name=action_name)

    # Never overwrite rotation mode or keyframes on bones driven by rotation drivers (e.g. GNM twist helpers!)
    driven_rot: set[str] = set()
    ad_cur = getattr(arm_obj, "animation_data", None)
    if ad_cur is not None and getattr(ad_cur, "drivers", None):
        for drv_fc in ad_cur.drivers:
            dp_d = str(getattr(drv_fc, "data_path", "") or "")
            if dp_d.startswith('pose.bones["') and '"].rotation_' in dp_d:
                driven_rot.add(dp_d.split('"', 2)[1])

    fr = np.asarray(frames, dtype=np.float64)
    for bname, q_arr in quats.items():
        if bname in driven_rot:
            continue
        pb = arm_obj.pose.bones.get(bname)
        if pb is None:
            continue
        pb.rotation_mode = "QUATERNION"
        qc = ensure_continuity(q_arr)
        dp = f'pose.bones["{bname}"].rotation_quaternion'
        bf = breakdown_frames.get(bname) if isinstance(breakdown_frames, dict) else breakdown_frames
        for idx in range(4):
            write_fcurve_bulk(arm_obj, dp, idx, fr, qc[:, idx], action_name=act.name, breakdown_frames=bf)

    if locs:
        for bname, loc_arr in locs.items():
            if bname not in arm_obj.pose.bones:
                continue
            la = np.asarray(loc_arr, dtype=np.float64)
            dp = f'pose.bones["{bname}"].location'
            bf = breakdown_frames.get(bname) if isinstance(breakdown_frames, dict) else breakdown_frames
            for idx in range(3):
                write_fcurve_bulk(arm_obj, dp, idx, fr, la[:, idx], action_name=act.name, breakdown_frames=bf)
    return act


def world_delta_to_pose_bone_local_quat(pose_bone, delta_world_wxyz: np.ndarray, arm_matrix_world=None) -> np.ndarray:
    """Convert an armature-space rotation delta ``(w, x, y, z)`` into ``pose_bone``'s local rest basis."""
    rest_q = pose_bone.bone.matrix_local.to_quaternion()
    rest_wxyz = np.array((float(rest_q.w), float(rest_q.x), float(rest_q.y), float(rest_q.z)), dtype=np.float64)
    return q_normalize(q_mul(q_mul(q_conj(rest_wxyz), np.asarray(delta_world_wxyz, dtype=np.float64)), rest_wxyz))


def pose_bone_local_quat_to_armature_delta(pose_bone, local_wxyz: np.ndarray) -> np.ndarray:
    """Inverse of ``world_delta_to_pose_bone_local_quat``: convert PoseBone-local quat to armature-space delta."""
    rest_q = pose_bone.bone.matrix_local.to_quaternion()
    rest_wxyz = np.array((float(rest_q.w), float(rest_q.x), float(rest_q.y), float(rest_q.z)), dtype=np.float64)
    arr = np.asarray(local_wxyz, dtype=np.float64)
    return q_normalize(q_mul(q_mul(rest_wxyz, arr), q_conj(rest_wxyz)))


def apply_armature_delta_in_animated_pose(
    q_pose_arm: np.ndarray,
    q_local_cur: np.ndarray,
    dq_arm: np.ndarray,
) -> np.ndarray:
    """Apply an armature-space delta ``dq_arm`` to an animated PoseBone whose evaluated armature orientation is ``q_pose_arm``.

    Since ``q_pose_arm = q_basis * q_local_cur``, ``q_basis = q_pose_arm * conj(q_local_cur)`` captures
    all animated ancestor rotations (hips, spine, upper limb, etc.). Setting
    ``q_local_new = conj(q_basis) * dq_arm * q_basis * q_local_cur`` produces exact ``dq_arm * q_pose_arm``.
    """
    qp = q_normalize(np.asarray(q_pose_arm, dtype=np.float64))
    ql = q_normalize(np.asarray(q_local_cur, dtype=np.float64))
    dq = q_normalize(np.asarray(dq_arm, dtype=np.float64))
    q_basis = q_normalize(q_mul(qp, q_conj(ql)))
    dq_local = q_normalize(q_mul(q_mul(q_conj(q_basis), dq), q_basis))
    return q_normalize(q_mul(dq_local, ql))


def write_face_shape_keys_clip(face_obj, frames: np.ndarray, face_frames: list[dict[str, float]], *, action_name: str | None = None):
    """Write recorded ARKit 52 / OpenXR 68 facial blendshapes to ``face_obj.data.shape_keys`` ChannelBag."""
    if face_obj is None or getattr(face_obj, "type", None) != "MESH":
        return 0
    sk = getattr(face_obj.data, "shape_keys", None)
    if sk is None or not face_frames:
        return 0
    key_blocks = sk.key_blocks
    # Collect all shape names appearing in face_frames
    all_names = sorted({k for row in face_frames for k in (row or {}).keys()})
    fr = np.asarray(frames, dtype=np.float64)
    n = min(len(fr), len(face_frames))
    written = 0
    for sname in all_names:
        kb = key_blocks.get(sname)
        if kb is None:
            continue
        vals = np.array([float((face_frames[i] or {}).get(sname, 0.0)) for i in range(n)], dtype=np.float64)
        write_fcurve_bulk(sk, f'key_blocks["{kb.name}"].value', 0, fr[:n], vals, action_name=action_name)
        written += 1
    return written
