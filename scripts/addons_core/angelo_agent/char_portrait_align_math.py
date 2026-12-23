# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 3D head landmark inference & focal-regularized damped Gauss-Newton PnP solver (zero bpy).

Aligns a portrait photograph to a 3D character head mesh cleanly without ML dependencies:
1. Weak-perspective Procrustes initialization ``(R0, t0, f0)`` from 2D-3D landmark pairs.
2. Focal-length-regularized damped Gauss-Newton PnP optimizing ``(rvec(3), tvec(3), log_f)``
   with a Tikhonov prior on ``log_f`` to eliminate focal-length / depth ambiguity.
3. Explicit RMS/max reprojection error reporting and degenerate-fit refusal.
"""

import math

import numpy as np


def _rodrigues_vec(rvec):
    v = np.asarray(rvec, dtype=np.float64).reshape(3)
    theta = float(np.linalg.norm(v))
    if theta < 1e-12:
        return np.eye(3, dtype=np.float64)
    k = v / theta
    K = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]], dtype=np.float64)
    return np.eye(3) + math.sin(theta) * K + (1.0 - math.cos(theta)) * (K @ K)


def _rot_to_rvec(R):
    tr = float(np.clip((np.trace(R) - 1.0) * 0.5, -1.0, 1.0))
    theta = math.acos(tr)
    if theta < 1e-8:
        return np.zeros(3, dtype=np.float64)
    denom = 2.0 * math.sin(theta)
    if abs(denom) < 1e-8:
        # Near pi: extract dominant eigenvector of (R + I)/2.
        vals, vecs = np.linalg.eigh(0.5 * (R + np.eye(3)))
        axis = vecs[:, int(np.argmax(vals))]
        return axis * theta
    axis = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]], dtype=np.float64) / denom
    return axis * theta


def infer_head_landmarks_3d(verts, *, facing_axis="-Y"):
    """Estimate 6 canonical facial landmarks ``(eye_l, eye_r, nose_tip, mouth_l, mouth_r, chin)`` in 3D."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    if len(v) < 8:
        raise ValueError("Head mesh has too few vertices for landmark inference")
    vmin, vmax = v.min(axis=0), v.max(axis=0)
    span = np.maximum(vmax - vmin, 1e-4)
    top_z = float(vmax[2])
    # Restrict to cranial/head region if full body mesh is passed.
    head_w = float(max(span[0], span[1]))
    if span[2] > 1.65 * head_w:
        upper = v[v[:, 2] >= top_z - 0.18 * span[2]]
        if len(upper) >= 8:
            head_w = float(max(upper[:, 0].max() - upper[:, 0].min(), upper[:, 1].max() - upper[:, 1].min(), 1e-4))
            v = v[v[:, 2] >= top_z - 1.32 * head_w]
            vmin, vmax = v.min(axis=0), v.max(axis=0)
            span = np.maximum(vmax - vmin, 1e-4)

    cx = float(np.median(v[:, 0]))
    cy = float(np.median(v[:, 1]))
    chin_z = float(vmin[2])
    head_h = max(float(vmax[2] - chin_z), 1e-4)

    fa = str(facing_axis or "-Y").upper()
    fwd_sign = -1.0 if fa == "-Y" else 1.0
    front_y = float(np.percentile(v[:, 1], 5 if fwd_sign < 0 else 95))

    def _snap_front(tx, tz):
        band = v[
            (np.abs(v[:, 0] - tx) <= 0.14 * head_w)
            & (np.abs(v[:, 2] - tz) <= 0.10 * head_h)
        ]
        if len(band) == 0:
            return np.array([tx, front_y, tz], dtype=np.float64)
        idx = int(np.argmin(band[:, 1]) if fwd_sign < 0 else np.argmax(band[:, 1]))
        return band[idx].copy()

    # Character LEFT is +X when facing -Y; image viewer LEFT is character RIGHT (-X).
    eye_dx = 0.21 * head_w
    mouth_dx = 0.16 * head_w
    eye_l = _snap_front(cx + eye_dx, chin_z + 0.56 * head_h)
    eye_r = _snap_front(cx - eye_dx, chin_z + 0.56 * head_h)
    nose = _snap_front(cx, chin_z + 0.42 * head_h)
    mouth_l = _snap_front(cx + mouth_dx, chin_z + 0.26 * head_h)
    mouth_r = _snap_front(cx - mouth_dx, chin_z + 0.26 * head_h)
    chin = _snap_front(cx, chin_z + 0.05 * head_h)
    return np.stack([eye_l, eye_r, nose, mouth_l, mouth_r, chin], axis=0)


