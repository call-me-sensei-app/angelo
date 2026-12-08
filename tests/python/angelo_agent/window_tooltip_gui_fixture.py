# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The draw requester, input and framebuffer observations for the native tooltip GUI suite."""

import os
import tempfile
import time
from pathlib import Path

import qa_hit
import qa_waits
import bpy

import popup_pixels
from angelo_agent import window_tips

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-window-tooltip-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
state = {"phase": "boot", "success": False, "checks": {}, "details": {}}
POLL = 0.04
MESSAGE = "Selection and navigation shortcuts"


def main_window():
    return bpy.context.window_manager.windows[0]


def viewport(window):
    return max((area for area in window.screen.areas if area.type == 'VIEW_3D'),
               key=lambda area: area.width * area.height)


def region(area, kind='WINDOW'):
    return next((part for part in area.regions if part.type == kind), None)


def check(name, passed, details=None):
    state["checks"][name] = bool(passed)
    if details is not None:
        state["details"][name] = details
    assert passed, name


def until(name, condition, details=None):
    state["phase"] = name
    deadline = time.monotonic() + 8 * qa_waits.timeout_scale()   # The suites' shared allowance for a loaded host.
    while not condition():
        if time.monotonic() >= deadline:
            if details is not None:
                state["details"][name] = details() if callable(details) else details
            raise AssertionError("Timed out waiting for " + name)
        yield POLL


def bubble(window):
    return tuple(window.tooltip_rect())


def move(window, rect):
    x, y, w, h = rect
    point = (int(x + w / 2), int(y + h / 2))
    window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=point[0] - 1, y=point[1])
    window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=point[0], y=point[1])
    return point


def capture(name, window):
    path = OUT / (name + ".png")
    with bpy.context.temp_override(window=window):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        assert bpy.ops.screen.screenshot(filepath=str(path)) == {'FINISHED'}
    return popup_pixels.load(path)


def anchor_at_center(part):
    return part.x + part.width // 2 - 16, part.y + part.height // 2 - 8, 32, 16


def bundled_mono_font():
    path = Path(bpy.utils.system_resource("DATAFILES", path="fonts")) / "DejaVuSansMono.woff2"
    assert path.is_file(), path
    return str(path)


class Probe:
    """A canvas hand-off belonging to just one window and region, renewed by its POST_PIXEL handler."""

    def __init__(self):
        self.target = None
        self.handles = []
        self.sample = None
        self.after_request = None
        self.draws = 0
        self.requests = 0

    def install(self):
        for kind in ('WINDOW', 'ASSET_SHELF', 'HEADER'):
            handle = bpy.types.SpaceView3D.draw_handler_add(self.draw, (), kind, 'POST_PIXEL')
            self.handles.append((handle, kind))

    def remove(self):
        for handle, kind in self.handles:
            bpy.types.SpaceView3D.draw_handler_remove(handle, kind)

    def arm(self, window, part, anchor, text=MESSAGE, *, immediate=True, prepared=False):
        self.target = (window.as_pointer(), part.as_pointer())
        self.anchor, self.text, self.immediate, self.prepared = anchor, text, immediate, prepared
        self.draws, self.requests, self.enabled = 0, 0, True
        self.result = None
        part.tag_redraw()

    def draw(self):
        window, part = bpy.context.window, bpy.context.region
        if self.target is None or part is None or window is None:
            return
        if self.target != (window.as_pointer(), part.as_pointer()):
            return
        self.draws += 1
        if self.sample is not None:
            self.measured = self.sample(window)
        if self.enabled:
            self.requests += 1
            if self.result is None:
                self.before_request = bubble(window)
            if self.prepared:
                self.result = window.tooltip_request(self.text, self.anchor, immediate=self.immediate)
            else:
                self.result = window_tips.window_tip(window, self.anchor, self.text, immediate=self.immediate)
            if self.after_request is not None:
                callback, self.after_request = self.after_request, None
                callback()

    def measure_in_draw(self, window, part, sample):
        self.target = (window.as_pointer(), part.as_pointer())
        self.enabled, self.sample, self.measured = False, sample, None
        part.tag_redraw()
        try:
            yield from until("sample_in_the_owning_draw", lambda: self.measured is not None)
            return self.measured
        finally:
            self.sample = None


def open_tip(probe, window, part, anchor, *, pending=False, text=MESSAGE, prepared=False):
    # Give the native delay its full interval even just after another tip was open.
    point = move(window, anchor)
    yield .18
    probe.arm(window, part, anchor, text, immediate=not pending, prepared=prepared)
    yield from until("request_reached_the_draw", lambda: probe.draws)
    assert probe.result is True, "The window must take the on-anchor request"
    if pending:
        assert bubble(window) == (0, 0, 0, 0), "The test must act before the tooltip opens"
    else:
        yield from until("request_opened", lambda: any(bubble(window)))
    return point


