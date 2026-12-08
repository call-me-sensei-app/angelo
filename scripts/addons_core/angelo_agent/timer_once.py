# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A ``bpy.app.timers`` callback that runs a function once, whatever the function returns.

Blender reads a timer callback's return as the seconds until it runs again: None ends it, and a bool is a number, so
``False`` (like ``0``) re-runs it at once on every event-loop pass and ``True`` once a second; any other value (an empty
string, a tuple) is a conversion error that drops the timer. ``lambda: f() and None`` returns ``f()`` itself whenever
it is falsy: it ends for None, but chrome_guard, settings_import_ui and headless_window_app busy-looped whenever theirs
returned False (the last also registered another retry on every pass). ``once(f, *args)`` is the one-shot form; a
callback that means to run again returns its interval itself. Blender's timer code (``bpy_app_timers.cc``) reports and ends an
Angelo timer callback that returns a bool or a negative delay, and ``test_native_timer_returns`` reads the shipped ones
for it. Standard library only.
"""


def once(function, /, *args, **kwargs):
    """A timer callback that calls ``function(*args, **kwargs)`` and ends (returns None). ``function`` is
    positional-only, so a keyword of that name reaches ``function`` too."""
    def run():
        function(*args, **kwargs)
    run.__wrapped__ = function   # Nothing read from ``function`` now: any callable is scheduled as given.
    return run
