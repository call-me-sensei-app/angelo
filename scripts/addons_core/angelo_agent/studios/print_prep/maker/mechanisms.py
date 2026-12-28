# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy engineering-checked Snap-Fit Clips, Living Hinges, and Parametric Gridfinity Bins/Baseplates (zero bpy)."""

from __future__ import annotations

import math

MATERIAL_MAX_STRAIN = {
    "PLA": 0.020,
    "PETG": 0.040,
    "ABS": 0.035,
    "ASA": 0.035,
    "NYLON": 0.060,
    "PP": 0.080,
    "TPU": 0.150,
}

# Exact Zack Freedman Gridfinity standard (mm)
GRIDFINITY_PITCH_MM = 42.0
GRIDFINITY_CLEARANCE_MM = 0.5
GRIDFINITY_UNIT_H_MM = 7.0


def evaluate_snap_fit_strain(thickness_mm, deflection_mm, length_mm, material="PETG"):
    """Cantilever snap-fit maximum bending strain: ``epsilon = 3 * t * y / (2 * L^2)``."""
    t = max(0.2, float(thickness_mm))
    y = max(0.1, float(deflection_mm))
    L = max(1.0, float(length_mm))
    mat = str(material or "PETG").upper()
    allow = float(MATERIAL_MAX_STRAIN.get(mat, 0.035))
    strain = (3.0 * t * y) / (2.0 * L * L)
    sf = allow / max(1e-6, strain)
    warnings = []
    if strain > allow:
        warnings.append({
            "code": "SNAP_FIT_STRAIN_EXCEEDED",
            "hint": f"Strain {strain:.4f} exceeds {mat} limit {allow:.4f}; lengthen beam or reduce thickness/deflection.",
        })
    return {
        "material": mat,
        "strain": round(strain, 5),
        "allowable_strain": allow,
        "safety_factor": round(sf, 3),
        "safe": strain <= allow,
        "warnings": warnings,
    }


def evaluate_living_hinge_strain(thickness_mm, bend_radius_mm, material="PP"):
    """Living hinge maximum outer-fiber strain: ``epsilon = t / (2 * R)``."""
    t = max(0.2, float(thickness_mm))
    R = max(0.3, float(bend_radius_mm))
    mat = str(material or "PP").upper()
    allow = float(MATERIAL_MAX_STRAIN.get(mat, 0.04))
    strain = t / (2.0 * R)
    sf = allow / max(1e-6, strain)
    warnings = []
    if strain > allow:
        warnings.append({
            "code": "LIVING_HINGE_STRAIN_EXCEEDED",
            "hint": f"Bending strain {strain:.4f} exceeds {mat} limit {allow:.4f}; reduce hinge thickness or increase bend radius (PP/Nylon/PETG recommended).",
        })
    return {
        "material": mat,
        "strain": round(strain, 5),
        "allowable_strain": allow,
        "safety_factor": round(sf, 3),
        "safe": strain <= allow,
        "warnings": warnings,
    }


def _extrude_2d_polygon_y(poly_xz_mm, width_mm, mm_to_bu=1e-3):
    """Extrude a closed CCW 2D polygon in XZ along Y in ``[-width/2, +width/2]`` with outward normals."""
    n = len(poly_xz_mm)
    hy = 0.5 * float(width_mm)
    s = float(mm_to_bu)
    verts = []
    for x, z in poly_xz_mm:
        verts.append([round(x * s, 7), round(-hy * s, 7), round(z * s, 7)])
    for x, z in poly_xz_mm:
        verts.append([round(x * s, 7), round(hy * s, 7), round(z * s, 7)])
    faces = []
    for i in range(n):
        j = (i + 1) % n
        faces.append((i, n + i, n + j, j))
    # Front (-Y) and Back (+Y) caps (CCW in XZ -> normal points -Y)
    faces.append(tuple(range(n)))
    faces.append(tuple(range(2 * n - 1, n - 1, -1)))
    return verts, faces


