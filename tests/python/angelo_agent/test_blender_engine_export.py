# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The engine export in Blender (doc/angelo/engine_export.rst), on a rig built here (the FBX importer and exporter
fixes it builds on are test_blender_fbx_fixes'):

* each engine's export (Unity, Unreal, Godot; FBX and glTF) of a skinned, animated rig with shape keys and two clips:
  its preset, a clean read-back with no local path in the file, no leaf bone, both clips, the shape keys; a
  read-back that catches a lost shape key, a cut clip and a turned object; nothing of the read-back left in the
  scene;
* one clip of several objects (one action, a slot per object) is one take with all of them, and another object's
  own action never lands on the others;
* the host route of ``angelo_engine_export`` publishes into a workspace under a free name, never over a file.

Background, local only; writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import io
import json
import math
import tempfile
import traceback
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import bpy
from mathutils import Vector

import file_times  # A stamp put back exactly, or an error (file_times.py).

try:
    from angelo_agent import engine_export
except ImportError:   # A stock Blender run from the checkout.
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
    from angelo_agent import engine_export

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-engine-export-qa"))
OUT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="angelo-engine-export-"))
checks, details = {}, {}


def case(function):
    try:
        checks[function.__name__] = bool(function())
    except Exception:   # noqa: BLE001 - a crashed case is a failed case, with its traceback in the report.
        checks[function.__name__] = False
        details[function.__name__] = traceback.format_exc()[-1500:]
    return function


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    import addon_utils
    addon_utils.enable("io_scene_fbx", default_set=False, persistent=False)


def character():
    """A small skinned character: hips with a spine chain and two legs, a hand with a fingertip whose clip moves it
    away from its parent, a prop parented to the hand bone, two clips, two shape keys."""
    scene = bpy.context.scene
    data = bpy.data.armatures.new("Armature")
    rig = bpy.data.objects.new("Armature", data)
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    bones = (("Hips", None, (0, 0, 1.0), (0, 0, 1.1)), ("Spine", "Hips", (0, 0, 1.1), (0, 0, 1.4)),
             ("Chest", "Spine", (0, 0, 1.4), (0, 0, 1.6)), ("Arm", "Chest", (0, 0, 1.6), (0.4, 0, 1.6)),
             ("Hand", "Arm", (0.4, 0, 1.6), (0.5, 0, 1.6)), ("Finger", "Hand", (0.5, 0, 1.6), (0.56, 0, 1.6)),
             ("Leg.L", "Hips", (0.1, 0, 1.0), (0.1, 0, 0.5)), ("Foot.L", "Leg.L", (0.1, 0, 0.5), (0.1, -0.15, 0.05)),
             ("Leg.R", "Hips", (-0.1, 0, 1.0), (-0.1, 0, 0.5)))
    made = {}
    for name, parent, head, tail in bones:
        edit = data.edit_bones.new(name)
        edit.head, edit.tail = head, tail
        if parent:
            edit.parent = made[parent]
            edit.use_connect = (Vector(made[parent].tail) - Vector(head)).length < 1e-6 and name != "Finger"
        made[name] = edit
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh = bpy.data.meshes.new("Body")
    verts, faces = [], []
    for ring in range(9):   # A column from the feet to the chest, then an arm out to the hand.
        z = 0.05 + ring * 0.2
        base = len(verts)
        verts += [(0.15 * math.cos(a), 0.15 * math.sin(a), z) for a in (0, 1.57, 3.14, 4.71)]
        if ring:
            faces += [(base - 4 + i, base - 4 + (i + 1) % 4, base + (i + 1) % 4, base + i) for i in range(4)]
    body = bpy.data.objects.new("Body", mesh)
    mesh.from_pydata(verts, [], faces)
    scene.collection.objects.link(body)
    body.parent = rig
    body.modifiers.new("Armature", "ARMATURE").object = rig
    for name in ("Hips", "Spine", "Chest", "Leg.L", "Leg.R"):
        body.vertex_groups.new(name=name)
    for index, vertex in enumerate(mesh.vertices):
        z = vertex.co.z
        group = "Leg.L" if z < 1.0 and vertex.co.x >= 0 else "Leg.R" if z < 1.0 else "Spine" if z < 1.4 else "Chest"
        body.vertex_groups[group].add([index], 1.0, "REPLACE")
    body.shape_key_add(name="Basis")
    for name, offset in (("Breathe", 0.05), ("Squash", -0.1)):
        key = body.shape_key_add(name=name)
        for point in key.data:
            point.co.z += offset
    prop = bpy.data.objects.new("Sword", bpy.data.meshes.new("Sword"))
    prop.data.from_pydata([(0, 0, 0), (0.05, 0, 0), (0, 0.6, 0)], [], [(0, 1, 2)])
    scene.collection.objects.link(prop)
    prop.parent, prop.parent_type, prop.parent_bone = rig, "BONE", "Hand"
    rig.animation_data_create()
    for clip, swing in (("Walk", 0.6), ("Wave", 1.2)):
        action = bpy.data.actions.new(clip)
        rig.animation_data.action = action
        for frame, sign in ((1, 0), (11, -1), (21, 0)):
            for bone in ("Arm", "Leg.L", "Spine"):
                pose = rig.pose.bones[bone]
                pose.rotation_mode = "XYZ"
                pose.rotation_euler = (swing * sign * 0.5, 0, swing * sign * 0.3)
                pose.keyframe_insert("rotation_euler", frame=frame)
            finger = rig.pose.bones["Finger"]
            finger.location = (0, 0.02 * sign, 0.01)   # The fingertip moves: a translated, unconnected bone.
            finger.keyframe_insert("location", frame=frame)
        action.use_fake_user = True
    rig.animation_data.action = bpy.data.actions["Walk"]
    scene.frame_start, scene.frame_end = 1, 21
    scene.frame_set(1)
    return rig, body, prop


@case
def every_engine_export_reads_back_clean():
    results = {}
    for target, fmt in (("UNITY", "FBX"), ("UNREAL", "FBX"), ("GODOT", "FBX"), ("GODOT", "GLB"), ("UNITY", "GLB")):
        fresh()
        character()
        before = sorted(obj.name for obj in bpy.data.objects)
        path = WORK / ("hero-%s.%s" % (target.lower(), fmt.lower()))
        report = engine_export.export(None, str(path), {"target": target, "format": fmt})
        data = path.read_bytes()
        left = sorted(obj.name for obj in bpy.data.objects) != before
        readback = sorted({f["code"] for f in report["readback"]["findings"] if f["severity"] != "info"})
        results["%s/%s" % (target, fmt)] = {"verdict": report["verdict"], "readback": readback,
                                            "verified": report["verified"],
                                            "preflight": sorted({f["code"] for f in report["preflight"]["findings"]}),
                                            "clips": len(report["readback"]["clips"]), "left": left,
                                            "local_path": str(WORK).encode() in data}
    details["exports"] = results
    return all(r["verified"] is True and not r["readback"] and not r["left"] and not r["local_path"] and r["clips"] == 2
               for r in results.values())


def engine_export_curves(action):
    """Every F-curve of ``action`` (Blender 5 layered actions)."""
    from angelo_agent.engine_facts import action_curves
    return list(action_curves(action))


@case
def readback_catches_what_an_export_loses():
    fresh()
    rig, body, prop = character()
    crate = bpy.data.objects.new("Crate", bpy.data.meshes.new("Crate"))   # A static object: its turn is a finding.
    crate.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)], [], [(0, 1, 2), (0, 1, 3), (0, 2, 3)])
    bpy.context.scene.collection.objects.link(crate)
    crate.location = (2, 0, 0)
    missing = engine_export.readback(None, str(WORK / "missing.fbx"), "FBX", "UNITY", [rig, body, prop, crate],
                                     bpy.context.scene)
    original = WORK / "original.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(original))
    # A file that lost things: written from a changed copy of the scene, compared with the scene itself.
    bpy.data.objects["Body"].shape_key_clear()
    walk = bpy.data.actions["Walk"]
    for curve in engine_export_curves(walk):
        for point in [p for p in curve.keyframe_points if p.co.x > 11][::-1]:
            curve.keyframe_points.remove(point)
    bpy.data.objects["Crate"].rotation_euler.z += 0.5
    path = WORK / "lossy.fbx"
    engine_export._write(None, str(path), "FBX", engine_export.preset("UNITY", "FBX"), False)
    bpy.ops.wm.open_mainfile(filepath=str(original))
    objects = [bpy.data.objects[name] for name in ("Armature", "Body", "Sword", "Crate")]
    found = {f["code"] for f in engine_export.readback(None, str(path), "FBX", "UNITY", objects,
                                                         bpy.context.scene)["findings"]}
    failed = {f["code"] for f in missing["findings"]}
    details["lossy"] = {"missing": sorted(failed), "lossy": sorted(found)}
    return "reimport_failed" in failed and {"reimport_shape_keys", "reimport_clip_length", "reimport_rotation"} <= found


@case
def one_clip_of_several_objects_stays_one_take():
    """One action animating two objects (a slot each) is one take with both; another object's own action is its own
    take, never written onto the others."""
    fresh()
    scene = bpy.context.scene
    made = {}
    for name, x in (("Door", 0.0), ("Lever", 2.0), ("Lamp", 4.0)):
        obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
        obj.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        scene.collection.objects.link(obj)
        obj.location.x = x
        made[name] = obj
    opening = bpy.data.actions.new("Open")
    for name in ("Door", "Lever"):
        obj = made[name]
        obj.animation_data_create().action = opening
        for frame, angle in ((1, 0.0), (20, 1.2)):
            obj.rotation_euler.z = angle
            obj.keyframe_insert("rotation_euler", frame=frame)
    blink = bpy.data.actions.new("Blink")
    lamp = made["Lamp"]
    lamp.animation_data_create().action = blink
    for frame, z in ((1, 0.0), (10, 0.5)):
        lamp.location.z = z
        lamp.keyframe_insert("location", frame=frame)
    path = WORK / "door.fbx"
    import time
    started = time.perf_counter()
    report = engine_export.export(None, str(path), {"target": "UNREAL", "format": "FBX"})
    takes = {clip["name"] for clip in report["readback"]["clips"]}
    details["takes"] = {"takes": sorted(takes), "verdict": report["verdict"],
                        "readback": sorted({f["code"] for f in report["readback"]["findings"]}),
                        "seconds": round(time.perf_counter() - started, 2)}
    return takes == {"Open", "Lamp|Blink"} and report["readback"]["findings"] == []


@case
def host_route_publishes_under_a_free_name():
    from angelo_agent import engine_check_host
    from angelo_agent.files import FileWorkspace
    fresh()
    character()
    root = WORK / "workspace"
    (root / "engine").mkdir(parents=True)
    (root / "engine" / "unity.fbx").write_bytes(b"theirs")
    controller = type("Controller", (), {"files": FileWorkspace(root)})()
    result = engine_check_host.execute(controller, None, "angelo_engine_export",
                                       {"target": "UNITY", "format": "FBX", "selection_only": False,
                                        "output": "engine/unity.fbx"})
    details["host"] = {"output": result.get("output"), "verdict": result.get("verdict")}
    return ((root / "engine" / "unity.fbx").read_bytes() == b"theirs" and result["output"] != "engine/unity.fbx"
            and result["published"] and result["verified"] is True
            and (root / result["output"]).is_file() and str(root) not in json.dumps(result))


