# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Canvas requests through the real window tooltip, with input and native framebuffer evidence.

Run through run_native_suites.py --gui --include test_blender_window_tooltip_gui. The receipt and PNGs are in
ANGELO_QA_DIR. Uses an isolated profile and a draw callback in a real 3D view and its Asset Shelf.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login.

import json
from pathlib import Path
import shutil
import tempfile
import traceback

import bpy
import numpy as np

import qa_boot
import qa_look
from angelo_agent import rtl_text
from window_tooltip_gui_fixture import (
    MESSAGE, OUT, POLL, Probe, anchor_at_center, bubble, bundled_mono_font, capture, check, ink, main_window, move,
    sculpting,
    native_queue_modal_pass_through, open_tip, region, state, stays_closed, topbar_rearm, until, viewport,
)
from window_tooltip_gui_popups import gizmos_hidden_under_their_tip, retained_popup_font_reload
from window_tooltip_gui_stock import stock_font_reload, workspace_and_stock_tip

REPORT = OUT / "window-tooltip-gui.json"
bpy.context.preferences.use_preferences_save = False


def verify_bounds(label, anchor, rect, device_size, side):
    x, y, w, h = rect
    ax, ay, aw, ah = anchor
    width, height = device_size
    check(label + "_inside_device_bounds", 0 <= x < x + w <= width and 0 <= y < y + h <= height,
          {"anchor": anchor, "tooltip": rect, "device_size": device_size})
    check(label + "_clear_of_the_anchor", x + w <= ax if side == "left" else x >= ax + aw, rect)


def edge_cases(probe, window, part, size):
    width, height = size
    y = height // 2
    yield from open_tip(probe, window, part, anchor_at_center(part), prepared=True)
    check("rna_returns_true_for_an_accepted_request", probe.result is True)
    probe.arm(window, part, (1, y, 32, 24), prepared=True)
    yield from until("off_anchor_rna_request", lambda: probe.draws)
    check("rna_returns_false_for_an_off_anchor_request", probe.result is False)
    yield from until("off_anchor_request_does_not_renew_the_previous_tip", lambda: not any(bubble(window)))

    for name, x, side in (("left_edge", 1, "right"), ("right_edge", width - 33, "left")):
        anchor = (x, y, 32, 24)
        yield from open_tip(probe, window, part, anchor)
        rect = bubble(window)
        frame = capture(name, window)
        verify_bounds(name, anchor, rect, (frame.shape[1], frame.shape[0]), side)
        # The pointer stays on the anchor while the same region first renews and then stops asking.
        for _ in range(3):
            draws = probe.draws
            part.tag_redraw()
            yield from until(name + "_redrawn", lambda: probe.draws > draws)
            check(name + "_renewed", bubble(window) == rect)
        probe.enabled = False
        part.tag_redraw()
        yield from until(name + "_withdrawn", lambda: not any(bubble(window)))
        check(name + "_withdrew_without_pointer_movement", not any(bubble(window)))

    probe.arm(window, part, (0, 0, width, height))
    move(window, probe.anchor)
    yield from until("no_side_requested", lambda: probe.draws)
    yield from stays_closed("no_side_fits_without_covering_the_anchor", window, .7)
    probe.enabled = False
    part.tag_redraw()


