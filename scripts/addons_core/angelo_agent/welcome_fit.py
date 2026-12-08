# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Horizontal fit for the chat and 3D welcomes at the current interface scale."""

from . import canvas_rtl, text_layout


def word_width(view, value, size):
    return text_layout.longest_word(value, lambda word: view.measure(word, size, view._font))


def inset(width, preferred, text_width, minimum=0):
    """Leave the text its measured width before spending room on symmetric padding."""
    return min(width / 2, max(minimum, min(preferred, (width - text_width) / 2)))


def lines(view, value, width, size):
    """Wrap at the width that will actually be drawn. An overwide cluster gets a fitting ellipsis."""
    if not value:
        return []
    size = round(size, 2)
    measure = lambda part: view.measure(part, size, view._font)   # noqa: E731  The font view.wrap uses.
    rows = []
    for line, _ in view.wrap(value, max(1, width), size, view._font):
        text = line.rstrip()
        rows.append(canvas_rtl.elide(text, measure, width) if measure(text) > width else text)
    return rows


PLAY_DIAMETER, DEMO_TEXT_X, DEMO_END = 30, 52, 6


def demo_tiles(view, titles, width, gap, scale):
    """Fold columns, then put the icon above the label if even the full-width tile needs the room."""
    size = 13 * scale
    least = max(word_width(view, label, size) for label in titles)
    for columns in (4, 2, 1):
        tile_width = (width - gap * (columns - 1)) / columns
        if tile_width >= least + (DEMO_TEXT_X + DEMO_END) * scale:
            break
    stacked = tile_width < least + (DEMO_TEXT_X + DEMO_END) * scale
    pad = inset(tile_width, 14 * scale, least, DEMO_END * scale) if stacked else DEMO_TEXT_X * scale
    text_width = tile_width - pad - (pad if stacked else DEMO_END * scale)
    wrapped = [lines(view, title, text_width, size) for title in titles]
    title_height = max(map(len, wrapped)) * 17 * scale
    height = max(62 * scale, title_height + (PLAY_DIAMETER + 28 if stacked else 28) * scale)
    return columns, tile_width, height, pad, stacked, wrapped
