# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's checkbox and disclosure rows: ``card_kit.Builder`` methods, split from ``card_kit`` (500-line rule), as
``card_kit_header`` holds its header buttons. Each is an item drawn by ``card_draw``, a hit and a keyboard focus stop;
its label wraps under itself when wider than its column (a long translation at a large interface scale)."""

from . import ui_tokens as tk
from .card_kit_rhythm import disclosure_flow, flow


@flow("control")
def checkbox(b, action, value, label, checked, size=13.5, enabled=True, x=None, width=None, whole=False):
    """``x``/``width``: a column of the card (default the whole inner width), e.g. a grid of two. ``whole``: ticking it
    accepts what its label says (a licence), so it is clickable only while the box and every label line are in view
    (``card_kit_section.moved``, disclosure_gate)."""
    s, box = b.s, 20 * b.s
    x = b.pad if x is None else x
    width = b.inner if width is None else width
    lines = b.lines(label, width - box - 12 * s, size * s)
    height = max(box, len(lines) * size * s * 1.45)
    b.items.append(("checkbox", x, b.y, box, checked, action, value, enabled))
    for index, line in enumerate(lines):
        b.items.append(("text", line, x + box + 12 * s, b.y + index * size * s * 1.45 + 1 * s,
                        size * s, size * s * 1.45, tk.TEXT if enabled else tk.MUTED, False))
    if enabled:
        b.hits.append((x, b.y, width, height, action, value))
        if whole:
            b.whole_only[(action, value)] = height   # Its group's height (``covers`` extends it).
        b.focus.append((action, value))
    b.y += height


def covers(b, action, value):
    """Extend ``action``/``value``'s group down to the cursor: what was added under it since (a licence's terms summary)
    is part of what ticking it accepts, so it is clickable only while all of it is in view. Its click target stays the
    box and its label: the summary below is read, never a second way to tick it (review 34086d5bd1e MUST 9)."""
    for x, y, w, h, a, v in b.hits:
        if (a, v) == (action, value) and (a, v) in b.whole_only:
            b.whole_only[(a, v)] = max(h, b.y - y)


@disclosure_flow
def disclosure(b, action, label, expanded, size=13.5):
    """A chevron and its label, wrapped under itself when wider than the card (a long translation at 4x)."""
    s, line_h = b.s, size * b.s * 1.7
    lines = b.lines(label, b.inner - 22 * s, size * s) or [label]
    width = min(b.inner, max(b.measure(line, size * s) for line in lines) + 22 * s)
    b.items.append(("disclosure", b.pad, b.y, width, line_h, lines[0], expanded, action, size * s))
    for index, line in enumerate(lines[1:], 1):
        b.items.append(("text", line, b.pad + 22 * s, b.y + index * line_h, size * s, line_h, tk.MUTED,
                        False))
    b.hits.append((b.pad, b.y, width, line_h * len(lines), action, None))
    b.focus.append((action, None))
    b.y += line_h * len(lines)
