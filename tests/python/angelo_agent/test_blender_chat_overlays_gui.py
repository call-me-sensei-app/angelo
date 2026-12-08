# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the chat draws over its own controls takes every interaction inside it, in the running app, through the
window as a person presses (2.2.0 final audit of F5final16, 6434e7ca097: the @-mention list let a press through to the
Changes pill beneath it; the blocked-tool notice and an approval's reveal shield left the controls beneath them live
in C's consent regions; chat_covers).

Real default startup; transcript rows, a scene change (the Changes pill), the @ list's rows, a blocked click's notice
and a reveal shield are put in the chat's state directly (no provider, account or network). For each overlay, left
to right, at a 0.7 interface scale (C's native rectangles, whole pixels, against the cover's edge) and right to left
(Arabic):

* **@ list over Changes**: no hit and no C consent region (``grant_guard.canvas_regions``, recorded) lies under the
  list except its rows; the pointer on it hovers no transcript row or pill; a press on a row where the pill lies
  beneath picks the row and never opens Changes; the wheel, a right and a middle press on it reach nothing,
  while the wheel on the transcript beside it scrolls (the check is not vacuous); Tab with it open picks its row.
* **Blocked-tool notice over the pills**: no hit or C region under it; a press on it where the pill lies beneath (the
  press that also ends the notice, read against that frame's hits) opens nothing.
* **Reveal shield over a transcript control** (the last control in the transcript's view): as before covers (no
  cover): its inert hit takes a press first and C keeps the control's region; a press under it runs nothing; when it
  lapses, the control is still there.
* **Paged history**: in a chat longer than a page, the transcript bar's thumb dragged to the top loads the first
  page and to the bottom the latest (the release no longer skips the bar's page step).

Negative control: the add-on of F5final16 (6434e7ca097) fails the C-region checks of every overlay, the @ list's press
(Changes opens) and wheel, and the notice's press. Run: run_native_suites.py --gui --include
test_blender_chat_overlays_gui (report chat-overlays.json).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy

import qa_boot  # noqa: E402
import qa_input  # noqa: E402
import qa_look  # noqa: E402
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

assert '--enable-event-simulate' in sys.argv and not bpy.app.background
product_env.clear('DISABLE_DEFAULT_CHAT')   # The default Director startup, with its chat.
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-chat-overlays-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "chat-overlays.json"
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": [],
         "fixture": "Transcript rows, the @ list, a blocked click and a reveal shield set directly; simulated window "
                    "input; no provider, account or network"}
started = time.monotonic()
clicks, regions, native = [], {}, {}
TOOL = "Fixture Modal Tool"


def window():
    return bpy.context.window_manager.windows[0]


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def controller():
    from angelo_agent import ui
    return ui.get_controller()


def hits(action):
    return [rect for rect, a, _v in view().get("hits", []) if a == action]


def redraw():
    area, region = chat()
    with bpy.context.temp_override(window=window(), area=area, region=region):
        area.tag_redraw()
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def inside(rect, x, y):
    return rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]


def meet(a, b):
    """The overlap of two rects, or None."""
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return (x0, y0, x1 - x0, y1 - y0) if x1 - x0 > 1 and y1 - y0 > 1 else None


def middle(rect):
    return rect[0] + rect[2] / 2, rect[1] + rect[3] / 2


def window_xy(x, y):
    from angelo_agent import chat_view
    return qa_input.chat_point(chat()[1], (x - 0.5, y - 0.5, 1, 1), scale=chat_view.ui_scale())


def press(x, y):
    """A person's press and release at canvas point (x, y): a move to it, then the click, through the window."""
    qa_input.press(window(), *window_xy(x, y))


def beneath(cover, own=()):
    """What lies under ``cover`` but is not one of its own hits: every hit of the chat's (the pointer's, the
    keyboard's), every consent region the last draw handed C, and every native rectangle C was given (window pixels,
    half-open) that takes any pixel the cover paints, at the chat's scale."""
    import math
    import qa_hit
    from angelo_agent.canvas_controls import INERT
    from angelo_agent.canvas_focus import controls   # What canvas_regions registers of the hits it is given.
    from angelo_agent import chat_view
    under = [(a, [round(v, 1) for v in r]) for r, a, _v in view().get("hits", [])
             if a != INERT and a not in own and meet(r, cover)]
    consented = [(a, [round(v, 1) for v in r]) for r, a, _v in controls(regions.get("chat", ()))
                 if a not in own and meet(r, cover)]
    cx, cy, cw, ch = qa_hit.rect(qa_hit.LAYOUT, chat()[1], cover, scale=chat_view.ui_scale())
    px = (math.floor(cx), math.ceil(cx + cw), math.floor(cy), math.ceil(cy + ch))
    for x, y, w, h, name, _digest, _shielded in native.get("chat", ()):
        if name.removeprefix("canvas.") not in own and x < px[1] and px[0] < x + w and y < px[3] and px[2] < y + h:
            consented.append((name, "native", (x, y, w, h), px))
    return under[:6], consented[:6]


def canvas_controls_hit_at(hits, x, y):
    from angelo_agent.canvas_controls import hit_at
    return hit_at(hits, x, y)


def registered():
    """The last frame handed C its controls, and C's native batch is that frame's (only its controls, a strip under a
    whole pixel dropped; none empty): the overlap checks are not vacuous."""
    from angelo_agent.canvas_focus import controls
    names = {"canvas." + action for _r, action, _v in controls(regions.get("chat", ()))}
    batch = native.get("chat", ())
    return bool(batch) and {name for *_box, name, _d, _s in batch} <= names and all(
        box[2] > 0 and box[3] > 0 for box in batch)


def check(name, value, detail=None):
    key = "%s_%s" % (state["look"], name)
    state["checks"][key] = bool(value)
    if detail is not None:
        state["details"][key] = detail


def install_recorders():
    from angelo_agent import chat_view, grant_guard
    original_clicked, original_regions = chat_view._clicked, grant_guard.canvas_regions

    def clicked(controller_, action, value):
        clicks.append(action)
        if action != "mention_pick":   # Recorded, never run: the checks are that nothing beneath was pressed.
            return None
        return original_clicked(controller_, action, value)

    def recording_regions(window_, region, surface, hits_, *args, **kwargs):
        if str(surface).startswith("chat:"):
            regions["chat"] = list(hits_)
        return original_regions(window_, region, surface, hits_, *args, **kwargs)

    chat_view._clicked = clicked
    grant_guard.canvas_regions = recording_regions
    real_authority = grant_guard._authority

    class Guard:   # C's guard as the chat hands it its rectangles: recorded, then passed on unchanged.
        def __init__(self, real):
            self._real = real

        def __getattr__(self, name):
            return getattr(self._real, name)

        def consent_regions(self, window_, surface, boxes, region_):
            if str(surface).startswith("chat:"):
                native["chat"] = list(boxes)
            return self._real.consent_regions(window_, surface, boxes, region_)

    class Authority:
        def __init__(self, real):
            self._real, self.GUARD = real, Guard(real.GUARD)

        def __getattr__(self, name):
            return getattr(self._real, name)

    grant_guard._authority = lambda: Authority(real_authority())


def rows():
    replies = [{"role": "assistant", "text": "Step %d: the key light moves a little to the left of the hero." % i}
               for i in range(40)]
    code = {"role": "assistant", "text": "Here:\n\n```python\nlight = bpy.data.lights.new('Key', type='AREA')\n```"}
    return ([{"role": "user", "text": "Light the scene"}] + replies + [code]   # Its Copy: a control in view.
            + [{"role": "activity", "name": "angelo_set_transform", "status": "done", "text": "",
                "arguments": {}, "result": {"changes": {"modified": [{"name": "Cube"}, {"name": "Light"}]}}}])


def scroll_now():
    from angelo_agent import chat_view
    return view().get("history_scroll"), sorted((str(key), value) for key, value in chat_view._scroll.items())


def mention_list():
    """Rows enough that the list stands over the Changes pill (it rises from the composer's top, the pill sits on
    it)."""
    view()["mention"] = {"start": 0, "query": "", "cursor": 0,
                         "rows": [("OBJECT", "Cube", "qa-cube"), ("OBJECT", "Light", "qa-light"),
                                  ("OBJECT", "Camera", "qa-camera")]}
    redraw()
    from angelo_agent import composer_mention_ui as m
    picks = [(r, v) for r, a, v in view().get("hits", []) if a == m.ACTION]
    if not picks:
        return None, []
    bottom = min(r[1] for r, _v in picks) - 4   # composer_mention_ui.draw: rows start 4 above the list's bottom.
    width = picks[0][0][2] + 8
    return (16, bottom, width, m.ROW * len(picks) + 8), picks


def steps():
    from angelo_agent import chat_start_states, chat_view, ui_kit_status
    # @ list over Changes -------------------------------------------------------------------------------------------
    view().pop("blocked", None)
    redraw()
    kept = dict(chat_view._scroll), view().get("history_scroll")   # At the bottom: put back after the wheel checks.
    pill = (hits("changes") or [None])[0]
    assert pill, "No Changes pill: the fixture's change row did not draw"
    cover, picks = mention_list()
    assert cover, "The @ list did not draw"
    over = meet(cover, pill)
    assert over, "The @ list does not stand over the Changes pill here: no test (%r, %r)" % (cover, pill)
    under, consented = beneath(cover, own=("mention_pick",))
    check("mention_list_no_hit_under_it", not under, under)
    check("mention_list_no_consent_region_under_it", registered() and not consented, consented)
    capture("chat-overlays-%s-mention.png" % state["look"])
    x, y = middle(over)
    target = next(((r, v) for r, v in picks if inside(r, x, y)), None)
    state["details"]["%s_mention_target" % state["look"]] = (x, y, target)
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=window_xy(x, y)[0], y=window_xy(x, y)[1])
    yield .4
    row = ("mention_pick", target and target[1])
    check("mention_list_pointer_hovers_no_pill_or_row", view().get("hover") in (None, row)
          and not view().get("hover_message"), {"hover": view().get("hover"), "message": view().get("hover_message")})
    before = scroll_now()
    sx, sy = window_xy(x, y)
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type='WHEELUPMOUSE', value=value, x=sx, y=sy)
    yield .4
    redraw()
    check("mention_list_wheel_scrolls_nothing", scroll_now() == before, {"before": before, "after": scroll_now()})
    clicks.clear()
    press(x, y)
    yield 1.0
    check("mention_list_press_never_opens_changes", "changes" not in clicks and not view().get("popover"),
          {"clicks": clicks[:], "popover": (view().get("popover") or {}).get("kind")})
    check("mention_list_press_picks_its_row", "mention_pick" in clicks, clicks[:])
    view().pop("popover", None)
    # A right and a middle press on it reach nothing beneath (after the left press: whatever they open beneath on a
    # build without covers must not hide the left press's result).
    mention_list()
    before = scroll_now()
    clicks.clear()
    for kind, value in (('RIGHTMOUSE', 'PRESS'), ('RIGHTMOUSE', 'RELEASE'), ('MIDDLEMOUSE', 'PRESS'),
                        ('MIDDLEMOUSE', 'RELEASE')):   # A double-click can't be simulated: test_native_chat_covers.
        window().event_simulate(type=kind, value=value, x=sx, y=sy)
    yield .4
    check("mention_list_right_and_middle_press_reach_nothing", not clicks and not view().get("popover")
          and view().get("mention") and scroll_now() == before, {"clicks": clicks[:]})
    for value in ('PRESS', 'RELEASE'):   # Close whatever a build without covers opened beneath.
        window().event_simulate(type='ESC', value=value, x=sx, y=sy)
    yield .3
    view().pop("mention", None)
    # Tab with the list open picks its row (the list has first refusal on its keys), never a canvas control.
    draft = chat()[0].spaces.active.history[-1]
    draft.body, draft.current_character = "", 0
    redraw()
    qa_input.press(window(), *qa_input.chat_point(chat()[1], view()["composer"], scale=chat_view.ui_scale()))
    yield 1.0
    mention_list()
    focus_before = view().get("focus")
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type='TAB', value=value, x=sx, y=sy)
    yield .4
    check("mention_list_tab_picks_its_row", draft.body.startswith("@Cube") and not view().get("mention")
          and view().get("focus") in (None, focus_before), {"draft": draft.body, "focus": view().get("focus")})
    draft.body, draft.current_character = "", 0
    view().pop("mention", None)
    redraw()
    # The wheel on the transcript itself does scroll (so the list's check above is not vacuous).
    message = view().get("message_viewport")
    before = scroll_now()
    tx, ty = window_xy(message[0] + message[2] / 2, message[1] + message[3] * 0.75)
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type='WHEELUPMOUSE', value=value, x=tx, y=ty)
    yield .4
    redraw()
    check("transcript_wheel_scrolls_beside_it", scroll_now() != before, {"before": before, "after": scroll_now()})
    chat_view._scroll.clear()
    chat_view._scroll.update(kept[0])   # Back where it was, at the bottom.
    view()["history_scroll"] = kept[1]
    redraw()
    yield .3
    # Blocked-tool notice over the pills ---------------------------------------------------------------------------
    pill = (hits("changes") or [None])[0]   # Where it is drawn without the notice (under it, it is no hit at all).
    drawn = {}
    draw_blocked = chat_start_states.draw_blocked

    def recording(view_, state_, width, bottom):
        drawn["at"] = (width, bottom)
        return draw_blocked(view_, state_, width, bottom)
    chat_start_states.draw_blocked = recording
    try:
        view()["blocked"] = ((TOOL,), time.monotonic())
        redraw()
    finally:
        chat_start_states.draw_blocked = draw_blocked
    width, bottom = drawn["at"]
    inner = max(120, width - 32)
    card = chat_start_states.blocked_card([bpy.app.translations.pgettext_iface(TOOL, "Operator")])
    height, _ = ui_kit_status.notice(chat_view, 16, 0, inner, 1.0, None, False, **card)
    notice = (16, bottom, inner, height)
    over = pill and meet(notice, pill)
    assert over, "The notice does not lie over the Changes pill here: no test (%r, %r)" % (notice, pill)
    under, consented = beneath(notice)
    check("blocked_notice_no_hit_under_it", not under, under)
    check("blocked_notice_no_consent_region_under_it", registered() and not consented, consented)
    capture("chat-overlays-%s-blocked.png" % state["look"])
    clicks.clear()
    # The tool has ended and this press is the first event the chat takes: it ends the notice and is read against
    # this frame's hits (a move first would end the notice before the press: no press on it at all).
    nx, ny = window_xy(*middle(over))
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type='LEFTMOUSE', value=value, x=nx, y=ny)
    yield 1.0
    check("blocked_notice_press_opens_nothing_beneath", "changes" not in clicks and not view().get("popover"),
          {"clicks": clicks[:], "popover": (view().get("popover") or {}).get("kind")})
    view().pop("popover", None)
    redraw()
    # A reveal shield over a transcript control ---------------------------------------------------------------------
    from angelo_agent.canvas_focus import controls
    message = view().get("message_viewport")
    shown_controls = [(r, a, v) for r, a, v in controls(view().get("hits", [])) if inside(message, *middle(r))]
    assert shown_controls, "No control in the transcript's view: no test"
    target, target_action, target_value = shown_controls[-1]   # Tracked exactly through the shield's lapse.
    state["details"]["%s_shield_target" % state["look"]] = target_action
    shield = (target[0] - 20, target[1] - 20, target[2] + 40, target[3] + 40)
    view()["approval_shield"] = (shield, time.monotonic() + 30)
    redraw()
    first = canvas_controls_hit_at(view().get("hits", []), *middle(target))   # As before covers: the shield's inert
    kept_in_c = any(a == target_action for _r, a, _v in controls(regions.get("chat", ())))   # hit first; C keeps it.
    check("reveal_shield_takes_the_press_first_as_before", first is not None and first[1] == "inert" and kept_in_c,
          {"first": first and first[1], "in_c": kept_in_c})
    manager = bpy.context.window_manager
    manager.clipboard = "chat overlays sentinel"
    clicks.clear()
    press(*middle(target))
    yield 1.0
    check("reveal_shield_press_runs_nothing_beneath", target_action not in clicks
          and manager.clipboard == "chat overlays sentinel", {"clicks": clicks[:], "target": target_action})
    view()["approval_shield"] = (shield, time.monotonic() + 1.0)
    redraw()
    yield 2.0   # No event at all: the chat's own redraw at the lapse brings it back.
    back = (target, target_action, target_value) in view().get("hits", [])
    in_c = any(name == "canvas." + target_action for *_box, name, _d, _s in native.get("chat", ()))
    check("reveal_shield_lapse_brings_its_control_back", back and in_c, view().get("hits", [])[:4])
    view().pop("approval_shield", None)


