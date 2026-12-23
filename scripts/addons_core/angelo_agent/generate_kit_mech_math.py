# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python mechanical & linear procedural kit builders (NO_NUMPY_OK): PIPE, GEAR, CHAIN, FENCE."""

import math

from .generate_kit_arch_math import (
    MeshBuilder,
    _vadd,
    _vcross,
    _vdot,
    _vlen,
    _vnorm,
    _vscale,
    _vsub,
    ortho_frame,
)


def _dedup_polyline(points, eps=1e-6):
    out = []
    for p in points:
        pt = (float(p[0]), float(p[1]), float(p[2]) if len(p) >= 3 else 0.0)
        if not out or _vlen(_vsub(pt, out[-1])) > eps:
            out.append(pt)
    return out


def _parallel_transport_frames(pts):
    """Compute rotation-minimizing (T, U, V) frames at each vertex of an open 3D polyline."""
    n = len(pts)
    seg_t = [_vnorm(_vsub(pts[i + 1], pts[i])) for i in range(n - 1)]
    t0, u0, v0 = ortho_frame(seg_t[0])
    frames = [(t0, u0, v0)]
    u_cur = u0
    for i in range(1, n):
        t_cur = seg_t[-1] if i == n - 1 else _vnorm(_vadd(seg_t[i - 1], seg_t[i]))
        if _vlen(t_cur) < 1e-9:
            t_cur = seg_t[i - 1]
        # Project previous U perpendicular to new T
        u_proj = _vsub(u_cur, _vscale(t_cur, _vdot(u_cur, t_cur)))
        if _vlen(u_proj) < 1e-6:
            _, u_proj, _ = ortho_frame(t_cur)
        u_cur = _vnorm(u_proj)
        v_cur = _vnorm(_vcross(t_cur, u_cur))
        frames.append((t_cur, u_cur, v_cur))
    return frames


def _sweep_ring(mb, center, u, v, radius, segs, miter_scale=1.0, miter_dir=None):
    ring = []
    for k in range(segs):
        ang = 2.0 * math.pi * k / segs
        d = _vadd(_vscale(u, math.cos(ang)), _vscale(v, math.sin(ang)))
        if miter_dir is not None and miter_scale > 1.0 + 1e-9:
            proj = _vdot(d, miter_dir)
            d = _vadd(d, _vscale(miter_dir, proj * (miter_scale - 1.0)))
            ring.append(mb.add_vert(_vadd(center, _vscale(d, radius))))
        else:
            ring.append(mb.add_vert(_vadd(center, _vscale(d, radius * miter_scale))))
    return ring


