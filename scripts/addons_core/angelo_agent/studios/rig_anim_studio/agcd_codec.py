# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compact cross-platform AGCD v1 binary cage-delta & AGCT topology codec (NO_NUMPY_OK)."""

from __future__ import annotations

import struct
import zlib

try:
    import numpy as _np
except Exception:
    _np = None

AGCD_MAGIC = b"AGCD"
AGCD_VERSION = 1
# 24-byte little-endian header:
# magic(4s), version(H), flags(H), frame(i32 signed), vertex_count(u32), subdiv(B), engine(B), reserved(H), topo_crc(u32)
AGCD_HEADER_FMT = "<4sHHiIBBHI"
AGCD_HEADER_SIZE = struct.calcsize(AGCD_HEADER_FMT)  # exactly 24 bytes
AGCT_MAGIC = b"AGCT"
AGCT_VERSION = 1
# 24-byte topology handshake header:
# magic(4s), version(H), flags(H), vertex_count(u32), tri_count(u32), uv_count(u32), topo_crc(u32)
AGCT_HEADER_FMT = "<4sHHIIII"
AGCT_HEADER_SIZE = struct.calcsize(AGCT_HEADER_FMT)  # exactly 24 bytes

ENGINE_CODES = {"BLENDER": 0, "UNREAL": 1, "GODOT": 2, "UNITY": 3, "THREEJS": 4}
CODE_TO_ENGINE = {v: k for k, v in ENGINE_CODES.items()}


def convert_coords_for_engine(verts, engine: str):
    """Convert Blender Z-up right-handed meters to target engine coordinate system."""
    eng = str(engine or "UNREAL").upper()
    if _np is not None:
        arr = _np.asarray(verts, dtype=_np.float32)
        if arr.size == 0:
            return arr.reshape((0, 3))
        out = _np.empty_like(arr, dtype=_np.float32)
        if eng == "UNREAL":
            out[:, 0] = arr[:, 0] * 100.0
            out[:, 1] = -arr[:, 1] * 100.0
            out[:, 2] = arr[:, 2] * 100.0
        elif eng in ("GODOT", "THREEJS"):
            out[:, 0] = arr[:, 0]
            out[:, 1] = arr[:, 2]
            out[:, 2] = -arr[:, 1]
        elif eng == "UNITY":
            out[:, 0] = -arr[:, 0]
            out[:, 1] = arr[:, 2]
            out[:, 2] = arr[:, 1]
        else:
            out[:] = arr
        return out

    out = []
    if eng == "UNREAL":
        for x, y, z in verts:
            out.append([float(x) * 100.0, -float(y) * 100.0, float(z) * 100.0])
    elif eng in ("GODOT", "THREEJS"):
        for x, y, z in verts:
            out.append([float(x), float(z), -float(y)])
    elif eng == "UNITY":
        for x, y, z in verts:
            out.append([-float(x), float(z), float(y)])
    else:
        for x, y, z in verts:
            out.append([float(x), float(y), float(z)])
    return out


def topology_crc32(vertex_count: int, face_indices) -> int:
    """Arity-aware deterministic topology CRC32 preventing quad/tri collisions."""
    buf = bytearray(struct.pack("<I", int(vertex_count)))
    for face in face_indices or ():
        f_len = len(face)
        buf.extend(struct.pack("<H", min(65535, f_len)))
        for vi in face:
            buf.extend(struct.pack("<I", int(vi)))
    return zlib.crc32(buf) & 0xFFFFFFFF


def topology_crc32_arrays(vertex_count: int, loop_totals, loop_verts) -> int:
    """Fast vectorized topology CRC32 matching ``topology_crc32`` when given Blender foreach_get buffers."""
    if _np is None:
        faces = []
        off = 0
        for cnt in loop_totals:
            c = int(cnt)
            faces.append(loop_verts[off:off + c])
            off += c
        return topology_crc32(vertex_count, faces)
    crc = zlib.crc32(struct.pack("<I", int(vertex_count)))
    totals = _np.asarray(loop_totals, dtype=_np.uint16)
    verts = _np.asarray(loop_verts, dtype="<u4")
    off = 0
    for c in totals.tolist():
        crc = zlib.crc32(struct.pack("<H", c), crc)
        crc = zlib.crc32(verts[off:off + c].tobytes(), crc)
        off += c
    return crc & 0xFFFFFFFF


