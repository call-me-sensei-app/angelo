# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vectorized spatial-hash self-collision and cached triangle-surface inter-layer contact for cloth simulation.

Sibling helper for ``cloth_multilayer_sim`` so every module stays strictly under the 500-line ceiling.
Uses ``deformable_bvh_bridge.NativeBvh`` when available for 100x+ faster closest-surface queries, falling back
to a cached adaptive NumPy spatial grid that never drops large triangles to centroid-only.
Lazy-imports ``numpy`` inside execution functions so pure-Python callers remain dependency-free.
"""

import math

from .cloth_fit_metrics import project_layer_separation_bsd
from .deformable_bvh_bridge import try_create_native_bvh


def build_exclusion_sets(n_verts, edges, tris, seam_pairs=()):
    """Build 1-ring connected + stitched-seam neighbor sets excluded from self-collision repulsion."""
    excl = [set() for _ in range(n_verts)]
    for a, b in edges:
        ia, ib = int(a), int(b)
        if 0 <= ia < n_verts and 0 <= ib < n_verts:
            excl[ia].add(ib)
            excl[ib].add(ia)
    for tri in tris:
        a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
        if 0 <= a < n_verts and 0 <= b < n_verts and 0 <= c < n_verts:
            excl[a].update((b, c))
            excl[b].update((a, c))
            excl[c].update((a, b))
    if seam_pairs is not None and len(seam_pairs):
        for a, b in seam_pairs:
            ia, ib = int(a), int(b)
            if 0 <= ia < n_verts and 0 <= ib < n_verts and ia != ib:
                excl[ia].add(ib)
                excl[ib].add(ia)
    return excl


def spatial_hash_self_collision(
    x, cloth_idx, excl_adj, min_sep_m, inv_mass, max_pairs=24_000, return_stats=False,
):
    """Deterministic spatial-hash self-collision separating non-adjacent cloth vertices by ``min_sep_m``."""
    import numpy as np

    if len(cloth_idx) < 4 or min_sep_m <= 1e-6:
        return (0, False) if return_stats else 0
    cell = max(float(min_sep_m) * 1.15, 0.0015)
    inv_cell = 1.0 / cell
    pts = x[cloth_idx]
    coords = np.floor(pts * inv_cell).astype(np.int64)
    # Sort by cell coordinates in NumPy C code for deterministic O(N log N) bucketing.
    order = np.lexsort((coords[:, 2], coords[:, 1], coords[:, 0]))
    s_coords = coords[order]
    s_vidx = np.asarray(cloth_idx, dtype=np.int32)[order]
    diff_c = np.any(s_coords[1:] != s_coords[:-1], axis=1)
    breaks = np.concatenate(([0], np.flatnonzero(diff_c) + 1, [len(s_vidx)]))
    grid = {}
    keys_ordered = []
    for bi in range(len(breaks) - 1):
        lo, hi = int(breaks[bi]), int(breaks[bi + 1])
        key = (int(s_coords[lo, 0]), int(s_coords[lo, 1]), int(s_coords[lo, 2]))
        grid[key] = s_vidx[lo:hi].tolist()
        keys_ordered.append(key)

    min_sep2 = float(min_sep_m) * float(min_sep_m)
    resolved = 0
    truncated = False
    disp = np.zeros_like(x)
    cnt = np.zeros(len(x), dtype=np.float64)
    half_offsets = (
        (0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1),
        (1, 1, 0), (1, -1, 0), (1, 0, 1), (1, 0, -1),
        (0, 1, 1), (0, 1, -1), (1, 1, 1), (1, 1, -1), (1, -1, 1), (1, -1, -1),
    )
    for key in keys_ordered:
        bucket_a = grid[key]
        cx, cy, cz = key
        for ox, oy, oz in half_offsets:
            bucket_b = grid.get((cx + ox, cy + oy, cz + oz))
            if not bucket_b:
                continue
            same = (ox == 0 and oy == 0 and oz == 0)
            for ia_pos, va in enumerate(bucket_a):
                excl_a = excl_adj[va]
                xa = x[va]
                wa = float(inv_mass[va])
                for ib_pos in range(ia_pos + 1 if same else 0, len(bucket_b)):
                    vb = bucket_b[ib_pos]
                    if vb in excl_a:
                        continue
                    dx = float(x[vb, 0] - xa[0])
                    dy = float(x[vb, 1] - xa[1])
                    dz = float(x[vb, 2] - xa[2])
                    d2 = dx * dx + dy * dy + dz * dz
                    if d2 >= min_sep2:
                        continue
                    wb = float(inv_mass[vb])
                    wsum = wa + wb
                    if wsum <= 1e-12:
                        continue
                    if d2 > 1e-14:
                        d = math.sqrt(d2)
                        nx, ny, nz = dx / d, dy / d, dz / d
                        need = float(min_sep_m) - d
                    else:
                        nx, ny, nz = 0.0, 0.0, 1.0
                        need = float(min_sep_m)
                    sa = (wa / wsum) * need
                    sb = (wb / wsum) * need
                    disp[va, 0] -= nx * sa
                    disp[va, 1] -= ny * sa
                    disp[va, 2] -= nz * sa
                    disp[vb, 0] += nx * sb
                    disp[vb, 1] += ny * sb
                    disp[vb, 2] += nz * sb
                    cnt[va] += 1.0
                    cnt[vb] += 1.0
                    resolved += 1
                    if resolved >= max_pairs:
                        truncated = True
                        break
                if truncated:
                    break
            if truncated:
                break
        if truncated:
            break

    if resolved > 0:
        nz = cnt > 0.0
        x[nz] += disp[nz] / cnt[nz, None]
    return (resolved, truncated) if return_stats else resolved


def _closest_point_and_bary_on_tri_batch(p, a, b, c):
    """Vectorized closest point AND barycentric coordinates ``(cp_Mx3, bary_Mx3)`` on triangles ``(a, b, c)``."""
    import numpy as np

    ab = b - a
    ac = c - a
    ap = p[None, :] - a
    d1 = np.einsum("ij,ij->i", ab, ap)
    d2 = np.einsum("ij,ij->i", ac, ap)
    bp = p[None, :] - b
    d3 = np.einsum("ij,ij->i", ab, bp)
    d4 = np.einsum("ij,ij->i", ac, bp)
    cp = p[None, :] - c
    d5 = np.einsum("ij,ij->i", ab, cp)
    d6 = np.einsum("ij,ij->i", ac, cp)

    out = np.empty_like(a)
    bary = np.zeros_like(a)
    done = np.zeros(len(a), dtype=bool)

    m1 = (d1 <= 0.0) & (d2 <= 0.0)
    out[m1] = a[m1]
    bary[m1, 0] = 1.0
    done |= m1

    m2 = (~done) & (d3 >= 0.0) & (d4 <= d3)
    out[m2] = b[m2]
    bary[m2, 1] = 1.0
    done |= m2

    vc = d1 * d4 - d3 * d2
    m3 = (~done) & (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    if np.any(m3):
        v = d1[m3] / np.maximum(d1[m3] - d3[m3], 1e-12)
        out[m3] = a[m3] + v[:, None] * ab[m3]
        bary[m3, 0] = 1.0 - v
        bary[m3, 1] = v
        done |= m3

    m4 = (~done) & (d6 >= 0.0) & (d5 <= d6)
    out[m4] = c[m4]
    bary[m4, 2] = 1.0
    done |= m4

    vb = d5 * d2 - d1 * d6
    m5 = (~done) & (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    if np.any(m5):
        w = d2[m5] / np.maximum(d2[m5] - d6[m5], 1e-12)
        out[m5] = a[m5] + w[:, None] * ac[m5]
        bary[m5, 0] = 1.0 - w
        bary[m5, 2] = w
        done |= m5

    va = d3 * d6 - d5 * d4
    m6 = (~done) & (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    if np.any(m6):
        denom = (d4[m6] - d3[m6]) + (d5[m6] - d6[m6])
        w = (d4[m6] - d3[m6]) / np.maximum(denom, 1e-12)
        out[m6] = b[m6] + w[:, None] * (c[m6] - b[m6])
        bary[m6, 1] = 1.0 - w
        bary[m6, 2] = w
        done |= m6

    rem = ~done
    if np.any(rem):
        denom = 1.0 / np.maximum(va[rem] + vb[rem] + vc[rem], 1e-12)
        v = vb[rem] * denom
        w = vc[rem] * denom
        out[rem] = a[rem] + ab[rem] * v[:, None] + ac[rem] * w[:, None]
        bary[rem, 0] = 1.0 - v - w
        bary[rem, 1] = v
        bary[rem, 2] = w
    return out, bary


def _closest_point_on_tri_batch(p, a, b, c):
    """Backwards-compatible wrapper returning closest points on triangles ``(a, b, c)``."""
    return _closest_point_and_bary_on_tri_batch(p, a, b, c)[0]


class MeshSurfaceIndex:
    """Cached triangle-surface closest-point index (C++17 ``NativeBvh`` with adaptive NumPy grid fallback)."""

    def __init__(self, surf_verts, surf_tris, *, use_native=True):
        import numpy as np

        sv = np.asarray(surf_verts, dtype=np.float64)
        st = np.asarray(surf_tris, dtype=np.int32).reshape(-1, 3) if len(surf_tris) else np.zeros((0, 3), dtype=np.int32)
        self.verts = sv
        if len(sv) == 0 or len(st) == 0:
            self.tris = np.zeros((0, 3), dtype=np.int32)
            self.num_tris = 0
            self._a = self._b = self._c = self._fn = np.zeros((0, 3), dtype=np.float64)
            self._nbvh = None
            self._grid_cache = {}
            return
        a, b, c = sv[st[:, 0]], sv[st[:, 1]], sv[st[:, 2]]
        fn = np.cross(b - a, c - a)
        fn_len = np.linalg.norm(fn, axis=1, keepdims=True)
        ok = fn_len[:, 0] > 1e-12
        self.tris = st[ok]
        self.num_tris = len(self.tris)
        self._a, self._b, self._c = a[ok], b[ok], c[ok]
        self._fn = fn[ok] / fn_len[ok] if self.num_tris else np.zeros((0, 3), dtype=np.float64)
        self._nbvh = try_create_native_bvh(sv, self.tris) if (use_native and self.num_tris > 0) else None
        self._grid_cache = {}
        if self.num_tris > 0:
            self._raw_min = np.minimum(np.minimum(self._a, self._b), self._c)
            self._raw_max = np.maximum(np.maximum(self._a, self._b), self._c)
            self._gmin = self._raw_min.min(axis=0)
            self._gmax = self._raw_max.max(axis=0)

    def close(self):
        if self._nbvh is not None:
            self._nbvh.close()
            self._nbvh = None

    def _get_grid(self, max_search_r):
        import numpy as np

        r_key = round(float(max_search_r), 3)
        cached = self._grid_cache.get(r_key)
        if cached is not None:
            return cached
        t_min = self._raw_min - r_key
        t_max = self._raw_max + r_key
        spans = np.max(t_max - t_min, axis=1)
        cell = max(float(r_key), float(np.percentile(spans, 90)) * 0.75, 0.03)
        inv_c = 1.0 / cell
        c_lo = np.floor(t_min * inv_c).astype(np.int64)
        c_hi = np.floor(t_max * inv_c).astype(np.int64)
        grid, large_tris = {}, []
        for ti in range(self.num_tris):
            x0, y0, z0 = int(c_lo[ti, 0]), int(c_lo[ti, 1]), int(c_lo[ti, 2])
            x1, y1, z1 = int(c_hi[ti, 0]), int(c_hi[ti, 1]), int(c_hi[ti, 2])
            if (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1) > 125:
                # Never silently drop large triangles to centroid-only; test them explicitly as overflow tris.
                large_tris.append(ti)
                continue
            for gx in range(x0, x1 + 1):
                for gy in range(y0, y1 + 1):
                    for gz in range(z0, z1 + 1):
                        grid.setdefault((gx, gy, gz), []).append(ti)
        val = (inv_c, grid, large_tris)
        if len(self._grid_cache) >= 4:
            self._grid_cache.clear()
        self._grid_cache[r_key] = val
        return val

    def query_closest(self, points, max_search_r=0.14):
        """Return ``(nearest_Nx3, tri_idx_N, bary_Nx3, dist_N, hit_mask_N)``."""
        import numpy as np

        pts = np.asarray(points, dtype=np.float64)
        n = len(pts)
        nearest = pts.copy()
        tri_idx = np.full(n, -1, dtype=np.int32)
        bary = np.zeros((n, 3), dtype=np.float64)
        dist = np.full(n, 1e6, dtype=np.float64)
        hit = np.zeros(n, dtype=bool)
        if n == 0 or self.num_tris == 0:
            return nearest, tri_idx, bary, dist, hit

        if self._nbvh is not None:
            near, _norm, sd, t_i, b_c = self._nbvh.query(
                pts, max_radius=float(max_search_r), return_tri=True, return_bary=True,
            )
            hit = t_i >= 0
            return near, t_i, b_c, np.abs(sd), hit

        r = float(max_search_r)
        in_global = np.all((pts >= self._gmin - r) & (pts <= self._gmax + r), axis=1)
        cand_pts = np.flatnonzero(in_global)
        if len(cand_pts) == 0:
            return nearest, tri_idx, bary, dist, hit
        inv_c, grid, large_tris = self._get_grid(r)
        r2_lim = r * r
        for pi in cand_pts:
            p = pts[pi]
            key = (int(math.floor(p[0] * inv_c)), int(math.floor(p[1] * inv_c)), int(math.floor(p[2] * inv_c)))
            tris_c = grid.get(key)
            if tris_c and large_tris:
                cand_list = tris_c + large_tris
            elif tris_c:
                cand_list = tris_c
            elif large_tris:
                cand_list = large_tris
            else:
                continue
            t_arr = np.asarray(cand_list, dtype=np.int32)
            cp, bc = _closest_point_and_bary_on_tri_batch(p, self._a[t_arr], self._b[t_arr], self._c[t_arr])
            diff = p[None, :] - cp
            d2 = np.einsum("ij,ij->i", diff, diff)
            best = int(np.argmin(d2))
            if d2[best] > r2_lim:
                continue
            nearest[pi] = cp[best]
            tri_idx[pi] = int(t_arr[best])
            bary[pi] = bc[best]
            dist[pi] = math.sqrt(max(0.0, float(d2[best])))
            hit[pi] = True
        return nearest, tri_idx, bary, dist, hit


def query_mesh_surface(points, surf_verts, surf_tris, max_search_r=0.06, outward_ref_fn=None, surface_index=None):
    """Triangle surface query returning ``(nearest, outward_norm, signed_dist, hit_mask)``."""
    import numpy as np

    pts = np.asarray(points, dtype=np.float64)
    n = len(pts)
    nearest = pts.copy()
    normals = np.tile(np.array([0.0, -1.0, 0.0]), (n, 1))
    signed = np.full(n, 1e6, dtype=np.float64)
    has_hit = np.zeros(n, dtype=bool)
    if n == 0 or len(surf_tris) == 0 or len(surf_verts) == 0:
        return nearest, normals, signed, has_hit

    idx = surface_index if surface_index is not None else MeshSurfaceIndex(surf_verts, surf_tris)
    try:
        near, ti, _bary, _dist, hit = idx.query_closest(pts, max_search_r=max_search_r)
        if not np.any(hit):
            return nearest, normals, signed, has_hit
        hi = np.flatnonzero(hit)
        nearest[hi] = near[hi]
        has_hit[hi] = True
        if outward_ref_fn is not None:
            _on, o_bn, o_sd = outward_ref_fn(pts[hi])
            _in, i_bn, i_sd = outward_ref_fn(near[hi])
            same_side = np.einsum("ij,ij->i", o_bn, i_bn) >= 0.25
            if not np.any(same_side):
                has_hit[hi] = False
            else:
                bad = hi[~same_side]
                has_hit[bad] = False
                ok_hi = hi[same_side]
                normals[ok_hi] = i_bn[same_side]
                signed[ok_hi] = np.where(
                    i_sd[same_side] <= 0.09,
                    o_sd[same_side] - i_sd[same_side],
                    np.einsum("ij,ij->i", pts[ok_hi] - near[ok_hi], i_bn[same_side]),
                )
        else:
            fn = idx._fn[ti[hi]]
            normals[hi] = fn
            signed[hi] = np.einsum("ij,ij->i", pts[hi] - near[hi], fn)
        return nearest, normals, signed, has_hit
    finally:
        if surface_index is None:
            idx.close()


def project_layer_separation(
    outer_x,
    outer_idx,
    outer_tris,
    inner_x,
    inner_tris,
    sep_m,
    *,
    friction=0.35,
    prev_outer=None,
    inner_yield=0.0,
    inner_cloth_mask=None,
    inner_pin_w=None,
    outward_ref_fn=None,
    surface_index=None,
):
    """Push ``outer_x`` cleanly outside ``inner_x`` by ``sep_m`` along body-outward normals + Coulomb friction."""
    import numpy as np

    if len(outer_idx) == 0 or len(inner_tris) == 0:
        return 0, 0.0
    idx = surface_index if surface_index is not None else MeshSurfaceIndex(inner_x, inner_tris)
    try:
        if outward_ref_fn is not None:
            return project_layer_separation_bsd(
                outer_x, outer_idx, outer_tris, inner_x, idx, sep_m, outward_ref_fn,
                friction=friction, prev_outer=prev_outer, inner_yield=inner_yield,
                inner_cloth_mask=inner_cloth_mask, inner_pin_w=inner_pin_w,
            )
        near, norm, sd, hit_mask = query_mesh_surface(
            outer_x[outer_idx], inner_x, inner_tris, max_search_r=max(0.08, sep_m * 6.0), surface_index=idx,
        )
        if not np.any(hit_mask):
            return 0, 0.0
        pen_band = hit_mask & (sd < sep_m)
        clipped = int(np.count_nonzero(hit_mask & (sd < -1e-4)))
        pen_vals = -sd[hit_mask & (sd < 0.0)]
        max_pen_m = float(np.max(pen_vals)) if len(pen_vals) else 0.0
        if np.any(pen_band):
            hi = outer_idx[pen_band]
            outer_x[hi] = near[pen_band] + norm[pen_band] * sep_m
        return clipped, max_pen_m
    finally:
        if surface_index is None:
            idx.close()
