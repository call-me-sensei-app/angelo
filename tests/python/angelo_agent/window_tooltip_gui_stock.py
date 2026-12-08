# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stock tooltips and pending canvas transfers in the native tooltip GUI suite."""

import math
import time

import bpy
import numpy as np

import qa_hit
import qa_input
from window_tooltip_gui_fixture import (
    POLL, anchor_at_center, bubble, bundled_mono_font, capture, check, handoff_anchor, ink, motion_handoff, move,
    open_tip, popup_exit_point, region, request_before_event, standalone_popup_dismissal, stays_closed, until,
    viewport,
)

STOCK = "Frame every object"


def stock_font_reload(window):
    """Switch fonts in another window and compare the retained Pan tooltip to a fresh one."""
    from _bpy import _angelo_jobs
    from rail_positions_checks import visible_top_right

    prefs = bpy.context.preferences
    view, area = prefs.view, viewport(window)
    part, space = region(area), area.spaces.active
    old_display, old_section = view.preferences_display_type, prefs.active_section
    old_font, old_axis, old_navigate = view.font_path_ui_mono, view.mini_axis_type, view.show_navigate_ui
    old_interface_font = view.font_path_ui
    old_gizmo, old_gizmo_navigate = space.show_gizmo, space.show_gizmo_navigate
    font = bundled_mono_font()

    def preferences_window():
        return next((owner for owner in bpy.context.window_manager.windows if owner != window
                     and any(editor.type == 'PREFERENCES' for editor in owner.screen.areas)), None)

    try:
        view.preferences_display_type = 'WINDOW'
        view.font_path_ui_mono, view.mini_axis_type, view.show_navigate_ui = "", 'NONE', True
        view.font_path_ui = ""
        space.show_gizmo, space.show_gizmo_navigate = True, True
        with bpy.context.temp_override(window=window, area=area, region=part):
            assert bpy.ops.screen.userpref_show(section='INTERFACE') == {'FINISHED'}
        yield from until("separate_preferences_window", preferences_window)
        settings = preferences_window()
        yield 5 * POLL   # The new window's own activation (Xvfb has no window manager) lands after a few ticks.
        _angelo_jobs.window_activate_simulate(window)
        yield POLL
        xmax, ymax = visible_top_right(area.regions, part)
        # Blender's 2D Pan button is the slot below Zoom in the navigation group (no axes in this setup).
        step = (28 + 2) * prefs.system.ui_scale
        x, y = (int(v) for v in qa_hit.xy(qa_hit.RAW, part, round(xmax - step * .75),
                                          round(round(ymax - step * .75) - step)))
        pan = (x - 1, y - 1, 2, 2)
        move(window, pan)
        yield 2.0
        if not any(bubble(window)):   # A late activation of the new window took focus: focus this one, move again.
            _angelo_jobs.window_activate_simulate(window)
            yield POLL
            move(window, pan)
        yield from until("stock_pan_tip_open", lambda: any(bubble(window)))
        stock = bubble(window)

        # Switch focus without moving the pointer out of Pan. Confirm the stock tip survived that first.
        window.event_simulate(type='WINDOW_DEACTIVATE', value='NOTHING', x=x, y=y, use_native_queue=True)
        _angelo_jobs.window_activate_simulate(settings)
        yield POLL
        check("stock_pan_tip_survives_switch_to_preferences", bubble(window) == stock, stock)
        editor = next(editor for editor in settings.screen.areas if editor.type == 'PREFERENCES')
        with bpy.context.temp_override(window=settings, area=editor, region=region(editor)):
            bpy.context.preferences.view.font_path_ui_mono = font
        deadline = time.monotonic() + .7
        while time.monotonic() < deadline:
            assert bubble(window) == stock, "The monospaced font reload dismissed the Pan tooltip"
            yield POLL
        check("stock_pan_tip_survives_monospaced_font_reload_in_another_window",
              view.font_path_ui_mono == font and bubble(window) == stock, stock)

        with bpy.context.temp_override(window=settings, area=editor, region=region(editor)):
            bpy.context.preferences.view.font_path_ui = font

        def retained_layout():
            rect = bubble(window)
            assert any(rect), "The Interface Font reload dismissed the Pan tooltip"
            return rect != stock

        yield from until("stock_pan_tip_remeasured_without_a_pointer_event", retained_layout)
        live = bubble(window)
        painted = ink(capture("stock-pan-live-interface-font", window), live)

        _angelo_jobs.window_activate_simulate(window)
        move(window, anchor_at_center(part))
        yield from until("pointer_leaves_the_remeasured_pan_tip", lambda: not any(bubble(window)))
        move(window, pan)
        yield from until("stock_pan_tip_reopened_with_the_new_font", lambda: any(bubble(window)))
        fresh = bubble(window)
        reference = ink(capture("stock-pan-fresh-interface-font", window), fresh)
        check("retained_pan_tip_paints_the_complete_new_text_inside_its_bubble",
              live == fresh and painted.any() and np.array_equal(painted, reference)
              and not (painted[0].any() or painted[-1].any() or painted[:, 0].any() or painted[:, -1].any()),
              {"before": stock, "live": live, "fresh": fresh})
    finally:
        if (settings := preferences_window()) is not None:
            with bpy.context.temp_override(window=settings):
                bpy.ops.wm.window_close()
        view.preferences_display_type, prefs.active_section = old_display, old_section
        view.font_path_ui_mono = old_font
        view.font_path_ui = old_interface_font
    # The pointer leaves Pan before the gizmos go back (hiding them under a tip: gizmos_hidden_under_their_tip).
    yield from until("preferences_window_closed", lambda: preferences_window() is None)
    _angelo_jobs.window_activate_simulate(window)
    yield POLL
    move(window, anchor_at_center(part))
    yield from until("stock_font_reload_tip_withdrawn", lambda: not any(bubble(window)))
    view.mini_axis_type, view.show_navigate_ui = old_axis, old_navigate
    space.show_gizmo, space.show_gizmo_navigate = old_gizmo, old_gizmo_navigate