def encode_cage_frame(
    verts,
    *,
    frame: int = 1,
    engine: str = "UNREAL",
    subdiv_level: int = 1,
    topology_crc: int = 0,
    flags: int = 0,
    already_converted: bool = False,
) -> bytes:
    """Encode a compact cross-platform AGCD v1 binary cage frame (24-byte header + N*12 float32 LE)."""
    eng = str(engine or "UNREAL").upper()
    if eng not in ENGINE_CODES:
        eng = "BLENDER"
    conv = verts if already_converted else convert_coords_for_engine(verts, eng)
    n = len(conv)
    sub = max(0, min(3, int(subdiv_level)))
    header = struct.pack(
        AGCD_HEADER_FMT,
        AGCD_MAGIC,
        AGCD_VERSION,
        int(flags) & 0xFFFF,
        int(frame),
        n,
        sub,
        ENGINE_CODES[eng],
        0,
        int(topology_crc) & 0xFFFFFFFF,
    )
    if _np is not None:
        arr = _np.asarray(conv, dtype="<f4").reshape((n, 3))
        return header + arr.tobytes()
    out = bytearray(AGCD_HEADER_SIZE + n * 12)
    out[:AGCD_HEADER_SIZE] = header
    off = AGCD_HEADER_SIZE
    for x, y, z in conv:
        struct.pack_into("<3f", out, off, float(x), float(y), float(z))
        off += 12
    return bytes(out)


def decode_cage_frame(payload: bytes) -> dict:
    """Decode an AGCD v1 binary frame back to header metadata + vertex coordinates."""
    if not isinstance(payload, (bytes, bytearray, memoryview)) or len(payload) < AGCD_HEADER_SIZE:
        raise ValueError("AGCD payload too short for 24-byte header")
    magic, ver, flags, frame, n, sub, eng_code, _res, crc = struct.unpack_from(AGCD_HEADER_FMT, payload, 0)
    if magic != AGCD_MAGIC:
        raise ValueError(f"Invalid AGCD magic: {magic!r}")
    if ver != AGCD_VERSION:
        raise ValueError(f"Unsupported AGCD version: {ver}")
    expected = AGCD_HEADER_SIZE + n * 12
    if len(payload) < expected:
        raise ValueError(f"Truncated AGCD payload ({len(payload)} < {expected})")
    if _np is not None:
        arr = _np.frombuffer(payload, dtype="<f4", count=n * 3, offset=AGCD_HEADER_SIZE).reshape((n, 3))
        verts = arr.tolist()
    else:
        verts = [
            list(struct.unpack_from("<3f", payload, AGCD_HEADER_SIZE + i * 12))
            for i in range(n)
        ]
    return {
        "version": ver,
        "flags": flags,
        "frame": int(frame),
        "vertex_count": n,
        "subdiv_level": sub,
        "engine": CODE_TO_ENGINE.get(eng_code, "BLENDER"),
        "topology_crc": crc,
        "verts": verts,
    }


def encode_cage_topology(
    vertex_count: int,
    tri_indices,
    tri_uvs=None,
    tri_mat_ids=None,
    *,
    topology_crc: int = 0,
    flags: int = 0,
) -> bytes:
    """Encode an AGCT v1 binary topology handshake for 1-to-1 cage vertex correspondence in Unreal.

    Layout (all little-endian):
    - 24B header: magic='AGCT', ver=1, flags, vertex_count, tri_count, uv_corner_count (0 or tri_count*3), topo_crc
    - tri_count * 3 * u32: base cage triangle vertex indices (exact Blender vertex indices)
    - tri_count * i32: per-triangle material slot ID
    - uv_corner_count * 2 * f32: per-triangle-corner (u, v) in Unreal UV orientation (v flipped as 1 - v)
    """
    n_verts = int(vertex_count)
    tris = list(tri_indices) if tri_indices is not None else []
    n_tris = len(tris)
    has_uv = tri_uvs is not None and len(tri_uvs) == n_tris * 3
    uv_count = n_tris * 3 if has_uv else 0
    header = struct.pack(
        AGCT_HEADER_FMT,
        AGCT_MAGIC,
        AGCT_VERSION,
        int(flags) & 0xFFFF,
        n_verts,
        n_tris,
        uv_count,
        int(topology_crc) & 0xFFFFFFFF,
    )
    if _np is not None:
        t_arr = _np.asarray(tris, dtype="<u4").reshape((n_tris, 3)) if n_tris else _np.empty((0, 3), dtype="<u4")
        m_arr = (
            _np.asarray(tri_mat_ids, dtype="<i4").reshape((n_tris,))
            if tri_mat_ids is not None and len(tri_mat_ids) == n_tris
            else _np.zeros((n_tris,), dtype="<i4")
        )
        uv_bytes = (
            _np.asarray(tri_uvs, dtype="<f4").reshape((uv_count, 2)).tobytes()
            if has_uv else b""
        )
        return header + t_arr.tobytes() + m_arr.tobytes() + uv_bytes
    buf = bytearray(header)
    for t in tris:
        buf.extend(struct.pack("<3I", int(t[0]), int(t[1]), int(t[2])))
    for i in range(n_tris):
        mid = int(tri_mat_ids[i]) if tri_mat_ids is not None and i < len(tri_mat_ids) else 0
        buf.extend(struct.pack("<i", mid))
    if has_uv:
        for uv in tri_uvs:
            buf.extend(struct.pack("<2f", float(uv[0]), float(uv[1])))
    return bytes(buf)
