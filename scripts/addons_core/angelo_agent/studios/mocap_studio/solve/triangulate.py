# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Multi-phone camera undistortion, all-pairs DLT triangulation & Huber LM with constant bone lengths.

With 2–4 phones there are at most C(4, 2) = 6 pairs, so we test ALL camera pairs deterministically
(no RANSAC nondeterminism), enforce positive depth in both cameras and ray convergence angle
>= ``min_ray_angle_deg`` (default 5 deg), then refine with Huber-weighted Levenberg-Marquardt and
optional constant bone-length soft constraints across the sequence.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class CameraView:
    """Calibrated pinhole camera with Brown-Conrady radial/tangential distortion."""

    cam_id: str
    K: np.ndarray            # (3, 3) intrinsics
    R: np.ndarray            # (3, 3) world -> camera rotation
    t: np.ndarray            # (3,) world -> camera translation (X_cam = R @ X_world + t)
    dist: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)  # (k1, k2, p1, p2)

    @property
    def center_world(self) -> np.ndarray:
        return -self.R.T @ self.t

    @property
    def proj_matrix(self) -> np.ndarray:
        rt = np.hstack((self.R, self.t.reshape(3, 1)))
        return self.K @ rt


def undistort_pixel(uv: np.ndarray, K: np.ndarray, dist: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)) -> np.ndarray:
    """Remove Brown-Conrady distortion ``(k1, k2, p1, p2[, k3])`` via damped 2D Newton-Raphson."""
    fx, fy = float(K[0, 0]), float(K[1, 1])
    cx, cy = float(K[0, 2]), float(K[1, 2])
    xd = (float(uv[0]) - cx) / max(1e-9, fx)
    yd = (float(uv[1]) - cy) / max(1e-9, fy)
    d = tuple(float(c) for c in dist)
    k1 = d[0] if len(d) > 0 else 0.0
    k2 = d[1] if len(d) > 1 else 0.0
    p1 = d[2] if len(d) > 2 else 0.0
    p2 = d[3] if len(d) > 3 else 0.0
    k3 = d[4] if len(d) > 4 else 0.0
    if abs(k1) + abs(k2) + abs(p1) + abs(p2) + abs(k3) < 1e-12:
        return np.array((xd, yd), dtype=np.float64)
    x, y = xd, yd
    for _ in range(20):
        r2 = x * x + y * y
        r4 = r2 * r2
        rad = 1.0 + k1 * r2 + k2 * r4 + k3 * r4 * r2
        drad_dr2 = k1 + 2.0 * k2 * r2 + 3.0 * k3 * r4
        fx_v = x * rad + 2.0 * p1 * x * y + p2 * (r2 + 2.0 * x * x) - xd
        fy_v = y * rad + p1 * (r2 + 2.0 * y * y) + 2.0 * p2 * x * y - yd
        if fx_v * fx_v + fy_v * fy_v < 1e-20:
            break
        j00 = rad + 2.0 * x * x * drad_dr2 + 2.0 * p1 * y + 6.0 * p2 * x
        j01 = 2.0 * x * y * drad_dr2 + 2.0 * p1 * x + 2.0 * p2 * y
        j10 = 2.0 * x * y * drad_dr2 + 2.0 * p1 * x + 2.0 * p2 * y
        j11 = rad + 2.0 * y * y * drad_dr2 + 6.0 * p1 * y + 2.0 * p2 * x
        det = j00 * j11 - j01 * j10
        if not math.isfinite(det) or abs(det) < 1e-9:
            break
        dx = (j11 * fx_v - j01 * fy_v) / det
        dy = (-j10 * fx_v + j00 * fy_v) / det
        # Clamp single Newton jump for folded wide-angle lenses
        step_n = math.hypot(dx, dy)
        if step_n > 0.5:
            scale = 0.5 / step_n
            dx *= scale
            dy *= scale
        x -= dx
        y -= dy
        if step_n < 1e-10:
            break
    return np.array((x, y), dtype=np.float64)


