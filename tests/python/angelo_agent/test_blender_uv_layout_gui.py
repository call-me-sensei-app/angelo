# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV Layout by hand in a real window: its packs run as Pack Islands' jobs, the interface keeps going, Esc stops it.

``angelo.uv_layout_run`` (what UV Layout's dialog starts, doc/angelo/uv_layout.rst) on generated plate kits with the
Quality packer (Blender's Concave shape, the slow one):

* a small kit lays out to the end: every island inside UDIM 1001, Pack Islands' job seen running, and this suite's
  own 50 ms timer kept firing all along (the longest gap between its ticks is recorded and must stay under 1 s);
* a larger kit with Search is stopped by Esc while a pack runs: the runner ends within 5 s and every UV is as it was;
* one started from Object Mode in a second window, which closes while a pack runs: Blender ends the runner through its
  ``cancel``, and within 5 s every UV is as it was, Object Mode and UV Sync Selection are back and no drain is left;
* the same with the second window on another scene (Scene B) while the first shows Scene A in Edit Mode: B's meshes
  come back in Object Mode with B's sync setting, and A's mode (Edit Mode), active object, sync setting (off) and its
  own UV selection are untouched (an app timer's context is the first window, whose own view layer Blender reads the
  mode from: UV-cancel review r2 M1; UV Sync's update rebuilds the context scene's UV selection: pixel review r7).

Run through ``run_native_suites.py --gui --include test_blender_uv_layout_gui``; check ``uv-layout-gui.json`` for
``success`` and ``phase == "complete"``. No provider, account or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import random
import tempfile
import time
import traceback
from pathlib import Path

import bmesh
import bpy

assert not bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-uv-layout-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import pixel_art, uv_layout_refusals, uv_layout_snapshot, uv_layout_ui  # noqa: E402

state = {"success": False, "checks": {}, "observed": {}, "phase": "setup"}
checks, observed = state["checks"], state["observed"]
TICK = 0.05
run = {}


def write():
    (OUT / "uv-layout-gui.json").write_text(json.dumps(state, indent=2))


def window():
    return bpy.context.window_manager.windows[0]


def view3d(win=None):
    area = max((a for a in (win or window()).screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == "WINDOW")


def plates(count, seed, scene=None, name="Plates", collection=None):
    """Flat irregular polygons (L shapes, triangles, notched panels): concave islands, slow to pack by shape."""
    rng = random.Random(seed)
    bm = bmesh.new()
    for k in range(count):
        s = 0.1 + rng.random() ** 2 * 1.2
        pts = ([(0, 0), (1, 0), (1, 0.35), (0.35, 0.35), (0.35, 1), (0, 1)] if k % 3 == 0 else
               [(0, 0), (1, 0), (rng.uniform(0.2, 0.8), rng.uniform(0.4, 1.0))] if k % 3 == 1 else
               [(0, 0), (1, 0), (1, 0.6), (0.6, 0.6), (0.5, 0.3), (0.4, 0.6), (0, 0.6)])
        ox, oy = rng.uniform(-8, 8), rng.uniform(-8, 8)
        bm.faces.new([bm.verts.new((ox + x * s * rng.uniform(0.7, 1.3), oy + y * s, k * 0.01)) for x, y in pts])
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    (collection or (scene or bpy.context.scene).collection).objects.link(obj)
    return obj


def fresh(count, seed):
    with bpy.context.temp_override(window=window()):
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
    bpy.data.batch_remove(tuple(bpy.data.objects))
    obj = plates(count, seed)
    for other in bpy.context.scene.objects:
        other.select_set(other == obj)
    bpy.context.view_layer.objects.active = obj
    return obj


def uvs(obj):
    """Every face corner's UV as the layout leaves it: read through BMesh in Edit Mode, where the layout writes (the
    mesh's own UV data lags until Edit Mode ends)."""
    if obj.mode == "EDIT":
        bm = bmesh.from_edit_mesh(obj.data)
        layer = bm.loops.layers.uv.active
        return [tuple(round(c, 6) for c in loop[layer].uv) for face in bm.faces for loop in face.loops]
    return [tuple(round(c, 6) for c in loop.uv) for loop in obj.data.uv_layers.active.data]


def uv_selection(obj):
    """Each face's UV selection and its corners' (vertex, edge) UV selection, read from the edit mesh."""
    edit = bmesh.from_edit_mesh(obj.data)
    return tuple((face.uv_select, tuple((loop.uv_select_vert, loop.uv_select_edge) for loop in face.loops))
                 for face in edit.faces)


def mesh_and_uv_selection(obj):
    """Mesh element selection and independent UV selection, read from the edit mesh."""
    edit = bmesh.from_edit_mesh(obj.data)
    mesh_sel = tuple(tuple(elem.select for elem in seq) for seq in (edit.verts, edit.edges, edit.faces))
    return mesh_sel, uv_selection(obj)


def running(win=None):
    return any(op.bl_idname == "ANGELO_OT_uv_layout_run" for op in (win or window()).modal_operators)


def start(objs, spec, win=None):
    names = [o.name for o in objs] if isinstance(objs, (list, tuple)) else [objs.name]
    area, region = view3d(win)
    with bpy.context.temp_override(window=win or window(), area=area, region=region):
        result = bpy.ops.angelo.uv_layout_run("INVOKE_DEFAULT", spec=json.dumps(spec), objects=json.dumps(names))
    run.update(started=time.monotonic(), last=time.monotonic(), gap=0.0, job_seen=False, result=sorted(result))


def watch(scene=None):
    """Each tick while the runner works: the longest gap between ticks, and whether Pack Islands' job ran (on the
    run's own scene, which a timer's context need not show)."""
    from _bpy import _angelo_jobs
    now = time.monotonic()
    run["gap"] = max(run["gap"], now - run["last"])
    run["last"] = now
    if _angelo_jobs.progress(scene or bpy.context.scene, "UV_PACK") is not None:
        run["job_seen"] = True


def tick():
    try:
        phase = state["phase"]
        if phase == "setup":
            bpy.context.preferences.view.show_splash = False
            if not hasattr(bpy.types, "ANGELO_OT_uv_layout"):
                bpy.utils.register_class(uv_layout_ui.ANGELO_OT_uv_layout)
            if not hasattr(bpy.types, "ANGELO_OT_uv_layout_run"):
                bpy.utils.register_class(uv_layout_ui.ANGELO_OT_uv_layout_run)
            obj = fresh(24, 3)
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.0)
            run["before"] = uvs(obj)
            start(obj, {"texture_size": 1024, "unwrap": "KEEP", "search": 0, "packer": "QUALITY"})
            state["phase"] = "complete_run"
            return TICK
        obj = bpy.data.objects["Plates"]
        if phase == "complete_run":
            if running():
                watch()
                return TICK
            observed["complete_run"] = {"seconds": round(time.monotonic() - run["started"], 2),
                                        "longest_gap_s": round(run["gap"], 3), "job_seen": run["job_seen"],
                                        "invoke": run["result"]}
            inside = all(-1e-4 <= c <= 1 + 1e-4 for uv in uvs(obj) for c in uv)
            packed = uvs(obj) != run["before"]   # A pack that never ran leaves the unwrap as it was.
            checks["a_layout_runs_to_the_end_inside_its_tile"] = inside and obj.mode == "EDIT" and packed
            checks["each_pack_runs_as_pack_islands_job"] = run["job_seen"]
            checks["the_interface_keeps_going_while_it_packs"] = run["gap"] < 1.0
            obj = fresh(90, 5)
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.0)
            run["before"] = uvs(obj)
            start(obj, {"texture_size": 1024, "unwrap": "KEEP", "search": 32, "packer": "QUALITY"})
            state["phase"] = "stop_run"
            return TICK
        if phase == "stop_run":
            watch()
            if not run["job_seen"] and running() and time.monotonic() - run["started"] < 30:
                return TICK   # Esc once a pack is under way.
            window().event_simulate(type="ESC", value="PRESS")
            window().event_simulate(type="ESC", value="RELEASE")
            run["stopped_at"] = time.monotonic()
            state["phase"] = "stopping"
            return TICK
        if phase == "stopping":
            if running() and time.monotonic() - run["stopped_at"] < 30:
                return TICK
            took = time.monotonic() - run["stopped_at"]
            observed["stop_run"] = {"stop_seconds": round(took, 2), "job_seen": run["job_seen"]}
            checks["esc_stops_within_five_seconds"] = not running() and took < 5.0
            checks["a_stopped_layout_leaves_the_uvs_as_they_were"] = uvs(obj) == run["before"]
            obj = fresh(90, 7)   # From Object Mode, so the drain must also put Object Mode back.
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.0)
                bpy.ops.object.mode_set(mode="OBJECT")
            run["before"], run["sync"] = uvs(obj), bpy.context.scene.tool_settings.use_uv_select_sync
            area, _region = view3d()
            with bpy.context.temp_override(window=window(), area=area):
                bpy.ops.wm.window_new()
            run["window"] = bpy.context.window_manager.windows[-1]
            start(obj, {"texture_size": 1024, "unwrap": "KEEP", "search": 32, "packer": "QUALITY"}, run["window"])
            state["phase"] = "cancel_run"
            return TICK
        if phase == "cancel_run":
            watch()
            second = run["window"]
            if not run["job_seen"] and running(second) and time.monotonic() - run["started"] < 30:
                return TICK   # Close the window once a pack is under way.
            run["closed_mid_pack"] = run["job_seen"] and running(second)
            with bpy.context.temp_override(window=second):
                bpy.ops.wm.window_close()
            run["closed_at"] = time.monotonic()
            run["drained"] = bool(uv_layout_ui._draining)
            state["phase"] = "cancelling"
            return TICK
        if phase == "cancelling":
            from _bpy import _angelo_jobs
            busy = uv_layout_ui._draining or _angelo_jobs.progress(bpy.context.scene, "UV_PACK") is not None
            if busy and time.monotonic() - run["closed_at"] < 30:
                return TICK
            took = time.monotonic() - run["closed_at"]
            observed["cancel_run"] = {"cancel_seconds": round(took, 2), "closed_mid_pack": run["closed_mid_pack"],
                                      "drain_started": run["drained"], "mode": obj.mode,
                                      "windows": len(bpy.context.window_manager.windows)}
            checks["a_closed_window_cancels_the_run_mid_pack"] = run["closed_mid_pack"] and run["drained"]
            checks["a_cancelled_layout_ends_within_five_seconds"] = not busy and took < 5.0
            checks["a_cancelled_layout_leaves_the_uvs_as_they_were"] = (
                obj.mode == "OBJECT" and uvs(obj) == run["before"]
                and bpy.context.scene.tool_settings.use_uv_select_sync == run["sync"])
            state["phase"] = "two_scenes"
            return TICK
        if phase == "two_scenes":   # Window 1 shows Scene A in Edit Mode; the layout runs on Scene B in window 2.
            scene_a = window().scene
            a_plate = bpy.data.objects["Plates"]
            window().view_layer.objects.active = a_plate
            # Scene B first, its flag set before A has an edit mesh: B's RNA write runs its update in THIS context
            # (Scene A), which would rebuild A's UV selection during setup (Codex r8).
            scene_b = bpy.data.scenes.new("Scene B")
            scene_b.tool_settings.use_uv_select_sync = False
            # Codex pixel r7: Scene A in Edit Mode with UV Sync off and a UV selection of its own (one face's UVs,
            # every face selected in the mesh). UV Sync's RNA update rebuilds the UV selection of the context's scene:
            # put back from the first window's timer, B's setting would erase A's.
            scene_a.tool_settings.use_uv_select_sync = False
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
            a_mesh = bmesh.from_edit_mesh(a_plate.data)
            for index, face in enumerate(a_mesh.faces):
                face.uv_select = index == 0
                for loop in face.loops:
                    loop.uv_select_vert = loop.uv_select_edge = index == 0
            bmesh.update_edit_mesh(a_plate.data, loop_triangles=False, destructive=False)
            run.update(a_uv=uv_selection(a_plate))
            obj_b = plates(90, 13, scene_b)
            area, _region = view3d()
            with bpy.context.temp_override(window=window(), area=area):
                bpy.ops.wm.window_new_main()   # A main window: a child window's scene follows its parent's.
            second = bpy.context.window_manager.windows[-1]
            second.scene = scene_b
            run.update(window=second, scene=scene_b, obj=obj_b, a_plate=a_plate)
            state["phase"] = "two_scenes_prep"   # The window's scene change lands on the next event loop pass.
            return TICK
        if phase == "two_scenes_prep":
            second, scene_b, obj_b, a_plate = run["window"], run["scene"], run["obj"], run["a_plate"]
            layer_b = scene_b.view_layers[0]
            observed["two_scenes_windows"] = [(w.scene.name, w.view_layer.name)
                                              for w in bpy.context.window_manager.windows]
            obj_b.select_set(True, view_layer=layer_b)
            layer_b.objects.active = obj_b
            with bpy.context.temp_override(window=second):
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.0)
                bpy.ops.object.mode_set(mode="OBJECT")
            run.update(before=uvs(obj_b))
            start(obj_b, {"texture_size": 1024, "unwrap": "KEEP", "search": 32, "packer": "QUALITY"}, second)
            state["phase"] = "two_scenes_run"
            return TICK
        if phase == "two_scenes_run":
            watch(run["scene"])
            second = run["window"]
            if not run["job_seen"] and running(second) and time.monotonic() - run["started"] < 30:
                return TICK
            run["closed_mid_pack"] = run["job_seen"] and running(second)
            run["a_uv_before_cancel"] = uv_selection(run["a_plate"]) == run["a_uv"]   # Setup left it as recorded.
            with bpy.context.temp_override(window=second):
                bpy.ops.wm.window_close()
            run["closed_at"] = time.monotonic()
            run["drained"] = bool(uv_layout_ui._draining)
            state["phase"] = "two_scenes_cancelling"
            return TICK
        if phase == "two_scenes_cancelling":
            from _bpy import _angelo_jobs
            busy = uv_layout_ui._draining or _angelo_jobs.progress(run["scene"], "UV_PACK") is not None
            if busy and time.monotonic() - run["closed_at"] < 30:
                return TICK
            obj_b, a_plate, scene_a = run["obj"], run["a_plate"], window().scene
            observed["two_scenes"] = {"cancel_seconds": round(time.monotonic() - run["closed_at"], 2),
                                      "closed_mid_pack": run["closed_mid_pack"], "b_mode": obj_b.mode,
                                      "a_mode": a_plate.mode, "a_scene": scene_a.name,
                                      "b_sync": run["scene"].tool_settings.use_uv_select_sync,
                                      "a_sync": scene_a.tool_settings.use_uv_select_sync,
                                      "a_uv_kept": uv_selection(a_plate) == run["a_uv"]}
            checks["another_scenes_window_closed_mid_pack_cancels_the_run"] = run["closed_mid_pack"] and run["drained"]
            checks["its_scenes_meshes_come_back_in_object_mode_with_their_uvs"] = (
                not busy and obj_b.mode == "OBJECT" and uvs(obj_b) == run["before"])
            checks["its_scenes_sync_setting_comes_back"] = run["scene"].tool_settings.use_uv_select_sync is False
            checks["the_first_windows_scene_is_untouched"] = (
                scene_a.name != run["scene"].name and a_plate.mode == "EDIT"
                and window().view_layer.objects.active == a_plate
                and scene_a.tool_settings.use_uv_select_sync is False)
            checks["setup_leaves_the_first_windows_uv_selection_as_recorded"] = run["a_uv_before_cancel"]
            checks["the_first_windows_independent_uv_selection_is_kept"] = uv_selection(a_plate) == run["a_uv"]
            state["phase"] = "modal_one_undo_setup"
            return TICK
        if phase == "modal_one_undo_setup":
            # SHOULD 3 + MUST 1/2: Two main windows on different view layers of one scene.
            with bpy.context.temp_override(window=window()):
                if bpy.context.mode != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
            scene_u = bpy.data.scenes.new("Scene Modal Undo")
            scene_u.tool_settings.use_uv_select_sync = False
            window().scene = scene_u
            layer_a = scene_u.view_layers[0]
            layer_b = scene_u.view_layers.new("Edit Window Layer")
            col_a = bpy.data.collections.new("Undo Layout Col")
            col_b = bpy.data.collections.new("Undo Edit Col")
            scene_u.collection.children.link(col_a)
            scene_u.collection.children.link(col_b)
            obj_a = plates(24, 17, scene_u, name="ModalLayoutA", collection=col_a)
            obj_b = plates(12, 19, scene_u, name="ModalEditB", collection=col_b)
            layer_a.layer_collection.children[col_b.name].exclude = True
            layer_b.layer_collection.children[col_a.name].exclude = True
            window().view_layer = layer_a
            area, _region = view3d()
            with bpy.context.temp_override(window=window(), area=area):
                bpy.ops.wm.window_new_main()
            win2 = bpy.context.window_manager.windows[-1]
            win2.scene = scene_u
            win2.view_layer = layer_b
            run.update(undo_scene=scene_u.name, undo_win2=win2, undo_col_b=col_b.name,
                       undo_a=obj_a.name, undo_b=obj_b.name, undo_layer_a=layer_a.name, undo_layer_b=layer_b.name)
            state["phase"] = "modal_one_undo_prep"
            return TICK
        if phase == "modal_one_undo_prep":
            scene_u = bpy.data.scenes[run["undo_scene"]]
            layer_a = scene_u.view_layers[run["undo_layer_a"]]
            layer_b = scene_u.view_layers[run["undo_layer_b"]]
            win2 = run["undo_win2"]
            obj_a, obj_b = bpy.data.objects[run["undo_a"]], bpy.data.objects[run["undo_b"]]
            # Unwrap both so their initial UVs are well-defined and flushed to Mesh datablocks in Object Mode.
            for win, layer, mesh_obj in ((window(), layer_a, obj_a), (win2, layer_b, obj_b)):
                for o in layer.objects:
                    o.select_set(o == mesh_obj, view_layer=layer)
                layer.objects.active = mesh_obj
                with bpy.context.temp_override(window=win):
                    bpy.ops.object.mode_set(mode="EDIT")
                    bpy.ops.mesh.select_all(action="SELECT")
                    bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.0)
                    bm = bmesh.from_edit_mesh(mesh_obj.data)
                    uv_layer = bm.loops.layers.uv.active
                    for face in bm.faces:
                        for loop in face.loops:
                            loop[uv_layer].uv = (loop[uv_layer].uv.x + 2.0, loop[uv_layer].uv.y)
                    bmesh.update_edit_mesh(mesh_obj.data, loop_triangles=False, destructive=False)
                    bpy.ops.object.mode_set(mode="OBJECT")
            with bpy.context.temp_override(window=window()):
                bpy.ops.ed.undo_push(message="Fixture")
            # Now enter Edit Mode on obj_b in win2 as a person would, with distinct mesh and UV selection.
            with bpy.context.temp_override(window=win2):
                bpy.ops.object.mode_set("EXEC_DEFAULT", True, mode="EDIT")
            bm_b = bmesh.from_edit_mesh(obj_b.data)
            for idx, face in enumerate(bm_b.faces):
                face.select_set(idx % 2 == 0)
                face.uv_select = idx == 0
                for loop in face.loops:
                    loop.uv_select_vert = loop.uv_select_edge = idx == 0
            bm_b.uv_select_sync_valid = False
            bmesh.update_edit_mesh(obj_b.data, loop_triangles=False, destructive=False)
            with bpy.context.temp_override(window=win2):
                bpy.ops.ed.undo_push(message="Edit B Selection")
            run["undo_before_a"] = uvs(obj_a)
            run["undo_before_b_uvs"] = uvs(obj_b)
            run["undo_before_b_sel"] = mesh_and_uv_selection(obj_b)
            start(obj_a, {"texture_size": 1024, "unwrap": "KEEP", "search": 0, "packer": "QUALITY"}, window())
            state["phase"] = "modal_one_undo_run"
            return TICK
        if phase == "modal_one_undo_run":
            scene_u = bpy.data.scenes[run["undo_scene"]]
            if running(window()):
                watch(scene_u)
                return TICK
            obj_a, obj_b = bpy.data.objects[run["undo_a"]], bpy.data.objects[run["undo_b"]]
            packed_a = uvs(obj_a)
            inside_a = all(-1e-4 <= c <= 1 + 1e-4 for uv in packed_a for c in uv)
            checks["modal_from_object_mode_finishes_in_object_mode"] = (
                obj_a.mode == "OBJECT" and inside_a and packed_a != run["undo_before_a"]
                and scene_u.tool_settings.use_uv_select_sync is False)
            checks["modal_from_object_mode_keeps_second_window_session"] = (
                obj_b.mode == "EDIT" and uvs(obj_b) == run["undo_before_b_uvs"]
                and mesh_and_uv_selection(obj_b) == run["undo_before_b_sel"])
            with bpy.context.temp_override(window=window()):
                bpy.ops.ed.undo()
            obj_a, obj_b = bpy.data.objects[run["undo_a"]], bpy.data.objects[run["undo_b"]]
            observed["modal_one_undo"] = {
                "a_mode": obj_a.mode, "a_restored": uvs(obj_a) == run["undo_before_a"],
                "b_mode": obj_b.mode, "b_uvs_kept": uvs(obj_b) == run["undo_before_b_uvs"],
                "b_sel_kept": obj_b.mode == "EDIT" and mesh_and_uv_selection(obj_b) == run["undo_before_b_sel"],
            }
            checks["modal_one_undo_restores_layout_mesh"] = obj_a.mode == "OBJECT" and uvs(obj_a) == run["undo_before_a"]
            checks["modal_one_undo_preserves_second_session"] = (
                obj_b.mode == "EDIT" and uvs(obj_b) == run["undo_before_b_uvs"]
                and mesh_and_uv_selection(obj_b) == run["undo_before_b_sel"])
            # Now test MUST 1 refusal and MUST 2 inherited session preservation through the real modal.
            scene_u = window().scene
            layer_a = scene_u.view_layers[run["undo_layer_a"]]
            layer_a.layer_collection.children[run["undo_col_b"]].exclude = False
            for o in layer_a.objects:
                o.select_set(o == obj_a, view_layer=layer_a)
            layer_a.objects.active = obj_a
            try:
                start(obj_a, {"texture_size": 1024, "unwrap": "KEEP", "search": 0, "packer": "QUALITY"}, window())
                mixed_refused = run["result"] == ["CANCELLED"]
            except RuntimeError as error:
                mixed_refused = "another edit session" in str(error)
            checks["modal_refuses_mixed_visible_edit_mesh"] = (
                mixed_refused and not running(window())
                and obj_a.mode == "OBJECT" and obj_b.mode == "EDIT"
                and uvs(obj_b) == run["undo_before_b_uvs"]
                and mesh_and_uv_selection(obj_b) == run["undo_before_b_sel"])
            if running(window()):
                # On unpatched base, MUST 1 did not cancel; stop it cleanly before running independent inheritance.
                window().event_simulate(type="ESC", value="PRESS")
                window().event_simulate(type="ESC", value="RELEASE")
                state["phase"] = "modal_mixed_abort_wait"
                return TICK
            state["phase"] = "modal_pixel_art_setup"
            return TICK
        if phase == "modal_mixed_abort_wait":
            if running(window()) and time.monotonic() - run["started"] < 30:
                return TICK
            state["phase"] = "modal_pixel_art_setup"
            return TICK
        if phase == "modal_pixel_art_setup":
            # Independent fresh setup for two-window Pixel Art Blank refusal (MUST 2, isolated from inheritance).
            win2 = run["undo_win2"]
            for win in (window(), win2):
                with bpy.context.temp_override(window=win):
                    if bpy.context.mode != "OBJECT":
                        bpy.ops.object.mode_set(mode="OBJECT")
            scene_p = bpy.data.scenes.new("Scene Pixel Art Refusal")
            scene_p.tool_settings.use_uv_select_sync = False
            layer_a = scene_p.view_layers[0]
            layer_b = scene_p.view_layers.new("PixelArt Edit Layer")
            col_a = bpy.data.collections.new("Pix Col A")
            col_b = bpy.data.collections.new("Pix Col B")
            scene_p.collection.children.link(col_a)
            scene_p.collection.children.link(col_b)
            pix_a = plates(12, 23, scene_p, name="PixA", collection=col_a)
            pix_b = plates(12, 29, scene_p, name="PixB", collection=col_b)
            layer_b.layer_collection.children[col_a.name].exclude = True
            window().scene = scene_p
            window().view_layer = layer_a
            win2.scene = scene_p
            win2.view_layer = layer_b
            run.update(pix_scene=scene_p.name, pix_layer_a=layer_a.name, pix_layer_b=layer_b.name,
                       pix_a=pix_a.name, pix_b=pix_b.name)
            state["phase"] = "modal_pixel_art_prep"
            return TICK
        if phase == "modal_pixel_art_prep":
            scene_p = bpy.data.scenes[run["pix_scene"]]
            layer_a = scene_p.view_layers[run["pix_layer_a"]]
            layer_b = scene_p.view_layers[run["pix_layer_b"]]
            win2 = run["undo_win2"]
            pix_a, pix_b = bpy.data.objects[run["pix_a"]], bpy.data.objects[run["pix_b"]]
            for win, layer, mesh_obj in ((window(), layer_a, pix_a), (win2, layer_b, pix_b)):
                for o in layer.objects:
                    o.select_set(o == mesh_obj, view_layer=layer)
                layer.objects.active = mesh_obj
                with bpy.context.temp_override(window=win):
                    bpy.ops.object.mode_set(mode="EDIT")
                    bpy.ops.mesh.select_all(action="SELECT")
                    bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.0)
                    bm = bmesh.from_edit_mesh(mesh_obj.data)
                    uv_layer = bm.loops.layers.uv.active
                    for face in bm.faces:
                        for loop in face.loops:
                            loop[uv_layer].uv = (loop[uv_layer].uv.x + 2.0, loop[uv_layer].uv.y)
                    bmesh.update_edit_mesh(mesh_obj.data, loop_triangles=False, destructive=False)
                    bpy.ops.object.mode_set(mode="OBJECT")
            layer_b.objects.active = pix_b
            pix_b.select_set(True, view_layer=layer_b)
            with bpy.context.temp_override(window=win2):
                bpy.ops.object.mode_set(mode="EDIT")
            bm_b = bmesh.from_edit_mesh(pix_b.data)
            for idx, face in enumerate(bm_b.faces):
                face.select_set(idx % 2 == 0)
                face.uv_select = idx == 0
                for loop in face.loops:
                    loop.uv_select_vert = loop.uv_select_edge = idx == 0
            bm_b.uv_select_sync_valid = False
            bmesh.update_edit_mesh(pix_b.data, loop_triangles=False, destructive=False)
            pix_before_b_uvs = uvs(pix_b)
            pix_before_b_sel = mesh_and_uv_selection(pix_b)
            for o in layer_a.objects:
                o.select_set(o == pix_a, view_layer=layer_a)
            layer_a.objects.active = pix_a
            pix_refused = False
            with bpy.context.temp_override(window=window()):
                try:
                    pixel_art.setup(pix_a, {"source": "BLANK", "density": 16.0, "colours": 8})
                except uv_layout_refusals.Refusal as error:
                    pix_refused = error.template is uv_layout_refusals.OTHER_EDITING
            checks["two_window_pixel_art_blank_refuses_and_keeps_other_session"] = (
                pix_refused and pix_a.mode == "OBJECT" and "PixelArt" not in pix_a.data.uv_layers
                and pix_b.mode == "EDIT" and uvs(pix_b) == pix_before_b_uvs
                and mesh_and_uv_selection(pix_b) == pix_before_b_sel)
            state["phase"] = "modal_inherited_setup"
            return TICK
        if phase == "modal_inherited_setup":
            # Independent fresh setup for modal inheritance (r3 item 3: does not depend on Pixel Art passing).
            win2 = run["undo_win2"]
            for win in (window(), win2):
                with bpy.context.temp_override(window=win):
                    if bpy.context.mode != "OBJECT":
                        bpy.ops.object.mode_set(mode="OBJECT")
            scene_i = bpy.data.scenes.new("Scene Modal Inherited")
            scene_i.tool_settings.use_uv_select_sync = False
            layer_a = scene_i.view_layers[0]
            layer_b = scene_i.view_layers.new("Inherited Edit Layer")
            col_a = bpy.data.collections.new("Inherit Col A")
            col_b = bpy.data.collections.new("Inherit Col B")
            scene_i.collection.children.link(col_a)
            scene_i.collection.children.link(col_b)
            inh_a = plates(12, 31, scene_i, name="InheritA", collection=col_a)
            inh_b = plates(12, 37, scene_i, name="InheritB", collection=col_b)
            layer_b.layer_collection.children[col_a.name].exclude = True
            window().scene = scene_i
            window().view_layer = layer_a
            win2.scene = scene_i
            win2.view_layer = layer_b
            run.update(inh_scene=scene_i.name, inh_layer_a=layer_a.name, inh_layer_b=layer_b.name,
                       inh_a=inh_a.name, inh_b=inh_b.name)
            state["phase"] = "modal_inherited_prep"
            return TICK
        if phase == "modal_inherited_prep":
            scene_i = bpy.data.scenes[run["inh_scene"]]
            layer_a = scene_i.view_layers[run["inh_layer_a"]]
            layer_b = scene_i.view_layers[run["inh_layer_b"]]
            win2 = run["undo_win2"]
            inh_a, inh_b = bpy.data.objects[run["inh_a"]], bpy.data.objects[run["inh_b"]]
            for win, layer, mesh_obj in ((window(), layer_a, inh_a), (win2, layer_b, inh_b)):
                for o in layer.objects:
                    o.select_set(o == mesh_obj, view_layer=layer)
                layer.objects.active = mesh_obj
                with bpy.context.temp_override(window=win):
                    bpy.ops.object.mode_set(mode="EDIT")
                    bpy.ops.mesh.select_all(action="SELECT")
                    bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.0)
                    bm = bmesh.from_edit_mesh(mesh_obj.data)
                    uv_layer = bm.loops.layers.uv.active
                    for face in bm.faces:
                        for loop in face.loops:
                            loop[uv_layer].uv = (loop[uv_layer].uv.x + 2.0, loop[uv_layer].uv.y)
                    bmesh.update_edit_mesh(mesh_obj.data, loop_triangles=False, destructive=False)
                    bpy.ops.object.mode_set(mode="OBJECT")
            layer_b.objects.active = inh_b
            inh_b.select_set(True, view_layer=layer_b)
            with bpy.context.temp_override(window=win2):
                bpy.ops.object.mode_set(mode="EDIT")
            bm_b = bmesh.from_edit_mesh(inh_b.data)
            for idx, face in enumerate(bm_b.faces):
                face.select_set(idx % 2 == 0)
                face.uv_select = idx == 0
                for loop in face.loops:
                    loop.uv_select_vert = loop.uv_select_edge = idx == 0
            bm_b.uv_select_sync_valid = False
            bmesh.update_edit_mesh(inh_b.data, loop_triangles=False, destructive=False)
            run["inh_before_a"] = uvs(inh_a)
            run["inh_before_b_uvs"] = uvs(inh_b)
            run["inh_before_b_sel"] = mesh_and_uv_selection(inh_b)
            # Assert B's Edit Mode and selection precondition immediately before starting inherited modal layout.
            assert inh_a.mode == "OBJECT" and inh_b.mode == "EDIT" and inh_b.data.is_editmode
            assert mesh_and_uv_selection(inh_b) == run["inh_before_b_sel"]
            inh_a.select_set(True, view_layer=layer_a)
            inh_b.select_set(True, view_layer=layer_a)
            layer_a.objects.active = inh_a
            start([inh_a, inh_b], {"texture_size": 1024, "unwrap": "KEEP", "search": 0, "packer": "QUALITY"}, window())
            state["phase"] = "modal_inherited_run"
            return TICK
        if phase == "modal_inherited_run":
            scene_i = bpy.data.scenes[run["inh_scene"]]
            if running(window()):
                watch(scene_i)
                return TICK
            inh_a, inh_b = bpy.data.objects[run["inh_a"]], bpy.data.objects[run["inh_b"]]
            after_a, after_b = uvs(inh_a), uvs(inh_b)
            checks["modal_inherited_session_kept_open"] = (
                inh_a.mode == "OBJECT" and inh_b.mode == "EDIT"
                and after_a != run["inh_before_a"] and after_b != run["inh_before_b_uvs"]
                and all(-1e-4 <= c <= 1 + 1e-4 for uv in after_a for c in uv)
                and all(-1e-4 <= c <= 1 + 1e-4 for uv in after_b for c in uv)
                and mesh_and_uv_selection(inh_b) == run["inh_before_b_sel"])
            state["phase"] = "local_view_setup"
            return TICK
        if phase == "local_view_setup":
            # MUST 2: Two-window Local View fixture — Window 1 isolates A in Local View (excluding B, though B stays
            # globally visible in layer 1), Window 2 edits B on view layer 2; A packs cleanly and B's session survives.
            win2 = run["undo_win2"]
            for win in (window(), win2):
                with bpy.context.temp_override(window=win):
                    if bpy.context.mode != "OBJECT":
                        bpy.ops.object.mode_set(mode="OBJECT")
            scene_lv = bpy.data.scenes.new("Scene Local View")
            scene_lv.tool_settings.use_uv_select_sync = False
            layer_a = scene_lv.view_layers[0]
            layer_b = scene_lv.view_layers.new("LocalView Edit Layer")
            col_a = bpy.data.collections.new("LocalView Col A")
            col_b = bpy.data.collections.new("LocalView Col B")
            scene_lv.collection.children.link(col_a)
            scene_lv.collection.children.link(col_b)
            lv_a = plates(12, 41, scene_lv, name="LocalViewA", collection=col_a)
            lv_exec = plates(12, 43, scene_lv, name="LocalViewExec", collection=col_a)
            lv_b = plates(12, 47, scene_lv, name="LocalViewB", collection=col_b)
            layer_b.layer_collection.children[col_a.name].exclude = True
            window().scene = scene_lv
            window().view_layer = layer_a
            win2.scene = scene_lv
            win2.view_layer = layer_b
            run.update(lv_scene=scene_lv.name, lv_layer_a=layer_a.name, lv_layer_b=layer_b.name,
                       lv_a=lv_a.name, lv_exec=lv_exec.name, lv_b=lv_b.name)
            state["phase"] = "local_view_prep"
            return TICK
        if phase == "local_view_prep":
            scene_lv = bpy.data.scenes[run["lv_scene"]]
            layer_a = scene_lv.view_layers[run["lv_layer_a"]]
            layer_b = scene_lv.view_layers[run["lv_layer_b"]]
            win2 = run["undo_win2"]
            lv_a = bpy.data.objects[run["lv_a"]]
            lv_exec = bpy.data.objects[run["lv_exec"]]
            lv_b = bpy.data.objects[run["lv_b"]]
            for win, layer, mesh_obj in ((window(), layer_a, lv_a), (window(), layer_a, lv_exec), (win2, layer_b, lv_b)):
                for o in layer.objects:
                    o.select_set(o == mesh_obj, view_layer=layer)
                layer.objects.active = mesh_obj
                with bpy.context.temp_override(window=win):
                    bpy.ops.object.mode_set(mode="EDIT")
                    bpy.ops.mesh.select_all(action="SELECT")
                    bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.0)
                    bm = bmesh.from_edit_mesh(mesh_obj.data)
                    uv_layer = bm.loops.layers.uv.active
                    for face in bm.faces:
                        for loop in face.loops:
                            loop[uv_layer].uv = (loop[uv_layer].uv.x + 2.0, loop[uv_layer].uv.y)
                    bmesh.update_edit_mesh(mesh_obj.data, loop_triangles=False, destructive=False)
                    bpy.ops.object.mode_set(mode="OBJECT")
            # Edit B in Window 2 with distinct mesh & UV selection.
            layer_b.objects.active = lv_b
            lv_b.select_set(True, view_layer=layer_b)
            with bpy.context.temp_override(window=win2):
                bpy.ops.object.mode_set(mode="EDIT")
            bm_b = bmesh.from_edit_mesh(lv_b.data)
            for idx, face in enumerate(bm_b.faces):
                face.select_set(idx % 2 == 0)
                face.uv_select = idx == 0
                for loop in face.loops:
                    loop.uv_select_vert = loop.uv_select_edge = idx == 0
            bm_b.uv_select_sync_valid = False
            bmesh.update_edit_mesh(lv_b.data, loop_triangles=False, destructive=False)
            run["lv_before_a"] = uvs(lv_a)
            run["lv_before_exec"] = uvs(lv_exec)
            run["lv_before_b_uvs"] = uvs(lv_b)
            run["lv_before_b_sel"] = mesh_and_uv_selection(lv_b)
            run["lv_before_b_life"] = uv_layout_snapshot.edit_lifetime(lv_b)
            # Isolate lv_a and lv_exec (excluding lv_b) in Window 1's Local View; lv_b stays globally visible in layer_a.
            for o in layer_a.objects:
                o.select_set(o in (lv_a, lv_exec), view_layer=layer_a)
            layer_a.objects.active = lv_a
            area, region = view3d(window())
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.view3d.localview()
            v3d = area.spaces.active
            assert v3d.local_view is not None
            assert lv_a.visible_get(view_layer=layer_a, viewport=v3d) is True
            assert lv_b.visible_get(view_layer=layer_a, viewport=v3d) is False
            with bpy.context.temp_override(window=window()):
                assert lv_b.visible_get(view_layer=layer_a) is True
            # 1) Unconfined EXEC_DEFAULT in Local View (uv_layout_ui.py execute path).
            for o in layer_a.objects:
                o.select_set(o == lv_exec, view_layer=layer_a)
            layer_a.objects.active = lv_exec
            try:
                with bpy.context.temp_override(window=window(), area=area, region=region):
                    exec_res = bpy.ops.angelo.uv_layout("EXEC_DEFAULT", False, texture_size="1024", packer="FAST")
                exec_err = None
            except RuntimeError as error:
                exec_res, exec_err = set(), str(error)
            exec_after = uvs(lv_exec)
            observed["local_view_exec"] = {
                "res": sorted(exec_res), "err": exec_err, "exec_mode": lv_exec.mode,
                "exec_packed": exec_after != run["lv_before_exec"],
                "b_mode": lv_b.mode, "b_life_kept": uv_layout_snapshot.edit_lifetime(lv_b) == run["lv_before_b_life"],
            }
            checks["two_window_local_view_exec_packs_and_keeps_other_session"] = (
                exec_res == {"FINISHED"} and lv_exec.mode == "OBJECT"
                and exec_after != run["lv_before_exec"]
                and all(-1e-4 <= c <= 1 + 1e-4 for uv in exec_after for c in uv)
                and lv_b.mode == "EDIT" and lv_b.data.is_editmode
                and uv_layout_snapshot.edit_lifetime(lv_b) == run["lv_before_b_life"]
                and uvs(lv_b) == run["lv_before_b_uvs"]
                and mesh_and_uv_selection(lv_b) == run["lv_before_b_sel"])
            # 2) Modal UV Layout in Local View (uv_layout_ui.py invoke + modal + uv_layout steps path).
            for o in layer_a.objects:
                o.select_set(o == lv_a, view_layer=layer_a)
            layer_a.objects.active = lv_a
            try:
                start(lv_a, {"texture_size": 1024, "unwrap": "KEEP", "search": 0, "packer": "QUALITY"}, window())
                run["lv_modal_err"] = None
            except RuntimeError as error:
                run["result"] = ["CANCELLED"]
                run["lv_modal_err"] = str(error)
            state["phase"] = "local_view_run"
            return TICK
        if phase == "local_view_run":
            scene_lv = bpy.data.scenes[run["lv_scene"]]
            if running(window()):
                watch(scene_lv)
                return TICK
            lv_a, lv_b = bpy.data.objects[run["lv_a"]], bpy.data.objects[run["lv_b"]]
            after_a = uvs(lv_a)
            observed["local_view_modal"] = {
                "invoke": run["result"], "err": run.get("lv_modal_err"),
                "a_mode": lv_a.mode, "a_packed": after_a != run["lv_before_a"],
                "b_mode": lv_b.mode, "b_is_editmode": lv_b.data.is_editmode,
                "b_life_kept": uv_layout_snapshot.edit_lifetime(lv_b) == run["lv_before_b_life"],
                "b_uvs_kept": uvs(lv_b) == run["lv_before_b_uvs"],
                "b_sel_kept": lv_b.mode == "EDIT" and lv_b.data.is_editmode
                and mesh_and_uv_selection(lv_b) == run["lv_before_b_sel"],
            }
            checks["two_window_local_view_modal_packs_and_keeps_other_session"] = (
                run["result"] == ["RUNNING_MODAL"] and lv_a.mode == "OBJECT"
                and after_a != run["lv_before_a"]
                and all(-1e-4 <= c <= 1 + 1e-4 for uv in after_a for c in uv)
                and lv_b.mode == "EDIT" and lv_b.data.is_editmode
                and uv_layout_snapshot.edit_lifetime(lv_b) == run["lv_before_b_life"]
                and uvs(lv_b) == run["lv_before_b_uvs"]
                and mesh_and_uv_selection(lv_b) == run["lv_before_b_sel"])
            area, region = view3d(window())
            if area.spaces.active.local_view is not None:
                with bpy.context.temp_override(window=window(), area=area, region=region):
                    bpy.ops.view3d.localview()
            state["phase"] = "modal_finish"
            return TICK
        if phase == "modal_finish":
            win2 = run.get("undo_win2")
            if win2 in list(bpy.context.window_manager.windows):
                with bpy.context.temp_override(window=win2):
                    bpy.ops.wm.window_close()
            state["success"] = all(checks.values())
            state["phase"] = "complete"
            write()
            print("ANGELO_UV_LAYOUT_GUI_OK" if state["success"] else "ANGELO_UV_LAYOUT_GUI_FAILED",
                  json.dumps(sorted(k for k, v in checks.items() if not v)), flush=True)
            if os.environ.get("ANGELO_QA_KEEP_OPEN") != "1":
                bpy.ops.wm.quit_blender()
            return None
    except Exception as error:
        state.update(success=False, phase="failed", error=str(error), traceback=traceback.format_exc())
        write()
        print(state["traceback"], flush=True)
        bpy.ops.wm.quit_blender()
        return None


bpy.app.timers.register(tick, first_interval=1)
