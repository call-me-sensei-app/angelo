# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform video & image frame decoder for Motion Video Reference Deck.

Prefers native GIL-free ``_bpy._angelo_movie`` (wrapping Blender's bundled ``MOV_open_file`` /
``MOV_decode_frame`` on macOS, Windows, and Linux) and falls back cleanly to a private temporary
``bpy.data.images`` decode (removed immediately after reading pixels) for static images or builds
without ``_angelo_movie``.
"""

from array import array
import os
from pathlib import Path
import stat
import time

from ...v300_path_guard import _check_no_symlinks, current_server_scope, require_read_path
from . import deck_doc as dd

MAX_PROBE_DIM = 4096
_VALIDATION_CACHE = {}  # (raw_path, blend_dir) -> (expires_at, stat_sig, checked, media_kind, fmt_tag)
_VALIDATION_TTL_SECS = 5.0
_VALIDATION_CACHE_MAX = 256


def native_movie_module():
    """Return ``_bpy._angelo_movie`` when compiled into this Angelo build, else ``None``."""
    try:
        import _bpy
        return getattr(_bpy, "_angelo_movie", None)
    except Exception:
        return None


def _fit_dims(w, h, max_w, max_h):
    tw = max(1, min(MAX_PROBE_DIM, int(w)))
    th = max(1, min(MAX_PROBE_DIM, int(h)))
    lim_w = min(MAX_PROBE_DIM, int(max_w)) if (max_w and max_w > 0) else MAX_PROBE_DIM
    lim_h = min(MAX_PROBE_DIM, int(max_h)) if (max_h and max_h > 0) else MAX_PROBE_DIM
    if tw > lim_w or th > lim_h:
        s = min(lim_w / float(tw), lim_h / float(th))
        tw = max(1, int(round(tw * s)))
        th = max(1, int(round(th * s)))
    return tw, th


def validate_media_path(raw_path, *, blend_dir=""):
    """Resolve stored path, enforce ``require_read_path(forbid_symlinks=True)`` & magic-byte sniffer."""
    resolved_str = dd.resolve_stored_path(raw_path, blend_dir=blend_dir)
    checked = require_read_path(resolved_str, forbid_symlinks=True)
    if not checked.is_file():
        raise FileNotFoundError(f"Reference media file not found: {checked}")
    media_kind, fmt_tag = dd.sniff_media_signature(checked)
    return checked, media_kind, fmt_tag


def validate_media_path_cached(raw_path, *, blend_dir=""):
    """Main-thread cached validation (deny-read, no-UNC, ancestor no-symlink/junction, scope-keyed) for 30Hz draws."""
    resolved_str = dd.resolve_stored_path(raw_path, blend_dir=blend_dir)
    if not resolved_str:
        raise ValueError("Empty reference media path")
    scope = current_server_scope()
    if scope is not None:
        job_dir = scope[0]
        p = Path(resolved_str)
        raw_norm = Path(os.path.abspath(str(p if p.is_absolute() else (job_dir / p))))
    else:
        raw_norm = Path(os.path.abspath(os.path.expanduser(resolved_str)))
    # Check target AND every ancestor directory for symlinks/Windows junctions before consulting cache.
    _check_no_symlinks(raw_norm)
    st = os.lstat(raw_norm)
    if stat.S_ISLNK(st.st_mode):
        return validate_media_path(raw_path, blend_dir=blend_dir)
    sig = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
    scope_key = (str(scope[0]), tuple(str(r) for r in scope[1])) if scope is not None else None
    ck = (str(raw_path), str(blend_dir), scope_key)
    now = time.monotonic()
    hit = _VALIDATION_CACHE.get(ck)
    if hit is not None and hit[0] > now and hit[1] == sig:
        return hit[2], hit[3], hit[4]
    checked, media_kind, fmt_tag = validate_media_path(raw_path, blend_dir=blend_dir)
    if len(_VALIDATION_CACHE) >= _VALIDATION_CACHE_MAX:
        _VALIDATION_CACHE.clear()
    _VALIDATION_CACHE[ck] = (now + _VALIDATION_TTL_SECS, sig, checked, media_kind, fmt_tag)
    return checked, media_kind, fmt_tag


def clear_validation_cache():
    _VALIDATION_CACHE.clear()


def probe_media_file(raw_path, *, blend_dir=""):
    """Validate and probe a video/image file returning metadata without polluting ``bpy.data.images``."""
    checked, media_kind, fmt_tag = validate_media_path(raw_path, blend_dir=blend_dir)
    path_str = str(checked)
    if media_kind == "VIDEO":
        native = native_movie_module()
        if native is not None:
            info = native.open(path_str)
            try:
                return {
                    "filepath": path_str,
                    "media_kind": "VIDEO",
                    "format": fmt_tag,
                    "width": int(info["width"]),
                    "height": int(info["height"]),
                    "fps": round(float(info["fps"]), 4),
                    "frame_count": max(1, int(info["frame_count"])),
                    "decoder": "native_movie",
                }
            finally:
                native.close(info["handle"])

    # Static image or fallback movie probe via temporary private bpy.data.images datablock.
    import bpy
    img = bpy.data.images.load(path_str, check_existing=False)
    try:
        if media_kind == "VIDEO":
            img.source = "MOVIE"
        w = int(img.size[0])
        h = int(img.size[1])
        dur = max(1, int(getattr(img, "frame_duration", 1) or 1)) if media_kind == "VIDEO" else 1
        return {
            "filepath": path_str,
            "media_kind": media_kind,
            "format": fmt_tag,
            "width": max(1, w),
            "height": max(1, h),
            "fps": 24.0,
            "frame_count": dur,
            "decoder": "image_fallback",
        }
    finally:
        if img.name in bpy.data.images:
            bpy.data.images.remove(img, do_unlink=True)


def decode_frame_rgba_float(raw_path, frame_index=0, *, max_w=512, max_h=512, blend_dir="", native_handle=None):
    """Decode one frame to ``(width, height, array('f') RGBA [0..1])`` safely (headless + GUI)."""
    checked, media_kind, _fmt = validate_media_path(raw_path, blend_dir=blend_dir)
    path_str = str(checked)

    if media_kind == "VIDEO":
        native = native_movie_module()
        if native is not None:
            owned = False
            handle = native_handle
            if handle is None:
                info = native.open(path_str)
                handle = info["handle"]
                owned = True
            try:
                w, h, raw_bytes = native.decode(handle, int(frame_index), int(max_w or 0), int(max_h or 0))
                floats = array("f")
                floats.frombytes(raw_bytes)
                return int(w), int(h), floats
            finally:
                if owned:
                    native.close(handle)
        elif int(frame_index) > 0:
            raise RuntimeError(
                "Native _bpy._angelo_movie decoder is required to seek video beyond frame 0; "
                "rebuild Angelo with FFmpeg enabled."
            )

    # Headless / static-image / fallback movie path on a private temporary Image (immediately removed).
    import bpy
    img = bpy.data.images.load(path_str, check_existing=False)
    try:
        try:
            img.colorspace_settings.name = "Non-Color"
        except Exception:
            pass
        if media_kind == "VIDEO":
            img.source = "MOVIE"
        w0, h0 = int(img.size[0]), int(img.size[1])
        if w0 <= 0 or h0 <= 0:
            raise RuntimeError(f"Decoded empty picture for {Path(path_str).name}")
        tw, th = _fit_dims(w0, h0, max_w, max_h)
        if media_kind == "VIDEO":
            try:
                img.scale(tw, th, frame=max(1, int(frame_index) + 1))
            except TypeError:
                if tw != w0 or th != h0:
                    img.scale(tw, th)
        elif tw != w0 or th != h0:
            img.scale(tw, th)
        w, h = int(img.size[0]), int(img.size[1])
        floats = array("f", [0.0]) * (w * h * 4)
        img.pixels.foreach_get(floats)
        return w, h, floats
    finally:
        if img.name in bpy.data.images:
            bpy.data.images.remove(img, do_unlink=True)


def check_media_status(raw_path, *, blend_dir=""):
    """Return ``'OK'`` or ``'MISSING'``/``'INVALID'`` without throwing."""
    try:
        resolved = dd.resolve_stored_path(raw_path, blend_dir=blend_dir)
        if not resolved or not os.path.isfile(resolved):
            return "MISSING"
        validate_media_path(raw_path, blend_dir=blend_dir)
        return "OK"
    except FileNotFoundError:
        return "MISSING"
    except Exception:
        return "INVALID"
