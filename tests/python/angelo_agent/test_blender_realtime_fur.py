# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run with run_native_suites.py --include test_blender_realtime_fur. No provider or engine is needed."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import time
from pathlib import Path

import addon_utils
import bpy
import numpy as np

from angelo_agent import engine_export, ensure_deferred_registered, gltf_checks, realtime_fur, ui

OUT = Path(os.environ["ANGELO_QA_DIR"])
report = {}
ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
ensure_deferred_registered()


def clear():
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete()


def check_bindings():
    clear()
    bpy.ops.mesh.primitive_cube_add()
    obj = bpy.context.object
    obj.data.uv_layers.remove(obj.data.uv_layers.active)
    before = len(bpy.data.images)
    try:
        bpy.ops.angelo.realtime_fur()
    except RuntimeError as error:
        assert "UV" in str(error)
    else:
        raise AssertionError("Missing UV should be refused")
    assert len(bpy.data.images) == before and not obj.material_slots
    obj.data.uv_layers.new()
    assert bpy.ops.angelo.realtime_fur() == {'FINISHED'}
    copy = obj.copy()
    bpy.context.collection.objects.link(copy)
    original = obj.active_material
    del original[realtime_fur.RECIPE]  # A coat made before clumping was introduced.
    assert bpy.ops.angelo.restyle_realtime_fur(clumping=0.7) == {'FINISHED'}
    assert obj.active_material != original and copy.active_material == original
    assert bpy.ops.angelo.remove_realtime_fur() == {'FINISHED'}
    assert len(obj.material_slots) == 1 and not obj.active_material and realtime_fur.active(copy)
    bpy.data.objects.remove(copy, do_unlink=True)
    obj.data.materials.clear()
    for name in ("Outer", "Inner"):
        obj.data.materials.append(bpy.data.materials.new(name))
    obj.data.polygons[0].material_index = 1
    obj.active_material_index = 1
    other = obj.copy()
    bpy.context.collection.objects.link(other)
    for link in ('DATA', 'OBJECT'):
        obj.material_slots[1].link = link
        if link == 'OBJECT':
            obj.active_material = bpy.data.materials.new("Override")
        original = obj.active_material
        assert bpy.ops.angelo.realtime_fur(direction='NEG_U', seed=22) == {'FINISHED'}
        assert not bpy.ops.angelo.realtime_fur.poll()
        assert bpy.ops.angelo.restyle_realtime_fur(clumps=13) == {'FINISHED'}
        recipe = obj.active_material[realtime_fur.RECIPE]
        assert recipe["direction"] == "NEG_U" and recipe["seed"] == 22 and recipe["clumps"] == 13
        assert other.active_material.name == 'Inner' and obj.material_slots[0].material.name == 'Outer'
        assert bpy.ops.angelo.remove_realtime_fur() == {'FINISHED'}
        assert obj.active_material == original and obj.material_slots[1].link == link


def rig():
    clear()
    scene = bpy.context.scene
    bpy.ops.object.armature_add(enter_editmode=True)
    arm = bpy.context.object
    root = arm.data.edit_bones[0]
    root.name = "Base"
    end = arm.data.edit_bones.new("End")
    end.head, end.tail = (0, 0, 1), (0, 0, 2)
    end.parent = root
    end.use_connect = True
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=32)
    obj = bpy.context.object
    obj.name = "Tail"
    obj.parent = arm
    obj.modifiers.new("Deform", 'ARMATURE').object = arm
    base = obj.vertex_groups.new(name="Base")
    tip = obj.vertex_groups.new(name="End")
    for vert in obj.data.vertices:
        x, y, z = vert.co
        width = 0.37 * (1 - 0.34 * z)
        vert.co = (x * width + 0.22 * z * z, y * width, z + 1)
        w = min(1, max(0, 0.5 + z * 1.7))
        base.add([vert.index], 1 - w, 'REPLACE')
        tip.add([vert.index], w, 'REPLACE')
    bpy.ops.object.shade_smooth()
    bone = arm.pose.bones["End"]
    bone.rotation_mode = 'XYZ'
    for frame, angle in ((1, 0), (13, -0.82), (25, 0)):
        bone.rotation_euler.z = angle
        bone.keyframe_insert("rotation_euler", frame=frame)
    scene.frame_start, scene.frame_end = 1, 25
    scene.frame_set(1)
    return obj


def positions(obj, frame):
    bpy.context.scene.frame_set(frame)
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", coords)
    return coords


