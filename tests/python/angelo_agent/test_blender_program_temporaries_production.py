# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Temporary objects through the production path: Controller admission, approval, ``CommitScope`` and Undo.

One program deletes an object the person had (an approved deletion, sealed by the native commit scope) and, in the
same program, builds a lamp from parts it joins and deletes a cutter it made after applying its boolean
(``program_temporaries``). The commit removes exactly the person's object, links only the lamp and the cut block,
leaves no part, cutter or their data, and one Undo and Redo give the states before and after it back (break-it
747de59edcd N-5). Run in a disposable instance with the exact Angelo binary: ``--background --factory-startup
--disable-autoexec --python-exit-code 1``. No provider or paid call.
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

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-program-temporaries-production-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path[:0] = [str(ROOT / "scripts/addons_core"), str(Path(__file__).resolve().parent)]
from angelo_agent import agent_workspace_ui, native_programs as native, program_undo  # noqa: E402
from angelo_agent import scene_queries as queries  # noqa: E402
from program_production_helpers import production_call, production_controller  # noqa: E402

REPORT = {"checks": {}, "cases": {}, "paid_requests": 0, "binary_path": bpy.app.binary_path,
          "version": bpy.app.version_string}


def check(name, value, **details):
    REPORT["checks"][name] = bool(value)
    if details:
        REPORT["cases"][name] = details
    assert value, (name, details)


def window():
    return bpy.context.window_manager.windows[0]


def entry(obj):
    return {"handle": queries.object_handle(obj), "revision": queries.object_revision(window(), obj)}


def cube(alias, name, size=1.0, location=(0, 0, 0)):
    return {"kind": "create_primitive", "target": None,
            "parameters": {"primitive": "CUBE", "name": name, "alias": alias, "size": size, "location": list(location)}}


def step(kind, target, **parameters):
    return {"kind": kind, "target": target, "parameters": parameters}


def fixture():
    """A saved file opened again: the load starts the document's Undo history (keep_background_document)."""
    old = bpy.data.objects.new("QA Old Sign", bpy.data.meshes.new("QA Old Sign Mesh"))
    old.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    bpy.context.scene.collection.objects.link(old)
    path = OUT / "fixture.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True)
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    queries.invalidate()


def state():
    return (sorted(bpy.data.objects.keys()), len(bpy.data.meshes), len(bpy.context.scene.objects["Cube"].data.vertices))


def cases(controller):
    old, block = bpy.data.objects["QA Old Sign"], bpy.data.objects["Cube"]
    before = state()
    result = production_call(controller, window(), "temporaries", "angelo_scene_program", {
        "mode": "APPLY", "read_set": [], "write_set": [entry(old), entry(block)], "expected_checks": [],
        "operations": [cube("base", "QA Lamp", location=(4, 0, 0)), cube("pole", "QA Pole", location=(4, 0, 1)),
                       step("object_join", "$base", sources=["$pole"]),
                       cube("cutter", "QA Cutter", size=1.2, location=(1, 0, 0)),
                       step("modifier_add", queries.object_handle(block), type="BOOLEAN", name="QA Cut",
                            settings={"operand": "$cutter", "operation": "DIFFERENCE"}),
                       step("modifier_apply", queries.object_handle(block), modifier="QA Cut"),
                       step("object_delete", "$cutter"), step("object_delete", queries.object_handle(old))]})
    REPORT["cases"]["temporaries"] = {key: result.get(key) for key in ("ok", "status", "error", "undoable")}
    check("production_commit", result.get("ok"), error=result.get("error"))
    after = state()
    check("only_the_persons_object_deleted", "QA Old Sign" not in after[0] and "QA Lamp" in after[0]
          and not {"QA Pole", "QA Cutter"} & set(after[0]) and after[2] > 8, objects=after[0])
    check("no_temporary_data", not {"QA Pole", "QA Cutter"} & set(bpy.data.meshes.keys())
          and not any(name.startswith("__angelo_used_") for name in bpy.data.objects.keys()))
    check("no_private_name_in_result", "__angelo_" not in json.dumps(result, default=str))
    bpy.ops.ed.undo()
    check("one_undo_restores", state() == before, state=state())
    bpy.ops.ed.redo()
    check("redo_restores_after", state()[0] == after[0] and state()[2] == after[2], state=state())


def run_all():
    classes = []
    try:
        bridge = program_undo.native_bridge()
        check("native_undo_bridge_available", bridge is not None)
        program_undo.keep_background_document()
        fixture()
        check("the_loaded_document_has_undo_history", program_undo.keep_background_document())
        bpy.context.preferences.edit.use_global_undo = True
        native.register()
        classes = [c for c in agent_workspace_ui.workspace_operators()
                   if getattr(c, "bl_idname", "") == "angelo.commit_native_job"]
        for cls in classes:
            bpy.utils.register_class(cls)
        with production_controller(OUT) as controller:
            cases(controller)
        check("no_stage_residue", not any(scene.get("_angelo_program_stage") for scene in bpy.data.scenes)
              and not native.runtime_is_staging())
        REPORT["success"] = True
    except Exception:
        REPORT.update(success=False, error=traceback.format_exc())
    finally:
        native.cleanup_all()
        for cls in reversed(classes):
            with contextlib.suppress(Exception):
                bpy.utils.unregister_class(cls)
    (OUT / "program-temporaries-production.json").write_text(json.dumps(REPORT, indent=2, default=str))
    print("ANGELO_PROGRAM_TEMPORARIES_PRODUCTION",
          json.dumps({key: REPORT.get(key) for key in ("success", "paid_requests")}), flush=True)
    assert REPORT.get("success"), REPORT.get("error")


run_all()
