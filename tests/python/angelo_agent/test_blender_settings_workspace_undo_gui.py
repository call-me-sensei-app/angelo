# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Switching workspaces, inspecting duplicated/Skin meshes, and Outliner redraws never add an empty Undo stop.

Independent cases selectable via ANGELO_WORKSPACE_UNDO_CASE (comma-separated, default runs all):
- duplicate_skin: Shift-D duplicate with populated UV pins, SingleData sharp_face (actually copied via
  scene_geometry.mesh_array), and a Skin modifier (SingleData skin_modifier_radius) -> move -> workspace switch ->
  angelo_scene_object(MESH) -> settings commit -> Undo #1 reverses settings, Undo #2 reverses move (no empty stop).
- unfiltered_add_switch: add a mesh in an ALPHA Outliner workspace (sort_index == -1), switch to an unfiltered CUSTOM
  Outliner workspace -> redraw leaves sort_index == -1 -> settings commit -> Undo #1/#2 have no empty stop.
- filtered_and_parented_outliner: (a) object above sibling collection across objects-hidden Custom Sort Outliner;
  (b) parent + two children in separate collections (`A` ranked before `B`, renamed `A` -> `Z`), switch active View
  Layer to one excluding `Z`'s collection, redraw, switch back -> `Z` still ranks before `B`, no empty Undo stop.
Local only: no provider, network or paid work.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-settings-workspace-undo-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_STATE_DIR=str(OUT / "state"),
                  ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"), ANGELO_LIBRARY_DIR=str(OUT / "library"))

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import (  # noqa: E402
    native_fingerprint, native_programs as native, scene_geometry, scene_queries as queries, scene_settings,
)
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import no_stages, commit_operator, commit_qa_job  # noqa: E402
import qa_hit  # noqa: E402
import qa_input  # noqa: E402

bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "settings-workspace-undo.json"
ALL_CASES = ("duplicate_skin", "unfiltered_add_switch", "filtered_and_parented_outliner", "parented_drag_drop")
report = {"phase": "startup", "checks": {}, "executed_cases": [], "success": False, "paid_requests": 0,
          "binary_path": bpy.app.binary_path, "version": bpy.app.version_string}


def _selected_cases():
    raw = os.environ.get("ANGELO_WORKSPACE_UNDO_CASE")
    if raw is None or raw == "":
        return list(ALL_CASES)
    names = [name.strip() for name in raw.split(",") if name.strip()]
    if not names:
        raise ValueError(f"ANGELO_WORKSPACE_UNDO_CASE contains no case names: {raw!r}")
    for name in names:
        if name not in ALL_CASES:
            raise ValueError(f"Unknown ANGELO_WORKSPACE_UNDO_CASE: {name}")
    return names


def check(name, condition, detail=None):
    report["checks"][name] = bool(condition)
    if detail is not None:
        report.setdefault("details", {})[name] = detail
    assert condition, (name, detail)


def settle(job):
    for _ in range(200):
        result = job.poll()
        if result.get("final") or result.get("ready_to_commit"):
            return result
    raise AssertionError("cooperative native program did not settle")


def finish(error=None):
    if error is not None:
        report.update(success=False, error=str(error), traceback=traceback.format_exc())
        print(report["traceback"], flush=True)
    else:
        report["phase"] = "complete"
        report["success"] = True
    try:
        native.cleanup_all()
    except Exception:
        pass
    REPORT.write_text(json.dumps(report, indent=2, default=str))
    print("ANGELO_SETTINGS_WORKSPACE_UNDO",
          json.dumps({k: report.get(k) for k in ("success", "paid_requests", "executed_cases", "checks")}),
          flush=True)
    bpy.ops.wm.quit_blender()


def _configure_outliners(ws, *, sort_method='CUSTOM', hide_objects=False, only_active_view_layer=False):
    found = False
    for scr in ws.screens:
        for area in scr.areas:
            for sp in area.spaces:
                if sp.type == 'OUTLINER':
                    sp.sort_method = sort_method
                    sp.use_filter_object = not hide_objects
                    sp.use_filter_view_layers = not only_active_view_layer
                    found = True
    return found


