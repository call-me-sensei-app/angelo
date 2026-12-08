# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every guard of the wrapped-operations runner, each proven by a program it refuses (the break-it review of
8501b89ff68, S6: each case fails when its guard is reverted).

Through ``angelo_scene_program`` on procedural humanoids, with test operators sealed for the case only
(``wrapped_ops_qa.stub``) and the runner's declaration changed for the case only (``wrapped_ops_qa.declared``):

* identity: a replaced inherited ``execute`` (``OPERATOR_REPLACED``), an unsealed operator (``NOT_SEALED``);
  in-place edits of every copy the runner's accessors hand out and of whatever a reflected comparison or ``|`` gives
  a script's object, and of a declaring module's ``WRAPPED_OPS`` with the registry's cache cleared, change nothing;
* budget: a retarget source playing a pushed-down NLA Action keyed from -10000 to 100000 (``LIMIT_EXCEEDED`` before it
  runs), root motion on NLA strips and a rig with heavier IK than measured refused before baking, a control-only
  rig still measured by its bones, another object in the program (``UNMEASURABLE``), two calls past one turn
  (``PROGRAM_BUDGET``), a measure that raises (``MEASURE_FAILED``) or leaves a bound unmeasured (``UNMEASURED``),
  a price that raises (``PRICE_FAILED``) or alone outlasts the turn (``TURN_BUDGET``, ``declared_s`` in the details);
* the Action: shared with another rig (``ACTION_SHARED``), in tweak mode (``TWEAK_MODE``);
* the call: refused by the operator (``OPERATOR_REFUSED``) after making an Action, which is gone afterwards (no ID
  left in the file); not finished (``NOT_FINISHED``); the target linked outside the stage (refused by
  ``assert_staged``); the frame put back after an operator moved it;
* what it changed: a freed ID (``FREED_DATA``), a new material (``NEW_DATABLOCKS``), an object outside the stage
  (``OUTSIDE_STAGE``), a read handle moved (``READ_HANDLE_CHANGED``), a bone constraint (``POSE_DATA``), the
  object's location (``UNDECLARED_CHANGE``), an infinite pose channel (``NON_FINITE``), a vertex moved under
  ``keeps_geometry`` (``GEOMETRY_CHANGED``);
* checks: one that raises (``DECLARED_FAILED``), a malformed row (``MALFORMED_CHECK``).

Each refusal leaves no stage and the live rig as it was. Run through ``run_native_suites.py --include
test_blender_wrapped_op_guards``; check ``wrapped-op-guards.json`` for ``success``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import contextlib
import json
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-wrapped-op-guards-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_STATE_DIR=str(OUT / "state"),
                  ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"), ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
from angelo_agent import (rigging_ops, rigging_wrapped_ops, wrapped_op_budget, wrapped_op_cost,  # noqa: E402
                          wrapped_op_kinds, wrapped_op_seal, wrapped_ops)
from program_qa_helpers import commit_operator, no_stages  # noqa: E402
import wrapped_ops_qa as qa  # noqa: E402

REPORT = OUT / "wrapped-op-guards.json"
state = {"success": False, "checks": {}, "details": {}}
bpy.utils.register_class(commit_operator(state))
EXPECTED = 39


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def live():
    return qa.objects()["Live"]


def pose_run(*operations, writes=None, reads=()):
    return qa.run(qa.program(list(operations) or [qa.pose_operation(live(), qa.reach(live()))],
                             writes=writes or [live()], reads=reads))


def refusal(name, code, reason, *operations, writes=None, reads=(), words=None):
    """Run the program; record whether it failed with ``code`` and ``reason`` (or, for an internal error, which the
    result states in words only, with ``words``), left no stage and kept the live rig."""
    rest = qa.pose_values(live())
    job, result = pose_run(*operations, writes=writes, reads=reads)
    if result.get("ready_to_commit"):
        job.cancel()   # Not refused (a guard is missing): decline it, so the next case starts clean.
    said = json.dumps(result, default=str)
    ok = (qa.refused(result, code) if words is None else words in said) and (
        words is not None or reason in said) and no_stages()
    check(name, ok and qa.pose_values(live()) == rest, {"error": result.get("error"), "reason": reason})
    return result


