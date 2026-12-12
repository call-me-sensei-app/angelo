# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Voronoi/cotangent weights, semantic part labels, and bidirectional target->source coverage.

Zero ``bpy`` dependencies. Guarantees symmetric positive-definite edge weights and gated reverse
coverage free of front/back ear cross-snaps and bust-to-chin attraction.
"""

import numpy as np

from . import (
    char_conform_aperture3d as aperture3d, char_conform_body3d as body3d,
    char_conform_ear3d as ear3d, char_conform_face3d as face3d, char_conform_transfer as xfer,
)

PART_SKIN, PART_EAR_L, PART_EAR_R, PART_CAVITY, PART_BELOW_CUT = 0, 1, 2, 3, 4


def _vertex_normals_fast(v, t):
    n, out = len(v), np.zeros((len(v), 3), dtype=np.float64)
    if n and len(t):
        fn, t0, t1, t2 = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]]), t[:, 0], t[:, 1], t[:, 2]
        for ax in range(3):
            w = fn[:, ax]
            out[:, ax] = np.bincount(t0, weights=w, minlength=n) + np.bincount(t1, weights=w, minlength=n) + np.bincount(t2, weights=w, minlength=n)
    lens = np.linalg.norm(out, axis=1)
    gd = lens > 1e-12
    out[gd] /= lens[gd, None]; out[~gd] = (0.0, 0.0, 1.0)
    return out


def _tri_part_labels(tris, vert_labels):
    tl, out = vert_labels[tris], np.full(len(tris), PART_SKIN, dtype=np.int8)
    out[np.sum(tl == PART_EAR_L, axis=1) >= 2] = PART_EAR_L
    out[np.sum(tl == PART_EAR_R, axis=1) >= 2] = PART_EAR_R
    out[np.any(tl == PART_CAVITY, axis=1)] = PART_CAVITY
    out[np.any(tl == PART_BELOW_CUT, axis=1)] = PART_BELOW_CUT
    return out


def compute_vertex_areas(verts, tris):
    """Normalized barycentric vertex area weights in ``[0.35, 3.0]`` via vectorized ``bincount``."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3) if tris is not None and len(tris) else np.zeros((0, 3), dtype=np.int64)
    n = len(v)
    if n == 0 or len(t) == 0:
        return np.ones(n, dtype=np.float64)
    w = np.linalg.norm(np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]]), axis=1) / 6.0
    area = np.bincount(t[:, 0], weights=w, minlength=n) + np.bincount(t[:, 1], weights=w, minlength=n) + np.bincount(t[:, 2], weights=w, minlength=n)
    nz = area > 1e-18
    if not np.any(nz):
        return np.ones(n, dtype=np.float64)
    s = np.clip(np.sqrt(area / float(np.median(area[nz]))), 0.65, 1.55)
    return s / max(float(np.mean(s)), 1e-6)


