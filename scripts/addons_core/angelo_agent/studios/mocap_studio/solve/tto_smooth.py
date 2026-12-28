# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stage S7: sigma-weighted anisotropic triangulation, block-pentadiagonal smoothing & soft bone TTO.

Pure float64 NumPy implementation (zero scipy):
- Per-frame robust triangulation producing 3D points ``X_hat`` and full 3x3 anisotropic information
  matrices ``Lambda_fj = sum_c J_pt^T W J_pt`` (smoothing naturally acts along weakly constrained depth).
- Exact batched block-pentadiagonal 3x3 LDL^T solver for 2nd-order minimum-acceleration smoothing
  ``sum (X_f - X_hat_f)^T Lambda_f (X_f - X_hat_f) + sum lambda_f ||X_{f-1} - 2 X_f + X_{f+1}||^2``.
- Physical frame-rate-invariant ``sigma_a`` per joint group (Tight x2, Balanced x1, Smooth x0.5),
  Tukey data anti-pop (removes isolated spikes cleanly), and non-redescending Huber k=3 on
  acceleration (preserves >= 90% velocity on fast 8 m/s punches/kicks).
- Natural cubic spline gap fill for gaps <= 0.5 s; gaps > 1.0 s marked NaN/untracked (never hallucinated).
- Proximal soft constant bone-length Gauss-Newton step (sigma_L = 1 cm).
"""

from __future__ import annotations

import math

import numpy as np

from .association import Detection2D
from .triangulate import CameraView, _project_undistorted_px, enforce_constant_bone_lengths, triangulate_point_multiview

SMOOTHING_PRESETS = {
    "tight": 2.0,
    "balanced": 1.0,
    "smooth": 0.5,
}

# MediaPipe 33-landmark joint-group physical acceleration limits sigma_a (m/s^2)
_MP33_SIGMA_A: dict[int, float] = {
    # Head / face
    0: 25.0, 1: 25.0, 2: 25.0, 3: 25.0, 4: 25.0, 5: 25.0, 6: 25.0, 7: 25.0, 8: 25.0, 9: 25.0, 10: 25.0,
    # Shoulders
    11: 25.0, 12: 25.0,
    # Elbows
    13: 50.0, 14: 50.0,
    # Wrists
    15: 120.0, 16: 120.0,
    # Hands / finger tips
    17: 150.0, 18: 150.0, 19: 150.0, 20: 150.0, 21: 150.0, 22: 150.0,
    # Hips
    23: 20.0, 24: 20.0,
    # Knees
    25: 50.0, 26: 50.0,
    # Ankles
    27: 120.0, 28: 120.0,
    # Heels / foot tips
    29: 150.0, 30: 150.0, 31: 150.0, 32: 150.0,
}


def default_joint_sigma_a(n_joints: int, preset: str = "balanced") -> np.ndarray:
    """Return per-joint physical acceleration scale ``sigma_a`` in m/s^2 for ``n_joints``."""
    scale = SMOOTHING_PRESETS.get(str(preset or "balanced").lower(), 1.0)
    if n_joints == 33:
        base = np.array([_MP33_SIGMA_A.get(j, 40.0) for j in range(33)], dtype=np.float64)
    else:
        base = np.full(n_joints, 40.0, dtype=np.float64)
    return base * float(scale)


def _tukey_w(d: np.ndarray, c: float = 4.685) -> np.ndarray:
    c2 = float(c) ** 2
    d2 = d * d
    inside = d2 < c2
    out = np.zeros_like(d2)
    t = 1.0 - d2[inside] / c2
    out[inside] = t * t
    return out


def _huber_w(d: np.ndarray, k: float = 3.0) -> np.ndarray:
    a = np.abs(d)
    return np.where(a <= float(k), 1.0, float(k) / np.maximum(a, 1e-12))


def solve_block_pentadiagonal_3x3(
    diag: np.ndarray,   # (B, F, 3, 3) symmetric diagonal blocks A_{f,f}
    sub1: np.ndarray,   # (B, F-1, 3, 3) 1st subdiagonal blocks A_{f+1,f}
    sub2: np.ndarray,   # (B, F-2, 3, 3) 2nd subdiagonal blocks A_{f+2,f}
    rhs: np.ndarray,    # (B, F, 3) right-hand side vectors
) -> np.ndarray:
    """Exact batched O(F) symmetric block-pentadiagonal 3x3 LDL^T linear solver.

    Solves ``A x = rhs`` simultaneously across ``B`` independent trajectories of length ``F``.
    """
    B, F, _, _ = diag.shape
    if F == 0:
        return np.zeros((B, 0, 3), dtype=np.float64)
    if F == 1:
        try:
            return np.linalg.solve(diag[:, 0] + 1e-12 * np.eye(3, dtype=np.float64)[None], rhs[:, 0, :, None])[:, None, :, 0]
        except np.linalg.LinAlgError:
            out1 = np.zeros((B, 1, 3), dtype=np.float64)
            for b in range(B):
                out1[b, 0] = np.linalg.lstsq(diag[b, 0], rhs[b, 0], rcond=None)[0]
            return out1

    D = np.empty((B, F, 3, 3), dtype=np.float64)
    Dinv = np.empty((B, F, 3, 3), dtype=np.float64)
    L1 = np.zeros((B, max(0, F - 1), 3, 3), dtype=np.float64)  # L_{f+1, f} stored at index f
    L2 = np.zeros((B, max(0, F - 2), 3, 3), dtype=np.float64)  # L_{f+2, f} stored at index f
    eye3 = np.eye(3, dtype=np.float64)[None, :, :]

    for f in range(F):
        if f >= 2:
            L2[:, f - 2] = sub2[:, f - 2] @ Dinv[:, f - 2]
        if f >= 1:
            s1 = sub1[:, f - 1]
            if f >= 2:
                # L_{f, f-2} D_{f-2} L_{f-1, f-2}^T
                s1 = s1 - (L2[:, f - 2] @ D[:, f - 2] @ np.swapaxes(L1[:, f - 2], -1, -2))
            L1[:, f - 1] = s1 @ Dinv[:, f - 1]

        df = diag[:, f].copy()
        if f >= 2:
            df = df - (L2[:, f - 2] @ D[:, f - 2] @ np.swapaxes(L2[:, f - 2], -1, -2))
        if f >= 1:
            df = df - (L1[:, f - 1] @ D[:, f - 1] @ np.swapaxes(L1[:, f - 1], -1, -2))
        # Symmetrize & tiny floor for numerical SPD safety
        df = 0.5 * (df + np.swapaxes(df, -1, -2))
        D[:, f] = df
        try:
            Dinv[:, f] = np.linalg.inv(df)
        except np.linalg.LinAlgError:
            Dinv[:, f] = np.linalg.inv(df + 1e-8 * eye3)

    # Forward solve L y = rhs
    y = np.empty((B, F, 3), dtype=np.float64)
    for f in range(F):
        yf = rhs[:, f].copy()
        if f >= 1:
            yf -= np.einsum("bij,bj->bi", L1[:, f - 1], y[:, f - 1])
        if f >= 2:
            yf -= np.einsum("bij,bj->bi", L2[:, f - 2], y[:, f - 2])
        y[:, f] = yf

    # Diagonal solve D z = y
    z = np.einsum("bfij,bfj->bfi", Dinv, y)

    # Backward solve L^T x = z
    x = np.empty((B, F, 3), dtype=np.float64)
    for f in range(F - 1, -1, -1):
        xf = z[:, f].copy()
        if f + 1 < F:
            xf -= np.einsum("bji,bj->bi", L1[:, f], x[:, f + 1])
        if f + 2 < F:
            xf -= np.einsum("bji,bj->bi", L2[:, f], x[:, f + 2])
        x[:, f] = xf

    return x


def smooth_trajectory_block_pentadiagonal(
    X_hat: np.ndarray,       # (F, J, 3) measured 3D positions (may contain NaN where valid=False)
    Lambda: np.ndarray,      # (F, J, 3, 3) per-frame anisotropic 3x3 information matrices (0 where missing)
    valid: np.ndarray,       # (F, J) bool
    *,
    fps: float = 30.0,
    sigma_a: np.ndarray | float | None = None,
    preset: str = "balanced",
    irls_iters: int = 4,
    tukey_c: float = 4.685,
    huber_k: float = 3.0,
    max_interp_gap_s: float = 0.5,
    max_hold_gap_s: float = 1.0,
) -> tuple[np.ndarray, np.ndarray, dict]:
    """Smooth ``(F, J, 3)`` 3D joint trajectories with exact O(F) block-pentadiagonal LDL^T + IRLS.

    Properties:
    - Exact linear motion ``X_f = X_0 + v f`` lies in the null space of ``D_2`` -> returned unchanged (< 1e-9).
    - Missing interior frame in linear motion is reconstructed identically by the minimum-acceleration curve.
    - Isolated single-frame outlier spikes receive zero Tukey data weight and are filled cleanly.
    - Fast ballistic limbs (e.g. 8 m/s punch) use Huber k=3 acceleration weighting so peak velocity stays >= 90%.
    """
    pts = np.asarray(X_hat, dtype=np.float64)
    lam_in = np.asarray(Lambda, dtype=np.float64)
    val_in = np.asarray(valid, dtype=bool)
    F, J, _ = pts.shape
    if F == 0 or J == 0:
        return pts.copy(), val_in.copy(), {"frames_interpolated": 0, "max_gap_frames": 0, "spikes_rejected": 0}

    dt = 1.0 / max(1.0, float(fps))
    dt2 = dt * dt
    if sigma_a is None:
        sig_a = default_joint_sigma_a(J, preset=preset)
    elif np.ndim(sigma_a) == 0:
        sig_a = np.full(J, float(sigma_a) * SMOOTHING_PRESETS.get(str(preset).lower(), 1.0), dtype=np.float64)
    else:
        sig_a = np.asarray(sigma_a, dtype=np.float64)

    # Frame-rate-invariant base acceleration weight: lambda_base = 1 / (sigma_a * dt^2)^2
    lam_base = 1.0 / np.maximum(1e-12, (sig_a * dt2) ** 2)  # (J,)

    # Sanitize measured positions (replace NaN with 0 since Lambda=0 there)
    X_meas = np.where(val_in[:, :, None] & np.all(np.isfinite(pts), axis=-1, keepdims=True), pts, 0.0)
    Lam_clean = np.where(val_in[:, :, None, None], lam_in, 0.0)

    # Track gap lengths & leading/trailing margins per joint (never extrapolate boundaries or couple across long gaps!)
    max_interp_f = max(1, int(round(float(max_interp_gap_s) * float(fps))))
    max_hold_f = max(max_interp_f, int(round(float(max_hold_gap_s) * float(fps))))
    long_gap_mask = np.zeros((F, J), dtype=bool)
    margin_mask = np.zeros((F, J), dtype=bool)
    interp_mask = np.zeros((F, J), dtype=bool)
    max_gap_seen = 0
    for j in range(J):
        f = 0
        while f < F:
            if val_in[f, j]:
                f += 1
                continue
            s = f
            while f < F and not val_in[f, j]:
                f += 1
            e = f - 1
            span = e - s + 1
            if span > max_gap_seen:
                max_gap_seen = span
            if s == 0 or e == F - 1:
                margin_mask[s:e + 1, j] = True
                if span > max_interp_f:
                    long_gap_mask[s:e + 1, j] = True
            elif span > max_hold_f:
                long_gap_mask[s:e + 1, j] = True
            else:
                interp_mask[s:e + 1, j] = True

    # Mask acceleration couplings touching long gaps or boundary margins so segments never pull across gaps!
    decouple_FJ = long_gap_mask | margin_mask
    acc_allow = np.ones((J, max(0, F - 2)), dtype=bool)
    if F >= 3:
        dec_JF = decouple_FJ.T
        acc_allow = ~(dec_JF[:, 0:F - 2] | dec_JF[:, 1:F - 1] | dec_JF[:, 2:F])

    eye3 = np.eye(3, dtype=np.float64)
    Xm_JF = np.transpose(X_meas, (1, 0, 2))               # (J, F, 3)
    Lm_JF = np.transpose(Lam_clean, (1, 0, 2, 3))         # (J, F, 3, 3)
    val_JF = val_in.T                                     # (J, F)

    # Initialization pass: detect obvious isolated single-frame outlier spikes without false-positiving fast reversals
    w_data = np.ones((J, F), dtype=np.float64)
    spikes_rejected = 0
    if F >= 3:
        for j in range(J):
            for f in range(1, F - 1):
                if val_JF[j, f] and val_JF[j, f - 1] and val_JF[j, f + 1]:
                    mid = 0.5 * (Xm_JF[j, f - 1] + Xm_JF[j, f + 1])
                    dev = Xm_JF[j, f] - mid
                    acc_scale = max(0.025, float(sig_a[j]) * dt2)
                    if float(np.linalg.norm(dev)) > 6.0 * acc_scale:
                        step_nb = float(np.linalg.norm(Xm_JF[j, f + 1] - Xm_JF[j, f - 1]))
                        if float(np.linalg.norm(dev)) > max(0.14, 1.8 * step_nb):
                            w_data[j, f] = 0.0

    w_acc = np.where(acc_allow, 1.0, 0.0)
    X_cur = Xm_JF.copy()

    n_rounds = max(1, int(irls_iters)) if F >= 3 else 1
    for it in range(n_rounds):
        diag = np.zeros((J, F, 3, 3), dtype=np.float64)
        sub1 = np.zeros((J, max(0, F - 1), 3, 3), dtype=np.float64)
        sub2 = np.zeros((J, max(0, F - 2), 3, 3), dtype=np.float64)
        rhs = np.zeros((J, F, 3), dtype=np.float64)

        Lam_eff = Lm_JF * w_data[:, :, None, None]
        diag += Lam_eff + 1e-12 * eye3[None, None, :, :]
        rhs += np.einsum("jfik,jfk->jfi", Lam_eff, Xm_JF)

        if F >= 3:
            lam_t = lam_base[:, None] * np.where(acc_allow, w_acc, 0.0)
            lam_mat = lam_t[:, :, None, None] * eye3[None, None, :, :]
            diag[:, 0:F - 2] += lam_mat
            diag[:, 1:F - 1] += 4.0 * lam_mat
            diag[:, 2:F] += lam_mat
            sub1[:, 0:F - 2] -= 2.0 * lam_mat
            sub1[:, 1:F - 1] -= 2.0 * lam_mat
            sub2[:, 0:F - 2] += lam_mat

        X_cur = solve_block_pentadiagonal_3x3(diag, sub1, sub2, rhs)

        if F >= 3 and it + 1 < n_rounds:
            diff = Xm_JF - X_cur
            d2 = np.einsum("jfi,jfik,jfk->jf", diff, Lm_JF, diff)
            d_mag = np.sqrt(np.maximum(0.0, d2))
            w_new = np.where(val_JF, _tukey_w(d_mag, c=tukey_c), 1.0)
            w_data = np.minimum(w_new, np.where(d_mag > tukey_c, 0.0, 1.0))

            acc_vec = X_cur[:, 0:F - 2] - 2.0 * X_cur[:, 1:F - 1] + X_cur[:, 2:F]
            acc_norm = np.linalg.norm(acc_vec, axis=-1)
            acc_z = acc_norm / np.maximum(1e-9, (sig_a[:, None] * dt2))
            w_acc = np.where(acc_allow, _huber_w(acc_z, k=huber_k), 0.0)

    spikes_rejected = int(np.sum(val_JF & (w_data < 0.05)))

    X_out = np.transpose(X_cur, (1, 0, 2))
    val_out = np.ones((F, J), dtype=bool)
    # Joints with 0 observations stay invalid; joints with exactly 1 observation keep only that frame (never solve toward 0)
    obs_cnt_j = np.sum(val_in, axis=0)
    for j in range(J):
        if obs_cnt_j[j] == 0:
            val_out[:, j] = False
            X_out[:, j, :] = np.nan
        elif obs_cnt_j[j] == 1:
            val_out[:, j] = val_in[:, j]
            X_out[:, j, :] = np.where(val_in[:, j, None], X_meas[:, j, :], np.nan)
        else:
            # Hold short leading/trailing boundary margins to nearest valid boundary value (never extrapolate!)
            valid_fs = np.flatnonzero(val_in[:, j])
            f_first, f_last = int(valid_fs[0]), int(valid_fs[-1])
            if f_first > 0:
                if f_first <= max_interp_f:
                    X_out[:f_first, j, :] = X_out[f_first, j, :]
                    interp_mask[:f_first, j] = True
                else:
                    long_gap_mask[:f_first, j] = True
            if f_last < F - 1:
                tail_len = (F - 1) - f_last
                if tail_len <= max_interp_f:
                    X_out[f_last + 1:, j, :] = X_out[f_last, j, :]
                    interp_mask[f_last + 1:, j] = True
                else:
                    long_gap_mask[f_last + 1:, j] = True

    val_out[long_gap_mask] = False
    X_out[long_gap_mask] = np.nan
    final_interp = interp_mask & val_out

    return X_out, val_out, {
        "frames_interpolated": int(np.sum(final_interp)),
        "max_gap_frames": int(max_gap_seen),
        "spikes_rejected": spikes_rejected,
        "interpolated_mask": final_interp,
    }


def triangulate_frame_vectorized(
    cameras: list[CameraView],
    members: dict[int, Detection2D],
    n_joints: int,
    *,
    sigma_calib_px: float = 2.0,
    min_ray_angle_deg: float = 5.0,
    cam_weights: np.ndarray | None = None,
    tukey_c: float = 4.685,
    gn_iters: int = 4,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Fast pure-NumPy vectorized all-pairs midpoint + batched Tukey GN triangulation for one frame.

    Returns ``(X_J_3, Lambda_J_3_3, valid_J, per_cam_med_z_C)`` with zero per-joint SVDs.
    """
    cam_ids = sorted(members.keys())
    n_c = len(cam_ids)
    X_out = np.full((n_joints, 3), np.nan, dtype=np.float64)
    Lam_out = np.zeros((n_joints, 3, 3), dtype=np.float64)
    val_out = np.zeros(n_joints, dtype=bool)
    cam_med_z = np.full(len(cameras), np.nan, dtype=np.float64)
    if n_c < 2 or n_joints == 0:
        return X_out, Lam_out, val_out, cam_med_z

    Rs = np.stack([cameras[c].R for c in cam_ids], axis=0)            # (n_c, 3, 3)
    Cs = np.stack([cameras[c].center_world for c in cam_ids], axis=0) # (n_c, 3)
    ts = np.stack([cameras[c].t for c in cam_ids], axis=0)            # (n_c, 3)
    fxs = np.array([float(cameras[c].K[0, 0]) for c in cam_ids], dtype=np.float64)
    fys = np.array([float(cameras[c].K[1, 1]) for c in cam_ids], dtype=np.float64)
    cxs = np.array([float(cameras[c].K[0, 2]) for c in cam_ids], dtype=np.float64)
    cys = np.array([float(cameras[c].K[1, 2]) for c in cam_ids], dtype=np.float64)

    xy = np.zeros((n_c, n_joints, 2), dtype=np.float64)
    uv_u = np.zeros((n_c, n_joints, 2), dtype=np.float64)
    conf = np.zeros((n_c, n_joints), dtype=np.float64)
    sig_eff = np.full((n_c, n_joints), max(0.5, float(sigma_calib_px)), dtype=np.float64)

    for ci_l, c in enumerate(cam_ids):
        det = members[c]
        nj = min(n_joints, len(det.conf))
        cw = 1.0 if cam_weights is None else float(cam_weights[c])
        xy[ci_l, :nj] = det.xy_norm[:nj]
        uv_u[ci_l, :nj, 0] = fxs[ci_l] * det.xy_norm[:nj, 0] + cxs[ci_l]
        uv_u[ci_l, :nj, 1] = fys[ci_l] * det.xy_norm[:nj, 1] + cys[ci_l]
        ok_j = (det.conf[:nj] >= 0.25) & np.all(np.isfinite(det.xy_norm[:nj]), axis=1)
        conf[ci_l, :nj] = np.where(ok_j, det.conf[:nj] * cw, 0.0)
        sig_eff[ci_l, :nj] = np.hypot(det.sigma_px[:nj], float(sigma_calib_px))

    obs_mask = conf > 0.0  # (n_c, J)
    obs_cnt = np.sum(obs_mask, axis=0)
    if not np.any(obs_cnt >= 2):
        return X_out, Lam_out, val_out, cam_med_z

    # Unit world rays: d_cj = R_c^T @ [x, y, 1] / norm -> (n_c, J, 3)
    rays_c = np.concatenate((xy, np.ones((n_c, n_joints, 1), dtype=np.float64)), axis=-1)
    rays_w = np.einsum("ckm,cjk->cjm", Rs, rays_c)
    rays_w = rays_w / np.maximum(1e-12, np.linalg.norm(rays_w, axis=-1, keepdims=True))

    # Vectorized all-pairs closed-form two-ray midpoint intersection + robust scoring across all views
    sin_min = math.sin(math.radians(float(min_ray_angle_deg)))
    pairs = [(a, b) for a in range(n_c) for b in range(a + 1, n_c)]
    best_cost = np.full(n_joints, float("inf"), dtype=np.float64)
    best_X = np.full((n_joints, 3), np.nan, dtype=np.float64)
    best_ok = np.zeros(n_joints, dtype=bool)
    w_base = np.where(obs_mask, conf / (sig_eff * sig_eff + 1e-6), 0.0)  # (n_c, J)

    for a, b in pairs:
        pair_ok = obs_mask[a] & obs_mask[b]
        if not np.any(pair_ok):
            continue
        u = rays_w[a]                            # (J, 3)
        v = rays_w[b]                            # (J, 3)
        w0 = (Cs[a] - Cs[b])[None, :]            # (1, 3)
        b0 = np.sum(u * v, axis=-1)              # (J,)
        denom = 1.0 - b0 * b0
        sin_ang = np.sqrt(np.maximum(0.0, denom))
        d = np.sum(u * w0, axis=-1)
        e = np.sum(v * w0, axis=-1)
        safe_den = np.where(denom > 1e-10, denom, 1.0)
        sa = (b0 * e - d) / safe_den
        sb = (e - b0 * d) / safe_den
        cand_ok = pair_ok & (sin_ang >= sin_min) & (sa > 0.05) & (sb > 0.05) & (sa < 200.0) & (sb < 200.0)
        if not np.any(cand_ok):
            continue
        X_ab = 0.5 * ((Cs[a][None, :] + sa[:, None] * u) + (Cs[b][None, :] + sb[:, None] * v))  # (J, 3)
        # Project candidate into ALL n_c views at once: (n_c, J, 3)
        xc_all = np.einsum("cim,jm->cji", Rs, X_ab) + ts[:, None, :]
        z_all = xc_all[:, :, 2]
        z_safe = np.maximum(z_all, 1e-4)
        pu = fxs[:, None] * (xc_all[:, :, 0] / z_safe) + cxs[:, None]
        pv = fys[:, None] * (xc_all[:, :, 1] / z_safe) + cys[:, None]
        err_px = np.hypot(pu - uv_u[:, :, 0], pv - uv_u[:, :, 1])
        # Truncated robust score (Huber/capped at 3*sigma) so a single corrupted camera never ruins a good pair
        z_norm = np.where(z_all > 1e-4, err_px / np.maximum(0.5, sig_eff), 20.0)
        rho = np.minimum(z_norm * z_norm, 9.0)
        score = np.sum(np.where(obs_mask, conf * rho, 0.0), axis=0) / np.maximum(1e-6, np.sum(np.where(obs_mask, conf, 0.0), axis=0))
        # Also penalize if candidate fails positive depth in the generating pair
        pair_pos = (z_all[a] > 1e-4) & (z_all[b] > 1e-4)
        improve = cand_ok & pair_pos & (score < best_cost)
        if np.any(improve):
            best_cost[improve] = score[improve]
            best_X[improve] = X_ab[improve]
            best_ok[improve] = True

    if not np.any(best_ok):
        return X_out, Lam_out, val_out, cam_med_z

    # Vectorized batched (J_ok, 3, 3) sigma-weighted Tukey Gauss-Newton polish
    ok_idx = np.flatnonzero(best_ok)
    x = best_X[ok_idx].copy()          # (K, 3)
    obs_k = obs_mask[:, ok_idx]        # (n_c, K)
    uv_k = uv_u[:, ok_idx, :]          # (n_c, K, 2)
    sig_k = sig_eff[:, ok_idx]         # (n_c, K)
    wb_k = w_base[:, ok_idx]           # (n_c, K)
    K_pts = len(ok_idx)
    H_final = np.zeros((K_pts, 3, 3), dtype=np.float64)
    eye3 = np.eye(3, dtype=np.float64)[None, :, :]
    c2 = float(tukey_c) ** 2

    for _it in range(max(1, int(gn_iters))):
        xc = np.einsum("cim,km->cki", Rs, x) + ts[:, None, :]   # (n_c, K, 3)
        z = xc[:, :, 2]
        pos = obs_k & (z > 1e-4)
        z_s = np.maximum(z, 1e-4)
        inv_z = 1.0 / z_s
        inv_z2 = inv_z * inv_z
        ru = fxs[:, None] * (xc[:, :, 0] * inv_z) + cxs[:, None] - uv_k[:, :, 0]
        rv = fys[:, None] * (xc[:, :, 1] * inv_z) + cys[:, None] - uv_k[:, :, 1]
        z2 = (ru * ru + rv * rv) / np.maximum(0.25, sig_k * sig_k)
        inside = pos & (z2 < c2)
        t_tuk = np.where(inside, 1.0 - z2 / c2, 0.0)
        psi = t_tuk * t_tuk
        w = np.where(inside, wb_k * psi, 0.0)  # (n_c, K)

        # Fallback to Huber if Tukey dropped a joint below 2 views
        inl_cnt = np.sum(w > 0.0, axis=0)      # (K,)
        low_inl = inl_cnt < 2
        if np.any(low_inl):
            z_mag = np.sqrt(np.maximum(0.0, z2[:, low_inl]))
            psi_h = np.where(z_mag <= 3.0, 1.0, 3.0 / np.maximum(z_mag, 1e-6))
            w[:, low_inl] = np.where(pos[:, low_inl], wb_k[:, low_inl] * psi_h, 0.0)

        # J_pt = J_pi @ R_c: row 0 = fx/z * R_0 - fx*xc0/z^2 * R_2, row 1 = fy/z * R_1 - fy*xc1/z^2 * R_2
        j0 = (fxs[:, None, None] * inv_z[:, :, None]) * Rs[:, None, 0, :] - (fxs[:, None, None] * xc[:, :, 0:1] * inv_z2[:, :, None]) * Rs[:, None, 2, :]
        j1 = (fys[:, None, None] * inv_z[:, :, None]) * Rs[:, None, 1, :] - (fys[:, None, None] * xc[:, :, 1:2] * inv_z2[:, :, None]) * Rs[:, None, 2, :]

        # H_k = sum_c w_{ck} (j0^T j0 + j1^T j1), g_k = -sum_c w_{ck} (ru * j0 + rv * j1)
        H = np.einsum("ck,cki,ckj->kij", w, j0, j0) + np.einsum("ck,cki,ckj->kij", w, j1, j1)
        g = -(np.einsum("ck,ck,cki->ki", w, ru, j0) + np.einsum("ck,ck,cki->ki", w, rv, j1))
        has_obs = np.sum(w > 0.0, axis=0) >= 2
        H_final = np.where(has_obs[:, None, None], H, H_final)
        try:
            step = np.linalg.solve(H + 1e-6 * eye3, g[:, :, None])[:, :, 0]
        except np.linalg.LinAlgError:
            break
        step = np.where(has_obs[:, None], step, 0.0)
        # Cap huge single-iteration jumps for stability
        sn = np.linalg.norm(step, axis=-1, keepdims=True)
        step = np.where(sn > 1.0, step / np.maximum(sn, 1e-9), step)
        # Backtracking cost check per joint: accept x + step only when positive depth holds and cost improves
        x_cand = x + step
        xc_c = np.einsum("cim,km->cki", Rs, x_cand) + ts[:, None, :]
        pos_c = obs_k & (xc_c[:, :, 2] > 1e-4)
        z_cs = np.maximum(xc_c[:, :, 2], 1e-4)
        ru_c = fxs[:, None] * (xc_c[:, :, 0] / z_cs) + cxs[:, None] - uv_k[:, :, 0]
        rv_c = fys[:, None] * (xc_c[:, :, 1] / z_cs) + cys[:, None] - uv_k[:, :, 1]
        z2_c = (ru_c * ru_c + rv_c * rv_c) / np.maximum(0.25, sig_k * sig_k)
        cost_old = np.sum(np.where(pos, np.minimum(z2, c2), c2), axis=0)
        cost_new = np.sum(np.where(pos_c, np.minimum(z2_c, c2), c2), axis=0)
        accept = (np.sum(pos_c, axis=0) >= 2) & (cost_new <= cost_old + 1e-9)
        x = np.where(accept[:, None], x_cand, x)
        if float(np.max(np.where(accept, sn[:, 0], 0.0))) < 1e-6:
            break

    # Compute final per-camera median whitened residual z & require >= 2 positive-depth views before marking valid
    xc_f = np.einsum("cim,km->cki", Rs, x) + ts[:, None, :]
    z_f = xc_f[:, :, 2]
    z_fs = np.maximum(z_f, 1e-4)
    ru_f = fxs[:, None] * (xc_f[:, :, 0] / z_fs) + cxs[:, None] - uv_k[:, :, 0]
    rv_f = fys[:, None] * (xc_f[:, :, 1] / z_fs) + cys[:, None] - uv_k[:, :, 1]
    z_err = np.where(z_f > 1e-4, np.hypot(ru_f, rv_f) / np.maximum(0.5, sig_k), 50.0)
    for ci_l, c in enumerate(cam_ids):
        vals = z_err[ci_l, obs_k[ci_l]]
        if len(vals) > 0:
            cam_med_z[c] = float(np.median(vals))

    pos_views_f = np.sum(obs_k & (z_f > 1e-4), axis=0)
    tr_ok = (np.trace(H_final, axis1=1, axis2=2) > 1e-9) & (pos_views_f >= 2)
    good_k = ok_idx[tr_ok]
    X_out[good_k] = x[tr_ok]
    Lam_out[good_k] = 0.5 * (H_final[tr_ok] + np.swapaxes(H_final[tr_ok], -1, -2))
    val_out[good_k] = True
    return X_out, Lam_out, val_out, cam_med_z


