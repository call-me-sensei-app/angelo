# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tab reaches every control of the intersecting transcript blocks, including off-screen controls of those blocks,
plus one previously focused off-screen block target retained for reveal (``canvas_focus.key``'s ``reach``).

The chat registers its transcript's controls clipped to the part on screen, for the pointer, the ring and every grant
(``chat_view``). Tab moved through those only, so a card's Go with this or Approve scrolled out of view within a
partially visible block could not be reached from the keyboard, and Tab never scrolled (2.2.0 UI/UX audit). Wholly
unseen transcript blocks are not drawn and must be scrolled into view before Tab can discover their controls.

``note`` keeps, from the draw, the intersecting transcript blocks' controls before clipping (never through
``chat_guard.shown_approvals``: a control off screen was not drawn, so no card is recorded as seen); ``reach`` is the
chat's Tab order: the rows above the transcript (the usage bar, the history strip), the transcript top to bottom, then
those below it (the pending tray, the composer), each in reading order. Landing on a control off screen asks the next
draw to scroll the transcript by just enough to show it (``reveal``, applied in ``scrolled``); a control is only ever
activated on screen (``canvas_focus.key``). Pure: no Blender.
"""

from . import canvas_focus

# Room left around a control brought into view, for its focus ring: 6 layout pixels (the chat lays out unscaled, so
# 6 px x scale on screen), the card kit's rule (card_kit_fit.follow_focus): one rule for every Angelo surface.
MARGIN = 6


def _find_block_hit(entries, key):
    return next(((block_key, rel) for target, block_key, rel in entries if target == key), None)


def note(state, transcript, shown, *, block_hits=None, block_bounds=None, painted_blocks=None, viewport_height=None):
    """At the draw: ``transcript`` the intersecting blocks' hits before clipping, ``shown`` how many of ``state["hits"]``
    (its first ones) are the transcript's after clipping. Preserves one previously focused transcript control's block
    identity so scrolling its entire block off screen (not in ``painted_blocks``) still lets Return reveal it instead of
    submitting the draft; a painted block that withholds its control does not synthesize an invisible hit so Return
    consumes the first press and retires focus. Wholly unseen blocks must be scrolled into view before Tab discovers
    their controls."""
    reach_hits = canvas_focus.controls(transcript)
    session = state.get("session")
    previous_hits = state.get("transcript_block_hits") or ()
    previous_session = state.get("transcript_block_session")
    previous_reach = state.get("transcript_reach") or ()
    current_hits = tuple(block_hits) if block_hits is not None else ()
    state["transcript_block_hits"] = current_hits
    state["transcript_block_session"] = session
    focus = state.get("focus")
    anchor = state.get("transcript_focus_anchor")
    if focus is None or (anchor is not None and (anchor[0] != session or anchor[1] != focus)):
        anchor = None
    if focus is not None:
        if (found := _find_block_hit(current_hits, focus)) is not None:
            anchor = (session, focus, found[0], *found[1])
        elif anchor is None and previous_session == session and (found := _find_block_hit(previous_hits, focus)) is not None:
            anchor = (session, focus, found[0], *found[1])
        elif anchor is None and block_hits is None and previous_session == session \
                and any((h[1], h[2]) == focus for h in previous_reach):
            anchor = (session, focus, None, 0, 0, 0, 0)
    state["transcript_focus_anchor"] = anchor
    if (anchor is not None and anchor[2] is not None and focus == anchor[1]
            and anchor[2] not in (painted_blocks or ())
            and not any((hit[1], hit[2]) == focus for hit in reach_hits)
            and (viewport_height is None or viewport_height > 0)):
        bounds = (block_bounds or {}).get(anchor[2])
        if bounds is not None:
            bottom, block_h = bounds
            rx, rel_top, rw, rh = anchor[3:]
            ry = max(bottom, min(bottom + block_h - rh, bottom + block_h - rel_top - rh))
            reach_hits.append(((rx, ry, rw, rh), focus[0], focus[1]))
    state["transcript_reach"] = reach_hits
    state["transcript_shown"] = shown
    state["transcript_drawn"] = (state.get("history_scroll", 0), state.get("history_start"),
                                 state.get("history_transition"), state.get("transcript_scroll_gen", 0))


def owns_focus(state, key):
    """Whether ``key`` was a focused transcript control (still anchored, or drawn in the last transcript frame)."""
    if key is None:
        return False
    session = state.get("session")
    anchor = state.get("transcript_focus_anchor")
    if anchor is not None and anchor[0] == session and anchor[1] == key:
        return True
    return (state.get("transcript_block_session") == session
            and (_find_block_hit(state.get("transcript_block_hits") or (), key) is not None
                 or any((hit[1], hit[2]) == key for hit in state.get("transcript_reach", ()))))


def reach(state):
    """The chat's focusable hits in Tab order (``drawn=True``), or None before a draw noted them."""
    viewport, hits = state.get("message_viewport"), state.get("hits", [])
    if viewport is None or "transcript_reach" not in state:
        return None
    rest = hits[state.get("transcript_shown", 0):]
    top = viewport[1] + viewport[3]
    above = [hit for hit in rest if hit[0][1] >= top - 1]
    below = [hit for hit in rest if hit[0][1] < top - 1]
    ordered = []
    for group in (above, state["transcript_reach"], below):
        for key in canvas_focus.focus_order(group):
            ordered.append(next(hit for hit in group if (hit[1], hit[2]) == key))
    return ordered


def reveal(state, rect):
    """Ask the next draw to scroll the transcript so ``rect`` (layout pixels, as last drawn) is whole on screen with
    its ring's room, once per focus change (the wheel may scroll it away again; nothing re-snaps). Content moves down
    by the overshoot above the transcript's top, or up by the overshoot below its bottom; a control taller than the
    transcript shows its top, as much as fits."""
    viewport = state.get("message_viewport")
    if viewport is None:
        return
    bottom, top = viewport[1], viewport[1] + viewport[3]
    drawn, y = state.get("transcript_drawn"), rect[1]
    if drawn is not None and not state.get("history_transition"):
        y += drawn[0] - state.get("history_scroll", drawn[0])
    if y + rect[3] + MARGIN > top or rect[3] + 2 * MARGIN > top - bottom:
        state["reveal_by"] = y + rect[3] - top + MARGIN
    elif y - MARGIN < bottom:
        state["reveal_by"] = -(bottom - y + MARGIN)
    else:
        state.pop("reveal_by", None)


def scrolled(state, scroll):
    """The transcript's scroll for this draw (measured up from the newest row) with a pending ``reveal`` applied; the
    draw clamps it to the content."""
    return scroll + state.pop("reveal_by", 0)
