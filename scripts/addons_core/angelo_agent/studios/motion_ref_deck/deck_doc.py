# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Motion Reference Deck document schema, path portability & media magic-byte sniffer (NO_NUMPY_OK)."""

import copy
import json
import math
import os
from pathlib import Path
import re

SCENE_PROP = "angelo_motion_ref_deck_v1"
SCHEMA_VERSION = 1
MAX_BOARDS = 8
MAX_CLIPS = 36
MAX_JSON_BYTES = 512 * 1024
MAX_ANNOTATIONS_PER_CLIP = 256

SUPPORTED_VIDEO_EXTS = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".gif"})
SUPPORTED_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"})
SUPPORTED_MEDIA_EXTS = SUPPORTED_VIDEO_EXTS | SUPPORTED_IMAGE_EXTS

_ID_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def sniff_media_signature(filepath):
    """Inspect magic bytes so playlists/HTML/scripts cannot masquerade as video/image files.

    Returns ``(media_kind, format_tag)`` where ``media_kind`` is ``'VIDEO'`` or ``'IMAGE'``,
    or raises ``ValueError`` if unrecognized or unsafe.
    """
    p = Path(filepath)
    ext = p.suffix.lower()
    if ext not in SUPPORTED_MEDIA_EXTS:
        raise ValueError(f"Unsupported reference media extension {ext!r}")
    with open(p, "rb") as fh:
        head = fh.read(32)
    if len(head) < 4:
        raise ValueError("Media file is too small or truncated")

    # Reject text playlists / scripts outright even before format matching.
    if head.startswith((b"#EXTM3U", b"[playlist]", b"<!DOCTYPE", b"<html", b"<HTML", b"#!", b"<?xml")):
        raise ValueError("Refused playlist or markup file masquerading as reference media")

    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "IMAGE", "PNG"
    if head[:3] == b"\xff\xd8\xff":
        return "IMAGE", "JPEG"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "VIDEO", "GIF"
    if head[:2] == b"BM":
        return "IMAGE", "BMP"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "IMAGE", "TIFF"
    if len(head) >= 12 and head[:4] == b"RIFF":
        fourcc = head[8:12]
        if fourcc == b"WEBP":
            return "IMAGE", "WEBP"
        if fourcc == b"AVI ":
            return "VIDEO", "AVI"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "VIDEO", "EBML"  # MKV / WebM
    if len(head) >= 12 and head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot"):
        return "VIDEO", "ISOBMFF"  # MP4 / MOV / M4V
    raise ValueError(f"Unrecognized or invalid media file signature for {p.name!r}")


def _is_win_extended_local_drive(s):
    """Return True for valid local extended-length Windows paths like ``\\\\?\\C:\\...``."""
    return (
        len(s) >= 7
        and s[:4] == "\\\\?\\"
        and s[4].isascii() and s[4].isalpha()
        and s[5] == ":"
        and s[6] in ("\\", "/")
    )


def normalize_local_path(raw_path):
    """Strip extended-length local drive prefix ``\\\\?\\C:\\...`` -> ``C:\\...`` after rejecting UNC/device forms."""
    s = str(raw_path or "").strip()
    if is_unc_or_device_path(s):
        raise ValueError("UNC or device network paths are not allowed for reference media")
    if _is_win_extended_local_drive(s):
        return s[4:]
    return s


def is_unc_or_device_path(raw_path):
    """Return True for UNC, NT object-manager, or Win32 device paths (while allowing local ``\\\\?\\C:\\...``)."""
    s = str(raw_path or "").strip()
    if not s:
        return False
    if _is_win_extended_local_drive(s):
        return False
    if s.startswith(("\\??\\", "\\\\.\\", "//?/", "//./", "\\\\?\\", "\\\\")):
        return True
    # Windows drive-relative path (e.g. "C:foo.mp4" without leading separator after colon).
    if len(s) >= 2 and s[0].isascii() and s[0].isalpha() and s[1] == ":" and (len(s) == 2 or s[2] not in ("\\", "/")):
        return True
    return False


