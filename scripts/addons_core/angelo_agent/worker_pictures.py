# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The pictures a worker's view or thumbnail draws, carried back to Angelo as PNG bytes (moved out of ``worker_host``).

``pictures_in`` finds the generated pictures a result names; ``carry`` puts each one's bytes in the result and removes
the worker's file, refusing, with nothing kept, when they would not fit in one answer (``worker_channel``).
"""

import base64
import os
from pathlib import Path
import uuid

_JPEG_MIN_SOURCE_BYTES = 32 * 1024
_JPEG_DEFAULT_QUALITY = 85
_JPEG_MAX_VIEW_SIDE = 1024


def encode_jpeg_bytes(image_path, *, max_side=None, quality=_JPEG_DEFAULT_QUALITY):
    """Transcode ``image_path`` to compact sRGB JPEG bytes using Blender's native C++ image encoder (macOS/Win/Linux).

    Uses ``Image.save(quality=...)`` (never ``save_render``) to preserve exact sRGB pixels with zero double view-transform.
    Returns ``(jpeg_bytes, width, height)`` or ``(None, None, None)`` if ``bpy`` is absent or encoding fails.
    """
    try:
        import bpy
    except Exception:  # noqa: BLE001
        return None, None, None
    src = Path(image_path)
    if not src.is_file():
        return None, None, None
    tmp_jpg = src.parent / f".angelo_j_{uuid.uuid4().hex[:10]}.jpg"
    img = None
    try:
        img = bpy.data.images.load(str(src), check_existing=False)
        w, h = int(img.size[0]), int(img.size[1])
        if w <= 0 or h <= 0:
            return None, None, None
        if max_side and max(w, h) > int(max_side):
            scale = float(max_side) / float(max(w, h))
            w = max(1, int(round(w * scale)))
            h = max(1, int(round(h * scale)))
            img.scale(w, h)
        img.filepath_raw = str(tmp_jpg)
        img.file_format = "JPEG"
        try:
            img.save(quality=int(quality))
        except TypeError:
            img.save()
        if not tmp_jpg.is_file():
            return None, None, None
        data = tmp_jpg.read_bytes()
        if len(data) >= 3 and data[:3] == b"\xff\xd8\xff":
            return data, w, h
        return None, None, None
    except Exception:  # noqa: BLE001
        return None, None, None
    finally:
        if img is not None:
            try:
                bpy.data.images.remove(img)
            except Exception:  # noqa: BLE001
                pass
        try:
            if tmp_jpg.exists():
                tmp_jpg.unlink()
        except OSError:
            pass


def carry(result, store, *, prefer_jpeg=False, jpeg_quality=_JPEG_DEFAULT_QUALITY):
    """Carry view pictures back from the worker (PNG for ``remote_executor``; compact JPEG q85 when ``prefer_jpeg``)."""
    from .worker_channel import RESPONSE_LIMIT
    pictures = list(pictures_in(result))
    encoded = []
    for reference in pictures:
        path = reference["path"]
        raw = None
        mime = "image/png"
        lossless_only = str(reference.get("shading") or "").upper() in ("SILHOUETTE", "DEPTH")
        if prefer_jpeg and not lossless_only and os.path.getsize(path) > _JPEG_MIN_SOURCE_BYTES:
            jpg_bytes, _w, _h = encode_jpeg_bytes(path, max_side=_JPEG_MAX_VIEW_SIDE, quality=jpeg_quality)
            if jpg_bytes is not None and len(jpg_bytes) < os.path.getsize(path):
                raw, mime = jpg_bytes, "image/jpeg"
        if raw is None:
            with open(path, "rb") as stream:
                raw = stream.read()
        encoded.append((reference, raw, mime))
    total_bytes = sum(len(raw) for _, raw, _ in encoded)
    if total_bytes * 4 // 3 > RESPONSE_LIMIT * 3 // 4:
        for reference in pictures:
            store.discard_observation(reference)
        from .worker_host import _refused
        raise _refused("These pictures are too large to bring back from a worker (%.1f MiB); ask for fewer views or a "
                       "smaller resolution" % (total_bytes / 1048576))
    for reference, raw, mime in encoded:
        b64 = base64.b64encode(raw).decode("ascii")
        if mime == "image/jpeg":
            reference["image_b64"] = b64
            reference["mime_type"] = "image/jpeg"
        else:
            reference["png_b64"] = b64
        store.discard_observation(reference)


def pictures_in(value):
    """The generated pictures a view result names (``ReferenceStore.new_observation`` records)."""
    if isinstance(value, dict):
        if value.get("kind") == "image" and isinstance(value.get("path"), str) and value["path"].endswith(".png"):
            yield value
            return
        for item in value.values():
            yield from pictures_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from pictures_in(item)