def paged_history():
    """A chat longer than one loaded page (chat_history.PAGE_SIZE): the transcript bar's thumb dragged to the top by a
    person loads the conversation's first page, and dragged to the bottom then, the latest (2.2.0: the release ended
    the drag before the bar's own page step, composer_input.end_drag; 6434e7ca097 loads neither)."""
    from angelo_agent import chat_history, chat_view
    c = controller()
    long_chat = [{"role": "user", "text": "Light the scene"}] + [
        {"role": "assistant", "text": "Row %d: the key light moves a little to the left of the hero." % i}
        for i in range(chat_history.PAGE_SIZE * 2 + 40)]
    c.state["messages"][:] = long_chat
    c.version += 1
    redraw()
    yield .5
    redraw()
    for end, name in (("top", "thumb_to_the_top_loads_the_first_page"),
                      ("bottom", "thumb_to_the_bottom_loads_the_latest_page")):
        before = view().get("history_range")
        message = view().get("message_viewport")   # The bar shows while the transcript scrolls: wake it, then wait.
        wx, wy = window_xy(message[0] + message[2] / 2, message[1] + message[3] / 2)
        for value in ('PRESS', 'RELEASE'):
            window().event_simulate(type='WHEELUPMOUSE' if end == "top" else 'WHEELDOWNMOUSE', value=value, x=wx, y=wy)
        for _ in range(30):
            redraw()
            if view().get("scrollbar"):
                break
            yield .1
        assert view().get("scrollbar"), "The transcript's bar never showed: no test"
        before = view().get("history_range")
        track, thumb = view()["scrollbar"]
        x, y = qa_input.chat_point(chat()[1], thumb, scale=chat_view.ui_scale())
        tx, ty = qa_input.chat_point(chat()[1], track, scale=chat_view.ui_scale())
        reach = ty + track[3] * chat_view.ui_scale() if end == "top" else ty - track[3] * chat_view.ui_scale()
        qa_input.send(window(), qa_input.drag_path((x, y), (x, reach), chat_view.ui_scale()))
        yield .6
        redraw()
        yield .3
        redraw()
        after = view().get("history_range")
        loaded = after[0] == 0 if end == "top" else after[1] == len(long_chat)
        check(name, before and loaded and after != before, {"before": before, "after": after})
    c.state["messages"][:] = rows()   # The overlays' fixture again.
    c.version += 1
    redraw()
    yield .5


