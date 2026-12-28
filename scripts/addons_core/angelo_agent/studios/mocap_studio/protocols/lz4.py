# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python LZ4 Block & Frame Decoder (+ Frame Encoder) for cross-platform Rokoko v3 & .amcap streams.

Zero external binary or pip dependencies on macOS, Windows, and Linux.
Enforces strict output-size caps *before* every literal/match copy to prevent LZ4 zip-bomb DoS.
Supports linked 64 KB history blocks, overlapping match copies, skippable frames, header check
``(xxh32(descriptor) >> 8) & 0xFF``, optional block checksums and optional content checksums.
"""

from __future__ import annotations

import struct

from .xxh32 import xxh32

LZ4_FRAME_MAGIC = 0x184D2204
LZ4_FRAME_MAGIC_BYTES = b"\x04\x22\x4d\x18"
_SKIPPABLE_MIN = 0x184D2A50
_SKIPPABLE_MAX = 0x184D2A5F
_UNCOMPRESSED_BIT = 0x80000000
_BLOCK_SIZE_MASK = 0x7FFFFFFF
_MAX_HISTORY = 65536
_DEFAULT_MAX_OUTPUT = 4 * 1024 * 1024  # 4 MiB default live-packet anti-bomb cap

_BLOCK_MAX_TABLE = {
    4: 64 * 1024,
    5: 256 * 1024,
    6: 1024 * 1024,
    7: 4 * 1024 * 1024,
}


class LZ4Error(ValueError):
    """Raised on malformed, truncated, corrupted, or oversized LZ4 input."""


def decompress_block(
    src: bytes | bytearray | memoryview,
    *,
    max_output: int = _DEFAULT_MAX_OUTPUT,
    history: bytes | bytearray = b"",
) -> bytes:
    """Decode one raw LZ4 block with optional linked-block ``history`` (up to 64 KB)."""
    mv = memoryview(src)
    n_src = len(mv)
    pos = 0
    out = bytearray()
    hist_len = len(history)
    if max_output < 0:
        raise LZ4Error("max_output must be non-negative")

    while pos < n_src:
        token = mv[pos]
        pos += 1
        lit_len = token >> 4
        match_len = token & 0x0F

        if lit_len == 15:
            while True:
                if pos >= n_src:
                    raise LZ4Error("Truncated literal length extension")
                extra = mv[pos]
                pos += 1
                lit_len += extra
                if lit_len > max_output:
                    raise LZ4Error("LZ4 literal length exceeds max_output")
                if extra != 255:
                    break

        if pos + lit_len > n_src:
            raise LZ4Error("LZ4 literals run past end of block")
        if len(out) + lit_len > max_output:
            raise LZ4Error("LZ4 decoded output exceeds max_output cap")
        if lit_len:
            out.extend(mv[pos:pos + lit_len])
            pos += lit_len

        if pos == n_src:
            break

        if pos + 2 > n_src:
            raise LZ4Error("Truncated LZ4 match offset")
        offset = mv[pos] | (mv[pos + 1] << 8)
        pos += 2
        if offset == 0:
            raise LZ4Error("Invalid LZ4 match offset 0")
        total_avail = hist_len + len(out)
        if offset > total_avail:
            raise LZ4Error(f"LZ4 match offset {offset} exceeds available window {total_avail}")

        if match_len == 15:
            while True:
                if pos >= n_src:
                    raise LZ4Error("Truncated match length extension")
                extra = mv[pos]
                pos += 1
                match_len += extra
                if match_len > max_output:
                    raise LZ4Error("LZ4 match length exceeds max_output")
                if extra != 255:
                    break
        match_len += 4

        if len(out) + match_len > max_output:
            raise LZ4Error("LZ4 match expansion exceeds max_output cap")

        # Copy from linked history and/or current output buffer, supporting overlapping RLE matches.
        if offset > len(out):
            from_hist = offset - len(out)
            take_hist = min(match_len, from_hist)
            start_h = hist_len - from_hist
            out.extend(history[start_h:start_h + take_hist])
            rem = match_len - take_hist
            if rem > 0:
                # Remaining bytes start at the beginning of out before this match.
                src_start = 0
                while rem > 0:
                    chunk = bytes(out[src_start:src_start + rem])
                    if not chunk:
                        raise LZ4Error("Internal LZ4 history-overlap copy underflow")
                    out.extend(chunk)
                    src_start += len(chunk)
                    rem -= len(chunk)
        elif match_len <= offset:
            start = len(out) - offset
            out.extend(out[start:start + match_len])
        else:
            # Overlap copy: repeat pattern of length ``offset`` cleanly.
            pat = bytes(out[-offset:])
            reps = (match_len // offset) + 1
            out.extend((pat * reps)[:match_len])

    return bytes(out)


def decompress_frame(
    data: bytes | bytearray | memoryview,
    *,
    max_output: int = _DEFAULT_MAX_OUTPUT,
    verify_checksums: bool = True,
) -> bytes:
    """Decode an LZ4 frame stream (supporting chained frames & skippable frames)."""
    mv = memoryview(data)
    n = len(mv)
    if n < 7:
        raise LZ4Error("Input too short to be an LZ4 frame")
    if max_output < 0:
        raise LZ4Error("max_output must be non-negative")

    pos = 0
    total_out = bytearray()

    while pos < n:
        if pos + 4 > n:
            raise LZ4Error("Truncated LZ4 frame magic")
        (magic,) = struct.unpack_from("<I", mv, pos)
        pos += 4

        if _SKIPPABLE_MIN <= magic <= _SKIPPABLE_MAX:
            if pos + 4 > n:
                raise LZ4Error("Truncated LZ4 skippable frame size")
            (skip_size,) = struct.unpack_from("<I", mv, pos)
            pos += 4
            if pos + skip_size > n:
                raise LZ4Error("Truncated LZ4 skippable frame payload")
            pos += skip_size
            continue

        if magic != LZ4_FRAME_MAGIC:
            raise LZ4Error(f"Bad LZ4 frame magic: 0x{magic:08x}")

        if pos + 3 > n:
            raise LZ4Error("Truncated LZ4 frame descriptor")
        desc_start = pos
        flg = mv[pos]
        bd = mv[pos + 1]
        pos += 2

        version = (flg >> 6) & 0x03
        if version != 1:
            raise LZ4Error(f"Unsupported LZ4 frame version: {version}")
        b_indep = bool((flg >> 5) & 1)
        b_checksum = bool((flg >> 4) & 1)
        c_size_flag = bool((flg >> 3) & 1)
        c_checksum = bool((flg >> 2) & 1)
        if flg & 0x02:
            raise LZ4Error("Reserved FLG bit set in LZ4 header")
        dict_id_flag = bool(flg & 0x01)

        block_max_id = (bd >> 4) & 0x07
        if block_max_id not in _BLOCK_MAX_TABLE or (bd & 0x8F) != 0:
            raise LZ4Error(f"Invalid LZ4 BD byte: 0x{bd:02x}")
        block_max_bytes = _BLOCK_MAX_TABLE[block_max_id]

        content_size = None
        if c_size_flag:
            if pos + 8 > n:
                raise LZ4Error("Truncated LZ4 content size")
            (content_size,) = struct.unpack_from("<Q", mv, pos)
            pos += 8
            if len(total_out) + content_size > max_output:
                raise LZ4Error(f"Declared LZ4 content size {content_size} exceeds max_output {max_output}")

        if dict_id_flag:
            if pos + 4 > n:
                raise LZ4Error("Truncated LZ4 dictionary ID")
            pos += 4

        if pos >= n:
            raise LZ4Error("Missing LZ4 header checksum")
        desc_bytes = mv[desc_start:pos]
        hc = mv[pos]
        pos += 1
        expected_hc = (xxh32(desc_bytes, 0) >> 8) & 0xFF
        if hc != expected_hc:
            raise LZ4Error(f"LZ4 header checksum mismatch: got 0x{hc:02x}, expected 0x{expected_hc:02x}")

        frame_out = bytearray()
        history = b""

        while True:
            if pos + 4 > n:
                raise LZ4Error("Truncated LZ4 block header")
            (blk_hdr,) = struct.unpack_from("<I", mv, pos)
            pos += 4
            if blk_hdr == 0:
                break

            is_uncompressed = bool(blk_hdr & _UNCOMPRESSED_BIT)
            blk_size = blk_hdr & _BLOCK_SIZE_MASK
            if blk_size > block_max_bytes:
                raise LZ4Error(f"LZ4 block size {blk_size} exceeds frame block max {block_max_bytes}")
            if pos + blk_size > n:
                raise LZ4Error("Truncated LZ4 block payload")
            blk_bytes = mv[pos:pos + blk_size]
            pos += blk_size

            if b_checksum:
                if pos + 4 > n:
                    raise LZ4Error("Truncated LZ4 block checksum")
                (stored_bc,) = struct.unpack_from("<I", mv, pos)
                pos += 4
                if verify_checksums:
                    calc_bc = xxh32(blk_bytes, 0)
                    if calc_bc != stored_bc:
                        raise LZ4Error(f"LZ4 block checksum mismatch: 0x{calc_bc:08x} != 0x{stored_bc:08x}")

            remaining_cap = max_output - (len(total_out) + len(frame_out))
            if is_uncompressed:
                if blk_size > remaining_cap:
                    raise LZ4Error("LZ4 uncompressed block exceeds max_output cap")
                decoded = bytes(blk_bytes)
            else:
                decoded = decompress_block(blk_bytes, max_output=remaining_cap, history=b"" if b_indep else history)

            frame_out.extend(decoded)
            if not b_indep:
                if len(decoded) >= _MAX_HISTORY:
                    history = decoded[-_MAX_HISTORY:]
                else:
                    history = (history + decoded)[-_MAX_HISTORY:]

        if c_checksum:
            if pos + 4 > n:
                raise LZ4Error("Truncated LZ4 content checksum")
            (stored_cc,) = struct.unpack_from("<I", mv, pos)
            pos += 4
            if verify_checksums:
                calc_cc = xxh32(frame_out, 0)
                if calc_cc != stored_cc:
                    raise LZ4Error(f"LZ4 content checksum mismatch: 0x{calc_cc:08x} != 0x{stored_cc:08x}")

        if content_size is not None and len(frame_out) != content_size:
            raise LZ4Error(f"LZ4 content size mismatch: decoded {len(frame_out)}, declared {content_size}")

        total_out.extend(frame_out)

    return bytes(total_out)


def compress_block(raw: bytes | bytearray | memoryview) -> bytes:
    """Compact pure-Python LZ4 block encoder (hash-table greedy match finder) for round-trip & .amcap."""
    src = bytes(raw)
    n = len(src)
    if n == 0:
        return b""
    out = bytearray()
    ht = {}
    anchor = 0
    pos = 0
    limit = n - 12

    def _emit_len(buf: bytearray, val: int) -> None:
        while val >= 255:
            buf.append(255)
            val -= 255
        buf.append(val)

    while pos < limit:
        seq = src[pos:pos + 4]
        prev = ht.get(seq)
        ht[seq] = pos
        if prev is not None and 0 < (pos - prev) <= 65535 and src[prev:prev + 4] == seq:
            ml = 4
            max_ml = n - 5 - pos
            while ml < max_ml and src[prev + ml] == src[pos + ml]:
                ml += 1
            lit_len = pos - anchor
            tok_lit = 15 if lit_len >= 15 else lit_len
            tok_ml = 15 if (ml - 4) >= 15 else (ml - 4)
            out.append((tok_lit << 4) | tok_ml)
            if lit_len >= 15:
                _emit_len(out, lit_len - 15)
            out.extend(src[anchor:pos])
            off = pos - prev
            out.append(off & 0xFF)
            out.append((off >> 8) & 0xFF)
            if (ml - 4) >= 15:
                _emit_len(out, (ml - 4) - 15)
            pos += ml
            anchor = pos
        else:
            pos += 1

    # Emit final literals
    lit_len = n - anchor
    tok_lit = 15 if lit_len >= 15 else lit_len
    out.append(tok_lit << 4)
    if lit_len >= 15:
        _emit_len(out, lit_len - 15)
    out.extend(src[anchor:n])
    return bytes(out)


def compress_frame(
    raw: bytes | bytearray | memoryview,
    *,
    block_checksum: bool = False,
    content_checksum: bool = True,
    store_content_size: bool = True,
) -> bytes:
    """Encode bytes into a standard LZ4 frame readable by both system ``lz4`` and ``decompress_frame``."""
    src = bytes(raw)
    flg = (1 << 6) | (1 << 5)  # version=01, B.Indep=1
    if block_checksum:
        flg |= 1 << 4
    if store_content_size:
        flg |= 1 << 3
    if content_checksum:
        flg |= 1 << 2
    bd = 4 << 4  # 64 KB blocks
    desc = bytearray([flg, bd])
    if store_content_size:
        desc.extend(struct.pack("<Q", len(src)))
    hc = (xxh32(desc, 0) >> 8) & 0xFF

    out = bytearray(LZ4_FRAME_MAGIC_BYTES)
    out.extend(desc)
    out.append(hc)

    blk_max = 64 * 1024
    for i in range(0, len(src), blk_max):
        chunk = src[i:i + blk_max]
        comp = compress_block(chunk)
        if len(comp) < len(chunk):
            payload = comp
            hdr = len(payload)
        else:
            payload = chunk
            hdr = len(payload) | _UNCOMPRESSED_BIT
        out.extend(struct.pack("<I", hdr))
        out.extend(payload)
        if block_checksum:
            out.extend(struct.pack("<I", xxh32(payload, 0)))

    out.extend(struct.pack("<I", 0))
    if content_checksum:
        out.extend(struct.pack("<I", xxh32(src, 0)))
    return bytes(out)
