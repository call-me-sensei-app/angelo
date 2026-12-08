# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions' v7 break-it findings, each closed as a class (doc/angelo/face_expressions.rst). Blender, no
viewport. Each check fails when its fix is reverted:

* M1: a small local sculpt on one of Angelo's keys, across or along its motion, is seen: Make Again keeps the key
  (named as edited) instead of overwriting it;
* S1: Remake Edited and Allow Large Meshes are refused to agent code (the person's to choose);
* S2: after the head is renamed, Markers Look Right still updates the made keys' landmark check, and the record
  says which keys are the head's own;
* S3: a head copied alone gets a board of its own from Add Controls (two boards, each head driven by its own), and a
  take on a copy still linked to the original's board is refused, the original's take untouched;
* N5: a later take replaces the earlier take whole, shapes it lacks included;
* N8: a board driver the person extended with a variable of their own is theirs, kept;
* N9: past the size bound, F3's invoke asks (Allow Large Meshes ticked, Run Anyway) instead of running.

v9 break-it review:
* S2: a board drives Keys, not objects: an Alt+D instance shares its board (a take on it is accepted, one board); a
  Shift+D copy outliving its deleted original keeps the board; re-adding controls with the head alone keeps the eyes
  driven (a take on head and eyes accepted); a joint Shift+D of head and board through Blender's own duplicate never
  keys the original's board from the copy;
* S3: a script's INVOKE with Remake Edited preset is refused before any dialog;
* N6: a Stop and Key that cannot key keeps recording, frames intact;
* N7: Markers Look Right on a head never vouches for its Shift+D copy's record.

Run by ``run_native_suites.py --include test_blender_face_keys`` (BACKGROUND). No provider, account or network.
Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np

assert bpy.app.background and "--factory-startup" in sys.argv
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
import face_rig_heads as heads  # noqa: E402
from angelo_agent import (face_rig_blender as fb, face_rig_confirm as confirm, face_rig_controls as fc,  # noqa: E402
                          face_rig_ops as ops, face_rig_spec as spec, grant_guard)

from face_keys_parts import (boards, curves, fresh, head, head_with_eyes, make,  # noqa: E402
                                         record, refused, select, take_file)

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}
CHECKS = "angelo_face_checks"


def check(name, condition, **observed):
    report["checks"][name] = bool(condition)
    if observed:
        report["observed"][name] = observed


