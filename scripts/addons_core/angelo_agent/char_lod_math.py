# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy morph-preserving LOD shape-key transfer, painted-line protection & expression welding (zero bpy).

Implements morph-importance & painted-line/crease protection fields, expression-safe & two-sided-safe
LOD vertex welding, exact + normal/region-constrained barycentric shape-key transfer, and a pure-NumPy
importance/lock-aware vertex clustering fallback when native ``_angelo_reduce`` is unavailable.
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
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = float(np.dot(ab, ap)), float(np.dot(ac, ap))
    if d1 <= 0.0 and d2 <= 0.0:
        return float(np.dot(ap, ap)), (1.0, 0.0, 0.0)
    bp = p - b
    d3, d4 = float(np.dot(ab, bp)), float(np.dot(ac, bp))
    if d3 >= 0.0 and d4 <= d3:
        return float(np.dot(bp, bp)), (0.0, 1.0, 0.0)
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / max(d1 - d3, 1e-12)
        d = p - (a + v * ab)
        return float(np.dot(d, d)), (1.0 - v, v, 0.0)
    cp = p - c
    d5, d6 = float(np.dot(ab, cp)), float(np.dot(ac, cp))
    if d6 >= 0.0 and d5 <= d6:
        return float(np.dot(cp, cp)), (0.0, 0.0, 1.0)
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / max(d2 - d6, 1e-12)
        d = p - (a + w * ac)
        return float(np.dot(d, d)), (1.0 - w, 0.0, w)
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / max((d4 - d3) + (d5 - d6), 1e-12)
        d = p - (b + w * (c - b))
        return float(np.dot(d, d)), (0.0, 1.0 - w, w)
    denom = 1.0 / max(va + vb + vc, 1e-12)
    v, w = vb * denom, vc * denom
    u = 1.0 - v - w
    d = p - (u * a + v * b + w * c)
    return float(np.dot(d, d)), (u, v, w)


def transfer_shape_keys_exact_and_bary(
    lod0_verts, lod0_tris, lod_verts, lod_tris, retained_vids, key_deltas, *,
    relative_order=None, region_ids_0=None, region_ids_lod=None,
):
    """Transfer all shape-key deltas from LOD0 to an LOD mesh with zero eyelid/lip cross-binding."""
    v0, t0 = np.asarray(lod0_verts, dtype=np.float64), np.asarray(lod0_tris, dtype=np.int32)
    vl, tl = np.asarray(lod_verts, dtype=np.float64), np.asarray(lod_tris, dtype=np.int32)
    rids = np.asarray(retained_vids, dtype=np.int64).reshape(len(vl))
    exact_mask = (rids >= 0) & (rids < len(v0))
    reloc_idx = np.flatnonzero(~exact_mask)

    bary_tris = np.zeros(len(reloc_idx), dtype=np.int32)
    bary_w = np.zeros((len(reloc_idx), 3), dtype=np.float64)
    if len(reloc_idx) > 0 and len(t0) > 0:
        n_lod = _compute_vertex_normals(vl, tl)
        p0, p1, p2 = v0[t0[:, 0]], v0[t0[:, 1]], v0[t0[:, 2]]
        tri_c = (p0 + p1 + p2) / 3.0
        fn = np.cross(p1 - p0, p2 - p0)
        tri_n = fn / np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
        tri_reg = np.asarray(region_ids_0, dtype=np.int32)[t0[:, 0]] if (region_ids_0 is not None and len(region_ids_0) == len(v0)) else None
        k_cand = min(24, len(t0))
        for ri_pos, vi in enumerate(reloc_idx):
            pt, nv = vl[vi], n_lod[vi]
            cands = np.argpartition(np.sum((tri_c - pt[None, :]) ** 2, axis=1), k_cand - 1)[:k_cand]
            best_score, best_ti, best_b = float("inf"), int(cands[0]), (1.0, 0.0, 0.0)
            req_reg = int(region_ids_lod[vi]) if (region_ids_lod is not None and len(region_ids_lod) == len(vl)) else None
            for ti in cands:
                ndot = float(np.dot(nv, tri_n[ti]))
                reg_pen = 10.0 if (req_reg is not None and tri_reg is not None and int(tri_reg[ti]) != req_reg) else 0.0
                n_pen = 0.0 if ndot > 0.25 else (2.5 * (0.25 - ndot))
                d2, bw = _closest_point_on_tri(pt, p0[ti], p1[ti], p2[ti])
                if d2 + reg_pen + n_pen < best_score:
                    best_score, best_ti, best_b = d2 + reg_pen + n_pen, int(ti), bw
            bary_tris[ri_pos], bary_w[ri_pos] = best_ti, best_b

    names = list(relative_order) if relative_order else list(key_deltas.keys())
    out = {}
    for kname in names:
        if kname not in key_deltas:
            continue
        d0 = np.asarray(key_deltas[kname], dtype=np.float64)
        dl = np.zeros((len(vl), 3), dtype=np.float64)
        if np.any(exact_mask):
            dl[exact_mask] = d0[rids[exact_mask]]
        if len(reloc_idx) > 0 and len(t0) > 0:
            tv = t0[bary_tris]
            dl[reloc_idx] = bary_w[:, 0:1] * d0[tv[:, 0]] + bary_w[:, 1:2] * d0[tv[:, 1]] + bary_w[:, 2:3] * d0[tv[:, 2]]
        out[kname] = dl

    return out, {
        "total_lod_verts": int(len(vl)), "exact_retained_verts": int(np.count_nonzero(exact_mask)),
        "barycentric_transferred_verts": int(len(reloc_idx)), "keys_transferred": len(out),
    }


