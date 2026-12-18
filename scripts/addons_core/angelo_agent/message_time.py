# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-message wall-clock timestamps for chat transcript rows.

Wall-clock seconds (``sent_at``) are captured on ``user`` and ``assistant`` rows when emitted, streamed, or steered,
validated fail-closed by ``session_validation.messages``, and formatted through ``ui_formats.format_clock`` so today's
messages show the local 24-hour time (``"18:20"``) and earlier days show the localized date and time using the OS
timezone. Legacy rows without ``sent_at`` remain valid and render no timestamp.
"""

import math
import time

from . import ui_formats, ui_text, ui_tokens

ROLES = frozenset({"user", "assistant"})
_MIN_CLOCK_ROOM = 36   # Omit the clock beside Restore rather than crowding it on an ultra-narrow chat pane.


def valid(value):
    """Whether ``value`` is a positive finite Unix timestamp that can be formatted as a message time."""
    return type(value) in (int, float) and 0 < value <= 2**53 and math.isfinite(value)


def event_time(data=None):
    """The wall-clock time stamped on an emitted event, or now when absent/invalid."""
    value = data.get("_sent_at") if isinstance(data, dict) else None
    return value if valid(value) else time.time()


def stamp_event(kind, data):
    """Attach an internal ``_sent_at`` wall-clock time to emitted user/assistant events without mutating ``data``."""
    if not isinstance(data, dict):
        return data
    if valid(data.get("_sent_at")):
        return data
    if (kind == "message" and data.get("role") in ROLES) or (kind == "message_complete" and data.get("text")):
        return dict(data, _sent_at=time.time())
    return data


def stamp(message, data=None, *, force=False):
    """Stamp ``sent_at`` onto a ``user`` or ``assistant`` transcript row and return ``message``."""
    if isinstance(message, dict) and message.get("role") in ROLES:
        if force or not valid(message.get("sent_at")):
            message["sent_at"] = event_time(data)
    return message


def format_sent(message, now=None):
    """Format a transcript row's ``sent_at`` via ``ui_formats.format_clock``, or ``""`` when absent/invalid."""
    value = message.get("sent_at") if isinstance(message, dict) else None
    return ui_formats.format_clock(value, now=now) if valid(value) else ""


def draw_user_clock(view, message, width, bottom, *, right_edge=None, steer_caption=None, now=None):
    """Draw a user bubble's quiet timestamp on the single footer baseline ``bottom + 15``.

    - Beside ``Restore`` (``right_edge`` set): sits left of ``Restore`` with a 12 px gap, elided to the space
      available and omitted below ``_MIN_CLOCK_ROOM`` px so it never collides with ``Restore``.
    - With a mid-turn ``steer_caption``: joins the clock and caption cleanly via ``ui_text.join`` on one line.
    - Plain user bubble: right-aligned under the bubble at ``width - 16``.
    """
    clock = format_sent(message, now=now)
    ink = getattr(getattr(view, "tk", None), "MUTED", ui_tokens.MUTED)
    if right_edge is not None:
        if not clock:
            return None
        room = right_edge - 16
        if room < _MIN_CLOCK_ROOM:
            return None
        shown = view.elide(clock, room, 11)
        view.text(shown, right_edge - view.measure(shown, 11), bottom + 15, 11, ink)
        return shown
    parts = [part for part in (clock, steer_caption) if part]
    if not parts:
        return None
    footer = ui_text.join(parts)
    room = max(0, width - 32)
    shown = view.elide(footer, room, 11)
    view.text(shown, width - 16 - view.measure(shown, 11), bottom + 15, 11, ink)
    return shown