def build_cantilever_snap_fit_mesh_data(
    length_mm=18.0,
    width_mm=6.0,
    thickness_mm=1.8,
    deflection_mm=1.5,
    material="PETG",
    *,
    mm_to_bu=1e-3,
):
    """Build watertight cantilever snap-fit clip using free beam length for bending strain & non-intersecting barb."""
    L = max(5.0, float(length_mm))
    W = max(2.0, float(width_mm))
    t = max(0.6, float(thickness_mm))
    y = max(0.4, float(deflection_mm))
    t_tip = max(0.5 * t, 0.5)
    base_h = min(max(2.0, 2.0 * t), 0.4 * L)
    L_free = max(1.0, L - base_h)
    check = evaluate_snap_fit_strain(t, y, L_free, material=material)

    # Guarantee strictly monotonic Z coordinates so short beams with large deflection never self-intersect
    barb_span = min(2.0 * y, 0.55 * L_free)
    z_barb_bot = max(base_h + 0.25 * L_free, L - barb_span)
    rem = max(0.3, L - z_barb_bot)
    z_barb_mid = z_barb_bot + 0.25 * rem
    z_barb_top = z_barb_bot + 0.55 * rem

    poly = [
        (0.0, 0.0),
        (t * 2.2, 0.0),
        (t * 2.2, base_h),
        (t, base_h),
        (t_tip, z_barb_bot),
        (t_tip + y, z_barb_mid),  # retention barb undercut
        (t_tip + y, z_barb_top),  # barb crest
        (t_tip, L),               # lead-in ramp tip
        (0.0, L),
    ]
    verts, faces = _extrude_2d_polygon_y(poly, W, mm_to_bu=mm_to_bu)
    return verts, faces, {
        "length_mm": L,
        "free_beam_length_mm": round(L_free, 3),
        "width_mm": W,
        "thickness_mm": t,
        "deflection_mm": y,
        **check,
    }


def build_living_hinge_mesh_data(
    width_mm=24.0,
    leaf_len_mm=15.0,
    leaf_thick_mm=2.4,
    hinge_len_mm=6.0,
    hinge_thick_mm=0.5,
    material="PP",
    *,
    mm_to_bu=1e-3,
):
    """Build watertight thin-web living hinge connecting two rigid leaves + bending strain check."""
    W = max(4.0, float(width_mm))
    LL = max(4.0, float(leaf_len_mm))
    LT = max(1.0, float(leaf_thick_mm))
    HL = max(2.0, float(hinge_len_mm))
    HT = max(0.25, min(LT * 0.5, float(hinge_thick_mm)))
    bend_r = max(0.5, HL / math.pi)
    check = evaluate_living_hinge_strain(HT, bend_r, material=material)
    h0 = 0.5 * HL
    poly = [
        (-LL - h0, 0.0),
        (LL + h0, 0.0),
        (LL + h0, LT),
        (h0 + 0.6, LT),
        (h0, HT),
        (-h0, HT),
        (-h0 - 0.6, LT),
        (-LL - h0, LT),
    ]
    verts, faces = _extrude_2d_polygon_y(poly, W, mm_to_bu=mm_to_bu)
    return verts, faces, {
        "width_mm": W,
        "leaf_len_mm": LL,
        "leaf_thick_mm": LT,
        "hinge_len_mm": HL,
        "hinge_thick_mm": HT,
        "bend_radius_mm": round(bend_r, 3),
        **check,
    }


class _WeldedMeshBuilder:
    """Manifold-safe vertex deduplicating builder in mm, emitting scaled Blender-unit coordinates."""

    def __init__(self, mm_to_bu=1e-3):
        self._s = float(mm_to_bu)
        self._vmap = {}
        self.verts = []
        self.faces = []

    def v(self, x_mm, y_mm, z_mm):
        key = (round(float(x_mm), 4), round(float(y_mm), 4), round(float(z_mm), 4))
        idx = self._vmap.get(key)
        if idx is None:
            idx = len(self.verts)
            self._vmap[key] = idx
            self.verts.append([round(key[0] * self._s, 7), round(key[1] * self._s, 7), round(key[2] * self._s, 7)])
        return idx

    def face(self, *idxs):
        # Drop degenerate duplicate-vertex faces cleanly
        cleaned = []
        for idx in idxs:
            if not cleaned or cleaned[-1] != idx:
                cleaned.append(idx)
        if len(cleaned) >= 2 and cleaned[0] == cleaned[-1]:
            cleaned.pop()
        if len(cleaned) >= 3 and len(set(cleaned)) == len(cleaned):
            self.faces.append(tuple(cleaned))


