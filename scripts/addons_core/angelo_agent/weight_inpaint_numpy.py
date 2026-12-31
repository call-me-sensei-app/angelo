# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy cotangent Laplacian builder & matrix-free Jacobi-PCG reference harmonic solver.

Matches ``angelo_weight_cotangent_graph_v1`` and ``angelo_weight_inpaint_v1`` numerically to
``<= 1e-6`` so host unit tests without the compiled shared library verify identical mathematics.
"""

import time

import numpy as np

CONSTRAINT_UNKNOWN = 0
CONSTRAINT_HARD = 1
CONSTRAINT_SOFT = 2


def build_cotangent_graph_numpy(verts_xyz, tris_ijk):
    """Pure-NumPy positive clamped cotangent Laplacian edges + barycentric mass matching C++ ABI."""
    v = np.ascontiguousarray(verts_xyz, dtype=np.float64).reshape(-1, 3)
    t = np.ascontiguousarray(tris_ijk, dtype=np.int32).reshape(-1, 3)
    n = len(v)
    if n == 0 or len(t) == 0:
        return (
            np.zeros((0, 2), dtype=np.int32),
            np.zeros(0, dtype=np.float64),
            np.zeros(n, dtype=np.float64),
        )
    if not np.all(np.isfinite(v)):
        raise ValueError("Non-finite vertex coordinates in cotangent graph construction")

    diag = max(float(np.linalg.norm(v.max(axis=0) - v.min(axis=0))), 1e-6)
    eps_area2 = 1e-14 * diag * diag

    i0, i1, i2 = t[:, 0], t[:, 1], t[:, 2]
    non_deg = (i0 != i1) & (i1 != i2) & (i2 != i0)
    t = t[non_deg]
    if len(t) == 0:
        return (
            np.zeros((0, 2), dtype=np.int32),
            np.zeros(0, dtype=np.float64),
            np.zeros(n, dtype=np.float64),
        )
    i0, i1, i2 = t[:, 0], t[:, 1], t[:, 2]
    p0, p1, p2 = v[i0], v[i1], v[i2]
    e01 = p1 - p0
    e02 = p2 - p0
    e12 = p2 - p1

    cross = np.cross(e01, e02)
    dbl_area = np.linalg.norm(cross, axis=1)
    good = dbl_area > eps_area2
    mass = np.zeros(n, dtype=np.float64)
    if not np.any(good):
        return (
            np.zeros((0, 2), dtype=np.int32),
            np.zeros(0, dtype=np.float64),
            mass,
        )

    i0, i1, i2 = i0[good], i1[good], i2[good]
    e01, e02, e12 = e01[good], e02[good], e12[good]
    da = dbl_area[good]
    tm = da / 6.0
    np.add.at(mass, i0, tm)
    np.add.at(mass, i1, tm)
    np.add.at(mass, i2, tm)

    inv2a = 0.5 / da
    dot0 = np.sum(e01 * e02, axis=1)
    dot1 = -np.sum(e01 * e12, axis=1)
    dot2 = np.sum(e02 * e12, axis=1)
    c12 = dot0 * inv2a
    c20 = dot1 * inv2a
    c01 = dot2 * inv2a
    if not (np.all(np.isfinite(c12)) and np.all(np.isfinite(c20)) and np.all(np.isfinite(c01))):
        raise ValueError("Non-finite half-cotangent encountered in cotangent graph construction")

    u_all = np.concatenate([i1, i2, i0])
    v_all = np.concatenate([i2, i0, i1])
    c_all = np.concatenate([c12, c20, c01])
    lo = np.minimum(u_all, v_all).astype(np.int64)
    hi = np.maximum(u_all, v_all).astype(np.int64)
    keys = (lo << 32) | hi
    order = np.argsort(keys, kind="mergesort")
    ks = keys[order]
    cs = c_all[order]
    starts = np.concatenate(([0], np.flatnonzero(ks[1:] != ks[:-1]) + 1))
    u_keys = ks[starts]
    u_vals = np.clip(np.add.reduceat(cs, starts), 0.0, 1e4)

    pos = u_vals[u_vals > 1e-12]
    if len(pos):
        mid = len(pos) // 2
        eps_floor = max(1e-7, 1e-3 * float(np.partition(pos, mid)[mid]))
    else:
        eps_floor = 1e-4
    u_vals = np.maximum(u_vals, eps_floor)

    edges = np.column_stack([(u_keys >> 32).astype(np.int32), (u_keys & 0xFFFFFFFF).astype(np.int32)])
    return np.ascontiguousarray(edges, dtype=np.int32), np.ascontiguousarray(u_vals, dtype=np.float64), mass


def dense_anchors_to_csr(sample_weights, constraint_kind, min_val=1e-12):
    """Pack anchor rows of ``sample_weights (N, B)`` into canonical CSR arrays for the solver."""
    sw = np.asarray(sample_weights, dtype=np.float64)
    ck = np.asarray(constraint_kind, dtype=np.uint8).reshape(-1)
    n, _nb = sw.shape
    offsets = np.zeros(n + 1, dtype=np.int32)
    bones_chunks = []
    vals_chunks = []
    total = 0
    for i in range(n):
        if ck[i] != CONSTRAINT_UNKNOWN:
            row = sw[i]
            nz = np.flatnonzero(row > min_val)
            if len(nz):
                vals = row[nz]
                s = float(np.sum(vals))
                if s > 1e-12:
                    bones_chunks.append(nz.astype(np.int32))
                    vals_chunks.append((vals / s).astype(np.float64))
                    total += len(nz)
        offsets[i + 1] = total
    if bones_chunks:
        bones = np.ascontiguousarray(np.concatenate(bones_chunks), dtype=np.int32)
        vals = np.ascontiguousarray(np.concatenate(vals_chunks), dtype=np.float64)
    else:
        bones = np.zeros(0, dtype=np.int32)
        vals = np.zeros(0, dtype=np.float64)
    return offsets, bones, vals


def _connected_components_anchored(n, edges, edge_w, ck):
    """Return ``(component_count, unanchored_component_count)`` over positive-conductance edges."""
    parent = np.arange(n, dtype=np.int32)

    def _find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for idx in range(len(edges)):
        if edge_w[idx] <= 0.0:
            continue
        u, v = int(edges[idx, 0]), int(edges[idx, 1])
        if u != v:
            ru, rv = _find(u), _find(v)
            if ru != rv:
                if ru < rv:
                    parent[rv] = ru
                else:
                    parent[ru] = rv

    roots = np.array([_find(i) for i in range(n)], dtype=np.int32)
    uniq = np.unique(roots)
    anchored_roots = set(roots[ck != CONSTRAINT_UNKNOWN].tolist())
    unanchored = sum(1 for r in uniq.tolist() if r not in anchored_roots)
    return int(len(uniq)), int(unanchored)


def solve_harmonic_numpy(
    n_verts,
    edge_vertices,
    edge_weights,
    constraint_kind,
    constraint_strength,
    sample_offsets,
    sample_bones,
    sample_weights,
    n_bones,
    *,
    max_iters=3000,
    rel_tol=1e-8,
):
    """Pure-NumPy matrix-free Jacobi-PCG reference solver matching ``angelo_weight_inpaint_v1``."""
    t0 = time.perf_counter()
    n = int(n_verts)
    nb = int(n_bones)
    out = np.zeros((n, nb), dtype=np.float64)
    if n == 0 or nb == 0:
        return out, {"backend": "NUMPY", "unknown_count": 0, "maximum_residual": 0.0, "maximum_partition_error": 0.0}

    edges = np.ascontiguousarray(edge_vertices, dtype=np.int32).reshape(-1, 2) if len(edge_vertices) else np.zeros((0, 2), dtype=np.int32)
    ew = np.ascontiguousarray(edge_weights, dtype=np.float64).reshape(-1)
    if len(ew) != len(edges):
        raise ValueError(f"Edge and weight counts differ ({len(edges)} vs {len(ew)})")
    if len(edges) and (int(edges.min()) < 0 or int(edges.max()) >= n):
        raise ValueError("Edge vertex index out of range")
    if len(ew) and (not np.all(np.isfinite(ew)) or np.any(ew < 0.0)):
        raise ValueError("Edge weights must be finite and non-negative")
    ck = np.ascontiguousarray(constraint_kind, dtype=np.uint8).reshape(n)
    if n > 0 and int(ck.max()) > 2:
        raise ValueError("Invalid constraint_kind value")
    cs = np.ascontiguousarray(constraint_strength, dtype=np.float64).reshape(n) if constraint_strength is not None else np.zeros(n, dtype=np.float64)
    if len(cs) and not np.all(np.isfinite(cs)):
        raise ValueError("constraint_strength must be finite")

    comp_cnt, unanchored_cnt = _connected_components_anchored(n, edges, ew, ck)
    if unanchored_cnt > 0:
        raise ValueError(f"Unanchored component detected ({unanchored_cnt} of {comp_cnt} components have no anchors)")

    so_arr = np.asarray(sample_offsets, dtype=np.int32).reshape(n + 1)
    sb_arr = np.asarray(sample_bones, dtype=np.int32).reshape(-1)
    sw_arr = np.asarray(sample_weights, dtype=np.float64).reshape(-1)
    if len(sb_arr) != len(sw_arr):
        raise ValueError("CSR sample_bones and sample_weights lengths differ")
    anchors = np.zeros((n, nb), dtype=np.float64)
    for i in range(n):
        if ck[i] != CONSTRAINT_UNKNOWN:
            o0, o1 = int(so_arr[i]), int(so_arr[i + 1])
            if o0 < 0 or o1 > len(sb_arr) or o1 <= o0:
                raise ValueError(f"Anchored vertex {i} has invalid or empty CSR sample range")
            bs = sb_arr[o0:o1]
            ws = sw_arr[o0:o1]
            if int(bs.min()) < 0 or int(bs.max()) >= nb:
                raise ValueError(f"Anchored vertex {i} has out-of-range bone index")
            if not np.all(np.isfinite(ws)) or np.any(ws < 0.0):
                raise ValueError(f"Anchored vertex {i} contains negative or non-finite sample weight")
            s = float(np.sum(ws))
            if not np.isfinite(s) or s <= 1e-12:
                raise ValueError(f"Anchored vertex {i} has zero or non-finite sample weight sum")
            np.add.at(anchors[i], bs, ws / s)

    hard_mask = ck == CONSTRAINT_HARD
    out[hard_mask] = anchors[hard_mask]
    solve_verts = np.flatnonzero(~hard_mask)
    ns = len(solve_verts)
    unknown_cnt = int(np.count_nonzero(ck == CONSTRAINT_UNKNOWN))
    soft_cnt = int(np.count_nonzero(ck == CONSTRAINT_SOFT))
    if ns == 0:
        rsums = np.sum(out, axis=1)
        max_pe = float(np.max(np.abs(rsums - 1.0)))
        if not np.all(np.isfinite(out)) or float(np.min(out)) < -1e-4 or max_pe > 1e-4:
            raise RuntimeError(f"NumPy all-hard anchor validation failed (partition_err={max_pe:.3e})")
        return out, {
            "backend": "NUMPY", "unknown_count": 0, "soft_anchor_count": 0,
            "component_count": comp_cnt, "unanchored_component_count": 0,
            "maximum_residual": 0.0, "minimum_weight": float(np.min(out)),
            "maximum_partition_error": max_pe,
            "solve_ms": (time.perf_counter() - t0) * 1000.0,
        }

    sid = np.full(n, -1, dtype=np.int32)
    sid[solve_verts] = np.arange(ns, dtype=np.int32)

    pos_e = (ew > 0.0) & (edges[:, 0] != edges[:, 1]) if len(edges) else np.zeros(0, dtype=bool)
    e_u = edges[pos_e, 0] if np.any(pos_e) else np.zeros(0, dtype=np.int32)
    e_v = edges[pos_e, 1] if np.any(pos_e) else np.zeros(0, dtype=np.int32)
    e_c = ew[pos_e] if np.any(pos_e) else np.zeros(0, dtype=np.float64)

    su, sv = sid[e_u], sid[e_v]
    both_s = (su >= 0) & (sv >= 0)
    iu, iv, ic = su[both_s], sv[both_s], e_c[both_s]

    diag = np.zeros(ns, dtype=np.float64)
    if len(ic):
        np.add.at(diag, iu, ic)
        np.add.at(diag, iv, ic)

    rhs = np.zeros((ns, nb), dtype=np.float64)
    u_only = (su >= 0) & (sv < 0)
    if np.any(u_only):
        np.add.at(diag, su[u_only], e_c[u_only])
        np.add.at(rhs, su[u_only], e_c[u_only, None] * anchors[e_v[u_only]])
    v_only = (sv >= 0) & (su < 0)
    if np.any(v_only):
        np.add.at(diag, sv[v_only], e_c[v_only])
        np.add.at(rhs, sv[v_only], e_c[v_only, None] * anchors[e_u[v_only]])

    soft_local = ck[solve_verts] == CONSTRAINT_SOFT
    if np.any(soft_local):
        sl_idx = np.flatnonzero(soft_local)
        lam = cs[solve_verts[sl_idx]]
        if np.any(lam <= 0.0):
            raise ValueError("Soft anchor requires positive constraint_strength")
        diag[sl_idx] += lam
        rhs[sl_idx] += lam[:, None] * anchors[solve_verts[sl_idx]]

    if np.any(diag <= 0.0) or not np.all(np.isfinite(diag)):
        raise ValueError("Reduced Laplacian has non-positive diagonal")
    inv_sqrt_d = 1.0 / np.sqrt(diag)
    ic_t = ic * inv_sqrt_d[iu] * inv_sqrt_d[iv] if len(ic) else ic

    def _matvec_orig(X_in):
        Y = diag[:, None] * X_in
        if len(ic):
            np.add.at(Y, iu, -ic[:, None] * X_in[iv])
            np.add.at(Y, iv, -ic[:, None] * X_in[iu])
        return Y

    def _matvec_abs_orig(X_abs):
        Y = diag[:, None] * X_abs
        if len(ic):
            np.add.at(Y, iu, ic[:, None] * X_abs[iv])
            np.add.at(Y, iv, ic[:, None] * X_abs[iu])
        return Y

    def _matvec_tilde(X_t):
        Y = X_t.copy()
        if len(ic_t):
            np.add.at(Y, iu, -ic_t[:, None] * X_t[iv])
            np.add.at(Y, iv, -ic_t[:, None] * X_t[iu])
        return Y

    rhs_t = inv_sqrt_d[:, None] * rhs
    Xt = np.zeros((ns, nb), dtype=np.float64)
    R = rhs_t.copy()
    P = R.copy()
    rr = np.sum(R * R, axis=0)
    b_norms = np.sqrt(rr)
    tol_sq = (float(rel_tol) ** 2) * rr
    active = b_norms > 0.0

    for _ in range(int(max_iters)):
        if not np.any(active):
            break
        act_cols = np.flatnonzero(active)
        Pa = P[:, act_cols]
        AP = _matvec_tilde(Pa)
        pAp = np.sum(Pa * AP, axis=0)
        good = np.isfinite(pAp) & (pAp > 0.0)
        if not np.any(good):
            break
        g_cols = act_cols[good]
        alpha = rr[g_cols] / pAp[good]
        Xt[:, g_cols] += Pa[:, good] * alpha[None, :]
        R[:, g_cols] -= AP[:, good] * alpha[None, :]
        rr_new = np.sum(R[:, g_cols] * R[:, g_cols], axis=0)
        still = rr_new > tol_sq[g_cols]
        active[g_cols[~still]] = False
        if not np.any(still):
            break
        s_cols = g_cols[still]
        beta = np.where(rr[s_cols] > 0.0, rr_new[still] / np.maximum(rr[s_cols], 1e-300), 0.0)
        P[:, s_cols] = R[:, s_cols] + P[:, s_cols] * beta[None, :]
        rr[s_cols] = rr_new[still]

    X = inv_sqrt_d[:, None] * Xt
    res_abs = np.abs(_matvec_orig(X) - rhs)
    denom = _matvec_abs_orig(np.abs(X)) + np.abs(rhs)
    nonzero_d = denom > 0.0
    if np.any((~nonzero_d) & (res_abs > 0.0)):
        max_res = float("inf")
    elif np.any(nonzero_d):
        max_res = float(np.max(res_abs[nonzero_d] / denom[nonzero_d]))
    else:
        max_res = 0.0
    min_w = float(np.min(X))
    if not np.all(np.isfinite(X)) or not np.isfinite(max_res) or max_res > 1e-4 or min_w < -1e-4:
        raise RuntimeError(f"NumPy harmonic PCG validation failed (min_w={min_w:.3e}, bw_err={max_res:.3e})")
    X = np.maximum(X, 0.0)
    out[solve_verts] = X
    rsums = np.sum(out, axis=1)
    if not np.all(np.isfinite(rsums)) or float(np.min(rsums)) <= 1e-12:
        raise RuntimeError("NumPy harmonic PCG produced zero or non-finite weight row")
    max_part_err = float(np.max(np.abs(rsums - 1.0)))
    if max_part_err > 1e-4:
        raise RuntimeError(f"NumPy harmonic PCG partition error {max_part_err:.3e} exceeded tolerance")
    out /= rsums[:, None]
    return out, {
        "backend": "NUMPY",
        "unknown_count": unknown_cnt,
        "soft_anchor_count": soft_cnt,
        "component_count": comp_cnt,
        "unanchored_component_count": 0,
        "maximum_residual": max_res,
        "minimum_weight": min_w,
        "maximum_partition_error": max_part_err,
        "factor_ms": 0.0,
        "solve_ms": (time.perf_counter() - t0) * 1000.0,
        "used_pcg": 1,
    }