def local_sculpts_are_kept():
    fresh()
    face = head()
    make(face)
    key = face.data.shape_keys
    base = np.array([p.co[:] for p in key.reference_key.data])
    results = {}
    for name, direction in (("mouthSmileLeft", (0.0, 1.0, 0.0)), ("jawOpen", (0.0, 0.0, 1.0))):   # Across, along.
        block = key.key_blocks[name]
        co = np.array([p.co[:] for p in block.data])
        moving = np.flatnonzero(np.linalg.norm(co - base, axis=1) > 1e-6)
        centre = co[moving[len(moving) // 2]]
        r = np.linalg.norm(co - centre, axis=1)
        near = np.argsort(r)[:30]   # A brush over about 30 vertices, 1 mm at its centre, falling off.
        weight = np.clip(1.0 - r[near] / (r[near].max() + 1e-9), 0.0, 1.0) ** 2
        co[near] += weight[:, None] * 0.001 * np.asarray(direction)
        block.data.foreach_set("co", co.astype(np.float32).ravel())
        results[name] = co.astype(np.float32)
    face.data.update()
    select(face)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    edited = record(face)["edited"]
    unchanged = all(np.array_equal(np.array([p.co[:] for p in key.key_blocks[n].data], np.float32), c)
                    for n, c in results.items())
    check("local_sculpts_kept_as_edited", {"mouthSmileLeft", "jawOpen"} <= set(edited) and unchanged, edited=edited)


def persons_switches_refused_to_agents():
    fresh()
    face = head()
    make(face)
    with grant_guard.agent_script():
        select(face)
        remake = refused(bpy.ops.angelo.face_expressions, replace_edited=True)
        select(face)
        large = refused(bpy.ops.angelo.face_markers, allow_large=True)
    select(face)
    person = bpy.ops.angelo.face_expressions("EXEC_DEFAULT", replace_edited=True)   # Not agent code: allowed.
    check("persons_switches_refused_to_agents", remake and "person" in remake and large and "person" in large
          and person == {"FINISHED"}, remake=remake, large=large)


def rename_then_confirm():
    fresh()
    face = head()
    make(face)
    fb.markers(face, bpy.context.scene)["NOSE_TIP"].location.z += 0.004   # Moved: unchecked until confirmed.
    select(face)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    face.name = "Hero_Face"
    error = confirm.confirm_markers(face, bpy.context.scene)
    trusted = next(c for c in record(face)["checks"] if c["name"] == "landmarks_trusted")
    own = record(face).get("own", {})
    check("rename_then_confirm", error == "" and trusted["passed"] is True and len(own.get("written", ())) == 52,
          detail=trusted["detail"], own=len(own.get("written", ())))


def copied_head_gets_its_own_board():
    fresh()
    face = head("Head")
    make(face)
    select(face)
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    board = face.data.shape_keys[fc.LINK]
    select(face)
    bpy.ops.angelo.face_capture("EXEC_DEFAULT", filepath=take_file(["jawOpen"], 0.25))
    original = [tuple(p.co) for p in curves(board)['["jawOpen"]'].keyframe_points]
    copy = face.copy()   # Shift+D of the head alone: its mesh and Key copied, the board not.
    copy.data = face.data.copy()
    bpy.context.scene.collection.objects.link(copy)
    for marker in fb.markers(face, bpy.context.scene).values():   # Its markers come along, as a joint duplicate would bring them.
        twin = marker.copy()
        bpy.context.scene.collection.objects.link(twin)
        twin.parent = copy
    select(copy)
    take = refused(bpy.ops.angelo.face_capture, filepath=take_file(["jawOpen"], 0.9))
    untouched = [tuple(p.co) for p in curves(board)['["jawOpen"]'].keyframe_points] == original
    select(copy)
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    own = copy.data.shape_keys[fc.LINK]
    boards = [o for o in bpy.data.objects if o.type == "ARMATURE" and o.get(fc.BOARD)]
    reads = lambda obj: {t.id for c in obj.data.shape_keys.animation_data.drivers   # noqa: E731
                         for v in c.driver.variables for t in v.targets if t.id is not None}
    check("copied_head_own_board", take and "belong" in take and untouched and own != board and len(boards) == 2
          and reads(copy) == {own} and reads(face) == {board}, take=take, boards=[b.name for b in boards])


def take_replaces_the_earlier_take_whole():
    fresh()
    face = head()
    make(face)
    key = face.data.shape_keys
    select(face)
    bpy.ops.angelo.face_capture("EXEC_DEFAULT", filepath=take_file(["jawOpen", "mouthSmileLeft"]))
    select(face)
    bpy.ops.angelo.face_capture("EXEC_DEFAULT", filepath=take_file(["jawOpen"]))
    paths = sorted(curves(key))
    check("take_replaces_earlier_take_whole", paths == ['key_blocks["jawOpen"].value'], paths=paths)


def extended_driver_is_the_persons():
    fresh()
    face = head()
    make(face)
    select(face)
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    key = face.data.shape_keys
    jaw = key.animation_data.drivers.find('key_blocks["jawOpen"].value')
    extra = jaw.driver.variables.new()   # The person's corrective reads their own object.
    extra.name = "mine"
    extra.targets[0].id = face
    extra.targets[0].data_path = "location.x"
    select(face)
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    jaw = key.animation_data.drivers.find('key_blocks["jawOpen"].value')
    check("extended_driver_kept", any(v.name == "mine" for v in jaw.driver.variables)
          and key.get("angelo_face_kept_drivers") == 1, kept=key.get("angelo_face_kept_drivers"))


def run_anyway_asks():
    fresh()
    face = head()
    select(face)
    asked = []
    operator = SimpleNamespace(allow_large=False, execute=lambda context: {"FINISHED"})
    manager = SimpleNamespace(invoke_props_dialog=lambda op, **kw: asked.append(kw) or {"RUNNING_MODAL"})
    context = SimpleNamespace(active_object=face, selected_objects=[face], window_manager=manager)
    old = spec.MAX_VERTICES
    spec.MAX_VERTICES = len(face.data.vertices) - 1
    try:
        large = ops._large_invoke(operator, context)
        ticked = operator.allow_large
        spec.MAX_VERTICES = old
        operator.allow_large = False
        small = ops._large_invoke(operator, context)
    finally:
        spec.MAX_VERTICES = old
    check("run_anyway_asks", large == {"RUNNING_MODAL"} and ticked and len(asked) == 1
          and asked[0].get("confirm_text") and small == {"FINISHED"}, asked=asked)


def board_cases():
    fresh()
    face, eye_l, eye_r = head_with_eyes()
    select(face, [eye_l, eye_r])
    bpy.ops.angelo.face_markers("EXEC_DEFAULT")
    select(face, [eye_l, eye_r])
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    select(face, [eye_l, eye_r])
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    board = face.data.shape_keys[fc.LINK]
    select(face)   # Re-added with the head alone: the eyes stay driven by it (S2).
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    select(face, [eye_l, eye_r])
    both = refused(bpy.ops.angelo.face_capture, filepath=take_file(["jawOpen", "eyeLookInLeft"]))
    check("re_add_keeps_the_parts", both is None and len(boards()) == 1, take=both)
    instance = face.copy()   # Alt+D: the same mesh and Key.
    bpy.context.scene.collection.objects.link(instance)
    select(instance)
    on_instance = refused(bpy.ops.angelo.face_capture, filepath=take_file(["jawOpen"]))
    check("instance_shares_the_board", on_instance is None and len(boards()) == 1
          and face.data.shape_keys[fc.LINK] == board, take=on_instance, boards=len(boards()))
    bpy.data.objects.remove(instance, do_unlink=True)
    copy = face.copy()   # Shift+D of the head alone, then the original deleted: the copy keeps the board.
    copy.data = face.data.copy()
    bpy.context.scene.collection.objects.link(copy)
    for marker in fb.markers(face, bpy.context.scene).values():
        twin = marker.copy()
        bpy.context.scene.collection.objects.link(twin)
        twin.parent = copy
    original_mesh = face.data
    bpy.data.objects.remove(face, do_unlink=True)
    check("original_mesh_unused", original_mesh.users == 0, users=original_mesh.users)
    select(copy)
    kept = refused(bpy.ops.angelo.face_capture, filepath=take_file(["jawOpen"]))
    select(copy)
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    check("copy_outliving_its_original_keeps_the_board", kept is None and len(boards()) == 1
          and copy.data.shape_keys[fc.LINK] == board, take=kept, boards=len(boards()))


def joint_duplicate_never_crosses():
    fresh()
    face = head("Head")
    make(face)
    select(face)
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    board = face.data.shape_keys[fc.LINK]
    select(face)
    bpy.ops.angelo.face_capture("EXEC_DEFAULT", filepath=take_file(["jawOpen"], 0.25))
    before = [tuple(p.co) for p in curves(board)['["jawOpen"]'].keyframe_points]
    select(face, [board, *fb.markers(face, bpy.context.scene).values()])   # Shift+D of the head with its board, as the person does it.
    bpy.ops.object.duplicate(linked=False)
    copy = next(o for o in bpy.context.selected_objects if o.type == "MESH")
    select(copy)
    result = refused(bpy.ops.angelo.face_capture, filepath=take_file(["jawOpen"], 0.9))
    after = [tuple(p.co) for p in curves(board)['["jawOpen"]'].keyframe_points]
    check("joint_duplicate_never_keys_the_original", after == before,
          take=result, linked_to_original=copy.data.shape_keys.get(fc.LINK) == board)


def invoke_with_remake_refused():
    fresh()
    face = head()
    make(face)
    old = spec.MAX_VERTICES
    spec.MAX_VERTICES = len(face.data.vertices) - 1   # Past the bound: invoke would ask the person.
    try:
        with grant_guard.agent_script():
            select(face)
            try:
                result = bpy.ops.angelo.face_expressions("INVOKE_DEFAULT", replace_edited=True)
            except RuntimeError as error:
                result = str(error)
    finally:
        spec.MAX_VERTICES = old
    check("invoke_with_remake_refused", result != {"RUNNING_MODAL"} and "person" in str(result), result=str(result))


def stop_and_key_keeps_a_take_it_cannot_key():
    from angelo_agent import face_rig_capture as capture, face_rig_live as live
    fresh()
    face = head()
    make(face)
    error = live.start([face], 0)
    receiver = live.receiver()
    receiver.record()
    for k in range(20):
        receiver.accept(b"jawOpen=%f" % (k / 20.0), now=100.0 + k / 30.0)
    real = ops._write_curves
    refusal = capture.CaptureError("Head's animation comes from a linked file: make it local first")

    def refuses(*_args, **_kwargs):   # As a refusal found only now does (a linked Action, another face's board).
        raise refusal
    ops._write_curves = refuses
    try:
        try:
            live.record_stop(bpy.context.scene)
            raised = None
        except capture.CaptureError as caught:
            raised = str(caught)
    finally:
        ops._write_curves = real
    state = receiver.status()
    check("stop_and_key_keeps_its_take", error == "" and raised and state["recording"] and state["recorded"] == 20,
          raised=raised, recorded=state["recorded"])
    live.stop()


def confirm_never_vouches_for_a_copy():
    fresh()
    face = head()
    make(face)
    copy = face.copy()
    copy.data = face.data.copy()
    bpy.context.scene.collection.objects.link(copy)
    before = copy.data.shape_keys[CHECKS]
    fb.markers(face, bpy.context.scene)["NOSE_TIP"].location.z += 0.004
    select(face)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    confirm.confirm_markers(face, bpy.context.scene)
    check("confirm_never_vouches_for_a_copy", copy.data.shape_keys[CHECKS] == before
          and next(c for c in record(face)["checks"] if c["name"] == "landmarks_trusted")["passed"] is True)


try:
    local_sculpts_are_kept()
    board_cases()
    joint_duplicate_never_crosses()
    invoke_with_remake_refused()
    stop_and_key_keeps_a_take_it_cannot_key()
    confirm_never_vouches_for_a_copy()
    persons_switches_refused_to_agents()
    rename_then_confirm()
    copied_head_gets_its_own_board()
    take_replaces_the_earlier_take_whole()
    extended_driver_is_the_persons()
    run_anyway_asks()
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("FACE_KEYS failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
