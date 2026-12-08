# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A reply that is only a tool call written as text gets a card for the person in the chat, in Director.

Default Director startup, the default chat, no provider. The chat gets a request and a reply that is only a tool call
written as JSON (a made-up tool name), as a small model on a person's own server writes one, and the turn's end runs
(``turn_end.end_turn_calls``, as the controller calls it), which adds the card (``tool_text_notice``):

* before the turn's end, no such card;
* after it, one amber card under the reply, person-only and kept from every model (``row_audience``); a second
  turn end adds no second card;
* the card is drawn in English, in Arabic (right to left, translated) and in a narrow chat (every hit rect inside the
  region); a screenshot of each.

Run through ``run_native_suites.py --gui --include test_blender_tool_text_notice_gui``; check
``tool-text-notice-gui.json`` for ``success`` and ``phase == "complete"``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-tool-text-notice-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_input  # noqa: E402
import qa_look  # noqa: E402  (the one way a suite changes the language or scale)
START = qa_look.current()   # The run's own look (its variant's language and scale), put back after each change.
from angelo_agent import product_env  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default Director startup, as people get it.
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "tool-text-notice-gui.json"
WRITTEN = '```json\n{"name": "fixture_make_widget", "parameters": {"size": "2", "name": "Widget"}}\n```'
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, started = state["checks"], time.monotonic()


def check(name, ok, detail=None):
    checks[name] = bool(ok)
    if detail is not None:
        state["details"][name] = detail


def save():
    REPORT.write_text(json.dumps(state, indent=2, default=str))


def window():
    return bpy.context.window_manager.windows[0]


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view_state():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def controller():
    from angelo_agent import ui
    return ui.get_controller()


def cards():
    from angelo_agent import tool_text_notice
    c = controller()
    with c.lock:
        return [dict(m) for m in c.state["messages"] if m.get("person_only") is True
                and (m.get("i18n") or [None])[0] == tool_text_notice.WROTE_CALL]


def capture(name):
    chat()[0].tag_redraw()
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(OUT / name))
    state["screenshots"].append(name)


def finish(error=None):
    if error is not None:
        state["error"] = "".join(traceback.format_exception(error))
        try:
            capture("failure.png")
        except Exception as failure:   # noqa: BLE001 - a diagnosis never hides the error
            state["diagnosis_error"] = repr(failure)
    else:
        state["phase"] = "complete"
        state["success"] = bool(checks) and all(checks.values())
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    qa_look.restore(START)
    save()
    print("ANGELO_TOOL_TEXT_NOTICE_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(condition, limit=30):
    if condition():
        state.pop("waiting", None)
        return True
    state.setdefault("waiting", time.monotonic())
    assert time.monotonic() - state["waiting"] < limit, "Timed out waiting in " + state["phase"]
    return False


def go(phase, delay=.3):
    state["phase"] = phase
    save()
    return delay


def tick():
    try:
        assert time.monotonic() - started < 180, "Tool text notice fixture timed out in " + state["phase"]
        from angelo_agent import director, row_audience, turn_end, ui_text
        phase = state["phase"]
        if phase == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            if not wait(lambda: controller() is not None and controller().state.get("id")):
                return .2
            c = controller()
            with c.lock:
                c.state["messages"] += [{"role": "user", "text": "Make a widget 2 m wide."},
                                        {"role": "assistant", "text": WRITTEN}]
            check("no_card_before_the_turns_end", not cards())
            turn_end.end_turn_calls(c)
            turn_end.end_turn_calls(c)   # A second end (a restore, a reconnect) adds no second card.
            chat()[0].tag_redraw()
            return go("card")
        if phase == "card":
            if not wait(lambda: cards()):
                return .2
            found = cards()
            messages = controller().state["messages"]
            check("one_card_under_the_reply", len(found) == 1 and messages[-1].get("i18n", [None])[0]
                  == found[0]["i18n"][0] and messages[-2].get("text") == WRITTEN, len(found))
            check("the_card_is_kept_from_every_model", all(row_audience.model_hidden(m) for m in found))
            capture("tool-text-1.png")   # The run's language.
            if not bpy.app.build_options.international:
                state["arabic"] = "WITH_INTERNATIONAL is off: Arabic not checked"
                return go("narrow_drag")
            qa_look.apply(language='ar_EG')
            return go("arabic", .8)
        if phase == "arabic":
            card = cards()[0]
            shown = ui_text.display_notice(card)
            check("arabic_is_right_to_left", ui_text.is_rtl())
            check("the_card_is_translated", shown != card.get("text"), shown)
            capture("tool-text-2-arabic.png")
            qa_look.restore(START)
            return go("narrow_drag")
        if phase == "narrow_drag":
            area, _ = chat()
            edge, middle = area.x - 1, area.y + area.height // 2
            target = area.x + area.width - 320
            qa_input.send(window(), qa_input.drag_path((edge, middle), (target, middle),
                                                       bpy.context.preferences.system.ui_scale))
            return go("narrow", .6)
        if phase == "narrow":
            area, region = chat()
            if not wait(lambda: view_state().get("hit_region") == (region.width, region.height)):
                return .2
            state["details"]["narrow_width"] = area.width
            check("the_card_fits_a_narrow_chat", area.width <= 360 and all(
                rect[0] >= 0 and rect[0] + rect[2] <= region.width + 1 for rect, _, _ in view_state().get("hits", [])),
                area.width)
            capture("tool-text-3-narrow.png")
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5, persistent=True)
