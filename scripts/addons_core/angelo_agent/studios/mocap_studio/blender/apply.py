# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 ChannelBag Slotted Action read/write, role resolution & raw-action integrity hashing."""

from __future__ import annotations

import hashlib
import json
import math
import re
import uuid

import numpy as np

from ..._shared.fcurve_io import ensure_channelbag, ensure_fcurve, iter_fcurves
from ..solve.quat import ensure_continuity, q_conj, q_from_matrix, q_mul, q_normalize, q_to_matrix

_RE_KEY_BLOCK_VAL = re.compile(r'^key_blocks\["((?:[^"\\]|\\.)*)"\]\.value$')
_RE_CTRL_PROP = re.compile(r'^\["((?:[^"\\]|\\.)*)"\]$')
_RE_POSE_BONE_ROT = re.compile(r'^pose\.bones\["((?:[^"\\]|\\.)*)"\]\.rotation_(quaternion|euler)$')


def _escape_rna(name: str) -> str:
    try:
        import bpy
        return bpy.utils.escape_identifier(str(name))
    except Exception:
        return str(name).replace("\\", "\\\\").replace('"', '\\"')


def _unescape_rna(raw: str) -> str:
    return re.sub(r"\\(.)", r"\1", str(raw))


def _ensure_action_uid(action) -> str:
    uid = str(action.get("angelo_face_take_uid", "") or "")
    if not uid:
        uid = uuid.uuid4().hex[:12]
        action["angelo_face_take_uid"] = uid
    return uid


def _find_action_by_name_or_uid(name: str | None, uid: str | None = None):
    import bpy
    if name:
        act = bpy.data.actions.get(str(name))
        if act is not None:
            return act
    if uid:
        for act in bpy.data.actions:
            if str(act.get("angelo_face_take_uid", "") or "") == str(uid):
                return act
    return None


def _bind_matching_slot(owner, action, preferred_slot_id: str | None, id_type: str):
    ad = owner.animation_data or owner.animation_data_create()
    ad.action = action
    slot = action.slots.get(preferred_slot_id) if preferred_slot_id else None
    if slot is None:
        slot = next((s for s in action.slots if getattr(s, "target_id_type", id_type) == id_type), None)
    if slot is None:
        slot = action.slots.new(id_type=id_type, name=owner.name)
    ad.action_slot = slot
    return slot


def _owner_bottom_fcurves(owner):
    """Return F-Curves on ``owner``'s bottom/active Action slot (single-layer consistent)."""
    from .... import anim_channels
    ad = getattr(owner, "animation_data", None)
    action = getattr(ad, "action", None) if ad is not None else None
    slot = getattr(ad, "action_slot", None) if ad is not None else None
    if action is None or slot is None:
        return ()
    bag = anim_channels.bottom_channelbag(owner, ensure=False, slot=slot)
    if bag is not None:
        return tuple(bag.fcurves)
    return iter_fcurves(owner)


def _preflight_owner_editable(owner, label: str, *, allow_sampled: bool = False, check_fcurves=None) -> None:
    """Validate that ``owner``'s Action can be safely mutated (local, non-overridden, single-layer, no modifiers)."""
    from .... import anim_channels
    if getattr(owner, "library", None) is not None or getattr(owner, "override_library", None) is not None:
        raise ValueError(f"{label} '{owner.name}' is linked or library-overridden; make it local first.")
    ad = getattr(owner, "animation_data", None)
    if ad is None:
        return
    if getattr(ad, "use_tweak_mode", False):
        raise ValueError(f"{label} '{owner.name}' is in NLA tweak mode; exit NLA tweak mode first.")
    action = getattr(ad, "action", None)
    slot = getattr(ad, "action_slot", None)
    if action is None:
        return
    if not anim_channels.action_editable(action):
        raise ValueError(f"Action '{action.name}' on {label} '{owner.name}' is linked or overridden; make it local first.")
    reason = anim_channels.layered_refusal(action, slot, owner=owner)
    if reason == anim_channels.SILENT:
        raise ValueError(
            f"Action '{action.name}' bottom layer is muted or zero-influence; unmute or raise its influence first."
        )
    if reason is not None:
        raise ValueError(
            f"Action '{action.name}' plays from multiple layers ({reason}); merge layers first before stabilizing."
        )
    if not allow_sampled:
        fcs = check_fcurves if check_fcurves is not None else _owner_bottom_fcurves(owner)
        for fc in fcs:
            if len(getattr(fc, "sampled_points", ())) and not len(fc.keyframe_points):
                raise ValueError(
                    f"Action '{action.name}' has a curve baked to samples ({fc.data_path}); convert Samples to Keys first."
                )
            active_mods = [m for m in getattr(fc, "modifiers", ()) if not getattr(m, "mute", False)]
            if active_mods:
                raise ValueError(
                    f"Curve '{fc.data_path}' on '{action.name}' has active F-Curve modifier(s); bake or mute them first."
                )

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
    preserve_outside_range: bool = False,
    interpolation: str | None = None,
):
    """Write ``(frames, values)`` into a Blender 5.3 ChannelBag F-Curve using bulk ``foreach_set``.

    When ``preserve_outside_range=True``, existing keyframes strictly outside ``[min(frames), max(frames)]``
    are preserved intact (including handles, handle types, interpolation, easing, and keyframe type).
    """
    fc = ensure_fcurve(owner, data_path, index=index, action_name=action_name)
    fr = np.asarray(frames, dtype=np.float64).ravel()
    va = np.asarray(values, dtype=np.float64).ravel()
    n = min(len(fr), len(va))

    if n <= 0:
        if not preserve_outside_range and len(fc.keyframe_points):
            fc.keyframe_points.clear()
            fc.update()
        return fc

    order = np.argsort(fr[:n])
    fr_ord = fr[:n][order]
    va_ord = va[:n][order]

    # Build breakdown frame mask for newly written keys
    new_types = ["KEYFRAME"] * n
    if breakdown_frames is not None:
        if isinstance(breakdown_frames, np.ndarray) and breakdown_frames.dtype == bool and len(breakdown_frames) >= n:
            bm = breakdown_frames[:n][order]
            for ki in np.flatnonzero(bm):
                new_types[int(ki)] = "BREAKDOWN"
        else:
            bset = {int(round(float(x))) for x in breakdown_frames}
            if bset:
                for ki in range(n):
                    if int(round(float(fr_ord[ki]))) in bset:
                        new_types[ki] = "BREAKDOWN"

    if preserve_outside_range and len(fc.keyframe_points) > 0:
        f_lo = float(fr_ord[0])
        f_hi = float(fr_ord[-1])
        kept_meta = []
        for kp in fc.keyframe_points:
            kf = float(kp.co[0])
            if f_lo - 1e-4 <= kf <= f_hi + 1e-4:
                continue
            kept_meta.append((
                kf,
                float(kp.co[1]),
                (float(kp.handle_left[0]), float(kp.handle_left[1])),
                (float(kp.handle_right[0]), float(kp.handle_right[1])),
                str(getattr(kp, "handle_left_type", "AUTO_CLAMPED")),
                str(getattr(kp, "handle_right_type", "AUTO_CLAMPED")),
                str(getattr(kp, "interpolation", "BEZIER")),
                str(getattr(kp, "type", "KEYFRAME")),
                str(getattr(kp, "easing", "AUTO")),
            ))
        if kept_meta:
            new_interp = str(interpolation or "LINEAR")
            merged = [(m[0], m[1], True, m) for m in kept_meta] + [
                (float(fr_ord[i]), float(va_ord[i]), False, new_types[i]) for i in range(n)
            ]
            merged.sort(key=lambda item: item[0])
            fc.keyframe_points.clear()
            fc.keyframe_points.add(len(merged))
            co_all = np.empty(len(merged) * 2, dtype=np.float64)
            for idx_m, item in enumerate(merged):
                co_all[2 * idx_m] = item[0]
                co_all[2 * idx_m + 1] = item[1]
            fc.keyframe_points.foreach_set("co", co_all)
            for idx_m, item in enumerate(merged):
                kp = fc.keyframe_points[idx_m]
                if item[2]:
                    m = item[3]
                    kp.interpolation = m[6]
                    kp.type = m[7]
                    try:
                        kp.easing = m[8]
                    except Exception:
                        pass
                    kp.handle_left_type = m[4]
                    kp.handle_right_type = m[5]
                    kp.handle_left = m[2]
                    kp.handle_right = m[3]
                else:
                    kp.interpolation = new_interp
                    if item[3] != "KEYFRAME":
                        kp.type = item[3]
            fc.update()
            return fc

    # Fast full-replace path
    if len(fc.keyframe_points):
        fc.keyframe_points.clear()
    co = np.empty(n * 2, dtype=np.float64)
    co[0::2] = fr_ord
    co[1::2] = va_ord
    fc.keyframe_points.add(n)
    fc.keyframe_points.foreach_set("co", co)
    if interpolation is not None:
        interp_code = {"CONSTANT": 0, "LINEAR": 1, "BEZIER": 2}.get(str(interpolation).upper())
        if interp_code is not None:
            try:
                fc.keyframe_points.foreach_set("interpolation", [interp_code] * n)
            except Exception:
                for kp in fc.keyframe_points:
                    kp.interpolation = str(interpolation).upper()
        else:
            for kp in fc.keyframe_points:
                kp.interpolation = str(interpolation).upper()
    if any(t != "KEYFRAME" for t in new_types):
        for ki, tname in enumerate(new_types):
            if tname != "KEYFRAME":
                fc.keyframe_points[ki].type = tname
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
        dp = f'pose.bones["{_escape_rna(bname)}"].rotation_quaternion'
        bf = breakdown_frames.get(bname) if isinstance(breakdown_frames, dict) else breakdown_frames
        for idx in range(4):
            write_fcurve_bulk(arm_obj, dp, idx, fr, qc[:, idx], action_name=act.name, breakdown_frames=bf)

    if locs:
        for bname, loc_arr in locs.items():
            if bname not in arm_obj.pose.bones:
                continue
            la = np.asarray(loc_arr, dtype=np.float64)
            dp = f'pose.bones["{_escape_rna(bname)}"].location'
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
        write_fcurve_bulk(sk, f'key_blocks["{_escape_rna(kb.name)}"].value', 0, fr[:n], vals, action_name=action_name)
        written += 1
    return written


