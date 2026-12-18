# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python calibrated faceted gemstone & boolean seat-cutter mesh builders (10 standard cuts, NO_NUMPY_OK)."""

import math

# Shared chamfer ratios across step/square cuts and matched seat cutters.
CUT_CHAMFER_RATIO = {
    "PRINCESS": 0.025,
    "BAGUETTE": 0.03,
    "EMERALD": 0.24,
    "ASSCHER": 0.30,
}

# Exact analytical max of |cos(t) * (1 - 0.36 * sin(t))| so Pear reaches exact full width +/-rx with C^1 continuity.
_PEAR_K = 0.36
_PEAR_S_OPT = (1.0 - math.sqrt(1.0 + 8.0 * _PEAR_K * _PEAR_K)) / (4.0 * _PEAR_K)
_PEAR_X_NORM = math.sqrt(max(1e-9, 1.0 - _PEAR_S_OPT * _PEAR_S_OPT)) * (1.0 - _PEAR_K * _PEAR_S_OPT)


def _contour_point(cut, theta, rx, ry):
    """Evaluate C^1-smooth 2D girdle contour (x, y) at angle ``theta`` for curved/fancy gemstone cuts."""
    c, s = math.cos(theta), math.sin(theta)
    if cut in ("ROUND_BRILLIANT", "OVAL", "CABOCHON"):
        return rx * c, ry * s
    if cut == "CUSHION":
        p = 0.62
        return rx * math.copysign(abs(c) ** p, c), ry * math.copysign(abs(s) ** p, s)
    if cut == "PEAR":
        # Smooth C^1 teardrop: rounded belly at -Y, graceful tapered point at +Y, normalized to exact +/-rx.
        x = rx * c * (1.0 - _PEAR_K * s) / _PEAR_X_NORM
        return x, ry * s
    if cut == "MARQUISE":
        # Smooth C^1 navette lens with castable slightly softened tips so facets & bezels never pinch.
        bulge = 0.14 + 0.86 * (max(0.0, 1.0 - s * s) ** 0.58)
        return rx * math.copysign(abs(c) ** 0.90, c) * bulge, ry * s
    return rx * c, ry * s


def _rect_oct_ring(hx, hy, chamf, z):
    ch = max(1e-6, min(chamf, 0.42 * min(hx, hy)))
    return [
        (hx - ch, -hy, z), (hx, -hy + ch, z),
        (hx, hy - ch, z), (hx - ch, hy, z),
        (-hx + ch, hy, z), (-hx, hy - ch, z),
        (-hx, -hy + ch, z), (-hx + ch, -hy, z),
    ]


def cut_contour_2d(cut, width_mm, length_mm, n=32):
    """Return closed 2D girdle contour [(x_mm, y_mm), ...] matching the exact cut silhouette."""
    cut_u = str(cut or "ROUND_BRILLIANT").upper()
    rx, ry = 0.5 * float(width_mm), 0.5 * float(length_mm)
    if cut_u in CUT_CHAMFER_RATIO:
        ch = CUT_CHAMFER_RATIO[cut_u] * min(rx, ry)
        return [(p[0], p[1]) for p in _rect_oct_ring(rx, ry, ch, 0.0)]
    steps = max(16, int(n))
    return [_contour_point(cut_u, 2.0 * math.pi * k / float(steps), rx, ry) for k in range(steps)]


