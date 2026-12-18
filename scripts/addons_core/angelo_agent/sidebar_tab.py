# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Choose a 3D Viewport sidebar tab once its region has drawn, shared by layer editors."""

import bpy


def show(window, area, category, tries=20):
    """The sidebar's tabs exist only once it has drawn, so its tab is chosen on a later tick (a few at most)."""
    from . import live_windows
    window_pointer, area_pointer = window.session_uid, area.session_uid
    area.spaces.active.show_region_ui = True
    area.tag_redraw()

    def choose(window):   # The live window (live_windows.deferred waits while it is between screens), or None: gone.
        area = next((item for item in live_windows.areas(window) if item.session_uid == area_pointer), None) \
            if window else None
        region = next((item for item in area.regions if item.type == 'UI'), None) if area else None
        if region is None:
            return None
        try:
            region.active_panel_category = category
            area.tag_redraw()
            return None
        except (AttributeError, TypeError):   # Not drawn yet: no tabs.
            choose.tries -= 1
            return 0.05 if choose.tries > 0 else None
    choose.tries = tries
    bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(window_pointer), choose),
                            first_interval=0.05)
