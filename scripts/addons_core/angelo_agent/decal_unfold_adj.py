# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Oriented manifold edge adjacency and local subset extraction for Conform decals (pure NumPy, Blender-free).

Split from ``decal_unfold`` to stay within the 500-line module budget; ``decal_unfold`` re-exports
``MeshAdjacency``, ``build_adjacency`` and ``build_local_adjacency``.

* NaN/Inf vertices are filtered before int64 quantization (zero platform-divergent UB).
* Same-winding duplicate triangles are deduplicated so coincident exports stay manifold.
* Oriented half-edge pairing matches opposite-direction edges on distinct triangles AND resolves
  double-sided curved shells (run length 4 = two back-to-back pairs) so front connects strictly to
  front and back strictly to back past 90 deg up to 360 deg without crossing sides.
* ``build_local_adjacency`` builds O(footprint) adjacency on huge (>50k tri) hosts without sorting the
  entire mesh.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

LOCAL_ADJ_THRESHOLD = 50_000


@dataclass(frozen=True)
class MeshAdjacency:
    """Per-triangle edge connectivity and unit normals for a triangulated world surface.

    For triangle ``t`` with corners ``(0, 1, 2)``:
    - edge 0 is ``(0, 1)`` opposite corner 2
    - edge 1 is ``(1, 2)`` opposite corner 0
    - edge 2 is ``(2, 0)`` opposite corner 1
    ``neighbor_tri[t, e]`` is the adjacent triangle across edge ``e`` (or ``-1`` on boundary).
    ``neighbor_edge[t, e]`` is that adjacent triangle's matching edge index (or ``-1``).
    ``welded_vertices[t, k]`` is the spatially-welded vertex id (healing UV-seam splits).
    """

    neighbor_tri: np.ndarray
    neighbor_edge: np.ndarray
    tri_normals: np.ndarray
    welded_vertices: np.ndarray


def _dedupe_same_winding(welded_tris, valid_tri):
    """Return boolean mask keeping only the first copy of any exact same-winding duplicate triangle."""
    keep = valid_tri.copy()
    idx = np.nonzero(valid_tri)[0]
    if len(idx) <= 1:
        return keep
    v = welded_tris[idx]
    # Canonical cyclic rotation starting at the smallest vertex id preserves winding direction!
    a, b, c = v[:, 0], v[:, 1], v[:, 2]
    # Non-degenerate triangle has 3 distinct welded vertices.
    distinct = (a != b) & (b != c) & (c != a)
    keep[idx[~distinct]] = False
    idx = idx[distinct]
    if len(idx) <= 1:
        return keep
    v = welded_tris[idx]
    a, b, c = v[:, 0], v[:, 1], v[:, 2]
    m0 = (a <= b) & (a <= c)
    m1 = (~m0) & (b <= c)
    r0 = np.where(m0, a, np.where(m1, b, c))
    r1 = np.where(m0, b, np.where(m1, c, a))
    r2 = np.where(m0, c, np.where(m1, a, b))
    keys = np.empty(len(idx), dtype=[("v0", np.int64), ("v1", np.int64), ("v2", np.int64)])
    keys["v0"], keys["v1"], keys["v2"] = r0, r1, r2
    order = np.argsort(keys, kind="stable")
    s_keys = keys[order]
    dup = np.zeros(len(idx), dtype=bool)
    dup[1:] = s_keys[1:] == s_keys[:-1]
    if np.any(dup):
        keep[idx[order[dup]]] = False
    return keep


