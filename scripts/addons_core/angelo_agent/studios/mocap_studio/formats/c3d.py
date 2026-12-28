# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native C3D binary optical marker reader and writer (Intel 84, DEC 85, SGI 86).

Handles every classic C3D pitfall:
- Reads the processor byte in the parameter block FIRST (84=Intel LE, 85=DEC VAX, 86=SGI MIPS BE)
  because it dictates endianness for both header and point data.
- DEC single-precision float conversion: reorder bytes ``[b2, b3, b0, b1]``, unpack ``<f4``, divide
  by 4.0 (exponent byte == 0 -> exact 0.0).
- Negative ``POINT:SCALE`` selects float storage (coordinates are NOT multiplied by ``scale``).
- Negative 4th word (residual < 0) marks an invalid/occluded marker sample (``valid[f, m] = False``).
- Frame counts > 65535 read from ``TRIAL:ACTUAL_START_FIELD`` / ``TRIAL:ACTUAL_END_FIELD`` (2 x i16 -> u32).
- Automatically normalizes ``POINT:UNITS`` (``mm`` -> metres, ``cm`` -> metres, ``m`` -> metres).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import struct

import numpy as np

PROC_INTEL = 84
PROC_DEC = 85
PROC_SGI = 86

_UNIT_SCALE = {
    "mm": 0.001,
    "millimeter": 0.001,
    "millimeters": 0.001,
    "cm": 0.01,
    "centimeter": 0.01,
    "centimeters": 0.01,
    "m": 1.0,
    "meter": 1.0,
    "meters": 1.0,
    "in": 0.0254,
    "inch": 0.0254,
    "inches": 0.0254,
}


@dataclass
class C3DTrial:
    """Decoded C3D optical motion-capture trial in metres."""

    labels: list[str]
    points: np.ndarray          # (F, M, 3) float64 metres (NaN where valid is False)
    valid: np.ndarray           # (F, M) bool
    residuals: np.ndarray       # (F, M) float64
    fps: float
    start_frame: int
    end_frame: int
    processor: int
    units: str = "mm"
    params: dict[str, dict[str, object]] = field(default_factory=dict)


def dec_bytes_to_float(raw4: bytes | bytearray | memoryview) -> float:
    """Convert 4-byte DEC VAX F-float to IEEE float."""
    b0, b1, b2, b3 = raw4[0], raw4[1], raw4[2], raw4[3]
    # DEC exponent occupies bits 7..14 of the first 16-bit word (b1 bit 0..6 and b0 bit 7).
    exp = ((b1 & 0x7F) << 1) | ((b0 >> 7) & 0x01)
    if exp == 0:
        return 0.0
    reordered = bytes((b2, b3, b0, b1))
    (val,) = struct.unpack("<f", reordered)
    return float(val) * 0.25


def float_to_dec_bytes(val: float) -> bytes:
    """Convert IEEE float to 4-byte DEC VAX F-float."""
    fv = float(val)
    if fv == 0.0 or not np.isfinite(fv):
        return b"\x00\x00\x00\x00"
    b = struct.pack("<f", fv * 4.0)
    return bytes((b[2], b[3], b[0], b[1]))


def _unpack_float(raw: bytes | memoryview, offset: int, proc: int) -> float:
    if proc == PROC_DEC:
        return dec_bytes_to_float(raw[offset:offset + 4])
    endian = ">" if proc == PROC_SGI else "<"
    return float(struct.unpack_from(f"{endian}f", raw, offset)[0])


def _unpack_i16(raw: bytes | memoryview, offset: int, proc: int) -> int:
    endian = ">" if proc == PROC_SGI else "<"
    return int(struct.unpack_from(f"{endian}h", raw, offset)[0])


def _unpack_u16(raw: bytes | memoryview, offset: int, proc: int) -> int:
    endian = ">" if proc == PROC_SGI else "<"
    return int(struct.unpack_from(f"{endian}H", raw, offset)[0])


