# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python geometric validation and station subdivision for create_lathe & create_sweep (no bpy)."""

from collections import Counter
import math

from .refusal_codes import RefusalError
import struct

POLE_EPS = 1e-6
MAX_EXTRA_STATION_CAP = 512


def _cross2(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment_2d(p, a, b, eps):
    return (
        min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
    )


def segments_intersect_2d(a, b, c, d, eps=1e-9):
    """True when closed 2D segments ``ab`` and ``cd`` intersect or touch (including collinear overlap)."""
    if (max(a[0], b[0]) + eps < min(c[0], d[0]) or max(c[0], d[0]) + eps < min(a[0], b[0])
            or max(a[1], b[1]) + eps < min(c[1], d[1]) or max(c[1], d[1]) + eps < min(a[1], b[1])):
        return False
    o1 = _cross2(a, b, c)
    o2 = _cross2(a, b, d)
    o3 = _cross2(c, d, a)
    o4 = _cross2(c, d, b)
    scale = max(
        math.hypot(b[0] - a[0], b[1] - a[1]),
        math.hypot(d[0] - c[0], d[1] - c[1]),
        1e-12,
    )
    tol = eps * scale
    if ((o1 > tol and o2 < -tol) or (o1 < -tol and o2 > tol)) and ((o3 > tol and o4 < -tol) or (o3 < -tol and o4 > tol)):
        return True
    if abs(o1) <= tol and _on_segment_2d(c, a, b, eps):
        return True
    if abs(o2) <= tol and _on_segment_2d(d, a, b, eps):
        return True
    if abs(o3) <= tol and _on_segment_2d(a, c, d, eps):
        return True
    if abs(o4) <= tol and _on_segment_2d(b, c, d, eps):
        return True
    return False


def is_simple_polyline_2d(pts, closed=False):
    """True when a 2D polyline or closed polygon has nonzero edges, no self-fold and no self-intersection."""
    n = len(pts)
    if n < (3 if closed else 2):
        return False
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1e-12)
    eps = 1e-9 * span
    seg_count = n if closed else (n - 1)
    segs = []
    for i in range(seg_count):
        a, b = pts[i], pts[(i + 1) % n]
        if math.hypot(b[0] - a[0], b[1] - a[1]) <= eps:
            return False
        segs.append((a, b))
    # Consecutive segments must not fold back 180 degrees onto each other.
    adj_pairs = seg_count if closed else (seg_count - 1)
    for i in range(adj_pairs):
        a, b = segs[i]
        _, c = segs[(i + 1) % seg_count]
        d1x, d1y = b[0] - a[0], b[1] - a[1]
        d2x, d2y = c[0] - b[0], c[1] - b[1]
        l1, l2 = math.hypot(d1x, d1y), math.hypot(d2x, d2y)
        if l1 > 0.0 and l2 > 0.0 and (d1x * d2x + d1y * d2y) / (l1 * l2) < -0.99999:
            return False
    for i in range(seg_count):
        a, b = segs[i]
        for j in range(i + 2, seg_count):
            if closed and i == 0 and j == seg_count - 1:
                continue
            c, d = segs[j]
            if segments_intersect_2d(a, b, c, d, eps=eps):
                return False
    return True


def polylines_intersect_2d(poly_a, poly_b, closed_a=False, closed_b=False):
    """True when any segment of ``poly_a`` intersects any segment of ``poly_b``."""
    na, nb = len(poly_a), len(poly_b)
    sa = na if closed_a else max(0, na - 1)
    sb = nb if closed_b else max(0, nb - 1)
    all_pts = list(poly_a) + list(poly_b)
    if not all_pts:
        return False
    span = max(
        max(p[0] for p in all_pts) - min(p[0] for p in all_pts),
        max(p[1] for p in all_pts) - min(p[1] for p in all_pts),
        1e-12,
    )
    eps = 1e-9 * span
    for i in range(sa):
        a, b = poly_a[i], poly_a[(i + 1) % na]
        for j in range(sb):
            c, d = poly_b[j], poly_b[(j + 1) % nb]
            if segments_intersect_2d(a, b, c, d, eps=eps):
                return True
    return False


def lathe_pole_eps(pts):
    """Scale-relative revolution-axis pole snapping radius."""
    max_r = max((float(p[0]) for p in pts), default=0.0)
    return max(POLE_EPS, 1e-4 * max_r)


