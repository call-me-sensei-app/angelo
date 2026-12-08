# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The one owner of what Restart to Update registers while it waits: a phase (the Save As watch, or the settle before
the hand-over) and every app handler and timer it added, which all go when it ends.

At most one phase is live: a newer decision (Restart to Update pressed again, the save card answered again) ends the
live one first, so its handlers, timers and the session setting it changed are never left behind or doubled. A phase
ends exactly once, however it ends: its own outcome, an exception in its callbacks, a newer phase, or the add-on's
unregister (``end_live``). Handler lists hold other add-ons' callbacks too, so they are compared by identity only:
``==`` or ``in`` would run another add-on's ``__eq__``.
"""

import traceback

from .handler_owner import drop, holds   # Identity only: no other add-on's __eq__ runs.

_live = None   # The live phase, or None.


class Phase:
    """One phase and what it registered. ``data``: the phase's own state (the watch's record)."""

    def __init__(self, bpy, kind, data=None):
        self.bpy, self.kind, self.data, self.ended = bpy, kind, data, False
        self.registered, self._timers, self._on_end = [], [], []

    @property
    def live(self):
        return not self.ended and _live is self

    def timer(self, function, first_interval, persistent=False):
        timers = self.bpy.app.timers
        if timers.is_registered(function):   # Never two of one timer.
            timers.unregister(function)
        timers.register(function, first_interval=first_interval, persistent=persistent)
        self._timers.append(function)

    def on_end(self, callback):
        """Run ``callback`` when the phase ends (after its handlers and timers are gone), whatever ends it."""
        self._on_end.append(callback)

    def end(self):
        """Remove everything this phase registered and run its end callbacks; only the first call does anything."""
        global _live
        if self.ended:
            return
        self.ended = True
        if _live is self:
            _live = None
        try:
            for name, function in self.registered:
                try:
                    drop(getattr(self.bpy.app.handlers, name), function)
                except Exception:
                    traceback.print_exc()
            for function in self._timers:
                try:
                    if self.bpy.app.timers.is_registered(function):
                        self.bpy.app.timers.unregister(function)
                except Exception:
                    traceback.print_exc()
        finally:
            for callback in reversed(self._on_end):
                try:
                    callback()
                except Exception:
                    traceback.print_exc()


def add_handler(phase, name, function):
    """Append ``function`` to ``bpy.app.handlers.<name>`` (once) for ``phase``, which removes it when it ends. A
    registration helper: whether what each caller passes outlives a file load is checked at its call
    (test_native_app_handlers)."""
    callbacks = getattr(phase.bpy.app.handlers, name)
    if not holds(callbacks, function):
        callbacks.append(function)
    phase.registered.append((name, function))


def start(bpy, kind, data=None):
    """A new live phase; the live one (an earlier decision) ends first, with everything it registered."""
    global _live
    end_live()
    _live = Phase(bpy, kind, data)
    return _live


def live():
    return _live


def end_live():
    """End the live phase, if any (a newer decision, or the add-on's unregister)."""
    if _live is not None:
        _live.end()
