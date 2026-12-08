# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared helpers for the wrapped-operations Blender suites (``test_blender_wrapped_ops``,
``test_blender_wrapped_op_guards``). Not a test file itself; import after the add-on is enabled.

* ``program``/``run``/``commit``/``undo``: an ``angelo_scene_program`` as a model's call is normalized
  (``tool_specs.validate_call``), staged, settled and committed through the QA commit operator (one Undo step).
* ``rig``/``walker``: procedural humanoids (``qa_humanoid``), Euler-moded limbs; a walker has a root and a walk.
* ``stub``: a test-only operator with Pose Body's properties and a given ``execute``, sealed for the duration as the
  add-on's own are (``wrapped_op_seal.qa_records``: only in a process started as an isolated test; the runner reads
  the seal through its closure, never a module name a script could rebind).
* ``declared``: the runner's sealed declaration for one kind, changed for the duration.
"""

import contextlib
import copy

import bpy

from angelo_agent import native_programs as native, read_only, scene_queries as queries
from angelo_agent import wrapped_op_kinds, wrapped_op_seal
from angelo_agent.tool_specs import validate_call
from qa_humanoid import humanoid, walk

ROLES = ["Hips", "Spine", "Chest", "Neck", "Head"] + [
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
HEIGHT = 1.8
window = bpy.context.window_manager.windows[0]


def objects():
    return window.scene.objects


def handle(obj):
    return queries.object_handle(obj)


def binding(obj):
    return {"handle": handle(obj), "revision": queries.object_revision(window, obj)}


def program(operations, writes=(), reads=()):
    return validate_call("angelo_scene_program", {"mode": "APPLY", "operations": operations,
                                                  "read_set": [binding(obj) for obj in reads],
                                                  "write_set": [binding(obj) for obj in writes]})


def settle(job):
    for _ in range(4000):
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


def readbacks(job):
    """The wrapped operations' read-back rows of a staged program."""
    result = job.result or {}   # None until the job settles into a result; staged rows are on the job itself.
    rows = list(getattr(job, "operation_results", None) or [])
    rows += [row for key in ("operations", "results", "operation_results", "outcomes") for row in (result.get(key) or [])]
    return [row for row in rows if isinstance(row, dict) and "wrapped" in row]


def refused(result, code, words=""):
    """A failed program whose refusal names ``code`` (its code field or its error text) and ``words``."""
    said = "%s %s" % (result.get("error_code") or result.get("code") or "", result.get("error") or "")
    return result.get("status") == "failed" and code in said and words in said


def rig(name, x=0.0, root=False):
    names = {role: name + "_" + role for role in ROLES + (["Root"] if root else [])}
    obj = humanoid(name, names, HEIGHT, 0, clavicles=True, root=root)
    obj.location.x = x
    for bone in obj.pose.bones:
        if "Arm" in bone.name or "Leg" in bone.name:
            bone.rotation_mode = 'XYZ'
    bpy.context.view_layer.update()
    return obj


def tag_seconds(evaluation_seconds):
    """``(idle, direct)``: ``evaluation_seconds`` on an evaluated scene with nothing tagged, then with a throwaway rig
    that carries a heavy solver tagged: only the tag makes the second evaluate the solver again. A throwaway rig,
    removed after: evaluating the document writes a solved pose back to its rig, which would move later cases'
    start."""
    probe = rig("Tag Probe", 9.0)
    heavy = probe.pose.bones[-1].constraints.new("IK")
    heavy.target, heavy.subtarget = probe, probe.pose.bones[0].name
    heavy.iterations, heavy.chain_count = 10000, 0
    bpy.context.view_layer.update()
    idle, _total = evaluation_seconds(bpy.context, False, [])
    direct, _total = evaluation_seconds(bpy.context, False, [probe])
    armature = probe.data
    bpy.data.objects.remove(probe)
    bpy.data.armatures.remove(armature)
    bpy.context.view_layer.update()
    queries.invalidate()
    return idle, direct


def walker(name, x):
    obj = rig(name, x, root=True)
    walk(obj, {role: name + "_" + role for role in ROLES + ["Root"]})
    bpy.context.view_layer.update()
    return obj


def pose_values(obj):
    return {bone.name: [tuple(bone.location), tuple(bone.rotation_euler), tuple(bone.rotation_quaternion)]
            for bone in obj.pose.bones}


def reach(obj):
    """Forward and down from the right hand, within reach."""
    hand = obj.matrix_world @ obj.pose.bones[obj.name + "_RightHand"].head
    return [hand.x + 0.05 * HEIGHT, hand.y - 0.15 * HEIGHT, hand.z - 0.2 * HEIGHT]


def pose_operation(target, aim, **parameters):
    return {"kind": "body_pose", "target": handle(target),
            "parameters": dict({"targets": ["RIGHT_HAND"], "right_hand": aim}, **parameters)}


@contextlib.contextmanager
def declared(kind, change):
    """The runner's sealed declaration for ``kind``, as ``change(plain copy)`` leaves it, for the duration."""
    item = read_only.thawed(wrapped_op_kinds.declaration(kind))
    change(item)
    frozen = read_only.frozen(copy.copy(item))
    real = wrapped_op_kinds.declaration
    with patch_attr(wrapped_op_kinds, "declaration", lambda name: frozen if name == kind else real(name)):
        yield frozen


@contextlib.contextmanager
def handler(name, function):
    """``function`` as a Blender application handler ``name`` for the duration."""
    getattr(bpy.app.handlers, name).append(function)
    try:
        yield
    finally:
        getattr(bpy.app.handlers, name).remove(function)


@contextlib.contextmanager
def patch_attr(owner, name, value):
    before = getattr(owner, name)
    setattr(owner, name, value)
    try:
        yield
    finally:
        setattr(owner, name, before)


@contextlib.contextmanager
def stub(idname, execute, extra=None, poll=None):
    """A test operator ``idname`` with Pose Body's properties (plus ``extra``), its ``execute`` (and ``poll``) given,
    sealed for the duration (the runner refuses any operator it did not seal)."""
    module, name = idname.split(".", 1)
    annotations = {"armature": bpy.props.StringProperty(),
                   "targets": bpy.props.EnumProperty(items=[(r, r, "") for r in (
                       "HIPS", "HEAD", "LEFT_HAND", "RIGHT_HAND", "LEFT_FOOT", "RIGHT_FOOT")], options={'ENUM_FLAG'}),
                   **{part: bpy.props.FloatVectorProperty(size=3) for part in (
                       "hips", "head", "left_hand", "right_hand", "left_foot", "right_foot")},
                   "pin_feet": bpy.props.BoolProperty(), "limits": bpy.props.BoolProperty(),
                   "balance": bpy.props.BoolProperty(), **(extra or {})}
    body = {"bl_idname": idname, "bl_label": "QA " + name, "__annotations__": annotations, "execute": execute}
    if poll is not None:
        body["poll"] = classmethod(poll)
    cls = type("%s_OT_%s" % (module.upper(), name), (bpy.types.Operator,), body)
    bpy.utils.register_class(cls)
    try:
        with wrapped_op_seal.qa_records((idname,)):
            yield cls
    finally:
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:   # A case registered another class over it (which unregistered this one).
            pass
