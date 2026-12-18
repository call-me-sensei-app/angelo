# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy cranial cap, scalp growth-zone extraction, geodesic flow field, and macro-lock clustering."""

import heapq
import math

import numpy as np

from .mesh_to_hair_split import SpatialGrid3D, weld_coincident_vertices


# ---------------------------------------------------------------------------
# Scalp, Growth Zone (Outward Normal Ray-Shell Coverage) & Anatomical Zone Map
# ---------------------------------------------------------------------------

def _tri_geometry(verts, tris):
    """Return triangle centroids ``(T, 3)``, unit normals ``(T, 3)``, and areas ``(T,)``."""
    p0 = verts[tris[:, 0]]
    p1 = verts[tris[:, 1]]
    p2 = verts[tris[:, 2]]
    centroids = (p0 + p1 + p2) / 3.0
    cross = np.cross(p1 - p0, p2 - p0)
    dbl_area = np.linalg.norm(cross, axis=1)
    areas = 0.5 * dbl_area
    normals = np.divide(cross, np.maximum(dbl_area[:, None], 1e-12))
    return centroids, normals, areas


def _ray_hits_hair_shell(origins, dirs, hair_verts, hair_tris, max_dist, hit_tol=0.0):
    """Vectorized Möller–Trumbore ray-shell coverage check for razor-sharp hairline extraction.

    Tests rays ``origins[i] + t * dirs[i]`` for ``t in [-0.015*max_dist, max_dist]`` against
    hair triangles (chunked for bounded memory). Returns boolean mask ``(N,)`` of covered roots.
    """
    n = len(origins)
    if n == 0 or len(hair_tris) == 0:
        return np.zeros(n, dtype=bool)
    v0 = hair_verts[hair_tris[:, 0]]
    e1 = hair_verts[hair_tris[:, 1]] - v0
    e2 = hair_verts[hair_tris[:, 2]] - v0
    # Slight triangle expansion epsilon prevents tiny edge-crack misses between adjacent quads.
    eps_uv = float(max(0.02, hit_tol))
    t_min = -0.15 * float(max_dist)
    t_max = float(max_dist)

    covered = np.zeros(n, dtype=bool)
    # Bounding sphere per hair triangle for ultra-fast culling.
    t_cent = (v0 + hair_verts[hair_tris[:, 1]] + hair_verts[hair_tris[:, 2]]) / 3.0
    t_rad = np.maximum(
        np.linalg.norm(v0 - t_cent, axis=1),
        np.maximum(np.linalg.norm(hair_verts[hair_tris[:, 1]] - t_cent, axis=1),
                   np.linalg.norm(hair_verts[hair_tris[:, 2]] - t_cent, axis=1)),
    ) + max_dist * 0.05

    # Process in small batches over rays to keep memory < 10 MB even on 20K-tri hair meshes.
    for i in range(n):
        orig = origins[i]
        d = dirs[i]
        # Project triangle centroids onto ray line and cull far triangles.
        rel = t_cent - orig
        proj = rel @ d
        in_range = (proj >= t_min - t_rad) & (proj <= t_max + t_rad)
        if not np.any(in_range):
            continue
        perp2 = np.einsum("ij,ij->i", rel[in_range], rel[in_range]) - proj[in_range] ** 2
        cand_local = perp2 <= (t_rad[in_range] ** 2)
        if not np.any(cand_local):
            continue
        cand = np.flatnonzero(in_range)[cand_local]

        e1_c = e1[cand]
        e2_c = e2[cand]
        v0_c = v0[cand]
        h = np.cross(d[None, :], e2_c)
        a = np.einsum("ij,ij->i", e1_c, h)
        valid = np.abs(a) > 1e-10
        if not np.any(valid):
            continue
        inv_a = 1.0 / a[valid]
        s = orig[None, :] - v0_c[valid]
        u = inv_a * np.einsum("ij,ij->i", s, h[valid])
        q = np.cross(s, e1_c[valid])
        v = inv_a * np.einsum("ij,ij->i", np.broadcast_to(d, q.shape), q)
        t_hit = inv_a * np.einsum("ij,ij->i", e2_c[valid], q)
        hit = (
            (u >= -eps_uv)
            & (v >= -eps_uv)
            & (u + v <= 1.0 + eps_uv)
            & (t_hit >= t_min)
            & (t_hit <= t_max)
        )
        if np.any(hit):
            covered[i] = True
    return covered


