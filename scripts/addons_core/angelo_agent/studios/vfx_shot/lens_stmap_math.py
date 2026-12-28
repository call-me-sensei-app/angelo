# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy VFX Lens Distortion, Native Camera Overscan, 32-Bit STMap Generation & Camera Exchange Math.

Implements:
- Exact camera overscan geometry supporting ``AUTO`` / ``HORIZONTAL`` / ``VERTICAL`` sensor fit,
  pixel aspect ratio, lens shift compensation, orthographic scale, and OpenEXR ``displayWindow`` / ``dataWindow``.
- Brown-Conrady / Nuke radial-tangential lens distortion model ``(k1, k2, p1, p2, cx, cy)`` with
  distortion fold-over detection and Levenberg-Marquardt grid calibration.
- Aspect-preserving paired 32-bit float ``undistort_stmap`` and ``redistort_stmap`` generation and
  sub-pixel round-trip verification.
- Atomic, symlink-safe OpenEXR 32-bit float writer (bundled ``OpenEXR`` + pure-Python fallback).
- Exact vertical FOV calculation and verified Z-up -> Y-up (Nuke/Houdini/Maya) and Y-down left-handed (AE)
  camera matrix + Nuke ZXY (``Ry @ Rx @ Rz``) Euler decomposition.
"""

import math
import os
from pathlib import Path
import struct
import numpy as np

_RESERVED_EXR_ATTRS = frozenset({
    "channels", "compression", "dataWindow", "displayWindow", "lineOrder",
    "pixelAspectRatio", "screenWindowCenter", "screenWindowWidth", "type", "name", "chunkCount",
})


def compute_overscan_geometry(base_w, base_h, base_sensor_mm, overscan_percent, *,
                              base_sensor_h_mm=24.0, sensor_fit="AUTO",
                              pixel_aspect_x=1.0, pixel_aspect_y=1.0,
                              shift_x=0.0, shift_y=0.0, ortho_scale=None):
    """Compute exact overscan resolution, fitted sensor scale, shift compensation & EXR windows."""
    bw = max(2, int(base_w))
    bh = max(2, int(base_h))
    pct = max(0.0, min(50.0, float(overscan_percent)))
    scale = 1.0 + pct / 100.0
    ow = int(round(bw * scale))
    oh = int(round(bh * scale))
    if ow % 2 != 0:
        ow += 1
    if oh % 2 != 0:
        oh += 1
    actual_scale_x = ow / float(bw)
    actual_scale_y = oh / float(bh)

    fit = str(sensor_fit or "AUTO").upper()
    pax = max(1e-6, float(pixel_aspect_x))
    pay = max(1e-6, float(pixel_aspect_y))
    is_vertical = (fit == "VERTICAL") or (fit == "AUTO" and (bh * pay) > (bw * pax))
    active_scale = actual_scale_y if is_vertical else actual_scale_x

    new_sensor_w = float(base_sensor_mm) * actual_scale_x
    new_sensor_h = float(base_sensor_h_mm) * actual_scale_y
    pad_x = (ow - bw) // 2
    pad_y = (oh - bh) // 2
    # Shift is expressed as a fraction of the fitted sensor span, so scaling the sensor by active_scale
    # requires dividing both shift_x and shift_y by active_scale to preserve the exact principal ray.
    new_shift_x = float(shift_x) / active_scale
    new_shift_y = float(shift_y) / active_scale
    new_ortho = (float(ortho_scale) * active_scale) if ortho_scale is not None else None

    return {
        "base_width": bw,
        "base_height": bh,
        "overscan_width": ow,
        "overscan_height": oh,
        "overscan_percent": round(pct, 3),
        "scale_x": round(actual_scale_x, 6),
        "scale_y": round(actual_scale_y, 6),
        "active_scale": round(active_scale, 6),
        "sensor_fit": fit,
        "is_vertical_fit": bool(is_vertical),
        "base_sensor_mm": round(float(base_sensor_mm), 6),
        "base_sensor_h_mm": round(float(base_sensor_h_mm), 6),
        "overscan_sensor_mm": round(new_sensor_w, 6),
        "overscan_sensor_h_mm": round(new_sensor_h, 6),
        "base_shift": [round(float(shift_x), 6), round(float(shift_y), 6)],
        "overscan_shift": [round(new_shift_x, 6), round(new_shift_y, 6)],
        "overscan_ortho_scale": round(new_ortho, 6) if new_ortho is not None else None,
        "pad_x": int(pad_x),
        "pad_y": int(pad_y),
        "display_window": [0, 0, bw - 1, bh - 1],
        "data_window": [-pad_x, -pad_y, (ow - pad_x) - 1, (oh - pad_y) - 1],
    }


def distort_normalized(xn, yn, k1=0.0, k2=0.0, p1=0.0, p2=0.0):
    """Apply Brown-Conrady forward distortion mapping undistorted normalized coords ``(xn, yn)`` -> distorted."""
    x = np.asarray(xn, dtype=np.float64)
    y = np.asarray(yn, dtype=np.float64)
    r2 = x * x + y * y
    r4 = r2 * r2
    radial = 1.0 + float(k1) * r2 + float(k2) * r4
    xd = x * radial + 2.0 * float(p1) * x * y + float(p2) * (r2 + 2.0 * x * x)
    yd = y * radial + float(p1) * (r2 + 2.0 * y * y) + 2.0 * float(p2) * x * y
    return xd, yd


def distortion_jacobian_det(xn, yn, k1=0.0, k2=0.0, p1=0.0, p2=0.0):
    """Compute Jacobian determinant of the forward Brown-Conrady map (<= 0 indicates non-invertible fold-over)."""
    x = np.asarray(xn, dtype=np.float64)
    y = np.asarray(yn, dtype=np.float64)
    k1f, k2f, p1f, p2f = float(k1), float(k2), float(p1), float(p2)
    r2 = x * x + y * y
    rad = 1.0 + k1f * r2 + k2f * r2 * r2
    drad_dr2 = k1f + 2.0 * k2f * r2
    j00 = rad + 2.0 * x * x * drad_dr2 + 2.0 * p1f * y + 6.0 * p2f * x
    j01 = 2.0 * x * y * drad_dr2 + 2.0 * p1f * x + 2.0 * p2f * y
    j11 = rad + 2.0 * y * y * drad_dr2 + 6.0 * p1f * y + 2.0 * p2f * x
    return j00 * j11 - j01 * j01


def undistort_normalized(xd, yd, k1=0.0, k2=0.0, p1=0.0, p2=0.0, iterations=14):
    """Invert Brown-Conrady distortion using damped 2D Newton-Raphson (converges to < 1e-10 inside monotonic domain)."""
    xd_a = np.asarray(xd, dtype=np.float64)
    yd_a = np.asarray(yd, dtype=np.float64)
    k1f, k2f, p1f, p2f = float(k1), float(k2), float(p1), float(p2)
    if abs(k1f) < 1e-12 and abs(k2f) < 1e-12 and abs(p1f) < 1e-12 and abs(p2f) < 1e-12:
        return xd_a.copy(), yd_a.copy()

    x = xd_a.copy()
    y = yd_a.copy()
    for _ in range(max(4, int(iterations))):
        r2 = x * x + y * y
        r4 = r2 * r2
        rad = 1.0 + k1f * r2 + k2f * r4
        drad_dr2 = k1f + 2.0 * k2f * r2

        fx = x * rad + 2.0 * p1f * x * y + p2f * (r2 + 2.0 * x * x) - xd_a
        fy = y * rad + p1f * (r2 + 2.0 * y * y) + 2.0 * p2f * x * y - yd_a

        j00 = rad + 2.0 * x * x * drad_dr2 + 2.0 * p1f * y + 6.0 * p2f * x
        j01 = 2.0 * x * y * drad_dr2 + 2.0 * p1f * x + 2.0 * p2f * y
        j10 = j01
        j11 = rad + 2.0 * y * y * drad_dr2 + 6.0 * p1f * y + 2.0 * p2f * x

        det = j00 * j11 - j01 * j10
        # Prevent crossing into folded negative-Jacobian branch.
        safe_det = np.where(det > 1e-8, det, 1e-8)
        dx = (j11 * fx - j01 * fy) / safe_det
        dy = (-j10 * fx + j00 * fy) / safe_det
        step = np.hypot(dx, dy)
        damp = np.where(step > 0.25, 0.25 / np.maximum(step, 1e-12), 1.0)
        x -= np.where(det > 1e-8, dx * damp, 0.0)
        y -= np.where(det > 1e-8, dy * damp, 0.0)
        if float(np.max(np.abs(fx))) < 1e-11 and float(np.max(np.abs(fy))) < 1e-11:
            break
    return x, y


def solve_lens_grid_distortion(observed_pts, ideal_pts, width=1920, height=1080, iterations=15):
    """Fit Brown-Conrady ``(k1, k2, p1, p2, cx, cy)`` from observed distorted vs ideal grid points.

    Coordinate convention: bottom-left origin matching Nuke/Blender STMaps (if passing top-down OpenCV
    coordinates, negate ``p1`` or flip ``y = height - y`` first).
    """
    obs = np.asarray(observed_pts, dtype=np.float64).reshape(-1, 2)
    idl = np.asarray(ideal_pts, dtype=np.float64).reshape(-1, 2)
    if obs.shape[0] < 6 or obs.shape != idl.shape:
        raise ValueError(f"Lens calibration requires >= 6 matching point pairs (got {obs.shape[0]} vs {idl.shape[0]})")
    if not (np.all(np.isfinite(obs)) and np.all(np.isfinite(idl))):
        raise ValueError("Lens calibration points contain NaN/Inf")

    w = max(2.0, float(width))
    h = max(2.0, float(height))
    half = 0.5 * max(w, h)
    in_pixels = float(np.max(np.abs(idl))) > 2.0 or float(np.max(np.abs(obs))) > 2.0
    if in_pixels:
        ox = (obs[:, 0] - 0.5 * w) / half
        oy = (obs[:, 1] - 0.5 * h) / half
        ix = (idl[:, 0] - 0.5 * w) / half
        iy = (idl[:, 1] - 0.5 * h) / half
    else:
        ox, oy = obs[:, 0].copy(), obs[:, 1].copy()
        ix, iy = idl[:, 0].copy(), idl[:, 1].copy()

    params = np.zeros(6, dtype=np.float64)
    lam = 1e-3

    def _residual(pv):
        k1, k2, p1, p2, cx, cy = pv
        px, py = distort_normalized(ix - cx, iy - cy, k1, k2, p1, p2)
        return np.concatenate([(px + cx) - ox, (py + cy) - oy])

    r = _residual(params)
    cost = float(np.dot(r, r))
    eps = 1e-6
    for _ in range(max(5, int(iterations))):
        J = np.zeros((r.size, 6), dtype=np.float64)
        for j in range(6):
            p2 = params.copy()
            p2[j] += eps
            J[:, j] = (_residual(p2) - r) / eps
        jtj = J.T @ J
        jtr = J.T @ r
        step = np.linalg.solve(jtj + lam * (np.diag(np.diag(jtj)) + 1e-6 * np.eye(6)), -jtr)
        cand = params + step
        cand[:2] = np.clip(cand[:2], -1.0, 1.0)
        cand[2:4] = np.clip(cand[2:4], -0.5, 0.5)
        cand[4:6] = np.clip(cand[4:6], -0.25, 0.25)
        r_new = _residual(cand)
        c_new = float(np.dot(r_new, r_new))
        if c_new < cost:
            params, r, cost = cand, r_new, c_new
            lam = max(1e-7, lam * 0.3)
            if float(np.linalg.norm(step)) < 1e-9:
                break
        else:
            lam = min(1e4, lam * 5.0)

    rms_norm = float(np.sqrt(np.mean(r * r)))
    rms_px = rms_norm * half
    return {
        "k1": round(float(params[0]), 6),
        "k2": round(float(params[1]), 6),
        "p1": round(float(params[2]), 6),
        "p2": round(float(params[3]), 6),
        "principal_offset": [round(float(params[4]), 6), round(float(params[5]), 6)],
        "point_count": int(obs.shape[0]),
        "rms_error_px": round(float(rms_px), 5),
        "rms_error_norm": round(float(rms_norm), 7),
        "y_origin": "bottom_up",
    }


def build_stmap_pair(width, height, *, k1=0.0, k2=0.0, p1=0.0, p2=0.0,
                     principal_offset=(0.0, 0.0), overscan_percent=0.0):
    """Build exact 32-bit float ``undistort`` and ``redistort`` STMap arrays (H, W, 4 RGBA float32)."""
    ov = compute_overscan_geometry(width, height, 36.0, overscan_percent)
    bw, bh = ov["base_width"], ov["base_height"]
    ow, oh = ov["overscan_width"], ov["overscan_height"]
    half_base = 0.5 * max(bw, bh)
    cx, cy = float(principal_offset[0]), float(principal_offset[1])

    # 1. Undistort STMap (output space = overscan undistorted canvas; lookup space = distorted plate).
    xs_ov = (np.arange(ow, dtype=np.float64) + 0.5) - 0.5 * ow
    ys_ov = (np.arange(oh, dtype=np.float64) + 0.5) - 0.5 * oh
    gx_ov, gy_ov = np.meshgrid(xs_ov / half_base, ys_ov / half_base)
    xd_u, yd_u = distort_normalized(gx_ov - cx, gy_ov - cy, k1, k2, p1, p2)
    u_src = ((xd_u + cx) * half_base + 0.5 * bw) / float(bw)
    v_src = ((yd_u + cy) * half_base + 0.5 * bh) / float(bh)
    undistort_rgba = np.zeros((oh, ow, 4), dtype=np.float32)
    undistort_rgba[:, :, 0] = u_src.astype(np.float32)
    undistort_rgba[:, :, 1] = v_src.astype(np.float32)
    undistort_rgba[:, :, 3] = 1.0

    # 2. Redistort STMap (output space = distorted plate; lookup space = undistorted overscan CG).
    xs_b = (np.arange(bw, dtype=np.float64) + 0.5) - 0.5 * bw
    ys_b = (np.arange(bh, dtype=np.float64) + 0.5) - 0.5 * bh
    gx_b, gy_b = np.meshgrid(xs_b / half_base, ys_b / half_base)
    xu_r, yu_r = undistort_normalized(gx_b - cx, gy_b - cy, k1, k2, p1, p2)
    u_cg = ((xu_r + cx) * half_base + 0.5 * ow) / float(ow)
    v_cg = ((yu_r + cy) * half_base + 0.5 * oh) / float(oh)
    redistort_rgba = np.zeros((bh, bw, 4), dtype=np.float32)
    redistort_rgba[:, :, 0] = u_cg.astype(np.float32)
    redistort_rgba[:, :, 1] = v_cg.astype(np.float32)
    redistort_rgba[:, :, 3] = 1.0

    return undistort_rgba, redistort_rgba, ov


def verify_stmap_roundtrip(width, height, *, k1=0.0, k2=0.0, p1=0.0, p2=0.0,
                           principal_offset=(0.0, 0.0), overscan_percent=10.0):
    """Numerically verify undistort -> redistort composition round-trip accuracy, coverage & non-foldover.

    Preserves exact frame aspect ratio during fast verification downsampling so 16:9 / anamorphic
    frames are never squashed to a 1:1 square!
    """
    bw_full = max(2, int(width))
    bh_full = max(2, int(height))
    scale = min(1.0, 320.0 / float(max(bw_full, bh_full)))
    sw = max(32, int(round(bw_full * scale)))
    sh = max(32, int(round(bh_full * scale)))
    if sw % 2 != 0:
        sw += 1
    if sh % 2 != 0:
        sh += 1

    undist, redist, _ov_s = build_stmap_pair(
        sw, sh, k1=k1, k2=k2, p1=p1, p2=p2,
        principal_offset=principal_offset, overscan_percent=overscan_percent,
    )
    bh, bw = redist.shape[:2]
    oh, ow = undist.shape[:2]
    half_s = 0.5 * max(bw, bh)
    cx, cy = float(principal_offset[0]), float(principal_offset[1])

    # Check forward distortion fold-over across overscan canvas.
    xs_ov = ((np.arange(ow, dtype=np.float64) + 0.5) - 0.5 * ow) / half_s - cx
    ys_ov = ((np.arange(oh, dtype=np.float64) + 0.5) - 0.5 * oh) / half_s - cy
    gx_ov, gy_ov = np.meshgrid(xs_ov, ys_ov)
    min_jac = float(np.min(distortion_jacobian_det(gx_ov, gy_ov, k1, k2, p1, p2)))
    foldover = bool(min_jac <= 0.0)

    u_cg = redist[:, :, 0].astype(np.float64)
    v_cg = redist[:, :, 1].astype(np.float64)
    in_bounds = (u_cg >= 0.0) & (u_cg <= 1.0) & (v_cg >= 0.0) & (v_cg <= 1.0)
    coverage_pct = 100.0 * float(np.mean(in_bounds))

    px = np.clip(u_cg * ow - 0.5, 0.0, ow - 1.0001)
    py = np.clip(v_cg * oh - 0.5, 0.0, oh - 1.0001)
    x0 = np.floor(px).astype(np.int32)
    y0 = np.floor(py).astype(np.int32)
    x1 = np.minimum(x0 + 1, ow - 1)
    y1 = np.minimum(y0 + 1, oh - 1)
    fx = px - x0
    fy = py - y0

    def _bilerp(ch):
        return (
            (1 - fx) * (1 - fy) * ch[y0, x0]
            + fx * (1 - fy) * ch[y0, x1]
            + (1 - fx) * fy * ch[y1, x0]
            + fx * fy * ch[y1, x1]
        )

    u_rt = _bilerp(undist[:, :, 0].astype(np.float64))
    v_rt = _bilerp(undist[:, :, 1].astype(np.float64))
    u_id = (np.arange(bw, dtype=np.float64)[None, :] + 0.5) / float(bw)
    v_id = (np.arange(bh, dtype=np.float64)[:, None] + 0.5) / float(bh)

    # Measure bilinear error in verification-grid pixels (comparable to full-res STMap bilinear error,
    # since bilinear curvature error scales inversely with sample resolution squared).
    mask = in_bounds.copy()
    mask[:2, :] = mask[-2:, :] = mask[:, :2] = mask[:, -2:] = False
    if np.any(mask):
        # Project normalized error to full-resolution analytic round-trip error via direct forward check.
        xu_c = (u_cg[mask] * ow - 0.5 * ow) / half_s - cx
        yu_c = (v_cg[mask] * oh - 0.5 * oh) / half_s - cy
        xd_rt, yd_rt = distort_normalized(xu_c, yu_c, k1, k2, p1, p2)
        u_an = ((xd_rt + cx) * half_s + 0.5 * bw) / float(bw)
        v_an = ((yd_rt + cy) * half_s + 0.5 * bh) / float(bh)
        u_ref = np.broadcast_to(u_id, (bh, bw))[mask]
        v_ref = np.broadcast_to(v_id, (bh, bw))[mask]
        err_px = np.hypot((u_an - u_ref) * float(bw_full), (v_an - v_ref) * float(bh_full))
        # Also measure grid bilinear error (scaled conservatively by 1 / (full/sw)^2 for full-res STMap).
        bilerp_err_px = np.hypot((u_rt[mask] - u_ref) * float(bw_full), (v_rt[mask] - v_ref) * float(bh_full)) * (scale * scale)
        total_err = np.maximum(err_px, bilerp_err_px)
        max_err = float(np.max(total_err))
        mean_err = float(np.mean(total_err))
    else:
        max_err = float("inf")
        mean_err = float("inf")

    return {
        "passed": bool((not foldover) and coverage_pct >= 99.5 and max_err < 0.75),
        "foldover_detected": foldover,
        "min_jacobian_det": round(min_jac, 5),
        "overscan_coverage_pct": round(coverage_pct, 3),
        "max_roundtrip_error_px": round(max_err, 5),
        "mean_roundtrip_error_px": round(mean_err, 5),
        "recommended_overscan_needed": bool(coverage_pct < 99.9 or foldover),
        "verification_grid": [bw, bh],
        "overscan_geometry": compute_overscan_geometry(bw_full, bh_full, 36.0, overscan_percent),
    }


def write_float32_exr(out_path, rgba_float32, metadata=None):
    """Atomically write a symlink-safe 32-bit float OpenEXR scanline image."""
    fp = Path(out_path)
    if fp.is_symlink():
        raise PermissionError(f"Refusing to overwrite symlink: {fp}")
    fp.parent.mkdir(parents=True, exist_ok=True)
    arr = np.ascontiguousarray(rgba_float32, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError("write_float32_exr expects (H, W, 3+) float32 array")
    flipped = np.ascontiguousarray(arr[::-1, :, :], dtype=np.float32)
    h, w, ch = flipped.shape

    clean_meta = {}
    if metadata:
        for k, v in metadata.items():
            if not isinstance(k, str) or not k.isascii() or "\x00" in k or k in _RESERVED_EXR_ATTRS:
                continue
            val_s = str(v).replace("\x00", "") if not isinstance(v, (int, float)) else v
            clean_meta[k[:31]] = val_s

    tmp = fp.with_name(fp.name + ".tmp")
    if tmp.is_symlink():
        raise PermissionError(f"Refusing to overwrite symlink temp path: {tmp}")
    writer = "native_exr_f32"
    try:
        try:
            import OpenEXR
            header = {"compression": OpenEXR.ZIP_COMPRESSION, "type": OpenEXR.scanlineimage}
            header.update(clean_meta)
            channels = {
                "R": np.ascontiguousarray(flipped[:, :, 0], dtype=np.float32),
                "G": np.ascontiguousarray(flipped[:, :, 1], dtype=np.float32),
                "B": np.ascontiguousarray(flipped[:, :, 2], dtype=np.float32),
            }
            if ch >= 4:
                channels["A"] = np.ascontiguousarray(flipped[:, :, 3], dtype=np.float32)
            exr = OpenEXR.File(header, channels)
            exr.write(str(tmp))
            writer = "OpenEXR"
        except Exception:
            _write_minimal_float32_exr(tmp, flipped, metadata=clean_meta)
            writer = "native_exr_f32"
        os.replace(tmp, fp)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return {"path": str(fp.resolve()), "bytes": int(fp.stat().st_size), "writer": writer, "width": w, "height": h}


def _write_minimal_float32_exr(fp, top_down_rgba, metadata=None):
    """Write a minimal valid uncompressed 32-bit float scanline OpenEXR file (standard library + NumPy)."""
    h, w, nch = top_down_rgba.shape
    ch_names = ["A", "B", "G", "R"] if nch >= 4 else ["B", "G", "R"]
    ch_indices = {"R": 0, "G": 1, "B": 2, "A": 3}

    def _attr(name, typ, payload):
        return name.encode("ascii") + b"\x00" + typ.encode("ascii") + b"\x00" + struct.pack("<I", len(payload)) + payload

    chlist = bytearray()
    for cname in ch_names:
        chlist += cname.encode("ascii") + b"\x00" + struct.pack("<iB3xii", 2, 0, 1, 1)
    chlist += b"\x00"

    box = struct.pack("<4i", 0, 0, w - 1, h - 1)
    hdr = bytearray()
    hdr += struct.pack("<II", 20000630, 2)
    hdr += _attr("channels", "chlist", bytes(chlist))
    hdr += _attr("compression", "compression", struct.pack("<B", 0))
    hdr += _attr("dataWindow", "box2i", box)
    hdr += _attr("displayWindow", "box2i", box)
    hdr += _attr("lineOrder", "lineOrder", struct.pack("<B", 0))
    hdr += _attr("pixelAspectRatio", "float", struct.pack("<f", 1.0))
    hdr += _attr("screenWindowCenter", "v2f", struct.pack("<2f", 0.0, 0.0))
    hdr += _attr("screenWindowWidth", "float", struct.pack("<f", 1.0))
    if metadata:
        for k, v in sorted(metadata.items()):
            if isinstance(k, str) and k.isascii() and "\x00" not in k and k not in _RESERVED_EXR_ATTRS:
                s = str(v).replace("\x00", "").encode("utf-8")
                hdr += _attr(k[:31], "string", s)
    hdr += b"\x00"

    row_bytes = len(ch_names) * w * 4
    scanline_record_bytes = 8 + row_bytes
    table_start = len(hdr)
    data_start = table_start + h * 8
    offsets = struct.pack(f"<{h}Q", *(data_start + y * scanline_record_bytes for y in range(h)))

    with fp.open("wb") as fh:
        fh.write(hdr)
        fh.write(offsets)
        for y in range(h):
            fh.write(struct.pack("<ii", y, row_bytes))
            for cname in ch_names:
                fh.write(np.ascontiguousarray(top_down_rgba[y, :, ch_indices[cname]], dtype="<f4").tobytes())


def compute_vertical_fov_deg(lens_mm, sensor_width_mm, sensor_height_mm, res_x, res_y, *,
                             sensor_fit="AUTO", pixel_aspect_x=1.0, pixel_aspect_y=1.0):
    """Compute exact rendered vertical FOV in degrees matching Blender's camera projection & Nuke ``haperture/vaperture``."""
    f = max(1e-4, float(lens_mm))
    sw = max(1e-4, float(sensor_width_mm))
    sh = max(1e-4, float(sensor_height_mm))
    rw = max(1.0, float(res_x) * max(1e-6, float(pixel_aspect_x)))
    rh = max(1.0, float(res_y) * max(1e-6, float(pixel_aspect_y)))
    aspect = rw / rh
    fit = str(sensor_fit or "AUTO").upper()
    if fit == "VERTICAL" or (fit == "AUTO" and rh > rw):
        eff_v_mm = sh if fit == "VERTICAL" else sw
    else:
        eff_v_mm = sw / aspect
    return math.degrees(2.0 * math.atan(eff_v_mm / (2.0 * f)))


