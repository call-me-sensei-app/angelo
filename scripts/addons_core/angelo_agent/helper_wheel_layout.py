# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fit the radial wheel, compact choices or a refusal hint within the owning viewport."""

from math import hypot

from . import helper_wheel_spec as spec

HINT_GAP = 12
MARGIN = 8
HORIZONTAL_BARS = frozenset({'HEADER', 'TOOL_HEADER', 'ASSET_SHELF', 'ASSET_SHELF_HEADER', 'FOOTER', 'HUD'})
VERTICAL_BARS = frozenset({'TOOLS', 'UI'})


def safe_bounds(area, region):
    """Viewport pixels left after the overlapping headers, shelf, redo panel and sidebars."""
    left, bottom, right, top = 0, 0, region.width, region.height
    for other in area.regions:
        if other.width <= 1 or other.height <= 1:
            continue
        x, y = other.x - region.x, other.y - region.y
        end_x, end_y = x + other.width, y + other.height
        if end_y <= 0 or y >= region.height or end_x <= 0 or x >= region.width:
            continue
        if other.type in HORIZONTAL_BARS:
            if y + end_y < region.height:
                bottom = max(bottom, end_y)
            else:
                top = min(top, y)
        elif other.type in VERTICAL_BARS:
            if x + end_x < region.width:
                left = max(left, end_x)
            else:
                right = min(right, x)
    return left, bottom, right, top


def _clamp(value, low, high):
    return min(max(value, low), high)


def _hint_height(scale):
    return (spec.HINT_LINES * spec.HINT_SIZE * 1.4 + 12) * scale


def _radial(wheel, scale, measure, centre, bounds):
    left, bottom, right, top = bounds
    cx, cy = centre
    pills = spec.layout(wheel, (0, 0), scale, measure)
    title_half = (measure(wheel.title, spec.HINT_SIZE * scale) + 16 * scale) / 2
    half_hub = (spec.HUB / 2 + 2) * scale
    low_x = min(-title_half, -half_hub, *(p.rect[0] for p in pills))
    high_x = max(title_half, half_hub, *(p.rect[0] + p.rect[2] for p in pills))
    low_y = min((-spec.HUB / 2 - 27) * scale, *(p.rect[1] for p in pills))
    high_y = max(half_hub, *(p.rect[1] + p.rect[3] for p in pills))
    reserve = _hint_height(scale) + HINT_GAP * scale
    if high_x - low_x > right - left or high_y - low_y + reserve > top - bottom:
        return None
    cx = _clamp(cx, left - low_x, right - high_x)
    below = _clamp(cy, bottom - low_y + reserve, top - high_y)
    above = _clamp(cy, bottom - low_y, top - high_y - reserve)
    hint_above = abs(cy - above) < abs(cy - below)
    cy = above if hint_above else below
    hint_edge = cy + (high_y + HINT_GAP * scale if hint_above else low_y - HINT_GAP * scale)
    placed = [pill._replace(rect=(pill.rect[0] + cx, pill.rect[1] + cy, *pill.rect[2:])) for pill in pills]
    return {"layout": "radial", "centre": (cx, cy), "pills": placed,
            "hint_above": hint_above, "hint_edge": hint_edge}


def _compact(wheel, scale, measure, centre, bounds):
    left, bottom, right, top = bounds
    widths = spec.pill_widths(wheel, scale, measure)
    height, gap = spec.PILL_HEIGHT * scale, spec.GAP * scale
    # Pack the numbered choices into rows, keeping full labels and their keyboard order.
    rows, width = [[]], 0.0
    for index, pill_width in enumerate(widths):
        if pill_width > right - left:
            return None
        if rows[-1] and width + gap + pill_width > right - left:
            rows.append([])
            width = 0.0
        width += (gap if rows[-1] else 0.0) + pill_width
        rows[-1].append(index)
    reserve = _hint_height(scale) + HINT_GAP * scale
    choices_height = len(rows) * (height + gap) - gap
    if choices_height + reserve > top - bottom:
        return None
    low = _clamp(centre[1] - choices_height / 2, bottom + reserve, top - choices_height)
    cy = low + choices_height / 2
    pills = []
    y = low + choices_height - height
    for row in rows:
        row_width = sum(widths[index] for index in row) + gap * (len(row) - 1)
        x = _clamp(centre[0] - row_width / 2, left, right - row_width)
        for index in row:
            pills.append(spec.Pill(index, (x, y, widths[index], height), 0.0))
            x += widths[index] + gap
        y -= height + gap
    return {"layout": "compact", "centre": (centre[0], cy), "pills": pills,
            "hint_above": False, "hint_edge": low - HINT_GAP * scale}


def place(wheel, centre, scale, measure, safe):
    """Return a drawable layout, or None when even the refusal hint needs a Blender report."""
    margin = max(MARGIN, 3 * scale)
    left, bottom, right, top = bounds = (safe[0] + margin, safe[1] + margin, safe[2] - margin, safe[3] - margin)
    minimum = scale * spec.MIN_SCALE
    fit = None
    while right - left >= 48 * scale:
        fit = _radial(wheel, scale, measure, centre, bounds)
        if fit is not None or scale <= minimum:
            break
        scale = max(minimum, scale * 0.9)
    if fit is None:
        scale = minimum
        centre = (_clamp(centre[0], left, right), _clamp(centre[1], bottom, top))
        fit = _compact(wheel, scale, measure, centre, bounds)
    if fit is None:
        if right - left < 48 * scale or top - bottom < _hint_height(scale):
            return None
        fit = {"layout": "refusal", "centre": ((left + right) / 2, (bottom + top) / 2),
               "pills": [], "hint_above": False, "hint_edge": (bottom + top + _hint_height(scale)) / 2}
    return dict(fit, scale=scale, hint_limits=(left, right))


def growth(progress):
    return 0.9 + 0.1 * progress


def pill_rect(state, pill, progress):
    x, y, width, height = pill.rect
    if state["layout"] == "radial":
        cx, cy = state["centre"]
        fraction = growth(progress) - 1.0
        x += (x + width / 2 - cx) * fraction
        y += (y + height / 2 - cy) * fraction
    return x, y, width, height


def pick(state, point, progress=1.0):
    x, y = point
    for pill in reversed(state["pills"]):
        left, bottom, width, height = pill_rect(state, pill, progress)
        if left <= x < left + width and bottom <= y < bottom + height:
            return pill.index
    return None


def over_hub(state, point, progress):
    cx, cy = state["centre"]
    return state["layout"] == "radial" and hypot(point[0] - cx, point[1] - cy) <= (
        spec.HUB * state["scale"] * growth(progress) / 2)
