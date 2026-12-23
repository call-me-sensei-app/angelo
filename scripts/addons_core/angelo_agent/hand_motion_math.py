# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy bone-roll-invariant retargeting math for MIT Handcraft -> Angelo humanoid rigs.

Uses Angelo's existing ``hand_rig`` anatomical ``(flex, spread, twist)`` joint frames so clips
transfer identically regardless of target bone roll, bone naming, rest pose, or armature layout:

1. Build Handcraft's canonical bind skeleton (explicit palm normal ``+Z`` left / ``-Z`` right,
   ``endAtDistalLocalX`` distal axis, and ``hand_rig.joint_frames``).
2. Decode each sampled absolute local quaternion ``Q_j(t)`` relative to source bind ``B_j``:
   ``D_j(t) = B_j^-1 Q_j(t)``, lifted into the canonical rest frame ``A_j(t) = R_j D_j(t) R_j^T``.
3. Extract anatomical ``(flex, spread, twist)`` via ``hand_rig.joint_angles`` on source frames,
   optionally subtract target-vs-source rest curl, clamp to target ``limits_for(hand)`` (recording
   every clipped degree), and reconstruct ``A_j^dst = hand_rig.joint_rotation(...)``.
4. Compute inheritance-aware target pose bases via ``hand_rig.basis_rotation`` + forward kinematics,
   and rest-relative wrist ``COMBINE`` deltas ``q_strip = q_lower^-1 q_desired`` with wrist limits.
"""

import math

import numpy as np

from . import hand_rig as HR
from .hand_math import axis_angle, quaternion, rotation_part, unit
from .hand_motion_bank import FINGER_ROLES, JOINT_SLOTS, ROLE_MAP_TO_ANGELO

HANDCRAFT_PARENTS = (
    -1,  # 0: hand
    0, 1, 2,      # 1..3: index 01..03
    0, 4, 5,      # 4..6: middle 01..03
    0, 7, 8,      # 7..9: ring 01..03
    0, 10, 11,    # 10..12: pinky 01..03
    0, 13, 14,    # 13..15: thumb 01..03
)


def quat_xyzw_to_mat3(q):
    """Convert unit quaternion ``(x, y, z, w)`` (or batch ``(..., 4)``) to ``(..., 3, 3)`` matrix."""
    arr = np.asarray(q, dtype=np.float64)
    nrm = np.maximum(np.linalg.norm(arr, axis=-1, keepdims=True), 1e-12)
    arr = arr / nrm
    x, y, z, w = arr[..., 0], arr[..., 1], arr[..., 2], arr[..., 3]
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    out = np.empty(arr.shape[:-1] + (3, 3), dtype=np.float64)
    out[..., 0, 0] = 1.0 - 2.0 * (yy + zz)
    out[..., 0, 1] = 2.0 * (xy - wz)
    out[..., 0, 2] = 2.0 * (xz + wy)
    out[..., 1, 0] = 2.0 * (xy + wz)
    out[..., 1, 1] = 1.0 - 2.0 * (xx + zz)
    out[..., 1, 2] = 2.0 * (yz - wx)
    out[..., 2, 0] = 2.0 * (xz - wy)
    out[..., 2, 1] = 2.0 * (yz + wx)
    out[..., 2, 2] = 1.0 - 2.0 * (xx + yy)
    return out


def mat3_to_quat_wxyz(mat):
    """Convert a 3x3 rotation matrix to Blender ``(w, x, y, z)`` unit quaternion."""
    q = quaternion(np.asarray(mat, dtype=np.float64))
    return q / max(float(np.linalg.norm(q)), 1e-12)


def quat_wxyz_mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array([
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    ], dtype=np.float64)


def quat_wxyz_conj(q):
    return np.array([q[0], -q[1], -q[2], -q[3]], dtype=np.float64)


def build_handcraft_source_hand(bind_rot_xyzw, bind_trans, distal_lengths_m, side):
    """Build an Angelo ``hand_rig.Skeleton`` + ``Hand`` + ``Frame`` dict for Handcraft's canonical rig."""
    side_l = str(side).lower()[:1]
    names = [f"hand_{side_l}"] + [f"{slot}_{side_l}" for slot in JOINT_SLOTS]
    rest = np.zeros((16, 4, 4), dtype=np.float64)
    local_mats = np.zeros((16, 4, 4), dtype=np.float64)
    rot_m = quat_xyzw_to_mat3(bind_rot_xyzw)
    for i in range(16):
        m = np.eye(4, dtype=np.float64)
        m[:3, :3] = rot_m[i]
        m[:3, 3] = bind_trans[i]
        local_mats[i] = m
        p = HANDCRAFT_PARENTS[i]
        rest[i] = m if p < 0 else (rest[p] @ m)

    tails = np.zeros((16, 3), dtype=np.float64)
    tails[0] = rest[4, :3, 3]  # hand tail -> middle_01
    for r_idx, _role in enumerate(FINGER_ROLES):
        base = 1 + r_idx * 3
        tails[base] = rest[base + 1, :3, 3]
        tails[base + 1] = rest[base + 2, :3, 3]
        # endAtDistalLocalX: distal tip lies along +X of the distal joint's bind frame.
        dist_len = float(distal_lengths_m[r_idx, 2])
        tails[base + 2] = rest[base + 2, :3, 3] + rest[base + 2, :3, 0] * dist_len

    basis = np.repeat(np.eye(4, dtype=np.float64)[None, :, :], 16, axis=0)
    skel = HR.Skeleton(names, HANDCRAFT_PARENTS, rest, tails, basis, rest.copy(), [True] * 16)
    digits = []
    thumb = None
    for r_idx, role in enumerate(FINGER_ROLES):
        base = 1 + r_idx * 3
        d = HR.Digit([base, base + 1, base + 2], None, ROLE_MAP_TO_ANGELO[role])
        if role == "thumb":
            thumb = d
        else:
            digits.append(d)
    hand = HR.Hand(skel, 0, None, thumb, digits)
    # Handcraft canonical frame: +X fingertips, +Y thumb, +Z palm (left) / dorsal (right).
    hand.palm_normal = np.array([0.0, 0.0, 1.0 if side_l == "l" else -1.0], dtype=np.float64)
    hand.palm_source = "HANDCRAFT_CANONICAL"
    frames = HR.joint_frames(hand)
    return {
        "skeleton": skel,
        "hand": hand,
        "frames": frames,
        "bind_local_rot": rot_m,            # (16, 3, 3) B_j
        "bind_global_rot": rest[:, :3, :3],  # (16, 3, 3) R_j
        "side": side_l,
    }


