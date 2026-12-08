# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The transcript's thin, auto-hiding scrollbar, and trackpad scrolling.

API (``chat_view`` calls these):
    draw(state, scroll)    after the transcript, inside its scissor (``state["message_viewport"]``, ``max_scroll``)
    handle(event, state, area, x, y, session, scrolls, scale=1.0) -> True when it was the bar's, a wheel or a trackpad
        pan (``scroll_input``: the system's scroll direction, as Blender's views; ``scale``: window pixels per unit)

The transcript's scroll is measured up from the newest row (0 = at the bottom), as ``chat_view`` keeps it. The
bar shows while the pointer is over the transcript, for a moment after any scroll and while it is dragged; it
widens under the pointer. Dragging the thumb scrolls proportionally; a click on the track jumps there. Nothing is
drawn when everything fits.
"""

import time

from . import live_windows, scroll_input, ui_kit_rows

WIDE, MARGIN, MINIMUM = 8, 4, 28  # The hit strip; the drawn bar is the kit's (ui_kit_rows.draw_scrollbar).
LINGER = 1.2
_HIT = 14


def _geometry(state):
    viewport, max_scroll = state.get("message_viewport"), state.get("max_scroll", 0)
    if not viewport or max_scroll <= 0 or viewport[3] < 40:
        return None
    x, y, width, height = viewport
    total = height + max_scroll
    thumb = max(MINIMUM, (height - 8) * height / total)  # As ui_kit_rows.scrollbar_rects places it.
    track = (x + width - MARGIN - WIDE, y + 4, WIDE, height - 8)
    return track, thumb, max_scroll


def _thumb_rect(geometry, scroll):
    track, thumb, max_scroll = geometry
    y = track[1] + (track[3] - thumb) * min(1, max(0, scroll / max_scroll))
    return track[0], y, track[2], thumb


def draw(state, scroll):
    from . import chat_view as view
    geometry = _geometry(state)
    state["scrollbar"] = None
    if not geometry:
        return
    dragging = bool(state.get("scroll_drag"))
    if not (dragging or state.get("scroll_hover") or time.monotonic() - state.get("scroll_time", 0) < LINGER):
        return
    viewport, max_scroll = state["message_viewport"], geometry[2]
    content, visible, offset = viewport[3] + max_scroll, viewport[3], max_scroll - scroll  # Offset from the top.
    ui_kit_rows.draw_scrollbar(view, viewport, 1.0, content, visible, offset,
                               hover=state.get("scroll_hover") == "bar", dragging=dragging)
    state["scrollbar"] = ui_kit_rows.scrollbar_rects(viewport, content, visible, offset, 1.0)


def _set(scrolls, session, state, value):
    old = state.get("history_scroll", scrolls.get(session, 0))
    new = max(0, min(state.get("max_scroll", 0), value))
    scrolls[session] = state["history_scroll"] = new   # The view's own.
    if new != old:
        state["transcript_scroll_gen"] = state.get("transcript_scroll_gen", 0) + 1
        from . import chat_welcome_scroll
        chat_welcome_scroll.cancel_band_arm(state, "transcript")
    state["scroll_time"] = time.monotonic()
    _fade_later()


def end_bar_drag(state, commit=True, owner=None):
    """A drag of the transcript's bar ends, its release landing anywhere (``composer_input.end_drag`` runs for every
    release, in the chat or not): at either end of the loaded page the history moves to that end of the conversation
    (the thumb at the top: the first page; at the bottom: the latest), and the bar fades later. ``commit`` False: a
    cancel, no release (the window lost focus): the drag ends where it is, no page step. It pages only in the chat area
    (``owner``: its ``as_pointer``) and conversation the drag began in. False with no drag."""
    drag = state.pop("scroll_drag", None)
    if drag is None:
        return False
    began = drag[2] if len(drag) > 2 else (None, None)
    commit = commit and began[1] == state.get("session") and (owner is None or began[0] == owner)
    start, end, count = state.get("history_range", (0, 0, 0))
    current = state.get("history_scroll", 0)
    if commit and ((current >= state.get("max_scroll", 0) and start > 0) or (current <= 0 and end < count)):
        from . import chat_history
        chat_history.move(state, "first" if current > 0 else "latest")
    state["scroll_time"] = time.monotonic()
    _fade_later()
    return True


def _redraw_chats():
    import bpy
    from . import console
    for _window, area in live_windows.window_areas(bpy.context.window_manager):
        if console.is_chat(area):
            area.tag_redraw()


def _fade_later():
    """One redraw after the linger time, so the bar hides by itself."""
    import bpy
    if not bpy.app.timers.is_registered(_fade):
        bpy.app.timers.register(_fade, first_interval=LINGER + 0.05)


def _fade():
    _redraw_chats()
    return None


def handle(event, state, area, x, y, session, scrolls, scale=1.0):
    geometry = _geometry(state)
    viewport = state.get("message_viewport")
    if event.type == 'TRACKPADPAN':
        if not viewport or not viewport[1] <= y <= viewport[1] + viewport[3]:
            return False
    if event.type in scroll_input.SCROLL_EVENTS:
        # Measured up from the newest row: the view moving up (earlier rows) is a larger scroll.
        # A short viewport can show one text line. Leave enough overlap between wheel positions to land on it.
        step = min(66, max(1, viewport[3] - state.get("font_size", 12) - 4)) if viewport else 66
        delta = scroll_input.view_up(event, step, scale)
        current = scrolls.get(session, 0)
        start, end, count = state.get("history_range", (0, 0, 0))
        if ((delta > 0 and current >= state.get("max_scroll", 0) and start > 0)
                or (delta < 0 and current <= 0 and end < count)):
            from . import chat_history
            chat_history.move(state, "earlier" if delta > 0 else "later")
        else:
            _set(scrolls, session, state, current + delta)
        area.tag_redraw()
        return True
    drag = state.get("scroll_drag")
    if event.type == 'MOUSEMOVE':
        if drag and geometry:
            track, thumb, max_scroll = geometry
            travel = max(1, track[3] - thumb)
            _set(scrolls, session, state, drag[1] + (y - drag[0]) * max_scroll / travel)
            area.tag_redraw()
            return True
        hover = None
        viewport = state.get("message_viewport")
        if viewport and geometry and viewport[1] <= y <= viewport[1] + viewport[3] and 0 <= x <= viewport[2]:
            track = geometry[0]
            hover = "bar" if track[0] - _HIT / 2 <= x <= track[0] + track[2] + MARGIN else "transcript"
        if hover != state.get("scroll_hover"):
            state["scroll_hover"] = hover
            area.tag_redraw()
        return hover == "bar"
    if event.type == 'LEFTMOUSE' and event.value == 'RELEASE' and drag:
        state["history_scroll"] = scrolls.get(session, 0)
        end_bar_drag(state)
        area.tag_redraw()
        return True
    if event.type == 'LEFTMOUSE' and event.value == 'PRESS' and geometry and state.get("scroll_hover") == "bar":
        track, thumb, max_scroll = geometry
        if not track[1] <= y <= track[1] + track[3]:
            return False
        _, ty, _, th = _thumb_rect(geometry, scrolls.get(session, 0))
        if not ty <= y <= ty + th:  # The track: jump so the thumb centres on the pointer.
            _set(scrolls, session, state, (y - thumb / 2 - track[1]) / max(1, track[3] - thumb) * max_scroll)
        state["scroll_drag"] = (y, scrolls.get(session, 0), session)   # session: (its area, its conversation).
        area.tag_redraw()
        return True
    return False
