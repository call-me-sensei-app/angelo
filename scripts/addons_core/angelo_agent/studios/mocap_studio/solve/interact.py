# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Calibration offsets, two-handed prop pinning, two-character contact retargeting & mirror take."""

from __future__ import annotations

import numpy as np

from .ik import solve_two_bone_ik
from .quat import ensure_continuity, q_conj, q_mul, q_normalize, q_rotate_vec


def compute_calibration_offsets(
    source_pose_quats: dict[str, np.ndarray],
    target_rest_quats: dict[str, np.ndarray],
) -> dict[str, tuple[float, float, float, float]]:
    """Compute per-bone calibration offset ``q_off = q_target_rest * conj(q_source_cal)``.

    Applying ``q_out = q_off * q_live`` aligns an arbitrary actor T-pose or A-pose to the target
    armature's rest pose with zero manual bone twisting.
    """
    offsets: dict[str, tuple[float, float, float, float]] = {}
    for role, q_src in source_pose_quats.items():
        q_tgt = target_rest_quats.get(role)
        if q_tgt is None:
            continue
        qs = q_normalize(np.asarray(q_src, dtype=np.float64))
        qt = q_normalize(np.asarray(q_tgt, dtype=np.float64))
        q_off = q_normalize(q_mul(qt, q_conj(qs)))
        offsets[role] = tuple(float(c) for c in q_off)
    return offsets


def apply_calibration_offset(
    q_live: np.ndarray,
    q_offset: tuple[float, float, float, float] | np.ndarray,
) -> np.ndarray:
    """Apply saved calibration offset ``q_off`` to live quaternion(s) ``q_live`` (wxyz)."""
    return q_normalize(q_mul(np.asarray(q_offset, dtype=np.float64), np.asarray(q_live, dtype=np.float64)))


def solve_two_handed_prop_pin(
    prop_pos: np.ndarray,
    prop_quat: np.ndarray,
    grip_local_l: np.ndarray,
    grip_local_r: np.ndarray,
    upper_l: np.ndarray,
    mid_l: np.ndarray,
    hand_l: np.ndarray,
    upper_r: np.ndarray,
    mid_r: np.ndarray,
    hand_r: np.ndarray,
    *,
    soft_reach_ratio: float = 0.03,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, dict]:
    """Pin left and right hands onto exact local grip points of a moving prop with zero wrist drift."""
    p_pos = np.asarray(prop_pos, dtype=np.float64)
    p_q = ensure_continuity(prop_quat)
    n = len(p_pos)
    gl = np.asarray(grip_local_l, dtype=np.float64)
    gr = np.asarray(grip_local_r, dtype=np.float64)

    ml_out = np.asarray(mid_l, dtype=np.float64).copy()
    hl_out = np.asarray(hand_l, dtype=np.float64).copy()
    mr_out = np.asarray(mid_r, dtype=np.float64).copy()
    hr_out = np.asarray(hand_r, dtype=np.float64).copy()

    drift_before = 0.0
    drift_after = 0.0
    clamped = 0
    for f in range(n):
        tgt_l = p_pos[f] + q_rotate_vec(p_q[f], gl)
        tgt_r = p_pos[f] + q_rotate_vec(p_q[f], gr)
        drift_before = max(
            drift_before,
            float(np.linalg.norm(hl_out[f] - tgt_l)),
            float(np.linalg.norm(hr_out[f] - tgt_r)),
        )
        ml_out[f], hl_out[f], cl = solve_two_bone_ik(upper_l[f], ml_out[f], hl_out[f], tgt_l, soft_ratio=soft_reach_ratio)
        mr_out[f], hr_out[f], cr = solve_two_bone_ik(upper_r[f], mr_out[f], hr_out[f], tgt_r, soft_ratio=soft_reach_ratio)
        if cl or cr:
            clamped += 1
        drift_after = max(
            drift_after,
            float(np.linalg.norm(hl_out[f] - tgt_l)),
            float(np.linalg.norm(hr_out[f] - tgt_r)),
        )

    return ml_out, hl_out, mr_out, hr_out, {
        "max_wrist_drift_before_mm": round(drift_before * 1000.0, 3),
        "max_wrist_drift_after_mm": round(drift_after * 1000.0, 3),
        "reach_clamped_frames": clamped,
    }