def offset_contour_2d(pts, offset_mm):
    """Offset a closed CCW 2D contour outward by ``offset_mm`` along miter-clamped 2D curve normals."""
    n = len(pts)
    if n < 3 or abs(offset_mm) < 1e-9:
        return list(pts)
    out = []
    for i in range(n):
        p_prev = pts[(i - 1) % n]
        p_cur = pts[i]
        p_next = pts[(i + 1) % n]
        e0x, e0y = p_cur[0] - p_prev[0], p_cur[1] - p_prev[1]
        e1x, e1y = p_next[0] - p_cur[0], p_next[1] - p_cur[1]
        l0 = math.hypot(e0x, e0y) or 1.0
        l1 = math.hypot(e1x, e1y) or 1.0
        # Outward normals for CCW loop: (dy, -dx)
        n0x, n0y = e0y / l0, -e0x / l0
        n1x, n1y = e1y / l1, -e1x / l1
        nx, ny = n0x + n1x, n0y + n1y
        nl = math.hypot(nx, ny)
        if nl < 1e-6:
            nx, ny = n0x, n0y
        else:
            nx, ny = nx / nl, ny / nl
            dot = max(0.45, nx * n0x + ny * n0y)
            miter = min(1.8, 1.0 / dot)
            nx, ny = nx * miter, ny * miter
        out.append((p_cur[0] + nx * offset_mm, p_cur[1] + ny * offset_mm))
    if offset_mm < 0.0:
        # Guard against inward corner-chamfer inversion (bowties on Princess/Emerald/Baguette): fall back to fold-free radial inset.
        inverted = False
        for i in range(n):
            j = (i + 1) % n
            ox, oy = pts[j][0] - pts[i][0], pts[j][1] - pts[i][1]
            nx_e, ny_e = out[j][0] - out[i][0], out[j][1] - out[i][1]
            if ox * nx_e + oy * ny_e <= 1e-4 * (ox * ox + oy * oy):
                inverted = True
                break
        if inverted:
            cx = sum(p[0] for p in pts) / float(n)
            cy = sum(p[1] for p in pts) / float(n)
            min_r = max(0.5, min(math.hypot(p[0] - cx, p[1] - cy) for p in pts))
            scale = max(0.25, 1.0 + offset_mm / min_r)
            return [(cx + (p[0] - cx) * scale, cy + (p[1] - cy) * scale) for p in pts]
    return out


def cut_prong_anchors(cut, width_mm, length_mm, prong_count=4):
    """Return cut-aware prong anchor points [(x_mm, y_mm, is_v_tip), ...] matching goldsmithing standards."""
    cut_u = str(cut or "ROUND_BRILLIANT").upper()
    rx, ry = 0.5 * float(width_mm), 0.5 * float(length_mm)
    n_pr = max(3, min(12, int(prong_count)))
    if cut_u in CUT_CHAMFER_RATIO:
        # Step & Princess cuts anchor prongs onto the 4 corner chamfers (+ mid-sides for 6/8 prongs).
        ch = CUT_CHAMFER_RATIO[cut_u] * min(rx, ry) * 0.5
        corners = [
            (rx - ch, ry - ch, False), (-rx + ch, ry - ch, False),
            (-rx + ch, -ry + ch, False), (rx - ch, -ry + ch, False),
        ]
        if n_pr == 4:
            return corners
        if n_pr == 6:
            return corners + [(rx, 0.0, False), (-rx, 0.0, False)]
        if n_pr == 8:
            return corners + [(rx, 0.0, False), (-rx, 0.0, False), (0.0, ry, False), (0.0, -ry, False)]
    if cut_u == "PEAR":
        # Protective V-tip prong at +Y point + symmetric belly prongs.
        anchors = [(0.0, ry, True)]
        rem = n_pr - 1
        for k in range(rem):
            ang = math.pi * 0.5 + 2.0 * math.pi * (k + 1) / float(n_pr)
            px, py = _contour_point(cut_u, ang, rx, ry)
            anchors.append((px, py, False))
        return anchors
    if cut_u == "MARQUISE":
        # Protective V-tip prongs at both +Y and -Y tips + side prongs.
        anchors = [(0.0, ry, True), (0.0, -ry, True)]
        rem = max(2, n_pr - 2)
        side_pairs = rem // 2
        for k in range(side_pairs):
            ang = -0.35 * math.pi + 0.70 * math.pi * ((k + 0.5) / float(side_pairs))
            px, py = _contour_point(cut_u, ang, rx, ry)
            anchors.append((px, py, False))
            anchors.append((-px, py, False))
        return anchors[:n_pr]
    # Round / Oval / Cushion / Cabochon: even angular spacing offset 45 deg for classic 4-prong basket.
    phase = math.pi * 0.25 if n_pr == 4 else 0.0
    return [(*_contour_point(cut_u, phase + 2.0 * math.pi * k / float(n_pr), rx, ry), False) for k in range(n_pr)]


