# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Modular 3-phase Albedo Delighting & canonical 256px Surface Classifier (pure NumPy)."""

import math

import numpy as np

from .image_to_pbr_filters import (
    downsample_to_max,
    fast_log_unit,
    fast_percentile,
    fft_gaussian_2d,
    fft_gaussian_rgb,
    guided_filter_gray,
    luminance,
    morph_close_2d,
    morph_erode_2d,
    morph_open_2d,
    scharr_grad,
    structure_tensor_coherency,
    upsample_2d,
)


def _remove_specular_glare(rgb, specular_removal, periodic=False, skip_neutral_cut=False):
    """Phase 1: detect & inpaint specular glare BEFORE illumination flattening (frees intermediates)."""
    h, w = rgb.shape[:2]
    dim = float(min(h, w))
    rgb_s = downsample_to_max(rgb, 256)
    sh, sw = rgb_s.shape[:2]
    sdim = float(min(sh, sw))
    l_s = luminance(rgb_s)
    cmax_s = np.maximum(rgb_s[..., 0], rgb_s[..., 1])
    np.maximum(cmax_s, rgb_s[..., 2], out=cmax_s)
    cmin_s = np.minimum(rgb_s[..., 0], rgb_s[..., 1])
    np.minimum(cmin_s, rgb_s[..., 2], out=cmin_s)
    sat_s = (cmax_s - cmin_s) / np.maximum(cmax_s, np.float32(1e-4))

    dyn = fast_percentile(l_s, 99.2) - fast_percentile(l_s, 55.0)
    if dyn < 0.10:
        return rgb, np.zeros((h, w), dtype=np.float32)

    local_l = fft_gaussian_2d(l_s, max(7.0, sdim * 0.10), periodic=periodic)
    local_sat = fft_gaussian_2d(sat_s, max(7.0, sdim * 0.10), periodic=periodic)
    r_open = max(2, int(round(sdim * 0.014)))
    l_opened = morph_open_2d(l_s, r_open, periodic=periodic)
    # Compare opened blobs against broad local baseline (morph-opened too so glare doesn't hide itself!).
    base_l = np.minimum(local_l, fft_gaussian_2d(l_opened, max(10.0, sdim * 0.14), periodic=periodic))
    p85_l = fast_percentile(l_opened, 85)
    rel_excess = np.clip((l_opened / np.maximum(base_l, 0.04) - 1.22) / 0.90, 0.0, 1.0)
    abs_excess = np.clip((l_opened - base_l) / max(0.08, fast_percentile(l_s, 96) * 0.55), 0.0, 1.0)
    sat_drop = np.clip((local_sat - sat_s) / np.maximum(local_sat, 0.10), 0.0, 1.0)
    white_lift = np.clip((l_opened - max(0.32, p85_l * 1.05)) / 0.30, 0.0, 1.0)

    # Combine relative excess + saturation drop/white lift (don't squash by multiplying two clipped ramps blindly).
    spec_s = np.clip(
        np.sqrt(rel_excess * abs_excess + 1e-8) * (0.75 + 1.35 * sat_drop + 0.95 * white_lift) * np.clip((l_opened - p85_l * 0.95) * 4.5, 0.0, 1.0),
        0.0, 1.0,
    )
    # Dilate slightly to cover the full glare skirt & any grout line running through a specular highlight!
    spec_s = morph_open_2d(spec_s, max(1, r_open // 2), periodic=periodic)
    if float(np.mean(spec_s > 0.18)) > 0.28 or float(np.max(spec_s)) < 0.12:
        return rgb, np.zeros((h, w), dtype=np.float32)

    spec_halo_s = np.clip(
        np.maximum(spec_s, fft_gaussian_2d(spec_s, max(3.5, sdim * 0.032), periodic=periodic) * 1.85),
        0.0, 1.0,
    ).astype(np.float32)
    spec_halo = upsample_2d(spec_halo_s, h, w) if (sh, sw) != (h, w) else spec_halo_s

    s_rem = float(np.clip(specular_removal, 0.0, 1.0))
    if s_rem <= 1e-4 or skip_neutral_cut:
        return rgb, spec_halo

    # Operate only inside the tight bounding box of specular pixels (huge speedup & RAM savings at 2K/4K!).
    ys_nz, xs_nz = np.nonzero(spec_halo_s > np.float32(1e-3))
    if ys_nz.size == 0:
        return rgb, spec_halo
    sy0, sy1 = max(0, int(ys_nz.min()) - 2), min(sh, int(ys_nz.max()) + 3)
    sx0, sx1 = max(0, int(xs_nz.min()) - 2), min(sw, int(xs_nz.max()) + 3)
    y0, y1 = max(0, int(math.floor(sy0 * h / float(sh)))), min(h, int(math.ceil(sy1 * h / float(sh))))
    x0, x1 = max(0, int(math.floor(sx0 * w / float(sw)))), min(w, int(math.ceil(sx1 * w / float(sw))))
    bh, bw = max(1, y1 - y0), max(1, x1 - x0)

    w_diff_s = np.power(np.clip(1.0 - spec_halo_s * 1.25, 0.0, 1.0), 3.0) + 1e-4
    sig_nc = max(8.0, sdim * 0.085)
    w_blur_s = np.maximum(fft_gaussian_2d(w_diff_s, sig_nc, periodic=periodic), 1e-4)
    diff_s = np.clip(fft_gaussian_rgb(rgb_s * w_diff_s[..., None], sig_nc, periodic=periodic) / w_blur_s[..., None], 0.0, 1.0)

    rgb_sub = rgb[y0:y1, x0:x1]
    halo_sub = spec_halo[y0:y1, x0:x1]
    diff_sub = upsample_2d(diff_s[sy0:sy1, sx0:sx1], bh, bw) if (sh, sw) != (h, w) else diff_s[y0:y1, x0:x1]
    local_sub = upsample_2d(base_l[sy0:sy1, sx0:sx1], bh, bw) if (sh, sw) != (h, w) else base_l[y0:y1, x0:x1]

    luma_sub = luminance(rgb_sub)
    cmax_sub = np.maximum(rgb_sub[..., 0], rgb_sub[..., 1])
    np.maximum(cmax_sub, rgb_sub[..., 2], out=cmax_sub)
    cmin_sub = np.minimum(rgb_sub[..., 0], rgb_sub[..., 1])
    np.minimum(cmin_sub, rgb_sub[..., 2], out=cmin_sub)

    achrom_cut = np.minimum(
        cmin_sub * np.float32(0.96),
        np.maximum(np.float32(0.0), luma_sub - local_sub * np.float32(1.05)) * np.float32(s_rem * 1.15) * halo_sub,
    )
    rgb_despec = np.maximum(np.float32(0.0), rgb_sub - achrom_cut[..., None])
    l_ds = luminance(rgb_despec)
    micro_l = (l_ds - fft_gaussian_2d(l_ds, max(1.8, dim * 0.010), periodic=False))[..., None]
    clip_w = np.clip((cmax_sub - np.float32(0.78)) / np.float32(0.20), np.float32(0.0), np.float32(1.0))
    blend = np.clip(halo_sub * np.float32(s_rem) * (np.float32(0.35) + np.float32(0.60) * clip_w), np.float32(0.0), np.float32(0.92))[..., None]
    diff_sub += np.float32(0.35) * micro_l
    np.clip(diff_sub, np.float32(0.0), np.float32(1.0), out=diff_sub)
    diff_sub -= rgb_despec
    diff_sub *= blend
    rgb_despec += diff_sub
    np.clip(rgb_despec, np.float32(0.0), np.float32(1.0), out=rgb_despec)
    if (y0, y1, x0, x1) == (0, h, 0, w):
        return rgb_despec, spec_halo
    out = rgb.copy()
    out[y0:y1, x0:x1] = rgb_despec
    return out, spec_halo


def _flatten_illumination(rgb, delight_strength, periodic=False):
    """Phase 2: 2D quadratic log-RGB detrend (zero border bias) + edge-preserving residual flatten."""
    d_str = float(np.clip(delight_strength, 0.0, 1.0))
    if d_str <= 1e-4:
        return rgb
    h, w = rgb.shape[:2]
    rgb_s = downsample_to_max(rgb, 128)
    sh, sw = rgb_s.shape[:2]
    yy = np.linspace(-1.0, 1.0, sh, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, sw, dtype=np.float32)[None, :]
    x_grid = np.broadcast_to(xx, (sh, sw)).ravel()
    y_grid = np.broadcast_to(yy, (sh, sw)).ravel()
    A = np.stack([np.ones_like(x_grid), x_grid, y_grid, x_grid * x_grid, x_grid * y_grid, y_grid * y_grid], axis=1)

    l_s = luminance(rgb_s)
    p15, p92 = fast_percentile(l_s, 15), fast_percentile(l_s, 92)
    w_fit = np.clip((l_s - p15 * 0.5) / max(0.05, p92 - p15 * 0.5), 0.15, 1.0).ravel()
    Aw = A * w_fit[:, None]

    poly_gain_s = np.empty((sh, sw, 3), dtype=np.float32)
    for c in range(3):
        log_c = np.log(np.maximum(rgb_s[..., c], 2e-3)).ravel()
        coef, *_ = np.linalg.lstsq(Aw, log_c * w_fit, rcond=None)
        fit = (A @ coef).reshape((sh, sw)).astype(np.float32)
        dev = np.clip(fit - float(np.median(fit)), -0.95, 0.95)
        poly_gain_s[..., c] = np.exp(-d_str * 0.85 * dev)

    rgb_detrend_s = np.clip(rgb_s * poly_gain_s, 0.0, 1.0)
    log_l_s = np.log(np.maximum(luminance(rgb_detrend_s), 2e-3))
    res_illum = fft_gaussian_2d(log_l_s, max(10.0, min(sh, sw) * 0.16), periodic=periodic)
    res_dev = np.clip(res_illum - float(np.median(res_illum)), -0.65, 0.65)
    total_gain_s = poly_gain_s * np.exp(-d_str * 0.55 * res_dev).astype(np.float32)[..., None]
    total_gain = upsample_2d(total_gain_s, h, w) if (sh, sw) != (h, w) else total_gain_s

    scaled = rgb * total_gain
    mx2d = np.maximum(scaled[..., 0], scaled[..., 1])
    np.maximum(mx2d, scaled[..., 2], out=mx2d)
    knee = np.float32(0.90)
    if float(np.max(mx2d)) > 0.90:
        over = np.maximum(mx2d - knee, np.float32(0.0))
        mx_out = np.where(mx2d <= knee, mx2d, knee + np.float32(0.10) * (over / (over + np.float32(0.10))))
        scale_k = np.where(mx2d > np.float32(1e-6), mx_out / np.maximum(mx2d, np.float32(1e-6)), np.float32(1.0))
        scaled *= scale_k[..., None]
    np.clip(scaled, np.float32(0.0), np.float32(1.0), out=scaled)
    return scaled


def _lift_cast_shadows(rgb, shadow_removal, periodic=False):
    """Phase 3: Finlayson chromaticity-bucketed same-material lit-reference + Fast-Guided-Filter shadow lift."""
    h, w = rgb.shape[:2]
    luma = luminance(rgb)
    sh_rem = float(np.clip(shadow_removal, 0.0, 1.0))

    # Finlayson 1D illumination-invariant log-chromaticity (orthogonal to Planckian daylight (0.81, -0.59)).
    def _inv_chroma(c_rgb):
        lg = fast_log_unit(c_rgb[..., 1])
        out = fast_log_unit(c_rgb[..., 0])
        out -= lg
        out *= np.float32(0.59)
        lb = fast_log_unit(c_rgb[..., 2])
        lb -= lg
        lb *= np.float32(0.81)
        out += lb
        return out

    rgb_s = downsample_to_max(rgb, 192)
    sh, sw = rgb_s.shape[:2]
    sdim = float(min(sh, sw))
    l_s = luminance(rgb_s)
    inv_s = _inv_chroma(rgb_s)

    # Protect narrow dark crevices/grout from shadow lifting using morphological closing top-hat on proxy!
    r_crev = max(2, int(round(sdim * 0.018)))
    l_closed_s = morph_close_2d(l_s, r_crev, periodic=periodic)
    crev_s = np.clip((l_closed_s - l_s) / np.maximum(l_closed_s, 0.08), 0.0, 1.0)
    crev_prot_s = 1.0 - np.clip(crev_s * 2.2, 0.0, 0.92)
    crev_prot = upsample_2d(crev_prot_s, h, w) if (sh, sw) != (h, w) else crev_prot_s

    # Per-chromaticity-bucket lit reference: shadowed teal tiles compare ONLY against LIT teal tiles
    # (never hijacked by bright pale grout!), and cool blue outdoor shadows match warm sunlit tiles!
    lo_c, hi_c = float(np.percentile(inv_s, 1)), float(np.percentile(inv_s, 99))
    span_c = max(0.05, hi_c - lo_c)
    n_bins = 24
    bin_idx_s = np.clip(((inv_s - lo_c) / span_c * (n_bins - 1)).astype(np.int32), 0, n_bins - 1)
    lit_l_lut = np.empty(n_bins, dtype=np.float32)
    lit_rgb_lut = np.empty((n_bins, 3), dtype=np.float32)
    glob_p82 = float(np.percentile(l_s, 82))
    glob_rgb = np.mean(rgb_s[l_s >= glob_p82], axis=0) if np.any(l_s >= glob_p82) else np.mean(rgb_s, axis=(0, 1))
    for b in range(n_bins):
        sel = (bin_idx_s == b) & (crev_prot_s > 0.5)
        if int(np.sum(sel)) >= 24:
            ls_b = l_s[sel]
            p_hi = float(np.percentile(ls_b, 80))
            lit_l_lut[b] = p_hi
            hi_sel = sel & (l_s >= p_hi * 0.92)
            lit_rgb_lut[b] = np.mean(rgb_s[hi_sel], axis=0) if np.any(hi_sel) else glob_rgb
        else:
            lit_l_lut[b] = glob_p82
            lit_rgb_lut[b] = glob_rgb

    # Compute coherent spatial shadow mask at proxy resolution, then edge-snap to full-res luma via Guided Filter.
    ref_luma_s = np.maximum(lit_l_lut[bin_idx_s], np.float32(0.04))
    raw_def_s = np.clip((ref_luma_s - l_s) / np.maximum(ref_luma_s, np.float32(0.06)), 0.0, 1.0) * crev_prot_s
    broad_def_s = fft_gaussian_2d(raw_def_s, max(2.0, sdim * 0.045), periodic=periodic)
    coherent_s = np.clip((broad_def_s - np.float32(0.08)) / np.float32(0.16), 0.0, 1.0)
    raw_mask_s = np.clip(raw_def_s * (np.float32(0.25) + np.float32(0.75) * coherent_s), 0.0, 1.0)

    # Fast Guided Filter snaps shadow mask tightly to true cast-shadow boundaries with zero halo ringing!
    r_guide = max(4, min(18, int(round(min(h, w) * 0.016))))
    shadow_mask = np.clip(guided_filter_gray(luma, raw_mask_s, radius=r_guide, eps=0.004, periodic=periodic), 0.0, 1.0).astype(np.float32)

    if sh_rem <= 1e-4 or float(np.max(shadow_mask)) < 0.05:
        return rgb, shadow_mask

    # Lift only within the tight bounding box of shadowed pixels to avoid touching unshadowed 2K/4K pixels.
    ys_s, xs_s = np.nonzero(shadow_mask > np.float32(0.01))
    if ys_s.size == 0:
        return rgb, shadow_mask
    y0, y1 = int(ys_s.min()), int(ys_s.max()) + 1
    x0, x1 = int(xs_s.min()), int(xs_s.max()) + 1
    rgb_sub = rgb[y0:y1, x0:x1]
    luma_sub = luma[y0:y1, x0:x1]
    sm_sub = shadow_mask[y0:y1, x0:x1]
    cp_sub = crev_prot[y0:y1, x0:x1]

    inv_sub = _inv_chroma(rgb_sub)
    b_sub = np.clip(((inv_sub - lo_c) / span_c * (n_bins - 1)).astype(np.int32), 0, n_bins - 1)
    ref_luma = np.maximum(lit_l_lut[b_sub], np.float32(0.04))
    ref_rgb = np.clip(lit_rgb_lut[b_sub], np.float32(0.0), np.float32(1.0))

    max_lift = np.float32(1.0 + 3.8 * sh_rem)
    w_lift = np.clip(sm_sub * np.float32(1.35), np.float32(0.0), np.float32(1.0))
    w_lift *= np.float32(sh_rem)
    w_lift *= cp_sub
    luma_ratio = np.clip(ref_luma / np.maximum(luma_sub, np.float32(0.025)), np.float32(1.0), max_lift)
    out = rgb.copy()
    out_sub = out[y0:y1, x0:x1]
    for c in range(3):
        t_c = np.clip(ref_rgb[..., c] / np.maximum(rgb_sub[..., c], np.float32(0.025)), np.float32(1.0), max_lift)
        g_c = np.float32(1.0) + w_lift * ((np.float32(0.55) * t_c + np.float32(0.45) * luma_ratio) - np.float32(1.0))
        out_sub[..., c] = np.clip(rgb_sub[..., c] * g_c, np.float32(0.0), np.float32(1.0))
    return out, shadow_mask


def delight_albedo(rgb_lin, *, delight_strength=0.65, shadow_removal=0.55, specular_removal=0.60, periodic=False, is_metal=False):
    """Strip specular glare, uneven illumination, and cast shadows from linear RGB."""
    rgb = np.clip(np.asarray(rgb_lin, dtype=np.float32), 0.0, 1.0)
    rgb, spec_halo = _remove_specular_glare(rgb, specular_removal, periodic=periodic, skip_neutral_cut=is_metal)
    rgb = _flatten_illumination(rgb, delight_strength, periodic=periodic)
    rgb, shadow_mask = _lift_cast_shadows(rgb, shadow_removal, periodic=periodic)
    return rgb.astype(np.float32), spec_halo.astype(np.float32), shadow_mask


def classify_surface_type(rgb_lin, spec_ev=None):
    """Resolution- & lighting-invariant surface preset classifier on canonical 256x256 proxy."""
    small = downsample_to_max(rgb_lin, 256)
    h, w = small.shape[:2]
    luma = luminance(small)
    cmax, cmin = np.max(small, axis=-1), np.min(small, axis=-1)
    sat = (cmax - cmin) / np.maximum(cmax, 1e-4)
    mean_sat = float(np.mean(sat))
    p90_sat = float(np.percentile(sat, 90))
    l_std = float(np.std(luma))
    l_dyn = float(np.percentile(luma, 98) - np.percentile(luma, 50))

    if l_std < 0.008 and mean_sat < 0.12:
        return "CONCRETE_PLASTER"

    log_l = np.log(np.maximum(luma, 0.02))
    smooth_s = fft_gaussian_2d(log_l, 1.8, periodic=False)
    micro_weber = float(np.std(log_l - smooth_s))
    mid_weber = float(np.std(smooth_s - fft_gaussian_2d(log_l, 4.5, periodic=False)))

    coh_map, energy_map = structure_tensor_coherency(luma, sigma=3.0, periodic=False)
    e_hi = energy_map > max(1e-5, float(np.percentile(energy_map, 65)))
    mean_coh = float(np.mean(coh_map[e_hi])) if np.any(e_hi) else float(np.mean(coh_map))

    gx, gy = scharr_grad(luma, periodic=False)
    g_th = max(0.025, float(np.percentile(np.hypot(gx, gy), 86)) * 0.70)
    h_edges = (np.abs(gy) > g_th) & (np.abs(gx) < g_th * 0.55)
    v_edges = (np.abs(gx) > g_th) & (np.abs(gy) < g_th * 0.55)
    diag_edges = (np.abs(gx) > g_th * 0.65) & (np.abs(gy) > g_th * 0.65)
    fh, fv, fd = float(np.mean(h_edges)), float(np.mean(v_edges)), float(np.mean(diag_edges))
    grid_2d = (min(fh, fv) / max(1e-4, fd + 0.006)) if (fh > 0.012 and fv > 0.012) else 0.0
    aniso_1d = abs(fh - fv) / max(1e-4, fh + fv)

    win = np.outer(np.hanning(h), np.hanning(w)).astype(np.float32)
    spec_fft = np.abs(np.fft.rfft2((luma - float(np.mean(luma))) * win))
    fr = np.hypot(np.fft.fftfreq(h)[:, None], np.fft.rfftfreq(w)[None, :])
    tot_e = float(np.sum(spec_fft[fr > 0.02] ** 2)) + 1e-8
    hi_pow = spec_fft[fr > 0.06] ** 2
    hi_freq_ratio = float(np.sum(hi_pow)) / tot_e
    hi_peak_ratio = float(np.max(hi_pow) / (float(np.mean(hi_pow)) + 1e-8)) if hi_pow.size else 0.0
    spec_score = float(np.mean(downsample_to_max(spec_ev, 256) > 0.18)) if spec_ev is not None else 0.0

    # 1. Peaked periodic fabric weave (covers coarse denim to fine linen, excludes flat-spectrum concrete noise!).
    if hi_freq_ratio > 0.34 and hi_peak_ratio > 28.0 and grid_2d < 2.2 and mean_coh < 0.72:
        return "FABRIC"

    # 2. 1D strong directional structure: Wood planks (warm brown hue) vs Brushed Metal!
    r_mean, g_mean, b_mean = float(np.mean(small[..., 0])), float(np.mean(small[..., 1])), float(np.mean(small[..., 2]))
    warm_wood_hue = (r_mean > g_mean * 1.08) and (g_mean > b_mean * 1.08) and (mean_sat > 0.24)
    if (aniso_1d > 0.38 or mean_coh > 0.68) and grid_2d < 1.8:
        if warm_wood_hue:
            return "WOOD"
        if mean_sat < 0.28 and float(np.mean(luma)) > 0.22:
            return "METAL"

    # 3. 2D Orthogonal Grid: Ceramic Tile (smooth eroded tile faces) vs Brick/Stone (granular faces).
    if grid_2d > 1.65:
        interior_raw = (~(h_edges | v_edges | diag_edges)).astype(np.float32)
        interior = morph_erode_2d(interior_raw, 4, periodic=False) > 0.5
        face_micro = float(np.std((log_l - smooth_s)[interior])) if float(np.mean(interior)) > 0.15 else micro_weber
        if face_micro < 0.045 and (spec_score > 0.004 or p90_sat > 0.22 or float(np.percentile(luma, 80)) > 0.55):
            return "CERAMIC_TILE"
        return "BRICK_STONE"

    # 4. Metal & Patina (neutral specular/brushed or warm glossy gold/copper, never flat white!).
    if (mean_sat < 0.22 and l_std > 0.015 and (spec_score > 0.012 or (l_dyn > 0.14 and micro_weber < 0.10))
            and float(np.mean(luma)) > 0.18):
        return "METAL"
    if spec_score > 0.025 and micro_weber < 0.06 and warm_wood_hue and float(np.mean(luma)) > 0.25:
        return "METAL"

    if mean_sat < 0.18:
        return "CONCRETE_PLASTER"
    if mean_sat > 0.24 and micro_weber < 0.09 and mid_weber < 0.12:
        return "LEATHER"
    return "ORGANIC"