def synthesize_cranial_cap(hair_verts, _hair_tris=None):
    """Synthesize an internal cranial ellipsoid scalp cap for floating wigs with no head mesh."""
    hv = np.asarray(hair_verts, dtype=np.float64)
    pmin, pmax = hv.min(axis=0), hv.max(axis=0)
    span = np.maximum(pmax - pmin, 1e-4)
    rx = 0.34 * span[0]
    ry = 0.36 * span[1]
    rz = min(0.38 * span[2], 0.45 * max(span[0], span[1]))
    cx = 0.5 * (pmin[0] + pmax[0])
    cy = 0.5 * (pmin[1] + pmax[1])
    cz = pmax[2] - rz * 1.15

    n_lat, n_lon = 10, 20
    verts = [[cx, cy, cz + rz]]
    for i in range(1, n_lat):
        phi = (0.72 * math.pi) * (i / float(n_lat - 1))
        sp, cp = math.sin(phi), math.cos(phi)
        for j in range(n_lon):
            th = (2.0 * math.pi) * (j / float(n_lon))
            verts.append([cx + rx * sp * math.cos(th), cy + ry * sp * math.sin(th), cz + rz * cp])
    tris = []
    for j in range(n_lon):
        jn = (j + 1) % n_lon
        tris.append([0, 1 + j, 1 + jn])
    for i in range(n_lat - 2):
        r0 = 1 + i * n_lon
        r1 = r0 + n_lon
        for j in range(n_lon):
            jn = (j + 1) % n_lon
            tris.append([r0 + j, r1 + j, r1 + jn])
            tris.append([r0 + j, r1 + jn, r0 + jn])
    return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.int32)


def _estimate_cranial_frame(scalp_verts, hair_verts):
    """Estimate cranial center, head width scale, and minimum cranial Z so shoulders never sprout hair."""
    sv = np.asarray(scalp_verts, dtype=np.float64)
    hv = np.asarray(hair_verts, dtype=np.float64)
    s_min, s_max = sv.min(axis=0), sv.max(axis=0)
    s_span = np.maximum(s_max - s_min, 1e-4)
    h_min, h_max = hv.min(axis=0), hv.max(axis=0)
    h_span = np.maximum(h_max - h_min, 1e-4)

    top_z = float(s_max[2])
    upper_mask = sv[:, 2] >= (top_z - 0.35 * s_span[2])
    upper_pts = sv[upper_mask] if np.count_nonzero(upper_mask) >= 12 else sv
    head_w = float(max(upper_pts[:, 0].max() - upper_pts[:, 0].min(),
                       upper_pts[:, 1].max() - upper_pts[:, 1].min(), 1e-4))
    bust_aspect = float(s_span[2] / max(head_w, 1e-4))

    # On a full head+neck+shoulders bust, restrict scalp roots to the upper cranium (above chin/nape).
    if bust_aspect > 1.45:
        cranial_z_min = top_z - 0.96 * head_w
    else:
        cranial_z_min = float(s_min[2]) + 0.04 * s_span[2]

    head_mask = sv[:, 2] >= cranial_z_min
    head_pts = sv[head_mask] if np.count_nonzero(head_mask) >= 12 else upper_pts
    center = head_pts.mean(axis=0)

    crown_h = hv[hv[:, 2] >= h_max[2] - 0.25 * h_span[2]]
    part_x = float(center[0])
    if len(crown_h) >= 24:
        med_x = float(np.median(crown_h[:, 0]))
        if abs(med_x - center[0]) < 0.35 * head_w:
            part_x = 0.5 * center[0] + 0.5 * med_x

    return center, head_w, cranial_z_min, part_x


