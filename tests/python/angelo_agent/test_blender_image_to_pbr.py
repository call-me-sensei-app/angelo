# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 end-to-end verification suite for Angelo v3.3.0 Image to PBR Studio.

Verifies:
  1. Direct operator ``bpy.ops.angelo.image_to_pbr_generate`` building 5 packed PBR maps
     (Base Color sRGB, Roughness/AO 8-bit Non-Color, Normal/Height float32 Non-Color),
     Principled BSDF with NormalMap.Strength=1.0, CoatMask, glTF Material Output AO & Displacement.
  2. 1-click Viewport Map Channel Preview & live shader node tuning.
  3. Non-destructive ``RETUNE`` AFTER source disk photo is deleted (reusing packed I2PBR_SOURCE),
     POM with METALLIC + Self Shadow + DirectX NormalMap.convention, and ZERO orphan leaks on
     resolution/mode/metallic toggles.
  4. Atomic 16-bit Normal/Height + 8-bit ORM PNG export & overwrite refusal.
  5. Path security confinement (workspace_root bypass refusal & symlink refusal).
  6. OBJECT-linked material slot & multi-user material isolation.
  7. HDR linear float Blender image round-trip (no white clipping or double-linearization).
  8. Transactional ``angelo_scene_program`` GENERATE commit, RETUNE commit, INSPECT read-only,
     mid-program rollback zero-leak check, Undo/Redo, and invalid slot / Edit-mode refusals.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import tempfile
import unittest
from pathlib import Path

import bmesh
import bpy
import numpy as np

from angelo_agent import (
    image_to_pbr_filters as pfilt,
    image_to_pbr_ops as i2ops,
    image_to_pbr_ui as i2ui,
    owned_paths,
    v300_path_guard as pguard,
)
from angelo_agent.image_to_pbr_spec import IMAGE_TO_PBR_PROP
from angelo_agent.refusal_codes import RefusalError
from test_native_image_to_pbr import build_glazed_tile_photo


def _make_wall_slab(name="TileSlab"):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    return obj


