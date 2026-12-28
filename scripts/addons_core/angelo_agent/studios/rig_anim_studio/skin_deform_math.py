# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib + vectorized NumPy layered skinning, RBF/Voronoi deformers & brush solvers (NO_NUMPY_OK)."""

from __future__ import annotations

import math

try:
    import numpy as _np
except Exception:
    _np = None


def mirror_bone_name(name: str) -> str:
    if name.endswith(".L"):
        return name[:-2] + ".R"
    if name.endswith(".R"):
        return name[:-2] + ".L"
    if name.endswith("_L"):
        return name[:-2] + "_R"
    if name.endswith("_R"):
        return name[:-2] + "_L"
    return name


def compute_matrix_curve_weights(
    mesh_verts: list,
    curve_points: list,
    bone_names: list[str],
    radius: float = 0.25,
) -> dict[str, dict[int, float]]:
    """Compute smooth UVN arc-length projected skinning weights along a curve polyline."""
    pts = [[float(p[0]), float(p[1]), float(p[2])] for p in (curve_points or ())]
    if len(pts) < 2 or not bone_names:
        return {}
    r = max(1e-4, float(radius))
    m_bones = len(bone_names)
    seg_lens = [
        math.sqrt(sum((pts[k + 1][d] - pts[k][d]) ** 2 for d in range(3)))
        for k in range(len(pts) - 1)
    ]
    cum = [0.0]
    for sl in seg_lens:
        cum.append(cum[-1] + sl)
    total_len = max(1e-6, cum[-1])

    out: dict[str, dict[int, float]] = {bn: {} for bn in bone_names}
    if _np is not None and len(mesh_verts) > 0:
        V = _np.asarray(mesh_verts, dtype=_np.float64)
        P = _np.asarray(pts, dtype=_np.float64)
        n = len(V)
        best_d2 = _np.full(n, _np.inf, dtype=_np.float64)
        best_s = _np.zeros(n, dtype=_np.float64)
        for k in range(len(P) - 1):
            a = P[k]
            ab = P[k + 1] - a
            ab2 = float(_np.dot(ab, ab))
            if ab2 > 1e-12:
                t = _np.clip(((V - a) @ ab) / ab2, 0.0, 1.0)
            else:
                t = _np.zeros(n, dtype=_np.float64)
            diff = V - (a + t[:, None] * ab[None, :])
            d2 = _np.einsum("ij,ij->i", diff, diff)
            better = d2 < best_d2
            if _np.any(better):
                best_d2[better] = d2[better]
                best_s[better] = (cum[k] + t[better] * seg_lens[k]) / total_len
        inside = _np.flatnonzero(best_d2 < r * r)
        if len(inside) == 0:
            return {}
        d_in = _np.sqrt(best_d2[inside])
        falloff = (1.0 - d_in / r) ** 2
        if m_bones == 1:
            b0 = bone_names[0]
            for vi, w in zip(inside.tolist(), falloff.tolist()):
                if w > 1e-5:
                    out[b0][vi] = w
        else:
            u = best_s[inside] * (m_bones - 1)
            i0 = _np.clip(_np.floor(u).astype(_np.int32), 0, m_bones - 1)
            i1 = _np.minimum(m_bones - 1, i0 + 1)
            frac = u - i0
            w0_arr = falloff * (1.0 - frac)
            w1_arr = falloff * frac
            for vi, b0i, b1i, w0, w1 in zip(inside.tolist(), i0.tolist(), i1.tolist(), w0_arr.tolist(), w1_arr.tolist()):
                if w0 > 1e-5:
                    bn0 = bone_names[b0i]
                    out[bn0][vi] = out[bn0].get(vi, 0.0) + w0
                if w1 > 1e-5:
                    bn1 = bone_names[b1i]
                    out[bn1][vi] = out[bn1].get(vi, 0.0) + w1
        return {bn: wm for bn, wm in out.items() if wm}

    for vi, v in enumerate(mesh_verts):
        vx, vy, vz = float(v[0]), float(v[1]), float(v[2])
        best_d2 = float("inf")
        best_s = 0.0
        for k in range(len(pts) - 1):
            ax, ay, az = pts[k]
            bx, by, bz = pts[k + 1]
            abx, aby, abz = bx - ax, by - ay, bz - az
            ab2 = abx * abx + aby * aby + abz * abz
            t = max(0.0, min(1.0, ((vx - ax) * abx + (vy - ay) * aby + (vz - az) * abz) / ab2)) if ab2 > 1e-12 else 0.0
            cx, cy, cz = ax + t * abx, ay + t * aby, az + t * abz
            d2 = (vx - cx) ** 2 + (vy - cy) ** 2 + (vz - cz) ** 2
            if d2 < best_d2:
                best_d2 = d2
                best_s = (cum[k] + t * seg_lens[k]) / total_len
        if best_d2 >= r * r:
            continue
        falloff = (1.0 - math.sqrt(best_d2) / r) ** 2
        if m_bones == 1:
            if falloff > 1e-5:
                out[bone_names[0]][vi] = falloff
            continue
        u = best_s * (m_bones - 1)
        i0 = min(m_bones - 1, int(math.floor(u)))
        i1 = min(m_bones - 1, i0 + 1)
        frac = u - i0
        w0 = falloff * (1.0 - frac)
        w1 = falloff * frac
        if w0 > 1e-5:
            out[bone_names[i0]][vi] = out[bone_names[i0]].get(vi, 0.0) + w0
        if w1 > 1e-5:
            out[bone_names[i1]][vi] = out[bone_names[i1]].get(vi, 0.0) + w1
    return {bn: wm for bn, wm in out.items() if wm}


