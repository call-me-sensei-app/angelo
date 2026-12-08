# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Temporary objects in one program, through real staged programs (``program_temporaries``).

Parts a program makes join into one object, a cutter it makes is deleted after its boolean is applied, and a text it
makes is converted without keeping it: each used-up object leaves the stage, commit never links it or its data, its
name is free again, and the derived checks pass; one Undo restores the file. A used-up object another one still
needs (a boolean operand, a linked copy) is refused in words. Run only in a disposable instance with the exact Angelo
binary: ``--background --factory-startup --disable-autoexec --python-exit-code 1``. No provider or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-program-temporaries-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import native_programs as native, scene_queries as queries, scene_settings  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import no_stages, commit_operator, commit_qa_job  # noqa: E402

report = {"checks": {}, "paid_requests": 0, "binary_path": bpy.app.binary_path, "version": bpy.app.version_string}
window = bpy.context.window_manager.windows[0]


def check(name, condition):
    report["checks"][name] = bool(condition)
    assert condition, name


def no_used_up():
    """No object a program used up outlives it (program_temporaries keeps one off the stage until it ends)."""
    return not any(name.startswith("__angelo_used_") for name in bpy.data.objects.keys())


def settle(job):
    for _ in range(200):
        result = job.poll()
        if result.get("final") or result.get("ready_to_commit"):
            return result
    raise AssertionError("cooperative native program did not settle")


def commit(job):
    result = commit_qa_job(job)
    report.setdefault("results", []).append({key: job.result.get(key) for key in ("status", "error")})
    return "FINISHED" in result and job.result.get("status") == "committed"


def binding(obj):
    return {"handle": queries.object_handle(obj), "revision": queries.object_revision(window, obj)}


def run(operations, writes=(), scene=None, reads=()):
    write_set = [binding(obj) for obj in writes]
    if scene is not None:  # The bound scene (scene_settings.execute), for marker_edit.
        write_set.append({"handle": scene["handle"], "revision": scene["revision"]})
    arguments = validate_call("angelo_scene_program", {"mode": "APPLY", "write_set": write_set,
                                                       "read_set": [binding(obj) for obj in reads],
                                                       "operations": operations})
    job = native.begin(window, "angelo_scene_program", arguments)
    return job, settle(job)


def passed(job):
    return bool(job.result.get("checks")) and all(row.get("passed") for row in job.result["checks"])


def failed_with(result, code):
    # The whole refusal the model gets, serialized, is swept for private names at the end (stage_words).
    report.setdefault("refusals", []).append(json.dumps(result, default=str))
    return result.get("status") == "failed" and code in (result.get("error") or "")


def cube(alias, name, size=1.0, location=(0, 0, 0)):
    return {"kind": "create_primitive", "target": None,
            "parameters": {"primitive": "CUBE", "name": name, "alias": alias, "size": size, "location": list(location)}}


def step(kind, target, **parameters):
    return {"kind": kind, "target": target, "parameters": parameters}


def baseline(message):
    bpy.ops.ed.undo_push(message=message)
    queries.invalidate()


def undo():
    bpy.ops.ed.undo()
    queries.invalidate()


def counts():
    return len(bpy.data.objects), len(bpy.data.meshes), len(bpy.data.curves)


def parts_join():
    baseline("parts QA")
    before = counts()
    job, staged = run([cube("base", "QA Lamp"), cube("pole", "QA Pole", location=(0, 0, 1)),
                       cube("$cap", "QA Cap", location=(0, 0, 2)),  # Declared as its references spell it.
                       step("object_join", "$base", sources=["$pole", "$cap"])])
    check("parts_ready", staged.get("ready_to_commit"))
    check("parts_commit", commit(job) and passed(job))
    lamp = window.scene.objects.get("QA Lamp")
    check("parts_one_object", no_used_up() and lamp is not None and len(lamp.data.vertices) == 24
          and not {"QA Pole", "QA Cap"} & set(bpy.data.objects.keys()))
    check("parts_no_leftover_data", counts() == (before[0] + 1, before[1] + 1, before[2])
          and not {"QA Pole", "QA Cap"} & set(bpy.data.meshes.keys()))
    undo()
    check("parts_one_undo", counts() == before and "QA Lamp" not in bpy.data.objects and no_stages())


