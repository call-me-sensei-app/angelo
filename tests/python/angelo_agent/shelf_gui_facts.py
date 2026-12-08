# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the pointer over an empty shelf's button met, for test_blender_shelf_empty (split out: the 500-line limit;
the review of 6254b053a1c, NIT-5)."""

import time


def hover_facts(area, x, y, win, view):
    """What the pointer over ``area``'s empty-state button met, each link its hover needs (a failed tooltip check says
    which one broke): the pills' registry, the button's hit, the window's input handler, the shelf's header."""
    from angelo_agent import asset_shelf_add, input_policy, shelf_empty
    pointer = area.session_uid
    header = asset_shelf_add.shelf_header(area)
    return {"hovered": pointer in shelf_empty.hovered, "tip": bool(shelf_empty.tips.get(pointer)),
            "registered": pointer in asset_shelf_add.places, "hit": shelf_empty.hit(win.session_uid, x, y) == pointer,
            "pill_at": repr(asset_shelf_add.pill_at(win.session_uid, x, y)),
            "input_running": input_policy.handler_running(win, asset_shelf_add.ANGELO_OT_asset_shelf_add_input.bl_idname),
            "header": header is not None, "holds": bool(header) and asset_shelf_add.holds(view, header),
            "covered": asset_shelf_add._covered(area), "blocking": bool(input_policy.canvas_blocking(win)),
            "at": (x, y), "button": (shelf_empty.places.get(pointer) or (None, None))[1],
            "drawn_in": asset_shelf_add._drawn_in.get(pointer), "area": (area.x, area.y, area.width, area.height),
            "current": asset_shelf_add.current(pointer, win.session_uid)}


def stock_hint(window, region):
    """Whether Blender built a native empty label inside this shelf, independent of Python's overlay."""
    import bpy
    from _bpy import _angelo_jobs

    ids = ("No assets found.", "No assets in this catalog.")
    translations = bpy.app.translations
    labels = set(ids) | {translate(label) for label in ids
                         for translate in (translations.pgettext_iface, translations.pgettext_rpt)}
    return any(win == window.as_pointer() and label in labels
               and region.x <= x + w / 2 < region.x + region.width
               and region.y <= y + h / 2 < region.y + region.height
               for win, label, _, x, y, w, h in _angelo_jobs.button_arming())


def tip_exit_step(state, checks, window):
    """Observe the original bubble's pointer exit before changing the preference."""
    tag, cut = state["tip_for"]
    leaving = state.setdefault("tip_leaving", time.monotonic())
    closed = not any(window.tooltip_rect())
    if not closed and time.monotonic() - leaving < 3:
        return .2
    state.pop("tip_leaving", None)
    was_open = bool(state["variants"][tag].get("tip"))
    if cut:
        checks[tag + "_its_tooltip_closes_when_the_pointer_leaves"] = was_open and closed
    state["phase"] = "tip_tooltips_off" if was_open and closed else "tip_done"
    return .2


def tooltips_off_step(state, checks, window, narrow):
    """Preferences > Interface > Tooltips off: hovering the narrow button opens no tooltip (a passive hover, as on
    every canvas; review r4 MUST-1). Returns seconds to wait; once checked, restores the preference and moves on."""
    import bpy
    if "tooltips_off_since" not in state:
        bpy.context.preferences.view.show_tooltips = False
        state["tooltips_off_since"] = time.monotonic()
        window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=state["tip_at"][0], y=state["tip_at"][1])
    if time.monotonic() - state["tooltips_off_since"] < 2.0:
        narrow.tag_redraw()
        return .2
    checks[state["tip_for"][0] + "_tip_honours_tooltips_off"] = not any(window.tooltip_rect())
    bpy.context.preferences.view.show_tooltips = True
    x, y = state["tip_away"]
    window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    state.pop("tooltips_off_since")
    state["phase"] = "tip_done"
    return .3
