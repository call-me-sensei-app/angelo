# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The wrapped-operations runner on real staged programs (doc/angelo/wrapped_ops.rst, "The runner").

Pose Body (``body_pose``) as an ``angelo_scene_program`` operation, normalized by ``tool_specs.validate_call`` as a
model's call is, on a procedural humanoid (``qa_humanoid``):

* the program's own path: a write_set is required; the stage poses, the live rig is untouched until commit, the
  committed pose equals ``angelo.pose_body`` run directly on a twin rig (every bone within 1e-5 of the height), the
  read-back names the person's rig and carries the passing checks; one Undo restores the rest pose, Redo the pose;
* the same on rigs with Angelo's IK controls: the program binds, commits the operator's pose, keeps every
  constraint, one Undo;
* refusals, each leaving no stage and the live rig as it was: a mesh as the target (VALIDATION); an operator class a
  script registered over Angelo's (``OPERATOR_REPLACED``), and Angelo's own class registered back after it
  (``OPERATOR_REREGISTERED``: last, as it stays refused until a restart); an input over the declared bound (``LIMIT_EXCEEDED``); a
  failed check (``CHECK_FAILED``); an operator that creates an object the declaration does not allow
  (``NEW_OBJECTS``);
* a check that cannot tell is stated as an unverified effect, never a pass;
* root motion (in place) and retarget (a walk onto an unanimated rig, the source a read handle that must be in the
  read set and stays unchanged) commit animation that plays as the operator's own on twins (every bone within 1e-4
  of the height at five frames); one Undo takes the retargeted action away; onto a rig with IK controls
  the IK switches it turns off commit too (``ik_retarget``).

The refusal cases change the declaration the runner reads (``wrapped_op_kinds.declaration``) inside the test only.
Run through ``run_native_suites.py --include test_blender_wrapped_ops``; check ``wrapped-ops.json`` for
``success``. Expected to fail on 01b62ca3e1b: no wrapped kind is a program operation there.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-wrapped-ops-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_STATE_DIR=str(OUT / "state"),
                  ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"), ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
from angelo_agent import native_programs as native, scene_queries as queries  # noqa: E402
from angelo_agent import wrapped_op_kinds  # noqa: E402
import wrapped_ops_qa as qa  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import commit_operator, no_stages  # noqa: E402
from qa_humanoid import humanoid, walk  # noqa: E402

REPORT = OUT / "wrapped-ops.json"
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head"] + [
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
NAMES = {role: "qa_" + role for role in ROLES}
HEIGHT = 1.8
state = {"success": False, "checks": {}, "details": {}}
window = bpy.context.window_manager.windows[0]
bpy.utils.register_class(commit_operator(state))


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def handle(obj):
    return queries.object_handle(obj)


def binding(obj):
    return {"handle": handle(obj), "revision": queries.object_revision(window, obj)}


def program(operations, writes=(), reads=()):
    return validate_call("angelo_scene_program", {"mode": "APPLY", "operations": operations,
                                                  "read_set": [binding(obj) for obj in reads],
                                                  "write_set": [binding(obj) for obj in writes]})


def settle(job):
    for _ in range(400):
        result = job.poll()
        if result.get("final") or result.get("ready_to_commit"):
            return result
    raise AssertionError("cooperative native program did not settle")


def run(arguments):
    job = native.begin(window, "angelo_scene_program", arguments)
    return job, settle(job)


def commit(job):
    done = bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
    return "FINISHED" in done and job.result.get("status") == "committed"


def undo():
    bpy.ops.ed.undo()
    queries.invalidate()


def redo():
    bpy.ops.ed.redo()
    queries.invalidate()


def rig(name):
    obj = humanoid(name, {role: name + "_" + role for role in ROLES}, HEIGHT, 0, clavicles=True, root=False)
    for bone in obj.pose.bones:
        if "Arm" in bone.name or "Leg" in bone.name:
            bone.rotation_mode = 'XYZ'
    bpy.context.view_layer.update()
    return obj


def objects():
    return window.scene.objects


def heads(obj):
    return {bone.name.replace(obj.name, "", 1): (obj.matrix_world @ bone.head) for bone in obj.pose.bones}


def pose_values(obj):
    return {bone.name: [tuple(bone.location), tuple(bone.rotation_euler), tuple(bone.rotation_quaternion)]
            for bone in obj.pose.bones}


