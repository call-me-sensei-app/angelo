# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy post-conform transfer: RBF deformation field, local frames, shape keys, rig, and attachments.

Zero ``bpy`` and zero SciPy dependencies.
"""

import math
import numpy as np

from . import char_conform_landmarks as lm_mod


def _farthest_point_indices(verts, max_anchors):
    """Deterministic farthest-point sampling indices covering ``verts`` evenly."""
    n = len(verts)
    cap = max(1, int(max_anchors))
    if n == 0:
        return np.zeros(0, dtype=np.int64)
    if n <= cap:
        return np.arange(n, dtype=np.int64)

    center = np.mean(verts, axis=0)
    first = int(np.argmax(np.sum((verts - center[None, :]) ** 2, axis=1)))
    chosen = [first]
    min_d2 = np.sum((verts - verts[first][None, :]) ** 2, axis=1)
    for _ in range(1, cap):
        nxt = int(np.argmax(min_d2))
        if float(min_d2[nxt]) <= 1e-18:
            break
        chosen.append(nxt)
        d2 = np.sum((verts - verts[nxt][None, :]) ** 2, axis=1)
        min_d2 = np.minimum(min_d2, d2)
    return np.array(chosen, dtype=np.int64)


def _dedupe_anchors(src_pts, dst_pts, indices=None):
    if len(src_pts) <= 1:
        return (src_pts, dst_pts, indices) if indices is not None else (src_pts, dst_pts)
    diag = max(float(np.linalg.norm(src_pts.max(axis=0) - src_pts.min(axis=0))), 1e-6)
    tol2 = (1e-7 * diag) ** 2
    keep = [0]
    for i in range(1, len(src_pts)):
        d2 = np.min(np.sum((src_pts[keep] - src_pts[i][None, :]) ** 2, axis=1))
        if float(d2) > tol2:
            keep.append(i)
    k_arr = np.array(keep, dtype=np.int64)
    if indices is not None:
        return src_pts[k_arr], dst_pts[k_arr], indices[k_arr]
    return src_pts[k_arr], dst_pts[k_arr]


def _bincount_mat3(n, u, v, vals):
    out = np.empty((n, 3, 3), dtype=np.float64)
    for r in range(3):
        for c in range(3):
            w = vals[:, r, c]
            out[:, r, c] = np.bincount(u, weights=w, minlength=n) + np.bincount(v, weights=w, minlength=n)
    return out


def _vertex_normals_fast(verts, tris):
    n = len(verts)
    out = np.zeros((n, 3), dtype=np.float64)
    if n and len(tris):
        fn = np.cross(verts[tris[:, 1]] - verts[tris[:, 0]], verts[tris[:, 2]] - verts[tris[:, 0]])
        t0, t1, t2 = tris[:, 0], tris[:, 1], tris[:, 2]
        for ax in range(3):
            w = fn[:, ax]
            out[:, ax] = (np.bincount(t0, weights=w, minlength=n)
                          + np.bincount(t1, weights=w, minlength=n)
                          + np.bincount(t2, weights=w, minlength=n))
    lens = np.linalg.norm(out, axis=1)
    good = lens > 1e-12
    out[good] /= lens[good, None]
    out[~good] = (0.0, 0.0, 1.0)
    return out


def build_deformation_field(src_verts, dst_verts, *, max_anchors=256):
    """Build a smooth 3D TPS/RBF deformation field from ``src_verts`` to ``dst_verts`` via FPS anchors."""
    sv = np.asarray(src_verts, dtype=np.float64).reshape(-1, 3)
    dv = np.asarray(dst_verts, dtype=np.float64).reshape(-1, 3)
    if len(sv) != len(dv):
        raise ValueError("build_deformation_field requires src_verts and dst_verts of equal length")
    if len(sv) == 0:
        return {
            "warp": lm_mod.fit_rbf_warp(np.zeros((0, 3)), np.zeros((0, 3))),
            "anchor_indices": np.zeros(0, dtype=np.int64),
            "anchor_count": 0,
            "src_center": np.zeros(3, dtype=np.float64),
            "dst_center": np.zeros(3, dtype=np.float64),
            "mean_scale": 1.0,
        }

    idx = _farthest_point_indices(sv, max_anchors=max_anchors)
    s_anc, d_anc, idx = _dedupe_anchors(sv[idx], dv[idx], idx)
    warp = lm_mod.fit_rbf_warp(s_anc, d_anc, reg=1e-5)
    sc, dc = np.mean(sv, axis=0), np.mean(dv, axis=0)
    s_rms = float(np.sqrt(np.mean(np.sum((sv - sc[None, :]) ** 2, axis=1))))
    d_rms = float(np.sqrt(np.mean(np.sum((dv - dc[None, :]) ** 2, axis=1))))
    mean_scale = (d_rms / s_rms) if s_rms > 1e-8 else 1.0
    return {
        "warp": warp,
        "anchor_indices": idx,
        "anchor_count": int(len(idx)),
        "src_center": sc,
        "dst_center": dc,
        "mean_scale": float(np.clip(mean_scale, 0.05, 20.0)),
    }


def eval_deformation_field(field, query_pts):
    """Evaluate a deformation field built by ``build_deformation_field`` on ``query_pts (M, 3)``."""
    return lm_mod.eval_rbf_warp(field["warp"], query_pts)


def precompute_rest_frames(src_verts, edges, tris=None, edge_weights=None):
    """Precompute 1-ring Gram matrices (with optional cotangent edge weights & normal augmentation)."""
    sv = np.asarray(src_verts, dtype=np.float64).reshape(-1, 3)
    e = np.asarray(edges, dtype=np.int64).reshape(-1, 2) if edges is not None and len(edges) else np.zeros((0, 2), dtype=np.int64)
    n = len(sv)
    if n == 0 or len(e) == 0:
        return {"n": n, "empty": True}
    u, v = e[:, 0], e[:, 1]
    es = sv[v] - sv[u]
    ew = (np.maximum(np.asarray(edge_weights, dtype=np.float64).reshape(len(e)), 1e-6)
          if edge_weights is not None else None)
    el2_s = np.sum(es * es, axis=1) if ew is None else ew * np.sum(es * es, axis=1)
    deg = np.bincount(u, minlength=n).astype(np.float64) + np.bincount(v, minlength=n).astype(np.float64)
    w_deg = deg if ew is None else (np.bincount(u, weights=ew, minlength=n) + np.bincount(v, weights=ew, minlength=n))
    s_len2 = np.bincount(u, weights=el2_s, minlength=n) + np.bincount(v, weights=el2_s, minlength=n)
    outer_es = es[:, :, None] * es[:, None, :]
    m_mat = _bincount_mat3(n, u, v, outer_es if ew is None else ew[:, None, None] * outer_es)
    src_n, wn, t_arr = None, None, None
    if tris is not None and len(tris):
        t_arr = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
        src_n = _vertex_normals_fast(sv, t_arr)
        wn = s_len2 / np.maximum(w_deg, 1e-12)
        m_mat = m_mat + wn[:, None, None] * (src_n[:, :, None] * src_n[:, None, :])
    valid = (deg >= 2.0) & (s_len2 > 1e-16)
    idx = np.flatnonzero(valid)
    m_reg = None
    if len(idx):
        tr = np.trace(m_mat[idx], axis1=1, axis2=2)
        eps = np.maximum(1e-7 * tr, 1e-14)[:, None, None]
        m_reg = m_mat[idx] + eps * np.eye(3, dtype=np.float64)[None, :, :]
    return {
        "n": n, "empty": False, "u": u, "v": v, "es": es, "deg": deg, "s_len2": s_len2, "ew": ew,
        "valid_idx": idx, "m_reg": m_reg, "src_n": src_n, "wn": wn, "tris": t_arr,
    }


def compute_vertex_local_frames(src_verts, dst_verts, edges, *, tris=None, rest_cache=None):
    """Per-vertex 1-ring least-squares Jacobian + SVD polar decomposition -> ``(R(N,3,3), scale(N,))``."""
    sv = np.asarray(src_verts, dtype=np.float64).reshape(-1, 3)
    dv = np.asarray(dst_verts, dtype=np.float64).reshape(-1, 3)
    n = len(sv)
    if len(dv) != n:
        raise ValueError("compute_vertex_local_frames requires src_verts and dst_verts of equal length")
    rot = np.broadcast_to(np.eye(3, dtype=np.float64)[None, :, :], (n, 3, 3)).copy()
    scale = np.ones(n, dtype=np.float64)
    cache = rest_cache if (isinstance(rest_cache, dict) and rest_cache.get("n") == n) else precompute_rest_frames(sv, edges, tris=tris)
    if cache.get("empty"):
        return rot, scale

    u, v, es, deg, s_len2, ew = cache["u"], cache["v"], cache["es"], cache["deg"], cache["s_len2"], cache.get("ew")
    ed = dv[v] - dv[u]
    el2_d = np.sum(ed * ed, axis=1) if ew is None else ew * np.sum(ed * ed, axis=1)
    d_len2 = np.bincount(u, weights=el2_d, minlength=n) + np.bincount(v, weights=el2_d, minlength=n)
    outer_ed = ed[:, :, None] * es[:, None, :]
    c_mat = _bincount_mat3(n, u, v, outer_ed if ew is None else ew[:, None, None] * outer_ed)

    if cache["src_n"] is not None and cache["tris"] is not None:
        dst_n = _vertex_normals_fast(dv, cache["tris"])
        s_rms = np.sqrt(np.where(s_len2 > 1e-16, d_len2 / np.where(s_len2 > 1e-16, s_len2, 1.0), 1.0))
        c_mat = c_mat + (s_rms * cache["wn"])[:, None, None] * (dst_n[:, :, None] * cache["src_n"][:, None, :])

    idx = cache["valid_idx"]
    if len(idx):
        try:
            f_t = np.linalg.solve(cache["m_reg"], np.swapaxes(c_mat[idx], 1, 2))
            f_mat = np.swapaxes(f_t, 1, 2)
        except np.linalg.LinAlgError:
            f_mat = c_mat[idx]
        u_svd, s_svd, vt_svd = np.linalg.svd(f_mat)
        det_uv = np.linalg.det(u_svd) * np.linalg.det(vt_svd)
        s_fix = np.ones((len(idx), 3), dtype=np.float64)
        s_fix[det_uv < 0.0, 2] = -1.0
        r_batch = np.einsum("nij,nj,njk->nik", u_svd, s_fix, vt_svd)
        well_cond = s_svd[:, 1] > 1e-6 * np.maximum(s_svd[:, 0], 1e-12)
        r_batch[~well_cond] = np.eye(3, dtype=np.float64)
        rot[idx] = r_batch

    # Exact least-squares isotropic scale per vertex via bincount.
    r_es_u = np.einsum("nij,nj->ni", rot[u], es)
    r_es_v = np.einsum("nij,nj->ni", rot[v], es)
    dot_u = np.sum(r_es_u * ed, axis=1) if ew is None else ew * np.sum(r_es_u * ed, axis=1)
    dot_v = np.sum(r_es_v * ed, axis=1) if ew is None else ew * np.sum(r_es_v * ed, axis=1)
    num = np.bincount(u, weights=dot_u, minlength=n) + np.bincount(v, weights=dot_v, minlength=n)

    has_s = s_len2 > 1e-16
    raw_s = np.ones(n, dtype=np.float64)
    raw_s[has_s] = num[has_s] / s_len2[has_s]
    fallback = has_s & (raw_s <= 1e-4) & (d_len2 > 1e-16)
    raw_s[fallback] = np.sqrt(d_len2[fallback] / s_len2[fallback])
    mean_s = float(np.clip(np.median(raw_s[has_s]), 0.05, 20.0)) if np.any(has_s) else 1.0
    scale = np.clip(raw_s, max(0.05, 0.35 * mean_s), min(20.0, 2.5 * mean_s))
    has_nb = deg > 0.0
    if np.any(has_nb):
        nb_s = np.bincount(u, weights=scale[v], minlength=n) + np.bincount(v, weights=scale[u], minlength=n)
        scale[has_nb] = 0.75 * scale[has_nb] + 0.25 * (nb_s[has_nb] / deg[has_nb])
    return rot, scale


def transfer_shape_key_deltas(src_rest, dst_rest, edges, key_coords, *, tris=None):
    """Rotate and scale shape-key deltas from ``src_rest`` onto ``dst_rest`` via local 1-ring frames."""
    sr = np.asarray(src_rest, dtype=np.float64).reshape(-1, 3)
    dr = np.asarray(dst_rest, dtype=np.float64).reshape(-1, 3)
    kc = np.asarray(key_coords, dtype=np.float64)
    if len(sr) != len(dr):
        raise ValueError("transfer_shape_key_deltas requires src_rest and dst_rest of equal length")
    rot, scale = compute_vertex_local_frames(sr, dr, edges, tris=tris)
    if kc.ndim == 3:
        deltas = kc - sr[None, :, :]
        rotated = np.einsum("nij,knj->kni", rot, deltas) * scale[None, :, None]
        return dr[None, :, :] + rotated
    k2 = kc.reshape(-1, 3)
    deltas = k2 - sr
    rotated = np.einsum("nij,nj->ni", rot, deltas) * scale[:, None]
    return dr + rotated


def _enforce_min_bone_length(heads, tails, orig_heads, orig_tails, min_length):
    h, t = heads.copy(), tails.copy()
    min_l = max(float(min_length), 1e-6)
    vec = t - h
    lens = np.linalg.norm(vec, axis=1)
    short = lens < min_l
    if np.any(short):
        for i in np.flatnonzero(short):
            if lens[i] > 1e-9:
                d = vec[i] / lens[i]
            else:
                od = orig_tails[i] - orig_heads[i]
                ol = float(np.linalg.norm(od))
                d = (od / ol) if ol > 1e-9 else np.array([0.0, 0.0, 1.0], dtype=np.float64)
            t[i] = h[i] + d * min_l
    return h, t


def _local_knn_eval(query_pts, sv, dv, field, k_nn=24, reg=1e-3, max_dist_frac=0.25):
    """Evaluate local K-NN RBF transfer per point with smooth fallback to global ``field``."""
    s_diag = max(float(np.linalg.norm(sv.max(axis=0) - sv.min(axis=0))), 1e-6)
    max_d2 = (max_dist_frac * s_diag) ** 2
    k = min(int(k_nn), len(sv))
    out = eval_deformation_field(field, query_pts)
    for i, pt in enumerate(query_pts):
        d2 = np.sum((sv - pt[None, :]) ** 2, axis=1)
        if float(np.min(d2)) > max_d2:
            continue
        idx = np.argpartition(d2, k - 1)[:k] if len(sv) > k else np.arange(len(sv))
        s_loc, d_loc = _dedupe_anchors(sv[idx], dv[idx])
        if len(s_loc) >= 4:
            warp = lm_mod.fit_rbf_warp(s_loc, d_loc, reg=reg)
            pred = lm_mod.eval_rbf_warp(warp, pt[None, :])[0]
            if np.all(np.isfinite(pred)):
                out[i] = pred
    return out


def compute_refit_bone_endpoints(
    bone_heads, bone_tails, field, *, symmetry_pairs=(), pivot_x=0.0, min_length=1e-3,
    src_verts=None, dst_verts=None,
):
    """Map armature bone heads and tails through local-KNN or global ``field`` with symmetry & min-length."""
    oh = np.asarray(bone_heads, dtype=np.float64).reshape(-1, 3)
    ot = np.asarray(bone_tails, dtype=np.float64).reshape(-1, 3)
    if len(oh) != len(ot):
        raise ValueError("compute_refit_bone_endpoints requires equal-length bone_heads and bone_tails")
    if len(oh) == 0:
        return oh.copy(), ot.copy()

    if src_verts is not None and dst_verts is not None:
        sv = np.asarray(src_verts, dtype=np.float64).reshape(-1, 3)
        dv = np.asarray(dst_verts, dtype=np.float64).reshape(-1, 3)
        if len(sv) == len(dv) and len(sv) >= 8:
            nh = _local_knn_eval(oh, sv, dv, field, k_nn=24, reg=1e-3)
            nt = _local_knn_eval(ot, sv, dv, field, k_nn=24, reg=1e-3)
        else:
            nh, nt = eval_deformation_field(field, oh), eval_deformation_field(field, ot)
    else:
        nh, nt = eval_deformation_field(field, oh), eval_deformation_field(field, ot)

    px = float(pivot_x)
    for pair in (symmetry_pairs or ()):
        il, ir = int(pair[0]), int(pair[1])
        if not (0 <= il < len(nh) and 0 <= ir < len(nh)) or il == ir:
            continue
        for arr in (nh, nt):
            xl = px + 0.5 * ((arr[il, 0] - px) - (arr[ir, 0] - px))
            xr = 2.0 * px - xl
            ym = 0.5 * (arr[il, 1] + arr[ir, 1])
            zm = 0.5 * (arr[il, 2] + arr[ir, 2])
            arr[il] = (xl, ym, zm)
            arr[ir] = (xr, ym, zm)

    return _enforce_min_bone_length(nh, nt, oh, ot, min_length)


def compute_attachment_transform(att_verts, src_verts, dst_verts, field, *, rigid_socket=False):
    """Transfer attachment vertices via local K=64 RBF (exact eyeball/teeth/lash fit) or global fallback."""
    av = np.asarray(att_verts, dtype=np.float64).reshape(-1, 3)
    if len(av) == 0:
        return av.copy()
    deformed = None
    if src_verts is not None and dst_verts is not None:
        sv = np.asarray(src_verts, dtype=np.float64).reshape(-1, 3)
        dv = np.asarray(dst_verts, dtype=np.float64).reshape(-1, 3)
        if len(sv) == len(dv) and len(sv) >= 8:
            s_diag = max(float(np.linalg.norm(sv.max(axis=0) - sv.min(axis=0))), 1e-6)
            samp = av[np.linspace(0, len(av) - 1, min(16, len(av))).astype(np.int64)]
            min_d2 = np.full(len(sv), np.inf, dtype=np.float64)
            for p in samp:
                min_d2 = np.minimum(min_d2, np.sum((sv - p[None, :]) ** 2, axis=1))
            if float(np.min(min_d2)) <= (0.45 * s_diag) ** 2:
                k = min(64, len(sv))
                idx = np.argpartition(min_d2, k - 1)[:k] if len(sv) > k else np.arange(len(sv))
                s_loc, d_loc = _dedupe_anchors(sv[idx], dv[idx])
                if len(s_loc) >= 4:
                    warp = lm_mod.fit_rbf_warp(s_loc, d_loc, reg=1e-4)
                    cand = lm_mod.eval_rbf_warp(warp, av)
                    if np.all(np.isfinite(cand)):
                        deformed = cand
    if deformed is None:
        deformed = eval_deformation_field(field, av)
    if not rigid_socket:
        return deformed

    if len(av) < 3:
        c_src = np.mean(av, axis=0)
        c_dst = eval_deformation_field(field, c_src[None, :])[0]
        s = float(field.get("mean_scale", 1.0))
        return c_dst[None, :] + (av - c_src[None, :]) * s

    scale, rot, trans = lm_mod.umeyama_similarity(av, deformed)
    if not math.isfinite(scale) or scale <= 1e-4:
        scale = float(field.get("mean_scale", 1.0))
    return lm_mod.apply_similarity(av, scale, rot, trans)


def inverted_normal_pct(verts_ref, verts_out, tris):
    """Percentage facing away from the original normal in the aligned frame."""
    if not len(tris):
        return 0.0
    a, b, c = tris.T
    before = np.cross(verts_ref[b] - verts_ref[a], verts_ref[c] - verts_ref[a])
    after = np.cross(verts_out[b] - verts_out[a], verts_out[c] - verts_out[a])
    valid = np.linalg.norm(before, axis=1) > 1e-12
    flipped = (np.linalg.norm(after, axis=1) <= 1e-12) | (np.sum(before * after, axis=1) < 0.0)
    return 100.0 * int(np.count_nonzero(flipped & valid)) / max(1, int(np.count_nonzero(valid)))


def _rotated_normals(verts_ref, verts_out, tris, edges, normals):
    rot, _ = compute_vertex_local_frames(verts_ref, verts_out, edges, tris=tris)
    return sum(np.einsum("nij,nj->ni", rot[corner], normals) for corner in tris.T) / 3.0


def compute_local_foldover_mask(verts_ref, verts_out, tris, edges):
    """Return ``(folded_mask, valid_mask)`` comparing each triangle normal against its locally rotated rest normal."""
    if not len(tris):
        return np.zeros(0, dtype=bool), np.zeros(0, dtype=bool)
    na = np.cross(verts_ref[tris[:, 1]] - verts_ref[tris[:, 0]], verts_ref[tris[:, 2]] - verts_ref[tris[:, 0]])
    nb = np.cross(verts_out[tris[:, 1]] - verts_out[tris[:, 0]], verts_out[tris[:, 2]] - verts_out[tris[:, 0]])
    la, lb = np.linalg.norm(na, axis=1), np.linalg.norm(nb, axis=1)
    valid = la > 1e-12
    if not np.any(valid):
        return np.zeros(len(tris), dtype=bool), valid
    nr = _rotated_normals(verts_ref, verts_out, tris, edges, na)
    lr = np.linalg.norm(nr, axis=1)
    return valid & ((lb <= 1e-12) | (lr <= 1e-12) | (np.sum(nr * nb, axis=1) / np.maximum(lr * lb, 1e-18) < 0.0)), valid


def local_foldover_pct(rest, verts, tris, edges):
    folded, valid = compute_local_foldover_mask(rest, verts, tris, edges)
    return 100.0 * int(np.count_nonzero(folded)) / max(1, int(np.count_nonzero(valid)))


def repair_foldovers(rest, verts, tris, edges, lock_weights, *, keep_facing=False):
    """Recover signed area in local frames, optionally preserving source facing.
    Locked corners stay fixed. Callers still measure residual folds after repair.
    """
    if not len(tris) or not len(edges):
        return verts
    a, b, c = tris.T
    normal = np.cross(rest[b] - rest[a], rest[c] - rest[a])
    area = np.linalg.norm(normal, axis=1)  # twice the area, in squared world units
    valid = area > 1e-12
    if not np.any(valid):
        return verts
    source = normal / np.maximum(area[:, None], 1e-12)
    free = np.ones(len(verts)) if lock_weights is None else np.where(lock_weights >= 0.99, 0.0, 1.0 - lock_weights)
    out = verts.copy()
    refresh = True
    # Give local frames priority over source facing on a deeply turned patch.
    facing_passes = 32 if keep_facing else 0
    budget = facing_passes + (48 if keep_facing else 64)
    previous = None
    for iteration in range(budget + 8):
        # Near a sliver, demanding area from every undersized neighbour
        # can prevent an inversion from clearing. Spend one frame update
        # on inverted faces alone, using just the usual 1% safety margin.
        if iteration == budget:
            if not compute_local_foldover_mask(rest, out, tris, edges)[0].any():
                break
            previous = out.copy()
            refresh = True
        # Large corrections can rotate the one-ring itself.
        current_frame = refresh or iteration % 8 == 0
        if current_frame:
            rotated = _rotated_normals(rest, out, tris, edges, source)
            rotated /= np.maximum(np.linalg.norm(rotated, axis=1, keepdims=True), 1e-12)
            active = np.flatnonzero(valid)
            refresh = False
        faces = tris[active]
        a, b, c = faces.T
        current = np.cross(out[b] - out[a], out[c] - out[a])
        axis = rotated[active]
        signed = np.sum(current * axis, axis=1)
        if iteration < facing_passes:
            facing = np.sum(current * source[active], axis=1)
            use_source = facing < signed
            axis[use_source] = source[active[use_source]]
            signed = np.minimum(signed, facing)
        # Leave a small margin for the updated one-ring rotations after repair.
        bad = signed < 0.09 * area[active] if previous is None else signed <= 0.0
        if not np.any(bad):
            # The last update may have changed the frame of a triangle just
            # outside the active set. Confirm against fresh frames once.
            if not current_frame:
                refresh = True
                continue
            break
        faces = faces[bad]
        deficit = (0.10 if previous is None else 0.01) * area[active[bad]] - signed[bad]
        # Minimum-norm update along each signed-area gradient, averaged where
        # triangles share corners. Bound the step even for almost coincident edges.
        opposite = out[faces[:, (1, 2, 0)]] - out[faces[:, (2, 0, 1)]]
        gradient = np.cross(opposite, axis[bad, None, :])
        mobility = free[faces]
        denom = np.sum(mobility * np.sum(gradient ** 2, axis=2), axis=1)
        step = np.minimum(deficit / np.maximum(denom, 1e-24), 0.35)
        correction = gradient * (step[:, None] * mobility)[:, :, None]
        idx, inverse, count = np.unique(faces.ravel(), return_inverse=True, return_counts=True)
        delta = np.zeros((len(idx), 3))
        np.add.at(delta, inverse, correction.reshape(-1, 3))
        if not np.any(delta):
            break
        out[idx] += delta / count[:, None]
        # Recheck every neighbour sharing a moved corner.
        moved = np.zeros(len(out), dtype=bool)
        moved[idx] = True
        active = np.flatnonzero(valid & (moved[tris[:, 0]] | moved[tris[:, 1]] | moved[tris[:, 2]]))
    if previous is not None:
        if compute_local_foldover_mask(rest, out, tris, edges)[0].any():
            return previous
        if keep_facing:
            i, j, k = tris.T

            def facing_ok(v):
                return np.sum(np.cross(v[j] - v[i], v[k] - v[i]) * source, axis=1) > 0.0

            if np.any(facing_ok(previous) & ~facing_ok(out)):
                return previous
    return out


def compute_arap_rhs_dx(x_rest, verts, edges, edge_w, *, tris=None, rest_cache=None, scale_lock_fn=None):
    """Vectorized local-similarity ARAP rest-edge divergence residual ``arap_rhs - L * verts``."""
    n, out = len(verts), np.zeros((len(verts), 3), dtype=np.float64)
    if not len(edges):
        return out
    u, v = edges[:, 0], edges[:, 1]
    rot, scale = compute_vertex_local_frames(x_rest, verts, edges, tris=tris, rest_cache=rest_cache)
    scale = np.clip(scale, 0.45, 2.2)
    deg = np.bincount(u, minlength=n).astype(np.float64) + np.bincount(v, minlength=n).astype(np.float64)
    has_nb = deg > 0.0
    for _ in range(2):
        scale[has_nb] = 0.5 * scale[has_nb] + 0.5 * ((np.bincount(u, weights=scale[v], minlength=n) + np.bincount(v, weights=scale[u], minlength=n))[has_nb] / deg[has_nb])
    if callable(scale_lock_fn):
        scale = scale_lock_fn(scale)
    er = x_rest[u] - x_rest[v]
    e_rot = 0.5 * (np.einsum("nij,nj->ni", rot[u], er) * scale[u, None] + np.einsum("nij,nj->ni", rot[v], er) * scale[v, None])
    res = (e_rot - (verts[u] - verts[v])) * edge_w[:, None]
    for ax in range(3):
        out[:, ax] = np.bincount(u, weights=res[:, ax], minlength=n) - np.bincount(v, weights=res[:, ax], minlength=n)
    return out