def _signed_area_2d(pts):
    n = len(pts)
    if n < 3:
        return 0.0
    return 0.5 * math.fsum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))


def _point_in_tri_2d(p, a, b, c, eps=1e-11):
    return _cross2(a, b, p) >= -eps and _cross2(b, c, p) >= -eps and _cross2(c, a, p) >= -eps


def _verify_boundary_coverage(order, tris):
    """Verify every directed boundary edge appears once and every internal diagonal is shared twice."""
    n = len(order)
    boundary = {(order[k], order[(k + 1) % n]) for k in range(n)}
    counts = Counter()
    for ia, ib, ic in tris:
        counts[(ia, ib)] += 1
        counts[(ib, ic)] += 1
        counts[(ic, ia)] += 1
    for edge in boundary:
        if counts[edge] != 1 or counts[(edge[1], edge[0])] != 0:
            raise RefusalError('polygon cap triangulation failed boundary edge coverage check', code='VALIDATION')
    for (u, v), cnt in counts.items():
        if (u, v) in boundary:
            continue
        if cnt != 1 or counts[(v, u)] != 1:
            raise RefusalError('polygon cap triangulation produced non-manifold internal diagonal', code='VALIDATION')


def triangulate_polygon_2d(pts):
    """O(n^2) scale-normalized ear-clipping triangulation of a simple 2D polygon into CCW triples."""
    n = len(pts)
    if n < 3:
        return []
    if not is_simple_polyline_2d(pts, closed=True):
        raise RefusalError('polygon cap contour is self-intersecting or degenerate', code='VALIDATION')

    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    cx, cy = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys))
    scale = max(max(xs) - min(xs), max(ys) - min(ys))
    if scale <= 1e-15:
        raise RefusalError('polygon cap contour has zero extent', code='VALIDATION')
    inv_s = 1.0 / scale
    npts = [((x - cx) * inv_s, (y - cy) * inv_s) for x, y in zip(xs, ys)]

    area = _signed_area_2d(npts)
    if abs(area) <= 1e-12:
        raise RefusalError('polygon cap contour encloses zero area', code='VALIDATION')
    if n == 3:
        return [(0, 1, 2)] if area > 0.0 else [(0, 2, 1)]

    order = list(range(n)) if area > 0.0 else list(reversed(range(n)))
    rem = list(order)

    def _is_reflex(pos):
        m = len(rem)
        return _cross2(npts[rem[(pos - 1) % m]], npts[rem[pos]], npts[rem[(pos + 1) % m]]) <= 1e-12

    reflex = {rem[pos] for pos in range(n) if _is_reflex(pos)}
    tris = []
    start = 0
    while len(rem) > 3:
        m = len(rem)
        clipped = False
        for pass_eps in (1e-11, -1e-11):
            for offset in range(m):
                idx = (start + offset) % m
                ib = rem[idx]
                if ib in reflex and pass_eps > 0.0:
                    continue
                ia, ic = rem[(idx - 1) % m], rem[(idx + 1) % m]
                a, b, c = npts[ia], npts[ib], npts[ic]
                if _cross2(a, b, c) <= (1e-12 if pass_eps > 0.0 else 0.0):
                    continue
                if any(_point_in_tri_2d(npts[ik], a, b, c, eps=pass_eps) for ik in reflex if ik not in (ia, ib, ic)):
                    continue
                tris.append((ia, ib, ic))
                reflex.discard(ib)
                rem.pop(idx)
                new_m = len(rem)
                for check_pos in ((idx - 1) % new_m, idx % new_m):
                    vid = rem[check_pos]
                    if _is_reflex(check_pos):
                        reflex.add(vid)
                    else:
                        reflex.discard(vid)
                start = idx % new_m
                clipped = True
                break
            if clipped:
                break
        if not clipped:
            raise RefusalError('polygon cap triangulation failed to find a valid ear', code='VALIDATION')

    if len(rem) == 3 and _cross2(npts[rem[0]], npts[rem[1]], npts[rem[2]]) > 0.0:
        tris.append((rem[0], rem[1], rem[2]))
    if len(tris) != n - 2:
        raise RefusalError(f'polygon cap triangulation incomplete ({len(tris)} of {n - 2} triangles)', code='VALIDATION')
    _verify_boundary_coverage(order, tris)
    tri_area = math.fsum(0.5 * _cross2(npts[ia], npts[ib], npts[ic]) for ia, ib, ic in tris)
    if abs(tri_area - abs(area)) > 1e-5 * abs(area):
        raise RefusalError('polygon cap triangulation area mismatch', code='VALIDATION')
    return tris