def cutter():
    baseline("cutter QA")
    block = window.scene.objects["Cube"]
    before = counts()
    job, staged = run([cube("cutter", "QA Cutter", size=1.2, location=(1, 0, 0)),
                       step("modifier_add", queries.object_handle(block), type="BOOLEAN", name="QA Cut",
                            settings={"operand": "$cutter", "operation": "DIFFERENCE"}),
                       step("modifier_apply", queries.object_handle(block), modifier="QA Cut"),
                       step("object_delete", "$cutter")], writes=[block])
    check("cutter_commit", commit(job) and passed(job))
    block = window.scene.objects["Cube"]
    check("cutter_cut_and_gone", no_used_up() and len(block.data.vertices) > 8 and not block.modifiers
          and "QA Cutter" not in bpy.data.objects and counts()[0] == before[0])
    undo()
    block = window.scene.objects["Cube"]
    check("cutter_one_undo", len(block.data.vertices) == 8 and counts() == before and no_stages())
    job, result = run([cube("cutter", "QA Cutter", size=1.2, location=(1, 0, 0)),
                       step("modifier_add", queries.object_handle(block), type="BOOLEAN", name="QA Cut",
                            settings={"operand": "$cutter", "operation": "DIFFERENCE"}),
                       step("object_delete", "$cutter")], writes=[block])
    check("cutter_still_used_refused", failed_with(result, "OBJECT_IN_USE")
          and not window.scene.objects["Cube"].modifiers and no_stages())


def linked_root():
    job, result = run([cube("unit", "QA Unit"),
                       step("object_duplicate", None, source="$unit", alias="twin", linked=True),
                       step("object_delete", "$unit")])
    check("linked_root_refused", failed_with(result, "SHARED_DATA") and "QA Unit" not in bpy.data.objects
          and no_stages())


def name_freed():
    baseline("name QA")
    job, _ = run([cube("first", "QA Shrub"), step("object_delete", "$first"), cube("second", "QA Shrub")])
    check("name_freed_commit", commit(job) and passed(job))
    check("name_freed_exact", no_used_up() and "QA Shrub" in window.scene.objects and "QA Shrub.001" not in bpy.data.objects)
    undo()


def convert_away():
    """A text made and converted without keeping it, named or not, commits under its own name (break-it M-1)."""
    for label, name in (("named", "QA Sign"), ("unnamed", None)):
        baseline("convert QA " + label)
        before = counts()
        parameters = {"source": "$sign", "alias": "sign_mesh", "keep_original": False}
        if name:
            parameters["name"] = name
        job, staged = run([{"kind": "create_object", "target": None, "parameters": {
            "type": "TEXT", "name": "QA Sign", "alias": "sign", "body": "OPEN", "extrude": .05}},
            {"kind": "object_convert", "target": None, "parameters": parameters}])
        check("convert_%s_commit" % label, commit(job) and passed(job))
        sign = window.scene.objects.get("QA Sign")
        check("convert_%s_own_name" % label, sign is not None and sign.type == "MESH"
              and "QA Sign.001" not in bpy.data.objects and counts() == (before[0] + 1, before[1] + 1, before[2]))
        undo()
        check("convert_%s_one_undo" % label, counts() == before and no_stages())


def held_by_data():
    """A made object a camera focuses on is still needed: refused, never nulled silently (break-it S-3)."""
    job, result = run([{"kind": "camera_create", "target": None, "parameters": {"name": "QA Cam", "alias": "cam"}},
                       cube("target", "QA Focus"),
                       step("property_set", "$cam", values={"data.dof.focus_object": {"object": "$target"}}),
                       step("object_delete", "$target")])
    check("focus_in_use_refused", failed_with(result, "OBJECT_IN_USE") and no_stages())


def held_by_existing():
    """An existing camera focusing on a made target keeps it: refused in the names the model knows, never the
    stage's private copy names (break-it F2 be5cff256e9 S-1)."""
    camera = window.scene.objects["Camera"]
    job, result = run([cube("target", "QA Focus"),
                       step("property_set", queries.object_handle(camera),
                            values={"data.dof.focus_object": {"object": "$target"}}),
                       step("object_delete", "$target")], writes=[camera])
    error = result.get("error") or ""
    check("existing_focus_refused", failed_with(result, "OBJECT_IN_USE") and "Object 'Camera'" in error
          and "__angelo_" not in json.dumps(job.result, default=str) and no_stages())


