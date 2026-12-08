# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Before a connection: the composer's field waits, and a showcase over the 3D view instead of the empty scene.

Real default startup and real input
(``Window.event_simulate``). Stand-in ``claude``/``codex`` CLIs are on PATH,
signed out; ``claude auth login`` finishes after a second. No real CLI,
browser, account, network or inference is used.

Covered, each with a screenshot: the empty chat without a connection shows
the connect options and a composer whose field waits (its + menu, Angelo's navigation, works; 1.0.5), and the
showcase covers the 3D view
(render, caption, a line pointing to the chat, Explore the empty scene); the
first-launch welcome draws over it, with the showcase beneath its scrim and its caption never partly
beneath the welcome; its
link hovers as a link; Explore fades it out and the empty scene is usable;
brought back, keys over it never reach the hidden scene, the chat's connect
options still hover beside it, Tab reaches Connect Claude and Return chooses
it; once the connection is ready the showcase fades out and releases its
handler, timer and texture, and the composer appears with keyboard focus, with
the example prompts.

Run through ``run_native_suites.py --gui --include test_blender_connect_hero``;
check ``connect-hero.json`` for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import os
import sys
import time
import traceback
from pathlib import Path

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR", "/tmp/angelo-connect-hero-qa"))
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_provider_cli  # noqa: E402
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit

product_env.clear('DISABLE_DEFAULT_CHAT')  # The default Director startup and its chat.
product_env.clear('DISABLE_HERO')  # ...and the showcase the runner turns off elsewhere.

FAKE = OUT / "fake-cli"
FAKE.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_FAKE_CLI_STATE=str(FAKE), ANGELO_FAKE_CLI_LOGIN_SECONDS="1")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "connect-hero.json"
CLAUDE = ("welcome_connect", "claude_subscription")
state = {"phase": "early", "success": False, "checks": {}, "screenshots": [],
         "fixture": "Stand-in claude/codex CLIs and synthetic input; no browser, account, network or inference"}
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def actions():
    return [(a, v) for _, a, v in view().get("hits", [])]


def hero_region():
    from angelo_agent import connect_hero
    area = next(a for a in window().screen.areas if a.session_uid == connect_hero._state["area"])
    return next(r for r in area.regions if r.type == 'WINDOW')


def move_to(x, y):
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x - 4, y=y)
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    state["pointer"] = (x, y)


def press_key(kind, shift=False, unicode=None):
    x, y = state["pointer"]
    extra = {"unicode": unicode} if unicode else {}
    window().event_simulate(type=kind, value='PRESS', x=x, y=y, shift=shift, **extra)
    window().event_simulate(type=kind, value='RELEASE', x=x, y=y, shift=shift)


def click_at(x, y):
    move_to(x, y)
    window().event_simulate(type='LEFTMOUSE', value='PRESS', x=x, y=y)
    window().event_simulate(type='LEFTMOUSE', value='RELEASE', x=x, y=y)


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def save():
    REPORT.write_text(json.dumps(state, indent=2, default=str))


def hero_state():
    """What the boot wait looks at and what the hero's own timer decides on (connect_hero._tick), so a timeout says
    which was false (slot14 at 3cfdc5f, guard lane: "Timed out waiting in boot" with nothing else; the coordinator: a
    failed check says what it waited for)."""
    from angelo_agent import connect_hero, director, intro, live_windows, ui
    hero = connect_hero._state
    first = live_windows.first(bpy.context.window_manager)
    target = connect_hero._target(first) if first is not None else None
    return {"awaiting_connection": connect_hero.awaiting_connection(ui), "dismissed": connect_hero._dismissed,
            "settling": {"director": director._timer is not None, "layout": ui._layout_timer is not None},
            "window": first is not None, "view_3d": target is not None, "intro_open": intro.is_open(),
            "hero_timer": connect_hero._timer is not None, "shown": connect_hero.is_shown(), "times_shown": connect_hero.shown,
            "plan": bool(hero.get("plan")), "yields": connect_hero._yields(hero["area"]) if hero else None,
            "fading": hero.get("fading_since") is not None if hero else None, "last_error": connect_hero.last_error,
            "claude_in_actions": CLAUDE in actions(), "actions": sorted(map(str, actions()))[:20]}


