# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clean-room cross-view unlabeled multi-person association & temporal tracking (pure float64 NumPy).

Implements textbook multi-view geometry (Hartley & Zisserman):
- Clean-room Hungarian ``linear_sum_assignment`` (zero scipy dependency).
- Undistortion with local Jacobian uncertainty scaling ``sigma' = sigma * sqrt(|det J_undist|)``.
- Heteroscedastic dimensionless Sampson epipolar distance ``z^2 = e^2 / var(e)`` with epipole-proximity down-weighting.
- Permutation-free deterministic 8-point Essential-matrix RANSAC (Stage S1 pose sanity).
- Complete-linkage cycle-consistent C-view clustering with ratio-test ambiguity tagging and 3D verification.
- Track-first constant-velocity 3D tracker + OKS association with Re-ID and deterministic canonical IDs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

import numpy as np

from .triangulate import CameraView, _project_undistorted_px, triangulate_point_multiview, undistort_pixel


def linear_sum_assignment(cost_matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Exact minimum-cost bipartite matching (Kuhn-Munkres / Jonker-Volgenant potential algorithm).

    Works for arbitrary rectangular float64 matrices ``(m, n)`` without scipy.
    Returns ``(row_ind, col_ind)`` matching ``scipy.optimize.linear_sum_assignment`` semantics.
    """
    cost = np.asarray(cost_matrix, dtype=np.float64)
    if cost.ndim != 2:
        raise ValueError("cost_matrix must be 2D")
    n_rows, n_cols = cost.shape
    if n_rows == 0 or n_cols == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)

    transposed = False
    if n_rows > n_cols:
        cost = cost.T
        n_rows, n_cols = n_cols, n_rows
        transposed = True

    # Sanitize +inf entries to a tight finite penalty preserving float64 precision
    finite = np.isfinite(cost)
    if np.any(finite):
        span = float(np.max(np.abs(cost[finite])))
        big = max(1e6, (2.0 * span + 1.0) * (n_rows + 2) * 100.0)
    else:
        big = 1e6
    c = np.where(finite, cost, big)

    # 1-indexed potentials u[0..n_rows], v[0..n_cols], matching p[0..n_cols]
    u = np.zeros(n_rows + 1, dtype=np.float64)
    v = np.zeros(n_cols + 1, dtype=np.float64)
    p = np.zeros(n_cols + 1, dtype=np.int64)
    way = np.zeros(n_cols + 1, dtype=np.int64)

    for i in range(1, n_rows + 1):
        p[0] = i
        j0 = 0
        minv = np.full(n_cols + 1, np.inf, dtype=np.float64)
        used = np.zeros(n_cols + 1, dtype=bool)
        while True:
            used[j0] = True
            i0 = int(p[j0])
            delta = np.inf
            j1 = 0
            row_c = c[i0 - 1]
            for j in range(1, n_cols + 1):
                if not used[j]:
                    cur = row_c[j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(n_cols + 1):
                if used[j]:
                    u[int(p[j])] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = int(way[j0])
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    row_to_col = np.full(n_rows, -1, dtype=np.int64)
    for j in range(1, n_cols + 1):
        if p[j] > 0:
            row_to_col[int(p[j]) - 1] = j - 1

    rows = np.arange(n_rows, dtype=np.int64)
    cols = row_to_col
    if transposed:
        order = np.argsort(cols)
        return cols[order], rows[order]
    return rows, cols


def skew(v: np.ndarray) -> np.ndarray:
    """Return 3x3 skew-symmetric matrix ``[v]_x``."""
    x, y, z = float(v[0]), float(v[1]), float(v[2])
    return np.array(((0.0, -z, y), (z, 0.0, -x), (-y, x, 0.0)), dtype=np.float64)


def undistort_with_jacobian(
    uv: np.ndarray,
    K: np.ndarray,
    dist: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0),
) -> tuple[np.ndarray, float]:
    """Undistort pixel ``uv`` to normalized ray ``(x, y)`` and return Jacobian sigma scale ``sqrt(|det J|)``.

    Note: ``J_undist`` is evaluated in pixel-equivalent coordinates ``f * d(xy_undist)/d(uv)`` so
    ``sigma' = sigma * scale`` remains in pixels.
    """
    xy = undistort_pixel(uv, K, dist)
    d = tuple(float(c) for c in dist)
    k1 = d[0] if len(d) > 0 else 0.0
    k2 = d[1] if len(d) > 1 else 0.0
    p1 = d[2] if len(d) > 2 else 0.0
    p2 = d[3] if len(d) > 3 else 0.0
    k3 = d[4] if len(d) > 4 else 0.0
    if abs(k1) + abs(k2) + abs(p1) + abs(p2) + abs(k3) < 1e-12:
        return xy, 1.0
    x, y = float(xy[0]), float(xy[1])
    r2 = x * x + y * y
    r4 = r2 * r2
    rad = 1.0 + k1 * r2 + k2 * r4 + k3 * r4 * r2
    drad_dr2 = k1 + 2.0 * k2 * r2 + 3.0 * k3 * r4
    # Forward distortion Jacobian d(xd, yd) / d(x, y); inverse Jacobian is its inverse.
    j00 = rad + 2.0 * x * x * drad_dr2 + 2.0 * p1 * y + 6.0 * p2 * x
    j01 = 2.0 * x * y * drad_dr2 + 2.0 * p1 * x + 2.0 * p2 * y
    j10 = 2.0 * x * y * drad_dr2 + 2.0 * p1 * x + 2.0 * p2 * y
    j11 = rad + 2.0 * y * y * drad_dr2 + 6.0 * p1 * y + 2.0 * p2 * x
    det_fwd = abs(j00 * j11 - j01 * j10)
    if not math.isfinite(det_fwd) or det_fwd < 0.1:
        # Folded/extreme lens margin -> inflate uncertainty to max scale rather than shrinking to 1.0
        return xy, 2.5
    scale = 1.0 / math.sqrt(det_fwd)
    return xy, float(max(0.5, min(2.5, scale)))


def essential_matrix(cam_i: CameraView, cam_j: CameraView) -> np.ndarray:
    """Compute Essential matrix ``E_ij = [t_ij]_x R_ij`` for ``x_j^T E_ij x_i = 0``."""
    ci = cam_i.center_world
    cj = cam_j.center_world
    r_ij = cam_j.R @ cam_i.R.T
    t_ij = cam_j.R @ (ci - cj)
    return skew(t_ij) @ r_ij


def epipole_normalized(cam_from: CameraView, cam_in: CameraView) -> tuple[np.ndarray | None, float]:
    """Normalized image coordinates of ``cam_from``'s center projected into ``cam_in`` (finite whenever |z| > 1e-6)."""
    xc = cam_in.R @ (cam_from.center_world - cam_in.center_world)
    z = float(xc[2])
    if abs(z) <= 1e-6:
        return None, z
    return np.array((xc[0] / z, xc[1] / z), dtype=np.float64), z


def default_sigma_det_px(K: np.ndarray, *, base_px_1080p: float = 3.0) -> float:
    """Estimate detector uncertainty in pixels scaled by vertical image height from principal point ``cy``."""
    est_h = max(360.0, 2.0 * float(K[1, 2])) if float(K[1, 2]) > 50.0 else 1080.0
    return float(base_px_1080p) * (est_h / 1080.0)


@dataclass
class Detection2D:
    """One unlabeled 2D person skeleton detection in one camera at one frame."""

    cam_idx: int
    det_idx: int
    uv: np.ndarray             # (J, 2) raw pixels
    conf: np.ndarray           # (J,) visibility / confidence in [0, 1]
    sigma_px: np.ndarray       # (J,) per-joint uncertainty in pixels
    xy_norm: np.ndarray        # (J, 2) undistorted normalized rays
    sigma_norm: np.ndarray     # (J,) Jacobian-scaled uncertainty in normalized units (sigma_eff / f)
    appearance: np.ndarray | None = None  # optional normalized HSV histogram


def prepare_detection(
    cam_idx: int,
    det_idx: int,
    cam: CameraView,
    uv: np.ndarray,
    conf: np.ndarray,
    sigma_px: np.ndarray | None = None,
    *,
    appearance: np.ndarray | None = None,
) -> Detection2D:
    """Stage S0: undistort one 2D detection to normalized coordinates and scale per-joint sigma."""
    uv_arr = np.asarray(uv, dtype=np.float64)
    cf_arr = np.asarray(conf, dtype=np.float64)
    n_j = uv_arr.shape[0]
    f = 0.5 * (float(cam.K[0, 0]) + float(cam.K[1, 1]))
    f = max(1.0, f)
    if sigma_px is None:
        sig_arr = np.full(n_j, default_sigma_det_px(cam.K), dtype=np.float64)
    else:
        sig_arr = np.asarray(sigma_px, dtype=np.float64).copy()
        sig_arr = np.where(np.isfinite(sig_arr) & (sig_arr > 0.1), sig_arr, default_sigma_det_px(cam.K))

    xy_norm = np.zeros((n_j, 2), dtype=np.float64)
    sig_scaled_px = sig_arr.copy()
    for j in range(n_j):
        if cf_arr[j] > 0.05 and np.all(np.isfinite(uv_arr[j])):
            xy, sc = undistort_with_jacobian(uv_arr[j], cam.K, cam.dist)
            xy_norm[j] = xy
            sig_scaled_px[j] = sig_arr[j] * sc

    return Detection2D(
        cam_idx=int(cam_idx),
        det_idx=int(det_idx),
        uv=uv_arr,
        conf=cf_arr,
        sigma_px=sig_scaled_px,
        xy_norm=xy_norm,
        sigma_norm=sig_scaled_px / f,
        appearance=None if appearance is None else np.asarray(appearance, dtype=np.float64),
    )


def pair_epipolar_cost(
    det_p: Detection2D,
    det_q: Detection2D,
    cam_i: CameraView,
    cam_j: CameraView,
    E_ij: np.ndarray,
    *,
    sigma_calib_px: float = 4.0,
    joint_subset: list[int] | None = None,
    conf_thresh: float = 0.3,
    trunc_c: float = 3.0,
    min_shared_joints: int = 5,
    min_weight_sum: float = 2.5,
) -> tuple[float, bool, int]:
    """Compute heteroscedastic Sampson pair cost ``(cost, valid, n_shared)`` in dimensionless ``z^2`` units.

    Returns ``(inf, False, n_shared)`` when visibility overlap is below threshold ("unknown", not fail).
    """
    fi = max(1.0, 0.5 * (float(cam_i.K[0, 0]) + float(cam_i.K[1, 1])))
    fj = max(1.0, 0.5 * (float(cam_j.K[0, 0]) + float(cam_j.K[1, 1])))
    s_cal_i = float(sigma_calib_px) / fi
    s_cal_j = float(sigma_calib_px) / fj

    n_j = min(len(det_p.conf), len(det_q.conf))
    idxs = np.arange(n_j, dtype=np.int64) if joint_subset is None else np.asarray(
        [k for k in joint_subset if 0 <= k < n_j], dtype=np.int64
    )
    if len(idxs) == 0:
        return float("inf"), False, 0

    w = np.minimum(det_p.conf[idxs], det_q.conf[idxs])
    mask = (
        (w >= float(conf_thresh))
        & np.all(np.isfinite(det_p.xy_norm[idxs]), axis=1)
        & np.all(np.isfinite(det_q.xy_norm[idxs]), axis=1)
    )
    active = idxs[mask]
    n_shared = int(len(active))
    min_req = min(int(min_shared_joints), len(idxs))
    min_w = min(float(min_weight_sum), 0.5 * min_req)
    if n_shared < min_req:
        return float("inf"), False, n_shared

    w_act = w[mask].copy()
    # Down-weight joints within 2% of image diagonal of the epipole (facing studio cameras)
    ep_i, _ = epipole_normalized(cam_j, cam_i)
    ep_j, _ = epipole_normalized(cam_i, cam_j)
    d0 = 0.03  # ~2% of image diagonal in normalized coords
    if ep_i is not None:
        di = np.linalg.norm(det_p.xy_norm[active] - ep_i[None, :], axis=1)
        w_act *= np.clip(di / d0, 0.05, 1.0)
    if ep_j is not None:
        dj = np.linalg.norm(det_q.xy_norm[active] - ep_j[None, :], axis=1)
        w_act *= np.clip(dj / d0, 0.05, 1.0)

    w_sum = float(np.sum(w_act))
    if w_sum < min_w:
        return float("inf"), False, n_shared

    ones = np.ones((n_shared, 1), dtype=np.float64)
    a = np.hstack((det_p.xy_norm[active], ones))  # (K, 3)
    b = np.hstack((det_q.xy_norm[active], ones))  # (K, 3)
    ea = (E_ij @ a.T).T                           # (K, 3)
    etb = (E_ij.T @ b.T).T                        # (K, 3)
    e = np.sum(b * ea, axis=1)                    # (K,)

    si2 = det_p.sigma_norm[active] ** 2 + s_cal_i * s_cal_i
    sj2 = det_q.sigma_norm[active] ** 2 + s_cal_j * s_cal_j
    denom = si2 * (etb[:, 0] ** 2 + etb[:, 1] ** 2) + sj2 * (ea[:, 0] ** 2 + ea[:, 1] ** 2) + 1e-18
    z2 = (e * e) / denom
    rho = np.minimum(z2, float(trunc_c) ** 2)
    cost = float(np.sum(w_act * rho) / max(1e-12, w_sum))
    return cost, True, n_shared


def _hartley_normalize_2d(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    c = np.mean(pts, axis=0)
    shifted = pts - c
    mean_d = float(np.mean(np.linalg.norm(shifted, axis=1)))
    scale = math.sqrt(2.0) / max(1e-9, mean_d)
    T = np.array(((scale, 0.0, -scale * c[0]), (0.0, scale, -scale * c[1]), (0.0, 0.0, 1.0)), dtype=np.float64)
    ones = np.ones((len(pts), 1), dtype=np.float64)
    hom = np.hstack((pts, ones))
    return (T @ hom.T).T[:, :2], T


def _solve_eight_point_essential(x1: np.ndarray, x2: np.ndarray) -> np.ndarray | None:
    """Normalized 8-point algorithm projected onto the Essential manifold (singular values 1, 1, 0)."""
    if len(x1) < 8:
        return None
    p1, T1 = _hartley_normalize_2d(x1)
    p2, T2 = _hartley_normalize_2d(x2)
    A = np.column_stack((
        p2[:, 0] * p1[:, 0], p2[:, 0] * p1[:, 1], p2[:, 0],
        p2[:, 1] * p1[:, 0], p2[:, 1] * p1[:, 1], p2[:, 1],
        p1[:, 0], p1[:, 1], np.ones(len(p1), dtype=np.float64),
    ))
    try:
        _, _, vt = np.linalg.svd(A)
    except np.linalg.LinAlgError:
        return None
    E_raw = T2.T @ vt[-1].reshape(3, 3) @ T1
    u, _s, vh = np.linalg.svd(E_raw)
    if np.linalg.det(u) < 0:
        u[:, -1] *= -1.0
    if np.linalg.det(vh) < 0:
        vh[-1, :] *= -1.0
    return u @ np.diag((1.0, 1.0, 0.0)) @ vh


def _decompose_essential_cheirality(E: np.ndarray, x1: np.ndarray, x2: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Decompose E into 4 ``(R, t)`` hypotheses and pick the one with most positive-depth triangulations."""
    u, _s, vh = np.linalg.svd(E)
    if np.linalg.det(u) < 0:
        u[:, -1] *= -1.0
    if np.linalg.det(vh) < 0:
        vh[-1, :] *= -1.0
    W = np.array(((0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)), dtype=np.float64)
    r1 = u @ W @ vh
    r2 = u @ W.T @ vh
    if np.linalg.det(r1) < 0:
        r1 = -r1
    if np.linalg.det(r2) < 0:
        r2 = -r2
    t = u[:, 2]
    cands = ((r1, t), (r1, -t), (r2, t), (r2, -t))

    best_score = -1
    best_rt = (r1, t)
    P1 = np.hstack((np.eye(3), np.zeros((3, 1))))
    n_test = min(len(x1), 40)
    for R_c, t_c in cands:
        P2 = np.hstack((R_c, t_c.reshape(3, 1)))
        pos_cnt = 0
        for k in range(n_test):
            A = np.vstack((
                x1[k, 0] * P1[2] - P1[0],
                x1[k, 1] * P1[2] - P1[1],
                x2[k, 0] * P2[2] - P2[0],
                x2[k, 1] * P2[2] - P2[1],
            ))
            _, _, vt = np.linalg.svd(A)
            xh = vt[-1]
            if abs(xh[3]) < 1e-9:
                continue
            X = xh[:3] / xh[3]
            z1 = X[2]
            z2 = (R_c @ X + t_c)[2]
            if z1 > 0.0 and z2 > 0.0:
                pos_cnt += 1
        if pos_cnt > best_score:
            best_score = pos_cnt
            best_rt = (R_c, t_c)
    return best_rt


def _rotation_angle_deg(R_a: np.ndarray, R_b: np.ndarray) -> float:
    tr = float(np.trace(R_a @ R_b.T))
    cos_a = max(-1.0, min(1.0, 0.5 * (tr - 1.0)))
    return math.degrees(math.acos(cos_a))


def run_stage_s1_pose_sanity(
    cameras: list[CameraView],
    per_frame_dets: list[list[list[Detection2D]]],
    *,
    torso_joints: list[int] | None = None,
    seed: int = 0,
    n_iters: int = 200,
    min_inliers: int = 40,
    replace_deg: float = 4.0,
    allow_repose: bool = True,
) -> tuple[list[CameraView], float, dict]:
    """Stage S1: permutation-free E-RANSAC sanity check & empirical coarse ``sigma_calib_px``.

    Selects the reference camera by maximum pairwise inlier support (never blindly trusts camera 0),
    collects unambiguous correspondences across single- or multi-actor frames, verifies cheirality on
    RANSAC inliers only, and only reposes cameras when ``allow_repose=True`` and the cheiral
    translation agrees in hemisphere with the prior baseline.
    """
    n_cams = len(cameras)
    n_frames = len(per_frame_dets)
    if n_cams < 2 or n_frames == 0:
        return list(cameras), 8.0, {"s1_status": "skipped", "pairs_checked": 0, "reposed_cameras": []}

    prior_residuals_px: list[float] = []
    pair_prior_med_px: dict[tuple[int, int], float] = {}
    pair_samples: dict[tuple[int, int], tuple[list[np.ndarray], list[np.ndarray]]] = {}
    for ci in range(n_cams):
        fi = max(1.0, 0.5 * (float(cameras[ci].K[0, 0]) + float(cameras[ci].K[1, 1])))
        for cj in range(ci + 1, n_cams):
            fj = max(1.0, 0.5 * (float(cameras[cj].K[0, 0]) + float(cameras[cj].K[1, 1])))
            f_avg = 0.5 * (fi + fj)
            E_prior = essential_matrix(cameras[ci], cameras[cj])
            xs1: list[np.ndarray] = []
            xs2: list[np.ndarray] = []
            pair_res: list[float] = []
            for f in range(n_frames):
                di_list = per_frame_dets[f][ci]
                dj_list = per_frame_dets[f][cj]
                if not di_list or not dj_list:
                    continue
                n_pi, n_qj = len(di_list), len(dj_list)
                cost_mat = np.full((n_pi, n_qj), float("inf"), dtype=np.float64)
                shared_map: dict[tuple[int, int], list[int]] = {}
                for pi, dp in enumerate(di_list):
                    n_j = len(dp.conf)
                    j_use = torso_joints if torso_joints else list(range(n_j))
                    j_use = [k for k in j_use if 0 <= k < n_j]
                    for qj, dq in enumerate(dj_list):
                        shared = [k for k in j_use if dp.conf[k] >= 0.3 and dq.conf[k] >= 0.3]
                        if not shared:
                            continue
                        a = np.hstack((dp.xy_norm[shared], np.ones((len(shared), 1))))
                        b = np.hstack((dq.xy_norm[shared], np.ones((len(shared), 1))))
                        ea = (E_prior @ a.T).T
                        etb = (E_prior.T @ b.T).T
                        e = np.sum(b * ea, axis=1)
                        sd = np.abs(e) / np.sqrt(etb[:, 0] ** 2 + etb[:, 1] ** 2 + ea[:, 0] ** 2 + ea[:, 1] ** 2 + 1e-18)
                        med_px = float(np.median(sd) * f_avg)
                        cost_mat[pi, qj] = med_px
                        shared_map[(pi, qj)] = shared
                for pi in range(n_pi):
                    row_min = float(np.min(cost_mat[pi]))
                    if math.isfinite(row_min):
                        prior_residuals_px.append(row_min)
                        pair_res.append(row_min)
                if np.any(np.isfinite(cost_mat)):
                    r_ind, c_ind = linear_sum_assignment(cost_mat)
                    for pi, qj in zip(r_ind, c_ind):
                        c1 = float(cost_mat[pi, qj])
                        if not math.isfinite(c1):
                            continue
                        # Accept single-actor directly, or clear multi-actor matches passing ratio test
                        if n_pi == 1 and n_qj == 1:
                            clear = True
                        else:
                            others = [float(cost_mat[pi, k]) for k in range(n_qj) if k != qj and math.isfinite(cost_mat[pi, k])]
                            others += [float(cost_mat[k, qj]) for k in range(n_pi) if k != pi and math.isfinite(cost_mat[k, qj])]
                            c2 = min(others) if others else float("inf")
                            clear = c2 >= 1.5 * max(1.0, c1)
                        if clear:
                            dp, dq = di_list[pi], dj_list[qj]
                            for k in shared_map[(pi, qj)]:
                                xs1.append(dp.xy_norm[k])
                                xs2.append(dq.xy_norm[k])
            if pair_res:
                pm = float(np.median(np.asarray(pair_res, dtype=np.float64)))
                pair_prior_med_px[(ci, cj)] = pm
                pair_prior_med_px[(cj, ci)] = pm
            if len(xs1) >= min_inliers:
                pair_samples[(ci, cj)] = (xs1, xs2)

    if prior_residuals_px:
        mad = float(1.4826 * np.median(np.asarray(prior_residuals_px, dtype=np.float64)))
        sigma_calib_coarse = float(max(4.0, min(140.0, mad)))
    else:
        sigma_calib_coarse = 16.0

    updated = list(cameras)
    reposed: list[str] = []
    ref_cam = 0
    if allow_repose and pair_samples:
        rng = np.random.default_rng(int(seed))
        # Fit E-RANSAC on every valid pair (ci, cj) and pick reference camera with maximum prior-consistent support
        pair_fits: dict[tuple[int, int], tuple[np.ndarray, np.ndarray, int, int, float]] = {}  # (R_ij, t_unit, inl, n_pts, med_px)
        cam_support = np.zeros(n_cams, dtype=np.float64)
        for (ci, cj), (xs1, xs2) in sorted(pair_samples.items()):
            x1_arr = np.asarray(xs1, dtype=np.float64)
            x2_arr = np.asarray(xs2, dtype=np.float64)
            n_pts = len(x1_arr)
            if n_pts < max(8, int(min_inliers)):
                continue
            f_avg = 0.5 * (float(cameras[ci].K[0, 0]) + float(cameras[cj].K[0, 0]))
            thresh = 6.0 / max(1.0, f_avg)
            best_E = None
            best_mask = None
            best_inl = 0
            best_med_px = float("inf")
            ones = np.ones((n_pts, 1), dtype=np.float64)
            a_all = np.hstack((x1_arr, ones))
            b_all = np.hstack((x2_arr, ones))
            for _ in range(int(n_iters)):
                idx = rng.choice(n_pts, size=8, replace=False)
                E_cand = _solve_eight_point_essential(x1_arr[idx], x2_arr[idx])
                if E_cand is None:
                    continue
                ea = (E_cand @ a_all.T).T
                etb = (E_cand.T @ b_all.T).T
                e = np.sum(b_all * ea, axis=1)
                sd = np.abs(e) / np.sqrt(etb[:, 0] ** 2 + etb[:, 1] ** 2 + ea[:, 0] ** 2 + ea[:, 1] ** 2 + 1e-18)
                mask = sd < thresh
                inl = int(np.sum(mask))
                if inl > best_inl:
                    best_inl = inl
                    best_E = E_cand
                    best_mask = mask
                    best_med_px = float(np.median(sd) * f_avg)
            if best_E is not None and best_mask is not None and best_inl >= max(int(min_inliers), int(0.6 * n_pts)):
                R_rel, t_unit = _decompose_essential_cheirality(best_E, x1_arr[best_mask], x2_arr[best_mask])
                pair_fits[(ci, cj)] = (R_rel, t_unit, best_inl, n_pts, best_med_px)
                pair_fits[(cj, ci)] = (R_rel.T, -(R_rel.T @ t_unit), best_inl, n_pts, best_med_px)
                # Strongly favor cameras whose prior Sampson error already agrees with neighbors
                prior_m = pair_prior_med_px.get((ci, cj), 999.0)
                weight = float(best_inl) / (1.0 + prior_m / 4.0)
                cam_support[ci] += weight
                cam_support[cj] += weight

        if np.any(cam_support > 0.0):
            ref_cam = int(np.argmax(cam_support))
            for cj in range(n_cams):
                if cj == ref_cam or (ref_cam, cj) not in pair_fits:
                    continue
                prior_m = pair_prior_med_px.get((ref_cam, cj), float("inf"))
                # NEVER overwrite a camera whose prior already passes epipolar sanity (< 12 px)!
                if prior_m <= 12.0:
                    continue
                R_rel, t_unit, _inl, _npts, fit_med_px = pair_fits[(ref_cam, cj)]
                if fit_med_px >= min(8.0, 0.4 * prior_m):
                    continue
                R_prior_rel = cameras[cj].R @ cameras[ref_cam].R.T
                ang_diff = _rotation_angle_deg(R_rel, R_prior_rel)
                if replace_deg < ang_diff <= 60.0:
                    R_new = R_rel @ cameras[ref_cam].R
                    base_vec = cameras[cj].center_world - cameras[ref_cam].center_world
                    base_len = float(np.linalg.norm(base_vec))
                    t_norm = max(1e-9, float(np.linalg.norm(t_unit)))
                    # Strict cheirality: t_rel = R_j (C_ref - C_j) -> C_j = C_ref - R_j^T * (base_len * t_unit)
                    C_new = cameras[ref_cam].center_world - R_new.T @ ((t_unit / t_norm) * base_len)
                    # Reject repose if cheiral translation opposes prior baseline hemisphere (never flip sign!)
                    if float(np.dot(C_new - cameras[ref_cam].center_world, base_vec)) <= 0.0:
                        continue
                    t_new = -R_new @ C_new
                    updated[cj] = CameraView(cameras[cj].cam_id, cameras[cj].K, R_new, t_new, cameras[cj].dist)
                    reposed.append(cameras[cj].cam_id)

    return updated, sigma_calib_coarse, {
        "s1_status": "reposed" if reposed else "prior_kept",
        "ref_cam": cameras[ref_cam].cam_id,
        "reposed_cameras": reposed,
        "sigma_calib_coarse_px": round(sigma_calib_coarse, 3),
        "prior_median_sampson_px": round(float(np.median(prior_residuals_px)), 3) if prior_residuals_px else 0.0,
    }


@dataclass
class Cluster3D:
    """One verified multi-view 3D person hypothesis in a single frame."""

    members: dict[int, Detection2D]    # cam_idx -> Detection2D
    points_3d: np.ndarray              # (J, 3) world coordinates (NaN where invalid)
    valid: np.ndarray                  # (J,) bool
    median_z: float
    ambiguous: bool = False


def _triangulate_cluster_quick(
    cameras: list[CameraView],
    members: dict[int, Detection2D],
    *,
    sigma_calib_px: float = 4.0,
    min_ray_angle_deg: float = 5.0,
    verify_max_z: float = 3.0,
) -> tuple[np.ndarray, np.ndarray, float, bool, dict[int, Detection2D]]:
    """Fast vectorized triangulation & verification with single-outlier-view trimming."""
    from .tto_smooth import triangulate_frame_vectorized

    cur_mem = dict(members)
    first_det = next(iter(cur_mem.values()))
    n_j = len(first_det.conf)

    while len(cur_mem) >= 2:
        pts3d, _lam, val, cam_med_z = triangulate_frame_vectorized(
            cameras, cur_mem, n_j,
            sigma_calib_px=sigma_calib_px,
            min_ray_angle_deg=min_ray_angle_deg,
            gn_iters=3,
        )
        c_zs = {c: float(cam_med_z[c]) for c in cur_mem if math.isfinite(float(cam_med_z[c]))}
        if not np.any(val) or not c_zs:
            return pts3d, val, float("inf"), False, cur_mem
        med_z = float(np.median(list(c_zs.values())))
        worst_c = max(c_zs, key=lambda c: c_zs[c])
        # If a single corrupted camera view is wildly inconsistent (>= 3 views), trim it and re-verify
        if len(cur_mem) >= 3 and (c_zs[worst_c] > max(2.5 * float(verify_max_z), 5.0) or (med_z > float(verify_max_z) and c_zs[worst_c] > 1.8 * med_z)):
            del cur_mem[worst_c]
            continue
        return pts3d, val, med_z, True, cur_mem

    return np.full((n_j, 3), np.nan, dtype=np.float64), np.zeros(n_j, dtype=bool), float("inf"), False, cur_mem


def match_detections_multiview_frame(
    cameras: list[CameraView],
    dets_by_cam: list[list[Detection2D]],
    *,
    sigma_calib_px: float = 4.0,
    gate: float = 4.0,
    ratio_thresh: float = 1.5,
    joint_subset: list[int] | None = None,
    min_ray_angle_deg: float = 5.0,
    min_shared_joints: int = 5,
    verify_max_z: float = 3.0,
    active_cam_mask: list[bool] | None = None,
) -> tuple[list[Cluster3D], dict]:
    """Stage S3 / S5: cycle-consistent C-view clustering with complete linkage & 3D verification."""
    n_cams = len(cameras)
    cam_ok = [True] * n_cams if active_cam_mask is None else list(active_cam_mask)

    # Precompute pairwise cost matrices & candidate edges
    pair_costs: dict[tuple[int, int, int, int], tuple[float, bool]] = {}
    edges: list[tuple[bool, float, int, int, int, int]] = []  # (ambiguous, cost, ci, cj, dp, dq)
    ambiguous_edges = 0

    for ci in range(n_cams):
        if not cam_ok[ci] or not dets_by_cam[ci]:
            continue
        for cj in range(ci + 1, n_cams):
            if not cam_ok[cj] or not dets_by_cam[cj]:
                continue
            # Check baseline separation (weak baseline < 0.05 m skipped)
            if float(np.linalg.norm(cameras[ci].center_world - cameras[cj].center_world)) < 0.05:
                continue
            E_ij = essential_matrix(cameras[ci], cameras[cj])
            np_i, nq_j = len(dets_by_cam[ci]), len(dets_by_cam[cj])
            mat = np.full((np_i, nq_j), float("inf"), dtype=np.float64)
            for p_i, dp in enumerate(dets_by_cam[ci]):
                for q_j, dq in enumerate(dets_by_cam[cj]):
                    c_val, ok, _ns = pair_epipolar_cost(
                        dp, dq, cameras[ci], cameras[cj], E_ij,
                        sigma_calib_px=sigma_calib_px,
                        joint_subset=joint_subset,
                        min_shared_joints=min_shared_joints,
                    )
                    pair_costs[(ci, cj, p_i, q_j)] = (c_val, ok)
                    pair_costs[(cj, ci, q_j, p_i)] = (c_val, ok)
                    if ok and c_val <= float(gate):
                        mat[p_i, q_j] = c_val

            if not np.any(np.isfinite(mat)):
                continue
            r_ind, c_ind = linear_sum_assignment(mat)
            for p_i, q_j in zip(r_ind, c_ind):
                c1 = float(mat[p_i, q_j])
                if not math.isfinite(c1) or c1 > float(gate):
                    continue
                # Ratio test against second-best competitor in row OR column (same epipolar line check!)
                row_others = [float(mat[p_i, k]) for k in range(nq_j) if k != q_j and math.isfinite(mat[p_i, k])]
                col_others = [float(mat[k, q_j]) for k in range(np_i) if k != p_i and math.isfinite(mat[k, q_j])]
                c2 = min(row_others + col_others) if (row_others or col_others) else float("inf")
                is_amb = (c2 <= float(gate)) and (c2 < float(ratio_thresh) * max(1e-6, c1))
                if is_amb:
                    ambiguous_edges += 1
                edges.append((is_amb, c1, ci, cj, int(p_i), int(q_j)))

    # Process non-ambiguous edges first, deterministically sorted by (ambiguous, cost, ci, cj, p, q)
    edges.sort(key=lambda e: (e[0], e[1], e[2], e[3], e[4], e[5]))

    # Constrained agglomeration with one-detection-per-camera + complete linkage (indexed consistently by positional index)
    clusters: dict[int, dict[int, tuple[int, Detection2D]]] = {}
    node_to_cid: dict[tuple[int, int], int] = {}
    next_cid = 0
    for c in range(n_cams):
        if not cam_ok[c]:
            continue
        for pos_i, det in enumerate(dets_by_cam[c]):
            clusters[next_cid] = {c: (pos_i, det)}
            node_to_cid[(c, pos_i)] = next_cid
            next_cid += 1

    ambiguous_clusters: set[int] = set()
    for is_amb, _c1, ci, cj, p_i, q_j in edges:
        ca = node_to_cid[(ci, p_i)]
        cb = node_to_cid[(cj, q_j)]
        if ca == cb:
            continue
        ma = clusters[ca]
        mb = clusters[cb]
        # Constraint 1: one detection per camera per cluster
        if set(ma.keys()) & set(mb.keys()):
            continue
        # Ambiguous 2-view-only merge forbidden (needs a 3rd view or track prior)
        if is_amb and len(ma) == 1 and len(mb) == 1:
            ambiguous_clusters.add(ca)
            ambiguous_clusters.add(cb)
            continue
        # Constraint 2: complete linkage (every valid internal pair must pass gate; at most 1 failing pair if >=4 views)
        fails = 0
        for cam_a, (pos_a, _det_a) in ma.items():
            for cam_b, (pos_b, _det_b) in mb.items():
                if cam_a == cam_b:
                    continue
                val_c, ok_c = pair_costs.get((cam_a, cam_b, pos_a, pos_b), (float("inf"), False))
                if ok_c and val_c > float(gate):
                    fails += 1
        max_fails = 1 if (len(ma) + len(mb)) >= 4 else 0
        if fails > max_fails:
            continue
        # Merge cb into ca
        ma.update(mb)
        for cam_b, (pos_b, _det_b) in mb.items():
            node_to_cid[(cam_b, pos_b)] = ca
        del clusters[cb]

    # Verify each cluster with >= 2 views via 3D triangulation
    verified: list[Cluster3D] = []
    orphans = 0
    for cid, members_wrapped in clusters.items():
        members = {c: det for c, (_pos, det) in members_wrapped.items()}
        if len(members) < 2:
            orphans += len(members)
            continue
        pts3d, val, med_z, depth_ok, trimmed = _triangulate_cluster_quick(
            cameras, members, sigma_calib_px=sigma_calib_px, min_ray_angle_deg=min_ray_angle_deg,
            verify_max_z=verify_max_z,
        )
        orphans += len(members) - len(trimmed)
        if not depth_ok or int(np.sum(val)) == 0 or med_z > float(verify_max_z):
            orphans += len(trimmed)
            continue
        verified.append(Cluster3D(
            members=trimmed,
            points_3d=pts3d,
            valid=val,
            median_z=med_z,
            ambiguous=(cid in ambiguous_clusters),
        ))

    return verified, {
        "ambiguous_edges": ambiguous_edges,
        "orphan_detections": orphans,
        "clusters_verified": len(verified),
    }


@dataclass
class _ActorTrack:
    track_id: int
    n_joints: int
    first_frame: int
    last_frame: int
    pos: np.ndarray            # (J, 3) filtered 3D joint positions
    vel: np.ndarray            # (J, 3) 3D joint velocities (m/frame)
    valid: np.ndarray          # (J,) bool
    state: str = "TENTATIVE"   # TENTATIVE | CONFIRMED | COASTING | LOST
    hits: int = 1
    misses: int = 0
    history_members: dict[int, dict[int, Detection2D]] = field(default_factory=dict)
    history_pts: dict[int, tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)
    bone_medians: dict[tuple[int, int], float] = field(default_factory=dict)

    def predict(self, dt_frames: int = 1) -> np.ndarray:
        return self.pos + self.vel * float(dt_frames)

    def pelvis_pos(self) -> np.ndarray:
        if np.any(self.valid):
            return np.nanmean(self.pos[self.valid], axis=0)
        return np.zeros(3, dtype=np.float64)


def associate_multiview_sequence(
    cameras: list[CameraView],
    per_frame_dets: list[list[list[Detection2D]]],
    *,
    fps: float = 30.0,
    sigma_calib_px: float = 4.0,
    gate: float = 4.0,
    joint_subset: list[int] | None = None,
    bone_edges: list[tuple[int, int]] | None = None,
    min_ray_angle_deg: float = 5.0,
    min_shared_joints: int = 5,
    active_cam_masks: list[list[bool]] | None = None,
    max_actors: int = 8,
    confirm_hits: int = 2,
    verify_max_z: float = 3.5,
) -> tuple[dict[str, dict[int, dict[int, Detection2D]]], dict[str, tuple[np.ndarray, np.ndarray]], dict]:
    """Track-first cross-view multi-person association across all frames with Re-ID & canonical IDs.

    Returns:
      - ``actor_assignments``: ``{actor_id: {frame_idx: {cam_idx: Detection2D}}}``
      - ``actor_init_3d``: ``{actor_id: (pts_F_J_3, valid_F_J)}``
      - ``assoc_stats``: structured diagnostics (``actors_matched``, ``ambiguous_frames``, ``orphan_detections``, ``reid_events``, ...)
    """
    n_frames = len(per_frame_dets)
    n_cams = len(cameras)
    n_joints = 0
    for f_list in per_frame_dets:
        for c_list in f_list:
            if c_list:
                n_joints = len(c_list[0].conf)
                break
        if n_joints:
            break
    if n_frames == 0 or n_cams < 2 or n_joints == 0:
        return {}, {}, {"actors_matched": 0, "actor_ids": [], "ambiguous_frames": 0, "orphan_detections": 0, "id_switch_suspects": 0, "reid_events": 0}

    max_coast = max(3, int(round(0.5 * fps)))
    max_lost = max(15, int(round(4.0 * fps)))
    tracks: list[_ActorTrack] = []
    next_tid = 0
    ambiguous_frames = 0
    total_orphans = 0
    reid_events = 0
    id_switch_suspects = 0

    def _compute_bone_sig(pts_3d: np.ndarray, val_3d: np.ndarray) -> dict[tuple[int, int], float]:
        sig: dict[tuple[int, int], float] = {}
        for p_j, c_j in (bone_edges or ()):
            if 0 <= p_j < len(val_3d) and 0 <= c_j < len(val_3d) and val_3d[p_j] and val_3d[c_j]:
                d = float(np.linalg.norm(pts_3d[c_j] - pts_3d[p_j]))
                if math.isfinite(d) and d > 1e-4:
                    sig[(p_j, c_j)] = d
        return sig

    def _bone_sig_diff(sig_a: dict[tuple[int, int], float], sig_b: dict[tuple[int, int], float]) -> float:
        shared_b = [abs(sig_a[e] - sig_b[e]) / max(0.05, 0.5 * (sig_a[e] + sig_b[e])) for e in sig_a if e in sig_b]
        return float(np.median(shared_b)) if shared_b else 0.0

    for f in range(n_frames):
        # Age LOST tracks every frame so expired tracks actually transition to EXPIRED!
        for tr in tracks:
            if tr.state == "LOST" and (f - tr.last_frame) > max_lost:
                tr.state = "EXPIRED"

        dets_by_cam = per_frame_dets[f]
        cam_mask = active_cam_masks[f] if active_cam_masks is not None else [True] * n_cams
        used_per_cam: list[set[int]] = [set() for _ in range(n_cams)]

        # 1. Track-first assignment: project active tracks into each camera & match via Hungarian on OKS cost
        active_tracks = [tr for tr in tracks if tr.state in ("CONFIRMED", "TENTATIVE", "COASTING")]
        assigned_members: dict[int, dict[int, Detection2D]] = {tr.track_id: {} for tr in active_tracks}

        if active_tracks:
            preds = {tr.track_id: tr.predict(max(1, f - tr.last_frame)) for tr in active_tracks}
            for c in range(n_cams):
                if not cam_mask[c] or not dets_by_cam[c]:
                    continue
                cam_c = cameras[c]
                fx_c, fy_c = float(cam_c.K[0, 0]), float(cam_c.K[1, 1])
                cx_c, cy_c = float(cam_c.K[0, 2]), float(cam_c.K[1, 2])
                cost_mat = np.full((len(active_tracks), len(dets_by_cam[c])), float("inf"), dtype=np.float64)
                det_uvs = [
                    np.column_stack((fx_c * d.xy_norm[:, 0] + cx_c, fy_c * d.xy_norm[:, 1] + cy_c))
                    for d in dets_by_cam[c]
                ]
                for ti, tr in enumerate(active_tracks):
                    pred_3d = preds[tr.track_id]
                    coast_px = 4.0 * (1.0 + 0.5 * tr.misses)
                    xc_tr = (cam_c.R @ pred_3d.T).T + cam_c.t[None, :]  # (J, 3)
                    zc_tr = xc_tr[:, 2]
                    z_ok = tr.valid & (zc_tr > 1e-4)
                    if not np.any(z_ok):
                        continue
                    zs_safe = np.maximum(zc_tr, 1e-4)
                    uv_pred = np.column_stack((fx_c * (xc_tr[:, 0] / zs_safe) + cx_c, fy_c * (xc_tr[:, 1] / zs_safe) + cy_c))
                    base_var = float(sigma_calib_px ** 2 + coast_px ** 2)
                    for di, det in enumerate(dets_by_cam[c]):
                        ok = z_ok & (det.conf >= 0.25)
                        if not np.any(ok):
                            continue
                        diff = uv_pred[ok] - det_uvs[di][ok]
                        err2 = diff[:, 0] * diff[:, 0] + diff[:, 1] * diff[:, 1]
                        var = np.maximum(1.0, det.sigma_px[ok] ** 2 + base_var)
                        w_ok = det.conf[ok]
                        w_sum = float(np.sum(w_ok))
                        if w_sum > 0.5:
                            val_oks = float(np.sum(w_ok * np.minimum(err2 / var, 9.0))) / w_sum
                            if val_oks <= float(gate):
                                # Include Gaussian log-variance / miss penalty so coasting tracks never steal active tracks' detections
                                cost_mat[ti, di] = val_oks + 0.5 * float(tr.misses)
                if np.any(np.isfinite(cost_mat)):
                    r_ind, c_ind = linear_sum_assignment(cost_mat)
                    for ti, di in zip(r_ind, c_ind):
                        if math.isfinite(cost_mat[ti, di]) and cost_mat[ti, di] <= float(gate) + 0.5 * float(active_tracks[ti].misses):
                            tr = active_tracks[ti]
                            det_hit = dets_by_cam[c][di]
                            assigned_members[tr.track_id][c] = det_hit
                            used_per_cam[c].add(det_hit.det_idx)

        # Update assigned tracks via 3D triangulation; reject implausible jumps
        for tr in active_tracks:
            mem = assigned_members[tr.track_id]
            if len(mem) >= 2:
                pts3d, val3d, med_z, depth_ok, trimmed = _triangulate_cluster_quick(
                    cameras, mem, sigma_calib_px=sigma_calib_px, min_ray_angle_deg=min_ray_angle_deg,
                    verify_max_z=verify_max_z,
                )
                for c, det in mem.items():
                    if c not in trimmed:
                        used_per_cam[c].discard(det.det_idx)
                mem = trimmed
                if depth_ok and np.any(val3d) and med_z <= float(verify_max_z):
                    dt_s = max(1, f - tr.last_frame) / max(1.0, float(fps))
                    both = tr.valid & val3d
                    if np.any(both):
                        old_c = np.nanmean(tr.pos[both], axis=0)
                        new_c = np.nanmean(pts3d[both], axis=0)
                    else:
                        old_c = tr.pelvis_pos()
                        new_c = np.nanmean(pts3d[val3d], axis=0)
                    jump_m = float(np.linalg.norm(new_c - old_c))
                    if jump_m <= 4.5 * dt_s + 0.5:
                        if jump_m > max(0.75, 3.0 * dt_s + 0.35):
                            id_switch_suspects += 1
                        dt_f = float(max(1, f - tr.last_frame))
                        new_vel = tr.vel.copy()
                        if np.any(both):
                            new_vel[both] = 0.6 * ((pts3d[both] - tr.pos[both]) / dt_f) + 0.4 * tr.vel[both]
                        new_pos = tr.pos.copy()
                        new_pos[val3d] = pts3d[val3d]
                        tr.pos = new_pos
                        tr.vel = new_vel
                        tr.valid = tr.valid | val3d
                        tr.last_frame = f
                        tr.hits += 1
                        tr.misses = 0
                        if tr.hits >= int(confirm_hits):
                            tr.state = "CONFIRMED"
                        tr.history_members[f] = mem
                        tr.history_pts[f] = (pts3d, val3d)
                        bsig = _compute_bone_sig(pts3d, val3d)
                        for e, l_val in bsig.items():
                            tr.bone_medians[e] = 0.8 * tr.bone_medians.get(e, l_val) + 0.2 * l_val
                        continue
            # Unmatched or failed verification -> release detections back to clustering
            for c, det in mem.items():
                used_per_cam[c].discard(det.det_idx)
            tr.misses += 1
            if (f - tr.last_frame) > max_lost:
                tr.state = "EXPIRED"
            elif tr.misses > max_coast:
                tr.state = "LOST"
            elif tr.state == "CONFIRMED":
                tr.state = "COASTING"

        # 2. Epipolar multi-view clustering on remaining unassigned detections
        rem_dets = [
            [d for d in dets_by_cam[c] if d.det_idx not in used_per_cam[c]]
            for c in range(n_cams)
        ]
        rem_wrapped: list[list[Detection2D]] = []
        orig_lookup: list[list[Detection2D]] = []
        for c in range(n_cams):
            wrapped_c: list[Detection2D] = []
            orig_c: list[Detection2D] = []
            for local_i, d in enumerate(rem_dets[c]):
                wrapped_c.append(Detection2D(
                    cam_idx=d.cam_idx, det_idx=local_i, uv=d.uv, conf=d.conf,
                    sigma_px=d.sigma_px, xy_norm=d.xy_norm, sigma_norm=d.sigma_norm,
                    appearance=d.appearance,
                ))
                orig_c.append(d)
            rem_wrapped.append(wrapped_c)
            orig_lookup.append(orig_c)

        new_clusters, f_stat = match_detections_multiview_frame(
            cameras, rem_wrapped,
            sigma_calib_px=sigma_calib_px,
            gate=gate,
            joint_subset=joint_subset,
            min_ray_angle_deg=min_ray_angle_deg,
            min_shared_joints=min_shared_joints,
            verify_max_z=verify_max_z,
            active_cam_mask=cam_mask,
        )
        if f_stat["ambiguous_edges"] > 0:
            ambiguous_frames += 1
        total_orphans += int(f_stat["orphan_detections"])

        # Re-ID against COASTING and LOST tracks via Hungarian (capped spatial reach + bone signature)
        reid_candidates = [tr for tr in tracks if tr.state in ("COASTING", "LOST") and f not in tr.history_members]
        matched_cluster_idx: set[int] = set()
        if reid_candidates and new_clusters:
            rcost = np.full((len(reid_candidates), len(new_clusters)), float("inf"), dtype=np.float64)
            cl_sigs = [_compute_bone_sig(cl.points_3d, cl.valid) for cl in new_clusters]
            cl_cents = [np.nanmean(cl.points_3d[cl.valid], axis=0) for cl in new_clusters]
            for ri, ltr in enumerate(reid_candidates):
                dt_s = max(1, f - ltr.last_frame) / max(1.0, float(fps))
                max_reach = min(3.0 * dt_s + 0.4, 3.0)
                l_cent = ltr.pelvis_pos()
                for ci, cl_c in enumerate(cl_cents):
                    dist = float(np.linalg.norm(cl_c - l_cent))
                    if dist <= max_reach:
                        bdiff = _bone_sig_diff(ltr.bone_medians, cl_sigs[ci]) if ltr.bone_medians else 0.0
                        if bdiff <= 0.25:
                            rcost[ri, ci] = dist + 2.0 * bdiff
            if np.any(np.isfinite(rcost)):
                r_ind, c_ind = linear_sum_assignment(rcost)
                for ri, ci in zip(r_ind, c_ind):
                    if math.isfinite(rcost[ri, ci]):
                        ltr = reid_candidates[ri]
                        cl = new_clusters[ci]
                        orig_mem = {c: orig_lookup[c][det.det_idx] for c, det in cl.members.items()}
                        ltr.pos = np.where(cl.valid[:, None], cl.points_3d, ltr.pos)
                        ltr.vel[:] = 0.0
                        ltr.valid = ltr.valid | cl.valid
                        ltr.last_frame = f
                        ltr.misses = 0
                        ltr.hits += 1
                        ltr.state = "CONFIRMED"
                        ltr.history_members[f] = orig_mem
                        ltr.history_pts[f] = (cl.points_3d, cl.valid)
                        for e, l_val in cl_sigs[ci].items():
                            ltr.bone_medians[e] = 0.8 * ltr.bone_medians.get(e, l_val) + 0.2 * l_val
                        matched_cluster_idx.add(ci)
                        reid_events += 1

        # Spawn new tracks for unmatched clusters (cap excludes EXPIRED tracks)
        live_track_cnt = sum(1 for t in tracks if t.state != "EXPIRED")
        for ci, cl in enumerate(new_clusters):
            if ci in matched_cluster_idx:
                continue
            if live_track_cnt >= max(int(max_actors) * 3, 12):
                break
            orig_mem = {c: orig_lookup[c][det.det_idx] for c, det in cl.members.items()}
            pos_init = np.where(cl.valid[:, None], cl.points_3d, 0.0)
            tr = _ActorTrack(
                track_id=next_tid,
                n_joints=n_joints,
                first_frame=f,
                last_frame=f,
                pos=pos_init,
                vel=np.zeros((n_joints, 3), dtype=np.float64),
                valid=cl.valid.copy(),
                state="CONFIRMED" if confirm_hits <= 1 else "TENTATIVE",
                hits=1,
                bone_medians=_compute_bone_sig(cl.points_3d, cl.valid),
            )
            tr.history_members[f] = orig_mem
            tr.history_pts[f] = (cl.points_3d, cl.valid)
            tracks.append(tr)
            next_tid += 1
            live_track_cnt += 1

    # Canonical deterministic IDs: 3D centroid tie-breaking (bitwise invariant to detection order)
    def _canon_key(tr: _ActorTrack) -> tuple[int, float, float, float]:
        pts0, val0 = tr.history_pts[tr.first_frame]
        if np.any(val0):
            c0 = np.nanmean(pts0[val0], axis=0)
            return (tr.first_frame, round(float(c0[0]), 3), round(float(c0[1]), 3), round(float(c0[2]), 3))
        return (tr.first_frame, 0.0, 0.0, 0.0)

    min_keep = min(int(confirm_hits), max(1, n_frames))
    kept = [tr for tr in tracks if tr.hits >= min_keep]
    kept.sort(key=lambda tr: (-tr.hits, _canon_key(tr)))
    kept = kept[:int(max_actors)]
    kept.sort(key=_canon_key)

    actor_assignments: dict[str, dict[int, dict[int, Detection2D]]] = {}
    actor_init_3d: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for idx, tr in enumerate(kept):
        aid = f"A{idx + 1}"
        actor_assignments[aid] = tr.history_members
        pts_seq = np.full((n_frames, n_joints, 3), np.nan, dtype=np.float64)
        val_seq = np.zeros((n_frames, n_joints), dtype=bool)
        for f, (p3, v3) in tr.history_pts.items():
            pts_seq[f] = p3
            val_seq[f] = v3
        actor_init_3d[aid] = (pts_seq, val_seq)

    return actor_assignments, actor_init_3d, {
        "actors_matched": len(kept),
        "actor_ids": list(actor_assignments.keys()),
        "ambiguous_frames": ambiguous_frames,
        "orphan_detections": total_orphans,
        "id_switch_suspects": id_switch_suspects,
        "reid_events": reid_events,
    }