def parented():
    """A made parent with a child still on the stage is refused CHILDREN; once the child is used up it no longer
    counts as a child (Blender's delete removes it), so the parent can be used up, joined into or applied."""
    def parent(child, to):
        return step("parent_set", child, parent=to, keep_transform=False)
    job, result = run([cube("post", "QA Post"), cube("cap", "QA Cap", location=(0, 0, 1)), parent("$cap", "$post"),
                       step("object_delete", "$post")])
    check("parent_with_child_refused", failed_with(result, "CHILDREN") and no_stages())
    baseline("parented QA")
    job, _ = run([cube("post", "QA Post"), cube("cap", "QA Cap", location=(0, 0, 1)), parent("$cap", "$post"),
                  step("object_delete", "$cap"), step("object_delete", "$post"),
                  cube("base", "QA Base"), cube("knob", "QA Knob", location=(0, 0, 1)), parent("$knob", "$base"),
                  step("object_join", "$base", sources=["$knob"]), step("transform_apply", "$base", scale=True)])
    check("used_up_child_commit", commit(job) and passed(job))
    base = window.scene.objects.get("QA Base")
    check("used_up_child_gone", no_used_up() and base is not None and len(base.data.vertices) == 16
          and not base.children and not {"QA Post", "QA Cap", "QA Knob"} & set(bpy.data.objects.keys()))
    undo()


def held_by_used_up():
    """What a used-up object's data pointed at is free once it is used up: the camera that focused on a made
    target is deleted first, then the target."""
    baseline("held by used-up QA")
    job, _ = run([{"kind": "camera_create", "target": None, "parameters": {"name": "QA Cam", "alias": "cam"}},
                  cube("target", "QA Focus"),
                  step("property_set", "$cam", values={"data.dof.focus_object": {"object": "$target"}}),
                  step("object_delete", "$cam"), step("object_delete", "$target"), cube("keep", "QA Keep")])
    check("held_by_used_up_commit", commit(job) and passed(job))
    check("held_by_used_up_gone", no_used_up() and not {"QA Cam", "QA Focus"} & set(bpy.data.objects.keys())
          and "QA Keep" in window.scene.objects)
    undo()


def marker_bound():
    """A made camera a timeline marker binds is still needed: refused before staging ends, never left on a marker
    commit cannot map (break-it F1 f017f5a758d S-1). The marker made it the scene's camera (Blender switches to a
    marker's camera), so with the marker removed the refusal names the scene camera; with that set back too, it can
    be deleted."""
    scene = scene_settings.execute(window, {})
    camera = {"kind": "camera_create", "target": None, "parameters": {"name": "QA Shot Cam", "alias": "shot"}}
    marker = step("marker_edit", scene["handle"], operation="ADD", name="QA Shot", frame=50, camera="$shot")
    job, result = run([camera, marker, step("object_delete", "$shot")], scene=scene)
    check("marker_camera_refused", failed_with(result, "OBJECT_IN_USE") and "a timeline marker) uses" in result["error"]
          and no_stages())
    baseline("marker QA")
    scene = scene_settings.execute(window, {})  # A baseline reads the file anew: handles too.
    marker = step("marker_edit", scene["handle"], operation="ADD", name="QA Shot", frame=50, camera="$shot")
    markers, live = len(window.scene.timeline_markers), window.scene.camera
    removed = step("marker_edit", scene["handle"], operation="REMOVE", marker="QA Shot")
    job, result = run([camera, marker, removed, step("object_delete", "$shot")], scene=scene)
    check("marker_removed_names_camera", failed_with(result, "OBJECT_IN_USE") and "the scene (its camera) uses" in result["error"]
          and no_stages())
    restored = step("property_set", scene["handle"], values={"camera": queries.object_handle(live)})
    job, _ = run([camera, marker, removed, restored, step("object_delete", "$shot"), cube("keep", "QA Keep")],
                 scene=scene, reads=[live])
    check("marker_removed_commit", commit(job) and passed(job))
    check("marker_removed_gone", no_used_up() and "QA Shot Cam" not in bpy.data.objects
          and len(window.scene.timeline_markers) == markers and window.scene.camera == live
          and "QA Keep" in window.scene.objects)
    undo()


