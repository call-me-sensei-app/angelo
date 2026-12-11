# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Takes the AI Providers page to one of its sections: the managed notice's locks and a notice's "Show policy" go to
the section that says what is locked (UI/UX audit 2.2.0, MP-2).

A section that can be reached carries an ``id`` (``providers_page_layout`` records where each one starts, in region
pixels: ``plan.anchors``). ``request`` remembers the anchor; the next draw of the page (``follow``, from
``providers_page_host``) schedules one View2D pan that brings that section's top under the region's top, as far as the
page scrolls. A draw callback can't run operators, hence the timer. Main thread.
"""

JUMPS = {
    "jump_coding": "group_coding",
    "jump_media": "group_media",
    "jump_agent": "group_agent",
    "jump_external": "group_external",
    "jump_external_apps": "mcp_apps_card",
}   # Page action -> anchor (category quick-jump bar + managed notice lock buttons).
MARGIN = 16   # Pixels left above the section's title.

_pending = [None]


def request(anchor):
    """Go to ``anchor`` at the page's next draw."""
    from . import preferences_ui
    _pending[0] = anchor
    preferences_ui.redraw()


def open_at(anchor):
    """Open AI Providers in Preferences and go to ``anchor`` (a notice card's button)."""
    import bpy
    request(anchor)
    try:
        bpy.ops.angelo.settings('INVOKE_DEFAULT')
    except RuntimeError as error:   # Preferences couldn't open; the operator says why.
        print("Angelo: AI Providers could not open:", error)


def offset(anchors, anchor, region_height, scale):
    """The View2D pan (``deltay``) that puts ``anchor``'s top ``MARGIN`` below the region's top; None if unknown."""
    if anchor not in anchors:
        return None
    where = anchors[anchor]   # The section's top, in region pixels.
    return int(round(where - (region_height - MARGIN * scale)))


def follow(region, plan):
    """From the page's draw: schedule the pending jump if this plan has its section."""
    import bpy
    anchor = _pending[0]
    anchors = getattr(plan, "anchors", {})
    if anchor is None or anchor not in anchors:
        return
    _pending[0] = None
    delta = offset(anchors, anchor, region.height, bpy.context.preferences.system.ui_scale)
    from .live_target import window_ref
    held = window_ref(bpy.context.window)   # By identity: Preferences may close before the timer runs.
    area_pointer, pointer = bpy.context.area.session_uid, region.session_uid

    def pan():
        window = held()
        if window is None or not delta:
            return None
        try:
            from . import live_windows   # The one walk over a window's areas (it has none between screens).
            area = next((a for a in live_windows.areas(window) if a.session_uid == area_pointer), None)
            live = next((r for r in area.regions if r.session_uid == pointer), None) if area else None
            if live is not None:
                with bpy.context.temp_override(window=window, area=area, region=live):
                    bpy.ops.view2d.pan(deltax=0, deltay=delta)
        except (ReferenceError, RuntimeError):   # Preferences closed meanwhile: nothing to scroll.
            pass
        return None
    bpy.app.timers.register(pan, first_interval=0.0)