def _resolve_face_anim_owner(mesh_obj):
    """Return ``(owner_id, id_type, target_mode, board_obj_or_None)`` for shape-key OR Face Control Board targets."""
    if mesh_obj is None:
        return None, None, "NONE", None
    # 1. Check if mesh_obj itself is a Face Expressions Control Board object
    if getattr(mesh_obj, "type", None) != "MESH":
        fcs_obj = _owner_bottom_fcurves(mesh_obj)
        if any(_RE_CTRL_PROP.match(str(getattr(fc, "data_path", "") or "")) for fc in fcs_obj):
            return mesh_obj, "OBJECT", "CONTROL_BOARD", mesh_obj
        return None, None, "NONE", None

    # 2. Check Angelo Face Control Board serving this mesh first when its board has animated capture props
    try:
        from .... import face_rig_blender as fb
        controls, _faces = fb.board_of(mesh_obj)
        if controls is not None and fb.serves(controls, mesh_obj):
            if any(_RE_CTRL_PROP.match(str(getattr(fc, "data_path", "") or "")) for fc in _owner_bottom_fcurves(controls)):
                return controls, "OBJECT", "CONTROL_BOARD", controls
    except Exception:
        pass

    # 3. Standard mesh Shape Keys
    sk = getattr(getattr(mesh_obj, "data", None), "shape_keys", None)
    if sk is not None and sk.key_blocks:
        return sk, "KEY", "SHAPE_KEYS", None
    return None, None, "NONE", None


def find_animated_face_meshes(scene, arm_obj=None, explicit_name: str | None = None) -> list:
    """Locate animated facial target mesh(es) (shape keys or Angelo Face Control Board)."""
    def _count_face_curves(obj) -> int:
        owner, _id_type, _mode, _board = _resolve_face_anim_owner(obj)
        if owner is None:
            return 0
        return len(_owner_bottom_fcurves(owner))

    if explicit_name:
        obj = scene.objects.get(str(explicit_name))
        if obj is None:
            return []
        owner, _id_type, _mode, _board = _resolve_face_anim_owner(obj)
        if owner is not None:
            return [obj]
        if obj.type == "MESH" and getattr(obj.data, "shape_keys", None) is not None:
            return [obj]
        return []

    if arm_obj is None:
        return []
    candidates = []
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        linked = obj.parent == arm_obj or any(
            m.type == "ARMATURE" and getattr(m, "object", None) == arm_obj for m in obj.modifiers
        )
        if not linked:
            continue
        cnt = _count_face_curves(obj)
        if cnt > 0:
            candidates.append((cnt, obj.name, obj))
    candidates.sort(key=lambda it: (-it[0], it[1]))
    return [it[2] for it in candidates]


def find_animated_face_mesh(scene, arm_obj=None, explicit_name: str | None = None):
    """Locate the primary MESH object with animated shape keys or Control Board."""
    found = find_animated_face_meshes(scene, arm_obj=arm_obj, explicit_name=explicit_name)
    return found[0] if found else None


def _get_stored_raw_action(mesh_obj, owner):
    """Return the immutable original raw Action for ``mesh_obj`` (if still present in ``bpy.data.actions``)."""
    raw_name = str(mesh_obj.get("angelo_face_raw_action", "") or "")
    raw_uid = str(mesh_obj.get("angelo_face_raw_action_uid", "") or "")
    act = _find_action_by_name_or_uid(raw_name, raw_uid)
    if act is not None:
        return act
    ad = getattr(owner, "animation_data", None)
    cur = getattr(ad, "action", None) if ad is not None else None
    if cur is not None and bool(cur.get("angelo_face_smoothed", False)):
        src_name = str(cur.get("angelo_face_source_action", "") or "")
        src_uid = str(cur.get("angelo_face_source_uid", "") or "")
        return _find_action_by_name_or_uid(src_name, src_uid)
    return None