def looks():
    """Left to right, at a fractional interface scale (C's whole pixels against a cover's edge), then Arabic right to
    left when this build has it."""
    yield "ltr", None
    yield "scale70", "scale:0.7"
    languages = {item.identifier for item in bpy.context.preferences.view.bl_rna.properties["language"].enum_items}
    if bpy.app.build_options.international and "ar_EG" in languages:
        yield "rtl", "ar_EG"
    else:
        state["details"]["rtl"] = "skipped: this build has no Arabic"


def run():
    from angelo_agent import console, ui_text
    while not any(console.is_chat(a) for a in window().screen.areas):
        assert time.monotonic() - started < 60, "No chat after 60 s"
        yield .3
    install_recorders()
    from angelo_agent import chat_view
    # A chat 600 points wide (common beside a 3D view): the pill, centred, then always lies under the @ list's right
    # part, whatever the language's label length.
    yield from qa_input.resize_area(window(), chat()[0], int(600 * chat_view.ui_scale()))
    yield .5
    c = controller()
    c.state["messages"][:] = rows()
    c.version += 1
    redraw()
    yield .5
    starting = qa_look.current()
    try:
        for look, language in looks():
            state["look"] = look
            if language and language.startswith("scale:"):
                qa_look.apply(scale=float(language[6:]))
            elif language:
                qa_look.apply(language="en_US", scale=1.0)
                qa_look.apply(language=language)
                assert ui_text.is_rtl(), "Arabic did not turn the chat right to left"
            if language:
                redraw()
                yield .5
                yield from qa_input.resize_area(window(), chat()[0], int(600 * chat_view.ui_scale()))
                yield .5
            yield from steps()
            yield from paged_history()
    finally:
        qa_look.restore(starting)


_run = run()


def finish(error=None):
    if error:
        state.update(phase="failed", error=str(error), traceback=traceback.format_exc())
        print(state["traceback"], flush=True)
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CHAT_OVERLAYS", json.dumps({"success": state["success"], "checks": state["checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        return next(_run)
    except StopIteration:
        finish()
    except Exception as error:   # noqa: BLE001 - reported, the suite fails.
        finish(error)
    return None


# Angelo's start-up first (qa_boot.gated), and never ahead of a press (qa_input.after_clicks).
bpy.app.timers.register(qa_boot.gated(qa_input.after_clicks(tick)), first_interval=1)
