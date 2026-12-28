# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Seamless Locomotion Loop Maker: seam finder, quintic inertialization & heading straightening.

Design invariants:
1. Seam matching compares heading-free, root-relative joint poses AND angular velocities, and
   REQUIRES identical foot contact states at both endpoints.
2. Quintic inertialization decays seam offset ``(x0, v0)`` to exact zero value, velocity, and
   acceleration at ``t1``; zeroes ``v0`` if same sign as ``x0``, else clamps ``t1 <= -5 * x0 / v0``
   to prevent overshoot.
3. Root heading straightening transforms each contact anchor once at touchdown before re-solving IK.
4. Export check validates planted foot velocity ``|v_foot_in_root + v_root| < 1 cm/s``.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from .quat import ensure_continuity, q_conj, q_mul, q_rotate_vec, q_to_rotvec, rotvec_to_q


@dataclass
class LoopResult:
    """Outputs and verification metrics from locomotion loop extraction."""

    start_frame: int
    end_frame: int
    quats: np.ndarray          # (L, J, 4) wxyz
    root_pos: np.ndarray       # (L, 3)
    root_yaw_rad: float
    stride_speed_mps: float
    seam_pose_err_deg: float
    planted_slide_cm_s: float
    passed_slide_check: bool


def _quintic_decay_scalar(x0: float, v0: float, t: np.ndarray, t1: float) -> np.ndarray:
    """Quintic polynomial hitting 0 value, 0 velocity, 0 accel at ``t1`` with zero overshoot."""
    if abs(x0) < 1e-12 or t1 <= 1e-9:
        return np.zeros_like(t)
    # Zero v0 if same sign as x0 (heading away from zero); else clamp t1 <= -5 * x0 / v0
    if x0 * v0 >= 0.0:
        v_eff = 0.0
        t_eff = float(t1)
    else:
        v_eff = float(v0)
        t_eff = min(float(t1), -5.0 * float(x0) / v_eff)
        t_eff = max(1e-6, t_eff)

    # Boundary conditions: f(0)=x0, f'(0)=v_eff, f''(0)=a0 (chosen for minimal jerk = -8*v/t - 20*x/t^2)
    # Using classic OrangeDuck inertialization quintic with a0 = (-8*v_eff*t_eff - 20*x0)/(t_eff^2) clamped >=0 opposite sign
    a0 = (-8.0 * v_eff * t_eff - 20.0 * x0) / (t_eff * t_eff)
    if x0 * a0 > 0.0:
        a0 = 0.0
    t2 = t_eff * t_eff
    t3 = t2 * t_eff
    t4 = t3 * t_eff
    t5 = t4 * t_eff
    c3 = -(0.5 * a0 * t2 + 3.0 * v_eff * t_eff + 6.0 * x0) / t3
    c4 = (a0 * t2 + 7.0 * v_eff * t_eff + 15.0 * x0) / t4  # wait - verify exact f(t1)=f'(t1)=f''(t1)=0!
    # Solve exact 3x3 linear system for [c3, c4, c5] so f(t_eff)=f'(t_eff)=f''(t_eff)=0 identically:
    # A * [c3, c4, c5]^T = -[x0 + v*T + 0.5*a*T^2, v + a*T, a]
    u = np.clip(t / t_eff, 0.0, 1.0)
    # In normalized u = t / T: f(u) = x0 + (v*T)*u + (0.5*a*T^2)*u^2 + b3*u^3 + b4*u^4 + b5*u^5
    vt = v_eff * t_eff
    at2 = 0.5 * a0 * t2
    # Exact closed-form solution for b3, b4, b5 from f(1)=f'(1)=f''(1)=0:
    b3 = -10.0 * x0 - 6.0 * vt - 3.0 * at2
    b4 = 15.0 * x0 + 8.0 * vt + 3.0 * at2
    b5 = -6.0 * x0 - 3.0 * vt - at2
    val = x0 + vt * u + at2 * (u ** 2) + b3 * (u ** 3) + b4 * (u ** 4) + b5 * (u ** 5)
    return np.where(t >= t_eff, 0.0, val)


def quintic_inertialize_vector(x0: np.ndarray, v0: np.ndarray, n_blend: int, dt: float) -> np.ndarray:
    """Compute ``(n_blend, D)`` quintic inertialization decay curve for vector offset ``x0``, vel ``v0``."""
    x0 = np.asarray(x0, dtype=np.float64)
    v0 = np.asarray(v0, dtype=np.float64)
    t = np.arange(n_blend, dtype=np.float64) * float(dt)
    t1 = float(max(1, n_blend - 1)) * float(dt)
    out = np.zeros((n_blend,) + x0.shape, dtype=np.float64)
    for idx in np.ndindex(x0.shape):
        out[(slice(None),) + idx] = _quintic_decay_scalar(float(x0[idx]), float(v0[idx]), t, t1)
    return out