def _cob(collection, obj_name):
    return next((cob for ob, cob in zip(collection.objects, collection.collection_objects)
                 if ob.name == obj_name), None)


def _cc(collection, col_name):
    return next((cc for col, cc in zip(collection.children, collection.collection_children)
                 if col.name == col_name), None)


def _redraw(window):
    with bpy.context.temp_override(window=window):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)


def _commit_scene_fps(window, target_fps):
    queries.invalidate()
    settings = scene_settings.execute(window, {})
    scene_entry = {"handle": settings["handle"], "revision": settings["revision"]}
    arguments = validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [], "write_set": [scene_entry],
        "operations": [{"kind": "property_set", "target": scene_entry["handle"],
                        "parameters": {"values": {"render.fps": target_fps}}}]})
    job = native.begin(window, "angelo_scene_program", arguments)
    staged = settle(job)
    committed = staged.get("ready_to_commit") and "FINISHED" in commit_qa_job(job)
    return committed, job.result.get("error")


def _commit_pass_index(window, obj, value):
    queries.invalidate()
    binding = {"handle": queries.object_handle(obj), "revision": queries.object_revision(window, obj)}
    arguments = validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [], "write_set": [binding],
        "operations": [{"kind": "property_set", "target": binding["handle"],
                        "parameters": {"values": {"pass_index": value}}}]})
    job = native.begin(window, "angelo_scene_program", arguments)
    staged = settle(job)
    committed = staged.get("ready_to_commit") and "FINISHED" in commit_qa_job(job)
    return committed, job.result.get("error")


state = {"queue": [], "phase": "wait", "initial_ws_name": None, "other_ws_name": None,
         "known_ws_names": None, "wait_ws": None, "wait_not_screen": None, "next_fn": None,
         "wait_started": 0.0, "ctx": {}}


def _switch_workspace(target_ws_name, next_fn, *, require_screen_change=False):
    window = bpy.context.window_manager.windows[0]
    state["wait_ws"] = target_ws_name
    state["wait_not_screen"] = window.screen.name if require_screen_change else None
    state["next_fn"] = next_fn
    state["wait_started"] = time.monotonic()
    state["phase"] = "wait_ws"
    window.workspace = bpy.data.workspaces[target_ws_name]
    return 0.2


def _run_next_case():
    if not state["queue"]:
        finish()
        return None
    case_name = state["queue"].pop(0)
    state["ctx"] = {"case": case_name}
    if case_name == "duplicate_skin":
        return case_duplicate_skin_start()
    if case_name == "unfiltered_add_switch":
        return case_unfiltered_add_start()
    if case_name == "filtered_and_parented_outliner":
        return case_filtered_parented_start()
    if case_name == "parented_drag_drop":
        return case_parented_drag_drop()
    raise AssertionError(f"Unhandled case: {case_name}")


# --- Case 1: Shift-D duplicate + populated UV pin + SingleData sharp_face + Skin modifier ---

def case_duplicate_skin_start():
    window = bpy.context.window_manager.windows[0]
    scene, view_layer = window.scene, window.view_layer
    initial_ws = bpy.data.workspaces[state["initial_ws_name"]]
    other_ws = bpy.data.workspaces[state["other_ws_name"]]
    check("dup_configured_outliners",
          _configure_outliners(initial_ws, sort_method='CUSTOM', hide_objects=False)
          and _configure_outliners(other_ws, sort_method='CUSTOM', hide_objects=False))
    mesh = bpy.data.meshes.new("DupSkinMesh")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    uv_layer = mesh.uv_layers.new(name="UVMap")
    mesh.update()
    pin_attr = uv_layer.pin_ensure()
    pin_attr.data[0].value = True
    src = bpy.data.objects.new("DupSkinSrc", mesh)
    scene.collection.objects.link(src)
    src.location = (0.0, 0.0, 0.0)
    src.modifiers.new("Skin", 'SKIN')
    for ob in scene.objects:
        ob.select_set(False)
    src.select_set(True)
    view_layer.objects.active = src
    with bpy.context.temp_override(window=window):
        bpy.ops.object.shade_flat()
        bpy.ops.object.duplicate(linked=False)
    dup = view_layer.objects.active
    check("dup_mesh_is_independent", dup is not None and dup != src and dup.data != src.data,
          [src.name, getattr(dup, "name", None)])
    dup.name = "DupSkinTarget"
    dup.location = (0.0, 0.0, 0.0)
    _redraw(window)
    bpy.ops.ed.undo_push(message="DupSkin baseline")
    dup.location.x = 5.0
    view_layer.update()
    bpy.ops.ed.undo_push(message="DupSkin move")
    state["ctx"].update(orig_fps=scene.render.fps, scene_name=scene.name, view_layer_name=view_layer.name)
    return _switch_workspace(state["other_ws_name"], case_duplicate_skin_verify, require_screen_change=True)