def _rounded_rect_16_xy(cx, cy, hx, hy, radius):
    """Return 16-vertex CCW rounded rectangle loop (4 vertices per side: 45-deg corner bevel + side midpoints)."""
    r = max(0.0, min(float(radius), hx - 0.05, hy - 0.05))
    c45 = r * (1.0 - math.sqrt(0.5))
    return [
        (cx - hx + c45, cy - hy + c45),  # 0: SW 225
        (cx - hx + r, cy - hy),          # 1: SW 270
        (cx, cy - hy),                   # 2: S mid
        (cx + hx - r, cy - hy),          # 3: SE 270
        (cx + hx - c45, cy - hy + c45),  # 4: SE 315
        (cx + hx, cy - hy + r),          # 5: SE 0
        (cx + hx, cy),                   # 6: E mid
        (cx + hx, cy + hy - r),          # 7: NE 0
        (cx + hx - c45, cy + hy - c45),  # 8: NE 45
        (cx + hx - r, cy + hy),          # 9: NE 90
        (cx, cy + hy),                   # 10: N mid
        (cx - hx + r, cy + hy),          # 11: NW 90
        (cx - hx + c45, cy + hy - c45),  # 12: NW 135
        (cx - hx, cy + hy - r),          # 13: NW 180
        (cx - hx, cy),                   # 14: W mid
        (cx - hx, cy - hy + r),          # 15: SW 180
    ]


def _grid_cell_outer_16_xy(xL, xR, yB, yT, d, r_ext, is_w, is_e, is_s, is_n):
    """Return 16-vertex CCW cell boundary matching adjacent cells bit-for-bit, rounding only true exterior corners."""
    c45 = r_ext * (1.0 - math.sqrt(0.5))
    xm, ym = 0.5 * (xL + xR), 0.5 * (yB + yT)
    sw = (xL + c45, yB + c45) if (is_w and is_s) else (xL, yB)
    se = (xR - c45, yB + c45) if (is_e and is_s) else (xR, yB)
    ne = (xR - c45, yT - c45) if (is_e and is_n) else (xR, yT)
    nw = (xL + c45, yT - c45) if (is_w and is_n) else (xL, yT)
    return [
        sw,                 # 0
        (xL + d, yB),       # 1
        (xm, yB),           # 2
        (xR - d, yB),       # 3
        se,                 # 4
        (xR, yB + d),       # 5
        (xR, ym),           # 6
        (xR, yT - d),       # 7
        ne,                 # 8
        (xR - d, yT),       # 9
        (xm, yT),           # 10
        (xL + d, yT),       # 11
        nw,                 # 12
        (xL, yT - d),       # 13
        (xL, ym),           # 14
        (xL, yB + d),       # 15
    ]