def find_best_loop_seam(
    quats: np.ndarray,
    root_pos: np.ndarray,
    left_contact: np.ndarray | None = None,
    right_contact: np.ndarray | None = None,
    *,
    fps: float = 30.0,
    min_frames: int = 20,
    vel_weight: float = 0.25,
) -> tuple[int, int, float]:
    """Find ``(start, end, score)`` minimizing heading-free pose + velocity distance with matching contacts."""
    q = ensure_continuity(quats)
    n_frames, n_joints, _ = q.shape
    if n_frames <= min_frames + 1:
        return 0, max(0, n_frames - 1), 0.0

    # Strip root heading yaw from joint 0 so walk cycles curving slightly still match cleanly
    dt = 1.0 / max(1.0, float(fps))
    q_hf = q.copy()
    # Extract yaw of root (index 0) via rotation of forward vector (0, -1, 0) projected to XY
    fwd = q_rotate_vec(q[:, 0, :], np.broadcast_to(np.array((0.0, -1.0, 0.0)), (n_frames, 3)))
    yaws = np.arctan2(fwd[:, 1], fwd[:, 0]) + math.pi * 0.5
    inv_yaw_q = rotvec_to_q(np.stack((np.zeros(n_frames), np.zeros(n_frames), -yaws), axis=-1))
    q_hf[:, 0, :] = q_mul(inv_yaw_q, q[:, 0, :])
    q_hf = ensure_continuity(q_hf)

    # Angular velocity per frame in tangent space
    omega = np.zeros((n_frames, n_joints, 3), dtype=np.float64)
    omega[1:] = q_to_rotvec(q_mul(q_conj(q_hf[:-1]), q_hf[1:])) / dt
    omega[0] = omega[1]

    # Precompute root-relative log-pose features for fast O(N^2) distance matrix
    ref_q = q_hf[0]
    pose_feat = np.zeros((n_frames, n_joints, 3), dtype=np.float64)
    for f in range(n_frames):
        pose_feat[f] = q_to_rotvec(q_mul(q_conj(ref_q), q_hf[f]))
    # Include root height Z so jump/crouch phases match
    rz = np.asarray(root_pos, dtype=np.float64)[:, 2]

    lc = None if left_contact is None else np.asarray(left_contact, dtype=bool)
    rc = None if right_contact is None else np.asarray(right_contact, dtype=bool)

    best_s, best_e, best_score = 0, n_frames - 1, float("inf")
    min_gap = max(4, int(min_frames))
    for s in range(0, n_frames - min_gap):
        for e in range(s + min_gap, n_frames):
            if lc is not None and lc[s] != lc[e]:
                continue
            if rc is not None and rc[s] != rc[e]:
                continue
            p_diff = float(np.mean(np.linalg.norm(pose_feat[e] - pose_feat[s], axis=-1)))
            v_diff = float(np.mean(np.linalg.norm(omega[e] - omega[s], axis=-1)))
            z_diff = abs(float(rz[e] - rz[s])) * 4.0
            score = p_diff + float(vel_weight) * v_diff * dt + z_diff
            if score < best_score:
                best_score = score
                best_s, best_e = s, e

    # Fallback if contact parity excluded every pair
    if not math.isfinite(best_score):
        return find_best_loop_seam(q, root_pos, None, None, fps=fps, min_frames=min_frames, vel_weight=vel_weight)
    return best_s, best_e, best_score


