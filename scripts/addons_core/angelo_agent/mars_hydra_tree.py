# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-03 HYDRA-TREE: Speculative COW Branching & Contact-Sheet Tournament Engine (NO_NUMPY_OK).

Pure stdlib (zero ``bpy``, zero Pillow/matplotlib; optionally accepts NumPy arrays when passed),
cross-platform across macOS, Windows, and Linux. Evaluates 2-8 scene variants over a single in-RAM
checkpoint/restore loop with zero permanent scene pollution, scores frames deterministically,
stitches a labeled PNG contact sheet with green Rank #1 highlight border, and commits only the
winning branch when ``pick='BEST'``.
"""

import base64, itertools, math, os, re, struct, tempfile, time, zlib
from pathlib import Path

from . import perf_flags

MIN_VARIANTS, MAX_VARIANTS = 2, 8
MAX_PNG_DIM, MAX_PNG_PIXELS, MAX_PNG_DECOMP = 8192, 16_777_216, 64 * 1024 * 1024
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_METRICS = frozenset({"BALANCED", "CONTRAST", "EXPOSURE", "COVERAGE"})
_PICKS = frozenset({"BEST", "SHEET"})
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*)\}")

# Minimal 5x7 uppercase/digit/symbol bitmap font (7 rows x 5 bits MSB-left).
_FONT_5X7 = {
    " ": (0, 0, 0, 0, 0, 0, 0), "0": (14, 17, 19, 21, 25, 17, 14), "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 6, 8, 16, 31), "3": (30, 1, 1, 14, 1, 1, 30), "4": (2, 6, 10, 18, 31, 2, 2),
    "5": (31, 16, 30, 1, 1, 17, 14), "6": (14, 16, 30, 17, 17, 17, 14), "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14), "9": (14, 17, 17, 15, 1, 1, 14), "A": (14, 17, 17, 31, 17, 17, 17),
    "B": (30, 17, 17, 30, 17, 17, 30), "C": (14, 17, 16, 16, 16, 17, 14), "D": (28, 18, 17, 17, 17, 18, 28),
    "E": (31, 16, 16, 30, 16, 16, 31), "F": (31, 16, 16, 30, 16, 16, 16), "G": (14, 17, 16, 23, 17, 17, 14),
    "H": (17, 17, 17, 31, 17, 17, 17), "I": (14, 4, 4, 4, 4, 4, 14), "J": (7, 2, 2, 2, 18, 18, 12),
    "K": (17, 18, 20, 24, 20, 18, 17), "L": (16, 16, 16, 16, 16, 16, 31), "M": (17, 27, 21, 21, 17, 17, 17),
    "N": (17, 25, 21, 19, 17, 17, 17), "O": (14, 17, 17, 17, 17, 17, 14), "P": (30, 17, 17, 30, 16, 16, 16),
    "Q": (14, 17, 17, 17, 21, 18, 13), "R": (30, 17, 17, 30, 20, 18, 17), "S": (14, 17, 16, 14, 1, 17, 14),
    "T": (31, 4, 4, 4, 4, 4, 4), "U": (17, 17, 17, 17, 17, 17, 14), "V": (17, 17, 17, 17, 17, 10, 4),
    "W": (17, 17, 17, 21, 21, 27, 17), "X": (17, 17, 10, 4, 10, 17, 17), "Y": (17, 17, 10, 4, 4, 4, 4),
    "Z": (31, 1, 2, 4, 8, 16, 31), "#": (10, 31, 10, 10, 31, 10, 0), ".": (0, 0, 0, 0, 0, 12, 12),
    ":": (0, 12, 12, 0, 12, 12, 0), "-": (0, 0, 0, 31, 0, 0, 0), "_": (0, 0, 0, 0, 0, 0, 31),
    "=": (0, 0, 31, 0, 31, 0, 0), "/": (1, 2, 2, 4, 8, 8, 16), "(": (2, 4, 8, 8, 8, 4, 2),
    ")": (8, 4, 2, 2, 2, 4, 8), "+": (0, 4, 4, 31, 4, 4, 0), "%": (25, 26, 2, 4, 11, 19, 0),
    ",": (0, 0, 0, 0, 4, 4, 8), "!": (4, 4, 4, 4, 4, 0, 4),
}


class HydraError(ValueError):
    """Raised when a HYDRA-TREE tournament, sweep, or PNG sheet operation fails."""


class HydraDisabledError(HydraError):
    """Raised when MARS-03 HYDRA-TREE is disabled via ``ANGELO_MARS_HYDRA=0``."""


def _png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(data, zlib.crc32(kind)) & 0xFFFFFFFF)


def encode_png_rgb(rgb_bytes, width, height, *, compress_level=6):
    """Encode tightly packed top-down 8-bit RGB bytes into a standards-compliant PNG."""
    w, h = int(width), int(height)
    if not (1 <= w <= MAX_PNG_DIM and 1 <= h <= MAX_PNG_DIM):
        raise HydraError(f"PNG dimensions {w}x{h} out of range (1..{MAX_PNG_DIM})")
    mv, stride = memoryview(rgb_bytes).cast("B"), w * 3
    if len(mv) != h * stride: raise HydraError(f"Expected {h * stride} RGB bytes for {w}x{h}, got {len(mv)}")
    row_len = stride + 1
    raw = bytearray(row_len * h)
    out = memoryview(raw)
    for y in range(h):
        dst = y * row_len; out[dst] = 0; out[dst + 1:dst + row_len] = mv[y * stride:(y + 1) * stride]
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return _PNG_SIG + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(raw, compress_level)) + _png_chunk(b"IEND", b"")


def decode_png_rgb(png_bytes):
    """Pure-stdlib 8-bit PNG decoder (Gray/RGB/GA/RGBA, filters 0-4) -> ``(width, height, rgb_bytes)``."""
    data = bytes(png_bytes)
    if len(data) < 33 or data[:8] != _PNG_SIG: raise HydraError("Invalid PNG signature")
    pos, n, w, h, depth, ctype, interlace, idat = 8, len(data), 0, 0, 0, -1, 0, bytearray()
    while pos + 12 <= n:
        clen = struct.unpack_from(">I", data, pos)[0]
        kind, nxt = data[pos + 4:pos + 8], pos + 12 + clen
        if nxt > n: raise HydraError("Truncated PNG chunk")
        cdata = data[pos + 8:pos + 8 + clen]
        if kind == b"IHDR" and clen >= 13: w, h, depth, ctype, _cm, _fm, interlace = struct.unpack(">IIBBBBB", cdata[:13])
        elif kind == b"IDAT": idat.extend(cdata)
        elif kind == b"IEND": break
        pos = nxt
    bpp_map = {0: 1, 2: 3, 4: 2, 6: 4}
    if w <= 0 or h <= 0 or w * h > MAX_PNG_PIXELS or interlace != 0 or depth != 8 or ctype not in bpp_map:
        raise HydraError(f"Unsupported PNG ({w}x{h}, depth={depth}, ctype={ctype}, interlace={interlace})")
    bpp, stride = bpp_map[ctype], w * bpp_map[ctype]
    expected = h * (stride + 1)
    if expected > MAX_PNG_DECOMP: raise HydraError("PNG decoded size exceeds safety bound")
    dobj = zlib.decompressobj()
    decomp = dobj.decompress(bytes(idat), MAX_PNG_DECOMP + 1)
    if len(decomp) > MAX_PNG_DECOMP or dobj.unconsumed_tail: raise HydraError("PNG decompressed payload exceeds safety bound")
    decomp += dobj.flush(MAX_PNG_DECOMP - len(decomp) + 1)
    if len(decomp) < expected: raise HydraError("Truncated PNG image data")
    prev, rgb = bytearray(stride), bytearray(w * h * 3)
    for y in range(h):
        off = y * (stride + 1)
        ftype, row = decomp[off], bytearray(decomp[off + 1:off + 1 + stride])
        if ftype == 1:
            for i in range(bpp, stride): row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride): row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride): row[i] = (row[i] + (((row[i - bpp] if i >= bpp else 0) + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a, b, c = (row[i - bpp] if i >= bpp else 0), prev[i], (prev[i - bpp] if i >= bpp else 0)
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                row[i] = (row[i] + (a if (pa <= pb and pa <= pc) else (b if pb <= pc else c))) & 0xFF
        elif ftype != 0: raise HydraError(f"Invalid PNG filter type {ftype}")
        prev, drow = row, y * w * 3
        if bpp == 3: rgb[drow:drow + w * 3] = row
        elif bpp == 4:
            rgb[drow:drow + w * 3:3], rgb[drow + 1:drow + w * 3:3], rgb[drow + 2:drow + w * 3:3] = row[0::4], row[1::4], row[2::4]
        else:
            g = row[0::bpp]
            rgb[drow:drow + w * 3:3] = rgb[drow + 1:drow + w * 3:3] = rgb[drow + 2:drow + w * 3:3] = g
    return w, h, bytes(rgb)


def _normalize_frame(frame):
    """Normalize PNG bytes/path, RGB(A) tuple/dict, or NumPy array -> ``(width, height, rgb_bytes)``."""
    if isinstance(frame, (bytes, bytearray, memoryview)):
        raw = bytes(frame)
        if raw[:8] == _PNG_SIG: return decode_png_rgb(raw)
        raise HydraError("Raw bytes frame must be a valid PNG stream or (width, height, rgb_bytes)")
    if isinstance(frame, (str, Path)):
        p = Path(frame)
        if not p.is_file(): raise HydraError(f"Rendered frame path not found: {p}")
        return decode_png_rgb(p.read_bytes())
    if isinstance(frame, tuple) and len(frame) == 3 and isinstance(frame[0], int) and isinstance(frame[1], int):
        w, h, buf = int(frame[0]), int(frame[1]), bytes(frame[2])
        if len(buf) == w * h * 3: return w, h, buf
        if len(buf) == w * h * 4:
            rgb = bytearray(w * h * 3)
            rgb[0::3], rgb[1::3], rgb[2::3] = buf[0::4], buf[1::4], buf[2::4]
            return w, h, bytes(rgb)
        raise HydraError(f"Frame buffer length {len(buf)} does not match {w}x{h} RGB/RGBA")
    if isinstance(frame, dict):
        for k in ("png_bytes", "png"):
            if frame.get(k) is not None: return decode_png_rgb(frame[k])
        if frame.get("path"): return _normalize_frame(Path(frame["path"]))
        if "width" in frame and "height" in frame:
            for k in ("rgb", "rgba", "pixels"):
                if frame.get(k) is not None: return _normalize_frame((int(frame["width"]), int(frame["height"]), frame[k]))
    shape = getattr(frame, "shape", None)
    if shape is not None and len(shape) in (2, 3):
        h, w, ch = int(shape[0]), int(shape[1]), (1 if len(shape) == 2 else int(shape[2]))
        if getattr(getattr(frame, "dtype", None), "kind", "") == "f":
            rgb, idx = bytearray(w * h * 3), 0
            for row in frame.tolist():
                for px in row:
                    vals = (px, px, px) if ch == 1 else (px[0], px[1], px[2])
                    for c in range(3): rgb[idx + c] = max(0, min(255, int(round(float(vals[c]) * 255.0))))
                    idx += 3
            return w, h, bytes(rgb)
        raw = frame.tobytes()
        if ch == 3 and len(raw) == w * h * 3: return w, h, raw
        if ch == 4 and len(raw) == w * h * 4:
            rgb = bytearray(w * h * 3); rgb[0::3], rgb[1::3], rgb[2::3] = raw[0::4], raw[1::4], raw[2::4]
            return w, h, bytes(rgb)
        if ch == 1 and len(raw) == w * h:
            rgb = bytearray(w * h * 3); rgb[0::3] = rgb[1::3] = rgb[2::3] = raw
            return w, h, bytes(rgb)
    raise HydraError(f"Unsupported rendered frame type: {type(frame).__name__}")


def _resize_rgb(rgb_bytes, src_w, src_h, dst_w, dst_h):
    if src_w == dst_w and src_h == dst_h: return rgb_bytes
    src, out = memoryview(rgb_bytes), bytearray(dst_w * dst_h * 3)
    x_map = [min(src_w - 1, (x * src_w) // dst_w) * 3 for x in range(dst_w)]
    for y in range(dst_h):
        srow, drow = min(src_h - 1, (y * src_h) // dst_h) * src_w * 3, y * dst_w * 3
        for x, sx3 in enumerate(x_map):
            di, si = drow + x * 3, srow + sx3
            out[di], out[di + 1], out[di + 2] = src[si], src[si + 1], src[si + 2]
    return bytes(out)


def score_frame(rgb_bytes, width, height, *, metric="BALANCED", score_fn=None, variant=None):
    """Score an RGB frame deterministically on exposure, contrast, variance, saturation, and coverage."""
    m = str(metric or "BALANCED").strip().upper()
    if m not in _METRICS: raise HydraError(f"metric must be one of {sorted(_METRICS)}, got {metric!r}")
    w, h = int(width), int(height)
    sw, sh = min(w, 128), min(h, 128)
    buf = _resize_rgb(rgb_bytes, w, h, sw, sh) if (sw != w or sh != h) else rgb_bytes
    n, hist, lumas = sw * sh, [0] * 256, [0.0] * (sw * sh)
    luma_sum = luma_sq = sat_sum = 0.0
    clip_dark = clip_bright = b_r = b_g = b_b = b_cnt = 0
    for i in range(n):
        off = i * 3; r, g, b = buf[off], buf[off + 1], buf[off + 2]
        yf = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
        lumas[i] = yf; luma_sum += yf; luma_sq += yf * yf
        hist[min(255, max(0, int(yf * 255.0 + 0.5)))] += 1
        clip_dark += int(yf < 0.03); clip_bright += int(yf > 0.97)
        hi_c, lo_c = max(r, g, b), min(r, g, b)
        sat_sum += ((hi_c - lo_c) / float(hi_c)) if hi_c > 0 else 0.0
        py, px = divmod(i, sw)
        if py == 0 or py == sh - 1 or px == 0 or px == sw - 1:
            b_r += r; b_g += g; b_b += b; b_cnt += 1

    mean_luma = luma_sum / n
    std_luma = math.sqrt(max(0.0, (luma_sq / n) - mean_luma * mean_luma))
    p05_t, p95_t, acc, p05, p95, got05 = int(n * 0.05), int(n * 0.95), 0, 0.0, 0.0, False
    for bi, cnt in enumerate(hist):
        acc += cnt
        if not got05 and acc >= p05_t: p05 = bi / 255.0; got05 = True
        if acc >= p95_t: p95 = bi / 255.0; break
    dyn_range, dark_frac, bright_frac = max(0.0, p95 - p05), clip_dark / n, clip_bright / n
    max_bin_frac, mean_sat = max(hist) / n, sat_sum / n
    bg_r, bg_g, bg_b = (b_r / b_cnt, b_g / b_cnt, b_b / b_cnt) if b_cnt else (0.0, 0.0, 0.0)
    fg_cnt = grad_n = 0; grad_sum = 0.0
    for py in range(sh):
        ri = py * sw
        for px in range(sw):
            idx = ri + px; off = idx * 3
            if abs(buf[off] - bg_r) + abs(buf[off + 1] - bg_g) + abs(buf[off + 2] - bg_b) > 36.0: fg_cnt += 1
            if px + 1 < sw: grad_sum += abs(lumas[idx + 1] - lumas[idx]); grad_n += 1
            if py + 1 < sh: grad_sum += abs(lumas[idx + sw] - lumas[idx]); grad_n += 1
    fg_frac, edge_score = fg_cnt / n, min(1.0, (grad_sum / max(1, grad_n)) / 0.08)

    exposure = math.exp(-(((mean_luma - 0.48) / 0.24) ** 2)) * max(0.05, 1.0 - 0.85 * min(1.0, dark_frac + bright_frac))
    contrast = (0.60 * min(1.0, dyn_range / 0.65) + 0.40 * min(1.0, std_luma / 0.24)) * (0.0 if std_luma < 0.008 else 1.0)
    non_blank = min(1.0, (std_luma / 0.12) ** 0.7) * max(0.0, 1.0 - max(0.0, max_bin_frac - 0.55) / 0.45)
    saturation = min(1.0, mean_sat / 0.45)
    coverage = max(0.0, min(1.0, 0.55 * min(1.0, fg_frac / 0.35) * (1.0 - max(0.0, fg_frac - 0.90) * 2.0) + 0.45 * edge_score))
    wmap = {"BALANCED": (0.34, 0.32, 0.0, 0.18, 0.16), "CONTRAST": (0.20, 0.55, 0.15, 0.0, 0.10),
            "EXPOSURE": (0.60, 0.18, 0.12, 0.10, 0.0), "COVERAGE": (0.15, 0.15, 0.20, 0.0, 0.50)}[m]
    builtin = (0.25 + 0.75 * non_blank) * (wmap[0] * exposure + wmap[1] * contrast + wmap[2] * non_blank + wmap[3] * saturation + wmap[4] * coverage)
    metrics = {
        "width": w, "height": h, "mean_luma": round(mean_luma, 5), "std_luma": round(std_luma, 5),
        "dynamic_range": round(dyn_range, 5), "clip_dark": round(dark_frac, 5), "clip_bright": round(bright_frac, 5),
        "mean_saturation": round(mean_sat, 5), "exposure": round(exposure, 5), "contrast": round(contrast, 5),
        "non_blank": round(non_blank, 5), "saturation": round(saturation, 5), "coverage": round(coverage, 5),
        "builtin_score": round(builtin, 6),
    }
    if score_fn is not None:
        final = float(score_fn(dict(metrics, rgb=rgb_bytes), variant))
        if not math.isfinite(final): raise HydraError("Custom score_fn returned a non-finite score")
    else:
        final = builtin
    return round(final, 6), metrics


def _fill_rect(canvas, cw, ch, x0, y0, x1, y1, color):
    xa, xb, ya, yb = max(0, x0), min(cw, x1), max(0, y0), min(ch, y1)
    if xa >= xb or ya >= yb: return
    row_pix, span = bytes(color) * (xb - xa), (xb - xa) * 3
    for y in range(ya, yb):
        off = (y * cw + xa) * 3; canvas[off:off + span] = row_pix


def _draw_text_5x7(canvas, cw, ch, x, y, text, color, max_width):
    r, g, b = color; cur_x = x
    for ch_raw in str(text).upper():
        if cur_x + 5 > x + max_width: break
        for row_i, bits in enumerate(_FONT_5X7.get(ch_raw, _FONT_5X7[" "])):
            py = y + row_i
            if 0 <= py < ch:
                for col_i in range(5):
                    if bits & (1 << (4 - col_i)):
                        px = cur_x + col_i
                        if 0 <= px < cw:
                            off = (py * cw + px) * 3; canvas[off], canvas[off + 1], canvas[off + 2] = r, g, b
        cur_x += 6


def compose_contact_sheet(tiles, labels, cols=None, *, tile_size=None, winner_index=0):
    """Stitch K RGB/PNG tiles into a single labeled PNG contact sheet with green Rank #1 highlight border."""
    if not isinstance(tiles, (list, tuple)) or not tiles: raise HydraError("tiles must be a non-empty sequence")
    k = len(tiles)
    labels = [f"V{i + 1}" for i in range(k)] if labels is None else list(labels)
    if len(labels) != k: raise HydraError(f"labels length ({len(labels)}) must match tiles length ({k})")
    norm_tiles = [_normalize_frame(t) for t in tiles]
    tw, th = (int(tile_size[0]), int(tile_size[1])) if tile_size is not None else (norm_tiles[0][0], norm_tiles[0][1])
    if not (32 <= tw <= 1024 and 32 <= th <= 1024): raise HydraError(f"tile_size {tw}x{th} out of range (32..1024)")
    n_cols = max(1, min(int(cols) if cols is not None else (2 if k <= 4 else min(4, math.ceil(math.sqrt(k)))), k))
    n_rows, bar_h, border, pad = math.ceil(k / n_cols), 16, 4, 8
    cell_w, cell_h = tw + 2 * border, th + bar_h + 2 * border
    sheet_w, sheet_h = pad + n_cols * (cell_w + pad), pad + n_rows * (cell_h + pad)
    canvas = bytearray(sheet_w * sheet_h * 3)
    _fill_rect(canvas, sheet_w, sheet_h, 0, 0, sheet_w, sheet_h, (16, 18, 22))
    for idx, ((w, h, rgb), lbl) in enumerate(zip(norm_tiles, labels)):
        resized = _resize_rgb(rgb, w, h, tw, th)
        row_i, col_i = divmod(idx, n_cols)
        cx, cy = pad + col_i * (cell_w + pad), pad + row_i * (cell_h + pad)
        is_win = winner_index is not None and idx == int(winner_index)
        _fill_rect(canvas, sheet_w, sheet_h, cx, cy, cx + cell_w, cy + cell_h, (46, 220, 96) if is_win else (64, 70, 80))
        _fill_rect(canvas, sheet_w, sheet_h, cx + border, cy + border, cx + border + tw, cy + border + bar_h,
                   (18, 64, 34) if is_win else (26, 30, 38))
        _draw_text_5x7(canvas, sheet_w, sheet_h, cx + border + 5, cy + border + 4, lbl,
                       (140, 255, 168) if is_win else (238, 242, 248), tw - 8)
        ix, iy, stride = cx + border, cy + border + bar_h, tw * 3
        for y in range(th):
            dst, src = ((iy + y) * sheet_w + ix) * 3, y * stride
            canvas[dst:dst + stride] = resized[src:src + stride]
    return encode_png_rgb(canvas, sheet_w, sheet_h)


