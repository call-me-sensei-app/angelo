# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The empty chat's welcome fits between the composer and the header in the real app, at every window size
(``chat_welcome.draw_empty``; uiux CW-5: at 1024 x 700 the heading and subtitle drew over the token row).

Default Director startup, the default chat, a stand-in ``claude`` CLI signed in on this computer
(``fake_provider_cli``, one model), no account, browser, network or inference. Three start states, each in English,
German, Japanese and Arabic (the interface's own catalogues), each checked and captured:

* the connect welcome (no connection yet);
* the choose-model card (a connection added outside the chat, as the AI Providers page adds one: the chat is unbound);
* the connected examples with the header's token row (the card's action adopts the connection; its one model is
  chosen);
* the conversations list opened from the chat (one chat listed), every hit of it inside the chat.

In each, the welcome's top (``welcome_fit``) is under the header, every hit of it is inside its room (composer top to
header), and what gave way is recorded. The manifest runs it in the default window and in 1024 x 700 and 1024 x 600
ones. Run through ``run_native_suites.py --gui --include test_blender_chat_welcome_fit_gui``; check
``chat-welcome-fit.json`` for ``success`` and ``phase == "complete"``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-chat-welcome-fit-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_input  # noqa: E402
from angelo_agent import product_env  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default Director startup, as people get it.
FAKE = OUT / "fake-cli"
FAKE.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_FAKE_CLI_STATE=str(FAKE), ANGELO_FAKE_CLI_LOGIN_SECONDS="1")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
for tool in ("claude", "codex"):
    fake_provider_cli.sign_in(os.environ["HOME"], tool)
EFFORTS = [{"reasoningEffort": "low"}, {"reasoningEffort": "medium"}]
(FAKE / "models.json").write_text(json.dumps({"models": [
    {"model": "gpt-solo", "displayName": "Solo", "supportedReasoningEfforts": EFFORTS, "inputModalities": ["text"]}]}))
bpy.context.preferences.view.show_splash = False
SCALE = float(os.environ.get("ANGELO_WELCOME_FIT_SCALE") or 1.0)   # The variant's Resolution Scale.
import qa_look  # noqa: E402  The one way a suite changes the look; the run's own is put back at its end.
START_LOOK = qa_look.apply(language="en_US", scale=SCALE)   # Its first pass is English, at the variant's scale.
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "chat-welcome-fit.json"
LANGUAGES = (("en", "en_US"), ("de", "de_DE"), ("ja", "ja_JP"), ("ar", "ar_EG"))
DIRECT_CONNECT = {("welcome_connect", "codex_subscription"), ("welcome_connect", "claude_subscription")}
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": [], "index": 0}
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