def _parse_parameters(raw: bytes, param_block: int) -> tuple[int, dict[str, dict[str, object]]]:
    """Parse C3D parameter section starting at 1-based 512-byte ``param_block``."""
    base = (param_block - 1) * 512
    if base + 4 > len(raw):
        raise ValueError("C3D parameter section out of bounds")
    n_blocks = raw[base + 2]
    proc = raw[base + 3]
    if proc not in (PROC_INTEL, PROC_DEC, PROC_SGI):
        raise ValueError(f"Unsupported C3D processor code: {proc}")
    section_end = min(len(raw), base + max(1, n_blocks) * 512)
    pos = base + 4

    groups: dict[int, str] = {}
    params: dict[str, dict[str, object]] = {}
    raw_params: list[tuple[int, str, object]] = []

    while pos + 2 <= section_end:
        name_len_signed = struct.unpack_from("<b", raw, pos)[0]
        group_id_signed = struct.unpack_from("<b", raw, pos + 1)[0]
        pos += 2
        if name_len_signed == 0 or group_id_signed == 0:
            break
        name_len = abs(name_len_signed)
        if pos + name_len + 2 > section_end:
            break
        name = raw[pos:pos + name_len].decode("ascii", errors="replace").strip().upper()
        pos += name_len
        next_offset = _unpack_i16(raw, pos, proc)
        next_pos = (pos + next_offset) if next_offset > 0 else section_end
        pos += 2

        if group_id_signed < 0:
            gid = abs(group_id_signed)
            groups[gid] = name
            params.setdefault(name, {})
        else:
            gid = group_id_signed
            if pos + 2 > section_end:
                break
            dtype = struct.unpack_from("<b", raw, pos)[0]
            n_dims = raw[pos + 1]
            pos += 2
            dims = [raw[pos + i] for i in range(n_dims)] if n_dims > 0 else []
            pos += n_dims
            total = 1
            for d in dims:
                total *= max(0, int(d))
            val: object = None
            if dtype == -1:  # char array
                if n_dims == 0:
                    val = raw[pos:pos + 1].decode("ascii", errors="replace").strip()
                elif n_dims == 1:
                    val = raw[pos:pos + dims[0]].decode("ascii", errors="replace").strip()
                else:
                    str_len = dims[0]
                    count = total // max(1, str_len)
                    val = [
                        raw[pos + i * str_len:pos + (i + 1) * str_len].decode("ascii", errors="replace").strip()
                        for i in range(count)
                    ]
            elif dtype == 1:  # signed byte
                items = list(struct.unpack_from(f"<{total}b", raw, pos)) if total else []
                val = items[0] if not dims and items else items
            elif dtype == 2:  # i16
                endian = ">" if proc == PROC_SGI else "<"
                items = list(struct.unpack_from(f"{endian}{total}h", raw, pos)) if total else []
                val = items[0] if not dims and items else items
            elif dtype == 4:  # float32 (Intel/DEC/SGI)
                items = [_unpack_float(raw, pos + i * 4, proc) for i in range(total)]
                val = items[0] if not dims and items else items
            raw_params.append((gid, name, val))

        if next_offset <= 0 or next_pos <= pos:
            break
        pos = min(section_end, next_pos)

    # Resolve all parameter group names in a second pass (handles parameters written before their group record)
    for gid, pname, val in raw_params:
        gname = groups.get(gid, f"GROUP_{gid}")
        params.setdefault(gname, {})[pname] = val

    return proc, params


def _u32_from_trial_words(words) -> int | None:
    if isinstance(words, (list, tuple)) and len(words) >= 2:
        lo = int(words[0]) & 0xFFFF
        hi = int(words[1]) & 0xFFFF
        return (hi << 16) | lo
    return None


