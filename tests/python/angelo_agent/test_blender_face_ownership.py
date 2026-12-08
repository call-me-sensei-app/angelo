# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions never overwrites or loses the person's work, and says what it cannot do before doing anything
(doc/angelo/face_expressions.rst, "Ownership" and "Refusals"). Blender, no viewport.

Run by ``run_native_suites.py --include test_blender_face_ownership`` (BACKGROUND). Each check fails when its fix is
reverted:

* one eye mesh shared by two eye objects (one mirrored) is refused before anything is written, naming them;
* the checks read the keys on the meshes: a person's own ``jawOpen`` (left still) is kept and reported still;
  a selected mesh outside the face is named as left out;
* a key Angelo made and the person sculpted survives Make again (named as edited) unless Replace Edited is on;
* a key already driven by the person's own rig keeps its driver when the board is added;
* hand animation on the board and on a face's keys keeps playing after a take is imported, and the board added again
  is the same object with its Action and every driver still pointing at it;
* a mirrored or unevenly scaled head, a Mirror shown only in renders, absolute shape keys, a linked mesh and meshes
  past the vertex bound are refused before any marker or key is written;
* a head lying on its back is read with its Up chosen; the proposal's doubts and the ``landmarks_trusted`` check are
  in the record: a featureless head is not trusted, moved markers are unchecked until the person confirms them.

No provider, account or network. Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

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
from angelo_agent import face_rig_blender as fb, face_rig_spec as spec  # noqa: E402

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


def mesh_object(name, points, triangles, matrix=None, data=None):
    me = data
    if me is None:
        me = bpy.data.meshes.new(name)
        me.from_pydata([tuple(p) for p in points], [], [tuple(int(i) for i in t) for t in triangles])
        me.update()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    if matrix is not None:
        obj.matrix_world = matrix
    return obj


def select(active, others=()):
    for obj in bpy.context.scene.objects:
        obj.select_set(False)
    for obj in (active, *others):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = active


def refused(operator, **properties):
    try:
        operator("EXEC_DEFAULT", **properties)
    except RuntimeError as error:
        return str(error)
    return None


def head(matrix=None, **options):
    pts, tris, truth, parts = heads.head(**options)
    return mesh_object("Face", pts, tris, matrix), truth, (pts, tris, parts)


def record(obj):
    return json.loads(obj.data.shape_keys["angelo_face_checks"])


def make(face, others=(), **options):
    select(face, others)
    bpy.ops.angelo.face_markers("EXEC_DEFAULT")
    select(face, others)
    return bpy.ops.angelo.face_expressions("EXEC_DEFAULT", **options)


def shared_eye_mesh():
    """Two eye objects using one mesh, the second mirrored (Alt+D, scale X -1): refused, nothing written."""
    fresh()
    pts, tris, truth, parts = heads.head()
    eye = parts["EYE_L"]
    keep = np.setdiff1d(np.arange(len(pts)), np.concatenate([parts["EYE_L"], parts["EYE_R"]]))
    remap = -np.ones(len(pts), int)
    remap[keep] = np.arange(len(keep))
    face = mesh_object("Face", pts[keep], remap[tris[np.all(np.isin(tris, keep), axis=1)]])
    local = -np.ones(len(pts), int)
    local[eye] = np.arange(len(eye))
    left = mesh_object("Eye L", pts[eye], local[tris[np.all(np.isin(tris, eye), axis=1)]])
    right = mesh_object("Eye R", None, None, Matrix.Scale(-1.0, 4, (1.0, 0.0, 0.0)), data=left.data)
    select(face, [left, right])
    bpy.ops.angelo.face_markers("EXEC_DEFAULT")
    select(face, [left, right])
    message = refused(bpy.ops.angelo.face_expressions)
    check("shared_mesh_refused", message and "Eye L" in message and "Eye R" in message
          and face.data.shape_keys is None and left.data.shape_keys is None, message=message)
    right.data = left.data.copy()   # Make Single User: each eye its own keys.
    select(face, [left, right])
    result = bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    blocks = right.data.shape_keys.key_blocks if right.data.shape_keys else {}
    moved = lambda name: float(np.abs(np.array([d.co[:] for d in blocks[name].data]) -   # noqa: E731
                                     np.array([d.co[:] for d in blocks["Basis"].data])).max()) if name in blocks else 0
    check("single_user_eyes_each_keyed", result == {"FINISHED"} and moved("eyeLookInRight") > 0.0
          and moved("eyeLookInLeft") == 0.0, right_in=moved("eyeLookInRight"), left_in=moved("eyeLookInLeft"))


