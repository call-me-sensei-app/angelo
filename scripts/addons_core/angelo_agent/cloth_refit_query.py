# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fast batched body/surface collision queries, pseudo-normal SDF, temporal culling & lining detection.

Uses ``deformable_bvh_bridge.NativeBvh`` (multi-threaded C++17 BVH + exact Baerentzen-Aanaes
angle-weighted vertex/edge/face pseudo-normals) whenever bundled, falling back transparently to
Blender ``BVHTree`` with angle-weighted crease-sign correction and skip-if-far temporal culling.
Lazy-imports ``numpy``; imports NO ``bpy`` at module level.
"""

import math

from .deformable_bvh_bridge import try_create_native_bvh


def extract_bend_pairs_np(tris, cloth_mask=None):
    """Vectorized NumPy extraction of interior opposite-vertex pairs ``(B, 2)`` across shared tri edges."""
    import numpy as np

    if len(tris) == 0:
        return np.zeros((0, 2), dtype=np.int32)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    if cloth_mask is not None:
        cm = np.asarray(cloth_mask, dtype=bool)
        t = t[cm[t[:, 0]] & cm[t[:, 1]] & cm[t[:, 2]]]
    if len(t) == 0:
        return np.zeros((0, 2), dtype=np.int32)

    u = np.concatenate([t[:, 0], t[:, 1], t[:, 2]])
    v = np.concatenate([t[:, 1], t[:, 2], t[:, 0]])
    opp = np.concatenate([t[:, 2], t[:, 0], t[:, 1]])
    e0 = np.minimum(u, v)
    e1 = np.maximum(u, v)

    order = np.lexsort((opp, e1, e0))
    e0_s, e1_s, opp_s = e0[order], e1[order], opp[order]
    same = (e0_s[1:] == e0_s[:-1]) & (e1_s[1:] == e1_s[:-1]) & (opp_s[1:] != opp_s[:-1])
    if not np.any(same):
        return np.zeros((0, 2), dtype=np.int32)
    # Emit each shared interior edge once (first pair per unique edge for manifold + non-manifold safety).
    idx = np.flatnonzero(same)
    keep = np.ones(len(idx), dtype=bool)
    if len(idx) > 1:
        keep[1:] = (e0_s[idx[1:]] != e0_s[idx[:-1]]) | (e1_s[idx[1:]] != e1_s[idx[:-1]])
    idx = idx[keep]
    return np.column_stack([opp_s[idx], opp_s[idx + 1]]).astype(np.int32)


def compute_angle_weighted_vertex_normals(verts, tris):
    """Angle-weighted vertex pseudo-normals ``(N, 3)`` for exact crease sign queries."""
    import numpy as np

    n = len(verts)
    out = np.zeros((n, 3), dtype=np.float64)
    if n == 0 or len(tris) == 0:
        return out
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    p0, p1, p2 = verts[t[:, 0]], verts[t[:, 1]], verts[t[:, 2]]
    e01, e02 = p1 - p0, p2 - p0
    e12 = p2 - p1
    fn = np.cross(e01, e02)
    fl = np.linalg.norm(fn, axis=1, keepdims=True)
    ok = fl[:, 0] > 1e-10
    if not np.any(ok):
        return out
    fn = fn[ok] / fl[ok]
    t = t[ok]
    e01, e02, e12 = e01[ok], e02[ok], e12[ok]

    def _angle(a, b):
        la = np.linalg.norm(a, axis=1)
        lb = np.linalg.norm(b, axis=1)
        denom = np.maximum(la * lb, 1e-12)
        c = np.clip(np.einsum("ij,ij->i", a, b) / denom, -1.0, 1.0)
        return np.arccos(c)

    a0 = _angle(e01, e02)
    a1 = _angle(e12, -e01)
    a2 = _angle(-e02, -e12)
    vi = np.concatenate((t[:, 0], t[:, 1], t[:, 2]))
    vw = np.concatenate((fn * a0[:, None], fn * a1[:, None], fn * a2[:, None]), axis=0)
    for c in range(3):
        out[:, c] = np.bincount(vi, weights=vw[:, c], minlength=n)
    lens = np.linalg.norm(out, axis=1, keepdims=True)
    nz = lens[:, 0] > 1e-10
    out[nz] /= lens[nz]
    return out


def make_bvh_body_query(body_bvh, center_xy=(0.0, 0.0), *, body_verts=None, body_tris=None):
    """Wrap a Blender ``BVHTree`` into ``query(points_Nx3) -> (nearest, normals, signed_dist)``."""
    cx, cy = float(center_xy[0]), float(center_xy[1])
    v_pnorm = None
    b_tris_arr = None
    b_verts_arr = None
    if body_verts is not None and body_tris is not None and len(body_tris) > 0:
        import numpy as np
        b_verts_arr = np.asarray(body_verts, dtype=np.float64)
        b_tris_arr = np.asarray(body_tris, dtype=np.int32).reshape(-1, 3)
        v_pnorm = compute_angle_weighted_vertex_normals(b_verts_arr, b_tris_arr)

    def _query(points):
        import numpy as np
        from mathutils import Vector

        pts = np.asarray(points, dtype=np.float64)
        n = len(pts)
        if n == 0:
            return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.float64), np.zeros(0, dtype=np.float64)
        if not np.all(np.isfinite(pts)):
            raise ValueError("Cloth query received non-finite vertex coordinates")
        if body_bvh is None:
            raise ValueError("Target body collision surface has no valid faces")
        nearest = np.empty((n, 3), dtype=np.float64)
        normals = np.empty((n, 3), dtype=np.float64)
        signed = np.empty(n, dtype=np.float64)
        find = body_bvh.find_nearest
        for i in range(n):
            px, py, pz = float(pts[i, 0]), float(pts[i, 1]), float(pts[i, 2])
            loc, norm, tri_idx, dist = find(Vector((px, py, pz)))
            if loc is None:
                raise ValueError("Target body collision surface returned no nearest face")
            lx, ly, lz = float(loc.x), float(loc.y), float(loc.z)
            nx, ny, nz = float(norm.x), float(norm.y), float(norm.z)
            if not all(math.isfinite(val) for val in (lx, ly, lz, nx, ny, nz)):
                raise ValueError("Target body collision query returned non-finite geometry")
            nlen = (nx * nx + ny * ny + nz * nz) ** 0.5
            dx, dy, dz = px - lx, py - ly, pz - lz
            dlen = (dx * dx + dy * dy + dz * dz) ** 0.5
            if nlen < 1e-6:
                if dlen > 1e-9:
                    nx, ny, nz = dx / dlen, dy / dlen, dz / dlen
                else:
                    rlen = math.hypot(px - cx, py - cy)
                    nx, ny, nz = ((px - cx) / rlen, (py - cy) / rlen, 0.0) if rlen > 1e-6 else (0.0, -1.0, 0.0)
            else:
                nx, ny, nz = nx / nlen, ny / nlen, nz / nlen

            # Correct edge/vertex crease normal sign using angle-weighted vertex pseudo-normals when available.
            if v_pnorm is not None and tri_idx is not None and 0 <= tri_idx < len(b_tris_arr) and dlen > 1e-8:
                i0, i1, i2 = int(b_tris_arr[tri_idx, 0]), int(b_tris_arr[tri_idx, 1]), int(b_tris_arr[tri_idx, 2])
                a, b, c = b_verts_arr[i0], b_verts_arr[i1], b_verts_arr[i2]
                # Check if closest point sits on a vertex or edge (dist to corner or edge small).
                d0 = math.dist((lx, ly, lz), (a[0], a[1], a[2]))
                d1 = math.dist((lx, ly, lz), (b[0], b[1], b[2]))
                d2 = math.dist((lx, ly, lz), (c[0], c[1], c[2]))
                pn = None
                if d0 < 1e-5:
                    pn = v_pnorm[i0]
                elif d1 < 1e-5:
                    pn = v_pnorm[i1]
                elif d2 < 1e-5:
                    pn = v_pnorm[i2]
                else:
                    # Interpolate smooth vertex pseudo-normal only when query is nearly perpendicular to face normal.
                    fdot = abs((dx * nx + dy * ny + dz * nz) / dlen)
                    if fdot < 0.75:
                        pn = v_pnorm[i0] + v_pnorm[i1] + v_pnorm[i2]
                if pn is not None:
                    pnl = math.sqrt(float(pn[0] * pn[0] + pn[1] * pn[1] + pn[2] * pn[2]))
                    if pnl > 1e-6:
                        nx, ny, nz = float(pn[0]) / pnl, float(pn[1]) / pnl, float(pn[2]) / pnl

            nearest[i] = (lx, ly, lz)
            normals[i] = (nx, ny, nz)
            dproj = dx * nx + dy * ny + dz * nz
            signed[i] = (dlen if dproj >= 0.0 else -dlen) if dlen > 1e-9 else 0.0
        return nearest, normals, signed

    _query.backend = "BLENDER_BVH"
    return _query


def make_fast_body_query(body_verts, body_tris, *, body_bvh=None, center_xy=(0.0, 0.0), use_native=True):
    """Build the fastest available body query: C++17 batched ``NativeBvh`` with ``BVHTree`` fallback."""
    import numpy as np

    bv = np.asarray(body_verts, dtype=np.float64)
    bt = np.asarray(body_tris, dtype=np.int32).reshape(-1, 3) if len(body_tris) else np.zeros((0, 3), dtype=np.int32)
    nbvh = try_create_native_bvh(bv, bt) if (use_native and len(bv) > 0 and len(bt) > 0) else None
    if nbvh is not None:
        def _native_query(points):
            return nbvh.query(points, max_radius=0.0)

        _native_query.backend = "NATIVE_BVH"
        _native_query.native_bvh = nbvh
        _native_query.close = nbvh.close
        return _native_query

    if body_bvh is None:
        from mathutils import Vector
        from mathutils.bvhtree import BVHTree

        b_vecs = [Vector(p) for p in bv.tolist()]
        body_bvh = BVHTree.FromPolygons(b_vecs, bt.tolist(), all_triangles=True) if len(bt) else None
    q = make_bvh_body_query(body_bvh, center_xy=center_xy, body_verts=bv, body_tris=bt)
    q.native_bvh = None
    q.close = lambda: None
    return q


class TemporalBodyQueryCache:
    """Skip-if-far temporal cache for body queries across XPBD substeps.

    If a vertex had signed distance ``sd_last`` and has moved at most ``disp`` since its last query,
    its true distance to the body is guaranteed >= ``sd_last - disp`` by the triangle inequality.
    Any vertex whose lower bound exceeds ``margin`` is skipped without calling ``base_query``.
    """

    def __init__(self, base_query, n_verts):
        import numpy as np

        self._base = base_query
        self._n = int(n_verts)
        self._has = np.zeros(self._n, dtype=bool)
        self._last_x = np.zeros((self._n, 3), dtype=np.float64)
        self._near = np.zeros((self._n, 3), dtype=np.float64)
        self._norm = np.tile(np.array([0.0, -1.0, 0.0]), (self._n, 1))
        self._sd = np.full(self._n, -1.0, dtype=np.float64)

    def query_subset(self, x_all, idx, margin_arr_or_scalar):
        import numpy as np

        if len(idx) == 0:
            return np.zeros((0, 3)), np.zeros((0, 3)), np.zeros(0)
        pts = x_all[idx]
        if getattr(self._base, "backend", "") == "NATIVE_BVH":
            near, norm, sd = self._base(pts)
            self._last_x[idx] = pts
            self._near[idx] = near
            self._norm[idx] = norm
            self._sd[idx] = sd
            self._has[idx] = True
            return near, norm, sd

        disp = np.linalg.norm(pts - self._last_x[idx], axis=1)
        need = (~self._has[idx]) | ((self._sd[idx] - disp) < (margin_arr_or_scalar + 0.002))
        if np.any(need):
            ni = idx[need]
            q_near, q_norm, q_sd = self._base(x_all[ni])
            self._last_x[ni] = x_all[ni]
            self._near[ni] = q_near
            self._norm[ni] = q_norm
            self._sd[ni] = q_sd
            self._has[ni] = True
        return self._near[idx].copy(), self._norm[idx].copy(), self._sd[idx].copy()


def resolve_trapped_contacts(x, edges, pending, query, margin, extra=None):
    """Escape opposing contact normals using short steps along the incident fabric.

    Projecting straight out of the arm may land inside the chest and vice
    versa. Probe along each edge to an outside neighbor, then take the
    smallest verified move meeting the clearance. Do not drag rigid trim,
    or jump to another panel. Reserve half an edge for tangential motion
    and the requested gap for the final outward push.
    """
    import numpy as np

    if not len(edges) or not len(pending):
        return
    pending = np.asarray(pending, dtype=np.intp)
    _, _, sd = query(x[pending])
    trapped = np.zeros(len(x), dtype=bool)
    trapped[pending[sd < 0.0]] = True
    if not np.any(trapped):
        return
    a, b = edges.T
    crossing = trapped[a] ^ trapped[b]
    a, b = a[crossing], b[crossing]
    if not len(a):
        return
    i, j = np.where(trapped[a], a, b), np.where(trapped[a], b, a)
    for fraction in (0.125, 0.25, 0.5):
        delta = x[j] - x[i]
        trial = x[i] + fraction * delta
        clearance = margin if extra is None else margin + extra[i]
        _, normal, distance = query(trial)
        trial += normal * np.maximum(0.0, clearance - distance)[:, None]
        _, _, distance = query(trial)
        step = np.linalg.norm(trial - x[i], axis=1)
        limit = 0.5 * np.linalg.norm(delta, axis=1) + clearance
        valid = (distance >= clearance - 1e-6) & (step <= limit)
        if not np.any(valid):
            continue
        order = np.flatnonzero(valid)
        order = order[np.argsort(step[order], kind="stable")]
        resolved, first = np.unique(i[order], return_index=True)
        x[resolved] = trial[order[first]]
        trapped[resolved] = False
        keep = trapped[i]
        if not np.any(keep):
            return
        i, j = i[keep], j[keep]


def detect_double_walled_lining(verts, tris, body_query, cloth_mask=None):
    """Detect solidified / double-walled inner lining vertices and pair them with outer shell thickness.

    Returns ``(lining_mask_bool, outer_partner_idx_int32, rest_thickness_m_f64)``.
    Inner-lining vertices have normals opposing the body normal (``dot < -0.35``) while an outer
    garment vertex (with ``dot > +0.35``) sits closely along ``+body_normal`` within 1..24 mm.
    """
    import numpy as np

    n = len(verts)
    lining_mask = np.zeros(n, dtype=bool)
    partner = np.full(n, -1, dtype=np.int32)
    thickness = np.zeros(n, dtype=np.float64)
    if n < 8 or len(tris) < 4:
        return lining_mask, partner, thickness

    cm = np.ones(n, dtype=bool) if cloth_mask is None else np.asarray(cloth_mask, dtype=bool)
    c_idx = np.flatnonzero(cm)
    if len(c_idx) < 8:
        return lining_mask, partner, thickness

    # Compute area-weighted garment vertex normals
    v0, v1, v2 = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    gn = np.zeros((n, 3), dtype=np.float64)
    for col in range(3):
        np.add.at(gn, tris[:, col], fn)
    gl = np.linalg.norm(gn, axis=1, keepdims=True)
    ok_g = gl[:, 0] > 1e-10
    gn[ok_g] /= gl[ok_g]

    _near, bnorm, _sd = body_query(verts[c_idx])
    dots = np.einsum("ij,ij->i", gn[c_idx], bnorm)
    in_local = np.flatnonzero(dots < -0.35)
    out_local = np.flatnonzero(dots > 0.35)
    if len(in_local) < 3 or len(out_local) < 3:
        return lining_mask, partner, thickness

    in_idx = c_idx[in_local]
    out_idx = c_idx[out_local]
    # Spatial hash on outer vertices (cell = 24 mm) to pair each inner-lining vert with its outer shell in O(N).
    cell = 0.024
    inv_c = 1.0 / cell
    o_coords = np.floor(verts[out_idx] * inv_c).astype(np.int64)
    grid = {}
    for k, ovi in enumerate(out_idx):
        key = (int(o_coords[k, 0]), int(o_coords[k, 1]), int(o_coords[k, 2]))
        grid.setdefault(key, []).append(int(ovi))

    i_coords = np.floor(verts[in_idx] * inv_c).astype(np.int64)
    out_bn_map = {int(out_idx[j]): bnorm[out_local[j]] for j in range(len(out_idx))}
    for k, ivi in enumerate(in_idx):
        cx, cy, cz = int(i_coords[k, 0]), int(i_coords[k, 1]), int(i_coords[k, 2])
        bn = bnorm[in_local[k]]
        gn_i = gn[ivi]
        p_in = verts[ivi]
        best_d2 = 0.024 * 0.024
        best_o = -1
        best_t = 0.0
        for ox in (-1, 0, 1):
            for oy in (-1, 0, 1):
                for oz in (-1, 0, 1):
                    bucket = grid.get((cx + ox, cy + oy, cz + oz))
                    if not bucket:
                        continue
                    for ovi in bucket:
                        # True double-walled lining pairs have opposing shell normals and matching body hemisphere.
                        gn_o = gn[ovi]
                        if float(gn_i[0] * gn_o[0] + gn_i[1] * gn_o[1] + gn_i[2] * gn_o[2]) > -0.45:
                            continue
                        bn_o = out_bn_map[ovi]
                        if float(bn[0] * bn_o[0] + bn[1] * bn_o[1] + bn[2] * bn_o[2]) < 0.50:
                            continue
                        dv = verts[ovi] - p_in
                        along = float(dv[0] * bn[0] + dv[1] * bn[1] + dv[2] * bn[2])
                        if along < 0.0004 or along > 0.024:
                            continue
                        d2 = float(dv[0] * dv[0] + dv[1] * dv[1] + dv[2] * dv[2])
                        if d2 >= best_d2 or along * along < 0.4225 * d2:
                            continue
                        best_d2 = d2
                        best_o = ovi
                        best_t = along
        if best_o >= 0:
            lining_mask[ivi] = True
            partner[ivi] = best_o
            thickness[ivi] = best_t
    return lining_mask, partner, thickness
