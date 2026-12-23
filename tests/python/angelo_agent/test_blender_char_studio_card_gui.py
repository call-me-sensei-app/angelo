# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live windowed GUI verification for the Angelo v3.3.0 Character Studio corner card.

Real default Director startup. Drives the card with simulated pointer clicks at its drawn
rectangles and captures screenshots at every key state for visual inspection:
  1. Chat `+` menu -> Model tile -> Character Studio row opens `CharStudioCard` on bundled CC0
     `body_female_stylized.blend` clear of Blender overlays (`view_overlap`).
  2. Clicking Measure Tapes updates the height chip and status notice with anthropometric tapes;
     Frame View aims the 3D viewport at the selected canonical camera preset.
  3. Expanding Body Proportions, Foot/Plantar/Nail Detail, and Textile PBR Baker & Garment Fit
     Map sections verifies every disclosure layout stays crisp and inside viewport bounds.
  4. Clicking Bake Textile PBR creates packed procedural PBR maps on the selected mesh.
  5. Scaling UI to 1.5x keeps the card inside the 3D viewport without overflow, and Done closes
     the card cleanly.

Run via ``run_native_suites.py --gui --include test_blender_char_studio_card_gui.py``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-char-studio-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
for _env, _sub in (
    ("ANGELO_STATE_DIR", "state"),
    ("ANGELO_CONNECTIONS_DIR", "accounts"),
    ("ANGELO_LIBRARY_DIR", "library"),
):
    os.environ.setdefault(_env, str(OUT / _sub))

from angelo_agent import product_env  # noqa: E402
import bevel_card_qa as qa  # noqa: E402
from bevel_card_qa import click, main_window, override  # noqa: E402
import qa_boot  # noqa: E402
import qa_input  # noqa: E402
import qa_plus_menu  # noqa: E402

product_env.clear("DISABLE_DEFAULT_CHAT")
REPORT = OUT / "char-studio-card-gui.json"
BASE_MESH = Path(__file__).resolve().parents[3] / "scripts" / "addons_core" / "angelo_agent" / "human_base_meshes" / "body_female_stylized.blend"

bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
bpy.context.preferences.edit.use_global_undo = True

state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, details = state["checks"], state["details"]
started = time.monotonic()


def check(name, value, detail=None):
    checks[name] = bool(value)
    if detail is not None:
        details[name] = detail
    return bool(value)


def capture(name):
    path = qa.capture(OUT, state["screenshots"], name)
    check("screenshot_" + name, path.is_file())
    return path


def card():
    from angelo_agent import card_host
    shown = card_host.active_card()
    return shown if shown is not None and shown.kind == "char_studio" else None


def redraw():
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)


def plan_text():
    drawn = qa.plan()
    if drawn is None:
        return ""
    found = []
    for op in drawn.ops:
        if op[0] in ("text", "mono") and isinstance(op[1], str):
            found.append(op[1])
        elif op[0] == "kit" and len(op) > 3 and isinstance(op[3], dict):
            for val in op[3].values():
                if isinstance(val, str):
                    found.append(val)
                elif isinstance(val, (list, tuple)):
                    for sub in val:
                        if isinstance(sub, str):
                            found.append(sub)
                        elif isinstance(sub, (list, tuple)):
                            found.extend(str(s) for s in sub if isinstance(s, str))
    return " ".join(found)


def card_rect_fits():
    drawn = qa.plan()
    if drawn is None:
        return False, "no plan"
    _area, region = qa.view3d()
    x, y, w, h = drawn.card
    ok = (x >= -1.0 and y >= -1.0 and x + w <= region.width + 1.0 and y + h <= region.height + 1.0)
    return ok, {"card": [round(v, 1) for v in drawn.card], "region": [region.width, region.height]}


def card_clear_of_overlays():
    from angelo_agent import view_overlap
    drawn = qa.plan()
    if drawn is None:
        return False, "no plan"
    area, region = qa.view3d()
    cx, cy, cw, ch = drawn.card
    hits = {}
    for kind, (ox, oy, ow, oh) in view_overlap.over(area, region):
        if cx < ox + ow - 0.5 and cx + cw > ox + 0.5 and cy < oy + oh - 0.5 and cy + ch > oy + 0.5:
            hits[kind] = [round(v, 1) for v in (ox, oy, ow, oh)]
    return not hits, {"card": [round(v, 1) for v in drawn.card], "overlaps": hits}


