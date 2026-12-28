# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clean-room Schur-Complement Test-Time Optimization (TTO) Bundle Adjustment (pure float64 NumPy).

Textbook camera-centric bundle adjustment (Triggs et al., 2000):
- Camera-centric parameterization ``x_c = R (X - C)`` with ``R' = exp([omega]_x) R`` and ``C' = C + dC``
  (decouples camera rotation from center translation, matching deg/cm priors and receipts directly).
- Exact 7-DoF gauge fixing: drops anchor camera (6 DoF) and projects scale camera ``dC_s = Q_s eta``
  onto the plane perpendicular to the anchor baseline ``b_hat`` (1 DoF) -> ``6C - 7`` free params.
- Vectorized Schur complement ``S = U - W V^-1 W^T`` with Nielsen LM damping + soft camera priors.
- GNC Geman-McClure (coarse S4) -> Tukey (tight S6) IRLS robustness.
- Per-camera 15-frame window quarantine with leave-one-out DLT-PnP + LM resection check (``REPOSED`` vs ``CORRUPT``),
  plus integer/subframe temporal sync offset detection (Stage S2).
- Strict safety bounds: never silently clamps blown-up camera updates; reverts and flags violations.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import time

import numpy as np

from .association import Detection2D, skew
from .triangulate import CameraView, _project_undistorted_px, triangulate_point_multiview, undistort_pixel

TRUST_PRESETS = {
    "high": (1.0, 0.03, 15.0, 0.50),    # (sigma_deg, sigma_m, max_deg, max_m)
    "medium": (5.0, 0.15, 15.0, 0.50),
    "low": (15.0, 0.50, 25.0, 1.00),
}


def so3_exp(omega: np.ndarray) -> np.ndarray:
    """Rodrigues exponential map ``exp([omega]_x)`` -> 3x3 rotation matrix."""
    w = np.asarray(omega, dtype=np.float64)
    theta = float(np.linalg.norm(w))
    K = skew(w)
    if theta < 1e-8:
        return np.eye(3, dtype=np.float64) + K + 0.5 * (K @ K)
    return np.eye(3, dtype=np.float64) + (math.sin(theta) / theta) * K + ((1.0 - math.cos(theta)) / (theta * theta)) * (K @ K)


def so3_log(R: np.ndarray) -> np.ndarray:
    """Logarithm map ``log(R)`` -> 3-vector rotation axis * angle (radians)."""
    tr = float(np.trace(R))
    cos_t = max(-1.0, min(1.0, 0.5 * (tr - 1.0)))
    theta = math.acos(cos_t)
    w_skew = np.array((R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]), dtype=np.float64)
    if theta < 1e-7:
        return 0.5 * w_skew
    if abs(math.pi - theta) < 1e-4:
        # Near pi: extract signed unit axis from the dominant column of (R + I) / 2
        M = 0.5 * (R + np.eye(3, dtype=np.float64))
        k_dom = int(np.argmax(np.diag(M)))
        col = M[:, k_dom]
        nrm = float(np.linalg.norm(col))
        if nrm < 1e-9:
            return np.array((theta, 0.0, 0.0), dtype=np.float64)
        return theta * (col / nrm)
    return (0.5 * theta / math.sin(theta)) * w_skew


def _orthogonal_plane_basis(b_hat: np.ndarray) -> np.ndarray:
    """Return 3x2 orthonormal basis ``Q_s`` spanning the plane perpendicular to unit vector ``b_hat``."""
    u = np.asarray(b_hat, dtype=np.float64)
    u = u / max(1e-12, float(np.linalg.norm(u)))
    ref = np.array((1.0, 0.0, 0.0), dtype=np.float64) if abs(u[0]) < 0.9 else np.array((0.0, 1.0, 0.0), dtype=np.float64)
    e1 = np.cross(u, ref)
    e1 /= max(1e-12, float(np.linalg.norm(e1)))
    e2 = np.cross(u, e1)
    e2 /= max(1e-12, float(np.linalg.norm(e2)))
    return np.column_stack((e1, e2))  # (3, 2)


def _irls_weight(z: np.ndarray, *, mode: str = "gnc", mu: float = 1.0, tukey_c: float = 4.685) -> np.ndarray:
    """Compute IRLS weights ``psi(z)`` for whitened residual magnitudes ``z = ||r|| / sigma``."""
    z2 = z * z
    if mode == "tukey":
        c2 = float(tukey_c) ** 2
        inside = z2 < c2
        out = np.zeros_like(z2)
        t = 1.0 - (z2[inside] / c2)
        out[inside] = t * t
        return out
    # Graduated Non-Convexity Geman-McClure: w = (mu / (mu + z^2))^2
    m = max(1e-3, float(mu))
    ratio = m / (m + z2)
    return ratio * ratio


def _robust_loss(z: np.ndarray, *, mode: str = "gnc", mu: float = 1.0, tukey_c: float = 4.685) -> np.ndarray:
    z2 = z * z
    if mode == "tukey":
        c2 = float(tukey_c) ** 2
        inside = z2 < c2
        out = np.full_like(z2, c2 / 6.0)
        t = 1.0 - z2[inside] / c2
        out[inside] = (c2 / 6.0) * (1.0 - t * t * t)
        return out
    m = max(1e-3, float(mu))
    return 0.5 * (m * z2) / (m + z2)


def select_keyframes_fps(
    actor_init_3d: dict[str, tuple[np.ndarray, np.ndarray]],
    n_frames: int,
    *,
    max_keyframes: int = 30,
) -> list[int]:
    """Select up to ``max_keyframes`` spatially diverse frames via deterministic farthest-point sampling."""
    if n_frames <= max_keyframes:
        return list(range(n_frames))
    # Build per-frame centroid feature vector across all actors
    valid_frames: list[int] = []
    feats: list[np.ndarray] = []
    aids = sorted(actor_init_3d.keys())
    for f in range(n_frames):
        parts = []
        any_ok = False
        for aid in aids:
            pts, val = actor_init_3d[aid]
            if f < len(pts) and np.any(val[f]):
                parts.append(np.nanmean(pts[f, val[f]], axis=0))
                any_ok = True
            else:
                parts.append(np.zeros(3, dtype=np.float64))
        if any_ok:
            valid_frames.append(f)
            feats.append(np.concatenate(parts))
    if len(valid_frames) <= max_keyframes:
        return valid_frames

    feat_mat = np.stack(feats, axis=0)
    chosen = [0]
    min_d2 = np.sum((feat_mat - feat_mat[0]) ** 2, axis=1)
    while len(chosen) < max_keyframes:
        nxt = int(np.argmax(min_d2))
        if nxt in chosen:
            break
        chosen.append(nxt)
        d2 = np.sum((feat_mat - feat_mat[nxt]) ** 2, axis=1)
        min_d2 = np.minimum(min_d2, d2)
    return sorted(valid_frames[i] for i in chosen)


