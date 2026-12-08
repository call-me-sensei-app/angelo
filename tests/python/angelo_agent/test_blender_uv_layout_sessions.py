# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV Layout cleanup with independent edit meshes in two view layers of the same scene.

Run through ``run_native_suites.py --include test_blender_uv_layout_sessions`` (BACKGROUND). Packing is synchronous
here. The drain is advanced explicitly so a collection exclusion can still have unsynchronized bases at cleanup.
The GUI suite covers Blender's actual window close and pack job. Neither suite needs a provider or account.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
import uuid
from pathlib import Path

import bmesh
import bpy

assert bpy.app.background and "--factory-startup" in sys.argv
OUT = Path(os.environ["ANGELO_QA_DIR"])
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import (  # noqa: E402
    job_uv_layout,
    pixel_art,
    uv_layout,
    uv_layout_job,
    uv_layout_refusals,
    uv_layout_snapshot,
    uv_layout_ui,
)
from angelo_agent.checkpoint_capture import capture_checkpoint  # noqa: E402
from angelo_agent.checkpoints import CheckpointStore  # noqa: E402

SPEC = {"texture_size": 512, "mips": 2, "packer": "FAST"}
CHECKS = {}


def mesh_in_collection(scene, name):
    collection = bpy.data.collections.new(name)
    scene.collection.children.link(collection)
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    try:
        uv = bm.loops.layers.uv.new("UVMap")
        points = ((0, 0), (1, 0), (1, 1), (0, 1))
        for patch in range(3):
            face = bm.faces.new([bm.verts.new((x + 2 * patch, y, 0)) for x, y in points])
            for loop in face.loops:
                x, y, _z = loop.vert.co
                loop[uv].uv = (2.0 + x * 0.25, y * 0.25)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj, collection.name


def enter_edit(window, layer, obj, *, sync_valid=False):
    window.view_layer = layer
    layer.objects.active = obj
    obj.select_set(True, view_layer=layer)
    assert bpy.ops.object.mode_set("EXEC_DEFAULT", False, mode="EDIT") == {"FINISHED"}
    bm = bmesh.from_edit_mesh(obj.data)
    for index, face in enumerate(bm.faces):
        face.select_set(index != 2)
        face.uv_select = index == 0
        for corner, loop in enumerate(face.loops):
            loop.uv_select_vert = index == 0 or (index == 1 and corner < 2)
            loop.uv_select_edge = index == 0 or (index == 1 and corner == 0)
    bm.uv_select_sync_valid = sync_valid


def mesh_state(obj):
    """Read the same flags while editing and after Blender flushes the mesh back to its datablock."""
    in_edit = obj.data.is_editmode
    bm = bmesh.from_edit_mesh(obj.data) if in_edit else bmesh.new()
    try:
        if not in_edit:
            bm.from_mesh(obj.data)
        uv = bm.loops.layers.uv.active
        coordinates = tuple(tuple(loop[uv].uv) for face in bm.faces for loop in face.loops)
        mesh_flags = tuple(tuple(elem.select for elem in seq) for seq in (bm.verts, bm.edges, bm.faces))
        uv_flags = tuple((face.uv_select, tuple((loop.uv_select_vert, loop.uv_select_edge) for loop in face.loops))
                         for face in bm.faces)
        return coordinates, (mesh_flags, uv_flags, bm.uv_select_sync_valid)
    finally:
        if not in_edit:
            bm.free()


def sessions(case, *, fallback=False, sync_valid=False):
    scene = bpy.data.scenes.new(case)
    window = bpy.context.window
    window.scene = scene
    start_layer = scene.view_layers[0]
    other_layer = scene.view_layers.new("Other edit session")
    obj, own_collection = mesh_in_collection(scene, "Layout mesh")
    other, other_collection = mesh_in_collection(scene, "Other mesh")
    start_layer.layer_collection.children[other_collection].exclude = True
    other_layer.layer_collection.children[own_collection].exclude = True
    if fallback:
        recovery = scene.view_layers.new("Layout recovery")
        recovery.layer_collection.children[other_collection].exclude = True
        recovery.objects.active = obj
    scene.tool_settings.use_uv_select_sync = False
    enter_edit(window, other_layer, other)
    enter_edit(window, start_layer, obj, sync_valid=sync_valid)
    assert obj.mode == other.mode == "EDIT" and bpy.context.view_layer == start_layer
    assert other_layer.objects.active == other
    return window, start_layer, other_layer, obj, other, own_collection, other_collection


