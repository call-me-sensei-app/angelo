# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The waiting chat still reuses frames while the pointer rests on its actual + control.

The controller's busy state drives the production chat draw and animation timer. Compare idle, canvas-tip and
native-tip frames with the same pending turn. No provider starts. Run through run_native_suites.py --gui.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login.

import json
import time
import traceback
from pathlib import Path

import bpy

import qa_boot
import qa_input
import qa_look
from angelo_agent import chat_view, console, marble_frames, marble_host, product_env, ui, window_tips

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default startup (the manifest's default_chat): it waits in that chat.

REPORT = Path(os.environ["ANGELO_QA_DIR"]) / "waiting-tooltips-gui.json"
state = {"phase": "boot", "success": False, "checks": {}, "samples": {}}
POLL = .04
SAMPLE_SECONDS = 1.5
bpy.context.preferences.use_preferences_save = False


def until(name, predicate):
    state["phase"] = name
    deadline = time.monotonic() + 8
    while not predicate():
        assert time.monotonic() < deadline, "Timed out waiting for " + name
        yield POLL


def move(window, point):
    window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=point[0], y=point[1])


def watch(name, visible, renewals):
    """Wall time on the main thread, split by actual reused and full frames. This observer asks for no draws."""
    state["phase"] = name
    start = time.monotonic()
    before = dict(marble_frames.stats)
    requested, drew = marble_host.frames, chat_view.draw_count
    offset, observations = len(renewals), []
    # Waiting frames are paced to a share of the main thread by their measured cost (marble_wait.frame_interval): on a
    # slow renderer (a software-GL VM drew the wide chat in 9-14 ms, and the clock redraws it in full each second) a
    # frame comes every 0.4-0.6 s. Sample at least SAMPLE_SECONDS, and on until two reused frames (at most 6 s), so
    # "keeps reusing" measures reuse, never the renderer's speed; full draws stay bounded by clock refreshes below.
    def sampling():
        elapsed = time.monotonic() - start
        return elapsed < SAMPLE_SECONDS or (marble_frames.stats["reused"] - before["reused"] < 2 and elapsed < 6.0)
    while sampling():
        observations.append(bool(visible()))
        yield POLL
    elapsed = time.monotonic() - start
    delta = {key: value - before[key] for key, value in marble_frames.stats.items()}
    costs = renewals[offset:]
    details = state["samples"][name] = {
        "seconds": elapsed, "timer_requests": marble_host.frames - requested,
        "chat_full_draws": chat_view.draw_count - drew, "full_frames": delta["full"],
        "reused_frames": delta["reused"], "clock_refreshes": delta["clock"],
        "full_ms_per_frame": delta["full_seconds"] * 1000 / delta["full"] if delta["full"] else None,
        "reused_ms_per_frame": delta["reused_seconds"] * 1000 / delta["reused"] if delta["reused"] else None,
        "native_renewals": len(costs), "native_renewed": sum(accepted for _, accepted in costs),
        "native_renewal_us": sum(spent for spent, _ in costs) * 1e6 / len(costs) if costs else None,
        "visibility_samples": len(observations), "visibility_matches": sum(observations),
        "paced_frame_cost_ms": marble_frames.frame_cost * 1000,
    }
    state["checks"][name + "_keeps_reusing"] = details["reused_frames"] >= 2
    # A second boundary can refresh the status line and the picture can reach its maximum age
    # during the sample. Allow one additional full draw for that expiry or an external redraw.
    state["checks"][name + "_bounds_extra_full_draws"] = details["chat_full_draws"] <= delta["clock"] + 1
    state["checks"][name + "_keeps_its_tooltip_state"] = bool(observations) and all(observations)
    return details