def _chat():
    from angelo_agent import chat_view, console, live_windows
    area = next((a for a in live_windows.areas(main_window()) if console.is_chat(a)), None)
    if area is None:
        return None, {}
    return next(r for r in area.regions if r.type == "WINDOW"), chat_view._views.get(area.session_uid, {})


def step_boot():
    import addon_utils
    if not addon_utils.check("angelo_agent")[1]:
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    return True


def step_settle():
    if not (qa_boot.started() and any(a.type == "VIEW_3D" for a in main_window().screen.areas)):
        return False
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    assert BASE_MESH.is_file(), f"Missing base mesh: {BASE_MESH}"
    with bpy.data.libraries.load(str(BASE_MESH), link=False) as (data_from, data_to):
        data_to.objects = list(data_from.objects)
    added = []
    for obj in data_to.objects:
        if obj is not None:
            bpy.context.scene.collection.objects.link(obj)
            added.append(obj)
    meshes = [o for o in added if o.type == "MESH"]
    body = max(meshes, key=lambda o: len(o.data.vertices))
    for o in bpy.context.scene.objects:
        o.select_set(False)
    body.select_set(True)
    bpy.context.view_layer.objects.active = body
    state["body_name"] = body.name
    # Ensure UV layer exists for clean textile bake preview.
    if not body.data.uv_layers:
        body.data.uv_layers.new(name="UVMap")
    with override():
        bpy.ops.view3d.view_selected()
        bpy.ops.ed.undo_push(message="Load CC0 character for Character Studio card QA")
    return True


def step_open_plus():
    region, view = _chat()
    rect = next((r for r, action, _v in view.get("hits", ()) if action == "attach"), None)
    if rect is None:
        return False
    qa_input.press(main_window(), *qa_input.chat_point(region, rect))
    state["route"] = []
    return True


def step_open_card_from_menu():
    from angelo_agent import chat_destinations
    region, view = _chat()
    kind, rect = qa_plus_menu.step(view, "popup_add_open", "char_studio", group=chat_destinations.MODEL_GROUP)
    if kind != "wait":
        state["route"].append(kind)
    details["plus_route"] = state["route"]
    if kind == "missing":
        raise AssertionError(qa_plus_menu.miss(view, "popup_add_open", "char_studio", group=chat_destinations.MODEL_GROUP))
    if kind in ("open", "back", "click"):
        qa_input.press(main_window(), *qa_input.chat_point(region, rect))
    elif kind in ("scroll", "scroll_up"):
        x, y = qa_input.chat_point(region, rect)
        for value in ("PRESS", "RELEASE"):
            main_window().event_simulate(
                type="WHEELDOWNMOUSE" if kind == "scroll" else "WHEELUPMOUSE", value=value, x=x, y=y,
            )
    return kind == "click"


def step_opened():
    shown = card()
    if shown is None or qa.plan() is None:
        return False
    redraw()
    check("plus_menu_opens_char_studio", "open" in state["route"] and state["route"][-1] == "click", state["route"])
    txt = plan_text()
    check("card_shows_title_and_mesh", "Character Studio" in txt and state["body_name"] in txt, txt[:300])
    fits, fdet = card_rect_fits()
    check("card_fits_viewport_1x", fits, fdet)
    clear, cdet = card_clear_of_overlays()
    check("card_clear_of_overlays", clear, cdet)
    capture("1-opened.png")
    click("measure")
    return True


def step_measured():
    shown = card()
    if shown is None or not shown.status:
        redraw()
        return False
    redraw()
    txt = plan_text()
    from angelo_agent import char_studio_ui
    m = (char_studio_ui._LAST_MEASURE.get("measurements") or {})
    state["measured_h"] = float(m.get("height_cm", 0.0))
    check("measure_updates_height_and_status", "cm" in txt and not shown.error, {"status": shown.status, "error": shown.error})
    check("stylized_shoulder_breadth_realistic", float(m.get("shoulder_cm", 0.0)) >= 20.0, m)
    click("frame_camera")
    redraw()
    capture("2-measured-framed.png")
    click("toggle_prop")
    return True


def step_proportions_open():
    shown = card()
    if shown is None or not shown.prop_open:
        redraw()
        return False
    redraw()
    fits, fdet = card_rect_fits()
    check("proportions_open_fits", fits, fdet)
    capture("3-proportions-open.png")
    # Clicking Apply Proportions without touching height slider MUST preserve measured height (height_dirty=False)!
    state["status_before_prop"] = shown.status
    click("apply_proportions")
    return True


