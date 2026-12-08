# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A decision card's chip row (``chat_card_draw``): the chips laid out in rows that end before the card's picture and
its edge. A chip that would cross them starts the next row, and the card grows by that row (2.2.0 audit RA-8: in a
narrow chat the kind chip ran under the attached picture). No ``bpy``: the caller measures its chips.
"""

CHIP_H = 20
CHIP_GAP = 6
LEFT = 32   # The card's inner left edge, where its first chip starts; the right edge is the same inset.


def fit(chips, room, width_of):
    """Fit each chip to a single row's available width, including its padding."""
    from . import canvas_rtl
    fitted = []
    for chip in chips:
        if width_of(chip) <= room:
            fitted.append(chip)
            continue
        index = 1 if len(chip) == 2 else 0

        def with_label(label):
            return chip[:index] + (label,) + chip[index + 1:]

        label = canvas_rtl.elide(chip[index], lambda label: width_of(with_label(label)), room)
        if label:
            fitted.append(with_label(label))
    return tuple(fitted)


def draw_status(view, x, y, kind, label):
    """The kit's status chip, centered on the row. Return where the next chip starts."""
    import gpu
    from . import ui_kit_status
    w, h = ui_kit_status.chip_size(view, kind, 1.0, label)
    blend = gpu.state.blend_get()
    gpu.state.blend_set('ALPHA')  # The chip's soft fill is translucent.
    try:
        ui_kit_status.draw_chip(view, (x, y + (CHIP_H - h) / 2, w, h), 1.0, kind=kind, label=label)
    finally:
        gpu.state.blend_set(blend)
    return x + w + CHIP_GAP


def rows(chips, width, reserve, width_of):
    """``chips`` as rows, each ending at ``width - LEFT - reserve`` (``width_of(chip)`` is a chip's drawn width); a row
    always holds at least one chip."""
    laid, x = [[]], LEFT
    for chip in chips:
        w = width_of(chip)
        if laid[-1] and x + w > width - LEFT - reserve:
            laid.append([])
            x = LEFT
        laid[-1].append(chip)
        x += w + CHIP_GAP
    return laid
