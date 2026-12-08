# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a canvas tooltip goes and whether it fits its region: pure geometry for ``canvas_controls.tip`` (split from
``canvas_controls`` by the 500-line rule; it re-exports these names)."""


def tip_rect(anchor, width, height, scale=1.0, region_width=None, region_height=None, clear_of=None):
    """Where a ``width`` x ``height`` tooltip for the control ``anchor`` goes: centred above it; near an edge,
    flush with the control's own outer edge (the send button's right edge, not the window's); always at least
    ``8 * scale`` inside the region; below the control when there is no room above. A control inside ``clear_of``
    (a card holding text, such as the composer and its placeholder) gets its tooltip above that card when there
    is room (1.0.5 review: the disabled-send reason sat on the placeholder)."""
    margin = 8 * scale
    x = anchor[0] + anchor[2] / 2 - width / 2
    if region_width:
        if x + width > region_width - margin:
            x = min(anchor[0] + anchor[2] - width, region_width - margin - width)
        elif x < margin:
            x = max(anchor[0], margin)
        x = max(margin, min(region_width - margin - width, x))
    above = y = anchor[1] + anchor[3] + 6 * scale
    if clear_of and _inside(anchor, clear_of) and y < clear_of[1] + clear_of[3]:
        y = clear_of[1] + clear_of[3] + 6 * scale
    if region_height and y + height > region_height - margin:
        below = anchor[1] - 6 * scale - height
        if below >= margin:
            y = below
        elif above + height <= region_height - margin:
            y = above
        elif clear_of is None and anchor[1] + anchor[3] / 2 > region_height / 2:
            y = margin
        else:
            y = max(margin, region_height - margin - height)
    return x, y, width, height


def _inside(rect, outer):
    cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
    return outer[0] <= cx <= outer[0] + outer[2] and outer[1] <= cy <= outer[1] + outer[3]


def tip_wrap_width(scale=1.0, region_width=None):
    """The widest a tooltip's text may run: 260 px, narrower in a narrow region so the bubble fits it (its margins and
    padding, 16 px each side). The region wins over any floor: an 80 px floor ran the bubble past an 84-unit chat's
    edge, its text cut (2.2.0, the + menu's folded-row tooltip at 1024 x 700 and Resolution Scale 4)."""
    limit = 260 * scale
    if region_width:
        limit = max(8 * scale, min(limit, region_width - 16 * scale - 16 * scale))
    return limit


def tip_row_limit(scale, region_height=None, anchor=None, keep_anchor=False):
    """How many rows a bubble may paint (None: no limit). ``keep_anchor`` keeps it on one side of an interactive
    ``anchor``: the larger of the room above and below it. ``tip_fits`` and the painter share this budget, so a tip
    the painter would shorten is never judged to fit (window tooltip r7)."""
    from math import floor
    if not region_height:
        return None
    size = round(11 * scale)
    pad, leading = 8 * scale, 4 * scale
    available = region_height - 2 * pad
    if keep_anchor and anchor is not None:
        gap = 6 * scale
        available = max(anchor[1] - gap - pad, region_height - pad - (anchor[1] + anchor[3] + gap))
    return max(0, floor((available - 2 * pad + leading) / (size + leading)))


def _tip_size(view, message, scale, region_width, region_height=None, anchor=None, keep_anchor=False):
    """``(lines, text size, padding, width, height)`` of the bubble for ``message`` (``tip_fits``). With a region
    height it wraps lazily and stops one line past what the bubble may hold (``tip_row_limit``): enough to know it
    does not fit, and a long draft is never wrapped whole for a tooltip."""
    from itertools import islice
    from .ui_kit import measure
    size = round(11 * scale)
    pad, leading = 8 * scale, 4 * scale
    room = tip_wrap_width(scale, region_width)
    limit = tip_row_limit(scale, region_height, anchor, keep_anchor)
    cap = None if limit is None else limit + 1
    stream = getattr(view, "iter_wrap", None)
    rows = (stream(message, room, size, view._font, scale=getattr(view, "_scale", 1.0)) if stream
            else view.wrap(message, room, size, view._font))
    lines = [value.rstrip() for value, _ in islice(rows, cap)]
    width = max((measure(view, line, size) for line in lines), default=0) + 2 * pad  # As drawn.
    height = len(lines) * (size + leading) + 2 * pad - leading
    return lines, size, pad, width, height


def tip_fits(view, message, scale, region_width, region_height=None, anchor=None, keep_anchor=False):
    """Whether the bubble for ``message`` fits whole and readable inside the region, its 8 px margins kept: its lines
    at least the usual 80 px wide (``tip_wrap_width``), no wider than the region leaves and no more rows than the
    painter may draw there (``tip_row_limit``, the same budget as ``canvas_controls._tip``)."""
    margin = 8 * scale
    if tip_wrap_width(scale, region_width) < 80 * scale:
        return False
    lines, _size, _pad, width, _height = _tip_size(view, message, scale, region_width, region_height, anchor,
                                                   keep_anchor)
    limit = tip_row_limit(scale, region_height, anchor, keep_anchor)
    return width <= region_width - 2 * margin and (limit is None or len(lines) <= limit)
