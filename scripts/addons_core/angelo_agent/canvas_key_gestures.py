# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-window physical key-gesture tracking and arm/swallow ownership for canvas keyboard activation.

Scoped to the window whose chat handler sees the events (``note_key``), cleared on deactivation (``keys_released``)
and dropped on close/unregister (``forget_window``), so no held key outlives its window or leaks across windows.
Pure: no Blender at import.
"""

import time

ACTIVATE = frozenset({'RET', 'NUMPAD_ENTER', 'SPACE'})

# Window session number (or None for callers without a window) -> (down, presses, fresh, seen).
_WINDOWS = {}
# A held key's events come at least this often (auto-repeat); one silent longer was let go where the chat's window could
# not see it (a modal took its key-up), so its next press is its own again: a missed key-up costs no deliberate tap.
STALE = 1.0


def _window_key(window):
    if window is None or isinstance(window, int):
        return window
    uid = getattr(window, "session_uid", None)
    return uid if isinstance(uid, int) else None


def _keys(window=None):
    return _WINDOWS.setdefault(_window_key(window), (set(), {}, {}, {}))


def note_key(event, now=None, window=None):
    """Record a key event ``window`` saw: its own presses and its releases."""
    value = getattr(event, "value", None)
    if value not in ('PRESS', 'RELEASE'):
        return
    kind = getattr(event, "type", None)
    clock = time.monotonic() if now is None else now
    down, presses, fresh, seen = _keys(window)
    if value == 'PRESS':
        held = kind in down and clock - seen.get(kind, clock) <= STALE
        own = not held and not getattr(event, "is_repeat", False)
        seen[kind], fresh[kind] = clock, own
        if own:
            down.add(kind)
            presses[kind] = presses.get(kind, 0) + 1
    else:
        down.discard(kind)
        seen.pop(kind, None)
        fresh.pop(kind, None)


def keys_released(window=None):
    """``window`` lost the keyboard (or all windows when omitted): its held keys' releases go elsewhere."""
    if window is None:
        _WINDOWS.clear()
    elif (record := _WINDOWS.get(_window_key(window))) is not None:
        record[0].clear()
        record[2].clear()
        record[3].clear()


def forget_window(window=None):
    """``window`` closed or its chat handler ended (or the add-on unregistered when omitted): drop its key record."""
    _WINDOWS.clear() if window is None else _WINDOWS.pop(_window_key(window), None)


def own_press(event, window=None):
    """Whether ``event`` is a key's own press, not its auto-repeat: the platform's flag and, for an event ``window``
    recorded (``note_key``), the key having been up before it."""
    record = _WINDOWS.get(_window_key(window))
    return not getattr(event, "is_repeat", False) and (record is None or record[2].get(getattr(event, "type", None), True))


def press_count(kind, window=None):
    """Count of physical own presses recorded for ``kind`` in ``window``."""
    record = _WINDOWS.get(_window_key(window))
    return 0 if record is None else record[1].get(kind, 0)


def _swallow(state, kind):
    state["swallow"] = set(state.get("swallow") or ()) | {kind}


def cancel_arm(state):
    """The armed control is no longer the key's (focus moved, left or went away): the physical key that armed it is
    still held, so its repeats (any modifiers) and its key-up reach nothing (connect_settle); a fresh press of it is a
    new gesture. Every way an arm ends without its own release comes here."""
    state.pop("armed_new", None)
    state.pop("armed_press", None)
    if state.pop("armed", None) is not None and state.get("armed_key"):
        _swallow(state, state["armed_key"])
    state.pop("armed_key", None)


def refuse(state, event):
    """A surface refused an activation key's press before its own rule saw it (a popover row out of view or none at
    all, hits stale after a resize, a reveal pending): the gesture is still owned through its key-up, as a cancelled
    one is (review of 1bba3ecfdf7, MUST 2)."""
    if getattr(event, "value", None) == 'PRESS' and getattr(event, "type", None) in ACTIVATE:
        cancel_arm(state)
        _swallow(state, event.type)


def end_swallowed(state, event):
    """Whether ``event`` is the key-up of a cancelled gesture (``cancel_arm``): it ends there, reaching nothing, and
    leaves nothing behind (a pending reveal that ends the arm on the arming key's own key-up)."""
    if getattr(event, "value", None) != 'RELEASE' or not swallowing(state, event.type):
        return False
    state["swallow"] = set(state["swallow"]) - {event.type}
    return True


def swallowing(state, kind):
    """Whether ``kind``'s events belong to a cancelled gesture (``cancel_arm``)."""
    return kind in (state.get("swallow") or ())