def _bridge_outer_to_hole(mb, outer_pts_xy, hole_pts_xy, z_mm, *, face_up=False):
    """Triangulate planar annulus between CCW ``outer_pts_xy`` and CCW circular ``hole_pts_xy`` at ``z_mm``."""
    # Center of hole
    mx = sum(p[0] for p in hole_pts_xy) / len(hole_pts_xy)
    my = sum(p[1] for p in hole_pts_xy) / len(hole_pts_xy)

    def _ang(pt):
        return math.atan2(pt[1] - my, pt[0] - mx)

    o_idx = [mb.v(x, y, z_mm) for x, y in outer_pts_xy]
    h_idx = [mb.v(x, y, z_mm) for x, y in hole_pts_xy]
    o_ang = [_ang(p) for p in outer_pts_xy]
    h_ang = [_ang(p) for p in hole_pts_xy]

    # Rotate hole loop so h_ang[0] starts immediately nearest to o_ang[0]
    a0 = o_ang[0]
    best_j = min(range(len(h_ang)), key=lambda j: abs(((h_ang[j] - a0 + math.pi) % (2.0 * math.pi)) - math.pi))
    h_idx = h_idx[best_j:] + h_idx[:best_j]
    h_ang = h_ang[best_j:] + h_ang[:best_j]

    # Unwrap monotonically increasing angles starting from o_ang[0]
    def _unwrap(angles, base):
        out = []
        prev = base
        for k, a in enumerate(angles):
            val = a
            if k == 0:
                while val < prev - math.pi:
                    val += 2.0 * math.pi
                while val > prev + math.pi:
                    val -= 2.0 * math.pi
            else:
                while val < prev - 1e-6:
                    val += 2.0 * math.pi
            out.append(val)
            prev = val
        return out

    o_u = _unwrap(o_ang, a0)
    h_u = _unwrap(h_ang, a0)
    no, nh = len(o_idx), len(h_idx)

    # Walk both loops simultaneously in strictly monotonic angular order (producing exactly no + nh triangles)
    io, ih = 0, 0
    while io < no or ih < nh:
        o_cur, o_nxt = o_idx[io % no], o_idx[(io + 1) % no]
        h_cur, h_nxt = h_idx[ih % nh], h_idx[(ih + 1) % nh]
        if io < no and ih < nh:
            o_next_ang = o_u[io + 1] if (io + 1) < no else (o_u[0] + 2.0 * math.pi)
            h_next_ang = h_u[ih + 1] if (ih + 1) < nh else (h_u[0] + 2.0 * math.pi)
            adv_o = o_next_ang <= h_next_ang
        else:
            adv_o = io < no
        if adv_o:
            if face_up:
                mb.face(o_cur, o_nxt, h_cur)
            else:
                mb.face(o_cur, h_cur, o_nxt)
            io += 1
        else:
            if face_up:
                mb.face(h_cur, o_cur, h_nxt)
            else:
                mb.face(h_cur, h_nxt, o_cur)
            ih += 1


def _quadrant_outer_6_xy(ring16, cx, cy, qx, qy):
    """Extract CCW 6-vertex quadrant boundary from a 16-vertex rounded-rect ring centered at (cx, cy)."""
    # ring16 indices: 0=SW225, 1=SW270, 2=Smid, 3=SE270, 4=SE315, 5=SE0, 6=Emid, 7=NE0, 8=NE45, 9=NE90, 10=Nmid, 11=NW90, 12=NW135, 13=NW180, 14=Wmid, 15=SW180
    if qx < 0 and qy < 0:    # SW
        return [(cx, cy), ring16[14], ring16[15], ring16[0], ring16[1], ring16[2]]
    if qx > 0 and qy < 0:    # SE
        return [(cx, cy), ring16[2], ring16[3], ring16[4], ring16[5], ring16[6]]
    if qx > 0 and qy > 0:    # NE
        return [(cx, cy), ring16[6], ring16[7], ring16[8], ring16[9], ring16[10]]
    return [(cx, cy), ring16[10], ring16[11], ring16[12], ring16[13], ring16[14]]  # NW


def _circle_xy(mx, my, rad, n_segs=8):
    return [(mx + rad * math.cos(2.0 * math.pi * k / n_segs), my + rad * math.sin(2.0 * math.pi * k / n_segs)) for k in range(n_segs)]