def solve_two_character_contact(
    upper_a: np.ndarray,
    mid_a: np.ndarray,
    end_a: np.ndarray,
    upper_b: np.ndarray,
    mid_b: np.ndarray,
    end_b: np.ndarray,
    *,
    weight_a: float = 0.5,
    desired_offset: np.ndarray | None = None,
    soft_reach_ratio: float = 0.03,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, dict]:
    """Preserve exact contact between two differently proportioned characters (handshake/grapple/parry)."""
    n = len(end_a)
    wa = max(0.0, min(1.0, float(weight_a)))
    wb = 1.0 - wa
    off = np.zeros(3, dtype=np.float64) if desired_offset is None else np.asarray(desired_offset, dtype=np.float64)

    ma = np.asarray(mid_a, dtype=np.float64).copy()
    ea = np.asarray(end_a, dtype=np.float64).copy()
    mb = np.asarray(mid_b, dtype=np.float64).copy()
    eb = np.asarray(end_b, dtype=np.float64).copy()

    gap_before = 0.0
    gap_after = 0.0
    for f in range(n):
        gap_before = max(gap_before, float(np.linalg.norm((eb[f] - ea[f]) - off)))
        meet_a = wb * ea[f] + wa * (eb[f] - off)
        meet_b = meet_a + off
        ma[f], ea[f], _ = solve_two_bone_ik(upper_a[f], ma[f], ea[f], meet_a, soft_ratio=soft_reach_ratio)
        mb[f], eb[f], _ = solve_two_bone_ik(upper_b[f], mb[f], eb[f], meet_b, soft_ratio=soft_reach_ratio)
        gap_after = max(gap_after, float(np.linalg.norm((eb[f] - ea[f]) - off)))

    return ma, ea, mb, eb, {
        "max_contact_gap_before_mm": round(gap_before * 1000.0, 3),
        "max_contact_gap_after_mm": round(gap_after * 1000.0, 3),
    }


def mirror_quaternion_clip(
    quats: dict[str, np.ndarray],
    root_pos: np.ndarray,
    *,
    axis: str = "X",
) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """Mirror a role-keyed quaternion clip & root trajectory across the YZ (``X``) or XZ (``Y``) plane."""
    ax = str(axis or "X").upper()
    pos_out = np.asarray(root_pos, dtype=np.float64).copy()
    if ax == "Y":
        pos_out[:, 1] = -pos_out[:, 1]
    else:
        pos_out[:, 0] = -pos_out[:, 0]

    def _mirror_q(arr: np.ndarray) -> np.ndarray:
        q = ensure_continuity(arr).copy()
        if ax == "Y":
            # Reflect across XZ plane (y -> -y): mirror rotation negates qx and qz
            q[..., 1] = -q[..., 1]
            q[..., 3] = -q[..., 3]
        else:
            # Reflect across YZ plane (x -> -x): mirror rotation negates qy and qz
            q[..., 2] = -q[..., 2]
            q[..., 3] = -q[..., 3]
        return ensure_continuity(q)

    def _swap_role(role: str) -> str:
        if role.startswith("left"):
            return "right" + role[4:]
        if role.startswith("right"):
            return "left" + role[5:]
        if role.startswith("Left"):
            return "Right" + role[4:]
        if role.startswith("Right"):
            return "Left" + role[5:]
        return role

    out_q: dict[str, np.ndarray] = {}
    for role, arr in quats.items():
        swapped = _swap_role(role)
        out_q[swapped] = _mirror_q(arr)
    return out_q, pos_out