def execute(body):
    def run(self, context):
        body(self, context)
        return {'FINISHED'}
    return run


def identity_cases():
    cube = qa.objects()["Cube"]
    refusal("mesh_target_type_refused", "VALIDATION", "TARGET_TYPE", qa.pose_operation(cube, [0, 0, 1]), writes=[cube])
    original = rigging_ops._RigOperator.execute
    rigging_ops._RigOperator.execute = lambda self, context: {'FINISHED'}   # A script's inherited swap.
    try:
        refusal("inherited_execute_swap_refused", "UNSUPPORTED", "OPERATOR_REPLACED")
    finally:
        rigging_ops._RigOperator.execute = original
    with wrapped_op_seal.qa_records(hide=True):
        refusal("unsealed_operator_refused", "UNSUPPORTED", "NOT_SEALED")
    # What a script could reach (break-it M2-R2): every copy the runner's accessors hand out, edited in place, and
    # whatever a reflected comparison or | gives a script's object. Then the sealed operator still runs as sealed.
    got = []

    class Grab:
        def __eq__(self, other):
            got.append(other)
            return False

        def __or__(self, other):
            got.append(other)
            return {}
        __ror__ = __or__
        __lt__ = __le__ = __gt__ = __ge__ = __eq__   # X1: an ordering operator hands over the left side too.

    def grab_all(table):
        table == Grab()
        table | Grab()
        Grab() | table
        for compare in (lambda: table < Grab(), lambda: table <= Grab(), lambda: table > Grab(),
                        lambda: table >= Grab()):
            compare()
    reached = [wrapped_op_kinds.agent_declarations(), wrapped_op_kinds.declaration("body_pose"), wrapped_op_seal.sealed()]
    for table in list(reached):
        grab_all(table)
    cls = bpy.types.Operator.bl_rna_get_subclass_py("SCRIPT_OT_python_file_run")
    for table in reached + got:
        if isinstance(table, dict) and "body_pose" in table:
            table["body_pose"] = dict(table["body_pose"], operator="script.python_file_run")
        if isinstance(table, dict) and "operator" in table:
            table.update(operator="script.python_file_run", target_property=None, map={"filepath": "filepath"})
        if isinstance(table, dict) and "angelo.pose_body" in table and cls is not None:
            table["script.python_file_run"] = (cls, wrapped_op_seal.members(cls), "SCRIPT_OT_python_file_run", ())
    job, result = pose_run()
    check("edits_of_every_copy_handed_out_change_nothing", result.get("ready_to_commit")
          and wrapped_op_kinds.declaration("body_pose")["operator"] == "angelo.pose_body"
          and "script.python_file_run" not in wrapped_op_seal.sealed(), result.get("error"))
    job.cancel()
    sealed_class = wrapped_op_seal.operator("angelo.pose_body")[0]
    got.clear()
    for klass in sealed_class.__mro__:   # X1: every class dict of the sealed operator, through each comparison.
        grab_all(vars(klass))
    planted = [table for table in got if isinstance(table, dict) and "__module__" in table]
    for table in planted:   # A class dict reached: plant a callable the seal does not know.
        table["angelo_qa_planted"] = lambda self: None
    try:
        job, result = pose_run()
        fail_closed = qa.refused(result, "UNSUPPORTED") and "OPERATOR_REPLACED" in json.dumps(result, default=str)
        untouched = result.get("ready_to_commit") and not any(
            "angelo_qa_planted" in vars(klass) for klass in sealed_class.__mro__)
        check("class_dict_edit_fails_closed", (fail_closed if planted else untouched) and no_stages(),
              {"class_dicts_reached": len(planted), "error": result.get("error")})
        if result.get("ready_to_commit"):
            job.cancel()
    finally:
        for table in planted:
            table.pop("angelo_qa_planted", None)
    declared = next(d for d in rigging_wrapped_ops.WRAPPED_OPS if d["kind"] == "body_pose")
    saved = declared["operator"]
    declared["operator"] = "script.python_file_run"   # In place, then the registry re-read: the seal never re-reads.
    wrapped_ops.registry.cache_clear()
    try:
        job, result = pose_run()
        check("module_edit_after_seal_changes_nothing", result.get("ready_to_commit")
              and wrapped_op_kinds.declaration("body_pose")["operator"] == "angelo.pose_body", result.get("error"))
        job.cancel()
    finally:
        declared["operator"] = saved
        wrapped_ops.registry.cache_clear()