def build_pipe(params):
    """Build watertight solid or hollow 3D polyline pipe with optional endpoint flanges."""
    mb = MeshBuilder()
    raw_pts = params.get("points") or [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]
    pts = _dedup_polyline(raw_pts)
    if len(pts) < 2:
        pts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)]
    rad = float(params.get("radius", 0.1))
    inner_r = float(params.get("inner_radius", 0.0))
    segs = max(6, int(params.get("segments", 16)))
    flanges = bool(params.get("flanges", True))
    hollow = inner_r > 1e-6 and inner_r < rad - 1e-6

    frames = _parallel_transport_frames(pts)
    seg_t = [_vnorm(_vsub(pts[i + 1], pts[i])) for i in range(len(pts) - 1)]
    outer_rings, inner_rings = [], []
    for i, (p, (t_cur, u, v)) in enumerate(zip(pts, frames)):
        m_scale, m_dir = 1.0, None
        if 0 < i < len(pts) - 1:
            t_in, t_out = seg_t[i - 1], seg_t[i]
            bend = _vsub(t_out, t_in)
            b_proj = _vsub(bend, _vscale(t_cur, _vdot(bend, t_cur)))
            if _vlen(b_proj) > 1e-6:
                half_angle = 0.5 * math.acos(max(-1.0, min(1.0, _vdot(t_in, t_out))))
                m_scale = min(3.0, 1.0 / max(0.33, math.cos(half_angle)))
                m_dir = _vnorm(b_proj)
        outer_rings.append(_sweep_ring(mb, p, u, v, rad, segs, miter_scale=m_scale, miter_dir=m_dir))
        if hollow:
            inner_rings.append(_sweep_ring(mb, p, u, v, inner_r, segs, miter_scale=m_scale, miter_dir=m_dir))

    for i in range(len(pts) - 1):
        r0, r1 = outer_rings[i], outer_rings[i + 1]
        for k in range(segs):
            kn = (k + 1) % segs
            mb.add_face((r0[k], r0[kn], r1[kn], r1[k]))
        if hollow:
            ir0, ir1 = inner_rings[i], inner_rings[i + 1]
            for k in range(segs):
                kn = (k + 1) % segs
                mb.add_face((ir0[kn], ir0[k], ir1[k], ir1[kn]))

    if hollow:
        for k in range(segs):
            kn = (k + 1) % segs
            mb.add_face((outer_rings[0][kn], outer_rings[0][k], inner_rings[0][k], inner_rings[0][kn]))
            mb.add_face((outer_rings[-1][k], outer_rings[-1][kn], inner_rings[-1][kn], inner_rings[-1][k]))
    else:
        c0, c1 = mb.add_vert(pts[0]), mb.add_vert(pts[-1])
        for k in range(segs):
            kn = (k + 1) % segs
            mb.add_face((c0, outer_rings[0][kn], outer_rings[0][k]))
            mb.add_face((c1, outer_rings[-1][k], outer_rings[-1][kn]))

    if flanges:
        fl_r = rad * 1.48
        fl_len = max(0.02, rad * 0.35)
        for end_i, sgn in ((0, 1.0), (-1, -1.0)):
            t_dir = _vscale(frames[end_i][0], sgn)
            p_a = _vadd(pts[end_i], _vscale(t_dir, 0.002))
            p_b = _vadd(p_a, _vscale(t_dir, fl_len))
            if hollow:
                _, u, v = ortho_frame(t_dir)
                fo0 = _sweep_ring(mb, p_a, u, v, fl_r, segs)
                fo1 = _sweep_ring(mb, p_b, u, v, fl_r, segs)
                fi0 = _sweep_ring(mb, p_a, u, v, rad * 1.005, segs)
                fi1 = _sweep_ring(mb, p_b, u, v, rad * 1.005, segs)
                for k in range(segs):
                    kn = (k + 1) % segs
                    mb.add_face((fo0[k], fo0[kn], fo1[kn], fo1[k]))
                    mb.add_face((fi0[kn], fi0[k], fi1[k], fi1[kn]))
                    mb.add_face((fo0[kn], fo0[k], fi0[k], fi0[kn]))
                    mb.add_face((fo1[k], fo1[kn], fi1[kn], fi1[k]))
            else:
                mb.add_cylinder(p_a, p_b, fl_r, fl_r, segs=segs)

    total_len = sum(_vlen(_vsub(pts[i + 1], pts[i])) for i in range(len(pts) - 1))
    return mb.finalize("PIPE", path_points=len(pts), path_length=round(total_len, 6), hollow=hollow, flanges=flanges)


def _gear_outer_profile(teeth, module, pressure_deg):
    """Return 2D CCW involute-approximated spur gear outline points (6 per tooth)."""
    rp = 0.5 * module * teeth
    ra = rp + module
    rf = max(0.25 * rp, rp - 1.25 * module)
    pitch_ang = 2.0 * math.pi / teeth
    tan_a = math.tan(math.radians(pressure_deg))
    # Angular half-widths at root, pitch, tip using pressure angle slope
    half_pitch = 0.25 * pitch_ang
    half_tip = max(0.06 * pitch_ang, half_pitch - (ra - rp) * tan_a / max(rp, 1e-6))
    half_root = min(0.42 * pitch_ang, half_pitch + (rp - rf) * tan_a / max(rp, 1e-6))
    pts = []
    for k in range(teeth):
        base = k * pitch_ang
        offsets = (
            (base - half_root, rf),
            (base - half_pitch, rp),
            (base - half_tip, ra),
            (base + half_tip, ra),
            (base + half_pitch, rp),
            (base + half_root, rf),
        )
        for ang, r in offsets:
            pts.append((r * math.cos(ang), r * math.sin(ang)))
    return pts, rp, rf, ra


