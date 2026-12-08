# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The engine export in a real window: the agent's call and its card, the person's export and its report card (also in
Arabic, right to left, in Japanese and in a narrow window: translated, and inside the 3D view), and the chat bar's +
menu row.

Real default (Director) startup and a real turn: the stand-in signed-in ``claude`` CLI (``fake_provider_cli.py``)
plays the model, whose first round calls ``angelo_engine_export`` for Unreal and whose second replies; no account,
network or inference. A skinned, animated rig with a shape key is the scene. Under Ask the card names the engine and
the output and shows no finding code; nothing is written before Approve; after it the file is in the chat's
workspace (``controller.files``) under the asked name and the scene is unchanged; the step's chip follows its report's
verdict and the turn ends without "Changes applied" (an agent export of a rig with two root bones says "Done, with
problems", and its row's Show Report opens that report's card). Then File > Export > Game Engine (the operator, with a path, as
the file browser runs it) writes a Unity FBX and shows the report card in the 3D view (and, for a rig
with two root bones exported for Unreal, the card's problem state); and the + menu's
Inspect page lists "Export for a Game Engine". Screenshots at each step. Run through ``run_native_suites.py --gui
--include test_blender_engine_export_gui``; check ``engine-export-gui.json`` for ``success`` and ``phase ==
"complete"``. doc/angelo/engine_export.rst.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-engine-export-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_provider_cli  # noqa: E402
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_plus_menu  # noqa: E402  (the + menu's pages, read from the chat's canvas state)
import qa_look  # noqa: E402  (the language steps restore the look the run started in)

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default Director startup, as people get it.
ROUNDS = OUT / "rounds"
ROUNDS.mkdir(exist_ok=True)
SESSION = "fixture-engine-export"
fake_provider_cli.sign_in(os.environ["HOME"], "claude")
os.environ.update(ANGELO_FAKE_CLI_STATE=str(OUT / "fake-cli"), ANGELO_FAKE_CLI_LOGIN_SECONDS="0.5",
                  ANGELO_FAKE_CLI_ROUNDS=str(ROUNDS))
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "engine-export-gui.json"
BLEND = OUT / "hero.blend"
# (language, interface scale): a larger scale is the narrow window (fewer canvas units across, as plus_menu_audit).
LANGUAGES = (("ar_EG", 1.0), ("ja_JP", 1.0), ("ar_EG", 2.0))
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [],
         "fixture": "Stand-in claude CLI, synthetic clicks; no account, network or inference"}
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


def actions():
    return [(action, value) for _, action, value in view_state().get("hits", [])]


def _press(rect, action=None):
    import qa_input
    if action is None:
        view = view_state()
        action = next((a for r, a, _v in view.get("popup_hits", []) + view.get("hits", []) if r == rect), None)
    x, y = qa_input.chat_point(chat()[1], rect)
    if action in qa_input.GRANT_ACTIONS:
        return qa_input.press(window(), x, y)
    for kind, event_value in (('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')):
        window().event_simulate(type=kind, value=event_value, x=x, y=y)


def click(action, value=None):
    from angelo_agent.approval_arming import GRANTS
    rect = next(r for r, a, v in view_state()["hits"] if a == action and (value is None or v == value))
    if action in GRANTS:   # It takes only a click aimed at it (approval_arming): the suite's tick waits for it.
        import qa_input
        from angelo_agent import approval_arming

        def found():
            return next(h for h in view_state()["hits"] if h[1] == action and (value is None or h[2] == value))
        return qa_input.aim(window(), lambda: qa_input.chat_rect(chat()[1], found()[0]),
                            ready=lambda: approval_arming.view(view_state()).key_armed(tuple(found()[1:])))
    _press(rect, action)


def script(index, plan):
    (ROUNDS / ("round-%d.json" % index)).write_text(json.dumps([{
        "type": "result", "subtype": "success", "is_error": False, "session_id": SESSION, "duration_ms": 1000,
        "structured_output": plan}]), encoding="utf-8")


