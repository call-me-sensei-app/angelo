# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Idempotent ``bpy.app.handlers`` registration: register twice, it runs once; unregister twice, or before any
register, it is a no-op (and ``remove_timer`` for a timer that may or may not be registered). A timer registers with
``bpy.app.timers.register`` behind ``is_registered``, where the timer classifiers read it.

A handler is the same as another when it is that object, or the function of the same name defined in the same file
(``handler_owner.defining_file``): ``importlib.reload`` makes a new function object, and a plain ``in`` test then
left the old one in Blender's list beside the new one, so it ran twice, and ``unregister`` removed only the new one
(2.2.0 final audit: flow_capture, flow_host and motion_workspace's register and unregister). Its code file, never its
``__module__`` (which any add-on can set), so another add-on's handler of the same name is never touched.
"""

from .handler_owner import defining_file


def _name(callback):
    target = getattr(callback, "__func__", callback)
    return getattr(target, "__qualname__", None) or getattr(target, "__name__", None)


def same(entry, callback):
    """Whether ``entry`` (in a handler list) is ``callback``, or its earlier definition from the same file."""
    if entry is callback:
        return True
    name, path = _name(callback), defining_file(callback)
    return bool(name and path) and _name(entry) == name and defining_file(entry) == path


def add_handler(handlers, callback):
    """``callback`` in ``handlers`` exactly once, at the end it was appended to; a reloaded copy is replaced."""
    stale = [entry for entry in handlers if same(entry, callback)]
    if stale == [callback]:
        return
    for entry in stale:
        handlers.remove(entry)
    handlers.append(callback)


def remove_handler(handlers, callback):
    """No copy of ``callback`` left in ``handlers`` (itself, or a reloaded module's earlier one)."""
    for entry in [entry for entry in handlers if same(entry, callback)]:
        handlers.remove(entry)


def remove_timer(timers, callback):
    """Every registration of ``callback`` gone (Blender keeps a second registration of one function beside the
    first); none is nothing."""
    while timers.is_registered(callback):
        timers.unregister(callback)
