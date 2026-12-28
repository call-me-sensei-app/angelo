# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy pyramid filters, color transforms, guided filter & morphology for Image to PBR."""

import math

import numpy as np

from .image_to_pbr_seamless import encode_png_rgba, make_seamless_linear, make_seamless_rgba  # noqa: F401

_LUMA_W = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
_LUT_S2L = None
_LUT_L2S = None
_LUT_LOG = None


def fast_log_unit(x):
    """Fast LUT log(max(x, 1e-3)) for float32 arrays in [0, 1] (~10x faster than scalar logf)."""
    global _LUT_LOG
    if _LUT_LOG is None:
        g = np.linspace(0.0, 1.0, 65536, dtype=np.float32)
        _LUT_LOG = np.log(np.maximum(g, np.float32(1e-3))).astype(np.float32)
    idx = np.clip(np.asarray(x, dtype=np.float32), np.float32(0.0), np.float32(1.0))
    idx *= np.float32(65535.0)
    idx += np.float32(0.5)
    return _LUT_LOG[idx.astype(np.uint16)]


def srgb_to_linear(rgb):
    """Fast IEC 61966-2-1 sRGB -> linear decode via 16-bit LUT (<1.8e-5 max err)."""
    global _LUT_S2L
    if _LUT_S2L is None:
        g = np.linspace(0.0, 1.0, 65536, dtype=np.float32)
        _LUT_S2L = np.where(g <= 0.04045, g / 12.92, np.power((g + 0.055) / 1.055, 2.4)).astype(np.float32)
    idx = np.clip(np.asarray(rgb, dtype=np.float32), 0.0, 1.0)
    idx *= np.float32(65535.0)
    idx += np.float32(0.5)
    return _LUT_S2L[idx.astype(np.uint16)]


def linear_to_srgb(rgb):
    """Fast IEC 61966-2-1 linear -> sRGB encode via sqrt-indexed 16-bit LUT (<1.2e-5 max err)."""
    global _LUT_L2S
    if _LUT_L2S is None:
        g = np.linspace(0.0, 1.0, 65536, dtype=np.float32)
        u = g * g
        _LUT_L2S = np.where(
            u <= 0.0031308, u * 12.92, 1.055 * np.power(np.maximum(u, 1e-8), 1.0 / 2.4) - 0.055,
        ).astype(np.float32)
    idx = np.clip(np.asarray(rgb, dtype=np.float32), 0.0, 1.0)
    np.sqrt(idx, out=idx)
    idx *= np.float32(65535.0)
    idx += np.float32(0.5)
    return _LUT_L2S[idx.astype(np.uint16)]


def luminance(rgb):
    """Rec.709 luminance of an ``(H, W, 3)`` array."""
    return (rgb[..., 0] * _LUMA_W[0] + rgb[..., 1] * _LUMA_W[1] + rgb[..., 2] * _LUMA_W[2]).astype(np.float32)


def fast_percentile(arr, q):
    """Fast strided percentile targeting ~256x256 samples (16x-138x faster at 2K/4K, <0.002 delta)."""
    a = np.asarray(arr)
    if a.ndim >= 2:
        step = max(1, max(a.shape[0], a.shape[1]) // 256)
        a = a[::step, ::step]
    return float(np.percentile(a, q))


def sanitize_rgba(raw, *, is_linear=False):
    """Sanitize NaN/Inf, expand RGB->RGBA, and softly tone-compress HDR (>1.05) into [0, 1]."""
    arr = np.asarray(raw, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] not in (3, 4):
        raise ValueError("Image to PBR requires an (H, W, 3) or (H, W, 4) float32 image")
    clean = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=0.0).astype(np.float32, copy=False)
    h, w = int(clean.shape[0]), int(clean.shape[1])
    rgba = np.ones((h, w, 4), dtype=np.float32)
    rgb = np.maximum(clean[..., :3], 0.0)
    peak = float(np.max(rgb)) if rgb.size else 0.0
    if peak > 1.05:
        luma = luminance(rgb)
        p98 = max(1.0, fast_percentile(luma, 98.5))
        scaled = rgb * (1.0 / max(1.0, p98 * 0.85))
        l_sc = luminance(scaled)
        knee = 0.75
        hi = np.maximum(l_sc - knee, 0.0)
        l_out = np.where(l_sc <= knee, l_sc, knee + (1.0 - knee) * (hi / (hi + (1.0 - knee))))
        ratio = np.where(l_sc > 1e-6, l_out / np.maximum(l_sc, 1e-6), 1.0)
        rgb = np.clip(scaled * ratio[..., None], 0.0, 1.0)
    else:
        rgb = np.clip(rgb, 0.0, 1.0)
    rgba[..., :3] = rgb
    if clean.shape[2] == 4:
        rgba[..., 3] = np.clip(clean[..., 3], 0.0, 1.0)
    return rgba, bool(is_linear)