def send(text):
    area, region = chat()
    area.spaces.active.history[-1].body = text
    x, y = region.x + region.width // 2, region.y + 60
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    window().event_simulate(type='RET', value='PRESS', x=x, y=y)
    window().event_simulate(type='RET', value='RELEASE', x=x, y=y)


def pending_export():
    from angelo_agent import ui
    return next((call for call in ui.get_controller().pending.values()
                 if call.name == "angelo_engine_export" and call.approval), None)


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_ENGINE_EXPORT_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(condition, limit=60):
    if condition():
        state.pop("waiting", None)
        return True
    state.setdefault("waiting", time.monotonic())
    assert time.monotonic() - state["waiting"] < limit, "Timed out waiting in " + state["phase"]
    return False


def build():
    """A small character as a person has it: a two-bone rig at the origin, a skinned body with a shape key, a clip."""
    scene = window().scene
    armature = bpy.data.armatures.new("Armature")
    rig = bpy.data.objects.new("Armature", armature)
    scene.collection.objects.link(rig)
    with bpy.context.temp_override(window=window(), active_object=rig, object=rig, selected_objects=[rig],
                                   selected_editable_objects=[rig]):
        window().view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode='EDIT')
        hips = armature.edit_bones.new("Hips")
        hips.head, hips.tail = (0, 0, 1), (0, 0, 1.3)
        spine = armature.edit_bones.new("Spine")
        spine.head, spine.tail, spine.parent, spine.use_connect = (0, 0, 1.3), (0, 0, 1.7), hips, True
        bpy.ops.object.mode_set(mode='OBJECT')
    mesh = bpy.data.meshes.new("Body")
    mesh.from_pydata([(x, y, z) for z in (0.9, 1.4, 1.8) for x, y in ((-.2, -.2), (.2, -.2), (.2, .2), (-.2, .2))],
                     [], [(i + r * 4, (i + 1) % 4 + r * 4, (i + 1) % 4 + r * 4 + 4, i + r * 4 + 4)
                          for r in range(2) for i in range(4)])
    body = bpy.data.objects.new("Body", mesh)
    scene.collection.objects.link(body)
    body.parent = rig
    body.modifiers.new("Armature", 'ARMATURE').object = rig
    body.vertex_groups.new(name="Hips").add(range(8), 1.0, 'REPLACE')
    body.vertex_groups.new(name="Spine").add(range(8, 12), 1.0, 'REPLACE')
    body.shape_key_add(name="Basis")
    body.shape_key_add(name="Breathe").data[0].co.z += 0.05
    rig.animation_data_create().action = bpy.data.actions.new("Idle")
    for frame, angle in ((1, 0.0), (12, 0.3), (24, 0.0)):
        pose = rig.pose.bones["Spine"]
        pose.rotation_mode = 'XYZ'
        pose.rotation_euler.x = angle
        pose.keyframe_insert("rotation_euler", frame=frame)
    window().view_layer.update()
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.save_as_mainfile(filepath=str(BLEND))
        bpy.ops.ed.undo_push(message="Build the fixture")