def font_change(window, area, region, view, bubble):
    """Change Tooltip points in a timer tick that would otherwise reuse its prepared rows."""
    from angelo_agent import canvas_controls

    label = "Attach reference images or files and explore the available tools for the current conversation."
    label_of = canvas_controls.label_of
    style = bpy.context.preferences.ui_styles[0].tooltip
    points = style.points
    redraw, rows, renew = marble_host._redraw_chats, window_tips._rows, window_tips.renew
    seen = {"changed": False, "stale_renewal_refused": False, "small_rows": None, "large_rows": None}

    def long_label(state, key):
        return label if key == ("attach", None) else label_of(state, key)

    def change_on_request(frame=True):
        if frame and not seen["changed"]:
            entry = marble_frames._kept.get(area.session_uid, {})
            controller = ui.get_controller()
            wait = marble_host.current(controller)
            # Allow a short draw interval before the waiting clock or the texture lifetime changes.
            now = time.monotonic() + 2 * POLL
            if entry.get("tip") and wait and now - entry["at"] < marble_frames.REFRESH:
                key = marble_frames.key(area, region, controller, view(), wait, now)
                if key == entry["key"]:
                    style.points = 32
                    seen["changed"] = True
        return redraw(frame)

    def observe_renewal(kept):
        accepted = renew(kept)
        if seen["changed"] and not accepted:
            seen["stale_renewal_refused"] = True
        return accepted

    def measure(owner, message):
        result = rows(owner, message)
        if owner == window and bpy.context.area == area and message == label:
            if not seen["changed"]:
                seen["small_rows"] = result
            elif seen["stale_renewal_refused"]:
                seen["large_rows"] = result
        return result

    canvas_controls.label_of = long_label
    window_tips._rows, window_tips.renew = measure, observe_renewal
    try:
        style.points = 10
        yield from until("long_label_open_at_the_small_font",
                         lambda: seen["small_rows"] and any(bubble())
                         and marble_frames._kept.get(area.session_uid, {}).get("tip"))
        opened = bubble()
        marble_host._redraw_chats = change_on_request
        yield from until("new_tooltip_font_measured_on_a_timer_frame",
                         lambda: seen["large_rows"] and any(bubble()) and bubble()[3] > opened[3])
        state["checks"]["font_change_rewraps_cached_tip"] = (
            seen["stale_renewal_refused"] and seen["large_rows"].count("\n") > seen["small_rows"].count("\n"))
        state["font_change"] = {"before": opened, "after": bubble(), **seen}
    finally:
        marble_host._redraw_chats, window_tips._rows, window_tips.renew = redraw, rows, renew
        canvas_controls.label_of = label_of
        style.points = points


def painted_rtl_row(window, area, region, view, attach):
    """Use a long Arabic feature label to make the real narrow + menu elide a painted row."""
    from angelo_agent import canvas_rtl, chat_add_draw, chat_destinations, rtl_text, ui_text

    look = qa_look.apply(language="ar_EG", scale=1.0)
    entries, top_level = chat_destinations.entries, chat_add_draw.top_level
    shown = {}
    # One word wider than any tile: the + menu wraps whole words and shortens only a word that cannot fit (chat fit,
    # chat_add_layout._whole); a label of ordinary words wraps whole and paints no shortened row.
    label = "تحديدالعناصرالمتصلةعلىسطحالنموذجوإظهارالحدودالمخفية في طريقة العرض"

    def long_label(*args, **kwargs):
        row = next(row for row in entries(*args, **kwargs) if row["placement"] == "grid" and row["kind"] != "group")
        return [dict(row, label=label, subtitle="", section="", translate=False)]

    def observe(*args, **kwargs):
        source, items, geometry = top_level(*args, **kwargs)
        shown.clear()
        for cell in geometry["cells"]:
            item = items[cell["index"]]
            if cell.get("elided"):
                # In a one-column menu the tile is centered. Inset one edge so the same
                # production painter exposes a mirrored versus unmirrored anchor error.
                x, y, w, h = cell["rect"]
                inset = w / 8
                cell["rect"] = (x + inset, y, w - inset, h)
                shown[(item["action"], item["value"])] = (cell["rect"], item["title"])
        return source, items, geometry

    chat_destinations.entries, chat_add_draw.top_level = long_label, observe
    try:
        assert ui_text.is_rtl()
        area.tag_redraw()
        yield POLL
        yield from until("rtl_attach_is_painted", lambda: attach())
        x, y = qa_input.chat_point(region, attach(), rtl=True)
        move(window, (x, y))
        yield POLL
        for value in ('PRESS', 'RELEASE'):
            window.event_simulate(type='LEFTMOUSE', value=value, x=x, y=y)
        yield from until("a_painted_elided_rtl_row", lambda: any(
            (action, value) in shown for _, action, value in view().get("popup_hits", ())))
        hit, action, value = next(item for item in view()["popup_hits"] if item[1:] in shown)
        rect, name = shown[action, value]
        expected = qa_input.chat_rect(region, rect, rtl=True)
        unmirrored = qa_input.chat_rect(region, rect, rtl=False)
        assert canvas_rtl.pixels(*expected) != canvas_rtl.pixels(*unmirrored)
        window_tips.last = None
        move(window, qa_input.chat_point(region, hit, rtl=True))
        yield from until("rtl_row_opens_the_native_tip", lambda: window_tips.last and any(window.tooltip_rect()))
        requested, anchor = window_tips.last
        state["rtl_row"] = {"anchor": anchor, "expected": expected, "label": requested,
                            "bubble": tuple(window.tooltip_rect())}
        # The same float geometry reaches both sides along different arithmetic, so an edge at an exact half pixel can
        # round either way: within a pixel of the mirrored place, and nearer it than the unmirrored one.
        mirrored, plain = canvas_rtl.pixels(*expected), canvas_rtl.pixels(*unmirrored)
        state["checks"]["painted_rtl_row_native_anchor"] = (
            max(abs(a - b) for a, b in zip(anchor, mirrored)) <= 1
            and sum(abs(a - b) for a, b in zip(anchor, mirrored)) < sum(abs(a - b) for a, b in zip(anchor, plain)))
        state["checks"]["painted_rtl_row_native_label"] = (
            requested == name == label and rtl_text.has_rtl(requested))
    finally:
        chat_destinations.entries, chat_add_draw.top_level = entries, top_level
        view().pop("popover", None)
        qa_look.restore(look)
        area.tag_redraw()


