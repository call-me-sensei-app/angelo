# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Safe filesystem, image-header, and in-memory zip helpers for brush importing (NO_NUMPY_OK)."""

import io
import os
from pathlib import Path
import struct
import time
import zipfile

MAX_FILE_BYTES = 256 * 1024 * 1024
MAX_TOTAL_IMPORT_BYTES = 256 * 1024 * 1024
MAX_IMPORT_WALL_SECONDS = 30.0
MAX_IMAGE_DIM = 8192
MAX_FOLDER_DEPTH = 2
MAX_FOLDER_FILES = 512
MAX_ZIP_MEMBERS = 512
MAX_ZIP_RATIO = 100.0
ZIP_RATIO_MIN_BYTES = 64 * 1024

SUPPORTED_IMAGE_EXTS = frozenset({".png", ".tif", ".tiff", ".exr"})
SUPPORTED_BRUSH_EXTS = frozenset({".abr", ".png", ".tif", ".tiff", ".exr"})

_BIDI_RANGE = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))
_WIN_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
)


class BrushImportError(ValueError):
    """Typed error for invalid, hostile, or unsupported brush files."""


def sanitize_label(text, fallback="Brush"):
    """Strip control/bidi characters, collapse whitespace, and cap length at 64 chars."""
    if not isinstance(text, str):
        return fallback
    cleaned = []
    for ch in text:
        code = ord(ch)
        if code < 32 or code == 127 or code in _BIDI_RANGE:
            continue
        cleaned.append(ch)
    out = " ".join("".join(cleaned).split()).strip()
    return out[:64] if out else fallback


def check_safe_name(name):
    """Validate a filename or relative path against traversal, ADS, NUL, and Windows reserved device names."""
    if not name or "\x00" in name:
        raise BrushImportError(f"Unsafe brush entry name: {name!r}")
    for seg in str(name).replace("\\", "/").split("/"):
        if not seg or ":" in seg or seg in (".", ".."):
            raise BrushImportError(f"Unsafe brush entry name: {name!r}")
        base = seg.split(".", 1)[0].rstrip(" .").upper()
        if base in _WIN_RESERVED:
            raise BrushImportError(f"Reserved device filename refused: {name!r}")


def _inspect_tiff_ifd(endian, read_at, total_len, ifd_offset):
    if ifd_offset < 8 or ifd_offset + 2 > total_len:
        raise BrushImportError("Truncated TIFF IFD")
    n_tags = struct.unpack(endian + "H", read_at(ifd_offset, 2))[0]
    w = h = 0
    for i in range(min(n_tags, 128)):
        off = ifd_offset + 2 + i * 12
        if off + 12 > total_len:
            break
        entry = read_at(off, 12)
        if len(entry) < 12:
            break
        tag, typ, _cnt = struct.unpack_from(endian + "HHI", entry, 0)
        val = struct.unpack_from(endian + ("H" if typ == 3 else "I"), entry, 8)[0]
        if tag == 256:
            w = val
        elif tag == 257:
            h = val
    return w, h


def _inspect_exr_header(buf):
    pos = 8
    n = len(buf)
    w = h = 0
    while pos < n - 4 and buf[pos] != 0:
        nul1 = buf.find(b"\x00", pos)
        if nul1 < 0:
            break
        aname = buf[pos:nul1]
        nul2 = buf.find(b"\x00", nul1 + 1)
        if nul2 < 0 or nul2 + 5 > n:
            break
        asz = struct.unpack_from("<I", buf, nul2 + 1)[0]
        val_pos = nul2 + 5
        if val_pos + asz > n:
            break
        if aname == b"dataWindow" and asz == 16:
            x0, y0, x1, y1 = struct.unpack_from("<iiii", buf, val_pos)
            w, h = x1 - x0 + 1, y1 - y0 + 1
            break
        pos = val_pos + asz
    return w, h


