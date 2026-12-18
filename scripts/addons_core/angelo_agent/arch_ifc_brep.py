# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2D/3D polygon ear-clipping with hole bridging, Newell 3D face triangulation & half-space mesh clipping."""

import math

from .arch_ifc_parse import _v3_cross, _v3_dot, _v3_norm, _v3_scale, _v3_sub


def _dedup_ring_2d(pts, eps=1e-8):
    out = []
    for p in pts:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > eps:
            out.append((float(p[0]), float(p[1])))
    while len(out) >= 2 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= eps:
        out.pop()
    return out


def _signed_area_2d(poly):
    n = len(poly)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return 0.5 * s


def _cross_2d(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _pt_in_tri_2d(p, a, b, c, eps=1e-11):
    c1 = _cross_2d(a, b, p)
    c2 = _cross_2d(b, c, p)
    c3 = _cross_2d(c, a, p)
    return (c1 >= -eps and c2 >= -eps and c3 >= -eps) or (c1 <= eps and c2 <= eps and c3 <= eps)


def _ear_clip_2d(poly):
    """Triangulate a simple CCW 2D polygon via ear-clipping -> list of (i, j, k) vertex index triples."""
    n = len(poly)
    if n < 3:
        return []
    if n == 3:
        return [(0, 1, 2)]
    idxs = list(range(n))
    tris = []
    max_iters = n * n + n
    it = 0
    while len(idxs) > 3 and it < max_iters:
        it += 1
        m = len(idxs)
        ear_found = False
        for k in range(m):
            i_prev = idxs[(k - 1) % m]
            i_curr = idxs[k]
            i_next = idxs[(k + 1) % m]
            a, b, c = poly[i_prev], poly[i_curr], poly[i_next]
            if _cross_2d(a, b, c) <= 1e-11:
                continue
            blocked = False
            for j in range(m):
                i_test = idxs[j]
                if i_test in (i_prev, i_curr, i_next):
                    continue
                pt = poly[i_test]
                # Skip vertices coincident with bridge endpoints
                if (math.hypot(pt[0] - a[0], pt[1] - a[1]) < 1e-9
                        or math.hypot(pt[0] - b[0], pt[1] - b[1]) < 1e-9
                        or math.hypot(pt[0] - c[0], pt[1] - c[1]) < 1e-9):
                    continue
                if _pt_in_tri_2d(pt, a, b, c):
                    blocked = True
                    break
            if not blocked:
                tris.append((i_prev, i_curr, i_next))
                idxs.pop(k)
                ear_found = True
                break
        if not ear_found:
            # Degenerate collinear ear fallback
            best_k = max(
                range(m),
                key=lambda k: _cross_2d(poly[idxs[(k - 1) % m]], poly[idxs[k]], poly[idxs[(k + 1) % m]]),
            )
            i_prev, i_curr, i_next = idxs[(best_k - 1) % m], idxs[best_k], idxs[(best_k + 1) % m]
            if abs(_cross_2d(poly[i_prev], poly[i_curr], poly[i_next])) > 1e-14:
                tris.append((i_prev, i_curr, i_next))
            idxs.pop(best_k)
    if len(idxs) == 3:
        tris.append((idxs[0], idxs[1], idxs[2]))
    return tris


def _bridge_holes_2d(outer_ccw, holes_cw):
    """Bridge CW inner hole rings into a CCW outer ring -> (combined_pts, index_map) for ear-clipping."""
    # Track original vertex indices across outer + holes so side walls share cap indices cleanly
    all_pts = list(outer_ccw)
    ring_idx = list(range(len(outer_ccw)))
    if not holes_cw:
        return all_pts, ring_idx

    hole_entries = []
    for h in holes_cw:
        if len(h) < 3:
            continue
        base = len(all_pts)
        all_pts.extend(h)
        m_local = max(range(len(h)), key=lambda i: h[i][0])
        hole_entries.append((h[m_local][0], base, len(h), m_local))
    hole_entries.sort(key=lambda item: item[0], reverse=True)

    for _max_x, h_base, h_len, m_local in hole_entries:
        m_idx = h_base + m_local
        mx, my = all_pts[m_idx]
        # Cast +X ray from M to find visible vertex on current outer ring
        best_x = float("inf")
        best_edge_pos = None
        m_ring = len(ring_idx)
        for pos in range(m_ring):
            ia = ring_idx[pos]
            ib = ring_idx[(pos + 1) % m_ring]
            ax, ay = all_pts[ia]
            bx, by = all_pts[ib]
            if (ay <= my < by) or (by <= my < ay):
                t = (my - ay) / (by - ay)
                ix = ax + t * (bx - ax)
                if ix >= mx - 1e-10 and ix < best_x:
                    best_x = ix
                    best_edge_pos = pos
        if best_edge_pos is None:
            # Fallback: nearest outer vertex to M
            vis_pos = min(range(m_ring), key=lambda p: math.hypot(all_pts[ring_idx[p]][0] - mx, all_pts[ring_idx[p]][1] - my))
        else:
            ia = ring_idx[best_edge_pos]
            ib = ring_idx[(best_edge_pos + 1) % m_ring]
            cand_pos = best_edge_pos if all_pts[ia][0] >= all_pts[ib][0] else ((best_edge_pos + 1) % m_ring)
            p_cand = all_pts[ring_idx[cand_pos]]
            p_int = (best_x, my)
            # Check reflex vertices inside triangle (M, p_int, p_cand)
            vis_pos = cand_pos
            best_ang = float("inf")
            for pos in range(m_ring):
                iv = ring_idx[pos]
                if iv in (ring_idx[cand_pos], m_idx):
                    continue
                pv = all_pts[iv]
                if pv[0] < mx - 1e-10:
                    continue
                p_prev = all_pts[ring_idx[(pos - 1) % m_ring]]
                p_next = all_pts[ring_idx[(pos + 1) % m_ring]]
                if _cross_2d(p_prev, pv, p_next) < 0.0 and _pt_in_tri_2d(pv, (mx, my), p_int, p_cand):
                    ang = abs(math.atan2(pv[1] - my, pv[0] - mx))
                    if ang < best_ang:
                        best_ang = ang
                        vis_pos = pos

        hole_cycle = [h_base + ((m_local + k) % h_len) for k in range(h_len)]
        hole_cycle.append(m_idx)
        v_vis = ring_idx[vis_pos]
        ring_idx = ring_idx[:vis_pos + 1] + hole_cycle + [v_vis] + ring_idx[vis_pos + 1:]

    return all_pts, ring_idx


def _triangulate_polygon_2d_with_holes(outer_ccw, holes_cw):
    """Triangulate CCW outer polygon with CW hole rings -> (all_2d_pts, tris_as_idx_triples)."""
    all_pts, ring_idx = _bridge_holes_2d(outer_ccw, holes_cw)
    poly_seq = [all_pts[i] for i in ring_idx]
    local_tris = _ear_clip_2d(poly_seq)
    tris = []
    for a, b, c in local_tris:
        ia, ib, ic = ring_idx[a], ring_idx[b], ring_idx[c]
        if ia != ib and ib != ic and ic != ia:
            tris.append((ia, ib, ic))
    return all_pts, tris


def _newell_normal(pts3):
    nx = ny = nz = 0.0
    n = len(pts3)
    for i in range(n):
        p0 = pts3[i]
        p1 = pts3[(i + 1) % n]
        nx += (p0[1] - p1[1]) * (p0[2] + p1[2])
        ny += (p0[2] - p1[2]) * (p0[0] + p1[0])
        nz += (p0[0] - p1[0]) * (p0[1] + p1[1])
    return _v3_norm((nx, ny, nz), (0.0, 0.0, 1.0))


def _triangulate_face_3d(outer3, holes3=()):
    """Triangulate a 3D planar polygon (and optional inner hole loops) into (verts3, tris)."""
    clean_outer = []
    for p in outer3:
        if not clean_outer or math.dist(p, clean_outer[-1]) > 1e-8:
            clean_outer.append(p)
    while len(clean_outer) >= 2 and math.dist(clean_outer[0], clean_outer[-1]) <= 1e-8:
        clean_outer.pop()
    if len(clean_outer) < 3:
        return [], []
    if len(clean_outer) == 3 and not holes3:
        return clean_outer, [(0, 1, 2)]

    nrm = _newell_normal(clean_outer)
    ref = (1.0, 0.0, 0.0) if abs(nrm[0]) < 0.9 else (0.0, 1.0, 0.0)
    u_ax = _v3_norm(_v3_sub(ref, _v3_scale(nrm, _v3_dot(ref, nrm))), (1.0, 0.0, 0.0))
    v_ax = _v3_norm(_v3_cross(nrm, u_ax), (0.0, 1.0, 0.0))
    origin = clean_outer[0]

    def _proj(p):
        d = _v3_sub(p, origin)
        return (_v3_dot(d, u_ax), _v3_dot(d, v_ax))

    outer2 = [_proj(p) for p in clean_outer]
    all3 = list(clean_outer)
    flipped_outer = False
    if _signed_area_2d(outer2) < 0.0:
        outer2.reverse()
        all3.reverse()
        flipped_outer = True

    clean_holes2 = []
    for h3 in holes3:
        ch3 = []
        for p in h3:
            if not ch3 or math.dist(p, ch3[-1]) > 1e-8:
                ch3.append(p)
        while len(ch3) >= 2 and math.dist(ch3[0], ch3[-1]) <= 1e-8:
            ch3.pop()
        if len(ch3) < 3:
            continue
        h2 = [_proj(p) for p in ch3]
        if _signed_area_2d(h2) > 0.0:
            h2.reverse()
            ch3.reverse()
        clean_holes2.append(h2)
        all3.extend(ch3)

    _all2, tris = _triangulate_polygon_2d_with_holes(outer2, clean_holes2)
    if flipped_outer:
        tris = [(c, b, a) for a, b, c in tris]
    return all3, tris


def _clip_mesh_halfspace(verts, tris, plane_pt, keep_normal):
    """Clip a 3D triangle mesh to the half-space (p - plane_pt) · keep_normal >= 0 and cap cut loops."""
    if not verts or not tris:
        return [], []
    n_keep = _v3_norm(keep_normal, (0.0, 0.0, 1.0))
    eps = 1e-8
    out_verts = []
    out_tris = []
    cut_segs = []

    def _add_v(p):
        idx = len(out_verts)
        out_verts.append(p)
        return idx

    def _dist(p):
        return _v3_dot(_v3_sub(p, plane_pt), n_keep)

    def _interp(p0, p1, d0, d1):
        denom = d0 - d1
        t = (d0 / denom) if abs(denom) > 1e-12 else 0.5
        t = max(0.0, min(1.0, t))
        return (
            p0[0] + (p1[0] - p0[0]) * t,
            p0[1] + (p1[1] - p0[1]) * t,
            p0[2] + (p1[2] - p0[2]) * t,
        )

    for ia, ib, ic in tris:
        pa, pb, pc = verts[ia], verts[ib], verts[ic]
        da, db, dc = _dist(pa), _dist(pb), _dist(pc)
        in_a, in_b, in_c = da >= -eps, db >= -eps, dc >= -eps
        cnt = int(in_a) + int(in_b) + int(in_c)
        if cnt == 0:
            continue
        if cnt == 3:
            b = len(out_verts)
            out_verts.extend((pa, pb, pc))
            out_tris.append((b, b + 1, b + 2))
            continue
        # Sutherland-Hodgman clip against half-space
        tri_p = (pa, pb, pc)
        tri_d = (da, db, dc)
        tri_in = (in_a, in_b, in_c)
        clipped = []
        cut_pts = []
        for k in range(3):
            nk = (k + 1) % 3
            p0, p1 = tri_p[k], tri_p[nk]
            d0, d1 = tri_d[k], tri_d[nk]
            k0, k1 = tri_in[k], tri_in[nk]
            if k0:
                clipped.append(p0)
                if not k1:
                    ip = _interp(p0, p1, d0, d1)
                    clipped.append(ip)
                    cut_pts.append(("exit", ip))
            elif k1:
                ip = _interp(p0, p1, d0, d1)
                clipped.append(ip)
                cut_pts.append(("enter", ip))
        # Deduplicate clipped polygon
        clean = []
        for p in clipped:
            if not clean or math.dist(p, clean[-1]) > 1e-8:
                clean.append(p)
        if len(clean) >= 2 and math.dist(clean[0], clean[-1]) <= 1e-8:
            clean.pop()
        if len(clean) == 3:
            b = len(out_verts)
            out_verts.extend(clean)
            out_tris.append((b, b + 1, b + 2))
        elif len(clean) == 4:
            b = len(out_verts)
            out_verts.extend(clean)
            out_tris.append((b, b + 1, b + 2))
            out_tris.append((b, b + 2, b + 3))
        if len(cut_pts) == 2:
            # Segment from enter -> exit gives CCW boundary when viewed from -n_keep
            p_enter = next((p for tag, p in cut_pts if tag == "enter"), None)
            p_exit = next((p for tag, p in cut_pts if tag == "exit"), None)
            if p_enter and p_exit and math.dist(p_enter, p_exit) > 1e-7:
                cut_segs.append((p_exit, p_enter))

    # Stitch cut-plane segments into closed cap loop(s)
    if len(cut_segs) >= 3:
        used = [False] * len(cut_segs)
        for i in range(len(cut_segs)):
            if used[i]:
                continue
            used[i] = True
            loop = [cut_segs[i][0], cut_segs[i][1]]
            for _ in range(len(cut_segs)):
                tail = loop[-1]
                if len(loop) >= 3 and math.dist(tail, loop[0]) < 1e-5:
                    break
                best_j, best_d = -1, 1e-4
                for j in range(len(cut_segs)):
                    if used[j]:
                        continue
                    d = math.dist(tail, cut_segs[j][0])
                    if d < best_d:
                        best_d, best_j = d, j
                if best_j == -1:
                    break
                used[best_j] = True
                loop.append(cut_segs[best_j][1])
            if len(loop) >= 3 and math.dist(loop[-1], loop[0]) < 1e-4:
                loop.pop()
                cap_v, cap_t = _triangulate_face_3d(loop)
                if cap_v and cap_t:
                    # Ensure cap normal points outward along -n_keep
                    cap_n = _newell_normal(cap_v)
                    if _v3_dot(cap_n, n_keep) > 0.0:
                        cap_t = [(c, b, a) for a, b, c in cap_t]
                    base = len(out_verts)
                    out_verts.extend(cap_v)
                    out_tris.extend([(a + base, b + base, c + base) for a, b, c in cap_t])

    return out_verts, out_tris
