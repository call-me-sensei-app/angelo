# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy quantitative visual reference guide and bounded PNG codec (split from ``post_review``)."""

import math
import os
from pathlib import Path
import struct
import zlib

SMALL_PREVIEW_MAX_SIDE = 512
MAX_PNG_DECODE_PIXELS = 16_777_216
MAX_PNG_DECOMP_BYTES = 64 * 1024 * 1024


def _to_rgb_float(arr):
    import numpy as np
    a = np.asarray(arr)
    if a.ndim == 2:
        a = np.stack([a, a, a], axis=-1)
    if a.ndim != 3 or a.shape[2] < 3:
        raise ValueError(f"Expected HxWx3+ image array, got shape {a.shape}")
    rgb = a[..., :3].astype(np.float32)
    if a.dtype == np.uint8:
        rgb = np.clip(rgb * (1.0 / 255.0), 0.0, 1.0)
    elif a.dtype == np.uint16:
        rgb = np.clip(rgb * (1.0 / 65535.0), 0.0, 1.0)
    elif np.issubdtype(a.dtype, np.integer):
        rgb = np.clip(rgb * (1.0 / 255.0), 0.0, 1.0)
    else:
        rgb = np.clip(rgb, 0.0, 1.0)
    return rgb


def _resize_bilinear(img, target_h, target_w):
    """Separable pure-NumPy bilinear resize for (H, W, C) float32 arrays (no PIL/OpenCV dependency)."""
    import numpy as np
    h, w = img.shape[:2]
    if h == target_h and w == target_w:
        return img
    if w != target_w:
        xs = np.linspace(0.0, max(0.0, w - 1.0), target_w, dtype=np.float32)
        x0 = np.floor(xs).astype(np.int32)
        x1 = np.minimum(x0 + 1, w - 1)
        wx = (xs - x0)[None, :, None]
        horiz = img[:, x0] * (1.0 - wx) + img[:, x1] * wx
    else:
        horiz = img
    if h != target_h:
        ys = np.linspace(0.0, max(0.0, h - 1.0), target_h, dtype=np.float32)
        y0 = np.floor(ys).astype(np.int32)
        y1 = np.minimum(y0 + 1, h - 1)
        wy = (ys - y0)[:, None, None]
        return horiz[y0] * (1.0 - wy) + horiz[y1] * wy
    return horiz


def _box_blur_separable(luma, k=8):
    """Fast 1D+1D float64-accumulated cumulative-sum box filter of width ``k`` for detail8."""
    import numpy as np
    h, w = luma.shape
    kk = max(1, min(int(k), h, w))
    pad_l = kk // 2
    pad_r = kk - 1 - pad_l
    inv_k = 1.0 / float(kk)
    ph = np.pad(luma, ((0, 0), (pad_l, pad_r)), mode="edge")
    ch = np.cumsum(np.pad(ph, ((0, 0), (1, 0)), mode="constant"), axis=1, dtype=np.float64)
    horiz = (ch[:, kk:] - ch[:, :-kk]) * inv_k
    pv = np.pad(horiz, ((pad_l, pad_r), (0, 0)), mode="edge")
    cv = np.cumsum(np.pad(pv, ((1, 0), (0, 0)), mode="constant"), axis=0, dtype=np.float64)
    return ((cv[kk:, :] - cv[:-kk, :]) * inv_k).astype(np.float32)


_SMOOTH_FFT_SIZES = tuple(sorted({
    (2 ** a) * (3 ** b) * (5 ** c)
    for a in range(9) for b in range(6) for c in range(4)
    if 16 <= (2 ** a) * (3 ** b) * (5 ** c) <= 256
}))


def _smooth_fft_size(n):
    target = max(16, min(256, int(n)))
    return min(_SMOOTH_FFT_SIZES, key=lambda s: (abs(s - target), s))


def _gradient_mag(luma):
    import numpy as np
    gx = np.zeros_like(luma)
    gy = np.zeros_like(luma)
    gx[:, 1:-1] = 0.5 * (luma[:, 2:] - luma[:, :-2])
    gy[1:-1, :] = 0.5 * (luma[2:, :] - luma[:-2, :])
    return np.hypot(gx, gy)


