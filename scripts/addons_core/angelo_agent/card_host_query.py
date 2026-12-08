# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only questions about the notice card ``card_host`` shows (split from it for the 500-line rule): whether one
shows, which, where, whether it takes a press or a key there, what waits, and the context a timer it left work to
runs in (``context_of``). ``card_host`` re-exports each, so callers keep asking ``card_host``. Each reads the host's
state at call time (``card_host._active``, ``_queue``), so a test that replaces it is read as it is then."""

import bpy

from . import card_host_input as card_input, live_windows


class _Host:   # card_host, imported at the first question (it imports this module).
    def __getattr__(self, name):
        from . import card_host
        return getattr(card_host, name)


_host = _Host()


def context_of(origin):
    """``temp_override`` arguments for the window, area and main region ``origin`` (``Host.origin``) names, while
    they exist; else none (the timer's own context)."""
    window = live_windows.find(bpy.context.window_manager, live_windows.session(origin[0])) if origin else None
    area = next((a for a in live_windows.areas(window) if a.session_uid == origin[1]), None) if window else None
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
    return {"window": window, "area": area, "region": region} if region is not None else {}


def is_active(kind=None):
    return _host._active is not None and (kind is None or _host._active.card.kind == kind)


def active_card():
    return _host._active.card if _host._active else None


def refresh(kind):
    """Redraw the visible card of ``kind`` after its live content changed (a download's progress)."""
    if _host._active is not None and _host._active.card.kind == kind:
        _host._redraw()


def shown_on(area_pointer):
    """Whether a card shows over this 3D view."""
    return _host._active is not None and _host._active.area == area_pointer


def takes_input(area_pointer, x, y):
    """Whether the visible card takes a press at ``(x, y)`` (region pixels as on screen: a card is mirrored about its
    own rectangle) of this area (``card_host_input.takes``); a canvas above the card's handler passes these on."""
    return card_input.takes_at(_host._active, area_pointer, x, y, "pointer")


def takes_keys(area_pointer, x=None, y=None):
    """Whether the card shown over this area takes a key with the pointer at ``(x, y)`` (``takes_at``)."""
    return card_input.takes_at(_host._active, area_pointer, x, y, "key")


def queued(kind=None):
    return [card for _, _, card in _host._queue if kind is None or card.kind == kind]
