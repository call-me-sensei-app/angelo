# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python 2D profile editor math, 3-stage root/mid/tip profile morphing, procedural Extras
(Curls, Noise, Painted Thickness, Painted Twist, Masks with Affects-Only), and Mirror X helpers.

Zero ``bpy`` / ``numpy`` imports so every geometry invariant runs in millisecond host unit tests.
"""

import math

from . import hair_sculpt_math as hmath

CUSTOM_PROFILE_PRESETS = (
    'DIAMOND', 'CRESCENT', 'FLAT_RIBBON', 'OVAL',
    'TRIANGLE', 'TRAPEZOID', 'HALF_CIRCLE', 'STAR', 'WING',
)

EXTRA_KINDS = ('CURL', 'NOISE', 'THICKNESS', 'TWIST', 'MASK')

# Normalized 2D closed polygon loops in [-1, 1]^2: x = width across lock, y = depth outward.
_BUILTIN_2D_PROFILES = {
    'DIAMOND': ((-1.0, 0.0), (0.0, 0.85), (1.0, 0.0), (0.0, -0.55)),
    'FLAT_RIBBON': ((-1.0, -0.18), (-1.0, 0.22), (1.0, 0.22), (1.0, -0.18)),
    'TRIANGLE': ((-1.0, -0.35), (0.0, 0.90), (1.0, -0.35)),
    'TRAPEZOID': ((-1.0, -0.30), (-0.58, 0.68), (0.58, 0.68), (1.0, -0.30)),
    'CRESCENT': (
        (-1.0, -0.18), (-0.65, 0.45), (0.0, 0.85), (0.65, 0.45),
        (1.0, -0.18), (0.52, -0.02), (0.0, 0.14), (-0.52, -0.02),
    ),
    'OVAL': tuple(
        (math.cos(math.pi - 2.0 * math.pi * i / 8.0), 0.72 * math.sin(math.pi - 2.0 * math.pi * i / 8.0))
        for i in range(8)
    ),
    'HALF_CIRCLE': (
        (-1.0, -0.20), (-0.82, 0.44), (-0.38, 0.82), (0.38, 0.82),
        (0.82, 0.44), (1.0, -0.20), (0.0, -0.22),
    ),
    'STAR': (
        (-1.0, 0.0), (-0.42, 0.34), (0.0, 0.95), (0.42, 0.34),
        (1.0, 0.0), (0.42, -0.30), (0.0, -0.68), (-0.42, -0.30),
    ),
    'WING': (
        (-1.0, -0.25), (-0.45, 0.52), (0.15, 0.88), (0.78, 0.38),
        (1.0, -0.18), (0.32, -0.05), (-0.35, -0.36),
    ),
}


def _clamp(val, lo, hi):
    return lo if val < lo else (hi if val > hi else val)


def _signed_area_2d(pts):
    area = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        area += x0 * y1 - x1 * y0
    return 0.5 * area


def normalize_profile_2d(raw):
    """Validate and normalize a 2D closed profile (preset name or list of >= 3 ``[x, y]`` pairs)."""
    if isinstance(raw, str):
        key = raw.strip().upper()
        pts = _BUILTIN_2D_PROFILES.get(key, _BUILTIN_2D_PROFILES['DIAMOND'])
        return [(float(p[0]), float(p[1])) for p in pts]
    if not raw or len(raw) < 3:
        raise ValueError('Custom 2D profile requires at least 3 points')
    pts = [(_clamp(float(p[0]), -2.0, 2.0), _clamp(float(p[1]), -2.0, 2.0)) for p in raw]
    # Keep consistent clockwise/CCW winding so 3-stage morphing never twists inside-out.
    if _signed_area_2d(pts) > 0.0:
        pts.reverse()
    return pts


def resample_profile_2d(pts, count):
    """Uniformly resample a closed 2D profile polygon to ``count`` vertices by arc length."""
    n = len(pts)
    count = max(3, int(count))
    if n == count:
        return list(pts)
    segs = [math.hypot(pts[(i + 1) % n][0] - pts[i][0], pts[(i + 1) % n][1] - pts[i][1]) for i in range(n)]
    total = sum(segs)
    if total < 1e-8:
        return [pts[0]] * count
    out = []
    for k in range(count):
        target = (k / float(count)) * total
        acc = 0.0
        for i, slen in enumerate(segs):
            if acc + slen >= target or i == n - 1:
                t = 0.0 if slen < 1e-9 else _clamp((target - acc) / slen, 0.0, 1.0)
                a, b = pts[i], pts[(i + 1) % n]
                out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
                break
            acc += slen
    return out


def insert_profile_point(pts, x, y):
    """Insert a new point on the nearest edge of a 2D closed profile (interactive Profile Editor op)."""
    loop = list(pts)
    n = len(loop)
    if n < 3:
        raise ValueError('Profile needs at least 3 points')
    q = (_clamp(float(x), -1.5, 1.5), _clamp(float(y), -1.5, 1.5))
    best_i, best_d = 0, float('inf')
    for i in range(n):
        a, b = loop[i], loop[(i + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        denom = dx * dx + dy * dy
        t = 0.0 if denom < 1e-12 else _clamp(((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / denom, 0.0, 1.0)
        px, py = a[0] + dx * t, a[1] + dy * t
        d = math.hypot(q[0] - px, q[1] - py)
        if d < best_d:
            best_d, best_i = d, i
    loop.insert(best_i + 1, q)
    return loop


def delete_profile_point(pts, index):
    """Remove point ``index`` from a 2D profile while preserving at least 3 vertices."""
    if len(pts) <= 3:
        raise ValueError('A 2D hair profile must keep at least 3 points')
    idx = int(index) % len(pts)
    return [p for i, p in enumerate(pts) if i != idx]


def move_profile_point(pts, index, x, y, *, snap_step=0.0):
    """Move point ``index`` in a 2D profile with optional grid snap (Shift in Profile Editor)."""
    loop = list(pts)
    idx = int(index) % len(loop)
    nx, ny = _clamp(float(x), -1.5, 1.5), _clamp(float(y), -1.5, 1.5)
    if snap_step > 1e-6:
        nx = round(nx / snap_step) * snap_step
        ny = round(ny / snap_step) * snap_step
    loop[idx] = (nx, ny)
    return loop


def eval_piecewise_curve(knots, t, default=1.0):
    """Evaluate a sorted list of ``(v, value)`` knots linearly at ``t in [0, 1]``."""
    if not knots:
        return float(default)
    pts = sorted(((float(k[0]), float(k[1])) for k in knots), key=lambda pair: pair[0])
    if t <= pts[0][0]:
        return pts[0][1]
    if t >= pts[-1][0]:
        return pts[-1][1]
    for i in range(len(pts) - 1):
        v0, y0 = pts[i]
        v1, y1 = pts[i + 1]
        if v0 <= t <= v1:
            span = v1 - v0
            u = 0.0 if span < 1e-9 else (t - v0) / span
            return y0 + (y1 - y0) * u
    return pts[-1][1]


def _extra_mask_weight(extras, target_kind, t):
    """Compute effective ``1 - mask`` attenuation for ``target_kind`` at ``t`` honoring ``affects_only``."""
    w = 1.0
    tk = target_kind.upper()
    for ex in extras:
        if str(ex.get('kind', '')).upper() != 'MASK' or ex.get('enabled', True) is False:
            continue
        only = ex.get('affects_only')
        if only:
            allowed = {str(k).upper() for k in only}
            if tk not in allowed:
                continue
        m_val = _clamp(eval_piecewise_curve(ex.get('weights', ()), t, default=0.0), 0.0, 1.0)
        if ex.get('invert', False):
            m_val = 1.0 - m_val
        w *= (1.0 - m_val)
    return _clamp(w, 0.0, 1.0)


def _range_window(t, start_v, end_v):
    s = _clamp(float(start_v), 0.0, 0.99)
    e = _clamp(float(end_v), s + 0.01, 1.0)
    if t <= s or t >= e:
        return 0.0
    # Smooth fade-in over first 15% of active window so roots stay anchored!
    u = (t - s) / max(e - s, 1e-6)
    ramp = min(1.0, u / 0.15)
    return ramp * ramp * (3.0 - 2.0 * ramp)


def apply_extras_to_spine(spine_pts, extras, *, ref_center=None):
    """Apply procedural HairMesh/HairHarpy Extras (CURL, NOISE, THICKNESS, TWIST, MASK) along a spine.

    Returns ``(modified_pts, extra_scale_per_v, extra_twist_deg_per_v)`` so curling/noise deform
    the 3D spine with head-oriented frames while thickness & twist curves modulate cross-sections.
    """
    pts = [tuple(map(float, p)) for p in spine_pts]
    n = len(pts)
    if n < 2 or not extras:
        return pts, [1.0] * n, [0.0] * n

    active = [e for e in extras if isinstance(e, dict) and e.get('enabled', True) is not False]
    if not active:
        return pts, [1.0] * n, [0.0] * n

    rc = tuple(map(float, ref_center)) if ref_center is not None else (0.0, 0.0, 0.0)
    # Build twist-free head-oriented frames along original spine
    frames = []
    prev_side = None
    for i, p in enumerate(pts):
        tang = hmath.v_norm(hmath.v_sub(pts[min(n - 1, i + 1)], pts[max(0, i - 1)]))
        if hmath.v_len(tang) < 1e-6:
            tang = (0.0, 0.0, -1.0)
        out = hmath.v_sub(p, rc)
        out = hmath.v_norm(out) if hmath.v_len(out) > 1e-5 else (0.0, -1.0, 0.0)
        out_o = hmath.v_sub(out, hmath.v_scale(tang, hmath.v_dot(out, tang)))
        if hmath.v_len(out_o) < 1e-4:
            fb = (0.0, -1.0, 0.0) if abs(tang[1]) < 0.85 else (1.0, 0.0, 0.0)
            out_o = hmath.v_sub(fb, hmath.v_scale(tang, hmath.v_dot(fb, tang)))
        out_o = hmath.v_norm(out_o)
        side = hmath.v_norm(hmath.v_cross(tang, out_o))
        if prev_side is not None and hmath.v_dot(side, prev_side) < 0.0:
            side = hmath.v_scale(side, -1.0)
            out_o = hmath.v_scale(out_o, -1.0)
        prev_side = side
        frames.append((side, out_o, tang))

    mod_pts = list(pts)
    scales = [1.0] * n
    twists = [0.0] * n
    for i in range(n):
        t = i / float(n - 1)
        side, out_o, _tang = frames[i]
        dx_s, dx_o = 0.0, 0.0
        for ex in active:
            kind = str(ex.get('kind', '')).upper()
            if kind == 'MASK':
                continue
            mw = _extra_mask_weight(active, kind, t)
            if mw <= 1e-5:
                continue
            if kind == 'CURL':
                win = _range_window(t, ex.get('start_v', 0.15), ex.get('end_v', 1.0)) * mw
                if win > 1e-5:
                    turns = float(ex.get('turns', 2.0))
                    rad = float(ex.get('radius', 0.018))
                    phase = math.radians(float(ex.get('phase_deg', 0.0)))
                    taper = float(ex.get('taper_radius', 0.75))
                    r_eff = rad * win * (1.0 - (1.0 - taper) * t)
                    ang = 2.0 * math.pi * turns * t + phase
                    dx_s += r_eff * math.cos(ang)
                    dx_o += r_eff * math.sin(ang)
                    if ex.get('thin_crowded', True) and abs(turns) > 1.2:
                        crowd = max(0.55, 1.0 - 0.07 * min(abs(turns), 5.0) * win)
                        scales[i] *= crowd
            elif kind == 'NOISE':
                win = _range_window(t, ex.get('start_v', 0.10), ex.get('end_v', 1.0)) * mw
                if win > 1e-5:
                    amp = float(ex.get('amplitude', 0.010)) * win
                    freq = float(ex.get('frequency', 3.5))
                    seed = float(ex.get('seed', 0.0))
                    dx_s += amp * math.sin(2.0 * math.pi * freq * t + seed * 1.37)
                    dx_o += amp * 0.65 * math.cos(2.0 * math.pi * (freq * 1.31) * t + seed * 2.19)
            elif kind == 'THICKNESS':
                k_val = eval_piecewise_curve(ex.get('weights', ()), t, default=1.0)
                scales[i] *= max(0.15, 1.0 + (k_val - 1.0) * mw)
            elif kind == 'TWIST':
                deg = eval_piecewise_curve(ex.get('weights', ()), t, default=float(ex.get('angle_deg', 0.0)))
                twists[i] += deg * mw
        mod_pts[i] = hmath.v_add(mod_pts[i], hmath.v_add(hmath.v_scale(side, dx_s), hmath.v_scale(out_o, dx_o)))
    return mod_pts, scales, twists


def sweep_custom_profile_lock(
    spine_pts,
    width,
    thickness,
    *,
    profile_root='DIAMOND',
    profile_mid=None,
    profile_tip=None,
    root_taper=0.72,
    tip_taper=0.09,
    tip_collapse=True,
    tip_collapse_start=0.68,
    roll_deg=0.0,
    extras=(),
    ref_center=None,
):
    """Sweep a custom 2D profile (or 3-stage Root→Mid→Tip morph) + Extras stack into a watertight mesh."""
    pts = [tuple(map(float, p)) for p in spine_pts]
    if len(pts) < 3:
        raise ValueError('Custom profile hair lock requires at least 3 spine points')
    w_base = max(float(width), 0.002)
    th_base = max(float(thickness), 0.001)

    p_root = normalize_profile_2d(profile_root)
    p_mid = normalize_profile_2d(profile_mid) if profile_mid is not None else p_root
    p_tip = normalize_profile_2d(profile_tip) if profile_tip is not None else p_mid
    n_ring = max(len(p_root), len(p_mid), len(p_tip))
    p_root = resample_profile_2d(p_root, n_ring)
    p_mid = resample_profile_2d(p_mid, n_ring)
    p_tip = resample_profile_2d(p_tip, n_ring)

    spine, extra_scales, extra_twists = apply_extras_to_spine(pts, extras, ref_center=ref_center)
    n_v = len(spine)
    rc = tuple(map(float, ref_center)) if ref_center is not None else (0.0, 0.0, 0.0)
    collapse = bool(tip_collapse) and n_v >= 3
    body_v = (n_v - 1) if collapse else n_v
    c_start = _clamp(float(tip_collapse_start), 0.05, 0.95)

    verts, ring_groups = [], []
    prev_side = None
    for iv in range(body_v):
        vf = iv / float(n_v - 1)
        p = spine[iv]
        tang = hmath.v_norm(hmath.v_sub(spine[min(n_v - 1, iv + 1)], spine[max(0, iv - 1)]))
        if hmath.v_len(tang) < 1e-6:
            tang = (0.0, 0.0, -1.0)
        out = hmath.v_sub(p, rc)
        out = hmath.v_norm(out) if hmath.v_len(out) > 1e-5 else (0.0, -1.0, 0.0)
        out_o = hmath.v_sub(out, hmath.v_scale(tang, hmath.v_dot(out, tang)))
        if hmath.v_len(out_o) < 1e-4:
            fb = (0.0, -1.0, 0.0) if abs(tang[1]) < 0.85 else (1.0, 0.0, 0.0)
            out_o = hmath.v_sub(fb, hmath.v_scale(tang, hmath.v_dot(fb, tang)))
        out_o = hmath.v_norm(out_o)
        side = hmath.v_norm(hmath.v_cross(tang, out_o))
        if prev_side is not None and hmath.v_dot(side, prev_side) < 0.0:
            side = hmath.v_scale(side, -1.0)
            out_o = hmath.v_scale(out_o, -1.0)
        prev_side = side

        ang = math.radians(float(roll_deg) * vf + extra_twists[iv])
        if abs(ang) > 1e-6:
            ca, sa = math.cos(ang), math.sin(ang)
            side, out_o = (
                hmath.v_norm(hmath.v_add(hmath.v_scale(side, ca), hmath.v_scale(out_o, sa))),
                hmath.v_norm(hmath.v_add(hmath.v_scale(side, -sa), hmath.v_scale(out_o, ca))),
            )

        env = hmath.taper_envelope(vf, root_taper=root_taper, tip_taper=tip_taper) * extra_scales[iv]
        if collapse and vf >= c_start:
            u = _clamp((vf - c_start) / max(1.0 - c_start, 1e-6), 0.0, 1.0)
            env *= max(1.0 - u * 0.88, 0.12)
        hw = 0.5 * w_base * max(env, 0.04)
        ht = 0.5 * th_base * max(env, 0.04)

        if vf <= 0.5:
            u = vf * 2.0
            prof = [(p_root[k][0] + (p_mid[k][0] - p_root[k][0]) * u,
                     p_root[k][1] + (p_mid[k][1] - p_root[k][1]) * u) for k in range(n_ring)]
        else:
            u = (vf - 0.5) * 2.0
            prof = [(p_mid[k][0] + (p_tip[k][0] - p_mid[k][0]) * u,
                     p_mid[k][1] + (p_tip[k][1] - p_mid[k][1]) * u) for k in range(n_ring)]

        base_vi = len(verts)
        for px, py in prof:
            q = hmath.v_add(p, hmath.v_add(hmath.v_scale(side, px * hw), hmath.v_scale(out_o, py * ht)))
            verts.append(q)
        ring_groups.append((vf, list(range(base_vi, base_vi + n_ring))))

    root_center_idx = len(verts)
    verts.append(spine[0])
    ring_groups[0][1].append(root_center_idx)

    tip_idx = len(verts)
    verts.append(spine[-1])
    if collapse:
        ring_groups.append((1.0, [tip_idx]))
    else:
        ring_groups[-1][1].append(tip_idx)

    # Check outward orientation on first body quad.
    n0 = hmath._quad_normal(verts[0], verts[1], verts[n_ring + 1], verts[n_ring])
    radial0 = hmath.v_sub(verts[0], spine[0])
    flip = hmath.v_dot(n0, radial0) < 0.0

    faces, face_uvs = [], []

    def add_poly(poly, uvs):
        if flip:
            faces.append(tuple(reversed(poly)))
            face_uvs.append(tuple(reversed(uvs)))
        else:
            faces.append(poly)
            face_uvs.append(uvs)

    v_denom = float(n_v - 1)
    for iv in range(body_v - 1):
        v0, v1 = iv / v_denom, (iv + 1) / v_denom
        for k in range(n_ring):
            kn = (k + 1) % n_ring
            u0, u1 = k / float(n_ring), (k + 1) / float(n_ring)
            a, b = iv * n_ring + k, iv * n_ring + kn
            c, d = (iv + 1) * n_ring + kn, (iv + 1) * n_ring + k
            add_poly((a, b, c, d), ((u0, v0), (u1, v0), (u1, v1), (u0, v1)))

    # Watertight root fan
    for k in range(n_ring):
        kn = (k + 1) % n_ring
        u0, u1 = k / float(n_ring), (k + 1) / float(n_ring)
        add_poly((root_center_idx, kn, k), ((0.5, 0.0), (u1, 0.0), (u0, 0.0)))

    # Watertight razor tip fan (or flat tip fan when not collapsed)
    last_base = (body_v - 1) * n_ring
    v_last = (body_v - 1) / v_denom
    for k in range(n_ring):
        kn = (k + 1) % n_ring
        u0, u1 = k / float(n_ring), (k + 1) / float(n_ring)
        add_poly((last_base + k, last_base + kn, tip_idx), ((u0, v_last), (u1, v_last), (0.5 * (u0 + u1), 1.0)))

    return {
        'verts': verts,
        'faces': faces,
        'face_uvs': face_uvs,
        'n_u': n_ring,
        'n_v': n_v,
        'cyclic_u': True,
        'profile': profile_root if isinstance(profile_root, str) else 'CUSTOM',
        'tip_collapsed': collapse,
        'ring_groups': ring_groups,
    }


def mirror_polyline_x(pts, center_x=0.0):
    """Mirror a 3D polyline across plane ``X = center_x``."""
    cx = float(center_x)
    return [(2.0 * cx - float(p[0]), float(p[1]), float(p[2])) for p in pts]


def mirror_curves_x(curves_world, center_x=0.0):
    """Mirror a set of wall guide curves across ``X = center_x``, reversing U order to keep outward normals."""
    mirrored = [mirror_polyline_x(c, center_x=center_x) for c in curves_world]
    if len(mirrored) >= 2:
        mirrored.reverse()
    return mirrored
