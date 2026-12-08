# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's own writes, named for C (doc/angelo/script_confinement.rst, "Angelo's own I/O" and "Writers that read their
path from data"): the scope a writer of Angelo's runs in, on the paths its code named, and whether C's record of what
scripts changed can be read. ``owned_paths`` re-exports both (its callers use ``owned_paths.angelo_writes``)."""

import contextlib
import os

try:
    import _bpy
    _GUARD = getattr(_bpy, "_angelo_guard", None)
except ImportError:   # Outside Blender.
    _GUARD = None
_CHANGES_UNREADABLE = getattr(_GUARD, "changes_unreadable", None)
_WRITES_ENTER = getattr(_GUARD, "angelo_writes_enter", None)
_WRITES_LEAVE = getattr(_GUARD, "angelo_writes_leave", None)


@contextlib.contextmanager
def angelo_writes(*roots):
    """Angelo's own writer runs inside (a copy's save, a job's render into its staging, a preview), on ``roots``: the
    folders and files Angelo's code named for it. C carries them to the job's threads. A path under one of them is
    Angelo's own even where a script set the data it is read from; any other path the writer reads from data a script
    set (a fluid cache folder, a File Output node a job's render evaluates) is judged as any job's, and never lands
    where the script itself could not write (doc/angelo/script_confinement.rst, "Writers that read their path from
    data"; the review of 4ee4a24bf03, S1). No roots: nothing is Angelo's own (a job with no staging). Called on a
    confined thread it marks nothing: Angelo's code a script calls writes as the script."""
    named = tuple(os.path.abspath(os.fspath(root)) for root in roots)
    entered = bool(_WRITES_ENTER(named)) if named and _WRITES_ENTER is not None else False
    try:
        yield
    finally:
        if entered:
            _WRITES_LEAVE()


def changes_unreadable():
    """Whether C's record of what scripts changed can't be read now: every registration is then refused (fail closed),
    whatever the folder. False without the native guard."""
    try:
        return bool(_CHANGES_UNREADABLE()) if _CHANGES_UNREADABLE is not None else False
    except (TypeError, ValueError):
        return False
