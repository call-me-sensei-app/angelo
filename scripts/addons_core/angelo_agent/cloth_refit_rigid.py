# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rigid-trim island preservation (Kabsch/Procrustes SVD) and topological garment-region classification.

Sibling helper for ``cloth_refit_align``, ``cloth_refit_weights``, and ``cloth_refit_export`` so every
module stays strictly under the 500-line ceiling. Lazy-imports ``numpy``.
"""

from collections import deque


def detect_rigid_islands(verts, edges):
    """Split disconnected garment components into ``(cloth_vert_mask, rigid_island_lists)``.

    Small disconnected 3D hardware (buttons, buckles, badges, studs) are flagged as rigid islands
    while stray loose vertices (< 4 verts) and cloth panels/sleeves remain deformable cloth.
    """
    import numpy as np

    n = len(verts)
    if n == 0:
        return np.zeros(0, dtype=bool), []
    adj = [[] for _ in range(n)]
    for e0, e1 in edges:
        a, b = int(e0), int(e1)
        if 0 <= a < n and 0 <= b < n and a != b:
            adj[a].append(b)
            adj[b].append(a)

    visited = [False] * n
    comps = []
    for start in range(n):
        if visited[start]:
            continue
        q = deque([start])
        visited[start] = True
        comp = []
        while q:
            u = q.popleft()
            comp.append(u)
            for nb in adj[u]:
                if not visited[nb]:
                    visited[nb] = True
                    q.append(nb)
        comps.append(comp)

    if len(comps) <= 1:
        return np.ones(n, dtype=bool), []

    v_arr = np.asarray(verts, dtype=np.float64)
    total_diag = max(float(np.linalg.norm(v_arr.max(axis=0) - v_arr.min(axis=0))), 1e-5)
    max_comp = max(len(c) for c in comps)
    vert_cap = max(256, int(0.08 * n))

    cloth_mask = np.zeros(n, dtype=bool)
    rigid = []
    for comp in comps:
        if len(comp) < 4:
            cloth_mask[comp] = True
            continue
        edge_cnt = sum(len(adj[u]) for u in comp) // 2
        pts = v_arr[comp]
        diag = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0)))
        is_small = (
            (edge_cnt >= 3)
            and (len(comp) < 0.35 * max_comp)
            and (len(comp) <= vert_cap)
            and (diag < 0.16 * total_diag)
        )
        if is_small:
            rigid.append(comp)
        else:
            cloth_mask[comp] = True

    if not np.any(cloth_mask):
        cloth_mask[:] = True
        return cloth_mask, []
    return cloth_mask, rigid


def _tri_frame_checked(v0, v1, v2):
    """Build a right-handed orthonormal triangle frame ``(origin, basis_3x3, is_valid)``."""
    import numpy as np

    origin = (v0 + v1 + v2) / 3.0
    e1, e2 = v1 - v0, v2 - v0
    e1_len = float(np.linalg.norm(e1))
    e2_len = float(np.linalg.norm(e2))
    e3_len = float(np.linalg.norm(v2 - v1))
    cross = np.cross(e1, e2)
    area2 = float(np.linalg.norm(cross))
    area_eps = max(1e-12, 1e-7 * e1_len * max(e2_len, e3_len))
    if e1_len > 1e-9 and area2 > area_eps:
        t = e1 / e1_len
        n = cross / area2
        b = np.cross(n, t)
        b_len = float(np.linalg.norm(b))
        if b_len > 1e-9:
            return origin, np.stack([t, b / b_len, n], axis=1), True

    if e1_len > 1e-9:
        t = e1 / e1_len
        ref = np.array([0.0, 0.0, 1.0]) if abs(float(t[2])) < 0.9 else np.array([1.0, 0.0, 0.0])
        n = np.cross(t, ref)
        n = n / max(float(np.linalg.norm(n)), 1e-12)
        b = np.cross(n, t)
        return origin, np.stack([t, b, n], axis=1), False
    return origin, np.eye(3, dtype=np.float64), False


def _tri_frame(v0, v1, v2):
    origin, basis, _ok = _tri_frame_checked(v0, v1, v2)
    return origin, basis


def _patch_normal(verts, patch_tris):
    import numpy as np

    if len(patch_tris) == 0:
        return None
    cross = np.cross(
        verts[patch_tris[:, 1]] - verts[patch_tris[:, 0]],
        verts[patch_tris[:, 2]] - verts[patch_tris[:, 0]],
    )
    nsum = cross.sum(axis=0)
    nlen = float(np.linalg.norm(nsum))
    return (nsum / nlen) if nlen > 1e-10 else None


def bind_rigid_islands(verts, tris, cloth_mask, rigid_islands):
    """Bind each rigid island to its nearest non-degenerate cloth triangle + 1-ring Procrustes patch."""
    import numpy as np

    if not rigid_islands or len(tris) == 0:
        return []
    v = np.asarray(verts, dtype=np.float64)
    t_arr = np.asarray(tris, dtype=np.int32)
    valid_tri = cloth_mask[t_arr[:, 0]] & cloth_mask[t_arr[:, 1]] & cloth_mask[t_arr[:, 2]]
    cloth_tris = t_arr[valid_tri]
    if len(cloth_tris) == 0:
        return []

    v0, v1, v2 = v[cloth_tris[:, 0]], v[cloth_tris[:, 1]], v[cloth_tris[:, 2]]
    e1, e2 = v1 - v0, v2 - v0
    e1_len, e2_len, e3_len = np.linalg.norm(e1, axis=1), np.linalg.norm(e2, axis=1), np.linalg.norm(v2 - v1, axis=1)
    area2 = np.linalg.norm(np.cross(e1, e2), axis=1)
    area_eps = np.maximum(1e-12, 1e-7 * e1_len * np.maximum(e2_len, e3_len))
    good_mask = (e1_len > 1e-9) & (area2 > area_eps)
    if np.count_nonzero(good_mask) >= 16:
        med_a2 = float(np.median(area2[good_mask]))
        min_e = np.minimum(np.minimum(e1_len, e2_len), e3_len)
        med_e = float(np.median(min_e[good_mask]))
        # Exclude tiny rolled-hem rim slivers so buttons/hardware always bind to stable full-size cloth quads.
        non_sliver = good_mask & (area2 >= 0.25 * med_a2) & (min_e >= 0.30 * med_e)
        if np.count_nonzero(non_sliver) >= 4:
            good_mask = non_sliver
    cand_tris = cloth_tris[good_mask] if np.any(good_mask) else cloth_tris
    use_frame = bool(np.any(good_mask))
    tri_centers = v[cand_tris].mean(axis=1)

    v_to_tris = {}
    for ti, tri in enumerate(cand_tris):
        for vi in tri:
            v_to_tris.setdefault(int(vi), []).append(ti)

    bindings = []
    for comp in rigid_islands:
        idx = np.asarray(comp, dtype=np.int32)
        centroid = v[idx].mean(axis=0)
        best = int(np.argmin(np.sum((tri_centers - centroid) ** 2, axis=1)))
        tri_v = cand_tris[best]
        origin, basis, ok = _tri_frame_checked(v[tri_v[0]], v[tri_v[1]], v[tri_v[2]])
        init_offsets = v[idx] - origin
        local_coords = (init_offsets @ basis) if (use_frame and ok) else None

        patch_info = None
        if use_frame and ok:
            ring_ti = sorted({ti for vi in tri_v for ti in v_to_tris.get(int(vi), ())})
            ring_tris = cand_tris[ring_ti]
            p_verts = np.unique(ring_tris.ravel())
            if len(p_verts) > 8:
                d2 = np.sum((v[p_verts] - centroid) ** 2, axis=1)
                p_verts = p_verts[np.argsort(d2, kind="stable")[:8]]
            n0 = _patch_normal(v, ring_tris)
            if len(p_verts) >= 4 and n0 is not None:
                c0 = v[p_verts].mean(axis=0)
                q0 = v[p_verts] - c0
                scale = max(float(np.sqrt(np.mean(np.sum(q0 * q0, axis=1)))), 1e-4)
                q0_aug = np.vstack([q0, n0[None, :] * scale])
                patch_info = (p_verts, q0_aug, v[idx] - c0, ring_tris, scale)
        bindings.append((idx, tri_v, local_coords, init_offsets, patch_info))
    return bindings


def apply_rigid_islands(verts, bindings):
    """Reconstruct rigid island positions via 1-ring Kabsch/Procrustes SVD rotation (zero single-edge shear)."""
    import numpy as np

    for entry in bindings:
        idx, tri_v, local_coords = entry[0], entry[1], entry[2]
        init_offsets = entry[3] if len(entry) >= 4 else None
        patch_info = entry[4] if len(entry) >= 5 else None
        if patch_info is not None:
            p_verts, q0_aug, off_c0, ring_tris, scale = patch_info
            n1 = _patch_normal(verts, ring_tris)
            if n1 is not None:
                c1 = verts[p_verts].mean(axis=0)
                q1_aug = np.vstack([verts[p_verts] - c1, n1[None, :] * scale])
                try:
                    u, _s, vt = np.linalg.svd(q0_aug.T @ q1_aug)
                    rot = vt.T @ u.T
                    if float(np.linalg.det(rot)) < 0.0:
                        vt[-1, :] *= -1.0
                        rot = vt.T @ u.T
                    verts[idx] = c1 + off_c0 @ rot.T
                    continue
                except np.linalg.LinAlgError:
                    pass
        origin, basis, ok = _tri_frame_checked(verts[tri_v[0]], verts[tri_v[1]], verts[tri_v[2]])
        if ok and local_coords is not None:
            verts[idx] = origin + local_coords @ basis.T
        elif init_offsets is not None:
            verts[idx] = origin + init_offsets
        else:
            verts[idx] = verts[idx] + (origin - verts[idx].mean(axis=0))


def _band_components(cloth_verts, cloth_edges, z_lo, z_hi, gh):
    """Count connected horizontal cross-section components inside ``[z_lo, z_hi]``."""
    import numpy as np

    z = cloth_verts[:, 2]
    n = len(cloth_verts)
    z_mid = 0.5 * (z_lo + z_hi)
    in_b = (z >= z_lo) & (z <= z_hi)
    valid_edges = None
    if cloth_edges is not None and len(cloth_edges):
        e = np.asarray(cloth_edges, dtype=np.int32).reshape(-1, 2)
        valid_edges = e[(e[:, 0] >= 0) & (e[:, 0] < n) & (e[:, 1] >= 0) & (e[:, 1] < n)]
        straddle = valid_edges[(z[valid_edges[:, 0]] <= z_mid) != (z[valid_edges[:, 1]] <= z_mid)]
        if len(straddle):
            in_b = in_b.copy()
            in_b[straddle[:, 0]] = True
            in_b[straddle[:, 1]] = True
    active = np.flatnonzero(in_b)
    if len(active) < 3:
        return []

    comps = []
    if valid_edges is not None and len(valid_edges):
        e_in = valid_edges[in_b[valid_edges[:, 0]] & in_b[valid_edges[:, 1]]]
        adj = {int(u): [] for u in active}
        for u, w in e_in:
            iu, iw = int(u), int(w)
            if iu != iw:
                adj[iu].append(iw)
                adj[iw].append(iu)
        seen = set()
        for start in active:
            s = int(start)
            if s in seen:
                continue
            q, comp = deque([s]), []
            seen.add(s)
            while q:
                u = q.popleft()
                comp.append(u)
                for nb in adj[u]:
                    if nb not in seen:
                        seen.add(nb)
                        q.append(nb)
            if len(comp) >= 3:
                comps.append(np.asarray(comp, dtype=np.int32))
    else:
        xs = cloth_verts[active, 0]
        order = np.argsort(xs, kind="stable")
        sa, sx = active[order], xs[order]
        gap_thr = max(0.03 * gh, 0.045 * max(float(sx[-1] - sx[0]), 1e-4))
        splits = list(np.flatnonzero(np.diff(sx) > gap_thr) + 1)
        for seg in np.split(sa, splits):
            if len(seg) >= 3:
                comps.append(seg)

    out = []
    for c_idx in comps:
        pts = cloth_verts[c_idx]
        mx = float(pts[:, 0].mean())
        out.append({
            "x_min": float(pts[:, 0].min()), "x_max": float(pts[:, 0].max()),
            "mean_x": mx,
            "rx": float(np.percentile(np.abs(pts[:, 0] - mx), 92)),
            "ry": float(np.percentile(np.abs(pts[:, 1] - float(pts[:, 1].mean())), 92)),
            "idx": c_idx,
        })
    return out


def classify_garment_region(cloth_verts, cloth_edges=None):
    """Profile-free geometric & cross-section topological classification of a standalone garment."""
    import numpy as np

    z = cloth_verts[:, 2]
    gz_min, gz_max = float(z.min()), float(z.max())
    gh = max(gz_max - gz_min, 1e-4)
    gcx = float(np.median(cloth_verts[:, 0]))
    gcy = float(np.median(cloth_verts[:, 1]))
    adx = np.abs(cloth_verts[:, 0] - gcx)

    low_comps = _band_components(cloth_verts, cloth_edges, gz_min + 0.12 * gh, gz_min + 0.34 * gh, gh)
    mid_comps = _band_components(cloth_verts, cloth_edges, gz_min + 0.25 * gh, gz_min + 0.58 * gh, gh)
    up_comps = _band_components(cloth_verts, cloth_edges, gz_min + 0.50 * gh, gz_min + 0.80 * gh, gh)

    def _central_comp(comps):
        spanning = [c for c in comps if c["x_min"] < gcx - 0.02 * gh and c["x_max"] > gcx + 0.02 * gh]
        return max(spanning, key=lambda c: len(c["idx"])) if spanning else None

    # A broad band crossing an armhole can connect both sleeves to the bodice.
    # Use a section with three separate components before treating a wide
    # lower silhouette as a flared skirt. This also keeps cuffs out of trunk_rx.
    def _between_sleeves(comps):
        center = _central_comp(comps)
        if center is None or len(comps) < 3:
            return None
        left = any(c["x_min"] > gcx and c["mean_x"] > center["x_max"] for c in comps)
        right = any(c["x_max"] < gcx and c["mean_x"] < center["x_min"] for c in comps)
        return center if left and right else None

    separated = _between_sleeves(mid_comps) or _between_sleeves(up_comps) or _between_sleeves(low_comps)
    if not separated and cloth_edges is not None:
        for level in (0.42, 0.62):
            narrow = _band_components(cloth_verts, cloth_edges, gz_min + (level - 0.05) * gh,
                                      gz_min + (level + 0.05) * gh, gh)
            separated = _between_sleeves(narrow)
            if separated:
                break
    trunk = separated or _central_comp(mid_comps) or _central_comp(up_comps)
    trunk_rx = max(trunk["rx"] if trunk else float(np.percentile(adx, 75)), 1e-4)
    trunk_ry = max(trunk["ry"] if trunk else trunk_rx * 0.75, 1e-4)

    top_m = z >= gz_min + 0.65 * gh
    bot_m = z <= gz_min + 0.35 * gh
    upper_rx = float(np.percentile(adx[top_m], 96)) if np.any(top_m) else float(np.percentile(adx, 95))
    lower_rx = float(np.percentile(adx[bot_m], 92)) if np.any(bot_m) else upper_rx

    spans_mid_low = any(c["x_min"] < gcx - 0.025 * gh and c["x_max"] > gcx + 0.025 * gh for c in low_comps)
    left_low = [c for c in low_comps if c["mean_x"] > gcx + 0.015 * gh]
    right_low = [c for c in low_comps if c["mean_x"] < gcx - 0.015 * gh]
    has_3comp_sleeves = separated is not None
    # Two disjoint lower legs with empty center and no 3-component sleeves => PANTS (must precede width-ratio sleeve test)
    is_pants = (not has_3comp_sleeves) and (not spans_mid_low) and bool(left_low) and bool(right_low)

    has_sleeves = has_3comp_sleeves or (
        (not is_pants) and (upper_rx > 1.38 * trunk_rx) and (upper_rx > 0.30 * gh)
    )
    if (not has_sleeves) and (not is_pants):
        upper_half = adx[z >= gz_min + 0.25 * gh]
        max_lat = float(np.percentile(upper_half, 97)) if len(upper_half) >= 6 else upper_rx
        if max_lat > 1.50 * trunk_rx and max_lat > 0.32 * gh and (upper_rx > 1.15 * trunk_rx or len(mid_comps) >= 2):
            hem_m = z <= gz_min + 0.14 * gh
            hem_rx = float(np.percentile(adx[hem_m], 92)) if np.any(hem_m) else 0.0
            if max_lat > hem_rx * 1.05 or upper_rx > 1.32 * trunk_rx:
                has_sleeves = True

    top_band = cloth_verts[z >= gz_min + 0.80 * gh]
    top_waist_rx = float(np.percentile(np.abs(top_band[:, 0] - gcx), 90)) if len(top_band) >= 4 else upper_rx
    top_waist_ry = float(np.percentile(np.abs(top_band[:, 1] - gcy), 90)) if len(top_band) >= 4 else trunk_ry
    top_neck_band = cloth_verts[(z >= gz_min + 0.90 * gh) & (adx <= trunk_rx * 1.25)]
    top_neck_rx = float(np.percentile(np.abs(top_neck_band[:, 0] - gcx), 90)) if len(top_neck_band) >= 4 else top_waist_rx
    is_skirt = (not has_sleeves) and (not is_pants) and (lower_rx > top_waist_rx * 1.12)
    aspect_tall = gh / max(2.0 * trunk_rx, 1e-4)

    if has_sleeves:
        region = "SLEEVED_DRESS" if aspect_tall > 2.60 else "SLEEVED_UPPER"
    elif is_pants:
        region = "PANTS"
    elif is_skirt:
        region = "SKIRT"
    elif aspect_tall > 2.15:
        region = "DRESS"
    else:
        region = "TORSO_TOP"

    return {
        "region": region, "gz_min": gz_min, "gz_max": gz_max, "gh": gh,
        "gcx": gcx, "gcy": gcy, "top_rx": max(top_waist_rx, 1e-4), "top_ry": max(top_waist_ry, 1e-4),
        "top_neck_rx": max(top_neck_rx, 1e-4),
        "mid_rx": trunk_rx, "trunk_rx": trunk_rx, "trunk_ry": trunk_ry,
        "upper_rx": max(upper_rx, 1e-4), "lower_rx": max(lower_rx, 1e-4),
    }


def smooth_delta_field(delta, edges, cloth_mask, iterations=3, lam=0.45):
    """Topological Jacobi Laplacian smoothing on per-vertex 3D delta vectors over ``cloth_mask``."""
    import numpy as np

    d = np.asarray(delta, dtype=np.float64).copy()
    n = len(d)
    if n == 0 or iterations <= 0 or len(edges) == 0:
        return d
    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    e = e[(e[:, 0] >= 0) & (e[:, 0] < n) & (e[:, 1] >= 0) & (e[:, 1] < n)]
    if cloth_mask is not None:
        cm = np.asarray(cloth_mask, dtype=bool)
        e = e[cm[e[:, 0]] & cm[e[:, 1]]]
    if len(e) == 0:
        return d
    i0, i1 = e[:, 0], e[:, 1]
    deg = np.zeros(n, dtype=np.float64)
    np.add.at(deg, i0, 1.0)
    np.add.at(deg, i1, 1.0)
    move = deg > 0.0
    if cloth_mask is not None:
        move &= cm
    if not np.any(move):
        return d
    for _ in range(int(iterations)):
        acc = np.zeros_like(d)
        np.add.at(acc, i0, d[i1])
        np.add.at(acc, i1, d[i0])
        d[move] = (1.0 - lam) * d[move] + lam * (acc[move] / deg[move, None])
    return d


def sample_garment_trunk_profile(cloth_verts, ginfo, z_query, n_slices=14):
    """Estimate smooth per-height garment trunk ``(cx, cy, rx, ry)`` excluding sleeves.

    Matches ``BodyFrame.sample_slice``'s median/95th-percentile estimator so aligning a garment
    onto its own body produces a near-identity scale (~1.0) without doubling anatomical curves.
    """
    import numpy as np

    gz_min, gh = float(ginfo["gz_min"]), max(float(ginfo["gh"]), 1e-4)
    gcx, gcy = float(ginfo["gcx"]), float(ginfo["gcy"])
    trunk_rx = max(float(ginfo["trunk_rx"]), 1e-4)
    trunk_ry = max(float(ginfo["trunk_ry"]), 1e-4)
    region = str(ginfo.get("region") or "")

    pts = cloth_verts
    if region in ("SLEEVED_UPPER", "SLEEVED_DRESS"):
        t_mask = np.abs(pts[:, 0] - gcx) <= trunk_rx * 1.32
        if int(np.count_nonzero(t_mask)) >= 8:
            pts = pts[t_mask]

    z_p = pts[:, 2]
    edges = np.linspace(gz_min, gz_min + gh, n_slices + 1)
    sz = 0.5 * (edges[:-1] + edges[1:])
    scx = np.full(n_slices, gcx, dtype=np.float64)
    scy = np.full(n_slices, gcy, dtype=np.float64)
    srx = np.full(n_slices, trunk_rx, dtype=np.float64)
    sry = np.full(n_slices, trunk_ry, dtype=np.float64)
    valid = np.zeros(n_slices, dtype=bool)
    half_w = 0.90 * (gh / float(n_slices))

    for k in range(n_slices):
        in_k = np.abs(z_p - sz[k]) <= half_w
        if int(np.count_nonzero(in_k)) < 4:
            continue
        sp = pts[in_k]
        valid[k] = True
        cx_k = float(np.median(sp[:, 0]))
        cy_k = float(np.median(sp[:, 1]))
        scx[k], scy[k] = cx_k, cy_k
        srx[k] = max(float(np.percentile(np.abs(sp[:, 0] - cx_k), 95)), trunk_rx * 0.45)
        sry[k] = max(float(np.percentile(np.abs(sp[:, 1] - cy_k), 95)), trunk_ry * 0.45)

    if np.any(valid) and not np.all(valid):
        idx = np.arange(n_slices)
        for arr in (scx, scy, srx, sry):
            arr[~valid] = np.interp(idx[~valid], idx[valid], arr[valid])
    for _ in range(2):
        for arr in (scx, scy, srx, sry):
            if n_slices >= 3:
                arr[1:-1] = 0.2 * arr[:-2] + 0.6 * arr[1:-1] + 0.2 * arr[2:]

    zq = np.asarray(z_query, dtype=np.float64)
    return (
        np.interp(zq, sz, scx),
        np.interp(zq, sz, scy),
        np.interp(zq, sz, srx),
        np.interp(zq, sz, sry),
    )
