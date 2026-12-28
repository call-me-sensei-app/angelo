# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless contact-sheet builder (in-memory Image for ``angelo_view``) & frame exporter with baked annotations."""

import math
from pathlib import Path

import numpy as np

from ...v300_path_guard import require_write_path, safe_filename
from . import annotate_math as am, deck_doc as dd, frame_source as fs, timing

SHEET_MARKER_PROP = "angelo_refdeck_sheet"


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


def _decode_tile_rgba(clip, src_frame, tile_size, *, blend_dir="", include_annotations=True):
    w, h, floats = fs.decode_frame_rgba_float(
        clip["filepath"], src_frame, max_w=tile_size, max_h=tile_size, blend_dir=blend_dir,
    )
    arr = np.frombuffer(floats, dtype=np.float32).reshape((h, w, 4)).copy()
    if clip.get("flip_h"):
        arr = arr[:, ::-1, :]
    if clip.get("flip_v"):
        arr = arr[::-1, :, :]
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
        tiles.append((fr, _decode_tile_rgba(clip, fr, ts, blend_dir=blend_dir, include_annotations=include_annotations)))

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

    existing = bpy.data.images.get(img_nm)
    # Never delete user textures; only replace a previous contact sheet stamped by Ref Deck.
    if existing is not None and bool(existing.get(SHEET_MARKER_PROP)):
        bpy.data.images.remove(existing, do_unlink=True)
    img = bpy.data.images.new(img_nm, width=sheet_w, height=sheet_h, alpha=True, float_buffer=False)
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

    total = max(1, int(clip.get("frame_count", 1) or 1))
    in_f = max(0, min(total - 1, int(clip.get("in_frame", 0) or 0)))
    raw_out = (total - 1) if clip.get("out_frame") is None else int(clip["out_frame"])
    out_f = max(in_f, min(total - 1, raw_out))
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
    }


def export_clip_frames(
    clip,
    output_dir,
    *,
    requested_frames=None,
    tile_size=512,
    include_annotations=True,
    blend_dir="",
):
    """Export sampled frames (with optional annotations) as PNG files inside a confined directory."""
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
        tile = _decode_tile_rgba(clip, fr, ts, blend_dir=blend_dir, include_annotations=include_annotations)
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
    return {"output_dir": str(out_root), "frames": [int(f) for f in frame_list], "files": written}
