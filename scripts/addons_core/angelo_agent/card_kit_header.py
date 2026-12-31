# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's round header buttons and its title bar as a drag handle: ``card_kit.Builder`` methods, split from
``card_kit`` (500-line rule). Each button is a ``closebtn`` item (drawn by ``card_draw``) with a glyph: the x, or a
chevron that collapses a card to its title bar and opens it again. Every one takes keyboard focus, shows its hover
and pressed states, and names itself in Angelo's tooltip (``card_tips``; UI/UX audit FL-3: an icon-only button needs
a name a person can read), registered with its place, so a worded control sharing its action (a card's Done and its
x) never shows the icon's name.

The title block's bottom is ``Builder.header_bottom``: setting it gives the first content a header's room below it
(card_kit_rhythm).
"""

from . import card_tips

CLOSE_SIZE = 28
COLLAPSE = ("Collapse", "Angelo")   # Message ids with their context (Blender's own "Collapse" is another meaning).
EXPAND = ("Expand", "Angelo")


def close_button(b, action, size=CLOSE_SIZE, tip=None, on_dark=False):
    """The round x at the card's top-right corner; ``tip``, its tooltip (a message id), Close by default.
    ``on_dark`` keeps the x light over an always-dark brand banner in both Light and Dark themes."""
    side = size * b.s
    x, top = b.width - side - 12 * b.s, 12 * b.s
    b.items.append(("closebtn", x, top, side, action, None, "x", True) if on_dark else ("closebtn", x, top, side, action))
    b.hits.append((x, top, side, side, action, None))
    b.focus.append((action, None))
    b.tip(action, None, tip or card_tips.CLOSE, place=(x, side, side))


def collapse_button(b, action, collapsed, size=CLOSE_SIZE):
    """The round chevron left of the x: up collapses the card to its title bar, down opens it again."""
    side = size * b.s
    x, top = b.width - 2 * side - 16 * b.s, 12 * b.s
    b.items.append(("closebtn", x, top, side, action, None, "expand" if collapsed else "collapse"))
    b.hits.append((x, top, side, side, action, None))
    b.focus.append((action, None))
    b.tip(action, None, EXPAND if collapsed else COLLAPSE, place=(x, side, side))


def title_handle(b, action, height, buttons=2, size=CLOSE_SIZE, click=None, *, card=None):
    """The title bar, from the card's top down ``height`` (card pixels) and left of its ``buttons`` header buttons, as
    a drag handle: a press there and a move drags the card (``card_host_input.dragged``); a press and a release without
    a move is ``click`` (an action of the card: a folded card's whole title row opens it, card_fold), or nothing.
    Added first, so the buttons over it win the press; it takes no keyboard focus (the chevron does what it does)."""
    if not action or (card is not None and action == getattr(card, "drag_action", None)
                      and not callable(getattr(card, "drag", None))):
        if not click:
            return
        action, click = click, None
    width = b.width - buttons * (size * b.s + 4 * b.s) - 12 * b.s
    if width <= 0 or height <= 0:
        return
    list.insert(b.hits, 0, (0, 0, width, height, action, click))   # No Tab stop: Tagged.insert refuses a keyed one.


def row_close_button(b, action, value, top, height, size=24, tip=None):
    """A round x at the trailing end of the row from ``top`` to ``top + height`` (a ``list_row`` with
    ``trailing=("space", size + 8)`` and ``clickable=False``): it acts on ``(action, value)``; ``tip``, its tooltip
    (what it removes: a message id, or ``(message id, context, fields)``: ``("Remove {name}", None, {"name": ...})``),
    Close by default."""
    side = size * b.s
    x, y = b.pad + b.inner - side - 6 * b.s, top + (height - side) / 2
    b.items.append(("closebtn", x, y, side, action, value))
    b.hits.append((x, y, side, side, action, value))
    b.focus.append((action, value))
    b.tip(action, value, tip or card_tips.CLOSE, place=(x, side, side))
