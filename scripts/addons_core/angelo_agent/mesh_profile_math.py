# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python 2D polygon CSG/offset, hole triangulation & 3D profile builders (NO_NUMPY_OK)."""

import math

from .action_parametric_math import (
    apply_miter_3d, compute_bishop_frames, dedup_2d, eval_scale,
    polygon_signed_area_2d, profile_u_coords, revolve_point,
)
from .mesh_profile_spec import (  # noqa: F401
    align_shift_2d, build_arch_2d, build_primitive_2d, ensure_winding_2d,
    offset_loop_2d, region_min_inradius_2d, resample_loop_2d,
)

_EPS = 1e-8


def _cross2(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _point_in_loop(pt, loop):
    px, py, inside, n = pt[0], pt[1], False, len(loop)
    for i in range(n):
        ax, ay = loop[i]
        bx, by = loop[(i + 1) % n]
        if (ay > py) != (by > py) and px < ax + (py - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


def _in_shape(pt, shape):
    return any(_point_in_loop(pt, o) and not any(_point_in_loop(pt, h) for h in hs) for o, hs in shape)


def _on_shape(pt, shape, tol=1e-7):
    px, py = pt
    for o, hs in shape:
        for lp in (o, *hs):
            n = len(lp)
            for i in range(n):
                ax, ay = lp[i]
                dx, dy = lp[(i + 1) % n][0] - ax, lp[(i + 1) % n][1] - ay
                l2 = dx * dx + dy * dy
                t = 0.0 if l2 <= 1e-16 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
                if math.hypot(px - (ax + t * dx), py - (ay + t * dy)) <= tol:
                    return True
    return False


def _subdivide_loops(loops_a, loops_b):
    sa = [(lp[i], lp[(i + 1) % len(lp)]) for lp in loops_a for i in range(len(lp))]
    sb = [(lp[i], lp[(i + 1) % len(lp)]) for lp in loops_b for i in range(len(lp))]
    ta, tb = [[0.0, 1.0] for _ in sa], [[0.0, 1.0] for _ in sb]
    for ia, (a, b) in enumerate(sa):
        rx, ry = b[0] - a[0], b[1] - a[1]
        la2 = rx * rx + ry * ry
        for ib, (c, d) in enumerate(sb):
            sx, sy = d[0] - c[0], d[1] - c[1]
            den = rx * sy - ry * sx
            if abs(den) <= 1e-12:
                lb2 = sx * sx + sy * sy
                if la2 > 1e-16 and lb2 > 1e-16 and abs(_cross2(a, b, c)) <= 1e-7 * math.sqrt(la2):
                    for p in (c, d):
                        t = ((p[0] - a[0]) * rx + (p[1] - a[1]) * ry) / la2
                        if -_EPS <= t <= 1.0 + _EPS:
                            ta[ia].append(max(0.0, min(1.0, t)))
                    for p in (a, b):
                        u = ((p[0] - c[0]) * sx + (p[1] - c[1]) * sy) / lb2
                        if -_EPS <= u <= 1.0 + _EPS:
                            tb[ib].append(max(0.0, min(1.0, u)))
                continue
            qpx, qpy = c[0] - a[0], c[1] - a[1]
            t, u = (qpx * sy - qpy * sx) / den, (qpx * ry - qpy * rx) / den
            if -_EPS <= t <= 1.0 + _EPS and -_EPS <= u <= 1.0 + _EPS:
                ta[ia].append(max(0.0, min(1.0, t)))
                tb[ib].append(max(0.0, min(1.0, u)))
    out_pair = []
    for segs, t_lists in ((sa, ta), (sb, tb)):
        res = []
        for (p0, p1), ts in zip(segs, t_lists):
            uniq = []
            for v in sorted(ts):
                if not uniq or v - uniq[-1] > 1e-7:
                    uniq.append(v)
            for t0, t1 in zip(uniq, uniq[1:]):
                q0 = (p0[0] + (p1[0] - p0[0]) * t0, p0[1] + (p1[1] - p0[1]) * t0)
                q1 = (p0[0] + (p1[0] - p0[0]) * t1, p0[1] + (p1[1] - p0[1]) * t1)
                if math.hypot(q1[0] - q0[0], q1[1] - q0[1]) > 1e-8:
                    res.append((q0, q1))
        out_pair.append(res)
    return out_pair[0], out_pair[1]


def _chain_segments(segments):
    adj, pts_map, used, loops = {}, {}, set(), []
    for p0, p1 in segments:
        k0, k1 = (round(p0[0], 6), round(p0[1], 6)), (round(p1[0], 6), round(p1[1], 6))
        if k0 != k1:
            pts_map.setdefault(k0, p0)
            pts_map.setdefault(k1, p1)
            adj.setdefault(k0, []).append(k1)
    for k0, nbrs in list(adj.items()):
        for idx, k1 in enumerate(nbrs):
            if (k0, k1, idx) in used:
                continue
            ring, prev, cur = [k0], k0, k1
            used.add((k0, k1, idx))
            for _ in range(len(segments) + 4):
                if cur == k0:
                    break
                ring.append(cur)
                in_a = math.atan2(pts_map[cur][1] - pts_map[prev][1], pts_map[cur][0] - pts_map[prev][0])
                best, best_t = None, 1e9
                for ni, nxt in enumerate(adj.get(cur) or ()):
                    if (cur, nxt, ni) in used:
                        continue
                    t = (math.atan2(pts_map[nxt][1] - pts_map[cur][1], pts_map[nxt][0] - pts_map[cur][0]) - in_a + math.pi) % (2.0 * math.pi)
                    if t < best_t:
                        best_t, best = t, ((cur, nxt, ni), nxt)
                if best is None:
                    break
                used.add(best[0])
                prev, cur = cur, best[1]
            if cur == k0 and len(ring) >= 3:
                poly = dedup_2d([pts_map[k] for k in ring], closed=True)
                if len(poly) >= 3 and abs(polygon_signed_area_2d(poly)) > 1e-10:
                    loops.append(poly)
    return loops


def boolean_2d(shape_a, shape_b, op):
    """Exact 2D polygon boolean ('union', 'subtract', 'intersect') on multi-region shapes."""
    if not shape_a:
        return list(shape_b) if op == "union" else []
    if not shape_b:
        return list(shape_a) if op in ("union", "subtract") else []
    fn = (lambda a, b: a or b) if op == "union" else ((lambda a, b: a and b) if op == "intersect" else (lambda a, b: a and not b))
    sub_a, sub_b = _subdivide_loops([lp for o, hs in shape_a for lp in (o, *hs)], [lp for o, hs in shape_b for lp in (o, *hs)])
    kept = []
    for segs, skip_other in ((sub_a, False), (sub_b, True)):
        for p0, p1 in segs:
            mid = (0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1]))
            if skip_other and _on_shape(mid, shape_a):
                continue
            dx, dy = p1[0] - p0[0], p1[1] - p0[1]
            ln = math.hypot(dx, dy)
            if ln <= 1e-12:
                continue
            nx, ny = -dy / ln * 1e-5, dx / ln * 1e-5
            left = fn(_in_shape((mid[0] + nx, mid[1] + ny), shape_a), _in_shape((mid[0] + nx, mid[1] + ny), shape_b))
            right = fn(_in_shape((mid[0] - nx, mid[1] - ny), shape_a), _in_shape((mid[0] - nx, mid[1] - ny), shape_b))
            if left and not right:
                kept.append((p0, p1))
            elif right and not left:
                kept.append((p1, p0))
    loops = _chain_segments(kept)
    regions = [(lp, []) for lp in loops if polygon_signed_area_2d(lp) > 0.0]
    for h in (lp for lp in loops if polygon_signed_area_2d(lp) < 0.0):
        hosts = sorted((abs(polygon_signed_area_2d(o)), idx) for idx, (o, _) in enumerate(regions) if _point_in_loop(h[0], o))
        if hosts:
            regions[hosts[0][1]][1].append(h)
    return regions


