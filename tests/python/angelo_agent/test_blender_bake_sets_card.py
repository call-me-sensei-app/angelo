# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Bake Maps card on several low and high pieces, by real clicks (doc/angelo/long_jobs.rst: "Many pieces high to
low", "One texture set for several objects", "Mesh maps").

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account or
network. Two pieces (Crate_low/Crate_high, Ball_low/Ball_high) are selected: the card offers High to low and, clicked,
says the pairs it read from the names; One Texture Set for All and the Curvature checkbox are clicked; Bake starts one
job that ends with one set of files holding both pieces (a Curvature map among them) and one baked material; Use Baked
Material assigns it to both low pieces and to nothing else. The screenshots (compose, done) are the GUI proof.

Run through ``run_native_suites.py --gui --include test_blender_bake_sets_card``; check ``bake-sets-card.json``.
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
import numpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit  # noqa: E402
import qa_waits  # noqa: E402  (the runner's --timeout-scale and machine factor)
product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-bake-sets-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "bake-sets-card.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()
LOWS = ["Crate_low", "Ball_low"]


def window():
    return bpy.context.window_manager.windows[0]


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def press(x, y):
    import qa_input
    qa_input.press(window(), x, y)


def card_hit(action, value=None):
    from angelo_agent import card_host
    active = card_host._active
    if active is None or active.plan is None:
        return None
    area = next(a for a in window().screen.areas if a.session_uid == active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    for rect, name, found in reversed(active.plan.hits):
        if name == action and (value is None or found == value):
            return qa_hit.point(qa_hit.PIXELS, region, rect)
    return None


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def material(name, colour):
    made = bpy.data.materials.new(name)
    made.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (*colour, 1.0)
    return made


def into_half(obj, left):
    data = obj.data.uv_layers.active.data
    uv = numpy.empty(len(data) * 2, dtype=numpy.float32)
    data.foreach_get("uv", uv)
    uv = uv.reshape(-1, 2)
    uv[:, 0] = uv[:, 0] * 0.48 + (0.01 if left else 0.51)
    data.foreach_set("uv", uv.ravel())


def build_scene():
    for obj in [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]:
        bpy.data.objects.remove(obj)
    made = {}
    for name, add, location in (("Crate_low", "cube", -3.0), ("Crate_high", "cube", -3.0),
                                ("Ball_low", "sphere", 3.0), ("Ball_high", "sphere", 3.0)):
        if add == "cube":
            bpy.ops.mesh.primitive_cube_add(size=2.0, location=(location, 0.0, 0.0))
        else:
            bpy.ops.mesh.primitive_uv_sphere_add(radius=1.0 if "low" in name else 1.03, location=(location, 0.0, 0.0),
                                                 segments=24 if "low" in name else 64,
                                                 ring_count=12 if "low" in name else 32)
        made[name] = bpy.context.active_object
        made[name].name = name
    bevel = made["Crate_high"].modifiers.new("Bevel", "BEVEL")
    bevel.width, bevel.segments = 0.12, 3
    made["Crate_high"].data.materials.append(material("Paint", (0.7, 0.12, 0.05)))
    made["Ball_high"].data.materials.append(material("Rubber", (0.05, 0.15, 0.7)))
    for low in LOWS:
        made[low].data.materials.append(bpy.data.materials.new(low + " own"))
    into_half(made["Crate_low"], True)
    into_half(made["Ball_low"], False)
    bpy.ops.object.select_all(action='DESELECT')
    for obj in made.values():
        obj.select_set(True)
    bpy.context.view_layer.objects.active = made["Crate_low"]
    return made


def record():
    from angelo_agent import card_host, job_ui
    card = card_host.active_card()
    return job_ui.manager().record(card.job) if card is not None and getattr(card, "job", None) else None


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_BAKE_SETS_CARD", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


# Each click waits for the card to be drawn again; (phase, action, value, next phase).
CLICKS = [("high", "mode", "high", "atlas"), ("atlas", "atlas", None, "mesh"), ("mesh", "mesh", "CURVATURE", "size"),
          ("size", "size", "1024", "compose")]


def tick():
    from angelo_agent import card_host, director
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 600 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            build_scene()
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.bake_maps()   # The + menu row's operator (its row: test_blender_bake_maps_job).
            state["phase"] = "card"
            return .5
        if phase == "card":
            if not wait(phase, lambda: card_host.is_active("bake_maps") and card_host._active.plan is not None):
                return .2
            card = card_host.active_card()
            checks["the_card_reads_pairs_from_the_names"] = card.pairs == [("Crate_low", ["Crate_high"]),
                                                                          ("Ball_low", ["Ball_high"])]
            state["phase"] = "high"
            return .3
        for name, action, value, after in CLICKS:
            if phase == name:
                if not wait(phase, lambda: card_hit(action, value) is not None):
                    return .2
                press(*card_hit(action, value))
                state["phase"] = after
                return .5
        if phase == "compose":
            card = card_host.active_card()
            checks["the_clicks_set_the_card"] = (card.high_to_low, card.atlas, card.mesh, card.size) == (
                True, True, {"CURVATURE"}, 1024)
            checks["the_card_bakes_onto_the_low_pieces"] = card.aimed() == LOWS
            capture("bake-sets-card-1-compose.png")
            press(*card_hit("bake"))
            state["phase"] = "running"
            return .3
        if phase == "running":
            current = record()
            if current is None or current["status"] not in {"done", "failed", "cancelled", "interrupted"}:
                wait(phase, lambda: False, limit=480)
                return .2
            state["measured"]["record"] = {key: current[key] for key in ("status", "reason", "receipt")}
            state["record"] = current
            state["phase"] = "done"
            return .8
        if phase == "done":
            current = state["record"]
            receipt = current.get("receipt") or {}
            outputs = receipt.get("outputs", [])
            checks["the_job_is_done"] = current["status"] == "done"
            checks["one_set_holds_both_pieces"] = bool(outputs) and all(
                entry.get("targets") == LOWS for entry in outputs)
            checks["a_curvature_map_is_written"] = any(entry["map"] == "Curvature" for entry in outputs)
            made = receipt.get("materials") or []
            checks["one_baked_material"] = len(made) == 2 and isinstance(made[0], str) and made[0] == made[1]
            capture("bake-sets-card-2-done.png")
            if not wait(phase, lambda: card_hit("use") is not None):
                return .2
            press(*card_hit("use"))
            state["phase"] = "used"
            return .6
        if phase == "used":
            made = state["record"]["receipt"]["materials"][0]
            assigned = {obj.name: [slot.material.name for slot in obj.material_slots]
                        for obj in bpy.context.scene.objects if obj.type == "MESH"}
            state["measured"]["assigned"] = assigned
            checks["use_assigns_it_to_both_low_pieces_only"] = all(assigned[low] == [made] for low in LOWS) and all(
                made not in names for name, names in assigned.items() if name not in LOWS)
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
