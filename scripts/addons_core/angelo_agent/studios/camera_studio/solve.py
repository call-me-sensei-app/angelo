# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 1/2/3-point vanishing-point perspective camera solver (zero bpy imports, cross-platform)."""

from __future__ import annotations

import math
import numpy as np


def _line_homogeneous(p0, p1):
    """Return normalized homogeneous line ``l = (a, b, c)`` with ``a^2 + b^2 = 1`` through ``p0 -> p1``."""
    x0, y0 = float(p0[0]), float(p0[1])
    x1, y1 = float(p1[0]), float(p1[1])
    a = y0 - y1
    b = x1 - x0
    norm = math.hypot(a, b)
    if norm < 1e-9:
        raise ValueError(f"Degenerate zero-length vanishing line: {p0} -> {p1}")
    c = x0 * y1 - x1 * y0
    return np.array([a / norm, b / norm, c / norm], dtype=np.float64)


def fit_vanishing_point_homogeneous(segments, width, height):
    """Fit homogeneous vanishing point ``v = (x, y, w)`` in pixel coordinates via Hartley-normalized SVD."""
    if len(segments) < 2:
        raise ValueError("Each vanishing axis requires at least 2 line segments")
    s = float(max(width, height, 1.0))
    cx0, cy0 = 0.5 * float(width), 0.5 * float(height)
    # Normalize pixel coords to ~[-1, 1] for numerically stable SVD even for near-parallel lines!
    T = np.array([[1.0 / s, 0.0, -cx0 / s], [0.0, 1.0 / s, -cy0 / s], [0.0, 0.0, 1.0]], dtype=np.float64)
    T_inv = np.array([[s, 0.0, cx0], [0.0, s, cy0], [0.0, 0.0, 1.0]], dtype=np.float64)
    rows = []
    for seg in segments:
        p0n = T @ np.array([float(seg["p0"][0]), float(seg["p0"][1]), 1.0], dtype=np.float64)
        p1n = T @ np.array([float(seg["p1"][0]), float(seg["p1"][1]), 1.0], dtype=np.float64)
        ln = _line_homogeneous(p0n[:2], p1n[:2])
        wt = math.sqrt(max(0.05, float(seg.get("weight", 1.0))))
        rows.append(ln * wt)
    A = np.vstack(rows)
    _u, _svals, vt = np.linalg.svd(A)
    vn = vt[-1]
    v = T_inv @ vn
    # Normalize ||(v_x/s, v_y/s, w)|| == 1 without ever dividing by w!
    scale_norm = math.sqrt((v[0] / s) ** 2 + (v[1] / s) ** 2 + v[2] ** 2)
    if scale_norm < 1e-12:
        raise ValueError("Degenerate vanishing point fit")
    v = v / scale_norm
    if v[2] < 0.0:
        v = -v
    return v


def _point_to_line_perp_px(vp_h, p0, p1):
    """Perpendicular pixel distance from line endpoints to the ray connecting midpoint to homogeneous VP."""
    mid = 0.5 * (np.asarray(p0, dtype=np.float64) + np.asarray(p1, dtype=np.float64))
    # Homogeneous line through midpoint and vp_h: l = cross([mid_x, mid_y, 1], vp_h)
    m_h = np.array([mid[0], mid[1], 1.0], dtype=np.float64)
    l_ray = np.cross(m_h, vp_h)
    denom = math.hypot(float(l_ray[0]), float(l_ray[1]))
    if denom < 1e-12:
        return 0.0
    d0 = abs(float(l_ray[0] * p0[0] + l_ray[1] * p0[1] + l_ray[2])) / denom
    d1 = abs(float(l_ray[0] * p1[0] + l_ray[1] * p1[1] + l_ray[2])) / denom
    return 0.5 * (d0 + d1)


def _orthocenter_2d(v0, v1, v2):
    """Exact orthocenter of triangle (v0, v1, v2) in 2D; raises ValueError if nearly collinear."""
    x0, y0 = float(v0[0]), float(v0[1])
    x1, y1 = float(v1[0]), float(v1[1])
    x2, y2 = float(v2[0]), float(v2[1])
    A = np.array([[x2 - x1, y2 - y1], [x0 - x2, y0 - y2]], dtype=np.float64)
    det = float(np.linalg.det(A))
    if abs(det) < 1e-6:
        raise ValueError("Vanishing points are nearly collinear; cannot determine orthocenter")
    b = np.array([
        x0 * (x2 - x1) + y0 * (y2 - y1),
        x1 * (x0 - x2) + y1 * (y0 - y2),
    ], dtype=np.float64)
    pp = np.linalg.solve(A, b)
    return float(pp[0]), float(pp[1])


