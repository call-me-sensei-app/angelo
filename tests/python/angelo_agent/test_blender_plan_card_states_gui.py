# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The plan card in every state, captured in the running app for review (doc/angelo/plan_mode.rst, "The card and
chips"; the 2.2.0 UI/UX audit).

The same real flow as ``test_blender_plan_gui`` (Director Mode, a ChatGPT connection over the stand-in ``codex``
app-server, the real controller and chat canvas, the person's clicks as synthetic input on the canvas's own hit
geometry; no account, network or inference), every scene in the default chat (each scene's card is the newest; a chat
the suite opens itself is not on Angelo's runtime under the stand-in):

* ``minimal``: one approach with one step, no risks, estimate or questions;
* ``typical``: two approaches, a recommendation and an open question;
* ``long``: three approaches with long titles, many steps and risks, three questions;
* ``edit``: the typical card after Edit on approach 1 (the composer holds the approach);
* ``chosen``: after Go with this on approach 1;
* ``superseded``: the first of two plans in one chat;
* ``ended``: planning stopped from the chip without a choice;
* ``keyboard``: Tab from the message box to approach 1's Go with this (its focus ring captured), then Return: the
  person's key chooses it as their click does;

then the long card and the chosen card in German and Arabic (right to left), and the long card and the edit state in a
narrow chat (the chat dragged to 320 px), in English and Arabic. Each capture is the chat area at the bottom of the
transcript and, where the card is taller than the chat, again scrolled to the card's top.

Checks (closed, per capture): the card's hits all lie inside the chat region; every Go names its setting; the chosen,
superseded and ended cards show no Go. The pictures are for a person to look at (UX checklist); this suite proves they
were taken in each state. Run through ``run_native_suites.py --gui --include test_blender_plan_card_states_gui``; check
``plan-card-states.json`` for ``success`` and ``phase == "complete"``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-plan-card-states-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
import qa_look  # noqa: E402  (the one way a suite changes the interface language: restored after)
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

product_env.clear('DISABLE_DEFAULT_CHAT')  # The default Director startup and its chat.
fake_provider_cli.sign_in(os.environ["HOME"], "codex")
os.environ.update(ANGELO_FAKE_CLI_STATE=str(OUT / "fake-cli"), ANGELO_FAKE_CLI_LOGIN_SECONDS="0.5",
                  ANGELO_FAKE_CLI_CODEX_TURNS="ok")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "plan-card-states.json"
ASKED = "Let's plan the tower first: what are my options?"
MINIMAL = {"action": "PROPOSE", "summary": "One way to add the shelf.",
           "approaches": [{"title": "A single box", "steps": ["Add a cube and scale it to the shelf"],
                           "risks": [], "estimate": "a minute"}],
           "recommended": 0, "questions": []}
TYPICAL = {"action": "PROPOSE", "summary": "Two ways to build the tower, by how often its floors will change.",
           "approaches": [{"title": "One mesh with Booleans", "steps": ["Block out the body", "Cut the windows"],
                           "risks": ["Booleans are slow to change later"], "estimate": "about 10 minutes"},
                          {"title": "A modular kit", "steps": ["Model one floor", "Array it upward", "Cap the roof"],
                           "risks": ["More objects to manage"], "estimate": "about 20 minutes"}],
           "recommended": 1, "questions": ["Will the tower go to a game engine?"]}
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
SCENES = [("minimal", MINIMAL, None), ("typical", TYPICAL, None), ("long", LONG, None), ("edit", TYPICAL, "edit"),
          ("chosen", TYPICAL, "go"), ("superseded", TYPICAL, "again"), ("ended", TYPICAL, "stop"),
          ("keyboard", TYPICAL, "keys")]
RUNS = ([("en_US", False, scene) for scene in SCENES]
        + [(language, False, scene) for language in ("de_DE", "ar_EG")
           for scene in SCENES if scene[0] in ("long", "chosen")]
        + [(language, True, scene) for language in ("en_US", "ar_EG")
           for scene in SCENES if scene[0] in ("long", "edit")])
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "run": 0,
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
    """A person's click on the drawn control, once its place has settled (qa_input.click_settled)."""
    import qa_input
    find = lambda: next((r for r, a, v in hits() if a == action and (value is None or v == value)), None)  # noqa: E731
    qa_input.click_settled(view_state, find, lambda rect: press(rect, action))


def send(text):
    from angelo_agent import console
    import qa_input
    area = chat()[0]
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


def shown(action):
    """Approach 1's ``action`` control on this scene's card, when it is on screen (the chat registers only those)."""
    return next((rect for rect, a, v in hits() if a == action and tuple(v[:2]) == (state["call_id"], 0)), None)


def reveal(action):
    """Wheel the chat up a step at a time until approach 1's ``action`` is on screen, as a person scrolls to a card
    taller than the chat before pressing on it; the capture after it scrolls back to the end (``shoot``)."""
    if shown(action) is not None:
        state.pop("wheels", None)
        return True
    state["wheels"] = state.get("wheels", 0) + 1
    assert state["wheels"] <= 60, "Approach 1's %s never came on screen" % action
    state["scrolled"] = True
    wheel('WHEELUPMOUSE', 1)
    return False


def idle():
    c = controller()
    return not c.busy and not (c._worker and c._worker.is_alive())


def planning():
    from angelo_agent import planning_controls
    return planning_controls.is_planning(controller())


def run():
    return RUNS[state["run"]]


def label(suffix):
    language, narrow, (scene, _plan, _act) = run()
    return "card-%s-%s%s-%s.png" % (language[:2], "narrow-" if narrow else "", scene, suffix)


def capture(suffix):
    name = label(suffix)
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
    print("ANGELO_PLAN_CARD_STATES", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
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


def tick():
    try:
        assert time.monotonic() - started < 900, "Plan card states timed out in " + state["phase"]
        from angelo_agent import director, planning_controls, planning_state as S, quick_connect, ui
        import qa_input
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
            return go("scene", .2)
        if phase == "scene":
            if state["run"] >= len(RUNS):
                return go("done")
            language, narrow, (scene, plan, _act) = run()
            state.setdefault("look", qa_look.current())   # The look the run started in, put back at the end.
            qa_look.apply(language=language)
            if narrow and not state.get("narrowed"):
                area, _ = chat()
                edge, middle = area.x - 1, area.y + area.height // 2
                qa_input.send(window(), qa_input.drag_path((edge, middle), (area.x + area.width - 320, middle),
                                                           bpy.context.preferences.system.ui_scale))
                state["narrowed"] = True
                return .8
            if not state.pop("at_end", False):   # The last scene's top capture scrolled up: back to the end first,
                wheel('WHEELDOWNMOUSE', 80)      # where a sent message shows (chat_history.sent, 2.2.0).
                state["at_end"] = True
                return .4
            state["plans_before"] = sum(S.plan_of(m) is not None for m in c.state["messages"])
            planning_controls.start(controller())
            plan_turn("propose_%d" % state["run"], plan)
            send(ASKED)
            return go("card", .4)
        if phase == "card":
            rows = lambda: [m for m in c.state["messages"] if S.plan_of(m) is not None]
            # The new card is live (its Go buttons need not be on screen: a card taller than the chat shows its end).
            if not wait(lambda: idle() and len(rows()) > state["plans_before"]
                        and S.card_state(c.state["messages"], rows()[-1]["call_id"], planning())[0] == S.LIVE):
                return .1
            _language, _narrow, (scene, plan, act) = run()
            state["call_id"] = rows()[-1]["call_id"]   # This scene's card: the newest (one chat, as a person's).
            if act is None:
                return go("shoot")
            if act in ("edit", "go", "keys") and not reveal("plan_edit" if act == "edit" else "plan_go"):
                return .15
            if act == "edit":
                click("plan_edit", (state["call_id"], 0))
            elif act == "go":
                press(shown("plan_go"), "plan_go")
            elif act == "again":
                plan_turn("again_%d" % state["run"], plan)
                send("Could you give me the options again?")
            elif act == "stop":
                click("plan_chip_stop")
            elif act == "keys":
                state["tabs"] = 0
                return go("tabbing", .2)
            return go("acted", .5)
        if phase == "tabbing":
            focus = view_state().get("focus")
            if focus is not None and focus[0] == "plan_go" and focus[1][:2] == (state["call_id"], 0):
                import qa_input
                if "focused_at" not in state:
                    state["focused_at"] = time.monotonic()
                    capture("focus")
                if not qa_input.focus_armed(state["focused_at"]):   # The person reads Go before pressing Return.
                    return .1
                del state["focused_at"]
                key('RET')
                return go("acted", .5)
            state.pop("focused_at", None)
            assert state["tabs"] < 40, "Tab never reached approach 1's Go: " + repr(focus)
            key('TAB')
            state["tabs"] += 1
            return .15
        if phase == "acted":
            _language, _narrow, (scene, _plan, act) = run()
            if act in ("go", "keys") and not wait(lambda: not planning() and idle()):
                return .1
            plans = lambda: sum(S.plan_of(m) is not None for m in c.state["messages"])
            if act == "again" and not wait(lambda: idle() and plans() == state["plans_before"] + 2):
                return .1
            if act == "stop" and not wait(lambda: not planning()):
                return .1
            if act in ("go", "again", "stop", "keys"):
                first = S.card_state(c.state["messages"], state["call_id"], planning())[0]
                checks["no_go_on_%s_%d" % (scene, state["run"])] = first != S.LIVE
            return go("shoot", .4)
        if phase == "shoot":
            if state.pop("scrolled", False):   # Scrolled up to press on the card: back to the end first.
                wheel('WHEELDOWNMOUSE', 80)
                return .4
            capture("bottom")
            if view_state().get("max_scroll", 0) > 0 or run()[2][2] == "again":
                wheel('WHEELUPMOUSE', 12 if run()[2][2] == "again" else 6)
                return go("shoot_top", .4)
            return go("next", .1)
        if phase == "shoot_top":
            capture("top")
            return go("next", .1)
        if phase == "next":
            if planning():   # Stop planning is the person's own press (the chip's close), never a script's call.
                if not state.get("stopping"):
                    click("plan_chip_stop")
                    state["stopping"] = True
                return .3
            state.pop("stopping", None)
            state["run"] += 1
            return go("scene", .5)
        if phase == "done":
            if "look" in state:   # Every run set its own language: back to the one this run started in.
                qa_look.restore(state.pop("look"))
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (a click on its way holds the tick: qa_input.after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
