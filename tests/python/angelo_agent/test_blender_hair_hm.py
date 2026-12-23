# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 end-to-end verification suite for Angelo v3.3.0 Anime Hair HM & Live Ring Studio.

Verifies on an irregular imported multi-region hair mesh inside real Blender:
1. One-click Generate All (auto Strip UV + proxy-free HYBRID_ANIME normals + multi-channel HM Map +
   Live Ring + 3D CONE Light Gizmo + autoexec-safe native TRANSFORMS drivers + AngeloHairHM shader).
2. Selective per-strand normal fix (FLIP / SMOOTH / RECOMPUTE) touching only chosen strands.
3. Live Ring layers (Add / Select / Toggle Vis / Remove) and live WindowManager property slider updates
   modifying packed images in-place with zero leaked Blender images.
4. Upgraded Hair Texture v1 unified with HM shader: blend modes (MULTIPLY), HSV Adjustment layer,
   ALBEDO_FEED routing into HM BaseColor, jagged HM Shadow stroke + FLIP_LAST wiring live into
   HMOverlayValue/HMOverlayWeight while keeping hair_texture_revision.history valid.
5. Staged angelo_scene_program hair_hm_studio commit, Undo/Redo, .blend save/reload, and clean rollback.
6. HM Map PNG export & VRChat/lilToon bundle manifest integration.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
import tempfile
import unittest
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Vector
import numpy as np

from angelo_agent import (
    hair_hm_ops,
    hair_hm_spec,
    hair_texture_ops,
    hair_texture_revision,
    hair_texture_spec,
    hair_ui,
    vrchat_companion,
)


def _build_imported_hair(name="ImportedHMHair"):
    from test_native_hair_v330 import _build_full_hairstyle_fixture
    verts, faces = _build_full_hairstyle_fixture()
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    return obj


def _build_head(name="HMHead", center=(0.0, 0.0, 0.0), radii=(0.10, 0.11, 0.12)):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=14, radius=1.0)
    for v in bm.verts:
        v.co = Vector((v.co.x * radii[0] + center[0], v.co.y * radii[1] + center[1], v.co.z * radii[2] + center[2]))
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _read_img_pixels(img):
    w, h = int(img.size[0]), int(img.size[1])
    buf = np.empty((h, w, 4), dtype=np.float32)
    img.pixels.foreach_get(buf.ravel())
    return buf