def card_region():
    from angelo_agent import card_host
    area = next(a for a in window().screen.areas if a.session_uid == card_host._active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return [region.width, region.height]


def card_fits():
    """The card and every control on it lie inside the 3D view (region pixels; a mirrored layout draws the same)."""
    from angelo_agent import card_host
    width, height = card_region()
    plan = card_host._active.plan
    rects = [plan.card] + [rect for rect, _action, _value in plan.hits]
    return all(0 <= x and x + w <= width and 0 <= y and y + h <= height for x, y, w, h in rects)


def scene_now():
    return sorted((obj.name, tuple(round(v, 5) for v in obj.matrix_world.translation),
                   obj.data.shape_keys is not None if obj.type == 'MESH' else None) for obj in bpy.data.objects)


def tick():
    try:
        assert time.monotonic() - started < 300, "Engine-export fixture timed out in " + state["phase"]
        from angelo_agent import card_host, director, quick_connect, ui
        checks, phase = state["checks"], state["phase"]
        controller = ui.get_controller()
        if phase == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            if not wait(lambda: not ui._authentication.running
                        and ("welcome_connect", "claude_subscription") in actions()):
                return .2
            click("welcome_connect", "claude_subscription")
            state["phase"] = "connected"
            return .3
        if phase == "connected":
            if not wait(lambda: quick_connect.flow("claude_subscription") is None and controller.models
                        and ui.connection_available()):
                return .2
            build()
            state["before"] = scene_now()
            script(0, {"reply": "", "operations": [{"tool": "angelo_engine_export", "arguments": {
                "target": "UNREAL", "output": "engine/hero.fbx"}}]})
            script(1, {"reply": "Exported for Unreal and read back clean.", "operations": []})
            controller.set_options(approval="ASK")
            send("Export this for Unreal and check it")
            state["phase"] = "card"
            return .4
        if phase == "card":
            call = pending_export()
            if not wait(lambda: call is not None and ("approve", call.id) in actions()):
                return .2
            state["call"] = call.id
            capture("engine-export-1-card.png")
            from angelo_agent.approvals import approval_message, review_arguments
            call = controller.pending[state["call"]]
            message = approval_message(call.name, review_arguments(call),
                                       target_labels=getattr(call, "target_labels", None))
            state["card"] = message
            shown = message["title"] + message["body"] + message.get("warning", "")
            checks["card_names_the_engine_and_the_output"] = ("Unreal Engine" in message["title"]
                                                             and "engine/hero.fbx" in message["title"])
            checks["card_shows_no_codes"] = not any(word in shown for word in ("UNREAL", "reimport_", "add_leaf"))
            state["workspace"] = str(controller.files.root)
            checks["nothing_written_before_approve"] = not (Path(controller.files.root) / "engine").exists()
            click("approve", state["call"])
            state["phase"] = "applied"
            return .4
        if phase == "applied":
            if not wait(lambda: state["call"] not in controller.pending and not controller.busy):
                return .2
            capture("engine-export-2-done.png")
            root = Path(state["workspace"])
            written = sorted(p.relative_to(root).as_posix() for p in (root / "engine").glob("*.fbx")) \
                if (root / "engine").exists() else []
            result = next((m for m in controller.state["messages"] if m.get("role") == "tool"
                           and "angelo_engine_export" in str(m.get("name", ""))), None)
            state["written"], state["status"] = written, controller.status
            state["tool_result"] = str((result or {}).get("text", ""))[:1200]
            checks["the_turn_completed"] = controller.status == "Completed"
            # The step says what its report found, and an export ends without "Changes applied" (FX-1).
            from angelo_agent import activity_text
            row = next((m for m in controller.state["messages"] if m.get("role") == "activity"
                        and m.get("tool") == "angelo_engine_export"), None)
            verdict = ((row or {}).get("result") or {}).get("verdict")
            state["step"] = {"status": activity_text.step_status(row) if row else None, "verdict": verdict}
            checks["the_step_says_what_its_report_found"] = row is not None and activity_text.step_status(row) == \
                activity_text.VERDICT_STATUS.get(verdict, "done")
            checks["no_changes_applied_after_an_export"] = not any(
                str(m.get("text", "")).startswith("Native plan completed") for m in controller.state["messages"])
            checks["the_file_is_in_the_workspace"] = written == ["engine/hero.fbx"]
            checks["the_scene_is_unchanged"] = scene_now() == state["before"]
            # The person's export: File > Export > Game Engine, as the file browser runs the operator.
            target = OUT / "person" / "hero.fbx"
            target.parent.mkdir(exist_ok=True)
            with bpy.context.temp_override(window=window()):
                outcome = bpy.ops.angelo.engine_export('EXEC_DEFAULT', filepath=str(target), target='UNITY')
            checks["the_person_export_finished"] = outcome == {'FINISHED'} and target.is_file()
            state["phase"] = "report_card"
            return .5
        if phase == "report_card":
            if not wait(lambda: card_host.is_active("engine_export")):
                return .2
            capture("engine-export-3-report-card.png")
            card = card_host.active_card()
            checks["the_report_card_shows_the_verdict"] = card.report["verdict"] in {"clean", "warnings"} \
                and card.report["target"] == "UNITY"
            hits = {action for _rect, action, _value in card_host._active.plan.hits}
            checks["the_report_card_offers_the_folder_and_the_report"] = {"folder", "copy", "close"} <= hits
            # The problem state: a second root bone, which Unreal can't take, exported for Unreal.
            rig = bpy.data.objects["Armature"]
            with bpy.context.temp_override(window=window(), active_object=rig, object=rig, selected_objects=[rig],
                                           selected_editable_objects=[rig]):
                window().view_layer.objects.active = rig
                bpy.ops.object.mode_set(mode='EDIT')
                prop = rig.data.edit_bones.new("Prop")
                prop.head, prop.tail = (0.5, 0, 1), (0.5, 0, 1.2)
                bpy.ops.object.mode_set(mode='OBJECT')
            with bpy.context.temp_override(window=window()):   # As the file browser runs it: no object pinned.
                bpy.ops.angelo.engine_export('EXEC_DEFAULT', filepath=str(OUT / "person" / "hero-unreal.fbx"),
                                             target='UNREAL')
            state["phase"] = "report_card_errors"
            return .5
        if phase == "report_card_errors":
            if not wait(lambda: card_host.is_active("engine_export")
                        and card_host.active_card().report["target"] == "UNREAL"):
                return .2
            capture("engine-export-3b-report-card-errors.png")
            card = card_host.active_card()
            from angelo_agent.engine_export_card import groups
            checks["the_errors_card_names_the_problem"] = card.report["verdict"] == "errors" and any(
                group["code"] == "root_bones" for group in groups(card.report))
            checks["the_errors_card_fits_the_view"] = card_fits()
            card_host.close("closed")
            # The agent's own export of the same problem rig: its step says "Done, with problems" (FX-1's class).
            counter = ROUNDS / "next"   # The stand-in's next round: a turn the host ends itself takes only one.
            first = int(counter.read_text()) if counter.is_file() else 0
            script(first, {"reply": "", "operations": [{"tool": "angelo_engine_export", "arguments": {
                "target": "UNREAL", "output": "engine/hero-problems.fbx"}}]})
            script(first + 1, {"reply": "Exported, but Unreal can't take two root bones.", "operations": []})
            send("Export it for Unreal again")
            state["phase"] = "agent_problems_card"
            return .4
        if phase == "agent_problems_card":
            call = pending_export()
            if not wait(lambda: call is not None and ("approve", call.id) in actions()):
                return .2
            state["problems_call"] = call.id
            click("approve", call.id)
            state["phase"] = "agent_problems_done"
            return .4
        if phase == "agent_problems_done":
            if not wait(lambda: state["problems_call"] not in controller.pending and not controller.busy):
                return .2
            from angelo_agent import activity_text
            rows = [m for m in controller.state["messages"] if m.get("role") == "activity"
                    and m.get("tool") == "angelo_engine_export"]
            row = rows[-1] if rows else {}
            state["problems_step"] = {"status": activity_text.step_status(row) if row else None,
                                      "verdict": (row.get("result") or {}).get("verdict")}
            capture("engine-export-2b-done-with-problems.png")
            checks["an_export_with_problems_says_so_on_its_step"] = state["problems_step"]["status"] == "problems"
            # Its report again from the step (FX-10, step_reports): the agent's export opens no card of its own.
            links = view_state().get("step_report_links", {})
            checks["the_step_offers_its_report"] = row.get("call_id") in links
            # FX-11: every report row of the chat in one form, the words or (too narrow for them) the page icon.
            checks["every_report_row_takes_one_form"] = len({"icon" if v == "icon" else "text"
                                                             for v in links.values()}) == 1 and len(links) >= 2
            click("step_report", row.get("call_id"))
            state["phase"] = "agent_problems_report"
            return .3
        if phase == "agent_problems_report":
            if not wait(lambda: card_host.is_active("engine_export") and card_host._active.plan is not None):
                return .2
            capture("engine-export-2c-step-report.png")
            card = card_host.active_card()
            from angelo_agent.engine_export_card import groups
            checks["the_steps_report_names_the_problem"] = card.report["verdict"] == "errors" and any(
                group["code"] == "root_bones" for group in groups(card.report))
            checks["the_steps_report_shows_its_folder"] = card.folder is not None and card.file_name.endswith(".fbx")
            checks["the_steps_report_fits_the_view"] = card_fits()
            card_host.close("closed")
            state["phase"], state["language"], state["look"] = "languages", 0, qa_look.current()
            return .3
        if phase == "languages":   # The problem card in a right-to-left and a CJK language, then narrow.
            if state["language"] >= len(LANGUAGES):
                qa_look.restore(state["look"])   # The variant's own look, never a fixed English.
                state["phase"] = "menu"
                return .3
            code, scale = LANGUAGES[state["language"]]
            qa_look.apply(language=code, scale=scale)
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.engine_export('EXEC_DEFAULT', filepath=str(OUT / "person" / ("hero-%s.fbx" % code)),
                                             target='UNREAL')
            state["phase"] = "language_card"
            return .5
        if phase == "language_card":
            if not wait(lambda: card_host.is_active("engine_export") and card_host._active.plan is not None):
                return .2
            code, scale = LANGUAGES[state["language"]]
            name = "%s%s" % (code, "-narrow" if scale > 1 else "")
            capture("engine-export-5-report-card-%s.png" % name)
            from angelo_agent import engine_export_card as export_card
            from angelo_agent.ui_text import iface_
            card = card_host.active_card()
            title = iface_(export_card.TITLE, engine=export_card.DISPLAY["UNREAL"])
            state.setdefault("languages", {})[name] = {"title": title, "card": list(card_host._active.plan.card),
                                                       "region": card_region()}
            checks["translated_" + name] = title != export_card.TITLE.format(engine=export_card.DISPLAY["UNREAL"])
            checks["fits_" + name] = card_fits()
            card_host.close("closed")
            state["language"] += 1
            state["phase"] = "languages"
            return .5
        if phase == "menu":
            view = view_state()
            if not qa_plus_menu.is_open(view):
                click("attach")   # The chat bar's + button.
                return .4
            kind, rect = qa_plus_menu.step(view, "popup_add_open", "engine_export")
            assert kind != "missing", qa_plus_menu.miss(view, "popup_add_open", "engine_export")
            if kind == "click":
                capture("engine-export-4-plus-menu-inspect.png")
                checks["the_plus_menu_lists_it_under_inspect"] = qa_plus_menu.page(view) == "inspect"
                state["phase"] = "done"
                return .2
            if kind in ("open", "back"):
                _press(rect)
            elif kind in ("scroll", "scroll_up"):   # A short window (1024 x 700): the page scrolls to the row.
                point = qa_input.chat_point(chat()[1], rect)
                wheel = 'WHEELUPMOUSE' if kind == "scroll_up" else 'WHEELDOWNMOUSE'
                qa_input.send(window(), [('MOUSEMOVE', 'NOTHING', point), (wheel, 'PRESS', point)])
            return .4
        if phase == "done":
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (aimed clicks: qa_input.aim)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
