# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 E2E verification for Conform Decals & Live Procedural Weathering Studio."""

from __future__ import annotations

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import unittest
from pathlib import Path

import addon_utils
import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

addon_utils.enable("angelo_agent", default_set=False, persistent=False)
import angelo_agent  # noqa: E402
from angelo_agent import action_schema_types, decal, decal_bake, decal_ops, decal_tool, decal_verify  # noqa: E402
from angelo_agent.studios.material_manager.signature import compute_material_signature  # noqa: E402
from angelo_agent.studios.shader_translate.ops import apply_shader_translate_ops  # noqa: E402
from angelo_agent.studios.weathering.ops import apply_weathering_ops  # noqa: E402
from angelo_agent.studios.weathering.spec import (  # noqa: E402
    DECAY_MODIFIER_NAME,
    MASK_ATTR_NAMES,
    MASKS_MODIFIER_NAME,
    SHADER_SPLICE_PROP,
    WEATHERING_SCHEMA,
)


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    from angelo_agent.studios.weathering.props import ensure_registered
    ensure_registered()


def _make_pipe(name="Pipe", radius=0.4, depth=2.0, segs=32):
    bpy.ops.mesh.primitive_cylinder_add(vertices=segs, radius=radius, depth=depth, location=(0.0, 0.0, 1.0))
    obj = bpy.context.active_object
    obj.name = name
    mat = bpy.data.materials.new(f"{name}_Mat")
    mat.use_nodes = True
    obj.data.materials.append(mat)
    return obj