def _pair_half_edges(v_tris, welded_tris, mask, neighbor_tri, neighbor_edge):
    """Pair unmatched oriented half-edges sharing an undirected edge without crossing back-faces or T-junctions."""
    ts, es = np.nonzero(mask)
    if len(ts) == 0:
        return
    a = v_tris[ts, es]
    b = v_tris[ts, (es + 1) % 3]
    valid = a != b
    ts, es, a, b = ts[valid], es[valid], a[valid], b[valid]
    if len(ts) == 0:
        return
    lo = np.minimum(a, b)
    hi = np.maximum(a, b)
    fwd = a < b
    opp_w = welded_tris[ts, (es + 2) % 3]

    keys = np.empty(len(ts), dtype=[("lo", np.int64), ("hi", np.int64)])
    keys["lo"] = lo
    keys["hi"] = hi
    order = np.argsort(keys, kind="stable")
    s_keys = keys[order]
    s_ts = ts[order]
    s_es = es[order]
    s_fwd = fwd[order]
    s_opp = opp_w[order]

    diff = np.empty(len(s_keys) + 1, dtype=bool)
    diff[0] = True
    diff[-1] = True
    if len(s_keys) > 1:
        diff[1:-1] = s_keys[1:] != s_keys[:-1]
    starts = np.nonzero(diff)[0]
    run_lens = np.diff(starts)

    # Case 1: Standard single-sided manifold edge (run length == 2).
    # Require opposite half-edge direction (consistent orientation) and distinct 3rd welded vertex
    # so a triangle never pairs with its own opposite-winding back face on an open double-sided rim.
    p2 = starts[:-1][run_lens == 2]
    if len(p2):
        t0, e0, f0, o0 = s_ts[p2], s_es[p2], s_fwd[p2], s_opp[p2]
        t1, e1, f1, o1 = s_ts[p2 + 1], s_es[p2 + 1], s_fwd[p2 + 1], s_opp[p2 + 1]
        ok = (t0 != t1) & (f0 != f1) & (o0 != o1)
        t0, e0, t1, e1 = t0[ok], e0[ok], t1[ok], e1[ok]
        neighbor_tri[t0, e0] = t1
        neighbor_edge[t0, e0] = e1
        neighbor_tri[t1, e1] = t0
        neighbor_edge[t1, e1] = e0

    # Case 2: Double-sided curved shell interior edge (run length == 4 = two back-to-back pairs).
    # Front A (lo->hi, opp=oA) pairs uniquely with front B (hi->lo, opp=oB != oA), and
    # back A' (hi->lo, opp=oA) pairs uniquely with back B' (lo->hi, opp=oB != oA).
    p4 = starts[:-1][run_lens == 4]
    if len(p4):
        idx4 = p4[:, None] + np.arange(4, dtype=np.int64)[None, :]
        t4 = s_ts[idx4]
        e4 = s_es[idx4]
        f4 = s_fwd[idx4]
        o4 = s_opp[idx4]
        # Must have exactly two fwd=True and two fwd=False entries.
        two_two = f4.sum(axis=1) == 2
        if np.any(two_two):
            t4, e4, f4, o4 = t4[two_two], e4[two_two], f4[two_two], o4[two_two]
            # Partition each row into its 2 fwd=True and 2 fwd=False slots (vectorized via argsort on bool).
            part = np.argsort(f4.astype(np.int8), axis=1, kind="stable")
            rows = np.arange(len(t4))[:, None]
            t4, e4, o4 = t4[rows, part], e4[rows, part], o4[rows, part]
            # Columns 0, 1 are fwd=False (rev0, rev1); columns 2, 3 are fwd=True (fwd0, fwd1).
            r0_t, r0_e, r0_o = t4[:, 0], e4[:, 0], o4[:, 0]
            r1_t, r1_e, r1_o = t4[:, 1], e4[:, 1], o4[:, 1]
            f0_t, f0_e, f0_o = t4[:, 2], e4[:, 2], o4[:, 2]
            f1_t, f1_e, f1_o = t4[:, 3], e4[:, 3], o4[:, 3]
            # Valid double-sided pair: two distinct third vertices {oA, oB} mirrored across fwd and rev.
            same_pair_a = (f0_o == r0_o) & (f1_o == r1_o) & (f0_o != f1_o)
            same_pair_b = (f0_o == r1_o) & (f1_o == r0_o) & (f0_o != f1_o)
            valid4 = same_pair_a | same_pair_b
            if np.any(valid4):
                # Pair each fwd with the rev whose 3rd vertex differs (the same-side neighbor across the edge!).
                m_a = same_pair_a[valid4]
                fa_t, fa_e = f0_t[valid4], f0_e[valid4]
                fb_t, fb_e = f1_t[valid4], f1_e[valid4]
                # When f0 matches r0 (back-face), f0's front neighbor is r1, and f1's neighbor is r0.
                na_t = np.where(m_a, r1_t[valid4], r0_t[valid4])
                na_e = np.where(m_a, r1_e[valid4], r0_e[valid4])
                nb_t = np.where(m_a, r0_t[valid4], r1_t[valid4])
                nb_e = np.where(m_a, r0_e[valid4], r1_e[valid4])
                ok_a = fa_t != na_t
                neighbor_tri[fa_t[ok_a], fa_e[ok_a]] = na_t[ok_a]
                neighbor_edge[fa_t[ok_a], fa_e[ok_a]] = na_e[ok_a]
                neighbor_tri[na_t[ok_a], na_e[ok_a]] = fa_t[ok_a]
                neighbor_edge[na_t[ok_a], na_e[ok_a]] = fa_e[ok_a]
                ok_b = fb_t != nb_t
                neighbor_tri[fb_t[ok_b], fb_e[ok_b]] = nb_t[ok_b]
                neighbor_edge[fb_t[ok_b], fb_e[ok_b]] = nb_e[ok_b]
                neighbor_tri[nb_t[ok_b], nb_e[ok_b]] = fb_t[ok_b]
                neighbor_edge[nb_t[ok_b], nb_e[ok_b]] = fb_e[ok_b]