def store_portable_path(abs_path, blend_dir=""):
    """Store relative path when on same drive as ``blend_dir``, falling back safely to absolute (Windows-safe)."""
    raw = normalize_local_path(abs_path)
    if not raw or not blend_dir:
        return raw
    try:
        rel = os.path.relpath(raw, blend_dir)
        if not rel.startswith(".." + os.sep + ".." + os.sep + ".." + os.sep + ".."):
            return "//" + rel.replace("\\", "/")
    except ValueError:
        # Cross-drive path on Windows (e.g. C:\ vs D:\): fall back to absolute path.
        return raw
    return raw


def resolve_stored_path(stored_path, blend_dir=""):
    """Resolve ``//``-prefixed portable path against ``blend_dir`` WITHOUT resolving symlinks (rejects UNC)."""
    raw = str(stored_path or "").strip()
    if not raw:
        return ""
    if is_unc_or_device_path(raw):
        raise ValueError("UNC or device network paths are not allowed for reference media")
    if _is_win_extended_local_drive(raw):
        return raw[4:]
    if raw.startswith("//"):
        if not blend_dir:
            raise ValueError("Blend-relative '//' reference path requires a saved .blend file (UNC paths are refused)")
        rel = raw[2:]
        if not rel or rel.startswith(("/", "\\", "?", ".")) and (rel.startswith(("/", "\\")) or rel[:2] in ("?/", "./")):
            raise ValueError(f"Malformed or network reference path: {raw!r}")
        if len(rel) >= 2 and rel[1] == ":":
            raise ValueError(f"Malformed or network reference path: {raw!r}")
        return os.path.normpath(os.path.join(str(blend_dir), rel))
    return raw


def default_deck_doc():
    return {
        "schema_version": SCHEMA_VERSION,
        "active_board_id": "main",
        "overlay_rect": [0.58, 0.08, 0.40, 0.56],  # normalized (x, y, w, h) in 3D view
        "opacity": 0.92,
        "boards": [
            {
                "id": "main",
                "name": "Main",
                "grid_mode": "2X2",
                "tag_filter": "",
                "clips": [],
            }
        ],
    }


def _slug(raw, prefix="item"):
    s = _ID_RE.sub("_", str(raw or "").strip()).strip("_").lower()
    return s[:40] or prefix


def _unique_id(existing_ids, candidate, prefix):
    base = _slug(candidate, prefix=prefix)
    if base not in existing_ids:
        return base
    i = 2
    while f"{base}_{i}" in existing_ids:
        i += 1
    return f"{base}_{i}"


def _finite_float(val, default, *, lo=None, hi=None):
    try:
        v = float(default if val is None else val)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(v):
        return float(default)
    if lo is not None:
        v = max(float(lo), v)
    if hi is not None:
        v = min(float(hi), v)
    return v


_ANNOT_TOOLS = frozenset({"FREEHAND", "LINE", "ARROW", "ARC", "TRAJECTORY", "TEXT"})
MAX_HOLD_FRAMES = 500
MAX_ONION_FRAMES = 12
MIN_STROKE_WIDTH = 0.5
MAX_STROKE_WIDTH = 20.0
MAX_TEXT_ANNOT_CHARS = 48


def _sanitize_text_note(raw_text):
    """Strip control characters and bound frame-pinned beat notes cleanly."""
    cleaned = "".join(ch if ord(ch) >= 32 else " " for ch in str(raw_text or ""))
    return " ".join(cleaned.split())[:MAX_TEXT_ANNOT_CHARS]