def inspect_image_header(data):
    """Inspect magic bytes & dimensions of PNG/TIFF/EXR from an in-memory buffer without decoding pixels."""
    if len(data) < 24:
        raise BrushImportError("Image header too short")
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        w, h = struct.unpack_from(">II", data, 16)
        fmt = "PNG"
    elif data[:4] in (b"II*\x00", b"MM\x00*"):
        endian = "<" if data[:2] == b"II" else ">"
        ifd = struct.unpack_from(endian + "I", data, 4)[0]
        w, h = _inspect_tiff_ifd(endian, lambda off, sz: data[off:off + sz], len(data), ifd)
        fmt = "TIFF"
    elif data[:4] == b"v/1\x01":
        w, h = _inspect_exr_header(data)
        fmt = "EXR"
    else:
        raise BrushImportError("Unsupported image format (expected PNG, TIFF, or EXR)")
    if w < 1 or h < 1 or w > MAX_IMAGE_DIM or h > MAX_IMAGE_DIM:
        raise BrushImportError(f"{fmt} dimensions {w}x{h} exceed safe limit ({MAX_IMAGE_DIM}x{MAX_IMAGE_DIM})")
    return fmt, int(w), int(h)


def inspect_image_file_header(path):
    """Inspect PNG/TIFF/EXR header directly from a seekable file handle (handles EOF TIFF IFDs safely)."""
    p = Path(path)
    if p.is_symlink():
        raise BrushImportError(f"Symlink brush file refused: {p.name}")
    try:
        st = p.stat()
    except OSError as exc:
        raise BrushImportError(f"Cannot access image file: {exc}") from exc
    if st.st_size > MAX_FILE_BYTES:
        raise BrushImportError(f"Image file exceeds {MAX_FILE_BYTES // (1024 * 1024)} MiB limit")
    if st.st_size < 24:
        raise BrushImportError("Image header too short")
    try:
        with open(p, "rb") as fh:
            head = fh.read(min(st.st_size, 65536))
            if head[:4] in (b"II*\x00", b"MM\x00*"):
                endian = "<" if head[:2] == b"II" else ">"
                ifd = struct.unpack_from(endian + "I", head, 4)[0]

                def _read_at(off, sz):
                    fh.seek(off)
                    return fh.read(sz)

                w, h = _inspect_tiff_ifd(endian, _read_at, st.st_size, ifd)
                if w < 1 or h < 1 or w > MAX_IMAGE_DIM or h > MAX_IMAGE_DIM:
                    raise BrushImportError(f"TIFF dimensions {w}x{h} exceed safe limit ({MAX_IMAGE_DIM}x{MAX_IMAGE_DIM})")
                return "TIFF", int(w), int(h)
            return inspect_image_header(head)
    except BrushImportError:
        raise
    except OSError as exc:
        raise BrushImportError(f"Cannot read image header: {exc}") from exc


def read_bounded_file(path, max_bytes=MAX_FILE_BYTES):
    """Safely read a regular, non-symlink file up to ``max_bytes``."""
    p = Path(path)
    if p.is_symlink():
        raise BrushImportError(f"Symlink file refused: {p.name}")
    try:
        st = p.stat()
    except OSError as exc:
        raise BrushImportError(f"Cannot stat file: {exc}") from exc
    if st.st_size > max_bytes:
        raise BrushImportError(f"File exceeds {max_bytes // (1024 * 1024)} MiB limit")
    try:
        with open(p, "rb") as fh:
            data = fh.read(max_bytes + 1)
    except OSError as exc:
        raise BrushImportError(f"Cannot read file: {exc}") from exc
    if len(data) > max_bytes:
        raise BrushImportError(f"File exceeds {max_bytes // (1024 * 1024)} MiB limit")
    return data


