# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy geometry sampling, hard-tie collapse, soft-anchor banding & mask/lock finalization.

Helper module split from ``weight_inpaint_core.py`` to keep every Angelo module comfortably below
the 500-line cap while keeping zero ``bpy`` dependencies.
"""

import numpy as np

from .weight_inpaint_numpy import (
    CONSTRAINT_HARD,
    CONSTRAINT_SOFT,
    CONSTRAINT_UNKNOWN,
)


_GRAM_REL_EPS = 64.0 * float(np.finfo(np.float64).eps)


def compute_barycentric_batch(pts, v0, v1, v2):
    """Exact Voronoi-clamped barycentric coordinates ``(N, 3)`` with scale-invariant degeneracy handling."""
    e0, e1, vp = v1 - v0, v2 - v0, pts - v0
    d00 = np.sum(e0 * e0, axis=1)
    d01 = np.sum(e0 * e1, axis=1)
    d11 = np.sum(e1 * e1, axis=1)
    d20 = np.sum(vp * e0, axis=1)
    d21 = np.sum(vp * e1, axis=1)
    denom = d00 * d11 - d01 * d01
    scale = d00 * d11
    good = (scale > 0.0) & (denom > _GRAM_REL_EPS * scale)
    sd = np.where(good, denom, 1.0)
    u = (d11 * d20 - d01 * d21) / sd
    w = (d00 * d21 - d01 * d20) / sd
    inside = good & (u >= 0.0) & (w >= 0.0) & (u + w <= 1.0)
    b = np.zeros((len(pts), 3), dtype=np.float64)
    b[inside, 0] = 1.0 - u[inside] - w[inside]
    b[inside, 1] = u[inside]
    b[inside, 2] = w[inside]
    # Outside or degenerate triangles: exact minimum-distance projection onto the 3 edges (or vertex 0).
    out_idx = np.flatnonzero(~inside)
    if len(out_idx):
        p_o, a_o, b_o, c_o = pts[out_idx], v0[out_idx], v1[out_idx], v2[out_idx]
        best_d2 = np.full(len(out_idx), np.inf, dtype=np.float64)
        best_b = np.zeros((len(out_idx), 3), dtype=np.float64)
        best_b[:, 0] = 1.0
        for p_start, p_end, idx_a, idx_b in ((a_o, b_o, 0, 1), (a_o, c_o, 0, 2), (b_o, c_o, 1, 2)):
            seg = p_end - p_start
            l2 = np.sum(seg * seg, axis=1)
            t = np.where(l2 > 0.0, np.clip(np.sum((p_o - p_start) * seg, axis=1) / np.maximum(l2, 1e-300), 0.0, 1.0), 0.0)
            proj = p_start + t[:, None] * seg
            d2 = np.sum((p_o - proj) ** 2, axis=1)
            better = d2 < best_d2
            if np.any(better):
                best_d2[better] = d2[better]
                best_b[better] = 0.0
                best_b[better, idx_a] = 1.0 - t[better]
                best_b[better, idx_b] = t[better]
        b[out_idx] = best_b
    return b


def closest_point_on_triangles_numpy(query_pts, verts, tris):
    """Exact pure-NumPy closest-point query onto source triangles (true interior + 3-edge Voronoi projection)."""
    q = np.asarray(query_pts, dtype=np.float64).reshape(-1, 3)
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    nq, nt = len(q), len(t)
    if nq == 0 or nt == 0:
        return (
            np.full(nq, -1, dtype=np.int32),
            np.zeros((nq, 3), dtype=np.float64),
            np.tile(np.array([[0.0, 0.0, 1.0]]), (nq, 1)),
        )
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    ab, ac, bc = b - a, c - a, c - b
    fn = np.cross(ab, ac)
    fl = np.linalg.norm(fn, axis=1, keepdims=True)
    fn = np.where(fl > 1e-30, fn / np.maximum(fl, 1e-30), np.array([[0.0, 0.0, 1.0]]))
    d00 = np.sum(ab * ab, axis=1)
    d01 = np.sum(ab * ac, axis=1)
    d11 = np.sum(ac * ac, axis=1)
    d_bc = np.sum(bc * bc, axis=1)
    denom = d00 * d11 - d01 * d01
    scale = d00 * d11
    good_d = (scale > 0.0) & (denom > _GRAM_REL_EPS * scale)
    sd = np.where(good_d, denom, 1.0)

    hit_idx = np.full(nq, -1, dtype=np.int32)
    hit_pts = np.zeros((nq, 3), dtype=np.float64)
    hit_nrm = np.zeros((nq, 3), dtype=np.float64)

    chunk = max(1, min(64, 16384 // max(1, nt)))
    for s0 in range(0, nq, chunk):
        s1 = min(nq, s0 + chunk)
        p = q[s0:s1, None, :]
        ap = p - a[None, :, :]
        d20 = np.sum(ap * ab[None, :, :], axis=2)
        d21 = np.sum(ap * ac[None, :, :], axis=2)
        u = np.where(good_d[None, :], (d11[None, :] * d20 - d01[None, :] * d21) / sd[None, :], -1.0)
        w = np.where(good_d[None, :], (d00[None, :] * d21 - d01[None, :] * d20) / sd[None, :], -1.0)
        in_tri = good_d[None, :] & (u >= 0.0) & (w >= 0.0) & (u + w <= 1.0)
        p_in = a[None, :, :] + u[:, :, None] * ab[None, :, :] + w[:, :, None] * ac[None, :, :]
        d2_best = np.where(in_tri, np.sum((p - p_in) ** 2, axis=2), np.inf)
        proj_best = p_in

        # Compare against all 3 triangle edges (exact Voronoi closest point for exterior & degenerate tris).
        for p_s, seg, l2 in ((a, ab, d00), (a, ac, d11), (b, bc, d_bc)):
            tt = np.where(
                l2[None, :] > 0.0,
                np.clip(np.sum((p - p_s[None, :, :]) * seg[None, :, :], axis=2) / np.maximum(l2[None, :], 1e-300), 0.0, 1.0),
                0.0,
            )
            pe = p_s[None, :, :] + tt[:, :, None] * seg[None, :, :]
            de2 = np.sum((p - pe) ** 2, axis=2)
            better = de2 < d2_best
            if np.any(better):
                d2_best = np.where(better, de2, d2_best)
                proj_best = np.where(better[:, :, None], pe, proj_best)

        best = np.argmin(d2_best, axis=1)
        rows = np.arange(s1 - s0)
        hit_idx[s0:s1] = best.astype(np.int32)
        hit_pts[s0:s1] = proj_best[rows, best]
        hit_nrm[s0:s1] = fn[best]
    return hit_idx, hit_pts, hit_nrm


def merge_edges_sum(n_verts, edge_list, weight_list):
    """Deduplicate undirected edges by summing positive conductances deterministically."""
    parts_e = [np.asarray(e, dtype=np.int32).reshape(-1, 2) for e in edge_list if len(e)]
    parts_w = [np.asarray(w, dtype=np.float64).reshape(-1) for w in weight_list if len(w)]
    if not parts_e:
        return np.zeros((0, 2), dtype=np.int32), np.zeros(0, dtype=np.float64)
    e = np.vstack(parts_e)
    w = np.concatenate(parts_w)
    valid = (e[:, 0] >= 0) & (e[:, 0] < n_verts) & (e[:, 1] >= 0) & (e[:, 1] < n_verts) & (e[:, 0] != e[:, 1]) & (w > 0.0)
    if not np.any(valid):
        return np.zeros((0, 2), dtype=np.int32), np.zeros(0, dtype=np.float64)
    e, w = e[valid], w[valid]
    lo = np.minimum(e[:, 0], e[:, 1]).astype(np.int64)
    hi = np.maximum(e[:, 0], e[:, 1]).astype(np.int64)
    keys = (lo << 32) | hi
    order = np.argsort(keys, kind="mergesort")
    ks, ws = keys[order], w[order]
    starts = np.concatenate(([0], np.flatnonzero(ks[1:] != ks[:-1]) + 1))
    uk = ks[starts]
    uw = np.add.reduceat(ws, starts)
    out_e = np.column_stack([(uk >> 32).astype(np.int32), (uk & 0xFFFFFFFF).astype(np.int32)])
    return np.ascontiguousarray(out_e, dtype=np.int32), np.ascontiguousarray(uw, dtype=np.float64)


def collapse_hard_ties(n_verts, hard_ties, edges, edge_w, confident, raw_w, inpaint_forced):
    """Collapse unambiguous 1-to-1 double-wall pairs ``(inner, outer)`` into shared DOF via DSU."""
    parent = np.arange(n_verts, dtype=np.int32)

    def _find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    accepted_ties = []
    for inn, out in hard_ties or ():
        ii, io = int(inn), int(out)
        if ii == io or ii < 0 or io < 0 or ii >= n_verts or io >= n_verts:
            continue
        if inpaint_forced is not None and bool(inpaint_forced[ii]) and not bool(inpaint_forced[io]):
            continue
        ri, ro = _find(ii), _find(io)
        if ri != ro:
            parent[ri] = ro
            accepted_ties.append((ii, io))

    if not accepted_ties:
        return n_verts, np.arange(n_verts, dtype=np.int32), edges, edge_w, confident.copy(), raw_w.copy(), []

    reps = np.array([_find(i) for i in range(n_verts)], dtype=np.int32)
    uniq, inv = np.unique(reps, return_inverse=True)
    n_red = len(uniq)
    v_to_red = inv.astype(np.int32)

    if len(edges):
        re = np.column_stack([v_to_red[edges[:, 0]], v_to_red[edges[:, 1]]])
        red_edges, red_w = merge_edges_sum(n_red, [re], [edge_w])
    else:
        red_edges, red_w = np.zeros((0, 2), dtype=np.int32), np.zeros(0, dtype=np.float64)

    return n_red, v_to_red, red_edges, red_w, confident[uniq].copy(), raw_w[uniq].copy(), accepted_ties


def apply_boundary_soft_anchors(n_red, red_edges, red_w, red_conf, smooth_strength):
    """Convert anchor vertices bordering unknowns into degree-scaled soft anchors (convex bounds)."""
    ck = np.where(red_conf, CONSTRAINT_HARD, CONSTRAINT_UNKNOWN).astype(np.uint8)
    cs = np.zeros(n_red, dtype=np.float64)
    sm = float(smooth_strength)
    if sm <= 1e-6 or len(red_edges) == 0:
        return ck, cs

    deg = np.zeros(n_red, dtype=np.float64)
    np.add.at(deg, red_edges[:, 0], red_w)
    np.add.at(deg, red_edges[:, 1], red_w)
    u, v = red_edges[:, 0], red_edges[:, 1]

    unknown = ~red_conf
    band = np.zeros(n_red, dtype=bool)
    if np.any(unknown):
        touch_u = unknown[u] | unknown[v]
        if np.any(touch_u):
            band[u[touch_u]] = True
            band[v[touch_u]] = True
            band &= red_conf
            if sm >= 0.50 and np.any(band):
                touch_b = band[u] | band[v]
                band[u[touch_b]] = True
                band[v[touch_b]] = True
                band &= red_conf

    # Continuous stiffness lam = deg * (1 - 0.85 * s) / s -> +inf as s -> 0+ (approaches hard anchor smoothly).
    lam_factor = max(0.15, (1.0 - 0.85 * sm) / max(1e-3, sm))
    if np.any(band):
        idx = np.flatnonzero(band)
        ck[idx] = CONSTRAINT_SOFT
        cs[idx] = np.maximum(deg[idx], 1e-4) * lam_factor

    if sm > 0.50:
        rest = red_conf & (~band) & (deg > 1e-12)
        if np.any(rest):
            r_idx = np.flatnonzero(rest)
            ck[r_idx] = CONSTRAINT_SOFT
            interior_fac = max(1.0, (1.0 - 0.70 * sm) / max(1e-3, (sm - 0.50) * 0.65))
            cs[r_idx] = np.maximum(deg[r_idx], 1e-4) * interior_fac

    return ck, cs


def finalize_masks_and_limits(
    solved_w,
    *,
    old_editable_w=None,
    protected_weight_sum=None,
    protected_slot_count=None,
    editable_col_mask=None,
    transfer_mask=None,
    max_influences=4,
    min_weight=1e-4,
    hard_ties=(),
):
    """Apply editable-column filter, Transfer Mask blending, protected residual budget, and influence cap."""
    n, nb = solved_w.shape
    final_w = np.zeros((n, nb), dtype=np.float64)
    t_mask = np.ones(n, dtype=np.float64) if transfer_mask is None else np.clip(np.asarray(transfer_mask, dtype=np.float64).reshape(n), 0.0, 1.0)
    p_sum = np.zeros(n, dtype=np.float64) if protected_weight_sum is None else np.asarray(protected_weight_sum, dtype=np.float64).reshape(n)
    p_slots = np.zeros(n, dtype=np.int32) if protected_slot_count is None else np.asarray(protected_slot_count, dtype=np.int32).reshape(n)
    old_w = np.zeros((n, nb), dtype=np.float64) if old_editable_w is None else np.asarray(old_editable_w, dtype=np.float64).reshape(n, nb)
    edit_mask = np.ones(nb, dtype=bool) if editable_col_mask is None else np.asarray(editable_col_mask, dtype=bool).reshape(nb)

    if np.any((t_mask > 0.0) & (p_sum > 1.0 + 1e-4)):
        raise ValueError("Protected/locked vertex groups exceed total weight 1.0 on masked target vertices")

    cap = int(max_influences)
    untouched = 0
    init_masked = 0
    measured_max_inf = 0
    for i in range(n):
        ti = float(t_mask[i])
        if ti <= 0.0:
            final_w[i] = old_w[i]
            untouched += 1
            continue
        if cap > 0 and int(p_slots[i]) > cap:
            raise ValueError(
                f"Vertex {i} already has {int(p_slots[i])} protected/locked influences exceeding max_influences={cap}"
            )
        ri = max(0.0, 1.0 - float(p_sum[i]))
        if ri <= 1e-8:
            final_w[i] = 0.0
            measured_max_inf = max(measured_max_inf, int(p_slots[i]))
            continue
        if cap > 0 and int(p_slots[i]) >= cap:
            raise ValueError(
                f"Vertex {i} already has {int(p_slots[i])} protected/locked influences, "
                f"leaving 0 slots for max_influences={cap}"
            )
        # Filter out protected/locked source columns BEFORE normalization, blending & top-K selection!
        new_row = np.where(edit_mask, np.maximum(solved_w[i], 0.0), 0.0)
        ns = float(np.sum(new_row))
        old_row = np.where(edit_mask, np.maximum(old_w[i], 0.0), 0.0)
        os = float(np.sum(old_row))
        if ns > 1e-12:
            new_n = new_row / ns
        elif os > 1e-12:
            new_n = old_row / os
        else:
            raise ValueError(
                f"Vertex {i} has residual weight budget {ri:.4f} but all solved source bones are locked/protected"
            )

        if ti >= 1.0 - 1e-9:
            blended = ri * new_n
        elif os > 1e-6:
            old_n = old_row / os
            blended = ri * ((1.0 - ti) * old_n + ti * new_n)
        else:
            blended = ri * new_n
            init_masked += 1

        pre_prune = blended.copy()
        blended = np.where(blended >= float(min_weight), blended, 0.0)
        if cap > 0:
            k_edit = cap - int(p_slots[i])
            nz = np.flatnonzero(blended > 0.0)
            if len(nz) > k_edit:
                ord_k = sorted(nz.tolist(), key=lambda c: (-float(blended[c]), int(c)))
                blended[ord_k[k_edit:]] = 0.0
        bs = float(np.sum(blended))
        # Always preserve partition of unity whenever positive residual remains (even if ri < min_weight).
        if bs <= 1e-12 and ri > 1e-8:
            best_c = int(np.argmax(pre_prune))
            if pre_prune[best_c] > 0.0:
                blended[:] = 0.0
                blended[best_c] = ri
                bs = ri
        if bs > 1e-12:
            blended *= (ri / bs)
        final_w[i] = blended
        measured_max_inf = max(measured_max_inf, int(p_slots[i]) + int(np.count_nonzero(blended > 0.0)))

    # Copy post-finalization across ACCEPTED hard ties only when BOTH are touched with identical constraints.
    for inn, out in hard_ties or ():
        ii, io = int(inn), int(out)
        if (
            float(t_mask[ii]) > 0.0
            and float(t_mask[io]) > 0.0
            and abs(float(t_mask[ii]) - float(t_mask[io])) <= 1e-6
            and abs(float(p_sum[ii]) - float(p_sum[io])) <= 1e-6
            and int(p_slots[ii]) == int(p_slots[io])
            and (float(t_mask[ii]) >= 1.0 - 1e-6 or float(np.max(np.abs(old_w[ii] - old_w[io]))) <= 1e-6)
        ):
            final_w[ii] = final_w[io]

    return final_w, {
        "untouched_mask_verts": untouched,
        "initialized_masked_verts": init_masked,
        "measured_max_influences": int(measured_max_inf),
    }