def _build_brilliant_mesh(cut, width_mm, length_mm, depth_mm, unit_scale_m=0.001):
    """Build exact coplanar 57-facet Tolkowsky Round Brilliant (73 faces) or Oval/Cushion/Pear/Marquise brilliant."""
    sc = float(unit_scale_m)
    rx = 0.5 * float(width_mm) * sc
    ry = 0.5 * float(length_mm) * sc
    d = float(depth_mm) * sc

    r_table = 0.57
    r_star = 0.78
    r_pav = 0.24
    # Ideal 34.5 deg crown angle for 57% table (~14.8% of diameter), bounded safely by depth.
    ideal_crown_h = 0.5 * (1.0 - r_table) * math.tan(math.radians(34.5)) * (float(width_mm) * sc)
    crown_h = min(0.28 * d, max(0.18 * d, ideal_crown_h))
    girdle_h = max(0.018 * d, 0.024 * d / 0.615)
    pav_h = d - crown_h - girdle_h

    z_table = crown_h + 0.5 * girdle_h
    # Exact plane coplanarity for all 8 kite bezel quads and 8 pavilion main quads (0.00 deg quad twist!).
    c225 = math.cos(math.pi / 8.0)
    star_frac = (1.0 - r_star * c225) / (1.0 - r_table)
    z_star = 0.5 * girdle_h + crown_h * star_frac
    z_gtop = 0.5 * girdle_h
    z_gbot = -0.5 * girdle_h
    z_pav = -0.5 * girdle_h - pav_h * (1.0 - r_pav * c225)
    z_culet = -0.5 * girdle_h - pav_h

    verts = []
    idx_table = len(verts)
    for k in range(8):
        verts.append((*_contour_point(cut, 2.0 * math.pi * k / 8.0, rx * r_table, ry * r_table), z_table))

    idx_star = len(verts)
    for k in range(8):
        verts.append((*_contour_point(cut, 2.0 * math.pi * (k + 0.5) / 8.0, rx * r_star, ry * r_star), z_star))

    idx_gtop = len(verts)
    for k in range(16):
        verts.append((*_contour_point(cut, 2.0 * math.pi * k / 16.0, rx, ry), z_gtop))

    idx_gbot = len(verts)
    for k in range(16):
        verts.append((*_contour_point(cut, 2.0 * math.pi * k / 16.0, rx, ry), z_gbot))

    idx_pav = len(verts)
    for k in range(8):
        verts.append((*_contour_point(cut, 2.0 * math.pi * (k + 0.5) / 8.0, rx * r_pav, ry * r_pav), z_pav))

    idx_culet = len(verts)
    verts.append((0.0, 0.0, z_culet))

    faces_73 = [[idx_table + k for k in range(8)]]
    for k in range(8):
        nk = (k + 1) % 8
        t0, t1 = idx_table + k, idx_table + nk
        s0, s_prev = idx_star + k, idx_star + (k - 1) % 8
        g_even = idx_gtop + 2 * k
        g_odd = idx_gtop + 2 * k + 1
        g_prev_odd = idx_gtop + (2 * k - 1) % 16
        faces_73.append([t0, s0, t1])                      # 8 star triangles
        faces_73.append([t0, s_prev, g_even, s0])          # 8 coplanar kite quads
        faces_73.append([s0, g_even, g_odd])               # 8 upper girdle right
        faces_73.append([s_prev, g_prev_odd, g_even])      # 8 upper girdle left
    for k in range(16):
        nk = (k + 1) % 16
        faces_73.append([idx_gtop + k, idx_gbot + k, idx_gbot + nk, idx_gtop + nk])
    for k in range(8):
        p0, p_prev = idx_pav + k, idx_pav + (k - 1) % 8
        gb_even = idx_gbot + 2 * k
        gb_odd = idx_gbot + 2 * k + 1
        gb_prev_odd = idx_gbot + (2 * k - 1) % 16
        faces_73.append([gb_even, p0, gb_odd])             # 8 lower girdle right
        faces_73.append([gb_prev_odd, p_prev, gb_even])    # 8 lower girdle left
        faces_73.append([gb_even, p_prev, idx_culet, p0])  # 8 coplanar pavilion mains
    return verts, faces_73