def next_5smooth(n):
    """Smallest 5-smooth integer >= n (2^a * 3^b * 5^c) to avoid pocketfft Bluestein prime slowdowns."""
    n = max(1, int(n))
    best = 1 << (n - 1).bit_length()
    p5 = 1
    while p5 < best:
        p3 = p5
        while p3 < best:
            v = p3
            while v < n:
                v <<= 1
            if v < best:
                best = v
            p3 *= 3
        p5 *= 5
    return int(best)


def _box_halve_2d(arr):
    """Fast row-first contiguous 2x2 area-average decimation on 2D or 3D array."""
    h, w = arr.shape[:2]
    h2, w2 = max(1, h // 2), max(1, w // 2)
    tr = arr[:h2 * 2, :w2 * 2]
    row = tr[0::2] + tr[1::2]
    out = (row[:, 0::2] + row[:, 1::2]) if arr.ndim == 2 else (row[:, 0::2, :] + row[:, 1::2, :])
    out *= np.float32(0.25)
    return out.astype(np.float32, copy=False)


def _bilinear_separable(arr, target_h, target_w):
    """In-place memory-lean separable bilinear resampling for 2D ``(H, W)`` or 3D ``(H, W, C)`` float32 arrays."""
    h, w = int(arr.shape[0]), int(arr.shape[1])
    th, tw = max(1, int(target_h)), max(1, int(target_w))
    if h == th and w == tw:
        return np.ascontiguousarray(arr, dtype=np.float32)
    cur = np.asarray(arr, dtype=np.float32)
    if w != tw:
        xs = np.linspace(0.0, max(0, w - 1), tw, dtype=np.float32)
        x0 = xs.astype(np.int32)
        tx = (xs - x0)[None, :] if cur.ndim == 2 else (xs - x0)[None, :, None]
        if tw >= w and w > 1:
            dx = np.empty_like(cur)
            dx[:, :-1] = cur[:, 1:] - cur[:, :-1]
            dx[:, -1] = 0.0
            out = np.take(dx, x0, axis=1)
            out *= tx
            out += np.take(cur, x0, axis=1)
        else:
            x1 = np.minimum(x0 + 1, w - 1)
            left = np.take(cur, x0, axis=1)
            out = np.take(cur, x1, axis=1)
            out -= left
            out *= tx
            out += left
        cur = out
    if h != th:
        ys = np.linspace(0.0, max(0, h - 1), th, dtype=np.float32)
        y0 = ys.astype(np.int32)
        ty = (ys - y0)[:, None] if cur.ndim == 2 else (ys - y0)[:, None, None]
        if th >= h and h > 1:
            dy = np.empty_like(cur)
            dy[:-1] = cur[1:] - cur[:-1]
            dy[-1] = 0.0
            out = np.take(dy, y0, axis=0)
            out *= ty
            out += np.take(cur, y0, axis=0)
        else:
            y1 = np.minimum(y0 + 1, h - 1)
            top = np.take(cur, y0, axis=0)
            out = np.take(cur, y1, axis=0)
            out -= top
            out *= ty
            out += top
        cur = out
    return np.ascontiguousarray(cur, dtype=np.float32)


def resize_rgba_bilinear(rgba_hw4, target_h, target_w):
    """Anti-aliased box-decimated + in-place separable bilinear resample of ``(H, W, 4)`` float32 array."""
    th, tw = max(4, int(target_h)), max(4, int(target_w))
    cur = np.asarray(rgba_hw4, dtype=np.float32)
    while cur.shape[0] >= th * 2 and cur.shape[1] >= tw * 2 and min(cur.shape[0], cur.shape[1]) >= 8:
        cur = _box_halve_2d(cur)
    return _bilinear_separable(cur, th, tw)


def downsample_to_max(arr, max_dim=256):
    """Anti-aliased downsample of 2D or 3D array so ``max(H, W) <= max_dim``."""
    cur = np.asarray(arr, dtype=np.float32)
    md = max(16, int(max_dim))
    while max(cur.shape[0], cur.shape[1]) >= md * 2 and min(cur.shape[0], cur.shape[1]) >= 8:
        cur = _box_halve_2d(cur)
    h, w = cur.shape[:2]
    if max(h, w) <= md:
        return np.ascontiguousarray(cur, dtype=np.float32)
    scale = float(md) / float(max(h, w))
    return _bilinear_separable(cur, max(4, int(round(h * scale))), max(4, int(round(w * scale))))


def upsample_2d(arr, target_h, target_w):
    """In-place separable bilinear upsample for 2D or 3D float32 arrays."""
    return _bilinear_separable(arr, target_h, target_w)


def _fft_gaussian_core(arr, sigma, periodic=False):
    """5-smooth-padded float32 FFT Gaussian blur on compact 2D or 3D array."""
    h, w = arr.shape[:2]
    s = float(sigma)
    if periodic:
        work, py0, px0, wh, ww = arr, 0, 0, h, w
    else:
        pad_y = min(max(1, h - 1), max(4, int(math.ceil(2.8 * s))))
        pad_x = min(max(1, w - 1), max(4, int(math.ceil(2.8 * s))))
        wh, ww = next_5smooth(h + 2 * pad_y), next_5smooth(w + 2 * pad_x)
        py0, px0 = (wh - h) // 2, (ww - w) // 2
        py1, px1 = wh - h - py0, ww - w - px0
        mode = "reflect" if (max(py0, py1) < h and max(px0, px1) < w) else "edge"
        pad_spec = ((py0, py1), (px0, px1)) if arr.ndim == 2 else ((py0, py1), (px0, px1), (0, 0))
        work = np.pad(arr, pad_spec, mode=mode)
    fy = np.fft.fftfreq(wh).astype(np.float32)[:, None]
    fx = np.fft.rfftfreq(ww).astype(np.float32)[None, :]
    kernel = np.exp(-2.0 * (math.pi ** 2) * (s * s) * (fy * fy + fx * fx)).astype(np.float32)
    if arr.ndim == 2:
        out = np.fft.irfft2(np.fft.rfft2(work) * kernel, s=(wh, ww)).astype(np.float32)
        return np.ascontiguousarray(out if periodic else out[py0:py0 + h, px0:px0 + w], dtype=np.float32)
    chans = []
    for c in range(arr.shape[2]):
        ch = np.fft.irfft2(np.fft.rfft2(work[..., c]) * kernel, s=(wh, ww)).astype(np.float32)
        chans.append(ch if periodic else ch[py0:py0 + h, px0:px0 + w])
    return np.ascontiguousarray(np.stack(chans, axis=-1), dtype=np.float32)


def _sep_gaussian_1d(arr, sigma, axis, periodic=False):
    """Exact float32 symmetric separable 1D Gaussian convolution with 1 reusable scratch buffer."""
    s = float(sigma)
    r = max(1, int(math.ceil(2.4 * s)))
    x = np.arange(-r, r + 1, dtype=np.float32)
    k = np.exp(-0.5 * (x / s) ** 2)
    k /= np.sum(k)
    mode = "wrap" if periodic else "edge"
    pad_spec = ((r, r), (0, 0)) if axis == 0 else ((0, 0), (r, r))
    if arr.ndim == 3:
        pad_spec = pad_spec + ((0, 0),)
    p = np.pad(arr, pad_spec, mode=mode)
    n = arr.shape[axis]
    out = np.multiply(p[r:r + n] if axis == 0 else (p[:, r:r + n] if arr.ndim == 2 else p[:, r:r + n, :]), np.float32(k[r]))
    buf = np.empty_like(out)
    if axis == 0:
        for d in range(1, r + 1):
            np.add(p[r - d:r - d + n], p[r + d:r + d + n], out=buf)
            buf *= np.float32(k[r + d])
            out += buf
    elif arr.ndim == 2:
        for d in range(1, r + 1):
            np.add(p[:, r - d:r - d + n], p[:, r + d:r + d + n], out=buf)
            buf *= np.float32(k[r + d])
            out += buf
    else:
        for d in range(1, r + 1):
            np.add(p[:, r - d:r - d + n, :], p[:, r + d:r + d + n, :], out=buf)
            buf *= np.float32(k[r + d])
            out += buf
    return out


def fft_gaussian_2d(field_hw, sigma, periodic=False):
    """Pyramid-accelerated Gaussian low-pass filter on 2D float32 array (zero full-res 2K/4K FFTs!)."""
    s = float(sigma)
    if s <= 0.25:
        return np.asarray(field_hw, dtype=np.float32).copy()
    arr = np.asarray(field_hw, dtype=np.float32)
    h, w = arr.shape
    cur, cur_s = arr, s
    while cur_s >= 2.1 and max(cur.shape[0], cur.shape[1]) > 192 and min(cur.shape[0], cur.shape[1]) >= 16:
        cur = _box_halve_2d(cur)
        cur_s *= 0.5
    if cur_s <= 2.4:
        blurred = _sep_gaussian_1d(_sep_gaussian_1d(cur, cur_s, 1, periodic), cur_s, 0, periodic)
    else:
        blurred = _fft_gaussian_core(cur, cur_s, periodic=periodic)
    return _bilinear_separable(blurred, h, w) if blurred.shape != (h, w) else blurred


def fft_gaussian_rgb(rgb_hw3, sigma, periodic=False):
    """Pyramid-accelerated shared-kernel Gaussian blur on ``(H, W, 3)`` array."""
    s = float(sigma)
    if s <= 0.25:
        return np.asarray(rgb_hw3, dtype=np.float32).copy()
    arr = np.asarray(rgb_hw3, dtype=np.float32)
    h, w = arr.shape[:2]
    cur, cur_s = arr, s
    while cur_s >= 2.1 and max(cur.shape[0], cur.shape[1]) > 192 and min(cur.shape[0], cur.shape[1]) >= 16:
        cur = _box_halve_2d(cur)
        cur_s *= 0.5
    if cur_s <= 2.4:
        blurred = _sep_gaussian_1d(_sep_gaussian_1d(cur, cur_s, 1, periodic), cur_s, 0, periodic)
    else:
        blurred = _fft_gaussian_core(cur, cur_s, periodic=periodic)
    return _bilinear_separable(blurred, h, w) if blurred.shape[:2] != (h, w) else blurred


def box_filter_2d(field_hw, radius, periodic=False):
    """Exact O(N) separable integral-image box filter on 2D float32 array."""
    r = max(1, int(radius))
    arr = np.asarray(field_hw, dtype=np.float32)
    h, w = arr.shape
    mode = "wrap" if periodic else "edge"
    k = float(2 * r + 1)
    ph = np.pad(arr, ((0, 0), (r, r)), mode=mode)
    cs = np.empty((h, ph.shape[1] + 1), dtype=np.float64)
    cs[:, 0] = 0.0
    np.cumsum(ph, axis=1, out=cs[:, 1:])
    tmp = ((cs[:, 2 * r + 1:] - cs[:, :-2 * r - 1]) / k).astype(np.float32)
    pv = np.pad(tmp, ((r, r), (0, 0)), mode=mode)
    csv = np.empty((pv.shape[0] + 1, w), dtype=np.float64)
    csv[0, :] = 0.0
    np.cumsum(pv, axis=0, out=csv[1:, :])
    return ((csv[2 * r + 1:, :] - csv[:-2 * r - 1, :]) / k).astype(np.float32)


def guided_filter_gray(guide_hw, src_hw, radius=8, eps=0.008, periodic=False):
    """Fast Guided Filter (He & Sun 2015) — computes (a, b) on <=256 proxy, applies at full res."""
    I_full = np.asarray(guide_hw, dtype=np.float32)
    p_in = np.asarray(src_hw, dtype=np.float32)
    h, w = I_full.shape
    if p_in.shape != (h, w):
        p = downsample_to_max(p_in, 256) if max(p_in.shape) > 256 else p_in
        I = _bilinear_separable(downsample_to_max(I_full, max(p.shape)), p.shape[0], p.shape[1]) if max(h, w) > max(p.shape) else _bilinear_separable(I_full, p.shape[0], p.shape[1])
        r = max(2, int(round(radius * (float(I.shape[0]) / float(h)))))
    elif max(h, w) > 256:
        I, p = downsample_to_max(I_full, 256), downsample_to_max(p_in, 256)
        r = max(2, int(round(radius * (float(I.shape[0]) / float(h)))))
    else:
        I, p, r = I_full, p_in, max(1, int(radius))
    mean_I = box_filter_2d(I, r, periodic=periodic)
    mean_p = box_filter_2d(p, r, periodic=periodic)
    var_I = np.maximum(0.0, box_filter_2d(I * I, r, periodic=periodic) - mean_I * mean_I)
    cov_Ip = box_filter_2d(I * p, r, periodic=periodic) - mean_I * mean_p
    a = cov_Ip / (var_I + float(eps))
    b = mean_p - a * mean_I
    mean_a = box_filter_2d(a, r, periodic=periodic)
    mean_b = box_filter_2d(b, r, periodic=periodic)
    if mean_a.shape != (h, w):
        mean_a = _bilinear_separable(mean_a, h, w)
        mean_b = _bilinear_separable(mean_b, h, w)
    out = mean_a * I_full
    out += mean_b
    return out.astype(np.float32)


def _morph_1d(arr, radius, axis, op, periodic=False):
    """Fast O(N * log r) doubling-stride separable 1D morphological min/max filter."""
    r = max(1, int(radius))
    out = np.asarray(arr, dtype=np.float32)
    mode = "wrap" if periodic else "edge"
    rem, step = r, 1
    while rem > 0:
        d = min(step, rem)
        pad_spec = ((d, d), (0, 0)) if axis == 0 else ((0, 0), (d, d))
        p = np.pad(out, pad_spec, mode=mode)
        a, b = (p[:-2 * d, :], p[2 * d:, :]) if axis == 0 else (p[:, :-2 * d], p[:, 2 * d:])
        out = op(out, op(a, b))
        rem -= d
        step *= 2
    return out


def morph_erode_2d(field_hw, radius, periodic=False):
    return _morph_1d(_morph_1d(field_hw, radius, 1, np.minimum, periodic), radius, 0, np.minimum, periodic)


def morph_dilate_2d(field_hw, radius, periodic=False):
    return _morph_1d(_morph_1d(field_hw, radius, 1, np.maximum, periodic), radius, 0, np.maximum, periodic)


def morph_open_2d(field_hw, radius, periodic=False):
    return morph_dilate_2d(morph_erode_2d(field_hw, radius, periodic), radius, periodic)


def morph_close_2d(field_hw, radius, periodic=False):
    return morph_erode_2d(morph_dilate_2d(field_hw, radius, periodic), radius, periodic)


def scharr_grad(field_hw, periodic=True):
    """Exact separable rotationally balanced 3x3 Scharr gradient ``(gx, gy)``."""
    arr = np.asarray(field_hw, dtype=np.float32)
    p = np.pad(arr, 1, mode="wrap" if periodic else "edge")
    w10, w3 = np.float32(10.0 / 32.0), np.float32(3.0 / 32.0)
    dx = p[:, 2:] - p[:, :-2]
    gx = dx[1:-1] * w10
    tmp = dx[:-2] + dx[2:]
    tmp *= w3
    gx += tmp
    dy = p[2:, :] - p[:-2, :]
    gy = dy[:, 1:-1] * w10
    tmp = dy[:, :-2] + dy[:, 2:]
    tmp *= w3
    gy += tmp
    return gx, gy


def structure_tensor_coherency(field_hw, sigma=2.5, periodic=False):
    """Rotation-invariant structure tensor coherency map in [0, 1] and gradient energy."""
    gx, gy = scharr_grad(field_hw, periodic=periodic)
    jxx = fft_gaussian_2d(gx * gx, sigma, periodic=periodic)
    jyy = fft_gaussian_2d(gy * gy, sigma, periodic=periodic)
    jxy = fft_gaussian_2d(gx * gy, sigma, periodic=periodic)
    diff = jxx - jyy
    tr = jxx + jyy + 1e-8
    coh = np.sqrt(np.maximum(0.0, diff * diff + 4.0 * jxy * jxy)) / tr
    return np.clip(coh, 0.0, 1.0).astype(np.float32), (jxx + jyy).astype(np.float32)


def bleed_alpha_rgb(rgb_hw3, alpha_hw):
    """Push opaque RGB outward into transparent pixels so FFT/mipmaps never bleed dark cutout fringes."""
    mask = (alpha_hw > 0.05).astype(np.float32)
    if float(np.min(mask)) > 0.5:
        return rgb_hw3
    sig = max(2.0, min(rgb_hw3.shape[0], rgb_hw3.shape[1]) * 0.015)
    w_blur = np.maximum(fft_gaussian_2d(mask, sig, periodic=False), 1e-4)
    filled = np.clip(fft_gaussian_rgb(rgb_hw3 * mask[..., None], sig, periodic=False) / w_blur[..., None], 0.0, 1.0)
    m3 = np.clip(alpha_hw / 0.15, 0.0, 1.0)[..., None]
    return (rgb_hw3 * m3 + filled * (1.0 - m3)).astype(np.float32)