def _dlt_pair(cam_a: CameraView, xy_a: np.ndarray, cam_b: CameraView, xy_b: np.ndarray) -> np.ndarray | None:
    """Linear DLT triangulation in normalized camera coordinates ``xy = (x, y)``."""
    pa = np.hstack((cam_a.R, cam_a.t.reshape(3, 1)))
    pb = np.hstack((cam_b.R, cam_b.t.reshape(3, 1)))
    a_mat = np.vstack((
        xy_a[0] * pa[2] - pa[0],
        xy_a[1] * pa[2] - pa[1],
        xy_b[0] * pb[2] - pb[0],
        xy_b[1] * pb[2] - pb[1],
    ))
    _, _, vt = np.linalg.svd(a_mat)
    xh = vt[-1]
    if abs(xh[3]) < 1e-9 or not np.all(np.isfinite(xh)):
        return None
    return xh[:3] / xh[3]


def _ray_angle_deg(cam_a: CameraView, cam_b: CameraView, pt_w: np.ndarray) -> float:
    va = pt_w - cam_a.center_world
    vb = pt_w - cam_b.center_world
    na, nb = float(np.linalg.norm(va)), float(np.linalg.norm(vb))
    if na < 1e-9 or nb < 1e-9:
        return 0.0
    cos_ang = max(-1.0, min(1.0, float(np.dot(va, vb) / (na * nb))))
    return math.degrees(math.acos(cos_ang))


def _project_undistorted_px(cam: CameraView, pt_w: np.ndarray) -> tuple[np.ndarray, float]:
    xc = cam.R @ pt_w + cam.t
    z = float(xc[2])
    if z <= 1e-6:
        return np.array((1e9, 1e9), dtype=np.float64), z
    uv = np.array((
        cam.K[0, 0] * (xc[0] / z) + cam.K[0, 2],
        cam.K[1, 1] * (xc[1] / z) + cam.K[1, 2],
    ), dtype=np.float64)
    return uv, z


def _huber_cost(res_px: float, delta: float) -> float:
    a = abs(res_px)
    return 0.5 * a * a if a <= delta else delta * (a - 0.5 * delta)