def view():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def observe_welcome_scale():
    from angelo_agent import chat_view, chat_welcome

    draw_empty = chat_welcome.draw_empty

    def draw(canvas, *args, **kwargs):
        draw_empty(canvas, *args, **kwargs)
        if fit := canvas.get("welcome_fit"):
            fit["draw_scale"] = chat_view._scale

    chat_welcome.draw_empty = draw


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
    qa_look.restore(START_LOOK)   # The look the run started in, never a fixed English.
    save()
    print("ANGELO_CHAT_WELCOME_FIT", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(condition, limit=40):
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


def actions():
    return [(action, value) for _rect, action, value in view().get("hits", [])]


def checked(start_state):
    """The welcome of ``start_state`` in each language: under the header, its hits in its room; a screenshot each."""
    index = state["index"]
    name, code = LANGUAGES[index]
    fit, room = view().get("welcome_fit") or {}, view().get("welcome_viewport")
    key = "%s_%s" % (start_state, name)
    state["details"][key] = dict(fit, room=room)
    check(key + "_drawn", bool(fit) and room is not None, fit)
    if fit and room:
        # The heading as drawn, measured by its font (the review of a0c5bef5904, NIT-1: not the code's own estimate).
        import blf
        from angelo_agent import canvas_rtl, chat_view
        scale, first = fit["draw_scale"], (fit.get("heading") or [""])[0]
        check(key + "_records_draw_scale", scale > 0 and abs(room[2] * scale - chat()[1].width) < 0.5, scale)
        blf.size(chat_view._font, fit["heading_size"] * scale)
        top = fit["baseline"] + blf.dimensions(chat_view._font, canvas_rtl.visual(first))[1] / scale
        state["details"][key]["measured_top"] = top
        check(key + "_top_under_the_header", bool(first) and top <= fit["ceiling"], dict(fit, measured_top=top))
        outside = [(rect, action) for rect, action, _value in view().get("hits", [])
                   if (action.startswith("welcome_") or action in ("url", "settings"))
                   and not (rect[1] >= room[1] - 0.5 and rect[1] + rect[3] <= room[1] + room[3] + 0.5)]
        check(key + "_hits_inside_its_room", not outside, outside)
        # W-S1: the heading starts in its room wherever the room holds a heading's line. Not connected, the composer
        # gives way to its toolbar so it always does; connected in a chat the composer fills (1024 x 700 at 3 and 4),
        # there is no room, and the composer (its model control: the model card's action) is what the chat offers.
        holds = room[3] >= 24 or start_state == "connect_welcome"
        check(key + "_its_heading_starts_in_its_room", not holds or fit.get("start", 0) >= room[1] - 0.5, fit)
        stops = view().get("hits", []) + (view().get("focus_only") or [])   # In the room, or a Tab away (W-S1).
        if start_state == "connect_welcome":
            check(key + "_direct_connect_is_reachable", any(
                (action, value) in DIRECT_CONNECT for _rect, action, value in stops), stops)
        if holds:
            check(key + "_a_control_is_shown_or_a_tab_away", any(
                action.startswith("welcome_") or action not in ("url", "settings", "attach", "send", "voice", "model",
                                                               "approval", "stop")
                for _rect, action, _value in stops), fit)
        else:   # W-S3: no room for any of it: Tab never lands on a control it cannot show; the composer's stay.
            check(key + "_tab_never_lands_on_a_control_it_cannot_show", all(
                rect[3] <= room[3] + 0.5 for rect, _action, _value in view().get("focus_only") or ()), fit)
            check(key + "_the_composer_stays_reachable", any(
                action in ("model", "attach") for _rect, action, _value in view().get("hits", [])), fit)
    capture("welcome-%s-%s.png" % (start_state.replace("_", "-"), name))
    if not bpy.app.build_options.international:
        state["languages"] = "WITH_INTERNATIONAL is off: English only"
        return True
    state["index"] = index + 1
    if state["index"] < len(LANGUAGES):
        qa_look.apply(language=LANGUAGES[state["index"]][1])
        return False
    state["index"] = 0
    qa_look.apply(language=LANGUAGES[0][1])   # The next pass begins in English again.
    return True


def listed():
    """The conversations list in each language: every hit inside the chat; a screenshot each."""
    index = state["index"]
    name, _code = LANGUAGES[index]
    from angelo_agent import chat_view
    _area, region = chat()
    width, height = region.width / chat_view.ui_scale(), region.height / chat_view.ui_scale()   # Layout units.
    hits = view().get("popup_hits") or []
    outside = [(rect, action) for rect, action, _value in hits
               if rect[0] < -0.5 or rect[1] < -0.5 or rect[0] + rect[2] > width + 0.5 or rect[1] + rect[3] > height + 0.5]
    check("conversations_%s_drawn" % name, bool(hits))
    check("conversations_%s_hits_inside_the_chat" % name, not outside, outside)
    capture("conversations-list-%s.png" % name)
    if not bpy.app.build_options.international:
        return True
    state["index"] = index + 1
    if state["index"] < len(LANGUAGES):
        qa_look.apply(language=LANGUAGES[state["index"]][1])
        return False
    state["index"] = 0
    qa_look.apply(language=LANGUAGES[0][1])   # The next pass begins in English again.
    return True


def tab_through():
    """Real Tab presses over the chat until focus is on a control that was below the welcome's room (a Tab stop the
    pointer can't reach, ``focus_only``); then that control is drawn wholly inside the room. True when done."""
    v = view()
    _area, region = chat()
    x, y = int(region.x + region.width / 2), int(region.y + region.height / 2)   # Over the chat: its keys.
    if not v.get("welcome_overflow"):
        check("tab_reaches_controls_below_the_room", True, "the welcome fits this window: nothing below its room")
        return True
    if "tab_target" not in state:
        out = v.get("focus_only") or []
        check("a_control_below_the_room_is_a_tab_stop", bool(out), v.get("welcome_fit"))
        if not out:
            return True
        target = out[-1]
        if SCALE >= 4:
            target = next((hit for hit in out + v["hits"] if hit[1:] in DIRECT_CONNECT), None)
            check("tab_targets_a_direct_connect_action", target is not None, out)
            if target is None:
                return True
        state["tab_target"], state["tabs"] = list(target[1:]), 0
    target = tuple(state["tab_target"])
    if tuple(v.get("focus") or ()) == target:
        rect = next((r for r, action, value in v.get("hits", []) if (action, value) == target), None)
        room = v.get("welcome_viewport")
        check("tab_scrolls_a_control_below_the_room_into_it", rect is not None and room is not None
              and rect[1] >= room[1] - 0.5 and rect[1] + rect[3] <= room[1] + room[3] + 0.5, [rect, room])
        capture("welcome-tab-revealed.png")
        for value in ('PRESS', 'RELEASE'):   # Escape: the keyboard back to the text field for the next states.
            window().event_simulate(type='ESC', value=value, x=x, y=y)
        return True
    if state["tabs"] >= 30:
        check("tab_scrolls_a_control_below_the_room_into_it", False, "focus never reached it in 30 presses")
        return True
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type='TAB', value=value, x=x, y=y)
    state["tabs"] += 1
    return False