def _sample_uv_map(field_2d, uv):
    """Sample a 2D float array ``(H, W)`` at ``uv`` ``(..., 2)`` (Blender bottom-left origin)."""
    h, w = field_2d.shape
    u = np.asarray(uv[..., 0], dtype=np.float64)
    v = np.asarray(uv[..., 1], dtype=np.float64)
    u = np.where((u >= 0.0) & (u <= 1.0), u, np.mod(u, 1.0))
    v = np.where((v >= 0.0) & (v <= 1.0), v, np.mod(v, 1.0))
    return field_2d[np.clip(np.round(v * (h - 1)).astype(np.int32), 0, h - 1),
                    np.clip(np.round(u * (w - 1)).astype(np.int32), 0, w - 1)]


def _window3x3_slices(arr):
    p = np.pad(arr, 1, mode="edge")
    h, w = arr.shape
    return [p[r:r + h, c:c + w] for r in range(3) for c in range(3)]


def compute_painted_line_importance(
    num_verts, *, tris=None, corner_uv=None, base_image_rgba=None,
    vertex_colors=None, line_group_weights=None, crease_edges=None,
    sharp_edges=None, line_threshold=0.22,
):
    """Detect high-contrast painted ink lines, vertex-color boundaries, line groups & crease/sharp edges."""
    n, thr = int(num_verts), float(np.clip(line_threshold, 0.02, 0.95))
    score = np.zeros(n, dtype=np.float64)
    stats = {"texture_line_verts": 0, "vcol_line_verts": 0, "group_line_verts": 0, "crease_line_verts": 0}
    if n == 0:
        return np.zeros(0, dtype=np.float32), {**stats, "protected_verts": 0}
    t = None if tris is None else np.asarray(tris, dtype=np.int32).reshape(-1, 3)

    if base_image_rgba is not None and corner_uv is not None and t is not None and len(t) > 0:
        img = np.asarray(base_image_rgba, dtype=np.float64)
        if img.ndim == 3 and img.shape[0] >= 2 and img.shape[1] >= 2 and img.shape[2] >= 3:
            rgb = img[..., :3] / 255.0 if float(np.max(img[..., :3])) > 1.5 else img[..., :3]
            lum = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
            lp = np.pad(lum, 1, mode="edge")
            grad = np.hypot(0.5 * (lp[1:-1, 2:] - lp[1:-1, :-2]), 0.5 * (lp[2:, 1:-1] - lp[:-2, 1:-1]))
            dark_ridge = np.maximum(0.0, sum(_window3x3_slices(lum)) / 9.0 - lum)
            dil = np.maximum.reduce(_window3x3_slices(np.maximum(grad, 1.6 * dark_ridge)))
            cuv = np.asarray(corner_uv, dtype=np.float64).reshape(len(t), 3, 2)
            v_tex = np.zeros(n, dtype=np.float64)
            np.maximum.at(v_tex, t.ravel(), _sample_uv_map(dil, cuv).ravel())
            for a, b in ((0, 1), (1, 2), (2, 0)):
                mid_val = _sample_uv_map(dil, 0.5 * (cuv[:, a] + cuv[:, b]))
                np.maximum.at(v_tex, t[:, a], mid_val)
                np.maximum.at(v_tex, t[:, b], mid_val)
            tex_s = np.clip((v_tex - thr) / max(thr, 0.15), 0.0, 1.0)
            stats["texture_line_verts"] = int(np.count_nonzero(tex_s > 0.05))
            score = np.maximum(score, tex_s)

    if vertex_colors is not None and t is not None and len(t) > 0:
        vc = np.asarray(vertex_colors, dtype=np.float64)
        v_col_s = np.zeros(n, dtype=np.float64)
        c_lum = None
        if vc.ndim == 2 and vc.shape[0] == n and vc.shape[1] >= 3:
            c_lum = (0.2126 * vc[:, 0] + 0.7152 * vc[:, 1] + 0.0722 * vc[:, 2])[t]
        elif vc.ndim == 3 and vc.shape[:2] == (len(t), 3) and vc.shape[2] >= 3:
            c_lum = 0.2126 * vc[..., 0] + 0.7152 * vc[..., 1] + 0.0722 * vc[..., 2]
        if c_lum is not None:
            for a, b in ((0, 1), (1, 2), (2, 0)):
                diff = np.abs(c_lum[:, a] - c_lum[:, b])
                np.maximum.at(v_col_s, t[:, a], diff)
                np.maximum.at(v_col_s, t[:, b], diff)
            vc_norm = np.clip((v_col_s - thr) / max(thr, 0.15), 0.0, 1.0)
            stats["vcol_line_verts"] = int(np.count_nonzero(vc_norm > 0.05))
            score = np.maximum(score, vc_norm)

    if line_group_weights is not None and len(line_group_weights) == n:
        lg = np.clip(np.asarray(line_group_weights, dtype=np.float64), 0.0, 1.0)
        stats["group_line_verts"] = int(np.count_nonzero(lg > 0.05))
        score = np.maximum(score, lg)

    cr_s = np.zeros(n, dtype=np.float64)
    if crease_edges is not None and len(crease_edges) > 0:
        ce = np.asarray(crease_edges, dtype=np.float64)
        if ce.ndim == 2 and ce.shape[1] >= 2:
            v0, v1 = ce[:, 0].astype(np.int32), ce[:, 1].astype(np.int32)
            w = np.clip(ce[:, 2], 0.0, 1.0) if ce.shape[1] >= 3 else np.ones(len(ce), dtype=np.float64)
            ok = (v0 >= 0) & (v0 < n) & (v1 >= 0) & (v1 < n) & (w >= thr)
            if np.any(ok):
                np.maximum.at(cr_s, v0[ok], w[ok])
                np.maximum.at(cr_s, v1[ok], w[ok])
    if sharp_edges is not None and len(sharp_edges) > 0:
        se = np.asarray(sharp_edges, dtype=np.int32).reshape(-1, 2)
        ok = (se[:, 0] >= 0) & (se[:, 0] < n) & (se[:, 1] >= 0) & (se[:, 1] < n)
        if np.any(ok):
            cr_s[se[ok, 0]] = cr_s[se[ok, 1]] = 1.0
    stats["crease_line_verts"] = int(np.count_nonzero(cr_s > 0.05))
    out = np.clip(np.maximum(score, cr_s), 0.0, 1.0).astype(np.float32)
    stats["protected_verts"] = int(np.count_nonzero(out > 0.05))
    return out, stats


