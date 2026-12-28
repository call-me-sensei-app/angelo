# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy VFX Matchmoving math: GRIC H-vs-E selection, gauge-fixed GNC/Tukey BA, planar PnP & overscan."""

from __future__ import annotations

import math
import numpy as np

from .._shared.ransac_plane import ransac_fit_plane_np
from .._shared.robust import gric_score, huber_weight, mad_sigma, tukey_weight


def _skew(v):
    return np.array(
        [[0.0, -v[2], v[1]], [v[2], 0.0, -v[0]], [-v[1], v[0], 0.0]],
        dtype=np.float64,
    )


def _rodrigues_mat(rotvec):
    rv = np.asarray(rotvec, dtype=np.float64).reshape(3)
    theta = float(np.linalg.norm(rv))
    if theta < 1e-12:
        return np.eye(3, dtype=np.float64) + _skew(rv)
    k = rv / theta
    K = _skew(k)
    return np.eye(3, dtype=np.float64) + math.sin(theta) * K + (1.0 - math.cos(theta)) * (K @ K)


def _mat_to_rodrigues(R):
    tr = float(np.clip((np.trace(R) - 1.0) * 0.5, -1.0, 1.0))
    theta = math.acos(tr)
    if theta < 1e-8:
        return 0.5 * np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]], dtype=np.float64)
    s = 2.0 * math.sin(theta)
    if abs(s) < 1e-4 or theta > math.pi - 1e-4:
        vals, vecs = np.linalg.eigh(R + np.eye(3))
        axis = vecs[:, np.argmax(vals)]
        # Preserve consistent axis sign from skew part when non-zero
        sk = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]], dtype=np.float64)
        if float(np.dot(axis, sk)) < 0.0:
            axis = -axis
        return axis * theta
    return (theta / s) * np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]], dtype=np.float64)


def norm_uv_to_px(u, v, width_px, height_px, pixel_aspect=1.0):
    """Convert Blender bottom-left normalized [0, 1] marker coordinates into OpenCV top-left (+Y down) pixel coords."""
    px = float(u) * float(width_px)
    py = (1.0 - float(v)) * float(height_px)
    return px, py


def build_camera_matrix(focal_mm, sensor_width_mm, width_px, height_px, pixel_aspect=1.0):
    fx = (float(focal_mm) / max(float(sensor_width_mm), 1e-6)) * float(width_px)
    fy = fx * max(float(pixel_aspect), 1e-6)
    cx = 0.5 * float(width_px)
    cy = 0.5 * float(height_px)
    return np.array([[fx, 0.0, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]], dtype=np.float64)


def distort_point_norm(xn, yn, k1=0.0, k2=0.0):
    r2 = xn * xn + yn * yn
    rad = 1.0 + float(k1) * r2 + float(k2) * r2 * r2
    return xn * rad, yn * rad


def undistort_point_norm(xd, yd, k1=0.0, k2=0.0, iters=6):
    x, y = float(xd), float(yd)
    if abs(k1) < 1e-12 and abs(k2) < 1e-12:
        return x, y
    for _ in range(iters):
        r2 = x * x + y * y
        rad = max(1.0 + float(k1) * r2 + float(k2) * r2 * r2, 0.25)
        x = float(xd) / rad
        y = float(yd) / rad
    return x, y


def compute_overscan_factor(width_px, height_px, focal_mm, sensor_width_mm, k1=0.0, k2=0.0, margin=1.0):
    """Map plate border through undistortion so redistort after CG render never yields black corners."""
    K = build_camera_matrix(focal_mm, sensor_width_mm, width_px, height_px)
    fx, fy, cx, cy = K[0, 0], K[1, 1], K[0, 2], K[1, 2]
    max_sx = 1.0
    max_sy = 1.0
    samples = 16
    border = []
    for i in range(samples + 1):
        t = i / float(samples)
        border.append((t * width_px, 0.0))
        border.append((t * width_px, float(height_px)))
        border.append((0.0, t * height_px))
        border.append((float(width_px), t * height_px))
    for px, py in border:
        xd = (px - cx) / fx
        yd = (py - cy) / fy
        xu, yu = undistort_point_norm(xd, yd, k1=k1, k2=k2)
        ux = xu * fx + cx
        uy = yu * fy + cy
        sx = abs(ux - cx) / max(cx, 1.0)
        sy = abs(uy - cy) / max(cy, 1.0)
        if sx > max_sx:
            max_sx = sx
        if sy > max_sy:
            max_sy = sy
    factor = max(1.0, max(max_sx, max_sy)) * max(1.0, float(margin))
    factor = min(factor, 1.6)
    return {
        "overscan_factor": round(factor, 4),
        "overscan_width_px": int(round(width_px * factor)),
        "overscan_height_px": int(round(height_px * factor)),
        "overscan_sensor_width_mm": round(float(sensor_width_mm) * factor, 4),
    }


