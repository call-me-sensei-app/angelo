# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Realistic Hair Curves -> Closed 3D Anime Hair Blades (VRoid foil tubes, zero bpy).

Closes the realistic-strands-to-stylized-anime-cards workflow: clusters dense realistic hair strands
(e.g. 1k-64k volumetric curves) into cohesive macro-locks and lofts opaque 4-sided bevelled 3D foil
blades with welded pointed tips, crisp ridge normals, root-to-tip strip UVs, vertex AO & SolidLayer.
"""

import numpy as np

from .ctypes_abi import AH_CARD_V2_RANGE_LOFT_CAPS


def _resample_polyline(pts, k):
    """Arc-length resample polyline ``(M, 3)`` to ``(k, 3)``."""
    arr = np.asarray(pts, dtype=np.float64)
    if len(arr) == k:
        return arr.copy()
    if len(arr) < 2:
        return np.repeat(arr[:1], k, axis=0)
    seg = np.linalg.norm(arr[1:] - arr[:-1], axis=1)
    arc = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(arc[-1])
    if total < 1e-8:
        return np.repeat(arr[:1], k, axis=0)
    t = np.linspace(0.0, total, k)
    return np.column_stack([np.interp(t, arc, arr[:, d]) for d in range(3)])


def _cluster_strands_kmeans(feats, k, rng, iters=10):
    """Deterministic k-means++ clustering of ``(N, D)`` strand descriptors into ``k`` clusters."""
    n = len(feats)
    k = max(1, min(int(k), n))
    if k == n:
        return np.arange(n, dtype=np.int32)
    centers = np.empty((k, feats.shape[1]), dtype=np.float64)
    idx0 = int(rng.integers(0, n))
    centers[0] = feats[idx0]
    d2 = np.sum((feats - centers[0]) ** 2, axis=1)
    for c in range(1, k):
        tot = float(d2.sum())
        if tot <= 1e-12:
            centers[c] = feats[int(rng.integers(0, n))]
        else:
            probs = d2 / tot
            pick = int(rng.choice(n, p=probs))
            centers[c] = feats[pick]
        cand = np.sum((feats - centers[c]) ** 2, axis=1)
        d2 = np.minimum(d2, cand)

    labels = np.zeros(n, dtype=np.int32)
    for _ in range(iters):
        # Chunked distance computation keeps peak RAM small even for 64k curves.
        new_labels = np.empty(n, dtype=np.int32)
        c_norm2 = np.sum(centers * centers, axis=1)[None, :]
        step = 4096
        for lo in range(0, n, step):
            blk = feats[lo:lo + step]
            dist = np.sum(blk * blk, axis=1, keepdims=True) + c_norm2 - 2.0 * (blk @ centers.T)
            new_labels[lo:lo + step] = np.argmin(dist, axis=1)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for c in range(k):
            mask = labels == c
            if np.any(mask):
                centers[c] = feats[mask].mean(axis=0)
    return labels


def _bake_anime_gradient_atlas(width=512, height=512):
    """Bake a crisp stylized anime hair strip RGBA8 atlas pair (albedo gradient + gentle fiber normal)."""
    v = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]  # V=0 root -> V=1 tip
    u = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    # Subtle root shadow, vibrant mid-tone, soft cel specular angel-ring band around V=0.36, airy tips.
    root_dip = 0.58 + 0.42 * np.clip(v / 0.22, 0.0, 1.0)
    angel_ring = 0.14 * np.exp(-((v - 0.36) / 0.065) ** 2) * (0.75 + 0.25 * np.cos(u * 2.0 * np.pi * 4.0))
    tip_lift = 0.08 * np.clip((v - 0.65) / 0.35, 0.0, 1.0)
    fine_lines = 0.035 * np.sin(u * 2.0 * np.pi * 32.0) * (1.0 - 0.6 * v)
    lum = np.clip(root_dip + angel_ring + tip_lift + fine_lines, 0.15, 1.18)

    # Neutral white tint base so VertexColor("Color") carries exact per-blade hair color cleanly.
    alb_rgba = np.ones((height, width, 4), dtype=np.float32)
    alb_rgba[:, :, :3] = np.clip(lum[:, :, None], 0.0, 1.0)
    albedo_u8 = np.clip(np.round(alb_rgba * 255.0), 0, 255).astype(np.uint8)

    # Subtle longitudinal fiber normal map (tangent-space OpenGL +Y up).
    nx = 0.09 * np.cos(u * 2.0 * np.pi * 24.0) * np.ones((height, 1), dtype=np.float32)
    ny = np.zeros((height, width), dtype=np.float32)
    nz = np.sqrt(np.maximum(1.0 - nx * nx - ny * ny, 0.01))
    nrm_rgba = np.ones((height, width, 4), dtype=np.float32)
    nrm_rgba[:, :, 0] = nx * 0.5 + 0.5
    nrm_rgba[:, :, 1] = ny * 0.5 + 0.5
    nrm_rgba[:, :, 2] = nz * 0.5 + 0.5
    normal_u8 = np.clip(np.round(nrm_rgba * 255.0), 0, 255).astype(np.uint8)

    # Data plane (R=id=0.5, G=v, B=root AO in [0.45, 1.0], A=1).
    dat_rgba = np.ones((height, width, 4), dtype=np.float32)
    dat_rgba[:, :, 0] = 0.5
    dat_rgba[:, :, 1] = np.broadcast_to(v, (height, width))
    dat_rgba[:, :, 2] = np.broadcast_to(np.clip(root_dip, 0.45, 1.0), (height, width))
    data_u8 = np.clip(np.round(dat_rgba * 255.0), 0, 255).astype(np.uint8)
    return {
        "albedo_alpha": {"width": int(width), "height": int(height), "pixels": albedo_u8},
        "normal_flow": {"width": int(width), "height": int(height), "pixels": normal_u8},
        "attr_id_depth": {"width": int(width), "height": int(height), "pixels": data_u8},
    }


def _loft_single_anime_blade(centerline, widths, depths, cranial_center, base_color_rgba, role_id):
    """Loft a single 4-sided closed bevelled VRoid anime foil blade with root cap & welded pointed tip.

    Cross-section per ring (4 vertices):
      0 = Right knife-edge (+B * w)
      1 = Outer ridge crest (+N * ridge_h)
      2 = Left knife-edge (-B * w)
      3 = Inner backing trough (-N * back_h)
    """
    k = len(centerline)  # >= 4 stations, station k-1 is the welded tip apex.
    n_rings = k - 1
    tangents = np.zeros((k, 3), dtype=np.float64)
    tangents[0] = centerline[1] - centerline[0]
    tangents[-1] = centerline[-1] - centerline[-2]
    if k > 2:
        tangents[1:-1] = centerline[2:] - centerline[:-2]
    tl = np.linalg.norm(tangents, axis=1, keepdims=True)
    tangents = np.where(tl > 1e-8, tangents / np.maximum(tl, 1e-8), np.array([[0.0, 0.0, -1.0]]))

    # Compute smooth outward normal N biased away from cranial_center and orthogonalized to tangent T.
    normals = np.zeros((k, 3), dtype=np.float64)
    binormals = np.zeros((k, 3), dtype=np.float64)
    prev_b = None
    for i in range(k):
        t = tangents[i]
        rad = centerline[i] - cranial_center
        rad = rad - np.dot(rad, t) * t
        rl = float(np.linalg.norm(rad))
        if rl < 1e-6:
            ref = np.array([0.0, -1.0, 0.0]) if abs(t[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
            rad = ref - np.dot(ref, t) * t
            rl = max(float(np.linalg.norm(rad)), 1e-6)
        n = rad / rl
        b = np.cross(t, n)
        bl = float(np.linalg.norm(b))
        b = b / max(bl, 1e-6)
        if prev_b is not None and float(np.dot(b, prev_b)) < 0.0:
            b = -b
            n = -n
        prev_b = b
        normals[i] = n
        binormals[i] = b

    # Assemble ring vertices (n_rings * 4) + 1 welded tip apex vertex.
    v_count = n_rings * 4 + 1
    verts = np.empty((v_count, 3), dtype=np.float32)
    vnrms = np.empty((v_count, 3), dtype=np.float32)
    vcols = np.empty((v_count, 4), dtype=np.float32)

    bc = np.clip(np.asarray(base_color_rgba, dtype=np.float32).reshape(4), 0.02, 1.0)
    bc[3] = 1.0
    for i in range(n_rings):
        t_frac = i / float(max(1, k - 1))
        w = float(widths[i])
        ridge_h = float(depths[i]) * 0.62
        back_h = float(depths[i]) * 0.38
        c = centerline[i]
        b, n = binormals[i], normals[i]
        ring_p = np.array([
            c + b * w,
            c + n * ridge_h,
            c - b * w,
            c - n * back_h,
        ], dtype=np.float32)
        ring_n = np.array([
            (b * 0.72 + n * 0.69),
            n,
            (-b * 0.72 + n * 0.69),
            -n,
        ], dtype=np.float32)
        ring_n /= np.maximum(np.linalg.norm(ring_n, axis=1, keepdims=True), 1e-6)
        verts[i * 4:(i + 1) * 4] = ring_p
        vnrms[i * 4:(i + 1) * 4] = ring_n
        # Root AO darkening + subtle back-face AO so blades read with crisp anime depth.
        ao_v = 0.70 + 0.30 * min(1.0, t_frac / 0.28)
        for corner, side_ao in enumerate((0.96, 1.04, 0.96, 0.74)):
            vcols[i * 4 + corner, :3] = np.clip(bc[:3] * ao_v * side_ao, 0.0, 1.0)
            vcols[i * 4 + corner, 3] = 1.0

    tip_idx = n_rings * 4
    verts[tip_idx] = centerline[-1].astype(np.float32)
    vnrms[tip_idx] = normals[-1].astype(np.float32)
    vcols[tip_idx, :3] = np.clip(bc[:3] * 1.05, 0.0, 1.0)
    vcols[tip_idx, 3] = 1.0

    # Quad body faces between consecutive rings (outward CCW: (r0+s, r1+s, r1+sn, r0+sn)).
    quads = []
    quad_uvs = []
    u_coords = (0.0, 0.25, 0.50, 0.75, 1.0)
    for i in range(n_rings - 1):
        v0 = i / float(max(1, k - 1))
        v1 = (i + 1) / float(max(1, k - 1))
        r0 = i * 4
        r1 = (i + 1) * 4
        for s in range(4):
            sn = (s + 1) % 4
            quads.append((r0 + s, r1 + s, r1 + sn, r0 + sn))
            quad_uvs.extend(((u_coords[s], v0), (u_coords[s], v1), (u_coords[s + 1], v1), (u_coords[s + 1], v0)))

    # Triangulated copy of quad body + outward root cap (2 tris) + outward welded tip fan (4 tris).
    tris = []
    tri_uvs = []
    for qi, q in enumerate(quads):
        q0, q1, q2, q3 = q
        uv0, uv1, uv2, uv3 = quad_uvs[qi * 4:qi * 4 + 4]
        tris.append((q0, q1, q2))
        tris.append((q0, q2, q3))
        tri_uvs.extend((uv0, uv1, uv2, uv0, uv2, uv3))

    # Root cap (2 tris closing ring 0, outward facing toward -T, non-degenerate root-band UVs).
    tris.append((0, 1, 2))
    tris.append((0, 2, 3))
    c0, c1, c2, c3 = (0.10, 0.02), (0.35, 0.045), (0.60, 0.02), (0.35, 0.005)
    tri_uvs.extend((c0, c1, c2, c0, c2, c3))

    # Welded pointed tip fan (4 outward tris from last ring to tip_idx).
    v_last = (n_rings - 1) / float(max(1, k - 1))
    rlast = (n_rings - 1) * 4
    for s in range(4):
        sn = (s + 1) % 4
        tris.append((rlast + s, tip_idx, rlast + sn))
        u_mid = 0.5 * (u_coords[s] + u_coords[s + 1])
        tri_uvs.extend(((u_coords[s], v_last), (u_mid, 1.0), (u_coords[s + 1], v_last)))

    return {
        "verts": verts,
        "normals": vnrms,
        "colors": vcols,
        "quads": np.asarray(quads, dtype=np.int32),
        "quad_uvs": np.asarray(quad_uvs, dtype=np.float32),
        "tris": np.asarray(tris, dtype=np.int32),
        "tri_uvs": np.asarray(tri_uvs, dtype=np.float32),
        "role": int(role_id),
        "centerline": centerline,
    }


def _forward_vec(facing_axis):
    axis = str(facing_axis or "-Y").strip().upper()
    return {
        "-Y": np.array([0.0, -1.0, 0.0]),
        "+Y": np.array([0.0, 1.0, 0.0]),
        "+X": np.array([1.0, 0.0, 0.0]),
        "-X": np.array([-1.0, 0.0, 0.0]),
    }.get(axis, np.array([0.0, -1.0, 0.0]))


def convert_curves_to_anime_blades(
    strands, *, strand_colors=None, lock_ids=None, cranial_center=None,
    triangle_budget=16000, blade_count=None, width_scale=1.0, seed=519201,
    atlas_resolution=512, facing_axis="-Y",
):
    """Convert realistic hair curves into a Cards v2 compatible closed 3D anime foil blade payload.

    Args:
        strands: Sequence of ``(M_i, 3)`` polylines (world-space meters), or ``(N, K, 3)`` array.
        strand_colors: Optional ``(N, 3|4)`` linear RGB/RGBA per strand.
        lock_ids: Optional ``(N,)`` integer macro-lock IDs (e.g. from native AnyHair volumetric groom).
        cranial_center: Optional ``(3,)`` head center; inferred from roots in local frame if omitted.
        triangle_budget: Target triangle count (controls blade count & ring stations).
    Returns:
        Solved dict matching ``solve_hair_cards_v2`` layout (ready for ``materialize_cards_v2_mesh`` &
        ``build_cards_v2_material``) plus ``blade_centerlines`` for Hair Card Studio ``Curves`` view.
    """
    min_len_m = 0.010
    valid_strands = []
    valid_idx = []
    for i, s in enumerate(strands):
        arr = np.asarray(s, dtype=np.float64)
        if arr.ndim != 2 or arr.shape[1] != 3 or len(arr) < 2 or not np.all(np.isfinite(arr)):
            continue
        # Collapse consecutive duplicate points so zero-length segments never poison tangents.
        seg_d = np.linalg.norm(arr[1:] - arr[:-1], axis=1)
        keep = np.concatenate([[True], seg_d > 1e-7])
        arr = arr[keep]
        if len(arr) < 2:
            continue
        tot_len = float(np.sum(np.linalg.norm(arr[1:] - arr[:-1], axis=1)))
        if tot_len < min_len_m:
            continue
        valid_strands.append(arr)
        valid_idx.append(i)
    if not valid_strands:
        raise ValueError("convert_curves_to_anime_blades: no valid hair strands with length >= 1.0 cm")

    n_valid = len(valid_strands)
    budget = max(800, min(120000, int(triangle_budget)))
    # Each blade with K stations has (K-2)*8 + 6 tris. Pick K=10 (70 tris/blade) or K=8 (54 tris/blade).
    stations = 10 if budget >= 6000 else 8
    tris_per_blade = (stations - 2) * 8 + 6
    target_blades = int(blade_count) if blade_count is not None else max(18, min(320, budget // tris_per_blade))
    target_blades = max(1, min(target_blades, n_valid))

    # Resample all strands to `stations` (if > 4096 input curves, deterministically subsample for clustering speed).
    rng = np.random.default_rng(int(seed))
    if n_valid > 4096:
        sub_sel = np.sort(rng.choice(n_valid, size=4096, replace=False))
    else:
        sub_sel = np.arange(n_valid, dtype=np.int32)

    pts = np.stack([_resample_polyline(valid_strands[int(i)], stations) for i in sub_sel], axis=0)
    n_sub = len(pts)

    if strand_colors is not None:
        sc = np.asarray(strand_colors, dtype=np.float32)
        if len(sc) >= max(valid_idx) + 1:
            sub_cols = sc[[valid_idx[int(i)] for i in sub_sel]]
            if sub_cols.shape[1] == 3:
                sub_cols = np.column_stack([sub_cols, np.ones(n_sub, dtype=np.float32)])
        else:
            sub_cols = np.tile(np.array([[0.22, 0.28, 0.48, 1.0]], dtype=np.float32), (n_sub, 1))
    else:
        sub_cols = np.tile(np.array([[0.22, 0.28, 0.48, 1.0]], dtype=np.float32), (n_sub, 1))

    # Work in a translation-invariant root frame when no real head_object center is provided.
    roots = pts[:, 0, :]
    root_mean = roots.mean(axis=0)
    mean_dir = (pts[:, -1, :] - roots).mean(axis=0)
    mdl = float(np.linalg.norm(mean_dir))
    mean_dir = mean_dir / mdl if mdl > 1e-6 else np.array([0.0, 0.0, -1.0])
    if cranial_center is None:
        root_span = float(np.max(np.ptp(roots, axis=0))) if n_sub > 1 else 0.0
        # Shift center smoothly inward along strand growth direction so width/normals are translation-invariant.
        c_ctr = root_mean + mean_dir * max(0.06, root_span * 0.42)
    else:
        c_ctr = np.asarray(cranial_center, dtype=np.float64).reshape(3)

    # Cluster into cohesive anime locks using lock_ids if well-distributed, else deterministic k-means++.
    use_locks = False
    if lock_ids is not None:
        l_arr = np.asarray(lock_ids, dtype=np.int32)
        if len(l_arr) >= max(valid_idx) + 1:
            sub_locks = l_arr[[valid_idx[int(i)] for i in sub_sel]]
            uniq_l = np.unique(sub_locks[sub_locks >= 0])
            if 12 <= len(uniq_l) <= target_blades * 2:
                use_locks = True
    rel_pts = pts - root_mean[None, None, :]
    if use_locks:
        uniq_l, inv = np.unique(sub_locks, return_inverse=True)
        if len(uniq_l) <= target_blades:
            labels = inv.astype(np.int32)
        else:
            l_feats = np.zeros((len(uniq_l), 9), dtype=np.float64)
            mid_i = stations // 2
            for li in range(len(uniq_l)):
                m = inv == li
                l_feats[li] = np.concatenate([rel_pts[m, 0].mean(0) * 1.4, rel_pts[m, mid_i].mean(0), rel_pts[m, -1].mean(0) * 1.2])
            l_map = _cluster_strands_kmeans(l_feats, target_blades, rng)
            labels = l_map[inv]
    else:
        mid_i = stations // 2
        feats = np.concatenate([rel_pts[:, 0, :] * 1.4, rel_pts[:, mid_i, :], rel_pts[:, -1, :] * 1.2], axis=1)
        labels = _cluster_strands_kmeans(feats, target_blades, rng)

    root_dists = np.linalg.norm(roots - c_ctr[None, :], axis=1)
    med_len = float(np.median(np.sum(np.linalg.norm(pts[:, 1:, :] - pts[:, :-1, :], axis=2), axis=1)))
    if cranial_center is None:
        head_rad = float(np.clip(np.median(root_dists), 0.075, max(0.115, med_len * 0.45)))
    else:
        head_rad = float(np.clip(np.median(root_dists), 0.075, 0.25))
    fwd_vec = _forward_vec(facing_axis)
    t_grid = np.linspace(0.0, 1.0, stations, dtype=np.float64)
    # Stylized VRoid anime width profile: anchored root -> sculpted fullness at mid -> razor tip.
    anime_taper = np.where(t_grid < 0.30, 0.72 + 0.28 * (t_grid / 0.30), np.power(np.clip((1.0 - t_grid) / 0.70, 0.0, 1.0), 0.72))
    anime_taper[-1] = 0.0

    v_list, n_list, c_list, q_list, quv_list, t_list, tuv_list = [], [], [], [], [], [], []
    ranges = []
    centerlines = []
    v_off = q_off = t_off = 0

    for cid in np.unique(labels).tolist():
        mask = labels == cid
        grp = pts[mask]
        if len(grp) == 0:
            continue
        cl = grp.mean(axis=0)
        seg_l = float(np.sum(np.linalg.norm(cl[1:] - cl[:-1], axis=1)))
        if seg_l < min_len_m:
            continue
        # Measure cross-sectional spread of member strands around centerline to scale blade width naturally!
        spread = np.sqrt(np.mean(np.sum((grp - cl[None, :, :]) ** 2, axis=2), axis=0))
        base_w = float(np.clip(np.median(spread[1:-1]) * 1.35, head_rad * 0.075, head_rad * 0.26)) * float(width_scale)
        widths = np.maximum(base_w * anime_taper, head_rad * 0.008)
        widths[-1] = 0.0
        depths = np.maximum(widths * 0.42, head_rad * 0.006)
        depths[-1] = 0.0

        # Assign Hair Card Studio layer role by radial distance & facing_axis (0=inner, 1=primary, 2=bangs/detail).
        root_rel = cl[0] - c_ctr
        r_dist = float(np.linalg.norm(root_rel))
        role = 0 if r_dist < head_rad * 0.96 else (2 if float(np.dot(root_rel, fwd_vec)) > head_rad * 0.35 else 1)
        mean_col = sub_cols[mask].mean(axis=0)

        blade = _loft_single_anime_blade(cl, widths, depths, c_ctr, mean_col, role)
        nv_b = len(blade["verts"])
        nq_b = len(blade["quads"]) * 4
        nt_b = len(blade["tris"]) * 3

        v_list.append(blade["verts"])
        n_list.append(blade["normals"])
        c_list.append(blade["colors"])
        q_list.append(blade["quads"] + v_off)
        quv_list.append(blade["quad_uvs"])
        t_list.append(blade["tris"] + v_off)
        tuv_list.append(blade["tri_uvs"])
        centerlines.append(cl)
        ranges.append({
            "first_vertex": v_off, "vertex_count": nv_b,
            "first_index": t_off, "index_count": nt_b,
            "first_quad_index": q_off, "quad_index_count": nq_b,
            "structural_lock_id": int(cid), "component_id": 0,
            "feature_role": role, "layer_role": role,
            "tip_archetype": 1, "tile_index": 0,
            "is_closed_tube": 1, "flags": AH_CARD_V2_RANGE_LOFT_CAPS,
        })
        v_off += nv_b
        q_off += nq_b
        t_off += nt_b

    if not v_list:
        raise ValueError("convert_curves_to_anime_blades: clustering produced 0 blades")

    verts = np.vstack(v_list)
    normals = np.vstack(n_list)
    colors = np.vstack(c_list)
    quads = np.vstack(q_list)
    quad_uv = np.vstack(quv_list)
    indices = np.vstack(t_list)
    index_uv = np.vstack(tuv_list)
    ares = min((256, 512, 1024, 2048, 4096), key=lambda x: abs(x - int(atlas_resolution)))
    planes = _bake_anime_gradient_atlas(width=ares, height=ares)
    warns = [f"atlas_resolution_rounded:{int(atlas_resolution)}->{ares}"] if int(atlas_resolution) != ares else []

    return {
        "card_style": "ANIME_BLADES",
        "material_mode": "OPAQUE",
        "has_baked_ao": True,
        "ao_source": "stylized_root_gradient",
        "warnings": warns,
        "vertices": verts,
        "normals": normals,
        "colors": colors,
        "indices": indices,
        "quads": quads,
        "index_uv": index_uv,
        "quad_index_uv": quad_uv,
        "card_ranges": ranges,
        "atlas_planes": planes,
        "blade_centerlines": centerlines,
        "motion_rig": {"available": False, "guides": 0, "groups": 0},
        "stats": {
            "vertex_count": int(len(verts)),
            "triangle_count": int(len(indices)),
            "quad_count": int(len(quads)),
            "card_count": int(len(ranges)),
            "tile_count": 1,
            "structural_lock_count": int(len(ranges)),
            "triangle_budget": int(budget),
            "closed_tube_count": int(len(ranges)),
            "source_curve_count": int(n_valid),
            "atlas_width": int(ares),
            "atlas_height": int(ares),
        },
    }