def build_line_vertex_lock(line_importance, ratio, *, lock_threshold=0.75, max_lock_fraction=0.25):
    """Build a bounded ``uint8`` vertex-lock mask for meshoptimizer so painted lines stay crisp without stalling reduction."""
    li = np.asarray(line_importance, dtype=np.float64).ravel()
    n = len(li)
    if n == 0 or not np.any(li >= lock_threshold):
        return None
    cap = int(min(max_lock_fraction, max(0.05, 0.65 * float(ratio))) * n)
    if cap <= 0:
        return None
    cand = np.flatnonzero(li >= lock_threshold)
    if len(cand) > cap:
        top = np.argpartition(li[cand], len(cand) - cap)[len(cand) - cap:]
        cand = cand[top]
    mask = np.zeros(n, dtype=np.uint8)
    mask[cand] = 1
    return mask


def _weight_signature(row, quant):
    if row is None:
        return ()
    if isinstance(row, dict):
        items = row.items()
    elif isinstance(row, np.ndarray):
        nz = np.flatnonzero(row >= 0.5 * quant)
        return tuple((int(i), int(round(float(row[i]) / quant))) for i in nz)
    else:
        items = row
    sig = []
    for gid, w in items:
        q = int(round(float(w) / quant))
        if q > 0:
            sig.append((int(gid), q))
    sig.sort()
    return tuple(sig)