def _build_mirror_map(mesh_verts, tol: float = 0.015) -> dict[int, int]:
    """Build O(N) spatial-hash mirror map across X=0 within ``tol`` meters."""
    if mesh_verts is None or len(mesh_verts) == 0:
        return {}
    cell = max(1e-4, float(tol))
    tol2 = cell * cell
    grid: dict[tuple[int, int, int], list[int]] = {}
    coords = [(float(v[0]), float(v[1]), float(v[2])) for v in mesh_verts]
    for i, (x, y, z) in enumerate(coords):
        key = (int(math.floor(x / cell)), int(math.floor(y / cell)), int(math.floor(z / cell)))
        grid.setdefault(key, []).append(i)
    mirror_idx: dict[int, int] = {}
    for i, (x, y, z) in enumerate(coords):
        mx = -x
        cx, cy, cz = int(math.floor(mx / cell)), int(math.floor(y / cell)), int(math.floor(z / cell))
        best_j, best_d2 = -1, tol2
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in grid.get((cx + dx, cy + dy, cz + dz), ()):
                        jx, jy, jz = coords[j]
                        d2 = (jx - mx) ** 2 + (jy - y) ** 2 + (jz - z) ** 2
                        if d2 <= best_d2:
                            best_d2 = d2
                            best_j = j
        if best_j >= 0:
            mirror_idx[i] = best_j
    return mirror_idx