def _sanitize_annotation(raw):
    if not isinstance(raw, dict):
        return None
    aid = str(raw.get("id") or "").strip()[:48]
    pts = raw.get("points")
    if not aid or not isinstance(pts, list):
        return None
    tool = str(raw.get("tool") or "FREEHAND").upper()
    if tool not in _ANNOT_TOOLS:
        tool = "FREEHAND"
    clean_pts = []
    for p in pts[:256]:
        if isinstance(p, (list, tuple)) and len(p) == 2:
            clean_pts.append([
                _finite_float(p[0], 0.5, lo=0.0, hi=1.0),
                _finite_float(p[1], 0.5, lo=0.0, hi=1.0),
            ])
    if not clean_pts:
        return None
    col = raw.get("color_rgba")
    if isinstance(col, (list, tuple)) and len(col) == 4:
        clean_col = [_finite_float(c, 1.0, lo=0.0, hi=1.0) for c in col]
    else:
        clean_col = [1.0, 0.85, 0.15, 1.0]
    rec = {
        "id": aid,
        "tool": tool,
        "frame": max(0, int(raw.get("frame") or 0)),
        "hold_frames": max(1, min(MAX_HOLD_FRAMES, int(raw.get("hold_frames") or 1))),
        "onion_before": max(0, min(MAX_ONION_FRAMES, int(raw.get("onion_before") or 0))),
        "onion_after": max(0, min(MAX_ONION_FRAMES, int(raw.get("onion_after") or 0))),
        "color_rgba": clean_col,
        "stroke_width": _finite_float(raw.get("stroke_width"), 2.5, lo=MIN_STROKE_WIDTH, hi=MAX_STROKE_WIDTH),
        "points": clean_pts,
    }
    if tool == "TEXT" or raw.get("text") is not None:
        rec["text"] = _sanitize_text_note(raw.get("text"))
    return rec


def _sanitize_clip(raw):
    if not isinstance(raw, dict):
        return None
    fp = str(raw.get("filepath") or "").strip()
    cid = str(raw.get("id") or "").strip()
    if not fp or not cid:
        return None
    pan = raw.get("pan_xy")
    if not (isinstance(pan, (list, tuple)) and len(pan) == 2):
        pan = [0.0, 0.0]
    annots = []
    for a in (raw.get("annotations") or ())[:MAX_ANNOTATIONS_PER_CLIP]:
        sa = _sanitize_annotation(a)
        if sa is not None:
            annots.append(sa)
    fps_v = _finite_float(raw.get("fps"), 24.0, lo=0.0, hi=1000.0)
    spd_v = _finite_float(raw.get("speed"), 1.0, lo=0.05, hi=4.0)
    zoom_v = _finite_float(raw.get("zoom"), 1.0, lo=0.25, hi=8.0)
    pan_xy = [
        _finite_float(pan[0], 0.0, lo=-4.0, hi=4.0),
        _finite_float(pan[1], 0.0, lo=-4.0, hi=4.0),
    ]
    in_f = max(0, int(raw.get("in_frame") or 0))
    out_f = int(raw["out_frame"]) if raw.get("out_frame") is not None else None
    if out_f is not None and out_f < in_f:
        out_f = in_f
    guide_mode = str(raw.get("guide_mode") or "NONE").upper()
    if guide_mode not in ("NONE", "THIRDS", "CENTER_CROSS", "DYNAMIC_SYMMETRY", "PLUMB_LINE"):
        guide_mode = "NONE"
    plumb_x = _finite_float(raw.get("plumb_x"), 0.5, lo=0.0, hi=1.0)
    return {
        "id": cid[:48],
        "label": str(raw.get("label") or cid)[:64],
        "filepath": fp,
        "media_kind": str(raw.get("media_kind") or "VIDEO").upper(),
        "format": str(raw.get("format") or "")[:16],
        "width": max(0, int(raw.get("width") or 0)),
        "height": max(0, int(raw.get("height") or 0)),
        "fps": fps_v if fps_v > 0.0 else 24.0,
        "frame_count": max(1, int(raw.get("frame_count") or 1)),
        "in_frame": in_f,
        "out_frame": out_f,
        "sync_frame": int(raw.get("sync_frame", 1)),
        "speed": spd_v,
        "sync_mode": str(raw.get("sync_mode") or "TIMELINE").upper(),
        "timing_mode": str(raw.get("timing_mode") or "REAL_TIME").upper(),
        "loop_mode": str(raw.get("loop_mode") or "LOOP").upper(),
        "flip_h": bool(raw.get("flip_h", False)),
        "flip_v": bool(raw.get("flip_v", False)),
        "grayscale": bool(raw.get("grayscale", False)),
        "guide_mode": guide_mode,
        "plumb_x": plumb_x,
        "zoom": zoom_v,
        "pan_xy": pan_xy,
        "tags": [str(t).strip()[:32] for t in (raw.get("tags") or ()) if str(t).strip()][:16],
        "annotations": annots,
    }