def caption_clear(cover):
    """The showcase's caption, as last drawn, is fully clear of ``cover`` and inside its picture, or not drawn."""
    from angelo_agent import connect_hero
    plan = connect_hero._state.get("plan") or {}
    caption, image = plan.get("caption", "unrecorded"), plan.get("image")
    state["caption_over_cover"] = {"caption": caption, "cover": cover, "image": image}
    if caption is None:
        return True
    if caption == "unrecorded" or image is None:
        return False
    (x, y, w, h), (cx, cy, cw, ch), (ix, iy, iw, ih) = caption, cover, image
    apart = x + w <= cx or cx + cw <= x or y + h <= cy or cy + ch <= y
    return apart and ix <= x and x + w <= ix + iw and iy <= y and y + h <= iy + ih


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
        try:   # What the boot wait and the hero's timer saw, and the window as drawn, to read a failure without a rerun.
            state["at_failure"] = hero_state()
        except Exception as problem:  # noqa: BLE001 - a detail only.
            state["at_failure"] = repr(problem)
        try:
            capture("hero-timeout.png")
        except Exception as problem:  # noqa: BLE001
            state["at_failure_screenshot"] = repr(problem)
    else:
        state.update(phase="complete", success=all(state["checks"].values()))
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    save()
    print("ANGELO_CONNECT_HERO", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=30):
    if condition():
        state.pop("waiting", None)
        return True
    state.setdefault("waiting", time.monotonic())
    assert time.monotonic() - state["waiting"] < limit, "Timed out waiting in " + phase
    return False


