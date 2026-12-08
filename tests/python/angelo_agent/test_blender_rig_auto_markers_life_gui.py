# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers' marker modal ends with its file and its view, in Director (doc/angelo/rigging.rst, "Rig from
Markers"; the break-it of cbf0cb68986, M5 and N7).

Real default startup, real window events through ``Window.event_simulate``, a standing character from known joints:

* F3's Rig from Markers opens the markers; the pointer moved off the 3D view (over the chat) changes the hint to say
  the keys work over the view, and back over it the hint is the markers' own again.
* **New File** with the markers open ends them (the modal's ``cancel`` and the ``load_pre`` handler): no session and
  no drawing left; on the new file's character Rig from Markers opens again (never "already open").
* **A closed view**: the view the markers opened in is split, then that view is closed; the next event ends the
  markers instead of leaving an invisible modal that keeps them "already open"; Rig from Markers opens again.

Stand-in provider CLIs (``fake_provider_cli.py``) answer the start-up sign-in checks; no account or inference. Run
through ``run_native_suites.py --gui --include test_blender_rig_auto_markers_life_gui``; check
``rig-auto-markers-life-gui.json`` for ``success`` and ``phase == "complete"``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-rig-auto-markers-life-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
import qa_input  # noqa: E402  (a click is never read before it is sent)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import rig_auto_shapes  # noqa: E402
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

product_env.clear('DISABLE_DEFAULT_CHAT')  # This suite needs the default Director startup.

os.environ["ANGELO_FAKE_CLI_STATE"] = str(OUT / "fake-cli")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "rig-auto-markers-life-gui.json"
MESH = "Character"
state = {"phase": "boot", "success": False, "checks": {}, "steps": {}, "screenshots": {},
         "fixture": "Default Director startup, stand-in Claude connected, an A-pose character from known joints, "
                    "synthetic window events, New File and a closed view; no provider, account or inference"}
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def view():
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def send(kind, value='NOTHING', x=None, y=None):
    _, region = view()
    window().event_simulate(type=kind, value=value, x=region.x + region.width // 2 if x is None else int(x),
                            y=region.y + region.height // 2 if y is None else int(y))


def markers():
    from angelo_agent import rig_auto_markers
    return rig_auto_markers


def fixture():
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


def open_markers():
    """F3's Rig from Markers on the character (the fixture made first when the file has none)."""
    if MESH not in bpy.data.objects:
        fixture()
    area, region = view()
    obj = bpy.data.objects[MESH]
    with bpy.context.temp_override(window=window(), area=area, region=region, active_object=obj, object=obj):
        bpy.ops.angelo.auto_rig('INVOKE_DEFAULT')


def snapshot():
    m = markers()
    s = m.session()
    from angelo_agent.ui_text import iface_
    return {"open": s is not None, "drawing": m._handler is not None, "away": bool(s and s.away),
            "hint": m._hint() if s else None, "away_hint": iface_(m.AWAY_HINT),
            "refusal": m.refusal(bpy.context, bpy.data.objects.get(MESH)) if s is None else None,
            "areas": len([a for a in window().screen.areas if a.type == 'VIEW_3D'])}


def pointer_away():
    _, region = view()
    send('MOUSEMOVE', x=region.x + region.width + 40)   # Right of the view: the chat in Director.


def pointer_back():
    send('MOUSEMOVE')


def new_file():
    bpy.ops.wm.read_homefile('EXEC_DEFAULT')


def close_view():
    """Split the markers' view, then close that view itself (the new half stays): the next event finds it gone."""
    area, _ = view()
    pointer = markers().session().area
    with bpy.context.temp_override(window=window(), area=area):
        bpy.ops.screen.area_split(direction='VERTICAL', factor=0.5)
    target = next(a for a in window().screen.areas if a.session_uid == pointer)
    with bpy.context.temp_override(window=window(), area=target, screen=window().screen):
        bpy.ops.screen.area_close()


STEPS = (   # (name, action, test(before, after), screenshot, seconds)
    ("rig_from_markers_opens", open_markers, lambda b, a: a["open"] and a["drawing"] and not a["away"],
     "life-open.png", 20.0),
    ("away_from_the_view_the_hint_says_where_the_keys_work", pointer_away,
     lambda b, a: a["open"] and a["away"] and a["hint"] == a["away_hint"], "life-away.png", 5.0),
    ("back_over_the_view_the_hint_is_the_markers_own", pointer_back,
     lambda b, a: a["open"] and not a["away"] and a["hint"] != a["away_hint"], None, 5.0),
    ("new_file_ends_the_markers", new_file, lambda b, a: not a["open"] and not a["drawing"], "life-new-file.png",
     30.0),
    ("they_open_again_on_the_new_file", open_markers, lambda b, a: a["open"] and a["drawing"], None, 20.0),
    ("a_closed_view_ends_the_markers", lambda: (close_view(), send('MOUSEMOVE')),
     lambda b, a: not a["open"] and not a["drawing"], "life-view-closed.png", 10.0),
    ("they_open_again_after_the_view_closed", open_markers, lambda b, a: a["open"], None, 20.0),
    ("esc_ends_them", lambda: send('ESC', 'PRESS'), lambda b, a: not a["open"], None, 5.0),
)


def save():
    REPORT.write_text(json.dumps(state, indent=2, default=str))


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"][name] = hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state["phase"] = "complete"
        state["success"] = all(state["checks"].values()) and all(s["passed"] for s in state["steps"].values())
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    save()
    print("ANGELO_RIG_AUTO_MARKERS_LIFE_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}),
          flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        assert time.monotonic() - started < 480, "marker life fixture timed out in " + state["phase"]
        from angelo_agent import director, ui
        if state["phase"] == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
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
            fixture()
            state["phase"], state["index"], state["pending"] = "step", 0, None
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


# Persistent: the suite's own New File must not drop its timer.
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5, persistent=True)