def pack_first_tile(layout, obj, before, checks):
    original_uvs, original_selection = before
    _mesh_flags, _uv_flags, sync_valid = original_selection
    uv_layout.pack(layout.spec, next(layout._steps))
    # Exercise restoring every UV flag even when the pack operator leaves the raw flags alone.
    bm = bmesh.from_edit_mesh(obj.data)
    bm.uv_select_sync_from_mesh()
    bm.uv_select_sync_valid = not sync_valid
    packed_uvs, selection = mesh_state(obj)
    checks["pack_changed_uvs_and_selection"] = (packed_uvs != original_uvs and
                                               all(a != b for a, b in zip(selection, original_selection)))
    return packed_uvs


def check_other_session(checks, layer, other, before):
    checks["other_mode"] = other.mode == "EDIT"
    checks["other_active"] = layer.objects.active == other
    checks["other_uvs_and_selection"] = mesh_state(other) == before


def cancel_drain(case):
    checks = CHECKS[case] = {}
    window, held, other_layer, obj, other, own_collection, other_collection = sessions(
        case, fallback=case != "mixed_layer", sync_valid=case == "held_layer_lost_mesh")
    scene = window.scene
    before, other_before = mesh_state(obj), mesh_state(other)
    layout = uv_layout_job.Layout([obj], SPEC)
    pack_first_tile(layout, obj, before, checks)
    opened = {obj.session_uid: uv_layout_snapshot.edit_lifetime(obj)}
    drain = uv_layout_ui._Drain(uv_layout_ui._Run(layout, None, window, held, opened))
    checks["drain_started"] = drain.step() is not None

    held.layer_collection.children[other_collection].exclude = False
    if case == "mixed_layer":
        checks["layer_holds_both_edit_meshes"] = obj in tuple(held.objects) and other in tuple(held.objects)
    else:
        if case == "held_layer_lost_mesh":
            held.objects.active = other
        held.layer_collection.children[own_collection].exclude = True
        if case == "pending_exclusion":
            checks["excluded_base_is_still_unsynced"] = obj in tuple(held.objects)
        else:
            # The active getter synchronizes bases. The held layer now owns only the other session.
            checks["held_layer_has_other_active_and_no_layout_mesh"] = (
                held.objects.active == other and obj not in tuple(held.objects))

    checks["both_sessions_still_editing_before_cleanup"] = obj.mode == other.mode == "EDIT"
    checks["setup_preserved_other_selection"] = mesh_state(other) == other_before
    checks["drain_stopped_cleanly"] = drain.step() is None and not layout.error and not layout.unrestored
    checks["scene_sync_restored"] = scene.tool_settings.use_uv_select_sync is False
    checks["layout_object_mode"] = obj.mode == "OBJECT"
    checks["layout_uvs_and_selection_restored"] = mesh_state(obj) == before
    if case == "held_layer_lost_mesh":
        checks["held_layer_active_preserved"] = held.objects.active == other
    elif case == "mixed_layer":
        checks["held_layer_active_preserved"] = held.objects.active == obj
    check_other_session(checks, other_layer, other, other_before)


def finish_in_edit_mode(cancel):
    case = "cancel_in_edit_mode" if cancel else "success_in_edit_mode"
    checks = CHECKS[case] = {}
    window, held, other_layer, obj, other, _own_collection, other_collection = sessions(case, sync_valid=not cancel)
    scene = window.scene
    before, other_before = mesh_state(obj), mesh_state(other)
    layout = uv_layout_job.Layout([obj], SPEC)
    packed_uvs = pack_first_tile(layout, obj, before, checks)
    held.layer_collection.children[other_collection].exclude = False
    if cancel:
        layout.stop(scene)
    state, _fraction = layout.advance(scene, locked=False)
    checks["layout_ended"] = state == ("STOPPED" if cancel else "DONE") and not layout.unrestored
    coordinates, selection = mesh_state(obj)
    checks["layout_uvs"] = coordinates == (before[0] if cancel else packed_uvs)
    checks["layout_selection_restored"] = selection == before[1]
    checks["layout_remains_active_and_editing"] = obj.mode == "EDIT" and held.objects.active == obj
    checks["scene_sync_restored"] = scene.tool_settings.use_uv_select_sync is False
    check_other_session(checks, other_layer, other, other_before)


def ensure_operators():
    for cls in uv_layout_ui.CLASSES:
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)


def two_material_mesh(scene, name):
    obj, col_name = mesh_in_collection(scene, name)
    for idx in range(2):
        obj.data.materials.append(bpy.data.materials.new(f"{name}_mat_{idx}"))
    for idx, poly in enumerate(obj.data.polygons):
        poly.material_index = idx % 2
    return obj, col_name


def select_only(layer, obj, *, also=()):
    for candidate in layer.objects:
        candidate.select_set(candidate == obj or candidate in also, view_layer=layer)
    layer.objects.active = obj


