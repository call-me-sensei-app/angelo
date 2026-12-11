# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Flows popup (``flow_menu``) for the grant guard: its rows as C's consent regions (``flowmenu.row``), and the
popup itself as a cover over every other surface's controls while it is open (``GUARD.cover``; the review of
f6b01a9..da9ba66, SHOULD 2): a move over the popup never aims at a card or Library control beneath, a click on it is
never theirs, and when it closes they start again, so a double-click's second press grants nothing the person did not
see. A cover only ever refuses or restarts: it gives no grant to anyone, an agent script's or not.
"""

import bpy

from . import chat_add_menu, grant_guard, live_windows, ui_text

SURFACE = "flowmenu"
_regions = {}   # window session number -> last region session number that registered consent regions for SURFACE.


def _window_rect(region, rect, scale, rtl):
    """``rect`` (x, y, width, height) laid out unscaled in ``region`` as window pixels, mirrored in a right-to-left
    language, exactly as ``grant_guard.canvas_regions`` places a surface's controls."""
    x, y, width, height = rect
    left = region.width - (x + width) * scale if rtl else x * scale
    return int(region.x + left), int(region.y + y * scale), int(width * scale), int(height * scale)


def _cover(window, rect, region=None):
    """Not gated on an agent's run (the last review of da9ba66..1b4e7f0, SHOULD 1): a popup open during one is covered
    as any other, and C refuses only an agent script's own thread (a cover can only narrow). One C could not clear
    goes by itself once its region does (the draw sync), and fails closed until then."""
    authority = grant_guard._authority()
    if authority.available() and window:
        win_ptr = window.as_pointer()
        if not win_ptr:
            return
        try:
            if region is None:
                authority.GUARD.cover(win_ptr, SURFACE, rect)   # C keys by address, read now.
            else:
                authority.GUARD.cover(win_ptr, SURFACE, rect, region.as_pointer())
        except (PermissionError, ValueError, TypeError, AttributeError) as error:   # An older guard: no cover.
            print("Angelo: the Flows popup's cover was not registered:", error)


def consent_regions(state, region):
    """Rows as C's regions (``flowmenu.row``): a row's grant (an engine setup) runs in its press's ticket scope; the
    popup's whole list as a cover over the other surfaces."""
    geometry, items, hits = state.get("layout"), state["rows"], []
    if not geometry:
        return
    lx, ly, lw, lh = geometry["list_rect"]
    for index, (rx, ry, rw, rh) in enumerate(geometry["rows"]):
        top, bottom = min(ry + rh, ly + lh), max(ry, ly)
        if items[index]["kind"] in chat_add_menu.ACTIONABLE and top > bottom:
            hits.append(((rx, bottom, rw, top - bottom), "row", index))
    scale, rtl = state.get("scale") or 1.0, ui_text.is_rtl()
    if bpy.context.window is not None and region is not None:
        _regions[bpy.context.window.session_uid] = region.session_uid
    grant_guard.canvas_regions(bpy.context.window, region, SURFACE, hits, scale, rtl, prefix="flowmenu.",
                               focus=("row", state["cursor"]) if state["keyboard"] else None)
    _cover(bpy.context.window, _window_rect(region, geometry["list_rect"], scale, rtl), region)


def closed(window):
    """The popup closed in the live ``window``: close C's surface, clear regions, focus and cover. A number is
    refused (a session number read as an address reached another window, or none); once the window is gone,
    ``forget`` drops what is kept for it."""
    if window is None:
        return
    if isinstance(window, int):
        raise TypeError("flow_menu_guard.closed takes the live window, not a number")
    reg_uid = _regions.pop(window.session_uid, None)
    grant_guard.closed(window, SURFACE)
    authority = grant_guard._authority()
    if authority.available():
        guard = authority.GUARD
        if reg_uid is not None:   # Clearing regions only narrows; C accepts () even while confined.
            region = next((r for area in live_windows.areas(window) for r in getattr(area, "regions", ())
                           if r.session_uid == reg_uid), None)
            if region is not None:
                try:
                    guard.consent_regions(window.as_pointer(), SURFACE, (), region.as_pointer())
                except (PermissionError, ValueError, TypeError, AttributeError):
                    pass
        if not grant_guard.inside_agent_code():   # Clear focus even when opened by code (close_surface skips focus).
            try:
                guard.focus(window.as_pointer(), SURFACE, "", "", False)
            except (PermissionError, ValueError, TypeError, AttributeError):
                pass
    _cover(window, None)


def forget(session_uid):
    """The popup's window is gone: drop what is kept for it (C's surface, regions and cover went with the window)."""
    _regions.pop(session_uid, None)