def _closed_axis_runs(on_axis):
    """Count cyclic contiguous runs of axis-touching points and their lengths."""
    n = len(on_axis)
    if not any(on_axis):
        return []
    if all(on_axis):
        return [n]
    start = next(i for i in range(n) if not on_axis[i])
    runs = []
    cur = 0
    for step in range(n):
        if on_axis[(start + step) % n]:
            cur += 1
        elif cur:
            runs.append(cur)
            cur = 0
    if cur:
        runs.append(cur)
    return runs


def validate_lathe_meridian(curves, closed_loop, pole_eps, *, require_solid=False):
    """Validate completed lathe meridian curves after snapping, capping or hollow offsetting."""
    if not curves:
        raise RefusalError('create_lathe produced no profile curves', code='VALIDATION')
    for curve in curves:
        m = len(curve)
        if m < (3 if closed_loop else 2):
            raise RefusalError('create_lathe profile collapsed to too few distinct points', code='VALIDATION')
        if closed_loop:
            runs = _closed_axis_runs([p[0] <= pole_eps for p in curve])
            # Allow 0 axis touches (torus) or one/more separate axis boundary segments (>= 2 points each,
            # e.g. capped cylinder or closed hollow cylinder); reject isolated 1-point touches (pinched poles).
            if any(run < 2 for run in runs) or (len(runs) == 1 and runs[0] == m):
                raise RefusalError(
                    'create_lathe closed profile has an isolated revolution-axis touch '
                    'that creates a pinched non-manifold pole', code='VALIDATION')
        else:
            if any(p[0] <= pole_eps for p in curve[1:-1]):
                raise RefusalError(
                    'create_lathe profile touches the revolution axis at an interior point, creating a pinched non-manifold pole', code='VALIDATION')
        if not is_simple_polyline_2d(curve, closed=closed_loop):
            raise RefusalError('create_lathe profile self-intersects or folds back on itself', code='VALIDATION')

    if len(curves) == 2:
        outer, inner = curves
        if polylines_intersect_2d(outer, inner, closed_a=False, closed_b=False):
            raise RefusalError('create_lathe hollow inner shell intersects the outer shell', code='VALIDATION')
        out_h = sorted((outer[0][1], outer[-1][1]))
        in_h = sorted((inner[0][1], inner[-1][1]))
        if in_h[0] <= out_h[0] + 1e-9 or in_h[1] >= out_h[1] - 1e-9 or in_h[1] - in_h[0] <= 1e-9:
            raise RefusalError('create_lathe hollow inner shell poles escaped or collapsed inside the outer shell', code='VALIDATION')
        out_area = abs(_signed_area_2d(outer))
        in_area = abs(_signed_area_2d(inner))
        span = max(max(p[0] for p in outer), out_h[1] - out_h[0], 1e-9)
        if out_area - in_area <= 1e-10 * (span ** 2):
            raise RefusalError('create_lathe hollow wall encloses zero area', code='VALIDATION')
        return

    if require_solid:
        curve = curves[0]
        all_r = [p[0] for p in curve]
        all_h = [p[1] for p in curve]
        span = max(max(all_r) - min(all_r), max(all_h) - min(all_h), 1e-9)
        area = abs(_signed_area_2d(curve))
        if area <= 1e-10 * (span ** 2):
            raise RefusalError('create_lathe solid profile encloses zero area', code='VALIDATION')


def _f32_point(p):
    return struct.unpack('<3f', struct.pack('<3f', float(p[0]), float(p[1]), float(p[2])))


