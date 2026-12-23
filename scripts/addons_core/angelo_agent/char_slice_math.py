# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2D convex-hull and topological triangle-plane contour slicing for humanoid meshes (NO_NUMPY_OK).

Separates horizontal cross-sections by exact triangle-plane loop connectivity when triangles are
available (isolating arms pressed flush against the torso or touching/crossed legs cleanly), and
falls back to mutual local-scale 2D contour clustering when only edges are provided.
"""

import math


def convex_hull_2d(points):
    """Andrew's monotone-chain 2D convex hull returning CCW [(x, y), ...] vertices."""
    pts = sorted({(round(float(x), 7), round(float(y), 7)) for x, y in points})
    if len(pts) <= 2:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0.0:
            lower.pop()
        lower.append(p)
    upper = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0.0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def hull_perimeter_and_spans(points_2d):
    """Return ``(girth, width_x, depth_y, centroid_x, centroid_y)`` of a 2D point cloud's convex hull."""
    if len(points_2d) < 3:
        return 0.0, 0.0, 0.0, 0.0, 0.0
    hull = convex_hull_2d(points_2d)
    if len(hull) < 2:
        return 0.0, 0.0, 0.0, float(hull[0][0]), float(hull[0][1])
    perim = 0.0
    n = len(hull)
    for i in range(n):
        x0, y0 = hull[i]
        x1, y1 = hull[(i + 1) % n]
        perim += math.hypot(x1 - x0, y1 - y0)
    xs = [p[0] for p in hull]
    ys = [p[1] for p in hull]
    return perim, max(xs) - min(xs), max(ys) - min(ys), sum(xs) / n, sum(ys) / n


