# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python human-artist hair topology & curve tools: Y-branch split ends, trunk merging,
Scissors (curve & wall split), Crown parting/whorl attachment, Anchor Sculpt Brush,
Average Curve, Optimize Anchors (RDP), and horizontal Edge-Loop Guide alignment.

Zero ``bpy`` / ``numpy`` imports so every topological invariant is unit-testable in milliseconds.
"""

import math

from . import hair_sculpt_math as hmath

PARTING_STYLES = ('CENTER', 'LEFT_SIDE', 'RIGHT_SIDE', 'DIAGONAL', 'WHORL')
BRUSH_MODES = ('MOVE', 'SMOOTH', 'INFLATE', 'SHRINK')


def _clamp(val, lo, hi):
    return lo if val < lo else (hi if val > hi else val)


def _smoothstep(t):
    s = _clamp(t, 0.0, 1.0)
    return s * s * (3.0 - 2.0 * s)


def _frame_at(pts, i, rc, prev_side=None):
    n = len(pts)
    p = pts[i]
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
    return side, out_o, tang


# ---------------------------------------------------------------------------
# Y-Branch Split Ends (Watertight 8 -> 5+5 or compact 4 -> 3+3 manifold fork)
# ---------------------------------------------------------------------------

def build_y_branch_lock(
    spine_pts,
    width=0.044,
    thickness=0.016,
    *,
    split_v=0.56,
    spread=0.028,
    root_taper=0.72,
    tip_taper=0.08,
    compact=False,
    ref_center=None,
):
    """Build a 100% watertight, all-quad-body manifold Y-split hair lock with two welded razor tips."""
    pts = [tuple(map(float, p)) for p in spine_pts]
    if len(pts) < 6:
        pts = hmath.resample_polyline(pts, 12, cyclic=False)
    n_v = len(pts)
    sv = _clamp(float(split_v), 0.25, 0.82)
    split_iv = max(2, min(n_v - 3, int(round(sv * (n_v - 1)))))
    rc = tuple(map(float, ref_center)) if ref_center is not None else (0.0, 0.0, 0.0)
    w_base = max(float(width), 0.004)
    th_base = max(float(thickness), 0.002)
    sp = max(float(spread), 0.004)

    # Trunk profile loops (matching exact half-edge split!)
    if compact:
        trunk_prof = ((-1.0, 0.0), (0.0, 0.90), (1.0, 0.0), (0.0, -0.55))
        left_map, right_map = (0, 1, 3), (1, 2, 3)
        child_l_prof = ((-1.0, 0.0), (0.15, 0.85), (0.65, -0.45))
        child_r_prof = ((-0.15, 0.85), (1.0, 0.0), (-0.65, -0.45))
    else:
        trunk_prof = (
            (-1.0, 0.0), (-0.52, 0.68), (0.0, 0.90), (0.52, 0.68),
            (1.0, 0.0), (0.52, -0.42), (0.0, -0.55), (-0.52, -0.42),
        )
        left_map, right_map = (0, 1, 2, 6, 7), (2, 3, 4, 5, 6)
        child_l_prof = ((-1.0, 0.0), (-0.42, 0.72), (0.45, 0.65), (0.45, -0.42), (-0.42, -0.42))
        child_r_prof = ((-0.45, 0.65), (0.42, 0.72), (1.0, 0.0), (0.42, -0.42), (-0.45, -0.42))

    n_t = len(trunk_prof)
    n_c = len(left_map)
    verts = []
    ring_groups = []
    frames = []
    prev_s = None
    for i in range(n_v):
        s, o, tg = _frame_at(pts, i, rc, prev_s)
        prev_s = s
        frames.append((s, o, tg))

    # 1. Trunk rings iv = 0 .. split_iv (inclusive)
    trunk_rings = []
    for iv in range(split_iv + 1):
        vf = iv / float(n_v - 1)
        env = hmath.taper_envelope(vf, root_taper=root_taper, tip_taper=tip_taper)
        hw = 0.5 * w_base * max(env, 0.15)
        ht = 0.5 * th_base * max(env, 0.15)
        side, out_o, _tg = frames[iv]
        p = pts[iv]
        ring = []
        for px, py in trunk_prof:
            ring.append(len(verts))
            verts.append(hmath.v_add(p, hmath.v_add(hmath.v_scale(side, px * hw), hmath.v_scale(out_o, py * ht))))
        trunk_rings.append(ring)
        ring_groups.append((vf, list(ring)))

    # 2. Left & Right branch rings iv = split_iv + 1 .. n_v - 2 (final point n_v - 1 is welded razor tip!)
    left_rings = [[trunk_rings[split_iv][idx] for idx in left_map]]
    right_rings = [[trunk_rings[split_iv][idx] for idx in right_map]]
    branch_steps = max(1, (n_v - 1) - split_iv)

    for iv in range(split_iv + 1, n_v - 1):
        vf = iv / float(n_v - 1)
        u = (iv - split_iv) / float(branch_steps)
        off_mag = sp * (0.28 + 0.72 * _smoothstep(u))
        taper_u = max(0.14, 1.0 - 0.86 * (u ** 1.25))
        env = hmath.taper_envelope(vf, root_taper=root_taper, tip_taper=tip_taper)
        hw_b = 0.30 * w_base * max(env * taper_u, 0.08)
        ht_b = 0.44 * th_base * max(env * taper_u, 0.08)
        side, out_o, _tg = frames[iv]
        p_l = hmath.v_add(pts[iv], hmath.v_scale(side, -off_mag))
        p_r = hmath.v_add(pts[iv], hmath.v_scale(side, off_mag))

        rl, rr = [], []
        for px, py in child_l_prof:
            rl.append(len(verts))
            verts.append(hmath.v_add(p_l, hmath.v_add(hmath.v_scale(side, px * hw_b), hmath.v_scale(out_o, py * ht_b))))
        for px, py in child_r_prof:
            rr.append(len(verts))
            verts.append(hmath.v_add(p_r, hmath.v_add(hmath.v_scale(side, px * hw_b), hmath.v_scale(out_o, py * ht_b))))
        left_rings.append(rl)
        right_rings.append(rr)
        ring_groups.append((vf, list(rl)))
        ring_groups.append((vf, list(rr)))

    # 3. Root center + Two welded razor tips!
    root_idx = len(verts)
    verts.append(pts[0])
    ring_groups[0][1].append(root_idx)

    end_side, _end_o, _end_tg = frames[-1]
    tip_l_idx = len(verts)
    verts.append(hmath.v_add(pts[-1], hmath.v_scale(end_side, -sp * 1.05)))
    tip_r_idx = len(verts)
    verts.append(hmath.v_add(pts[-1], hmath.v_scale(end_side, sp * 1.05)))
    ring_groups.append((1.0, [tip_l_idx]))
    ring_groups.append((1.0, [tip_r_idx]))

    # Check outward orientation on first trunk quad.
    n0 = hmath._quad_normal(
        verts[trunk_rings[0][0]], verts[trunk_rings[0][1]],
        verts[trunk_rings[1][1]], verts[trunk_rings[1][0]],
    )
    flip = hmath.v_dot(n0, hmath.v_sub(verts[trunk_rings[0][0]], pts[0])) < 0.0

    faces, face_uvs = [], []

    def add_poly(poly, uvs):
        if flip:
            faces.append(tuple(reversed(poly)))
            face_uvs.append(tuple(reversed(uvs)))
        else:
            faces.append(poly)
            face_uvs.append(uvs)

    v_denom = float(n_v - 1)
    # Root cap fan
    for k in range(n_t):
        kn = (k + 1) % n_t
        add_poly((root_idx, trunk_rings[0][kn], trunk_rings[0][k]), ((0.5, 0.0), (kn / float(n_t), 0.0), (k / float(n_t), 0.0)))

    # Trunk body quads
    for iv in range(split_iv):
        v0, v1 = iv / v_denom, (iv + 1) / v_denom
        r0, r1 = trunk_rings[iv], trunk_rings[iv + 1]
        for k in range(n_t):
            kn = (k + 1) % n_t
            u0, u1 = k / float(n_t), (k + 1) / float(n_t)
            add_poly((r0[k], r0[kn], r1[kn], r1[k]), ((u0, v0), (u1, v0), (u1, v1), (u0, v1)))

    # Left & Right branch quads + razor tip fans
    for branch_rings, tip_idx, u_base in ((left_rings, tip_l_idx, 0.0), (right_rings, tip_r_idx, 0.5)):
        for bi in range(len(branch_rings) - 1):
            v0 = (split_iv + bi) / v_denom
            v1 = (split_iv + bi + 1) / v_denom
            r0, r1 = branch_rings[bi], branch_rings[bi + 1]
            for k in range(n_c):
                kn = (k + 1) % n_c
                u0 = u_base + 0.5 * (k / float(n_c))
                u1 = u_base + 0.5 * ((k + 1) / float(n_c))
                add_poly((r0[k], r0[kn], r1[kn], r1[k]), ((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
        rlast = branch_rings[-1]
        v_pen = (n_v - 2) / v_denom
        for k in range(n_c):
            kn = (k + 1) % n_c
            u0 = u_base + 0.5 * (k / float(n_c))
            u1 = u_base + 0.5 * ((k + 1) / float(n_c))
            add_poly((rlast[k], rlast[kn], tip_idx), ((u0, v_pen), (u1, v_pen), (0.5 * (u0 + u1), 1.0)))

    return {
        'verts': verts, 'faces': faces, 'face_uvs': face_uvs, 'n_u': n_t, 'n_v': n_v,
        'cyclic_u': True, 'profile': 'Y_BRANCH', 'tip_collapsed': True, 'split_v': sv,
        'ring_groups': ring_groups,
    }


def merge_wall_trunks(curves_a, curves_b, *, merge_v=0.38, samples_v=14):
    """Smoothly zip the upper root trunks of two lock curve sets onto a shared trunk centerline."""
    ca = [hmath.resample_polyline(c, samples_v, cyclic=False) for c in curves_a]
    cb = [hmath.resample_polyline(c, samples_v, cyclic=False) for c in curves_b]
    mv = _clamp(float(merge_v), 0.10, 0.80)
    # Compute shared trunk seam by averaging inner boundary rails of A and B over [0, mv].
    inner_a = ca[-1]
    inner_b = cb[0]
    seam = [hmath.v_lerp(inner_a[i], inner_b[i], 0.5) for i in range(samples_v)]

    def _zip_set(cset, anchor_idx):
        out = [list(c) for c in cset]
        for i in range(samples_v):
            vf = i / float(samples_v - 1)
            if vf >= mv:
                continue
            w = 1.0 - _smoothstep(vf / mv)
            delta = hmath.v_scale(hmath.v_sub(seam[i], out[anchor_idx][i]), w)
            for c in out:
                c[i] = hmath.v_add(c[i], delta)
        return out

    return _zip_set(ca, -1), _zip_set(cb, 0)


# ---------------------------------------------------------------------------
# Scissors: Curve Cut & Wall Split
# ---------------------------------------------------------------------------

def cut_polyline_at_t(pts, cut_t=0.55):
    """Split a polyline cleanly at arc-length fraction ``cut_t in (0.05, 0.95)`` -> ``(upper, lower)``."""
    raw = [tuple(map(float, p)) for p in pts]
    if len(raw) < 2:
        raise ValueError('Scissors curve cut requires at least 2 points')
    ct = _clamp(float(cut_t), 0.05, 0.95)
    lens = [hmath.v_dist(raw[i], raw[i + 1]) for i in range(len(raw) - 1)]
    total = sum(lens)
    if total < 1e-7:
        raise ValueError('Cannot cut a zero-length curve')
    target = ct * total
    acc = 0.0
    for i, slen in enumerate(lens):
        if acc + slen >= target or i == len(lens) - 1:
            u = 0.0 if slen < 1e-9 else _clamp((target - acc) / slen, 0.0, 1.0)
            mid = hmath.v_lerp(raw[i], raw[i + 1], u)
            upper = raw[:i + 1] + [mid]
            lower = [mid] + raw[i + 1:]
            return upper, lower
        acc += slen
    return raw, [raw[-1], raw[-1]]


def cut_polyline_by_plane(pts, plane_origin, plane_normal):
    """Split a polyline at its first intersection with plane ``(plane_origin, plane_normal)``."""
    raw = [tuple(map(float, p)) for p in pts]
    o = tuple(map(float, plane_origin))
    n = hmath.v_norm(tuple(map(float, plane_normal)))
    if len(raw) < 2 or hmath.v_len(n) < 1e-6:
        raise ValueError('Scissors plane cut requires a valid polyline and non-zero plane normal')
    ds = [hmath.v_dot(hmath.v_sub(p, o), n) for p in raw]
    for i in range(len(raw) - 1):
        d0, d1 = ds[i], ds[i + 1]
        if (d0 <= 0.0 <= d1) or (d1 <= 0.0 <= d0):
            denom = d1 - d0
            u = 0.5 if abs(denom) < 1e-9 else _clamp(-d0 / denom, 0.0, 1.0)
            mid = hmath.v_lerp(raw[i], raw[i + 1], u)
            return raw[:i + 1] + [mid], [mid] + raw[i + 1:]
    return None, None


def split_wall_grid(grid_verts, n_u, n_v, cut_u_fracs=0.5):
    """Slice a ``(n_v, n_u)`` open hair wall lengthwise into two independent rail sets ``(left, right)``."""
    if n_u < 2 or n_v < 2 or len(grid_verts) != n_u * n_v:
        raise ValueError('Wall split requires a valid (n_v, n_u) grid')
    grid = [[tuple(map(float, grid_verts[iv * n_u + iu])) for iu in range(n_u)] for iv in range(n_v)]
    if isinstance(cut_u_fracs, (int, float)):
        fracs = [_clamp(float(cut_u_fracs), 0.08, 0.92)] * n_v
    else:
        fracs = [_clamp(float(cut_u_fracs[min(iv, len(cut_u_fracs) - 1)]), 0.08, 0.92) for iv in range(n_v)]

    left_outer, cut_seam, right_outer = [], [], []
    left_mid, right_mid = [], []
    for iv in range(n_v):
        row = grid[iv]
        f = fracs[iv]

        def _sample_u(u_val):
            pos = _clamp(u_val, 0.0, 1.0) * (n_u - 1)
            i0 = min(n_u - 2, int(math.floor(pos)))
            return hmath.v_lerp(row[i0], row[i0 + 1], pos - i0)

        left_outer.append(row[0])
        left_mid.append(_sample_u(0.5 * f))
        cut_seam.append(_sample_u(f))
        right_mid.append(_sample_u(0.5 * (f + 1.0)))
        right_outer.append(row[-1])
    return [left_outer, left_mid, cut_seam], [cut_seam, right_mid, right_outer]


# ---------------------------------------------------------------------------
# Crown Parting / Whorl, Anchor Brush, Average Curve, Optimize & Loop Guides
# ---------------------------------------------------------------------------

def generate_parting_line(head_center, head_radii, *, style='CENTER', side_offset=0.0, clearance_m=0.004, samples=10):
    """Generate a scalp-hugging crown parting curve or radial whorl spiral on the head ellipsoid."""
    hc = tuple(map(float, head_center))
    rx, ry, rz = (max(float(r), 0.02) for r in head_radii)
    n = max(4, int(samples))
    st = str(style or 'CENTER').upper()
    pts = []
    if st == 'WHORL':
        for i in range(n):
            t = i / float(n - 1)
            ang, phi = 2.0 * math.pi * 1.5 * t, 1.48 - 0.30 * t
            cp = math.cos(phi)
            pts.append((hc[0] + (rx + clearance_m) * cp * math.sin(ang),
                        hc[1] + (ry + clearance_m) * cp * math.cos(ang),
                        hc[2] + (rz + clearance_m) * math.sin(phi)))
        return pts

    x_frac = _clamp({'CENTER': 0.0, 'LEFT_SIDE': 0.34, 'RIGHT_SIDE': -0.34, 'DIAGONAL': 0.0}.get(st, 0.0)
                    + float(side_offset), -0.68, 0.68)
    for i in range(n):
        t = i / float(n - 1)
        y_frac = -0.62 + 1.24 * t
        xf = (-0.28 + 0.56 * t) if st == 'DIAGONAL' else x_frac
        z_frac = math.sqrt(max(0.08, 1.0 - min(0.92, xf * xf + y_frac * y_frac)))
        pts.append((hc[0] + (rx + clearance_m) * xf, hc[1] + (ry + clearance_m) * y_frac, hc[2] + (rz + clearance_m) * z_frac))
    return pts


def snap_curve_root_to_parting(curve_pts, parting_pts, *, blend_v=0.28, takeoff_lift=0.008, ref_center=None):
    """Attach a guide curve's root cleanly to the nearest point on a crown parting curve with outward arch."""
    pts = [tuple(map(float, p)) for p in curve_pts]
    part = [tuple(map(float, p)) for p in parting_pts]
    if len(pts) < 2 or len(part) < 2:
        return pts
    root = pts[0]
    best_pt, best_d = part[0], float('inf')
    for i in range(len(part) - 1):
        a, b = part[i], part[i + 1]
        ab = hmath.v_sub(b, a)
        d2 = hmath.v_dot(ab, ab)
        u = 0.0 if d2 < 1e-12 else _clamp(hmath.v_dot(hmath.v_sub(root, a), ab) / d2, 0.0, 1.0)
        q = hmath.v_lerp(a, b, u)
        d = hmath.v_dist(root, q)
        if d < best_d:
            best_d, best_pt = d, q

    delta = hmath.v_sub(best_pt, root)
    rc = tuple(map(float, ref_center)) if ref_center is not None else (0.0, 0.0, 0.0)
    bv = _clamp(float(blend_v), 0.05, 0.75)
    n = len(pts)
    out = []
    for i, p in enumerate(pts):
        vf = i / float(n - 1)
        if vf < bv:
            w = 1.0 - _smoothstep(vf / bv)
            q = hmath.v_add(p, hmath.v_scale(delta, w))
            # Smooth outward crown arch right after the part root
            arch_w = math.sin(math.pi * (vf / bv))
            out_dir = hmath.v_sub(q, rc)
            out_dir = hmath.v_norm(out_dir) if hmath.v_len(out_dir) > 1e-5 else (0.0, 0.0, 1.0)
            q = hmath.v_add(q, hmath.v_scale(out_dir, float(takeoff_lift) * arch_w))
            out.append(q)
        else:
            out.append(p)
    return out


