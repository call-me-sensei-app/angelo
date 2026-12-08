# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a card may stand over the 3D view: clear of what is drawn over the view, and in the same place in every
reading direction (doc/angelo/ui_kit.rst, "Cards over the 3D view"). Pure: no ``bpy``.

What is drawn over the view comes from ``card_host_input.measure`` into ``card_kit.UiState``:

* ``room``: the free span ``(left, right)`` between the side strips drawn over the view (the toolbar, the sidebar,
  with region overlap), or None when there are none. A card is never wider than the span less its margins, never
  narrower than ``MIN_WIDTH``, and stands inside the span: a card wider than the span with its margins is centred in
  it, since Blender draws its toolbar and sidebar over the view and a card under one is cut off (2.2.0 narrow capture:
  the sidebar hid half of a card). A span narrower than the narrowest card shrinks the card into it (``fit``).
* ``covers``: other rectangles drawn over the view (Adjust Last Operation, the asset shelf's pills, the header).
  Only covers in the card's column count: the card stands at the height nearest its own that overlaps none of them
  (above or under each, never below the shelf, ``bottom_inset``, nor past the view's top), so a cover it does not
  touch moves nothing and stacked covers all resolve at once (the review of e7d89c4, N2).

Every card places through ``card_kit.Builder`` (``test_native_card_shelf``), so these rules hold for every kind.

A right-to-left language mirrors a card about its own rectangle (``axis``), never across the view: the toolbar,
Adjust Last Operation and the shelf's pills stay on the left in every language (Blender's own regions do not mirror),
so a corner card mirrored across the view stood over them (2.2.0 engine export captures in Arabic). Mirrored about
itself, a card's rectangle is where it is laid out, its content reads right to left, and an anchor outside it (the
chat hint's arrow, the photo drop's marker) is drawn where it is, unmirrored (``card_draw``, op ``screen``).
"""

MARGIN = 20      # Pixels (at scale 1) a card keeps from a side strip: corner cards' margin from the view's edge.
GAP = 12         # Pixels (at scale 1) a lifted card keeps above what it stands over and below the view's top.
MIN_WIDTH = 240  # Pixels (at scale 1): the narrowest card a span must hold to count as room.


def usable(ui, scale):
    """The free span ``(left, right)`` when the narrowest card fits in it, else None (no side strips, or too narrow)."""
    room = getattr(ui, "room", None)
    return room if room and room[1] - room[0] >= MIN_WIDTH * scale else None


def width(ui, wanted, scale):
    """The card's width: ``wanted``, no wider than the free span less its margins, nor narrower than ``MIN_WIDTH``
    (a span too narrow for it: the narrowest card, its labels wrapped; the kit scrolls or folds it, never smaller)."""
    room = span(ui) or ((0.0, float(ui.view_w)) if getattr(ui, "view_w", 0.0) else None)   # Or the whole view.
    return min(wanted, max(room[1] - room[0] - 2 * MARGIN * scale, MIN_WIDTH * scale)) if room else wanted


def insets(ui, region_w, scale):
    """``(left, right)`` pixels the side strips take from a view ``region_w`` wide, where a card fits between them."""
    room = usable(ui, scale)
    return (room[0], region_w - room[1]) if room else (0, 0)


def place(ui, x0, y_top, card_w, card_h, scale, region):
    """``(x0, y_top, floor)``: the card's top-left corner moved inside the free span (when it was outside it) and
    inside the view, below the headers drawn over the view's top (``UiState.top_inset``), above the shelf (the view's
    bottom without one) and at the nearest height clear of every cover in its column; a card no height holds whole
    stands below the covers reaching down from the top and floors at the highest cover under it; ``floor`` is
    what it was lifted above (``Plan.inset``, left out of the room ``card_kit.fit`` scrolls to). So a card dragged
    anywhere, or left where the view was larger, keeps its title bar and its controls in reach (2.2.0 card kit review,
    SHOULD-4 and 6)."""
    room = span(ui)
    if room:
        lo, hi = room[0] + MARGIN * scale, room[1] - MARGIN * scale - card_w
        # Wider than the span with its margins: centred in it (inside the span while the span holds it).
        x0 = min(max(x0, lo), hi) if lo <= hi else room[0] + (room[1] - room[0] - card_w) / 2
    base = float(getattr(ui, "bottom_inset", 0.0) or 0.0)
    if region is None:
        return x0, y_top, base
    if card_w <= region[0]:   # Never past the view's edges.
        x0 = max(0.0, min(x0, region[0] - card_w))
    gap, top_inset = GAP * scale, float(getattr(ui, "top_inset", 0.0) or 0.0)
    top = region[1] - gap - top_inset   # Below the headers drawn over the view's top (the kit review's SHOULD-6).
    lowest = base + gap + card_h if base else card_h   # The lowest its top may stand: above the shelf, in the view.
    covers = [c for c in (getattr(ui, "covers", ()) or ()) if c[0] < x0 + card_w and c[0] + c[2] > x0]

    def free(at):
        return not any(c[1] < at and c[1] + c[3] > at - card_h for c in covers)
    # The nearest height free of every cover in its column (above or under each, the view's bottom or top), so
    # stacked covers (the header over the tool header, Adjust Last Operation over the pills) all resolve at once.
    slots = [y_top, lowest, top] + [c[1] + c[3] + gap + card_h for c in covers] + [c[1] - gap for c in covers]
    open_slots = [at for at in slots if lowest - 1e-6 <= at <= top + 1e-6 and free(at)]
    if open_slots:
        y_top = min(open_slots, key=lambda at: (abs(at - y_top), -at))
        floor = max([base] + [float(c[1] + c[3]) for c in covers if c[1] + c[3] <= y_top - card_h + 1e-6])
        return x0, y_top, floor
    # No height holds it whole: its title as high as it stands clear of every cover reaching down from the view's top
    # (the header, the tool header: stacked ones too), and its floor the top of the highest cover below that in its
    # column, so the kit scrolls the card in the band between and it never stands over a cover it cannot clear
    # (Adjust Last Operation under a review card hid Accept and Cancel and took their presses: the break-it review of
    # e959718f024, MUST-2). A band too short for even its title and a row is the host's to avoid (``band``).
    y_top = top
    while (hit := [c for c in covers if c[1] - gap < y_top <= c[1] + c[3] + gap]):
        y_top = min(c[1] for c in hit) - gap
    floor = max([base] + [float(c[1] + c[3]) for c in covers if c[1] + c[3] <= y_top + 1e-6])
    return x0, y_top, floor


MIN_BAND = 72   # Pixels (at scale 1) a card's band must hold: a title row, the kit's least scroll window and padding.


def band(plan):
    """The height a laid-out card has between its floor (``Plan.inset``: the highest cover under it) and its top:
    what the kit scrolls it in when it is taller."""
    _x, y, _w, h = plan.card
    return y + h - float(getattr(plan, "inset", 0.0) or 0.0)


def span(ui):
    """The free span ``(left, right)`` between the side strips drawn over the view, however narrow, or None."""
    room = getattr(ui, "room", None)
    return tuple(room) if room else None


def min_span(scale):
    """The narrowest free span a card is usable in at interface ``scale``: the narrowest card with its margins, at
    that scale. A card is never drawn smaller than the person's interface scale (FR-12, the house rule for every
    card: fold or scroll instead), so a view whose span is narrower hands the card to another area
    (``card_host_area``)."""
    return (MIN_WIDTH + 2 * MARGIN) * scale




def axis(card_rect):
    """The x a card is mirrored about in a right-to-left language: its own centre twice, so its rectangle stays put
    (``canvas_rtl.begin(axis)``; input maps the pointer with ``canvas_rtl.layout_x(x, axis)``)."""
    return 2 * card_rect[0] + card_rect[2]


STRIPS = frozenset({'TOOLS', 'UI', 'TOOL_PROPS'})   # Blender's side regions: the toolbar, the sidebar.


def sort_overlays(view_w, view_h, items):
    """``(room, covers)`` from ``(type, (x, y, w, h))`` drawn over a view ``view_w`` x ``view_h`` (view pixels,
    clipped to it): a side region (``STRIPS``, on the side its middle is) is a strip; any other is a cover, the
    asset shelf included, however tall it grows (the shelf is ``bottom_inset``'s). By kind, never by size: a tall
    shelf read as a full-width left strip and the view lost its whole span (review of e7d89c4, SHOULD-3)."""
    left, right, covers = 0.0, float(view_w), []
    for kind, (x, y, w, h) in items:
        if kind in STRIPS and x + w / 2 < view_w / 2:
            left = max(left, float(x + w))
        elif kind in STRIPS:
            right = min(right, float(x))
        else:
            covers.append((x, y, w, h))
    # Strips that meet or cross leave a span of no width, never "no strips" (interface scale 2 in a 1024 x 700
    # window: the toolbar ended where the sidebar began, and the view read as free; card_host_area then moves on).
    room = None if (left, right) == (0.0, float(view_w)) else (left, max(left, right))
    return room, tuple(covers)
