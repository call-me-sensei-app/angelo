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


def _text_chunk(keyword, text):
    key = str(keyword).encode("latin-1")
    payload = key + b"\x00\x00\x00\x00\x00" + str(text).encode("utf-8")
    return _chunk(b"iTXt", payload)


_MAX_ITXT_DECOMPRESSED = 4 * 1024 * 1024
_MAX_TOTAL_TEXT_BYTES = 4 * 1024 * 1024


def inject_png_text_chunk(png_bytes, keyword, text):
    """Insert a UTF-8 PNG ``iTXt`` metadata chunk immediately before ``IEND``."""
    mv = memoryview(png_bytes)
    n = len(mv)
    if n < 20 or mv[:8].tobytes() != _SIGNATURE:
        raise ValueError("Invalid PNG stream")
    pos = len(_SIGNATURE)
    while pos + 12 <= n:
        length = struct.unpack_from(">I", mv, pos)[0]
        kind = mv[pos + 4:pos + 8].tobytes()
        nxt = pos + 12 + length
        if nxt > n:
            raise ValueError("Truncated PNG chunk")
        if kind == b"IEND":
            return mv[:pos].tobytes() + _text_chunk(keyword, text) + mv[pos:].tobytes()
        pos = nxt
    raise ValueError("PNG stream missing IEND chunk")


def read_png_text_chunks(png_bytes):
    """Read validated ``iTXt`` / ``tEXt`` metadata chunks from PNG bytes into ``{keyword: text}`` (zero-copy scan)."""
    mv = memoryview(png_bytes)
    n = len(mv)
    if n < 20 or mv[:8].tobytes() != _SIGNATURE:
        raise ValueError("Invalid PNG stream")
    out = {}
    total_text_bytes = 0
    pos = len(_SIGNATURE)
    saw_iend = False
    while pos + 12 <= n:
        length = struct.unpack_from(">I", mv, pos)[0]
        kind = mv[pos + 4:pos + 8].tobytes()
        nxt = pos + 12 + length
        if nxt > n:
            raise ValueError("Truncated PNG chunk")
        if kind in (b"iTXt", b"tEXt"):
            if length > _MAX_TOTAL_TEXT_BYTES:
                raise ValueError("PNG text chunk exceeds safety limit")
            data = mv[pos + 8:pos + 8 + length].tobytes()
            stored_crc = struct.unpack_from(">I", mv, pos + 8 + length)[0]
            calc_crc = zlib.crc32(data, zlib.crc32(kind)) & 0xFFFFFFFF
            if stored_crc != calc_crc:
                raise ValueError(f"CRC mismatch in PNG {kind.decode('ascii')} chunk")
            if kind == b"iTXt":
                nul = data.find(b"\x00")
                if nul > 0 and len(data) >= nul + 3:
                    key = data[:nul].decode("latin-1")
                    comp_flag = data[nul + 1]
                    comp_method = data[nul + 2]
                    if comp_flag not in (0, 1) or comp_method != 0:
                        raise ValueError("Unsupported PNG iTXt compression header")
                    rest = data[nul + 3:]
                    idx1 = rest.find(b"\x00")
                    idx2 = rest.find(b"\x00", idx1 + 1) if idx1 >= 0 else -1
                    if idx2 >= 0:
                        body = rest[idx2 + 1:]
                        if comp_flag == 1:
                            dec = zlib.decompressobj()
                            body = dec.decompress(body, _MAX_ITXT_DECOMPRESSED + 1)
                            if len(body) > _MAX_ITXT_DECOMPRESSED or not dec.eof:
                                raise ValueError("PNG iTXt compressed payload exceeds safety limit")
                        total_text_bytes += len(body)
                        if total_text_bytes > _MAX_TOTAL_TEXT_BYTES:
                            raise ValueError("PNG aggregate text metadata exceeds safety limit")
                        out[key] = body.decode("utf-8")
            else:
                nul = data.find(b"\x00")
                if nul > 0:
                    val = data[nul + 1:]
                    total_text_bytes += len(val)
                    if total_text_bytes > _MAX_TOTAL_TEXT_BYTES:
                        raise ValueError("PNG aggregate text metadata exceeds safety limit")
                    out[data[:nul].decode("latin-1")] = val.decode("latin-1")
        elif kind == b"IEND":
            saw_iend = True
            break
        pos = nxt
    if not saw_iend:
        raise ValueError("Truncated PNG stream missing IEND")
    return out