def _get_stored_smooth_action(mesh_obj):
    sm_name = str(mesh_obj.get("angelo_face_smooth_action", "") or "")
    sm_uid = str(mesh_obj.get("angelo_face_smooth_action_uid", "") or "")
    return _find_action_by_name_or_uid(sm_name, sm_uid)


def inspect_face_smoothing_state(mesh_obj, arm_obj=None) -> dict:
    """Inspect non-destructive stabilization provenance on ``mesh_obj`` (read-only, zero mutations)."""
    owner, id_type, target_mode, _board = _resolve_face_anim_owner(mesh_obj)
    if owner is None:
        return {
            "face_mesh": mesh_obj.name if mesh_obj else "",
            "target_mode": "NONE",
            "has_animation": False,
            "active_action": None,
            "raw_action": None,
            "smooth_action": None,
            "is_stabilized": False,
            "can_revert": False,
            "can_toggle": False,
            "preset": None,
            "strength": None,
            "metrics": None,
        }
    ad = getattr(owner, "animation_data", None)
    cur = getattr(ad, "action", None) if ad is not None else None
    raw_act = _get_stored_raw_action(mesh_obj, owner)
    sm_act = _get_stored_smooth_action(mesh_obj)
    if cur is not None and bool(cur.get("angelo_face_smoothed", False)) and sm_act is None:
        sm_act = cur
    is_stab = bool(cur is not None and bool(cur.get("angelo_face_smoothed", False)))
    metrics = None
    if sm_act is not None and sm_act.get("angelo_face_metrics"):
        try:
            metrics = json.loads(str(sm_act.get("angelo_face_metrics")))
        except Exception:
            metrics = None
    return {
        "face_mesh": mesh_obj.name,
        "target_mode": target_mode,
        "has_animation": bool(cur is not None and len(_owner_bottom_fcurves(owner)) > 0),
        "active_action": cur.name if cur is not None else None,
        "raw_action": raw_act.name if raw_act is not None else None,
        "smooth_action": sm_act.name if sm_act is not None else None,
        "is_stabilized": is_stab,
        "can_revert": bool(raw_act is not None and (cur is None or cur != raw_act)),
        "can_toggle": bool(raw_act is not None and sm_act is not None and raw_act != sm_act),
        "preset": str(sm_act.get("angelo_face_preset", "") or "") or None if sm_act is not None else None,
        "strength": float(sm_act.get("angelo_face_strength", 1.0)) if sm_act is not None else None,
        "frames": json.loads(str(sm_act.get("angelo_face_frames"))) if (sm_act is not None and sm_act.get("angelo_face_frames")) else None,
        "metrics": metrics,
        "nla_only": bool(cur is None and ad is not None and len(getattr(ad, "nla_tracks", ())) > 0),
    }


def _resolve_linked_armature(mesh_obj, arm_obj=None):
    if arm_obj is not None and getattr(arm_obj, "type", None) == "ARMATURE":
        return arm_obj
    if mesh_obj is not None:
        if getattr(mesh_obj, "parent", None) is not None and mesh_obj.parent.type == "ARMATURE":
            return mesh_obj.parent
        for mod in getattr(mesh_obj, "modifiers", ()):
            if mod.type == "ARMATURE" and getattr(mod, "object", None) is not None:
                return mod.object
    return None


def revert_face_to_raw(mesh_obj, arm_obj=None) -> dict:
    """Restore the preserved original raw Action (and paired eye-bone Action/modes) without recomputing."""
    owner, id_type, target_mode, _board = _resolve_face_anim_owner(mesh_obj)
    if owner is None:
        return {"ok": False, "reverted": False, "error": f"'{mesh_obj.name}' has no facial animation owner."}
    raw_act = _get_stored_raw_action(mesh_obj, owner)
    if raw_act is None:
        return {"ok": False, "reverted": False, "error": f"No preserved raw facial Action found on '{mesh_obj.name}'."}

    raw_slot_id = str(mesh_obj.get("angelo_face_raw_slot_id", "") or "") or None
    _bind_matching_slot(owner, raw_act, raw_slot_id, id_type)

    arm_reverted = False
    eff_arm = _resolve_linked_armature(mesh_obj, arm_obj)
    if eff_arm is not None:
        arm_raw = _find_action_by_name_or_uid(
            str(mesh_obj.get("angelo_face_arm_raw_action", "") or ""),
            str(mesh_obj.get("angelo_face_arm_raw_action_uid", "") or ""),
        )
        if arm_raw is not None:
            arm_slot_id = str(mesh_obj.get("angelo_face_arm_raw_slot_id", "") or "") or None
            _bind_matching_slot(eff_arm, arm_raw, arm_slot_id, "OBJECT")
            arm_reverted = True
        modes_raw = str(mesh_obj.get("angelo_face_arm_eye_modes", "") or "")
        if modes_raw:
            try:
                for bname, rmode in json.loads(modes_raw).items():
                    pb = eff_arm.pose.bones.get(bname)
                    if pb is not None and rmode:
                        pb.rotation_mode = str(rmode)
            except Exception:
                pass

    return {
        "ok": True,
        "reverted": True,
        "face_mesh": mesh_obj.name,
        "target_mode": target_mode,
        "active_action": raw_act.name,
        "raw_action": raw_act.name,
        "armature_reverted": arm_reverted,
    }


def toggle_face_raw_preview(mesh_obj, arm_obj=None) -> dict:
    """Instant zero-recompute A/B swap between ``angelo_face_raw_action`` and ``angelo_face_smooth_action``."""
    owner, id_type, target_mode, _board = _resolve_face_anim_owner(mesh_obj)
    if owner is None:
        return {"ok": False, "error": f"'{mesh_obj.name}' has no facial animation owner."}
    ad = getattr(owner, "animation_data", None)
    cur = getattr(ad, "action", None) if ad is not None else None
    raw_act = _get_stored_raw_action(mesh_obj, owner)
    sm_act = _get_stored_smooth_action(mesh_obj)
    if raw_act is None or sm_act is None or raw_act == sm_act:
        return {"ok": False, "error": f"Stabilize '{mesh_obj.name}' first to enable Raw / Smooth comparison."}

    going_raw = (cur == sm_act) or bool(cur is not None and cur.get("angelo_face_smoothed", False))
    eff_arm = _resolve_linked_armature(mesh_obj, arm_obj)

    if going_raw:
        raw_slot_id = str(mesh_obj.get("angelo_face_raw_slot_id", "") or "") or None
        _bind_matching_slot(owner, raw_act, raw_slot_id, id_type)
        if eff_arm is not None:
            arm_raw = _find_action_by_name_or_uid(
                str(mesh_obj.get("angelo_face_arm_raw_action", "") or ""),
                str(mesh_obj.get("angelo_face_arm_raw_action_uid", "") or ""),
            )
            if arm_raw is not None:
                _bind_matching_slot(
                    eff_arm, arm_raw, str(mesh_obj.get("angelo_face_arm_raw_slot_id", "") or "") or None, "OBJECT",
                )
        return {
            "ok": True,
            "mode": "RAW",
            "face_mesh": mesh_obj.name,
            "target_mode": target_mode,
            "active_action": raw_act.name,
            "raw_action": raw_act.name,
            "smooth_action": sm_act.name,
        }

    sm_slot_id = str(mesh_obj.get("angelo_face_smooth_slot_id", "") or "") or None
    _bind_matching_slot(owner, sm_act, sm_slot_id, id_type)
    if eff_arm is not None:
        arm_sm = _find_action_by_name_or_uid(
            str(mesh_obj.get("angelo_face_arm_smooth_action", "") or ""),
            str(mesh_obj.get("angelo_face_arm_smooth_action_uid", "") or ""),
        )
        if arm_sm is not None:
            _bind_matching_slot(
                eff_arm, arm_sm, str(mesh_obj.get("angelo_face_arm_smooth_slot_id", "") or "") or None, "OBJECT",
            )
    return {
        "ok": True,
        "mode": "SMOOTH",
        "face_mesh": mesh_obj.name,
        "target_mode": target_mode,
        "active_action": sm_act.name,
        "raw_action": raw_act.name,
        "smooth_action": sm_act.name,
    }