def _hartley_normalize_2d(pts):
    pts = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    mean = pts.mean(axis=0)
    shifted = pts - mean[None, :]
    mean_d = float(np.mean(np.linalg.norm(shifted, axis=1)))
    scale = math.sqrt(2.0) / max(mean_d, 1e-9)
    T = np.array([[scale, 0.0, -scale * mean[0]], [0.0, scale, -scale * mean[1]], [0.0, 0.0, 1.0]], dtype=np.float64)
    hom = np.column_stack([pts, np.ones(len(pts), dtype=np.float64)])
    return (hom @ T.T)[:, :2], T


def fit_homography_dlt(src_pts, dst_pts):
    """Normalized 4+-point DLT 2D homography ``dst ~ H @ src``."""
    p1, T1 = _hartley_normalize_2d(src_pts)
    p2, T2 = _hartley_normalize_2d(dst_pts)
    n = len(p1)
    if n < 4:
        return np.eye(3, dtype=np.float64)
    A = np.zeros((2 * n, 9), dtype=np.float64)
    for i in range(n):
        x, y = p1[i]
        u, v = p2[i]
        A[2 * i] = [-x, -y, -1.0, 0.0, 0.0, 0.0, u * x, u * y, u]
        A[2 * i + 1] = [0.0, 0.0, 0.0, -x, -y, -1.0, v * x, v * y, v]
    _u, _s, vt = np.linalg.svd(A, full_matrices=True)
    Hn = vt[-1].reshape(3, 3)
    H = np.linalg.inv(T2) @ Hn @ T1
    if abs(H[2, 2]) > 1e-12:
        H /= H[2, 2]
    return H


def _homography_reproj_errors(H, p1, p2):
    hom = np.column_stack([p1, np.ones(len(p1), dtype=np.float64)])
    proj = hom @ H.T
    w = np.where(np.abs(proj[:, 2]) < 1e-9, 1e-9, proj[:, 2])
    xy = proj[:, :2] / w[:, None]
    return np.linalg.norm(xy - p2, axis=1)


def fit_fundamental_8pt(src_pts, dst_pts):
    """Normalized 8-point Fundamental matrix with rank-2 enforcement."""
    p1, T1 = _hartley_normalize_2d(src_pts)
    p2, T2 = _hartley_normalize_2d(dst_pts)
    n = len(p1)
    if n < 8:
        return np.zeros((3, 3), dtype=np.float64)
    A = np.column_stack([
        p2[:, 0] * p1[:, 0], p2[:, 0] * p1[:, 1], p2[:, 0],
        p2[:, 1] * p1[:, 0], p2[:, 1] * p1[:, 1], p2[:, 1],
        p1[:, 0], p1[:, 1], np.ones(n, dtype=np.float64),
    ])
    _u, _s, vt = np.linalg.svd(A, full_matrices=True)
    Fn = vt[-1].reshape(3, 3)
    uf, sf, vtf = np.linalg.svd(Fn)
    sf[2] = 0.0
    Fn = uf @ np.diag(sf) @ vtf
    F = T2.T @ Fn @ T1
    nf = float(np.linalg.norm(F))
    return F / nf if nf > 1e-12 else F


def _sampson_errors(F, p1, p2):
    h1 = np.column_stack([p1, np.ones(len(p1), dtype=np.float64)])
    h2 = np.column_stack([p2, np.ones(len(p2), dtype=np.float64)])
    Fx1 = h1 @ F.T
    Ftx2 = h2 @ F
    num = np.sum(h2 * Fx1, axis=1)
    denom = Fx1[:, 0] ** 2 + Fx1[:, 1] ** 2 + Ftx2[:, 0] ** 2 + Ftx2[:, 1] ** 2
    return np.abs(num) / np.sqrt(np.maximum(denom, 1e-12))