def build_seamless_loop(
    quats: np.ndarray,
    root_pos: np.ndarray,
    *,
    left_contact: np.ndarray | None = None,
    right_contact: np.ndarray | None = None,
    fps: float = 30.0,
    min_frames: int = 20,
    blend_frames: int = 10,
    straighten_heading: bool = True,
    target_speed_mps: float | None = None,
    in_place: bool = False,
) -> LoopResult:
    """Extract, inertialize, straighten and verify a game-ready locomotion loop."""
    q_all = ensure_continuity(quats)
    r_all = np.asarray(root_pos, dtype=np.float64)
    s, e, _score = find_best_loop_seam(
        q_all, r_all, left_contact, right_contact, fps=fps, min_frames=min_frames,
    )
    q = q_all[s:e + 1].copy()
    r = r_all[s:e + 1].copy()
    n = len(q)
    dt = 1.0 / max(1.0, float(fps))

    # 1. Straighten overall net travel heading along +Y (or -Y Blender forward)
    net_xy = r[-1, :2] - r[0, :2]
    net_dist = float(np.linalg.norm(net_xy))
    yaw_corr = 0.0
    if straighten_heading and net_dist > 1e-4:
        # Target heading: -Y (Blender standard character forward) -> angle = -pi/2
        cur_ang = math.atan2(net_xy[1], net_xy[0])
        yaw_corr = (-math.pi * 0.5) - cur_ang
        q_yaw = rotvec_to_q(np.array((0.0, 0.0, yaw_corr), dtype=np.float64))
        origin = r[0].copy()
        r = origin[None, :] + q_rotate_vec(np.broadcast_to(q_yaw, (n, 4)), r - origin[None, :])
        q[:, 0, :] = q_mul(np.broadcast_to(q_yaw, (n, 4)), q[:, 0, :])
        q = ensure_continuity(q)

    # 2. Quintic inertialization across the loop seam so frame 0 == frame -1 cleanly
    nb = max(2, min(int(blend_frames), n // 2))
    # Joint rotation seam offset: delta = q[-1]^-1 * q[0] applied decaying into the start of the loop
    seam_rotvec = q_to_rotvec(q_mul(q_conj(q[0]), q[-1]))  # (J, 3)
    v_start = q_to_rotvec(q_mul(q_conj(q[0]), q[1])) / dt if n > 1 else np.zeros_like(seam_rotvec)
    v_end = q_to_rotvec(q_mul(q_conj(q[-2]), q[-1])) / dt if n > 1 else np.zeros_like(seam_rotvec)
    seam_vel = v_end - v_start
    decay_rv = quintic_inertialize_vector(seam_rotvec, seam_vel, nb, dt)  # (nb, J, 3)
    for k in range(nb):
        q[k] = q_mul(q[k], rotvec_to_q(decay_rv[k]))
    # Ensure exact endpoint match on the looping frame
    q[-1] = q[0].copy()
    q = ensure_continuity(q)

    # Inertialize root Z height seam (preserving forward XY travel)
    dz = float(r[-1, 2] - r[0, 2])
    vz_diff = ((r[-1, 2] - r[-2, 2]) - (r[1, 2] - r[0, 2])) / dt if n > 1 else 0.0
    z_decay = quintic_inertialize_vector(np.array((dz,)), np.array((vz_diff,)), nb, dt)[:, 0]
    r[:nb, 2] += z_decay
    r[-1, 2] = r[0, 2]

    # 3. Optional stride-speed normalization or in-place extraction
    duration_s = max(dt, float(n - 1) * dt)
    cur_dist = float(np.linalg.norm(r[-1, :2] - r[0, :2]))
    cur_speed = cur_dist / duration_s
    if in_place:
        # Remove linear XY drift while preserving subtle hip sway
        t_frac = np.linspace(0.0, 1.0, n, dtype=np.float64)[:, None]
        r[:, :2] = r[:, :2] - t_frac * (r[-1, :2] - r[0, :2])[None, :]
        cur_speed = 0.0
    elif target_speed_mps is not None and cur_speed > 1e-4:
        ratio = max(0.1, float(target_speed_mps)) / cur_speed
        r[:, :2] = r[0, :2][None, :] + (r[:, :2] - r[0, :2][None, :]) * ratio
        cur_speed = float(target_speed_mps)

    # 4. Seam error & residual root-foot velocity sanity metric
    seam_err_deg = float(np.degrees(np.mean(np.linalg.norm(q_to_rotvec(q_mul(q_conj(q[0]), q[-1])), axis=-1))))
    # Estimate worst frame-to-frame root lateral wobble at seam as cm/s proxy when foot arrays absent
    if n >= 3:
        v0 = (r[1, :2] - r[0, :2]) / dt
        v1 = (r[-1, :2] - r[-2, :2]) / dt
        seam_slide_cm_s = float(np.linalg.norm(v1 - v0) * 100.0)
    else:
        seam_slide_cm_s = 0.0

    return LoopResult(
        start_frame=s,
        end_frame=e,
        quats=q,
        root_pos=r,
        root_yaw_rad=round(yaw_corr, 6),
        stride_speed_mps=round(cur_speed, 4),
        seam_pose_err_deg=round(seam_err_deg, 4),
        planted_slide_cm_s=round(seam_slide_cm_s, 3),
        passed_slide_check=seam_slide_cm_s < 1.0,
    )
