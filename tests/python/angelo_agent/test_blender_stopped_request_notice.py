# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The notice that ends a request the host stopped, drawn in the real chat (``plan_recovery.ended_row``).

Real default startup; the rows of a stopped request are put in the chat as a turn leaves them (the person's message,
the model's words written before the failure, the host's ending), once with nothing changed in the request and once
with earlier changes kept, then drawn and captured for review: the kit's notice, amber or coral, with its headline,
body and Details. No provider, account, network or inference.

Run through ``run_native_suites.py --gui --include test_blender_stopped_request_notice``; check
``stopped-request-notice.json`` for ``success`` and the screenshots it lists.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-stopped-request-qa"))
OUT.mkdir(parents=True, exist_ok=True)
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_look  # noqa: E402  (the one way a suite changes the interface language)

product_env.clear('DISABLE_DEFAULT_CHAT')  # The default startup's chat.
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "stopped-request-notice.json"
PROBLEM = ("material_principled (operation 6) on $planter: the program planned this material for slot 0 of $planter, "
           "but $planter has 2 at this point (VALIDATION)")
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [],
         "fixture": "Rows put in the chat as a stopped request leaves them; no provider, account or inference"}
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path.is_file() and path.stat().st_size > 0


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_STOPPED_REQUEST_NOTICE", json.dumps({"success": state["success"], "phase": state["phase"]}),
          flush=True)
    bpy.ops.wm.quit_blender()


def stopped(changed):
    """The rows a stopped request leaves: the person's message, the model's words, the host's ending, built from a
    failed program's own result as the host builds it (plan_recovery.ended_row)."""
    from types import SimpleNamespace
    from angelo_agent import plan_recovery, ui
    controller = ui.get_controller()
    calls = [{"tool": "angelo_scene_program", "arguments": {"mode": "APPLY", "operations": [
        {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "name": "Planter", "alias": "planter"}},
        {"kind": "modifier_apply", "target": "$planter", "parameters": {"modifier": "Hollow"}},
        {"kind": "material_principled", "target": "$planter", "parameters": {"name": "Wood"}}]}}]
    result = {"success": False, "error": PROBLEM, "failed_operation": {"index": 2, "kind": "material_principled"},
              "operation_results": [{"kind": "create_primitive", "alias": "$planter", "object": "Planter"}],
              "checks": [{"checks": [{"kind": "object_name", "target": "$planter", "passed": False, "status": "fail",
                                      "observed": {"name": "Planter.001"}},   # Rows as scene_validation writes them.
                                     {"kind": "dimensions", "target": "$planter", "passed": False, "status": "fail",
                                      "observed": {"dimensions": [2.0, 1.0, 0.3]}}]}]}
    run = SimpleNamespace(results=[result], refusals={}, failure=(PROBLEM, "failed"))
    holder = SimpleNamespace(_turn_mutated=changed, request_checkpoint="qa-checkpoint" if changed else None)
    ending = plan_recovery.ended_row(calls, run, PROBLEM, holder)
    controller.state["messages"] += [
        {"role": "user", "text": "Make a raised garden bed named 'Planter', 2 m by 1 m and 0.4 m high."},
        {"role": "assistant", "text": "Corrected plan: the soil box cuts the hollow out of the Planter first."},
        ending]
    controller.version += 1
    chat()[0].tag_redraw()
    return ending


def open_details(row):
    from angelo_agent import chat_view, ui
    view = chat_view._views.get(chat()[0].session_uid, {})
    view.setdefault("expanded", set()).add(("notice", (ui.get_controller().state["id"], id(row))))
    chat()[0].tag_redraw()


def narrow(width=360):
    """The chat dragged narrow, as a person drags the edge between the 3D view and the chat
    (``qa_input.resize_area``: the pointer on the edge first); a generator, returning the chat's new width."""
    import qa_input
    area, _ = chat()
    yield from qa_input.resize_area(window(), area, width)
    return chat()[0].width


def tick():
    try:
        assert time.monotonic() - started < 180, "Fixture timed out in " + state["phase"]
        from angelo_agent import activity_text, director
        checks, phase = state["checks"], state["phase"]
        tag = os.environ.get("ACC_CAPTURE_TAG", "")   # A second window size or language: its own file names.
        if phase == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            from angelo_agent import intro
            if intro.is_open():   # The first launch's welcome: closed as a person does, so the chat shows alone.
                for value in ('PRESS', 'RELEASE'):
                    window().event_simulate(type='ESC', value=value, x=600, y=500)
                return .4
            language = os.environ.get("ACC_LANGUAGE")
            if language:
                qa_look.apply(language=language)
            state["row"] = stopped(False)
            view = activity_text.notice_view(state["row"])
            checks["nothing_changed_is_a_notice"] = view is not None and view["tone"] == "amber"
            checks["nothing_changed_names_the_object"] = "Planter" in view["body"]
            state["phase"] = "nothing_changed"
            return .6
        if phase == "nothing_changed":
            checks["nothing_changed_captured"] = capture("stopped-1-nothing-changed%s.png" % tag)
            open_details(state["row"])
            state["phase"] = "details"
            return .6
        if phase == "details":
            checks["details_captured"] = capture("stopped-1b-details%s.png" % tag)
            row = stopped(True)
            view = activity_text.notice_view(row)
            checks["changed_is_a_notice"] = view is not None and view["tone"] == "coral"
            checks["changed_offers_three_ways_out_and_copy"] = [action[0] for action in view["actions"]][-1] == "copy" \
                and len(view["actions"]) == 4
            state["phase"] = "changed"
            return .6
        if phase == "changed":
            checks["changed_captured"] = capture("stopped-2-changes-kept%s.png" % tag)
            state["narrowing"] = narrow()
            state["phase"] = "narrowing"
            return .05
        if phase == "narrowing":
            try:
                return next(state["narrowing"])
            except StopIteration as done:
                state["chat_width"] = done.value
                state.pop("narrowing")
            state["phase"] = "narrow"
            return .6
        if phase == "narrow":
            checks["narrow_captured"] = capture("stopped-3-narrow-chat%s.png" % tag)
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=.5)
