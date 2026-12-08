# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""An approval card's disclosure in the chat transcript: Approve is offered only while it is whole on screen.

An approval message may carry a ``disclosure`` (``approvals.approval_message``: Fab's acquisition note, "Also adds it
to your Fab library, accepting {license}."), part of its body. The chat card (``chat_card_draw``) also draws it in its
footer, directly above Approve (``footer``), so the two are on screen together however short the chat (a 2x interface,
a long draft, an open Details). Each draw measures that copy (``offered``: each row as high as its glyphs reach,
``disclosure_gate.row_top``) against the transcript's viewport and against what is drawn over the transcript
(``chat_covers``: the Rules page, the @ list, the blocked notice, known before the transcript draws). While any part
is out of view or covered, Approve is drawn disabled with no hit (``withheld``): neither a click nor Return or Space
on a focused Approve (``canvas_focus`` reads the same hits) can approve, and the card says to scroll. Decline and the
card's other controls still work. 2.2.0, Codex reviews of c20323b5aa7 (MUST 3) and 6a7d3ba4f72."""

from . import disclosure_gate, ui_tokens as tk
from .ui_text import iface_, n_

SCROLL_HINT = n_("Scroll for more")   # Studio's own words, translated in every language.
DESCENT = 0.3   # Below a row's baseline, as a fraction of its size: its descenders are part of the row.


GAP = 8   # Between the footer's copy of the disclosure and the button row (chat layout points).


def footer_rows(view, disclosure, width, size):
    """The disclosure wrapped for the card's footer, directly above Approve, where it is drawn as well as in the
    body, so the two are always on screen together (a short chat, a 2x interface, an open Details); () without one."""
    if not disclosure:
        return ()
    return tuple(view.wrap(disclosure, width, size, view._font))


def footer_height(card, line_height):
    """The room the footer's copy takes above the buttons (0 without one)."""
    rows = card.get("footer") or ()
    return len(rows) * line_height + GAP if rows else 0


def footer(message, state, key, buttons_top, line_height, size, view):
    """Draw the footer's copy of the disclosure right above the buttons (``buttons_top``: their top edge) and say
    whether Approve may be offered in this draw (``offered``, measured on that copy). True without a disclosure."""
    rows = message.get("footer") or ()
    if not message.get("disclosure"):
        return True
    first = buttons_top + GAP + len(rows) * line_height - line_height + 6   # As the body: a row's baseline.
    for index, row in enumerate(rows):
        view.text(row[0].rstrip(), 32, first - index * line_height, size, tk.TEXT)
    found = (0, len(rows) - 1) if rows else None
    return offered(dict(message, disclosure_rows=found), state, key, first, line_height, size, rows, view)


def offered(message, state, key, first_baseline, line_height, size, rows=(), view=None):
    """Whether this draw may offer Approve: True for a card with nothing to disclose; else only when the rows that
    draw its disclosure are found, lie wholly inside the transcript's viewport and are under nothing drawn over it
    (``uncovered``: the Rules page), through ``disclosure_gate``."""
    if not message.get("disclosure"):
        return True
    gate = disclosure_gate.Gate('approve_card')
    found, viewport = message.get("disclosure_rows"), state.get("message_viewport")
    rect = None
    if found is not None and viewport is not None:   # Its rows' band, across the transcript (rows span the card).
        top = max(disclosure_gate.row_top(view, _drawn(rows, index), first_baseline - index * line_height, size)
                  for index in range(found[0], found[1] + 1))   # As high as its glyphs really reach.
        bottom = first_baseline - found[1] * line_height - DESCENT * size
        rect = (viewport[0], bottom, viewport[2], top - bottom)
    gate.part(found is not None and viewport is not None and uncovered(rect, state), rect=rect, clip=viewport,
              scale=getattr(view, "_scale", 1.0) or 1.0)   # The chat lays out unscaled: half a pixel at any scale.
    state.setdefault("approval_disclosed", {})[key] = gate.offered()   # For QA state asserts, with what it measured.
    state.setdefault("approval_measured", {})[key] = (rect, viewport, [tuple(c) for c in _live(state)])
    return gate.offered()


def _drawn(rows, index):
    """The text a row draws (its visual string), or "" when ``rows`` does not hold it (an em is assumed then)."""
    if index >= len(rows):
        return ""
    row = rows[index]
    return getattr(row, "value", None) if hasattr(row, "value") else row[0]


def _live(state):
    from .chat_covers import live
    return live(state)


def uncovered(rect, state):
    """Whether nothing drawn over the transcript this frame overlaps ``rect``: the covers ``chat_covers`` holds, those
    known before the transcript draws (``chat_overlays_ahead``: the Rules page, the @ list, the blocked notice) among
    them (``disclosure_gate.uncovered``)."""
    from .chat_covers import live
    return disclosure_gate.uncovered(rect, live(state))


def withheld(view, x, bottom, button_y, height, label, measure, width, size=13):
    """Approve drawn disabled, with no hit (what the person would approve is not all on screen), and under the card's
    buttons (a band the card keeps free) the hint to scroll, drawn only whole. Returns the button's right edge."""
    w = max(92, measure(label, size) + 28)
    view.shape(x, bottom + button_y, w, height, tk.PANEL_HOVER, 8)
    view.text(label, x + 14, bottom + button_y + 10, size, tk.DISABLED_TEXT)
    hint = iface_(SCROLL_HINT)
    if x + measure(hint, 11) <= width - x:
        view.text(hint, x, bottom + 8, 11, tk.MUTED)
    return x + w + 10