def must1_refuse_mixed_edit_at_start():
    """R2 MUST 1: B already in Edit Mode in window 2, visible and unselected in window 1, layout runs on A alone."""
    ensure_operators()
    checks = CHECKS["must1_refuse_mixed_edit_at_start"] = {}
    scene = bpy.data.scenes.new("must1_mixed_start")
    window = bpy.context.window
    window.scene = scene
    layer_a = scene.view_layers[0]
    layer_b = scene.view_layers.new("Layer B")
    obj_a, col_a = mesh_in_collection(scene, "Layout A")
    obj_b, _col_b = mesh_in_collection(scene, "Other B")
    layer_b.layer_collection.children[col_a].exclude = True
    scene.tool_settings.use_uv_select_sync = False

    enter_edit(window, layer_b, obj_b)
    window.view_layer = layer_a
    select_only(layer_a, obj_a)
    before_a, before_b = mesh_state(obj_a), mesh_state(obj_b)
    checks["setup_b_visible_unselected_editing"] = (
        obj_a.mode == "OBJECT" and obj_b.mode == "EDIT"
        and obj_b.visible_get(view_layer=layer_a) and not obj_b.select_get(view_layer=layer_a))

    try:
        result = bpy.ops.angelo.uv_layout("EXEC_DEFAULT", False, texture_size="512", mips=2, packer="FAST")
        exec_refused = result == {"CANCELLED"}
    except RuntimeError as error:
        exec_refused = "another edit session" in str(error)
    checks["exec_refused"] = exec_refused
    checks["a_unchanged_and_object_mode"] = obj_a.mode == "OBJECT" and mesh_state(obj_a) == before_a
    checks["b_untouched_and_still_editing"] = obj_b.mode == "EDIT" and mesh_state(obj_b) == before_b
    checks["sync_unchanged"] = scene.tool_settings.use_uv_select_sync is False

    # Agent UV_LAYOUT job shares this path: admission must refuse the mixed layer before touching either mesh.
    try:
        job_uv_layout.UvLayoutRunner(window, {"layout": {**SPEC, "unwrap": "KEEP"}}, None, obj_a)
        job_refused = False
    except Exception as error:
        job_refused = "Edit Mode" in str(error) or "edit session" in str(error)
    checks["job_admit_refused"] = job_refused
    checks["b_still_untouched_after_job_admit"] = obj_b.mode == "EDIT" and mesh_state(obj_b) == before_b


def must1_refuse_other_visible_between_tiles():
    """R2 MUST 1: B already in Edit Mode becomes visible between tile 1 and tile 2."""
    checks = CHECKS["must1_refuse_other_visible_between_tiles"] = {}
    scene = bpy.data.scenes.new("must1_between_tiles")
    window = bpy.context.window
    window.scene = scene
    layer_a = scene.view_layers[0]
    layer_b = scene.view_layers.new("Layer B")
    obj_a, col_a = two_material_mesh(scene, "Layout TwoTile")
    obj_b, col_b = mesh_in_collection(scene, "Other TwoTile")
    layer_a.layer_collection.children[col_b].exclude = True
    layer_b.layer_collection.children[col_a].exclude = True
    scene.tool_settings.use_uv_select_sync = False

    enter_edit(window, layer_b, obj_b)
    enter_edit(window, layer_a, obj_a)
    before_a, before_b = mesh_state(obj_a), mesh_state(obj_b)

    layout = uv_layout_job.Layout([obj_a], {**SPEC, "group_by": "MATERIAL"})
    step1 = next(layout._steps)
    checks["planned_two_tiles"] = step1["tiles"] == 2
    uv_layout.pack(layout.spec, step1)
    checks["tile1_left_b_untouched"] = mesh_state(obj_b) == before_b

    # B becomes visible in A's view layer while already editing, right before tile 2.
    layer_a.layer_collection.children[col_b].exclude = False
    state, _fraction = layout.advance(scene, locked=False)
    checks["tile2_refused"] = (
        state == "FAILED" and isinstance(layout.failure, uv_layout_refusals.Refusal) and not layout.unrestored)
    checks["a_rolled_back"] = mesh_state(obj_a) == before_a
    checks["b_untouched_and_still_editing"] = obj_b.mode == "EDIT" and mesh_state(obj_b) == before_b
    checks["sync_restored"] = scene.tool_settings.use_uv_select_sync is False