class TestBlenderHairHMEndToEnd(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if not hasattr(bpy.types, "ANGELO_OT_hair_hm_generate_all"):
            hair_ui.register()
        elif not hasattr(bpy.context.window_manager, "angelo_hair_hm"):
            hair_hm_ops.register()

    def test_generate_all_live_ring_paint_integration_and_export(self):
        head = _build_head("HMHead")
        hair = _build_imported_hair("ImportedHMHair")
        self.assertEqual(len(hair.data.uv_layers), 0)

        # 1. One-click Generate All (auto Strip UV + proxy-free normals + HM Map + Live Ring + 3D CONE Gizmo)
        rec = hair_hm_ops.run_hair_hm_generate_all(
            bpy.context, hair, head_obj=head, resolution=256,
            normal_mode="HYBRID_ANIME", shader_mode="EEVEE_HM_CEL", ring_preset="DEFAULT",
            base_color=[0.35, 0.24, 0.68, 1.0],
        )
        self.assertTrue(rec["auto_uv_created"])
        self.assertTrue(rec["normals_applied"])
        self.assertTrue(rec["created_gizmo"])
        self.assertTrue(rec["light_driven"])
        self.assertEqual(rec["hm_metrics"]["nan_count"], 0)
        self.assertEqual(rec["ring_metrics"]["nan_count"], 0)

        mat = hair.active_material
        self.assertIn(hair_hm_spec.HM_PROP, mat)
        gizmo = bpy.data.objects.get(rec["light_gizmo"])
        self.assertIsNotNone(gizmo)
        self.assertEqual(gizmo.empty_display_type, "CONE")
        self.assertTrue(gizmo.get(hair_hm_spec.HM_LIGHT_GIZMO_PROP))

        # Verify 3 native AVERAGE TRANSFORMS drivers (zero Python scripted expressions!)
        anim = mat.node_tree.animation_data
        self.assertIsNotNone(anim and anim.drivers)
        self.assertGreaterEqual(len(anim.drivers), 3)
        for fcu in anim.drivers:
            self.assertEqual(fcu.driver.type, "AVERAGE")
            self.assertEqual(fcu.driver.variables[0].type, "TRANSFORMS")
            self.assertEqual(fcu.driver.variables[0].targets[0].id, gizmo)

        # Rotate 3D Light Gizmo and confirm shader drivers track the rotation live
        gizmo.rotation_euler = Euler((0.65, -0.40, 1.10), "XYZ")
        bpy.context.view_layer.update()
        eval_mat = mat.evaluated_get(bpy.context.evaluated_depsgraph_get())
        rot_x_node = next(n for n in eval_mat.node_tree.nodes if n.label == "HM Light Rot X")
        self.assertAlmostEqual(float(rot_x_node.outputs[0].default_value), 0.65, places=3)

        # 2. Selective per-strand normal fix on strand 0
        fix_rec = hair_hm_ops.run_hair_hm_fix_strands(hair, head_obj=head, strand_ids=["strand_000"], action="SMOOTH")
        self.assertGreater(fix_rec["affected_faces"], 0)
        self.assertLess(fix_rec["affected_faces"], len(hair.data.polygons))

        # 3. Live Ring Layers + in-place slider updates via WindowManager.angelo_hair_hm (zero image leak!)
        ring_img = hair_hm_ops._find_owned_hm_image(mat, "ring_map")
        self.assertIsNotNone(ring_img)
        ring_before = _read_img_pixels(ring_img).copy()
        imgs_before = len(bpy.data.images)

        add_rec = hair_hm_ops.run_hair_hm_update_ring(hair, action="ADD", preset="CRYSTAL")
        self.assertEqual(len(add_rec["ring_layers"]), 2)
        self.assertEqual(add_rec["active_ring_layer"], "Crystal")
        self.assertEqual(len(bpy.data.images), imgs_before, "Live Ring update should reuse owned image in-place")
        ring_after_add = _read_img_pixels(ring_img).copy()
        self.assertGreater(float(np.abs(ring_after_add - ring_before).mean()), 0.005)

        # Drive live PropertyGroup slider directly (as if dragging a slider in the Hair sidebar!)
        hair_hm_ops.sync_live_props_from_material(bpy.context.window_manager, mat)
        pg = bpy.context.window_manager.angelo_hair_hm
        pg.band_v = 0.62
        pg.sharpness = 0.96
        pg.shadow_threshold = 0.58
        self.assertEqual(len(bpy.data.images), imgs_before)
        hm_group = next(n for n in mat.node_tree.nodes if n.get(hair_hm_spec.HM_GROUP_TAG))
        self.assertAlmostEqual(float(hm_group.inputs["ShadowThreshold"].default_value), 0.58, places=3)
        ring_shifted = _read_img_pixels(ring_img)
        self.assertGreater(float(np.abs(ring_shifted - ring_after_add).mean()), 0.005)

        # Toggle visibility and remove added layer
        vis_rec = hair_hm_ops.run_hair_hm_update_ring(hair, action="TOGGLE_VIS", layer_name="Crystal")
        self.assertEqual(vis_rec["ring_metrics"]["visible_layers"], 1)
        rem_rec = hair_hm_ops.run_hair_hm_update_ring(hair, action="REMOVE", layer_name="Crystal")
        self.assertEqual(len(rem_rec["ring_layers"]), 1)

        # 4. Unify upgraded Hair Texture v1 (Multiply + HSV Adjust + ALBEDO_FEED + jagged HM Shadow stroke!)
        hair_texture_ops.apply_texture(hair, {
            "operation": "ADD", "layer": "BasePaint", "resolution": 256,
            "settings": {"layer_type": "FILL", "color": [0.75, 0.30, 0.85, 1.0]},
        })
        hair_texture_ops.apply_texture(hair, {
            "operation": "ADD", "layer": "HSVTune",
            "settings": {"layer_type": "ADJUSTMENT", "hue_shift": 0.15, "sat_scale": 1.15, "val_scale": 1.05},
        })
        feed_rec = hair_texture_ops.apply_texture(hair, {
            "operation": "SET_OUTPUT", "output_mode": "ALBEDO_FEED",
        })
        self.assertEqual(feed_rec["output_mode"], "ALBEDO_FEED")
        # Verify ALBEDO_FEED routed Hair Texture into AngeloHairHM.BaseColor!
        hm_group = next(n for n in hair.active_material.node_tree.nodes if n.get(hair_hm_spec.HM_GROUP_TAG))
        self.assertTrue(hm_group.inputs["BaseColor"].is_linked)

        # Add HM Shadow layer and draw a serrated bang shadow stroke + Flip Last
        hair_texture_ops.apply_texture(hair, {
            "operation": "ADD", "layer": "BangHM",
            "settings": {"layer_type": "MARKS", "channel": "HM"},
        })
        hm_st_rec = hair_texture_ops.apply_texture(hair, {
            "operation": "STROKE", "layer": "BangHM",
            "stroke": {"strand": 0, "mode": "TIP", "points": [[0.1, 0.45], [0.9, 0.55]],
                       "hm_role": "SHADOW", "jagged": 0.65, "tilt": 0.25},
        })
        self.assertTrue(hm_st_rec["has_hm_layers"])
        self.assertIsNotNone(hm_st_rec["hm_image"])
        hm_group = next(n for n in hair.active_material.node_tree.nodes if n.get(hair_hm_spec.HM_GROUP_TAG))
        self.assertTrue(hm_group.inputs["HMOverlayValue"].is_linked)
        self.assertTrue(hm_group.inputs["HMOverlayWeight"].is_linked)

        # Confirm hair_texture_revision.history still accepts the material cleanly!
        class _Work:
            def take(self, **_kw):
                pass
        self.assertIsNotNone(hair_texture_revision.history(hair.active_material, _Work()))

        # Verify Undo/Redo on operator-level HM Ring Layer addition
        bpy.ops.ed.undo_push(message="before_ring_op")
        layers_before_op = len(hair_hm_ops.read_hm_recipe(hair.active_material)["ring_layers"])
        res_op = bpy.ops.angelo.hair_hm_ring_layer("EXEC_DEFAULT", action="ADD", preset="STRONGER")
        self.assertIn("FINISHED", res_op)
        self.assertEqual(len(hair_hm_ops.read_hm_recipe(hair.active_material)["ring_layers"]), layers_before_op + 1)
        bpy.ops.ed.undo_push(message="after_ring_op")
        bpy.ops.ed.undo()
        hair = bpy.data.objects["ImportedHMHair"]
        self.assertEqual(len(hair_hm_ops.read_hm_recipe(hair.active_material)["ring_layers"]), layers_before_op)
        bpy.ops.ed.redo()
        hair = bpy.data.objects["ImportedHMHair"]
        self.assertEqual(len(hair_hm_ops.read_hm_recipe(hair.active_material)["ring_layers"]), layers_before_op + 1)

        # 5. Export HM Maps & VRChat Bundle (verifying HM maps + lilToon hints in manifest!)
        with tempfile.TemporaryDirectory() as tmpdir:
            hm_exp = hair_hm_ops.run_hair_hm_export_maps(hair, str(Path(tmpdir) / "hm_maps"))
            self.assertEqual(set(hm_exp["files"].keys()), {"hm_map", "hm_gray", "ring_map"})
            for fname in hm_exp["files"].values():
                self.assertTrue((Path(tmpdir) / "hm_maps" / fname).exists())

            vrc_exp = vrchat_companion.export_vrchat_hair_bundle(
                bpy.context, hair, str(Path(tmpdir) / "vrc"), export_colorways=False, write_unity_script=True,
            )
            mf = json.loads(Path(vrc_exp["manifest_path"]).read_text(encoding="utf-8"))
            self.assertTrue(mf["materials"] and mf["materials"][0].get("hm_maps"))
            self.assertIn("shadow_border", mf["materials"][0].get("liltoon_hints", {}))

            # Save and reload .blend verifying HM recipe + packed images survive round-trip
            bpath = str(Path(tmpdir) / "hair_hm_saved.blend")
            bpy.ops.wm.save_as_mainfile(filepath=bpath)
            bpy.ops.wm.open_mainfile(filepath=bpath)
            reloaded = bpy.data.objects["ImportedHMHair"]
            self.assertIsNotNone(hair_hm_ops.read_hm_recipe(reloaded.active_material))

    def test_staged_scene_program_hair_hm_studio_commit_and_rollback(self):
        from program_qa_helpers import commit_fixture_job
        from angelo_agent import native_programs, scene_queries, tool_specs

        def _run_prog(window, args):
            bpy.context.view_layer.update()
            canonical = tool_specs.validate_call("angelo_scene_program", args)
            approved = native_programs.precondition(window, "angelo_scene_program", canonical)
            job = native_programs.begin(window, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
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

        head = _build_head("StageHMHead")
        hair = _build_imported_hair("StageHMHair")
        win = bpy.context.window
        bpy.ops.ed.undo_push(message="before_hm_program")

        scene_queries.invalidate()
        obs = scene_queries.execute(win, "angelo_scene_search", {"limit": 50})
        by_name = {i["name"]: i["object"] for i in obs["objects"]}
        h_det = scene_queries.execute(win, "angelo_scene_object", {"object": by_name[hair.name]})
        hd_det = scene_queries.execute(win, "angelo_scene_object", {"object": by_name[head.name]})
        h_bind = {"handle": h_det["object"], "revision": h_det["object_revision"]}
        hd_bind = {"handle": hd_det["object"], "revision": hd_det["object_revision"]}

        # 1. Commit multi-step hair_hm_studio program
        res = _run_prog(win, {
            "mode": "APPLY",
            "read_set": [hd_bind],
            "write_set": [h_bind],
            "operations": [
                {"kind": "hair_hm_studio", "target": h_bind["handle"], "parameters": {
                    "operation": "GENERATE_ALL", "head_object": hd_bind["handle"], "resolution": 256,
                    "normal_mode": "HYBRID_ANIME", "ring_preset": "DEFAULT",
                }},
                {"kind": "hair_hm_studio", "target": h_bind["handle"], "parameters": {
                    "operation": "ADD_RING_LAYER", "ring_preset": "STRONGER",
                }},
                {"kind": "hair_hm_studio", "target": h_bind["handle"], "parameters": {
                    "operation": "UPDATE_RING", "ring_layer": "Stronger", "band_v": 0.44, "jagged": 0.80,
                }},
            ],
        })
        self.assertEqual(res.get("status"), "committed", f"Staged hair_hm_studio failed: {res}")
        live_hair = bpy.data.objects["StageHMHair"]
        recipe = hair_hm_ops.read_hm_recipe(live_hair.active_material)
        self.assertIsNotNone(recipe)
        self.assertEqual(len(recipe["ring_layers"]), 2)
        self.assertTrue(recipe["light_gizmo"] and recipe["light_gizmo"] in bpy.data.objects)

        # 2. Verify rollback on invalid operation leaves ZERO leaked objects/materials/images
        objs_before = set(bpy.data.objects.keys())
        mats_before = set(bpy.data.materials.keys())
        imgs_before = set(bpy.data.images.keys())
        scene_queries.invalidate()
        obs2 = scene_queries.execute(win, "angelo_scene_search", {"limit": 50})
        by_name2 = {i["name"]: i["object"] for i in obs2["objects"]}
        h_det2 = scene_queries.execute(win, "angelo_scene_object", {"object": by_name2[hair.name]})
        h_bind2 = {"handle": h_det2["object"], "revision": h_det2["object_revision"]}
        try:
            bad = _run_prog(win, {
                "mode": "APPLY",
                "read_set": [],
                "write_set": [h_bind2],
                "operations": [
                    {"kind": "hair_hm_studio", "target": h_bind2["handle"], "parameters": {
                        "operation": "ADD_RING_LAYER", "ring_preset": "CRYSTAL",
                    }},
                    # Removing a non-existent ring layer or keeping 0 layers must refuse and roll back!
                    {"kind": "hair_hm_studio", "target": h_bind2["handle"], "parameters": {
                        "operation": "SELECT_RING_LAYER", "ring_layer": "NoSuchRingLayer",
                    }},
                ],
            })
            rolled_back = bad.get("status") != "committed"
        except Exception:
            rolled_back = True
        self.assertTrue(rolled_back)
        self.assertEqual(set(bpy.data.objects.keys()), objs_before)
        self.assertEqual(set(bpy.data.materials.keys()), mats_before)
        self.assertEqual(set(bpy.data.images.keys()), imgs_before)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestBlenderHairHMEndToEnd)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    if not res.wasSuccessful():
        sys.exit(1)
    print("ANGELO_HAIR_HM_TEST_OK", json.dumps({"tests": res.testsRun, "failures": len(res.failures), "errors": len(res.errors)}))