def _build_princess_mesh(width_mm, length_mm, depth_mm, unit_scale_m=0.001):
    """Build true square modified-brilliant Princess cut (90 deg corners, star/kite crown & chevron pavilion)."""
    sc = float(unit_scale_m)
    hx, hy, d = 0.5 * float(width_mm) * sc, 0.5 * float(length_mm) * sc, float(depth_mm) * sc
    crown_h, girdle_h = 0.14 * d / 0.72, 0.03 * d / 0.72
    pav_h = d - crown_h - girdle_h
    zt = crown_h + 0.5 * girdle_h
    zs = 0.55 * crown_h + 0.5 * girdle_h
    zgt, zgb = 0.5 * girdle_h, -0.5 * girdle_h
    zp1 = -0.5 * girdle_h - 0.42 * pav_h
    zp2 = -0.5 * girdle_h - 0.76 * pav_h
    zc = -0.5 * girdle_h - pav_h

    def _sq8(sx, sy, z):
        # 8-vertex square perimeter (4 corners + 4 mid-sides alternating CCW starting at +X,+Y corner).
        return [
            (hx * sx, hy * sy, z), (0.0, hy * sy, z),
            (-hx * sx, hy * sy, z), (-hx * sx, 0.0, z),
            (-hx * sx, -hy * sy, z), (0.0, -hy * sy, z),
            (hx * sx, -hy * sy, z), (hx * sx, 0.0, z),
        ]

    verts = []
    # Table: 4 rotated/diamond corners at mid-sides + 4 corners = octagonal brilliant table inside square.
    r_tbl = list(range(len(verts), len(verts) + 8))
    verts.extend(_sq8(0.66, 0.66, zt))
    r_mid = list(range(len(verts), len(verts) + 8))
    verts.extend([
        (hx * 0.85, hy * 0.85, zs), (0.0, hy * 0.80, zs),
        (-hx * 0.85, hy * 0.85, zs), (-hx * 0.80, 0.0, zs),
        (-hx * 0.85, -hy * 0.85, zs), (0.0, -hy * 0.80, zs),
        (hx * 0.85, -hy * 0.85, zs), (hx * 0.80, 0.0, zs),
    ])
    r_gt = list(range(len(verts), len(verts) + 8))
    verts.extend(_sq8(1.00, 1.00, zgt))
    r_gb = list(range(len(verts), len(verts) + 8))
    verts.extend(_sq8(1.00, 1.00, zgb))
    # Chevron pavilion rings (mid-sides pull inward slightly faster than diagonals for true X-chevron facets).
    r_p1 = list(range(len(verts), len(verts) + 8))
    verts.extend([
        (hx * 0.62, hy * 0.62, zp1), (0.0, hy * 0.50, zp1),
        (-hx * 0.62, hy * 0.62, zp1), (-hx * 0.50, 0.0, zp1),
        (-hx * 0.62, -hy * 0.62, zp1), (0.0, -hy * 0.50, zp1),
        (hx * 0.62, -hy * 0.62, zp1), (hx * 0.50, 0.0, zp1),
    ])
    r_p2 = list(range(len(verts), len(verts) + 8))
    verts.extend([
        (hx * 0.28, hy * 0.28, zp2), (0.0, hy * 0.20, zp2),
        (-hx * 0.28, hy * 0.28, zp2), (-hx * 0.20, 0.0, zp2),
        (-hx * 0.28, -hy * 0.28, zp2), (0.0, -hy * 0.20, zp2),
        (hx * 0.28, -hy * 0.28, zp2), (hx * 0.20, 0.0, zp2),
    ])
    c_idx = len(verts)
    verts.append((0.0, 0.0, zc))

    faces = [r_tbl]
    for r0, r1 in ((r_tbl, r_mid), (r_mid, r_gt), (r_gt, r_gb), (r_gb, r_p1), (r_p1, r_p2)):
        for k in range(8):
            nk = (k + 1) % 8
            faces.append([r0[k], r1[k], r1[nk], r0[nk]])
    for k in range(8):
        nk = (k + 1) % 8
        faces.append([r_p2[k], c_idx, r_p2[nk]])
    return verts, faces