def build_adjacency(triangles, tri_vertices=None, weld_eps=1e-6):
    """Build oriented manifold edge adjacency across ``triangles`` ((T, 3, 3) float64 world positions).

    Matches shared topological edges first, then heals boundary UV-seam splits by matching
    boundary half-edges whose 3D endpoints coincide within ``weld_eps``. Resolves double-sided
    curved sheets cleanly without crossing front/back, deduplicates same-winding copies, and
    keeps true T-junctions as boundaries.
    """
    triangles = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
    count = len(triangles)
    if count == 0:
        empty_i = np.empty((0, 3), dtype=np.int64)
        return MeshAdjacency(empty_i, empty_i, np.empty((0, 3), dtype=np.float64), empty_i)

    finite_tri = np.all(np.isfinite(triangles), axis=(1, 2))
    safe_tris = np.where(finite_tri[:, None, None], triangles, 0.0)
    e01 = safe_tris[:, 1] - safe_tris[:, 0]
    e02 = safe_tris[:, 2] - safe_tris[:, 0]
    normals = np.cross(e01, e02)
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    valid_n = finite_tri[:, None] & np.isfinite(lengths) & (lengths > 1e-20)
    normals = np.where(valid_n, normals / np.where(valid_n, lengths, 1.0), 0.0)

    # Quantized spatial vertex IDs (only finite coordinates reach int64 conversion: zero NaN UB).
    flat_pts = safe_tris.reshape(-1, 3)
    inv_eps = 1.0 / max(float(weld_eps), 1e-12)
    qpts = np.round(np.clip(flat_pts * inv_eps, -1e15, 1e15)).astype(np.int64)
    qview = np.ascontiguousarray(qpts).view(np.dtype([("x", np.int64), ("y", np.int64), ("z", np.int64)])).ravel()
    _, welded_flat = np.unique(qview, return_inverse=True)
    welded_tris = welded_flat.reshape(count, 3).astype(np.int64)

    active = _dedupe_same_winding(welded_tris, valid_n[:, 0])
    # Zero deactivated duplicate normals so seed selection and BFS never start on an unpaired duplicate copy.
    normals = np.where(active[:, None], normals, 0.0)
    topo_tris = welded_tris if tri_vertices is None else np.asarray(tri_vertices, dtype=np.int64).reshape(count, 3)

    neighbor_tri = np.full((count, 3), -1, dtype=np.int64)
    neighbor_edge = np.full((count, 3), -1, dtype=np.int64)

    active_mask = np.broadcast_to(active[:, None], (count, 3))
    # Pass 1: exact topological vertex indices.
    _pair_half_edges(topo_tris, welded_tris, active_mask, neighbor_tri, neighbor_edge)
    # Pass 2: boundary-only spatial weld (heals UV-seam splits from glTF/FBX imports).
    if tri_vertices is not None:
        _pair_half_edges(welded_tris, welded_tris, active_mask & (neighbor_tri < 0), neighbor_tri, neighbor_edge)

    return MeshAdjacency(neighbor_tri, neighbor_edge, normals, welded_tris)


