# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python architectural procedural kit builders (NO_NUMPY_OK): STAIRS, ARCH, WALL, WINDOW, DOOR, ROOF."""

import math


def _vsub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def _vadd(a, b): return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def _vscale(a, s): return (a[0] * s, a[1] * s, a[2] * s)
def _vdot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _vcross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _vlen(a): return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def _vnorm(a):
    ln = _vlen(a)
    return (a[0] / ln, a[1] / ln, a[2] / ln) if ln > 1e-12 else (0.0, 0.0, 1.0)


def ortho_frame(tangent):
    """Return unit (T, U, V) right-handed frame for 3D direction ``tangent``."""
    t = _vnorm(tangent)
    ref = (0.0, 0.0, 1.0) if abs(t[2]) < 0.9 else (1.0, 0.0, 0.0)
    u = _vnorm(_vcross(ref, t))
    return t, u, _vnorm(_vcross(t, u))


def check_mesh_watertight(verts, faces):
    """Return (is_watertight, boundary_edges, non_manifold_edges, signed_volume)."""
    directed, undirected, vol6 = {}, {}, 0.0
    for f in faces:
        n = len(f)
        if n < 3:
            return False, 0, 1, 0.0
        p0 = verts[f[0]]
        for k in range(1, n - 1):
            vol6 += _vdot(p0, _vcross(verts[f[k]], verts[f[k + 1]]))
        for k in range(n):
            a, b = f[k], f[(k + 1) % n]
            directed[(a, b)] = directed.get((a, b), 0) + 1
            ek = (a, b) if a < b else (b, a)
            undirected[ek] = undirected.get(ek, 0) + 1
    boundary = sum(1 for c in undirected.values() if c == 1)
    non_man = sum(1 for c in undirected.values() if c > 2)
    bad_dir = sum(1 for (a, b), c in directed.items() if c != 1 or directed.get((b, a), 0) != 1)
    return (bool(faces) and boundary == 0 and non_man == 0 and bad_dir == 0), boundary, non_man, vol6 / 6.0


def _box_uv(pts):
    if len(pts) < 3:
        return [(0.0, 0.0)] * len(pts)
    n = _vcross(_vsub(pts[1], pts[0]), _vsub(pts[2], pts[0]))
    ax, ay, az = abs(n[0]), abs(n[1]), abs(n[2])
    if az >= ax and az >= ay:
        return [(p[0], p[1]) for p in pts]
    return [(p[0], p[2]) for p in pts] if ay >= ax else [(p[1], p[2]) for p in pts]


def _triangulate_2d(pts):
    """Ear-clipping triangulation for any simple CCW 2D polygon."""
    idx, tris, guard = list(range(len(pts))), [], len(pts) * len(pts) + 16
    while len(idx) > 3 and guard > 0:
        guard -= 1
        clipped, m = False, len(idx)
        for k in range(m):
            ia, ib, ic = idx[(k - 1) % m], idx[k], idx[(k + 1) % m]
            a, b, c = pts[ia], pts[ib], pts[ic]
            if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) <= 1e-10:
                continue
            if any(j not in (ia, ib, ic)
                   and (b[0] - a[0]) * (pts[j][1] - a[1]) - (b[1] - a[1]) * (pts[j][0] - a[0]) >= -1e-10
                   and (c[0] - b[0]) * (pts[j][1] - b[1]) - (c[1] - b[1]) * (pts[j][0] - b[0]) >= -1e-10
                   and (a[0] - c[0]) * (pts[j][1] - c[1]) - (a[1] - c[1]) * (pts[j][0] - c[0]) >= -1e-10
                   for j in idx):
                continue
            tris.append((ia, ib, ic))
            idx.pop(k)
            clipped = True
            break
        if not clipped:
            break
    if len(idx) == 3:
        tris.append((idx[0], idx[1], idx[2]))
    return tris