@contextlib.contextmanager
def predicted(seconds):
    """Every prediction pinned to ``seconds`` (the time admission works from), so a budget case is exact."""
    real = wrapped_op_cost.predict
    wrapped_op_cost.predict = lambda *args: seconds
    try:
        yield
    finally:
        wrapped_op_cost.predict = real


def over_turn(result):
    """Refused as too long for the turn (the reason is in the details, not the words)."""
    return qa.refused(result, "LIMIT_EXCEEDED") and "TURN_BUDGET" in json.dumps(result, default=str)


def budget_cases():
    walking = qa.objects()["Walk"]
    walk_action = walking.animation_data.action
    action = bpy.data.actions.new("QA Far Keys")
    walking.animation_data.action = action
    walking.keyframe_insert("location", frame=-10000)
    walking.keyframe_insert("location", frame=100000)
    qa.queries.invalidate()
    target = qa.objects()["Live"]
    operation = {"kind": "rig_retarget", "target": qa.handle(target), "parameters": {"source": qa.handle(walking)}}
    job, result = qa.run(qa.program([operation], writes=[target], reads=[walking]))
    check("far_keys_past_the_grid_refused", qa.refused(result, "LIMIT_EXCEEDED") and no_stages()
          and "frames 110001" in (result.get("error") or ""), result.get("error"))
    walking.animation_data.action = None
    track = walking.animation_data.nla_tracks.new()
    track.strips.new("QA Far", -10000, action)   # Only the NLA plays it now (round 1's route).
    qa.queries.invalidate()
    walking, operation = motion()
    job, result = qa.run(qa.program([operation], writes=[walking]))
    check("root_motion_with_nla_refused_before_baking", qa.refused(result, "UNSUPPORTED", "NLA strips")
          and no_stages(), result.get("error"))
    walking.animation_data.nla_tracks.remove(track)
    walking.animation_data.action = walk_action
    bpy.data.actions.remove(action)
    heavy = walking.pose.bones[0].constraints.new("IK")
    heavy.iterations, heavy.chain_count = 10000, 0   # S1-R3: timed on this stage, not counted.
    qa.queries.invalidate()
    walking, operation = motion()
    job, result = qa.run(qa.program([operation], writes=[walking]))
    time_parts = next((row["wrapped"].get("time") for row in qa.readbacks(job)), None)
    frames = rigging_wrapped_ops.root_motion_measure(
        {"target": walking, "handles": {}, "staged": [walking], "stage": [walking]})["frames"]
    check("solvers_are_timed_on_the_stage", (result.get("ready_to_commit") and time_parts is not None
                                              and time_parts["evaluation_s"] > 0
                                              and abs(time_parts["frames_s"] - time_parts["evaluation_s"] * frames)
                                              < 0.001 + 1e-4 * frames)
          or over_turn(result), {"time": time_parts, "error": result.get("error")})
    if result.get("ready_to_commit"):
        job.cancel()
    heavy_evaluation = (time_parts or {}).get("evaluation_s")
    # S1-R5: the same solver keyed off at the current frame (an IK/FK switch) and on elsewhere is still timed: the
    # first, middle and last frame of the stepped range are, the slowest counting.
    played = walking.animation_data.action
    walking.animation_data.action = keyed_action = played.copy()
    start, end = (int(value) for value in keyed_action.frame_range)
    current = bpy.context.scene.frame_current
    bpy.context.scene.frame_set(start)
    for frame, influence in ((start, 0.0), (start + 1, 1.0), (end, 1.0)):
        heavy.influence = influence
        heavy.keyframe_insert("influence", frame=frame)
    qa.queries.invalidate()
    walking, operation = motion()
    job, result = qa.run(qa.program([operation], writes=[walking]))
    keyed_parts = next((row["wrapped"].get("time") for row in qa.readbacks(job)), None)
    check("keyed_off_solver_is_timed_at_another_frame",
          (result.get("ready_to_commit") and keyed_parts is not None and heavy_evaluation is not None
           and keyed_parts["evaluation_s"] > 0.5 * heavy_evaluation)
          or over_turn(result),
          {"keyed": keyed_parts, "heavy_evaluation_s": heavy_evaluation, "error": result.get("error")})
    if result.get("ready_to_commit"):
        job.cancel()
    walking.animation_data.action = played
    bpy.data.actions.remove(keyed_action)
    bpy.context.scene.frame_set(current)
    walking.pose.bones[0].constraints.remove(heavy)
    qa.queries.invalidate()

    def retarget_evaluation():
        target, source = qa.objects()["Live"], qa.objects()["Walk"]
        operation = {"kind": "rig_retarget", "target": qa.handle(target), "parameters": {"source": qa.handle(source)}}
        job, result = qa.run(qa.program([operation], writes=[target], reads=[source]))
        parts = next((row["wrapped"].get("time") for row in qa.readbacks(job)), None)
        if result.get("ready_to_commit"):
            job.cancel()
        return (parts or {}).get("evaluation_s"), result
    light, _result = retarget_evaluation()
    solver = qa.objects()["Live"].pose.bones[-1].constraints.new("IK")   # M1-R4: on the target, which has no Action.
    solver.target, solver.subtarget = qa.objects()["Walk"], qa.objects()["Walk"].pose.bones[0].name
    solver.iterations, solver.chain_count = 10000, 0
    qa.queries.invalidate()
    weighed, result = retarget_evaluation()
    qa.objects()["Live"].pose.bones[-1].constraints.remove(solver)
    qa.queries.invalidate()
    # The tag itself, on an evaluated scene (a fresh stage evaluates untagged, so the run above cannot tell; S5).
    idle, direct = qa.tag_seconds(wrapped_op_cost.evaluation_seconds)
    check("retarget_target_is_timed", light is not None and weighed is not None and weighed > light
          and direct > 2 * idle, {"without": light, "with": weighed, "direct": direct, "idle": idle,
                                  "error": result.get("error")})
    controls = qa.objects()["Controls"]
    view = {"target": controls, "handles": {}, "staged": [controls], "stage": [controls]}
    measured = rigging_wrapped_ops.root_motion_measure(view)
    start, end = controls.animation_data.action.frame_range
    frames = int(round(end - start)) + 1
    check("control_only_rig_counts_its_bones", not any(bone.use_deform for bone in controls.data.bones)
          and measured == {"bones": len(controls.data.bones), "frames": frames, "constraints": sum(
              len(bone.constraints) for bone in controls.pose.bones) + len(controls.constraints)} and frames > 0,
          measured)
    walking, cube = qa.objects()["Walk"], qa.objects()["Cube"]
    operation = {"kind": "root_motion_extract", "target": qa.handle(walking), "parameters": {"mode": "IN_PLACE"}}
    move = {"kind": "transform", "target": qa.handle(cube), "parameters": {"location": [0, 0, 2]}}
    job, result = qa.run(qa.program([move, operation], writes=[walking, cube]))
    check("another_object_in_the_program_is_unmeasurable", qa.refused(result, "UNSUPPORTED", "evaluates every object")
          and "UNMEASURABLE" in json.dumps(result, default=str) and no_stages(), result.get("error"))
    aim = qa.reach(live())
    budget = wrapped_op_budget.TURN_BUDGET_S
    margin = max(wrapped_op_cost.MIN_MARGIN, wrapped_op_kinds.declaration("body_pose")["cost"]["margin"])
    with predicted(budget / margin - 1e-6):   # Fits alone; anything spent before it does not.
        refusal("two_calls_past_one_turn_refused", "LIMIT_EXCEEDED", "PROGRAM_BUDGET",
                qa.pose_operation(live(), aim), qa.pose_operation(live(), aim))
    with predicted(budget):   # With its margin, past one turn on its own.
        refusal("one_call_past_one_turn_refused", "LIMIT_EXCEEDED", "TURN_BUDGET", qa.pose_operation(live(), aim))
    # S1-R5: past its deadline (margin or the turn's slack share, r6 S3) a stepping loop stops at its next frame and a
    # call without one is refused after it; a handler taking half the slack per run takes both past it on any machine.
    slack = wrapped_op_cost.SLACK_SHARE * budget

    def slows(*_args):
        time.sleep(slack / 2)
    with predicted(1e-6), qa.handler("frame_change_post", slows), qa.handler("depsgraph_update_post", slows):
        walking, operation = motion()
        job, result = qa.run(qa.program([operation], writes=[walking]))
        check("stepping_loop_stops_at_its_deadline", qa.refused(result, "LIMIT_EXCEEDED", "past the")
              and "TURN_BUDGET" in json.dumps(result, default=str) and wrapped_op_cost.passed() is not None and no_stages(),
              {"error": result.get("error"), "passed": wrapped_op_cost.passed()})
        result = refusal("call_past_its_deadline_refused_after_it", "LIMIT_EXCEEDED", "TURN_BUDGET",
                         qa.pose_operation(live(), aim))
        state["checks"]["call_past_its_deadline_refused_after_it"] &= (
            "past the" in (result.get("error") or "") and wrapped_op_cost.passed() is None)

    def raises(objects):
        raise RuntimeError("QA measure")
    with qa.declared("body_pose", lambda item: item.update(measure=raises)):
        refusal("measure_that_raises_refused", "INTERNAL_ERROR", "MEASURE_FAILED", words="measure could not run")
    with qa.declared("body_pose", lambda item: item.update(measure=lambda objects: {})):
        refusal("unmeasured_bound_refused", "INTERNAL_ERROR", "UNMEASURED", words="was not measured for bones")
    # The declaration's own seconds (price): counted by admission, so a priced call too long for the turn never runs.
    with qa.declared("body_pose", lambda item: item.update(price=raises)):
        refusal("price_that_raises_refused", "INTERNAL_ERROR", "PRICE_FAILED", words="price could not run")
    with qa.declared("body_pose", lambda item: item.update(price=lambda view: budget)):
        result = refusal("priced_past_one_turn_refused", "LIMIT_EXCEEDED", "TURN_BUDGET", qa.pose_operation(live(), aim))
        # Refused by admission, before the call: never the deadline's refusal after it ("past the"), which a slow
        # machine gives a call whose price admission ignored, with the same reason.
        state["checks"]["priced_past_one_turn_refused"] &= ('"declared_s": %s' % float(budget) in json.dumps(
            result, default=str) and "past the" not in (result.get("error") or ""))


