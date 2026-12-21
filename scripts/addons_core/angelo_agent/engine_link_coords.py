# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Coordinate-space transforms and frame chunking for Bidirectional Live-Link (Unreal/Unity/Godot)."""

import json
import math

MAX_DELTA_HEADER_BYTES = 49152  # Safely below engine_link_protocol.MAX_HEADER (64 KiB).


def finite_floats(seq, expected_len):
    if not isinstance(seq, (list, tuple)) or len(seq) != expected_len:
        return None
    out = []
    for item in seq:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        val = float(item)
        if not math.isfinite(val):
            return None
        out.append(val)
    return tuple(out)


def finite_scalar(val):
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    return f if math.isfinite(f) else None


def engine_pos_to_blender(pos, engine="godot"):
    """Convert a 3D position from Godot (Y-up RH m), Unity (Y-up LH m), or Unreal (Z-up LH cm) to Blender Z-up RH m."""
    x, y, z = float(pos[0]), float(pos[1]), float(pos[2])
    eng = str(engine or "godot").lower()
    if eng == "godot":
        return (x, -z, y)
    if eng == "unity":
        return (x, z, y)
    if eng == "unreal":
        return (y * 0.01, x * 0.01, z * 0.01)
    return (x, y, z)


def blender_pos_to_engine(pos, engine="godot"):
    """Inverse of ``engine_pos_to_blender``."""
    x, y, z = float(pos[0]), float(pos[1]), float(pos[2])
    eng = str(engine or "godot").lower()
    if eng == "godot":
        return (x, z, -y)
    if eng == "unity":
        return (x, z, y)
    if eng == "unreal":
        return (y * 100.0, x * 100.0, z * 100.0)
    return (x, y, z)


def engine_scale_to_blender(scale, engine="godot"):
    sx, sy, sz = float(scale[0]), float(scale[1]), float(scale[2])
    eng = str(engine or "godot").lower()
    if eng in {"godot", "unity"}:
        return (sx, sz, sy)
    if eng == "unreal":
        return (sy, sx, sz)
    return (sx, sy, sz)


def blender_scale_to_engine(scale, engine="godot"):
    sx, sy, sz = float(scale[0]), float(scale[1]), float(scale[2])
    eng = str(engine or "godot").lower()
    if eng in {"godot", "unity"}:
        return (sx, sz, sy)
    if eng == "unreal":
        return (sy, sx, sz)
    return (sx, sy, sz)


def engine_quat_to_blender(quat_xyzw, engine="godot"):
    """Convert engine quaternion ``(x, y, z, w)`` to Blender quaternion ``(w, x, y, z)``."""
    qx, qy, qz, qw = float(quat_xyzw[0]), float(quat_xyzw[1]), float(quat_xyzw[2]), float(quat_xyzw[3])
    eng = str(engine or "godot").lower()
    if eng == "godot":
        res = (qw, qx, -qz, qy)
    elif eng == "unity":
        res = (qw, -qx, -qz, -qy)
    elif eng == "unreal":
        res = (qw, -qy, -qx, -qz)
    else:
        res = (qw, qx, qy, qz)
    norm = math.sqrt(sum(c * c for c in res)) or 1.0
    return tuple(c / norm for c in res)


def blender_quat_to_engine(quat_wxyz, engine="godot"):
    """Convert Blender quaternion ``(w, x, y, z)`` to engine quaternion ``(x, y, z, w)``."""
    qw, qx, qy, qz = float(quat_wxyz[0]), float(quat_wxyz[1]), float(quat_wxyz[2]), float(quat_wxyz[3])
    eng = str(engine or "godot").lower()
    if eng == "godot":
        res = (qx, qz, -qy, qw)
    elif eng == "unity":
        res = (-qx, -qz, -qy, qw)
    elif eng == "unreal":
        res = (-qy, -qx, -qz, qw)
    else:
        res = (qx, qy, qz, qw)
    norm = math.sqrt(sum(c * c for c in res)) or 1.0
    return tuple(c / norm for c in res)


def chunk_delta_frames(header, payload=b"", *, max_header_bytes=MAX_DELTA_HEADER_BYTES):
    """Split a large ``scene_delta`` header into frames <= ``max_header_bytes`` (<64 KiB FrameError limit)."""
    if header is None:
        return []
    raw_len = len(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    if raw_len <= max_header_bytes:
        return [(header, payload)]

    engine = header.get("engine", "godot")
    keys = ("transforms", "materials", "rigs", "lights", "mesh_deltas", "removed")

    def _empty():
        return {"type": "scene_delta", "engine": engine, **{k: [] for k in keys}}

    frames = []
    cur = _empty()
    cur_chunks, cur_offset = [], 0
    base_bytes = len(json.dumps(cur, separators=(",", ":")).encode("utf-8"))
    cur_bytes = base_bytes

    def _flush():
        nonlocal cur, cur_chunks, cur_offset, cur_bytes
        if any(cur[k] for k in keys):
            frames.append((cur, b"".join(cur_chunks)))
        cur, cur_chunks, cur_offset, cur_bytes = _empty(), [], 0, base_bytes

    for key in keys:
        for item in header.get(key) or ():
            entry = dict(item) if isinstance(item, dict) else item
            chunk_data = b""
            if key == "mesh_deltas" and isinstance(entry, dict):
                off = int(entry.get("byte_offset", 0))
                blen = int(entry.get("byte_length", 0))
                chunk_data = payload[off:off + blen]
            item_bytes = len(json.dumps(entry, separators=(",", ":")).encode("utf-8")) + 2
            if cur_bytes + item_bytes > max_header_bytes and cur_bytes > base_bytes:
                _flush()
            if key == "mesh_deltas" and isinstance(entry, dict):
                entry["byte_offset"] = cur_offset
                cur_chunks.append(chunk_data)
                cur_offset += len(chunk_data)
            cur[key].append(entry)
            cur_bytes += item_bytes
    _flush()
    return frames
