# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OpenNURBS (.3dm) TCODE/UUID constants, binary chunk framing, bounded zlib decompression & header inspector."""

import re
import struct
import uuid
import zlib

_MAX_DECOMPRESS_BYTES = 64 * 1024 * 1024
_MAX_CAD_OUT_BYTES = 50 * 1024 * 1024
_MAX_3DM_ELEMENTS = 500_000

# ---------------------------------------------------------------------------
# OpenNURBS (.3dm) TCODE & Class UUID Constants (opennurbs_3dm.h)
# ---------------------------------------------------------------------------
TCODE_COMMENTBLOCK = 0x00000001
TCODE_ENDOFFILE = 0x7FFFFFFF
TCODE_ENDOFFILE_GOO = 0x7FFFFFFE
TCODE_SHORT = 0x80000000
TCODE_CRC = 0x00008000
TCODE_ENDOFTABLE = 0xFFFFFFFF

TCODE_OPENNURBS_OBJECT = 0x00020000
TCODE_INTERFACE = 0x01000000
TCODE_TABLE = 0x10000000
TCODE_TABLEREC = 0x20000000
TCODE_USER = 0x40000000

TCODE_ANONYMOUS_CHUNK = TCODE_OPENNURBS_OBJECT | TCODE_CRC  # 0x00028000
TCODE_OBJECT_TABLE = TCODE_TABLE | 0x0013  # 0x10000013 (real OpenNURBS)
TCODE_OBJECT_RECORD = TCODE_TABLEREC | TCODE_CRC | 0x0070  # 0x20008070 (real OpenNURBS)
TCODE_OBJECT_RECORD_TYPE = TCODE_INTERFACE | TCODE_SHORT | 0x0071  # 0x81000071
TCODE_OBJECT_RECORD_END = TCODE_INTERFACE | TCODE_SHORT | 0x007F  # 0x8100007F
TCODE_OPENNURBS_CLASS = TCODE_OPENNURBS_OBJECT | 0x7FFA  # 0x00027FFA
TCODE_OPENNURBS_CLASS_UUID = TCODE_OPENNURBS_OBJECT | TCODE_CRC | 0x7FFB  # 0x0002FFFB
TCODE_OPENNURBS_CLASS_DATA = TCODE_OPENNURBS_OBJECT | TCODE_CRC | 0x7FFC  # 0x0002FFFC
TCODE_OPENNURBS_CLASS_USERDATA = TCODE_OPENNURBS_OBJECT | TCODE_CRC | 0x7FFD  # 0x0002FFFD
TCODE_OPENNURBS_CLASS_END = TCODE_OPENNURBS_OBJECT | TCODE_SHORT | 0x7FFF  # 0x80027FFF

# Accept both official OpenNURBS TCODEs and simplified table TCODE aliases
_OBJECT_TABLE_TCODES = frozenset({
    TCODE_OBJECT_TABLE, TCODE_OBJECT_TABLE | TCODE_CRC,
    0x20000010, 0x20008010,
})
_OBJECT_RECORD_TCODES = frozenset({
    TCODE_OBJECT_RECORD, TCODE_TABLEREC | 0x0070,
    0x20000011, 0x20008011,
})
_OBJECT_RECORD_TYPE_TCODES = frozenset({
    TCODE_OBJECT_RECORD_TYPE, 0x80010071, 0x80000071, 0x80000012, 0x81000012,
})
_OPENNURBS_CLASS_TCODES = frozenset({
    TCODE_OPENNURBS_CLASS, TCODE_OPENNURBS_CLASS | TCODE_CRC,
    0x00020001, 0x00028001, 0x20000012, 0x20008012,
})
_CLASS_UUID_TCODES = frozenset({
    TCODE_OPENNURBS_CLASS_UUID, TCODE_OPENNURBS_OBJECT | 0x7FFB,
})
_CLASS_DATA_TCODES = frozenset({
    TCODE_OPENNURBS_CLASS_DATA, TCODE_OPENNURBS_OBJECT | 0x7FFC,
})
_CLASS_END_TCODES = frozenset({
    TCODE_OPENNURBS_CLASS_END, TCODE_OPENNURBS_CLASS_END | TCODE_CRC,
})
_ANONYMOUS_CHUNK_TCODES = frozenset({
    TCODE_ANONYMOUS_CHUNK, TCODE_OPENNURBS_OBJECT,
    TCODE_USER | TCODE_CRC, TCODE_USER,
})