def _perimeter_loop_xy(nx, ny, bx, by, inset, radius):
    """Build outer/inner perimeter loop of ``8*(nx + ny)`` vertices aligned 1-to-1 with the ``nx x ny`` cell grid!"""
    hx_tot, hy_tot = 0.5 * bx, 0.5 * by
    hx = max(1.0, hx_tot - inset)
    hy = max(1.0, hy_tot - inset)
    r = max(0.0, min(float(radius), hx - 0.1, hy - 0.1))
    # Map normalized grid parameter along each side cleanly from outer extent to inset extent
    scale_x = hx / max(1e-6, hx_tot)
    scale_y = hy / max(1e-6, hy_tot)
    c45 = r * (1.0 - math.sqrt(0.5))
    d_base = 3.75  # Matches _grid_cell_outer_16_xy cell-corner offset

    # Build exact 4-segment-per-cell sequence matching the exterior edges of the cell grid
    xs_cells = [(-hx_tot + cx * (bx / nx), -hx_tot + (cx + 1) * (bx / nx)) for cx in range(nx)]
    ys_cells = [(-hy_tot + cy * (by / ny), -hy_tot + (cy + 1) * (by / ny)) for cy in range(ny)]

    pts = []
    # South side (left -> right across cx=0..nx-1)
    for cx, (xL, xR) in enumerate(xs_cells):
        xm = 0.5 * (xL + xR)
        p0 = (-hx + c45, -hy + c45) if cx == 0 else (xL * scale_x, -hy)
        p1 = (-hx + r, -hy) if cx == 0 else ((xL + d_base) * scale_x, -hy)
        p2 = (xm * scale_x, -hy)
        p3 = (hx - r, -hy) if cx == nx - 1 else ((xR - d_base) * scale_x, -hy)
        pts.extend([p0, p1, p2, p3])
    # East side (bottom -> top across cy=0..ny-1)
    for cy, (yB, yT) in enumerate(ys_cells):
        ym = 0.5 * (yB + yT)
        p0 = (hx - c45, -hy + c45) if cy == 0 else (hx, yB * scale_y)
        p1 = (hx, -hy + r) if cy == 0 else (hx, (yB + d_base) * scale_y)
        p2 = (hx, ym * scale_y)
        p3 = (hx, hy - r) if cy == ny - 1 else (hx, (yT - d_base) * scale_y)
        pts.extend([p0, p1, p2, p3])
    # North side (right -> left across cx=nx-1..0)
    for cx in range(nx - 1, -1, -1):
        xL, xR = xs_cells[cx]
        xm = 0.5 * (xL + xR)
        p0 = (hx - c45, hy - c45) if cx == nx - 1 else (xR * scale_x, hy)
        p1 = (hx - r, hy) if cx == nx - 1 else ((xR - d_base) * scale_x, hy)
        p2 = (xm * scale_x, hy)
        p3 = (-hx + r, hy) if cx == 0 else ((xL + d_base) * scale_x, hy)
        pts.extend([p0, p1, p2, p3])
    # West side (top -> bottom across cy=ny-1..0)
    for cy in range(ny - 1, -1, -1):
        yB, yT = ys_cells[cy]
        ym = 0.5 * (yB + yT)
        p0 = (-hx + c45, hy - c45) if cy == ny - 1 else (-hx, yT * scale_y)
        p1 = (-hx, hy - r) if cy == ny - 1 else (-hx, (yT - d_base) * scale_y)
        p2 = (-hx, ym * scale_y)
        p3 = (-hx, -hy + r) if cy == 0 else (-hx, (yB + d_base) * scale_y)
        pts.extend([p0, p1, p2, p3])
    return pts


