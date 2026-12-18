# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 background integration suite for Animator Tactile Pack (Lane L6)."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils
import bpy
from mathutils import Euler, Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-animator-pack-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "animator-pack.json"

from angelo_agent import (  # noqa: E402
    anim_channels,
    animator_leg_antipop as leg_antipop,
    animator_pack_card as ap_card,
    animator_pack_spec as spec,
    animator_pack_ui as ap_ui,
    animator_path_timing as pt,
    animator_path_timing_math as ptm,
    animator_pivot_xform as px,
    animator_repath_offset as ro,
    animator_selection_sets as ssets,
    animator_sliders as sl,
    animator_space_switch as sw,
    animator_trails_ghost as tg,
    ik_controls,
    scene_queries,
    ui,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from qa_humanoid import humanoid as qa_humanoid  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _build_animated_rig_fixture():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 12

    arm_data = bpy.data.armatures.new("HeroRig")
    arm = bpy.data.objects.new("HeroRig", arm_data)
    scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)

    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    def _add(name, head, tail, parent=None):
        b = eb.new(name)
        b.head = head
        b.tail = tail
        if parent is not None:
            b.parent = parent
        return b

    root = _add("Root", (0, 0, 0), (0, 0, 0.25))
    spine = _add("Spine", (0, 0, 0.9), (0, 0, 1.25), root)
    chest = _add("Chest", (0, 0, 1.25), (0, 0, 1.50), spine)
    _add("Head", (0, 0, 1.50), (0, 0, 1.75), chest)
    _add("UpperArm.L", (0.20, 0, 1.42), (0.45, 0, 1.42), chest)
    _add("Hand.L", (0.55, 0, 1.15), (0.68, 0, 1.15), None)  # IK-style independent hand
    thigh = _add("Thigh.L", (0.12, 0, 0.85), (0.12, 0, 0.45), root)
    _add("Foot.L", (0.12, 0, 0.08), (0.12, -0.18, 0.08), thigh)
    bpy.ops.object.mode_set(mode="OBJECT")

    # Animated prop empty for OBJECT space switch
    prop = bpy.data.objects.new("MovingProp", None)
    scene.collection.objects.link(prop)

    # Deformed skin mesh for 3D Mesh Ghosting
    bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=6, radius=0.18, location=(0.55, 0, 1.15))
    skin = bpy.context.active_object
    skin.name = "HeroMesh"
    vg = skin.vertex_groups.new(name="Hand.L")
    vg.add(list(range(len(skin.data.vertices))), 1.0, "REPLACE")
    mod = skin.modifiers.new("Armature", "ARMATURE")
    mod.object = arm

    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    skin.select_set(False)

    # Animate Chest, Hand.L, Foot.L, and MovingProp smoothly across frames 1..12
    pb_chest = arm.pose.bones["Chest"]
    pb_hand = arm.pose.bones["Hand.L"]
    pb_foot = arm.pose.bones["Foot.L"]
    pb_chest.rotation_mode = "XYZ"
    pb_hand.rotation_mode = "XYZ"
    pb_foot.rotation_mode = "XYZ"

    for f in (1, 6, 12):
        t = (f - 1) / 11.0
        scene.frame_set(f)
        pb_chest.location = (0.25 * t, 0.0, 0.10 * math.sin(math.pi * t))
        pb_chest.rotation_euler = Euler((0.0, 0.0, 0.5 * t), "XYZ")
        pb_chest.keyframe_insert("location", frame=f)
        pb_chest.keyframe_insert("rotation_euler", frame=f)

        pb_hand.location = (0.30 * t, -0.20 * math.sin(math.pi * t), 0.25 * t)
        pb_hand.rotation_euler = Euler((0.4 * t, 0.2 * t, -0.3 * t), "XYZ")
        pb_hand.keyframe_insert("location", frame=f)
        pb_hand.keyframe_insert("rotation_euler", frame=f)

        pb_foot.location = (0.0, -0.15 * t, 0.05 * t)
        pb_foot.keyframe_insert("location", frame=f)

        prop.location = (-0.4 + 0.8 * t, -0.3 * t, 1.0 + 0.3 * t)
        prop.rotation_euler = Euler((0.0, 0.3 * t, 0.6 * t), "XYZ")
        prop.keyframe_insert("location", frame=f)
        prop.keyframe_insert("rotation_euler", frame=f)

    scene.frame_set(1)
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Animator Fixture Base")
    return scene, arm, prop, skin


