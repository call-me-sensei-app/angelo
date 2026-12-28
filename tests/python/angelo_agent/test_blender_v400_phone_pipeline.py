# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3.1 E2E verification suite for Angelo v4.0.0 Full Model -> Phone Model pipeline.

Verifies inside live Blender 5.3.1:
1. Upgraded ``char_lod_ops``:
   - Expression-safe vertex welding merges UV-seam split vertices while keeping split per-loop custom
     normals AND keeping intentional morph splits (upper vs lower eyelid/lip) separated.
   - Preserves ALL UV maps, ALL color attributes (POINT & CORNER), and flipped-normal Solidify
     outline shell modifiers + inverted-hull material slots.
   - Protects high-contrast painted ink lines sampled from Base Color textures and line groups.
2. ``cloth_to_bones``:
   - Segments hanging skirt cloth into bone chains parented to auto-inferred ``pelvis`` anchor bone,
     writes smooth normalized ``<= 4``-influence weights, writes ``angelo_spring_chains`` metadata,
     removes heavy ``CLOTH`` modifier, and bakes Procrustes rotations when simulated frames exist.
3. One-job ``convert_full_to_phone_model`` + ``bpy.ops.angelo.full_to_phone_model``:
   - Non-destructive ``<Name>_Phone`` collection leaving hero meshes, armature, materials, textures,
     and shape-key values completely untouched.
   - All phone expressions welded cleanly starting at ``0.0`` with drivers retargeted to phone rig.
   - Oversized ``2048x2048`` textures downscaled cleanly in-memory/packed to ``<= 1024`` without
     mutating hero textures, plus accurate ASTC/ETC2 ``device_budget`` summary.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json  # noqa: E402
import math  # noqa: E402
import unittest  # noqa: E402

import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402
import numpy as np  # noqa: E402

from angelo_agent import device_budget  # noqa: E402
from angelo_agent.char_lod_ops import apply_char_lod_chain  # noqa: E402
from angelo_agent.cloth_to_bones import (  # noqa: E402
    ANGELO_OT_cloth_to_bones,
    convert_cloth_to_bones,
)
from angelo_agent.phone_model_pipeline import (  # noqa: E402
    ANGELO_OT_full_to_phone_model,
    convert_full_to_phone_model,
)


class _LiveCtx:
    def __init__(self):
        self.scene = bpy.context.scene
        self.view_layer = bpy.context.view_layer
        self.is_live_card = True
        self.extras = {}

    def resolve(self, ref):
        return bpy.data.objects.get(ref) if isinstance(ref, str) else ref

    def assert_staged(self, obj):
        return obj

    def require_owned(self, block):
        return block

    def require_private(self, block):
        return block


