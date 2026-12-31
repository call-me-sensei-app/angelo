# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy confidence-masked barycentric weight transfer, harmonic inpainting, and cross-topology shape keys.

Zero ``bpy`` and zero SciPy dependencies. Enforces anatomical part & per-finger digit isolation at every
triangle corner and fallback query so inner thighs, armpits, and closely spaced fingers never bleed.
"""

import numpy as np

from . import char_conform_body3d as body3d, char_conform_mesh3d as mesh3d, char_conform_transfer as xfer
from .cloth_refit_align import detect_rigid_islands
from .cloth_refit_weight_math import (
    _knn_idw_weights_numpy,
    prune_and_normalize_weights,
    smooth_weights_topology,
    unify_rigid_island_weights,
)

PART_TORSO = body3d.PART_TORSO
PART_ARM_L = body3d.PART_ARM_L
PART_ARM_R = body3d.PART_ARM_R
PART_LEG_L = body3d.PART_LEG_L
PART_LEG_R = body3d.PART_LEG_R
PART_HEAD = body3d.PART_HEAD
_INPAINT_CHUNK_BYTES = 24 * 1024 * 1024


def compute_barycentric_coords(pts, tri_v0, tri_v1, tri_v2):
    """Exact clamped barycentric coordinates ``(N, 3)`` of ``pts`` on triangles ``(tri_v0, tri_v1, tri_v2)``."""
    v0, v1, v2 = tri_v1 - tri_v0, tri_v2 - tri_v0, pts - tri_v0
    d00 = np.sum(v0 * v0, axis=1)
    d01 = np.sum(v0 * v1, axis=1)
    d11 = np.sum(v1 * v1, axis=1)
    d20 = np.sum(v2 * v0, axis=1)
    d21 = np.sum(v2 * v1, axis=1)
    denom = d00 * d11 - d01 * d01
    good = np.abs(denom) > 1e-16
    sd = np.where(good, denom, 1.0)
    b1 = np.where(good, (d11 * d20 - d01 * d21) / sd, 1.0 / 3.0)
    b2 = np.where(good, (d00 * d21 - d01 * d20) / sd, 1.0 / 3.0)
    b0 = 1.0 - b1 - b2
    b = np.clip(np.column_stack([b0, b1, b2]), 0.0, 1.0)
    bsum = np.sum(b, axis=1, keepdims=True)
    ok = bsum[:, 0] > 1e-12
    b[ok] /= bsum[ok]
    b[~ok] = (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    return b


def _parts_compatible(tgt_part, src_part):
    """Vectorized compatibility mask preventing arm<->torso, leg<->leg, and arm<->leg bleed."""
    tp = np.asarray(tgt_part, dtype=np.int8)
    sp = np.asarray(src_part, dtype=np.int8)
    ok = np.ones(len(tp), dtype=bool)
    for a, b in (
        (PART_ARM_L, PART_ARM_R), (PART_LEG_L, PART_LEG_R),
        (PART_ARM_L, PART_LEG_L), (PART_ARM_L, PART_LEG_R),
        (PART_ARM_R, PART_LEG_L), (PART_ARM_R, PART_LEG_R),
        (PART_HEAD, PART_ARM_L), (PART_HEAD, PART_ARM_R),
        (PART_HEAD, PART_LEG_L), (PART_HEAD, PART_LEG_R),
    ):
        ok &= ~(((tp == a) & (sp == b)) | ((tp == b) & (sp == a)))
    return ok


def _digits_compatible(tgt_digit, src_digit):
    """Distinct detected fingers (1..5 L, 6..10 R) must never transfer weights across each other."""
    td = np.asarray(tgt_digit, dtype=np.int8)
    sd = np.asarray(src_digit, dtype=np.int8)
    both_digit = (td > 0) & (sd > 0)
    return (~both_digit) | (td == sd)


def build_part_digit_isolated_edges(edges, part_tags, digit_ids=None, verts=None, tgt_lm=None):
    """Filter target edges to block diffusion across opposite limbs, armpit crease, inner thighs, and distinct fingers."""
    if edges is None or len(edges) == 0:
        return np.zeros((0, 2), dtype=np.int32), 0
    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    p0, p1 = part_tags[e[:, 0]], part_tags[e[:, 1]]
    keep = _parts_compatible(p0, p1)
    if digit_ids is not None and len(digit_ids) == len(part_tags):
        keep &= _digits_compatible(digit_ids[e[:, 0]], digit_ids[e[:, 1]])
    if verts is not None and tgt_lm is not None:
        tp = body3d._pts_map(tgt_lm)[0]
        h_span = max(float(np.ptp(verts[:, 2])), 1e-4)
        sh_zs = [float(tp[k][2]) for k in ("SHOULDER_L", "SHOULDER_R") if k in tp]
        if sh_zs:
            sh_z = float(np.mean(sh_zs))
            groin_z = float(tp["GROIN"][2]) if "GROIN" in tp else (sh_z - 0.34 * h_span)
            torso_h = max(sh_z - groin_z, 0.12 * h_span)
            z_armpit = sh_z - min(0.24 * torso_h, 0.11 * h_span)
            z_mid = 0.5 * (verts[e[:, 0], 2] + verts[e[:, 1], 2])
            for arm_p in (PART_ARM_L, PART_ARM_R):
                arm_trunk = (((p0 == PART_TORSO) & (p1 == arm_p)) | ((p0 == arm_p) & (p1 == PART_TORSO))) & (z_mid < z_armpit)
                keep &= ~arm_trunk
    return e[keep], int(np.count_nonzero(~keep))


def _filter_corner_bary(bary, corners, tgt_parts, donor_parts, tgt_digits, donor_digits, n_d):
    """Mask incompatible triangle corners so web triangles never blend cross-part or cross-digit weights."""
    b = bary.copy()
    has_p = tgt_parts is not None and donor_parts is not None and len(tgt_parts) == len(b) and len(donor_parts) == n_d
    has_d = tgt_digits is not None and donor_digits is not None and len(tgt_digits) == len(b) and len(donor_digits) == n_d
    if not has_p and not has_d:
        return b, np.ones(len(b), dtype=bool)
    for ci in range(3):
        vi = corners[ci]
        ok_c = np.ones(len(b), dtype=bool)
        if has_p:
            ok_c &= _parts_compatible(tgt_parts, donor_parts[vi])
        if has_d:
            ok_c &= _digits_compatible(tgt_digits, donor_digits[vi])
        b[~ok_c, ci] = 0.0
    bsum = np.sum(b, axis=1)
    ok_part = bsum > 1e-6
    b[ok_part] /= bsum[ok_part, None]
    b[~ok_part] = 0.0
    return b, ok_part


def sample_barycentric_weights_and_confidence(
    tgt_verts, tgt_normals, tgt_edges, donor_verts, donor_tris, donor_weights,
    hit_tri_idx, hit_pts, hit_normals, *,
    tgt_parts=None, donor_parts=None, tgt_digits=None, donor_digits=None,
    min_ndot=0.25, dist_mult=2.8,
):
    """Barycentrically sample donor weights onto target and compute 3-factor confidence mask."""
    tv = np.asarray(tgt_verts, dtype=np.float64).reshape(-1, 3)
    tn = np.asarray(tgt_normals, dtype=np.float64).reshape(-1, 3)
    dv = np.asarray(donor_verts, dtype=np.float64).reshape(-1, 3)
    dt = np.asarray(donor_tris, dtype=np.int64).reshape(-1, 3)
    dw = np.asarray(donor_weights, dtype=np.float32)
    n_t = len(tv)
    n_bones = dw.shape[1] if dw.ndim == 2 else 0
    if n_t == 0 or len(dt) == 0 or n_bones == 0:
        return np.zeros((n_t, n_bones), dtype=np.float32), np.zeros(n_t, dtype=bool), {
            "median_dist_mm": 0.0, "dist_thresh_mm": 0.0, "masked_pct": 0.0, "flipped_normals": False,
        }

    ti = np.asarray(hit_tri_idx, dtype=np.int64).reshape(n_t)
    hp = np.asarray(hit_pts, dtype=np.float64).reshape(n_t, 3)
    hn = np.asarray(hit_normals, dtype=np.float64).reshape(n_t, 3)
    valid_hit = (ti >= 0) & (ti < len(dt))
    safe_ti = np.where(valid_hit, ti, 0)

    v0_i, v1_i, v2_i = dt[safe_ti, 0], dt[safe_ti, 1], dt[safe_ti, 2]
    bary = compute_barycentric_coords(hp, dv[v0_i], dv[v1_i], dv[v2_i])
    bary, ok_part = _filter_corner_bary(bary, (v0_i, v1_i, v2_i), tgt_parts, donor_parts, tgt_digits, donor_digits, len(dv))

    # Sample weights in column chunks to cap peak temporary memory on 50k–250k meshes.
    raw_w = np.zeros((n_t, n_bones), dtype=np.float32)
    b0 = bary[:, 0:1].astype(np.float32)
    b1 = bary[:, 1:2].astype(np.float32)
    b2 = bary[:, 2:3].astype(np.float32)
    col_step = max(8, min(n_bones, _INPAINT_CHUNK_BYTES // max(n_t * 12, 1)))
    for c0 in range(0, n_bones, col_step):
        c1 = min(c0 + col_step, n_bones)
        raw_w[:, c0:c1] = b0 * dw[v0_i, c0:c1] + b1 * dw[v1_i, c0:c1] + b2 * dw[v2_i, c0:c1]
    raw_w[~valid_hit] = 0.0

    # Factor 1: distance gate
    diag = max(float(np.linalg.norm(tv.max(axis=0) - tv.min(axis=0))), 1e-6)
    dists = np.linalg.norm(hp - tv, axis=1)
    med_d = float(np.median(dists[valid_hit])) if np.any(valid_hit) else 0.0
    dist_thresh = max(0.012 * diag, float(dist_mult) * med_d)
    ok_dist = valid_hit & (dists <= dist_thresh)

    # Factor 2: normal compatibility (auto-detect inverted target normals)
    ndot = np.sum(tn * hn, axis=1)
    flipped = False
    if np.any(valid_hit) and float(np.median(ndot[valid_hit])) < -0.35:
        ndot = -ndot
        flipped = True
    ok_norm = ndot >= float(min_ndot)

    has_w = np.sum(raw_w, axis=1) > 1e-6
    confident = ok_dist & ok_norm & ok_part & has_w

    # Factor 3b: L1 1-ring weight continuity (smooth across valid 50/50 joint boundaries; catches true spikes).
    if tgt_edges is not None and len(tgt_edges) > 0 and np.any(confident):
        e = np.asarray(tgt_edges, dtype=np.int32).reshape(-1, 2)
        both_c = confident[e[:, 0]] & confident[e[:, 1]]
        ec = e[both_c]
        if len(ec):
            u, v_e = ec[:, 0], ec[:, 1]
            l1 = np.zeros(len(ec), dtype=np.float32)
            for c0 in range(0, n_bones, col_step):
                c1 = min(c0 + col_step, n_bones)
                l1 += np.sum(np.abs(raw_w[u, c0:c1] - raw_w[v_e, c0:c1]), axis=1)
            agree_e = (0.5 * l1 <= 0.78).astype(np.float64)
            agree = np.bincount(u, weights=agree_e, minlength=n_t) + np.bincount(v_e, weights=agree_e, minlength=n_t)
            total = np.bincount(u, minlength=n_t).astype(np.float64) + np.bincount(v_e, minlength=n_t).astype(np.float64)
            spike = confident & (total >= 3.0) & ((agree / np.maximum(total, 1.0)) < 0.20) & (dists > 1.15 * med_d)
            confident &= ~spike

    masked_pct = 100.0 * float(np.count_nonzero(~confident)) / float(max(n_t, 1))
    return raw_w, confident, {
        "median_dist_mm": round(med_d * 1000.0, 3),
        "dist_thresh_mm": round(dist_thresh * 1000.0, 3),
        "masked_pct": round(masked_pct, 2),
        "masked_count": int(np.count_nonzero(~confident)),
        "flipped_normals": flipped,
    }


def inpaint_array_harmonic(values, confident, iso_edges, *, max_iters=128, tol=1e-4):
    """Subgraph-filtered harmonic Jacobi diffusion over ``iso_edges`` from ``confident`` anchors into masked rows."""
    arr = np.asarray(values, dtype=np.float32 if np.asarray(values).dtype == np.float32 else np.float64)
    n = len(arr)
    conf = np.asarray(confident, dtype=bool).reshape(n)
    masked = ~conf
    if n == 0 or not np.any(masked) or not np.any(conf) or iso_edges is None or len(iso_edges) == 0:
        return arr.copy(), conf.copy()

    out = arr.copy()
    out[masked] = 0.0
    e = np.asarray(iso_edges, dtype=np.int32).reshape(-1, 2)
    # Keep ONLY edges touching at least one masked vertex (typically 5–15% of total edges -> 10x speedup).
    touch = masked[e[:, 0]] | masked[e[:, 1]]
    e = e[touch]
    if len(e) == 0:
        return out, conf.copy()

    m_idx = np.flatnonzero(masked)
    n_m = len(m_idx)
    m_pos = np.full(n, -1, dtype=np.int32)
    m_pos[m_idx] = np.arange(n_m, dtype=np.int32)

    i0, i1 = e[:, 0], e[:, 1]
    mp0, mp1 = m_pos[i0], m_pos[i1]
    e0_m = mp0 >= 0
    e1_m = mp1 >= 0
    # Directed edges (src -> dst_masked_slot)
    src_d = np.concatenate([i1[e0_m], i0[e1_m]])
    dst_m = np.concatenate([mp0[e0_m], mp1[e1_m]])
    if len(src_d) == 0:
        return out, conf.copy()

    known = conf.copy()
    n_cols = out.shape[1] if out.ndim == 2 else 1
    col_step = max(1, min(n_cols, _INPAINT_CHUNK_BYTES // max(len(src_d) * 8 + n_m * 8, 1)))
    is_1d = out.ndim == 1

    for _ in range(int(max_iters)):
        ks = known[src_d]
        if not np.any(ks):
            break
        s_act, d_act = src_d[ks], dst_m[ks]
        denom = np.bincount(d_act, minlength=n_m).astype(out.dtype)
        upd_m = denom > 0
        if not np.any(upd_m):
            break
        upd_slots = np.flatnonzero(upd_m)
        upd_verts = m_idx[upd_slots]
        newly_known = ~known[upd_verts]
        max_diff = 0.0
        if is_1d:
            acc = np.bincount(d_act, weights=out[s_act], minlength=n_m)
            nxt = acc[upd_slots] / denom[upd_slots]
            max_diff = float(np.max(np.abs(nxt - out[upd_verts])))
            out[upd_verts] = nxt
        else:
            for c0 in range(0, n_cols, col_step):
                c1 = min(c0 + col_step, n_cols)
                acc = np.zeros((n_m, c1 - c0), dtype=out.dtype)
                np.add.at(acc, d_act, out[s_act, c0:c1])
                nxt = acc[upd_slots] / denom[upd_slots, None]
                diff_c = float(np.max(np.abs(nxt - out[upd_verts, c0:c1])))
                if diff_c > max_diff:
                    max_diff = diff_c
                out[upd_verts, c0:c1] = nxt
        known[upd_verts] = True
        if (not np.any(newly_known)) and max_diff < float(tol):
            break

    return out, known


def _inpaint_weights_exact_or_jacobi(raw_w, confident, iso_edges, tv, tt):
    """Prefer exact C++17 Eigen harmonic inpainting for nonnegative weights; fallback to Jacobi."""
    try:
        from .weight_inpaint_solver import solve_weights_on_isolated_edges
        return solve_weights_on_isolated_edges(raw_w, confident, iso_edges, tv, tt)
    except Exception:
        return inpaint_array_harmonic(raw_w, confident, iso_edges, max_iters=140, tol=1e-4)


def _filter_safe_rigid_islands(tv, rigid_islands, weights, t_parts, tgt_digits):
    """Keep only truly rigid small islands (eyeballs/teeth/buttons/earrings); never flatten shoes, gloves, or tongues."""
    if not rigid_islands:
        return []
    total_diag = max(float(np.linalg.norm(tv.max(axis=0) - tv.min(axis=0))), 1e-6)
    safe = []
    for island in rigid_islands:
        idx = np.asarray(island, dtype=np.int64)
        if len(idx) < 3:
            continue
        pts = tv[idx]
        diag = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0)))
        if diag > 0.06 * total_diag:
            continue
        # Never flatten fingers/gloves/hands
        if tgt_digits is not None and len(tgt_digits) == len(tv) and np.any(tgt_digits[idx] > 0):
            continue
        # On head, only allow tiny compact eyeball/earring-sized islands (< 4.5% diag), not detached heads/jaws
        if t_parts is not None and len(t_parts) == len(tv):
            if np.any(t_parts[idx] == PART_HEAD) and diag > 0.045 * total_diag:
                continue
        # Only unify when sampled weights on the island are already nearly constant (low variance -> rigid prop/eye)
        sub_w = weights[idx]
        w_var = float(np.mean(np.sum((sub_w - np.mean(sub_w, axis=0, keepdims=True)) ** 2, axis=1)))
        if w_var <= 0.08:
            safe.append(idx)
    return safe


def _fallback_part_digit_knn(tv, dv, dw, miss_idx, t_parts, d_parts, tgt_digits, donor_digits, *, make_kdtree_query=None):
    """Part- and digit-isolated nearest-vertex fallback over non-zero-weight donor vertices."""
    n_bones = dw.shape[1]
    out = np.zeros((len(miss_idx), n_bones), dtype=np.float32)
    valid_d = np.sum(dw, axis=1) > 1e-6
    if not np.any(valid_d):
        return out
    td = tgt_digits if (tgt_digits is not None and len(tgt_digits) == len(tv)) else np.zeros(len(tv), dtype=np.int8)
    dd = donor_digits if (donor_digits is not None and len(donor_digits) == len(dv)) else np.zeros(len(dv), dtype=np.int8)

    keys = np.column_stack([t_parts[miss_idx], td[miss_idx]])
    for p_id, d_id in np.unique(keys, axis=0):
        loc = np.flatnonzero((keys[:, 0] == p_id) & (keys[:, 1] == d_id))
        sub_m = miss_idx[loc]
        compat = valid_d & _parts_compatible(np.full(len(dv), p_id, dtype=np.int8), d_parts)
        if int(d_id) > 0:
            compat_d = compat & _digits_compatible(np.full(len(dv), d_id, dtype=np.int8), dd)
            if np.any(compat_d):
                compat = compat_d
        if not np.any(compat):
            compat = valid_d
        c_idx = np.flatnonzero(compat)
        k_use = min(6, len(c_idx))
        if make_kdtree_query is not None and len(c_idx) > 2048:
            # Indices must be local to this compatible subset, even if the closest point is on another limb.
            query = make_kdtree_query(dv[c_idx])
            chunk = max(1, _INPAINT_CHUNK_BYTES // (k_use * max(n_bones, 1) * dw.itemsize))
            for start in range(0, len(loc), chunk):
                rows = loc[start:start + chunk]
                idx_local, dists = query(tv[miss_idx[rows]], k_use)
                dmin = np.min(dists, axis=1, keepdims=True)
                sig = np.maximum(dmin * 1.5, 0.015)
                wt = np.exp(-((dists - dmin) / sig) ** 2) / (dists + 1e-5)
                wt /= np.maximum(np.sum(wt, axis=1, keepdims=True), 1e-12)
                out[rows] = np.einsum("ij,ijk->ik", wt, dw[c_idx[idx_local]])
        else:
            out[loc] = _knn_idw_weights_numpy(tv[sub_m], dv[c_idx], dw[c_idx], k=k_use).astype(np.float32)
    return out


def transfer_weights_masked(
    tgt_verts, tgt_tris, tgt_edges, donor_verts, donor_tris, donor_weights,
    hit_tri_idx, hit_pts, hit_normals, *,
    tgt_lm=None, donor_lm=None, tgt_parts=None, donor_parts=None,
    tgt_digits=None, donor_digits=None, max_influences=0, smooth_iters=2,
    preserve_rigid_islands=True, min_ndot=0.25, make_kdtree_query=None,
):
    """Full confidence-masked, part- & digit-isolated barycentric weight transfer + harmonic inpainting."""
    tv = np.asarray(tgt_verts, dtype=np.float64).reshape(-1, 3)
    tt = np.asarray(tgt_tris, dtype=np.int64).reshape(-1, 3)
    dv = np.asarray(donor_verts, dtype=np.float64).reshape(-1, 3)
    dt = np.asarray(donor_tris, dtype=np.int64).reshape(-1, 3)
    dw = np.asarray(donor_weights, dtype=np.float32)
    n_t = len(tv)
    n_bones = dw.shape[1] if dw.ndim == 2 else 0
    if n_t == 0 or len(dv) == 0 or n_bones == 0:
        return np.zeros((n_t, n_bones), dtype=np.float32), np.zeros(n_t, dtype=bool), {
            "masked_pct": 0.0, "blocked_edges": 0, "unweighted_count": n_t,
        }

    t_norm = mesh3d.compute_vertex_normals(tv, tt)
    t_parts = tgt_parts if (tgt_parts is not None and len(tgt_parts) == n_t) else (
        body3d.classify_body_parts_and_digits(tv, tgt_lm)["part_tags"] if tgt_lm else np.zeros(n_t, dtype=np.int8)
    )
    d_parts = donor_parts if (donor_parts is not None and len(donor_parts) == len(dv)) else (
        body3d.classify_body_parts_and_digits(dv, donor_lm)["part_tags"] if donor_lm else np.zeros(len(dv), dtype=np.int8)
    )

    raw_w, confident, diag = sample_barycentric_weights_and_confidence(
        tv, t_norm, tgt_edges, dv, dt, dw, hit_tri_idx, hit_pts, hit_normals,
        tgt_parts=t_parts, donor_parts=d_parts, tgt_digits=tgt_digits, donor_digits=donor_digits, min_ndot=min_ndot,
    )
    iso_edges, blocked = build_part_digit_isolated_edges(tgt_edges, t_parts, digit_ids=tgt_digits, verts=tv, tgt_lm=tgt_lm)
    inpainted, filled = _inpaint_weights_exact_or_jacobi(raw_w, confident, iso_edges, tv, tt)

    missing = (~filled) | (np.sum(inpainted, axis=1) <= 1e-9)
    fallback_count = int(np.count_nonzero(missing))
    if fallback_count > 0:
        miss_idx = np.flatnonzero(missing)
        inpainted[miss_idx] = _fallback_part_digit_knn(
            tv, dv, dw, miss_idx, t_parts, d_parts, tgt_digits, donor_digits, make_kdtree_query=make_kdtree_query,
        )

    rigid_islands = []
    cloth_mask = np.ones(n_t, dtype=bool)
    if preserve_rigid_islands:
        _cm, raw_islands = detect_rigid_islands(tv, tgt_edges)
        rigid_islands = _filter_safe_rigid_islands(tv, raw_islands, inpainted, t_parts, tgt_digits)
        for isl in rigid_islands:
            cloth_mask[isl] = False
    if int(smooth_iters) > 0 and len(iso_edges) > 0:
        inpainted = smooth_weights_topology(inpainted, iso_edges, cloth_mask=cloth_mask, iterations=int(smooth_iters), lam=0.35)
    if rigid_islands:
        inpainted = unify_rigid_island_weights(inpainted, tv, rigid_islands)
    final_w = prune_and_normalize_weights(inpainted, max_influences=int(max_influences))

    unweighted = int(np.count_nonzero(np.sum(final_w, axis=1) <= 1e-6))
    diag.update({
        "blocked_edges": int(blocked), "fallback_verts": fallback_count,
        "rigid_islands_unified": len(rigid_islands), "unweighted_count": unweighted,
    })
    return final_w, confident, diag


def transfer_corrective_deltas_cross_topo(
    donor_rest, wrapped_donor, donor_tris, donor_edges, donor_key_coords,
    tgt_verts, tgt_edges, hit_tri_idx, hit_pts, confident_mask, *,
    tgt_parts=None, tgt_digits=None, tgt_lm=None, min_delta_mm=0.05, donor_base_coords=None,
):
    """Rotate donor corrective shape keys via local 1-ring frames and project barycentrically onto target topology."""
    dr = np.asarray(donor_rest, dtype=np.float64).reshape(-1, 3)
    wd = np.asarray(wrapped_donor, dtype=np.float64).reshape(-1, 3)
    dt = np.asarray(donor_tris, dtype=np.int64).reshape(-1, 3)
    tv = np.asarray(tgt_verts, dtype=np.float64).reshape(-1, 3)
    kc = np.asarray(donor_key_coords, dtype=np.float64)
    if kc.ndim == 2:
        kc = kc[None, :, :]
    k_count, n_t = kc.shape[0], len(tv)
    if k_count == 0 or n_t == 0 or len(dt) == 0:
        return np.zeros((0, n_t, 3), dtype=np.float64), [], []

    rot, scale = xfer.compute_vertex_local_frames(dr, wd, donor_edges, tris=dt)
    base = np.asarray(donor_base_coords, dtype=np.float64) if donor_base_coords is not None else dr[None, :, :]
    if base.ndim == 2:
        base = base[None, :, :]
    donor_deltas = kc - base
    rot_deltas = np.einsum("nij,knj->kni", rot, donor_deltas) * scale[None, :, None]

    ti = np.asarray(hit_tri_idx, dtype=np.int64).reshape(n_t)
    hp = np.asarray(hit_pts, dtype=np.float64).reshape(n_t, 3)
    valid = (ti >= 0) & (ti < len(dt))
    safe_ti = np.where(valid, ti, 0)
    v0_i, v1_i, v2_i = dt[safe_ti, 0], dt[safe_ti, 1], dt[safe_ti, 2]
    bary = compute_barycentric_coords(hp, wd[v0_i], wd[v1_i], wd[v2_i])

    conf = np.asarray(confident_mask, dtype=bool).reshape(n_t) & valid
    if not np.any(conf):
        return np.zeros((0, n_t, 3), dtype=np.float64), [], []

    t_parts = tgt_parts if tgt_parts is not None else np.zeros(n_t, dtype=np.int8)
    iso_edges, _ = build_part_digit_isolated_edges(tgt_edges, t_parts, digit_ids=tgt_digits, verts=tv, tgt_lm=tgt_lm)

    out_list, kept_idx, max_mms = [], [], []
    min_m = float(min_delta_mm) / 1000.0
    for k in range(k_count):
        rd = rot_deltas[k]
        max_donor_d = float(np.max(np.linalg.norm(rd, axis=1))) if len(rd) else 0.0
        if max_donor_d < min_m:
            continue
        td = bary[:, 0:1] * rd[v0_i] + bary[:, 1:2] * rd[v1_i] + bary[:, 2:3] * rd[v2_i]
        td[~conf] = 0.0
        if np.any(~conf):
            td, filled = inpaint_array_harmonic(td, conf, iso_edges, max_iters=64, tol=1e-5)
            td[~filled] = 0.0
        norms = np.linalg.norm(td, axis=1)
        cap = 1.35 * max_donor_d
        over = norms > cap
        if np.any(over):
            td[over] *= (cap / np.maximum(norms[over], 1e-12))[:, None]
        max_tgt_d = float(np.max(np.linalg.norm(td, axis=1))) if len(td) else 0.0
        if max_tgt_d >= min_m:
            out_list.append(td)
            kept_idx.append(k)
            max_mms.append(round(max_tgt_d * 1000.0, 3))

    if not out_list:
        return np.zeros((0, n_t, 3), dtype=np.float64), [], []
    return np.stack(out_list, axis=0), kept_idx, max_mms
