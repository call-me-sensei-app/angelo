# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``anim_layer`` program kind through real staged programs (doc/angelo/animation_layers.rst, "Agent").

On a bouncing cube and an armature: ADD the feature guide's own example (a bone correction layer; nothing live changes
before commit, the layer plays its share after it), SET (rename, influence, mute), ACTIVATE, MOVE (its index checked),
MERGE_DOWN keeping every frame, FLATTEN, REMOVE; ADD on an object with no animation (its Action and slot named after
the live object); each committed in one Undo step with its stated ``nla`` layer checks passing, Redo replaying it; the
refusals, each by its reason code (anim_layer_rules): no such layer, a taken name, the bottom layer merged, a merge
range shorter than the scene's, too many keys, an Action shared with another object, a key path the object lacks, a
path into another datablock (parent), the object data's channels (data., shape keys), names and matrices. A
constraint's target and a driven channel are refused on the run route in test_blender_anim_layer_rules (a driver with
an expression already leaves the object without an exact revision a program can bind). Run only in a disposable
headless factory-startup instance; no provider or paid call.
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
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-anim-layers-agent-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import native_programs as native, scene_queries as queries, feature_guide  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import no_stages, commit_operator  # noqa: E402

report = {"checks": {}, "paid_requests": 0, "binary_path": bpy.app.binary_path}
window = bpy.context.window_manager.windows[0]


def check(name, condition, detail=None):
    report["checks"][name] = bool(condition)
    if detail is not None:
        report.setdefault("details", {})[name] = detail
    assert condition, name


def settle(job):
    for _ in range(400):
        result = job.poll()
        if result.get("final") or result.get("ready_to_commit"):
            return result
    raise AssertionError("cooperative native program did not settle")


def commit(job):
    result = bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
    report.setdefault("results", []).append({key: job.result.get(key) for key in ("status", "error")})
    return "FINISHED" in result and job.result.get("status") == "committed"


def handle(item):
    return queries.object_handle(item)


def program(operations, writes, scene=False):
    write_set = [{"handle": handle(item), "revision": queries.object_revision(window, item)} for item in writes]
    if scene:   # The scene's settings, written (scene_settings).
        from angelo_agent.scene_settings import scene_handle, settings_revision
        write_set.append({"handle": scene_handle(window.scene), "revision": settings_revision(window.scene)})
    return validate_call("angelo_scene_program", {"mode": "APPLY", "read_set": [], "operations": operations,
                                                  "write_set": write_set})


def op(target, **parameters):
    return {"kind": "anim_layer", "target": handle(target), "parameters": parameters}


def run(arguments):
    job = native.begin(window, "angelo_scene_program", arguments)
    return job, settle(job)


def passed(job):
    rows = job.result.get("checks") or ()
    return bool(rows) and all(row.get("passed") for row in rows), [dict(row) for row in rows][:4]


def undo():
    bpy.ops.ed.undo()
    queries.invalidate()


def redo():
    bpy.ops.ed.redo()
    queries.invalidate()


def layers(item):
    animation = item.animation_data
    action = animation.action if animation else None
    if action is None:
        return None
    active = action.layers.active
    return [[layer.name, layer.mix_mode, round(layer.influence, 4), layer.mute, layer.solo,
             active is not None and layer.name == active.name] for layer in action.layers]


def located(item, frame):
    window.scene.frame_set(frame)
    return list(item.evaluated_get(bpy.context.evaluated_depsgraph_get()).location)


def committed(name, operations, writes, expect=None, checks=True):
    before = {item.name: layers(item) for item in writes}
    job, staged = run(program(operations, writes))
    check(name + "_ready_without_live_edit", staged.get("ready_to_commit")
          and {item.name: layers(item) for item in writes} == before and no_stages(), staged.get("error"))
    ok = commit(job)
    check(name + "_commits", ok, job.result.get("error"))
    if checks:
        good, rows = passed(job)
        check(name + "_stated_checks_pass", good, rows)
    after = {item.name: layers(window.scene.objects[item.name]) for item in writes}
    if expect is not None:
        check(name + "_live_result", expect())
    undo()
    check(name + "_one_undo", {n: layers(window.scene.objects[n]) for n in before} == before and no_stages())
    redo()
    check(name + "_one_redo", {n: layers(window.scene.objects[n]) for n in after} == after)
    return job


