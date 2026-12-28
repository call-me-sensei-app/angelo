# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Safe image header inspection, pixel-cap guards, and linear/non-color PNG/EXR I/O (NO_NUMPY_OK header check)."""

from __future__ import annotations

import math
import os
from pathlib import Path
import struct
import tempfile

MAX_IMAGE_PIXELS = 67_108_864  # 8192 x 8192 hard safety cap
MAX_IMAGE_FILE_BYTES = 128 * 1024 * 1024  # 128 MB
MAX_EXR_HEADER_SCAN = 65_536  # 64 KB header scan cap


def probe_image_header(path):
    """Parse ``(width, height, fmt)`` from PNG/JPEG/BMP/EXR/TGA header bytes without calling ``bpy.data.images.load``."""
    p = Path(path)
    if not p.is_file() or p.is_symlink():
        raise ValueError(f"Image path must be a regular non-symlink file: {p}")
    size = p.stat().st_size
    if size <= 0 or size > MAX_IMAGE_FILE_BYTES:
        raise ValueError(f"Image file size {size} B outside allowed range (1..{MAX_IMAGE_FILE_BYTES} B)")
    with p.open("rb") as fh:
        head = fh.read(64)
        # PNG: 8-byte sig + 4-byte length + 'IHDR' + width(4) + height(4)
        if len(head) >= 24 and head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
            w, h = struct.unpack(">II", head[16:24])
            return _check_dims(w, h, "PNG")
        # BMP
        if len(head) >= 26 and head[:2] == b"BM":
            w, h = struct.unpack("<ii", head[18:26])
            return _check_dims(abs(w), abs(h), "BMP")
        # OpenEXR magic 0x76 0x2f 0x31 0x01 — fail closed if dataWindow missing within 64 KB
        if len(head) >= 8 and head[:4] == b"\x76\x2f\x31\x01":
            fh.seek(8)
            raw = fh.read(MAX_EXR_HEADER_SCAN)
            idx = raw.find(b"dataWindow\x00box2i\x00")
            if idx >= 0 and idx + 17 + 4 + 16 <= len(raw):
                x0, y0, x1, y1 = struct.unpack("<iiii", raw[idx + 21:idx + 37])
                return _check_dims(x1 - x0 + 1, y1 - y0 + 1, "EXR")
            raise ValueError(f"OpenEXR header missing dataWindow within {MAX_EXR_HEADER_SCAN} B: {p.name}")
        # JPEG SOF scan
        if len(head) >= 4 and head[:2] == b"\xff\xd8":
            fh.seek(2)
            while True:
                marker_b = fh.read(2)
                if len(marker_b) < 2:
                    break
                while marker_b[0] != 0xFF:
                    marker_b = marker_b[1:] + fh.read(1)
                    if len(marker_b) < 2:
                        break
                if len(marker_b) < 2:
                    break
                m = marker_b[1]
                while m == 0xFF:
                    nb = fh.read(1)
                    if not nb:
                        break
                    m = nb[0]
                if m in (0xD8, 0xD9, 0x01) or (0xD0 <= m <= 0xD7):
                    continue
                lb = fh.read(2)
                if len(lb) < 2:
                    break
                seg_len = struct.unpack(">H", lb)[0]
                if seg_len < 2:
                    break
                if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    sof = fh.read(5)
                    if len(sof) == 5:
                        h, w = struct.unpack(">HH", sof[1:5])
                        return _check_dims(w, h, "JPEG")
                    break
                fh.seek(seg_len - 2, 1)
        # TGA (18-byte header when extension is .tga and valid image_type & pixel depth)
        if p.suffix.lower() == ".tga" and len(head) >= 18 and head[2] in (1, 2, 3, 9, 10, 11) and head[16] in (8, 15, 16, 24, 32):
            w, h = struct.unpack("<HH", head[12:16])
            return _check_dims(w, h, "TGA")
    raise ValueError(f"Unsupported or unrecognized image header: {p.name}")