def reach():
    """Forward and down from the right hand, within reach."""
    obj = objects()["Live"]
    hand = obj.matrix_world @ obj.pose.bones["Live_RightHand"].head
    return [hand.x + 0.05 * HEIGHT, hand.y - 0.15 * HEIGHT, hand.z - 0.2 * HEIGHT]


def pose_operation(target, aim):
    return {"kind": "body_pose", "target": handle(target),
            "parameters": {"targets": ["RIGHT_HAND"], "right_hand": aim}}


def refused(result, code, words=""):
    """A failed program whose refusal names ``code`` (its code field or its error text) and ``words``."""
    said = "%s %s" % (result.get("error_code") or result.get("code") or "", result.get("error") or "")
    return result.get("status") == "failed" and code in said and words in said


def program_path():
    live, twin = objects()["Live"], objects()["Twin"]
    rest = pose_values(live)
    aim = reach()
    try:
        validate_call("angelo_scene_program", {"mode": "APPLY", "read_set": [binding(live)], "write_set": [],
                                               "operations": [pose_operation(live, aim)]})
        check("pose_needs_the_write_set", False)
    except ValueError as error:
        check("pose_needs_the_write_set", "write set" in str(error), str(error))
    bpy.ops.ed.undo_push(message="Wrapped ops QA baseline")
    job, staged = run(program([pose_operation(live, aim)], writes=[live]))
    check("pose_ready_without_live_edit", staged.get("ready_to_commit") and pose_values(objects()["Live"]) == rest,
          staged.get("error"))
    check("pose_commits", commit(job) and no_stages(), job.result.get("error"))
    done = bpy.ops.angelo.pose_body(armature=twin.name, targets={'RIGHT_HAND'},
                                    right_hand=tuple(aim[i] + twin.location[i] - live.location[i] for i in range(3)))
    live, twin = objects()["Live"], objects()["Twin"]
    offset = twin.location - live.location
    posed, expected = heads(live), heads(twin)
    off = max((posed[role] + offset - expected[role]).length for role in posed)
    check("pose_equals_the_operator", done == {'FINISHED'} and off < 1e-5 * HEIGHT, {"off": off})
    state["details"]["result_keys"] = sorted(job.result)
    reads = [row for key in ("operations", "results", "operation_results", "outcomes")
             for row in (job.result.get(key) or []) if isinstance(row, dict) and "wrapped" in row]
    state["details"]["readback"] = reads or json.dumps(job.result, default=str)[:3000]
    check("readback_names_the_rig_and_passes", reads and reads[0].get("object") == "Live"
          and all(item["status"] == "pass" for item in reads[0]["wrapped"]["checks"])
          and "__angelo" not in json.dumps(reads[0]))
    undo()
    check("pose_one_undo", pose_values(objects()["Live"]) == rest)
    redo()
    check("pose_one_redo", pose_values(objects()["Live"]) != rest)
    undo()


def with_declaration(change):
    """The runner's sealed body_pose declaration as ``change(plain copy)`` leaves it, for the duration."""
    return qa.declared("body_pose", change)