def duplicate_shape_key_action_safely(mesh_obj, *, suffix: str = "_Smooth"):
    """Clone ``mesh_obj``'s facial Action cleanly without overwriting an existing immutable raw backup."""
    owner, id_type, _mode, _board = _resolve_face_anim_owner(mesh_obj)
    if owner is None:
        return None
    ad = getattr(owner, "animation_data", None)
    if ad is None or ad.action is None:
        return None
    cur_action = ad.action
    existing_raw = _get_stored_raw_action(mesh_obj, owner)
    source_action = existing_raw if (bool(cur_action.get("angelo_face_smoothed", False)) and existing_raw is not None) else cur_action
    source_action.use_fake_user = True
    src_uid = _ensure_action_uid(source_action)
    orig_slot_id = (
        str(mesh_obj.get("angelo_face_raw_slot_id", "") or "")
        if source_action == existing_raw and mesh_obj.get("angelo_face_raw_slot_id")
        else getattr(getattr(ad, "action_slot", None), "identifier", None)
    )
    new_act = source_action.copy()
    base_name = source_action.name
    new_act.name = f"{base_name}{suffix}"
    slot = _bind_matching_slot(owner, new_act, orig_slot_id, id_type)
    if existing_raw is None or not bool(cur_action.get("angelo_face_smoothed", False)):
        mesh_obj["angelo_face_raw_action"] = source_action.name
        mesh_obj["angelo_face_raw_action_uid"] = src_uid
        if orig_slot_id:
            mesh_obj["angelo_face_raw_slot_id"] = str(orig_slot_id)
    mesh_obj["angelo_face_smooth_action"] = new_act.name
    mesh_obj["angelo_face_smooth_action_uid"] = _ensure_action_uid(new_act)
    mesh_obj["angelo_face_smooth_slot_id"] = str(getattr(slot, "identifier", "") or "")
    return new_act


def _read_owner_face_curves(
    scene,
    mesh_obj,
    *,
    owner=None,
    target_mode: str | None = None,
    action_override=None,
    slot_id_override: str | None = None,
    frame_start: int | None = None,
    frame_end: int | None = None,
) -> dict:
    """Evaluate facial curves from ``mesh_obj`` (shape keys OR Control Board), tracking exact per-channel support."""
    from .... import anim_channels
    fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
    if owner is None or target_mode is None:
        owner, _id_type, target_mode, _board = _resolve_face_anim_owner(mesh_obj)
    if owner is None:
        return {
            "frames": np.zeros(0, dtype=np.float64), "frame_start": 0, "frame_end": 0,
            "fps": fps, "curves": {}, "channel_bounds": {}, "channel_ranges": {}, "target_mode": "NONE",
            "nla_only": False,
        }

    ad = getattr(owner, "animation_data", None)
    if action_override is not None:
        act = action_override
        slot = act.slots.get(slot_id_override) if slot_id_override else None
        if slot is None:
            want_type = "OBJECT" if target_mode == "CONTROL_BOARD" else "KEY"
            slot = next((s for s in act.slots if getattr(s, "target_id_type", want_type) == want_type), None)
        bag = anim_channels.layer_bag(act.layers[0], slot) if (len(getattr(act, "layers", ())) and slot is not None) else None
        raw_fcs = tuple(bag.fcurves) if bag is not None else ()
    else:
        act = getattr(ad, "action", None) if ad is not None else None
        raw_fcs = _owner_bottom_fcurves(owner)

    nla_only = bool(act is None and ad is not None and len(getattr(ad, "nla_tracks", ())) > 0)
    matched_fcs: list[tuple[str, object, tuple[float, float], tuple[int, int]]] = []
    sk_blocks = getattr(owner, "key_blocks", None) if target_mode == "SHAPE_KEYS" else None

    for fc in raw_fcs:
        dp = str(getattr(fc, "data_path", "") or "")
        kname = None
        bounds = (0.0, 1.0)
        if target_mode == "SHAPE_KEYS":
            m = _RE_KEY_BLOCK_VAL.match(dp)
            if not m:
                continue
            cand = _unescape_rna(m.group(1))
            if sk_blocks is None or cand not in sk_blocks:
                continue
            kb = sk_blocks[cand]
            kname = cand
            bounds = (float(getattr(kb, "slider_min", 0.0)), float(getattr(kb, "slider_max", 1.0)))
        else:
            m = _RE_CTRL_PROP.match(dp)
            if not m:
                continue
            cand = _unescape_rna(m.group(1))
            if cand not in owner:
                continue
            kname = cand
            bounds = (0.0, 1.0)

        kpts = getattr(fc, "keyframe_points", ())
        spts = getattr(fc, "sampled_points", ())
        if len(kpts) > 0:
            c_frames = [int(round(float(kp.co[0]))) for kp in kpts]
        elif len(spts) > 0:
            c_frames = [int(round(float(sp.co[0]))) for sp in spts]
        else:
            continue
        matched_fcs.append((kname, fc, bounds, (min(c_frames), max(c_frames))))

    if not matched_fcs:
        return {
            "frames": np.zeros(0, dtype=np.float64), "frame_start": 0, "frame_end": 0,
            "fps": fps, "curves": {}, "channel_bounds": {}, "channel_ranges": {},
            "target_mode": target_mode, "nla_only": nla_only,
        }

    all_lo = min(rng[0] for _, _, _, rng in matched_fcs)
    all_hi = max(rng[1] for _, _, _, rng in matched_fcs)
    f0 = all_lo if frame_start is None else int(frame_start)
    f1 = all_hi if frame_end is None else int(frame_end)
    if f1 < f0:
        raise ValueError(f"frame_end ({f1}) must be >= frame_start ({f0}).")

    frames = np.arange(f0, f1 + 1, dtype=np.float64)
    curves: dict[str, np.ndarray] = {}
    channel_bounds: dict[str, tuple[float, float]] = {}
    channel_ranges: dict[str, tuple[int, int]] = {}
    for kname, fc, bounds, (c_lo, c_hi) in matched_fcs:
        curves[kname] = np.array([float(fc.evaluate(float(fr))) for fr in frames], dtype=np.float64)
        channel_bounds[kname] = bounds
        channel_ranges[kname] = (c_lo, c_hi)

    return {
        "frames": frames,
        "frame_start": int(f0),
        "frame_end": int(f1),
        "full_range": (int(all_lo), int(all_hi)),
        "fps": fps,
        "curves": curves,
        "channel_bounds": channel_bounds,
        "channel_ranges": channel_ranges,
        "target_mode": target_mode,
        "nla_only": nla_only,
    }


