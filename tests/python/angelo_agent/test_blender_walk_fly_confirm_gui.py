# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shift+` Walk and Fly navigation in a real window: entering and confirming with Enter keeps the new position.

Guards against the regression where `ED_view3d_distance_set` multiplied the distance delta by the
un-inverted view rotation matrix, causing the eye to jump on entering Shift+` navigation and snap
back toward the starting position when pressing Enter (`RET` / `NUMPAD_ENTER`) or clicking `LEFTMOUSE`.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import bpy
from mathutils import Vector

assert "--factory-startup" in sys.argv and not bpy.app.background
assert bpy.app.use_event_simulate, "Run with --enable-event-simulate"

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-walk-fly-qa"))
OUT.mkdir(parents=True, exist_ok=True)
bpy.context.preferences.view.show_splash = False

state = {"success": False, "phase": "boot", "checks": {}, "observed": {}, "started": time.monotonic()}
checks, observed = state["checks"], state["observed"]
ctx = {}


def write():
    (OUT / "walk-fly-confirm-gui.json").write_text(json.dumps(state, indent=2))


def find_view3d():
    window = bpy.context.window_manager.windows[0]
    area = max((a for a in window.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return window, area, region, area.spaces.active.region_3d


def redraw(window):
    with bpy.context.temp_override(window=window):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)


def eye_pos(rv3d):
    return rv3d.view_matrix.inverted().translation.copy()


def vdist(a, b):
    return float((Vector(a) - Vector(b)).length)


def vtuple(v):
    return [round(float(c), 4) for c in v]


def modals(window):
    return [getattr(op, "bl_idname", None) or getattr(op.bl_rna, "identifier", "?")
            for op in window.modal_operators]


def tick():
    try:
        if time.monotonic() - state["started"] > 90.0:
            raise TimeoutError(f"Timed out in phase {state['phase']!r}")

        window, area, region, rv3d = find_view3d()
        cx = region.x + region.width // 2
        cy = region.y + region.height // 2

        if state["phase"] == "boot":
            # Ensure a clean non-axis perspective view with non-zero view_distance.
            rv3d.view_perspective = 'PERSP'
            rv3d.view_location = Vector((0.0, 0.0, 0.0))
            rv3d.view_distance = 18.0
            redraw(window)
            window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=cx, y=cy)
            state["phase"] = "walk_enter"
            return 0.2

        # --- Case 1: Walk mode (Shift+` -> W + mouse look -> RET confirm) ---
        if state["phase"] == "walk_enter":
            redraw(window)
            bpy.context.preferences.inputs.navigation_mode = 'WALK'
            ctx["walk_start_eye"] = eye_pos(rv3d)
            ctx["walk_start_dist"] = float(rv3d.view_distance)
            window.event_simulate(type='ACCENT_GRAVE', value='PRESS', x=cx, y=cy, shift=True)
            window.event_simulate(type='ACCENT_GRAVE', value='RELEASE', x=cx, y=cy, shift=True)
            state["phase"] = "walk_move"
            return 0.2

        if state["phase"] == "walk_move":
            redraw(window)
            enter_eye = eye_pos(rv3d)
            enter_jump = vdist(enter_eye, ctx["walk_start_eye"])
            observed["walk_enter_modals"] = modals(window)
            observed["walk_enter_jump"] = round(enter_jump, 5)
            checks["walk_started"] = "VIEW3D_OT_walk" in modals(window)
            checks["walk_no_enter_jump"] = enter_jump < 1e-2
            window.event_simulate(type='W', value='PRESS', x=cx, y=cy)
            window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=cx + 60, y=cy + 25)
            state["phase"] = "walk_confirm"
            return 0.45

        if state["phase"] == "walk_confirm":
            window.event_simulate(type='W', value='RELEASE', x=cx + 60, y=cy + 25)
            redraw(window)
            ctx["walk_moved_eye"] = eye_pos(rv3d)
            moved_dist = vdist(ctx["walk_moved_eye"], ctx["walk_start_eye"])
            observed["walk_moved_dist"] = round(moved_dist, 4)
            checks["walk_moved"] = moved_dist > 0.3
            window.event_simulate(type='RET', value='PRESS', x=cx + 60, y=cy + 25)
            window.event_simulate(type='RET', value='RELEASE', x=cx + 60, y=cy + 25)
            state["phase"] = "walk_verify"
            return 0.25

        if state["phase"] == "walk_verify":
            redraw(window)
            after_eye = eye_pos(rv3d)
            confirm_jump = vdist(after_eye, ctx["walk_moved_eye"])
            from_start = vdist(after_eye, ctx["walk_start_eye"])
            observed["walk_confirm_jump"] = round(confirm_jump, 5)
            observed["walk_after_from_start"] = round(from_start, 4)
            observed["walk_after_eye"] = vtuple(after_eye)
            checks["walk_exited_on_ret"] = "VIEW3D_OT_walk" not in modals(window)
            checks["walk_ret_keeps_new_position"] = confirm_jump < 1e-2 and from_start > 0.3
            checks["walk_restores_distance"] = math.isclose(rv3d.view_distance, ctx["walk_start_dist"], rel_tol=1e-4)
            # --- Case 2: Walk mode cancel with ESC DOES restore start position ---
            ctx["cancel_start_eye"] = eye_pos(rv3d)
            window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=cx, y=cy)
            window.event_simulate(type='ACCENT_GRAVE', value='PRESS', x=cx, y=cy, shift=True)
            window.event_simulate(type='ACCENT_GRAVE', value='RELEASE', x=cx, y=cy, shift=True)
            state["phase"] = "walk_cancel_move"
            return 0.2

        if state["phase"] == "walk_cancel_move":
            window.event_simulate(type='W', value='PRESS', x=cx, y=cy)
            state["phase"] = "walk_cancel_esc"
            return 0.4

        if state["phase"] == "walk_cancel_esc":
            window.event_simulate(type='W', value='RELEASE', x=cx, y=cy)
            window.event_simulate(type='ESC', value='PRESS', x=cx, y=cy)
            window.event_simulate(type='ESC', value='RELEASE', x=cx, y=cy)
            state["phase"] = "walk_cancel_verify"
            return 0.25

        if state["phase"] == "walk_cancel_verify":
            redraw(window)
            cancel_err = vdist(eye_pos(rv3d), ctx["cancel_start_eye"])
            observed["walk_cancel_err"] = round(cancel_err, 5)
            checks["walk_esc_restores_start"] = cancel_err < 1e-2
            # --- Case 3: Fly mode (Shift+` -> W + mouse look -> RET confirm) ---
            bpy.context.preferences.inputs.navigation_mode = 'FLY'
            ctx["fly_start_eye"] = eye_pos(rv3d)
            ctx["fly_start_dist"] = float(rv3d.view_distance)
            window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=cx, y=cy)
            window.event_simulate(type='ACCENT_GRAVE', value='PRESS', x=cx, y=cy, shift=True)
            window.event_simulate(type='ACCENT_GRAVE', value='RELEASE', x=cx, y=cy, shift=True)
            state["phase"] = "fly_move"
            return 0.2

        if state["phase"] == "fly_move":
            redraw(window)
            enter_jump = vdist(eye_pos(rv3d), ctx["fly_start_eye"])
            observed["fly_enter_jump"] = round(enter_jump, 5)
            checks["fly_started"] = "VIEW3D_OT_fly" in modals(window)
            checks["fly_no_enter_jump"] = enter_jump < 1e-2
            window.event_simulate(type='W', value='PRESS', x=cx, y=cy)
            window.event_simulate(type='W', value='RELEASE', x=cx, y=cy)
            window.event_simulate(type='W', value='PRESS', x=cx, y=cy)
            window.event_simulate(type='W', value='RELEASE', x=cx, y=cy)
            window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=cx + 50, y=cy + 20)
            state["phase"] = "fly_confirm"
            return 0.5

        if state["phase"] == "fly_confirm":
            redraw(window)
            ctx["fly_moved_eye"] = eye_pos(rv3d)
            moved_dist = vdist(ctx["fly_moved_eye"], ctx["fly_start_eye"])
            observed["fly_moved_dist"] = round(moved_dist, 4)
            checks["fly_moved"] = moved_dist > 0.2
            window.event_simulate(type='RET', value='PRESS', x=cx + 50, y=cy + 20)
            window.event_simulate(type='RET', value='RELEASE', x=cx + 50, y=cy + 20)
            state["phase"] = "fly_verify"
            return 0.25

        if state["phase"] == "fly_verify":
            redraw(window)
            after_eye = eye_pos(rv3d)
            confirm_jump = vdist(after_eye, ctx["fly_moved_eye"])
            from_start = vdist(after_eye, ctx["fly_start_eye"])
            observed["fly_confirm_jump"] = round(confirm_jump, 5)
            observed["fly_after_from_start"] = round(from_start, 4)
            checks["fly_exited_on_ret"] = "VIEW3D_OT_fly" not in modals(window)
            # In Fly mode, non-zero velocity can advance slightly between redraw() and RET's final flyApply().
            checks["fly_ret_keeps_new_position"] = confirm_jump < 0.15 and from_start > 0.2
            checks["fly_restores_distance"] = math.isclose(rv3d.view_distance, ctx["fly_start_dist"], rel_tol=1e-4)

            # --- Case 4: NUMPAD_ENTER confirm in Walk mode (starting from Orthographic view) ---
            bpy.context.preferences.inputs.navigation_mode = 'WALK'
            rv3d.view_perspective = 'ORTHO'
            redraw(window)
            ctx["pad_start_eye"] = eye_pos(rv3d)
            window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=cx, y=cy)
            window.event_simulate(type='ACCENT_GRAVE', value='PRESS', x=cx, y=cy, shift=True)
            window.event_simulate(type='ACCENT_GRAVE', value='RELEASE', x=cx, y=cy, shift=True)
            state["phase"] = "pad_move"
            return 0.2

        if state["phase"] == "pad_move":
            window.event_simulate(type='W', value='PRESS', x=cx, y=cy)
            state["phase"] = "pad_confirm"
            return 0.4

        if state["phase"] == "pad_confirm":
            window.event_simulate(type='W', value='RELEASE', x=cx, y=cy)
            redraw(window)
            ctx["pad_moved_eye"] = eye_pos(rv3d)
            window.event_simulate(type='NUMPAD_ENTER', value='PRESS', x=cx, y=cy)
            window.event_simulate(type='NUMPAD_ENTER', value='RELEASE', x=cx, y=cy)
            state["phase"] = "pad_verify"
            return 0.25

        if state["phase"] == "pad_verify":
            redraw(window)
            after_eye = eye_pos(rv3d)
            confirm_jump = vdist(after_eye, ctx["pad_moved_eye"])
            from_start = vdist(after_eye, ctx["pad_start_eye"])
            observed["pad_confirm_jump"] = round(confirm_jump, 5)
            checks["walk_numpad_enter_keeps_new_position"] = (
                "VIEW3D_OT_walk" not in modals(window) and confirm_jump < 1e-2 and from_start > 0.3
            )

            state["success"] = all(checks.values())
            state["phase"] = "complete"
            write()
            print("ANGELO_WALK_FLY_CONFIRM_GUI_OK" if state["success"] else "ANGELO_WALK_FLY_CONFIRM_GUI_FAILED",
                  json.dumps(sorted(k for k, v in checks.items() if not v)), flush=True)
            bpy.ops.wm.quit_blender()
            return None
    except Exception as error:
        state.update(success=False, phase="failed", error=str(error), traceback=traceback.format_exc())
        write()
        print(state["traceback"], flush=True)
        bpy.ops.wm.quit_blender()
        return None


bpy.app.timers.register(tick, first_interval=0.5)