def compute_cotangent_edge_weights(verts, tris, edges):
    """Vectorized ``0.5 * (cot a + cot b)`` per undirected edge, strictly positive with ``1.0`` fallback."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3) if tris is not None and len(tris) else np.zeros((0, 3), dtype=np.int64)
    e = np.asarray(edges, dtype=np.int64).reshape(-1, 2) if edges is not None and len(edges) else np.zeros((0, 2), dtype=np.int64)
    ne = len(e)
    if ne == 0 or len(v) == 0 or len(t) == 0:
        return np.ones(ne, dtype=np.float64)

    i0, i1, i2 = t[:, 0], t[:, 1], t[:, 2]
    p0, p1, p2 = v[i0], v[i1], v[i2]
    cots, valids, hu, hv = [], [], [], []
    for u_i, v_i, a_v, b_v in ((i1, i2, p1 - p0, p2 - p0), (i2, i0, p2 - p1, p0 - p1), (i0, i1, p0 - p2, p1 - p2)):
        sin2 = np.linalg.norm(np.cross(a_v, b_v), axis=1)
        ok = sin2 > 1e-14
        cots.append(np.where(ok, np.sum(a_v * b_v, axis=1) / np.where(ok, sin2, 1.0), 0.0))
        valids.append(ok); hu.append(u_i); hv.append(v_i)

    he_u, he_v, he_cot, he_ok = np.concatenate(hu), np.concatenate(hv), np.concatenate(cots), np.concatenate(valids)
    he_keys = (np.minimum(he_u, he_v).astype(np.uint64) << np.uint64(32)) | np.maximum(he_u, he_v).astype(np.uint64)
    e_keys = (np.minimum(e[:, 0], e[:, 1]).astype(np.uint64) << np.uint64(32)) | np.maximum(e[:, 0], e[:, 1]).astype(np.uint64)
    order = np.argsort(e_keys, kind="stable")
    s_keys = e_keys[order]
    pos = np.searchsorted(s_keys, he_keys)
    match = (pos < ne) & (s_keys[np.minimum(pos, ne - 1)] == he_keys)
    e_idx = order[pos[match]]
    cot_sum = np.bincount(e_idx, weights=he_cot[match], minlength=ne)
    cnt, ok_cnt = np.bincount(e_idx, minlength=ne), np.bincount(e_idx, weights=he_ok[match].astype(np.int64), minlength=ne)

    good, raw = (cnt >= 1) & (cnt <= 2) & (ok_cnt == cnt), 0.5 * cot_sum
    pos_good = good & np.isfinite(raw) & (raw > 1e-8)
    if not np.any(pos_good):
        return np.ones(ne, dtype=np.float64)
    mean_w = float(np.mean(raw[pos_good]))
    norm = np.where(good & np.isfinite(raw), np.clip(raw / mean_w, 0.25, 3.0), 1.0)
    blended = 0.5 + 0.5 * norm
    return blended / max(float(np.mean(blended)), 1e-6)


def compute_part_labels(verts, ear_info, cav_mask, *, neck_cut=None):
    """Assign semantic part labels: SKIN=0, EAR_L=1, EAR_R=2, CAVITY=3, BELOW_CUT=4."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n, labels = len(v), np.full(len(v), PART_SKIN, dtype=np.int8)
    if n == 0:
        return labels
    if isinstance(ear_info, dict):
        for key, pid in (("ear_mask_l", PART_EAR_L), ("ear_mask_r", PART_EAR_R)):
            m = ear_info.get(key)
            if m is not None and len(m) == n:
                labels[np.asarray(m, dtype=bool)] = pid
    if cav_mask is not None and len(cav_mask) == n:
        labels[np.asarray(cav_mask, dtype=bool)] = PART_CAVITY
    if neck_cut is not None and len(neck_cut) == 2:
        cut_c, cut_n = np.asarray(neck_cut[0], dtype=np.float64).reshape(3), np.asarray(neck_cut[1], dtype=np.float64).reshape(3)
        cn = float(np.linalg.norm(cut_n))
        if cn > 1e-12:
            labels[((v - cut_c[None, :]) @ (cut_n / cn)) < -1e-6] = PART_BELOW_CUT
    return labels


