# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Return on a control the person Tabbed to grants the first time once that control has been on screen; on one that
has only just appeared it lands on nothing and says to press again (doc/angelo/grant_operators.rst, "The keyboard";
grant_hints.KEY_HINT).

2.2.0 (defects-210's Tab reach GUI proof): C ran the keyboard's shield from the Tab, so Tab, then Return on a plan
card's Go long on screen reached angelo.plan_go too soon and said "Only your own click in Angelo can do this"; the
person pressed again. The real flow in the running app (Director Mode, a ChatGPT connection over the stand-in
``codex`` app-server, the real controller and chat canvas; no account, network or inference), only keys:

* **Long shown**: a short plan's card has been on screen for twice the shield; Tab from the message box to approach
  1's Go with this, then Return at once (well inside a second of the Tab): ONE Return ends planning, no hint, no
  error (``long_shown_one_return``; ``first-key-long-focused.png``).
* **Just shown**: planning again, a new card; Tab to its Go and Return within the shield of the card appearing: the
  key lands on nothing (still planning), the key's hint shows on the control (``first-key-just-shown-hint.png``) and
  no error is reported; Return once the card has been on screen for the shield ends planning
  (``just_shown_hint``, ``just_shown_then_one_return``). ``just_shown_exercised`` fails the run if the Return came
  too late to test this (a slow machine), never passes it silently.
* **Dropped focus** (Claude reviews of R1's first-key fix, SHOULD-1, and of 05bcc65efe9, S1): a third card long on
  screen, Tab to its Go, then C drops the focus while the chat still rings Go and Return comes before any redraw:
  as an agent's tool starts elsewhere (``GUARD.agent_changed``; ``dropped_focus_says_tab_reaches_it``,
  ``dropped_focus_no_refusal``; ``first-key-dropped-focus-hint.png``) and, held out, as the person leaves the window
  and comes back (``WINDOW_DEACTIVATE``; ``window_left_says_tab_reaches_it``, ``window_left_no_refusal``): nothing
  acts, never "Only your own click…", and the control says Tab reaches it. Then Tab to it and Return ends planning
  (``after_the_hint_tab_then_return_works``).

Variants: English, German, Arabic and a narrow window; the language through ``qa_look`` (restored at the end). Run
through ``run_native_suites.py --gui --include test_blender_first_key_gui``; check ``first-key.json``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-first-key-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
import qa_look  # noqa: E402
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
from angelo_agent.approval_wait import SHIELD_SECONDS  # noqa: E402
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

product_env.clear('DISABLE_DEFAULT_CHAT')  # The default Director startup and its chat.
fake_provider_cli.sign_in(os.environ["HOME"], "codex")
os.environ.update(ANGELO_FAKE_CLI_STATE=str(OUT / "fake-cli"), ANGELO_FAKE_CLI_LOGIN_SECONDS="0.5",
                  ANGELO_FAKE_CLI_CODEX_TURNS="ok")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "first-key.json"
LANGUAGE = os.environ.get("ANGELO_FIRST_KEY_LANGUAGE") or None   # A variant's "de_DE" or "ar_EG".
LOOK = qa_look.apply(language=LANGUAGE)


def short_plan(title):
    return {"action": "PROPOSE", "summary": "Two ways to add the shelf.",
            "approaches": [{"title": title, "steps": ["Add a cube", "Scale it into a board"], "risks": [],
                            "estimate": "about a minute"},
                           {"title": "An array of boards", "steps": ["Add one board", "Array it"], "risks": [],
                            "estimate": "about two minutes"}],
            "recommended": 1, "questions": []}


state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "tabs": 0, "language": LANGUAGE,
         "fixture": "Stand-in codex app-server, synthetic input; no browser, account, network or inference"}
started = time.monotonic()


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


def hits():
    return view_state().get("hits", [])


def actions():
    return [(action, value) for _, action, value in hits()]


