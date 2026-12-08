# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which area a card shows over (split from ``card_host``, 500-line rule; doc/angelo/ui_kit.rst, "Cards over the 3D
view").

The one the card asks for (``target_area``: the chat hint's area under the top bar's Chat button), else the largest
3D view, while what Blender draws over it (``view_overlap``) leaves a span between its side strips at least as wide
as the narrowest usable card at the interface scale (``card_room.min_span``). Where it does not, the card shows over
the area of the window with the widest such span, so no control of it stands under the toolbar or the sidebar
(``card_room.width`` narrows it to that span). Before, at interface scale 2 in a 1024 x 700 window, the toolbar and the
sidebar left about 11 px of the 3D view and a review card's Accept stood under the sidebar: seen, never pressable
(2.2.0 card-rtl-corner review, MUST-1; the orchestrator's ruling: an existing surface, nothing hides the sidebar).
"""

from . import card_room, live_windows, view_overlap

CHAT_LANGUAGE = "angelo"   # console.language_id: the chat's console (console.is_chat), read without importing it.


def hosts(area):
    """Whether a card may stand over ``area``: a 3D view or the chat, canvases Angelo draws over, never an editor
    whose buttons would sit under the card (Properties, the Outliner: hover and keys reached the hidden button; the
    review of e7d89c4, SHOULD-2)."""
    space = getattr(getattr(area, "spaces", None), "active", None)
    return area.type == 'VIEW_3D' or (area.type == 'CONSOLE' and getattr(space, "language", None) == CHAT_LANGUAGE)


def _height(area):
    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
    return region.height if region is not None else 0


def free_span(area):
    """The width of ``area``'s main region left between the side strips drawn over it (its whole width without), or
    0 for an area without a main region."""
    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
    if region is None or not view_overlap.shown(region):
        return 0.0
    room, _covers = card_room.sort_overlays(region.width, region.height, view_overlap.over(area, region))
    return float(room[1] - room[0]) if room else float(region.width)


def choose(areas, scale, chosen=None, fallback=False):
    """The area a card shows over among ``areas`` (one window's): ``chosen`` (the card's own) when given, else the
    largest 3D view while its free span is usable (``card_room.min_span``), else the host (``hosts``: a 3D view or
    the chat) whose free span is widest among those at least that tall. Where none is usable either,
    the widest of them still is chosen: the card stands there at the narrowest width, never smaller (FR-12; the kit
    folds or scrolls it), never undefined. Without a 3D view among ``areas`` it is None, or with ``fallback`` (the
    window's views were left out as unable to hold the card: ``recheck``) the widest of the other hosts."""
    if chosen is not None:
        return chosen
    candidates = [a for a in areas if hosts(a)]
    views = [a for a in candidates if a.type == 'VIEW_3D']
    view = max(views, key=lambda a: a.width * a.height, default=None)
    if view is None and not fallback:
        return None
    if view is not None and free_span(view) >= card_room.min_span(scale):
        return view
    tall = [a for a in candidates if _height(a) >= card_room.min_span(scale)]   # Never a strip like the Timeline.
    best = max(tall or candidates, key=free_span, default=view)
    return best if view is None or free_span(best) > free_span(view) else view


def target_area(window, card=None, avoid=()):
    """The area ``card`` shows over in ``window`` (``choose``), or None without a 3D view or an area it asks for.
    ``avoid``: area pointers found unable to hold it (``recheck``)."""
    import bpy
    chosen = getattr(card, "target_area", None)
    areas = [a for a in live_windows.areas(window) if a.session_uid not in avoid]
    if chosen is not None:   # A card that places itself (the chat hint): its area, else the largest 3D view, as
        views = [a for a in areas if a.type == 'VIEW_3D']   # it was designed (never the chat its button hides).
        picked = chosen(window)
        if picked is not None and picked.session_uid not in avoid:
            return picked
        return max(views, key=lambda a: a.width * a.height, default=None)
    return choose(areas, bpy.context.preferences.system.ui_scale, fallback=bool(avoid))


def holds(plan, area):
    """Whether ``area``'s main region holds the laid-out card whole (``plan.card``, at the interface scale): a card
    taller than it stands with its lower part outside it, where Blender gives a press to the area beside it."""
    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
    if plan is None or region is None:
        return True
    _x, y, _w, h = plan.card
    return y >= -0.5 and y + h <= region.height + 0.5


_moving = [None]   # The card a scheduled move is for (one at a time).
_short = [None, set()]   # The shown card and the areas found too short for it (never tried again for it).


def recheck(state, window, area):
    """From the card's draw: when the area it shows over no longer gives it a usable span (its sidebar grew, the
    interface scale changed after it was shown), or a card that chose its own area (``target_area``: the chat hint
    under the Chat button) finds it too short to hold it whole at the interface scale (``holds``: a 190 px Outliner
    under the button, where the hint's Got it fell below the region and Blender gave the press to Properties), and
    ``target_area`` now picks another one, a timer moves it there, the same card and its state (``move``): closing it
    would end it (a review card's close is Cancel; a sheet forgets a typed key). Never from the draw itself. An area
    found too short is never tried again for that card, so two short areas never trade it back and forth."""
    import bpy
    card = state.card
    if window is None or _moving[0] is card:
        return
    if _short[0] is not card:
        _short[0], _short[1] = card, set()
    scale = bpy.context.preferences.system.ui_scale
    if getattr(card, "target_area", None) is not None:
        if holds(state.plan, area):
            return
        _short[1].add(area.session_uid)
    elif area.type != 'VIEW_3D':
        pass   # Handed to the chat: back over the 3D view once ``choose`` picks it again (its span is usable again).
    elif free_span(area) >= card_room.min_span(scale):
        if state.plan is None or card_room.band(state.plan) >= card_room.MIN_BAND * scale:
            return
        _short[1].add(area.session_uid)   # No band above its covers for its title and a row (card_room.place).
    avoid = frozenset(_short[1])
    better = target_area(window, card, avoid)
    if better is None or better.session_uid == area.session_uid:
        # No area with room: it stays, partly under the side strips, and the person is told once how to free it
        # (``card_host_input.tell_cramped``; break-it reviews of card-rtl e7d89c4 N5 and e959718f024 N4).
        state.cramped = getattr(card, "target_area", None) is None and free_span(area) < card_room.min_span(scale)
        return
    pointer, _moving[0] = window.session_uid, card

    def later(live):   # The window, waited for while it is between screens (live_windows.deferred); None once gone.
        _moving[0] = None
        move(card, live, avoid)
        return None
    bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(pointer), later),
                            first_interval=0.01)