def load_deck_doc(raw_json):
    """Parse persisted deck JSON defensively with size cap & schema normalization."""
    if not raw_json:
        return default_deck_doc()
    if isinstance(raw_json, str) and len(raw_json.encode("utf-8")) > MAX_JSON_BYTES:
        return default_deck_doc()
    try:
        data = json.loads(raw_json) if isinstance(raw_json, str) else copy.deepcopy(raw_json)
    except Exception:
        return default_deck_doc()
    if not isinstance(data, dict) or not isinstance(data.get("boards"), list) or not data["boards"]:
        return default_deck_doc()
    clean_boards = []
    remaining_clips = MAX_CLIPS
    for b in data["boards"][:MAX_BOARDS]:
        if not isinstance(b, dict) or not b.get("id"):
            continue
        clips = []
        if isinstance(b.get("clips"), list) and remaining_clips > 0:
            for raw_c in b["clips"]:
                if remaining_clips <= 0:
                    break
                sc = _sanitize_clip(raw_c)
                if sc is not None:
                    clips.append(sc)
                    remaining_clips -= 1
        clean_boards.append({
            "id": str(b["id"])[:48],
            "name": str(b.get("name") or b["id"])[:64],
            "grid_mode": str(b.get("grid_mode") or "2X2").upper(),
            "tag_filter": str(b.get("tag_filter") or "")[:48],
            "clips": clips,
        })
    if not clean_boards:
        return default_deck_doc()
    rect = data.get("overlay_rect")
    if isinstance(rect, list) and len(rect) == 4:
        try:
            vals = [float(v) for v in rect]
            if all(math.isfinite(v) for v in vals):
                rw = max(0.10, min(1.0, vals[2]))
                rh = max(0.10, min(1.0, vals[3]))
                rx = max(0.0, min(1.0 - rw, vals[0]))
                ry = max(0.0, min(1.0 - rh, vals[1]))
                rect = [rx, ry, rw, rh]
            else:
                rect = [0.58, 0.08, 0.40, 0.56]
        except (TypeError, ValueError):
            rect = [0.58, 0.08, 0.40, 0.56]
    else:
        rect = [0.58, 0.08, 0.40, 0.56]
    opac = _finite_float(data.get("opacity"), 0.92, lo=0.1, hi=1.0)
    board_ids = [b["id"] for b in clean_boards]
    active_id = data.get("active_board_id")
    if active_id not in board_ids:
        active_id = board_ids[0]
    return {
        "schema_version": SCHEMA_VERSION,
        "active_board_id": active_id,
        "overlay_rect": rect,
        "opacity": opac,
        "boards": clean_boards,
    }


def dump_deck_doc(doc):
    """Serialize deck document enforcing the 512 KB storage ceiling."""
    encoded = json.dumps(doc, separators=(",", ":"), ensure_ascii=False)
    if len(encoded.encode("utf-8")) > MAX_JSON_BYTES:
        raise ValueError(f"Motion Reference Deck exceeds {MAX_JSON_BYTES // 1024} KB storage budget")
    return encoded


def total_clips(doc):
    return sum(len(b.get("clips") or ()) for b in doc.get("boards") or ())


def get_board(doc, board_id=None, *, strict=False):
    explicit = str(board_id or "").strip()
    bid = explicit or str(doc.get("active_board_id") or "")
    for b in doc.get("boards") or ():
        if b.get("id") == bid:
            return b
    if strict and explicit:
        return None
    return doc["boards"][0]


def get_clip(board, clip_id):
    cid = str(clip_id or "")
    for c in board.get("clips") or ():
        if c.get("id") == cid:
            return c
    return None


