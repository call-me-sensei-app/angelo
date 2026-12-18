# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pointer rules of ``card_host``'s cards: when a press on a grant counts, and the cursor. Split from ``card_host``
(500-line rule), which imports these names.

A card that names a ``drag_action`` (its title bar, ``card_kit_header.title_handle``) is dragged by a press there and
a move (``dragged``); a press there and a release without a move is the title bar's own click, when it has one
(``release_action``: a folded card's title row opens it), never the drag's action.

A card names the controls that grant in ``grants`` (the preview review card's confirmation and Accept). They take a
press only once armed (``approval_arming``: their shield has passed since they were drawn where they are, the
pointer moved into them since, and the window's focus has not changed since), and the keyboard only once the
person focused them and their shield has passed; a card's keyboard default is never a grant.
"""

from . import approval_arming
from .ui_kit_select_state import has_live_popover
from .ui_text import n_, rpt_

CRAMPED = n_("Part of this card is under the toolbar or sidebar: T and N hide them")

BUTTONS = frozenset({'LEFTMOUSE', 'RIGHTMOUSE', 'MIDDLEMOUSE'})   # Presses that leave a field (keeps_key).


def grants(card):
    return getattr(card, "grants", frozenset())


def held_window(state):
    """The live window of ``state`` (whose ``window`` is a session number) for the calls that key a window by its
    address (grant_focus, grant_hints, canvas_focus); None once it closed."""
    import bpy
    from . import live_windows
    return live_windows.find(bpy.context.window_manager, live_windows.session(state.window), live=False)


def sync(state, region=None):
    """The card's plan as drawn now: where each of its grants is (``approval_arming.Arming.drawn``, in its layout,
    where input maps the pointer), and, from its draw in ``region``, the axis it is mirrored about (``state.axis``:
    its own rectangle's, in a right-to-left language; ``card_room.axis``) and C's consent regions where that draw puts
    them on screen (grant_guard.canvas_regions, never mirrored again there)."""
    if state.arming is None:
        state.arming = approval_arming.Arming(state.window)
    granting = grants(state.card)
    hits = getattr(state.plan, "hits", None) or []
    state.arming.drawn([((action, value), rect) for rect, action, value in hits if action in granting])
    if region is not None:
        import bpy
        from . import canvas_focus, grant_focus, grant_guard
        state.axis = mirror_axis(state.plan)
        mine = [canvas_focus.retag(h, h[0], h[1], ident(state, h[2])) for h in drawn_hits(hits, state.axis)]
        focus = state.ui.focus if state.keyboard else None
        grant_focus.keep_visible(bpy.context.window, "card", mine, PREFIX, region=region)
        grant_guard.canvas_regions(bpy.context.window, region, "card", mine, 1.0, False, prefix=PREFIX,
                                   shielded=granting, focus=(focus[0], ident(state, focus[1])) if focus else None)
        x, y, width, height = state.plan.card if state.plan is not None else (0, 0, 0, 0)
        if getattr(state.card, "modal", False):   # Its scrim: a press anywhere on the view is the card's.
            x, y, width, height = 0, 0, region.width, region.height
        _cover(bpy.context.window, region, (int(region.x + x), int(region.y + y), int(width), int(height)))
        rebased(state)


def rebased(state):
    """A drag let go (``release_action``) is anchored where its card is drawn now: on the layout its last move made."""
    if getattr(state, "rebase", False) and state.plan is not None:
        state.rebase, (x, y, _w, h) = False, state.plan.card
        if callable(getattr(state.card, "drag", None)):
            state.card.drag(x, y + h)


def _cover(window, region, rect):
    """The card drawn over ``rect`` (window pixels; None: nothing), as a cover over every other surface's controls
    beneath it (the chat's, the Library's: ``GUARD.cover``, as ``flow_menu_guard``): a press there is the card's,
    never theirs. A cover only refuses: it grants nothing. Stated limit: C keeps one cover rect per surface, so the
    part of an open popover reaching past its card's rect is routed to the card in Python only (``card_kit.over``)."""
    from . import grant_guard
    authority = grant_guard._authority()
    if authority.available():
        try:
            authority.GUARD.cover(window.as_pointer(), "card", rect, region.as_pointer())   # C keys by address.
        except PermissionError as error:
            if rect is None:   # Cleared under an agent script (a script's file load), which may not change it.
                from .card_host_cover import _clear_after_script
                _clear_after_script(window.session_uid, region.session_uid)
            else:
                print("Angelo: the card's cover was not registered:", error)
        except (ValueError, TypeError, AttributeError) as error:   # An older guard: no cover.
            print("Angelo: the card's cover was not registered:", error)


def _checked_act(state, action, value, host):
    from . import card_kit, card_scene, grant_hints
    with card_scene.asking(host.window() if host is not None else None):
        if not card_scene.refused(state.card, action, host):
            grant_hints.key_answer(held_window(state), "card", PREFIX + action, ident(state, value), act, state, action, value, host)
    if card_kit.invalidate_popover(getattr(state, "plan", None), getattr(state, "ui", None), action=action, value=value,
                                   close=lambda a, v: grant_hints.key_answer(held_window(state), "card", PREFIX + a, ident(state, v), act, state, a, v, host)):
        state.plan_key = None


def keeps_key(state, event, host, region, pointer_events, dispatch=None):
    """Takes keys over an overlapping Blender region for open selects (via ``dispatch``, scene-checked) and active fields."""
    if event.type in pointer_events or event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
        if event.value == 'PRESS' and event.type in BUTTONS:   # A press given away ends typing; a wheel does not.
            end_editing(state.card)
        return False
    x, y = event.mouse_x - region.x, event.mouse_y - region.y
    if not (0 <= x < region.width and 0 <= y < region.height):
        return False   # Outside the view altogether: as before, never the card's.
    plan, ui = getattr(state, "plan", None), getattr(state, "ui", None)
    if plan is not None and (has_live_popover(plan, ui) or getattr(ui, "popover_swallow", None)):
        from . import card_kit
        if card_kit.popover_key(plan, ui, event, dispatch or (lambda a, v: _checked_act(state, a, v, host)), end_editing=lambda: end_editing(state.card)):
            return True
    if event.value != 'PRESS':
        return False
    from . import card_list_input   # The one dispatch: a key the card takes leaves the drawn lists stale (r13).
    if not card_list_input.card_key(state.card, event, host, plan, ui):
        return False
    if ui is not None and event.type in {'ESC', 'TAB'}:
        ui.popover_swallow = event.type
    return True


def _fields(card):
    """Every ``FieldState`` of ``card`` (held directly, in a dict, or declared via ``editor_fields``)."""
    from .ui_kit_field import FieldState
    for value in vars(card).values() if hasattr(card, "__dict__") else ():
        for item in (value.values() if isinstance(value, dict) else (value,)):
            if isinstance(item, FieldState):
                yield item
    declared = getattr(card, "editor_fields", None)
    if callable(declared):
        yield from declared()


def editing(card):
    return any(item.editing for item in _fields(card))


def end_editing(card):
    """Ends typing in every field of ``card`` (a press elsewhere leaves the field)."""
    live = [item for item in _fields(card) if item.editing]
    for item in live:
        item.editing = False
    return bool(live)


def takes(card, host_type, plan, x, y, kind, ui=None):
    """Whether ``card`` takes ``kind`` (``"pointer"`` / ``"move"`` / ``"key"``) at ``(x, y)`` over ``host_type``.
    Modal cards take all events; live selects take all keys; corner cards in 3D view take pointer presses/wheel on
    themselves, and over other hosts (chat) take all events while hovered."""
    if getattr(card, "modal", False) or (kind == "key" and (plan is not None or ui is not None)
                                         and has_live_popover(plan, ui)):
        return True
    on = plan is not None and x is not None and kit_over(plan, x, y)   # Its popovers too, past the card.
    return on and (host_type != 'VIEW_3D' or kind == "pointer")


def takes_at(state, area_pointer, x, y, kind):
    """``takes`` for the card ``state`` shows, asked by another surface of the area ``area_pointer`` (the chat's
    blocked notice, the session rail, the showcase) with the pointer at ``(x, y)`` (region pixels; None: not known).
    A field being typed in takes its keys wherever the pointer rests (card_host hands it the key first)."""
    if state is None or state.area != area_pointer:
        return False
    if kind == "key" and editing(state.card):
        return True
    if x is not None:   # As the card's own modal reads the pointer: in its layout, mirrored back in RTL.
        from . import canvas_rtl
        x = canvas_rtl.layout_x(x, getattr(state, "axis", None))
    return takes(state.card, state.host, state.plan, x, y, kind, getattr(state, "ui", None))


def kit_over(plan, x, y):
    from . import card_kit
    return card_kit.over(plan, x, y)


def come_forward(window):
    """card_host's handler made again ahead of a chat handler just made (``overlay_holds.keep_ahead``), for the same
    card and state: the old handler ends at its next event (its token is no longer the card's). Without it, a chat
    handler made again sat in front and took presses on a card over the chat first (review of e7d89c4, SHOULD-2)."""
    import bpy
    from . import card_host
    state = card_host._active
    if state is None or window.session_uid != state.window:
        return
    card_host._pending = state.card
    with bpy.context.temp_override(window=window):
        bpy.ops.angelo.card_host('INVOKE_DEFAULT')


def tell_cramped(operator, state):
    """Once per card shown where no area has room for it (``card_host_area.recheck``: it stands partly under the side
    strips), the status bar says which keys free it."""
    if getattr(state, "cramped", False) and not getattr(state, "told", False):
        state.told = True
        operator.report({'INFO'}, rpt_(CRAMPED))


def opened(state):
    """The card ``state`` shows has opened: its place in ``overlay_holds.keep_ahead``'s order."""
    from . import overlay_holds
    overlay_holds.opened("card", state)


def keep_ahead_of_the_chat(on):
    """Registers ``come_forward`` with the chat's overlays (``overlay_holds.AHEAD``), or removes it."""
    from . import overlay_holds
    if on:
        overlay_holds.AHEAD["card"] = come_forward
    else:
        overlay_holds.AHEAD.pop("card", None)


def release_all(state):
    """``released`` for the card ``state`` shows, wherever its window and area are now (unregister)."""
    if state is None:
        return
    try:
        import bpy
        from . import live_windows
        for window in live_windows.every_window(bpy.context.window_manager):
            if window.session_uid == state.window:
                for area in live_windows.areas(window):
                    if area.session_uid == state.area:
                        released(window, area)
    except (AttributeError, ReferenceError, RuntimeError):   # Blender is quitting: C drops them with the region.
        pass


def released(window, area):
    """The card in ``area`` of ``window`` closed: C's consent regions it registered go, and so does its cover, so
    nothing armed stays where no card is drawn and what it covered answers again."""
    from . import grant_focus, grant_guard
    grant_focus.forget(window, "card")
    region = next((r for r in getattr(area, "regions", ()) if r.type == 'WINDOW'), None)
    if region is None:
        return
    try:   # Closing always completes: a region gone with its file leaves C's regions to its own sweep.
        grant_guard.canvas_regions(window, region, "card", [], 1.0, False, prefix=PREFIX)
        _cover(window, region, None)
    except (AttributeError, ReferenceError, TypeError) as error:
        print("Angelo: a closed card's controls were not released:", error)


def mirror_axis(plan):
    """The x the card's draw mirrors about: its own rectangle's centre twice in a right-to-left language, else None."""
    from . import card_room
    from .ui_text import is_rtl
    return card_room.axis(plan.card) if plan is not None and is_rtl() else None


def drawn_hits(hits, axis):
    """``hits`` where a draw mirrored about ``axis`` (None: unmirrored) puts them on screen, in region pixels."""
    if axis is None:
        return list(hits)
    from . import canvas_focus
    return [canvas_focus.retag(h, (axis - h[0][0] - h[0][2], h[0][1], h[0][2], h[0][3]), h[1], h[2]) for h in hits]


PREFIX = "card."   # A card's grants are ticketed as "card.<action>" (grant_guard.ticketed).
_SERIAL = __import__("itertools").count(1)


def ident(state, value):
    """What C binds a card's control to: the card shown (its own serial) and the control's value. Every card host card
    draws on the one surface "card", most with value None, so without it a new card inherited the old one's shown
    time in C, and a key on it the old one's shield (the break-it review of 98423469593, S1)."""
    if getattr(state, "serial", None) is None:
        state.serial = next(_SERIAL)
    return (state.serial, value)


def key_refused(state, target):
    """A key on the focused grant ``target`` within its shield: the hint C recorded for it, or that Tab reaches it
    when C refused that focus (grant_hints)."""
    from . import grant_hints
    grant_hints.key_refused(PREFIX, target[0], ident(state, target[1]), window=held_window(state), surface="card")


def act(state, action, value, host):
    """The card's own act, in the grant scope of the person's press on it when it minted a ticket (grant_guard)."""
    from . import grant_guard
    try:
        grant_guard.ticketed(PREFIX, action, ident(state, value), state.card.act, action, value, host)
    except PermissionError as error:
        print("Angelo: a card's click was not taken as a grant:", error)


def moved(state, point, real=True, area=None, screen=None):
    """The pointer over the card's view at ``point`` (as laid out), or None when it left the view; ``real`` False: a
    move without motion (Blender's refresh, a window's activation), never a move into anything (approval_arming). The
    point is kept on the card's UI state too: two controls can share an action (a card's x and its Done), and a tooltip
    belongs to the one under the pointer (card_tips.due). With ``area`` (a move over the view), True while a
    press on the card's title bar drags it (``dragged``, by ``screen``: the point on screen, unmirrored)."""
    sync(state)
    was = getattr(state.ui, "pointer", None)
    state.ui.pointer = point
    state.arming.moved(point, real=real)
    if area is not None and state.plan is not None and getattr(state.plan, "peek", None) is not None and \
            _on(state.plan, was) != _on(state.plan, point):
        area.tag_redraw()   # A see-through card (card_fold) turns solid under the pointer, and back as it leaves.
    return area is not None and point is not None and dragged(state, screen or point, area)


def _on(plan, point):
    return bool(point) and kit_over(plan, point[0], point[1])


def lands(state, target, x=None, y=None):
    """Whether a press on ``target`` (``(action, value)``) at (x, y) counts: not where a control of a card that tracks
    its controls (the connection sheet: connect_settle) only just moved, nor an unarmed grant."""
    settle = getattr(state.card, "connect_settle", None)   # The card's own paint history (each opened card its own).
    if settle is not None and x is not None and not settle.lands(x, y):
        return False
    sync(state)
    if target[0] not in grants(state.card):
        return True
    activating = approval_arming.window_state(state.arming.owner)[2]
    if not activating and state.arming.armed(target):
        return True
    state.arming.pressed(target, activating=activating)   # Lands on nothing, and aims at it (approval_arming).
    return False


def key_lands(state, target):
    """Whether a keyboard activation of the focused ``target`` counts."""
    sync(state)
    return target[0] not in grants(state.card) or state.arming.key_armed(target)


def key(event, state, area, act):
    """Keyboard control of a modal card (``card_host``'s modal); True when the event was used. Tab and Shift+Tab move
    the focus through every control, scrolled out of the window or not (the layout brings the focused one into view:
    ``card_kit_fit.follow_focus``). Return and Space act on the focused control only while it is drawn: one the wheel
    has since scrolled wholly out of view comes back into view and nothing acts (the chat's rule, ``canvas_focus``;
    agreed with defects-210). Return with nothing focused is the card's default, never a grant; Escape its cancel.
    ``act(action, value)`` runs the card's act in its grant scope."""
    card, plan, ui = state.card, state.plan, state.ui
    order = plan.focus_order
    if event.type == 'TAB' and order:
        from . import canvas_focus, card_kit
        ring = (PREFIX + ui.focus[0], ident(state, ui.focus[1])) if state.keyboard and ui.focus in order else None
        if not canvas_focus.take_tab(held_window(state), "card", ring):   # Else the Tab hint's control, taken back.
            card_kit.tab_step(plan, ui, event.shift)   # By place: a control may be listed twice.
        state.keyboard = True
    elif event.type in {'RET', 'NUMPAD_ENTER', 'SPACE'} and not getattr(event, "is_repeat", False):
        if state.keyboard and ui.focus is not None and ui.focus not in order:
            return True   # Its focused control went away, was disabled (Connect while it checks) or is covered by a
        if not (state.keyboard and ui.focus in order) and getattr(plan, "covers", None):   # later popover: nothing.
            return True   # A popover is open over the card: no default runs beneath it (First Launch's Continue).
        target = (ui.focus if state.keyboard and ui.focus in order   # Never the card's default for a lost focus.
                  else (default(card), None) if event.type != 'SPACE' and default(card) in plan.hit_actions()
                  else None)   # A default drawn enabled (any value), not clipped away.
        if target is None or target[0] is None:
            return event.type == 'SPACE'
        if target == ui.focus and not any((action, value) == target for _rect, action, value in plan.hits):
            ui.followed, state.plan_key = None, None   # Out of view: laid out again, it comes back into view.
        elif not key_lands(state, target):
            key_refused(state, target)   # A grant within its shield: the hint C recorded.
            return True
        else:   # A focus C refused (since scrolled away, an agent's script): that Tab reaches it, not a refusal.
            from . import grant_hints
            grant_hints.key_answer(held_window(state), "card", PREFIX + target[0], ident(state, target[1]), act, *target)
    elif event.type == 'ESC':
        act(card.cancel_action, None)
    else:
        return False
    area.tag_redraw()
    return True


def default(card):
    """The card's keyboard default (Return with nothing focused), never a grant."""
    action = card.default_action
    return None if action in grants(card) else action


def cursor(window, state, name):
    if state.cursor != name:
        state.cursor = name
        try:
            window.cursor_set(name)
        except (RuntimeError, TypeError):
            pass


def measure(ui, area, region):
    """What is drawn over this view, into the card's ``ui`` (region pixels): the shelf (``bottom_inset``), the side
    strips' free span and the other rectangles (``card_room``): every region Blender draws over the view
    (``view_overlap``: the toolbar, the sidebar, the header, the tool header, the footer, the asset shelf, Adjust Last
    Operation) and the shelf's Media Studio and Generation Flows pills. Returned for the plan's cache key."""
    from . import asset_shelf_add, card_room, view_overlap
    ui.bottom_inset = bottom_inset(area, region)
    if area.type != 'VIEW_3D':   # Over the chat: above its composer, which stays the person's (e959718f024, MUST-1).
        composer = composer_rect(area)
        if composer:
            ui.bottom_inset = max(ui.bottom_inset, float(composer[1] + composer[3]))
    clipped = view_overlap.over(area, region)
    placed = asset_shelf_add.places.get(area.session_uid)
    for x, y, w, h in ([rect for _action, rect in placed[1]] if placed else []):   # Window pixels, clipped to it.
        x0, y0 = max(x, region.x), max(y, region.y)
        x1, y1 = min(x + w, region.x + region.width), min(y + h, region.y + region.height)
        if x1 > x0 and y1 > y0:
            clipped.append(('PILL', (x0 - region.x, y0 - region.y, x1 - x0, y1 - y0)))
    ui.room, ui.covers = card_room.sort_overlays(region.width, region.height, clipped)
    from . import session_rail   # The header and the tool header, where they overlap the view (region overlap).
    ui.top_inset, ui.view_w = float(session_rail.top_inset(area.regions, region)), float(region.width)
    return ui.bottom_inset, ui.room, ui.covers, ui.top_inset, ui.view_w


def composer_rect(area):
    """The chat's composer as it last drew in ``area``, in region pixels (x laid out left to right), or None.
    ``chat_composer.draw`` records it in the chat canvas's points, which are ``chat_view.ui_scale()`` region pixels
    each: read as pixels, a card handed to the chat at interface scale 2 stood over half the composer's text."""
    from . import chat_view
    rect = chat_view._views.get(area.session_uid, {}).get("composer_card")
    if not rect:
        return None
    scale = chat_view.ui_scale()
    return tuple(float(value) * scale for value in rect)


def bottom_inset(area, region):
    """How far up from the bottom of ``region`` the area's asset shelf (and its header) covers it: Texture Paint,
    Sculpt and the other paint modes overlay one, and a corner card placed under it lost its buttons (2.2.0 Pixel Art
    result card under the brush shelf)."""
    inset = 0.0
    for other in area.regions:
        if other.type in {'ASSET_SHELF', 'ASSET_SHELF_HEADER'} and other.width > 1 and other.height > 1 \
                and other.y <= region.y + 1:
            inset = max(inset, float(other.y + other.height - region.y))
    return inset


def pointer_for(card, target):
    """The cursor over ``target``: four arrows over a card's drag handle, a hand over a control."""
    if target is None:
        return "DEFAULT"
    if target[0] == getattr(card, "drag_action", None) and callable(getattr(card, "drag", None)):
        return "SCROLL_XY"
    return "HAND"


DRAG_SLOP = 4   # Pixels (times the scale) the pointer moves after a press on the title bar before it is a drag.


def dragged(state, point, area):
    """Called on every move over the card's view (``point``: on screen, region pixels). While the press on the card's
    ``drag_action`` lasts and the pointer has moved past ``DRAG_SLOP``, the card's top-left goes where the pointer took
    it: where it was drawn at the press plus the pointer's travel since (``card.drag(x, top)``, region pixels, y up),
    so a quick drag whose moves Blender folded into one still lands under the pointer, and a right-to-left card (drawn
    mirrored about itself) follows the pointer the same way. ``Builder.place`` keeps it inside the view and below its
    headers; the next press starts from where it is drawn, so pushing it at an edge leaves no slack to win back. True
    while the press on the title bar lasts."""
    card, pressed = state.card, state.ui.pressed
    action = getattr(card, "drag_action", None)
    drag_fn = getattr(card, "drag", None)
    if action is None or not callable(drag_fn) or pressed is None or pressed[0] != action or state.plan is None:
        state.drag = None
        return False
    drag = getattr(state, "drag", None)
    if drag is None or drag["pressed"] is not pressed:
        x, y, _w, h = state.plan.card
        start = getattr(state, "pointer", None) or point   # Set at the press (card_host), on screen.
        drag = state.drag = {"pressed": pressed, "start": start, "origin": (x, y + h), "moved": False}
    dx, dy = point[0] - drag["start"][0], point[1] - drag["start"][1]
    if not drag["moved"] and abs(dx) + abs(dy) >= DRAG_SLOP * state.plan.scale:
        drag["moved"] = True
    if drag["moved"]:
        drag_fn(drag["origin"][0] + dx, drag["origin"][1] + dy)
        area.tag_redraw()
    return True


def release_action(state, pressed, target, pressed_select=None, hit_select=None):
    """Release of a press on ``pressed`` over ``target`` (bound to ``pressed_select`` when pressed on a picker row);
    for a title bar, its click without a drag else rebase."""
    if pressed[0] != getattr(state.card, "drag_action", None):
        if pressed_select is not None and hit_select != pressed_select:
            return None
        # Only reorder within a list that explicitly opts in. A drop never activates the destination button.
        if (target and pressed != target and pressed_select is None and hit_select is None
                and pressed[0] == target[0] == getattr(state.card, "reorder_action", None)):
            return ("reorder", (pressed[1], target[1]))
        return pressed if pressed == target else None
    drag, state.drag = getattr(state, "drag", None), None
    if drag is not None and drag["moved"]:
        state.rebase = True
        return None
    return (pressed[1], None) if pressed[1] and pressed == target else None