def sculpt_polyline_brush(pts, center, radius, mode='SMOOTH', *, delta=(0.0, 0.0, 0.0), strength=0.5, ref_center=None):
    """Apply HairMesh Anchor Brush (MOVE, SMOOTH, INFLATE, SHRINK) with smooth cubic radial falloff."""
    src = [tuple(map(float, p)) for p in pts]
    n = len(src)
    if n < 2:
        return src
    rad = max(float(radius), 1e-4)
    st = _clamp(float(strength), 0.0, 1.0)
    c = tuple(map(float, center))
    dvec = tuple(map(float, delta))
    rc = tuple(map(float, ref_center)) if ref_center is not None else c
    md = str(mode or 'SMOOTH').upper()

    out = list(src)
    for i, p in enumerate(src):
        dist = hmath.v_dist(p, c)
        if dist >= rad:
            continue
        falloff = (1.0 - _smoothstep(dist / rad)) * st
        if falloff <= 1e-6:
            continue
        if md == 'MOVE':
            out[i] = hmath.v_add(p, hmath.v_scale(dvec, falloff))
        elif md == 'SMOOTH' and 0 < i < n - 1:
            avg = hmath.v_lerp(src[i - 1], src[i + 1], 0.5)
            out[i] = hmath.v_lerp(p, avg, falloff)
        elif md in ('INFLATE', 'SHRINK'):
            out_dir = hmath.v_sub(p, rc)
            out_dir = hmath.v_norm(out_dir) if hmath.v_len(out_dir) > 1e-5 else (0.0, -1.0, 0.0)
            sgn = 1.0 if md == 'INFLATE' else -1.0
            step = sgn * rad * 0.22 * falloff
            out[i] = hmath.v_add(p, hmath.v_scale(out_dir, step))
    return out


