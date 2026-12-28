# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Extrapolated Center-of-Mass (XCoM) support-polygon balance & landing compression pass.

Walking intentionally places the static CoM outside the support polygon; therefore this solver
uses Hof's Extrapolated Center of Mass:

    XCoM = c + c_dot / sqrt(g / l)

and blends balance corrections ONLY on near-static supported frames (never flattening dynamic runs
or athletic leans). Also adds optional subtle landing hip compression after airborne touchdowns.
"""

from __future__ import annotations

import math

import numpy as np

GRAVITY = 9.80665

# Standard Winter biomechanical segment mass fractions (sums to ~1.0 when full body present).
SEGMENT_MASS_WEIGHTS = {
    "hips": 0.142,
    "spine": 0.140,
    "chest": 0.216,
    "upperChest": 0.100,
    "neck": 0.020,
    "head": 0.081,
    "leftUpperArm": 0.028,
    "leftLowerArm": 0.016,
    "leftHand": 0.006,
    "rightUpperArm": 0.028,
    "rightLowerArm": 0.016,
    "rightHand": 0.006,
    "leftUpperLeg": 0.100,
    "leftLowerLeg": 0.0465,
    "leftFoot": 0.0145,
    "rightUpperLeg": 0.100,
    "rightLowerLeg": 0.0465,
    "rightFoot": 0.0145,
}


def compute_com_trajectory(joint_positions: dict[str, np.ndarray]) -> np.ndarray:
    """Compute weighted biomechanical Center of Mass ``(F, 3)`` across available roles."""
    if not joint_positions:
        return np.zeros((0, 3), dtype=np.float64)
    n_frames = len(next(iter(joint_positions.values())))
    accum = np.zeros((n_frames, 3), dtype=np.float64)
    total_w = 0.0
    for role, pts in joint_positions.items():
        w = SEGMENT_MASS_WEIGHTS.get(role, 0.02)
        accum += np.asarray(pts, dtype=np.float64) * w
        total_w += w
    return accum / max(1e-8, total_w)


def _point_to_segment_2d(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    denom = float(np.dot(ab, ab))
    if denom < 1e-12:
        return a.copy()
    t = max(0.0, min(1.0, float(np.dot(p - a, ab)) / denom))
    return a + t * ab


def _project_into_support_2d(pt: np.ndarray, support_pts: list[np.ndarray], pad: float = 0.06) -> np.ndarray:
    """Project 2D point ``pt`` into the padded support polygon (circle for 1 foot, capsule for 2 feet)."""
    if not support_pts:
        return pt.copy()
    if len(support_pts) == 1:
        c = support_pts[0]
        d = pt - c
        dist = float(np.linalg.norm(d))
        if dist <= pad:
            return pt.copy()
        return c + d * (pad / dist)
    # 2-foot capsule: closest point on segment between left and right foot + foot radius pad
    a, b = support_pts[0], support_pts[1]
    closest = _point_to_segment_2d(pt, a, b)
    d = pt - closest
    dist = float(np.linalg.norm(d))
    if dist <= pad:
        return pt.copy()
    return closest + d * (pad / dist)


def apply_xcom_balance_pass(
    hips_pos: np.ndarray,
    joint_positions: dict[str, np.ndarray],
    left_contact: np.ndarray,
    right_contact: np.ndarray,
    *,
    fps: float = 30.0,
    strength: float = 0.5,
    static_speed_mps: float = 0.35,
    leg_length: float = 0.9,
    foot_pad_m: float = 0.075,
    floor_z: float = 0.0,
    landing_compression: bool = True,
) -> tuple[np.ndarray, dict]:
    """Adjust hip trajectory for XCoM balance on near-static frames & subtle landing compression.

    Returns ``(adjusted_hips_pos, metrics_dict)``.
    """
    hips = np.asarray(hips_pos, dtype=np.float64).copy()
    n = len(hips)
    if n < 2:
        return hips, {"frames_corrected": 0, "max_shift_mm": 0.0, "landings_detected": 0}

    dt = 1.0 / max(1.0, float(fps))
    com = compute_com_trajectory(joint_positions)
    com_vel = np.zeros_like(com)
    com_vel[1:-1] = (com[2:] - com[:-2]) / (2.0 * dt)
    com_vel[0] = (com[1] - com[0]) / dt
    com_vel[-1] = (com[-1] - com[-2]) / dt

    omega0 = math.sqrt(GRAVITY / max(0.25, float(leg_length)))
    xcom = com + com_vel / omega0

    lf = np.asarray(joint_positions.get("leftFoot", hips), dtype=np.float64)
    rf = np.asarray(joint_positions.get("rightFoot", hips), dtype=np.float64)
    lc = np.asarray(left_contact, dtype=bool)
    rc = np.asarray(right_contact, dtype=bool)

    shifts = np.zeros((n, 3), dtype=np.float64)
    frames_corrected = 0
    s_clamp = max(0.0, min(1.0, float(strength)))
    v_thresh = max(0.05, float(static_speed_mps))

    for f in range(n):
        sup = []
        if lc[f]:
            sup.append(lf[f, :2])
        if rc[f]:
            sup.append(rf[f, :2])
        if not sup:
            continue
        horiz_speed = float(np.linalg.norm(com_vel[f, :2]))
        if horiz_speed >= v_thresh:
            continue
        # Smoothly taper balance weight from 1.0 at rest -> 0.0 at static_speed_mps
        static_w = 1.0 - (horiz_speed / v_thresh)
        static_w = static_w * static_w * (3.0 - 2.0 * static_w)
        proj = _project_into_support_2d(xcom[f, :2], sup, pad=float(foot_pad_m))
        delta_xy = (proj - xcom[f, :2]) * (s_clamp * static_w)
        if float(np.linalg.norm(delta_xy)) > 1e-5:
            shifts[f, 0] = delta_xy[0]
            shifts[f, 1] = delta_xy[1]
            frames_corrected += 1

    # Landing hip ground-reaction compression after airborne stretches (>= 4 frames both feet off floor)
    landings = 0
    if landing_compression and n >= 8:
        airborne = ~(lc | rc)
        air_run = 0
        for f in range(n):
            if airborne[f]:
                air_run += 1
            else:
                if air_run >= 4:
                    landings += 1
                    impact_v = max(0.0, -float(com_vel[f, 2]))
                    dip_m = min(0.045, 0.015 * impact_v) * s_clamp
                    dur = max(4, int(round(0.22 * fps)))
                    for k in range(dur):
                        fi = f + k
                        if fi >= n:
                            break
                        u = float(k) / float(dur)
                        # Smooth damped half-sine dip returning cleanly to 0
                        env = math.sin(math.pi * u) * math.exp(-1.5 * u)
                        shifts[fi, 2] -= dip_m * env
                air_run = 0

    # Smooth the shift curve slightly so transitions never step
    if n >= 5:
        kernel = np.array((0.15, 0.2, 0.3, 0.2, 0.15), dtype=np.float64)
        for ax in range(3):
            padded = np.pad(shifts[:, ax], 2, mode="edge")
            shifts[:, ax] = np.convolve(padded, kernel, mode="valid")

    hips += shifts
    # Never let hips sink below floor_z + 0.15 m
    hips[:, 2] = np.maximum(hips[:, 2], float(floor_z) + 0.15)
    max_shift_mm = float(np.max(np.linalg.norm(shifts, axis=-1)) * 1000.0) if n else 0.0

    return hips, {
        "frames_corrected": frames_corrected,
        "max_shift_mm": round(max_shift_mm, 3),
        "landings_detected": landings,
    }