def _build_hero_assembly():
    """Build a complete rigged character assembly with UV seams, 2 UVs, 2 color attrs, ink lines,
    flipped Solidify outline, shape keys + driver, 2048px textures, and a Cloth-simulated skirt."""
    scn = bpy.context.scene
    arm_data = bpy.data.armatures.new("HeroRig_Data")
    arm_obj = bpy.data.objects.new("HeroRig", arm_data)
    scn.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones
    pelvis = eb.new("pelvis"); pelvis.head = (0, 0, 0.95); pelvis.tail = (0, 0, 1.10)
    spine = eb.new("spine"); spine.head = (0, 0, 1.10); spine.tail = (0, 0, 1.45); spine.parent = pelvis
    neck = eb.new("neck"); neck.head = (0, 0, 1.45); neck.tail = (0, 0, 1.54); neck.parent = spine
    head_b = eb.new("head"); head_b.head = (0, 0, 1.54); head_b.tail = (0, 0, 1.72); head_b.parent = neck
    for extra in ("jaw", "cheek.L", "cheek.R"):
        ex = eb.new(extra); ex.head = (0, -0.05, 1.58); ex.tail = (0, -0.08, 1.58); ex.parent = head_b
    bpy.ops.object.mode_set(mode="OBJECT")

    # 1. Hero Head (UV sphere with 2 UV layers, 2 color attrs, 2048px ink-line texture, Solidify outline, >4 weights).
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=20, radius=0.11, location=(0.0, 0.0, 1.62))
    head = bpy.context.active_object
    head.name = "HeroHead"
    head.parent = arm_obj
    me = head.data
    me.polygons.foreach_set("use_smooth", np.ones(len(me.polygons), dtype=bool))
    me.update()
    uv2 = me.uv_layers.new(name="FaceDetailUV")
    uv1 = me.uv_layers[0]
    uv1_buf = np.empty(len(me.loops) * 2, dtype=np.float32)
    uv1.data.foreach_get("uv", uv1_buf)
    uv2.data.foreach_set("uv", np.clip(uv1_buf * 0.5 + 0.25, 0.0, 1.0))
    me.uv_layers.active = uv1

    # Add BOTH POINT and CORNER color attributes.
    c_pt = me.color_attributes.new(name="InkMask", type="FLOAT_COLOR", domain="POINT")
    c_pt.data.foreach_set("color", np.tile(np.array([0.2, 0.3, 0.4, 1.0], np.float32), len(me.vertices)))
    c_cr = me.color_attributes.new(name="ShadowTint", type="BYTE_COLOR", domain="CORNER")
    c_cr.data.foreach_set("color", np.tile(np.array([0.8, 0.7, 0.6, 1.0], np.float32), len(me.loops)))

    # 2048x2048 base-color texture with crisp dark eyeliner ink stroke + inverted-hull outline material slot.
    tex_size = 2048
    img = bpy.data.images.new("HeroHead_BaseColor", width=tex_size, height=tex_size, alpha=True)
    rgba = np.full((tex_size, tex_size, 4), [0.86, 0.74, 0.66, 1.0], dtype=np.float32)
    rgba[1000:1032, 300:1700, :3] = [0.04, 0.03, 0.04]  # Crisp painted eyeliner band
    img.pixels.foreach_set(rgba.ravel())
    img.pack()

    mat_skin = bpy.data.materials.new("HeroSkinMat")
    mat_skin.use_nodes = True
    nt = mat_skin.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tex_nd = nt.nodes.new("ShaderNodeTexImage")
    tex_nd.image = img
    nt.links.new(tex_nd.outputs["Color"], bsdf.inputs["Base Color"])
    mat_outline = bpy.data.materials.new("HeroOutlineInk")
    mat_outline.use_nodes = True
    mat_outline.use_backface_culling = True
    me.materials.append(mat_skin)
    me.materials.append(mat_outline)

    # Shape keys starting at non-zero hero values + driver referencing HeroRig!
    head.shape_key_add(name="Basis", from_mix=False)
    kb_blink = head.shape_key_add(name="eyeBlinkLeft", from_mix=False)
    kb_smile = head.shape_key_add(name="mouthSmile", from_mix=False)
    for vi, v in enumerate(me.vertices):
        co = v.co.copy()
        if co.z > 0.01 and co.y < -0.02:
            kb_blink.data[vi].co = co + Vector((0.0, 0.0, -0.014))
        else:
            kb_blink.data[vi].co = co
        if co.z < -0.02 and co.y < -0.02:
            kb_smile.data[vi].co = co + Vector((0.0, 0.0, 0.008))
        else:
            kb_smile.data[vi].co = co
    kb_blink.value = 0.35
    kb_smile.value = 0.25
    fc = head.data.shape_keys.driver_add('key_blocks["mouthSmile"].value')
    fc.driver.type = "SCRIPTED"
    fc.driver.expression = "min(1.0, max(0.0, v))"
    dv = fc.driver.variables.new()
    dv.name = "v"
    dv.type = "TRANSFORMS"
    dv.targets[0].id = arm_obj
    dv.targets[0].bone_target = "jaw"
    dv.targets[0].transform_type = "LOC_Z"

    # Give vertices 5 deform weights (>4) to verify phone skin reduction to <=4!
    for bn in ("head", "neck", "jaw", "cheek.L", "cheek.R"):
        vg = head.vertex_groups.new(name=bn)
        vg.add(list(range(len(me.vertices))), 0.2, "REPLACE")
    head.modifiers.new("Armature", "ARMATURE").object = arm_obj
    sol = head.modifiers.new("Outline_Shell", "SOLIDIFY")
    sol.thickness = 0.004
    sol.offset = 1.0
    sol.use_flip_normals = True
    sol.material_offset = 1

    # 2. Hero Skirt (cylindrical cloth mesh with WaistPin + angelo_spring_hem + CLOTH modifier + 2048px normal map).
    n_th, n_z = 24, 10
    verts, faces = [], []
    for zi in range(n_z):
        frac = zi / (n_z - 1)
        r = 0.14 * (1.0 - frac) + 0.26 * frac
        z = 0.96 - 0.42 * frac
        for ti in range(n_th):
            th = 2.0 * math.pi * ti / n_th
            verts.append((r * math.cos(th), r * math.sin(th), z))
    for zi in range(n_z - 1):
        for ti in range(n_th):
            tn = (ti + 1) % n_th
            a, b = zi * n_th + ti, zi * n_th + tn
            c, d = (zi + 1) * n_th + tn, (zi + 1) * n_th + ti
            faces.append((a, b, c, d))
    sk_me = bpy.data.meshes.new("HeroSkirt_Mesh")
    sk_me.from_pydata(verts, [], faces)
    sk_me.update()
    skirt = bpy.data.objects.new("HeroSkirt", sk_me)
    scn.collection.objects.link(skirt)
    skirt.parent = arm_obj
    vg_pelvis = skirt.vertex_groups.new(name="pelvis")
    vg_pin = skirt.vertex_groups.new(name="WaistPin")
    vg_spr = skirt.vertex_groups.new(name="angelo_spring_hem")
    for vi, co in enumerate(verts):
        vg_pelvis.add([vi], 1.0, "REPLACE")
        frac = max(0.0, min(1.0, (0.96 - co[2]) / 0.42))
        if frac < 0.15:
            vg_pin.add([vi], 1.0, "REPLACE")
        if frac > 0.12:
            vg_spr.add([vi], min(1.0, (frac - 0.12) / 0.88), "REPLACE")
    skirt.modifiers.new("Armature", "ARMATURE").object = arm_obj
    cmod = skirt.modifiers.new("Cloth", "CLOTH")
    cmod.settings.vertex_group_mass = "WaistPin"

    # 2048x2048 normal map on skirt material to test role-aware ASTC 4x4 + downscale.
    nimg = bpy.data.images.new("HeroSkirt_Normal", width=tex_size, height=tex_size, alpha=False)
    nrgba = np.tile(np.array([0.5, 0.5, 1.0, 1.0], np.float32), tex_size * tex_size)
    nimg.pixels.foreach_set(nrgba)
    nimg.colorspace_settings.name = "Non-Color"
    nimg.pack()
    mat_sk = bpy.data.materials.new("HeroSkirtMat")
    mat_sk.use_nodes = True
    snt = mat_sk.node_tree
    sbsdf = next(n for n in snt.nodes if n.type == "BSDF_PRINCIPLED")
    ntex = snt.nodes.new("ShaderNodeTexImage"); ntex.image = nimg
    nmap = snt.nodes.new("ShaderNodeNormalMap")
    snt.links.new(ntex.outputs["Color"], nmap.inputs["Color"])
    snt.links.new(nmap.outputs["Normal"], sbsdf.inputs["Normal"])
    sk_me.materials.append(mat_sk)
    bpy.context.view_layer.update()
    return arm_obj, head, skirt