def average_polylines(curves, samples_v=14):
    """Build an Average Curve halfway across 2+ guide polylines (HairMesh Average Curve)."""
    if len(curves) < 2:
        raise ValueError('Average curve requires at least 2 curves')
    n = max(4, int(samples_v))
    res = [hmath.resample_polyline(c, n, cyclic=False) for c in curves]
    k = float(len(res))
    return [tuple(sum(c[i][a] for c in res) / k for a in range(3)) for i in range(n)]


def optimize_polyline_anchors(pts, tolerance=0.004):
    """Ramer-Douglas-Peucker anchor reduction preserving endpoints and silhouette fidelity."""
    raw = [tuple(map(float, p)) for p in pts]
    if len(raw) <= 2:
        return raw
    tol = max(float(tolerance), 1e-5)

    def _perp_dist(p, a, b):
        ab = hmath.v_sub(b, a)
        d2 = hmath.v_dot(ab, ab)
        if d2 < 1e-12:
            return hmath.v_dist(p, a)
        t = _clamp(hmath.v_dot(hmath.v_sub(p, a), ab) / d2, 0.0, 1.0)
        return hmath.v_dist(p, hmath.v_lerp(a, b, t))

    def _rdp(seq):
        if len(seq) <= 2:
            return seq
        a, b = seq[0], seq[-1]
        best_i, best_d = 0, -1.0
        for i in range(1, len(seq) - 1):
            d = _perp_dist(seq[i], a, b)
            if d > best_d:
                best_d, best_i = d, i
        if best_d > tol:
            left = _rdp(seq[:best_i + 1])
            right = _rdp(seq[best_i:])
            return left[:-1] + right
        return [a, b]

    return _rdp(raw)


def resample_with_loop_guides(pts, guide_zs, samples_v=14):
    """Resample a polyline so horizontal Edge-Loop Guides (``guide_zs``) land on exact V rows."""
    base = hmath.resample_polyline(pts, max(4, int(samples_v)), cyclic=False)
    if not guide_zs:
        return base
    zs = sorted((float(z) for z in guide_zs), reverse=True)
    # Snap nearest interior vertices to exact Z crossings along the polyline.
    used = {0, len(base) - 1}
    out = list(base)
    for gz in zs:
        # Find where polyline crosses gz
        cross = None
        for i in range(len(base) - 1):
            z0, z1 = base[i][2], base[i + 1][2]
            if (z0 >= gz >= z1) or (z1 >= gz >= z0):
                span = z1 - z0
                u = 0.5 if abs(span) < 1e-9 else _clamp((gz - z0) / span, 0.0, 1.0)
                cross = hmath.v_lerp(base[i], base[i + 1], u)
                break
        if cross is None:
            continue
        best_i = min((i for i in range(1, len(out) - 1) if i not in used),
                     key=lambda i: abs(out[i][2] - gz), default=None)
        if best_i is not None:
            out[best_i] = cross
            used.add(best_i)
    return out
