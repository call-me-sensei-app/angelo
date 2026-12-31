# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python grid layout, aspect-preserving image fit, flip/zoom UVs & hit-testing (NO_NUMPY_OK)."""

GRID_DIMS = {
    "1X1": (1, 1),
    "2X1": (2, 1),
    "2X2": (2, 2),
    "3X3": (3, 3),
}

HEADER_H = 30.0
FOOTER_H = 26.0
SCRUB_H = 12.0
CELL_PAD = 4.0


def grid_dims(grid_mode):
    return GRID_DIMS.get(str(grid_mode or "2X2").upper(), (2, 2))


def deck_pixel_rect(overlay_rect_norm, region_w, region_h, scale=1.0):
    """Convert normalized ``[x, y, w, h]`` deck rect to clamped viewport pixel ``(x, y, w, h)``."""
    rw = max(160.0, float(region_w))
    rh = max(160.0, float(region_h))
    min_w = min(rw - 16.0, 260.0 * scale)
    min_h = min(rh - 16.0, 200.0 * scale)
    nx, ny, nw, nh = (float(v) for v in overlay_rect_norm)
    w = max(min_w, min(rw - 16.0, nw * rw))
    h = max(min_h, min(rh - 16.0, nh * rh))
    x = max(8.0, min(rw - w - 8.0, nx * rw))
    y = max(8.0, min(rh - h - 8.0, ny * rh))
    return (x, y, w, h)


def scrub_bar_rect(deck_rect, scale=1.0):
    """Return ``(x, y, w, h)`` of the selected-cell A-B scrub strip directly above the footer."""
    dx, dy, dw, _dh = deck_rect
    ftr = FOOTER_H * scale
    pad = CELL_PAD * scale
    return (dx + pad, dy + ftr + 1.0, max(16.0, dw - 2.0 * pad), SCRUB_H * scale)


def compute_grid_cells(deck_rect, grid_mode, scale=1.0):
    """Return list of cell rectangles ``(cx, cy, cw, ch)`` in top-to-bottom, left-to-right order."""
    dx, dy, dw, dh = deck_rect
    hdr = HEADER_H * scale
    ftr = FOOTER_H * scale
    scr = SCRUB_H * scale
    pad = CELL_PAD * scale
    cols, rows = grid_dims(grid_mode)
    inner_x = dx + pad
    inner_y = dy + ftr + scr + pad
    inner_w = max(16.0, dw - 2.0 * pad)
    inner_h = max(16.0, dh - hdr - ftr - scr - 2.0 * pad)
    cell_w = max(8.0, (inner_w - pad * (cols - 1)) / cols)
    cell_h = max(8.0, (inner_h - pad * (rows - 1)) / rows)
    cells = []
    for r in range(rows):
        # Row 0 at the top of the deck in Blender bottom-left pixel coordinates.
        cy = inner_y + (rows - 1 - r) * (cell_h + pad)
        for c in range(cols):
            cx = inner_x + c * (cell_w + pad)
            cells.append((cx, cy, cell_w, cell_h))
    return cells


def fit_picture_rect(cell_rect, img_w, img_h, *, zoom=1.0, pan_xy=(0.0, 0.0)):
    """Compute aspect-preserving picture rect ``(px, py, pw, ph)`` inside ``cell_rect`` with zoom & pan."""
    cx, cy, cw, ch = cell_rect
    iw = max(1.0, float(img_w or 1))
    ih = max(1.0, float(img_h or 1))
    z = max(0.25, min(8.0, float(zoom or 1.0)))
    scale_fit = min(cw / iw, ch / ih) * z
    pw = iw * scale_fit
    ph = ih * scale_fit
    px = cx + 0.5 * (cw - pw) + float(pan_xy[0]) * cw
    py = cy + 0.5 * (ch - ph) + float(pan_xy[1]) * ch
    return (px, py, pw, ph)


def picture_uv_quad(*, flip_h=False, flip_v=False):
    """Return quad UVs ``(bl, br, tr, tl)`` applying horizontal/vertical flip cleanly on GPU."""
    u0, u1 = (1.0, 0.0) if flip_h else (0.0, 1.0)
    v0, v1 = (1.0, 0.0) if flip_v else (0.0, 1.0)
    return ((u0, v0), (u1, v0), (u1, v1), (u0, v1))


def pixel_to_unflipped_norm(mx, my, pic_rect, *, flip_h=False, flip_v=False):
    """Convert viewport pixel ``(mx, my)`` to unflipped ``[0, 1]`` normalized picture coordinates."""
    px, py, pw, ph = pic_rect
    if pw <= 1e-6 or ph <= 1e-6:
        return None
    u = (float(mx) - px) / pw
    v = (float(my) - py) / ph
    if u < 0.0 or u > 1.0 or v < 0.0 or v > 1.0:
        return None
    if flip_h:
        u = 1.0 - u
    if flip_v:
        v = 1.0 - v
    return (max(0.0, min(1.0, u)), max(0.0, min(1.0, v)))


def unflipped_norm_to_pixel(u, v, pic_rect, *, flip_h=False, flip_v=False):
    """Project unflipped normalized ``(u, v)`` into viewport pixel coordinates honoring current flips."""
    px, py, pw, ph = pic_rect
    uu = (1.0 - float(u)) if flip_h else float(u)
    vv = (1.0 - float(v)) if flip_v else float(v)
    return (px + uu * pw, py + vv * ph)


def point_in_rect(mx, my, rect):
    rx, ry, rw, rh = rect
    return rx <= mx <= rx + rw and ry <= my <= ry + rh


def hit_test_deck(mx, my, deck_rect, cells, scale=1.0, *, rtl=False):
    """Hit-test deck chrome (header drag, resize corner, footer controls, or grid cell index)."""
    if not point_in_rect(mx, my, deck_rect):
        return ("OUTSIDE", None)
    dx, dy, dw, dh = deck_rect
    hdr = HEADER_H * scale
    ftr = FOOTER_H * scale
    resize_sz = 14.0 * scale
    if mx >= dx + dw - resize_sz and my <= dy + resize_sz:
        return ("RESIZE", None)
    if my >= dy + dh - hdr:
        # Close button sits on top-right in LTR, top-left in RTL.
        if (mx <= dx + hdr) if rtl else (mx >= dx + dw - hdr):
            return ("CLOSE", None)
        return ("HEADER", None)
    if my <= dy + ftr:
        t = (mx - dx) / max(dw, 1.0)
        return ("FOOTER", (1.0 - t) if rtl else t)
    srect = scrub_bar_rect(deck_rect, scale=scale)
    if point_in_rect(mx, my, srect):
        sx, _sy, sw, _sh = srect
        t = max(0.0, min(1.0, (mx - sx) / max(sw, 1.0)))
        return ("SCRUB", (1.0 - t) if rtl else t)
    for idx, cell in enumerate(cells):
        if point_in_rect(mx, my, cell):
            return ("CELL", idx)
    return ("BACKGROUND", None)
