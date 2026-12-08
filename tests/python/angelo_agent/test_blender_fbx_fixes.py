# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""FBX fixes to existing behaviour, in Blender (doc/angelo/fbx_io.rst), on scenes built here:

* no exported file names the folder of the .blend it came from: FBX (any path mode; Strip Path writes image file
  names only), Alembic, glTF, USD, OBJ, PLY and STL;
* Angelo's own FBX import reads an ASCII FBX (the native importer) and a binary one (the Python importer);
* the native importer's bones point at their children by default, and turning them changes nothing else: the
  skinned mesh, every posed bone and an object parented to a bone stay where they are at every sampled frame;
* the Python importer no longer connects a bone the file moves away from its parent's tail (a crest on a neck);
* Takes by Action Slot: one action animating several objects is one take with all of them, and another object's own
  action is its own take, never written onto the others (All Actions alone writes a take per object and action);
* a one-take FBX profile (Unity's) that would cut an animation at the scene's frame range is found, and its typed
  fix through ``angelo_engine_fix`` widens the range so the take holds all of it.

Background, local only; writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import io
import json
import math
import re
import tempfile
import traceback
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import addon_utils
import bpy
from mathutils import Vector

try:
    from angelo_agent import engine_check_host, engine_preflight, program_undo
except ImportError:   # A stock Blender run from the checkout.
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
    from angelo_agent import engine_check_host, engine_preflight, program_undo

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-fbx-fixes-qa"))
OUT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="angelo-fbx-fixes-"))
checks, details = {}, {}
HISTORY = program_undo.keep_background_document()


def case(function):
    try:
        checks[function.__name__] = bool(function())
    except Exception:   # noqa: BLE001 - a crashed case is a failed case, with its traceback in the report.
        checks[function.__name__] = False
        details[function.__name__] = traceback.format_exc()[-1500:]
    return function


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    program_undo.keep_background_document()
    for module in ("io_scene_fbx", "io_scene_gltf2"):
        addon_utils.enable(module, default_set=False, persistent=False)


def triangle(name, x=0.0):
    obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    obj.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    bpy.context.scene.collection.objects.link(obj)
    obj.location.x = x
    return obj


def character():
    """A small skinned character: hips with a spine chain and two legs, a hand with a fingertip whose clip moves it
    away from its parent, a neck with a crest the clip moves the same way, a glove and a hat skinned to them, a
    prop parented to the hand bone, one clip."""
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
             ("Leg.R", "Hips", (-0.1, 0, 1.0), (-0.1, 0, 0.5)),
             # A crest at the tail of a vertical neck: on an axis-aligned chain the Python importer sees the
             # parent's tail touch the child's head exactly, the case where it connected them.
             ("Neck", "Chest", (0, 0, 1.6), (0, 0, 1.75)), ("Crest", "Neck", (0, 0, 1.75), (0, 0, 1.85)))
    made = {}
    for name, parent, head, tail in bones:
        edit = data.edit_bones.new(name)
        edit.head, edit.tail = head, tail
        if parent:
            edit.parent = made[parent]
            edit.use_connect = ((Vector(made[parent].tail) - Vector(head)).length < 1e-6
                                and name not in {"Finger", "Crest"})
        made[name] = edit
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh = bpy.data.meshes.new("Body")
    verts, faces = [], []
    for ring in range(9):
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
    # A glove skinned to the hand and the fingertip: a skinned bone has a bind pose in the file, the one the Python
    # importer builds the skeleton from, so the fingertip's moved offset is the file's to keep.
    glove = bpy.data.objects.new("Glove", bpy.data.meshes.new("Glove"))
    glove.data.from_pydata([(0.45, -0.03, 1.6), (0.55, -0.03, 1.6), (0.5, 0.03, 1.6), (0.58, 0.0, 1.6)], [],
                           [(0, 1, 2), (1, 3, 2)])
    scene.collection.objects.link(glove)
    glove.parent = rig
    glove.modifiers.new("Armature", "ARMATURE").object = rig
    glove.vertex_groups.new(name="Hand").add([0, 1, 2], 1.0, "REPLACE")
    glove.vertex_groups.new(name="Finger").add([3], 1.0, "REPLACE")
    hat = bpy.data.objects.new("Hat", bpy.data.meshes.new("Hat"))
    hat.data.from_pydata([(-0.05, 0, 1.7), (0.05, 0, 1.7), (0, 0.05, 1.7), (0, 0, 1.8)], [], [(0, 1, 2), (1, 3, 2)])
    scene.collection.objects.link(hat)
    hat.parent = rig
    hat.modifiers.new("Armature", "ARMATURE").object = rig
    hat.vertex_groups.new(name="Neck").add([0, 1, 2], 1.0, "REPLACE")
    hat.vertex_groups.new(name="Crest").add([3], 1.0, "REPLACE")
    prop = bpy.data.objects.new("Sword", bpy.data.meshes.new("Sword"))
    prop.data.from_pydata([(0, 0, 0), (0.05, 0, 0), (0, 0.6, 0)], [], [(0, 1, 2)])
    scene.collection.objects.link(prop)
    prop.parent, prop.parent_type, prop.parent_bone = rig, "BONE", "Hand"
    action = bpy.data.actions.new("Walk")
    rig.animation_data_create().action = action
    for frame, sign in ((1, 1), (11, -1), (21, 1)):
        for bone in ("Arm", "Leg.L", "Spine"):
            pose = rig.pose.bones[bone]
            pose.rotation_mode = "XYZ"
            pose.rotation_euler = (0.3 * sign, 0, 0.18 * sign)
            pose.keyframe_insert("rotation_euler", frame=frame)
        for tip in ("Finger", "Crest"):   # The tips move: translated, unconnected bones.
            pose = rig.pose.bones[tip]
            pose.location = (0.02 * sign, 0.01, 0.015 * sign)
            pose.keyframe_insert("location", frame=frame)
    scene.frame_start, scene.frame_end = 1, 21
    return rig, body, prop


def world_state(frames):
    """{frame: {name: points}}: every mesh's evaluated vertices, every posed bone's head, every origin."""
    scene, out = bpy.context.scene, {}
    for frame in frames:
        scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        here = {}
        for obj in scene.objects:
            here["@" + obj.name.split(".")[0]] = [tuple(obj.matrix_world.translation)]
            if obj.type == "MESH":
                evaluated = obj.evaluated_get(graph)
                data = evaluated.to_mesh()
                here[obj.name.split(".")[0]] = [tuple(obj.matrix_world @ v.co) for v in data.vertices]
                evaluated.to_mesh_clear()
            elif obj.type == "ARMATURE":
                here[obj.name.split(".")[0]] = [tuple(obj.matrix_world @ pb.head) for pb in obj.pose.bones]
        out[frame] = here
    return out


def largest_gap(a, b):
    worst = 0.0
    for frame, objects in a.items():
        for name, points in objects.items():
            other = b[frame].get(name)
            if other is None or len(other) != len(points):
                return math.inf
            worst = max([worst] + [math.dist(p, q) for p, q in zip(points, other)])
    return worst