def scene_state():
    scene, layer = bpy.context.scene, bpy.context.view_layer
    return (bpy.context.mode, scene.frame_current, scene.frame_subframe, layer.objects.active,
            frozenset(obj.name for obj in layer.objects if obj.select_get()), scene.frame_start, scene.frame_end,
            scene.render.fps, scene.render.fps_base)


def direct_export(path, target, fmt, reports):
    import qa_operator
    from angelo_agent.engine_export_ui import ANGELO_OT_engine_export
    operator = qa_operator.stand_in(ANGELO_OT_engine_export, filepath=str(path), target=target, file_format=fmt,
                                   selection_only=False, report=lambda _level, text: reports.append(text))
    return operator.execute(SimpleNamespace(window=None))


@case
def file_browser_preserves_edit_and_pose_modes_on_success_and_failure():
    outputs = []
    for mode, target, fmt, header in (("EDIT", "UNITY", "FBX", b"Kaydara FBX Binary"),
                                     ("POSE", "GODOT", "GLB", b"glTF")):
        fresh()
        rig, body, prop = character()
        scene, layer = bpy.context.scene, bpy.context.view_layer
        active = body if mode == "EDIT" else rig
        layer.objects.active = active
        active.select_set(True)
        prop.select_set(True)
        bpy.ops.object.mode_set(mode=mode)
        scene.frame_set(7, subframe=0.375)
        before = scene_state()
        path = WORK / ("browser-%s.%s" % (mode.lower(), fmt.lower()))
        picked = None
        if fmt == "GLB":
            path.write_bytes(b"previous export")
            picked = path.stat()
        if "FINISHED" not in direct_export(path, target, fmt, outputs) or scene_state() != before:
            return False
        if picked is not None and not os.path.samestat(picked, path.stat()):
            return False
        original = path.read_bytes()
        if not original.startswith(header) or list(WORK.glob(".angelo-engine-*")):
            return False

        def failed_write(window, staged, fmt, options, selection_only):
            Path(staged).write_bytes(b"incomplete")
            scene.frame_set(18, subframe=0.125)
            layer.objects.active = None
            active.select_set(False)
            raise OSError(5, "Output write failed", staged)

        with mock.patch.object(engine_export, "_write", side_effect=failed_write):
            if "CANCELLED" not in direct_export(path, target, fmt, outputs):
                return False
        if scene_state() != before or path.read_bytes() != original or list(WORK.glob(".angelo-engine-*")):
            return False
    return not any(str(WORK) in text for text in outputs)


@case
def readback_restores_state_after_import_failure_and_mode_refusal():
    from angelo_agent import engine_check_host, engine_reimport
    fresh()
    rig, body, prop = character()
    scene, layer = bpy.context.scene, bpy.context.view_layer
    path = WORK / "check-edited.fbx"
    engine_export._write(None, str(path), "FBX", engine_export.preset("UNITY", "FBX"), False)
    rig.select_set(True)
    layer.objects.active = rig
    scene.frame_set(8, subframe=0.625)
    bpy.ops.object.mode_set(mode="POSE")
    before = scene_state()
    skipped = engine_export.readback(None, str(path), "FBX", "UNITY", [rig, body, prop], scene)
    refused = engine_check_host.execute(None, None, "angelo_engine_export",
                                        {"target": "UNITY", "format": "FBX", "output": "rig.fbx"})
    if skipped["verified"] != "skipped" or refused["published"] or scene_state() != before:
        return False
    bpy.ops.object.mode_set(mode="OBJECT")
    layer.objects.active = body
    body.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    before = scene_state()

    def bad_import(path, fmt, importer):
        scene.frame_set(18, subframe=0.25)
        scene.render.fps = 60
        scene.frame_end += 40
        layer.objects.active = prop
        prop.select_set(True)
        raise OSError(5, "Import failed", path)

    with mock.patch.object(engine_reimport, "_import", side_effect=bad_import):
        result = engine_export.readback(None, str(path), "FBX", "UNITY", [rig, body, prop], scene)
    return result["verified"] is False and scene_state() == before and str(WORK) not in json.dumps(result)


def triangle(name):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0.1, 0.7, 0)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def textured_object():
    obj = triangle("Panel")
    uv = obj.data.uv_layers.new(name="UVMap")
    for item, position in zip(uv.uv, ((0, 0), (1, 0), (0, 1))):
        item.vector = position
    material = bpy.data.materials.new("Colour")
    material.use_nodes = True
    tree = material.node_tree
    shader = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    image_file = WORK / "panel-colour.png"
    pixels = bpy.data.images.new("Pixels", 2, 2)
    pixels.filepath_raw = str(image_file)
    pixels.file_format = "PNG"
    pixels.save()
    bpy.data.images.remove(pixels)
    image = bpy.data.images.load(str(image_file))
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    obj.data.materials.append(material)
    return obj, image, image_file


@case
def godot_readback_preserves_an_existing_images_state():
    fresh()
    obj, image, _file = textured_object()
    image.colorspace_settings.name = "Non-Color"
    image.pack()
    original = (image.colorspace_settings.name, image.filepath, bytes(image.packed_file.data))
    path = WORK / "texture-references.fbx"
    options = dict(engine_export.preset("GODOT", "FBX"), path_mode="ABSOLUTE")
    engine_export._write(None, str(path), "FBX", options, False)
    report = engine_export.readback(None, str(path), "FBX", "GODOT", [obj], bpy.context.scene)
    return report["verified"] is True and (
        image.colorspace_settings.name, image.filepath, bytes(image.packed_file.data)) == original


@case
def packed_texture_requires_actual_file_payload():
    fresh()
    obj, image, file = textured_object()
    image.pack()
    file.unlink()
    results = {}
    for target, fmt in (("UNITY", "FBX"), ("GODOT", "FBX"), ("GODOT", "GLB")):
        path = WORK / ("%s-panel.%s" % (target.lower(), fmt.lower()))
        report = engine_export.export(None, str(path), {"target": target, "format": fmt})
        results[target, fmt] = report["verified"], {item["code"] for item in report["readback"]["findings"]}
    details["media"] = {"/".join(key): (status, sorted(codes)) for key, (status, codes) in results.items()}
    return all(status is True and ("reimport_media_missing" in codes) == (fmt == "FBX")
               for (_target, fmt), (status, codes) in results.items())


@case
def fbx_and_gltf_find_lost_take_names_and_in_place_motion():
    situations = {}
    for target, fmt in (("UNREAL", "FBX"), ("GODOT", "GLB")):
        fresh()
        scene = bpy.context.scene
        if fmt == "FBX":
            arm = bpy.data.armatures.new("Turntable")
            obj = bpy.data.objects.new("Turntable", arm)
            scene.collection.objects.link(obj)
            bpy.context.view_layer.objects.active = obj
            obj.select_set(True)
            bpy.ops.object.mode_set(mode="EDIT")
            hinge = arm.edit_bones.new("Spindle")
            hinge.head, hinge.tail = (0, 0, 0), (0, 0, 1)
            bpy.ops.object.mode_set(mode="OBJECT")
            animated, prop = obj.pose.bones["Spindle"], "rotation_euler"
            animated.rotation_mode = "XYZ"
        else:
            obj = bpy.data.objects.new("Counterweight", None)
            scene.collection.objects.link(obj)
            animated, prop = obj, "scale"
        action = bpy.data.actions.new("Engage")
        obj.animation_data_create().action = action
        scene.frame_end = 30
        for frame, value in ((2, 0.0), (12, 1.1), (22, 0.25)):
            setattr(animated, prop, (0, value, 0) if fmt == "FBX" else (1, 1 + value, 1))
            animated.keyframe_insert(prop, index=1, frame=frame)

        renamed = WORK / ("renamed." + fmt.lower())
        action.name = "Release"
        engine_export._write(None, str(renamed), fmt, engine_export.preset(target, fmt), False)
        action.name = "Engage"
        lost = engine_export.readback(None, str(renamed), fmt, target, [obj], scene)

        altered = WORK / ("motion." + fmt.lower())
        curves = engine_export_curves(action)
        point = curves[0].keyframe_points[1]
        original = point.co.y
        point.co.y += 0.5
        curves[0].update()
        engine_export._write(None, str(altered), fmt, engine_export.preset(target, fmt), False)
        # Calling an operator invalidates Python's handles on keyframes (a stock export does too): look it up again.
        curves = engine_export_curves(action)
        curves[0].keyframe_points[1].co.y = original
        curves[0].update()
        changed = engine_export.readback(None, str(altered), fmt, target, [obj], scene)
        situations[fmt] = (lost["verified"], changed["verified"],
                           sorted({item["code"] for item in lost["findings"]}),
                           sorted({item["code"] for item in changed["findings"]}))
    details["motions"] = situations
    return all(a is True and b is True and {"reimport_clips", "reimport_animation_lost"} <= set(lost)
               and "reimport_pose" in changed for a, b, lost, changed in situations.values())


@case
def malformed_files_are_unverified_in_both_formats():
    fresh()
    obj = triangle("Marker")
    for target, fmt, data in (("UNITY", "FBX", b"Kaydara FBX Binary  \x00\x1a\x00"),
                              ("GODOT", "GLB", b"glTF\x02\x00")):
        path = WORK / ("incomplete." + fmt.lower())
        path.write_bytes(data)
        result = engine_export.readback(None, str(path), fmt, target, [obj], bpy.context.scene)
        if result["verified"] is not False or {item["code"] for item in result["findings"]} != {"reimport_failed"}:
            return False
    return True