def stays_closed(label, window, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        assert not any(bubble(window)), label
        yield POLL
    check(label, not any(bubble(window)))


def request_before_event(probe, window, part, anchor, event_type, value, point, *, immediate=False):
    def queue_event():
        probe.enabled = False
        window.event_simulate(type=event_type, value=value, x=point[0], y=point[1])

    # Queue the event before the transfer timer. A redraw cannot replace a lost request.
    probe.after_request = queue_event
    probe.arm(window, part, anchor, immediate=immediate)


def handoff_anchor(start, end):
    left, right = sorted((start[0], end[0]))
    bottom, top = sorted((start[1], end[1]))
    return left, bottom, right - left + 1, top - bottom + 1


def motion_handoff(probe, window, part, start, end, name, *, popup_closed=None):
    """The queued tooltip must open before the requester can renew it."""
    stock = bubble(window)
    assert any(stock)
    anchor = handoff_anchor(start, end)
    requests_at_open = None

    def opened():
        nonlocal requests_at_open
        rect = bubble(window)
        if not any(rect) or rect == stock or (popup_closed is not None and not popup_closed()):
            return False
        if requests_at_open is None:
            requests_at_open = probe.requests
        return True

    def renew_after_open(_owner):
        # Motion or teardown can redraw the requester before the test timer sees the new tooltip.
        # Even in that draw, renewal is allowed only once the original request actually opened.
        if opened():
            probe.enabled = True

    try:
        probe.sample = renew_after_open
        request_before_event(probe, window, part, anchor, 'MOUSEMOVE', 'NOTHING', end, immediate=True)
        yield from until(name + "_request_drawn", lambda: probe.draws)
        check(name + "_queued_behind_stock", probe.before_request == stock and probe.result is True,
              {"stock": stock, "anchor": anchor, "start": start, "end": end})
        yield from until(name + "_canvas_opens", opened)
        rect = bubble(window)
        check(name + "_opens_from_the_original_request", requests_at_open == 1, requests_at_open)
        check(name + "_keeps_the_requester_visible", part.width > 1 and part.height > 1, rect)
        probe.enabled = True
        check(name + "_paints_the_canvas_text", ink(capture(name, window), rect).any())
    finally:
        probe.sample, probe.enabled = None, False
        part.tag_redraw()
    yield from until(name + "_canvas_withdrawn", lambda: not any(bubble(window)))


def popup_exit_point(part, start):
    """Move far across the viewport, away from a fixture popup and its opener."""
    far_side = 7 if start[0] < part.x + part.width // 2 else 1
    x, y = qa_hit.xy(qa_hit.RAW, part, far_side * part.width // 8, part.height // 2)
    return int(x), int(y)


def standalone_popup_dismissal(probe, window, area):
    """The floating popup's own handler closes the whole menu on pointer exit."""
    import qa_input

    part, header = region(area), region(area, 'HEADER')
    view = bpy.context.preferences.view
    old_close_leave = view.menu_close_leave
    x, y = move(window, anchor_at_center(part))

    def draw(menu, _context):
        menu.layout.operator("view3d.view_all")

    def item():
        return qa_input.popup_button(window, "view3d.view_all")

    try:
        view.menu_close_leave = True
        yield POLL
        with bpy.context.temp_override(window=window, area=area, region=part):
            bpy.context.window_manager.popup_menu(draw)
        yield from until("standalone_popup_visible", item)
        start = move(window, item())
        yield from until("standalone_popup_stock_tip_open", lambda: any(bubble(window)))
        end = popup_exit_point(part, start)
        yield from motion_handoff(probe, window, header, start, end, "standalone_popup_exit",
                                  popup_closed=lambda: not item())
        check("motion_closed_the_whole_standalone_popup", item() is None)
    finally:
        try:
            if item():
                window.event_simulate(type='ESC', value='PRESS', x=x, y=y)
                yield from until("standalone_popup_fixture_closed", lambda: not item())
        finally:
            view.menu_close_leave = old_close_leave


def native_queue_modal_pass_through(window):
    """A modal handler appends two moves while a downstream handler is waiting for the current one."""
    area = viewport(window)
    part = region(area)
    x, y = part.x + part.width // 2, part.y + part.height // 2
    first, middle, last = (x - 3, y), (x, y), (x + 3, y)
    received = []
    running = 0

    def enqueue(point):
        window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=point[0], y=point[1], use_native_queue=True)

    class WM_OT_tooltip_fixture_native_queue(bpy.types.Operator):
        bl_idname = "wm.tooltip_fixture_native_queue"
        bl_label = "Tooltip fixture"
        inject: bpy.props.BoolProperty()

        def invoke(self, context, _event):
            nonlocal running
            assert context.window_manager.modal_handler_add(self)
            running += 1
            return {'RUNNING_MODAL'}

        def modal(self, _context, event):
            nonlocal running
            if event.type == 'F20':
                if event.value == 'PRESS':
                    running -= 1
                    return {'CANCELLED', 'PASS_THROUGH'}
                if self.inject and event.value == 'RELEASE':
                    # Append in dispatch, after the window manager has queued this iteration's timers.
                    # The first move must be the tail when its modal handler runs.
                    enqueue(first)
            elif event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
                point = event.mouse_x, event.mouse_y
                if self.inject and point == first:
                    enqueue(middle)
                    enqueue(last)
                if not self.inject and point in (first, middle, last):
                    received.append((event.type, point, (event.mouse_prev_x, event.mouse_prev_y)))
                if point == last:
                    running -= 1
                    return {'FINISHED', 'PASS_THROUGH'}
            return {'PASS_THROUGH'}

    bpy.utils.register_class(WM_OT_tooltip_fixture_native_queue)
    try:
        with bpy.context.temp_override(window=window, area=area, region=part):
            for inject in (False, True):  # Blender dispatches the most recently added handler first.
                assert bpy.ops.wm.tooltip_fixture_native_queue('INVOKE_DEFAULT', inject=inject) == {'RUNNING_MODAL'}
        window.event_simulate(type='F20', value='RELEASE', x=x, y=y)
        yield from until("both_native_queue_modals_finished", lambda: not running)
        check("modal_pass_through_keeps_the_dispatching_motion_and_coalesces_waiting_motion",
              [sample[:2] for sample in received] == [('MOUSEMOVE', first),
                                                      ('INBETWEEN_MOUSEMOVE', middle), ('MOUSEMOVE', last)]
              and [sample[2] for sample in received[1:]] == [first, middle], received)
    finally:
        if running:
            window.event_simulate(type='F20', value='PRESS', x=x, y=y)
            yield from until("native_queue_modals_cancelled", lambda: not running)
        bpy.utils.unregister_class(WM_OT_tooltip_fixture_native_queue)


def topbar_rearm(probe, window):
    """A same-anchor move after activation redraws a header region and rearms its tip. Python can draw in no global area
    (Blender gives the Top Bar and status bar no Space type, so no draw callback), and no Angelo canvas does: the 3D
    View's header is the header a canvas can request from."""
    from _bpy import _angelo_jobs
    from qa_input import blank_header_point

    area = part = None

    def draw_topbar():
        nonlocal area, part
        context = bpy.context
        if context.window == window and context.area == viewport(window) and context.region.alignment != 'RIGHT':
            area, part = context.area, context.region
            probe.draw()

    handle = bpy.types.SpaceView3D.draw_handler_add(draw_topbar, (), 'HEADER', 'POST_PIXEL')
    try:
        with bpy.context.temp_override(window=window):
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
        yield from until("topbar_requester_drawn", lambda: part is not None)
        check("requester_belongs_to_a_header", area.type == 'VIEW_3D' and part.type == 'HEADER')
        point = blank_header_point(window, header=part)
        assert point is not None, "The Top Bar needs an anchor clear of stock hover targets"
        x, y = point
        anchor = x - 1, y - 1, 3, 3

        def enqueue(event_type, pointer_x):
            window.event_simulate(type=event_type, value='NOTHING', x=pointer_x, y=y, use_native_queue=True)

        yield from open_tip(probe, window, part, anchor)
        opened = bubble(window)
        enqueue('WINDOW_DEACTIVATE', x)
        yield from until("topbar_tip_closes_on_deactivate", lambda: not any(bubble(window)))
        drawn = probe.draws
        _angelo_jobs.window_activate_simulate(window)
        part.tag_redraw()
        yield from until("topbar_draw_after_activation", lambda: probe.draws > drawn)
        yield from stays_closed("topbar_activation_refresh_does_not_rearm", window, .7)

        drawn = probe.draws
        enqueue('MOUSEMOVE', x + 1)  # Only the window manager tags the rearm redraw.
        yield from until("topbar_fresh_move_redraws_and_rearms", lambda: probe.draws > drawn and any(bubble(window)))
        check("topbar_same_anchor_nudge_reopens_the_tip", bubble(window) == opened,
              {"anchor": anchor, "before": opened, "after": bubble(window), "draws": probe.draws - drawn})
    finally:
        probe.enabled = False
        bpy.types.SpaceView3D.draw_handler_remove(handle, 'HEADER')
        if part is not None:
            part.tag_redraw()
    yield from until("topbar_tip_withdrawn", lambda: not any(bubble(window)))


def ink(frame, rect):
    """The white glyph pixels from a black, opaque native tooltip theme."""
    x, y, w, h = rect
    return frame[y:y + h, x:x + w, :3].min(axis=2) > 127


def sculpting(window, area):
    """Enter Sculpt mode on a mesh: plain Blender (this suite runs without the add-on) shows an asset shelf there (its
    brushes) and none in Object mode, where the shelf toggle is read-only."""
    layer = window.view_layer
    mesh = next((obj for obj in layer.objects if obj.type == 'MESH'), None)
    if mesh is None:
        mesh = bpy.data.objects.new("Shelf mesh", bpy.data.meshes.new("Shelf mesh"))
        window.scene.collection.objects.link(mesh)
        mesh.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    layer.objects.active = mesh
    with bpy.context.temp_override(window=window, area=area, region=region(area)):
        assert bpy.ops.object.mode_set(mode='SCULPT') == {'FINISHED'}