def triangulate_point_multiview(
    cameras: list[CameraView],
    observations_uv: list[np.ndarray | None],
    confidences: list[float] | None = None,
    *,
    min_ray_angle_deg: float = 5.0,
    huber_delta_px: float = 4.0,
    lm_iters: int = 8,
) -> tuple[np.ndarray | None, float, int]:
    """Deterministic all-pairs DLT + Huber-weighted LM triangulation for one 3D joint.

    Returns ``(point_world_3_or_None, mean_reproj_err_px, views_used)``.
    """
    valid_views: list[tuple[CameraView, np.ndarray, np.ndarray, float]] = []
    for idx, (cam, uv) in enumerate(zip(cameras, observations_uv)):
        if uv is None:
            continue
        cf = 1.0 if confidences is None else float(confidences[idx])
        if cf <= 0.05 or not np.all(np.isfinite(uv)):
            continue
        xy_norm = undistort_pixel(uv, cam.K, cam.dist)
        uv_undist = np.array((
            cam.K[0, 0] * xy_norm[0] + cam.K[0, 2],
            cam.K[1, 1] * xy_norm[1] + cam.K[1, 2],
        ), dtype=np.float64)
        valid_views.append((cam, xy_norm, uv_undist, cf))

    m = len(valid_views)
    if m < 2:
        return None, float("inf"), 0

    best_pt = None
    best_cost = float("inf")
    for i in range(m):
        cam_i, xy_i, _, _ = valid_views[i]
        for j in range(i + 1, m):
            cam_j, xy_j, _, _ = valid_views[j]
            cand = _dlt_pair(cam_i, xy_i, cam_j, xy_j)
            if cand is None:
                continue
            # Require positive depth in both generating views AND sufficient parallax angle
            _, zi = _project_undistorted_px(cam_i, cand)
            _, zj = _project_undistorted_px(cam_j, cand)
            if zi <= 1e-4 or zj <= 1e-4:
                continue
            if _ray_angle_deg(cam_i, cam_j, cand) < float(min_ray_angle_deg):
                continue
            cost = 0.0
            for cam_k, _, uv_k, cf_k in valid_views:
                pred_uv, zk = _project_undistorted_px(cam_k, cand)
                err = float(np.linalg.norm(pred_uv - uv_k)) if zk > 1e-4 else 100.0
                cost += cf_k * _huber_cost(err, huber_delta_px)
            if cost < best_cost:
                best_cost = cost
                best_pt = cand

    if best_pt is None:
        return None, float("inf"), 0

    # Redescending Huber/Tukey-weighted Levenberg-Marquardt refinement with cost acceptance
    def _eval_huber(pt: np.ndarray) -> float:
        tot = 0.0
        for cam_k, _, uv_k, cf_k in valid_views:
            pred_uv, zk = _project_undistorted_px(cam_k, pt)
            err = float(np.linalg.norm(pred_uv - uv_k)) if zk > 1e-4 else 100.0
            tot += cf_k * _huber_cost(min(err, outlier_cut * 2.0), huber_delta_px)
        return tot

    x = best_pt.copy()
    lam = 1e-3
    outlier_cut = max(12.0, 5.0 * float(huber_delta_px))
    cur_cost = _eval_huber(x)
    for _ in range(max(1, int(lm_iters))):
        jtj = np.zeros((3, 3), dtype=np.float64)
        jtr = np.zeros(3, dtype=np.float64)
        inlier_terms = []
        all_terms = []
        for cam_k, _, uv_k, cf_k in valid_views:
            xc = cam_k.R @ x + cam_k.t
            z = float(xc[2])
            if z <= 1e-4:
                continue
            fx, fy = float(cam_k.K[0, 0]), float(cam_k.K[1, 1])
            pred = np.array((fx * xc[0] / z + cam_k.K[0, 2], fy * xc[1] / z + cam_k.K[1, 2]), dtype=np.float64)
            r = pred - uv_k
            err = float(np.linalg.norm(r))
            w = cf_k * (1.0 if err <= huber_delta_px else (huber_delta_px / max(1e-9, err)))
            j_xc = np.array((
                (fx / z, 0.0, -fx * xc[0] / (z * z)),
                (0.0, fy / z, -fy * xc[1] / (z * z)),
            ), dtype=np.float64)
            jac = j_xc @ cam_k.R
            term = (w, jac, r, err)
            all_terms.append(term)
            if err <= outlier_cut:
                inlier_terms.append(term)
        use_terms = inlier_terms if len(inlier_terms) >= 2 else all_terms
        if not use_terms:
            break
        for w, jac, r, _err in use_terms:
            jtj += w * (jac.T @ jac)
            jtr += w * (jac.T @ r)
        try:
            step = -np.linalg.solve(jtj + lam * np.eye(3), jtr)
        except np.linalg.LinAlgError:
            break
        if not np.all(np.isfinite(step)):
            break
        x_new = x + step
        new_cost = _eval_huber(x_new)
        if new_cost <= cur_cost + 1e-9:
            x = x_new
            cur_cost = new_cost
            lam = max(1e-6, lam * 0.5)
            if float(np.linalg.norm(step)) < 1e-6:
                break
        else:
            lam = min(1e6, lam * 4.0)

    errs = []
    for cam_k, _, uv_k, _ in valid_views:
        pred_uv, zk = _project_undistorted_px(cam_k, x)
        if zk > 1e-4:
            errs.append(float(np.linalg.norm(pred_uv - uv_k)))
    mean_err = float(np.mean(errs)) if errs else float("inf")
    return x, round(mean_err, 4), len(errs)