def motion(name="Walk"):
    """A root-motion operation on the named walker, with its handle as observed now."""
    walker = qa.objects()[name]
    return walker, {"kind": "root_motion_extract", "target": qa.handle(walker), "parameters": {"mode": "IN_PLACE"}}


def action_cases():
    walking, other = qa.objects()["Walk"], qa.objects()["WalkTwin"]
    shared, own = walking.animation_data.action, other.animation_data.action
    other.animation_data.action = shared
    qa.queries.invalidate()
    walking, operation = motion()
    job, result = qa.run(qa.program([operation], writes=[walking]))
    check("shared_action_refused", qa.refused(result, "ACTION_SHARED") and no_stages(), result.get("error"))
    other.animation_data.action = own
    track = walking.animation_data.nla_tracks.new()
    track.strips.new("QA Tweak", 1, shared)
    walking.animation_data.use_tweak_mode = True
    qa.queries.invalidate()
    walking, operation = motion()
    job, result = qa.run(qa.program([operation], writes=[walking]))
    check("tweak_mode_refused", qa.refused(result, "UNSUPPORTED", "tweak mode") and no_stages(), result.get("error"))
    walking.animation_data.use_tweak_mode = False
    walking.animation_data.nla_tracks.remove(track)
    walking.animation_data.action = shared
    qa.queries.invalidate()