def refusals():
    live, mesh = objects()["Live"], objects()["Cube"]
    rest = pose_values(live)
    job, result = run(program([pose_operation(mesh, [0, 0, 1])], writes=[mesh]))
    check("mesh_target_refused", refused(result, "VALIDATION") and no_stages(), result.get("error"))

    action = bpy.data.actions.new("QA Walk")
    live.animation_data_create().action = action
    live.keyframe_insert("location", frame=1)
    live.keyframe_insert("location", frame=40)
    queries.invalidate()
    with with_declaration(lambda item: item.update(input_bound={"bones": 1})):
        job, result = run(program([pose_operation(objects()["Live"], reach())], writes=[objects()["Live"]]))
    check("over_the_bound_refused", refused(result, "LIMIT_EXCEEDED") and no_stages(), result.get("error"))
    live.animation_data_clear()
    bpy.data.actions.remove(action)
    queries.invalidate()

    def failing(parameters, before, after):
        return [{"check": "qa_never", "status": "fail", "why": "this test's check always fails"}]

    with with_declaration(lambda item: item.update(checks=failing)):
        job, result = run(program([pose_operation(objects()["Live"], reach())], writes=[objects()["Live"]]))
    check("failed_check_refused", refused(result, "CHECK_FAILED", "qa_never") and no_stages()
          and pose_values(objects()["Live"]) == rest, result.get("error"))

    def undecided(parameters, before, after):
        return [{"name": "qa_unknown", "passed": None, "detail": "this test cannot tell"}]

    with with_declaration(lambda item: item.update(checks=undecided)):
        job, result = run(program([pose_operation(objects()["Live"], reach())], writes=[objects()["Live"]]))
        committed = result.get("ready_to_commit") and commit(job)
    unverified = [row for row in ((job.result or {}).get("unverified_effects") or [])
                  if row.get("reason") == "unobservable_check"]
    check("unknown_check_is_unverified", committed and unverified and "qa_unknown" in json.dumps(unverified),
          job.result)
    undo()
    job, result = run(program([pose_operation(objects()["Live"], reach())], writes=[objects()["Live"]]))
    job.cancel()   # Declined: its stage goes, nothing commits.
    check("declined_leaves_no_stage", result.get("ready_to_commit") and no_stages()
          and pose_values(objects()["Live"]) == rest)

    def add_object(self, context):
        context.scene.collection.objects.link(bpy.data.objects.new("QA Extra", None))
        return {'FINISHED'}

    with qa.stub("angelo.qa_wrapped_adds", add_object), \
            with_declaration(lambda item: item.update(operator="angelo.qa_wrapped_adds")):
        job, result = run(program([pose_operation(objects()["Live"], reach())], writes=[objects()["Live"]]))
    check("undeclared_object_refused", refused(result, "UNSUPPORTED", "creates none") and no_stages()
          and "NEW_OBJECTS" in json.dumps(result, default=str)
          and "QA Extra" not in bpy.data.objects, result.get("error"))


SAMPLES = (1, 6, 11, 16, 21)


def motion(obj, offset):
    """Every bone's world head at the sample frames, relative to ``offset`` (the rig's own placement)."""
    rows = {}
    for frame in SAMPLES:
        window.scene.frame_set(frame)
        rows[frame] = {bone.name.split("_", 1)[-1]: (obj.matrix_world @ bone.head) - offset for bone in obj.pose.bones}
    window.scene.frame_set(1)
    return rows


def motion_off(a, b):
    return max((a[frame][role] - b[frame][role]).length for frame in SAMPLES for role in a[frame] if role in b[frame])


def moved(rows):
    """How far any bone gets from where it is at the first sample (the walk cycles every 20 frames)."""
    return max((rows[frame][role] - rows[SAMPLES[0]][role]).length for frame in SAMPLES for role in rows[frame])


def walker(name, x):
    obj = humanoid(name, {role: name + "_" + role for role in ROLES + ["Root"]}, HEIGHT, 0, clavicles=True, root=True)
    obj.location.x = x
    walk(obj, {role: name + "_" + role for role in ROLES + ["Root"]})
    bpy.context.view_layer.update()
    return obj


def ik_rig():
    """Pose Body on rigs with Angelo's IK controls (the common case): the program binds the rig, commits the pose the
    operator gives a twin, keeps every constraint, and one Undo restores it."""
    from angelo_agent import ik_controls
    controlled, twin = rig("Controlled"), rig("ControlledTwin")
    controlled.location.x, twin.location.x = -6.0, -9.0
    for obj in (controlled, twin):
        ik_controls.add_ik_controls(obj)
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Wrapped ops QA IK rigs")
    queries.invalidate()
    controlled = objects()["Controlled"]
    rest, kept = pose_values(controlled), [[b.name, c.type] for b in controlled.pose.bones for c in b.constraints]
    hand = controlled.matrix_world @ controlled.pose.bones["Controlled_RightHand"].head
    aim = [hand.x + 0.05 * HEIGHT, hand.y - 0.15 * HEIGHT, hand.z - 0.2 * HEIGHT]
    job, staged = run(program([pose_operation(controlled, aim)], writes=[controlled]))
    check("ik_rig_pose_ready", staged.get("ready_to_commit") and pose_values(objects()["Controlled"]) == rest,
          staged.get("error"))
    check("ik_rig_pose_commits", commit(job) and no_stages(), job.result.get("error"))
    twin = objects()["ControlledTwin"]
    done = bpy.ops.angelo.pose_body(armature=twin.name, targets={'RIGHT_HAND'},
                                    right_hand=tuple(aim[i] + twin.location[i] - objects()["Controlled"].location[i]
                                                     for i in range(3)))
    controlled, twin = objects()["Controlled"], objects()["ControlledTwin"]
    offset = twin.location - controlled.location
    posed, expected = heads(controlled), heads(twin)
    off = max((posed[role] + offset - expected[role]).length for role in posed)
    check("ik_rig_pose_equals_the_operator", done == {'FINISHED'} and off < 1e-4 * HEIGHT
          and [[b.name, c.type] for b in controlled.pose.bones for c in b.constraints] == kept, {"off": off})
    undo()
    check("ik_rig_pose_one_undo", pose_values(objects()["Controlled"]) == rest)


