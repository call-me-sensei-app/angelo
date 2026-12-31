# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clean-room parametric Game Level Design shape generators + Bake/Restore Live Shape + Ramp Collision proxies.

Pure-Python ``generate_ld_shape_geometry(recipe, metrics)`` emits deterministic ``(verts, faces, uvs, info)``
for all 12 LD shapes so both standalone pure-Python unit tests and live Blender BMesh builds share one exact
source of truth.
"""

import json
import math

from .traversal import resolve_player_metrics

LD_SHAPE_PROP = "angelo_ld_shape_v1"
LD_SHAPE_BAKED_PROP = "angelo_ld_shape_baked_v1"


def _add_box(verts, faces, uvs, x0, x1, y0, y1, z0, z1):
    b = len(verts)
    verts.extend([
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ])
    w, d, h = max(1e-4, x1 - x0), max(1e-4, y1 - y0), max(1e-4, z1 - z0)
    quads = [
        ((b + 0, b + 3, b + 2, b + 1), ((0, 0), (0, d), (w, d), (w, 0))),
        ((b + 4, b + 5, b + 6, b + 7), ((0, 0), (w, 0), (w, d), (0, d))),
        ((b + 0, b + 1, b + 5, b + 4), ((0, 0), (w, 0), (w, h), (0, h))),
        ((b + 2, b + 3, b + 7, b + 6), ((0, 0), (w, 0), (w, h), (0, h))),
        ((b + 1, b + 2, b + 6, b + 5), ((0, 0), (d, 0), (d, h), (0, h))),
        ((b + 3, b + 0, b + 4, b + 7), ((0, 0), (d, 0), (d, h), (0, h))),
    ]
    for f, uv in quads:
        faces.append(f)
        uvs.append(uv)


def _build_ramp(width, depth, height, metrics, lock_slope):
    run = float(depth)
    if lock_slope:
        tan_max = math.tan(math.radians(min(80.0, float(metrics["max_slope_deg"]))))
        min_run = float(height) / max(tan_max, 1e-4)
        run = max(run, min_run)
    hw = 0.5 * float(width)
    # Closed manifold wedge: bottom quad, back quad, sloped top quad, 2 side tris
    verts = [
        (-hw, 0.0, 0.0), (hw, 0.0, 0.0), (hw, run, 0.0), (-hw, run, 0.0),
        (-hw, run, float(height)), (hw, run, float(height)),
    ]
    slope_len = math.hypot(run, float(height))
    faces = [
        (0, 3, 2, 1),          # bottom
        (3, 4, 5, 2),          # back vertical
        (0, 1, 5, 4),          # sloped walkable surface
        (0, 4, 3),             # left side
        (1, 2, 5),             # right side
    ]
    uvs = [
        ((0, 0), (0, run), (width, run), (width, 0)),
        ((0, 0), (0, height), (width, height), (width, 0)),
        ((0, 0), (width, 0), (width, slope_len), (0, slope_len)),
        ((0, 0), (run, height), (run, 0)),
        ((0, 0), (run, 0), (run, height)),
    ]
    slope_deg = math.degrees(math.atan2(float(height), max(run, 1e-6)))
    return verts, faces, uvs, {"run_m": round(run, 4), "slope_deg": round(slope_deg, 2)}


def _build_stairs_straight(width, depth, height, metrics, step_count):
    max_riser = max(0.08, min(0.28, float(metrics["step_height"]) * 0.72))
    n = int(step_count) if int(step_count) > 0 else max(2, int(math.ceil(float(height) / max_riser)))
    hw = 0.5 * float(width)
    tread = float(depth) / float(n)
    riser = float(height) / float(n)
    verts, faces, uvs = [], [], []
    for i in range(n):
        y0, y1 = i * tread, (i + 1) * tread
        z1 = (i + 1) * riser
        _add_box(verts, faces, uvs, -hw, hw, y0, y1, 0.0, z1)
    # Companion smooth collision ramp proxy matching stair run/rise!
    col_v, col_f, col_uv, _ = _build_ramp(width, depth, height, metrics, lock_slope=False)
    return verts, faces, uvs, {
        "step_count": n,
        "riser_m": round(riser, 4),
        "tread_m": round(tread, 4),
        "ramp_collision": (col_v, col_f, col_uv),
    }


def _build_stairs_arc(radius, inner_radius, height, arc_deg, metrics, step_count, spiral=False):
    max_riser = max(0.08, min(0.28, float(metrics["step_height"]) * 0.72))
    n = int(step_count) if int(step_count) > 0 else max(4, int(math.ceil(float(height) / max_riser)))
    r_out = max(0.3, float(radius))
    r_in = max(0.08 if spiral else 0.2, min(r_out - 0.2, float(inner_radius)))
    ang_tot = math.radians(max(15.0, float(arc_deg)))
    riser = float(height) / float(n)
    verts, faces, uvs = [], [], []
    col_v, col_f, col_uv = [], [], []
    for i in range(n):
        a0 = (i / float(n)) * ang_tot
        a1 = ((i + 1) / float(n)) * ang_tot
        z0 = (i * riser) if spiral else 0.0
        z1 = (i + 1) * riser
        c0, s0 = math.cos(a0), math.sin(a0)
        c1, s1 = math.cos(a1), math.sin(a1)
        b = len(verts)
        verts.extend([
            (r_in * c0, r_in * s0, z0), (r_out * c0, r_out * s0, z0),
            (r_out * c1, r_out * s1, z0), (r_in * c1, r_in * s1, z0),
            (r_in * c0, r_in * s0, z1), (r_out * c0, r_out * s0, z1),
            (r_out * c1, r_out * s1, z1), (r_in * c1, r_in * s1, z1),
        ])
        w_s, d_s, h_s = r_out - r_in, r_out * (a1 - a0), max(1e-4, z1 - z0)
        for f, uv in (
            ((b + 0, b + 3, b + 2, b + 1), ((0, 0), (0, d_s), (w_s, d_s), (w_s, 0))),
            ((b + 4, b + 5, b + 6, b + 7), ((0, 0), (w_s, 0), (w_s, d_s), (0, d_s))),
            ((b + 0, b + 1, b + 5, b + 4), ((0, 0), (w_s, 0), (w_s, h_s), (0, h_s))),
            ((b + 2, b + 3, b + 7, b + 6), ((0, 0), (w_s, 0), (w_s, h_s), (0, h_s))),
            ((b + 1, b + 2, b + 6, b + 5), ((0, 0), (d_s, 0), (d_s, h_s), (0, h_s))),
            ((b + 3, b + 0, b + 4, b + 7), ((0, 0), (d_s, 0), (d_s, h_s), (0, h_s))),
        ):
            faces.append(f)
            uvs.append(uv)
        # Smooth ramp collision slab segment
        cb = len(col_v)
        za, zb = i * riser, (i + 1) * riser
        col_v.extend([
            (r_in * c0, r_in * s0, za), (r_out * c0, r_out * s0, za),
            (r_out * c1, r_out * s1, zb), (r_in * c1, r_in * s1, zb),
        ])
        col_f.append((cb, cb + 1, cb + 2, cb + 3))
        col_uv.append(((0, 0), (w_s, 0), (w_s, d_s), (0, d_s)))
    return verts, faces, uvs, {
        "step_count": n,
        "riser_m": round(riser, 4),
        "arc_deg": round(float(arc_deg), 2),
        "spiral": bool(spiral),
        "ramp_collision": (col_v, col_f, col_uv),
    }


def _build_arch_or_vault(width, depth, height, thickness, segments, is_vault=False):
    seg = max(6, int(segments))
    r_in = max(0.2, 0.5 * float(width))
    t = max(0.05, float(thickness))
    r_out = r_in + t
    leg_h = max(0.0, float(height) - r_in)
    hd = 0.5 * max(0.1, float(depth))
    verts, faces, uvs = [], [], []
    # Left & right vertical springer piers
    if leg_h > 1e-4:
        _add_box(verts, faces, uvs, -r_out, -r_in, -hd, hd, 0.0, leg_h)
        _add_box(verts, faces, uvs, r_in, r_out, -hd, hd, 0.0, leg_h)
    # Semicircular voussoir ring extruded along Y (-hd..+hd)
    ring_start = len(verts)
    for i in range(seg + 1):
        ang = math.pi * (1.0 - i / float(seg))  # pi (left) -> 0 (right)
        ca, sa = math.cos(ang), math.sin(ang)
        verts.extend([
            (r_in * ca, -hd, leg_h + r_in * sa),
            (r_out * ca, -hd, leg_h + r_out * sa),
            (r_out * ca, hd, leg_h + r_out * sa),
            (r_in * ca, hd, leg_h + r_in * sa),
        ])
    arc_step = math.pi * r_out / float(seg)
    for i in range(seg):
        a = ring_start + 4 * i
        b = ring_start + 4 * (i + 1)
        for f, uv in (
            ((a + 0, a + 1, b + 1, b + 0), ((0, 0), (t, 0), (t, arc_step), (0, arc_step))),
            ((a + 2, a + 3, b + 3, b + 2), ((0, 0), (t, 0), (t, arc_step), (0, arc_step))),
            ((a + 1, a + 2, b + 2, b + 1), ((0, 0), (2 * hd, 0), (2 * hd, arc_step), (0, arc_step))),
            ((a + 3, a + 0, b + 0, b + 3), ((0, 0), (2 * hd, 0), (2 * hd, arc_step), (0, arc_step))),
        ):
            faces.append(f)
            uvs.append(uv)
    return verts, faces, uvs, {"span_m": round(2.0 * r_in, 4), "vault": bool(is_vault), "segments": seg}


def _build_dome(radius, thickness, segments, hollow=True):
    seg_u = max(8, int(segments))
    seg_v = max(4, seg_u // 2)
    r_out = max(0.25, float(radius))
    r_in = max(0.05, r_out - max(0.05, float(thickness))) if hollow else 0.0
    verts, faces, uvs = [], [], []
    # Outer hemisphere rings
    for iv in range(seg_v + 1):
        phi = 0.5 * math.pi * (iv / float(seg_v))
        cp, sp = math.cos(phi), math.sin(phi)
        for iu in range(seg_u):
            th = 2.0 * math.pi * (iu / float(seg_u))
            verts.append((r_out * cp * math.cos(th), r_out * cp * math.sin(th), r_out * sp))
    for iv in range(seg_v):
        for iu in range(seg_u):
            iu1 = (iu + 1) % seg_u
            a = iv * seg_u + iu
            b = iv * seg_u + iu1
            c = (iv + 1) * seg_u + iu1
            d = (iv + 1) * seg_u + iu
            faces.append((a, b, c, d))
            uvs.append(((iu, iv), (iu + 1, iv), (iu + 1, iv + 1), (iu, iv + 1)))
    if hollow and r_in > 0.05:
        in_off = len(verts)
        for iv in range(seg_v + 1):
            phi = 0.5 * math.pi * (iv / float(seg_v))
            cp, sp = math.cos(phi), math.sin(phi)
            for iu in range(seg_u):
                th = 2.0 * math.pi * (iu / float(seg_u))
                verts.append((r_in * cp * math.cos(th), r_in * cp * math.sin(th), r_in * sp))
        for iv in range(seg_v):
            for iu in range(seg_u):
                iu1 = (iu + 1) % seg_u
                a = in_off + iv * seg_u + iu
                b = in_off + iv * seg_u + iu1
                c = in_off + (iv + 1) * seg_u + iu1
                d = in_off + (iv + 1) * seg_u + iu
                faces.append((a, d, c, b))
                uvs.append(((iu, iv), (iu, iv + 1), (iu + 1, iv + 1), (iu + 1, iv)))
        # Base rim annulus
        for iu in range(seg_u):
            iu1 = (iu + 1) % seg_u
            faces.append((iu, in_off + iu, in_off + iu1, iu1))
            uvs.append(((0, 0), (1, 0), (1, 1), (0, 1)))
    return verts, faces, uvs, {"radius_m": round(r_out, 4), "hollow": bool(hollow)}


def _build_tiered_arc(radius, inner_radius, height, arc_deg, segments, step_count):
    tiers = int(step_count) if int(step_count) > 0 else max(3, int(round(float(height) / 0.45)))
    seg = max(6, int(segments))
    r0 = max(0.5, float(inner_radius))
    r1 = max(r0 + 0.5, float(radius))
    ang_tot = math.radians(max(20.0, min(360.0, float(arc_deg))))
    verts, faces, uvs = [], [], []
    dr = (r1 - r0) / float(tiers)
    dz = float(height) / float(tiers)
    for ti in range(tiers):
        ra, rb = r0 + ti * dr, r0 + (ti + 1) * dr
        zt = (ti + 1) * dz
        for s in range(seg):
            a0, a1 = (s / float(seg)) * ang_tot, ((s + 1) / float(seg)) * ang_tot
            c0, s0, c1, s1 = math.cos(a0), math.sin(a0), math.cos(a1), math.sin(a1)
            b = len(verts)
            verts.extend([
                (ra * c0, ra * s0, 0.0), (rb * c0, rb * s0, 0.0),
                (rb * c1, rb * s1, 0.0), (ra * c1, ra * s1, 0.0),
                (ra * c0, ra * s0, zt), (rb * c0, rb * s0, zt),
                (rb * c1, rb * s1, zt), (ra * c1, ra * s1, zt),
            ])
            for f in ((b, b + 3, b + 2, b + 1), (b + 4, b + 5, b + 6, b + 7),
                      (b, b + 1, b + 5, b + 4), (b + 2, b + 3, b + 7, b + 6),
                      (b + 1, b + 2, b + 6, b + 5), (b + 3, b, b + 4, b + 7)):
                faces.append(f)
                uvs.append(((0, 0), (1, 0), (1, 1), (0, 1)))
    return verts, faces, uvs, {"tiers": tiers, "arc_deg": round(float(arc_deg), 2)}


def _build_mitred_room(width, depth, height, thickness, path_points=None):
    """Extrude a clean mitered corridor/room shell along 2D polyline or default rectangular room."""
    t = max(0.05, float(thickness))
    h = max(0.5, float(height))
    hw = 0.5 * max(0.5, float(width))
    pts = []
    if path_points and len(path_points) >= 2:
        pts = [(float(p[0]), float(p[1])) for p in path_points]
    else:
        hd = 0.5 * max(0.5, float(depth))
        pts = [(0.0, -hd), (0.0, hd)]
    verts, faces, uvs = [], [], []

    # Compute exact mitered left/right normals at each path vertex
    def _seg_normal(p0, p1):
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        L = math.hypot(dx, dy)
        return (-dy / L, dx / L) if L > 1e-6 else (1.0, 0.0)

    n = len(pts)
    miters = []
    for i in range(n):
        if i == 0:
            nx, ny = _seg_normal(pts[0], pts[1])
            miters.append((nx, ny, 1.0))
        elif i == n - 1:
            nx, ny = _seg_normal(pts[-2], pts[-1])
            miters.append((nx, ny, 1.0))
        else:
            n0 = _seg_normal(pts[i - 1], pts[i])
            n1 = _seg_normal(pts[i], pts[i + 1])
            bx, by = n0[0] + n1[0], n0[1] + n1[1]
            bl = math.hypot(bx, by)
            if bl < 1e-5:
                miters.append((n0[0], n0[1], 1.0))
            else:
                bx, by = bx / bl, by / bl
                scale = min(3.0, 1.0 / max(0.33, bx * n0[0] + by * n0[1]))
                miters.append((bx, by, scale))

    # Build Floor + Left Wall + Right Wall + Ceiling slab segments cleanly
    for i in range(n - 1):
        p0, p1 = pts[i], pts[i + 1]
        m0, m1 = miters[i], miters[i + 1]
        seg_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])

        def _strip(off_a, off_b, z0, z1):
            b = len(verts)
            for px, py, (mx, my, ms), off in (
                (p0[0], p0[1], m0, off_a), (p0[0], p0[1], m0, off_b),
                (p1[0], p1[1], m1, off_b), (p1[0], p1[1], m1, off_a),
            ):
                verts.append((px + mx * ms * off, py + my * ms * off, z0))
            for px, py, (mx, my, ms), off in (
                (p0[0], p0[1], m0, off_a), (p0[0], p0[1], m0, off_b),
                (p1[0], p1[1], m1, off_b), (p1[0], p1[1], m1, off_a),
            ):
                verts.append((px + mx * ms * off, py + my * ms * off, z1))
            w_s = abs(off_b - off_a)
            h_s = abs(z1 - z0)
            for f, uv in (
                ((b, b + 3, b + 2, b + 1), ((0, 0), (0, seg_len), (w_s, seg_len), (w_s, 0))),
                ((b + 4, b + 5, b + 6, b + 7), ((0, 0), (w_s, 0), (w_s, seg_len), (0, seg_len))),
                ((b, b + 1, b + 5, b + 4), ((0, 0), (w_s, 0), (w_s, h_s), (0, h_s))),
                ((b + 2, b + 3, b + 7, b + 6), ((0, 0), (w_s, 0), (w_s, h_s), (0, h_s))),
                ((b + 1, b + 2, b + 6, b + 5), ((0, 0), (seg_len, 0), (seg_len, h_s), (0, h_s))),
                ((b + 3, b, b + 4, b + 7), ((0, 0), (seg_len, 0), (seg_len, h_s), (0, h_s))),
            ):
                faces.append(f)
                uvs.append(uv)

        _strip(-hw - t, hw + t, -t, 0.0)      # Floor slab
        _strip(-hw - t, -hw, 0.0, h)          # Left wall
        _strip(hw, hw + t, 0.0, h)            # Right wall
        _strip(-hw - t, hw + t, h, h + t)     # Ceiling slab
    return verts, faces, uvs, {"segments": n - 1, "clear_width_m": round(2.0 * hw, 4), "clear_height_m": round(h, 4)}


def _build_railing(depth, height, thickness, segments):
    length = max(0.3, float(depth))
    h = max(0.5, float(height))
    r = max(0.02, 0.5 * float(thickness))
    posts = max(2, int(segments) if int(segments) <= 32 else max(2, int(math.ceil(length / 1.2)) + 1))
    verts, faces, uvs = [], [], []
    # Top rail + mid rail
    _add_box(verts, faces, uvs, -r, r, 0.0, length, h - 2 * r, h)
    _add_box(verts, faces, uvs, -r * 0.7, r * 0.7, 0.0, length, 0.5 * h - r, 0.5 * h + r)
    for i in range(posts):
        y = (i / float(posts - 1)) * length
        _add_box(verts, faces, uvs, -r, r, max(0.0, y - r), min(length, y + r), 0.0, h - 2 * r)
    return verts, faces, uvs, {"length_m": round(length, 4), "posts": posts}


def _build_ladder(width, height, thickness):
    w = max(0.35, min(1.5, float(width)))
    h = max(0.8, float(height))
    r = max(0.018, min(0.06, float(thickness) * 0.15))
    rungs = max(2, int(math.floor(h / 0.30)))
    verts, faces, uvs = [], [], []
    hw = 0.5 * w
    _add_box(verts, faces, uvs, -hw - r, -hw + r, -r, r, 0.0, h)
    _add_box(verts, faces, uvs, hw - r, hw + r, -r, r, 0.0, h)
    for i in range(1, rungs + 1):
        z = i * (h / float(rungs + 1))
        _add_box(verts, faces, uvs, -hw + r, hw - r, -r * 0.8, r * 0.8, z - r * 0.8, z + r * 0.8)
    return verts, faces, uvs, {"rungs": rungs, "height_m": round(h, 4), "climbable": True}


def _build_river_canal(width, depth, height, path_points=None):
    """Extruded recessed canal bed + continuous flow-aligned UVs along path."""
    hw = 0.5 * max(0.5, float(width))
    d_chan = max(0.15, float(height))
    bank = max(0.4, hw * 0.35)
    pts = [(float(p[0]), float(p[1])) for p in path_points] if (path_points and len(path_points) >= 2) else [
        (0.0, 0.0), (0.0, max(2.0, float(depth))),
    ]
    verts, faces, uvs = [], [], []
    # Cross-section profile: outer left bank -> inner left wall -> bed -> inner right wall -> outer right bank
    prof = [(-hw - bank, 0.0), (-hw, 0.0), (-hw * 0.82, -d_chan), (hw * 0.82, -d_chan), (hw, 0.0), (hw + bank, 0.0)]
    u_acc = 0.0
    for i, p in enumerate(pts):
        if i > 0:
            u_acc += math.hypot(p[0] - pts[i - 1][0], p[1] - pts[i - 1][1])
        p_prev = pts[max(0, i - 1)]
        p_next = pts[min(len(pts) - 1, i + 1)]
        dx, dy = p_next[0] - p_prev[0], p_next[1] - p_prev[1]
        L = max(1e-6, math.hypot(dx, dy))
        nx, ny = -dy / L, dx / L
        for sx, sz in prof:
            verts.append((p[0] + nx * sx, p[1] + ny * sx, sz))
        if i > 0:
            row0 = (i - 1) * len(prof)
            row1 = i * len(prof)
            seg_d = math.hypot(p[0] - pts[i - 1][0], p[1] - pts[i - 1][1])
            u0 = u_acc - seg_d
            for k in range(len(prof) - 1):
                faces.append((row0 + k, row0 + k + 1, row1 + k + 1, row1 + k))
                v0, v1 = k / float(len(prof) - 1), (k + 1) / float(len(prof) - 1)
                uvs.append(((u0, v0), (u0, v1), (u_acc, v1), (u_acc, v0)))
    return verts, faces, uvs, {"flow_length_m": round(u_acc, 4), "channel_depth_m": round(d_chan, 4)}


def generate_ld_shape_geometry(recipe, metrics=None):
    """Pure-Python parametric generator returning ``(verts, faces, uvs, info)`` for any of the 12 LD shapes."""
    m = resolve_player_metrics(metrics or recipe.get("player_profile") or "FPS_STANDARD")
    shape = str(recipe.get("shape") or "RAMP").upper()
    w = float(recipe.get("width", 3.0))
    d = float(recipe.get("depth", 4.0))
    h = float(recipe.get("height", 2.0))
    t = float(recipe.get("thickness", 0.30))
    r = float(recipe.get("radius", 2.5))
    ri = float(recipe.get("inner_radius", 0.8))
    arc = float(recipe.get("arc_deg", 180.0))
    seg = int(recipe.get("segments", 16))
    sc = int(recipe.get("step_count", 0))
    lock_slope = bool(recipe.get("lock_to_max_slope", True))
    hollow = bool(recipe.get("hollow", True))
    path_pts = recipe.get("path_points")

    if shape == "RAMP":
        return _build_ramp(w, d, h, m, lock_slope)
    if shape == "STAIRS_STRAIGHT":
        return _build_stairs_straight(w, d, h, m, sc)
    if shape == "STAIRS_CURVED":
        return _build_stairs_arc(r, ri, h, arc, m, sc, spiral=False)
    if shape == "STAIRS_SPIRAL":
        return _build_stairs_arc(r, ri, h, arc, m, sc, spiral=True)
    if shape == "ARCH":
        return _build_arch_or_vault(w, min(d, max(t * 2.0, 0.6)), h, t, seg, is_vault=False)
    if shape == "BARREL_VAULT":
        return _build_arch_or_vault(w, d, h, t, seg, is_vault=True)
    if shape == "DOME":
        return _build_dome(r, t, seg, hollow=hollow)
    if shape == "TIERED_ARC":
        return _build_tiered_arc(r, ri, h, arc, seg, sc)
    if shape == "MITRED_ROOM":
        return _build_mitred_room(w, d, h, t, path_points=path_pts)
    if shape == "RAILING":
        return _build_railing(d, h, t, seg)
    if shape == "LADDER":
        return _build_ladder(w, h, t)
    if shape == "RIVER_CANAL":
        return _build_river_canal(w, d, h, path_points=path_pts)
    raise ValueError(f"Unsupported LD shape: {shape!r}")


def write_geometry_to_mesh(mesh, verts, faces, uvs=None):
    """Upload pure-Python ``(verts, faces, uvs)`` cleanly into a Blender Mesh datablock via BMesh."""
    import bmesh

    bm = bmesh.new()
    try:
        bverts = [bm.verts.new(v) for v in verts]
        bm.verts.ensure_lookup_table()
        uv_layer = bm.loops.layers.uv.verify()
        for fi, f in enumerate(faces):
            try:
                bf = bm.faces.new([bverts[idx] for idx in f])
            except ValueError:
                continue
            if uvs and fi < len(uvs):
                fuv = uvs[fi]
                for li, loop in enumerate(bf.loops):
                    if li < len(fuv):
                        loop[uv_layer].uv = fuv[li]
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()


def build_or_update_ld_shape_object(scene, name, recipe, metrics, *, target_obj=None, collection=None):
    """Create or update a parametric LD shape object + optional Ramp Collision proxy & Cut Floor Above cutter."""
    import bpy

    verts, faces, uvs, info = generate_ld_shape_geometry(recipe, metrics=metrics)
    if target_obj is None:
        mesh = bpy.data.meshes.new(name)
        obj = bpy.data.objects.new(name, mesh)
        (collection or scene.collection).objects.link(obj)
        loc = recipe.get("location") or [0.0, 0.0, 0.0]
        obj.location = (float(loc[0]), float(loc[1]), float(loc[2]))
        obj.rotation_euler = (0.0, 0.0, math.radians(float(recipe.get("rotation_z_deg", 0.0))))
    else:
        obj = target_obj
        mesh = obj.data
    write_geometry_to_mesh(mesh, verts, faces, uvs)
    obj[LD_SHAPE_PROP] = json.dumps(recipe, separators=(",", ":"))
    if LD_SHAPE_BAKED_PROP in obj:
        del obj[LD_SHAPE_BAKED_PROP]

    extra_objs = []
    # Optional smooth Ramp Collision proxy for stairs (tagged angelo_physics + UCX_ convention!)
    if recipe.get("generate_ramp_collision", True) and "ramp_collision" in info:
        cv, cf, cuv = info.pop("ramp_collision")
        col_name = f"UCX_{obj.name}_RampCol"[:63]
        col_obj = next((c for c in obj.children if c.get("angelo_ld_ramp_collision")), None)
        if col_obj is None:
            cmesh = bpy.data.meshes.new(col_name)
            col_obj = bpy.data.objects.new(col_name, cmesh)
            (collection or scene.collection).objects.link(col_obj)
            col_obj.parent = obj
        write_geometry_to_mesh(col_obj.data, cv, cf, cuv)
        col_obj.display_type = "WIRE"
        col_obj.hide_render = True
        col_obj["angelo_ld_ramp_collision"] = True
        col_obj["angelo_physics_role"] = "COLLISION_PROXY"
        extra_objs.append(col_obj)
    else:
        info.pop("ramp_collision", None)

    # Optional Cut Floor Above cutter volume for stairwells
    if recipe.get("cut_floor_above", False) and str(recipe.get("shape", "")).startswith("STAIRS"):
        cut_name = f"{obj.name}_FloorCut"[:63]
        cut_obj = next((c for c in obj.children if c.get("angelo_ld_floor_cutter")), None)
        if cut_obj is None:
            cmesh = bpy.data.meshes.new(cut_name)
            cut_obj = bpy.data.objects.new(cut_name, cmesh)
            (collection or scene.collection).objects.link(cut_obj)
            cut_obj.parent = obj
        cv, cf, cuv = [], [], []
        hw = 0.5 * float(recipe.get("width", 3.0))
        d = float(recipe.get("depth", 4.0))
        h = float(recipe.get("height", 2.0))
        _add_box(cv, cf, cuv, -hw, hw, 0.0, d, max(0.2, h - 0.35), h + float(metrics.get("player_height", 1.8)))
        write_geometry_to_mesh(cut_obj.data, cv, cf, cuv)
        cut_obj["angelo_ld_floor_cutter"] = True
        cut_obj["angelo_ld_volume_role"] = "CUTTER"
        cut_obj.display_type = "WIRE"
        cut_obj.hide_render = True
        extra_objs.append(cut_obj)

    return obj, extra_objs, info
