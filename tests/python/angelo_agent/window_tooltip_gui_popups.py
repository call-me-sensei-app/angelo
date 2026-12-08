# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A font reload under open popups whose labels keep their layout (window tooltip review r7, MUST 1).

A popup menu is built once and never refreshed; a popover is the other kind. Reloading the Interface Font used to drop
their labels' wrap caches, which their painters read without rebuilding: the multiline label crashed the app and the
markdown label went blank. Both kinds must keep painting their labels after the reload.

Also: hiding the gizmos (Ctrl+` or the header toggle) under an open gizmo tooltip, then moving away, closes it.
"""

import bpy
import numpy as np

from window_tooltip_gui_fixture import (
    POLL, anchor_at_center, bubble, bundled_mono_font, capture, check, move, region, until, viewport,
)

TEXT = ("Little hills line the valley. Still lilies tilt in the light. " * 3).strip()
MARKDOWN = "**Little** hills line the *valley*. Still lilies tilt in the light. " * 2


def _labels(window):
    from _bpy import _angelo_jobs
    return [tuple(map(round, (x, y, w, h)))
            for owner, _block, label, _op, x, y, w, h in _angelo_jobs.popup_buttons()
            if owner == window.as_pointer() and "Little" in label and w > 0 and h > 0]


def _glyphs(frame, rect):
    x, y, w, h = rect
    patch = frame[y:y + h, x:x + w, :3].astype(int)
    # Text on a flat menu background: any pixel far from the patch's median colour is a glyph.
    return (np.abs(patch - np.median(patch.reshape(-1, 3), axis=0)).max(axis=2) > 60).any()


def _draw(menu, _context):
    menu.layout.label_multiline(text=TEXT)
    menu.layout.label_markdown(text=MARKDOWN)


def retained_popup_font_reload(window):
    view, wm = bpy.context.preferences.view, bpy.context.window_manager
    old_font = view.font_path_ui
    openers = (("popup_menu", lambda: wm.popup_menu(_draw, title="Font reload")),
               ("popover", lambda: wm.popover(_draw, ui_units_x=18)))
    for kind, opener in openers:
        try:
            view.font_path_ui = ""
            with bpy.context.temp_override(window=window):
                opener()
            yield from until(kind + "_labels_visible", lambda: len(_labels(window)) >= 2)
            rects = _labels(window)
            before = capture(kind + "-labels-before-font", window)
            view.font_path_ui = bundled_mono_font()   # Preferences' own reload: the notifier reaches the popup.
            for _ in range(6):
                yield POLL
            after = capture(kind + "-labels-after-font", window)
            still = _labels(window)
            check(kind + "_labels_paint_after_interface_font_reload",
                  len(still) >= 2 and all(_glyphs(after, rect) for rect in still)
                  and not np.array_equal(before, after),
                  {"before": rects, "after": still})
        finally:
            view.font_path_ui = old_font
            window.event_simulate(type='ESC', value='PRESS')
            window.event_simulate(type='ESC', value='RELEASE')
        yield from until(kind + "_closed", lambda: not _labels(window))


def gizmos_hidden_under_their_tip(window, font_reload=False):
    """The navigation gizmo's Pan tooltip open, the view's gizmos hidden under it, the pointer moving away: the tip
    closes, as it does when the pointer leaves a visible gizmo (found by the font reload fixture's cleanup)."""
    from _bpy import _angelo_jobs
    from rail_positions_checks import visible_top_right

    prefs = bpy.context.preferences
    area = viewport(window)
    part, space = region(area), area.spaces.active
    old = prefs.view.mini_axis_type, prefs.view.show_navigate_ui, space.show_gizmo, space.show_gizmo_navigate
    old_font = prefs.view.font_path_ui
    try:
        prefs.view.mini_axis_type, prefs.view.show_navigate_ui = 'NONE', True
        space.show_gizmo, space.show_gizmo_navigate = True, True
        _angelo_jobs.window_activate_simulate(window)
        yield POLL
        xmax, ymax = visible_top_right(area.regions, part)
        step = (28 + 2) * prefs.system.ui_scale   # Pan: the slot below Zoom in the navigation group.
        x = part.x + round(xmax - step * .75)
        y = part.y + round(round(ymax - step * .75) - step)
        move(window, (x - 1, y - 1, 2, 2))
        yield from until("gizmo_pan_tip_open", lambda: any(bubble(window)))
        if font_reload:   # An Interface Font reload first: the open tip is remeasured, then its gizmo hidden.
            prefs.view.font_path_ui = bundled_mono_font()
            yield POLL
        space.show_gizmo = False   # As Ctrl+` does, the pointer still on Pan.
        yield POLL
        move(window, anchor_at_center(part))
        closed = False
        for _ in range(25):
            yield POLL
            if not any(bubble(window)):
                closed = True
                break
        check("hidden_gizmo_tip_closes_when_the_pointer_leaves" + ("_after_a_font_reload" if font_reload else ""),
              closed, tuple(bubble(window)))
    finally:
        prefs.view.mini_axis_type, prefs.view.show_navigate_ui, space.show_gizmo, space.show_gizmo_navigate = old
        prefs.view.font_path_ui = old_font
        move(window, anchor_at_center(part))