def read_c3d(filepath: str | Path) -> C3DTrial:
    """Read a C3D file (Intel 84, DEC 85, or SGI 86) into a metric ``C3DTrial``."""
    raw = Path(filepath).read_bytes()
    if len(raw) < 1024:
        raise ValueError("File too short to be a valid C3D trial")
    param_block = raw[0]
    if param_block < 2 or raw[1] != 0x50:
        raise ValueError(f"Invalid C3D header marker (block={param_block}, key=0x{raw[1]:02x})")

    # Read processor byte FIRST so header words use the exact right byte order.
    proc, params = _parse_parameters(raw, param_block)

    pt_params = params.get("POINT", {})
    tr_params = params.get("TRIAL", {})

    n_points = int(pt_params.get("USED") or _unpack_u16(raw, 2, proc))
    analog_per_frame = _unpack_u16(raw, 4, proc)
    hdr_first = _unpack_u16(raw, 6, proc)
    hdr_last = _unpack_u16(raw, 8, proc)
    scale = float(pt_params.get("SCALE") if pt_params.get("SCALE") is not None else _unpack_float(raw, 12, proc))
    data_start_block = int(pt_params.get("DATA_START") or _unpack_u16(raw, 16, proc))
    fps = float(pt_params.get("RATE") or _unpack_float(raw, 20, proc) or 120.0)

    # Prefer TRIAL:ACTUAL_START_FIELD / ACTUAL_END_FIELD when present (handles > 65535 frames).
    tr_start = _u32_from_trial_words(tr_params.get("ACTUAL_START_FIELD"))
    tr_end = _u32_from_trial_words(tr_params.get("ACTUAL_END_FIELD"))
    start_frame = tr_start if (tr_start is not None and tr_start > 0) else hdr_first
    end_frame = tr_end if (tr_end is not None and tr_end >= start_frame) else hdr_last
    n_frames = max(0, end_frame - start_frame + 1)

    units_raw = str(pt_params.get("UNITS") or "mm").strip().lower()
    unit_to_m = _UNIT_SCALE.get(units_raw, 0.001)

    raw_labels = pt_params.get("LABELS")
    if isinstance(raw_labels, list):
        labels = [str(lb).strip() or f"Marker_{i}" for i, lb in enumerate(raw_labels[:n_points])]
    elif isinstance(raw_labels, str) and raw_labels:
        labels = [raw_labels]
    else:
        labels = []
    while len(labels) < n_points:
        labels.append(f"Marker_{len(labels)}")

    is_float = scale < 0.0
    pos = (max(2, data_start_block) - 1) * 512
    points = np.full((n_frames, n_points, 3), np.nan, dtype=np.float64)
    valid = np.zeros((n_frames, n_points), dtype=bool)
    residuals = np.full((n_frames, n_points), -1.0, dtype=np.float64)

    point_stride = n_points * (16 if is_float else 8)
    analog_stride = analog_per_frame * (4 if is_float else 2)
    frame_stride = point_stride + analog_stride

    for fi in range(n_frames):
        if pos + point_stride > len(raw):
            points = points[:fi]
            valid = valid[:fi]
            residuals = residuals[:fi]
            break
        cur = pos
        if is_float:
            # Negative POINT:SCALE means float storage -> do NOT multiply coordinates by scale!
            for mi in range(n_points):
                x = _unpack_float(raw, cur, proc)
                y = _unpack_float(raw, cur + 4, proc)
                z = _unpack_float(raw, cur + 8, proc)
                w4 = _unpack_float(raw, cur + 12, proc)
                cur += 16
                if w4 >= 0.0 and np.isfinite(x) and np.isfinite(y) and np.isfinite(z):
                    points[fi, mi] = (x * unit_to_m, y * unit_to_m, z * unit_to_m)
                    valid[fi, mi] = True
                    residuals[fi, mi] = w4 * abs(scale) * unit_to_m
        else:
            abs_scale = abs(scale) if scale != 0.0 else 1.0
            for mi in range(n_points):
                xi = _unpack_i16(raw, cur, proc)
                yi = _unpack_i16(raw, cur + 2, proc)
                zi = _unpack_i16(raw, cur + 4, proc)
                w4 = _unpack_i16(raw, cur + 6, proc)
                cur += 8
                if w4 >= 0:
                    points[fi, mi] = (xi * abs_scale * unit_to_m, yi * abs_scale * unit_to_m, zi * abs_scale * unit_to_m)
                    valid[fi, mi] = True
                    residuals[fi, mi] = (w4 & 0xFF) * abs_scale * unit_to_m
        pos += frame_stride

    return C3DTrial(
        labels=labels,
        points=points,
        valid=valid,
        residuals=residuals,
        fps=fps,
        start_frame=start_frame,
        end_frame=start_frame + len(points) - 1 if len(points) else start_frame,
        processor=proc,
        units=units_raw,
        params=params,
    )