def sample_target_coverage_points(tv, tt, t_normals, t_labels, *, max_samples=2400):
    """Deterministic area-stratified target surface samples with dedicated L/R ear quotas."""
    v = np.asarray(tv, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tt, dtype=np.int64).reshape(-1, 3) if tt is not None and len(tt) else np.zeros((0, 3), dtype=np.int64)
    empty = (np.zeros((0, 3)), np.zeros((0, 3)), np.zeros(0, dtype=np.int8), np.zeros(0))
    if len(v) == 0 or len(t) == 0:
        return empty
    tn = _vertex_normals_fast(v, t) if t_normals is None else np.asarray(t_normals, dtype=np.float64).reshape(len(v), 3)
    tl = np.full(len(v), PART_SKIN, dtype=np.int8) if t_labels is None else np.asarray(t_labels, dtype=np.int8).reshape(len(v))

    t_part = _tri_part_labels(t, tl)
    fn = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
    fn_len = np.linalg.norm(fn, axis=1)
    tri_a = 0.5 * fn_len
    valid = (tri_a > 1e-14) & (t_part != PART_CAVITY) & (t_part != PART_BELOW_CUT)
    if not np.any(valid):
        return empty

    cap = max(1, int(max_samples))
    idx_by = {pid: np.flatnonzero(valid & (t_part == pid)) for pid in (PART_EAR_L, PART_EAR_R, PART_SKIN)}
    ear_q, quotas, rem = min(max(180, int(0.15 * cap)), max(1, cap // 4)), {}, cap
    for pid in (PART_EAR_L, PART_EAR_R):
        if len(idx_by[pid]):
            quotas[pid] = min(ear_q, rem); rem -= quotas[pid]
    if len(idx_by[PART_SKIN]) and rem > 0:
        quotas[PART_SKIN] = rem
    elif rem > 0:
        for pid in (PART_EAR_L, PART_EAR_R):
            if pid in quotas:
                quotas[pid] += rem; break

    mean_aps = max(sum(float(tri_a[idx_by[pid]].sum()) for pid in quotas) / float(max(sum(quotas.values()), 1)), 1e-12)
    pts_l, nrm_l, lbl_l, aw_l = [], [], [], []
    for pid, cnt in quotas.items():
        if cnt <= 0:
            continue
        p_idx = idx_by[pid]
        pa = tri_a[p_idx]; p_tot = float(pa.sum())
        t_sel = p_idx[np.clip(np.searchsorted(np.cumsum(pa) / p_tot, (np.arange(cnt) + 0.5) / float(cnt), side="left"), 0, len(p_idx) - 1)]
        k = np.arange(1, cnt + 1, dtype=np.float64)
        s, r2 = np.sqrt(np.mod(k * 0.7548776662466927, 1.0)), np.mod(k * 0.5698402909980532, 1.0)
        b0, b1, b2 = 1.0 - s, s * (1.0 - r2), s * r2
        i0, i1, i2 = t[t_sel, 0], t[t_sel, 1], t[t_sel, 2]
        pts = b0[:, None] * v[i0] + b1[:, None] * v[i1] + b2[:, None] * v[i2]
        nrm = b0[:, None] * tn[i0] + b1[:, None] * tn[i1] + b2[:, None] * tn[i2]
        nl = np.linalg.norm(nrm, axis=1); gd = nl > 1e-8; nrm[gd] /= nl[gd, None]
        if np.any(~gd):
            nrm[~gd] = fn[t_sel[~gd]] / np.maximum(fn_len[t_sel[~gd], None], 1e-12)
        pts_l.append(pts); nrm_l.append(nrm); lbl_l.append(np.full(cnt, pid, dtype=np.int8))
        aw_l.append(np.full(cnt, float(np.clip((p_tot / float(cnt)) / mean_aps, 0.5, 1.5)), dtype=np.float64))
    return np.vstack(pts_l), np.vstack(nrm_l), np.concatenate(lbl_l), np.concatenate(aw_l)


def _closest_bary_on_tris(pts, a, b, c):
    """Exact closest-point barycentric coordinates ``(b0, b1, b2)`` on triangles ``(a, b, c)``."""
    ab, ac, ap, bp, cp = b - a, c - a, pts - a, pts - b, pts - c
    d1, d2, d3 = np.sum(ab * ap, 1), np.sum(ac * ap, 1), np.sum(ab * bp, 1)
    d4, d5, d6 = np.sum(ac * bp, 1), np.sum(ab * cp, 1), np.sum(ac * cp, 1)
    vc, vb, va = d1 * d4 - d3 * d2, d5 * d2 - d1 * d6, d3 * d6 - d5 * d4
    den = va + vb + vc; sd = np.where(np.abs(den) > 1e-18, den, 1.0)
    w1, w2 = vb / sd, vc / sd; w0 = 1.0 - w1 - w2
    t_bc = (d4 - d3) / np.where(np.abs((d4 - d3) + (d5 - d6)) > 1e-18, (d4 - d3) + (d5 - d6), 1.0)
    t_ac = d2 / np.where(np.abs(d2 - d6) > 1e-18, d2 - d6, 1.0)
    t_ab = d1 / np.where(np.abs(d1 - d3) > 1e-18, d1 - d3, 1.0)
    for mask, b0, b1, b2 in (
        ((va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0), 0.0, 1.0 - t_bc, t_bc),
        ((vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0), 1.0 - t_ac, 0.0, t_ac),
        ((vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0), 1.0 - t_ab, t_ab, 0.0),
        ((d6 >= 0.0) & (d5 <= d6), 0.0, 0.0, 1.0), ((d3 >= 0.0) & (d4 <= d3), 0.0, 1.0, 0.0), ((d1 <= 0.0) & (d2 <= 0.0), 1.0, 0.0, 0.0),
    ):
        w0, w1, w2 = np.where(mask, b0, w0), np.where(mask, b1, w1), np.where(mask, b2, w2)
    b0, b1, b2 = np.clip(w0, 0.0, 1.0), np.clip(w1, 0.0, 1.0), np.clip(w2, 0.0, 1.0)
    bs = np.maximum(b0 + b1 + b2, 1e-12)
    return np.column_stack([b0 / bs, b1 / bs, b2 / bs])


def _fallback_query_source(q_pts, sv, st, sn, sl, tri_lbl):
    nv, m, v2 = len(sv), len(q_pts), np.sum(sv * sv, axis=1)
    near_v = np.empty(m, dtype=np.int64)
    for i0 in range(0, m, 512):
        qc = q_pts[i0:i0 + 512]
        near_v[i0:i0 + 512] = np.argmin(np.sum(qc * qc, axis=1)[:, None] + v2[None, :] - 2.0 * (qc @ sv.T), axis=1)
    v_tri, ti_all = np.full(nv, -1, dtype=np.int64), np.arange(len(st), dtype=np.int64)
    for j in range(3):
        v_tri[st[:, j]] = ti_all
    for j in range(3):
        vj = st[:, j]; same = tri_lbl == sl[vj]; v_tri[vj[same]] = ti_all[same]
    tids = v_tri[near_v]
    safe = np.where((tids >= 0) & (tids < len(st)), tids, 0)
    ta, tb, tc = sv[st[safe, 0]], sv[st[safe, 1]], sv[st[safe, 2]]
    bary = _closest_bary_on_tris(q_pts, ta, tb, tc)
    p_hit = bary[:, 0:1] * ta + bary[:, 1:2] * tb + bary[:, 2:3] * tc
    s_nrm = bary[:, 0:1] * sn[st[safe, 0]] + bary[:, 1:2] * sn[st[safe, 1]] + bary[:, 2:3] * sn[st[safe, 2]]
    return p_hit, s_nrm, tids, bary


def accumulate_reverse_coverage(
    src_verts, src_tris, src_normals, src_labels, tgt_samples, *,
    src_query_tri_fn=None, flip_sign=1.0, med_d=0.02, t_diag=0.5, x_sym=0.0, mu=0.45, lock_weights=None,
):
    """Accumulate gated target->source reverse coverage forces onto source vertices via barycentric splat."""
    sv = np.asarray(src_verts, dtype=np.float64).reshape(-1, 3)
    st = np.asarray(src_tris, dtype=np.int64).reshape(-1, 3) if src_tris is not None and len(src_tris) else np.zeros((0, 3), dtype=np.int64)
    nv, dw_rev, rhs_rev = len(sv), np.zeros(len(sv), dtype=np.float64), np.zeros((len(sv), 3), dtype=np.float64)
    if nv == 0 or len(st) == 0 or tgt_samples is None:
        return dw_rev, rhs_rev, 0

    q_pts, q_nrm, q_lbl, q_aw = tgt_samples
    q_pts = np.asarray(q_pts, dtype=np.float64).reshape(-1, 3)
    m = len(q_pts)
    if m == 0:
        return dw_rev, rhs_rev, 0
    q_nrm, q_lbl, q_aw = np.asarray(q_nrm, dtype=np.float64).reshape(m, 3), np.asarray(q_lbl, dtype=np.int8).reshape(m), np.asarray(q_aw, dtype=np.float64).reshape(m)
    sn = _vertex_normals_fast(sv, st) if src_normals is None else np.asarray(src_normals, dtype=np.float64).reshape(nv, 3)
    sl = np.full(nv, PART_SKIN, dtype=np.int8) if src_labels is None else np.asarray(src_labels, dtype=np.int8).reshape(nv)
    tri_lbl = _tri_part_labels(st, sl)

    if callable(src_query_tri_fn):
        p_hit, s_nrm, tri_ids = src_query_tri_fn(q_pts)
        p_hit, s_nrm, tri_ids = np.asarray(p_hit, dtype=np.float64).reshape(m, 3), np.asarray(s_nrm, dtype=np.float64).reshape(m, 3), np.asarray(tri_ids, dtype=np.int64).reshape(m)
        valid_t = (tri_ids >= 0) & (tri_ids < len(st))
        safe = np.where(valid_t, tri_ids, 0)
        bary = _closest_bary_on_tris(p_hit, sv[st[safe, 0]], sv[st[safe, 1]], sv[st[safe, 2]])
    else:
        p_hit, s_nrm, tri_ids, bary = _fallback_query_source(q_pts, sv, st, sn, sl, tri_lbl)
        valid_t = (tri_ids >= 0) & (tri_ids < len(st))
        safe = np.where(valid_t, tri_ids, 0)

    sn_l = np.linalg.norm(s_nrm, axis=1)
    sn_u = np.where(sn_l[:, None] > 1e-8, s_nrm / np.maximum(sn_l[:, None], 1e-12),
                    bary[:, 0:1] * sn[st[safe, 0]] + bary[:, 1:2] * sn[st[safe, 1]] + bary[:, 2:3] * sn[st[safe, 2]])
    sn_u /= np.maximum(np.linalg.norm(sn_u, axis=1, keepdims=True), 1e-12)
    qn_u = (q_nrm * float(flip_sign)) / np.maximum(np.linalg.norm(q_nrm, axis=1, keepdims=True), 1e-12)
    ndot = np.sum(sn_u * qn_u, axis=1)

    qx, px_s = q_pts[:, 0] - float(x_sym), p_hit[:, 0] - float(x_sym)
    same_side = (np.abs(qx) <= 0.03 * float(t_diag)) | ((qx * px_s) > 0.0)
    delta = q_pts - p_hit; dist = np.linalg.norm(delta, axis=1)
    max_d = np.where((q_lbl == PART_EAR_L) | (q_lbl == PART_EAR_R), 0.14 * float(t_diag), 0.08 * float(t_diag))
    md = max(float(med_d), 1e-5)
    w_cov = body3d.smoothstep(dist, 0.35 * md, 1.8 * md)

    ok = valid_t & (tri_lbl[safe] == q_lbl) & same_side & (ndot >= 0.30) & (dist <= max_d) & (w_cov > 1e-4)
    accepted = int(np.count_nonzero(ok))
    if accepted == 0:
        return dw_rev, rhs_rev, 0

    act = np.flatnonzero(ok)
    w_act = float(mu) * q_aw[act] * w_cov[act] * np.clip((ndot[act] - 0.30) / 0.70, 0.25, 1.0)
    t_act, b_act, d_act = st[tri_ids[act]], bary[act], delta[act]
    for j in range(3):
        vj, wj = t_act[:, j], w_act * b_act[:, j]
        dw_rev += np.bincount(vj, weights=wj, minlength=nv)
        for ax in range(3):
            rhs_rev[:, ax] += np.bincount(vj, weights=wj * d_act[:, ax], minlength=nv)

    cap_w = 1.2 * max(float(mu), 1e-6)
    over = dw_rev > cap_w
    if np.any(over):
        scale = cap_w / dw_rev[over]; dw_rev[over] = cap_w; rhs_rev[over] *= scale[:, None]
    if lock_weights is not None and len(lock_weights) == nv:
        free = 1.0 - np.clip(np.asarray(lock_weights, dtype=np.float64).reshape(nv), 0.0, 1.0)
        dw_rev *= free; rhs_rev *= free[:, None]
    return dw_rev, rhs_rev, accepted


def damp_foldovers_rot_aware(x_ref, prev_verts, cand_verts, tris, edges, *, passes=1):
    """Rotation-aware local foldover & area-collapse guard (never fights rotated ear/limb flaps)."""
    out = cand_verts.copy()
    if not len(tris) or not len(edges):
        return out
    la = np.linalg.norm(np.cross(x_ref[tris[:, 1]] - x_ref[tris[:, 0]], x_ref[tris[:, 2]] - x_ref[tris[:, 0]]), axis=1)
    valid = la > 1e-12
    if not np.any(valid):
        return out
    n, u, v = len(out), edges[:, 0], edges[:, 1]
    deg = np.bincount(u, minlength=n).astype(np.float64) + np.bincount(v, minlength=n).astype(np.float64)
    has_nb = deg > 0.0
    for pi in range(max(1, int(passes))):
        lb = np.linalg.norm(np.cross(out[tris[:, 1]] - out[tris[:, 0]], out[tris[:, 2]] - out[tris[:, 0]]), axis=1)
        folded, _ = xfer.compute_local_foldover_mask(x_ref, out, tris, edges)
        bad_t = folded | (valid & (lb <= 0.04 * la))
        if not np.any(bad_t):
            break
        bad_v = np.zeros(n, dtype=bool)
        bad_v[tris[bad_t].ravel()] = True
        nb_avg = out.copy()
        for ax in range(3):
            nb_avg[has_nb, ax] = (np.bincount(u, weights=out[v, ax], minlength=n) + np.bincount(v, weights=out[u, ax], minlength=n))[has_nb] / deg[has_nb]
        out[bad_v] = (0.20 * out[bad_v] + 0.55 * prev_verts[bad_v] + 0.25 * nb_avg[bad_v]
                      if (pi == 0 and prev_verts is not None) else 0.35 * out[bad_v] + 0.65 * nb_avg[bad_v])
    return out


def remove_lowfreq_normal_bias(verts, tris, edges, q_fn, flip_sign, cav_mask, cut_collar, lock_w, t_diag, *,
                               passes=10, detail=0.0, protected=None):
    """Correct post-mirror bias and recover trustworthy local surface detail."""
    n = len(verts)
    if n == 0 or not len(edges) or not len(tris):
        return verts
    src_n = _vertex_normals_fast(verts, tris)
    q_res = q_fn(verts)
    q_pts, q_n = np.asarray(q_res[0], dtype=np.float64).reshape(n, 3), np.asarray(q_res[1], dtype=np.float64).reshape(n, 3) * float(flip_sign)
    delta = q_pts - verts
    dists = np.linalg.norm(delta, axis=1)
    ndot = np.sum(src_n * q_n, axis=1)
    ext = (~cav_mask) & (cut_collar < 0.5) & (lock_w < 0.5) & (ndot > 0.50) & (dists <= 0.025 * t_diag)
    if not np.any(ext):
        return verts
    cap = 0.004 * float(t_diag)
    gap = np.sum(delta * q_n, axis=1)
    dn = np.where(ext, np.clip(gap, -cap, cap), 0.0)
    residual = dn.copy()
    u, v = edges[:, 0], edges[:, 1]
    deg = np.bincount(u, minlength=n).astype(np.float64) + np.bincount(v, minlength=n).astype(np.float64)
    act = ext & (deg > 0.0)
    if np.any(act):
        for _ in range(max(1, int(passes))):
            nb = np.bincount(u, weights=dn[v], minlength=n) + np.bincount(v, weights=dn[u], minlength=n)
            dn[act] = 0.5 * dn[act] + 0.5 * (nb[act] / deg[act])
            dn[~ext] = 0.0
    if detail > 0.0 and np.any(act):
        # Diffusion can erase creases or displace points already on the surface.
        # Prefer the individual normal residual only within a fraction of an
        # edge of a compatible face, never across gaps or onto opposing sheets.
        lengths = np.linalg.norm(verts[u] - verts[v], axis=1)
        scale = (np.bincount(u, lengths, minlength=n) + np.bincount(v, lengths, minlength=n)) / np.maximum(deg, 1.0)
        free = act if protected is None else act & ~protected
        # Start on the segment to the capped target plane. Every subsequent
        # update is a convex combination and stays on that segment.
        dn[free] = np.clip(dn[free], np.minimum(residual[free], 0.0), np.maximum(residual[free], 0.0))
        limit_sq = np.maximum(0.45 * scale, 1e-9) ** 2
        dist_sq = dists ** 2
        eligible = free & (dist_sq < limit_sq)
        gain = eligible * min(detail, 1.0) * np.clip((ndot - 0.55) / 0.35, 0.0, 1.0)
        # Reassess the remaining distance to the same hit as the vertex
        # approaches it. Keep the tangential gap at triangle edges and
        # never promote an initially distant hit into a correspondence.
        for _ in range(3):
            remaining_sq = dist_sq - dn * (2.0 * gap - dn)
            trust = np.clip(1.0 - remaining_sq / limit_sq, 0.0, 1.0)
            dn += gain * trust * (residual - dn)
    out = verts.copy()
    out[ext] += (dn[ext] * (1.0 - lock_w[ext]))[:, None] * q_n[ext]
    cav_act = cav_mask & (lock_w < 0.5) & (dists <= 0.025 * t_diag)
    if np.any(cav_act):
        clr = min(0.002 * float(t_diag), 0.0035)
        sd_c = np.sum((out - q_pts) * q_n, axis=1)
        poke = cav_act & (sd_c > -clr)
        if np.any(poke):
            out[poke] -= (sd_c[poke] + clr)[:, None] * q_n[poke]
    return out


def _crop_head_submesh(v, t, lmp, resolved):
    if resolved == "HEAD":
        return v, t, np.arange(len(v), dtype=np.int64)
    hz = max(float(np.ptp(v[:, 2])), 1e-4)
    nz = float(lmp["NECK"][2]) if "NECK" in lmp else float(v[:, 2].min() + 0.80 * hz)
    keep = v[:, 2] >= nz - 0.03 * hz
    if int(np.count_nonzero(keep)) < 24:
        return v, t, np.arange(len(v), dtype=np.int64)
    idx = np.flatnonzero(keep)
    rm = np.full(len(v), -1, dtype=np.int64); rm[idx] = np.arange(len(idx), dtype=np.int64)
    sub_t = rm[t[keep[t].all(axis=1)]]
    return (v[idx], sub_t, idx) if len(sub_t) >= 12 else (v, t, np.arange(len(v), dtype=np.int64))


def run_head_feature_prewarps(
    verts, st, edges, tv, tt, al_slm, tgt_lm, resolved, cav_mask, *,
    cut_c, cut_n, lock_w, tgt_ears_pre=None, src_eyeballs=None, tgt_eyeballs=None,
    keep_socket_depth=False,
):
    """Run local ear-envelope pre-warp + unified eye-aperture pre-warp + target cavity classification."""
    n = len(verts)
    empty_lp = (np.zeros(0, dtype=np.int64), np.zeros((0, 3)), np.zeros(0))
    if resolved not in ("HEAD", "FULL_BODY") or n < 24 or len(st) < 12 or len(tv) < 24 or len(tt) < 12:
        return (verts, np.zeros(n, dtype=bool), np.zeros(n, dtype=bool), empty_lp, empty_lp, empty_lp,
                {}, None, None, None, np.zeros(len(tv), dtype=bool), None)

    neck_cut = (cut_c, cut_n) if resolved == "HEAD" else None
    tgt_ears = tgt_ears_pre if isinstance(tgt_ears_pre, dict) else ear3d.detect_ear_envelopes(tv, tt, tgt_lm, neck_cut=neck_cut)
    src_ears = ear3d.detect_ear_envelopes(verts, st, al_slm)
    out_v, ear_rest_m, ear_vi, ear_tgts, ear_w, ear_ratios = ear3d.prewarp_ears(verts, edges, src_ears, tgt_ears, lock_weights=lock_w)
    rest_m = ear_rest_m.copy()

    s_pts, t_pts = al_slm.get("points", {}), tgt_lm.get("points", {})
    sv_h, st_h, s_map = _crop_head_submesh(out_v, st, s_pts, resolved)
    tv_h, tt_h, t_map = _crop_head_submesh(tv, tt, t_pts, resolved)
    fr_s, fr_t = face3d.build_head_frame(sv_h, s_pts), face3d.build_head_frame(tv_h, t_pts)
    tgt_cav_full = np.zeros(len(tv), dtype=bool)
    tgt_cav_full[t_map] = face3d.classify_face_cavities(tv_h, tt_h, _vertex_normals_fast(tv_h, tt_h), head_frame=fr_t)

    src_ap = aperture3d.detect_eye_apertures(sv_h, st_h, s_pts, head_frame=fr_s, eyeball_spheres=src_eyeballs)
    tgt_ap = aperture3d.detect_eye_apertures(tv_h, tt_h, t_pts, head_frame=fr_t, eyeball_spheres=tgt_eyeballs)
    sv_h2, ap_info = aperture3d.prewarp_eye_apertures(
        sv_h, st_h, src_ap, tgt_ap, cav_mask[s_map], lock_weights=lock_w[s_map], keep_socket_depth=keep_socket_depth,
    )
    tgt_ap["unmeasured_sides"] = tuple(
        s for s in ap_info["applied_sides"] if tgt_ap[s]["is_open"] and not src_ap[s]["is_open"]
    )

    ap_bag_m = np.zeros(n, dtype=bool)
    ap_lp, bag_lp = empty_lp, empty_lp
    if ap_info["applied_sides"]:
        out_v = out_v.copy(); out_v[s_map] = sv_h2
        rest_m[s_map] |= ap_info["rest_override_mask"]
        ap_bag_m[s_map] = ap_info["bag_mask"]
        if len(ap_info["lp_vi"]):
            # Use 1.8 weight for closed-socket geometric rims so 3D surface ICP still snaps depth cleanly.
            is_open_s = all((src_ap.get(s) or {}).get("is_open", False) for s in ap_info["applied_sides"])
            ap_w = ap_info["lp_w"] if is_open_s else np.minimum(ap_info["lp_w"], 1.8)
            ap_lp = (s_map[ap_info["lp_vi"]], ap_info["lp_tgts"], ap_w)
        if len(ap_info["bag_vi"]):
            bag_lp = (s_map[ap_info["bag_vi"]], ap_info["bag_tgts"], ap_info["bag_w"])

    return (out_v, rest_m, ap_bag_m, (ear_vi, ear_tgts, ear_w), ap_lp, bag_lp,
            ear_ratios, src_ears, tgt_ears, tgt_ap, tgt_cav_full, s_map)


def measure_head_eye_error(verts, st, tgt_ap, tgt_lm, resolved):
    """Measure truthful post-conform eye aperture rim error and height ratio on HEAD or FULL_BODY."""
    if tgt_ap is None or resolved not in ("HEAD", "FULL_BODY"):
        return None
    t_pts = tgt_lm.get("points", {}) if isinstance(tgt_lm, dict) else {}
    vh, th, _ = _crop_head_submesh(verts, st, t_pts, resolved)
    return aperture3d.measure_eye_aperture_error(vh, th, tgt_ap, t_pts, head_frame=tgt_ap.get("head_frame"))


def merge_soft_constraints(base_lp, extra_lps):
    """Merge soft vertex targets without duplicating vertices already constrained by ``base_lp``."""
    b_vi, b_t, b_w = base_lp
    used = set(int(i) for i in b_vi.tolist()) if len(b_vi) else set()
    vi_l, tg_l, w_l = ([b_vi] if len(b_vi) else []), ([b_t] if len(b_vi) else []), ([b_w] if len(b_vi) else [])
    for e_vi, e_t, e_w in extra_lps:
        if not len(e_vi):
            continue
        keep = np.array([int(i) not in used for i in e_vi.tolist()], dtype=bool)
        if np.any(keep):
            vi_l.append(e_vi[keep]); tg_l.append(e_t[keep]); w_l.append(e_w[keep])
            used.update(int(i) for i in e_vi[keep].tolist())
    if not vi_l:
        return np.zeros(0, dtype=np.int64), np.zeros((0, 3)), np.zeros(0)
    return np.concatenate(vi_l).astype(np.int64), np.vstack(tg_l), np.concatenate(w_l)


def stage2_fine_detail(
    verts, x_rest_base, st, edges, q_fn, flip_sign, t_diag, stiff, pm, d_proj, cav_m, cut_c,
    lock_w, l_beh, sv, tb_fn, parts_info, tgt_lm, m_vi, m_tgts, m_w, pins, base_ew, solve_cg_fn,
):
    """Stage 2 surface detail projection (SOFT / BALANCED / TIGHT_SCULPT) with local foldover guard."""
    n = len(verts)
    s_lock = (lambda s: body3d.lock_digit_arap_scales(s, parts_info)) if parts_info else None
    if pm == "SOFT":
        lam_s = stiff * max(0.35, 1.15 - 0.85 * d_proj)
        rhs = lam_s * xfer.compute_arap_rhs_dx(x_rest_base, verts, edges, base_ew, tris=st, scale_lock_fn=s_lock)
        dw = np.full(n, 0.65 * d_proj + 0.35) * (1.0 - lock_w)
        if l_beh == "PIN_WORLD" and np.any(lock_w > 0.0): pw = 25.0 * lock_w; dw += pw; rhs += pw[:, None] * (sv - verts)
        return damp_foldovers_rot_aware(x_rest_base, verts, verts + solve_cg_fn(n, edges, rhs, dw, lam_s, edge_weights=base_ew, max_iter=40), st, edges, passes=2)
    if d_proj <= 1e-4:
        return verts
    src_n, q_res = _vertex_normals_fast(verts, st), q_fn(verts)
    q_pts, q_n = np.asarray(q_res[0], dtype=np.float64).reshape(n, 3), np.asarray(q_res[1], dtype=np.float64).reshape(n, 3) * flip_sign
    delta = q_pts - verts; dists = np.linalg.norm(delta, axis=1); ndot = np.sum(src_n * q_n, axis=1)
    mf = (1.0 - cav_m.astype(np.float64)) * (1.0 - cut_c) * (1.0 - lock_w)
    if parts_info and np.any(parts_info.get("digit_mask", False)): mf *= np.where(parts_info["digit_mask"], 0.55, 1.0)
    w_f = np.where((dists <= 0.028 * t_diag) & (ndot >= 0.10), 1.0 / (1.0 + (dists / max(0.012 * t_diag, 1e-5)) ** 2), 0.0) * mf * tb_fn(q_pts)
    if parts_info: w_f = body3d.filter_digit_and_axillary_corresp(verts, q_pts, w_f, parts_info, edges, tgt_lm=tgt_lm, t_diag=t_diag)
    d_n = np.sum(delta * q_n, axis=1)[:, None] * q_n
    df, rf = w_f.copy(), w_f[:, None] * (d_proj * (d_n + (0.55 if pm == "TIGHT_SCULPT" else 0.35) * (delta - d_n)))
    if len(m_vi): wl = m_w * (1.0 - lock_w[m_vi]); df[m_vi] += wl; rf[m_vi] += wl[:, None] * (m_tgts - verts[m_vi])
    for vi, pt_t, pw in pins: df[vi] += pw; rf[vi] += pw * (pt_t - verts[vi])
    if l_beh == "PIN_WORLD" and np.any(lock_w > 0.0): pw = 25.0 * lock_w; df += pw; rf += pw[:, None] * (sv - verts)
    dx = solve_cg_fn(n, edges, rf, df, (0.08 if pm == "TIGHT_SCULPT" else 0.22) * stiff, edge_weights=base_ew, max_iter=50)
    cand = verts + dx; nb0 = np.cross(verts[st[:, 1]] - verts[st[:, 0]], verts[st[:, 2]] - verts[st[:, 0]])
    lb0 = np.linalg.norm(nb0, axis=1); ok0 = lb0 > 1e-12
    for alpha in (0.5, 0.25, 0.0):
        nb1 = np.cross(cand[st[:, 1]] - cand[st[:, 0]], cand[st[:, 2]] - cand[st[:, 0]]); lb1 = np.linalg.norm(nb1, axis=1)
        bad_t = (ok0 & ((lb1 <= 0.05 * lb0) | (np.sum(nb0 * nb1, axis=1) / np.maximum(lb0 * lb1, 1e-18) <= 0.08))) | xfer.compute_local_foldover_mask(x_rest_base, cand, st, edges)[0]
        if not np.any(bad_t): break
        bv = np.unique(st[bad_t].ravel()); cand[bv] = (1.0 - alpha) * verts[bv] + alpha * (verts[bv] + dx[bv])
    return cand
