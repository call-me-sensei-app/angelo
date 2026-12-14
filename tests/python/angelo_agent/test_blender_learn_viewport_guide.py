# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Factory-startup Blender 5.3 integration tests for Angelo's 3D Viewport Guide Overlay System.

Verifies live in Blender 5.3 (`Angelo.app --background --factory-startup --threads 4`):
1. Registration of `angelo.learn_hair_guide` & `angelo.learn_guide_clear` with non-mutating
   `bl_options == {'REGISTER'}` (no UNDO push) and clean `load_pre` + `unregister` teardown.
2. Live `BlenderExecutor.execute("angelo_coach_guide", ...)` across all 4 scalp-fitted hair
   presets (`FRONT_BANGS`, `SIDE_LOCKS`, `BACK_LAYER`, `BRAID_PATH`) on a generated `HeroFemale`
   character head + scaled/rotated held-out head:
   - Strictly positive evaluated-depsgraph BVH scalp clearance (`min_scalp_clearance_mm > 0.0`).
   - Exact curve, ghost ribbon, and tapered braid ring counts.
   - ZERO `.blend` datablock mutation (objects, meshes, curves, materials, collections unchanged).
3. Custom `SHOW` overlay with curves, ribbons, arrows, rings, boxes, spheres, points,
   `highlight_object` bounding box callout, `steps`/`current_step`/`shortcut` HUD, and `CLEAR`.
4. Live `MEASURE_FIT` quantitative curve fit scoring: traced bang curves -> `EXCELLENT` vs
   displaced/short curve -> `NEEDS_ADJUSTMENT` with directional `worst_point_region`.
5. Interactive operators `angelo.learn_hair_guide` / `angelo.learn_guide_clear` & `HairCard`
   live Trace Guide toggle sync.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
from pathlib import Path

import bpy

WORKTREE_ADDONS = Path(__file__).resolve().parents[3] / "scripts/addons_core"
sys.path.insert(0, str(WORKTREE_ADDONS))

import eval_addon_source  # noqa: E402
from angelo_agent import (  # noqa: E402
    anime_char_ops,
    blender_tools,
    hair_card,
    learn_guide_presets as presets,
    learn_viewport_guide as vg,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.action_kernels import StagedActionContext  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background

checks = []
metrics = {}


def check(label, condition=True):
    assert condition, f"FAILED CHECK: {label}"
    checks.append(label)


def _datablock_snapshot():
    return {
        "objects": sorted(o.name for o in bpy.data.objects),
        "meshes": len(bpy.data.meshes),
        "curves": len(bpy.data.curves),
        "materials": len(bpy.data.materials),
        "collections": len(bpy.data.collections),
    }


def _ensure_registered():
    vg.register()
    if not hasattr(bpy.types, "ANGELO_OT_learn_hair_guide"):
        presets.register()


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _ensure_registered()


def _create_hero_female(name="HeroFemale", *, location=(0.0, 0.0, 0.0), rotation=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0)):
    op = validate_operation({
        "kind": "anime_character_base",
        "target": None,
        "parameters": {
            "name": name,
            "alias": name.lower(),
            "style": "GENSHIN_MEDIUM",
            "body_type": "FEMALE",
            "part": "FULL_BODY",
            "subdiv_levels": 0,
        },
    })
    ctx = StagedActionContext(bpy.context.scene, bpy.context.scene.collection)
    anime_char_ops.apply_anime_character_base(ctx, op)
    obj = bpy.data.objects[name]
    mod = obj.modifiers.new("Subsurf", "SUBSURF")
    mod.levels = 1
    mod.render_levels = 1
    obj.location = location
    obj.rotation_euler = rotation
    obj.scale = scale
    for o in bpy.context.scene.objects:
        o.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.context.view_layer.update()
    return obj


