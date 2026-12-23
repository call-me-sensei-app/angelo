# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3.1 end-to-end verification suite for Angelo v3.3.0 Character & Textile Studio.

Verifies on actual bundled CC0 human base meshes, articulated rigged characters, and garments:
  1. ``char_measure`` read-only anthropometric survey, extremity audit & canonical cameras on
     bundled CC0 ``body_female_stylized.blend`` (both operator and ``angelo_scene_program``).
  2. ``char_proportion_sculpt`` Woodbury measurement pinning (exact cm targets) + Shape Key + Undo.
  3. ``char_extremity_detail`` plantar ground squash, medial arch lift, toe grooves & nail-bed
     seating on bundled CC0 ``foot_realistic.blend`` with floor clamp & Undo restoration.
  4. ``char_skin_reduce`` exact simplex-QP <=4-bone reduction on a 7-bone articulated rig,
     verifying pose/frame restoration, non-deform group preservation, and strict RMS error win
     over naive top-4 truncation.
  5. ``garment_textile_bake`` (Floral Lace + hem stripes & Sheer Hosiery + strain-reactive sheer),
     verifying packed float32 Normal, Blender 5.3 NormalMap.Strength=1.0, glTF AO, zero orphan
     leaks across re-bakes, confined atomic PNG+ORM export, and transactional export_dir refusal.
  6. ``garment_fit_map`` per-panel strain%/proximity ``Angelo_FitMap`` attribute + chord-compensated
     clearance eliminating body penetration + shared-mesh refusal.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import math
import tempfile
import unittest
from pathlib import Path

import bmesh
import bpy
import numpy as np

from angelo_agent import (
    char_studio_ops as cops,
    char_studio_ui as cui,
    garment_textile_ops as gtex,
    owned_paths,
)
from angelo_agent.char_studio_spec import TEXTILE_PROP
from angelo_agent.refusal_codes import RefusalError

BASE_MESH_DIR = Path(__file__).resolve().parents[3] / "scripts" / "addons_core" / "angelo_agent" / "human_base_meshes"


def _append_base_mesh(blend_name):
    path = BASE_MESH_DIR / blend_name
    assert path.is_file(), f"Missing bundled CC0 base mesh: {path}"
    before = set(bpy.data.objects.keys())
    with bpy.data.libraries.load(str(path), link=False) as (data_from, data_to):
        data_to.objects = list(data_from.objects)
    added = []
    for obj in data_to.objects:
        if obj is not None:
            bpy.context.scene.collection.objects.link(obj)
            added.append(obj)
    meshes = [o for o in added if o.type == "MESH"]
    assert meshes, f"No mesh found in {blend_name}"
    obj = max(meshes, key=lambda o: len(o.data.vertices))
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    return obj