def _focal_sq_from_pair(v1, v2, cx, cy):
    """Exact homogeneous ``f^2 = -((x1-cx*w1)(x2-cx*w2) + (y1-cy*w1)(y2-cy*w2)) / (w1*w2)``."""
    w1, w2 = float(v1[2]), float(v2[2])
    if abs(w1) < 1e-4 or abs(w2) < 1e-4:
        return None
    dx1, dy1 = float(v1[0]) - cx * w1, float(v1[1]) - cy * w1
    dx2, dy2 = float(v2[0]) - cx * w2, float(v2[1]) - cy * w2
    return -((dx1 * dx2 + dy1 * dy2) / (w1 * w2))


def _project_so3(M):
    u, _s, vt = np.linalg.svd(M)
    R = u @ vt
    if float(np.linalg.det(R)) < 0.0:
        u[:, -1] *= -1.0
        R = u @ vt
    return R


def _rodrigues(w):
    theta = float(np.linalg.norm(w))
    K = np.array([[0.0, -w[2], w[1]], [w[2], 0.0, -w[0]], [-w[1], w[0], 0.0]], dtype=np.float64)
    if theta < 1e-8:
        return np.eye(3, dtype=np.float64) + K + 0.5 * (K @ K)
    return np.eye(3, dtype=np.float64) + (math.sin(theta) / theta) * K + ((1.0 - math.cos(theta)) / (theta * theta)) * (K @ K)


def _rot_to_euler_xyz(R):
    ey = math.asin(max(-1.0, min(1.0, -float(R[2, 0]))))
    if abs(math.cos(ey)) > 1e-6:
        ex = math.atan2(float(R[2, 1]), float(R[2, 2]))
        ez = math.atan2(float(R[1, 0]), float(R[0, 0]))
    else:
        ex = math.atan2(-float(R[1, 2]), float(R[1, 1]))
        ez = 0.0
    return [float(ex), float(ey), float(ez)]


def _axis_arrow_sign(segments, vp_h, cx, cy, f_px):
    """Resolve exact +1/-1 direction of a vanishing axis from the user's drawn segment arrows ``p0 -> p1``."""
    d_raw = _vp_to_cam_dir(vp_h, cx, cy, f_px)
    w = float(vp_h[2])
    votes = 0.0
    for seg in segments:
        p0 = np.asarray(seg["p0"], dtype=np.float64)
        p1 = np.asarray(seg["p1"], dtype=np.float64)
        dp = p1 - p0
        if abs(w) >= 1e-4:
            vp2 = np.array([float(vp_h[0]) / w, float(vp_h[1]) / w], dtype=np.float64)
            # If p0 -> p1 points toward the finite VP in image space, the 3D axis recedes away from camera (d_cam.z < 0).
            # Since d_raw has d_raw.z < 0 when w > 0, toward > 0 agrees with +d_raw!
            to_vp = vp2 - 0.5 * (p0 + p1)
            toward = float(np.dot(dp, to_vp))
            votes += toward * (1.0 if d_raw[2] < 0.0 else -1.0)
        else:
            # VP at infinity: image direction matches (d_raw.x, -d_raw.y) directly
            img_dir = np.array([d_raw[0], -d_raw[1]], dtype=np.float64)
            votes += float(np.dot(dp, img_dir))
    return -1.0 if votes < 0.0 else 1.0


def _vp_to_cam_dir(vp_h, cx, cy, f_px):
    """Map homogeneous pixel VP (top-left origin, Y-down) to unit direction in Blender camera space (+X right, +Y up, -Z forward)."""
    w = float(vp_h[2])
    dx = float(vp_h[0]) - cx * w
    dy = -(float(vp_h[1]) - cy * w)
    dz = -f_px * w
    vec = np.array([dx, dy, dz], dtype=np.float64)
    n = float(np.linalg.norm(vec))
    if n < 1e-12:
        raise ValueError("Degenerate vanishing point direction")
    return vec / n


