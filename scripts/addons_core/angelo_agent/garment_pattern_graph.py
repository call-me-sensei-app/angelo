# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2D Pattern Graph constrained triangulation, slice-conforming 3D placement & seam compiler.

Lazy-imports ``numpy`` and ``mathutils.geometry.delaunay_2d_cdt`` when running inside Blender
(O(n log n) exact constrained Delaunay triangulation recovering all boundary and internal stitch
edges), with a local-centered pure-Python fallback for headless unit tests.
"""

import math

from .garment_pattern_placement import (  # noqa: F401
    _chain_for_edge_range,
    place_panel_3d,
    resolve_graph_seams,
)
from .garment_pattern_templates import (  # noqa: F401
    build_template_graph,
    edge_length_mm as _edge_length_mm,
    inspect_pattern_graph_summary,
    polygon_area_cm2,
    polygon_edge_lengths_mm,
    validate_pattern_graph_structure,
)


def _segments_intersect(a, b, c, d):
    def _orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    o1, o2, o3, o4 = _orient(a, b, c), _orient(a, b, d), _orient(c, d, a), _orient(c, d, b)
    return (o1 * o2 < -1e-6) and (o3 * o4 < -1e-6)


def ensure_ccw_outline(outline_mm, *, return_reversed=False, reject_inverted=False):
    """Validate, dedup consecutive vertices, check self-intersection, and orient CCW in (x, y) mm.

    When ``reject_inverted=True``, clockwise (negative signed-area) paper cuts raise ``ValueError``
    instead of being silently reversed.
    """
    raw = [(float(p[0]), float(p[1])) for p in outline_mm]
    pts = []
    for pt in raw:
        if not (math.isfinite(pt[0]) and math.isfinite(pt[1])):
            raise ValueError("Pattern panel outline contains non-finite coordinates")
        if not pts or math.hypot(pt[0] - pts[-1][0], pt[1] - pts[-1][1]) > 1e-3:
            pts.append(pt)
    if len(pts) > 1 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-3:
        pts.pop()
    n = len(pts)
    if n < 3:
        raise ValueError("Pattern panel outline requires at least 3 distinct points")
    area2 = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
    if abs(area2) < 1e-4:
        raise ValueError("Pattern panel outline has zero area")
    if area2 < 0.0 and reject_inverted:
        raise ValueError("Pattern panel outline is inverted (negative signed area); fix winding before draping")
    if n <= 96:
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            for j in range(i + 2, n):
                if i == 0 and j == n - 1:
                    continue
                if _segments_intersect(a, b, pts[j], pts[(j + 1) % n]):
                    raise ValueError("Pattern panel outline is self-intersecting between edges %d and %d" % (i, j))
    was_rev = area2 < 0.0
    out = list(reversed(pts)) if was_rev else pts
    return (out, was_rev) if return_reversed else out


def remap_seams_for_panel_reversal(seams, panel_id, n_verts):
    """Remap seam edge indices atomically when a CW panel outline of length ``n_verts`` is reversed to CCW."""
    out = []
    for s in seams or ():
        sc = dict(s)
        flipped = False
        if str(sc.get("panel_a")) == panel_id and sc.get("edge_a") is not None and not sc.get("internal_line_a"):
            i0, i1 = int(sc["edge_a"][0]), int(sc["edge_a"][1])
            sc["edge_a"] = [(n_verts - 1 - i1) % n_verts, (n_verts - 1 - i0) % n_verts]
            flipped = not flipped
        if str(sc.get("panel_b")) == panel_id and sc.get("edge_b") is not None and not sc.get("internal_line_b"):
            i0, i1 = int(sc["edge_b"][0]), int(sc["edge_b"][1])
            sc["edge_b"] = [(n_verts - 1 - i1) % n_verts, (n_verts - 1 - i0) % n_verts]
            flipped = not flipped
        if flipped and str(sc.get("reversed")).upper() != "AUTO":
            sc["reversed"] = not bool(sc.get("reversed", False))
        out.append(sc)
    return out


def _point_in_polygon(px, py, poly):
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _dist_to_segment(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _dist_to_polygon(px, py, poly):
    n = len(poly)
    return min(_dist_to_segment(px, py, poly[i][0], poly[i][1], poly[(i + 1) % n][0], poly[(i + 1) % n][1]) for i in range(n))


def _bowyer_watson_centered(pts):
    """Centered & unit-scaled 2D Delaunay fallback (immune to large coordinate offsets)."""
    n = len(pts)
    if n < 3:
        return []
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    mx, my = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys))
    scale = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    inv_s = 1.0 / scale
    norm_pts = [((p[0] - mx) * inv_s, (p[1] - my) * inv_s) for p in pts]
    all_pts = norm_pts + [(-20.0, -20.0), (20.0, -20.0), (0.0, 40.0)]
    s0, s1, s2 = n, n + 1, n + 2

    def _cc(a, b, c):
        ax, ay = all_pts[a]
        bx, by = all_pts[b]
        cx, cy = all_pts[c]
        d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
        if abs(d) < 1e-14:
            return (0.0, 0.0, -1.0)
        a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
        ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
        uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
        return (ux, uy, (ax - ux) ** 2 + (ay - uy) ** 2)

    tris = {(s0, s1, s2): _cc(s0, s1, s2)}
    for pi in range(n):
        px, py = all_pts[pi]
        bad = [t for t, (ux, uy, r2) in tris.items() if r2 >= 0.0 and ((px - ux) ** 2 + (py - uy) ** 2) <= r2 + 1e-11]
        ec = {}
        for t in bad:
            del tris[t]
            for e in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                rev = (e[1], e[0])
                if rev in ec:
                    del ec[rev]
                else:
                    ec[e] = True
        for e0, e1 in ec:
            ax, ay = all_pts[e0]
            bx, by = all_pts[e1]
            tri = (e0, e1, pi) if ((bx - ax) * (py - ay) - (by - ay) * (px - ax)) >= 0.0 else (e1, e0, pi)
            cc = _cc(*tri)
            if cc[2] >= 0.0:
                tris[tri] = cc
    return [t for t in tris if t[0] < n and t[1] < n and t[2] < n]


def _enforce_constrained_edges(pts, tris, constrained_edges):
    """Recover missing boundary/internal constraint segments via local diagonal flipping."""
    if not constrained_edges or not tris:
        return tris
    tlist = [list(t) for t in tris]
    for _pass in range(2):
        edge_to_tris = {}
        for ti, (a, b, c) in enumerate(tlist):
            for u, v in ((a, b), (b, c), (c, a)):
                k = (u, v) if u < v else (v, u)
                edge_to_tris.setdefault(k, []).append(ti)
        flipped = False
        for c0, c1 in constrained_edges:
            ck = (c0, c1) if c0 < c1 else (c1, c0)
            if ck in edge_to_tris:
                continue
            pa, pb = pts[c0], pts[c1]
            for ek, t_ids in list(edge_to_tris.items()):
                if len(t_ids) != 2 or c0 in ek or c1 in ek:
                    continue
                if not _segments_intersect(pa, pb, pts[ek[0]], pts[ek[1]]):
                    continue
                t1, t2 = tlist[t_ids[0]], tlist[t_ids[1]]
                o1 = next((v for v in t1 if v not in ek), -1)
                o2 = next((v for v in t2 if v not in ek), -1)
                if o1 < 0 or o2 < 0:
                    continue
                # Check strict convexity of quad (ek[0], o1, ek[1], o2) before flipping.
                if _segments_intersect(pts[o1], pts[o2], pts[ek[0]], pts[ek[1]]):
                    tlist[t_ids[0]] = [o1, o2, ek[0]]
                    tlist[t_ids[1]] = [o2, o1, ek[1]]
                    flipped = True
                    break
        if not flipped:
            break
    return [tuple(t) for t in tlist]


def _triangulate_cdt(pts_mm, constrained_edges, dense_poly):
    """Use Blender C++ ``delaunay_2d_cdt`` when available (O(n log n) exact CDT), else centered fallback."""
    try:
        from mathutils import Vector
        from mathutils.geometry import delaunay_2d_cdt
        v2 = [Vector((float(p[0]), float(p[1]))) for p in pts_mm]
        out_v, _out_e, out_f, orig_v, _orig_e, _orig_f = delaunay_2d_cdt(v2, constrained_edges, [], 0, 1e-4)
        # Map CDT output indices back to original pts_mm indices (only keep original vertices if unsplit).
        if len(out_v) == len(pts_mm) and all(len(ov) >= 1 for ov in orig_v):
            v_map = [ov[0] for ov in orig_v]
            raw_tris = []
            for f in out_f:
                if len(f) == 3:
                    raw_tris.append((v_map[f[0]], v_map[f[1]], v_map[f[2]]))
                elif len(f) > 3:
                    for k in range(1, len(f) - 1):
                        raw_tris.append((v_map[f[0]], v_map[f[k]], v_map[f[k + 1]]))
        else:
            raw_tris = _enforce_constrained_edges(pts_mm, _bowyer_watson_centered(pts_mm), constrained_edges)
    except Exception:
        raw_tris = _enforce_constrained_edges(pts_mm, _bowyer_watson_centered(pts_mm), constrained_edges)

    tris = []
    for a, b, c in raw_tris:
        if a == b or b == c or c == a:
            continue
        pa, pb, pc = pts_mm[a], pts_mm[b], pts_mm[c]
        cx_t, cy_t = (pa[0] + pb[0] + pc[0]) / 3.0, (pa[1] + pb[1] + pc[1]) / 3.0
        if _point_in_polygon(cx_t, cy_t, dense_poly):
            area2 = (pb[0] - pa[0]) * (pc[1] - pa[1]) - (pb[1] - pa[1]) * (pc[0] - pa[0])
            if area2 > 1e-6:
                tris.append((a, b, c))
            elif area2 < -1e-6:
                tris.append((a, c, b))
    return tris


def tessellate_panel_2d(panel, mesh_resolution_mm=18.0, *, reject_inverted=False):
    """Tessellate one 2D pattern panel into meters-scaled vertices, CDT triangles, edge chains & internal lines."""
    import numpy as np

    step = max(4.0, min(60.0, float(mesh_resolution_mm)))
    raw_outline = ensure_ccw_outline(panel["outline_mm"], reject_inverted=reject_inverted)
    n_orig = len(raw_outline)
    smooth_k = max(0, min(3, int(panel.get("curve_smooth") or 0)))

    pts_mm = list(raw_outline)
    corner_idx = list(range(n_orig))

    # Sample every original boundary edge i -> (i+1)%n_orig at ~step mm.
    edge_chains = {}
    for ei in range(n_orig):
        i0, i1 = corner_idx[ei], corner_idx[(ei + 1) % n_orig]
        p0, p1 = raw_outline[ei], raw_outline[(ei + 1) % n_orig]
        segs = max(1, int(round(_edge_length_mm(p0, p1) / step)))
        chain = [i0]
        for s in range(1, segs):
            t = s / float(segs)
            chain.append(len(pts_mm))
            pts_mm.append((p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t))
        chain.append(i1)
        edge_chains[ei] = chain

    # Real corner-aware boundary smoothing across curved necklines/armholes (smooths smooth corners > 125 deg!).
    if smooth_k > 0:
        ring = [vi for ei in range(n_orig) for vi in edge_chains[ei][:-1]]
        m = len(ring)
        sharp = set()
        for ci in corner_idx:
            pos = ring.index(ci)
            pa, pb, pc = pts_mm[ring[(pos - 1) % m]], pts_mm[ci], pts_mm[ring[(pos + 1) % m]]
            v1, v2 = (pa[0] - pb[0], pa[1] - pb[1]), (pc[0] - pb[0], pc[1] - pb[1])
            l1, l2 = math.hypot(*v1), math.hypot(*v2)
            cos_a = ((v1[0] * v2[0] + v1[1] * v2[1]) / max(l1 * l2, 1e-8)) if (l1 > 1e-5 and l2 > 1e-5) else -1.0
            # Keep sharp corners (< 122 deg, cos_a > -0.53) pinned; smoothly round obtuse curves!
            if cos_a > -0.53:
                sharp.add(ci)
        for _ in range(smooth_k * 2):
            prev = list(pts_mm)
            for idx_r, vi in enumerate(ring):
                if vi not in sharp:
                    a, b = prev[ring[(idx_r - 1) % m]], prev[ring[(idx_r + 1) % m]]
                    pts_mm[vi] = (0.5 * prev[vi][0] + 0.25 * (a[0] + b[0]), 0.5 * prev[vi][1] + 0.25 * (a[1] + b[1]))

    dense_poly = [pts_mm[vi] for ei in range(n_orig) for vi in edge_chains[ei][:-1]]
    if smooth_k > 0 and len(dense_poly) >= 3:
        # Re-verify signed orientation after boundary smoothing so smoothing cannot silently invert the cut.
        nd = len(dense_poly)
        smooth_area2 = sum(
            dense_poly[i][0] * dense_poly[(i + 1) % nd][1] - dense_poly[(i + 1) % nd][0] * dense_poly[i][1]
            for i in range(nd)
        )
        if smooth_area2 <= 1e-4:
            raise ValueError("Pattern panel boundary smoothing inverted or collapsed the 2D paper cut")
        if nd <= 192:
            for i in range(nd):
                a, b = dense_poly[i], dense_poly[(i + 1) % nd]
                for j in range(i + 2, nd):
                    if i == 0 and j == nd - 1:
                        continue
                    if _segments_intersect(a, b, dense_poly[j], dense_poly[(j + 1) % nd]):
                        raise ValueError("Pattern panel boundary smoothing created a self-intersection")
    boundary_count = len(pts_mm)
    constrained_edges = [(edge_chains[ei][k], edge_chains[ei][k + 1]) for ei in range(n_orig) for k in range(len(edge_chains[ei]) - 1)]

    # Sample internal stitch/pocket/fold lines inside the panel and record constrained segments.
    internal_chains = {}
    for iline in panel.get("internal_lines") or ():
        lname = str(iline.get("name") or "")
        lpts = [(float(p[0]), float(p[1])) for p in (iline.get("points_mm") or ())]
        if not lname or len(lpts) < 2:
            continue
        chain = []
        for seg_i in range(len(lpts) - 1):
            a, b = lpts[seg_i], lpts[seg_i + 1]
            segs = max(1, int(round(_edge_length_mm(a, b) / step)))
            for s in range(segs + (1 if seg_i == len(lpts) - 2 else 0)):
                t = s / float(segs)
                pt = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
                near = next((k for k, ep in enumerate(pts_mm) if math.hypot(ep[0] - pt[0], ep[1] - pt[1]) < step * 0.22), None)
                if near is not None:
                    if not chain or chain[-1] != near:
                        chain.append(near)
                elif _point_in_polygon(pt[0], pt[1], dense_poly) or _dist_to_polygon(pt[0], pt[1], dense_poly) <= step * 0.45:
                    chain.append(len(pts_mm))
                    pts_mm.append(pt)
        if len(chain) >= 2:
            internal_chains[lname] = chain
            for k in range(len(chain) - 1):
                if chain[k] != chain[k + 1]:
                    constrained_edges.append((chain[k], chain[k + 1]))

    # Grid-hashed interior point sampling (O(N), zero quadratic distance scan!).
    xs, ys = [p[0] for p in dense_poly], [p[1] for p in dense_poly]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    row_h, min_clear = step * 0.8660254, step * 0.42
    cell = max(min_clear, 1.0)
    occ = {}
    for k in range(boundary_count, len(pts_mm)):
        px, py = pts_mm[k]
        occ.setdefault((int(math.floor(px / cell)), int(math.floor(py / cell))), []).append((px, py))

    ry, row_i = min_y + row_h * 0.6, 0
    max_interior = 8000
    while ry < max_y - row_h * 0.4 and len(pts_mm) < boundary_count + max_interior:
        rx = min_x + step * (0.5 if (row_i & 1) == 0 else 1.0)
        while rx < max_x - step * 0.4:
            if _point_in_polygon(rx, ry, dense_poly) and _dist_to_polygon(rx, ry, dense_poly) >= min_clear:
                gx, gy = int(math.floor(rx / cell)), int(math.floor(ry / cell))
                too_close = False
                for dx_c in (-1, 0, 1):
                    for dy_c in (-1, 0, 1):
                        for ex, ey in occ.get((gx + dx_c, gy + dy_c), ()):
                            if (rx - ex) ** 2 + (ry - ey) ** 2 < min_clear * min_clear:
                                too_close = True
                                break
                        if too_close:
                            break
                    if too_close:
                        break
                if not too_close:
                    pts_mm.append((rx, ry))
                    occ.setdefault((gx, gy), []).append((rx, ry))
            rx += step
        ry += row_h
        row_i += 1

    tris = _triangulate_cdt(pts_mm, constrained_edges, dense_poly)
    pts_m = np.asarray(pts_mm, dtype=np.float64) * 0.001
    tris_arr = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if tris else np.zeros((0, 3), dtype=np.int32)
    return {
        "pts_2d_m": pts_m, "tris": tris_arr, "edge_chains": edge_chains,
        "internal_chains": internal_chains, "boundary_verts": list(range(boundary_count)),
        "corner_indices": corner_idx,
    }


