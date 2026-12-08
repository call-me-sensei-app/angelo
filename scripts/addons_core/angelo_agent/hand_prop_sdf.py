# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-component exact pseudo-normal signed-distance fields for prop collision (pure NumPy).

Implements Baerentzen & Aanaes (2005) angle-weighted vertex and edge pseudo-normals
per connected mesh component so:
- One open mesh (or a self-body wrist cut) never weakens solid SDF on closed props.
- Edge incidence is counted before dropping degenerate zero-area triangles.
- Closed inward-wound solids are automatically re-oriented by signed volume.
- Non-manifold / folded edges fall back cleanly to the hit triangle's face normal.
- Float32 BVH hits are refined to exact float64 closest points on the hit triangle.
- Deep interior queries inside a closed solid's AABB beyond ``reach`` still evaluate
  exact negative signed distance instead of returning ``+inf``.
- Overlapping closed props evaluate independently and combine by union ``min(sd)``.
"""

import math

import numpy as np

from . import hand_contact as C

REACH_MULTIPLIER = 12.0     # finger radii search reach for external props
DENSE_VERTEX_THRESHOLD = 300
FEATURE_TOL = 1e-5          # barycentric threshold separating face interior / edge / vertex
BOUNDARY_DOT_RATIO = 0.55   # off-edge guard for open shells without explicit thickness
OPEN_SHELL_BACK_DEPTH = 2.5 # finger radii behind a one-sided open shell treated as penetrating
DEFAULT_OPEN_SHELL_RADII = 0.35  # default symmetric thickness (finger radii) for thin open props


def _unit_rows_with_norm(vectors):
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    return np.divide(vectors, np.maximum(lengths, 1e-30)), lengths[:, 0]


def _unit_rows(vectors):
    unit_v, _ = _unit_rows_with_norm(vectors)
    return unit_v


def _corner_angles(a, b, c):
    """Interior angles (radians) at vertices (a, b, c) of each triangle."""
    ab = _unit_rows(b - a)
    ac = _unit_rows(c - a)
    bc = _unit_rows(c - b)
    ang_a = np.arccos(np.clip((ab * ac).sum(axis=1), -1.0, 1.0))
    ang_b = np.arccos(np.clip(((-ab) * bc).sum(axis=1), -1.0, 1.0))
    ang_c = np.maximum(0.0, math.pi - ang_a - ang_b)
    return ang_a, ang_b, ang_c


def _barycentric(points, a, b, c):
    """Barycentric coordinates (u, v, w) of ``points`` projected onto triangles (a, b, c)."""
    v0 = b - a
    v1 = c - a
    v2 = points - a
    d00 = (v0 * v0).sum(axis=1)
    d01 = (v0 * v1).sum(axis=1)
    d11 = (v1 * v1).sum(axis=1)
    d20 = (v2 * v0).sum(axis=1)
    d21 = (v2 * v1).sum(axis=1)
    denom = d00 * d11 - d01 * d01
    safe = np.where(np.abs(denom) < 1e-30, 1e-30, denom)
    v = (d11 * d20 - d01 * d21) / safe
    w = (d00 * d21 - d01 * d20) / safe
    u = 1.0 - v - w
    return u, v, w


def _closest_on_matched_triangles(points, a, b, c):
    """Vectorized exact float64 closest point of ``points[i]`` on triangle ``(a[i], b[i], c[i])``."""
    ab, ac, ap = b - a, c - a, points - a
    d1, d2 = (ab * ap).sum(axis=1), (ac * ap).sum(axis=1)
    bp = points - b
    d3, d4 = (ab * bp).sum(axis=1), (ac * bp).sum(axis=1)
    cp = points - c
    d5, d6 = (ab * cp).sum(axis=1), (ac * cp).sum(axis=1)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    denom = va + vb + vc
    safe = np.where(np.abs(denom) < 1e-30, 1e-30, denom)
    v, w = vb / safe, vc / safe
    out = a + ab * v[:, None] + ac * w[:, None]
    edge_ab = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    t_ab = d1 / np.where(np.abs(d1 - d3) < 1e-30, 1e-30, d1 - d3)
    out = np.where(edge_ab[:, None], a + ab * t_ab[:, None], out)
    edge_ac = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    t_ac = d2 / np.where(np.abs(d2 - d6) < 1e-30, 1e-30, d2 - d6)
    out = np.where(edge_ac[:, None], a + ac * t_ac[:, None], out)
    edge_bc = (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    denom_bc = (d4 - d3) + (d5 - d6)
    t_bc = (d4 - d3) / np.where(np.abs(denom_bc) < 1e-30, 1e-30, denom_bc)
    out = np.where(edge_bc[:, None], b + (c - b) * t_bc[:, None], out)
    out = np.where(((d6 >= 0.0) & (d5 <= d6))[:, None], c, out)
    out = np.where(((d3 >= 0.0) & (d4 <= d3))[:, None], b, out)
    out = np.where(((d1 <= 0.0) & (d2 <= 0.0))[:, None], a, out)
    return out


def _edge_keys(triangles, n_vert):
    u_idx = np.concatenate([triangles[:, 1], triangles[:, 2], triangles[:, 0]])
    v_idx = np.concatenate([triangles[:, 2], triangles[:, 0], triangles[:, 1]])
    lo = np.minimum(u_idx, v_idx)
    hi = np.maximum(u_idx, v_idx)
    return lo, hi, lo * max(1, int(n_vert)) + hi


def _split_components(positions, triangles):
    """Split ``triangles`` into vertex-connected components (list of triangle index arrays)."""
    n_tri = len(triangles)
    if n_tri <= 1:
        return [np.arange(n_tri, dtype=np.int64)] if n_tri else []
    parent = list(range(len(positions)))
    for v0, v1, v2 in triangles.tolist():
        r0 = v0
        while parent[r0] != r0:
            parent[r0] = parent[parent[r0]]
            r0 = parent[r0]
        r1 = v1
        while parent[r1] != r1:
            parent[r1] = parent[parent[r1]]
            r1 = parent[r1]
        if r0 != r1:
            if r0 < r1:
                parent[r1] = r0
            else:
                parent[r0] = r1
                r0 = r1
        r2 = v2
        while parent[r2] != r2:
            parent[r2] = parent[parent[r2]]
            r2 = parent[r2]
        if r0 != r2:
            if r0 < r2:
                parent[r2] = r0
            else:
                parent[r0] = r2
    first_v = triangles[:, 0].tolist()
    roots = [0] * n_tri
    for i, v in enumerate(first_v):
        r = v
        while parent[r] != r:
            parent[r] = parent[parent[r]]
            r = parent[r]
        roots[i] = r
    uniq, inv = np.unique(np.asarray(roots, dtype=np.int64), return_inverse=True)
    if len(uniq) == 1:
        return [np.arange(n_tri, dtype=np.int64)]
    order = np.argsort(inv, kind="stable")
    counts = np.bincount(inv)
    splits = np.cumsum(counts)[:-1]
    return list(np.split(order, splits))


class _PropComponent:
    """One connected prop component with its own watertightness, orientation, BVH and pseudo-normals."""

    def __init__(self, positions, triangles, *, is_self_body=False, shell_thickness=None):
        self.is_self_body = bool(is_self_body)
        self.shell_thickness = (
            None if (shell_thickness is None or self.is_self_body) else max(0.0, float(shell_thickness))
        )
        # Compact to vertices referenced by raw triangles first.
        used_raw, local_raw = np.unique(triangles, return_inverse=True)
        pos_raw = positions[used_raw].copy()
        tri_raw = local_raw.reshape(-1, 3)
        # Count non-degenerate boundary edges BEFORE dropping zero-area triangles so a degenerate
        # sliver or repeated-vertex triangle never falsely converts a closed solid into an open shell.
        raw_lo, raw_hi, raw_keys = _edge_keys(tri_raw, len(pos_raw))
        non_self = raw_lo != raw_hi
        _, raw_counts = np.unique(raw_keys[non_self], return_counts=True)
        raw_boundary = int((raw_counts == 1).sum())

        # Scale-aware zero-area filter.
        span = float(np.linalg.norm(pos_raw.max(axis=0) - pos_raw.min(axis=0))) if len(pos_raw) else 0.0
        area_eps = max(1e-18, (span * span) * 1e-14)
        tri_pts = pos_raw[tri_raw]
        cross = np.cross(tri_pts[:, 1] - tri_pts[:, 0], tri_pts[:, 2] - tri_pts[:, 0])
        valid = np.linalg.norm(cross, axis=1) > area_eps
        tri_filt = tri_raw[valid]
        if not len(tri_filt):
            self.empty = True
            self.positions = np.zeros((0, 3), dtype=np.float64)
            self.triangles = np.zeros((0, 3), dtype=np.int64)
            self.boundary_edge_count = 0
            self.is_open = False
            self.bbox_min = np.full(3, np.inf)
            self.bbox_max = np.full(3, -np.inf)
            return

        used, local = np.unique(tri_filt, return_inverse=True)
        self.positions = pos_raw[used].copy()
        self.triangles = local.reshape(-1, 3)
        self.empty = False
        self.boundary_edge_count = raw_boundary
        self.is_open = raw_boundary > 0

        # Auto-correct inward-wound closed solids via translation-invariant signed volume (6 * V).
        if not self.is_open:
            origin = self.positions[0]
            a = self.positions[self.triangles[:, 0]] - origin
            b = self.positions[self.triangles[:, 1]] - origin
            c = self.positions[self.triangles[:, 2]] - origin
            vol6 = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum())
            if vol6 < 0.0:
                self.triangles = self.triangles[:, [0, 2, 1]].copy()

        self.bbox_min = self.positions.min(axis=0)
        self.bbox_max = self.positions.max(axis=0)
        self._surface = C.Surface(self.positions, self.triangles)
        self._build_pseudonormals()

    def _build_pseudonormals(self):
        t = self.triangles
        a, b, c = self.positions[t[:, 0]], self.positions[t[:, 1]], self.positions[t[:, 2]]
        self._tri_a, self._tri_b, self._tri_c = a, b, c
        tri_pts = np.stack([a, b, c], axis=1)
        self._tri_centre = tri_pts.mean(axis=1)
        self._tri_radius = np.linalg.norm(tri_pts - self._tri_centre[:, None], axis=2).max(axis=1)
        fn = _unit_rows(np.cross(b - a, c - a))
        self.face_normals = fn

        ang_a, ang_b, ang_c = _corner_angles(a, b, c)
        vn_acc = np.zeros((len(self.positions), 3), dtype=np.float64)
        np.add.at(vn_acc, t[:, 0], fn * ang_a[:, None])
        np.add.at(vn_acc, t[:, 1], fn * ang_b[:, None])
        np.add.at(vn_acc, t[:, 2], fn * ang_c[:, None])
        self.vertex_normals, self._vertex_norm_len = _unit_rows_with_norm(vn_acc)

        n_tri = len(t)
        lo, hi, keys = _edge_keys(t, len(self.positions))
        uniq_keys, inv, counts = np.unique(keys, return_inverse=True, return_counts=True)
        edge_acc = np.zeros((len(uniq_keys), 3), dtype=np.float64)
        tri_ids = np.tile(np.arange(n_tri, dtype=np.int64), 3)
        np.add.at(edge_acc, inv, fn[tri_ids])
        edge_unit, edge_len = _unit_rows_with_norm(edge_acc)
        # Non-manifold (counts > 2) or folded/opposite-winding cancelling edges fall back to face normal.
        edge_valid = (edge_len >= 1e-6) & (counts <= 2)
        self.edge_normals = np.stack([
            edge_unit[inv[:n_tri]],
            edge_unit[inv[n_tri:2 * n_tri]],
            edge_unit[inv[2 * n_tri:]],
        ], axis=1)
        self._edge_valid = np.stack([
            edge_valid[inv[:n_tri]],
            edge_valid[inv[n_tri:2 * n_tri]],
            edge_valid[inv[2 * n_tri:]],
        ], axis=1)
        boundary_edge = (counts == 1) & self.is_open
        self.edge_is_boundary = np.stack([
            boundary_edge[inv[:n_tri]],
            boundary_edge[inv[n_tri:2 * n_tri]],
            boundary_edge[inv[2 * n_tri:]],
        ], axis=1)
        vb = np.zeros(len(self.positions), dtype=bool)
        if self.is_open:
            b_mask = boundary_edge[inv]
            vb[lo[b_mask]] = True
            vb[hi[b_mask]] = True
        self.vertex_is_boundary = vb

    def _point_aabb_distance(self, points):
        delta = np.maximum(0.0, np.maximum(points - self.bbox_max, self.bbox_min - points))
        return np.linalg.norm(delta, axis=1)

    def _in_aabb(self, points):
        return np.all((points >= self.bbox_min - 1e-9) & (points <= self.bbox_max + 1e-9), axis=1)

    def _nearest_numpy(self, points, reach):
        """Chunked NumPy nearest-triangle fallback when ``BVHTree`` is absent (host unit tests)."""
        n = len(points)
        hits = np.full((n, 3), np.nan, dtype=np.float64)
        index = np.full(n, -1, dtype=np.int64)
        a, b, c = self._tri_a, self._tri_b, self._tri_c
        centre, rad = self._tri_centre, self._tri_radius
        finite = math.isfinite(reach)
        reach2 = reach * reach if finite else np.inf
        origin = centre[0]
        rel_c = centre - origin if finite else None
        c2 = (rel_c * rel_c).sum(axis=1) if finite else None
        lim2 = (reach + rad) ** 2 * (1.0 + 1e-9) + 1e-12 if finite else None
        step = max(1, min(128, 65536 // max(1, len(centre))))
        for start in range(0, n, step):
            chunk = points[start:start + step]
            if finite:
                rchunk = chunk - origin
                cd2 = (rchunk * rchunk).sum(axis=1)[:, None] + c2[None, :] - 2.0 * (rchunk @ rel_c.T)
                pi, ti = np.where(cd2 <= lim2[None, :])
            else:
                pi = np.repeat(np.arange(len(chunk)), len(centre))
                ti = np.tile(np.arange(len(centre)), len(chunk))
            if not len(pi):
                continue
            closest = C._closest_on_triangles(chunk[pi], a[ti], b[ti], c[ti])
            d2 = ((closest - chunk[pi]) ** 2).sum(axis=1)
            ok = d2 <= reach2
            if not ok.any():
                continue
            pi, ti, closest, d2 = pi[ok], ti[ok], closest[ok], d2[ok]
            order = np.lexsort((ti, d2, pi))
            pi_o = pi[order]
            keep = np.empty(len(pi_o), dtype=bool)
            keep[0] = True
            keep[1:] = pi_o[1:] != pi_o[:-1]
            win = order[keep]
            out = start + pi[win]
            hits[out] = closest[win]
            index[out] = ti[win]
        return hits, index

    def _query_raw(self, pts, query_reach):
        if self._surface.tree is not None:
            q_hits, _q_fn, q_tri = self._surface.nearest(pts, query_reach)
            return q_hits, q_tri
        return self._nearest_numpy(pts, query_reach)

    def _feature_pseudonormals(self, hits, tri_idx):
        u, v, w = _barycentric(hits, self._tri_a[tri_idx], self._tri_b[tri_idx], self._tri_c[tri_idx])
        t = self.triangles[tri_idx]
        tol = FEATURE_TOL
        fn = self.face_normals[tri_idx]
        pnorm = fn.copy()
        is_bound = np.zeros(len(tri_idx), dtype=bool)
        on_bc, on_ca, on_ab = u <= tol, v <= tol, w <= tol
        for mask, slot in ((on_bc, 0), (on_ca, 1), (on_ab, 2)):
            valid_e = mask & self._edge_valid[tri_idx, slot]
            pnorm = np.where(valid_e[:, None], self.edge_normals[tri_idx, slot], pnorm)
            is_bound = np.where(mask, self.edge_is_boundary[tri_idx, slot], is_bound)
        for mask, vcol in ((on_ca & on_ab, 0), (on_bc & on_ab, 1), (on_bc & on_ca, 2)):
            v_ids = t[:, vcol]
            valid_v = mask & (self._vertex_norm_len[v_ids] >= 1e-6)
            pnorm = np.where(valid_v[:, None], self.vertex_normals[v_ids], pnorm)
            is_bound = np.where(mask, self.vertex_is_boundary[v_ids], is_bound)
        return pnorm, is_bound

    def signed_distance(self, points, reach=np.inf, max_back_depth=None, open_shell_thickness=None):
        n = len(points)
        sd = np.full(n, np.inf, dtype=np.float64)
        hits = np.full((n, 3), np.nan, dtype=np.float64)
        pnorms = np.zeros((n, 3), dtype=np.float64)
        if self.empty or not n:
            return sd, hits, pnorms
        if math.isfinite(reach):
            near_mask = self._point_aabb_distance(points) <= reach
            if not near_mask.any():
                return sd, hits, pnorms
            sub_idx = np.where(near_mask)[0]
            sub_pts = points[sub_idx]
        else:
            sub_idx = np.arange(n, dtype=np.int64)
            sub_pts = points
        query_reach = float(reach) if math.isfinite(reach) else 1e9
        q_hits, q_tri = self._query_raw(sub_pts, query_reach)

        # Deep interior containment fallback: if a point lies inside a closed solid's AABB
        # and missed the bounded reach query, run an unbounded nearest query so deeply buried
        # fingers never read as +inf / clear!
        if not self.is_open and math.isfinite(reach):
            missed = q_tri < 0
            if missed.any():
                deep_mask = missed & self._in_aabb(sub_pts)
                if deep_mask.any():
                    d_hits, d_tri = self._query_raw(sub_pts[deep_mask], 1e9)
                    q_hits[deep_mask] = d_hits
                    q_tri[deep_mask] = d_tri

        found = q_tri >= 0
        if not found.any():
            return sd, hits, pnorms
        f_idx = sub_idx[found]
        f_pts = sub_pts[found]
        f_tri = q_tri[found]
        # Recompute exact float64 closest point on the matched triangle (BVHTree returns float32).
        f_hits = _closest_on_matched_triangles(
            f_pts, self._tri_a[f_tri], self._tri_b[f_tri], self._tri_c[f_tri])
        diff = f_pts - f_hits
        dist = np.linalg.norm(diff, axis=1)
        pnorm, is_bound = self._feature_pseudonormals(f_hits, f_tri)
        dot = (diff * pnorm).sum(axis=1)
        eff_thick = (
            self.shell_thickness if self.shell_thickness is not None
            else (None if self.is_self_body else open_shell_thickness)
        )
        if self.is_open and eff_thick is not None and eff_thick > 0.0:
            signed = dist - 0.5 * eff_thick
            signed = np.where(is_bound & (np.abs(dot) < BOUNDARY_DOT_RATIO * np.maximum(dist, 1e-12)),
                              np.maximum(0.0, signed), signed)
        elif self.is_open:
            inside = (dot < 0.0) & (dist > 1e-12)
            off_edge = is_bound & (np.abs(dot) < BOUNDARY_DOT_RATIO * np.maximum(dist, 1e-12))
            inside = inside & ~off_edge
            if max_back_depth is not None:
                inside = inside & (dist <= max_back_depth)
            signed = np.where(inside, -dist, dist)
        else:
            inside = (dot < 0.0) & (dist > 1e-12)
            signed = np.where(inside, -dist, dist)
        # Deep interior points beyond reach that turned out to be OUTSIDE the closed solid stay +inf.
        if not self.is_open and math.isfinite(reach):
            outside_far = (signed > reach)
            if outside_far.any():
                signed = np.where(outside_far, np.inf, signed)
                f_hits = np.where(outside_far[:, None], np.nan, f_hits)
        sd[f_idx] = signed
        hits[f_idx] = f_hits
        pnorms[f_idx] = pnorm
        return sd, hits, pnorms
