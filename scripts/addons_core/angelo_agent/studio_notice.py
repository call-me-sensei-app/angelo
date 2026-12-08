# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Media Studio's notice (a refusal's reason, a frame that can't be read): the whole sentence, wrapped
(``studio_state.notice_rows``), in a strip along the editor's bottom with its close button.

The notice's measured height is reserved below the columns before they are laid out (``studio_state.studio_layout``'s
``bottom``), so Generate and every other control stay shown and reachable while it is up; with too little height for
that (the columns would fall under ``MIN_BODY``) it lies over the columns' bottom instead, with the same rows (at
most ``NOTICE_ROWS``, a longer sentence ending its last in an ellipsis: never fewer as the editor grows), and what it covers is back once its close clears it (stated limit, the
review of 2a26bef4d57: an editor that short puts Generate under it). Either way its rectangle is a cover
(``canvas_focus.occlude``) over every hit beneath it, and Studio's input takes every event inside it
(``studio_input``), so a press, hover, right-click, wheel turn or C consent region inside it is the notice's (its
close) or nothing's; a press waiting to become a drag or a click under it is dropped. 2.2.0 final audit: the
notice was drawn over the columns' bottoms and only its close strip took input, so a click on its sentence ran the
control under it, Generate included."""

from . import canvas_focus
from .studio_state import notice_rows

MARGIN, BOTTOM, SIZE, PITCH = 14, 15, 11, 14   # Its sides' and bottom's margins, its text size and line pitch.
COLUMN_GAP = 12   # Between the notice's top and the columns' bottom (studio_layout's gap between columns).
COLUMNS_BOTTOM = 12   # Where studio_layout puts the columns' bottom without a notice.
MIN_BODY = 240   # The columns' height a reservation never takes them under: their footers and lists fit whole.
CHROME = 72   # studio_layout: the region's height less the columns' (the top row and the margins).
TEXT_INSET = 81   # The region's width less the text's: its left inset (26) and its close (47) with a gap.


def measure(state, width, height=None):
    """``(rows, height, kept_clear)`` of the notice now shown (translated, wrapped to the text's width, which ends
    before its close), or None: kept clear below the columns where they stay ``MIN_BODY`` tall in a region ``height``
    tall, else over their bottom (``kept_clear`` False)."""
    if not state.get("notice"):
        return None
    from . import chat_view as canvas   # GPU text: imported where drawn (host tests import this module).
    from .display_text import shown
    text, measure_text = shown(state["notice"]), (lambda part: canvas.measure(part, SIZE))
    return fit(lambda most: notice_rows(text, measure_text, max(100, width - TEXT_INSET), max_rows=most), height)


def fit(rows_for, height=None):
    """``measure``'s choice, given ``rows_for(most)`` (the notice's rows, at most ``most``): always every row it
    has, kept clear when the columns keep ``MIN_BODY`` under it."""
    from .studio_state import NOTICE_ROWS
    rows = rows_for(NOTICE_ROWS)
    notice = (rows, 21 + PITCH * len(rows), True)
    if height is None or height - CHROME - reserved(notice) >= MIN_BODY:
        return notice
    return rows, notice[1], False


def reserved(notice):
    """The pixels the columns leave free at the bottom for ``notice`` (``measure``'s), 0 without one or over them."""
    return BOTTOM + notice[1] + COLUMN_GAP - COLUMNS_BOTTOM if notice and notice[2] else 0


def cover(width, notice):
    return (MARGIN, BOTTOM, width - 2 * MARGIN, notice[1])


def draw(state, width, notice, hit):
    """Draw ``notice`` over the bottom of the editor, take its rectangle out of every hit registered so far, then
    register its close (``hit(state, rect, action)``, Studio's)."""
    from . import chat_view as canvas, ui_tokens as tokens
    rows, box = notice[0], notice[1]
    rect = cover(width, notice)
    canvas.shape(*rect, tokens.PANEL_HOVER, 8)
    for index, row in enumerate(rows):
        canvas.text(row, MARGIN + 12, BOTTOM + box - 23 - index * PITCH, SIZE, tokens.TEXT)
    canvas.icon("close", width - 31, BOTTOM + box / 2 - 1)
    state["hits"] = canvas_focus.occlude(state["hits"], rect)
    state["covers"] = [rect]   # Studio's input takes every event inside it (studio_input.covered).
    pending = state.get("asset_press")   # A press waiting to become a drag or a click, now under it: dropped.
    if pending and inside(rect, pending["x"], pending["y"]):
        state.pop("asset_press", None)
    hit(state, (width - 47, BOTTOM, 33, box), "clear_notice")


def inside(rect, x, y):
    """The cover's own test: its edges are its (``canvas_focus.occlude``)."""
    return rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]


def covered(state, x, y):
    """Whether ``(x, y)`` (Studio's layout) is on a cover drawn now: Studio's input takes the event there."""
    return any(inside(rect, x, y) for rect in state.get("covers", ()))
