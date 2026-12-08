# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers's marker modal in Director, the view people start in (doc/angelo/rigging.rst, "Rig from Markers").

Real default startup (Director layout and chat), real window events through ``Window.event_simulate``. The scene: a
standing A-pose character built from known joints (``rig_auto_shapes``). The scenario:

* F3's Rig from Markers (``angelo.auto_rig`` invoked) opens the marker modal on the mesh in the front orthographic view with
  every marker shown inside the view, above the hint's band at its bottom and below the Library's search pill at its
  top, and builds nothing. An Enter before the person's pointer moved in the view builds nothing, and neither does an
  Enter typed with the pointer over the chat; Esc leaves with nothing changed (no markers stored, no rig, the view as
  it was). In the Arabic and Japanese runs every hint and marker label it can draw has its catalogue translation
  (``untranslated``: the English fallback would pass the hint checks in any language).
* From Edit Mode it opens in Object Mode; with a non-mesh active it says so and opens nothing; an agent script's
  invoke of Rig from Markers or of the markers opens nothing (the break-it of 187375ca829, M1 and S5).
* The chat bar's + menu, Rig > Rig from Markers, opens the markers on the selected mesh (S7).
* An agent's proposal, with one marker the agent moved itself: that marker is hollow, "to check" (S6); the pointer
  over the left wrist marker shows its label; a drag moves it and, with mirroring on, the right wrist follows as its
  mirror image; M turns mirroring off and a drag of the right elbow leaves the left one. Two presses on the stacked
  foot markers take two different ones (S3).
* F with the pointer over the left wrist frames that hand (the view much closer, its markers between the same bands);
  a drag of the index fingertip's
  ring sets it (mirroring is off by then, so the right one stays unset); F again frames the whole body as it was.
* Enter with the agent's marker still hollow warns once; Enter again builds the rig: the markers are stored on the
  mesh (the 24 body markers and the one set fingertip; unset fingertips never), the ones the person moved are
  recorded as theirs (and the agent's is not), Rigify's rig has its left wrist and left index fingertip where those
  markers were dragged (1 mm each), the view is restored, the selection is the rig.

Stand-in provider CLIs (``fake_provider_cli.py``) answer the start-up sign-in checks; no account or inference. Run
through ``run_native_suites.py --gui --include test_blender_rig_auto_markers_gui``; check ``rig-auto-markers-gui.json``
for ``success`` and ``phase == "complete"``. Screenshots after each visible step.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import hashlib
import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-rig-auto-markers-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
import qa_hit  # noqa: E402  (window pixels of a drawn point: the one mapping)
import qa_plus_menu  # noqa: E402  (the + menu's pages, read from the chat's canvas state)
import qa_input  # noqa: E402  (a drag as a person makes it)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_look  # noqa: E402  (the one way a suite changes the interface language)
import rig_auto_shapes  # noqa: E402
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

product_env.clear('DISABLE_DEFAULT_CHAT')  # This suite needs the default Director startup.

os.environ["ANGELO_FAKE_CLI_STATE"] = str(OUT / "fake-cli")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "rig-auto-markers-gui.json"
LANGUAGE = os.environ.get("ANGELO_RIG_MARKERS_QA_LANGUAGE", "")   # The ar_EG and ja_JP variants; English otherwise.
MESH = "Character"
DRAG = 40   # px
state = {"phase": "boot", "success": False, "checks": {}, "steps": {}, "screenshots": {},
         "fixture": "Default Director startup, stand-in Claude connected, an A-pose character from known joints, "
                    "synthetic window events; no provider, account or inference"}
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def view():
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == 'WINDOW'), area.spaces.active


