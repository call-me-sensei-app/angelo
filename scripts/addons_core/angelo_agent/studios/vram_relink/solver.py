# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python header-only image dimension reader, Cycles/EEVEE VRAM estimator & cross-OS path resolver (NO_NUMPY_OK)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import platform
import re
import struct
import unicodedata

from .._shared.fingerprint import assert_within_root, validate_safe_rel_path

_UDIM_RE = re.compile(r"(<UDIM>|<UVTILE>)", re.IGNORECASE)


def memory_pool_label() -> str:
    """Honest cross-platform label: Apple Silicon reports unified working set, discrete GPUs report VRAM."""
    if platform.system() == "Darwin" and platform.machine().lower() in {"arm64", "aarch64"}:
        return "unified_working_set_mb"
    return "vram_mb"


def read_image_header_bytes(raw_bytes: bytes) -> dict | None:
    """Read ``(width, height, channels, bit_depth, is_float)`` from in-memory image header bytes without pixel decode."""
    import io

    if not raw_bytes or len(raw_bytes) < 16:
        return None
    f = io.BytesIO(raw_bytes)
    head = f.read(64)
    # PNG
    if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
        w, h, bd, ct = struct.unpack(">IIBB", head[16:26])
        ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ct, 4)
        return {"width": w, "height": h, "channels": ch, "bit_depth": bd, "is_float": False, "format": "PNG"}
    # WebP (VP8 / VP8L / VP8X)
    if len(head) >= 30 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        chunk = head[12:16]
        if chunk == b"VP8X":
            w = 1 + int.from_bytes(head[24:27], "little")
            h = 1 + int.from_bytes(head[27:30], "little")
            return {"width": w, "height": h, "channels": 4, "bit_depth": 8, "is_float": False, "format": "WEBP"}
        if chunk == b"VP8L" and len(head) >= 25 and head[20] == 0x2F:
            bits = struct.unpack_from("<I", head, 21)[0]
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
            return {"width": w, "height": h, "channels": 4, "bit_depth": 8, "is_float": False, "format": "WEBP"}
        if chunk == b"VP8 " and len(head) >= 30 and head[23:26] == b"\x9d\x01\x2a":
            w, h = struct.unpack_from("<HH", head, 26)
            return {"width": w & 0x3FFF, "height": h & 0x3FFF, "channels": 3, "bit_depth": 8, "is_float": False, "format": "WEBP"}
    # BMP
    if head[:2] == b"BM" and len(head) >= 30:
        w, h = struct.unpack("<ii", head[18:26])
        bpp = struct.unpack("<H", head[28:30])[0]
        return {"width": abs(w), "height": abs(h), "channels": max(1, bpp // 8), "bit_depth": 8, "is_float": False, "format": "BMP"}
    # Radiance HDR
    if head.startswith((b"#?RADIANCE", b"#?RGBE")):
        m = re.search(rb"-Y\s+(\d+)\s+\+X\s+(\d+)", raw_bytes[:2048])
        if m:
            return {"width": int(m.group(2)), "height": int(m.group(1)), "channels": 3, "bit_depth": 32, "is_float": True, "format": "HDR"}
    # OpenEXR (magic 0x01312f76) — scan up to 64 KiB for large multi-layer headers
    if head[:4] == b"\x76\x2f\x31\x01":
        buf = raw_bytes[:65536]
        idx = buf.find(b"dataWindow\x00box2i\x00")
        if idx != -1 and idx + 17 + 20 <= len(buf):
            sz = struct.unpack_from("<i", buf, idx + 17)[0]
            if sz == 16:
                x0, y0, x1, y1 = struct.unpack_from("<iiii", buf, idx + 21)
                return {"width": max(1, x1 - x0 + 1), "height": max(1, y1 - y0 + 1), "channels": 4, "bit_depth": 16, "is_float": True, "format": "EXR"}
    # JPEG (bounded scan of SOF0..SOF15 markers)
    if head[:2] == b"\xff\xd8":
        f.seek(2)
        bytes_scanned = 0
        for _ in range(256):
            if bytes_scanned > 65536:
                break
            b = f.read(1)
            bytes_scanned += 1
            while b and b != b"\xff" and bytes_scanned <= 65536:
                b = f.read(1)
                bytes_scanned += 1
            if not b or b != b"\xff":
                break
            m = f.read(1)
            bytes_scanned += 1
            while m == b"\xff" and bytes_scanned <= 65536:
                m = f.read(1)
                bytes_scanned += 1
            if not m or m == b"\xff":
                break
            code = m[0]
            if code in (0xD8, 0xD9, 0x01) or (0xD0 <= code <= 0xD7):
                continue
            seg_len_b = f.read(2)
            if len(seg_len_b) < 2:
                break
            seg_len = struct.unpack(">H", seg_len_b)[0]
            if code in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                sof = f.read(6)
                if len(sof) >= 6:
                    prec, h, w, ch = struct.unpack(">BHHB", sof)
                    return {"width": w, "height": h, "channels": ch, "bit_depth": prec, "is_float": False, "format": "JPEG"}
                break
            f.seek(max(0, seg_len - 2), os.SEEK_CUR)
    # TIFF (II* / MM*)
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        endian = "<" if head[:2] == b"II" else ">"
        ifd_off = struct.unpack(endian + "I", head[4:8])[0]
        if ifd_off + 2 <= len(raw_bytes):
            f.seek(ifd_off)
            cnt_b = f.read(2)
            if len(cnt_b) == 2:
                cnt = struct.unpack(endian + "H", cnt_b)[0]
                w = h = 0
                ch, bd = 4, 8
                for _ in range(min(cnt, 64)):
                    ent = f.read(12)
                    if len(ent) < 12:
                        break
                    tag, typ, count_n, val = struct.unpack(endian + "HHII", ent)
                    v16 = struct.unpack(endian + "H", ent[8:10])[0] if typ == 3 else val
                    if tag == 256:
                        w = v16
                    elif tag == 257:
                        h = v16
                    elif tag == 258:
                        if typ == 3 and count_n > 2 and val + 2 <= len(raw_bytes):
                            cur_pos = f.tell()
                            f.seek(val)
                            b2 = f.read(2)
                            f.seek(cur_pos)
                            bd = struct.unpack(endian + "H", b2)[0] if len(b2) == 2 else 8
                        else:
                            bd = v16
                    elif tag == 277:
                        ch = v16
                if w > 0 and h > 0:
                    return {"width": w, "height": h, "channels": ch, "bit_depth": bd, "is_float": bd >= 32, "format": "TIFF"}
    return None


def read_image_header_info(filepath: str | Path) -> dict | None:
    """Read ``(width, height, channels, bit_depth, is_float)`` from PNG/JPEG/WebP/EXR/TIFF/BMP/HDR headers without loading pixels."""
    p = Path(filepath)
    if not p.is_file():
        return None
    try:
        with p.open("rb") as f:
            raw = f.read(65536)
        hdr = read_image_header_bytes(raw)
        if hdr is not None:
            return hdr
        # TIFF IFD can occasionally reside past 64 KiB (at end of file); fall back to seeking file directly
        if len(raw) >= 8 and raw[:4] in (b"II*\x00", b"MM\x00*"):
            endian = "<" if raw[:2] == b"II" else ">"
            ifd_off = struct.unpack(endian + "I", raw[4:8])[0]
            with p.open("rb") as f:
                f.seek(ifd_off)
                cnt_b = f.read(2)
                if len(cnt_b) == 2:
                    cnt = struct.unpack(endian + "H", cnt_b)[0]
                    w = h = 0
                    ch, bd = 4, 8
                    for _ in range(min(cnt, 64)):
                        ent = f.read(12)
                        if len(ent) < 12:
                            break
                        tag, typ, count_n, val = struct.unpack(endian + "HHII", ent)
                        v16 = struct.unpack(endian + "H", ent[8:10])[0] if typ == 3 else val
                        if tag == 256:
                            w = v16
                        elif tag == 257:
                            h = v16
                        elif tag == 258:
                            if typ == 3 and count_n > 2:
                                cur_pos = f.tell()
                                f.seek(val)
                                b2 = f.read(2)
                                f.seek(cur_pos)
                                bd = struct.unpack(endian + "H", b2)[0] if len(b2) == 2 else 8
                            else:
                                bd = v16
                        elif tag == 277:
                            ch = v16
                    if w > 0 and h > 0:
                        return {"width": w, "height": h, "channels": ch, "bit_depth": bd, "is_float": bd >= 32, "format": "TIFF"}
    except OSError:
        return None
    return None


def estimate_image_vram_mb(
    width: int,
    height: int,
    *,
    channels: int = 4,
    bit_depth: int = 8,
    is_float: bool = False,
    colorspace: str = "sRGB",
    engine: str = "CYCLES",
) -> float:
    """Explicit Cycles / EEVEE GPU texture memory model (``estimate_v1``)."""
    w, h = max(0, int(width)), max(0, int(height))
    if w == 0 or h == 0:
        return 0.0
    eng = str(engine or "CYCLES").upper()
    cs = str(colorspace or "sRGB").lower()
    ch = max(1, min(4, int(channels)))
    bd = max(8, int(bit_depth))

    # Cycles pads 3-channel textures to 4 channels, keeps 1-channel single, and promotes non-sRGB/non-data 8-bit to float
    eff_ch = 1 if ch == 1 else 4
    if is_float or bd >= 32:
        bpc = 4
    elif bd == 16:
        bpc = 2
    else:
        is_basic_cs = cs in {"srgb", "non-color", "raw", "linear", "linear rec.709", ""}
        bpc = 1 if is_basic_cs else 4

    raw_bytes = float(w * h * eff_ch * bpc)
    # EEVEE allocates full mipmap chains (+33.3%), Cycles uses no mipmaps
    if eng == "EEVEE":
        raw_bytes *= 4.0 / 3.0
    return round(raw_bytes / (1024.0 * 1024.0), 4)


def estimate_mesh_vram_mb(verts: int, tris: int, *, subsurf_level: int = 0) -> float:
    """Estimate Cycles/EEVEE BVH + vertex/normal/UV/index buffer footprint with evaluated Subsurf multiplier."""
    mult = 4 ** max(0, min(6, int(subsurf_level)))
    eff_v = int(verts) * mult
    eff_t = int(tris) * mult
    # ~48 bytes/vert (pos, normal, UV, attr) + ~96 bytes/tri (indices + BVH nodes)
    total_bytes = eff_v * 48.0 + eff_t * 96.0
    return round(total_bytes / (1024.0 * 1024.0), 4)


def normalize_cross_os_path(raw_path: str) -> str:
    """Normalize slashes and Unicode NFC for consistent macOS/Windows/Linux filename matching."""
    return unicodedata.normalize("NFC", str(raw_path or "").replace("\\", "/").strip())


def file_sha256(path: str | Path, *, max_bytes: int | None = None) -> str:
    """Compute exact full-file SHA-256 in 1 MiB streaming chunks (matches standard sha256sum)."""
    p = Path(path)
    h = hashlib.sha256()
    read_total = 0
    with p.open("rb") as f:
        while True:
            to_read = 1024 * 1024 if max_bytes is None else min(1024 * 1024, max_bytes - read_total)
            if to_read <= 0:
                break
            chunk = f.read(to_read)
            if not chunk:
                break
            h.update(chunk)
            read_total += len(chunk)
    return h.hexdigest()


_SKIP_DIRS = frozenset({".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache"})


def build_relink_index(search_roots, *, max_files: int = 100000):
    """Index candidate files across ``search_roots`` by NFC casefolded basename (forbidding root-escaping symlinks)."""
    index: dict[str, list[Path]] = {}
    seen_files = 0
    for root in search_roots or ():
        r = Path(root)
        if not r.is_dir():
            continue
        real_root = Path(os.path.realpath(str(r)))
        for dirpath, dirnames, filenames in os.walk(str(real_root), followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
            for fn in sorted(filenames):
                if seen_files >= max_files:
                    return index
                fp = Path(dirpath) / fn
                if fp.is_symlink():
                    try:
                        assert_within_root(real_root, fp)
                    except ValueError:
                        continue
                key = unicodedata.normalize("NFC", fn).casefold()
                index.setdefault(key, []).append(fp)
                seen_files += 1
    return index


def safe_bundle_target(bundle_root: Path, category: str, src_path: Path, seen_casefold: set[str]) -> Path:
    """Choose a collision-free, cross-OS-safe relative destination inside ``bundle_root``."""
    base = unicodedata.normalize("NFC", src_path.name)
    rel = validate_safe_rel_path(f"{category}/{base}")
    cf = rel.casefold()
    if cf in seen_casefold:
        tag = hashlib.sha256(str(src_path).encode("utf-8")).hexdigest()[:8]
        rel = validate_safe_rel_path(f"{category}/{tag}/{base}")
        cf = rel.casefold()
    seen_casefold.add(cf)
    dest = bundle_root / rel
    assert_within_root(bundle_root, dest)
    return dest


__all__ = (
    "build_relink_index",
    "estimate_image_vram_mb",
    "estimate_mesh_vram_mb",
    "file_sha256",
    "memory_pool_label",
    "normalize_cross_os_path",
    "read_image_header_info",
    "safe_bundle_target",
)