def filter_clips_by_tag(board, tag_filter=None):
    tf = str(board.get("tag_filter") if tag_filter is None else tag_filter).strip().lower()
    clips = list(board.get("clips") or ())
    if not tf:
        return clips
    return [c for c in clips if any(tf in str(t).lower() for t in (c.get("tags") or ()))]


def add_board(doc, name, *, grid_mode="2X2"):
    if len(doc["boards"]) >= MAX_BOARDS:
        raise ValueError(f"Board limit ({MAX_BOARDS}) reached")
    existing = {b["id"] for b in doc["boards"]}
    bid = _unique_id(existing, name or f"board_{len(existing) + 1}", "board")
    board = {
        "id": bid,
        "name": str(name or bid).strip()[:64] or bid,
        "grid_mode": str(grid_mode or "2X2").upper(),
        "tag_filter": "",
        "clips": [],
    }
    doc["boards"].append(board)
    doc["active_board_id"] = bid
    return board


def add_clip(doc, board, clip_record):
    if total_clips(doc) >= MAX_CLIPS:
        raise ValueError(f"Clip limit ({MAX_CLIPS}) reached across deck boards")
    existing = {c["id"] for b in doc["boards"] for c in b.get("clips") or ()}
    cid = _unique_id(existing, clip_record.get("id") or clip_record.get("label") or "clip", "clip")
    pan_raw = clip_record.get("pan_xy", (0.0, 0.0))
    if not (isinstance(pan_raw, (list, tuple)) and len(pan_raw) == 2):
        pan_raw = (0.0, 0.0)
    fps_v = _finite_float(clip_record.get("fps"), 24.0, lo=0.0, hi=1000.0)
    in_f = max(0, int(clip_record.get("in_frame") or 0))
    out_f = int(clip_record["out_frame"]) if clip_record.get("out_frame") is not None else None
    if out_f is not None and out_f < in_f:
        out_f = in_f
    rec = {
        "id": cid,
        "label": str(clip_record.get("label") or cid)[:64],
        "filepath": str(clip_record["filepath"]),
        "media_kind": str(clip_record.get("media_kind") or "VIDEO").upper(),
        "format": str(clip_record.get("format") or ""),
        "width": max(0, int(clip_record.get("width") or 0)),
        "height": max(0, int(clip_record.get("height") or 0)),
        "fps": fps_v if fps_v > 0.0 else 24.0,
        "frame_count": max(1, int(clip_record.get("frame_count") or 1)),
        "in_frame": in_f,
        "out_frame": out_f,
        "sync_frame": int(clip_record.get("sync_frame", 1)),
        "speed": _finite_float(clip_record.get("speed"), 1.0, lo=0.05, hi=4.0),
        "sync_mode": str(clip_record.get("sync_mode") or "TIMELINE").upper(),
        "timing_mode": str(clip_record.get("timing_mode") or "REAL_TIME").upper(),
        "loop_mode": str(clip_record.get("loop_mode") or "LOOP").upper(),
        "flip_h": bool(clip_record.get("flip_h", False)),
        "flip_v": bool(clip_record.get("flip_v", False)),
        "grayscale": bool(clip_record.get("grayscale", False)),
        "guide_mode": (
            str(clip_record.get("guide_mode") or "NONE").upper()
            if str(clip_record.get("guide_mode") or "NONE").upper() in ("NONE", "THIRDS", "CENTER_CROSS", "DYNAMIC_SYMMETRY", "PLUMB_LINE")
            else "NONE"
        ),
        "plumb_x": _finite_float(clip_record.get("plumb_x"), 0.5, lo=0.0, hi=1.0),
        "zoom": _finite_float(clip_record.get("zoom"), 1.0, lo=0.25, hi=8.0),
        "pan_xy": [
            _finite_float(pan_raw[0], 0.0, lo=-4.0, hi=4.0),
            _finite_float(pan_raw[1], 0.0, lo=-4.0, hi=4.0),
        ],
        "tags": [str(t).strip()[:32] for t in (clip_record.get("tags") or ()) if str(t).strip()][:16],
        "annotations": list(clip_record.get("annotations") or ()),
    }
    board["clips"].append(rec)
    return rec