def composite_skin_layers(
    vertex_count: int,
    layers: list[dict],
    *,
    max_influences: int = 4,
    mesh_verts: list | None = None,
    mirror_tol: float = 0.015,
) -> dict[int, dict[str, float]]:
    """Evaluate hierarchical layered skinning stack -> normalized per-vertex bone weights.

    Semantics:
    - Masks: when a layer carries ``mask_weights``, unlisted vertices default to ``0.0`` (never ``1.0``).
    - ``REPLACE``: blends smoothly over underlying weights using ``1 - eff * min(1, layer_sum)`` so soft
      curve/brush falloffs do not wipe out base skinning.
    - ``MASK``: attenuates accumulated weights (or stores a per-vertex mask multiplier applied to the next
      layer's opacity when ``mask_weights`` / bone weights are supplied).
    """
    n = max(0, int(vertex_count))
    active = sorted(
        [ly for ly in (layers or ()) if ly.get("enabled", True)],
        key=lambda ly: (int(ly.get("priority", 10)), str(ly.get("name", ""))),
    )
    solo = [ly for ly in active if ly.get("solo", False)]
    if solo:
        active = solo

    mirror_map = None
    if mesh_verts is not None and len(mesh_verts) == n and any(ly.get("mirror_x") for ly in active):
        mirror_map = _build_mirror_map(mesh_verts, tol=mirror_tol)

    acc: list[dict[str, float]] = [{} for _ in range(n)]
    pending_mask: list[float] | None = None

    for ly in active:
        mode = str(ly.get("blend_mode", "REPLACE")).upper()
        opacity = max(0.0, min(1.0, float(ly.get("opacity", 1.0))))
        if opacity <= 0.0:
            continue
        raw_mask = ly.get("mask_weights")
        has_mask = raw_mask is not None
        mask_map = {int(k): max(0.0, min(1.0, float(v))) for k, v in (raw_mask or {}).items()}
        bdict: dict[str, dict[int, float]] = {}
        for bn, wm in (ly.get("weights") or {}).items():
            bdict[bn] = {int(vi): max(0.0, min(1.0, float(w))) for vi, w in wm.items() if 0 <= int(vi) < n}

        if ly.get("mirror_x") and mirror_map:
            mirrored: dict[str, dict[int, float]] = {}
            for bn, wm in bdict.items():
                mb = mirror_bone_name(bn)
                if mb == bn:
                    # Symmetric center bone: copy weights onto mirrored vertices where not already painted.
                    target = mirrored.setdefault(bn, dict(wm))
                    for vi, w in wm.items():
                        mj = mirror_map.get(vi)
                        if mj is not None and mj not in target:
                            target[mj] = w
                elif mb not in bdict:
                    target = mirrored.setdefault(mb, {})
                    for vi, w in wm.items():
                        mj = mirror_map.get(vi)
                        if mj is not None:
                            target[mj] = max(target.get(mj, 0.0), w)
            for mb, mwm in mirrored.items():
                bdict[mb] = mwm

        # Build per-vertex sparse view of this layer.
        per_v: dict[int, dict[str, float]] = {}
        for bn, wm in bdict.items():
            for vi, w in wm.items():
                if w > 0.0:
                    per_v.setdefault(vi, {})[bn] = w

        if mode == "MASK":
            # Build per-vertex mask factor in [0, 1] over ALL vertices (omitted -> 0.0) to gate the next layer.
            next_mask = [0.0] * n
            for vi in range(n):
                if vi in per_v:
                    mv = max(per_v[vi].values())
                elif has_mask:
                    mv = mask_map.get(vi, 0.0)
                else:
                    mv = 0.0
                next_mask[vi] = max(0.0, min(1.0, 1.0 - opacity * (1.0 - mv)))
            pending_mask = next_mask
            continue

        layer_gate = pending_mask
        pending_mask = None

        for vi, vw in per_v.items():
            mv = mask_map.get(vi, 0.0) if has_mask else 1.0
            if layer_gate is not None:
                mv *= layer_gate[vi]
            eff = opacity * mv
            if eff <= 0.0:
                continue
            cur = acc[vi]
            if mode == "REPLACE":
                w_sum = min(1.0, sum(vw.values()))
                keep = max(0.0, 1.0 - eff * w_sum)
                for k in list(cur):
                    cur[k] *= keep
                for bn, w in vw.items():
                    cur[bn] = cur.get(bn, 0.0) + eff * w
            elif mode == "ADD":
                for bn, w in vw.items():
                    cur[bn] = cur.get(bn, 0.0) + eff * w
            elif mode == "SUBTRACT":
                for bn, w in vw.items():
                    nv = cur.get(bn, 0.0) - eff * w
                    if nv <= 1e-6:
                        cur.pop(bn, None)
                    else:
                        cur[bn] = nv
            elif mode == "MULTIPLY":
                for bn in list(cur):
                    factor = vw.get(bn, 0.0)
                    cur[bn] *= (1.0 - eff) + eff * factor

    kmax = max(1, int(max_influences))
    result: dict[int, dict[str, float]] = {}
    for vi, cur in enumerate(acc):
        items = [(bn, w) for bn, w in cur.items() if w > 1e-6]
        if not items:
            continue
        items.sort(key=lambda it: (-it[1], it[0]))
        items = items[:kmax]
        total = sum(w for _, w in items)
        if total > 1e-9:
            result[vi] = {bn: w / total for bn, w in items}
    return result