def case_duplicate_skin_verify():
    window = bpy.context.window_manager.windows[0]
    dup = window.scene.objects["DupSkinTarget"]
    dup.data.topology_seal()
    check("dup_starts_with_single_sharp_and_skin",
          dup.data.attributes["sharp_face"].storage_type == 'SINGLE'
          and dup.data.attributes["skin_modifier_radius"].storage_type == 'SINGLE'
          and dup.data.is_geometry_sealed,
          [dup.data.attributes["sharp_face"].storage_type,
           dup.data.attributes["skin_modifier_radius"].storage_type, dup.data.is_geometry_sealed])
    queries.invalidate()
    handle = queries.object_handle(dup)
    detail = queries.execute(window, "angelo_scene_object", {"object": handle, "sections": ["MESH", "UV"]})
    mesh_sec = detail.get("sections", {}).get("mesh", {})
    uvs = detail.get("sections", {}).get("uv") or []
    check("dup_inspect_reads_mesh_and_populated_uv_pin",
          mesh_sec.get("vertices") == 4 and bool(uvs) and uvs[0].get("pinned") == 1,
          {"mesh": mesh_sec, "uv": uvs})
    # Also exercise the direct SingleData attribute copy path (sharp_face via use_smooth).
    smooth_vals, packed = scene_geometry.mesh_array(dup.data, "FACE", dup.data.polygons, "use_smooth", "b", 1)
    check("dup_use_smooth_copied_from_single_sharp_face", packed and list(smooth_vals) == [0],
          [packed, list(smooth_vals)])
    check("dup_inspect_preserves_single_and_sharing",
          dup.data.attributes["sharp_face"].storage_type == 'SINGLE'
          and dup.data.attributes["skin_modifier_radius"].storage_type == 'SINGLE'
          and dup.data.is_geometry_sealed,
          [dup.data.attributes["sharp_face"].storage_type,
           dup.data.attributes["skin_modifier_radius"].storage_type, dup.data.is_geometry_sealed])

    orig_fps = state["ctx"]["orig_fps"]
    changed_fps = 30 if orig_fps != 30 else 25
    committed, err = _commit_scene_fps(window, changed_fps)
    check("dup_skin_scene_commit_succeeds", committed and window.scene.render.fps == changed_fps, err)
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.undo()
    dup = window.scene.objects["DupSkinTarget"]
    check("dup_skin_first_undo_reverses_settings",
          window.scene.render.fps == orig_fps and abs(dup.location.x - 5.0) < 1e-4 and no_stages(),
          {"fps": window.scene.render.fps, "x": dup.location.x})
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.undo()
    dup = window.scene.objects["DupSkinTarget"]
    check("dup_skin_second_undo_reverses_move_no_empty_stop",
          abs(dup.location.x - 0.0) < 1e-4, {"x": dup.location.x})
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.redo()
    dup = window.scene.objects["DupSkinTarget"]
    check("dup_skin_first_redo_restores_move", abs(dup.location.x - 5.0) < 1e-4, {"x": dup.location.x})
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.redo()
    check("dup_skin_second_redo_restores_settings", window.scene.render.fps == changed_fps, window.scene.render.fps)

    # r17 SHOULD-2 positive control: forcing ONLY the UV pin RNA fallback detaches the shared pin
    # buffer and leaves Before visible (Undo #2 stays at x=9.0), proving Undo #2 above covers pin sharing.
    dup = window.scene.objects["DupSkinTarget"]
    dup.location.x = 9.0
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="DupSkin pin control move")
    orig_pin_read = native_fingerprint.mesh_uv_pin_read
    native_fingerprint.mesh_uv_pin_read = lambda *_a, **_k: False
    try:
        queries.invalidate()
        queries.execute(window, "angelo_scene_object",
                        {"object": queries.object_handle(dup), "sections": ["MESH", "UV"]})
    finally:
        native_fingerprint.mesh_uv_pin_read = orig_pin_read
    ctrl_fps = 24 if window.scene.render.fps != 24 else 29
    committed_ctrl, err_ctrl = _commit_scene_fps(window, ctrl_fps)
    check("dup_skin_pin_fallback_control_commits",
          committed_ctrl and window.scene.render.fps == ctrl_fps, err_ctrl)
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.undo()
        bpy.ops.ed.undo()
    dup = window.scene.objects["DupSkinTarget"]
    check("dup_skin_pin_fallback_control_turns_undo_red",
          abs(dup.location.x - 9.0) < 1e-4, {"x": dup.location.x})

    report["executed_cases"].append("duplicate_skin")
    return _switch_workspace(state["initial_ws_name"], _run_next_case)