def scan_brush_directory(root_path):
    """Safely enumerate .abr and image brush files inside ``root_path`` (no symlinks, depth<=2, bounded bytes/time)."""
    p_in = Path(str(root_path))
    if p_in.is_symlink():
        raise BrushImportError("Symlink brush directory refused")
    root = Path(os.path.realpath(str(p_in)))
    if not root.is_dir():
        raise BrushImportError("Brush folder does not exist")
    found = []
    total_bytes = 0
    t0 = time.monotonic()
    root_parts = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        if time.monotonic() - t0 > MAX_IMPORT_WALL_SECONDS:
            break
        cur = Path(dirpath)
        depth = len(cur.parts) - root_parts
        if depth >= MAX_FOLDER_DEPTH:
            dirnames[:] = []
        else:
            safe_dirs = []
            for d in sorted(dirnames):
                if d.startswith(".") or d == "__MACOSX" or (cur / d).is_symlink():
                    continue
                try:
                    check_safe_name(d)
                except BrushImportError:
                    continue
                safe_dirs.append(d)
            dirnames[:] = safe_dirs
        for fn in sorted(filenames):
            if len(found) >= MAX_FOLDER_FILES or time.monotonic() - t0 > MAX_IMPORT_WALL_SECONDS:
                return found
            if fn.startswith("._"):
                continue
            p = cur / fn
            if p.is_symlink():
                continue
            if p.suffix.lower() not in SUPPORTED_BRUSH_EXTS:
                continue
            try:
                check_safe_name(fn)
                st = p.stat()
            except (BrushImportError, OSError):
                continue
            if st.st_size <= 0 or st.st_size > MAX_FILE_BYTES:
                continue
            if total_bytes + st.st_size > MAX_TOTAL_IMPORT_BYTES:
                break
            rp = Path(os.path.realpath(str(p)))
            try:
                rp.relative_to(root)
            except ValueError:
                continue
            total_bytes += st.st_size
            found.append(rp)
    return found


def read_zip_brush_pack(zip_bytes):
    """Safely extract in-memory .abr and image members from a zip pack (skips __MACOSX, guards ratio/traversal)."""
    if isinstance(zip_bytes, (str, Path)):
        zip_bytes = read_bounded_file(zip_bytes)
    if len(zip_bytes) > MAX_FILE_BYTES:
        raise BrushImportError("Zip brush pack exceeds 256 MiB limit")
    out = []
    total_uncomp = 0
    t0 = time.monotonic()
    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise BrushImportError(f"Invalid zip brush pack: {exc}") from exc
    with zf_ctx as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_MEMBERS:
            raise BrushImportError(f"Zip exceeds {MAX_ZIP_MEMBERS} member limit")
        for info in infos:
            if time.monotonic() - t0 > MAX_IMPORT_WALL_SECONDS:
                raise BrushImportError("Zip brush pack extraction timed out")
            if info.is_dir():
                continue
            nm = info.filename.replace("\\", "/")
            if nm.startswith("/") or ".." in nm.split("/"):
                raise BrushImportError(f"Zip path traversal refused: {info.filename!r}")
            parts = [seg for seg in nm.split("/") if seg]
            if not parts:
                continue
            if parts[0] == "__MACOSX" or parts[-1].startswith("._"):
                continue
            if Path(parts[-1]).suffix.lower() not in SUPPORTED_BRUSH_EXTS:
                continue
            for seg in parts:
                check_safe_name(seg)
            if info.flag_bits & 0x1:
                raise BrushImportError(f"Encrypted zip brush entry refused: {nm!r}")
            comp = max(1, int(info.compress_size))
            if info.file_size > MAX_FILE_BYTES:
                raise BrushImportError(f"Zip member exceeds size limit: {nm!r}")
            if info.file_size > ZIP_RATIO_MIN_BYTES and (info.file_size / comp) > MAX_ZIP_RATIO:
                raise BrushImportError(f"Zip compression ratio exceeded for {nm!r}")
            chunks = []
            member_read = 0
            try:
                with zf.open(info, "r") as fh:
                    while True:
                        blk = fh.read(65536)
                        if not blk:
                            break
                        member_read += len(blk)
                        total_uncomp += len(blk)
                        if member_read > MAX_FILE_BYTES or total_uncomp > MAX_FILE_BYTES:
                            raise BrushImportError("Zip uncompressed bytes exceed safe limit")
                        if member_read > ZIP_RATIO_MIN_BYTES and (member_read / comp) > MAX_ZIP_RATIO:
                            raise BrushImportError(f"Zip compression ratio bomb refused: {nm!r}")
                        chunks.append(blk)
            except BrushImportError:
                raise
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError) as exc:
                raise BrushImportError(f"Cannot decompress zip entry {nm!r}: {exc}") from exc
            out.append((nm, b"".join(chunks)))
    return out