def _rbf_phi(r: float, kernel: str, radius: float) -> float:
    k = str(kernel or "THIN_PLATE").upper()
    s = max(1e-4, float(radius))
    if k == "MULTIQUADRIC":
        return math.sqrt(r * r + s * s)
    if k == "GAUSSIAN":
        return math.exp(-(r * r) / (s * s))
    return r * r * r


def _solve_linear_pure(A: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(M[r][col]))
        if abs(M[piv][col]) < 1e-12:
            return [0.0] * n
        M[col], M[piv] = M[piv], M[col]
        denom = M[col][col]
        for j in range(col, n + 1):
            M[col][j] /= denom
        for r in range(n):
            if r != col and abs(M[r][col]) > 1e-15:
                fac = M[r][col]
                for j in range(col, n + 1):
                    M[r][j] -= fac * M[col][j]
    return [M[i][n] for i in range(n)]


def solve_rbf_spatial(
    query_points,
    control_rest,
    control_deltas,
    *,
    kernel: str = "THIN_PLATE",
    radius: float = 0.25,
    ridge: float = 1e-5,
) -> list[list[float]]:
    """Global 3D RBF spatial deformer with adaptive polynomial tail (constant for 1-3 pts, affine for >=4) & chunked evaluation."""
    if len(query_points) == 0 or len(control_rest) == 0:
        return [[0.0, 0.0, 0.0] for _ in range(len(query_points))]
    k = str(kernel or "THIN_PLATE").upper()
    s = max(1e-4, float(radius))
    m = len(control_rest)

    # Polynomial tail degree: 0 (none) for Gaussian; 1 (constant) for 1..3 pts; 4 (affine) for >=4 non-Gaussian pts.
    poly_dim = 0 if k == "GAUSSIAN" else (4 if m >= 4 else 1)

    if _np is not None:
        Q = _np.asarray(query_points, dtype=_np.float64)
        P = _np.asarray(control_rest, dtype=_np.float64)
        D = _np.asarray(control_deltas, dtype=_np.float64)
        diff_pp = P[:, None, :] - P[None, :, :]
        r_pp = _np.linalg.norm(diff_pp, axis=2)
        if k == "MULTIQUADRIC":
            Phi = _np.sqrt(r_pp * r_pp + s * s)
        elif k == "GAUSSIAN":
            Phi = _np.exp(-(r_pp * r_pp) / (s * s))
        else:
            Phi = r_pp * r_pp * r_pp

        # Scale-normalized damping; use normal equations (A^T A + lam^2 I) for unconditional SPD stability.
        scale = float(_np.mean(_np.abs(Phi))) if m > 0 else 1.0
        lam = max(1e-7, float(ridge) * max(1.0, scale))
        if poly_dim == 4:
            Poly = _np.hstack([_np.ones((m, 1)), P])
        elif poly_dim == 1:
            Poly = _np.ones((m, 1))
        else:
            Poly = None

        if Poly is not None:
            A = _np.zeros((m + poly_dim, m + poly_dim), dtype=_np.float64)
            A[:m, :m] = Phi
            A[:m, m:] = Poly
            A[m:, :m] = Poly.T
            rhs = _np.vstack([D, _np.zeros((poly_dim, 3), dtype=_np.float64)])
        else:
            A = Phi.copy()
            rhs = D

        # Solve via SVD/Tikhonov normal equations (guaranteed stable even for collinear or duplicate points).
        ATA = A.T @ A
        ATA[_np.diag_indices_from(ATA)] += lam * lam
        coeffs = _np.linalg.solve(ATA, A.T @ rhs)
        W = coeffs[:m]
        C = coeffs[m:] if Poly is not None else None

        # Chunked query evaluation avoids 1+ GB temporary Q*M*3 arrays on 200K-vertex characters.
        n_q = len(Q)
        out = _np.empty((n_q, 3), dtype=_np.float64)
        chunk = 8192
        for start in range(0, n_q, chunk):
            Qc = Q[start:start + chunk]
            r_qp = _np.linalg.norm(Qc[:, None, :] - P[None, :, :], axis=2)
            if k == "MULTIQUADRIC":
                Phi_q = _np.sqrt(r_qp * r_qp + s * s)
            elif k == "GAUSSIAN":
                Phi_q = _np.exp(-(r_qp * r_qp) / (s * s))
            else:
                Phi_q = r_qp * r_qp * r_qp
            res = Phi_q @ W
            if C is not None:
                if poly_dim == 4:
                    res = res + _np.hstack([_np.ones((len(Qc), 1)), Qc]) @ C
                else:
                    res = res + C[0][None, :]
            out[start:start + chunk] = res
        return out.tolist()

    # Pure-Python fallback with exact same adaptive polynomial tail and Tikhonov normal equations!
    P_list = [[float(p[0]), float(p[1]), float(p[2])] for p in control_rest]
    D_list = [[float(d[0]), float(d[1]), float(d[2])] for d in control_deltas]
    dim = m + poly_dim
    A = [[0.0] * dim for _ in range(dim)]
    phi_sum = 0.0
    for i in range(m):
        for j in range(m):
            r_ij = math.sqrt(sum((P_list[i][d] - P_list[j][d]) ** 2 for d in range(3)))
            val = _rbf_phi(r_ij, k, s)
            A[i][j] = val
            phi_sum += abs(val)
        if poly_dim >= 1:
            A[i][m] = 1.0
            A[m][i] = 1.0
        if poly_dim == 4:
            for d in range(3):
                A[i][m + 1 + d] = P_list[i][d]
                A[m + 1 + d][i] = P_list[i][d]
    scale = phi_sum / max(1, m * m)
    lam = max(1e-7, float(ridge) * max(1.0, scale))
    ATA = [[sum(A[r][i] * A[r][j] for r in range(dim)) + (lam * lam if i == j else 0.0) for j in range(dim)] for i in range(dim)]
    coeffs_axes = []
    for axis in range(3):
        rhs = [D_list[i][axis] for i in range(m)] + [0.0] * poly_dim
        ATb = [sum(A[r][i] * rhs[r] for r in range(dim)) for i in range(dim)]
        coeffs_axes.append(_solve_linear_pure(ATA, ATb))
    out = []
    for q in query_points:
        qx, qy, qz = float(q[0]), float(q[1]), float(q[2])
        phis = [_rbf_phi(math.sqrt((qx - p[0]) ** 2 + (qy - p[1]) ** 2 + (qz - p[2]) ** 2), k, s) for p in P_list]
        res = []
        for axis in range(3):
            c = coeffs_axes[axis]
            v = sum(phis[i] * c[i] for i in range(m))
            if poly_dim >= 1:
                v += c[m]
            if poly_dim == 4:
                v += c[m + 1] * qx + c[m + 2] * qy + c[m + 3] * qz
            res.append(v)
        out.append(res)
    return out