class TestBlenderV400PhonePipeline(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        for cls in (ANGELO_OT_cloth_to_bones, ANGELO_OT_full_to_phone_model):
            if not hasattr(bpy.types, cls.__name__):
                bpy.utils.register_class(cls)

    def test_char_lod_expression_welding_uvs_colors_outlines_and_painted_lines(self):
        arm, head, _skirt = _build_hero_assembly()
        ctx = _LiveCtx()
        res = apply_char_lod_chain(ctx, head, {
            "kind": "char_lod_chain", "target": head.name,
            "parameters": {
                "ratios": [0.50], "armature": arm.name, "protect_morph_weight": 2.0,
                "protect_painted_lines": True, "line_weight_group": None, "line_threshold": 0.22,
                "preserve_outlines": True, "weld_expressions": True,
                "preserve_shape_keys": True, "preserve_drivers": True,
                "reduce_skin_weights": True, "max_bone_influences": 4,
                "collection_name": "HeroHead_LODs", "lod_prefix": "HeroHead",
            },
        })
        lod1 = bpy.data.objects.get("HeroHead_LOD1")
        self.assertIsNotNone(lod1)
        lod_info = res["char_lod_chain"]["lods"][0]
        # Expression welding must eliminate UV-seam vertex duplication on the UV sphere!
        self.assertGreater(lod_info["welded_vertices"], 0)
        self.assertGreater(lod_info["painted_lines_protected"], 0)
        # ALL UV layers, ALL color attributes (POINT + CORNER), and Solidify outline shell preserved!
        self.assertEqual([u.name for u in lod1.data.uv_layers], ["UVMap", "FaceDetailUV"])
        self.assertIn("InkMask", lod1.data.color_attributes)
        self.assertIn("ShadowTint", lod1.data.color_attributes)
        self.assertEqual(lod1.data.color_attributes["InkMask"].domain, "POINT")
        self.assertEqual(lod1.data.color_attributes["ShadowTint"].domain, "CORNER")
        out_mod = lod1.modifiers.get("Outline_Shell")
        self.assertIsNotNone(out_mod)
        self.assertEqual(out_mod.type, "SOLIDIFY")
        self.assertTrue(out_mod.use_flip_normals)
        self.assertEqual(out_mod.material_offset, 1)
        self.assertEqual(len(lod1.data.materials), 2)
        # Shape keys & drivers preserved!
        self.assertIn("eyeBlinkLeft", lod1.data.shape_keys.key_blocks)
        self.assertEqual(lod_info["shape_keys"]["drivers_copied"], 1)

    def test_cloth_to_bones_standalone_and_operator(self):
        arm, _head, skirt = _build_hero_assembly()
        scn = bpy.context.scene
        scn.frame_start, scn.frame_end = 1, 6
        bones_before = len(arm.data.bones)
        rec = convert_cloth_to_bones(
            skirt, armature_obj=arm, num_chains=4, bones_per_chain=3, max_influences=4,
            bake_animation=True, frame_start=1, frame_end=6, remove_cloth_modifier=True,
            scene=scn, view_layer=bpy.context.view_layer,
        )
        self.assertEqual(rec["anchor_bone"], "pelvis")
        self.assertEqual(rec["chains_created"], 4)
        self.assertEqual(rec["bones_created"], 12)
        self.assertEqual(len(arm.data.bones), bones_before + 12)
        self.assertLessEqual(rec["max_influences"], 4)
        self.assertLess(rec["weight_sum_err"], 1e-4)
        self.assertFalse(any(m.type == "CLOTH" for m in skirt.modifiers))
        # Verify real Blender Cloth simulation frames baked cleanly into an Action via Procrustes SVD!
        self.assertEqual(rec["baked_frames"], 6)
        self.assertIsNotNone(rec["action_name"])
        self.assertIsNotNone(arm.animation_data.action)
        self.assertIn("angelo_spring_chains", arm)
        meta = json.loads(arm["angelo_spring_chains"])
        self.assertEqual(len(meta), 4)
        for bn in rec["bone_names"]:
            self.assertIn("angelo_spring_chain", arm.data.bones[bn])
        # Verify root bones are parented to pelvis!
        for ch in meta:
            self.assertEqual(arm.data.bones[ch["bones"][0]].parent.name, "pelvis")

        # Smoke test bpy.ops.angelo.cloth_to_bones operator directly.
        bpy.ops.object.select_all(action="DESELECT")
        skirt.select_set(True)
        bpy.context.view_layer.objects.active = skirt
        op_ret = bpy.ops.angelo.cloth_to_bones(num_chains=2, bones_per_chain=2, bake_animation=False)
        self.assertEqual(op_ret, {"FINISHED"})

    def test_one_job_full_to_phone_model_non_destructive_and_operator(self):
        arm, head, skirt = _build_hero_assembly()
        hero_head_tris = len(head.data.loop_triangles)
        hero_bones = len(arm.data.bones)

        rec = convert_full_to_phone_model(
            [arm, head, skirt],
            triangle_budget=900,
            max_bone_budget=48,
            max_texture_size=1024,
            max_influences=4,
            protect_painted_lines=True,
            preserve_outlines=True,
            convert_cloth=True,
            cloth_chains=4,
            cloth_bones_per_chain=3,
            bake_cloth_animation=False,
            downscale_textures=True,
            scene=bpy.context.scene,
            view_layer=bpy.context.view_layer,
        )
        # Non-destructive check: hero untouched!
        self.assertEqual(len(arm.data.bones), hero_bones)
        head.data.calc_loop_triangles()
        self.assertEqual(len(head.data.loop_triangles), hero_head_tris)
        self.assertAlmostEqual(head.data.shape_keys.key_blocks["eyeBlinkLeft"].value, 0.35, places=4)
        self.assertTrue(any(m.type == "CLOTH" for m in skirt.modifiers))
        self.assertEqual(tuple(bpy.data.images["HeroHead_BaseColor"].size), (2048, 2048))

        # Phone collection verification!
        self.assertIn(rec["collection"], bpy.data.collections)
        self.assertLess(rec["phone_triangles"], rec["hero_triangles"])
        self.assertGreaterEqual(rec["expressions_preserved"], 2)
        self.assertEqual(rec["drivers_preserved"], 1)
        self.assertGreater(rec["painted_lines_protected"], 0)
        self.assertEqual(rec["cloth_bones_created"], 12)
        self.assertEqual(len(rec["textures_resized"]), 2)

        phone_head = bpy.data.objects[f"{head.name}_Phone"]
        phone_skirt = bpy.data.objects[f"{skirt.name}_Phone"]
        phone_arm = bpy.data.objects[rec["armature"]]
        # Expressions start cleanly at 0.0 on phone model & driver retargeted to phone_arm!
        self.assertAlmostEqual(phone_head.data.shape_keys.key_blocks["eyeBlinkLeft"].value, 0.0, places=5)
        drv = phone_head.data.shape_keys.animation_data.drivers[0].driver
        self.assertEqual(drv.variables[0].targets[0].id, phone_arm)
        # Cloth modifier removed on phone skirt, replaced by lightweight bones!
        self.assertFalse(any(m.type == "CLOTH" for m in phone_skirt.modifiers))
        self.assertIn("angelo_spring_chains", phone_arm)
        # Outline shell, UVs, and color attributes preserved!
        self.assertIsNotNone(phone_head.modifiers.get("Outline_Shell"))
        self.assertEqual(len(phone_head.data.uv_layers), 2)
        self.assertEqual(len(phone_head.data.color_attributes), 2)
        # Budget summary checks!
        bs = rec["budget_summary"]
        self.assertTrue(bs["influences_within_limit"])
        self.assertLessEqual(bs["max_influences"], 4)
        self.assertTrue(bs["within_bone_budget"])
        self.assertEqual(bs["oversize_textures"], [])
        self.assertGreater(bs["texture_memory_astc_bytes"], 0)
        self.assertGreater(bs["texture_memory_etc2_bytes"], 0)
        expected_astc = (
            device_budget.texture_bytes(1024, 1024, "ASTC_6x6", mips=True)
            + device_budget.texture_bytes(1024, 1024, "ASTC_4x4", mips=True)
        )
        self.assertEqual(bs["texture_memory_astc_bytes"], expected_astc)

        # Operator smoke test!
        bpy.ops.object.select_all(action="DESELECT")
        arm.select_set(True)
        bpy.context.view_layer.objects.active = arm
        out = bpy.ops.angelo.full_to_phone_model(
            triangle_budget=1000, max_texture_size=512, cloth_chains=2, cloth_bones_per_chain=2,
            bake_cloth_animation=False, collection_name="OpPhoneTest",
        )
        self.assertEqual(out, {"FINISHED"})
        self.assertIn("OpPhoneTest", bpy.data.collections)

    def test_p1_1_under_budget_tiny_mesh_and_failure_orphan_cleanup(self):
        arm, head, skirt = _build_hero_assembly()
        # 1. Under-budget model (ratio == 1.0) AND tiny <= 12-tri cube + 2-tri quad badge!
        bpy.ops.mesh.primitive_cube_add(size=0.05, location=(0.0, 0.0, 1.8))
        tiny_cube = bpy.context.active_object
        tiny_cube.name = "TinyCube12"
        bpy.ops.mesh.primitive_plane_add(size=0.02, location=(0.0, 0.0, 1.9))
        tiny_quad = bpy.context.active_object
        tiny_quad.name = "TinyQuad2"

        rec = convert_full_to_phone_model(
            [arm, head, skirt, tiny_cube, tiny_quad],
            triangle_budget=50000, max_bone_budget=64, max_texture_size=1024,
            convert_cloth=False, downscale_textures=True, collection_name="UnderBudget_Phone",
            scene=bpy.context.scene, view_layer=bpy.context.view_layer,
        )
        self.assertIn("UnderBudget_Phone", bpy.data.collections)
        self.assertEqual(len(rec["phone_objects"]), 4)
        self.assertTrue(all(m["backend"] == "identity_welded" for m in rec["meshes"]))
        cube_p = bpy.data.objects["TinyCube12_Phone"]; cube_p.data.calc_loop_triangles()
        quad_p = bpy.data.objects["TinyQuad2_Phone"]; quad_p.data.calc_loop_triangles()
        self.assertEqual(len(cube_p.data.loop_triangles), 12)
        self.assertEqual(len(quad_p.data.loop_triangles), 2)

        # 2. Mid-pipeline failure AFTER collection, armature, meshes, cloned materials & packed images MUST leave ZERO orphans!
        from unittest import mock
        from angelo_agent import phone_model_pipeline as _pmp
        stores = ("collections", "objects", "meshes", "armatures", "actions", "materials", "node_groups", "images")
        before = {s: {b.name for b in getattr(bpy.data, s)} for s in stores}
        with mock.patch.object(_pmp, "_measure_phone_collection", side_effect=RuntimeError("injected_failure")):
            with self.assertRaises(RuntimeError):
                convert_full_to_phone_model(
                    [arm, head, skirt], triangle_budget=50000, convert_cloth=False,
                    downscale_textures=True, max_texture_size=512, collection_name="ShouldNotLeak_Phone",
                    scene=bpy.context.scene, view_layer=bpy.context.view_layer,
                )
        after = {s: {b.name for b in getattr(bpy.data, s)} for s in stores}
        self.assertEqual(before, after, f"Leaked datablocks: { {s: after[s] - before[s] for s in stores if after[s] != before[s]} }")

    def test_p1_2_p2_14_p3_cloth_subsurf_cjk_and_animated_pelvis(self):
        arm, _head, skirt = _build_hero_assembly()
        scn = bpy.context.scene
        scn.frame_start, scn.frame_end = 1, 5

        # 1. P2-14 (SUBSURF on cloth mesh): temporarily muted during frame sampling, restored after, succeeds cleanly!
        sub = skirt.modifiers.new("Subsurf", "SUBSURF")
        sub.levels = 1
        skirt.name = "春风十里华美古风汉服长裙摆飘带装饰外袍子甲款"
        self.assertGreater(len(skirt.name.encode("utf-8")), 63)

        # Animate pelvis translating + rotating 45 deg across frames 1..5!
        pb_pelvis = arm.pose.bones["pelvis"]
        pb_pelvis.rotation_mode = "QUATERNION"
        for fr in range(1, 6):
            frac = (fr - 1) / 4.0
            ang = math.radians(45.0 * frac)
            pb_pelvis.location = (0.2 * frac, -0.1 * frac, 0.0)
            pb_pelvis.rotation_quaternion = (math.cos(0.5 * ang), 0.0, 0.0, math.sin(0.5 * ang))
            pb_pelvis.keyframe_insert(data_path="location", frame=fr)
            pb_pelvis.keyframe_insert(data_path="rotation_quaternion", frame=fr)

        rec = convert_cloth_to_bones(
            skirt, armature_obj=arm, num_chains=2, bones_per_chain=2, bake_animation=True,
            frame_start=1, frame_end=5, remove_cloth_modifier=True, scene=scn, view_layer=bpy.context.view_layer,
        )
        self.assertTrue(sub.show_viewport)  # Restored after sampling!
        self.assertEqual(rec["bones_created"], 4)
        for bn in rec["bone_names"]:
            self.assertLessEqual(len(bn.encode("utf-8")), 63)
            self.assertIn(bn, arm.data.bones)
            self.assertIn(bn, arm.pose.bones)

        # 2. P2-14 un-bypassable topology-changing modifier (Geometry Nodes Subdivide) MUST fail BEFORE any mutation!
        bpy.ops.wm.read_factory_settings(use_empty=True)
        arm2, _h2, skirt2 = _build_hero_assembly()
        gn_mod = skirt2.modifiers.new("GNSubdiv", "NODES")
        ng = bpy.data.node_groups.new("SubdivGN", "GeometryNodeTree")
        ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        n_in = ng.nodes.new("NodeGroupInput"); n_out = ng.nodes.new("NodeGroupOutput")
        n_sub = ng.nodes.new("GeometryNodeSubdivideMesh")
        ng.links.new(n_in.outputs["Geometry"], n_sub.inputs["Mesh"])
        ng.links.new(n_sub.outputs["Mesh"], n_out.inputs["Geometry"])
        gn_mod.node_group = ng
        bones_before = len(arm2.data.bones)
        with self.assertRaises(ValueError):
            convert_cloth_to_bones(
                skirt2, armature_obj=arm2, num_chains=2, bones_per_chain=2, bake_animation=True,
                frame_start=1, frame_end=4, scene=bpy.context.scene, view_layer=bpy.context.view_layer,
            )
        self.assertEqual(len(arm2.data.bones), bones_before)
        self.assertNotIn("angelo_spring_chains", arm2)
        self.assertTrue(any(m.type == "CLOTH" for m in skirt2.modifiers))

    def test_p3_shader_node_group_nested_texture_downscale_and_budget(self):
        arm, head, _skirt = _build_hero_assembly()
        # Wrap a 2048x2048 texture inside a nested ShaderNodeGroup on HeroHead!
        grp_img = bpy.data.images.new("GroupNested_2048", width=2048, height=2048, alpha=True)
        grp_img.pixels.foreach_set(np.full(2048 * 2048 * 4, 0.5, dtype=np.float32))
        grp_img.pack()
        nt_grp = bpy.data.node_groups.new("HeroTexGroup", "ShaderNodeTree")
        nt_grp.interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
        g_out = nt_grp.nodes.new("NodeGroupOutput")
        g_tex = nt_grp.nodes.new("ShaderNodeTexImage"); g_tex.image = grp_img
        nt_grp.links.new(g_tex.outputs["Color"], g_out.inputs["Color"])

        mat = head.data.materials[0]
        nt = mat.node_tree
        for nd in list(nt.nodes):
            if nd.type == "TEX_IMAGE":
                nt.nodes.remove(nd)
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        g_nd = nt.nodes.new("ShaderNodeGroup"); g_nd.node_tree = nt_grp
        nt.links.new(g_nd.outputs["Color"], bsdf.inputs["Base Color"])

        rec = convert_full_to_phone_model(
            [arm, head], triangle_budget=50000, max_texture_size=512,
            convert_cloth=False, downscale_textures=True, collection_name="GroupTex_Phone",
            scene=bpy.context.scene, view_layer=bpy.context.view_layer,
        )
        # Hero node group & hero 2048px image MUST remain untouched!
        self.assertEqual(g_tex.image, grp_img)
        self.assertEqual(tuple(grp_img.size), (2048, 2048))
        # Phone material downscaled the nested group texture to 512x512 AND counted it in budget_summary!
        self.assertEqual(len(rec["textures_resized"]), 1)
        self.assertEqual(rec["textures_resized"][0]["source_image"], "GroupNested_2048")
        self.assertEqual(rec["textures_resized"][0]["to_size"], [512, 512])
        bs = rec["budget_summary"]
        self.assertEqual(bs["texture_count"], 1)
        self.assertEqual(bs["oversize_textures"], [])
        self.assertEqual(bs["texture_memory_astc_bytes"], device_budget.texture_bytes(512, 512, "ASTC_6x6", mips=True))

    def test_p2_a_zero_face_edge_only_mesh_is_skipped_not_fatal(self):
        arm, head, _skirt = _build_hero_assembly()
        em = bpy.data.meshes.new("GuideWireMesh")
        em.from_pydata([(0.0, 0.0, 0.0), (0.0, 0.0, 1.0)], [(0, 1)], [])
        em.update()
        guide_obj = bpy.data.objects.new("GuideWire", em)
        bpy.context.scene.collection.objects.link(guide_obj)
        guide_obj.parent = arm
        rec = convert_full_to_phone_model(
            [arm, head, guide_obj], triangle_budget=50000, convert_cloth=False,
            downscale_textures=False, collection_name="SkipEmpty_Phone",
            scene=bpy.context.scene, view_layer=bpy.context.view_layer,
        )
        self.assertEqual(rec["skipped_empty_meshes"], ["GuideWire"])
        self.assertEqual(rec["phone_objects"], ["HeroHead_Phone"])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestBlenderV400PhonePipeline)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    print("ANGELO_V400_PHONE_PIPELINE_TEST_OK", flush=True)