def triangulate_actor_with_information(
    cameras: list[CameraView],
    frame_members: dict[int, dict[int, Detection2D]],
    n_frames: int,
    n_joints: int,
    *,
    sigma_calib_px: float = 2.0,
    min_ray_angle_deg: float = 5.0,
    quarantine_mask: np.ndarray | None = None,
    cam_weights: np.ndarray | None = None,
    tukey_c: float = 4.685,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Step A: per-frame sigma-weighted Tukey-IRLS triangulation returning ``(X_hat, Lambda_3x3, valid)``."""
    X_hat = np.full((n_frames, n_joints, 3), np.nan, dtype=np.float64)
    Lam = np.zeros((n_frames, n_joints, 3, 3), dtype=np.float64)
    val = np.zeros((n_frames, n_joints), dtype=bool)

    for f, mem in frame_members.items():
        if f < 0 or f >= n_frames or not mem:
            continue
        if quarantine_mask is not None:
            active_mem = {c: d for c, d in mem.items() if not quarantine_mask[c, f]}
        else:
            active_mem = mem
        if len(active_mem) < 2:
            continue
        xf, lf, vf, _cmz = triangulate_frame_vectorized(
            cameras, active_mem, n_joints,
            sigma_calib_px=sigma_calib_px,
            min_ray_angle_deg=min_ray_angle_deg,
            cam_weights=cam_weights,
            tukey_c=tukey_c,
            gn_iters=4,
        )
        X_hat[f] = xf
        Lam[f] = lf
        val[f] = vf

    return X_hat, Lam, val


def apply_soft_bone_lengths_step_c(
    X_in: np.ndarray,        # (F, J, 3) output of Step B
    Lambda: np.ndarray,      # (F, J, 3, 3) information matrices
    valid: np.ndarray,       # (F, J) bool
    bone_edges: list[tuple[int, int]],
    *,
    sigma_L_m: float = 0.01,
    symmetrize_pairs: list[tuple[tuple[int, int], tuple[int, int]]] | None = None,
    gn_iters: int = 3,
    time_budget_s: float | None = None,
) -> tuple[np.ndarray, dict[tuple[int, int], float], float, float]:
    """Step C: proximal soft constant bone-length Gauss-Newton solve per frame.

    Returns ``(X_out, target_lengths, bone_cv_before, bone_cv_after)``.
    """
    import time as _time
    t_c0 = _time.monotonic()
    pts = np.asarray(X_in, dtype=np.float64).copy()
    val = np.asarray(valid, dtype=bool)
    F, J, _ = pts.shape
    if not bone_edges or F == 0:
        return pts, {}, 0.0, 0.0

    # Estimate per-bone median length L_b over well-observed frames
    target_lengths: dict[tuple[int, int], float] = {}
    cvs_before: list[float] = []
    for p, c in bone_edges:
        if not (0 <= p < J and 0 <= c < J):
            continue
        both = val[:, p] & val[:, c] & np.all(np.isfinite(pts[:, p]), axis=1) & np.all(np.isfinite(pts[:, c]), axis=1)
        if not np.any(both):
            continue
        lens = np.linalg.norm(pts[both, c] - pts[both, p], axis=-1)
        med = float(np.median(lens))
        if med > 1e-4:
            target_lengths[(p, c)] = med
            cvs_before.append(float(np.std(lens) / med))

    if symmetrize_pairs:
        for e_l, e_r in symmetrize_pairs:
            if e_l in target_lengths and e_r in target_lengths:
                ll, lr = target_lengths[e_l], target_lengths[e_r]
                if abs(ll - lr) / max(1e-6, 0.5 * (ll + lr)) < 0.05:
                    avg = 0.5 * (ll + lr)
                    target_lengths[e_l] = avg
                    target_lengths[e_r] = avg

    if not target_lengths:
        return pts, {}, 0.0, 0.0

    inv_sig2 = 1.0 / (float(sigma_L_m) ** 2)
    eye3 = np.eye(3, dtype=np.float64)
    active_edges = list(target_lengths.items())

    def _run_soft_pass(pts_cur: np.ndarray, sig_m: float, n_it: int) -> np.ndarray:
        inv_s2 = 1.0 / (float(sig_m) ** 2)
        out_p = pts_cur.copy()
        for f in range(F):
            if time_budget_s is not None and (_time.monotonic() - t_c0) > float(time_budget_s):
                break
            if not np.any(val[f]):
                continue
            xf = out_p[f].copy()
            for _it in range(max(1, int(n_it))):
                H = np.zeros((3 * J, 3 * J), dtype=np.float64)
                g = np.zeros(3 * J, dtype=np.float64)
                for j in range(J):
                    sl = slice(3 * j, 3 * j + 3)
                    if val[f, j] and np.all(np.isfinite(xf[j])):
                        lam_j = Lambda[f, j]
                        if float(np.trace(lam_j)) < 1.0:
                            lam_j = 100.0 * eye3
                        H[sl, sl] += lam_j
                        g[sl] -= lam_j @ (xf[j] - X_ref[f, j])
                    else:
                        H[sl, sl] += eye3
                for (p, c), L_b in active_edges:
                    if not (val[f, p] and val[f, c]):
                        continue
                    d = xf[p] - xf[c]
                    dist = float(np.linalg.norm(d))
                    if dist < 1e-7:
                        continue
                    u = d / dist
                    res = dist - L_b
                    uu = inv_s2 * np.outer(u, u)
                    sl_p = slice(3 * p, 3 * p + 3)
                    sl_c = slice(3 * c, 3 * c + 3)
                    H[sl_p, sl_p] += uu
                    H[sl_c, sl_c] += uu
                    H[sl_p, sl_c] -= uu
                    H[sl_c, sl_p] -= uu
                    gu = inv_s2 * res * u
                    g[sl_p] -= gu
                    g[sl_c] += gu
                try:
                    step = np.linalg.solve(H + 1e-6 * np.eye(3 * J), g)
                except np.linalg.LinAlgError:
                    break
                xf = xf + step.reshape(J, 3)
                if float(np.linalg.norm(step)) < 1e-6:
                    break
            out_p[f] = np.where(val[f, :, None], xf, np.nan)
        return out_p

    # Proximal GN solve per frame around Step B positions X_in
    X_ref = pts.copy()
    pts = _run_soft_pass(pts, sigma_L_m, gn_iters)

    cvs_after = []
    for (p, c), _med in active_edges:
        both = val[:, p] & val[:, c]
        if np.any(both):
            lens = np.linalg.norm(pts[both, c] - pts[both, p], axis=-1)
            cvs_after.append(float(np.std(lens) / max(1e-6, float(np.mean(lens)))))

    cv_b = float(np.mean(cvs_before)) if cvs_before else 0.0
    cv_a = float(np.mean(cvs_after)) if cvs_after else 0.0

    # Conditional tighter soft GN polish (preserving Lambda & symmetrized lengths) if CV still exceeds 2%
    if cv_a > 0.02 and (time_budget_s is None or (_time.monotonic() - t_c0) < float(time_budget_s)):
        pts = _run_soft_pass(pts, max(0.002, float(sigma_L_m) * 0.35), 2)
        cvs_post = []
        for (p, c), _med in active_edges:
            both = val[:, p] & val[:, c]
            if np.any(both):
                lens = np.linalg.norm(pts[both, c] - pts[both, p], axis=-1)
                cvs_post.append(float(np.std(lens) / max(1e-6, float(np.mean(lens)))))
        cv_a = float(np.mean(cvs_post)) if cvs_post else cv_a

    return pts, target_lengths, round(cv_b, 5), round(cv_a, 5)