def _identity_weld(pos, tris, vids):
    nv = len(pos)
    return {
        "verts": pos.copy(), "tris": tris.copy(), "retained_vids": vids.copy(),
        "split_to_welded": np.arange(nv, dtype=np.int32),
        "welded_to_split": np.arange(nv, dtype=np.int32),
        "tri_keep_mask": np.ones(len(tris), dtype=bool), "welded_count": 0,
    }


def weld_lod_vertices(
    split_verts, split_tris, split_vids=None, *, vertex_weights=None, key_deltas=None,
    pos_tol=1e-6, weight_quant=1e-4, delta_tol=1e-6,
):
    """Weld split-corner LOD vertices matching in position, quantized weights & all shape-key deltas."""
    pos = np.asarray(split_verts, dtype=np.float64).reshape(-1, 3)
    tris = np.asarray(split_tris, dtype=np.int32).reshape(-1, 3)
    nv = len(pos)
    vids = np.arange(nv, dtype=np.int64) if split_vids is None else np.asarray(split_vids, dtype=np.int64).reshape(nv)
    if nv == 0 or len(tris) == 0:
        return _identity_weld(pos, tris, vids)
    v_nrm = _compute_vertex_normals(pos, tris)

    delta_stack = None
    if key_deltas:
        mats = [np.asarray(d, dtype=np.float64) for d in key_deltas.values() if np.asarray(d).shape == (nv, 3)]
        if mats:
            delta_stack = np.stack(mats, axis=0)

    axis = np.array([0.63173131, 0.54191307, 0.55438919], dtype=np.float64)
    axis /= np.linalg.norm(axis)
    proj = pos @ axis
    order = np.argsort(proj, kind="mergesort")
    sp = proj[order]
    tol, dtol = float(max(pos_tol, 1e-12)), float(max(delta_tol, 1e-12))
    close = np.flatnonzero(np.diff(sp) <= tol)
    rep_of = np.arange(nv, dtype=np.int32)
    wsig_cache = {}

    def _wsig(vi):
        if vi not in wsig_cache:
            wsig_cache[vi] = () if vertex_weights is None else _weight_signature(vertex_weights[vi], weight_quant)
        return wsig_cache[vi]

    if len(close) > 0:
        breaks = np.flatnonzero(np.diff(close) > 1)
        starts = np.concatenate(([close[0]], close[breaks + 1]))
        ends = np.concatenate((close[breaks] + 1, [close[-1] + 1]))
        for s_idx, e_idx in zip(starts.tolist(), ends.tolist()):
            clusters = []
            for vi in sorted(int(order[k]) for k in range(s_idx, e_idx + 1)):
                matched, p_vi, vid_vi = -1, pos[vi], int(vids[vi])
                for rep in clusters:
                    if float(np.linalg.norm(p_vi - pos[rep])) > tol or float(np.dot(v_nrm[vi], v_nrm[rep])) < -0.5:
                        continue
                    if vid_vi >= 0 and vid_vi == int(vids[rep]):
                        matched = rep
                        break
                    if _wsig(vi) != _wsig(rep):
                        continue
                    if delta_stack is not None and float(np.max(np.linalg.norm(delta_stack[:, vi] - delta_stack[:, rep], axis=1))) > dtol:
                        continue
                    matched = rep
                    break
                if matched >= 0:
                    rep_of[vi] = matched
                else:
                    clusters.append(vi)

    while True:
        new_t = rep_of[tris]
        valid = (new_t[:, 0] != new_t[:, 1]) & (new_t[:, 1] != new_t[:, 2]) & (new_t[:, 2] != new_t[:, 0])
        seen_faces, unweld = {}, set()
        for ti in np.flatnonzero(valid).tolist():
            fkey = tuple(sorted((int(new_t[ti, 0]), int(new_t[ti, 1]), int(new_t[ti, 2]))))
            if (prev := seen_faces.get(fkey)) is None:
                seen_faces[fkey] = ti; continue
            sa, sb = set(tris[prev].tolist()), set(tris[ti].tolist())
            if sa == sb:
                continue
            cands = [v for v in sb - sa if rep_of[v] != v] or [v for v in sa - sb if rep_of[v] != v]
            unweld.update(cands or [v for v in sb if rep_of[v] != v] or [v for v in sa if rep_of[v] != v])
        if not unweld:
            break
        for v in unweld:
            rep_of[v] = v
    keep = np.zeros(len(tris), dtype=bool)
    if seen_faces:
        keep[list(seen_faces.values())] = True
    kept_t = new_t[keep]
    if len(kept_t) == 0:
        return _identity_weld(pos, tris, vids)

    used_reps, inv = np.unique(kept_t.ravel(), return_inverse=True)
    welded_to_split = used_reps.astype(np.int32)
    rep_to_new = np.full(nv, -1, dtype=np.int32)
    rep_to_new[used_reps] = np.arange(len(used_reps), dtype=np.int32)
    return {
        "verts": pos[welded_to_split].copy(), "tris": inv.reshape(-1, 3).astype(np.int32),
        "retained_vids": vids[welded_to_split].copy(), "split_to_welded": rep_to_new[rep_of],
        "welded_to_split": welded_to_split, "tri_keep_mask": keep,
        "welded_count": int(nv - len(welded_to_split)),
    }