# --- Case 2: Unfiltered Add in ALPHA workspace -> switch to unfiltered CUSTOM workspace (r16 MUST-2) ---

def case_unfiltered_add_start():
    window = bpy.context.window_manager.windows[0]
    scene = window.scene
    initial_ws = bpy.data.workspaces[state["initial_ws_name"]]
    other_ws = bpy.data.workspaces[state["other_ws_name"]]
    check("unfiltered_configured_alpha_and_custom",
          _configure_outliners(initial_ws, sort_method='ALPHA', hide_objects=False)
          and _configure_outliners(other_ws, sort_method='CUSTOM', hide_objects=False))
    _redraw(window)
    bpy.ops.ed.undo_push(message="Unfiltered add baseline")
    mesh = bpy.data.meshes.new("AlphaAddedMesh")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    mesh.update()
    added = bpy.data.objects.new("AlphaAddedObj", mesh)
    scene.collection.objects.link(added)
    _redraw(window)
    cob = _cob(scene.collection, "AlphaAddedObj")
    check("unfiltered_added_object_starts_unranked", cob is not None and cob.sort_index == -1,
          getattr(cob, "sort_index", None))
    bpy.ops.ed.undo_push(message="Add AlphaAddedObj")
    return _switch_workspace(state["other_ws_name"], case_unfiltered_add_verify, require_screen_change=True)


def case_unfiltered_add_verify():
    window = bpy.context.window_manager.windows[0]
    _redraw(window)
    cob = _cob(window.scene.collection, "AlphaAddedObj")
    check("unfiltered_custom_redraw_leaves_rank_unmutated", cob is not None and cob.sort_index == -1,
          getattr(cob, "sort_index", None))
    obj = window.scene.objects["AlphaAddedObj"]
    committed, err = _commit_pass_index(window, obj, 5)
    check("unfiltered_settings_commit_succeeds", committed and obj.pass_index == 5, err)
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.undo()
    obj = window.scene.objects["AlphaAddedObj"]
    check("unfiltered_first_undo_reverses_settings", obj.pass_index == 0 and no_stages(), obj.pass_index)
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.undo()
    check("unfiltered_second_undo_reverses_add_no_empty_stop",
          "AlphaAddedObj" not in window.scene.objects, list(window.scene.objects.keys()))
    report["executed_cases"].append("unfiltered_add_switch")
    return _switch_workspace(state["initial_ws_name"], _run_next_case)


# --- Case 3: Filtered Custom Sort Outliner + View Layer excluded parented children (r15 MUST-3 & r16 MUST-3) ---