def holder_chains():
    """The keeper walk through IDs between (``program_holders.keepers``), on data built directly: programs cannot
    point a node at an object today (node settings take no object), so this pins the walk itself (break-it F1
    f017f5a758d S-2, N-4): a material whose TexCoord node points at the target, three node groups deep, is kept by a
    surviving object that uses it and by nothing once only used-up objects use it; an ID nothing holds keeps it."""
    from angelo_agent.program_names import USED
    from angelo_agent.program_holders import keepers

    def _survivor(block, consuming, used):
        return keepers([block], consuming, used).get(block)
    made = []
    try:
        target = bpy.data.objects.new("QA Chain Target", None)
        inner = bpy.data.node_groups.new("QA Chain Inner", "ShaderNodeTree")
        inner.nodes.new("ShaderNodeTexCoord").object = target
        middle = bpy.data.node_groups.new("QA Chain Middle", "ShaderNodeTree")
        middle.nodes.new("ShaderNodeGroup").node_tree = inner
        outer = bpy.data.node_groups.new("QA Chain Outer", "ShaderNodeTree")
        outer.nodes.new("ShaderNodeGroup").node_tree = middle
        material = bpy.data.materials.new("QA Chain Paint")
        if material.node_tree is None:
            material.use_nodes = True
        material.node_tree.nodes.new("ShaderNodeGroup").node_tree = outer  # Past round 2's four-ID bound.
        mesh = bpy.data.meshes.new("QA Chain Mesh")
        mesh.materials.append(material)
        used = bpy.data.objects.new(USED + "qa0chain0000", mesh)  # Unlinked, as consume leaves it.
        made += [target, used, mesh, material, outer, middle, inner]
        check("chain_free_when_only_used_up", _survivor(inner, target, {used.name}) is None)
        check("chain_kept_unless_recorded", _survivor(inner, target, set()) == used)
        keep = bpy.data.objects.new("QA Chain Keep", mesh)
        made.insert(0, keep)
        window.scene.collection.objects.link(keep)
        check("chain_kept_by_survivor", _survivor(inner, target, {used.name}) == keep)
        orphan = bpy.data.node_groups.new("QA Chain Orphan", "ShaderNodeTree")
        orphan.nodes.new("ShaderNodeTexCoord").object = target
        made.append(orphan)
        check("chain_kept_by_orphan", _survivor(orphan, target, {used.name}) == orphan)
        # The object's own data pointing back at it goes with it (break-it F1 N-4): a camera focusing on itself, which
        # a program cannot set (property_set refuses a target pointing at itself).
        lens = bpy.data.cameras.new("QA Self Lens")
        selfish = bpy.data.objects.new("QA Self Cam", lens)
        lens.dof.focus_object = selfish
        made[:0] = [selfish, lens]
        check("self_focus_goes_with_it", _survivor(lens, selfish, set()) is None)
    finally:
        for block in made:
            for collection in (bpy.data.objects, bpy.data.meshes, bpy.data.cameras, bpy.data.materials,
                               bpy.data.node_groups):
                if block in collection[:]:
                    collection.remove(block)
                    break


def shape_keys():
    """A made mesh with shape keys used up: its Key goes with it, and commit meets no freed ID (break-it S-4)."""
    baseline("shape key QA")
    keys = len(bpy.data.shape_keys)
    job, _ = run([cube("head", "QA Head"), step("shape_key_add", "$head", name="Smile"),  # Its Basis comes first.
                  step("object_delete", "$head"),
                  cube("keep", "QA Keep")])
    check("shape_keys_commit", commit(job) and passed(job))
    check("shape_keys_gone", no_used_up() and "QA Head" not in bpy.data.objects and len(bpy.data.shape_keys) == keys
          and "QA Keep" in window.scene.objects)
    undo()


def intents():
    """A collection link and a visibility the program gave a made object leave with it (break-it N-4)."""
    shelf = bpy.data.collections.new("QA Shelf")
    window.scene.collection.children.link(shelf)
    baseline("intents QA")
    job, _ = run([cube("a", "QA Part A"), cube("b", "QA Part B", location=(2, 0, 0)),
                  step("collection_link", "$b", collection="QA Shelf"), step("object_join", "$a", sources=["$b"]),
                  cube("v", "QA Hidden"), step("visibility_set", "$v", hidden=True), step("object_delete", "$v")])
    check("intents_commit", commit(job) and passed(job))
    part = window.scene.objects.get("QA Part A")
    check("intents_survivor_only", no_used_up() and part is not None and len(part.data.vertices) == 16
          and not {"QA Part B", "QA Hidden"} & set(bpy.data.objects.keys()) and not shelf.objects)
    undo()