def _cam_dir_to_vp_h(d_cam, cx, cy, f_px):
    """Inverse of ``_vp_to_cam_dir``: Blender camera-space unit axis direction -> homogeneous pixel VP."""
    w = -float(d_cam[2])
    x = f_px * float(d_cam[0]) + cx * w
    y = -f_px * float(d_cam[1]) + cy * w
    return np.array([x, y, w], dtype=np.float64)


def _lm_refine_camera(R_c2w, f_px, cx, cy, lines, optimize_f=True):
    """Small damped Levenberg-Marquardt refinement minimizing perpendicular pixel line residuals."""
    R = R_c2w.copy()
    f = float(f_px)
    lam = 1e-2

    def _residuals(R_cur, f_cur):
        R_w2c = R_cur.T
        axis_cols = {"X": R_w2c[:, 0], "Y": R_w2c[:, 1], "Z": R_w2c[:, 2]}
        vps = {ax: _cam_dir_to_vp_h(col, cx, cy, f_cur) for ax, col in axis_cols.items()}
        errs = np.empty(len(lines), dtype=np.float64)
        for i, seg in enumerate(lines):
            wt = math.sqrt(max(0.05, float(seg.get("weight", 1.0))))
            errs[i] = wt * _point_to_line_perp_px(vps[seg["axis"]], seg["p0"], seg["p1"])
        return errs

    r0 = _residuals(R, f)
    cost0 = float(np.dot(r0, r0))
    n_params = 4 if optimize_f else 3
    eps = 1e-4

    for _ in range(18):
        J = np.zeros((len(lines), n_params), dtype=np.float64)
        for k in range(3):
            dw = np.zeros(3, dtype=np.float64)
            dw[k] = eps
            r_p = _residuals(R @ _rodrigues(dw), f)
            J[:, k] = (r_p - r0) / eps
        if optimize_f:
            df = max(1e-2, f * 1e-4)
            r_f = _residuals(R, f + df)
            J[:, 3] = (r_f - r0) / df
        JTJ = J.T @ J
        g = J.T @ r0
        diag = np.maximum(np.diag(JTJ), 1e-6)
        try:
            step = -np.linalg.solve(JTJ + lam * np.diag(diag), g)
        except np.linalg.LinAlgError:
            break
        R_try = _project_so3(R @ _rodrigues(step[:3]))
        f_try = float(np.clip(f + step[3], 50.0, 50000.0)) if optimize_f else f
        r_try = _residuals(R_try, f_try)
        cost_try = float(np.dot(r_try, r_try))
        if cost_try < cost0:
            R, f, r0, cost0 = R_try, f_try, r_try, cost_try
            lam = max(1e-5, lam * 0.5)
            if float(np.linalg.norm(step[:3])) < 1e-6 and (not optimize_f or abs(step[3]) < 1e-3):
                break
        else:
            lam = min(1e4, lam * 4.0)

    # Estimate focal uncertainty sigma_f from Gauss-Newton covariance if f was optimized
    sigma_f_px = None
    if optimize_f and len(lines) > n_params:
        dof = max(1, len(lines) - n_params)
        s2 = cost0 / float(dof)
        try:
            cov = np.linalg.pinv(J.T @ J + 1e-9 * np.eye(n_params)) * s2
            sigma_f_px = math.sqrt(max(0.0, float(cov[3, 3])))
        except Exception:
            sigma_f_px = None
    return R, f, sigma_f_px


def pixel_to_world_ray(px, py, R_c2w, cam_pos, f_px, cx, cy):
    """Unproject top-left pixel ``(px, py)`` into unit world-space ray ``(origin, direction)``."""
    d_cam = np.array([(float(px) - cx) / f_px, -(float(py) - cy) / f_px, -1.0], dtype=np.float64)
    d_cam /= max(1e-12, float(np.linalg.norm(d_cam)))
    d_world = R_c2w @ d_cam
    d_world /= max(1e-12, float(np.linalg.norm(d_world)))
    return np.asarray(cam_pos, dtype=np.float64), d_world


