# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy biomechanical 3D studio pose solver, analytical contact IK, 14-capsule clearance & CoM verifier.

Compiles any pose from ``pose_bank_data`` into canonical Z-up (facing -Y, +X Left) 24-body-joint world
rotations, joint positions, support-grounded root offsets, coupled L/R hand presets, and quantitative
biomechanical quality metrics (AAOS ROM compliance, CoM balance, ground gap, self-collision checks).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .pose_bank_data import STARTER_POSE_BANK, get_starter_pose

# Canonical 24-joint humanoid body skeleton (Z-up, facing -Y, +X Left, meters, soles at Z=0).
# Matches Angelo's GNM Body v4.0 / Rigify / mono_pose proportions.
BODY_JOINTS: tuple[tuple[str, str | None, tuple[float, float, float]], ...] = (
    ("Hips", None, (0.0, 0.0, 0.94)),
    ("Spine", "Hips", (0.0, 0.0, 0.11)),
    ("Chest", "Spine", (0.0, 0.0, 0.13)),
    ("UpperChest", "Chest", (0.0, 0.0, 0.14)),
    ("Neck", "UpperChest", (0.0, 0.0, 0.12)),
    ("Head", "Neck", (0.0, 0.0, 0.10)),
    ("LeftShoulder", "UpperChest", (0.055, 0.0, 0.085)),
    ("LeftUpperArm", "LeftShoulder", (0.125, 0.0, 0.015)),
    ("LeftLowerArm", "LeftUpperArm", (0.0, 0.0, -0.285)),
    ("LeftHand", "LeftLowerArm", (0.0, 0.0, -0.255)),
    ("RightShoulder", "UpperChest", (-0.055, 0.0, 0.085)),
    ("RightUpperArm", "RightShoulder", (-0.125, 0.0, 0.015)),
    ("RightLowerArm", "RightUpperArm", (0.0, 0.0, -0.285)),
    ("RightHand", "RightLowerArm", (0.0, 0.0, -0.255)),
    ("LeftUpperLeg", "Hips", (0.095, 0.0, -0.045)),
    ("LeftLowerLeg", "LeftUpperLeg", (0.0, 0.0, -0.425)),
    ("LeftFoot", "LeftLowerLeg", (0.0, 0.0, -0.405)),
    ("LeftToes", "LeftFoot", (0.0, -0.135, -0.065)),
    ("RightUpperLeg", "Hips", (-0.095, 0.0, -0.045)),
    ("RightLowerLeg", "RightUpperLeg", (0.0, 0.0, -0.425)),
    ("RightFoot", "RightLowerLeg", (0.0, 0.0, -0.405)),
    ("RightToes", "RightFoot", (0.0, -0.135, -0.065)),
)

ROLE_NAMES: tuple[str, ...] = tuple(row[0] for row in BODY_JOINTS)
ROLE_INDEX: dict[str, int] = {nm: i for i, nm in enumerate(ROLE_NAMES)}
ROLE_PARENTS: tuple[int, ...] = tuple(-1 if row[1] is None else ROLE_INDEX[row[1]] for row in BODY_JOINTS)
ROLE_OFFSETS: np.ndarray = np.array([row[2] for row in BODY_JOINTS], dtype=np.float64)

# Tip offsets for leaf segments (for ground contact, capsules, and CoM calculation)
_LEAF_TIPS: dict[str, np.ndarray] = {
    "Head": np.array((0.0, 0.0, 0.19), dtype=np.float64),
    "LeftHand": np.array((0.0, 0.0, -0.16), dtype=np.float64),
    "RightHand": np.array((0.0, 0.0, -0.16), dtype=np.float64),
    "LeftToes": np.array((0.0, -0.065, 0.0), dtype=np.float64),
    "RightToes": np.array((0.0, -0.065, 0.0), dtype=np.float64),
}

# Canonical rest directions (matching anatomical straight-down arms & vertical legs, facing -Y)
def _compute_rest_dirs() -> dict[str, np.ndarray]:
    children: dict[int, list[int]] = {i: [] for i in range(len(ROLE_NAMES))}
    for j, p in enumerate(ROLE_PARENTS):
        if p >= 0:
            children[p].append(j)
    out: dict[str, np.ndarray] = {}
    for i, nm in enumerate(ROLE_NAMES):
        if nm in _LEAF_TIPS:
            v = _LEAF_TIPS[nm].copy()
        elif nm in ("Hips", "Spine", "Chest", "UpperChest", "Neck"):
            v = np.array((0.0, 0.0, 1.0), dtype=np.float64)
        else:
            ch = children[i]
            v = np.mean([ROLE_OFFSETS[c] for c in ch], axis=0) if ch else ROLE_OFFSETS[i].copy()
        n = float(np.linalg.norm(v))
        out[nm] = (v / n) if n > 1e-9 else np.array((0.0, 0.0, 1.0), dtype=np.float64)
    return out


CANONICAL_REST_DIRS: dict[str, np.ndarray] = _compute_rest_dirs()
CANONICAL_HIP_HEIGHT_M: float = 0.94

# Segment mass fractions (de Leva 1996) for CoM balance verification
_SEG_MASS: tuple[tuple[str, str | None, float], ...] = (
    ("Hips", "Spine", 0.112),
    ("Spine", "Chest", 0.145),
    ("Chest", "UpperChest", 0.135),
    ("UpperChest", "Neck", 0.075),
    ("Head", None, 0.069),
    ("LeftUpperArm", "LeftLowerArm", 0.027),
    ("LeftLowerArm", "LeftHand", 0.016),
    ("LeftHand", None, 0.006),
    ("RightUpperArm", "RightLowerArm", 0.027),
    ("RightLowerArm", "RightHand", 0.016),
    ("RightHand", None, 0.006),
    ("LeftUpperLeg", "LeftLowerLeg", 0.142),
    ("LeftLowerLeg", "LeftFoot", 0.043),
    ("LeftFoot", "LeftToes", 0.014),
    ("RightUpperLeg", "RightLowerLeg", 0.142),
    ("RightLowerLeg", "RightFoot", 0.043),
    ("RightFoot", "RightToes", 0.014),
)

# 14-capsule body collision approximation: (tag, start_role, end_role_or_tip, radius_m)
_CAPSULES: tuple[tuple[str, str, str | None, float], ...] = (
    ("pelvis", "Hips", "Spine", 0.105),
    ("torso", "Chest", "UpperChest", 0.112),
    ("head", "Head", None, 0.090),
    ("arm_l", "LeftUpperArm", "LeftLowerArm", 0.042),
    ("forearm_l", "LeftLowerArm", "LeftHand", 0.034),
    ("hand_l", "LeftHand", None, 0.030),
    ("arm_r", "RightUpperArm", "RightLowerArm", 0.042),
    ("forearm_r", "RightLowerArm", "RightHand", 0.034),
    ("hand_r", "RightHand", None, 0.030),
    ("thigh_l", "LeftUpperLeg", "LeftLowerLeg", 0.068),
    ("shin_l", "LeftLowerLeg", "LeftFoot", 0.045),
    ("thigh_r", "RightUpperLeg", "RightLowerLeg", 0.068),
    ("shin_r", "RightLowerLeg", "RightFoot", 0.045),
)