def driven_retry_rig():
    """Codex r26 SHOULD 1 + r27 NIT 1: a driven rig (separate Head control so Fix Shear actually affects the written
    deform forearm) whose Pose Body misses on the first write, runs an R1 retry pass, is priced upfront by
    ``pose_price`` (``declared_s > 0``), and commits with the wrist reaching."""
    from mathutils import Vector
    from angelo_agent import body_pose, body_pose_turn
    driven = rig("DrivenRetry")
    driven.location.x = -12.0
    head_name, neck_name = driven.name + "_Head", driven.name + "_Neck"
    bpy.context.view_layer.objects.active = driven
    bpy.ops.object.mode_set(mode='EDIT')
    edit = driven.data.edit_bones
    src = edit[head_name]
    hc = edit.new("CTL_" + head_name)
    hc.head, hc.tail, hc.roll = src.head.copy(), src.tail.copy(), src.roll
    hc.parent, hc.use_deform = edit[neck_name], False
    bpy.ops.object.mode_set(mode='OBJECT')
    c = driven.pose.bones[head_name].constraints.new('COPY_TRANSFORMS')
    c.target, c.subtarget = driven, "CTL_" + head_name
    driven.data.bones[driven.name + "_RightLowerArm"].inherit_scale = 'FIX_SHEAR'
    driven.pose.bones[driven.name + "_RightUpperArm"].scale = (1.25, 1.0, 1.0)
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Wrapped ops QA driven retry rig")
    queries.invalidate()
    driven = objects()["DrivenRetry"]
    start = driven.matrix_world @ driven.pose.bones[driven.name + "_RightHand"].head
    aim = [start.x, start.y - 0.1 * HEIGHT, start.z + 0.1 * HEIGHT]
    op = {"kind": "body_pose", "target": handle(driven),
          "parameters": {"targets": ["RIGHT_HAND"], "right_hand": aim, "pin_feet": False, "limits": False,
                         "balance": False}}
    # Record write passes and evaluated errors so a disabled retry can never pass this regression check.
    write_r1_flags, pass_errors = [], []
    real_apply, real_te = body_pose._apply_driven, body_pose_turn.target_errors
    def spy_apply(obj, desired, drive, exact=None, sheared=(), lengths=None, r1_entries=None, r1_bones=None):
        write_r1_flags.append(bool(r1_bones))
        return real_apply(obj, desired, drive, exact, sheared, lengths, r1_entries, r1_bones)
    def spy_te(obj, solved, update=True):
        errs, erig = real_te(obj, solved, update=update)
        pass_errors.append(max(errs.values(), default=0.0))
        return errs, erig
    body_pose._apply_driven, body_pose_turn.target_errors = spy_apply, spy_te
    try:
        job, staged = run(program([op], writes=[driven]))
        committed = staged.get("ready_to_commit") and commit(job) and no_stages()
    finally:
        body_pose._apply_driven, body_pose_turn.target_errors = real_apply, real_te
    reads = [row for key in ("operations", "results", "operation_results", "outcomes")
             for row in ((job.result or {}).get(key) or []) if isinstance(row, dict) and "wrapped" in row]
    declared_s = reads[0]["wrapped"].get("time", {}).get("declared_s", 0.0) if reads else 0.0
    driven = objects()["DrivenRetry"]
    reach_err = (driven.matrix_world @ driven.pose.bones[driven.name + "_RightHand"].head - Vector(aim)).length
    first_missed = bool(pass_errors) and pass_errors[0] > 1e-3
    r1_ran = any(write_r1_flags)
    check("driven_retry_pose_priced_and_commits",
          committed and declared_s > 0.0 and first_missed and r1_ran and reach_err < 1e-4,
          {"error": staged.get("error") or (job.result or {}).get("error"), "declared_s": declared_s,
           "write_r1_flags": write_r1_flags, "pass_errors": [round(e, 6) for e in pass_errors],
           "reach_err": round(reach_err, 6)})
    undo()


