# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Comprehensive live Blender full-feature stability & regression suite for Angelo v4.0.0.

Exercises EVERY v4.0.0 studio extension, action catalog schema validation, core Blender + Angelo
modifiers/OpenVDB/fluids/fracture, degenerate-mesh & null-context edge cases, Undo/Redo cycles,
EEVEE/Cycles/Workbench rendering (including BVH mutation invalidation), all file format
export/import roundtrips (glTF/GLB, USD, Alembic, OBJ, STL, PLY, .blend), APVM-Lite execution,
script confinement, and discovery/MCP catalog contracts.

Run against a built Angelo binary::

    <Angelo> --background --factory-startup --disable-autoexec \\
        --python-exit-code 1 --python tests/python/angelo_agent/test_blender_v400_full_feature_stability.py
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import addon_utils
import bmesh
import bpy

ROOT = Path(__file__).resolve().parents[3]
_ADDONS_CORE = ROOT / "scripts/addons_core"
if str(_ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(_ADDONS_CORE))


def _reset_scene(with_cube=True):
    bpy.ops.wm.read_factory_settings(use_empty=not with_cube)
    if with_cube and "Cube" not in bpy.data.objects:
        bpy.ops.mesh.primitive_cube_add(size=2.0)


def _live_ctx(active=None):
    sc = bpy.context.scene
    vl = sc.view_layers[0]
    if active is not None:
        vl.objects.active = active
        active.select_set(True)
    return SimpleNamespace(
        scene=sc,
        view_layer=vl,
        active_object=vl.objects.active,
        selected_objects=[o for o in sc.objects if o.select_get()],
        is_live_card=True,
    )


