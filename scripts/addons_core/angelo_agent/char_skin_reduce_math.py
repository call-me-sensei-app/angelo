# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact 1..4-bone combinatorial simplex-QP motion-fitted skin-weight reduction (NO_NUMPY_OK).

Clean-room implementation of <=4-influence bone-weight reduction minimizing quadratic
pose-trajectory error ``w^T G w`` subject to ``sum(w) == 1, w >= 0, |supp(w)| <= K`` using
incremental 1D/2D/3D Schur-complement enumeration over all subsets of size <= 4 (plus active-set
projected-simplex fallback for K in 5..8), comparing true unweighted pose error against naive
top-K truncation per vertex and retaining the lower-error feasible solution.
"""

import math


def best_four_simplex_qp(G, n, max_k=4):
    """Return optimal ``(indices, weights, obj_value)`` minimizing ``w^T G w`` on the simplex with ``|supp(w)| <= max_k``.

    ``G`` is an ``(n, n)`` symmetric positive semi-definite matrix (nested lists or 2D numpy array).
    Eliminates ``w_i = 1 - sum_{a != i} w_a`` so every 1-, 2-, 3-, and 4-bone face reduces to a
    strictly-interior 0D, 1D, 2D, or 3D linear system solved via incremental Schur complements.
    """
    k_cap = max(1, min(int(max_k), int(n)))
    eps = 1e-15
    best_val = math.inf
    best_idx = (0,)
    best_w = (1.0,)

    # 1-bone faces: w_i = 1.
    for i in range(n):
        val = float(G[i][i])
        if val < best_val:
            best_val = val
            best_idx = (i,)
            best_w = (1.0,)

    if k_cap == 1 or n <= 1:
        return best_idx, best_w, best_val

    # Enumerate anchors i; enforce j > i, k > j, l > k so every unordered subset is visited once.
    for i in range(n):
        gii = float(G[i][i])
        # Reduced quadratic for u_a = w_a (a > i):
        # Q(u) = gii + 2 * sum b_a u_a + sum H_{ab} u_a u_b,
        # where b_a = G[i][a] - gii, H_{ab} = G[a][b] - G[i][a] - G[i][b] + gii.
        m = n - i - 1
        if m <= 0:
            continue
        b = [float(G[i][i + 1 + a]) - gii for a in range(m)]
        H = [
            [
                float(G[i + 1 + a][i + 1 + c]) - float(G[i][i + 1 + a]) - float(G[i][i + 1 + c]) + gii
                for c in range(m)
            ]
            for a in range(m)
        ]

        # 2-bone faces (i, j): minimize gii + 2 b_a u + H_aa u^2.
        for a in range(m):
            haa = H[a][a]
            if haa > eps:
                ua = -b[a] / haa
                if 0.0 < ua < 1.0:
                    val = gii + b[a] * ua
                    if val < best_val:
                        best_val = val
                        best_idx = (i, i + 1 + a)
                        best_w = (1.0 - ua, ua)

            if k_cap < 3 or haa <= eps:
                continue
            inv_haa = 1.0 / haa

            # 3-bone faces (i, j, k): Schur complement eliminating u_a.
            for c in range(a + 1, m):
                hac = H[a][c]
                s_cc = H[c][c] - hac * hac * inv_haa
                if s_cc <= eps:
                    continue
                bc_hat = b[c] - hac * inv_haa * b[a]
                uc = -bc_hat / s_cc
                ua = (-b[a] - hac * uc) * inv_haa
                if ua > 0.0 and uc > 0.0 and (ua + uc) < 1.0:
                    val = gii + b[a] * ua + b[c] * uc
                    if val < best_val:
                        best_val = val
                        best_idx = (i, i + 1 + a, i + 1 + c)
                        best_w = (1.0 - ua - uc, ua, uc)

                if k_cap < 4:
                    continue
                inv_scc = 1.0 / s_cc

                # 4-bone faces (i, j, k, l): second Schur complement eliminating (u_a, u_c).
                for d in range(c + 1, m):
                    had = H[a][d]
                    s_cd = H[c][d] - hac * had * inv_haa
                    s_dd = H[d][d] - had * had * inv_haa - s_cd * s_cd * inv_scc
                    if s_dd <= eps:
                        continue
                    bd_hat = (b[d] - had * inv_haa * b[a]) - s_cd * inv_scc * bc_hat
                    ud = -bd_hat / s_dd
                    uc4 = (-bc_hat - s_cd * ud) * inv_scc
                    ua4 = (-b[a] - hac * uc4 - had * ud) * inv_haa
                    s_sum = ua4 + uc4 + ud
                    if ua4 > 0.0 and uc4 > 0.0 and ud > 0.0 and s_sum < 1.0:
                        val = gii + b[a] * ua4 + b[c] * uc4 + b[d] * ud
                        if val < best_val:
                            best_val = val
                            best_idx = (i, i + 1 + a, i + 1 + c, i + 1 + d)
                            best_w = (1.0 - s_sum, ua4, uc4, ud)

    return best_idx, best_w, best_val


def _project_simplex(vec):
    """Euclidean projection onto the probability simplex ``{w >= 0, sum(w) == 1}``."""
    import numpy as np

    u = np.sort(vec)[::-1]
    cssv = np.cumsum(u) - 1.0
    ind = np.arange(1, len(vec) + 1)
    cond = u - cssv / ind > 0
    rho = int(ind[cond][-1])
    theta = cssv[cond][-1] / float(rho)
    return np.maximum(vec - theta, 0.0)


def best_k_simplex_qp(G, max_k=4):
    """Exact combinatorial solver for ``max_k <= 4``; greedy support + projected-simplex QP for ``5 <= max_k <= 8``."""
    import numpy as np

    Gm = np.asarray(G, dtype=np.float64)
    n = Gm.shape[0]
    k_cap = max(1, min(int(max_k), n))
    if k_cap <= 4:
        return best_four_simplex_qp(Gm.tolist(), n, max_k=k_cap)

    # Start from best 4-bone support, greedily add up to max_k bones reducing projected-simplex QP objective.
    idx_t, w_t, best_val = best_four_simplex_qp(Gm.tolist(), n, max_k=4)
    support = list(idx_t)
    w_sup = np.array(w_t, dtype=np.float64)

    while len(support) < k_cap:
        best_cand = None
        best_cand_w = None
        best_cand_val = best_val - 1e-12
        for c in range(n):
            if c in support:
                continue
            cand = support + [c]
            Gs = Gm[np.ix_(cand, cand)]
            # Projected gradient descent (FISTA-like) on tiny (<=8x8) PSD quadratic.
            L = max(1e-9, float(np.linalg.norm(Gs, ord=2)))
            w = np.zeros(len(cand), dtype=np.float64)
            w[:len(support)] = w_sup
            for _ in range(40):
                w = _project_simplex(w - (Gs @ w) / L)
            val = float(w @ (Gs @ w))
            if val < best_cand_val:
                best_cand_val = val
                best_cand = cand
                best_cand_w = w
        if best_cand is None:
            break
        support, w_sup, best_val = best_cand, best_cand_w, best_cand_val

    return tuple(support), tuple(float(x) for x in w_sup), float(best_val)


def reduce_skin_weights_motion_fitted(
    rest_verts,
    vert_weights,
    pose_deltas,
    *,
    max_influences=4,
    candidate_limit=16,
    fit_strength=0.85,
    regularization=0.5,
    bone_scales=None,
    prune_threshold=1e-4,
    only_over_limit=True,
):
    """Reduce per-vertex bone influences to ``<= max_influences`` minimizing articulated pose error.

    Parameters:
    - ``rest_verts``: ``(V, 3)`` rest-space vertex coordinates (metres).
    - ``vert_weights``: list of ``[(bone_idx, weight), ...]`` per vertex (summing to ~1).
    - ``pose_deltas``: ``(P, B, 3, 4)`` affine delta matrices ``(M_pose @ M_bind^-1 - I)`` in mm or m.
    - ``bone_scales``: optional ``(B,)`` per-bone error emphasis (e.g., 2.0 on fingers -> 4x squared error).

    Returns ``(new_vert_weights, stats_dict)`` with exact RMS pose-error comparison against naive top-K.
    """
    import numpy as np

    verts = np.asarray(rest_verts, dtype=np.float64)
    deltas = np.asarray(pose_deltas, dtype=np.float64)  # (P, B, 3, 4)
    n_verts = len(verts)
    if n_verts == 0 or deltas.ndim != 4 or deltas.shape[0] == 0:
        return list(vert_weights), {
            "vertices_total": n_verts,
            "vertices_reduced": 0,
            "max_influences_before": 0,
            "max_influences_after": 0,
            "rms_pose_error_mm": 0.0,
            "naive_rms_pose_error_mm": 0.0,
            "improvement_pct": 0.0,
        }

    n_poses, n_bones = deltas.shape[0], deltas.shape[1]
    b_scale = np.ones(n_bones, dtype=np.float64) if bone_scales is None else np.asarray(bone_scales, dtype=np.float64)
    k_lim = max(1, min(8, int(max_influences)))
    c_lim = max(k_lim, min(24, int(candidate_limit)))
    fit = max(0.0, min(1.0, float(fit_strength)))
    lam = max(0.0, float(regularization))
    prune = max(0.0, float(prune_threshold))

    # Pre-split linear and translation parts of pose deltas in millimetres for well-conditioned Gram matrices.
    D_lin = deltas[:, :, :, :3] * 1000.0  # (P, B, 3, 3)
    D_tr = deltas[:, :, :, 3] * 1000.0    # (P, B, 3)

    out_weights = []
    modified_mask = [False] * n_verts
    max_before = 0
    max_after = 0
    reduced_count = 0
    opt_sq_sum = 0.0
    naive_sq_sum = 0.0
    eval_samples = 0

    for vi in range(n_verts):
        raw = [(int(b), float(w)) for b, w in vert_weights[vi] if 0 <= int(b) < n_bones and float(w) > 1e-9]
        if not raw:
            out_weights.append([])
            continue
        merged = {}
        for b, w in raw:
            merged[b] = merged.get(b, 0.0) + w
        if len(merged) <= k_lim and only_over_limit:
            # Leave compliant vertices completely untouched (preserve exact weights and order).
            max_before = max(max_before, len(merged))
            max_after = max(max_after, len(merged))
            out_weights.append(list(merged.items()))
            continue
        raw_items = sorted(merged.items(), key=lambda kv: kv[1], reverse=True)
        max_before = max(max_before, len(raw_items))

        w_sum = sum(w for _, w in raw_items)
        items = [(b, w / w_sum) for b, w in raw_items]

        p_co = verts[vi]
        all_b = np.array([b for b, _ in items], dtype=np.int32)
        all_w = np.array([w for _, w in items], dtype=np.float64)
        all_disp = np.einsum("pbij,j->pbi", D_lin[:, all_b], p_co) + D_tr[:, all_b]
        ref_disp = np.einsum("b,pbi->pi", all_w, all_disp)

        naive_raw = items[:k_lim]
        n_sum = sum(w for _, w in naive_raw)
        naive_paired = sorted(((b, w / n_sum) for b, w in naive_raw), key=lambda kv: kv[1], reverse=True)
        naive_disp = np.zeros((n_poses, 3), dtype=np.float64)
        for b, w in naive_paired:
            naive_disp += w * (np.einsum("pij,j->pi", D_lin[:, b], p_co) + D_tr[:, b])
        naive_err = float(np.sum((naive_disp - ref_disp) ** 2))

        if fit <= 1e-6:
            paired = naive_paired
            opt_err = naive_err
        else:
            cand_items = items[:c_lim]
            n_c = len(cand_items)
            cand_b = all_b[:n_c]
            cand_w = all_w[:n_c]
            cand_w_norm = cand_w / max(1e-12, float(np.sum(cand_w)))
            cand_disp = all_disp[:, :n_c, :]

            v_scale = float(np.max(b_scale[cand_b]))
            cand_flat = (cand_disp * v_scale).transpose(1, 0, 2).reshape(n_c, n_poses * 3)
            ref_flat = (ref_disp * v_scale).reshape(n_poses * 3)
            diff = cand_flat - ref_flat[None, :]
            G_pose = diff @ diff.T
            w0 = cand_w_norm
            ones = np.ones(n_c, dtype=np.float64)
            reg_mat = np.eye(n_c, dtype=np.float64) - np.outer(ones, w0) - np.outer(w0, ones) + float(w0 @ w0) * np.outer(ones, ones)
            pose_scale = max(1.0, float(np.trace(G_pose)) / max(1, n_c))
            eff_lam = lam + (1.0 - fit) * pose_scale
            G = fit * G_pose + eff_lam * reg_mat
            G = 0.5 * (G + G.T)

            sel_idx, sel_w, _ = best_k_simplex_qp(G, max_k=k_lim)
            paired = [(int(cand_b[i]), float(w)) for i, w in zip(sel_idx, sel_w) if float(w) > prune]
            if not paired:
                paired = [(int(cand_b[0]), 1.0)]
            s_tot = sum(w for _, w in paired)
            paired = sorted(((b, w / s_tot) for b, w in paired), key=lambda kv: kv[1], reverse=True)

            opt_disp = np.zeros((n_poses, 3), dtype=np.float64)
            for b, w in paired:
                opt_disp += w * (np.einsum("pij,j->pi", D_lin[:, b], p_co) + D_tr[:, b])
            opt_err = float(np.sum((opt_disp - ref_disp) ** 2))
            if opt_err > naive_err + 1e-12:
                paired = naive_paired
                opt_err = naive_err

        out_weights.append(paired)
        modified_mask[vi] = True
        max_after = max(max_after, len(paired))
        reduced_count += 1
        opt_sq_sum += opt_err
        naive_sq_sum += naive_err
        eval_samples += n_poses

    rms_opt = math.sqrt(opt_sq_sum / max(1, eval_samples))
    rms_naive = math.sqrt(naive_sq_sum / max(1, eval_samples))
    imp = (100.0 * (rms_naive - rms_opt) / rms_naive) if rms_naive > 1e-9 else 0.0
    return out_weights, {
        "vertices_total": n_verts,
        "vertices_reduced": reduced_count,
        "modified_mask": modified_mask,
        "max_influences_before": max_before,
        "max_influences_after": max_after,
        "poses_evaluated": n_poses,
        "rms_pose_error_mm": round(rms_opt, 4),
        "naive_rms_pose_error_mm": round(rms_naive, 4),
        "improvement_pct": round(imp, 2),
    }