def checks_read_the_keys():
    """A person's own jawOpen, left still, is kept; the checks see it still (they read the file)."""
    fresh()
    face, _truth, _ = head()
    face.shape_key_add(name="Basis", from_mix=False)
    face.shape_key_add(name="jawOpen", from_mix=False)   # The person's: no offsets.
    stray = mesh_object("Stray", [(5, 5, 5), (6, 5, 5), (5, 6, 5)], [(0, 1, 2)])   # Selected, far off the face.
    make(face, [stray])
    found = record(face)
    check("left_out_named", any("Stray" in note for note in found["notes"]) and stray.data.shape_keys is None,
          notes=[n for n in found["notes"] if "left out" in n])
    moves = next(c for c in found["checks"] if c["name"] == "every_shape_moves")
    check("checks_read_written_keys", "jawOpen" in found["kept"] and not moves["passed"]
          and "jawOpen" in moves["detail"], detail=moves["detail"])


def sculpted_key_kept():
    fresh()
    face, _truth, _ = head()
    make(face)
    block = face.data.shape_keys.key_blocks["eyeBlinkLeft"]
    co = np.empty(len(block.data) * 3, np.float32)
    block.data.foreach_get("co", co)
    co[2::3] += 0.001   # The person sculpts the key.
    block.data.foreach_set("co", co)
    select(face)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    after = np.empty_like(co)
    block.data.foreach_get("co", after)
    found = record(face)
    check("sculpted_key_survives_make", np.array_equal(after, co) and "eyeBlinkLeft" in found["edited"],
          edited=found["edited"])
    select(face)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT", replace_edited=True)
    block.data.foreach_get("co", after)
    check("replace_edited_replaces", not np.array_equal(after, co) and "eyeBlinkLeft" not in record(face)["edited"])


def own_driver_kept():
    fresh()
    face, _truth, _ = head()
    make(face)
    key = face.data.shape_keys
    own = key.driver_add('key_blocks["jawOpen"].value')
    own.driver.type = "SCRIPTED"
    own.driver.expression = "0.25"   # The person's own rig drives it.
    select(face)
    result = bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    jaw = key.animation_data.drivers.find('key_blocks["jawOpen"].value')
    smile = key.animation_data.drivers.find('key_blocks["mouthSmileLeft"].value')
    check("own_driver_kept", result == {"FINISHED"} and jaw is not None and jaw.driver.expression == "0.25"
          and smile is not None and key.get("angelo_face_kept_drivers") == 1,
          expression=jaw.driver.expression if jaw else None)


def take_file(shapes):
    rows = ["time," + ",".join(shapes)]
    for i in range(61):
        rows.append("%f," % (i / 30.0) + ",".join("%.3f" % (0.5 * (1 + np.sin(i / 10.0))) for _ in shapes))
    path = Path(tempfile.mkdtemp()) / "take.csv"
    path.write_text("\n".join(rows) + "\n")
    return str(path)


def hand_animation_survives():
    from angelo_agent import face_rig_controls as fc
    fresh()
    face, _truth, _ = head()
    make(face)
    # A face with no board: hand animation on one key, a take on another.
    key = face.data.shape_keys
    key.key_blocks["eyeBlinkLeft"].value = 1.0
    key.key_blocks["eyeBlinkLeft"].keyframe_insert("value", frame=5)
    before = key.animation_data.action
    select(face)
    bpy.ops.angelo.face_capture("EXEC_DEFAULT", filepath=take_file(["jawOpen"]))
    paths = sorted(c.data_path for c in _curves(key))
    check("take_adds_to_key_animation", key.animation_data.action == before and len(paths) == 2,
          paths=paths)
    # A board with a hand-keyed control, then a take, then the board added again.
    select(face)
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    arm = key[fc.LINK]
    arm.pose.bones["Corner.L"].location = (0.0, fc.RANGE, 0.0)
    arm.pose.bones["Corner.L"].keyframe_insert("location", frame=3)
    action = arm.animation_data.action
    select(face)
    bpy.ops.angelo.face_capture("EXEC_DEFAULT", filepath=take_file(["jawOpen", "mouthSmileLeft"]))
    paths = sorted(c.data_path for c in _curves(arm))
    check("take_adds_to_board_animation", arm.animation_data.action == action
          and any("Corner.L" in p for p in paths) and '["jawOpen"]' in paths, paths=paths)
    pointer = arm.as_pointer()
    select(face)
    bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    again = key[fc.LINK]
    targets = {t.id.as_pointer() for c in key.animation_data.drivers for v in c.driver.variables for t in v.targets
               if t.id is not None}
    check("board_rebuilt_in_place", again.as_pointer() == pointer and again.animation_data.action == action
          and len(_curves(again)) == len(paths) and targets == {pointer}, curves=len(_curves(again)))


def _curves(owner):
    from bpy_extras import anim_utils
    animation = owner.animation_data
    bag = anim_utils.action_get_channelbag_for_slot(animation.action, animation.action_slot)
    return list(bag.fcurves) if bag is not None else []


