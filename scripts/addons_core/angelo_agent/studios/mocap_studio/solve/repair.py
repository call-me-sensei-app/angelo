# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Occlusion limb-pop detector & tangent-space cubic Hermite SLERP inpainter.

Key invariant: a genuine fast athletic kick has high speed in a CONSISTENT direction, whereas an
occlusion limb-pop has BOTH an angular residual exceeding ``sigma * 1.4826 * MAD`` AND opposing
angular velocities entering and leaving the spike (``dot(ω_in, ω_out) < 0``). Gaps longer than
``max_gap_s`` (default 0.5 s) are flagged in the receipt instead of hallucinating motion.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .quat import ensure_continuity, q_conj, q_mul, q_slerp, q_to_rotvec, rotvec_to_q


@dataclass
class RepairReport:
    """Structured diagnostic report for limb-pop detection and gap inpainting."""

    pops_detected: list[dict] = field(default_factory=list)
    pops_repaired: int = 0
    gaps_repaired: int = 0
    flagged_long_gaps: list[dict] = field(default_factory=list)


def detect_quaternion_pops(
    quats: np.ndarray,
    *,
    fps: float = 30.0,
    mad_sigma: float = 6.0,
    min_angle_rad: float = 0.25,
) -> np.ndarray:
    """Return boolean mask ``(F, J)`` of isolated occlusion pops without flagging genuine kicks.

    ``quats`` has shape ``(F, J, 4)`` (or ``(F, 4)`` which is promoted and returned as ``(F,)``).
    """
    squeeze = quats.ndim == 2
    q = ensure_continuity(quats[:, None, :] if squeeze else quats)
    n_frames, n_joints, _ = q.shape
    mask = np.zeros((n_frames, n_joints), dtype=bool)
    if n_frames < 5:
        return mask[:, 0] if squeeze else mask

    dt = 1.0 / max(1.0, float(fps))
    for j in range(n_joints):
        qj = q[:, j, :]
        # Midpoint geodesic prediction from neighbors t-1 and t+1
        mid = q_slerp(qj[:-2], qj[2:], 0.5)
        res_vec = q_to_rotvec(q_mul(q_conj(mid), qj[1:-1]))
        res_mag = np.linalg.norm(res_vec, axis=-1)  # (F-2,)

        med = float(np.median(res_mag))
        mad = float(np.median(np.abs(res_mag - med)))
        scale = 1.4826 * mad
        thresh = max(float(min_angle_rad), med + float(mad_sigma) * scale)

        # Velocities in and out of each interior frame
        v_in = q_to_rotvec(q_mul(q_conj(qj[:-2]), qj[1:-1])) / dt
        v_out = q_to_rotvec(q_mul(q_conj(qj[1:-1]), qj[2:])) / dt
        dot_io = np.sum(v_in * v_out, axis=-1)

        # Opposing velocity in/out AND sharp geodesic deviation from neighbor midpoint
        is_pop = (res_mag > thresh) & (dot_io < 0.0)
        # Suppress adjacent halo artifacts caused by a single spike pulling neighbor midpoints
        if np.any(is_pop):
            cleaned_pop = is_pop.copy()
            for k in np.nonzero(is_pop)[0]:
                left_bigger = k > 0 and is_pop[k - 1] and res_mag[k - 1] > 1.35 * res_mag[k]
                right_bigger = (k + 1 < len(res_mag)) and is_pop[k + 1] and res_mag[k + 1] > 1.35 * res_mag[k]
                if left_bigger or right_bigger:
                    cleaned_pop[k] = False
            is_pop = cleaned_pop
        mask[1:-1, j] = is_pop

    return mask[:, 0] if squeeze else mask