def classify_motion_gric(p1_px, p2_px, *, sigma_px=1.5, seed=7):
    """Fit H and F via RANSAC and apply Torr's GRIC to detect tripod/planar degeneracy vs FREE parallax."""
    p1 = np.asarray(p1_px, dtype=np.float64).reshape(-1, 2)
    p2 = np.asarray(p2_px, dtype=np.float64).reshape(-1, 2)
    n = len(p1)
    if n < 8:
        H = fit_homography_dlt(p1, p2) if n >= 4 else np.eye(3)
        return {"mode": "TRIPOD", "H": H, "F": np.zeros((3, 3)), "gric_h": 0.0, "gric_f": 1e9, "h_inlier_ratio": 1.0}

    rng = np.random.default_rng(int(seed))
    best_H, best_h_in = fit_homography_dlt(p1, p2), 0
    for _ in range(60):
        idx = rng.choice(n, size=4, replace=False)
        H = fit_homography_dlt(p1[idx], p2[idx])
        err = _homography_reproj_errors(H, p1, p2)
        cnt = int((err <= 2.5 * sigma_px).sum())
        if cnt > best_h_in:
            best_h_in, best_H = cnt, H
    h_err = _homography_reproj_errors(best_H, p1, p2)
    h_inliers = h_err <= 2.5 * sigma_px
    if int(h_inliers.sum()) >= 4:
        best_H = fit_homography_dlt(p1[h_inliers], p2[h_inliers])
        h_err = _homography_reproj_errors(best_H, p1, p2)
    h_ratio = float((h_err <= 2.5 * sigma_px).sum()) / float(n)

    best_F, best_f_in = fit_fundamental_8pt(p1, p2), 0
    for _ in range(60):
        idx = rng.choice(n, size=8, replace=False)
        F = fit_fundamental_8pt(p1[idx], p2[idx])
        err = _sampson_errors(F, p1, p2)
        cnt = int((err <= 2.5 * sigma_px).sum())
        if cnt > best_f_in:
            best_f_in, best_F = cnt, F
    f_err = _sampson_errors(best_F, p1, p2)
    f_inliers = f_err <= 2.5 * sigma_px
    if int(f_inliers.sum()) >= 8:
        best_F = fit_fundamental_8pt(p1[f_inliers], p2[f_inliers])
        f_err = _sampson_errors(best_F, p1, p2)

    g_h = gric_score(h_err, sigma=sigma_px, d=2, r=4, k=8)
    g_f = gric_score(f_err, sigma=sigma_px, d=3, r=4, k=7)
    is_tripod = (g_h < g_f) or (h_ratio >= 0.85 and float(np.median(h_err)) <= 1.25 * sigma_px)
    return {
        "mode": "TRIPOD" if is_tripod else "FREE",
        "H": best_H,
        "F": best_F,
        "gric_h": round(g_h, 3),
        "gric_f": round(g_f, 3),
        "h_inlier_ratio": round(h_ratio, 4),
    }


def _decompose_essential_cheirality(E, K, p1_px, p2_px):
    Kinv = np.linalg.inv(K)
    u, _s, vt = np.linalg.svd(E)
    if np.linalg.det(u) < 0:
        u[:, -1] *= -1.0
    if np.linalg.det(vt) < 0:
        vt[-1, :] *= -1.0
    W = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    t_cand = u[:, 2]
    R_cands = [u @ W @ vt, u @ W.T @ vt]
    P0 = np.hstack([np.eye(3), np.zeros((3, 1))])
    n1 = (np.column_stack([p1_px, np.ones(len(p1_px))]) @ Kinv.T)[:, :2]
    n2 = (np.column_stack([p2_px, np.ones(len(p2_px))]) @ Kinv.T)[:, :2]

    best = (np.eye(3), np.array([1.0, 0.0, 0.0]), -1, np.zeros((len(p1_px), 3)))
    for Rc in R_cands:
        if np.linalg.det(Rc) < 0:
            Rc = -Rc
        for sign in (1.0, -1.0):
            tc = sign * t_cand
            P1 = np.hstack([Rc, tc.reshape(3, 1)])
            pts3d = np.zeros((len(n1), 3), dtype=np.float64)
            pos_count = 0
            for i in range(len(n1)):
                A = np.vstack([
                    n1[i, 0] * P0[2] - P0[0],
                    n1[i, 1] * P0[2] - P0[1],
                    n2[i, 0] * P1[2] - P1[0],
                    n2[i, 1] * P1[2] - P1[1],
                ])
                _ua, _sa, vta = np.linalg.svd(A)
                Xh = vta[-1]
                X = Xh[:3] / (Xh[3] if abs(Xh[3]) > 1e-9 else 1e-9)
                pts3d[i] = X
                z0 = X[2]
                z1 = float((Rc @ X + tc)[2])
                if z0 > 0.05 and z1 > 0.05 and z0 < 500.0 and z1 < 500.0:
                    pos_count += 1
            if pos_count > best[2]:
                best = (Rc, tc, pos_count, pts3d)
    return best[0], best[1], best[3]