def slice_edges_at_z(verts, edges, z_val):
    """Intersect mesh edges with horizontal plane ``z = z_val``, returning ``(M, 2)`` XY intersections."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    if len(v) == 0 or len(e) == 0:
        return np.zeros((0, 2), dtype=np.float64)
    z0 = v[e[:, 0], 2]
    z1 = v[e[:, 1], 2]
    cross = ((z0 <= z_val) & (z1 > z_val)) | ((z1 <= z_val) & (z0 > z_val))
    if not np.any(cross):
        span = max(0.004, 0.012 * float(np.ptp(v[:, 2])))
        near = np.abs(v[:, 2] - z_val) <= span
        return v[near, :2] if np.any(near) else np.zeros((0, 2), dtype=np.float64)
    e_hit = e[cross]
    dz = z1[cross] - z0[cross]
    t = np.clip((z_val - z0[cross]) / np.where(np.abs(dz) < 1e-12, 1.0, dz), 0.0, 1.0)
    return v[e_hit[:, 0], :2] + t[:, None] * (v[e_hit[:, 1], :2] - v[e_hit[:, 0], :2])


def isolate_x_cluster(xy, center_x=0.0, mode="CENTER", gap_thresh=None):
    """Split a horizontal 2D point slice into connected contours via mutual local-scale connectivity."""
    import numpy as np

    pts = np.asarray(xy, dtype=np.float64)
    if len(pts) < 3:
        return pts
    if mode == "LEFT":
        side = pts[pts[:, 0] > center_x + 1e-4]
        pts = side if len(side) >= 3 else pts
    elif mode == "RIGHT":
        side = pts[pts[:, 0] < center_x - 1e-4]
        pts = side if len(side) >= 3 else pts

    rounded = np.round(pts, 4)
    _, uniq_idx = np.unique(rounded, axis=0, return_index=True)
    u_pts = pts[np.sort(uniq_idx)]
    n = len(u_pts)
    if n < 3:
        return u_pts
    if n > 800:
        u_pts = u_pts[::max(1, n // 800)]
        n = len(u_pts)
    dmat = np.linalg.norm(u_pts[:, None, :] - u_pts[None, :, :], axis=2)
    np.fill_diagonal(dmat, np.inf)
    if gap_thresh is not None:
        adj = dmat <= float(gap_thresh)
    else:
        k2 = np.partition(dmat, 1, axis=1)[:, 1] if n >= 3 else np.min(dmat, axis=1)
        local_r = np.clip(1.38 * k2, 0.010, 0.070)
        adj = dmat <= np.minimum(local_r[:, None], local_r[None, :])

    visited = np.zeros(n, dtype=bool)
    clusters = []
    for i in range(n):
        if visited[i]:
            continue
        stack, comp = [i], []
        visited[i] = True
        while stack:
            cur = stack.pop()
            comp.append(cur)
            nbrs = np.flatnonzero((~visited) & adj[cur])
            if len(nbrs):
                visited[nbrs] = True
                stack.extend(int(nb) for nb in nbrs)
        if len(comp) >= 3:
            clusters.append(u_pts[comp])

    if not clusters:
        return u_pts
    if mode == "CENTER":
        enclosing = [c for c in clusters if float(np.min(c[:, 0])) <= center_x <= float(np.max(c[:, 0]))]
        if enclosing:
            return max(enclosing, key=len)
        return min(clusters, key=lambda c: abs(float(np.mean(c[:, 0])) - center_x))
    return max(clusters, key=len)


def slice_loops_at_z(verts, edges, z_val, tris=None):
    """Return list of ``(K, 2)`` XY contour loops sliced at ``z = z_val``.

    When ``tris`` are provided, chains exact triangle-plane crossing segments into topologically
    separate connected loops so arms pressed flush against the torso or touching/crossed legs
    never merge. Falls back to edge slicing when ``tris`` is omitted.
    """
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    if tris is not None and len(tris) > 0 and len(v) > 0:
        t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
        z_adj = np.where(np.abs(v[:, 2] - z_val) < 1e-8, z_val + 1e-7, v[:, 2])
        cnt = np.sum(z_adj[t] > z_val, axis=1)
        hit = t[(cnt == 1) | (cnt == 2)]
        if len(hit) > 0:
            edge_id, pts_xy, adj = {}, [], {}
            for a, b, c in hit:
                ia, ib, ic = int(a), int(b), int(c)
                sa, sb, sc = z_adj[ia] > z_val, z_adj[ib] > z_val, z_adj[ic] > z_val
                pair = []
                for u, w, su, sw in ((ia, ib, sa, sb), (ib, ic, sb, sc), (ic, ia, sc, sa)):
                    if su != sw:
                        key = (u, w) if u < w else (w, u)
                        eid = edge_id.get(key)
                        if eid is None:
                            eid = len(pts_xy)
                            edge_id[key] = eid
                            frac = (z_val - z_adj[u]) / (z_adj[w] - z_adj[u])
                            pts_xy.append((
                                float(v[u, 0] + frac * (v[w, 0] - v[u, 0])),
                                float(v[u, 1] + frac * (v[w, 1] - v[u, 1])),
                            ))
                            adj[eid] = []
                        pair.append(eid)
                if len(pair) == 2:
                    adj[pair[0]].append(pair[1])
                    adj[pair[1]].append(pair[0])
            seen = [False] * len(pts_xy)
            closed_loops, open_loops = [], []
            for start in range(len(pts_xy)):
                if seen[start]:
                    continue
                stack, comp_ids = [start], []
                seen[start] = True
                while stack:
                    cur = stack.pop()
                    comp_ids.append(cur)
                    for nb in adj[cur]:
                        if not seen[nb]:
                            seen[nb] = True
                            stack.append(nb)
                if len(comp_ids) >= 3:
                    arr = np.asarray([pts_xy[i] for i in comp_ids], dtype=np.float64)
                    # Closed contour loops have degree >= 2 at every crossing edge; open 2-tri shards do not.
                    if all(len(adj[i]) >= 2 for i in comp_ids):
                        closed_loops.append(arr)
                    else:
                        open_loops.append(arr)
            if closed_loops:
                return closed_loops
            if open_loops:
                return open_loops
    xy = slice_edges_at_z(v, edges, z_val)
    return [xy] if len(xy) >= 3 else []


def select_slice_contour(verts, edges, z_val, center_x=0.0, mode="CENTER", tris=None):
    """Select the target anatomical XY contour at ``z = z_val`` (topological when ``tris`` given)."""
    import numpy as np

    if tris is not None and len(tris) > 0:
        loops = slice_loops_at_z(verts, edges, z_val, tris=tris)
        if not loops:
            return np.zeros((0, 2), dtype=np.float64)
        if len(loops) == 1 and mode == "CENTER":
            return loops[0]
        scored = []
        for lp in loops:
            g, _w, _d, lcx, _lcy = hull_perimeter_and_spans(lp)
            scored.append((lp, g, lcx, float(np.min(lp[:, 0])), float(np.max(lp[:, 0]))))
        if mode == "CENTER":
            enc = [s for s in scored if s[3] <= center_x <= s[4]]
            if enc:
                return max(enc, key=lambda s: s[1])[0]
            return min(scored, key=lambda s: abs(s[2] - center_x))[0]
        if mode == "LEFT":
            side = [s for s in scored if s[2] > center_x + 1e-4]
            if side:
                return max(side, key=lambda s: s[1])[0]
            return max(scored, key=lambda s: s[2])[0]
        if mode == "RIGHT":
            side = [s for s in scored if s[2] < center_x - 1e-4]
            if side:
                return max(side, key=lambda s: s[1])[0]
            return min(scored, key=lambda s: s[2])[0]
        return max(scored, key=lambda s: s[1])[0]
    return isolate_x_cluster(slice_edges_at_z(verts, edges, z_val), center_x, mode)