@case
def fbx_action_take_isolates_unrelated_shape_keys_camera_and_nla():
    from io_scene_fbx import export_fbx_bin, parse_fbx
    fresh()
    door, cloth = triangle("Shutter"), triangle("Cloth")
    door.animation_data_create()
    action = bpy.data.actions.new("Open")
    door.animation_data.action = action
    camera_data = bpy.data.cameras.new("CameraData")
    camera = bpy.data.objects.new("Camera", camera_data)
    scene = bpy.context.scene
    scene.collection.objects.link(camera)
    cloth.shape_key_add(name="Basis")
    shape = cloth.shape_key_add(name="Flutter")
    shape.data[0].co.z = 1
    for frame, factor in ((1, 0.0), (8, 0.8), (15, 0.3)):
        door.rotation_euler.z = factor
        door.keyframe_insert("rotation_euler", index=2, frame=frame)
        camera_data.lens = 40 + 15 * factor
        camera_data.keyframe_insert("lens", frame=frame)
        shape.value = factor
        shape.keyframe_insert("value", frame=frame)
    noise = bpy.data.actions.new("Lift")
    door.animation_data.action = noise
    for frame, value in ((1, 0.0), (15, 2.0)):
        door.location.z = value
        door.keyframe_insert("location", index=2, frame=frame)
    slot = door.animation_data.action_slot
    door.animation_data.action = action
    track = door.animation_data.nla_tracks.new()
    track.strips.new(noise.name, 1, noise).action_slot = slot
    scene.frame_set(9, subframe=0.375)
    before = scene_state()
    wrote = []
    original = export_fbx_bin.fbx_animations_do

    def capture(*args, **kwargs):
        if args[1] == (door, action):
            wrote.append((door.animation_data.use_nla, camera_data.animation_data.action,
                          cloth.data.shape_keys.animation_data.action))
        return original(*args, **kwargs)

    path = str(WORK / "shutter.fbx")
    with mock.patch.object(export_fbx_bin, "fbx_animations_do", side_effect=capture):
        options = engine_export.preset("UNITY", "FBX")
        options["object_types"] = set(options["object_types"])
        bpy.ops.export_scene.fbx(filepath=path, **options)
    root, _version = parse_fbx.parse(path)
    objects = next(elem for elem in root.elems if elem.id == b"Objects")
    layer = next(elem.props[0] for elem in objects.elems if elem.id == b"AnimationLayer"
                 and elem.props[1] == b"Shutter|Open\x00\x01AnimLayer")
    connections = next(elem for elem in root.elems if elem.id == b"Connections")
    nodes = {elem.props[1] for elem in connections.elems if elem.props[0] == b"OO" and elem.props[2] == layer}
    driven = {elem.props[-1] for elem in connections.elems if len(elem.props) == 4 and elem.props[1] in nodes}
    return (bool(wrote) and all(state == (False, None, None) for state in wrote)
            and b"FocalLength" not in driven and b"DeformPercent" not in driven
            and scene_state() == before and door.animation_data.action == action and not track.mute
            and camera_data.animation_data.action is not None and cloth.data.shape_keys.animation_data.action is not None)


def empty(name):
    obj = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def camera(name):
    obj = bpy.data.objects.new(name, bpy.data.cameras.new(name + " Data"))
    bpy.context.scene.collection.objects.link(obj)
    return obj


def stash(owner, *, mute=True):
    data = owner.animation_data
    action, slot = data.action, data.action_slot
    track = data.nla_tracks.new()
    strip = track.strips.new(action.name, 1, action)
    strip.action_slot = slot
    track.mute = mute
    data.action = None
    return track, strip


def action_on(owner, action, path, keys, set_value, index=-1):
    data = owner.animation_data_create()
    data.action = action
    slot = next((slot for slot in action.slots if slot.target_id_type == owner.id_type
                 and slot.name_display == owner.name), None)
    data.action_slot = slot if slot is not None else action.slots.new(owner.id_type, owner.name)
    for frame, value in keys:
        set_value(value)
        owner.keyframe_insert(path, index=index, frame=frame)
    return data.action_slot


def pose_state(rig):
    return {bone.name: (bone.rotation_mode, tuple(tuple(row) for row in bone.matrix_basis),
                        tuple(bone.location), tuple(bone.scale), tuple(bone.rotation_euler),
                        tuple(bone.rotation_quaternion), tuple(bone.rotation_axis_angle))
            for bone in rig.pose.bones}


def animation_state(owner):
    data = owner.animation_data
    return (data.action, data.action_slot, data.last_slot_identifier, data.use_nla, data.use_tweak_mode,
            data.action_tweak_storage, data.action_slot_handle_tweak_storage,
            [(track.is_solo, track.mute, [(strip.action, strip.action_slot, strip.frame_start, strip.frame_end,
                                          strip.action_frame_end, strip.use_sync_length) for strip in track.strips])
             for track in data.nla_tracks])


def enter_tweak(owner, track, strip):
    data = owner.animation_data
    data.nla_tracks.active = track
    strip.select = True
    data.use_tweak_mode = True
    assert data.use_tweak_mode and data.is_property_readonly("action")


def manual_pose(rig):
    hips = rig.pose.bones["Hips"]
    hips.rotation_mode = "QUATERNION"
    hips.rotation_quaternion = (-0.8, 0.1, 0.2, 0.3)
    hips.location = (0.125, 0.25, -0.5)
    foot = rig.pose.bones["Foot.L"]
    foot.rotation_mode = "ZYX"
    foot.rotation_euler = (7.125, 0.25, -0.5)
    foot.scale = (-0.75, 1.25, -0.5)
    for action in bpy.data.actions:
        assert all(hips.path_from_id() not in curve.data_path and foot.path_from_id() not in curve.data_path
                   for curve in engine_export_curves(action))


@case
def gltf_export_restores_every_pose_bone_including_unkeyed_bones():
    fresh()
    rig, _body, _prop = character()
    scene = bpy.context.scene
    scene.frame_set(8, subframe=0.375)
    manual_pose(rig)
    before, binding = pose_state(rig), animation_state(rig)
    report = engine_export.export(None, str(WORK / "manual-pose.glb"), {"target": "GODOT", "format": "GLB"})
    return (report["verified"] is True and {clip["name"] for clip in report["readback"]["clips"]} == {"Walk", "Wave"}
            and pose_state(rig) == before and animation_state(rig) == binding
            and (scene.frame_current, scene.frame_subframe) == (8, 0.375))


@case
def gltf_gather_exception_restores_actions_slots_nla_and_poses():
    from angelo_agent.engine_export_errors import ExportFailure
    from angelo_agent.web_export import _addon

    for role in ("ARMATURE", "KEY", "KEY_OTHER_SCENE"):
        armature = role == "ARMATURE"
        fresh()
        _addon()
        from io_scene_gltf2.blender.exp.animation import action as gather

        if armature:
            rig, _body, _prop = character()
            owner = rig
            data = owner.animation_data
            first, first_slot = data.action, data.action_slot
            data.action = bpy.data.actions["Wave"]
            track, strip = stash(owner, mute=False)
            data.action, data.action_slot = first, first_slot
            strip.action_frame_end -= 3
            strip.use_sync_length = True
            track.is_solo = True
            enter_tweak(owner, track, strip)
            state = lambda: pose_state(rig)
            gather_name = "gather_action_armature_sampled"
        else:
            panel = triangle("Canopy")
            panel.shape_key_add(name="Basis")
            flex, manual = (panel.shape_key_add(name=name) for name in ("Flex", "Setback"))
            flex.data[0].co.y -= 0.5
            manual.data[0].co.z += 0.5
            owner = panel.data.shape_keys
            first = bpy.data.actions.new("Fold")
            first_slot = action_on(owner, first, flex.path_from_id("value"), ((2, 0.1), (19, 0.65)),
                                   lambda v: setattr(flex, "value", v))
            stash(owner)
            action_on(owner, bpy.data.actions.new("Unfold"), flex.path_from_id("value"), ((2, 0.65), (19, 0.1)),
                      lambda v: setattr(flex, "value", v))
            data = owner.animation_data
            state = lambda: (flex.value, manual.value)
            gather_name = "gather_action_sk_sampled"
            if role == "KEY_OTHER_SCENE":
                scene = bpy.context.scene
                second = bpy.data.scenes.new("Backdrop")
                second.collection.objects.link(panel)
                panel.parent = empty("Canopy Mount")
                empty("Height Guide").constraints.new("COPY_LOCATION").target = panel
                scene.collection.objects.unlink(panel)
                assert panel.name in second.objects and panel.name not in scene.objects

        bpy.context.scene.frame_set(6, subframe=0.25)
        if armature:
            manual_pose(rig)
        else:
            manual.value = 0.375
        before, binding = state(), animation_state(owner)
        original = getattr(gather, gather_name)
        interrupted = []

        def interrupt(*args, **kwargs):
            if args[1] == first:
                interrupted.append(data.action == first and data.action_slot == first_slot and state() != before
                                   and (not armature or (not data.use_tweak_mode and not data.use_nla
                                                        and not track.is_solo)))
                if armature:
                    # A mode change during gathering must be restored before writing the original channels back.
                    rig.pose.bones["Hips"].rotation_mode = "AXIS_ANGLE"
                raise RuntimeError("Interrupted animation gather fixture")
            return original(*args, **kwargs)

        path = WORK / ("interrupted-" + role.lower() + ".glb")
        with (mock.patch.object(gather, gather_name, side_effect=interrupt), redirect_stderr(io.StringIO()),
              redirect_stdout(io.StringIO())):
            try:
                engine_export.export(None, str(path), {"target": "GODOT", "format": "GLB"})
            except ExportFailure as error:
                assert error.phase == "write", error
            else:
                return False
        if (interrupted != [True] or state() != before or animation_state(owner) != binding or path.exists()
                or (bpy.context.scene.frame_current, bpy.context.scene.frame_subframe) != (6, 0.25)):
            details["gather_restore_" + role] = {"interrupted": interrupted, "restored": state() == before,
                                                "binding_restored": animation_state(owner) == binding}
            return False
        if armature:
            report = engine_export.export(None, str(WORK / "tweak-rig.glb"), {"target": "GODOT", "format": "GLB"})
            if report["verified"] is not True or state() != before or animation_state(owner) != binding:
                details["successful_tweak_export"] = report["readback"]
                return False
    return True