def send(kind, value='NOTHING', x=None, y=None):
    _, region, _ = view()
    window().event_simulate(type=kind, value=value, x=region.x + region.width // 2 if x is None else int(x),
                            y=region.y + region.height // 2 if y is None else int(y))


def markers():
    from angelo_agent import rig_auto_markers
    return rig_auto_markers.session()


def marker_at(name):
    """The marker's place in window pixels: the 3D view's projection, region pixels never mirrored (qa_hit.RAW)."""
    from angelo_agent import rig_auto_markers
    _, region, space = view()
    x, y = rig_auto_markers.screen_points(region, space.region_3d)[name]
    return qa_hit.xy(qa_hit.RAW, region, x, y)


def open_auto_rig(operator="auto_rig"):
    """F3's Rig from Markers: the person's run opens the marker review instead of building (or the markers' own operator)."""
    area, region, _ = view()
    obj = bpy.data.objects[MESH]
    with bpy.context.temp_override(window=window(), area=area, region=region, active_object=obj, object=obj):
        getattr(bpy.ops.angelo, operator)('INVOKE_DEFAULT')


def open_modal():
    open_auto_rig("auto_rig_markers")


def propose_and_open():
    """An agent's proposal, then the agent writes its own place for the left elbow; then the person opens Rig from Markers."""
    from angelo_agent import grant_guard, rig_auto
    obj = bpy.data.objects[MESH]
    with grant_guard.agent_script():
        bpy.ops.angelo.auto_rig_propose(mesh=MESH)
        raw = obj[rig_auto.MARKERS_KEY]
        raw["ELBOW_L"] = [raw["ELBOW_L"][0] + 0.06, raw["ELBOW_L"][1], raw["ELBOW_L"][2] + 0.05]
    open_auto_rig()


def reading(text):
    """``text`` in reading order: Arabic's visual template is filled in reading order, then laid out whole
    (``ui_text._fill_visual``), so its visual pieces move with the values."""
    from angelo_agent import rtl_text
    return rtl_text.to_logical(text) if text and rtl_text.is_visual(text) else text


def shown(text):
    """The longest piece of ``text`` without a placeholder, in reading order: what any filled message holds."""
    import re
    return max((part.strip() for part in re.split(r"\{[^}]*\}", reading(text))), key=len)


def said(code):   # A refusal as the app says it, in the run's language (rig_edit.explain).
    from angelo_agent.rig_edit import RigError, explain
    return shown(explain(RigError(code)))


def hint(name):   # One of the modal's hints, in the run's language.
    from angelo_agent import rig_auto_markers, ui_text
    return shown(ui_text.iface_(getattr(rig_auto_markers, name)))


def untranslated():
    """In a translated run, the modal's messages (hints, every marker's label) its catalogue lacks: ``iface_`` falls
    back to the English text, which ``hint`` would then match in any language."""
    from angelo_agent import rig_auto_markers as m
    from angelo_agent.ui_text import iface_
    messages = [m.HINT, m.CHECK_HINT, m.WARN_HINT, m.OPEN, m.AWAY_HINT, m.BUILDING, *m.LABELS.values()] if LANGUAGE else []
    return sorted({message for message in messages if iface_(message) == message})


def agent_invokes():
    """An agent script invokes Rig from Markers and the markers directly (as a helpful agent would after its proposal). Each
    refusal is an error report, which Blender raises to a script's call as RuntimeError with its text."""
    from angelo_agent import grant_guard
    said = []
    with grant_guard.agent_script():
        for run in (open_auto_rig, open_modal):
            try:
                run()
                said.append("no report")
            except RuntimeError as error:
                said.append(str(error).strip())   # Whole: a long refusal (English is) still holds the said one.
    state["agent_invokes"] = said


def edit_mode_then_open():
    area, region, _ = view()
    obj = bpy.data.objects[MESH]
    with bpy.context.temp_override(window=window(), area=area, region=region, active_object=obj, object=obj):
        bpy.ops.object.mode_set(mode='EDIT')
    open_auto_rig()


def non_mesh_then_open():
    empty = bpy.data.objects.get("Not a mesh") or bpy.data.objects.new("Not a mesh", None)
    if empty.name not in bpy.context.scene.collection.objects:
        bpy.context.scene.collection.objects.link(empty)
    bpy.context.view_layer.objects.active = empty
    area, region, _ = view()
    try:
        with bpy.context.temp_override(window=window(), area=area, region=region, active_object=empty, object=empty):
            bpy.ops.angelo.auto_rig('INVOKE_DEFAULT')
        state["non_mesh"] = "no report"
    except RuntimeError as error:
        state["non_mesh"] = str(error).strip()   # Whole, as the agent's invokes are kept.
    finally:
        obj = bpy.data.objects[MESH]
        bpy.context.view_layer.objects.active = obj
        obj.select_set(True)


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def chat_view():
    from angelo_agent import chat_view as cv
    return cv._views.get(chat()[0].session_uid, {})


def chat_press(rect):
    from qa_input import chat_point   # The chat's points as window pixels (its scale, right to left mirrored).
    x, y = chat_point(chat()[1], rect)
    qa_input.press(window(), x, y)


def plus_menu_route():
    """The person's way in: the chat bar's + menu, then Rig > Rig from Markers, clicked as a person does (``qa_plus_menu``)."""
    rect = next((r for r, a, v in chat_view().get("hits", []) if a == "attach"), None)
    state["plus_steps"] = []
    if rect is None:
        return
    chat_press(rect)
    deadline = time.monotonic() + 20

    def drive():
        if markers() is not None or time.monotonic() > deadline:
            return None
        if not qa_plus_menu.is_open(chat_view()):
            return .3
        kind, hit = qa_plus_menu.step(chat_view(), "popup_add_open", "rig_auto")
        state["plus_steps"].append(kind)
        if kind == "missing":   # What the menu offered, where, and how far it scrolled: the step fails with it.
            state["plus_miss"] = qa_plus_menu.miss(chat_view(), "popup_add_open", "rig_auto")
            return None
        if kind in ("scroll", "scroll_up"):
            from qa_input import chat_point
            x, y = chat_point(chat()[1], hit)
            for value in ('PRESS', 'RELEASE'):
                window().event_simulate(type='WHEELUPMOUSE' if kind == "scroll_up" else 'WHEELDOWNMOUSE',
                                        value=value, x=x, y=y)
        elif hit is not None and kind in ("open", "back", "click"):
            chat_press(hit)
        return None if kind == "click" else .5
    bpy.app.timers.register(drive, first_interval=.6)


def enter_over_the_chat():
    """The pointer moves in the view (arming Enter), then over the chat, where Return is typed."""
    send('MOUSEMOVE')
    _, region = chat()
    x, y = region.x + region.width // 2, region.y + 40
    send('MOUSEMOVE', x=x, y=y)
    send('RET', 'PRESS', x=x, y=y)
    send('RET', 'RELEASE', x=x, y=y)


def press_on(name):
    def run():
        x, y = marker_at(name)
        state.setdefault("press_spot", {})[name] = state.get("press_spot", {}).get(name) or (x, y)
        x, y = state["press_spot"][name]   # The same spot each time: presses there take turns.
        send('LEFTMOUSE', 'PRESS', x=x, y=y)
        send('LEFTMOUSE', 'RELEASE', x=x, y=y)
    return run


def key(kind):
    def run():
        send(kind, 'PRESS')
        send(kind, 'RELEASE')
    return run


def key_at(kind, name):
    def run():   # A key with the pointer over a marker (F frames the hand nearer the pointer).
        x, y = marker_at(name)
        send('MOUSEMOVE', x=x, y=y)
        send(kind, 'PRESS', x=x, y=y)
        send(kind, 'RELEASE', x=x, y=y)
    return run


def hover(name):
    def run():
        x, y = marker_at(name)
        send('MOUSEMOVE', x=x, y=y)
    return run


def drag(name):
    def run():   # A modal drag follows every move it is given: the whole path in one pass.
        x, y = marker_at(name)
        qa_input.send(window(), qa_input.drag_path((x, y), (x, y + DRAG)))
    return run


def mirrored(s, a, b):
    la, lb = s.body.from_world(s.markers[a]), s.body.from_world(s.markers[b])
    return bool(np.allclose(la * [-1, 1, 1], lb, atol=1e-6))


def snapshot():
    from angelo_agent import rig_auto, rig_auto_markers
    s = markers()
    _, region, space = view()
    rv3d = space.region_3d
    obj = bpy.data.objects.get(MESH)
    rig = next((o for o in bpy.data.objects if o.type == 'ARMATURE' and o.data.get("rig_id")), None)
    points = rig_auto_markers.screen_points(region, rv3d) if s else {}
    heel = points.get("HEEL_L")
    return {"open": s is not None, "count": len(s.markers) if s else 0, "hover": s.hover if s else None,
            "mirror": s.mirror if s else None, "guessed": sorted(s.guessed - s.placed) if s else None,
            "check": sorted(s.check - s.placed) if s else None, "armed": s.armed if s else None,
            "warned": s.warned if s else None, "picked": s.picked if s else None,
            "hint": reading(rig_auto_markers._hint()) if s else None, "mode": obj.mode if obj else None,
            "all_inside": all(0 <= x <= region.width and 0 <= y <= region.height for x, y in points.values()),
            "above_band": all(y >= rig_auto_markers._bands()[0] for _x, y in points.values()),
            "below_top": all(y <= region.height - rig_auto_markers._bands()[1] for _x, y in points.values()),
            "hand_clear": all(rig_auto_markers._bands()[0] <= y <= region.height - rig_auto_markers._bands()[1]
                              for name, (_x, y) in points.items() if name == "WRIST_L" or name.endswith("TIP_L")),
            "near_heel": rig_auto_markers._near(region, rv3d, *heel) if heel else [],
            "placed": sorted(rig_auto.placed_by_person(bpy.context, obj)) if obj and not s else None,
            "markers": {k: [round(float(c), 5) for c in v] for k, v in s.markers.items()} if s else None,
            "wrists_mirrored": mirrored(s, "WRIST_L", "WRIST_R") if s else None,
            "elbows_mirrored": mirrored(s, "ELBOW_L", "ELBOW_R") if s else None,
            "perspective": rv3d.view_perspective, "view": [round(float(c), 5) for c in rv3d.view_rotation],
            "stored": sorted(obj.get("angelo_rig_markers", {}).keys()) if obj else None,
            "rig": rig.name if rig else None,
            "rig_wrist": [float(c) for c in rig.matrix_world @ rig.data.bones["DEF-hand.L"].head_local]
            if rig else None,
            "selected": sorted(o.name for o in bpy.context.selected_objects),
            "tips": sorted(s.tips) if s else None, "framed": s.framed if s else None,
            "distance": round(float(rv3d.view_distance), 5),
            "rig_index_tip": [float(c) for c in rig.matrix_world @ rig.data.bones["DEF-f_index.03.L"].tail_local]
            if rig else None}


def moved(b, a, name):
    return b["markers"] and a["markers"] and b["markers"][name] != a["markers"][name]


def closed_unchanged(b, a):
    return not a["open"] and not a["stored"] and a["rig"] is None and a["view"] == state["start_view"] \
        and a["perspective"] == state["start_perspective"]


STEPS = (
    ("f3_auto_rig_opens_the_review", open_auto_rig,
     lambda b, a: a["open"] and a["count"] == 32 and a["perspective"] == 'ORTHO' and a["rig"] is None
     and a["guessed"] == [] and a["check"] == [] and a["all_inside"] and a["above_band"] and a["below_top"]
     and a["armed"] is False
     and not state.setdefault("untranslated", untranslated()), "markers-open.png", 4.0),
    ("an_unarmed_enter_builds_nothing", key('RET'),
     lambda b, a: a["open"] and a["rig"] is None and a["armed"] is False, None, 2.0),
    ("an_enter_over_the_chat_builds_nothing", enter_over_the_chat,
     lambda b, a: a["open"] and a["rig"] is None and a["armed"] is True and a["warned"] is False, None, 2.0),
    ("esc_changes_nothing", key('ESC'), closed_unchanged, None, 3.0),
    ("an_agents_invokes_open_nothing", agent_invokes,
     lambda b, a: not a["open"] and len(state.get("agent_invokes", [])) == 2
     and all(said("review_first") in reading(text) for text in state["agent_invokes"]), None, 2.0),
    ("edit_mode_opens_in_object_mode", edit_mode_then_open,
     lambda b, a: a["open"] and a["mode"] == 'OBJECT' and a["all_inside"], None, 4.0),
    ("esc_from_edit_mode", key('ESC'), closed_unchanged, None, 3.0),
    ("a_non_mesh_is_said", non_mesh_then_open,
     lambda b, a: not a["open"] and said("no_mesh") in reading(state.get("non_mesh", "")), None, 2.0),
    ("the_plus_menu_opens_the_review", plus_menu_route,
     lambda b, a: a["open"] and a["count"] == 32 and "click" in state.get("plus_steps", []), None, 20.0),
    ("esc_from_the_plus_menu", key('ESC'), closed_unchanged, None, 3.0),
    ("an_agents_marker_is_to_check", propose_and_open,
     lambda b, a: a["open"] and a["check"] == ["ELBOW_L"] and a["guessed"] == []
     and hint("CHECK_HINT") in a["hint"] and state.update(body_distance=a["distance"]) is None,
     "markers-to-check.png", 4.0),
    ("hover_shows_the_wrist", hover("WRIST_L"), lambda b, a: a["hover"] == "WRIST_L", "markers-hover.png", 3.0),
    ("drag_moves_and_mirrors", drag("WRIST_L"),
     lambda b, a: moved(b, a, "WRIST_L") and moved(b, a, "WRIST_R") and a["wrists_mirrored"]
     and a["check"] == ["ELBOW_L"], "markers-dragged.png", 3.0),
    ("m_turns_mirroring_off", key('M'), lambda b, a: a["mirror"] is False, None, 3.0),
    ("drag_without_mirror", drag("ELBOW_R"),
     lambda b, a: moved(b, a, "ELBOW_R") and not moved(b, a, "ELBOW_L"), "markers-unmirrored.png", 3.0),
    ("a_press_on_the_stacked_foot_takes_one", press_on("HEEL_L"),
     lambda b, a: len(a["near_heel"]) >= 2 and a["picked"] in a["near_heel"], None, 3.0),
    ("a_second_press_there_takes_the_next", press_on("HEEL_L"),
     lambda b, a: a["picked"] in a["near_heel"] and a["picked"] != b["picked"] and a["markers"] == b["markers"],
     "markers-cycled.png", 3.0),
    ("f_frames_the_hand_under_the_pointer", key_at('F', "WRIST_L"),
     lambda b, a: a["framed"] == "L" and a["distance"] < 0.5 * b["distance"] and a["tips"] == [] and a["hand_clear"],
     "markers-hand.png", 3.0),
    ("a_drag_sets_a_fingertip", drag("INDEX_TIP_L"),
     lambda b, a: moved(b, a, "INDEX_TIP_L") and a["tips"] == ["INDEX_TIP_L"] and not moved(b, a, "INDEX_TIP_R"),
     "markers-fingertip.png", 3.0),
    ("f_again_frames_the_body", key_at('F', "WRIST_L"),
     lambda b, a: a["framed"] is None and abs(a["distance"] - state["body_distance"]) < 1e-4, None, 3.0),
    ("enter_with_a_hollow_marker_warns_once", key('RET'),
     lambda b, a: a["open"] and a["warned"] is True and a["rig"] is None and hint("WARN_HINT") in a["hint"],
     "markers-warned.png", 3.0),
    ("enter_again_builds_the_rig", key('RET'),
     lambda b, a: not a["open"] and a["rig"] is not None and len(a["stored"]) == 25 and "INDEX_TIP_L" in a["stored"]
     and np.linalg.norm(np.array(a["rig_index_tip"]) - np.array(b["markers"]["INDEX_TIP_L"])) < 1e-3
     and {"WRIST_L", "WRIST_R", "ELBOW_R"} <= set(a["placed"]) and "ELBOW_L" not in a["placed"]
     and np.linalg.norm(np.array(a["rig_wrist"]) - np.array(b["markers"]["WRIST_L"])) < 1e-3
     and a["view"] == state["start_view"] and a["selected"] == [a["rig"]], "rigged.png", 120.0),
)


def save():
    REPORT.write_text(json.dumps(state, indent=2, default=str))


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"][name] = hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def scene_fixture():
    verts, tris, _ = rig_auto_shapes.build(rig_auto_shapes.DEVELOPMENT["adult_a"])
    mesh = bpy.data.meshes.new(MESH)
    mesh.from_pydata([tuple(v) for v in verts], [], [tuple(int(i) for i in t) for t in tris])
    obj = bpy.data.objects.new(MESH, mesh)
    bpy.context.scene.collection.objects.link(obj)
    for other in bpy.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.context.view_layer.update()


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        shots = state["screenshots"]
        state["checks"]["screens_differ"] = len(set(shots.values())) == len(shots)
        state["phase"] = "complete"
        state["success"] = all(state["checks"].values()) and all(s["passed"] for s in state["steps"].values())
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    save()
    print("ANGELO_RIG_AUTO_MARKERS_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}),
          flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        assert time.monotonic() - started < 600, "marker modal Director fixture timed out in " + state["phase"]
        from angelo_agent import director, ui
        if state["phase"] == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            if LANGUAGE:   # As a person picks it in Preferences > Interface, through qa_look (the look pin).
                qa_look.apply(language=LANGUAGE)
            __import__("angelo_agent.grant_guard").grant_guard.stand_in().quick_connect(mode="claude_subscription")
            state["phase"] = "connect"
            return .2
        if state["phase"] == "connect":
            if not ui.connection_available():
                return .2
            send('MOUSEMOVE')
            state["phase"], state["settled"] = "settle", time.monotonic()
            return .2
        if state["phase"] == "settle":
            if time.monotonic() - state["settled"] < 1.5:
                return .2
            state["checks"]["director_is_default"] = director.preferred_mode() == "DIRECTOR"
            scene_fixture()
            first = snapshot()
            state["start_view"], state["start_perspective"] = first["view"], first["perspective"]
            capture("markers-start.png")
            state["phase"], state["index"], state["pending"] = "step", 0, None
            save()
            return .3
        if state["phase"] == "step":
            if state["pending"]:
                name, test, shot, before, sent, wait = state["pending"]
                after = snapshot()
                passed = bool(test(before, after))
                if not passed and time.monotonic() - sent < wait:
                    return .1
                state["steps"][name] = {"passed": passed, "before": before, "after": after}
                state["pending"] = None
                state["index"] += 1
                if shot:
                    capture(shot)
                save()
            if state["index"] >= len(STEPS):
                finish()
                return None
            name, run, test, shot, wait = STEPS[state["index"]]
            before = snapshot()
            run()
            state["pending"] = (name, test, shot, before, time.monotonic(), wait)
            return .3
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)   # Never reads a click before it is sent.
