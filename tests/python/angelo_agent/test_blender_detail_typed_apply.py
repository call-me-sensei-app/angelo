# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent applying a paneled object's transform, through the production paths (doc/angelo/detail_kit.rst).

* A typed program (``angelo_scene_program``, ``transform_apply``) cannot target the object: its exact revision is
  unavailable while a Geometry Nodes modifier holds string sockets (``scene_metadata``: ``unread_string_socket``;
  the panels group's named attributes), so the program is refused before anything is staged; checked: refused,
  nothing changed.
* The agent's script route (``angelo_execute_python``, approved as a person would, ``qa_person``, through an
  operator with the add-on's apply operator's Undo step, as ``test_blender_script_rollback`` does) runs
  ``object.transform_apply``: the frame handler (``detail_frame``) keeps the frame; checked: the transform is
  applied, the panels' world shape is the same, one Undo brings the old transform and shape back and Redo the
  applied one.
* Deleting the paneled object and Undo bring it back as new wrappers; checked: the frame handler holds it again and
  an Apply after a turn keeps the world shape.

Background, no account or network. Writes detail-typed-apply.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import contextlib
import json
import tempfile
import traceback
from pathlib import Path

import bpy
import numpy as np

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-typed-apply"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path[:0] = [str(ROOT / "scripts/addons_core"), str(Path(__file__).resolve().parent)]
from angelo_agent import agent_workspace_ui, detail_system, detail_ui, native_programs as native  # noqa: E402
from angelo_agent import program_undo, scene_queries as queries  # noqa: E402
from program_production_helpers import production_call, production_controller  # noqa: E402

REPORT = {"checks": {}, "details": {}}


def check(name, value, detail=""):
    REPORT["checks"][name] = bool(value)
    REPORT["details"][name] = str(detail)


def window():
    return bpy.context.window_manager.windows[0]


def world(obj):
    source = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = source.to_mesh()
    try:
        return detail_system._world_points(mesh, obj.matrix_world), len(mesh.polygons)
    finally:
        source.to_mesh_clear()


def same(a, b):
    return a[1] == b[1] and a[0].shape == b[0].shape and float(np.abs(a[0] - b[0]).max()) < 1e-4


def fixture():
    """A paneled hull with a rotation and an uneven scale, saved and opened again (the document's Undo history)."""
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    hull = bpy.context.active_object
    hull.name, hull.scale, hull.rotation_euler = "Hull", (2.0, 1.0, 0.5), (0.0, 0.0, 0.5)
    bpy.context.view_layer.update()
    detail_ui.apply_panels(bpy.context, hull, {"faces": "FACING", "direction": [0.0, 0.0, 1.0], "angle": 5.0,
                                               "panel_size": 0.4, "raise_chance": 1.0, "recess_chance": 0.0})
    path = OUT / "fixture.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True)
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    queries.invalidate()


def entry(obj):
    return {"handle": queries.object_handle(obj), "revision": queries.object_revision(window(), obj)}


APPLY = ("obj = bpy.data.objects['Hull']\n"
         "with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj], "
         "selected_editable_objects=[obj]):\n"
         "    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)\n"
         "result = {'applied': True}\n")


LAST = {}
QA_OPERATORS = {"apply_approved_tool": "qa_detail_script", "apply_approved_script": "qa_detail_script_grouped"}


def qa_operators():
    """The add-on's apply operators in what matters here: their Undo step (grouped where a script has a restore
    point), running the approved call through the reviewed executor."""
    from angelo_agent import script_errors
    from angelo_agent.blender_tools import BlenderExecutor
    from qa_person import reviewing

    class ANGELO_OT_qa_detail_script(bpy.types.Operator):
        bl_idname = "angelo.qa_detail_script"
        bl_label = script_errors.STEP
        bl_options = {"UNDO"}
        code: bpy.props.StringProperty()

        def execute(self, context):
            LAST.update(reviewing(BlenderExecutor)(context.window_manager.windows[0]).execute(
                "angelo_execute_python", {"description": "Apply Hull's rotation and scale", "code": self.code}))
            return {"CANCELLED"} if LAST.get("main_data_restored") else {"FINISHED"}

    return [ANGELO_OT_qa_detail_script,
            script_errors.grouped(ANGELO_OT_qa_detail_script, QA_OPERATORS[script_errors.APPLY_SCRIPT])]


def run_script(code):
    from angelo_agent import script_errors
    name = script_errors.apply_operator(bpy, window(), "angelo_execute_python")
    LAST.clear()
    with bpy.context.temp_override(window=window()):
        getattr(bpy.ops.angelo, QA_OPERATORS[name])("EXEC_DEFAULT", True, code=code)
    return dict(LAST, operator=name)