def default_portrait_landmarks_2d():
    """Canonical normalized ``[u, v]`` (top-origin v=0..1) 2D landmarks for a centered front portrait."""
    # Matches [eye_l (viewer right), eye_r (viewer left), nose_tip, mouth_l, mouth_r, chin].
    return np.array([
        [0.60, 0.42],
        [0.40, 0.42],
        [0.50, 0.54],
        [0.58, 0.68],
        [0.42, 0.68],
        [0.50, 0.84],
    ], dtype=np.float64)


def project_points_pinhole(pts_3d, R, t, f, cx, cy):
    """Project ``(N, 3)`` world points into image pixels ``(u, v)`` (origin top-left) and camera Z depth."""
    pc = np.asarray(pts_3d, dtype=np.float64) @ R.T + t[None, :]
    z = pc[:, 2]
    z_safe = np.where(np.abs(z) < 1e-6, 1e-6, z)
    u = f * (pc[:, 0] / z_safe) + cx
    v = f * (pc[:, 1] / z_safe) + cy
    return np.column_stack([u, v]), z


def solve_portrait_pnp(pts_3d, pts_2d_norm, img_w, img_h, *,
                       focal_prior_factor=1.35, prior_weight=4.0,
                       max_iters=30, max_reproj_error_px=28.0):
    """Solve camera pose ``(R, t, f)`` from 2D-3D landmarks via focal-regularized damped Gauss-Newton.

    Args:
        pts_3d: ``(K, 3)`` 3D head landmarks (``K >= 4``).
        pts_2d_norm: ``(K, 2)`` normalized ``[0..1]`` image landmarks (u right, v down from top).
        img_w, img_h: Portrait image dimensions in pixels.
    Returns:
        Camera dict with ``R, t, f, cx, cy, width, height, rms_reproj_px, max_reproj_px, projected_2d``.
    """
    X = np.asarray(pts_3d, dtype=np.float64).reshape(-1, 3)
    uv_n = np.asarray(pts_2d_norm, dtype=np.float64).reshape(-1, 2)
    k = len(X)
    if k < 4 or len(uv_n) != k:
        raise ValueError(f"PnP requires at least 4 matching landmarks (got {k} and {len(uv_n)})")
    if img_w < 16 or img_h < 16:
        raise ValueError("Portrait image dimensions too small")

    cx = 0.5 * float(img_w)
    cy = 0.5 * float(img_h)
    uv_px = np.column_stack([uv_n[:, 0] * float(img_w), uv_n[:, 1] * float(img_h)])

    # Initial camera frame: looking along +Y (character faces -Y -> camera sits at -Y looking +Y).
    # Image +x = world +X (viewer right = character left), image +y (down) = world -Z, camera +z (depth) = world +Y.
    R0 = np.array([
        [1.0, 0.0, 0.0],
        [0.0, 0.0, -1.0],
        [0.0, 1.0, 0.0],
    ], dtype=np.float64)
    f0 = float(focal_prior_factor) * float(max(img_w, img_h))
    log_f0 = math.log(f0)

    # Weak-perspective scale/translation initialization from rotated landmark spread.
    Xc = X @ R0.T
    span_3d = max(float(np.linalg.norm(Xc[:, :2].std(axis=0))), 1e-4)
    span_2d = max(float(np.linalg.norm(uv_px.std(axis=0))), 1.0)
    tz0 = f0 * (span_3d / span_2d)
    mean_xc = Xc.mean(axis=0)
    mean_uv = uv_px.mean(axis=0)
    tx0 = (mean_uv[0] - cx) * (tz0 / f0) - mean_xc[0]
    ty0 = (mean_uv[1] - cy) * (tz0 / f0) - mean_xc[1]
    t0 = np.array([tx0, ty0, tz0 - mean_xc[2]], dtype=np.float64)

    # Optimize theta = [rvec(3), t(3), log_f(1)] via Levenberg-Marquardt.
    state = np.concatenate([_rot_to_rvec(R0), t0, [log_f0]])
    lam = 1e-2

    def _residual(st):
        R = _rodrigues_vec(st[:3])
        t = st[3:6]
        f = math.exp(float(np.clip(st[6], math.log(0.35 * max(img_w, img_h)), math.log(6.0 * max(img_w, img_h)))))
        proj, z = project_points_pinhole(X, R, t, f, cx, cy)
        r_pix = (proj - uv_px).ravel()
        r_f = np.array([float(prior_weight) * (st[6] - log_f0) * 10.0], dtype=np.float64)
        return np.concatenate([r_pix, r_f]), z, proj

    res, z_cur, proj_cur = _residual(state)
    cost = float(np.dot(res, res))

    eps_step = np.array([1e-5, 1e-5, 1e-5, 1e-5, 1e-5, 1e-5, 1e-5], dtype=np.float64)
    for _ in range(int(max_iters)):
        J = np.zeros((len(res), 7), dtype=np.float64)
        for j in range(7):
            s_p = state.copy()
            s_p[j] += eps_step[j]
            r_p, _, _ = _residual(s_p)
            J[:, j] = (r_p - res) / eps_step[j]
        H = J.T @ J + lam * np.diag(np.maximum(np.diag(J.T @ J), 1e-6))
        g = J.T @ res
        try:
            step = -np.linalg.solve(H, g)
        except np.linalg.LinAlgError:
            lam *= 10.0
            continue
        cand = state + step
        cand[6] = float(np.clip(cand[6], math.log(0.4 * max(img_w, img_h)), math.log(5.0 * max(img_w, img_h))))
        r_c, z_c, p_c = _residual(cand)
        c_c = float(np.dot(r_c, r_c))
        if c_c < cost and float(np.min(z_c)) > 1e-3:
            state, res, z_cur, proj_cur, cost = cand, r_c, z_c, p_c, c_c
            lam = max(lam * 0.4, 1e-6)
            if float(np.linalg.norm(step)) < 1e-6:
                break
        else:
            lam = min(lam * 5.0, 1e6)

    R_fin = _rodrigues_vec(state[:3])
    t_fin = state[3:6]
    f_fin = math.exp(float(state[6]))
    proj_fin, z_fin = project_points_pinhole(X, R_fin, t_fin, f_fin, cx, cy)
    if float(np.min(z_fin)) <= 1e-3 or float(np.linalg.det(R_fin)) < 0.5:
        raise ValueError("Portrait PnP alignment diverged (landmarks behind camera or inverted orientation)")

    errs = np.linalg.norm(proj_fin - uv_px, axis=1)
    rms_px = float(np.sqrt(np.mean(errs ** 2)))
    max_px = float(np.max(errs))
    if rms_px > float(max_reproj_error_px):
        raise ValueError(
            f"Portrait PnP reprojection error {rms_px:.2f} px exceeds limit {float(max_reproj_error_px):.1f} px; "
            "supply explicit landmarks_2d/landmarks_3d or a front-facing portrait"
        )

    return {
        "R": R_fin,
        "t": t_fin,
        "f": f_fin,
        "cx": cx,
        "cy": cy,
        "width": int(img_w),
        "height": int(img_h),
        "rms_reproj_px": round(rms_px, 3),
        "max_reproj_px": round(max_px, 3),
        "projected_2d": proj_fin,
    }
