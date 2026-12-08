# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Draws the Quick Helpers wheel (``helper_wheel``'s state) with the card primitives (``card_view``), in the card
palette of the theme's variant (``ui_tokens.themed``). GPU only, inside the 3D view's POST_PIXEL handler: no Blender
data is read or written here.

A hub in the middle with a dot toward the pointer and the wheel's title under it; a pill per choice with its number
(its key) and label, a chevron when it opens another wheel. The pointed-at choice is teal; one that cannot run is
dimmed and, pointed at, says why in the hint under the wheel, which otherwise says what the pointed-at choice does
(or, with nothing pointed at, how to choose). A choice reached with the keyboard gets the focus ring. The wheel fades
and grows in over ``ui_tokens.MOTION_FAST``.
"""

import math
import time

from . import canvas_rtl, helper_wheel_layout as layout, helper_wheel_spec as spec, ui_tokens as tk
from .ui_text import is_rtl

def appear(state, now=None):
    """0 to 1 over the opening motion."""
    now = time.monotonic() if now is None else now
    return min(1.0, max(0.0, (now - state["opened"]) / tk.MOTION_FAST))


def _fade(color, t):
    return (color[0], color[1], color[2], color[3] * t)


def hint_rows(view, state):
    """The hint's lines as drawn (wrapped to ``HINT_WIDTH``, at most ``HINT_LINES``) and their size."""
    scale = state["scale"]
    size = spec.HINT_SIZE * scale
    text = state.get("hint") or ""
    if not text:
        return [], size
    left, right = state["hint_limits"]
    width = min(int(spec.HINT_WIDTH * scale), int(right - left - 24 * scale))
    rows = [row.rstrip("\n") for row, _offset in view.wrap(text, width, size, view._font)]
    if len(rows) > spec.HINT_LINES:
        rows = rows[:spec.HINT_LINES]
        rows[-1] = "…" + rows[-1] if is_rtl() else rows[-1] + "…"
    rows = [canvas_rtl.elide(row, lambda part: view.measure(part, size, view._font), width) for row in rows]
    return rows, size


def hint_box(view, state):
    """The hint's rectangle ``(x, y, w, h)`` under the lowest pill (over the highest when ``hint_above``), centred on
    the wheel, and its rows."""
    rows, size = hint_rows(view, state)
    scale, (cx, _cy) = state["scale"], state["centre"]
    leading = size * 1.4
    width = max([view.measure(row, size, view._font) for row in rows] + [0]) + 24 * scale
    height = leading * len(rows) + 12 * scale
    left, right = state["hint_limits"]
    x = min(max(cx - width / 2, left), right - width)
    y = state["hint_edge"] if state["hint_above"] else state["hint_edge"] - height
    return (x, y, width, height), rows, size, leading


def paint(view, state):
    import gpu
    gpu.state.blend_set('ALPHA')
    t = appear(state)
    scale, (cx, cy) = state["scale"], state["centre"]
    wheel = spec.WHEELS[state["wheel"]]
    if state["layout"] == "radial":
        hub = spec.HUB * scale * layout.growth(t)
        view.shape(cx - hub / 2 - 2 * scale, cy - hub / 2 - 2 * scale, hub + 4 * scale, hub + 4 * scale,
                   _fade(tk.LINE, t), hub / 2 + 2 * scale)
        view.shape(cx - hub / 2, cy - hub / 2, hub, hub, _fade(tk.CARD, t), hub / 2)
        aim = state.get("aim")
        if aim is not None:   # A dot on the hub's rim, toward the pointer.
            dot = 8 * scale
            rim = hub / 2 - dot / 2 - 3 * scale
            view.shape(cx + math.cos(aim) * rim - dot / 2, cy + math.sin(aim) * rim - dot / 2, dot, dot,
                       _fade(tk.TEAL, t), dot / 2)
        _title(view, state, wheel, t)
    for pill, choice, enabled in zip(state["pills"], wheel.choices, state["enabled"]):
        _pill(view, state, pill, choice, enabled, t)
    _hint(view, state, t)