@case
def gltf_restores_values_written_by_an_inactive_action():
    from angelo_agent.engine_export_errors import ExportFailure
    from angelo_agent.web_export import _addon

    for outside_scene, fail in ((False, False), (False, True), (True, False), (True, True)):
        fresh()
        _addon()
        from io_scene_gltf2.blender.exp.animation import action as gather

        rig, _body, _prop = character()
        data = rig.animation_data
        active, active_slot = data.action, data.action_slot
        inactive = bpy.data.actions["Wave"]
        slot = inactive.slots[0]
        data.action, data.action_slot = inactive, slot
        joint = rig.pose.bones["Finger"]
        scalar_name, array_name = "Contact gain", 'Spring "axes"'
        scalar_path = '["%s"]' % bpy.utils.escape_identifier(scalar_name)
        array_path = '%s["%s"]' % (joint.path_from_id(), bpy.utils.escape_identifier(array_name))
        ease_path = joint.path_from_id("bbone_easein")
        for frame, value in ((1, 0.5), (21, 1.5)):
            rig[scalar_name] = 2 * value
            joint[array_name] = [0.25, -value, -0.5]
            joint.bbone_easein = value
            for path, index in ((scalar_path, -1), (array_path, 1), (ease_path, -1)):
                assert rig.keyframe_insert(path, index=index, frame=frame), path
        data.action, data.action_slot = active, active_slot
        slot.name_display = "Imported Motion"
        assert not data.nla_tracks and {scalar_path, array_path, ease_path}.isdisjoint(
            curve.data_path for curve in engine_export_curves(active))

        scene = bpy.context.scene
        if outside_scene:
            second = bpy.data.scenes.new("Motion Library")
            second.collection.objects.link(rig)
            rig.parent = empty("Stage Mount")
            empty("Rig Follower").constraints.new("COPY_LOCATION").target = rig
            scene.collection.objects.unlink(rig)
            assert rig.name in second.objects and rig.name not in scene.objects
            assert rig.parent.name in scene.objects
        scene.frame_set(7, subframe=0.375)
        rig[scalar_name], joint[array_name], joint.bbone_easein = 4.0, [0.25, 0.125, -0.5], 0.25
        joint.id_properties_ui(array_name).update(description="Spring axes")

        def live_values():
            return rig[scalar_name], tuple(joint[array_name]), joint.bbone_easein

        before, binding = live_values(), animation_state(rig)
        original = gather.gather_action_armature_sampled
        sampled = []

        def after_sampling(*args, **kwargs):
            result = original(*args, **kwargs)
            if args[1] == inactive:
                assert data.action == inactive and data.action_slot == slot
                sampled.append(live_values())
                if fail:
                    raise RuntimeError("Interrupted after sampling the inactive action")
            return result

        location = "second-scene" if outside_scene else "active-scene"
        output = WORK / ("inactive-values-%s-%s.glb" % (location, "failed" if fail else "finished"))
        with (mock.patch.object(gather, "gather_action_armature_sampled", side_effect=after_sampling),
              redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO())):
            try:
                report = engine_export.export(None, str(output), {"target": "GODOT", "format": "GLB"})
            except ExportFailure as error:
                assert fail and error.phase == "write", error
            else:
                assert not fail and report["verified"] is True, report
                assert inactive.name in engine_export.animation.file_takes(output, "GLB").values(), report
                if not outside_scene:
                    assert inactive.name in {clip["name"] for clip in report["readback"]["clips"]}, report
        assert len(sampled) == 1 and all(value != saved for value, saved in zip(sampled[0], before)), sampled
        assert live_values() == before and animation_state(rig) == binding, (live_values(), before)
        assert joint.id_properties_ui(array_name).as_dict()["description"] == "Spring axes"
        assert (scene.frame_current, scene.frame_subframe) == (7, 0.375)
        assert output.exists() != fail
    return True


@case
def gltf_selected_armature_only_resolves_its_own_action_slots():
    fresh()
    from io_scene_fbx import export_fbx_bin

    rig, _body, _prop = character()
    inactive = bpy.data.actions["Wave"]
    storage = bpy.data.scenes.new("Storage")
    lever = bpy.data.objects.new("Dock Lever", None)
    storage.collection.objects.link(lever)
    path = '["Travel"]'
    rig["Travel"] = 1.0
    unused_slot = action_on(lever, inactive, path, ((2, 0.0), (12, 0.75)),
                            lambda value: lever.__setitem__("Travel", value))
    assert unused_slot != inactive.slots[0]
    assert {curve.data_path for curve in export_fbx_bin.action_slot_curves(inactive, unused_slot)} == {path}
    rig.select_set(True)

    output = WORK / "selected-slot-inputs.glb"
    with mock.patch.object(export_fbx_bin, "_resolved_property", wraps=export_fbx_bin._resolved_property) as resolve:
        engine_export._write(None, str(output), "GLB", engine_export.preset("GODOT", "GLB"), True)
    assert inactive.name in engine_export.animation.file_takes(output, "GLB").values()
    assert any(call.args[0] == rig for call in resolve.call_args_list)
    assert mock.call(rig, path) not in resolve.call_args_list
    return True


@case
def gltf_reads_back_distinct_slots_of_one_nla_action():
    for role in ("OBJECT", "KEY"):
        fresh()
        obj = empty("Slider") if role == "OBJECT" else triangle("Curtain")
        if role == "OBJECT":
            owner, path, index = obj, "location", 0
            set_value = lambda value: setattr(obj.location, "x", value)
        else:
            obj.shape_key_add(name="Basis")
            shape = obj.shape_key_add(name="Fold")
            shape.data[0].co.z += 0.5
            owner, path, index = obj.data.shape_keys, shape.path_from_id("value"), -1
            set_value = lambda value: setattr(shape, "value", value)
        action = bpy.data.actions.new("Travel")
        first = action_on(owner, action, path, ((2, 0.0), (12, 0.25), (22, 0.0)), set_value, index)
        _first_track, first_strip = stash(owner)
        second = action.slots.new(role, "Alternate Binding")
        owner.animation_data.action = action
        owner.animation_data.action_slot = second
        for frame, value in ((2, 0.0), (12, 0.75), (22, 0.0)):
            set_value(value)
            owner.keyframe_insert(path, index=index, frame=frame)
        _second_track, second_strip = stash(owner)
        assert first_strip.action_slot == first and second_strip.action_slot == second and first != second

        report = engine_export.export(None, str(WORK / ("distinct-" + role + ".glb")),
                                      {"target": "GODOT", "format": "GLB"})
        read = report["readback"]
        if (report["verified"] is not True
                or {clip["name"] for clip in read["clips"]} != {action.name, action.name + "-" + second.name_display}
                or any(item["code"].startswith("reimport_take_") or item["code"] in {"reimport_clips", "reimport_pose"}
                       for item in read["findings"])):
            details["distinct_slots_" + role] = read
            return False
    return True


def _gltf_multi_strip_tracks(owner, path, index, set_value):
    first, second, single = (bpy.data.actions.new(name) for name in ("Lift", "Release", "Hold"))
    slots = [action_on(owner, action, path, ((2, 0.0), (14, value)), set_value, index)
             for action, value in zip((first, second, single), (0.25, 0.5, 0.75))]
    data = owner.animation_data
    skipped = data.nla_tracks.new()
    skipped.name = "Lift ' has 2 then release"
    skipped.strips.new(first.name, 2, first).action_slot = slots[0]
    skipped.strips.new(second.name, 30, second).action_slot = slots[1]
    unused = skipped.strips.new(single.name, 60, single)
    unused.action_slot, unused.mute = slots[2], True
    skipped.mute = True
    kept = data.nla_tracks.new()
    kept.name = "Hold with a muted strip"
    kept.strips.new(single.name, 2, single).action_slot = slots[2]
    muted = kept.strips.new(second.name, 30, second)
    muted.action_slot, muted.mute = slots[1], True
    kept.mute = True
    # The first action is exported through its active binding. The track is still skipped.
    data.action, data.action_slot = first, slots[0]
    return skipped, {first.name, single.name}


def _skipped_gltf_tracks(report):
    return [row for row in report["readback"]["findings"] if row["code"] == "reimport_nla_track_skipped"]


@case
def gltf_reports_multi_strip_tracks_skipped_in_actions_mode():
    for role in ("OBJECT", "KEY", "INSTANCE", "MATERIAL", "NODETREE"):
        fresh()
        if role in {"OBJECT", "INSTANCE"}:
            owner = empty("Vent Lever")
            path, index = "location", 2
            set_value = lambda value: setattr(owner.location, "z", value)
        elif role == "KEY":
            mesh = triangle("Awning")
            mesh.shape_key_add(name="Basis")
            shape = mesh.shape_key_add(name="Ruffle")
            shape.data[0].co.z += 0.5
            owner, path, index = mesh.data.shape_keys, shape.path_from_id("value"), -1
            set_value = lambda value: setattr(shape, "value", value)
        else:
            mesh = triangle("Sign")
            material = bpy.data.materials.new("Paint")
            material.use_nodes = True
            mesh.data.materials.append(material)
            if role == "MATERIAL":
                owner, path, index = material, "diffuse_color", 0
                set_value = lambda value: setattr(material, "diffuse_color", (value, 0.4, 0.5, 1.0))
            else:
                mesh.modifiers.new("Triangulate", "TRIANGULATE")
                owner = material.node_tree
                shader = next(node for node in owner.nodes if node.type == "BSDF_PRINCIPLED")
                socket = shader.inputs["Roughness"]
                path, index = socket.path_from_id("default_value"), -1
                set_value = lambda value: setattr(socket, "default_value", value)

        skipped, clips = _gltf_multi_strip_tracks(owner, path, index, set_value)

        if role == "INSTANCE":
            collection = bpy.data.collections.new("Hardware")
            collection.objects.link(owner)
            bpy.context.scene.collection.objects.unlink(owner)
            instance = empty("Assembly")
            instance.instance_type = "COLLECTION"
            instance.instance_collection = collection

        output = str(WORK / ("multi-strip-" + role + ".glb"))
        request = {"target": "GODOT", "format": "GLB"}
        report = engine_export.export(None, output, request)
        findings = _skipped_gltf_tracks(report)
        # The writer inspects material ranges even though this preset omits material animation.
        if role in {"MATERIAL", "NODETREE"}:
            clips = set()
        subject = material.name + " / " + owner.name if role == "NODETREE" else owner.name
        assert report["verified"] is True and report["verdict"] == "warnings", report["readback"]
        assert set(engine_export.animation.file_takes(output, "GLB").values()) == clips
        assert [(row["subject"], row["facts"]["track"]) for row in findings] == [(subject, skipped.name)]
        result = engine_export.for_agent(report)
        rule, = [row for row in result["readback"]["rules"] if row["code"] == "reimport_nla_track_skipped"]
        assert rule["examples"][0]["track"] == skipped.name
        if role == "OBJECT":
            merged = engine_export.export(None, str(WORK / "merged-active.glb"), request,
                                          params={"blender/animation/group_tracks": False})
            assert merged["verified"] is True
            assert all(row["code"] != "reimport_nla_track_skipped" for row in merged["readback"]["findings"])
    return True


@case
def gltf_visible_only_reports_no_tracks_below_a_hidden_inner_instancer():
    from angelo_agent.gltf_checks import read_document

    fresh()
    scene = bpy.context.scene
    lever = empty("Vent Lever")
    skipped, _clips = _gltf_multi_strip_tracks(lever, "location", 2, lambda value: setattr(lever.location, "z", value))
    hardware = bpy.data.collections.new("Hardware")
    hardware.objects.link(lever)
    scene.collection.objects.unlink(lever)
    inner = empty("Control Assembly")
    inner.instance_type, inner.instance_collection = "COLLECTION", hardware
    housing = bpy.data.collections.new("Housing")
    housing.objects.link(inner)
    scene.collection.objects.unlink(inner)
    outer = empty("Outer Assembly")
    outer.instance_type, outer.instance_collection = "COLLECTION", housing

    for hidden in (True, False):
        inner.hide_viewport = hidden
        output = WORK / ("nested-instancer-%s.glb" % ("hidden" if hidden else "visible"))
        report = engine_export.export(None, str(output), {"target": "GODOT", "format": "GLB"},
                                      params={"blender/nodes/visible": 1})
        assert report["verified"] is True, report["readback"]
        nodes = {node.get("name") for node in read_document(output)["nodes"]}
        assert outer.name in nodes and (lever.name in nodes) == (not hidden), nodes
        findings = [(row["subject"], row["facts"]["track"]) for row in _skipped_gltf_tracks(report)]
        assert findings == ([] if hidden else [(lever.name, skipped.name)]), findings
    return True