def read_shape_key_action_clip(
    scene,
    mesh_obj,
    *,
    frame_start: int | None = None,
    frame_end: int | None = None,
) -> dict:
    """Evaluate all keyed facial curves on ``mesh_obj`` (shape keys or Control Board) over ``[f0..f1]``."""
    return _read_owner_face_curves(scene, mesh_obj, frame_start=frame_start, frame_end=frame_end)


def write_shape_key_action_clip(
    mesh_obj,
    frames: np.ndarray,
    curves: dict[str, np.ndarray],
    *,
    action_name: str | None = None,
    preserve_outside_range: bool = False,
    channel_bounds: dict[str, tuple[float, float]] | None = None,
    channel_ranges: dict[str, tuple[int, int]] | None = None,
    owner_override=None,
    target_mode: str | None = None,
) -> int:
    """Bulk-write ``{channel_name: values}`` to ``mesh_obj``'s ChannelBag cleanly with range splicing & bounds."""
    owner = owner_override
    tmode = target_mode
    if owner is None or tmode is None:
        owner, _id_type, tmode, _board = _resolve_face_anim_owner(mesh_obj)
    if owner is None or not curves:
        return 0
    act, _slot, _bag = ensure_channelbag(owner, action_name=action_name or f"{mesh_obj.name}_FaceClean")
    fr = np.asarray(frames, dtype=np.float64)
    n = len(fr)
    if n <= 0:
        return 0
    f0 = float(fr[0])
    f1 = float(fr[-1])
    sk_blocks = getattr(owner, "key_blocks", None) if tmode == "SHAPE_KEYS" else None

    written = 0
    for kname, vals in curves.items():
        if tmode == "SHAPE_KEYS":
            if sk_blocks is None or kname not in sk_blocks:
                continue
            kb = sk_blocks[kname]
            dp = f'key_blocks["{_escape_rna(kname)}"].value'
            lo_b, hi_b = (
                channel_bounds[kname]
                if (channel_bounds and kname in channel_bounds)
                else (float(getattr(kb, "slider_min", 0.0)), float(getattr(kb, "slider_max", 1.0)))
            )
        else:
            if kname not in owner:
                continue
            dp = f'["{_escape_rna(kname)}"]'
            lo_b, hi_b = channel_bounds[kname] if (channel_bounds and kname in channel_bounds) else (0.0, 1.0)

        arr_v = np.clip(np.nan_to_num(np.asarray(vals, dtype=np.float64), nan=0.0, posinf=hi_b, neginf=lo_b), lo_b, hi_b)
        sub_fr = fr
        sub_v = arr_v[:n]
        if preserve_outside_range and channel_ranges and kname in channel_ranges:
            c_lo, c_hi = channel_ranges[kname]
            # Intersect requested splice window with channel's actual support so shorter channels aren't stretched
            s_lo = max(f0, float(c_lo))
            s_hi = min(f1, float(c_hi))
            if s_hi < s_lo:
                continue
            mask = (fr >= s_lo - 1e-4) & (fr <= s_hi + 1e-4)
            sub_fr = fr[mask]
            sub_v = arr_v[:n][mask]
            if len(sub_fr) == 0:
                continue

        write_fcurve_bulk(
            owner,
            dp,
            0,
            sub_fr,
            sub_v,
            action_name=act.name,
            preserve_outside_range=preserve_outside_range,
            interpolation="LINEAR",
        )
        written += 1
    return written


def _read_eye_bone_curves(arm_obj, eye_names: list[str], frames: np.ndarray, *, action_override=None, slot_id_override=None):
    """Read keyed eye-bone curves (supports BOTH ``rotation_quaternion`` and ``rotation_euler``!)."""
    from mathutils import Euler
    from .... import anim_channels

    if action_override is not None:
        slot = action_override.slots.get(slot_id_override) if slot_id_override else None
        if slot is None:
            slot = next((s for s in action_override.slots if getattr(s, "target_id_type", "OBJECT") == "OBJECT"), None)
        bag = anim_channels.layer_bag(action_override.layers[0], slot) if (len(getattr(action_override, "layers", ())) and slot is not None) else None
        arm_fcs = tuple(bag.fcurves) if bag is not None else ()
    else:
        arm_fcs = _owner_bottom_fcurves(arm_obj)

    fcs_by_dp: dict[tuple[str, int], object] = {}
    for fc in arm_fcs:
        if len(fc.keyframe_points) >= 3:
            fcs_by_dp[(str(fc.data_path), int(fc.array_index))] = fc

    eye_tracks: dict[str, dict] = {}
    for eb in eye_names:
        pb = arm_obj.pose.bones.get(eb)
        if pb is None:
            continue
        esc = _escape_rna(eb)
        dp_q = f'pose.bones["{esc}"].rotation_quaternion'
        dp_e = f'pose.bones["{esc}"].rotation_euler'
        if all((dp_q, ci) in fcs_by_dp for ci in range(4)):
            fcs_list = [fcs_by_dp[(dp_q, ci)] for ci in range(4)]
            c_all = [int(round(float(kp.co[0]))) for fc in fcs_list for kp in fc.keyframe_points]
            q_raw = np.column_stack([[float(fcs_list[ci].evaluate(float(fr))) for fr in frames] for ci in range(4)])
            eye_tracks[eb] = {
                "kind": "QUATERNION",
                "rotation_mode": str(pb.rotation_mode),
                "data_path": dp_q,
                "quats": q_raw,
                "range": (min(c_all), max(c_all)),
                "fcs": fcs_list,
            }
        elif all((dp_e, ci) in fcs_by_dp for ci in range(3)):
            fcs_list = [fcs_by_dp[(dp_e, ci)] for ci in range(3)]
            c_all = [int(round(float(kp.co[0]))) for fc in fcs_list for kp in fc.keyframe_points]
            e_raw = np.column_stack([[float(fcs_list[ci].evaluate(float(fr))) for fr in frames] for ci in range(3)])
            rmode = str(pb.rotation_mode)
            euler_order = rmode if rmode in ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX") else "XYZ"
            q_raw = np.empty((len(frames), 4), dtype=np.float64)
            for ti in range(len(frames)):
                q = Euler((float(e_raw[ti, 0]), float(e_raw[ti, 1]), float(e_raw[ti, 2])), euler_order).to_quaternion()
                q_raw[ti] = (float(q.w), float(q.x), float(q.y), float(q.z))
            eye_tracks[eb] = {
                "kind": "EULER",
                "rotation_mode": euler_order,
                "data_path": dp_e,
                "quats": ensure_continuity(q_raw),
                "range": (min(c_all), max(c_all)),
                "fcs": fcs_list,
            }
    return eye_tracks


