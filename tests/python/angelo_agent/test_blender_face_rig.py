# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions in Blender (doc/angelo/face_expressions.rst): markers, 52 shape keys and capture, as the hand tool
and the agent run them (EXEC_DEFAULT, no viewport).

Run by ``run_native_suites.py --include test_blender_face_rig`` (BACKGROUND). Proves:

* a synthetic head with its eyeballs as objects of their own and teeth inside the mouth: markers near the true
  landmarks, 52 keys on the face and on each eyeball object, the reference key untouched, every check passing, a
  second run replacing Angelo's keys and keeping a key the person made with an ARKit name;
* a recorded take (timecode at 60 rows per second, shapes spelled as a phone app writes them) keyed on the scene's
  24 fps frames, values matching the take, and a face whose keys use other spellings (``eyeBlink_L``) driven too;
* refusals that name their cause (a Mirror modifier, no markers, swapped mouth corners) and leave nothing.

On bundled meshes with folded sockets and mouth interiors, measure closure and jaw motion on the written keys.
Record every development case end to end with its proposed markers, found or guessed landmarks, checks, timings and
Workbench pictures (neutral with markers, jaw open + smile, blink + brows) under ANGELO_QA_DIR/views for review.

No provider, account or network. Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import time
import traceback
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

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
SCENE = bpy.context.scene


def check(name, condition, **observed):
    report["checks"][name] = bool(condition)
    if observed:
        report["observed"][name] = observed


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    global SCENE
    SCENE = bpy.context.scene
    from angelo_agent import face_rig_ui
    for cls in face_rig_ui.CLASSES:   # The checkout's operators, registered here as the add-on registers them.
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)


def mesh_object(name, points, triangles, matrix=None):
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(p) for p in points], [], [tuple(int(i) for i in t) for t in triangles])
    me.update()
    obj = bpy.data.objects.new(name, me)
    SCENE.collection.objects.link(obj)
    if matrix is not None:
        obj.matrix_world = matrix
    return obj


def select(active, others=()):
    for obj in SCENE.objects:
        obj.select_set(False)
    for obj in (active, *others):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = active


def keys(obj):
    return [] if obj.data.shape_keys is None else [k.name for k in obj.data.shape_keys.key_blocks]


def synthetic_head():
    """The face with its eyeballs split off as objects of their own, the face object moved, turned and scaled."""
    pts, tris, truth, parts = heads.head(teeth=True)
    eye_index = np.concatenate([parts["EYE_L"], parts["EYE_R"]])
    keep = np.setdiff1d(np.arange(len(pts)), eye_index)
    remap = -np.ones(len(pts), int)
    remap[keep] = np.arange(len(keep))
    face_tris = tris[np.all(np.isin(tris, keep), axis=1)]
    place = Matrix.Translation((1.0, 2.0, 0.5)) @ Matrix.Rotation(0.4, 4, "Z") @ Matrix.Scale(2.0, 4)
    face = mesh_object("Face", pts[keep], remap[face_tris], place)
    eyes = []
    for tag in ("EYE_L", "EYE_R"):
        index = parts[tag]
        local = -np.ones(len(pts), int)
        local[index] = np.arange(len(index))
        eye_tris = local[tris[np.all(np.isin(tris, index), axis=1)]]
        eyes.append(mesh_object("Eye " + tag[-1], pts[index], eye_tris, place))
    return face, eyes, truth