@case
def gltf_reports_a_skipped_track_on_a_variant_only_material():
    from angelo_agent.gltf_checks import read_document
    from angelo_agent.web_export import _addon

    fresh()
    _addon()
    bpy.context.preferences.addons["io_scene_gltf2"].preferences.KHR_materials_variants_ui = True
    mesh = triangle("Sign")
    mesh.data.materials.append(bpy.data.materials.new("Day Paint"))
    material = bpy.data.materials.new("Night Paint")
    material.use_nodes = True
    variant = bpy.data.scenes[0].gltf2_KHR_materials_variants_variants.add()
    variant.name, variant.variant_idx = "Night", 0
    mapping = mesh.data.gltf2_variant_mesh_data.add()
    mapping.material_slot_index, mapping.material = 0, material
    mapping.variants.add().variant.variant_idx = variant.variant_idx
    assert all(slot.material != material for slot in mesh.material_slots)
    skipped, _clips = _gltf_multi_strip_tracks(
        material, "diffuse_color", 0, lambda value: setattr(material, "diffuse_color", (value, 0.4, 0.5, 1.0)))

    output = WORK / "variant-only.glb"
    report = engine_export.export(None, str(output), {"target": "GODOT", "format": "GLB"})
    assert report["verified"] is True, report["readback"]
    assert "KHR_materials_variants" in read_document(output)["extensionsUsed"]
    findings = _skipped_gltf_tracks(report)
    assert [(row["subject"], row["facts"]["track"]) for row in findings] == [(material.name, skipped.name)]
    assert findings[0]["facts"]["found"] == "3 strips total"
    return True


@case
def gltf_reports_sampling_limit_when_a_surviving_channel_loses_motion_between_offsets():
    from angelo_agent import engine_reimport, engine_reimport_detail

    for prop in ("location", "scale"):
        fresh()
        obj = empty("Travel Marker") if prop == "location" else triangle("Expanding Panel")
        scene = bpy.context.scene
        action = bpy.data.actions.new("Pulse")
        base = getattr(obj, prop).x
        points = ((2, 0.0), (3, 0.0), (4, 1.0), (5, 0.0), (7, 0.0), (12, 0.5), (22, 0.25))
        action_on(obj, action, prop, [(frame, base + value) for frame, value in points],
                  lambda value: setattr(getattr(obj, prop), "x", value), 0)
        curve, = engine_export_curves(action)
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"
        assert 4 not in {2 + offset for offset in engine_reimport_detail.sample_offsets((2, 22))}
        curve.keyframe_points[2].co.y = base
        curve.update()
        path = str(WORK / ("sampled-" + prop + ".glb"))
        options = engine_export.preset("GODOT", "GLB")
        engine_export._write(None, path, "GLB", options, False)
        curve, = engine_export_curves(action)
        curve.keyframe_points[2].co.y = base + 1
        curve.update()
        source_pulse = curve.evaluate(4)
        scene.frame_set(2)

        def imported_channel(objects, _actions, _scene, _graph):
            strip = objects[0].animation_data.nla_tracks[0].strips[0]
            read = next(f for f in engine_export_curves(strip.action) if f.data_path == prop and f.array_index == 0)
            low, high = read.range()
            return high - low, read.evaluate(low + 2), read.evaluate(low + 10)

        _snapshot, (duration, lost, kept) = engine_reimport.read_back(path, "GLB", extra=imported_channel,
                                                                     importer="GLTF")
        report = engine_export.readback(None, path, "GLB", "GODOT", [obj], scene)
        if (abs(duration - 20) > 1e-4 or abs(lost - base) > 1e-4 or abs(kept - (base + 0.5)) > 1e-4
                or source_pulse != base + 1 or report["verified"] is not True
                or report.get("motion_sample_offsets") != 5
                or any(item["severity"] != "info" for item in report["findings"])):
            details["sampling_" + prop] = {"channel": (duration, lost, kept), "report": report}
            return False
    return True


@case
def agent_export_preserves_unkeyed_values_and_scene_camera_through_readback():
    from angelo_agent import engine_check_host, engine_reimport
    from angelo_agent.files import FileWorkspace

    read = engine_reimport._import
    for index, (fmt, interrupted) in enumerate((("FBX", False), ("FBX", True), ("GLB", False), ("GLB", True))):
        fresh()
        scene = bpy.context.scene
        shot = camera("Manual Camera")
        marked = camera("Marker Camera")
        marker = scene.timeline_markers.new("Cut", frame=3)
        marker.camera = marked
        lens = shot.data
        action = bpy.data.actions.new("Zoom")
        action_on(lens, action, "lens", ((3, 32.0), (12, 82.0)), lambda v: setattr(lens, "lens", v))
        scene.frame_set(7, subframe=0.375)
        lens.lens, scene.camera = 43.5, shot
        seen = []

        def observe(path, fmt, importer):
            seen.append(path)
            if interrupted:
                scene.frame_set(10, subframe=0.125)
                raise OSError("Interrupted import fixture")
            return read(path, fmt, importer)

        root = WORK / ("camera-export-%d" % index)
        root.mkdir()
        controller = SimpleNamespace(files=FileWorkspace(root))
        with mock.patch.object(engine_reimport, "_import", side_effect=observe):
            result = engine_check_host.execute(
                controller, None, "angelo_engine_export",
                {"target": "UNITY", "format": fmt, "output": "shot." + fmt.lower()})
        if (not result.get("published") or result["verified"] is not (not interrupted) or len(seen) != 1
                or lens.lens != 43.5 or scene.camera != shot or marker.camera != marked
                or (scene.frame_current, scene.frame_subframe) != (7, 0.375)):
            details["camera_export_%d" % index] = (result, lens.lens, scene.camera and scene.camera.name)
            return False
    return True


@case
def edits_after_readback_refuse_both_publication_routes():
    from angelo_agent import engine_check_host
    from angelo_agent.engine_export_errors import REASONS
    from angelo_agent.files import FileWorkspace
    from angelo_agent.ui_text import rpt_

    export = engine_export.export
    for target, fmt in (("UNITY", "FBX"), ("GODOT", "GLB")):
        fresh()
        triangle("Panel")
        root = WORK / ("readback-witness-" + fmt.lower())
        root.mkdir()
        output = root / ("panel." + fmt.lower())
        prior = b"existing export"
        output.write_bytes(prior)
        controller = SimpleNamespace(files=FileWorkspace(root))
        observed, reports = [], []

        def change_after_readback(window, path, request, *args):
            report = export(window, path, request, *args)
            before = os.stat(path)
            with open(path, "r+b") as staged:
                first = staged.read(1)
                staged.seek(0)
                staged.write(bytes([first[0] ^ 1]))
            file_times.set_path_times(path, ns=(before.st_atime_ns, before.st_mtime_ns))   # Exact, or raises.
            after = os.stat(path)
            observed.append((report["verified"], before.st_size == after.st_size,
                             before.st_mtime_ns == after.st_mtime_ns))
            return report

        with mock.patch.object(engine_export, "export", side_effect=change_after_readback):
            browser = direct_export(output, target, fmt, reports)
            agent = engine_check_host.execute(controller, None, "angelo_engine_export",
                                              {"target": target, "format": fmt, "output": output.name})
        if not (observed == [(True, True, True)] * 2 and browser == {'CANCELLED'}
                and rpt_(REASONS["readback_changed"]) in reports and agent["phase"] == "readback_changed"
                and agent["error_code"] == "EXPORT_FAILED" and not agent["published"]
                and agent["verified"] is not True and list(root.iterdir()) == [output] and output.read_bytes() == prior):
            details["witness_" + fmt.lower()] = {"browser": sorted(browser), "agent": agent, "observed": observed}
            return False
    return True


@case
def fbx_bake_restores_unassigned_camera_shape_and_custom_values():
    from io_scene_fbx import export_fbx_bin

    for interrupted in (False, True):
        fresh()
        panel = triangle("Banner")
        lens = camera("Lens").data
        panel.shape_key_add(name="Basis")
        shape = panel.shape_key_add(name='Fold "inward"')
        shape.data[0].co.z += 0.2
        key = panel.data.shape_keys
        action = bpy.data.actions.new("Deploy")
        length = ((2, 36.0), (14, 66.0))
        action_on(lens, action, "lens", length, lambda value: setattr(lens, "lens", value))
        action_on(lens, action, "dof.focus_distance", length, lambda value: setattr(lens.dof, "focus_distance", value))
        action_on(key, action, shape.path_from_id("value"), ((2, 0.2), (14, 0.65)),
                  lambda value: setattr(shape, "value", value))
        label = 'Dial ["trim"]'
        path = '["%s"]' % bpy.utils.escape_identifier(label)
        panel[label] = [0.0, 0.0, 0.0]
        action_on(panel, action, path, ((2, 0.8), (14, 0.2)), lambda value: panel[label].__setitem__(1, value), 1)
        for owner in (lens, key, panel):
            stash(owner)
        scene = bpy.context.scene
        scene.frame_set(10, subframe=0.375)
        lens.lens, lens.dof.focus_distance, shape.value = 55, 5, 0.38
        panel[label][1] = 0.42

        def values():
            return lens.lens, lens.dof.focus_distance, shape.value, tuple(panel[label])

        before, took = values(), []
        bake = export_fbx_bin.fbx_animations_do

        def observe(*args, **kwargs):
            if args[1] == action:
                scene.frame_set(14)
                took.append(values())
                if interrupted:
                    raise RuntimeError("Interrupted bake fixture")
            return bake(*args, **kwargs)

        options = engine_export.preset("UNITY", "FBX")
        options["object_types"] = set(options["object_types"])
        settings = dict(options, context_objects=list(scene.objects), filepath=str(WORK / "values.fbx"))
        operator = SimpleNamespace(report=lambda *args: None)
        with mock.patch.object(export_fbx_bin, "fbx_animations_do", side_effect=observe):
            try:
                export_fbx_bin.save_single(operator, scene, bpy.context.evaluated_depsgraph_get(), **settings)
            except RuntimeError as error:
                if not interrupted or str(error) != "Interrupted bake fixture":
                    raise
            else:
                if interrupted:
                    return False
        if (not took or any(math.isclose(a, b, abs_tol=1e-6) for a, b in
                           zip((*before[:3], before[3][1]), (*took[0][:3], took[0][3][1])))
                or values() != before or (scene.frame_current, scene.frame_subframe) != (10, 0.375)
                or any(owner.animation_data.action is not None or not owner.animation_data.nla_tracks[0].mute
                       for owner in (lens, key, panel))):
            details["driven_values"] = {"before": before, "sampled": took, "after": values()}
            return False
    return True