def press(rect, action):
    import qa_input
    from angelo_agent import chat_view
    if action in qa_input.AIMED:   # A shielded grant (Go): aimed below it while its shield passes, then into it.
        return qa_input.window_click(window(), chat()[1], rect, action, scale=chat_view.ui_scale())
    x, y = qa_input.chat_point(chat()[1], rect)
    if action in qa_input.GRANT_ACTIONS:
        return qa_input.press(window(), x, y)
    for kind, event_value in (('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')):
        window().event_simulate(type=kind, value=event_value, x=x, y=y)


def click(action, value=None):
    rect = next(r for r, a, v in hits() if a == action and (value is None or v == value))
    press(rect, action)


def send(text):
    from angelo_agent import console
    area = chat()[0]
    import qa_input
    area.spaces.active.history[-1].body = text
    # A person clicks into the draft before Return: a Tab-focused control that went away keeps a key aimed at it.
    press(view_state()["composer"], "composer")   # Not a grant: pointer move, press and release, queued now.
    x, y = qa_input.chat_point(chat()[1], view_state()["composer"])
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type='RET', value=value, x=x, y=y)
    assert console.is_chat(area)


def wheel(kind, times):
    _area, region = chat()
    x, y = region.x + region.width // 2, region.y + region.height // 2
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    for _ in range(times):
        window().event_simulate(type=kind, value='PRESS', x=x, y=y)


def key(kind):
    _area, region = chat()
    x, y = region.x + region.width // 2, region.y + region.height // 2
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type=kind, value=value, x=x, y=y)


def idle():
    c = controller()
    return not c.busy and not (c._worker and c._worker.is_alive())


def planning():
    from angelo_agent import planning_controls
    return planning_controls.is_planning(controller())


def capture(name):
    chat()[0].tag_redraw()
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
    with bpy.context.temp_override(window=window(), area=chat()[0]):
        bpy.ops.screen.screenshot_area(filepath=str(OUT / name))
    region = chat()[1]
    inside = all(r[0] >= -1 and r[0] + r[2] <= region.width + 1 for r, _a, _v in hits())
    state["checks"]["hits_inside_" + name] = inside
    state["screenshots"].append(name)


def plan_turn(name, plan):
    fake_provider_cli.script_codex_call(name, "angelo_plan", plan, OUT / "fake-cli")
    fake_provider_cli.script_codex_turns(["call:" + name], OUT / "fake-cli")


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    qa_look.restore(LOOK)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_FIRST_KEY", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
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
    return delay


def go_hit(call_id):
    return next((h for h in hits() if h[1] == "plan_go" and tuple(h[2][:2]) == (call_id, 0)), None)


def key(kind):
    _area, region = chat()
    x, y = region.x + region.width // 2, region.y + region.height // 2
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type=kind, value=value, x=x, y=y)


def reveal():
    """Wheel steps up, toward a Go above the view; each scene's own bounded count (a Go never reached fails)."""
    key = "wheels_" + state["phase"]
    state[key] = state.get(key, 0) + 1
    assert state[key] < 200, "Go never came into view in " + state["phase"]
    wheel('WHEELUPMOUSE', 3)


def focused_go(call_id):
    focus = view_state().get("focus")
    return focus is not None and focus[0] == "plan_go" and tuple(focus[1][:2]) == (call_id, 0)


def hint_kind():
    from angelo_agent import grant_hints
    now = time.monotonic()
    texts = [grant_hints._texts.get(p) for p, (_r, until) in grant_hints._shown.items() if until > now]
    return texts


def refusals():
    """The chat's "Only your own click…" notices so far (a key refused as not the person's)."""
    from angelo_agent import grant_guard
    return sum(grant_guard.NOT_YOURS in str(m) for m in controller().state["messages"])


def live_card(c, S):
    rows = [m for m in c.state["messages"] if S.plan_of(m) is not None]
    if rows and idle() and S.card_state(c.state["messages"], rows[-1]["call_id"], planning())[0] == S.LIVE:
        return rows[-1]["call_id"]
    return None