def _pack_float(val: float, proc: int) -> bytes:
    if proc == PROC_DEC:
        return float_to_dec_bytes(val)
    endian = ">" if proc == PROC_SGI else "<"
    return struct.pack(f"{endian}f", float(val))


def _pack_i16(val: int, proc: int) -> bytes:
    endian = ">" if proc == PROC_SGI else "<"
    return struct.pack(f"{endian}h", int(val))


def _pack_u16(val: int, proc: int) -> bytes:
    endian = ">" if proc == PROC_SGI else "<"
    return struct.pack(f"{endian}H", int(val) & 0xFFFF)


def write_c3d(
    filepath: str | Path,
    labels: list[str],
    points_m: np.ndarray,
    *,
    valid: np.ndarray | None = None,
    fps: float = 120.0,
    processor: int = PROC_INTEL,
    units: str = "mm",
    use_float: bool = True,
    start_frame: int = 1,
) -> Path:
    """Write a compliant C3D file in Intel (84), DEC (85), or SGI (86) format (used for export & tests)."""
    pts = np.asarray(points_m, dtype=np.float64)
    if pts.ndim != 3 or pts.shape[2] != 3:
        raise ValueError("points_m must have shape (F, M, 3)")
    n_frames, n_points, _ = pts.shape
    val_mask = np.all(np.isfinite(pts), axis=2) if valid is None else np.asarray(valid, dtype=bool)
    unit_scale = _UNIT_SCALE.get(units.lower(), 0.001)
    inv_unit = 1.0 / unit_scale
    scale = -0.1 if use_float else 0.1
    end_frame = start_frame + max(0, n_frames - 1)

    # Build parameter section (block 2..N)
    pbuf = bytearray(b"\x01\x50\x00" + bytes((processor,)))

    def _add_group(gid: int, name: str):
        nb = name.encode("ascii")
        # header: -len, -gid, name, next_offset (2), desc_len (1)=0 -> offset = 3
        pbuf.extend(struct.pack("<bb", len(nb), -gid))
        pbuf.extend(nb)
        pbuf.extend(_pack_i16(3, processor))
        pbuf.append(0)

    def _add_param(gid: int, name: str, dtype: int, dims: list[int], payload: bytes):
        nb = name.encode("ascii")
        # offset from offset field to next record = 2 + 2 + len(dims) + len(payload) + 1
        off = 2 + 2 + len(dims) + len(payload) + 1
        pbuf.extend(struct.pack("<bb", len(nb), gid))
        pbuf.extend(nb)
        pbuf.extend(_pack_i16(off, processor))
        pbuf.extend(struct.pack("<bB", dtype, len(dims)))
        pbuf.extend(bytes(dims))
        pbuf.extend(payload)
        pbuf.append(0)

    _add_group(1, "POINT")
    _add_param(1, "USED", 2, [], _pack_i16(n_points, processor))
    _add_param(1, "FRAMES", 2, [], _pack_i16(min(32767, n_frames), processor))
    _add_param(1, "SCALE", 4, [], _pack_float(scale, processor))
    _add_param(1, "RATE", 4, [], _pack_float(fps, processor))
    u_bytes = units.ljust(4)[:4].encode("ascii")
    _add_param(1, "UNITS", -1, [4], u_bytes)
    lb_width = max(4, min(32, max((len(s) for s in labels), default=4)))
    lb_payload = b"".join(str(lb).ljust(lb_width)[:lb_width].encode("ascii", errors="replace") for lb in labels)
    _add_param(1, "LABELS", -1, [lb_width, n_points], lb_payload)

    # Reserve DATA_START placeholder — patch after measuring param blocks
    _add_group(2, "TRIAL")
    s_lo, s_hi = start_frame & 0xFFFF, (start_frame >> 16) & 0xFFFF
    e_lo, e_hi = end_frame & 0xFFFF, (end_frame >> 16) & 0xFFFF
    _add_param(2, "ACTUAL_START_FIELD", 2, [2], _pack_u16(s_lo, processor) + _pack_u16(s_hi, processor))
    _add_param(2, "ACTUAL_END_FIELD", 2, [2], _pack_u16(e_lo, processor) + _pack_u16(e_hi, processor))

    # Exact appended size: DATA_START param (2 hdr + 10 name + 2 off + 2 type/ndims + 2 i16 + 1 desc = 19) + 2 NUL = 21 bytes
    n_param_blocks = max(1, (len(pbuf) + 21 + 511) // 512)
    data_start_block = 2 + n_param_blocks
    _add_param(1, "DATA_START", 2, [], _pack_i16(data_start_block, processor))
    pbuf.extend(b"\x00\x00")
    actual_blocks = max(1, (len(pbuf) + 511) // 512)
    if actual_blocks != n_param_blocks:
        raise RuntimeError(f"C3D parameter block count mismatch: expected {n_param_blocks}, got {actual_blocks}")
    pbuf[2] = n_param_blocks & 0xFF
    pbuf.extend(b"\x00" * (n_param_blocks * 512 - len(pbuf)))

    # Header block (512 bytes)
    hdr = bytearray(512)
    hdr[0] = 2
    hdr[1] = 0x50
    hdr[2:4] = _pack_u16(n_points, processor)
    hdr[4:6] = _pack_u16(0, processor)
    hdr[6:8] = _pack_u16(min(65535, start_frame), processor)
    hdr[8:10] = _pack_u16(min(65535, end_frame), processor)
    hdr[10:12] = _pack_u16(10, processor)
    hdr[12:16] = _pack_float(scale, processor)
    hdr[16:18] = _pack_u16(data_start_block, processor)
    hdr[18:20] = _pack_u16(0, processor)
    hdr[20:24] = _pack_float(fps, processor)

    # Point data section
    dbuf = bytearray()
    for fi in range(n_frames):
        for mi in range(n_points):
            ok = bool(val_mask[fi, mi]) and bool(np.all(np.isfinite(pts[fi, mi])))
            if use_float:
                if ok:
                    x, y, z = pts[fi, mi] * inv_unit
                    dbuf.extend(_pack_float(x, processor))
                    dbuf.extend(_pack_float(y, processor))
                    dbuf.extend(_pack_float(z, processor))
                    dbuf.extend(_pack_float(0.0, processor))
                else:
                    dbuf.extend(_pack_float(0.0, processor) * 3)
                    dbuf.extend(_pack_float(-1.0, processor))
            else:
                if ok:
                    inv_s = inv_unit / abs(scale)
                    x, y, z = np.clip(np.round(pts[fi, mi] * inv_s), -32767, 32767)
                    dbuf.extend(_pack_i16(int(x), processor))
                    dbuf.extend(_pack_i16(int(y), processor))
                    dbuf.extend(_pack_i16(int(z), processor))
                    dbuf.extend(_pack_i16(0, processor))
                else:
                    dbuf.extend(_pack_i16(0, processor) * 3)
                    dbuf.extend(_pack_i16(-1, processor))

    out = Path(filepath)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(bytes(hdr) + bytes(pbuf) + bytes(dbuf))
    return out
