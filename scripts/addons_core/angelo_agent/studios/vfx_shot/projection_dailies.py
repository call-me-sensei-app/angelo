# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python/NumPy VFX Shot Ingest (OpenTimelineIO .otio & CMX 3600 .edl), Slates, Burn-Ins, Review HTML, Publish Manifests & Preflight.

Zero external pip dependencies — works identically on macOS, Windows, and Linux.
"""

import base64
import html
import json
import math
import os
from pathlib import Path
import re
import struct
import zlib

MAX_TIMELINE_FILE_BYTES = 32 * 1024 * 1024  # 32 MB safety cap
MAX_OTIO_WALK_DEPTH = 48

# Crisp 5x7 uppercase ASCII bitmap font (each glyph is 7 rows of 5-bit ints).
_FONT_5X7 = {
    " ": (0, 0, 0, 0, 0, 0, 0),
    "-": (0, 0, 0, 31, 0, 0, 0),
    "_": (0, 0, 0, 0, 0, 0, 31),
    ".": (0, 0, 0, 0, 0, 12, 12),
    ",": (0, 0, 0, 0, 0, 4, 8),
    ":": (0, 12, 12, 0, 12, 12, 0),
    ";": (0, 4, 4, 0, 4, 4, 8),
    "/": (1, 2, 4, 4, 8, 16, 0),
    "|": (4, 4, 4, 4, 4, 4, 4),
    "+": (0, 4, 4, 31, 4, 4, 0),
    "=": (0, 0, 31, 0, 31, 0, 0),
    "(": (2, 4, 8, 8, 8, 4, 2),
    ")": (8, 4, 2, 2, 2, 4, 8),
    "[": (14, 8, 8, 8, 8, 8, 14),
    "]": (14, 2, 2, 2, 2, 2, 14),
    "'": (4, 4, 8, 0, 0, 0, 0),
    "!": (4, 4, 4, 4, 4, 0, 4),
    "?": (14, 17, 2, 4, 4, 0, 4),
    "#": (10, 31, 10, 10, 31, 10, 0),
    "%": (25, 26, 4, 4, 11, 19, 0),
    "0": (14, 17, 19, 21, 25, 17, 14),
    "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 6, 8, 16, 31),
    "3": (30, 1, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2, 2),
    "5": (31, 16, 30, 1, 1, 17, 14),
    "6": (14, 16, 30, 17, 17, 17, 14),
    "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14),
    "9": (14, 17, 17, 15, 1, 2, 12),
    "A": (14, 17, 17, 31, 17, 17, 17),
    "B": (30, 17, 17, 30, 17, 17, 30),
    "C": (14, 17, 16, 16, 16, 17, 14),
    "D": (28, 18, 17, 17, 17, 18, 28),
    "E": (31, 16, 16, 30, 16, 16, 31),
    "F": (31, 16, 16, 30, 16, 16, 16),
    "G": (14, 17, 16, 23, 17, 17, 15),
    "H": (17, 17, 17, 31, 17, 17, 17),
    "I": (14, 4, 4, 4, 4, 4, 14),
    "J": (7, 2, 2, 2, 18, 18, 12),
    "K": (17, 18, 20, 24, 20, 18, 17),
    "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17),
    "N": (17, 25, 21, 19, 17, 17, 17),
    "O": (14, 17, 17, 17, 17, 17, 14),
    "P": (30, 17, 17, 30, 16, 16, 16),
    "Q": (14, 17, 17, 17, 21, 18, 13),
    "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30),
    "T": (31, 4, 4, 4, 4, 4, 4),
    "U": (17, 17, 17, 17, 17, 17, 14),
    "V": (17, 17, 17, 17, 17, 10, 4),
    "W": (17, 17, 17, 21, 21, 27, 17),
    "X": (17, 17, 10, 4, 10, 17, 17),
    "Y": (17, 17, 10, 4, 4, 4, 4),
    "Z": (31, 1, 2, 4, 8, 16, 31),
}

_TC_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2})([:;])(\d{2})")
# Matches CMX 3600 cuts (C), dissolves (D nnn), and wipes (Wxxx nnn) with optional transition duration token.
_EDL_EVENT_RE = re.compile(
    r"^\s*(\d{3,4})\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+\d{3})?\s+"
    r"(\d{2}:\d{2}:\d{2}[:;]\d{2})\s+(\d{2}:\d{2}:\d{2}[:;]\d{2})\s+"
    r"(\d{2}:\d{2}:\d{2}[:;]\d{2})\s+(\d{2}:\d{2}:\d{2}[:;]\d{2})"
)


def fps_to_blender_rate(fps):
    """Map cinema/broadcast float FPS to exact Blender ``(render.fps: int, render.fps_base: float)``."""
    f = max(1.0, float(fps))
    for nominal in (24, 30, 60, 120):
        ntsc = nominal / 1.001
        if abs(f - ntsc) < 0.015:
            return nominal, 1.001
    if abs(f - round(f)) < 1e-4:
        return int(round(f)), 1.0
    base_int = max(1, int(math.ceil(f)))
    return base_int, round(base_int / f, 6)


def timecode_to_frames(tc_str, fps=24.0):
    """Convert ``HH:MM:SS:FF`` (NDF) or ``HH:MM:SS;FF`` (29.97/59.94 SMPTE DF) timecode to integer frames."""
    m = _TC_RE.search(str(tc_str or ""))
    if not m:
        raise ValueError(f"Invalid SMPTE timecode: {tc_str!r}")
    hh, mm, ss, sep, ff = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4), int(m.group(5))
    rate = max(1, int(round(float(fps))))
    total_mins = hh * 60 + mm
    if sep == ";" and rate in (30, 60):
        drop = 2 if rate == 30 else 4
        # Exact SMPTE drop-frame formula: drop 2 (or 4) frames every minute except every 10th minute.
        dropped = drop * (total_mins - (total_mins // 10))
        return ((hh * 3600 + mm * 60 + ss) * rate) + ff - dropped
    return ((hh * 3600 + mm * 60 + ss) * rate) + ff


def frames_to_timecode(frame_num, fps=24.0):
    """Convert non-negative integer frame number to ``HH:MM:SS:FF`` SMPTE timecode."""
    rate = max(1, int(round(float(fps))))
    f = max(0, int(frame_num))
    ff = f % rate
    total_s = f // rate
    ss = total_s % 60
    mm = (total_s // 60) % 60
    hh = total_s // 3600
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def _extract_otio_media_url(node):
    """Support both OTIO Clip.1 (``media_reference``) and Clip.2 (``media_references`` + active key)."""
    mr = node.get("media_reference")
    if isinstance(mr, dict) and mr.get("target_url"):
        return str(mr["target_url"])
    mrs = node.get("media_references")
    if isinstance(mrs, dict):
        active_key = node.get("active_media_reference_key") or "DEFAULT_MEDIA"
        cand = mrs.get(active_key) or next((v for v in mrs.values() if isinstance(v, dict)), None)
        if isinstance(cand, dict) and cand.get("target_url"):
            return str(cand["target_url"])
    return ""


def parse_otio_timeline(otio_path, *, default_fps=24.0, handles=8):
    """Parse an OpenTimelineIO ``.otio`` JSON file cleanly with zero third-party packages."""
    p = Path(otio_path)
    if p.stat().st_size > MAX_TIMELINE_FILE_BYTES:
        raise ValueError(f"OTIO file exceeds maximum allowed size ({MAX_TIMELINE_FILE_BYTES // (1024 * 1024)} MB)")
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not str(data.get("OTIO_SCHEMA", "")).startswith("Timeline"):
        raise ValueError(f"Not a valid OpenTimelineIO Timeline JSON: {p.name}")

    global_start = data.get("global_start_time") or {}
    tl_fps = float(global_start.get("rate") if global_start.get("rate") is not None else default_fps)
    tl_start_val = float(global_start.get("value") if global_start.get("value") is not None else 0.0)
    shots = []

    def _walk_clips(node, depth=0):
        if depth > MAX_OTIO_WALK_DEPTH or not isinstance(node, dict):
            return
        schema = str(node.get("OTIO_SCHEMA") or "")
        # Skip Audio / non-Video tracks completely so audio stems never become VFX shots.
        if schema.startswith("Track"):
            kind = str(node.get("kind") or "Video").strip().lower()
            if kind != "video":
                return
        if schema.startswith("Clip"):
            sr = node.get("source_range") or {}
            st = sr.get("start_time") or {}
            dur = sr.get("duration") or {}
            rate = float(dur["rate"] if dur.get("rate") is not None else (st["rate"] if st.get("rate") is not None else tl_fps))
            # Preserve exact frame 0 (never use `or 1001.0` which corrupts 0.0!).
            f_in = int(round(float(st["value"]))) if st.get("value") is not None else 1001
            f_dur = max(1, int(round(float(dur["value"])))) if dur.get("value") is not None else 1
            f_out = f_in + f_dur - 1
            h = max(0, int(handles))
            shots.append({
                "name": str(node.get("name") or f"SH{len(shots) + 1:03d}"),
                "fps": round(rate, 3),
                "cut_in": f_in,
                "cut_out": f_out,
                "frame_start": max(0, f_in - h),
                "frame_end": f_out + h,
                "handles": h,
                "duration_frames": f_dur,
                "timecode_in": frames_to_timecode(f_in, rate),
                "timecode_out": frames_to_timecode(f_out, rate),
                "media_url": _extract_otio_media_url(node),
            })
            return
        for child in (node.get("children") or ()):
            _walk_clips(child, depth + 1)

    tracks = data.get("tracks")
    if isinstance(tracks, dict):
        _walk_clips(tracks, 0)
    return {
        "format": "OTIO",
        "timeline_name": str(data.get("name") or p.stem),
        "fps": round(tl_fps, 3),
        "global_start_frame": int(round(tl_start_val)),
        "shot_count": len(shots),
        "shots": shots,
    }


def parse_edl_timeline(edl_path, *, fps=24.0, handles=8):
    """Parse a CMX 3600 ``.edl`` edit decision list (V/B tracks, cuts/dissolves/wipes, NDF/DF timecodes)."""
    p = Path(edl_path)
    if p.stat().st_size > MAX_TIMELINE_FILE_BYTES:
        raise ValueError(f"EDL file exceeds maximum allowed size ({MAX_TIMELINE_FILE_BYTES // (1024 * 1024)} MB)")
    title = p.stem
    rate = float(fps)
    shots = []
    pending_shot = None
    h = max(0, int(handles))
    frames_per_day = int(round(86400 * rate))

    for raw_line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.upper().startswith("TITLE:"):
            title = line.split(":", 1)[1].strip() or title
            continue
        m = _EDL_EVENT_RE.match(line)
        if m:
            event_num, reel, track, edit_type, src_in, src_out, rec_in, rec_out = m.groups()
            t_up = track.upper()
            # Accept Video ("V", "V2") and Video+Audio ("B") tracks; skip pure Audio ("A", "AA", "NONE").
            if not (t_up.startswith("V") or t_up == "B"):
                pending_shot = None
                continue
            f_in = timecode_to_frames(src_in, rate)
            f_out_excl = timecode_to_frames(src_out, rate)
            if f_out_excl < f_in:
                # Midnight timecode rollover (e.g., 23:59:58:00 -> 00:00:02:00).
                f_out_excl += frames_per_day
            f_dur = max(1, f_out_excl - f_in)
            f_out = f_in + f_dur - 1
            pending_shot = {
                "event": event_num,
                "name": reel if reel.upper() != "AX" else f"SH{int(event_num):03d}",
                "reel": reel,
                "edit_type": edit_type.upper(),
                "fps": round(rate, 3),
                "cut_in": f_in,
                "cut_out": f_out,
                "frame_start": max(0, f_in - h),
                "frame_end": f_out + h,
                "handles": h,
                "duration_frames": f_dur,
                "timecode_in": src_in,
                "timecode_out": src_out,
                "record_in": rec_in,
                "record_out": rec_out,
            }
            shots.append(pending_shot)
        elif pending_shot is not None and line.upper().startswith("* FROM CLIP NAME:"):
            clip_name = line.split(":", 1)[1].strip()
            if clip_name:
                pending_shot["name"] = Path(clip_name).stem
                pending_shot["clip_file"] = clip_name

    return {
        "format": "EDL",
        "timeline_name": title,
        "fps": round(rate, 3),
        "shot_count": len(shots),
        "shots": shots,
    }


def _draw_bitmap_text(canvas_u8, text, x0, y0, scale=2, color=(235, 240, 245)):
    """Stamp crisp uppercase bitmap glyphs onto an ``(H, W, 3)`` uint8 top-down image."""
    h, w = canvas_u8.shape[:2]
    sc = max(1, int(scale))
    cx = int(x0)
    cy = int(y0)
    for ch in str(text or "").upper():
        rows = _FONT_5X7.get(ch, _FONT_5X7[" "])
        for ry, bits in enumerate(rows):
            py0 = cy + ry * sc
            if py0 >= h or py0 + sc <= 0:
                continue
            for rx in range(5):
                if bits & (1 << (4 - rx)):
                    px0 = cx + rx * sc
                    if px0 >= w or px0 + sc <= 0:
                        continue
                    canvas_u8[max(0, py0):min(h, py0 + sc), max(0, px0):min(w, px0 + sc), 0] = color[0]
                    canvas_u8[max(0, py0):min(h, py0 + sc), max(0, px0):min(w, px0 + sc), 1] = color[1]
                    canvas_u8[max(0, py0):min(h, py0 + sc), max(0, px0):min(w, px0 + sc), 2] = color[2]
        cx += 6 * sc


def render_vfx_slate_rgb_u8(width=1280, height=720, *, show="ANGELO_VFX", sequence="SQ010",
                            shot="SH010", version=1, artist="Artist",
                            frame_start=1001, frame_end=1100, handles=8, fps=24.0,
                            ocio_view="ACES 2.0", focal_mm=35.0, notes=""):
    """Render a clean, standardized VFX Dailies Slate (pure NumPy uint8 RGB, zero font deps)."""
    import numpy as np

    w = max(320, int(width))
    h = max(180, int(height))
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :, 0] = 18
    img[:, :, 1] = 21
    img[:, :, 2] = 28

    img[24:28, 32:w - 32] = (43, 196, 191)
    img[h - 32:h - 28, 32:w - 32] = (60, 72, 92)

    sc_title = max(2, min(5, w // 320))
    sc_body = max(2, min(3, w // 480))
    _draw_bitmap_text(img, f"{show}  |  {sequence}  |  {shot}  V{int(version):03d}", 40, 48, scale=sc_title, color=(43, 196, 191))

    rows = [
        f"SHOT:       {shot}   VERSION: V{int(version):03d}",
        f"FRAMES:     {int(frame_start)}-{int(frame_end)}  (HANDLES: {int(handles)}F  FPS: {float(fps):.2f})",
        f"TIMECODE:   {frames_to_timecode(frame_start, fps)} - {frames_to_timecode(frame_end, fps)}",
        f"COLORSPACE: {ocio_view}",
        f"LENS:       {float(focal_mm):.1f}MM",
        f"ARTIST:     {artist}",
        f"NOTES:      {notes or 'DAILIES REVIEW'}",
    ]
    y = 48 + sc_title * 12 + 24
    step_y = sc_body * 11 + 10
    for rline in rows:
        _draw_bitmap_text(img, rline[:72], 44, y, scale=sc_body, color=(232, 238, 244))
        y += step_y

    bar_colors = (
        (220, 40, 40), (40, 200, 70), (50, 100, 230),
        (235, 235, 235), (120, 120, 120), (46, 46, 46), (12, 12, 12),
    )
    bw = max(24, (w - 96) // 14)
    bh = max(18, h // 24)
    bx0 = w - 40 - len(bar_colors) * bw
    by0 = h - 44 - bh
    for i, col in enumerate(bar_colors):
        img[by0:by0 + bh, bx0 + i * bw:bx0 + (i + 1) * bw - 2] = col
    return img


def apply_burnin_bar_rgb_u8(frame_rgb_u8, *, shot="SH010", version=1, frame=1001,
                            fps=24.0, ocio_view="ACES 2.0", focal_mm=35.0):
    """Apply top and bottom semi-opaque VFX dailies burn-in bars onto an ``(H, W, 3)`` uint8 frame."""
    import numpy as np

    out = np.array(frame_rgb_u8, dtype=np.uint8, copy=True)
    h, w = out.shape[:2]
    bar_h = max(22, int(round(h * 0.045)))
    out[:bar_h] = (out[:bar_h].astype(np.uint16) * 35 // 100).astype(np.uint8)
    out[h - bar_h:] = (out[h - bar_h:].astype(np.uint16) * 35 // 100).astype(np.uint8)
    sc = max(1, min(2, bar_h // 11))
    ty = max(4, (bar_h - 7 * sc) // 2)
    _draw_bitmap_text(out, f"{shot} V{int(version):03d}", 12, ty, scale=sc, color=(235, 240, 245))
    _draw_bitmap_text(out, f"{ocio_view} | {float(focal_mm):.1f}MM", max(12, w // 2 - 120), ty, scale=sc, color=(190, 205, 220))
    _draw_bitmap_text(out, f"F:{int(frame):04d}  TC:{frames_to_timecode(frame, fps)}", 12, h - bar_h + ty, scale=sc, color=(43, 196, 191))
    return out


def encode_png_rgb_u8_bytes(rgb_u8):
    """Encode an ``(H, W, 3+)`` uint8 array to PNG bytes using stdlib ``zlib`` + ``struct``."""
    h, w, ch = rgb_u8.shape
    if ch < 3:
        raise ValueError("encode_png_rgb_u8_bytes expects (H, W, 3+) uint8 array")
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        raw.extend(rgb_u8[y, :, :3].tobytes())

    def _chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + _chunk(b"IEND", b"")


def write_png_rgb_u8(out_path, rgb_u8):
    """Atomically write a symlink-safe RGB PNG file using Python stdlib ``zlib`` + ``struct``."""
    fp = Path(out_path)
    if fp.is_symlink():
        raise PermissionError(f"Refusing to overwrite symlink: {fp}")
    fp.parent.mkdir(parents=True, exist_ok=True)
    png = encode_png_rgb_u8_bytes(rgb_u8)
    tmp = fp.with_name(fp.name + ".tmp")
    if tmp.is_symlink():
        raise PermissionError(f"Refusing to overwrite symlink temp path: {tmp}")
    try:
        tmp.write_bytes(png)
        os.replace(tmp, fp)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    h, w = rgb_u8.shape[:2]
    return {"path": str(fp.resolve()), "bytes": len(png), "width": int(w), "height": int(h)}


def render_dailies_review_html(*, manifest, slate_png_bytes, burnin_png_bytes=None):
    """Render a self-contained dark-theme VFX Dailies HTML review sheet (zero external assets)."""
    s_b64 = base64.b64encode(slate_png_bytes).decode("ascii")
    b_html = ""
    if burnin_png_bytes:
        b_b64 = base64.b64encode(burnin_png_bytes).decode("ascii")
        b_html = (
            '<h2>Burn-In Frame Preview</h2>'
            f'<img src="data:image/png;base64,{b_b64}" alt="Burn-in frame" />'
        )
    fr = manifest.get("frame_range") or {}
    col = manifest.get("color") or {}
    cam = manifest.get("camera") or {}
    esc = html.escape
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'/>"
        f"<title>{esc(str(manifest.get('shot', 'SH010')))} {esc(str(manifest.get('version_str', 'v001')))} Dailies</title>"
        "<style>body{background:#12151c;color:#e8eef4;font-family:-apple-system,Segoe UI,sans-serif;max-width:1100px;margin:24px auto;padding:0 20px}"
        "h1{color:#2bc4bf;margin-bottom:6px}img{max-width:100%;border:1px solid #2b3547;border-radius:6px;margin:10px 0}"
        "table{border-collapse:collapse;width:100%;margin:16px 0}td,th{border:1px solid #2b3547;padding:8px 10px;text-align:left}"
        "th{background:#1a202c;color:#9eb3c9}</style></head><body>"
        f"<h1>{esc(str(manifest.get('show', '')))} / {esc(str(manifest.get('sequence', '')))} / {esc(str(manifest.get('shot', '')))} ({esc(str(manifest.get('version_str', '')))})</h1>"
        "<table><tr><th>Artist</th><th>Frame Range (Cut)</th><th>FPS</th><th>OCIO View</th><th>Focal / Overscan</th><th>Notes</th></tr>"
        f"<tr><td>{esc(str(manifest.get('artist', '')))}</td>"
        f"<td>{fr.get('frame_start', '')}-{fr.get('frame_end', '')} (Cut {fr.get('cut_in', '')}-{fr.get('cut_out', '')}, {fr.get('handles', 0)}f)</td>"
        f"<td>{fr.get('fps', 24.0)}</td>"
        f"<td>{esc(str(col.get('ocio_view_transform', '')))}</td>"
        f"<td>{cam.get('focal_mm', 35.0)} mm / {cam.get('overscan_percent', 0.0)}%</td>"
        f"<td>{esc(str(manifest.get('notes', '')))}</td></tr></table>"
        "<h2>VFX Slate</h2>"
        f'<img src="data:image/png;base64,{s_b64}" alt="VFX Slate" />'
        f"{b_html}</body></html>\n"
    )


def build_publish_manifest(*, show, sequence, shot, version, artist, frame_start, frame_end, handles,
                           fps, ocio_view, files, camera_focal_mm=35.0, overscan_percent=0.0, notes=""):
    """Build a declarative Kitsu / AYON / ShotGrid-friendly publish manifest dictionary."""
    fs = int(frame_start)
    fe = max(fs, int(frame_end))
    h = max(0, int(handles))
    eff_h = min(h, (fe - fs) // 2)
    cut_in = fs + eff_h
    cut_out = max(cut_in, fe - eff_h)
    return {
        "schema": "angelo.vfx.publish.v1",
        "show": str(show),
        "sequence": str(sequence),
        "shot": str(shot),
        "version": int(version),
        "version_str": f"v{int(version):03d}",
        "artist": str(artist),
        "frame_range": {
            "frame_start": fs,
            "frame_end": fe,
            "cut_in": cut_in,
            "cut_out": cut_out,
            "handles": h,
            "fps": round(float(fps), 3),
            "timecode_start": frames_to_timecode(fs, fps),
            "timecode_end": frames_to_timecode(fe, fps),
        },
        "color": {"ocio_view_transform": str(ocio_view)},
        "camera": {"focal_mm": round(float(camera_focal_mm), 4), "overscan_percent": round(float(overscan_percent), 3)},
        "notes": str(notes or ""),
        "outputs": list(files),
        "trackers": {
            "kitsu": {"entity_type": "Shot", "name": str(shot), "revision": int(version)},
            "ayon": {"folderPath": f"/{sequence}/{shot}", "product": "renderMain", "version": int(version)},
            "shotgrid": {"entity": {"type": "Shot", "code": str(shot)}, "code": f"{shot}_v{int(version):03d}"},
        },
    }


def compute_vfx_queue_preflight(*, width, height, frame_count, aov_channels, texture_bytes,
                                total_polygons, max_subsurf_levels, vram_budget_gb=16.0):
    """Pre-render VFX VRAM, texture, AOV, and subdivision audit with chunking recommendations."""
    tex_gb = float(texture_bytes) / (1024.0 ** 3)
    geom_gb = (float(total_polygons) * 280.0) / (1024.0 ** 3)
    aov_gb = (max(1, int(width)) * max(1, int(height)) * max(4, int(aov_channels)) * 4.0) / (1024.0 ** 3)
    est_peak_vram_gb = tex_gb + geom_gb + aov_gb + 0.65
    budget = max(2.0, float(vram_budget_gb))

    warnings = []
    if est_peak_vram_gb > budget * 0.85:
        warnings.append(f"Estimated peak VRAM ({est_peak_vram_gb:.2f} GB) approaches/exceeds {budget:.1f} GB budget")
    if tex_gb > budget * 0.5:
        warnings.append(f"Textures consume ~{tex_gb:.2f} GB; consider mip/2K proxy or half-float textures")
    if int(max_subsurf_levels) >= 4:
        warnings.append(f"High render Subdivision level ({int(max_subsurf_levels)}) detected; risk of frame OOM")
    if int(aov_channels) > 64:
        warnings.append(f"Heavy AOV channel stack ({int(aov_channels)} channels); enable half-float DWAA EXR")

    n_frames = max(1, int(frame_count))
    chunk_size = 10 if est_peak_vram_gb > budget * 0.7 else (25 if n_frames > 50 else n_frames)
    chunks = int(math.ceil(n_frames / float(max(1, chunk_size))))

    return {
        "ok_for_budget": bool(est_peak_vram_gb <= budget),
        "estimated_peak_vram_gb": round(est_peak_vram_gb, 3),
        "vram_budget_gb": round(budget, 2),
        "breakdown_gb": {
            "textures": round(tex_gb, 3),
            "geometry": round(geom_gb, 3),
            "aov_buffers": round(aov_gb, 3),
            "kernel_base": 0.65,
        },
        "warnings": warnings,
        "recommended_chunk_size": int(chunk_size),
        "recommended_chunks": int(chunks),
        "resume_checkpoint_safe": True,
    }
