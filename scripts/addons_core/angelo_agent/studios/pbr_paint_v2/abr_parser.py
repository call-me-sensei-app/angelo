# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clean-room Photoshop .abr (v1/v2/v6/v10) binary brush decoder (NO_NUMPY_OK).

Pure Python standard library (zero bpy / numpy dependencies). All binary reads go through a
single bounded ``_Reader`` with strict memory, dimension, count, and wall-time limits.
"""

from array import array
from dataclasses import dataclass, field
import hashlib
import struct
import time

from .abr_desc import map_desc_presets, read_descriptor
from .abr_io import (  # noqa: F401  re-exported public API
    BrushImportError,
    MAX_FILE_BYTES,
    MAX_FOLDER_DEPTH,
    MAX_FOLDER_FILES,
    MAX_IMAGE_DIM,
    MAX_IMPORT_WALL_SECONDS,
    MAX_TOTAL_IMPORT_BYTES,
    MAX_ZIP_MEMBERS,
    MAX_ZIP_RATIO,
    SUPPORTED_BRUSH_EXTS,
    SUPPORTED_IMAGE_EXTS,
    check_safe_name,
    inspect_image_file_header,
    inspect_image_header,
    read_bounded_file,
    read_zip_brush_pack,
    sanitize_label,
    scan_brush_directory,
)

MAX_TIP_DIM = 5000
MAX_TIP_BYTES = 50 * 1024 * 1024
MAX_TOTAL_PIXEL_BYTES = 512 * 1024 * 1024
MAX_TIPS = 1024
MAX_WALL_SECONDS = 10.0


@dataclass
class ParsedTip:
    tip_id: str
    uuid: str
    name: str
    width: int
    height: int
    pixels_u16: array  # unsigned short ('H'), length width * height, 0..65535 coverage (row 0 = top)
    spacing: float = 0.25
    analytic: bool = False
    hardness: float = 0.55
    diameter: float = 64.0
    angle: float = 0.0
    roundness: float = 1.0
    border_warning: bool = False


@dataclass
class ParsedAbrResult:
    version: int
    subversion: int = 0
    tips: list = field(default_factory=list)
    presets: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    unsupported_features: list = field(default_factory=list)


class _Reader:
    """Strictly bounded big-endian binary reader over bytes/memoryview."""

    __slots__ = ("_buf", "_pos", "_end")

    def __init__(self, data, start=0, end=None):
        self._buf = memoryview(data)
        self._pos = int(start)
        self._end = len(self._buf) if end is None else min(len(self._buf), int(end))

    @property
    def pos(self):
        return self._pos

    @property
    def remaining(self):
        return self._end - self._pos

    def seek(self, pos):
        if pos < 0 or pos > self._end:
            raise BrushImportError("Seek outside .abr bounds")
        self._pos = pos

    def skip(self, n):
        if n < 0 or self._pos + n > self._end:
            raise BrushImportError("Unexpected EOF while skipping .abr data")
        self._pos += n

    def read(self, n):
        if n < 0 or self._pos + n > self._end:
            raise BrushImportError("Unexpected EOF while reading .abr data")
        out = self._buf[self._pos:self._pos + n].tobytes()
        self._pos += n
        return out

    def peek(self, n):
        if n < 0 or self._pos + n > self._end:
            return b""
        return self._buf[self._pos:self._pos + n].tobytes()

    def sub(self, n):
        if n < 0 or self._pos + n > self._end:
            raise BrushImportError("Section length exceeds .abr file bounds")
        child = _Reader(self._buf, self._pos, self._pos + n)
        self._pos += n
        return child

    def u8(self):
        return self.read(1)[0]

    def u16(self):
        return struct.unpack(">H", self.read(2))[0]

    def i16(self):
        return struct.unpack(">h", self.read(2))[0]

    def u32(self):
        return struct.unpack(">I", self.read(4))[0]

    def i32(self):
        return struct.unpack(">i", self.read(4))[0]

    def i64(self):
        return struct.unpack(">q", self.read(8))[0]

    def f64(self):
        return struct.unpack(">d", self.read(8))[0]


def tip_content_hash(width, height, pixels_u16):
    """Return canonical ``tip:<16-hex>`` content ID (endian-normalized LE u16)."""
    arr = pixels_u16
    if arr.itemsize != 2:
        raise BrushImportError("Expected uint16 tip array")
    raw = arr.tobytes()
    if struct.unpack("=H", b"\x01\x00")[0] != 1:
        swapped = array("H", arr)
        swapped.byteswap()
        raw = swapped.tobytes()
    h = hashlib.sha256()
    h.update(struct.pack("<II", int(width), int(height)))
    h.update(raw)
    return f"tip:{h.hexdigest()[:16]}"


def _check_border_warning(width, height, pixels_u16):
    if width < 2 or height < 2:
        return False
    thresh = int(0.05 * 65535)
    for x in range(width):
        if pixels_u16[x] > thresh or pixels_u16[(height - 1) * width + x] > thresh:
            return True
    for y in range(height):
        if pixels_u16[y * width] > thresh or pixels_u16[y * width + (width - 1)] > thresh:
            return True
    return False


def _decode_packbits_row(r, expected_bytes):
    out = bytearray()
    while len(out) < expected_bytes:
        if r.remaining <= 0:
            raise BrushImportError("Truncated PackBits RLE row")
        n = r.u8()
        if n <= 127:
            cnt = n + 1
            if len(out) + cnt > expected_bytes:
                raise BrushImportError("PackBits literal run overflows row")
            out.extend(r.read(cnt))
        elif n >= 129:
            cnt = 257 - n
            if len(out) + cnt > expected_bytes:
                raise BrushImportError("PackBits repeat run overflows row")
            out.extend(bytes([r.u8()]) * cnt)
    return bytes(out)


def _decode_plane_to_u16(r, width, height, depth, compression, budget):
    if width <= 0 or height <= 0 or width > MAX_TIP_DIM or height > MAX_TIP_DIM:
        raise BrushImportError(f"Tip dimensions {width}x{height} out of bounds (max {MAX_TIP_DIM})")
    if depth not in (8, 16):
        raise BrushImportError(f"Unsupported .abr bit depth {depth}")
    bpc = 1 if depth == 8 else 2
    row_bytes = width * bpc
    plane_bytes = height * row_bytes
    if plane_bytes > MAX_TIP_BYTES:
        raise BrushImportError(f"Tip exceeds {MAX_TIP_BYTES // (1024 * 1024)} MiB per-tip cap")
    if budget[0] + width * height * 2 > MAX_TOTAL_PIXEL_BYTES:
        raise BrushImportError("Cumulative brush pixel memory limit exceeded")
    if compression == 0:
        raw = r.read(plane_bytes)
    elif compression == 1:
        row_lens = [r.u16() for _ in range(height)]
        rows = []
        for rl in row_lens:
            sub = r.sub(rl)
            rows.append(_decode_packbits_row(sub, row_bytes))
        raw = b"".join(rows)
    else:
        raise BrushImportError(f"Unsupported .abr compression flag {compression}")
    if depth == 8:
        arr = array("H", (b * 257 for b in raw))
    else:
        arr = array("H")
        arr.frombytes(raw)
        if struct.unpack("=H", b"\x01\x00")[0] == 1:
            arr.byteswap()
    budget[0] += len(arr) * 2
    return arr


def _make_analytic_tip(name, diameter, hardness, spacing, angle, roundness, idx):
    return ParsedTip(
        tip_id=f"computed:{idx}", uuid="", name=sanitize_label(name, f"Round {idx + 1}"),
        width=0, height=0, pixels_u16=array("H"), spacing=max(0.01, min(10.0, spacing)),
        analytic=True, hardness=max(0.0, min(1.0, hardness)),
        diameter=max(1.0, min(5000.0, diameter)), angle=angle, roundness=max(0.01, min(1.0, roundness)),
    )


def _parse_v12(r, version, res, t0):
    count = r.u16()
    if count > MAX_TIPS:
        raise BrushImportError(f".abr v{version} count {count} exceeds limit {MAX_TIPS}")
    budget = [0]
    for idx in range(count):
        if time.monotonic() - t0 > MAX_WALL_SECONDS:
            raise BrushImportError(".abr decode wall-time limit exceeded")
        if r.remaining < 6:
            res.warnings.append(f".abr v{version} ended after {idx}/{count} brushes")
            break
        btype = r.u16()
        bsize = r.u32()
        if bsize > r.remaining:
            res.warnings.append(f".abr v{version} brush {idx} truncated; kept {len(res.tips)} decoded tip(s)")
            break
        sec = r.sub(bsize)
        if btype == 1:
            if sec.remaining < 14:
                continue
            sec.skip(4)
            spacing = max(1, sec.u16()) / 100.0
            name = f"Computed {idx + 1}"
            if version == 2 and sec.remaining >= 4:
                nlen = sec.u32()
                if nlen <= 2048 and sec.remaining >= nlen * 2:
                    name = sec.read(nlen * 2).decode("utf-16-be", errors="replace").rstrip("\x00") or name
            if sec.remaining < 8:
                continue
            diam = float(sec.u16())
            rnd = max(1, min(100, sec.u16())) / 100.0
            ang = float(sec.i16())
            hrd = max(0, min(100, sec.u16())) / 100.0
            res.tips.append(_make_analytic_tip(name, diam, hrd, spacing, ang, rnd, idx))
        elif btype == 2:
            if sec.remaining < 10:
                continue
            sec.skip(4)
            spacing = max(1, sec.u16()) / 100.0
            name = f"Brush {idx + 1}"
            if version == 2 and sec.remaining >= 4:
                nlen = sec.u32()
                if nlen <= 2048 and sec.remaining >= nlen * 2:
                    name = sec.read(nlen * 2).decode("utf-16-be", errors="replace").rstrip("\x00") or name
            if sec.remaining < 27:
                continue
            _antialias = sec.u8()
            bt, bl, bb, br = sec.i16(), sec.i16(), sec.i16(), sec.i16()
            top, left, bottom, right = sec.i32(), sec.i32(), sec.i32(), sec.i32()
            depth = sec.u16()
            comp = sec.u8()
            w, h = right - left, bottom - top
            if (br - bl, bb - bt) != (w, h) and (br - bl) > 0 and (bb - bt) > 0:
                res.warnings.append(f".abr v{version} brush {idx} 16/32-bit bounds mismatch; skipped")
                continue
            try:
                u16 = _decode_plane_to_u16(sec, w, h, depth, comp, budget)
            except BrushImportError as exc:
                res.warnings.append(f".abr v{version} brush {idx}: {exc}")
                continue
            tid = tip_content_hash(w, h, u16)
            res.tips.append(ParsedTip(
                tip_id=tid, uuid="", name=sanitize_label(name, f"Brush {idx + 1}"),
                width=w, height=h, pixels_u16=u16, spacing=spacing,
                border_warning=_check_border_warning(w, h, u16),
            ))


def _probe_samp_header(sec, subv):
    candidates = [264, 301, 10, 47, 37] if subv == 2 else [10, 47, 37, 264]
    for extra in candidates:
        if sec.remaining < extra + 19:
            continue
        p = sec.pos + extra
        sub = _Reader(sec._buf, p, sec._end)
        top, left, bottom, right = sub.i32(), sub.i32(), sub.i32(), sub.i32()
        depth = sub.u16()
        comp = sub.u8()
        w, h = right - left, bottom - top
        if not (1 <= w <= MAX_TIP_DIM and 1 <= h <= MAX_TIP_DIM and depth in (8, 16) and comp in (0, 1)):
            continue
        bpc = 1 if depth == 8 else 2
        if comp == 0 and sub.remaining >= w * h * bpc:
            return extra, w, h, depth, comp
        if comp == 1 and sub.remaining >= h * 2:
            r2 = _Reader(sub._buf, sub.pos, sub._end)
            rsum = sum(r2.u16() for _ in range(h))
            if 0 < rsum <= r2.remaining:
                return extra, w, h, depth, comp
    return None


def _parse_samp(sec, subv, res, t0):
    budget = [0]
    idx = 0
    while sec.remaining >= 4:
        if time.monotonic() - t0 > MAX_WALL_SECONDS:
            raise BrushImportError(".abr samp decode wall-time limit exceeded")
        if len(res.tips) >= MAX_TIPS:
            res.warnings.append(f"Reached max {MAX_TIPS} tips per .abr; remaining skipped")
            break
        blen = sec.u32()
        if blen == 0 or blen > sec.remaining:
            res.warnings.append(f"Truncated samp entry {idx}; preserved {len(res.tips)} tip(s)")
            break
        aligned = (blen + 3) & ~3
        entry = sec.sub(blen)
        pad = aligned - blen
        if pad and sec.remaining >= pad:
            sec.skip(pad)
        if entry.remaining < 1:
            continue
        ulen = entry.u8()
        uuid = entry.read(ulen).decode("ascii", errors="replace").rstrip("\x00") if entry.remaining >= ulen else ""
        probed = _probe_samp_header(entry, subv)
        if probed is None:
            res.warnings.append(f"Skipped unrecognized .abr v6.{subv} brush entry {idx}")
            idx += 1
            continue
        extra, w, h, depth, comp = probed
        entry.skip(extra + 19)
        try:
            u16 = _decode_plane_to_u16(entry, w, h, depth, comp, budget)
        except BrushImportError as exc:
            res.warnings.append(f"Skipped brush entry {idx}: {exc}")
            idx += 1
            continue
        tid = tip_content_hash(w, h, u16)
        res.tips.append(ParsedTip(
            tip_id=tid, uuid=uuid, name=f"Brush {idx + 1}",
            width=w, height=h, pixels_u16=u16,
            border_warning=_check_border_warning(w, h, u16),
        ))
        idx += 1


def parse_abr_bytes(data):
    """Parse Photoshop .abr bytes (v1/v2/v6/v10) safely with bounded memory and time."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise BrushImportError("Expected bytes buffer for .abr")
    if len(data) < 4:
        raise BrushImportError("File too small to be an .abr brush pack")
    if len(data) > MAX_FILE_BYTES:
        raise BrushImportError(f".abr file exceeds {MAX_FILE_BYTES // (1024 * 1024)} MiB limit")
    t0 = time.monotonic()
    r = _Reader(data)
    ver = r.u16()
    res = ParsedAbrResult(version=ver)
    if ver in (1, 2):
        _parse_v12(r, ver, res, t0)
        for tip in res.tips:
            res.presets.append({
                "name": tip.name,
                "brush": {"tip": {"id": tip.tip_id, "spacing": tip.spacing,
                                  "roundness": tip.roundness, "angle": tip.angle}},
                "hardness": tip.hardness,
            })
        return res
    if ver not in (6, 10):
        raise BrushImportError(f"Unsupported .abr version {ver}")
    res.subversion = r.u16()
    if res.subversion not in (1, 2):
        raise BrushImportError(f"Unsupported .abr subversion {res.subversion}")
    desc_bufs = []
    while r.remaining >= 12:
        start_pos = r.pos
        sig = r.read(4)
        if sig != b"8BIM":
            # Non-cumulative 1/2/3-byte alignment resync probe
            found = False
            for pad in (1, 2, 3):
                if start_pos + pad + 12 <= r._end:
                    r.seek(start_pos + pad)
                    if r.peek(4) == b"8BIM":
                        r.skip(4)
                        found = True
                        break
            if not found:
                res.warnings.append(f"Stopped at non-8BIM trailer offset {start_pos}")
                break
        key = r.read(4).decode("ascii", errors="replace")
        slen = r.u32()
        if slen > r.remaining:
            res.warnings.append(f"Truncated 8BIM section {key!r} (need {slen}, have {r.remaining}); kept decoded tips")
            break
        sec = r.sub(slen)
        if key == "samp":
            _parse_samp(sec, res.subversion, res, t0)
        elif key == "desc":
            desc_bufs.append(sec)
        elif key == "patt":
            if "texture_pattern" not in res.unsupported_features:
                res.unsupported_features.append("texture_pattern")
                res.warnings.append(".abr contains embedded Photoshop patterns (patt); pattern textures are not yet mapped")
    uuid_map = {t.uuid: t for t in res.tips if t.uuid}
    for dsec in desc_bufs:
        try:
            if dsec.remaining >= 4:
                dver = dsec.u32()
                if dver != 16:
                    res.warnings.append(f"Unexpected desc version {dver}; skipped brush dynamics")
                    continue
                root = read_descriptor(dsec, 0)
                map_desc_presets(root, uuid_map, res)
        except BrushImportError as exc:
            res.warnings.append(f"Skipped desc dynamics ({exc}); imported {len(res.tips)} tip(s) directly")
    if not res.presets and res.tips:
        for tip in res.tips:
            res.presets.append({
                "name": tip.name,
                "brush": {"tip": {"id": tip.tip_id, "spacing": tip.spacing}},
                "hardness": tip.hardness,
            })
    return res
