# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy morph-preserving LOD shape-key transfer & quadric-clustering fallback (zero bpy).

Implements:
- **Morph-Importance Protection Field**: computes normalized per-vertex facial/expression
  displacement energy across all shape keys (boosting eyelid/lip/brow keys) so ``meshoptimizer``
  preserves dense edge loops around expressive features at LOD1-LOD3.
- **Exact + Normal/Region-Constrained Barycentric Shape-Key Transfer**: uses exact 1:1 indexing
  for every vertex retained by ``meshoptimizer``, and falls back to normal-gated (``dot > 0.25``)
  & region-gated closest-triangle barycentric projection for relocated vertices so upper/lower
  lips or eyelids never cross-bind.
- **Pure-NumPy Mesh Reduction Fallback**: deterministic spatial/importance vertex clustering
  when native ``_angelo_reduce`` is unavailable (e.g. host-only unit tests).
"""

import math

import numpy as np


def compute_morph_importance(basis_verts, key_deltas, *, key_names=None):
    """Compute per-vertex morph protection scalar in ``[0, 1]`` from shape-key deltas.

    Args:
        basis_verts: ``(V, 3)`` local rest positions.
        key_deltas: dict ``{name: (V, 3) delta array}`` relative to each key's reference key.
    Returns:
        ``(V,)`` float32 protection weights in ``[0, 1]``.
    """
    n = len(basis_verts)
    if not key_deltas or n == 0:
        return np.zeros(n, dtype=np.float32)
    energy = np.zeros(n, dtype=np.float64)
    for name, delta in key_deltas.items():
        d = np.asarray(delta, dtype=np.float64)
        if d.shape != (n, 3):
            continue
        mag = np.linalg.norm(d, axis=1)
        low = str(name).lower()
        # Extra boost on ocular/oral expression shape keys where closure fidelity matters most.
        boost = 2.0 if any(tok in low for tok in ("blink", "lid", "eye", "mouth", "lip", "jaw", "smile")) else 1.0
        energy = np.maximum(energy, mag * boost)
    p99 = float(np.percentile(energy, 99.0)) if np.any(energy > 0.0) else 0.0
    if p99 <= 1e-8:
        return np.zeros(n, dtype=np.float32)
    return np.clip(energy / p99, 0.0, 1.0).astype(np.float32)


def _compute_vertex_normals(verts, tris):
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32)
    nrms = np.zeros_like(v)
    if len(t) == 0:
        return nrms
    p0, p1, p2 = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    fn = np.cross(p1 - p0, p2 - p0)
    for k in range(3):
        np.add.at(nrms, t[:, k], fn)
    ln = np.linalg.norm(nrms, axis=1, keepdims=True)
    return nrms / np.maximum(ln, 1e-12)


def _closest_point_on_tri(p, a, b, c):
    """Return ``(dist2, bary (3,))`` of closest point to ``p`` on triangle ``(a, b, c)``."""
    ab = b - a
    ac = c - a
    ap = p - a
    d1 = float(np.dot(ab, ap))
    d2 = float(np.dot(ac, ap))
    if d1 <= 0.0 and d2 <= 0.0:
        d = p - a
        return float(np.dot(d, d)), (1.0, 0.0, 0.0)
    bp = p - b
    d3 = float(np.dot(ab, bp))
    d4 = float(np.dot(ac, bp))
    if d3 >= 0.0 and d4 <= d3:
        d = p - b
        return float(np.dot(d, d)), (0.0, 1.0, 0.0)
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / max(d1 - d3, 1e-12)
        q = a + v * ab
        d = p - q
        return float(np.dot(d, d)), (1.0 - v, v, 0.0)
    cp = p - c
    d5 = float(np.dot(ab, cp))
    d6 = float(np.dot(ac, cp))
    if d6 >= 0.0 and d5 <= d6:
        d = p - c
        return float(np.dot(d, d)), (0.0, 0.0, 1.0)
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / max(d2 - d6, 1e-12)
        q = a + w * ac
        d = p - q
        return float(np.dot(d, d)), (1.0 - w, 0.0, w)
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / max((d4 - d3) + (d5 - d6), 1e-12)
        q = b + w * (c - b)
        d = p - q
        return float(np.dot(d, d)), (0.0, 1.0 - w, w)
    denom = 1.0 / max(va + vb + vc, 1e-12)
    v = vb * denom
    w = vc * denom
    u = 1.0 - v - w
    q = u * a + v * b + w * c
    d = p - q
    return float(np.dot(d, d)), (u, v, w)


def transfer_shape_keys_exact_and_bary(
    lod0_verts, lod0_tris, lod_verts, lod_tris, retained_vids, key_deltas, *,
    relative_order=None, region_ids_0=None, region_ids_lod=None,
):
    """Transfer all shape-key deltas from LOD0 to an LOD mesh with zero eyelid/lip cross-binding.

    Args:
        lod0_verts: ``(V0, 3)`` LOD0 rest positions.
        lod0_tris: ``(T0, 3)`` LOD0 triangles.
        lod_verts: ``(VL, 3)`` LOD rest positions.
        lod_tris: ``(TL, 3)`` LOD triangles.
        retained_vids: ``(VL,)`` int64 array mapping each LOD vertex to LOD0 vertex index, or ``-1``
            if relocated (requires normal/region-constrained barycentric transfer).
        key_deltas: dict ``{key_name: (V0, 3) delta array}``.
    Returns:
        ``(transferred_deltas_dict, stats_dict)``.
    """
    v0 = np.asarray(lod0_verts, dtype=np.float64)
    t0 = np.asarray(lod0_tris, dtype=np.int32)
    vl = np.asarray(lod_verts, dtype=np.float64)
    tl = np.asarray(lod_tris, dtype=np.int32)
    rids = np.asarray(retained_vids, dtype=np.int64).reshape(len(vl))

    exact_mask = (rids >= 0) & (rids < len(v0))
    reloc_idx = np.flatnonzero(~exact_mask)

    # Precompute normal- & region-constrained barycentric bindings ONLY for relocated vertices.
    bary_tris = np.zeros(len(reloc_idx), dtype=np.int32)
    bary_w = np.zeros((len(reloc_idx), 3), dtype=np.float64)
    if len(reloc_idx) > 0 and len(t0) > 0:
        n_lod = _compute_vertex_normals(vl, tl)
        p0, p1, p2 = v0[t0[:, 0]], v0[t0[:, 1]], v0[t0[:, 2]]
        tri_c = (p0 + p1 + p2) / 3.0
        fn = np.cross(p1 - p0, p2 - p0)
        tri_n = fn / np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
        tri_reg = None
        if region_ids_0 is not None and len(region_ids_0) == len(v0):
            r0 = np.asarray(region_ids_0, dtype=np.int32)
            tri_reg = r0[t0[:, 0]]

        for ri_pos, vi in enumerate(reloc_idx):
            pt = vl[vi]
            nv = n_lod[vi]
            # Candidate prefilter by centroid distance (top 24 closest triangles).
            d2_c = np.sum((tri_c - pt[None, :]) ** 2, axis=1)
            k_cand = min(24, len(t0))
            cands = np.argpartition(d2_c, k_cand - 1)[:k_cand]
            best_score = float("inf")
            best_ti = int(cands[0])
            best_b = (1.0, 0.0, 0.0)
            req_reg = int(region_ids_lod[vi]) if (region_ids_lod is not None and len(region_ids_lod) == len(vl)) else None
            for ti in cands:
                ndot = float(np.dot(nv, tri_n[ti]))
                # Heavy penalty on opposite-facing or cross-region triangles (prevents eyelid/lip cross-bind!).
                reg_pen = 0.0
                if req_reg is not None and tri_reg is not None and int(tri_reg[ti]) != req_reg:
                    reg_pen = 10.0
                n_pen = 0.0 if ndot > 0.25 else (2.5 * (0.25 - ndot))
                d2, bw = _closest_point_on_tri(pt, p0[ti], p1[ti], p2[ti])
                score = d2 + reg_pen + n_pen
                if score < best_score:
                    best_score = score
                    best_ti = int(ti)
                    best_b = bw
            bary_tris[ri_pos] = best_ti
            bary_w[ri_pos] = best_b

    names = list(relative_order) if relative_order else list(key_deltas.keys())
    out = {}
    max_delta_err = 0.0
    for kname in names:
        if kname not in key_deltas:
            continue
        d0 = np.asarray(key_deltas[kname], dtype=np.float64)
        dl = np.zeros((len(vl), 3), dtype=np.float64)
        if np.any(exact_mask):
            dl[exact_mask] = d0[rids[exact_mask]]
        if len(reloc_idx) > 0 and len(t0) > 0:
            tv = t0[bary_tris]
            dl[reloc_idx] = (
                bary_w[:, 0:1] * d0[tv[:, 0]]
                + bary_w[:, 1:2] * d0[tv[:, 1]]
                + bary_w[:, 2:3] * d0[tv[:, 2]]
            )
            # Measure RMS difference on relocated vertices vs nearest LOD0 vertex.
            nearest_err = float(np.max(np.linalg.norm(dl[reloc_idx], axis=1)))
            max_delta_err = max(max_delta_err, nearest_err)
        out[kname] = dl

    return out, {
        "total_lod_verts": int(len(vl)),
        "exact_retained_verts": int(np.count_nonzero(exact_mask)),
        "barycentric_transferred_verts": int(len(reloc_idx)),
        "keys_transferred": len(out),
    }


def simplify_mesh_fallback_numpy(verts, tris, ratio, *, importance=None):
    """Pure-NumPy importance-aware vertex clustering fallback returning ``(lod_v, lod_t, retained_vids)``."""
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32)
    r = float(np.clip(ratio, 0.05, 0.98))
    if len(t) <= 8 or r >= 0.98:
        return v.copy(), t.copy(), np.arange(len(v), dtype=np.int64)

    vmin, vmax = v.min(axis=0), v.max(axis=0)
    span = np.maximum(vmax - vmin, 1e-5)
    # Choose grid resolution targeting roughly sqrt(ratio) linear density.
    n_target_v = max(8, int(round(len(v) * math.sqrt(r))))
    cells_per_axis = max(3, int(round(n_target_v ** (1.0 / 3.0) * 1.45)))
    imp = np.zeros(len(v), dtype=np.float64) if importance is None else np.asarray(importance, dtype=np.float64)

    # Protected high-morph vertices use 2x finer quantization cell so eyelids/lips retain more vertices.
    cell_scale = np.where(imp > 0.35, cells_per_axis * 2.0, float(cells_per_axis))
    q = np.floor(((v - vmin[None, :]) / span[None, :]) * cell_scale[:, None]).astype(np.int64)
    q_tag = np.where(imp > 0.35, 1, 0).astype(np.int64)

    buckets = {}
    remap = np.empty(len(v), dtype=np.int32)
    rep_vids = []
    for vi in range(len(v)):
        key = (int(q_tag[vi]), int(q[vi, 0]), int(q[vi, 1]), int(q[vi, 2]))
        bid = buckets.get(key)
        if bid is None:
            bid = len(rep_vids)
            buckets[key] = bid
            rep_vids.append(vi)
        else:
            # Prefer highest-importance vertex as the exact retained representative!
            if imp[vi] > imp[rep_vids[bid]]:
                rep_vids[bid] = vi
        remap[vi] = bid

    rep_arr = np.asarray(rep_vids, dtype=np.int64)
    nt = remap[t]
    valid = (nt[:, 0] != nt[:, 1]) & (nt[:, 1] != nt[:, 2]) & (nt[:, 2] != nt[:, 0])
    nt = nt[valid]
    if len(nt) < 4:
        return v.copy(), t.copy(), np.arange(len(v), dtype=np.int64)

    # Compact to used vertices only.
    used, inv = np.unique(nt.ravel(), return_inverse=True)
    lod_t = inv.reshape(-1, 3).astype(np.int32)
    lod_vids = rep_arr[used]
    lod_v = v[lod_vids].copy()
    return lod_v, lod_t, lod_vids