# Adjacent/parent-child capsule pairs that naturally touch and are never collisions
_ADJACENT_CAPSULES: frozenset[frozenset[str]] = frozenset({
    frozenset({"pelvis", "torso"}),
    frozenset({"pelvis", "thigh_l"}),
    frozenset({"pelvis", "thigh_r"}),
    frozenset({"torso", "head"}),
    frozenset({"torso", "arm_l"}),
    frozenset({"torso", "arm_r"}),
    frozenset({"arm_l", "forearm_l"}),
    frozenset({"forearm_l", "hand_l"}),
    frozenset({"arm_r", "forearm_r"}),
    frozenset({"forearm_r", "hand_r"}),
    frozenset({"thigh_l", "shin_l"}),
    frozenset({"thigh_r", "shin_r"}),
    frozenset({"thigh_l", "thigh_r"}),
    frozenset({"shin_l", "shin_r"}),
})


def _rx(deg: float) -> np.ndarray:
    a = math.radians(float(deg))
    c, s = math.cos(a), math.sin(a)
    return np.array(((1.0, 0.0, 0.0), (0.0, c, -s), (0.0, s, c)), dtype=np.float64)


def _ry(deg: float) -> np.ndarray:
    a = math.radians(float(deg))
    c, s = math.cos(a), math.sin(a)
    return np.array(((c, 0.0, s), (0.0, 1.0, 0.0), (-s, 0.0, c)), dtype=np.float64)


def _rz(deg: float) -> np.ndarray:
    a = math.radians(float(deg))
    c, s = math.cos(a), math.sin(a)
    return np.array(((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0)), dtype=np.float64)


def _rot_axis(axis: np.ndarray, rad: float) -> np.ndarray:
    n = float(np.linalg.norm(axis))
    if n < 1e-12 or abs(rad) < 1e-12:
        return np.eye(3, dtype=np.float64)
    ux, uy, uz = (axis / n).tolist()
    c, s = math.cos(rad), math.sin(rad)
    t = 1.0 - c
    return np.array((
        (t * ux * ux + c, t * ux * uy - s * uz, t * ux * uz + s * uy),
        (t * ux * uy + s * uz, t * uy * uy + c, t * uy * uz - s * ux),
        (t * ux * uz - s * uy, t * uy * uz + s * ux, t * uz * uz + c),
    ), dtype=np.float64)


def _rot_between(v_from: np.ndarray, v_to: np.ndarray) -> np.ndarray:
    n0, n1 = float(np.linalg.norm(v_from)), float(np.linalg.norm(v_to))
    if n0 < 1e-9 or n1 < 1e-9:
        return np.eye(3, dtype=np.float64)
    a, b = v_from / n0, v_to / n1
    dot = float(np.clip(np.dot(a, b), -1.0, 1.0))
    if dot > 0.999999:
        return np.eye(3, dtype=np.float64)
    if dot < -0.999999:
        orth = np.cross(a, np.array((1.0, 0.0, 0.0)))
        if float(np.linalg.norm(orth)) < 1e-4:
            orth = np.cross(a, np.array((0.0, 1.0, 0.0)))
        return _rot_axis(orth, math.pi)
    axis = np.cross(a, b)
    return _rot_axis(axis, math.acos(dot))


def _clamp(v: float, lo: float, hi: float) -> float:
    return float(max(lo, min(hi, float(v))))


def _rot_pry(pitch: float, roll: float, yaw: float) -> np.ndarray:
    """Intrinsic anatomical rotation: yaw (Z) -> roll (Y) -> pitch (X)."""
    return _rz(yaw) @ _ry(roll) @ _rx(pitch)