def _hermite_tangent_inpaint(q_series: np.ndarray, start_good: int, end_good: int) -> None:
    """In-place cubic Hermite interpolation in the tangent space at ``q_series[start_good]``."""
    span = end_good - start_good
    if span <= 1:
        return
    q0 = q_series[start_good]
    q0_inv = q_conj(q0)
    # Endpoint in tangent space at q0
    p1 = q_to_rotvec(q_mul(q0_inv, q_series[end_good]))
    # Clean boundary tangents (per-frame derivatives) from outside the bad run
    if start_good > 0:
        m0 = q_to_rotvec(q_mul(q_conj(q_series[start_good - 1]), q0))
    else:
        m0 = p1 / float(span)
    if end_good + 1 < len(q_series):
        # Transport clean outgoing tangent into q0's tangent space
        p_after = q_to_rotvec(q_mul(q0_inv, q_series[end_good + 1]))
        m1 = p_after - p1
    else:
        m1 = p1 / float(span)

    # Scale per-frame derivatives by span for u in [0, 1]
    t0 = m0 * float(span)
    t1 = m1 * float(span)
    for k in range(1, span):
        u = float(k) / float(span)
        u2 = u * u
        u3 = u2 * u
        h10 = u3 - 2.0 * u2 + u
        h01 = -2.0 * u3 + 3.0 * u2
        h11 = u3 - u2
        tv = h10 * t0 + h01 * p1 + h11 * t1
        q_series[start_good + k] = q_mul(q0, rotvec_to_q(tv))


def repair_quaternion_clip(
    quats: np.ndarray,
    *,
    valid: np.ndarray | None = None,
    joint_names: list[str] | None = None,
    fps: float = 30.0,
    mad_sigma: float = 6.0,
    max_gap_s: float = 0.5,
    min_angle_rad: float = 0.25,
) -> tuple[np.ndarray, RepairReport]:
    """Detect pops and inpaint short bad runs via tangent-space cubic Hermite SLERP.

    Runs longer than ``max_gap_s`` are left flagged in ``report.flagged_long_gaps`` rather than
    fabricating ungrounded animation.
    """
    squeeze = quats.ndim == 2
    q = ensure_continuity(quats[:, None, :] if squeeze else quats).copy()
    n_frames, n_joints, _ = q.shape
    val = np.ones((n_frames, n_joints), dtype=bool) if valid is None else np.asarray(valid, dtype=bool).copy()
    if squeeze and val.ndim == 1:
        val = val[:, None]
    names = joint_names or [f"joint_{j}" for j in range(n_joints)]
    max_gap_frames = max(1, int(round(float(max_gap_s) * max(1.0, float(fps)))))

    pop_mask = detect_quaternion_pops(q, fps=fps, mad_sigma=mad_sigma, min_angle_rad=min_angle_rad)
    report = RepairReport()

    for j in range(n_joints):
        for f in np.nonzero(pop_mask[:, j])[0]:
            report.pops_detected.append({"frame": int(f), "joint": names[j], "issue": "limb_pop"})

        bad = (~val[:, j]) | pop_mask[:, j]
        if not np.any(bad):
            continue

        # Walk contiguous bad runs
        f = 0
        while f < n_frames:
            if not bad[f]:
                f += 1
                continue
            run_start = f
            while f < n_frames and bad[f]:
                f += 1
            run_end = f - 1
            run_len = run_end - run_start + 1
            left_good = run_start - 1
            right_good = run_end + 1

            if run_len > max_gap_frames:
                report.flagged_long_gaps.append({
                    "joint": names[j],
                    "start_frame": int(run_start),
                    "end_frame": int(run_end),
                    "duration_s": round(run_len / max(1.0, float(fps)), 3),
                })
                continue

            if left_good >= 0 and right_good < n_frames:
                _hermite_tangent_inpaint(q[:, j, :], left_good, right_good)
                if np.any(pop_mask[run_start:run_end + 1, j]):
                    report.pops_repaired += int(np.sum(pop_mask[run_start:run_end + 1, j]))
                else:
                    report.gaps_repaired += 1
            elif left_good >= 0:
                q[run_start:run_end + 1, j, :] = q[left_good, j, :]
                report.gaps_repaired += 1
            elif right_good < n_frames:
                q[run_start:run_end + 1, j, :] = q[right_good, j, :]
                report.gaps_repaired += 1

    q = ensure_continuity(q)
    return (q[:, 0, :] if squeeze else q), report