def read_png_text_chunk(png_bytes, target_key):
    """Read a single bounded ``iTXt``/``tEXt`` chunk by ``target_key`` without failing on oversized sibling chunks."""
    mv = memoryview(png_bytes)
    n = len(mv)
    if n < 20 or mv[:8].tobytes() != _SIGNATURE:
        raise ValueError("Invalid PNG stream")
    key_bytes = str(target_key).encode("latin-1")
    prefix = key_bytes + b"\x00"
    pos = len(_SIGNATURE)
    saw_iend = False
    found = None
    while pos + 12 <= n:
        length = struct.unpack_from(">I", mv, pos)[0]
        kind = mv[pos + 4:pos + 8].tobytes()
        nxt = pos + 12 + length
        if nxt > n:
            raise ValueError("Truncated PNG chunk")
        if kind in (b"iTXt", b"tEXt") and length >= len(prefix) and mv[pos + 8:pos + 8 + len(prefix)].tobytes() == prefix:
            if length > _MAX_TOTAL_TEXT_BYTES:
                raise ValueError("PNG target text chunk exceeds safety limit")
            data = mv[pos + 8:pos + 8 + length].tobytes()
            stored_crc = struct.unpack_from(">I", mv, pos + 8 + length)[0]
            calc_crc = zlib.crc32(data, zlib.crc32(kind)) & 0xFFFFFFFF
            if stored_crc != calc_crc:
                raise ValueError(f"CRC mismatch in PNG {kind.decode('ascii')} chunk")
            if kind == b"tEXt":
                found = data[len(prefix):].decode("latin-1")
            else:
                if len(data) < len(prefix) + 2:
                    raise ValueError("Malformed PNG iTXt chunk")
                comp_flag, comp_method = data[len(prefix)], data[len(prefix) + 1]
                if comp_flag not in (0, 1) or comp_method != 0:
                    raise ValueError("Unsupported PNG iTXt compression header")
                rest = data[len(prefix) + 2:]
                idx1 = rest.find(b"\x00")
                idx2 = rest.find(b"\x00", idx1 + 1) if idx1 >= 0 else -1
                if idx2 < 0:
                    raise ValueError("Malformed PNG iTXt chunk")
                body = rest[idx2 + 1:]
                if comp_flag == 1:
                    dec = zlib.decompressobj()
                    body = dec.decompress(body, _MAX_ITXT_DECOMPRESSED + 1)
                    if len(body) > _MAX_ITXT_DECOMPRESSED or not dec.eof:
                        raise ValueError("PNG iTXt chunk exceeds safety limit")
                found = body.decode("utf-8")
        elif kind == b"IEND":
            saw_iend = True
            break
        pos = nxt
    if not saw_iend:
        raise ValueError("Truncated PNG stream missing IEND")
    return found


def encode_scanlines(scanlines, width, height, *, level=COMPRESSION_LEVEL, provenance=None):
    """Compress pre-packed filter-prefixed RGB scanlines into PNG bytes, optionally embedding provenance iTXt."""
    _check_dims(width, height)
    raw = memoryview(scanlines)
    if not raw.c_contiguous:
        raise ValueError("Scanline buffer must be contiguous")
    view = raw.cast("B")
    if len(view) != height * (1 + 3 * width):
        raise ValueError("Scanline buffer size does not match its RGB scanline dimensions")
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    extra = b""
    if provenance is not None:
        import json
        text = provenance if isinstance(provenance, str) else json.dumps(provenance, sort_keys=True, separators=(",", ":"), allow_nan=False)
        extra = _text_chunk("angelo.provenance.v1", text)
    return (_SIGNATURE + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(view, level))
            + extra + _chunk(b"IEND", b""))


def encode_png(rgba, width, height, *, bottom_up=True, level=COMPRESSION_LEVEL, provenance=None):
    """Return PNG bytes for tightly packed 8-bit RGBA rows.

    GPU texture reads start at the bottom row; ``bottom_up`` flips them into
    PNG's top-down order. Alpha is dropped: native views draw an opaque
    background, so a fourth channel would only add bytes.
    """
    return encode_scanlines(
        pack_rgb_scanlines(rgba, width, height, bottom_up=bottom_up),
        width, height, level=level, provenance=provenance,
    )
