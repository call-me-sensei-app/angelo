# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Encode GPU-read RGBA8 pixels as an opaque RGB PNG. Standard library only.

This never creates a Blender Image or temporary file, and it never touches
``bpy``, so it may run on a worker thread. ``zlib.compress`` releases the GIL
for large buffers. Rows use PNG filter 0 (none): per-byte filters would need a
Python loop or NumPy, and fast compression of flat viewport backgrounds already
dominates the payload size (see performance.rst).
"""

import struct
import zlib

MAX_DIMENSION = 4096
COMPRESSION_LEVEL = 1
_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(data, zlib.crc32(kind)) & 0xFFFFFFFF))


def _check_dims(width, height):
    if (type(width) is not int or type(height) is not int
            or not 1 <= width <= MAX_DIMENSION or not 1 <= height <= MAX_DIMENSION):
        raise ValueError("PNG dimensions must be integers from 1 to 4096")


def pack_rgb_scanlines(rgba, width, height, *, bottom_up=True):
    """Pack tightly packed RGBA8 pixels straight into a filter-0 RGB scanline buffer ``(height, width * 3 + 1)``."""
    _check_dims(width, height)
    source = memoryview(rgba).cast("B")
    if len(source) != width * height * 4:
        raise ValueError("Pixel buffer size does not match its RGBA8 dimensions")
    try:
        import numpy as np
    except ImportError:
        stride = width * 3
        row_bytes = stride + 1
        scanlines = bytearray(row_bytes * height)
        out = memoryview(scanlines)
        rgb = bytearray(width * height * 3)
        rgb[0::3] = source[0::4]
        rgb[1::3] = source[1::4]
        rgb[2::3] = source[2::4]
        view = memoryview(rgb)
        rows = range(height - 1, -1, -1) if bottom_up else range(height)
        for dst_row, src_row in enumerate(rows):
            offset = dst_row * row_bytes + 1
            out[offset:offset + stride] = view[src_row * stride:(src_row + 1) * stride]
        return scanlines
    raw = np.empty((height, width * 3 + 1), dtype=np.uint8)
    raw[:, 0] = 0
    src = np.frombuffer(source, dtype=np.uint8).reshape(height, width, 4)
    raw[:, 1:].reshape(height, width, 3)[:] = src[::-1, :, :3] if bottom_up else src[:, :, :3]
    return raw


def encode_scanlines(scanlines, width, height, *, level=COMPRESSION_LEVEL):
    """Compress pre-packed filter-prefixed RGB scanlines into PNG bytes."""
    _check_dims(width, height)
    raw = memoryview(scanlines)
    if not raw.c_contiguous:
        raise ValueError("Scanline buffer must be contiguous")
    view = raw.cast("B")
    if len(view) != height * (1 + 3 * width):
        raise ValueError("Scanline buffer size does not match its RGB scanline dimensions")
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (_SIGNATURE + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(view, level))
            + _chunk(b"IEND", b""))


def encode_png(rgba, width, height, *, bottom_up=True, level=COMPRESSION_LEVEL):
    """Return PNG bytes for tightly packed 8-bit RGBA rows.

    GPU texture reads start at the bottom row; ``bottom_up`` flips them into
    PNG's top-down order. Alpha is dropped: native views draw an opaque
    background, so a fourth channel would only add bytes.
    """
    return encode_scanlines(pack_rgb_scanlines(rgba, width, height, bottom_up=bottom_up), width, height, level=level)
