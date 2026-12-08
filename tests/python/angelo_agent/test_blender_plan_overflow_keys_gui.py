# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native keyboard ticket timing in opened popovers: immediate unshielded model pick vs shielded Plan overflow.

Exercises Blender's real window-manager input routing (``event_simulate`` -> ``BPY_angelo_guard_note_input`` ->
``Authority`` -> ``ANGELO_OT_chat_input``; no ``grant_guard.harness``, no provider or network):

1. **Select model** (unshielded): open the model picker by real click, jump with ``END`` to a model below the fold,
   let Blender present the revealed frame, and press ``RET`` within 300 ms (``ARM_SECONDS``). Verify the guarded
   ``angelo.select_model`` operator selects that model on the first Return.
2. **+ > This chat — Revise plan** (shielded): fold the Plan chip into ``+ > This chat`` in a short chat, open ``+``
   by real click, arrow onto **Revise plan**, press ``RET`` early (within ``SHIELD_SECONDS``), check that planning has
   not started and ``+`` stays open, wait past ``SHIELD_SECONDS``, press ``RET`` again, and check that planning starts
   (``planning=True``, ``approval="READ_ONLY"``).
3. **+ > This chat — Stop** (shielded): open ``+``, arrow onto **Stop**, press ``RET`` early, check that planning is
   still active, wait past ``SHIELD_SECONDS``, press ``RET`` again, and check that planning ends
   (``planning=False``, ``approval="ASK"``).

Run through ``run_native_suites.py --gui --include test_blender_plan_overflow_keys_gui``; check
``plan-overflow-keys.json`` for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import copy
import json
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils
import bpy

assert "--factory-startup" in sys.argv and "--enable-event-simulate" in sys.argv and not bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-plan-overflow-keys-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "plan-overflow-keys.json"

import qa_boot  # noqa: E402
import qa_input  # noqa: E402

addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False

from angelo_agent import (chat_covers, chat_view, console, planning_controls, ui, ui_text)  # noqa: E402
from angelo_agent.approval_wait import SHIELD_SECONDS  # noqa: E402
from angelo_agent.chat_settings import clean_options, normalize_models  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.connection_available = lambda: True
ui.prepare_controller = lambda: None
ui.refresh_connected_models = lambda *args, **kwargs: None
ui.model_choices = lambda _controller: copy.deepcopy(MODELS)

MODELS = normalize_models([
    {"model": f"gpt-model-{i:02d}", "displayName": f"GPT Model {i:02d}", "isDefault": i == 1,
     "supportedReasoningEfforts": [{"reasoningEffort": "medium"}], "defaultReasoningEffort": "medium"}
    for i in range(1, 21)
])
TARGET_MODEL = "gpt-model-20"
CALL_ID = "call-plan-keys"

state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "steps": 0,
         "fixture": "Native WM event_simulate + C grant authority; no harness, provider or network"}
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def chat():
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view_state():
    return chat_view._views.get(chat()[0].session_uid, {})


def controller():
    return ui.get_controller()


def approval():
    return clean_options(controller().state.get("options"))["approval"]


def planning():
    return planning_controls.is_planning(controller())


def key(kind):
    _area, region = chat()
    x, y = region.x + region.width // 2, region.y + region.height // 2
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type=kind, value=value, x=x, y=y)


def arrow_step_toward(target):
    popup = view_state().get("popover") or {}
    stops = popup.get("stops") or ()
    cursor = popup.get("cursor") if popup.get("keyboard") else None
    goal = next((stop for stop in stops if (stop[0], stop[1]) == target), None)
    if cursor is None or goal is None or cursor >= len(stops):
        key('DOWN_ARROW')
        return
    cur = stops[cursor]
    if cur[2] < goal[2]:
        key('DOWN_ARROW')
    elif cur[2] > goal[2]:
        key('UP_ARROW')
    else:
        rtl = ui_text.is_rtl()
        if cur[3] < goal[3]:
            key('LEFT_ARROW' if rtl else 'RIGHT_ARROW')
        else:
            key('RIGHT_ARROW' if rtl else 'LEFT_ARROW')