def extract_anatomical_angles(source_rig, finger_quats_xyzw):
    """Extract ``(N, 15, 3)`` anatomical ``(flex, spread, twist)`` degrees from source local rotations."""
    q_mats = quat_xyzw_to_mat3(finger_quats_xyzw)  # (N, 15, 3, 3)
    n_frames = q_mats.shape[0]
    out = np.zeros((n_frames, 15, 3), dtype=np.float64)
    b_rot = source_rig["bind_local_rot"]
    r_glob = source_rig["bind_global_rot"]
    frames = source_rig["frames"]

    for j_slot in range(15):
        bone_idx = j_slot + 1
        bt = b_rot[bone_idx].T
        rj = r_glob[bone_idx]
        rjt = rj.T
        fr = frames[bone_idx]
        # D_j(t) = B_j^T @ Q_j(t), A_j(t) = R_j @ D_j(t) @ R_j^T
        d_batch = np.matmul(bt[None, :, :], q_mats[:, j_slot])
        a_batch = np.matmul(np.matmul(rj[None, :, :], d_batch), rjt[None, :, :])
        for fi in range(n_frames):
            out[fi, j_slot] = HR.joint_angles(a_batch[fi], fr)
    return out


def _rest_curl_profile(hand):
    """Measure per-joint rest flex offset (degrees) between consecutive segments along each digit."""
    skel = hand.skeleton
    n_palm = hand.palm_normal
    curls = {}
    for digit in hand.digits:
        joints = digit.joints
        prev_dir = hand.axis() if digit.role != "thumb" else None
        for i, j in enumerate(joints):
            seg_dir = unit(skel.tails[j] - skel.heads[j]) if i == len(joints) - 1 else unit(
                skel.heads[joints[i + 1]] - skel.heads[j]
            )
            if prev_dir is None or i == 0:
                curls[(digit.role, i)] = 0.0
            else:
                cross = np.cross(prev_dir, seg_dir)
                ang = math.degrees(math.atan2(float(np.linalg.norm(cross)), float(np.clip(prev_dir @ seg_dir, -1.0, 1.0))))
                # Sign positive when curling toward the palm normal.
                sign = 1.0 if float((seg_dir - prev_dir) @ n_palm) >= 0.0 else -1.0
                curls[(digit.role, i)] = sign * ang
            prev_dir = seg_dir
    return curls


def _wrist_frame(hand):
    """Build orthonormal right-handed wrist frame ``[x=axis, y=thumb_side, z=palm_normal]``."""
    x = unit(hand.axis())
    z = unit(hand.palm_normal - float(hand.palm_normal @ x) * x)
    # Thumb direction from knuckle row.
    across = hand.skeleton.heads[hand.fingers[0].joints[0]] - hand.skeleton.heads[hand.fingers[-1].joints[0]]
    y_raw = across - float(across @ x) * x - float(across @ z) * z
    y = unit(y_raw) if float(np.linalg.norm(y_raw)) > 1e-6 else unit(np.cross(z, x))
    if float(np.dot(np.cross(x, y), z)) < 0.0:
        z = -z
    return np.column_stack([x, y, z])  # columns are basis axes in armature space