def claimed():
    """A made object holding a name a deletion later releases, used up: no private name anywhere (break-it N-1)."""
    baseline("claim QA")
    block = window.scene.objects["Cube"]
    job, _ = run([cube("fresh", "Cube"), step("object_delete", queries.object_handle(block)),
                  step("object_delete", "$fresh")], writes=[block])
    check("claimed_commit", commit(job) and passed(job))
    check("claimed_no_private_name", no_used_up() and "Cube" not in bpy.data.objects
          and "__angelo_" not in json.dumps(job.result, default=str)
          and not any(name.startswith("__angelo_") for name in bpy.data.objects.keys()))
    undo()


def cut_then_material():
    """A made box cut by a made cutter, then given its material: the Boolean's empty slot is filled where the program
    planned it (program_material_slots.FILL); a cutter with its own material adds a held slot, still refused."""
    def program(cutter_material):
        operations = [cube("box", "QA Bed", size=2), cube("cutter", "QA Hollow", size=1.6, location=(0, 0, 0.5))]
        if cutter_material:
            operations.append(step("material_principled", "$cutter", name="QA Cutter Paint", inputs={}))
        return operations + [
            step("modifier_add", "$box", type="BOOLEAN", name="QA Hollow Cut",
                 settings={"operand": "$cutter", "operation": "DIFFERENCE"}),
            step("modifier_apply", "$box", modifier="QA Hollow Cut"), step("object_delete", "$cutter"),
            step("material_principled", "$box", name="QA Bed Wood", inputs={"Base Color": [0.4, 0.25, 0.1, 1]})]
    baseline("cut material QA")
    job, _ = run(program(False))
    check("cut_material_commit", commit(job) and passed(job))
    bed = window.scene.objects.get("QA Bed")
    check("cut_material_fills_the_slot", no_used_up() and bed is not None and [slot.material.name if slot.material else None
                                                              for slot in bed.material_slots] == ["QA Bed Wood"]
          and len(bed.data.vertices) > 8 and "QA Hollow" not in bpy.data.objects)
    undo()
    job, result = run(program(True))
    check("cut_material_held_slot_refused", result.get("status") == "failed" and "slot" in (result.get("error") or "")
          and no_stages())


def stage_refusal():
    """The stage refuses a used-up alias on its own, whatever reached it (action_context.resolve)."""
    from angelo_agent.action_context import StagedActionContext
    from angelo_agent.refusal_codes import RefusalError
    scene = bpy.data.scenes.new("QA Stage Scene")
    try:
        context = StagedActionContext(scene, scene.collection, extras={"consumed": ["$gone"]})
        try:
            context.resolve("$gone")
            refused = False
        except RefusalError as error:
            refused = "used up" in str(error)
        check("stage_refuses_used_up_alias", refused)
    finally:
        bpy.data.scenes.remove(scene)


def run_checks():
    bpy.context.preferences.edit.use_global_undo = True
    native.register()
    bpy.utils.register_class(commit_operator(report))
    queries.invalidate()
    parts_join()
    cutter()
    linked_root()
    name_freed()
    convert_away()
    held_by_data()
    held_by_existing()
    parented()
    held_by_used_up()
    marker_bound()
    holder_chains()
    shape_keys()
    intents()
    claimed()
    stage_refusal()
    cut_then_material()
    check("no_stage_residue", no_stages() and not native.runtime_is_staging() and no_used_up())
    check("no_private_name_in_any_refusal", report["refusals"] and not any("__angelo_" in error
                                                                            for error in report["refusals"]))
    report["success"] = True


try:
    run_checks()
except Exception:
    report.update(success=False, error=traceback.format_exc())
finally:
    native.cleanup_all()
(OUT / "program-temporaries.json").write_text(json.dumps(report, indent=2, default=str))
print("ANGELO_PROGRAM_TEMPORARIES", json.dumps({key: report.get(key) for key in ("success", "paid_requests")}), flush=True)
assert report.get("success"), report.get("error")