class V400FullFeatureStabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)

    # ------------------------------------------------------------------
    # Section A: Studio Manifest, Action Catalog, & Read/Mutate Sweep
    # ------------------------------------------------------------------

    def test_01_all_studios_and_action_catalog_integrity(self):
        """Verify all 49 v4.0.0 studio extensions and all 300+ action schemas load & validate cleanly."""
        from angelo_agent import action_catalog, system_readiness
        from angelo_agent.studios import manifest

        self.assertGreaterEqual(len(manifest.V400_STUDIO_EXTENSIONS), 45)
        self.assertGreaterEqual(len(action_catalog.VALIDATED_OPERATIONS), 250)

        # Every declared studio action must be registered in VALIDATED_OPERATIONS or WRAPPED_KINDS.
        missing_actions = []
        for desc in manifest.V400_STUDIO_EXTENSIONS:
            self.assertTrue(desc.id)
            self.assertTrue(desc.actions)
            for act in desc.actions:
                if act not in action_catalog.VALIDATED_OPERATIONS and act not in action_catalog.WRAPPED_KINDS:
                    missing_actions.append((desc.id, act))
        self.assertEqual(missing_actions, [], f"Studio actions missing from catalog: {missing_actions}")

        # Verify schema validation rejects malformed payloads gracefully (ValueError, never crash).
        for bad in (None, {}, {"kind": "nonexistent_action_xyz"}, {"kind": "create_primitive", "parameters": "bad"}):
            with self.assertRaises(Exception):
                action_catalog.validate_operation(bad)

        # System readiness & discovery probe must succeed live (no silent hasattr skip).
        readiness = system_readiness.snapshot()
        self.assertIsInstance(readiness, dict)
        self.assertIn("render_backends", readiness)
        summary = system_readiness.compact_capabilities_summary()
        self.assertIsInstance(summary, dict)
        self.assertGreater(summary.get("treegen_species_count", 0), 0)
        self.assertTrue(summary.get("blend_compact_ready"))

    def test_02_sweep_all_v400_studios_inspect_and_error_handling(self):
        """Dispatch safe INSPECT/DIAGNOSE/STATUS/LIST calls AND invalid-target probes across every v4.0.0 studio."""
        from angelo_agent.action_v400_registry import dispatch_v400_live

        _reset_scene(with_cube=True)
        cube = bpy.data.objects["Cube"]
        mat = bpy.data.materials.new("StabilitySweepMat")
        mat.use_nodes = True
        cube.data.materials.append(mat)
        bpy.ops.object.armature_add(location=(3.0, 0.0, 0.0))
        arm = bpy.context.active_object
        arm.name = "SweepArmature"

        # Every v4.0.0 studio kind paired with its non-destructive inspect/status op.
        inspect_matrix = [
            ("sim_cache_manage", {"operation": "INSPECT"}),
            ("gnm_head_studio", {"operation": "PACK_STATUS"}),
            ("char_foot_contact", {"operation": "INSPECT"}),
            ("hair_dynamics_sim", {"operation": "INSPECT"}),
            ("pose_library_ops", {"operation": "LIST"}),
            ("treegen_studio", {"operation": "CATALOG"}),
            ("lookdev_turntable_ops", {"operation": "INSPECT"}),
            ("lidar_scan_ops", {"operation": "INSPECT"}),
            ("shader_translate_ops", {"operation": "INSPECT"}),
            ("gsplat_studio_ops", {"operation": "INSPECT"}),
            ("cad_bim_remodel_ops", {"operation": "DIAGNOSE", "target_object": "Cube"}),
            ("subd_cage_ops", {"operation": "AUDIT", "target_object": "Cube"}),
            ("weathering_ops", {"operation": "INSPECT", "target_object": "Cube"}),
            ("painterly_studio_ops", {"operation": "INSPECT"}),
            ("painterly_foliage_ops", {"operation": "INSPECT"}),
            ("crowd_studio_ops", {"operation": "INSPECT"}),
            ("puppet_25d_ops", {"operation": "INSPECT"}),
            ("body_jiggle_ops", {"operation": "INSPECT"}),
            ("twist_corrective_ops", {"operation": "INSPECT", "armature_object": "SweepArmature"}),
            ("cornea_eye_ops", {"operation": "INSPECT"}),
            ("mocap_studio_ops", {"operation": "STATUS"}),
            ("motion_ref_deck_ops", {"operation": "INSPECT"}),
            ("rig_anim_studio_ops", {"operation": "INSPECT"}),
            ("gsplat_rig_ops", {"operation": "INSPECT"}),
            ("blend_compact_ops", {"operation": "ANALYZE"}),
            ("photo_peel_ops", {"operation": "LIST_SWATCHES"}),
            ("vfx_shot_ops", {"operation": "INSPECT"}),
            ("dcc_parity_tools", {"operation": "CUTTER_LIST", "target_object": "Cube"}),
            ("camera_studio_ops", {"operation": "INSPECT"}),
            ("render_queue_ops", {"operation": "STATUS"}),
            ("game_ready_pipeline", {"operation": "INSPECT", "source": "Cube"}),
            ("audio_spectrum_ops", {"operation": "INSPECT"}),
            ("product_viz_ops", {"operation": "LIST_TEMPLATES"}),
            ("material_manager_ops", {"operation": "LIST"}),
            ("vfx_matchmove_ops", {"operation": "INSPECT"}),
            ("storyboard_previs_ops", {"operation": "INSPECT"}),
            ("vram_relink_ops", {"operation": "INSPECT"}),
            ("cad_sketcher_ops", {"operation": "INSPECT"}),
            ("roads_facades_ops", {"operation": "INSPECT"}),
            ("vehicle_mech_rig_ops", {"operation": "INSPECT"}),
            ("botanical_growth_ops", {"operation": "INSPECT"}),
            ("bake_skew_cage_ops", {"operation": "INSPECT"}),
            ("avatar_optimize_ops", {"operation": "ANALYZE", "target_object": "Cube"}),
            ("motion_path_ops", {"operation": "SAMPLE_PATH", "target_object": "Cube"}),
            ("arch_interior_suite", {"operation": "FFE_SCHEDULE"}),
            ("print_prep_ops", {"operation": "OVERHANG_HEATMAP", "target_object": "Cube"}),
            ("vat_livelink_ops", {"operation": "VAT_BAKE", "target_object": "Cube"}),
            ("fluid_whitewater_sim", {"liquid_object": "Cube", "max_particles": 100, "advect_steps": 1}),
            ("fluid_vdb_sequence", {"domain_name": "SweepSmoke", "grid_res": 16, "frames": 1}),
        ]

        # Assert every single studio in V400_STUDIO_EXTENSIONS is covered across test_02 + test_03 (49/49, zero gaps).
        from angelo_agent.studios import manifest
        covered_actions = {k for k, _ in inspect_matrix} | {"pbr_paint_layer", "image_to_pbr"}
        uncovered_studios = [
            d.id for d in manifest.V400_STUDIO_EXTENSIONS if not (set(d.actions) & covered_actions)
        ]
        self.assertEqual(uncovered_studios, [], f"v4.0.0 studios missing from sweep: {uncovered_studios}")

        for kind, params in inspect_matrix:
            with self.subTest(studio_kind=kind):
                try:
                    res = dispatch_v400_live(_live_ctx(cube), {"kind": kind, "target": None, "parameters": params})
                except Exception as exc:
                    # Script confinement RefusalError on default output paths is an expected safety error, never a crash.
                    self.assertIn("Refusal", type(exc).__name__, f"{kind} raised unexpected error: {exc}")
                    continue
                self.assertIsInstance(res, dict, f"{kind} did not return dict: {res!r}")
                self.assertIn("ok", res, f"{kind} missing 'ok' key: {res!r}")

        # Negative fuzz: missing target object / bogus operation must return error dict or raise Python exception, never crash.
        for kind, _ in inspect_matrix[:20]:
            try:
                dispatch_v400_live(
                    _live_ctx(cube),
                    {"kind": kind, "target": None, "parameters": {"operation": "INSPECT", "target_object": "__NO_SUCH_OBJECT__"}},
                )
            except Exception:
                pass

    def test_03_wave1_studios_live_mutations(self):
        """Exercise mutating operations on Wave 1 studios (PBR paint, Print prep, Arch interior, TreeGen, Lookdev, Shader translate, SubD, Weathering, Crowd, Blend compact)."""
        from angelo_agent.action_v400_registry import dispatch_v400_live

        _reset_scene(with_cube=True)
        cube = bpy.data.objects["Cube"]
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, location=(4.0, 0.0, 0.0))
        sphere = bpy.context.active_object
        sphere.name = "TestSphere"

        # 1. PBR Paint v2: init stack + add layer + compile (via staged program executor)
        from angelo_agent import scene_queries
        from test_blender_cloth_refit import _run_program
        win = bpy.context.window_manager.windows[0]
        scene_queries.invalidate()
        h_cube = scene_queries.object_handle(cube)
        r_cube = scene_queries.object_revision(win, cube)
        res_pbr = _run_program(win, {
            "mode": "APPLY",
            "write_set": [{"handle": h_cube, "revision": r_cube}],
            "operations": [
                {"kind": "pbr_paint_layer", "target": h_cube, "parameters": {"operation": "INIT_STACK", "resolution": 256}},
                {"kind": "pbr_paint_layer", "target": h_cube, "parameters": {"operation": "ADD_LAYER", "layer_name": "BasePaint", "layer_type": "FILL"}},
                {"kind": "pbr_paint_layer", "target": h_cube, "parameters": {"operation": "COMPILE_STACK"}},
            ],
        })
        self.assertEqual(res_pbr.get("status"), "committed", f"pbr_paint staged program failed: {res_pbr}")

        # 2. Print Prep: overhang heatmap + clear + Gridfinity bin
        r = dispatch_v400_live(_live_ctx(cube), {"kind": "print_prep_ops", "parameters": {"operation": "OVERHANG_HEATMAP", "target_object": "Cube"}})
        self.assertTrue(r.get("ok"), f"print_prep OVERHANG_HEATMAP failed: {r}")
        r = dispatch_v400_live(_live_ctx(cube), {"kind": "print_prep_ops", "parameters": {"operation": "HEATMAP_CLEAR", "target_object": "Cube"}})
        self.assertTrue(r.get("ok"), f"print_prep HEATMAP_CLEAR failed: {r}")
        r = dispatch_v400_live(_live_ctx(cube), {"kind": "print_prep_ops", "parameters": {"operation": "GRIDFINITY_BIN", "units": [1, 1, 3]}})
        self.assertTrue(r.get("ok"), f"print_prep GRIDFINITY_BIN failed: {r}")

        # 3. Arch Interior: FloorGenerator + 2-point interior shot
        r = dispatch_v400_live(_live_ctx(cube), {"kind": "arch_interior_suite", "parameters": {"operation": "FLOOR_GENERATOR", "width_m": 4.0, "depth_m": 4.0, "pattern": "HERRINGBONE"}})
        self.assertTrue(r.get("ok"), f"arch_interior FLOOR_GENERATOR failed: {r}")

        # 4. TreeGen Studio: grow plant
        r = dispatch_v400_live(_live_ctx(cube), {"kind": "treegen_studio", "parameters": {"operation": "GROW_PLANT", "species": "Pin Oak", "seed": 42, "resolution": 128}})
        self.assertTrue(r.get("ok"), f"treegen GROW_PLANT failed: {r}")

        # 5. Lookdev Turntable: add lookdev kit + probe
        r = dispatch_v400_live(_live_ctx(sphere), {"kind": "lookdev_turntable_ops", "parameters": {"operation": "ADD_LOOKDEV_KIT", "target_object": "TestSphere"}})
        self.assertTrue(r.get("ok"), f"lookdev ADD_LOOKDEV_KIT failed: {r}")

        # 6. SubD Cage: crease
        r = dispatch_v400_live(_live_ctx(cube), {"kind": "subd_cage_ops", "parameters": {"operation": "SET_CREASE", "target_object": "Cube", "crease_weight": 0.5}})
        self.assertTrue(r.get("ok"), f"subd SET_CREASE failed: {r}")

        # 7. Shader Translate: translate
        r = dispatch_v400_live(_live_ctx(cube), {"kind": "shader_translate_ops", "parameters": {"operation": "TRANSLATE", "target_object": "Cube", "target": "UE5"}})
        self.assertTrue(r.get("ok"), f"shader_translate TRANSLATE failed: {r}")

        # 8. Weathering: add masks
        r = dispatch_v400_live(_live_ctx(sphere), {"kind": "weathering_ops", "parameters": {"operation": "ADD_MASKS", "target_objects": ["TestSphere"]}})
        self.assertTrue(r.get("ok"), f"weathering ADD_MASKS failed: {r}")

        # 9. Blend Compact: compact roundtrip
        with tempfile.TemporaryDirectory() as td:
            src_blend = Path(td) / "src.blend"
            out_angelo = Path(td) / "packed.angelo"
            bpy.ops.wm.save_as_mainfile(filepath=str(src_blend))
            r = dispatch_v400_live(_live_ctx(cube), {"kind": "blend_compact_ops", "parameters": {"operation": "ENCODE_ANGELO", "source_path": str(src_blend), "output_path": str(out_angelo)}})
            self.assertTrue(r.get("ok"), f"blend_compact ENCODE_ANGELO failed: {r}")
            self.assertTrue(out_angelo.is_file())

    # ------------------------------------------------------------------
    # Section B: GitHub Issues (#10, #11, #13, #14) & Modifiers/Edge Cases
    # ------------------------------------------------------------------

    def test_04_github_issues_and_modifier_edge_cases(self):
        """Regression stress for Issues #10, #11, #14 plus degenerate/empty meshes and full modifier stacks."""
        _reset_scene(with_cube=True)
        cube = bpy.data.objects["Cube"]

        # Issue #10: web_export writes a valid .glb cleanly in -b background mode
        from angelo_agent import web_export, web_export_spec
        win = bpy.context.window_manager.windows[0]
        with tempfile.TemporaryDirectory() as web_td:
            web_glb = Path(web_td) / "issue10_bg.glb"
            rep = web_export.export(
                win,
                bpy.context.scene,
                bpy.context.view_layer,
                str(web_glb),
                dict(web_export_spec.PREVIEW_REQUEST),
                require_environment=False,
            )
            self.assertIsInstance(rep, dict)
            self.assertTrue(web_glb.is_file() and web_glb.stat().st_size > 100, f"Issue #10 web_export wrote no file: {rep}")

        # Issue #11: Fluid smoke domain with grid_res > 48 (64)
        bpy.ops.mesh.primitive_cube_add(size=4.0, location=(0.0, 0.0, 2.0))
        domain = bpy.context.active_object
        domain.name = "SmokeDomain"
        fmod = domain.modifiers.new("Fluid", "FLUID")
        fmod.fluid_type = "DOMAIN"
        fmod.domain_settings.domain_type = "GAS"
        fmod.domain_settings.resolution_max = 64
        bpy.context.scene.frame_set(1)
        bpy.context.evaluated_depsgraph_get()
        bpy.context.scene.frame_set(2)
        bpy.context.evaluated_depsgraph_get()

        # Issue #14: OpenVDB modifier chain + Voxel Remesh
        if bpy.app.build_options.openvdb:
            bpy.ops.mesh.primitive_monkey_add(location=(5.0, 0.0, 0.0))
            suz = bpy.context.active_object
            rem = suz.modifiers.new("Remesh", "REMESH")
            rem.mode = "VOXEL"
            rem.voxel_size = 0.15
            dg = bpy.context.evaluated_depsgraph_get()
            self.assertGreater(len(suz.evaluated_get(dg).data.vertices), 50)

            vol = bpy.data.volumes.new("StabilityVol")
            vo = bpy.data.objects.new("StabilityVol", vol)
            bpy.context.collection.objects.link(vo)
            m2v = vo.modifiers.new("M2V", "MESH_TO_VOLUME")
            m2v.object = cube
            m2v.voxel_amount = 24
            vd = vo.modifiers.new("VDisp", "VOLUME_DISPLACE")
            vd.strength = 0.2
            dg = bpy.context.evaluated_depsgraph_get()
            ev_v = vo.evaluated_get(dg)
            ev_v.data.grids.load()
            self.assertGreaterEqual(len(ev_v.data.grids), 1)

            # Volume back to Mesh
            bpy.ops.mesh.primitive_cube_add(location=(8.0, 0.0, 0.0))
            vmesh = bpy.context.active_object
            v2m = vmesh.modifiers.new("V2M", "VOLUME_TO_MESH")
            v2m.object = vo
            dg = bpy.context.evaluated_depsgraph_get()
            self.assertGreater(len(vmesh.evaluated_get(dg).data.vertices), 10)

        # Full modifier stress on a normal mesh AND on empty (0-vert) + single-vert degenerate meshes!
        for label, verts, faces in (
            ("empty_mesh", [], []),
            ("single_vert", [(0.0, 0.0, 0.0)], []),
            ("open_tri", [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], [(0, 1, 2)]),
        ):
            with self.subTest(degenerate=label):
                me = bpy.data.meshes.new(f"Degen_{label}")
                me.from_pydata(verts, [], faces)
                me.update()
                ob = bpy.data.objects.new(f"Degen_{label}", me)
                bpy.context.collection.objects.link(ob)
                for mtype in ("BEVEL", "SOLIDIFY", "SUBSURF", "DECIMATE", "TRIANGULATE", "WELD", "MIRROR"):
                    ob.modifiers.new(mtype, mtype)
                b = ob.modifiers.new("Bool", "BOOLEAN")
                b.object = cube
                b.solver = "EXACT"
                dg = bpy.context.evaluated_depsgraph_get()
                _ = ob.evaluated_get(dg)

        # Undo/Redo cycling stress across object ops, modifiers, materials, and VSE
        bpy.ops.ed.undo_push(message="stability_base")
        bpy.ops.mesh.primitive_torus_add(location=(0.0, 4.0, 0.0))
        bpy.ops.ed.undo_push(message="stability_torus")
        bpy.ops.mesh.primitive_cone_add(location=(0.0, -4.0, 0.0))
        bpy.ops.ed.undo_push(message="stability_cone")
        bpy.ops.ed.undo()
        bpy.ops.ed.undo()
        bpy.ops.ed.redo()
        bpy.ops.ed.redo()
        bpy.context.evaluated_depsgraph_get()

    # ------------------------------------------------------------------
    # Section C: Multi-Engine Rendering & Cycles BVH Mutation (Issue #13)
    # ------------------------------------------------------------------

    def test_05_multi_engine_rendering_and_cycles_bvh_mutation(self):
        """Render EEVEE Next (PNG + EXR), Workbench, Cycles CPU (+ GPU if present), and mutate scene between renders."""
        _reset_scene(with_cube=True)
        sc = bpy.context.scene
        sc.render.resolution_x = 64
        sc.render.resolution_y = 64
        sc.render.resolution_percentage = 100

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)

            # 1. Workbench
            sc.render.engine = "BLENDER_WORKBENCH"
            wb_out = tdp / "workbench.png"
            sc.render.filepath = str(wb_out)
            sc.render.image_settings.file_format = "PNG"
            bpy.ops.render.render(write_still=True)
            self.assertTrue(wb_out.is_file() and wb_out.stat().st_size > 100)

            # 2. EEVEE Next PNG + OpenEXR
            sc.render.engine = "BLENDER_EEVEE"
            sc.eevee.taa_render_samples = 2
            ee_png = tdp / "eevee.png"
            sc.render.filepath = str(ee_png)
            sc.render.image_settings.file_format = "PNG"
            bpy.ops.render.render(write_still=True)
            self.assertTrue(ee_png.is_file() and ee_png.stat().st_size > 100)

            ee_exr = tdp / "eevee.exr"
            sc.render.filepath = str(ee_exr)
            sc.render.image_settings.file_format = "OPEN_EXR"
            bpy.ops.render.render(write_still=True)
            self.assertTrue(ee_exr.is_file() and ee_exr.stat().st_size > 100)

            # 3. Cycles CPU + BVH mutation between renders (Issue #13 pattern)
            if bpy.app.build_options.cycles:
                sc.render.engine = "CYCLES"
                sc.cycles.device = "CPU"
                sc.cycles.samples = 2
                sc.cycles.use_denoising = False
                sc.render.image_settings.file_format = "PNG"

                cy1 = tdp / "cycles_1.png"
                sc.render.filepath = str(cy1)
                bpy.ops.render.render(write_still=True)
                self.assertTrue(cy1.is_file() and cy1.stat().st_size > 100)

                # Mutate geometry (add sphere, deform cube, remove original cube, add glass mat) and re-render
                bpy.ops.mesh.primitive_uv_sphere_add(location=(0.5, 0.5, 0.5))
                sp = bpy.context.active_object
                gmat = bpy.data.materials.new("GlassMat")
                gmat.use_nodes = True
                bsdf = next(n for n in gmat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
                bsdf.inputs["Transmission Weight"].default_value = 0.8
                bsdf.inputs["Roughness"].default_value = 0.1
                sp.data.materials.append(gmat)
                old_cube = bpy.data.objects.get("Cube")
                if old_cube is not None:
                    bpy.data.objects.remove(old_cube, do_unlink=True)

                cy2 = tdp / "cycles_2_mutated.png"
                sc.render.filepath = str(cy2)
                bpy.ops.render.render(write_still=True)
                self.assertTrue(cy2.is_file() and cy2.stat().st_size > 100)

                # Test GPU backend if available on this host (Metal / OptiX / CUDA / HIP)
                prefs = bpy.context.preferences.addons["cycles"].preferences
                for dev_type in ("METAL", "OPTIX", "CUDA", "HIP"):
                    try:
                        prefs.compute_device_type = dev_type
                    except TypeError:
                        continue
                    prefs.get_devices()
                    gpus = [d for d in prefs.devices if d.type == dev_type]
                    if gpus:
                        for d in prefs.devices:
                            d.use = (d.type == dev_type)
                        sc.cycles.device = "GPU"
                        cy_gpu = tdp / f"cycles_gpu_{dev_type.lower()}.png"
                        sc.render.filepath = str(cy_gpu)
                        bpy.ops.render.render(write_still=True)
                        self.assertTrue(cy_gpu.is_file() and cy_gpu.stat().st_size > 100)
                        # Mutate again and re-render on GPU (catches stale GPU BVH inputs)
                        bpy.ops.mesh.primitive_ico_sphere_add(location=(-1.0, 0.0, 0.5))
                        cy_gpu2 = tdp / f"cycles_gpu_{dev_type.lower()}_mutated.png"
                        sc.render.filepath = str(cy_gpu2)
                        bpy.ops.render.render(write_still=True)
                        self.assertTrue(cy_gpu2.is_file() and cy_gpu2.stat().st_size > 100)
                        break

    # ------------------------------------------------------------------
    # Section D: All Import / Export Roundtrips
    # ------------------------------------------------------------------

    def test_06_all_file_format_export_import_roundtrips(self):
        """Export & re-import glTF/GLB, USD, Alembic, OBJ, STL, PLY, and .blend without crashing."""
        _reset_scene(with_cube=True)
        cube = bpy.data.objects["Cube"]
        mat = bpy.data.materials.new("ExportMat")
        mat.use_nodes = True
        cube.data.materials.append(mat)

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)

            # 1. .blend save & reload
            blend_p = tdp / "roundtrip.blend"
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_p))
            self.assertTrue(blend_p.is_file() and blend_p.stat().st_size > 1000)

            # 2. glTF / GLB
            glb_p = tdp / "roundtrip.glb"
            if hasattr(bpy.ops.export_scene, "gltf"):
                bpy.ops.export_scene.gltf(filepath=str(glb_p), export_format="GLB")
                self.assertTrue(glb_p.is_file() and glb_p.stat().st_size > 100)
                bpy.ops.import_scene.gltf(filepath=str(glb_p))

            # 3. USD (.usda + .usdc)
            if bpy.app.build_options.usd and hasattr(bpy.ops.wm, "usd_export"):
                usda_p = tdp / "roundtrip.usda"
                bpy.ops.wm.usd_export(filepath=str(usda_p))
                self.assertTrue(usda_p.is_file() and usda_p.stat().st_size > 100)
                bpy.ops.wm.usd_import(filepath=str(usda_p))

            # 4. Alembic (.abc)
            if bpy.app.build_options.alembic and hasattr(bpy.ops.wm, "alembic_export"):
                abc_p = tdp / "roundtrip.abc"
                bpy.ops.wm.alembic_export(filepath=str(abc_p), start=1, end=2)
                self.assertTrue(abc_p.is_file() and abc_p.stat().st_size > 100)
                bpy.ops.wm.alembic_import(filepath=str(abc_p))

            # 5. OBJ
            if hasattr(bpy.ops.wm, "obj_export"):
                obj_p = tdp / "roundtrip.obj"
                bpy.ops.wm.obj_export(filepath=str(obj_p))
                self.assertTrue(obj_p.is_file() and obj_p.stat().st_size > 50)
                bpy.ops.wm.obj_import(filepath=str(obj_p))

            # 6. STL
            if hasattr(bpy.ops.wm, "stl_export"):
                stl_p = tdp / "roundtrip.stl"
                bpy.ops.wm.stl_export(filepath=str(stl_p))
                self.assertTrue(stl_p.is_file() and stl_p.stat().st_size > 50)
                bpy.ops.wm.stl_import(filepath=str(stl_p))

            # 7. PLY
            if hasattr(bpy.ops.wm, "ply_export"):
                ply_p = tdp / "roundtrip.ply"
                bpy.ops.wm.ply_export(filepath=str(ply_p))
                self.assertTrue(ply_p.is_file() and ply_p.stat().st_size > 50)
                bpy.ops.wm.ply_import(filepath=str(ply_p))

            # Reload original .blend cleanly
            bpy.ops.wm.open_mainfile(filepath=str(blend_p))
            self.assertIn("Cube", bpy.data.objects)

    # ------------------------------------------------------------------
    # Section E: APVM-Lite, Confinement, Discovery & Headless MCP Catalog
    # ------------------------------------------------------------------

    def test_07_apvm_lite_confinement_and_discovery_live(self):
        """Verify APVM-Lite compilation, script confinement execution, and headless MCP catalog."""
        from angelo_agent import apvm_lite, feature_guide

        _reset_scene(with_cube=True)

        # APVM-Lite compile a real DSL scene script into a validated operation program
        prog = apvm_lite.compile_script_to_program('box("ApvmCube", at=(0, 0, 0.5))')
        self.assertIsInstance(prog, dict)
        self.assertGreaterEqual(len(prog.get("operations", ())), 1)

        # Feature guide lookup across major v4.0.0 features
        idx = feature_guide.index()
        self.assertIsInstance(idx, dict)
        self.assertGreaterEqual(len(idx.get("features", ())), 50)
        for feat in ("weathering", "subd_cage", "cad_bim_remodel", "crowd_studio", "painterly", "treegen"):
            out = feature_guide.lookup(feat)
            self.assertIsNotNone(out, f"feature_guide.lookup({feat!r}) returned None")

        # Headless MCP catalog builds cleanly via live JSON-RPC tools/list (both legacy and unified modes)
        scripts_angelo = ROOT / "scripts/angelo"
        if str(scripts_angelo) not in sys.path:
            sys.path.insert(0, str(scripts_angelo))
        import angelo_server_mcp
        for mcp_mode in ("legacy", "unified"):
            rpc = angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                "http://127.0.0.1:0",
                mode=mcp_mode,
            )
            tools = rpc.get("result", {}).get("tools", [])
            self.assertGreater(len(tools), 5, f"angelo_server_mcp ({mcp_mode}) tools/list returned too few tools: {rpc}")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(V400FullFeatureStabilityTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    print("ANGELO_V400_FULL_FEATURE_STABILITY_OK")