def region_crossing(probe, window, area, button):
    header, part = region(area, 'HEADER'), region(area)
    start = move(window, button())
    end = (part.x + part.width // 2, part.y + part.height // 2)
    assert header.y <= start[1] < header.y + header.height
    assert not header.y <= end[1] < header.y + header.height
    # Drain move()'s (start[0] - 1, start[1]) before handoff_anchor starts at start[0]: the stock tip is already open.
    yield POLL
    yield from until("region_crossing_header_tip_open", lambda: any(bubble(window)))
    yield from motion_handoff(probe, window, part, start, end, "header_to_viewport")


def submenu_dismissal(probe, window, area):
    from _bpy import _angelo_jobs

    class VIEW3D_MT_tooltip_fixture_submenu(bpy.types.Menu):
        bl_label = "View"

        def draw(self, _context):
            self.layout.operator("view3d.view_selected")

    submenu = VIEW3D_MT_tooltip_fixture_submenu
    view = bpy.context.preferences.view
    old_close_leave = view.menu_close_leave
    part, header = region(area), region(area, 'HEADER')
    x, y = move(window, anchor_at_center(part))

    def draw_root(menu, _context):
        menu.layout.menu(submenu.__name__)
        # The passive row is inside the parent and beyond the child menu's safety margin.
        menu.layout.separator(factor=8.0, type='SPACE')
        menu.layout.label(text=STOCK)

    def root_row(text):
        return next(((bx, by, w, h) for owner, _block, label, _operator, bx, by, w, h in _angelo_jobs.popup_buttons()
                     if owner == window.as_pointer() and label == text), None)

    def item():
        return qa_input.popup_button(window, "view3d.view_selected")

    bpy.utils.register_class(submenu)
    try:
        view.menu_close_leave = True
        yield POLL
        with bpy.context.temp_override(window=window, area=area, region=part):
            bpy.context.window_manager.popup_menu(draw_root)
        yield from until("submenu_parent_drawn", lambda: root_row(submenu.bl_label) and root_row(STOCK))
        ox, oy = move(window, root_row(submenu.bl_label))
        for value in ('PRESS', 'RELEASE'):
            window.event_simulate(type='LEFTMOUSE', value=value, x=ox, y=oy)
        yield from until("submenu_item_visible", item)
        start = move(window, item())
        yield POLL
        yield from until("submenu_item_stock_tip_open", lambda: any(bubble(window)))
        bx, by, w, h = root_row(STOCK)
        end = int(bx + w / 2), int(by + h / 2)
        yield from motion_handoff(probe, window, header, start, end, "submenu_exit")
        check("motion_closed_the_submenu_and_kept_its_parent", item() is None and root_row(STOCK) is not None)
    finally:
        try:
            if root_row(submenu.bl_label):
                window.event_simulate(type='ESC', value='PRESS', x=x, y=y)
                yield from until("submenu_fixture_menu_closed", lambda: root_row(submenu.bl_label) is None)
        finally:
            view.menu_close_leave = old_close_leave
            bpy.utils.unregister_class(submenu)


def color_picker_dismissal(probe, window, area):
    from _bpy import _angelo_jobs

    part = region(area)
    view = bpy.context.preferences.view
    old_close_leave = view.menu_close_leave
    world = bpy.data.worlds.new("Tooltip fixture world")
    marker = "Tooltip fixture swatch"

    def header(self, context):
        if context.area == area:
            row = self.layout.row(align=True)
            row.label(text=marker)
            row.prop(world, "color", text="")

    def swatch():
        buttons = tuple((label, x, y, w, h) for owner, block, label, _op, x, y, w, h in _angelo_jobs.region_buttons()
                        if owner == window.as_pointer() and block == "VIEW3D_HT_header")
        return next((following[1:] for previous, following in zip(buttons, buttons[1:])
                     if previous[0] == marker and following[3] > 0 and following[4] > 0), None)

    def eyedropper():
        return qa_input.popup_button(window, "ui.eyedropper_color")

    bpy.types.VIEW3D_HT_header.prepend(header)
    try:
        view.menu_close_leave = True
        area.tag_redraw()
        yield from until("color_picker_swatch_drawn", swatch)
        for outcome in ("untouched", "edited", "accepted"):
            name = "color_picker_" + outcome
            world.color = (0.2, 0.3, 0.4)
            original = tuple(world.color)
            x, y = move(window, swatch())
            yield POLL
            for value in ('PRESS', 'RELEASE'):
                window.event_simulate(type='LEFTMOUSE', value=value, x=x, y=y)
            yield from until(name + "_open", eyedropper)
            start = move(window, eyedropper())
            if outcome == "edited":
                yield POLL
                window.event_simulate(type='WHEELDOWNMOUSE', value='PRESS', x=start[0], y=start[1])
                yield from until(name + "_color_changed", lambda: tuple(world.color) != original)
                start = move(window, eyedropper())
            color = tuple(world.color)
            yield from until(name + "_stock_eyedropper_tip_open", lambda: any(bubble(window)))
            end = popup_exit_point(part, start)
            if outcome == "untouched":
                yield from motion_handoff(probe, window, part, start, end, name, popup_closed=lambda: not eyedropper())
            else:
                stock = bubble(window)
                painted = []

                def observe_transfer(owner):
                    rect = bubble(owner)
                    if any(rect) and rect != stock:
                        painted.append(rect)

                probe.sample = observe_transfer
                kind, value = ('MOUSEMOVE', 'NOTHING') if outcome == "edited" else ('LEFTMOUSE', 'PRESS')
                request_before_event(probe, window, part, handoff_anchor(start, end), kind, value, end, immediate=True)
                yield from until(name + "_closed", lambda: not eyedropper())
                if outcome == "accepted":
                    window.event_simulate(type='LEFTMOUSE', value='RELEASE', x=end[0], y=end[1])
                check(name + "_had_a_prepared_transfer", probe.before_request == stock and probe.result is True)
                yield from stays_closed(name + "_clears_the_pending_transfer", window, .7)
                check(name + "_transfer_never_opened_in_a_draw", not painted, painted)
                probe.sample = None
            check(name + "_closed_and_kept_the_color", not eyedropper() and tuple(world.color) == color, color)
    finally:
        probe.sample, probe.enabled = None, False
        try:
            if eyedropper():
                window.event_simulate(type='ESC', value='PRESS', x=0, y=0)
                yield from until("color_picker_fixture_closed", lambda: not eyedropper())
        finally:
            view.menu_close_leave = old_close_leave
            bpy.types.VIEW3D_HT_header.remove(header)
            bpy.data.worlds.remove(world)


def window_invalidation(probe, window, button, part, anchor):
    ran = False

    class WM_OT_tooltip_fixture_clear(bpy.types.Operator):
        bl_idname = "wm.tooltip_fixture_clear"
        bl_label = "Tooltip fixture"

        def execute(self, _context):
            nonlocal ran
            ran = True
            return {'FINISHED'}

    bpy.utils.register_class(WM_OT_tooltip_fixture_clear)
    keymap = bpy.context.window_manager.keyconfigs.addon.keymaps.new(name="Window", space_type='EMPTY')
    binding = keymap.keymap_items.new(WM_OT_tooltip_fixture_clear.bl_idname, 'F19', 'RELEASE')
    try:
        previous = bubble(window)
        point = move(window, button())
        yield from until("window_invalidation_stock_tip_open",
                         lambda: any(bubble(window)) and bubble(window) != previous)
        stock = bubble(window)
        request_before_event(probe, window, part, anchor, 'F19', 'RELEASE', point)
        yield from until("window_invalidation_ran", lambda: ran)
        check("window_invalidation_had_a_prepared_transfer", probe.before_request == stock and probe.result is True)
        yield from stays_closed("window_invalidation_cancels_the_pending_transfer", window, .8)
    finally:
        keymap.keymap_items.remove(binding)
        bpy.utils.unregister_class(WM_OT_tooltip_fixture_clear)


def requester_teardown(probe, window, area, button):
    """Exit and restore the requesting region before the transfer timer, with no bound key involved."""
    before = {item.as_pointer() for item in window.screen.areas}
    with bpy.context.temp_override(window=window, area=area, region=region(area)):
        assert bpy.ops.screen.area_split(direction='VERTICAL', factor=.55) == {'FINISHED'}
    yield from until("separate_requester_area_created", lambda: len(window.screen.areas) > len(before))
    requester = next(item for item in window.screen.areas if item.as_pointer() not in before)
    # Use non-toolsystem spaces so restoring the area does not trigger a tool-system refresh
    # (WM_toolsystem_ref_set_from_runtime calls WM_tooltip_clear on the whole window).
    requester.type = 'TEXT_EDITOR'
    part = region(requester)
    part_pointer = part.as_pointer()
    exited = False

    class WM_OT_tooltip_fixture_teardown(bpy.types.Operator):
        bl_idname = "wm.tooltip_fixture_teardown"
        bl_label = "Tooltip requester fixture"

        def invoke(self, context, _event):
            context.window_manager.modal_handler_add(self)
            return {'RUNNING_MODAL'}

        def modal(self, _context, event):
            nonlocal exited
            if event.type != 'F20' or event.value != 'RELEASE':
                return {'PASS_THROUGH'}
            requester.type = 'INFO'
            exited = requester.type == 'INFO'
            # Restore the same region while handling this event. It could pass the timer's visibility
            # check again, so the region exit itself has to cancel the original request.
            requester.type = 'TEXT_EDITOR'
            return {'FINISHED'}

    text_handle = bpy.types.SpaceTextEditor.draw_handler_add(probe.draw, (), 'WINDOW', 'POST_PIXEL')
    bpy.utils.register_class(WM_OT_tooltip_fixture_teardown)
    try:
        yield from until("stock_button_drawn_after_split", lambda: button())
        bounds = button()
        point = move(window, bounds)
        yield from until("requester_teardown_stock_tip_open", lambda: any(bubble(window)))
        stock = bubble(window)
        with bpy.context.temp_override(window=window, area=area, region=region(area)):
            assert bpy.ops.wm.tooltip_fixture_teardown('INVOKE_DEFAULT') == {'RUNNING_MODAL'}
        request_before_event(probe, window, part, bounds, 'F20', 'RELEASE', point)
        yield from until("requester_teardown_ran", lambda: exited)
        check("requester_teardown_restored_same_region", region(requester).as_pointer() == part_pointer)
        check("requester_teardown_had_a_prepared_transfer", probe.before_request == stock and probe.result is True)
        deadline = time.monotonic() + .8
        while time.monotonic() < deadline:
            assert bubble(window) == stock, "The stock bubble must outlive the requester's exit"
            yield POLL
        check("requester_teardown_left_stock_alone", bubble(window) == stock)
        move(window, anchor_at_center(region(area)))
        yield from until("stock_tip_left_after_requester_teardown", lambda: not any(bubble(window)))
        yield from stays_closed("requester_teardown_cancels_the_pending_transfer", window, .8)
    finally:
        bpy.types.SpaceTextEditor.draw_handler_remove(text_handle, 'WINDOW')
        bpy.utils.unregister_class(WM_OT_tooltip_fixture_teardown)
        with bpy.context.temp_override(window=window, area=requester, region=region(requester)):
            assert bpy.ops.screen.area_close() == {'FINISHED'}


def gizmo_handoff(probe, window, area):
    part, header = region(area), region(area, 'HEADER')
    prefs = bpy.context.preferences
    threshold = prefs.inputs.move_threshold * prefs.system.ui_scale
    step = math.floor(threshold) + 1
    radius = 2 * step
    assert radius * 2 + 1 < min(part.width, part.height)
    center = part.x + part.width // 2, part.y + part.height // 2
    anchor = center[0] - radius, center[1] - radius, radius * 2 + 1, radius * 2 + 1
    gizmos = {}
    tip_at_motion = None

    class VIEW3D_GT_tooltip_fixture(bpy.types.Gizmo):
        bl_idname = "VIEW3D_GT_tooltip_fixture"

        def draw(self, _context):
            pass  # The test reads the stock tooltip and highlight, independent of the gizmo's artwork.

        def test_select(self, context, location):
            nonlocal tip_at_motion
            dx = location[0] - context.region.width // 2
            dy = location[1] - context.region.height // 2
            if dx == step and dy == 0 and tip_at_motion is None:
                # The WM distance check runs before this gizmo handler and before the transfer timer.
                tip_at_motion = bubble(context.window)
            return 0 if abs(dx) <= radius and abs(dy) <= radius else -1

    class VIEW3D_GGT_tooltip_fixture(bpy.types.GizmoGroup):
        bl_idname = "VIEW3D_GGT_tooltip_fixture"
        bl_label = "Tooltip gizmo fixture"
        bl_space_type = 'VIEW_3D'
        bl_region_type = 'WINDOW'
        bl_options = {'3D', 'PERSISTENT'}

        @classmethod
        def poll(cls, context):
            return context.area == area

        def setup(self, _context):
            gizmo = self.gizmos.new(VIEW3D_GT_tooltip_fixture.bl_idname)
            gizmo.target_set_operator("view3d.view_all")
            gizmos["target"] = gizmo

    space = area.spaces.active
    visible = space.show_gizmo
    bpy.utils.register_class(VIEW3D_GT_tooltip_fixture)
    try:
        bpy.utils.register_class(VIEW3D_GGT_tooltip_fixture)
        try:
            space.show_gizmo = True
            part.tag_redraw()
            yield from until("3d_gizmo_ready", lambda: "target" in gizmos)
            move(window, anchor)
            yield from until("3d_gizmo_stock_tip_open",
                             lambda: gizmos["target"].is_highlight and any(bubble(window)))
            stock = bubble(window)
            yield .18
            # The gizmo stays highlighted. Only the stock distance check should retire its bubble.
            stepped = center[0] + step, center[1]
            request_before_event(probe, window, header, anchor, 'MOUSEMOVE', 'NOTHING', stepped)
            yield from until("gizmo_handoff_reached_draw", lambda: probe.draws and probe.result is True)
            check("3d_gizmo_handoff_started_with_stock", probe.before_request == stock, (center, stepped, threshold))
            yield from until("gizmo_handled_the_threshold_motion", lambda: tip_at_motion is not None)
            check("gizmo_motion_retired_the_stock_tip", not any(tip_at_motion), tip_at_motion)
            yield from until("canvas_opens_after_gizmo_motion", lambda: any(bubble(window)))
            canvas = bubble(window)
            check("3d_gizmo_kept_highlight_past_stock_threshold",
                  step > threshold and gizmos["target"].is_highlight and canvas != stock, (stock, canvas))
            probe.enabled = True
            check("3d_gizmo_handoff_painted_canvas_text", ink(capture("canvas-after-gizmo", window), canvas).any())
            probe.enabled = False
            header.tag_redraw()
            yield from until("3d_gizmo_canvas_tip_withdrawn", lambda: not any(bubble(window)))
        finally:
            space.show_gizmo = visible
            bpy.utils.unregister_class(VIEW3D_GGT_tooltip_fixture)
    finally:
        bpy.utils.unregister_class(VIEW3D_GT_tooltip_fixture)


def workspace_and_stock_tip(probe, window):
    old = window.workspace
    target = next(workspace for workspace in bpy.data.workspaces
                  if workspace != old and any(a.type == 'VIEW_3D' for s in workspace.screens for a in s.areas))
    part = region(viewport(window))
    yield from open_tip(probe, window, part, anchor_at_center(part))
    window.workspace = target
    yield from until("workspace_switched", lambda: window.workspace == target and not any(bubble(window)))
    yield from stays_closed("workspace_switch_removes_the_old_tip", window, .7)
    probe.enabled = False
    area = viewport(window)

    def stock_buttons(self, context):
        if context.area == area:
            self.layout.operator("view3d.view_all", text=STOCK)
            self.layout.separator(factor=3.0)
            self.layout.operator("view3d.view_selected")

    space = area.spaces.active
    system = bpy.context.preferences.system
    old_aa, old_gizmo = system.viewport_aa, space.show_gizmo
    bpy.types.VIEW3D_HT_header.prepend(stock_buttons)
    try:
        # Animation's fresh 3D view starts with 8-sample Workbench TAA and gizmos; a self-redraw of the
        # 3D window while probe.enabled is False withdraws the pending canvas request during its 0.5 s delay.
        system.viewport_aa = 'OFF'
        space.show_gizmo = False
        area.tag_redraw()
        button = lambda: qa_input.region_button(window, "view3d.view_all", text=STOCK)
        other_button = lambda: qa_input.region_button(window, "view3d.view_selected", text="Frame Selected")
        yield from until("stock_buttons_drawn", lambda: button() and other_button())
        move(window, button())
        yield from until("stock_button_tooltip_opened", lambda: any(bubble(window)))
        check("stock_button_tooltip_works_after_canvas_teardown",
              ink(capture("stock-tooltip", window), bubble(window)).any(), bubble(window))
        stock = bubble(window)
        screen = window.screen.as_pointer()
        other = other_button()
        x, y, w, h = button()
        ox, oy, ow, oh = other
        assert ox > x + w
        bottom = min(y, oy)
        anchor = x, bottom, ox + ow - x, max(y + h, oy + oh) - bottom
        # Leave the button without starting another stock tooltip. The pointer remains in the canvas anchor.
        spacer = int((x + w + ox) / 2), int(y + h / 2)
        part = region(area)
        yield .18
        request_before_event(probe, window, part, anchor, 'MOUSEMOVE', 'NOTHING', spacer)
        yield from until("stock_handoff_reached_draw", lambda: probe.draws and probe.result is True)
        check("the_stock_tip_is_retired_during_the_new_canvas_delay", probe.before_request == stock)
        yield from until("fresh_canvas_delay_without_a_stock_bubble", lambda: not any(bubble(window)))
        yield from until("canvas_opens_after_a_move_inside_its_anchor", lambda: any(bubble(window)),
                         lambda: {"draws": probe.draws, "requests": probe.requests, "bubble": bubble(window)})
        canvas = bubble(window)
        check("canvas_replaced_stock_on_the_same_screen",
              window.screen.as_pointer() == screen and canvas != stock and probe.requests == 1,
              (stock, canvas, probe.draws, probe.requests))
        probe.enabled = True
        check("canvas_replacement_painted_text", ink(capture("canvas-after-stock", window), canvas).any())
        probe.enabled = False
        move(window, other)  # The pointer remains on the canvas anchor while stock claims the slot again.
        yield from until("stock_replaces_the_canvas_on_the_same_screen",
                         lambda: any(bubble(window)) and bubble(window) != canvas)
        check("stock_replacement_painted_text", window.screen.as_pointer() == screen
              and ink(capture("stock-after-canvas", window), bubble(window)).any())
        yield from region_crossing(probe, window, area, other_button)
        yield from submenu_dismissal(probe, window, area)
        yield from color_picker_dismissal(probe, window, area)
        yield from standalone_popup_dismissal(probe, window, area)
        yield from window_invalidation(probe, window, button, part, anchor)
        yield from gizmo_handoff(probe, window, area)
        yield from requester_teardown(probe, window, area, button)
    finally:
        system.viewport_aa = old_aa
        space.show_gizmo = old_gizmo
        bpy.types.VIEW3D_HT_header.remove(stock_buttons)
        window.workspace = old