@case
def gltf_gather_failure_restores_window_scene_and_view_layer():
    from angelo_agent.engine_export_state import preserve
    from angelo_agent.web_export import _addon

    fresh()
    _addon()
    from io_scene_gltf2.blender.exp import gather, tree

    window, original = bpy.context.window, bpy.context.scene
    layer = original.view_layers.new("Export View")
    window.view_layer = layer
    alternate = bpy.data.scenes.new("Other Set")
    alternate.view_layers.new("Other View")
    observed = []

    class Context:
        def __getattr__(self, name):
            return getattr(bpy.context, name)

        def evaluated_depsgraph_get(self):
            if window.scene == failing_scene:
                window.view_layer = failing_layer
                observed.append((window.scene, window.view_layer))
                raise RuntimeError("Interrupted gather fixture")
            return bpy.context.evaluated_depsgraph_get()

    def gather_tree(scene, settings):
        return tree.VExportTree(settings).construct(scene)

    settings = {"gltf_collection": "", "gltf_active_scene": False, "gltf_animations": False, "gltf_yup": False}
    with mock.patch.object(tree, "bpy", SimpleNamespace(context=Context())), \
            mock.patch.object(gather, "__gather_scene", side_effect=lambda scene, opts:
                              gather_tree(scene, opts) if scene == failing_scene else None):
        for failing_scene, failing_layer in ((alternate, alternate.view_layers[-1]), (original, original.view_layers[0])):
            try:
                with preserve(window):
                    gather.gather_gltf2(settings)
            except RuntimeError as error:
                if str(error) != "Interrupted gather fixture":
                    raise
            if window.scene != original or window.view_layer != layer:
                return False
    return observed == [(alternate, alternate.view_layers[-1]), (original, original.view_layers[0])]


@case
def fbx_selected_only_preserves_excluded_action_claims():
    from angelo_agent import engine_export_takes

    request = {"target": "UNITY", "format": "FBX", "selection_only": True}
    options = engine_export.preset("UNITY", "FBX")
    for claim in ("assigned", "assigned_without_slot", "nla_without_slot", "camera_data_name"):
        fresh()
        action = bpy.data.actions.new("Open")
        if claim == "camera_data_name":
            selected = camera("Viewfinder")
            owner = bpy.data.cameras.new("Survey Lens")  # Outside the scene as well as the selection.
            slot = action_on(owner, action, "lens", ((2, 31.0), (18, 54.0)),
                             lambda value: setattr(owner, "lens", value))
            owner.animation_data_clear()
            assert not slot.users() and action.users == 0 and slot.name_display == owner.name
        else:
            selected, owner = triangle("Crate"), triangle("Door")
            slot = action_on(owner, action, "location", ((2, 0.0), (18, 3.0)),
                             lambda value: setattr(owner.location, "x", value), 0)
            if claim == "assigned_without_slot":
                slot.name_display = "Lift Guide"
                owner.animation_data.action_slot = None
                assert owner.animation_data.action == action and not slot.users()
            elif claim == "nla_without_slot":
                slot.name_display = "Rail Movement"
                track, strip = stash(owner)
                strip.action_slot = None
                assert track.mute and strip.action == action and not slot.users()
        bpy.context.view_layer.update()
        bpy.context.view_layer.objects.active = selected
        selected.select_set(True)
        assert bpy.context.selected_objects == [selected] and selected.animation_data is None

        output = WORK / ("selected-" + claim + ".fbx")
        report = engine_export.export(None, str(output), request)
        assert report["exported_objects"] == 1 and report["verified"] is True, (claim, report)
        source = engine_export_takes.source_takes([selected], "FBX", options)
        assert not source.bindings and not source.findings, (claim, source)
        assert not engine_export_takes.file_takes(output, "FBX"), claim
        assert report["readback"]["clips"] == [] and report["readback"]["findings"] == [], (claim, report)
    return True


@case
def fbx_inactive_take_losing_one_owner_is_a_difference():
    from io_scene_fbx import export_fbx_bin

    for role in ("OBJECT", "CAMERA"):
        fresh()
        first = empty("Carriage")
        second = empty("Latch") if role == "OBJECT" else camera("Framing")
        owner = second if role == "OBJECT" else second.data
        action = bpy.data.actions.new("Slide")
        frames = ((2, 1.0), (20, 3.0))
        action_on(first, action, "location", frames, lambda v: setattr(first.location, "x", v), 0)
        if role == "OBJECT":
            action_on(owner, action, "location", frames, lambda v: setattr(owner.location, "y", v), 1)
        else:
            action_on(owner, action, "lens", ((2, 30.0), (20, 51.0)), lambda v: setattr(owner, "lens", v))
        for contributor in (first, owner):
            stash(contributor)
        scene = bpy.context.scene
        bake = export_fbx_bin.fbx_animations_do

        def omit_slot(data, ref, *args, **kwargs):
            take = bake(data, ref, *args, **kwargs)
            if ref == action:
                wrapper = export_fbx_bin.ObjectWrapper(second)
                key = wrapper.key if role == "OBJECT" else data.data_cameras[wrapper]
                del take[1][key]
            return take

        intact = str(WORK / ("intact-%s.fbx" % role))
        altered = str(WORK / ("slot-loss-%s.fbx" % role))
        options = engine_export.preset("UNITY", "FBX")
        engine_export._write(None, intact, "FBX", options, False)
        with mock.patch.object(export_fbx_bin, "fbx_animations_do", side_effect=omit_slot):
            engine_export._write(None, altered, "FBX", options, False)
        for target in ("UNITY", "GODOT"):
            complete = engine_export.readback(None, intact, "FBX", target, [first, second], scene)
            missing = engine_export.readback(None, altered, "FBX", target, [first, second], scene)
            if (complete["verified"] is not True or missing["verified"] is not True
                    or not complete["clips"] or complete["clips"] != missing["clips"]
                    or any(f["code"] == "reimport_take_slot" for f in complete["findings"])
                    or ("reimport_take_slot", second.name) not in
                    {(f["code"], f["subject"]) for f in missing["findings"]}):
                details["slot_loss_" + role + "_" + target] = (complete, missing)
                return False
    return True


@case
def engine_fbx_verifies_tweaked_and_parked_takes():
    for role in ("OBJECT", "CAMERA"):
        fresh()
        obj = empty("Turntable") if role == "OBJECT" else camera("Inspection Camera")
        owner = obj if role == "OBJECT" else obj.data
        path, component = ("location", 1) if role == "OBJECT" else ("lens", -1)
        set_value = (lambda value: setattr(owner.location, "y", value)) if role == "OBJECT" else (
            lambda value: setattr(owner, "lens", value))
        previous = bpy.data.actions.new("Return")
        previous_slot = action_on(owner, previous, path, ((2, 30.0), (18, 38.0)), set_value, component)
        action = bpy.data.actions.new("Inspect")
        action_on(owner, action, path, ((2, 37.0), (18, 52.0)), set_value, component)
        track, strip = stash(owner, mute=False)
        owner.animation_data.action = previous
        owner.animation_data.action_slot = previous_slot
        enter_tweak(owner, track, strip)
        if role == "CAMERA":
            carriage = empty("Carriage")
            action_on(carriage, action, "location", ((2, 1.0), (18, 3.0)),
                      lambda value: setattr(carriage.location, "x", value), 0)
            expected_take = action.name
        else:
            expected_take = obj.name + "|" + action.name
        expected_written = {expected_take, obj.name + "|" + previous.name}
        before = animation_state(owner)
        strip_flags = strip.active, strip.select
        for target in ("UNITY", "GODOT"):
            output = str(WORK / ("tweak-" + role + "-" + target + ".fbx"))
            report = engine_export.export(None, output, {"target": target, "format": "FBX"})
            read = report["readback"]
            animation_findings = [finding for finding in read["findings"] if finding["code"] == "reimport_pose"
                                  or finding["code"].startswith("reimport_take_")]
            if (report["verified"] is not True or animation_findings
                    or {clip["name"] for clip in read["clips"]} != expected_written or animation_state(owner) != before
                    or owner.animation_data.nla_tracks.active != track or tuple(track.strips) != (strip,)
                    or (strip.active, strip.select) != strip_flags):
                details["tweak_" + role + "_" + target] = read
                return False
    return True


@case
def engine_fbx_reports_distinct_slots_claimed_by_one_owner():
    for role in ("OBJECT", "CAMERA", "KEY"):
        fresh()
        if role == "OBJECT":
            obj = owner = empty("Boom")
            first_path, first_index = "location", 0
            second_path, second_index = "location", 1
            set_first = lambda value: setattr(owner.location, "x", value)
            set_second = lambda value: setattr(owner.location, "y", value)
        elif role == "CAMERA":
            obj = camera("Tracking Camera")
            owner = obj.data
            first_path, first_index = "lens", -1
            second_path, second_index = "dof.focus_distance", -1
            set_first = lambda value: setattr(owner, "lens", 30 + 20 * value)
            set_second = lambda value: setattr(owner.dof, "focus_distance", 3 + 6 * value)
        else:
            obj = triangle("Bellows")
            obj.shape_key_add(name="Basis")
            first_shape, second_shape = (obj.shape_key_add(name=name) for name in ("Extend", "Buckle"))
            first_shape.data[0].co.y += 0.5
            second_shape.data[0].co.z -= 0.5
            owner = obj.data.shape_keys
            first_path, first_index = first_shape.path_from_id("value"), -1
            second_path, second_index = second_shape.path_from_id("value"), -1
            set_first = lambda value: setattr(first_shape, "value", value)
            set_second = lambda value: setattr(second_shape, "value", value)

        action = bpy.data.actions.new("Travel")
        keys = ((2, 0.125), (18, 0.75))
        first = action_on(owner, action, first_path, keys, set_first, first_index)
        data = owner.animation_data

        def add_strip(slot):
            track = data.nla_tracks.new()
            track.strips.new(action.name, 2, action).action_slot = slot
            track.mute = True

        add_strip(first)
        request = {"target": "UNITY", "format": "FBX"}
        repeated = engine_export.export(None, str(WORK / ("repeated-slot-" + role + ".fbx")), request)
        assert repeated["verified"] is True
        assert all(row["code"] != "reimport_take_slot_conflict" for row in repeated["readback"]["findings"])

        second = action.slots.new(role, "Alternate Travel")
        data.action_slot = second
        for frame, value in keys:
            set_second(value)
            assert owner.keyframe_insert(second_path, index=second_index, frame=frame)
        add_strip(second)
        add_strip(second)
        data.action_slot = first
        before = animation_state(owner)

        output = str(WORK / ("competing-slots-" + role + ".fbx"))
        report = engine_export.export(None, output, request)
        take = obj.name + "|" + action.name
        assert report["verified"] is True and report["verdict"] == "warnings", report["readback"]
        assert {clip["name"] for clip in report["readback"]["clips"]} == {take}, report["readback"]
        findings = [row for row in report["readback"]["findings"] if row["code"] == "reimport_take_slot_conflict"]
        assert [(row["subject"], row["facts"]["take"], row["facts"]["slot"]) for row in findings] == [
            (owner.name, take, first.identifier), (owner.name, take, second.identifier)]
        assert animation_state(owner) == before
    return True