def run():
    from _bpy import _angelo_jobs

    prefs = bpy.context.preferences.view
    tooltips = prefs.show_tooltips
    prefs.show_tooltips = True
    look = qa_look.apply(language="en_US", scale=1.0)
    reduced = marble_host.reduced
    marble_host.reduced = lambda: False  # Give every machine the same moving wait.
    renew = getattr(window_tips, "renew", None)
    renewals = []

    def timed_renew(kept):
        start = time.perf_counter()
        accepted = renew(kept)
        renewals.append((time.perf_counter() - start, accepted))
        return accepted

    if renew is not None:
        window_tips.renew = timed_renew
    try:
        window = bpy.context.window_manager.windows[0]
        _angelo_jobs.window_activate_simulate(window)
        area = next(a for a in window.screen.areas if console.is_chat(a))
        region = next(r for r in area.regions if r.type == 'WINDOW')
        view = lambda: chat_view._views.get(area.session_uid, {})
        bubble = lambda: tuple(window.tooltip_rect())
        attach = lambda: next((r for r, action, _ in view().get("hits", ()) if action == "attach"), None)
        controller = ui.get_controller()
        message = {"role": "user", "text": "Keep the current view while the turn waits."}
        messages = controller.state["messages"]
        previous = controller.busy, controller.status, controller.turn_started, controller._request_message_index
        controller._request_message_index = len(messages)
        messages.append(message)
        controller.busy, controller.status = True, "Thinking"
        controller.turn_started = (controller._request_generation, time.monotonic())
        controller.version += 1
        area.tag_redraw()
        try:
            yield from until("a_live_wait_in_the_chat", lambda: marble_host.current(controller) is not None and attach())
            state["wide_layout_width"] = region.width / chat_view.ui_scale()
            assert state["wide_layout_width"] >= 160, "The first case needs a canvas that can hold its tooltip"
            away = lambda: (region.x + region.width // 2, region.y + region.height // 2)
            move(window, away())
            yield from until("wide_idle", lambda: not view().get("hover") and not any(bubble()))
            yield from watch("wide_idle", lambda: not view().get("tip_rect") and not any(bubble()), renewals)

            move(window, qa_input.chat_point(region, attach()))
            yield from until("wide_canvas_tip", lambda: view().get("tip_rect") and view().get("hover") == ("attach", None))
            yield from watch("wide_canvas_tip", lambda: view().get("tip_rect") and not any(bubble()), renewals)

            result = yield from qa_input.resize_area(window, area, round(96 * chat_view.ui_scale()))
            assert result == {'FINISHED'}, result
            move(window, away())
            yield from until("narrow_canvas_drawn", lambda: region.width / chat_view.ui_scale() < 112 and attach())
            state["narrow_layout_width"] = region.width / chat_view.ui_scale()
            yield from watch("narrow_idle", lambda: not view().get("tip_rect") and not any(bubble()), renewals)

            move(window, qa_input.chat_point(region, attach()))
            yield from until("narrow_native_tip", lambda: any(bubble()) and view().get("hover") == ("attach", None))
            opened = bubble()
            sample = yield from watch("narrow_native_tip", lambda: bubble() == opened, renewals)
            state["checks"]["cached_frames_renew_the_open_native_tip"] = (
                sample["reused_frames"] >= 2 and sample["native_renewed"] == sample["reused_frames"])

            yield from font_change(window, area, region, view, bubble)

            move(window, away())
            yield from until("native_tip_withdrawn", lambda: not any(bubble()) and view().get("hover") != ("attach", None))
            state["checks"]["no_draw_error"] = not (chat_view.last_error or marble_frames.last_error or marble_host.last_error)
        finally:
            controller.busy, controller.status, controller.turn_started, controller._request_message_index = previous
            messages.remove(message)
            controller.version += 1
            area.tag_redraw()
        yield from painted_rtl_row(window, area, region, view, attach)
    finally:
        if renew is not None:
            window_tips.renew = renew
        marble_host.reduced = reduced
        prefs.show_tooltips = tooltips
        qa_look.restore(look)


steps = run()


def tick():
    try:
        return next(steps)
    except StopIteration:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    except Exception as error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
    REPORT.write_text(json.dumps(state, indent=2))
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(qa_boot.gated(tick), first_interval=.2)
