# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 3D mesh conforming: UV transfer, facial loop/cavity matching, ARAP ICP, and detail projection.

Zero ``bpy`` and zero SciPy dependencies.
"""

import math
import numpy as np

from . import (
    char_conform_body3d as body3d, char_conform_collar as collar, char_conform_coverage as cov, char_conform_ear3d as ear3d,
    char_conform_face3d as face3d, char_conform_hand3d as hand3d, char_conform_landmarks as lm_mod,
    char_conform_mesh3d_metrics as metrics, char_conform_transfer as xfer, face_rig_mesh,
)
from .char_conform_spec import validate_landmark_pairs

_PROJ_DEFAULTS = {"SOFT": 0.25, "BALANCED": 0.65, "TIGHT_SCULPT": 1.0}
_PROJ_STIFF = {"SOFT": 1.30, "BALANCED": 1.0, "TIGHT_SCULPT": 0.72}


def build_mesh_edges(tris):
    """Return unique sorted undirected edges ``(E, 2)`` as ``int32``."""
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    if not len(t): return np.zeros((0, 2), dtype=np.int32)
    raw = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]], axis=0)
    lo, hi = np.minimum(raw[:, 0], raw[:, 1]), np.maximum(raw[:, 0], raw[:, 1])
    lo, hi = lo[lo != hi], hi[lo != hi]
    if not len(lo): return np.zeros((0, 2), dtype=np.int32)
    uniq = np.unique((lo.astype(np.uint64) << np.uint64(32)) | hi.astype(np.uint64))
    return np.column_stack([(uniq >> np.uint64(32)).astype(np.int32), (uniq & np.uint64(0xFFFFFFFF)).astype(np.int32)])


def compute_vertex_normals(verts, tris):
    """Area-weighted unit vertex normals ``(N, 3)`` as ``float64`` (fast ``bincount``)."""
    v, t = np.asarray(verts, dtype=np.float64).reshape(-1, 3), np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    nv, n = len(v), np.zeros_like(v)
    if nv and len(t):
        fn = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
        t0, t1, t2 = t[:, 0], t[:, 1], t[:, 2]
        for ax in range(3):
            w = fn[:, ax]
            n[:, ax] = np.bincount(t0, weights=w, minlength=nv) + np.bincount(t1, weights=w, minlength=nv) + np.bincount(t2, weights=w, minlength=nv)
    lens = np.linalg.norm(n, axis=1); gd = lens > 1e-12
    n[gd] /= lens[gd, None]; n[~gd] = (0.0, 0.0, 1.0)
    return n


def _boundary_vertex_mask(n_verts, tris):
    t, mask = np.asarray(tris, dtype=np.int64).reshape(-1, 3), np.zeros(n_verts, dtype=bool)
    if not len(t) or n_verts == 0: return mask
    raw = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]], axis=0)
    packed = (np.minimum(raw[:, 0], raw[:, 1]).astype(np.uint64) << np.uint64(32)) | np.maximum(raw[:, 0], raw[:, 1]).astype(np.uint64)
    order = np.argsort(packed, kind="stable"); sp = packed[order]
    same_p, same_n = np.zeros(len(sp), dtype=bool), np.zeros(len(sp), dtype=bool)
    if len(sp) > 1: same_p[1:] = sp[1:] == sp[:-1]; same_n[:-1] = same_p[1:]
    bnd = raw[order[~(same_p | same_n)]]
    if len(bnd): mask[bnd.ravel()] = True
    return mask


def _dilate_mask(mask, edges):
    out = mask.copy()
    if len(edges): out[edges[:, 0]] |= mask[edges[:, 1]]; out[edges[:, 1]] |= mask[edges[:, 0]]
    return out


def classify_protected_vertices(verts, tris, *, region="AUTO"):
    """Return protection weights ``(N,)`` in ``[0, 1]`` for open boundary loops, 2-ring collar, and cavities."""
    v, t = np.asarray(verts, dtype=np.float64).reshape(-1, 3), np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    n, prot = len(v), np.zeros(len(v), dtype=np.float64)
    if n == 0 or len(t) == 0: return prot
    edges, same = build_mesh_edges(t), face_rig_mesh.weld(v)
    r0 = _boundary_vertex_mask(n, same[t])[same]; r0 = r0 if np.any(r0) else _boundary_vertex_mask(n, t)
    r1 = _dilate_mask(r0, edges); r2 = _dilate_mask(r1, edges)
    prot[r2], prot[r1], prot[r0] = np.maximum(prot[r2], 0.35), np.maximum(prot[r1], 0.70), 1.0
    rad = v - np.mean(v, axis=0)[None, :]
    ndot = np.sum(compute_vertex_normals(v, t) * (rad / np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-8)), axis=1)
    if np.any(r0):
        prot[_dilate_mask(_dilate_mask(r2, edges), edges) & (ndot < -0.15) & (~r0)] = 0.65
    elif str(region or "").upper() == "HEAD":
        inw = ndot < -0.40
        prot[_dilate_mask(inw, edges)] = np.maximum(prot[_dilate_mask(inw, edges)], 0.35); prot[inw] = np.maximum(prot[inw], 0.65)
    return np.clip(prot, 0.0, 1.0)


def enforce_symmetry_x(verts, rest_verts, pivot_x=0.0, strength=1.0):
    """Blend vertices with their nearest mirrored partners in ``rest_verts`` across ``x = pivot_x``."""
    v, rest = np.asarray(verts, dtype=np.float64).reshape(-1, 3), np.asarray(rest_verts, dtype=np.float64).reshape(-1, 3)
    if len(v) == 0 or len(v) != len(rest) or float(strength) <= 0.0: return v.copy()
    return body3d.apply_mirror_map(v, body3d.build_mirror_map(rest), pivot_x=pivot_x, strength=strength)


def _closest_point_tris(pts, a, b, c):
    ab, ac, ap, bp, cp = b - a, c - a, pts - a, pts - b, pts - c
    d1, d2, d3, d4, d5, d6 = np.sum(ab * ap, -1), np.sum(ac * ap, -1), np.sum(ab * bp, -1), np.sum(ac * bp, -1), np.sum(ab * cp, -1), np.sum(ac * cp, -1)
    vc, vb, va = d1 * d4 - d3 * d2, d5 * d2 - d1 * d6, d3 * d6 - d5 * d4; denom = va + vb + vc
    sd = np.where(np.abs(denom) > 1e-18, denom, 1.0); w1, w2 = vb / sd, vc / sd; w0 = 1.0 - w1 - w2
    t_bc = (d4 - d3) / np.where(np.abs((d4 - d3) + (d5 - d6)) > 1e-18, (d4 - d3) + (d5 - d6), 1.0)
    t_ac = d2 / np.where(np.abs(d2 - d6) > 1e-18, d2 - d6, 1.0); t_ab = d1 / np.where(np.abs(d1 - d3) > 1e-18, d1 - d3, 1.0)
    for mask, b0, b1, b2 in (((va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0), 0.0, 1.0 - t_bc, t_bc),
                             ((vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0), 1.0 - t_ac, 0.0, t_ac),
                             ((vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0), 1.0 - t_ab, t_ab, 0.0),
                             ((d6 >= 0.0) & (d5 <= d6), 0.0, 0.0, 1.0), ((d3 >= 0.0) & (d4 <= d3), 0.0, 1.0, 0.0), ((d1 <= 0.0) & (d2 <= 0.0), 1.0, 0.0, 0.0)):
        w0, w1, w2 = np.where(mask, b0, w0), np.where(mask, b1, w1), np.where(mask, b2, w2)
    q = w0[..., None] * a + w1[..., None] * b + w2[..., None] * c
    return q, w0, w1, w2, np.sum((q - pts) ** 2, axis=-1)


def conform_by_uv(src_verts, src_uvs, tgt_verts, tgt_tris, tgt_uvs):
    """Map source vertices onto target mesh surface using exact 2D UV spatial-grid barycentric lookup."""
    sv, suv = np.asarray(src_verts, dtype=np.float64).reshape(-1, 3), np.asarray(src_uvs, dtype=np.float64).reshape(-1, 2)
    tv, tt, tuv = np.asarray(tgt_verts, dtype=np.float64).reshape(-1, 3), np.asarray(tgt_tris, dtype=np.int64).reshape(-1, 3), np.asarray(tgt_uvs, dtype=np.float64)
    if len(sv) == 0 or len(tt) == 0:
        return sv.copy(), {"matched_count": 0, "fallback_count": int(len(sv)), "uv_coverage": 0.0}
    tri_uv = tuv.reshape(len(tt), 3, 2) if tuv.ndim == 3 else tuv.reshape(-1, 2)[tt]
    u0, u1, u2, v0, v1, v2 = tri_uv[:, 0], tri_uv[:, 1], tri_uv[:, 2], tv[tt[:, 0]], tv[tt[:, 1]], tv[tt[:, 2]]
    all_uv = tri_uv.reshape(-1, 2); uv_lo, uv_sp = all_uv.min(axis=0), np.maximum(all_uv.max(axis=0) - all_uv.min(axis=0), 1e-6)
    g = max(16, min(64, int(math.sqrt(max(len(tt), 1)))))
    t_min, t_max = np.clip(np.floor((tri_uv.min(axis=1) - uv_lo) / uv_sp * g).astype(np.int32), 0, g - 1), np.clip(np.floor((tri_uv.max(axis=1) - uv_lo) / uv_sp * g).astype(np.int32), 0, g - 1)
    cells = {}
    for ti in range(len(tt)):
        for cy in range(int(t_min[ti, 1]), int(t_max[ti, 1]) + 1):
            for cx in range(int(t_min[ti, 0]), int(t_max[ti, 0]) + 1): cells.setdefault((cx, cy), []).append(ti)
    cells = {k: np.array(val, dtype=np.int64) for k, val in cells.items()}
    out, matched, fallback, sc = sv.copy(), 0, 0, np.clip(np.floor((suv - uv_lo) / uv_sp * g).astype(np.int32), 0, g - 1)
    for i in range(len(sv)):
        p, hit, cands = suv[i], False, cells.get((int(sc[i, 0]), int(sc[i, 1])))
        if cands is not None and len(cands):
            a, b, c = u0[cands], u1[cands], u2[cands]; ab, ac, ap = b - a, c - a, p[None, :] - a
            det = ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]; gd = np.abs(det) > 1e-12
            if np.any(gd):
                inv = np.where(gd, 1.0 / np.where(gd, det, 1.0), 0.0)
                w1, w2 = (ap[:, 0] * ac[:, 1] - ap[:, 1] * ac[:, 0]) * inv, (ab[:, 0] * ap[:, 1] - ab[:, 1] * ap[:, 0]) * inv
                w0 = 1.0 - w1 - w2; ins = gd & (w0 >= -1e-5) & (w1 >= -1e-5) & (w2 >= -1e-5)
                if np.any(ins):
                    k = int(np.flatnonzero(ins)[0]); ti = int(cands[k])
                    out[i], matched, hit = w0[k] * v0[ti] + w1[k] * v1[ti] + w2[k] * v2[ti], matched + 1, True
        if not hit:
            _, w0, w1, w2, d2 = _closest_point_tris(p[None, :], u0, u1, u2); ti = int(np.argmin(d2))
            out[i], fallback = w0[ti] * v0[ti] + w1[ti] * v1[ti] + w2[ti] * v2[ti], fallback + 1
    return out, {"matched_count": matched, "fallback_count": fallback, "uv_coverage": float(matched) / float(max(len(sv), 1))}


def solve_laplacian_cg(n_verts, edges, rhs, diag_w, lam, *, edge_weights=None, max_iter=40, tol=1e-5):
    """Solve ``(diag(diag_w) + lam * L) x = rhs`` via Jacobi-preconditioned CG (fast ``bincount`` matvec)."""
    b, w = np.asarray(rhs, dtype=np.float64).reshape(n_verts, 3), np.asarray(diag_w, dtype=np.float64)
    w3 = w[:, None] if w.ndim == 1 else w.reshape(n_verts, 3)
    if n_verts == 0: return np.zeros((0, 3), dtype=np.float64)
    lam_f, has_e = max(float(lam), 0.0), len(edges) > 0 and max(float(lam), 0.0) > 0.0
    u, v = (edges[:, 0], edges[:, 1]) if len(edges) else (np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.int32))
    ew = np.ones(len(edges)) if edge_weights is None else np.asarray(edge_weights, dtype=np.float64).reshape(len(edges))
    deg = (np.bincount(u, weights=ew, minlength=n_verts) + np.bincount(v, weights=ew, minlength=n_verts)) if len(edges) else np.zeros(n_verts)
    ew_lam, inv_d = lam_f * ew, 1.0 / np.maximum(w3 + lam_f * deg[:, None] + 1e-8, 1e-8)

    def _mv(x):
        y = (w3 + 1e-8) * x
        if has_e:
            for ax in range(3):
                d = (x[u, ax] - x[v, ax]) * ew_lam
                y[:, ax] += np.bincount(u, weights=d, minlength=n_verts) - np.bincount(v, weights=d, minlength=n_verts)
        return y

    x = inv_d * b; r = b - _mv(x); p = z = inv_d * r
    rz, bn = np.sum(r * z, axis=0), np.maximum(np.sum(b * b, axis=0), 1e-16)
    for _ in range(max_iter):
        if np.all(np.sum(r * r, axis=0) <= (tol * tol) * bn): break
        ap = _mv(p); pap = np.sum(p * ap, axis=0)
        al = np.where(pap > 1e-18, rz / np.where(pap > 1e-18, pap, 1.0), 0.0)
        x += p * al[None, :]; r -= ap * al[None, :]; z = inv_d * r; rzn = np.sum(r * z, axis=0)
        p, rz = z + p * np.where(rz > 1e-18, rzn / np.where(rz > 1e-18, rz, 1.0), 0.0)[None, :], rzn
    return x


def _make_mesh_nearest_query(tgt_verts, tgt_tris):
    tv, tt = np.asarray(tgt_verts, dtype=np.float64).reshape(-1, 3), np.asarray(tgt_tris, dtype=np.int64).reshape(-1, 3)
    v0, v1, v2, vn = tv[tt[:, 0]], tv[tt[:, 1]], tv[tt[:, 2]], compute_vertex_normals(tv, tt)
    vn0, vn1, vn2 = vn[tt[:, 0]], vn[tt[:, 1]], vn[tt[:, 2]]
    t_min, t_max, kc = np.minimum(np.minimum(v0, v1), v2), np.maximum(np.maximum(v0, v1), v2), min(24, len(tt))

    def _q(pts):
        qi = np.asarray(pts, dtype=np.float64).reshape(-1, 3); n = len(qi)
        op, on = np.empty((n, 3)), np.empty((n, 3))
        if not len(tt) or n == 0: return qi.copy(), np.tile([0.0, 0.0, 1.0], (n, 1))
        for i0 in range(0, n, 128):
            qc = qi[i0:i0 + 128]
            da = np.maximum(0.0, np.maximum(t_min[None, :, :] - qc[:, None, :], qc[:, None, :] - t_max[None, :, :]))
            cand = np.argpartition(np.sum(da * da, axis=2), kc - 1, axis=1)[:, :kc] if len(tt) > kc else np.broadcast_to(np.arange(len(tt), dtype=np.int64)[None, :], (len(qc), len(tt)))
            cp, w0, w1, w2, d2 = _closest_point_tris(qc[:, None, :], v0[cand], v1[cand], v2[cand])
            bi, rows = np.argmin(d2, axis=1), np.arange(len(qc)); ti = cand[rows, bi]; op[i0:i0 + 128] = cp[rows, bi]
            in_n = w0[rows, bi, None] * vn0[ti] + w1[rows, bi, None] * vn1[ti] + w2[rows, bi, None] * vn2[ti]
            nl = np.linalg.norm(in_n, axis=1); gd = nl > 1e-8; in_n[gd] /= nl[gd, None]; in_n[~gd] = (0.0, 0.0, 1.0); on[i0:i0 + 128] = in_n
        return op, on
    return _q


def _call_nearest(query_fn, pts):
    res = query_fn(pts)
    return np.asarray(res[0], dtype=np.float64).reshape(-1, 3), np.asarray(res[1], dtype=np.float64).reshape(-1, 3)


def _min_dist_to_pts(pts, ref_pts):
    if not len(ref_pts) or not len(pts): return np.full(len(pts), np.inf, dtype=np.float64)
    rp, out = (ref_pts[::max(1, len(ref_pts) // 512)] if len(ref_pts) > 512 else ref_pts), np.empty(len(pts), dtype=np.float64)
    for i0 in range(0, len(pts), 512):
        out[i0:i0 + 512] = np.sqrt(np.maximum(np.min(np.sum((pts[i0:i0 + 512, None, :] - rp[None, :, :]) ** 2, axis=2), axis=1), 0.0))
    return out


def _wrap_yaw_query(q_fn, center, rot):
    def _q(pts):
        p_w = (np.asarray(pts, dtype=np.float64).reshape(-1, 3) - center) @ rot + center
        qp, qn = _call_nearest(q_fn, p_w)
        return (qp - center) @ rot.T + center, qn @ rot.T
    return _q


def conform_mesh_3d(
    src_verts, src_tris, tgt_verts, tgt_tris, *, region="AUTO", custom_pairs=(), match_by_uv=False,
    src_uvs=None, tgt_uvs=None, symmetry_x=True, preserve_loops=True, stiffness=1.0, iterations=4,
    nearest_query=None, src_query_builder=None, src_eyeballs=None, tgt_eyeballs=None,
    projection_mode="BALANCED", detail_projection=None, lock_weights=None,
    lock_behavior="PRESERVE_SHAPE", out_arrays=None,
):
    """Conform source character mesh onto target 3D mesh via UV or landmark + facial-loop + ARAP ICP + detail pass."""
    def solve(keep_socket_depth, arrays):
        return _solve_mesh(
            src_verts, src_tris, tgt_verts, tgt_tris, region=region, custom_pairs=custom_pairs, match_by_uv=match_by_uv,
            src_uvs=src_uvs, tgt_uvs=tgt_uvs, symmetry_x=symmetry_x, preserve_loops=preserve_loops,
            stiffness=stiffness, iterations=iterations, nearest_query=nearest_query, src_query_builder=src_query_builder,
            src_eyeballs=src_eyeballs, tgt_eyeballs=tgt_eyeballs, projection_mode=projection_mode,
            detail_projection=detail_projection, lock_weights=lock_weights, lock_behavior=lock_behavior,
            keep_socket_depth=keep_socket_depth, out_arrays=arrays,
        )
    return metrics.check_socket_fit(solve, out_arrays)


def _solve_mesh(
    src_verts, src_tris, tgt_verts, tgt_tris, *, region, custom_pairs, match_by_uv, src_uvs, tgt_uvs,
    symmetry_x, preserve_loops, stiffness, iterations, nearest_query, src_query_builder, src_eyeballs,
    tgt_eyeballs, projection_mode, detail_projection, lock_weights, lock_behavior, keep_socket_depth, out_arrays,
):
    sv, st = np.asarray(src_verts, dtype=np.float64).reshape(-1, 3), np.asarray(src_tris, dtype=np.int64).reshape(-1, 3)
    tv, tt = np.asarray(tgt_verts, dtype=np.float64).reshape(-1, 3), np.asarray(tgt_tris, dtype=np.int64).reshape(-1, 3)
    req_r = str(region or "AUTO").upper()
    resolved = lm_mod.detect_region(sv, st) if req_r == "AUTO" else (req_r if req_r in ("HEAD", "BODY", "FULL_BODY") else "FULL_BODY")
    pm = str(projection_mode or "BALANCED").upper(); pm = pm if pm in _PROJ_DEFAULTS else "BALANCED"
    d_proj = _PROJ_DEFAULTS[pm] if detail_projection is None else float(np.clip(detail_projection, 0.0, 1.0))
    l_beh = "PIN_WORLD" if str(lock_behavior or "").upper() == "PIN_WORLD" else "PRESERVE_SHAPE"
    lock_w = np.clip(np.asarray(lock_weights, dtype=np.float64).reshape(len(sv)), 0.0, 1.0) if (lock_weights is not None and len(sv)) else np.zeros(len(sv))
    warnings, min_iou_before = [], metrics.min_ortho_iou(sv, st, tv, tt)
    q_fn = nearest_query if callable(nearest_query) else _make_mesh_nearest_query(tv, tt)
    if len(sv) == 0 or len(tv) == 0:
        out_arrays["per_vert_mm"] = np.zeros(len(sv))
        return sv.copy(), {"region": resolved, "mode": "MESH_3D", "mean_surface_mm": 0.0, "p95_surface_mm": 0.0, "max_surface_mm": 0.0,
                           "landmark_mean_mm": 0.0, "min_iou_before": round(min_iou_before, 4), "min_iou_after": round(min_iou_before, 4),
                           "inverted_normal_pct": 0.0, "local_foldover_pct": 0.0, "target_asymmetry_mm": 0.0, "eye_loop_mean_mm": 0.0, "warnings": ["empty mesh"]}
    valid_pairs = validate_landmark_pairs(custom_pairs or ())
    if match_by_uv and src_uvs is not None and tgt_uvs is not None:
        out_v, uv_stats = conform_by_uv(sv, src_uvs, tv, tt, tgt_uvs)
        if l_beh == "PIN_WORLD":
            out_v[lock_w >= 0.99] = sv[lock_w >= 0.99]
        folded_pct = xfer.local_foldover_pct(sv, out_v, st, build_mesh_edges(st))
        if uv_stats["fallback_count"] > 0: warnings.append(f"UV fallback used on {uv_stats['fallback_count']} vertices")
        d_mm = np.linalg.norm(out_v - _call_nearest(q_fn, out_v)[0], axis=1) * 1000.0
        out_arrays["per_vert_mm"] = d_mm
        return out_v, {"region": resolved, "mode": "MESH_3D_UV", "uv_stats": uv_stats, "mean_surface_mm": round(float(np.mean(d_mm)), 4),
                       "p95_surface_mm": round(float(np.percentile(d_mm, 95)), 4), "max_surface_mm": round(float(np.max(d_mm)), 4),
                       "landmark_mean_mm": 0.0, "min_iou_before": round(min_iou_before, 4), "min_iou_after": round(metrics.min_ortho_iou(out_v, st, tv, tt), 4),
                       "inverted_normal_pct": round(xfer.inverted_normal_pct(sv, out_v, st), 3), "local_foldover_pct": round(folded_pct, 3),
                       "target_asymmetry_mm": 0.0, "eye_loop_mean_mm": 0.0, "iterations": 0, "matched_landmarks": 0, "warnings": warnings}

    yaw_t = lm_mod.estimate_character_yaw(tv, tt, region=resolved)
    c_t, r_t = (tv.mean(axis=0), lm_mod.yaw_rotation_z(-yaw_t)) if abs(yaw_t) >= math.radians(1.5) else (None, None)
    sv_pin = ((sv - c_t) @ r_t.T + c_t) if r_t is not None else sv
    if r_t is not None:
        tv, q_fn = (tv - c_t) @ r_t.T + c_t, _wrap_yaw_query(q_fn, c_t, r_t)
        valid_pairs = [{**p, "target": ((np.asarray(p["target"], dtype=np.float64) - c_t) @ r_t.T + c_t).tolist()} for p in valid_pairs]
        if isinstance(tgt_eyeballs, dict): tgt_eyeballs = {k: ((np.asarray(v[0], dtype=np.float64) - c_t) @ r_t.T + c_t, float(v[1])) for k, v in tgt_eyeballs.items()}
    yaw_s = lm_mod.estimate_character_yaw(sv, st, region=resolved)
    sv_mir = (sv - sv.mean(axis=0)) @ lm_mod.yaw_rotation_z(-yaw_s).T if abs(yaw_s) >= math.radians(1.5) else sv
    src_lm, tgt_lm = lm_mod.extract_mesh_landmarks(sv, st, region=resolved, eyeballs=src_eyeballs), lm_mod.extract_mesh_landmarks(tv, tt, region=resolved, canonicalize_yaw=False, eyeballs=tgt_eyeballs)
    m_src, m_tgt, m_w, m_names = lm_mod.match_landmarks(src_lm, tgt_lm, custom_pairs=valid_pairs)
    pins = [(int(np.argmin(np.sum((sv - np.asarray(p["source"])[None, :]) ** 2, axis=1))), np.asarray(p["target"], dtype=np.float64), 4.0 * float(p["weight"])) for p in valid_pairs]
    s_diag, t_diag = max(float(np.linalg.norm(sv.max(axis=0) - sv.min(axis=0))), 1e-6), max(float(np.linalg.norm(tv.max(axis=0) - tv.min(axis=0))), 1e-6)
    ext_r = t_diag / s_diag
    if len(m_src) >= 3:
        scale, rot, trans = lm_mod.umeyama_similarity(m_src, m_tgt, m_w)
        if not valid_pairs and not (0.35 * ext_r <= scale <= 2.8 * ext_r):
            scale, rot, trans = ext_r, np.eye(3), tv.mean(axis=0) - ext_r * sv.mean(axis=0)
            warnings.append("landmark scale outside bounds; fell back to centroid scale")
    else:
        scale, rot, trans = ext_r, np.eye(3), tv.mean(axis=0) - ext_r * sv.mean(axis=0)
        warnings.append("fewer than 3 matched landmarks; used bounding-box alignment")

    verts = lm_mod.apply_similarity(sv, scale, rot, trans)
    umeyama_v, edges = verts.copy(), build_mesh_edges(st)
    al_slm = {"points": {k: lm_mod.apply_similarity(p[None, :], scale, rot, trans)[0] for k, p in src_lm["points"].items()}, "sources": src_lm["sources"]}
    m_src_al = lm_mod.apply_similarity(m_src, scale, rot, trans) if len(m_src) else m_src
    if resolved in ("BODY", "FULL_BODY") and al_slm["points"]:
        lks = list(al_slm["points"].keys()); la = np.stack([al_slm["points"][k] for k in lks], axis=0)
        cin = np.vstack([verts, m_src_al, la]) if len(m_src_al) else np.vstack([verts, la])
        combo, lw_all = body3d.align_limb_poses(cin, al_slm, tgt_lm, edges=edges, tgt_verts=tv, return_limb_weight=True)
        nv, nm = len(verts), len(m_src_al)
        verts = body3d.prerelax_limb_transitions(umeyama_v, combo[:nv], lw_all[:nv], edges, solve_laplacian_cg, xfer.compute_arap_rhs_dx)
        m_src_al = combo[nv:nv + nm] if nm else m_src_al
        for ki, k in enumerate(lks): al_slm["points"][k] = combo[nv + nm + ki]
    aligned_ref = verts.copy()
    parts_info = body3d.classify_body_parts_and_digits(aligned_ref, al_slm) if resolved in ("BODY", "FULL_BODY") else None
    digit_m = parts_info["digit_mask"] if parts_info else np.zeros(len(sv), dtype=bool)
    s_lock = (lambda s: body3d.lock_digit_arap_scales(s, parts_info)) if parts_info else None
    cav_mask, lp_vi, lp_tgts, lp_w, matched_tgt_set, er_s, er_t, eye_lp_m, tgt_lps = face3d.extract_face_guidance(aligned_ref, st, tv, tt, al_slm, tgt_lm, resolved)
    cut_c, cut_n = face3d.fit_neck_cut_plane(tv, tt, tgt_lps) if resolved == "HEAD" else (np.zeros(3), np.array([0.0, 0.0, 1.0]))
    stiff = float(np.clip(stiffness, 0.1, 5.0)) * _PROJ_STIFF[pm]
    neck_cut = (cut_c, cut_n) if resolved == "HEAD" else None
    tgt_ears_pre = ear3d.detect_ear_envelopes(tv, tt, tgt_lm, neck_cut=neck_cut) if resolved in ("HEAD", "FULL_BODY") else None
    src_ears_pre = ear3d.detect_ear_envelopes(aligned_ref, st, al_slm) if resolved in ("HEAD", "FULL_BODY") else None
    has_ear_l = bool(src_ears_pre and tgt_ears_pre and src_ears_pre.get("L") and tgt_ears_pre.get("L"))
    has_ear_r = bool(src_ears_pre and tgt_ears_pre and src_ears_pre.get("R") and tgt_ears_pre.get("R"))
    ear_pins, keep_lm = [], np.ones(len(m_src_al), dtype=bool)
    if len(m_src_al):
        m_w = m_w.copy()
        for mi, nm in enumerate(m_names):
            if nm.startswith(("EAR_", "ear_")):
                if (has_ear_l and nm.endswith(("_L", "_l"))) or (has_ear_r and nm.endswith(("_R", "_r"))): keep_lm[mi] = False; continue
                m_w[mi] = max(m_w[mi], 2.2)
                if resolved == "HEAD" and src_lm["sources"].get(nm) == "FOUND" and tgt_lm["sources"].get(nm) == "FOUND":
                    ear_pins.append((int(np.argmin(np.sum((aligned_ref - m_src_al[mi][None, :]) ** 2, axis=1))), m_tgt[mi], 0.55))
    ms_r, mt_r, mw_r = (m_src_al[keep_lm], m_tgt[keep_lm], m_w[keep_lm]) if len(m_src_al) else (m_src_al, m_tgt, m_w)
    rbf_s, rbf_t, rbf_w = ((np.vstack([ms_r, er_s]), np.vstack([mt_r, er_t]), np.concatenate([mw_r, np.full(len(er_s), 2.2)])) if (len(er_s) and len(ms_r))
                           else ((er_s, er_t, np.full(len(er_s), 2.2)) if len(er_s) else (ms_r, mt_r, mw_r)))
    post_slm, post_eb = al_slm, ({k: (lm_mod.apply_similarity(np.asarray(v[0])[None, :], scale, rot, trans)[0], float(v[1]) * scale) for k, v in src_eyeballs.items()} if isinstance(src_eyeballs, dict) else None)
    if len(rbf_s) >= 3:
        rbf_fit = lm_mod.fit_rbf_warp(rbf_s, rbf_t, reg=0.06 * stiff, weights=rbf_w)
        disp = lm_mod.eval_rbf_warp(rbf_fit, verts) - verts
        if resolved == "HEAD":
            hc0 = (verts - cut_c[None, :]) @ cut_n
            if np.any(hc0 < -0.02 * t_diag):
                band = (hc0 >= -0.01 * t_diag) & (hc0 <= 0.06 * t_diag)
                d_nk = np.median(disp[band], axis=0) if np.any(band) else np.zeros(3)
                wb = lm_mod._smoothstep(hc0, -0.04 * t_diag, 0.03 * t_diag)[:, None]
                disp = wb * disp + (1.0 - wb) * d_nk[None, :]
        dlen, r0, r1 = np.linalg.norm(disp, axis=1), 0.22 * t_diag, 0.35 * t_diag; ov = dlen > r0
        if np.any(ov): disp[ov] *= ((r0 + (r1 - r0) * np.tanh((dlen[ov] - r0) / max(r1 - r0, 1e-9))) / np.maximum(dlen[ov], 1e-12))[:, None]
        verts = cov.damp_foldovers_rot_aware(aligned_ref, aligned_ref, verts + disp, st, edges, passes=2)
        post_slm = {"points": {k: lm_mod.eval_rbf_warp(rbf_fit, p[None, :])[0] for k, p in al_slm["points"].items()}, "sources": al_slm["sources"]}
        if post_eb: post_eb = {k: (lm_mod.eval_rbf_warp(rbf_fit, c[None, :])[0], r) for k, (c, r) in post_eb.items()}

    verts, rest_ov_m, ap_bag_m, ear_lp, ap_lp, bag_lp, _ear_r, src_ears, tgt_ears, tgt_ap, tgt_cav, _s_map = cov.run_head_feature_prewarps(
        verts, st, edges, tv, tt, post_slm, tgt_lm, resolved, cav_mask,
        cut_c=cut_c, cut_n=cut_n, lock_w=lock_w, tgt_ears_pre=tgt_ears_pre, src_eyeballs=post_eb, tgt_eyeballs=tgt_eyeballs,
        keep_socket_depth=keep_socket_depth,
    )
    if resolved in ("BODY", "FULL_BODY") and parts_info is not None:
        verts, d_rest_m, d_ids, d_polys = hand3d.prealign_hand_digits(verts, st, edges, tv, tt, post_slm, tgt_lm, lock_w=lock_w)
        rest_ov_m |= d_rest_m; parts_info["digit_ids"], parts_info["tgt_digit_polylines"] = d_ids, d_polys
    if l_beh == "PIN_WORLD" and np.any(lock_w > 0.0): verts = (1.0 - lock_w)[:, None] * verts + lock_w[:, None] * sv_pin
    x_rest_base = aligned_ref.copy()
    if np.any(rest_ov_m): x_rest_base[rest_ov_m] = verts[rest_ov_m]
    lp_icp_vi, lp_icp_tgts, lp_icp_w = cov.merge_soft_constraints((lp_vi, lp_tgts, lp_w), (bag_lp,))
    ap_vi, ap_tgts, ap_w = (np.zeros(0, dtype=np.int64), np.zeros((0, 3)), np.zeros(0)) if np.any(eye_lp_m) else ap_lp
    ear_vi, ear_tgts, ear_w = ear_lp

    prot = classify_protected_vertices(sv, st, region=resolved) if preserve_loops else np.zeros(len(sv))
    src_bnd, mean_deg = prot >= 0.99, max(2.0 * float(len(edges)) / float(max(len(sv), 1)), 1.0)
    lp_m = np.zeros(len(sv), dtype=bool)
    if len(lp_vi): lp_m[lp_vi] = True
    un_bnd = src_bnd & (~lp_m)
    area_w = cov.compute_vertex_areas(x_rest_base, st) if resolved == "HEAD" else np.ones(len(sv))
    cot_ew = cov.compute_cotangent_edge_weights(x_rest_base, st, edges) if (len(edges) and resolved == "HEAD") else np.ones(len(edges))
    if len(edges):
        eu, ev = edges[:, 0], edges[:, 1]; base_ew, ew_m = cot_ew / mean_deg, np.ones(len(edges))
        stiff_cav = cav_mask & (~ap_bag_m)
        ew_m = np.where(stiff_cav[eu] | stiff_cav[ev], np.maximum(ew_m, 2.2), ew_m)
        ew_m = np.where(lp_m[eu] | lp_m[ev], np.maximum(ew_m, 2.0), ew_m)
        if preserve_loops and np.any(un_bnd): ew_m = np.where(un_bnd[eu] | un_bnd[ev], np.maximum(ew_m, 4.0), ew_m)
        if l_beh == "PRESERVE_SHAPE" and np.any(lock_w > 0.0): ew_m *= 1.0 + 12.0 * np.maximum(lock_w[eu], lock_w[ev])
        edge_w = (cot_ew * ew_m) / mean_deg
    else:
        base_ew = edge_w = np.zeros(0)

    same_t = face_rig_mesh.weld(tv); tb_m = _boundary_vertex_mask(len(tv), same_t[tt])[same_t]
    if matched_tgt_set: tb_m[np.fromiter(matched_tgt_set, dtype=np.int64)] = False
    tgt_bnd_pts = tv[tb_m]
    x_sym, sym_err_mm, asym_scale = body3d.find_bilateral_plane_x(tv, tgt_lm=tgt_lm, query_fn=q_fn) if symmetry_x else (float(np.median(tv[:, 0])), 0.0, 1.0)
    mirror_map = body3d.build_mirror_map(sv_mir) if symmetry_x else None
    t_width = max(float(tv[:, 0].max() - tv[:, 0].min()), 1e-6)
    groin_z = float(tgt_lm["points"]["GROIN"][2]) if "GROIN" in tgt_lm["points"] else float(tv[:, 2].min() + 0.47 * np.ptp(tv[:, 2]))

    def _tb_w(qp):
        if not len(tgt_bnd_pts): return np.ones(len(qp))
        br = (0.015 if resolved == "HEAD" else 0.005) * t_diag
        tw = lm_mod._smoothstep(_min_dist_to_pts(qp, tgt_bnd_pts), 0.25 * br, br)
        return np.where(un_bnd, 0.75 + 0.25 * tw, tw)

    both_l = bool(src_ears and tgt_ears and src_ears.get("L") and tgt_ears.get("L"))
    both_r = bool(src_ears and tgt_ears and src_ears.get("R") and tgt_ears.get("R"))
    s_ear_m = {"ear_mask_l": src_ears["ear_mask_l"] if both_l else None, "ear_mask_r": src_ears["ear_mask_r"] if both_r else None} if src_ears else None
    t_ear_m = {"ear_mask_l": tgt_ears["ear_mask_l"] if both_l else None, "ear_mask_r": tgt_ears["ear_mask_r"] if both_r else None} if tgt_ears else None
    if resolved == "HEAD": s_rev_cut = t_rev_cut = neck_cut
    elif resolved == "FULL_BODY":
        sn_z = float(post_slm["points"]["NECK"][2]) if "NECK" in post_slm["points"] else float(verts[:, 2].min() + 0.80 * np.ptp(verts[:, 2]))
        tn_z = float(tgt_lm["points"]["NECK"][2]) if "NECK" in tgt_lm["points"] else float(tv[:, 2].min() + 0.80 * np.ptp(tv[:, 2]))
        s_rev_cut, t_rev_cut = (np.array([0.0, 0.0, sn_z]), np.array([0.0, 0.0, 1.0])), (np.array([0.0, 0.0, tn_z]), np.array([0.0, 0.0, 1.0]))
    else: s_rev_cut = t_rev_cut = None
    s_labels = cov.compute_part_labels(verts, s_ear_m, cav_mask, neck_cut=s_rev_cut)
    t_labels = cov.compute_part_labels(tv, t_ear_m, tgt_cav, neck_cut=t_rev_cut)
    tgt_cov_pts = cov.sample_target_coverage_points(tv, tt, compute_vertex_normals(tv, tt), t_labels, max_samples=2400) if (len(tt) and resolved in ("HEAD", "FULL_BODY")) else None

    x_rest, r_cache = x_rest_base.copy(), xfer.precompute_rest_frames(x_rest_base, edges, tris=st, edge_weights=cot_ew if len(edges) else None)
    iters = max(1, min(8, int(iterations))); n_passes, flip_sign = iters + (1 if iters >= 2 else 0), 1.0
    lam_hi, lam_lo = (6.0, 0.21) if resolved == "HEAD" else (8.0, 0.36)
    cut_collar = np.zeros(len(sv))

    for it in range(n_passes):
        frac = float(it) / float(max(1, n_passes - 1))
        if n_passes >= 3 and it == n_passes // 2:
            bm = (~cav_mask) & (~digit_m) & (lock_w < 0.5)
            x_rest[bm] = 0.35 * x_rest_base[bm] + 0.65 * verts[bm]
            r_cache = xfer.precompute_rest_frames(x_rest, edges, tris=st, edge_weights=cot_ew if len(edges) else None)
        src_n, (q_pts, q_n) = compute_vertex_normals(verts, st), _call_nearest(q_fn, verts)
        q_n = q_n * flip_sign; ndot = np.sum(src_n * q_n, axis=1)
        if it == 0 and float(np.median(ndot)) < -0.35:
            flip_sign, q_n, ndot = -1.0, -q_n, -ndot
            warnings.append("target normals appeared inverted; flipped normal compatibility sign")
        dists = np.linalg.norm(q_pts - verts, axis=1)
        med_d, max_d = float(np.clip(np.median(dists), 0.01 * t_diag, 0.06 * t_diag)), (0.16 * (1.0 - frac) + 0.065 * frac) * t_diag
        n_thr = np.where(dists <= 0.012 * t_diag, 0.12, 0.35)
        w_data = np.where(dists <= max_d, 1.0 / (1.0 + (dists / max(2.5 * med_d, 0.03 * t_diag)) ** 2), 0.0) * np.where(ndot >= n_thr, 0.15 + 0.85 * np.clip((ndot - n_thr) / np.maximum(0.80 - n_thr, 0.1), 0.0, 1.0), 0.0) * _tb_w(q_pts) * area_w
        w_data[cav_mask] = 0.0
        if len(lp_icp_vi): w_data[lp_icp_vi] *= np.where(lp_icp_w >= 2.4, 0.0, 0.25)
        if preserve_loops and np.any(un_bnd): w_data[un_bnd] *= 0.65
        if resolved == "HEAD":
            hc = (verts - cut_c[None, :]) @ cut_n
            w_data *= lm_mod._smoothstep(hc, -0.012 * t_diag, 0.032 * t_diag); cut_collar = 1.0 - lm_mod._smoothstep(hc, 0.0, 0.035 * t_diag)
        elif resolved in ("BODY", "FULL_BODY"):
            vx_r, qx_r = verts[:, 0] - x_sym, q_pts[:, 0] - x_sym
            w_data[(np.abs(vx_r) > 0.04 * t_width) & ((vx_r * qx_r) < 0.0) & (verts[:, 2] < groin_z + 0.05 * t_diag)] = 0.0
            w_data = body3d.filter_digit_and_axillary_corresp(verts, q_pts, w_data, parts_info, edges, tgt_lm=tgt_lm, t_diag=t_diag)
        if np.any(lock_w > 0.0): w_data *= 1.0 - lock_w
        lam, dw = stiff * (lam_hi * ((lam_lo / lam_hi) ** frac)), w_data.copy()
        rhs = w_data[:, None] * (q_pts - verts) + lam * xfer.compute_arap_rhs_dx(x_rest, verts, edges, edge_w, tris=st, rest_cache=r_cache, scale_lock_fn=s_lock)
        if it >= 1 and tgt_cov_pts is not None:
            sq = src_query_builder(verts, st) if callable(src_query_builder) else None
            dw_r, rhs_r, _acc = cov.accumulate_reverse_coverage(verts, st, src_n, s_labels, tgt_cov_pts, src_query_tri_fn=sq, flip_sign=flip_sign, med_d=med_d, t_diag=t_diag, x_sym=x_sym, mu=0.25 + 0.40 * frac, lock_weights=lock_w)
            dw += dw_r; rhs += rhs_r
        if len(lp_icp_vi): wl = lp_icp_w * (1.0 - lock_w[lp_icp_vi]); dw[lp_icp_vi] += wl; rhs[lp_icp_vi] += wl[:, None] * (lp_icp_tgts - verts[lp_icp_vi])
        if len(ap_vi):
            wa = ap_w * (1.0 - 0.55 * frac) * (1.0 - lock_w[ap_vi]); dw[ap_vi] += wa; rhs[ap_vi] += wa[:, None] * (ap_tgts - verts[ap_vi])
        if len(ear_vi) and frac < 0.99:
            we = ear_w * ((1.0 - frac) ** 1.2) * (1.0 - lock_w[ear_vi]); dw[ear_vi] += we; rhs[ear_vi] += we[:, None] * (ear_tgts - verts[ear_vi])
        if it < 2:
            for vi, pt_t, pw in ear_pins:
                if lock_w[vi] < 0.5: dw[vi] += pw; rhs[vi] += pw * (pt_t - verts[vi])
        for vi, pt_t, pw in pins: dw[vi] += pw; rhs[vi] += pw * (pt_t - verts[vi])
        if l_beh == "PIN_WORLD" and np.any(lock_w > 0.0): pw = 25.0 * lock_w; dw += pw; rhs += pw[:, None] * (sv_pin - verts)
        verts = cov.damp_foldovers_rot_aware(x_rest_base, verts, verts + (0.85 if it < n_passes - 1 else 1.0) * solve_laplacian_cg(len(verts), edges, rhs, dw, lam, edge_weights=edge_w, max_iter=60), st, edges, passes=1)
        if symmetry_x and asym_scale > 1e-3:
            verts = body3d.apply_mirror_map(verts, mirror_map, pivot_x=x_sym, strength=(0.45 if it < n_passes - 1 else 0.90) * asym_scale, lock_weights=(lock_w if l_beh == "PIN_WORLD" else None))

    verts = cov.stage2_fine_detail(verts, x_rest_base, st, edges, q_fn, flip_sign, t_diag, stiff, pm, d_proj, cav_mask, cut_collar, lock_w, l_beh, sv_pin, _tb_w, parts_info, tgt_lm, lp_vi, lp_tgts, lp_w, pins, base_ew, solve_laplacian_cg)
    verts = cov.damp_foldovers_rot_aware(x_rest_base, None, verts, st, edges, passes=3)
    if symmetry_x and asym_scale > 1e-3:
        fin_sym = asym_scale * (1.0 if sym_err_mm <= 0.15 else 0.45)
        verts = body3d.apply_mirror_map(verts, mirror_map, pivot_x=x_sym, strength=fin_sym, lock_weights=(lock_w if l_beh == "PIN_WORLD" else None))
    protected = lp_m | src_bnd | digit_m
    protected[ap_vi] = True
    protected[[vi for vi, _, _ in pins]] = True
    verts = cov.remove_lowfreq_normal_bias(verts, st, edges, q_fn, flip_sign, cav_mask, cut_collar, lock_w, t_diag,
                                          detail=(0.0 if pm == "SOFT" else d_proj), protected=protected)
    if l_beh == "PIN_WORLD" and np.any(lock_w >= 0.99):
        verts[lock_w >= 0.99] = sv_pin[lock_w >= 0.99]
    verts = xfer.repair_foldovers(aligned_ref, verts, st, edges, lock_w)
    cut = neck_cut if pm != "SOFT" and "NECK_OPENING" not in tgt_lps else None
    verts, d_mm = collar.taper_neck_overhang(verts, st, edges, aligned_ref, tv, tt, cut, cut_collar,
                                            protected | cav_mask | (lock_w > 0.0), t_diag, q_fn)
    out_arrays["per_vert_mm"] = d_mm
    lm_mm = 0.0
    if len(m_src):
        anc = np.unique(np.linspace(0, len(sv) - 1, min(64, len(sv))).astype(np.int64))
        lm_mm = float(np.mean(np.linalg.norm(lm_mod.eval_rbf_warp(lm_mod.fit_rbf_warp(sv[anc], verts[anc], reg=1e-4), m_src) - m_tgt, axis=1) * 1000.0))
    eye_ap_err = cov.measure_head_eye_error(verts, st, tgt_ap, tgt_lm, resolved)
    if eye_ap_err and not np.any(eye_lp_m):
        metrics.inspect_sockets(out_arrays, verts, st, tgt_ap, eye_ap_err, cav_mask, cut_collar)
    eye_mm = (float(np.mean(np.linalg.norm(verts[lp_vi[eye_lp_m]] - lp_tgts[eye_lp_m], axis=1) * 1000.0)) if np.any(eye_lp_m)
              else (float(eye_ap_err["rim_mean_mm"]) if isinstance(eye_ap_err, dict) else 0.0))
    inv_pct = xfer.inverted_normal_pct(aligned_ref, verts, st)
    local_fold_pct = xfer.local_foldover_pct(aligned_ref, verts, st, edges)
    if inv_pct > 2.0: warnings.append(f"{inv_pct:.2f}% triangles inverted normals during conform")
    out_verts = ((verts - c_t) @ r_t + c_t) if r_t is not None else verts
    return out_verts, {"region": resolved, "mode": "MESH_3D", "mean_surface_mm": round(float(np.mean(d_mm)), 4),
                       "p95_surface_mm": round(float(np.percentile(d_mm, 95)), 4), "max_surface_mm": round(float(np.max(d_mm)), 4),
                       "landmark_mean_mm": round(lm_mm, 4), "min_iou_before": round(min_iou_before, 4), "min_iou_after": round(metrics.min_ortho_iou(verts, st, tv, tt), 4),
                       "inverted_normal_pct": round(inv_pct, 3), "local_foldover_pct": round(local_fold_pct, 3),
                       "target_asymmetry_mm": round(sym_err_mm, 3), "eye_loop_mean_mm": round(eye_mm, 3),
                       "eye_aperture_height_ratio": (eye_ap_err["height_ratio"] if isinstance(eye_ap_err, dict) else 0.0),
                       "iterations": iters, "matched_landmarks": len(m_names), "warnings": warnings}


conform_to_mesh_3d = conform_mesh_3d
