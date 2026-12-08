# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether C took the keyboard focus a surface shows as the person's (doc/angelo/grant_operators.rst, "Authority in
C"; Claude review of R1's first-key fix, SHOULD-1).

A surface reports its focused control at every draw (``grant_guard.canvas_regions``); C takes it as the person's only
right after their own Tab or press on it, and drops it when an agent's script starts, the window loses focus, a
popover closes or the control leaves the screen. The surface still draws its ring, so a Return there reached nothing,
or reached a grant that answered "Only your own click…": the very thing the first-key fix removes. ``report`` keeps,
per window and surface, the focus it reported and where it is on screen; a key on that control asks C, then, whether it
still holds it, and if not the key is answered with "Press Tab to reach this button, then Return" (a text field's:
the click hint) (``grant_hints.key_answer``, ``key_refused``, ``focus_lost``), on every surface that reports a focus.
"""

_shown = {}   # (window address, an int this module derives with _pointer, surface) -> (idname, digest, (x, y, width, height) in window pixels or None, moves).
_promised = {}   # (window pointer, surface) -> (idname, digest): the control a Tab hint was shown on; until the
                 # person's next key on that surface, one Tab there takes it back in place (``retakes``).
_promise_regions = {}   # (window pointer, surface) -> region pointer whose draw owns that promise, when known.


def report(guard, window, surface, idname, digest, regions, moves):
    """Report the focus to C (``guard.focus``) and keep what was reported and where it is. ``regions``: the surface's
    C regions now, ``(x, y, width, height, idname, digest, shielded)``; ``idname`` "" when nothing is focused."""
    window = _pointer(window)
    _forget_closed()
    held = guard.focus(window, surface, idname, digest, bool(moves and idname))
    if held and _promised.get((window, surface)) == (idname, digest):   # C holds the hinted control again (a click
        del _promised[(window, surface)]                                 # or Tab on it): the promise is moot.
        _promise_regions.pop((window, surface), None)
        _dismiss(window, surface)
    if idname:
        box = next((tuple(r[:4]) for r in regions if r[4] == idname and r[5] == digest), None)
        _shown[(window, surface)] = (idname, digest, box, bool(moves))
    else:
        _shown.pop((window, surface), None)
    return held


def spot(window, surface, idname, digest, kind="tab"):
    """``(window, x, y, width, height[, kind])`` of the control ``idname``/``digest`` its surface rings when C does not
    hold that focus now; else None. Asked at the key, not at the last draw (Claude review of 05bcc65efe9, S1: after
    Cmd-Tab back, an agent's run elsewhere or a popover's close nothing has redrawn yet): the same report again, which
    C answers with whether it still holds it; it takes no focus the person's own Tab or press did not give and drops
    only what it already dropped. ``kind`` "tab": the hint that Tab reaches it; None: a click (a text field's)."""
    pointer = _pointer(window)
    if _promised.pop((pointer, surface), None) is not None:   # A new key on the surface: an earlier promise is spent.
        _promise_regions.pop((pointer, surface), None)
        _dismiss(pointer, surface)
    found = _shown.get((pointer, surface))
    if found is None or found[:2] != (idname, digest) or not _dropped(pointer, surface, found):
        return None
    return (pointer,) + found[2] + ((kind,) if kind else ())


def promise(window, surface, idname, digest, region=None):
    """A Tab hint ("Press Tab to reach this button") was shown on control ``idname``/``digest`` of ``surface``: the
    person's next Tab there takes it back where it is (``retakes``), however long they took to read it."""
    key = (_pointer(window), surface)
    _promised[key] = (idname, digest)
    if region is None:
        _promise_regions.pop(key, None)
    else:
        _promise_regions[key] = _region_pointer(region)


def retakes(window, surface, idname, digest):
    """Whether the person's Tab on ``surface``, whose ring is on ``idname``/``digest`` now (None: no ring, or a field
    being typed in), takes that control back in place: only the control a Tab hint was shown on, once (Claude reviews
    of 0f143cd8ea6, SHOULD-1, and of 50c4356acce, MUST-1 and SHOULD-A: any focus C dropped retook it, so during an
    agent's turn, or after Cmd-Tab with no hint, Tab stayed put; and a Tab out of a field was swallowed). The promise
    is spent by this Tab whatever C then admits, so the next Tab always moves on."""
    pointer = _pointer(window)
    found = _promised.pop((pointer, surface), None)
    _promise_regions.pop((pointer, surface), None)
    if found is not None:
        _dismiss(pointer, surface)
    return idname is not None and found == (idname, digest)


def forget(window, surface):
    """The person's key or click on ``surface`` other than a Tab: a hint's promise there is spent and its visible
    hint is dismissed at once. ``window`` None: every window's promise and visible hint on ``surface`` (an overlay
    closed or replaced without a window in context)."""
    if window is None:
        for key in [key for key in _promised if key[1] == surface]:
            del _promised[key]
            _promise_regions.pop(key, None)
    else:
        key = (_pointer(window), surface)
        _promised.pop(key, None)
        _promise_regions.pop(key, None)
    _dismiss(_pointer(window), surface)


def keep_visible(window, surface, hits, prefix=None, region=None):
    """Drop any Tab promise (and its visible hint) on ``(window, surface)`` when its target control is no longer in
    ``hits``. Checks for a pending promise before traversing ``hits``, and hashes only candidates whose action matches
    the promised control (``prefix`` None: ``hits`` is already ``{(idname, digest)}``)."""
    key = (_pointer(window), surface)
    promised = _promised.get(key)
    if promised is None:
        return
    if region is not None and (owner := _promise_regions.get(key)) is not None and _region_pointer(region) != owner:
        return
    if prefix is None:
        present = promised in hits
    else:
        from .grant_guard import value_digest
        target_id, target_digest = promised
        present = any(prefix + action == target_id and value_digest(value) == target_digest
                      for _rect, action, value in hits)
    if not present:
        del _promised[key]
        _promise_regions.pop(key, None)
        _dismiss(key[0], surface)


def _dismiss(pointer, surface):
    """Dismiss the hint of the window at address ``pointer`` (this module's own key; None: every window's)."""
    from . import grant_hints, live_windows
    grant_hints.dismiss(None if pointer is None else live_windows.Address(pointer), surface)


def _pointer(window):
    """The address this module keys ``window`` by: a window, or a ``live_windows.Address``; None for None. A bare
    number is refused, because it does not say whether it is an address or a session number (the r14 review's
    MUST-2: a Preferences modal passed its window's session number, read here as an address, and an old Tab
    promise survived a page switch). A caller holding a session number finds the live window first."""
    from . import live_windows
    if window is None:
        return None
    if isinstance(window, live_windows.Address):
        return int(window)
    if isinstance(window, int):
        raise TypeError("grant_focus takes a window or live_windows.Address(...), not an untyped %s"
                        % type(window).__name__)
    return getattr(window, "as_pointer", lambda: None)()


def _region_pointer(region):
    """A region's address: a region, or the address a hint recorded for one (``grant_hints``). Regions are never looked
    up by session number here, so their key has one kind."""
    return region if isinstance(region, int) else getattr(region, "as_pointer", lambda: None)()


def _dropped(pointer, surface, found):
    """Whether C no longer holds the focus ``found`` (a ``_shown`` record) that ``surface`` of the window at
    ``pointer`` rings, on screen: the same report a draw makes, answered now. Never while a script runs (an agent's
    refusal stays the agent's) or when the control has no box on screen."""
    from . import grant_authority, grant_guard
    if found[2] is None or not grant_authority.available() or grant_guard.script_running():
        return False
    try:
        return grant_authority.GUARD.focus(pointer, surface, found[0], found[1], found[3]) is False
    except (PermissionError, ValueError, TypeError):
        return False


def _forget_closed():
    """Records of windows that are gone (closed, or a file loaded): only in Blender, whose window list is real."""
    try:
        import bpy
        if not isinstance(bpy.app, tuple) or bpy.context.window_manager is None:
            return
        from . import live_windows
        windows = live_windows.every_window(bpy.context.window_manager)
        by_pointer = {window.as_pointer(): window for window in windows}
    except Exception:   # noqa: BLE001 - no window manager (startup, background): nothing to prune.
        return
    live = set(by_pointer)
    pruned = set()
    for records in (_shown, _promised, _promise_regions):   # A closed window's promise goes too (review of 72ebe387242, NIT-2).
        for key in [key for key in records if key[0] not in live]:
            del records[key]
            pruned.add(key)
    if _promise_regions:
        live_regions = {region.as_pointer() for window in windows
                        for area in live_windows.areas(window) for region in getattr(area, "regions", ())}
        if live_regions:
            for key in [key for key, reg in _promise_regions.items()
                        if not live_windows.screenless(by_pointer.get(key[0])) and reg not in live_regions]:
                del _promise_regions[key]
                _promised.pop(key, None)
                pruned.add(key)
    for window_pointer, surface in pruned:
        _dismiss(window_pointer, surface)
    from . import grant_hints
    grant_hints.prune_windows(live)