def click_hit(action, value=None, popup=False):
    _area, region = chat()
    hits = view_state().get("popup_hits" if popup else "hits", ())
    rect = next(r for r, a, v in hits if a == action and (value is None or v == value))
    x, y = qa_input.chat_point(region, rect)
    qa_input.press(window(), x, y)


def shorten(target_window_height):
    area, _region = chat()
    scale = chat_view.ui_scale()
    header_h = sum(r.height for r in area.regions if r.type != 'WINDOW')
    target_h = int(target_window_height * scale) + header_h
    factor = min(0.9, max(0.05, target_h / max(1, area.height)))
    before = {a.as_pointer() for a in window().screen.areas}
    with bpy.context.temp_override(window=window(), area=area):
        bpy.ops.screen.area_split(direction='HORIZONTAL', factor=factor)
    halves = [a for a in window().screen.areas if a.type == 'CONSOLE'
              and (a.as_pointer() not in before or a.as_pointer() == area.as_pointer())]
    keep = min(halves, key=lambda a: abs(a.height - target_h))
    for half in halves:
        if half.as_pointer() != keep.as_pointer():
            half.ui_type = 'OUTLINER'


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_PLAN_OVERFLOW_KEYS", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def go(phase, delay=0.1):
    state["phase"] = phase
    return delay


