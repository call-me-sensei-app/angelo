# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python parametric geometry math for create_lathe and create_sweep (no bpy).

Implements:
- 2D ear-clipping triangulation for arbitrary simple (convex or concave) polygons
- Hollow vessel mitered profile offsetting with exact axis-pole intersections
- Centripetal Catmull-Rom 3D path subdivision
- Rotation-Minimizing Parallel Transport (Bishop) frames via Wang et al. Double Reflection
- Clamped corner mitering and closed-loop holonomy twist closure
- Parametric 2D sweep profile presets (CIRCLE, RECT, RING, ARCH, CHAMFER_RECT, I_BEAM, L_ANGLE)
"""

import math

from .action_parametric_checks import (
    POLE_EPS,
    is_simple_polyline_2d,
    lathe_pole_eps,
    triangulate_polygon_2d,  # noqa: F401  Re-exported for callers & tests.
    validate_lathe_meridian,
)
from .refusal_codes import RefusalError
MITER_LIMIT = 2.5


def _sub3(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add3(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale3(v, s):
    return (v[0] * s, v[1] * s, v[2] * s)


def _dot3(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross3(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _len3(v):
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _norm3(v):
    length = _len3(v)
    if length <= 1e-12:
        return (0.0, 0.0, 0.0)
    inv = 1.0 / length
    return (v[0] * inv, v[1] * inv, v[2] * inv)


def _cross2d(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def polygon_signed_area_2d(pts):
    n = len(pts)
    if n < 3:
        return 0.0
    return 0.5 * math.fsum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))


def dedup_2d(pts, closed=False, eps=1e-7):
    out = []
    for p in pts:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > eps:
            out.append((float(p[0]), float(p[1])))
    if closed and len(out) >= 2 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= eps:
        out.pop()
    return out


def dedup_3d(pts, closed=False, eps=1e-7):
    out = []
    for p in pts:
        if not out or _len3(_sub3(p, out[-1])) > eps:
            out.append((float(p[0]), float(p[1]), float(p[2])))
    if closed and len(out) >= 2 and _len3(_sub3(out[0], out[-1])) <= eps:
        out.pop()
    return out


def revolve_point(r, h, theta, axis):
    """Map 2D ``(radius, height)`` rotated by ``theta`` around ``axis`` in a right-handed frame."""
    c, s = math.cos(theta), math.sin(theta)
    if axis == 'Z':
        return (r * c, r * s, h)
    if axis == 'Y':
        return (r * s, h, r * c)
    return (h, r * c, r * s)


def offset_lathe_profile(raw_pts, thickness):
    """Build watertight inner+outer profile polyline(s) for a hollow lathe vessel.

    Returns ``(polylines, closed_loop)`` where ``polylines`` is a list of ``[(r, h), ...]``
    curves and ``closed_loop`` indicates whether the single curve wraps end-to-start.
    """
    pts = dedup_2d(raw_pts, closed=False)
    pole_eps = lathe_pole_eps(pts)
    pts = [(0.0 if r <= pole_eps else r, h) for r, h in pts]
    pts = dedup_2d(pts, closed=False)
    m = len(pts)
    if m < 2:
        raise RefusalError('create_lathe profile requires at least 2 distinct points', code='VALIDATION')
    if any(r <= pole_eps for r, _ in pts[1:-1]):
        raise RefusalError('create_lathe hollow profile cannot pinch onto the revolution axis at an interior point', code='VALIDATION')

    axis_area = 0.5 * math.fsum((pts[i][0] + pts[i + 1][0]) * (pts[i + 1][1] - pts[i][1]) for i in range(m - 1))
    if axis_area > 1e-12:
        inward_sign = 1.0
    elif axis_area < -1e-12:
        inward_sign = -1.0
    else:
        inward_sign = 1.0 if pts[-1][0] >= pts[0][0] else -1.0

    normals = []
    for i in range(m - 1):
        dr = pts[i + 1][0] - pts[i][0]
        dh = pts[i + 1][1] - pts[i][1]
        seg_len = math.hypot(dr, dh)
        if seg_len <= 1e-12:
            normals.append((0.0, inward_sign))
        else:
            normals.append((inward_sign * (-dh) / seg_len, inward_sign * dr / seg_len))

    inner = []
    for i, (r, h) in enumerate(pts):
        if i == 0:
            nx, ny = normals[0]
            if r <= pole_eps:
                if abs(ny) < 1e-4:
                    raise RefusalError('create_lathe profile start is too steep along axis for hollow offset', code='VALIDATION')
                inner.append((0.0, h + thickness / ny))
            else:
                qr, qh = r + nx * thickness, h + ny * thickness
                if qr <= pole_eps:
                    raise RefusalError('create_lathe thickness collapses start of the inner wall across the axis', code='VALIDATION')
                inner.append((qr, qh))
        elif i == m - 1:
            nx, ny = normals[-1]
            if r <= pole_eps:
                if abs(ny) < 1e-4:
                    raise RefusalError('create_lathe profile end is too steep along axis for hollow offset', code='VALIDATION')
                inner.append((0.0, h + thickness / ny))
            else:
                qr, qh = r + nx * thickness, h + ny * thickness
                if qr <= pole_eps:
                    raise RefusalError('create_lathe thickness collapses end of the inner wall across the axis', code='VALIDATION')
                inner.append((qr, qh))
        else:
            n0, n1 = normals[i - 1], normals[i]
            bx, by = n0[0] + n1[0], n0[1] + n1[1]
            bl = math.hypot(bx, by)
            if bl > 1e-6:
                mx, my = bx / bl, by / bl
                cos_h = mx * n1[0] + my * n1[1]
                sc = min(1.0 / max(cos_h, 0.25), MITER_LIMIT)
                qr, qh = r + mx * thickness * sc, h + my * thickness * sc
            else:
                qr, qh = r + n1[0] * thickness, h + n1[1] * thickness
            if qr <= pole_eps:
                raise RefusalError('create_lathe thickness collapses part of the inner wall across the revolution axis',
                                   code='VALIDATION')
            inner.append((qr, qh))

    if not any(qr > pole_eps for qr, _ in inner):
        raise RefusalError('create_lathe thickness exceeds profile radius, collapsing the inner shell',
                           code='VALIDATION')

    start_axis = pts[0][0] <= pole_eps
    end_axis = pts[-1][0] <= pole_eps
    if not start_axis and not end_axis:
        curves, closed_loop = [pts + list(reversed(inner))], True
    elif start_axis and not end_axis:
        curves, closed_loop = [pts + list(reversed(inner))], False
    elif not start_axis and end_axis:
        curves, closed_loop = [list(reversed(inner)) + pts], False
    else:
        curves, closed_loop = [pts, list(reversed(inner))], False

    validate_lathe_meridian(curves, closed_loop, pole_eps, require_solid=True)
    return curves, closed_loop


def _catmull_rom_point(p0, p1, p2, p3, u):
    """Centripetal (alpha=0.5) Catmull-Rom point between ``p1`` and ``p2`` for ``u in [0, 1]``."""
    d01 = max(_len3(_sub3(p1, p0)), 1e-6) ** 0.5
    d12 = max(_len3(_sub3(p2, p1)), 1e-6) ** 0.5
    d23 = max(_len3(_sub3(p3, p2)), 1e-6) ** 0.5
    t0 = 0.0
    t1 = t0 + d01
    t2 = t1 + d12
    t3 = t2 + d23
    t = t1 + u * (t2 - t1)

    def lerp(a, b, ta, tb):
        denom = tb - ta
        w = (t - ta) / denom if abs(denom) > 1e-12 else 0.0
        return (a[0] + (b[0] - a[0]) * w, a[1] + (b[1] - a[1]) * w, a[2] + (b[2] - a[2]) * w)

    a1 = lerp(p0, p1, t0, t1)
    a2 = lerp(p1, p2, t1, t2)
    a3 = lerp(p2, p3, t2, t3)
    b1 = lerp(a1, a2, t0, t2)
    b2 = lerp(a2, a3, t1, t3)
    return lerp(b1, b2, t1, t2)


def sample_path(raw_pts, interpolation='LINEAR', subdivisions=4, closed=False):
    """Sample a 3D control path as LINEAR segments or centripetal CATMULL_ROM spline."""
    ctrl = dedup_3d(raw_pts, closed=closed)
    n = len(ctrl)
    if interpolation != 'CATMULL_ROM' or subdivisions <= 1:
        return ctrl
    sampled = []
    if closed:
        for i in range(n):
            p0 = ctrl[(i - 1) % n]
            p1 = ctrl[i]
            p2 = ctrl[(i + 1) % n]
            p3 = ctrl[(i + 2) % n]
            for s in range(subdivisions):
                sampled.append(_catmull_rom_point(p0, p1, p2, p3, s / subdivisions))
        return sampled
    ghost_start = _sub3(_scale3(ctrl[0], 2.0), ctrl[1])
    ghost_end = _sub3(_scale3(ctrl[-1], 2.0), ctrl[-2])
    ext = [ghost_start] + ctrl + [ghost_end]
    for i in range(n - 1):
        p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
        for s in range(subdivisions):
            sampled.append(_catmull_rom_point(p0, p1, p2, p3, s / subdivisions))
    sampled.append(ctrl[-1])
    return sampled


def _transport_step(p0, t0, u0, p1, t1):
    """Wang et al. (2008) double-reflection parallel transport of frame ``u0`` from ``(p0, t0)`` to ``(p1, t1)``."""
    v1 = _sub3(p1, p0)
    c1 = _dot3(v1, v1)
    if c1 > 1e-16:
        r_l = _sub3(u0, _scale3(v1, 2.0 * _dot3(v1, u0) / c1))
        t_l = _sub3(t0, _scale3(v1, 2.0 * _dot3(v1, t0) / c1))
    else:
        r_l, t_l = u0, t0
    v2 = _sub3(t1, t_l)
    c2 = _dot3(v2, v2)
    if c2 > 1e-16:
        u1 = _sub3(r_l, _scale3(v2, 2.0 * _dot3(v2, r_l) / c2))
    else:
        u1 = r_l
    u1 = _norm3(_sub3(u1, _scale3(t1, _dot3(u1, t1))))
    if _len3(u1) <= 1e-9:
        ref = (0.0, 0.0, 1.0) if abs(t1[2]) < 0.99 else (0.0, 1.0, 0.0)
        u1 = _norm3(_cross3(ref, t1))
    v1_out = _norm3(_cross3(t1, u1))
    return u1, v1_out


def compute_bishop_frames(points, closed=False):
    """Compute Rotation-Minimizing Bishop frames, arc-length params and clamped corner miters.

    Returns ``(tangents, us, vs, arc_params, miters)`` where ``U x V == T`` everywhere and
    inflection points experience ZERO 180-degree Frenet-Serret twist flips.
    """
    n = len(points)
    tangents, miters = [], []
    for i in range(n):
        if closed:
            d_in = _norm3(_sub3(points[i], points[(i - 1) % n]))
            d_out = _norm3(_sub3(points[(i + 1) % n], points[i]))
            bis = _add3(d_in, d_out)
            t = _norm3(bis) if _len3(bis) > 1e-6 else d_out
        elif i == 0:
            d_in = d_out = _norm3(_sub3(points[1], points[0]))
            t = d_out
        elif i == n - 1:
            d_in = d_out = _norm3(_sub3(points[-1], points[-2]))
            t = d_in
        else:
            d_in = _norm3(_sub3(points[i], points[i - 1]))
            d_out = _norm3(_sub3(points[i + 1], points[i]))
            bis = _add3(d_in, d_out)
            t = _norm3(bis) if _len3(bis) > 1e-6 else d_out
        tangents.append(t)
        bend = _sub3(d_out, d_in)
        b_proj = _sub3(bend, _scale3(t, _dot3(bend, t)))
        b_len = _len3(b_proj)
        if b_len > 1e-6 and (closed or 0 < i < n - 1):
            b_hat = _scale3(b_proj, 1.0 / b_len)
            cos_h = max(abs(_dot3(t, d_out)), 1e-6)
            miters.append((b_hat, min(1.0 / cos_h, MITER_LIMIT)))
        else:
            miters.append(((0.0, 0.0, 0.0), 1.0))

    # Cumulative arc-length parameterization in [0, 1]
    cum = [0.0]
    for i in range(1, n):
        cum.append(cum[-1] + _len3(_sub3(points[i], points[i - 1])))
    total_len = cum[-1] + (_len3(_sub3(points[0], points[-1])) if closed else 0.0)
    arc_params = [c / total_len if total_len > 1e-12 else 0.0 for c in cum]

    t0 = tangents[0]
    ref = (0.0, 0.0, 1.0) if abs(t0[2]) < 0.99 else (0.0, 1.0, 0.0)
    u0 = _norm3(_cross3(ref, t0))
    v0 = _norm3(_cross3(t0, u0))
    us, vs = [u0], [v0]
    for i in range(n - 1):
        ui, vi = _transport_step(points[i], tangents[i], us[-1], points[i + 1], tangents[i + 1])
        us.append(ui)
        vs.append(vi)

    if closed and n >= 3:
        # Remove holonomy twist across closing step (n-1 -> 0) smoothly by arc length.
        u_close, _ = _transport_step(points[-1], tangents[-1], us[-1], points[0], tangents[0])
        holonomy = math.atan2(_dot3(u_close, vs[0]), _dot3(u_close, us[0]))
        if abs(holonomy) > 1e-9:
            for i in range(n):
                ang = -holonomy * arc_params[i]
                ca, sa = math.cos(ang), math.sin(ang)
                ui, vi = us[i], vs[i]
                us[i] = _add3(_scale3(ui, ca), _scale3(vi, sa))
                vs[i] = _add3(_scale3(ui, -sa), _scale3(vi, ca))

    return tangents, us, vs, arc_params, miters


def apply_miter_3d(offset_3d, miter):
    """Apply clamped directional corner miter scaling along the corner bending plane."""
    b_hat, factor = miter
    if factor <= 1.0 + 1e-7:
        return offset_3d
    proj = _dot3(offset_3d, b_hat)
    return _add3(offset_3d, _scale3(b_hat, (factor - 1.0) * proj))


def eval_scale(s, scale_start, scale_end, scale_curve):
    """Evaluate profile scale factor at normalized arc-length ``s in [0, 1]``."""
    if scale_curve:
        k = len(scale_curve) - 1
        pos = max(0.0, min(1.0, s)) * k
        idx = min(int(pos), k - 1)
        frac = pos - idx
        return float(scale_curve[idx]) * (1.0 - frac) + float(scale_curve[idx + 1]) * frac
    return scale_start + (scale_end - scale_start) * s


def profile_u_coords(loop):
    """Normalized cumulative perimeter UV coordinates ``[0.0, ..., 1.0]`` (length ``len(loop) + 1``)."""
    m = len(loop)
    acc = [0.0]
    for i in range(m):
        p0, p1 = loop[i], loop[(i + 1) % m]
        acc.append(acc[-1] + math.hypot(p1[0] - p0[0], p1[1] - p0[1]))
    total = acc[-1]
    if total <= 1e-12:
        return [i / max(m, 1) for i in range(m + 1)]
    return [c / total for c in acc]


def build_sweep_profile(params):
    """Build CCW 2D profile loop(s): returns ``(outer_loop, inner_loop_or_None)``."""
    custom = params['profile_points']
    if custom is not None:
        pts = dedup_2d(custom, closed=True)
        if polygon_signed_area_2d(pts) < 0.0:
            pts.reverse()
        return pts, None

    preset = params['profile_preset']
    r = params['radius']
    w, h = params['width'], params['height']
    hw, hh = 0.5 * w, 0.5 * h
    segs = params['profile_segments']

    if preset == 'CIRCLE':
        pts = [(r * math.cos(2.0 * math.pi * i / segs), r * math.sin(2.0 * math.pi * i / segs)) for i in range(segs)]
        return pts, None
    if preset == 'RING':
        r_in = r - params['wall_thickness']
        outer = [(r * math.cos(2.0 * math.pi * i / segs), r * math.sin(2.0 * math.pi * i / segs)) for i in range(segs)]
        inner = [(r_in * math.cos(2.0 * math.pi * i / segs), r_in * math.sin(2.0 * math.pi * i / segs)) for i in range(segs)]
        return outer, inner
    if preset == 'RECT':
        return [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)], None
    if preset == 'CHAMFER_RECT':
        c = min(w, h) * 0.15
        return [
            (-hw + c, -hh), (hw - c, -hh), (hw, -hh + c), (hw, hh - c),
            (hw - c, hh), (-hw + c, hh), (-hw, hh - c), (-hw, -hh + c),
        ], None
    if preset == 'ARCH':
        n_arc = max(3, segs // 2)
        arch_h = min(hw, 0.6 * h)
        v_spring = hh - arch_h
        pts = [(-hw, -hh), (hw, -hh)]
        for k in range(n_arc + 1):
            ang = math.pi * k / n_arc
            pts.append((hw * math.cos(ang), v_spring + arch_h * math.sin(ang)))
        return dedup_2d(pts, closed=True), None
    if preset == 'I_BEAM':
        tf = min(0.18 * h, 0.35 * h)
        tw = min(0.18 * w, 0.35 * w)
        htw = 0.5 * tw
        return [
            (-hw, -hh), (hw, -hh), (hw, -hh + tf), (htw, -hh + tf),
            (htw, hh - tf), (hw, hh - tf), (hw, hh), (-hw, hh),
            (-hw, hh - tf), (-htw, hh - tf), (-htw, -hh + tf), (-hw, -hh + tf),
        ], None
    # L_ANGLE
    t = min(0.25 * w, 0.25 * h)
    return [(-hw, -hh), (hw, -hh), (hw, -hh + t), (-hw + t, -hh + t), (-hw + t, hh), (-hw, hh)], None