def simplify_mesh_fallback_numpy(verts, tris, ratio, *, importance=None, lock_mask=None):
    """Pure-NumPy importance/lock-aware vertex clustering fallback returning ``(lod_v, lod_t, retained_vids)``."""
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
    locked = np.zeros(len(v), dtype=bool) if lock_mask is None else (np.asarray(lock_mask) > 0)

    # Protected high-morph/line vertices use 2x finer quantization; locked vertices stay exact!
    cell_scale = np.where(imp > 0.35, cells_per_axis * 2.0, float(cells_per_axis))
    q = np.floor(((v - vmin[None, :]) / span[None, :]) * cell_scale[:, None]).astype(np.int64)
    q_tag = np.where(imp > 0.35, 1, 0).astype(np.int64)

    buckets = {}
    remap = np.empty(len(v), dtype=np.int32)
    rep_vids = []
    for vi in range(len(v)):
        if locked[vi]:
            bid = len(rep_vids)
            rep_vids.append(vi)
            remap[vi] = bid
            continue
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


def build_fallback_payload(ext, ratio, morph_imp, line_imp, protect_lines):
    """Build split-corner LOD payload via NumPy fallback (or identity pass when ``ratio >= 0.995``)."""
    if float(ratio) >= 0.995:
        return {
            "verts": ext["verts"].copy(), "tris": ext["tris"].copy(), "vids": np.arange(len(ext["verts"]), dtype=np.int64),
            "corner_nrm": ext["corner_nrm"].copy(), "uv_layers": ext["uv_layers"],
            "corner_colors": ext["corner_colors"], "tri_mat": ext["mat_idx"].copy(), "locked_verts": 0,
        }, "identity_welded"
    comb = np.maximum(morph_imp, line_imp) if (protect_lines and line_imp is not None) else morph_imp
    lock = build_line_vertex_lock(line_imp, ratio) if (protect_lines and line_imp is not None) else None
    lv, lt, lvids = simplify_mesh_fallback_numpy(ext["verts"], ext["tris"], ratio, importance=comb, lock_mask=lock)
    nv = len(ext["verts"])
    v_cnt = np.zeros(nv, dtype=np.float64); np.add.at(v_cnt, ext["tris"].ravel(), 1.0)
    denom = np.maximum(v_cnt[:, None], 1.0)
    def _avg(arr, dim):
        s = np.zeros((nv, dim), dtype=np.float64); np.add.at(s, ext["tris"].ravel(), arr.reshape(-1, dim))
        return (s / denom).astype(np.float32)[lvids[lt]]
    v_mat = np.zeros(nv, dtype=np.int32); v_mat[ext["tris"].ravel()] = np.repeat(ext["mat_idx"], 3)
    return {
        "verts": lv, "tris": lt, "vids": lvids, "corner_nrm": None,
        "uv_layers": [{**u, "corner_uv": _avg(u["corner_uv"], 2)} for u in ext["uv_layers"]],
        "corner_colors": [{**c, "corner_rgba": _avg(c["corner_rgba"], 4)} for c in ext["corner_colors"]],
        "tri_mat": v_mat[lvids[lt[:, 0]]] if len(lt) > 0 else None,
        "locked_verts": int(np.count_nonzero(lock)) if lock is not None else 0,
    }, "numpy_cluster_fallback"