def case_filtered_parented_start():
    window = bpy.context.window_manager.windows[0]
    scene = window.scene
    initial_ws = bpy.data.workspaces[state["initial_ws_name"]]
    other_ws = bpy.data.workspaces[state["other_ws_name"]]
    check("fp_configured_outliners",
          _configure_outliners(initial_ws, sort_method='CUSTOM', hide_objects=False, only_active_view_layer=True)
          and _configure_outliners(other_ws, sort_method='CUSTOM', hide_objects=True, only_active_view_layer=True))

    # (a) Top-level object above sibling collection.
    top_mesh = bpy.data.meshes.new("TopRankMesh")
    top_mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    top_mesh.update()
    top_obj = bpy.data.objects.new("TopRankObj", top_mesh)
    scene.collection.objects.link(top_obj)
    top_col = bpy.data.collections.new("CustomOrderCol")
    scene.collection.children.link(top_col)
    for ob, cob in zip(scene.collection.objects, scene.collection.collection_objects):
        cob.sort_index = 0 if ob.name == "TopRankObj" else 10
    _cc(scene.collection, "CustomOrderCol").sort_index = 1

    # (b) Parent and two children in separate collections: A ranked before B, then A renamed to Z.
    parent_col = bpy.data.collections.new("ParentCol")
    col_a = bpy.data.collections.new("ChildColA")
    col_b = bpy.data.collections.new("ChildColB")
    scene.collection.children.link(parent_col)
    scene.collection.children.link(col_a)
    scene.collection.children.link(col_b)
    parent_ob = bpy.data.objects.new("ParentObj", None)
    child_a = bpy.data.objects.new("ChildA", None)
    child_b = bpy.data.objects.new("ChildB", None)
    parent_col.objects.link(parent_ob)
    col_a.objects.link(child_a)
    col_b.objects.link(child_b)
    child_a.parent = parent_ob
    child_b.parent = parent_ob
    _cob(col_a, "ChildA").parented_sort_index = 0
    _cob(col_b, "ChildB").parented_sort_index = 1
    child_a.name = "ChildZ"  # Alphabetically after ChildB; only parented_sort_index (0 < 1) keeps ChildZ first.

    # Create second View Layer excluding ChildColA (ChildZ's collection), switch to it in a Custom Sort
    # Outliner showing only the active View Layer, redraw, and switch back: parented_sort_index must stay [0, 1].
    base_vl = window.view_layer
    excl_vl = scene.view_layers.new("ExcludeZLayer")
    for lc in excl_vl.layer_collection.children:
        if lc.collection.name == "ChildColA":
            lc.exclude = True
    window.view_layer = excl_vl
    _redraw(window)
    window.view_layer = base_vl
    window.view_layer.update()
    _redraw(window)
    z_rank = _cob(bpy.data.collections["ChildColA"], "ChildZ").parented_sort_index
    b_rank = _cob(bpy.data.collections["ChildColB"], "ChildB").parented_sort_index
    check("view_layer_exclusion_preserves_parented_sort_order",
          z_rank == 0 and b_rank == 1 and child_a.name > child_b.name, [z_rank, b_rank, child_a.name, child_b.name])

    bpy.ops.ed.undo_push(message="Filtered parented baseline")
    top_obj.location.x = 3.0
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="Filtered parented move")

    return _switch_workspace(state["other_ws_name"], case_filtered_parented_verify, require_screen_change=True)


def case_filtered_parented_verify():
    window = bpy.context.window_manager.windows[0]
    _redraw(window)
    ob_rank = _cob(window.scene.collection, "TopRankObj").sort_index
    col_rank = _cc(window.scene.collection, "CustomOrderCol").sort_index
    check("filtered_outliner_preserves_custom_sort_ranks",
          ob_rank is not None and col_rank is not None and ob_rank < col_rank, [ob_rank, col_rank])
    top_obj = window.scene.objects["TopRankObj"]
    committed, err = _commit_pass_index(window, top_obj, 9)
    check("filtered_outliner_settings_commit_succeeds", committed and top_obj.pass_index == 9, err)
    return _switch_workspace(state["initial_ws_name"], case_filtered_parented_return)