def _check_dims(w, h, fmt):
    if w <= 0 or h <= 0 or w * h > MAX_IMAGE_PIXELS:
        raise ValueError(f"{fmt} dimensions {w}x{h} exceed safety cap ({MAX_IMAGE_PIXELS} pixels)")
    return int(w), int(h), fmt


def save_rgba_float(path, rgba_hwc, *, colorspace="Non-Color", use_exr=False, overwrite=False):
    """Save a float32 ``(H, W, 4)`` array directly via ``bpy.data.images`` atomically (no symlink write-through)."""
    import bpy
    import numpy as np

    out_p = Path(path)
    if out_p.is_symlink():
        raise ValueError(f"Refusing to write through symlink: {out_p}")
    if out_p.exists() and not overwrite:
        raise FileExistsError(f"Refusing to overwrite existing file without overwrite=True: {out_p}")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    arr = np.ascontiguousarray(rgba_hwc, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] != 4:
        raise ValueError(f"Expected (H, W, 4) RGBA array, got {arr.shape}")
    h, w = int(arr.shape[0]), int(arr.shape[1])
    if w * h > MAX_IMAGE_PIXELS:
        raise ValueError(f"Output image {w}x{h} exceeds safety cap")
    ext = ".exr" if use_exr else ".png"
    fd, tmp_name = tempfile.mkstemp(prefix=".angelo_img_", suffix=ext, dir=str(out_p.parent))
    os.close(fd)
    tmp_p = Path(tmp_name)
    img = bpy.data.images.new(name=f"_angelo_io_{out_p.stem}", width=w, height=h, alpha=True, float_buffer=bool(use_exr))
    try:
        img.colorspace_settings.name = colorspace
        if hasattr(img, "alpha_mode"):
            img.alpha_mode = "CHANNEL_PACKED" if colorspace == "Non-Color" else "STRAIGHT"
        img.pixels.foreach_set(arr.ravel())
        img.filepath_raw = str(tmp_p)
        img.file_format = "OPEN_EXR" if use_exr else "PNG"
        img.save()
        if os.name != "nt":
            os.chmod(tmp_p, 0o644)
        os.replace(tmp_p, out_p)
    finally:
        bpy.data.images.remove(img)
        if tmp_p.exists():
            try:
                tmp_p.unlink()
            except OSError:
                pass
    return str(out_p)


def read_bpy_image_rgba(img, *, max_dim=2048, top_down=False):
    """Read a Blender ``Image`` into float32 ``(H, W, 4)``, scaling down large copies before allocation.

    By default ``top_down=False`` matches Blender's native bottom-up UV orientation (row 0 = bottom).
    Pass ``top_down=True`` for screen/image-space callers (e.g. sky relighting where row 0 = top).
    """
    import numpy as np

    w, h = int(img.size[0]), int(img.size[1])
    if w <= 0 or h <= 0:
        raise ValueError(f"Image '{img.name}' has invalid dimensions {w}x{h}")
    if w * h > MAX_IMAGE_PIXELS:
        raise ValueError(f"Image '{img.name}' ({w}x{h}) exceeds safety pixel cap")
    md = max(1, int(max_dim))
    src = img
    tmp_copy = None
    try:
        if max(w, h) > md and max(w, h) >= 2048 and hasattr(img, "copy"):
            try:
                import bpy
                tmp_copy = img.copy()
                scale = float(md) / float(max(w, h))
                nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
                tmp_copy.scale(nw, nh)
                src = tmp_copy
                w, h = int(src.size[0]), int(src.size[1])
            except Exception:
                src = img
        buf = np.empty(w * h * 4, dtype=np.float32)
        src.pixels.foreach_get(buf)
        arr = buf.reshape((h, w, 4))
        if max(w, h) > md:
            step = max(2, int(math.ceil(max(w, h) / float(md))))
            arr = np.ascontiguousarray(arr[::step, ::step, :])
        if top_down:
            arr = np.ascontiguousarray(arr[::-1, :, :])
        return arr
    finally:
        if tmp_copy is not None:
            try:
                import bpy
                bpy.data.images.remove(tmp_copy)
            except Exception:
                pass