def export(target, triangles):
    path = OUT / (target + ".glb")
    result = engine_export.export(None, str(path), {"target": target, "format": "GLB"})
    findings = result["readback"]["findings"]
    print(target, result["verdict"], findings, flush=True)
    assert result["verified"] is True and not [f for f in findings if f["severity"] == "error"]
    glb = gltf_checks.read_document(path)
    assert len(glb["skins"]) == 1 and len(glb["skins"][0]["joints"]) == 2
    assert glb["animations"][0]["channels"]
    assert len(glb["meshes"]) == 1 and len(glb["meshes"][0]["primitives"]) == 1
    prim = glb["meshes"][0]["primitives"][0]
    assert {"TEXCOORD_0", "JOINTS_0", "WEIGHTS_0", "NORMAL"} <= set(prim["attributes"])
    assert glb["accessors"][prim["indices"]]["count"] == 3 * triangles
    mat = glb["materials"][prim["material"]]
    assert mat.get("alphaMode", "OPAQUE") == "OPAQUE" and not mat.get("doubleSided", False)
    assert "baseColorTexture" in mat["pbrMetallicRoughness"] and "normalTexture" in mat
    assert len(glb["images"]) == 2 and all("bufferView" in img for img in glb["images"])
    assert {"KHR_materials_anisotropy", "KHR_materials_sheen"} <= set(mat["extensions"])
    report[target] = {"bytes": path.stat().st_size, "verdict": result["verdict"], "triangles": triangles,
                      "clips": len(glb["animations"]), "extensions": list(mat["extensions"])}


def check_maps():
    options = dict(root=(1, 0.5, 0.1), tip=(0.7, 0.8, 1), direction="POS_V", seed=3, length=1, density=128)
    color, normals = realtime_fur.maps(**options)
    assert np.allclose(np.linalg.norm(2 * normals - 1, axis=-1), 1, atol=1e-5)
    assert np.array_equal(realtime_fur.maps(**options)[0], color)
    assert np.mean(np.abs(realtime_fur.maps(**options, clumps=8)[0] - color)) > 0.01
    fine = realtime_fur.maps(**options, clumping=0)[0]
    assert np.array_equal(fine, realtime_fur.maps(**options, clumping=0, clumps=8)[0])
    assert np.mean(np.abs(fine - color)) > 0.05
    options["direction"] = "NEG_U"
    sideways, tangent = realtime_fur.maps(**options)
    assert np.allclose(sideways, color[::-1].transpose(1, 0, 2))
    assert np.allclose(tangent[..., 0], 1 - normals[::-1, :, 1].T)


def run():
    check_maps()
    check_bindings()
    obj = rig()
    before = [positions(obj, f) for f in (1, 13)]
    assert np.max(np.abs(before[1] - before[0])) > 0.25
    assert bpy.ops.angelo.surface_effect(preset="SWEPT_FUR") == {'FINISHED'}
    bpy.ops.ed.undo_push(message="Tufts")
    assert bpy.ops.angelo.realtime_fur() == {'FINISHED'}
    assert [m.type for m in obj.modifiers] == ['ARMATURE']
    bpy.ops.ed.undo_push(message="Fur")
    bpy.ops.ed.undo()
    obj = bpy.data.objects['Tail']
    assert [m.type for m in obj.modifiers] == ['ARMATURE', 'NODES']
    start = time.perf_counter()
    assert bpy.ops.angelo.realtime_fur() == {'FINISHED'}
    report["build_seconds"] = time.perf_counter() - start
    path = str(OUT / "Real-Time Fur.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    obj = bpy.data.objects["Tail"]
    mat = realtime_fur.active(obj)
    assert mat[realtime_fur.RECIPE]["clumps"] == 29
    assert abs(mat[realtime_fur.RECIPE]["clumping"] - 0.85) < 1e-5
    images = [n.image for n in mat.node_tree.nodes if n.type == 'TEX_IMAGE']
    assert len(images) == 2 and all(i.packed_file for i in images)
    for frame, prior in zip((1, 13), before):
        assert np.allclose(positions(obj, frame), prior)
    bpy.context.scene.frame_set(1)
    for target in ('GODOT', 'UNITY'):
        export(target, len(obj.data.loop_triangles))
    assert bpy.ops.angelo.remove_realtime_fur() == {'FINISHED'}
    assert not obj.material_slots and not obj.data.materials
    report["success"] = True
    (OUT / "realtime-fur.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


run()