def cases(controller):
    from angelo_agent.scene_read_values import SceneQueryError
    hull = window().scene.objects["Hull"]
    before = world(hull)
    try:
        revision = entry(hull)
        refused = production_call(controller, window(), "apply", "angelo_scene_program", {
            "mode": "APPLY", "read_set": [], "write_set": [revision], "expected_checks": [],
            "operations": [{"kind": "transform_apply", "target": queries.object_handle(hull),
                            "parameters": {"rotation": True, "scale": True}}]})
        reason = refused.get("error") if not refused.get("ok") else "committed"
    except SceneQueryError as error:
        reason = str(error)
    hull = window().scene.objects["Hull"]
    # The fence itself: the holder's exact revision is unavailable (its string sockets are not read), so the typed
    # program never reaches a commit that would have to carry the panels frame and record.
    check("typed_program_refused_and_nothing_changed", reason.startswith("Exact program revision unavailable")
          and "unread_string_socket" in reason and same(before, world(hull)), reason)
    result = run_script(APPLY)
    hull = window().scene.objects["Hull"]
    bpy.context.view_layer.update()
    after = world(hull)
    check("approved_script_apply_commits", result.get("success"), result.get("error"))
    check("approved_script_apply_applied", np.allclose(np.array(hull.matrix_world)[:3, :3], np.eye(3), atol=1e-6),
          np.array(hull.matrix_world).round(4).tolist())
    check("approved_script_apply_keeps_the_world_shape", same(before, after),
          "%d -> %d faces, max move %s" % (before[1], after[1], float(np.abs(before[0] - after[0]).max())
                                            if before[0].shape == after[0].shape else "-"))
    with bpy.context.temp_override(window=window()):
        stepped = bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    hull = window().scene.objects["Hull"]
    undone = world(hull)
    check("undo_restores_transform_and_shape", same(before, undone)
          and not np.allclose(np.array(hull.matrix_world)[:3, :3], np.eye(3), atol=1e-6),
          "undo %s, operator %s, undo field %s, matrix %s, faces %d -> %d" % (
              sorted(stepped), result.get("operator"), result.get("undo"),
              np.array(hull.matrix_world)[:3, :3].round(3).tolist(), before[1], undone[1]))
    with bpy.context.temp_override(window=window()):
        stepped = bpy.ops.ed.redo()
    bpy.context.view_layer.update()
    hull = window().scene.objects["Hull"]
    redone = world(hull)
    check("redo_applies_again_with_the_same_shape", same(before, redone)
          and np.allclose(np.array(hull.matrix_world)[:3, :3], np.eye(3), atol=1e-6),
          "redo %s, matrix %s, faces %d -> %d" % (
              sorted(stepped), np.array(hull.matrix_world)[:3, :3].round(3).tolist(), before[1], redone[1]))


def deleted_then_undone():
    """Delete the paneled hull, then Undo: Undo rebuilds every data-block, so the hull and its panels group come back
    as new wrappers; the frame handler holds it again and an Apply after a turn keeps the world shape."""
    from angelo_agent import detail_frame
    hull = window().scene.objects["Hull"]
    with bpy.context.temp_override(window=window(), active_object=hull, object=hull, selected_objects=[hull],
                                   selected_editable_objects=[hull]):
        bpy.ops.object.delete("EXEC_DEFAULT", True)
    bpy.context.view_layer.update()
    gone = "Hull" not in window().scene.objects and not any(o.name == "Hull" for o in detail_frame.holders())
    with bpy.context.temp_override(window=window()):
        stepped = bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    hull = window().scene.objects.get("Hull")
    held = hull is not None and hull.name in {o.name for o in detail_frame.holders()}
    check("undo_brings_a_deleted_paneled_object_back_held", gone and held,
          "deleted %s, undo %s, held %s" % (gone, sorted(stepped), held))
    if hull is None:
        return
    hull.rotation_euler.z += 0.4
    bpy.context.view_layer.update()
    before = world(hull)
    with bpy.context.temp_override(window=window(), active_object=hull, object=hull, selected_objects=[hull],
                                   selected_editable_objects=[hull]):
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    bpy.context.view_layer.update()
    after = world(hull)
    check("apply_after_the_undo_keeps_the_world_shape", same(before, after)
          and np.allclose(np.array(hull.matrix_world)[:3, :3], np.eye(3), atol=1e-6),
          "%d -> %d faces" % (before[1], after[1]))


def run_all():
    classes = []
    try:
        detail_ui.register()   # The add-on is not enabled in a factory-startup background run.
        program_undo.native_bridge()
        program_undo.keep_background_document()
        fixture()
        program_undo.keep_background_document()
        bpy.context.preferences.edit.use_global_undo = True
        native.register()
        classes = [c for c in agent_workspace_ui.workspace_operators()
                   if getattr(c, "bl_idname", "") == "angelo.commit_native_job"] + qa_operators()
        for cls in classes:
            bpy.utils.register_class(cls)
        with production_controller(OUT) as controller:
            cases(controller)
        deleted_then_undone()
    except Exception:
        REPORT["error"] = traceback.format_exc()
    finally:
        native.cleanup_all()
        for cls in reversed(classes):
            with contextlib.suppress(Exception):
                bpy.utils.unregister_class(cls)
    REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
    REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"] and "error" not in REPORT
    (OUT / "detail-typed-apply.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_DETAIL_TYPED_APPLY", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"),
          flush=True)
    sys.exit(0 if REPORT["success"] else 1)


run_all()
