# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions' v5 break-it findings, each closed as a class (doc/angelo/face_expressions.rst). Blender, no
viewport. Each check fails when its fix is reverted:

* M1, trust by who vouched: landmarks a caller sets (a ``landmarks`` parameter with the chin moved, or a moved
  marker) and a given way the face looks leave ``landmarks_trusted`` unknown, never True; Markers Look Right from agent
  code is refused (entry and operator); the person's confirmation trusts them and updates the made keys' check; a
  confirmed marker moved again is no longer confirmed;
* S1, a take keeps the person's hand keys on the take's own shapes (left out and said) and replaces only an earlier
  take's curves, set to linear;
* S2/N10/N11, the board is the one the face's Key points at: renaming the head never makes a second board, the
  board stays where the person put it with their own bone, and a driver pointing at a copy of the board is theirs;
* S4, a linked face is refused by Add Controls, a take and Live before anything is made;
* S5, a Basis edit carried into the keys and an applied scale leave Angelo's keys Angelo's (replaced, not "edited");
* N7, a head sheared by a rotated, unevenly scaled parent (equal axis lengths) is refused.

Run by ``run_native_suites.py --include test_blender_face_trust`` (BACKGROUND). No provider, account or network.
Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

assert bpy.app.background and "--factory-startup" in sys.argv
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
import face_rig_heads as heads  # noqa: E402
from angelo_agent import (face_rig_blender as fb, face_rig_confirm as confirm, face_rig_ops as ops,  # noqa: E402
                          grant_guard)

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}


def check(name, condition, **observed):
    report["checks"][name] = bool(condition)
    if observed:
        report["observed"][name] = observed


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    from angelo_agent import face_rig_ui
    for cls in face_rig_ui.CLASSES:
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)


def head(name="Face", matrix=None):
    pts, tris, truth, _parts = heads.head()
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(p) for p in pts], [], [tuple(int(i) for i in t) for t in tris])
    me.update()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    if matrix is not None:
        obj.matrix_world = matrix
    return obj, truth


def select(active, others=()):
    for obj in bpy.context.scene.objects:
        obj.select_set(False)
    for obj in (active, *others):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = active


def refused(operator, **properties):
    try:
        result = operator("EXEC_DEFAULT", **properties)
    except RuntimeError as error:
        return str(error)
    return None if "FINISHED" in result else "cancelled"


def trusted(obj):
    found = json.loads(obj.data.shape_keys["angelo_face_checks"])
    return next(c for c in found["checks"] if c["name"] == "landmarks_trusted")


def make(face, others=(), **options):
    select(face, others)
    bpy.ops.angelo.face_markers("EXEC_DEFAULT")
    select(face, others)
    return bpy.ops.angelo.face_expressions("EXEC_DEFAULT", **options)


def curves(owner):
    from bpy_extras import anim_utils
    animation = owner.animation_data
    bag = anim_utils.action_get_channelbag_for_slot(animation.action, animation.action_slot)
    return {c.data_path: c for c in bag.fcurves} if bag is not None else {}


def take_file(shapes):
    rows = ["time," + ",".join(shapes)]
    for i in range(61):
        rows.append("%f," % (i / 30.0) + ",".join("%.3f" % (0.5 * (1 + np.sin(i / 10.0))) for _ in shapes))
    path = Path(tempfile.mkdtemp()) / "take.csv"
    path.write_text("\n".join(rows) + "\n")
    return str(path)


