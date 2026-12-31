# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless contact-sheet builder (in-memory Image for ``angelo_view``) & frame exporter with baked annotations."""

import math
from pathlib import Path

import numpy as np

from ...v300_path_guard import require_write_path, safe_filename
from . import annotate_math as am, deck_doc as dd, frame_source as fs, timing

SHEET_MARKER_PROP = "angelo_refdeck_sheet"

# Compact 5x7 monochrome bitmap font (rows top->bottom, 5 bits MSB->LSB) for deterministic headless TEXT compositing.
_GLYPHS_5X7 = {
    " ": (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00),
    "0": (0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E),
    "1": (0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "2": (0x0E, 0x11, 0x01, 0x06, 0x08, 0x10, 0x1F),
    "3": (0x1E, 0x01, 0x01, 0x0E, 0x01, 0x01, 0x1E),
    "4": (0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02),
    "5": (0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E),
    "6": (0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E),
    "7": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08),
    "8": (0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E),
    "9": (0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C),
    "A": (0x0E, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "B": (0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E),
    "C": (0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E),
    "D": (0x1C, 0x12, 0x11, 0x11, 0x11, 0x12, 0x1C),
    "E": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x1F),
    "F": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x10),
    "G": (0x0E, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0F),
    "H": (0x11, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "I": (0x0E, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "J": (0x07, 0x02, 0x02, 0x02, 0x12, 0x12, 0x0C),
    "K": (0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11),
    "L": (0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1F),
    "M": (0x11, 0x1B, 0x15, 0x15, 0x11, 0x11, 0x11),
    "N": (0x11, 0x19, 0x15, 0x13, 0x11, 0x11, 0x11),
    "O": (0x0E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "P": (0x1E, 0x11, 0x11, 0x1E, 0x10, 0x10, 0x10),
    "Q": (0x0E, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0D),
    "R": (0x1E, 0x11, 0x11, 0x1E, 0x14, 0x12, 0x11),
    "S": (0x0F, 0x10, 0x10, 0x0E, 0x01, 0x01, 0x1E),
    "T": (0x1F, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04),
    "U": (0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "V": (0x11, 0x11, 0x11, 0x11, 0x11, 0x0A, 0x04),
    "W": (0x11, 0x11, 0x11, 0x15, 0x15, 0x1B, 0x11),
    "X": (0x11, 0x11, 0x0A, 0x04, 0x0A, 0x11, 0x11),
    "Y": (0x11, 0x11, 0x0A, 0x04, 0x04, 0x04, 0x04),
    "Z": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1F),
    "-": (0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00),
    ".": (0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C),
    ":": (0x00, 0x0C, 0x0C, 0x00, 0x0C, 0x0C, 0x00),
    "/": (0x01, 0x02, 0x02, 0x04, 0x08, 0x08, 0x10),
    "!": (0x04, 0x04, 0x04, 0x04, 0x04, 0x00, 0x04),
    "+": (0x00, 0x04, 0x04, 0x1F, 0x04, 0x04, 0x00),
    "?": (0x0E, 0x11, 0x01, 0x06, 0x04, 0x00, 0x04),
    "#": (0x0A, 0x1F, 0x0A, 0x0A, 0x1F, 0x0A, 0x00),
    "(": (0x02, 0x04, 0x08, 0x08, 0x08, 0x04, 0x02),
    ")": (0x08, 0x04, 0x02, 0x02, 0x02, 0x04, 0x08),
    "_": (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x1F),
    ",": (0x00, 0x00, 0x00, 0x00, 0x06, 0x04, 0x08),
    ";": (0x00, 0x06, 0x06, 0x00, 0x06, 0x04, 0x08),
    "'": (0x04, 0x04, 0x08, 0x00, 0x00, 0x00, 0x00),
    '"': (0x0A, 0x0A, 0x00, 0x00, 0x00, 0x00, 0x00),
    "%": (0x19, 0x1A, 0x02, 0x04, 0x08, 0x0B, 0x13),
    "&": (0x0C, 0x12, 0x14, 0x08, 0x15, 0x12, 0x0D),
    "=": (0x00, 0x00, 0x1F, 0x00, 0x1F, 0x00, 0x00),
    "@": (0x0E, 0x11, 0x17, 0x15, 0x17, 0x10, 0x0E),
    "*": (0x00, 0x15, 0x0E, 0x1F, 0x0E, 0x15, 0x00),
    "<": (0x02, 0x04, 0x08, 0x10, 0x08, 0x04, 0x02),
    ">": (0x08, 0x04, 0x02, 0x01, 0x02, 0x04, 0x08),
    "[": (0x0E, 0x08, 0x08, 0x08, 0x08, 0x08, 0x0E),
    "]": (0x0E, 0x02, 0x02, 0x02, 0x02, 0x02, 0x0E),
    "|": (0x04, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04),
    "~": (0x00, 0x00, 0x08, 0x15, 0x02, 0x00, 0x00),
    "^": (0x04, 0x0A, 0x11, 0x00, 0x00, 0x00, 0x00),
    "$": (0x04, 0x0F, 0x14, 0x0E, 0x05, 0x1E, 0x04),
}


def _blend_rect_rgba(img_rgba, x0, y0, w, h, color_rgba):
    ih, iw, _ = img_rgba.shape
    xa = max(0, int(x0))
    ya = max(0, int(y0))
    xb = min(iw, int(x0 + w))
    yb = min(ih, int(y0 + h))
    r, g, b, a = (float(c) for c in color_rgba)
    if xb <= xa or yb <= ya or a <= 1e-4:
        return
    patch = img_rgba[ya:yb, xa:xb]
    patch[:, :, 0] = patch[:, :, 0] * (1.0 - a) + r * a
    patch[:, :, 1] = patch[:, :, 1] * (1.0 - a) + g * a
    patch[:, :, 2] = patch[:, :, 2] * (1.0 - a) + b * a
    patch[:, :, 3] = np.maximum(patch[:, :, 3], a)


def _draw_text_pill_rgba(img_rgba, bx, by, text, color_rgba, *, alpha_scale=1.0):
    """Deterministically rasterize a frame-pinned TEXT beat note pill onto ``(H, W, 4)`` float32 RGBA."""
    note = dd._sanitize_text_note(text)[:dd.MAX_TEXT_ANNOT_CHARS].upper()
    if not note:
        return
    ih, iw, _ = img_rgba.shape
    px_scale = 2 if min(ih, iw) >= 320 else 1
    gw, gh, gap = 5 * px_scale, 7 * px_scale, 1 * px_scale
    pad_x, pad_y = 3 * px_scale, 2 * px_scale
    pill_w = len(note) * (gw + gap) - gap + 2 * pad_x
    pill_h = gh + 2 * pad_y
    px = max(2, min(max(2, iw - pill_w - 2), int(round(bx)) + 4))
    py = max(2, min(max(2, ih - pill_h - 2), int(round(by)) - pill_h // 2))

    _blend_rect_rgba(img_rgba, px, py, pill_w, pill_h, (0.06, 0.07, 0.10, 0.84 * max(0.0, min(1.0, float(alpha_scale)))))
    cx = px + pad_x
    # Note: image row 0 is bottom in Blender coordinates, so top glyph row maps to py + pill_h - pad_y - px_scale.
    top_y = py + pill_h - pad_y
    for ch in note:
        rows = _GLYPHS_5X7.get(ch, _GLYPHS_5X7["?"])
        for r_idx, bits in enumerate(rows):
            if not bits:
                continue
            ry = top_y - (r_idx + 1) * px_scale
            for c_idx in range(5):
                if bits & (1 << (4 - c_idx)):
                    _blend_rect_rgba(img_rgba, cx + c_idx * px_scale, ry, px_scale, px_scale, color_rgba)
        cx += gw + gap


def _draw_segment_rgba(img_rgba, p0, p1, color_rgba, thickness=2.0):
    """Rasterize an anti-aliased line segment onto an ``(H, W, 4)`` float32 RGBA image in place."""
    h, w, _ = img_rgba.shape
    x0, y0 = float(p0[0]), float(p0[1])
    x1, y1 = float(p1[0]), float(p1[1])
    dist = math.hypot(x1 - x0, y1 - y0)
    steps = max(1, int(math.ceil(dist * 1.5)))
    rad = max(0, int(round(float(thickness) * 0.5)))
    r, g, b, a = (float(c) for c in color_rgba)
    if a <= 1e-4:
        return
    for s in range(steps + 1):
        t = s / float(steps)
        cx = int(round(x0 + t * (x1 - x0)))
        cy = int(round(y0 + t * (y1 - y0)))
        y_lo = max(0, cy - rad)
        y_hi = min(h, cy + rad + 1)
        x_lo = max(0, cx - rad)
        x_hi = min(w, cx + rad + 1)
        if x_lo < x_hi and y_lo < y_hi:
            patch = img_rgba[y_lo:y_hi, x_lo:x_hi]
            patch[:, :, 0] = patch[:, :, 0] * (1.0 - a) + r * a
            patch[:, :, 1] = patch[:, :, 1] * (1.0 - a) + g * a
            patch[:, :, 2] = patch[:, :, 2] * (1.0 - a) + b * a
            patch[:, :, 3] = np.maximum(patch[:, :, 3], a)


def _bake_annotations_on_tile(tile_rgba, clip, src_frame):
    """Composite frame-bound & onion-skin annotations directly onto ``tile_rgba``."""
    h, w, _ = tile_rgba.shape
    pic_rect = (0.0, 0.0, float(w), float(h))
    flip_h = bool(clip.get("flip_h", False))
    flip_v = bool(clip.get("flip_v", False))
    for annot in clip.get("annotations") or ():
        vis, alpha_s, tint = am.annotation_visibility_alpha(annot, src_frame)
        if not vis:
            continue
        col = am.tinted_annotation_color(annot, alpha_s, tint)
        segs, beads = am.build_annotation_segments(
            annot, pic_rect, flip_h=flip_h, flip_v=flip_v, head_len=max(6.0, min(w, h) * 0.05),
        )
        width = float(annot.get("stroke_width", 2.5))
        for p0, p1 in segs:
            _draw_segment_rgba(tile_rgba, p0, p1, col, thickness=width)
        for bx, by in beads:
            _draw_segment_rgba(tile_rgba, (bx, by), (bx, by), col, thickness=width + 2.0)
        if str(annot.get("tool") or "").upper() == "TEXT" and beads and annot.get("text"):
            bx, by = beads[0]
            _draw_text_pill_rgba(tile_rgba, bx, by, str(annot["text"]), col, alpha_scale=alpha_s)


def _bake_guides_on_tile(tile_rgba, clip):
    """Composite per-cell composition/plumb guides directly onto ``tile_rgba``."""
    gmode = str(clip.get("guide_mode") or "NONE").upper()
    if gmode == "NONE":
        return
    h, w, _ = tile_rgba.shape
    pic_rect = (0.0, 0.0, float(w), float(h))
    segs = am.build_guide_segments(
        gmode, pic_rect, plumb_x=float(clip.get("plumb_x", 0.5)), flip_h=bool(clip.get("flip_h", False)),
    )
    col = (0.28, 0.90, 0.98, 0.80) if gmode == "PLUMB_LINE" else (0.95, 0.96, 1.0, 0.45)
    for p0, p1 in segs:
        _draw_segment_rgba(tile_rgba, p0, p1, col, thickness=1.5)


def _decode_tile_rgba(clip, src_frame, tile_size, *, blend_dir="", include_annotations=True, include_guides=True):
    w, h, floats = fs.decode_frame_rgba_float(
        clip["filepath"], src_frame, max_w=tile_size, max_h=tile_size, blend_dir=blend_dir,
    )
    arr = np.frombuffer(floats, dtype=np.float32).reshape((h, w, 4)).copy()
    if clip.get("flip_h"):
        arr = arr[:, ::-1, :]
    if clip.get("flip_v"):
        arr = arr[::-1, :, :]
    if clip.get("grayscale"):
        rw, gw, bw = am.REC709_LUMA_WEIGHTS
        luma = arr[:, :, 0] * rw + arr[:, :, 1] * gw + arr[:, :, 2] * bw
        arr[:, :, 0] = luma
        arr[:, :, 1] = luma
        arr[:, :, 2] = luma
    if include_guides and str(clip.get("guide_mode") or "NONE").upper() != "NONE":
        _bake_guides_on_tile(arr, clip)
    if include_annotations and clip.get("annotations"):
        _bake_annotations_on_tile(arr, clip, src_frame)
    return arr


def build_contact_sheet(
    clip,
    *,
    requested_frames=None,
    columns=4,
    tile_size=256,
    image_name="Angelo_RefDeck_Sheet",
    output_path="",
    include_annotations=True,
    include_guides=True,
    blend_dir="",
):
    """Render a multi-frame contact sheet into an in-memory ``bpy.data.images`` datablock (and optional PNG)."""
    import bpy

    ts = max(64, min(512, int(tile_size or 256)))
    cols = max(1, min(6, int(columns or 4)))
    frame_list = timing.sample_sheet_frames(
        clip.get("in_frame", 0),
        clip.get("out_frame"),
        clip.get("frame_count", 1),
        requested_frames=requested_frames,
        count=cols * 2,
    )
    tiles = []
    for fr in frame_list:
        tiles.append((
            fr,
            _decode_tile_rgba(
                clip, fr, ts, blend_dir=blend_dir,
                include_annotations=include_annotations, include_guides=include_guides,
            ),
        ))

    cell_w = max(t.shape[1] for _, t in tiles)
    cell_h = max(t.shape[0] for _, t in tiles)
    pad = 4
    rows = int(math.ceil(len(tiles) / float(cols)))
    sheet_w = cols * cell_w + (cols + 1) * pad
    sheet_h = rows * cell_h + (rows + 1) * pad
    canvas = np.zeros((sheet_h, sheet_w, 4), dtype=np.float32)
    canvas[:, :, :3] = 0.08
    canvas[:, :, 3] = 1.0

    for idx, (_fr, tile) in enumerate(tiles):
        r = idx // cols
        c = idx % cols
        th, tw, _ = tile.shape
        x0 = pad + c * (cell_w + pad) + (cell_w - tw) // 2
        # Row 0 sits at the top in Blender bottom-left image coordinates.
        y0 = pad + (rows - 1 - r) * (cell_h + pad) + (cell_h - th) // 2
        canvas[y0:y0 + th, x0:x0 + tw, :] = tile

    img_nm = str(image_name or "").strip() or "Angelo_RefDeck_Sheet"
    out_p = None
    if str(output_path or "").strip():
        # Validate write path BEFORE removing/creating any bpy.data.images datablock!
        out_p = require_write_path(output_path, default_name=f"{safe_filename(img_nm)}.png", forbid_symlinks=True)

    # Stage new contact sheet safely BEFORE unlinking any previous Ref Deck sheet so save failure never loses data.
    existing = bpy.data.images.get(img_nm)
    replace_existing = bool(existing is not None and bool(existing.get(SHEET_MARKER_PROP)))
    tmp_name = f"{img_nm}__tmp" if replace_existing else img_nm
    img = bpy.data.images.new(tmp_name, width=sheet_w, height=sheet_h, alpha=True, float_buffer=False)
    img[SHEET_MARKER_PROP] = 1
    img.pixels.foreach_set(canvas.ravel())
    img.pack()

    saved_path = ""
    if out_p is not None:
        try:
            out_p.parent.mkdir(parents=True, exist_ok=True)
            img.filepath_raw = str(out_p)
            img.file_format = "PNG"
            img.save()
            saved_path = str(out_p)
        except Exception:
            if img.name in bpy.data.images:
                bpy.data.images.remove(img, do_unlink=True)
            raise
    if replace_existing and existing is not None:
        try:
            existing.user_remap(img)
        except Exception:
            pass
        bpy.data.images.remove(existing, do_unlink=True)
        img.name = img_nm

    total = max(1, int(clip.get("frame_count", 1) or 1))
    in_f = max(0, min(total - 1, int(clip.get("in_frame", 0) or 0)))
    raw_out = (total - 1) if clip.get("out_frame") is None else int(clip["out_frame"])
    out_f = max(in_f, min(total - 1, raw_out))
    text_notes = sum(1 for a in (clip.get("annotations") or ()) if str(a.get("tool") or "").upper() == "TEXT")
    return {
        "image_name": img.name,
        "angelo_view_image": f"IMAGE:{img.name}",
        "width": int(sheet_w),
        "height": int(sheet_h),
        "columns": cols,
        "rows": rows,
        "frame_count": len(frame_list),
        "source_range": [in_f, out_f],
        "frames": [int(f) for f in frame_list],
        "saved_path": saved_path,
        "applied_grayscale": bool(clip.get("grayscale", False)),
        "applied_guide_mode": str(clip.get("guide_mode") or "NONE").upper() if include_guides else "NONE",
        "plumb_x": float(clip.get("plumb_x", 0.5)),
        "text_note_count": int(text_notes) if include_annotations else 0,
    }


def export_clip_frames(
    clip,
    output_dir,
    *,
    requested_frames=None,
    tile_size=512,
    include_annotations=True,
    include_guides=True,
    blend_dir="",
):
    """Export sampled frames (with optional guides & annotations) as PNG files inside a confined directory."""
    import bpy

    out_root = require_write_path(output_dir, forbid_symlinks=True)
    out_root.mkdir(parents=True, exist_ok=True)
    ts = max(64, min(1024, int(tile_size or 512)))
    frame_list = timing.sample_sheet_frames(
        clip.get("in_frame", 0),
        clip.get("out_frame"),
        clip.get("frame_count", 1),
        requested_frames=requested_frames,
        count=8,
    )
    stem = safe_filename(clip.get("label") or clip.get("id") or "refclip")
    written = []
    for fr in frame_list:
        tile = _decode_tile_rgba(
            clip, fr, ts, blend_dir=blend_dir,
            include_annotations=include_annotations, include_guides=include_guides,
        )
        th, tw, _ = tile.shape
        fname = out_root / f"{stem}_f{int(fr):05d}.png"
        require_write_path(str(fname), forbid_symlinks=True)
        tmp = bpy.data.images.new("__angelo_refdeck_exp", width=tw, height=th, alpha=True)
        try:
            tmp.pixels.foreach_set(tile.ravel())
            tmp.filepath_raw = str(fname)
            tmp.file_format = "PNG"
            tmp.save()
        finally:
            if tmp.name in bpy.data.images:
                bpy.data.images.remove(tmp, do_unlink=True)
        written.append(str(fname))
    text_notes = sum(1 for a in (clip.get("annotations") or ()) if str(a.get("tool") or "").upper() == "TEXT")
    return {
        "output_dir": str(out_root),
        "frames": [int(f) for f in frame_list],
        "files": written,
        "applied_grayscale": bool(clip.get("grayscale", False)),
        "applied_guide_mode": str(clip.get("guide_mode") or "NONE").upper() if include_guides else "NONE",
        "plumb_x": float(clip.get("plumb_x", 0.5)),
        "text_note_count": int(text_notes) if include_annotations else 0,
    }