def refused(name, operations, writes, code, scene=False):
    try:
        job, result = run(program(operations, writes, scene))
        message = result.get("error") or ""
        ok = result.get("status") == "failed" and code in message
        if not ok:
            job.cancel()
    except ValueError as error:
        message, ok = str(error), code in str(error)
    report.setdefault("refusals", {})[name] = message[:300]
    check(name, ok and no_stages(), message[:300])


def setup():
    global window
    bpy.ops.wm.read_factory_settings(use_empty=True)
    window = bpy.context.window_manager.windows[0]   # Reading the settings replaced the window.
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 48
    cube = bpy.data.objects.new("Cube", bpy.data.meshes.new("Cube"))
    scene.collection.objects.link(cube)
    for frame, z in ((1, 0.0), (24, 2.0), (48, 0.0)):
        cube.location.z = z
        cube.keyframe_insert("location", frame=frame)
    rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    for name, head, tail in (("spine", (0, 0, 1.0), (0, 0, 1.3)), ("chest", (0, 0, 1.3), (0, 0, 1.6)),
                             ("Arm", (0, 0, 1.6), (0.4, 0, 1.6))):
        bone = rig.data.edit_bones.new(name)
        bone.head, bone.tail = head, tail
    rig.data.edit_bones["chest"].parent = rig.data.edit_bones["spine"]
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.pose.bones["spine"].keyframe_insert("rotation_quaternion", frame=1)
    plain = bpy.data.objects.new("Plain", None)
    scene.collection.objects.link(plain)
    plain.location = (3.0, 0.0, 1.0)
    bpy.ops.ed.undo_push(message="Anim layers agent baseline")
    queries.invalidate()


def flows():
    rig = window.scene.objects["rig"]
    guide = next(item for item in feature_guide.GUIDES if item.id == "anim_layers")
    example = dict(guide.examples[0]["operation"], target=handle(rig))
    committed("guide_example", [example], [rig], expect=lambda: layers(window.scene.objects["rig"])[-1][:3] ==
              ["Correction", "OFFSET", 0.85] and layers(window.scene.objects["rig"])[-1][5])
    window.scene.frame_set(30)
    from mathutils import Quaternion
    arm = Quaternion(window.scene.objects["rig"].evaluated_get(
        bpy.context.evaluated_depsgraph_get()).pose.bones["Arm"].rotation_quaternion)
    wanted = Quaternion((0.9962, 0.0872, 0, 0)).normalized().angle * 0.85   # Offset composes v^w onto the rest.
    check("guide_example_plays_its_share", abs(arm.angle - wanted) < 1e-3, [arm.angle, wanted])
    sway = [{"property": "location", "index": 0, "frames": [{"frame": 1, "value": 0.0}, {"frame": 24, "value": 1.0},
                                                            {"frame": 48, "value": 0.0}]}]
    cube_of = lambda: window.scene.objects["Cube"]   # noqa: E731  (Undo and Redo replace the object)
    committed("add_sway", [op(cube_of(), operation="ADD", layer="Sway", influence=0.5, keys=sway)], [cube_of()],
              expect=lambda: abs(located(cube_of(), 24)[0] - 0.5) < 1e-4)
    committed("set_rename_mute_influence", [op(cube_of(), operation="SET", layer="Sway", name="Side", mute=True,
                                               influence=0.25)], [cube_of()],
              expect=lambda: abs(located(cube_of(), 24)[0]) < 1e-4)
    base = layers(cube_of())[0][0]
    committed("activate_bottom", [op(cube_of(), operation="ACTIVATE", layer=base)], [cube_of()])
    committed("unmute_and_move_to_bottom", [op(cube_of(), operation="SET", layer="Side", mute=False),
                                            op(cube_of(), operation="MOVE", layer="Side", to_index=0)], [cube_of()],
              expect=lambda: [row[0] for row in layers(cube_of())] == ["Side", base])
    before = [located(cube_of(), f) for f in range(1, 49, 3)]
    committed("merge_down", [op(cube_of(), operation="MERGE_DOWN", layer=base)], [cube_of()],
              expect=lambda: [row[0] for row in layers(cube_of())] == ["Side"] and all(
                  max(abs(a - b) for a, b in zip(x, located(cube_of(), f))) < 1e-4
                  for f, x in zip(range(1, 49, 3), before)))
    committed("add_then_remove", [op(cube_of(), operation="ADD", layer="Spare"),
                                  op(cube_of(), operation="REMOVE", layer="Spare")], [cube_of()],
              expect=lambda: [row[0] for row in layers(cube_of())] == ["Side"])
    committed("add_then_flatten", [op(cube_of(), operation="ADD", layer="Extra", keys=sway),
                                   op(cube_of(), operation="FLATTEN")], [cube_of()],
              expect=lambda: len(layers(cube_of())) == 1, checks=False)
    plain = window.scene.objects["Plain"]
    committed("add_on_an_unanimated_object", [op(plain, operation="ADD", layer="Bob", keys=[
        {"property": "location", "index": 2, "frames": [{"frame": 1, "value": 0.0}, {"frame": 24, "value": 0.5}]}])],
              [plain], expect=lambda: abs(located(window.scene.objects["Plain"], 24)[2] - 1.5) < 1e-4
              and window.scene.objects["Plain"].animation_data.action_slot.name_display == "Plain")



