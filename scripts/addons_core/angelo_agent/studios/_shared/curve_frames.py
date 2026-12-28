# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Arc-length curve resampling, Double-Reflection Rotation-Minimizing Frames (RMF) & curvature checks (NO_NUMPY_OK).

Implements Wang et al. (2008) double-reflection RMF so road banking, vine ribbons, tank treads,
and dynamic cables never suffer Frenet inflection flips. Pure Python (no bpy/numpy required).
"""

from __future__ import annotations

import math


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def _unit(a, fallback=(1.0, 0.0, 0.0)):
    n = _norm(a)
    if n < 1e-12:
        return fallback
    return (a[0] / n, a[1] / n, a[2] / n)


def _rodrigues(vec, axis, angle_rad):
    c = math.cos(angle_rad)
    s = math.sin(angle_rad)
    k = _unit(axis)
    kv = _dot(k, vec)
    kx = _cross(k, vec)
    return (
        vec[0] * c + kx[0] * s + k[0] * kv * (1.0 - c),
        vec[1] * c + kx[1] * s + k[1] * kv * (1.0 - c),
        vec[2] * c + kx[2] * s + k[2] * kv * (1.0 - c),
    )


def eval_cubic_bezier(p0, p1, p2, p3, t: float):
    """Evaluate a 3D cubic Bézier curve at parameter ``t`` in [0, 1]."""
    u = 1.0 - t
    b0, b1, b2, b3 = u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t
    return (
        b0 * p0[0] + b1 * p1[0] + b2 * p2[0] + b3 * p3[0],
        b0 * p0[1] + b1 * p1[1] + b2 * p2[1] + b3 * p3[1],
        b0 * p0[2] + b1 * p1[2] + b2 * p2[2] + b3 * p3[2],
    )


def eval_cubic_bezier_deriv(p0, p1, p2, p3, t: float):
    """Evaluate the first derivative of a 3D cubic Bézier curve at ``t``."""
    u = 1.0 - t
    d0 = _sub(p1, p0)
    d1 = _sub(p2, p1)
    d2 = _sub(p3, p2)
    c0, c1, c2 = 3.0 * u * u, 6.0 * u * t, 3.0 * t * t
    return (
        c0 * d0[0] + c1 * d1[0] + c2 * d2[0],
        c0 * d0[1] + c1 * d1[1] + c2 * d2[1],
        c0 * d0[2] + c1 * d1[2] + c2 * d2[2],
    )


# 5-point Gauss-Legendre nodes and weights on [0, 1]
_GL5_X = (0.0469100770306680, 0.2307653449471585, 0.5, 0.7692346550528415, 0.9530899229693320)
_GL5_W = (0.1184634425280945, 0.2393143352496832, 0.2844444444444444, 0.2393143352496832, 0.1184634425280945)


def bezier_segment_length(p0, p1, p2, p3, *, substeps: int = 8) -> float:
    """Accurate 5-point Gauss-Legendre arc length of a 3D cubic Bézier segment."""
    total = 0.0
    m = max(1, int(substeps))
    h = 1.0 / float(m)
    for k in range(m):
        t0 = k * h
        seg = 0.0
        for gx, gw in zip(_GL5_X, _GL5_W):
            d = eval_cubic_bezier_deriv(p0, p1, p2, p3, t0 + gx * h)
            seg += gw * _norm(d)
        total += seg * h
    return total


def polyline_cum_lengths(points, *, closed: bool = False):
    """Return cumulative arc lengths ``[0.0, s1, ..., L]`` for a 3D polyline."""
    pts = [tuple(float(c) for c in p) for p in points]
    if not pts:
        return []
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + _norm(_sub(pts[i], pts[i - 1])))
    if closed and len(pts) >= 2:
        cum.append(cum[-1] + _norm(_sub(pts[0], pts[-1])))
    return cum


def resample_polyline_arc_length(points, *, spacing: float | None = None, count: int | None = None, closed: bool = False):
    """Uniformly resample a 3D polyline by true arc length -> ``(pts, arc_s, total_length)``."""
    pts = [tuple(float(c) for c in p) for p in points]
    if len(pts) < 2:
        return pts, [0.0] * len(pts), 0.0
    work = list(pts) + ([pts[0]] if closed else [])
    cum = polyline_cum_lengths(work, closed=False)
    total = cum[-1]
    if total < 1e-12:
        return [pts[0], pts[-1]], [0.0, 0.0], 0.0
    if count is not None:
        n_out = max(2, int(count))
    elif spacing is not None and float(spacing) > 1e-6:
        n_out = max(2, int(round(total / float(spacing))) + (0 if closed else 1))
    else:
        n_out = len(pts)

    out_pts = []
    out_s = []
    denom = float(n_out if closed else max(1, n_out - 1))
    seg_i = 0
    for k in range(n_out):
        s_target = total * (float(k) / denom)
        while seg_i + 1 < len(cum) - 1 and cum[seg_i + 1] < s_target:
            seg_i += 1
        s0, s1 = cum[seg_i], cum[seg_i + 1]
        alpha = 0.0 if (s1 - s0) < 1e-12 else max(0.0, min(1.0, (s_target - s0) / (s1 - s0)))
        a, b = work[seg_i], work[seg_i + 1]
        out_pts.append((
            a[0] + alpha * (b[0] - a[0]),
            a[1] + alpha * (b[1] - a[1]),
            a[2] + alpha * (b[2] - a[2]),
        ))
        out_s.append(s_target)
    return out_pts, out_s, total


def compute_rmf_frames(points, *, up_hint=(0.0, 0.0, 1.0), tilts_rad=None, closed: bool = False):
    """Compute Wang et al. (2008) double-reflection Rotation-Minimizing Frames ``[(T, N, B), ...]``.

    Here ``T`` is unit tangent, ``B`` is right-side lateral vector, and ``N = B x T`` is frame-up
    (aligned smoothly with ``up_hint`` at the start and optionally banked by ``tilts_rad``).
    """
    pts = [tuple(float(c) for c in p) for p in points]
    n = len(pts)
    if n == 0:
        return []
    if n == 1:
        return [((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0))]

    tangents = []
    for i in range(n):
        if closed:
            prev_p = pts[(i - 1) % n]
            next_p = pts[(i + 1) % n]
            t = _sub(next_p, prev_p)
        elif i == 0:
            t = _sub(pts[1], pts[0])
        elif i == n - 1:
            t = _sub(pts[-1], pts[-2])
        else:
            t = _sub(pts[i + 1], pts[i - 1])
        fallback = tangents[-1] if tangents else (1.0, 0.0, 0.0)
        tangents.append(_unit(t, fallback=fallback))

    # Initial frame aligned with up_hint
    t0 = tangents[0]
    hint = _unit(up_hint, fallback=(0.0, 0.0, 1.0))
    if abs(_dot(t0, hint)) > 0.98:
        hint = (0.0, 1.0, 0.0) if abs(t0[1]) < 0.9 else (1.0, 0.0, 0.0)
    b0 = _unit(_cross(t0, hint))
    n0 = _unit(_cross(b0, t0))

    raw_frames = [(t0, n0, b0)]
    for i in range(n - 1):
        ti, ni, _bi = raw_frames[-1]
        t_next = tangents[i + 1]
        v1 = _sub(pts[i + 1], pts[i])
        c1 = _dot(v1, v1)
        if c1 < 1e-18:
            n_next = ni
        else:
            # First reflection across plane bisecting pts[i] -> pts[i+1]
            r_l = _sub(ni, _mul(v1, (2.0 / c1) * _dot(v1, ni)))
            t_l = _sub(ti, _mul(v1, (2.0 / c1) * _dot(v1, ti)))
            # Second reflection aligning t_l to t_next
            v2 = _sub(t_next, t_l)
            c2 = _dot(v2, v2)
            if c2 < 1e-18:
                n_next = r_l
            else:
                n_next = _sub(r_l, _mul(v2, (2.0 / c2) * _dot(v2, r_l)))
            # Re-orthogonalize against t_next
            n_next = _unit(_sub(n_next, _mul(t_next, _dot(n_next, t_next))), fallback=ni)
        b_next = _unit(_cross(t_next, n_next))
        n_next = _unit(_cross(b_next, t_next))
        raw_frames.append((t_next, n_next, b_next))

    # Closed-curve holonomy twist closure: transport frame n-1 -> 0 and distribute closing angle evenly
    if closed and n >= 3:
        t_last, n_last, _b_last = raw_frames[-1]
        v1 = _sub(pts[0], pts[-1])
        c1 = _dot(v1, v1)
        if c1 > 1e-18:
            r_l = _sub(n_last, _mul(v1, (2.0 / c1) * _dot(v1, n_last)))
            t_l = _sub(t_last, _mul(v1, (2.0 / c1) * _dot(v1, t_last)))
            v2 = _sub(t0, t_l)
            c2 = _dot(v2, v2)
            n_wrap = r_l if c2 < 1e-18 else _sub(r_l, _mul(v2, (2.0 / c2) * _dot(v2, r_l)))
            n_wrap = _unit(_sub(n_wrap, _mul(t0, _dot(n_wrap, t0))), fallback=n0)
            cos_a = max(-1.0, min(1.0, _dot(n_wrap, n0)))
            sin_a = _dot(_cross(n_wrap, n0), t0)
            twist_err = math.atan2(sin_a, cos_a)
            if abs(twist_err) > 1e-9:
                closed_frames = []
                for i, (t, nr, _b) in enumerate(raw_frames):
                    corr = twist_err * (float(i) / float(n))
                    nr2 = _unit(_rodrigues(nr, t, corr))
                    b2 = _unit(_cross(t, nr2))
                    closed_frames.append((t, nr2, b2))
                raw_frames = closed_frames

    if tilts_rad is None:
        return raw_frames
    out = []
    for i, (t, nr, b) in enumerate(raw_frames):
        ang = float(tilts_rad[i]) if i < len(tilts_rad) else 0.0
        if abs(ang) > 1e-9:
            nr = _unit(_rodrigues(nr, t, ang))
            b = _unit(_cross(t, nr))
        out.append((t, nr, b))
    return out


def polyline_curvatures(points, *, closed: bool = False):
    """Estimate discrete signed/unsigned curvature ``kappa`` (1/m) at each polyline point."""
    pts = [tuple(float(c) for c in p) for p in points]
    n = len(pts)
    if n < 3:
        return [0.0] * n
    kappas = [0.0] * n
    for i in range(n):
        if not closed and (i == 0 or i == n - 1):
            continue
        p_prev = pts[(i - 1) % n]
        p_cur = pts[i]
        p_next = pts[(i + 1) % n]
        a = _sub(p_cur, p_prev)
        b = _sub(p_next, p_cur)
        c = _sub(p_next, p_prev)
        la, lb, lc = _norm(a), _norm(b), _norm(c)
        denom = la * lb * lc
        if denom > 1e-12:
            area2 = _norm(_cross(a, b))
            kappas[i] = 2.0 * area2 / denom
    if not closed and n >= 3:
        kappas[0] = kappas[1]
        kappas[-1] = kappas[-2]
    return kappas


def check_ribbon_cusp(points, half_width_m: float, *, closed: bool = False):
    """Detect road/ribbon self-intersection cusps where ``kappa * half_width >= 1.0``."""
    kappas = polyline_curvatures(points, closed=closed)
    hw = max(float(half_width_m), 1e-6)
    max_k = max(kappas) if kappas else 0.0
    min_r = (1.0 / max_k) if max_k > 1e-9 else float("inf")
    violations = [
        {"index": i, "kappa": round(k, 5), "radius_m": round(1.0 / k, 4), "min_safe_radius_m": round(hw * 1.05, 4)}
        for i, k in enumerate(kappas)
        if k * hw >= 0.98
    ]
    return {
        "has_cusp": bool(violations),
        "max_curvature": round(max_k, 5),
        "min_radius_m": round(min_r, 4) if math.isfinite(min_r) else None,
        "min_safe_radius_m": round(hw * 1.05, 4),
        "violations": violations[:16],
    }


__all__ = (
    "bezier_segment_length",
    "check_ribbon_cusp",
    "compute_rmf_frames",
    "eval_cubic_bezier",
    "eval_cubic_bezier_deriv",
    "polyline_cum_lengths",
    "polyline_curvatures",
    "resample_polyline_arc_length",
)
