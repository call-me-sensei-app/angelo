# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy upgraded seamless tiling: edge color-tilt matching, pattern period alignment, 2-band Stitch DP & organic Stamp."""

import math
import numpy as np

from ...image_to_pbr_filters import fft_gaussian_2d, fft_gaussian_rgb, luminance, upsample_2d


def match_sides_linear(rgb_lin, extras=(), strip_frac=0.05):
    """Equalize smooth color/exposure drift between opposite borders along X and Y in linear RGB (preserves alpha)."""
    arr = np.asarray(rgb_lin, dtype=np.float32).copy()
    h, w = arr.shape[:2]
    if h < 16 or w < 16:
        return arr, [np.asarray(e, dtype=np.float32).copy() for e in extras]

    sw = max(2, min(w // 6, int(round(w * float(strip_frac)))))
    left = np.mean(arr[:, :sw, :3], axis=1)
    right = np.mean(arr[:, w - sw:, :3], axis=1)
    diff_x = right - left
    k = max(3, int(round(h * 0.08)) | 1)
    pad_k = k // 2
    kernel = np.hanning(k + 2)[1:-1].astype(np.float32)
    kernel /= float(np.sum(kernel))
    sm_x = np.empty_like(diff_x)
    for c in range(3):
        padded = np.pad(diff_x[:, c], pad_k, mode="edge")
        sm_x[:, c] = np.convolve(padded, kernel, mode="valid")
    ramp_x = np.linspace(-0.5, 0.5, w, dtype=np.float32)[None, :, None]
    arr[..., :3] = np.clip(arr[..., :3] - sm_x[:, None, :] * ramp_x, 0.0, 1.0)

    sh = max(2, min(h // 6, int(round(h * float(strip_frac)))))
    top = np.mean(arr[:sh, :, :3], axis=0)
    bot = np.mean(arr[h - sh:, :, :3], axis=0)
    diff_y = bot - top
    k2 = max(3, int(round(w * 0.08)) | 1)
    pad_k2 = k2 // 2
    kernel2 = np.hanning(k2 + 2)[1:-1].astype(np.float32)
    kernel2 /= float(np.sum(kernel2))
    sm_y = np.empty_like(diff_y)
    for c in range(3):
        padded = np.pad(diff_y[:, c], pad_k2, mode="edge")
        sm_y[:, c] = np.convolve(padded, kernel2, mode="valid")
    ramp_y = np.linspace(-0.5, 0.5, h, dtype=np.float32)[:, None, None]
    arr[..., :3] = np.clip(arr[..., :3] - sm_y[None, :, :] * ramp_y, 0.0, 1.0)

    return arr.astype(np.float32), [np.asarray(e, dtype=np.float32).copy() for e in extras]


def _downsample_gray(gray, max_dim=160):
    h, w = gray.shape
    if max(h, w) <= max_dim:
        return gray.astype(np.float32)
    sc = float(max_dim) / float(max(h, w))
    nh, nw = max(16, int(round(h * sc))), max(16, int(round(w * sc)))
    ys = np.clip(np.linspace(0, h - 1, nh).astype(np.int32), 0, h - 1)
    xs = np.clip(np.linspace(0, w - 1, nw).astype(np.int32), 0, w - 1)
    return gray[ys[:, None], xs[None, :]].astype(np.float32)


def find_pattern_period_crop(rgb_lin, axis=1, max_trim_frac=0.25):
    """Find exact periodic crop length ``T`` along ``axis`` invariant to linear illumination drift.

    Matches linear-detrended luminance + 2D gradients ``(gx, gy)`` across ``[0:sw]`` vs ``[period:period+sw]``
    (including perpendicular edges so running-bond bricks distinguish even vs odd courses, and trims down to ~3%).
    Skips cropping when the uncropped image already wraps cleanly. Returns ``(crop_len, 0, improved)``.
    """
    h, w = rgb_lin.shape[:2]
    full_axis = h if axis == 0 else w
    work = _downsample_gray(luminance(rgb_lin), max_dim=160)
    if axis == 0:
        work = work.T
    wh, ww = work.shape
    if ww < 32 or wh < 16:
        return full_axis, 0, False

    u = np.linspace(-1.0, 1.0, ww, dtype=np.float32)[None, :]
    b = np.mean(work, axis=1, keepdims=True)
    a = np.mean((work - b) * u, axis=1, keepdims=True) / float(np.mean(u * u))
    val = work - b - a * u
    sd_v = float(np.std(val))
    gx = work[:, 1:] - work[:, :-1]
    gx_n = gx - np.mean(gx, axis=1, keepdims=True)
    sd_x = float(np.std(gx_n))
    if sd_v < 1e-4 or sd_x < 1e-4:
        return full_axis, 0, False
    val = val / sd_v
    gx_n = gx_n / sd_x

    gy = work[1:, :-1] - work[:-1, :-1]
    gy_n = gy - np.mean(gy, axis=1, keepdims=True)
    sd_y = float(np.std(gy_n))
    use_gy = sd_y >= 1e-4
    if use_gy:
        gy_n = gy_n / sd_y

    # Measure if the uncropped texture ALREADY wraps cleanly in value & 2-step gradients (2.3x covers cos peak/mean=2).
    int_v = float(np.mean((val[:, 1:] - val[:, :-1]) ** 2))
    wrap_v = float(np.mean((val[:, 0] - val[:, -1]) ** 2))
    slope_row = np.mean(gx, axis=1, keepdims=True)
    wrap_v_raw = float(np.mean(((work[:, 0] - work[:, -1] + slope_row[:, 0]) / sd_v) ** 2))
    int_gx2 = float(np.mean((gx_n[:, 2:] - gx_n[:, :-2]) ** 2))
    wrap_gx = float(np.mean((gx_n[:, 0] - gx_n[:, -1]) ** 2))
    int_gy2 = float(np.mean((gy_n[:, 2:] - gy_n[:, :-2]) ** 2)) if use_gy else 1.0
    wrap_gy = float(np.mean((gy_n[:, 0] - gy_n[:, -1]) ** 2)) if use_gy else 0.0
    if (
        min(wrap_v, wrap_v_raw) <= max(1e-4, int_v * 2.2)
        and wrap_gx <= max(1e-4, int_gx2 * 2.3)
        and (not use_gy or wrap_gy <= max(1e-4, int_gy2 * 2.3))
    ):
        return full_axis, 0, False

    strip_max = max(6, min(18, ww // 8))
    min_period = max(16, int(round(ww * (1.0 - float(np.clip(max_trim_frac, 0.05, 0.30))))))
    max_period = ww - 5
    if max_period < min_period:
        return full_axis, 0, False

    nw = gx_n.shape[1]
    best_score, best_period, best_patch_err = 1e30, ww, 1e30
    all_errs = []
    for period in range(max_period, min_period - 1, -1):
        sw = min(strip_max, nw - period)
        if sw < 4:
            continue
        pe_v = float(np.mean((val[:, :sw] - val[:, period:period + sw]) ** 2))
        pe_x = float(np.mean((gx_n[:, :sw] - gx_n[:, period:period + sw]) ** 2))
        if use_gy:
            pe_y = float(np.mean((gy_n[:, :sw] - gy_n[:, period:period + sw]) ** 2))
            patch_err = 0.4 * pe_v + 0.3 * pe_x + 0.3 * pe_y
        else:
            patch_err = 0.5 * pe_v + 0.5 * pe_x
        all_errs.append(patch_err)
        trim_frac = float(ww - period) / float(ww)
        score = patch_err + 0.06 * (trim_frac ** 2)
        if score < best_score:
            best_score, best_period, best_patch_err = score, period, patch_err

    med_err = float(np.median(all_errs)) if all_errs else 0.0
    if best_period >= ww or best_patch_err > min(0.95, med_err * 0.55):
        return full_axis, 0, False

    crop_full = max(32, min(full_axis, int(round(best_period * (float(full_axis) / float(ww))))))
    if crop_full >= full_axis:
        return full_axis, 0, False
    return crop_full, 0, True


def _apply_period_crop(arr, extras, crop_len, axis):
    """Crop the exact compared prefix ``[0 : crop_len]`` and resample back to ``orig`` dimensions."""
    orig_h, orig_w = arr.shape[:2]
    if not ((axis == 1 and crop_len < orig_w) or (axis == 0 and crop_len < orig_h)):
        return arr, extras
    sl = (slice(None), slice(0, crop_len)) if axis == 1 else (slice(0, crop_len), slice(None))
    cropped = arr[sl]
    out = np.empty_like(arr)
    for c in range(arr.shape[2]):
        out[..., c] = upsample_2d(cropped[..., c], orig_h, orig_w)
    out_ex = []
    for e in extras:
        ce = e[sl]
        if ce.ndim == 2:
            out_ex.append(upsample_2d(ce, orig_h, orig_w))
        else:
            oe = np.empty_like(e)
            for c in range(e.shape[2]):
                oe[..., c] = upsample_2d(ce[..., c], orig_h, orig_w)
            out_ex.append(oe)
    return out, out_ex


def _min_error_seam_v(err_band, *, closed=False, follow_detail=0.65, seed=0):
    """Dynamic-programming minimum-error vertical cut with center bias, seeded swells & exact periodic closure."""
    h, b = err_band.shape
    xs = np.linspace(-1.0, 1.0, b, dtype=np.float32)[None, :]
    ys = np.linspace(0.0, 2.0 * math.pi, h, endpoint=False, dtype=np.float32)[:, None]
    bias_w = 0.08 * (1.0 - float(np.clip(follow_detail, 0.0, 1.0))) * (float(np.mean(err_band)) + 1e-4)
    center_bias = bias_w * (xs * xs)
    if int(seed) != 0:
        rng = np.random.default_rng(int(seed) & 0x7FFFFFFF)
        phases = rng.uniform(0.0, 2.0 * math.pi, size=3).astype(np.float32)
        swell = (
            np.sin(ys + phases[0]) * 0.5
            + np.sin(2.0 * ys + phases[1]) * 0.3
            + np.sin(3.0 * ys + phases[2]) * 0.2
        )
        swell_cost = 0.015 * (float(np.mean(err_band)) + 1e-4) * ((xs - 0.35 * swell) ** 2)
    else:
        swell_cost = 0.0
    work = (err_band + center_bias + swell_cost).astype(np.float32)

    def _solve(band_mat, pin_col=None):
        hh, bb = band_mat.shape
        cost = np.empty((hh, bb), dtype=np.float32)
        back = np.zeros((hh, bb), dtype=np.int16)
        if pin_col is not None:
            cost[0] = 1e20
            cost[0, pin_col] = band_mat[0, pin_col]
        else:
            cost[0] = band_mat[0]
        for y in range(1, hh):
            prev = cost[y - 1]
            left = np.empty(bb, dtype=np.float32)
            left[0], left[1:] = 1e30, prev[:-1]
            right = np.empty(bb, dtype=np.float32)
            right[-1], right[:-1] = 1e30, prev[1:]
            pick_l = left < prev
            best_v = np.where(pick_l, left, prev)
            best_d = np.where(pick_l, -1, 0)
            pick_r = right < best_v
            cost[y] = band_mat[y] + np.where(pick_r, right, best_v)
            back[y] = np.where(pick_r, 1, best_d)
        seam = np.empty(hh, dtype=np.int32)
        # Exact closure: pin seam[-1] == pin_col so upscaled 2K seams never jump at the wrap boundary!
        seam[-1] = int(pin_col) if pin_col is not None else int(np.argmin(cost[-1]))
        for y in range(hh - 2, -1, -1):
            seam[y] = int(np.clip(seam[y + 1] + int(back[y + 1, seam[y + 1]]), 0, bb - 1))
        return seam

    if not closed or h < 8:
        return _solve(work)
    half = h // 2
    s1 = _solve(np.roll(work, half, axis=0))
    pin = int(s1[half])
    return _solve(work, pin_col=pin)


def _stitch_axis_two_band(arr, extras, overlap, softness, follow_detail, closed, seed, axis):
    if axis == 0:
        arr_t = np.swapaxes(arr, 0, 1)
        ex_t = [np.swapaxes(e, 0, 1) for e in extras]
        out_t, out_ex_t = _stitch_axis_two_band(arr_t, ex_t, overlap, softness, follow_detail, closed, seed, 1)
        return (
            np.ascontiguousarray(np.swapaxes(out_t, 0, 1)),
            [np.ascontiguousarray(np.swapaxes(e, 0, 1)) for e in out_ex_t],
        )

    h, w = arr.shape[:2]
    b = max(8, min(w // 3, int(round(w * float(np.clip(overlap, 0.08, 0.45))))))
    if b < 8 or w < 24:
        return arr, list(extras)
    rolled = np.roll(arr, w // 2, axis=1)
    cx = w // 2
    x0 = max(0, cx - b // 2)
    x1 = min(w, x0 + b)
    band_w = x1 - x0
    diff_band = np.mean((arr[:, x0:x1, :3] - rolled[:, x0:x1, :3]) ** 2, axis=-1)
    half_b = max(4, band_w // 2)
    r_start = x1 - half_b
    if h > 256:
        w_s = max(4, int(round(half_b * 256.0 / h)))
        dl = upsample_2d(diff_band[:, :half_b], 256, w_s)
        dr = upsample_2d(diff_band[:, band_w - half_b:], 256, w_s)
        ys_full = np.linspace(0.0, 255.0, h, dtype=np.float32)
        sl = np.interp(
            ys_full, np.arange(256, dtype=np.float32),
            _min_error_seam_v(dl, closed=closed, follow_detail=follow_detail, seed=seed).astype(np.float32),
        ) * (half_b / float(dl.shape[1]))
        sr = np.interp(
            ys_full, np.arange(256, dtype=np.float32),
            _min_error_seam_v(dr, closed=closed, follow_detail=follow_detail, seed=seed + 17).astype(np.float32),
        ) * (half_b / float(dr.shape[1]))
    else:
        sl = _min_error_seam_v(diff_band[:, :half_b], closed=closed, follow_detail=follow_detail, seed=seed).astype(np.float32)
        sr = _min_error_seam_v(diff_band[:, band_w - half_b:], closed=closed, follow_detail=follow_detail, seed=seed + 17).astype(np.float32)

    soft = float(np.clip(softness, 0.0, 1.0))
    feather_hi = max(1.5, (soft * soft * band_w) / 3.0 + 1.5)
    feather_lo = max(feather_hi, band_w * 0.28)
    xs = np.arange(w, dtype=np.float32)[None, :]
    w_hi = (
        np.clip((xs - (x0 + sl)[:, None]) / feather_hi + 0.5, 0.0, 1.0)
        * np.clip(((r_start + sr)[:, None] - xs) / feather_hi + 0.5, 0.0, 1.0)
    ).astype(np.float32)
    w_lo = (
        np.clip((xs - (x0 + sl)[:, None]) / feather_lo + 0.5, 0.0, 1.0)
        * np.clip(((r_start + sr)[:, None] - xs) / feather_lo + 0.5, 0.0, 1.0)
    ).astype(np.float32)

    sig_band = max(2.0, band_w * 0.10)
    arr_lo = fft_gaussian_rgb(arr[..., :3], sig_band, periodic=bool(closed))
    rol_lo = fft_gaussian_rgb(rolled[..., :3], sig_band, periodic=bool(closed))
    arr_hi = arr[..., :3] - arr_lo
    rol_hi = rolled[..., :3] - rol_lo

    w_lo3 = w_lo[..., None]
    w_hi3 = w_hi[..., None]
    out_rgb = np.clip(rol_lo * (1.0 - w_lo3) + arr_lo * w_lo3 + rol_hi * (1.0 - w_hi3) + arr_hi * w_hi3, 0.0, 1.0)
    if arr.shape[2] > 3:
        out = np.empty_like(arr, dtype=np.float32)
        out[..., :3] = out_rgb
        out[..., 3:] = np.clip(rolled[..., 3:] * (1.0 - w_hi3) + arr[..., 3:] * w_hi3, 0.0, 1.0)
    else:
        out = out_rgb.astype(np.float32)

    out_ex = []
    for e in extras:
        er = np.roll(e, w // 2, axis=1)
        m = w_hi if e.ndim == 2 else w_hi3
        out_ex.append((er * (1.0 - m) + e * m).astype(np.float32))
    return out, out_ex


def stitch_seamless_linear(
    rgb_lin,
    extras=(),
    *,
    overlap=0.22,
    softness=0.35,
    follow_detail=0.65,
    align_pattern=True,
    match_sides=True,
    seed=0,
):
    """Upgraded Stitch seamless synthesis: edge color-tilt match + exact period alignment + 2-band DP seam cut."""
    arr = np.asarray(rgb_lin, dtype=np.float32)
    ex_list = [np.asarray(e, dtype=np.float32) for e in extras]
    aligned = False
    if align_pattern and min(arr.shape[:2]) >= 48:
        crop_w, _, imp_x = find_pattern_period_crop(arr, axis=1)
        if imp_x:
            arr, ex_list = _apply_period_crop(arr, ex_list, crop_w, axis=1)
            aligned = True
        crop_h, _, imp_y = find_pattern_period_crop(arr, axis=0)
        if imp_y:
            arr, ex_list = _apply_period_crop(arr, ex_list, crop_h, axis=0)
            aligned = True
    if match_sides:
        arr, ex_list = match_sides_linear(arr, ex_list)
    arr, ex_list = _stitch_axis_two_band(arr, ex_list, overlap, softness, follow_detail, False, seed, axis=1)
    arr, ex_list = _stitch_axis_two_band(arr, ex_list, overlap, softness, follow_detail, True, seed + 31, axis=0)
    return arr, ex_list, {"pattern_aligned": aligned}


def _harmonic_blob_mask(ps, ragged_edge, hardness, rng):
    """Irregular harmonic-lobe (f=2,3,5,7) radial smoothstep alpha mask for organic Stamp patches."""
    coords = np.linspace(-1.0, 1.0, ps, dtype=np.float32)
    yy, xx = np.meshgrid(coords, coords, indexing="ij")
    rr = np.hypot(xx, yy)
    ang = np.arctan2(yy, xx)
    rag = float(np.clip(ragged_edge, 0.0, 1.0)) * 0.24
    lobe = np.zeros_like(ang, dtype=np.float32)
    for freq, amp in ((2.0, 0.45), (3.0, 0.30), (5.0, 0.15), (7.0, 0.10)):
        phase = float(rng.uniform(0.0, 2.0 * math.pi))
        lobe += amp * np.cos(freq * ang + phase)
    radius = np.clip(0.86 + rag * lobe, 0.66, 0.98)
    edge_w = max(0.06, (1.0 - float(np.clip(hardness, 0.0, 1.0))) * 0.34 + 0.06)
    t = np.clip((radius - rr) / edge_w, 0.0, 1.0)
    return (t * t * (3.0 - 2.0 * t)).astype(np.float32)


def _fibonacci_probes(radius_px, n_probes=36):
    golden = math.pi * (3.0 - math.sqrt(5.0))
    pts = []
    for i in range(n_probes):
        r = radius_px * math.sqrt((i + 0.5) / float(n_probes))
        a = i * golden
        pts.append((int(round(r * math.cos(a))), int(round(r * math.sin(a)))))
    return pts


def _rotate_offsets(dx, dy, k_rot):
    """Map target-space probe offsets ``(dx, dy)`` back into source patch offsets before ``np.rot90(..., k_rot)``."""
    k = int(k_rot) % 4
    if k == 0:
        return dx, dy
    if k == 1:
        # np.rot90(k=1) sends source (row=y, col=x) -> target (row=-x, col=y), so src_x=-tgt_y, src_y=tgt_x
        return -dy, dx
    if k == 2:
        return -dx, -dy
    return dy, -dx


def stamp_seamless_linear(
    rgb_lin,
    extras=(),
    *,
    density=0.60,
    hardness=0.55,
    scatter=0.50,
    ragged_edge=0.55,
    rotate=True,
    match_sides=True,
    seed=0,
):
    """Organic Stamp seamless synthesis: vectorized rotation-aware probe search + full-coverage harmonic stamps."""
    arr = np.asarray(rgb_lin, dtype=np.float32)
    ex_list = [np.asarray(e, dtype=np.float32) for e in extras]
    if match_sides:
        arr, ex_list = match_sides_linear(arr, ex_list)

    h, w = arr.shape[:2]
    dim = min(h, w)
    if dim < 32:
        return arr, ex_list, {"stamps_placed": 0}

    rng = np.random.default_rng((int(seed) + 7) & 0x7FFFFFFF)
    out = np.roll(np.roll(arr, w // 2, axis=1), h // 2, axis=0).copy()
    out_ex = [np.roll(np.roll(e, w // 2, axis=1), h // 2, axis=0).copy() for e in ex_list]

    ps = max(16, min(dim // 3, int(round(dim * (0.15 + 0.08 * (1.0 - float(np.clip(density, 0.0, 1.0))))))))
    if ps % 2 == 1:
        ps += 1
    half = ps // 2
    probes = _fibonacci_probes(max(4.0, half * 0.72), n_probes=36)
    probe_dx = np.array([p[0] for p in probes], dtype=np.int32)
    probe_dy = np.array([p[1] for p in probes], dtype=np.int32)

    cx, cy = w // 2, h // 2
    scat = float(np.clip(scatter, 0.0, 1.0))
    dens = float(np.clip(density, 0.0, 1.0))
    # Guarantee full continuous seam coverage across every (density, scatter) combination
    step = max(6, int(round(ps * (0.34 - 0.14 * dens))))
    jitter = int(round(ps * 0.10 * scat))

    targets = []
    for y in range(0, h, step):
        dx_j = int(rng.integers(-jitter, jitter + 1)) if jitter > 0 else 0
        targets.append(((cx + dx_j) % w, y))
    for x in range(0, w, step):
        dy_j = int(rng.integers(-jitter, jitter + 1)) if jitter > 0 else 0
        targets.append((x, (cy + dy_j) % h))
    targets.append((cx, cy))

    used_sources = []
    n_cands = 36
    margin = half + 2
    x_lo, x_hi = margin, max(margin + 1, w - margin)
    y_lo, y_hi = margin, max(margin + 1, h - margin)
    if x_lo >= x_hi or y_lo >= y_hi:
        x_lo, x_hi, y_lo, y_hi = 0, w, 0, h

    placed = 0
    arr_rgb = arr[..., :3]
    for tx, ty in targets:
        ty_p = (ty + probe_dy) % h
        tx_p = (tx + probe_dx) % w
        tgt_rgb = out[ty_p, tx_p, :3]  # (P, 3)

        # Choose rotation BEFORE probe matching so SSD evaluates the actual rotated patch orientation!
        best_rot = int(rng.integers(0, 4)) if rotate else 0
        sdx, sdy = _rotate_offsets(probe_dx, probe_dy, best_rot)

        cand_x = rng.integers(x_lo, x_hi, size=n_cands, dtype=np.int32)
        cand_y = rng.integers(y_lo, y_hi, size=n_cands, dtype=np.int32)
        sy_mat = (cand_y[:, None] + sdy[None, :]) % h
        sx_mat = (cand_x[:, None] + sdx[None, :]) % w
        diffs = arr_rgb[sy_mat, sx_mat] - tgt_rgb[None, :, :]
        costs = np.mean(diffs * diffs, axis=(1, 2)).astype(np.float64)

        if used_sources:
            recent = np.array(used_sources[-12:], dtype=np.float64)
            d2 = (cand_x[:, None] - recent[None, :, 0]) ** 2 + (cand_y[:, None] - recent[None, :, 1]) ** 2
            rad2 = float(max(half * half, 1))
            pen = np.sum(np.where(d2 < rad2, 0.03 * (1.0 - d2 / rad2), 0.0), axis=1)
            costs += pen

        best_i = int(np.argmin(costs))
        best_cost = float(costs[best_i])
        best_sx, best_sy = int(cand_x[best_i]), int(cand_y[best_i])

        for rad in (max(2, half // 4), max(1, half // 10)):
            for oy, ox in ((-rad, 0), (rad, 0), (0, -rad), (0, rad)):
                nx = int(np.clip(best_sx + ox, x_lo, x_hi - 1))
                ny = int(np.clip(best_sy + oy, y_lo, y_hi - 1))
                ssd = float(np.mean((arr_rgb[(ny + sdy) % h, (nx + sdx) % w] - tgt_rgb) ** 2))
                if ssd < best_cost:
                    best_cost, best_sx, best_sy = ssd, nx, ny

        used_sources.append((best_sx, best_sy))

        ys_s = (np.arange(best_sy - half, best_sy - half + ps) % h)[:, None]
        xs_s = (np.arange(best_sx - half, best_sx - half + ps) % w)[None, :]
        ys_t = (np.arange(ty - half, ty - half + ps) % h)[:, None]
        xs_t = (np.arange(tx - half, tx - half + ps) % w)[None, :]

        patch = arr[ys_s, xs_s]
        if best_rot:
            patch = np.rot90(patch, k=best_rot, axes=(0, 1))
        mask = _harmonic_blob_mask(ps, ragged_edge, hardness, rng)
        m3 = mask[..., None]
        out[ys_t, xs_t] = np.clip(out[ys_t, xs_t] * (1.0 - m3) + patch * m3, 0.0, 1.0)

        for idx_e, src_e in enumerate(ex_list):
            ep = src_e[ys_s, xs_s]
            if best_rot:
                ep = np.rot90(ep, k=best_rot, axes=(0, 1))
            em = mask if src_e.ndim == 2 else m3
            out_ex[idx_e][ys_t, xs_t] = out_ex[idx_e][ys_t, xs_t] * (1.0 - em) + ep * em
        placed += 1

    return out.astype(np.float32), [e.astype(np.float32) for e in out_ex], {"stamps_placed": placed}
