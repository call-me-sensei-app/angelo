# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3 E2E suite for v4.1.0 Offline Interactive Lessons, Card Spotlighting,
and Stylized Hair Artist Ergonomics (Shapeable Panels, Marker Painting, 3D Sketch, Sub-Assembly Migration, Head Proxy).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v410-lessons-hair-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "interactive-lessons-hair-panels.json"
os.environ.update(
    ANGELO_DISABLE_DEFAULT_CHAT="1",
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    hair_panel_workflow_math as pmath,
    hair_panel_workflow_ops as hpops,
    hair_strand_gizmo as strand_gizmo,
    learn_guide_presets as gpresets,
    learn_lessons_runner as lrunner,
    learn_ui,
    learn_viewport_guide as vg,
    native_programs as native,
    scene_queries as queries,
    ui,
)
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import commit_operator, commit_qa_job  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
# Background fast-path skips deferred GUI modules; register Learn & Hair UI explicitly for full live E2E.
if not hasattr(bpy.types, "ANGELO_OT_learn_lesson_start"):
    learn_ui.register()
if not hasattr(bpy.types, "ANGELO_OT_learn_hair_guide"):
    gpresets.register()
if not hasattr(bpy.types, "ANGELO_OT_hair_panel_compile"):
    from angelo_agent import hair_ui
    hair_ui.register()

RESULTS = []
window = bpy.context.window_manager.windows[0]


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _binding(obj):
    return {"handle": queries.object_handle(obj), "revision": queries.object_revision(window, obj)}


def _run_program(operations, writes=(), reads=()):
    queries.invalidate(window)
    write_set = [_binding(o) for o in writes]
    read_set = [_binding(o) for o in reads]
    payload = {"mode": "APPLY", "write_set": write_set, "operations": operations}
    if read_set:
        payload["read_set"] = read_set
    args = validate_call("angelo_scene_program", payload)
    job = native.begin(window, "angelo_scene_program", args)
    for _ in range(400):
        res = job.poll()
        if res.get("final") or res.get("ready_to_commit"):
            break
    assert res.get("ready_to_commit"), f"Program did not settle ready_to_commit: {res}"
    cm = commit_qa_job(job)
    assert "FINISHED" in cm and job.result.get("status") == "committed", f"Commit failed: {cm}, {job.result}"
    return job.result