def weld_lod_payload(ext, payload):
    """Apply expression-safe vertex welding to a split-corner LOD payload, keeping per-corner attrs aligned."""
    sv, st, svids = payload["verts"], payload["tris"], payload["vids"]
    split_w = [ext["vert_weights"][vi] if 0 <= vi < len(ext["vert_weights"]) else () for vi in svids.tolist()]
    valid_v = (svids >= 0) & (svids < len(ext["verts"]))
    safe_v = np.where(valid_v, svids, 0)
    split_kd = {k: np.where(valid_v[:, None], d[safe_v], 0.0) for k, d in ext["key_deltas"].items()}
    wres = weld_lod_vertices(sv, st, svids, vertex_weights=split_w, key_deltas=split_kd)
    keep = wres["tri_keep_mask"]
    return {
        "verts": wres["verts"], "tris": wres["tris"], "vids": wres["retained_vids"],
        "corner_nrm": None if payload["corner_nrm"] is None else payload["corner_nrm"][keep],
        "uv_layers": [{**u, "corner_uv": u["corner_uv"][keep]} for u in payload["uv_layers"]],
        "corner_colors": [{**c, "corner_rgba": c["corner_rgba"][keep]} for c in payload["corner_colors"]],
        "tri_mat": None if payload["tri_mat"] is None else payload["tri_mat"][keep],
        "locked_verts": int(payload.get("locked_verts", 0)),
        "welded_count": int(wres["welded_count"]),
    }
