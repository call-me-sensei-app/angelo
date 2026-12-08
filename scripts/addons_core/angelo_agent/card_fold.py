# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card that acts on objects and cannot open clear of them opens folded (doc/angelo/ui_kit.rst, "Cards that act on
objects"; 2.2.0 UI/UX audit CK-1, decided for every object card).

``card_keep_clear.place_corner`` puts such a card in the corner that hides least of its objects. In a small view
nothing may be clear: at 1024 x 700 the Flesh card hid 41% of the seated body in its best corner, the decal library
42% of the crate, the Sky card 68% of the camera frame. Then:

- The card opens folded to its title bar (``FOLD_SHARE``: more than a quarter of the objects hidden in every corner).
  Folded, its title says what it holds (``title``: "Flesh · Natural · Seat, Hand"), and the whole title row opens it
  (``card_kit_header.title_handle``'s ``click``) as the chevron does.
- The person's own choice stands: once they fold or open it, the rule never moves it again (``Fold.toggle``). The
  rule is read once, when the card opens, never while the view orbits.
- Open while it still hides more than ``card_keep_clear.COVER_LIMIT`` of its objects, it is drawn see-through while the
  pointer is elsewhere (``Plan.peek``; ``card_draw.peeking``), so the person sees the objects it covers, and solid as
  soon as the pointer comes onto it.

A card keeps a ``Fold`` and lays out through ``layout``, building itself folded or open on request."""

from . import card_keep_clear as keep

FOLD_SHARE = 0.25   # Share of its objects a card would hide in every corner before it opens folded.
SEPARATOR = " \u00b7 "   # Between the parts of a folded title.


class Fold:
    """A card's folded state: ``folded`` None until it first lays out, then True or False (by the rule or the person;
    ``chosen`` once the person toggled it), and the corner it stands in (``card_keep_clear``'s ``previous``)."""

    def __init__(self, folded=None):
        self.folded, self.chosen, self.corner = folded, folded is not None, None

    def toggle(self):
        self.folded, self.chosen = not self.folded, True


def title(name, parts):
    """A folded card's title: its name, then what it holds (names and settings, already translated), in reading order:
    ``ui_text.join``, as a plain join of already-shaped Arabic pieces laid the title out last-first."""
    from .ui_text import join
    return join([name] + [part for part in parts if part], SEPARATOR)


def layout(fold, build, region_w, region_h, scale, screen, rtl=False, anchored=None):
    """The card's plan in its keep-clear corner, at the interface scale (``card_kit.fit``): ``build(size, folded)``
    returns its ``Builder``; ``screen`` is ``card_keep_clear.view_screen``'s ``(keep_clear, target, edges)``. Opens it
    folded when open it would hide more than ``FOLD_SHARE`` of its objects; open and still hiding more than
    ``COVER_LIMIT``, the plan peeks (``Plan.peek``). ``anchored(builder)``: where the person dragged the card, its
    plan there (the corner rule and the fold rule step aside; their fold choice stands, ``False`` until they make
    one)."""
    from . import card_kit as kit
    if anchored is not None:
        folded = bool(fold.folded)
        return kit.fit(lambda size: anchored(build(size, folded)), region_w, region_h, scale)
    keep_clear, target, edges = screen
    shares = {}

    def at(folded):
        def placed(size):
            built = build(size, folded)
            plan, fold.corner, shares[folded] = keep.place_corner(built, region_w, region_h, keep_clear, target, rtl,
                                                                  fold.corner, edges)
            plan.peek = None if folded else built.ui
            return plan
        return kit.fit(placed, region_w, region_h, scale)
    plan = at(bool(fold.folded))
    if fold.folded is None:
        fold.folded = shares[False] > FOLD_SHARE
        if fold.folded:
            plan = at(True)
    if fold.folded or shares[False] <= keep.COVER_LIMIT:
        plan.peek = None
    return plan