def animation_kinds():
    """Root motion and retarget: the committed animation plays as the operator's own on a twin."""
    for kind in ("root_motion_extract", "rig_retarget"):
        check("%s_is_a_program_kind" % kind, wrapped_op_kinds.is_wrapped(kind))
    walking, twin = walker("Walk", 6.0), walker("WalkTwin", 9.0)
    bpy.ops.ed.undo_push(message="Wrapped ops QA walks")
    queries.invalidate()
    walking = objects()["Walk"]
    job, staged = run(program([{"kind": "root_motion_extract", "target": handle(walking),
                                "parameters": {"mode": "IN_PLACE"}}], writes=[walking]))
    check("root_motion_commits", staged.get("ready_to_commit") and commit(job) and no_stages(), staged.get("error"))
    done = bpy.ops.angelo.extract_root_motion(armature="WalkTwin", mode='IN_PLACE')
    walking, twin = objects()["Walk"], objects()["WalkTwin"]
    played = motion(walking, walking.location.copy())
    off = motion_off(played, motion(twin, twin.location.copy()))
    swing = moved(played)
    check("root_motion_equals_the_operator", done == {'FINISHED'} and off < 1e-4 * HEIGHT and swing > 0.01 * HEIGHT,
          {"off": off, "swing": swing})
    undo()
    source, target, target_twin = objects()["Walk"], rig("Takes"), rig("TakesTwin")
    target.location.x, target_twin.location.x = 12.0, 15.0
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Wrapped ops QA retarget targets")
    queries.invalidate()
    source, target = objects()["Walk"], objects()["Takes"]
    before = motion(source, source.location.copy())
    job, staged = run(program([{"kind": "rig_retarget", "target": handle(target),
                                "parameters": {"source": handle(source)}}], writes=[target], reads=[source]))
    check("retarget_commits", staged.get("ready_to_commit") and commit(job) and no_stages(), staged.get("error"))
    done = bpy.ops.angelo.retarget_animation(source="Walk", target="TakesTwin")
    source, target, target_twin = objects()["Walk"], objects()["Takes"], objects()["TakesTwin"]
    played = motion(target, target.location.copy())
    off = motion_off(played, motion(target_twin, target_twin.location.copy()))
    travel = moved(played)
    check("retarget_equals_the_operator", done == {'FINISHED'} and off < 1e-4 * HEIGHT and travel > 0.01 * HEIGHT,
          {"off": off, "travel": travel})   # It moves: equal and still would prove nothing.
    check("retarget_source_unchanged", motion_off(before, motion(source, source.location.copy())) < 1e-9)
    undo()
    check("retarget_one_undo", objects()["Takes"].animation_data is None
          or objects()["Takes"].animation_data.action is None)
    try:
        program([{"kind": "rig_retarget", "target": handle(objects()["Takes"]),
                  "parameters": {"source": handle(objects()["Walk"])}}], writes=[objects()["Takes"]])
        check("retarget_source_needs_the_read_set", False)
    except ValueError as error:
        check("retarget_source_needs_the_read_set", "read or write set" in str(error), str(error))


