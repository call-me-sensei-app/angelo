# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy DP minimum-error seamless synthesis & vectorized 8/16-bit PNG I/O for Image to PBR."""

import struct
import zlib

import numpy as np


def _min_error_seam_v(err_band):
    """Efros & Freeman dynamic-programming minimum-error vertical cut path through ``(H, B)`` error band."""
    h, b = err_band.shape
    cost = np.empty((h, b), dtype=np.float32)
    back = np.zeros((h, b), dtype=np.int16)
    cost[0] = err_band[0]
    for y in range(1, h):
        prev = cost[y - 1]
        left = np.empty(b, dtype=np.float32)
        left[0], left[1:] = 1e30, prev[:-1]
        right = np.empty(b, dtype=np.float32)
        right[-1], right[:-1] = 1e30, prev[1:]
        pick_l = left < prev
        best_v = np.where(pick_l, left, prev)
        best_d = np.where(pick_l, -1, 0)
        pick_r = right < best_v
        cost[y] = err_band[y] + np.where(pick_r, right, best_v)
        back[y] = np.where(pick_r, 1, best_d)
    seam = np.empty(h, dtype=np.int32)
    seam[-1] = int(np.argmin(cost[-1]))
    for y in range(h - 2, -1, -1):
        seam[y] = int(np.clip(seam[y + 1] + int(back[y + 1, seam[y + 1]]), 0, b - 1))
    return seam


def _apply_dp_seam_axis(arr, extras, bw, axis, resize_fn):
    """Roll by half along ``axis`` and patch center seam with Efros-Freeman dual DP cuts."""
    if axis == 0:
        arr_t = np.swapaxes(arr, 0, 1)
        ex_t = [np.swapaxes(e, 0, 1) for e in extras]
        out_t, out_ex_t = _apply_dp_seam_axis(arr_t, ex_t, bw, 1, resize_fn)
        return (
            np.ascontiguousarray(np.swapaxes(out_t, 0, 1)),
            [np.ascontiguousarray(np.swapaxes(e, 0, 1)) for e in out_ex_t],
        )

    h, w = arr.shape[:2]
    b = max(6, min(w // 3, int(round(w * bw))))
    if b < 6 or w < 24:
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
        dl = resize_fn(diff_band[:, :half_b], 256, max(4, int(round(half_b * 256.0 / h))))
        dr = resize_fn(diff_band[:, band_w - half_b:], 256, max(4, int(round(half_b * 256.0 / h))))
        ys_full = np.linspace(0.0, 255.0, h, dtype=np.float32)
        sl = np.interp(ys_full, np.arange(256, dtype=np.float32), _min_error_seam_v(dl).astype(np.float32)) * (half_b / float(dl.shape[1]))
        sr = np.interp(ys_full, np.arange(256, dtype=np.float32), _min_error_seam_v(dr).astype(np.float32)) * (half_b / float(dr.shape[1]))
    else:
        sl = _min_error_seam_v(diff_band[:, :half_b]).astype(np.float32)
        sr = _min_error_seam_v(diff_band[:, band_w - half_b:]).astype(np.float32)

    feather = max(2.0, min(6.0, band_w * 0.08))
    xs = np.arange(w, dtype=np.float32)[None, :]
    w_in = np.clip((xs - (x0 + sl)[:, None]) / feather + 0.5, 0.0, 1.0)
    w_out = np.clip(((r_start + sr)[:, None] - xs) / feather + 0.5, 0.0, 1.0)
    w_arr = (w_in * w_out).astype(np.float32)
    w3 = w_arr[..., None]
    out = np.clip(rolled * (1.0 - w3) + arr * w3, 0.0, 1.0).astype(np.float32)
    out_ex = []
    for e in extras:
        er = np.roll(e, w // 2, axis=1)
        m = w_arr if e.ndim == 2 else w3
        out_ex.append((er * (1.0 - m) + e * m).astype(np.float32))
    return out, out_ex


def make_seamless_linear(rgb_lin, extras=(), blend_width=0.22):
    """Linear-space DP minimum-error boundary-cut seamless tiling (no grid ghosting, preserves variance)."""
    from .image_to_pbr_filters import upsample_2d
    arr = np.asarray(rgb_lin, dtype=np.float32)
    bw = float(np.clip(blend_width, 0.08, 0.45))
    ex_list = [np.asarray(e, dtype=np.float32) for e in extras]
    arr, ex_list = _apply_dp_seam_axis(arr, ex_list, bw, 1, upsample_2d)
    arr, ex_list = _apply_dp_seam_axis(arr, ex_list, bw, 0, upsample_2d)
    return arr, ex_list


def make_seamless_rgba(rgba_hw4, blend_width=0.20):
    """Backward-compatible sRGB RGBA seamless wrapper delegating to linear DP minimum-error seam synthesis."""
    from .image_to_pbr_filters import linear_to_srgb, srgb_to_linear
    arr = np.asarray(rgba_hw4, dtype=np.float32)
    lin = srgb_to_linear(arr[..., :3])
    lin_s, [alpha_s] = make_seamless_linear(lin, extras=(arr[..., 3],), blend_width=blend_width)
    out = np.empty_like(arr, dtype=np.float32)
    out[..., :3] = linear_to_srgb(lin_s)
    out[..., 3] = np.clip(alpha_s, 0.0, 1.0)
    return out


def encode_png_rgba(arr_hwc, *, flip_y=True, bit_depth=8, compress_level=3):
    """Fast vectorized 8-bit or 16-bit RGBA PNG encoder for ``(H, W)``, ``(H, W, 3)`` or ``(H, W, 4)`` arrays."""
    raw = np.nan_to_num(np.asarray(arr_hwc, dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0)
    h, w = int(raw.shape[0]), int(raw.shape[1])
    if raw.ndim == 2:
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[..., 0] = rgba[..., 1] = rgba[..., 2] = raw
    elif raw.shape[2] == 3:
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[..., :3] = raw
    else:
        rgba = raw
    if flip_y:
        rgba = rgba[::-1]
    bd = 16 if int(bit_depth) == 16 else 8
    if bd == 16:
        u16 = np.clip(np.round(rgba * 65535.0), 0.0, 65535.0).astype(">u2")
        raw_bytes = u16.view(np.uint8).reshape(h, w * 8)
    else:
        u8 = np.clip(np.round(rgba * 255.0), 0.0, 255.0).astype(np.uint8)
        raw_bytes = u8.reshape(h, w * 4)
    scan = np.empty((h, raw_bytes.shape[1] + 1), dtype=np.uint8)
    scan[:, 0] = 0
    scan[:, 1:] = raw_bytes
    idat = zlib.compress(memoryview(scan), level=int(compress_level))

    def _chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, bd, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