def must2_inherited_edit_session_kept_open():
    """R2 MUST 2: Both A (Object Mode, active) and B (already Edit Mode) selected; cleanup exits A only."""
    ensure_operators()
    checks = CHECKS["must2_inherited_edit_session_kept_open"] = {}
    scene = bpy.data.scenes.new("must2_inherited")
    window = bpy.context.window
    window.scene = scene
    layer_a = scene.view_layers[0]
    layer_b = scene.view_layers.new("Layer B")
    obj_a, col_a = mesh_in_collection(scene, "Layout Inherit A")
    obj_b, _col_b = mesh_in_collection(scene, "Inherited B")
    layer_b.layer_collection.children[col_a].exclude = True
    scene.tool_settings.use_uv_select_sync = False

    enter_edit(window, layer_b, obj_b)
    window.view_layer = layer_a
    select_only(layer_a, obj_a, also=(obj_b,))
    before_a, before_b = mesh_state(obj_a), mesh_state(obj_b)
    checks["setup_both_selected_a_object_b_edit"] = (
        obj_a.mode == "OBJECT" and obj_b.mode == "EDIT"
        and obj_a.select_get(view_layer=layer_a) and obj_b.select_get(view_layer=layer_a))

    result = bpy.ops.angelo.uv_layout("EXEC_DEFAULT", False, texture_size="512", mips=2, packer="FAST")
    checks["exec_finished"] = result == {"FINISHED"}
    checks["a_returned_to_object_mode"] = obj_a.mode == "OBJECT"
    checks["b_kept_edit_mode"] = obj_b.mode == "EDIT"
    checks["layer_b_active_preserved"] = layer_b.objects.active == obj_b
    after_a_uvs, after_a_sel = mesh_state(obj_a)
    after_b_uvs, after_b_sel = mesh_state(obj_b)
    checks["both_packed_and_selections_restored"] = (
        after_a_uvs != before_a[0] and after_b_uvs != before_b[0] and after_b_sel == before_b[1])
    checks["sync_restored"] = scene.tool_settings.use_uv_select_sync is False


def must2_replacement_session_during_drain():
    """R2 MUST 2: Replacement edit session with matching topology during drain is neither overwritten nor closed."""
    checks = CHECKS["must2_replacement_session_during_drain"] = {}
    window, held, other_layer, obj, other, _own_col, _other_col = sessions("must2_replacement")
    scene = window.scene
    before, other_before = mesh_state(obj), mesh_state(other)
    layout = uv_layout_job.Layout([obj], SPEC)
    pack_first_tile(layout, obj, before, checks)
    opened = {obj.session_uid: uv_layout_snapshot.edit_lifetime(obj)}
    drain = uv_layout_ui._Drain(uv_layout_ui._Run(layout, None, window, held, opened))
    checks["drain_started"] = drain.step() is not None

    # Exit and re-enter Edit Mode on the same mesh (identical topology), writing distinct replacement UVs.
    assert bpy.ops.object.mode_set("EXEC_DEFAULT", False, mode="OBJECT") == {"FINISHED"}
    enter_edit(window, held, obj)
    bm = bmesh.from_edit_mesh(obj.data)
    uv = bm.loops.layers.uv.active
    for face in bm.faces:
        for loop in face.loops:
            loop[uv].uv = (loop[uv].uv.x + 5.0, loop[uv].uv.y + 3.0)
    bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    replacement_state = mesh_state(obj)
    checks["replacement_differs_from_before"] = replacement_state[0] != before[0]

    checks["drain_ended_reporting_unrestored"] = drain.step() is None and obj.name in layout.unrestored
    checks["replacement_session_still_open"] = obj.mode == "EDIT"
    checks["replacement_uvs_and_selection_untouched"] = mesh_state(obj) == replacement_state
    checks["scene_sync_restored"] = scene.tool_settings.use_uv_select_sync is False
    check_other_session(checks, other_layer, other, other_before)


def must2_agent_job_leave_preserves_other_session():
    """R2 MUST 2 / SHOULD 3: Hidden edit session in same layer is admitted by UV_LAYOUT and preserved by cleanup."""
    checks = CHECKS["must2_agent_job_leave_preserves_other_session"] = {}
    scene = bpy.data.scenes.new("must2_agent_leave")
    window = bpy.context.window
    window.scene = scene
    layer_a = scene.view_layers[0]
    layer_b = scene.view_layers.new("Layer B")
    obj_a, col_a = mesh_in_collection(scene, "Agent Target")
    obj_b, _col_b = mesh_in_collection(scene, "Agent Other")
    layer_b.layer_collection.children[col_a].exclude = True
    scene.tool_settings.use_uv_select_sync = False

    enter_edit(window, layer_b, obj_b)
    window.view_layer = layer_a
    # Hidden in layer_a, still a base in layer_a and actively editing in layer_b.
    obj_b.hide_set(True, view_layer=layer_a)
    select_only(layer_a, obj_a)
    before_b = mesh_state(obj_b)
    checks["setup_b_hidden_in_layer_a_and_editing"] = (
        obj_a.mode == "OBJECT" and obj_b.mode == "EDIT"
        and obj_b in tuple(layer_a.objects) and not obj_b.visible_get(view_layer=layer_a))

    runner = job_uv_layout.UvLayoutRunner(
        window, {"layout": {"texture_size": "512", "mips": 2, "packer": "FAST", "unwrap": "KEEP"}}, None, obj_a)
    checks["job_admitted_with_hidden_other"] = runner.name == obj_a.name
    assert bpy.ops.object.mode_set("EXEC_DEFAULT", False, mode="EDIT") == {"FINISHED"}
    opened = {obj_a.session_uid: uv_layout_snapshot.edit_lifetime(obj_a)}
    layer_ref = uv_layout.live_target.view_layer_ref(layer_a)
    cleanup_err = uv_layout_snapshot.leave_edit_sessions(opened, scene, layer_ref)
    checks["cleanup_succeeded"] = cleanup_err is None
    checks["target_returned_to_object_mode"] = obj_a.mode == "OBJECT"
    check_other_session(checks, layer_b, obj_b, before_b)


