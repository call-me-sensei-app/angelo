# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the chat draws over its transcript after the transcript, known before the transcript draws (``chat_covers``).

The Rules page, the @-mention list, the blocked-tool notice and a resting pointer's tooltip are drawn after the
transcript and cover its bottom or
top. Each is a cover (``chat_covers.cover`` when it is drawn); an approval card drawn beneath one must also know it
while it is drawn, so that it does not offer Approve with its disclosure hidden (approval_disclosure; Codex review of
6a7d3ba4f72). ``rects`` gives each one's rectangle from the same layout its draw uses, for ``chat_covers.ahead``: one
source of truth for every cover, read by the gate and by the chat's input alike (``viewport``, called by ``chat_view``
with the transcript's viewport, whose width is the chat's).
"""


def viewport(view, state, controller, rect, composer_top):
    """This frame's transcript viewport (``state["message_viewport"]``, ``rect``) and, registered before the
    transcript draws, the overlays that will be drawn over it as covers (``chat_covers.ahead``)."""
    from .chat_covers import ahead
    state["message_viewport"] = rect
    ahead(state, rects(view, state, controller, rect, rect[2], composer_top))


def rects(view, state, controller, viewport, width, composer_top):
    """The rectangles (chat layout points) of the overlays this frame will draw over the transcript; None skipped by
    ``chat_covers.ahead``. ``composer_top``: the composer's top edge, which the list and the notice rest on (offsets as
    ``chat_view`` draws them)."""
    from . import chat_start_states, composer_mention_ui, rules_sheet
    found = [composer_mention_ui.rect(state, 16, composer_top + 4, width)]
    if rules_sheet.is_open(state):
        found.append(rules_sheet.cover(view, state, controller, viewport))
    blocked = chat_start_states.blocked_layout(view, state, width, composer_top + 8)
    found.append(blocked[1] if blocked else None)
    # The tooltip of a resting pointer, where the last draw painted it (canvas_controls: a cover once drawn, after
    # the transcript); it can lie over a card's footer when the hovered control sits just below it.
    found.append(state.get("tip_rect"))
    return found