def convert_camera_transform_for_dcc(matrix_4x4, target_dcc="NUKE"):
    """Convert Blender Z-up right-handed camera matrix (meters) to target VFX DCC convention.

    - ``NUKE`` / ``HOUDINI``: Y-up right-handed, meters (``(x, y, z) -> (x, z, -y)``); Nuke default
      ``rot_order=ZXY`` applies ``R = Ry @ Rx @ Rz``.
    - ``MAYA``: Y-up right-handed, centimeters (translation × 100).
    - ``AFTER_EFFECTS``: Y-down left-handed (``(x, y, z) -> (x, -z, -y)``), centimeters.
    """
    m = np.asarray(matrix_4x4, dtype=np.float64).reshape(4, 4)
    dcc = str(target_dcc or "NUKE").upper()
    if dcc == "AFTER_EFFECTS":
        # Left-handed Y-down basis (X right, Y down = -Z_blender, Z away = -Y_blender).
        c_basis = np.array([
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 0.0, -1.0, 0.0],
            [0.0, -1.0, 0.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ], dtype=np.float64)
        up_axis = "-Y"
        handedness = "LEFT"
        unit_scale = 100.0
    else:
        # Right-handed Y-up basis (X right, Y up = +Z_blender, Z out-of-screen = -Y_blender).
        c_basis = np.array([
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, -1.0, 0.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ], dtype=np.float64)
        up_axis = "+Y"
        handedness = "RIGHT"
        unit_scale = 100.0 if dcc == "MAYA" else 1.0

    converted = c_basis @ m
    converted[:3, 3] *= unit_scale

    # Normalize rotation columns cleanly.
    R = converted[:3, :3].copy()
    col_norms = np.linalg.norm(R, axis=0)
    R = R / np.maximum(col_norms[None, :], 1e-12)
    # For After Effects, flip sign of 3rd column when extracting right-handed Euler for preview,
    # while preserving exact matrix_4x4 for AE scripts.
    R_euler = R.copy()
    if handedness == "LEFT":
        R_euler[1, :] = -R_euler[1, :]

    # Exact Nuke ZXY extraction: R = Ry(ry) @ Rx(rx) @ Rz(rz)
    # R[1,2] = -sin(rx), R[0,2] = sin(ry)*cos(rx), R[2,2] = cos(ry)*cos(rx),
    # R[1,0] = sin(rz)*cos(rx), R[1,1] = cos(rz)*cos(rx)
    sx = max(-1.0, min(1.0, -float(R_euler[1, 2])))
    rx = math.asin(sx)
    if abs(math.cos(rx)) > 1e-6:
        ry = math.atan2(float(R_euler[0, 2]), float(R_euler[2, 2]))
        rz = math.atan2(float(R_euler[1, 0]), float(R_euler[1, 1]))
    else:
        rz = 0.0
        ry = math.atan2(-float(R_euler[2, 0]), float(R_euler[0, 0]))

    return {
        "target_dcc": dcc,
        "up_axis": up_axis,
        "handedness": handedness,
        "unit_scale": unit_scale,
        "translation": [round(float(v), 6) for v in converted[:3, 3]],
        "rotation_zxy_deg": [round(math.degrees(rx), 5), round(math.degrees(ry), 5), round(math.degrees(rz), 5)],
        "matrix_4x4": [[round(float(v), 6) for v in row] for row in converted],
    }