def build_gridfinity_bin_mesh_data(
    units_x=1,
    units_y=1,
    units_z=3,
    *,
    wall_mm=1.2,
    stacking_lip=True,
    magnet_holes=True,
    mm_to_bu=1e-3,
):
    """Build physically-fitting parametric Gridfinity bin with rounded corners, per-cell stepped feet & real 6.2x2.2mm magnet pockets."""
    nx = max(1, min(16, int(units_x)))
    ny = max(1, min(16, int(units_y)))
    nz = max(1, min(16, int(units_z)))
    wt = max(0.8, min(4.0, float(wall_mm)))

    bx = GRIDFINITY_PITCH_MM * nx - GRIDFINITY_CLEARANCE_MM
    by = GRIDFINITY_PITCH_MM * ny - GRIDFINITY_CLEARANCE_MM
    hx_tot, hy_tot = 0.5 * bx, 0.5 * by
    body_top_z = GRIDFINITY_UNIT_H_MM * nz
    foot_h = 0.8 + 1.8 + 2.15  # 4.75 mm exact Gridfinity foot height
    lip_h = (0.7 + 1.8 + 1.9) if stacking_lip else 0.0  # 4.40 mm stacking lip ABOVE 7u
    total_h = body_top_z + lip_h
    floor_z = foot_h + 1.6  # 6.35 mm (safely above 2.2 mm magnet pockets)

    mb = _WeldedMeshBuilder(mm_to_bu=mm_to_bu)

    # 1. Per-cell 41.5 x 41.5 mm rounded stepped feet below z = 4.75 mm, welded seamlessly across the z = 4.75 underside grid!
    #    Cell sub-grid spans [-hx_tot, +hx_tot] x [-hy_tot, +hy_tot] with exact uniform cell stride bx/nx, by/ny
    #    so the exterior boundary of the cell grid at z = 4.75 matches _perimeter_loop_xy(inset=0) bit-for-bit!
    cell_w = bx / nx
    cell_h = by / ny
    magnet_positions = []
    for cx in range(nx):
        for cy in range(ny):
            xc = (cx - 0.5 * (nx - 1)) * GRIDFINITY_PITCH_MM
            yc = (cy - 0.5 * (ny - 1)) * GRIDFINITY_PITCH_MM
            xL = -hx_tot + cx * cell_w
            xR = xL + cell_w
            yB = -hy_tot + cy * cell_h
            yT = yB + cell_h

            # Cell underside boundary on z = foot_h (matches upper body outer wall on exterior sides & neighbors on interior sides)
            outer_xy = _grid_cell_outer_16_xy(
                xL, xR, yB, yT, 3.75, 3.75,
                is_w=(cx == 0), is_e=(cx == nx - 1), is_s=(cy == 0), is_n=(cy == ny - 1),
            )
            # Individual foot rings centered at exact Gridfinity pitch (xc, yc)
            # Foot top sits at 20.65 mm (clears 20.90 mm baseplate rim by +0.25 mm and creates clean bridge to adjacent cells)
            f_top_xy = _rounded_rect_16_xy(xc, yc, 20.65, 20.65, 3.65)
            f_mid_xy = _rounded_rect_16_xy(xc, yc, 18.60, 18.60, 1.60)
            f_bot_xy = _rounded_rect_16_xy(xc, yc, 17.80, 17.80, 0.80)

            r_out = [mb.v(x, y, foot_h) for x, y in outer_xy]
            r_f3 = [mb.v(x, y, foot_h) for x, y in f_top_xy]
            r_f2 = [mb.v(x, y, 2.60) for x, y in f_mid_xy]
            r_f1 = [mb.v(x, y, 0.80) for x, y in f_mid_xy]
            r_f0 = [mb.v(x, y, 0.00) for x, y in f_bot_xy]

            # Underside annulus at z = foot_h (outward normal -Z) + stepped foot side walls (outward normals)
            for ring_hi, ring_lo in ((r_out, r_f3), (r_f3, r_f2), (r_f2, r_f1), (r_f1, r_f0)):
                for i in range(16):
                    j = (i + 1) % 16
                    mb.face(ring_hi[i], ring_lo[i], ring_lo[j], ring_hi[j])

            # Bottom cap of foot at z = 0.0 (either solid fan or 4 real 6.2 x 2.2 mm carved magnet pockets!)
            if magnet_holes:
                mag_r = 3.10  # 6.2 mm press-fit bore for 6x2 mm magnets
                mag_depth = 2.20
                for sx in (-1, 1):
                    for sy in (-1, 1):
                        mx = xc + sx * 13.0
                        my = yc + sy * 13.0
                        magnet_positions.append([round(mx, 2), round(my, 2)])
                        q_out = _quadrant_outer_6_xy(f_bot_xy, xc, yc, sx, sy)
                        h_xy = _circle_xy(mx, my, mag_r, n_segs=8)
                        _bridge_outer_to_hole(mb, q_out, h_xy, 0.0, face_up=False)
                        # Extrude cylindrical magnet pocket wall upward to z = 2.2 mm (normals inward) & cap ceiling (-Z)
                        h_bot = [mb.v(x, y, 0.0) for x, y in h_xy]
                        h_top = [mb.v(x, y, mag_depth) for x, y in h_xy]
                        h_ctr = mb.v(mx, my, mag_depth)
                        nh = len(h_xy)
                        for k in range(nh):
                            kn = (k + 1) % nh
                            mb.face(h_bot[k], h_top[k], h_top[kn], h_bot[kn])
                            mb.face(h_ctr, h_top[kn], h_top[k])
            else:
                bc = mb.v(xc, yc, 0.0)
                for i in range(16):
                    j = (i + 1) % 16
                    mb.face(bc, r_f0[j], r_f0[i])

    # 2. Unified upper bin wall -> exact stacking lip (0.15 / 1.90 / 1.90 / 2.60 insets) -> inner cavity -> floor!
    #    Every ring has identical length 8*(nx + ny) and connects continuously from z = foot_h upward and back inside!
    upper_specs = [
        (foot_h, 0.0, 3.75),
        (body_top_z, 0.0, 3.75),
    ]
    if stacking_lip:
        upper_specs.extend([
            (total_h, 0.0, 3.75),
            (total_h, 0.15, 3.60),          # printable 0.15 mm rim land -> clears upper bin by +0.20 mm
            (total_h - 1.90, 1.90, 1.85),   # exact 1.90 mm inset -> clears upper bin's 18.60 mm foot by +0.25 mm
            (total_h - 3.70, 1.90, 1.85),
            (body_top_z, 2.60, 1.15),       # exact 2.60 mm inset -> clears upper bin's 17.80 mm base by +0.35 mm
            (max(floor_z + 0.5, body_top_z - 1.2), max(wt, 0.8), max(0.8, 3.75 - wt)),
        ])
    else:
        upper_specs.append((body_top_z, wt, max(0.8, 3.75 - wt)))
    upper_specs.append((floor_z, wt, max(0.8, 3.75 - wt)))

    upper_rings = []
    for z, inset, rad in upper_specs:
        pts_xy = _perimeter_loop_xy(nx, ny, bx, by, inset, rad)
        upper_rings.append([mb.v(x, y, z) for x, y in pts_xy])

    n_perim = len(upper_rings[0])
    for rk in range(len(upper_rings) - 1):
        a = upper_rings[rk]
        b = upper_rings[rk + 1]
        for i in range(n_perim):
            j = (i + 1) % n_perim
            mb.face(a[i], a[j], b[j], b[i])

    # Inner cavity floor cap (normal +Z)
    fl_ring = upper_rings[-1]
    fl_ctr = mb.v(0.0, 0.0, floor_z)
    for i in range(n_perim):
        j = (i + 1) % n_perim
        mb.face(fl_ctr, fl_ring[i], fl_ring[j])

    return mb.verts, mb.faces, {
        "gridfinity_type": "BIN",
        "units": [nx, ny, nz],
        "footprint_mm": [round(bx, 2), round(by, 2)],
        "body_height_mm": round(body_top_z, 2),
        "total_height_mm": round(total_h, 2),
        "stacking_lip": bool(stacking_lip),
        "per_cell_feet": nx * ny,
        "corner_radius_mm": 3.75,
        "magnet_holes_carved": bool(magnet_holes),
        "magnet_hole_positions_mm": magnet_positions,
        "magnet_spec": "6.0mm x 2.0mm (6.2mm x 2.2mm carved press-fit pocket)" if magnet_holes else None,
    }