def ik_retarget():
    """Retarget onto a rig with Angelo's IK controls (FK limbs): the program commits the IK switches the operator
    turns off (a pose-bone constraint's settings, the ``pose_constraints`` family) with the keys, as the operator
    leaves a twin, and one Undo restores the switches."""
    from angelo_agent import ik_controls
    target, twin = rig("IKTakes"), rig("IKTakesTwin")
    target.location.x, twin.location.x = 18.0, 21.0
    for obj in (target, twin):
        ik_controls.add_ik_controls(obj)
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Wrapped ops QA IK retarget targets")
    queries.invalidate()

    def switches(obj):
        return [[b.name.replace(obj.name, "", 1), c.name, round(c.influence, 6)]
                for b in obj.pose.bones for c in b.constraints]
    source, target = objects()["Walk"], objects()["IKTakes"]
    before = switches(target)
    job, staged = run(program([{"kind": "rig_retarget", "target": handle(target),
                                "parameters": {"source": handle(source)}}], writes=[target], reads=[source]))
    check("ik_retarget_commits", staged.get("ready_to_commit") and commit(job) and no_stages(), staged.get("error"))
    done = bpy.ops.angelo.retarget_animation(source="Walk", target="IKTakesTwin")
    target, twin = objects()["IKTakes"], objects()["IKTakesTwin"]
    # Before any frame change: the switches are keyed too, and playing a frame would set them from the keys.
    committed, operated = switches(target), switches(twin)
    played = motion(target, target.location.copy())
    off = motion_off(played, motion(twin, twin.location.copy()))
    check("ik_retarget_equals_the_operator", done == {'FINISHED'} and committed == operated != before
          and off < 1e-4 * HEIGHT, {"off": off, "committed": committed[:4], "operated": operated[:4]})
    undo()
    check("ik_retarget_one_undo", switches(objects()["IKTakes"]) == before)
    # An unkeyed constraint setting (no Action sets it back at a frame): only the commit's transfer carries it.
    controlled = objects()["Controlled"]
    switch = next(c for b in controlled.pose.bones for c in b.constraints)
    saved = switch.influence

    def soften(self, context):
        target = context.scene.objects[self.armature]
        next(c for b in target.pose.bones for c in b.constraints).influence = 0.25
        return {'FINISHED'}
    with qa.stub("angelo.qa_soften", soften), qa.declared("body_pose", lambda item: item.update(
            operator="angelo.qa_soften", mutates=frozenset(item["mutates"]) | {"pose_constraints"})):
        job, staged = run(program([qa.pose_operation(controlled, qa.reach(controlled))], writes=[controlled]))
        ready = staged.get("ready_to_commit") and commit(job) and no_stages()
    switch = next(c for b in objects()["Controlled"].pose.bones for c in b.constraints)
    check("unkeyed_constraint_setting_commits", ready and abs(switch.influence - 0.25) < 1e-6,
          {"error": staged.get("error"), "influence": switch.influence})
    undo()
    check("unkeyed_constraint_setting_one_undo", abs(next(c for b in objects()["Controlled"].pose.bones
                                                          for c in b.constraints).influence - saved) < 1e-6)


def replaced_operator():
    """Last: once a script registered over Angelo's operator, even Angelo's own class registered back is a new
    registration, refused until Angelo restarts (AUD-PB-01: dispatch is bound to the sealed registration)."""
    live = objects()["Live"]
    rest = pose_values(live)

    class Replaced(bpy.types.Operator):   # What a script could register over Angelo's operator.
        bl_idname, bl_label = "angelo.pose_body", "Pose Body"
        armature: bpy.props.StringProperty()

        def execute(self, context):
            return {'FINISHED'}

    original = bpy.types.Operator.bl_rna_get_subclass_py("ANGELO_OT_pose_body")
    bpy.utils.register_class(Replaced)
    try:
        job, result = run(program([pose_operation(live, reach())], writes=[live]))
        check("replaced_operator_refused", refused(result, "UNSUPPORTED", "no longer the operator") and no_stages()
              and pose_values(objects()["Live"]) == rest, result.get("error"))
    finally:
        bpy.utils.unregister_class(Replaced)
        bpy.utils.register_class(original)
    job, result = run(program([pose_operation(live, reach())], writes=[live]))
    check("restored_original_still_refused", refused(result, "UNSUPPORTED") and "OPERATOR_REREGISTERED" in
          json.dumps(result, default=str) and no_stages() and pose_values(objects()["Live"]) == rest,
          result.get("error"))


def main():
    try:
        live = rig("Live")
        twin = rig("Twin")
        twin.location.x = 3.0
        bpy.ops.mesh.primitive_cube_add(location=(-3, 0, 1))
        bpy.context.view_layer.update()
        bpy.ops.ed.undo_push(message="Wrapped ops QA scene")
        queries.invalidate()
        check("pose_body_is_a_program_kind", wrapped_op_kinds.is_wrapped("body_pose"))
        program_path()
        refusals()
        ik_rig()
        driven_retry_rig()
        animation_kinds()
        ik_retarget()
        replaced_operator()
        state["success"] = len(state["checks"]) == 35 and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_WRAPPED_OPS", json.dumps(
        {"success": state["success"], "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