def validate_sweep_path_3d(pts, closed=False):
    """Reject collapsed float32 spans, 180-degree reversals and collinear closed sweep paths."""
    n = len(pts)
    if n < (3 if closed else 2):
        raise RefusalError('create_sweep path requires at least %d distinct points' % (3 if closed else 2), code='VALIDATION')
    f32 = [_f32_point(p) for p in pts]
    seg_count = n if closed else (n - 1)
    dirs = []
    for i in range(seg_count):
        a, b = f32[i], f32[(i + 1) % n]
        dx, dy, dz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        length = math.sqrt(dx * dx + dy * dy + dz * dz)
        if length <= 1e-6:
            raise RefusalError('create_sweep path contains consecutive points that collapse at float32 BMesh precision', code='VALIDATION')
        inv = 1.0 / length
        dirs.append((dx * inv, dy * inv, dz * inv))

    pair_count = seg_count if closed else (seg_count - 1)
    max_cross = 0.0
    for i in range(pair_count):
        d_in = dirs[i]
        d_out = dirs[(i + 1) % seg_count]
        dot = d_in[0] * d_out[0] + d_in[1] * d_out[1] + d_in[2] * d_out[2]
        if dot < -0.999:
            raise RefusalError('create_sweep path reverses 180 degrees onto itself', code='VALIDATION')
        cx = d_in[1] * d_out[2] - d_in[2] * d_out[1]
        cy = d_in[2] * d_out[0] - d_in[0] * d_out[2]
        cz = d_in[0] * d_out[1] - d_in[1] * d_out[0]
        cross_len = math.sqrt(cx * cx + cy * cy + cz * cz)
        if cross_len > max_cross:
            max_cross = cross_len

    if closed and max_cross <= 1e-7:
        raise RefusalError('create_sweep closed_path cannot be collinear', code='VALIDATION')


def twist_station_steps(twist):
    """Shared twist subdivision step count (>= 2 when nonzero) for preflight estimation and builder."""
    val = abs(float(twist))
    if val <= 1e-6:
        return 0
    return max(2, int(math.ceil(val / (math.pi / 6.0))))


def required_sweep_extra_stations(twist, scale_curve):
    """Upper bound on extra interpolated stations added for twist resolution and scale_curve knots."""
    extra = 0
    if scale_curve is not None and len(scale_curve) >= 3:
        extra += len(scale_curve) - 2
    steps = twist_station_steps(twist)
    if steps:
        extra += steps - 1
    return extra


def sweep_station_count(n_base, twist=0.0, scale_curve=None, *, max_extra_cap=MAX_EXTRA_STATION_CAP):
    """Shared station-count policy for preflight estimation and runtime ``subdivide_sweep_stations``.

    All base sampled stations are always preserved verbatim; extra twist/scale_curve stations
    are only added up to ``max_extra_cap`` so dense Catmull-Rom paths are never undercounted.
    """
    extra = required_sweep_extra_stations(twist, scale_curve)
    if extra <= 0 or n_base >= max_extra_cap:
        return n_base
    return min(max_extra_cap, n_base + extra)


def subdivide_sweep_stations(pts, closed=False, twist=0.0, scale_curve=None, max_stations=MAX_EXTRA_STATION_CAP):
    """Insert arc-length stations at scale_curve knots and bounded twist steps while keeping corners."""
    need_curve = scale_curve is not None and len(scale_curve) >= 3
    twist_steps = twist_station_steps(twist)
    if not need_curve and not twist_steps:
        return pts
    n = len(pts)
    seg_count = n if closed else (n - 1)
    seg_lens = [math.dist(pts[i], pts[(i + 1) % n]) for i in range(seg_count)]
    total = math.fsum(seg_lens)
    if total <= 1e-12:
        return pts
    cum = [0.0]
    for seg_len in seg_lens:
        cum.append(cum[-1] + seg_len / total)
    existing = cum[:-1] if closed else cum

    targets = []
    if need_curve:
        k = len(scale_curve) - 1
        targets.extend(idx / k for idx in range(1, k))
    if twist_steps:
        targets.extend(idx / twist_steps for idx in range(1, twist_steps))

    merged = sorted(existing)
    for t in sorted(targets):
        if len(merged) >= max_stations:
            break
        if all(abs(t - ex) > 1e-5 for ex in merged):
            merged.append(t)
            merged.sort()

    out = []
    seg_idx = 0
    for s in merged:
        while seg_idx < seg_count - 1 and s > cum[seg_idx + 1] + 1e-9:
            seg_idx += 1
        s0, s1 = cum[seg_idx], cum[seg_idx + 1]
        a, b = pts[seg_idx], pts[(seg_idx + 1) % n]
        u = 0.0 if (s1 - s0) <= 1e-12 else max(0.0, min(1.0, (s - s0) / (s1 - s0)))
        out.append((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u))
    return out