def _write_eye_tracks_to_action(arm_obj, frames: np.ndarray, eye_tracks_clean: dict[str, dict], *, action_name: str, preserve_outside_range: bool):
    from mathutils import Euler, Quaternion

    fr = np.asarray(frames, dtype=np.float64)
    f0, f1 = float(fr[0]), float(fr[-1])
    for eb, info in eye_tracks_clean.items():
        pb = arm_obj.pose.bones.get(eb)
        if pb is None:
            continue
        q_clean = ensure_continuity(info["quats"])
        c_lo, c_hi = info["range"]
        if preserve_outside_range:
            s_lo = max(f0, float(c_lo))
            s_hi = min(f1, float(c_hi))
            if s_hi < s_lo:
                continue
            mask = (fr >= s_lo - 1e-4) & (fr <= s_hi + 1e-4)
            sub_fr = fr[mask]
            sub_q = q_clean[mask]
            if len(sub_fr) == 0:
                continue
        else:
            sub_fr = fr
            sub_q = q_clean

        if info["kind"] == "QUATERNION":
            dp = info["data_path"]
            for ci in range(4):
                write_fcurve_bulk(
                    arm_obj, dp, ci, sub_fr, sub_q[:, ci],
                    action_name=action_name, preserve_outside_range=preserve_outside_range, interpolation="LINEAR",
                )
        else:
            order = info["rotation_mode"]
            dp = info["data_path"]
            e_out = np.empty((len(sub_q), 3), dtype=np.float64)
            prev_e = None
            for ti in range(len(sub_q)):
                q = Quaternion((float(sub_q[ti, 0]), float(sub_q[ti, 1]), float(sub_q[ti, 2]), float(sub_q[ti, 3])))
                eu = q.to_euler(order, prev_e) if prev_e is not None else q.to_euler(order)
                prev_e = Euler((float(eu.x), float(eu.y), float(eu.z)), order)
                e_out[ti] = (float(eu.x), float(eu.y), float(eu.z))
            for ci in range(3):
                write_fcurve_bulk(
                    arm_obj, dp, ci, sub_fr, e_out[:, ci],
                    action_name=action_name, preserve_outside_range=preserve_outside_range, interpolation="LINEAR",
                )