def tick():
    try:
        assert time.monotonic() - started < 300, "Welcome fixture timed out in " + state["phase"]
        from angelo_agent import director, ui
        phase = state["phase"]
        if phase == "boot":
            if not state.get("observing_scale"):
                observe_welcome_scale()
                state["observing_scale"] = True
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            chat()[0].tag_redraw()
            if not wait(lambda: ui.get_controller() is not None and "draw_scale" in view().get("welcome_fit", {})):
                return .2
            area, region = chat()
            state["details"]["chat"] = {"scale": bpy.context.preferences.view.ui_scale,
                                        "window": (window().width, window().height),
                                        "chat": (area.width, area.height), "region": (region.width, region.height)}
            return go("connect", .5)
        if phase == "connect":
            if not wait(lambda: not ui.connection_available() and view().get("drawn_options")):
                return .2
            return go("tab" if checked("connect_welcome") else "connect", .8)
        if phase == "tab":   # Review W-M1: Tab reaches a control scrolled below the room and scrolls it in.
            return go("connected", .5) if tab_through() else .3
        if phase == "connected":
            if "record" not in state:
                from angelo_agent.provider_registry import CODING
                mode = ui.get_controller().state["provider"]
                provider = "ANTHROPIC" if mode.startswith("claude") else "OPENAI"
                state["record"] = ui.connections().add(provider, "SUBSCRIPTION", reuse_native=True,
                                                       group=CODING)["id"]
            if not wait(lambda: ui.connection_available() and view().get("drawn_model_card")):
                return .2
            if not checked("choose_model_card"):
                return go("connected", .8)
            # The card's action, as its button runs it (test_blender_chat_start_states clicks that button): the
            # chat adopts the connection and loads its one model. This suite is about where the welcome lies.
            from angelo_agent import chat_welcome
            check("choose_a_model_adopts_the_connection", chat_welcome.open_models(ui, ui.get_controller()))
            return go("examples", .8)
        if phase == "examples":
            controller = ui.get_controller()
            if view().get("drawn_model_card") and controller.models and not controller.state.get("options", {}).get(
                    "model"):
                controller.set_options(model=controller.models[0]["id"])   # The person picks the one model listed.
            if not wait(lambda: not view().get("drawn_model_card") and view().get("welcome_fit", {}).get("blocks")):
                return .2
            view().pop("popover", None)   # The model list the card opened.
            return go("conversations" if checked("connected_examples") else "examples", .8)
        if phase == "conversations":
            from angelo_agent import conversations_popover
            if (view().get("popover") or {}).get("kind") != "conversations":
                with bpy.context.temp_override(window=window()):
                    check("conversations_list_opens", conversations_popover.open_popover(bpy.context))
                return .8
            return go("done" if listed() else "conversations", .8)
        if phase == "done":
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5, persistent=True)