def must1_exec_reports_cleanup_failure():
    """R3 MUST 1: Synchronous angelo.uv_layout never swallows a mode-cleanup failure and returns FINISHED."""
    ensure_operators()
    checks = CHECKS["must1_exec_reports_cleanup_failure"] = {}
    scene = bpy.data.scenes.new("must1_cleanup_visible")
    window = bpy.context.window
    window.scene = scene
    layer = scene.view_layers[0]
    obj, _col = mesh_in_collection(scene, "Cleanup Fail Mesh")
    select_only(layer, obj)
    real_leave = uv_layout_ui._leave_edit
    try:
        uv_layout_ui._leave_edit = lambda *_a, **_kw: "UV Layout: Object Mode could not be restored for Cleanup Fail Mesh"
        try:
            res = bpy.ops.angelo.uv_layout("EXEC_DEFAULT", False, texture_size="512", mips=2, packer="FAST")
            failed_visibly = res == {"CANCELLED"}
        except RuntimeError as error:
            msg = str(error)
            failed_visibly = ("Object Mode could not be restored" in msg
                              and "packed UVs remain in Edit Mode" in msg
                              and "no layout Undo step" in msg)
    finally:
        uv_layout_ui._leave_edit = real_leave
        if obj.mode == "EDIT":
            uv_layout_snapshot.leave_edit_sessions(
                {obj.session_uid: uv_layout_snapshot.edit_lifetime(obj)}, scene, lambda: layer)
    checks["cleanup_failure_visible_to_caller"] = failed_visibly
    checks["restored_after_test"] = obj.mode == "OBJECT"


def must2_pixel_art_blank_preserves_other_edit_session():
    """R3 MUST 2: Pixel Art Blank refuses visible foreign edit session without closing it, and keeps hidden ones."""
    checks = CHECKS["must2_pixel_art_blank_preserves_other_edit_session"] = {}
    scene = bpy.data.scenes.new("must2_pixel_art")
    window = bpy.context.window
    window.scene = scene
    layer_a = scene.view_layers[0]
    layer_b = scene.view_layers.new("Layer B")
    obj_a, col_a = mesh_in_collection(scene, "PixA")
    obj_b, _col_b = mesh_in_collection(scene, "PixB")
    layer_b.layer_collection.children[col_a].exclude = True
    scene.tool_settings.use_uv_select_sync = False

    enter_edit(window, layer_b, obj_b)
    window.view_layer = layer_a
    select_only(layer_a, obj_a)
    before_a, before_b = mesh_state(obj_a), mesh_state(obj_b)
    try:
        pixel_art.setup(obj_a, {"source": "BLANK", "density": 16.0, "colours": 8})
        refused = False
    except uv_layout_refusals.Refusal as error:
        refused = error.template is uv_layout_refusals.OTHER_EDITING
    checks["visible_other_refused"] = refused
    checks["a_unchanged_after_refusal"] = (
        obj_a.mode == "OBJECT" and mesh_state(obj_a) == before_a and "PixelArt" not in obj_a.data.uv_layers)
    check_other_session(checks, layer_b, obj_b, before_b)

    # Hidden in layer_a (still a base in layer_a, editing in layer_b): Pixel Art succeeds and keeps B editing.
    obj_b.hide_set(True, view_layer=layer_a)
    receipt = pixel_art.setup(obj_a, {"source": "BLANK", "density": 16.0, "colours": 8})
    checks["hidden_other_pixel_art_succeeded"] = (
        obj_a.mode == "OBJECT" and receipt.get("uv_map") == "PixelArt" and "PixelArt" in obj_a.data.uv_layers)
    checks["hidden_other_still_editing"] = obj_b.mode == "EDIT" and mesh_state(obj_b) == before_b


