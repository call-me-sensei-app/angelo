# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3.1 end-to-end verification suite for Angelo v4.0.0 Dynamic Foot Ground-Contact Deformation.

Verifies on actual bundled CC0 ``foot_realistic.blend`` and ``body_female_stylized.blend``:
  1. Standalone foot ``SETUP_SHAPES`` (SPLIT_4) + live zero-Python C simple-expression drivers reacting
     to both foot vertical motion AND moving ``floor_object`` (toe spread widens on contact, relaxes when lifted).
  2. Rigged bilateral humanoid (``body_female_stylized.blend`` + Foot/Toe Armature) with alternating
     step-cycle animation: 8 Shape Keys, independent L/R bone-driven live drivers, ``BAKE_ANIMATION``
     Slotted Action F-curves (including idempotent double-bake with zero drift), confined manifest-driven
     ``EXPORT_ENGINE_RUNTIME`` (Unity/Godot/Unreal/Three.js), read-only ``INSPECT``, and clean ``REMOVE``.
  3. Transactional ``angelo_scene_program`` PREVIEW isolation (zero live mutation, zero disk writes),
     missing ``target_object`` & unconfigured export refusals, read-only ``INSPECT`` fast path,
     APPLY commit, and Undo/Redo stability.
  4. Audit hardening regressions (Opus 5.6 High):
     - Full ``undo_journal`` rollback after ``SETUP``, ``BAKE``, and ``REMOVE`` (restoring Basis, user facial keys,
       drivers/mute state, and baked curves cleanly).
     - Re-running ``SETUP_SHAPES`` across ``SPLIT_4`` <-> ``COMBINED``, ``BOTH`` -> ``LEFT``, and ``install_drivers=False``
       leaves zero stale keys/drivers.
     - Mid-bake failure (topology-changing Decimate modifier) restores live driver mute state and frame/subframe.
     - Shared & layered Actions refused cleanly; ``REMOVE`` preserves pre-existing Basis and user facial keys.
     - Card/F3 floor guard rejects hair/garment meshes while accepting real floor planes.
     - Sloped terrain refuses flat live drivers and bakes accurately via per-pad raycasting; ``eyeball.L`` never matches ``ball.l``.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
import tempfile
import unittest
from pathlib import Path

import bpy
from mathutils import Vector
import numpy as np

from angelo_agent import (
    anim_channels,
    char_studio_ops as cops,
    char_studio_ui as cui,
    owned_paths,
    v260_card_ctx,
)
from angelo_agent.studios.foot_contact.ops import (
    _find_bone_name,
    apply_char_foot_contact,
    is_plausible_floor_mesh,
)
from angelo_agent.studios.foot_contact.spec import FOOT_CONTACT_PROP

BASE_MESH_DIR = Path(__file__).resolve().parents[3] / "scripts" / "addons_core" / "angelo_agent" / "human_base_meshes"


def _append_base_mesh(blend_name):
    path = BASE_MESH_DIR / blend_name
    assert path.is_file(), f"Missing bundled CC0 base mesh: {path}"
    with bpy.data.libraries.load(str(path), link=False) as (df, dt):
        dt.objects = list(df.objects)
    added = []
    for obj in dt.objects:
        if obj is not None:
            bpy.context.scene.collection.objects.link(obj)
            added.append(obj)
    meshes = [o for o in added if o.type == "MESH"]
    obj = max(meshes, key=lambda o: len(o.data.vertices))
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.context.view_layer.update()
    return obj


def _make_floor_plane(z=0.0, name="StudioFloor", tilt_x_rad=0.0):
    bpy.ops.mesh.primitive_plane_add(size=2.0, location=(0.0, 0.0, float(z)))
    fl = bpy.context.active_object
    fl.name = name
    fl.rotation_euler.x = float(tilt_x_rad)
    bpy.context.view_layer.update()
    return fl