def build_local_adjacency(triangles, tri_vertices, center, radius, bounds=None, weld_eps=1e-6):
    """Build O(footprint) adjacency on the subset of ``triangles`` touching the box ``[center-radius, center+radius]``.

    Returns ``(subset_indices, sub_triangles, sub_adjacency)``; callers map local chart indices back with
    ``subset_indices[local_idx]``.
    """
    center = np.asarray(center, dtype=np.float64).reshape(3)
    r = max(float(radius), 1e-3)
    low, high = center - r, center + r
    if bounds is not None:
        tmin, tmax = bounds
    else:
        tmin = triangles.min(axis=1)
        tmax = triangles.max(axis=1)
    near = np.all((tmin <= high) & (tmax >= low), axis=1)
    subset = np.nonzero(near)[0].astype(np.int64)
    sub_tris = triangles[subset]
    sub_tv = tri_vertices[subset] if tri_vertices is not None else None
    sub_adj = build_adjacency(sub_tris, tri_vertices=sub_tv, weld_eps=weld_eps)
    return subset, sub_tris, sub_adj


def _seed_frame(box_to_world, seed_normal):
    """Return ``(frame_u, frame_w, expected_sign)`` orthogonal to ``seed_normal`` from ``box_to_world``."""
    n = np.asarray(seed_normal, dtype=np.float64)
    n = n / max(float(np.linalg.norm(n)), 1e-30)

    bx = np.asarray(box_to_world[:3, 0], dtype=np.float64)
    by = np.asarray(box_to_world[:3, 1], dtype=np.float64)
    det_sign = -1 if float(np.linalg.det(box_to_world[:3, :3])) < 0.0 else 1

    u = bx - float(bx @ n) * n
    u_len = float(np.linalg.norm(u))
    if u_len < 1e-12:
        u = np.cross(by, n) if det_sign > 0 else np.cross(n, by)
        u_len = float(np.linalg.norm(u))
    if u_len < 1e-12:
        fallback = np.array([1.0, 0.0, 0.0]) if abs(n[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        u = fallback - float(fallback @ n) * n
        u_len = float(np.linalg.norm(u))
    u = u / max(u_len, 1e-30)

    w_rh = np.cross(n, u)
    w_rh /= max(float(np.linalg.norm(w_rh)), 1e-30)
    by_proj = by - float(by @ n) * n
    if float(np.linalg.norm(by_proj)) > 1e-12:
        w = w_rh if float(by_proj @ w_rh) >= 0.0 else -w_rh
    else:
        w = w_rh if det_sign > 0 else -w_rh
    expected_sign = 1 if float(np.cross(u, w) @ n) >= 0.0 else -1
    return u, w, expected_sign


def _closest_on_triangle(corners, point):
    """Exact closest point on 3D triangle ``corners`` ((3, 3)) to ``point`` (Ericson 5.1.5, Blender-free)."""
    a, b, c = corners[0], corners[1], corners[2]
    ab, ac, ap = b - a, c - a, point - a
    d1, d2 = float(ab @ ap), float(ac @ ap)
    if d1 <= 0.0 and d2 <= 0.0:
        return a.copy()
    bp = point - b
    d3, d4 = float(ab @ bp), float(ac @ bp)
    if d3 >= 0.0 and d4 <= d3:
        return b.copy()
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        return a + (d1 / max(d1 - d3, 1e-30)) * ab
    cp = point - c
    d5, d6 = float(ab @ cp), float(ac @ cp)
    if d6 >= 0.0 and d5 <= d6:
        return c.copy()
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        return a + (d2 / max(d2 - d6, 1e-30)) * ac
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        return b + ((d4 - d3) / max((d4 - d3) + (d5 - d6), 1e-30)) * (c - b)
    denom = max(va + vb + vc, 1e-30)
    return a + ab * (vb / denom) + ac * (vc / denom)


def _find_seed_triangle(triangles, normals, box_to_world, max_angle_cos, seed_hint=None):
    """Locate the seed triangle and seed point directly under ``box_to_world`` origin."""
    origin = np.asarray(box_to_world[:3, 3], dtype=np.float64)
    facing = np.asarray(box_to_world[:3, 2], dtype=np.float64)
    facing = facing / max(float(np.linalg.norm(facing)), 1e-30)
    if not (np.all(np.isfinite(origin)) and np.all(np.isfinite(facing))):
        return None

    if seed_hint is not None:
        s_tri, s_pt = int(seed_hint[0]), np.asarray(seed_hint[1], dtype=np.float64)
        if 0 <= s_tri < len(triangles) and float(np.linalg.norm(normals[s_tri])) > 1e-12:
            if float(normals[s_tri] @ facing) >= min(max_angle_cos, 0.0):
                return s_tri, s_pt

    try:
        world_to_box = np.linalg.inv(box_to_world)
    except np.linalg.LinAlgError:
        return None
    size = np.linalg.norm(box_to_world[:3, :3], axis=0)
    search_r = max(float(max(size[0], size[1])) * 0.75, float(size[2]), 1e-3)
    finite_tri = np.all(np.isfinite(triangles), axis=(1, 2))
    safe = np.where(finite_tri[:, None, None], triangles, 0.0)
    tmin = safe.min(axis=1)
    tmax = safe.max(axis=1)
    near = finite_tri & np.all((tmin <= origin + search_r) & (tmax >= origin - search_r), axis=1)
    dots = normals @ facing
    usable = near & (np.linalg.norm(normals, axis=1) > 1e-12) & (dots >= max(0.0, max_angle_cos if max_angle_cos > 0 else 0.0))
    cands = np.nonzero(usable)[0]
    if len(cands) == 0:
        cands = np.nonzero(near & (np.linalg.norm(normals, axis=1) > 1e-12) & (dots >= -0.25))[0]
    if len(cands) == 0:
        return None

    if len(cands) > 64:
        c_min, c_max = tmin[cands], tmax[cands]
        dx = np.maximum(0.0, np.maximum(c_min - origin, origin - c_max))
        adists2 = np.einsum("ij,ij->i", dx, dx)
        cands = cands[np.argpartition(adists2, 64)[:64]]

    best_tri, best_pt, best_score = -1, None, float("inf")
    for idx in cands:
        tri_i = int(idx)
        pt = _closest_on_triangle(triangles[tri_i], origin)
        bpt = world_to_box[:3, :3] @ pt + world_to_box[:3, 3]
        dist = float(np.linalg.norm(pt - origin))
        facing_pen = 0.0 if dots[tri_i] >= 0.0 else 10.0 * search_r
        axis_dist = math.hypot(float(bpt[0]), float(bpt[1])) * 0.25 * float(max(size[0], size[1]))
        score = dist + axis_dist + facing_pen
        if score < best_score:
            best_score, best_tri, best_pt = score, tri_i, pt
    if best_tri < 0:
        return None
    return best_tri, best_pt
