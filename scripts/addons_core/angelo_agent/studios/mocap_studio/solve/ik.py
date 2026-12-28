# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Analytical 2-bone IK with exponential soft reach clamping + multi-tracker FABRIK full-body IK.

Soft reach clamping eliminates knee/elbow pops where ``dθ/dd = d / (l1 * l2 * sin(θ))`` blows up
near full extension:

    L = l1 + l2,  s = soft_ratio * L  (default 0.03 * L),  a = L - s
    for d > a:  d' = a + s * (1 - exp(-(d - a) / s))
"""

from __future__ import annotations

import math

import numpy as np

from .quat import q_from_two_vectors, q_mul, q_normalize, q_rotate_vec


def soft_clamp_distance(d: float, l1: float, l2: float, *, soft_ratio: float = 0.03) -> tuple[float, bool]:
    """Smoothly clamp target reach distance ``d`` below full extension ``L = l1 + l2``."""
    L = float(l1) + float(l2)
    min_d = abs(float(l1) - float(l2)) + 1e-4 * L
    s = max(1e-5, float(soft_ratio) * L)
    a = max(min_d, L - s)
    if d < min_d:
        return min_d, True
    if d <= a:
        return float(d), False
    d_clamped = a + s * (1.0 - math.exp(-(float(d) - a) / s))
    return float(min(d_clamped, L - 1e-5)), True


def solve_two_bone_ik(
    root_pos: np.ndarray,
    mid_pos: np.ndarray,
    end_pos: np.ndarray,
    target_pos: np.ndarray,
    *,
    pole_hint: np.ndarray | None = None,
    soft_ratio: float = 0.03,
) -> tuple[np.ndarray, np.ndarray, bool]:
    """Analytical 2-bone IK returning ``(new_mid_pos, new_end_pos, reach_clamped)``.

    Preserves exact segment lengths ``l1 = |mid - root|`` and ``l2 = |end - mid|`` while smoothly
    clamping near full extension so knee/elbow angular velocity never spikes.
    """
    r = np.asarray(root_pos, dtype=np.float64)
    m = np.asarray(mid_pos, dtype=np.float64)
    e = np.asarray(end_pos, dtype=np.float64)
    tgt = np.asarray(target_pos, dtype=np.float64)

    l1 = float(np.linalg.norm(m - r))
    l2 = float(np.linalg.norm(e - m))
    if l1 < 1e-7 or l2 < 1e-7:
        return m.copy(), tgt.copy(), False

    to_tgt = tgt - r
    raw_d = float(np.linalg.norm(to_tgt))
    if raw_d < 1e-9:
        axis = (e - r)
        n_ax = float(np.linalg.norm(axis))
        axis = axis / n_ax if n_ax > 1e-9 else np.array((0.0, 0.0, -1.0))
    else:
        axis = to_tgt / raw_d

    d, clamped = soft_clamp_distance(raw_d, l1, l2, soft_ratio=soft_ratio)
    new_end = r + axis * d

    # Bend plane normal from pole_hint or existing mid joint bend direction
    if pole_hint is not None:
        bend = np.asarray(pole_hint, dtype=np.float64) - r
    else:
        bend = m - r
    # Project bend perpendicular to axis
    bend_perp = bend - float(np.dot(bend, axis)) * axis
    bn = float(np.linalg.norm(bend_perp))
    if bn < 1e-7:
        # Fallback orthogonal direction
        fallback = np.array((0.0, -1.0, 0.0)) if abs(axis[1]) < 0.9 else np.array((1.0, 0.0, 0.0))
        bend_perp = fallback - float(np.dot(fallback, axis)) * axis
        bn = float(np.linalg.norm(bend_perp))
    bend_dir = bend_perp / max(1e-9, bn)

    # Law of cosines: l2^2 = l1^2 + d^2 - 2*l1*d*cos(alpha)
    cos_a = max(-1.0, min(1.0, (l1 * l1 + d * d - l2 * l2) / max(1e-12, 2.0 * l1 * d)))
    sin_a = math.sqrt(max(0.0, 1.0 - cos_a * cos_a))
    new_mid = r + axis * (l1 * cos_a) + bend_dir * (l1 * sin_a)
    return new_mid, new_end, clamped


def solve_fabrik_chain(
    points: np.ndarray,
    target: np.ndarray,
    *,
    pin_root: bool = True,
    iterations: int = 12,
    tol: float = 1e-4,
) -> np.ndarray:
    """FABRIK inverse kinematics on an N-joint polyline ``(N, 3)`` preserving bone lengths."""
    pts = np.asarray(points, dtype=np.float64).copy()
    tgt = np.asarray(target, dtype=np.float64)
    if len(pts) < 2:
        return pts
    lengths = np.linalg.norm(pts[1:] - pts[:-1], axis=1)
    root0 = pts[0].copy()
    total_len = float(np.sum(lengths))

    # Unreachable target: stretch straight along root -> target
    dist_root = float(np.linalg.norm(tgt - root0))
    if pin_root and dist_root >= total_len - 1e-6 and dist_root > 1e-9:
        u = (tgt - root0) / dist_root
        pts[0] = root0
        for i in range(len(lengths)):
            pts[i + 1] = pts[i] + u * lengths[i]
        return pts

    for _ in range(max(1, int(iterations))):
        if float(np.linalg.norm(pts[-1] - tgt)) <= tol:
            break
        # Backward reaching
        pts[-1] = tgt
        for i in range(len(lengths) - 1, -1, -1):
            d = pts[i] - pts[i + 1]
            n = float(np.linalg.norm(d))
            pts[i] = pts[i + 1] + (d / n if n > 1e-9 else np.array((0.0, 0.0, 1.0))) * lengths[i]
        # Forward reaching
        if pin_root:
            pts[0] = root0
            for i in range(len(lengths)):
                d = pts[i + 1] - pts[i]
                n = float(np.linalg.norm(d))
                pts[i + 1] = pts[i] + (d / n if n > 1e-9 else np.array((0.0, 0.0, -1.0))) * lengths[i]
    return pts


def solve_trackers_full_body(
    rest_joints: dict[str, np.ndarray],
    trackers: dict[str, tuple[np.ndarray | None, np.ndarray | None]],
    *,
    soft_ratio: float = 0.03,
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Solve full-body joint positions and world rotations from SlimeVR / VRChat 6-DoF trackers.

    ``rest_joints`` maps canonical role -> rest world position (metres, Blender Z-up).
    ``trackers`` maps role (``hips``, ``chest``, ``head``, ``leftFoot``, ``rightFoot``,
    ``leftLowerLeg``, ``rightLowerLeg``, ``leftLowerArm``, ``rightLowerArm``, ``leftHand``,
    ``rightHand``) -> ``(pos_or_None, quat_wxyz_or_None)``.

    Returns ``{role: (pos_3, quat_wxyz_4)}``.
    """
    pos = {k: np.asarray(v, dtype=np.float64).copy() for k, v in rest_joints.items()}
    rot = {k: np.array((1.0, 0.0, 0.0, 0.0), dtype=np.float64) for k in pos}

    # 1. Anchor hips position + orientation
    hips_t = trackers.get("hips")
    hips_rest = pos.get("hips", np.zeros(3, dtype=np.float64))
    hips_delta = np.zeros(3, dtype=np.float64)
    hips_q = np.array((1.0, 0.0, 0.0, 0.0), dtype=np.float64)
    if hips_t is not None:
        if hips_t[0] is not None:
            hips_delta = np.asarray(hips_t[0], dtype=np.float64) - hips_rest
        if hips_t[1] is not None:
            hips_q = q_normalize(np.asarray(hips_t[1], dtype=np.float64))

    for role in pos:
        rel = pos[role] - hips_rest
        pos[role] = hips_rest + hips_delta + q_rotate_vec(hips_q, rel)
        rot[role] = hips_q.copy()

    # 2. Spine/chest -> head chain via FABRIK when head/chest trackers exist
    spine_roles = [r for r in ("hips", "spine", "chest", "neck", "head") if r in pos]
    head_t = trackers.get("head")
    if len(spine_roles) >= 3 and head_t is not None and head_t[0] is not None:
        chain = np.array([pos[r] for r in spine_roles], dtype=np.float64)
        solved = solve_fabrik_chain(chain, np.asarray(head_t[0], dtype=np.float64), pin_root=True)
        for i, r in enumerate(spine_roles):
            pos[r] = solved[i]
        for i in range(len(spine_roles) - 1):
            r0, r1 = spine_roles[i], spine_roles[i + 1]
            rest_dir = rest_joints[r1] - rest_joints[r0]
            cur_dir = pos[r1] - pos[r0]
            rot[r0] = q_from_two_vectors(rest_dir, cur_dir)
        if head_t[1] is not None:
            rot["head"] = q_normalize(np.asarray(head_t[1], dtype=np.float64))
    chest_t = trackers.get("chest")
    if chest_t is not None and chest_t[1] is not None and "chest" in rot:
        rot["chest"] = q_normalize(np.asarray(chest_t[1], dtype=np.float64))

    # 3. Analytical 2-bone IK for legs & arms using foot/hand/knee/elbow trackers
    limb_specs = (
        ("leftUpperLeg", "leftLowerLeg", "leftFoot", "leftLowerLeg"),
        ("rightUpperLeg", "rightLowerLeg", "rightFoot", "rightLowerLeg"),
        ("leftUpperArm", "leftLowerArm", "leftHand", "leftLowerArm"),
        ("rightUpperArm", "rightLowerArm", "rightHand", "rightLowerArm"),
    )
    for upper, lower, end, pole_role in limb_specs:
        if not (upper in pos and lower in pos and end in pos):
            continue
        end_t = trackers.get(end)
        if end_t is None or end_t[0] is None:
            continue
        pole_t = trackers.get(pole_role)
        pole_hint = np.asarray(pole_t[0], dtype=np.float64) if (pole_t is not None and pole_t[0] is not None) else None
        new_mid, new_end, _ = solve_two_bone_ik(
            pos[upper], pos[lower], pos[end], np.asarray(end_t[0], dtype=np.float64),
            pole_hint=pole_hint, soft_ratio=soft_ratio,
        )
        pos[lower] = new_mid
        pos[end] = new_end
        rot[upper] = q_from_two_vectors(rest_joints[lower] - rest_joints[upper], new_mid - pos[upper])
        rot[lower] = q_from_two_vectors(rest_joints[end] - rest_joints[lower], new_end - new_mid)
        if end_t[1] is not None:
            rot[end] = q_normalize(np.asarray(end_t[1], dtype=np.float64))
        else:
            rot[end] = q_mul(rot[lower], np.array((1.0, 0.0, 0.0, 0.0)))

    return {r: (pos[r], rot[r]) for r in pos}
