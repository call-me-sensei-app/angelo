# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Low-level binary PackBits RLE, Unicode ``8BIMluni`` name, bounds-checked unpack & alpha-composite helpers for PSD."""

from __future__ import annotations

import os
from pathlib import Path
import struct
import sys
import time

import numpy as np

MAX_PSD_DIM = 4096
MAX_PSD_LAYERS = 64
MAX_PSD_FILE_BYTES = 128 * 1024 * 1024   # 128 MB hard file size cap
MAX_TOTAL_PSD_PIXELS = 67_108_864         # 64M total RGBA pixels (~256 MB peak RAM cap)


def _unpack(fmt: str, buf: bytes, pos: int, end: int, label: str) -> tuple:
    sz = struct.calcsize(fmt)
    if pos < 0 or pos + sz > end or pos + sz > len(buf):
        raise ValueError(f"Truncated PSD while reading {label} at offset {pos}")
    return struct.unpack(fmt, buf[pos:pos + sz])


def packbits_encode(raw: bytes) -> bytes:
    """Encode one scanline using Adobe TIFF/PSD PackBits RLE."""
    n = len(raw)
    if n == 0:
        return b""
    out = bytearray()
    i = 0
    while i < n:
        run = 1
        while i + run < n and run < 128 and raw[i + run] == raw[i]:
            run += 1
        if run >= 3:
            out.append((257 - run) & 0xFF)
            out.append(raw[i])
            i += run
            continue
        lit_start = i
        i += 1
        while i < n and (i - lit_start) < 128:
            if i + 2 < n and raw[i] == raw[i + 1] == raw[i + 2]:
                break
            i += 1
        lit_len = i - lit_start
        out.append(lit_len - 1)
        out.extend(raw[lit_start:i])
    return bytes(out)


def packbits_decode(data: bytes, expected_len: int) -> bytes:
    """Decode one PackBits-compressed scanline with strict bounds checking."""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n and len(out) < expected_len:
        hdr = data[i]
        i += 1
        if hdr <= 127:
            count = hdr + 1
            if i + count > n:
                raise ValueError("Truncated PackBits literal run")
            out.extend(data[i:i + count])
            i += count
        elif hdr >= 129:
            count = 257 - hdr
            if i >= n:
                raise ValueError("Truncated PackBits repeat byte")
            out.extend(bytes([data[i]]) * count)
            i += 1
    if len(out) < expected_len:
        raise ValueError(f"PackBits scanline underrun: got {len(out)}, expected {expected_len}")
    return bytes(out[:expected_len])


def _encode_rle_plane(plane_u8: np.ndarray) -> bytes:
    """Encode a 2D uint8 plane (H, W) with PSD PackBits (2-byte big-endian row counts + rows)."""
    h, _w = plane_u8.shape
    rows = []
    counts = bytearray()
    for y in range(h):
        enc = packbits_encode(plane_u8[y].tobytes())
        if len(enc) > 65535:
            raise ValueError(f"Encoded PSD scanline exceeds 65535 bytes ({len(enc)})")
        counts.extend(struct.pack(">H", len(enc)))
        rows.append(enc)
    return bytes(counts) + b"".join(rows)


def _decode_plane(buf: bytes, offset: int, h: int, w: int, comp: int, limit: int | None = None) -> tuple[np.ndarray, int]:
    """Decode one (H, W) uint8 channel plane from PSD bytes starting at ``offset``."""
    end = len(buf) if limit is None else min(len(buf), limit)
    if comp not in (0, 1):
        raise ValueError(f"Unsupported PSD compression mode {comp} (supported: 0=raw, 1=PackBits RLE)")
    if h == 0 or w == 0:
        return np.zeros((h, w), dtype=np.uint8), offset
    if comp == 0:
        need = h * w
        if offset + need > end:
            raise ValueError("Truncated raw PSD channel data")
        arr = np.frombuffer(buf, dtype=np.uint8, count=need, offset=offset).reshape((h, w)).copy()
        return arr, offset + need
    if offset + 2 * h > end:
        raise ValueError("Truncated PSD PackBits scanline table")
    row_lens = struct.unpack(f">{h}H", buf[offset:offset + 2 * h])
    pos = offset + 2 * h
    out = np.empty((h, w), dtype=np.uint8)
    for y, rlen in enumerate(row_lens):
        if pos + rlen > end:
            raise ValueError("Truncated PSD PackBits row payload")
        out[y] = np.frombuffer(packbits_decode(buf[pos:pos + rlen], w), dtype=np.uint8)
        pos += rlen
    return out, pos