def enforce_constant_bone_lengths(
    points_3d: np.ndarray,
    valid: np.ndarray,
    bone_edges: list[tuple[int, int]],
    *,
    iterations: int = 4,
) -> tuple[np.ndarray, dict[tuple[int, int], float]]:
    """Project triangulated 3D skeleton sequence ``(F, J, 3)`` toward median constant bone lengths."""
    pts = np.asarray(points_3d, dtype=np.float64).copy()
    val = np.asarray(valid, dtype=bool)
    n_frames = pts.shape[0]
    target_lengths: dict[tuple[int, int], float] = {}

    for p, c in bone_edges:
        both = val[:, p] & val[:, c]
        if not np.any(both):
            continue
        lens = np.linalg.norm(pts[both, c] - pts[both, p], axis=-1)
        med = float(np.median(lens))
        if med > 1e-5:
            target_lengths[(p, c)] = med

    for _ in range(max(1, int(iterations))):
        for f in range(n_frames):
            for (p, c), target_l in target_lengths.items():
                if not (val[f, p] and val[f, c]):
                    continue
                d = pts[f, c] - pts[f, p]
                cur = float(np.linalg.norm(d))
                if cur < 1e-7:
                    continue
                # Shift child along edge direction (root-down traversal preserves hip anchor)
                pts[f, c] = pts[f, p] + d * (target_l / cur)

    return pts, target_lengths


def triangulate_sequence(
    cameras: list[CameraView],
    per_cam_uv: np.ndarray,
    per_cam_conf: np.ndarray,
    *,
    bone_edges: list[tuple[int, int]] | None = None,
    min_ray_angle_deg: float = 5.0,
    huber_delta_px: float = 4.0,
) -> tuple[np.ndarray, np.ndarray, dict]:
    """Triangulate synchronized ``(C, F, J, 2)`` tracks across ``C`` phones into ``(F, J, 3)`` metres."""
    uv_arr = np.asarray(per_cam_uv, dtype=np.float64)
    cf_arr = np.asarray(per_cam_conf, dtype=np.float64)
    n_cams, n_frames, n_joints, _ = uv_arr.shape
    pts3d = np.full((n_frames, n_joints, 3), np.nan, dtype=np.float64)
    val = np.zeros((n_frames, n_joints), dtype=bool)
    errs: list[float] = []

    for f in range(n_frames):
        for j in range(n_joints):
            obs = [uv_arr[c, f, j] if cf_arr[c, f, j] > 0.05 else None for c in range(n_cams)]
            confs = [float(cf_arr[c, f, j]) for c in range(n_cams)]
            pt, err_px, used = triangulate_point_multiview(
                cameras, obs, confs,
                min_ray_angle_deg=min_ray_angle_deg,
                huber_delta_px=huber_delta_px,
            )
            if pt is not None and used >= 2:
                pts3d[f, j] = pt
                val[f, j] = True
                errs.append(err_px)

    bone_lens = {}
    if bone_edges:
        pts3d, bone_lens = enforce_constant_bone_lengths(pts3d, val, bone_edges)

    return pts3d, val, {
        "frames": int(n_frames),
        "joints": int(n_joints),
        "cameras": int(n_cams),
        "valid_ratio": round(float(np.mean(val)), 4) if val.size else 0.0,
        "mean_reproj_px": round(float(np.mean(errs)), 3) if errs else 0.0,
        "bone_lengths_solved": len(bone_lens),
    }


def triangulate_multi_actor_sequence(
    cameras: list[CameraView],
    actors_per_cam: dict[str, tuple[np.ndarray, np.ndarray]],
    *,
    bone_edges: list[tuple[int, int]] | None = None,
    min_ray_angle_deg: float = 5.0,
    huber_delta_px: float = 4.0,
) -> dict[str, tuple[np.ndarray, np.ndarray, dict]]:
    """Triangulate multi-person synchronized multi-phone tracks -> ``{actor_id: (pts3d, valid, stats)}``."""
    out: dict[str, tuple[np.ndarray, np.ndarray, dict]] = {}
    for actor_id, (per_cam_uv, per_cam_conf) in actors_per_cam.items():
        pts3d, val, stats = triangulate_sequence(
            cameras,
            per_cam_uv,
            per_cam_conf,
            bone_edges=bone_edges,
            min_ray_angle_deg=min_ray_angle_deg,
            huber_delta_px=huber_delta_px,
        )
        out[str(actor_id)] = (pts3d, val, stats)
    return out


def solve_multiview_multiperson_tto(*args, **kwargs):
    """Convenience entry point for full clean-room S0-S8 multi-person TTO solver."""
    from .tto_pipeline import solve_multiview_multiperson_tto as _run
    return _run(*args, **kwargs)