def eval_profile_2d(node):
    """Evaluate a recursive 2D profile spec into a list of ``(outer_ccw, holes_cw)`` regions."""
    if not isinstance(node, dict) or not node.get("kind"):
        raise ValueError("mesh_profile profile node must be an object with a non-empty 'kind'")
    kind = str(node["kind"]).lower()
    if kind in ("union", "subtract", "intersect"):
        raw = node.get("shapes")
        if raw:
            regions = eval_profile_2d(raw[0])
            for nxt in raw[1:]:
                regions = boolean_2d(regions, eval_profile_2d(nxt), kind)
        else:
            if node.get("a") is None or node.get("b") is None:
                raise ValueError(f"mesh_profile {kind} requires 'a' and 'b' (or 'shapes')")
            regions = boolean_2d(eval_profile_2d(node["a"]), eval_profile_2d(node["b"]), kind)
    elif kind == "offset":
        base, d = eval_profile_2d(node.get("target") or node.get("a")), float(node.get("distance") or 0.0)
        regions = [(o2, [hl for hl in (offset_loop_2d(h, d) for h in hs) if len(hl) >= 3]) for o, hs in base if len(o2 := offset_loop_2d(o, d)) >= 3]
    elif kind == "array":
        base, cnt = eval_profile_2d(node.get("target") or node.get("a")), max(1, int(node.get("count") or 2))
        sx, sy = node.get("step") or (1.0, 0.0)
        regions = [([(x + sx * i, y + sy * i) for x, y in o], [[(x + sx * i, y + sy * i) for x, y in h] for h in hs]) for i in range(cnt) for o, hs in base]
    elif kind == "mirror":
        base, ax = eval_profile_2d(node.get("target") or node.get("a")), str(node.get("axis") or "X").upper()
        fp = (lambda x, y: (-x, y)) if ax == "X" else (lambda x, y: (x, -y))
        mir = [(list(reversed([fp(x, y) for x, y in o])), [list(reversed([fp(x, y) for x, y in h])) for h in hs]) for o, hs in base]
        regions = boolean_2d(base, mir, "union")
    else:
        regions = [(build_primitive_2d(node), [])]
    for hole_node in node.get("holes") or ():
        regions = boolean_2d(regions, eval_profile_2d(hole_node), "subtract")
    if not regions:
        raise ValueError(f"mesh_profile {kind} produced an empty 2D region")
    return regions