def intersect_ray_floor(origin, direction, floor_z=0.0):
    """Intersect world ray with horizontal floor ``z = floor_z``; returns 3D point or raises ValueError."""
    dz = float(direction[2])
    if abs(dz) < 1e-7:
        raise ValueError("Ray is parallel to the floor plane")
    t = (float(floor_z) - float(origin[2])) / dz
    if t <= 0.0:
        raise ValueError("Ray points above the horizon and does not intersect the floor plane in front of the camera")
    return origin + t * direction


def solve_perspective_camera(
    lines,
    image_width_px,
    image_height_px,
    *,
    sensor_width_mm=36.0,
    focal_mm=None,
    principal_point_px=None,
    axis_signs=(1, 1, 1),
    camera_height_m=1.6,
    reference=None,
):
    """Solve 1/2/3-point perspective camera intrinsics, rotation, shift, floor scale & residual metrics."""
    w = float(image_width_px)
    h = float(image_height_px)
    sw = float(sensor_width_mm)
    if w <= 0 or h <= 0:
        raise ValueError("Image width and height must be positive")
    if not lines:
        raise ValueError("At least 2 vanishing lines are required")

    by_axis = {"X": [], "Y": [], "Z": []}
    for idx, seg in enumerate(lines):
        ax = str(seg.get("axis") or "").upper()
        if ax not in by_axis:
            raise ValueError(f"Line {idx} has invalid axis {ax!r}; expected X, Y, or Z")
        by_axis[ax].append((idx, seg))

    active_axes = [ax for ax in ("X", "Y", "Z") if len(by_axis[ax]) >= 2]
    if not active_axes:
        raise ValueError("Provide at least 2 line segments sharing a vanishing axis (X, Y, or Z)")

    warnings = []
    vps = {}
    finite_axes = []
    for ax in active_axes:
        vp = fit_vanishing_point_homogeneous([s for _, s in by_axis[ax]], w, h)
        vps[ax] = vp
        if abs(float(vp[2])) < 1e-4:
            warnings.append({"code": "VP_NEAR_INFINITY", "axis": ax})
        else:
            finite_axes.append(ax)

    cx, cy = (float(principal_point_px[0]), float(principal_point_px[1])) if principal_point_px else (0.5 * w, 0.5 * h)
    mode = "2PT"
    optimize_f = focal_mm is None

    if len(finite_axes) == 3 and principal_point_px is None:
        v2d = {ax: np.array([vps[ax][0] / vps[ax][2], vps[ax][1] / vps[ax][2]], dtype=np.float64) for ax in ("X", "Y", "Z")}
        try:
            ocx, ocy = _orthocenter_2d(v2d["X"], v2d["Y"], v2d["Z"])
            # Reject obtuse/degenerate VP triangles whose orthocenter sits wildly outside the sensor frame
            if abs(ocx - 0.5 * w) <= 0.75 * w and abs(ocy - 0.5 * h) <= 0.75 * h:
                cx, cy = ocx, ocy
                mode = "3PT"
            else:
                warnings.append({"code": "OBTUSE_VP_TRIANGLE_CENTER_PP_FALLBACK", "axes": list(finite_axes)})
                mode = "2PT"
        except ValueError:
            warnings.append({"code": "COLLINEAR_VPS_FALLBACK_2PT", "axes": list(finite_axes)})
            mode = "2PT"

    if focal_mm is not None:
        f_px = float(focal_mm) * w / sw
        if len(finite_axes) < 2:
            mode = "1PT"
    elif len(finite_axes) >= 2:
        pairs = []
        for i in range(len(finite_axes)):
            for j in range(i + 1, len(finite_axes)):
                a1, a2 = finite_axes[i], finite_axes[j]
                fsq = _focal_sq_from_pair(vps[a1], vps[a2], cx, cy)
                if fsq is not None:
                    pairs.append((a1, a2, fsq))
        pos = [p for p in pairs if p[2] > 0.0]
        if not pos:
            bad_axes = [f"{a1}-{a2}" for a1, a2, _ in pairs]
            raise ValueError(
                f"Conflicting vanishing lines yield non-positive f^2 for axis pairs {bad_axes}; "
                "check line endpoints or switch to 1-point mode with explicit focal_mm"
            )
        f_px = math.sqrt(float(np.median([p[2] for p in pos])))
    else:
        raise ValueError(
            f"Focal length is unobservable in 1-point / near-infinity configuration (finite_axes={finite_axes}); "
            "provide explicit focal_mm"
        )

    # Assemble camera-space world basis vectors (columns of R_w2c), resolving signs from user's drawn line arrows p0 -> p1
    signs = {"X": 1.0 if int(axis_signs[0]) >= 0 else -1.0,
             "Y": 1.0 if int(axis_signs[1]) >= 0 else -1.0,
             "Z": 1.0 if int(axis_signs[2]) >= 0 else -1.0}
    cam_dirs = {}
    for ax in active_axes:
        arrow_s = _axis_arrow_sign([s for _, s in by_axis[ax]], vps[ax], cx, cy, f_px)
        cam_dirs[ax] = _vp_to_cam_dir(vps[ax], cx, cy, f_px) * arrow_s * signs[ax]

    if len(active_axes) == 1:
        # 1-point perspective: single horizontal axis along VP, world Z = camera +Y (level horizon)
        ax0 = active_axes[0]
        d0 = cam_dirs[ax0]
        if ax0 == "Z":
            z_c = d0
            x_c = np.cross(np.array([0.0, 0.0, -1.0]), z_c)
            if float(np.linalg.norm(x_c)) < 1e-6:
                x_c = np.array([1.0, 0.0, 0.0])
            x_c /= float(np.linalg.norm(x_c))
            y_c = np.cross(z_c, x_c)
        else:
            z_c = np.array([0.0, 1.0, 0.0], dtype=np.float64) * signs["Z"]
            if ax0 == "Y":
                y_c = d0
                x_c = np.cross(y_c, z_c)
                x_c /= max(1e-9, float(np.linalg.norm(x_c)))
                z_c = np.cross(x_c, y_c)
            else:
                x_c = d0
                y_c = np.cross(z_c, x_c)
                y_c /= max(1e-9, float(np.linalg.norm(y_c)))
                z_c = np.cross(x_c, y_c)
        R_w2c = _project_so3(np.column_stack([x_c, y_c, z_c]))
    elif len(active_axes) == 2:
        a0, a1 = active_axes[0], active_axes[1]
        missing = next(ax for ax in ("X", "Y", "Z") if ax not in cam_dirs)
        d0, d1 = cam_dirs[a0], cam_dirs[a1]
        if missing == "Z":
            d2 = np.cross(d0, d1)
            # Ensure world +Z points upward in image (+Y camera space) unless user explicitly flipped Z
            if d2[1] * signs["Z"] < 0.0:
                d1 = -d1
                d2 = np.cross(d0, d1)
            cols = {"X": d0 if a0 == "X" else d1, "Y": d1 if a1 == "Y" else d0, "Z": d2}
        elif missing == "Y":
            dz_c = cam_dirs["Z"].copy()
            if dz_c[1] * signs["Z"] < 0.0:
                dz_c = -dz_c
            d2 = np.cross(dz_c, cam_dirs["X"])
            if float(np.linalg.norm(d2)) < 1e-6:
                raise ValueError("X and Z vanishing directions are collinear")
            cols = {"X": cam_dirs["X"], "Y": d2, "Z": dz_c}
        else:
            dz_c = cam_dirs["Z"].copy()
            if dz_c[1] * signs["Z"] < 0.0:
                dz_c = -dz_c
            d2 = np.cross(cam_dirs["Y"], dz_c)
            if float(np.linalg.norm(d2)) < 1e-6:
                raise ValueError("Y and Z vanishing directions are collinear")
            cols = {"X": d2, "Y": cam_dirs["Y"], "Z": dz_c}
        R_w2c = _project_so3(np.column_stack([cols["X"], cols["Y"], cols["Z"]]))
    else:
        dx_c, dy_c, dz_c = cam_dirs["X"].copy(), cam_dirs["Y"].copy(), cam_dirs["Z"].copy()
        # Ensure world +Z points upward in camera space (+Y) unless user explicitly flipped Z sign
        if dz_c[1] * signs["Z"] < 0.0:
            dz_c = -dz_c
        M = np.column_stack([dx_c, dy_c, dz_c])
        if float(np.linalg.det(M)) < 0.0:
            M[:, 1] *= -1.0
            warnings.append({"code": "HANDEDNESS_SIGN_ADJUSTED", "axis": "Y"})
        R_w2c = _project_so3(M)

    R_c2w = R_w2c.T
    if len(active_axes) >= 2:
        R_c2w, f_px, sigma_f_px = _lm_refine_camera(R_c2w, f_px, cx, cy, lines, optimize_f=optimize_f)
    else:
        sigma_f_px = None

    # Per-line pixel residuals using final refined camera
    R_w2c = R_c2w.T
    final_vps = {
        "X": _cam_dir_to_vp_h(R_w2c[:, 0], cx, cy, f_px),
        "Y": _cam_dir_to_vp_h(R_w2c[:, 1], cx, cy, f_px),
        "Z": _cam_dir_to_vp_h(R_w2c[:, 2], cx, cy, f_px),
    }
    per_line_px = []
    for seg in lines:
        per_line_px.append(round(float(_point_to_line_perp_px(final_vps[seg["axis"]], seg["p0"], seg["p1"])), 4))
    rms_px = math.sqrt(float(np.mean(np.square(per_line_px)))) if per_line_px else 0.0
    worst_idx = int(np.argmax(per_line_px)) if per_line_px else -1

    # Camera location: start with camera_height_m above floor (0, 0, Z), optionally scale via metric reference edge
    cam_pos = np.array([0.0, 0.0, float(camera_height_m)], dtype=np.float64)
    scale_calibrated = False
    if reference is not None:
        rp0, rp1 = reference["p0"], reference["p1"]
        ref_len = float(reference["length_m"])
        ref_ax = str(reference.get("axis") or "Z").upper()
        _, d0 = pixel_to_world_ray(rp0[0], rp0[1], R_c2w, cam_pos, f_px, cx, cy)
        _, d1 = pixel_to_world_ray(rp1[0], rp1[1], R_c2w, cam_pos, f_px, cx, cy)
        try:
            if ref_ax in ("X", "Y"):
                p0_w = intersect_ray_floor(cam_pos, d0, 0.0)
                p1_w = intersect_ray_floor(cam_pos, d1, 0.0)
                measured_len = float(np.linalg.norm(p1_w - p0_w))
            else:
                # Vertical reference standing at p0 on the floor: find height h where ray1 passes closest to p0_w + [0, 0, h]
                p0_w = intersect_ray_floor(cam_pos, d0, 0.0)
                # Solve min ||(cam_pos + t*d1) - (p0_w + h*e_z)||^2
                A_v = np.column_stack([d1, np.array([0.0, 0.0, -1.0])])
                sol, *_ = np.linalg.lstsq(A_v, p0_w - cam_pos, rcond=None)
                if float(sol[0]) <= 0.0:
                    raise ValueError("Vertical reference ray points behind camera")
                measured_len = abs(float(sol[1]))
            if measured_len > 1e-6:
                scale_factor = ref_len / measured_len
                cam_pos = cam_pos * scale_factor
                scale_calibrated = True
        except ValueError:
            warnings.append({"code": "METRIC_REFERENCE_ABOVE_HORIZON"})

    focal_mm_out = float(f_px * sw / w)
    sigma_mm_out = round(float(sigma_f_px * sw / w), 3) if sigma_f_px is not None else None
    # Blender horizontal shift: negated principal-point offset divided by image width (Y-up!)
    shift_x = -(cx - 0.5 * w) / w
    shift_y = (cy - 0.5 * h) / w

    return {
        "mode": mode,
        "focal_mm": round(focal_mm_out, 3),
        "focal_sigma_mm": sigma_mm_out,
        "focal_px": round(float(f_px), 3),
        "sensor_width_mm": round(sw, 3),
        "sensor_fit": "HORIZONTAL",
        "principal_point_px": [round(cx, 2), round(cy, 2)],
        "shift_x": round(float(shift_x), 5),
        "shift_y": round(float(shift_y), 5),
        "camera_location": [round(float(v), 5) for v in cam_pos],
        "camera_rotation_euler_rad": [round(float(v), 6) for v in _rot_to_euler_xyz(R_c2w)],
        "rotation_matrix_c2w": [[round(float(x), 6) for x in row] for row in R_c2w],
        "rms_px": round(float(rms_px), 4),
        "per_line_px": per_line_px,
        "worst_line": worst_idx,
        "scale_calibrated": scale_calibrated,
        "warnings": warnings,
    }