def tick():
    try:
        assert time.monotonic() - started < 300, "First key timed out in " + state["phase"]
        from angelo_agent import director, grant_hints, planning_controls, planning_state as S, quick_connect, ui
        phase, c, checks = state["phase"], controller(), state["checks"]
        if phase == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            if not wait(lambda: not ui._authentication.running
                        and ("welcome_connect", "codex_subscription") in actions()):
                return .2
            click("welcome_connect", "codex_subscription")
            return go("connected")
        if phase == "connected":
            if not wait(lambda: quick_connect.flow("codex_subscription") is None and ui.connection_available()
                        and c.selection_provider == "codex_subscription" and c.selection_models):
                return .2
            planning_controls.start(controller())
            plan_turn("propose_a", short_plan("One board, scaled"))
            send("Plan the shelf first: what are my options?")
            return go("card_a", .4)
        if phase == "card_a":
            call_id = live_card(c, S)
            if not wait(lambda: call_id is not None):
                return .1
            if go_hit(call_id) is None:   # A narrow window: the card is taller than the chat; Go above the view.
                reveal()
                return .1
            state["call_id"] = call_id
            return go("tab_a", 2 * SHIELD_SECONDS)   # On screen for twice the shield before the person Tabs.
        if phase == "tab_a":
            if focused_go(state["call_id"]):
                capture("first-key-long-focused.png")
                state["tab_at"] = time.monotonic()
                key('RET')
                state["return_after_tab_a"] = round(time.monotonic() - state["tab_at"], 3)
                return go("chosen_a", .1)
            assert state["tabs"] < 60, "Tab never reached the Go: " + repr(view_state().get("focus"))
            key('TAB')
            state["tabs"] += 1
            return .12
        if phase == "chosen_a":
            if planning() and time.monotonic() - state["tab_at"] < 6.0:
                return .1
            checks["long_shown_one_return"] = not planning() and not hint_kind()
            checks["long_shown_no_refusal"] = refusals() == 0
            return go("idle_a", .2)
        if phase == "idle_a":
            if not wait(idle, 60):
                return .2
            planning_controls.start(controller())
            plan_turn("propose_b", short_plan("A single scaled board"))
            send("And plan the bracket the same way?")
            state["tabs"] = 0
            return go("card_b", .05)
        if phase == "card_b":
            call_id = live_card(c, S)
            if call_id is None or call_id == state["call_id"]:
                wait(lambda: False, 60)
                return .05
            if go_hit(call_id) is None:   # Out of view in a narrow window: Go is shown from when it comes in.
                if not state.get("ended_b"):   # Scene A left the chat scrolled up: to its end first, as after a turn.
                    state["ended_b"] = True
                    wheel('WHEELDOWNMOUSE', 80)
                    return .05
                reveal()
                return .05
            state.pop("waiting", None)
            state.update(call_b=call_id, shown_at=time.monotonic())
            return go("tab_b", .0)
        if phase == "tab_b":
            if focused_go(state["call_b"]):
                age = time.monotonic() - state["shown_at"]
                state["return_age_b"] = round(age, 3)
                checks["just_shown_exercised"] = age < SHIELD_SECONDS - .15
                key('RET')
                return go("hint_b", .3)
            assert state["tabs"] < 60, "Tab never reached the new Go: " + repr(view_state().get("focus"))
            key('TAB')
            state["tabs"] += 1
            return .03
        if phase == "hint_b":
            texts = hint_kind()
            checks["just_shown_hint"] = planning() and grant_hints.KEY_HINT in texts
            state["hints"] = texts
            capture("first-key-just-shown-hint.png")
            # A full second past the shield as the suite counts it: C counts from the frame that reached the screen,
            # which a loaded machine presents later than this tick saw the hit (pool210-d at load 70: 0.3 s was short).
            return go("again_b", max(.1, SHIELD_SECONDS - (time.monotonic() - state["shown_at"]) + 1.0))
        if phase == "again_b":
            state["second_at"] = time.monotonic()
            key('RET')
            return go("chosen_b", .1)
        if phase == "chosen_b":
            if planning() and time.monotonic() - state["second_at"] < 6.0:
                return .1
            checks["just_shown_then_one_return"] = not planning()
            checks["just_shown_no_refusal"] = refusals() == 0
            return go("idle_b", .2)
        if phase == "idle_b":   # Scene C: C drops the focus the chat still rings (an agent's tool ran meanwhile).
            if not wait(idle, 60):
                return .2
            planning_controls.start(controller())
            plan_turn("propose_c", short_plan("A plain shelf"))
            send("Plan the backboard too?")
            state["tabs"] = 0
            return go("card_c", .4)
        if phase == "card_c":
            call_id = live_card(c, S)
            if call_id is None or call_id == state["call_b"]:
                wait(lambda: False, 60)
                return .1
            if go_hit(call_id) is None:   # A narrow window: to the chat's end first (scene B left it up), then up.
                if not state.get("ended_c"):
                    state["ended_c"] = True
                    wheel('WHEELDOWNMOUSE', 80)
                    return .1
                reveal()
                return .1
            state.pop("waiting", None)
            state["call_c"] = call_id
            return go("tab_c", 2 * SHIELD_SECONDS)
        if phase == "tab_c":
            if focused_go(state["call_c"]):
                from angelo_agent import grant_authority
                grant_authority.GUARD.agent_changed()   # As an agent's tool starting elsewhere: C's focus goes, and
                if not state.get("dropped_c"):   # Held out first: with no hint shown, the next Tab moves on (Claude
                    state["dropped_c"] = True    # review of 50c4356acce, MUST-1: any drop held Tab back).
                    key('TAB')
                    return go("moved_c", .3)
                key('RET')                              # the Return comes before any redraw (Claude review, S1).
                return go("hint_c", .3)
            assert state["tabs"] < 60, "Tab never reached the third Go: " + repr(view_state().get("focus"))
            key('TAB')
            state["tabs"] += 1
            return .12
        if phase == "moved_c":
            checks["dropped_focus_without_a_hint_tab_moves_on"] = not focused_go(state["call_c"])
            state["tabs"] = 0
            return go("tab_c", 2 * SHIELD_SECONDS)   # Then round to Go again for the hinted case.
        if phase == "hint_c":
            texts = hint_kind()
            state["hints_c"] = texts
            checks["dropped_focus_says_tab_reaches_it"] = planning() and grant_hints.TAB_HINT in texts
            checks["dropped_focus_no_refusal"] = refusals() == 0
            capture("first-key-dropped-focus-hint.png")
            state["tabs"] = 0
            return go("tab_d", grant_hints.HINT_SECONDS + .2)   # The hint gone before the next scene's.
        if phase == "tab_d":   # The hint's advice, taken: ONE Tab takes the ringed Go back where it is (Claude review
            if not state["tabs"]:   # of 0f143cd8ea6, SHOULD-1: the Tab moved the ring on, round the whole order).
                key('TAB')
                state["tabs"] += 1
                return .3
            checks["one_tab_takes_the_ringed_control_back"] = focused_go(state["call_c"])
            return go("leave_d", 2 * SHIELD_SECONDS)
        if phase == "leave_d":   # Held out: the person left the window (Cmd-Tab) and came back; Return, no redraw.
            window().event_simulate(type='WINDOW_DEACTIVATE', value='NOTHING', x=0, y=0)
            key('RET')
            return go("hint_d", .3)
        if phase == "hint_d":
            texts = hint_kind()
            state["hints_d"] = texts
            checks["window_left_says_tab_reaches_it"] = planning() and grant_hints.TAB_HINT in texts
            checks["window_left_no_refusal"] = refusals() == 0
            state["tabs"] = 0
            return go("tab_e", .2)
        if phase == "tab_e":   # The hint's own advice: one Tab, then Return, ends planning.
            if not state["tabs"]:
                key('TAB')
                state["tabs"] += 1
                return go("return_e", 2 * SHIELD_SECONDS)   # The window came back: C shows its controls again.
            return .1
        if phase == "return_e":
            checks["after_the_hint_one_tab_keeps_the_ring"] = focused_go(state["call_c"])
            state["return_e_at"] = time.monotonic()
            key('RET')
            return go("chosen_e", .1)
        if phase == "chosen_e":
            if planning() and time.monotonic() - state["return_e_at"] < 6.0:
                return .1
            checks["after_the_hint_one_tab_then_return_works"] = not planning() and refusals() == 0
            return go("done")
        if phase == "done":
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (a click on its way holds the tick: qa_input.after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