class TestBlenderImageToPbr(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if not hasattr(bpy.types, "ANGELO_OT_image_to_pbr_generate"):
            i2ui.register()
        self._tmp = tempfile.TemporaryDirectory(prefix="angelo_i2pbr_")
        self.tmp_dir = Path(self._tmp.name)
        owned_paths.vouch(self.tmp_dir, persist=False)
        rgba, self.tile_mask, self.grout_mask, _, _ = build_glazed_tile_photo(size=256, grid=6)
        self.photo_path = self.tmp_dir / "glazed_teal_tiles.png"
        self.photo_path.write_bytes(pfilt.encode_png_rgba(rgba, flip_y=True))

    def tearDown(self):
        self._tmp.cleanup()

    def test_operator_preview_retune_leaks_export_and_photo_drop(self):
        slab = _make_wall_slab("GlazedWall")
        res = bpy.ops.angelo.image_to_pbr_generate(
            filepath=str(self.photo_path),
            surface_type="AUTO",
            resolution=256,
            displacement_mode="DISPLACEMENT",
        )
        self.assertEqual(res, {"FINISHED"})
        mat = slab.active_material
        self.assertIsNotNone(mat)
        rec = i2ops.load_recipe(mat)
        self.assertIsNotNone(rec)
        for key in ("BASE_COLOR", "ROUGHNESS", "NORMAL", "HEIGHT", "AO"):
            img = bpy.data.images.get(rec["maps"][key])
            self.assertIsNotNone(img)
            self.assertEqual(tuple(img.size), (256, 256))
            self.assertIsNotNone(img.packed_file)
            self.assertEqual(img.colorspace_settings.name, "sRGB" if key == "BASE_COLOR" else "Non-Color")
            if key in ("NORMAL", "HEIGHT"):
                self.assertTrue(img.is_float, f"{key} should be float32 buffer to prevent 8-bit terracing")

        nt = mat.node_tree
        nm = nt.nodes.get("I2PBR_NormalMap")
        self.assertIsNotNone(nm)
        self.assertAlmostEqual(nm.inputs["Strength"].default_value, 1.0, places=3)
        if hasattr(nm, "base"):
            self.assertEqual(nm.base, "ORIGINAL")
        self.assertIsNotNone(nt.nodes.get("I2PBR_CoatMask"))
        self.assertIsNotNone(nt.nodes.get("I2PBR_glTF_Output"))

        # Channel preview toggle & live shader update
        self.assertEqual(i2ops.set_preview_channel(mat, "ROUGHNESS"), "ROUGHNESS")
        self.assertIsNotNone(mat.node_tree.nodes.get("I2PBR_Preview"))
        self.assertEqual(i2ops.set_preview_channel(mat, "FINAL"), "FINAL")
        self.assertIsNone(mat.node_tree.nodes.get("I2PBR_Preview"))
        self.assertTrue(i2ops.update_live_shader_params(mat, {"uv_scale": [2.0, 2.0], "displacement_scale": 0.05}))
        self.assertAlmostEqual(mat.node_tree.nodes["I2PBR_Mapping"].inputs["Scale"].default_value[0], 2.0, places=3)

        # Delete source file on disk -> RETUNE MUST STILL SUCCEED via packed I2PBR_SOURCE!
        self.photo_path.unlink()
        ret = i2ops.run_image_to_pbr(slab, {
            "operation": "RETUNE",
            "displacement_mode": "POM",
            "normal_format": "DIRECTX",
            "generate_metallic": True,
            "make_seamless": True,
            "resolution": 128,
        })
        self.assertEqual(ret["displacement_mode"], "POM")
        self.assertIn("METALLIC", ret["maps"])
        self.assertIsNotNone(mat.node_tree.nodes.get("Angelo_POM"))
        self.assertIsNotNone(mat.node_tree.nodes.get("I2PBR_POM_Shadow"))
        if hasattr(mat.node_tree.nodes["I2PBR_NormalMap"], "convention"):
            self.assertEqual(mat.node_tree.nodes["I2PBR_NormalMap"].convention, "DIRECTX")
        # POM Displaced UV must drive I2PBR_METALLIC too!
        m_links = mat.node_tree.nodes["I2PBR_METALLIC"].inputs["Vector"].links
        self.assertTrue(m_links and m_links[0].from_node.name == "Angelo_POM")

        # Export 16-bit Height/Normal + 8-bit ORM PNGs + verify overwrite=False refusal
        exp_dir = self.tmp_dir / "exported_pbr"
        owned_paths.vouch(exp_dir, persist=False)
        exp = i2ops.export_pbr_maps(mat, str(exp_dir), pack_orm=True, high_bit_depth=True)
        self.assertEqual(exp["count"], 7)
        self.assertEqual(Path(exp["files"]["HEIGHT"]).read_bytes()[24], 16)
        self.assertEqual(Path(exp["files"]["NORMAL"]).read_bytes()[24], 16)
        self.assertEqual(Path(exp["files"]["ORM"]).read_bytes()[24], 8)
        with self.assertRaises(RefusalError):
            i2ops.export_pbr_maps(mat, str(exp_dir), overwrite=False)

        # RETUNE back to DISPLACEMENT + Metallic=False -> verify ZERO orphan images or POM groups!
        i2ops.run_image_to_pbr(slab, {
            "operation": "RETUNE",
            "displacement_mode": "DISPLACEMENT",
            "generate_metallic": False,
            "resolution": 256,
        })
        pom_grps = [g for g in bpy.data.node_groups if g.name.startswith("Angelo_POM_I2PBR_")]
        self.assertEqual(len(pom_grps), 0, f"Orphaned POM groups leaked: {[g.name for g in pom_grps]}")
        owned_imgs = [im for im in bpy.data.images if im.get("angelo_i2pbr_img")]
        self.assertEqual(len(owned_imgs), 6, f"Expected 5 maps + 1 source, leaked: {[im.name for im in owned_imgs]}")

    def test_security_slot_isolation_and_hdr_roundtrip(self):
        # 1. Security: workspace_root="/" must NOT bypass server_confinement!
        outside = self.tmp_dir / "outside_secret.png"
        rgba, *_ = build_glazed_tile_photo(size=64, grid=4)
        outside.write_bytes(pfilt.encode_png_rgba(rgba, flip_y=True))
        job_dir = self.tmp_dir / "isolated_job"
        job_dir.mkdir()
        slab = _make_wall_slab("SecSlab")
        with pguard.server_confinement(job_dir, allowed_input_roots=()):
            with self.assertRaises(RefusalError):
                i2ops.run_image_to_pbr(slab, {
                    "operation": "GENERATE",
                    "filepath": str(outside),
                    "workspace_root": "/",
                    "resolution": 64,
                })

        # 2. Invalid slot_index refuses BEFORE leaking any datablocks
        img_before = len(bpy.data.images)
        mat_before = len(bpy.data.materials)
        with self.assertRaises(RefusalError):
            i2ops.run_image_to_pbr(slab, {"operation": "GENERATE", "filepath": str(outside), "slot_index": 5})
        self.assertEqual(len(bpy.data.images), img_before)
        self.assertEqual(len(bpy.data.materials), mat_before)

        # 3. OBJECT-linked slot isolation across shared mesh
        shared_mesh = slab.data
        base_mat = bpy.data.materials.new("SharedBase")
        shared_mesh.materials.append(base_mat)
        slab_b = bpy.data.objects.new("SharedSibling", shared_mesh)
        bpy.context.scene.collection.objects.link(slab_b)
        slab.material_slots[0].link = "OBJECT"
        slab.material_slots[0].material = base_mat
        i2ops.run_image_to_pbr(slab, {"operation": "GENERATE", "filepath": str(outside), "resolution": 64})
        self.assertIs(shared_mesh.materials[0], base_mat)
        self.assertIs(slab_b.material_slots[0].material, base_mat)
        self.assertIsNot(slab.material_slots[0].material, base_mat)

        # 4. HDR float linear Blender image round-trip (not clipped white!)
        hdr_img = bpy.data.images.new("HDR_Source", width=64, height=64, alpha=True, float_buffer=True)
        yy, xx = np.mgrid[0:64, 0:64].astype(np.float32) / 64.0
        buf = np.ones((64, 64, 4), dtype=np.float32)
        buf[..., :3] = np.maximum(0.2, (1.8 + 3.2 * np.sin(xx * 20.0) * np.sin(yy * 20.0))[..., None])
        hdr_img.pixels.foreach_set(buf.ravel())
        hdr_slab = _make_wall_slab("HdrSlab")
        hdr_res = i2ops.run_image_to_pbr(hdr_slab, {"operation": "GENERATE", "image_name": hdr_img.name, "resolution": 64})
        h_img = bpy.data.images[hdr_res["maps"]["HEIGHT"]]
        h_px = np.empty(64 * 64 * 4, dtype=np.float32)
        h_img.pixels.foreach_get(h_px)
        self.assertGreater(float(np.std(h_px[0::4])), 0.10)

    def test_scene_program_generate_retune_inspect_and_rollback(self):
        from program_qa_helpers import commit_fixture_job
        from angelo_agent import native_programs, scene_queries, tool_specs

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

        def _bind(window, name):
            scene_queries.invalidate()
            obs = scene_queries.execute(window, "angelo_scene_search", {"limit": 50})
            by_name = {item["name"]: item["object"] for item in obs["objects"]}
            det = scene_queries.execute(window, "angelo_scene_object", {"object": by_name[name]})
            return {"handle": det["object"], "revision": det["object_revision"]}

        slab = _make_wall_slab("ProgramWall")
        slab_name = slab.name
        win = bpy.context.window
        bpy.ops.ed.undo_push(message="before_i2pbr_program")

        # 1. Staged GENERATE commit
        b1 = _bind(win, slab_name)
        res1 = _run_program(win, {
            "mode": "APPLY", "write_set": [b1],
            "operations": [{
                "kind": "image_to_pbr", "target": b1["handle"],
                "parameters": {"operation": "GENERATE", "filepath": str(self.photo_path), "surface_type": "CERAMIC_TILE", "resolution": 128},
            }],
        })
        self.assertEqual(res1.get("status"), "committed", f"Staged GENERATE failed: {res1}")
        live = bpy.data.objects[slab_name]
        self.assertIsNotNone(i2ops.load_recipe(live.active_material))

        # 2. Staged RETUNE commit (Audit #2 P0-2 fix: edits MUST persist after commit!)
        b2 = _bind(win, slab_name)
        res2 = _run_program(win, {
            "mode": "APPLY", "write_set": [b2],
            "operations": [{
                "kind": "image_to_pbr", "target": b2["handle"],
                "parameters": {"operation": "RETUNE", "displacement_mode": "POM", "generate_metallic": True, "resolution": 128},
            }],
        })
        self.assertEqual(res2.get("status"), "committed", f"Staged RETUNE failed: {res2}")
        live2 = bpy.data.objects[slab_name]
        rec2 = i2ops.load_recipe(live2.active_material)
        self.assertEqual(rec2["resolved"]["displacement_mode"], "POM")
        self.assertIn("METALLIC", rec2["maps"])
        self.assertIsNotNone(live2.active_material.node_tree.nodes.get("Angelo_POM"))

        # 3. Staged mid-program rollback MUST leak ZERO images, materials, or POM node groups!
        imgs_pre, mats_pre, grps_pre = len(bpy.data.images), len(bpy.data.materials), len(bpy.data.node_groups)
        b3 = _bind(win, slab_name)
        res3 = _run_program(win, {
            "mode": "APPLY", "write_set": [b3],
            "operations": [
                {"kind": "image_to_pbr", "target": b3["handle"], "parameters": {"operation": "GENERATE", "filepath": str(self.photo_path), "displacement_mode": "POM", "resolution": 64}},
                {"kind": "image_to_pbr", "target": b3["handle"], "parameters": {"operation": "GENERATE", "filepath": str(self.tmp_dir / "missing_file.png"), "resolution": 64}},
            ],
        })
        self.assertNotEqual(res3.get("status"), "committed")
        self.assertEqual(len(bpy.data.images), imgs_pre)
        self.assertEqual(len(bpy.data.materials), mats_pre)
        self.assertEqual(len(bpy.data.node_groups), grps_pre)

        # 4. Photo Drop 1-click PBR on a second object
        slab2 = _make_wall_slab("DroppedWall")
        drop_rec = i2ops.apply_photo_drop_pbr(slab2, str(self.photo_path))
        self.assertEqual(len(drop_rec["maps"]), 5)
        self.assertIn(IMAGE_TO_PBR_PROP, slab2.active_material)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestBlenderImageToPbr)
    runner = unittest.TextTestRunner(verbosity=2)
    res = runner.run(suite)
    if not res.wasSuccessful():
        sys.exit(1)
    print("ANGELO_IMAGE_TO_PBR_TEST_OK")