def _build_step_cut_mesh(cut, width_mm, length_mm, depth_mm, unit_scale_m=0.001):
    """Build Emerald, Asscher, or Baguette watertight faceted mesh with keel-line termination when elongated."""
    sc = float(unit_scale_m)
    hx, hy, d = 0.5 * float(width_mm) * sc, 0.5 * float(length_mm) * sc, float(depth_mm) * sc
    crown_h, girdle_h = 0.24 * d, 0.04 * d
    pav_h = d - crown_h - girdle_h
    chamf = CUT_CHAMFER_RATIO[cut] * min(hx, hy)

    if cut == "BAGUETTE":
        tiers = [
            (0.64, 0.72, crown_h + 0.5 * girdle_h),
            (0.84, 0.88, 0.5 * crown_h + 0.5 * girdle_h),
            (1.00, 1.00, 0.5 * girdle_h),
            (1.00, 1.00, -0.5 * girdle_h),
            (0.64, 0.74, -0.5 * girdle_h - 0.52 * pav_h),
            (0.18, 0.42, -0.5 * girdle_h - 0.88 * pav_h),
        ]
    else:
        tiers = [
            (0.62, 0.66, crown_h + 0.5 * girdle_h),
            (0.76, 0.79, 0.65 * crown_h + 0.5 * girdle_h),
            (0.90, 0.91, 0.30 * crown_h + 0.5 * girdle_h),
            (1.00, 1.00, 0.5 * girdle_h),
            (1.00, 1.00, -0.5 * girdle_h),
            (0.80, 0.82, -0.5 * girdle_h - 0.32 * pav_h),
            (0.54, 0.60, -0.5 * girdle_h - 0.65 * pav_h),
            (0.22, 0.38, -0.5 * girdle_h - 0.90 * pav_h),
        ]

    verts, rings = [], []
    for sx, sy, z in tiers:
        base = len(verts)
        verts.extend(_rect_oct_ring(hx * sx, hy * sy, chamf * min(sx, sy), z))
        rings.append(list(range(base, base + 8)))

    faces = [list(rings[0])]
    for r0, r1 in zip(rings, rings[1:]):
        for k in range(8):
            nk = (k + 1) % 8
            faces.append([r0[k], r1[k], r1[nk], r0[nk]])

    last = rings[-1]
    z_culet = -0.5 * girdle_h - pav_h
    keel_y = (hy - hx) * 0.75
    if keel_y > 0.08 * hx:
        # Linear keel ridge along Y for elongated Emerald / Baguette cuts (0=SE,1=ES,2=EN,3=NE,4=NW,5=WN,6=WS,7=SW).
        k_neg = len(verts)
        verts.append((0.0, -keel_y, z_culet))
        k_pos = len(verts)
        verts.append((0.0, keel_y, z_culet))
        faces.extend([
            [last[0], k_neg, last[7]],
            [last[0], last[1], k_neg],
            [last[1], last[2], k_pos, k_neg],
            [last[2], last[3], k_pos],
            [last[3], last[4], k_pos],
            [last[4], last[5], k_pos],
            [last[5], last[6], k_neg, k_pos],
            [last[6], last[7], k_neg],
        ])
    else:
        culet_idx = len(verts)
        verts.append((0.0, 0.0, z_culet))
        for k in range(8):
            nk = (k + 1) % 8
            faces.append([last[k], culet_idx, last[nk]])
    return verts, faces


def _build_cabochon_mesh(width_mm, length_mm, depth_mm, segs=32, rings_n=10, unit_scale_m=0.001):
    """Build smooth domed Cabochon gemstone with flat base at z=0 and slight girdle."""
    sc = float(unit_scale_m)
    rx, ry, d = 0.5 * float(width_mm) * sc, 0.5 * float(length_mm) * sc, float(depth_mm) * sc
    girdle_h = 0.08 * d
    dome_h = d - girdle_h

    verts = [(0.0, 0.0, d)]
    ring_ids = []
    for ir in range(1, rings_n + 1):
        phi = (0.5 * math.pi) * (ir / float(rings_n))
        rad_s = math.sin(phi)
        z = girdle_h + dome_h * math.cos(phi)
        base = len(verts)
        for k in range(segs):
            th = 2.0 * math.pi * k / float(segs)
            verts.append((rx * rad_s * math.cos(th), ry * rad_s * math.sin(th), z))
        ring_ids.append(list(range(base, base + segs)))

    base_b = len(verts)
    for k in range(segs):
        th = 2.0 * math.pi * k / float(segs)
        verts.append((rx * 0.96 * math.cos(th), ry * 0.96 * math.sin(th), 0.0))
    ring_ids.append(list(range(base_b, base_b + segs)))
    bot_ctr = len(verts)
    verts.append((0.0, 0.0, 0.0))

    faces = []
    r_top = ring_ids[0]
    for k in range(segs):
        nk = (k + 1) % segs
        faces.append([0, r_top[k], r_top[nk]])
    for r0, r1 in zip(ring_ids, ring_ids[1:]):
        for k in range(segs):
            nk = (k + 1) % segs
            faces.append([r0[k], r1[k], r1[nk], r0[nk]])
    r_bot = ring_ids[-1]
    for k in range(segs):
        nk = (k + 1) % segs
        faces.append([r_bot[k], bot_ctr, r_bot[nk]])
    return verts, faces