def long_scene():
    """A typed merge samples the person's timeline, never a new scene's 1-250 (v6 review S10): in a 1-300 scene every
    frame past 250 keeps playing, and in a 1-48 scene an explicit range covering it exactly is admitted."""
    scene = window.scene
    scene.frame_end = 300
    item = bpy.data.objects.new("Long", None)
    scene.collection.objects.link(item)
    for frame, x in ((1, 0.0), (150, 1.0), (300, 3.0)):
        item.location.x = x
        item.keyframe_insert("location", frame=frame)
    bpy.ops.ed.undo_push(message="Long scene")
    queries.invalidate()
    long_of = lambda: window.scene.objects["Long"]   # noqa: E731  (Undo and Redo replace the object)
    lift = [{"property": "location", "index": 2, "frames": [{"frame": 1, "value": 0.0},
                                                            {"frame": 300, "value": 2.0}]}]
    committed("long_add", [op(long_of(), operation="ADD", layer="Lift", keys=lift)], [long_of()])
    frames = list(range(240, 302, 4))
    before = [located(long_of(), f) for f in frames]
    committed("long_scene_merge_keeps_every_frame", [op(long_of(), operation="MERGE_DOWN", layer="Lift")],
              [long_of()], expect=lambda: all(max(abs(a - b) for a, b in zip(x, located(long_of(), f))) < 1e-4
                                              for f, x in zip(frames, before)))
    # A merge staged in the 1-300 scene is never committed into another timeline (v7 review: stopped at the old end).
    job, staged = run(program([op(long_of(), operation="ADD", layer="Lift2", keys=lift),
                               op(long_of(), operation="MERGE_DOWN", layer="Lift2")], [long_of()]))
    window.scene.frame_end = 320
    stale = not commit(job) and "frame range or frame rate changed" in str(job.result.get("error"))
    check("a_merge_staged_in_another_timeline_is_not_committed", staged.get("ready_to_commit") and stale
          and [row[0] for row in layers(long_of())] == [layers(long_of())[0][0]], job.result.get("error"))
    # A merge in a program that also sets the range is refused: it would cover the old range only (v8 review).
    from angelo_agent.scene_settings import scene_handle
    refused("merge_beside_a_range_change", [op(long_of(), operation="ADD", layer="Lift3", keys=lift),
                                            op(long_of(), operation="MERGE_DOWN", layer="Lift3"),
                                            {"kind": "property_set", "target": scene_handle(window.scene),
                                             "parameters": {"values": {"frame_end": 400}}}],
            [long_of()], "MERGE_RANGE_SHORT", scene=True)
    window.scene.frame_end = 48
    bpy.ops.ed.undo_push(message="Short scene")
    queries.invalidate()
    cube = window.scene.objects["Cube"]
    tilt = [op(cube, operation="ADD", layer="Tilt", keys=key("rotation_euler", 1, 0.2)),
            op(cube, operation="MERGE_DOWN", layer="Tilt", frame_range=[1, 48])]
    committed("explicit_range_covering_the_scene", tilt, [cube], checks=False)