def _pascal_name_padded4(name: str) -> bytes:
    """Encode PSD legacy Pascal layer name padded to a multiple of 4 bytes."""
    raw = str(name or "Layer").encode("cp1252", errors="replace")[:255]
    body = bytes([len(raw)]) + raw
    rem = len(body) % 4
    if rem:
        body += b"\x00" * (4 - rem)
    return body


def _luni_block(name: str) -> bytes:
    """Encode Adobe ``8BIMluni`` UTF-16BE Unicode layer name block (full CJK/Unicode fidelity)."""
    u16 = str(name or "Layer").encode("utf-16-be")
    char_count = len(u16) // 2
    payload = struct.pack(">I", char_count) + u16
    if len(payload) % 4:
        payload += b"\x00" * (4 - (len(payload) % 4))
    return struct.pack(">4s4sI", b"8BIM", b"luni", len(payload)) + payload


def _parse_luni_name(buf: bytes, start: int, end: int) -> str | None:
    """Scan Additional Layer Information blocks inside ``[start, end)`` for Adobe ``luni`` UTF-16BE name."""
    p = start
    while p + 12 <= end:
        sig = buf[p:p + 4]
        if sig not in (b"8BIM", b"8B64"):
            break
        key = buf[p + 4:p + 8]
        blen = struct.unpack(">I", buf[p + 8:p + 12])[0]
        p += 12
        if p + blen > end:
            break
        if key == b"luni" and blen >= 4:
            char_cnt = struct.unpack(">I", buf[p:p + 4])[0]
            byte_len = min(blen - 4, char_cnt * 2)
            raw = buf[p + 4:p + 4 + byte_len]
            decoded = raw.decode("utf-16-be", errors="replace").rstrip("\x00").strip()
            if decoded:
                return decoded
        p += blen + (blen & 1)
    return None


def _atomic_replace(src: Path, dst: Path):
    """Cross-platform atomic replace with POSIX 0644 perms and Windows transient-lock retry."""
    if sys.platform != "win32":
        try:
            os.chmod(str(src), 0o644)
        except OSError:
            pass
    for attempt in range(4):
        try:
            os.replace(str(src), str(dst))
            return
        except PermissionError:
            if sys.platform != "win32" or attempt == 3:
                raise
            time.sleep(0.03 * (attempt + 1))


def _alpha_composite_layers(canvas_w: int, canvas_h: int, layers: list[dict]) -> np.ndarray:
    """Alpha-over composite bottom-to-top layers into an (H, W, 4) uint8 merged preview."""
    dst = np.zeros((canvas_h, canvas_w, 4), dtype=np.float32)
    for lyr in layers:
        if not lyr.get("visible", True):
            continue
        rgba = np.asarray(lyr["rgba_u8"], dtype=np.float32) / 255.0
        top, left, bottom, right = lyr["bbox"]
        lh, lw = bottom - top, right - left
        if lh <= 0 or lw <= 0:
            continue
        opacity = float(np.clip(lyr.get("opacity", 1.0), 0.0, 1.0))
        y0, y1 = max(0, top), min(canvas_h, bottom)
        x0, x1 = max(0, left), min(canvas_w, right)
        if y1 <= y0 or x1 <= x0:
            continue
        sub = rgba[y0 - top:y1 - top, x0 - left:x1 - left]
        sa = sub[..., 3:4] * opacity
        da = dst[y0:y1, x0:x1, 3:4]
        out_a = sa + da * (1.0 - sa)
        safe_a = np.where(out_a > 1e-6, out_a, 1.0)
        out_rgb = (sub[..., :3] * sa + dst[y0:y1, x0:x1, :3] * da * (1.0 - sa)) / safe_a
        dst[y0:y1, x0:x1, :3] = np.where(out_a > 1e-6, out_rgb, 0.0)
        dst[y0:y1, x0:x1, 3:4] = out_a
    return np.clip(np.round(dst * 255.0), 0, 255).astype(np.uint8)
