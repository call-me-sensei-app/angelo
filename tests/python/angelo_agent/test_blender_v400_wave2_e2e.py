# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless ``Angelo -b`` end-to-end verification covering all 11 v4.0.0 Wave 2 community features."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import suite_isolation  # noqa: F401, E402

import json
import math
import tempfile
import time
from types import SimpleNamespace
import unittest
import wave

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import action_catalog, action_v400_registry as v4r, agent_catalog_readonly  # noqa: E402
from angelo_agent.studios._shared.fcurve_io import find_fcurve, write_fcurve_samples  # noqa: E402
from angelo_agent.studios._shared.image_io import read_bpy_image_rgba  # noqa: E402
from angelo_agent.studios.camera_studio.relight import estimate_light_from_pixels  # noqa: E402
from angelo_agent.studios.render_queue.ops import _ACTIVE_HANDLES, _reconcile_active_workers  # noqa: E402
from angelo_agent.studios.render_queue.state import RenderQueueStore  # noqa: E402
from angelo_agent.studios.render_queue.worker import _confine_compositor_file_outputs  # noqa: E402


def _live_ctx(active=None):
    sc = bpy.context.scene
    vl = bpy.context.view_layer
    if active is not None:
        vl.objects.active = active
    return SimpleNamespace(scene=sc, view_layer=vl, active_object=vl.objects.active, selected_objects=list(vl.objects.selected), is_live_card=True)


def _dispatch(kind, params, active=None):
    return v4r.dispatch_v400_live(_live_ctx(active), {"kind": kind, "target": None, "parameters": params})


