# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keyboard focus by place in a card's Tab order (``card_kit``; split for the 500-line rule).

A card may list one action twice: the heading's x and a Cancel or Close button share ``cancel``/``close``. Each is
its own Tab stop. ``UiState.focus`` names the control, ``focus_k`` which copy of it (0 for the first in the card's
build order) and ``focus_at`` its place in ``Plan.focus_order``:

* ``tab_step`` moves one stop (Shift+Tab one back) by place. Stepping by identity sent Tab from the later copy back to
  the first, so what followed it was never reached (2.2.0: Add connection's Connect); dropping a copy reordered cards.
* ``settle`` runs as a card is placed: the same control and copy keeps focus at its new place; if it is gone (a section
  folded), the nearest stop that followed it does; never another control by index.
* ``Tagged`` records each hit's and drawn control's copy number as it is added, so the focus ring is drawn on the
  focused copy only (``card_kit._state``) and Tab brings that copy into view (``card_kit_fit.follow_focus``).
* A stop that leaves the order (covered by an open popover, ``uncovered``; or withheld, a commit whose disclosure is
  not whole: ``Plan.withheld``) leaves with its copy number, so ``Plan.focus_copies`` stays parallel to
  ``Plan.focus_order`` and every later copy keeps its own number and ring.
"""


def occurrence(order, at):
    """Which copy of ``order[at]`` the stop at ``at`` is (0: the first)."""
    return order[:at].count(order[at])


def _places(order, key):
    return [index for index, entry in enumerate(order) if entry == key]


def place_of(order, ui, copies=None):
    """Where the focused copy stands in ``order`` now, or None when it is not there. ``copies``: each stop's copy
    number in the card's full build order (``Plan.focus_copies``), when ``order`` lacks stops a popover covers."""
    if ui.focus is None:
        return None
    copy = ui.focus_k or 0
    if copies:
        return next((index for index, key in enumerate(order) if key == ui.focus and copies[index] == copy), None)
    places = _places(order, ui.focus)
    return places[copy] if copy < len(places) else None


def _set(ui, order, at, copies=None):
    ui.focus, ui.focus_at = order[at], at
    ui.focus_k = copies[at] if copies else occurrence(order, at)   # Numbered as the ring and settle number it.


def tab_step(plan, ui, back=False):
    """Tab (``back``: Shift+Tab) moves ``ui.focus`` one stop along ``plan.focus_order`` by place: from the focused copy,
    else from before the first stop (after the last, going back). Every kit host steps Tab here. Whether it moved."""
    order, copies = plan.focus_order, getattr(plan, "focus_copies", None) or None
    if not order:
        return False
    at = place_of(order, ui, copies)
    if at is None:
        at = len(order) if back else -1
    _set(ui, order, (at + (-1 if back else 1)) % len(order), copies)
    return True


def settle(order, ui):
    """Keeps keyboard focus on the same control and copy when the card is laid out again with ``order``; if that copy
    is gone, on the nearest other copy of it, else on the nearest stop that followed it in the last layout
    (``ui.focus_stops``), else on the last stop. A focus with no last layout is left as it is."""
    if ui.focus is None:
        return
    at = place_of(order, ui)
    before = list(ui.focus_stops or ())
    copies = _places(order, ui.focus)
    if at is None and copies:   # That copy is gone but another is there: the one nearest where focus was.
        at = min(copies, key=lambda index: abs(index - (ui.focus_at or 0)))
    if at is None and before and order:
        mine = next((index for index, key in enumerate(before)
                     if key == ui.focus and occurrence(before, index) == (ui.focus_k or 0)), None)
        for index in range(len(before)) if mine is None else range(mine + 1, len(before)):
            places = _places(order, before[index])
            copy = occurrence(before, index)
            if copy < len(places):
                at = places[copy]
                break
        else:
            at = len(order) - 1
    if at is not None:
        _set(ui, order, at)


def focused(ui, key, copy):
    """Whether the control ``key``'s copy ``copy`` has the keyboard focus."""
    return ui.focus == key and (ui.focus_k or 0) == (copy or 0)


def item_key(item):
    """The Tab stop a drawn control item is, or None (a ``kit`` component draws its own ring)."""
    kind = item[0]
    if kind == "button":
        return (item[7], item[8]) if item[9] else None
    if kind == "closebtn":
        return (item[4], item[5] if len(item) > 5 else None)
    if kind == "checkbox":
        return (item[5], item[6]) if item[7] else None
    if kind == "disclosure":
        return (item[7], None)
    return None


def hit_key(hit):
    return (hit[4], hit[5])


class Tagged(list):
    """A builder's hits or items: each control's copy number is recorded (``copy``, by object) as it is added, in the
    card's build order, which later reordering (``card_kit_fit.auto_scroll``) does not change."""

    def __init__(self, key_of):
        super().__init__()
        self.key_of, self.copy, self._count = key_of, {}, {}

    def append(self, entry):
        key = self.key_of(entry)
        if key is not None:
            self.copy[id(entry)] = self._count.get(key, 0)
            self._count[key] = self.copy[id(entry)] + 1
        super().append(entry)

    def insert(self, index, entry):
        """Only what is no Tab stop: a stop's copy number follows the build order, which an insert would break."""
        if self.key_of(entry) is not None:
            raise ValueError("append a Tab stop in build order (card_kit_focus): %r" % (self.key_of(entry),))
        super().insert(index, entry)

    def extend(self, entries):
        for entry in entries:
            self.append(entry)

    def __iadd__(self, entries):
        self.extend(entries)
        return self


def uncovered(order, copy_rects, covers, lost):
    """``(stops, copies)``: ``order`` without the stops an open popover covers whole, by place, and each kept stop's
    copy number in ``order`` (``Plan.focus_copies``). A copy whose drawn rect (``copy_rects``: (key, copy) -> rect) lies
    inside a cover goes, its namesake elsewhere stays; a control with no drawn rect of its own (a kit component) goes
    when ``lost`` (``canvas_focus.uncovered``'s keys) has it."""
    def inside(rect, cover):
        return (cover[0] <= rect[0] and cover[1] <= rect[1] and rect[0] + rect[2] <= cover[0] + cover[2]
                and rect[1] + rect[3] <= cover[1] + cover[3])
    kept, copies, seen = [], [], {}
    for key in order:
        copy = seen[key] = seen.get(key, -1) + 1
        rect = copy_rects.get((key, copy))
        if (any(inside(rect, cover) for cover in covers) if rect is not None else key in lost):
            continue
        kept.append(key)
        copies.append(copy)
    return kept, copies