def pointing():
    """(bones with children elsewhere, how many point within 25 degrees of them)."""
    rig = next(obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE")
    total = good = 0
    for bone in rig.data.bones:
        heads = [c.head_local for c in bone.children if (c.head_local - bone.head_local).length > 1e-6]
        if heads:
            target = sum(heads, Vector()) / len(heads) - bone.head_local
            total += 1
            good += (bone.tail_local - bone.head_local).normalized().dot(target.normalized()) > math.cos(0.436)
    return total, good


def take_names(path):
    """The take (AnimationStack) names of a binary FBX: each is stored as "<name>\\x00\\x01AnimStack"."""
    return sorted({match.decode("utf-8") for match in re.findall(rb"([\x20-\x7e]+)\x00\x01AnimStack",
                                                                    path.read_bytes())})


@case
def no_export_names_the_blend_folder():
    fresh()
    folder = WORK / "private-project-folder"
    folder.mkdir()
    bpy.ops.wm.save_as_mainfile(filepath=str(folder / "hero.blend"))
    character()
    triangle("Crate", 2.0)
    bpy.ops.wm.save_mainfile()
    needle = str(folder).encode()
    written = {}
    exports = {
        "fbx": lambda path: bpy.ops.export_scene.fbx(filepath=path),
        "fbx_strip": lambda path: bpy.ops.export_scene.fbx(filepath=path, path_mode="STRIP"),
        "abc": lambda path: bpy.ops.wm.alembic_export(filepath=path),
        "glb": lambda path: bpy.ops.export_scene.gltf(filepath=path, export_format="GLB"),
        "usda": lambda path: bpy.ops.wm.usd_export(filepath=path),
        "obj": lambda path: bpy.ops.wm.obj_export(filepath=path),
        "ply": lambda path: bpy.ops.wm.ply_export(filepath=path, ascii_format=True),
        "stl": lambda path: bpy.ops.wm.stl_export(filepath=path, ascii_format=True),
    }
    out = WORK / "exports"
    out.mkdir()
    for name, run in exports.items():
        suffix = name.split("_")[0]
        path = out / ("hero-%s.%s" % (name, suffix))
        run(str(path))
        data = b"".join(item.read_bytes() for item in out.glob(path.stem + "*"))   # .obj with its .mtl.
        written[name] = {"bytes": len(data), "names_folder": needle in data}
    details["exports"] = written
    return all(item["bytes"] and not item["names_folder"] for item in written.values())


@case
def strip_path_writes_image_file_names_only():
    fresh()
    folder = WORK / "textures-here"
    folder.mkdir()
    image = bpy.data.images.new("Paint", 4, 4)
    image.filepath_raw = str(folder / "paint.png")
    image.file_format = "PNG"
    image.save()
    material = bpy.data.materials.new("Painted")
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    material.node_tree.links.new(node.outputs[0], material.node_tree.nodes["Principled BSDF"].inputs[0])
    triangle("Canvas").data.materials.append(material)
    path = WORK / "strip.fbx"
    bpy.ops.export_scene.fbx(filepath=str(path), path_mode="STRIP")
    data = path.read_bytes()
    # Neither the image's folder nor the export's (Strip Path wrote the export folder before the name).
    details["strip"] = {"names_folder": str(WORK).encode() in data, "names_file": b"paint.png" in data}
    return b"paint.png" in data and str(WORK).encode() not in data


ASCII_FBX = """; FBX 7.3.0 project file
FBXHeaderExtension:  {
\tFBXHeaderVersion: 1003
\tFBXVersion: 7300
}
Definitions:  {
\tVersion: 100
\tCount: 1
\tObjectType: "Model" {
\t\tCount: 1
\t}
}
Objects:  {
\tModel: 1000, "Model::AsciiMarker", "Null" {
\t\tVersion: 232
\t\tProperties70:  {
\t\t\tP: "Lcl Translation", "Lcl Translation", "", "A",1,2,3
\t\t}
\t}
}
Connections:  {
\tC: "OO",1000,0
}
"""


@case
def angelo_fbx_import_reads_ascii_and_binary():
    from angelo_agent import fbx_import
    fresh()
    ascii_path = WORK / "marker-ascii.fbx"
    ascii_path.write_text(ASCII_FBX, encoding="utf-8")
    ascii_result = fbx_import.import_fbx(ascii_path, textures="EMBEDDED")
    marker = bpy.data.objects.get("AsciiMarker")
    fresh()
    triangle("BinaryMarker")
    binary_path = WORK / "marker-binary.fbx"
    bpy.ops.export_scene.fbx(filepath=str(binary_path))
    fresh()
    binary_result = fbx_import.import_fbx(binary_path, textures="EMBEDDED")
    details["route"] = {"ascii": sorted(ascii_result), "ascii_object": marker is not None,
                        "binary": sorted(binary_result), "binary_object": "BinaryMarker" in bpy.data.objects,
                        "importers": [fbx_import.importer_for(ascii_path), fbx_import.importer_for(binary_path)]}
    return (ascii_result == {"FINISHED"} and binary_result == {"FINISHED"}
            and marker is not None and "BinaryMarker" in bpy.data.objects
            and details["route"]["importers"] == ["NATIVE", "PYTHON"])


@case
def native_import_reads_a_late_version_comment_without_a_suffix_hint():
    from angelo_agent import fbx_import

    fresh()
    path = WORK / "marker.asset"
    body = ASCII_FBX[ASCII_FBX.index('Definitions:'):]
    path.write_text('\ufeff' + ' \t\n' * 6000 + ';FBX 7.3.0 project file\n' + body, encoding='utf-8')
    assert fbx_import.header_version(path) == ('ascii', 7300)
    assert fbx_import.import_fbx(path, textures='EMBEDDED') == {'FINISHED'}
    return 'AsciiMarker' in bpy.context.scene.objects


@case
def native_import_points_bones_at_children_and_changes_nothing_else():
    fresh()
    character()
    joints_x = WORK / "joints_x.fbx"   # Joints along X, as Maya and 3ds Max write them.
    bpy.ops.export_scene.fbx(filepath=str(joints_x), primary_bone_axis="X", secondary_bone_axis="-Y",
                             add_leaf_bones=False, bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False)
    frames = (1, 6, 11, 16, 21)
    fresh()
    bpy.ops.wm.fbx_import(filepath=str(joints_x), bone_orientation="NODE")
    node_pointing, node = pointing(), world_state(frames)
    fresh()
    bpy.ops.wm.fbx_import(filepath=str(joints_x))   # The default.
    default_pointing, default = pointing(), world_state(frames)
    gap = largest_gap(node, default)
    details["orientation"] = {"node": node_pointing, "default": default_pointing, "gap": gap}
    return (node_pointing[1] < node_pointing[0] // 2 and default_pointing[0] == default_pointing[1]
            and gap < 1e-5)


@case
def python_importer_keeps_a_moved_tip():
    fresh()
    character()
    path = WORK / "finger.fbx"
    bpy.ops.export_scene.fbx(filepath=str(path), add_leaf_bones=False, bake_anim_use_all_actions=False,
                             bake_anim_use_nla_strips=False)
    frames = (1, 11)
    source = world_state(frames)
    fresh()
    bpy.ops.import_scene.fbx(filepath=str(path))
    rig = next(obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE")
    # Blender's scene take keys frame f at f / fps and its importers read t = 0 as frame 1: compared clip-relative.
    shift = round(rig.animation_data.action.frame_range[0]) - 1
    arrived = {frame: state for frame, state in zip(frames, world_state([f + shift for f in frames]).values())}
    gap = largest_gap({f: {"Armature": s["Armature"]} for f, s in source.items()},
                      {f: {"Armature": s["Armature"]} for f, s in arrived.items()})
    connected = {name: rig.data.bones[name].use_connect for name in ("Finger", "Crest")}
    details["tips"] = {"connected": connected, "gap": gap}
    return not any(connected.values()) and gap < 1e-4


def write_joint_tree(path, joints, *, legacy=False, object_prefix=0):
    """Write simple joints in parent order. Each name has a parent name and a local offset."""
    version = 6100 if legacy else 7400
    heading = "6.1.0" if legacy else "7.4.0"
    objects, links = [], []
    refs = {None: '"Model::Scene"' if legacy else 0}
    for index, (name, parent, offset, scale) in enumerate(joints, 1):
        label = f'"Model::{name}"'
        ref = label if legacy else index
        refs[name] = ref
        kind = "Null" if index <= object_prefix else "LimbNode"
        xyz = ",".join(map(str, offset))
        scales = ",".join(map(str, scale))
        if legacy:
            objects.append(f'''Model: {label}, "{kind}" {{
                Properties60: {{
                    Property: "Lcl Translation", "Lcl Translation", "A",{xyz}
                    Property: "Lcl Scaling", "Lcl Scaling", "A",{scales}
                }}
            }}''')
            links.append(f'Connect: "OO",{ref},{refs[parent]}')
        else:
            attribute = 10000 + index
            objects.append(f'''Model: {ref}, {label}, "{kind}" {{
                Properties70: {{
                    P: "Lcl Translation", "Lcl Translation", "", "A",{xyz}
                    P: "Lcl Scaling", "Lcl Scaling", "", "A",{scales}
                }}
            }}
            ''')
            if kind == "LimbNode":
                objects.append(f'''NodeAttribute: {attribute}, "NodeAttribute::{name}", "LimbNode" {{
                    TypeFlags: "Skeleton"
                }}''')
                links.append(f'C: "OO",{attribute},{ref}')
            links.append(f'C: "OO",{ref},{refs[parent]}')
    path.write_text(
        f"; FBX {heading} project file\n"
        f"FBXHeaderExtension: {{\n FBXHeaderVersion: 1003\n FBXVersion: {version}\n}}\n"
        "Objects: {\n" + "\n".join(objects) + "\n}\n"
        "Connections: {\n" + "\n".join(links) + "\n}\n",
        encoding="utf-8",
    )


def rig_in_scene():
    rigs = [obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE"]
    assert len(rigs) == 1, [obj.name for obj in rigs]
    return rigs[0]


def joint_chain(count, axis=(1, 0, 0)):
    return [(f"Joint{i}", f"Joint{i - 1}" if i else None, axis, (1, 1, 1)) for i in range(count)]


def expect_depth_error(operator, path):
    try:
        operator(filepath=str(path))
    except RuntimeError as exc:
        assert "depth limit" in str(exc), str(exc)
    else:
        raise AssertionError("Expected the import depth report")
    assert not bpy.context.scene.objects
    assert not bpy.data.armatures


@case
def native_joint_hierarchy_has_a_depth_limit():
    for legacy in (False, True):
        fresh()
        accepted = WORK / f"joint-limit-{legacy}.fbx"
        write_joint_tree(accepted, joint_chain(128), legacy=legacy)
        assert bpy.ops.wm.fbx_import(filepath=str(accepted)) == {"FINISHED"}
        assert len(rig_in_scene().data.bones) == 128

        fresh()
        refused = WORK / f"joint-limit-next-{legacy}.fbx"
        write_joint_tree(refused, joint_chain(129), legacy=legacy)
        expect_depth_error(bpy.ops.wm.fbx_import, refused)
    return True


@case
def native_depth_limit_with_objects_above_bones():
    fresh()
    # The ancestor walk remains on the stack during bone creation inside the deepest object.
    path = WORK / "assembly-depth-128.fbx"
    write_joint_tree(path, joint_chain(128, axis=(0, 1, 0)), object_prefix=64)
    assert bpy.ops.wm.fbx_import(filepath=str(path), bone_orientation="CHILDREN") == {"FINISHED"}
    rig = rig_in_scene()
    assert len(rig.data.bones) == 64
    last = rig.data.bones['Joint127']
    while last.parent is not None:
        last = last.parent
    assert last.name == 'Joint64'
    ancestors = 0
    parent = rig.parent
    while parent is not None:
        ancestors += 1
        parent = parent.parent
    details["mixed_depth"] = {"bones": len(rig.data.bones), "armature_ancestors": ancestors}
    return ancestors == 63


def write_empty_binary(path, *, detached=False):
    from io_scene_fbx import encode_bin

    def child(parent, name):
        result = encode_bin.FBXElem(name)
        parent.elems.append(result)
        return result

    root = encode_bin.FBXElem(b"")
    child(child(root, b"GlobalSettings"), b"Properties70")
    child(root, b"FileId").add_bytes(bytes(16))
    child(root, b"CreationTime").add_string(b"")
    nodes = child(root, b"Objects")
    child(root, b"Connections")
    material = child(nodes, b"Material")
    material.add_int64(1)
    material.add_string(b"Unassigned\x00\x01Material")
    material.add_string(b"")
    if detached:
        model = child(nodes, b"Model")
        model.add_int64(2)
        model.add_string(b"Unlinked\x00\x01Model")
        model.add_string(b"Null")
    encode_bin.write(str(path), root, 7500)


@case
def empty_import_keeps_the_edit_session():
    fresh()
    path = WORK / "unassigned-surface.fbx"
    detached = WORK / "detached-model.fbx"
    write_empty_binary(path)
    write_empty_binary(detached, detached=True)
    marker = triangle("Working Mesh")
    bpy.context.view_layer.objects.active = marker
    marker.select_set(True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 37, 1.25
    scene.frame_set(9, subframe=0.5)
    bpy.ops.object.mode_set(mode="EDIT")

    def state():
        return (scene.render.fps, scene.render.fps_base, scene.frame_current_final,
                bpy.context.mode, bpy.context.view_layer.objects.active, tuple(bpy.context.selected_objects),
                tuple(bpy.data.objects), tuple(bpy.data.materials), tuple(bpy.data.images))

    before = state()
    for operator, file in ((bpy.ops.wm.fbx_import, path), (bpy.ops.import_scene.fbx, path),
                           (bpy.ops.import_scene.fbx, detached)):
        assert operator(filepath=str(file)) == {"CANCELLED"}
        assert state() == before
    return True


@case
def native_file_failures_report_the_basename():
    fresh()
    folder = WORK / "import-fixtures"
    folder.mkdir()
    unreadable, malformed = folder / "unavailable.fbx", folder / "description.fbx"
    malformed.write_bytes(b"This is not a model file.\n")
    for path, report in ((unreadable, "Cannot open file"), (malformed, f"Cannot import file '{malformed.name}': '")):
        try:
            bpy.ops.wm.fbx_import(filepath=str(path))
        except RuntimeError as error:
            # A parse failure names ufbx's fixed reason after the basename, as Blender's wording does.
            assert report in str(error) and path.name in str(error), str(error)
            if path == malformed:
                assert re.search(r"Cannot import file '[^']+': '[^']+'", str(error)), str(error)
            assert str(path.parent) not in str(error), str(error)
        else:
            raise AssertionError("Expected an import failure report")
    return True


@case
def python_file_failures_report_the_basename_and_a_fixed_reason():
    from io_scene_fbx import encode_bin

    fresh()
    folder = WORK / "python-import-fixtures"
    folder.mkdir()
    missing, malformed, ascii_file = (folder / name for name in ("unavailable.fbx", "damaged.fbx", "text.fbx"))
    malformed.write_bytes(b"\xff damaged file")
    ascii_file.write_text("; FBX 7.4.0 project file\nObjects: {}\n", encoding="utf-8")
    failures = [(missing, "FBX Import: Cannot open file", "FileNotFoundError"),
                (malformed, "FBX Import: Cannot import file", "Invalid header"),
                (ascii_file, "ASCII FBX files are not supported", None)]

    required = (b"GlobalSettings", b"Objects", b"Connections")
    for absent in required:
        root = encode_bin.FBXElem(b"")
        file_id = encode_bin.FBXElem(b"FileId")
        file_id.add_bytes(bytes(16))
        creation_time = encode_bin.FBXElem(b"CreationTime")
        creation_time.add_string(b"")
        root.elems.extend((file_id, creation_time))
        for kind in required:
            if kind != absent:
                element = encode_bin.FBXElem(kind)
                if kind == b"GlobalSettings":
                    element.elems.append(encode_bin.FBXElem(b"Properties70"))
                root.elems.append(element)
        name = absent.decode("ascii")
        path = folder / f"without-{name}.fbx"
        encode_bin.write(str(path), root, 7500)
        failures.append((path, f"No '{name}' found in file", None))

    for path, reason, diagnostic in failures:
        with redirect_stderr(io.StringIO()) as console:
            try:
                bpy.ops.import_scene.fbx(filepath=str(path))
            except RuntimeError as error:
                message = str(error)
                assert reason in message and path.name in message, message
                assert folder.name not in message, message
                if diagnostic:
                    assert diagnostic not in message, message
                    assert diagnostic in console.getvalue(), console.getvalue()
            else:
                raise AssertionError("Expected an import failure report")
    return True


@case
def python_reports_a_hierarchy_beyond_its_recursion_limit():
    from io_scene_fbx import encode_bin

    fresh()
    root = encode_bin.FBXElem(b"")
    def element(parent, name):
        node = encode_bin.FBXElem(name)
        parent.elems.append(node)
        return node

    settings = element(root, b"GlobalSettings")
    element(settings, b"Properties70")
    element(root, b"FileId").add_bytes(bytes(16))
    element(root, b"CreationTime").add_string(b"")
    objects = element(root, b"Objects")
    connections = element(root, b"Connections")
    for index in range(1, sys.getrecursionlimit() + 16):
        model = element(objects, b"Model")
        model.add_int64(index)
        model.add_string(f"Empty{index}\x00\x01Model".encode())
        model.add_string(b"Null")
        link = element(connections, b"C")
        link.add_string(b"OO")
        link.add_int64(index)
        link.add_int64(index - 1)
    path = WORK / "deep-models.fbx"
    encode_bin.write(str(path), root, 7500)
    expect_depth_error(bpy.ops.import_scene.fbx, path)
    return True


def matrix_gap(a, b):
    return max(abs(a[row][col] - b[row][col]) for row in range(3) for col in range(3))


@case
def a_later_sibling_continues_its_parents_axis_turn():
    for legacy, axis in ((False, (1, 0, 0)), (True, (0, 0, -1))):
        path = WORK / f"branching-joints-{legacy}.fbx"
        joints = joint_chain(80, axis) + [
            ("End", "Joint0", axis, (1, 1, 1)),
            ("Socket", "Joint0", axis, (1, 1, 1)),
            ("SocketTip", "Socket", (0, 0, 0), (1, 1, 1)),
        ]
        write_joint_tree(path, joints, legacy=legacy)

        def frames(orientation):
            fresh()
            assert bpy.ops.wm.fbx_import(filepath=str(path), bone_orientation=orientation) == {"FINISHED"}
            bones = rig_in_scene().data.bones
            assert bones["Joint0"].children[0].name == "Joint1"
            return {bone.name: bone.matrix_local.to_3x3() for bone in bones}

        original, turned = frames("NODE"), frames("CHILDREN")
        assert sum(matrix_gap(original[name], turned[name]) > 0.1 for name in original) >= 64
        parent_turn = original["Joint0"].inverted() @ turned["Joint0"]
        for name in ("End", "Socket"):
            assert matrix_gap(turned[name], original[name] @ parent_turn) < 1e-5, name
    return True


@case
def a_joint_with_unusable_axes_uses_its_parents_frame():
    fresh()
    path = WORK / "joint-frame.fbx"
    write_joint_tree(path, joint_chain(2) + [("Flat", "Joint1", (1, 0, 0), (0, 1, 1))])
    assert bpy.ops.wm.fbx_import(filepath=str(path), bone_orientation="CHILDREN") == {"FINISHED"}
    bones = rig_in_scene().data.bones
    parent, child = bones["Joint1"], bones["Flat"]
    assert child.parent == parent and child.length > 0
    assert all(math.isfinite(value) for point in (child.head_local, child.tail_local) for value in point)
    return matrix_gap(child.matrix_local, parent.matrix_local) < 1e-5 and not child.use_connect


_MODEL_UNITS = '''GlobalSettings: {
    Properties70: {
        P: "UnitScaleFactor", "double", "Number", "",100.0
        P: "UpAxis", "int", "Integer", "",2
        P: "UpAxisSign", "int", "Integer", "",1
        P: "FrontAxis", "int", "Integer", "",1
        P: "FrontAxisSign", "int", "Integer", "",-1
        P: "CoordAxis", "int", "Integer", "",0
        P: "CoordAxisSign", "int", "Integer", "",1
    }
}
'''


def with_joint_bind(path, bind_scale, *, objects='', links=''):
    """Bind the first model in a modern joint fixture, with optional additional scene data."""
    bind = f'''Pose: 20001, "Pose::Bind", "BindPose" {{
    Type: "BindPose"
    NbPoseNodes: 1
    PoseNode: {{ Node: 1 Matrix: *16 {{ a: {bind_scale},0,0,0, 0,{bind_scale},0,0,
                                       0,0,{bind_scale},0, 0,0,0,1 }} }}
}}
'''
    text = path.read_text(encoding='utf-8')
    text = text.replace('Objects: {', 'Objects: {\n' + bind + objects, 1)
    text = text.replace('Connections: {', 'Connections: {\n' + links, 1)
    path.write_text(text + _MODEL_UNITS, encoding='utf-8')


@case
def native_pose_keeps_bind_when_the_result_is_unusable():
    for suffix, bind, pose in (('range', 1e-10, 1e30), ('decomposition', 1e-5, 1e18)):
        fresh()
        path = WORK / f'joint-pose-{suffix}.fbx'
        write_joint_tree(path, [('Spindle', None, (0, 0, 0), (pose, pose, pose))])
        with_joint_bind(path, bind)
        assert bpy.ops.wm.fbx_import(filepath=str(path), bone_orientation='NODE', use_anim=False) == {'FINISHED'}
        joint = rig_in_scene().pose.bones['Spindle']
        assert tuple(joint.location) == (0, 0, 0) and tuple(joint.scale) == (1, 1, 1)
        assert tuple(joint.rotation_quaternion) == (1, 0, 0, 0)
        assert all(math.isfinite(value) for row in joint.matrix for value in row)
    return True


def animated_property(target, prop, component, defaults, values, first_id):
    """One property and its three key times, with all unkeyed components declared."""
    node, curve = first_id, first_id + 1
    settings = '\n'.join(f'P: "{name}", "Number", "", "A",{value}' for name, value in defaults.items())
    keys = ','.join(str(value) for value in values)
    assert len(values) == 3
    return f'''AnimationCurveNode: {node}, "AnimCurveNode::{prop}", "" {{
    Properties70: {{ {settings} }}
}}
AnimationCurve: {curve}, "AnimCurve::", "" {{
    KeyTime: *3 {{ a: 0,46186158000,92372316000 }}
    KeyValueFloat: *3 {{ a: {keys} }}
    KeyAttrFlags: *1 {{ a: 4 }}
    KeyAttrDataFloat: *4 {{ a: 0,0,0,0 }}
    KeyAttrRefCount: *1 {{ a: 3 }}
}}
''', f'''C: "OO",{node},30002
C: "OP",{node},{target},"{prop}"
C: "OP",{curve},{node},"{component}"
'''


@case
def native_animation_uses_bind_and_static_values_for_unusable_keys():
    fresh()
    path = WORK / 'animated-assembly.fbx'
    bind = 1e-10
    write_joint_tree(path, [('Rotor', None, (0, 0, 0), (bind, bind, bind))])
    scaling, scale_links = animated_property(1, 'Lcl Scaling', 'd|X', {f'd|{axis}': bind for axis in 'XYZ'},
                                             (2 * bind, 1e30, 3 * bind), 30100)
    material, material_links = animated_property(20002, 'DiffuseColor', 'd|X', {'d|X': 0.25},
                                                  (0.125, 'nan', 0.75), 30200)
    objects = '''Material: 20002, "Material::Paint", "" {
    ShadingModel: "phong"
    Properties70: { P: "DiffuseColor", "Color", "", "A",0.25,0.5,0.75 }
}
AnimationStack: 30001, "AnimStack::Run", "" {}
AnimationLayer: 30002, "AnimLayer::Run", "" {}
'''
    with_joint_bind(path, bind, objects=objects + scaling + material,
                    links='C: "OO",30002,30001\n' + scale_links + material_links)
    assert bpy.ops.wm.fbx_import(filepath=str(path), bone_orientation='NODE') == {'FINISHED'}
    action, = bpy.data.actions
    curves = [curve for layer in action.layers for strip in layer.strips
              for bag in strip.channelbags for curve in bag.fcurves]
    assert curves
    for curve in curves:
        for key in curve.keyframe_points:
            assert all(math.isfinite(value) for point in (key.co, key.handle_left, key.handle_right)
                       for value in point)
    bone = next(curve for curve in curves if curve.data_path == 'pose.bones["Rotor"].scale' and curve.array_index == 0)
    color = next(curve for curve in curves if curve.data_path == 'diffuse_color' and curve.array_index == 0)
    for curve, expected in ((bone, (2, 1, 3)), (color, (0.125, 0.25, 0.75))):
        got = tuple(key.co[1] for key in curve.keyframe_points)
        assert len(got) == len(expected) and all(math.isclose(a, b, abs_tol=1e-5) for a, b in zip(got, expected)), got
    return True


def sliding_joint_rig(skinned=True):
    scene = bpy.context.scene
    data = bpy.data.armatures.new("Rail")
    rig = bpy.data.objects.new("Rail", data)
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for name, parent, head in (("Track", None, (0, 0, 0)), ("Slider", "Track", (0, 1, 0)),
                               ("Stand", None, (2, 0, 0)), ("Peg", "Stand", (2, 1, 0))):
        bone = data.edit_bones.new(name)
        bone.head, bone.tail = head, Vector(head) + Vector((0, 1, 0))
        if parent:
            bone.parent = data.edit_bones[parent]
    bpy.ops.object.mode_set(mode="OBJECT")
    if skinned:
        mesh = triangle("Surface")
        mesh.parent = rig
        mesh.modifiers.new("Skin", "ARMATURE").object = rig
        for bone in ("Track", "Slider", "Stand", "Peg"):
            mesh.vertex_groups.new(name=bone).add([0, 1, 2], 0.25, "REPLACE")

    slider = rig.pose.bones["Slider"]
    for name, travel in (("A Hold", 0.0), ("B Slide", 0.2)):
        rig.animation_data_create().action = bpy.data.actions.new(name)
        for frame, offset in ((1, 0.0), (11, travel)):
            slider.location.x = offset
            slider.keyframe_insert("location", frame=frame)
    scene.frame_start, scene.frame_end = 1, 11
    scene.frame_set(1)
    return rig


@case
def a_child_that_moves_in_a_later_take_keeps_its_translation():
    # Unskinned, no bone has a skin cluster or bind pose: the leaf Slider's rest then comes from its local transform.
    for primary_axis, skinned, imports in (
        ("Y", True, (("PYTHON", {}), ("PYTHON", {"force_connect_children": True}), ("NATIVE", {}))),
        ("X", True, (("NATIVE", {}), ("PYTHON", {"force_connect_children": True}))),
        ("Y", False, (("NATIVE", {}),)),
    ):
        fresh()
        sliding_joint_rig(skinned)
        path = WORK / f"rail-{primary_axis}-{skinned}.fbx"
        bpy.ops.export_scene.fbx(filepath=str(path), add_leaf_bones=False,
                                 primary_bone_axis=primary_axis, secondary_bone_axis="Z",
                                 bake_anim_use_all_actions=True, bake_anim_use_nla_strips=False)
        for importer, options in imports:
            fresh()
            if importer == "NATIVE":
                result = bpy.ops.wm.fbx_import(filepath=str(path), bone_orientation="CHILDREN")
            else:
                result = bpy.ops.import_scene.fbx(filepath=str(path), **options)
            assert result == {"FINISHED"}
            rig = rig_in_scene()
            slider = rig.data.bones["Slider"]
            peg = rig.data.bones["Peg"]
            assert not slider.use_connect, (primary_axis, importer, options)
            assert peg.use_connect and (peg.head_local - peg.parent.tail_local).length < 1e-5
            hold = next(action for action in bpy.data.actions if "A Hold" in action.name)
            slide = next(action for action in bpy.data.actions if "B Slide" in action.name)
            assert rig.animation_data.action == hold and hold != slide
            rig.animation_data.action = slide
            rig.animation_data.action_slot = slide.slots[0]
            pose = rig.pose.bones["Slider"]
            heads = []
            for frame in slide.frame_range:
                bpy.context.scene.frame_set(math.floor(frame), subframe=frame % 1.0)
                heads.append(rig.matrix_world @ pose.head)
            assert abs((heads[1] - heads[0]).length - 0.2) < 1e-4, (primary_axis, importer, heads)
    return True



def stock_connections(rig):
    """Blender 5.3's native importer (v5.3.0 fbx_import_armature.cc) as a model for a rig written by Blender's exporter
    with leaf bones along +Y: each bone keeps its head and +Y axis, its length is the mean distance to its child joints
    (a leaf takes its parent's length, at least 0.01), and a child connects when its head meets that rebuilt tail
    within 1e-4. Each *_end leaf sits at its bone's source tail. Rotation and scale poses move a child's head and its
    parent's tail together, so the rest test decides the current-pose test too. Returns (connections, tails)."""
    bones = rig.data.bones
    heads, axes, kids = {}, {}, {}
    for bone in bones:
        heads[bone.name] = bone.head_local.copy()
        axes[bone.name] = (bone.tail_local - bone.head_local).normalized()
        kids[bone.name] = [child.name for child in bone.children]
        if not bone.children:
            leaf = bone.name + "_end"
            heads[leaf], axes[leaf], kids[leaf] = bone.tail_local.copy(), axes[bone.name], []
            kids[bone.name] = [leaf]
    parents = {child: name for name, children in kids.items() for child in children}
    lengths = {}

    def length(name):
        if name not in lengths:
            children = kids[name]
            if children:
                size = sum((heads[child] - heads[name]).length for child in children) / len(children)
            else:
                size = length(parents[name])
            lengths[name] = max(size, 0.01)
        return lengths[name]

    tails = {name: heads[name] + axes[name] * length(name) for name in heads}
    connections = {name: name in parents and (heads[name] - tails[parents[name]]).length < 1e-4 for name in heads}
    return connections, tails


def biped_rig(name):
    scene = bpy.context.scene
    data = bpy.data.armatures.new(name)
    rig = bpy.data.objects.new(name, data)
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    layout = [("Hips", None, (0, 0, 1.0), (0, 0, 1.2), False), ("Spine", "Hips", (0, 0, 1.2), (0, 0.02, 1.5), True),
              ("Chest", "Spine", (0, 0.02, 1.5), (0, 0, 1.75), True),
              ("Neck", "Chest", (0, 0, 1.75), (0, 0, 1.85), True),
              ("Head", "Neck", (0, 0, 1.85), (0, -0.05, 2.05), True),
              # Disconnected in the source but touching the parent's tail: Blender's importer connects it.
              ("Jaw", "Head", (0, -0.05, 2.05), (0, -0.15, 1.98), False)]
    for side, x in (("L", 1), ("R", -1)):
        layout += [(f"Shoulder.{side}", "Chest", (0.05 * x, 0, 1.7), (0.18 * x, 0, 1.7), False),
                   (f"UpperArm.{side}", f"Shoulder.{side}", (0.18 * x, 0, 1.7), (0.45 * x, 0.02, 1.62), True),
                   (f"Forearm.{side}", f"UpperArm.{side}", (0.45 * x, 0.02, 1.62), (0.7 * x, 0, 1.55), True),
                   (f"Hand.{side}", f"Forearm.{side}", (0.7 * x, 0, 1.55), (0.8 * x, 0, 1.52), True),
                   (f"Thigh.{side}", "Hips", (0.1 * x, 0, 0.98), (0.11 * x, 0.02, 0.55), False),
                   (f"Shin.{side}", f"Thigh.{side}", (0.11 * x, 0.02, 0.55), (0.11 * x, 0.04, 0.1), True),
                   (f"Foot.{side}", f"Shin.{side}", (0.11 * x, 0.04, 0.1), (0.11 * x, -0.12, 0.02), True)]
    for bone_name, parent, head, tail, connect in layout:
        bone = data.edit_bones.new(bone_name)
        bone.head, bone.tail = head, tail
        if parent:
            bone.parent, bone.use_connect = data.edit_bones[parent], connect
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh = triangle(name + " Body")
    mesh.parent = rig
    mesh.modifiers.new("Skin", "ARMATURE").object = rig
    for bone in data.bones:
        mesh.vertex_groups.new(name=bone.name).add([0, 1, 2], 0.05, "REPLACE")
    for pose in rig.pose.bones:
        pose.rotation_mode = "XYZ"
    return rig


@case
def imported_bone_connections_match_blender_on_exported_rigs():
    # Held out from upstream's io_fbx_import files: rigs Blender itself writes, at rest, posed (rotation and a
    # non-uniform scale), rotating in two takes, and on a moved, turned and scaled armature object. No bone translates
    # in a take, so every bone, *_end leaves included, must connect exactly as Blender's own importer connects it.
    def pose_rig(rig):
        for index, pose in enumerate(rig.pose.bones):
            pose.rotation_euler = (0.3 * ((index % 3) - 1), 0.2, -0.15 * (index % 2))
        rig.pose.bones["Chest"].scale = (1.0, 1.3, 0.8)

    def rotating_takes(rig):
        for take, sign in (("Swing", 1.0), ("Sway", -1.0)):
            rig.animation_data_create().action = bpy.data.actions.new(take)
            for frame, angle in ((1, 0.0), (11, 0.6 * sign)):
                for pose in rig.pose.bones:
                    pose.rotation_euler = (angle, 0.0, 0.5 * angle)
                    pose.keyframe_insert("rotation_euler", frame=frame)
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 11
        bpy.context.scene.frame_set(1)

    def placed(rig):
        rig.location, rig.rotation_euler, rig.scale = (2.0, -1.0, 0.5), (0.0, 0.0, 0.8), (0.5, 0.5, 0.5)

    variants = (("rest", ()), ("posed", (pose_rig,)), ("rotating", (rotating_takes,)),
                ("placed-posed", (placed, pose_rig)), ("placed-rotating", (placed, rotating_takes, pose_rig)))
    for label, steps in variants:
        fresh()
        rig = biped_rig("Walker")
        for step in steps:
            step(rig)
        expected, tails = stock_connections(rig)
        # The model's own sanity: rebuilt tails leave Spine and Neck apart from parents with three children at
        # different distances, join a single child (Head after Neck; Jaw touching Head's tail), never an offset one
        # (Shoulder.L), and each *_end leaf.
        assert not expected["Spine"] and not expected["Neck"], (label, expected)
        assert expected["Head"] and expected["Jaw"], (label, expected)
        assert not expected["Shoulder.L"] and expected["Hand.L_end"] and expected["Jaw_end"], (label, expected)
        animated = any(step is rotating_takes for step in steps)
        path = WORK / f"walker-{label}.fbx"
        bpy.ops.export_scene.fbx(filepath=str(path), add_leaf_bones=True, bake_anim=animated,
                                 bake_anim_use_all_actions=animated, bake_anim_use_nla_strips=False)
        fresh()
        assert bpy.ops.wm.fbx_import(filepath=str(path), bone_orientation="NODE") == {"FINISHED"}
        imported = rig_in_scene().data.bones
        got = {bone.name: bone.use_connect for bone in imported}
        assert set(got) == set(expected), (label, sorted(set(got) ^ set(expected)))
        off = sorted(bone.name for bone in imported if (bone.tail_local - tails[bone.name]).length > 1e-4)
        assert not off, (label, "rest tails differ from Blender's rebuilt tails", off)
        wrong = sorted(name for name in got if got[name] != expected[name])
        assert not wrong, (label, [(name, got[name], expected[name]) for name in wrong])
    return True

@case
def leaf_bones_without_a_bind_stay_connected_in_a_posed_or_rotating_rig():
    # Blender writes its *_end leaf bones with no skin cluster, so the native importer builds their rest from the
    # parent's rest and their local transform. The connect check must compare a take's offset with that rest, not
    # with the leaf's current world pose over the parent's bind (a posed or rotating parent moved it away).
    for posed, animated, primary_axis in ((True, False, "Y"), (False, True, "Y"), (True, True, "Y"), (True, True, "X")):
        fresh()
        scene = bpy.context.scene
        data = bpy.data.armatures.new("Arm")
        rig = bpy.data.objects.new("Arm", data)
        scene.collection.objects.link(rig)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for name, parent, head, tail in (("Upper", None, (0, 0, 0), (0, 0, 1.2)),
                                         ("Fore", "Upper", (0, 0, 1.2), (0, 0.7, 2.0)),
                                         ("Hand", "Fore", (0, 0.7, 2.0), (0, 1.1, 2.3))):
            bone = data.edit_bones.new(name)
            bone.head, bone.tail = head, tail
            if parent:
                bone.parent, bone.use_connect = data.edit_bones[parent], True
        bpy.ops.object.mode_set(mode="OBJECT")
        mesh = triangle("Sleeve")
        mesh.parent = rig
        mesh.modifiers.new("Skin", "ARMATURE").object = rig
        for name in ("Upper", "Fore", "Hand"):
            mesh.vertex_groups.new(name=name).add([0, 1, 2], 1.0 / 3.0, "REPLACE")
        for pose in rig.pose.bones:
            pose.rotation_mode = "XYZ"
        if animated:
            rig.animation_data_create().action = bpy.data.actions.new("Wave")
            for frame, angle in ((1, 0.35 if posed else 0.0), (11, 0.9)):
                for pose in rig.pose.bones:
                    pose.rotation_euler = (angle, 0.0, 0.5 * angle)
                    pose.keyframe_insert("rotation_euler", frame=frame)
            scene.frame_start, scene.frame_end = 1, 11
        scene.frame_set(1)
        if posed and not animated:
            for pose, angle in zip(rig.pose.bones, (0.4, -0.7, 0.3)):
                pose.rotation_euler = (angle, 0.2, -angle)
        path = WORK / f"posed-{posed}-animated-{animated}-{primary_axis}.fbx"
        bpy.ops.export_scene.fbx(filepath=str(path), add_leaf_bones=True, bake_anim=animated,
                                 primary_bone_axis=primary_axis,
                                 secondary_bone_axis="Z" if primary_axis == "X" else "X",
                                 bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False)
        label = (posed, animated, primary_axis)
        for orientation in ("NODE", "CHILDREN"):
            fresh()
            assert bpy.ops.wm.fbx_import(filepath=str(path), bone_orientation=orientation) == {"FINISHED"}
            imported = rig_in_scene()
            bones = imported.data.bones
            leaves = [bone for bone in bones if bone.name.endswith("_end")]
            assert len(leaves) == 1, [bone.name for bone in bones]
            if primary_axis == "X" and orientation == "NODE":
                # The joints' +Y is not along the chain, so no head meets its parent's tail: Blender leaves it apart.
                assert not leaves[0].use_connect, (label, orientation)
                continue
            for bone in list(leaves) + [bones["Fore"], bones["Hand"]]:
                assert bone.use_connect, (label, orientation, bone.name)
                assert (bone.head_local - bone.parent.tail_local).length < 1e-4, (label, orientation)
            if animated:
                leaf = imported.pose.bones[leaves[0].name]
                hand = imported.pose.bones[leaf.parent.name]
                start, end = imported.animation_data.action.frame_range
                turns = []
                for frame in (start, end):
                    bpy.context.scene.frame_set(math.floor(frame), subframe=frame % 1.0)
                    assert (leaf.head - hand.tail).length < 1e-4, (label, orientation, frame)
                    turns.append(hand.matrix_basis.to_quaternion())
                assert turns[0].rotation_difference(turns[1]).angle > 0.1, (label, orientation)
                # The keyed start pose (0.35 rad about X and half that about Z) survives the round trip.
                assert (turns[0].angle > 0.2) == posed, (label, orientation, turns[0].angle)
    return True


@case
def takes_by_action_slot_write_one_take_per_clip():
    fresh()
    door, lever, lamp = triangle("Door"), triangle("Lever", 2.0), triangle("Lamp", 4.0)
    opening = bpy.data.actions.new("Open")
    for obj in (door, lever):
        obj.animation_data_create().action = opening
        for frame, angle in ((1, 0.0), (20, 1.2)):
            obj.rotation_euler.z = angle
            obj.keyframe_insert("rotation_euler", frame=frame)
    lamp.animation_data_create().action = bpy.data.actions.new("Blink")
    for frame, z in ((1, 0.0), (10, 0.5)):
        lamp.location.z = z
        lamp.keyframe_insert("location", frame=frame)
    by_slot, every = WORK / "door-slots.fbx", WORK / "door-all.fbx"
    bpy.ops.export_scene.fbx(filepath=str(by_slot), bake_anim_use_all_actions=True, bake_anim_use_nla_strips=False,
                             bake_anim_use_action_slots=True)
    bpy.ops.export_scene.fbx(filepath=str(every), bake_anim_use_all_actions=True, bake_anim_use_nla_strips=False)
    details["takes"] = {"by_slot": take_names(by_slot), "all_actions": take_names(every)}
    return take_names(by_slot) == ["Lamp|Blink", "Open"] and len(take_names(every)) > 2


@case
def a_one_take_profile_cut_is_found_and_fixed():
    fresh()
    bpy.ops.ed.undo_push(message="Original")
    rig, _, _ = character()
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 11   # The clip runs to frame 21.
    found = [item for item in engine_preflight.check(None, "UNITY", "FBX")["findings"]
             if item["code"] == "clip_outside_range"]
    bpy.ops.ed.undo_push(message="Built")
    result = engine_check_host.execute(None, None, "angelo_engine_fix", {
        "target": "UNITY", "format": "FBX", "fixes": [{"code": "clip_outside_range", "subject": rig.name}]})
    after = [item for item in engine_preflight.check(None, "UNITY", "FBX")["findings"]
             if item["code"] == "clip_outside_range"]
    details["range"] = {"found": [(item["subject"], item["fixable"]) for item in found],
                        "fixed": result.get("success"), "range": [scene.frame_start, scene.frame_end],
                        "after": len(after)}
    return (found and found[0]["fixable"] == "fit_scene_range" and result["success"]
            and (scene.frame_start, scene.frame_end) == (1, 21) and not after)


class ActionSlotTakeTests(unittest.TestCase):
    def key_slot(self, owner, action, path, keys, *, slot_name=None):
        action.use_fake_user = True
        data = owner.animation_data_create()
        data.action = action
        slot = data.action_slot = action.slots.new(owner.id_type, slot_name or owner.name)
        parent_path, _, prop = path.rpartition(".")
        parent = owner.path_resolve(parent_path) if parent_path else owner
        for frame, value in keys:
            setattr(parent, prop, value)
            assert owner.keyframe_insert(path, frame=frame), path
        return slot

    def export(self, filename, names):
        path = WORK / filename
        assert bpy.ops.export_scene.fbx(filepath=str(path), bake_anim_use_all_actions=True,
                                       bake_anim_use_nla_strips=False, bake_anim_use_action_slots=True) == {"FINISHED"}
        assert take_names(path) == sorted(names), take_names(path)
        return path

    def read(self, path):
        fresh()
        assert bpy.ops.import_scene.fbx(filepath=str(path)) == {"FINISHED"}

    def assert_keyed(self, owner, path, keys, action=None):
        from io_scene_fbx.export_fbx_bin import action_slot_curves

        if action is None:
            assert owner.animation_data is not None, owner.name
            action = owner.animation_data.action
        assert action is not None, owner.name
        curves = {curve.array_index: curve for curve in action_slot_curves(action, action.slots[0])
                  if curve.data_path == path and curve.keyframe_points}
        (first_frame, first_value), (last_frame, last_value) = keys
        if isinstance(first_value, (int, float)):
            first_value, last_value = (first_value,), (last_value,)
        for index, (start, end) in enumerate(zip(first_value, last_value)):
            assert index in curves, (owner.name, path, index)
            points = curves[index].keyframe_points
            assert len(points) >= 2, (owner.name, path, index)
            assert math.isclose(points[-1].co.x - points[0].co.x, last_frame - first_frame, abs_tol=1e-4)
            assert math.isclose(points[0].co.y, start, abs_tol=1e-5), (owner.name, path, index, points[0].co.y)
            assert math.isclose(points[-1].co.y, end, abs_tol=1e-5), (owner.name, path, index, points[-1].co.y)

    def make_camera(self, name):
        obj = bpy.data.objects.new(name, bpy.data.cameras.new(name + " Data"))
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def make_tweaked_owner(self, *, pending_slot=False):
        obj = triangle("Gantry")
        previous = bpy.data.actions.new("Park")
        previous_slot = self.key_slot(obj, previous, "location", ((2, (3, 5, 7)), (13, (4, -2, 1))),
                                      slot_name="Parked Travel")
        action = bpy.data.actions.new("Traverse")
        keys = ((2, (-2, 1, 4)), (13, (3, -4, 0)))
        slot = None if pending_slot else self.key_slot(obj, action, "location", keys, slot_name="Edited Travel")
        data = obj.animation_data
        track = data.nla_tracks.new()
        strip = track.strips.new(action.name, 7, action)
        if slot is not None:
            strip.action_slot = slot
        strip.use_sync_length = True
        data.action, data.action_slot = previous, previous_slot
        data.nla_tracks.active = track
        strip.select = True
        data.use_tweak_mode = True
        assert data.use_tweak_mode and data.is_property_readonly("action") and data.action == action
        assert data.nla_tracks.active == track and strip.select
        if pending_slot:
            assert strip.action_slot is None and data.action_slot is None
            for frame, value in keys:
                obj.location = value
                assert obj.keyframe_insert("location", frame=data.nla_tweak_strip_time_to_scene(frame))
            assert strip.action_slot is None and data.action_slot is not None
        return obj, track, strip, keys

    def tweak_state(self, obj, track, strip):
        data = obj.animation_data
        return (data, data.action, data.action_slot_handle, data.last_slot_identifier, data.use_nla, data.use_tweak_mode,
                data.action_tweak_storage, data.action_slot_handle_tweak_storage, data.nla_tracks.active,
                tuple(track.strips), strip.active, strip.select, strip.action, strip.action_slot_handle,
                strip.last_slot_identifier, strip.frame_start, strip.frame_end, strip.action_frame_end,
                strip.use_sync_length, tuple(obj.location))

    def test_retained_object_take_after_animation_data_is_cleared(self):
        fresh()
        obj = triangle("Crate")
        action = bpy.data.actions.new("Travel")
        keys = ((1, (0, -1, 2)), (10, (4, 3, -2)))
        slot = self.key_slot(obj, action, "location", keys)
        obj.animation_data_clear()
        obj.location = (7, 8, 9)
        assert slot.name_display == obj.name and obj not in slot.users()
        scene = bpy.context.scene
        scene.frame_set(4, subframe=0.375)
        path = self.export("retained-object.fbx", ["Crate|Travel"])
        assert obj.animation_data is None and tuple(obj.location) == (7, 8, 9)
        assert (scene.frame_current, scene.frame_subframe) == (4, 0.375)
        self.read(path)
        imported = bpy.data.objects["Crate"]
        self.assert_keyed(imported, "location", keys)
        assert len(bpy.data.actions) == 1
        return True

    def test_tweaked_and_parked_slots_export_and_strip_survives(self):
        fresh()
        obj, track, strip, keys = self.make_tweaked_owner()
        triangle("Static Support")
        bpy.context.scene.frame_set(9, subframe=0.25)
        before = self.tweak_state(obj, track, strip)
        path = self.export("tweaked-owner.fbx", ["Gantry|Park", "Gantry|Traverse"])
        assert self.tweak_state(obj, track, strip) == before
        self.read(path)
        action = next(action for action in bpy.data.actions if "Gantry|Traverse" in action.name)
        self.assert_keyed(bpy.data.objects["Gantry"], "location", keys, action=action)
        return True

    def test_export_preserves_a_pending_tweak_slot(self):
        fresh()
        obj, track, strip, keys = self.make_tweaked_owner(pending_slot=True)
        scene = bpy.context.scene
        scene.frame_set(9, subframe=0.25)
        before = self.tweak_state(obj, track, strip)
        data = obj.animation_data
        handle = data.action_slot_handle
        path = self.export("pending-tweak-slot.fbx", ["Gantry|Park", "Gantry|Traverse"])
        assert self.tweak_state(obj, track, strip) == before and strip.action_slot is None
        assert (scene.frame_current, scene.frame_subframe) == (9, 0.25)
        data.use_tweak_mode = False
        assert strip.action_slot_handle == handle  # The slot commits when the artist leaves tweak mode.
        self.read(path)
        action = next(action for action in bpy.data.actions if "Gantry|Traverse" in action.name)
        self.assert_keyed(bpy.data.objects["Gantry"], "location", keys, action=action)
        return True

    def test_camera_data_take_without_animation_data(self):
        fresh()
        obj = self.make_camera("Camera Crane")
        camera = obj.data
        keys = ((3, 32.0), (15, 55.0))
        self.key_slot(camera, bpy.data.actions.new("Refocus"), "lens", keys)
        camera.animation_data_clear()
        camera.lens = 46.0
        path = self.export("retained-camera.fbx", ["Camera Crane|Refocus"])
        assert camera.animation_data is None and camera.lens == 46.0
        self.read(path)
        self.assert_keyed(bpy.data.objects["Camera Crane"].data, "lens", keys)
        return True

    def test_shape_key_take_without_animation_data(self):
        fresh()
        obj = triangle("Sail")
        obj.shape_key_add(name="Basis")
        fold = obj.shape_key_add(name="Fold")
        fold.data[1].co.z += 0.5
        owner, prop = obj.data.shape_keys, fold.path_from_id("value")
        keys = ((4, 0.125), (12, 0.75))
        self.key_slot(owner, bpy.data.actions.new("Reef"), prop, keys)
        owner.animation_data_clear()
        fold.value = 0.25
        path = self.export("retained-shape.fbx", ["Sail|Reef"])
        assert owner.animation_data is None and fold.value == 0.25
        self.read(path)
        arrived = bpy.data.objects["Sail"].data.shape_keys
        self.assert_keyed(arrived, arrived.key_blocks["Fold"].path_from_id("value"), keys)
        return True

    def test_shared_take_verifies_both_owners_with_one_unbound(self):
        from angelo_agent import engine_export

        fresh()
        first, second = triangle("Door"), triangle("Latch")
        action = bpy.data.actions.new("Release")
        first_keys = ((3, (1, 2, 3)), (14, (4, -5, 6)))
        second_keys = ((3, (5, 6, 7)), (14, (-2, 3, 4)))
        self.key_slot(first, action, "location", first_keys)
        second_slot = self.key_slot(second, action, "location", second_keys)
        first.animation_data_clear()
        data = second.animation_data
        options = engine_export.preset("UNITY", "FBX")
        source = engine_export._source(bpy.context, [first, second], "FBX", options)
        for obj, keys in ((first, first_keys), (second, second_keys)):
            samples = source.poses[obj.name][action.name]["samples"]
            assert samples["0"][""][0] == keys[0][1] and samples[str(len(samples) - 1)][""][0] == keys[-1][1]
        assert first.animation_data is None
        path = self.export("mixed-owners.fbx", ["Release"])
        scene = bpy.context.scene
        report = engine_export.readback(None, str(path), "FBX", "UNITY", [first, second], scene, source=source)
        assert report["verified"] is True and {clip["name"] for clip in report["clips"]} == {"Release"}, report
        assert not [finding for finding in report["findings"]
                    if finding["code"] == "reimport_pose" or finding["code"].startswith("reimport_take_")], report
        assert first.animation_data is None and second.animation_data == data
        assert data.action == action and data.action_slot == second_slot
        self.read(path)
        self.assert_keyed(bpy.data.objects["Door"], "location", first_keys)
        self.assert_keyed(bpy.data.objects["Latch"], "location", second_keys)
        return True

    def test_single_fit_stays_unambiguous_with_unbound_owners(self):
        from angelo_agent import engine_export, engine_export_takes

        fresh()
        first = triangle("Handwheel")
        action = bpy.data.actions.new("Shift")
        slot = action.slots.new(first.id_type, "Transfer")
        keyframes = action.layers.new("Shift").strips.new(type="KEYFRAME")
        for frame, value in ((5, 0.0), (9, 4.0)):
            assert keyframes.key_insert(slot, "location", 0, value=value, time=frame)
        assert action.users == 0 and not slot.users()
        source = engine_export_takes.source_takes([first], "FBX", {})
        assert source.bindings == {"Handwheel|Shift": {first: (action, slot)}}
        path = self.export("single-fit.fbx", ["Handwheel|Shift"])
        report = engine_export.readback(None, str(path), "FBX", "UNITY", [first], bpy.context.scene)
        assert report["verified"] is True and not report["findings"], report
        assert {clip["name"] for clip in report["clips"]} == {"Handwheel|Shift"}, report
        assert action.users == 0 and not slot.users()
        second = triangle("Sleeve")
        assert not engine_export_takes.source_takes([first, second], "FBX", {}).bindings
        self.export("ambiguous-fit.fbx", [])
        assert first.animation_data is None and second.animation_data is None
        return True

    def make_untyped_action(self, name):
        # RNA only creates typed slots. Write a local fixture, then change the saved ActionSlot's
        # identifier prefix and adjacent int16_t idtype to Blender's untyped values.
        fixture = WORK / (name + ".blend")
        with bpy.data.temp_data() as data:
            action = data.actions.new(name)
            slot = action.slots.new("OBJECT", "Reusable Motion")
            identifier = slot.identifier.encode("ascii")
            identifier_size = slot.bl_rna.properties["identifier"].length_max
            action.layers.new("Motion").strips.new(type="KEYFRAME").channelbag(slot, ensure=True)
            data.libraries.write(str(fixture), {action}, fake_user=True)
        saved = fixture.read_bytes()
        typed = identifier.ljust(identifier_size, b"\0") + identifier[:2]
        assert saved.count(typed) == 1, "Could not identify the fixture's saved ActionSlot"
        fixture.write_bytes(saved.replace(typed, b"XX" + typed[2:-2] + b"\0\0", 1))
        with bpy.data.libraries.load(str(fixture)) as (available, loaded):
            loaded.actions = available.actions
        (action,) = loaded.actions
        (slot,) = action.slots[:]
        assert action.library is None and slot.target_id_type == "UNSPECIFIED" and not slot.users()
        return action, slot

    def make_legacy_take(self, owner, name, path, keys):
        action, untyped = self.make_untyped_action(name)
        typed = action.slots.new(owner.id_type, owner.name)
        keyframes = action.layers[0].strips[0]
        for frame, value in keys:
            assert keyframes.key_insert(untyped, path, 0, value=value, time=frame)
        return action, untyped, typed

    def bind_without_slot(self, owner, action, typed):
        data = owner.animation_data_create()
        data.action = action
        assert data.action_slot == typed
        action.slots.remove(typed)
        assert (data.action, data.action_slot) == (action, None)

    def slotless_object_take(self):
        obj = triangle("Platform")
        keys = ((3, -2.0), (13, 5.0))
        action, untyped, typed = self.make_legacy_take(obj, "Roll", "location", keys)
        self.bind_without_slot(obj, action, typed)
        return obj, action, untyped, keys

    def binding_state(self, owner, untyped):
        data = owner.animation_data
        return (data.action, data.action_slot, data.last_slot_identifier, data.action.users,
                untyped.target_id_type, untyped.identifier, set(bpy.data.actions))

    def test_export_restores_a_slotless_assignment(self):
        fresh()
        obj, action, untyped, keys = self.slotless_object_take()
        before = self.binding_state(obj, untyped)
        path = self.export("slotless-object.fbx", ["Platform|Roll"])
        assert self.binding_state(obj, untyped) == before
        assert (obj.animation_data.action, obj.animation_data.action_slot) == (action, None)
        self.read(path)
        self.assert_keyed(bpy.data.objects["Platform"], "location", keys)
        return True

    def test_interrupted_bake_restores_a_slotless_assignment(self):
        from io_scene_fbx import export_fbx_bin

        fresh()
        obj, action, untyped, keys = self.slotless_object_take()
        scene = bpy.context.scene
        scene.frame_set(7, subframe=0.5)
        obj.location.x = 9.0
        before = self.binding_state(obj, untyped)
        original_transform = export_fbx_bin.ObjectWrapper.fbx_object_tx
        last_frame, last_value = keys[-1]

        def interrupt(wrapper, scene_data, *args, **kwargs):
            if wrapper.bdata == obj and scene.frame_current == last_frame:
                data = obj.animation_data
                assert data.action != action and data.action_slot.handle == untyped.handle
                assert obj.location.x == last_value
                raise RuntimeError("Interrupted slotless bake")
            return original_transform(wrapper, scene_data, *args, **kwargs)

        operator = SimpleNamespace(report=lambda *_args: None)
        with mock.patch.object(export_fbx_bin.ObjectWrapper, "fbx_object_tx", new=interrupt), \
                self.assertRaisesRegex(RuntimeError, "Interrupted slotless bake"):
            export_fbx_bin.save_single(operator, scene, bpy.context.evaluated_depsgraph_get(),
                                       filepath=str(WORK / "interrupted-slotless.fbx"), context_objects=[obj],
                                       bake_anim_use_nla_strips=False, bake_anim_use_action_slots=True)
        assert self.binding_state(obj, untyped) == before
        assert (scene.frame_current, scene.frame_subframe, obj.location.x) == (7, 0.5, 9.0)
        return True

    def test_engine_source_sampling_restores_a_slotless_assignment(self):
        from angelo_agent import engine_export, engine_reimport_detail

        fresh()
        obj, action, untyped, keys = self.slotless_object_take()
        before = self.binding_state(obj, untyped)
        options = engine_export.preset("UNITY", "FBX")
        source = engine_export._source(bpy.context, [obj], "FBX", options)
        samples = source.poses[obj.name][obj.name + "|" + action.name]["samples"]
        assert samples["0"][""][0][0] == keys[0][1]
        assert samples[str(len(samples) - 1)][""][0][0] == keys[-1][1]
        assert self.binding_state(obj, untyped) == before

        with (mock.patch.object(engine_reimport_detail, "_pose_sample", side_effect=RuntimeError("Interrupted sample")),
              self.assertRaisesRegex(RuntimeError, "Interrupted sample")):
            engine_export._source(bpy.context, [obj], "FBX", options)
        assert self.binding_state(obj, untyped) == before
        return True

    def test_export_restores_a_slotless_shape_key_assignment(self):
        fresh()
        obj = triangle("Bellows")
        obj.shape_key_add(name="Basis")
        shape = obj.shape_key_add(name="Extend")
        shape.data[1].co.z += 0.5
        owner, prop = obj.data.shape_keys, shape.path_from_id("value")
        keys = ((4, 0.125), (12, 0.75))
        action, untyped, typed = self.make_legacy_take(owner, "Extension", prop, keys)
        self.bind_without_slot(owner, action, typed)
        shape.value = 0.25
        before = self.binding_state(owner, untyped)
        path = self.export("slotless-shape.fbx", ["Bellows|Extension"])
        assert self.binding_state(owner, untyped) == before and shape.value == 0.25
        self.read(path)
        arrived = bpy.data.objects["Bellows"].data.shape_keys
        self.assert_keyed(arrived, arrived.key_blocks["Extend"].path_from_id("value"), keys)
        return True

    def test_legacy_fbx_modes_restore_a_slotless_assignment(self):
        fresh()
        obj, _original, untyped, keys = self.slotless_object_take()
        data = obj.animation_data
        action = bpy.data.actions.new("Lower")
        slot = action.slots.new(obj.id_type, obj.name)
        keyframes = action.layers.new("Lower").strips.new(type="KEYFRAME")
        for frame, value in keys:
            assert keyframes.key_insert(slot, "location", 2, value=value, time=frame)
        track = data.nla_tracks.new()
        strip = track.strips.new("Descent", keys[0][0], action)
        assert strip.action_slot == slot
        before = self.binding_state(obj, untyped)
        for strips, name in ((True, strip.name), (False, "Platform|Lower")):
            path = WORK / ("slotless-" + name.replace("|", "-") + ".fbx")
            result = bpy.ops.export_scene.fbx(filepath=str(path), bake_anim_use_all_actions=not strips,
                                              bake_anim_use_nla_strips=strips, bake_anim_use_action_slots=False)
            assert result == {"FINISHED"}
            assert take_names(path) == [name]
            assert self.binding_state(obj, untyped) == before and strip.action_slot == slot and not strip.mute
        return True

    def test_export_restores_slotless_tweaked_and_parked_assignments(self):
        return self.export_with_slotless_tweak(keep_parked_slot=False)

    def test_export_restores_a_typed_parked_slot_with_a_stale_identifier(self):
        return self.export_with_slotless_tweak(keep_parked_slot=True)

    def export_with_slotless_tweak(self, *, keep_parked_slot):
        fresh()
        obj = triangle("Boom")
        keys = ((4, 0.0), (12, 6.0))
        parked, untyped_parked, parked_slot = self.make_legacy_take(obj, "Retract", "location", keys)
        action, untyped, edited_slot = self.make_legacy_take(obj, "Reach", "location", keys)
        data = obj.animation_data_create()
        data.action = parked
        assert data.action_slot == parked_slot
        if keep_parked_slot:
            parked_slot.name_display = untyped_parked.name_display
            untyped.name_display = "Alternate Reach"
            for frame, value in keys:
                assert parked.layers[0].strips[0].key_insert(parked_slot, "location", 1, value=value, time=frame)
        track = data.nla_tracks.new()
        strip = track.strips.new(action.name, 5, action)
        data.nla_tracks.active = track
        strip.select = True
        data.use_tweak_mode = True
        assert data.use_tweak_mode and data.action_slot == edited_slot
        parked_handle = parked_slot.handle
        assert data.action_tweak_storage == parked and data.action_slot_handle_tweak_storage == parked_handle
        if keep_parked_slot:
            # Renaming while parked leaves the previous identifier for auto-selection on re-entry.
            parked_slot.name_display = "Brake Travel"
        else:
            parked.slots.remove(parked_slot)
            parked_slot = None
        action.slots.remove(edited_slot)
        assert data.action_slot is None and strip.action_slot is None
        before = self.binding_state(obj, untyped)
        parked_identifier = untyped_parked.identifier

        self.export("slotless-tweak.fbx", ["Boom|Reach", "Boom|Retract"])
        assert self.binding_state(obj, untyped) == before
        assert data.use_tweak_mode and data.action_tweak_storage == parked
        assert data.action_slot_handle_tweak_storage == parked_handle
        assert (strip.action, strip.action_slot) == (action, None)
        assert (untyped_parked.target_id_type, untyped_parked.identifier) == ("UNSPECIFIED", parked_identifier)
        data.use_tweak_mode = False
        assert (data.action, data.action_slot) == (parked, parked_slot)
        if parked_slot is not None:
            assert obj in parked_slot.users()
        return True

    def test_untyped_fallback_uses_a_disposable_action(self):
        from angelo_agent import engine_export
        from io_scene_fbx import export_fbx_bin

        fresh()
        obj = triangle("Pallet")
        action, slot = self.make_untyped_action("Transfer")
        keyframes = action.layers[0].strips[0]
        for frame, value in ((3, 0.0), (21, 5.0)):
            assert keyframes.key_insert(slot, "location", 0, value=value, time=frame)
        before = slot.target_id_type, slot.identifier, set(bpy.data.actions)
        path = self.export("untyped-fallback.fbx", ["Pallet|Transfer"])
        assert (slot.target_id_type, slot.identifier, set(bpy.data.actions)) == before
        scene = bpy.context.scene
        report = engine_export.readback(None, str(path), "FBX", "UNITY", [obj], scene)
        assert report["verified"] is True and not report["findings"], report
        assert {clip["name"] for clip in report["clips"]} == {"Pallet|Transfer"}, report
        assert (slot.target_id_type, slot.identifier, set(bpy.data.actions)) == before

        def interrupt(_scene_data, _ref, *_args, **_kwargs):
            scene.frame_set(10)
            data = obj.animation_data
            assert data.action != action and data.action_slot.handle == slot.handle
            raise RuntimeError("Interrupted untyped take")

        operator = SimpleNamespace(report=lambda *_args: None)
        with mock.patch.object(export_fbx_bin, "fbx_animations_do", side_effect=interrupt):
            with self.assertRaisesRegex(RuntimeError, "Interrupted untyped take"):
                export_fbx_bin.save_single(operator, scene, bpy.context.evaluated_depsgraph_get(),
                                           filepath=str(WORK / "interrupted-untyped.fbx"), context_objects=[obj],
                                           bake_anim_use_nla_strips=False, bake_anim_use_action_slots=True)
        assert (slot.target_id_type, slot.identifier, set(bpy.data.actions)) == before
        assert obj.animation_data is None
        return True

    def test_typed_take_keeps_an_untyped_sibling(self):
        fresh()
        obj = triangle("Shutter")
        action, untyped = self.make_untyped_action("Raise")
        previous = bpy.data.actions.new("Stop")
        slot = self.key_slot(obj, previous, "location", ((4, (0, 0, 0)), (14, (0, 0, 2))),
                             slot_name=untyped.name_display)
        named = action.slots.new(obj.id_type, obj.name)
        keyframes = action.layers[0].strips[0]
        for frame, value in ((4, 0.0), (18, 2.0)):
            assert keyframes.key_insert(named, "location", 2, value=value, time=frame)
        data = obj.animation_data
        before = untyped.target_id_type, untyped.identifier, data.action, data.action_slot, data.last_slot_identifier
        assert data.action_slot == slot
        self.export("untyped-sibling.fbx", ["Shutter|Raise", "Shutter|Stop"])
        assert (untyped.target_id_type, untyped.identifier, data.action, data.action_slot,
                data.last_slot_identifier) == before
        return True

    def test_interrupted_bake_clears_temporary_data_and_restores_tweak_mode(self):
        for pending_slot in (False, True):
            self.assert_interrupted_bake_restores_tweak(pending_slot)
        return True

    def assert_interrupted_bake_restores_tweak(self, pending_slot):
        from io_scene_fbx import export_fbx_bin

        fresh()
        obj, track, strip, keys = self.make_tweaked_owner(pending_slot=pending_slot)
        loose = triangle("Counterweight")
        slot = self.key_slot(loose, strip.action, "location", keys)
        loose.animation_data_clear()
        scene = bpy.context.scene
        camera, alternate = self.make_camera("Main"), self.make_camera("Alternate")
        scene.camera = camera
        scene.frame_set(6, subframe=0.625)
        loose.location = (7, 8, 9)
        before = self.tweak_state(obj, track, strip)
        original_transform = export_fbx_bin.ObjectWrapper.fbx_object_tx

        def interrupt(wrapper, scene_data, *args, **kwargs):
            if wrapper.bdata == loose and scene.frame_current == keys[-1][0]:
                assert loose.animation_data.action == strip.action and loose.animation_data.action_slot == slot
                assert not obj.animation_data.use_tweak_mode and tuple(loose.location) == keys[-1][1]
                scene.camera = alternate
                raise RuntimeError("Interrupted take sampling")
            return original_transform(wrapper, scene_data, *args, **kwargs)

        operator = SimpleNamespace(report=lambda *_args: None)
        with mock.patch.object(export_fbx_bin.ObjectWrapper, "fbx_object_tx", new=interrupt):
            with self.assertRaisesRegex(RuntimeError, "Interrupted take sampling"):
                export_fbx_bin.save_single(operator, scene, bpy.context.evaluated_depsgraph_get(),
                                           filepath=str(WORK / "interrupted.fbx"), context_objects=list(scene.objects),
                                           bake_anim_use_nla_strips=False, bake_anim_use_action_slots=True)
        assert loose.animation_data is None and tuple(loose.location) == (7, 8, 9)
        assert self.tweak_state(obj, track, strip) == before
        assert (scene.frame_current, scene.frame_subframe) == (6, 0.625) and scene.camera == camera


for name in unittest.defaultTestLoader.getTestCaseNames(ActionSlotTakeTests):
    case(getattr(ActionSlotTakeTests(name), name))


report = {"success": bool(checks) and all(checks.values()), "checks": checks, "details": details,
          "undo_history": HISTORY}
(OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
print("ANGELO_FBX_FIXES", json.dumps({"success": report["success"], "checks": checks}))
