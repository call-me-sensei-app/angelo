# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 E2E suite for Angelo v4.0.0 Photo Peel Studio."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
from pathlib import Path
import struct
import tempfile
import unittest

import bmesh
import bpy
from mathutils import Matrix
import numpy as np

from angelo_agent import (
    image_to_pbr_filters as pfilt,
    image_to_pbr_ui as i2ui,
    owned_paths,
)
from angelo_agent.action_v400_registry import dispatch_v400_live
from angelo_agent.refusal_codes import RefusalError
from angelo_agent.studios.photo_peel import ops as peel_ops
from test_native_v400_photo_peel import _synth_pinhole_warped_photo


def _build_house_with_armature(name="PeelHouse"):
    """Build a 2-part house mesh (walls + pitched gable roof + separate grass baseplate) with a preserved material & rig."""
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    # Part 1: house cube (2x2x2 centered at z=1)
    bmesh.ops.create_cube(bm, size=2.0, matrix=Matrix(((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 1), (0, 0, 0, 1))))
    # Part 2: separate grass ground slab (4x4x0.1 at z=-0.05)
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix(((4, 0, 0, 0), (0, 4, 0, 0), (0, 0, 0.1, -0.05), (0, 0, 0, 1))))
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)

    # Preserve an existing base material on slot 0 + vertex group + Armature modifier
    keep_mat = bpy.data.materials.new("Untouched_Trim")
    obj.data.materials.append(keep_mat)
    vg = obj.vertex_groups.new(name="RootBone")
    vg.add([0, 1, 2, 3], 1.0, "REPLACE")
    arm_data = bpy.data.armatures.new("HouseRig")
    arm_obj = bpy.data.objects.new("HouseRig", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    mod = obj.modifiers.new("RigMod", "ARMATURE")
    mod.object = arm_obj
    return obj


class TestBlenderV400PhotoPeelE2E(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if not hasattr(bpy.types, "ANGELO_OT_image_to_pbr_pick_quad"):
            i2ui.register()
        self._tmp = tempfile.TemporaryDirectory(prefix="angelo_peel_e2e_")
        self.tmp_dir = Path(self._tmp.name)
        owned_paths.vouch(self.tmp_dir, persist=False)

        # Build synthetic angled brick wall photo & organic grass photo
        sz = 128
        yy, xx = np.meshgrid(np.linspace(0.0, 1.0, sz, endpoint=False, dtype=np.float32),
                             np.linspace(0.0, 1.0, sz, endpoint=False, dtype=np.float32), indexing="ij")
        brick_pat = np.ones((sz, sz, 4), dtype=np.float32)
        mortar = ((xx * 4.0) % 1.0 < 0.08) | ((yy * 8.0) % 1.0 < 0.10)
        brick_pat[..., 0] = np.where(mortar, 0.72, 0.58)
        brick_pat[..., 1] = np.where(mortar, 0.70, 0.24)
        brick_pat[..., 2] = np.where(mortar, 0.66, 0.16)
        photo, corners = _synth_pinhole_warped_photo(brick_pat, width=256, height=256, aspect_3d=1.25)
        self.brick_photo = self.tmp_dir / "angled_wall.png"
        self.brick_photo.write_bytes(pfilt.encode_png_rgba(photo, flip_y=True))
        self.brick_corners = corners.tolist()

        rng = np.random.default_rng(7)
        grass = np.ones((sz, sz, 4), dtype=np.float32)
        grass[..., 0] = np.clip(0.18 + rng.normal(0.0, 0.04, (sz, sz)), 0.05, 0.9)
        grass[..., 1] = np.clip(0.42 + rng.normal(0.0, 0.06, (sz, sz)), 0.05, 0.9)
        grass[..., 2] = np.clip(0.14 + rng.normal(0.0, 0.03, (sz, sz)), 0.05, 0.9)
        self.grass_photo = self.tmp_dir / "grass.png"
        self.grass_photo.write_bytes(pfilt.encode_png_rgba(grass, flip_y=True))

    def tearDown(self):
        self._tmp.cleanup()

    def test_full_peel_extract_paint_atlas_bake_and_ai_prompt(self):
        house = _build_house_with_armature("PeelHouse")

        # 1. Extract perspective-rectified Stitch swatch with SPACED name + DirectX Stamp organic grass swatch
        r_brick = dispatch_v400_live(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {
                "operation": "EXTRACT_SWATCH",
                "swatch_name": "Brick Wall",
                "filepath": str(self.brick_photo),
                "quad_corners": self.brick_corners,
                "aspect_mode": "AUTO",
                "resolution": 128,
                "seamless_mode": "STITCH",
                "seamless_align": True,
                "surface_type": "BRICK_STONE",
                "normal_format": "OPENGL",
            },
        })
        self.assertTrue(r_brick["ok"])
        self.assertEqual(r_brick["swatch"]["name"], "Brick Wall")
        self.assertTrue(r_brick["diagnostics"]["perspective_rectified"])
        self.assertEqual(r_brick["diagnostics"]["seamless_mode"], "STITCH")
        brick_mat = bpy.data.materials.get(r_brick["material"])
        self.assertIsNotNone(brick_mat)
        self.assertTrue(brick_mat.use_fake_user)

        r_grass = dispatch_v400_live(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {
                "operation": "EXTRACT_SWATCH",
                "swatch_name": "grass",
                "filepath": str(self.grass_photo),
                "resolution": 128,
                "seamless_mode": "STAMP",
                "surface_type": "ORGANIC",
                "normal_format": "DIRECTX",
            },
        })
        self.assertTrue(r_grass["ok"])
        self.assertEqual(r_grass["diagnostics"]["seamless_mode"], "STAMP")

        # Auto-naming collision guard: delete middle auto swatch -> next auto name never overwrites existing!
        a1 = dispatch_v400_live(bpy.context, {"kind": "photo_peel_ops", "parameters": {"operation": "EXTRACT_SWATCH", "filepath": str(self.grass_photo), "resolution": 64}})
        a2 = dispatch_v400_live(bpy.context, {"kind": "photo_peel_ops", "parameters": {"operation": "EXTRACT_SWATCH", "filepath": str(self.grass_photo), "resolution": 64}})
        a3 = dispatch_v400_live(bpy.context, {"kind": "photo_peel_ops", "parameters": {"operation": "EXTRACT_SWATCH", "filepath": str(self.grass_photo), "resolution": 64}})
        dispatch_v400_live(bpy.context, {"kind": "photo_peel_ops", "parameters": {"operation": "DELETE_SWATCH", "swatch_name": a2["swatch"]["name"]}})
        a4 = dispatch_v400_live(bpy.context, {"kind": "photo_peel_ops", "parameters": {"operation": "EXTRACT_SWATCH", "filepath": str(self.grass_photo), "resolution": 64}})
        self.assertNotEqual(a4["swatch"]["name"], a3["swatch"]["name"])
        for tmp_sw in (a1, a3, a4):
            dispatch_v400_live(bpy.context, {"kind": "photo_peel_ops", "parameters": {"operation": "DELETE_SWATCH", "swatch_name": tmp_sw["swatch"]["name"]}})

        # 2. List swatches + AI Enhance missing-provider prompt (isolated test env has zero image-gen accounts)
        listed = dispatch_v400_live(bpy.context, {"kind": "photo_peel_ops", "parameters": {"operation": "LIST_SWATCHES"}})
        self.assertEqual(listed["count"], 2)
        self.assertFalse(listed["ai_enhance"]["ready"])
        self.assertTrue(listed["ai_enhance"]["requires_image_gen"])

        ai_clean = dispatch_v400_live(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {"operation": "AI_CLEAN_SWATCH", "swatch_name": "Brick Wall"},
        })
        self.assertFalse(ai_clean["ok"])
        self.assertEqual(ai_clean["code"], "NOT_CONFIGURED")
        self.assertIn("AI Providers", ai_clean["message"])

        # 3. Segment surfaces on the 2-part house mesh
        seg = dispatch_v400_live(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {"operation": "SEGMENT_SURFACES", "target_object": house.name, "crease_degrees": 25.0},
        })
        self.assertEqual(seg["part_count"], 2)
        self.assertEqual(seg["surface_count"], 12)  # 6 faces per cube x 2 cubes

        # Find a vertical wall surface on part 0 and a surface on part 1 (ground slab)
        wall_surf = next(s for s in seg["surfaces"] if s["part_id"] == 0 and abs(s["normal"][2]) < 0.2)
        ground_surf = next(s for s in seg["surfaces"] if s["part_id"] == 1)

        # 4. Paint One Surface (Brick Wall, REPEAT repeats=2) and Whole Part (grass, FILL + 90 deg turn)
        # Preserve an original slot 1 on wall_surf to verify Clear restores exact non-zero original material_index!
        orig_wall_mat = bpy.data.materials.new("Orig_Wall_Plaster")
        house.data.materials.append(orig_wall_mat)
        house.data.polygons[wall_surf["first_face"]].material_index = 1

        p_wall = dispatch_v400_live(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {
                "operation": "PAINT_SURFACE",
                "target_object": house.name,
                "swatch_name": "Brick Wall",
                "surface_id": wall_surf["surface_id"],
                "paint_scope": "ONE_SURFACE",
                "fit_mode": "REPEAT",
                "repeats": 2.0,
            },
        })
        self.assertEqual(p_wall["faces_updated"], 1)
        self.assertEqual(p_wall["fit_mode"], "REPEAT")
        self.assertTrue(p_wall["has_tiled_uvs"])
        self.assertEqual(p_wall["uv_layer"], "PhotoPeel")

        p_ground = dispatch_v400_live(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {
                "operation": "PAINT_SURFACE",
                "target_object": house.name,
                "swatch_name": "grass",
                "surface_id": ground_surf["surface_id"],
                "paint_scope": "WHOLE_PART",
                "fit_mode": "FILL",
                "turn_degrees": 90,
            },
        })
        self.assertEqual(p_ground["faces_updated"], 6)
        self.assertFalse(p_ground["has_tiled_uvs"])

        # 5. Plan & Build PBR Atlas + Bake Consolidated Material onto House
        plan_res = dispatch_v400_live(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {"operation": "PLAN_ATLAS", "atlas_resolution": 512, "padding": 8},
        })
        self.assertEqual(plan_res["swatch_count"], 2)

        atlas_dir = self.tmp_dir / "atlas_out"
        built = dispatch_v400_live(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {
                "operation": "BUILD_ATLAS",
                "atlas_name": "HouseAtlas",
                "atlas_resolution": 512,
                "padding": 8,
                "power_of_two": True,
                "allow_rotate": True,
                "output_dir": str(atlas_dir),
                "bake_to_mesh": True,
                "target_object": house.name,
            },
        })
        self.assertTrue(built["ok"])
        for key in ("BASE_COLOR", "NORMAL", "ROUGHNESS", "AO", "HEIGHT", "ORM", "MANIFEST"):
            self.assertIn(key, built["files"])
            self.assertTrue(Path(built["files"][key]).is_file())
        # Verify 16-bit Normal & Height PNG bit depth
        nrm_bytes = Path(built["files"]["NORMAL"]).read_bytes()
        self.assertEqual(nrm_bytes[24], 16)
        manifest = json.loads(Path(built["files"]["MANIFEST"]).read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["swatches"]), 2)
        self.assertEqual(struct.unpack(">II", nrm_bytes[16:24]), (manifest["width"], manifest["height"]))

        # Verify consolidated bake: 6 FILL ground faces remapped, 1 REPEAT wall face safely kept tiled (NOT squashed!),
        # 5 untouched faces intact, and rig/bones/untouched material preserved!
        self.assertEqual(built["baked"]["remapped_faces"], 6)
        self.assertEqual(built["baked"]["repeating_faces_kept_tiled"], 1)
        self.assertEqual(built["baked"]["untouched_faces"], 5)
        self.assertTrue(any("repeating/tiled" in w for w in built["warnings"]))
        self.assertTrue(any("OpenGL/DirectX" in w for w in built["warnings"]))
        self.assertEqual(manifest["origin"], "bottom_left")
        self.assertIn("y_top", manifest["swatches"][0])
        self.assertEqual(house.material_slots[0].material.name, "Untouched_Trim")
        self.assertIn("RootBone", house.vertex_groups)
        self.assertEqual(house.modifiers["RigMod"].type, "ARMATURE")

        # Double-bake MUST be 100% idempotent (same PhotoPeel_Atlas UVs & reused atlas material!)
        atlas_uv = house.data.uv_layers["PhotoPeel_Atlas"]
        uv_before = [tuple(d.uv) for d in atlas_uv.data]
        mat_count_before = len(bpy.data.materials)
        built2 = dispatch_v400_live(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {
                "operation": "BUILD_ATLAS",
                "atlas_name": "HouseAtlas",
                "atlas_resolution": 512,
                "padding": 8,
                "output_dir": str(atlas_dir),
                "bake_to_mesh": True,
                "target_object": house.name,
            },
        })
        self.assertEqual(built2["baked"]["remapped_faces"], 6)
        self.assertEqual(len(bpy.data.materials), mat_count_before)
        uv_after = [tuple(d.uv) for d in house.data.uv_layers["PhotoPeel_Atlas"].data]
        for (u1, v1), (u2, v2) in zip(uv_before, uv_after):
            self.assertAlmostEqual(u1, u2, places=5)
            self.assertAlmostEqual(v1, v2, places=5)

        # 6. Clear painted surface restores EXACT original material_index=1 (Orig_Wall_Plaster), not 0!
        cleared = dispatch_v400_live(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {
                "operation": "PAINT_SURFACE",
                "target_object": house.name,
                "surface_id": wall_surf["surface_id"],
                "clear": True,
            },
        })
        self.assertTrue(cleared["cleared"])
        self.assertEqual(house.data.polygons[wall_surf["first_face"]].material_index, 1)

        # Multi-user shared mesh refusal + zero disk writes on failed BUILD_ATLAS
        linked_copy = bpy.data.objects.new("SharedHouse", house.data)
        bpy.context.scene.collection.objects.link(linked_copy)
        fail_dir = self.tmp_dir / "must_stay_empty"
        with self.assertRaises(RefusalError):
            dispatch_v400_live(bpy.context, {
                "kind": "photo_peel_ops",
                "parameters": {
                    "operation": "BUILD_ATLAS",
                    "output_dir": str(fail_dir),
                    "bake_to_mesh": True,
                    "target_object": house.name,
                },
            })
        self.assertFalse(fail_dir.exists())
        bpy.data.objects.remove(linked_copy, do_unlink=True)

        # Save & reload .blend preserves unpainted swatches via use_fake_user=True!
        blend_fp = self.tmp_dir / "peel_persist.blend"
        dispatch_v400_live(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {"operation": "EXTRACT_SWATCH", "swatch_name": "unpainted_keep", "filepath": str(self.grass_photo), "resolution": 64},
        })
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_fp))
        bpy.ops.wm.open_mainfile(filepath=str(blend_fp))
        pal_reloaded = peel_ops.load_palette(bpy.context.scene)
        self.assertIn("unpainted_keep", pal_reloaded["swatches"])
        self.assertIsNotNone(bpy.data.materials.get(pal_reloaded["swatches"]["unpainted_keep"]["material"]))

        deleted = dispatch_v400_live(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {"operation": "DELETE_SWATCH", "swatch_name": "unpainted_keep"},
        })
        self.assertNotIn("unpainted_keep", peel_ops.load_palette(bpy.context.scene)["swatches"])
        self.assertEqual(deleted["deleted"], "unpainted_keep")

        # 7. Operators actually registered on bpy.types & AI Providers button runs cleanly without AttributeError
        self.assertTrue(hasattr(bpy.types, "ANGELO_OT_image_to_pbr_pick_quad"))
        self.assertTrue(hasattr(bpy.types, "ANGELO_OT_image_to_pbr_paint_surface"))
        self.assertTrue(hasattr(bpy.types, "ANGELO_OT_image_to_pbr_open_ai_providers"))
        self.assertEqual(bpy.ops.angelo.image_to_pbr_open_ai_providers("EXEC_DEFAULT"), {"FINISHED"})

    def test_scene_program_staged_preview_and_apply_commit(self):
        from program_qa_helpers import commit_fixture_job
        from angelo_agent import native_programs, scene_queries, scene_settings, tool_specs

        def _run_program(window, args):
            bpy.context.view_layer.update()
            canonical = tool_specs.validate_call("angelo_scene_program", args)
            approved = native_programs.precondition(window, "angelo_scene_program", canonical)
            job = native_programs.begin(
                window, "angelo_scene_program", canonical, approved_obligations=approved.obligations,
            )
            staged = {}
            for _ in range(4096):
                staged = job.poll()
                if staged.get("final") or staged.get("ready_to_commit"):
                    break
            if staged.get("ready_to_commit"):
                commit_fixture_job(job)
                staged = job.result or staged
            bpy.context.view_layer.update()
            return staged

        house = _build_house_with_armature("StagedHouse")
        win = bpy.context.window
        scene_queries.invalidate()
        ss = scene_settings.execute(win, {})
        scene_handle = ss["handle"]
        scene_rev = ss["revision"]
        obs = scene_queries.execute(win, "angelo_scene_search", {"limit": 50})
        by_name = {item["name"]: item["object"] for item in obs["objects"]}
        det = scene_queries.execute(win, "angelo_scene_object", {"object": by_name[house.name]})
        rig_det = scene_queries.execute(win, "angelo_scene_object", {"object": by_name["HouseRig"]})

        read_set = [
            {"handle": rig_det["object"], "revision": rig_det["object_revision"]},
        ]
        write_set = [
            {"handle": scene_handle, "revision": scene_rev},
            {"handle": det["object"], "revision": det["object_revision"]},
        ]
        ops_list = [
            {
                "kind": "photo_peel_ops",
                "target": scene_handle,
                "parameters": {
                    "operation": "EXTRACT_SWATCH",
                    "swatch_name": "staged_brick",
                    "filepath": str(self.brick_photo),
                    "quad_corners": self.brick_corners,
                    "resolution": 64,
                    "seamless_mode": "STITCH",
                },
            },
            {
                "kind": "photo_peel_ops",
                "target": scene_handle,
                "parameters": {
                    "operation": "PAINT_SURFACE",
                    "target_object": det["object"],
                    "surface_id": 0,
                    "swatch_name": "staged_brick",
                    "fit_mode": "FILL",
                },
            },
        ]
        prev = _run_program(win, {
            "mode": "PREVIEW",
            "read_set": read_set,
            "write_set": write_set,
            "operations": ops_list,
        })
        self.assertTrue(prev.get("success"), f"PREVIEW failed: {prev}")
        self.assertEqual(prev.get("status"), "preview", f"Unexpected PREVIEW status: {prev}")
        self.assertEqual(len(prev.get("operation_results", [])), 2)
        # PREVIEW must leave zero swatches & zero painted slots on live scene!
        self.assertEqual(len(peel_ops.load_palette(bpy.context.scene)["swatches"]), 0)
        self.assertEqual(len(house.material_slots), 1)
        self.assertFalse(house.get("angelo_photo_peel_paint_v1"))

        applied = _run_program(win, {
            "mode": "APPLY",
            "read_set": read_set,
            "write_set": write_set,
            "operations": ops_list,
        })
        self.assertTrue(applied.get("success"), f"APPLY failed: {applied}")
        self.assertIn(applied.get("status"), ("committed", "applied"), f"Unexpected APPLY status: {applied}")
        self.assertIn("staged_brick", peel_ops.load_palette(bpy.context.scene)["swatches"])
        mat_names = [slot.material.name for slot in house.material_slots if slot.material]
        self.assertIn("Untouched_Trim", mat_names)
        self.assertIn("Peel_staged_brick_PBR", mat_names)
        self.assertTrue(house.get("angelo_photo_peel_paint_v1"))
        self.assertEqual(house.modifiers["RigMod"].type, "ARMATURE")

        # execute_read_only_program on LIST_SWATCHES, SEGMENT_SURFACES (scn: handle), PLAN_ATLAS, AI_ENHANCE_STATUS
        from angelo_agent.agent_catalog_readonly import execute_read_only_program
        ro_res = execute_read_only_program(win, {
            "mode": "APPLY",
            "operations": [
                {"kind": "photo_peel_ops", "target": scene_handle, "parameters": {"operation": "LIST_SWATCHES"}},
                {"kind": "photo_peel_ops", "target": scene_handle, "parameters": {"operation": "SEGMENT_SURFACES", "target_object": det["object"]}},
                {"kind": "photo_peel_ops", "target": scene_handle, "parameters": {"operation": "PLAN_ATLAS", "atlas_resolution": 512}},
                {"kind": "photo_peel_ops", "target": scene_handle, "parameters": {"operation": "AI_ENHANCE_STATUS"}},
            ],
        })
        self.assertTrue(ro_res and ro_res["success"] and ro_res["read_only"])
        self.assertEqual(ro_res["operation_results"][0]["result"]["count"], 1)
        self.assertEqual(ro_res["operation_results"][1]["result"]["painted_faces"], 1)
        self.assertEqual(ro_res["operation_results"][2]["result"]["swatch_count"], 1)
        self.assertFalse(ro_res["operation_results"][3]["result"]["ready"])

        # Workspace escape & symlink refusal (blocked BEFORE image load!)
        with self.assertRaises((RefusalError, ValueError)):
            peel_ops.apply_photo_peel_ops(bpy.context, {
                "kind": "photo_peel_ops",
                "parameters": {
                    "operation": "EXTRACT_SWATCH",
                    "workspace_root": str(self.tmp_dir),
                    "filepath": "../../etc/passwd",
                },
            })
        sym_escape = self.tmp_dir / "link_escape.png"
        sym_escape.symlink_to(self.brick_photo)
        with self.assertRaises(RefusalError):
            peel_ops.apply_photo_peel_ops(bpy.context, {
                "kind": "photo_peel_ops",
                "parameters": {"operation": "EXTRACT_SWATCH", "filepath": str(sym_escape)},
            })

    def test_hdr_exr_windows_reserved_unicode_and_undo_redo(self):
        """Cross-platform stress: 32-bit float HDR EXR photo, Windows reserved names (CON/NUL), Unicode & Undo/Redo."""
        # 1. Create a real 32-bit float HDR EXR image (with HDR > 1.0 specular values!) via Blender
        exr_img = bpy.data.images.new("HDR_Photo", width=64, height=64, alpha=True, float_buffer=True)
        yy, xx = np.meshgrid(np.linspace(0.0, 1.0, 64, dtype=np.float32),
                             np.linspace(0.0, 1.0, 64, dtype=np.float32), indexing="ij")
        hdr = np.ones((64, 64, 4), dtype=np.float32)
        hdr[..., 0] = 0.25 + 2.4 * np.exp(-((xx - 0.5) ** 2 + (yy - 0.5) ** 2) / 0.04)  # HDR specular peak > 2.5!
        hdr[..., 1] = 0.22 + 0.3 * np.sin(2.0 * np.pi * 4.0 * xx)
        hdr[..., 2] = 0.18 + 0.2 * np.cos(2.0 * np.pi * 4.0 * yy)
        exr_img.pixels.foreach_set(hdr.ravel())
        exr_path = self.tmp_dir / "hdr_surface.exr"
        exr_img.filepath_raw = str(exr_path)
        exr_img.file_format = "OPEN_EXR"
        exr_img.save()
        bpy.data.images.remove(exr_img)
        self.assertTrue(exr_path.is_file())

        # Extract from HDR EXR with perspective quad + Stitch -> finite non-NaN PBR maps!
        ex_hdr = peel_ops.apply_photo_peel_ops(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {
                "operation": "EXTRACT_SWATCH",
                "swatch_name": "HDR_Marble",
                "filepath": str(exr_path),
                "quad_corners": [[0.08, 0.10], [0.92, 0.08], [0.90, 0.92], [0.10, 0.90]],
                "seamless_mode": "STITCH",
                "resolution": 128,
            },
        })
        self.assertTrue(ex_hdr["ok"])

        # 2. Windows reserved device names ("CON", "NUL") & Unicode ("Кирпич / レンガ") must work safely cross-platform!
        for tricky_name in ("CON", "NUL", "Кирпич / レンガ"):
            res = peel_ops.apply_photo_peel_ops(bpy.context, {
                "kind": "photo_peel_ops",
                "parameters": {
                    "operation": "EXTRACT_SWATCH",
                    "swatch_name": tricky_name,
                    "filepath": str(self.brick_photo),
                    "seamless_mode": "OFF",
                    "resolution": 64,
                },
            })
            self.assertTrue(res["ok"], f"Failed on tricky swatch name {tricky_name!r}")

        # Build atlas using Windows-reserved atlas_name="CON" -> safe_filename prevents invalid Windows CON_* filenames!
        win_atlas_dir = self.tmp_dir / "win_safe_atlas"
        owned_paths.vouch(win_atlas_dir, persist=False)
        built = peel_ops.apply_photo_peel_ops(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {
                "operation": "BUILD_ATLAS",
                "atlas_name": "CON",
                "output_dir": str(win_atlas_dir),
                "atlas_resolution": 256,
            },
        })
        self.assertTrue(built["ok"])
        for fp_str in built["files"].values():
            p = Path(fp_str)
            self.assertTrue(p.is_file())
            self.assertNotEqual(p.stem.upper(), "CON")
            self.assertTrue(p.stat().st_size > 0)

        # 3. Verify Blender Undo / Redo cleanly restores and re-applies surface painting!
        house = _build_house_with_armature("UndoHouse")
        bpy.ops.ed.undo_push(message="Before Photo Peel Paint")
        peel_ops.apply_photo_peel_ops(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {
                "operation": "PAINT_SURFACE",
                "target_object": house.name,
                "swatch_name": "Кирпич / レンガ",
                "face_index": 1,
                "fit_mode": "FILL",
            },
        })
        bpy.ops.ed.undo_push(message="After Photo Peel Paint")
        self.assertEqual(peel_ops.read_face_swatches(bpy.data.objects["UndoHouse"]).get(1), "Кирпич / レンガ")
        bpy.ops.ed.undo()
        self.assertNotIn(1, peel_ops.read_face_swatches(bpy.data.objects["UndoHouse"]))
        bpy.ops.ed.redo()
        self.assertEqual(peel_ops.read_face_swatches(bpy.data.objects["UndoHouse"]).get(1), "Кирпич / レンガ")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestBlenderV400PhotoPeelE2E)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    print("ANGELO_V400_PHOTO_PEEL_E2E_OK")
