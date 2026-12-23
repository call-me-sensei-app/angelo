# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3.1 end-to-end test suite for Angelo's 3MF, COLLADA (.dae), DXF, X3D, and PMX exporters.

Background, local only; writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKOUT_ADDONS = str(HERE.parents[2] / "scripts/addons_core")
sys.path.insert(0, CHECKOUT_ADDONS)

import json  # noqa: E402
import tempfile  # noqa: E402
import traceback  # noqa: E402

import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

from angelo_agent import (  # noqa: E402
    extra_exports_3mf,
    extra_exports_dae,
    extra_exports_dae_xml,
    extra_exports_dxf,
    extra_exports_pmx,
    extra_exports_pmx_bin,
    extra_exports_ui,
    extra_exports_x3d,
)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-extra-exports-qa"))
OUT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="angelo-extra-e2e-"))
checks, details = {}, {}


def _build_rich_scene():
    """Build a test scene with rigged skinned mesh + UVs + vertex colors + 2 materials + 2 shape keys +
    keyframed bone animation + Bezier curve + 2 lights + camera."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if not hasattr(bpy.types, "ANGELO_OT_export_3mf"):
        extra_exports_ui.register()

    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 6

    # Armature with basic humanoid chain.
    arm_data = bpy.data.armatures.new("TestRig")
    arm = bpy.data.objects.new("TestRig", arm_data)
    scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones
    for name, head, tail, parent in (
        ("hips", (0, 0, 0.8), (0, 0, 1.0), None),
        ("spine", (0, 0, 1.0), (0, 0, 1.3), "hips"),
        ("head", (0, 0, 1.3), (0, 0, 1.6), "spine"),
        ("leftUpperArm", (0.2, 0, 1.25), (0.5, 0, 1.25), "spine"),
        ("rightUpperArm", (-0.2, 0, 1.25), (-0.5, 0, 1.25), "spine"),
    ):
        b = eb.new(name)
        b.head, b.tail = Vector(head), Vector(tail)
        if parent:
            b.parent = eb[parent]
    bpy.ops.object.mode_set(mode="OBJECT")

    # Keyframe bone animation on spine.
    pb = arm.pose.bones["spine"]
    pb.rotation_mode = "XYZ"
    pb.rotation_euler = (0.0, 0.0, 0.0)
    pb.keyframe_insert(data_path="rotation_euler", frame=1)
    pb.rotation_euler = (0.0, 0.25, 0.0)
    pb.keyframe_insert(data_path="rotation_euler", frame=6)

    # Skinned mesh with UV map, vertex color attribute, 2 material slots, and 2 shape keys.
    me = bpy.data.meshes.new("HeroMesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=0.6)
    for v in bm.verts:
        v.co.z += 1.1
    uv_l = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for loop in f.loops:
            loop[uv_l].uv = (0.5 + loop.vert.co.x, 0.5 + loop.vert.co.z * 0.3)
    bm.to_mesh(me)
    bm.free()

    col_attr = me.color_attributes.new(name="Color", type="BYTE_COLOR", domain="CORNER")
    for ci, item in enumerate(col_attr.data):
        item.color = (1.0, 0.4, 0.2, 1.0) if ci % 2 == 0 else (0.2, 0.6, 1.0, 1.0)

    tex_img = bpy.data.images.new("HeroTex", width=8, height=8)
    tex_img.pixels[:] = [0.8, 0.3, 0.2, 1.0] * 64
    tex_img.pack()

    mat1 = bpy.data.materials.new("MatPrimary")
    mat1.use_nodes = True
    bsdf1 = next(n for n in mat1.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    tex_n = mat1.node_tree.nodes.new("ShaderNodeTexImage")
    tex_n.image = tex_img
    mat1.node_tree.links.new(tex_n.outputs["Color"], bsdf1.inputs["Base Color"])

    mat2 = bpy.data.materials.new("MatAccent")
    mat2.use_nodes = True
    bsdf2 = next(n for n in mat2.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf2.inputs["Base Color"].default_value = (0.15, 0.55, 0.9, 1.0)
    bsdf2.inputs["Roughness"].default_value = 0.25

    me.materials.append(mat1)
    me.materials.append(mat2)
    for pi, p in enumerate(me.polygons):
        p.material_index = pi % 2

    mesh_obj = bpy.data.objects.new("HeroMesh", me)
    scene.collection.objects.link(mesh_obj)
    mesh_obj.parent = arm
    mod = mesh_obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm

    vg_hips = mesh_obj.vertex_groups.new(name="hips")
    vg_spine = mesh_obj.vertex_groups.new(name="spine")
    for v in me.vertices:
        if v.co.z > 1.1:
            vg_spine.add([v.index], 0.75, "REPLACE")
            vg_hips.add([v.index], 0.25, "REPLACE")
        else:
            vg_hips.add([v.index], 1.0, "REPLACE")

    mesh_obj.shape_key_add(name="Basis", from_mix=False)
    for sk_name, dz in (("Blink", -0.04), ("Smile", 0.05)):
        sk = mesh_obj.shape_key_add(name=sk_name, from_mix=False)
        for pt in sk.data:
            pt.co.z += dz

    # Curve object (for DXF POLYLINE export).
    cu = bpy.data.curves.new("ProfileCurve", "CURVE")
    cu.dimensions = "3D"
    sp = cu.splines.new("POLY")
    sp.points.add(3)
    for i, co in enumerate(((0, 0, 0.2, 1), (1, 0, 0.2, 1), (1, 1, 0.5, 1), (0, 1, 0.5, 1))):
        sp.points[i].co = co
    sp.use_cyclic_u = True
    curve_obj = bpy.data.objects.new("ProfileCurve", cu)
    scene.collection.objects.link(curve_obj)

    # Lights & camera (for X3D export).
    sun_d = bpy.data.lights.new("SunLight", "SUN")
    sun_o = bpy.data.objects.new("SunLight", sun_d)
    scene.collection.objects.link(sun_o)
    pt_d = bpy.data.lights.new("KeyPoint", "POINT")
    pt_o = bpy.data.objects.new("KeyPoint", pt_d)
    pt_o.location = (2.0, -2.0, 3.0)
    scene.collection.objects.link(pt_o)
    cam_d = bpy.data.cameras.new("MainCam")
    cam_o = bpy.data.objects.new("MainCam", cam_d)
    cam_o.location = (0.0, -4.0, 1.5)
    scene.collection.objects.link(cam_o)
    scene.camera = cam_o

    return scene, arm, mesh_obj


def case(fn):
    try:
        checks[fn.__name__] = bool(fn())
    except Exception:  # noqa: BLE001
        checks[fn.__name__] = False
        details[fn.__name__] = traceback.format_exc()[-2000:]
    return fn


@case
def test_all_five_exporters_and_operators_non_destructive():
    scene, arm, mesh_obj = _build_rich_scene()
    win = bpy.context.window_manager.windows[0]
    before_names = sorted(o.name for o in scene.objects)
    before_frame = scene.frame_current

    # 1. 3MF (multi-material + CORNER vertex colors + millimeter units).
    from zipfile import ZipFile
    p_3mf = str(WORK / "hero.3mf")
    r_3mf = extra_exports_3mf.export_3mf(win, p_3mf, unit="millimeter", export_vertex_colors=True)
    assert r_3mf["verified"] and r_3mf["verdict"] == "clean", r_3mf
    assert r_3mf["stats"]["objects"] == 1 and r_3mf["stats"]["triangles"] == 12 and r_3mf["stats"]["materials"] >= 2
    with ZipFile(p_3mf, "r") as zf:
        xml_3mf = zf.read("3D/3dmodel.model").decode("utf-8")
        assert "<m:colorgroup" in xml_3mf, "3MF CORNER vertex colors missing!"
    assert "FINISHED" in bpy.ops.angelo.export_3mf(filepath=str(WORK / "hero_op.3mf"))
    assert extra_exports_3mf.verify_3mf_file(str(WORK / "hero_op.3mf"))["verified"]

    # 2. COLLADA 1.4.1 (skinning + sampled animation + materials + textures + UV bind_vertex_input).
    p_dae = str(WORK / "hero.dae")
    r_dae = extra_exports_dae.export_dae(win, p_dae, export_armatures=True, export_animations=True)
    assert r_dae["verified"] and r_dae["verdict"] == "clean", r_dae
    assert r_dae["stats"]["geometries"] == 1 and r_dae["stats"]["controllers"] == 1 and r_dae["stats"]["animations"] >= 1
    assert 'bind_vertex_input semantic="UVMap"' in Path(p_dae).read_text(encoding="utf-8")
    assert "FINISHED" in bpy.ops.angelo.export_dae(filepath=str(WORK / "hero_op.dae"))
    assert extra_exports_dae_xml.verify_dae_file(str(WORK / "hero_op.dae"))["verified"]

    # 3. AutoCAD DXF (3D faces + curve polyline AND 2D TOP_XY deduplicated wireframe projection).
    p_dxf3 = str(WORK / "hero_3d.dxf")
    r_dxf3 = extra_exports_dxf.export_dxf(win, p_dxf3, projection="3D", entity_mode="FACES")
    assert r_dxf3["verified"] and r_dxf3["stats"]["faces"] == 6 and r_dxf3["stats"]["polylines"] == 1, r_dxf3
    p_dxf2 = str(WORK / "hero_2d.dxf")
    r_dxf2 = extra_exports_dxf.export_dxf(win, p_dxf2, projection="TOP_XY", entity_mode="WIREFRAME", apply_modifiers=False)
    assert r_dxf2["verified"] and r_dxf2["stats"]["lines"] == 4 and r_dxf2["stats"]["polylines"] == 1, r_dxf2
    assert "FINISHED" in bpy.ops.angelo.export_dxf(filepath=str(WORK / "hero_op.dxf"))
    assert extra_exports_dxf.verify_dxf_file(str(WORK / "hero_op.dxf"))["verified"]

    # 4. X3D 3.3 (CORNER vertex colors + Immersive profile for PointLight + 2 material slots -> 2 X3D Shapes).
    p_x3d = str(WORK / "hero.x3d")
    r_x3d = extra_exports_x3d.export_x3d(win, p_x3d, export_vertex_colors=True, export_lights=True, export_cameras=True)
    assert r_x3d["verified"] and r_x3d["verdict"] == "clean", r_x3d
    assert r_x3d["stats"]["shapes"] == 2 and r_x3d["stats"]["lights"] == 2 and r_x3d["stats"]["viewpoints"] == 1, r_x3d
    x3d_txt = Path(p_x3d).read_text(encoding="utf-8")
    assert 'profile="Immersive"' in x3d_txt and "<Color color=" in x3d_txt, "X3D Immersive or CORNER colors missing!"
    assert "FINISHED" in bpy.ops.angelo.export_x3d(filepath=str(WORK / "hero_op.x3d"))
    assert extra_exports_x3d.verify_x3d_file(str(WORK / "hero_op.x3d"))["verified"]

    # 5. MikuMikuDance PMX 2.0 (mother root + center + 5 Japanese humanoid bones + BDEF skinning + 2 shape key morphs).
    p_pmx = str(WORK / "hero.pmx")
    r_pmx = extra_exports_pmx.export_pmx(win, p_pmx, export_morphs=True, map_japanese_bones=True)
    assert r_pmx["verified"] and r_pmx["verdict"] == "clean", r_pmx
    assert r_pmx["stats"]["triangles"] == 12 and r_pmx["stats"]["bones"] == 7 and r_pmx["stats"]["morphs"] == 2, r_pmx
    pmx_bytes = Path(p_pmx).read_bytes()
    assert "全ての親".encode("utf-16-le") in pmx_bytes and "センター".encode("utf-16-le") in pmx_bytes and "下半身".encode("utf-16-le") in pmx_bytes
    assert "FINISHED" in bpy.ops.angelo.export_pmx(filepath=str(WORK / "hero_op.pmx"))
    assert extra_exports_pmx_bin.verify_pmx_file(str(WORK / "hero_op.pmx"))["verified"]

    # Scene must be completely untouched.
    assert sorted(o.name for o in scene.objects) == before_names
    assert scene.frame_current == before_frame
    return True


report = {"success": all(checks.values()) and bool(checks), "checks": checks, "details": details}
(OUT / "results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print("ANGELO_EXTRA_EXPORTS_TEST:", json.dumps(report))
if not report["success"]:
    sys.exit(1)
print("ANGELO_EXTRA_EXPORTS_TEST_OK")