class MeshBuilder:
    """Lightweight pure-Python manifold mesh accumulator with auto-UVs and bounds."""

    def __init__(self):
        self.verts, self.faces, self.uvs = [], [], []

    def add_vert(self, p):
        idx = len(self.verts)
        self.verts.append((float(p[0]), float(p[1]), float(p[2])))
        return idx

    def add_face(self, idxs, face_uv=None):
        tup = tuple(int(i) for i in idxs)
        if len(tup) < 3 or len(set(tup)) != len(tup):
            return
        self.faces.append(tup)
        if face_uv is not None and len(face_uv) == len(tup):
            self.uvs.append([(float(u), float(v)) for u, v in face_uv])
        else:
            self.uvs.append(_box_uv([self.verts[i] for i in tup]))

    def add_box(self, x0, y0, z0, x1, y1, z1):
        if x0 > x1: x0, x1 = x1, x0
        if y0 > y1: y0, y1 = y1, y0
        if z0 > z1: z0, z1 = z1, z0
        if (x1 - x0) <= 1e-7 or (y1 - y0) <= 1e-7 or (z1 - z0) <= 1e-7:
            return
        v = [self.add_vert(p) for p in (
            (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
            (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
        )]
        for f in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (3, 0, 4, 7)):
            self.add_face((v[f[0]], v[f[1]], v[f[2]], v[f[3]]))

    def add_hex(self, bot4, top4):
        b = [self.add_vert(p) for p in bot4]
        t = [self.add_vert(p) for p in top4]
        if _vdot(_vcross(_vsub(bot4[1], bot4[0]), _vsub(bot4[2], bot4[0])), _vsub(top4[0], bot4[0])) < 0.0:
            b, t = t, b
        self.add_face((b[0], b[3], b[2], b[1]))
        self.add_face((t[0], t[1], t[2], t[3]))
        for i in range(4):
            j = (i + 1) % 4
            self.add_face((b[i], b[j], t[j], t[i]))

    def add_extruded_poly_2d(self, poly_2d, d0, d1, plane="XZ"):
        pts, n = list(poly_2d), len(poly_2d)
        if n < 3 or abs(d1 - d0) <= 1e-7:
            return
        if d0 > d1: d0, d1 = d1, d0
        area = 0.5 * sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
        if abs(area) <= 1e-10:
            return
        if area < 0.0: pts.reverse()
        tris, flip = _triangulate_2d(pts), (plane == "XZ")
        mk = (lambda u, v, d: (u, d, v)) if plane == "XZ" else ((lambda u, v, d: (d, u, v)) if plane == "YZ" else (lambda u, v, d: (u, v, d)))
        lo = [self.add_vert(mk(u, v, d0)) for u, v in pts]
        hi = [self.add_vert(mk(u, v, d1)) for u, v in pts]
        for a, b, c in tris:
            self.add_face((lo[a], lo[b], lo[c]) if flip else (lo[a], lo[c], lo[b]))
            self.add_face((hi[a], hi[c], hi[b]) if flip else (hi[a], hi[b], hi[c]))
        for i in range(n):
            j = (i + 1) % n
            self.add_face((lo[j], lo[i], hi[i], hi[j]) if flip else (lo[i], lo[j], hi[j], hi[i]))

    def add_cylinder(self, p0, p1, r0, r1=None, segs=12):
        r1, axis = (r0 if r1 is None else r1), _vsub(p1, p0)
        if _vlen(axis) <= 1e-7 or (r0 <= 1e-7 and r1 <= 1e-7):
            return
        _, u, v = ortho_frame(axis)
        segs = max(3, int(segs))
        dirs = [_vadd(_vscale(u, math.cos(2.0 * math.pi * i / segs)), _vscale(v, math.sin(2.0 * math.pi * i / segs))) for i in range(segs)]
        ring0 = [self.add_vert(_vadd(p0, _vscale(d, max(r0, 1e-6)))) for d in dirs]
        ring1 = [self.add_vert(_vadd(p1, _vscale(d, max(r1, 1e-6)))) for d in dirs]
        c0, c1 = self.add_vert(p0), self.add_vert(p1)
        for i in range(segs):
            j = (i + 1) % segs
            self.add_face((ring0[i], ring0[j], ring1[j], ring1[i]))
            self.add_face((c0, ring0[j], ring0[i]))
            self.add_face((c1, ring1[i], ring1[j]))

    def finalize(self, generator, **extra):
        bmin = [min(p[i] for p in self.verts) for i in range(3)] if self.verts else [0.0, 0.0, 0.0]
        bmax = [max(p[i] for p in self.verts) for i in range(3)] if self.verts else [0.0, 0.0, 0.0]
        wt, bnd, nm, vol = check_mesh_watertight(self.verts, self.faces)
        meta = {
            "generator": generator, "vertex_count": len(self.verts), "face_count": len(self.faces),
            "bounds_min": [round(x, 6) for x in bmin], "bounds_max": [round(x, 6) for x in bmax],
            "dimensions": [round(bmax[i] - bmin[i], 6) for i in range(3)],
            "watertight": wt, "boundary_edges": bnd, "non_manifold_edges": nm, "signed_volume": round(vol, 6), **extra,
        }
        return self.verts, self.faces, self.uvs, meta


def _add_straight_flight(mb, steps, rise, run, width, ox, oy, oz, axis="Y", stringer=True, railing=False):
    hw = 0.5 * width
    poly = [(0.0, 0.0), (steps * run, 0.0)]
    for i in range(steps, 0, -1):
        poly.extend([(i * run, i * rise), ((i - 1) * run, i * rise)])
    if axis == "Y":
        mb.add_extruded_poly_2d([(oy + y, oz + z) for y, z in poly], ox - hw, ox + hw, plane="YZ")
    else:
        mb.add_extruded_poly_2d([(ox + x, oz + z) for x, z in poly], oy - hw, oy + hw, plane="XZ")
    sw, sh, rail_h = max(0.03, min(0.12, width * 0.08)), max(rise * 1.1, 0.14), 0.92
    for side in (-1.0, 1.0):
        if stringer:
            off = side * (hw + 0.5 * sw)
            p0 = (ox + off, oy, oz) if axis == "Y" else (ox, oy + off, oz)
            p1 = (ox + off, oy + steps * run, oz + steps * rise) if axis == "Y" else (ox + steps * run, oy + off, oz + steps * rise)
            dx, dy = (0.5 * sw, 0.0) if axis == "Y" else (0.0, 0.5 * sw)
            b4 = [(p0[0] - dx, p0[1] - dy, p0[2]), (p0[0] + dx, p0[1] + dy, p0[2]),
                  (p1[0] + dx, p1[1] + dy, p1[2]), (p1[0] - dx, p1[1] - dy, p1[2])]
            mb.add_hex(b4, [(p[0], p[1], p[2] + sh) for p in b4])
        if railing:
            off = side * (hw - 0.04)
            for pi in sorted({0, steps // 2, steps}):
                px, py, pz = (ox + off, oy + pi * run, oz + pi * rise) if axis == "Y" else (ox + pi * run, oy + off, oz + pi * rise)
                mb.add_box(px - 0.025, py - 0.025, pz, px + 0.025, py + 0.025, pz + rail_h)
            r0 = (ox + off, oy, oz + rail_h) if axis == "Y" else (ox, oy + off, oz + rail_h)
            r1 = (ox + off, oy + steps * run, oz + steps * rise + rail_h) if axis == "Y" else (ox + steps * run, oy + off, oz + steps * rise + rail_h)
            mb.add_cylinder(r0, r1, 0.028, 0.028, segs=8)


def build_stairs(params):
    """Build STRAIGHT, SPIRAL, or L_SHAPED watertight stairs."""
    mb = MeshBuilder()
    style = str(params.get("style", "STRAIGHT")).upper()
    steps, rise, run = int(params.get("steps", 12)), float(params.get("rise", 0.18)), float(params.get("run", 0.28))
    width, inner_r, turns = float(params.get("width", 1.2)), float(params.get("inner_radius", 0.3)), float(params.get("turns", 1.0))
    stringer, railing = bool(params.get("stringer", True)), bool(params.get("railing", False))
    if style == "STRAIGHT":
        _add_straight_flight(mb, steps, rise, run, width, 0.0, 0.0, 0.0, "Y", stringer, railing)
    elif style == "L_SHAPED":
        n1, n2 = max(1, steps // 2), max(1, steps - max(1, steps // 2))
        _add_straight_flight(mb, n1, rise, run, width, 0.0, 0.0, 0.0, "Y", stringer, railing)
        mb.add_box(-0.5 * width, n1 * run, 0.0, 0.5 * width, n1 * run + width, n1 * rise)
        _add_straight_flight(mb, n2, rise, run, width, 0.5 * width, n1 * run + 0.5 * width, n1 * rise, "X", stringer, railing)
    else:  # SPIRAL
        outer_r, total_h, rail_pts = inner_r + width, steps * rise, []
        mb.add_cylinder((0.0, 0.0, 0.0), (0.0, 0.0, total_h + (0.95 if railing else 0.12)), inner_r, inner_r, segs=16)
        for i in range(steps):
            a0, a1 = 2.0 * math.pi * turns * (i / float(steps)), 2.0 * math.pi * turns * ((i + 1) / float(steps))
            z0, z1 = i * rise, (i + 1) * rise
            c0, s0, c1, s1 = math.cos(a0), math.sin(a0), math.cos(a1), math.sin(a1)
            b4 = [(inner_r * c0, inner_r * s0, z0), (outer_r * c0, outer_r * s0, z0),
                  (outer_r * c1, outer_r * s1, z0), (inner_r * c1, inner_r * s1, z0)]
            mb.add_hex(b4, [(p[0], p[1], z1) for p in b4])
            if railing:
                am = 0.5 * (a0 + a1)
                rp = ((outer_r - 0.04) * math.cos(am), (outer_r - 0.04) * math.sin(am), z1)
                mb.add_cylinder(rp, (rp[0], rp[1], rp[2] + 0.92), 0.022, 0.022, segs=6)
                rail_pts.append((rp[0], rp[1], rp[2] + 0.92))
        for k in range(len(rail_pts) - 1):
            mb.add_cylinder(rail_pts[k], rail_pts[k + 1], 0.026, 0.026, segs=8)
    return mb.finalize("STAIRS", style=style, steps=steps, total_height=round(steps * rise, 6))


def _arch_intrados_point(style, width, spring_h, t):
    hw = 0.5 * width
    if style == "SEMICIRCLE":
        ang = math.pi * (1.0 - t)
        return hw * math.cos(ang), spring_h + hw * math.sin(ang)
    if style == "SEGMENTAL":
        h = 0.25 * width
        r = (h * h + hw * hw) / (2.0 * h)
        a_span = math.asin(min(1.0, hw / r))
        ang = 0.5 * math.pi + a_span * (1.0 - 2.0 * t)
        return r * math.cos(ang), (spring_h + h - r) + r * math.sin(ang)
    if style == "POINTED":
        if t <= 0.5:
            ang = math.pi - (2.0 * t) * math.acos(0.5)
            return hw + width * math.cos(ang), spring_h + width * math.sin(ang)
        ang = math.acos(0.5) * (1.0 - 2.0 * (t - 0.5))
        return -hw + width * math.cos(ang), spring_h + width * math.sin(ang)
    ang = math.pi * (1.0 - t)
    return hw * math.cos(ang), spring_h + width * (0.34 * (math.sin(ang) ** 0.72) + 0.06 * (1.0 - abs(2.0 * t - 1.0)))


def build_arch(params):
    """Build SEMICIRCLE, POINTED, SEGMENTAL, or TUDOR arch with voussoirs and optional keystone."""
    mb = MeshBuilder()
    style = str(params.get("style", "SEMICIRCLE")).upper()
    width, spring_h = float(params.get("width", 2.0)), float(params.get("spring_height", 1.5))
    depth, thick = float(params.get("depth", 0.5)), float(params.get("thickness", 0.3))
    voussoirs, keystone = int(params.get("voussoirs", 11)), bool(params.get("keystone", True))
    hw, hd = 0.5 * width, 0.5 * depth
    if spring_h > 1e-4:
        mb.add_box(-hw - thick, -hd, 0.0, -hw, hd, spring_h)
        mb.add_box(hw, -hd, 0.0, hw + thick, hd, spring_h)
    pts = [_arch_intrados_point(style, width, spring_h, i / float(voussoirs)) for i in range(voussoirs + 1)]
    norms = []
    for i in range(voussoirs + 1):
        tx = pts[min(voussoirs, i + 1)][0] - pts[max(0, i - 1)][0]
        tz = pts[min(voussoirs, i + 1)][1] - pts[max(0, i - 1)][1]
        ln = math.hypot(tx, tz) or 1.0
        norms.append((-tz / ln, tx / ln))
    mid = voussoirs // 2
    for i in range(voussoirs):
        is_key = keystone and (i == mid)
        t_eff, d_eff = thick * (1.28 if is_key else 1.0), hd * (1.14 if is_key else 1.0)
        p0, p1, n0, n1 = pts[i], pts[i + 1], norms[i], norms[i + 1]
        mb.add_extruded_poly_2d([p0, p1, (p1[0] + n1[0] * t_eff, p1[1] + n1[1] * t_eff),
                                 (p0[0] + n0[0] * t_eff, p0[1] + n0[1] * t_eff)], -d_eff, d_eff, plane="XZ")
    return mb.finalize("ARCH", style=style, voussoirs=voussoirs, keystone=keystone)


def build_wall(params):
    """Build watertight wall with rectangular/arched through-openings and optional crenellations."""
    mb = MeshBuilder()
    length, height, thick = float(params.get("length", 6.0)), float(params.get("height", 3.0)), float(params.get("thickness", 0.3))
    cren, ht = params.get("crenellations"), 0.5 * thick
    norm_ops, xs, zs = [], {0.0, length}, {0.0, height}
    for op in params.get("openings") or ():
        x0 = max(0.0, min(length, float(op["x"]) - 0.5 * float(op["width"])))
        x1 = max(0.0, min(length, float(op["x"]) + 0.5 * float(op["width"])))
        z0 = max(0.0, min(height, float(op.get("z", 0.0))))
        z1 = max(0.0, min(height, z0 + float(op["height"])))
        ah = max(0.0, min(float(op.get("arch_height", 0.0)), z1 - z0))
        if x1 - x0 > 1e-4 and z1 - z0 > 1e-4:
            norm_ops.append((x0, x1, z0, z1, ah))
            xs.update((x0, x1))
            zs.update((z0, z1))
            if ah > 1e-4:
                zs.add(z1 - ah)
    sx, sz, emitted = sorted(xs), sorted(zs), set()
    for ix in range(len(sx) - 1):
        cx0, cx1 = sx[ix], sx[ix + 1]
        if cx1 - cx0 <= 1e-5: continue
        mx = 0.5 * (cx0 + cx1)
        for iz in range(len(sz) - 1):
            cz0, cz1 = sz[iz], sz[iz + 1]
            if cz1 - cz0 <= 1e-5: continue
            mz, arch_hit, blocked = 0.5 * (cz0 + cz1), None, False
            for ox0, ox1, oz0, oz1, ah in norm_ops:
                if ox0 <= mx <= ox1 and oz0 <= mz <= oz1:
                    if ah > 1e-4 and mz >= oz1 - ah: arch_hit = (ox0, ox1, oz1 - ah, oz1)
                    else: blocked = True
                    break
            if blocked: continue
            if arch_hit is not None:
                ax0, ax1, az0, az1 = arch_hit
                if (ax0, ax1, az1) in emitted: continue
                emitted.add((ax0, ax1, az1))
                acx, rx, rz, segs = 0.5 * (ax0 + ax1), 0.5 * (ax1 - ax0), az1 - az0, 8
                la = [(acx - rx * math.cos(0.5 * math.pi * k / segs), az0 + rz * math.sin(0.5 * math.pi * k / segs)) for k in range(segs + 1)]
                ra = [(acx + rx * math.cos(0.5 * math.pi * k / segs), az0 + rz * math.sin(0.5 * math.pi * k / segs)) for k in range(segs + 1)]
                mb.add_extruded_poly_2d([(ax0, az1)] + la, -ht, ht, plane="XZ")
                mb.add_extruded_poly_2d([(ax1, az1)] + list(reversed(ra)), -ht, ht, plane="XZ")
            else:
                mb.add_box(cx0, -ht, cz0, cx1, ht, cz1)
    if cren:
        cnt = max(1, int(cren.get("count", 4)))
        mw, mh = min(float(cren.get("width", 0.5)), length / cnt), float(cren.get("height", 0.45))
        step = (length - mw) / max(1, cnt - 1) if cnt > 1 else 0.0
        for i in range(cnt):
            x0 = i * step if cnt > 1 else 0.5 * (length - mw)
            mb.add_box(x0, -ht, height, x0 + mw, ht, height + mh)
    return mb.finalize("WALL", opening_count=len(norm_ops), has_crenellations=bool(cren))


def build_window(params):
    """Build architectural window with frame, mullions, glass pane, and optional sill."""
    mb = MeshBuilder()
    w, h, d = float(params.get("width", 1.2)), float(params.get("height", 1.5)), float(params.get("depth", 0.15))
    fw, mx, my = float(params.get("frame_width", 0.06)), int(params.get("mullions_x", 1)), int(params.get("mullions_y", 1))
    sill, hw, hd = bool(params.get("sill", True)), 0.5 * w, 0.5 * d
    mb.add_box(-hw, -hd, 0.0, -hw + fw, hd, h); mb.add_box(hw - fw, -hd, 0.0, hw, hd, h)
    mb.add_box(-hw + fw, -hd, 0.0, hw - fw, hd, fw); mb.add_box(-hw + fw, -hd, h - fw, hw - fw, hd, h)
    gd, mw, md = max(0.008, d * 0.1), max(0.015, fw * 0.48), d * 0.65
    mb.add_box(-hw + fw, -0.5 * gd, fw, hw - fw, 0.5 * gd, h - fw)
    for i in range(1, mx + 1):
        cx = -hw + fw + (w - 2.0 * fw) * (i / float(mx + 1))
        mb.add_box(cx - 0.5 * mw, -0.5 * md, fw, cx + 0.5 * mw, 0.5 * md, h - fw)
    for j in range(1, my + 1):
        cz = fw + (h - 2.0 * fw) * (j / float(my + 1))
        mb.add_box(-hw + fw, -0.5 * md, cz - 0.5 * mw, hw - fw, 0.5 * md, cz + 0.5 * mw)
    if sill:
        mb.add_box(-hw - fw * 0.8, -hd - d * 0.4, -max(0.03, fw * 0.75), hw + fw * 0.8, hd + d * 0.4, 0.0)
    return mb.finalize("WINDOW", mullions_x=mx, mullions_y=my, sill=sill)


def build_door(params):
    """Build architectural door with frame, leaf, decorative panels, and lever handle."""
    mb = MeshBuilder()
    w, h, d = float(params.get("width", 0.9)), float(params.get("height", 2.1)), float(params.get("depth", 0.12))
    fw, panels = float(params.get("frame_width", 0.07)), int(params.get("panels", 4))
    side, hw, hd = str(params.get("handle_side", "RIGHT")).upper(), 0.5 * w, 0.5 * d
    mb.add_box(-hw, -hd, 0.0, -hw + fw, hd, h); mb.add_box(hw - fw, -hd, 0.0, hw, hd, h)
    mb.add_box(-hw + fw, -hd, h - fw, hw - fw, hd, h)
    ld = max(0.025, d * 0.45)
    mb.add_box(-hw + fw, -0.5 * ld, 0.0, hw - fw, 0.5 * ld, h - fw)
    leaf_w, leaf_h = w - 2.0 * fw, h - fw
    if panels > 0 and leaf_w > 0.16 and leaf_h > 0.4:
        cols = 2 if panels >= 4 else 1
        rows = max(1, math.ceil(panels / float(cols)))
        mx, mz, pt, idx = leaf_w * 0.12, leaf_h * 0.08, ld * 0.22, 0
        pw, ph = (leaf_w - mx * (cols + 1)) / cols, (leaf_h - mz * (rows + 1)) / rows
        for r in range(rows):
            for c in range(cols):
                if idx >= panels: break
                px0, pz0 = (-hw + fw) + mx + c * (pw + mx), mz + r * (ph + mz)
                mb.add_box(px0, 0.5 * ld, pz0, px0 + pw, 0.5 * ld + pt, pz0 + ph)
                mb.add_box(px0, -0.5 * ld - pt, pz0, px0 + pw, -0.5 * ld, pz0 + ph)
                idx += 1
    hx, hz = (hw - fw - 0.07) if side == "RIGHT" else (-hw + fw + 0.07), min(1.0, 0.48 * h)
    dx = -1.0 if side == "RIGHT" else 1.0
    for sy in (-1.0, 1.0):
        y0, y1 = sy * 0.5 * ld, sy * (0.5 * ld + 0.05)
        mb.add_cylinder((hx, y0, hz), (hx, y1, hz), 0.022, 0.022, segs=8)
        mb.add_cylinder((hx, y1, hz), (hx + dx * 0.11, y1, hz), 0.011, 0.011, segs=8)
    return mb.finalize("DOOR", panels=panels, handle_side=side)


def build_roof(params):
    """Build GABLE, HIP, SHED, CONE, or PYRAMID watertight roof."""
    mb = MeshBuilder()
    style = str(params.get("style", "GABLE")).upper()
    ov = float(params.get("overhang", 0.4))
    w, d = float(params.get("width", 6.0)) + 2.0 * ov, float(params.get("depth", 8.0)) + 2.0 * ov
    h, t, hw, hd = float(params.get("height", 2.5)), float(params.get("thickness", 0.15)), 0.5 * w, 0.5 * d
    if style == "GABLE":
        mb.add_extruded_poly_2d([(-hw, 0.0), (0.0, h), (hw, 0.0), (hw, t), (0.0, h + t), (-hw, t)], -hd, hd, plane="XZ")
    elif style == "SHED":
        mb.add_extruded_poly_2d([(-hd, 0.0), (hd, h), (hd, h + t), (-hd, t)], -hw, hw, plane="YZ")
    elif style in ("HIP", "PYRAMID"):
        b = [mb.add_vert(p) for p in ((-hw, -hd, 0.0), (hw, -hd, 0.0), (hw, hd, 0.0), (-hw, hd, 0.0))]
        e = [mb.add_vert(p) for p in ((-hw, -hd, t), (hw, -hd, t), (hw, hd, t), (-hw, hd, t))]
        mb.add_face((b[0], b[3], b[2], b[1]))
        for i in range(4):
            j = (i + 1) % 4
            mb.add_face((b[i], b[j], e[j], e[i]))
        r_hd = max(0.0, hd - hw) if (style == "HIP" and d >= w) else 0.0
        r_hw = max(0.0, hw - hd) if (style == "HIP" and w > d) else 0.0
        if r_hd > 1e-4:
            r0, r1 = mb.add_vert((0.0, -r_hd, h + t)), mb.add_vert((0.0, r_hd, h + t))
            for f in ((e[0], e[1], r0), (e[1], e[2], r1, r0), (e[2], e[3], r1), (e[3], e[0], r0, r1)):
                mb.add_face(f)
        elif r_hw > 1e-4:
            r0, r1 = mb.add_vert((-r_hw, 0.0, h + t)), mb.add_vert((r_hw, 0.0, h + t))
            for f in ((e[0], e[1], r1, r0), (e[1], e[2], r1), (e[2], e[3], r0, r1), (e[3], e[0], r0)):
                mb.add_face(f)
        else:
            apex = mb.add_vert((0.0, 0.0, h + t))
            for i in range(4):
                mb.add_face((e[i], e[(i + 1) % 4], apex))
    else:  # CONE
        segs, rad = 24, 0.5 * max(w, d)
        bot_c, apex = mb.add_vert((0.0, 0.0, 0.0)), mb.add_vert((0.0, 0.0, h + t))
        xy = [(rad * math.cos(2.0 * math.pi * i / segs), rad * math.sin(2.0 * math.pi * i / segs)) for i in range(segs)]
        rb, re = [mb.add_vert((x, y, 0.0)) for x, y in xy], [mb.add_vert((x, y, t)) for x, y in xy]
        for i in range(segs):
            j = (i + 1) % segs
            mb.add_face((bot_c, rb[j], rb[i]))
            mb.add_face((rb[i], rb[j], re[j], re[i]))
            mb.add_face((re[i], re[j], apex))
    return mb.finalize("ROOF", style=style, total_width=round(w, 6), total_depth=round(d, 6))
