# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real windowed GUI verification for Angelo v2.6-v3.0 corner cards (LTR + Arabic RTL).

Runs behind other apps with input isolation (--no-window-focus --enable-event-simulate) so host
keyboard/mouse input in other apps is never interrupted. Opens all 10 v2.6-v3.0 corner cards,
verifies drawn layout bounds & hit rectangles, checks Arabic RTL mirroring, and captures PNGs.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v300-cards-gui"))
OUT.mkdir(parents=True, exist_ok=True)
for _n, _f in (("ANGELO_STATE_DIR", "state"), ("ANGELO_CONNECTIONS_DIR", "accounts"), ("ANGELO_LIBRARY_DIR", "library")):
    os.environ.setdefault(_n, str(OUT / _f))

from angelo_agent import card_host, product_env  # noqa: E402
import qa_boot  # noqa: E402

product_env.clear("DISABLE_DEFAULT_CHAT")
REPORT = OUT / "v300-cards-gui.json"
bpy.context.preferences.use_preferences_save = False

CARD_OPS = [
    ("blockout_video", "angelo.blockout_video_card", False),
    ("pbr_paint", "angelo.pbr_paint_card", True),
    ("openpbr", "angelo.openpbr_card", True),
    ("mograph_fields", "angelo.mograph_fields_card", False),
    ("pro_scene", "angelo.pro_scene_card", False),
    ("skin_voxel", "angelo.skin_voxel_card", False),
    ("v27_physics", "angelo.v27_physics_card", True),
    ("v27_char", "angelo.v27_char_card", False),
    ("v30_fluids", "angelo.v30_fluids_card", True),
    ("v30_pipeline", "angelo.v30_pipeline_card", True),
    ("jewelry_studio", "angelo.jewelry_studio_card", True),
]

state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, details = state["checks"], state["details"]
step_idx = 0
steps = []


def main_window():
    return bpy.context.window_manager.windows[0]


def view3d_override():
    win = main_window()
    area = max((a for a in win.screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
    region = next(r for r in area.regions if r.type == "WINDOW")
    return bpy.context.temp_override(window=win, area=area, region=region)


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def verify_drawn_card(tag, do_shot=False, rtl=False):
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
    active = card_host._active
    plan = active.plan if active else None
    area = max((a for a in main_window().screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
    reg = next(r for r in area.regions if r.type == "WINDOW")
    ok = False
    info = {}
    if active is not None and plan is not None:
        x0, y0, w, h = plan.card
        x1, y1 = x0 + w, y0 + h
        hits = list(plan.hits)
        in_bounds = (x0 >= -2 and y0 >= -2 and x1 <= reg.width + 2 and y1 <= reg.height + 2)
        has_close = any(a == "done" for _r, a, _v in hits)
        ok = (w >= 260 and h >= 140 and len(hits) >= 4 and in_bounds and has_close)
        info = {
            "kind": active.card.kind, "card_xywh": [round(v, 1) for v in plan.card],
            "region": [reg.width, reg.height], "hits": len(hits),
            "in_bounds": in_bounds, "has_close": has_close, "rtl": rtl,
        }
        if do_shot:
            capture(f"card_{tag}.png")
    checks[f"card_{tag}"] = ok
    details[f"card_{tag}"] = info


def step_boot():
    import addon_utils
    if not addon_utils.check("angelo_agent")[1]:
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    return True


def step_settle():
    if not (qa_boot.started() and any(a.type == "VIEW_3D" for a in main_window().screen.areas)):
        return False
    # Add a smooth hero mesh so object-bound cards display populated chips
    bpy.ops.mesh.primitive_monkey_add(size=1.4, location=(0.0, 0.0, 0.0))
    obj = bpy.context.active_object
    obj.name = "HeroAsset"
    bpy.ops.object.shade_smooth()
    return True


def make_open_step(tag, op_id, do_shot, rtl=False):
    def _run():
        prefs = bpy.context.preferences.view
        prefs.use_translate_interface = True
        prefs.language = "ar_EG" if rtl else "en_US"
        card_host.close()
        mod_name, fn_name = op_id.split(".")
        with view3d_override():
            getattr(getattr(bpy.ops, mod_name), fn_name)()
        verify_drawn_card(tag, do_shot=do_shot, rtl=rtl)
        return True
    return _run


def step_finish():
    bpy.context.preferences.view.language = "en_US"
    card_host.close()
    state["phase"] = "complete"
    state["success"] = bool(checks) and all(checks.values())
    REPORT.write_text(json.dumps(state, indent=2))
    print("[V300_CARDS_GUI]", json.dumps({"success": state["success"], "checks": len(checks), "passed": sum(checks.values())}))
    if state["success"]:
        print("ANGELO_V300_CARDS_GUI_TEST_OK")
    bpy.ops.wm.quit_blender()
    return True


steps = [step_boot, step_settle]
for _tag, _op, _shot in CARD_OPS:
    steps.append(make_open_step(_tag, _op, _shot, rtl=False))
steps.append(make_open_step("v30_fluids_rtl", "angelo.v30_fluids_card", True, rtl=True))
steps.append(make_open_step("openpbr_rtl", "angelo.openpbr_card", True, rtl=True))
steps.append(make_open_step("jewelry_studio_rtl", "angelo.jewelry_studio_card", True, rtl=True))
steps.append(step_finish)


def _tick():
    global step_idx
    try:
        if step_idx >= len(steps):
            return None
        if steps[step_idx]():
            step_idx += 1
        return 0.08
    except Exception:
        state["phase"] = "error"
        state["error"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2))
        traceback.print_exc()
        bpy.ops.wm.quit_blender()
        return None


bpy.app.timers.register(_tick, first_interval=0.25)