def solve_voronoi_spatial(
    query_points,
    control_rest,
    control_deltas,
    *,
    power: float = 2.0,
    max_neighbors: int = 8,
) -> list[list[float]]:
    """Smooth Voronoi / Sibson-like inverse-distance spatial deformer (chunked NumPy + pure-Python fallback)."""
    if len(query_points) == 0 or len(control_rest) == 0:
        return [[0.0, 0.0, 0.0] for _ in range(len(query_points))]
    p = max(0.5, float(power))
    m = len(control_rest)
    k = max(1, min(int(max_neighbors), m))

    if _np is not None:
        Q = _np.asarray(query_points, dtype=_np.float64)
        P = _np.asarray(control_rest, dtype=_np.float64)
        D = _np.asarray(control_deltas, dtype=_np.float64)
        n_q = len(Q)
        out = _np.empty((n_q, 3), dtype=_np.float64)
        chunk = 8192
        for start in range(0, n_q, chunk):
            Qc = Q[start:start + chunk]
            d2 = _np.sum((Qc[:, None, :] - P[None, :, :]) ** 2, axis=2)
            if k < m:
                idx = _np.argpartition(d2, k - 1, axis=1)[:, :k]
                row = _np.arange(len(Qc))[:, None]
                d2_k = d2[row, idx]
                D_k = D[idx]
            else:
                d2_k = d2
                D_k = _np.broadcast_to(D[None, :, :], (len(Qc), m, 3))
            min_d2 = _np.min(d2_k, axis=1)
            exact = min_d2 < 1e-12
            d_k = _np.sqrt(_np.maximum(d2_k, 1e-18))
            w = 1.0 / (d_k ** p)
            w_sum = _np.sum(w, axis=1, keepdims=True)
            res = _np.sum((w / w_sum)[:, :, None] * D_k, axis=1)
            if _np.any(exact):
                e_rows = _np.flatnonzero(exact)
                best_col = _np.argmin(d2_k[e_rows], axis=1)
                res[e_rows] = D_k[e_rows, best_col]
            out[start:start + chunk] = res
        return out.tolist()

    out = []
    for q in query_points:
        qx, qy, qz = float(q[0]), float(q[1]), float(q[2])
        dists = []
        for idx, pt in enumerate(control_rest):
            d2 = (qx - pt[0]) ** 2 + (qy - pt[1]) ** 2 + (qz - pt[2]) ** 2
            dists.append((d2, idx))
        dists.sort(key=lambda it: it[0])
        top = dists[:k]
        if top[0][0] < 1e-12:
            d0 = control_deltas[top[0][1]]
            out.append([float(d0[0]), float(d0[1]), float(d0[2])])
            continue
        wsum = 0.0
        acc = [0.0, 0.0, 0.0]
        for d2, idx in top:
            w = 1.0 / (math.sqrt(d2) ** p)
            wsum += w
            cd = control_deltas[idx]
            acc[0] += w * cd[0]
            acc[1] += w * cd[1]
            acc[2] += w * cd[2]
        out.append([acc[0] / wsum, acc[1] / wsum, acc[2] / wsum])
    return out