def case_filtered_parented_return():
    window = bpy.context.window_manager.windows[0]
    _redraw(window)
    ob_rank = _cob(window.scene.collection, "TopRankObj").sort_index
    col_rank = _cc(window.scene.collection, "CustomOrderCol").sort_index
    z_rank = _cob(bpy.data.collections["ChildColA"], "ChildZ").parented_sort_index
    b_rank = _cob(bpy.data.collections["ChildColB"], "ChildB").parented_sort_index
    check("custom_and_parented_ranks_intact_on_return",
          ob_rank < col_rank and z_rank == 0 and b_rank == 1, [ob_rank, col_rank, z_rank, b_rank])
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.undo()
    top_obj = window.scene.objects["TopRankObj"]
    check("filtered_first_undo_reverses_settings",
          top_obj.pass_index == 0 and abs(top_obj.location.x - 3.0) < 1e-4 and no_stages(),
          {"pass_index": top_obj.pass_index, "x": top_obj.location.x})
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.undo()
    top_obj = window.scene.objects["TopRankObj"]
    check("filtered_second_undo_reverses_move_no_empty_stop",
          abs(top_obj.location.x - 0.0) < 1e-4, {"x": top_obj.location.x})
    report["executed_cases"].append("filtered_and_parented_outliner")
    return _run_next_case()


# --- Case 4: First Custom Sort parented drag preserves untouched child in other collection (r17 MUST) ---

def _outliner_area_region(window):
    for area in window.screen.areas:
        if area.type == 'OUTLINER':
            for region in area.regions:
                if region.type == 'WINDOW':
                    return area, region
    return None, None