def extract_growth_zone(scalp_verts, scalp_tris, hair_verts, hair_tris,
                        strand_count=384, seed=19, parting_x=None):
    """Identify the crisp scalp follicle Growth Zone, Zone Map, and stratified root samples.

    Uses outward-normal ray-shell intersection against the hair mesh so uncovered faces,
    eyes, nose, neck, and shoulders NEVER sprout stray roots.
    """
    sv = np.asarray(scalp_verts, dtype=np.float64)
    st = np.asarray(scalp_tris, dtype=np.int32)
    hv = np.asarray(hair_verts, dtype=np.float64)
    ht = np.asarray(hair_tris, dtype=np.int32)
    if len(st) == 0:
        sv, st = synthesize_cranial_cap(hv, ht)

    centroids, normals, areas = _tri_geometry(sv, st)
    valid_a = areas > 1e-10
    center, head_w, cranial_z_min, auto_part_x = _estimate_cranial_frame(sv, hv)
    px = auto_part_x if parting_x is None else float(parting_x)

    # Ensure scalp normals point outward from cranial center (handles inverted-winding GLBs).
    rad = centroids - center[None, :]
    if float(np.mean(np.einsum("ij,ij->i", normals[valid_a], rad[valid_a]))) < 0.0:
        normals = -normals

    # Candidate cranial triangles (above nape/chin, not bottom neck-cap faces).
    in_cranium = valid_a & (centroids[:, 2] >= cranial_z_min) & (normals[:, 2] > -0.45)
    if not np.any(in_cranium):
        in_cranium = valid_a

    # 1. Exact outward-normal ray-shell coverage check (razor-sharp forehead/temple/ear hairline!).
    cran_idx = np.flatnonzero(in_cranium)
    ray_max = 0.38 * head_w
    ray_hit = _ray_hits_hair_shell(centroids[cran_idx], normals[cran_idx], hv, ht, max_dist=ray_max, hit_tol=0.04)

    gz_mask = np.zeros(len(st), dtype=bool)
    gz_mask[cran_idx[ray_hit]] = True

    # 2. Fallback proximity band only if raycast found too few faces (e.g. thick hair hovering above thin cap).
    if np.count_nonzero(gz_mask) < max(6, int(0.06 * len(cran_idx))):
        h_grid = SpatialGrid3D(hv)
        near_h_idx, dists = h_grid.query_batch_nearest(centroids)
        cran_dists = dists[in_cranium]
        p20 = float(np.percentile(cran_dists, 20))
        cover_r = max(0.05 * head_w, min(0.16 * head_w, p20 * 1.6 + 0.02 * head_w))
        to_hair = hv[near_h_idx] - centroids
        to_hair_len = np.maximum(np.linalg.norm(to_hair, axis=1), 1e-9)
        align = np.einsum("ij,ij->i", normals, to_hair / to_hair_len[:, None])
        gz_mask = gz_mask | (in_cranium & (dists <= cover_r) & (align > 0.15))

    if np.count_nonzero(gz_mask) < 4:
        h_grid = SpatialGrid3D(hv)
        _, dists = h_grid.query_batch_nearest(centroids)
        cutoff = float(np.percentile(dists[in_cranium], 30))
        gz_mask = in_cranium & (dists <= max(cutoff, 1e-4))

    gz_indices = np.flatnonzero(gz_mask)
    gz_areas = areas[gz_indices]
    cdf = np.cumsum(gz_areas)
    cdf /= max(float(cdf[-1]), 1e-12)

    count = max(1, int(strand_count))
    rng = np.random.default_rng(int(seed))
    u_strat = (np.arange(count, dtype=np.float64) + rng.random(count)) / float(count)
    rng.shuffle(u_strat)
    tri_picks = gz_indices[np.minimum(np.searchsorted(cdf, u_strat), len(gz_indices) - 1)]

    r1 = np.sqrt(rng.random(count))
    r2 = rng.random(count)
    w0 = 1.0 - r1
    w1 = r1 * (1.0 - r2)
    w2 = r1 * r2
    p0 = sv[st[tri_picks, 0]]
    p1 = sv[st[tri_picks, 1]]
    p2 = sv[st[tri_picks, 2]]
    roots = p0 * w0[:, None] + p1 * w1[:, None] + p2 * w2[:, None]
    root_nrms = normals[tri_picks].copy()

    # Auto-infer face hemisphere from uncovered cranial triangles (uncovered = eyes/nose/forehead face opening).
    rel = roots - center[None, :]
    uncov = in_cranium & (~gz_mask)
    face_y_sign = -1.0
    if np.count_nonzero(uncov) >= 6:
        uncov_y = float(np.mean(centroids[uncov, 1] - center[1]))
        if abs(uncov_y) > 0.04 * head_w:
            face_y_sign = 1.0 if uncov_y > 0.0 else -1.0

    # Anatomical Zone Map: 0=FRONT_BANGS, 1=LEFT_SIDE, 2=RIGHT_SIDE, 3=CROWN_TOP, 4=BACK_NAPE
    zone_ids = np.full(count, 4, dtype=np.int32)
    top_cut = float(np.percentile(roots[:, 2], 78))
    front_proj = rel[:, 1] * face_y_sign
    for i in range(count):
        if roots[i, 2] >= top_cut:
            zone_ids[i] = 3
        elif front_proj[i] > 0.16 * head_w:
            zone_ids[i] = 0
        elif front_proj[i] < -0.14 * head_w:
            zone_ids[i] = 4
        else:
            zone_ids[i] = 1 if roots[i, 0] < px else 2

    return {
        "roots": roots,
        "normals": root_nrms,
        "zone_ids": zone_ids,
        "growth_tri_mask": gz_mask,
        "growth_tri_centroids": centroids[gz_indices],
        "growth_zone_area": float(gz_areas.sum()),
        "cranial_center": center,
        "head_width": head_w,
        "cranial_z_min": cranial_z_min,
        "parting_x": px,
        "face_y_sign": face_y_sign,
        "scalp_verts": sv,
        "scalp_tris": st,
        "scalp_normals": normals,
    }