def _triangulate_multi_view(observations, poses_Rt, K):
    """Linear DLT multi-view triangulation of a single 3D point from ``[(frame, px, py), ...]``."""
    if len(observations) < 2:
        return None
    rows = []
    for f, px, py in observations:
        if f not in poses_Rt:
            continue
        R, t = poses_Rt[f]
        P = K @ np.hstack([R, t.reshape(3, 1)])
        rows.append(px * P[2] - P[0])
        rows.append(py * P[2] - P[1])
    if len(rows) < 4:
        return None
    A = np.vstack(rows)
    _u, _s, vt = np.linalg.svd(A, full_matrices=False)
    Xh = vt[-1]
    if abs(Xh[3]) < 1e-10:
        return None
    return Xh[:3] / Xh[3]


def _estimate_pose_pnp_irls(pts_3d, obs_px, K, R_init, t_init, *, iters=10):
    """Gauss-Newton / LM PnP refinement of a single camera ``(R, t)`` against known 3D points."""
    rv = _mat_to_rodrigues(R_init)
    tv = np.asarray(t_init, dtype=np.float64).reshape(3).copy()
    fx, fy, cx, cy = K[0, 0], K[1, 1], K[0, 2], K[1, 2]
    X = np.asarray(pts_3d, dtype=np.float64).reshape(-1, 3)
    Y = np.asarray(obs_px, dtype=np.float64).reshape(-1, 2)
    n = len(X)
    if n < 4:
        return R_init, t_init

    lam = 1e-3
    for _ in range(iters):
        R = _rodrigues_mat(rv)
        Xc = (X @ R.T) + tv[None, :]
        z = np.maximum(Xc[:, 2], 1e-3)
        u_hat = fx * (Xc[:, 0] / z) + cx
        v_hat = fy * (Xc[:, 1] / z) + cy
        res = np.column_stack([u_hat - Y[:, 0], v_hat - Y[:, 1]])
        err = np.linalg.norm(res, axis=1)
        sig = mad_sigma(err, floor=1.0)
        w = np.array([huber_weight(e, 2.0 * sig) for e in err], dtype=np.float64)

        J = np.zeros((2 * n, 6), dtype=np.float64)
        r_vec = np.zeros(2 * n, dtype=np.float64)
        for i in range(n):
            xi, yi, zi = Xc[i]
            zi = max(zi, 1e-3)
            inv_z = 1.0 / zi
            inv_z2 = inv_z * inv_z
            # d(u,v)/dXc
            du = np.array([fx * inv_z, 0.0, -fx * xi * inv_z2])
            dv = np.array([0.0, fy * inv_z, -fy * yi * inv_z2])
            # dXc / d(omega, t) = [-[Xc]_x, I]
            dXc_dw = -_skew(Xc[i])
            sw = math.sqrt(max(w[i], 1e-6))
            J[2 * i, :3] = sw * (du @ dXc_dw)
            J[2 * i, 3:] = sw * du
            J[2 * i + 1, :3] = sw * (dv @ dXc_dw)
            J[2 * i + 1, 3:] = sw * dv
            r_vec[2 * i] = sw * res[i, 0]
            r_vec[2 * i + 1] = sw * res[i, 1]

        H = J.T @ J + lam * np.eye(6)
        g = J.T @ r_vec
        try:
            step = -np.linalg.solve(H, g)
        except np.linalg.LinAlgError:
            break
        if float(np.linalg.norm(step)) < 1e-7:
            break
        R_new = _rodrigues_mat(step[:3]) @ R
        rv = _mat_to_rodrigues(R_new)
        tv = tv + step[3:]
    return _rodrigues_mat(rv), tv


def _project_pt(K, R, t, X, k1=0.0, k2=0.0):
    Xc = R @ X + t
    z = max(float(Xc[2]), 1e-4)
    xn, yn = float(Xc[0]) / z, float(Xc[1]) / z
    xd, yd = distort_point_norm(xn, yn, k1=k1, k2=k2)
    return K[0, 0] * xd + K[0, 2], K[1, 1] * yd + K[1, 2]