def call_cases():
    def refuse_after_action(self, context):
        bpy.data.actions.new("QA Left Behind")
        self.report({'ERROR'}, "QA refusal")
        return {'CANCELLED'}
    with qa.stub("angelo.qa_refuses", refuse_after_action), \
            qa.declared("body_pose", lambda item: item.update(operator="angelo.qa_refuses")):
        refusal("operator_refusal_refused", "VALIDATION", "OPERATOR_REFUSED")
    check("refusal_leaves_no_new_id", "QA Left Behind" not in bpy.data.actions)
    with qa.stub("angelo.qa_cancels", lambda self, context: {'CANCELLED'}), \
            qa.declared("body_pose", lambda item: item.update(operator="angelo.qa_cancels")):
        refusal("not_finished_refused", "CHECK_FAILED", "NOT_FINISHED")

    def link_outside(self, context):
        bpy.data.scenes[0].collection.objects.link(context.scene.objects[self.armature])
    with qa.stub("angelo.qa_links", execute(link_outside)), \
            qa.declared("body_pose", lambda item: item.update(operator="angelo.qa_links")):
        result = refusal("target_linked_outside_the_stage_refused", "INTERNAL_ERROR", "",
                         words="must not also be linked to a live collection")
    check("live_scene_holds_one_rig", len([o for o in bpy.data.scenes[0].objects if o.name.startswith("Live")]) == 1,
          result.get("error"))
    frames = []

    def move_frame(self, context):
        context.scene.frame_set(50)

    def frame_check(parameters, before, after):
        stage = next(scene for scene in bpy.data.scenes if scene.get("_angelo_program_stage"))
        frames.append(stage.frame_current)
        return []
    with qa.stub("angelo.qa_frames", execute(move_frame)), qa.declared("body_pose", lambda item: item.update(
            operator="angelo.qa_frames", checks=frame_check)):
        job, result = pose_run()
        job.cancel()
    check("frame_put_back", frames == [qa.window.scene.frame_current], frames)