def build_gem_geometry(cut, width_mm, length_mm, depth_mm, unit_scale_m=0.001):
    """Build calibrated watertight gemstone mesh ``(verts, faces)`` (faceted girdle at z=0, cabochon base at z=0)."""
    cut_u = str(cut or "ROUND_BRILLIANT").upper()
    if cut_u == "CABOCHON":
        return _build_cabochon_mesh(width_mm, length_mm, depth_mm, unit_scale_m=unit_scale_m)
    if cut_u == "PRINCESS":
        return _build_princess_mesh(width_mm, length_mm, depth_mm, unit_scale_m=unit_scale_m)
    if cut_u in ("EMERALD", "ASSCHER", "BAGUETTE"):
        return _build_step_cut_mesh(cut_u, width_mm, length_mm, depth_mm, unit_scale_m=unit_scale_m)
    return _build_brilliant_mesh(cut_u, width_mm, length_mm, depth_mm, unit_scale_m=unit_scale_m)


def build_gem_seat_cutter(
    cut,
    width_mm,
    length_mm,
    depth_mm,
    clearance_mm=0.05,
    light_hole_ratio=0.55,
    top_extend_mm=None,
    bottom_extend_mm=None,
    unit_scale_m=0.001,
):
    """Build watertight boolean seat cutter with proportional girdle bearing ledge, pavilion taper & azuring bore."""
    sc = float(unit_scale_m)
    cut_u = str(cut or "ROUND_BRILLIANT").upper()
    rx = (0.5 * float(width_mm) + float(clearance_mm)) * sc
    ry = (0.5 * float(length_mm) + float(clearance_mm)) * sc
    d = float(depth_mm) * sc
    lr = max(0.25, min(0.88, float(light_hole_ratio)))

    # Scale vertical clearances proportionally to gem depth so 1.2 mm melee cutters don't punch through shanks.
    t_ext = (float(top_extend_mm) * sc) if top_extend_mm is not None else max(0.25 * d, 0.25 * sc)
    b_ext = (float(bottom_extend_mm) * sc) if bottom_extend_mm is not None else max(0.32 * d, 0.30 * sc)

    if cut_u in CUT_CHAMFER_RATIO:
        chamf = CUT_CHAMFER_RATIO[cut_u] * min(rx, ry)
        def _ring(sx, sy, z):
            return _rect_oct_ring(rx * sx, ry * sy, chamf * min(sx, sy), z)
        n = 8
    else:
        n = 24
        def _ring(sx, sy, z):
            return [(*_contour_point(cut_u, 2.0 * math.pi * k / float(n), rx * sx, ry * sy), z) for k in range(n)]

    if cut_u == "CABOCHON":
        # Flat-base cabochon seat: open top shaft down to z=0 flat bearing shelf, then azuring under-hole.
        tier_specs = [
            (1.02, 1.02, d + t_ext),
            (1.00, 1.00, 0.02 * d),
            (1.00, 1.00, -0.02 * d),
            (lr, lr, -0.04 * d),
            (lr, lr, -b_ext),
        ]
    else:
        # Faceted seat: top clearance -> girdle wall -> explicit horizontal bearing ledge -> 41 deg pavilion -> azuring bore.
        g_half = max(0.015 * d, 0.02 * sc)
        tier_specs = [
            (1.02, 1.02, 0.35 * d + t_ext),
            (1.00, 1.00, g_half),
            (1.00, 1.00, -g_half),
            (0.88, 0.88, -g_half - 0.03 * d),
            (lr, lr, -0.76 * d),
            (lr, lr, -d - b_ext),
        ]

    verts, rings = [], []
    for sx, sy, z in tier_specs:
        b = len(verts)
        verts.extend(_ring(sx, sy, z))
        rings.append(list(range(b, b + n)))

    faces = [list(rings[0])]
    for r0, r1 in zip(rings, rings[1:]):
        for k in range(n):
            nk = (k + 1) % n
            faces.append([r0[k], r1[k], r1[nk], r0[nk]])
    faces.append(list(reversed(rings[-1])))
    return verts, faces