def synthetic():
    fresh()
    face, eyes, truth = synthetic_head()
    cube = mesh_object("Stray", [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)],
                       [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6),
                        (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)])   # Selected too, but not part of the face.
    select(face, eyes + [cube])
    result = bpy.ops.angelo.face_markers("EXEC_DEFAULT")
    found = fb.read_markers(face, bpy.context.scene)
    spacing = np.linalg.norm(np.subtract(truth["EYE_L"], truth["EYE_R"]))
    errors = {name: round(float(np.linalg.norm(np.subtract(found[name], truth[name])) / spacing), 3)
              for name in ("EYE_L", "EYE_R", "NOSE_TIP", "MOUTH_L", "MOUTH_R", "CHIN")}
    check("markers_placed", result == {"FINISHED"} and len(found) >= len(spec.REQUIRED), errors=errors)
    # A chin is a broad feature: any point of its front will do (the host test's tolerance too).
    check("markers_near_the_features", all(e < (0.3 if n == "CHIN" else 0.2) for n, e in errors.items()), errors=errors)
    base = np.array([v.co[:] for v in face.data.vertices])
    select(face, eyes + [cube])
    start = time.perf_counter()
    result = bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    elapsed = time.perf_counter() - start
    names = keys(face)
    check("fifty_two_keys_on_the_face", result == {"FINISHED"} and set(spec.SHAPES) <= set(names), keys=len(names))
    check("keys_on_each_eyeball", all(set(spec.SHAPES) <= set(keys(e)) for e in eyes))
    check("a_stray_selection_is_left_alone", cube.data.shape_keys is None)
    reference = np.array([d.co[:] for d in face.data.shape_keys.reference_key.data])
    check("reference_key_untouched", np.allclose(reference, base, atol=1e-6))
    record = json.loads(face.data.shape_keys[fb_checks()])
    check("checks_pass", all(c["passed"] for c in record["checks"]), checks=record["checks"], notes=record["notes"])
    ball = eyes[0].data.shape_keys.key_blocks
    moved = np.abs(np.array([d.co[:] for d in ball["eyeLookUpLeft"].data]) -
                   np.array([d.co[:] for d in ball["Basis"].data])).max()
    still = np.abs(np.array([d.co[:] for d in ball["eyeLookUpRight"].data]) -
                   np.array([d.co[:] for d in ball["Basis"].data])).max()
    check("eyeball_objects_turn_with_their_own_side", moved > 1e-4 and still < 1e-7, moved=moved, still=still)
    report["observed"]["generate_ms"] = {"vertices": len(face.data.vertices) + sum(len(e.data.vertices) for e in eyes),
                                         "ms": round(elapsed * 1000, 1)}
    # A key the person made with an ARKit name is kept; Angelo's own are replaced on a second run.
    mine = face.data.shape_keys.key_blocks["jawOpen"]
    face.data.shape_keys["angelo_face_expressions"] = [n for n in face.data.shape_keys["angelo_face_expressions"]
                                                       if n != "jawOpen"]
    mine.data[0].co = Vector((9.0, 9.0, 9.0))
    select(face, eyes)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    check("a_persons_key_is_kept", tuple(face.data.shape_keys.key_blocks["jawOpen"].data[0].co) == (9.0, 9.0, 9.0))
    check("no_duplicate_keys", len(keys(face)) == len(set(keys(face))) == 53, count=len(keys(face)))
    return face, eyes


def fb_checks():
    from angelo_agent import face_rig_ops
    return face_rig_ops.CHECKS