ON_UUID_MESH = uuid.UUID("4ED7D4DC-E947-11d3-BFE5-0010830122F0")
ON_UUID_NURBS_CURVE = uuid.UUID("4ED7D4DD-E947-11d3-BFE5-0010830122F0")
ON_UUID_NURBS_SURFACE = uuid.UUID("4ED7D4DE-E947-11d3-BFE5-0010830122F0")
ON_UUID_POLYLINE_CURVE = uuid.UUID("4ED7D4E6-E947-11d3-BFE5-0010830122F0")
ON_UUID_LINE_CURVE = uuid.UUID("4ED7D4DB-E947-11d3-BFE5-0010830122F0")
ON_UUID_POINT_CLOUD = uuid.UUID("2488F347-F8FA-11d3-BFEC-0010830122F0")
ON_UUID_BREP = uuid.UUID("60B5DBC5-E660-11d3-BFE4-0010830122F0")
ON_UUID_EXTRUSION = uuid.UUID("36F53175-72B8-4D47-BF1F-B4E6FC24F4B9")
TCODE_SETTINGS_TABLE = TCODE_TABLE | 0x0012
TCODE_SETTINGS_UNITSANDTOLS = TCODE_SETTINGS_TABLE | TCODE_CRC | 0x0002
ON_UNIT_SYSTEM_TO_M = {2: 0.001, 3: 0.01, 4: 1.0, 5: 1000.0, 8: 0.0254, 9: 0.3048, 10: 1609.344}

_UUID_TO_CLASS = {
    ON_UUID_MESH: "ON_Mesh",
    ON_UUID_NURBS_CURVE: "ON_NurbsCurve",
    ON_UUID_NURBS_SURFACE: "ON_NurbsSurface",
    ON_UUID_POLYLINE_CURVE: "ON_PolylineCurve",
    ON_UUID_LINE_CURVE: "ON_LineCurve",
    ON_UUID_POINT_CLOUD: "ON_PointCloud",
    ON_UUID_BREP: "ON_Brep",
    ON_UUID_EXTRUSION: "ON_Extrusion",
}
_OBJ_TYPE_TO_CLASS = {
    2: "ON_PointCloud",
    4: "ON_NurbsCurve",
    8: "ON_NurbsSurface",
    16: "ON_Brep",
    32: "ON_Mesh",
}


def _bounded_zlib_decompress(data, expected_bytes=None):
    """Decompress a zlib stream with strict memory cap; returns (raw_bytes, consumed_len) or (None, 0)."""
    cap = _MAX_DECOMPRESS_BYTES
    if expected_bytes is not None:
        if expected_bytes <= 0 or expected_bytes > _MAX_DECOMPRESS_BYTES:
            return None, 0
        cap = expected_bytes
    try:
        dec = zlib.decompressobj()
        out = dec.decompress(data, cap + 1)
        if len(out) > cap or dec.unconsumed_tail:
            return None, 0
        if not dec.eof:
            tail = dec.flush(cap + 1 - len(out))
            out += tail
        if not dec.eof or len(out) > cap:
            return None, 0
        consumed = len(data) - len(dec.unused_data)
        return out, consumed
    except Exception:
        return None, 0


def _read_3dm_chunk(buf, pos, end, is_64bit):
    """Read one OpenNURBS chunk header -> (tcode, is_short, val_or_len, p_start, p_end, next_pos) or None."""
    if pos + 8 > end:
        return None
    tcode = struct.unpack_from("<I", buf, pos)[0]
    if tcode & TCODE_SHORT:
        sval = struct.unpack_from("<i", buf, pos + 4)[0]
        return tcode, True, sval, pos + 8, pos + 8, pos + 8
    if is_64bit:
        if pos + 12 > end:
            return None
        length = struct.unpack_from("<q", buf, pos + 4)[0]
        body_start = pos + 12
    else:
        length = struct.unpack_from("<I", buf, pos + 4)[0]
        body_start = pos + 8
    if length < 0 or body_start + length > end:
        return None
    next_pos = body_start + length
    payload_end = (next_pos - 4) if ((tcode & TCODE_CRC) and length >= 4) else next_pos
    return tcode, False, length, body_start, payload_end, next_pos


def _looks_like_3dm_top_tcode(buf, pos, end):
    if pos == end:
        return True
    if pos + 4 > end:
        return False
    tc = struct.unpack_from("<I", buf, pos)[0]
    if tc in (TCODE_ENDOFFILE, TCODE_ENDOFFILE_GOO, TCODE_ENDOFTABLE, TCODE_COMMENTBLOCK):
        return True
    return (tc & 0xF0000000) in (TCODE_TABLE, TCODE_TABLEREC, TCODE_SHORT)


def _skip_3dm_start_section(buf, pos, end, is_64bit):
    """Advance past optional TCODE_COMMENTBLOCK start section (supports both 32-bit and 64-bit lengths in v5+)."""
    if pos + 8 > end:
        return pos
    tc = struct.unpack_from("<I", buf, pos)[0]
    if tc != TCODE_COMMENTBLOCK:
        return pos
    # Try 64-bit chunk length first for v5+, then 32-bit length (used by Rhino v5+ Read3dmStartSection)
    candidates = []
    if is_64bit and pos + 12 <= end:
        l64 = struct.unpack_from("<q", buf, pos + 4)[0]
        if 0 <= l64 <= end - (pos + 12):
            candidates.append(pos + 12 + l64)
    l32 = struct.unpack_from("<I", buf, pos + 4)[0]
    if 0 <= l32 <= end - (pos + 8):
        candidates.append(pos + 8 + l32)
    for nxt in candidates:
        if _looks_like_3dm_top_tcode(buf, nxt, end):
            return nxt
    return candidates[0] if candidates else pos