def build_ba_observations(
    cameras: list[CameraView],
    actor_assignments: dict[str, dict[int, dict[int, Detection2D]]],
    actor_init_3d: dict[str, tuple[np.ndarray, np.ndarray]],
    keyframes: list[int],
    *,
    sigma_calib_px: float = 2.0,
    quarantine_mask: np.ndarray | None = None,  # (C, F) bool True = quarantined
    cam_weights: np.ndarray | None = None,      # (C,) float in (0, 1]
    joint_subset: list[int] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[tuple[str, int, int]]]:
    """Pack sparse multi-camera keyframe observations into flat vectorized arrays for Schur-LM BA.

    Returns ``(X_init (P,3), obs_pt (M,), obs_cam (M,), obs_uv_u (M,2), obs_w (M,), pt_meta)``
    where ``obs_uv_u`` is undistorted pixel coords and ``obs_w = vis / (sigma_eff^2 + 1e-6)``.
    """
    pts_list: list[np.ndarray] = []
    pt_meta: list[tuple[str, int, int]] = []
    obs_pt: list[int] = []
    obs_cam: list[int] = []
    obs_uv: list[np.ndarray] = []
    obs_sig: list[float] = []
    obs_vis: list[float] = []

    for aid in sorted(actor_assignments.keys()):
        if aid not in actor_init_3d:
            continue
        pts_seq, val_seq = actor_init_3d[aid]
        frame_map = actor_assignments[aid]
        for f in keyframes:
            mem = frame_map.get(f)
            if not mem or f >= len(pts_seq):
                continue
            n_j = pts_seq.shape[1]
            j_iter = range(n_j) if joint_subset is None else [j for j in joint_subset if 0 <= j < n_j]
            for j in j_iter:
                if not val_seq[f, j] or not np.all(np.isfinite(pts_seq[f, j])):
                    continue
                c_obs = []
                for c, det in mem.items():
                    if quarantine_mask is not None and quarantine_mask[c, f]:
                        continue
                    if j < len(det.conf) and det.conf[j] >= 0.25 and np.all(np.isfinite(det.xy_norm[j])):
                        cam = cameras[c]
                        uv_u = np.array((
                            cam.K[0, 0] * det.xy_norm[j, 0] + cam.K[0, 2],
                            cam.K[1, 1] * det.xy_norm[j, 1] + cam.K[1, 2],
                        ), dtype=np.float64)
                        sig_eff = math.hypot(float(det.sigma_px[j]), float(sigma_calib_px))
                        cw = 1.0 if cam_weights is None else float(cam_weights[c])
                        c_obs.append((c, uv_u, sig_eff, float(det.conf[j]) * cw))
                if len(c_obs) >= 2:
                    p_idx = len(pts_list)
                    pts_list.append(pts_seq[f, j].copy())
                    pt_meta.append((aid, f, j))
                    for c, uv_u, sig_eff, vis in c_obs:
                        obs_pt.append(p_idx)
                        obs_cam.append(c)
                        obs_uv.append(uv_u)
                        obs_sig.append(sig_eff)
                        obs_vis.append(vis)

    if not pts_list:
        return (
            np.zeros((0, 3), dtype=np.float64),
            np.zeros(0, dtype=np.int64),
            np.zeros(0, dtype=np.int64),
            np.zeros((0, 2), dtype=np.float64),
            np.zeros(0, dtype=np.float64),
            [],
        )

    sig_arr = np.asarray(obs_sig, dtype=np.float64)
    vis_arr = np.asarray(obs_vis, dtype=np.float64)
    w_base = vis_arr / (sig_arr * sig_arr + 1e-6)
    return (
        np.stack(pts_list, axis=0),
        np.asarray(obs_pt, dtype=np.int64),
        np.asarray(obs_cam, dtype=np.int64),
        np.stack(obs_uv, axis=0),
        w_base,
        pt_meta,
    )


def build_ba_observations_detailed(
    cameras: list[CameraView],
    actor_assignments: dict[str, dict[int, dict[int, Detection2D]]],
    actor_init_3d: dict[str, tuple[np.ndarray, np.ndarray]],
    keyframes: list[int],
    *,
    sigma_calib_px: float = 2.0,
    quarantine_mask: np.ndarray | None = None,
    cam_weights: np.ndarray | None = None,
    joint_subset: list[int] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[tuple[str, int, int]]]:
    """Same as ``build_ba_observations`` but also returns separate ``obs_sig`` and ``obs_vis`` arrays."""
    pts_list: list[np.ndarray] = []
    pt_meta: list[tuple[str, int, int]] = []
    obs_pt: list[int] = []
    obs_cam: list[int] = []
    obs_uv: list[np.ndarray] = []
    obs_sig: list[float] = []
    obs_vis: list[float] = []

    for aid in sorted(actor_assignments.keys()):
        if aid not in actor_init_3d:
            continue
        pts_seq, val_seq = actor_init_3d[aid]
        frame_map = actor_assignments[aid]
        for f in keyframes:
            mem = frame_map.get(f)
            if not mem or f >= len(pts_seq):
                continue
            n_j = pts_seq.shape[1]
            j_iter = range(n_j) if joint_subset is None else [j for j in joint_subset if 0 <= j < n_j]
            for j in j_iter:
                if not val_seq[f, j] or not np.all(np.isfinite(pts_seq[f, j])):
                    continue
                c_obs = []
                for c, det in mem.items():
                    if quarantine_mask is not None and quarantine_mask[c, f]:
                        continue
                    if j < len(det.conf) and det.conf[j] >= 0.25 and np.all(np.isfinite(det.xy_norm[j])):
                        cam = cameras[c]
                        uv_u = np.array((
                            cam.K[0, 0] * det.xy_norm[j, 0] + cam.K[0, 2],
                            cam.K[1, 1] * det.xy_norm[j, 1] + cam.K[1, 2],
                        ), dtype=np.float64)
                        sig_eff = math.hypot(float(det.sigma_px[j]), float(sigma_calib_px))
                        cw = 1.0 if cam_weights is None else float(cam_weights[c])
                        c_obs.append((c, uv_u, sig_eff, float(det.conf[j]) * cw))
                if len(c_obs) >= 2:
                    p_idx = len(pts_list)
                    pts_list.append(pts_seq[f, j].copy())
                    pt_meta.append((aid, f, j))
                    for c, uv_u, sig_eff, vis in c_obs:
                        obs_pt.append(p_idx)
                        obs_cam.append(c)
                        obs_uv.append(uv_u)
                        obs_sig.append(sig_eff)
                        obs_vis.append(vis)

    if not pts_list:
        z0 = np.zeros(0, dtype=np.float64)
        return np.zeros((0, 3), dtype=np.float64), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), np.zeros((0, 2), dtype=np.float64), z0, z0, z0, []

    sig_arr = np.asarray(obs_sig, dtype=np.float64)
    vis_arr = np.asarray(obs_vis, dtype=np.float64)
    w_base = vis_arr / (sig_arr * sig_arr + 1e-6)
    return (
        np.stack(pts_list, axis=0),
        np.asarray(obs_pt, dtype=np.int64),
        np.asarray(obs_cam, dtype=np.int64),
        np.stack(obs_uv, axis=0),
        w_base,
        sig_arr,
        vis_arr,
        pt_meta,
    )


