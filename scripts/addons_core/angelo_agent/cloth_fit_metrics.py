# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Truthful cloth-fit metrics and body-signed-distance multi-layer ordering & verification.

Fixes two critical multi-layer defects:
1. Inner-thigh / inner-arm normal flip: replaces the garment-centroid radial normal heuristic with
   monotonic body-signed-distance ordering (``sd_body(outer) >= sd_body(nearest_inner) + sep``),
   pushing strictly along the outward body normal so opposing limb surfaces never invert.
2. Silent depth blind spot: removes the ``sd > -0.045`` cutoff so deep inversions (e.g. 48 mm+)
   are truthfully detected, measured, and resolved rather than reported as 0 clips.

Lazy-imports ``numpy``; imports NO ``bpy``.
"""


def measure_edge_strain(verts, edges, rest_lens, len_eps=1e-9):
    """Compute exact ``(mean_strain, max_strain)`` across ``edges`` relative to ``rest_lens``."""
    import numpy as np

    if len(edges) == 0 or len(rest_lens) == 0:
        return 0.0, 0.0
    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    cur = np.linalg.norm(verts[e[:, 1]] - verts[e[:, 0]], axis=1)
    rl = np.asarray(rest_lens, dtype=np.float64)
    strain = np.abs(cur - rl) / np.maximum(rl, len_eps)
    return round(float(np.mean(strain)), 4), round(float(np.max(strain)), 4)


def infer_layer_orders_from_body(layer_verts_list, body_query, preferred_orders=None):
    """Infer deterministic inner-to-outer layer ordering by median body signed distance.

    Preserves explicit ``preferred_orders`` when provided and non-empty; otherwise ranks garments
    by their median distance from the body surface (closest = L1, next = L2, ...).
    """
    import numpy as np

    n = len(layer_verts_list)
    if n == 0:
        return []
    if preferred_orders and len(preferred_orders) == n:
        return [int(x) for x in preferred_orders]
    meds = []
    for idx, verts in enumerate(layer_verts_list):
        if len(verts) == 0:
            meds.append((0.0, idx))
            continue
        _n, _nm, sd = body_query(verts)
        meds.append((float(np.median(sd)), idx))
    meds.sort(key=lambda item: (item[0], item[1]))
    orders = [1] * n
    for rank, (_m, orig_idx) in enumerate(meds):
        orders[orig_idx] = min(4, 1 + rank)
    return orders


def _surface_nearest_with_tri(pts, inner_index, max_search_r):
    """Query cached ``MeshSurfaceIndex`` returning ``(near, tri_idx, bary, dist, hit_mask)``."""
    return inner_index.query_closest(pts, max_search_r=max_search_r)


def _inner_outward_sign(inner_index, body_query):
    """Return coherent outward triangle-normal orientation (+1 or -1) for ``inner_index``, cached on the index."""
    sign = getattr(inner_index, "_cached_outward_sign", None)
    if sign is not None:
        return sign
    import numpy as np

    if inner_index is None or inner_index.num_tris == 0:
        return 1.0
    cents = (inner_index._a + inner_index._b + inner_index._c) / 3.0
    # Sample up to 512 triangles evenly across the inner mesh to determine outward winding reliably.
    step = max(1, len(cents) // 512)
    sample_c = cents[::step]
    sample_n = inner_index._fn[::step]
    _bn, bnorm, bsd = body_query(sample_c)
    near_m = bsd <= 0.12
    dots = np.einsum("ij,ij->i", sample_n[near_m], bnorm[near_m]) if np.any(near_m) else np.einsum("ij,ij->i", sample_n, bnorm)
    sign = 1.0 if (len(dots) == 0 or float(np.median(dots)) >= 0.0) else -1.0
    inner_index._cached_outward_sign = sign
    return sign


def _oriented_tri_normals(inner_index, tri_idx, fallback_normals, body_query):
    """Return smooth outward surface normals for ``tri_idx`` on ``inner_index``."""
    import numpy as np

    sign = _inner_outward_sign(inner_index, body_query)
    out = np.asarray(fallback_normals, dtype=np.float64).copy()
    ok = (tri_idx >= 0) & (tri_idx < inner_index.num_tris)
    if np.any(ok):
        out[ok] = inner_index._fn[tri_idx[ok]] * sign
    return out


def measure_inter_layer_penetration_bsd(
    outer_pts,
    inner_index,
    body_query,
    *,
    max_search_r=0.14,
    pen_eps=1e-4,
    normal_dot_min=0.25,
    far_from_body_m=0.09,
):
    """Truthfully measure outer-behind-inner penetration using body signed-distance ordering.

    Never drops deep inversions (no -45 mm cutoff) and never flips normals at inner thighs/arms.
    Uses monotonic body signed distance near the body (``<= far_from_body_m``) and the inner
    garment's own outward-oriented triangle normal on far flared hems/sleeves (where body Voronoi
    normals jump across torso/arm medial axes).
    Returns ``(clipped_count, max_pen_mm, pen_depth_array)``.
    """
    import numpy as np

    pts = np.asarray(outer_pts, dtype=np.float64)
    n = len(pts)
    pen_depth = np.zeros(n, dtype=np.float64)
    if n == 0 or inner_index is None or inner_index.num_tris == 0:
        return 0, 0.0, pen_depth

    near, tri_idx, _bary, _dist, hit_mask = _surface_nearest_with_tri(pts, inner_index, max_search_r)
    if not np.any(hit_mask):
        return 0, 0.0, pen_depth

    hi = np.flatnonzero(hit_mask)
    _on, o_bnorm, o_bsd = body_query(pts[hi])
    _in, i_bnorm, i_bsd = body_query(near[hi])
    same_side = np.einsum("ij,ij->i", o_bnorm, i_bnorm) >= float(normal_dot_min)

    # Near the body (<= far_from_body_m): monotonic body signed distance is exact everywhere,
    # including inner thighs, inner arms, crotch, and deep 48mm+ inversions.
    near_body = same_side & (i_bsd <= float(far_from_body_m))
    if np.any(near_body):
        diff = i_bsd[near_body] - o_bsd[near_body]
        pen = np.where(diff > pen_eps, diff, 0.0)
        pen_depth[hi[near_body]] = pen

    # Far flared hems / loose sleeves (> far_from_body_m from body): use the inner sheet's own
    # outward-oriented surface normal so body medial-axis normal discontinuities cannot flip signs.
    far_body = i_bsd > float(far_from_body_m)
    if np.any(far_body):
        fi = hi[far_body]
        far_n = _oriented_tri_normals(inner_index, tri_idx[fi], i_bnorm[far_body], body_query)
        signed_far = np.einsum("ij,ij->i", pts[fi] - near[fi], far_n)
        pen_f = np.where(signed_far < -pen_eps, -signed_far, 0.0)
        pen_depth[fi] = pen_f

    clipped = int(np.count_nonzero(pen_depth > pen_eps))
    max_mm = round(float(np.max(pen_depth)) * 1000.0, 3) if clipped else 0.0
    return clipped, max_mm, pen_depth


def _eval_gap_and_push_normal(pts, near, tri_idx, inner_index, body_query, normal_dot_min=0.25, far_from_body_m=0.09):
    """Evaluate ``(active_mask, gap_m, push_normal_Nx3)`` consistently with ``measure_inter_layer_penetration_bsd``."""
    import numpy as np

    _on, o_bnorm, o_bsd = body_query(pts)
    _in, i_bnorm, i_bsd = body_query(near)
    near_m = i_bsd <= float(far_from_body_m)
    same_side = np.einsum("ij,ij->i", o_bnorm, i_bnorm) >= float(normal_dot_min)
    active = (near_m & same_side) | (~near_m)

    push_n = np.empty_like(i_bnorm)
    gap = np.full(len(pts), 1e6, dtype=np.float64)

    nm_act = near_m & same_side
    if np.any(nm_act):
        # Blend outer and inner body normals so stepping monotonically raises o_bsd without medial drift.
        pn = o_bnorm[nm_act] + i_bnorm[nm_act]
        pl = np.linalg.norm(pn, axis=1, keepdims=True)
        pn = np.where(pl > 1e-8, pn / np.maximum(pl, 1e-8), i_bnorm[nm_act])
        push_n[nm_act] = pn
        gap[nm_act] = o_bsd[nm_act] - i_bsd[nm_act]

    far_m = ~near_m
    if np.any(far_m):
        fn = _oriented_tri_normals(inner_index, tri_idx[far_m], i_bnorm[far_m], body_query)
        push_n[far_m] = fn
        gap[far_m] = np.einsum("ij,ij->i", pts[far_m] - near[far_m], fn)

    return active, gap, push_n


def project_layer_separation_bsd(
    outer_x,
    outer_idx,
    outer_tris,
    inner_x,
    inner_index,
    sep_m,
    body_query,
    *,
    friction=0.35,
    prev_outer=None,
    inner_yield=0.0,
    inner_cloth_mask=None,
    inner_pin_w=None,
    max_search_r=0.14,
    include_centroids=True,
):
    """Separate ``outer_x`` cleanly outside ``inner_x`` by ``sep_m`` using body-signed-distance ordering.

    Uses returned hit triangle vertices & barycentrics for O(P) ``inner_yield`` (eliminating the
    O(P * N_inner) quadratic vertex scan), and pushes triangle centroids BEFORE exact vertex
    clearance so curved shells cannot nudge an already-cleared vertex back inside.
    """
    import numpy as np

    if len(outer_idx) == 0 or inner_index is None or inner_index.num_tris == 0:
        return 0, 0.0

    # 1. Triangle centroid separation first (clamped so grazing faces never overshoot vertices sideways).
    if include_centroids and len(outer_tris) > 0:
        cents = (outer_x[outer_tris[:, 0]] + outer_x[outer_tris[:, 1]] + outer_x[outer_tris[:, 2]]) / 3.0
        c_near, c_ti, _cb, _cd, c_hm = _surface_nearest_with_tri(cents, inner_index, max(0.06, sep_m * 5.0))
        if np.any(c_hm):
            ch_loc = np.flatnonzero(c_hm)
            c_act, c_gap, c_pn = _eval_gap_and_push_normal(
                cents[ch_loc], c_near[ch_loc], c_ti[ch_loc], inner_index, body_query,
            )
            c_hit = c_act & (c_gap < sep_m * 0.90)
            if np.any(c_hit):
                push_mag = np.clip(sep_m - c_gap[c_hit], sep_m * 0.25, max(sep_m * 2.5, 0.012))
                delta = c_pn[c_hit] * push_mag[:, None]
                ht = outer_tris[ch_loc[c_hit]]
                acc = np.zeros_like(outer_x)
                cnt = np.zeros(len(outer_x), dtype=np.float64)
                for col in range(3):
                    np.add.at(acc, ht[:, col], delta)
                    np.add.at(cnt, ht[:, col], 1.0)
                nz = cnt > 0.0
                outer_x[nz] += acc[nz] / cnt[nz, None]

    # 2. Exact vertex projection + O(P) barycentric inner_yield.
    search_r = max(float(max_search_r), float(sep_m) * 8.0)
    near, tri_idx, bary, _dist, hit_mask = _surface_nearest_with_tri(outer_x[outer_idx], inner_index, search_r)
    if not np.any(hit_mask):
        return 0, 0.0

    h_loc = np.flatnonzero(hit_mask)
    hi_all = outer_idx[h_loc]
    active, gap, push_all = _eval_gap_and_push_normal(
        outer_x[hi_all], near[h_loc], tri_idx[h_loc], inner_index, body_query,
    )
    if not np.any(active):
        return 0, 0.0

    valid_pen = active & (gap < sep_m)
    clipped = int(np.count_nonzero(active & (gap < -1e-4)))
    neg = -gap[active & (gap < 0.0)]
    max_pen_m = float(np.max(neg)) if len(neg) else 0.0

    if np.any(valid_pen):
        sel_loc = h_loc[valid_pen]
        hi = outer_idx[sel_loc]
        push_n = push_all[valid_pen]
        need = sep_m - gap[valid_pen]
        target = outer_x[hi] + push_n * need[:, None]
        if prev_outer is not None and friction > 0.0:
            disp = target - prev_outer[hi]
            n_comp = np.sum(disp * push_n, axis=1, keepdims=True) * push_n
            t_comp = disp - n_comp
            outer_x[hi] = prev_outer[hi] + n_comp + t_comp * (1.0 - friction)
            re_delta = np.sum((outer_x[hi] - target) * push_n, axis=1)
            short = re_delta < 0.0
            if np.any(short):
                outer_x[hi[short]] -= push_n[short] * re_delta[short][:, None]
        else:
            outer_x[hi] = target

        if inner_yield > 0.0 and len(inner_x) > 0:
            hit_t = tri_idx[sel_loc]
            hit_b = bary[sel_loc]
            ok_t = (hit_t >= 0) & (hit_t < len(inner_index.tris))
            if np.any(ok_t):
                t_verts = inner_index.tris[hit_t[ok_t]]
                b_w = hit_b[ok_t]
                d_push = np.minimum(need[ok_t] * float(inner_yield), sep_m * 0.25)
                y_vec = -push_n[ok_t] * d_push[:, None]
                acc = np.zeros_like(inner_x)
                wacc = np.zeros(len(inner_x), dtype=np.float64)
                for col in range(3):
                    vi = t_verts[:, col]
                    bw = b_w[:, col]
                    np.add.at(acc, vi, y_vec * bw[:, None])
                    np.add.at(wacc, vi, bw)
                move = wacc > 1e-8
                if inner_cloth_mask is not None:
                    move &= inner_cloth_mask
                if inner_pin_w is not None:
                    scale = np.maximum(0.0, 1.0 - inner_pin_w[move])[:, None]
                    inner_x[move] += (acc[move] / wacc[move, None]) * scale
                else:
                    inner_x[move] += acc[move] / wacc[move, None]

    return clipped, max_pen_m


def enforce_rigid_island_clearance(x, rigid_islands, body_query, clearance_m):
    """Translate any penetrating rigid island as a rigid body along its outward body normal."""
    import numpy as np

    for comp in rigid_islands:
        if not comp:
            continue
        idx = np.asarray(comp, dtype=np.int32)
        for _ in range(4):
            _near, norm, sd = body_query(x[idx])
            min_sd = float(np.min(sd))
            if min_sd >= clearance_m:
                break
            deep = int(np.argmin(sd))
            push_dir = norm[deep]
            plen = float(np.linalg.norm(push_dir))
            push_dir = np.array([0.0, -1.0, 0.0]) if plen < 1e-6 else (push_dir / plen)
            x[idx] += push_dir * (clearance_m - min_sd + 0.0005)


def restore_lining_shell_offset(x, lining_mask, lining_partner, lining_thick, body_query):
    """Preserve double-walled garment thickness so outer shell stays strictly outside pushed inner lining."""
    import numpy as np

    li = np.flatnonzero(lining_mask & (lining_partner >= 0) & (lining_thick > 1e-4))
    if len(li) == 0:
        return
    oi = lining_partner[li]
    _ni, bnorm_i, _sdi = body_query(x[li])
    _no, bnorm_o, _sdo = body_query(x[oi])
    same_hemi = np.einsum("ij,ij->i", bnorm_i, bnorm_o) > 0.50
    if not np.any(same_hemi):
        return
    li, oi, bnorm_o = li[same_hemi], oi[same_hemi], bnorm_o[same_hemi]
    cur_sep = np.einsum("ij,ij->i", x[oi] - x[li], bnorm_o)
    short = cur_sep < lining_thick[li]
    if np.any(short):
        need = (lining_thick[li[short]] - cur_sep[short])[:, None]
        # Pushing away from one surface can bury a rolled rim in the
        # opposite side of a tight fold. Keep its previous safe position.
        outer = oi[short]
        trial = x[outer] + bnorm_o[short] * need
        safe = body_query(trial)[2] >= np.minimum(_sdo[same_hemi][short], 0.0)
        x[outer[safe]] = trial[safe]


def run_python_multilayer_substeps(
    states, safe_body, *, steps, dt_sub, gravity_m_s2, layer_gap_m, self_collision, eps_m,
    proj_dist_fn, proj_body_fn, close_indices_fn,
):
    """Pure-NumPy fallback substep loop for multi-layer cloth when native solver is unavailable."""
    import numpy as np
    from .cloth_contact_hash import MeshSurfaceIndex, spatial_hash_self_collision

    dt2 = max(1e-6, float(dt_sub)) ** 2
    self_pairs_total = 0
    self_pairs_truncated = False
    substeps_run = 0
    converged = False
    min_settle = min(8, steps)

    settle_start = (2 * steps) // 3
    settle_span = float(max(1, steps - settle_start))
    for step in range(steps):
        substeps_run = step + 1
        max_disp = max_disp_2step = 0.0
        settle_t = min(1.0, (step - settle_start) / settle_span) if (steps >= 18 and step >= settle_start) else 0.0
        for st in states:
            if step >= 1:
                st["prev2"] = st["prev"]
            st["prev"] = st["x"].copy()
            base_damp = max(0.30, 1.0 - st["phys"]["damping"])
            st["vel"] *= max(0.12, base_damp * (1.0 - 0.55 * settle_t))
            ci = st["cloth_idx"]
            if len(ci):
                free = np.maximum(0.0, 1.0 - st["pin_w"][ci])
                st["vel"][ci, 2] -= gravity_m_s2 * dt2 * free
                st["x"][ci] += st["vel"][ci]
                pw = st["pin_w"][ci]
                has_pin = pw > 1e-4
                if np.any(has_pin):
                    pi = ci[has_pin]
                    tw = (0.45 * pw[has_pin])[:, None]
                    st["x"][pi] = st["x"][pi] * (1.0 - tw) + st["pin_targets"][pi] * tw

            s_k, b_k = st["phys"]["stiffness"], st["phys"]["bend_stiffness"]
            a_s = st.get("edge_alpha")
            if a_s is None:
                a_s = (st["phys"]["stretch_compliance"] * 0.012) / dt2
            a_b = (st["phys"]["bend_compliance"] * 0.003) / dt2
            lam_s = np.zeros(len(st["cloth_edges"]), dtype=np.float64)
            lam_b = np.zeros(len(st["bend_pairs"]), dtype=np.float64)
            lam_seam = np.zeros(len(st["seam_pairs"]), dtype=np.float64)
            for _ in range(5):
                if len(st["seam_pairs"]):
                    a_seam = (((1.0 - st["layer"].seam_stiffness) ** 2) * 0.004) / dt2
                    proj_dist_fn(st["x"], st["seam_pairs"], st["seam_lens"], st["inv_mass"], a_seam, lam_acc=lam_seam, clamp_lo=0.0, clamp_hi=1.02, strain_boost=1.15)
                proj_dist_fn(st["x"], st["cloth_edges"], st["rest_lens"], st["inv_mass"], a_s, lam_acc=lam_s, strain_boost=1.0 + 0.15 * s_k)
                if len(st["bend_pairs"]) and b_k > 0.02:
                    proj_dist_fn(st["x"], st["bend_pairs"], st["bend_lens"], st["inv_mass"], a_b, lam_acc=lam_b, clamp_lo=0.82, clamp_hi=1.18, strain_boost=1.0 + 0.15 * b_k)
            if self_collision and step % 2 == 0:
                sep_self = max(0.0012, st["phys"]["thickness_m"] * 1.45)
                sc_n, sc_trunc = spatial_hash_self_collision(st["x"], ci, st["excl_adj"], sep_self, st["inv_mass"], return_stats=True)
                self_pairs_total += sc_n
                self_pairs_truncated = self_pairs_truncated or sc_trunc

        step_idx = {}
        try:
            for idx_s, st in enumerate(states):
                proj_body_fn(
                    st["x"], st["cloth_idx"], st["cloth_tris"], safe_body, st["clearance_m"],
                    friction=st["phys"]["friction_skin"], prev_x=st["prev"], lining_mask=st["lining_mask"],
                    inv_mass=st["inv_mass"], query_cache=st["q_cache"], tri_max_edge=st["tri_max_edge"],
                )
                for prev_i in range(idx_s):
                    inner = states[prev_i]
                    if not len(inner["cloth_tris"]):
                        continue
                    if prev_i not in step_idx:
                        step_idx[prev_i] = MeshSurfaceIndex(inner["x"], inner["cloth_tris"])
                    sep = 0.5 * (inner["phys"]["thickness_m"] + st["phys"]["thickness_m"]) + layer_gap_m
                    mu_c = 0.5 * (inner["phys"]["friction_cloth"] + st["phys"]["friction_cloth"])
                    m_ratio = st["phys"]["area_density_kg_m2"] / max(
                        inner["phys"]["area_density_kg_m2"] + st["phys"]["area_density_kg_m2"], 1e-6,
                    )
                    cl_s, _mp_s = project_layer_separation_bsd(
                        st["x"], st["cloth_idx"], st["cloth_tris"], inner["x"], step_idx[prev_i], sep, safe_body,
                        friction=mu_c, prev_outer=st["prev"], inner_yield=0.12 * m_ratio,
                        inner_cloth_mask=inner["cmask"], inner_pin_w=inner["pin_w"],
                    )
                    if cl_s > 0:
                        proj_body_fn(
                            inner["x"], inner["cloth_idx"], inner["cloth_tris"], safe_body, inner["clearance_m"],
                            friction=0.0, lining_mask=inner["lining_mask"], inv_mass=inner["inv_mass"],
                            tri_max_edge=inner["tri_max_edge"],
                        )
                        step_idx[prev_i].close()
                        del step_idx[prev_i]
        finally:
            close_indices_fn(step_idx)

        check_2step = bool(self_collision and step >= 2 and (step % 2 == 0))
        for st in states:
            st["vel"] = st["x"] - st["prev"]
            if len(st["cloth_idx"]):
                ci = st["cloth_idx"]
                max_disp = max(max_disp, float(np.max(np.linalg.norm(st["vel"][ci], axis=1))))
                if check_2step and "prev2" in st:
                    max_disp_2step = max(max_disp_2step, float(np.max(np.linalg.norm(st["x"][ci] - st["prev2"][ci], axis=1))))
        if step + 1 >= min_settle and (max_disp < eps_m or (check_2step and max_disp_2step < eps_m and max_disp < 4.0 * eps_m)):
            converged = True
            break

    return substeps_run, converged, self_pairs_total, self_pairs_truncated


def push_outer_over_inner_bsd(outer_x, outer_cmask, outer_tris, inner_x, inner_cloth_idx, sep, body_query):
    """Reciprocal BSD push: lift outer triangles over inner vertices protruding between outer vertices."""
    import numpy as np
    from .cloth_contact_hash import MeshSurfaceIndex

    if len(outer_tris) == 0 or len(inner_cloth_idx) == 0:
        return 0
    out_idx = MeshSurfaceIndex(outer_x, outer_tris)
    try:
        ipts = inner_x[inner_cloth_idx]
        on, oti, ob, _od, ohit = out_idx.query_closest(ipts, max_search_r=max(float(sep) * 6.0, 0.040))
        ic = np.flatnonzero(ohit & (oti >= 0))
        if len(ic) == 0:
            return 0
        _, bni, sdi = body_query(ipts[ic])
        _, bno, sdo = body_query(on[ic])
        diff = on[ic] - ipts[ic]
        dn = np.einsum("ij,ij->i", diff, bni)
        dt = np.linalg.norm(diff - bni * dn[:, None], axis=1)
        ssep = np.where(sdi > 0.060, dn, sdo - sdi)
        hit = (np.einsum("ij,ij->i", bni, bno) >= 0.45) & (dt <= max(float(sep) * 2.2, 0.010)) & (ssep < sep)
        if not np.any(hit):
            return 0
        push_vec, push_mag2, moved = np.zeros_like(outer_x), np.zeros(len(outer_x), dtype=np.float64), 0
        for h_i in np.flatnonzero(hit):
            k = int(ic[h_i])
            deficit = min(float(sep) - float(ssep[h_i]), 0.045)
            if deficit <= 1e-5:
                continue
            tri, bw, bn = outer_tris[int(oti[k])], ob[k], bni[h_i]
            for c in range(3):
                ov = int(tri[c])
                if outer_cmask[ov]:
                    pv = bn * (deficit * (0.80 + 0.35 * max(0.0, float(bw[c]))))
                    l2 = float(np.dot(pv, pv))
                    if l2 > push_mag2[ov]:
                        push_mag2[ov], push_vec[ov] = l2, pv
            moved += 1
        active = push_mag2 > 0.0
        if np.any(active):
            outer_x[active] += push_vec[active]
        return moved
    finally:
        out_idx.close()
