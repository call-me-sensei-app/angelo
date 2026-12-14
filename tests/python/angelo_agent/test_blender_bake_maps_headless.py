# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scriptable headless execution of ``bpy.ops.angelo.bake_maps`` in ``--background`` mode.

Run through ``run_native_suites.py --include test_blender_bake_maps_headless``
or an isolated Angelo with ``--background --factory-startup --python-exit-code 1
--python <this file> -- <receipt.json>``.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import bpy
import numpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use an isolated factory-startup background instance"

# Verify startup registration BEFORE importing angelo_agent manually.
_REGISTERED_AT_STARTUP = hasattr(bpy.types, "ANGELO_OT_bake_maps")


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 4
    scene.cycles.use_denoising = False


def _make_pbr_cube(name="Prop", location=(0.0, 0.0, 0.0), base_color=(0.8, 0.25, 0.1, 1.0),
                   metallic=0.35, roughness=0.45):
    bpy.ops.mesh.primitive_cube_add(location=location)
    obj = bpy.context.active_object
    obj.name = name
    mat = bpy.data.materials.new(name + "_Mat")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    # Procedural noise into Base Color + Roughness + Bump so maps are non-constant and truly baked.
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 6.0
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = 'RGBA'
    mix.inputs["A"].default_value = base_color
    mix.inputs["B"].default_value = (base_color[0] * 0.5, min(1.0, base_color[1] + 0.3), base_color[2], 1.0)
    nt.links.new(noise.outputs["Fac"], mix.inputs["Factor"])
    nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    bsdf.inputs["Metallic"].default_value = metallic
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["To Min"].default_value = max(0.05, roughness - 0.15)
    mr.inputs["To Max"].default_value = min(0.95, roughness + 0.15)
    nt.links.new(noise.outputs["Fac"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.3
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    obj.data.materials.append(mat)
    return obj


class HeadlessBakeMapsTests(unittest.TestCase):
    def setUp(self):
        _reset_scene()
        self.tmp = Path(tempfile.mkdtemp(prefix="angelo-headless-bake-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_operator_registered_in_background_with_script_props(self):
        self.assertTrue(_REGISTERED_AT_STARTUP, "ANGELO_OT_bake_maps should auto-register in --background")
        rna_props = set(bpy.ops.angelo.bake_maps.get_rna_type().properties.keys())
        for expected in (
            "output", "resolution", "packing", "maps", "format", "depth", "samples", "margin",
            "use_selected_to_active", "cage_object", "extrusion", "ray_distance",
            "create_material", "assign_material", "atlas", "run_now",
        ):
            self.assertIn(expected, rna_props)

    def test_02_no_selection_returns_cancelled_not_finished(self):
        with self.assertRaisesRegex(RuntimeError, "Select at least one mesh"):
            bpy.ops.angelo.bake_maps()

    def test_03_zero_arg_headless_bakes_packed_images_and_restores_scene(self):
        obj = _make_pbr_cube("ZeroArgProp")
        scene = bpy.context.scene
        scene.render.engine = 'BLENDER_EEVEE'
        scene.cycles.samples = 17
        nodes_before = len(obj.data.materials[0].node_tree.nodes)

        res = bpy.ops.angelo.bake_maps(resolution=64, samples=4)
        self.assertEqual(res, {'FINISHED'})
        self.assertEqual(scene.render.engine, 'BLENDER_EEVEE')
        self.assertEqual(scene.cycles.samples, 17)
        self.assertEqual(len(obj.data.materials[0].node_tree.nodes), nodes_before)

        baked_mat = bpy.data.materials.get("ZeroArgProp Baked")
        self.assertIsNotNone(baked_mat, "Expected baked material created in zero-arg headless mode")
        tex_images = [n.image for n in baked_mat.node_tree.nodes if n.type == 'TEX_IMAGE' and n.image is not None]
        self.assertGreaterEqual(len(tex_images), 3)
        for img in tex_images:
            self.assertIsNotNone(img.packed_file, f"Expected {img.name} to be packed internally")
            self.assertEqual(tuple(img.size), (64, 64))
        # No scratch images leaked.
        self.assertFalse(any(img.name.startswith("Angelo Bake") for img in bpy.data.images))

    def test_04_folder_output_assign_and_glb_export_pipeline(self):
        obj = _make_pbr_cube("GameProp")
        out_dir = self.tmp / "maps"
        res = bpy.ops.angelo.bake_maps(
            output=str(out_dir),
            resolution=64,
            packing='GLTF',
            samples=4,
            margin=4,
            create_material=True,
            assign_material=True,
        )
        self.assertEqual(res, {'FINISHED'})
        written = {p.name for p in out_dir.iterdir() if p.is_file()}
        self.assertIn("GameProp_BaseColor.png", written)
        self.assertIn("GameProp_OcclusionRoughnessMetallic.png", written)
        self.assertIn("GameProp_Normal.png", written)
        self.assertEqual(obj.data.materials[0].name, "GameProp Baked")

        # Export baked prop directly to GLB and verify textures embedded.
        glb_path = self.tmp / "prop.glb"
        bpy.ops.preferences.addon_enable(module="io_scene_gltf2")
        exp_res = bpy.ops.export_scene.gltf(filepath=str(glb_path), export_format='GLB')
        self.assertEqual(exp_res, {'FINISHED'})
        self.assertGreater(glb_path.stat().st_size, 1000)

    def test_05_selected_to_active_high_to_low(self):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=1.0)
        low = bpy.context.active_object
        low.name = "PropLow"
        bpy.ops.object.shade_smooth()
        low_mat = bpy.data.materials.new("LowMat")
        low_mat.use_nodes = True
        low.data.materials.append(low_mat)

        bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24, radius=1.04)
        high = bpy.context.active_object
        high.name = "PropHigh"
        bpy.ops.object.shade_smooth()
        high_mat = bpy.data.materials.new("HighMat")
        high_mat.use_nodes = True
        high_mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.85, 0.15, 0.1, 1.0)
        high.data.materials.append(high_mat)

        bpy.ops.object.select_all(action='DESELECT')
        high.select_set(True)
        low.select_set(True)
        bpy.context.view_layer.objects.active = low

        out_dir = self.tmp / "h2l"
        res = bpy.ops.angelo.bake_maps(
            output=str(out_dir),
            resolution=64,
            packing='GLTF',
            samples=4,
            margin=4,
            use_selected_to_active=True,
        )
        self.assertEqual(res, {'FINISHED'})
        written = {p.name for p in out_dir.iterdir() if p.is_file()}
        self.assertIn("PropLow_BaseColor.png", written)
        self.assertIn("PropLow_Normal.png", written)
        self.assertIn("PropLow_Height.png", written)
        self.assertIn("PropLow_OcclusionRoughnessMetallic.png", written)

        # Verify BaseColor pixel carries the high-poly sRGB-encoded color
        # (linear 0.85, 0.15, 0.10 -> sRGB ~0.93, 0.42, 0.35), not blank/black.
        img = bpy.data.images.load(str(out_dir / "PropLow_BaseColor.png"), check_existing=False)
        px = numpy.empty(len(img.pixels), dtype=numpy.float32)
        img.pixels.foreach_get(px)
        px = px.reshape(64, 64, 4)
        mean_r = float(px[..., 0].mean())
        mean_g = float(px[..., 1].mean())
        mean_b = float(px[..., 2].mean())
        self.assertGreater(mean_r, 0.85)
        self.assertLess(mean_g, 0.50)
        self.assertGreater(mean_r - mean_g, 0.40)
        self.assertLess(mean_b, 0.42)

    def test_06_separate_exr_custom_maps_and_atlas(self):
        a = _make_pbr_cube("MeshA", location=(-2.0, 0.0, 0.0), base_color=(0.9, 0.1, 0.1, 1.0))
        b = _make_pbr_cube("MeshB", location=(2.0, 0.0, 0.0), base_color=(0.1, 0.1, 0.9, 1.0))
        bpy.ops.object.select_all(action='DESELECT')
        a.select_set(True)
        b.select_set(True)
        bpy.context.view_layer.objects.active = a

        out_dir = self.tmp / "atlas_exr"
        res = bpy.ops.angelo.bake_maps(
            output=str(out_dir),
            resolution=64,
            packing='SEPARATE',
            maps="BASE_COLOR,ROUGHNESS",
            format='OPEN_EXR',
            samples=2,
            margin=2,
            atlas=True,
        )
        self.assertEqual(res, {'FINISHED'})
        written = {p.name for p in out_dir.iterdir() if p.is_file()}
        self.assertIn("MeshA_BaseColor.exr", written)
        self.assertIn("MeshA_Roughness.exr", written)

    def test_07_gui_default_call_keeps_card_path(self):
        from angelo_agent import bake_maps_headless
        fake_props = SimpleNamespace(is_property_set=lambda _name: False)
        fake_op = SimpleNamespace(output="", run_now=False, properties=fake_props)
        self.assertFalse(bake_maps_headless.wants_headless(fake_op, background=False))
        fake_op_run = SimpleNamespace(output="", run_now=True, properties=fake_props)
        self.assertTrue(bake_maps_headless.wants_headless(fake_op_run, background=False))

    def test_08_multi_aov_matches_single_step_parity(self):
        # Verify single-session multi-AOV + C++ low-poly geometry matches ANGELO_BAKE_DISABLE_AOV=1.
        bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=1.0)
        low = bpy.context.active_object
        low.name = "ParityLow"
        bpy.ops.object.shade_smooth()
        low_mat = bpy.data.materials.new("ParityLowMat")
        low_mat.use_nodes = True
        low.data.materials.append(low_mat)

        bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24, radius=1.04)
        high = bpy.context.active_object
        high.name = "ParityHigh"
        bpy.ops.object.shade_smooth()
        high_mat = bpy.data.materials.new("ParityHighMat")
        high_mat.use_nodes = True
        nt = high_mat.node_tree
        bsdf = nt.nodes["Principled BSDF"]
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 6.0
        nt.links.new(noise.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(noise.outputs["Fac"], bsdf.inputs["Roughness"])
        bsdf.inputs["Metallic"].default_value = 0.75
        high.data.materials.append(high_mat)

        bpy.ops.object.select_all(action='DESELECT')
        high.select_set(True)
        low.select_set(True)
        bpy.context.view_layer.objects.active = low

        out_aov = self.tmp / "parity_aov"
        out_ref = self.tmp / "parity_ref"
        prev = os.environ.pop("ANGELO_BAKE_DISABLE_AOV", None)
        try:
            res_aov = bpy.ops.angelo.bake_maps(
                output=str(out_aov), resolution=64, packing='GLTF', format='OPEN_EXR', samples=8,
                margin=4, use_selected_to_active=True, create_material=False,
            )
            self.assertEqual(res_aov, {'FINISHED'})
            os.environ["ANGELO_BAKE_DISABLE_AOV"] = "1"
            res_ref = bpy.ops.angelo.bake_maps(
                output=str(out_ref), resolution=64, packing='GLTF', format='OPEN_EXR', samples=8,
                margin=4, use_selected_to_active=True, create_material=False,
            )
            self.assertEqual(res_ref, {'FINISHED'})
        finally:
            if prev is None:
                os.environ.pop("ANGELO_BAKE_DISABLE_AOV", None)
            else:
                os.environ["ANGELO_BAKE_DISABLE_AOV"] = prev

        for name in ("ParityLow_BaseColor.exr", "ParityLow_Normal.exr", "ParityLow_Height.exr",
                     "ParityLow_OcclusionRoughnessMetallic.exr"):
            img_a = bpy.data.images.load(str(out_aov / name), check_existing=False)
            img_r = bpy.data.images.load(str(out_ref / name), check_existing=False)
            arr_a = numpy.empty(len(img_a.pixels), dtype=numpy.float32)
            arr_r = numpy.empty(len(img_r.pixels), dtype=numpy.float32)
            img_a.pixels.foreach_get(arr_a)
            img_r.pixels.foreach_get(arr_r)
            diff = numpy.abs(arr_a - arr_r)
            # AO uses stochastic rays across different RNG offsets; deterministic maps match tightly.
            mean_tol = 0.03 if "Occlusion" in name else 0.002
            self.assertLess(float(diff.mean()), mean_tol, f"{name} mean diff {diff.mean():.5f}")


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    receipt = Path(arguments[0]) if arguments else Path(os.environ["ANGELO_QA_DIR"]) / "bake-maps-headless.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(HeadlessBakeMapsTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    receipt.write_text(json.dumps({
        "success": result.wasSuccessful(),
        "tests": result.testsRun,
        "failures": [str(t) for t, _ in result.failures],
        "errors": [str(t) for t, _ in result.errors],
        "blender": bpy.app.version_string,
    }, indent=2) + "\n")
    print("RECEIPT " + receipt.read_text())
    if not result.wasSuccessful():
        raise AssertionError("Headless Bake Maps suite failed")
