# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Landmark 6-DoF camera solver, Sobel inner-line scorer, and Blender reference camera check.

Pure NumPy math with lazy ``bpy`` imports: runs identically on macOS, Windows, and Linux in both
headless host tests and live Blender viewports.
"""

import json, math  # noqa: E401

_LAST_CHECK_RECEIPT = {}
_S_CV = ((1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, -1.0))  # Right-handed Blender <-> CV cam (det +1).

def last_check_receipt():
    """Return a copy of the latest ``angelo.reference_camera_check`` receipt."""
    return dict(_LAST_CHECK_RECEIPT)


def _rodrigues(w):
    import numpy as np
    wx, wy, wz = float(w[0]), float(w[1]), float(w[2])
    theta = math.sqrt(wx * wx + wy * wy + wz * wz)
    K = np.array([[0.0, -wz, wy], [wz, 0.0, -wx], [-wy, wx, 0.0]], dtype=np.float64)
    if theta < 1e-8: return np.eye(3, dtype=np.float64) + K + 0.5 * (K @ K)
    return np.eye(3, dtype=np.float64) + (math.sin(theta) / theta) * K + ((1.0 - math.cos(theta)) / (theta * theta)) * (K @ K)

def _project_so3(M):
    import numpy as np
    U, _, Vt = np.linalg.svd(M)
    R = U @ Vt
    if np.linalg.det(R) < 0.0: U[:, -1] *= -1.0; R = U @ Vt
    return R

def _rot_to_euler_xyz(R):
    ey = math.asin(max(-1.0, min(1.0, -float(R[2, 0]))))
    if abs(math.cos(ey)) > 1e-6: return [math.atan2(float(R[2, 1]), float(R[2, 2])), float(ey), math.atan2(float(R[1, 0]), float(R[0, 0]))]
    return [math.atan2(-float(R[1, 2]), float(R[1, 1])), float(ey), 0.0]

def _rot_to_quat_wxyz(R):
    tr = float(R[0, 0] + R[1, 1] + R[2, 2])
    if tr > 0.0:
        s = math.sqrt(tr + 1.0) * 2.0
        return [0.25 * s, (float(R[2, 1]) - float(R[1, 2])) / s, (float(R[0, 2]) - float(R[2, 0])) / s, (float(R[1, 0]) - float(R[0, 1])) / s]
    if R[0, 0] > R[1, 1] and R[0, 0] > R[2, 2]:
        s = math.sqrt(max(1e-12, 1.0 + float(R[0, 0] - R[1, 1] - R[2, 2]))) * 2.0
        return [(float(R[2, 1]) - float(R[1, 2])) / s, 0.25 * s, (float(R[0, 1]) + float(R[1, 0])) / s, (float(R[0, 2]) + float(R[2, 0])) / s]
    if R[1, 1] > R[2, 2]:
        s = math.sqrt(max(1e-12, 1.0 + float(R[1, 1] - R[0, 0] - R[2, 2]))) * 2.0
        return [(float(R[0, 2]) - float(R[2, 0])) / s, (float(R[0, 1]) + float(R[1, 0])) / s, 0.25 * s, (float(R[1, 2]) + float(R[2, 1])) / s]
    s = math.sqrt(max(1e-12, 1.0 + float(R[2, 2] - R[0, 0] - R[1, 1]))) * 2.0
    return [(float(R[1, 0]) - float(R[0, 1])) / s, (float(R[0, 2]) + float(R[2, 0])) / s, (float(R[1, 2]) + float(R[2, 1])) / s, 0.25 * s]

def _roll_deg_from_c2w(R_c2w):
    import numpy as np
    right, fwd = R_c2w[:, 0], R_c2w[:, 2]
    horiz = math.hypot(float(fwd[0]), float(fwd[1]))
    right0 = np.array([-fwd[1] / horiz, fwd[0] / horiz, 0.0], dtype=np.float64) if horiz > 1e-9 else np.array([1.0, 0.0, 0.0])
    return math.degrees(math.atan2(float(np.dot(right, np.cross(fwd, right0))), float(np.dot(right, right0))))

def _project_persp(X, R_w2c, t_w2c, f_px, cx, cy):
    p = X @ R_w2c.T + t_w2c[None, :]; d = -p[:, 2]
    return cx + f_px * (p[:, 0] / d), cy - f_px * (p[:, 1] / d), d

def _project_ortho(X, R_w2c, tx, ty, s_px, cx, cy):
    p = X @ R_w2c.T
    return cx + s_px * (p[:, 0] + tx), cy - s_px * (p[:, 1] + ty)

def _hartley_norm(pts):
    import numpy as np
    mean = pts.mean(axis=0); shifted = pts - mean
    scale = math.sqrt(pts.shape[1]) / max(float(np.sqrt(np.mean(np.sum(shifted * shifted, axis=1)))), 1e-9)
    T = np.eye(pts.shape[1] + 1, dtype=np.float64); T[:-1, :-1] *= scale; T[:-1, -1] = -scale * mean
    return shifted * scale, T


def _dlt_init_3d(X, uv, f_min, f_max, fixed_f):
    import numpy as np
    Xn, T3 = _hartley_norm(X); un, T2 = _hartley_norm(uv)
    A = np.zeros((2 * len(X), 12), dtype=np.float64)
    hom = np.column_stack([Xn, np.ones(len(X), dtype=np.float64)])
    A[0::2, 0:4], A[0::2, 8:12] = hom, -un[:, 0:1] * hom
    A[1::2, 4:8], A[1::2, 8:12] = hom, -un[:, 1:2] * hom
    P = np.linalg.inv(T2) @ np.linalg.svd(A)[2][-1].reshape(3, 4) @ T3
    Q_rev, R_rev = np.linalg.qr(np.flipud(P[:, :3]).T)
    K, R_cv = np.fliplr(np.flipud(R_rev.T)), np.flipud(Q_rev.T)
    signs = np.where(np.diag(K) < 0.0, -1.0, 1.0)
    K, R_cv = K * signs[None, :], R_cv * signs[:, None]
    t_cv = np.linalg.solve(K, P[:, 3])
    if np.linalg.det(R_cv) < 0.0: R_cv, t_cv = -R_cv, -t_cv
    S = np.array(_S_CV, dtype=np.float64)
    R_w2c, t_w2c = S @ _project_so3(R_cv), S @ t_cv
    if float(np.median(-(X @ R_w2c.T + t_w2c[None, :])[:, 2])) <= 0.0:
        R_w2c, t_w2c = np.diag([-1.0, -1.0, 1.0]) @ R_w2c, -t_w2c
    k22 = abs(float(K[2, 2])) if abs(float(K[2, 2])) > 1e-9 else 1.0
    f_px = float(fixed_f) if fixed_f is not None else float(np.clip(0.5 * (abs(float(K[0, 0])) + abs(float(K[1, 1]))) / k22, f_min, f_max))
    return [(R_w2c, t_w2c, f_px)]

def _planar_init(X, uv, cx, cy, trial_fs):
    import numpy as np
    mean = X.mean(axis=0); Vt = np.linalg.svd(X - mean)[2]
    if np.linalg.det(Vt) < 0.0: Vt[2] *= -1.0
    Xp, S, n, cands = (X - mean) @ Vt[:2].T, np.array(_S_CV, dtype=np.float64), len(X), []
    for f_px in trial_fs:
        Xpn, Tp = _hartley_norm(Xp)
        uvn, Tu = _hartley_norm(np.column_stack([(uv[:, 0] - cx) / f_px, (uv[:, 1] - cy) / f_px]))
        A = np.zeros((2 * n, 9), dtype=np.float64)
        hom = np.column_stack([Xpn, np.ones(n, dtype=np.float64)])
        A[0::2, 0:3], A[0::2, 6:9] = hom, -uvn[:, 0:1] * hom
        A[1::2, 3:6], A[1::2, 6:9] = hom, -uvn[:, 1:2] * hom
        H = np.linalg.inv(Tu) @ np.linalg.svd(A)[2][-1].reshape(3, 3) @ Tp
        if H[2, 2] < 0.0: H = -H
        lam = 0.5 * (float(np.linalg.norm(H[:, 0])) + float(np.linalg.norm(H[:, 1])))
        if lam < 1e-12: continue
        r1, r2, t_p = H[:, 0] / lam, H[:, 1] / lam, H[:, 2] / lam
        R_cv = _project_so3(np.column_stack([r1, r2, np.cross(r1, r2)])) @ Vt
        cands.append((S @ R_cv, S @ (t_p - R_cv @ mean), float(f_px)))
    return cands

def _ortho_linear_init(X, uv, cx, cy):
    import numpy as np
    A = np.column_stack([X, np.ones(len(X), dtype=np.float64)])
    ax, ay = np.linalg.lstsq(A, uv[:, 0] - cx, rcond=None)[0], np.linalg.lstsq(A, cy - uv[:, 1], rcond=None)[0]
    s_px = max(1e-4, 0.5 * (float(np.linalg.norm(ax[:3])) + float(np.linalg.norm(ay[:3]))))
    U, _, Vt = np.linalg.svd(np.vstack([ax[:3] / s_px, ay[:3] / s_px]), full_matrices=False)
    R2 = U @ Vt
    return _project_so3(np.vstack([R2[0], R2[1], np.cross(R2[0], R2[1])])), float(ax[3] / s_px), float(ay[3] / s_px), s_px

def _weak_persp_inits(X, uv, cx, cy, trial_fs):
    import numpy as np
    R0, tx, ty, s_px = _ortho_linear_init(X, uv, cx, cy)
    mean, R_flip = X.mean(axis=0), np.diag([1.0, 1.0, -1.0]) @ R0
    R_flip[2] = np.cross(R_flip[0], R_flip[1])
    return [(R_try.copy(), np.array([tx, ty, -max(0.05, float(f_px) / max(s_px, 1e-4)) - float(R_try[2] @ mean)], dtype=np.float64), float(f_px))
            for R_try in (R0, _project_so3(R_flip)) for f_px in trial_fs]

def _lm_step(JtJ, g, lam):
    import numpy as np
    M = JtJ + lam * np.diag(np.maximum(np.diag(JtJ), 1e-6))
    try: return np.linalg.solve(M, -g)
    except np.linalg.LinAlgError: return np.linalg.lstsq(M, -g, rcond=None)[0]

def _err_stats(res):
    import numpy as np
    errs = np.hypot(res[0::2], res[1::2])
    return float(np.sqrt(np.mean(errs * errs))), float(np.max(errs))


def _lm_refine_persp(X, uv, R_w2c, t_w2c, f_px, cx, cy, *, solve_focal, f_min, f_max, max_iter=60):
    import numpy as np
    n, n_params = len(X), (7 if solve_focal else 6)
    R, t, f = R_w2c.copy(), t_w2c.astype(np.float64).copy(), float(np.clip(f_px, f_min, f_max))
    u, v, d = _project_persp(X, R, t, f, cx, cy)
    if np.any(d <= 1e-4) or not np.all(np.isfinite(u)):
        return R, t, f, float("inf"), float("inf"), False
    res = np.empty(2 * n, dtype=np.float64)
    res[0::2], res[1::2] = u - uv[:, 0], v - uv[:, 1]
    cost, lam = float(np.dot(res, res)), 1e-3
    for _ in range(max_iter):
        p = X @ R.T + t[None, :]
        inv_d = 1.0 / (-p[:, 2])
        inv_d2, px, py = inv_d * inv_d, p[:, 0], p[:, 1]
        J = np.zeros((2 * n, n_params), dtype=np.float64)
        du_dx, du_dz, dv_dy, dv_dz = f * inv_d, f * px * inv_d2, -f * inv_d, -f * py * inv_d2
        J[0::2, 0], J[0::2, 1], J[0::2, 2], J[0::2, 3], J[0::2, 5] = du_dz * py, du_dx * p[:, 2] - du_dz * px, -du_dx * py, du_dx, du_dz
        J[1::2, 0], J[1::2, 1], J[1::2, 2], J[1::2, 4], J[1::2, 5] = -dv_dy * p[:, 2] + dv_dz * py, -dv_dz * px, dv_dy * px, dv_dy, dv_dz
        if solve_focal:
            J[0::2, 6], J[1::2, 6] = f * px * inv_d, -f * py * inv_d
        JtJ, g, accepted = J.T @ J, J.T @ res, False
        for _try in range(10):
            step = _lm_step(JtJ, g, lam)
            dR = _rodrigues(step[:3])
            R_n, t_n = _project_so3(dR @ R), dR @ t + step[3:6]
            f_n = float(np.clip(f * math.exp(float(np.clip(step[6], -1.0, 1.0))), f_min, f_max)) if solve_focal else f
            u_n, v_n, d_n = _project_persp(X, R_n, t_n, f_n, cx, cy)
            if np.all(d_n > 1e-4) and np.all(np.isfinite(u_n)):
                res_n = np.empty(2 * n, dtype=np.float64)
                res_n[0::2], res_n[1::2] = u_n - uv[:, 0], v_n - uv[:, 1]
                cost_n = float(np.dot(res_n, res_n))
                if cost_n < cost:
                    rel = (cost - cost_n) / max(cost, 1e-12)
                    R, t, f, res, cost, lam, accepted = R_n, t_n, f_n, res_n, cost_n, max(1e-9, lam * 0.3), True
                    if float(np.linalg.norm(step)) < 1e-10 or rel < 1e-12:
                        return (R, t, f, *_err_stats(res), True)
                    break
            lam = min(1e9, lam * 5.0)
        if not accepted or cost < 1e-18:
            break
    return (R, t, f, *_err_stats(res), True)


def _lm_refine_ortho(X, uv, R_w2c, tx, ty, s_px, cx, cy, max_iter=60):
    import numpy as np
    n = len(X)
    R, tx_v, ty_v, s = R_w2c.copy(), float(tx), float(ty), max(1e-4, float(s_px))
    u, v = _project_ortho(X, R, tx_v, ty_v, s, cx, cy)
    res = np.empty(2 * n, dtype=np.float64)
    res[0::2], res[1::2] = u - uv[:, 0], v - uv[:, 1]
    cost, lam = float(np.dot(res, res)), 1e-3
    for _ in range(max_iter):
        p = X @ R.T
        J = np.zeros((2 * n, 6), dtype=np.float64)
        J[0::2, 1], J[0::2, 2], J[0::2, 3], J[0::2, 5] = s * p[:, 2], -s * p[:, 1], s, s * (p[:, 0] + tx_v)
        J[1::2, 0], J[1::2, 2], J[1::2, 4], J[1::2, 5] = s * p[:, 2], -s * p[:, 0], -s, -s * (p[:, 1] + ty_v)
        JtJ, g, accepted = J.T @ J, J.T @ res, False
        for _try in range(10):
            step = _lm_step(JtJ, g, lam)
            R_n = _project_so3(_rodrigues(step[:3]) @ R)
            tx_n, ty_n = tx_v + float(step[3]), ty_v + float(step[4])
            s_n = max(1e-4, s * math.exp(float(np.clip(step[5], -1.0, 1.0))))
            u_n, v_n = _project_ortho(X, R_n, tx_n, ty_n, s_n, cx, cy)
            res_n = np.empty(2 * n, dtype=np.float64)
            res_n[0::2], res_n[1::2] = u_n - uv[:, 0], v_n - uv[:, 1]
            cost_n = float(np.dot(res_n, res_n))
            if cost_n < cost:
                rel = (cost - cost_n) / max(cost, 1e-12)
                R, tx_v, ty_v, s, res, cost, lam, accepted = R_n, tx_n, ty_n, s_n, res_n, cost_n, max(1e-9, lam * 0.3), True
                if float(np.linalg.norm(step)) < 1e-10 or rel < 1e-12:
                    return (R, tx_v, ty_v, s, *_err_stats(res))
                break
            lam = min(1e9, lam * 5.0)
        if not accepted or cost < 1e-18:
            break
    return (R, tx_v, ty_v, s, *_err_stats(res))


def _solve_quality(rmse, w, h):
    import numpy as np
    if not np.isfinite(rmse): return "POOR"
    pct = float(rmse) / max(1.0, float(max(w, h)))
    return "EXCELLENT" if pct <= 0.0025 else ("GOOD" if pct <= 0.006 else ("FAIR" if pct <= 0.01 else "POOR"))


def _pack_solution(loc, R_c2w, *, focal_mm, ortho_scale, rmse, rmax, ortho, w, h, sensor_mm):
    import numpy as np
    return {
        "location": [round(float(v), 6) for v in loc],
        "rotation_euler": [round(v, 6) for v in _rot_to_euler_xyz(R_c2w)],
        "rotation_matrix": [[round(float(v), 7) for v in row] for row in R_c2w],
        "quaternion": [round(v, 6) for v in _rot_to_quat_wxyz(R_c2w)],
        "focal_length_mm": None if focal_mm is None else round(float(focal_mm), 4),
        "ortho_scale": None if ortho_scale is None else round(float(ortho_scale), 6),
        "roll_deg": round(float(_roll_deg_from_c2w(R_c2w)), 4),
        "reprojection_rmse_px": round(float(rmse), 4), "reprojection_max_px": round(float(rmax), 4),
        "ortho": bool(ortho), "image_size": [w, h], "sensor_width_mm": sensor_mm,
        "quality": _solve_quality(rmse, w, h),
        "ok": bool(np.isfinite(rmse) and rmse <= 0.01 * float(max(w, h))),
    }


def solve_camera_from_landmarks(points_3d, points_2d, image_size, *,
                                focal_length_mm=None, sensor_width_mm=36.0, ortho=False):
    """Solve 6-DoF Blender camera pose (incl. roll) + focal length or ortho scale from >=4 3D/2D landmarks."""
    import numpy as np
    X, uv = np.asarray(points_3d, dtype=np.float64), np.asarray(points_2d, dtype=np.float64)
    w, h, sensor_mm = int(image_size[0]), int(image_size[1]), max(1.0, float(sensor_width_mm))
    fail = {"location": [0.0, 0.0, 0.0], "rotation_euler": [0.0, 0.0, 0.0],
            "rotation_matrix": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
            "quaternion": [1.0, 0.0, 0.0, 0.0], "focal_length_mm": focal_length_mm, "ortho_scale": None,
            "roll_deg": 0.0, "reprojection_rmse_px": float("inf"), "reprojection_max_px": float("inf"),
            "ortho": bool(ortho), "image_size": [w, h], "sensor_width_mm": sensor_mm, "quality": "POOR", "ok": False}
    if X.ndim != 2 or X.shape[1] != 3 or uv.ndim != 2 or uv.shape[1] != 2 or len(X) != len(uv) or len(X) < 4: return fail
    if w <= 0 or h <= 0 or not (np.all(np.isfinite(X)) and np.all(np.isfinite(uv))): return fail
    cx, cy, major_px = 0.5 * float(w), 0.5 * float(h), float(max(w, h))
    if ortho:
        R0, tx0, ty0, s0 = _ortho_linear_init(X, uv, cx, cy)
        R_flip = np.diag([1.0, 1.0, -1.0]) @ R0; R_flip[2] = np.cross(R_flip[0], R_flip[1])
        R_w2c, tx_s, ty_s, s_s, rmse, rmax = min(
            (_lm_refine_ortho(X, uv, R_i, tx0, ty0, s0, cx, cy) for R_i in (R0, _project_so3(R_flip))), key=lambda r: r[4],
        )
        mean = X.mean(axis=0); dist = max(2.0, 4.0 * float(np.max(np.linalg.norm(X - mean, axis=1))))
        loc = (-tx_s) * R_w2c[0] + (-ty_s) * R_w2c[1] + (float(R_w2c[2] @ mean) + dist) * R_w2c[2]
        return _pack_solution(loc, R_w2c.T, focal_mm=None, ortho_scale=major_px / max(s_s, 1e-6),
                              rmse=rmse, rmax=rmax, ortho=True, w=w, h=h, sensor_mm=sensor_mm)
    f_min, f_max = major_px * (5.0 / sensor_mm), major_px * (2000.0 / sensor_mm)
    fixed_f = major_px * (float(focal_length_mm) / sensor_mm) if focal_length_mm is not None else None
    trial_fs = [fixed_f] if fixed_f is not None else [major_px * (mm / sensor_mm) for mm in (28.0, 50.0, 85.0, 135.0)]
    sv = np.linalg.svd(X - X.mean(axis=0), full_matrices=False)[1]
    is_planar = (float(sv[2]) / max(float(sv[0]), 1e-12)) <= 1e-3
    cands = ([] if is_planar or len(X) < 6 else _dlt_init_3d(X, uv, f_min, f_max, fixed_f))
    if is_planar: cands.extend(_planar_init(X, uv, cx, cy, trial_fs))
    cands.extend(_weak_persp_inits(X, uv, cx, cy, trial_fs))
    best = None
    for R_i, t_i, f_i in cands:
        cand = _lm_refine_persp(X, uv, R_i, t_i, f_i, cx, cy, solve_focal=(fixed_f is None), f_min=f_min, f_max=f_max)
        if cand[5] and (best is None or cand[3] < best[3]): best = cand
    if best is None: return fail
    R_w2c, t_w2c, f_px, rmse, rmax, _ = best
    R_c2w = R_w2c.T
    solved_mm = float(focal_length_mm) if fixed_f is not None else (f_px * sensor_mm / major_px)
    return _pack_solution(-(R_c2w @ t_w2c), R_c2w, focal_mm=solved_mm, ortho_scale=None,
                          rmse=rmse, rmax=rmax, ortho=False, w=w, h=h, sensor_mm=sensor_mm)


def _to_luma(img):
    import numpy as np
    arr = np.asarray(img)
    lum = arr.astype(np.float32) if arr.ndim == 2 else (0.2126 * arr[..., 0].astype(np.float32) + 0.7152 * arr[..., 1].astype(np.float32) + 0.0722 * arr[..., 2].astype(np.float32))
    return np.clip(lum * (1.0 / 255.0) if (arr.dtype == np.uint8 or float(np.max(lum)) > 1.5) else lum, 0.0, 1.0)

def _resize_nn(arr, h, w):
    import numpy as np
    sh, sw = arr.shape[:2]
    if (sh, sw) == (h, w): return arr
    yi = np.clip(np.round(np.linspace(0, sh - 1, h)).astype(np.int64), 0, sh - 1)
    xi = np.clip(np.round(np.linspace(0, sw - 1, w)).astype(np.int64), 0, sw - 1)
    return arr[yi[:, None], xi[None, :]]

def _erode(mask, steps):
    import numpy as np
    out = np.asarray(mask, dtype=bool)
    for _ in range(steps):
        p = np.pad(out, 1, mode="constant", constant_values=False)
        out = p[1:-1, 1:-1] & p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
    return out

def _sobel_mag(lum):
    import numpy as np
    p = np.pad(lum, 1, mode="edge")
    gx = (p[:-2, 2:] + 2.0 * p[1:-1, 2:] + p[2:, 2:]) - (p[:-2, :-2] + 2.0 * p[1:-1, :-2] + p[2:, :-2])
    gy = (p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:]) - (p[:-2, :-2] + 2.0 * p[:-2, 1:-1] + p[:-2, 2:])
    return np.hypot(gx, gy)


def score_inner_lines(render_rgb, ref_rgb, *, mask=None):
    """Pure-NumPy Sobel edge-magnitude + chamfer/IoU inner-line comparison inside silhouette mask."""
    import numpy as np
    from .char_conform_sil2d_sdf import _edt2d_sq
    lum_ren = _to_luma(render_rgb)
    h, w = lum_ren.shape
    lum_ref = _resize_nn(_to_luma(ref_rgb), h, w)
    if mask is not None:
        raw_m = _resize_nn(np.asarray(mask, dtype=bool), h, w); inner = _erode(raw_m, 2)
        if int(np.count_nonzero(inner)) < max(16, int(0.1 * np.count_nonzero(raw_m))):
            e1 = _erode(raw_m, 1); inner = e1 if np.any(e1) else raw_m
    else:
        inner = np.zeros((h, w), dtype=bool)
        if h > 4 and w > 4: inner[2:-2, 2:-2] = True
        else: inner[:, :] = True
    if not np.any(inner):
        return {"inner_line_iou": 0.0, "inner_line_f1": 0.0, "edge_mean_dist_px": float(max(h, w)), "combined_score": 0.0}
    mag_ren, mag_ref = _sobel_mag(lum_ren), _sobel_mag(lum_ref)
    e_ren = (mag_ren >= max(0.12, 0.25 * float(np.percentile(mag_ren[inner], 98)))) & inner
    e_ref = (mag_ref >= max(0.12, 0.25 * float(np.percentile(mag_ref[inner], 98)))) & inner
    n_ren, n_ref = int(np.count_nonzero(e_ren)), int(np.count_nonzero(e_ref))
    ys, xs = np.nonzero(inner); diag = max(8.0, math.hypot(float(ys.max() - ys.min() + 1), float(xs.max() - xs.min() + 1)))
    if n_ren == 0 and n_ref == 0: return {"inner_line_iou": 1.0, "inner_line_f1": 1.0, "edge_mean_dist_px": 0.0, "combined_score": 1.0}
    if n_ren == 0 or n_ref == 0: return {"inner_line_iou": 0.0, "inner_line_f1": 0.0, "edge_mean_dist_px": round(diag, 3), "combined_score": 0.0}
    d_to_ref = np.sqrt(np.maximum(_edt2d_sq(e_ref)[e_ren].astype(np.float64), 0.0))
    d_to_ren = np.sqrt(np.maximum(_edt2d_sq(e_ren)[e_ref].astype(np.float64), 0.0))
    mean_dist = 0.5 * (float(np.mean(d_to_ref)) + float(np.mean(d_to_ren)))
    tol = max(1.5, 0.01 * float(max(h, w)))
    prec, rec = float(np.mean(d_to_ref <= tol)), float(np.mean(d_to_ren <= tol))
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0.0 else 0.0
    iou = (f1 / (2.0 - f1)) if f1 > 0.0 else 0.0
    combined = 0.5 * f1 + 0.5 * math.exp(-mean_dist / max(4.0, 0.04 * diag))
    return {"inner_line_iou": round(iou, 4), "inner_line_f1": round(f1, 4),
            "edge_mean_dist_px": round(mean_dist, 3), "combined_score": round(combined, 4)}


def compare_model_with_drawing(render_rgb, ref_rgb, *, points_3d=None, points_2d=None,
                               mask=None, focal_length_mm=None, sensor_width_mm=36.0, ortho=False):
    """Combine silhouette comparison, inner-line scoring, and optional landmark camera solve."""
    import numpy as np
    from . import view_outline
    ren, ref = np.asarray(render_rgb), np.asarray(ref_rgb)
    h, w = ren.shape[:2]
    ref_r = _resize_nn(ref, h, w) if ref.shape[:2] != (h, w) else ref
    ref_u8 = (np.clip(ref_r[..., :3], 0, 1) * 255.0).astype(np.uint8) if ref_r.dtype != np.uint8 else ref_r[..., :3]
    ren_u8 = (np.clip(ren[..., :3], 0, 1) * 255.0).astype(np.uint8) if ren.dtype != np.uint8 else ren[..., :3]
    m_ref = view_outline.normalized(view_outline.subject_mask(ref_u8)[0])
    m_ren = view_outline.normalized(np.asarray(mask, dtype=bool)) if mask is not None else view_outline.normalized(view_outline.subject_mask(ren_u8)[0])
    sil = view_outline.compare(m_ref, m_ren)
    inner = score_inner_lines(ren, ref_r, mask=(m_ref | m_ren) if (np.any(m_ref) and np.any(m_ren)) else mask)
    cam_solve = (solve_camera_from_landmarks(points_3d, points_2d, (w, h), focal_length_mm=focal_length_mm,
                                             sensor_width_mm=sensor_width_mm, ortho=ortho)
                 if points_3d is not None and points_2d is not None else None)
    sil_iou = float(sil.get("iou", 0.0)) if sil.get("compared") else 0.0
    return {"silhouette": sil, "inner_lines": inner, "camera_solve": cam_solve,
            "combined_score": round(0.5 * sil_iou + 0.5 * float(inner["combined_score"]), 4),
            "ok": bool(sil.get("compared", False) and (cam_solve is None or cam_solve.get("ok", False)))}


def _resolve_ref_image_path(image_path):
    import bpy
    from . import v300_path_guard
    raw = str(image_path).strip()
    abs_p = bpy.path.abspath(raw) if hasattr(getattr(bpy, "path", None), "abspath") else raw
    resolved = v300_path_guard.require_read_path(abs_p or raw, forbid_symlinks=True)
    if not resolved.is_file(): raise FileNotFoundError(f"Reference image not found: {resolved.name}")
    return resolved

def _sync_or_check_render_aspect(scene, solved, match_render_aspect):
    render, img_size = getattr(scene, "render", None), solved.get("image_size")
    if render is None or not img_size or len(img_size) < 2 or int(img_size[0]) <= 0 or int(img_size[1]) <= 0:
        solved["aspect_mismatch"], solved["aspect_warning"] = False, ""
        return False, ""
    iw, ih = int(img_size[0]), int(img_size[1])
    if match_render_aspect:
        render.resolution_x, render.resolution_y = iw, ih
        if hasattr(render, "pixel_aspect_x"): render.pixel_aspect_x = 1.0
        if hasattr(render, "pixel_aspect_y"): render.pixel_aspect_y = 1.0
    rx, ry = max(1, int(getattr(render, "resolution_x", iw))), max(1, int(getattr(render, "resolution_y", ih)))
    pax, pay = float(getattr(render, "pixel_aspect_x", 1.0) or 1.0), float(getattr(render, "pixel_aspect_y", 1.0) or 1.0)
    ref_a, scn_a = float(iw) / float(ih), (rx * pax) / max(1e-9, ry * pay)
    diff = abs(scn_a - ref_a) / max(ref_a, 1e-9); mismatch = bool(diff > 0.02)
    warn = (f"Scene render aspect ({rx}x{ry}, {scn_a:.3f}) differs from reference ({iw}x{ih}, {ref_a:.3f}) by "
            f"{diff * 100.0:.1f}%; pass match_render_aspect=True or adjust render resolution.") if mismatch else ""
    solved["aspect_mismatch"], solved["aspect_warning"] = mismatch, warn
    return mismatch, warn

def apply_solved_camera(scene, solved, *, name="Angelo_RefMatch_Cam", image_path=None, background_alpha=0.5,
                        set_active=True, match_render_aspect=False):
    """Create or update a Blender camera matching ``solved``, with optional guarded reference background image."""
    import bpy
    from mathutils import Matrix
    if scene is None or not isinstance(solved, dict) or not solved.get("ok"):
        raise ValueError("apply_solved_camera requires a valid scene and solved camera dict (ok=True)")
    resolved_img = _resolve_ref_image_path(image_path) if image_path else None
    cam_obj = scene.objects.get(name) or bpy.data.objects.get(name)
    if cam_obj is None or cam_obj.type != "CAMERA":
        cam_data = bpy.data.cameras.new(name); cam_obj = bpy.data.objects.new(name, cam_data)
        scene.collection.objects.link(cam_obj)
    else:
        cam_data = cam_obj.data
        if cam_obj.name not in scene.collection.objects: scene.collection.objects.link(cam_obj)
    R, loc = solved["rotation_matrix"], solved["location"]
    cam_obj.matrix_world = Matrix(((float(R[0][0]), float(R[0][1]), float(R[0][2]), float(loc[0])),
                                   (float(R[1][0]), float(R[1][1]), float(R[1][2]), float(loc[1])),
                                   (float(R[2][0]), float(R[2][1]), float(R[2][2]), float(loc[2])), (0.0, 0.0, 0.0, 1.0)))
    cam_data.sensor_fit, cam_data.sensor_width = "AUTO", float(solved.get("sensor_width_mm", 36.0))
    if solved.get("ortho") or (solved.get("ortho_scale") is not None and solved.get("focal_length_mm") is None):
        cam_data.type, cam_data.ortho_scale = "ORTHO", float(solved["ortho_scale"])
    else: cam_data.type, cam_data.lens = "PERSP", float(solved.get("focal_length_mm") or 50.0)
    _sync_or_check_render_aspect(scene, solved, match_render_aspect)
    if resolved_img is not None:
        img = bpy.data.images.load(str(resolved_img), check_existing=True); cam_data.show_background_images = True
        bg = cam_data.background_images[0] if len(cam_data.background_images) > 0 else cam_data.background_images.new()
        bg.image, bg.alpha, bg.display_depth, bg.frame_method = img, max(0.0, min(1.0, float(background_alpha))), "FRONT", "FIT"
    if set_active: scene.camera = cam_obj
    return cam_obj

def _define_operator():
    try:
        import bpy
        if not hasattr(getattr(bpy, "types", None), "Operator"): return None
    except ImportError:
        return None
    class ANGELO_OT_reference_camera_check(bpy.types.Operator):
        bl_idname = "angelo.reference_camera_check"
        bl_label = "Match Camera & Check Reference"
        bl_options = {"REGISTER", "UNDO"}
        bl_description = "Solve camera pose from 3D/2D landmarks, align a reference camera, and record check metrics"
        landmarks_json: bpy.props.StringProperty(name="Landmarks JSON", default="")
        image_path: bpy.props.StringProperty(name="Reference Image", default="", subtype="FILE_PATH")
        camera_name: bpy.props.StringProperty(name="Camera Name", default="Angelo_RefMatch_Cam")
        image_width: bpy.props.IntProperty(name="Image Width", default=1024, min=16, max=16384)
        image_height: bpy.props.IntProperty(name="Image Height", default=1024, min=16, max=16384)
        focal_length_mm: bpy.props.FloatProperty(name="Focal Length (mm, 0=Auto)", default=0.0, min=0.0, max=5000.0)
        sensor_width_mm: bpy.props.FloatProperty(name="Sensor Width (mm)", default=36.0, min=1.0, max=200.0)
        ortho: bpy.props.BoolProperty(name="Orthographic", default=False)
        background_alpha: bpy.props.FloatProperty(name="Overlay Opacity", default=0.5, min=0.0, max=1.0)
        set_active: bpy.props.BoolProperty(name="Set Active Camera", default=True)
        match_render_aspect: bpy.props.BoolProperty(name="Match Render Aspect", default=False)
        def execute(self, context):
            try:
                payload = json.loads(self.landmarks_json) if self.landmarks_json.strip() else {}
                solved = solve_camera_from_landmarks(
                    payload.get("points_3d") or (), payload.get("points_2d") or (),
                    payload.get("image_size") or [self.image_width, self.image_height],
                    focal_length_mm=float(self.focal_length_mm) if self.focal_length_mm > 0.0 else None,
                    sensor_width_mm=self.sensor_width_mm, ortho=self.ortho,
                )
                if not solved["ok"]: self.report({"ERROR"}, "Could not solve camera pose from supplied landmarks"); return {"CANCELLED"}
                cam = apply_solved_camera(context.scene, solved, name=self.camera_name, image_path=self.image_path.strip() or None,
                                          background_alpha=self.background_alpha, set_active=self.set_active,
                                          match_render_aspect=self.match_render_aspect)
            except Exception as exc:
                self.report({"ERROR"}, str(exc)); return {"CANCELLED"}
            _LAST_CHECK_RECEIPT.clear()
            _LAST_CHECK_RECEIPT.update({"camera": cam.name, "solved": solved,
                                        "aspect_mismatch": solved.get("aspect_mismatch", False),
                                        "aspect_warning": solved.get("aspect_warning", "")})
            if solved.get("aspect_mismatch"): self.report({"WARNING"}, solved["aspect_warning"])
            self.report({"INFO"}, f"Aligned {cam.name} (RMSE {solved['reprojection_rmse_px']:.2f} px, {solved.get('quality', 'POOR')}, roll {solved['roll_deg']:.1f} deg)")
            return {"FINISHED"}
    return ANGELO_OT_reference_camera_check

ANGELO_OT_reference_camera_check = _define_operator()
CLASSES = (ANGELO_OT_reference_camera_check,) if ANGELO_OT_reference_camera_check is not None else ()

def register():
    if CLASSES: import bpy; [bpy.utils.register_class(c) for c in CLASSES]
def unregister():
    if CLASSES: import bpy; [bpy.utils.unregister_class(c) for c in reversed(CLASSES)]