def retarget_wrist_deltas(source_rig, target_hand, wrist_quats_xyzw, *,
                          influence=0.65, limit_deg=55.0):
    """Retarget Handcraft wrist rotations into target bone-local rest-relative ``wxyz`` deltas.

    Returns ``(quats_wxyz (N, 4), max_clamped_deg)`` suitable for Blender NLA ``COMBINE`` mode.
    """
    q_mats = quat_xyzw_to_mat3(wrist_quats_xyzw)  # (N, 3, 3)
    b0 = source_rig["bind_local_rot"][0]
    r0 = source_rig["bind_global_rot"][0]
    # Source canonical wrist basis: +X fingertips, +Y thumb, +Z palm (right-handed via sign).
    s_side = source_rig["side"]
    # Conjugation matrix M maps canonical source wrist axes -> target wrist axes (always det=+1).
    f_src = np.eye(3, dtype=np.float64)
    if s_side == "r":
        # Right hand in Handcraft has dorsal +Z -> palm is -Z; keep det=+1 by flipping Y and Z together
        # only when comparing right-handed frames: map canonical (x, y, z_palm) explicitly!
        f_src = np.column_stack([
            np.array([1.0, 0.0, 0.0]),
            np.array([0.0, -1.0, 0.0]),
            np.array([0.0, 0.0, -1.0]),
        ])
    f_dst = _wrist_frame(target_hand)
    # Verify handedness match; if target wrist frame flips thumb side on right hand, reflect via proper M.
    if s_side == "r":
        # Flip sign on Y so thumb-side aligns in right-handed frame.
        across = target_hand.skeleton.heads[target_hand.fingers[0].joints[0]] - target_hand.skeleton.heads[target_hand.fingers[-1].joints[0]]
        if float(f_dst[:, 1] @ across) > 0.0:
            # Target frame has +Y=thumb, +Z=cross(x,y). Make source match (+X=axis, +Y=thumb, +Z=cross(x,y)=+Z).
            f_src = np.eye(3, dtype=np.float64)
    # Ensure det=+1 on both frames.
    if np.linalg.det(f_src) < 0.0:
        f_src[:, 2] = -f_src[:, 2]
    if np.linalg.det(f_dst) < 0.0:
        f_dst[:, 2] = -f_dst[:, 2]

    r_align = f_dst @ f_src.T  # proper rotation (det=+1) from source wrist space to target armature space
    r_hand_rest = target_hand.skeleton.rest_rotation[target_hand.bone]

    inf = float(np.clip(influence, 0.0, 1.0))
    lim_rad = math.radians(max(5.0, float(limit_deg)))
    n_frames = q_mats.shape[0]
    out_q = np.zeros((n_frames, 4), dtype=np.float64)
    max_clamped = 0.0
    prev_q = None

    for fi in range(n_frames):
        d_src = b0.T @ q_mats[fi]
        a_src = r0 @ d_src @ r0.T
        # Map into target armature space and scale/clamp rotation angle.
        a_dst = r_align @ a_src @ r_align.T
        q_a = mat3_to_quat_wxyz(a_dst)
        if q_a[0] < 0.0:
            q_a = -q_a
        ang = 2.0 * math.acos(min(1.0, max(-1.0, float(q_a[0]))))
        scaled = ang * inf
        if scaled > lim_rad:
            max_clamped = max(max_clamped, math.degrees(scaled - lim_rad))
            scaled = lim_rad
        v = q_a[1:]
        vn = float(np.linalg.norm(v))
        if vn > 1e-8 and scaled > 1e-8:
            a_lim = axis_angle(v / vn, scaled)
        else:
            a_lim = np.eye(3, dtype=np.float64)
        # Convert to target hand bone-local basis delta (R_rest^T @ A_dst @ R_rest).
        b_local = r_hand_rest.T @ a_lim @ r_hand_rest
        q_loc = mat3_to_quat_wxyz(b_local)
        if prev_q is not None and float(np.dot(prev_q, q_loc)) < 0.0:
            q_loc = -q_loc
        out_q[fi] = q_loc
        prev_q = q_loc

    return out_q, round(max_clamped, 2)


