# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy visual rendering for ``angelo_view`` diagnostics: scalable typography,
inline Turbo legends, aspect-preserving contact sheets, diff heatmaps, silhouette diffs,
before/after strips, and crisp post-upscale hotspot zoom panels.

Zero OpenCV, zero Pillow, zero ``bpy``. Top-level import is ``NO_NUMPY_OK``.
"""

import math

from .view_diagnostics import _FONT_5X7 as _BASE_FONT

_FONT = {
    **_BASE_FONT,
    "|": (4, 4, 4, 4, 4, 4, 4), "+": (0, 4, 4, 31, 4, 4, 0),
    "(": (2, 4, 8, 8, 8, 4, 2), ")": (8, 4, 2, 2, 2, 4, 8), ",": (0, 0, 0, 0, 0, 4, 8),
}
SHEET_GAP = 2
SHEET_HEADER_SM, SHEET_HEADER_LG = 14, 22
SHEET_HEADER_H = SHEET_HEADER_SM
SHEET_BG, SHEET_HDR_BG = 24, 16
MAX_PICTURE_SIDE = 2000
MAX_PICTURE_PIXELS = 1_600_000
DEFAULT_DIFF_THRESHOLD = 6


def header_scale_for(slot_w, total_w=None):
    return 2 if slot_w >= 220 and (total_w is None or total_w >= 600) else 1


def header_height_for(slot_w, total_w=None):
    return SHEET_HEADER_LG if header_scale_for(slot_w, total_w) == 2 else SHEET_HEADER_SM


def _rgb_arr(rgb):
    import numpy as np
    return np.array(rgb, dtype=np.uint16)


_SHORT_AXES = (
    ("FRONT_RIGHT", "FR"), ("FRONT_LEFT", "FL"), ("BACK_RIGHT", "BR"), ("BACK_LEFT", "BL"),
    ("FRONT", "F"), ("BACK", "B"), ("RIGHT", "R"), ("LEFT", "L"), ("BOTTOM", "BT"), ("TOP", "T"),
)


def draw_badge(img, text, x=4, y=4, fg=(255, 255, 255), bg=(18, 22, 30), *, scale=1, max_w=None):
    """Draw a crisp 1x or 2x uppercase text badge on top-down RGBA uint8 ``img`` in place."""
    h, w = int(img.shape[0]), int(img.shape[1])
    s = 2 if int(scale) >= 2 else 1
    clean = str(text or "").upper()[:36]
    if s == 2 and max_w is not None and (len(clean) * 12 + 6) > int(max_w):
        s = 1
        y = int(y) + 4  # Keep 1x text vertically centered inside a 2x header bar.
    step, pad = 6 * s, 2 * s
    if max_w is not None and max_w > pad * 2:
        max_chars = max(1, (int(max_w) - pad * 2) // step)
        if len(clean) > max_chars:
            for full, abbr in _SHORT_AXES:
                if clean.startswith(full + " "):
                    cand = abbr + clean[len(full):]
                    clean = (abbr + clean[len(full) + 1:]) if len(cand) > max_chars else cand
                    break
        clean = clean[:max_chars]
    if not clean or h < 7 * s + 2 or w < 5 * s + 2:
        return img
    tw, th = len(clean) * step + pad * 2 - s, 7 * s + pad * 2
    x0, y0 = max(0, min(max(0, w - tw), int(x))), max(0, min(max(0, h - th), int(y)))
    x1, y1 = min(w, x0 + tw), min(h, y0 + th)
    if bg is not None:
        img[y0:y1, x0:x1, :3] = ((img[y0:y1, x0:x1, :3].astype("uint16") + 3 * _rgb_arr(bg)) // 4).astype("uint8")
        img[y0:y1, x0:x1, 3] = 255
    cx = x0 + pad
    for ch in clean:
        for ry, bits in enumerate(_FONT.get(ch, _FONT[" "])):
            py0 = y0 + pad + ry * s
            if py0 >= h:
                continue
            py1 = min(h, py0 + s)
            for rx in range(5):
                if bits & (1 << (4 - rx)):
                    px0 = cx + rx * s
                    if 0 <= px0 < w:
                        img[py0:py1, px0:min(w, px0 + s), :3] = fg
        cx += step
    return img


def _draw_rect(img, x0, y0, x1, y1, color, thickness=2):
    h, w = int(img.shape[0]), int(img.shape[1])
    x0, x1 = max(0, min(w - 1, int(x0))), max(0, min(w - 1, int(x1)))
    y0, y1 = max(0, min(h - 1, int(y0))), max(0, min(h - 1, int(y1)))
    if x1 <= x0 or y1 <= y0:
        return
    t = max(1, int(thickness))
    img[y0:min(h, y0 + t), x0:x1 + 1, :3] = color
    img[max(0, y1 - t + 1):y1 + 1, x0:x1 + 1, :3] = color
    img[y0:y1 + 1, x0:min(w, x0 + t), :3] = color
    img[y0:y1 + 1, max(0, x1 - t + 1):x1 + 1, :3] = color


def _draw_corner_brackets(img, x0, y0, x1, y1, color, thickness=2):
    """Draw non-occluding outer corner brackets around ``[x0, y0, x1, y1]`` so defect edges stay clear."""
    h, w = int(img.shape[0]), int(img.shape[1])
    x0, x1 = max(0, min(w - 1, int(x0))), max(0, min(w - 1, int(x1)))
    y0, y1 = max(0, min(h - 1, int(y0))), max(0, min(h - 1, int(y1)))
    if x1 <= x0 or y1 <= y0:
        return
    t = max(1, int(thickness))
    arm = max(6, min(20, (x1 - x0) // 4, (y1 - y0) // 4))
    for rx0, rx1, ry0, ry1 in (
        (x0, min(w, x0 + arm), y0, min(h, y0 + t)), (x0, min(w, x0 + t), y0, min(h, y0 + arm)),
        (max(0, x1 - arm + 1), x1 + 1, y0, min(h, y0 + t)), (max(0, x1 - t + 1), x1 + 1, y0, min(h, y0 + arm)),
        (x0, min(w, x0 + arm), max(0, y1 - t + 1), y1 + 1), (x0, min(w, x0 + t), max(0, y1 - arm + 1), y1 + 1),
        (max(0, x1 - arm + 1), x1 + 1, max(0, y1 - t + 1), y1 + 1),
        (max(0, x1 - t + 1), x1 + 1, max(0, y1 - arm + 1), y1 + 1),
    ):
        img[ry0:ry1, rx0:rx1, :3] = color


def turbo_rgb(t):
    """Map normalized float32 ``t`` in [0, 1] to high-contrast 5-stop false-color RGB (uint8)."""
    import numpy as np
    u = np.clip(np.asarray(t, dtype=np.float32), 0.0, 1.0)
    xs = np.array([0.0, 0.25, 0.50, 0.75, 1.0], dtype=np.float32)
    flat = u.ravel()
    r = np.interp(flat, xs, np.array([14.0, 20.0, 56.0, 250.0, 255.0], dtype=np.float32))
    g = np.interp(flat, xs, np.array([28.0, 175.0, 232.0, 210.0, 36.0], dtype=np.float32))
    b = np.interp(flat, xs, np.array([78.0, 240.0, 110.0, 32.0, 24.0], dtype=np.float32))
    return np.stack([r, g, b], axis=-1).reshape(u.shape + (3,)).astype(np.uint8)


def draw_turbo_colorbar(img, x_right, y0, header_h, *, max_delta=157, scale=1, min_label_w=0):
    """Draw a compact inline Turbo colorbar legend right-aligned inside a header strip (honest fixed saturation scale)."""
    import numpy as np
    bar_w, bar_h = (52, 8) if scale >= 2 else (34, 6)
    right_lbl = "157+"
    total_w = 10 + bar_w + len(right_lbl) * 6 + 10
    x_start = int(x_right) - total_w
    if x_start < max(4, int(min_label_w)) or y0 + header_h > img.shape[0]:
        return x_right
    by, bx = y0 + max(1, (header_h - bar_h) // 2), x_start + 12
    ty = y0 + max(0, (header_h - 9) // 2)
    draw_badge(img, "0", x_start, ty, fg=(165, 185, 210), bg=None, scale=1)
    img[by:by + bar_h, bx:bx + bar_w, :3] = turbo_rgb(np.linspace(0.0, 1.0, bar_w, dtype=np.float32))[None, :, :]
    img[by:by + bar_h, bx:bx + bar_w, 3] = 255
    _draw_rect(img, bx - 1, by - 1, bx + bar_w, by + bar_h, (95, 105, 125), thickness=1)
    draw_badge(img, right_lbl, bx + bar_w + 2, ty, fg=(255, 190, 120), bg=None, scale=1)
    return x_start - 4


def _resize_rgba_u8(rgba, target_h, target_w, *, nearest=False):
    import numpy as np
    from .post_review_guide import _resize_bilinear
    arr = np.asarray(rgba, dtype=np.uint8)
    th, tw, sh, sw = max(1, int(target_h)), max(1, int(target_w)), int(arr.shape[0]), int(arr.shape[1])
    if sh == th and sw == tw:
        return arr
    if nearest:
        ys = np.minimum(sh - 1, ((np.arange(th, dtype=np.int64) * sh) // th)).astype(np.intp)
        xs = np.minimum(sw - 1, ((np.arange(tw, dtype=np.int64) * sw) // tw)).astype(np.intp)
        return np.ascontiguousarray(arr[np.ix_(ys, xs)])
    return np.clip(_resize_bilinear(arr.astype(np.float32), th, tw) + 0.5, 0.0, 255.0).astype(np.uint8)


def _letterbox_rgba(rgba, target_w, target_h, *, nearest=False, bg=SHEET_BG):
    """Resize ``rgba`` preserving exact aspect ratio, centered inside ``(target_w, target_h)``."""
    import numpy as np
    arr = np.asarray(rgba, dtype=np.uint8)
    sh, sw, tw, th = int(arr.shape[0]), int(arr.shape[1]), max(1, int(target_w)), max(1, int(target_h))
    if sh == th and sw == tw:
        return arr, [0, 0, tw, th]
    scale = min(tw / float(max(1, sw)), th / float(max(1, sh)))
    nw, nh = max(1, min(tw, int(round(sw * scale)))), max(1, min(th, int(round(sh * scale))))
    resized = _resize_rgba_u8(arr, nh, nw, nearest=nearest)
    if nw == tw and nh == th:
        return resized, [0, 0, tw, th]
    canvas = np.full((th, tw, 4), bg, dtype=np.uint8)
    canvas[..., 3] = 255
    ox, oy = (tw - nw) // 2, (th - nh) // 2
    canvas[oy:oy + nh, ox:ox + nw] = resized
    return canvas, [ox, oy, ox + nw, oy + nh]


def _draw_hotspot_overlays(img, hotspots, *, prefix="", thickness=2, brackets=False):
    h, w = int(img.shape[0]), int(img.shape[1])
    for hs in hotspots:
        l, t, r, b = hs["region"]
        x0, y0, x1, y1 = int(round(l * w)), int(round(t * h)), int(round(r * w)) - 1, int(round(b * h)) - 1
        col = (255, 86, 62) if hs["rank"] == 1 else (255, 220, 68)
        (_draw_corner_brackets if brackets else _draw_rect)(img, x0, y0, x1, y1, col, thickness=thickness)
        tag = f"{prefix}#{hs['rank']}" if prefix else f"#{hs['rank']}"
        by = y0 - 13 if y0 >= 14 else min(max(2, y0 + 2), max(2, h - 13))
        draw_badge(img, tag, x0 + 2, by, fg=col)


def compute_diff_heatmap(before_rgba, after_rgba, *, threshold=DEFAULT_DIFF_THRESHOLD,
                         draw_boxes=True, label="DIFF", valid_mask=None, box_prefix=""):
    """Compute false-color diff heatmap + scalar diff stats + deterministic top-3 hotspots."""
    import numpy as np
    from .view_diag_math import detect_hotspots

    after = np.asarray(after_rgba, dtype=np.uint8)
    h, w = int(after.shape[0]), int(after.shape[1])
    before = _resize_rgba_u8(np.asarray(before_rgba, dtype=np.uint8), h, w)
    delta = np.abs(after[..., :3].astype(np.int16) - before[..., :3].astype(np.int16))
    max_ch = delta.max(axis=2).astype(np.uint8)
    vm = np.asarray(valid_mask, dtype=bool) if valid_mask is not None else None
    alpha_masked = vm is not None and vm.shape == (h, w)
    if alpha_masked:
        max_ch = np.where(vm, max_ch, np.uint8(0))
        compared_px = int(np.count_nonzero(vm))
    else:
        vm, compared_px = None, h * w

    changed_mask = max_ch > int(threshold)
    changed_px = int(np.count_nonzero(changed_mask))
    changed_pct = round(100.0 * changed_px / float(max(1, compared_px)), 3)
    if alpha_masked and compared_px == 0:
        mean_abs, max_abs, p95_abs = 0.0, 0, 0.0
    elif alpha_masked and compared_px > 0:
        valid_mc = max_ch[vm]
        mean_abs, max_abs, p95_abs = round(float(delta[vm].mean()), 3), int(valid_mc.max()), round(float(np.percentile(valid_mc, 95)), 2)
    else:
        mean_abs = round(float(delta.mean()), 3)
        max_abs = int(max_ch.max()) if max_ch.size else 0
        p95_abs = round(float(np.percentile(max_ch, 95)), 2) if max_ch.size else 0.0

    changed_region = None
    if changed_px > 0:
        ys, xs = np.nonzero(changed_mask)
        changed_region = [round(int(xs.min()) / float(w), 4), round(int(ys.min()) / float(h), 4),
                          round((int(xs.max()) + 1) / float(w), 4), round((int(ys.max()) + 1) / float(h), 4)]
    hotspots = detect_hotspots(max_ch, threshold=threshold)
    eff = np.maximum(0.0, max_ch.astype(np.float32) - float(threshold)) / max(1.0, 255.0 - float(threshold))
    norm = np.power(np.clip(eff * 1.65, 0.0, 1.0), 0.65)
    luma = (0.2126 * after[..., 0] + 0.7152 * after[..., 1] + 0.0722 * after[..., 2]).astype(np.float32)
    blend = np.clip(0.32 + 0.68 * norm, 0.32, 1.0)[..., None]
    out = np.empty((h, w, 4), dtype=np.uint8)
    out[..., :3] = np.clip(turbo_rgb(norm).astype(np.float32) * blend + luma[..., None] * (1.0 - blend) + 0.5, 0.0, 255.0).astype(np.uint8)
    if alpha_masked:
        out[~vm, :3] = (luma[~vm, None] * 0.35 + 12.0).astype(np.uint8)
    out[..., 3] = 255
    if draw_boxes:
        _draw_hotspot_overlays(out, hotspots, prefix=box_prefix)
    if label:
        draw_badge(out, f"{label} {changed_pct:.1f}%", 4, 4, fg=(255, 235, 130))
    stats = {"identical": (changed_px == 0 and max_abs == 0 and compared_px > 0), "changed_pixels": changed_px, "changed_pct": changed_pct,
             "mean_abs_diff": mean_abs, "p95_abs_diff": p95_abs, "max_abs_diff": max_abs, "threshold": int(threshold),
             "metric_space": "SRGB_U8_MAX_CHANNEL", "compared_pixels": compared_px, "saturation_delta": 157}
    if alpha_masked:
        stats["alpha_masked"] = True
        if compared_px == 0:
            stats["no_opaque_pixels"] = True
    if changed_region is not None:
        stats["changed_region"] = changed_region
    return out, stats, hotspots


def compute_silhouette_diff(before_rgba, after_rgba, *, draw_boxes=True, box_prefix=""):
    """Compare two binary silhouette masks: directional overlap visual + IoU/area/centroid telemetry + hotspots."""
    import numpy as np
    from .view_diag_math import detect_hotspots

    after = np.asarray(after_rgba, dtype=np.uint8)
    h, w = int(after.shape[0]), int(after.shape[1])
    before = _resize_rgba_u8(np.asarray(before_rgba, dtype=np.uint8), h, w, nearest=True)
    m_bef, m_aft = before[..., 0] >= 128, after[..., 0] >= 128
    inter, union, added, removed = m_bef & m_aft, m_bef | m_aft, m_aft & ~m_bef, m_bef & ~m_aft
    inter_px, union_px = int(np.count_nonzero(inter)), int(np.count_nonzero(union))
    bef_px, aft_px, add_px, rem_px = int(np.count_nonzero(m_bef)), int(np.count_nonzero(m_aft)), int(np.count_nonzero(added)), int(np.count_nonzero(removed))
    changed_px = add_px + rem_px
    iou = round(1.0 if union_px == 0 else inter_px / float(union_px), 4)
    changed_pct = round(100.0 * changed_px / float(max(1, h * w)), 3)
    shift = [0.0, 0.0]
    if bef_px > 0 and aft_px > 0:
        by, bx = np.nonzero(m_bef)
        ay, ax = np.nonzero(m_aft)
        shift = [round(float(ax.mean() - bx.mean()), 2), round(float(ay.mean() - by.mean()), 2)]
    out = np.full((h, w, 4), (14, 16, 22, 255), dtype=np.uint8)
    out[inter, :3], out[added, :3], out[removed, :3] = (238, 242, 248), (32, 225, 255), (255, 76, 68)
    hotspots = detect_hotspots(((added | removed).astype(np.uint8)) * np.uint8(255), threshold=DEFAULT_DIFF_THRESHOLD)
    if draw_boxes:
        _draw_hotspot_overlays(out, hotspots, prefix=box_prefix, brackets=True)
    stats = {"identical": changed_px == 0, "changed_pixels": changed_px, "changed_pct": changed_pct,
             "mean_abs_diff": round(255.0 * changed_px / float(max(1, h * w)), 3),
             "p95_abs_diff": 255.0 if changed_pct >= 5.0 else 0.0, "max_abs_diff": 255 if changed_px else 0,
             "threshold": DEFAULT_DIFF_THRESHOLD, "metric_space": "BINARY_SILHOUETTE_XOR", "compared_pixels": h * w}
    sil_diff = {"iou": iou, "before_area_px": bef_px, "after_area_px": aft_px, "added_px": add_px,
                "removed_px": rem_px, "area_delta_px": aft_px - bef_px, "centroid_shift_px": shift,
                "legend": "white=match cyan=added red=removed"}
    return out, stats, hotspots, sil_diff


def _compose_strip_panels(panels, w, h, *, nearest=False, max_delta=None, post_draw=None):
    """Shared bounded horizontal strip composer with adaptive scalable headers and optional Turbo legend."""
    import numpy as np
    from .view_diag_math import _fit_panel_dims

    cols = len(panels)
    hh_est = header_height_for(w, cols * w)
    tw, th = _fit_panel_dims(w, h, cols, 1, gap=SHEET_GAP, header_h=hh_est)
    total_w = cols * tw + SHEET_GAP * (cols - 1)
    sc, hh = header_scale_for(tw, total_w), header_height_for(tw, total_w)
    tw, th = _fit_panel_dims(tw, th, cols, 1, gap=SHEET_GAP, header_h=hh)
    total_w = cols * tw + SHEET_GAP * (cols - 1)
    canvas = np.full((th + hh, total_w, 4), SHEET_BG, dtype=np.uint8)
    canvas[:hh, :, :3] = SHEET_HDR_BG
    canvas[..., 3] = 255
    ty = max(0, (hh - (7 * sc + 4 * sc)) // 2)
    for idx, (lbl, arr, fg, show_bar, draw_flag) in enumerate(panels):
        tile = _resize_rgba_u8(arr, th, tw, nearest=nearest).copy()
        if draw_flag and post_draw is not None:
            post_draw(tile)
        left, right_edge = idx * (tw + SHEET_GAP), idx * (tw + SHEET_GAP) + tw - 2
        if show_bar and max_delta is not None:
            right_edge = draw_turbo_colorbar(canvas, right_edge, 0, hh, max_delta=max_delta, scale=sc)
        if lbl:
            draw_badge(canvas, lbl, left + 3, ty, fg=fg, bg=None, scale=sc, max_w=max(20, right_edge - left - 4))
        canvas[hh:hh + th, left:left + tw] = tile
    return canvas


def compose_before_after(before_rgba, after_rgba, *, mode="STRIP",
                         label_before="BEFORE", label_after="AFTER", label_diff="DIFF",
                         is_silhouette=False, status_tag=""):
    """Build a HEATMAP, PAIR (Before|After), or STRIP (Before|After|Diff) diagnostic PNG with legend."""
    import numpy as np
    after = np.asarray(after_rgba, dtype=np.uint8)
    h, w = int(after.shape[0]), int(after.shape[1])
    before = _resize_rgba_u8(np.asarray(before_rgba, dtype=np.uint8), h, w, nearest=is_silhouette)
    mode_u = str(mode or "STRIP").upper()
    sil_diff = None
    if is_silhouette:
        heatmap, stats, hotspots, sil_diff = compute_silhouette_diff(before, after, draw_boxes=True)
    else:
        heatmap, stats, hotspots = compute_diff_heatmap(before, after, draw_boxes=True, label="")
    diff_hdr = f"{label_diff} IOU {sil_diff['iou']:.2f}" if sil_diff else f"{label_diff} {stats['changed_pct']:.1f}%"
    if status_tag:
        diff_hdr = f"{diff_hdr} | {status_tag}"
    if mode_u == "HEATMAP":
        panels = [(diff_hdr, heatmap, (255, 235, 130), not is_silhouette, False)]
    else:
        aft_lbl = f"{label_after} | {status_tag}" if (status_tag and mode_u == "PAIR") else label_after
        panels = [(label_before, before, (235, 242, 255), False, False),
                  (aft_lbl, after, (235, 242, 255), False, False)]
        if mode_u == "STRIP":
            panels.append((diff_hdr, heatmap, (255, 235, 130), not is_silhouette, False))
    canvas = _compose_strip_panels(panels, w, h, nearest=is_silhouette, max_delta=stats["max_abs_diff"])
    return (canvas, stats, hotspots, sil_diff) if is_silhouette else (canvas, stats, hotspots)


def compose_contact_sheet(labeled_tiles, *, nearest=False, tile_meta=None):
    """Pack 2..12 ``(label, rgba_u8)`` tiles into an aspect-preserving labeled contact sheet."""
    import numpy as np
    from .view_diag_math import _fit_panel_dims, sheet_grid

    count = len(labeled_tiles)
    cols, rows = sheet_grid(count)
    base_h, base_w = max(int(t[1].shape[0]) for t in labeled_tiles), max(int(t[1].shape[1]) for t in labeled_tiles)
    hh_est = header_height_for(base_w, cols * base_w)
    tw, th = _fit_panel_dims(base_w, base_h, cols, rows, gap=SHEET_GAP, header_h=hh_est)
    total_w = cols * tw + SHEET_GAP * (cols - 1)
    sc, hh = header_scale_for(tw, total_w), header_height_for(tw, total_w)
    tw, th = _fit_panel_dims(tw, th, cols, rows, gap=SHEET_GAP, header_h=hh)
    cell_h = th + hh
    sheet = np.full((rows * cell_h + SHEET_GAP * (rows - 1), cols * tw + SHEET_GAP * (cols - 1), 4), SHEET_BG, dtype=np.uint8)
    sheet[..., 3] = 255
    rects, content_rects = [], []
    ty_off = max(0, (hh - (7 * sc + 4 * sc)) // 2)
    metas = list(tile_meta) if tile_meta is not None else [None] * count
    for idx, (lbl, arr) in enumerate(labeled_tiles):
        tile, inner = _letterbox_rgba(arr, tw, th, nearest=nearest, bg=SHEET_BG)
        r, c = divmod(idx, cols)
        y0, x0 = r * (cell_h + SHEET_GAP), c * (tw + SHEET_GAP)
        sheet[y0:y0 + hh, x0:x0 + tw, :3] = SHEET_HDR_BG
        right_edge = x0 + tw - 2
        meta = metas[idx] if idx < len(metas) and isinstance(metas[idx], dict) else {}
        if meta.get("colorbar_max") is not None:
            need_w = (len(str(lbl or "")) * 6 + 14) if lbl else 0
            right_edge = draw_turbo_colorbar(sheet, right_edge, y0, hh, max_delta=meta["colorbar_max"],
                                             scale=sc, min_label_w=x0 + need_w)
        if lbl:
            draw_badge(sheet, lbl, x0 + 3, y0 + ty_off, fg=meta.get("fg") or (235, 242, 255),
                       bg=None, scale=sc, max_w=max(20, right_edge - x0 - 4))
        sheet[y0 + hh:y0 + hh + th, x0:x0 + tw] = tile
        rects.append([x0, y0 + hh, x0 + tw, y0 + hh + th])
        content_rects.append([x0 + inner[0], y0 + hh + inner[1], x0 + inner[2], y0 + hh + inner[3]])
    return sheet, {"columns": cols, "rows": rows, "tile_size": [tw, th], "header_h": hh,
                   "rects": rects, "content_rects": content_rects}


def crop_hotspot_panel(after_rgba, hotspots, *, before_rgba=None, heatmap_rgba=None,
                       rank=1, pad=0.10, upscale_target=384, single_panel=False,
                       nearest=False, label_before="BEFORE", label_after="AFTER", label_diff="DIFF",
                       max_delta=None):
    """Magnify hotspot ``rank`` (1-based) with crisp post-upscale corner brackets; returns ``(rgba_u8, crop_meta)``."""
    import numpy as np
    after = np.asarray(after_rgba, dtype=np.uint8)
    h, w = int(after.shape[0]), int(after.shape[1])
    if not hotspots:
        return after, {"cropped": False, "reason": "no_significant_difference"}
    req_rank = int(rank)
    chosen = next((hs for hs in hotspots if hs.get("rank") == req_rank), None)
    if chosen is None:
        return after, {"cropped": False, "reason": "rank_unavailable",
                       "requested_rank": req_rank, "available_ranks": len(hotspots)}
    l0, t0, r0, b0 = chosen["region"]
    pad_f = max(0.0, min(0.45, float(pad)))
    min_w, min_h = min(16, w), min(16, h)
    x0 = max(0, min(w - min_w, int(math.floor(max(0.0, l0 - pad_f) * w))))
    y0 = max(0, min(h - min_h, int(math.floor(max(0.0, t0 - pad_f) * h))))
    x1 = max(x0 + min_w, min(w, int(math.ceil(min(1.0, r0 + pad_f) * w))))
    y1 = max(y0 + min_h, min(h, int(math.ceil(min(1.0, b0 + pad_f) * h))))
    cw, ch = max(1, x1 - x0), max(1, y1 - y0)
    scale = min(4.0, max(1.0, float(upscale_target) / float(max(cw, ch))))
    tw, th = max(cw, int(round(cw * scale))), max(ch, int(round(ch * scale)))

    def _crop_up(arr):
        src = _resize_rgba_u8(np.asarray(arr, dtype=np.uint8), h, w, nearest=nearest)
        return _resize_rgba_u8(np.ascontiguousarray(src[y0:y1, x0:x1]), th, tw, nearest=nearest)

    def _draw_crisp_hs(tile_img):
        th_i, tw_i = int(tile_img.shape[0]), int(tile_img.shape[1])
        hx0, hy0 = int(round((l0 * w - x0) * tw_i / float(cw))), int(round((t0 * h - y0) * th_i / float(ch)))
        hx1, hy1 = int(round((r0 * w - x0) * tw_i / float(cw))) - 1, int(round((b0 * h - y0) * th_i / float(ch))) - 1
        _draw_corner_brackets(tile_img, hx0, hy0, hx1, hy1, (255, 86, 62), thickness=2)

    after_crop = _crop_up(after)
    if single_panel:
        out = (_crop_up(heatmap_rgba) if heatmap_rgba is not None else after_crop).copy()
        _draw_crisp_hs(out)
    elif before_rgba is not None:
        panels = [(f"{label_before} #{chosen['rank']}", _crop_up(before_rgba), (255, 235, 130), False, False),
                  (f"{label_after} #{chosen['rank']}", after_crop, (255, 235, 130), False, True)]
        if heatmap_rgba is not None:
            panels.append((f"{label_diff} #{chosen['rank']}", _crop_up(heatmap_rgba), (255, 235, 130), not nearest, True))
        out = _compose_strip_panels(panels, tw, th, nearest=nearest, max_delta=max_delta, post_draw=_draw_crisp_hs)
    else:
        out = after_crop.copy()
        _draw_crisp_hs(out)
        draw_badge(out, f"HOTSPOT #{chosen['rank']}", 4, 4, fg=(255, 235, 130), scale=header_scale_for(tw, tw))
    return out, {"cropped": True, "hotspot_rank": chosen["rank"],
                 "region": [round(x0 / float(w), 4), round(y0 / float(h), 4), round(x1 / float(w), 4), round(y1 / float(h), 4)],
                 "source_px": [x0, y0, x1, y1], "score": chosen.get("score"), "peak_delta": chosen.get("peak_delta")}


def silhouette_picture(mask):
    """Turn a boolean ``(H, W)`` top-down mask into pure B&W bottom-up RGBA bytes and silhouette facts."""
    import numpy as np
    m = np.asarray(mask, dtype=bool)
    h, w = int(m.shape[0]), int(m.shape[1])
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[m, :3] = 255
    rgba[..., 3] = 255
    area = int(np.count_nonzero(m))
    facts = {"area_px": area, "foreground_share": round(area / float(max(1, h * w)), 4),
             "touches_border": bool(m[0].any() or m[-1].any() or m[:, 0].any() or m[:, -1].any()) if area else False}
    if area:
        ys, xs = np.nonzero(m)
        facts["bbox_px"] = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
        facts["centroid_px"] = [round(float(xs.mean()), 2), round(float(ys.mean()), 2)]
    return rgba[::-1].tobytes(), facts
