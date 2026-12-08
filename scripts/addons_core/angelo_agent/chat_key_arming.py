# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Press-owned keyboard activation for the chat's existing focus controls.

Pointer activation remains in chat_view. A keyboard release cannot borrow a
newly drawn card's review or an old pointer press's metadata.
"""

from contextlib import contextmanager
from dataclasses import dataclass
import weakref

from . import approval_arming, canvas_controls, canvas_focus, grant_hints, review_again
from .worker_consent import awaiting_person

_OWNER = "keyboard_press_owner"
_MISSING = object()
_STALE = object()
_POINTER_FIELDS = ("pressed_generation", "pressed_approval_review")


def _ref(value):
    try:
        return weakref.ref(value)
    except TypeError:  # Lightweight embedded/test hosts, as in approval_wait.
        return lambda: value


def _request(controller):
    return tuple(getattr(controller, name, None) for name in ("_epoch", "_request_generation", "_worker_request"))


@dataclass(frozen=True)
class _Press:
    controller: object
    session: object
    request: tuple
    key: tuple
    event_type: str
    scroll_state: object = None
    hit_region: object = None
    call: object = None
    call_epoch: object = None
    call_generation: object = None
    delivery: object = None
    review_generation: object = None
    review: object = None


def _scroll_owner(state, key):
    from . import chat_welcome_scroll
    info = chat_welcome_scroll.band_scroll_state(state, key)
    if info is None:
        return None
    return (info[0], info[1]) if info[1] == info[2] else _STALE


def _capture(controller, state, event, key):
    scroll_state = _scroll_owner(state, key)
    if scroll_state is _STALE:
        return None
    region = state.get("hit_region")
    owner = _Press(_ref(controller), controller.state["id"], _request(controller), key, event.type, scroll_state, region)
    if key[0] != "approve":
        return owner
    call = controller.pending.get(key[1])
    generation = review_again.drawn(controller, key[1])
    if call is None or not awaiting_person(call) or generation is None or generation != review_again.generation(call):
        return None  # No currently drawn approval owns this press.
    return _Press(owner.controller, owner.session, owner.request, key, event.type, scroll_state, region, _ref(call),
                  getattr(call, "epoch", None), getattr(call, "generation", None),
                  getattr(call, "delivery_owner", None), generation, state.get("approval_review"))


def _current(owner, controller, state, event, key):
    if (owner is None or owner.controller() is not controller or owner.session != controller.state["id"]
            or owner.request != _request(controller) or owner.key != key or owner.event_type != event.type
            or owner.scroll_state != _scroll_owner(state, key) or owner.hit_region != state.get("hit_region")
            or getattr(controller, "_closing", False)):
        return False
    if key[0] != "approve":
        return True
    call = controller.pending.get(key[1])
    return (owner.call() is call and call is not None and awaiting_person(call)
            and owner.call_epoch == getattr(call, "epoch", None)
            and owner.call_generation == getattr(call, "generation", None)
            and owner.delivery is getattr(call, "delivery_owner", None)
            and (owner.delivery is None or owner.delivery.current())
            and owner.review_generation == review_again.generation(call)
            and owner.review_generation == review_again.drawn(controller, key[1])
            and owner.review == state.get("approval_review"))


@contextmanager
def _pressed(state, owner):
    previous = {name: state.get(name, _MISSING) for name in _POINTER_FIELDS}
    state["pressed_generation"] = (owner.key[1], owner.review_generation)
    state["pressed_approval_review"] = owner.review  # Explicit None must not fall back to a newer draw.
    try:
        yield
    finally:
        for name, value in previous.items():
            if value is _MISSING:
                state.pop(name, None)
            else:
                state[name] = value


def gone(state, shown):
    """A key held on a control (its activation waits for the release) whose control this frame no longer shows
    (``shown``: the frame's ``(action, value)`` keys the keyboard may act on): its press is let go and its arm
    cancelled, so its repeats and key-up reach nothing and a hide and a restore with no key between never activate it
    (review of 9d8beb19d45, MUST 2: the arm outlived its press owner)."""
    owner = state.get(_OWNER)
    if owner is not None and owner.key not in shown:
        state.pop(_OWNER, None)
    if state.get("armed") is not None and state["armed"] not in shown:
        canvas_focus.cancel_arm(state)


def leave(state):
    """An editor/session loses its keyboard ownership; pointer metadata is untouched."""
    state.pop(_OWNER, None)
    canvas_focus.leave(state)


def _dispatch(state, owner, result, dispatch):
    if result[0] == "approve":
        with _pressed(state, owner):
            dispatch(*result)
    else:
        dispatch(*result)


def key(event, state, redraw, controller, dispatch, hits_for=None, window=None, area=None):
    """Existing focus policy; None passes through, False handled (including dispatched activation).

    ``dispatch(action,value)`` is chat_view's existing action path and context
    override. No approval gate or fallback is replaced here. ``hits_for``: the
    region the key reaches; this frame's hits were drawn for its size, and after a
    resize they are stale until the next draw, so an activation key on a focused
    control does nothing (nor reaches the text field) and the chat draws again, as
    a pointer's press does. ``window``/``area``: the chat's, so a key on a focus C
    refused shows that Tab reaches it (grant_hints.key_answer).
    """
    surface = "chat:%d" % area.session_uid if area is not None else None
    size = (getattr(hits_for, "width", None), getattr(hits_for, "height", None))
    if None not in size and state.get("hit_region") != size and state.get("focus") is not None \
            and event.type in canvas_focus.ACTIVATE:
        canvas_focus.refuse(state, event)   # Owned through its key-up, as every refused activation is.
        canvas_focus.cancel_arm(state)      # A release after resize ends the arm too (end_swallowed clears its key-up).
        canvas_focus.end_swallowed(state, event)
        state.pop(_OWNER, None)
        redraw()
        return False
    focus = state.get("focus")   # Before the chat takes the Tab: the Tab hint's control, taken back (canvas_focus).
    state["retake_tab"] = canvas_focus.tab_retakes(window, surface, event,
                                                   ("canvas." + focus[0], focus[1]) if focus else None)
    state.pop("armed_new", None)
    result = canvas_controls.key(event, state, redraw, window=window)
    made = state.pop("armed_new", False)   # The canvas armed a control on THIS press (never on a continuation).
    armed = state.get("armed")
    if armed is not None and state.get("focus") != armed:
        canvas_focus.cancel_arm(state)   # Its key still held: repeats and key-up reach nothing (connect_settle).
        state.pop(_OWNER, None)
        armed = None
    # Ownership (which approval the arm answers) is captured only by the press that made the arm: a continuation the
    # canvas declined to re-arm (an unflagged repeat of the held key) never moves it to a replaced card (review of
    # press serial 0390ee26ae3, MUST 6; the class: approval ownership changes only with an accepted gesture).
    if event.value == 'PRESS' and event.type in canvas_focus.ACTIVATE and armed is not None and made \
            and not getattr(event, "is_repeat", False):
        owner = _capture(controller, state, event, armed)
        if owner is None:
            canvas_focus.cancel_arm(state)   # Every way an arm ends without its own release: its key reaches nothing.
            state.pop(_OWNER, None)
        else:
            state[_OWNER] = owner
    if result:
        owner = state.pop(_OWNER, None)
        if not approval_arming.key_lands(state, result):   # A grant within its shield: nothing, and the hint.
            grant_hints.key_refused("canvas.", *result, window=window, surface=surface)
            return False
        if _current(owner, controller, state, event, result):
            grant_hints.key_answer(window, surface, "canvas." + result[0], result[1], _dispatch, state, owner, result,
                                   dispatch)
        return False
    if not state.get("armed"):
        state.pop(_OWNER, None)
    return result