def should1_pending_collection_link_refused_before_unwrap():
    """R3 SHOULD 1: Pending RNA collection link (layer unsynced) is caught before Smart Project unwraps B."""
    checks = CHECKS["should1_pending_collection_link_refused_before_unwrap"] = {}
    scene = bpy.data.scenes.new("should1_pending_link")
    window = bpy.context.window
    window.scene = scene
    layer_a = scene.view_layers[0]
    layer_b = scene.view_layers.new("Layer B")
    obj_a, col_a_name = mesh_in_collection(scene, "Pending A")
    obj_b, col_b_name = mesh_in_collection(scene, "Pending B")
    layer_a.layer_collection.children[col_b_name].exclude = True
    layer_b.layer_collection.children[col_a_name].exclude = True
    scene.tool_settings.use_uv_select_sync = False

    enter_edit(window, layer_b, obj_b)
    enter_edit(window, layer_a, obj_a)
    before_a, before_b = mesh_state(obj_a), mesh_state(obj_b)
    layout = uv_layout_job.Layout([obj_a], {**SPEC, "unwrap": "SMART"})
    bpy.data.collections[col_a_name].objects.link(obj_b)   # Leaves layer_a pending resync.
    checks["b_unsynced_missing_in_layer_objects"] = obj_b not in tuple(layer_a.objects)
    state, _fraction = layout.advance(scene, locked=False)
    checks["refused_before_unwrap"] = (
        state == "FAILED" and isinstance(layout.failure, uv_layout_refusals.Refusal)
        and layout.failure.template is uv_layout_refusals.OTHER_EDITING and not layout.unrestored)
    checks["a_unchanged"] = mesh_state(obj_a) == before_a
    checks["b_untouched_and_still_editing"] = obj_b.mode == "EDIT" and mesh_state(obj_b) == before_b
    checks["sync_restored"] = scene.tool_settings.use_uv_select_sync is False


def should2_replacement_session_before_first_advance():
    """R3 SHOULD 2: Replacing A's edit session between begin and first advance never writes into the replacement."""
    checks = CHECKS["should2_replacement_session_before_first_advance"] = {}
    window, held, other_layer, obj, other, _own_col, _other_col = sessions("should2_first_tick_repl")
    scene = window.scene
    other_before = mesh_state(other)
    layout = uv_layout_job.Layout([obj], {**SPEC, "unwrap": "SMART"})

    assert bpy.ops.object.mode_set("EXEC_DEFAULT", False, mode="OBJECT") == {"FINISHED"}
    enter_edit(window, held, obj)
    bm = bmesh.from_edit_mesh(obj.data)
    uv = bm.loops.layers.uv.active
    for face in bm.faces:
        for loop in face.loops:
            loop[uv].uv = (loop[uv].uv.x + 7.0, loop[uv].uv.y + 4.0)
    bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    replacement_state = mesh_state(obj)

    state, _fraction = layout.advance(scene, locked=False)
    checks["first_tick_refused_cleanly"] = (
        state == "FAILED" and isinstance(layout.failure, uv_layout_refusals.Refusal)
        and layout.failure.template is uv_layout_refusals.CHANGED and not layout.unrestored)
    checks["replacement_still_editing_and_untouched"] = obj.mode == "EDIT" and mesh_state(obj) == replacement_state
    checks["sync_restored"] = scene.tool_settings.use_uv_select_sync is False
    check_other_session(checks, other_layer, other, other_before)


def should2_leave_edit_mode_refused_in_checkpoint_save_pre():
    """R2 SHOULD 2: Writable checkpoint save_pre callback cannot call leave_edit_mode while Main is protected."""
    from _bpy import _angelo_uv_inspect

    checks = CHECKS["should2_leave_edit_mode_refused_in_checkpoint_save_pre"] = {}
    scene = bpy.data.scenes.new("should2_checkpoint")
    window = bpy.context.window
    window.scene = scene
    layer = scene.view_layers[0]
    obj, col_name = mesh_in_collection(scene, "Checkpoint Mesh")
    enter_edit(window, layer, obj)
    # Also mark the view layer out of sync to verify refusal happens BEFORE synchronizing bases.
    extra, extra_col = mesh_in_collection(scene, "Extra")
    layer.layer_collection.children[extra_col].exclude = True

    observed = {"calls": 0, "error": None, "returned": None}

    def attempt_leave(_filepath):
        observed["calls"] += 1
        try:
            observed["returned"] = _angelo_uv_inspect.leave_edit_mode(layer, obj)
        except Exception as error:
            observed["error"] = f"{type(error).__name__}: {error}"

    temp = tempfile.TemporaryDirectory(prefix="angelo-uv-sess-ckpt-", dir=OUT)
    try:
        store = CheckpointStore(Path(temp.name).resolve() / "profile", str(uuid.uuid4()))
        bpy.app.handlers.save_pre.append(attempt_leave)
        try:
            capture = capture_checkpoint(store, bpy.data.filepath)
        finally:
            if attempt_leave in bpy.app.handlers.save_pre:
                bpy.app.handlers.save_pre.remove(attempt_leave)
    finally:
        temp.cleanup()

    checks["capture_ran_save_pre"] = observed["calls"] >= 1 and capture.get("state") == "READY"
    checks["leave_edit_mode_refused_with_runtime_error"] = (
        observed["error"] is not None and observed["error"].startswith("RuntimeError:")
        and observed["returned"] is None)
    checks["mesh_stayed_in_edit_mode_with_edit_data"] = obj.mode == "EDIT" and obj.data.is_editmode