def resize_live_tip(probe, window, part, device_size):
    """Keep the prepared rows and device-pixel anchor through an OS drawable resize."""
    width, height = device_size
    client_width, client_height = window.width, window.height
    density = width / client_width
    anchor = (width // 2, height // 2, 32, 24)
    yield from open_tip(probe, window, part, anchor, text=MESSAGE, prepared=True)
    before = bubble(window)
    verify_bounds("before_live_resize", anchor, before, device_size, "right")
    target_width = round((anchor[0] + anchor[2] + before[2] / 4) / density)
    drawn = probe.draws
    try:
        assert window.tooltip_resize_simulate(target_width, client_height)
        yield from until("live_resize_renews_on_the_other_side",
                         lambda: window.width < client_width and probe.draws > drawn and any(bubble(window))
                         and bubble(window)[0] + bubble(window)[2] <= anchor[0])
        frame = capture("live-resize-tooltip", window)
        after = bubble(window)
        verify_bounds("after_live_resize", anchor, after, (frame.shape[1], frame.shape[0]), "left")
        check("live_resize_keeps_rows_and_requester", before[2:] == after[2:] and probe.result is True
              and ink(frame, after).any(), (before, after))
    finally:
        probe.enabled = False
        assert window.tooltip_resize_simulate(client_width, client_height)
    yield from until("live_resize_restored", lambda: window.width == client_width)


def font_and_text(probe, window, part):
    anchor = anchor_at_center(part)
    point = yield from open_tip(probe, window, part, anchor)
    small = bubble(window)
    prefs = bpy.context.preferences
    style = prefs.ui_styles[0].tooltip
    style.points = style.bl_rna.properties["points"].hard_max
    part.tag_redraw()
    yield from until("font_notifier_cleared_and_renewed_under_a_still_pointer",
                     lambda: any(bubble(window)) and bubble(window) != small)
    check("native_clear_allows_renewal_after_font_change", bubble(window)[3] > small[3], (small, bubble(window)))

    window.event_simulate(type='LEFT_SHIFT', value='PRESS', x=point[0], y=point[1])
    window.event_simulate(type='LEFT_SHIFT', value='RELEASE', x=point[0], y=point[1])
    yield from until("press_closed_the_tip", lambda: not any(bubble(window)))
    part.tag_redraw()
    yield from stays_closed("press_suppresses_the_same_hover_request", window, .7)
    probe.enabled = False
    part.tag_redraw()
    yield .18

    def arabic_rows(owner):
        _, limit = owner.tooltip_measure("")
        assert limit > 0

        def row(token):
            value = token
            while (width := owner.tooltip_measure(rtl_text.to_visual(value))[0]) < limit * .6:
                assert width > 0, token
                value += token
            return value

        first, second = row("مسار"), row("إضاءة")
        logical = first + " " + second
        expected = tuple(rtl_text.to_visual(line) for line in (first, second))
        fits = (all(owner.tooltip_measure(line)[0] <= limit for line in expected)
                and owner.tooltip_measure(rtl_text.to_visual(first + " "))[0] <= limit
                and owner.tooltip_measure(rtl_text.to_visual(logical))[0] > limit)
        return logical, expected, limit, fits

    logical, expected, limit, fits = yield from probe.measure_in_draw(window, part, arabic_rows)
    check("large_tooltip_font_requires_two_arabic_rows", fits, {"limit_px": limit})

    probe.arm(window, part, anchor, logical)
    yield from until("reflowed_arabic_visible", lambda: any(bubble(window)))
    wrapped_rect = bubble(window)
    wrapped = ink(capture("arabic-logical", window), wrapped_rect)
    probe.enabled = False
    part.tag_redraw()
    yield from until("reflowed_arabic_withdrawn", lambda: not any(bubble(window)))
    probe.arm(window, part, anchor, "\n".join(expected), prepared=True)
    yield from until("explicit_arabic_rows_visible", lambda: any(bubble(window)))
    reference_rect = bubble(window)
    reference = ink(capture("arabic-reference", window), reference_rect)
    middle = reference.shape[0] // 2
    check("native_pixels_match_the_two_expected_rows_in_reading_order",
          wrapped_rect == reference_rect and reference[:middle].any() and reference[middle:].any()
          and np.array_equal(wrapped, reference), (wrapped_rect, reference_rect))
    probe.enabled = False
    part.tag_redraw()
    yield from until("reference_withdrawn", lambda: not any(bubble(window)))


def interface_font_reload(probe, window, part, *, name="interface_font", first="", second=None):
    """Rebuild native bounds for the same prepared row under a stationary pointer."""
    view = bpy.context.preferences.view
    original = view.font_path_ui
    if second is None:
        second = bundled_mono_font()
    label = "Thin lines"

    def painted_width(name, rect):
        columns = np.flatnonzero(ink(capture(name, window), rect).any(axis=0))
        assert columns.size, name
        return int(columns[-1] - columns[0] + 1)

    try:
        view.font_path_ui = first
        probe.sample = lambda owner: tuple(owner.tooltip_measure(label))
        yield from open_tip(probe, window, part, anchor_at_center(part), text=label, prepared=True)
        before, (advance, limit) = bubble(window), probe.measured
        original_ink = painted_width(name + "-before", before)
        probe.measured = None
        view.font_path_ui = second
        yield from until(name + "_reloads_the_open_label",
                         lambda: probe.measured is not None and bubble(window)[2] > before[2])
        after, (new_advance, new_limit) = bubble(window), probe.measured
        changed_ink = painted_width(name + "-after", after)
        check(name + "_reload_remeasures_the_same_one_line_label",
              probe.text == label and probe.prepared and 0 < advance <= limit
              and advance < new_advance <= new_limit and original_ink < changed_ink,
              {"label": label, "bounds": (before, after), "advance_px": (advance, new_advance),
               "ink_width_px": (original_ink, changed_ink)})
    finally:
        probe.sample, probe.enabled = None, False
        view.font_path_ui = original
        part.tag_redraw()
    yield from until(name + "_fixture_tip_withdrawn", lambda: not any(bubble(window)))


def colliding_font_paths(probe, window, part):
    mono = Path(bundled_mono_font())
    with tempfile.TemporaryDirectory(dir=OUT) as folder:
        # With the same prefix and suffix, these names collide under Blender's multiply-by-37 hash.
        narrow, wide = Path(folder, "By.woff2"), Path(folder, "CT.woff2")
        shutil.copyfile(mono.with_name("Inter.woff2"), narrow)
        shutil.copyfile(mono, wide)
        yield from interface_font_reload(probe, window, part, name="colliding_font_paths",
                                        first=str(narrow), second=str(wide))


def metadata_note_font_reload(window):
    """Compare the stock Output Properties Note's live and freshly wrapped text at one width."""
    from _bpy import _angelo_jobs

    area = next(editor for editor in window.screen.areas if editor.type == 'PROPERTIES')
    space, part = area.spaces.active, region(area)
    render = window.scene.render
    prefs = bpy.context.preferences
    view, colors = prefs.view, prefs.themes[0].user_interface.wcol_text
    old_output = space.context, space.search_filter, render.use_stamp_note, render.stamp_note_text
    old_font = view.font_path_ui
    old_colors = tuple(colors.inner), tuple(colors.outline), tuple(colors.text), colors.show_shaded
    text = ("Little hills line the valley. Still lilies tilt in the light. " * 8).strip()

    def box():
        return next((tuple(map(round, (x, y, w, h)))
                     for owner, block, _label, _op, x, y, w, h in _angelo_jobs.region_buttons()
                     if owner == window.as_pointer() and block == "RENDER_PT_stamp_note"
                     and w > h > 0 and part.x <= x < x + w <= part.x + part.width
                     and part.y <= y < y + h <= part.y + part.height), None)

    def painted(name):
        frame = capture(name, window)
        rect = box()
        assert rect is not None, "The stock Note textbox must be visible"
        return rect[2:], ink(frame, rect)

    try:
        colors.inner, colors.outline, colors.text, colors.show_shaded = (0, 0, 0, 1), (0, 0, 0, 1), (1, 1, 1), False
        view.font_path_ui = ""
        space.context, space.search_filter = 'OUTPUT', "Note"  # Stock property search opens the panel.
        render.use_stamp_note, render.stamp_note_text = True, text
        move(window, anchor_at_center(region(viewport(window))))
        yield from until("stock_metadata_note_visible", box)
        old_size, before = painted("metadata-note-before-font")
        rows = sum(bool(band.any()) for band in np.array_split(before[:, :old_size[0] // 2], 3))
        check("stock_metadata_note_wraps_before_the_font_change", rows > 1, {"size": old_size, "rows": rows})

        view.font_path_ui = bundled_mono_font()
        yield POLL
        live_size, live = painted("metadata-note-live-font")
        # A drawn text change expires the one-entry wrap cache, giving a fresh layout under the new font.
        render.stamp_note_text = ""
        area.tag_redraw()
        empty_size, empty = painted("metadata-note-empty")
        render.stamp_note_text = text
        area.tag_redraw()
        fresh_size, fresh = painted("metadata-note-fresh-wrap")
        # The width is the layout's; the height follows the new font's line height, as a fresh layout's does.
        check("metadata_note_rewraps_at_the_same_width_after_interface_font_reload",
              old_size[0] == live_size[0] and live_size == empty_size == fresh_size and (fresh & ~empty).any()
              and not np.array_equal(before, fresh) and np.array_equal(live, fresh),
              {"before": old_size, "live": live_size, "fresh": fresh_size})
    finally:
        space.context, space.search_filter, render.use_stamp_note, render.stamp_note_text = old_output
        view.font_path_ui = old_font
        colors.inner, colors.outline, colors.text, colors.show_shaded = old_colors


def hide_shelf(probe, window, area, pending):
    sculpting(window, area)
    try:
        yield from _hide_shelf(probe, window, area, pending)
    finally:
        with bpy.context.temp_override(window=window, area=area, region=region(area)):
            bpy.ops.object.mode_set(mode='OBJECT')


def _hide_shelf(probe, window, area, pending):
    area.tag_redraw()   # The shelf's poll is read at the region's next draw.
    yield from until("shelf_polls", lambda: not area.spaces.active.is_property_readonly("show_region_asset_shelf"))
    area.spaces.active.show_region_asset_shelf = True
    yield from until("shelf_visible", lambda: (part := region(area, 'ASSET_SHELF')) and part.height > 2)
    part = region(area, 'ASSET_SHELF')
    yield from open_tip(probe, window, part, anchor_at_center(part), pending=pending)
    area.spaces.active.show_region_asset_shelf = False
    yield from until("shelf_hidden", lambda: not any(bubble(window)))
    yield from stays_closed("hidden_shelf_with_" + ("pending" if pending else "open") + "_tip", window, .7)


def close_area(probe, window, pending):
    area = viewport(window)
    before = {part.as_pointer() for part in window.screen.areas}
    with bpy.context.temp_override(window=window, area=area, region=region(area)):
        assert bpy.ops.screen.area_split(direction='VERTICAL', factor=.55) == {'FINISHED'}
    yield from until("split_drew", lambda: len(window.screen.areas) > len(before))
    target = next(part for part in window.screen.areas if part.as_pointer() not in before)
    pointer, part = target.as_pointer(), region(target)
    yield from open_tip(probe, window, part, anchor_at_center(part), pending=pending)
    with bpy.context.temp_override(window=window, area=target, region=part):
        assert bpy.ops.screen.area_close() == {'FINISHED'}
    yield from until("area_closed", lambda: all(a.as_pointer() != pointer for a in window.screen.areas))
    yield from until("closed_areas_tip_gone", lambda: not any(bubble(window)))
    yield from stays_closed("closed_area_with_" + ("pending" if pending else "open") + "_tip", window, .7)


def close_second_window(probe, first, pending):
    from _bpy import _angelo_jobs

    with bpy.context.temp_override(window=first):
        assert bpy.ops.wm.window_new_main() == {'FINISHED'}
    current = lambda: bpy.context.window_manager.windows
    yield from until("second_window_created", lambda: len(current()) == 2)
    second = next(w for w in current() if w != first)
    _angelo_jobs.window_activate_simulate(second)
    if pending:
        yield from mixed_dpi(probe, first, second)
    part = region(viewport(second))
    anchor = anchor_at_center(part)
    second.cursor_warp(anchor[0] + anchor[2] // 2, anchor[1] + anchor[3] // 2)
    yield POLL
    point = yield from open_tip(probe, second, part, anchor, pending=pending)
    x, y = point

    def enqueue(event_type, pointer_x):
        return second.event_simulate(type=event_type, value='NOTHING', x=pointer_x, y=y, use_native_queue=True)

    enqueue('WINDOW_DEACTIVATE', x)
    kind = "pending" if pending else "open"
    yield from until("deactivate_closes_the_" + kind + "_tip", lambda: not any(bubble(second)))
    enqueue('MOUSEMOVE', x)
    drawn = probe.draws
    part.tag_redraw()
    yield from until("inactive_hover_redrawn", lambda: probe.draws > drawn)
    yield from stays_closed("deactivated_secondary_" + kind + "_tip_needs_fresh_hover", second, .7)
    check("secondary_stays_open_after_deactivate_" + kind, any(window == second for window in current()))
    # The move is enqueued while inactive and consumed after activation. Warp after enqueue so
    # the activation refresh samples a different coordinate from that recorded on the queued move.
    inactive_x, activation_x = x + 3, x - 3
    enqueue('MOUSEMOVE', inactive_x)
    second.cursor_warp(activation_x, y)
    _angelo_jobs.window_activate_simulate(second)
    drawn = probe.draws
    part.tag_redraw()
    yield from until("activation_hover_redrawn_" + kind, lambda: probe.draws > drawn)
    yield from stays_closed("activation_refresh_does_not_rearm_" + kind, second, .7)

    # Repeat with two inactive moves and a same-position move after activation. The native queue
    # demotes the first inactive move and the refresh to in-between moves, retaining their flags.
    enqueue('WINDOW_DEACTIVATE', activation_x)
    earlier = enqueue('MOUSEMOVE', inactive_x)
    later = enqueue('MOUSEMOVE', x + 5)
    check("inactive_moves_coalesced_" + kind,
          earlier.type == 'INBETWEEN_MOUSEMOVE' and later.mouse_prev_x == inactive_x)
    second.cursor_warp(activation_x, y)
    _angelo_jobs.window_activate_simulate(second)
    at_activation = enqueue('MOUSEMOVE', activation_x)
    check("activation_at_a_distinct_position_" + kind,
          at_activation.mouse_prev_x == activation_x and activation_x != later.mouse_x,
          (earlier.mouse_x, later.mouse_x, at_activation.mouse_prev_x))
    drawn = probe.draws
    part.tag_redraw()
    yield from until("coalesced_hover_redrawn_" + kind, lambda: probe.draws > drawn)
    yield from stays_closed("coalesced_activation_motion_does_not_rearm_" + kind, second, .7)

    # A genuine nudge stays inside the same anchor. Only the window manager asks for this redraw.
    enqueue('MOUSEMOVE', activation_x + 1)
    if pending:
        yield from until("fresh_secondary_hover_rearmed_the_delay", lambda: any(bubble(second)))
        move(second, (anchor[0] - anchor[2], anchor[1], anchor[2], anchor[3]))
        yield from until("secondary_tip_left_before_close_case", lambda: not any(bubble(second)))
        yield from open_tip(probe, second, part, anchor, pending=True)
    else:
        yield from until("fresh_secondary_hover_reopened_the_tip", lambda: any(bubble(second)))
    with bpy.context.temp_override(window=second):
        bpy.ops.wm.window_close()
    yield from until("second_window_closed", lambda: len(current()) == 1)
    _angelo_jobs.window_activate_simulate(first)
    yield from stays_closed("closed_window_with_" + kind + "_tip", first, .7)


def mixed_dpi(probe, first, second):
    first_area = viewport(first)
    first_part, second_part = region(first_area), region(viewport(second))

    def widths(window):
        return bpy.context.preferences.system.dpi, tuple(window.tooltip_measure(MESSAGE))

    low = yield from probe.measure_in_draw(first, first_part, widths)

    def second_draw(window):
        own = widths(window)
        with bpy.context.temp_override(window=first, area=first_area, region=first_part):
            foreign = tuple(first.tooltip_measure(MESSAGE))
        return own, foreign

    with qa_look.look(scale=1.375):
        high, foreign = yield from probe.measure_in_draw(second, second_part, second_draw)
        with bpy.context.temp_override(window=second, area=viewport(second), region=second_part):
            outside = tuple(second.tooltip_measure(MESSAGE))
    check("each_owning_draw_measures_at_its_effective_dpi",
          low[0] != high[0] and min(*low[1], *high[1]) > 0 and (low[0] < high[0]) == (low[1][0] < high[1][0]),
          (low, high))
    check("draw_override_cannot_measure_with_another_windows_dpi", foreign == (0, 0), foreign)
    check("timer_override_cannot_measure_even_in_the_last_drawn_window", outside == (0, 0), outside)


def run():
    from _bpy import _angelo_jobs
    from angelo_agent import director

    window = main_window()
    # The gated timer opened on Angelo's start-up; a mode switch still waits on it here, where it is asked for.
    if qa_boot._angelo_enabled():
        yield from until("started", lambda: qa_boot.started(window), lambda: qa_boot.waiting_on(window))
    if director.is_director(window):
        director.request_mode(window, "MANUAL")
        yield from until("manual_ready", lambda: not director.is_director(window) and qa_boot.started(window))
    _angelo_jobs.window_activate_simulate(window)
    probe = Probe()
    prefs = bpy.context.preferences
    colors = prefs.themes[0].user_interface.wcol_tooltip
    style = prefs.ui_styles[0].tooltip
    old_points = style.points
    old_colors = tuple(colors.inner), tuple(colors.outline), tuple(colors.text), colors.show_shaded
    look = qa_look.apply(language="en_US", scale=1.0)
    tooltips = prefs.view.show_tooltips
    try:
        prefs.view.show_tooltips = True
        colors.inner, colors.outline, colors.text, colors.show_shaded = (0, 0, 0, 1), (0, 0, 0, 1), (1, 1, 1), False
        probe.install()
        area = viewport(window)
        area.spaces.active.show_gizmo = False
        with bpy.context.temp_override(window=window, area=area, region=region(area)):
            assert bpy.ops.screen.screen_full_area(use_hide_panels=True) == {'FINISHED'}
        yield from until("fullscreen_drawn", lambda: window.screen.show_fullscreen)
        part = region(viewport(window))
        yield .25
        shot = capture("window-device-size", window)
        yield from edge_cases(probe, window, part, (shot.shape[1], shot.shape[0]))
        yield from resize_live_tip(probe, window, part, (shot.shape[1], shot.shape[0]))
        yield from font_and_text(probe, window, part)
        style.points = old_points
        yield from interface_font_reload(probe, window, part)
        yield from colliding_font_paths(probe, window, part)
        with bpy.context.temp_override(window=window, area=viewport(window), region=part):
            assert bpy.ops.screen.screen_full_area(use_hide_panels=True) == {'FINISHED'}
        yield from until("normal_layout_restored", lambda: not window.screen.show_fullscreen)
        yield from metadata_note_font_reload(window)
        yield from stock_font_reload(window)
        yield from retained_popup_font_reload(window)
        for font_reload in (False, True):
            yield from gizmos_hidden_under_their_tip(window, font_reload)
        for pending in (True, False):
            yield from hide_shelf(probe, window, viewport(window), pending)
            yield from close_area(probe, window, pending)
            yield from close_second_window(probe, window, pending)
        yield from native_queue_modal_pass_through(window)
        yield from topbar_rearm(probe, window)
        yield from workspace_and_stock_tip(probe, window)
    finally:
        probe.remove()
        style.points = old_points
        prefs.view.show_tooltips = tooltips
        colors.inner, colors.outline, colors.text, colors.show_shaded = old_colors
        qa_look.restore(look)


steps = run()


def tick():
    try:
        return next(steps)
    except StopIteration:
        state["phase"] = "complete"
        state["success"] = bool(state["checks"]) and all(state["checks"].values())
    except Exception as error:  # noqa: BLE001 - the receipt must report any fixture failure.
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
    REPORT.write_text(json.dumps(state, indent=2))
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(qa_boot.gated(tick), first_interval=.2)