def _make_corrugated_sheet(name="CorrugatedWall", open_shell=True):
    mesh = bpy.data.meshes.new(name)
    nx, ny = 40, 12
    xs = np.linspace(-1.5, 1.5, nx + 1)
    zs = np.linspace(0.0, 2.0, ny + 1)
    verts = []
    for iz in range(ny + 1):
        for ix in range(nx + 1):
            y = 0.05 * math.sin(2.0 * math.pi * 3.0 * xs[ix])
            verts.append((float(xs[ix]), float(y), float(zs[iz])))
    faces = []
    for iz in range(ny):
        for ix in range(nx):
            v00 = iz * (nx + 1) + ix
            v10 = v00 + 1
            v11 = v00 + (nx + 1) + 1
            v01 = v00 + (nx + 1)
            faces.append((v00, v10, v11, v01))
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    # Add clean planar UVs for baking tests.
    uv = mesh.uv_layers.new(name="UVMap")
    for poly in mesh.polygons:
        for li in poly.loop_indices:
            v = mesh.vertices[mesh.loops[li].vertex_index].co
            uv.data[li].uv = ((v.x + 1.5) / 3.0, v.z / 2.0)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    mat = bpy.data.materials.new(f"{name}_Mat")
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (0.35, 0.39, 0.42, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.75
    bsdf.inputs["Roughness"].default_value = 0.45
    obj.data.materials.append(mat)
    return obj


class ConformDecalsAndWeatheringE2ETests(unittest.TestCase):
    def setUp(self):
        _reset_scene()

    def test_conform_decal_pipe_wrap_vs_planar_and_bake(self):
        pipe = _make_pipe("Pipe", radius=0.4, depth=2.0, segs=32)
        bpy.context.view_layer.update()

        # 200-degree circumference wrap on pipe: radius 0.4 -> arc = 0.4 * 200 deg = 1.396 m
        arc_w = 0.4 * math.radians(200.0)
        dec_c, checks_c, _ = decal_tool.run(pipe, {
            "decal": "hazard_stripes",
            "towards": [1.0, 0.0, 0.0],
            "size": [arc_w, 0.35],
            "projection": "CONFORM",
            "angle": 175.0,
            "crease": 75.0,
        })
        self.assertEqual(len(dec_c), 1)
        d = dec_c[0]
        self.assertEqual(d.angelo_decal.projection, "CONFORM")
        facts = decal_verify.decal_facts(d)
        self.assertGreater(facts["coverage"], 0.97)
        self.assertLessEqual(facts["normal_error_deg"], 2.0)
        self.assertGreaterEqual(facts["lift_min"], 0.25)
        self.assertLessEqual(facts["lift_max"], 2.5)
        # Wrapped decal reaches past x = 0 into the back half (x < -0.05) of the pipe!
        world_x = [((d.matrix_world @ v.co).x) for v in d.data.vertices]
        self.assertLess(min(world_x), -0.05)

        # Bake Conform decal down into Pipe's UVs.
        steps = decal_bake.bake_steps(bpy.context, pipe, 512)
        for _ in steps:
            pass
        self.assertTrue(d.angelo_decal.baked)

    def test_conform_decal_on_rigged_arm_deforms_cleanly(self):
        bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.12, depth=1.2, location=(0.0, 0.0, 0.6))
        arm_mesh = bpy.context.active_object
        arm_mesh.name = "RiggedArm"
        # Apply location so local Z spans [0.0, 1.2], matching the Armature bones at origin.
        bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
        # Subdivide lengthwise so arm bends smoothly.
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.subdivide(number_cuts=6)
        bpy.ops.object.mode_set(mode="OBJECT")

        arm_data = bpy.data.armatures.new("ArmRig")
        arm_obj = bpy.data.objects.new("ArmRig", arm_data)
        bpy.context.scene.collection.objects.link(arm_obj)
        bpy.context.view_layer.objects.active = arm_obj
        bpy.ops.object.mode_set(mode="EDIT")
        b0 = arm_data.edit_bones.new("Upper")
        b0.head, b0.tail = (0, 0, 0), (0, 0, 0.6)
        b1 = arm_data.edit_bones.new("Lower")
        b1.head, b1.tail = (0, 0, 0.6), (0, 0, 1.2)
        b1.parent = b0
        bpy.ops.object.mode_set(mode="OBJECT")

        vg0 = arm_mesh.vertex_groups.new(name="Upper")
        vg1 = arm_mesh.vertex_groups.new(name="Lower")
        for v in arm_mesh.data.vertices:
            if v.co.z <= 0.6:
                vg0.add([v.index], 1.0, "REPLACE")
            else:
                vg1.add([v.index], 1.0, "REPLACE")
        amod = arm_mesh.modifiers.new("Armature", "ARMATURE")
        amod.object = arm_obj
        bpy.context.view_layer.update()

        decals, _, _ = decal_tool.run(arm_mesh, {
            "decal": "warning_sign",
            "towards": [1.0, 0.0, 0.0],
            "at": [0.12, 0.0, 0.9],
            "use_at": True,
            "size": [0.35, 0.25],
            "projection": "CONFORM",
            "angle": 175.0,
        })
        d = decals[0]
        self.assertIsNotNone(d.modifiers.get(decal.DEFORM_NAME))
        self.assertTrue(d.modifiers[decal.DEFORM_NAME].is_bound)

        # Capture rest-pose decal centroid before bending the arm.
        rest_pts = np.array([list(d.matrix_world @ v.co) for v in d.data.vertices], dtype=np.float64)
        rest_center = rest_pts.mean(axis=0)

        # Bend Lower bone by 45 deg (around bone local Z, perpendicular to bone axis Y) and verify decal follows!
        arm_obj.pose.bones["Lower"].rotation_mode = "XYZ"
        arm_obj.pose.bones["Lower"].rotation_euler = (0.0, 0.0, -math.radians(45.0))
        bpy.context.view_layer.update()
        deps = bpy.context.evaluated_depsgraph_get()
        ev_d = d.evaluated_get(deps)
        em = ev_d.to_mesh()
        try:
            pts = np.array([list(ev_d.matrix_world @ v.co) for v in em.vertices], dtype=np.float64)
            disp = float(np.linalg.norm(pts.mean(axis=0) - rest_center))
            self.assertGreater(disp, 0.18)
        finally:
            ev_d.to_mesh_clear()

    def test_weathering_masks_shared_material_fingerprint_and_remove(self):
        # 3 objects sharing ONE Principled material: A & B weathered, C untouched (strength=0)!
        shared = bpy.data.materials.new("SharedConcrete")
        shared.use_nodes = True
        bsdf = next(n for n in shared.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        bsdf.inputs["Base Color"].default_value = (0.55, 0.54, 0.52, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.65
        sig_before, skip_before = compute_material_signature(shared)
        self.assertIsNone(skip_before)

        bpy.ops.mesh.primitive_plane_add(size=10.0, location=(0.0, 0.0, 0.0))
        ground = bpy.context.active_object
        ground.name = "Ground"

        objs = []
        for idx, nm in enumerate(("WallA", "WallB", "WallC_Unweathered")):
            bpy.ops.mesh.primitive_cube_add(size=1.2, location=(idx * 2.5, 0.0, 0.6))
            o = bpy.context.active_object
            o.name = nm
            o.data.materials.append(shared)
            objs.append(o)

        bpy.ops.mesh.primitive_cylinder_add(radius=0.3, depth=1.0, location=(0.75, 0.0, 0.5))
        barrel = bpy.context.active_object
        barrel.name = "Barrel"
        bpy.context.view_layer.update()

        # ADD_MASKS on WallA with VERTEX (topology unchanged!) and WallB with AUTO (adaptive subdiv!)
        v_before = len(objs[0].data.vertices)
        rec_m = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {
                "operation": "ADD_MASKS",
                "target_objects": ["WallA"],
                "ground_object": "Ground",
                "contact_objects": ["Barrel"],
                "mask_detail": "VERTEX",
            },
        })
        self.assertTrue(rec_m["ok"], rec_m)
        self.assertTrue(rec_m["measured"]["targets"][0]["topology_safe"])
        self.assertEqual(len(objs[0].data.vertices), v_before)
        masks_a = rec_m["measured"]["targets"][0]["masks"]
        for aname in MASK_ATTR_NAMES:
            self.assertIn(aname, masks_a)
        self.assertGreater(masks_a["angelo_w_ground"]["max"], 0.8)
        # 8-vertex cube corners sit at y=+-0.6 (~0.35 m from barrel at y=0), so VERTEX mask reads ~0.20.
        self.assertGreater(masks_a["angelo_w_proximity"]["max"], 0.15)

        # AUTO mode on low-poly WallB (with nearby BarrelB) auto-subdivides for crisp > 0.85 contact gradient!
        bpy.ops.mesh.primitive_cylinder_add(radius=0.3, depth=1.0, location=(3.25, 0.0, 0.5))
        barrel_b = bpy.context.active_object
        barrel_b.name = "BarrelB"
        bpy.context.view_layer.update()
        rec_mb = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {
                "operation": "ADD_MASKS",
                "target_objects": ["WallB"],
                "ground_object": "Ground",
                "contact_objects": ["BarrelB"],
                "mask_detail": "AUTO",
            },
        })
        self.assertTrue(rec_mb["ok"], rec_mb)
        self.assertGreater(rec_mb["measured"]["targets"][0]["subdiv_levels"], 0)
        self.assertGreater(rec_mb["measured"]["targets"][0]["masks"]["angelo_w_proximity"]["max"], 0.85)

        # APPLY_SHADER on WallA & WallB (shared material spliced once; WallC stays strength == 0).
        rec_s = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {
                "operation": "APPLY_SHADER",
                "target_objects": ["WallA", "WallB"],
                "preset": "RUSTED_CORRUGATED",
            },
        })
        self.assertTrue(rec_s["ok"], rec_s)
        self.assertIn(SHADER_SPLICE_PROP, shared)
        self.assertGreater(objs[0].angelo_weathering.strength, 0.9)
        self.assertEqual(objs[2].angelo_weathering.strength, 0.0)

        # Shader translator MUST flag weathered material as bake_needed (never silent grey!).
        rec_tr = apply_shader_translate_ops(bpy.context, {
            "kind": "shader_translate_ops",
            "parameters": {"operation": "INSPECT", "material_name": shared.name, "target": "UE5"},
        })
        self.assertTrue(rec_tr["ok"], rec_tr)
        tr_entry = rec_tr["measured"]["materials"][0]
        self.assertGreater(rec_tr["measured"]["grey_risk"], 0)
        self.assertIn("base_color", tr_entry["targets"]["UE5"]["bake_needed"])

        # Removing only WallA keeps shared material spliced for WallB.
        apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "REMOVE", "target_objects": ["WallA"]},
        })
        self.assertIn(SHADER_SPLICE_PROP, shared)

        # Removing WallB too must unsplice and match EXACT pre-splice SHA-256 fingerprint!
        apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "REMOVE", "target_objects": ["WallB"]},
        })
        self.assertNotIn(SHADER_SPLICE_PROP, shared)
        sig_after, skip_after = compute_material_signature(shared)
        self.assertIsNone(skip_after)
        self.assertEqual(sig_before, sig_after)

    def test_cycle_refusal_freeze_shell_decay_scatter_growth_bake_and_recipe(self):
        bpy.ops.mesh.primitive_plane_add(size=8.0, location=(0.0, 0.0, 0.0))
        ground = bpy.context.active_object
        ground.name = "Terrain"

        wall = _make_corrugated_sheet("Shack_Wall")
        bpy.ops.mesh.primitive_ico_sphere_add(radius=0.06, location=(5.0, 5.0, 0.0))
        pebble = bpy.context.active_object
        pebble.name = "DebrisPebble"

        bpy.ops.mesh.primitive_cube_add(size=0.8, location=(0.0, -0.45, 0.4))
        barrel = bpy.context.active_object
        barrel.name = "Barrel"
        bpy.context.view_layer.update()

        # 1. Dependency cycle check: Wall -> Barrel, then Barrel -> Wall MUST refuse WT_DEPENDENCY_CYCLE.
        r1 = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "ADD_MASKS", "target_objects": ["Shack_Wall"], "contact_objects": ["Barrel"], "mask_detail": "VERTEX"},
        })
        self.assertTrue(r1["ok"], r1)
        r_cyc = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "ADD_MASKS", "target_objects": ["Barrel"], "contact_objects": ["Shack_Wall"], "mask_detail": "VERTEX"},
        })
        self.assertFalse(r_cyc["ok"])
        self.assertEqual(r_cyc["code"], "WT_DEPENDENCY_CYCLE")

        # 2. FREEZE writes attributes into base mesh and removes live dependency -> Barrel -> Wall now allowed!
        r_frz = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "FREEZE", "target_objects": ["Shack_Wall"]},
        })
        self.assertTrue(r_frz["ok"], r_frz)
        self.assertIsNone(wall.modifiers.get(MASKS_MODIFIER_NAME))
        self.assertIn("angelo_w_proximity", wall.data.attributes)

        # 3. Full POST_APOC_SHACK RECIPE (masks + shader + thin-shell decay + scatter around + ivy growth)!
        r_rec = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {
                "operation": "RECIPE",
                "preset": "POST_APOC_SHACK",
                "target_objects": ["Shack_Wall"],
                "ground_object": "Terrain",
                "contact_objects": ["Barrel"],
                "scatter_assets": ["DebrisPebble"],
                "scatter_on": "GROUND",
                "scatter_density": 6.0,
                "growth_mode": "IVY",
                "dent_depth_m": 0.015,
                "erosion": 0.25,
                "mask_detail": "VERTEX",
            },
        })
        self.assertTrue(r_rec["ok"], r_rec)
        self.assertIsNotNone(wall.modifiers.get(DECAY_MODIFIER_NAME))
        self.assertIsNotNone(wall.modifiers.get(MASKS_MODIFIER_NAME))
        self.assertTrue(len(r_rec["measured"]["scatter"]["scatter_objects"]) == 1)
        self.assertTrue(len(r_rec["measured"]["growth"]["growth_objects"]) == 1)

        # 4. Conform decal on weathered corrugated wall inherits angelo_w_* attributes + locks cut_holes!
        decals, _, _ = decal_tool.run(wall, {
            "decal": "warning_sign",
            "towards": [0.0, 1.0, 0.0],
            "at": [0.0, 0.0, 1.0],
            "use_at": True,
            "size": [0.7, 0.7],
            "projection": "CONFORM",
            "angle": 175.0,
        })
        self.assertIn("angelo_w_ground", decals[0].data.attributes)
        self.assertTrue(decal.sync_weathering_only(decals[0]))

        # cut_holes MUST refuse with WT_TOPOLOGY_LOCKED while decal is bound!
        r_cut_ref = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "SHELL_DECAY", "target_objects": ["Shack_Wall"], "cut_holes": True, "erosion": 0.4},
        })
        self.assertFalse(r_cut_ref["ok"])
        self.assertEqual(r_cut_ref["code"], "WT_TOPOLOGY_LOCKED")

        # 5. BAKE 4-channel RGBA mask atlas to disk (and re-bake reuses image in-place W7).
        with tempfile.TemporaryDirectory() as td:
            r_bake = apply_weathering_ops(bpy.context, {
                "kind": "weathering_ops",
                "parameters": {"operation": "BAKE", "target_objects": ["Shack_Wall"], "bake_resolution": "512", "output_dir": td},
            })
            self.assertTrue(r_bake["ok"], r_bake)
            entry = r_bake["measured"]["baked"][0]
            self.assertGreater(entry["bytes"], 500)
            self.assertGreater(entry["coverage_ratio"], 0.8)
            img_ref = bpy.data.images.get(entry["image"])
            r_bake2 = apply_weathering_ops(bpy.context, {
                "kind": "weathering_ops",
                "parameters": {"operation": "BAKE", "target_objects": ["Shack_Wall"], "bake_resolution": "512", "output_dir": td},
            })
            self.assertTrue(r_bake2["ok"], r_bake2)
            self.assertIs(bpy.data.images.get(entry["image"]), img_ref)

    def test_fbx_rotated_scaled_world_masks_and_agent_preset_defaults(self):
        # W1: FBX-style object (rot_x=90 deg, scale=0.01, mesh 100x larger) evaluates masks in WORLD space!
        bpy.ops.mesh.primitive_plane_add(size=10.0, location=(0.0, 0.0, 0.0))
        ground = bpy.context.active_object
        ground.name = "GroundFBX"

        bpy.ops.mesh.primitive_cube_add(size=100.0, location=(0.0, 0.0, 0.5))
        fbx = bpy.context.active_object
        fbx.name = "FBX_Prop"
        fbx.rotation_euler = (math.radians(90.0), 0.0, 0.0)
        fbx.scale = (0.01, 0.01, 0.01)
        bpy.context.view_layer.update()

        # S1: validate parameters through schema (as agent scene_program does) with ONLY preset specified.
        validated = action_schema_types._validate(
            {"operation": "RECIPE", "preset": "POST_APOC_SHACK", "target_objects": ["FBX_Prop"], "ground_object": "GroundFBX"},
            WEATHERING_SCHEMA,
            "weathering_ops",
        )
        r_fbx = apply_weathering_ops(bpy.context, {"kind": "weathering_ops", "parameters": validated})
        self.assertTrue(r_fbx["ok"], r_fbx)
        # Preset POST_APOC_SHACK must have applied shell decay + ivy growth automatically through validated schema!
        self.assertEqual(len(r_fbx["measured"]["shell_decay"]), 1)
        self.assertIsNotNone(r_fbx["measured"]["growth"])
        self.assertEqual(len(r_fbx["measured"]["growth"]["growth_objects"]), 1)
        # World-space masks on rotated/scaled FBX prop must detect ground at world z=0 AND world +Z top slope!
        r_ins = apply_weathering_ops(bpy.context, {"kind": "weathering_ops", "parameters": {"operation": "INSPECT", "target_objects": ["FBX_Prop"]}})
        self.assertFalse(r_ins["scene_changed"])
        masks = r_ins["measured"]["targets"][0]["masks"]
        self.assertGreater(masks["angelo_w_ground"]["max"], 0.85)
        self.assertGreater(masks["angelo_w_slope_up"]["max"], 0.85)
        # RECIPE itself also returns mask stats directly (no extra INSPECT roundtrip needed).
        self.assertIn("masks", r_fbx["measured"]["masks"][0])
        self.assertGreater(r_fbx["measured"]["masks"][0]["masks"]["angelo_w_ground"]["max"], 0.85)

    def test_multimaterial_index_preserved_and_zero_strength_shared_safety(self):
        # P0 #1: REMOVE must never clear material slots / wipe polygon.material_index on multi-material meshes.
        mat0 = bpy.data.materials.new("MultiMat0")
        mat0.use_nodes = True
        mat1 = bpy.data.materials.new("MultiMat1")
        mat1.use_nodes = True

        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.5))
        cube = bpy.context.active_object
        cube.name = "MultiCube"
        cube.data.materials.append(mat0)
        cube.data.materials.append(mat1)
        for i, poly in enumerate(cube.data.polygons):
            poly.material_index = 1 if i >= 3 else 0
        orig_indices = [p.material_index for p in cube.data.polygons]

        # Give mat0 a second user so single_user_materials=True actually replaces slot 0!
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(3.0, 0.0, 0.5))
        other = bpy.context.active_object
        other.name = "Mat0OtherUser"
        other.data.materials.append(mat0)
        bpy.context.view_layer.update()

        r_sh = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {
                "operation": "APPLY_SHADER",
                "target_objects": ["MultiCube"],
                "preset": "RUSTED_CORRUGATED",
                "single_user_materials": True,
            },
        })
        self.assertTrue(r_sh["ok"], r_sh)
        self.assertNotEqual(cube.material_slots[0].material, mat0)

        r_rm = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "REMOVE", "target_objects": ["MultiCube"]},
        })
        self.assertTrue(r_rm["ok"], r_rm)
        self.assertEqual([p.material_index for p in cube.data.polygons], orig_indices)
        self.assertEqual(cube.material_slots[0].material, mat0)
        self.assertEqual(cube.material_slots[1].material, mat1)

        # P0 #2: Shared material stays spliced when second weathered object has strength temporarily at 0.0!
        r_both = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {
                "operation": "APPLY_SHADER",
                "target_objects": ["MultiCube", "Mat0OtherUser"],
                "preset": "URBAN_GRIME",
            },
        })
        self.assertTrue(r_both["ok"], r_both)
        self.assertIn(SHADER_SPLICE_PROP, mat0)
        other.angelo_weathering.strength = 0.0  # Artist temporarily muted strength on Mat0OtherUser
        apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "REMOVE", "target_objects": ["MultiCube"]},
        })
        self.assertIn(SHADER_SPLICE_PROP, mat0, "Shared material must stay spliced while another weathered object exists")

    def test_pbr_bake_world_scale_shell_decay_and_agent_recovery_hints(self):
        from angelo_agent.studios.weathering.panel import ANGELO_PT_weathering

        wall = _make_corrugated_sheet("BakeSheet")
        bpy.ops.mesh.primitive_plane_add(size=6.0, location=(0.0, 0.0, 0.0))
        ground = bpy.context.active_object
        ground.name = "BakeGround"
        bpy.context.view_layer.update()

        # Unweathered panel poll is False; weathered is True.
        ctx_un = type("C", (), {"object": wall})()
        self.assertFalse(ANGELO_PT_weathering.poll(ctx_un))

        # Standalone SHELL_DECAY without erosion param must NOT silently turn on alpha erosion (P1 #8).
        r_sd = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "SHELL_DECAY", "target_objects": ["BakeSheet"], "dent_depth_m": 0.01},
        })
        self.assertTrue(r_sd["ok"], r_sd)
        self.assertEqual(wall.angelo_weathering.erosion, 0.0)

        # World-scale dent depth on FBX-scaled (0.01) mesh must displace in world metres (not 1/100th).
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=12, y_subdivisions=12, size=100.0, location=(4.0, 0.0, 0.5))
        fbx_sheet = bpy.context.active_object
        fbx_sheet.name = "FBX_Sheet"
        fbx_sheet.scale = (0.01, 0.01, 0.01)
        bpy.context.view_layer.update()
        apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "SHELL_DECAY", "target_objects": ["FBX_Sheet"], "dent_depth_m": 0.05},
        })
        deps = bpy.context.evaluated_depsgraph_get()
        ev = fbx_sheet.evaluated_get(deps)
        em = ev.to_mesh()
        try:
            zs = [((ev.matrix_world @ v.co).z - 0.5) for v in em.vertices]
            max_world_disp = max(abs(z) for z in zs)
            self.assertGreater(max_world_disp, 0.015, f"Expected world-metre dent displacement, got {max_world_disp}")
        finally:
            ev.to_mesh_clear()

        # Apply full RECIPE + verify panel poll, DIAGNOSE enrichment, and both MASK_ATLAS (STRAIGHT alpha) & PBR bakes!
        r_rec = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {
                "operation": "RECIPE",
                "preset": "RUSTED_CORRUGATED",
                "target_objects": ["BakeSheet"],
                "ground_object": "BakeGround",
                "mask_detail": "VERTEX",
            },
        })
        self.assertTrue(r_rec["ok"], r_rec)
        self.assertTrue(ANGELO_PT_weathering.poll(ctx_un))

        r_diag = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "DIAGNOSE", "target_objects": ["BakeSheet"]},
        })
        self.assertTrue(r_diag["ok"], r_diag)
        dt = r_diag["measured"]["targets"][0]
        self.assertIn("knobs", dt)
        self.assertIn("topology_locked", dt)
        self.assertIn("missing_refs", dt)
        self.assertIn("recommended_fixes", dt)

        # Agent recovery hints on WT_NO_TARGET & WT_DEPENDENCY_CYCLE.
        r_miss = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "ADD_MASKS", "target_objects": ["BakeSheeet"]},
        })
        self.assertFalse(r_miss["ok"])
        self.assertEqual(r_miss["code"], "WT_NO_TARGET")
        self.assertIn("BakeSheet", r_miss.get("nearest_matches", ()))

        r_cyc = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {"operation": "ADD_MASKS", "target_objects": ["BakeGround"], "contact_objects": ["BakeSheet"]},
        })
        self.assertFalse(r_cyc["ok"])
        self.assertEqual(r_cyc["code"], "WT_DEPENDENCY_CYCLE")
        self.assertEqual((r_cyc.get("recovery") or {}).get("parameters", {}).get("operation"), "FREEZE")

        # Bake MASK_ATLAS (STRAIGHT alpha) and PBR (4 Cycles maps via Emit/Roughness/Normal) on metallic sheet!
        prev_engine = bpy.context.scene.render.engine
        with tempfile.TemporaryDirectory() as td:
            r_ma = apply_weathering_ops(bpy.context, {
                "kind": "weathering_ops",
                "parameters": {
                    "operation": "BAKE", "target_objects": ["BakeSheet"],
                    "bake_mode": "MASK_ATLAS", "bake_resolution": "512", "output_dir": td,
                },
            })
            self.assertTrue(r_ma["ok"], r_ma)
            img_ma = bpy.data.images.get(r_ma["measured"]["baked"][0]["image"])
            self.assertEqual(img_ma.alpha_mode, "STRAIGHT")

            r_pbr = apply_weathering_ops(bpy.context, {
                "kind": "weathering_ops",
                "parameters": {
                    "operation": "BAKE", "target_objects": ["BakeSheet"],
                    "bake_mode": "PBR", "bake_resolution": "512", "output_dir": td,
                },
            })
            self.assertTrue(r_pbr["ok"], r_pbr)
            b_pbr = r_pbr["measured"]["baked"][0]
            self.assertEqual(b_pbr["mode"], "PBR")
            for chan in ("basecolor", "roughness", "metallic", "normal"):
                self.assertIn(chan, b_pbr["maps"])
                self.assertGreater(b_pbr["maps"][chan]["bytes"], 200)
            # Base Color baked via Emit must NOT be black on metallic sheet!
            bc_img = bpy.data.images.get(b_pbr["maps"]["basecolor"]["image"])
            px = np.empty(len(bc_img.pixels), dtype=np.float32)
            bc_img.pixels.foreach_get(px)
            self.assertGreater(float(px.reshape(-1, 4)[:, :3].mean()), 0.15)
        self.assertEqual(bpy.context.scene.render.engine, prev_engine)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ConformDecalsAndWeatheringE2ETests)
    test_names = [t.id().split(".")[-1] for t in suite]
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    qa_dir = os.environ.get("ANGELO_QA_DIR")
    if qa_dir:
        out_dir = Path(qa_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        failed_names = {t.id().split(".")[-1] for t, _ in result.failures + result.errors}
        checks = {name: name not in failed_names for name in test_names}
        (out_dir / "decals-weathering-e2e.json").write_text(
            json.dumps({"success": result.wasSuccessful(), "checks": checks}, indent=2),
            encoding="utf-8",
        )
    if result.wasSuccessful():
        print("ANGELO_DECALS_WEATHERING_E2E_OK")
    sys.exit(0 if result.wasSuccessful() else 1)