def clean_face_mesh_action(
    scene,
    mesh_obj,
    *,
    arm_obj=None,
    preset: str = "ADAPTIVE",
    strength: float = 1.0,
    frame_start: int | None = None,
    frame_end: int | None = None,
    preserve_raw_action: bool = True,
    preserve_arm_raw_action: bool = True,
    check_only: bool = False,
    source: str = "AUTO",
    suffix: str = "_Smooth",
) -> dict:
    """Inspect or apply zero-phase region-adaptive facial smoothing to ``mesh_obj`` (and optional eye bones).

    Supports Shape Keys and Angelo Face Control Boards, Quaternion and Euler eye bones, non-destructive
    partial-range F-Curve splicing, immutable raw-take provenance, and idempotent re-tuning from raw.
    """
    import bpy
    from ..solve.face_smooth import (
        _count_preserved_blink_peaks,
        _resolve_preset,
        measure_face_jitter,
        stabilize_eye_quaternions,
        stabilize_face_curves,
    )
    from .face_router import _find_eye_bones

    owner, id_type, target_mode, _board = _resolve_face_anim_owner(mesh_obj)
    if owner is None:
        return {
            "face_mesh": mesh_obj.name,
            "target_mode": "NONE",
            "has_animation": False,
            "channels": 0,
            "frames": [0, 0],
            "jitter_before": 0.0,
            "jitter_after": 0.0,
            "jitter_reduction_pct": 0.0,
            "eye_bones_smoothed": 0,
        }

    # Validate preset early (raises ValueError on unknown preset names)
    eff_preset, _cfg = _resolve_preset(preset, strict=True)
    eff_strength = float(np.clip(float(strength), 0.0, 1.0))
    source_norm = str(source or "AUTO").strip().upper()
    if source_norm not in ("AUTO", "RAW", "ACTIVE"):
        raise ValueError(f"Unknown source {source!r}; expected 'AUTO', 'RAW', or 'ACTIVE'.")

    ad = getattr(owner, "animation_data", None)
    cur_action = getattr(ad, "action", None) if ad is not None else None
    stored_raw = _get_stored_raw_action(mesh_obj, owner)
    stored_smooth = _get_stored_smooth_action(mesh_obj)

    if check_only:
        clip = _read_owner_face_curves(scene, mesh_obj, owner=owner, target_mode=target_mode, frame_start=frame_start, frame_end=frame_end)
        curves = clip["curves"]
        frames = clip["frames"]
        state = inspect_face_smoothing_state(mesh_obj, arm_obj=arm_obj)
        if not curves or len(frames) == 0:
            res = {
                "face_mesh": mesh_obj.name,
                "target_mode": target_mode,
                "has_animation": False,
                "channels": 0,
                "frames": [0, 0],
                "jitter_rms": 0.0,
                "blink_peaks_total": 0,
                "eye_bones_smoothed": 0,
                **{k: state[k] for k in ("active_action", "raw_action", "is_stabilized", "can_revert", "can_toggle", "nla_only")},
            }
            if state["nla_only"]:
                res["hint"] = "Face animation is in NLA strips; assign the Action or enter tweak mode first."
            return res
        jm = measure_face_jitter(curves)
        b_tot, _b_kept, _b_drift = _count_preserved_blink_peaks(curves, curves)
        return {
            "face_mesh": mesh_obj.name,
            "target_mode": target_mode,
            "has_animation": True,
            "channels": int(jm["channel_count"]),
            "frames": [int(clip["frame_start"]), int(clip["frame_end"])],
            "jitter_rms": float(jm["jitter_rms"]),
            "by_group": jm["by_group"],
            "blink_peaks_total": int(b_tot),
            "eye_bones_smoothed": 0,
            **{k: state[k] for k in ("active_action", "raw_action", "is_stabilized", "can_revert", "can_toggle")},
        }

    # Resolve source Action (RAW vs ACTIVE) for idempotent re-tuning without double-smoothing
    already_smoothed_active = bool(cur_action is not None and bool(cur_action.get("angelo_face_smoothed", False)))
    use_raw_action = None
    use_raw_slot_id = None
    source_used = "ACTIVE"
    if source_norm == "RAW":
        if stored_raw is None:
            raise ValueError(f"source='RAW' requested, but no preserved raw facial Action exists on '{mesh_obj.name}'.")
        use_raw_action = stored_raw
        use_raw_slot_id = str(mesh_obj.get("angelo_face_raw_slot_id", "") or "") or None
        source_used = "RAW"
    elif source_norm == "AUTO" and already_smoothed_active and stored_raw is not None:
        use_raw_action = stored_raw
        use_raw_slot_id = str(mesh_obj.get("angelo_face_raw_slot_id", "") or "") or None
        source_used = "RAW"

    clip = _read_owner_face_curves(
        scene,
        mesh_obj,
        owner=owner,
        target_mode=target_mode,
        action_override=use_raw_action,
        slot_id_override=use_raw_slot_id,
        frame_start=frame_start,
        frame_end=frame_end,
    )
    curves = clip["curves"]
    frames = clip["frames"]
    fps = float(clip["fps"])
    if not curves or len(frames) == 0:
        out_empty = {
            "face_mesh": mesh_obj.name,
            "target_mode": target_mode,
            "has_animation": False,
            "channels": 0,
            "frames": [0, 0],
            "jitter_before": 0.0,
            "jitter_after": 0.0,
            "jitter_reduction_pct": 0.0,
            "eye_bones_smoothed": 0,
        }
        if clip.get("nla_only"):
            out_empty["error"] = "Face animation is in NLA strips; assign the Action directly before stabilizing."
        return out_empty

    req_range = [int(clip["frame_start"]), int(clip["frame_end"])]
    full_lo, full_hi = clip.get("full_range", (req_range[0], req_range[1]))
    is_partial_range = (frame_start is not None and req_range[0] > full_lo) or (frame_end is not None and req_range[1] < full_hi)

    # True zero-write no-op for NONE / strength==0 (never clones Actions or mutates keys)
    if eff_preset == "NONE" or eff_strength <= 1e-6:
        _clean_noop, stats_noop = stabilize_face_curves(
            curves, fps=fps, preset="NONE", strength=0.0, clamp_unit=False,
        )
        return {
            "face_mesh": mesh_obj.name,
            "target_mode": target_mode,
            "has_animation": True,
            "unchanged": True,
            "source_used": source_used,
            "action": cur_action.name if cur_action is not None else None,
            "raw_action": stored_raw.name if stored_raw is not None else (cur_action.name if cur_action is not None else None),
            "frames": req_range,
            "channels_smoothed": 0,
            "eye_bones_smoothed": 0,
            "can_revert": bool(stored_raw is not None and cur_action != stored_raw),
            **stats_noop,
        }

    # Idempotent skip if active Action is ALREADY stabilized with exact same settings & range
    if (
        source_norm == "AUTO"
        and already_smoothed_active
        and cur_action is not None
        and str(cur_action.get("angelo_face_preset", "")) == eff_preset
        and abs(float(cur_action.get("angelo_face_strength", -1.0)) - eff_strength) < 1e-5
        and str(cur_action.get("angelo_face_frames", "")) == json.dumps(req_range)
    ):
        prev_metrics = {}
        try:
            prev_metrics = json.loads(str(cur_action.get("angelo_face_metrics", "{}") or "{}"))
        except Exception:
            prev_metrics = {}
        return {
            "face_mesh": mesh_obj.name,
            "target_mode": target_mode,
            "has_animation": True,
            "already_smoothed": True,
            "unchanged": True,
            "source_used": source_used,
            "action": cur_action.name,
            "raw_action": stored_raw.name if stored_raw is not None else None,
            "frames": req_range,
            "channels_smoothed": 0,
            "eye_bones_smoothed": 0,
            "preset": eff_preset,
            "strength": eff_strength,
            "can_revert": bool(stored_raw is not None and cur_action != stored_raw),
            **prev_metrics,
        }

    # Preflight face owner BEFORE any mutation (linked/override/layers/modifiers/sampled curves)
    _preflight_owner_editable(owner, f"Face {target_mode.lower()}")

    # Resolve & preflight optional eye-bone armature BEFORE mutating anything (atomic!)
    eff_arm = _resolve_linked_armature(mesh_obj, arm_obj)
    eye_tracks_clean: dict[str, dict] = {}
    arm_source_action = None
    arm_source_slot_id = None
    if eff_arm is not None and len(frames) >= 3:
        eye_l, eye_r, _lim = _find_eye_bones(eff_arm)
        eye_names = [b for b in (eye_l, eye_r) if b and b in eff_arm.pose.bones]
        if eye_names:
            arm_ad = getattr(eff_arm, "animation_data", None)
            arm_cur = getattr(arm_ad, "action", None) if arm_ad is not None else None
            arm_stored_raw = _find_action_by_name_or_uid(
                str(mesh_obj.get("angelo_face_arm_raw_action", "") or ""),
                str(mesh_obj.get("angelo_face_arm_raw_action_uid", "") or ""),
            )
            if source_used == "RAW" and arm_stored_raw is not None:
                arm_source_action = arm_stored_raw
                arm_source_slot_id = str(mesh_obj.get("angelo_face_arm_raw_slot_id", "") or "") or None
            else:
                arm_source_action = arm_cur
                arm_source_slot_id = getattr(getattr(arm_ad, "action_slot", None), "identifier", None) if arm_ad else None
            eye_tracks_raw = _read_eye_bone_curves(
                eff_arm, eye_names, frames,
                action_override=arm_source_action if arm_source_action != arm_cur else None,
                slot_id_override=arm_source_slot_id,
            )
            if eye_tracks_raw:
                eye_fcs = [fc for info in eye_tracks_raw.values() for fc in info["fcs"]]
                _preflight_owner_editable(eff_arm, "Armature", check_fcurves=eye_fcs)
                for eb, info in eye_tracks_raw.items():
                    eye_tracks_clean[eb] = {
                        **info,
                        "quats": stabilize_eye_quaternions(info["quats"], fps=fps, preset=eff_preset, strength=eff_strength),
                    }

    # Compute stabilized face curves in pure NumPy BEFORE touching Blender Actions
    clean_curves, stats = stabilize_face_curves(
        curves,
        fps=fps,
        preset=eff_preset,
        strength=eff_strength,
        clamp_unit=(target_mode != "SHAPE_KEYS"),
        channel_bounds=clip.get("channel_bounds"),
    )

    # Atomic commit: prepare face Action (cloning/reusing cleanly from original raw Action)
    source_face_act = use_raw_action if use_raw_action is not None else cur_action
    source_face_slot_id = (
        use_raw_slot_id
        if use_raw_action is not None
        else (getattr(getattr(ad, "action_slot", None), "identifier", None) if ad else None)
    )
    orig_face_act = cur_action
    orig_face_slot = getattr(ad, "action_slot", None) if ad else None

    # Hash raw action before any write (temporarily evaluate source if needed)
    raw_hash_before = ""
    if source_face_act is not None:
        if cur_action != source_face_act:
            _bind_matching_slot(owner, source_face_act, source_face_slot_id, id_type)
        raw_hash_before = hash_action_fcurves(owner)
        if cur_action != source_face_act and orig_face_act is not None:
            ad.action = orig_face_act
            if orig_face_slot is not None:
                ad.action_slot = orig_face_slot

    raw_action_name = source_face_act.name if source_face_act is not None else None
    new_face_act = None
    new_arm_act = None
    try:
        if preserve_raw_action and source_face_act is not None:
            source_face_act.use_fake_user = True
            raw_uid = _ensure_action_uid(source_face_act)
            # Reuse/replace single derived <Raw>_Smooth Action cleanly instead of stacking _Smooth_Smooth
            new_face_act = source_face_act.copy()
            want_name = f"{source_face_act.name}{suffix}"
            old_sm = stored_smooth
            if old_sm is not None and old_sm != source_face_act and old_sm != new_face_act:
                if old_sm.users <= 1:
                    try:
                        bpy.data.actions.remove(old_sm)
                    except Exception:
                        pass
            new_face_act.name = want_name
            new_face_slot = _bind_matching_slot(owner, new_face_act, source_face_slot_id, id_type)
            target_face_act = new_face_act
        else:
            if use_raw_action is not None and cur_action != use_raw_action:
                _bind_matching_slot(owner, use_raw_action, use_raw_slot_id, id_type)
            target_face_act = getattr(getattr(owner, "animation_data", None), "action", None)
            new_face_slot = getattr(getattr(owner, "animation_data", None), "action_slot", None)

        written = write_shape_key_action_clip(
            mesh_obj,
            frames,
            clean_curves,
            action_name=target_face_act.name if target_face_act is not None else None,
            preserve_outside_range=is_partial_range,
            channel_bounds=clip.get("channel_bounds"),
            channel_ranges=clip.get("channel_ranges"),
            owner_override=owner,
            target_mode=target_mode,
        )
        target_face_act = owner.animation_data.action
        new_face_slot = owner.animation_data.action_slot

        eye_bones_smoothed = 0
        if eye_tracks_clean and eff_arm is not None:
            arm_ad = eff_arm.animation_data
            if preserve_raw_action and preserve_arm_raw_action and arm_source_action is not None:
                arm_source_action.use_fake_user = True
                arm_raw_uid = _ensure_action_uid(arm_source_action)
                new_arm_act = arm_source_action.copy()
                old_arm_sm = _find_action_by_name_or_uid(
                    str(mesh_obj.get("angelo_face_arm_smooth_action", "") or ""),
                    str(mesh_obj.get("angelo_face_arm_smooth_action_uid", "") or ""),
                )
                if old_arm_sm is not None and old_arm_sm != arm_source_action and old_arm_sm != new_arm_act:
                    if old_arm_sm.users <= 1:
                        try:
                            bpy.data.actions.remove(old_arm_sm)
                        except Exception:
                            pass
                new_arm_act.name = f"{arm_source_action.name}{suffix}"
                arm_slot = _bind_matching_slot(eff_arm, new_arm_act, arm_source_slot_id, "OBJECT")
                mesh_obj["angelo_face_arm_name"] = eff_arm.name
                mesh_obj["angelo_face_arm_raw_action"] = arm_source_action.name
                mesh_obj["angelo_face_arm_raw_action_uid"] = arm_raw_uid
                if arm_source_slot_id:
                    mesh_obj["angelo_face_arm_raw_slot_id"] = str(arm_source_slot_id)
                mesh_obj["angelo_face_arm_smooth_action"] = new_arm_act.name
                mesh_obj["angelo_face_arm_smooth_action_uid"] = _ensure_action_uid(new_arm_act)
                mesh_obj["angelo_face_arm_smooth_slot_id"] = str(getattr(arm_slot, "identifier", "") or "")
                mesh_obj["angelo_face_arm_eye_modes"] = json.dumps({
                    eb: str(eff_arm.pose.bones[eb].rotation_mode) for eb in eye_tracks_clean if eb in eff_arm.pose.bones
                })
                eff_arm["angelo_mocap_raw_action"] = arm_source_action.name
                arm_target_name = new_arm_act.name
            else:
                arm_target_name = arm_ad.action.name if (arm_ad and arm_ad.action) else f"{eff_arm.name}_FaceEyes"

            _write_eye_tracks_to_action(
                eff_arm, frames, eye_tracks_clean,
                action_name=arm_target_name,
                preserve_outside_range=is_partial_range,
            )
            eye_bones_smoothed = len(eye_tracks_clean)

        # Stamp immutable provenance on mesh + stabilized Action
        if target_face_act is not None:
            sm_uid = _ensure_action_uid(target_face_act)
            target_face_act["angelo_face_smoothed"] = True
            target_face_act["angelo_face_preset"] = eff_preset
            target_face_act["angelo_face_strength"] = float(eff_strength)
            target_face_act["angelo_face_frames"] = json.dumps(req_range)
            target_face_act["angelo_face_metrics"] = json.dumps({
                "jitter_before": stats["jitter_before"],
                "jitter_after": stats["jitter_after"],
                "jitter_reduction_pct": stats["jitter_reduction_pct"],
                "blink_peaks_total": stats["blink_peaks_total"],
                "blink_peaks_preserved": stats["blink_peaks_preserved"],
                "max_blink_peak_drift_frames": stats["max_blink_peak_drift_frames"],
                "eye_bones_smoothed": int(eye_bones_smoothed),
            })
            if preserve_raw_action and source_face_act is not None:
                target_face_act["angelo_face_source_action"] = source_face_act.name
                target_face_act["angelo_face_source_uid"] = raw_uid
                mesh_obj["angelo_face_raw_action"] = source_face_act.name
                mesh_obj["angelo_face_raw_action_uid"] = raw_uid
                if source_face_slot_id:
                    mesh_obj["angelo_face_raw_slot_id"] = str(source_face_slot_id)
                mesh_obj["angelo_face_smooth_action"] = target_face_act.name
                mesh_obj["angelo_face_smooth_action_uid"] = sm_uid
                if new_face_slot is not None:
                    mesh_obj["angelo_face_smooth_slot_id"] = str(getattr(new_face_slot, "identifier", "") or "")
    except Exception:
        # Roll back partial Action assignments on failure
        if orig_face_act is not None and ad is not None:
            ad.action = orig_face_act
            if orig_face_slot is not None:
                ad.action_slot = orig_face_slot
        if new_face_act is not None:
            try:
                bpy.data.actions.remove(new_face_act)
            except Exception:
                pass
        if new_arm_act is not None:
            try:
                bpy.data.actions.remove(new_arm_act)
            except Exception:
                pass
        raise

    act_name = target_face_act.name if target_face_act is not None else None
    can_revert = bool(preserve_raw_action and source_face_act is not None and act_name != source_face_act.name)
    return {
        "face_mesh": mesh_obj.name,
        "target_mode": target_mode,
        "has_animation": True,
        "source_used": source_used,
        "already_smoothed_input": bool(already_smoothed_active),
        "action": act_name,
        "raw_action": raw_action_name,
        "raw_action_sha256": raw_hash_before[:16],
        "frames": req_range,
        "partial_range": bool(is_partial_range),
        "channels_smoothed": int(written),
        "eye_bones_smoothed": int(eye_bones_smoothed),
        "can_revert": can_revert,
        **stats,
    }