def _make_curve(name, points):
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions = "3D"
    curve.resolution_u = 12
    spline = curve.splines.new("BEZIER")
    spline.bezier_points.add(len(points) - 1)
    for bp, pt in zip(spline.bezier_points, points):
        bp.co = pt
        bp.handle_left_type = "AUTO"
        bp.handle_right_type = "AUTO"
    obj = bpy.data.objects.new(name, curve)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def main():
    _reset_scene()
    origin = eval_addon_source.verified_module_origin(vg, require_checkout_match=True)
    check("worktree_module_loaded", origin["module"].endswith("learn_viewport_guide.py"))

    # 1. Operator registration & non-mutating bl_options
    check("op_learn_hair_guide_registered", hasattr(bpy.types, "ANGELO_OT_learn_hair_guide"))
    check("op_learn_guide_clear_registered", hasattr(bpy.types, "ANGELO_OT_learn_guide_clear"))
    check("op_hair_guide_no_undo_mutation", bpy.types.ANGELO_OT_learn_hair_guide.bl_options == {"REGISTER"})
    check("op_guide_clear_no_undo_mutation", bpy.types.ANGELO_OT_learn_guide_clear.bl_options == {"REGISTER"})

    # 2. Generate HeroFemale & test all 4 Hair Trace Guide presets via BlenderExecutor
    hero = _create_hero_female("HeroFemale")
    executor = blender_tools.BlenderExecutor(bpy.context.window)
    before = _datablock_snapshot()

    expected_counts = {
        "FRONT_BANGS": (3, 1, 0),
        "SIDE_LOCKS": (2, 2, 0),
        "BACK_LAYER": (3, 1, 0),
        "BRAID_PATH": (1, 0, 8),
    }
    for preset_name, (n_curves, n_ribbons, n_rings) in expected_counts.items():
        res = executor.execute(
            "angelo_coach_guide",
            {"action": "hair_preset", "hair_preset": preset_name, "scalp_object": hero.name},
        )
        check(f"{preset_name}_active", res["active"] is True and res["preset"] == preset_name)
        check(f"{preset_name}_scalp_bound", res["scalp_object"] == hero.name and res["standalone"] is False)
        check(
            f"{preset_name}_counts",
            (res["counts"]["curves"], res["counts"]["ribbons"], res["counts"]["rings"]) == (n_curves, n_ribbons, n_rings),
        )
        clearance = res.get("min_scalp_clearance_mm")
        metrics[f"{preset_name}_clearance_mm"] = clearance
        check(f"{preset_name}_positive_clearance", clearance is not None and clearance > 0.0)
        check(f"{preset_name}_zero_blend_mutation", _datablock_snapshot() == before)

        snap = vg.active()
        check(f"{preset_name}_snap_present", snap is not None and len(snap["curves"]) == n_curves)
        if n_ribbons:
            check(
                f"{preset_name}_ribbon_geometry",
                all(len(r["verts"]) >= 20 and len(r["tris"]) >= 20 for r in snap["ribbons"]),
            )
        if n_rings:
            radii = [r["radius"] for r in snap["rings"]]
            check(f"{preset_name}_rings_tapered", radii[0] > radii[-1] and all(r > 0.005 for r in radii))

    # 3. Scaled & rotated held-out head keeps positive clearance
    scaled_hero = _create_hero_female(
        "HeroFemale_Scaled",
        location=(0.8, 0.2, 0.0),
        rotation=(0.0, 0.0, math.radians(32.0)),
        scale=(1.35, 1.35, 1.35),
    )
    res_scaled = executor.execute(
        "angelo_coach_guide",
        {"action": "HAIR_PRESET", "hair_preset": "FRONT_BANGS", "scalp_object": scaled_hero.name},
    )
    metrics["scaled_bangs_clearance_mm"] = res_scaled.get("min_scalp_clearance_mm")
    check("scaled_head_positive_clearance", (res_scaled.get("min_scalp_clearance_mm") or 0.0) > 0.0)

    # 4. Custom SHOW with all shape families, highlight_object bbox, steps/shortcut, and CLEAR
    before_show = _datablock_snapshot()
    res_show = executor.execute(
        "angelo_coach_guide",
        {
            "action": "SHOW",
            "title": "Trace & Highlight Check",
            "hint": "Press E to extrude upward along the arrow",
            "steps": ["Select face", "Extrude up", "Bevel rim"],
            "current_step": 2,
            "shortcut": "E",
            "color": "AMBER",
            "highlight_object": hero.name,
            "curves": [{"points": [[0, -0.1, 1.4], [0, -0.12, 1.5], [0, -0.1, 1.6]], "label": "1"}],
            "arrows": [{"start": [0, 0, 1.65], "end": [0, 0, 1.85], "label": "Up"}],
            "rings": [{"center": [0, 0, 1.55], "normal": [0, 0, 1], "radius": 0.12, "label": "Crown"}],
            "boxes": [{"center": [0, 0, 1.5], "size": [0.22, 0.22, 0.26], "label": "HeadBox"}],
            "spheres": [{"center": [0, 0, 1.48], "radius": 0.04, "label": "Pivot"}],
            "points": [{"location": [0.2, -0.4, 1.6], "label": "KeyLight"}],
        },
    )
    check("show_active_and_hud", res_show["active"] and res_show["current_step"] == 2 and res_show["shortcut"] == "E")
    check("show_zero_blend_mutation", _datablock_snapshot() == before_show)
    bbox_edges = vg._object_bbox_edges(bpy.context.scene, hero.name)
    check("highlight_object_bbox_edges", len(bbox_edges) == 24)

    res_clear = executor.execute("angelo_coach_guide", {"action": "CLEAR"})
    check("clear_tool_resets_active", res_clear["active"] is False and vg.active() is None)

    # 5. Quantitative MEASURE_FIT live test on HeroFemale FRONT_BANGS
    executor.execute(
        "angelo_coach_guide",
        {"action": "HAIR_PRESET", "hair_preset": "FRONT_BANGS", "scalp_object": hero.name},
    )
    bangs_snap = vg.active()
    traced_objs = [
        _make_curve(f"TracedBang_{i}", c["points"])
        for i, c in enumerate(bangs_snap["curves"], 1)
    ]
    for o in bpy.context.scene.objects:
        o.select_set(False)
    for o in traced_objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = traced_objs[0]
    bpy.context.view_layer.update()

    fit_good = executor.execute("angelo_coach_guide", {"action": "MEASURE_FIT"})
    metrics["fit_good"] = fit_good
    check("measure_fit_exact_ok", fit_good["ok"] is True)
    check("measure_fit_exact_grade", fit_good["fit_grade"] == "EXCELLENT")
    check("measure_fit_exact_low_error", fit_good["mean_error_mm"] < 4.0 and fit_good["coverage_ratio"] >= 0.90)

    multi_data = bpy.data.curves.new("TracedBangMulti", type="CURVE")
    multi_data.dimensions = "3D"
    for c in bangs_snap["curves"]:
        sp = multi_data.splines.new("POLY")
        pts = c["points"]
        sp.points.add(len(pts) - 1)
        for i, p in enumerate(pts):
            sp.points[i].co = (p[0] + 0.002, p[1] - 0.002, p[2] + 0.001, 1.0)
    multi_obj = bpy.data.objects.new("TracedBangMulti", multi_data)
    bpy.context.scene.collection.objects.link(multi_obj)
    bpy.context.view_layer.update()
    fit_multi = executor.execute("angelo_coach_guide", {"action": "MEASURE_FIT", "object_name": multi_obj.name})
    metrics["fit_multi"] = fit_multi
    check("measure_fit_multi_spline_ok", fit_multi["ok"] is True and fit_multi["fit_grade"] == "EXCELLENT")
    check("measure_fit_multi_spline_coverage", fit_multi["mean_error_mm"] < 5.0 and fit_multi["coverage_ratio"] >= 0.95)

    bad_pts = [(p[0], p[1] - 0.065, p[2]) for p in bangs_snap["curves"][0]["points"][:6]]
    bad_curve = _make_curve("ShiftedBang", bad_pts)
    fit_bad = executor.execute("angelo_coach_guide", {"action": "MEASURE_FIT", "object_name": bad_curve.name})
    metrics["fit_bad"] = fit_bad
    check("measure_fit_bad_ok", fit_bad["ok"] is True)
    check("measure_fit_bad_high_error", fit_bad["mean_error_mm"] > 40.0 and fit_bad["fit_grade"] == "NEEDS_ADJUSTMENT")
    check("measure_fit_bad_region_named", "curve" in fit_bad["worst_point_region"])

    # 6. Operators + HairCard live Trace Guide toggle
    check("op_set_bangs", bpy.ops.angelo.learn_hair_guide(preset="FRONT_BANGS", scalp_object=hero.name) == {"FINISHED"})
    check("op_active_bangs", vg.active_preset() == "FRONT_BANGS")
    check("op_set_off", bpy.ops.angelo.learn_hair_guide(preset="OFF") == {"FINISHED"})
    check("op_cleared_off", vg.active() is None)
    check("op_set_braid", bpy.ops.angelo.learn_hair_guide(preset="BRAID_PATH", scalp_object=hero.name) == {"FINISHED"})
    check("op_clear_cmd", bpy.ops.angelo.learn_guide_clear() == {"FINISHED"} and vg.active() is None)

    class _LiveCardSource:
        def snapshot(self):
            return hair_card.Snapshot(names=(hero.name,), mesh_count=1)

        def apply(self, action, options, host):
            return (True, "ok")

    class _DummyHost:
        def window(self):
            return bpy.context.window

        def redraw(self):
            pass

        def close(self, reason):
            pass

    for o in bpy.context.scene.objects:
        o.select_set(False)
    hero.select_set(True)
    bpy.context.view_layer.objects.active = hero
    card = hair_card.HairCard(_LiveCardSource())
    card.act("trace_guide", "BACK_LAYER", _DummyHost())
    check("hair_card_live_activates_guide", vg.active_preset() == "BACK_LAYER")
    check("hair_card_reads_active_preset", card._current_trace_guide() == "BACK_LAYER")
    card.act("trace_guide", "OFF", _DummyHost())
    check("hair_card_live_clears_guide", vg.active() is None and card._current_trace_guide() == "OFF")

    # 7. load_pre teardown clears active guide automatically
    executor.execute("angelo_coach_guide", {"action": "HAIR_PRESET", "hair_preset": "FRONT_BANGS", "scalp_object": hero.name})
    check("before_load_pre_active", vg.active() is not None)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    check("load_pre_cleared_active_guide", vg.active() is None)

    # 8. unregister teardown clears state & draw handles cleanly, then re-register
    _ensure_registered()
    vg.show(title="Teardown test", points=[(0, 0, 1)])
    check("before_unregister_active", vg.active() is not None)
    presets.unregister()
    vg.unregister()
    check("unregister_cleared_guide", vg.active() is None)
    check("unregister_removed_handles", vg._HANDLES["view"] is None and vg._HANDLES["pixel"] is None)
    _ensure_registered()

    print(json.dumps({"ok": True, "checks": len(checks), "metrics": metrics}, indent=2))
    print("ANGELO_LEARN_VIEWPORT_GUIDE_TEST_OK")


if __name__ == "__main__":
    main()