def _emit_annular_extrusion(mb, outer_pts, inner_r, z0, z1):
    """Watertight annular solid bridging 2D CCW ``outer_pts`` to inner circle ``inner_r``."""
    n = len(outer_pts)
    ob = [mb.add_vert((x, y, z0)) for x, y in outer_pts]
    ot = [mb.add_vert((x, y, z1)) for x, y in outer_pts]
    ib, it = [], []
    for x, y in outer_pts:
        ang = math.atan2(y, x)
        ix, iy = inner_r * math.cos(ang), inner_r * math.sin(ang)
        ib.append(mb.add_vert((ix, iy, z0)))
        it.append(mb.add_vert((ix, iy, z1)))
    for i in range(n):
        j = (i + 1) % n
        mb.add_face((ob[i], ob[j], ot[j], ot[i]))
        mb.add_face((ib[j], ib[i], it[i], it[j]))
        mb.add_face((ot[i], ot[j], it[j], it[i]))
        mb.add_face((ob[j], ob[i], ib[i], ib[j]))


def build_gear(params):
    """Build watertight spur gear with involute-approximated teeth, optional bore and spokes."""
    mb = MeshBuilder()
    teeth = int(params.get("teeth", 16))
    module = float(params.get("module", 0.05))
    thick = float(params.get("thickness", 0.1))
    bore_r = float(params.get("bore_radius", 0.1))
    pressure = float(params.get("pressure_angle_deg", 20.0))
    spokes = int(params.get("spokes", 0))
    hz = 0.5 * thick

    outer_pts, rp, rf, ra = _gear_outer_profile(teeth, module, pressure)
    r_bore = min(bore_r, 0.72 * rf)

    if spokes > 0 and r_bore < 0.62 * rf:
        rim_in = max(r_bore + 0.08 * rf, 0.74 * rf)
        hub_out = max(r_bore * 1.45, 0.24 * rf)
        hub_out = min(hub_out, rim_in - 0.05 * rf)
        _emit_annular_extrusion(mb, outer_pts, rim_in, -hz, hz)
        # Central hub
        hub_segs = max(16, spokes * 4)
        hub_outer = [(hub_out * math.cos(2.0 * math.pi * i / hub_segs),
                      hub_out * math.sin(2.0 * math.pi * i / hub_segs)) for i in range(hub_segs)]
        if r_bore > 1e-5:
            _emit_annular_extrusion(mb, hub_outer, r_bore, -hz, hz)
        else:
            mb.add_extruded_poly_2d(hub_outer, -hz, hz, plane="XY")
        # Radial spokes
        sw = max(0.015, min(0.22 * rf, 0.35 * (2.0 * math.pi * hub_out / max(spokes, 1))))
        sp_hz = hz * 0.78
        for s in range(spokes):
            ang = 2.0 * math.pi * s / spokes
            ca, sa = math.cos(ang), math.sin(ang)
            tx, ty = -sa * 0.5 * sw, ca * 0.5 * sw
            r0, r1 = hub_out * 0.92, rim_in * 1.03
            quad = [
                (r0 * ca - tx, r0 * sa - ty), (r1 * ca - tx, r1 * sa - ty),
                (r1 * ca + tx, r1 * sa + ty), (r0 * ca + tx, r0 * sa + ty),
            ]
            mb.add_extruded_poly_2d(quad, -sp_hz, sp_hz, plane="XY")
    elif r_bore > 1e-5:
        _emit_annular_extrusion(mb, outer_pts, r_bore, -hz, hz)
    else:
        c_bot = mb.add_vert((0.0, 0.0, -hz))
        c_top = mb.add_vert((0.0, 0.0, hz))
        ob = [mb.add_vert((x, y, -hz)) for x, y in outer_pts]
        ot = [mb.add_vert((x, y, hz)) for x, y in outer_pts]
        n = len(outer_pts)
        for i in range(n):
            j = (i + 1) % n
            mb.add_face((ob[i], ob[j], ot[j], ot[i]))
            mb.add_face((c_bot, ob[j], ob[i]))
            mb.add_face((c_top, ot[i], ot[j]))

    return mb.finalize("GEAR", teeth=teeth, pitch_radius=round(rp, 6), outer_radius=round(ra, 6), spokes=spokes)