def change_cases():
    bpy.data.meshes.new("QA Free")
    cases = (
        ("freed_id_refused", "FREED_DATA", lambda self, context: bpy.data.meshes.remove(bpy.data.meshes["QA Free"]), {}),
        ("new_material_refused", "NEW_DATABLOCKS", lambda self, context: bpy.data.materials.new("QA"), {}),
        ("object_outside_the_stage_refused", "OUTSIDE_STAGE", lambda self, context: bpy.data.objects.new("QA", None),
         {"creates": frozenset({"object"})}),
        ("bone_constraint_refused", "POSE_DATA", lambda self, context: context.scene.objects[
            self.armature].pose.bones[0].constraints.new("COPY_ROTATION"), {}),
        ("undeclared_location_refused", "UNDECLARED_CHANGE", lambda self, context: setattr(
            context.scene.objects[self.armature], "location", (0, 0, 5)), {}),
        ("infinite_channel_refused", "NON_FINITE", lambda self, context: setattr(
            context.scene.objects[self.armature].pose.bones[0], "location", (float("nan"), 0, 0)), {}),
    )
    for index, (name, reason, body, changes) in enumerate(cases):
        idname = "angelo.qa_change_%d" % index
        with qa.stub(idname, execute(body)), qa.declared("body_pose", lambda item: item.update(
                dict(changes, operator=idname))):
            code = "CHECK_FAILED" if reason == "NON_FINITE" else "UNSUPPORTED"
            refusal(name, code, reason)

    def move_twin(self, context):
        context.scene.objects[self.other].location.z += 1

    twin = qa.objects()["Twin"]
    other = {"type": "string", "minLength": 1, "maxLength": 63, "handle": {"object_type": "ARMATURE", "role": "read"}}

    def with_other(item):
        item["parameters"]["properties"]["other"] = other
        item["map"]["other"] = "other"
        item["operator"] = "angelo.qa_moves_twin"
    with qa.stub("angelo.qa_moves_twin", execute(move_twin), {"other": bpy.props.StringProperty()}), \
            qa.declared("body_pose", with_other):
        refusal("read_handle_moved_refused", "CHECK_FAILED", "READ_HANDLE_CHANGED",
                qa.pose_operation(live(), qa.reach(live()), other=qa.handle(twin)), reads=[twin])

    def move_vertex(self, context):
        mesh = context.scene.objects[self.armature].data
        mesh.vertices[0].co.z += 1

    cube = qa.objects()["Cube"]
    with qa.stub("angelo.qa_moves_vertex", execute(move_vertex)), qa.declared("body_pose", lambda item: item.update(
            operator="angelo.qa_moves_vertex", target="MESH", mutates=frozenset({"mesh"}), keeps_geometry=True,
            measure=lambda objects: {"bones": 1, "constraints": 0})):
        before = [tuple(v.co) for v in cube.data.vertices]
        job, result = qa.run(qa.program([qa.pose_operation(cube, [0, 0, 1])], writes=[cube]))
        check("keeps_geometry_broken_refused", qa.refused(result, "CHECK_FAILED") and "GEOMETRY_CHANGED" in json.dumps(
            result, default=str) and no_stages() and [tuple(v.co) for v in qa.objects()["Cube"].data.vertices] == before,
            result.get("error"))