def main():
    checks = {}
    details = {}
    try:
        scene, arm, prop, skin = _build_animated_rig_fixture()
        window = bpy.context.window

        # 1. Zero-pop space switch: WORLD -> BONE (Chest) across 12 frames
        res_bone = sw.zero_pop_space_switch(
            scene, arm, "Hand.L", space_type="BONE", parent_bone="Chest",
            frame_start=1, frame_end=12, frame_step=1,
        )
        bone_con_check = arm.pose.bones["Hand.L"].constraints.get(res_bone["constraint_name"])
        checks["space_switch_to_bone_zero_pop"] = (
            res_bone["max_pop_mm"] < 0.1 and res_bone["max_rot_err_deg"] < 0.05
            and res_bone["frames_keyed"] == 12
            and bone_con_check is not None and bone_con_check.influence > 0.99
        )
        details["bone_switch"] = {k: v for k, v in res_bone.items() if k != "created_action"}

        # 2. Zero-pop space switch: BONE -> OBJECT (MovingProp) across 12 frames (distinct constraint, no overwrite)
        res_obj = sw.zero_pop_space_switch(
            scene, arm, "Hand.L", space_type="OBJECT", target_obj=prop,
            frame_start=1, frame_end=12, frame_step=1,
        )
        bone_con = arm.pose.bones["Hand.L"].constraints.get(res_bone["constraint_name"])
        obj_con = arm.pose.bones["Hand.L"].constraints.get(res_obj["constraint_name"])
        checks["space_switch_to_object_zero_pop"] = (
            res_obj["max_pop_mm"] < 0.1 and res_obj["max_rot_err_deg"] < 0.05
            and res_bone["constraint_name"] != res_obj["constraint_name"]
            and bone_con is not None and bone_con.influence < 0.01
            and obj_con is not None and obj_con.influence > 0.99
        )
        details["object_switch"] = {k: v for k, v in res_obj.items() if k != "created_action"}

        # 3. Zero-pop switch back OBJECT -> WORLD
        res_world = sw.zero_pop_space_switch(
            scene, arm, "Hand.L", space_type="WORLD",
            frame_start=1, frame_end=12, frame_step=1,
        )
        checks["space_switch_back_to_world_zero_pop"] = res_world["max_pop_mm"] < 0.1

        # 3b. Partial-range space switch preserves exterior frames [1, 3] and [10, 12] without drift
        exterior_before = {}
        for ef in (1, 3, 10, 12):
            scene.frame_set(ef)
            bpy.context.view_layer.update()
            exterior_before[ef] = (arm.matrix_world @ arm.pose.bones["Hand.L"].matrix).translation.copy()
        res_sub = sw.zero_pop_space_switch(
            scene, arm, "Hand.L", space_type="OBJECT", target_obj=prop,
            frame_start=5, frame_end=8, frame_step=1,
        )
        ext_drift_mm = 0.0
        for ef, p_before in exterior_before.items():
            scene.frame_set(ef)
            bpy.context.view_layer.update()
            p_after = (arm.matrix_world @ arm.pose.bones["Hand.L"].matrix).translation
            ext_drift_mm = max(ext_drift_mm, (p_after - p_before).length * 1000.0)
        checks["space_switch_exterior_no_drift"] = res_sub["max_pop_mm"] < 0.1 and ext_drift_mm < 0.1
        details["space_switch_exterior_drift_mm"] = round(ext_drift_mm, 5)
        scene.frame_set(1)
        bpy.context.view_layer.update()
        sw.zero_pop_space_switch(
            scene, arm, "Hand.L", space_type="WORLD",
            frame_start=1, frame_end=12, frame_step=1,
        )

        # 4. Action Layer per-bone masking (UPPER_BODY mutes Foot.L, keeps Hand.L/Chest active)
        m_upper = sw.apply_layer_bone_mask(arm, preset="UPPER_BODY")
        checks["bone_mask_upper_body"] = (
            "Hand.L" in m_upper["admitted_bones"]
            and "Foot.L" not in m_upper["admitted_bones"]
            and m_upper["muted_fcurves"] > 0 and m_upper["unmuted_fcurves"] > 0
        )
        m_all = sw.apply_layer_bone_mask(arm, preset="ALL")
        checks["bone_mask_reset_all"] = m_all["muted_fcurves"] == 0

        # 4b. Multi-layer Blender 5.3 Action: masking override layer MUST leave Base Layer unmuted (B12)
        act = arm.animation_data.action
        slot = arm.animation_data.action_slot
        base_layer = act.layers[0]
        ovr_layer = act.layers.new("UpperOverride")
        ovr_strip = ovr_layer.strips.new(type="KEYFRAME")
        ovr_cb = ovr_strip.channelbags.new(slot)
        fc_ovr_foot = ovr_cb.fcurves.new('pose.bones["Foot.L"].location', index=0)
        fc_ovr_foot.keyframe_points.insert(1, 0.25)
        fc_ovr_hand = ovr_cb.fcurves.new('pose.bones["Hand.L"].location', index=0)
        fc_ovr_hand.keyframe_points.insert(1, 0.50)
        m_ovr = sw.apply_layer_bone_mask(arm, preset="UPPER_BODY")
        base_muted = sum(
            1 for st in base_layer.strips for cb in getattr(st, "channelbags", ()) for fc in cb.fcurves if fc.mute
        )
        checks["bone_mask_multilayer_preserves_base_layer"] = (
            m_ovr["target_layer"] == "UpperOverride"
            and base_muted == 0
            and fc_ovr_foot.mute is True
            and fc_ovr_hand.mute is False
        )

        # 4c. Blender 5.3 BoneCollection masking (non-empty + explicitly empty + multi-slot Action filtering)
        other_slot = act.slots.new(id_type="OBJECT", name="OtherRigSlot")
        other_cb = ovr_strip.channelbags.new(other_slot)
        fc_other_foot = other_cb.fcurves.new('pose.bones["Foot.L"].location', index=0)
        fc_other_foot.keyframe_points.insert(1, 0.75)

        bcol = arm.data.collections.new("ArmsOnlyCol")
        bcol.assign(arm.data.bones["Hand.L"])
        bcol.assign(arm.data.bones["UpperArm.L"])
        m_col = sw.apply_layer_bone_mask(arm, layer_name="UpperOverride", collection_name="ArmsOnlyCol")
        checks["bone_mask_collection_filtering"] = (
            m_col["collection_name"] == "ArmsOnlyCol"
            and "Hand.L" in m_col["admitted_bones"]
            and "Foot.L" not in m_col["admitted_bones"]
            and fc_ovr_foot.mute is True and fc_ovr_hand.mute is False
            and fc_other_foot.mute is False
        )
        empty_col = arm.data.collections.new("EmptyCol")
        m_empty = sw.apply_layer_bone_mask(arm, layer_name="UpperOverride", preset="ALL", collection_name=empty_col.name)
        checks["bone_mask_empty_collection_admits_zero"] = (
            m_empty["admitted_bones"] == []
            and fc_ovr_hand.mute is True and fc_ovr_foot.mute is True
            and fc_other_foot.mute is False
        )
        act.layers.remove(ovr_layer)
        # Multi-slot safety: a layer holding ONLY another slot's channelbag must NOT be muted when masking HeroRig.
        other_only_layer = act.layers.new(name="OtherOnlyOverride")
        other_only_strip = other_only_layer.strips.new(type="KEYFRAME")
        other_only_cb = other_only_strip.channelbags.new(other_slot)
        fc_other_only = other_only_cb.fcurves.new('pose.bones["Foot.L"].location', index=0)
        fc_other_only.keyframe_points.insert(1, 0.5)
        m_other_only = sw.apply_layer_bone_mask(arm, layer_name="OtherOnlyOverride", preset="UPPER_BODY")
        checks["bone_mask_other_slot_only_strip_untouched"] = (
            m_other_only["muted_fcurves"] == 0 and fc_other_only.mute is False
        )
        act.layers.remove(other_only_layer)

        # 4d. Interactive 3D Motion Trail Knot Editor operator registration & HUD smoke check (G3)
        trail_op_cls = bpy.types.Operator.bl_rna_get_subclass_py("ANGELO_OT_anim_motion_trail_edit")
        checks["motion_trail_edit_operator_registered"] = (
            trail_op_cls is not None
            and bool(getattr(trail_op_cls, "bl_description", ""))
        )

        # 5. Editable 3D Motion Trail + direct keyframe knot nudge
        trail_before = tg.sample_bone_motion_trail(scene, arm, bone_name="Hand.L", frame_start=1, frame_end=12)
        p6_before = Vector(dict(trail_before["samples"])[6])
        checks["motion_trail_samples_and_knots"] = (
            len(trail_before["samples"]) == 12 and 6 in trail_before["knot_frames"]
        )
        delta = (0.15, 0.0, 0.20)
        tg.nudge_motion_trail_keyframe(scene, arm, frame=6, delta_world_xyz=delta, bone_name="Hand.L")
        trail_after = tg.sample_bone_motion_trail(scene, arm, bone_name="Hand.L", frame_start=1, frame_end=12)
        p6_after = Vector(dict(trail_after["samples"])[6])
        nudge_err_mm = ((p6_after - p6_before) - Vector(delta)).length * 1000.0
        checks["motion_trail_knot_nudge_exact"] = nudge_err_mm < 0.1
        details["nudge_err_mm"] = round(nudge_err_mm, 5)

        # 6. 3D Mesh Ghosting snapshot & overlay teardown
        ghosts = tg.capture_mesh_ghosts(scene, skin, frames=[1, 4, 8, 12])
        checks["mesh_ghosts_captured"] = (
            len(ghosts["past_lines"]) > 0 and len(ghosts["future_lines"]) > 0
            and sum(ghosts["edge_counts"].values()) > 0
        )
        tg.install_ghost_overlay(
            past_lines=ghosts["past_lines"], future_lines=ghosts["future_lines"],
            trail_lines=trail_after["trail_lines"], trail_knots=trail_after["trail_knots"],
        )
        checks["ghost_overlay_installed_and_cleared"] = tg.overlay_active() is True
        tg.clear_ghost_overlay()
        checks["ghost_overlay_cleared"] = tg.overlay_active() is False

        # 7. Auto-generated 2D Rig Picker + 1-click bone selection
        picker = tg.build_rig_picker_data(arm, mask_preset="ALL")
        by_b = {b["bone"]: b for b in picker["buttons"]}
        checks["rig_picker_2d_layout_valid"] = (
            picker["button_count"] == 8
            and by_b["Head"]["v"] < by_b["Foot.L"]["v"]
        )
        picked = tg.select_picker_bone(arm, "Hand.L")
        checks["rig_picker_selects_bone"] = picked and arm.data.bones.active.name == "Hand.L"

        # 8. Staged anim_space_switch & anim_rig_picker_build PREVIEW + APPLY + Undo
        arm_h = scene_queries.object_handle(arm)
        arm_r = scene_queries.object_revision(window, arm)
        prop_h = scene_queries.object_handle(prop)
        prop_r = scene_queries.object_revision(window, prop)

        prog_picker = {
            "write_set": [{"handle": arm_h, "revision": arm_r}],
            "operations": [
                {
                    "kind": "anim_rig_picker_build", "target": arm_h,
                    "parameters": {"mask_preset": "UPPER_BODY"},
                },
            ],
        }
        del arm.data[spec.RIG_PICKER_PROP]
        arm_r = scene_queries.object_revision(window, arm)
        prog_picker["write_set"][0]["revision"] = arm_r
        pv = _run_program(window, dict(prog_picker, mode="PREVIEW"))
        checks["staged_picker_preview_ok"] = (
            pv.get("status") == "preview"
            and pv["operation_results"][0]["button_count"] >= 4
            and spec.RIG_PICKER_PROP not in arm.data
        )
        bpy.ops.ed.undo_push(message="Before Staged Picker Apply")
        ap = _run_program(window, dict(prog_picker, mode="APPLY"))
        checks["staged_picker_apply_ok"] = (
            ap.get("status") == "committed" and spec.RIG_PICKER_PROP in arm.data
        )
        bpy.ops.ed.undo()
        arm_after = bpy.context.scene.objects["HeroRig"]
        checks["staged_picker_undo_restores"] = spec.RIG_PICKER_PROP not in arm_after.data

        # Staged anim_space_switch APPLY + Undo
        arm_h2 = scene_queries.object_handle(arm_after)
        arm_r2 = scene_queries.object_revision(window, arm_after)
        prop_after = bpy.context.scene.objects["MovingProp"]
        prop_h2 = scene_queries.object_handle(prop_after)
        prop_r2 = scene_queries.object_revision(window, prop_after)
        prog_sw = {
            "write_set": [{"handle": arm_h2, "revision": arm_r2}],
            "read_set": [{"handle": prop_h2, "revision": prop_r2}],
            "operations": [
                {
                    "kind": "anim_space_switch", "target": arm_h2,
                    "parameters": {
                        "bone_name": "Hand.L", "space_type": "OBJECT", "target": prop_h2,
                        "frame_start": 1, "frame_end": 12,
                    },
                },
            ],
        }
        bpy.ops.ed.undo_push(message="Before Staged Space Switch")
        sw_app = _run_program(window, dict(prog_sw, mode="APPLY"))
        sw_rec = sw_app["operation_results"][0] if sw_app.get("operation_results") else {}
        con_name = sw_rec.get("constraint_name") or sw.space_constraint_name("OBJECT", target_name=prop_after.name)
        con = arm_after.pose.bones["Hand.L"].constraints.get(con_name)
        checks["staged_space_switch_apply_ok"] = (
            sw_app.get("status") == "committed"
            and sw_rec.get("max_pop_mm", 99.0) < 0.1
            and con is not None and con.target == prop_after and con.influence > 0.99
        )
        bpy.ops.ed.undo()
        arm_undo = bpy.context.scene.objects["HeroRig"]
        con_undo = arm_undo.pose.bones["Hand.L"].constraints.get(con_name)
        checks["staged_space_switch_undo_restores"] = (con_undo is None or con_undo.influence < 0.01)

        # 8b. Soft Leg Anti-Pop on Angelo IK humanoid (standing straight -> stepping into hyperextension)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scn_ik = bpy.context.scene
        scn_ik.frame_start, scn_ik.frame_end = 1, 20
        scn_ik.render.fps = 30
        ik_names = {
            "Root": "Root", "Hips": "Hips", "Spine": "Spine", "Chest": "Chest", "Neck": "Neck", "Head": "Head",
            "LeftShoulder": "Clavicle.L", "LeftUpperArm": "UpperArm.L", "LeftLowerArm": "Forearm.L", "LeftHand": "Hand.L",
            "RightShoulder": "Clavicle.R", "RightUpperArm": "UpperArm.R", "RightLowerArm": "Forearm.R", "RightHand": "Hand.R",
            "LeftUpperLeg": "Thigh.L", "LeftLowerLeg": "Shin.L", "LeftFoot": "Foot.L", "LeftToes": "Toe.L",
            "RightUpperLeg": "Thigh.R", "RightLowerLeg": "Shin.R", "RightFoot": "Foot.R", "RightToes": "Toe.R",
        }
        rig_ik = qa_humanoid("AntiPopIK", ik_names, 1.80, 0.0, clavicles=True, root=True)
        ik_controls.add_ik_controls(rig_ik)
        bpy.context.view_layer.objects.active = rig_ik
        rig_ik.select_set(True)
        hips_pb = rig_ik.pose.bones["Hips"]
        hips_inv3 = rig_ik.data.bones["Hips"].matrix_local.inverted().to_3x3()
        for f in range(1, 21):
            scn_ik.frame_set(f)
            if f <= 6:
                offset_w = Vector((0.0, 0.0, 0.005))  # straight/slightly overextended standing
            elif f <= 13:
                t = (f - 6) / 7.0
                offset_w = Vector((0.0, -0.14 * t, 0.015 * math.sin(math.pi * t)))  # forward push causing knee pop
            else:
                t = (f - 13) / 7.0
                offset_w = Vector((0.0, -0.14 - 0.04 * t, -0.07 * t))  # bent recovery
            hips_pb.location = hips_inv3 @ offset_w
            hips_pb.keyframe_insert("location", frame=f)
        scn_ik.frame_set(1)
        bpy.context.view_layer.update()

        # Staged PREVIEW must not mutate live hips; APPLY must soften knees; Undo must restore exact hips.
        win_ik = bpy.context.window
        scn_ik.frame_set(10)
        bpy.context.view_layer.update()
        ik_h = scene_queries.object_handle(rig_ik)
        ik_r = scene_queries.object_revision(win_ik, rig_ik)
        hips_z_f10_before = float((rig_ik.matrix_world @ rig_ik.pose.bones["Hips"].head).z)
        prog_ap = {
            "write_set": [{"handle": ik_h, "revision": ik_r}],
            "operations": [{
                "kind": "anim_leg_antipop",
                "target": ik_h,
                "parameters": {
                    "frame_start": 1, "frame_end": 20, "legs": "BOTH",
                    "soft_ratio": 0.955, "max_ratio": 0.994, "solve_mode": "AUTO",
                },
            }],
        }
        pv_ap = _run_program(win_ik, dict(prog_ap, mode="PREVIEW"))
        pv_rec = pv_ap["operation_results"][0] if pv_ap.get("operation_results") else {}
        scn_ik.frame_set(10)
        bpy.context.view_layer.update()
        hips_z_f10_after_pv = float((rig_ik.matrix_world @ rig_ik.pose.bones["Hips"].head).z)
        checks["staged_leg_antipop_preview_isolated"] = (
            pv_ap.get("status") == "preview"
            and pv_rec.get("hyperextended_frames_before", 0) > 0
            and pv_rec.get("hyperextended_frames_after", 99) == 0
            and abs(hips_z_f10_after_pv - hips_z_f10_before) < 1e-5
        )

        bpy.ops.ed.undo_push(message="Before Staged Leg Anti-Pop")
        ap_commit = _run_program(win_ik, dict(prog_ap, mode="APPLY"))
        ap_rec = ap_commit["operation_results"][0] if ap_commit.get("operation_results") else {}
        checks["staged_leg_antipop_ik_apply_ok"] = (
            ap_commit.get("status") == "committed"
            and ap_rec.get("rig_mode") == "ANGELO_IK"
            and ap_rec.get("hyperextended_frames_before", 0) > 0
            and ap_rec.get("hyperextended_frames_after", 99) == 0
            and ap_rec.get("max_extension_after", 2.0) < 0.995
            and ap_rec.get("max_foot_drift_mm", 99.0) < 0.5
            and ap_rec.get("max_pelvis_drop_mm", 0.0) > 1.0
        )
        details["leg_antipop_ik"] = ap_rec

        bpy.ops.ed.undo()
        scn_ik = bpy.context.scene
        rig_ik_undo = scn_ik.objects["AntiPopIK"]
        scn_ik.frame_set(10)
        bpy.context.view_layer.update()
        hips_z_f10_undo = float((rig_ik_undo.matrix_world @ rig_ik_undo.pose.bones["Hips"].head).z)
        checks["staged_leg_antipop_undo_restores"] = abs(hips_z_f10_undo - hips_z_f10_before) < 1e-4

        # 8c. Held-out Pure FK humanoid rig (different height, no leg IK, F3 operator + Undo + zero rig mutation)
        fk_names = {
            "Root": "MasterRoot", "Hips": "Pelvis", "Spine": "Waist", "Chest": "Torso", "Neck": "Neck", "Head": "Head",
            "LeftShoulder": "Shoulder_L", "LeftUpperArm": "Arm_L", "LeftLowerArm": "ForeArm_L", "LeftHand": "Wrist_L",
            "RightShoulder": "Shoulder_R", "RightUpperArm": "Arm_R", "RightLowerArm": "ForeArm_R", "RightHand": "Wrist_R",
            "LeftUpperLeg": "UpLeg_L", "LeftLowerLeg": "LowLeg_L", "LeftFoot": "Ankle_L", "LeftToes": "Ball_L",
            "RightUpperLeg": "UpLeg_R", "RightLowerLeg": "LowLeg_R", "RightFoot": "Ankle_R", "RightToes": "Ball_R",
        }
        rig_fk = qa_humanoid("HeldOutFK", fk_names, 1.62, 0.0, clavicles=False, root=True)
        bpy.context.view_layer.objects.active = rig_fk
        rig_fk.select_set(True)
        rig_ik_undo.select_set(False)
        scn_ik.frame_start, scn_ik.frame_end = 1, 14
        pelvis_pb = rig_fk.pose.bones["Pelvis"]
        pelvis_inv3 = rig_fk.data.bones["Pelvis"].matrix_local.inverted().to_3x3()
        for f in range(1, 15):
            scn_ik.frame_set(f)
            t = (f - 1) / 13.0
            pelvis_pb.location = pelvis_inv3 @ Vector((0.0, -0.05 * t, -0.03 * max(0.0, t - 0.5)))
            pelvis_pb.keyframe_insert("location", frame=f)
        scn_ik.frame_set(1)
        bpy.context.view_layer.update()
        fk_bones_before = len(rig_fk.data.bones)
        fk_cons_before = sum(len(b.constraints) for b in rig_fk.pose.bones)

        res_fk = leg_antipop.soften_leg_knee_pop(
            scn_ik, rig_fk, frame_start=1, frame_end=14, soft_ratio=0.955, max_ratio=0.994, solve_mode="AUTO",
        )
        checks["leg_antipop_heldout_fk_clean"] = (
            res_fk["rig_mode"] == "FK"
            and res_fk["frames_adjusted"] > 0
            and res_fk["hyperextended_frames_after"] == 0
            and res_fk["max_extension_after"] < 0.995
            and res_fk["max_foot_drift_mm"] < 1.0
            and len(rig_fk.data.bones) == fk_bones_before
            and sum(len(b.constraints) for b in rig_fk.pose.bones) == fk_cons_before
        )
        details["leg_antipop_fk"] = {k: v for k, v in res_fk.items() if k != "created_action"}

        # Operator F3 path smoke + Undo
        bpy.ops.ed.undo_push(message="Before Operator AntiPop")
        op_res = bpy.ops.angelo.anim_leg_antipop(frame_start=1, frame_end=14, soft_ratio=0.94, max_ratio=0.99)
        checks["leg_antipop_operator_finished"] = op_res == {"FINISHED"}

        # 8d. External custom IK rig (CTRL_Body + CTRL_L_foot / CTRL_R_foot) + SOFT_IK_EFFECTOR mode
        ext_data = bpy.data.armatures.new("CustomIKRig")
        ext_arm = bpy.data.objects.new("CustomIKRig", ext_data)
        scn_ik.collection.objects.link(ext_arm)
        bpy.context.view_layer.objects.active = ext_arm
        ext_arm.select_set(True)
        rig_fk.select_set(False)
        bpy.ops.object.mode_set(mode="EDIT")
        eb_ext = ext_data.edit_bones
        b_body = eb_ext.new("CTRL_Body")
        b_body.head, b_body.tail = (0.0, 0.0, 0.90), (0.0, 0.0, 1.05)
        b_ul = eb_ext.new("Thigh_L")
        b_ul.head, b_ul.tail, b_ul.parent = (0.10, 0.0, 0.88), (0.10, -0.01, 0.48), b_body
        b_ll = eb_ext.new("Shin_L")
        b_ll.head, b_ll.tail, b_ll.parent, b_ll.use_connect = (0.10, -0.01, 0.48), (0.10, 0.0, 0.08), b_ul, True
        b_fl = eb_ext.new("Foot_L")
        b_fl.head, b_fl.tail, b_fl.parent, b_fl.use_connect = (0.10, 0.0, 0.08), (0.10, -0.18, 0.08), b_ll, True
        b_ctrl_fl = eb_ext.new("CTRL_L_foot")
        b_ctrl_fl.head, b_ctrl_fl.tail = (0.10, 0.0, 0.08), (0.10, -0.18, 0.08)
        b_ctrl_fl.use_deform = False
        bpy.ops.object.mode_set(mode="OBJECT")
        ik_c = ext_arm.pose.bones["Shin_L"].constraints.new("IK")
        ik_c.target, ik_c.subtarget, ik_c.chain_count, ik_c.use_tail = ext_arm, "CTRL_L_foot", 2, True
        body_pb = ext_arm.pose.bones["CTRL_Body"]
        body_inv3 = ext_data.bones["CTRL_Body"].matrix_local.inverted().to_3x3()
        scn_ik.frame_start, scn_ik.frame_end = 1, 12
        for f in range(1, 13):
            scn_ik.frame_set(f)
            t = (f - 1) / 11.0
            body_pb.location = body_inv3 @ Vector((0.0, -0.10 * t, 0.02 * math.sin(math.pi * t)))
            body_pb.keyframe_insert("location", frame=f)
        scn_ik.frame_set(1)
        bpy.context.view_layer.update()

        res_ext = leg_antipop.soften_leg_knee_pop(
            scn_ik, ext_arm, frame_start=1, frame_end=12, legs="LEFT",
            soft_ratio=0.955, max_ratio=0.994, solve_mode="AUTO",
            pelvis_bone="CTRL_Body", left_foot_bone="CTRL_L_foot",
        )
        checks["leg_antipop_external_custom_ik_ok"] = (
            res_ext["rig_mode"] == "EXTERNAL_IK"
            and res_ext["pelvis_bone"] == "CTRL_Body"
            and res_ext["hyperextended_frames_before"] > 0
            and res_ext["hyperextended_frames_after"] == 0
            and res_ext["max_extension_after"] < 0.995
            and res_ext["max_foot_drift_mm"] < 0.5
        )
        details["leg_antipop_ext_ik"] = {k: v for k, v in res_ext.items() if k != "created_action"}

        # SOFT_IK_EFFECTOR mode on an overstretched custom IK rig pulls effector without moving CTRL_Body.
        for f in range(1, 13):
            scn_ik.frame_set(f)
            body_pb.location = body_inv3 @ Vector((0.0, 0.0, 0.03))
            body_pb.keyframe_insert("location", frame=f)
        scn_ik.frame_set(6)
        bpy.context.view_layer.update()
        body_z_before_eff = float((ext_arm.matrix_world @ ext_arm.pose.bones["CTRL_Body"].head).z)
        res_eff = leg_antipop.soften_leg_knee_pop(
            scn_ik, ext_arm, frame_start=1, frame_end=12, legs="LEFT",
            soft_ratio=0.955, max_ratio=0.994, solve_mode="SOFT_IK_EFFECTOR",
            pelvis_bone="CTRL_Body", left_foot_bone="CTRL_L_foot",
        )
        scn_ik.frame_set(6)
        bpy.context.view_layer.update()
        body_z_after_eff = float((ext_arm.matrix_world @ ext_arm.pose.bones["CTRL_Body"].head).z)
        checks["leg_antipop_effector_mode_keeps_pelvis_fixed"] = (
            res_eff["frames_adjusted"] > 0
            and res_eff["hyperextended_frames_after"] == 0
            and abs(body_z_after_eff - body_z_before_eff) < 1e-5
        )
        details["leg_antipop_eff_mode"] = {k: v for k, v in res_eff.items() if k != "created_action"}

        # 8e. Read-only INSPECT & clean no-op create ZERO Actions on an unkeyed rig.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scn_au = bpy.context.scene
        scn_au.frame_start, scn_au.frame_end = 1, 20
        clean_rig = qa_humanoid("CleanRig", ik_names, 1.80, 0.0, clavicles=True, root=True)
        ik_controls.add_ik_controls(clean_rig, limb="LEGS")
        # Bend hips comfortably (-0.08m) without keying -> clean unkeyed rig.
        clean_hips = clean_rig.pose.bones["Hips"]
        clean_inv3 = clean_rig.data.bones["Hips"].matrix_local.inverted().to_3x3()
        clean_hips.location = clean_inv3 @ Vector((0.0, 0.0, -0.08))
        scn_au.frame_set(5, subframe=0.25)
        actions_before = len(bpy.data.actions)
        insp_clean = leg_antipop.inspect_leg_knee_pop(scn_au, clean_rig, frame_start=1, frame_end=15)
        noop_clean = leg_antipop.soften_leg_knee_pop(scn_au, clean_rig, frame_start=1, frame_end=15)
        checks["leg_antipop_inspect_and_noop_create_zero_actions"] = (
            len(bpy.data.actions) == actions_before
            and (clean_rig.animation_data is None or clean_rig.animation_data.action is None)
            and insp_clean["verdict"] == "CLEAN"
            and noop_clean["verdict"] == "CLEAN"
            and noop_clean["frames_adjusted"] == 0
            and noop_clean["max_extension_before"] == noop_clean["max_extension_after"]
            and scn_au.frame_current == 5
            and abs(scn_au.frame_subframe - 0.25) < 1e-4
        )

        # Also verify staged read-only INSPECT via agent_catalog_examples / _run_program.
        clean_hips.location = clean_inv3 @ Vector((0.0, 0.0, 0.03))  # Overextend unkeyed rig.
        bpy.context.view_layer.update()
        clean_h = scene_queries.object_handle(clean_rig)
        clean_r = scene_queries.object_revision(bpy.context.window, clean_rig)
        insp_prog = _run_program(
            bpy.context.window,
            {
                "mode": "APPLY",
                "write_set": [{"handle": clean_h, "revision": clean_r}],
                "operations": [{
                    "kind": "anim_leg_antipop",
                    "target": clean_h,
                    "parameters": {"operation": "INSPECT", "frame_start": 1, "frame_end": 12},
                }],
            },
        )
        insp_rec = (insp_prog.get("operation_results") or [{}])[0]
        checks["leg_antipop_staged_inspect_readonly_ok"] = (
            insp_prog.get("status") == "committed"
            and insp_rec.get("operation") == "INSPECT"
            and insp_rec.get("verdict") == "NEEDS_SOFTENING"
            and insp_rec.get("hyperextended_frames", 0) > 0
            and len(bpy.data.actions) == actions_before
        )

        # 8f. Unkeyed pelvis on sub-range [20..40] of [1..60] keeps exterior 1..19 and 41..60 untouched!
        scn_au.frame_start, scn_au.frame_end = 1, 60
        res_unkeyed_sub = leg_antipop.soften_leg_knee_pop(
            scn_au, clean_rig, frame_start=20, frame_end=40, pin_boundaries=None,
        )
        scn_au.frame_set(5)
        z_f5 = float((clean_rig.matrix_world @ clean_rig.pose.bones["Hips"].head).z)
        scn_au.frame_set(30)
        z_f30 = float((clean_rig.matrix_world @ clean_rig.pose.bones["Hips"].head).z)
        scn_au.frame_set(55)
        z_f55 = float((clean_rig.matrix_world @ clean_rig.pose.bones["Hips"].head).z)
        checks["leg_antipop_unkeyed_subrange_preserves_exterior"] = (
            res_unkeyed_sub["frames_adjusted"] > 0
            and res_unkeyed_sub["pin_start"]
            and res_unkeyed_sub["pin_end"]
            and abs(z_f5 - z_f55) < 1e-5
            and z_f30 < z_f5 - 0.01
        )

        # 8g. Keyed sub-range [20..40] of [1..60]: preserves exterior Bezier curves (<1e-5), cleans fractional 27.3 spike, keeps sparse outer keys.
        clean_rig.animation_data.action = None
        for f, dz in ((1, -0.06), (10, -0.02), (20, -0.03), (30, 0.03), (40, -0.03), (50, -0.02), (60, -0.06)):
            scn_au.frame_set(f)
            clean_hips.location = clean_inv3 @ Vector((0.0, 0.0, dz))
            clean_hips.keyframe_insert("location", frame=f)
        # Inject a fractional subframe spike at 27.3 inside the active span.
        bag_sub = anim_channels.bottom_channelbag(clean_rig)
        dp_h = clean_hips.path_from_id("location")
        fc_y = bag_sub.fcurves.find(dp_h, index=1)
        fc_y.keyframe_points.insert(27.3, float(fc_y.evaluate(27.3)) + 0.25)
        fc_y.update()
        ext_samples_before = [(fr, [bag_sub.fcurves.find(dp_h, index=ax).evaluate(fr) for ax in range(3)])
                              for fr in (1.0, 5.5, 14.25, 19.5, 40.5, 46.75, 55.25, 60.0)]
        res_sub_keyed = leg_antipop.soften_leg_knee_pop(
            scn_au, clean_rig, frame_start=20, frame_end=40, pin_boundaries=None,
        )
        max_ext_err = max(
            abs(bag_sub.fcurves.find(dp_h, index=ax).evaluate(fr) - vals[ax])
            for fr, vals in ext_samples_before
            for ax in range(3)
        )
        frac_left = any(
            abs(kp.co.x - 27.3) < 0.05 for kp in bag_sub.fcurves.find(dp_h, index=1).keyframe_points
        )
        outer_keys_sparse = sum(1 for kp in bag_sub.fcurves.find(dp_h, index=1).keyframe_points if kp.co.x < 19.9) <= 2
        checks["leg_antipop_subrange_exterior_and_subframe_clean"] = (
            res_sub_keyed["frames_adjusted"] > 0
            and max_ext_err < 1e-4
            and not frac_left
            and outer_keys_sparse
        )
        details["subrange_exterior_err"] = round(max_ext_err, 7)

        # 8h. Layered Action refusal on BOTH Card and F3 Operator (no unhandled AnimationError traceback!).
        act_lay = clean_rig.animation_data.action
        lay2 = act_lay.layers.new("UpperOverride")
        st2 = lay2.strips.new(type="KEYFRAME")
        cb2 = st2.channelbag(clean_rig.animation_data.action_slot, ensure=True)
        fc_over = cb2.fcurves.new(dp_h, index=0)
        fc_over.keyframe_points.insert(1, 0.01)
        fc_over.update()
        src_lay = ap_ui._AnimatorSource(None)
        ok_lay, kind_lay, msg_lay, _ = src_lay.apply(
            "soften_knee_pop", None,
            {"frame_range": "SCENE_RANGE", "antipop_threshold": 0.955, "antipop_legs": "BOTH", "antipop_mode": "AUTO"},
        )
        bpy.context.view_layer.objects.active = clean_rig
        clean_rig.select_set(True)
        op_lay_clean_err = False
        try:
            op_lay_res = bpy.ops.angelo.anim_leg_antipop(frame_start=20, frame_end=40)
            op_lay_clean_err = op_lay_res == {"CANCELLED"}
        except RuntimeError as exc:
            op_lay_clean_err = "ACTION_LAYERED" in str(exc) and "Traceback" not in str(exc)
        checks["leg_antipop_layered_action_clean_refusal"] = (
            (not ok_lay) and kind_lay == ap_card.ERROR_KIND and "ACTION_LAYERED" in msg_lay
            and op_lay_clean_err
        )
        act_lay.layers.remove(lay2)

        # 8i. Active F-Curve modifier & Driver refusal BEFORE sampling.
        mod_noise = bag_sub.fcurves.find(dp_h, index=1).modifiers.new("NOISE")
        mod_refused = False
        try:
            leg_antipop.soften_leg_knee_pop(scn_au, clean_rig, frame_start=20, frame_end=40)
        except RefusalError as exc:
            mod_refused = exc.code == "UNSUPPORTED"
        bag_sub.fcurves.find(dp_h, index=1).modifiers.remove(mod_noise)

        drv = clean_rig.driver_add(dp_h, 0)
        drv.driver.expression = "0.0"
        drv_refused = False
        try:
            leg_antipop.soften_leg_knee_pop(scn_au, clean_rig, frame_start=20, frame_end=40)
        except RefusalError as exc:
            drv_refused = exc.code == "UNSUPPORTED"
        clean_rig.driver_remove(dp_h, 0)
        checks["leg_antipop_modifier_and_driver_refused"] = mod_refused and drv_refused

        # 8j. Staged ACTION_SHARED refusal (sibling rig shares the same Action).
        sib = clean_rig.copy()
        sib.data = clean_rig.data.copy()
        scn_au.collection.objects.link(sib)
        sib.animation_data.action = clean_rig.animation_data.action
        sib.animation_data.action_slot = clean_rig.animation_data.action_slot
        bpy.context.view_layer.update()
        sh_h = scene_queries.object_handle(clean_rig)
        sh_r = scene_queries.object_revision(bpy.context.window, clean_rig)
        shared_refused = False
        try:
            sh_res = _run_program(
                bpy.context.window,
                {
                    "mode": "APPLY",
                    "write_set": [{"handle": sh_h, "revision": sh_r}],
                    "operations": [{"kind": "anim_leg_antipop", "target": sh_h, "parameters": {"frame_start": 20, "frame_end": 40}}],
                },
            )
            shared_refused = sh_res.get("status") != "committed"
        except Exception:
            shared_refused = True
        checks["leg_antipop_shared_action_refused"] = shared_refused

        # 8k. MMD hierarchy (全ての親 -> センター -> グルーブ -> [上半身, 下半身 -> 足]) selects グルーブ (no waist split!).
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scn_mmd = bpy.context.scene
        scn_mmd.frame_start, scn_mmd.frame_end = 1, 12
        mmd_data = bpy.data.armatures.new("MMDRig")
        mmd_arm = bpy.data.objects.new("MMDRig", mmd_data)
        scn_mmd.collection.objects.link(mmd_arm)
        bpy.context.view_layer.objects.active = mmd_arm
        mmd_arm.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        ebm = mmd_data.edit_bones
        def _eb(eb, name, h, t, p=None, conn=False):
            b = eb.new(name)
            b.head, b.tail = h, t
            if p is not None:
                b.parent = p
                b.use_connect = conn
            return b
        m_root = _eb(ebm, "全ての親", (0, 0, 0), (0, 0, 0.2))
        m_ctr = _eb(ebm, "センター", (0, 0, 0.7), (0, 0, 0.9), m_root)
        m_grv = _eb(ebm, "グルーブ", (0, 0, 0.72), (0, 0, 0.92), m_ctr)
        m_up = _eb(ebm, "上半身", (0, 0, 0.92), (0, 0, 1.35), m_grv)
        _eb(ebm, "頭", (0, 0, 1.45), (0, 0, 1.65), m_up)
        m_lo = _eb(ebm, "下半身", (0, 0, 0.92), (0, 0, 0.80), m_grv)
        m_lu = _eb(ebm, "左足", (0.10, 0, 0.88), (0.10, -0.01, 0.48), m_lo)
        m_ll = _eb(ebm, "左ひざ", (0.10, -0.01, 0.48), (0.10, 0, 0.08), m_lu, True)
        _eb(ebm, "左足首", (0.10, 0, 0.08), (0.10, -0.15, 0.08), m_ll, True)
        m_ru = _eb(ebm, "右足", (-0.10, 0, 0.88), (-0.10, -0.01, 0.48), m_lo)
        m_rl = _eb(ebm, "右ひざ", (-0.10, -0.01, 0.48), (-0.10, 0, 0.08), m_ru, True)
        _eb(ebm, "右足首", (-0.10, 0, 0.08), (-0.10, -0.15, 0.08), m_rl, True)
        _eb(ebm, "左足ＩＫ", (0.10, 0, 0.08), (0.10, 0.15, 0.08), m_root)
        _eb(ebm, "右足ＩＫ", (-0.10, 0, 0.08), (-0.10, 0.15, 0.08), m_root)
        bpy.ops.object.mode_set(mode="OBJECT")
        for shin_n, ik_n in (("左ひざ", "左足ＩＫ"), ("右ひざ", "右足ＩＫ")):
            c = mmd_arm.pose.bones[shin_n].constraints.new("IK")
            c.target, c.subtarget, c.chain_count, c.use_tail = mmd_arm, ik_n, 2, True
        grv_pb = mmd_arm.pose.bones["グルーブ"]
        grv_inv3 = mmd_data.bones["グルーブ"].matrix_local.inverted().to_3x3()
        for f in range(1, 13):
            scn_mmd.frame_set(f)
            grv_pb.location = grv_inv3 @ Vector((0.0, 0.0, 0.03 * math.sin(math.pi * (f - 1) / 11.0)))
            grv_pb.keyframe_insert("location", frame=f)
        scn_mmd.frame_set(6)
        up_z_before = float((mmd_arm.matrix_world @ mmd_arm.pose.bones["上半身"].head).z)
        lo_z_before = float((mmd_arm.matrix_world @ mmd_arm.pose.bones["下半身"].head).z)
        res_mmd = leg_antipop.soften_leg_knee_pop(scn_mmd, mmd_arm, frame_start=1, frame_end=12)
        scn_mmd.frame_set(6)
        up_z_after = float((mmd_arm.matrix_world @ mmd_arm.pose.bones["上半身"].head).z)
        lo_z_after = float((mmd_arm.matrix_world @ mmd_arm.pose.bones["下半身"].head).z)
        checks["leg_antipop_mmd_moves_groove_without_waist_split"] = (
            res_mmd["pelvis_bone"] in ("グルーブ", "センター")
            and res_mmd["pelvis_bone"] != "下半身"
            and res_mmd["hyperextended_frames_after"] == 0
            and abs((up_z_after - up_z_before) - (lo_z_after - lo_z_before)) < 1e-4
            and (up_z_after - up_z_before) < -0.01
        )
        # Also verify explicit walk-up when Hips role resolves directly to 下半身 (no センター bone).
        bpy.context.view_layer.objects.active = mmd_arm
        bpy.ops.object.mode_set(mode="EDIT")
        mmd_data.edit_bones["グルーブ"].parent = mmd_data.edit_bones["全ての親"]
        mmd_data.edit_bones.remove(mmd_data.edit_bones["センター"])
        bpy.ops.object.mode_set(mode="OBJECT")
        insp_mmd_grv = leg_antipop.inspect_leg_knee_pop(scn_mmd, mmd_arm, frame_start=1, frame_end=12)
        checks["leg_antipop_mmd_walks_past_lowerbody_to_groove"] = insp_mmd_grv["pelvis_bone"] == "グルーブ"
        details["mmd_antipop"] = {"pelvis": res_mmd["pelvis_bone"], "walk_pelvis": insp_mmd_grv["pelvis_bone"], "up_dz": round(up_z_after - up_z_before, 4), "lo_dz": round(lo_z_after - lo_z_before, 4)}

        # 8l. Rigify-style hidden MCH- bones + sole-pivoted foot_ik + rotation-constrained pelvis + pose-scaled rig.
        rigi_data = bpy.data.armatures.new("RigifyStyleRig")
        rigi_arm = bpy.data.objects.new("RigifyStyleRig", rigi_data)
        scn_mmd.collection.objects.link(rigi_arm)
        bpy.context.view_layer.objects.active = rigi_arm
        rigi_arm.select_set(True)
        mmd_arm.select_set(False)
        bpy.ops.object.mode_set(mode="EDIT")
        ebr = rigi_data.edit_bones
        r_root = _eb(ebr, "root", (0, 0, 0), (0, 0, 0.25))
        r_torso = _eb(ebr, "torso", (0, 0, 0.90), (0, 0, 1.10), r_root)
        r_chest = _eb(ebr, "chest", (0, 0, 1.10), (0, 0, 1.40), r_torso)
        _eb(ebr, "head", (0, 0, 1.45), (0, 0, 1.68), r_chest)
        r_hips = _eb(ebr, "hips", (0, 0, 0.90), (0, 0, 0.80), r_torso)
        r_mch_sp = _eb(ebr, "MCH-spine.000", (0, 0, 0.90), (0, 0, 1.00), r_hips)
        r_def_sp = _eb(ebr, "DEF-spine", (0, 0, 0.90), (0, 0, 1.00), r_mch_sp)
        r_ul = _eb(ebr, "DEF-thigh.L", (0.10, 0, 0.88), (0.10, -0.01, 0.48), r_def_sp)
        r_ll = _eb(ebr, "DEF-shin.L", (0.10, -0.01, 0.48), (0.10, 0, 0.08), r_ul, True)
        _eb(ebr, "DEF-foot.L", (0.10, 0, 0.08), (0.10, -0.18, 0.08), r_ll, True)
        # Sole-pivoted foot_ik.L (head at z=0.0, ankle target MCH child at z=0.08).
        r_fik = _eb(ebr, "foot_ik.L", (0.10, 0, 0.0), (0.10, -0.18, 0.0), r_root)
        _eb(ebr, "MCH-thigh_ik_target.L", (0.10, 0, 0.08), (0.10, 0, 0.16), r_fik)
        bpy.ops.object.mode_set(mode="OBJECT")
        rigi_data.bones["MCH-spine.000"].hide = True
        rigi_data.bones["MCH-thigh_ik_target.L"].hide = True
        c_rik = rigi_arm.pose.bones["DEF-shin.L"].constraints.new("IK")
        c_rik.target, c_rik.subtarget, c_rik.chain_count, c_rik.use_tail = rigi_arm, "MCH-thigh_ik_target.L", 2, True
        # Add a COPY_ROTATION constraint on torso (tests _pose_and_inv rotation-constraint fix!).
        rot_tgt = bpy.data.objects.new("RotTarget", None)
        scn_mmd.collection.objects.link(rot_tgt)
        rot_tgt.rotation_euler = Euler((0.0, 0.0, 1.2), "XYZ")
        c_rot = rigi_arm.pose.bones["torso"].constraints.new("COPY_ROTATION")
        c_rot.target = rot_tgt
        t_pb = rigi_arm.pose.bones["torso"]
        t_inv3 = rigi_data.bones["torso"].matrix_local.inverted().to_3x3()
        for f in range(1, 13):
            scn_mmd.frame_set(f)
            t_pb.location = t_inv3 @ Vector((0.0, 0.0, 0.03))
            t_pb.keyframe_insert("location", frame=f)
        scn_mmd.frame_set(6)
        tx_before = float((rigi_arm.matrix_world @ t_pb.head).x)
        ty_before = float((rigi_arm.matrix_world @ t_pb.head).y)
        res_rigi = leg_antipop.soften_leg_knee_pop(
            scn_mmd, rigi_arm, frame_start=1, frame_end=12, legs="LEFT", left_foot_bone="foot_ik.L",
        )
        scn_mmd.frame_set(6)
        tx_after = float((rigi_arm.matrix_world @ t_pb.head).x)
        ty_after = float((rigi_arm.matrix_world @ t_pb.head).y)
        checks["leg_antipop_rigify_sole_pivot_and_rot_constraint"] = (
            res_rigi["pelvis_bone"] == "torso"
            and res_rigi["legs_resolved"]["Left"]["effector"] == "foot_ik.L"
            and res_rigi["legs_resolved"]["Left"]["end"] == "DEF-foot.L"
            and res_rigi["hyperextended_frames_after"] == 0
            and abs(tx_after - tx_before) < 1e-3
            and abs(ty_after - ty_before) < 1e-3
        )

        # Pose-scaled rig (root.scale = 1.15) with bent knees must NOT falsely trigger hyperextension.
        rigi_arm.pose.bones["root"].scale = (1.15, 1.15, 1.15)
        for f in range(1, 13):
            scn_mmd.frame_set(f)
            t_pb.location = t_inv3 @ Vector((0.0, 0.0, -0.09))
            t_pb.keyframe_insert("location", frame=f)
        insp_scaled = leg_antipop.inspect_leg_knee_pop(
            scn_mmd, rigi_arm, frame_start=1, frame_end=12, legs="LEFT", left_foot_bone="foot_ik.L",
        )
        checks["leg_antipop_pose_scaled_rig_accurate"] = (
            insp_scaled["verdict"] == "CLEAN" and insp_scaled["max_extension_ratio"] < 0.94
        )

        # 8m. Pure FK rig with airborne kicking right leg + intermediate thigh twist bone + unselected planted FK leg.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scn_fk2 = bpy.context.scene
        scn_fk2.frame_start, scn_fk2.frame_end = 1, 15
        fk2_rig = qa_humanoid("FKAirTwistRig", ik_names, 1.80, 0.0, clavicles=True, root=True)
        bpy.ops.mesh.primitive_cube_add(size=0.3, location=(0.0, 0.0, 1.0))
        fk2_mesh = bpy.context.active_object
        fk2_mesh.name = "FKAirTwistMesh"
        fk2_mod = fk2_mesh.modifiers.new("Armature", "ARMATURE")
        fk2_mod.object = fk2_rig
        # Insert an intermediate ThighTwist.L bone between Thigh.L and Shin.L.
        bpy.context.view_layer.objects.active = fk2_rig
        fk2_rig.select_set(True)
        fk2_mesh.select_set(False)
        bpy.ops.object.mode_set(mode="EDIT")
        eb_fk2 = fk2_rig.data.edit_bones
        u_eb = eb_fk2["Thigh.L"]
        l_eb = eb_fk2["Shin.L"]
        tw = eb_fk2.new("ThighTwist.L")
        tw.head = u_eb.head.lerp(l_eb.head, 0.5)
        tw.tail = l_eb.head.copy()
        tw.parent = u_eb
        tw.use_connect = False
        l_eb.parent = tw
        l_eb.use_connect = False
        bpy.ops.object.mode_set(mode="OBJECT")

        h_pb = fk2_rig.pose.bones["Hips"]
        ru_pb = fk2_rig.pose.bones["Thigh.R"]
        tw_pb = fk2_rig.pose.bones["ThighTwist.L"]
        h_inv3 = fk2_rig.data.bones["Hips"].matrix_local.inverted().to_3x3()
        for f in range(1, 16):
            scn_fk2.frame_set(f)
            t = (f - 1) / 14.0
            h_pb.location = h_inv3 @ Vector((0.0, 0.0, 0.02 * math.sin(math.pi * t)))
            h_pb.keyframe_insert("location", frame=f)
            # Kick Right leg high in the air at mid-range (frames 5..11).
            ru_pb.rotation_mode = "XYZ"
            ru_pb.rotation_euler = Euler((-1.15 * math.sin(math.pi * t), 0.0, 0.0), "XYZ")
            ru_pb.keyframe_insert("rotation_euler", frame=f)
            # Animate twist bone smoothly (so frame_end != frame 8!).
            tw_pb.rotation_mode = "XYZ"
            tw_pb.rotation_euler = Euler((0.0, 0.4 * t, 0.0), "XYZ")
            tw_pb.keyframe_insert("rotation_euler", frame=f)
        scn_fk2.frame_set(8)
        r_foot_air_before = (fk2_rig.matrix_world @ fk2_rig.pose.bones["Foot.R"].head).copy()
        h_before = (fk2_rig.matrix_world @ h_pb.head).copy()
        res_fk_air = leg_antipop.soften_leg_knee_pop(
            scn_fk2, fk2_rig, frame_start=1, frame_end=15, legs="BOTH", contact_mode="GROUNDED",
        )
        scn_fk2.frame_set(8)
        r_foot_air_after = (fk2_rig.matrix_world @ fk2_rig.pose.bones["Foot.R"].head).copy()
        h_after = (fk2_rig.matrix_world @ h_pb.head).copy()
        hip_drop_z = h_after.z - h_before.z
        air_foot_dz = r_foot_air_after.z - r_foot_air_before.z
        # Airborne right foot moves with hips (~hip_drop_z), while planted left foot stays locked!
        checks["leg_antipop_fk_airborne_not_pinned_and_twist_preserved"] = (
            res_fk_air["frames_adjusted"] > 0
            and res_fk_air["max_foot_drift_mm"] < 2.5
            and hip_drop_z < -0.01
            and abs(air_foot_dz - hip_drop_z) < 0.006
        )
        details["fk_air_twist"] = {
            "hip_drop_z": round(hip_drop_z, 4),
            "air_foot_dz": round(air_foot_dz, 4),
            "foot_drift_mm": res_fk_air["max_foot_drift_mm"],
        }

        # Single-leg LEFT scope on 2-foot-planted FK rig STILL preserves unselected planted Right foot!
        for f in range(1, 16):
            scn_fk2.frame_set(f)
            ru_pb.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
            ru_pb.keyframe_insert("rotation_euler", frame=f)
            h_pb.location = h_inv3 @ Vector((0.0, 0.0, 0.015 * math.sin(math.pi * (f - 1) / 14.0)))
            h_pb.keyframe_insert("location", frame=f)
        scn_fk2.frame_set(8)
        r_planted_before = (fk2_rig.matrix_world @ fk2_rig.pose.bones["Foot.R"].head).copy()
        res_fk_left_only = leg_antipop.soften_leg_knee_pop(
            scn_fk2, fk2_rig, frame_start=1, frame_end=15, legs="LEFT",
        )
        scn_fk2.frame_set(8)
        r_planted_after = (fk2_rig.matrix_world @ fk2_rig.pose.bones["Foot.R"].head).copy()
        checks["leg_antipop_fk_single_leg_protects_other_foot"] = (
            res_fk_left_only["frames_adjusted"] > 0
            and (r_planted_after - r_planted_before).length * 1000.0 < 2.5
        )

        # Card Check Knees + Jump to Worst + F3 operator when selecting the skinned MESH (not armature)!
        bpy.context.view_layer.objects.active = fk2_mesh
        fk2_mesh.select_set(True)
        fk2_rig.select_set(False)
        src_card = ap_ui._AnimatorSource(None)
        card_inst = ap_card.AnimatorPackCard(src_card)
        src_card.card = card_inst
        ok_chk, _k_chk, _t_chk, _ = src_card.apply(
            "check_knee_pop", None,
            {"frame_range": "SCENE_RANGE", "antipop_threshold": 0.955, "antipop_legs": "BOTH"},
        )
        ok_jmp, _k_jmp, _t_jmp, _ = src_card.apply("antipop_jump_worst", None, {})
        op_mesh_poll = bpy.ops.angelo.anim_leg_antipop.poll()
        op_mesh_res = bpy.ops.angelo.anim_leg_antipop(frame_start=1, frame_end=15)
        checks["leg_antipop_card_check_jump_and_mesh_operator"] = (
            ok_chk and ok_jmp and op_mesh_poll and op_mesh_res == {"FINISHED"}
        )

        # 8n. 500-frame IK runtime timing check (must be fast: no redundant vl.update, sparse verify).
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scn_perf = bpy.context.scene
        scn_perf.frame_start, scn_perf.frame_end = 1, 500
        perf_rig = qa_humanoid("PerfRig", ik_names, 1.80, 0.0, clavicles=True, root=True)
        ik_controls.add_ik_controls(perf_rig, limb="LEGS")
        p_hips = perf_rig.pose.bones["Hips"]
        p_inv3 = perf_rig.data.bones["Hips"].matrix_local.inverted().to_3x3()
        for f, dz in ((1, -0.05), (240, -0.05), (255, 0.03), (270, -0.05), (500, -0.05)):
            scn_perf.frame_set(f)
            p_hips.location = p_inv3 @ Vector((0.0, 0.0, dz))
            p_hips.keyframe_insert("location", frame=f)
        t0 = time.perf_counter()
        res_perf = leg_antipop.soften_leg_knee_pop(scn_perf, perf_rig, frame_start=1, frame_end=500)
        elapsed_500 = time.perf_counter() - t0
        checks["leg_antipop_500_frames_fast_and_sparse"] = (
            res_perf["frames_adjusted"] > 0
            and res_perf["frames_adjusted"] < 80
            and res_perf["hyperextended_frames_after"] == 0
            and elapsed_500 < 5.0
        )
        details["perf_500_s"] = round(elapsed_500, 3)

        # 8o. Angelo v3.0.0 Animo-parity+ Pro Animator Suite (real Blender 5.3.1 end-to-end):
        #     17 Sliders (bones + shape keys + stagger), Camera-Space Switch & Arcs, Temp Pivot,
        #     World-Space Xform, Global Offset (WORLD/LOCAL/CAMERA + falloff), 3D Spline Repathing
        #     with IK-follower sync, Full-Range Mirror Animation (+ half-cycle flip), Selection Sets.
        scn_pro, arm_pro, prop_pro, mesh_pro = _build_animated_rig_fixture()
        # Add a bilateral Right hand & tail chain + camera + mesh shape key animation.
        bpy.context.view_layer.objects.active = arm_pro
        arm_pro.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        eb = arm_pro.data.edit_bones
        hr = eb.new("Hand.R")
        hr.head, hr.tail = (-0.55, 0, 1.15), (-0.68, 0, 1.15)
        t1 = eb.new("Tail.001")
        t1.head, t1.tail, t1.parent = (0, 0.1, 0.8), (0, 0.3, 0.8), eb["Root"]
        t2 = eb.new("Tail.002")
        t2.head, t2.tail, t2.parent = (0, 0.3, 0.8), (0, 0.5, 0.8), t1
        bpy.ops.object.mode_set(mode="OBJECT")

        for bn in ("Tail.001", "Tail.002", "Root"):
            pb = arm_pro.pose.bones[bn]
            pb.rotation_mode = "XYZ"
            for f in (1, 4, 8, 12):
                scn_pro.frame_set(f)
                frac = (f - 1) / 11.0
                if bn == "Root":
                    pb.location = (0.0, 2.0 * frac, 0.08 * math.sin(math.pi * frac))
                else:
                    pb.rotation_euler = Euler((0.0, 0.0, 0.8 * math.sin(math.pi * frac)), "XYZ")
                pb.keyframe_insert("location", frame=f)
                pb.keyframe_insert("rotation_euler", frame=f)

        # Animated active camera for CAMERA space switch, CAMERA arcs, and CAMERA global offset.
        cam_data = bpy.data.cameras.new("ShotCam")
        cam_obj = bpy.data.objects.new("ShotCam", cam_data)
        scn_pro.collection.objects.link(cam_obj)
        scn_pro.camera = cam_obj
        for f in (1, 12):
            scn_pro.frame_set(f)
            cam_obj.location = (0.0 + 0.5 * (f == 12), -3.5, 1.4)
            cam_obj.rotation_euler = Euler((math.radians(82.0), 0.0, math.radians(10.0 if f == 12 else 0.0)), "XYZ")
            cam_obj.keyframe_insert("location", frame=f)
            cam_obj.keyframe_insert("rotation_euler", frame=f)

        # Animated shape key on mesh_pro for Shape-Key Animation Sliders test.
        mesh_pro.shape_key_add(name="Basis", from_mix=False)
        sk_smile = mesh_pro.shape_key_add(name="Smile", from_mix=False)
        for f, val in ((1, 0.0), (6, 1.0), (12, 0.0)):
            scn_pro.frame_set(f)
            sk_smile.value = val
            sk_smile.keyframe_insert("value", frame=f)

        # (a) Animation Sliders: Smooth/Harsh + Hierarchy Stagger + Shape Key support + staged anim_sliders.
        res_stagger = sl.apply_anim_slider(
            scn_pro, arm_pro, mode="TIME_OFFSET_STAGGER", factor=0.2,
            bone_names=["Tail.002", "Tail.001"], only_selected_bones=False, use_selected_keys=False,
            view_layer=bpy.context.view_layer,
        )
        res_sk = sl.apply_anim_slider(
            scn_pro, mesh_pro, mode="BLEND_DEFAULT", factor=0.5,
            frame_start=6, frame_end=6, include_shape_keys=True, use_selected_keys=False,
            view_layer=bpy.context.view_layer,
        )
        scn_pro.frame_set(6)
        bpy.context.view_layer.update()
        checks["sliders_stagger_and_shape_keys"] = (
            res_stagger["curves_modified"] > 0
            and res_sk["curves_modified"] >= 1
            and abs(float(sk_smile.value) - 0.5) < 0.05
        )
        # Staged agent anim_sliders op (TWEEN + WAVE_NOISE) + docked header toggle.
        arm_h = scene_queries.object_handle(arm_pro)
        arm_r = scene_queries.object_revision(bpy.context.window, arm_pro)
        sl_prog = _run_program(
            bpy.context.window,
            {
                "mode": "APPLY",
                "write_set": [{"handle": arm_h, "revision": arm_r}],
                "operations": [{
                    "kind": "anim_sliders",
                    "target": arm_h,
                    "parameters": {"mode": "WAVE_NOISE", "factor": 0.3, "bone_names": ["Chest"], "seed": 3},
                }],
            },
        )
        tog_before = sl._BAR_STATE["expanded"]
        bpy.ops.angelo.anim_sliders_toggle()
        tog_after = sl._BAR_STATE["expanded"]
        bpy.ops.angelo.anim_sliders_toggle()
        checks["sliders_staged_agent_and_header_toggle"] = (
            sl_prog.get("status") == "committed" and (tog_after != tog_before)
        )

        # (b) Camera-Space Zero-Pop Space Switch (< 0.1 mm pop even with moving camera!) + Camera-Space Arcs + Live Refresh.
        res_cam_sw = sw.zero_pop_space_switch(
            scn_pro, arm_pro, "Hand.L", space_type="CAMERA",
            frame_start=1, frame_end=12, view_layer=bpy.context.view_layer,
        )
        cam_trail = tg.sample_bone_motion_trail(
            scn_pro, arm_pro, bone_name="Hand.L", frame_start=1, frame_end=12,
            space="CAMERA", view_layer=bpy.context.view_layer,
        )
        tg.enable_live_trail_refresh(arm_pro.name, bone_name="Hand.L", frame_start=1, frame_end=12, space="CAMERA")
        live_was_on = tg.live_trail_enabled()
        tg.clear_ghost_overlay()
        checks["camera_space_switch_and_camera_arcs"] = (
            res_cam_sw["max_pop_mm"] < 0.1
            and cam_trail["space"] == "CAMERA"
            and len(cam_trail["trail_colors"]) == len(cam_trail["trail_lines"])
            and len(cam_trail["trail_beads"]) > 0
            and live_was_on
            and not tg.live_trail_enabled()
        )
        # Switch Hand.L back to WORLD for clean subsequent tests.
        sw.zero_pop_space_switch(scn_pro, arm_pro, "Hand.L", space_type="WORLD", frame_start=1, frame_end=12, view_layer=bpy.context.view_layer)
        # Staged CAMERA-space GLOBAL_OFFSET + anim_space_switch without declaring ShotCam in read_set
        # must resolve live scene camera cleanly, bind live CHILD_OF to cam_obj, and leak zero temp cameras.
        cam_count_before = sum(1 for o in bpy.data.objects if o.type == "CAMERA")
        arm_r = scene_queries.object_revision(bpy.context.window, arm_pro)
        cam_prog = _run_program(
            bpy.context.window,
            {
                "mode": "APPLY",
                "write_set": [{"handle": arm_h, "revision": arm_r}],
                "operations": [
                    {
                        "kind": "anim_motion_tools",
                        "target": arm_h,
                        "parameters": {
                            "operation": "GLOBAL_OFFSET",
                            "offset_space": "CAMERA",
                            "bone_names": ["Chest"],
                            "delta_location": [0.15, 0.0, 0.05],
                            "frame_start": 1,
                            "frame_end": 12,
                        },
                    },
                    {
                        "kind": "anim_space_switch",
                        "target": arm_h,
                        "parameters": {
                            "bone_name": "Hand.L",
                            "space_type": "CAMERA",
                            "frame_start": 1,
                            "frame_end": 12,
                        },
                    },
                ],
            },
        )
        cam_res = cam_prog["operation_results"][1] if len(cam_prog.get("operation_results", [])) > 1 else {}
        cam_con_name = cam_res.get("constraint_name") or sw.space_constraint_name("CAMERA", target_name=cam_obj.name)
        cam_con = arm_pro.pose.bones["Hand.L"].constraints.get(cam_con_name)
        cam_count_after = sum(1 for o in bpy.data.objects if o.type == "CAMERA")
        checks["staged_camera_space_without_read_set"] = (
            cam_prog.get("status") == "committed"
            and cam_con is not None
            and cam_con.target == cam_obj
            and cam_count_after == cam_count_before
        )
        sw.zero_pop_space_switch(scn_pro, arm_pro, "Hand.L", space_type="WORLD", frame_start=1, frame_end=12, view_layer=bpy.context.view_layer)

        # (c) Temporary Pivot Tools: interactive locator create->rotate->bake + direct parametric staged TEMP_PIVOT.
        piv_create = px.create_temp_pivot(scn_pro, arm_pro, bone_name="Hand.L", pivot_xyz=(0.55, 0.0, 0.0), view_layer=bpy.context.view_layer)
        piv_obj = bpy.data.objects.get(piv_create["pivot_object"])
        piv_obj.rotation_euler = Euler((0.0, 0.0, math.radians(30.0)), "XYZ")
        piv_bake = px.bake_temp_pivot(scn_pro, piv_obj, frame_start=1, frame_end=12, cleanup=True, view_layer=bpy.context.view_layer)
        arm_r = scene_queries.object_revision(bpy.context.window, arm_pro)
        piv_prog = _run_program(
            bpy.context.window,
            {
                "mode": "APPLY",
                "write_set": [{"handle": arm_h, "revision": arm_r}],
                "operations": [{
                    "kind": "anim_motion_tools",
                    "target": arm_h,
                    "parameters": {
                        "operation": "TEMP_PIVOT",
                        "bone_name": "Hand.L",
                        "pivot_xyz": [0.55, 0.0, 0.0],
                        "delta_rotation_deg": [0.0, 0.0, -30.0],
                        "frame_start": 1,
                        "frame_end": 12,
                        "falloff_frames": 2,
                    },
                }],
            },
        )
        checks["temp_pivot_interactive_and_staged"] = (
            piv_bake["max_err_mm"] < 0.1
            and piv_bake["cleaned_up"]
            and bpy.data.objects.get(piv_create["pivot_object"]) is None
            and piv_prog.get("status") == "committed"
        )

        # (d) World-Space Xform: Copy/Paste, Hold/Pin World (< 0.1 mm drift), and Source->Target Transfer.
        scn_pro.frame_set(1)
        bpy.context.view_layer.update()
        px.xform_copy(scn_pro, arm_pro, bone_name="Hand.L", view_layer=bpy.context.view_layer)
        res_hold = px.xform_hold_world(
            scn_pro, arm_pro, bone_name="Hand.L", frame_start=1, frame_end=8,
            reference_frame=1, falloff_frames=0, view_layer=bpy.context.view_layer,
        )
        res_xfer = px.xform_transfer_world(
            scn_pro, prop_pro, arm_pro, target_bone="Hand.R",
            frame_start=1, frame_end=12, view_layer=bpy.context.view_layer,
        )
        px.clear_xform_clipboard()
        checks["world_xform_hold_and_transfer"] = (
            res_hold["max_drift_mm"] < 0.1
            and res_xfer["max_err_mm"] < 0.1
            and res_xfer["frames_transferred"] == 12
        )

        # (e) Global Offset (WORLD + LOCAL sparse-key preservation + falloff).
        scn_pro.frame_set(6)
        bpy.context.view_layer.update()
        chest_z_before = (arm_pro.matrix_world @ arm_pro.pose.bones["Chest"].matrix).translation.z
        res_goff = ro.apply_global_offset(
            scn_pro, arm_pro, bone_names=["Chest"], delta_location=(0.0, 0.0, 0.35),
            space="WORLD", frame_start=1, frame_end=12, falloff_frames=2, view_layer=bpy.context.view_layer,
        )
        scn_pro.frame_set(6)
        bpy.context.view_layer.update()
        chest_z_after = (arm_pro.matrix_world @ arm_pro.pose.bones["Chest"].matrix).translation.z
        res_goff_loc = ro.apply_global_offset(
            scn_pro, arm_pro, bone_names=["Tail.001"], delta_location=(0.0, 0.0, 0.10),
            space="LOCAL", frame_start=1, frame_end=12, preserve_sparse_keys=True, view_layer=bpy.context.view_layer,
        )
        checks["global_offset_world_and_local_sparse"] = (
            res_goff["frames_modified"] == 12
            and abs((chest_z_after - chest_z_before) - 0.35) < 0.02
            and res_goff_loc["sparse_preserved"]
        )

        # (f) 3D Spline Animation Repathing with arc-length speed preservation + IK-follower sync!
        ext_res = ro.extract_animation_path(scn_pro, arm_pro, bone_name="Root", frame_start=1, frame_end=12, knot_count=5, view_layer=bpy.context.view_layer)
        rp_curve = bpy.data.objects.get(ext_res["curve_object"])
        # Bend the second half of the NURBS curve +1.5 m along +X to test corner turning & IK follower sync.
        pts_sp = rp_curve.data.splines[0].points
        pts_sp[-2].co = (0.8, 1.5, 0.0, 1.0)
        pts_sp[-1].co = (1.6, 1.5, 0.0, 1.0)
        bpy.context.view_layer.update()
        rp_res = ro.apply_animation_repath(
            scn_pro, arm_pro, rp_curve, bone_name="Root",
            sync_ik_followers=True, frame_start=1, frame_end=12,
            align_heading=True, preserve_speed=True, bank_strength=0.25,
            cleanup_curve=True, view_layer=bpy.context.view_layer,
        )
        scn_pro.frame_set(12)
        bpy.context.view_layer.update()
        root_end_x = (arm_pro.matrix_world @ arm_pro.pose.bones["Root"].matrix).translation.x
        hand_end_x = (arm_pro.matrix_world @ arm_pro.pose.bones["Hand.L"].matrix).translation.x
        checks["animation_repath_bends_root_and_syncs_ik_followers"] = (
            rp_res["frames_repathed"] == 12
            and rp_res["end_err_mm"] < 0.5
            and "Hand.L" in rp_res["synced_followers"]
            and root_end_x > 0.6
            and hand_end_x > 0.6
        )

        # (g) Full-Range Mirror Animation (L->R + half-cycle phase flip).
        mir_res = ro.mirror_animation_range(
            scn_pro, arm_pro, mode="MIRROR_L_TO_R", frame_start=1, frame_end=12,
            cycle_half_offset=True, view_layer=bpy.context.view_layer,
        )
        checks["mirror_animation_full_range_and_half_cycle"] = (
            mir_res["bones_mirrored"] >= 1 and mir_res["frames_mirrored"] == 12 and mir_res["cycle_half_offset"]
        )

        # (h) Persistent Custom Selection Sets (Auto-Humanoid, Save, Select/Add/Toggle, Key, Reset, Staged Inspect, Delete).
        ss_auto = ssets.auto_create_humanoid_sets(arm_pro)
        ss_save = ssets.save_selection_set(arm_pro, "HeroHands", bones=["Hand.L", "Hand.R"], color="TEAL")
        ss_sel = ssets.select_selection_set(arm_pro, "HeroHands", mode="REPLACE")
        ss_key = ssets.key_selection_set(scn_pro, arm_pro, "HeroHands", frame=1)
        ss_rst = ssets.reset_selection_set(arm_pro, "HeroHands", view_layer=bpy.context.view_layer)
        arm_r = scene_queries.object_revision(bpy.context.window, arm_pro)
        ss_insp = _run_program(
            bpy.context.window,
            {
                "mode": "PREVIEW",
                "write_set": [{"handle": arm_h, "revision": arm_r}],
                "operations": [{
                    "kind": "anim_motion_tools",
                    "target": arm_h,
                    "parameters": {"operation": "SELECTION_SET_INSPECT"},
                }],
            },
        )
        ss_del = ssets.delete_selection_set(arm_pro, "HeroHands")
        checks["selection_sets_full_lifecycle"] = (
            len(ss_auto["created_sets"]) >= 3
            and ss_save["bone_count"] == 2
            and ss_sel["selected_count"] == 2
            and ss_key["keyed_count"] == 2
            and ss_rst["reset_count"] == 2
            and ss_insp.get("status") == "preview"
            and ss_insp["operation_results"][0]["set_count"] >= 4
            and "HeroHands" not in ssets.read_selection_sets(arm_pro)
            and ss_del["set_name"] == "HeroHands"
        )

        # (i) 3D Bezier Handles, Physical m/s Badges, Faces/Points Speed Ghosts, 30 Ease Presets,
        #     Shape-Locked Re-Timing, Even Speed & Face Travel Direction (+ Restore & Staged Ops)!
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scn_lp = bpy.context.scene
        scn_lp.frame_start = 1
        scn_lp.frame_end = 25
        scn_lp.render.fps = 24
        scn_lp.render.fps_base = 1.0

        bpy.ops.mesh.primitive_uv_sphere_add(segments=10, ring_count=6, radius=0.25, location=(0.0, 0.0, 0.0))
        ball = bpy.context.active_object
        ball.name = "BounceBall"
        ball.rotation_mode = "XYZ"
        # Curved L-turn bounce arc across 3 Bezier keyframes (1 -> 13 -> 25)
        for f, loc, rot in (
            (1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
            (13, (1.5, 1.0, 2.0), (0.1, 0.0, 0.2)),
            (25, (3.0, 3.0, 0.0), (0.0, 0.0, 0.4)),
        ):
            scn_lp.frame_set(f)
            ball.location = loc
            ball.rotation_euler = Euler(rot, "XYZ")
            ball.keyframe_insert("location", frame=f)
            ball.keyframe_insert("rotation_euler", frame=f)
        bpy.context.view_layer.update()

        # i1. Sample trail: m/s speeds, speed labels, and 3D Bezier handles + direct 3D handle drag!
        tr0 = tg.sample_bone_motion_trail(scn_lp, ball, frame_start=1, frame_end=25)
        h_right_1 = next((h for h in tr0["trail_handles"] if h["frame"] == 1 and h["side"] == "RIGHT"), None)
        scn_lp.frame_set(7)
        bpy.context.view_layer.update()
        mid_z_before = float(ball.matrix_world.translation.z)
        h_nudge = tg.nudge_motion_trail_bezier_handle(
            scn_lp, ball, frame=1, side="RIGHT", delta_world_xyz=(0.0, 0.0, 0.60), view_layer=bpy.context.view_layer,
        )
        scn_lp.frame_set(7)
        bpy.context.view_layer.update()
        mid_z_after = float(ball.matrix_world.translation.z)
        h_err_mm = (
            (Vector(h_nudge["new_handle_world_pos"]) - (Vector(h_right_1["handle_pos"]) + Vector((0.0, 0.0, 0.60)))).length
            * 1000.0
        ) if h_right_1 is not None else 999.0
        checks["motion_trail_bezier_handles_and_mps_badges"] = (
            len(tr0["speeds_mps"]) == 25
            and tr0["speed_stats"]["max_mps"] > 0.5
            and len(tr0["speed_labels"]) >= 3
            and h_right_1 is not None
            and len(tr0["trail_handle_points"]) >= 3
            and h_err_mm < 0.2
            and mid_z_after > mid_z_before + 0.15
        )
        details["bezier_handle_nudge_err_mm"] = round(h_err_mm, 5)

        # i2. Speed Ghosts: FACES, POINTS, BOTH, range every-2, color_by_speed & 2D/3D overlay teardown!
        rng_frames = tg.resolve_ghost_frame_list(scn_lp, 1, 25, step=2, use_range=True)
        g_faces = tg.capture_mesh_ghosts(scn_lp, ball, frames=rng_frames, ghost_mode="FACES", color_by_speed=True)
        g_pts = tg.capture_mesh_ghosts(scn_lp, ball, frames=rng_frames, ghost_mode="POINTS", color_by_speed=True)
        g_both = tg.capture_mesh_ghosts(scn_lp, ball, frames=[1, 13, 25], ghost_mode="BOTH", color_by_speed=True)
        tg.install_ghost_overlay(
            past_lines=g_both["past_lines"],
            future_lines=g_both["future_lines"],
            ghost_colored_lines=g_both["ghost_colored_lines"],
            ghost_line_colors=g_both["ghost_line_colors"],
            ghost_tris=g_faces["ghost_tris"],
            ghost_tri_colors=g_faces["ghost_tri_colors"],
            ghost_points=g_pts["ghost_points"],
            ghost_point_colors=g_pts["ghost_point_colors"],
            speed_labels=g_faces["speed_labels"],
        )
        overlay_on = tg.overlay_active() and tg._OVERLAY["handler_2d"] is not None
        tg.clear_ghost_overlay()
        overlay_off = (not tg.overlay_active()) and tg._OVERLAY["handler_2d"] is None
        checks["speed_ghosts_faces_points_and_velocity_coloring"] = (
            len(g_faces["ghost_tris"]) > 0
            and len(g_faces["ghost_tris"]) == len(g_faces["ghost_tri_colors"])
            and len(g_pts["ghost_points"]) > 0
            and len(g_pts["ghost_points"]) == len(g_pts["ghost_point_colors"])
            and len(g_both["ghost_colored_lines"]) > 0
            and len(g_faces["speed_labels"]) == len(rng_frames)
            and overlay_on and overlay_off
        )

        # i3. 30 Ease Presets: native non-baked F-Curve easing (LOCATION-scoped, safe ELASTIC on flat axes) + shape-locked!
        # Verify ELASTIC_OUT does NOT oscillate on flat Y channel (dy==0) and default scope preserves rotation!
        ball.location = (0.0, 0.0, 0.0)
        ball.keyframe_insert("location", frame=1)
        ball.location = (4.0, 0.0, 2.0)
        ball.keyframe_insert("location", frame=13)
        ball.location = (8.0, 0.0, 0.0)
        ball.keyframe_insert("location", frame=25)
        bpy.context.view_layer.update()
        rot_fc0 = next(fc for fc in sl._active_slot_fcurves(ball) if fc.data_path == "rotation_euler" and fc.array_index == 2)
        rot_interp_before = rot_fc0.keyframe_points[0].interpolation
        pt.apply_ease_preset(scn_lp, ball, preset="ELASTIC_OUT", frame_start=1, frame_end=25, preserve_path_shape=False)
        scn_lp.frame_set(5)
        bpy.context.view_layer.update()
        flat_y_err = abs(float(ball.location.y))
        rot_untouched = (rot_fc0.keyframe_points[0].interpolation == rot_interp_before)

        res_native_ease = pt.apply_ease_preset(
            scn_lp, ball, preset="EXPO_OUT", frame_start=1, frame_end=25, preserve_path_shape=False,
        )
        loc_fc0 = next(fc for fc in sl._active_slot_fcurves(ball) if fc.data_path == "location" and fc.array_index == 0)
        keys_after_native = len(loc_fc0.keyframe_points)
        res_bounce = pt.apply_ease_preset(
            scn_lp, ball, preset="BOUNCE_OUT", frame_start=1, frame_end=25, preserve_path_shape=False,
        )
        bounce_interp = loc_fc0.keyframe_points[0].interpolation
        # Restore smooth Bezier curve then test shape-locked GRAVITY_ARC re-timing!
        pt.apply_ease_preset(scn_lp, ball, preset="CUBIC_IN_OUT", frame_start=1, frame_end=25, preserve_path_shape=False)
        res_shape_ease = pt.apply_ease_preset(
            scn_lp, ball, preset="GRAVITY_ARC", frame_start=1, frame_end=25, preserve_path_shape=True, per_segment=False,
        )
        checks["ease_presets_native_and_shape_locked"] = (
            flat_y_err < 1e-5
            and rot_untouched
            and res_native_ease["curves_modified"] == 3
            and keys_after_native == 3  # zero baking in native mode!
            and res_bounce["keys_modified"] >= 3
            and bounce_interp == "BOUNCE"
            and res_shape_ease["preserve_path_shape"] is True
            and res_shape_ease["frames_modified"] == 25
            and res_shape_ease["path_length_m"] > 3.0
            and res_shape_ease["max_path_deviation_mm"] < 25.0
        )

        # i4. Even Speed: dramatically reduces velocity variation while preserving 3D arc length!
        res_even = pt.apply_even_speed(scn_lp, ball, frame_start=1, frame_end=25, per_segment=False)
        checks["even_speed_uniform_velocity"] = (
            res_even["speed_cv_before"] > 0.20
            and res_even["speed_cv_after"] < 0.03
            and res_even["avg_speed_mps"] > 1.0
            and res_even["verified"] is True
        )
        details["even_speed"] = {k: v for k, v in res_even.items() if k != "created_action"}

        # i5. Face Travel Direction + Action-mismatch guard + 1-click Original Rotation Restore!
        scn_lp.frame_set(13)
        bpy.context.view_layer.update()
        rot13_orig = ball.rotation_euler.copy()
        res_ft = pt.apply_face_travel_direction(
            scn_lp, ball, frame_start=1, frame_end=25, forward_axis="+Y", up_axis="+Z",
            full_3d=False, bank_strength=0.0, smoothing=1,
        )
        has_bk_after_apply = pt.has_face_travel_backup(ball, check_action_match=True)

        # Switching to Action B and calling restore MUST refuse (BACKUP_ACTION_MISMATCH) without deleting Action B's keys!
        act_a = ball.animation_data.action
        slot_a = getattr(ball.animation_data, "action_slot", None)
        act_b = bpy.data.actions.new("OtherProtectedAction")
        ball.animation_data.action = act_b
        if hasattr(ball.animation_data, "action_slot"):
            ball.animation_data.action_slot = act_b.slots.new(id_type="OBJECT", name=ball.name)
        ball.rotation_euler = Euler((0.0, 0.0, 1.1), "XYZ")
        ball.keyframe_insert("rotation_euler", frame=1)
        mismatch_refused = False
        try:
            pt.restore_face_travel_direction(scn_lp, ball)
        except ValueError as exc:
            mismatch_refused = "BACKUP_ACTION_MISMATCH" in str(exc)
        act_b_rot_intact = len(pt._rotation_fcurves_for_target(ball, "")) >= 3
        # Switch back to Action A and verify heading + exact restore!
        ball.animation_data.action = act_a
        if hasattr(ball.animation_data, "action_slot") and slot_a is not None:
            ball.animation_data.action_slot = slot_a
        bpy.context.view_layer.update()

        scn_lp.frame_set(20)
        bpy.context.view_layer.update()
        p19 = ball.matrix_world.translation.copy()
        scn_lp.frame_set(21)
        bpy.context.view_layer.update()
        vel_xy = ball.matrix_world.translation - p19
        vel_xy.z = 0.0
        scn_lp.frame_set(20)
        bpy.context.view_layer.update()
        fwd_w = (ball.matrix_world.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized()
        fwd_dot = float(fwd_w.dot(vel_xy.normalized())) if vel_xy.length > 1e-5 else 0.0

        res_ft_rst = pt.restore_face_travel_direction(scn_lp, ball)
        has_bk_after_restore = pt.has_face_travel_backup(ball)
        scn_lp.frame_set(13)
        bpy.context.view_layer.update()
        rot13_restored = ball.rotation_euler.copy()
        rot_restore_err = (Vector(rot13_restored) - Vector(rot13_orig)).length
        checks["face_travel_direction_and_restore"] = (
            res_ft["frames_modified"] == 25
            and res_ft["backup_saved"] is True
            and has_bk_after_apply is True
            and mismatch_refused is True
            and act_b_rot_intact is True
            and fwd_dot > 0.96
            and res_ft_rst["restored_keys"] >= 6
            and has_bk_after_restore is False
            and rot_restore_err < 1e-3
        )
        details["face_travel_fwd_dot"] = round(fwd_dot, 4)

        # i6. Staged PATH_INSPECT, linked-duplicate mesh safety, location-only static rotation restore, SPEED_GHOSTS & ops!
        # Create a linked duplicate sharing ball.data to verify staged EVEN_SPEED does NOT isolate/swap shared mesh data!
        ball_dup = bpy.data.objects.new("BounceBallLinkedDup", ball.data)
        scn_lp.collection.objects.link(ball_dup)
        # Create a location-only prop with unkeyed static rotation to verify staged FACE_TRAVEL_RESTORE restores static rot!
        prop_static = bpy.data.objects.new("StaticRotProp", ball.data)
        scn_lp.collection.objects.link(prop_static)
        orig_static_eul = Euler((0.25, -0.15, 0.72), "XYZ")
        prop_static.rotation_euler = orig_static_eul.copy()
        for f, loc in ((1, (0.0, 0.0, 0.0)), (13, (2.0, 1.5, 0.0)), (25, (4.0, 0.0, 0.0))):
            prop_static.location = loc
            prop_static.keyframe_insert("location", frame=f)
        bpy.context.view_layer.update()

        ball_h = scene_queries.object_handle(ball)
        ball_r = scene_queries.object_revision(bpy.context.window, ball)
        st_inspect = _run_program(
            bpy.context.window,
            {
                "mode": "PREVIEW",
                "write_set": [{"handle": ball_h, "revision": ball_r}],
                "operations": [
                    {"kind": "anim_motion_tools", "target": ball_h, "parameters": {"operation": "PATH_INSPECT", "frame_start": 1, "frame_end": 25}},
                ],
            },
        )
        st_even = _run_program(
            bpy.context.window,
            {
                "mode": "APPLY",
                "write_set": [{"handle": ball_h, "revision": ball_r}],
                "operations": [
                    {
                        "kind": "anim_motion_tools",
                        "target": ball_h,
                        "parameters": {"operation": "APPLY_EASE_PRESET", "ease_preset": "GRAVITY_ARC", "preserve_path_shape": True, "frame_start": 1, "frame_end": 25},
                    },
                    {
                        "kind": "anim_motion_tools",
                        "target": ball_h,
                        "parameters": {"operation": "EVEN_SPEED", "frame_start": 1, "frame_end": 25},
                    },
                    {
                        "kind": "anim_motion_tools",
                        "target": ball_h,
                        "parameters": {"operation": "SPEED_GHOSTS", "ghost_mode": "FACES", "ghost_step": 4, "ghost_use_range": True, "color_by_speed": True},
                    },
                ],
            },
        )
        shared_mesh_preserved = (ball.data == ball_dup.data)

        prop_h = scene_queries.object_handle(prop_static)
        prop_r = scene_queries.object_revision(bpy.context.window, prop_static)
        st_ft = _run_program(
            bpy.context.window,
            {
                "mode": "APPLY",
                "write_set": [{"handle": prop_h, "revision": prop_r}],
                "operations": [{
                    "kind": "anim_motion_tools",
                    "target": prop_h,
                    "parameters": {"operation": "FACE_TRAVEL", "forward_axis": "+Y", "up_axis": "+Z", "frame_start": 1, "frame_end": 25},
                }],
            },
        )
        prop_r2 = scene_queries.object_revision(bpy.context.window, prop_static)
        st_rst = _run_program(
            bpy.context.window,
            {
                "mode": "APPLY",
                "write_set": [{"handle": prop_h, "revision": prop_r2}],
                "operations": [{
                    "kind": "anim_motion_tools",
                    "target": prop_h,
                    "parameters": {"operation": "FACE_TRAVEL_RESTORE"},
                }],
            },
        )
        bpy.context.view_layer.update()
        static_rot_err = (Vector(prop_static.rotation_euler) - Vector(orig_static_eul)).length
        inspect_res = (st_inspect.get("operation_results") or [{}])[0]
        ghost_res = (st_even.get("operation_results") or [{}, {}, {}])[2]

        # Connected FK bone must be refused cleanly on Even Speed!
        arm_fk = bpy.data.armatures.new("ConnFKCheck")
        arm_fk_obj = bpy.data.objects.new("ConnFKCheck", arm_fk)
        scn_lp.collection.objects.link(arm_fk_obj)
        bpy.context.view_layer.objects.active = arm_fk_obj
        bpy.ops.object.mode_set(mode="EDIT")
        eb0 = arm_fk.edit_bones.new("Root")
        eb0.head, eb0.tail = (0, 0, 0), (0, 0, 1)
        eb1 = arm_fk.edit_bones.new("Child")
        eb1.head, eb1.tail = (0, 0, 1), (0, 0, 2)
        eb1.parent = eb0
        eb1.use_connect = True
        bpy.ops.object.mode_set(mode="OBJECT")
        connected_refused = False
        try:
            pt.apply_even_speed(scn_lp, arm_fk_obj, bone_name="Child", frame_start=1, frame_end=10)
        except ValueError as exc:
            connected_refused = "CONNECTED_FK_REQUIRES_SOLVE" in str(exc)

        new_ops_ok = all(
            bpy.types.Operator.bl_rna_get_subclass_py(cls_name) is not None
            for cls_name in (
                "ANGELO_OT_anim_apply_ease_preset",
                "ANGELO_OT_anim_even_speed",
                "ANGELO_OT_anim_face_travel",
            )
        )
        checks["staged_path_timing_and_operators_registered"] = (
            st_inspect.get("status") == "preview"
            and inspect_res.get("path_length_m", 0.0) > 3.0
            and st_even.get("status") == "committed"
            and ghost_res.get("ghost_count", 0) >= 4
            and shared_mesh_preserved is True
            and st_ft.get("status") == "committed"
            and st_rst.get("status") == "committed"
            and not pt.has_face_travel_backup(prop_static)
            and static_rot_err < 1e-3
            and connected_refused is True
            and new_ops_ok
        )
        details["static_rot_restore_err"] = round(static_rot_err, 5)
        details["shared_mesh_preserved"] = shared_mesh_preserved

        # 9. Linked armature refusal
        lib_path = OUT / "linked_rig_lib.blend"
        bpy.ops.wm.read_factory_settings(use_empty=True)
        la = bpy.data.objects.new("LinkedRig", bpy.data.armatures.new("LinkedRig"))
        bpy.context.scene.collection.objects.link(la)
        bpy.ops.wm.save_as_mainfile(filepath=str(lib_path))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(str(lib_path), link=True) as (_df, dt):
            dt.objects = ["LinkedRig"]
        lnk = dt.objects[0]
        bpy.context.scene.collection.objects.link(lnk)
        bpy.context.view_layer.update()
        lnk_h = scene_queries.object_handle(lnk)
        lnk_r = scene_queries.object_revision(bpy.context.window, lnk)
        lnk_refused = False
        try:
            lnk_res = _run_program(
                bpy.context.window,
                {
                    "mode": "APPLY",
                    "write_set": [{"handle": lnk_h, "revision": lnk_r}],
                    "operations": [{"kind": "anim_rig_picker_build", "target": lnk_h, "parameters": {}}],
                },
            )
            lnk_refused = lnk_res.get("status") != "committed"
        except Exception:
            lnk_refused = True
        checks["linked_armature_refused"] = lnk_refused

        success = all(checks.values())
    except Exception:
        details["traceback"] = traceback.format_exc()
        success = False

    REPORT.write_text(json.dumps({"success": success, "checks": checks, "details": details}, indent=2))
    print("ANIMATOR PACK CHECKS:", json.dumps(checks, indent=2))
    if not success:
        print("ANIMATOR PACK DETAILS:", json.dumps(details, indent=2))
        sys.exit(1)
    print("ANGELO_ANIMATOR_PACK_TEST_OK")


if __name__ == "__main__":
    main()
