# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Markup's paid card held to ``disclosure_gate`` in the viewer: what floats over it (Blender's Adjust Last Operation
panel), withholding its paid answer when covered, and whether the viewer's layout changed since the card was planned
(size, scale, side covers, that panel). Split from ``markup_overlay`` (its 500-line limit)."""

from . import chat_view, markup_layout as ml


def layout_changed(state, area, region):
    """Whether the plan's layout key (size, scale, side covers: ``_draw``) differs from the view's now."""
    from .chat_launcher import insets as covered
    key = state.plan_key
    return (tuple(key[:3]) != (region.width, region.height, chat_view.ui_scale())
            or tuple(key[6]) != tuple(sides(covered(area.regions, region)))
            or key[7] != hud_cover(area, region))


def hud_cover(area, region):
    """Where the Adjust Last Operation panel floats over the view (region pixels, y up), or None: Blender draws it
    after the viewer, so a paid card under it is not wholly seen (Codex review r4)."""
    from .ui_text import is_rtl
    for other in area.regions:
        if other.type == 'HUD' and other.width > 1 and other.height > 1:
            x = other.x - region.x
            if is_rtl():   # In the chrome's own (mirrored) coordinates, as the card's rectangle is.
                x = region.width - x - other.width
            return (x, other.y - region.y, other.width, other.height)
    return None


def withhold_under(plan, cover):
    """A paid card the panel covers in part offers no Run: its answer drawn off and without a hit."""
    card = plan.get("card")
    if not cover or not card or not ml.overlaps(card, cover):
        return
    plan["card_text"] = dict(plan.get("card_text") or {}, whole=False)
    plan["hits"] = [hit for hit in plan["hits"] if (hit[1], hit[2]) != ("answer", True)]
    for answer in plan.get("answers") or ():
        if answer["value"]:
            answer["enabled"] = False


def card_lines(card):
    """The card's translated title and lines, measured at draw time so its rows (and whether Run is offered) follow
    the language, the scale and the view (``markup_layout.card_text``); None with no card."""
    from .markup_chrome import _label
    return (_label(card[0]), tuple(_label(line) for line in card[1])) if card else None


def sides(insets):
    """The view's side covers in the chrome's own coordinates, which a right-to-left language mirrors as it draws
    (``markup_draw``: ``canvas_rtl.begin``): a region over the view's right edge covers the layout's left there, so
    the sides swap, or the card's disclosure could sit under the sidebar (Codex MUST 6). The picture never mirrors."""
    from .ui_text import is_rtl
    return (insets[1], insets[0], insets[2]) if is_rtl() else tuple(insets)


def stale(state, area, region):
    """Whether the view's size, scale or covers changed since its last draw: then no press or armed key lands on the
    old plan (a paid answer the new layout may not show whole), and the next draw lays it out again (Codex r2/r3)."""
    if not state.plan_key or not layout_changed(state, area, region):
        return False
    from . import canvas_focus
    state.ui["pressed"] = None
    canvas_focus.cancel_arm(state.ui)
    area.tag_redraw()
    return True