def tick():
    try:
        assert time.monotonic() - started < 150, "Timed out in phase " + state["phase"]
        phase, checks = state["phase"], state["checks"]
        if phase == "boot":
            if not qa_boot.started():
                return 0.1
            bpy.ops.angelo.open_chat(side="RIGHT")
            return go("setup_model", 0.5)
        c = controller()
        if phase == "setup_model":
            if not any(console.is_chat(a) for a in window().screen.areas):
                return 0.1
            c.state["connection_id"] = ""
            c.state.pop("next_route", None)
            c._next_binding = None
            c.models = copy.deepcopy(MODELS)
            c.refresh_models = lambda: None
            c.set_options(model="gpt-model-01", effort="medium", fast=False, approval="ASK", planning=False)
            c.state["messages"] = [
                {"role": "user", "text": "Build bridge",
                 "plan_choice": {"call_id": CALL_ID, "approach": 0, "title": "Bridge layout", "approval": "ASK"}},
            ]
            c.version += 1
            area, region = chat()
            with bpy.context.temp_override(window=window(), area=area, region=region):
                console.render(bpy.context, force=True)
            area.tag_redraw()
            return go("open_model", 0.2)
        if phase == "open_model":
            if not any(a == "model" for _, a, _ in view_state().get("hits", ())):
                chat()[0].tag_redraw()
                return 0.1
            click_hit("model")
            return go("open_models_list", 0.05)
        if phase == "open_models_list":
            popup = view_state().get("popover") or {}
            if popup.get("kind") == "models":
                return go("model_jump", 0.03)
            if (popup.get("kind") != "controls"
                    or not any(a == "popup_models" for _, a, _ in view_state().get("popup_hits", ()))):
                return 0.03
            click_hit("popup_models", popup=True)
            return go("model_jump", 0.05)
        if phase == "model_jump":
            popup = view_state().get("popover") or {}
            if popup.get("kind") != "models" or not view_state().get("popup_hits"):
                return 0.03
            shown_before = [(a, v) for _, a, v in view_state().get("popup_hits", ())]
            checks["model_row_starts_below_fold"] = ("popup_select_model", TARGET_MODEL) not in shown_before
            state["model_jump_at"] = time.monotonic()
            key('END')
            return go("model_return", 0.03)
        if phase == "model_return":
            shown_after = [(a, v) for _, a, v in view_state().get("popup_hits", ())]
            if ("popup_select_model", TARGET_MODEL) not in shown_after:
                assert time.monotonic() - state["model_jump_at"] < 5.0, "model row never revealed after END"
                chat()[0].tag_redraw()
                return 0.02
            checks["model_row_revealed_on_end"] = True
            state["details"]["model_end_to_return_s"] = round(time.monotonic() - state["model_jump_at"], 4)
            key('RET')
            return go("model_checked", 0.15)
        if phase == "model_checked":
            chosen = clean_options(c.state.get("options"))["model"]
            checks["unshielded_model_selected_on_first_immediate_return"] = (chosen == TARGET_MODEL)
            state["details"]["model_after_immediate_return"] = chosen
            area, _ = chat()
            area.spaces.active.font_size = 96
            if area.spaces.active.history:
                area.spaces.active.history[-1].body = "Wax"
            shorten(125)
            return go("revise_open", 0.3)
        if phase == "revise_open":
            chat()[0].tag_redraw()
            hits = [(a, v) for _, a, v in view_state().get("hits", ())]
            if ("attach", None) not in hits:
                return 0.1
            checks["revise_folded_into_plus"] = ("plan_chip_revise", CALL_ID) not in hits
            state["steps"] = 0
            state.pop("opened_at", None)
            click_hit("attach")
            return go("revise_arrow", 0.03)
        if phase == "revise_arrow":
            popup = view_state().get("popover") or {}
            if popup.get("kind") != "add":
                return 0.02
            state.setdefault("opened_at", time.monotonic())
            target = ("plan_chip_revise", CALL_ID)
            if chat_covers.shown_focus(view_state()) == target:
                checks["revise_focused_by_arrows"] = True
                state["details"]["revise_early_s"] = round(time.monotonic() - state["opened_at"], 3)
                key('RET')
                return go("revise_early_checked", 0.15)
            assert state["steps"] < 20, "arrow keys never focused Revise plan"
            state["steps"] += 1
            arrow_step_toward(target)
            return 0.03
        if phase == "revise_early_checked":
            checks["revise_early_return_refused"] = (not planning() and approval() == "ASK"
                                                     and (view_state().get("popover") or {}).get("kind") == "add")
            return go("revise_after_shield", SHIELD_SECONDS + 0.3)
        if phase == "revise_after_shield":
            key('RET')
            return go("revise_done", 0.2)
        if phase == "revise_done":
            checks["revise_return_after_shield_starts_planning"] = (planning() and approval() == "READ_ONLY"
                                                                    and view_state().get("popover") is None)
            chat()[0].tag_redraw()
            return go("stop_open", 0.2)
        if phase == "stop_open":
            hits = [(a, v) for _, a, v in view_state().get("hits", ())]
            if ("attach", None) not in hits:
                chat()[0].tag_redraw()
                return 0.1
            checks["stop_folded_into_plus"] = ("plan_chip_stop", ("planning", c.state["id"])) not in hits
            state["steps"] = 0
            state.pop("opened_at", None)
            click_hit("attach")
            return go("stop_arrow", 0.03)
        if phase == "stop_arrow":
            popup = view_state().get("popover") or {}
            if popup.get("kind") != "add":
                return 0.02
            state.setdefault("opened_at", time.monotonic())
            target = ("plan_chip_stop", ("planning", c.state["id"]))
            if chat_covers.shown_focus(view_state()) == target:
                checks["stop_focused_by_arrows"] = True
                state["details"]["stop_early_s"] = round(time.monotonic() - state["opened_at"], 3)
                key('RET')
                return go("stop_early_checked", 0.15)
            assert state["steps"] < 20, "arrow keys never focused Stop"
            state["steps"] += 1
            arrow_step_toward(target)
            return 0.03
        if phase == "stop_early_checked":
            checks["stop_early_return_refused"] = (planning() and approval() == "READ_ONLY"
                                                   and (view_state().get("popover") or {}).get("kind") == "add")
            return go("stop_after_shield", SHIELD_SECONDS + 0.3)
        if phase == "stop_after_shield":
            key('RET')
            return go("stop_done", 0.2)
        if phase == "stop_done":
            checks["stop_return_after_shield_ends_planning"] = (not planning() and approval() == "ASK"
                                                                and view_state().get("popover") is None)
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return 0.1


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=0.5)