class TestBlenderV400Wave2LiveE2E(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=False)

    def test_01_and_06_camera_match_relight_physical_camera_and_rigs(self):
        # Perspective match with synthetic 2-point lines -> apply camera + floor + shadow catcher -> relight -> physical EV -> level -> rig
        lines = [
            {"axis": "X", "p0": [400, 700], "p1": [900, 620]},
            {"axis": "X", "p0": [400, 420], "p1": [900, 460]},
            {"axis": "Y", "p0": [900, 620], "p1": [1450, 720]},
            {"axis": "Y", "p0": [900, 460], "p1": [1450, 410]},
        ]
        sol = _dispatch("camera_studio_ops", {"operation": "MATCH_SOLVE", "lines": lines, "image_width_px": 1920, "image_height_px": 1080})
        self.assertTrue(sol["ok"], sol)
        self.assertGreater(sol["measured"]["focal_mm"], 10.0)

        app = _dispatch("camera_studio_ops", {"operation": "MATCH_APPLY", "lines": lines, "create_floor": True, "shadow_catcher": True})
        self.assertTrue(app["ok"], app)
        cam = bpy.data.objects.get("Angelo_Matched_Camera")
        flr = bpy.data.objects.get("Angelo_Matched_Floor")
        self.assertIsNotNone(cam)
        self.assertIsNotNone(flr)
        self.assertTrue(flr.is_shadow_catcher)

        # Backplate relighting
        rel = _dispatch("camera_studio_ops", {"operation": "RELIGHT_APPLY", "camera_object": cam.name})
        self.assertTrue(rel["ok"], rel)
        self.assertIn("Angelo_Backplate_Sun", bpy.data.objects)

        # Physical camera EV100 + Kelvin WB (verify scene brightness preserved on first enable!)
        exp_before = float(bpy.context.scene.view_settings.exposure)
        ex = _dispatch("camera_studio_ops", {
            "operation": "SET_EXPOSURE", "camera_object": cam.name,
            "fstop": 2.8, "shutter_s": 1.0 / 125.0, "iso": 100.0, "kelvin": 5200.0, "bokeh_preset": "ANAMORPHIC_2X",
        })
        self.assertTrue(ex["ok"], ex)
        self.assertAlmostEqual(float(bpy.context.scene.view_settings.exposure), exp_before, places=3)
        self.assertTrue(bpy.context.scene.view_settings.use_white_balance)
        self.assertAlmostEqual(bpy.context.scene.view_settings.white_balance_temperature, 5200.0, places=1)
        self.assertAlmostEqual(cam.data.dof.aperture_ratio, 2.0, places=3)

        # Auto 2-point vertical tilt-shift
        cam.rotation_euler = (math.radians(102.0), math.radians(2.0), 0.3)
        lvl = _dispatch("camera_studio_ops", {"operation": "LEVEL_VERTICALS", "camera_object": cam.name})
        self.assertTrue(lvl["ok"], lvl)
        self.assertAlmostEqual(cam.rotation_euler[0], 0.5 * math.pi, places=4)
        self.assertGreater(abs(cam.data.shift_y), 0.05)

        # Turntable rig -> ChannelBag keys on parent empty (not camera!) -> remove rig
        rig = _dispatch("camera_studio_ops", {"operation": "RIG_ADD", "camera_object": cam.name, "rig_type": "TURNTABLE", "frame_start": 1, "frame_end": 12})
        self.assertTrue(rig["ok"], rig)
        rig_empty = bpy.data.objects.get(rig["measured"]["rig_empty"])
        self.assertIsNotNone(rig_empty)
        self.assertIsNotNone(find_fcurve(rig_empty, "location", 0))
        rem = _dispatch("camera_studio_ops", {"operation": "RIG_REMOVE", "camera_object": cam.name})
        self.assertTrue(rem["ok"] and rem["measured"]["removed"])

    def test_02_game_ready_pipeline_e2e(self):
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=1.0)
        src = bpy.context.active_object
        src.name = "AI_Scan_Rock"
        with tempfile.TemporaryDirectory() as td:
            res = _dispatch("game_ready_pipeline", {
                "operation": "RUN", "source": src.name, "target_tris": 180,
                "texture_size": 128, "engine": "UNREAL", "output_dir": td, "overwrite": True,
            })
            self.assertTrue(res["ok"], res)
            m = res["measured"]
            self.assertLess(m["tris_out"], m["tris_in"])
            self.assertEqual(len(m["files"]), 3)
            for fp in m["files"]:
                self.assertTrue(Path(fp).is_file() and Path(fp).stat().st_size > 100)
            # Restore brings source back and removes game-ready copy
            rst = _dispatch("game_ready_pipeline", {"operation": "RESTORE", "source": src.name})
            self.assertTrue(rst["ok"] and rst["measured"]["removed_game_ready"])

    def test_03_audio_fft_spectrum_and_channelbag_bake(self):
        cube = bpy.data.objects["Cube"]
        with tempfile.TemporaryDirectory() as td:
            wav_fp = Path(td) / "pulse.wav"
            sr = 22050
            t = np.arange(sr, dtype=np.float32) / float(sr)
            sig = 0.8 * np.sin(2.0 * math.pi * 100.0 * t)
            pcm = np.clip(sig * 32767.0, -32768, 32767).astype("<i2")
            with wave.open(str(wav_fp), "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr); wf.writeframes(pcm.tobytes())

            an = _dispatch("audio_spectrum_ops", {"operation": "ANALYZE", "audio_path": str(wav_fp), "bands": 8, "frame_start": 1, "frame_end": 24})
            self.assertTrue(an["ok"], an)
            self.assertEqual(an["measured"]["band_count"], 8)

            bf = _dispatch("audio_spectrum_ops", {"operation": "BIND_FIELD", "audio_path": str(wav_fp), "target_object": cube.name, "bands": 8, "frame_start": 1, "frame_end": 12})
            self.assertTrue(bf["ok"], bf)
            self.assertIsNotNone(find_fcurve(cube, '["angelo_audio_band_00"]', 0))

            bk = _dispatch("audio_spectrum_ops", {
                "operation": "BAKE_FCURVES", "audio_path": str(wav_fp), "bands": 8, "frame_start": 1, "frame_end": 12,
                "targets": [{"object_name": cube.name, "mode": "SCALE_Z", "band_index": 0, "base_value": 1.0, "gain": 2.0}],
            })
            self.assertTrue(bk["ok"], bk)
            fc = find_fcurve(cube, "scale", 2)
            self.assertIsNotNone(fc)
            self.assertEqual(len(fc.keyframe_points), 12)

    def test_04_background_render_queue_real_worker_e2e(self):
        sc = bpy.context.scene
        sc.render.engine = "BLENDER_WORKBENCH"
        sc.render.resolution_x = 128
        sc.render.resolution_y = 72
        with tempfile.TemporaryDirectory() as td:
            enq = _dispatch("render_queue_ops", {
                "operation": "ENQUEUE", "queue_dir": td, "keep_viewport_smooth": True,
                "jobs": [{"label": "QuickWorkbench", "frame_start": 1, "frame_end": 1,
                          "overrides": {"engine": "BLENDER_WORKBENCH", "resolution_x": 128, "resolution_y": 72, "keep_viewport_smooth": True}}],
            })
            self.assertTrue(enq["ok"], enq)
            jid = enq["measured"]["enqueued"][0]
            st = _dispatch("render_queue_ops", {"operation": "START", "queue_dir": td})
            self.assertTrue(st["ok"], st)
            self.assertEqual(st["measured"]["started_job_id"], jid)
            # Wait up to 25s for real background Angelo -b worker to finish 1 tiny Workbench frame
            deadline = time.time() + 25.0
            final_job = None
            while time.time() < deadline:
                cur = _dispatch("render_queue_ops", {"operation": "STATUS", "queue_dir": td})
                final_job = cur["measured"]["jobs"][0]
                if final_job["state"] in {"COMPLETED", "FAILED"}:
                    break
                time.sleep(0.3)
            # Clean up handle if still alive
            for hk in [k for k in list(_ACTIVE_HANDLES.keys()) if (k == jid or (isinstance(k, tuple) and k[1] == jid))]:
                _ACTIVE_HANDLES.pop(hk).terminate_group()
            self.assertIsNotNone(final_job)
            self.assertEqual(final_job["state"], "COMPLETED", f"Worker failed; log={Path(final_job['log_path']).read_text(errors='replace')[-600:]}")
            self.assertEqual(final_job["frames_done"], 1)
            self.assertTrue(Path(final_job["last_image"]).is_file())
            # Pure read-only STATUS MUST NOT write director_review_sheet.html!
            sheet_p = Path(td) / "director_review_sheet.html"
            self.assertFalse(sheet_p.exists(), "STATUS must be pure read-only and never write review sheet!")
            # Explicit REVIEW_SHEET writes self-contained HTML with real <img> thumbnail
            rv = _dispatch("render_queue_ops", {"operation": "REVIEW_SHEET", "queue_dir": td})
            self.assertTrue(rv["ok"], rv)
            self.assertTrue(sheet_p.is_file())
            self.assertIn("<img src=", sheet_p.read_text(encoding="utf-8"))
            # CLEAR_DONE writes/preserves review sheet BEFORE removing completed jobs!
            cd_res = _dispatch("render_queue_ops", {"operation": "CLEAR_DONE", "queue_dir": td})
            self.assertTrue(cd_res["ok"] and cd_res["measured"]["cleared_count"] == 1, cd_res)
            self.assertIn("QuickWorkbench", sheet_p.read_text(encoding="utf-8"))

            # Stale RUNNING job recovery on restart (empty _ACTIVE_HANDLES -> INTERRUPTED)
            store = RenderQueueStore(td)
            store.add_job({"job_id": "rq_stale", "label": "Orphaned", "state": "RUNNING", "frame_start": 1, "frame_end": 2})
            _reconcile_active_workers(store)
            self.assertEqual(store.get_job("rq_stale")["state"], "INTERRUPTED")

            # Blender 5.3 Compositor confinement: top-level AND nested CompositorNodeGroup File Output confined & muted!
            outside_dir = Path(td) / "outside_escape"
            confined_dir = Path(td) / "confined_safe"
            if not getattr(sc, "compositing_node_group", None):
                sc.compositing_node_group = bpy.data.node_groups.new("TestCompTree", "CompositorNodeTree")
            ct = sc.compositing_node_group
            n_top = ct.nodes.new("CompositorNodeOutputFile")
            if hasattr(n_top, "directory"):
                n_top.directory = str(outside_dir)
            elif hasattr(n_top, "base_path"):
                n_top.base_path = str(outside_dir)
            sub_ng = bpy.data.node_groups.new("NestedCompGroup", "CompositorNodeTree")
            n_sub = sub_ng.nodes.new("CompositorNodeOutputFile")
            if hasattr(n_sub, "directory"):
                n_sub.directory = str(outside_dir)
            elif hasattr(n_sub, "base_path"):
                n_sub.base_path = str(outside_dir)
            grp_node = ct.nodes.new("CompositorNodeGroup")
            grp_node.node_tree = sub_ng
            _confine_compositor_file_outputs(sc, confined_dir)
            for node in (n_top, n_sub):
                self.assertTrue(node.mute, "Compositor File Output must be muted under worker confinement")
                out_dir = getattr(node, "directory", None) or getattr(node, "base_path", "")
                self.assertTrue(str(Path(out_dir).resolve()).startswith(str(confined_dir.resolve())), out_dir)

    def test_05_avatar_optimizer_mask_export_copy_and_atlas(self):
        # Inner body sphere (r=0.95) with a shape key + outer opaque garment sphere (r=0.96)
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=0.95)
        body = bpy.context.active_object
        body.name = "AvatarBody"
        sk_b = body.shape_key_add(name="Basis", from_mix=False); sk_b.value = 0.0
        sk_e = body.shape_key_add(name="Breathe", from_mix=False); sk_e.value = 0.0
        m1 = bpy.data.materials.new("SkinMat"); body.data.materials.append(m1)

        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=0.96)
        garment = bpy.context.active_object
        garment.name = "Jacket"
        m2 = bpy.data.materials.new("JacketMat"); garment.data.materials.append(m2)

        an = _dispatch("avatar_optimize_ops", {"operation": "ANALYZE", "body": body.name, "garments": [garment.name], "platform": "VRCHAT_PC"})
        self.assertTrue(an["ok"], an)
        self.assertIn(an["measured"]["rank"], {"EXCELLENT", "GOOD", "MEDIUM", "POOR", "VERY_POOR"})

        mk = _dispatch("avatar_optimize_ops", {
            "operation": "APPLY_MASK", "body": body.name, "garments": [garment.name],
            "mode": "TOGGLEABLE_MASK", "margin_mm": 30.0, "erode_rings": 0,
        })
        self.assertTrue(mk["ok"], mk)
        self.assertGreater(mk["measured"]["occluded_face_count"], 50)

        exp = _dispatch("avatar_optimize_ops", {
            "operation": "BUILD_EXPORT_COPY", "body": body.name, "garments": [garment.name],
            "margin_mm": 30.0, "erode_rings": 0,
        })
        self.assertTrue(exp["ok"], exp)
        self.assertGreater(exp["measured"]["tris_saved"], 50)
        self.assertEqual(exp["measured"]["shape_keys_preserved"], 2)

        with tempfile.TemporaryDirectory() as td:
            at = _dispatch("avatar_optimize_ops", {
                "operation": "BUILD_ATLAS", "target_objects": [body.name, garment.name],
                "atlas_size": 256, "output_dir": td, "overwrite": True,
            })
            self.assertTrue(at["ok"], at)
            self.assertGreaterEqual(len(at["measured"]["files"]), 2)

    def test_07_08_09_10_11_maker_packaging_paths_hardsurface_materials(self):
        # #7 Functional Maker Kit (verify 0 non-manifold edges on bolt, nut, snap-fit, hinge, Gridfinity bin!)
        for op_nm, extra in (
            ("THREADED_BOLT", {"size": "M6", "length_mm": 16.0}),
            ("THREADED_NUT", {"size": "M6"}),
            ("INSERT_POCKET", {"size": "M3"}),
            ("SNAP_FIT", {"material": "PETG"}),
            ("LIVING_HINGE", {"material": "PP"}),
            ("GRIDFINITY_BIN", {"units": [2, 1, 3]}),
            ("GRIDFINITY_BASEPLATE", {"units": [2, 2]}),
        ):
            r = _dispatch("print_prep_ops", {"operation": op_nm, **extra})
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["details"]["non_manifold_edges"], 0, f"{op_nm} produced non-manifold edges!")

        # #8 Packaging Dieline Fold + Exploded View
        dl = _dispatch("product_viz_ops", {"operation": "CREATE_DIELINE", "template": "FEFCO_0201_RSC", "name": "TestBox", "fold": 0.0})
        self.assertTrue(dl["ok"], dl)
        fd = _dispatch("product_viz_ops", {"operation": "SET_FOLD", "target_object": "TestBox", "fold": 1.0, "animate_fold": True})
        self.assertTrue(fd["ok"], fd)
        ex = _dispatch("product_viz_ops", {"operation": "EXPLODE", "target_objects": ["Cube", "TestBox"], "explode_mode": "RADIAL"})
        self.assertTrue(ex["ok"], ex)
        rs = _dispatch("product_viz_ops", {"operation": "RESET", "target_objects": ["Cube", "TestBox"]})
        self.assertTrue(rs["ok"], rs)

        # #9 Editable 3D Motion Paths on Blender 5.3 ChannelBag
        cube = bpy.data.objects["Cube"]
        for fr, pos in ((1, (0, 0, 0)), (10, (1, 3, 0)), (20, (2, 0, 0))):
            cube.location = pos
            cube.keyframe_insert("location", frame=fr)
        sm = _dispatch("motion_path_ops", {"operation": "SMOOTH_ARC", "target": cube.name, "strength": 0.8})
        self.assertTrue(sm["ok"], sm)
        ed = _dispatch("motion_path_ops", {"operation": "EDIT_KEY", "target": cube.name, "frame": 10, "world_position": [1.0, 1.5, 0.5], "handle_right_world": [1.4, 1.8, 0.5]})
        self.assertTrue(ed["ok"] and ed["measured"]["handles_normalized"], ed)

        # #10 Hard-Surface Quick-Stack: Basepoint Snap + Live Boolean Cutter + Modifier Jump + Auto-Restoring Node Preview
        bpy.ops.mesh.primitive_cube_add(size=0.8, location=(0.5, 0.5, 0.5))
        cutter = bpy.context.active_object
        cutter.name = "BoolCutter"
        bp = _dispatch("dcc_parity_tools", {
            "operation": "MOVE_BY_BASEPOINT", "target_object": cutter.name,
            "source_point": [0.5, 0.5, 0.5], "target_point": [0.6, 0.4, 0.5],
        })
        self.assertTrue(bp["ok"], bp)
        self.assertAlmostEqual(cutter.location.x, 0.6, places=4)
        ca = _dispatch("dcc_parity_tools", {"operation": "CUTTER_ADD", "target_object": cube.name, "cutter": cutter.name, "auto_bevel": True})
        self.assertTrue(ca["ok"], ca)
        self.assertEqual(ca["measured"]["solver"], "MANIFOLD")
        self.assertEqual(cutter.display_type, "WIRE")
        self.assertTrue(cutter.hide_render)
        mm = _dispatch("dcc_parity_tools", {"operation": "MODIFIER_MOVE", "target_object": cube.name, "modifier_name": "Angelo_WeightedNormal", "modifier_move": "TOP"})
        self.assertTrue(mm["ok"] and mm["measured"]["modifier_order"][0] == "Angelo_WeightedNormal", mm)
        npv = _dispatch("dcc_parity_tools", {"operation": "NODE_PREVIEW", "material_name": "Material", "enabled": True, "force_preview": True})
        self.assertTrue(npv["ok"] and npv["measured"]["preview_active"], npv)
        npr = _dispatch("dcc_parity_tools", {"operation": "NODE_PREVIEW", "enabled": False})
        self.assertTrue(npr["ok"] and npr["measured"]["restored_materials"] >= 1, npr)

        # #11 Visual Material Manager: Structural Duplicate Consolidate + Purge Unused Slots + Lossless View Override
        m_a = bpy.data.materials.new("Steel")
        m_b = bpy.data.materials.new("Steel.001")
        m_c = bpy.data.materials.new("Steel.002")
        m_c.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.1, 0.2, 0.9, 1.0)
        cube.data.materials.clear()
        cube.data.materials.append(m_b)
        cube.data.materials.append(m_c)  # Unused slot index 1!
        fd_m = _dispatch("material_manager_ops", {"operation": "FIND_DUPLICATES", "materials": ["Steel", "Steel.001", "Steel.002"]})
        self.assertTrue(fd_m["ok"], fd_m)
        self.assertEqual(fd_m["measured"]["duplicate_count"], 1)
        cn = _dispatch("material_manager_ops", {
            "operation": "CONSOLIDATE", "materials": ["Steel", "Steel.001", "Steel.002"],
            "plan_hash": fd_m["measured"]["plan_hash"],
        })
        self.assertTrue(cn["ok"] and cn["measured"]["merged_count"] == 1, cn)
        self.assertEqual(cube.data.materials[0].name, "Steel")
        pg = _dispatch("material_manager_ops", {"operation": "PURGE_SLOTS", "target_objects": [cube.name]})
        self.assertTrue(pg["ok"] and pg["measured"]["purged_slots"] == 1, pg)
        sv = _dispatch("material_manager_ops", {"operation": "SET_VIEW", "view_mode": "CLAY"})
        self.assertTrue(sv["ok"] and sv["measured"]["render_safe"], sv)
        self.assertIsNone(bpy.context.view_layer.material_override)  # NEVER pollutes final renders!

    def test_08_audit_regressions_live_blender(self):
        sc = bpy.context.scene
        # 1. P0-03: print_prep_ops KEYED_CUT_SPLIT with validated clearance_mm=None + INSERT_POCKET placement
        cube = bpy.data.objects["Cube"]
        val_op = action_catalog.validate_operation({
            "kind": "print_prep_ops",
            "target": "scn:" + "a" * 32 + ":0",
            "parameters": {"operation": "KEYED_CUT_SPLIT", "target_object": cube.name},
        })
        self.assertIsNone(val_op["parameters"].get("clearance_mm"))
        ks = _dispatch("print_prep_ops", val_op["parameters"])
        self.assertTrue(ks["ok"], ks)
        ins = _dispatch("print_prep_ops", {
            "operation": "INSERT_POCKET", "size": "M3",
            "location": [0.1, 0.2, 0.3], "normal": [0.0, 0.0, 1.0],
        })
        self.assertTrue(ins["ok"], ins)
        ins_obj = bpy.data.objects.get(ins["details"]["object"])
        self.assertIsNotNone(ins_obj)
        self.assertAlmostEqual(ins_obj.location.x, 0.1, places=4)

        # 2. P0-04/P0-05: Avatar BUILD_EXPORT_COPY preserves vertex groups, weights, Armature & parent; RESTORE no ReferenceError; UV_TILE_DISCARD idempotent
        arm_d = bpy.data.armatures.new("TestArm")
        arm_o = bpy.data.objects.new("TestRig", arm_d)
        sc.collection.objects.link(arm_o)
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12, radius=0.95)
        body = bpy.context.active_object
        body.name = "RiggedBody"
        body.parent = arm_o
        vg_sp = body.vertex_groups.new(name="Spine")
        vg_ch = body.vertex_groups.new(name="Chest")
        vg_sp.add(list(range(len(body.data.vertices))), 0.6, "REPLACE")
        vg_ch.add(list(range(len(body.data.vertices))), 0.4, "REPLACE")
        am = body.modifiers.new("RigArmature", "ARMATURE")
        am.object = arm_o
        body.shape_key_add(name="Basis", from_mix=False)
        body.shape_key_add(name="Smile", from_mix=False)
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12, radius=0.96)
        jacket = bpy.context.active_object
        jacket.name = "RiggedJacket"
        # Trim lower hemisphere so RiggedJacket covers only the upper body (realistic shirt/jacket leaving lower body intact!)
        import bmesh
        bm_j = bmesh.new()
        bm_j.from_mesh(jacket.data)
        bmesh.ops.delete(bm_j, geom=[f for f in bm_j.faces if f.calc_center_median().z < 0.0], context="FACES")
        bm_j.to_mesh(jacket.data)
        bm_j.free()
        jacket.data.update()
        exp = _dispatch("avatar_optimize_ops", {
            "operation": "BUILD_EXPORT_COPY", "body": body.name, "garments": [jacket.name],
            "margin_mm": 30.0, "erode_rings": 0,
        })
        self.assertTrue(exp["ok"], exp)
        exp_obj = bpy.data.objects.get(exp["measured"]["export_copy"])
        self.assertIsNotNone(exp_obj)
        self.assertGreater(exp["measured"]["deleted_faces"], 10)
        self.assertGreater(len(exp_obj.data.vertices), 10)
        self.assertEqual(len(exp_obj.vertex_groups), 2)
        self.assertTrue(any(m.type == "ARMATURE" and m.object == arm_o for m in exp_obj.modifiers))
        self.assertEqual(exp_obj.parent, arm_o)
        self.assertTrue(all(len(v.groups) == 2 for v in exp_obj.data.vertices), "All surviving vertices must keep Spine & Chest bone weights!")
        # Mask + RESTORE (must not raise ReferenceError!) + idempotent UV_TILE_DISCARD
        mk = _dispatch("avatar_optimize_ops", {"operation": "APPLY_MASK", "body": body.name, "garments": [jacket.name], "mode": "TOGGLEABLE_MASK", "margin_mm": 30.0, "erode_rings": 0})
        self.assertTrue(mk["ok"], mk)
        rst = _dispatch("avatar_optimize_ops", {"operation": "RESTORE", "body": body.name})
        self.assertTrue(rst["ok"], rst)
        uv1 = _dispatch("avatar_optimize_ops", {"operation": "APPLY_MASK", "body": body.name, "garments": [jacket.name], "mode": "UV_TILE_DISCARD", "margin_mm": 30.0, "erode_rings": 0})
        self.assertTrue(uv1["ok"], uv1)
        uv_layer = body.data.uv_layers.active
        u_after_1 = [round(l.uv.x, 4) for l in uv_layer.data]
        uv2 = _dispatch("avatar_optimize_ops", {"operation": "APPLY_MASK", "body": body.name, "garments": [jacket.name], "mode": "UV_TILE_DISCARD", "margin_mm": 30.0, "erode_rings": 0})
        self.assertTrue(uv2["ok"], uv2)
        u_after_2 = [round(l.uv.x, 4) for l in uv_layer.data]
        self.assertEqual(u_after_1, u_after_2, "UV_TILE_DISCARD must be idempotent across repeated runs!")

        # 3. P0-07: Material Manager force_pairs NEVER bypasses plan_hash; PURGE_SLOTS safe with Curves/Fonts & preserves non-0 material indices!
        m1 = bpy.data.materials.new("AutoA"); m2 = bpy.data.materials.new("AutoA.001")
        m3 = bpy.data.materials.new("ForceKeep"); m4 = bpy.data.materials.new("ForceDrop")
        m4.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.2, 0.8, 0.3, 1.0)
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(4, 0, 0))
        m_cube = bpy.context.active_object
        m_cube.data.materials.append(m1)   # slot 0 (unused!)
        m_cube.data.materials.append(m2)   # slot 1 (used!)
        m_cube.data.materials.append(m4)   # slot 2 (used!)
        for idx, poly in enumerate(m_cube.data.polygons):
            poly.material_index = 1 if idx < 3 else 2
        # Add Curve and Font objects to scene to guarantee PURGE_SLOTS never crashes on non-Mesh!
        bpy.ops.curve.primitive_bezier_curve_add()
        bpy.ops.object.text_add()
        fp_res = _dispatch("material_manager_ops", {"operation": "CONSOLIDATE", "force_pairs": [{"keep": "ForceKeep", "merge": "ForceDrop"}]})
        self.assertTrue(fp_res["ok"], fp_res)
        self.assertEqual(fp_res["measured"]["merged_count"], 1, "force_pairs without plan_hash must merge ONLY explicit pairs!")
        self.assertIsNotNone(bpy.data.materials.get("AutoA.001"))
        pg_res = _dispatch("material_manager_ops", {"operation": "PURGE_SLOTS"})
        self.assertTrue(pg_res["ok"], pg_res)
        # Slot 0 was purged -> remaining 2 slots must preserve distinct indices 0 and 1 across faces!
        self.assertEqual(len(m_cube.data.materials), 2)
        used_idx = {p.material_index for p in m_cube.data.polygons}
        self.assertEqual(used_idx, {0, 1}, "PURGE_SLOTS must preserve remapped polygon material indices!")

        # 4. P0-08: Game-Ready Unreal pipeline wires DirectX -Y invert node & ORM roughness/metallic!
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=0.8, location=(8, 0, 0))
        gr_src = bpy.context.active_object
        gr_src.name = "ScanAsset"
        with tempfile.TemporaryDirectory() as td:
            gr = _dispatch("game_ready_pipeline", {
                "operation": "RUN", "source": gr_src.name, "target_tris": 60,
                "texture_size": 64, "engine": "UNREAL", "output_dir": td, "overwrite": True,
            })
            self.assertTrue(gr["ok"], gr)
            gr_obj = bpy.data.objects.get(gr["measured"]["game_ready_object"])
            nt = gr_obj.data.materials[0].node_tree
            node_types = {n.type for n in nt.nodes}
            self.assertIn("SEPARATE_COLOR", node_types)
            self.assertIn("COMBINE_COLOR", node_types)
            bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
            self.assertTrue(bsdf.inputs["Roughness"].is_linked)
            self.assertTrue(bsdf.inputs["Metallic"].is_linked)

        # 5. P0-10: Camera top-down pixel relight + RIG_BAKE + fcurve_io append (clear_existing=False)
        img = bpy.data.images.new("SkyTestImg", width=32, height=32, alpha=True)
        px = np.zeros((32, 32, 4), dtype=np.float32)
        px[:, :, 3] = 1.0
        # Blender bottom-up: top rows (y=24..31) are bright cool sky, bottom rows (y=0..7) are warm dark ground
        px[24:32, :, :3] = [0.55, 0.75, 0.98]
        px[0:8, :, :3] = [0.20, 0.04, 0.02]
        img.pixels.foreach_set(px.ravel())
        cam = bpy.data.objects["Camera"]
        cam.data.show_background_images = True
        bg = cam.data.background_images.new()
        bg.image = img
        rel_rec = _dispatch("camera_studio_ops", {"operation": "RELIGHT_ESTIMATE", "camera_object": cam.name})
        self.assertTrue(rel_rec["ok"], rel_rec)
        rel_est = rel_rec["measured"]
        self.assertGreater(rel_est["sun_color_linear"][2], rel_est["sun_color_linear"][0], "Relight must sample cool TOP sky rows, not warm bottom ground!")
        self.assertGreater(rel_est["elevation_deg"], 30.0)  # Default camera tilts -26.4 deg downward -> ~61.8 - 26.4 = 35.4 deg world elevation!
        cam.data.background_images.clear()
        write_fcurve_samples(cam, "location", 0, [(1, 1.0), (2, 2.0)], clear_existing=True)
        write_fcurve_samples(cam, "location", 0, [(3, 3.0), (4, 4.0)], clear_existing=False)
        fc_x = find_fcurve(cam, "location", 0)
        self.assertEqual([(round(kp.co.x, 1), round(kp.co.y, 1)) for kp in fc_x.keyframe_points], [(1.0, 1.0), (2.0, 2.0), (3.0, 3.0), (4.0, 4.0)])
        rig_bk = _dispatch("camera_studio_ops", {"operation": "RIG_BAKE", "camera_object": cam.name, "rig_type": "TURNTABLE", "frame_start": 1, "frame_end": 8})
        self.assertTrue(rig_bk["ok"] and rig_bk["measured"]["baked"], rig_bk)
        self.assertIsNone(cam.parent)

        # 6. P0-11: ProductViz EXPLODE + RESET removes delta_location F-Curves & skips untagged; BOTTLE_LATHE has 2 slots
        bpy.ops.mesh.primitive_cube_add(size=0.5, location=(-4, 0, 0))
        untagged = bpy.context.active_object
        untagged.delta_location = (0.3, 0.0, 0.0)
        bt = _dispatch("product_viz_ops", {"operation": "CREATE_DIELINE", "template": "BOTTLE_LATHE", "name": "TestBottle"})
        self.assertTrue(bt["ok"], bt)
        bt_obj = bpy.data.objects.get("TestBottle")
        self.assertEqual(len(bt_obj.data.materials), 2)
        ex = _dispatch("product_viz_ops", {"operation": "EXPLODE", "target_objects": [bt_obj.name, m_cube.name], "animate_explode": True})
        self.assertTrue(ex["ok"], ex)
        rs = _dispatch("product_viz_ops", {"operation": "RESET", "target_objects": [bt_obj.name, m_cube.name, untagged.name]})
        self.assertTrue(rs["ok"], rs)
        self.assertIsNone(find_fcurve(bt_obj, "delta_location", 0))
        self.assertAlmostEqual(untagged.delta_location.x, 0.3, places=4, msg="RESET must not clobber untagged user objects!")

        # 7. P0-12: Audio UNBIND removes baked scale F-Curves & refuses unknown target
        with tempfile.TemporaryDirectory() as td:
            wav_fp = Path(td) / "t.wav"
            sr = 22050
            sig = 0.7 * np.sin(2.0 * math.pi * 120.0 * np.arange(sr, dtype=np.float32) / sr)
            with wave.open(str(wav_fp), "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
                wf.writeframes(np.clip(sig * 32767, -32768, 32767).astype("<i2").tobytes())
            bk = _dispatch("audio_spectrum_ops", {
                "operation": "BAKE_FCURVES", "audio_path": str(wav_fp), "frame_start": 1, "frame_end": 8,
                "targets": [{"object_name": m_cube.name, "mode": "SCALE_Z", "band_index": 0}],
            })
            self.assertTrue(bk["ok"] and find_fcurve(m_cube, "scale", 2) is not None, bk)
            ub = _dispatch("audio_spectrum_ops", {"operation": "UNBIND", "target_object": m_cube.name})
            self.assertTrue(ub["ok"] and find_fcurve(m_cube, "scale", 2) is None, ub)
            ub_bad = _dispatch("audio_spectrum_ops", {"operation": "UNBIND", "target_object": "NoSuchObj"})
            self.assertFalse(ub_bad["ok"])

        # 8. P0-13 + Motion Paths: CUTTER_APPLY preserves SUBSURF; unkeyed Y=5 preserved on motion_path_ops
        bpy.ops.mesh.primitive_cube_add(size=1.2, location=(-8, 0, 0))
        hs_host = bpy.context.active_object
        hs_host.modifiers.new("KeepSubsurf", "SUBSURF")
        bpy.ops.mesh.primitive_cube_add(size=0.6, location=(-7.7, 0, 0))
        hs_cut = bpy.context.active_object
        ca = _dispatch("dcc_parity_tools", {"operation": "CUTTER_ADD", "target_object": hs_host.name, "cutter": hs_cut.name, "auto_bevel": False})
        self.assertTrue(ca["ok"], ca)
        cap = _dispatch("dcc_parity_tools", {"operation": "CUTTER_APPLY", "target_object": hs_host.name})
        self.assertTrue(cap["ok"], cap)
        self.assertIn("KeepSubsurf", [m.name for m in hs_host.modifiers], "CUTTER_APPLY must preserve non-boolean modifiers!")
        # Draft angle CORNER domain on vertical cube walls + CLEAR removes angelo_inspect_* attributes
        da = _dispatch("dcc_parity_tools", {"operation": "SURFACE_INSPECTION", "target_object": m_cube.name, "inspection_mode": "DRAFT_ANGLE"})
        self.assertTrue(da["ok"], da)
        cl = _dispatch("dcc_parity_tools", {"operation": "SURFACE_INSPECTION", "target_object": m_cube.name, "inspection_mode": "CLEAR"})
        self.assertTrue(cl["ok"] and not any(a.name.startswith("angelo_inspect_") for a in m_cube.data.attributes), cl)
        # Motion path preserves unkeyed Y=5.0 axis
        bpy.ops.mesh.primitive_cube_add(size=0.5, location=(0.0, 5.0, 0.0))
        mp_obj = bpy.context.active_object
        for fr, x_val in ((1, 0.0), (10, 2.0), (20, 4.0)):
            mp_obj.location.x = x_val
            mp_obj.keyframe_insert("location", index=0, frame=fr)
        sm = _dispatch("motion_path_ops", {"operation": "SMOOTH_ARC", "target": mp_obj.name, "strength": 0.5})
        self.assertTrue(sm["ok"], sm)
        self.assertAlmostEqual(mp_obj.location.y, 5.0, places=4, msg="Unkeyed Y axis must remain 5.0!")
        self.assertIsNone(find_fcurve(mp_obj, "location", 1), "Unkeyed Y axis must not get synthetic zero F-Curve!")

        # 9. P0-01: Live read-only agent program execution via agent_catalog_readonly in Blender
        scn_h = "scn:" + "a" * 32 + ":0"
        win = SimpleNamespace(scene=sc, view_layer=bpy.context.view_layer)
        ro_out = agent_catalog_readonly.execute_read_only_program(win, {
            "mode": "COMMIT",
            "operations": [
                {"kind": "camera_studio_ops", "target": scn_h, "parameters": {"operation": "INSPECT", "camera_object": cam.name}},
                {"kind": "material_manager_ops", "target": scn_h, "parameters": {"operation": "LIST"}},
                {"kind": "print_prep_ops", "target": scn_h, "parameters": {"operation": "FASTENER_SPEC", "size": "M6"}},
                {"kind": "dcc_parity_tools", "target": scn_h, "parameters": {"operation": "CUTTER_LIST", "target_object": hs_host.name}},
            ],
        })
        self.assertTrue(ro_out["success"] and ro_out["read_only"] and not ro_out["scene_changed"])
        self.assertEqual(len(ro_out["operation_results"]), 4)

    def test_09_live_ui_card_actions_all_host_cards(self):
        """Exercise real host UI card apply() handlers directly in Blender (verifies P0-05 & P2 card fixes)."""
        from angelo_agent import (
            arch_cad_ui, char_studio_ui, light_mixer_ui, mograph_fields_ui,
            pbr_paint_ui, pro_scene_ui, takes_ui,
        )
        sc = bpy.context.scene
        vl = bpy.context.view_layer

        # 1. Character Studio Avatar buttons with Body + Garment (P0-05)
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12, radius=0.95)
        body = bpy.context.active_object; body.name = "UIBody"
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12, radius=0.96)
        garm = bpy.context.active_object; garm.name = "UIGarment"
        vl.objects.active = body
        cs_src = char_studio_ui._CardLive()
        for act_name in ("avatar_analyze", "avatar_mask", "avatar_restore", "avatar_export_copy"):
            res = cs_src.apply(act_name, None, {"platform": "VRCHAT_PC"})
            self.assertTrue(res[0], f"char_studio_ui {act_name} failed: {res}")

        # 2. Arch/CAD Packaging: pack_create activates box -> immediate pack_fold_static succeeds!
        ac_src = arch_cad_ui._ArchCadSource()
        r_cr = ac_src.apply("pack_create", {"template": "FEFCO_0201_RSC", "fold": 0.0})
        self.assertTrue(r_cr[0], f"arch_cad_ui pack_create failed: {r_cr}")
        r_fd = ac_src.apply("pack_fold_static", {"fold": 0.75})
        self.assertTrue(r_fd[0], f"arch_cad_ui pack_fold_static failed right after pack_create: {r_fd}")

        # 3. Pro Scene Node Preview live toggle ON then OFF (with active mesh Cube carrying Material)
        vl.objects.active = bpy.data.objects["Cube"]
        ps_src = pro_scene_ui._ProSceneSource()
        r_on = ps_src.apply("hs_node_preview", "GEAR", params={"enabled": True, "material_name": "Material", "force_preview": True})
        self.assertTrue(r_on[0], f"pro_scene_ui node_preview ON failed: {r_on}")
        r_off = ps_src.apply("hs_node_preview", "GEAR", params={"enabled": False})
        self.assertTrue(r_off[0], f"pro_scene_ui node_preview OFF failed: {r_off}")

        # 4. MoGraph Audio Analyze with NO selected mesh (must succeed, not refuse!)
        bpy.ops.object.select_all(action="DESELECT")
        vl.objects.active = None
        mg_src = mograph_fields_ui._MoGraphFieldsSource()
        with tempfile.TemporaryDirectory() as td:
            wav_fp = Path(td) / "ui.wav"
            with wave.open(str(wav_fp), "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(22050)
                wf.writeframes(np.zeros(4410, dtype="<i2").tobytes())
            r_an = mg_src.apply("audio_analyze", "GRID", params={"audio_path": str(wav_fp), "bands": 8})
            self.assertTrue(r_an[0], f"mograph_fields_ui audio_analyze without selection failed: {r_an}")

        # 5. Light Mixer Camera Exposure & Lazy Follow target passing
        bpy.ops.object.select_all(action="DESELECT")
        body.select_set(True)
        vl.objects.active = bpy.data.objects["Camera"]
        lm_src = light_mixer_ui._LightMixerSource()
        r_exp = lm_src.apply("cam_set_exposure", None, {"cam_fstop": 4.0, "cam_shutter": 0.01, "cam_iso": 100.0, "cam_kelvin": 5600.0})
        self.assertTrue(r_exp[0], f"light_mixer_ui cam_set_exposure failed: {r_exp}")
        r_rig = lm_src.apply("cam_rig_add", None, {"cam_rig_type": "LAZY_FOLLOW"})
        self.assertTrue(r_rig[0], f"light_mixer_ui LAZY_FOLLOW failed: {r_rig}")

        # 6. Materials two-step Find .001 Duplicates -> Consolidate
        m_x = bpy.data.materials.new("UIMat"); m_y = bpy.data.materials.new("UIMat.001")
        body.data.materials.clear(); body.data.materials.append(m_y)
        pb_src = pbr_paint_ui._PbrPaintSource()
        r_find = pb_src.apply("mat_find_dups", None, params={"only_numbered_suffix": True})
        self.assertTrue(r_find[0], f"pbr_paint_ui mat_find_dups failed: {r_find}")
        r_cons = pb_src.apply("mat_consolidate", None, params={"only_numbered_suffix": True})
        self.assertTrue(r_cons[0], f"pbr_paint_ui mat_consolidate failed: {r_cons}")

        # 7. Takes Render Queue status snapshot
        tk_src = takes_ui._TakesSource()
        snap = tk_src.snapshot()
        self.assertTrue(hasattr(snap, "queue_jobs"))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestBlenderV400Wave2LiveE2E)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if res.wasSuccessful() else 1)