@case
def fbx_inactive_camera_take_needs_motion_on_each_channel():
    from io_scene_fbx import export_fbx_bin

    fresh()
    shot = camera("Inspection Camera")
    lens = shot.data
    action = bpy.data.actions.new("Refocus")
    action_on(lens, action, "lens", ((2, 31.0), (20, 54.0)), lambda v: setattr(lens, "lens", v))
    action_on(lens, action, "dof.focus_distance", ((2, 3.0), (20, 9.0)),
              lambda v: setattr(lens.dof, "focus_distance", v))
    stash(lens)
    scene = bpy.context.scene
    bake = export_fbx_bin.fbx_animations_do
    options = engine_export.preset("UNITY", "FBX")
    clips = {}
    for condition in ("intact", "missing", "flattened"):
        def write(data, ref, *args, **kwargs):
            take = bake(data, ref, *args, **kwargs)
            if ref == (shot, action):
                key = data.data_cameras[export_fbx_bin.ObjectWrapper(shot)]
                groups = take[1][key][1]
                if condition == "missing":
                    del groups["FocusDistance"]
                elif condition == "flattened":
                    for _id, _default, (_frames, values), _write in groups["FocusDistance"][1].values():
                        values[:] = values[0]
            return take

        path = str(WORK / ("refocus-" + condition + ".fbx"))
        with mock.patch.object(export_fbx_bin, "fbx_animations_do", side_effect=write):
            engine_export._write(None, path, "FBX", options, False)
        for target in ("UNITY", "GODOT"):
            report = engine_export.readback(None, path, "FBX", target, [shot], scene)
            relevant = [item for item in report["findings"] if item["code"].startswith("reimport_take_")]
            clips.setdefault(target, report["clips"])
            if (report["verified"] is not True or not clips[target] or report["clips"] != clips[target]
                    or (condition == "intact" and relevant)
                    or (condition != "intact" and
                        (len(relevant) != 1 or relevant[0]["code"] != "reimport_take_channel"
                         or "dof.focus_distance[0]" not in relevant[0]["message"]))):
                details["refocus_" + target + "_" + condition] = report
                return False
    return True


@case
def fbx_uses_file_take_names_and_samples_exact_fractional_starts():
    labels = ("Walk", "Walk.001", "Reposition the gantry over the staging platform " + "左" * 8)
    for owner_name, first_frame in (("Gantry", 3.75), ("Lift platform with a long display name " + "測" * 10, -4.25)):
        fresh()
        obj = empty(owner_name)
        scene = bpy.context.scene
        for index, label in enumerate(labels):
            action = bpy.data.actions.new(label)
            action_on(obj, action, "location",
                      [(first_frame + step, index + value) for step, value in ((0, 0.0), (4, 3.0), (12, 6.0))],
                      lambda value: setattr(obj.location, "y", value), 1)
            if index != len(labels) - 1:
                stash(obj)
        for target in ("UNITY", "GODOT"):
            path = str(WORK / ("take-names-%s-%s.fbx" % (target, first_frame)))
            report = engine_export.export(None, path, {"target": target, "format": "FBX"})
            checked = report["readback"]
            found = {clip["name"] for clip in checked["clips"]}
            if (checked["verified"] is not True or found != {owner_name + "|" + label for label in labels}
                    or any(f["code"] in {"reimport_clips", "reimport_take_slot", "reimport_pose"}
                           for f in checked["findings"])):
                details["take_names_" + target] = checked
                return False
    return True


@case
def fbx_source_pose_and_bake_isolate_the_same_parent_and_constraint_target():
    from io_scene_fbx import export_fbx_bin

    fresh()
    scene = bpy.context.scene
    parent, target, child = empty("Pivot"), empty("Aim"), empty("Indicator")
    child.parent = parent
    constraint = child.constraints.new("COPY_LOCATION")
    constraint.target, constraint.use_offset = target, True
    parent_action, aim_action, action = (bpy.data.actions.new(name) for name in ("Raise", "Sweep", "Travel"))
    action_on(parent, parent_action, "location", ((1, 1.0), (18, 7.0)), lambda v: setattr(parent.location, "z", v), 2)
    action_on(target, aim_action, "location", ((1, 2.0), (18, 9.0)), lambda v: setattr(target.location, "x", v), 0)
    track, strip = stash(target, mute=False)
    target.animation_data.nla_tracks.active = track
    strip.select = True
    strip.use_sync_length = True
    target.animation_data.use_tweak_mode = True
    assert target.animation_data.use_tweak_mode and target.animation_data.is_property_readonly("action")
    action_on(child, action, "location", ((2.5, 1.0), (14.5, 3.0)), lambda v: setattr(child.location, "y", v), 1)
    scene.frame_set(10, subframe=0.125)
    origin = (strip.frame_start, strip.frame_end, strip.action_slot, strip.use_sync_length)
    baked = []
    bake = export_fbx_bin.fbx_animations_do

    def state():
        return (parent.animation_data.action, target.animation_data.action, target.animation_data.use_tweak_mode,
                tuple(child.matrix_world.translation))

    def write(*args, **kwargs):
        if args[1] == (child, action):
            low = args[2]
            scene.frame_set(math.floor(low), subframe=low - math.floor(low))
            baked.append(state())
        return bake(*args, **kwargs)

    options = engine_export.preset("UNITY", "FBX")
    with mock.patch.object(export_fbx_bin, "fbx_animations_do", side_effect=write):
        source = engine_export._source(bpy.context, [parent, target, child], "FBX", options)
        engine_export._write(None, str(WORK / "isolated-dependencies.fbx"), "FBX", options, False)
    expected = source.poses[child.name][child.name + "|" + action.name]["samples"]["0"][""][0]
    return (bool(baked) and math.dist(expected, baked[0][3]) < 1e-6 and baked[0][:3] == (None, None, False)
            and parent.animation_data.action == parent_action and target.animation_data.action == aim_action
            and target.animation_data.use_tweak_mode and origin == (
                strip.frame_start, strip.frame_end, strip.action_slot, strip.use_sync_length))


@case
def glb_requires_texture_bytes_for_each_binding_with_the_same_stem():
    fresh()
    obj, first, _file = textured_object()
    first.pack()
    material = obj.data.materials[0]
    tree = material.node_tree
    shader = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    texture = tree.nodes.new("ShaderNodeTexImage")
    another = WORK / "detail" / "panel-colour.png"
    another.parent.mkdir()
    another.write_bytes(bytes(first.packed_file.data))
    texture.image = bpy.data.images.load(str(another), check_existing=False)
    texture.image.pack()
    shader.inputs["Emission Strength"].default_value = 0.5
    link = tree.links.new(texture.outputs["Color"], shader.inputs["Emission Color"])
    options = engine_export.preset("GODOT", "GLB")
    intact, altered = [str(WORK / (name + ".glb")) for name in ("both-bindings", "one-binding")]
    engine_export._write(None, intact, "GLB", options, False)
    tree.links.remove(link)
    engine_export._write(None, altered, "GLB", options, False)
    tree.links.new(texture.outputs["Color"], shader.inputs["Emission Color"])
    for path in (intact, altered):
        report = engine_export.readback(None, path, "GLB", "GODOT", [obj], bpy.context.scene)
        findings = [f for f in report["findings"] if f["code"] == "reimport_media_missing"]
        if report["verified"] is not True or bool(findings) != (path == altered):
            details["texture_bindings"] = report
            return False
    return True


@case
def glb_counts_independently_named_maps_packed_into_one_texture():
    from angelo_agent.gltf_checks import read_document
    from io_scene_gltf2.blender.com.material_helpers import create_settings_group, get_gltf_node_name

    fresh()
    obj, _base, original = textured_object()
    material = obj.data.materials[0]
    tree = material.node_tree
    shader = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    settings = tree.nodes.new("ShaderNodeGroup")
    settings.node_tree = create_settings_group(get_gltf_node_name())
    maps = (("Alloy", shader.inputs["Metallic"]), ("Weathering", shader.inputs["Roughness"]),
            ("Cavity", settings.inputs["Occlusion"]))
    for name, socket in maps:
        file = WORK / (name + ".png")
        file.write_bytes(original.read_bytes())
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.image = bpy.data.images.load(str(file))
        texture.image.colorspace_settings.name = "Non-Color"
        link = tree.links.new(texture.outputs["Color"], socket)
    options = engine_export.preset("GODOT", "GLB")
    intact = str(WORK / "packed-material.glb")
    altered = str(WORK / "without-occlusion.glb")
    engine_export._write(None, intact, "GLB", options, False)
    tree.links.remove(link)
    engine_export._write(None, altered, "GLB", options, False)
    tree.links.new(texture.outputs["Color"], maps[-1][1])

    glb = read_document(intact)
    entry = next(item for item in glb["materials"] if item["name"] == material.name)
    mr = entry["pbrMetallicRoughness"]["metallicRoughnessTexture"]["index"]
    ao = entry["occlusionTexture"]["index"]
    if glb["textures"][mr]["source"] != glb["textures"][ao]["source"]:
        return False
    for path, missing in ((intact, []), (altered, ["Cavity.png"])):
        report = engine_export.readback(None, path, "GLB", "GODOT", [obj], bpy.context.scene)
        media = [item["subject"] for item in report["findings"] if item["code"] == "reimport_media_missing"]
        if report["verified"] is not True or media != missing:
            details["packed_bindings"] = report
            return False
    return True


@case
def saved_project_exports_after_a_confined_script():
    from angelo_agent import engine_check_host, owned_paths, script_confinement, web_host, web_readback
    from angelo_agent.files import FileWorkspace
    from angelo_agent.job_outputs import Staging
    from angelo_agent.web_export_spec import validate_web
    from confinement_attacks_admit import admit
    fresh()
    scene = bpy.context.scene
    scene.world = None
    triangle("Sign")
    project = WORK.resolve() / "local-project"
    project.mkdir()
    bpy.ops.wm.save_as_mainfile(filepath=str(project / "second-scene.blend"))
    source = "result = 1"
    admit("export-fixture", source)
    script_confinement.run_confined(source, {}, call_id="export-fixture")
    if not script_confinement.native():
        return False
    controller = SimpleNamespace(files=FileWorkspace(project))
    engine = engine_check_host.execute(controller, None, "angelo_engine_export",
                                       {"target": "GODOT", "format": "GLB", "output": "engine/sign.glb"})
    request = validate_web("angelo_web_export", {"output": "web/sign.glb", "meshes": "NONE", "textures": "KEEP"})
    with mock.patch.object(web_readback, "start", return_value=("running", 9)) as start:
        web = web_host.execute(controller, None, "angelo_web_export", request)
    stage = Staging(project, project / "render" / "frame.png", "fixture").create()
    staged = stage.path / "frame.png"
    try:
        allowed = owned_paths.may_write(staged)
        source = "open(output, 'wb')"
        admit("export-fixture", source)
        try:
            script_confinement.run_confined(source, {"output": str(staged)}, call_id="export-fixture")
            refused = False
        except script_confinement.ScriptConfined:
            refused = True
        moved = stage.path.with_name(stage.path.name + "-moved")
        stage.path.rename(moved)
        try:
            stage.path.mkdir()
            stale = not owned_paths.may_write(staged)
        finally:
            stage.path.rmdir()
            moved.rename(stage.path)
    finally:
        stage.close()
    checked_file = project / web["output"]
    return (engine["published"] and engine["verified"] is True and (project / engine["output"]).is_file()
            and checked_file.is_file() and start.call_args.args[1] == str(checked_file)
            and web["preflight"]["readback"] == "running" and allowed and refused and stale)