def build_gridfinity_baseplate_mesh_data(units_x=2, units_y=2, *, with_screw_holes=True, mm_to_bu=1e-3):
    """Build unified manifold Gridfinity baseplate (42*n mm outer pitch, exact 0.7/1.8/2.15 socket & optional M3 screw floor)."""
    nx = max(1, min(16, int(units_x)))
    ny = max(1, min(16, int(units_y)))
    ox = GRIDFINITY_PITCH_MM * nx
    oy = GRIDFINITY_PITCH_MM * ny
    socket_h = 0.7 + 1.8 + 2.15  # 4.65 mm exact socket profile
    floor_h = 1.6 if with_screw_holes else 0.0
    z_sock0 = floor_h
    z_top = floor_h + socket_h

    mb = _WeldedMeshBuilder(mm_to_bu=mm_to_bu)
    screw_positions = []

    for cx in range(nx):
        for cy in range(ny):
            xc = (cx - 0.5 * (nx - 1)) * GRIDFINITY_PITCH_MM
            yc = (cy - 0.5 * (ny - 1)) * GRIDFINITY_PITCH_MM
            xL, xR = xc - 21.0, xc + 21.0
            yB, yT = yc - 21.0, yc + 21.0
            is_w, is_e, is_s, is_n = (cx == 0), (cx == nx - 1), (cy == 0), (cy == ny - 1)

            outer_xy = _grid_cell_outer_16_xy(xL, xR, yB, yT, 4.0, 4.0, is_w, is_e, is_s, is_n)
            # Exact Zack Freedman socket opening:
            # Top rim 20.90 mm (0.20 mm shared printable rib width; clears bin at 4.65 mm = 20.65 mm by +0.25 mm)
            # Mid vertical wall 21.0 - 2.15 = 18.85 mm (clears bin's 18.60 mm foot by +0.25 mm)
            # Bottom step 18.85 - 0.70 = 18.15 mm (clears bin's 17.80 mm base by +0.35 mm)
            s_top_xy = _rounded_rect_16_xy(xc, yc, 20.90, 20.90, 3.90)
            s_mid_xy = _rounded_rect_16_xy(xc, yc, 18.85, 18.85, 1.85)
            s_bot_xy = _rounded_rect_16_xy(xc, yc, 18.15, 18.15, 1.15)

            r_ob = [mb.v(x, y, 0.0) for x, y in outer_xy]
            r_ot = [mb.v(x, y, z_top) for x, y in outer_xy]
            r_s3 = [mb.v(x, y, z_top) for x, y in s_top_xy]
            r_s2 = [mb.v(x, y, z_sock0 + 2.50) for x, y in s_mid_xy]
            r_s1 = [mb.v(x, y, z_sock0 + 0.70) for x, y in s_mid_xy]
            r_s0 = [mb.v(x, y, z_sock0) for x, y in s_bot_xy]

            # Exterior outer walls ONLY on the true outer perimeter of the nx x ny plate (zero internal coplanar walls!)
            for i in range(16):
                j = (i + 1) % 16
                is_ext = (
                    (i in (0, 1, 2, 3) and is_s)
                    or (i in (4, 5, 6, 7) and is_e)
                    or (i in (8, 9, 10, 11) and is_n)
                    or (i in (12, 13, 14, 15) and is_w)
                )
                if is_ext:
                    mb.face(r_ob[i], r_ob[j], r_ot[j], r_ot[i])

            # Top rim annulus (normal +Z) & inner socket walls (inward normals)
            for ring_a, ring_b in ((r_ot, r_s3), (r_s3, r_s2), (r_s2, r_s1), (r_s1, r_s0)):
                for i in range(16):
                    j = (i + 1) % 16
                    mb.face(ring_a[i], ring_a[j], ring_b[j], ring_b[i])

            if with_screw_holes:
                # Solid 1.6 mm base flange under socket with 4 real M3 through-holes (3.4 mm bore) per cell!
                # Outer bottom ring connects to inner 18.15 mm ring at z = 0.0, then 4 quadrants bridge to 4 M3 holes!
                r_b0 = [mb.v(x, y, 0.0) for x, y in s_bot_xy]
                for i in range(16):
                    j = (i + 1) % 16
                    mb.face(r_ob[i], r_b0[i], r_b0[j], r_ob[j])
                screw_r = 1.70  # 3.4 mm M3 clearance bore
                for sx in (-1, 1):
                    for sy in (-1, 1):
                        mx = xc + sx * 13.0
                        my = yc + sy * 13.0
                        screw_positions.append([round(mx, 2), round(my, 2)])
                        q_out = _quadrant_outer_6_xy(s_bot_xy, xc, yc, sx, sy)
                        h_xy = _circle_xy(mx, my, screw_r, n_segs=8)
                        _bridge_outer_to_hole(mb, q_out, h_xy, z_sock0, face_up=True)
                        _bridge_outer_to_hole(mb, q_out, h_xy, 0.0, face_up=False)
                        h_b = [mb.v(x, y, 0.0) for x, y in h_xy]
                        h_t = [mb.v(x, y, z_sock0) for x, y in h_xy]
                        nh = len(h_xy)
                        for k in range(nh):
                            kn = (k + 1) % nh
                            mb.face(h_b[k], h_t[k], h_t[kn], h_b[kn])
            else:
                # Open-frame lightweight baseplate: connect socket bottom directly to outer bottom at z = 0.0 (-Z normal)
                for i in range(16):
                    j = (i + 1) % 16
                    mb.face(r_ob[i], r_s0[i], r_s0[j], r_ob[j])

    return mb.verts, mb.faces, {
        "gridfinity_type": "BASEPLATE",
        "units": [nx, ny],
        "outer_mm": [round(ox, 2), round(oy, 2)],
        "height_mm": round(z_top, 2),
        "socket_height_mm": round(socket_h, 2),
        "socket_z_base_mm": round(z_sock0, 2),
        "corner_radius_mm": 4.0,
        "with_screw_holes": bool(with_screw_holes),
        "screw_holes_carved": bool(with_screw_holes),
        "screw_hole_positions_mm": screw_positions,
        "cell_count": nx * ny,
    }