def must1_stock_exit_blocks_foreign_linked_duplicate():
    """F5 r3 MUST 1: Confined stock exit refuses when an Object-Mode linked duplicate of B is in the layer."""
    checks = CHECKS["must1_stock_exit_blocks_foreign_linked_duplicate"] = {}
    scene = bpy.data.scenes.new("must1_stock_linked_dup")
    window = bpy.context.window
    window.scene = scene
    layer_a = scene.view_layers[0]
    layer_b = scene.view_layers.new("Layer B")
    obj_a, col_a = mesh_in_collection(scene, "StockDupA")
    obj_b, col_b = mesh_in_collection(scene, "StockDupB")
    layer_a.layer_collection.children[col_b].exclude = True
    layer_b.layer_collection.children[col_a].exclude = True
    b_dup = bpy.data.objects.new("StockDupB_Linked", obj_b.data)
    bpy.data.collections[col_a].objects.link(b_dup)
    scene.tool_settings.use_uv_select_sync = False

    enter_edit(window, layer_b, obj_b)
    before_b = mesh_state(obj_b)
    b_life = uv_layout_snapshot.edit_lifetime(obj_b)
    enter_edit(window, layer_a, obj_a)
    a_life = uv_layout_snapshot.edit_lifetime(obj_a)
    checks["setup_b_excluded_dup_in_object_mode"] = (
        obj_b not in tuple(layer_a.objects) and b_dup in tuple(layer_a.objects)
        and b_dup.mode == "OBJECT" and b_dup.data is obj_b.data and b_dup.data.is_editmode)

    # Pre-entry guard with include_shared_data=True sees b_dup in layer_a.
    foreign = uv_layout.foreign_edit_meshes([], layer_a, include_hidden=True, include_shared_data=True)
    checks["pre_entry_detects_linked_duplicate_datablock"] = b_dup in foreign

    # Direct exit-guard check: _stock_leave_layer refuses to toggle mode_set while b_dup shares B's edit datablock.
    editing = {obj_a.session_uid: (obj_a, a_life)}
    exited = uv_layout_snapshot._stock_leave_layer(scene, layer_a, editing, uv_layout_snapshot.edit_lifetime)
    checks["stock_exit_refused_foreign_datablock"] = exited is False and obj_a.session_uid in editing
    checks["b_kept_edit_mesh_lifetime_uvs_selection"] = (
        obj_b.mode == "EDIT" and obj_b.data.is_editmode
        and uv_layout_snapshot.edit_lifetime(obj_b) == b_life and mesh_state(obj_b) == before_b)

    # Clean up A via unconfined native exit without touching B.
    err = uv_layout_snapshot.leave_edit_sessions({obj_a.session_uid: a_life}, scene, lambda: layer_a)
    checks["native_exit_cleaned_a_and_kept_b"] = (
        err is None and obj_a.mode == "OBJECT" and obj_b.mode == "EDIT" and obj_b.data.is_editmode
        and uv_layout_snapshot.edit_lifetime(obj_b) == b_life and mesh_state(obj_b) == before_b)