def _confined_staging_refusal(path, call_id="staging-test/write-fixture"):
    """Run a confined write in ``path`` and return ``None`` if allowed or the confinement refusal text."""
    from angelo_agent import script_confinement
    from confinement_attacks_admit import admit

    source = "with open(output, 'wb') as stream:\n    stream.write(b'fixture')"
    admit(call_id, source)
    try:
        script_confinement.run_confined(source, {"output": str(path / "fixture.bin")}, call_id=call_id)
    except script_confinement.ScriptConfined as error:
        return str(script_confinement.reason_of(error))
    return None


def _confined_staging_write_allowed(path):
    """True when ``writer_staging`` does not hold ``path`` (dot-prefixed staging names stay blocked by S1 hidden
    write-root rules as defense in depth; non-hidden moved names must allow confined writes once released)."""
    from angelo_agent import script_confinement

    refusal = _confined_staging_refusal(path)
    if refusal is None:
        return True
    if path.name.startswith(".") and refusal != script_confinement.TOOL_OUTPUT:
        return True
    return False


def _native_staging_protection_outlives_the_writer_and_ends_after_disposal(
        project, job_outputs, job_recovery, owned_paths):
    folder = project / "render"
    allowed = _confined_staging_write_allowed

    stage = job_outputs.Staging(project, folder / "frame.png", "retire-normal").create()
    stage.close()
    stage.path.mkdir()
    if not allowed(stage.path):
        return False

    stage = job_outputs.Staging(project, folder / "frame.png", "retire-moved").create()
    moved = folder / "held-folder"
    try:
        stage.path.rename(moved)
        before = allowed(moved)
    finally:
        stage.close()
    stage.path.mkdir()
    if before or stage.cleanup_error is None or allowed(moved) or allowed(stage.path):
        return False
    stage.path.rmdir()
    moved.rename(stage.path)
    if not job_outputs.discard_path(stage.path, stage.identity):
        return False
    stage.path.mkdir()
    if not allowed(stage.path):
        return False

    stage = job_outputs.Staging(project, project / "original" / "frame.png", "recover-kept").create()
    probe = stage.path / "fixture.bin"
    if not owned_paths.may_write(probe):
        return False
    job_recovery.release(stage)
    if owned_paths.may_write(probe) or allowed(stage.path):
        return False
    retained_parent = project / "retained"
    stage.path.parent.rename(retained_parent)
    reopened = job_recovery._Reopened(project, retained_parent / "frame.png", stage.identity)
    if allowed(reopened.path) or reopened.reopen() is None:
        return False
    stage.path.mkdir(parents=True)
    if allowed(stage.path):  # Adopting the moved identity also keeps the original spelling sealed.
        return False
    if owned_paths.may_write(reopened.path / probe.name) or allowed(reopened.path):
        return False
    job_recovery.release(reopened)
    if allowed(reopened.path) or reopened.reopen() is None:
        return False
    reopened.discard()
    reopened.path.mkdir()
    return reopened.cleanup_error is None and allowed(reopened.path) and allowed(stage.path)


@case
def native_staging_protection_outlives_the_writer_and_ends_after_disposal():
    from angelo_agent import job_outputs, job_recovery, owned_paths
    from confinement_attacks_admit import clear_chat_roots, publish_chat_roots

    project = WORK.resolve() / "local-project"
    project.mkdir(parents=True, exist_ok=True)
    publish_chat_roots("staging-test", project)
    try:
        return _native_staging_protection_outlives_the_writer_and_ends_after_disposal(
            project, job_outputs, job_recovery, owned_paths)
    finally:
        clear_chat_roots("staging-test")


@case
def native_staging_keeps_denials_if_the_entry_changes_during_disposal():
    from angelo_agent import anchored_windows, checkpoint_filesystem as cf, exclusive_rename, job_outputs

    project = WORK.resolve() / "local-project"
    stage = job_outputs.Staging(project, project / "cache" / "image.exr", "late-directory").create()
    moved = stage.path.with_name("moved-directory")
    original = stage.path.stat()
    changed = []

    def substitute(name):
        if name == stage.name and not changed:
            stage.path.rename(moved)
            stage.path.mkdir()
            changed.append(True)

    remove = cf.remove_entry
    windows_remove = anchored_windows.WindowsDirectory.remove_entry
    rename = exclusive_rename.rename

    def before_remove(folder, name):
        substitute(name)
        return remove(folder, name)

    def before_windows_remove(folder, name, **options):
        substitute(name)
        return windows_remove(folder, name, **options)

    def before_move(source, name, target, new_name):
        substitute(name)
        return rename(source, name, target, new_name)

    with mock.patch.object(cf, "remove_entry", before_remove), \
            mock.patch.object(anchored_windows.WindowsDirectory, "remove_entry", before_windows_remove), \
            mock.patch.object(exclusive_rename, "rename", before_move):
        stage.close()
    if not changed or not moved.is_dir() or not os.path.samestat(original, moved.stat()):
        return False
    stage.path.mkdir(exist_ok=True)
    return (stage.cleanup_error is not None and not _confined_staging_write_allowed(moved)
            and not _confined_staging_write_allowed(stage.path))


@case
def file_browser_publishes_the_confirmed_name():
    from qa_operator import stand_in
    from angelo_agent import engine_export_files, owned_paths
    from angelo_agent.engine_export_ui import ANGELO_OT_engine_export

    def write(_window, path, request):
        scratch = Path(path)
        assert scratch.suffix == "." + request["format"].lower(), scratch.name
        scratch.write_bytes(b"verified copy")
        with engine_export_files.witness_readback(path, scratch.stat().st_size):
            pass
        return {"verdict": "clean"}

    lstat = os.lstat

    def case_insensitive_lookup(path):
        path = Path(path)
        if path.parent == parent:
            for name in existing:
                if path.name.casefold() == name.casefold():
                    return lstat(parent / name)
        return lstat(path)

    context = SimpleNamespace(window=None)
    names = (
        ("crate.glb", "crate.glb.fbx", "UNITY", "FBX", ("crate.glb", "crate.fbx"), False),
        ("crate.glb", "crate.glb.fbx", "UNITY", "AUTO", ("crate.glb", "CRATE.FBX"), True),
        ("sail.fbx", None, "GODOT", "GLB", ("sail.fbx", "sail.glb", "sail.fbx.glb"), False),
        ("mast", None, "UNITY", "AUTO", ("mast.fbx",), False),
        ("hull", "hull.fbx", "UNITY", "FBX", (), False),
        ("Pôle nord.pose.FbX", "Pôle nord.pose.glb", "GODOT", "GLB", ("Pôle nord.pose.FbX",), False),
        ("Toit.v2.GlB", "Toit.v2.GlB", "GODOT", "AUTO", ("Toit.v2.GlB",), False),
        (".fbx", ".fbx", "UNITY", "FBX", (".fbx", ".fbx.fbx"), False),
        (".FBX", ".FBX", "UNITY", "FBX", (".FBX", ".fbx.fbx"), False),
        ("a.fbx.fbx", "a.fbx.fbx", "UNITY", "FBX", ("a.fbx.fbx",), False),
        (".glb", ".glb", "GODOT", "GLB", (".glb",), False),
    )
    with mock.patch.object(engine_export, "export", side_effect=write):
        for index, (selected, expected, target, fmt, existing, case_insensitive) in enumerate(names):
            parent = WORK.resolve() / "picker.v2" / str(index)
            parent.mkdir(parents=True)
            contents = {name: ("prior " + name).encode() for name in existing}
            for name, payload in contents.items():
                (parent / name).write_bytes(payload)
            identities = {name: (parent / name).stat() for name in existing}
            operator = stand_in(ANGELO_OT_engine_export, filepath=str(parent / selected), target=target,
                                file_format=fmt, selection_only=False, report=mock.Mock())
            lookup = mock.patch.object(os, "lstat", case_insensitive_lookup) if case_insensitive else nullcontext()
            with lookup:
                changed = operator.check(context)
            with owned_paths.vouched_during([operator.filepath], folder=False):
                outcome = operator.execute(context)
            if expected is not None:
                contents[expected] = b"verified copy"
            assert {path.name: path.read_bytes() for path in parent.iterdir()} == contents, selected
            assert all(os.path.samestat(info, (parent / name).stat()) for name, info in identities.items()), selected
            assert outcome == ({'FINISHED'} if expected else {'CANCELLED'}), operator.report.call_args_list
            assert operator.filepath == str(parent / (expected or selected)), (selected, operator.filepath)
            assert changed == (expected is not None and expected != selected), selected
    return True


@case
def file_browser_exports_keyboard_selection_without_another_check():
    from qa_operator import stand_in
    from angelo_agent import owned_paths
    from angelo_agent.engine_export_ui import ANGELO_OT_engine_export

    fresh()
    bpy.ops.mesh.primitive_cube_add()
    root = WORK.resolve() / "picker-keyboard"
    root.mkdir()
    context = SimpleNamespace(window=None)

    cases = (("UNITY", "draft.fbx", "Building 20.FBX", b"Kaydara FBX Binary"),
             ("GODOT", "awning.glb", "Pôle Nord.v2.GlB", b"glTF"))
    for target, initial_name, chosen_name, header in cases:
        initial, chosen = root / initial_name, root / chosen_name
        initial.write_bytes(b"first selection")
        chosen.write_bytes(b"previous export")
        picked = chosen.stat()
        operator = stand_in(ANGELO_OT_engine_export, filepath=str(initial), target=target, file_format="AUTO",
                            selection_only=False, report=mock.Mock())
        assert not operator.check(context)
        # Walking the file list can update filepath without running check().
        operator.filepath = str(chosen)
        with owned_paths.vouched_during([operator.filepath], folder=False):
            assert operator.execute(context) == {'FINISHED'}, operator.report.call_args_list
        assert chosen.read_bytes().startswith(header), chosen_name
        assert os.path.samestat(picked, chosen.stat()), chosen_name
        assert initial.read_bytes() == b"first selection", initial_name
    return True


report = {"success": bool(checks) and all(checks.values()), "checks": checks, "details": details}
(OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
print("ANGELO_ENGINE_EXPORT", json.dumps({"success": report["success"], "checks": checks}))