def trust_by_who_vouched():
    fresh()
    face, _truth = head()
    make(face)
    status = json.loads(face[fb.STATUS])
    proposed = status["proposed"]
    # The caller's own chin (a landmarks parameter), away from the proposal: not checked, never trusted.
    given = dict(proposed, CHIN=[proposed["CHIN"][0], proposed["CHIN"][1], proposed["CHIN"][2] - 0.01])
    select(face)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT", landmarks=json.dumps(given))
    found = trusted(face)
    check("given_landmark_not_trusted", found["passed"] is not True and "CHIN" in found["detail"],
          detail=found["detail"])
    # A moved marker, by anyone: not trusted either.
    fb.markers(face, bpy.context.scene)["CHIN"].location.z -= 0.01
    select(face)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    check("moved_marker_not_trusted", trusted(face)["passed"] is not True, detail=trusted(face)["detail"])
    # A way the face looks that was given: unchecked.
    select(face)
    bpy.ops.angelo.face_markers("EXEC_DEFAULT", forward="-Y")
    doubts = json.loads(face[fb.STATUS])["doubts"]
    check("given_forward_is_a_doubt", any("given" in d for d in doubts), doubts=doubts)
    # Agent code cannot vouch: the entry and the operator both refuse, the record unchanged.
    select(face)
    bpy.ops.angelo.face_markers("EXEC_DEFAULT")
    fb.markers(face, bpy.context.scene)["CHIN"].location.z -= 0.01
    select(face)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    before = face[fb.STATUS]
    entry = operator = None
    with grant_guard.agent_script():
        try:
            confirm.confirm_markers(face, bpy.context.scene)
        except grant_guard.Refused as error:
            entry = str(error)
        select(face)
        operator = refused(bpy.ops.angelo.face_markers_confirm)
    check("agent_cannot_confirm", entry is not None and operator is not None and face[fb.STATUS] == before
          and trusted(face)["passed"] is not True, entry=entry, operator=operator)
    # The person's Markers Look Right (the card calls the entry): trusted, and the made keys' check says so.
    error = confirm.confirm_markers(face, bpy.context.scene)
    found = trusted(face)
    check("person_confirms", error == "" and found["passed"] is True and "confirmed" in json.loads(face[fb.STATUS]),
          error=error, detail=found["detail"])
    fb.markers(face, bpy.context.scene)["NOSE_TIP"].location.y -= 0.01   # Moved after confirming: no longer the person's.
    select(face)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    check("moved_after_confirm_not_trusted", trusted(face)["passed"] is not True, detail=trusted(face)["detail"])


def take_keeps_hand_keys():
    fresh()
    face, _truth = head()
    make(face)
    key = face.data.shape_keys
    block = key.key_blocks["jawOpen"]
    for frame, value in ((1, 0.0), (10, 0.8)):   # The person's own keys on a shape the take carries.
        block.value = value
        block.keyframe_insert("value", frame=frame)
    path = 'key_blocks["jawOpen"].value'
    hand = [tuple(p.co) for p in curves(key)[path].keyframe_points]
    select(face)
    bpy.ops.angelo.face_capture("EXEC_DEFAULT", filepath=take_file(["jawOpen", "mouthSmileLeft"]))
    found = curves(key)
    smile = found.get('key_blocks["mouthSmileLeft"].value')
    check("take_keeps_hand_keys", [tuple(p.co) for p in found[path].keyframe_points] == hand
          and smile is not None and smile.group is not None and smile.group.name == ops.GROUP,
          hand=len(hand), after=len(found[path].keyframe_points))
    check("take_keys_linear", smile is not None and {p.interpolation for p in smile.keyframe_points} == {"LINEAR"})
    count = len(smile.keyframe_points)
    select(face)
    bpy.ops.angelo.face_capture("EXEC_DEFAULT", filepath=take_file(["mouthSmileLeft"]), start_frame=30)
    again = curves(key)['key_blocks["mouthSmileLeft"].value']
    check("later_take_replaces_earlier", again.keyframe_points[0].co[0] == 30.0 and len(curves(key)) == 2,
          first=again.keyframe_points[0].co[0], before=count)


def board_by_pointer():
    from angelo_agent import face_rig_controls as fc
    fresh()
    face, _truth = head("Head")
    make(face)
    select(face)
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    key = face.data.shape_keys
    arm = key[fc.LINK]
    pointer = arm.as_pointer()
    arm.location.x += 1.0   # The person moves the board aside and adds a bone of their own.
    bpy.context.view_layer.update()
    place = tuple(arm.matrix_world.translation)
    select(arm)
    bpy.ops.object.mode_set(mode="EDIT")
    mine = arm.data.edit_bones.new("Mine")
    mine.head, mine.tail = (0.0, 0.0, 0.0), (0.0, 0.0, 0.1)
    bpy.ops.object.mode_set(mode="OBJECT")
    copy = arm.copy()   # Shift+D: a copy of the board, tag and all; the person points jawOpen at it.
    bpy.context.scene.collection.objects.link(copy)
    jaw = key.animation_data.drivers.find('key_blocks["jawOpen"].value')
    for var in jaw.driver.variables:
        for target in var.targets:
            target.id = copy
    face.name = "Hero_Head"   # Renamed: the board is still found through the Key.
    select(face)
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    boards = [o for o in bpy.data.objects if o.type == "ARMATURE" and o.get(fc.BOARD)]
    again = key[fc.LINK]
    targets = {t.id.as_pointer() for c in key.animation_data.drivers for v in c.driver.variables for t in v.targets
               if t.id is not None and c.data_path != jaw.data_path}
    check("renamed_head_one_board", len(boards) == 2 and again.as_pointer() == pointer and targets == {pointer},
          boards=[o.name for o in boards])
    bpy.context.view_layer.update()
    check("board_kept_in_place", np.allclose(again.matrix_world.translation, place) and "Mine" in again.data.bones,
          place=place, now=tuple(again.matrix_world.translation), bones=len(again.data.bones))
    jaw = key.animation_data.drivers.find('key_blocks["jawOpen"].value')
    check("copy_driver_is_the_persons", all(t.id == copy for v in jaw.driver.variables for t in v.targets)
          and key.get("angelo_face_kept_drivers") == 1, kept=key.get("angelo_face_kept_drivers"))