def _format_sweep_value(val, inside_quotes):
    if isinstance(val, str): return val if inside_quotes else repr(val)
    if isinstance(val, bool): return "True" if val else "False"
    if isinstance(val, (int, float)):
        if not math.isfinite(float(val)): raise HydraError(f"Non-finite sweep value: {val!r}")
        return repr(val)
    if isinstance(val, (list, tuple)): return repr(val)
    raise HydraError(f"Unsupported sweep value type: {type(val).__name__}")


def expand_parametric_sweep(template_script, sweep_dict, max_variants=MAX_VARIANTS, *, mode="PRODUCT"):
    """Expand a 1-line parametric lighting/camera/seed template + sweep dict into <=8 variant specs."""
    if not isinstance(template_script, str) or not template_script.strip():
        raise HydraError("template_script must be a non-empty string")
    if not isinstance(sweep_dict, dict) or not sweep_dict:
        raise HydraError("sweep_dict must be a non-empty dict of parameter -> value list")
    cap, smode = max(1, min(int(max_variants), MAX_VARIANTS)), str(mode or "PRODUCT").strip().upper()
    if smode not in ("PRODUCT", "ZIP"): raise HydraError("mode must be 'PRODUCT' or 'ZIP'")
    keys = list(sweep_dict.keys())
    lists = [list(v) if isinstance(v, (list, tuple)) else [v] for v in sweep_dict.values()]
    if any(not lst for lst in lists): raise HydraError("Every sweep_dict entry must contain at least one value")
    combos = ([tuple(lst[i] if i < len(lst) else lst[-1] for lst in lists) for i in range(max(len(lst) for lst in lists))]
              if smode == "ZIP" else list(itertools.product(*lists)))
    if len(combos) > cap:
        idxs = [0] if cap == 1 else list(dict.fromkeys(round(i * (len(combos) - 1) / (cap - 1)) for i in range(cap)))
        combos = [combos[i] for i in idxs]
    variants = []
    for idx, combo in enumerate(combos):
        pmap = dict(zip(keys, combo))

        def _repl(match):
            key = match.group(1)
            if key not in pmap: return match.group(0)
            si, ei = match.start(), match.end()
            quoted = si > 0 and ei < len(template_script) and template_script[si - 1] == template_script[ei] and template_script[si - 1] in ("'", '"')
            return _format_sweep_value(pmap[key], quoted)

        variants.append({"id": f"v{idx + 1}", "label": " ".join(f"{k}={v}" for k, v in pmap.items())[:28],
                         "params": pmap, "script": _PLACEHOLDER_RE.sub(_repl, template_script)})
    return variants