def _start_outliner_scan(window, region, wanted_names, on_done):
    """Click down the Outliner WINDOW region one row per event-loop tick to read actual displayed order."""
    click_x = int(qa_hit.xy(qa_hit.RAW, region, max(32, min(region.width // 2, 140)), 0)[0])
    # Clear active object first so only newly clicked rows register.
    window.view_layer.objects.active = None
    ys = list(range(region.y + region.height - 10, max(region.y + 8, region.y + region.height - 260), -10))
    state["scan"] = {"click_x": click_x, "ys": ys, "idx": -1, "wanted": set(wanted_names),
                     "hits": {}, "on_done": on_done}
    state["phase"] = "scan_outliner"
    return 0.02


def step_scan_outliner():
    window = bpy.context.window_manager.windows[0]
    sc = state["scan"]
    if sc["idx"] >= 0:
        y_prev = sc["ys"][sc["idx"]]
        active = window.view_layer.objects.active
        if active is not None and active.name in sc["wanted"]:
            sc["hits"].setdefault(active.name, []).append(y_prev)
        window.view_layer.objects.active = None
    sc["idx"] += 1
    if sc["idx"] < len(sc["ys"]):
        y = sc["ys"][sc["idx"]]
        x = sc["click_x"]
        window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
        window.event_simulate(type='LEFTMOUSE', value='PRESS', x=x, y=y)
        window.event_simulate(type='LEFTMOUSE', value='RELEASE', x=x, y=y)
        return 0.02
    # Keep only the first (topmost) contiguous cluster for each name (the children under 00_DragParent).
    centers = {}
    for name, ys in sc["hits"].items():
        first_y = ys[0]
        cluster = [v for v in ys if abs(v - first_y) <= 15]
        centers[name] = int(round(sum(cluster) / len(cluster)))
    order = sorted(centers, key=lambda name: -centers[name])
    on_done = sc["on_done"]
    click_x = sc["click_x"]
    state["scan"] = None
    return on_done(order, centers, click_x)


def _drag_ranks():
    c1 = bpy.data.collections["00_DragCol1"]
    c2 = bpy.data.collections["00_DragCol2"]
    return {"C": _cob(c1, "DragChildC").parented_sort_index,
            "B": _cob(c1, "DragChildB").parented_sort_index,
            "A": _cob(c2, "DragChildA").parented_sort_index}


def case_parented_drag_drop():
    window = bpy.context.window_manager.windows[0]
    scene = window.scene
    ws = window.workspace
    check("drag_configured_outliner_alpha",
          _configure_outliners(ws, sort_method='ALPHA', hide_objects=False, only_active_view_layer=True))

    # Build hierarchy in Alphabetical mode: Parent + B + C in 00_DragCol1, A in 00_DragCol2.
    col1 = bpy.data.collections.new("00_DragCol1")
    col2 = bpy.data.collections.new("00_DragCol2")
    scene.collection.children.link(col1)
    scene.collection.children.link(col2)
    parent = bpy.data.objects.new("00_DragParent", None)
    child_b = bpy.data.objects.new("DragChildB", None)
    child_c = bpy.data.objects.new("DragChildC", None)
    child_a = bpy.data.objects.new("DragChildA", None)
    col1.objects.link(parent)
    col1.objects.link(child_b)
    col1.objects.link(child_c)
    col2.objects.link(child_a)
    child_b.parent = parent
    child_c.parent = parent
    child_a.parent = parent
    window.view_layer.update()
    _redraw(window)

    area, region = _outliner_area_region(window)
    check("drag_found_outliner_region", area is not None and region is not None)
    for ob in scene.objects:
        ob.select_set(False)
    child_b.select_set(True)
    window.view_layer.objects.active = child_b
    with bpy.context.temp_override(window=window, area=area, region=region):
        for _ in range(4):
            bpy.ops.outliner.show_one_level(open=True)
        bpy.ops.outliner.show_active()
    _redraw(window)
    check("drag_switched_outliner_to_custom",
          _configure_outliners(ws, sort_method='CUSTOM', hide_objects=False, only_active_view_layer=True))
    _redraw(window)
    return _start_outliner_scan(window, region, {"DragChildB", "DragChildC", "DragChildA"}, _drag_after_initial_scan)


def _drag_after_initial_scan(order_before, centers_before, drag_x):
    window = bpy.context.window_manager.windows[0]
    ranks_before = _drag_ranks()
    check("drag_initial_unranked_displayed_order_B_C_A",
          ranks_before == {"C": -1, "B": -1, "A": -1}
          and order_before == ["DragChildB", "DragChildC", "DragChildA"],
          {"ranks": ranks_before, "order": order_before, "centers": centers_before})
    bpy.ops.ed.undo_push(message="Parented drag baseline")

    # Drag DragChildC above DragChildB via real window events, then yield to event loop.
    y_c = centers_before["DragChildC"]
    y_b = centers_before["DragChildB"]
    y_drop = y_b + 4
    qa_input.send(window, qa_input.drag_path((drag_x, y_c), (drag_x, y_drop)))
    state["phase"] = "after_drag_drop"
    return 0.15


def step_after_drag_drop():
    window = bpy.context.window_manager.windows[0]
    _redraw(window)
    # First prove exact 1-press Undo and 1-press Redo of the drop itself before scan clicks push selection steps.
    ranks_after = _drag_ranks()
    check("drag_drop_ranks_C_B_A_without_moving_A",
          ranks_after == {"C": 0, "B": 1, "A": 2}, ranks_after)
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.undo()
    _redraw(window)
    ranks_undo = _drag_ranks()
    check("drag_one_press_undo_restores_unranked",
          ranks_undo == {"C": -1, "B": -1, "A": -1}, ranks_undo)
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.redo()
    _redraw(window)
    ranks_redo = _drag_ranks()
    check("drag_one_press_redo_restores_C_B_A",
          ranks_redo == {"C": 0, "B": 1, "A": 2}, ranks_redo)
    _, region = _outliner_area_region(window)
    return _start_outliner_scan(window, region, {"DragChildB", "DragChildC", "DragChildA"}, _drag_after_drop_scan)


def _drag_after_drop_scan(order_after, centers_after, _drag_x):
    window = bpy.context.window_manager.windows[0]
    check("drag_drop_displayed_order_C_B_A",
          order_after == ["DragChildC", "DragChildB", "DragChildA"],
          {"order": order_after, "centers": centers_after})
    # Undo the scan's Outliner selection steps plus the drop itself, then verify displayed order B, C, A.
    with bpy.context.temp_override(window=window):
        for _ in range(32):
            bpy.ops.ed.undo()
            if _drag_ranks() == {"C": -1, "B": -1, "A": -1}:
                break
    _redraw(window)
    ranks_undo = _drag_ranks()
    check("drag_undo_before_display_scan_is_unranked",
          ranks_undo == {"C": -1, "B": -1, "A": -1}, ranks_undo)
    _, region = _outliner_area_region(window)
    return _start_outliner_scan(window, region, {"DragChildB", "DragChildC", "DragChildA"}, _drag_after_undo_scan)


def _drag_after_undo_scan(order_undo, _centers_undo, _drag_x):
    check("drag_undo_displayed_order_B_C_A",
          order_undo == ["DragChildB", "DragChildC", "DragChildA"],
          {"order": order_undo})
    report["executed_cases"].append("parented_drag_drop")
    return _run_next_case()


# --- Startup & workspace-switch state machine (r16 NIT: never continue after activation timeout) ---

def step_prepare_workspaces():
    bpy.context.preferences.edit.use_global_undo = True
    native.register()
    bpy.utils.register_class(commit_operator(report))
    state["queue"] = _selected_cases()
    window = bpy.context.window_manager.windows[0]
    initial_ws = window.workspace
    other_ws = next((ws for ws in bpy.data.workspaces if ws != initial_ws), None)
    state["initial_ws_name"] = initial_ws.name
    if other_ws is None:
        state["known_ws_names"] = {ws.name for ws in bpy.data.workspaces}
        state["wait_started"] = time.monotonic()
        with bpy.context.temp_override(window=window):
            bpy.ops.workspace.duplicate()
        state["phase"] = "wait_duplicate_ws"
        return 0.2
    state["other_ws_name"] = other_ws.name
    check("has_distinct_second_workspace", other_ws != initial_ws, [initial_ws.name, other_ws.name])
    return _run_next_case()


def step_wait_duplicate_ws():
    new_ws = next((ws for ws in bpy.data.workspaces if ws.name not in state["known_ws_names"]), None)
    if new_ws is None:
        if time.monotonic() - state["wait_started"] < 15:
            return 0.2
    check("has_duplicated_second_workspace", new_ws is not None, [ws.name for ws in bpy.data.workspaces])
    state["other_ws_name"] = new_ws.name
    return _switch_workspace(state["initial_ws_name"], _run_next_case)


def step_wait_ws():
    window = bpy.context.window_manager.windows[0]
    ws_ready = window.workspace.name == state["wait_ws"]
    screen_ready = state["wait_not_screen"] is None or window.screen.name != state["wait_not_screen"]
    if not (ws_ready and screen_ready):
        if time.monotonic() - state["wait_started"] < 15:
            return 0.2
    check("workspace_activation_completed", ws_ready and screen_ready,
          {"wanted_ws": state["wait_ws"], "actual_ws": window.workspace.name,
           "not_screen": state["wait_not_screen"], "actual_screen": window.screen.name})
    next_fn = state["next_fn"]
    state["next_fn"] = None
    return next_fn()


started = time.monotonic()


def tick():
    try:
        if state["phase"] == "wait":
            wm = getattr(bpy.context, "window_manager", None)
            windows = list(getattr(wm, "windows", ())) if wm is not None else []
            if not windows or getattr(windows[0], "screen", None) is None:
                if time.monotonic() - started > 30:
                    finish(TimeoutError("window did not become ready"))
                    return None
                return 0.2
            return step_prepare_workspaces()
        if state["phase"] == "wait_duplicate_ws":
            return step_wait_duplicate_ws()
        if state["phase"] == "wait_ws":
            return step_wait_ws()
        if state["phase"] == "scan_outliner":
            return step_scan_outliner()
        if state["phase"] == "after_drag_drop":
            return step_after_drag_drop()
    except Exception as exc:
        finish(exc)
    return None


bpy.app.timers.register(tick, first_interval=0.5)