def solve_matchmove_tracks(
    tracks,
    *,
    width_px=1920,
    height_px=1080,
    pixel_aspect=1.0,
    sensor_width_mm=36.0,
    focal_mm=35.0,
    k1=0.0,
    k2=0.0,
    mode="AUTO",
    max_reproj_px=1.5,
    seed=7,
):
    """End-to-end deterministic camera matchmove solver with GRIC mode select & 7-DOF gauge-fixed GNC/Tukey BA."""
    if not tracks:
        return {"ok": False, "error": "No 2D tracks provided"}

    f_mm = float(focal_mm if focal_mm is not None else 35.0)
    K = build_camera_matrix(f_mm, sensor_width_mm, width_px, height_px, pixel_aspect)
    has_dist = abs(float(k1)) > 1e-9 or abs(float(k2)) > 1e-9
    fx_k, fy_k, cx_k, cy_k = K[0, 0], K[1, 1], K[0, 2], K[1, 2]

    # Group observations by track_id and frame (undistorting pixels when k1/k2 supplied for pinhole E/F/PnP!)
    by_track: dict[str, list[tuple[int, float, float]]] = {}
    by_track_raw: dict[str, list[tuple[int, float, float]]] = {}
    frames_set = set()
    for obs in tracks:
        tid = str(obs["track_id"])
        fr = int(obs["frame"])
        px_raw, py_raw = norm_uv_to_px(obs["u"], obs["v"], width_px, height_px, pixel_aspect)
        by_track_raw.setdefault(tid, []).append((fr, px_raw, py_raw))
        if has_dist:
            xu, yu = undistort_point_norm((px_raw - cx_k) / fx_k, (py_raw - cy_k) / fy_k, k1=k1, k2=k2)
            px, py = xu * fx_k + cx_k, yu * fy_k + cy_k
        else:
            px, py = px_raw, py_raw
        by_track.setdefault(tid, []).append((fr, px, py))
        frames_set.add(fr)

    frames = sorted(frames_set)
    if len(frames) < 2:
        return {"ok": False, "error": "Need observations across at least 2 frames"}

    # Pick widest-baseline keyframe pair sharing >= 8 tracks
    f0, f1 = frames[0], frames[-1]
    best_pair = (f0, f1)
    best_shared = 0
    cand_frames = [frames[0], frames[len(frames) // 2], frames[-1]] if len(frames) > 2 else frames
    frame_obs: dict[int, dict[str, tuple[float, float]]] = {}
    for tid, obs_list in by_track.items():
        for fr, px, py in obs_list:
            frame_obs.setdefault(fr, {})[tid] = (px, py)

    for i in range(len(cand_frames)):
        for j in range(i + 1, len(cand_frames)):
            fa, fb = cand_frames[i], cand_frames[j]
            shared = len(set(frame_obs.get(fa, ())) & set(frame_obs.get(fb, ())))
            span = fb - fa
            best_span = best_pair[1] - best_pair[0]
            if shared > best_shared or (shared == best_shared and span > best_span):
                best_shared = shared
                best_pair = (fa, fb)
    fa, fb = best_pair
    shared_ids = sorted(set(frame_obs.get(fa, ())) & set(frame_obs.get(fb, ())))
    if len(shared_ids) < 4:
        return {"ok": False, "error": f"Insufficient shared tracks ({len(shared_ids)}) between frames {fa} and {fb}"}

    p1_px = np.array([frame_obs[fa][tid] for tid in shared_ids], dtype=np.float64)
    p2_px = np.array([frame_obs[fb][tid] for tid in shared_ids], dtype=np.float64)

    req_mode = str(mode or "AUTO").upper()
    gric_info = classify_motion_gric(p1_px, p2_px, sigma_px=max_reproj_px, seed=seed)
    solved_mode = gric_info["mode"] if req_mode == "AUTO" else req_mode

    poses_Rt: dict[int, tuple[np.ndarray, np.ndarray]] = {fa: (np.eye(3, dtype=np.float64), np.zeros(3, dtype=np.float64))}
    points_3d: dict[str, np.ndarray] = {}

    if solved_mode == "TRIPOD":
        Kinv = np.linalg.inv(K)
        # Solve rotation-only per frame from H_f = K @ R_f @ K^-1
        prev_pose = (np.eye(3, dtype=np.float64), np.zeros(3, dtype=np.float64))
        for fr in frames:
            if fr == fa:
                prev_pose = poses_Rt[fa]
                continue
            s_ids = sorted(set(frame_obs.get(fa, ())) & set(frame_obs.get(fr, ())))
            if len(s_ids) >= 4:
                pa = np.array([frame_obs[fa][t] for t in s_ids], dtype=np.float64)
                pb = np.array([frame_obs[fr][t] for t in s_ids], dtype=np.float64)
                Hf = fit_homography_dlt(pa, pb)
                M = Kinv @ Hf @ K
                u_m, _sv, vt_m = np.linalg.svd(M)
                Rf = u_m @ vt_m
                if np.linalg.det(Rf) < 0:
                    Rf = -Rf
                poses_Rt[fr] = (Rf, np.zeros(3, dtype=np.float64))
                prev_pose = poses_Rt[fr]
            else:
                poses_Rt[fr] = (prev_pose[0].copy(), prev_pose[1].copy())
        # Unit-sphere direction bundles for tripod mode
        for tid in sorted(by_track.keys()):
            fr0, px0, py0 = by_track[tid][0]
            R0, _t0 = poses_Rt[fr0]
            ray_cam = Kinv @ np.array([px0, py0, 1.0], dtype=np.float64)
            ray_cam /= max(float(np.linalg.norm(ray_cam)), 1e-9)
            points_3d[tid] = (R0.T @ ray_cam) * 10.0
    else:
        # FREE / OBJECT parallax initialization via Essential Matrix
        E = K.T @ gric_info["F"] @ K
        u_e, s_e, vt_e = np.linalg.svd(E)
        s_avg = 0.5 * (s_e[0] + s_e[1])
        E = u_e @ np.diag([s_avg, s_avg, 0.0]) @ vt_e
        Rb, tb, pts_init = _decompose_essential_cheirality(E, K, p1_px, p2_px)
        tb_norm = float(np.linalg.norm(tb))
        if tb_norm > 1e-9:
            tb = tb / tb_norm
        poses_Rt[fb] = (Rb, tb)
        for tid, pt in zip(shared_ids, pts_init):
            points_3d[tid] = pt.copy()

        # Register remaining frames via PnP + triangulate new tracks
        last_R, last_t = np.eye(3), np.zeros(3)
        for fr in frames:
            if fr in poses_Rt:
                last_R, last_t = poses_Rt[fr]
                continue
            known_tids = [t for t in sorted(frame_obs.get(fr, ())) if t in points_3d]
            if len(known_tids) >= 4:
                X_k = np.array([points_3d[t] for t in known_tids], dtype=np.float64)
                Y_k = np.array([frame_obs[fr][t] for t in known_tids], dtype=np.float64)
                Rf, tf = _estimate_pose_pnp_irls(X_k, Y_k, K, last_R, last_t)
                poses_Rt[fr] = (Rf, tf)
                last_R, last_t = Rf, tf
            else:
                poses_Rt[fr] = (last_R.copy(), last_t.copy())

        for tid, obs_list in sorted(by_track.items()):
            if tid not in points_3d and len(obs_list) >= 2:
                tri = _triangulate_multi_view(obs_list, poses_Rt, K)
                if tri is not None and np.all(np.isfinite(tri)):
                    points_3d[tid] = tri

        # 7-DOF gauge-fixed alternating bundle adjustment (freeze camera fa pose + unit baseline on fb)
        for ba_iter in range(6):
            # 1) Refine each non-anchor camera pose via IRLS PnP
            for fr in frames:
                if fr == fa:
                    continue
                tids_f = [t for t in sorted(frame_obs.get(fr, ())) if t in points_3d]
                if len(tids_f) < 4:
                    continue
                Rf, tf = _estimate_pose_pnp_irls(
                    np.array([points_3d[t] for t in tids_f]),
                    np.array([frame_obs[fr][t] for t in tids_f]),
                    K, poses_Rt[fr][0], poses_Rt[fr][1], iters=4,
                )
                poses_Rt[fr] = (Rf, tf)
            # Enforce scale gauge on anchor baseline fb
            Rb_cur, tb_cur = poses_Rt[fb]
            bn = float(np.linalg.norm(tb_cur))
            if bn > 1e-6:
                scale_fix = 1.0 / bn
                for fr in frames:
                    Rf, tf = poses_Rt[fr]
                    poses_Rt[fr] = (Rf, tf * scale_fix)
                for tid in list(points_3d.keys()):
                    points_3d[tid] = points_3d[tid] * scale_fix
            # 2) Refine each 3D point via weighted Gauss-Newton with Huber->Tukey annealing against raw distorted pixels
            use_tukey = ba_iter >= 3
            for tid, obs_list in sorted(by_track_raw.items()):
                if tid not in points_3d or len(obs_list) < 2:
                    continue
                X = points_3d[tid].copy()
                H_pt = np.zeros((3, 3), dtype=np.float64)
                g_pt = np.zeros(3, dtype=np.float64)
                for fr, px, py in obs_list:
                    R, t = poses_Rt[fr]
                    Xc = R @ X + t
                    if Xc[2] < 1e-3:
                        continue
                    uh, vh = _project_pt(K, R, t, X, k1=k1, k2=k2)
                    ru, rv = uh - px, vh - py
                    e = math.hypot(ru, rv)
                    w = tukey_weight(e, 4.685 * max_reproj_px) if use_tukey else huber_weight(e, 2.0 * max_reproj_px)
                    if w <= 1e-6:
                        continue
                    inv_z = 1.0 / Xc[2]
                    inv_z2 = inv_z * inv_z
                    Ju = np.array([K[0, 0] * inv_z, 0.0, -K[0, 0] * Xc[0] * inv_z2]) @ R
                    Jv = np.array([0.0, K[1, 1] * inv_z, -K[1, 1] * Xc[1] * inv_z2]) @ R
                    H_pt += w * (np.outer(Ju, Ju) + np.outer(Jv, Jv))
                    g_pt += w * (Ju * ru + Jv * rv)
                H_pt += 1e-4 * np.eye(3)
                try:
                    dx = -np.linalg.solve(H_pt, g_pt)
                    if float(np.linalg.norm(dx)) < 5.0:
                        points_3d[tid] = X + dx
                except np.linalg.LinAlgError:
                    pass

    # Evaluate reprojection errors against original distorted observations and quarantine outliers
    all_errs = []
    per_frame_errs: dict[int, list[float]] = {fr: [] for fr in frames}
    per_track_errs: dict[str, list[float]] = {}
    for tid, obs_list in sorted(by_track_raw.items()):
        if tid not in points_3d:
            continue
        X = points_3d[tid]
        errs_t = []
        for fr, px, py in obs_list:
            R, t = poses_Rt[fr]
            uh, vh = _project_pt(K, R, t, X, k1=k1, k2=k2)
            e = math.hypot(uh - px, vh - py)
            errs_t.append(e)
            all_errs.append(e)
            per_frame_errs[fr].append(e)
        per_track_errs[tid] = errs_t

    quarantined = []
    for tid, errs_t in sorted(per_track_errs.items()):
        med_e = float(np.median(errs_t))
        max_e = float(np.max(errs_t))
        std_e = float(np.std(errs_t))
        if med_e > max_reproj_px * 1.5 or max_e > max_reproj_px * 4.0:
            if len(errs_t) < 3:
                reason = "OCCLUDED"
            elif std_e > med_e * 0.8:
                reason = "JITTER"
            else:
                reason = "SLIDING"
            quarantined.append({
                "id": tid,
                "reason": reason,
                "median_px": round(med_e, 3),
                "max_px": round(max_e, 3),
            })

    inlier_errs = [e for e in all_errs if e <= max_reproj_px * 3.0] or all_errs
    rms_px = float(math.sqrt(np.mean(np.square(inlier_errs)))) if inlier_errs else 0.0
    p95_px = float(np.percentile(all_errs, 95)) if all_errs else 0.0
    frame_rms = [
        (fr, float(math.sqrt(np.mean(np.square(errs)))) if errs else 0.0)
        for fr, errs in sorted(per_frame_errs.items())
    ]
    worst_frames = [
        {"frame": fr, "rms_px": round(val, 3)}
        for fr, val in sorted(frame_rms, key=lambda kv: -kv[1])[:5]
    ]

    # Convert OpenCV camera-from-world (R, t) into Blender world camera poses (location, rotation_matrix)
    # OpenCV cam: +X right, +Y down, +Z forward. Blender cam: +X right, +Y up, -Z forward => diag(1, -1, -1).
    cv_to_bl = np.diag([1.0, -1.0, -1.0])
    cam_poses = {}
    for fr in frames:
        R, t = poses_Rt[fr]
        C_world = -(R.T @ t)
        R_cam_to_world = R.T @ cv_to_bl
        cam_poses[fr] = {
            "location": [round(float(c), 6) for c in C_world],
            "rot_matrix": [[round(float(x), 6) for x in row] for row in R_cam_to_world],
        }

    overscan = compute_overscan_factor(width_px, height_px, f_mm, sensor_width_mm, k1=k1, k2=k2)
    return {
        "ok": True,
        "mode": solved_mode,
        "gric": {k: gric_info[k] for k in ("gric_h", "gric_f", "h_inlier_ratio")},
        "gauge": {"anchor_frame": fa, "scale_frame": fb, "dof_fixed": 7 if solved_mode != "TRIPOD" else 3},
        "focal_mm": round(f_mm, 3),
        "k": [round(float(k1), 6), round(float(k2), 6)],
        "rms_px": round(rms_px, 4),
        "p95_px": round(p95_px, 4),
        "track_count": len(points_3d),
        "frame_count": len(frames),
        "quarantined": quarantined,
        "worst_frames": worst_frames,
        "overscan": overscan,
        "camera_poses": cam_poses,
        "bundles": {tid: [round(float(c), 6) for c in pt] for tid, pt in sorted(points_3d.items())},
    }


def solve_planar_homography_pose(corners_px, *, width_px=1920, height_px=1080, focal_mm=35.0, sensor_width_mm=36.0,
                                 plane_width_m=1.0, plane_height_m=0.5625):
    """Decompose 4-corner planar homography into metric camera-space 3D pose ``(location, rot_matrix)``."""
    hw, hh = 0.5 * float(plane_width_m), 0.5 * float(plane_height_m)
    obj_2d = np.array([[-hw, -hh], [hw, -hh], [hw, hh], [-hw, hh]], dtype=np.float64)
    img_2d = np.array(
        [[norm_uv_to_px(u, v, width_px, height_px)[0], norm_uv_to_px(u, v, width_px, height_px)[1]] for u, v in corners_px],
        dtype=np.float64,
    )
    H = fit_homography_dlt(obj_2d, img_2d)
    K = build_camera_matrix(focal_mm, sensor_width_mm, width_px, height_px)
    M = np.linalg.inv(K) @ H
    s = 0.5 * (float(np.linalg.norm(M[:, 0])) + float(np.linalg.norm(M[:, 1])))
    if s < 1e-9:
        return {"location": [0.0, 0.0, -2.0], "rot_matrix": np.eye(3).tolist()}
    r1 = M[:, 0] / s
    r2 = M[:, 1] / s
    t = M[:, 2] / s
    if t[2] < 0.0:
        r1, r2, t = -r1, -r2, -t
    r3 = np.cross(r1, r2)
    u_r, _sv, vt_r = np.linalg.svd(np.column_stack([r1, r2, r3]))
    R = u_r @ vt_r
    if np.linalg.det(R) < 0:
        u_r[:, -1] *= -1.0
        R = u_r @ vt_r
    # Convert to Blender camera-local coordinates (+X right, +Y up, -Z forward)
    cv_to_bl = np.diag([1.0, -1.0, -1.0])
    t_bl = cv_to_bl @ t
    R_bl = cv_to_bl @ R
    return {
        "location": [round(float(c), 6) for c in t_bl],
        "rot_matrix": [[round(float(x), 6) for x in row] for row in R_bl],
    }


def orient_bundles_to_ground(bundles_dict, *, origin_id=None, scale_id=None, scale_distance_m=None, seed=7):
    """Compute similarity transform ``(scale, R_align, t_align)`` placing RANSAC ground plane on Z=0."""
    ids = sorted(bundles_dict.keys())
    pts = np.array([bundles_dict[k] for k in ids], dtype=np.float64)
    if len(pts) < 3:
        return {"scale": 1.0, "R": np.eye(3).tolist(), "t": [0.0, 0.0, 0.0], "ground_rms_m": 0.0}
    fit = ransac_fit_plane_np(pts, dist_thresh_m=max(0.05, float(np.std(pts)) * 0.08), iterations=120, seed=seed)
    if fit is None:
        centroid = pts.mean(axis=0)
        nrm = np.array([0.0, 0.0, 1.0])
        rms_m = 0.0
    else:
        centroid = fit["centroid"]
        nrm = fit["normal"]
        rms_m = fit["rms_m"]
    # Rotate nrm -> +Z
    z_axis = np.array([0.0, 0.0, 1.0])
    v = np.cross(nrm, z_axis)
    c = float(np.dot(nrm, z_axis))
    if float(np.linalg.norm(v)) < 1e-9:
        R = np.eye(3) if c >= 0.0 else np.diag([1.0, -1.0, -1.0])
    else:
        K_m = _skew(v)
        R = np.eye(3) + K_m + (K_m @ K_m) / (1.0 + c)

    origin = np.array(bundles_dict[origin_id], dtype=np.float64) if (origin_id and origin_id in bundles_dict) else centroid
    scale = 1.0
    if scale_distance_m is not None and origin_id in bundles_dict and scale_id in bundles_dict:
        d_cur = float(np.linalg.norm(np.array(bundles_dict[scale_id]) - np.array(bundles_dict[origin_id])))
        if d_cur > 1e-6:
            scale = float(scale_distance_m) / d_cur
    t = -scale * (R @ origin)
    return {
        "scale": round(scale, 6),
        "R": [[round(float(x), 6) for x in row] for row in R],
        "t": [round(float(c), 6) for c in t],
        "ground_rms_m": round(float(rms_m) * scale, 5),
    }


__all__ = (
    "build_camera_matrix",
    "classify_motion_gric",
    "compute_overscan_factor",
    "distort_point_norm",
    "fit_fundamental_8pt",
    "fit_homography_dlt",
    "norm_uv_to_px",
    "orient_bundles_to_ground",
    "solve_matchmove_tracks",
    "solve_planar_homography_pose",
    "undistort_point_norm",
)