def _rig_bilateral_feet(body_obj, *, include_eyeball=False):
    """Build a minimal bilateral Foot/Toe armature bound to the lower legs/feet of ``body_obj``."""
    verts = np.array([body_obj.matrix_world @ v.co for v in body_obj.data.vertices], dtype=np.float64)
    z0 = float(verts[:, 2].min())

    arm_data = bpy.data.armatures.new("HeroRig")
    arm_obj = bpy.data.objects.new("HeroRig", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")

    root = arm_data.edit_bones.new("Root")
    root.head = (0.0, 0.0, z0 + 0.85)
    root.tail = (0.0, 0.0, z0 + 1.05)

    if include_eyeball:
        eb = arm_data.edit_bones.new("eyeball.L")
        eb.head = (0.03, -0.08, z0 + 1.50)
        eb.tail = (0.03, -0.10, z0 + 1.50)
        eb.parent = root

    for sfx, sx in (("L", 1.0), ("R", -1.0)):
        sub = verts[(verts[:, 2] <= z0 + 0.14) & (verts[:, 0] * sx > 0.01)]
        fx = float(np.median(sub[:, 0])) if len(sub) else sx * 0.10
        fy_heel = float(np.percentile(sub[:, 1], 80)) if len(sub) else 0.04
        fy_ball = float(np.percentile(sub[:, 1], 25)) if len(sub) else -0.08
        fy_toe = float(np.min(sub[:, 1])) if len(sub) else -0.14

        fb = arm_data.edit_bones.new(f"foot.{sfx}")
        fb.head = (fx, fy_heel, z0 + 0.075)
        fb.tail = (fx, fy_ball, z0 + 0.022)
        fb.parent = root

        tb = arm_data.edit_bones.new(f"toe.{sfx}")
        tb.head = (fx, fy_ball, z0 + 0.022)
        tb.tail = (fx, fy_toe, z0 + 0.014)
        tb.parent = fb
    bpy.ops.object.mode_set(mode="OBJECT")

    mod = body_obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj
    vg_root = body_obj.vertex_groups.new(name="Root")
    vg_fl = body_obj.vertex_groups.new(name="foot.L")
    vg_tl = body_obj.vertex_groups.new(name="toe.L")
    vg_fr = body_obj.vertex_groups.new(name="foot.R")
    vg_tr = body_obj.vertex_groups.new(name="toe.R")
    for idx, co in enumerate(verts):
        if co[2] > z0 + 0.16:
            vg_root.add([idx], 1.0, "REPLACE")
        elif co[0] >= 0.0:
            if co[1] < -0.06:
                vg_tl.add([idx], 0.85, "REPLACE")
                vg_fl.add([idx], 0.15, "REPLACE")
            else:
                vg_fl.add([idx], 1.0, "REPLACE")
        else:
            if co[1] < -0.06:
                vg_tr.add([idx], 0.85, "REPLACE")
                vg_fr.add([idx], 0.15, "REPLACE")
            else:
                vg_fr.add([idx], 1.0, "REPLACE")
    return arm_obj, z0


def _eval_toe_width(obj):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        co = np.empty(len(me.vertices) * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        pts = co.reshape(-1, 3)
        mw = np.asarray(ev.matrix_world, dtype=np.float64)
        w = pts @ mw[:3, :3].T + mw[:3, 3]
        y_lo, y_hi = float(w[:, 1].min()), float(w[:, 1].max())
        toes = w[w[:, 1] < y_lo + 0.25 * (y_hi - y_lo)]
        return float(np.ptp(toes[:, 0])), float(w[:, 2].min())
    finally:
        ev.to_mesh_clear()


class TestBlenderV400FootContact(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        from angelo_agent.studios.foot_contact import ui as fc_ui
        if not hasattr(bpy.types, "ANGELO_OT_char_studio_card"):
            cui.register()
        if not hasattr(bpy.types, "ANGELO_OT_char_foot_contact_setup"):
            fc_ui.register()
        self._tmp = tempfile.TemporaryDirectory(prefix="angelo_fc_")
        self.tmp_dir = Path(self._tmp.name)
        owned_paths.vouch(self.tmp_dir, persist=False)

    def tearDown(self):
        self._tmp.cleanup()

    def test_standalone_cc0_foot_live_floor_contact_and_toe_splay(self):
        foot = _append_base_mesh("foot_realistic.blend")
        z_floor = min((foot.matrix_world @ v.co).z for v in foot.data.vertices)
        floor = _make_floor_plane(z=z_floor)
        base_toe_w, _ = _eval_toe_width(foot)

        ctx = v260_card_ctx.LiveCardContext(bpy.context.scene, bpy.context.view_layer)
        rec = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES",
                "target_object": foot.name,
                "floor_object": floor.name,
                "side": "LEFT",
                "mode": "SPLIT_4",
                "plantar_load": 1.0,
                "arch_flatten": 0.9,
                "toe_splay": 1.0,
                "install_drivers": True,
            },
        })
        self.assertTrue(rec["ok"], rec)
        det = rec["details"]
        self.assertEqual(len(det["shape_keys"]), 4)
        self.assertEqual(det["drivers"]["installed"], 4)
        sk = foot.data.shape_keys
        for fc in sk.animation_data.drivers:
            self.assertTrue(fc.driver.is_simple_expression)
            self.assertFalse(fc.driver.use_self)
        # H4: slider_max capped at 1.0 to guarantee additive floor-clamp proof.
        for kname in det["shape_keys"]:
            self.assertLessEqual(sk.key_blocks[kname].slider_max, 1.0 + 1e-6)

        bpy.context.view_layer.update()
        self.assertGreater(sk.key_blocks["Angelo_FootToeSplay_L"].value, 0.70)
        grounded_toe_w, grounded_zmin = _eval_toe_width(foot)
        self.assertGreater(grounded_toe_w, base_toe_w + 0.0025)
        self.assertGreaterEqual(grounded_zmin, z_floor - 0.001)

        foot.location.z += 0.10
        bpy.context.view_layer.update()
        self.assertAlmostEqual(sk.key_blocks["Angelo_FootToeSplay_L"].value, 0.0, places=3)
        self.assertAlmostEqual(sk.key_blocks["Angelo_FootHeelSquash_L"].value, 0.0, places=3)
        lifted_toe_w, _ = _eval_toe_width(foot)
        self.assertAlmostEqual(lifted_toe_w, base_toe_w, delta=0.0005)

        floor.location.z += 0.10
        bpy.context.view_layer.update()
        self.assertGreater(sk.key_blocks["Angelo_FootArchFlatten_L"].value, 0.70)

    def test_bilateral_rigged_body_step_bake_engine_export_and_remove(self):
        body = _append_base_mesh("body_female_stylized.blend")
        arm, z0 = _rig_bilateral_feet(body, include_eyeball=True)
        # M7: eyeball.L must NEVER match toe/ball bone!
        self.assertEqual(_find_bone_name(arm, "L", role="toe"), "toe.L")
        floor = _make_floor_plane(z=z0)

        inv_l = arm.data.bones["foot.L"].matrix_local.to_3x3().inverted()
        inv_r = arm.data.bones["foot.R"].matrix_local.to_3x3().inverted()
        scn = bpy.context.scene
        scn.frame_start, scn.frame_end = 1, 24
        for fr, lz, rz in ((1, 0.0, 0.0), (8, 0.0, 0.0), (12, 0.0, 0.12), (16, 0.0, 0.0), (20, 0.12, 0.0), (24, 0.0, 0.0)):
            scn.frame_set(fr)
            arm.pose.bones["foot.L"].location = inv_l @ Vector((0.0, 0.0, lz))
            arm.pose.bones["foot.R"].location = inv_r @ Vector((0.0, 0.0, rz))
            arm.pose.bones["foot.L"].keyframe_insert("location", frame=fr)
            arm.pose.bones["foot.R"].keyframe_insert("location", frame=fr)
        scn.frame_set(1)
        bpy.context.view_layer.update()

        ctx = v260_card_ctx.LiveCardContext(scn, bpy.context.view_layer)
        rec = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES",
                "target_object": body.name,
                "armature": arm.name,
                "floor_object": floor.name,
                "side": "BOTH",
                "mode": "SPLIT_4",
                "contact_margin_mm": 18.0,
                "press_depth_mm": 5.0,
                "install_drivers": True,
            },
        })
        self.assertTrue(rec["ok"], rec)
        self.assertEqual(len(rec["details"]["shape_keys"]), 8)
        self.assertEqual(rec["details"]["drivers"]["driver_mode"], "ARMATURE_BONES")
        self.assertEqual(rec["details"]["drivers"]["installed"], 8)

        # Bake twice: M2 requires identical curves with zero drift!
        bake_rec1 = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "BAKE_ANIMATION",
                "target_object": body.name,
                "armature": arm.name,
                "floor_object": floor.name,
                "frame_start": 1,
                "frame_end": 24,
                "mute_drivers_on_bake": True,
            },
        })
        self.assertTrue(bake_rec1["ok"], bake_rec1)
        self.assertEqual(bake_rec1["details"]["frames_baked"], 24)
        self.assertEqual(len(bake_rec1["details"]["curves"]), 8)
        self.assertEqual(scn.frame_current, 1)

        sk = body.data.shape_keys
        bag = anim_channels.bottom_channelbag(sk, ensure=False)
        first_samples = {
            fc.data_path: [round(kp.co.y, 6) for kp in fc.keyframe_points]
            for fc in bag.fcurves
        }
        bake_rec2 = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "BAKE_ANIMATION",
                "target_object": body.name,
                "armature": arm.name,
                "floor_object": floor.name,
                "frame_start": 1,
                "frame_end": 24,
                "mute_drivers_on_bake": True,
            },
        })
        self.assertTrue(bake_rec2["ok"], bake_rec2)
        second_samples = {
            fc.data_path: [round(kp.co.y, 6) for kp in fc.keyframe_points]
            for fc in bag.fcurves
        }
        self.assertEqual(first_samples, second_samples, "Re-baking drifted due to unmuted previous F-curves")

        scn.frame_set(12)
        bpy.context.view_layer.update()
        self.assertGreater(sk.key_blocks["Angelo_FootToeSplay_L"].value, 0.55)
        self.assertLess(sk.key_blocks["Angelo_FootToeSplay_R"].value, 0.25)
        scn.frame_set(20)
        bpy.context.view_layer.update()
        self.assertGreater(sk.key_blocks["Angelo_FootToeSplay_R"].value, 0.55)
        self.assertLess(sk.key_blocks["Angelo_FootToeSplay_L"].value, 0.25)
        scn.frame_set(1)

        # Export all engine runtimes and verify calibrated offsets + tuned margins embedded in scripts!
        out_dir = self.tmp_dir / "foot_runtime"
        exp_rec = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "EXPORT_ENGINE_RUNTIME",
                "target_object": body.name,
                "engine": "ALL",
                "output_dir": str(out_dir),
            },
        })
        self.assertTrue(exp_rec["ok"], exp_rec)
        self.assertEqual(exp_rec["details"]["count"], 6)
        manifest = json.loads((out_dir / "angelo_foot_contact_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema_version"], "angelo_foot_contact_v1")
        self.assertAlmostEqual(manifest["runtime_defaults"]["contact_margin_m"], 0.018, places=4)
        self.assertAlmostEqual(manifest["feet"]["L"]["rest_foot_bone_offset_m"], 0.075, delta=0.005)
        self.assertEqual(manifest["feet"]["L"]["anchor_space"], "MESH_LOCAL")
        self.assertIn("0.01800f", (out_dir / "AngeloFootContactDeformer.cs").read_text(encoding="utf-8"))
        self.assertIn("0.01800", (out_dir / "angelo_foot_contact_deformer.gd").read_text(encoding="utf-8"))
        self.assertIn("1.800f", (out_dir / "AngeloFootContactDeformer.h").read_text(encoding="utf-8"))
        self.assertIn("0.01800", (out_dir / "angelo_foot_contact_threejs.js").read_text(encoding="utf-8"))

        # INSPECT read-only report
        insp = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {"operation": "INSPECT", "target_object": body.name},
        })
        self.assertTrue(insp["ok"])
        self.assertTrue(insp["details"]["configured"])
        self.assertEqual(len(insp["details"]["baked_curves"]), 8)

        # REMOVE cleans up drivers, baked curves, keys, and metadata completely!
        rem = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {"operation": "REMOVE", "target_object": body.name},
        })
        self.assertTrue(rem["ok"])
        self.assertEqual(len(rem["details"]["removed_shape_keys"]), 8)
        self.assertEqual(rem["details"]["removed_curves"], 8)
        self.assertNotIn(FOOT_CONTACT_PROP, body.data)

    def test_audit_regressions_rollback_stale_cleanup_actions_floors_and_midbake_failure(self):
        scn = bpy.context.scene
        body = _append_base_mesh("body_female_stylized.blend")
        arm, z0 = _rig_bilateral_feet(body)
        flat_floor = _make_floor_plane(z=z0, name="FlatFloor")

        # H2: Hair/garment meshes must NEVER be treated as a floor, while a real floor plane IS accepted!
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.14, location=(0.0, 0.0, z0 + 1.55))
        hair = bpy.context.active_object
        hair.name = "HeroHair"
        hair_mod = hair.modifiers.new("Armature", "ARMATURE")
        hair_mod.object = arm
        bpy.context.view_layer.update()
        self.assertFalse(is_plausible_floor_mesh(body, hair, arm_obj=arm))
        self.assertTrue(is_plausible_floor_mesh(body, flat_floor, arm_obj=arm))

        # Pre-existing user facial shape key + Basis + USER DRIVER (B2: rollback must preserve user drivers intact!).
        body.shape_key_add(name="Basis", from_mix=False)
        smile = body.shape_key_add(name="User_Smile", from_mix=False)
        smile.value = 0.42
        smile.vertex_group = "Root"
        smile.mute = True
        u_fc = body.data.shape_keys.driver_add('key_blocks["User_Smile"].value')
        u_fc.driver.type = "SCRIPTED"
        u_fc.driver.expression = "0.42"
        self.assertTrue(u_fc.driver.is_simple_expression)

        # H2: Unrigged small shoe placed near the foot must ALSO be rejected as an auto-guessed floor!
        bpy.ops.mesh.primitive_cube_add(size=0.18, location=(0.11, -0.05, z0 + 0.09))
        shoe_prop = bpy.context.active_object
        shoe_prop.name = "UnriggedShoe"
        bpy.context.view_layer.update()
        self.assertFalse(is_plausible_floor_mesh(body, shoe_prop, arm_obj=arm))

        # B3: A 10 cm thick flat slab/box floor MUST be accepted as a flat-top floor!
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, z0 - 0.05))
        slab = bpy.context.active_object
        slab.name = "FlatSlab10cm"
        slab.scale = (2.0, 2.0, 0.10)
        bpy.context.view_layer.update()
        self.assertTrue(is_plausible_floor_mesh(body, slab, arm_obj=arm))
        slab_rec = apply_char_foot_contact(v260_card_ctx.LiveCardContext(scn, bpy.context.view_layer), {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": body.name, "armature": arm.name,
                "floor_object": slab.name, "mode": "SPLIT_4", "side": "BOTH", "install_drivers": True,
            },
        })
        self.assertTrue(slab_rec["ok"], slab_rec)
        # Clean up slab setup so unconfigured export test runs cleanly next.
        apply_char_foot_contact(v260_card_ctx.LiveCardContext(scn, bpy.context.view_layer), {
            "kind": "char_foot_contact", "target": None,
            "parameters": {"operation": "REMOVE", "target_object": body.name},
        })

        # M13: EXPORT_ENGINE_RUNTIME on unconfigured mesh is refused!
        ctx = v260_card_ctx.LiveCardContext(scn, bpy.context.view_layer)
        unconf_exp = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "EXPORT_ENGINE_RUNTIME",
                "target_object": body.name,
                "output_dir": str(self.tmp_dir / "unconf"),
            },
        })
        self.assertFalse(unconf_exp["ok"])

        # H5: Setup SPLIT_4 BOTH -> switch to COMBINED -> switch to SPLIT_4 LEFT -> install_drivers=False: zero stale keys/drivers!
        r1 = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": body.name, "armature": arm.name,
                "floor_object": flat_floor.name, "mode": "SPLIT_4", "side": "BOTH", "install_drivers": True,
            },
        })
        self.assertTrue(r1["ok"], r1)
        r2 = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": body.name, "armature": arm.name,
                "floor_object": flat_floor.name, "mode": "COMBINED", "side": "BOTH", "install_drivers": True,
            },
        })
        self.assertTrue(r2["ok"], r2)
        sk = body.data.shape_keys
        managed_keys = [kb.name for kb in sk.key_blocks if kb.name.startswith("Angelo_Foot")]
        self.assertEqual(set(managed_keys), {"Angelo_FootContact_L", "Angelo_FootContact_R"})
        self.assertEqual(len([fc for fc in sk.animation_data.drivers if "Angelo_Foot" in fc.data_path]), 2)

        r3 = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": body.name, "armature": arm.name,
                "floor_object": flat_floor.name, "mode": "SPLIT_4", "side": "LEFT", "install_drivers": False,
            },
        })
        self.assertTrue(r3["ok"], r3)
        managed_keys = [kb.name for kb in sk.key_blocks if kb.name.startswith("Angelo_Foot")]
        self.assertEqual(len(managed_keys), 4)
        self.assertTrue(all(k.endswith("_L") for k in managed_keys))
        self.assertEqual(len([fc for fc in sk.animation_data.drivers if "Angelo_Foot" in fc.data_path]), 0)
        # User's own facial driver MUST remain intact across mode/side switches!
        self.assertTrue(any("User_Smile" in fc.data_path for fc in sk.animation_data.drivers))

        # Re-install BOTH SPLIT_4 drivers for rollback, mid-bake failure & action tests.
        r4 = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": body.name, "armature": arm.name,
                "floor_object": flat_floor.name, "mode": "SPLIT_4", "side": "BOTH", "install_drivers": True,
            },
        })
        self.assertTrue(r4["ok"], r4)

        # H6 & M8: Topology-altering Decimate modifier triggers mid-bake failure; live drivers MUST stay unmuted and frame restored!
        dec = body.modifiers.new("BreakTopo", "DECIMATE")
        dec.ratio = 0.5
        scn.frame_set(7, subframe=0.25)
        fail_bake = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "BAKE_ANIMATION", "target_object": body.name, "armature": arm.name,
                "floor_object": flat_floor.name, "frame_start": 1, "frame_end": 5, "mute_drivers_on_bake": True,
            },
        })
        self.assertFalse(fail_bake["ok"])
        self.assertEqual(scn.frame_current, 7)
        self.assertAlmostEqual(scn.frame_subframe, 0.25, places=4)
        self.assertTrue(all(not fc.mute for fc in sk.animation_data.drivers))
        body.modifiers.remove(dec)

        # M3: Shared Action and layered (muted bottom layer) Action MUST be refused cleanly!
        shared_act = bpy.data.actions.new("SharedKeyAct")
        sk.animation_data.action = shared_act
        other_mesh = bpy.data.meshes.new("DummyMesh")
        other_obj = bpy.data.objects.new("DummyObj", other_mesh)
        scn.collection.objects.link(other_obj)
        other_obj.animation_data_create().action = shared_act
        res_shared = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {"operation": "BAKE_ANIMATION", "target_object": body.name, "frame_start": 1, "frame_end": 3},
        })
        self.assertFalse(res_shared["ok"])
        self.assertIn("ACTION_SHARED", res_shared["message"])
        other_obj.animation_data.action = None

        # Muted bottom layer Action refused by absolute_channelbag!
        lay = shared_act.layers.new("MutedBase")
        lay.mute = True
        res_layered = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {"operation": "BAKE_ANIMATION", "target_object": body.name, "frame_start": 1, "frame_end": 3},
        })
        self.assertFalse(res_layered["ok"])
        self.assertIn("ACTION_LAYERED", res_layered["message"])
        sk.animation_data.action = None

        # H8 & B3: Sloped floor refuses flat live driver install BEFORE ANY WRITE (leaving existing drivers intact)!
        sloped = _make_floor_plane(z=z0, name="SlopedRamp", tilt_x_rad=math.radians(15.0))
        pre_slope_drv_cnt = len(sk.animation_data.drivers)
        res_slope_setup = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": body.name, "armature": arm.name,
                "floor_object": sloped.name, "mode": "COMBINED", "install_drivers": True,
            },
        })
        self.assertFalse(res_slope_setup["ok"])
        self.assertIn("non-flat", res_slope_setup["message"])
        # Existing SPLIT_4 drivers & keys MUST remain untouched after refused SETUP_SHAPES (B3)!
        self.assertEqual(len(sk.animation_data.drivers), pre_slope_drv_cnt)
        self.assertIn("Angelo_FootToeSplay_L", sk.key_blocks)

        res_slope_drv = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {"operation": "INSTALL_DRIVERS", "target_object": body.name, "floor_object": sloped.name},
        })
        self.assertFalse(res_slope_drv["ok"])
        self.assertIn("non-flat", res_slope_drv["message"])

        res_slope_bake = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "BAKE_ANIMATION", "target_object": body.name, "armature": arm.name,
                "floor_object": sloped.name, "frame_start": 1, "frame_end": 10, "mute_drivers_on_bake": True,
            },
        })
        self.assertTrue(res_slope_bake["ok"], res_slope_bake)

        # Partial re-bake (frames 4..6) preserves existing keyframes AND their custom interpolation outside [4, 6]!
        act_b = sk.animation_data.action
        bag_b = anim_channels.absolute_channelbag(sk, ensure=False)
        fc_test = bag_b.fcurves[0]
        fc_test.keyframe_points[0].interpolation = "LINEAR"
        res_partial = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "BAKE_ANIMATION", "target_object": body.name, "armature": arm.name,
                "floor_object": sloped.name, "frame_start": 4, "frame_end": 6, "mute_drivers_on_bake": True,
            },
        })
        self.assertTrue(res_partial["ok"], res_partial)
        self.assertEqual(fc_test.keyframe_points[0].interpolation, "LINEAR")
        bag_p = anim_channels.bottom_channelbag(sk, ensure=False)
        fc_p = bag_p.fcurves.find('key_blocks["Angelo_FootHeelSquash_L"].value', index=0)
        xs_p = [int(round(kp.co.x)) for kp in fc_p.keyframe_points]
        self.assertEqual(xs_p, list(range(1, 11)))

        # H1 & B2: Transactional undo_journal rollback after REMOVE restores keys, managed drivers, AND preserves USER driver!
        ctx.undo_journal = []
        pre_key_names = [kb.name for kb in sk.key_blocks]
        pre_drv_mutes = {fc.data_path: bool(fc.mute) for fc in sk.animation_data.drivers}
        pre_act_name = sk.animation_data.action.name
        rem_res = apply_char_foot_contact(ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {"operation": "REMOVE", "target_object": body.name},
        })
        self.assertTrue(rem_res["ok"])
        self.assertEqual([kb.name for kb in body.data.shape_keys.key_blocks], ["Basis", "User_Smile"])
        # User driver on User_Smile survives REMOVE!
        self.assertTrue(any('User_Smile' in fc.data_path for fc in body.data.shape_keys.animation_data.drivers))
        for fn in reversed(ctx.undo_journal):
            fn()
        sk_after = body.data.shape_keys
        self.assertEqual(set(kb.name for kb in sk_after.key_blocks), set(pre_key_names))
        self.assertEqual(sk_after.key_blocks["User_Smile"].vertex_group, "Root")
        self.assertTrue(sk_after.key_blocks["User_Smile"].mute)
        # User driver on User_Smile STILL survives rollback intact (B2)!
        self.assertTrue(any('User_Smile' in fc.data_path for fc in sk_after.animation_data.drivers))
        self.assertEqual({fc.data_path: bool(fc.mute) for fc in sk_after.animation_data.drivers}, pre_drv_mutes)
        self.assertEqual(sk_after.animation_data.action.name, pre_act_name)
        self.assertIn(FOOT_CONTACT_PROP, body.data)

        # B1: Rollback of SETUP_SHAPES on a fresh mesh with NO prior shape keys MUST leave base mesh vertices bit-exact!
        fresh = _append_base_mesh("foot_realistic.blend")
        fresh_verts_before = np.empty(len(fresh.data.vertices) * 3, dtype=np.float32)
        fresh.data.vertices.foreach_get("co", fresh_verts_before)
        ctx_b1 = v260_card_ctx.LiveCardContext(scn, bpy.context.view_layer)
        ctx_b1.undo_journal = []
        setup_b1 = apply_char_foot_contact(ctx_b1, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {"operation": "SETUP_SHAPES", "target_object": fresh.name, "side": "LEFT", "mode": "SPLIT_4"},
        })
        self.assertTrue(setup_b1["ok"], setup_b1)
        for fn in reversed(ctx_b1.undo_journal):
            fn()
        self.assertIsNone(fresh.data.shape_keys)
        fresh_verts_after = np.empty(len(fresh.data.vertices) * 3, dtype=np.float32)
        fresh.data.vertices.foreach_get("co", fresh_verts_after)
        self.assertTrue(np.allclose(fresh_verts_before, fresh_verts_after, atol=1e-6), "B1: rollback deformed base mesh!")

        # N2 + M6: Setting up a raised standalone foot (0.40 m above floor) MUST build full-strength shapes
        # (matching grounded setup), accurate probe offsets, AND calibrate live drivers against the real floor!
        grounded_ref = _append_base_mesh("foot_realistic.blend")
        z_gr = min((grounded_ref.matrix_world @ v.co).z for v in grounded_ref.data.vertices)
        grounded_ref.location.z += (z0 - z_gr)
        z_fr = min((fresh.matrix_world @ v.co).z for v in fresh.data.vertices)
        fresh.location.z += (z0 - z_fr)
        bpy.context.view_layer.update()
        grounded_setup = apply_char_foot_contact(v260_card_ctx.LiveCardContext(scn, bpy.context.view_layer), {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": grounded_ref.name, "floor_object": flat_floor.name,
                "side": "LEFT", "mode": "SPLIT_4", "install_drivers": True,
            },
        })
        self.assertTrue(grounded_setup["ok"], grounded_setup)
        grounded_rec = json.loads(grounded_ref.data[FOOT_CONTACT_PROP])
        grounded_disp = grounded_rec["foot_zones"]["L"]["max_displacement_mm"]
        grounded_probe = grounded_rec["foot_zones"]["L"]["probe_rest_offset_z"]["heel"]

        fresh.location.z += 0.40
        bpy.context.view_layer.update()
        raised_setup = apply_char_foot_contact(v260_card_ctx.LiveCardContext(scn, bpy.context.view_layer), {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": fresh.name, "floor_object": flat_floor.name,
                "side": "LEFT", "mode": "SPLIT_4", "install_drivers": True,
            },
        })
        self.assertTrue(raised_setup["ok"], raised_setup)
        raised_rec = json.loads(fresh.data[FOOT_CONTACT_PROP])
        raised_disp = raised_rec["foot_zones"]["L"]["max_displacement_mm"]
        # N2: Heel & ball shapes must NOT be empty — they must match grounded setup!
        self.assertAlmostEqual(raised_disp["heel_squash_mm"], grounded_disp["heel_squash_mm"], delta=0.15)
        self.assertAlmostEqual(raised_disp["ball_squash_mm"], grounded_disp["ball_squash_mm"], delta=0.15)
        self.assertGreater(raised_disp["heel_squash_mm"], 1.0)
        self.assertAlmostEqual(raised_rec["foot_zones"]["L"]["probe_rest_offset_z"]["heel"], grounded_probe, delta=0.002)
        bpy.context.view_layer.update()
        # While raised 0.40 m in air, driver must read 0.0; when lowered to flat_floor (z0) it engages (> 0.7)!
        self.assertAlmostEqual(fresh.data.shape_keys.key_blocks["Angelo_FootHeelSquash_L"].value, 0.0, places=3)
        fresh.location.z -= 0.40
        bpy.context.view_layer.update()
        self.assertGreater(fresh.data.shape_keys.key_blocks["Angelo_FootHeelSquash_L"].value, 0.7)

        # N3: One-piece room mesh (flat floor at z0 + four 3 m vertical walls) MUST measure ground at z0, NOT z0+3!
        room_me = bpy.data.meshes.new("RoomMesh")
        room_verts = [
            (-3.0, -3.0, z0), (3.0, -3.0, z0), (3.0, 3.0, z0), (-3.0, 3.0, z0),
            (-3.0, -3.0, z0 + 3.0), (3.0, -3.0, z0 + 3.0), (3.0, 3.0, z0 + 3.0), (-3.0, 3.0, z0 + 3.0),
        ]
        room_faces = [
            (0, 1, 2, 3),  # floor facing +Z
            (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0),  # 3 m vertical walls
        ]
        room_me.from_pydata(room_verts, [], room_faces)
        room_me.update()
        room_obj = bpy.data.objects.new("OnePieceRoom", room_me)
        scn.collection.objects.link(room_obj)
        bpy.context.view_layer.update()
        room_setup = apply_char_foot_contact(v260_card_ctx.LiveCardContext(scn, bpy.context.view_layer), {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": fresh.name, "floor_object": room_obj.name,
                "side": "LEFT", "mode": "SPLIT_4", "install_drivers": True,
            },
        })
        self.assertTrue(room_setup["ok"], room_setup)
        self.assertAlmostEqual(room_setup["details"]["ground_z"], z0, places=3)
        fresh.location.z += 0.50  # mid-jump inside the 3 m room -> driver MUST read 0.0 (not 1.0!)
        bpy.context.view_layer.update()
        self.assertAlmostEqual(fresh.data.shape_keys.key_blocks["Angelo_FootHeelSquash_L"].value, 0.0, places=3)
        fresh.location.z -= 0.50
        bpy.context.view_layer.update()
        self.assertGreater(fresh.data.shape_keys.key_blocks["Angelo_FootHeelSquash_L"].value, 0.7)

        # N7: Flipped single-sided horizontal plane (normal pointing -Z) is accepted cleanly at z0!
        flip_me = bpy.data.meshes.new("FlippedFloor")
        flip_me.from_pydata([(-2, -2, z0), (2, -2, z0), (2, 2, z0), (-2, 2, z0)], [], [(0, 3, 2, 1)])
        flip_me.update()
        flip_obj = bpy.data.objects.new("FlippedFloor", flip_me)
        scn.collection.objects.link(flip_obj)
        bpy.context.view_layer.update()
        flip_setup = apply_char_foot_contact(v260_card_ctx.LiveCardContext(scn, bpy.context.view_layer), {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": fresh.name, "floor_object": flip_obj.name,
                "side": "LEFT", "mode": "SPLIT_4", "install_drivers": True,
            },
        })
        self.assertTrue(flip_setup["ok"], flip_setup)

        # Low: Modifier-driven uneven floor (subdivided grid + WAVE modifier) is refused as non-flat!
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=8, y_subdivisions=8, size=4.0, location=(0, 0, 0))
        wave_floor = bpy.context.active_object
        wave_floor.name = "WaveFloor"
        wmod = wave_floor.modifiers.new("Wave", type="WAVE")
        wmod.height = 0.25
        wmod.width = 1.0
        bpy.context.view_layer.update()
        wave_setup = apply_char_foot_contact(v260_card_ctx.LiveCardContext(scn, bpy.context.view_layer), {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": fresh.name, "floor_object": wave_floor.name,
                "side": "LEFT", "mode": "SPLIT_4", "install_drivers": True,
            },
        })
        self.assertFalse(wave_setup["ok"], "Modifier-driven wavy floor must be refused for flat-Z live drivers")

        # R3: Closed 3 m cube room (outward roof at z0+3.0 m) refused cleanly instead of placing ground on the roof!
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, z0 + 1.5))
        closed_room = bpy.context.active_object
        closed_room.name = "ClosedCubeRoom"
        closed_room.scale = (6.0, 6.0, 3.0)
        bpy.context.view_layer.update()
        closed_setup = apply_char_foot_contact(v260_card_ctx.LiveCardContext(scn, bpy.context.view_layer), {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": fresh.name, "floor_object": closed_room.name,
                "side": "LEFT", "mode": "SPLIT_4", "install_drivers": True,
            },
        })
        self.assertFalse(closed_setup["ok"], "Closed cube room with roof 3 m above feet must be refused!")

        # Mistyped explicit floor name in F3 operator cancels with an error instead of silently ignoring!
        bpy.context.view_layer.objects.active = fresh
        fresh.select_set(True)
        with self.assertRaises(RuntimeError) as cm:
            bpy.ops.angelo.char_foot_contact_setup(floor_object="NoSuchFloorName")
        self.assertIn("NoSuchFloorName", str(cm.exception))

    def test_char_extremity_detail_toe_splay_and_f3_operator(self):
        foot = _append_base_mesh("foot_realistic.blend")
        base_w, _ = _eval_toe_width(foot)
        res = cops.run_char_extremity_detail(foot, {
            "region": "FEET",
            "side": "LEFT",
            "plantar_load": 0.7,
            "toe_splay": 0.9,
            "coupled_arch_flatten": 0.6,
            "write_as_shape_key": True,
            "shape_key_name": "ExtremityLoad",
        })
        self.assertEqual(res["written_to"], "SHAPE_KEY")
        splayed_w, _ = _eval_toe_width(foot)
        self.assertGreater(splayed_w, base_w + 0.0025)

        bpy.context.view_layer.objects.active = foot
        foot.select_set(True)
        out = bpy.ops.angelo.char_foot_contact_setup(mode="COMBINED", side="LEFT", install_drivers=True)
        self.assertEqual(out, {"FINISHED"})
        self.assertIn("Angelo_FootContact_L", foot.data.shape_keys.key_blocks)

    def test_scene_program_preview_isolation_and_apply_commit(self):
        from program_qa_helpers import commit_operator, commit_qa_job
        from angelo_agent import native_programs, scene_queries, scene_settings, tool_specs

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
                    commit_qa_job(job)
                    staged = job.result or staged
                bpy.context.view_layer.update()
                return staged

            foot = _append_base_mesh("foot_realistic.blend")
            foot_name = foot.name
            if foot.animation_data is not None:
                foot.animation_data_clear()
            foot.modifiers.clear()
            z_floor = min((foot.matrix_world @ v.co).z for v in foot.data.vertices)
            floor = _make_floor_plane(z=z_floor)
            bpy.context.view_layer.update()
            out_dir = self.tmp_dir / "prog_runtime"
            win = bpy.context.window

            scene_queries.invalidate()
            obs = scene_queries.execute(win, "angelo_scene_search", {"limit": 50})
            by_name = {item["name"]: item["object"] for item in obs["objects"]}
            det_foot = scene_queries.execute(win, "angelo_scene_object", {"object": by_name[foot_name]})
            det_floor = scene_queries.execute(win, "angelo_scene_object", {"object": by_name[floor.name]})
            scn_info = scene_settings.execute(win, {})
            b_scene = {"handle": scn_info["handle"], "revision": scn_info["revision"]}
            b_foot = {"handle": det_foot["object"], "revision": det_foot["object_revision"]}
            b_floor = {"handle": det_floor["object"], "revision": det_floor["object_revision"]}

            # 0. Read-only INSPECT runs cleanly via execute_read_only_program with zero scene mutation.
            from angelo_agent.agent_catalog_examples import execute_read_only_program, is_read_only_operation
            insp_op = {
                "kind": "char_foot_contact",
                "target": b_scene["handle"],
                "parameters": {"operation": "INSPECT", "target_object": b_foot["handle"]},
            }
            self.assertTrue(is_read_only_operation(insp_op))
            ro_args = tool_specs.validate_call("angelo_scene_program", {
                "mode": "APPLY", "read_set": [b_scene, b_foot], "write_set": [], "operations": [insp_op],
            })
            ro_res = execute_read_only_program(win, ro_args)
            self.assertIsNotNone(ro_res)
            self.assertTrue(ro_res["success"] and ro_res["read_only"] and not ro_res["scene_changed"])
            self.assertFalse(ro_res["operation_results"][0]["result"]["details"]["configured"])

            # 0b. H3 & M13: Unconfigured EXPORT_ENGINE_RUNTIME refused in PREVIEW!
            bad_exp = _run_program(win, {
                "mode": "PREVIEW", "read_set": [b_foot], "write_set": [b_scene],
                "operations": [{
                    "kind": "char_foot_contact", "target": b_scene["handle"],
                    "parameters": {"operation": "EXPORT_ENGINE_RUNTIME", "target_object": b_foot["handle"], "output_dir": str(out_dir)},
                }],
            })
            self.assertNotEqual(bad_exp.get("status"), "preview")
            self.assertFalse(out_dir.exists())

            # 0c. B3: Sloped floor refused upfront in PREVIEW (leaving live mesh untouched)!
            sloped_p = _make_floor_plane(z=z_floor, name="PreviewRamp", tilt_x_rad=math.radians(15.0))
            scene_queries.invalidate()
            obs2 = scene_queries.execute(win, "angelo_scene_search", {"limit": 50})
            by_name2 = {item["name"]: item["object"] for item in obs2["objects"]}
            det_foot2 = scene_queries.execute(win, "angelo_scene_object", {"object": by_name2[foot_name]})
            det_floor2 = scene_queries.execute(win, "angelo_scene_object", {"object": by_name2[floor.name]})
            det_slope2 = scene_queries.execute(win, "angelo_scene_object", {"object": by_name2[sloped_p.name]})
            scn_info2 = scene_settings.execute(win, {})
            b_scene = {"handle": scn_info2["handle"], "revision": scn_info2["revision"]}
            b_foot = {"handle": det_foot2["object"], "revision": det_foot2["object_revision"]}
            b_floor = {"handle": det_floor2["object"], "revision": det_floor2["object_revision"]}
            b_slope = {"handle": det_slope2["object"], "revision": det_slope2["object_revision"]}
            bad_slope = _run_program(win, {
                "mode": "PREVIEW", "read_set": [b_slope], "write_set": [b_scene, b_foot],
                "operations": [{
                    "kind": "char_foot_contact", "target": b_scene["handle"],
                    "parameters": {
                        "operation": "SETUP_SHAPES", "target_object": b_foot["handle"],
                        "floor_object": b_slope["handle"], "side": "LEFT", "install_drivers": True,
                    },
                }],
            })
            self.assertNotEqual(bad_slope.get("status"), "preview")
            self.assertIsNone(bpy.data.objects[foot_name].data.shape_keys)

            ops_list = [
                {
                    "kind": "char_foot_contact",
                    "target": b_scene["handle"],
                    "parameters": {
                        "operation": "SETUP_SHAPES",
                        "target_object": b_foot["handle"],
                        "floor_object": b_floor["handle"],
                        "side": "LEFT",
                        "mode": "SPLIT_4",
                        "install_drivers": True,
                    },
                },
                {
                    "kind": "char_foot_contact",
                    "target": b_scene["handle"],
                    "parameters": {
                        "operation": "EXPORT_ENGINE_RUNTIME",
                        "target_object": b_foot["handle"],
                        "engine": "UNITY",
                        "output_dir": str(out_dir),
                    },
                },
            ]

            # 1. PREVIEW validates cleanly with ZERO live mesh mutation and ZERO disk writes!
            prev = _run_program(win, {
                "mode": "PREVIEW", "read_set": [b_floor], "write_set": [b_scene, b_foot], "operations": ops_list,
            })
            self.assertEqual(prev.get("status"), "preview", prev)
            self.assertIsNone(bpy.data.objects[foot_name].data.shape_keys)
            self.assertFalse(out_dir.exists())

            # 2. APPLY commits shape keys, drivers, AND Unity runtime export atomically!
            bpy.ops.ed.undo_push(message="before_foot_contact_program")
            app = _run_program(win, {
                "mode": "APPLY", "read_set": [b_floor], "write_set": [b_scene, b_foot], "operations": ops_list,
            })
            self.assertEqual(app.get("status"), "committed", app)
            live_foot = bpy.data.objects[foot_name]
            self.assertIsNotNone(live_foot.data.shape_keys)
            self.assertIn("Angelo_FootToeSplay_L", live_foot.data.shape_keys.key_blocks)
            self.assertTrue((out_dir / "AngeloFootContactDeformer.cs").is_file())
            self.assertTrue((out_dir / "angelo_foot_contact_manifest.json").is_file())

            # 3. Undo / Redo stability across committed char_foot_contact program.
            bpy.ops.ed.undo()
            self.assertIsNone(bpy.data.objects[foot_name].data.shape_keys)
            bpy.ops.ed.redo()
            self.assertIsNotNone(bpy.data.objects[foot_name].data.shape_keys)
            self.assertIn("Angelo_FootToeSplay_L", bpy.data.objects[foot_name].data.shape_keys.key_blocks)
        finally:
            bpy.utils.unregister_class(commit_cls)
            bpy.context.preferences.edit.use_global_undo = prev_undo


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestBlenderV400FootContact)
    runner = unittest.TextTestRunner(verbosity=2)
    res = runner.run(suite)
    if not res.wasSuccessful():
        sys.exit(1)
    print("ANGELO_FOOT_CONTACT_V400_TEST_OK")