def step_proportions_applied():
    shown = card()
    if shown is None or (shown.status == state.get("status_before_prop") and not shown.error):
        redraw()
        return False
    redraw()
    from angelo_agent import char_studio_ops as cops
    body = bpy.data.objects.get(state["body_name"])
    h_after = float(cops.run_char_measure(body)["measurements"]["height_cm"])
    check("apply_proportions_keeps_untouched_height", abs(h_after - state.get("measured_h", h_after)) <= 1.0 and not shown.error,
          {"before": state.get("measured_h"), "after": h_after, "status": shown.status, "error": shown.error})
    click("toggle_prop")
    click("toggle_ext")
    return True


def step_extremity_open():
    shown = card()
    if shown is None or not shown.ext_open:
        redraw()
        return False
    redraw()
    fits, fdet = card_rect_fits()
    check("extremity_open_fits", fits, fdet)
    capture("4-extremity-open.png")
    click("toggle_ext")
    click("toggle_textile")
    return True


def step_textile_open_and_bake():
    shown = card()
    if shown is None or not shown.textile_open:
        redraw()
        return False
    redraw()
    fits, fdet = card_rect_fits()
    check("textile_open_fits", fits, fdet)
    click("bake_textile")
    return True


def step_textile_baked():
    from angelo_agent.char_studio_spec import TEXTILE_PROP
    body = bpy.data.objects.get(state["body_name"])
    if body is None or body.active_material is None or TEXTILE_PROP not in body.active_material:
        redraw()
        return False
    redraw()
    check("textile_bake_created_material", True, body.active_material.name)
    click("paint_fit_map")
    return True


def step_fit_map_painted():
    body = bpy.data.objects.get(state["body_name"])
    shown = card()
    if body is None or shown is None or ("Angelo_FitMap" not in body.data.color_attributes and not shown.error):
        redraw()
        return False
    redraw()
    check("fit_map_written_from_card", "Angelo_FitMap" in body.data.color_attributes and not shown.error,
          {"attrs": list(body.data.color_attributes.keys()), "status": shown.status, "error": shown.error})
    capture("5-textile-baked.png")
    click("toggle_textile")
    return True


def step_collapse_for_scale():
    shown = card()
    if shown is None or shown.textile_open:
        redraw()
        return False
    state["prev_scale"] = bpy.context.preferences.view.ui_scale
    bpy.context.preferences.view.ui_scale = 1.5
    redraw()
    return True


def step_scaled_150():
    shown = card()
    if shown is None:
        return False
    redraw()
    fits, fdet = card_rect_fits()
    check("scale_150_fits_viewport", fits, fdet)
    capture("6-scale-150.png")
    bpy.context.preferences.view.ui_scale = state.get("prev_scale", 1.0)
    redraw()
    return True


def step_click_done():
    redraw()
    click("done")
    return True


def step_closed():
    if card() is not None:
        redraw()
        return False
    check("done_closes_card", True)
    return True


STEPS = [
    step_boot,
    step_settle,
    step_open_plus,
    step_open_card_from_menu,
    step_opened,
    step_measured,
    step_proportions_open,
    step_proportions_applied,
    step_extremity_open,
    step_textile_open_and_bake,
    step_textile_baked,
    step_fit_map_painted,
    step_collapse_for_scale,
    step_scaled_150,
    step_click_done,
    step_closed,
]


def finish(error=None):
    if "prev_scale" in state:
        try:
            bpy.context.preferences.view.ui_scale = state["prev_scale"]
        except Exception:
            pass
    if error is not None:
        state["error"] = "".join(traceback.format_exception(error))
    state["failed"] = [name for name, passed in checks.items() if not passed]
    state["success"] = error is None and bool(checks) and not state["failed"]
    state["phase"] = "complete" if error is None else state["phase"]
    state["seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=1, default=str), encoding="utf-8")
    print("ANGELO_CHAR_STUDIO_CARD_QA", "PASS" if state["success"] else "FAIL",
          json.dumps({"failed": state["failed"]}), flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    idx = state.setdefault("step", 0)
    if time.monotonic() - started > 180:
        finish(TimeoutError("stopped at %s" % STEPS[idx].__name__))
        return None
    try:
        state["phase"] = STEPS[idx].__name__
        if STEPS[idx]():
            state["step"] = idx + 1
            if state["step"] == len(STEPS):
                finish()
                return None
    except Exception as error:
        finish(error)
        return None
    return 0.4


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=1.0)