def tick():
    try:
        assert time.monotonic() - started < 240, "Connect-hero fixture timed out in " + state["phase"]
        checks, phase = state["checks"], state["phase"]
        from angelo_agent import chat_view, connect_hero, director, intro, ui
        if phase == "early":
            move_to(window().width // 4, window().height // 2)
            state["phase"] = "boot"
            return .2
        if phase == "boot":
            if not qa_boot.started():
                return .2
            if not wait(phase, lambda: connect_hero.is_shown() and connect_hero._state.get("plan")
                        and CLAUDE in actions()):
                return .2
            capture("hero-1-not-connected.png")
            checks["the_field_waits_before_a_connection"] = (view().get("composer_hidden") is True
                                                             and ("attach", None) in actions() and not any(
                a in {"send", "model"} for a, _ in actions()))
            checks["showcase_covers_the_3d_view"] = (connect_hero.shown == 1 and connect_hero.last_error is None
                                                     and connect_hero.SHOWCASE.ready)
            # Drawn from the GPU: no float copy of the still (23 MB at 1600 x 900) beside its texture.
            checks["drawn_showcase_keeps_no_float_copy"] = not connect_hero.SHOWCASE.holds_pixels()
            state["caption_alone"] = connect_hero._state["plan"].get("caption")
            checks["caption_drawn_when_nothing_covers_it"] = (caption_clear((0, 0, 0, 0))
                                                            and bool(state["caption_alone"]))
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.intro('INVOKE_DEFAULT')
            state["phase"] = "welcome_over"
            return .4
        if phase == "welcome_over":
            if not wait(phase, lambda: "plan" in intro._open):
                return .2
            capture("hero-2-welcome-first.png")
            checks["caption_clear_of_the_welcome"] = caption_clear(intro._open["plan"]["card"])
            checks["the_welcome_draws_over_the_showcase"] = (intro.is_open() and connect_hero.is_shown()
                                                             and connect_hero.last_error is None)
            press_key('ESC')
            state["phase"] = "link"
            return .3
        if phase == "link":
            if not wait(phase, lambda: not intro.is_open()):
                return .1
            region = hero_region()
            move_to(*qa_hit.ipoint(qa_hit.PIXELS, region, connect_hero._state["plan"]["link_rect"]))
            state["phase"] = "link_hover"
            return .3
        if phase == "link_hover":
            capture("hero-3-explore-hover.png")
            checks["explore_hovers_as_a_link"] = connect_hero._state.get("hover") == ("explore", None)
            x, y = state["pointer"]
            window().event_simulate(type='LEFTMOUSE', value='PRESS', x=x, y=y)
            window().event_simulate(type='LEFTMOUSE', value='RELEASE', x=x, y=y)
            state["phase"] = "explored"
            return .2
        if phase == "explored":
            if not wait(phase, lambda: not connect_hero.is_shown(), limit=5):
                return .1
            capture("hero-4-empty-scene-explored.png")
            checks["explore_fades_it_out_and_leaves_no_handler"] = (
                connect_hero._handler is None and connect_hero._timer is None and view().get("composer_hidden") is True)
            checks["a_faded_showcase_lets_its_picture_go"] = not connect_hero.SHOWCASE.ready
            connect_hero._dismissed = False  # Bring it back, as a later launch without a connection would.
            connect_hero.watch()
            state["phase"] = "back"
            return .3
        if phase == "back":
            if not wait(phase, lambda: connect_hero.is_shown() and connect_hero._state.get("plan")):
                return .2
            region = hero_region()
            move_to(int(region.x + region.width / 2), int(region.y + region.height / 2))
            for obj in bpy.context.view_layer.objects:
                obj.select_set(False)
            press_key('A')  # Select All, were it to reach the hidden scene.
            state["phase"] = "keys_stopped"
            return .3
        if phase == "keys_stopped":
            checks["keys_over_the_showcase_never_reach_the_scene"] = (
                len(bpy.context.view_layer.objects) > 0
                and not any(obj.select_get() for obj in bpy.context.view_layer.objects))
            area, region = chat()
            rect = next(r for r, a, v in view()["hits"] if (a, v) == CLAUDE)
            from qa_input import chat_point   # The chat's points as window pixels (its scale, right to left mirrored).
            move_to(*chat_point(region, rect))
            state["phase"] = "chat_hover"
            return .3
        if phase == "chat_hover":
            capture("hero-5-chat-usable-beside-it.png")
            checks["the_connect_options_stay_usable_beside_it"] = view().get("hover") == CLAUDE
            from angelo_agent import canvas_controls
            order = canvas_controls.focus_order(view().get("hits", []))
            for _ in range(order.index(CLAUDE) + 1):
                press_key('TAB')
            state["phase"] = "focused_row"
            return .3
        if phase == "focused_row":
            # A key grants on the control the person Tabbed to once C's shield has passed since focus arrived
            # (grant_operators.rst, "The keyboard"): a Return sooner is refused, as a person's would be.
            import qa_input
            if view().get("focus") != CLAUDE:   # The shield counts from focus on Connect Claude, held throughout.
                state.pop("tabbed_at", None)
                if time.monotonic() - state.setdefault("focus_wait_from", time.monotonic()) < 5:
                    return .1
                raise AssertionError("Tab never kept focus on Connect Claude: " + repr(view().get("focus")))
            if not qa_input.focus_armed(state.setdefault("tabbed_at", time.monotonic())):
                return .1
            checks["tab_reaches_connect_claude_without_a_composer"] = view().get("focus") == CLAUDE
            capture("hero-6-connect-claude-focused.png")
            press_key('RET')
            state["phase"] = "connecting"
            state["connect_started"] = time.monotonic()
            return .3
        if phase == "connecting":
            if not wait(phase, lambda: ui.connection_available() and not connect_hero.is_shown(), limit=40):
                return .2
            state["phase"] = "composer"
            return .3
        if phase == "composer":
            # Any event reaches the chat's input handler, which takes the focus the new composer asked for.
            x, y = window().width // 4, window().height // 2
            move_to(x, y)
            state["phase"] = "composer_focus"
            return .3
        if phase == "composer_focus":
            capture("hero-7-connected-composer-focused.png")
            checks["return_chose_claude_and_the_showcase_faded_out"] = (
                connect_hero._handler is None and connect_hero._timer is None and not connect_hero._state)
            checks["the_composer_appears_with_focus_and_examples"] = (
                not view().get("composer_hidden") and any(a == "attach" for a, _ in actions())
                and view().get("focused") is True and any(a == "welcome_example" for a, _ in actions()))
            press_key('H', unicode="h")  # Typed with the pointer over the 3D view: the focused composer takes it.
            state["phase"] = "typed"
            return .3
        if phase == "typed":
            area, _ = chat()
            checks["typing_goes_to_the_composer"] = area.spaces.active.history[-1].body == "h"
            checks["no_chat_draw_error"] = chat_view.last_error is None and connect_hero.last_error is None
            state["phase"] = "done"
            return .2
        if phase == "done":
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=.05)