def _compute_fk(local_rots: dict[str, np.ndarray], root_pos: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Forward kinematics returning ``(positions [J, 3], world_rots [J, 3, 3])``."""
    n = len(ROLE_NAMES)
    pos = np.zeros((n, 3), dtype=np.float64)
    wrot = np.zeros((n, 3, 3), dtype=np.float64)
    for i, nm in enumerate(ROLE_NAMES):
        p = ROLE_PARENTS[i]
        lr = local_rots.get(nm, np.eye(3, dtype=np.float64))
        if p < 0:
            pos[i] = root_pos
            wrot[i] = lr
        else:
            pos[i] = pos[p] + wrot[p] @ ROLE_OFFSETS[i]
            wrot[i] = wrot[p] @ lr
    return pos, wrot


def _solve_2bone_arm_ik(
    pos: np.ndarray,
    wrot: np.ndarray,
    local_rots: dict[str, np.ndarray],
    side: str,
    target_world: np.ndarray,
) -> None:
    """Closed-form analytical 2-bone arm IK preserving the pose's FK elbow bend plane."""
    u_nm, l_nm, h_nm = f"{side}UpperArm", f"{side}LowerArm", f"{side}Hand"
    p_nm = f"{side}Shoulder"
    iu, il, ih, ip = ROLE_INDEX[u_nm], ROLE_INDEX[l_nm], ROLE_INDEX[h_nm], ROLE_INDEX[p_nm]

    sh = pos[iu].copy()
    el = pos[il].copy()
    wr = pos[ih].copy()
    l1 = float(np.linalg.norm(ROLE_OFFSETS[il]))
    l2 = float(np.linalg.norm(ROLE_OFFSETS[ih]))
    if l1 < 1e-4 or l2 < 1e-4:
        return

    to_t = target_world - sh
    dist = float(np.linalg.norm(to_t))
    min_d = abs(l1 - l2) + 0.04
    max_d = (l1 + l2) * 0.985
    if dist < 1e-5:
        return
    d_clamped = _clamp(dist, min_d, max_d)
    dir_t = to_t / dist

    # Pole hint comes from FK elbow direction so the elbow keeps its authored anatomical orientation!
    cur_vec = wr - sh
    cur_n = float(np.linalg.norm(cur_vec))
    cur_dir = (cur_vec / cur_n) if cur_n > 1e-5 else dir_t
    pole = (el - sh) - np.dot(el - sh, cur_dir) * cur_dir
    if float(np.linalg.norm(pole)) < 1e-4:
        sgn = 1.0 if side == "Left" else -1.0
        pole = np.array((sgn * 0.5, 0.85, -0.15), dtype=np.float64)
    pole = pole - np.dot(pole, dir_t) * dir_t
    if float(np.linalg.norm(pole)) < 1e-4:
        pole = np.cross(dir_t, np.array((0.0, 0.0, 1.0)))
    pole = pole / max(float(np.linalg.norm(pole)), 1e-9)

    cos_a = _clamp((l1 * l1 + d_clamped * d_clamped - l2 * l2) / (2.0 * l1 * d_clamped), -1.0, 1.0)
    sin_a = math.sqrt(max(0.0, 1.0 - cos_a * cos_a))
    new_el = sh + l1 * (cos_a * dir_t + sin_a * pole)
    new_wr = sh + d_clamped * dir_t

    old_u_dir = (el - sh) / max(float(np.linalg.norm(el - sh)), 1e-9)
    new_u_dir = (new_el - sh) / max(float(np.linalg.norm(new_el - sh)), 1e-9)
    du = _rot_between(old_u_dir, new_u_dir)
    new_wu = du @ wrot[iu]

    new_l_dir = (new_wr - new_el) / max(float(np.linalg.norm(new_wr - new_el)), 1e-9)
    # Roll humerus around new_u_dir so its anatomical elbow hinge (+X) aligns cleanly with the IK bend plane
    # (prevents IK targets from introducing unnatural sideways elbow valgus!).
    bend_axis = -np.cross(new_u_dir, new_l_dir)
    b_norm = float(np.linalg.norm(bend_axis))
    r_roll = np.eye(3, dtype=np.float64)
    if b_norm > 0.08:
        des_x = bend_axis / b_norm
        cur_x = new_wu @ np.array((1.0, 0.0, 0.0), dtype=np.float64)
        cur_x = cur_x - np.dot(cur_x, new_u_dir) * new_u_dir
        des_x = des_x - np.dot(des_x, new_u_dir) * new_u_dir
        if float(np.linalg.norm(cur_x)) > 1e-4 and float(np.linalg.norm(des_x)) > 1e-4:
            r_roll = _rot_between(cur_x, des_x)
            new_wu = r_roll @ new_wu

    old_l_dir = r_roll @ (du @ (wr - el))
    old_l_dir = old_l_dir / max(float(np.linalg.norm(old_l_dir)), 1e-9)
    dl = _rot_between(old_l_dir, new_l_dir)
    new_wl = dl @ (r_roll @ du @ wrot[il])

    local_rots[u_nm] = wrot[ip].T @ new_wu
    local_rots[l_nm] = new_wu.T @ new_wl


def _solve_2bone_leg_ik(
    pos: np.ndarray,
    wrot: np.ndarray,
    local_rots: dict[str, np.ndarray],
    side: str,
    target_ankle_world: np.ndarray,
) -> bool:
    """Closed-form analytical 2-bone leg IK preserving anatomical knee-forward bend plane."""
    u_nm, l_nm, f_nm = f"{side}UpperLeg", f"{side}LowerLeg", f"{side}Foot"
    iu, il, ift, ip = ROLE_INDEX[u_nm], ROLE_INDEX[l_nm], ROLE_INDEX[f_nm], ROLE_INDEX["Hips"]

    hip = pos[iu].copy()
    knee = pos[il].copy()
    ank = pos[ift].copy()
    l1 = float(np.linalg.norm(ROLE_OFFSETS[il]))
    l2 = float(np.linalg.norm(ROLE_OFFSETS[ift]))
    if l1 < 1e-4 or l2 < 1e-4:
        return False

    to_t = target_ankle_world - hip
    dist = float(np.linalg.norm(to_t))
    max_d = (l1 + l2) * 0.996
    min_d = abs(l1 - l2) + 0.06
    if dist < 1e-5 or dist > max_d + 0.002:
        return False
    d_clamped = _clamp(dist, min_d, max_d)
    dir_t = to_t / dist

    # Pole points forward along thigh's natural knee direction (never bending knee backward!)
    cur_vec = ank - hip
    cur_n = float(np.linalg.norm(cur_vec))
    cur_dir = (cur_vec / cur_n) if cur_n > 1e-5 else dir_t
    pole = (knee - hip) - np.dot(knee - hip, cur_dir) * cur_dir
    if float(np.linalg.norm(pole)) < 0.02:
        pole = wrot[iu] @ np.array((0.0, -1.0, 0.0), dtype=np.float64)
    pole = pole - np.dot(pole, dir_t) * dir_t
    if float(np.linalg.norm(pole)) < 1e-4:
        pole = np.array((0.0, -1.0, 0.0), dtype=np.float64)
    pole = pole / max(float(np.linalg.norm(pole)), 1e-9)

    cos_a = _clamp((l1 * l1 + d_clamped * d_clamped - l2 * l2) / (2.0 * l1 * d_clamped), -1.0, 1.0)
    sin_a = math.sqrt(max(0.0, 1.0 - cos_a * cos_a))
    new_knee = hip + l1 * (cos_a * dir_t + sin_a * pole)
    new_ank = hip + d_clamped * dir_t

    old_u_dir = (knee - hip) / max(float(np.linalg.norm(knee - hip)), 1e-9)
    new_u_dir = (new_knee - hip) / max(float(np.linalg.norm(new_knee - hip)), 1e-9)
    du = _rot_between(old_u_dir, new_u_dir)
    new_wu = du @ wrot[iu]

    old_l_dir = du @ (ank - knee)
    old_l_dir = old_l_dir / max(float(np.linalg.norm(old_l_dir)), 1e-9)
    new_l_dir = (new_ank - new_knee) / max(float(np.linalg.norm(new_ank - new_knee)), 1e-9)
    dl = _rot_between(old_l_dir, new_l_dir)
    new_wl = dl @ (du @ wrot[il])

    local_rots[u_nm] = wrot[ip].T @ new_wu
    local_rots[l_nm] = new_wu.T @ new_wl
    return True


def _foot_sole_lowest_z(pos: np.ndarray, wrot: np.ndarray, side: str) -> float:
    af = pos[ROLE_INDEX[f"{side}Foot"]]
    tf = pos[ROLE_INDEX[f"{side}Toes"]]
    tip = tf + wrot[ROLE_INDEX[f"{side}Toes"]] @ _LEAF_TIPS[f"{side}Toes"]
    heel = af + wrot[ROLE_INDEX[f"{side}Foot"]] @ np.array((0.0, 0.04, -0.065))
    return min(float(heel[2]), float(tf[2]), float(tip[2]))


def _solve_feet_orientations(pos: np.ndarray, wrot: np.ndarray, local_rots: dict[str, np.ndarray], leg_l, leg_r) -> None:
    for side, leg in (("Left", leg_l), ("Right", leg_r)):
        _fl, _ab, _to, _kn, fmode, fpitch = leg
        shin_r = wrot[ROLE_INDEX[f"{side}LowerLeg"]]
        shin_fwd = shin_r @ np.array((0.0, -1.0, 0.0))
        horiz_yaw = math.atan2(shin_fwd[0], -shin_fwd[1]) if math.hypot(shin_fwd[0], shin_fwd[1]) > 1e-4 else 0.0
        if fmode == "FLAT":
            desired_foot_w = _rz(math.degrees(horiz_yaw))
            local_rots[f"{side}Foot"] = shin_r.T @ desired_foot_w
            local_rots[f"{side}Toes"] = np.eye(3, dtype=np.float64)
        elif fmode in ("HEEL_LIFT", "TIPTOE"):
            lift = _clamp(fpitch if abs(fpitch) > 1.0 else (34.0 if fmode == "TIPTOE" else 20.0), 8.0, 58.0)
            desired_foot_w = _rz(math.degrees(horiz_yaw)) @ _rx(lift)
            local_rots[f"{side}Foot"] = shin_r.T @ desired_foot_w
            local_rots[f"{side}Toes"] = _rx(-lift * 0.85)
        elif fmode == "KNEEL_TOES":
            lift = _clamp(fpitch if abs(fpitch) > 1.0 else 38.0, 15.0, 62.0)
            local_rots[f"{side}Foot"] = _rx(-lift * 0.45)
            local_rots[f"{side}Toes"] = _rx(-lift * 0.75)
        elif fmode in ("POINTED", "KNEEL_FLAT", "RELAXED"):
            pf = _clamp(fpitch if abs(fpitch) > 1.0 else (55.0 if fmode == "KNEEL_FLAT" else (36.0 if fmode == "POINTED" else 14.0)), 0.0, 72.0)
            local_rots[f"{side}Foot"] = _rx(pf)
            local_rots[f"{side}Toes"] = _rx(pf * 0.15)


def _resolve_landmark(code: str, offset: tuple[float, float, float], pos: np.ndarray, wrot: np.ndarray) -> np.ndarray | None:
    """Resolve an anatomical landmark on the posed skeleton for precision contact IK."""
    off = np.asarray(offset, dtype=np.float64)
    hips_r = wrot[ROLE_INDEX["Hips"]]
    chest_r = wrot[ROLE_INDEX["UpperChest"]]
    head_r = wrot[ROLE_INDEX["Head"]]
    hips_p = pos[ROLE_INDEX["Hips"]]
    chest_p = pos[ROLE_INDEX["UpperChest"]]
    head_p = pos[ROLE_INDEX["Head"]]

    if code == "HIP_L":
        return hips_p + hips_r @ (np.array((0.155, -0.01, 0.045)) + off)
    if code == "HIP_R":
        return hips_p + hips_r @ (np.array((-0.155, -0.01, 0.045)) + off)
    if code == "CHIN":
        return head_p + head_r @ (np.array((0.0, -0.095, 0.015)) + off)
    if code == "CHEEK_L":
        return head_p + head_r @ (np.array((0.075, -0.07, 0.055)) + off)
    if code == "CHEEK_R":
        return head_p + head_r @ (np.array((-0.075, -0.07, 0.055)) + off)
    if code == "BACK_HEAD":
        return head_p + head_r @ (np.array((0.0, 0.085, 0.115)) + off)
    if code == "COLLAR_L":
        return chest_p + chest_r @ (np.array((0.075, -0.08, 0.08)) + off)
    if code == "COLLAR_R":
        return chest_p + chest_r @ (np.array((-0.075, -0.08, 0.08)) + off)
    if code == "CHEST_CENTER":
        return chest_p + chest_r @ (np.array((0.0, -0.10, 0.01)) + off)
    if code == "THIGH_L":
        p = 0.55 * pos[ROLE_INDEX["LeftUpperLeg"]] + 0.45 * pos[ROLE_INDEX["LeftLowerLeg"]]
        return p + hips_r @ off
    if code == "THIGH_R":
        p = 0.55 * pos[ROLE_INDEX["RightUpperLeg"]] + 0.45 * pos[ROLE_INDEX["RightLowerLeg"]]
        return p + hips_r @ off
    if code == "KNEE_L":
        return pos[ROLE_INDEX["LeftLowerLeg"]] + hips_r @ off
    if code == "KNEE_R":
        return pos[ROLE_INDEX["RightLowerLeg"]] + hips_r @ off
    if code == "FLOOR_FRONT":
        # Anchor directly to floor plane Z = 0 relative to hips XY
        return np.array((hips_p[0] + off[0], hips_p[1] + off[1], max(0.03, off[2])), dtype=np.float64)
    return None


def _seg_seg_dist(a0: np.ndarray, a1: np.ndarray, b0: np.ndarray, b1: np.ndarray) -> float:
    """Exact Euclidean distance between two 3D line segments."""
    u, v, w = a1 - a0, b1 - b0, a0 - b0
    a = float(np.dot(u, u))
    b = float(np.dot(u, v))
    c = float(np.dot(v, v))
    d = float(np.dot(u, w))
    e = float(np.dot(v, w))
    denom = a * c - b * b
    if denom < 1e-12:
        sc = 0.0
        tc = (e / c) if c > 1e-12 else 0.0
    else:
        sc = _clamp((b * e - c * d) / denom, 0.0, 1.0)
        tc = _clamp((a * e - b * d) / denom, 0.0, 1.0)
    # Re-clamp coupled projection cleanly
    if tc <= 0.0:
        tc = 0.0
        sc = _clamp(-d / a, 0.0, 1.0) if a > 1e-12 else 0.0
    elif tc >= 1.0:
        tc = 1.0
        sc = _clamp((b - d) / a, 0.0, 1.0) if a > 1e-12 else 0.0
    if sc <= 0.0:
        sc = 0.0
        tc = _clamp(e / c, 0.0, 1.0) if c > 1e-12 else 0.0
    elif sc >= 1.0:
        sc = 1.0
        tc = _clamp((e + b) / c, 0.0, 1.0) if c > 1e-12 else 0.0
    diff = w + sc * u - tc * v
    return float(np.linalg.norm(diff))


def _evaluate_self_collisions(
    pos: np.ndarray,
    wrot: np.ndarray,
    exempt_pairs: tuple[tuple[str, str], ...] = (),
) -> list[dict[str, Any]]:
    """Measure interpenetration across the 14 body capsules (excluding adjacent & intentional contact pairs)."""
    exempt = _ADJACENT_CAPSULES | {frozenset((a, b)) for a, b in exempt_pairs}
    segs = []
    for tag, r0, r1, rad in _CAPSULES:
        p0 = pos[ROLE_INDEX[r0]]
        if r1 is None:
            p1 = p0 + wrot[ROLE_INDEX[r0]] @ _LEAF_TIPS[r0]
        else:
            p1 = pos[ROLE_INDEX[r1]]
        segs.append((tag, p0, p1, rad))

    hits = []
    for i in range(len(segs)):
        t_a, a0, a1, ra = segs[i]
        for j in range(i + 1, len(segs)):
            t_b, b0, b1, rb = segs[j]
            if frozenset((t_a, t_b)) in exempt:
                continue
            d = _seg_seg_dist(a0, a1, b0, b1)
            pen = (ra + rb) - d
            if pen > 0.015:  # > 15 mm overlap flags genuine clipping
                hits.append({"pair": (t_a, t_b), "penetration_mm": round(pen * 1000.0, 1)})
    return hits


def _evaluate_duo_collisions(
    pos_a: np.ndarray,
    wrot_a: np.ndarray,
    pos_b: np.ndarray,
    wrot_b: np.ndarray,
    offset_b: np.ndarray,
    yaw_b_deg: float,
    shared_hand_link: tuple[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Measure all 14x14 inter-character capsule collisions between Actor A and Actor B in world space."""
    rb_mat = _rz(yaw_b_deg)

    def _world_segs(pos, wrot, is_b: bool):
        out = []
        for tag, r0, r1, rad in _CAPSULES:
            p0 = pos[ROLE_INDEX[r0]]
            p1 = (p0 + wrot[ROLE_INDEX[r0]] @ _LEAF_TIPS[r0]) if r1 is None else pos[ROLE_INDEX[r1]]
            if is_b:
                p0 = offset_b + rb_mat @ p0
                p1 = offset_b + rb_mat @ p1
            out.append((tag, p0, p1, rad))
        return out

    segs_a = _world_segs(pos_a, wrot_a, False)
    segs_b = _world_segs(pos_b, wrot_b, True)

    clasp_exempt: set[tuple[str, str]] = set()
    trim_forearms: set[tuple[str, str]] = set()
    if shared_hand_link:
        ha, hb = shared_hand_link
        fa = "forearm_l" if ha == "hand_l" else "forearm_r"
        fb = "forearm_l" if hb == "hand_l" else "forearm_r"
        # Intentional palm-to-palm clasp touches at the wrist junction; still audit proximal 70% of forearms!
        clasp_exempt.update({(ha, hb), (fa, hb), (ha, fb)})
        trim_forearms.add((fa, fb))

    hits = []
    for ta, a0, a1, ra in segs_a:
        for tb, b0, b1, rb in segs_b:
            if (ta, tb) in clasp_exempt:
                continue
            sa0, sa1, sb0, sb1 = a0, a1, b0, b1
            if (ta, tb) in trim_forearms:
                sa1 = a0 + 0.68 * (a1 - a0)
                sb1 = b0 + 0.68 * (b1 - b0)
            d = _seg_seg_dist(sa0, sa1, sb0, sb1)
            pen = (ra + rb) - d
            if pen > 0.015:
                hits.append({"pair": (f"A:{ta}", f"B:{tb}"), "penetration_mm": round(pen * 1000.0, 1)})
    return hits


def _compute_com(pos: np.ndarray, wrot: np.ndarray) -> np.ndarray:
    num = np.zeros(3, dtype=np.float64)
    den = 0.0
    for r0, r1, mass in _SEG_MASS:
        p0 = pos[ROLE_INDEX[r0]]
        if r1 is None:
            p1 = p0 + wrot[ROLE_INDEX[r0]] @ _LEAF_TIPS[r0]
        else:
            p1 = pos[ROLE_INDEX[r1]]
        num += 0.5 * (p0 + p1) * mass
        den += mass
    return num / max(den, 1e-9)


def _hull_2d(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    uniq = sorted({(round(x, 5), round(y, 5)) for x, y in pts})
    if len(uniq) <= 2:
        return uniq

    def _cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lo, hi = [], []
    for p in uniq:
        while len(lo) >= 2 and _cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    for p in reversed(uniq):
        while len(hi) >= 2 and _cross(hi[-2], hi[-1], p) <= 0:
            hi.pop()
        hi.append(p)
    return lo[:-1] + hi[:-1]


def _point_in_hull_margin(px: float, py: float, hull: list[tuple[float, float]]) -> tuple[bool, float]:
    if len(hull) < 3:
        if not hull:
            return False, -1.0
        dmin = min(math.hypot(px - hx, py - hy) for hx, hy in hull)
        return dmin <= 0.08, 0.08 - dmin
    min_sd = 1e9
    for i in range(len(hull)):
        x0, y0 = hull[i]
        x1, y1 = hull[(i + 1) % len(hull)]
        ex, ey = x1 - x0, y1 - y0
        elen = max(1e-6, math.hypot(ex, ey))
        sd = ((px - x0) * (-ey) + (py - y0) * ex) / elen
        min_sd = min(min_sd, sd)
    return (min_sd >= 0.0), float(min_sd)


def _contact_lowest_z(pos: np.ndarray, wrot: np.ndarray, support: str) -> float:
    """Compute lowest anatomical contact Z for grounding based on support regime."""
    foot_zs = []
    for side in ("Left", "Right"):
        af = pos[ROLE_INDEX[f"{side}Foot"]]
        tf = pos[ROLE_INDEX[f"{side}Toes"]]
        tip = tf + wrot[ROLE_INDEX[f"{side}Toes"]] @ _LEAF_TIPS[f"{side}Toes"]
        # Heel sits ~6.5 cm below ankle along local foot down
        heel = af + wrot[ROLE_INDEX[f"{side}Foot"]] @ np.array((0.0, 0.04, -0.065))
        foot_zs.extend([float(heel[2]), float(tf[2]), float(tip[2])])

    if support in ("GROUND_FEET", "WALL_LEAN"):
        return min(foot_zs)
    if support == "SEATED_CHAIR":
        # Anchor hips sit-bones cleanly at seat_z (returned as hip offset reference by caller)
        return float(pos[ROLE_INDEX["Hips"]][2]) - 0.11
    if support == "SEATED_FLOOR":
        sit_z = float(pos[ROLE_INDEX["Hips"]][2]) - 0.115
        knees = [float(pos[ROLE_INDEX["LeftLowerLeg"]][2]) - 0.055, float(pos[ROLE_INDEX["RightLowerLeg"]][2]) - 0.055]
        return min(sit_z, *foot_zs, *knees)
    if support == "KNEELING":
        knees = [float(pos[ROLE_INDEX["LeftLowerLeg"]][2]) - 0.055, float(pos[ROLE_INDEX["RightLowerLeg"]][2]) - 0.055]
        return min(*knees, *foot_zs)
    if support == "LYING":
        zs = [float(pos[i, 2]) - 0.085 for i in range(len(ROLE_NAMES))]
        return min(zs)
    return min(foot_zs)


def _solve_single_actor(spec: dict[str, Any], *, mirror: bool = False) -> dict[str, Any]:
    """Compile a single-actor pose spec into canonical world rotations, positions & quality report."""
    # Optional bilateral mirror flips roll, yaw, weight shift, and swaps Left <-> Right limbs/hands/IK!
    m_sgn = -1.0 if mirror else 1.0
    p_pitch, p_roll, p_yaw = spec["pelvis"]
    p_roll *= m_sgn
    p_yaw *= m_sgn
    ws = float(spec["ws"]) * m_sgn
    s_pitch, s_roll, s_yaw = spec["spine"]
    s_roll *= m_sgn
    s_yaw *= m_sgn
    h_pitch, h_roll, h_yaw = spec["head"]
    h_roll *= m_sgn
    h_yaw *= m_sgn

    arm_l = spec["arm_r"] if mirror else spec["arm_l"]
    arm_r = spec["arm_l"] if mirror else spec["arm_r"]
    clav_l = spec["clav_r"] if mirror else spec["clav_l"]
    clav_r = spec["clav_l"] if mirror else spec["clav_r"]
    leg_l = spec["leg_r"] if mirror else spec["leg_l"]
    leg_r = spec["leg_l"] if mirror else spec["leg_r"]
    hand_l = spec["hand_r"] if mirror else spec["hand_l"]
    hand_r = spec["hand_l"] if mirror else spec["hand_r"]

    # AAOS active range-of-motion clamping on every joint
    rom_clamped: list[str] = []

    def _cl(val, lo, hi, tag):
        c = _clamp(val, lo, hi)
        if abs(c - float(val)) > 0.5:
            rom_clamped.append(tag)
        return c

    local_rots: dict[str, np.ndarray] = {}
    local_rots["Hips"] = _rot_pry(_cl(p_pitch, -95, 95, "hips_p"), _cl(p_roll, -95, 95, "hips_r"), _cl(p_yaw, -175, 175, "hips_y"))

    # Smooth 3-segment harmonic spine S-curve (28% / 34% / 38%)
    sp_p = _cl(s_pitch, -55, 70, "spine_p")
    sp_r = _cl(s_roll, -40, 40, "spine_r")
    sp_y = _cl(s_yaw, -65, 65, "spine_y")
    for nm, w in (("Spine", 0.28), ("Chest", 0.34), ("UpperChest", 0.38)):
        local_rots[nm] = _rot_pry(sp_p * w, sp_r * w, sp_y * w)

    # Neck (40%) + Head (60%)
    hd_p = _cl(h_pitch, -55, 55, "head_p")
    hd_r = _cl(h_roll, -40, 40, "head_r")
    hd_y = _cl(h_yaw, -75, 75, "head_y")
    local_rots["Neck"] = _rot_pry(hd_p * 0.40, hd_r * 0.40, hd_y * 0.40)
    local_rots["Head"] = _rot_pry(hd_p * 0.60, hd_r * 0.60, hd_y * 0.60)

    # Arms + automatic scapulohumeral clavicle rhythm!
    for side, sgn, arm, clav in (("Left", 1.0, arm_l, clav_l), ("Right", -1.0, arm_r, clav_r)):
        flex, abd, int_rot, elbow, pron, w_flex, w_dev = arm
        flex = _cl(flex, -60, 175, f"{side}_arm_flex")
        abd = _cl(abd, -35, 175, f"{side}_arm_abd")
        int_rot = _cl(int_rot, -85, 95, f"{side}_arm_rot")
        elbow = _cl(elbow, 0, 148, f"{side}_elbow")
        pron = _cl(pron, -80, 85, f"{side}_pron")
        w_flex = _cl(w_flex, -70, 70, f"{side}_wflex")
        w_dev = _cl(w_dev, -25, 35, f"{side}_wdev")

        # Scapulohumeral rhythm: clavicle auto-elevates & protracts whenever arm lifts!
        auto_shrug = min(24.0, 0.20 * max(0.0, abd - 25.0) + 0.14 * max(0.0, flex - 45.0))
        auto_protract = _clamp(0.12 * (flex - 25.0) if flex > 25.0 else 0.10 * flex, -14.0, 16.0)
        shrug = _clamp(auto_shrug + float(clav[0]), -10.0, 28.0)
        protract = _clamp(auto_protract + float(clav[1]), -18.0, 20.0)
        # Clavicle elevation tilts outer shoulder (+Z) via Y rotation (-sgn * shrug); protraction swings forward (-Y) via Z rotation (-sgn * protract)
        local_rots[f"{side}Shoulder"] = _rz(-sgn * protract) @ _ry(-sgn * shrug)

        # Upper arm from straight-down neutral (0, 0, -1): flex (-X), abduct (-sgn * Y), humeral internal twist (-sgn * Z)
        r_upper = _rx(-flex) @ _ry(-sgn * abd) @ _rz(-sgn * int_rot)
        local_rots[f"{side}UpperArm"] = r_upper
        # Strict hinge elbow flexion (-X swings forearm forward toward -Y) + forearm pronation around down axis (-sgn * Z)
        local_rots[f"{side}LowerArm"] = _rx(-elbow) @ _rz(-sgn * pron)
        # Wrist palmar flexion (around local -sgn*Y axis? At neutral palm faces -sgn*X, so curling palm inward toward -sgn*X rotates (0,0,-1) toward -sgn*X -> R_y(+sgn * w_flex)!)
        # Verify: Left (sgn=+1): palm faces -X. R_y(+90°) @ (0,0,-1) = (-1,0,0) = inward toward palm!
        # Right (sgn=-1): palm faces +X. R_y(-90°) @ (0,0,-1) = (+1,0,0) = inward toward palm!
        # Radial/ulnar deviation: thumb is -Y (forward), pinky is +Y (back). Ulnar (+w_dev) bends hand toward +Y -> R_x(+w_dev)!
        local_rots[f"{side}Hand"] = _ry(sgn * w_flex) @ _rx(w_dev)

    # Legs + strict knee hinge.
    # For upright/seated/kneeling poses, decouple thigh orientation from pelvis pitch & roll so
    # contrapposto hip drop or torso hinge rotates cleanly inside the hip sockets without lifting
    # or swinging grounded standing legs into the air! (LYING & AIRBORNE keep full 3D inheritance.)
    support = str(spec["support"])
    upright_hips = support not in ("LYING", "AIRBORNE")
    hips_heading = _rz(_cl(p_yaw, -175, 175, "hips_y_h"))
    hips_r = local_rots["Hips"]

    for side, sgn, leg in (("Left", 1.0, leg_l), ("Right", -1.0, leg_r)):
        flex, abd, turnout, knee, _fmode, _fpitch = leg
        flex = _cl(flex, -65, 130, f"{side}_hip_flex")
        abd = _cl(abd, -25, 78, f"{side}_hip_abd")
        max_turn = 86.0 if flex >= 60.0 else 65.0
        turnout = _cl(turnout, -45, max_turn, f"{side}_hip_turn")
        knee = _cl(knee, 0, 142, f"{side}_knee")
        # True anatomical order: flex (-X) -> abduct (-sgn*Y) -> femoral axial turnout (+sgn*Z along femur)!
        r_thigh = _rx(-flex) @ _ry(-sgn * abd) @ _rz(sgn * turnout)
        if upright_hips:
            local_rots[f"{side}UpperLeg"] = hips_r.T @ (hips_heading @ r_thigh)
        else:
            local_rots[f"{side}UpperLeg"] = r_thigh
        local_rots[f"{side}LowerLeg"] = _rx(knee)
        local_rots[f"{side}Foot"] = np.eye(3, dtype=np.float64)
        local_rots[f"{side}Toes"] = np.eye(3, dtype=np.float64)

    root_pos = np.array((0.0, 0.0, CANONICAL_HIP_HEIGHT_M), dtype=np.float64)
    pos, wrot = _compute_fk(local_rots, root_pos)

    # True biomechanical lateral weight-shift (contrapposto): shift pelvis over the stance foot
    # while keeping planted ankles anchored via analytical leg IK!
    _GROUNDED_MODES = ("FLAT", "HEEL_LIFT", "TIPTOE")
    l_grounded = support in ("GROUND_FEET", "WALL_LEAN") and leg_l[4] in _GROUNDED_MODES
    r_grounded = support in ("GROUND_FEET", "WALL_LEAN") and leg_r[4] in _GROUNDED_MODES
    if support == "GROUND_FEET" and abs(ws) > 0.05 and (l_grounded or r_grounded):
        shift_vec = hips_heading @ np.array((ws * 0.075, 0.0, 0.0), dtype=np.float64)
        # Keep grounded ankles fixed where they stood, move pelvis laterally toward the weight-bearing foot!
        l_ank_t = pos[ROLE_INDEX["LeftFoot"]].copy()
        r_ank_t = pos[ROLE_INDEX["RightFoot"]].copy()
        root_pos_try = root_pos + shift_vec
        pos_try, wrot_try = _compute_fk(local_rots, root_pos_try)
        ok_ws = True
        if l_grounded:
            ok_ws = ok_ws and _solve_2bone_leg_ik(pos_try, wrot_try, local_rots, "Left", l_ank_t)
        if r_grounded:
            ok_ws = ok_ws and _solve_2bone_leg_ik(pos_try, wrot_try, local_rots, "Right", r_ank_t)
        if ok_ws:
            root_pos = root_pos_try
            pos, wrot = _compute_fk(local_rots, root_pos)
        else:
            # Re-solve cleanly without over-stretching
            for side, sgn, leg in (("Left", 1.0, leg_l), ("Right", -1.0, leg_r)):
                flex, abd, turnout, knee, _fm, _fp = leg
                r_thigh = _rx(-flex) @ _ry(-sgn * abd) @ _rz(sgn * turnout)
                local_rots[f"{side}UpperLeg"] = hips_r.T @ (hips_heading @ r_thigh)
                local_rots[f"{side}LowerLeg"] = _rx(knee)
            pos, wrot = _compute_fk(local_rots, root_pos)

    # Optional automatic camera-gaze alignment (turns neck + head naturally toward -Y camera!)
    if spec.get("look_cam"):
        head_fwd = wrot[ROLE_INDEX["Head"]] @ np.array((0.0, -1.0, 0.0))
        cam_yaw = math.degrees(math.atan2(head_fwd[0], -head_fwd[1]))
        corr_yaw = _clamp(-cam_yaw * 0.80, -48.0, 48.0)
        local_rots["Neck"] = _rz(corr_yaw * 0.35) @ local_rots["Neck"]
        local_rots["Head"] = _rz(corr_yaw * 0.65) @ local_rots["Head"]
        pos, wrot = _compute_fk(local_rots, root_pos)

    # Solve exact world-grounded foot & toe orientations from posed shins!
    _solve_feet_orientations(pos, wrot, local_rots, leg_l, leg_r)
    pos, wrot = _compute_fk(local_rots, root_pos)

    # First pass support-plane grounding
    low_z = _contact_lowest_z(pos, wrot, support)
    if support == "SEATED_CHAIR":
        root_pos[2] += (float(spec.get("seat_z", 0.46)) - low_z)
    elif support == "AIRBORNE":
        root_pos[2] += (float(spec.get("air_z", 0.40)) - low_z)
    else:
        root_pos[2] -= low_z
    pos, wrot = _compute_fk(local_rots, root_pos)

    # Dual-foot contact leveling on GROUND_FEET: if both feet are grounded and one hovers slightly
    # (e.g., bent front knee or stride), lower hips slightly and solve both legs to exact Z = 0!
    if l_grounded and r_grounded:
        zl = _foot_sole_lowest_z(pos, wrot, "Left")
        zr = _foot_sole_lowest_z(pos, wrot, "Right")
        gap = abs(zl - zr)
        if 0.004 < gap < 0.22:
            hi_side = "Left" if zl > zr else "Right"
            lo_side = "Right" if zl > zr else "Left"
            hi_ank = pos[ROLE_INDEX[f"{hi_side}Foot"]].copy()
            lo_ank = pos[ROLE_INDEX[f"{lo_side}Foot"]].copy()
            # Try lowering just the higher foot straight down to Z=0 first
            hi_tgt = hi_ank.copy()
            hi_tgt[2] -= max(zl, zr)
            if _solve_2bone_leg_ik(pos, wrot, local_rots, hi_side, hi_tgt):
                pos, wrot = _compute_fk(local_rots, root_pos)
            else:
                # Higher leg is already nearly straight: lower pelvis by gap and bend the lower leg!
                root_drop = gap + 0.006
                root_pos_try = root_pos.copy()
                root_pos_try[2] -= root_drop
                pos_try, wrot_try = _compute_fk(local_rots, root_pos_try)
                lo_tgt = lo_ank.copy()
                lo_tgt[2] -= min(zl, zr)
                hi_tgt2 = hi_ank.copy()
                hi_tgt2[2] -= max(zl, zr)
                ok_lo = _solve_2bone_leg_ik(pos_try, wrot_try, local_rots, lo_side, lo_tgt)
                if ok_lo:
                    _solve_2bone_leg_ik(pos_try, wrot_try, local_rots, hi_side, hi_tgt2)
                    root_pos = root_pos_try
                    pos, wrot = _compute_fk(local_rots, root_pos)
            _solve_feet_orientations(pos, wrot, local_rots, leg_l, leg_r)
            pos, wrot = _compute_fk(local_rots, root_pos)

    # Biomechanical standing CoM balance polish (single-leg & wide-stance poses):
    # gently translate pelvis horizontally toward the grounded support center while keeping planted
    # ankle(s) locked via 2-bone leg IK (only when reachable without knee pop).
    if support == "GROUND_FEET" and (l_grounded or r_grounded):
        for _iter in range(2):
            com_cur = _compute_com(pos, wrot)
            if l_grounded and r_grounded:
                la = pos[ROLE_INDEX["LeftFoot"]].copy()
                ra = pos[ROLE_INDEX["RightFoot"]].copy()
                lt = pos[ROLE_INDEX["LeftToes"]].copy()
                rt = pos[ROLE_INDEX["RightToes"]].copy()
                fpts = []
                for pt in (la, ra, lt, rt):
                    for dx, dy in ((-0.045, -0.04), (0.045, -0.04), (0.045, 0.04), (-0.045, 0.04)):
                        fpts.append((float(pt[0]) + dx, float(pt[1]) + dy))
                bal_ok, marg = _point_in_hull_margin(float(com_cur[0]), float(com_cur[1]), _hull_2d(fpts))
                if bal_ok and marg >= 0.005:
                    break
                tgt_xy = 0.25 * (la[:2] + ra[:2] + lt[:2] + rt[:2])
                err_xy = tgt_xy - com_cur[:2]
                sn = float(np.linalg.norm(err_xy))
                if sn < 0.01:
                    break
                step_xy = err_xy * min(1.0, 0.14 / sn) * 0.65
                root_try = root_pos.copy()
                root_try[0] += step_xy[0]
                root_try[1] += step_xy[1]
                pos_try, wrot_try = _compute_fk(local_rots, root_try)
                saved_l = (local_rots["LeftUpperLeg"].copy(), local_rots["LeftLowerLeg"].copy())
                saved_r = (local_rots["RightUpperLeg"].copy(), local_rots["RightLowerLeg"].copy())
                ok_l = _solve_2bone_leg_ik(pos_try, wrot_try, local_rots, "Left", la)
                ok_r = _solve_2bone_leg_ik(pos_try, wrot_try, local_rots, "Right", ra)
                if ok_l and ok_r:
                    root_pos = root_try
                    pos, wrot = _compute_fk(local_rots, root_pos)
                    _solve_feet_orientations(pos, wrot, local_rots, leg_l, leg_r)
                    pos, wrot = _compute_fk(local_rots, root_pos)
                else:
                    local_rots["LeftUpperLeg"], local_rots["LeftLowerLeg"] = saved_l
                    local_rots["RightUpperLeg"], local_rots["RightLowerLeg"] = saved_r
                    break
            else:
                st_side = "Left" if l_grounded else "Right"
                st_ank = pos[ROLE_INDEX[f"{st_side}Foot"]].copy()
                st_toe = pos[ROLE_INDEX[f"{st_side}Toes"]].copy()
                st_center = 0.5 * (st_ank[:2] + st_toe[:2])
                err_xy = st_center - com_cur[:2]
                sn = float(np.linalg.norm(err_xy))
                if sn < 0.012:
                    break
                step_xy = err_xy * min(1.0, 0.24 / sn) * 0.85
                root_try = root_pos.copy()
                root_try[0] += step_xy[0]
                root_try[1] += step_xy[1]
                # Slight natural hip drop to accommodate reach when shifting laterally onto stance leg
                root_try[2] -= min(0.035, 0.14 * float(np.linalg.norm(step_xy)))
                pos_try, wrot_try = _compute_fk(local_rots, root_try)
                saved = (local_rots[f"{st_side}UpperLeg"].copy(), local_rots[f"{st_side}LowerLeg"].copy())
                if _solve_2bone_leg_ik(pos_try, wrot_try, local_rots, st_side, st_ank):
                    root_pos = root_try
                    pos, wrot = _compute_fk(local_rots, root_pos)
                    _solve_feet_orientations(pos, wrot, local_rots, leg_l, leg_r)
                    pos, wrot = _compute_fk(local_rots, root_pos)
                else:
                    local_rots[f"{st_side}UpperLeg"], local_rots[f"{st_side}LowerLeg"] = saved
                    break

    # Precision analytical 2-bone contact-target IK refinement (hands on hip, chin, cheek, back of head, floor, thigh, knee!)
    ik_map = dict(spec.get("ik") or {})
    if mirror and ik_map:
        swap_hand = {"hand_l": "hand_r", "hand_r": "hand_l"}
        swap_code = {
            "HIP_L": "HIP_R", "HIP_R": "HIP_L",
            "CHEEK_L": "CHEEK_R", "CHEEK_R": "CHEEK_L",
            "COLLAR_L": "COLLAR_R", "COLLAR_R": "COLLAR_L",
            "THIGH_L": "THIGH_R", "THIGH_R": "THIGH_L",
            "KNEE_L": "KNEE_R", "KNEE_R": "KNEE_L",
        }
        mirrored_ik = {}
        for hk, (code, off) in ik_map.items():
            mirrored_ik[swap_hand.get(hk, hk)] = (swap_code.get(code, code), (-float(off[0]), float(off[1]), float(off[2])))
        ik_map = mirrored_ik

    for hk, (code, off) in ik_map.items():
        side = "Left" if hk == "hand_l" else ("Right" if hk == "hand_r" else "")
        if not side:
            continue
        tgt = _resolve_landmark(code, off, pos, wrot)
        if tgt is not None:
            _solve_2bone_arm_ik(pos, wrot, local_rots, side, tgt)
    if ik_map:
        pos, wrot = _compute_fk(local_rots, root_pos)

    # Final exact grounding after IK
    low_z2 = _contact_lowest_z(pos, wrot, support)
    if support == "SEATED_CHAIR":
        root_pos[2] += (float(spec.get("seat_z", 0.46)) - low_z2)
    elif support == "AIRBORNE":
        root_pos[2] += (float(spec.get("air_z", 0.40)) - low_z2)
    else:
        root_pos[2] -= low_z2
    pos, wrot = _compute_fk(local_rots, root_pos)

    # Compute CoM & support polygon balance telemetry
    com = _compute_com(pos, wrot)
    foot_pts: list[tuple[float, float]] = []
    min_fz = min(float(pos[ROLE_INDEX["LeftToes"], 2]), float(pos[ROLE_INDEX["RightToes"], 2]),
                 float(pos[ROLE_INDEX["LeftFoot"], 2]), float(pos[ROLE_INDEX["RightFoot"], 2]))
    for side in ("Left", "Right"):
        af = pos[ROLE_INDEX[f"{side}Foot"]]
        tf = pos[ROLE_INDEX[f"{side}Toes"]]
        if min(float(af[2]), float(tf[2])) <= min_fz + 0.14:
            for pt in (af, tf, tf + wrot[ROLE_INDEX[f"{side}Toes"]] @ _LEAF_TIPS[f"{side}Toes"]):
                for dx, dy in ((-0.045, -0.04), (0.045, -0.04), (0.045, 0.04), (-0.045, 0.04)):
                    foot_pts.append((float(pt[0]) + dx, float(pt[1]) + dy))
    hull = _hull_2d(foot_pts)
    balanced, margin_m = _point_in_hull_margin(float(com[0]), float(com[1]), hull)

    exempt_pairs = tuple(spec.get("exempt") or ())
    if mirror and exempt_pairs:
        sw = lambda t: (t[:-2] + ("_r" if t.endswith("_l") else "_l")) if t.endswith(("_l", "_r")) else t
        exempt_pairs = tuple((sw(a), sw(b)) for a, b in exempt_pairs)
    collisions = _evaluate_self_collisions(pos, wrot, exempt_pairs)

    return {
        "roles": ROLE_NAMES,
        "positions": pos,
        "world_rotations": wrot,
        "local_rotations": local_rots,
        "root_offset": root_pos - np.array((0.0, 0.0, CANONICAL_HIP_HEIGHT_M), dtype=np.float64),
        "root_world": root_pos.copy(),
        "support_mode": support,
        "hand_pose_l": hand_l,
        "hand_pose_r": hand_r,
        "quality": {
            "com_world": [round(float(v), 4) for v in com],
            "is_balanced": bool(balanced or support != "GROUND_FEET"),
            "balance_margin_m": round(float(margin_m), 4),
            "ground_gap_mm": 0.0 if support not in ("AIRBORNE", "SEATED_CHAIR") else round(float(low_z2) * 1000.0, 1),
            "rom_clamped": rom_clamped,
            "self_collisions": collisions,
            "self_collision_count": len(collisions),
        },
    }


def solve_starter_pose(pose_id: str, *, mirror: bool = False) -> dict[str, Any]:
    """Solve any single or duo pose from ``STARTER_POSE_BANK`` into exact canonical 3D transforms."""
    spec = get_starter_pose(pose_id)
    if spec is None:
        raise ValueError(f"Unknown starter pose_id: {pose_id!r}")

    if not spec["is_duo"]:
        solved = _solve_single_actor(spec, mirror=mirror)
        solved["pose_id"] = str(pose_id).strip().lower()
        solved["title"] = spec["title"]
        solved["category"] = spec["category"]
        solved["prompt_description"] = spec["prompt"]
        solved["is_duo"] = False
        return solved

    # Duo pose: solve Actor A & Actor B, then snap shared hand clasps cleanly to their exact world midpoint!
    sol_a = _solve_single_actor(spec["actor_a"], mirror=mirror)
    sol_b = _solve_single_actor(spec["actor_b"], mirror=mirror)
    px, py, pz = spec["partner_offset"]
    pyaw = float(spec["partner_yaw_deg"])
    if mirror:
        px = -px
        pyaw = -pyaw

    link = spec.get("shared_hand_link")
    eff_link: tuple[str, str] | None = None
    offset_b = np.array((px, py, pz), dtype=np.float64)
    if link is not None:
        ha_tag, hb_tag = link
        if mirror:
            sw = {"hand_l": "hand_r", "hand_r": "hand_l"}
            ha_tag, hb_tag = sw.get(ha_tag, ha_tag), sw.get(hb_tag, hb_tag)
        eff_link = (ha_tag, hb_tag)
        side_a = "Left" if ha_tag == "hand_l" else "Right"
        side_b = "Left" if hb_tag == "hand_l" else "Right"
        rb_mat = _rz(pyaw)
        pa_w = sol_a["positions"][ROLE_INDEX[f"{side_a}Hand"]]
        pb_w = offset_b + rb_mat @ sol_b["positions"][ROLE_INDEX[f"{side_b}Hand"]]
        mid_w = 0.5 * (pa_w + pb_w)
        # Solve Actor A's arm to mid_w and Actor B's arm to mid_w (in B's local world frame!)
        _solve_2bone_arm_ik(sol_a["positions"], sol_a["world_rotations"], sol_a["local_rotations"], side_a, mid_w)
        sol_a["positions"], sol_a["world_rotations"] = _compute_fk(sol_a["local_rotations"], sol_a["root_world"])
        mid_in_b = rb_mat.T @ (mid_w - offset_b)
        _solve_2bone_arm_ik(sol_b["positions"], sol_b["world_rotations"], sol_b["local_rotations"], side_b, mid_in_b)
        sol_b["positions"], sol_b["world_rotations"] = _compute_fk(sol_b["local_rotations"], sol_b["root_world"])

    duo_cols = _evaluate_duo_collisions(
        sol_a["positions"], sol_a["world_rotations"],
        sol_b["positions"], sol_b["world_rotations"],
        offset_b, pyaw, shared_hand_link=eff_link,
    )

    return {
        "pose_id": str(pose_id).strip().lower(),
        "title": spec["title"],
        "category": "DUO",
        "prompt_description": spec["prompt"],
        "is_duo": True,
        "support_mode": spec["support"],
        "actor_a": sol_a,
        "actor_b": sol_b,
        "partner_offset": (float(px), float(py), float(pz)),
        "partner_yaw_deg": float(pyaw),
        "shared_hand_link": eff_link,
        "quality": {
            "actor_a": sol_a["quality"],
            "actor_b": sol_b["quality"],
            "is_balanced": bool(sol_a["quality"]["is_balanced"] and sol_b["quality"]["is_balanced"]),
            "self_collision_count": int(sol_a["quality"]["self_collision_count"] + sol_b["quality"]["self_collision_count"]),
            "duo_collisions": duo_cols,
            "duo_collision_count": len(duo_cols),
        },
    }


def audit_all_starter_poses() -> dict[str, Any]:
    """Verify every built-in starter pose in pure NumPy (used by CI & quality gates)."""
    report = {}
    collision_poses = []
    duo_collision_poses = []
    unbalanced_standing = []
    for pid in STARTER_POSE_BANK:
        sol = solve_starter_pose(pid)
        q = sol["quality"]
        report[pid] = q
        if q.get("self_collision_count", 0) > 0:
            collision_poses.append((pid, q))
        if q.get("duo_collision_count", 0) > 0:
            duo_collision_poses.append((pid, q["duo_collisions"]))
            collision_poses.append((pid, q))
        if not sol["is_duo"] and sol["support_mode"] == "GROUND_FEET" and not q["is_balanced"]:
            unbalanced_standing.append((pid, q["balance_margin_m"]))
    return {
        "total": len(STARTER_POSE_BANK),
        "collision_poses": collision_poses,
        "duo_collision_poses": duo_collision_poses,
        "unbalanced_standing": unbalanced_standing,
        "report": report,
    }