def capture(face, routed=None):
    rows = ["Timecode,BlendShapeCount,EyeBlinkLeft,JawOpen,MouthSmileRight,HeadYaw"]
    rate = 60
    for i in range(2 * rate + 1):
        seconds, frame = divmod(i, rate)
        t = i / rate
        rows.append("10:20:%02d:%02d.000,52,%.4f,%.4f,%.4f,0.1" % (seconds, frame, 0.5 + 0.5 * math.sin(2 * math.pi * t),
                                                                  t / 2.0, 1.0 if t > 1.0 else 0.0))
    path = OUT / "take.csv"
    path.write_text("\n".join(rows) + "\n")
    SCENE.render.fps, SCENE.render.fps_base = 24, 1.0
    SCENE.frame_end = 10
    select(face)
    result = bpy.ops.angelo.face_capture("EXEC_DEFAULT", filepath=str(path), start_frame=1, smoothing=0.0)
    if routed is not None:   # A face with a board: the take keys the board's capture values.
        from bpy_extras import anim_utils
        bag = anim_utils.action_get_channelbag_for_slot(routed.animation_data.action, routed.animation_data.action_slot)
        paths = {c.data_path for c in bag.fcurves}
        check("take_keys_the_board", result == {"FINISHED"} and paths == {'["eyeBlinkLeft"]', '["jawOpen"]',
                                                                          '["mouthSmileRight"]'}, paths=sorted(paths))
        SCENE.frame_set(1)
        rest = evaluated_points(face)
        SCENE.frame_set(25)   # One second in: the take's jawOpen is 0.5 and its blink is back where it started.
        blocks = face.data.shape_keys.key_blocks
        jaw = np.array([d.co[:] for d in blocks["jawOpen"].data]) - np.array([d.co[:] for d in blocks["Basis"].data])
        blink = np.array([d.co[:] for d in blocks["eyeBlinkLeft"].data]) - np.array([d.co[:] for d in blocks["Basis"].data])
        t = 24 / 24.0
        want = rest + (t / 2.0) * jaw + (0.5 + 0.5 * math.sin(2 * math.pi * t) - 0.5) * blink
        check("board_plays_the_take", np.allclose(evaluated_points(face), want, atol=2e-4),
              error=float(np.abs(evaluated_points(face) - want).max()))
        return
    bag = face.data.shape_keys.animation_data.action
    from bpy_extras import anim_utils
    channel = anim_utils.action_get_channelbag_for_slot(bag, face.data.shape_keys.animation_data.action_slot)
    paths = {c.data_path for c in channel.fcurves}
    check("take_keyed", result == {"FINISHED"} and 'key_blocks["jawOpen"].value' in paths and len(paths) == 3,
          paths=sorted(paths))
    curve = channel.fcurves.find('key_blocks["jawOpen"].value')
    samples = [(f, curve.evaluate(f)) for f in (1, 13, 25, 49)]
    check("values_follow_the_take", all(abs(v - (f - 1) / 24 / 2.0) < 0.01 for f, v in samples), samples=samples)
    check("scene_long_enough", SCENE.frame_end >= 49, frame_end=SCENE.frame_end)
    # Another face whose keys use another spelling is driven by the same take.
    other = mesh_object("Other", [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    other.shape_key_add(name="Basis")
    other.shape_key_add(name="eyeBlink_L")
    other.shape_key_add(name="jaw_open")
    select(other)
    bpy.ops.angelo.face_capture("EXEC_DEFAULT", filepath=str(path), start_frame=1, smoothing=0.0)
    names = {c.data_path for c in anim_utils.action_get_channelbag_for_slot(
        other.data.shape_keys.animation_data.action, other.data.shape_keys.animation_data.action_slot).fcurves}
    check("other_spellings_retargeted", names == {'key_blocks["eyeBlink_L"].value', 'key_blocks["jaw_open"].value'},
          names=sorted(names))


def evaluated_points(obj):
    graph = bpy.context.evaluated_depsgraph_get()
    graph.update()
    me = obj.evaluated_get(graph).to_mesh()
    points = np.array([v.co[:] for v in me.vertices])
    obj.evaluated_get(graph).to_mesh_clear()
    return points


def controls():
    """The control board drives the keys; a take then keys the board's capture values, adding to the controls."""
    from angelo_agent import face_rig_controls as fc
    fresh()
    face, eyes, _ = synthetic_head()
    select(face, eyes)
    bpy.ops.angelo.face_markers("EXEC_DEFAULT")
    select(face, eyes)
    bpy.ops.angelo.face_expressions("EXEC_DEFAULT")
    select(face, eyes)
    result = bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    arm = face.data.shape_keys.get(fc.LINK)
    drivers = len(face.data.shape_keys.animation_data.drivers) if face.data.shape_keys.animation_data else 0
    check("board_made", result == {"FINISHED"} and arm is not None and drivers == 52, drivers=drivers)
    blocks = face.data.shape_keys.key_blocks
    base = np.array([d.co[:] for d in blocks["Basis"].data])
    smile = np.array([d.co[:] for d in blocks["mouthSmileLeft"].data]) - base
    rest = evaluated_points(face)
    arm.pose.bones["Corner.L"].location = (0.0, fc.RANGE, 0.0)
    moved = evaluated_points(face)
    graph = bpy.context.evaluated_depsgraph_get()
    driven_key = face.evaluated_get(graph).data.shape_keys
    report["observed"]["corner_values"] = {
        "smile": driven_key.key_blocks["mouthSmileLeft"].value if driven_key else None,
        "bone_matrix_y": list(arm.pose.bones["Corner.L"].matrix.col[1][:3]),
        "driver": face.data.shape_keys.animation_data.drivers.find('key_blocks["mouthSmileLeft"].value').driver.expression}
    check("corner_control_smiles", np.allclose(moved - rest, smile, atol=1e-5),
          error=float(np.abs(moved - rest - smile).max()))
    arm.pose.bones["Corner.L"].location = (0.0, 5.0 * fc.RANGE, 0.0)   # Past its limit: the key stays at 1.
    check("controls_clamp", np.allclose(evaluated_points(face) - rest, smile, atol=1e-5))
    arm.pose.bones["Corner.L"].location = (0.0, 0.0, 0.0)
    ball = eyes[0]
    look = np.array([d.co[:] for d in ball.data.shape_keys.key_blocks["eyeLookOutLeft"].data]) - \
        np.array([d.co[:] for d in ball.data.shape_keys.key_blocks["Basis"].data])
    ball_rest = evaluated_points(ball)
    arm.pose.bones["Look"].location = (fc.RANGE, 0.0, 0.0)   # Both eyes toward the character's left.
    check("look_moves_the_eyeball_objects", np.allclose(evaluated_points(ball) - ball_rest, look, atol=1e-5))
    arm.pose.bones["Look"].location = (0.0, 0.0, 0.0)
    capture(face, routed=arm)


def refused(operator, **properties):
    """The operator's refusal message (Blender raises its ERROR report as RuntimeError when Python calls it), or None."""
    try:
        operator("EXEC_DEFAULT", **properties)
    except RuntimeError as error:
        return str(error)
    return None


def refusals():
    fresh()
    face, eyes, truth = synthetic_head()
    select(face)
    message = refused(bpy.ops.angelo.face_expressions)
    check("no_markers_refused", message and "markers" in message and face.data.shape_keys is None, message=message)
    swapped = dict(truth, MOUTH_L=truth["MOUTH_R"], MOUTH_R=truth["MOUTH_L"])
    message = refused(bpy.ops.angelo.face_expressions, landmarks=json.dumps(swapped))
    # The person reads the landmark by its name (v5 break-it review, N5); the agent's English record keeps the ID.
    check("swapped_corners_refused", message and "Left mouth corner" in message and face.data.shape_keys is None,
          message=message)
    face.modifiers.new("Mirror", "MIRROR")
    message = refused(bpy.ops.angelo.face_markers)
    check("mirror_modifier_refused", message and "Mirror" in message and not fb.markers(face, bpy.context.scene), message=message)


# -- development cases: the bundled Human Base Meshes ---------------------------------------------------------
def base_meshes():
    folder = Path(bpy.utils.resource_path("LOCAL")) / "scripts/addons_core/angelo_agent/human_base_meshes"
    names = sorted(p.name for p in folder.glob("*.blend") if p.name.startswith(("head_", "body_")))
    return [(name, folder / name) for name in names]


def load(path):
    fresh()
    with bpy.data.libraries.load(str(path), link=False) as (source, target):
        target.objects = list(source.objects)
    meshes = []
    for obj in target.objects:
        if obj is not None:
            SCENE.collection.objects.link(obj)
            if obj.type == "MESH":
                meshes.append(obj)
    return meshes


def folded_motion(face, others):
    """Measure the actual key blocks on opposite rims, including heads with no separate eyeball objects."""
    from angelo_agent import face_rig_parts, face_rig_regions
    marks = fb.read_markers(face, bpy.context.scene)
    mesh = fb.Gathered(face, others)
    parts, radius, lids, _ = face_rig_parts.classify(mesh.points, mesh.triangles, marks, mesh.same)
    if "LIP_SURFACES" not in parts or not all((lids or {}).get(t, {}).get("socket") for t in "LR"):
        return None
    f = face_rig_regions.Face(mesh.points, marks, parts, radius, lids)
    n = len(face.data.vertices)

    def coords(name):
        points = np.array([v.co[:] for v in face.data.shape_keys.key_blocks[name].data])
        return f.frame.to_local(points)

    ratios = []
    for sign, tag, side in ((1, "L", "Left"), (-1, "R", "Right")):
        q = f.p[:n] - f.eye(sign)
        after = coords("eyeBlink" + side) - f.eye(sign)
        theta = np.arctan2(q[:, 1], q[:, 2])
        r = f.radius(sign)
        dist = np.linalg.norm(q, axis=1) / r
        centre = (abs(q[:, 0]) < 0.36 * r) & (dist > 0.6) & (dist < 1.65) & (f.role[:n] == 0)
        edges = [np.interp(0., *lids[tag][key]) for key in ("lower", "upper")]
        pair = [np.argmin(np.where(centre, abs(theta - y) + 0.1 * abs(q[:, 0]) / r, np.inf)) for y in edges]
        gap = np.ptp(theta[pair])
        ratios.append(float(np.ptp(np.arctan2(after[pair, 1], after[pair, 2])) / gap) if gap > 0.1 else 1.)
    labels = parts["LIP_SURFACES"][0][:n]
    q = f.p[:n] - f.mouth
    middle = (abs(q[:, 0]) < 0.15) & (abs(q[:, 1]) < 0.16) & (q[:, 2] > -0.05)
    jaw = np.linalg.norm(coords("jawOpen") - f.p[:n], axis=1)
    return {"blink_gap_ratio": ratios, "upper": float(jaw[middle & (labels == 1)].mean()),
            "lower": float(jaw[middle & (labels == -1)].mean())}


def development_meshes():
    seen = {}
    views = OUT / "views"
    views.mkdir(exist_ok=True)
    for name, path in base_meshes():
        entry = {}
        seen[name] = entry
        try:
            meshes = load(path)
            if not meshes:
                entry["error"] = "no mesh"
                continue
            # The face is the top-most mesh (a head, or the body it is part of), not the largest: a primitive body's
            # largest piece is its chest. Ties go to the one with more points.
            face = max(meshes, key=lambda o: (round(max((o.matrix_world @ Vector(c)).z for c in o.bound_box), 3),
                                              len(o.data.vertices)))
            box = [face.matrix_world @ Vector(c) for c in face.bound_box]
            lo, hi = Vector([min(v[i] for v in box) for i in range(3)]), Vector([max(v[i] for v in box) for i in range(3)])
            others = [o for o in meshes if o is not face and
                      all(lo[i] - 1e-3 <= (o.matrix_world.translation[i] if not o.data.vertices else
                                          (o.matrix_world @ o.data.vertices[0].co)[i]) <= hi[i] + 1e-3 for i in range(3))]
            for mod in face.modifiers:
                if mod.type == "MIRROR":
                    entry["mirror_applied"] = True
                    select(face)
                    bpy.ops.object.modifier_apply(modifier=mod.name)
            entry["vertices"] = len(face.data.vertices)
            entry["parts"] = [o.name for o in others]
            select(face, others)
            start = time.perf_counter()
            result = bpy.ops.angelo.face_markers("EXEC_DEFAULT")
            entry["markers_ms"] = round((time.perf_counter() - start) * 1000, 1)
            entry["markers"] = sorted(result)
            if result != {"FINISHED"}:
                continue
            entry["status"] = {e[fb.TAG]: e[fb.STATUS] for e in fb.markers(face, bpy.context.scene).values()}
            entry["proposal_notes"] = json.loads(face.get(fb.STATUS, "{}")).get("notes", [])
            select(face, others)
            start = time.perf_counter()
            message = refused(bpy.ops.angelo.face_expressions)
            entry["expressions_ms"] = round((time.perf_counter() - start) * 1000, 1)
            if message is not None:
                entry["expressions"] = message
                entry["pictures"] = pictures(face, views / Path(name).stem, keys=False)
                continue
            record = json.loads(face.data.shape_keys[fb_checks()])
            entry["checks"] = {c["name"]: c["passed"] for c in record["checks"]}
            entry["failed_details"] = [c["detail"] for c in record["checks"] if not c["passed"]]
            entry["notes"] = record["notes"]
            entry["folded_motion"] = folded_motion(face, others)
            entry["pictures"] = pictures(face, views / Path(name).stem)
        except Exception:
            entry["error"] = traceback.format_exc()[-1500:]
    report["observed"]["development"] = seen
    folded = [e["folded_motion"] for e in seen.values() if e.get("folded_motion")]
    check("folded_sockets_close", len(folded) >= 2 and all(max(m["blink_gap_ratio"]) < 0.25 for m in folded),
          measured=len(folded))
    check("folded_lips_part", bool(folded) and all(m["upper"] < 0.05 and m["lower"] > 0.15 for m in folded))
    check("development_ran", bool(seen) and all("error" not in e for e in seen.values()), count=len(seen))


def pictures(face, stem, keys=True):
    """Workbench pictures of the face from the front: neutral with markers, jaw open + smile, blink + brows up."""
    marks = fb.read_markers(face, bpy.context.scene)
    eye_mid = face.matrix_world @ Vector(np.mean([marks["EYE_L"], marks["EYE_R"]], axis=0))
    chin = face.matrix_world @ Vector(marks["CHIN"])
    nose = face.matrix_world @ Vector(marks["NOSE_TIP"])
    centre = (eye_mid + chin) / 2.0
    size = (eye_mid - chin).length * 2.6
    looks = json.loads(face.get(fb.STATUS, "{}")).get("forward")   # The way the proposal says the face looks.
    forward = (face.matrix_world.to_3x3() @ Vector(looks)).normalized() if looks else (nose - eye_mid).normalized()
    cam_data = bpy.data.cameras.new("Face Camera")
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = size
    camera = bpy.data.objects.new("Face Camera", cam_data)
    SCENE.collection.objects.link(camera)
    camera.location = centre + forward * size * 3.0
    camera.rotation_euler = (-forward).to_track_quat("-Z", "Y").to_euler()
    SCENE.camera = camera
    SCENE.render.engine = "BLENDER_WORKBENCH"
    SCENE.render.resolution_x = SCENE.render.resolution_y = 512
    SCENE.display.shading.light = "STUDIO"
    SCENE.display.shading.color_type = "OBJECT"
    dots = []
    for name, point in marks.items():   # Pictured markers: small balls, red where placed by proportion.
        me = bpy.data.meshes.new("Dot")
        bm_points, bm_tris = heads._sphere(np.zeros(3), 0.03 * size, 4, 8)
        me.from_pydata([tuple(p) for p in bm_points], [], [tuple(int(i) for i in t) for t in bm_tris])
        dot = bpy.data.objects.new("Dot " + name, me)
        SCENE.collection.objects.link(dot)
        dot.location = face.matrix_world @ Vector(point)
        guessed = fb.markers(face, bpy.context.scene)[name].get(fb.STATUS) == "GUESSED"
        dot.color = (1.0, 0.15, 0.1, 1.0) if guessed else (0.1, 0.8, 0.3, 1.0)
        dots.append(dot)
    face.color = (0.8, 0.8, 0.8, 1.0)
    blocks = face.data.shape_keys.key_blocks if keys else ()
    written = []
    for label, values in (("world_front", {}), ("neutral", {}), ("jaw_smile", {"jawOpen": 0.6, "mouthSmileLeft": 1.0, "mouthSmileRight": 1.0}),
                          ("blink_brows", {"eyeBlinkLeft": 1.0, "eyeBlinkRight": 1.0, "browInnerUp": 1.0}),
                          ("pucker_sneer", {"mouthPucker": 1.0, "noseSneerLeft": 1.0, "cheekSquintLeft": 1.0})):
        if values and not keys:
            break
        if label == "world_front":   # A reference: the scene's own front view (-Y), whatever the proposal found.
            camera.location = centre + Vector((0.0, -1.0, 0.0)) * size * 3.0
            camera.rotation_euler = Vector((0.0, 1.0, 0.0)).to_track_quat("-Z", "Y").to_euler()
        else:
            camera.location = centre + forward * size * 3.0
            camera.rotation_euler = (-forward).to_track_quat("-Z", "Y").to_euler()
        for block in blocks:
            block.value = values.get(block.name, 0.0)
        for dot in dots:
            dot.hide_render = label not in ("neutral", "world_front")
        SCENE.render.filepath = str(stem) + "_" + label + ".png"
        bpy.ops.render.render(write_still=True)
        written.append(Path(SCENE.render.filepath).name)
    for block in blocks:
        block.value = 0.0
    return written


try:
    face, eyes = synthetic()
    capture(face)
    controls()
    refusals()
    development_meshes()
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("FACE_RIG failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
