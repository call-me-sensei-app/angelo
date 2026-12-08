# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""``disclosure_gate`` for a ``card_kit`` card: whether a disclosure the card laid out is still in view once placed.

A card taller than its view scrolls below its heading while its last row of actions stays pinned as a footer
(``card_kit_fit.auto_scroll``), so a price laid out above that row can scroll out of sight while the action that bills
it stays clickable (2.2.0 audit of F5final16: AI Render's billing paragraph). A card that gates a commit action is
therefore planned twice when needed: once offering the action, and, when the placed card shows its disclosure only in
part, again with the action withheld and its own hint in the action's place (``plan``). Draw-only; no bpy.
"""


def span(builder, top, bottom):
    """``(rect, clip)`` for ``disclosure_gate.Gate.part``: the laid-out span ``top``..``bottom`` (card pixels from its
    top, as ``Builder.y`` counts) and the part of the card the person sees once it is placed (None: all of it)."""
    rect = (0.0, top, 1.0, max(0.0, bottom - top))
    section = builder.section
    if not section or section.get("shown") is None or not section["top"] <= top < section["bottom"]:
        return rect, None   # Not in a scrolling window: placed inside the view whole (card_room.place).
    window = section["top"] + section["offset"]   # The section's content shown from here, ``shown`` tall.
    return rect, (0.0, window, 1.0, section["shown"])


def clear_of_strips(placed):
    """Whether the placed card lies within the free span between the side strips drawn over its view (``Plan.span``,
    ``card_room.span``): a card wider than that span sits partly under a panel, and so may its disclosure (Codex r3)."""
    span, card = getattr(placed, "span", None), getattr(placed, "card", None)
    if not span or not card:
        return True
    return span[0] - 0.5 <= card[0] and card[0] + card[2] <= span[1] + 0.5


def plan(build, place, ui=None):
    """The placed plan of a card whose ``build(shown)`` lays it out (``shown``: whether its disclosure was in view the
    last time it was placed, so its action may be offered) and returns ``(builder, in_view)``, ``in_view()`` answering
    for the placed builder. Placed offering the action; when its disclosure then is not wholly in view, laid out and
    placed again withholding it. ``place(builder)`` places a builder. ``ui``: the card's ``card_kit.UiState``, whose
    Tab follow and scroll offsets the first placement may settle: the second starts from them as they were, so it
    settles them for its own layout (a focused row stays in view when the withheld layout adds its hint).

    The second placement keeps what the first found no window could show whole (``Plan.withheld``)."""
    saved = (getattr(ui, "followed", None), dict(ui.scroll)) if ui is not None else None
    builder, in_view = build(True)
    placed = place(builder)
    if in_view() and clear_of_strips(placed):
        return placed
    if saved is not None:
        ui.followed, ui.scroll = saved[0], dict(saved[1])
    builder, _ = build(False)
    again = place(builder)
    # What the offering placement found no window here could show whole (card_kit_section.moved: a whole-only control
    # taller than the room) stays withheld in the plan that is drawn, which shows its own hint and no hit for it.
    if getattr(placed, "withheld", None) and hasattr(again, "withheld"):
        again.withheld = frozenset(again.withheld) | frozenset(placed.withheld)
    return again