def retarget_hand_motion(source_rig, target_hand, finger_quats_xyzw, *,
                         strength=1.0, compensate_rest_curl=True, clamp_to_limits=True):
    """Retarget a sequence of source finger rotations onto ``target_hand``.

    Returns ``{"joint_indices", "joint_names", "basis_quats_wxyz" (N, J, 4),
    "posed_matrices" (N, B, 4, 4), "max_clamped_deg", "clamped_axes", "rest_curl_offset_deg"}``.
    """
    src_angles = extract_anatomical_angles(source_rig, finger_quats_xyzw)  # (N, 15, 3)
    n_frames = src_angles.shape[0]
    skel = target_hand.skeleton
    dst_frames = HR.joint_frames(target_hand)
    dst_limits = HR.limits_for(target_hand)

    src_curls = _rest_curl_profile(source_rig["hand"])
    dst_curls = _rest_curl_profile(target_hand)

    # Map each target hand digit joint -> Handcraft slot index (0..14).
    angelo_to_slot_base = {"index": 0, "middle": 3, "ring": 6, "little": 9, "thumb": 12}
    joint_map = []  # (bone_idx, role, seg_idx, src_slot)
    for digit in target_hand.digits:
        base = angelo_to_slot_base.get(digit.role)
        if base is None:
            continue
        for seg_i, bone_idx in enumerate(digit.joints):
            if seg_i < 3:
                joint_map.append((bone_idx, digit.role, seg_i, base + seg_i))

    joint_indices = [m[0] for m in joint_map]
    joint_names = [skel.names[idx] for idx in joint_indices]
    n_j = len(joint_indices)
    basis_quats = np.zeros((n_frames, n_j, 4), dtype=np.float64)
    posed_all = np.zeros((n_frames, len(skel.names), 4, 4), dtype=np.float64)

    max_clamped = 0.0
    clamped_axes = {}
    curl_offsets = {}
    st = float(np.clip(strength, 0.0, 1.5))

    for bone_idx, role, seg_i, _slot in joint_map:
        if compensate_rest_curl and seg_i > 0:
            diff = dst_curls.get((role, seg_i), 0.0) - src_curls.get((role, seg_i), 0.0)
            curl_offsets[skel.names[bone_idx]] = round(diff, 2)
        else:
            curl_offsets[skel.names[bone_idx]] = 0.0

    prev_quats = [None] * n_j
    for fi in range(n_frames):
        rels = {}
        for ji, (bone_idx, role, seg_i, slot) in enumerate(joint_map):
            f_deg, s_deg, t_deg = src_angles[fi, slot] * st
            f_deg -= curl_offsets[skel.names[bone_idx]]
            if clamp_to_limits:
                lim = dst_limits[bone_idx]
                raw = (f_deg, s_deg, t_deg)
                clamped = HR.clamp(raw, lim)
                for ax_i, ax_name in enumerate(HR.AXES):
                    delta = abs(raw[ax_i] - clamped[ax_i])
                    if delta > 0.5:
                        max_clamped = max(max_clamped, delta)
                        key = f"{skel.names[bone_idx]}.{ax_name}"
                        clamped_axes[key] = round(max(clamped_axes.get(key, 0.0), delta), 1)
                f_deg, s_deg, t_deg = clamped
            rels[bone_idx] = HR.joint_rotation(dst_frames[bone_idx], f_deg, s_deg, t_deg)

        bases_out = {}
        posed = HR.forward_kinematics(skel, target_hand.bone, rels, bases=bases_out)
        for ji, (bone_idx, _role, _seg_i, _slot) in enumerate(joint_map):
            b_rot = bases_out[bone_idx]
            q_wxyz = mat3_to_quat_wxyz(b_rot)
            if prev_quats[ji] is not None and float(np.dot(prev_quats[ji], q_wxyz)) < 0.0:
                q_wxyz = -q_wxyz
            basis_quats[fi, ji] = q_wxyz
            prev_quats[ji] = q_wxyz
        posed_all[fi] = posed

    return {
        "joint_indices": joint_indices,
        "joint_names": joint_names,
        "basis_quats_wxyz": basis_quats,
        "posed_matrices": posed_all,
        "max_clamped_deg": round(max_clamped, 2),
        "clamped_axes": clamped_axes,
        "rest_curl_offset_deg": curl_offsets,
    }


def apply_blend_envelope(basis_quats_wxyz, blend_in_frames=4, blend_out_frames=4):
    """Smoothstep-blend the start and end of a finger quaternion sequence from/to identity."""
    out = np.asarray(basis_quats_wxyz, dtype=np.float64).copy()
    n = out.shape[0]
    ident = np.zeros_like(out[0])
    ident[..., 0] = 1.0
    bi = max(0, min(int(blend_in_frames), n // 2))
    bo = max(0, min(int(blend_out_frames), n // 2))
    for i in range(bi):
        u = (i + 1) / float(bi + 1)
        w = u * u * (3.0 - 2.0 * u)
        q = (1.0 - w) * ident + w * out[i]
        out[i] = q / np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-12)
    for i in range(bo):
        idx = n - 1 - i
        u = (i + 1) / float(bo + 1)
        w = u * u * (3.0 - 2.0 * u)
        q = (1.0 - w) * ident + w * out[idx]
        out[idx] = q / np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-12)
    return out