def _sample_path_arc(pts, count):
    """Sample ``count`` evenly spaced (position, tangent) stations along polyline ``pts``."""
    seg_lens = [_vlen(_vsub(pts[i + 1], pts[i])) for i in range(len(pts) - 1)]
    total = sum(seg_lens)
    if total <= 1e-9 or count <= 1:
        t = _vnorm(_vsub(pts[-1], pts[0])) if len(pts) >= 2 else (1.0, 0.0, 0.0)
        return [(pts[0], t)] * max(1, count)
    out = []
    for k in range(count):
        target = total * (k / float(count - 1))
        acc = 0.0
        for i, sl in enumerate(seg_lens):
            if acc + sl >= target or i == len(seg_lens) - 1:
                u = max(0.0, min(1.0, (target - acc) / max(sl, 1e-12)))
                pos = _vadd(pts[i], _vscale(_vsub(pts[i + 1], pts[i]), u))
                tan = _vnorm(_vsub(pts[i + 1], pts[i]))
                out.append((pos, tan))
                break
            acc += sl
    return out


def _add_chain_link(mb, center, t_dir, u_dir, v_dir, length, width, wire_r, segs):
    """Emit one watertight stadium-torus chain link centered at ``center``."""
    arc_r = max(wire_r * 1.15, 0.5 * width - wire_r)
    straight = max(0.0, length - 2.0 * (arc_r + wire_r))
    half_s = 0.5 * straight
    arc_steps = max(4, segs // 2)
    # Build closed loop of (center_pt, tangent_2d) in local (T, U) plane
    loop_pts = []
    step_cnt = arc_steps + 1 if half_s > 1e-9 else arc_steps
    for k in range(step_cnt):
        ang = -0.5 * math.pi + math.pi * (k / float(arc_steps))
        loop_pts.append((half_s + arc_r * math.cos(ang), arc_r * math.sin(ang)))
    for k in range(step_cnt):
        ang = 0.5 * math.pi + math.pi * (k / float(arc_steps))
        loop_pts.append((-half_s + arc_r * math.cos(ang), arc_r * math.sin(ang)))

    m = len(loop_pts)
    rings = []
    for i in range(m):
        p_prev, p_cur, p_next = loop_pts[(i - 1) % m], loop_pts[i], loop_pts[(i + 1) % m]
        tx, ty = p_next[0] - p_prev[0], p_next[1] - p_prev[1]
        tl = math.hypot(tx, ty) or 1.0
        nx, ny = ty / tl, -tx / tl  # Outward in (T, U) plane
        c3 = _vadd(center, _vadd(_vscale(t_dir, p_cur[0]), _vscale(u_dir, p_cur[1])))
        n3 = _vnorm(_vadd(_vscale(t_dir, nx), _vscale(u_dir, ny)))
        ring = []
        for s in range(segs):
            ph = 2.0 * math.pi * s / segs
            d = _vadd(_vscale(n3, math.cos(ph)), _vscale(v_dir, math.sin(ph)))
            ring.append(mb.add_vert(_vadd(c3, _vscale(d, wire_r))))
        rings.append(ring)

    for i in range(m):
        r0, r1 = rings[i], rings[(i + 1) % m]
        for s in range(segs):
            sn = (s + 1) % segs
            mb.add_face((r0[s], r1[s], r1[sn], r0[sn]))


def build_chain(params):
    """Build interlocked alternating 90-deg watertight chain links straight or along 3D path."""
    mb = MeshBuilder()
    links = int(params.get("links", 10))
    length = float(params.get("link_length", 0.12))
    width = float(params.get("link_width", 0.06))
    wire_r = float(params.get("wire_radius", 0.012))
    segs = max(6, int(params.get("segments", 10)))
    raw_path = params.get("path")
    pitch = max(wire_r * 2.5, length - 4.1 * wire_r)

    if raw_path:
        pts = _dedup_polyline(raw_path)
        stations = _sample_path_arc(pts, links) if len(pts) >= 2 else [((i * pitch, 0.0, 0.0), (1.0, 0.0, 0.0)) for i in range(links)]
    else:
        stations = [((i * pitch, 0.0, 0.0), (1.0, 0.0, 0.0)) for i in range(links)]

    _, u_prev, _ = ortho_frame(stations[0][1])
    for i, (pos, tan) in enumerate(stations):
        u_proj = _vsub(u_prev, _vscale(tan, _vdot(u_prev, tan)))
        u = _vnorm(u_proj) if _vlen(u_proj) > 1e-6 else ortho_frame(tan)[1]
        v = _vnorm(_vcross(tan, u))
        u_prev = u
        if i % 2 == 1:
            u, v = v, _vscale(u, -1.0)
        _add_chain_link(mb, pos, tan, u, v, length, width, wire_r, segs)

    return mb.finalize("CHAIN", links=links, pitch=round(pitch, 6), has_path=bool(raw_path))


def _add_oriented_bar(mb, p0, p1, width, height, z_bot):
    """Emit a watertight rectangular prism between horizontal 2D/3D endpoints ``p0`` and ``p1``."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    ln = math.hypot(dx, dy)
    if ln <= 1e-6 or width <= 1e-6 or height <= 1e-6:
        return
    nx, ny = (-dy / ln) * 0.5 * width, (dx / ln) * 0.5 * width
    z0, z1 = p0[2] + z_bot, p1[2] + z_bot
    b4 = [(p0[0] - nx, p0[1] - ny, z0), (p1[0] - nx, p1[1] - ny, z1),
          (p1[0] + nx, p1[1] + ny, z1), (p0[0] + nx, p0[1] + ny, z0)]
    t4 = [(p[0], p[1], p[2] + height) for p in b4]
    mb.add_hex(b4, t4)


def build_fence(params):
    """Build watertight fence with posts, rails, and pickets along a length or polyline."""
    mb = MeshBuilder()
    raw_pts = params.get("points")
    length = float(params.get("length", 6.0))
    height = float(params.get("height", 1.2))
    spacing = float(params.get("post_spacing", 2.0))
    post_w = float(params.get("post_width", 0.1))
    rails = int(params.get("rails", 2))
    pickets = int(params.get("pickets_per_bay", 6))

    poly = _dedup_polyline(raw_pts) if raw_pts else [(0.0, 0.0, 0.0), (length, 0.0, 0.0)]
    if len(poly) < 2:
        poly = [(0.0, 0.0, 0.0), (length, 0.0, 0.0)]

    post_pts = [poly[0]]
    total_len = 0.0
    for i in range(len(poly) - 1):
        a, b = poly[i], poly[i + 1]
        sl = _vlen(_vsub(b, a))
        total_len += sl
        n_bays = max(1, int(math.ceil(sl / max(spacing, 0.1))))
        for k in range(1, n_bays + 1):
            t = k / float(n_bays)
            post_pts.append(_vadd(a, _vscale(_vsub(b, a), t)))

    hpw = 0.5 * post_w
    for p in post_pts:
        mb.add_box(p[0] - hpw, p[1] - hpw, p[2], p[0] + hpw, p[1] + hpw, p[2] + height)

    rail_w, rail_h = max(0.02, post_w * 0.45), max(0.025, post_w * 0.65)
    for bi in range(len(post_pts) - 1):
        p0, p1 = post_pts[bi], post_pts[bi + 1]
        for r in range(rails):
            frac = 0.5 if rails == 1 else (0.2 + 0.62 * (r / float(rails - 1)))
            _add_oriented_bar(mb, p0, p1, rail_w, rail_h, frac * height - 0.5 * rail_h)
        if pickets > 0:
            bay_len = _vlen(_vsub(p1, p0))
            pk_w = min(post_w * 0.65, max(0.02, bay_len / (pickets * 2.1)))
            pk_d = max(0.015, post_w * 0.28)
            dx, dy = p1[0] - p0[0], p1[1] - p0[1]
            ln = math.hypot(dx, dy) or 1.0
            tx, ty = dx / ln, dy / ln
            nx, ny = -ty, tx
            for pk in range(1, pickets + 1):
                u = pk / float(pickets + 1)
                c = _vadd(p0, _vscale(_vsub(p1, p0), u))
                px0 = (c[0] - tx * 0.5 * pk_w + nx * 0.5 * rail_w, c[1] - ty * 0.5 * pk_w + ny * 0.5 * rail_w, c[2])
                px1 = (c[0] + tx * 0.5 * pk_w + nx * 0.5 * rail_w, c[1] + ty * 0.5 * pk_w + ny * 0.5 * rail_w, c[2])
                _add_oriented_bar(mb, px0, px1, pk_d, height * 0.94, height * 0.04)

    return mb.finalize("FENCE", total_length=round(total_len, 6), post_count=len(post_pts), bay_count=len(post_pts) - 1)