def _title(view, state, wheel, t):
    from .ui_text import iface_
    scale, (cx, cy) = state["scale"], state["centre"]
    title = iface_(wheel.title)
    size = tk.TYPE_SMALL * scale
    width = view.measure(title, size, view._font)
    tx, ty = cx - width / 2, cy - spec.HUB * scale / 2 - 22 * scale
    view.shape(tx - 8 * scale, ty - 5 * scale, width + 16 * scale, size + 10 * scale, _fade(tk.CARD, 0.92 * t),
               (size + 10 * scale) / 2)
    view.text(title, tx, ty, size, _fade(tk.MUTED, t))


def _pill(view, state, pill, choice, enabled, t):
    from .ui_text import iface_
    scale = state["scale"]
    x, y, w, h = layout.pill_rect(state, pill, t)
    pointed = pill.index == state.get("hover")
    hot = enabled and pointed
    if state.get("keyboard") and pointed:   # The focus ring: reached with the keyboard.
        ring = 3 * scale
        view.shape(x - ring, y - ring, w + 2 * ring, h + 2 * ring, _fade(tk.FOCUS, t), h / 2 + ring)
    view.shape(x, y - 2 * scale, w, h, (0.0, 0.0, 0.0, 0.22 * t), h / 2)   # A soft shadow under it.
    rim = tk.TEAL if hot else (tk.LINE_HOVER if pointed else tk.LINE)
    view.shape(x - scale, y - scale, w + 2 * scale, h + 2 * scale, _fade(rim, t), h / 2 + scale)
    fill = tk.TEAL if hot else (tk.PANEL_HOVER if pointed else tk.CARD)
    view.shape(x, y, w, h, _fade(fill, t), h / 2)
    color = tk.INK if hot else (tk.TEXT if enabled else tk.DISABLED_TEXT)
    label_size = spec.LABEL_SIZE * scale
    baseline = y + (h - label_size * 0.72) / 2
    number = str(pill.index + 1)
    badge = tk.INK if hot else (tk.MUTED if enabled else tk.DISABLED_TEXT)
    label = iface_(choice.label)
    pad, gap = spec.PILL_PADDING * scale, spec.BADGE * scale
    if is_rtl():   # Right to left: the number on the right, the label before it, the chevron on the left, pointing left.
        number_width = view.measure(number, tk.TYPE_MICRO * scale, view._font)
        label_width = view.measure(label, label_size, view._font)
        view.text(number, x + w - pad - number_width, baseline, tk.TYPE_MICRO * scale, _fade(badge, t))
        view.text(label, x + w - pad - gap - label_width, baseline, label_size, _fade(color, t))
        sx, sign = x + pad + 2 * scale, -1
    else:
        view.text(number, x + pad, baseline, tk.TYPE_MICRO * scale, _fade(badge, t))
        view.text(label, x + pad + gap, baseline, label_size, _fade(color, t))
        sx, sign = x + w - pad - 2 * scale, 1
    if choice.wheel is not None:   # A chevron: this choice opens another wheel.
        ey, arm = y + h / 2, 4 * scale
        view.stroke(sx - sign * arm, ey + arm, sx, ey, _fade(color, t), 1.6 * scale)
        view.stroke(sx - sign * arm, ey - arm, sx, ey, _fade(color, t), 1.6 * scale)


def _hint(view, state, t):
    (x, y, w, h), rows, size, leading = state["hint_plan"]
    if not rows:
        return
    scale = state["scale"]
    view.shape(x, y, w, h, _fade(tk.alpha(tk.CARD, 0.94), t), min(h / 2, 12 * scale))
    color = tk.AMBER if state.get("hint_kind") == "reason" else tk.MUTED
    for index, row in enumerate(rows):
        width = view.measure(row, size, view._font)
        view.text(row, x + (w - width) / 2, y + h - 6 * scale - (index + 1) * leading + (leading - size) / 2 + 2 * scale,
                  size, _fade(color, t))