def linked_refused_up_front():
    from angelo_agent import face_rig_live as live
    fresh()
    face, _truth = head()
    make(face)
    library = Path(tempfile.mkdtemp()) / "library.blend"
    bpy.data.libraries.write(str(library), {face, *fb.markers(face, bpy.context.scene).values()})
    fresh()
    with bpy.data.libraries.load(str(library), link=True) as (_source, target):
        target.objects = ["Face"] + [o for o in _source.objects if o != "Face"]
    for obj in target.objects:
        bpy.context.scene.collection.objects.link(obj)
    linked = bpy.data.objects["Face"]
    select(linked)
    armatures, actions = len(bpy.data.armatures), len(bpy.data.actions)
    controls = refused(bpy.ops.angelo.face_controls)
    select(linked)
    take = refused(bpy.ops.angelo.face_capture, filepath=take_file(["jawOpen"]))
    error = live.start([linked], 0)
    vouched = confirm.confirm_markers(linked, bpy.context.scene)   # Markers Look Right writes the head's record too (v7 review N2).
    check("linked_refused_by_every_step", all(m and "linked" in m for m in (controls, take, error, vouched))
          and len(bpy.data.armatures) == armatures and len(bpy.data.actions) == actions and live.receiver() is None,
          controls=controls, take=take, live=error, confirm=vouched)
    live.stop()


def signature_survives_basis_and_scale():
    fresh()
    face, _truth = head()
    make(face)
    select(face)
    face.active_shape_key_index = 0   # The Basis: an edit there is carried into the keys.
    bpy.ops.object.mode_set(mode="EDIT")
    mesh = bmesh.from_edit_mesh(face.data)
    mesh.verts.ensure_lookup_table()
    mesh.verts[0].co.z += 0.002
    bmesh.update_edit_mesh(face.data)
    bpy.ops.object.mode_set(mode="OBJECT")
    select(face)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    edited = json.loads(face.data.shape_keys["angelo_face_checks"])["edited"]
    check("basis_edit_keeps_ownership", not edited, edited=edited[:6])
    face.scale = (2.0, 2.0, 2.0)
    select(face)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    select(face)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    edited = json.loads(face.data.shape_keys["angelo_face_checks"])["edited"]
    check("applied_scale_keeps_ownership", not edited, edited=edited[:6])
    face.rotation_euler = (0.3, -0.2, 1.1)   # An applied rotation too (v7 break-it review, M1's invariance list).
    select(face)
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)
    select(face)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    edited = json.loads(face.data.shape_keys["angelo_face_checks"])["edited"]
    check("applied_rotation_keeps_ownership", not edited, edited=edited[:6])


def shear_refused():
    fresh()
    parent = bpy.data.objects.new("Parent", None)
    bpy.context.scene.collection.objects.link(parent)
    parent.scale = (1.0, 2.0, 2.5 ** 0.5)   # With a 45 degree turn below it: equal axis lengths, not at right angles.
    face, _truth = head(matrix=Matrix.Rotation(np.pi / 4, 4, "Z"))
    face.parent = parent
    bpy.context.view_layer.update()
    select(face)
    message = refused(bpy.ops.angelo.face_markers)
    check("sheared_head_refused", message and "unevenly" in message and not fb.markers(face, bpy.context.scene), message=message)


try:
    trust_by_who_vouched()
    take_keeps_hand_keys()
    board_by_pointer()
    linked_refused_up_front()
    signature_survives_basis_and_scale()
    shear_refused()
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("FACE_TRUST failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
