# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contact planning for two-legged IK, after fitting motion to the artist's timing.

Inputs are world positions (frames x XYZ). The first and last rows are immutable. Only short
Flow transitions infer contacts. A generated gap always uses its original contact labels.
"""

import numpy as np


def support(ankles, level, reach):
    """Infer stance from the grounded endpoints of a short stride, allowing a swing between them.

    A foot leaving the floor supports the body until its partner arrives. If both feet step,
    lead with the one farther back in the direction of travel. Leave airborne poses airborne.
    """
    count = len(ankles[0])
    u = np.linspace(0., 1., count)
    flags = [np.zeros(count, dtype=bool) for _ in ankles]
    grounded = [np.abs(p[[0, -1], 2] - z) <= length * .015
                for p, z, length in zip(ankles, level, reach)]
    travel = [p[-1, :2] - p[0, :2] for p in ankles]
    moving = [np.linalg.norm(d) > length * .015 for d, length in zip(travel, reach)]
    if not any(moving) and not any(np.ptp(p, axis=0).max() > .001 * length
                                   for p, length in zip(ankles, reach)):
        return flags
    both_stride = all(moving) and all(np.all(pair) for pair in grounded)
    lead = int(np.argmin([p[0, :2] @ sum(travel) for p in ankles]))
    for i, (start, end) in enumerate(grounded):
        if start and end and not moving[i]:
            flags[i][:] = True
        elif start and end:
            # Transfer support at mid-stride. Never claim two different places as one plant.
            if both_stride:
                flags[i] = u >= .5 if i == lead else u <= .5
            elif grounded[1 - i][0] and not grounded[1 - i][1]:
                flags[i] = u >= .5
            elif grounded[1 - i][1] and not grounded[1 - i][0]:
                flags[i] = u <= .5
            else:
                flags[i] = (u <= .2) | (u >= .8)
        elif start:
            flags[i] = u <= .5 if grounded[1 - i][1] else u <= .2
        elif end:
            flags[i] = u >= .5 if grounded[1 - i][0] else u >= .8
    return flags


def _smooth(values, fps, rotations=False):
    # A [1, 2, 1] kernel has variance 1/2 frame squared. Bound work for high-rate scenes.
    for _ in range(min(32, max(1, round(2 * (fps / 30.) ** 2)))):
        values[1:-1] = .25 * (values[:-2] + values[2:]) + .5 * values[1:-1]
        if rotations:
            turns = values[1:-1, 3:]
            turns /= np.maximum(np.linalg.norm(turns, axis=1, keepdims=True), 1.e-9)


def smooth_swing(points, rotations, fps):
    """Filter a free swing over one model sample (30 Hz), pinning the adjacent contacts.

    A folded limb can flip between IK solutions for a single sample. Use local averages
    in world space. Choose a continuous quaternion sign before averaging orientations.
    """
    xyz = np.asarray(points, dtype=float)
    q = np.array(rotations, dtype=float, copy=True)
    flips = np.sum(q[:-1] * q[1:], axis=1) < 0
    q[1:] *= np.cumprod(np.where(flips, -1., 1.))[:, None]
    data = np.column_stack((xyz, q))
    _smooth(data, fps, rotations=True)
    return data[:, :3], data[:, 3:]


def smooth_pole(hip, ankle, pole, fps):
    """Smooth the knee's direction about the new hip-to-ankle axis, keeping the pole's distance."""
    def norm(v):
        return np.linalg.norm(v, axis=1, keepdims=True)

    axis = ankle - hip
    axis /= np.maximum(norm(axis), 1.e-9)
    bend = pole - hip
    bend -= axis * np.sum(bend * axis, axis=1, keepdims=True)
    radius = norm(bend)
    direction = bend / np.maximum(radius, 1.e-9)
    _smooth(direction, fps)
    direction -= axis * np.sum(direction * axis, axis=1, keepdims=True)
    size = norm(direction)
    corrected = direction * radius / np.maximum(size, 1.e-9)
    return pole + np.where(size > 1.e-5, corrected - bend, 0.)


def pelvis_offset(legs, fps, *, soft_ratio=None, max_ratio=0.996):
    """Small smooth pelvis translation that lets the planted legs reach their targets.

    Each stance defines a ball of feasible offsets about (ankle goal - upper leg joint).
    When ``soft_ratio`` is given (e.g. ``0.965``), extensions above ``soft_ratio * length``
    use a C1 Soft-IK compression radius asymptotically below ``max_ratio * length`` with
    a C2 boundary-pin ramp so straight-leg stances ease smoothly into motion without IK
    knee popping, opposing-leg discontinuities, or artificial dips on static straight holds.
    Alternate smoothing and symmetric projection onto those balls. Keep artist poses fixed
    even if the contacts disagree and leave any residual for the normal post-solve foot checks.
    """
    count = len(legs[0][0])
    delta = np.zeros((count, 3))
    if count <= 2:
        return delta

    env = None
    if soft_ratio is not None:
        from .animator_leg_antipop_math import boundary_pin_envelope
        env = np.asarray(boundary_pin_envelope(count, fps=fps, pin_start=True, pin_end=True), dtype=float)

    balls = []
    for hip, goal, length, on in legs:
        center = goal - hip
        if soft_ratio is not None and length > 1.e-9:
            rs = float(soft_ratio)
            rm = max(rs + 1.e-4, min(0.999, float(max_ratio)))
            band = rm - rs
            raw_r = np.linalg.norm(center, axis=1) / length
            # Do not inject a synthetic mid-strip dip on a static straight-leg hold (A -> A).
            static_hold = (
                float(np.max(raw_r)) <= 1.0 + 1.e-4
                and float(np.ptp(center, axis=0).max()) <= 0.01 * length
                and float(np.ptp(hip, axis=0).max()) <= 0.01 * length
            )
            if static_hold:
                radii = np.full(count, float(length))
            else:
                r_base = np.maximum(raw_r, rs)
                r_soft_full = rs + band * (1. - np.exp(-(r_base - rs) / band))
                radii = r_soft_full * length
        else:
            radii = np.full(count, float(length))
        balls.append((center, radii, np.asarray(on, dtype=bool)))
    # Bounded diffusion over about a tenth of a second. No frame-by-frame scene evaluation here.
    iterations = max(4, min(64, round((fps * .1) ** 2)))
    for _ in range(iterations):
        if soft_ratio is not None:
            delta[0] = .55 * delta[0] + .45 * delta[1]
            delta[-1] = .55 * delta[-1] + .45 * delta[-2]
        delta[1:-1] = .45 * (delta[:-2] + delta[2:]) + .08 * delta[1:-1]
        # Symmetric projection across all violated active balls (zero L/R order bias).
        for _sub in range(2):
            acc = np.zeros_like(delta)
            hits = np.zeros(count, dtype=float)
            for center, radii, on in balls:
                d = center - delta
                dist = np.linalg.norm(d, axis=1)
                amount = np.maximum(0., 1. - radii / np.maximum(dist, 1.e-9))
                violated = on & (amount > 1.e-9)
                if np.any(violated):
                    acc[violated] += (d * amount[:, None])[violated]
                    hits[violated] += 1.0
            active = hits > 0.
            if not np.any(active):
                break
            delta[active] += acc[active] / hits[active, None]
        if soft_ratio is None:
            delta[0] = delta[-1] = 0.
    if env is not None:
        # C2 quintic boundary taper keeps artist endpoint poses exact without a frame-1 knee pop.
        delta *= env[:, None]
        delta[0] = delta[-1] = 0.
    return delta