def refused_before_work():
    fresh()
    face, _truth, _ = head(Matrix.Scale(-1.0, 4, (1.0, 0.0, 0.0)))
    select(face)
    message = refused(bpy.ops.angelo.face_markers)
    check("mirrored_head_refused", message and "mirrored" in message and not fb.markers(face, bpy.context.scene), message=message)
    face.matrix_world = Matrix.Diagonal((1.0, 1.0, 1.5, 1.0))
    message = refused(bpy.ops.angelo.face_markers)
    check("uneven_scale_refused", message and "unevenly" in message and not fb.markers(face, bpy.context.scene), message=message)
    face.matrix_world = Matrix.Identity(4)
    mirror = face.modifiers.new("Mirror", "MIRROR")
    mirror.show_viewport = False   # Only in renders: still a copy of one side.
    message = refused(bpy.ops.angelo.face_markers)
    check("render_only_mirror_refused", message and "Mirror" in message, message=message)
    face.modifiers.remove(mirror)
    face.shape_key_add(name="Basis", from_mix=False)
    face.data.shape_keys.use_relative = False
    message = refused(bpy.ops.angelo.face_markers)
    check("absolute_keys_refused", message and "absolute" in message, message=message)
    # A linked mesh: written to a library file, linked back.
    fresh()
    library = Path(tempfile.mkdtemp()) / "library.blend"
    face, _truth, _ = head()
    bpy.data.libraries.write(str(library), {face})
    fresh()
    with bpy.data.libraries.load(str(library), link=True) as (source, target):
        target.objects = ["Face"]
    linked = target.objects[0]
    bpy.context.scene.collection.objects.link(linked)
    select(linked)
    message = refused(bpy.ops.angelo.face_markers)
    check("linked_mesh_refused", message and "linked" in message, message=message)
    # Past the vertex bound: refused with the count, nothing written.
    fresh()
    side = int(np.ceil(np.sqrt(spec.MAX_VERTICES + 1)))
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=side, y_subdivisions=side)
    big = bpy.context.active_object
    message = refused(bpy.ops.angelo.face_markers)
    check("vertex_bound_refused", message and str(len(big.data.vertices)) in message and not fb.markers(big, bpy.context.scene),
          vertices=len(big.data.vertices), message=message)


def up_and_trust():
    fresh()
    lying = Matrix.Rotation(-np.pi / 2, 4, "X")   # Lying on its back: it looks up (+Z), its top along +Y.
    face, truth, _ = head(lying)
    select(face)
    result = bpy.ops.angelo.face_markers("EXEC_DEFAULT", up="+Y")
    found = fb.read_markers(face, bpy.context.scene)
    spacing = float(np.linalg.norm(np.subtract(truth["EYE_L"], truth["EYE_R"])))
    off = float(np.linalg.norm(np.subtract(found.get("NOSE_TIP", (1e9,) * 3), truth["NOSE_TIP"]))) / spacing
    status = json.loads(face[fb.STATUS])
    check("up_option_reads_a_lying_head", result == {"FINISHED"} and off < 0.2 and not status["doubts"],
          nose_off=round(off, 3), doubts=status["doubts"])
    # A featureless head (an ellipsoid): every feature placed by proportion; doubts, and the check fails.
    fresh()
    rows, ring = 40, 48
    u, v = np.meshgrid(np.linspace(0.05, np.pi - 0.05, rows), np.linspace(0, 2 * np.pi, ring, endpoint=False),
                       indexing="ij")
    pts = np.stack([0.08 * np.sin(u) * np.cos(v), 0.1 * np.sin(u) * np.sin(v), 0.115 * np.cos(u)], -1).reshape(-1, 3)
    tris = []
    for i in range(rows - 1):
        for j in range(ring):
            a, b, c, d = i * ring + j, i * ring + (j + 1) % ring, (i + 1) * ring + j, (i + 1) * ring + (j + 1) % ring
            tris += [(a, b, c), (b, d, c)]
    blank = mesh_object("Blank", pts, tris)
    make(blank)
    trusted = next(c for c in record(blank)["checks"] if c["name"] == "landmarks_trusted")
    check("featureless_head_not_trusted", trusted["passed"] is False and json.loads(blank[fb.STATUS])["doubts"],
          detail=trusted["detail"])
    for empty in fb.markers(blank, bpy.context.scene).values():   # Every marker moved: set by someone, unchecked until confirmed.
        empty.location.x += 0.01
    select(blank)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    trusted = next(c for c in record(blank)["checks"] if c["name"] == "landmarks_trusted")
    check("moved_markers_unchecked", trusted["passed"] is not True and "set by the caller" in trusted["detail"],
          detail=trusted["detail"])
    from angelo_agent import face_rig_confirm as confirm
    confirm.confirm_markers(blank, bpy.context.scene)   # The person's Markers Look Right (the card calls this entry).
    trusted = next(c for c in record(blank)["checks"] if c["name"] == "landmarks_trusted")
    check("confirmed_markers_trusted", trusted["passed"] is True, detail=trusted["detail"])


try:
    shared_eye_mesh()
    checks_read_the_keys()
    sculpted_key_kept()
    own_driver_kept()
    hand_animation_survives()
    refused_before_work()
    up_and_trust()
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("FACE_OWNERSHIP failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