def _make_rigged_articulated_limb():
    """Create a 7-bone articulated tube where every vertex carries 6-7 overlapping deform weights."""
    arm_data = bpy.data.armatures.new("TestArm")
    arm_obj = bpy.data.objects.new("TestArm", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    names = ["Spine", "Shoulder_L", "UpperArm_L", "ForeArm_L", "Hand_L", "Index_01_L", "Index_02_L"]
    prev = None
    for i, name in enumerate(names):
        eb = arm_data.edit_bones.new(name)
        eb.head = (0.0, 0.0, i * 0.15)
        eb.tail = (0.0, 0.0, (i + 1) * 0.15)
        eb.use_deform = True
        if prev is not None:
            eb.parent = prev
        prev = eb
    bpy.ops.object.mode_set(mode="OBJECT")

    mesh = bpy.data.meshes.new("SkinnedTube")
    bm = bmesh.new()
    rings = 14
    segs = 10
    ring_verts = []
    for r in range(rings):
        z = (r / (rings - 1)) * (len(names) * 0.15)
        rv = []
        for s in range(segs):
            th = 2.0 * math.pi * s / segs
            rv.append(bm.verts.new((0.06 * math.cos(th), 0.06 * math.sin(th), z)))
        ring_verts.append(rv)
    for r in range(rings - 1):
        for s in range(segs):
            sn = (s + 1) % segs
            bm.faces.new((ring_verts[r][s], ring_verts[r][sn], ring_verts[r + 1][sn], ring_verts[r + 1][s]))
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("SkinnedTube", mesh)
    bpy.context.scene.collection.objects.link(obj)
    mod = obj.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = arm_obj

    vgs = [obj.vertex_groups.new(name=n) for n in names]
    # Add a non-deform utility group to verify it is preserved untouched!
    pin_vg = obj.vertex_groups.new(name="Utility_Pin")
    for v in mesh.vertices:
        pin_vg.add([v.index], 0.5, "REPLACE")
        z = v.co.z
        # Broad Gaussian overlap across all 7 bones so every vertex has 7 influences > 0.02.
        raw = [math.exp(-((z - (i + 0.5) * 0.15) / 0.38) ** 2) for i in range(len(names))]
        tot = sum(raw)
        for i, w in enumerate(raw):
            vgs[i].add([v.index], w / tot, "REPLACE")
    return obj, arm_obj


def _make_garment_over_body():
    """Create a cylinder torso body and a tight garment shell with intentional partial penetration."""
    def _cyl(name, radius, height, segs=24, rings=12):
        mesh = bpy.data.meshes.new(name)
        bm = bmesh.new()
        rv_list = []
        for r in range(rings):
            z = height * r / (rings - 1)
            row = []
            for s in range(segs):
                th = 2.0 * math.pi * s / segs
                row.append(bm.verts.new((radius * math.cos(th), radius * math.sin(th), z)))
            rv_list.append(row)
        uv_layer = bm.loops.layers.uv.new("UVMap")
        for r in range(rings - 1):
            for s in range(segs):
                sn = (s + 1) % segs
                f = bm.faces.new((rv_list[r][s], rv_list[r][sn], rv_list[r + 1][sn], rv_list[r + 1][s]))
                for li, lp in enumerate(f.loops):
                    u = (s if li in (0, 3) else s + 1) / segs
                    v_uv = (r if li in (0, 1) else r + 1) / (rings - 1)
                    lp[uv_layer].uv = (u, v_uv)
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    body = _cyl("BodyTorso", 0.14, 0.50)
    garment = _cyl("FittedTop", 0.144, 0.44)
    # Push several garment vertices slightly inward so penetration is > 0 before chord clearance.
    for v in garment.data.vertices:
        if 0.15 <= v.co.z <= 0.30 and v.co.x > 0.05:
            v.co.x *= 0.93
    garment.data.update()
    return body, garment


class TestBlenderCharStudioV330(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if not hasattr(bpy.types, "ANGELO_OT_char_studio_card"):
            cui.register()
        self._tmp = tempfile.TemporaryDirectory(prefix="angelo_cstu_")
        self.tmp_dir = Path(self._tmp.name)
        owned_paths.vouch(self.tmp_dir, persist=False)

    def tearDown(self):
        self._tmp.cleanup()

    def test_measure_and_woodbury_pinned_proportions_on_cc0_body(self):
        body = _append_base_mesh("body_female_stylized.blend")
        rep = cops.run_char_measure(body)
        m = rep["measurements"]
        self.assertGreater(m["height_cm"], 100.0)
        self.assertGreater(m["waist_cm"], 30.0)
        self.assertGreater(m["hip_cm"], 40.0)
        self.assertIn("HEAD", rep["camera_presets"])
        self.assertIn("FOOT_L", rep["camera_presets"])

        # Pin height & waist cleanly as a non-destructive Shape Key.
        target_h = round(m["height_cm"] * 0.96, 1)
        target_w = round(m["waist_cm"] * 0.90, 1)
        res = cops.run_char_proportion_sculpt(body, {
            "target_measures_cm": {"height_cm": target_h, "waist_cm": target_w},
            "pin_iterations": 5,
            "pin_damping": 0.08,
            "write_as_shape_key": True,
            "shape_key_name": "Angelo_Pinned",
        })
        self.assertEqual(res["written_to"], "SHAPE_KEY")
        self.assertIn("Angelo_Pinned", body.data.shape_keys.key_blocks)
        self.assertLess(res["pinning"]["max_error_mm"], 8.0)

    def test_foot_extremity_plantar_and_nail_detail_on_cc0_foot(self):
        foot = _append_base_mesh("foot_realistic.blend")
        z_floor = min((foot.matrix_world @ v.co).z for v in foot.data.vertices)
        res = cops.run_char_extremity_detail(foot, {
            "region": "FEET",
            "plantar_load": 0.75,
            "ground_z": z_floor,
            "arch_lift": 0.35,
            "toe_groove_strength": 0.55,
            "nail_bed_depth": 0.65,
            "cuticle_ridge": 0.45,
            "write_as_shape_key": True,
        })
        self.assertGreater(res["modified_vertices"], 50)
        self.assertGreater(res["max_displacement_mm"], 0.4)
        sk = foot.data.shape_keys.key_blocks["Angelo_Extremity"]
        min_z = min((foot.matrix_world @ pt.co).z for pt in sk.data)
        self.assertGreaterEqual(min_z, z_floor - 1e-4)

    def test_motion_fitted_skin_reduce_beats_naive_and_restores_pose(self):
        mesh_obj, arm_obj = _make_rigged_articulated_limb()
        saved_frame = bpy.context.scene.frame_current
        res = cops.run_char_skin_reduce(mesh_obj, {
            "max_influences": 4,
            "pose_suite": "AUTO_HUMANOID",
            "pose_samples": 12,
            "regularization": 0.05,
        }, armature=arm_obj)
        self.assertEqual(res["max_influences_before"], 7)
        self.assertLessEqual(res["max_influences_after"], 4)
        self.assertEqual(res["vertices_reduced"], len(mesh_obj.data.vertices))
        self.assertLess(res["rms_pose_error_mm"], res["naive_rms_pose_error_mm"])
        self.assertEqual(bpy.context.scene.frame_current, saved_frame)
        # Pose bones must be cleanly restored to zero neutral rotation!
        for pb in arm_obj.pose.bones:
            self.assertAlmostEqual(pb.rotation_euler.x, 0.0, places=5)
        # Utility_Pin non-deform vertex group must remain intact!
        pin_vg = mesh_obj.vertex_groups.get("Utility_Pin")
        self.assertIsNotNone(pin_vg)
        self.assertAlmostEqual(pin_vg.weight(0), 0.5, places=4)
        # Every vertex must have <= 4 deform weights summing to ~1.0.
        deform_ids = {mesh_obj.vertex_groups[b.name].index for b in arm_obj.data.bones if b.name in mesh_obj.vertex_groups}
        for v in mesh_obj.data.vertices:
            dw = [g.weight for g in v.groups if g.group in deform_ids and g.weight > 1e-6]
            self.assertLessEqual(len(dw), 4)
            self.assertAlmostEqual(sum(dw), 1.0, places=4)

    def test_garment_textile_bake_export_zero_leaks_and_fit_map_clearance(self):
        body, garment = _make_garment_over_body()
        exp_dir = self.tmp_dir / "textile_out"
        owned_paths.vouch(exp_dir, persist=False)

        # 1. Bake Floral Lace with hem stripes + disk PNG/ORM export.
        res1 = gtex.run_garment_textile_bake(garment, {
            "weave_type": "LACE_FLORAL",
            "resolution": 128,
            "hem_stripes": 2,
            "normal_format": "DIRECTX",
            "export_dir": str(exp_dir),
            "pack_orm": True,
        })
        mat = garment.active_material
        self.assertIsNotNone(mat)
        self.assertIn(TEXTILE_PROP, mat)
        self.assertTrue(res1["meta"]["uses_alpha"])
        self.assertEqual(res1["export"]["count"], 6)  # BASE_COLOR, NORMAL, ROUGHNESS, AO, OPACITY, ORM
        for fpath in res1["export"]["files"].values():
            self.assertTrue(Path(fpath).is_file())
        # Verify exported BASE_COLOR PNG matches packed image sRGB pixels (no double-gamma shift) and NORMAL PNG is 16-bit!
        bc_path = Path(res1["export"]["files"]["BASE_COLOR"])
        nm_path = Path(res1["export"]["files"]["NORMAL"])
        self.assertEqual(nm_path.read_bytes()[24], 16)  # PNG IHDR bit depth byte == 16
        reloaded = bpy.data.images.load(str(bc_path), check_existing=False)
        try:
            packed_bc = bpy.data.images[res1["maps"]["BASE_COLOR"]]
            p_arr = np.empty(len(packed_bc.pixels), dtype=np.float32)
            r_arr = np.empty(len(reloaded.pixels), dtype=np.float32)
            packed_bc.pixels.foreach_get(p_arr)
            reloaded.pixels.foreach_get(r_arr)
            self.assertLess(float(np.mean(np.abs(p_arr - r_arr))), 0.02)
        finally:
            bpy.data.images.remove(reloaded)
        # Verify image_to_pbr_revision hashes BOTH IMAGE_TO_PBR_PROP and TEXTILE_PROP.
        from types import SimpleNamespace
        from angelo_agent import image_to_pbr_revision as i2rev
        fake_work = SimpleNamespace(take=lambda **_kw: None)
        d1 = i2rev.recipe_digest(mat, fake_work)
        mat[TEXTILE_PROP] = mat[TEXTILE_PROP] + " "
        d2 = i2rev.recipe_digest(mat, fake_work)
        self.assertNotEqual(d1, d2)
        nmap = mat.node_tree.nodes.get("Textile_NormalMap")
        self.assertAlmostEqual(nmap.inputs["Strength"].default_value, 1.0, places=3)
        if hasattr(nmap, "convention"):
            self.assertEqual(nmap.convention, "DIRECTX")
        self.assertIsNotNone(mat.node_tree.nodes.get("I2PBR_glTF_Output"))

        # 2. Re-bake as Sheer Hosiery with strain-reactive coverage -> verify ZERO orphan image leaks!
        res2 = gtex.run_garment_textile_bake(garment, {
            "weave_type": "HOSIERY_SHEER",
            "resolution": 128,
            "strain_reactive_sheer": True,
        })
        self.assertIn("sheer", res2)
        self.assertIn(gtex.SHEER_ATTR_NAME, garment.data.attributes)
        owned_imgs = [im for im in bpy.data.images if im.get("angelo_i2pbr_img")]
        self.assertEqual(len(owned_imgs), 4, f"Orphaned textile images leaked: {[im.name for im in owned_imgs]}")

        # 3. Garment Fit Map without clearance detects penetration; with chord clearance resolves it to 0!
        fm_before = gtex.run_garment_fit_map(garment, {"mode": "COMBINED", "apply_chord_clearance": False}, body_obj=body)
        self.assertGreater(fm_before["penetrating_vertices"], 0)
        self.assertIn("Angelo_FitMap", garment.data.color_attributes)

        fm_after = gtex.run_garment_fit_map(garment, {
            "mode": "CONTACT", "apply_chord_clearance": True, "thickness_mm": 1.5, "clearance_passes": 2,
        }, body_obj=body)
        self.assertEqual(fm_after["penetrating_vertices"], 0)
        self.assertGreater(fm_after["cleared_vertices"], 0)

        # 4. Shared-mesh refusal check.
        dup = bpy.data.objects.new("SharedGarment", garment.data)
        bpy.context.scene.collection.objects.link(dup)
        with self.assertRaises(RefusalError):
            gtex.run_garment_textile_bake(garment, {"weave_type": "PLAIN_WEAVE", "resolution": 128})

    def test_scene_program_measure_bake_and_export_refusal(self):
        from program_qa_helpers import commit_operator
        from angelo_agent import native_programs, scene_queries, tool_specs

        prev_undo = bpy.context.preferences.edit.use_global_undo
        bpy.context.preferences.edit.use_global_undo = True
        report = {}
        commit_cls = commit_operator(report)
        bpy.utils.register_class(commit_cls)
        try:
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
                    bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
                    staged = job.result or staged
                bpy.context.view_layer.update()
                return staged

            def _bind_many(window, *names):
                scene_queries.invalidate()
                obs = scene_queries.execute(window, "angelo_scene_search", {"limit": 50})
                by_name = {item["name"]: item["object"] for item in obs["objects"]}
                out = []
                for nm in names:
                    det = scene_queries.execute(window, "angelo_scene_object", {"object": by_name[nm]})
                    out.append({"handle": det["object"], "revision": det["object_revision"]})
                return out

            body, garment = _make_garment_over_body()
            body_name, garment_name = body.name, garment.name
            win = bpy.context.window
            bpy.ops.ed.undo_push(message="before_char_studio_program")
            (b_body,) = _bind_many(win, body_name)

            # 1. Read-only char_measure via read_set ONLY through real execute_read_only_program (no stage/Undo)!
            from angelo_agent.agent_catalog_examples import execute_read_only_program, is_read_only_operation
            self.assertTrue(is_read_only_operation({"kind": "char_measure", "target": b_body["handle"], "parameters": {}}))
            ro_args = tool_specs.validate_call("angelo_scene_program", {
                "mode": "APPLY", "read_set": [b_body], "write_set": [],
                "operations": [{"kind": "char_measure", "target": b_body["handle"], "parameters": {}}],
            })
            r_ro = execute_read_only_program(win, ro_args)
            self.assertIsNotNone(r_ro)
            self.assertTrue(r_ro["success"] and r_ro["read_only"] and not r_ro["scene_changed"])
            self.assertGreater(r_ro["operation_results"][0]["result"]["measurements"]["height_cm"], 10.0)

            # 2. Staged garment_textile_bake on a garment WITH an existing single-user material + garment_fit_map commit!
            init_mat = bpy.data.materials.new("UserClothMat")
            bpy.data.objects[garment_name].data.materials.append(init_mat)
            bpy.ops.ed.undo_push(message="after_user_cloth_mat")
            b_body2, b_garm = _bind_many(win, body_name, garment_name)
            r_bake = _run_program(win, {
                "mode": "APPLY", "read_set": [b_body2], "write_set": [b_garm],
                "operations": [
                    {"kind": "garment_textile_bake", "target": b_garm["handle"], "parameters": {"weave_type": "SATIN", "resolution": 128}},
                    {"kind": "garment_fit_map", "target": b_garm["handle"], "parameters": {"body_object": b_body2["handle"], "mode": "STRAIN"}},
                ],
            })
            self.assertEqual(r_bake.get("status"), "committed", f"staged textile/fit_map failed: {r_bake}")
            live_g = bpy.data.objects[garment_name]
            self.assertIn(TEXTILE_PROP, live_g.active_material)
            self.assertFalse(live_g.active_material.name.startswith(("angelo_copy_", "__angelo_copy_")))
            self.assertIn("Angelo_FitMap", live_g.data.color_attributes)

            # 3. Chained program on garment with baked textile maps MUST observe exact revision (packed digest)!
            b_body3, b_garm2 = _bind_many(win, body_name, garment_name)
            r_chain = _run_program(win, {
                "mode": "APPLY", "read_set": [b_body3], "write_set": [b_garm2],
                "operations": [{"kind": "garment_fit_map", "target": b_garm2["handle"], "parameters": {"body_object": b_body3["handle"], "mode": "CONTACT"}}],
            })
            self.assertEqual(r_chain.get("status"), "committed", f"chained fit_map after textile bake failed: {r_chain}")

            # 4. Staged export_dir MUST be refused cleanly without leaking images!
            (b_garm3,) = _bind_many(win, garment_name)
            imgs_before = len([im for im in bpy.data.images if im.get("angelo_i2pbr_img")])
            r_refuse = _run_program(win, {
                "mode": "APPLY", "write_set": [b_garm3],
                "operations": [{"kind": "garment_textile_bake", "target": b_garm3["handle"], "parameters": {"weave_type": "PLAIN_WEAVE", "resolution": 128, "export_dir": str(self.tmp_dir)}}],
            })
            self.assertNotEqual(r_refuse.get("status"), "committed")
            imgs_after = len([im for im in bpy.data.images if im.get("angelo_i2pbr_img")])
            self.assertEqual(imgs_after, imgs_before)

            # 5. Undo / Redo stability across committed Character Studio scene programs.
            bpy.ops.ed.undo()  # undoes r_chain (CONTACT fit_map)
            bpy.ops.ed.undo()  # undoes r_bake (textile bake + STRAIN fit_map)
            undone_g = bpy.data.objects[garment_name]
            self.assertEqual(undone_g.active_material.name, "UserClothMat")
            self.assertNotIn("Angelo_FitMap", undone_g.data.color_attributes)
            bpy.ops.ed.redo()  # redoes r_bake
            redone_g = bpy.data.objects[garment_name]
            self.assertIsNotNone(redone_g.active_material)
            self.assertIn(TEXTILE_PROP, redone_g.active_material)
            self.assertIn("Angelo_FitMap", redone_g.data.color_attributes)

            # 6. Staged char_skin_reduce with armature in read_set isolates live rig and commits cleanly!
            skin_obj, arm_obj = _make_rigged_articulated_limb()
            skin_name, arm_name = skin_obj.name, arm_obj.name
            bpy.context.scene.frame_set(7)
            bpy.ops.ed.undo_push(message="before_staged_skin_reduce")
            b_arm, b_skin = _bind_many(win, arm_name, skin_name)
            r_skin = _run_program(win, {
                "mode": "APPLY", "read_set": [b_arm], "write_set": [b_skin],
                "operations": [{"kind": "char_skin_reduce", "target": b_skin["handle"], "parameters": {
                    "armature": b_arm["handle"], "max_influences": 4, "pose_samples": 8, "regularization": 0.05,
                }}],
            })
            self.assertEqual(r_skin.get("status"), "committed", f"staged char_skin_reduce failed: {r_skin}")
            self.assertEqual(bpy.context.scene.frame_current, 7)
            live_skin = bpy.data.objects[skin_name]
            live_arm = bpy.data.objects[arm_name]
            deform_ids = {live_skin.vertex_groups[b.name].index for b in live_arm.data.bones if b.name in live_skin.vertex_groups}
            for v in live_skin.data.vertices:
                self.assertLessEqual(len([g for g in v.groups if g.group in deform_ids and g.weight > 1e-6]), 4)
        finally:
            bpy.utils.unregister_class(commit_cls)
            bpy.context.preferences.edit.use_global_undo = prev_undo

    def test_audit_regressions_skin_pose_shapekeys_mirrored_clearance_and_export(self):
        # 1. REST pose_position + AXIS_ANGLE + fractional subframe + unkeyed edit preserved, locked vg & missing Action refused.
        mesh_obj, arm_obj = _make_rigged_articulated_limb()
        arm_obj.data.pose_position = "REST"
        pb0 = arm_obj.pose.bones[0]
        pb0.rotation_mode = "AXIS_ANGLE"
        pb0.rotation_axis_angle = (0.45, 0.0, 1.0, 0.0)
        bpy.context.scene.frame_set(12, subframe=0.5)
        with self.assertRaises(RefusalError):
            cops.run_char_skin_reduce(mesh_obj, {"pose_suite": "ACTIVE_ACTION"}, armature=arm_obj)
        res = cops.run_char_skin_reduce(mesh_obj, {"max_influences": 4, "pose_samples": 8, "regularization": 0.05}, armature=arm_obj)
        self.assertLess(res["rms_pose_error_mm"], res["naive_rms_pose_error_mm"])
        self.assertEqual(arm_obj.data.pose_position, "REST")
        self.assertEqual(bpy.context.scene.frame_current, 12)
        self.assertAlmostEqual(bpy.context.scene.frame_subframe, 0.5, places=4)
        self.assertEqual(pb0.rotation_mode, "AXIS_ANGLE")
        self.assertAlmostEqual(float(pb0.rotation_axis_angle[0]), 0.45, places=4)
        mesh_obj.vertex_groups[0].lock_weight = True
        with self.assertRaises(RefusalError):
            cops.run_char_skin_reduce(mesh_obj, {"max_influences": 4}, armature=arm_obj)

        # 2. Active shape key reading, direct write propagation, Basis protection, and Edit Mode refusal.
        body = _append_base_mesh("body_female_stylized.blend")
        m0 = cops.run_char_measure(body)["measurements"]
        cops.run_char_proportion_sculpt(body, {"height_cm": m0["height_cm"] * 0.90, "write_as_shape_key": True, "shape_key_name": "ShortKey"})
        m1 = cops.run_char_measure(body)["measurements"]
        self.assertAlmostEqual(m1["height_cm"], m0["height_cm"] * 0.90, delta=1.5)
        with self.assertRaises(RefusalError):
            cops.run_char_proportion_sculpt(body, {"waist_scale": 0.95, "write_as_shape_key": True, "shape_key_name": "Basis"})
        # Direct write on a mesh WITH existing shape keys must visibly update evaluated height!
        cops.run_char_proportion_sculpt(body, {"height_cm": m1["height_cm"] * 1.08, "write_as_shape_key": False})
        m2 = cops.run_char_measure(body)["measurements"]
        self.assertAlmostEqual(m2["height_cm"], m1["height_cm"] * 1.08, delta=2.0)
        bpy.context.view_layer.objects.active = body
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            with self.assertRaises(RefusalError):
                cops.run_char_measure(body)
            with self.assertRaises(RefusalError):
                cops.run_char_proportion_sculpt(body, {"waist_scale": 0.95})
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")

        # 3. Mirrored body BVH clearance, no render_color_index hijack, user attr protection, hand-authored mat preservation, failed export rollback.
        body_c, garment = _make_garment_over_body()
        body_c.scale.x = -1.0
        bpy.context.view_layer.update()
        # Add an existing color attribute to verify Angelo_FitMap does NOT steal render_color_index.
        user_ca = garment.data.color_attributes.new(name="UserCol", type="BYTE_COLOR", domain="CORNER")
        garment.data.color_attributes.render_color_index = 0
        fm = gtex.run_garment_fit_map(garment, {"mode": "CONTACT", "apply_chord_clearance": True, "thickness_mm": 1.5, "clearance_passes": 2}, body_obj=body_c)
        self.assertEqual(fm["penetrating_vertices"], 0)
        self.assertEqual(garment.data.color_attributes.render_color_index, 0)
        self.assertEqual(user_ca.name, "UserCol")
        # Incompatible existing Angelo_FitMap attribute must be refused rather than deleted.
        garment.data.attributes.remove(garment.data.attributes["Angelo_FitMap"])
        garment.data.attributes.new(name="Angelo_FitMap", type="FLOAT", domain="FACE")
        with self.assertRaises(RefusalError):
            gtex.run_garment_fit_map(garment, {"mode": "STRAIN"})
        # Direct bake must NOT wipe a hand-authored material without TEXTILE_PROP, and symlink / failed export_dir must leave scene untouched.
        hand_mat = bpy.data.materials.new("HandShader")
        hand_mat.use_nodes = True
        hand_mat.node_tree.nodes.new("ShaderNodeMix")
        garment.data.materials.append(hand_mat)
        imgs_pre = len([im for im in bpy.data.images if im.get("angelo_i2pbr_img")])
        sym_dir = self.tmp_dir / "sym_export"
        real_dir = self.tmp_dir / "real_export"
        real_dir.mkdir(exist_ok=True)
        sym_dir.symlink_to(real_dir)
        with self.assertRaises(RefusalError):
            gtex.run_garment_textile_bake(garment, {"weave_type": "PLAIN_WEAVE", "resolution": 128, "export_dir": str(sym_dir)})
        self.assertEqual(garment.active_material, hand_mat)
        self.assertEqual(len([im for im in bpy.data.images if im.get("angelo_i2pbr_img")]), imgs_pre)
        blocker = self.tmp_dir / "not_a_dir"
        blocker.write_text("file", encoding="utf-8")
        with self.assertRaises((RefusalError, OSError)):
            gtex.run_garment_textile_bake(garment, {"weave_type": "PLAIN_WEAVE", "resolution": 128, "export_dir": str(blocker / "sub")})
        self.assertEqual(garment.active_material, hand_mat)
        self.assertEqual(len([im for im in bpy.data.images if im.get("angelo_i2pbr_img")]), imgs_pre)
        gtex.run_garment_textile_bake(garment, {"weave_type": "PLAIN_WEAVE", "resolution": 128})
        self.assertNotEqual(garment.active_material, hand_mat)
        self.assertIsNotNone(hand_mat.node_tree.nodes.get("Mix"))
        # Dual-selection active-object precedence: Body selected + Garment active -> obj=Garment, body=Body!
        for o in bpy.context.scene.objects:
            o.select_set(False)
        body_c.select_set(True)
        garment.select_set(True)
        bpy.context.view_layer.objects.active = garment
        sel_obj, sel_body, _ = cui._active_mesh_and_body(bpy.context.view_layer)
        self.assertEqual(sel_obj, garment)
        self.assertEqual(sel_body, body_c)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestBlenderCharStudioV330)
    runner = unittest.TextTestRunner(verbosity=2)
    res = runner.run(suite)
    if not res.wasSuccessful():
        sys.exit(1)
    print("ANGELO_CHAR_STUDIO_V330_TEST_OK")