def _read_on_buffer(buf, pos, end, expected_bytes):
    """Read raw or OpenNURBS zlib-compressed buffer of `expected_bytes` (supports v5-v8 <QIB and v2-v4 <IIB + CRC32)."""
    if expected_bytes == 0:
        return b"", pos
    if expected_bytes < 0 or expected_bytes > _MAX_DECOMPRESS_BYTES:
        return None, pos

    def _check_crc(data, crc_val):
        return crc_val == 0 or (zlib.crc32(data) & 0xFFFFFFFF) == crc_val

    # Pattern 1: OpenNURBS ReadCompressedBuffer: uint64 (v5-v8 <QIB) or uint32 (v2-v4 <IIB) expected size + crc32 + method
    for fmt, hlen in (("<QIB", 13), ("<IIB", 9)):
        if pos + hlen <= end:
            sz_hdr, crc_hdr, method = struct.unpack_from(fmt, buf, pos)
            if sz_hdr == expected_bytes and method in (0, 1):
                dpos = pos + hlen
                if method == 0 and dpos + expected_bytes <= end:
                    raw = buf[dpos:dpos + expected_bytes]
                    if _check_crc(raw, crc_hdr):
                        return raw, dpos + expected_bytes
                if method == 1 and dpos < end:
                    if dpos + 4 <= end and buf[dpos] != 0x78:
                        clen = struct.unpack_from("<I", buf, dpos)[0]
                        if 2 <= clen <= end - (dpos + 4):
                            out, _ = _bounded_zlib_decompress(buf[dpos + 4:dpos + 4 + clen], expected_bytes)
                            if out is not None and len(out) == expected_bytes and _check_crc(out, crc_hdr):
                                return out, dpos + 4 + clen
                    out, consumed = _bounded_zlib_decompress(buf[dpos:end], expected_bytes)
                    if out is not None and len(out) == expected_bytes and _check_crc(out, crc_hdr):
                        return out, dpos + consumed
    # Pattern 2: Direct ReadCompressedBuffer: crc (uint32) + method (uint8 == 1) + zlib stream
    if pos + 6 <= end:
        crc_hdr, method = struct.unpack_from("<IB", buf, pos)
        if method == 1 and buf[pos + 5] == 0x78:
            out, consumed = _bounded_zlib_decompress(buf[pos + 5:end], expected_bytes)
            if out is not None and len(out) == expected_bytes and _check_crc(out, crc_hdr):
                return out, pos + 5 + consumed
    # Pattern 3: Uncompressed raw bytes
    if pos + expected_bytes <= end:
        return buf[pos:pos + expected_bytes], pos + expected_bytes
    return None, pos


def _read_on_array(buf, pos, end, elem_size, max_count=_MAX_3DM_ELEMENTS):
    """Read OpenNURBS ON_SimpleArray (int32 count + raw or zlib-compressed element bytes)."""
    if pos + 4 > end:
        return None, 0, pos
    count = struct.unpack_from("<i", buf, pos)[0]
    if count < 0 or count > max_count:
        return None, 0, pos
    pos += 4
    if count == 0:
        return b"", 0, pos
    raw, next_pos = _read_on_buffer(buf, pos, end, count * elem_size)
    if raw is None:
        return None, 0, pos
    return raw, count, next_pos


def _decode_on_uuid(raw16):
    try:
        u_le = uuid.UUID(bytes_le=raw16)
        if u_le in _UUID_TO_CLASS:
            return _UUID_TO_CLASS[u_le]
        u_be = uuid.UUID(bytes=raw16)
        if u_be in _UUID_TO_CLASS:
            return _UUID_TO_CLASS[u_be]
    except ValueError:
        pass
    return None


def inspect_3dm_header(raw_bytes):
    """Inspect OpenNURBS 32-byte ASCII header -> dict(version, is_64bit, header_text) or None."""
    if not raw_bytes or len(raw_bytes) < 32:
        return None
    magic = b"3D Geometry File Format"
    idx = raw_bytes[:64].find(magic)
    if idx == -1 or idx + 32 > len(raw_bytes):
        return None
    hdr = raw_bytes[idx:idx + 32].decode("ascii", errors="ignore")
    tail = hdr[len(magic):].strip()
    m = re.search(r"(\d+)", tail)
    ver = int(m.group(1)) if m else 0
    return {"version": ver, "is_64bit": ver >= 5, "header_text": hdr.strip(), "body_offset": idx + 32}
