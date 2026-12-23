# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy watertight scalp-dome closure & matrix-free PCG Dirichlet dermal skin reconstruction.

Zero SciPy / zero bpy dependency:
1. **Topological Scalp-Dome Closure**: detects open boundary loops produced by chroma-key hair
   extraction (distinguishing them from lower neck/collar openings and eye/mouth anatomical holes),
   fits a local cranial ellipsoid to reliable skin vertices, triangulates radial dome rings into the
   loop, and harmonically relaxes interior vertices onto the dome with fixed boundary loops.
2. **Matrix-Free Jacobi-PCG Harmonic Dermal Reconstruction**: solves the regularized Dirichlet system
   ``(L_II + lambda * W) X_I = -L_IB X_B + lambda * W * P`` in ``O(V + E)`` via ``np.bincount``
   (clamped cotangent/positive graph weights + soft anatomical prior ``P`` so curved jaws/upper lips
   never flatten into degenerate membranes). Refuses unanchored interior components cleanly.
"""

from collections import deque
import math

import numpy as np

from .mesh_to_hair_split import weld_coincident_vertices


def _find_boundary_loops(tris):
    """Return list of closed vertex-index boundary loops from oriented triangles."""
    directed = {}
    for ti in range(len(tris)):
        a, b, c = int(tris[ti, 0]), int(tris[ti, 1]), int(tris[ti, 2])
        for u, v in ((a, b), (b, c), (c, a)):
            if (v, u) in directed:
                del directed[(v, u)]
            else:
                directed[(u, v)] = True
    # Boundary edges have opposite orientation to fill hole cleanly -> reverse map.
    nxt = {}
    for u, v in directed:
        nxt.setdefault(v, []).append(u)
    visited = set()
    loops = []
    for start in list(nxt.keys()):
        if start in visited:
            continue
        loop = [start]
        visited.add(start)
        cur = start
        for _ in range(len(directed) + 2):
            cands = [nb for nb in nxt.get(cur, ()) if nb not in visited]
            if not cands:
                break
            cur = cands[0]
            visited.add(cur)
            loop.append(cur)
        if len(loop) >= 3 and start in nxt.get(loop[-1], ()):
            loops.append(loop)
    return loops


def _positive_edge_weights(verts, tris):
    """Build undirected edge list ``(u, v, w)`` with positive clamped cotangent weights."""
    nt = len(tris)
    if nt == 0:
        return np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.float64)
    p0, p1, p2 = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]

    def _cot(a, b):
        dot = np.sum(a * b, axis=1)
        cr = np.linalg.norm(np.cross(a, b), axis=1)
        return np.clip(dot / np.maximum(cr, 1e-8), 0.05, 8.0)

    c0 = _cot(p1 - p0, p2 - p0)
    c1 = _cot(p2 - p1, p0 - p1)
    c2 = _cot(p0 - p2, p1 - p2)

    acc = {}
    for ti in range(nt):
        v0, v1, v2 = int(tris[ti, 0]), int(tris[ti, 1]), int(tris[ti, 2])
        for u, v, w in ((v1, v2, float(c0[ti])), (v2, v0, float(c1[ti])), (v0, v1, float(c2[ti]))):
            if u == v:
                continue
            ek = (u, v) if u < v else (v, u)
            acc[ek] = acc.get(ek, 0.0) + 0.5 * w
    if not acc:
        return np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.float64)
    keys = list(acc.keys())
    u = np.array([k[0] for k in keys], dtype=np.int32)
    v = np.array([k[1] for k in keys], dtype=np.int32)
    w = np.array([max(0.05, acc[k]) for k in keys], dtype=np.float64)
    return u, v, w


def _verify_all_components_anchored(n_verts, u, v, interior_mask):
    """Ensure every connected component of ``interior_mask`` connects to at least one boundary anchor."""
    adj = [[] for _ in range(n_verts)]
    for a, b in zip(u.tolist(), v.tolist()):
        adj[a].append(b)
        adj[b].append(a)
    seen = np.zeros(n_verts, dtype=bool)
    unanchored = 0
    for start in np.flatnonzero(interior_mask):
        if seen[start]:
            continue
        q = deque([int(start)])
        seen[start] = True
        has_anchor = False
        while q:
            cur = q.popleft()
            for nb in adj[cur]:
                if not interior_mask[nb]:
                    has_anchor = True
                elif not seen[nb]:
                    seen[nb] = True
                    q.append(nb)
        if not has_anchor:
            unanchored += 1
    return unanchored


def solve_harmonic_dirichlet_pcg(verts, tris, interior_mask, *,
                                 prior_positions=None, prior_weight=0.0,
                                 max_iter=250, tol=1e-6):
    """Matrix-free Jacobi-preconditioned Conjugate Gradient solver for ``(L_II + lam*W) X_I = -L_IB X_B + lam*W*P``.

    Guarantees fixed boundary vertices (exact bitwise preservation), O(V + E) memory, and refuses
    singular unanchored interior components. Returns ``(solved_verts (V, 3), info_dict)``.
    """
    v_arr = np.asarray(verts, dtype=np.float64).copy()
    t_arr = np.asarray(tris, dtype=np.int32)
    interior = np.asarray(interior_mask, dtype=bool)
    nv = len(v_arr)
    if nv == 0 or not np.any(interior):
        return v_arr, {"converged": True, "iterations": 0, "residual": 0.0, "interior_verts": 0}

    u, v, w = _positive_edge_weights(v_arr, t_arr)
    unanchored = _verify_all_components_anchored(nv, u, v, interior)
    if unanchored > 0:
        raise ValueError(f"Dirichlet dermal solve refused: {unanchored} interior component(s) have no boundary anchor")

    # Build directed edges for O(E) Laplacian apply via np.bincount.
    e_from = np.concatenate([u, v])
    e_to = np.concatenate([v, u])
    e_w = np.concatenate([w, w])

    # Local index mapping for interior vertices.
    int_idx = np.flatnonzero(interior)
    ni = len(int_idx)
    g2l = np.full(nv, -1, dtype=np.int32)
    g2l[int_idx] = np.arange(ni, dtype=np.int32)

    to_int = interior[e_to]
    from_int = interior[e_from]
    # Diagonal entries D_i = sum_j w_ij (+ prior_weight) for interior vertices.
    diag_all = np.bincount(e_to, weights=e_w, minlength=nv)
    lam = max(0.0, float(prior_weight)) if prior_positions is not None else 0.0
    diag = np.maximum(diag_all[int_idx] + lam, 1e-8)
    inv_diag = 1.0 / diag

    # Interior-interior edges (in local indices).
    ii_mask = to_int & from_int
    ii_from = g2l[e_from[ii_mask]]
    ii_to = g2l[e_to[ii_mask]]
    ii_w = e_w[ii_mask]

    # Boundary contribution RHS: sum_{j in B} w_ij * X_j + lam * P_i.
    ib_mask = to_int & (~from_int)
    ib_to = g2l[e_to[ib_mask]]
    ib_from = e_from[ib_mask]
    ib_w = e_w[ib_mask]

    rhs = np.zeros((ni, 3), dtype=np.float64)
    for ax in range(3):
        rhs[:, ax] = np.bincount(ib_to, weights=ib_w * v_arr[ib_from, ax], minlength=ni)
    if lam > 0.0 and prior_positions is not None:
        rhs += lam * np.asarray(prior_positions, dtype=np.float64)[int_idx]

    def _matvec(x_local):
        out = diag[:, None] * x_local
        for ax in range(3):
            out[:, ax] -= np.bincount(ii_to, weights=ii_w * x_local[ii_from, ax], minlength=ni)
        return out

    x = v_arr[int_idx].copy()
    r = rhs - _matvec(x)
    z = inv_diag[:, None] * r
    p = z.copy()
    rz_old = float(np.sum(r * z))
    rhs_norm = max(float(np.linalg.norm(rhs)), 1e-8)
    res_rel = float(np.linalg.norm(r)) / rhs_norm
    iters = 0

    for it in range(1, int(max_iter) + 1):
        if res_rel <= tol:
            break
        ap = _matvec(p)
        denom = float(np.sum(p * ap))
        if denom <= 1e-18:
            break
        alpha = rz_old / denom
        x += alpha * p
        r -= alpha * ap
        res_rel = float(np.linalg.norm(r)) / rhs_norm
        iters = it
        if res_rel <= tol:
            break
        z = inv_diag[:, None] * r
        rz_new = float(np.sum(r * z))
        beta = rz_new / max(rz_old, 1e-24)
        p = z + beta * p
        rz_old = rz_new

    if not np.all(np.isfinite(x)):
        raise ValueError("Dirichlet dermal solve diverged to non-finite coordinates")
    v_arr[int_idx] = x
    return v_arr, {
        "converged": bool(res_rel <= max(tol * 10.0, 1e-4)),
        "iterations": iters,
        "residual": round(res_rel, 7),
        "interior_verts": ni,
    }


def reconstruct_watertight_dermis(mannequin_verts, mannequin_tris, *,
                                  frame=None, facial_deflate_mask=None,
                                  dome_rings=3, prior_weight=0.20):
    """Close cranial hair-extraction openings into a smooth scalp dome & deflate sculpted facial blocks.

    Preserves legitimate bottom neck openings and small anatomical eye/mouth openings.
    Returns ``(new_verts, new_tris, audit_dict)``.
    """
    mv, mt, _ = weld_coincident_vertices(mannequin_verts, mannequin_tris)
    if len(mv) < 4 or len(mt) == 0:
        return mv, mt, {"closed_loops": 0, "dome_verts_added": 0, "harmonic_info": None}

    pmin, pmax = mv.min(axis=0), mv.max(axis=0)
    span = np.maximum(pmax - pmin, 1e-4)
    center = np.asarray(frame["origin"], dtype=np.float64) if frame else 0.5 * (pmin + pmax)
    head_w = float(frame["head_w"]) if frame else float(max(span[0], span[1]))
    top_z = float(frame["top_z"]) if frame else float(pmax[2])
    chin_z = float(frame["chin_z"]) if frame else float(pmin[2])

    # Fit robust cranial ellipsoid radius from upper-head skin vertices.
    cran = mv[mv[:, 2] >= chin_z + 0.55 * (top_z - chin_z)]
    if len(cran) < 8:
        cran = mv
    c_center = np.array([float(np.median(cran[:, 0])), float(np.median(cran[:, 1])),
                         chin_z + 0.60 * (top_z - chin_z)], dtype=np.float64)
    rx = max(float(np.percentile(np.abs(cran[:, 0] - c_center[0]), 90)), 0.35 * head_w)
    ry = max(float(np.percentile(np.abs(cran[:, 1] - c_center[1]), 90)), 0.38 * head_w)
    rz = max(float(top_z - c_center[2]), 0.38 * head_w)

    loops = _find_boundary_loops(mt)
    verts_list = mv.tolist()
    tris_list = mt.tolist()
    added_interior = []
    closed_loops = 0
    preserved_loops = 0

    for loop in loops:
        l_pts = mv[loop]
        lz_mean = float(l_pts[:, 2].mean())
        l_rad = float(np.linalg.norm(l_pts.max(axis=0) - l_pts.min(axis=0)))
        # Keep bottom neck cap open and skip tiny eye/mouth anatomical slits.
        is_bottom_neck = lz_mean <= float(pmin[2]) + 0.14 * float(span[2])
        is_small_facial_hole = (lz_mean < chin_z + 0.62 * (top_z - chin_z)) and (l_rad < 0.34 * head_w)
        if is_bottom_neck or is_small_facial_hole:
            preserved_loops += 1
            continue

        # Construct radial triangulated rings projected onto fitted cranial ellipsoid.
        n_loop = len(loop)
        apex_raw = l_pts.mean(axis=0)
        apex_dir = apex_raw - c_center
        apex_dir[2] = max(apex_dir[2], 0.25 * rz)
        # Project apex onto cranial ellipsoid.
        scale_e = math.sqrt((apex_dir[0] / rx) ** 2 + (apex_dir[1] / ry) ** 2 + (apex_dir[2] / rz) ** 2)
        apex = c_center + apex_dir / max(scale_e, 1e-6)

        rings = [list(loop)]
        n_r = max(1, int(dome_rings))
        for r_i in range(1, n_r):
            frac = r_i / float(n_r)
            ring_ids = []
            for v_id in loop:
                pt = mv[v_id] * (1.0 - frac) + apex * frac
                d = pt - c_center
                se = math.sqrt((d[0] / rx) ** 2 + (d[1] / ry) ** 2 + (d[2] / rz) ** 2)
                if se > 1e-6:
                    pt_e = c_center + d / se
                    pt = pt * (1.0 - 0.65 * frac) + pt_e * (0.65 * frac)
                vid = len(verts_list)
                verts_list.append(pt.tolist())
                ring_ids.append(vid)
                added_interior.append(vid)
            rings.append(ring_ids)

        apex_id = len(verts_list)
        verts_list.append(apex.tolist())
        added_interior.append(apex_id)

        for r_i in range(len(rings) - 1):
            r0, r1 = rings[r_i], rings[r_i + 1]
            for k in range(n_loop):
                kn = (k + 1) % n_loop
                tris_list.append([r0[k], r0[kn], r1[kn]])
                tris_list.append([r0[k], r1[kn], r1[k]])
        inner = rings[-1]
        for k in range(n_loop):
            kn = (k + 1) % n_loop
            tris_list.append([inner[k], inner[kn], apex_id])
        closed_loops += 1

    out_v = np.asarray(verts_list, dtype=np.float64)
    out_t = np.asarray(tris_list, dtype=np.int32)

    # Harmonic solve on added dome vertices (+ optional facial dermal deflation vertices) with ellipsoid prior.
    interior = np.zeros(len(out_v), dtype=bool)
    if added_interior:
        interior[np.asarray(added_interior, dtype=np.int32)] = True
    if facial_deflate_mask is not None and len(facial_deflate_mask) == len(mv):
        interior[:len(mv)] |= np.asarray(facial_deflate_mask, dtype=bool)

    h_info = None
    if np.any(interior):
        prior = out_v.copy()
        d_all = out_v - c_center[None, :]
        se_all = np.sqrt((d_all[:, 0] / rx) ** 2 + (d_all[:, 1] / ry) ** 2 + (d_all[:, 2] / rz) ** 2)
        valid_e = se_all > 1e-6
        prior[valid_e] = c_center[None, :] + d_all[valid_e] / se_all[valid_e, None]
        out_v, h_info = solve_harmonic_dirichlet_pcg(
            out_v, out_t, interior, prior_positions=prior, prior_weight=float(prior_weight),
        )

    remaining_loops = len(_find_boundary_loops(out_t))
    return out_v, out_t, {
        "closed_loops": closed_loops,
        "preserved_anatomical_loops": preserved_loops,
        "remaining_boundary_loops": remaining_loops,
        "dome_verts_added": len(added_interior),
        "harmonic_info": h_info,
    }