# ---------------------------------------------------------------------------
# Directed Crown-to-Tip Geodesic Field, Smooth Flow & Downstream Reach
# ---------------------------------------------------------------------------

def compute_hair_geodesic_field(hair_verts, hair_tris, growth_pts, head_width,
                                cranial_z_min, cranial_center=None, parting_x=0.0,
                                smooth_iters=5):
    """Compute crown/root-to-tip geodesic distance, anti-upward flow field, and tip reach.

    Directed edge weights penalize uphill flow toward the crown apex so strands NEVER
    reverse upward into spikes at the top of the head.
    """
    hv_raw = np.asarray(hair_verts, dtype=np.float64)
    ht_raw = np.asarray(hair_tris, dtype=np.int32)
    if len(hv_raw) == 0 or len(ht_raw) == 0:
        raise ValueError("Isolated hair mesh has no geometry")

    # Weld split UV/normal-seam vertices (critical for Tripo/Meshy/glTF .glb imports!) so Dijkstra
    # traverses the entire connected hairstyle manifold seamlessly, then map results back 1-to-1.
    hv, ht, old_to_new = weld_coincident_vertices(hv_raw, ht_raw, tol=max(1e-5, head_width * 1.5e-3))
    nv = len(hv)

    # 1. Seed root vertices strictly from the top crown dome / parting crest so Multi-Source
    # Dijkstra radiates a smooth unbroken downward wave over bangs, temples, and nape — even on
    # tight-fitting short hair caps (never flat-seeding the whole forehead!).
    h_max_z = float(hv[:, 2].max())
    gz_grid = SpatialGrid3D(growth_pts)
    _idx, d_gz = gz_grid.query_batch_nearest(hv)

    crown_cap_mask = hv[:, 2] >= (h_max_z - 0.14 * head_width)
    top_gz_z = float(np.percentile(growth_pts[:, 2], 85))
    upper_crown_ok = hv[:, 2] >= top_gz_z
    cand_d = d_gz[upper_crown_ok] if np.any(upper_crown_ok) else d_gz
    min_d = float(cand_d.min())
    root_band = min_d + 0.04 * head_width
    seed_mask = crown_cap_mask | (upper_crown_ok & (d_gz <= root_band))
    if np.count_nonzero(seed_mask) < 4:
        order = np.argsort(-hv[:, 2])
        seed_mask = np.zeros(nv, dtype=bool)
        seed_mask[order[:max(4, min(nv, 24))]] = True

    # 2. Build directed weighted adjacency graph with uphill penalty (downward/tangent = 1.0x, uphill = 3.5x).
    adj = [[] for _ in range(nv)]
    e_pairs = np.vstack([ht[:, [0, 1]], ht[:, [1, 2]], ht[:, [2, 0]]])
    e_min = np.minimum(e_pairs[:, 0], e_pairs[:, 1])
    e_max = np.maximum(e_pairs[:, 0], e_pairs[:, 1])
    keys = e_min.astype(np.int64) * np.int64(nv) + e_max.astype(np.int64)
    _, uniq_idx = np.unique(keys, return_index=True)
    u_arr = e_min[uniq_idx]
    v_arr = e_max[uniq_idx]
    dvec = hv[v_arr] - hv[u_arr]
    elen = np.linalg.norm(dvec, axis=1)
    dz = dvec[:, 2]
    for u, w, l, dz_uw in zip(u_arr.tolist(), v_arr.tolist(), elen.tolist(), dz.tolist()):
        if l > 1e-10:
            # u -> w: penalize climbing upward in Z
            up_uw = max(0.0, dz_uw / l)
            up_wu = max(0.0, -dz_uw / l)
            adj[u].append((w, l * (1.0 + 2.5 * up_uw)))
            adj[w].append((u, l * (1.0 + 2.5 * up_wu)))

    # 3. Multi-Source Dijkstra from crown/root seeds.
    INF = 1e18
    geo = np.full(nv, INF, dtype=np.float64)
    pq = []
    for s in np.flatnonzero(seed_mask).tolist():
        # Subtle Z-elevation seed offset ensures top-of-parting always has smallest potential.
        g0 = max(0.0, (h_max_z - float(hv[s, 2])) * 0.25)
        geo[s] = g0
        heapq.heappush(pq, (g0, s))

    while pq:
        d, u = heapq.heappop(pq)
        if d > geo[u] + 1e-12:
            continue
        for nb, wlen in adj[u]:
            nd = d + wlen
            if nd < geo[nb]:
                geo[nb] = nd
                heapq.heappush(pq, (nd, nb))

    unreach = geo >= (INF * 0.5)
    if np.any(unreach):
        seed_pts = hv[seed_mask]
        s_grid = SpatialGrid3D(seed_pts)
        _, fallback_d = s_grid.query_batch_nearest(hv[unreach])
        geo[unreach] = fallback_d

    # 4. Exact piecewise-linear surface gradient of geodesic field per triangle -> vertex flow.
    p0, p1, p2 = hv[ht[:, 0]], hv[ht[:, 1]], hv[ht[:, 2]]
    g0, g1, g2 = geo[ht[:, 0]], geo[ht[:, 1]], geo[ht[:, 2]]
    e01 = p1 - p0
    e02 = p2 - p0
    cross = np.cross(e01, e02)
    dbl_area = np.linalg.norm(cross, axis=1)
    tri_n = np.divide(cross, np.maximum(dbl_area[:, None], 1e-12))

    grad_num = (
        (g1 - g0)[:, None] * np.cross(tri_n, p0 - p2)
        + (g2 - g0)[:, None] * np.cross(tri_n, p1 - p0)
    )
    tri_grad = np.divide(grad_num, np.maximum(dbl_area[:, None], 1e-12))
    w_grad = tri_grad * (0.5 * dbl_area)[:, None]
    flow = np.zeros((nv, 3), dtype=np.float64)
    np.add.at(flow, ht[:, 0], w_grad)
    np.add.at(flow, ht[:, 1], w_grad)
    np.add.at(flow, ht[:, 2], w_grad)

    # Normalize and enforce natural parting-outward + downward tangent where gradient is tiny.
    ctr = hv.mean(axis=0) if cranial_center is None else np.asarray(cranial_center, dtype=np.float64)
    fnorm = np.linalg.norm(flow, axis=1)
    good = fnorm > 1e-8
    flow[good] /= fnorm[good, None]
    if np.any(~good):
        bad_idx = np.flatnonzero(~good)
        side = np.where(hv[bad_idx, 0] < parting_x, -0.45, 0.45)
        fb = np.column_stack([side, np.zeros(len(bad_idx)), np.full(len(bad_idx), -0.85)])
        fb /= np.maximum(np.linalg.norm(fb, axis=1, keepdims=True), 1e-8)
        flow[bad_idx] = fb

    # Prevent upward-shooting spikes at crown: damp positive Z flow on upper cranium vertices.
    up_mask = (hv[:, 2] >= cranial_z_min) & (flow[:, 2] > 0.25)
    if np.any(up_mask):
        rel = hv[up_mask] - ctr[None, :]
        horiz = np.column_stack([rel[:, 0], rel[:, 1], np.zeros(np.count_nonzero(up_mask))])
        hn = np.linalg.norm(horiz, axis=1, keepdims=True)
        horiz = np.where(hn > 1e-6, horiz / np.maximum(hn, 1e-6), np.array([[0.6, 0.0, 0.0]]))
        flow[up_mask] = 0.35 * flow[up_mask] + 0.50 * horiz + np.array([[0.0, 0.0, -0.35]])
        fn = np.linalg.norm(flow[up_mask], axis=1, keepdims=True)
        flow[up_mask] /= np.maximum(fn, 1e-8)

    # 5. Graph-Laplacian smoothing of the flow field for silky coherent hair locks.
    if smooth_iters > 0 and len(u_arr) > 0:
        deg = np.zeros(nv, dtype=np.float64)
        np.add.at(deg, u_arr, 1.0)
        np.add.at(deg, v_arr, 1.0)
        deg = np.maximum(deg, 1.0)
        for _ in range(int(smooth_iters)):
            acc = np.zeros_like(flow)
            np.add.at(acc, u_arr, flow[v_arr])
            np.add.at(acc, v_arr, flow[u_arr])
            flow = 0.42 * flow + 0.58 * (acc / deg[:, None])
            fn = np.linalg.norm(flow, axis=1)
            ok = fn > 1e-8
            flow[ok] /= fn[ok, None]

    # 6. Downstream tip reach propagation in reverse geodesic order (exact lock length per scalp region!).
    reach = geo.copy()
    desc_order = np.argsort(-geo)
    for u in desc_order.tolist():
        ru = reach[u]
        gu = geo[u]
        for nb, _wlen in adj[u]:
            if geo[nb] < gu and ru > reach[nb]:
                reach[nb] = ru

    # Map welded field arrays back to the original vertex table (handles both welded & split glTF meshes).
    return geo[old_to_new], flow[old_to_new], reach[old_to_new], seed_mask[old_to_new]


