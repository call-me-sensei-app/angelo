# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy bounded-memory dense & sparse top-K weight math for clothing refit.

Lazy-imports ``numpy`` so pure-Python callers stay dependency-free. Every dense path enforces
``MAX_WEIGHT_WORK_BYTES`` before allocating and chunks edge/row operations; vectorized sparse ``(N, K)``
helpers scale independently of total rig bone count.
"""

from .cloth_refit_align import detect_rigid_islands
from .cloth_refit_spec import MAX_WEIGHT_WORK_BYTES
from .cloth_refit_weight_smooth import (  # noqa: F401
    prune_and_normalize_sparse_fast as prune_and_normalize_sparse,
    smooth_weights_sparse_fast as smooth_weights_sparse,
)

_CHUNK_BYTES = 8 * 1024 * 1024


def _check_dense_budget(n_rows, n_cols, factor=3):
    needed = int(n_rows) * int(n_cols) * 8 * int(factor)
    if needed > MAX_WEIGHT_WORK_BYTES:
        raise OverflowError(
            "Weight transfer working memory (%d MiB) exceeds the %d MiB budget"
            % (max(1, needed // (1024 * 1024)), MAX_WEIGHT_WORK_BYTES // (1024 * 1024))
        )


def prune_and_normalize_weights(weights, max_influences=4, min_weight=1e-5):
    """Prune each vertex's weight row to at most ``max_influences`` bones (0 = unlimited) and normalize to 1.0."""
    import numpy as np

    w_in = np.asarray(weights)
    if w_in.ndim != 2 or w_in.shape[0] == 0 or w_in.shape[1] == 0:
        return np.asarray(w_in, dtype=np.float64).copy()
    n_verts, n_bones = w_in.shape
    _check_dense_budget(n_verts, n_bones, factor=2)
    w = np.asarray(w_in, dtype=np.float64).copy()
    w[w < min_weight] = 0.0
    cap = int(max_influences)

    if cap > 0 and n_bones > cap:
        tie = np.arange(n_bones, dtype=np.float64) * 1e-12
        row_chunk = max(1, min(n_verts, _CHUNK_BYTES // max(1, n_bones * 16)))
        for start in range(0, n_verts, row_chunk):
            end = min(start + row_chunk, n_verts)
            sub = w[start:end]
            order = np.argsort(-(sub - tie[None, :]), axis=1, kind="stable")
            drop = order[:, cap:]
            rows = np.arange(end - start)[:, None]
            sub[rows, drop] = 0.0

    sums = np.sum(w, axis=1, keepdims=True)
    nz = sums[:, 0] > 1e-12
    w[nz] /= sums[nz]
    return w


def smooth_weights_topology(weights, edges, cloth_mask=None, iterations=4, lam=0.45):
    """Bounded-memory topological Jacobi Laplacian smoothing over cloth edges, preserving row normalization."""
    import numpy as np

    w_in = np.asarray(weights)
    if w_in.ndim != 2 or w_in.shape[0] == 0 or w_in.shape[1] == 0:
        return np.asarray(w_in, dtype=np.float64).copy()
    n, n_bones = w_in.shape
    iters = max(0, int(iterations))
    if iters == 0 or len(edges) == 0:
        _check_dense_budget(n, n_bones, factor=1)
        return np.asarray(w_in, dtype=np.float64).copy()
    _check_dense_budget(n, n_bones, factor=3)

    w = np.asarray(w_in, dtype=np.float64).copy()
    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    if cloth_mask is not None:
        cm = np.asarray(cloth_mask, dtype=bool)
        e = e[cm[e[:, 0]] & cm[e[:, 1]]]
    if len(e) == 0:
        return w

    i0, i1 = e[:, 0], e[:, 1]
    deg = np.zeros(n, dtype=np.float64)
    np.add.at(deg, i0, 1.0)
    np.add.at(deg, i1, 1.0)
    move = deg > 0.0
    if cloth_mask is not None:
        move &= np.asarray(cloth_mask, dtype=bool)
    idx_move = np.flatnonzero(move)
    if len(idx_move) == 0:
        return w

    edge_chunk = max(1, min(len(e), _CHUNK_BYTES // max(1, n_bones * 8)))
    acc = np.empty_like(w)
    for _ in range(iters):
        acc.fill(0.0)
        for start in range(0, len(e), edge_chunk):
            end = min(start + edge_chunk, len(e))
            c0, c1 = i0[start:end], i1[start:end]
            np.add.at(acc, c0, w[c1])
            np.add.at(acc, c1, w[c0])
        avg_m = acc[idx_move] / deg[idx_move, None]
        w[idx_move] = (1.0 - lam) * w[idx_move] + lam * avg_m
        sums = np.sum(w[idx_move], axis=1, keepdims=True)
        nz = sums[:, 0] > 1e-12
        w[idx_move[nz]] /= sums[nz]
    return w


def unify_rigid_island_weights(weights, garment_verts, rigid_islands, sample_point_fn=None):
    """Assign each rigid accessory island a single unified centroid weight vector (zero shear)."""
    import numpy as np

    w = np.asarray(weights, dtype=np.float64).copy()
    v = np.asarray(garment_verts, dtype=np.float64)
    for comp in rigid_islands:
        if not comp:
            continue
        idx = np.asarray(comp, dtype=np.int32)
        if sample_point_fn is not None:
            unified = np.asarray(sample_point_fn(v[idx].mean(axis=0)), dtype=np.float64)
        else:
            unified = w[idx].mean(axis=0)
        total = float(np.sum(unified))
        if total > 1e-12:
            unified = unified / total
        elif len(idx):
            unified = w[idx[0]].copy()
        w[idx] = unified[None, :]
    return w


def _knn_idw_weights_numpy(query_pts, body_verts, body_weights, k=6):
    """Pure-NumPy batched k-NN Gaussian-IDW weight interpolation (host-testable fallback without Blender)."""
    import numpy as np

    q = np.asarray(query_pts, dtype=np.float64)
    b = np.asarray(body_verts, dtype=np.float64)
    bw = np.asarray(body_weights, dtype=np.float64)
    n_q, n_b = len(q), len(b)
    n_bones = bw.shape[1] if bw.ndim == 2 else 0
    if n_q == 0 or n_b == 0 or n_bones == 0:
        return np.zeros((n_q, n_bones), dtype=np.float64)
    _check_dense_budget(n_q, n_bones, factor=2)

    k_eff = max(1, min(int(k), n_b))
    out = np.zeros((n_q, n_bones), dtype=np.float64)
    chunk = max(1, min(512, _CHUNK_BYTES // max(1, k_eff * n_bones * 8, n_b * 24)))
    for start in range(0, n_q, chunk):
        end = min(start + chunk, n_q)
        diff = q[start:end, None, :] - b[None, :, :]
        d2 = np.sum(diff * diff, axis=2)
        if k_eff < n_b:
            idx = np.argpartition(d2, k_eff - 1, axis=1)[:, :k_eff]
            rows = np.arange(end - start)[:, None]
            kd2 = d2[rows, idx]
        else:
            idx = np.broadcast_to(np.arange(n_b)[None, :], (end - start, n_b))
            kd2 = d2
        kd = np.sqrt(np.maximum(kd2, 0.0))
        dmin = kd.min(axis=1, keepdims=True)
        sigma = np.maximum(dmin * 1.5, 0.015)
        wt = np.exp(-((kd - dmin) / sigma) ** 2) / (kd + 1e-5)
        wt /= np.maximum(wt.sum(axis=1, keepdims=True), 1e-12)
        out[start:end] = np.einsum("ij,ijk->ik", wt, bw[idx])
    return out


def transfer_weights_arrays(
    garment_verts,
    garment_edges,
    body_verts,
    body_weights,
    *,
    cloth_mask=None,
    rigid_islands=None,
    preserve_rigid_islands=True,
    smooth_iters=4,
    max_influences=4,
    k_neighbors=6,
    surface_sample_fn=None,
):
    """Full pure-NumPy weight transfer pipeline: sample -> Laplacian smooth -> rigid islands -> prune/normalize."""
    import numpy as np

    gv = np.asarray(garment_verts, dtype=np.float64)
    ge = np.asarray(garment_edges, dtype=np.int32).reshape(-1, 2) if len(garment_edges) else np.zeros((0, 2), dtype=np.int32)
    if cloth_mask is None or rigid_islands is None:
        if preserve_rigid_islands:
            cloth_mask, rigid_islands = detect_rigid_islands(gv, ge)
        else:
            cloth_mask, rigid_islands = np.ones(len(gv), dtype=bool), []

    if surface_sample_fn is not None:
        raw_w = np.asarray(surface_sample_fn(gv), dtype=np.float64)
    else:
        raw_w = _knn_idw_weights_numpy(gv, body_verts, body_weights, k=k_neighbors)

    smoothed = smooth_weights_topology(raw_w, ge, cloth_mask=cloth_mask, iterations=smooth_iters)
    if preserve_rigid_islands and rigid_islands:
        sample_one = (lambda pt: surface_sample_fn(pt[None, :])[0]) if surface_sample_fn is not None else (
            lambda pt: _knn_idw_weights_numpy(pt[None, :], body_verts, body_weights, k=k_neighbors)[0]
        )
        smoothed = unify_rigid_island_weights(smoothed, gv, rigid_islands, sample_point_fn=sample_one)
    return prune_and_normalize_weights(smoothed, max_influences=max_influences), cloth_mask, rigid_islands


def pack_sparse_row(acc_dict, k_cap, min_weight=1e-5):
    """Prune ``{bone_col: weight}`` to top-``k_cap``, normalize, and return ``(cols_list, vals_list)``."""
    items = [(c, w) for c, w in acc_dict.items() if w >= min_weight]
    if not items:
        return [-1] * k_cap, [0.0] * k_cap
    if k_cap > 0 and len(items) > k_cap:
        items.sort(key=lambda kv: (-kv[1], kv[0]))
        items = items[:k_cap]
    else:
        items.sort(key=lambda kv: (-kv[1], kv[0]))
    total = sum(w for _, w in items)
    if total <= 1e-12:
        return [-1] * k_cap, [0.0] * k_cap
    cols = [c for c, _ in items]
    vals = [w / total for _, w in items]
    pad = k_cap - len(cols)
    if pad > 0:
        cols.extend([-1] * pad)
        vals.extend([0.0] * pad)
    return cols, vals


def unify_rigid_islands_sparse(
    g_idx, g_val, garment_verts, rigid_islands, sample_point_fn=None, min_weight=1e-5, island_parts=None,
):
    """Assign each rigid island a single unified sparse weight row (respecting bound cloth ``part_id``)."""
    import numpy as np

    out_idx = g_idx.copy()
    out_val = g_val.copy()
    k_cap = out_idx.shape[1]
    if k_cap == 0:
        return out_idx, out_val
    v = np.asarray(garment_verts, dtype=np.float64)
    for ci, comp in enumerate(rigid_islands):
        if not comp:
            continue
        idx = np.asarray(comp, dtype=np.int32)
        if sample_point_fn is not None:
            cent = v[idx].mean(axis=0)
            if island_parts is not None and ci < len(island_parts):
                acc = sample_point_fn(cent, int(island_parts[ci]))
            else:
                acc = sample_point_fn(cent)
        else:
            acc = {}
            for vi in idx:
                for j in range(k_cap):
                    c = int(out_idx[vi, j])
                    if c >= 0 and out_val[vi, j] > 0.0:
                        acc[c] = acc.get(c, 0.0) + float(out_val[vi, j])
        cols, vals = pack_sparse_row(acc, k_cap, min_weight=min_weight)
        if cols[0] >= 0:
            out_idx[idx] = cols
            out_val[idx] = vals
    return out_idx, out_val