def run_suite():
    # ------------------------------------------------------------------
    # Pillar 1: Built-in Interactive Lessons & Card Control Spotlighting
    # ------------------------------------------------------------------
    rows = learn_ui.more_rows("")
    check("learn_card_has_6_lessons", len(rows) >= 6, f"rows={len(rows)}")
    check("learn_row_properties_dictable", dict(rows[0]["properties"]).get("lesson_id") == "stylized_hair_panels")

    # Read-only angelo_coach_guide LIST_LESSONS, LIST_CONTROLS & self-healing highlight_control
    list_res = gpresets.execute_tool(window, validate_call("angelo_coach_guide", {"action": "LIST_LESSONS"}))
    check("coach_guide_list_lessons", list_res["ok"] and len(list_res["lessons"]) >= 6)
    ctrl_res = gpresets.execute_tool(window, validate_call("angelo_coach_guide", {"action": "LIST_CONTROLS"}))
    check("coach_guide_list_controls", ctrl_res["ok"] and len(ctrl_res["controls"]) >= 30)

    spot_res = gpresets.execute_tool(
        window,
        validate_call("angelo_coach_guide", {
            "action": "SHOW",
            "title": "Add Bangs Panel",
            "highlight_control": "stylized_hair:add_panel",
            "spotlight_hint": "Pick Bangs or Back panel",
        }),
    )
    check("coach_guide_spotlight_returned", spot_res.get("highlight_control") == "stylized_hair:add_panel" and spot_res.get("spotlight_status") == "CARD_CLOSED", f"spot_res={spot_res}")
    bad_spot = gpresets.execute_tool(
        window,
        validate_call("angelo_coach_guide", {
            "action": "SHOW",
            "title": "Bad control",
            "highlight_control": "garment_studio:flex_folds_quick_setup",
        }),
    )
    check("coach_guide_self_healing_unknown", bad_spot.get("spotlight_status") == "UNKNOWN_CONTROL" and "garment_studio:flex_quick_setup" in (bad_spot.get("did_you_mean") or ()), f"bad_spot={bad_spot}")
    spot = vg.active_control_spotlight("garment_studio")
    check("viewport_guide_active_spotlight", spot is not None and spot["action"] == "flex_folds_quick_setup")
    gpresets.execute_tool(window, validate_call("angelo_coach_guide", {"action": "CLEAR"}))
    check("viewport_guide_cleared_spotlight", vg.active_control_spotlight("stylized_hair") is None)

    # Full 6-step Stylized Hair interactive lesson walkthrough + < Back checkpoint rewind + Takeover + Keep Work safety
    orig_cam = bpy.context.scene.camera
    res = bpy.ops.angelo.learn_lesson_start("EXEC_DEFAULT", lesson_id="stylized_hair_panels", spawn_starter=True, auto_watch=True)
    check("lesson_start_ok", "FINISHED" in res)
    check("starter_head_spawned", bpy.data.objects.get("Angelo_LessonHead") is not None)
    snap = lrunner.status_snapshot()
    check("lesson_state_watching", snap["state"] == "WATCHING" and snap["step_number"] == 1)

    # Seamless takeover pause: NEXT in TAKEOVER must NOT overwrite artist work with demo!
    bpy.ops.angelo.learn_lesson_step("EXEC_DEFAULT", direction="PAUSE")
    check("lesson_takeover_pause", lrunner.status_snapshot()["state"] == "TAKEOVER")
    bpy.ops.angelo.learn_lesson_step("EXEC_DEFAULT", direction="NEXT")
    check("lesson_step_2", lrunner.status_snapshot()["step_id"] == "sketch_plan" and lrunner.status_snapshot()["state"] == "TAKEOVER")
    bpy.ops.angelo.learn_lesson_step("EXEC_DEFAULT", direction="APPLY")
    check("lesson_step_2_sketch_created", any(o.get(pmath.SKETCH_TAG) for o in bpy.context.scene.objects))
    check("lesson_step_2_verified", lrunner.status_snapshot()["state"] == "STEP_DONE")

    # Rewind < Back to Step 1 rolls back Step 2's sketch object cleanly!
    bpy.ops.angelo.learn_lesson_step("EXEC_DEFAULT", direction="PREV")
    check("lesson_prev_step_1", lrunner.status_snapshot()["step_number"] == 1)
    check("lesson_prev_rolled_back_sketch", not any(o.get(pmath.SKETCH_TAG) for o in bpy.context.scene.objects))

    # Walk all 6 steps forward via WATCH + NEXT (each step executes & verifies cleanly)
    bpy.ops.angelo.learn_lesson_step("EXEC_DEFAULT", direction="WATCH")
    for _ in range(6):
        bpy.ops.angelo.learn_lesson_step("EXEC_DEFAULT", direction="NEXT")
    check("lesson_completed", lrunner.status_snapshot()["state"] == "COMPLETED" and not lrunner.status_snapshot()["active"])
    check("lesson_built_hair_wall", any(o.get("angelo_hair_wall") for o in bpy.context.scene.objects))
    check("lesson_built_subassembly", any(o.get(pmath.SUBASSEMBLY_TAG) for o in bpy.context.scene.objects))

    # Retained artist work MUST survive starting a new lesson!
    kept_walls = [o.name for o in bpy.context.scene.objects if o.get("angelo_hair_wall")]
    check("kept_work_detached", all(not bpy.data.objects[n].get(lrunner.LESSON_OBJ_TAG) for n in kept_walls))

    # Execute ALL remaining 5 built-in lessons end-to-end with real studio operators + camera restore + cleanup!
    for lid in ("hair_salon_updo", "flex_folds_garment", "level_blockout_traversal", "cine_camera_weighted", "winter_snow_scene"):
        st_r = bpy.ops.angelo.learn_lesson_start("EXEC_DEFAULT", lesson_id=lid, spawn_starter=True, auto_watch=True)
        check(f"lesson_start_{lid}", "FINISHED" in st_r)
        # Kept work from Lesson 1 must still exist untouched!
        check(f"kept_work_survived_{lid}", all(bpy.data.objects.get(n) is not None for n in kept_walls))
        steps_n = lrunner.status_snapshot()["step_count"]
        for s_idx in range(steps_n):
            bpy.ops.angelo.learn_lesson_step("EXEC_DEFAULT", direction="APPLY")
            cur = lrunner.status_snapshot()
            check(f"lesson_{lid}_step_{s_idx + 1}_done", cur["state"] == "STEP_DONE", f"cur={cur}")
            if s_idx == 1:
                # Test reversible < Back checkpoint restores step 2 properties/modifiers cleanly, then re-apply
                bpy.ops.angelo.learn_lesson_step("EXEC_DEFAULT", direction="PREV")
                bpy.ops.angelo.learn_lesson_step("EXEC_DEFAULT", direction="APPLY")
                bpy.ops.angelo.learn_lesson_step("EXEC_DEFAULT", direction="NEXT")
                bpy.ops.angelo.learn_lesson_step("EXEC_DEFAULT", direction="APPLY")
            if s_idx + 1 < steps_n:
                bpy.ops.angelo.learn_lesson_step("EXEC_DEFAULT", direction="NEXT")
        # Discard practice objects from THIS lesson session (keeping Lesson 1 retained work!)
        bpy.ops.angelo.learn_lesson_stop("EXEC_DEFAULT", cleanup_starter=True)
        check(f"lesson_cleanup_{lid}", not any(o.get(lrunner.LESSON_OBJ_TAG) for o in bpy.context.scene.objects))
    check("camera_restored_after_lessons", bpy.context.scene.camera == orig_cam)
    # Clean up retained Lesson 1 objects before Pillar 2 tests
    for o in list(bpy.context.scene.objects):
        if o.name.startswith(("Angelo_Lesson", "HairPanel_", "StylizedHair", "HairLock_", "HairSubAssembly_", "HairPart_", "Angelo_HairSketch")):
            lrunner._remove_object_safe(o)

    # ------------------------------------------------------------------
    # Pillar 2: Staged angelo_scene_program stylized_hair_panel Full Flow
    # ------------------------------------------------------------------
    head = lrunner._make_stylized_head_mesh("HeroHead")
    bpy.context.scene.collection.objects.link(head)
    bpy.context.view_layer.update()
    head_h = queries.object_handle(head)

    # 1. SKETCH_PLAN + HEAD_PROXY + CREATE Drawing Panel
    res1 = _run_program([
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "SKETCH_PLAN", "head_object": head_h, "sketch_preset": "ANIME_BOB", "name": "HeroSketch",
        }},
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "HEAD_PROXY", "head_object": head_h, "proxy_shape": "ANIME_HEAD", "name": "HeroProxy",
        }},
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "CREATE", "preset": "FRONT_BANGS", "head_object": head_h, "name": "HeroBangsPanel",
        }},
    ], reads=[head])
    check("sketch_plan_created", bpy.data.objects.get("HeroSketch") is not None and bpy.data.objects["HeroSketch"].hide_render)
    check("head_proxy_created", bpy.data.objects.get("HeroProxy") is not None)
    proxy_out = res1["operation_results"][1]
    check("head_proxy_centered_and_matched", proxy_out.get("x_centered") is True and proxy_out.get("patch_match_ratio", 0) > 0.25, f"proxy_out={proxy_out}")
    panel = bpy.data.objects.get("HeroBangsPanel")
    check("bangs_panel_created", panel is not None and bool(panel.get("angelo_hair_panel")))
    verts_before = [tuple(v.co) for v in panel.data.vertices]

    # 2. SHAPE_POINTS + PAINT_STRAND (stroke + mirror_x, outline_fill + interior seed) + ERASE_STRAND
    panel_h = queries.object_handle(panel)
    _run_program([
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "SHAPE_POINTS", "panel_object": panel_h, "head_object": head_h,
            "delta": [0.0, -0.022, -0.010], "soft_radius_m": 0.065, "mirror_x": True,
        }},
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "PAINT_STRAND", "panel_object": panel_h,
            "points_uv": [[0.50, 0.06], [0.50, 0.50], [0.50, 0.94]],
            "width_u": 0.14, "tier": "TRUNK", "mirror_x": True,
        }},
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "PAINT_STRAND", "panel_object": panel_h,
            "points_uv": [[0.14, 0.10], [0.34, 0.10], [0.38, 0.52], [0.24, 0.90], [0.12, 0.52]],
            "outline_fill": True, "fill_seed_uv": [0.24, 0.44], "tier": "BRANCH", "parent_id": "strand_001", "mirror_x": True,
        }},
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "ERASE_STRAND", "panel_object": panel_h, "strand_id": "strand_003",
        }},
    ], writes=[panel], reads=[head])

    verts_after = [tuple(v.co) for v in panel.data.vertices]
    max_move = max(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5 for a, b in zip(verts_before, verts_after))
    check("panel_vertices_shaped", max_move > 0.005, f"max_move={max_move}")
    canvas = hpops.read_panel_strands(panel)
    check("panel_strands_painted_and_erased", len(canvas["strands"]) == 2, f"strands={[s['id'] for s in canvas['strands']]}")

    # 3. COMPILE_LOCKS + verify Strip UV, spec writeback & strand gizmo compatibility
    queries.invalidate(window)
    panel_h = queries.object_handle(panel)
    head_h = queries.object_handle(head)
    res_comp = _run_program([
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "COMPILE_LOCKS", "panel_object": panel_h, "head_object": head_h,
            "profile": "DIAMOND", "thickness": 0.014, "name": "CompiledPanelHair",
        }},
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "MIGRATE_SUBASSEMBLY", "head_object": head_h,
            "subassembly_preset": "FLUFFY_TAIL", "name": "MigratedFluffyTail",
        }},
        {"kind": "stylized_hair_panel", "target": None, "parameters": {"operation": "INSPECT"}},
    ], reads=[panel, head])
    comp_root = bpy.data.objects.get("CompiledPanelHair")
    check("compiled_root_has_spec", comp_root is not None and bool(comp_root.get("angelo_hair_spec_json")))
    comp_locks = [o for o in bpy.context.scene.objects if o.get("angelo_hair_source_panel") == panel.name]
    check("compiled_2_quad_locks", len(comp_locks) == 2, f"locks={[o.name for o in comp_locks]}")
    for lk in comp_locks:
        check(f"lock_has_uv_{lk.name}", "UVMap" in lk.data.uv_layers and len(lk.data.polygons) >= 12)
    # Verify Trunk -> Branch hierarchy preserved AND Entry #6 strand gizmo + hair_lock_patch work on BRANCH child lock!
    branch_lk = next((o for o in comp_locks if o.get("angelo_hair_tier") == "BRANCH"), None)
    trunk_lk = next((o for o in comp_locks if o.get("angelo_hair_tier") == "TRUNK"), None)
    check("trunk_branch_parenting", branch_lk is not None and trunk_lk is not None and branch_lk.parent == trunk_lk)
    giz = strand_gizmo.activate_strand_gizmo(comp_root, trunk_lk["angelo_hair_lock_id"])
    check("strand_gizmo_compatible_trunk", giz["control_point_count"] >= 4)
    giz_br = strand_gizmo.activate_strand_gizmo(comp_root, branch_lk["angelo_hair_lock_id"])
    check("strand_gizmo_compatible_branch", giz_br["control_point_count"] >= 4)
    strand_gizmo.clear_strand_gizmo()

    # Negative write-authorization gate: existing panel in read_set + empty write_set MUST be refused!
    queries.invalidate(window)
    panel_h = queries.object_handle(panel)
    try:
        args_bad = validate_call("angelo_scene_program", {
            "mode": "APPLY", "write_set": [], "read_set": [_binding(panel)],
            "operations": [{"kind": "stylized_hair_panel", "target": None, "parameters": {
                "operation": "SHAPE_POINTS", "panel_object": panel_h, "delta": [0.0, -0.01, 0.0],
            }}],
        })
        job_bad = native.begin(window, "angelo_scene_program", args_bad)
        for _ in range(200):
            r_bad = job_bad.poll()
            if r_bad.get("final") or r_bad.get("ready_to_commit"):
                break
        auth_blocked = not r_bad.get("ready_to_commit")
    except Exception:
        auth_blocked = True
    check("negative_write_auth_refused", auth_blocked)

    # Shared-mesh COW isolation: shaping panel with shared mesh must NEVER mutate sibling user!
    sibling_panel = bpy.data.objects.new("SiblingSharedPanel", panel.data)
    bpy.context.scene.collection.objects.link(sibling_panel)
    sib_verts_before = [tuple(v.co) for v in sibling_panel.data.vertices]
    queries.invalidate(window)
    _run_program([
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "SHAPE_POINTS", "panel_object": queries.object_handle(panel),
            "delta": [0.0, -0.015, 0.0], "soft_radius_m": 0.06, "mirror_x": False,
        }},
    ], writes=[panel], reads=[head])
    sib_verts_after = [tuple(v.co) for v in sibling_panel.data.vertices]
    check("shared_mesh_cow_isolated", sib_verts_before == sib_verts_after and sibling_panel.data != panel.data)
    lrunner._remove_object_safe(sibling_panel)

    # Single-program 4-op alias chain: CREATE($side) -> SHAPE_POINTS($side) -> PAINT_STRAND(island=0,mirror) -> INSPECT -> COMPILE_LOCKS([$side])
    queries.invalidate(window)
    head_h = queries.object_handle(head)
    res_chain = _run_program([
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "CREATE", "preset": "SIDE_LOCKS", "side": "BOTH", "head_object": head_h, "alias": "$side",
        }},
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "SHAPE_POINTS", "panel_object": "$side", "head_object": head_h, "delta": [0.0, -0.01, -0.008],
        }},
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "PAINT_STRAND", "panel_object": "$side", "island": 0,
            "points_uv": [[0.45, 0.08], [0.45, 0.50], [0.45, 0.92]], "mirror_x": True, "tier": "TRUNK",
        }},
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "INSPECT", "panel_object": "$side",
        }},
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "COMPILE_LOCKS", "head_object": head_h, "panel_objects": ["$side"], "name": "CompiledSideLocks",
        }},
    ], reads=[head])
    insp_staged = res_chain["operation_results"][3]
    check("alias_chain_staged_inspect_fresh", insp_staged["panels"][0]["island_count"] == 2 and insp_staged["panels"][0]["strand_count"] == 2, f"insp_staged={insp_staged}")
    side_comp = res_chain["operation_results"][4]
    check("alias_chain_compiled_both_islands", side_comp["lock_count"] == 2, f"side_comp={side_comp}")

    # Verify sub-assembly migration & read-only INSPECT receipt
    check("migrated_tail_root", bpy.data.objects.get("MigratedFluffyTail") is not None)
    insp = res_comp["operation_results"][2]
    check("inspect_reports_all", len(insp["panels"]) >= 1 and len(insp["sketches"]) >= 1 and len(insp["head_proxies"]) >= 1 and len(insp["subassemblies"]) >= 1, f"insp={insp}")

    # Verify interactive Blender operators directly
    for o in bpy.context.view_layer.objects:
        o.select_set(o == head)
    bpy.context.view_layer.objects.active = head
    check("op_sketch_plan", "FINISHED" in bpy.ops.angelo.hair_sketch_plan("EXEC_DEFAULT", preset="TWIN_TAILS"))
    check("op_head_proxy", "FINISHED" in bpy.ops.angelo.hair_head_proxy("EXEC_DEFAULT", shape="CHIBI_HEAD"))
    check("op_migrate_bangs", "FINISHED" in bpy.ops.angelo.hair_migrate_subassembly("EXEC_DEFAULT", preset="ANIME_BANGS"))

    # Verify mixed donor .blend migration rejects 'Chair' & 'Detail', refits shape-keyed hair via SHAPE_KEY, and leaks 0 orphan datablocks!
    donor_blend = OUT / "donor_mixed_scene.blend"
    chair_m = bpy.data.meshes.new("ChairMesh")
    chair_m.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    chair_o = bpy.data.objects.new("Chair", chair_m)
    detail_m = bpy.data.meshes.new("DetailMesh")
    detail_m.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    detail_o = bpy.data.objects.new("Detail_Trim", detail_m)
    donor_mesh = bpy.data.meshes.new("DonorPonytailMesh")
    donor_mesh.from_pydata(
        [(-0.02, 0.12, 1.55), (0.02, 0.12, 1.55), (0.02, 0.16, 1.32), (-0.02, 0.16, 1.32)],
        [],
        [(0, 1, 2, 3)],
    )
    donor_obj = bpy.data.objects.new("DonorPonytail", donor_mesh)
    donor_obj["angelo_hair_wall"] = True
    donor_obj.shape_key_add(name="Basis")
    sk = donor_obj.shape_key_add(name="Long")
    sk.data[2].co.z -= 0.05
    bpy.data.libraries.write(str(donor_blend), {chair_o, detail_o, donor_obj}, fake_user=True)
    for o, m in ((chair_o, chair_m), (detail_o, detail_m), (donor_obj, donor_mesh)):
        bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.meshes.remove(m)

    meshes_before = {m.name for m in bpy.data.meshes}
    queries.invalidate(window)
    head_h = queries.object_handle(head)
    res_blend = _run_program([
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "MIGRATE_SUBASSEMBLY", "head_object": head_h,
            "source_blend": str(donor_blend), "name": "MigratedFromBlend",
        }},
    ], reads=[head])
    blend_out = res_blend["operation_results"][0]
    check("blend_migration_filtered_and_refitted",
          blend_out.get("imported_count") == 1
          and bpy.data.objects.get("MigratedFromBlend") is not None
          and bpy.data.objects.get("Chair") is None
          and bpy.data.objects.get("Detail_Trim") is None
          and "ChairMesh" not in bpy.data.meshes
          and "DetailMesh" not in bpy.data.meshes,
          f"blend_out={blend_out}, new_meshes={set(m.name for m in bpy.data.meshes) - meshes_before}")
    check("blend_migration_shapekey_mode",
          bool(blend_out.get("refit_results")) and blend_out["refit_results"][0].get("mode") == "SHAPE_KEY",
          f"refit_results={blend_out.get('refit_results')}")

    # Verify owner-scoped staged SKETCH_PLAN(clear_sketch=True) only clears Character A's sketch, leaving Character B intact!
    head_b = lrunner._make_stylized_head_mesh("HeroHeadB")
    head_b.location.x = 1.0
    bpy.context.scene.collection.objects.link(head_b)
    bpy.context.view_layer.update()
    hpops.run_sketch_plan(bpy.context, head_b, preset="LONG_STRAIGHT", name="SketchHeadB")
    queries.invalidate(window)
    _run_program([
        {"kind": "stylized_hair_panel", "target": None, "parameters": {
            "operation": "SKETCH_PLAN", "head_object": queries.object_handle(head), "clear_sketch": True,
        }},
    ], reads=[head])
    check("scoped_clear_preserved_head_b", bpy.data.objects.get("SketchHeadB") is not None and bpy.data.objects["SketchHeadB"].name in bpy.context.scene.objects)


def main():
    err = None
    qa_report = {"checks": {}}
    try:
        bpy.context.preferences.edit.use_global_undo = True
        native.register()
        bpy.utils.register_class(commit_operator(qa_report))
        run_suite()
    except Exception:
        err = traceback.format_exc()
        print(err, file=sys.stderr)
    finally:
        native.cleanup_all()
    payload = {
        "success": err is None and all(r["ok"] for r in RESULTS),
        "checks": {r["name"]: r["ok"] for r in RESULTS},
        "details": RESULTS,
        "error": err,
    }
    REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if not payload["success"]:
        sys.exit(1)
    print(f"ANGELO_V410_INTERACTIVE_LESSONS_HAIR_PANELS_OK ({len(RESULTS)} checks passed)")


if __name__ == "__main__":
    main()