def cluster_macro_locks(roots, root_flows, zone_ids, macro_lock_count=28, seed=19):
    """Flow- and zone-aware k-means macro-lock clustering over scalp follicle roots."""
    n = len(roots)
    k = max(1, min(int(macro_lock_count), n))
    if k == 1 or n <= 1:
        return np.zeros(n, dtype=np.int32), np.array([0], dtype=np.int32)

    r_min, r_max = roots.min(axis=0), roots.max(axis=0)
    r_scale = max(float(np.linalg.norm(r_max - r_min)), 1e-4)
    pos_n = (roots - roots.mean(axis=0)) / r_scale

    z_oh = np.zeros((n, 5), dtype=np.float64)
    z_clamped = np.clip(zone_ids, 0, 4)
    z_oh[np.arange(n), z_clamped] = 0.55
    feats = np.hstack([pos_n, 0.35 * root_flows, z_oh])

    rng = np.random.default_rng(int(seed))
    centers_idx = [int(rng.integers(0, n))]
    min_d2 = np.sum((feats - feats[centers_idx[0]]) ** 2, axis=1)
    for _ in range(1, k):
        nxt = int(np.argmax(min_d2))
        centers_idx.append(nxt)
        d2 = np.sum((feats - feats[nxt]) ** 2, axis=1)
        min_d2 = np.minimum(min_d2, d2)

    centers = feats[centers_idx].copy()
    lock_ids = np.zeros(n, dtype=np.int32)
    for _it in range(6):
        c_n2 = np.sum(centers * centers, axis=1)[None, :]
        f_n2 = np.sum(feats * feats, axis=1)[:, None]
        d2 = f_n2 + c_n2 - 2.0 * (feats @ centers.T)
        lock_ids = np.argmin(d2, axis=1).astype(np.int32)
        for ci in range(k):
            members = np.flatnonzero(lock_ids == ci)
            if len(members) > 0:
                centers[ci] = feats[members].mean(axis=0)

    rep_indices = np.zeros(k, dtype=np.int32)
    for ci in range(k):
        members = np.flatnonzero(lock_ids == ci)
        if len(members) == 0:
            rep_indices[ci] = centers_idx[ci]
        else:
            d2 = np.sum((feats[members] - centers[ci]) ** 2, axis=1)
            rep_indices[ci] = members[int(np.argmin(d2))]
    return lock_ids, rep_indices