def _phase_correlation_shift(ren_grad, ref_grad):
    """Return ``(dx_px, dy_px, peak_corr, snr)`` shifting render -> reference via 2D FFT phase correlation."""
    import numpy as np
    h, w = ref_grad.shape
    wy = np.hanning(h).astype(np.float32) if h > 1 else np.ones(1, dtype=np.float32)
    wx = np.hanning(w).astype(np.float32) if w > 1 else np.ones(1, dtype=np.float32)
    win = wy[:, None] * wx[None, :]
    a = (ren_grad - float(ren_grad.mean())) * win
    b = (ref_grad - float(ref_grad.mean())) * win
    fa = np.fft.rfft2(a)
    fb = np.fft.rfft2(b)
    cross = fb * np.conj(fa)
    mag = np.abs(cross)
    eps = max(1e-7, float(mag.mean()) * 1e-3)
    corr = np.fft.irfft2(cross / (mag + eps), s=(h, w))
    flat_idx = int(np.argmax(corr))
    py, px = divmod(flat_idx, w)
    peak = float(corr[py, px])

    def _subpix(v_m, v_0, v_p):
        denom = v_m - 2.0 * v_0 + v_p
        return 0.0 if abs(denom) < 1e-9 else max(-0.5, min(0.5, 0.5 * (v_m - v_p) / denom))

    dy_sub = _subpix(float(corr[(py - 1) % h, px]), peak, float(corr[(py + 1) % h, px]))
    dx_sub = _subpix(float(corr[py, (px - 1) % w]), peak, float(corr[py, (px + 1) % w]))
    dy = (py if py <= h // 2 else py - h) + dy_sub
    dx = (px if px <= w // 2 else px - w) + dx_sub
    bg_std = float(np.std(corr))
    snr = (peak - float(np.mean(corr))) / max(bg_std, 1e-8)
    return float(dx), float(dy), float(peak), float(snr)


def compute_reference_guide(render_rgba, reference_rgba):
    """Compute quantitative alignment, exposure, color-cast, contrast, and ``detail8`` guide metrics."""
    import numpy as np

    ref_rgb = _to_rgb_float(reference_rgba)
    ren_rgb_raw = _to_rgb_float(render_rgba)
    ref_h, ref_w = ref_rgb.shape[:2]
    ren_rgb = _resize_bilinear(ren_rgb_raw, ref_h, ref_w)

    w_luma = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    ref_y = np.tensordot(ref_rgb, w_luma, axes=([-1], [0]))
    ren_y = np.tensordot(ren_rgb, w_luma, axes=([-1], [0]))

    ref_g = _gradient_mag(ref_y)
    ren_g = _gradient_mag(ren_y)
    if float(np.mean(ref_g)) < 0.004 or float(np.mean(ren_g)) < 0.004 or min(ref_h, ref_w) < 8:
        align_status = "ambiguous"
        dx_px, dy_px, corr_peak, corr_snr = 0.0, 0.0, 0.0, 0.0
    else:
        scale = min(1.0, 256.0 / float(max(ref_h, ref_w)))
        fh = _smooth_fft_size(round(ref_h * scale)) if scale < 1.0 or ref_h not in _SMOOTH_FFT_SIZES else ref_h
        fw = _smooth_fft_size(round(ref_w * scale)) if scale < 1.0 or ref_w not in _SMOOTH_FFT_SIZES else ref_w
        if fh != ref_h or fw != ref_w:
            g_ren_s = _resize_bilinear(ren_g[..., None], fh, fw)[..., 0]
            g_ref_s = _resize_bilinear(ref_g[..., None], fh, fw)[..., 0]
            dx_s, dy_s, corr_peak, corr_snr = _phase_correlation_shift(g_ren_s, g_ref_s)
            dx_px = dx_s * (ref_w / float(fw))
            dy_px = dy_s * (ref_h / float(fh))
        else:
            dx_px, dy_px, corr_peak, corr_snr = _phase_correlation_shift(ren_g, ref_g)
        if corr_snr < 4.0 or corr_peak < 0.04:
            align_status = "ambiguous"
            dx_px, dy_px = 0.0, 0.0
        elif math.hypot(dx_px, dy_px) <= 1.5:
            align_status = "aligned"
        else:
            align_status = "offset"

    ref_mean_lin = max(float(np.mean(np.power(np.clip(ref_y, 0.0, 1.0), 2.2))), 1e-4)
    ren_mean_lin = max(float(np.mean(np.power(np.clip(ren_y, 0.0, 1.0), 2.2))), 1e-4)
    ev_approx = max(-6.0, min(6.0, math.log2(ref_mean_lin / ren_mean_lin)))

    ref_ch = np.maximum(ref_rgb.mean(axis=(0, 1)), 1e-3)
    ren_ch = np.maximum(ren_rgb.mean(axis=(0, 1)), 1e-3)
    ch_delta = (ren_ch / float(ren_ch.mean())) - (ref_ch / float(ref_ch.mean()))
    r_d, g_d, b_d = float(ch_delta[0]), float(ch_delta[1]), float(ch_delta[2])
    cast_cue = "neutral"
    if abs(r_d - b_d) > 0.06:
        cast_cue = "too_warm" if (r_d - b_d) > 0 else "too_cool"
    elif abs(g_d) > 0.05:
        cast_cue = "too_green" if g_d > 0 else "too_magenta"

    ren_std, ref_std = float(np.std(ren_y)), float(np.std(ref_y))
    ren_d8 = float(np.sqrt(np.mean(np.square(ren_y - _box_blur_separable(ren_y, 8)))))
    ref_d8 = float(np.sqrt(np.mean(np.square(ref_y - _box_blur_separable(ref_y, 8)))))
    mae = float(np.mean(np.abs(ren_rgb - ref_rgb)))
    rmse = float(np.sqrt(np.mean(np.square(ren_rgb - ref_rgb))))

    return {
        "alignment": align_status,
        "offset_px": [round(dx_px, 2), round(dy_px, 2)],
        "correlation": round(corr_peak, 4),
        "ev_approx": round(ev_approx, 3),
        "color_cast": {"r_delta": round(r_d, 4), "g_delta": round(g_d, 4), "b_delta": round(b_d, 4), "cue": cast_cue},
        "contrast": [round(ren_std, 4), round(ref_std, 4)],
        "detail8": [round(ren_d8, 4), round(ref_d8, 4)],
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "reference_size": [int(ref_w), int(ref_h)],
    }


def _png_header_size(raw_or_path):
    """Read ``(width, height)`` from a PNG IHDR without decoding pixels, or None."""
    try:
        if isinstance(raw_or_path, (bytes, bytearray, memoryview)):
            head = bytes(raw_or_path[:26])
        else:
            with open(raw_or_path, "rb") as fh:
                head = fh.read(26)
        if len(head) >= 24 and head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
            w, h = struct.unpack(">II", head[16:24])
            if w > 0 and h > 0:
                return int(w), int(h)
    except OSError:
        pass
    return None


def _decode_png_bytes_rgba(raw, *, name="<memory>"):
    """Pure-Python bounded PNG decoder (in-memory, safe on Windows without temp-file reopening)."""
    import numpy as np
    if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"Unsupported image format outside Blender imbuf: {name}")
    pos = 8
    w = h = bit_depth = color_type = interlace = 0
    idat = bytearray()
    while pos + 8 <= len(raw):
        clen, ctype = struct.unpack(">I4s", raw[pos:pos + 8])
        if pos + 12 + clen > len(raw):
            raise ValueError(f"Truncated PNG chunk in {name}")
        cdata = raw[pos + 8:pos + 8 + clen]
        pos += 12 + clen
        if ctype == b"IHDR":
            if len(cdata) < 13:
                raise ValueError(f"Truncated PNG IHDR in {name}")
            w, h, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(">IIBBBBB", cdata[:13])
        elif ctype == b"IDAT":
            idat.extend(cdata)
        elif ctype == b"IEND":
            break
    if w <= 0 or h <= 0 or w * h > MAX_PNG_DECODE_PIXELS:
        raise ValueError(f"PNG dimensions {w}x{h} exceed safe decode limit ({MAX_PNG_DECODE_PIXELS} pixels)")
    if interlace != 0:
        raise ValueError(f"Interlaced PNG is not supported by pure-Python decoder: {name}")
    if bit_depth != 8 or color_type not in (2, 6):
        raise ValueError(f"Pure-Python PNG decoder supports 8-bit RGB/RGBA (got depth={bit_depth}, type={color_type})")
    bpp = 4 if color_type == 6 else 3
    stride = w * bpp
    expected_bytes = h * (stride + 1)
    if expected_bytes > MAX_PNG_DECOMP_BYTES:
        raise ValueError(f"PNG decoded size {expected_bytes} bytes exceeds safe limit ({MAX_PNG_DECOMP_BYTES})")
    dobj = zlib.decompressobj()
    decomp = dobj.decompress(bytes(idat), MAX_PNG_DECOMP_BYTES + 1)
    if len(decomp) > MAX_PNG_DECOMP_BYTES or dobj.unconsumed_tail:
        raise ValueError(f"PNG decompressed payload exceeds safe limit ({MAX_PNG_DECOMP_BYTES} bytes)")
    decomp += dobj.flush(MAX_PNG_DECOMP_BYTES - len(decomp) + 1)
    if len(decomp) < expected_bytes:
        raise ValueError(f"PNG image data truncated in {name}")
    out = np.zeros((h, w, bpp), dtype=np.uint8)
    prev = np.zeros(stride, dtype=np.uint8)
    for y in range(h):
        off = y * (stride + 1)
        ftype = decomp[off]
        row = np.frombuffer(decomp, dtype=np.uint8, count=stride, offset=off + 1).copy()
        if ftype == 1:
            for i in range(bpp, stride):
                row[i] = (int(row[i]) + int(row[i - bpp])) & 0xFF
        elif ftype == 2:
            row = ((row.astype(np.uint16) + prev.astype(np.uint16)) & 0xFF).astype(np.uint8)
        elif ftype == 3:
            for i in range(stride):
                left = int(row[i - bpp]) if i >= bpp else 0
                row[i] = (int(row[i]) + ((left + int(prev[i])) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = int(row[i - bpp]) if i >= bpp else 0
                b = int(prev[i])
                c = int(prev[i - bpp]) if i >= bpp else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (int(row[i]) + pr) & 0xFF
        prev = row
        out[y] = row.reshape(w, bpp)
    if bpp == 3:
        rgba = np.full((h, w, 4), 255, dtype=np.uint8)
        rgba[..., :3] = out
        return rgba
    return out


def _decode_image_path_rgba(path):
    """Decode PNG/JPEG/WebP on disk into a top-down (H, W, 4) uint8 array using imbuf or pure-Python PNG."""
    import numpy as np
    p = Path(path)
    try:
        import imbuf
        buf = imbuf.load(str(p))
        try:
            if buf.buffer_type != "BYTE":
                buf.convert_buffer_type("BYTE")
            with buf.with_buffer() as view:
                return np.array(np.asarray(view)[::-1], dtype=np.uint8)
        finally:
            buf.free()
    except ImportError:
        pass
    return _decode_png_bytes_rgba(p.read_bytes(), name=p.name)


def _downscale_rgba(rgba, max_side=SMALL_PREVIEW_MAX_SIDE, *, nearest=False):
    import numpy as np
    h, w = rgba.shape[:2]
    if max(h, w) <= max_side:
        return np.ascontiguousarray(rgba)
    scale = max_side / float(max(h, w))
    nh, nw = max(1, int(round(h * scale))), max(1, int(round(w * scale)))
    if nearest:
        ys = np.clip(np.floor((np.arange(nh) + 0.5) * (h / float(nh))).astype(np.int64), 0, h - 1)
        xs = np.clip(np.floor((np.arange(nw) + 0.5) * (w / float(nw))).astype(np.int64), 0, w - 1)
        return np.ascontiguousarray(rgba[ys[:, None], xs[None, :]])
    f = _resize_bilinear(rgba.astype(np.float32), nh, nw)
    return np.ascontiguousarray(np.clip(f + 0.5, 0, 255).astype(np.uint8))


def _snap_view_resolution(res):
    """Snap an integer resolution to the nearest ``view_spec.RESOLUTIONS`` entry."""
    allowed = (256, 384, 512, 768, 1024)
    val = int(res or 512)
    return min(allowed, key=lambda r: (abs(r - val), r))


def _write_small_observation(references, small_rgba, label="Post preview"):
    """Atomically encode a downscaled RGBA array as a new private observation PNG in ``references``."""
    if references is None or not callable(getattr(references, "new_observation", None)):
        return None
    import numpy as np
    from . import owned_paths
    from .view_png import encode_png
    arr = np.ascontiguousarray(small_rgba)
    h, w = int(arr.shape[0]), int(arr.shape[1])
    png_bytes = encode_png(arr, w, h, bottom_up=False)
    try:
        ref = references.new_observation(label, data=png_bytes)
        ref["bytes"] = len(png_bytes)
        ref["width"] = w
        ref["height"] = h
        ref["view_id"] = ref["id"]
        return ref
    except TypeError:
        ref = references.new_observation(label)
    try:
        owned_paths.require_writable(ref["path"])
        with open(ref["path"], "wb") as fh:
            fh.write(png_bytes)
        os.chmod(ref["path"], 0o600)
        ref["bytes"] = len(png_bytes)
        ref["width"] = w
        ref["height"] = h
        ref["view_id"] = ref["id"]
        return ref
    except Exception:
        try:
            references.discard_observation(ref)
        except Exception:
            pass
        raise