def key(path, index=0, value=1.0):
    return [{"property": path, "index": index, "frames": [{"frame": 1, "value": value}]}]


def refusals():
    cube, plain = window.scene.objects["Cube"], window.scene.objects["Plain"]
    refused("no_such_layer", [op(cube, operation="SET", layer="Nope", influence=0.5)], [cube],
            "LAYER_NOT_FOUND: No layer named")
    refused("bottom_layer_merged", [op(cube, operation="MERGE_DOWN", layer=layers(cube)[0][0])], [cube],
            "NOTHING_BELOW")
    refused("name_taken", [op(cube, operation="ADD", layer=layers(cube)[0][0])], [cube], "NAME_TAKEN")
    refused("missing_property", [op(cube, operation="ADD", layer="Bad", keys=key("not_a_property"))], [cube],
            "NO_PROPERTY: Cube has no property")   # The live name: a staged copy's own name never reaches the agent.
    for name, path, code in (("parent", "parent.location", "ID_POINTER"),
                             ("data_channel", "data.lens", "OWNER_TYPE_MISMATCH"),
                             ("shape_key", 'data.shape_keys.key_blocks["Smile"].value', "OWNER_TYPE_MISMATCH"),
                             ("name", "name", "NOT_ANIMATABLE"), ("matrix", "matrix_world", "NOT_ANIMATABLE")):
        refused("key_" + name, [op(cube, operation="ADD", layer="Bad", keys=key(path))], [cube], code)
    refused("merge_range_short", [op(cube, operation="ADD", layer="Short", keys=key("location", 0)),
                                  op(cube, operation="MERGE_DOWN", layer="Short", frame_range=[1, 24])], [cube],
            "MERGE_RANGE_SHORT")
    refused("merge_too_many_keys", [op(cube, operation="ADD", layer="Long", keys=key("location", -1, [0, 0, 0])),
                                    op(cube, operation="MERGE_DOWN", layer="Long", frame_range=[1, 3000])], [cube],
            "TOO_MANY_KEYS")
    many = [{"property": path, "index": -1, "frames": [{"frame": f, "value": [0.0, 0.0, 0.0]} for f in range(1, 513)]}
            for path in ("location", "rotation_euler", "scale", "delta_location", "delta_rotation_euler",
                         "delta_scale")]
    refused("add_too_many_keys", [op(cube, operation="ADD", layer="Many", keys=many)], [cube], "TOO_MANY_KEYS")
    twin = bpy.data.objects.new("Twin", None)
    window.scene.collection.objects.link(twin)
    twin.animation_data_create()
    twin.animation_data.action = cube.animation_data.action
    twin.animation_data.action_slot = cube.animation_data.action_slot
    bpy.ops.ed.undo_push(message="Shared action")
    queries.invalidate()
    refused("shared_action", [op(window.scene.objects["Cube"], operation="ADD", layer="Shared")],
            [window.scene.objects["Cube"]], "ACTION_SHARED")
    del plain


def run_checks():
    bpy.context.preferences.edit.use_global_undo = True
    native.register()
    bpy.utils.register_class(commit_operator(report))
    setup()
    flows()
    long_scene()
    refusals()
    check("no_stage_residue", no_stages() and not native.runtime_is_staging())
    report["success"] = True


try:
    run_checks()
except Exception:
    report.update(success=False, error=traceback.format_exc())
finally:
    native.cleanup_all()
(OUT / "anim-layers-agent.json").write_text(json.dumps(report, indent=2, default=str))
print("ANGELO_ANIM_LAYERS_AGENT", json.dumps({key: report.get(key) for key in ("success", "paid_requests")}),
      flush=True)
assert report.get("success"), report.get("error")
