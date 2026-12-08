# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keyboard focus on every surface Angelo draws its own controls on: one focus order, one ring, one activation rule
and one pass-through rule for the chat canvas, Media Studio, a Generation Flow's bar, the Asset Browser's pills and
the Sessions panel (1.0.10, maintainer ruling: full keyboard focus).

A surface registers hits ``(rect, action, value)`` and hands each key press to ``key``: Tab/Shift+Tab step in reading
order (or ``drawn=True`` registration order), arrow keys step spatially (mirrored in RTL), Return/Space activate (or
arm until key-up when ``on_release=True``), Escape releases focus, and a lost control hands its place to the next stop
without activating unseen. Pure: no Blender at import, no GPU outside ``ring_around`` / ``draw_ring``.
"""

DISABLED = "disabled"
INFO = "info"
INERT = "inert"   # An approval reveal shield: never a keyboard control.
ARROWS = {'LEFT_ARROW': (-1, 0), 'RIGHT_ARROW': (1, 0), 'UP_ARROW': (0, 1), 'DOWN_ARROW': (0, -1)}
MODIFIERS = frozenset({'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_CTRL', 'RIGHT_CTRL', 'LEFT_ALT', 'RIGHT_ALT', 'OSKEY', 'APP',
                       'HYPER'})
from .canvas_key_gestures import (  # noqa: E402,F401  Re-exported: callers and tests read gesture state via canvas_focus.
    ACTIVATE, STALE, _WINDOWS, _swallow, cancel_arm, end_swallowed, forget_window, keys_released, note_key,
    own_press, press_count, refuse, swallowing,
)


def controls(hits):
    """The hits that are controls: a disabled control, an info row and a reveal's shield take no press. Only these are
    focusable and only these are C's consent regions (``grant_guard.canvas_regions``): a non-control hit over a control
    made a press on it land in two regions, which C refuses as ambiguous."""
    return [hit for hit in hits if hit[1] not in (DISABLED, INFO, INERT)]


_ORIGIN = __import__("itertools").count(1)


class _Fragment(tuple):
    """A strip of an occluded hit: a normal ``(rect, action, value)`` tuple stamped with its original hit's
    ``origin`` id (and optional ``select_key`` picker identity) so ``consent_cap``, ``focused_hit`` and
    ``canvas_controls`` group only true fragments of one drawn control and ``ui_kit_select`` retires option hits by
    picker identity."""

    def __new__(cls, items, origin, select_key=None):
        hit = super().__new__(cls, items)
        hit.origin = origin
        hit.select_key = select_key
        return hit


def hit_origin(hit):
    """Original hit id stamped by ``occlude`` when a hit was split, or None for an unsplit control."""
    return getattr(hit, "origin", None)


def tag_select(hit, key):
    """Stamp ``hit`` with its owning select picker identity ``key`` (preserved across ``occlude`` and ``retag``)."""
    return _Fragment(hit, getattr(hit, "origin", None), key)


def retag(hit, rect, action, value):
    """Rebuild ``hit`` with ``(rect, action, value)`` while preserving its ``origin`` and ``select_key`` if any."""
    origin, skey = getattr(hit, "origin", None), getattr(hit, "select_key", None)
    if origin is not None or skey is not None:
        return _Fragment((rect, action, value), origin, skey)
    return (rect, action, value)


def control_rect(matched, copy=0):
    """Bounding rect of one control from ``matched`` hits: fragments sharing a non-None ``origin`` are unioned, while
    unsplit hits stay distinct controls (picking ``copy``, clamped). Returns None if ``matched`` is empty."""
    if not matched:
        return None
    groups, by_origin = [], {}
    for hit in matched:
        origin = getattr(hit, "origin", None)
        if origin is not None and origin in by_origin:
            by_origin[origin].append(hit[0])
        else:
            rects = [hit[0]]
            groups.append(rects)
            if origin is not None:
                by_origin[origin] = rects
    rects = groups[min(max(0, int(copy or 0)), len(groups) - 1)]
    return rects[0] if len(rects) == 1 else union_rect(rects)


def occlude(hits, cover):
    """``hits`` with ``cover`` (``(x, y, w, h)``, a surface drawn over them: a notice, an open popover's panel) taken
    out of every rect: what is drawn over a control takes every press, hover, wheel and consent region inside it, its
    own controls' (registered after this) and nothing beneath (2.2.0 final audit: Media Studio's notice painted over
    the columns and only its close strip took a click, so a click on the notice ran the control under it). A control
    partly covered keeps the strips still shown (up to four, the same action and value, stamped with one ``origin``);
    one covered whole is gone.

    The cover owns its edges in both hit tests: Python's (a point on a rect's edge is inside it) and C's consent
    regions (half-open, whole pixels, ``grant_guard.canvas_regions``). So every strip ends a whole pixel short of the
    cover (``ceil(x) - 1``) and starts a whole pixel past it (``floor(x + w) + 1``), and strips of one control share
    only whole-pixel borders: no press lands in two C regions, which C refuses as ambiguous."""
    import math
    cx, cy, cw, ch = cover
    if cw <= 0 or ch <= 0:
        return list(hits)
    x0, x1 = math.ceil(cx) - 1, math.floor(cx + cw) + 1   # The last pixel before it and the first past it.
    y0, y1 = math.ceil(cy) - 1, math.floor(cy + ch) + 1
    kept = []
    for hit in hits:
        (x, y, w, h), rest = hit[0], tuple(hit[1:])
        if x + w < cx or x > cx + cw or y + h < cy or y > cy + ch:   # Clear of it, its edges included.
            kept.append(hit)
            continue
        left, right = max(x, x0), min(x + w, x1)   # The columns between the side strips.
        pieces = ((x, y, x0 - x, h), (x1, y, x + w - x1, h),   # Left and right of it, full height;
                  (left, y, right - left, y0 - y), (left, y1, right - left, y + h - y1))   # below and above it.
        strips = [piece for piece in pieces if piece[2] > 0 and piece[3] > 0]
        origin, skey = getattr(hit, "origin", None), getattr(hit, "select_key", None)
        if len(strips) > 1 or origin is not None or skey is not None:
            if len(strips) > 1 and origin is None:
                origin = next(_ORIGIN)
            kept += [_Fragment((piece,) + rest, origin, skey) for piece in strips]
        elif strips:
            kept.append((strips[0],) + rest)
    return kept


def union_rect(rects):
    """Bounding ``(x, y, w, h)`` of all non-empty rectangles (e.g. a partly-covered control's fragments), or None."""
    valid = [rect for rect in rects if rect and rect[2] > 0 and rect[3] > 0]
    if not valid:
        return None
    x0, y0 = min(rect[0] for rect in valid), min(rect[1] for rect in valid)
    x1, y1 = max(rect[0] + rect[2] for rect in valid), max(rect[1] + rect[3] for rect in valid)
    return (x0, y0, x1 - x0, y1 - y0)


def uncovered(order, before, after):
    """``order`` (a focus order of ``(action, value)``) without the controls a cover took whole: keys with a hit in
    ``before`` and none in ``after``. A control scrolled out of view (no hit either way) keeps its place."""
    lost = [key for key in ((hit[1], hit[2]) for hit in before) if key not in [(h[1], h[2]) for h in after]]
    return [key for key in order if key not in lost]


def focus_order(hits, drawn=False):
    """The focusable ``(action, value)`` keys, each once: reading order (top to bottom, then left to right; region
    pixels, y up), or the order registered (``drawn``). Disabled and info hits are skipped."""
    kept = controls(hits)
    if not drawn:
        kept = [hit for row in _rows(kept) for hit in sorted(row, key=lambda hit: hit[0][0])]
    order = []
    for hit in kept:   # A list, not a dict: a value need not be hashable.
        if (hit[1], hit[2]) not in order:
            order.append((hit[1], hit[2]))
    return order


def _rows(hits):
    """Hits in rows, top row first: a control whose vertical centre lies within a row's first (highest) control is
    in that row, so a 28 px pill beside 30 px buttons reads with them, left to right."""
    rows = []
    for hit in sorted(hits, key=lambda hit: -(hit[0][1] + hit[0][3])):
        middle = hit[0][1] + hit[0][3] / 2
        row = next((row for row in rows if row[0][0][1] <= middle <= row[0][0][1] + row[0][0][3]), None)
        if row is None:
            rows.append([hit])
        else:
            row.append(hit)
    return rows


def _hits(state, hits):
    return state.get("hits", []) if hits is None else hits


def _set(state, key, order):
    state["focus"] = key
    state.pop("focus_followed", None)   # The person's key (or press) moved it, or follow marks it again.
    state.pop("follow_shown", None)
    if key is not None:
        state["focus_index"] = order.index(key)
    # One focus indicator at a time: while the keyboard moves focus, a pointer resting on another control shows no
    # hover until it moves (``hover_shown``).
    state["keyboard_pointer"] = state.get("pointer") if key is not None else None


def move_focus(state, backwards=False, hits=None, drawn=False, wrap=False):
    """Tab to the next control (Shift+Tab: the previous). Past either end: none (back to the text field) or, with
    ``wrap``, round to the other end."""
    order = focus_order(_hits(state, hits), drawn)
    current = state.get("focus")
    if not order:
        _set(state, None, order)
        return
    if current in order:
        index = order.index(current) + (-1 if backwards else 1)
        index = index % len(order) if wrap else index
    else:
        index = len(order) - 1 if backwards else 0
    _set(state, order[index] if 0 <= index < len(order) else None, order)


def focus_on(state, key, hits=None, drawn=False):
    """Focus the control ``key`` when it is one of the surface's (a panel entered on its current item)."""
    order = focus_order(_hits(state, hits), drawn)
    if key in order:
        _set(state, key, order)


def first(state, hits=None, drawn=False):
    """Focus the first control (a surface entered with its key)."""
    state["focus"] = None
    move_focus(state, hits=hits, drawn=drawn)


def _centre(rect):
    return rect[0] + rect[2] / 2, rect[1] + rect[3] / 2


def move_toward(state, direction, hits=None, drawn=False):
    """An arrow key: the nearest control whose centre lies in ``direction`` (dx, dy; y up) from the focused one's,
    distance across the direction counting double; none that way keeps the focus."""
    hits, order = _hits(state, hits), focus_order(_hits(state, hits), drawn)
    current = focused_hit(state, hits)
    if current is None:
        return
    cx, cy = _centre(current[0])
    grouped = {}
    for hit in hits:
        key = (hit[1], hit[2])
        if key in order and key != state["focus"]:
            grouped.setdefault(key, []).append(hit)
    best = None
    for key, matched in grouped.items():
        box = control_rect(matched)
        if box is None:
            continue
        x, y = _centre(box)
        along = (x - cx) * direction[0] + (y - cy) * direction[1]
        across = abs((x - cx) * direction[1]) + abs((y - cy) * direction[0])
        if along > 0 and (best is None or along + 2 * across < best[0]):
            best = (along + 2 * across, key)
    if best is not None:
        _set(state, best[1], order)


def focused_hit(state, hits=None):
    """The focused control's hit; if a cover split that control into fragments (same ``origin``), their union rect."""
    key = state.get("focus")
    matched = [hit for hit in _hits(state, hits) if (hit[1], hit[2]) == key] if key else []
    if not matched:
        return None
    box = control_rect(matched)
    return (box, matched[0][1], matched[0][2]) if box is not None else matched[0]


def follow(state, hits=None, drawn=False):
    """A focused control that went away hands the focus to the control now at its place in the order. True when the
    focus moved so (the key that found it shows the ring there and does nothing more)."""
    key = state.get("focus")
    if key is None or focused_hit(state, hits) is not None:
        return False
    order = focus_order(_hits(state, hits), drawn)
    if not order:
        return False
    _set(state, order[min(state.get("focus_index", 0), len(order) - 1)], order)
    return True


def refollow(state, hits=None, drawn=False):
    """A draw's ``follow``: focus it hands on is code's (``focus_followed``), never reported as the person's."""
    if follow(state, hits, drawn):
        state["focus_followed"] = True   # Never reported to C as the person's (reported_focus)...
        state["follow_shown"] = False    # ...and the next Return only shows where it went (key).
        return True
    return False


def tab_taken(window, surface, event=None):
    """The person's Tab being handled now is ``surface``'s own (C, ``take_tab``): only that surface's focus report
    right after counts as the person's, so the 3D view's Edit Mode Tab, or a Tab a surface passes on, moves no canvas's
    focus (the break-it review of c846441acc8, SA). Called by a surface's key handler when it takes a Tab; with
    ``event``, only when that event is a Tab press (a handler that sees every key passes it)."""
    if event is not None and (event.type != 'TAB' or event.value != 'PRESS'):
        return
    from . import grant_authority, grant_guard
    take = getattr(grant_authority.GUARD, "take_tab", None) if grant_authority.available() else None
    if take is None or grant_guard.script_running() or window is None:
        return
    try:
        take(window if isinstance(window, int) else window.as_pointer(), surface)
    except (PermissionError, ValueError, TypeError) as error:
        print("Angelo: a Tab was not taken as the person's:", error)


def tab_retakes(window, surface, event=None, ring=None):
    """Whether the person's Tab now takes back, in place, the control ``surface`` rings, ``ring`` (``(idname, value)``
    as its keys ask C about it; None: no ring, or a field being typed in): only right after a Tab hint was shown on that
    control ("Press Tab to reach this button": one Tab; grant_focus.retakes), never for a focus C merely dropped
    (Claude reviews of 0f143cd8ea6, SHOULD-1, and of 50c4356acce, MUST-1 and SHOULD-A). With ``event``: any other key
    the surface sees spends the promise. Asked before ``tab_taken``; each surface's Tab step keeps its focus when True."""
    if window is None:
        return False
    from . import grant_focus
    if event is not None and (event.type != 'TAB' or event.value != 'PRESS'):
        if event.value == 'PRESS' and event.type not in MODIFIERS:
            grant_focus.forget(window, surface)
        return False
    from .grant_guard import value_digest
    return grant_focus.retakes(window, surface, *((ring[0], value_digest(ring[1])) if ring else (None, None)))


def take_tab(window, surface, ring=None, event=None):
    """``tab_retakes`` then ``tab_taken``, for a surface that takes the Tab before its own step: whether the step
    keeps its focus (the Tab takes the ringed control back) rather than moving on."""
    back = tab_retakes(window, surface, event, ring)
    tab_taken(window, surface, event)
    return back


def reported_focus(state):
    """The focus a surface reports to C as the person's (grant_guard.canvas_regions): none while a draw moved it
    (``draw_ring``'s follow), so focus code moved is never taken for the person's Tab (the break-it review of
    98423469593, S2); the person's next Tab, arrow or press makes it theirs."""
    return None if state.get("focus_followed") else state.get("focus")


def hover_shown(state):
    """The hover to draw: none while keyboard focus is shown and the pointer has not moved since it was set."""
    if state.get("focus") is not None and state.get("keyboard_pointer") is not None \
            and state.get("keyboard_pointer") == state.get("pointer"):
        return None
    return state.get("hover")


def leave(state, redraw=None):
    """The surface gives the keyboard back: no focus, nothing armed."""
    had = state.get("focus") is not None or state.get("armed") is not None
    state["focus"] = state["keyboard_pointer"] = None
    cancel_arm(state)
    if had and redraw is not None:
        redraw()


def _plain(event):
    return not (getattr(event, "ctrl", False) or getattr(event, "oskey", False) or getattr(event, "alt", False))


def key(event, state, redraw, hits=None, *, entry=None, drawn=False, on_release=False, mirrored=False, enters=None,
        wrap=None, guarded=None, reach=None, reveal=None, gestures=False, window=None):
    """One key event on a surface's controls.

    Returns None: not this surface's key (it passes on: to the text field, or to Blender); False: handled;
    ``(action, value)``: activate that control as its click does. ``entry``: for a surface entered with its own key,
    a test of whether ``event`` is that key (pressed again while focused, it gives the keyboard back). ``enters``: a
    test of a key that is a text field; Tab landing on one returns it, so the surface activates it (the field takes
    the keyboard) as a click on it does. ``wrap``: Tab goes round past either end (by default only on an entered
    surface; a canvas whose fields are among its controls, Media Studio, wraps too). ``guarded``: a test of an action
    whose control, when it went away under the focus, takes the key that finds it gone (connect_settle). ``reach``: on
    a scrolling surface, every control including scrolled-out ones (``reveal(rect)`` scrolls it into view before acting).
    ``gestures``: the surface's window records its keys (``note_key``: the chat's), so an arm is one physical press's
    and only a key's own press arms; any other surface keeps the platform's repeat flag and its own releases.
    """
    hits = _hits(state, hits)
    retake = state.pop("retake_tab", False)   # This key is a Tab that takes the ringed control back (tab_retakes).
    seen = {(hit[1], hit[2]) for hit in hits} if reach is not None else None
    reach = hits if reach is None else reach

    def shown(result=False):   # The focused control on screen: ask the surface to bring it there if it isn't.
        hit = focused_hit(state, reach)
        if seen is not None and reveal is not None and hit is not None and (hit[1], hit[2]) not in seen:
            reveal(hit[0])
        return result

    if event.type in MODIFIERS:
        return None
    if swallowing(state, event.type):   # The rest of a gesture whose control went away: its repeats and its release
        if event.value == 'RELEASE' or not getattr(event, "is_repeat", False):   # reach nothing either; a new press
            state["swallow"] = set(state["swallow"]) - {event.type}              # is a new gesture.
        if event.value == 'RELEASE' or getattr(event, "is_repeat", False):
            return False
    loops = entry is not None if wrap is None else wrap
    lost = not loops and state.get("focus") is not None and focused_hit(state, reach) is None
    if lost:
        armed, was = state.get("armed"), state.get("focus")
        leave(state, redraw)   # Its control went away: the keyboard is the text field's again, from the next gesture;
        if event.type in ACTIVATE and (armed is not None   # A key held on it: every modifier, repeat and its key-up,
                                       or event.value == 'PRESS' and _plain(event) and not event.shift
                                       and guarded is not None and guarded(was[0])):
            if event.value == 'PRESS':
                _swallow(state, event.type)   # this one was aimed at that control (connect_settle), not the field.
            elif event.value == 'RELEASE':   # Its key-up ends the gesture (leave swallowed it): nothing is left to eat.
                state["swallow"] = set(state.get("swallow") or ()) - {event.type}
            return False
    focused = state.get("focus") is not None
    if (event.value == 'RELEASE' and event.type in ACTIVATE and on_release and state.get("armed") is not None
            and state.get("armed_key", event.type) == event.type):   # Only the key that armed it fires it.
        armed, hit = state.pop("armed"), focused_hit(state, hits)
        state.pop("armed_key", None)
        if state.pop("armed_press", None) not in (None, press_count(event.type, window)):
            return False   # Another press of the key came since (its key-up went elsewhere): not this gesture's.
        return (hit[1], hit[2]) if hit is not None and (hit[1], hit[2]) == armed else False
    if event.value != 'PRESS':
        return None
    if entry is not None and focused and entry(event):
        leave(state, redraw)
        return False
    if event.type == 'TAB' and _plain(event):
        if entry is not None and not focused:
            return None   # Tab stays the editor's until the surface is entered with its key.
        if retake and focused_hit(state, reach) is not None:   # A Tab hint was shown on it: this Tab takes it back
            state.pop("focus_followed", None)                  # where it is, and is the person's on it.
            state.pop("follow_shown", None)
        elif not follow(state, reach, drawn):
            move_focus(state, event.shift, reach, drawn, wrap=loops)
        shown()
        redraw()
        landed = state.get("focus")
        return landed if landed is not None and enters is not None and enters(landed) else False
    if not focused:
        return None
    if event.type in ARROWS and _plain(event) and not event.shift:
        dx, dy = ARROWS[event.type]
        if not follow(state, reach, drawn):
            move_toward(state, (-dx if mirrored else dx, dy), reach, drawn)
        shown()
        redraw()
        return False
    if event.type in ACTIVATE and _plain(event) and not event.shift:
        # The first Return after focus moved without the person only shows where it went; the next one acts.
        if follow(state, reach, drawn) or state.get("follow_shown") is False:
            state["follow_shown"] = True
            if not getattr(event, "is_repeat", False):
                cancel_arm(state)   # This press only shows the ring: its repeats and key-up act on nothing.
                _swallow(state, event.type)
            shown()
            redraw()
            return False
        if focused_hit(state, reach) is None:   # Its control went away: the keyboard is the text field's.
            was = state.get("focus")
            leave(state, redraw)
            if guarded is not None and was is not None and guarded(was[0]):
                _swallow(state, event.type)
                return False
            return None
        hit = focused_hit(state, hits)
        if hit is None:   # Scrolled out of view since: shown, not activated unseen. The key that found it hidden
            cancel_arm(state)   # owns its gesture through its key-up: its repeats and release reach nothing, not even
            _swallow(state, event.type)   # a text field a click handed the keyboard to while it was held.
            shown()
            redraw()
            return False
        if not (own_press(event, window) if gestures else not getattr(event, "is_repeat", False)):
            return False
        if not on_release:
            return hit[1], hit[2]
        if state.get("armed") is not None and state.get("armed_key") not in (None, event.type):
            cancel_arm(state)   # Another key takes over: the first one, still held, reaches nothing until up.
        state["armed"], state["armed_key"] = (hit[1], hit[2]), event.type
        state["armed_new"] = True   # This press made the arm (chat_key_arming captures its owner only then).
        if gestures:   # The chat's window records its keys (note_key): the physical press that armed it.
            state["armed_press"] = press_count(event.type, window)
        return False
    leave(state, redraw)
    if swallowing(state, event.type):   # A modified repeat of the key held on it (Shift+Return): nothing, not the field.
        return False
    return False if event.type == 'ESC' else None


def ring_around(rect, radius, scale=1.0):
    """The focus ring: the console's 2 px mint ring, 3 px outside ``rect`` (``radius``: the control's own corners)."""
    from . import canvas_controls, ui_tokens
    gap = 3 * scale
    canvas_controls.ring(rect[0] - gap, rect[1] - gap, rect[2] + 2 * gap, rect[3] + 2 * gap, radius + gap, 2 * scale,
                         ui_tokens.FOCUS)


def draw_ring(state, hits=None, scale=1.0, drawn=False, radius=None, refocus=True):
    """Draw the ring around the focused control of a surface drawn now, after the surface itself (its control's own
    corners from ``canvas_controls.note_shape`` unless ``radius`` is given). Returns the control's rect, or None.
    ``refocus=False``: ``hits`` are only part of the surface's (one region of several), so a control missing from them
    is not gone."""
    from . import canvas_controls
    if refocus:
        refollow(state, hits, drawn)
    hit = focused_hit(state, hits)
    if hit is None:
        return None
    ring_around(hit[0], canvas_controls.radius_for(hit[0]) if radius is None else radius, scale)
    return hit[0]
