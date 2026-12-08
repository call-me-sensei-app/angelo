# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tab from the message box reaches a plan card's Go scrolled out of view, scrolls it in, and Return chooses it
(doc/angelo/agent_chat.rst, Tab; ``chat_focus_reach``; the 2.2.0 UI/UX audit).

The real flow in the running app (Director Mode, a ChatGPT connection over the stand-in ``codex`` app-server, the
real controller and chat canvas; no account, network or inference): a plan of three long approaches is proposed, so
its card is taller than the chat and the transcript rests at its end with approach 1's Go with this above the view.
Then only keys, as a person uses them:

* Tab, again and again, from the message box: focus walks the chat's controls in reading order and lands on approach
  1's Go with this, which was not on screen; the transcript scrolls so it is (its hit is among those drawn, inside
  the transcript);
* the capture shows the focus ring on it (``tab-reach-focused.png``);
* One Return, once Go has been on screen for the shield, chooses that approach as a click does: planning ends.

Checks: ``reached`` (focus on approach 1's Go), ``off_screen_before`` (it was not drawn when Tab started),
``on_screen_after`` (drawn, inside the transcript, after the reveal), ``chosen`` (Return left planning). Run through
``run_native_suites.py --gui --include test_blender_chat_tab_reach_gui``; check ``chat-tab-reach.json``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-chat-tab-reach-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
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
REPORT = OUT / "chat-tab-reach.json"

LONG = {"action": "PROPOSE",
        "summary": ("Three ways to build a fourteen-storey residential tower with balconies, a rooftop garden and a "
                    "glass lobby, ordered from the quickest to block out to the easiest to change floor by floor."),
        "approaches": [
            {"title": "One sculpted mesh with Boolean cut-outs for every window, balcony and doorway",
             "steps": ["Block out the tower's footprint and height from the reference photos",
                       "Cut the lobby's glass wall and the entrance canopy",
                       "Cut a grid of windows on each face with an array of Boolean cutters",
                       "Add the balconies as extruded slabs with railings",
                       "Model the rooftop garden's planters and the lift housing",
                       "Bevel the edges and add weighted normals so it shades cleanly",
                       "Apply the Booleans and clean up the topology"],
             "risks": ["Booleans get slow and fragile past a few hundred cutters",
                       "Changing one floor later means redoing the cuts on every floor"],
             "estimate": "about 25 minutes"},
            {"title": "A modular kit: one floor modelled once and arrayed upward",
             "steps": ["Model one typical floor with its windows and balconies",
                       "Array it fourteen times with a constant offset",
                       "Model the lobby and the roof as their own pieces",
                       "Add variation to every third floor's balconies"],
             "risks": ["More objects to manage in the outliner"],
             "estimate": "about 35 minutes"},
            {"title": "Geometry Nodes: a tower generator with floor count and bay width as inputs",
             "steps": ["Build the floor plate and the facade bays as node groups",
                       "Instance windows and balconies on the facade with rules per side",
                       "Expose floor count, bay width and balcony spacing on the modifier",
                       "Realise the instances when the design is final"],
             "risks": ["Slowest to set up the first time", "Harder to hand-edit one balcony",
                       "The node tree needs Blender 4.0 or later to open"],
             "estimate": "about an hour"}],
        "recommended": 1,
        "questions": ["Will the tower go to a game engine, or only to renders?",
                      "Should every floor be the same height, or is the lobby taller?",
                      "Do you have a reference for the balcony railings?"]}

state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "tabs": 0,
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
    area.spaces.active.history[-1].body = text
    x, y = chat()[1].x + chat()[1].width // 2, chat()[1].y + 60
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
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
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CHAT_TAB_REACH", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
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


def tick():
    try:
        assert time.monotonic() - started < 300, "Tab reach timed out in " + state["phase"]
        from angelo_agent import director, planning_controls, planning_state as S, quick_connect, ui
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
            plan_turn("propose_long", LONG)
            send("Let's plan the tower first: what are my options?")
            return go("card", .4)
        if phase == "card":
            rows = [m for m in c.state["messages"] if S.plan_of(m) is not None]
            if not wait(lambda: idle() and rows and S.card_state(c.state["messages"], rows[-1]["call_id"],
                                                                 planning())[0] == S.LIVE):
                return .1
            state["call_id"] = rows[-1]["call_id"]
            wheel('WHEELDOWNMOUSE', 80)   # The transcript at its end, as after the turn.
            return go("rested", .5)
        if phase == "rested":
            checks["off_screen_before"] = go_hit(state["call_id"]) is None
            capture("tab-reach-before.png")
            return go("tabbing", .2)
        if phase == "tabbing":
            focus = view_state().get("focus")
            if focus is not None and focus[0] == "plan_go" and tuple(focus[1][:2]) == (state["call_id"], 0):
                checks["reached"] = True
                return go("revealed", .5)
            assert state["tabs"] < 80, "Tab never reached approach 1's Go: " + repr(focus)
            key('TAB')
            state["tabs"] += 1
            return .12
        if phase == "revealed":
            hit = go_hit(state["call_id"])
            viewport = view_state().get("message_viewport")
            checks["on_screen_after"] = bool(hit and viewport and hit[0][1] >= viewport[1] - 1
                                             and hit[0][1] + hit[0][3] <= viewport[1] + viewport[3] + 1)
            capture("tab-reach-focused.png")
            # Go just came into view: a key grants once it has been on screen for the shield (grant_operators.rst,
            # "The keyboard"), so a person who reads the card first presses Return once.
            return go("ready", SHIELD_SECONDS + .2)
        if phase == "ready":
            key('RET')
            state["returns"] = 1
            state["pressed_at"] = time.monotonic()
            return go("chosen", .1)
        if phase == "chosen":
            if planning():
                assert time.monotonic() - state["pressed_at"] < 10.0, "one Return never chose approach 1"
                return .1
            checks["chosen"] = True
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