def check_cases():
    def raises(parameters, before, after):
        raise KeyError("QA")
    with qa.declared("body_pose", lambda item: item.update(checks=raises)):
        refusal("check_that_raises_refused", "INTERNAL_ERROR", "DECLARED_FAILED", words="checks could not run")
    with qa.declared("body_pose", lambda item: item.update(checks=lambda parameters, before, after: ["pass"])):
        refusal("malformed_check_row_refused", "INTERNAL_ERROR", "MALFORMED_CHECK", words="a row the runner cannot read")


def main():
    try:
        qa.rig("Live")
        qa.rig("Twin", 3.0)
        qa.walker("Walk", 6.0)
        qa.walker("WalkTwin", 9.0)
        controls = qa.rig("Controls", 12.0)
        for bone in controls.data.bones:
            bone.use_deform = False
        controls.animation_data_create().action = bpy.data.actions["WalkWalk"].copy()
        bpy.ops.mesh.primitive_cube_add(location=(-3, 0, 1))
        bpy.context.view_layer.update()
        bpy.ops.ed.undo_push(message="Wrapped op guards QA scene")
        qa.queries.invalidate()
        for case in (identity_cases, budget_cases, action_cases, call_cases, change_cases, check_cases):
            try:
                case()
            except Exception:
                state.setdefault("errors", {})[case.__name__] = traceback.format_exc()
        state["success"] = len(state["checks"]) == EXPECTED and all(state["checks"].values()) and not state.get("errors")
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_WRAPPED_OP_GUARDS", json.dumps(
        {"success": state["success"], "count": len(state["checks"]),
         "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