def r3_must1_linked_duplicates():
    """R3 MUST 1: Alt+D linked duplicates collapse to one requested edit owner; owner outside request stays refused."""
    ensure_operators()
    checks = CHECKS["r3_must1_linked_duplicates"] = {}
    scene = bpy.data.scenes.new("r3_must1_linked_dups")
    window = bpy.context.window
    window.scene = scene
    layer_a = scene.view_layers[0]
    layer_b = scene.view_layers.new("Layer B")
    dup_a, col_a = mesh_in_collection(scene, "DupA")
    col_dup = bpy.data.collections.new("DupLinkedCol")
    scene.collection.children.link(col_dup)
    dup_b = bpy.data.objects.new("DupA_Linked", dup_a.data)
    col_dup.objects.link(dup_b)
    other_c, _col_c = mesh_in_collection(scene, "SeparateC")
    layer_b.layer_collection.children[col_dup.name].exclude = True
    scene.tool_settings.use_uv_select_sync = False

    # (a) Both linked duplicates in OBJECT mode -> succeeds, packs shared datablock, both return to OBJECT.
    select_only(layer_a, dup_a, also=(dup_b,))
    before_a = mesh_state(dup_a)
    res_obj = bpy.ops.angelo.uv_layout("EXEC_DEFAULT", False, texture_size="512", mips=2, packer="FAST")
    checks["both_obj_finished"] = res_obj == {"FINISHED"}
    checks["both_obj_packed_and_object_mode"] = (
        dup_a.mode == "OBJECT" and dup_b.mode == "OBJECT" and mesh_state(dup_a)[0] != before_a[0])

    # (b) DupA already in EDIT mode, DupA_Linked active in OBJECT mode, both requested -> succeeds, keeps DupA editing.
    enter_edit(window, layer_a, dup_a)
    select_only(layer_a, dup_b, also=(dup_a,))
    before_edit = mesh_state(dup_a)
    res_dup = bpy.ops.angelo.uv_layout("EXEC_DEFAULT", False, texture_size="512", mips=2, packer="FAST")
    after_edit = mesh_state(dup_a)
    checks["dup_active_finished"] = res_dup == {"FINISHED"}
    checks["dup_active_kept_owner_edit_and_selection"] = (
        dup_a.mode == "EDIT" and dup_b.mode == "OBJECT" and dup_a.data.is_editmode
        and after_edit[1] == before_edit[1])

    # (c) Mixed-selection limit: DupA EDIT + DupA_Linked active OBJECT + SeparateC OBJECT -> refused naming SeparateC.
    select_only(layer_a, dup_b, also=(dup_a, other_c))
    try:
        res_mix = bpy.ops.angelo.uv_layout("EXEC_DEFAULT", False, texture_size="512", mips=2, packer="FAST")
        mix_refused = res_mix == {"CANCELLED"}
    except RuntimeError as error:
        mix_refused = "SeparateC" in str(error)
    checks["mixed_selection_refused_naming_unready"] = mix_refused
    checks["mixed_selection_kept_owner_editing"] = dup_a.mode == "EDIT" and other_c.mode == "OBJECT"

    # (d) Negative: DupA editing in layer_b (excluded from layer_a), only DupA_Linked requested -> refused naming DupA.
    assert bpy.ops.object.mode_set("EXEC_DEFAULT", False, mode="OBJECT") == {"FINISHED"}
    layer_a.layer_collection.children[col_a].exclude = True
    enter_edit(window, layer_b, dup_a)
    before_owner = mesh_state(dup_a)
    window.view_layer = layer_a
    select_only(layer_a, dup_b)
    try:
        bpy.ops.angelo.uv_layout("EXEC_DEFAULT", False, texture_size="512", mips=2, packer="FAST")
        out_refused = False   # A silent cancellation is not the refusal (W-20 final review NIT).
    except RuntimeError as error:   # The foreign-edit refusal naming exactly the owner, never "DupA_Linked".
        out_refused = uv_layout_refusals.text(uv_layout_refusals.Refusal(
            uv_layout_refusals.OTHER_EDITING, name="DupA")) in [
            line.strip().removeprefix("Error: ") for line in str(error).splitlines()]
    checks["owner_outside_request_refused_naming_owner"] = out_refused
    checks["owner_outside_untouched_and_still_editing"] = (
        dup_a.mode == "EDIT" and dup_b.mode == "OBJECT" and mesh_state(dup_a) == before_owner)
    uv_layout_snapshot.leave_edit_sessions(
        {dup_a.session_uid: uv_layout_snapshot.edit_lifetime(dup_a)}, scene, lambda: layer_b)


report = {"checks": {}, "cases": CHECKS, "success": False}
try:
    for case in ("pending_exclusion", "mixed_layer", "held_layer_lost_mesh"):
        cancel_drain(case)
    finish_in_edit_mode(cancel=True)
    finish_in_edit_mode(cancel=False)
    must1_refuse_mixed_edit_at_start()
    must1_refuse_other_visible_between_tiles()
    must2_inherited_edit_session_kept_open()
    must2_replacement_session_during_drain()
    must2_agent_job_leave_preserves_other_session()
    must1_exec_reports_cleanup_failure()
    must1_stock_exit_blocks_foreign_linked_duplicate()
    must2_pixel_art_blank_preserves_other_edit_session()
    should1_pending_collection_link_refused_before_unwrap()
    should2_replacement_session_before_first_advance()
    should2_leave_edit_mode_refused_in_checkpoint_save_pre()
    r3_must1_linked_duplicates()
    report["checks"] = {f"{case}.{name}": bool(value) for case, items in CHECKS.items() for name, value in items.items()}
    report["success"] = bool(report["checks"]) and all(report["checks"].values())
except Exception:
    report["error"] = traceback.format_exc()
finally:
    (OUT / "uv-layout-sessions.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
assert report["success"], report
