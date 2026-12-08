# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The composer toolbar's fit (``footer_fit``): what the approval control and the model chip show, and what folds into
the + menu, as the chat narrows. Split from ``chat_composer`` for its size; ``chat_composer`` still answers these names.
No Blender."""

import re

APPROVAL_TEXT_X = 83   # The approval mode's label, after its icon.
APPROVAL_ICON_END = 82   # The approval icon's right edge: the control alone, when its label does not fit.
CHIP_MAX = 205   # The model chip's widest.
GAP = 10   # Between the approval control and the model chip.
PLUS_END = 50   # The + button's right edge where the chat has room (chat_layout.SIDE + half a button).
CHIP_GLYPH = 18   # The model chip with no label: a 28 px round control like + and Send (its outline adds 10).


def chip_glyph(label_inset):
    """The model chip's width with no label: the model's spark with the chevron as its badge (and Fast's icon,
    where the model offers Fast)."""
    return CHIP_GLYPH + label_inset - 9


def footer_fit(view, approval, label, short_label, label_inset, chip_right, show_chip, gap=GAP, lead=0,
               compact=None):
    """The toolbar's room: (approval text or "", approval control shown, model chip width or 0, model label).

    The toolbar gives way in one fixed order as the chat narrows, and + and Send never shrink or move for it
    (``lead``: how far a narrow chat moved + toward its edge, ``chat_layout.toolbar_side``):
    1. the model's effort, then a trailing parenthesised qualifier such as "(recommended)" (the model list keeps the
       full name), then the approval mode's label (its icon stays; its tooltip names the mode);
    2. a shorter name for the same model (``compact``, ``chat_popovers.compact_name``) where it shows whole, then the
       model's label shortens with an ellipsis, down to the chip's glyph alone (its tooltip names the model);
    3. the approval control folds into the + menu;
    4. the model chip folds into the + menu (the caller first folds the voice slot, ``chat_destinations.folded_rows``).
    1.0.5 review: a 260 px chat drew "Approve …" and "Defau…" beside each other. 2.2.0 (uiux CW-6): at 1024 x 700 and
    Resolution Scale 2 a 60 px floor on the chip drew it over + and the approval control.
    """
    def natural(value):
        return view.measure(value, 13) + label_inset + 23

    def chip(value):
        return min(CHIP_MAX, natural(value)) if show_chip else 0
    plain = re.sub(r"\s*\([^()]*\)$", "", short_label) or short_label   # A trailing qualifier ("(recommended)") goes last.
    labels = list(dict.fromkeys((label, short_label, plain)))
    labels.sort(key=lambda value: natural(value) > CHIP_MAX)   # A label the widest chip holds whole comes first.
    approval_end, icon_end = APPROVAL_TEXT_X + lead + view.measure(approval, 13), APPROVAL_ICON_END + lead

    def first(values, whole):
        for left_edge, text in ((approval_end, approval), (icon_end, "")):
            for value in values:
                if whole and natural(value) > CHIP_MAX:   # The widest chip would cut it.
                    continue
                if left_edge <= (chip_right - chip(value) - 4 - gap if show_chip else chip_right):
                    return text, True, chip(value), value
        return None
    for values, whole in ((labels, True), ((compact,) if compact else (), True), (labels, False)):
        found = first(values, whole)
        if found:
            return found
    if not show_chip:
        return "", False, 0, label
    for left_edge, shown in ((icon_end, True), (PLUS_END + lead, False)):   # The label shortens before either folds.
        room = chip_right - left_edge - gap - 4
        if room >= chip_glyph(label_inset):
            return "", shown, min(chip(label), room), label
    return "", False, 0, label