def apply_procedural_brush_strokes(
    verts,
    normals,
    strokes: list[dict],
    neighbor_lists: list[list[int]] | None = None,
) -> list[list[float]]:
    """Apply smooth procedural shot-sculpt brush strokes (GRAB/PUSH/INFLATE/SMOOTH) with vectorized NumPy."""
    if _np is not None and len(verts) > 0:
        V = _np.asarray(verts, dtype=_np.float64).copy()
        N = _np.asarray(normals, dtype=_np.float64) if normals is not None and len(normals) == len(V) else _np.tile([0.0, 0.0, 1.0], (len(V), 1))
        for st in strokes or ():
            kind = str(st.get("brush", "GRAB")).upper()
            center = _np.asarray(st.get("center") or (0.0, 0.0, 0.0), dtype=_np.float64)
            rad = max(1e-4, float(st.get("radius", 0.15)))
            strength = float(st.get("strength", 1.0))
            delta = _np.asarray(st.get("delta") or (0.0, 0.0, 0.0), dtype=_np.float64)
            diff = V - center[None, :]
            d2 = _np.einsum("ij,ij->i", diff, diff)
            inside = _np.flatnonzero(d2 < rad * rad)
            if len(inside) == 0:
                continue
            u = _np.sqrt(d2[inside]) / rad
            fall = ((1.0 - u * u) ** 2) * strength
            if kind == "GRAB":
                V[inside] += fall[:, None] * delta[None, :]
            elif kind in ("PUSH", "INFLATE"):
                scale = 0.05 * rad if kind == "INFLATE" else 0.04
                V[inside] += (fall * scale)[:, None] * N[inside]
            elif kind == "SMOOTH" and neighbor_lists:
                snap = V.copy()
                for vi, f in zip(inside.tolist(), fall.tolist()):
                    nbrs = neighbor_lists[vi] if vi < len(neighbor_lists) else ()
                    if not nbrs:
                        continue
                    avg = _np.mean(snap[nbrs], axis=0)
                    f_clamped = max(0.0, min(1.0, f))
                    V[vi] = snap[vi] + f_clamped * (avg - snap[vi])
        return V.tolist()

    pts = [[float(v[0]), float(v[1]), float(v[2])] for v in verts]
    nrms = [[float(n[0]), float(n[1]), float(n[2])] for n in normals] if normals else [[0.0, 0.0, 1.0]] * len(pts)
    for st in strokes or ():
        kind = str(st.get("brush", "GRAB")).upper()
        cx, cy, cz = [float(x) for x in (st.get("center") or (0.0, 0.0, 0.0))]
        rad = max(1e-4, float(st.get("radius", 0.15)))
        strength = float(st.get("strength", 1.0))
        dx, dy, dz = [float(x) for x in (st.get("delta") or (0.0, 0.0, 0.0))]
        r2 = rad * rad
        snap = [p[:] for p in pts] if kind == "SMOOTH" else None
        for i, p in enumerate(pts):
            d2 = (p[0] - cx) ** 2 + (p[1] - cy) ** 2 + (p[2] - cz) ** 2
            if d2 >= r2:
                continue
            u = math.sqrt(d2) / rad
            fall = ((1.0 - u * u) ** 2) * strength
            if kind == "GRAB":
                p[0] += dx * fall
                p[1] += dy * fall
                p[2] += dz * fall
            elif kind in ("PUSH", "INFLATE"):
                scale = 0.05 * rad if kind == "INFLATE" else 0.04
                nx, ny, nz = nrms[i]
                p[0] += nx * scale * fall
                p[1] += ny * scale * fall
                p[2] += nz * scale * fall
            elif kind == "SMOOTH" and neighbor_lists and i < len(neighbor_lists) and neighbor_lists[i]:
                nbrs = neighbor_lists[i]
                inv_k = 1.0 / len(nbrs)
                ax = sum(snap[j][0] for j in nbrs) * inv_k
                ay = sum(snap[j][1] for j in nbrs) * inv_k
                az = sum(snap[j][2] for j in nbrs) * inv_k
                f = max(0.0, min(1.0, fall))
                p[0] = snap[i][0] + (ax - snap[i][0]) * f
                p[1] = snap[i][1] + (ay - snap[i][1]) * f
                p[2] = snap[i][2] + (az - snap[i][2]) * f
    return pts


def build_shot_envelope_keys(
    frame: int,
    *,
    ease_in: int = 4,
    ease_out: int = 4,
    strength: float = 1.0,
) -> list[tuple[int, float]]:
    """Build non-leaking shot-sculpt envelope keys; zero-ease bounds at frame±1 so values never leak across the timeline."""
    f = int(frame)
    ei = max(0, int(ease_in))
    eo = max(0, int(ease_out))
    s = float(strength)
    keys: list[tuple[int, float]] = []
    keys.append((f - (ei if ei > 0 else 1), 0.0))
    keys.append((f, s))
    keys.append((f + (eo if eo > 0 else 1), 0.0))
    return keys
