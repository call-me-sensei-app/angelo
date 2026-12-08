# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The window's own tooltip for a canvas control. A region renews it on each draw while hovered."""

last = None   # (message, anchor in window device pixels) last handed to a window's tooltip; fixtures.


def _row_budget(window):
    """Upper bound on rows that can fit the window vertically, so overtall text stops wrapping early."""
    height = getattr(window, "height", 0) or 0
    if height <= 0:
        return None
    read_style = getattr(window, "tooltip_font_style", None)
    try:
        points = read_style()[0] if read_style is not None else 0
    except (AttributeError, IndexError, RuntimeError, TypeError, ValueError):
        points = 0
    if points <= 0:
        points = 11.0
    # Native tooltip_create_from_text caps at (window_px_y - 2*pad_y) / lineh; 4 * height / points stays
    # strictly above any real native row capacity across Blender's ui_scale range while bounding huge text.
    return max(1, int(height * 4 / max(1.0, points)))


def _rows(window, message):
    from itertools import islice
    from . import rtl_text, text_layout

    _, limit = window.tooltip_measure("")
    if limit <= 0:
        return None

    def measure(row):
        return window.tooltip_measure(row)[0]

    if (rtl_text.has_rtl(message) or rtl_text.source_record(message) is not None
            or rtl_text.strip_isolates(message) != message):
        rows = rtl_text.iter_rows_to_visual(message, measure, limit)
    else:
        rows = (row for row, _ in text_layout.ltr_row_slices(message, measure, limit))
    budget = _row_budget(window)
    non_empty = (row for row in rows if row)
    collected = list(islice(non_empty, None if budget is None else budget + 1))
    if not collected or (budget is not None and len(collected) > budget):
        return None
    # A whole cluster can be wider than an exceptionally narrow window. Keep the canvas fallback in that case.
    return "\n".join(collected) if all(measure(row) <= limit for row in collected) else None


def window_tip(window, rect, message, immediate=False):
    """Request a hovered control's tooltip at `rect` (x, y, width, height in window device pixels).

    Break the logical message to the native tooltip font and width. Pass its visual rows for drawing as given.
    Call on each draw while hovered. Empty text withdraws the matching tip. `immediate` skips Blender's delay.
    Return False if the native path is unavailable or explicitly refuses the request.
    """
    return _request(window, rect, message, immediate) is not None


def _request(window, rect, message, immediate):
    """Return the prepared request once the native window has accepted it."""
    global last
    from .canvas_rtl import pixels

    request = getattr(window, "tooltip_request", None)
    if request is None or (message and not hasattr(window, "tooltip_measure")):
        return None
    box = pixels(*rect)
    try:
        text = _rows(window, message) if message else ""
        if text is None or request(text=text, rect=box, immediate=immediate) is False:
            return None
    except (PermissionError, ReferenceError, RuntimeError, TypeError, ValueError) as error:
        print("Angelo: window tooltip:", error)
        return None
    last = (message, box) if text else None
    return text, box, immediate


def _draw_region():
    try:
        import bpy
        import gpu
        region = bpy.context.region
        if region is not None:
            return region, bpy.context.window, gpu.matrix.get_model_view_matrix()
    except (AttributeError, ImportError):
        pass
    return None, None, None


def _layout_size(region, matrix):
    # A canvas scales and can mirror its axes. Its origin need not be the region's origin.
    sx, sy = abs(matrix[0][0]), abs(matrix[1][1])
    return (region.width / sx, region.height / sy) if sx and sy else (None, None)


def layout_size():
    """The current region's width and height in the canvas's layout units."""
    region, _, matrix = _draw_region()
    return _layout_size(region, matrix) if region is not None else (None, None)


def in_window(rect, message, width, height):
    """Hand off a layout anchor using its live region transform. Return the accepted request, if any."""
    region, window, matrix = _draw_region()
    if region is None or window is None:
        return None
    if round(width * abs(matrix[0][0])) != region.width \
            or (height is not None and round(height * abs(matrix[1][1])) != region.height):
        return None
    try:
        from mathutils import Vector
    except ImportError:
        return None
    x, y, w, h = rect
    corners = [matrix @ Vector((cx, cy, 0.0, 1.0)) for cx in (x, x + w) for cy in (y, y + h)]
    xs, ys = zip(*((corner[0], corner[1]) for corner in corners))
    left, bottom = min(xs), min(ys)
    return _request(window, (region.x + left, region.y + bottom, max(xs) - left, max(ys) - bottom), message, True)


def _frame_context(context):
    window, region, prefs = context.window, context.region, context.preferences
    system, view = prefs.system, prefs.view
    # These settings affect the native font's advances or the line height used for horizontal padding.
    read_style = getattr(window, "tooltip_font_style", None)
    if read_style is None:
        font = prefs.ui_styles[0].tooltip
        style = (font.points, font.character_weight)
    else:
        style = tuple(read_style())
    font_revision = (style, view.font_path_ui, view.text_hinting,
                     view.use_text_antialiasing, view.use_text_render_subpixelaa, view.language)
    return (window.as_pointer(), window.width, window.height, region.as_pointer(), region.x, region.y,
            system.dpi, system.pixel_size, system.ui_scale, font_revision)


def for_frame(request):
    """Keep the prepared rows and their draw context with a cached chat frame."""
    import bpy
    return _frame_context(bpy.context), request


def renew(kept):
    """Renew from the same draw context. A changed context needs layout, and RNA rechecks the live pointer."""
    import bpy
    owner, (text, box, immediate) = kept
    try:
        return _frame_context(bpy.context) == owner and bpy.context.window.tooltip_request(
            text=text, rect=box, immediate=immediate) is not False
    except (AttributeError, PermissionError, ReferenceError, RuntimeError, TypeError, ValueError) as error:
        print("Angelo: window tooltip:", error)
        return False
