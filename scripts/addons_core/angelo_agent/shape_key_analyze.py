# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy float64 shape key delta analysis and bounded chunked streaming verification.

Zero ``bpy`` dependency: safe for host unit tests, preflight analysis, and embedded Blender runtime.
Classification helpers are re-exported from ``shape_key_classify``; preset helpers from ``shape_key_presets``.
"""

from bisect import bisect_left, bisect_right
import math

import numpy as np

from .shape_key_classify import (  # noqa: F401 (public re-exports)
    CATEGORIES, CATEGORY_ORDER, categorize_keys, category_counts,
    classify_shape_key, compare_key_lists, filter_keys,
)
from .shape_key_presets import (  # noqa: F401 (public re-exports)
    MAX_PRESET_BYTES, MAX_PRESET_KEYS, PRESET_MAX_VALUE, PRESET_MIN_VALUE, PRESET_SCHEMA,
    diff_preset, parse_preset, serialize_preset,
)

MAX_SHAPE_KEY_WORK = 20_000_000
MAX_PAIR_CHECKS = 4096
_CHUNK_VERTS = 16384
_PROBE_COUNT = 16


class ShapeKeyBudgetError(ValueError):
    """Raised when shape key geometry analysis exceeds bounded work or comparison budgets."""


def _as_key_arrays(basis_co, key_cos, names=None):
    basis = np.asarray(basis_co, dtype=np.float64)
    if basis.ndim != 2 or basis.shape[1] != 3:
        raise ValueError("basis_co must have shape (N, 3)")
    if basis.size and not np.isfinite(basis).all():
        raise ValueError("basis_co coordinates must be finite")
    num_verts = basis.shape[0]
    if isinstance(key_cos, dict):
        key_names = list(key_cos.keys()) if names is None else list(names)
        if not key_names:
            return basis, [], np.empty((0, num_verts, 3), dtype=np.float64)
        rows = []
        for k in key_names:
            arr = np.asarray(key_cos[k], dtype=np.float64)
            if arr.ndim != 2 or arr.shape != (num_verts, 3):
                raise ValueError("key_cos[%r] must have shape (%d, 3)" % (k, num_verts))
            if arr.size and not np.isfinite(arr).all():
                raise ValueError("Shape key %r coordinates must be finite" % k)
            rows.append(arr)
        stacked = np.stack(rows, axis=0)
    else:
        stacked = np.asarray(key_cos, dtype=np.float64)
        if stacked.ndim == 1 and stacked.size == 0 and (names is None or len(names) == 0):
            return basis, [], np.empty((0, num_verts, 3), dtype=np.float64)
        if stacked.ndim != 3 or stacked.shape[2] != 3:
            raise ValueError("key_cos array must have shape (K, N, 3)")
        if stacked.shape[1] != num_verts:
            raise ValueError("key_cos vertex count must match basis_co vertex count")
        key_names = list(names) if names is not None else [f"Key_{i}" for i in range(stacked.shape[0])]
        if len(key_names) != stacked.shape[0]:
            raise ValueError("names length must match key_cos first dimension")
        if stacked.size and not np.isfinite(stacked).all():
            raise ValueError("Shape key coordinates must be finite")
    return basis, key_names, stacked


def _group_direct_duplicates(non_empty, rms_vals, max_vals, mean_deltas, probes, key_names, dup_eps,
                             pair_diff_sq_fn, *, meta_keys=None):
    """Non-transitive keeper-first duplicate grouping with exact float64 direct verification."""
    priority = sorted(non_empty, key=lambda idx: (CATEGORY_ORDER.get(classify_shape_key(key_names[idx]), 99), idx))
    rms_order = sorted(non_empty, key=lambda idx: float(rms_vals[idx]))
    rms_sorted = [float(rms_vals[idx]) for idx in rms_order]
    tol = dup_eps * (1.0 + 1e-9) + 1e-12
    tol_sq = tol * tol
    dup_eps_sq = dup_eps * dup_eps

    assigned, groups, exact_pairs = set(), [], set()
    for keep_idx in priority:
        if keep_idx in assigned:
            continue
        rms_k, max_k, mean_k = float(rms_vals[keep_idx]), float(max_vals[keep_idx]), mean_deltas[keep_idx]
        probe_k = probes[keep_idx] if probes is not None else None
        meta_k = meta_keys[keep_idx] if meta_keys is not None else None
        lo = bisect_left(rms_sorted, rms_k - tol)
        hi = bisect_right(rms_sorted, rms_k + tol)
        dups, group_max_diff = [], 0.0
        for pos in range(lo, hi):
            cand_idx = rms_order[pos]
            if cand_idx == keep_idx or cand_idx in assigned:
                continue
            if meta_keys is not None and meta_keys[cand_idx] != meta_k:
                continue
            if abs(float(max_vals[cand_idx]) - max_k) > tol:
                continue
            mdiff = mean_deltas[cand_idx] - mean_k
            if float(np.dot(mdiff, mdiff)) > tol_sq:
                continue
            if probe_k is not None:
                pdiff = probes[cand_idx] - probe_k
                if float(np.einsum("ij,ij->i", pdiff, pdiff).max()) > tol_sq:
                    continue
            max_diff_sq = pair_diff_sq_fn(keep_idx, cand_idx)
            if max_diff_sq <= dup_eps_sq:
                dups.append(cand_idx)
                group_max_diff = max(group_max_diff, math.sqrt(max_diff_sq))
                exact_pairs.add((min(keep_idx, cand_idx), max(keep_idx, cand_idx)))
        if dups:
            assigned.add(keep_idx)
            assigned.update(dups)
            dups.sort()
            groups.append({
                "keep": key_names[keep_idx],
                "duplicates": [key_names[i] for i in dups],
                "max_diff": group_max_diff,
                "_keep_idx": keep_idx,
            })
    groups.sort(key=lambda g: g.pop("_keep_idx"))
    return groups, exact_pairs


def _detect_cosine_relations(deltas, non_empty, key_names, exact_pairs, near_dup_cosine):
    near, opposite = [], []
    flat = deltas[non_empty].reshape(len(non_empty), -1)
    norms = np.linalg.norm(flat, axis=1)
    unit = np.zeros_like(flat)
    valid = norms > 0
    unit[valid] = flat[valid] / norms[valid, None]
    sim = unit @ unit.T
    for a in range(len(non_empty)):
        ia = non_empty[a]
        for b in range(a + 1, len(non_empty)):
            ib = non_empty[b]
            if (min(ia, ib), max(ia, ib)) in exact_pairs:
                continue
            cos = float(sim[a, b])
            if cos >= near_dup_cosine:
                ratio = float(norms[b] / norms[a]) if norms[a] > 0 else 0.0
                near.append({"a": key_names[ia], "b": key_names[ib], "cosine": cos, "scale_ratio": ratio})
            elif cos <= -near_dup_cosine:
                opposite.append({"a": key_names[ia], "b": key_names[ib], "cosine": cos})
    return near, opposite


def _chunked_delta_stats(basis, key_co, ref_co, eps_sq, probe_idx):
    """Compute float64 displacement stats for one key in bounded vertex chunks."""
    num_verts = basis.shape[0]
    if num_verts == 0:
        return 0.0, 0.0, 0, None, np.zeros(3, dtype=np.float64), None
    max_sq, sum_sq, affected = 0.0, 0.0, 0
    sum_delta = np.zeros(3, dtype=np.float64)
    bmin, bmax = None, None
    for start in range(0, num_verts, _CHUNK_VERTS):
        end = min(start + _CHUNK_VERTS, num_verts)
        d = np.asarray(key_co[start:end], dtype=np.float64) - np.asarray(ref_co[start:end], dtype=np.float64)
        if not np.isfinite(d).all():
            raise ValueError("Shape key coordinates must be finite")
        sq = np.einsum("ij,ij->i", d, d)
        cmax = float(sq.max())
        if cmax > max_sq:
            max_sq = cmax
        sum_sq += float(sq.sum())
        sum_delta += d.sum(axis=0)
        mask = sq > eps_sq
        cnt = int(mask.sum())
        if cnt:
            affected += cnt
            pts = basis[start:end][mask]
            lo, hi = pts.min(axis=0), pts.max(axis=0)
            bmin = lo if bmin is None else np.minimum(bmin, lo)
            bmax = hi if bmax is None else np.maximum(bmax, hi)
    bbox = [bmin.tolist(), bmax.tolist()] if bmin is not None else None
    probe = (np.asarray(key_co[probe_idx], dtype=np.float64)
             - np.asarray(ref_co[probe_idx], dtype=np.float64)) if probe_idx is not None else None
    return math.sqrt(max_sq), math.sqrt(sum_sq / num_verts), affected, bbox, sum_delta / num_verts, probe


def analyze_key_stream(basis_co, key_names, read_key_co, *, rel_indices=None, metadata=None,
                       empty_epsilon=1e-5, dup_epsilon=1e-5, max_work=MAX_SHAPE_KEY_WORK,
                       max_pair_checks=MAX_PAIR_CHECKS, compute_raw_duplicates=False):
    """Streaming O(N + K) float64 shape key delta analysis with bounded work and pair budgets."""
    basis = np.asarray(basis_co, dtype=np.float64)
    if basis.ndim != 2 or basis.shape[1] != 3:
        raise ValueError("basis_co must have shape (N, 3)")
    if basis.size and not np.isfinite(basis).all():
        raise ValueError("basis_co coordinates must be finite")
    key_names = list(key_names)
    num_keys, num_verts = len(key_names), basis.shape[0]
    if rel_indices is not None and len(rel_indices) != num_keys:
        raise ValueError("rel_indices length must match key_names")
    if metadata is not None and len(metadata) != num_keys:
        raise ValueError("metadata length must match key_names")
    work_used = num_keys * num_verts
    if work_used > max_work:
        raise ShapeKeyBudgetError("Shape key geometry analysis exceeds work budget (%d > %d)" % (work_used, max_work))

    eps_sq = float(empty_epsilon) * float(empty_epsilon)
    probe_idx = np.linspace(0, num_verts - 1, min(_PROBE_COUNT, num_verts), dtype=np.int64) if num_verts > 0 else None
    per_key, empty_keys, non_empty = [], [], []
    rms_vals = np.zeros(num_keys, dtype=np.float64)
    max_vals = np.zeros(num_keys, dtype=np.float64)
    mean_deltas = np.zeros((num_keys, 3), dtype=np.float64)
    probes = np.zeros((num_keys, len(probe_idx), 3), dtype=np.float64) if probe_idx is not None else None

    def _ref_for(idx):
        rel = rel_indices[idx] if rel_indices is not None else -1
        if rel is None or rel < 0:
            return basis
        if rel == idx:
            return None
        return read_key_co(rel)

    for i in range(num_keys):
        key_co = read_key_co(i)
        rel = rel_indices[i] if rel_indices is not None else -1
        if rel is not None and rel >= 0 and rel != i:
            key_co = np.array(key_co, copy=True)
        ref_co = _ref_for(i)
        if ref_co is None:
            if key_co.size and not np.isfinite(key_co).all():
                raise ValueError("Shape key %r coordinates must be finite" % key_names[i])
            max_disp, rms_disp, affected, bbox = 0.0, 0.0, 0, None
            mean_d = np.zeros(3, dtype=np.float64)
            probe = np.zeros((len(probe_idx), 3), dtype=np.float64) if probe_idx is not None else None
        else:
            max_disp, rms_disp, affected, bbox, mean_d, probe = _chunked_delta_stats(
                basis, key_co, ref_co, eps_sq, probe_idx)
        rms_vals[i], max_vals[i], mean_deltas[i] = rms_disp, max_disp, mean_d
        if probes is not None and probe is not None:
            probes[i] = probe
        is_empty = max_disp <= empty_epsilon
        per_key.append({
            "name": key_names[i], "category": classify_shape_key(key_names[i]),
            "max_disp": max_disp, "rms_disp": rms_disp, "affected_verts": affected,
            "bbox": bbox, "is_empty": is_empty,
        })
        (empty_keys.append(key_names[i]) if is_empty else non_empty.append(i))

    pair_checks = 0
    keep_cache = [None, None]  # [keep_idx, delta_f64]

    def _pair_diff_sq(idx_a, idx_b):
        nonlocal pair_checks, work_used
        pair_checks += 1
        work_used += num_verts
        if pair_checks > max_pair_checks or work_used > max_work:
            raise ShapeKeyBudgetError("Shape key duplicate verification exceeded comparison budget")
        if num_verts == 0:
            return 0.0
        if keep_cache[0] != idx_a:
            kco = read_key_co(idx_a)
            rel_a = rel_indices[idx_a] if rel_indices is not None else -1
            if rel_a is not None and rel_a >= 0 and rel_a != idx_a:
                kco = np.array(kco, copy=True)
            rco = _ref_for(idx_a)
            keep_cache[0] = idx_a
            keep_cache[1] = (np.zeros((num_verts, 3), dtype=np.float64) if rco is None
                             else np.asarray(kco, dtype=np.float64) - np.asarray(rco, dtype=np.float64))
        da_all = keep_cache[1]
        kb = read_key_co(idx_b)
        rel_b = rel_indices[idx_b] if rel_indices is not None else -1
        if rel_b is not None and rel_b >= 0 and rel_b != idx_b:
            kb = np.array(kb, copy=True)
        rb = _ref_for(idx_b)
        max_sq = 0.0
        for start in range(0, num_verts, _CHUNK_VERTS):
            end = min(start + _CHUNK_VERTS, num_verts)
            db = (np.zeros((end - start, 3), dtype=np.float64) if rb is None
                  else np.asarray(kb[start:end], dtype=np.float64) - np.asarray(rb[start:end], dtype=np.float64))
            diff = da_all[start:end] - db
            cmax = float(np.einsum("ij,ij->i", diff, diff).max())
            if cmax > max_sq:
                max_sq = cmax
        return max_sq

    dup_groups, _ = _group_direct_duplicates(
        non_empty, rms_vals, max_vals, mean_deltas, probes, key_names, float(dup_epsilon),
        _pair_diff_sq, meta_keys=metadata)
    raw_groups = None
    if compute_raw_duplicates and metadata is not None:
        raw_groups, _ = _group_direct_duplicates(
            non_empty, rms_vals, max_vals, mean_deltas, probes, key_names, float(dup_epsilon),
            _pair_diff_sq, meta_keys=None)

    result = {
        "key_count": num_keys, "vertex_count": num_verts, "keys": per_key,
        "categories": category_counts(key_names), "empty_keys": empty_keys,
        "duplicate_groups": dup_groups, "near_duplicate_pairs": [], "opposite_pairs": [],
    }
    if raw_groups is not None:
        result["raw_duplicate_groups"] = raw_groups
    return result


def analyze_key_deltas(basis_co, key_cos, names=None, *, empty_epsilon=1e-5, dup_epsilon=1e-5,
                       detect_near_duplicates=False, near_dup_cosine=0.999,
                       relative_keys=None, metadata=None):
    """Vectorized float64 NumPy analysis of shape key displacements, empty keys, and direct duplicates."""
    basis, key_names, coords = _as_key_arrays(basis_co, key_cos, names)
    num_keys, num_verts = coords.shape[0], basis.shape[0]
    name_to_idx = {n: i for i, n in enumerate(key_names)}
    rel_indices = None
    if relative_keys is not None:
        if len(relative_keys) != num_keys:
            raise ValueError("relative_keys length must match key_names")
        rel_indices = [name_to_idx.get(r, -1) if r is not None else -1 for r in relative_keys]
    if metadata is not None and len(metadata) != num_keys:
        raise ValueError("metadata length must match key_names")

    eps_sq = float(empty_epsilon) * float(empty_epsilon)
    deltas = np.empty((num_keys, num_verts, 3), dtype=np.float64)
    for i in range(num_keys):
        rel = rel_indices[i] if rel_indices is not None else -1
        if rel == i:
            deltas[i].fill(0.0)
        elif rel >= 0:
            np.subtract(coords[i], coords[rel], out=deltas[i])
        else:
            np.subtract(coords[i], basis, out=deltas[i])

    per_key, empty_keys, non_empty = [], [], []
    rms_vals = np.zeros(num_keys, dtype=np.float64)
    max_vals = np.zeros(num_keys, dtype=np.float64)
    mean_deltas = np.zeros((num_keys, 3), dtype=np.float64)
    probe_idx = np.linspace(0, num_verts - 1, min(_PROBE_COUNT, num_verts), dtype=np.int64) if num_verts > 0 else None
    probes = deltas[:, probe_idx, :] if (probe_idx is not None and num_keys > 0) else None

    for i in range(num_keys):
        d = deltas[i]
        if num_verts > 0:
            sq = np.einsum("ij,ij->i", d, d)
            max_disp = math.sqrt(float(sq.max()))
            rms_disp = math.sqrt(float(sq.mean()))
            mask = sq > eps_sq
            affected = int(mask.sum())
            if affected > 0:
                pts = basis[mask]
                bbox = [pts.min(axis=0).tolist(), pts.max(axis=0).tolist()]
            else:
                bbox = None
            mean_deltas[i] = d.mean(axis=0)
        else:
            max_disp, rms_disp, affected, bbox = 0.0, 0.0, 0, None
        rms_vals[i], max_vals[i] = rms_disp, max_disp
        is_empty = max_disp <= empty_epsilon
        per_key.append({
            "name": key_names[i], "category": classify_shape_key(key_names[i]),
            "max_disp": max_disp, "rms_disp": rms_disp, "affected_verts": affected,
            "bbox": bbox, "is_empty": is_empty,
        })
        (empty_keys.append(key_names[i]) if is_empty else non_empty.append(i))

    def _pair_diff_sq(idx_a, idx_b):
        if num_verts == 0:
            return 0.0
        diff = deltas[idx_a] - deltas[idx_b]
        return float(np.einsum("ij,ij->i", diff, diff).max())

    dup_groups, exact_pairs = _group_direct_duplicates(
        non_empty, rms_vals, max_vals, mean_deltas, probes, key_names, float(dup_epsilon),
        _pair_diff_sq, meta_keys=metadata)
    near, opposite = ([], [])
    if detect_near_duplicates and len(non_empty) >= 2 and num_verts > 0:
        near, opposite = _detect_cosine_relations(deltas, non_empty, key_names, exact_pairs, near_dup_cosine)

    return {
        "key_count": num_keys, "vertex_count": num_verts, "keys": per_key,
        "categories": category_counts(key_names), "empty_keys": empty_keys,
        "duplicate_groups": dup_groups, "near_duplicate_pairs": near, "opposite_pairs": opposite,
    }