def _write_bytes_atomic(path_obj, payload):
    p = Path(path_obj); p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".hydra_", suffix=".tmp", dir=str(p.parent))
    try:
        os.write(fd, payload); os.close(fd); fd = -1; os.replace(tmp, p); tmp = None
    finally:
        if fd >= 0:
            try: os.close(fd)
            except OSError: pass
        if tmp is not None:
            try: os.unlink(tmp)
            except OSError: pass


def run_hydra_tournament(variants, *, apply_fn, render_fn, checkpoint_fn, restore_fn,
                         metric="BALANCED", pick="BEST", tile_size=(256, 256), score_fn=None,
                         base_checkpoint="hydra_base", output_sheet_path=None, environ=None):
    """Run a speculative COW checkpoint/restore branch tournament and compose a labeled PNG contact sheet."""
    if not perf_flags.mars_hydra(environ):
        raise HydraDisabledError("MARS-03 HYDRA-TREE is disabled via ANGELO_MARS_HYDRA=0")
    t0 = time.perf_counter()
    if not isinstance(variants, (list, tuple)) or not (MIN_VARIANTS <= len(variants) <= MAX_VARIANTS):
        raise HydraError(f"variants must contain {MIN_VARIANTS}-{MAX_VARIANTS} specs")
    m, p_mode = str(metric or "BALANCED").strip().upper(), str(pick or "BEST").strip().upper()
    if m not in _METRICS: raise HydraError(f"metric must be one of {sorted(_METRICS)}, got {metric!r}")
    if p_mode not in _PICKS: raise HydraError(f"pick must be one of {sorted(_PICKS)}, got {pick!r}")
    for fname, fn in (("apply_fn", apply_fn), ("render_fn", render_fn), ("checkpoint_fn", checkpoint_fn), ("restore_fn", restore_fn)):
        if not callable(fn): raise HydraError(f"{fname} must be callable")
    tw, th = int(tile_size[0]), int(tile_size[1])
    if not (32 <= tw <= 1024 and 32 <= th <= 1024): raise HydraError(f"tile_size {tw}x{th} out of range (32..1024)")

    checkpoint_fn(base_checkpoint)
    entries = []
    try:
        for idx, variant in enumerate(variants):
            if idx > 0: restore_fn(base_checkpoint)
            b_t0 = time.perf_counter()
            lbl = (str(variant.get("label") or variant.get("name") or variant.get("id") or f"V{idx + 1}")
                   if isinstance(variant, dict) else f"V{idx + 1}")
            apply_res = apply_fn(variant)
            fw, fh, rgb = _normalize_frame(render_fn(variant))
            score, fmetrics = score_frame(rgb, fw, fh, metric=m, score_fn=score_fn, variant=variant)
            entries.append({"index": idx, "label": lbl, "score": score, "metrics": fmetrics, "variant": variant,
                            "apply_result": apply_res, "frame": (fw, fh, rgb), "branch_ms": round((time.perf_counter() - b_t0) * 1000.0, 3)})
        restore_fn(base_checkpoint)
    except Exception:
        try: restore_fn(base_checkpoint)
        except Exception: pass  # noqa: BLE001
        raise

    ranked = sorted(entries, key=lambda e: (-e["score"], e["index"]))
    for rank_i, item in enumerate(ranked, start=1): item["rank"] = rank_i
    png_bytes = compose_contact_sheet(
        [it["frame"] for it in ranked],
        [f"#{it['rank']} {it['label'][:14]} {it['score']:.2f}" for it in ranked],
        tile_size=(tw, th), winner_index=0,
    )
    sw, sh = struct.unpack(">II", png_bytes[16:24])
    saved_path = None
    if output_sheet_path is not None: _write_bytes_atomic(output_sheet_path, png_bytes); saved_path = str(output_sheet_path)
    winner, committed, committed_index = ranked[0], False, None
    if p_mode == "BEST": apply_fn(winner["variant"]); committed, committed_index = True, winner["index"]
    public_rankings = [{k: v for k, v in it.items() if k != "frame"} for it in ranked]
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace(
        "mars_hydra_tree", dt_ms, tool="hydra_tournament",
        extra={"variants": len(variants), "metric": m, "pick": p_mode, "winner_index": winner["index"],
               "winner_score": winner["score"], "sheet_bytes": len(png_bytes), "committed": committed},
        environ=environ,
    )
    return {
        "ok": True, "metric": m, "pick": p_mode, "base_checkpoint": base_checkpoint,
        "winner": public_rankings[0], "rankings": public_rankings, "committed": committed,
        "committed_index": committed_index, "contact_sheet_png": png_bytes,
        "contact_sheet_b64": base64.b64encode(png_bytes).decode("ascii"),
        "contact_sheet_size": [int(sw), int(sh)], "contact_sheet_path": saved_path, "elapsed_ms": dt_ms,
    }
