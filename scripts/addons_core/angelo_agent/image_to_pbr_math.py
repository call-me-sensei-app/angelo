# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local single-image to 5-map PBR engine: Height, UV-octave Normal, GTAO & Roughness/Metallic."""

import math
import time

import numpy as np

from .image_to_pbr_delight import classify_surface_type, delight_albedo  # noqa: F401
from .image_to_pbr_filters import (
    bleed_alpha_rgb,
    downsample_to_max,
    fast_log_unit,
    fast_percentile,
    fft_gaussian_2d,
    linear_to_srgb,
    luminance,
    make_seamless_linear,
    morph_close_2d,
    morph_open_2d,
    resize_rgba_bilinear,
    sanitize_rgba,
    scharr_grad,
    srgb_to_linear,
    structure_tensor_coherency,
    upsample_2d,
)
from .image_to_pbr_spec import resolved_pbr_params


def _frankot_chellappa_sfs(rgb_lin, l_alb_s, spec_ev, out_shape, periodic=False):
    """Directional shape-from-shading height cue via compact <=256 FFT Frankot-Chellappa integration."""
    h, w = out_shape
    sh, sw = l_alb_s.shape
    step_y, step_x = max(1, h // max(sh, 1)), max(1, w // max(sw, 1))
    rgb_sub = rgb_lin[::step_y, ::step_x]
    l_raw = luminance(rgb_sub)
    if l_raw.shape != (sh, sw):
        l_raw = upsample_2d(l_raw, sh, sw)
    shade = np.log(np.maximum(l_raw, np.float32(0.015))) - np.log(np.maximum(l_alb_s, np.float32(0.015)))
    shade = shade - fft_gaussian_2d(shade, max(3.0, min(sh, sw) * 0.06), periodic=periodic)
    if spec_ev is not None:
        spec_sub = spec_ev[::step_y, ::step_x]
        if spec_sub.shape != (sh, sw):
            spec_sub = upsample_2d(spec_sub, sh, sw)
        shade = shade * np.clip(np.float32(1.0) - spec_sub * np.float32(1.4), np.float32(0.0), np.float32(1.0))
    if float(np.std(shade)) < 0.025:
        return None
    s_small = downsample_to_max(shade, 128)
    gx, gy = scharr_grad(s_small, periodic=periodic)
    ang = math.atan2(float(np.mean(gy * np.abs(s_small))), float(np.mean(gx * np.abs(s_small))) + 1e-8)
    proj = gx * math.cos(ang) + gy * math.sin(ang)
    if float(np.abs(np.mean(proj)) / (float(np.mean(np.hypot(gx, gy))) + 1e-5)) < 0.12:
        return None
    P = np.fft.rfft2(shade * math.cos(ang))
    Q = np.fft.rfft2(shade * math.sin(ang))
    wy = (2.0 * math.pi * np.fft.fftfreq(sh)).astype(np.float32)[:, None]
    wx = (2.0 * math.pi * np.fft.rfftfreq(sw)).astype(np.float32)[None, :]
    H_hat = (-1j * wx * P - 1j * wy * Q) / (wx * wx + wy * wy + 1e-4)
    H_hat[0, 0] = 0.0
    h_sfs = np.fft.irfft2(H_hat, s=(sh, sw)).astype(np.float32)
    h_std = float(np.std(h_sfs))
    if h_std < 1e-5:
        return None
    h_sfs = np.clip(0.5 + 0.18 * (h_sfs / h_std), 0.0, 1.0).astype(np.float32)
    return upsample_2d(h_sfs, h, w) if (sh, sw) != (h, w) else h_sfs


def _detect_grout_and_height(rgb_lin, albedo_lin, cfg, periodic, spec_ev=None):
    """Estimate multi-scale Height map & recessed crevice mask with geometry-based grout polarity."""
    h, w = albedo_lin.shape[:2]
    dim = float(min(h, w))
    luma_alb = luminance(albedo_lin)
    no_glare = (
        np.clip(1.0 - 0.65 * fft_gaussian_2d(spec_ev, max(2.0, dim * 0.01), periodic=periodic), 0.35, 1.0)
        if spec_ev is not None else np.ones((h, w), dtype=np.float32)
    )

    if max(h, w) > 512:
        l_512 = downsample_to_max(luma_alb, 512)
        s_scale = float(min(l_512.shape)) / max(dim, 1.0)
        l_fine = upsample_2d(fft_gaussian_2d(l_512, max(0.8, max(1.2, dim * 0.004) * s_scale), periodic=periodic), h, w)
        l_mid = upsample_2d(fft_gaussian_2d(l_512, max(1.2, max(4.0, dim * 0.022) * s_scale), periodic=periodic), h, w)
        l_broad = upsample_2d(fft_gaussian_2d(l_512, max(3.0, max(12.0, dim * 0.085) * s_scale), periodic=periodic), h, w)
        l_p = downsample_to_max(l_512, 256)
    else:
        l_fine = fft_gaussian_2d(luma_alb, max(1.2, dim * 0.004), periodic=periodic)
        l_mid = fft_gaussian_2d(luma_alb, max(4.0, dim * 0.022), periodic=periodic)
        l_broad = fft_gaussian_2d(luma_alb, max(12.0, dim * 0.085), periodic=periodic)
        l_p = downsample_to_max(luma_alb, 256)
    hp_micro, bp_mid, bp_macro = luma_alb - l_fine, l_fine - l_mid, l_mid - l_broad

    dark_valley = np.clip((l_mid - l_fine) / np.maximum(l_mid + 0.08, 0.12), 0.0, 1.0)
    bright_ridge = np.clip((l_fine - l_mid) / np.maximum(1.0 - l_mid + 0.08, 0.12), 0.0, 1.0)

    bright_grout = False
    polarity = cfg["height_polarity"]
    if polarity == "BRIGHT_LOW":
        bright_grout = True
    elif polarity == "AUTO_GROUT":
        ng_p = downsample_to_max(no_glare, 256)
        r_top = max(3, int(round(min(l_p.shape) * 0.032)))
        w_th = np.maximum(0.0, l_p - morph_open_2d(l_p, r_top, periodic=periodic)) * ng_p
        b_th = np.maximum(0.0, morph_close_2d(l_p, r_top, periodic=periodic) - l_p) * ng_p
        coh_p, _ = structure_tensor_coherency(l_p, sigma=2.0, periodic=periodic)
        w_net = float(np.mean(w_th * (0.25 + 0.75 * coh_p)))
        b_net = float(np.mean(b_th * (0.25 + 0.75 * coh_p)))
        w_frac = float(np.mean(w_th > max(0.035, fast_percentile(w_th, 75))))
        if 0.02 <= w_frac <= 0.38 and w_net > max(0.008, b_net * 1.25):
            bright_grout = True

    grad_norm = None
    if bright_grout:
        r_top = max(3, int(round(min(l_p.shape) * 0.032)))
        w_th_p = np.clip((l_p - morph_open_2d(l_p, r_top, periodic=periodic)) * 3.2, 0.0, 1.0)
        w_th_full = upsample_2d(w_th_p, h, w) if w_th_p.shape != (h, w) else w_th_p
        crevice = np.clip((0.55 * bright_ridge * 2.3 + 0.45 * w_th_full) * no_glare, 0.0, 1.0)
        crevice = np.clip(0.65 * crevice + 0.35 * fft_gaussian_2d(crevice, max(1.0, dim * 0.004), periodic=periodic), 0.0, 1.0)
        base_macro = 0.78 * (1.0 - crevice) + 0.22 * (0.5 - bp_macro * 0.9) * no_glare
        detail_sig = (0.35 * (-bp_mid) + 0.65 * (-hp_micro)) * no_glare
    else:
        gx_r, gy_r = scharr_grad(albedo_lin[..., 0], periodic=periodic)
        gx_g, gy_g = scharr_grad(albedo_lin[..., 1], periodic=periodic)
        gx_b, gy_b = scharr_grad(albedo_lin[..., 2], periodic=periodic)
        cgrad = np.sqrt(gx_r * gx_r + gy_r * gy_r + gx_g * gx_g + gy_g * gy_g + gx_b * gx_b + gy_b * gy_b)
        grad_norm = np.clip(cgrad / max(0.03, fast_percentile(cgrad, 96)), 0.0, 1.0).astype(np.float32)
        l_med = fast_percentile(luma_alb, 50)
        crevice = np.clip(
            (dark_valley * 2.4 + 0.28 * np.clip((l_med - luma_alb) * 2.2, 0.0, 1.0) * grad_norm) * no_glare,
            0.0, 1.0,
        )
        crevice = np.clip(0.65 * crevice + 0.35 * fft_gaussian_2d(crevice, max(1.0, dim * 0.004), periodic=periodic), 0.0, 1.0)
        rgb_sum = np.maximum(albedo_lin[..., 0] + albedo_lin[..., 1] + albedo_lin[..., 2], 1e-4)
        c_g0, c_g1 = scharr_grad(albedo_lin[..., 0] / rgb_sum, periodic=periodic)
        c_g2, c_g3 = scharr_grad(albedo_lin[..., 2] / rgb_sum, periodic=periodic)
        chroma_edge = np.exp(-22.0 * (c_g0 * c_g0 + c_g1 * c_g1 + c_g2 * c_g2 + c_g3 * c_g3))
        base_macro = (0.48 * luma_alb * (0.55 + 0.45 * chroma_edge) + 0.27 * (0.5 + bp_macro * 1.4) + 0.25 * (1.0 - crevice)) * no_glare
        detail_sig = (0.48 * bp_mid + 0.65 * hp_micro) * no_glare

    sfs_h = _frankot_chellappa_sfs(rgb_lin, l_p, spec_ev, (h, w), periodic=periodic)
    if sfs_h is not None:
        base_macro = 0.80 * base_macro + 0.20 * sfs_h

    raw_h = (
        base_macro
        - (0.58 * float(np.clip(cfg["crevice_depth"], 0.0, 1.0))) * crevice
        + (0.42 * float(np.clip(cfg["height_detail"], 0.0, 1.0))) * detail_sig
    )
    lo, hi = fast_percentile(raw_h, 1.5), fast_percentile(raw_h, 98.5)
    raw_span = hi - lo
    if raw_span < 1e-4:
        height = np.full((h, w), 0.5, dtype=np.float32)
    else:
        span = max(raw_span, 0.12)
        height = np.clip(0.5 + (raw_h - 0.5 * (lo + hi)) / span, 0.0, 1.0).astype(np.float32)

    contrast = float(np.clip(cfg["height_contrast"], 0.1, 3.0))
    if abs(contrast - 1.0) > 1e-4:
        height = np.clip(0.5 + (height - 0.5) * contrast, 0.0, 1.0).astype(np.float32)
    if cfg["invert_height"]:
        height = (1.0 - height).astype(np.float32)
    return height, crevice.astype(np.float32), grad_norm, bright_grout


def compute_normal_map(height_hw, *, strength=1.25, normal_format="OPENGL", periodic=False, bottom_up=True):
    """Aspect- & resolution-invariant UV-octave Scharr tangent-space normal map in [0, 1] RGB."""
    h_arr = np.asarray(height_hw, dtype=np.float32)
    h, w = h_arr.shape
    dim = float(min(h, w))
    if dim > 512:
        h_half = downsample_to_max(h_arr, max(h, w) // 2)
        s_scale = float(min(h_half.shape)) / max(dim, 1.0)
        h_oct1 = fft_gaussian_2d(h_arr, max(0.8, dim * 0.0015), periodic=periodic)
        h_lo_half = (
            np.float32(0.35) * fft_gaussian_2d(h_half, max(0.8, max(1.5, dim * 0.0045) * s_scale), periodic=periodic)
            + np.float32(0.15) * fft_gaussian_2d(h_half, max(1.8, max(3.5, dim * 0.0110) * s_scale), periodic=periodic)
        )
        h_mix = np.float32(0.50) * h_oct1 + upsample_2d(h_lo_half, h, w)
    else:
        h_oct2 = fft_gaussian_2d(h_arr, max(1.5, dim * 0.0045), periodic=periodic)
        h_oct3 = fft_gaussian_2d(h_arr, max(3.5, dim * 0.0110), periodic=periodic)
        h_mix = np.float32(0.50) * h_arr + np.float32(0.35) * h_oct2 + np.float32(0.15) * h_oct3
    gx, gy = scharr_grad(h_mix, periodic=periodic)

    sx = float(strength) * 4.5 * (float(w) / 512.0)
    sy = float(strength) * 4.5 * (float(h) / 512.0)

    nx = -gx * sx
    is_opengl = str(normal_format).upper() != "DIRECTX"
    ny = (-gy * sy) if (bool(bottom_up) == is_opengl) else (gy * sy)
    inv_len = 1.0 / np.sqrt(nx * nx + ny * ny + 1.0 + 1e-12)
    rgb = np.empty((h, w, 3), dtype=np.float32)
    rgb[..., 0] = np.clip(0.5 * (nx * inv_len) + 0.5, 0.0, 1.0)
    rgb[..., 1] = np.clip(0.5 * (ny * inv_len) + 0.5, 0.0, 1.0)
    rgb[..., 2] = np.clip(0.5 * inv_len + 0.5, 0.0, 1.0)
    return rgb


def compute_ao_map(height_hw, crevice_hw=None, *, strength=1.0, periodic=False):
    """UV-normalized tangent-aware cosine-weighted GTAO/HBAO on canonical <=512 pyramid + micro-cavity."""
    h_arr = np.asarray(height_hw, dtype=np.float32)
    h, w = h_arr.shape
    ao_str = float(np.clip(strength, 0.0, 2.0))
    if ao_str <= 1e-4:
        return np.ones((h, w), dtype=np.float32)

    work = downsample_to_max(h_arr, 512)
    wh, ww = work.shape
    dim = float(min(wh, ww))
    max_r = max(4, min(28, int(round(dim * 0.032))))
    radii = sorted({max(1, min(max_r, int(round(max_r * f)))) for f in (0.08, 0.18, 0.34, 0.55, 0.78, 1.0)})
    pad = max(radii) + 1
    hp = np.pad(work, pad, mode="wrap" if periodic else "edge")

    gx, gy = scharr_grad(work, periodic=periodic)
    z_scale = 0.032 * (512.0 / max(128.0, dim))
    occ = np.zeros((wh, ww), dtype=np.float32)
    for k in range(8):
        ang = (2.0 * math.pi * k) / 8.0
        ux, uy = math.cos(ang), math.sin(ang)
        t_slope = (gx * ux + gy * uy) / max(1e-4, z_scale)
        sin_t = t_slope / np.sqrt(1.0 + t_slope * t_slope)
        max_sin_h = np.maximum(sin_t, 0.0)
        for r in radii:
            dx, dy = int(round(ux * r)), int(round(uy * r))
            if dx == 0 and dy == 0:
                continue
            dist = math.hypot(dx, dy)
            hs = hp[pad + dy:pad + dy + wh, pad + dx:pad + dx + ww]
            falloff = max(0.15, 1.0 - (dist / float(max_r + 1.5)) ** 2)
            slope = (hs - work) / (dist * z_scale)
            sin_h = (slope / np.sqrt(1.0 + slope * slope)) * falloff + (1.0 - falloff) * sin_t
            max_sin_h = np.maximum(max_sin_h, sin_h)
        occ += np.maximum(0.0, max_sin_h - np.maximum(sin_t, 0.0))

    ao_macro = np.clip(1.0 - (occ / 8.0) * (0.95 * ao_str), 0.06, 1.0).astype(np.float32)
    ao = upsample_2d(ao_macro, h, w) if (wh, ww) != (h, w) else ao_macro

    p1 = np.pad(h_arr, 1, mode="wrap" if periodic else "edge")
    nbr_mean = 0.25 * (p1[:-2, 1:-1] + p1[2:, 1:-1] + p1[1:-1, :-2] + p1[1:-1, 2:])
    micro_cav = np.clip((nbr_mean - h_arr) * 3.5, 0.0, 1.0)
    ao *= (1.0 - 0.18 * min(1.5, ao_str) * micro_cav)
    if crevice_hw is not None:
        ao *= (1.0 - 0.12 * min(1.5, ao_str) * np.clip(crevice_hw, 0.0, 1.0))
    return np.clip(ao, 0.05, 1.0).astype(np.float32)


def estimate_roughness_and_metallic(
    albedo_lin, height_hw, ao_hw, crevice_hw, grad_norm_hw, spec_ev_hw, cfg, periodic=False,
):
    """Estimate cluster-anchored Roughness (no camera-flash stamp!) and bimodal Metallic map."""
    h, w = height_hw.shape
    dim = float(min(h, w))

    log_l = fast_log_unit(np.maximum(luminance(albedo_lin), np.float32(0.02)))
    l_smooth = fft_gaussian_2d(log_l, max(1.5, dim * 0.008), periodic=periodic)
    h_smooth = fft_gaussian_2d(height_hw, max(1.5, dim * 0.008), periodic=periodic)
    micro_var = np.sqrt(np.maximum(
        0.0, fft_gaussian_2d((height_hw - h_smooth) ** 2 + 0.25 * (log_l - l_smooth) ** 2, max(2.5, dim * 0.015), periodic=periodic),
    ))
    micro_norm = np.clip(micro_var / max(0.025, fast_percentile(micro_var, 92)), 0.0, 1.0)

    recess = np.clip(0.58 * crevice_hw + 0.42 * (1.0 - height_hw), 0.0, 1.0)
    cavity = np.clip(1.0 - ao_hw, 0.0, 1.0)
    curv = np.clip((height_hw - h_smooth) * np.float32(4.0), 0.0, 1.0)
    wear_term = float(cfg.get("edge_wear_sign", 0.0)) * 0.14 * curv

    raised_mask = np.clip(1.0 - crevice_hw * 1.4, 0.0, 1.0)
    spec_prior = 0.20 * min(1.0, float(np.mean(spec_ev_hw > 0.16)) * 8.0) * raised_mask

    raw_r = 0.48 * recess + 0.24 * micro_norm + 0.18 * cavity + wear_term - spec_prior
    lo, hi = fast_percentile(raw_r, 3.0), fast_percentile(raw_r, 97.0)
    raw_span = hi - lo
    if raw_span < 1e-4:
        r_unit = np.full((h, w), 0.5, dtype=np.float32)
    else:
        span = max(raw_span, 0.35)
        r_unit = np.clip(0.5 + (raw_r - 0.5 * (lo + hi)) / span, 0.0, 1.0).astype(np.float32)

    r_con = float(np.clip(cfg["roughness_contrast"], 0.1, 3.0))
    if abs(r_con - 1.0) > 1e-4:
        r_unit = np.clip(0.5 + (r_unit - 0.5) * r_con, 0.0, 1.0).astype(np.float32)
    if cfg["roughness_invert"]:
        r_unit = (1.0 - r_unit).astype(np.float32)

    r_min, r_max = float(cfg["roughness_min"]), float(cfg["roughness_max"])
    roughness = np.clip(r_min + r_unit * (r_max - r_min), 0.02, 0.99).astype(np.float32)

    metallic = None
    if cfg["generate_metallic"]:
        r_c, g_c, b_c = albedo_lin[..., 0], albedo_lin[..., 1], albedo_lin[..., 2]
        cmax = np.maximum(np.maximum(r_c, g_c), b_c)
        cmin = np.minimum(np.minimum(r_c, g_c), b_c)
        sat = (cmax - cmin) / np.maximum(cmax, 1e-4)
        rust_hue = np.clip((r_c - g_c) / np.maximum(r_c, 0.05), 0.0, 1.0) * np.clip((r_c - b_c) / np.maximum(r_c, 0.05), 0.0, 1.0)
        rust_mask = np.clip(rust_hue * sat * 2.2 * (0.45 + 0.55 * np.maximum(micro_norm, recess)), 0.0, 1.0)
        non_metal_hue = np.clip((sat - 0.38) * 2.4, 0.0, 1.0) * np.where((r_c > g_c) & (g_c >= b_c), 0.25, 1.0)
        grime = np.clip(crevice_hw * (0.35 + 0.65 * micro_norm) + 0.30 * cavity * micro_norm, 0.0, 1.0)
        dielectric = np.clip(np.maximum(np.maximum(rust_mask * 1.35, non_metal_hue), grime * 0.95), 0.0, 1.0)
        metallic = (1.0 / (1.0 + np.exp(-9.0 * ((1.0 - dielectric) - 0.50)))).astype(np.float32)
    return roughness, metallic


def generate_pbr_maps(rgba_srgb_f32, params=None, *, is_linear=False, bottom_up=True):
    """Run the full audit-hardened local single-image -> 5-map (+optional Metallic) PBR pipeline."""
    t0 = time.perf_counter()
    rgba, src_is_linear = sanitize_rgba(rgba_srgb_f32, is_linear=is_linear)
    p = dict(params or {})
    res = int(p.get("resolution", 1024))
    warp_meta = None
    if p.get("quad_corners") is not None:
        from .studios.photo_peel.geometry import warp_perspective_quad
        rgba, warp_meta = warp_perspective_quad(
            rgba,
            p["quad_corners"],
            edge_bends=p.get("edge_bends"),
            resolution=res,
            aspect_mode=p.get("aspect_mode", "AUTO"),
            manual_aspect=p.get("output_aspect", 1.0),
            is_linear=src_is_linear,
            bottom_up=bottom_up,
            preserve_rotation=bool(p.get("preserve_quad_rotation", False)),
        )
        rgb_lin = rgba[..., :3].copy() if src_is_linear else srgb_to_linear(rgba[..., :3])
        alpha = rgba[..., 3].copy()
        del rgba
    else:
        h, w = int(rgba.shape[0]), int(rgba.shape[1])
        target_hw = None
        if res > 0 and max(h, w) != res:
            scale = float(res) / float(max(h, w))
            target_hw = (max(4, int(round(h * scale))), max(4, int(round(w * scale))))
        elif res == 0 and max(h, w) > 4096:
            scale = 4096.0 / float(max(h, w))
            target_hw = (max(4, int(round(h * scale))), max(4, int(round(w * scale))))
        opaque = float(np.min(rgba[..., 3])) > 0.999
        if target_hw is not None and max(target_hw) > max(h, w):
            # Decode sRGB -> linear BEFORE upsampling (linear-light filtering + fewer LUT ops!).
            rgb_src = rgba[..., :3].copy() if src_is_linear else srgb_to_linear(rgba[..., :3])
            alpha_src = None if opaque else rgba[..., 3].copy()
            del rgba
            rgb_lin = upsample_2d(rgb_src, target_hw[0], target_hw[1])
            alpha = np.ones(target_hw, dtype=np.float32) if opaque else upsample_2d(alpha_src, target_hw[0], target_hw[1])
        else:
            if target_hw is not None:
                rgba = resize_rgba_bilinear(rgba, target_hw[0], target_hw[1])
            rgb_lin = rgba[..., :3].copy() if src_is_linear else srgb_to_linear(rgba[..., :3])
            alpha = rgba[..., 3].copy()
            del rgba
    if float(np.min(alpha)) < 0.99:
        rgb_lin = bleed_alpha_rgb(rgb_lin, alpha)

    req_surface = str(p.get("surface_type") or "AUTO").upper()
    pre_cfg = resolved_pbr_params(p, surface_override=(req_surface if req_surface != "AUTO" else "AUTO"))

    albedo_lin, spec_ev, shadow_mask = delight_albedo(
        rgb_lin, delight_strength=pre_cfg["delight_strength"],
        shadow_removal=pre_cfg["shadow_removal"], specular_removal=pre_cfg["specular_removal"],
        periodic=False, is_metal=(req_surface == "METAL"),
    )

    seamless_mode = pre_cfg["seamless_mode"]
    periodic = seamless_mode != "OFF"
    seamless_meta = {}
    var_before = float(np.var(luminance(albedo_lin)))
    if seamless_mode == "STAMP":
        from .studios.photo_peel.seamless import stamp_seamless_linear
        albedo_lin, [rgb_lin, spec_ev, shadow_mask, alpha], seamless_meta = stamp_seamless_linear(
            albedo_lin,
            extras=(rgb_lin, spec_ev, shadow_mask, alpha),
            density=pre_cfg["stamp_density"],
            hardness=pre_cfg["stamp_hardness"],
            scatter=pre_cfg["stamp_scatter"],
            ragged_edge=pre_cfg["stamp_ragged"],
            rotate=pre_cfg["stamp_rotate"],
            match_sides=pre_cfg["seamless_match_sides"],
            seed=pre_cfg["seamless_seed"],
        )
    elif seamless_mode == "STITCH":
        if any(k in p for k in ("seamless_mode", "seamless_align", "seamless_match_sides", "seamless_softness", "seamless_follow_detail", "seamless_seed")):
            from .studios.photo_peel.seamless import stitch_seamless_linear
            albedo_lin, [rgb_lin, spec_ev, shadow_mask, alpha], seamless_meta = stitch_seamless_linear(
                albedo_lin,
                extras=(rgb_lin, spec_ev, shadow_mask, alpha),
                overlap=pre_cfg["seamless_blend"],
                softness=pre_cfg["seamless_softness"],
                follow_detail=pre_cfg["seamless_follow_detail"],
                align_pattern=pre_cfg["seamless_align"],
                match_sides=pre_cfg["seamless_match_sides"],
                seed=pre_cfg["seamless_seed"],
            )
        else:
            albedo_lin, [rgb_lin, spec_ev, shadow_mask, alpha] = make_seamless_linear(
                albedo_lin, extras=(rgb_lin, spec_ev, shadow_mask, alpha),
                blend_width=pre_cfg["seamless_blend"],
            )
    var_ratio = (float(np.var(luminance(albedo_lin))) / var_before) if var_before > 1e-6 else 1.0

    inferred = classify_surface_type(albedo_lin, spec_ev=spec_ev) if req_surface == "AUTO" else req_surface
    cfg = resolved_pbr_params(p, surface_override=inferred)

    height, crevice, grad_norm, bright_grout = _detect_grout_and_height(
        rgb_lin, albedo_lin, cfg, periodic, spec_ev=spec_ev,
    )
    del rgb_lin
    normal = compute_normal_map(
        height, strength=cfg["normal_strength"], normal_format=cfg["normal_format"],
        periodic=periodic, bottom_up=bottom_up,
    )
    ao = compute_ao_map(height, crevice_hw=crevice, strength=cfg["ao_strength"], periodic=periodic)
    roughness, metallic = estimate_roughness_and_metallic(
        albedo_lin, height, ao, crevice, grad_norm, spec_ev, cfg, periodic=periodic,
    )

    base_srgb = np.empty((albedo_lin.shape[0], albedo_lin.shape[1], 4), dtype=np.float32)
    base_srgb[..., :3] = linear_to_srgb(albedo_lin)
    base_srgb[..., 3] = np.clip(alpha, 0.0, 1.0)
    del albedo_lin

    seam_err = float(max(
        np.mean(np.abs(base_srgb[:, 0, :3] - base_srgb[:, -1, :3])),
        np.mean(np.abs(base_srgb[0, :, :3] - base_srgb[-1, :, :3])),
    ))
    diagnostics = {
        "width": int(base_srgb.shape[1]),
        "height": int(base_srgb.shape[0]),
        "requested_surface": req_surface,
        "detected_surface": inferred,
        "bright_grout_detected": bool(bright_grout),
        "seamless": periodic,
        "seamless_mode": seamless_mode,
        "perspective_rectified": warp_meta is not None,
        "inferred_aspect": warp_meta["inferred_aspect"] if warp_meta is not None else round(float(base_srgb.shape[1]) / float(max(base_srgb.shape[0], 1)), 4),
        "used_aspect": warp_meta["used_aspect"] if warp_meta is not None else round(float(base_srgb.shape[1]) / float(max(base_srgb.shape[0], 1)), 4),
        "projective": bool(warp_meta["projective"]) if warp_meta is not None else False,
        "anisotropic_taps": int(warp_meta["anisotropic_taps"]) if warp_meta is not None else 1,
        "has_edge_bends": bool(warp_meta["has_edge_bends"]) if warp_meta is not None else False,
        "pattern_aligned": bool(seamless_meta.get("pattern_aligned", False)),
        "seam_error": round(seam_err, 5),
        "seamless_variance_ratio": round(var_ratio, 4),
        "roughness_mean": round(float(np.mean(roughness)), 4),
        "roughness_std": round(float(np.std(roughness)), 4),
        "ao_min": round(float(np.min(ao)), 4),
        "ao_mean": round(float(np.mean(ao)), 4),
        "shadow_lifted_frac": round(float(np.mean(shadow_mask > 0.15)), 4),
        "specular_removed_frac": round(float(np.mean(spec_ev > 0.15)), 4),
        "has_metallic": metallic is not None,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }
    return {
        "base_color": base_srgb, "roughness": roughness, "normal": normal,
        "height": height, "ao": ao, "metallic": metallic,
        "resolved_params": cfg, "diagnostics": diagnostics,
    }