def move(card, window, avoid=()):
    """Move the shown ``card`` to the area ``target_area`` picks in the live ``window`` now (None, the window gone:
    nothing), the same card and state: its C regions and cover leave the old area (``card_host_input.released``; an
    area already gone took them with it: the chat closed or re-docked under a card, which closing would have
    cancelled), the new area's editor gets the card's draw handler, and the plan is laid out again there with no aim,
    arming, focus or scroll carried over (reviews N3). The modal operator is the window's, so input follows. The
    window is handed in (``live_windows.deferred`` for ``recheck``'s timer), never looked up here."""
    from . import card_host, card_host_input
    state = card_host._active
    if window is None or state is None or state.card is not card or window.session_uid != state.window:
        return False
    old = next((a for a in live_windows.areas(window) if a.session_uid == state.area), None)
    new = target_area(window, card, avoid)
    if new is None or (old is not None and new.session_uid == old.session_uid):
        return False
    if old is not None:
        card_host_input.released(window, old)
        old.tag_redraw()
    space = type(new.spaces.active)
    if space not in card_host._handlers:
        card_host._handlers[space] = space.draw_handler_add(card_host._draw, (), 'WINDOW', 'POST_PIXEL')
    state.area, state.plan, state.plan_key, state.axis, state.host = new.session_uid, None, None, None, new.type
    state.ui.hover = state.ui.pressed = state.ui.focus = state.ui.pointer = None   # pointer: its tooltip's place.
    state.ui.scroll = {}   # The old area's scroll offsets were for its geometry (review of e959718f024, N3).
    state.arming, state.keyboard = None, False
    state.drag, state.rebase = None, False   # A drag in progress or let go was in the old area's pixels (N3);
    undrag = getattr(card, "undrag", None)   # a card that keeps where it was dragged forgets it (card_host_input).
    if undrag is not None:
        undrag()
    new.tag_redraw()
    return True