def triangulate_region_2d(outer, holes=()):
    """Triangulate a CCW outer loop with CW holes via Eberly bridge cuts + ear clipping."""
    pts, ring, h_list = list(outer), list(range(len(outer))), []
    for h in holes:
        s0 = len(pts)
        pts.extend(h)
        idxs = list(range(s0, s0 + len(h)))
        mp = max(range(len(idxs)), key=lambda i: (pts[idxs[i]][0], pts[idxs[i]][1]))
        h_list.append((pts[idxs[mp]][0], idxs, mp))
    for _mx, h_idxs, mp in sorted(h_list, key=lambda it: it[0], reverse=True):
        mv, m = h_idxs[mp], len(ring)
        mx, my = pts[mv]
        best_x, best_i = float("inf"), None
        for i in range(m):
            a, b = pts[ring[i]], pts[ring[(i + 1) % m]]
            if (a[1] <= my <= b[1] or b[1] <= my <= a[1]) and abs(b[1] - a[1]) > 1e-12:
                ix = a[0] + (my - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
                if mx - 1e-9 <= ix < best_x:
                    best_x, best_i = ix, i
        if best_i is None:
            p_pos = min(range(m), key=lambda i: math.hypot(pts[ring[i]][0] - mx, pts[ring[i]][1] - my))
        else:
            va, vb = ring[best_i], ring[(best_i + 1) % m]
            p_pos = best_i if pts[va][0] >= pts[vb][0] else (best_i + 1) % m
            ip, pp = (best_x, my), pts[ring[p_pos]]
            ta, tb, tc = ((mx, my), ip, pp) if _cross2((mx, my), ip, pp) >= 0.0 else ((mx, my), pp, ip)
            best_ang = float("inf")
            for idx in range(m):
                q = pts[ring[idx]]
                if idx != p_pos and q[0] >= mx - 1e-9 and _cross2(ta, tb, q) >= -1e-11 and _cross2(tb, tc, q) >= -1e-11 and _cross2(tc, ta, q) >= -1e-11:
                    ang = abs(math.atan2(q[1] - my, max(1e-12, q[0] - mx)))
                    if ang < best_ang:
                        best_ang, p_pos = ang, idx
        ring = ring[: p_pos + 1] + h_idxs[mp:] + h_idxs[:mp] + [mv, ring[p_pos]] + ring[p_pos + 1 :]
    rem, tris = list(ring), []
    for _ in range(len(rem) * len(rem) + 32):
        if len(rem) <= 3:
            break
        m, clipped = len(rem), False
        for eps in (1e-11, -1e-9):
            for i in range(m):
                ia, ib, ic = rem[(i - 1) % m], rem[i], rem[(i + 1) % m]
                if len({ia, ib, ic}) < 3:
                    rem.pop(i)
                    clipped = True
                    break
                a, b, c = pts[ia], pts[ib], pts[ic]
                if _cross2(a, b, c) <= eps or any(vid not in (ia, ib, ic) and _cross2(a, b, pts[vid]) >= -eps and _cross2(b, c, pts[vid]) >= -eps and _cross2(c, a, pts[vid]) >= -eps for vid in rem):
                    continue
                tris.append((ia, ib, ic))
                rem.pop(i)
                clipped = True
                break
            if clipped:
                break
        if not clipped:
            raise ValueError("mesh_profile triangulate_region_2d stalled on degenerate or self-intersecting contour")
    if len(rem) > 3:
        raise ValueError("mesh_profile triangulate_region_2d exceeded iteration guard with unclipped vertices")
    if len(rem) == 3 and len(set(rem)) == 3 and _cross2(pts[rem[0]], pts[rem[1]], pts[rem[2]]) > -1e-12:
        tris.append((rem[0], rem[1], rem[2]))
    if not tris:
        raise ValueError("mesh_profile triangulate_region_2d produced no valid triangles")
    return pts, tris


def _plane_pt(u, v, w, plane):
    return (u, v, w) if plane == "XY" else ((u, w, v) if plane == "XZ" else (w, u, v))


def _emit(faces, uvs, idx, uv, flip=False):
    faces.append(tuple(reversed(idx)) if flip else tuple(idx))
    uvs.append(tuple(reversed(uv)) if flip else tuple(uv))


def _cap_uvs(pts):
    u0, u1, v0, v1 = min(p[0] for p in pts), max(p[0] for p in pts), min(p[1] for p in pts), max(p[1] for p in pts)
    du, dv = max(u1 - u0, 1e-6), max(v1 - v0, 1e-6)
    return [((p[0] - u0) / du, (p[1] - v0) / dv) for p in pts]


def _emit_ring_quads(faces, uvs, rings, loops, v_params, closed=False, flip=False):
    n_st, n_sp, off = len(rings), (len(rings) if closed else len(rings) - 1), 0
    for lp in loops:
        m, uc = len(lp), profile_u_coords(lp)
        for i in range(n_sp):
            inext = (i + 1) % n_st
            r0, r1, v0, v1 = rings[i], rings[inext], v_params[i], (1.0 if (closed and i == n_sp - 1) else v_params[inext])
            for j in range(m):
                jn = (j + 1) % m
                _emit(faces, uvs, (r0[off + j], r0[off + jn], r1[off + jn], r1[off + j]), ((uc[j], v0), (uc[j + 1], v0), (uc[j + 1], v1), (uc[j], v1)), flip)
        off += m


def _emit_single_cap(faces, uvs, ring, tris, cuv, *, is_end, flip=False):
    for ia, ib, ic in tris:
        if is_end:
            _emit(faces, uvs, (ring[ia], ring[ib], ring[ic]), (cuv[ia], cuv[ib], cuv[ic]), flip)
        else:
            _emit(faces, uvs, (ring[ia], ring[ic], ring[ib]), (cuv[ia], cuv[ic], cuv[ib]), flip)


def _emit_caps(faces, uvs, r_start, r_end, tris, cuv, flip=False):
    _emit_single_cap(faces, uvs, r_start, tris, cuv, is_end=False, flip=flip)
    _emit_single_cap(faces, uvs, r_end, tris, cuv, is_end=True, flip=flip)


def _is_strictly_convex_ccw(pts) -> bool:
    """Return True iff 2D loop ``pts`` is strictly convex with positive CCW winding."""
    m = len(pts)
    if m < 3 or polygon_signed_area_2d(pts) <= 1e-9:
        return False
    for i in range(m):
        if _cross2(pts[i], pts[(i + 1) % m], pts[(i + 2) % m]) <= 1e-9:
            return False
    return True


def _quad_is_valid_ccw(p0, p1, p2, p3) -> bool:
    return (
        _cross2(p0, p1, p2) > 1e-9
        and _cross2(p0, p2, p3) > 1e-9
        and _cross2(p1, p2, p3) > 1e-9
        and _cross2(p2, p3, p0) > 1e-9
    )


def _emit_subd_cap(verts, faces, uvs, outer_ring, outer_pts, z_val, plane, *, is_end, flip=False):
    """Inset a clean quad perimeter support ring + quad-ladder (convex) or ear-clip (concave) inner fill."""
    inrad = region_min_inradius_2d([(outer_pts, [])])
    inset_pts = offset_loop_2d(outer_pts, -0.18 * inrad) if inrad > 1e-6 else []
    m = len(outer_pts)
    if len(inset_pts) != m or m < 4 or polygon_signed_area_2d(inset_pts) <= 1e-9:
        return False
    # Validate all perimeter quads BEFORE emitting any vertices so concave self-intersections cleanly fall back.
    for k in range(m):
        kn = (k + 1) % m
        if not _quad_is_valid_ccw(outer_pts[k], outer_pts[kn], inset_pts[kn], inset_pts[k]):
            return False

    use_quad_ladder = (m % 2 == 0 and m >= 4 and _is_strictly_convex_ccw(inset_pts))
    itris = []
    if not use_quad_ladder:
        try:
            _, itris = triangulate_region_2d(inset_pts, [])
        except ValueError:
            return False
        if not itris:
            return False

    cuv_o, cuv_i = _cap_uvs(outer_pts), _cap_uvs(inset_pts)
    b0 = len(verts)
    verts.extend(_plane_pt(x, y, z_val, plane) for x, y in inset_pts)
    inner = list(range(b0, b0 + m))
    for k in range(m):
        kn = (k + 1) % m
        q = (outer_ring[k], outer_ring[kn], inner[kn], inner[k]) if is_end else (outer_ring[k], inner[k], inner[kn], outer_ring[kn])
        quv = (cuv_o[k], cuv_o[kn], cuv_i[kn], cuv_i[k]) if is_end else (cuv_o[k], cuv_i[k], cuv_i[kn], cuv_o[kn])
        _emit(faces, uvs, q, quv, flip)
    if use_quad_ladder:
        lo, hi = 0, m - 1
        while hi - lo >= 3:
            q = (inner[lo], inner[lo + 1], inner[hi - 1], inner[hi]) if is_end else (inner[lo], inner[hi], inner[hi - 1], inner[lo + 1])
            quv = (cuv_i[lo], cuv_i[lo + 1], cuv_i[hi - 1], cuv_i[hi]) if is_end else (cuv_i[lo], cuv_i[hi], cuv_i[hi - 1], cuv_i[lo + 1])
            _emit(faces, uvs, q, quv, flip)
            lo += 1
            hi -= 1
    else:
        for ia, ib, ic in itris:
            tri = (inner[ia], inner[ib], inner[ic]) if is_end else (inner[ia], inner[ic], inner[ib])
            tuv = (cuv_i[ia], cuv_i[ib], cuv_i[ic]) if is_end else (cuv_i[ia], cuv_i[ic], cuv_i[ib])
            _emit(faces, uvs, tri, tuv, flip)
    return True


def build_extrude(regions, *, plane="XY", depth=1.0, taper=1.0, twist_deg=0.0, bevel=0.0, subd_caps=False):
    verts, faces, uvs, flip = [], [], [], (plane == "XZ")
    n_steps = max(1, int(math.ceil(abs(twist_deg) / 15.0))) if abs(twist_deg) > 1e-4 else 1
    bev = max(0.0, min(float(bevel), 0.4 * abs(depth), 0.45 * region_min_inradius_2d(regions)))
    ts = [0.0] + ([bev / depth] if bev > 1e-6 else [])
    ts.extend(k / n_steps for k in range(1, n_steps) if not bev or (bev / depth < k / n_steps < 1.0 - bev / depth))
    ts += ([1.0 - bev / depth] if bev > 1e-6 else []) + [1.0]
    for outer, holes in regions:
        loops = [outer, *holes]
        all_pts, cap_tris = triangulate_region_2d(outer, holes)
        rings = []
        ring_pts_2d = []
        for li, t in enumerate(ts):
            sc, ang = 1.0 + (taper - 1.0) * t, math.radians(float(twist_deg)) * t
            c, s, lpts = math.cos(ang), math.sin(ang), all_pts
            if bev > 1e-6 and li in (0, len(ts) - 1):
                ins = [offset_loop_2d(lp, -bev) for lp in loops]
                if all(len(a) == len(b) for a, b in zip(ins, loops)):
                    lpts = [p for lp in ins for p in lp]
            pts2 = [((x * c - y * s) * sc, (x * s + y * c) * sc) for x, y in lpts]
            b0 = len(verts)
            verts.extend(_plane_pt(px, py, t * depth, plane) for px, py in pts2)
            rings.append(list(range(b0, b0 + len(pts2))))
            ring_pts_2d.append(pts2)
        _emit_ring_quads(faces, uvs, rings, loops, ts, closed=False, flip=flip)
        cuv_all = _cap_uvs(all_pts)
        if subd_caps and not holes:
            ok_s = _emit_subd_cap(verts, faces, uvs, rings[0], ring_pts_2d[0], 0.0, plane, is_end=False, flip=flip)
            ok_e = _emit_subd_cap(verts, faces, uvs, rings[-1], ring_pts_2d[-1], depth, plane, is_end=True, flip=flip)
            if not ok_s:
                _emit_single_cap(faces, uvs, rings[0], cap_tris, cuv_all, is_end=False, flip=flip)
            if not ok_e:
                _emit_single_cap(faces, uvs, rings[-1], cap_tris, cuv_all, is_end=True, flip=flip)
        else:
            _emit_caps(faces, uvs, rings[0], rings[-1], cap_tris, cuv_all, flip=flip)
    return verts, faces, uvs


def build_revolve(regions, *, axis="Z", segments=32, angle_deg=360.0):
    verts, faces, uvs = [], [], []
    angle, full = math.radians(float(angle_deg)), abs(angle_deg - 360.0) <= 1e-4
    n_sl = segments if full else segments + 1
    for outer, holes in regions:
        all_pts, cap_tris = triangulate_region_2d(outer, holes)
        cuv, grid = _cap_uvs(all_pts), []
        for r, h in all_pts:
            if r < -1e-6:
                raise ValueError("mesh_profile REVOLVE requires profile x (radius) >= 0")
            if abs(r) <= 1e-6:
                verts.append(revolve_point(0.0, h, 0.0, axis))
                grid.append([len(verts) - 1] * n_sl)
            else:
                b0 = len(verts)
                verts.extend(revolve_point(r, h, angle * i / segments, axis) for i in range(n_sl))
                grid.append(list(range(b0, b0 + n_sl)))
        off = 0
        for lp in [outer, *holes]:
            m, vc = len(lp), profile_u_coords(lp)
            for i in range(segments):
                inext, u0, u1 = (((i + 1) % segments) if full else (i + 1)), i / segments, (i + 1) / segments
                for j in range(m):
                    jn = (j + 1) % m
                    a0, a1, b0, b1 = grid[off + j][i], grid[off + j][inext], grid[off + jn][i], grid[off + jn][inext]
                    if a0 == a1 and b0 == b1:
                        continue
                    if a0 == a1:
                        _emit(faces, uvs, (a0, b1, b0), ((0.5 * (u0 + u1), vc[j]), (u1, vc[j + 1]), (u0, vc[j + 1])))
                    elif b0 == b1:
                        _emit(faces, uvs, (a0, a1, b0), ((u0, vc[j]), (u1, vc[j]), (0.5 * (u0 + u1), vc[j + 1])))
                    else:
                        _emit(faces, uvs, (a0, a1, b1, b0), ((u0, vc[j]), (u1, vc[j]), (u1, vc[j + 1]), (u0, vc[j + 1])))
            off += m
        if not full:
            _emit_caps(faces, uvs, [row[segments] for row in grid], [row[0] for row in grid], cap_tris, cuv)
    return verts, faces, uvs


def build_sweep(regions, *, path, scale_along=None, twist_deg=0.0, closed=False):
    pts_3d = [(float(p[0]), float(p[1]), float(p[2])) for p in path]
    if len(pts_3d) < (3 if closed else 2):
        raise ValueError("mesh_profile SWEEP requires at least 2 path points (3 if closed)")
    _, us, vs, arc_s, miters = compute_bishop_frames(pts_3d, closed=closed)
    sc_curve = list(scale_along) if scale_along and len(scale_along) >= 2 else None
    sc0 = float(scale_along[0]) if scale_along and len(scale_along) == 1 else 1.0
    verts, faces, uvs = [], [], []
    for outer, holes in regions:
        all_pts, cap_tris = triangulate_region_2d(outer, holes)
        rings = []
        for i, (ox, oy, oz) in enumerate(pts_3d):
            sc, ang = eval_scale(arc_s[i], sc0, sc0, sc_curve), math.radians(float(twist_deg)) * arc_s[i]
            ca, sa, ui, vi = math.cos(ang), math.sin(ang), us[i], vs[i]
            ru = (ui[0] * ca + vi[0] * sa, ui[1] * ca + vi[1] * sa, ui[2] * ca + vi[2] * sa)
            rv = (-ui[0] * sa + vi[0] * ca, -ui[1] * sa + vi[1] * ca, -ui[2] * sa + vi[2] * ca)
            b0 = len(verts)
            for pu, pv in all_pts:
                mo = apply_miter_3d((pu * sc * ru[0] + pv * sc * rv[0], pu * sc * ru[1] + pv * sc * rv[1], pu * sc * ru[2] + pv * sc * rv[2]), miters[i])
                verts.append((ox + mo[0], oy + mo[1], oz + mo[2]))
            rings.append(list(range(b0, b0 + len(all_pts))))
        _emit_ring_quads(faces, uvs, rings, [outer, *holes], arc_s, closed=closed)
        if not closed:
            _emit_caps(faces, uvs, rings[0], rings[-1], cap_tris, _cap_uvs(all_pts))
    return verts, faces, uvs


def build_loft(sections, *, plane="XY", closed=False):
    if not sections or len(sections) < (3 if closed else 2):
        raise ValueError("mesh_profile LOFT requires at least 2 sections (3 if closed)")
    flip, raw = (plane == "XZ"), []
    for sec in sections:
        regs = eval_profile_2d(sec["profile"])
        if len(regs) != 1 or regs[0][1]:
            raise ValueError("mesh_profile LOFT requires single-region section profiles without holes")
        sc, (ox, oy) = float(sec.get("scale") or 1.0), sec.get("offset") or (0.0, 0.0)
        tw = math.radians(float(sec.get("twist_deg") or 0.0))
        raw.append((regs[0][0], sc, ox, oy, tw, float(sec.get("z") or 0.0)))
    n_pts = max(max(len(lp) for lp, *_ in raw), 8)
    rings_2d, prev_untw = [], None
    for lp, sc, ox, oy, tw, z in raw:
        rs = resample_loop_2d(lp, n_pts)
        untw = [(x * sc + ox, y * sc + oy) for x, y in rs]
        if prev_untw is not None:
            sh = align_shift_2d(prev_untw, untw)
            rs, untw = rs[sh:] + rs[:sh], untw[sh:] + untw[:sh]
        prev_untw = untw
        c, s = math.cos(tw), math.sin(tw)
        rings_2d.append(([((x * c - y * s) * sc + ox, (x * s + y * c) * sc + oy) for x, y in rs], z))
    verts, faces, uvs, r_ids = [], [], [], []
    for lp, z in rings_2d:
        b0 = len(verts)
        verts.extend(_plane_pt(x, y, z, plane) for x, y in lp)
        r_ids.append(list(range(b0, b0 + n_pts)))
    n_sp = len(r_ids) if closed else len(r_ids) - 1
    _emit_ring_quads(faces, uvs, r_ids, [rings_2d[0][0]], [i / max(1, n_sp) for i in range(len(r_ids))], closed=closed, flip=flip)
    if not closed:
        _, t0 = triangulate_region_2d(rings_2d[0][0])
        _, te = triangulate_region_2d(rings_2d[-1][0])
        c0, ce = _cap_uvs(rings_2d[0][0]), _cap_uvs(rings_2d[-1][0])
        for ia, ib, ic in t0:
            _emit(faces, uvs, (r_ids[0][ia], r_ids[0][ic], r_ids[0][ib]), (c0[ia], c0[ic], c0[ib]), flip)
        for ia, ib, ic in te:
            _emit(faces, uvs, (r_ids[-1][ia], r_ids[-1][ib], r_ids[-1][ic]), (ce[ia], ce[ib], ce[ic]), flip)
    return verts, faces, uvs


def build_profile_mesh(params):
    """Master pure-Python dispatcher for ``mesh_profile`` returning ``(verts, faces, uvs)``."""
    op, plane = str(params.get("op") or "EXTRUDE").upper(), str(params.get("plane") or "XY").upper()
    if op == "LOFT":
        return build_loft(params.get("sections") or [], plane=plane, closed=bool(params.get("closed")))
    if not params.get("profile"):
        raise ValueError(f"mesh_profile {op} requires 'profile'")
    regions = eval_profile_2d(params["profile"])
    if op == "EXTRUDE":
        return build_extrude(regions, plane=plane, depth=float(params.get("depth") if params.get("depth") is not None else 1.0), taper=float(params.get("taper") if params.get("taper") is not None else 1.0), twist_deg=float(params.get("twist_deg") or 0.0), bevel=float(params.get("bevel") or 0.0), subd_caps=bool(params.get("subd_caps", False)))
    if op == "REVOLVE":
        return build_revolve(regions, axis=str(params.get("axis") or "Z").upper(), segments=int(params.get("segments") or 32), angle_deg=float(params.get("angle_deg") if params.get("angle_deg") is not None else 360.0))
    if op == "SWEEP":
        return build_sweep(regions, path=params.get("path") or [], scale_along=params.get("scale_along"), twist_deg=float(params.get("twist_deg") or 0.0), closed=bool(params.get("closed")))
    raise ValueError(f"Unsupported mesh_profile op: {op!r}")
