# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's press on a grant control that was not armed yet is answered quietly, with a hint on the control
(doc/angelo/grant_operators.rst, "Authority in C"; the coordinator's ruling on the 0.3 s arm, 2026-11-16).

A control that reaches a grant takes a press only after the person's real move onto it once it has been on screen
``ARM_SECONDS``. C records a press that came sooner, or with no move onto the control since (``GUARD.unarmed``: which
control, and where). Its refusal is never an error report, a toast or "Only your own click…": the press does nothing
and the control shows, for a few seconds, what works. Any small move inside it then arms it, a hand's jitter
included, so the next click works without leaving the control.

``answer`` runs a surface's click (``grant_guard.ticketed``) with that press in hand: a guarded operator it reaches
refuses quietly (``refused``) and the hint is shown once it returns. A press on Blender's own button reaches the
operator directly, which asks ``refused`` too. Anything else a click does runs as it always does.

The keyboard is answered the same way: Return (or Space) on a control the person Tabbed to grants once that control
has been on screen ``SHIELD_SECONDS`` (``ARM_SECONDS`` without a shield); sooner (a card that just streamed in, a Tab
that scrolled the control into view), C records the key as the person's unarmed press there, and the hint says to
press again (``KEY_HINT``). 2.2.0: such a key reached the operator and showed "Only your own click…", so the person
read their own key as refused for good (defects-210's Tab reach GUI proof).
"""

import threading
import time

from .ui_text import n_

HINT = n_("Move onto the button, then click")
KEY_HINT = n_("Just shown: press again in a moment")
TAB_HINT = n_("Press Tab to reach this button, then Return")   # Focus moved here without the person's key.
HINT_SECONDS = 3.0
_answering = threading.local()   # The unarmed press a surface's click is running for, and whether a grant refused it.
_shown = {}      # region session_uid -> ((x, y, width, height) in region pixels, until): the hints on screen.
_texts = {}      # region session_uid -> the hint shown there (``HINT`` for a press, ``KEY_HINT`` for a key).
_owners = {}     # region session_uid -> (window session_uid, surface) of a hint shown via ``shown()`` for that surface.
_last_region = [None]   # Most recent region session_uid ``show()`` drew into (so ``shown()`` binds its owner).
_handlers = {}   # (space type, region type) -> the draw handler that draws them there.


def _spot_uid(spot):
    """Resolve C's unarmed-press window address to its session number immediately, before anything holds it."""
    if spot is None:
        return None
    import bpy
    from . import live_windows
    wm = getattr(getattr(bpy, "context", None), "window_manager", None)
    window = live_windows.find(wm, live_windows.Address(spot[0]), live=False)
    return None if window is None else (window.session_uid,) + tuple(spot[1:])


def take(idname, digest):
    """The person's unarmed press on control ``idname``/``digest`` (C's record, taken once), or None. Never while an
    agent acts on this thread: its call to the same control is refused as the agent's, and the person's record stays
    for their own press (``agent_tool_scope.agent_acting``)."""
    from . import agent_tool_scope, grant_authority
    if not grant_authority.available() or getattr(grant_authority.GUARD, "unarmed", None) is None:
        return None
    if agent_tool_scope.agent_acting():
        return None
    return _spot_uid(grant_authority.GUARD.unarmed(idname, digest))


def answer(idname, digest, function, *args, **kwargs):
    """``function(*args, **kwargs)``, a surface's click that minted no ticket: when it was the person's press on that
    control before it armed, a grant it reaches refuses quietly and the control shows the hint."""
    spot = take(idname, digest)
    if spot is None:
        return function(*args, **kwargs)
    previous = (getattr(_answering, "spot", None), getattr(_answering, "refused", False))
    _answering.spot, _answering.refused = spot, False
    try:
        return function(*args, **kwargs)
    finally:
        refused = _answering.refused
        _answering.spot, _answering.refused = previous
        if refused:
            show(spot)


def answer_at(spot, function, *args, _promise=None, **kwargs):
    """``function(*args, **kwargs)`` for a key on a control the person's own key did not move focus to (a surface's
    draw handed focus on): a grant it reaches refuses quietly, and ``spot`` (window, x, y, width, height, "tab") shows
    that Tab reaches it (the review of 395860caf94, N4), never "Only your own click…". ``_promise``: ``(window,
    surface, idname, value)`` of that control, so a Tab hint shown keeps its word (``shown``)."""
    previous = (getattr(_answering, "spot", None), getattr(_answering, "refused", False))
    _answering.spot, _answering.refused = spot, False
    try:
        return function(*args, **kwargs)
    finally:
        refused = _answering.refused
        _answering.spot, _answering.refused = previous
        if refused:
            shown(spot, _promise)


def answered():
    """Whether the enclosing ``answer`` or ``answer_at`` call just turned a grant refusal into a hint."""
    return bool(getattr(_answering, "spot", None) is not None and getattr(_answering, "refused", False))


def shown(spot, promise=None):
    """``show(spot)``; for a Tab hint with ``promise`` (window, surface, idname, value), the person's next Tab on that
    surface takes that control back in place (grant_focus.promise): the hint's advice works with one Tab."""
    _last_region[0] = None
    show(spot)
    if promise is not None:
        from . import grant_focus
        window, surface, idname, value = promise
        if _last_region[0] is not None:
            _owners[_last_region[0]] = (grant_focus._uid(window), surface)
        if len(spot) > 5 and spot[5] == "tab":
            from .grant_guard import value_digest
            grant_focus.promise(window, surface, idname, value_digest(value), region=_last_region[0])


def dismiss(window, surface):
    """Drop any visible hint owned by ``(window, surface)`` (``window`` None: every window's on ``surface``) once
    its promise is spent or invalidated, and redraw its region (Codex r11 MUST-2). Native draw-handler removal is
    always deferred to ``_expire`` so a dismissal during a draw callback never frees Blender's draw list mid-walk."""
    from . import grant_focus
    uid = grant_focus._uid(window)   # A window or live_windows.Session; an untyped number or Address raises.
    gone = [region for region, owner in _owners.items()
            if owner[1] == surface and (uid is None or owner[0] == uid)]
    if gone:
        _drop(gone)


def prune_windows(live):
    """Drop any visible hints owned by windows no longer in ``live`` (session UID set); handler removal stays deferred."""
    gone = [region for region, owner in _owners.items() if owner[0] not in live]
    if gone:
        _drop(gone)


def _drop(regions):
    for region in regions:
        _owners.pop(region, None)
        _shown.pop(region, None)
        _texts.pop(region, None)
    _redraw_all()
    if not _shown and _handlers:
        _schedule_cleanup()


def key_refused(prefix, action, value, window=None, surface=None):
    """A key on the focused control ``prefix + action`` that landed on nothing (its shield had not passed): the hint
    on it, when C recorded the person's key there (a key code sent records nothing), or, when C no longer holds that
    focus on ``surface`` of ``window`` (grant_focus), that Tab reaches it."""
    from .grant_guard import value_digest
    digest = value_digest(value)
    spot = take(prefix + action, digest)
    if spot is None and window is not None:
        spot = focus_lost(window, surface, prefix + action, value)
        if spot is not None:
            return shown(spot, (window, surface, prefix + action, value))
    if spot is not None:
        show(spot)


def focus_lost(window, surface, idname, value, hint="tab"):
    """The spot of the control ``idname`` (value ``value``) that ``surface`` of ``window`` rings while C no longer
    holds that focus (grant_focus.spot, asked now), with ``hint`` ("tab", or None: the click hint); else None. Never
    for an agent's act: its refusal stays the agent's."""
    from . import grant_focus
    from .grant_guard import value_digest
    if _agent_acting():
        return None
    return grant_focus.spot(window, surface, idname, value_digest(value), hint)


def key_answer(window, surface, idname, value, function, *args, hint="tab", **kwargs):
    """``function(*args, **kwargs)``, a key's act on the focused control ``idname`` (its value ``value``) of
    ``surface`` in ``window``: when C no longer holds that focus (``focus_lost``: since scrolled away, an agent's
    script or tool, the window left and come back to, a popover closed), a grant it reaches refuses quietly and the
    control says Tab reaches it (``hint`` None: a text field's, a click), never "Only your own click…" (Claude
    reviews of R1's first-key fix, SHOULD-1, and of 05bcc65efe9). Otherwise it runs as it always did."""
    spot = focus_lost(window, surface, idname, value, hint)
    if spot is None:
        return function(*args, **kwargs)
    return answer_at(spot, function, *args, _promise=(window, surface, idname, value), **kwargs)


def _agent_acting():
    from . import agent_tool_scope
    return agent_tool_scope.agent_acting()


def refused(idname):
    """In a guarded operator's refusal for want of the person's click: whether it is their press made before the
    control armed, answered with the hint (True: report nothing) rather than an error."""
    if getattr(_answering, "spot", None) is not None:
        _answering.refused = True
        return True
    spot = take(idname, "")   # Blender's own button (or "prop.<name>"): the operator itself is where it lands.
    if spot is None:
        return False
    show(spot)
    return True


def show(spot):
    """The hint on the control at ``spot`` (window_uid, x, y, width, height in window pixels, and optionally whether a
    key rather than a press came too soon) for ``HINT_SECONDS``."""
    import bpy
    from . import live_windows
    window_uid, x, y, width, height = spot[:5]
    kind = spot[5] if len(spot) > 5 else None
    text = TAB_HINT if kind == "tab" else KEY_HINT if kind else HINT
    window = live_windows.find(bpy.context.window_manager, live_windows.session(window_uid))
    if window is None:
        return
    cx, cy = x + width / 2, y + height / 2
    for area in live_windows.areas(window):
        for region in area.regions:
            if region.x <= cx < region.x + region.width and region.y <= cy < region.y + region.height:
                region_uid = region.session_uid
                _shown[region_uid] = ((x - region.x, y - region.y, width, height), time.monotonic() + HINT_SECONDS)
                _texts[region_uid] = text
                _owners[region_uid] = (window_uid, None)
                _last_region[0] = region_uid
                key = (type(area.spaces.active), region.type)
                if key not in _handlers:
                    _handlers[key] = key[0].draw_handler_add(_draw, (), region.type, 'POST_PIXEL')
                region.tag_redraw()
                if not bpy.app.timers.is_registered(_expire):
                    bpy.app.timers.register(_expire, first_interval=HINT_SECONDS, persistent=True)
                return


def _redraw_all():
    """Redraw every live window after a hint disappears (safe inside draw callbacks: never removes draw handlers)."""
    try:
        import bpy
        from . import live_windows
        for _window, area in live_windows.window_areas(bpy.context.window_manager):
            area.tag_redraw()
    except Exception:   # noqa: BLE001 - host tests without a Blender window manager.
        pass


def _schedule_cleanup():
    """Schedule ``_expire`` to drop native draw handlers outside any draw callback (persistent across file loads)."""
    try:
        import bpy
        if bpy.app.timers.is_registered(_expire):
            bpy.app.timers.unregister(_expire)
        bpy.app.timers.register(_expire, first_interval=0.0, persistent=True)
    except Exception:   # noqa: BLE001 - host tests without a Blender timer registry.
        pass


def _remove_handlers():
    """Drop native draw handlers once no hints remain (called only from ``_expire`` or ``unregister``)."""
    for (space, region_type), handler in list(_handlers.items()):
        try:
            space.draw_handler_remove(handler, region_type)
        except Exception:   # noqa: BLE001 - already removed or stand-in space.
            pass
    _handlers.clear()


def showing():
    """The hints on screen now, as region session numbers (window fixtures read them)."""
    now = time.monotonic()
    return [region_uid for region_uid, (_rect, until) in _shown.items() if until > now]


def _draw():
    import bpy
    region = bpy.context.region
    region_uid = region.session_uid if region else None
    found = _shown.get(region_uid) if region_uid is not None else None
    if found is None or found[1] <= time.monotonic():
        return
    from . import canvas_controls, chat_view
    from .ui_text import iface_
    message = _texts.get(region_uid, HINT)
    canvas_controls.tip(chat_view, found[0], iface_(message), chat_view.ui_scale(),
                        region.width, region.height, allow_window=message == HINT)


def _expire():
    """Drop the hints whose time is up, redraw where they were, and keep no draw handler without a hint."""
    now = time.monotonic()
    expired = [p for p, (_rect, until) in _shown.items() if until <= now]
    for pointer in expired:
        del _shown[pointer]
        _texts.pop(pointer, None)
        _owners.pop(pointer, None)
    if expired:
        _redraw_all()
    if not _shown:
        _remove_handlers()
        return None
    return max(0.1, min(until for _rect, until in _shown.values()) - now)


def unregister():
    """The add-on unloads: no hint and no draw handler stays behind."""
    import bpy
    _shown.clear()
    _texts.clear()
    _owners.clear()
    _last_region[0] = None
    if bpy.app.timers.is_registered(_expire):
        bpy.app.timers.unregister(_expire)
    _remove_handlers()