def _compute_reproj_residuals(
    Rs: np.ndarray,       # (C, 3, 3)
    Cs: np.ndarray,       # (C, 3)
    Ks: np.ndarray,       # (C, 3, 3)
    X: np.ndarray,        # (P, 3)
    obs_pt: np.ndarray,   # (M,)
    obs_cam: np.ndarray,  # (M,)
    obs_uv: np.ndarray,   # (M, 2)
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized camera-centric projection ``x_c = R (X - C)`` and pixel residuals ``r = pred - obs``."""
    dx = X[obs_pt] - Cs[obs_cam]                             # (M, 3)
    xc = np.einsum("mij,mj->mi", Rs[obs_cam], dx)            # (M, 3)
    z = np.maximum(xc[:, 2], 1e-4)
    fx = Ks[obs_cam, 0, 0]
    fy = Ks[obs_cam, 1, 1]
    cx = Ks[obs_cam, 0, 2]
    cy = Ks[obs_cam, 1, 2]
    pred_u = fx * (xc[:, 0] / z) + cx
    pred_v = fy * (xc[:, 1] / z) + cy
    r = np.column_stack((pred_u - obs_uv[:, 0], pred_v - obs_uv[:, 1]))
    return r, xc, z


def run_schur_tto_ba(
    cameras: list[CameraView],
    X_init: np.ndarray,
    obs_pt: np.ndarray,
    obs_cam: np.ndarray,
    obs_uv: np.ndarray,
    obs_w_base: np.ndarray,
    *,
    prior_cameras: list[CameraView] | None = None,
    trust: str = "medium",
    robust_mode: str = "gnc",
    max_iters: int = 35,
    time_budget_s: float = 1.5,
    anchor_cam: int | None = None,
    scale_cam: int | None = None,
    proximal_X: np.ndarray | None = None,
    proximal_mu: float = 0.0,
    obs_sig: np.ndarray | None = None,
    obs_vis: np.ndarray | None = None,
    excluded_cams: set[int] | None = None,
) -> tuple[list[CameraView], np.ndarray, dict]:
    """Vectorized Schur-complement LM Bundle Adjustment with exact 7-DoF gauge fixing & soft camera priors."""
    t0 = time.monotonic()
    n_cams = len(cameras)
    n_pts = len(X_init)
    n_obs = len(obs_pt)
    if n_cams < 2 or n_pts < 4 or n_obs < 8:
        return list(cameras), X_init.copy(), {
            "converged": False, "termination_reason": "insufficient_data",
            "iterations": 0, "cost_before": 0.0, "cost_after": 0.0,
            "anchor_cam": cameras[0].cam_id if cameras else "",
            "scale_cam": cameras[1].cam_id if n_cams > 1 else "",
            "extrinsic_delta": {}, "extrinsic_sigma": {}, "warnings": [],
            "observability_min_eig": 0.0,
        }

    priors = cameras if prior_cameras is None else prior_cameras
    sig_deg, sig_m, max_deg, max_m = TRUST_PRESETS.get(str(trust).lower(), TRUST_PRESETS["medium"])
    sig_rad = math.radians(sig_deg)
    inv_sig_w2 = 1.0 / (sig_rad * sig_rad)
    inv_sig_c2 = 1.0 / (sig_m * sig_m)

    Rs = np.stack([c.R.copy() for c in cameras], axis=0)            # (C, 3, 3)
    Cs = np.stack([c.center_world.copy() for c in cameras], axis=0) # (C, 3)
    Ks = np.stack([c.K.copy() for c in cameras], axis=0)            # (C, 3, 3)
    R0s = np.stack([c.R.copy() for c in priors], axis=0)
    C0s = np.stack([c.center_world.copy() for c in priors], axis=0)
    X = X_init.astype(np.float64).copy()

    # Initial residuals for anchor selection & cost_before
    r0, _, _ = _compute_reproj_residuals(Rs, Cs, Ks, X, obs_pt, obs_cam, obs_uv)
    err0_px = np.linalg.norm(r0, axis=1)
    med_before = float(np.median(err0_px))

    # Choose anchor camera: lowest median residual among cameras with >= median observation count
    obs_counts = np.bincount(obs_cam, minlength=n_cams)
    min_cnt = max(4, int(0.5 * np.median(obs_counts[obs_counts > 0])))
    if anchor_cam is None:
        best_a, best_score = 0, float("inf")
        for c in range(n_cams):
            if obs_counts[c] < min_cnt:
                continue
            med_c = float(np.median(err0_px[obs_cam == c]))
            if med_c < best_score:
                best_score = med_c
                best_a = c
        anchor_cam = best_a

    # Choose scale camera: well-observed, low-residual camera maximizing baseline * sqrt(obs_count)
    cam_med_err = [float(np.median(err0_px[obs_cam == c])) if obs_counts[c] > 0 else float("inf") for c in range(n_cams)]
    finite_meds = [m for c, m in enumerate(cam_med_err) if obs_counts[c] >= min_cnt and math.isfinite(m)]
    med_thresh = max(12.0, 2.5 * float(np.median(finite_meds))) if finite_meds else float("inf")
    if scale_cam is None or scale_cam == anchor_cam:
        scores = []
        for c in range(n_cams):
            if c == anchor_cam or obs_counts[c] < min_cnt:
                scores.append(-1.0)
                continue
            base_d = float(np.linalg.norm(Cs[c] - Cs[anchor_cam]))
            qual = 1.0 if cam_med_err[c] <= med_thresh else 0.1
            scores.append(base_d * math.sqrt(float(obs_counts[c])) * qual)
        best_sc = int(np.argmax(scores))
        if scores[best_sc] <= 0.0:
            dists = [float(np.linalg.norm(Cs[c] - Cs[anchor_cam])) if (c != anchor_cam and obs_counts[c] > 0) else -1.0 for c in range(n_cams)]
            best_sc = int(np.argmax(dists))
        scale_cam = best_sc if best_sc != anchor_cam else (1 if anchor_cam == 0 else 0)

    excl = set(excluded_cams or ())
    b_norm = float(np.linalg.norm(Cs[scale_cam] - Cs[anchor_cam]))

    def _build_gauge_matrix(Cs_cur: np.ndarray) -> np.ndarray:
        b_vec = Cs_cur[scale_cam] - Cs_cur[anchor_cam]
        bn = float(np.linalg.norm(b_vec))
        Q_s = _orthogonal_plane_basis(b_vec if bn > 1e-6 else np.array((1.0, 0.0, 0.0)))
        cols_g: list[np.ndarray] = []
        for c in range(n_cams):
            if c == anchor_cam or c in excl:
                continue
            for k in range(3):
                col = np.zeros(6 * n_cams, dtype=np.float64)
                col[6 * c + k] = 1.0
                cols_g.append(col)
            if c == scale_cam:
                for k in range(2):
                    col = np.zeros(6 * n_cams, dtype=np.float64)
                    col[6 * c + 3:6 * c + 6] = Q_s[:, k]
                    cols_g.append(col)
            else:
                for k in range(3):
                    col = np.zeros(6 * n_cams, dtype=np.float64)
                    col[6 * c + 3 + k] = 1.0
                    cols_g.append(col)
        return np.column_stack(cols_g) if cols_g else np.zeros((6 * n_cams, 0), dtype=np.float64)

    P_gauge = _build_gauge_matrix(Cs)

    # Separate residual whitening (1 / obs_sig) from observation confidence/cam weight (obs_vis)
    if obs_sig is not None and obs_vis is not None:
        inv_sig_arr = 1.0 / np.maximum(0.5, np.asarray(obs_sig, dtype=np.float64))
        vis_weight = np.asarray(obs_vis, dtype=np.float64)
    else:
        inv_sig_arr = np.sqrt(np.maximum(1e-12, obs_w_base))
        vis_weight = np.ones_like(obs_w_base)

    def _eval_total_cost(Rs_t, Cs_t, X_t, mu_val: float) -> float:
        r_t, _xc_t, _z_t = _compute_reproj_residuals(Rs_t, Cs_t, Ks, X_t, obs_pt, obs_cam, obs_uv)
        z_mag = np.linalg.norm(r_t, axis=1) * inv_sig_arr
        cost_rep = float(np.sum(vis_weight * _robust_loss(z_mag, mode=robust_mode, mu=mu_val)))
        cost_pri = 0.0
        for c in range(n_cams):
            if c == anchor_cam:
                continue
            dw = so3_log(Rs_t[c] @ R0s[c].T)
            dc = Cs_t[c] - C0s[c]
            cost_pri += 0.5 * (inv_sig_w2 * float(np.dot(dw, dw)) + inv_sig_c2 * float(np.dot(dc, dc)))
        if proximal_X is not None and proximal_mu > 0.0:
            cost_pri += 0.5 * float(proximal_mu) * float(np.sum((X_t - proximal_X) ** 2))
        return cost_rep + cost_pri

    z0_mag = np.linalg.norm(r0, axis=1) * inv_sig_arr
    gnc_mu = min(1e6, max(64.0, 4.0 * float(np.percentile(z0_mag, 75.0)) ** 2)) if robust_mode == "gnc" else 1.0
    cur_cost = _eval_total_cost(Rs, Cs, X, gnc_mu)
    cost_before = cur_cost
    lam = 1e-3
    nu = 2.0
    converged = False
    term_reason = "max_iters"
    iters_done = 0
    accepted_at_mu = 0

    for it in range(int(max_iters)):
        if (time.monotonic() - t0) > float(time_budget_s):
            term_reason = "time_budget"
            break
        if robust_mode == "gnc" and gnc_mu > 1.0 and accepted_at_mu >= 2:
            gnc_mu = max(1.0, gnc_mu * 0.35)
            cur_cost = _eval_total_cost(Rs, Cs, X, gnc_mu)
            accepted_at_mu = 0
            lam = min(lam, 1e-2)

        # Re-tangentize scale-camera gauge plane to current Cs each outer iteration
        P_gauge = _build_gauge_matrix(Cs)

        r, xc, z = _compute_reproj_residuals(Rs, Cs, Ks, X, obs_pt, obs_cam, obs_uv)
        z_pos_mask = xc[:, 2] > 0.05
        z_mag = np.where(z_pos_mask, np.linalg.norm(r, axis=1) * inv_sig_arr, 1e6)
        psi = np.where(z_pos_mask, _irls_weight(z_mag, mode=robust_mode, mu=gnc_mu), 0.0)
        w = obs_w_base * psi  # (M,)
        pt_vis = np.bincount(obs_pt, weights=(w > 1e-10).astype(np.int64), minlength=n_pts)
        w = np.where(pt_vis[obs_pt] >= 2, w, 0.0)

        # Analytical 2x3 J_pi and camera-centric Jacobians J_cam (M,2,6), J_pt (M,2,3)
        fx = Ks[obs_cam, 0, 0]
        fy = Ks[obs_cam, 1, 1]
        z_safe = np.maximum(xc[:, 2], 0.05)
        inv_z = np.where(z_pos_mask, 1.0 / z_safe, 0.0)
        inv_z2 = inv_z * inv_z
        J_pi = np.zeros((n_obs, 2, 3), dtype=np.float64)
        J_pi[:, 0, 0] = fx * inv_z
        J_pi[:, 0, 2] = -fx * xc[:, 0] * inv_z2
        J_pi[:, 1, 1] = fy * inv_z
        J_pi[:, 1, 2] = -fy * xc[:, 1] * inv_z2

        # -[x_c]_x for each observation (M, 3, 3)
        neg_skew = np.zeros((n_obs, 3, 3), dtype=np.float64)
        neg_skew[:, 0, 1] = xc[:, 2]
        neg_skew[:, 0, 2] = -xc[:, 1]
        neg_skew[:, 1, 0] = -xc[:, 2]
        neg_skew[:, 1, 2] = xc[:, 0]
        neg_skew[:, 2, 0] = xc[:, 1]
        neg_skew[:, 2, 1] = -xc[:, 0]

        R_obs = Rs[obs_cam]                                           # (M, 3, 3)
        J_w = np.einsum("mij,mjk->mik", J_pi, neg_skew)               # (M, 2, 3)
        J_pt = np.einsum("mij,mjk->mik", J_pi, R_obs)                 # (M, 2, 3)
        J_cam = np.concatenate((J_w, -J_pt), axis=2)                  # (M, 2, 6)

        # Accumulate U (C,6,6), V (P,3,3), W (P,C,6,3), g_c (C,6), g_p (P,3)
        U = np.zeros((n_cams, 6, 6), dtype=np.float64)
        V = np.zeros((n_pts, 3, 3), dtype=np.float64)
        W = np.zeros((n_pts, n_cams, 6, 3), dtype=np.float64)
        g_c = np.zeros((n_cams, 6), dtype=np.float64)
        g_p = np.zeros((n_pts, 3), dtype=np.float64)

        wJ_cam = w[:, None, None] * J_cam
        wJ_pt = w[:, None, None] * J_pt
        U_m = np.einsum("mki,mkj->mij", wJ_cam, J_cam)                # (M, 6, 6)
        V_m = np.einsum("mki,mkj->mij", wJ_pt, J_pt)                  # (M, 3, 3)
        W_m = np.einsum("mki,mkj->mij", wJ_cam, J_pt)                 # (M, 6, 3)
        gc_m = -np.einsum("mki,mk->mi", wJ_cam, r)                    # (M, 6)
        gp_m = -np.einsum("mki,mk->mi", wJ_pt, r)                     # (M, 3)

        np.add.at(U, obs_cam, U_m)
        np.add.at(V, obs_pt, V_m)
        np.add.at(W, (obs_pt, obs_cam), W_m)
        np.add.at(g_c, obs_cam, gc_m)
        np.add.at(g_p, obs_pt, gp_m)

        # Soft camera priors on non-anchor cameras
        for c in range(n_cams):
            if c == anchor_cam:
                continue
            dw = so3_log(Rs[c] @ R0s[c].T)
            dc = Cs[c] - C0s[c]
            U[c, 0:3, 0:3] += inv_sig_w2 * np.eye(3)
            U[c, 3:6, 3:6] += inv_sig_c2 * np.eye(3)
            g_c[c, 0:3] -= inv_sig_w2 * dw
            g_c[c, 3:6] -= inv_sig_c2 * dc

        if proximal_X is not None and proximal_mu > 0.0:
            V += float(proximal_mu) * np.eye(3)[None, :, :]
            g_p -= float(proximal_mu) * (X - proximal_X)

        # Multiplicative Marquardt damping uses dimensionless lambda (do NOT multiply by max_diag!)
        if it == 0:
            lam = 1e-3

        # Inner Nielsen LM step loop (re-uses Jacobians on reject)
        accepted = False
        for _retry in range(6):
            U_d = U.copy()
            V_d = V.copy()
            for k in range(6):
                U_d[:, k, k] += lam * np.maximum(U_d[:, k, k], 1.0) + 1e-9
            for k in range(3):
                V_d[:, k, k] += lam * np.maximum(V_d[:, k, k], 1.0) + 1e-9

            Vinv = np.linalg.inv(V_d)  # batched (P, 3, 3)
            # Reduced camera Schur complement via BLAS-backed batched matmul (10x faster than unoptimized einsum)
            W_flat = W.reshape(n_pts, 6 * n_cams, 3)
            WVinv_flat = np.matmul(W_flat, Vinv)                                 # (P, 6C, 3)
            S_full = -np.einsum("pik,pjk->ij", WVinv_flat, W_flat, optimize=True)
            for c in range(n_cams):
                sl = slice(6 * c, 6 * c + 6)
                S_full[sl, sl] += U_d[c]
            g_full = g_c.reshape(6 * n_cams) - np.einsum("pik,pk->i", WVinv_flat, g_p, optimize=True)

            S_red = P_gauge.T @ S_full @ P_gauge
            g_red = P_gauge.T @ g_full
            try:
                L = np.linalg.cholesky(0.5 * (S_red + S_red.T))
                y_sol = np.linalg.solve(L, g_red)
                d_red = np.linalg.solve(L.T, y_sol)
            except np.linalg.LinAlgError:
                d_red, *_ = np.linalg.lstsq(S_red, g_red, rcond=None)

            d_cam_full = (P_gauge @ d_red).reshape(n_cams, 6)
            rhs_p = g_p - np.einsum("pcij,ci->pj", W, d_cam_full)
            d_X = np.einsum("pij,pj->pi", Vinv, rhs_p)

            # Proposed state (camera-centric update + exact baseline norm preservation on scale_cam)
            Rs_new = Rs.copy()
            Cs_new = Cs.copy()
            for c in range(n_cams):
                if c == anchor_cam:
                    continue
                Rs_new[c] = so3_exp(d_cam_full[c, 0:3]) @ Rs[c]
                Cs_new[c] = Cs[c] + d_cam_full[c, 3:6]
            if b_norm > 1e-6:
                v_s = Cs_new[scale_cam] - Cs_new[anchor_cam]
                vn = float(np.linalg.norm(v_s))
                if vn > 1e-6:
                    Cs_new[scale_cam] = Cs_new[anchor_cam] + v_s * (b_norm / vn)
            X_new = X + d_X

            # Exact quadratic predicted reduction matching multiplicative Marquardt damping
            D_c = np.zeros((n_cams, 6), dtype=np.float64)
            for k in range(6):
                D_c[:, k] = lam * np.maximum(U[:, k, k], 1.0) + 1e-9
            D_p = np.zeros((n_pts, 3), dtype=np.float64)
            for k in range(3):
                D_p[:, k] = lam * np.maximum(V[:, k, k], 1.0) + 1e-9
            new_cost = _eval_total_cost(Rs_new, Cs_new, X_new, gnc_mu)
            pred_red = 0.5 * (
                float(np.sum(d_cam_full * (g_c + D_c * d_cam_full)))
                + float(np.sum(d_X * (g_p + D_p * d_X)))
            )
            gain = (cur_cost - new_cost) / max(1e-12, abs(pred_red))

            if new_cost < cur_cost:
                rel_drop = (cur_cost - new_cost) / max(1e-12, cur_cost)
                step_norm = float(np.linalg.norm(d_red)) + float(np.linalg.norm(d_X)) / max(1.0, math.sqrt(n_pts))
                Rs, Cs, X = Rs_new, Cs_new, X_new
                cur_cost = new_cost
                lam = max(1e-7, lam * max(1.0 / 3.0, 1.0 - (2.0 * min(gain, 1.0) - 1.0) ** 3))
                nu = 2.0
                accepted = True
                accepted_at_mu += 1
                iters_done = it + 1
                if gnc_mu > 1.0 and rel_drop < 1e-3:
                    accepted_at_mu = 2
                if gnc_mu <= 1.0 and (rel_drop < 1e-6 or step_norm < 1e-8):
                    converged = True
                    term_reason = "rel_cost" if rel_drop < 1e-6 else "step_tol"
                break
            else:
                lam *= nu
                nu *= 2.0

        if converged or (not accepted and gnc_mu <= 1.0 and lam > 1e12):
            if not converged and not accepted:
                converged = True
                term_reason = "damping_limit"
            break

    # Safety guardrail 1: per-camera hard delta bounds (never silently clamp — revert offending camera!)
    warnings: list[dict] = []
    extrinsic_delta: dict[str, dict] = {}
    for c in range(n_cams):
        if c == anchor_cam:
            extrinsic_delta[cameras[c].cam_id] = {"deg": 0.0, "cm": 0.0}
            continue
        ang_deg = math.degrees(float(np.linalg.norm(so3_log(Rs[c] @ R0s[c].T))))
        pos_cm = float(np.linalg.norm(Cs[c] - C0s[c])) * 100.0
        if ang_deg > max_deg or (pos_cm / 100.0) > max_m:
            Rs[c] = R0s[c].copy()
            Cs[c] = C0s[c].copy()
            warnings.append({"code": "EXTRINSIC_DELTA_REJECTED", "cam_id": cameras[c].cam_id, "deg": round(ang_deg, 2), "cm": round(pos_cm, 2)})
            extrinsic_delta[cameras[c].cam_id] = {"deg": 0.0, "cm": 0.0}
        else:
            extrinsic_delta[cameras[c].cam_id] = {"deg": round(ang_deg, 3), "cm": round(pos_cm, 3)}

    # Safety guardrail 2: reject global update if median reprojection genuinely worsened
    r_after, _, _ = _compute_reproj_residuals(Rs, Cs, Ks, X, obs_pt, obs_cam, obs_uv)
    med_after = float(np.median(np.linalg.norm(r_after, axis=1)))
    if med_after > max(med_before * 1.05, med_before + 0.25):
        return list(cameras), X_init.copy(), {
            "converged": False, "termination_reason": "reproj_regressed",
            "iterations": iters_done, "cost_before": round(cost_before, 4), "cost_after": round(cur_cost, 4),
            "anchor_cam": cameras[anchor_cam].cam_id, "scale_cam": cameras[scale_cam].cam_id,
            "extrinsic_delta": {c.cam_id: {"deg": 0.0, "cm": 0.0} for c in cameras},
            "extrinsic_sigma": {}, "warnings": warnings + [{"code": "REPROJECTION_REGRESSED"}],
            "observability_min_eig": 0.0,
        }

    # Undamped (lam = 0) data-only Schur complement for true observability & Bayesian posterior covariance
    P_gauge = _build_gauge_matrix(Cs)
    r_f, xc_f, _z_f = _compute_reproj_residuals(Rs, Cs, Ks, X, obs_pt, obs_cam, obs_uv)
    z_pos_f = xc_f[:, 2] > 0.05
    z_mag_f = np.where(z_pos_f, np.linalg.norm(r_f, axis=1) * inv_sig_arr, 1e6)
    psi_f = np.where(z_pos_f, _irls_weight(z_mag_f, mode=robust_mode, mu=1.0), 0.0)
    w_f = obs_w_base * psi_f
    pt_vis_f = np.bincount(obs_pt, weights=(w_f > 1e-10).astype(np.int64), minlength=n_pts)
    w_f = np.where(pt_vis_f[obs_pt] >= 2, w_f, 0.0)

    fx_f = Ks[obs_cam, 0, 0]
    fy_f = Ks[obs_cam, 1, 1]
    z_sf = np.maximum(xc_f[:, 2], 0.05)
    inv_zf = np.where(z_pos_f, 1.0 / z_sf, 0.0)
    inv_z2f = inv_zf * inv_zf
    J_pi_f = np.zeros((n_obs, 2, 3), dtype=np.float64)
    J_pi_f[:, 0, 0] = fx_f * inv_zf
    J_pi_f[:, 0, 2] = -fx_f * xc_f[:, 0] * inv_z2f
    J_pi_f[:, 1, 1] = fy_f * inv_zf
    J_pi_f[:, 1, 2] = -fy_f * xc_f[:, 1] * inv_z2f
    ns_f = np.zeros((n_obs, 3, 3), dtype=np.float64)
    ns_f[:, 0, 1] = xc_f[:, 2]; ns_f[:, 0, 2] = -xc_f[:, 1]
    ns_f[:, 1, 0] = -xc_f[:, 2]; ns_f[:, 1, 2] = xc_f[:, 0]
    ns_f[:, 2, 0] = xc_f[:, 1]; ns_f[:, 2, 1] = -xc_f[:, 0]
    R_of = Rs[obs_cam]
    Jw_f = np.einsum("mij,mjk->mik", J_pi_f, ns_f)
    Jp_f = np.einsum("mij,mjk->mik", J_pi_f, R_of)
    Jc_f = np.concatenate((Jw_f, -Jp_f), axis=2)

    U_data = np.zeros((n_cams, 6, 6), dtype=np.float64)
    V_data = np.zeros((n_pts, 3, 3), dtype=np.float64)
    W_data = np.zeros((n_pts, n_cams, 6, 3), dtype=np.float64)
    wJc = w_f[:, None, None] * Jc_f
    wJp = w_f[:, None, None] * Jp_f
    np.add.at(U_data, obs_cam, np.einsum("mki,mkj->mij", wJc, Jc_f))
    np.add.at(V_data, obs_pt, np.einsum("mki,mkj->mij", wJp, Jp_f))
    np.add.at(W_data, (obs_pt, obs_cam), np.einsum("mki,mkj->mij", wJc, Jp_f))

    # Only invert observed 3D points (V_data + tiny 1e-12 regularization for zero-obs points)
    V_reg = V_data + 1e-12 * np.eye(3, dtype=np.float64)[None, :, :]
    Vinv_d = np.linalg.inv(V_reg)
    W_df = W_data.reshape(n_pts, 6 * n_cams, 3)
    WV_d = np.matmul(W_df, Vinv_d)
    S_data_full = -np.einsum("pik,pjk->ij", WV_d, W_df, optimize=True)
    for c in range(n_cams):
        sl = slice(6 * c, 6 * c + 6)
        S_data_full[sl, sl] += U_data[c]
    S_data_red = P_gauge.T @ S_data_full @ P_gauge
    S_data_red = 0.5 * (S_data_red + S_data_red.T)

    # Dimensionless unit-normalized observability check (rot scaled by max_rad, trans scaled by max_m)
    max_rad = math.radians(max_deg)
    unit_scales = np.ones(6 * n_cams, dtype=np.float64)
    for c in range(n_cams):
        unit_scales[6 * c:6 * c + 3] = max_rad
        unit_scales[6 * c + 3:6 * c + 6] = max_m
    scale_red = np.abs(P_gauge).T @ unit_scales
    S_norm = (scale_red[:, None] * S_data_red) * scale_red[None, :]
    S_norm = 0.5 * (S_norm + S_norm.T)
    eigs_norm = np.linalg.eigvalsh(S_norm)
    min_eig = float(eigs_norm[0]) if len(eigs_norm) else 0.0
    if min_eig < 1e-2:
        warnings.append({"code": "EXTRINSICS_WEAKLY_OBSERVED", "min_eig": round(min_eig, 6)})

    # Undamped Bayesian posterior covariance: (S_data + U_prior)^-1
    U_prior_full = np.zeros((6 * n_cams, 6 * n_cams), dtype=np.float64)
    for c in range(n_cams):
        if c == anchor_cam:
            continue
        U_prior_full[6 * c:6 * c + 3, 6 * c:6 * c + 3] = inv_sig_w2 * np.eye(3)
        U_prior_full[6 * c + 3:6 * c + 6, 6 * c + 3:6 * c + 6] = inv_sig_c2 * np.eye(3)
    S_post_red = S_data_red + (P_gauge.T @ U_prior_full @ P_gauge)
    S_post_red = 0.5 * (S_post_red + S_post_red.T)
    cov_red = np.linalg.pinv(S_post_red, rcond=1e-9)
    cov_full = P_gauge @ cov_red @ P_gauge.T
    extrinsic_sigma: dict[str, dict] = {}
    for c in range(n_cams):
        if c == anchor_cam:
            extrinsic_sigma[cameras[c].cam_id] = {"deg": 0.0, "cm": 0.0}
            continue
        d_w = np.maximum(0.0, np.diag(cov_full[6 * c:6 * c + 3, 6 * c:6 * c + 3]))
        d_c = np.maximum(0.0, np.diag(cov_full[6 * c + 3:6 * c + 6, 6 * c + 3:6 * c + 6]))
        extrinsic_sigma[cameras[c].cam_id] = {
            "deg": round(math.degrees(math.sqrt(float(np.mean(d_w)))), 4),
            "cm": round(math.sqrt(float(np.mean(d_c))) * 100.0, 4),
        }

    # Re-evaluate comparable cost_before and cost_after at final mu=1.0
    cost_before_cmp = _eval_total_cost(R0s, C0s, X_init, 1.0)
    cost_after_cmp = _eval_total_cost(Rs, Cs, X, 1.0)

    refined_cams = [
        CameraView(cameras[c].cam_id, cameras[c].K, Rs[c], -Rs[c] @ Cs[c], cameras[c].dist)
        for c in range(n_cams)
    ]
    return refined_cams, X, {
        "converged": bool(converged),
        "termination_reason": term_reason,
        "iterations": iters_done,
        "cost_before": round(cost_before_cmp, 4),
        "cost_after": round(cost_after_cmp, 4),
        "anchor_cam": cameras[anchor_cam].cam_id,
        "scale_cam": cameras[scale_cam].cam_id,
        "extrinsic_delta": extrinsic_delta,
        "extrinsic_sigma": extrinsic_sigma,
        "warnings": warnings,
        "observability_min_eig": round(min_eig, 6),
    }


def resect_camera_pnp_lm(
    cam_prior: CameraView,
    X_world: np.ndarray,
    uv_undist: np.ndarray,
    weights: np.ndarray,
    *,
    max_iters: int = 25,
) -> tuple[CameraView | None, float, float]:
    """Leave-one-out camera resection (Hartley-normalized DLT-PnP + MAD-scaled Huber/Tukey LM)."""
    n = len(X_world)
    if n < 6:
        return None, float("inf"), 0.0
    K = cam_prior.K
    fx, fy, cx, cy = float(K[0, 0]), float(K[1, 1]), float(K[0, 2]), float(K[1, 2])
    xn = (uv_undist[:, 0] - cx) / max(1e-9, fx)
    yn = (uv_undist[:, 1] - cy) / max(1e-9, fy)

    # Hartley 3D normalization for numerically conditioned DLT-PnP
    mean_X = np.mean(X_world, axis=0)
    d_mean = float(np.mean(np.linalg.norm(X_world - mean_X[None, :], axis=1)))
    s_3d = math.sqrt(3.0) / max(1e-6, d_mean)
    T_3d = np.eye(4, dtype=np.float64)
    T_3d[:3, :3] = s_3d * np.eye(3)
    T_3d[:3, 3] = -s_3d * mean_X
    Xn = (X_world - mean_X[None, :]) * s_3d

    A = np.zeros((2 * n, 12), dtype=np.float64)
    for i in range(n):
        Xh = np.array((Xn[i, 0], Xn[i, 1], Xn[i, 2], 1.0), dtype=np.float64)
        wi = math.sqrt(max(1e-6, float(weights[i])))
        A[2 * i, 0:4] = wi * Xh
        A[2 * i, 8:12] = -wi * xn[i] * Xh
        A[2 * i + 1, 4:8] = wi * Xh
        A[2 * i + 1, 8:12] = -wi * yn[i] * Xh
    try:
        _, _, vt = np.linalg.svd(A)
    except np.linalg.LinAlgError:
        return None, float("inf"), 0.0
    P_norm = vt[-1].reshape(3, 4)
    P = P_norm @ T_3d
    # Ensure det(P[:, :3]) > 0 by negating P (proper SO(3) orientation) and positive median depth
    if np.linalg.det(P[:, :3]) < 0.0:
        P = -P
    Xc_test = (P[:, :3] @ X_world.T).T + P[:, 3]
    if float(np.median(Xc_test[:, 2])) < 0.0:
        P = -P
    u, s, vh = np.linalg.svd(P[:, :3])
    R = u @ vh
    if np.linalg.det(R) < 0.0:
        u[:, -1] *= -1.0
        R = u @ vh
    scale = float(np.mean(s))
    if scale < 1e-9:
        return None, float("inf"), 0.0
    t = P[:, 3] / scale
    C = -R.T @ t

    def _pnp_cost(R_t: np.ndarray, C_t: np.ndarray, sig_s: float) -> float:
        xc_t = (R_t @ (X_world - C_t[None, :]).T).T
        z_t = np.maximum(xc_t[:, 2], 1e-4)
        pred_t = np.column_stack((fx * xc_t[:, 0] / z_t + cx, fy * xc_t[:, 1] / z_t + cy))
        err_t = np.where(xc_t[:, 2] > 1e-4, np.linalg.norm(pred_t - uv_undist, axis=1), 500.0)
        return float(np.sum(weights * _robust_loss(err_t / max(1.0, sig_s), mode="gnc", mu=4.0)))

    # Polish with MAD-scaled Huber/GNC Nielsen LM with cost accept/reject
    lam = 1e-2
    for it in range(max_iters):
        dx = X_world - C[None, :]
        xc = (R @ dx.T).T
        pos = xc[:, 2] > 1e-4
        z = np.maximum(xc[:, 2], 1e-4)
        pred = np.column_stack((fx * xc[:, 0] / z + cx, fy * xc[:, 1] / z + cy))
        r = pred - uv_undist
        err = np.where(pos, np.linalg.norm(r, axis=1), 500.0)
        sig_s = max(4.0, 1.4826 * float(np.median(err))) if it < 8 else 4.0
        cur_c = _pnp_cost(R, C, sig_s)
        psi = np.where(pos, _irls_weight(err / sig_s, mode="gnc" if it < 12 else "tukey", mu=4.0), 0.0)
        w = weights * psi
        if float(np.sum(w)) < 1e-9:
            break
        inv_z = np.where(pos, 1.0 / z, 0.0)
        inv_z2 = inv_z * inv_z
        J_pi = np.zeros((n, 2, 3), dtype=np.float64)
        J_pi[:, 0, 0] = fx * inv_z
        J_pi[:, 0, 2] = -fx * xc[:, 0] * inv_z2
        J_pi[:, 1, 1] = fy * inv_z
        J_pi[:, 1, 2] = -fy * xc[:, 1] * inv_z2
        ns = np.zeros((n, 3, 3), dtype=np.float64)
        ns[:, 0, 1] = xc[:, 2]; ns[:, 0, 2] = -xc[:, 1]
        ns[:, 1, 0] = -xc[:, 2]; ns[:, 1, 2] = xc[:, 0]
        ns[:, 2, 0] = xc[:, 1]; ns[:, 2, 1] = -xc[:, 0]
        Jw = np.einsum("mij,mjk->mik", J_pi, ns)
        Jc = -np.einsum("mij,jk->mik", J_pi, R)
        J = np.concatenate((Jw, Jc), axis=2)  # (n, 2, 6)
        wJ = w[:, None, None] * J
        H = np.einsum("mki,mkj->ij", wJ, J)
        g = -np.einsum("mki,mk->i", wJ, r)
        accepted = False
        for _ in range(5):
            H_d = H + lam * np.diag(np.maximum(np.diag(H), 1.0)) + 1e-9 * np.eye(6)
            try:
                step = np.linalg.solve(H_d, g)
            except np.linalg.LinAlgError:
                break
            R_n = so3_exp(step[0:3]) @ R
            C_n = C + step[3:6]
            if _pnp_cost(R_n, C_n, sig_s) <= cur_c + 1e-9:
                R, C = R_n, C_n
                lam = max(1e-6, lam * 0.5)
                accepted = True
                break
            lam = min(1e6, lam * 4.0)
        if not accepted or float(np.linalg.norm(step)) < 1e-7:
            break

    dx = X_world - C[None, :]
    xc = (R @ dx.T).T
    z = xc[:, 2]
    valid_z = z > 1e-4
    if not np.any(valid_z):
        return None, float("inf"), 0.0
    pred = np.column_stack((fx * xc[:, 0] / np.maximum(z, 1e-4) + cx, fy * xc[:, 1] / np.maximum(z, 1e-4) + cy))
    errs = np.where(valid_z, np.linalg.norm(pred - uv_undist, axis=1), 1e6)
    med_px = float(np.median(errs))
    inl = float(np.mean(errs < 10.0))
    return CameraView(cam_prior.cam_id, K, R, -R @ C, cam_prior.dist), med_px, inl


def evaluate_camera_quarantine(
    cameras: list[CameraView],
    actor_assignments: dict[str, dict[int, dict[int, Detection2D]]],
    actor_init_3d: dict[str, tuple[np.ndarray, np.ndarray]],
    n_frames: int,
    *,
    sigma_eff_px: float = 4.0,
    window_frames: int = 15,
    allow_repose: bool = True,
) -> tuple[list[CameraView], np.ndarray, np.ndarray, list[dict], list[dict]]:
    """Detect corrupted or misplaced cameras per 15-frame window with leave-one-out resection check.

    Never quarantines a camera if doing so would leave an active actor-frame with < 2 cameras;
    down-weights to 0.1 and emits a warning instead.
    """
    n_cams = len(cameras)
    quarantine = np.zeros((n_cams, n_frames), dtype=bool)
    cam_weights = np.ones(n_cams, dtype=np.float64)
    updated_cams = list(cameras)
    records: list[dict] = []
    warnings: list[dict] = []

    # Precompute per-(cam, frame) whitened residuals z and raw pixel errors
    cam_frame_z: list[list[list[float]]] = [[[] for _ in range(n_frames)] for _ in range(n_cams)]
    cam_frame_px: list[list[list[float]]] = [[[] for _ in range(n_frames)] for _ in range(n_cams)]
    cam_obs_3d: list[tuple[list[np.ndarray], list[np.ndarray], list[float]]] = [([], [], []) for _ in range(n_cams)]

    for aid, frame_map in actor_assignments.items():
        if aid not in actor_init_3d:
            continue
        pts_seq, val_seq = actor_init_3d[aid]
        for f, mem in frame_map.items():
            if f >= n_frames or f >= len(pts_seq):
                continue
            for c, det in mem.items():
                cam = cameras[c]
                for j in range(min(pts_seq.shape[1], len(det.conf))):
                    if not val_seq[f, j] or det.conf[j] < 0.25:
                        continue
                    pred, zc = _project_undistorted_px(cam, pts_seq[f, j])
                    uv_u = np.array((
                        cam.K[0, 0] * det.xy_norm[j, 0] + cam.K[0, 2],
                        cam.K[1, 1] * det.xy_norm[j, 1] + cam.K[1, 2],
                    ), dtype=np.float64)
                    err_px = float(np.linalg.norm(pred - uv_u)) if zc > 1e-4 else 500.0
                    sig = math.hypot(float(det.sigma_px[j]), float(sigma_eff_px))
                    cam_frame_z[c][f].append(err_px / max(0.5, sig))
                    cam_frame_px[c][f].append(err_px)
                    cam_obs_3d[c][0].append(pts_seq[f, j])
                    cam_obs_3d[c][1].append(uv_u)
                    cam_obs_3d[c][2].append(float(det.conf[j]))

    # Global per-camera median z across frames for relative baseline
    cam_med_z = []
    for c in range(n_cams):
        all_z = [v for f_z in cam_frame_z[c] for v in f_z]
        cam_med_z.append(float(np.median(all_z)) if all_z else 0.0)
    pos_meds = [m for m in cam_med_z if m > 0.0]
    global_med_z = float(np.median(pos_meds)) if pos_meds else 1.0
    z_thresh = max(3.0 * global_med_z, 15.0 / max(1.0, float(sigma_eff_px)))

    # Evaluate per-camera 15-frame windows
    for c in range(n_cams):
        bad_windows: list[list[int]] = []
        bad_px_all: list[float] = []
        bad_inl_all: list[float] = []
        for ws in range(0, n_frames, max(1, int(window_frames))):
            we = min(n_frames, ws + int(window_frames))
            wz = [v for f in range(ws, we) for v in cam_frame_z[c][f]]
            wpx = [v for f in range(ws, we) for v in cam_frame_px[c][f]]
            if len(wz) < 6:
                continue
            mz = float(np.median(wz))
            inl = float(np.mean(np.asarray(wz) < 3.0))
            if mz > z_thresh or inl < 0.4:
                bad_windows.append([ws, we - 1])
                bad_px_all.append(float(np.median(wpx)))
                bad_inl_all.append(inl)

        if not bad_windows:
            continue

        # Merge contiguous bad windows
        merged: list[list[int]] = [bad_windows[0]]
        for seg in bad_windows[1:]:
            if seg[0] <= merged[-1][1] + 1:
                merged[-1][1] = seg[1]
            else:
                merged.append(seg)

        # Leave-one-out PnP check ONLY when entire/nearly-entire take is consistently misplaced (>= 90% frames)
        # Sample ONLY frames inside the merged bad windows with uniform stride so pre-bump frames are never mixed!
        total_bad_frames = sum(s[1] - s[0] + 1 for s in merged)
        med_bad_px = float(np.median(bad_px_all))
        reposed = False
        if allow_repose and total_bad_frames >= int(0.85 * n_frames) and len(cam_obs_3d[c][0]) >= 12 and n_cams >= 4:
            bad_frame_list = [f for seg in merged for f in range(seg[0], seg[1] + 1)]
            stride = max(1, len(bad_frame_list) // 16)
            sample_bad_frames = bad_frame_list[::stride]
            pts_loo: list[np.ndarray] = []
            uv_loo: list[np.ndarray] = []
            w_loo: list[float] = []
            other_cams = [cameras[k] for k in range(n_cams) if k != c]
            for f in sample_bad_frames:
                if len(pts_loo) >= 120:
                    break
                for _aid, frame_map in actor_assignments.items():
                    if len(pts_loo) >= 120:
                        break
                    mem = frame_map.get(f)
                    if not mem or c not in mem or len(mem) < 3:
                        continue
                    det_c = mem[c]
                    for j in range(len(det_c.conf)):
                        if det_c.conf[j] < 0.3 or not np.all(np.isfinite(det_c.xy_norm[j])):
                            continue
                        obs = [mem[k].uv[j] if (k in mem and mem[k].conf[j] >= 0.3) else None for k in range(n_cams) if k != c]
                        cfs = [float(mem[k].conf[j]) if k in mem else 0.0 for k in range(n_cams) if k != c]
                        pt, err_o, used_o = triangulate_point_multiview(other_cams, obs, cfs, lm_iters=4)
                        if pt is not None and used_o >= 2 and err_o < 8.0:
                            pts_loo.append(pt)
                            uv_u = np.array((
                                cameras[c].K[0, 0] * det_c.xy_norm[j, 0] + cameras[c].K[0, 2],
                                cameras[c].K[1, 1] * det_c.xy_norm[j, 1] + cameras[c].K[1, 2],
                            ), dtype=np.float64)
                            uv_loo.append(uv_u)
                            w_loo.append(float(det_c.conf[j]))
                            if len(pts_loo) >= 120:
                                break
            if len(pts_loo) >= 12:
                cam_res, med_res, inl_res = resect_camera_pnp_lm(
                    cameras[c], np.stack(pts_loo), np.stack(uv_loo), np.asarray(w_loo),
                )
                if cam_res is not None and med_res < min(8.0, 0.5 * med_bad_px) and inl_res >= 0.7:
                    ang_rep = math.degrees(float(np.linalg.norm(so3_log(cam_res.R @ cameras[c].R.T))))
                    pos_rep = float(np.linalg.norm(cam_res.center_world - cameras[c].center_world))
                    if ang_rep <= 45.0 and pos_rep <= 2.5:
                        updated_cams[c] = cam_res
                        reposed = True
                        records.append({
                            "cam_id": cameras[c].cam_id,
                            "frames": merged,
                            "reason": "REPOSED",
                            "median_reproj_px": round(med_bad_px, 2),
                            "reposed_reproj_px": round(med_res, 2),
                            "inlier_ratio": round(inl_res, 3),
                        })

        if reposed:
            continue

        # Per-frame min-2-views guardrail (counting only valid observations with >= 4 active joints)
        q_frames_ok: list[int] = []
        any_blocked = False
        for seg in merged:
            for f in range(seg[0], seg[1] + 1):
                frame_can_q = True
                for _aid, frame_map in actor_assignments.items():
                    mem = frame_map.get(f)
                    if mem and c in mem:
                        rem_cams = sum(
                            1 for k, dk in mem.items()
                            if k != c and not quarantine[k, f] and int(np.sum(dk.conf >= 0.25)) >= 4
                        )
                        if rem_cams < 2:
                            frame_can_q = False
                            break
                if frame_can_q:
                    quarantine[c, f] = True
                    q_frames_ok.append(f)
                else:
                    any_blocked = True

        if q_frames_ok:
            # Compress contiguous quarantined frames into [[s, e], ...]
            q_segs: list[list[int]] = [[q_frames_ok[0], q_frames_ok[0]]]
            for f in q_frames_ok[1:]:
                if f == q_segs[-1][1] + 1:
                    q_segs[-1][1] = f
                else:
                    q_segs.append([f, f])
            records.append({
                "cam_id": cameras[c].cam_id,
                "frames": q_segs,
                "reason": "CORRUPT",
                "median_reproj_px": round(med_bad_px, 2),
                "inlier_ratio": round(float(np.mean(bad_inl_all)), 3),
            })
        if any_blocked:
            cam_weights[c] = 0.1
            warnings.append({"code": "CAMERA_DOWNWEIGHTED_MIN_VIEWS", "cam_id": cameras[c].cam_id})

    return updated_cams, quarantine, cam_weights, records, warnings


def estimate_camera_sync_offsets(
    cameras: list[CameraView],
    per_cam_uv: np.ndarray,   # (C, F, J, 2)
    per_cam_conf: np.ndarray, # (C, F, J)
    *,
    max_shift: int = 10,
    min_ray_angle_deg: float = 5.0,
) -> tuple[np.ndarray, np.ndarray, dict]:
    """Stage S2: consensus pairwise epipolar lag detector ``delta in [-max_shift, +max_shift]``.

    For each camera pair ``(c, k)``, finds the lag ``d`` minimizing median Sampson epipolar error
    when aligning ``cam_c[f + d]`` to ``cam_k[f]``. Each camera's lag is the median over all
    other cameras ``k != c``, so synced cameras always have consensus lag 0 while a shifted camera
    recovers its exact integer + parabolic subframe lag without touching synced cameras.
    """
    from .association import essential_matrix

    uv = np.asarray(per_cam_uv, dtype=np.float64).copy()
    cf = np.asarray(per_cam_conf, dtype=np.float64).copy()
    n_cams, n_frames, n_joints, _ = uv.shape
    sync_out: dict[str, dict] = {}
    if n_cams < 3 or n_frames < 8:
        return uv, cf, sync_out

    # Precompute undistorted normalized homogeneous rays (C, F, J, 3), validity mask, and focal lengths
    rays = np.ones((n_cams, n_frames, n_joints, 3), dtype=np.float64)
    valid_cf = (cf > 0.25) & np.all(np.isfinite(uv), axis=-1)
    focals = np.zeros(n_cams, dtype=np.float64)
    for c, cam in enumerate(cameras):
        focals[c] = max(1.0, 0.5 * (float(cam.K[0, 0]) + float(cam.K[1, 1])))
        for f in range(n_frames):
            for j in range(n_joints):
                if valid_cf[c, f, j]:
                    xy = undistort_pixel(uv[c, f, j], cam.K, cam.dist)
                    rays[c, f, j, 0] = xy[0]
                    rays[c, f, j, 1] = xy[1]

    max_d = min(int(max_shift), max(1, n_frames // 3))
    lags = list(range(-max_d, max_d + 1))

    # Pairwise lag cost curve: pair_costs[(c, k)][d] = median Sampson px error matching cam_c[f + d] to cam_k[f]
    pair_costs: dict[tuple[int, int], dict[int, float]] = {}
    pair_best_d: dict[tuple[int, int], int] = {}
    for c in range(n_cams):
        for k in range(n_cams):
            if c == k:
                continue
            if float(np.linalg.norm(cameras[c].center_world - cameras[k].center_world)) < 0.05:
                continue
            E_kc = essential_matrix(cameras[k], cameras[c])  # x_c^T E_kc x_k = 0
            f_avg = 0.5 * (focals[c] + focals[k])
            rc = rays[c]  # (F, J, 3)
            rk = rays[k]  # (F, J, 3)
            Ek_rk = np.einsum("ij,fgj->fgi", E_kc, rk)       # (F, J, 3)
            Ekt_rc = np.einsum("ji,fgj->fgi", E_kc, rc)      # (F, J, 3)
            costs_ck: dict[int, float] = {}
            for d in lags:
                f_k_start = max(0, -d)
                f_k_end = min(n_frames, n_frames - d)
                if f_k_end - f_k_start < 4:
                    costs_ck[d] = float("inf")
                    continue
                rc_s = rc[f_k_start + d:f_k_end + d]
                ek_s = Ek_rk[f_k_start:f_k_end]
                ekt_s = Ekt_rc[f_k_start + d:f_k_end + d]
                ok = valid_cf[c, f_k_start + d:f_k_end + d] & valid_cf[k, f_k_start:f_k_end]
                if int(np.sum(ok)) < 8:
                    costs_ck[d] = float("inf")
                    continue
                e = np.sum(rc_s * ek_s, axis=-1)
                denom = np.sqrt(ek_s[:, :, 0] ** 2 + ek_s[:, :, 1] ** 2 + ekt_s[:, :, 0] ** 2 + ekt_s[:, :, 1] ** 2 + 1e-18)
                sd_px = (np.abs(e) / denom) * f_avg
                costs_ck[d] = float(np.median(sd_px[ok]))
            pair_costs[(c, k)] = costs_ck
            best_d_ck = min(costs_ck, key=lambda dd: costs_ck[dd])
            c0_ck = costs_ck.get(0, float("inf"))
            if best_d_ck != 0 and math.isfinite(c0_ck) and c0_ck > 1.5 and costs_ck[best_d_ck] < 0.6 * c0_ck:
                pair_best_d[(c, k)] = best_d_ck
            else:
                pair_best_d[(c, k)] = 0

    # Consensus per-camera lag = median of pairwise lags across all other cameras k != c
    for c in range(n_cams):
        others = [k for k in range(n_cams) if (c, k) in pair_best_d]
        if len(others) < 2:
            continue
        other_lags = [pair_best_d[(c, k)] for k in others]
        # Require majority agreement on non-zero lag (prevents 3-cam 1-vs-1 mean bias)
        nz_lags = [d for d in other_lags if d != 0]
        if len(nz_lags) <= len(other_lags) // 2:
            continue
        med_d = int(round(float(np.median(nz_lags))))
        if med_d == 0:
            continue
        agg_costs = {
            d: float(np.median([pair_costs[(c, k)][d] for k in others if math.isfinite(pair_costs[(c, k)][d])]))
            for d in lags
            if any(math.isfinite(pair_costs[(c, k)][d]) for k in others)
        }
        c0 = agg_costs.get(0, float("inf"))
        cb = agg_costs.get(med_d, float("inf"))
        if not (math.isfinite(c0) and c0 > 1.5 and cb < 0.6 * c0):
            continue
        # Parabolic subframe fit on squared costs (exact minimum for V-shaped |e| curves!)
        sub = float(med_d)
        if (med_d - 1) in agg_costs and (med_d + 1) in agg_costs:
            ym, y0, yp = agg_costs[med_d - 1] ** 2, agg_costs[med_d] ** 2, agg_costs[med_d + 1] ** 2
            denom = ym - 2.0 * y0 + yp
            if math.isfinite(denom) and denom > 1e-9:
                sub = float(med_d) + max(-0.5, min(0.5, 0.5 * (ym - yp) / denom))
        # Validity-aware resampling: ONLY interpolate when BOTH bracketing frames are valid (never blend 0-conf/NaN!)
        src_idx = np.arange(n_frames, dtype=np.float64) + sub
        lo = np.floor(src_idx).astype(np.int64)
        hi = np.ceil(src_idx).astype(np.int64)
        alpha = src_idx - lo
        in_bounds = (lo >= 0) & (hi < n_frames)
        lo_c = np.clip(lo, 0, n_frames - 1)
        hi_c = np.clip(hi, 0, n_frames - 1)
        new_uv = np.zeros_like(uv[c])
        new_cf = np.zeros_like(cf[c])
        for j in range(n_joints):
            v_lo = valid_cf[c, lo_c, j]
            v_hi = valid_cf[c, hi_c, j]
            both_v = in_bounds & v_lo & v_hi
            exact_lo = in_bounds & v_lo & (alpha < 1e-6)
            exact_hi = in_bounds & v_hi & ((1.0 - alpha) < 1e-6)
            use_m = both_v | exact_lo | exact_hi
            for ax in range(2):
                val_interp = (1.0 - alpha) * uv[c, lo_c, j, ax] + alpha * uv[c, hi_c, j, ax]
                val_interp = np.where(exact_lo, uv[c, lo_c, j, ax], np.where(exact_hi, uv[c, hi_c, j, ax], val_interp))
                new_uv[:, j, ax] = np.where(use_m, val_interp, 0.0)
            c_min = np.minimum(cf[c, lo_c, j], cf[c, hi_c, j])
            c_val = np.where(exact_lo, cf[c, lo_c, j], np.where(exact_hi, cf[c, hi_c, j], c_min))
            new_cf[:, j] = np.where(use_m, c_val, 0.0)
        uv[c] = new_uv
        cf[c] = new_cf
        sync_out[cameras[c].cam_id] = {
            "frames": int(med_d),
            "subframe": round(sub, 3),
            "confidence": round(max(0.0, min(1.0, 1.0 - cb / c0)), 3),
        }

    return uv, cf, sync_out
