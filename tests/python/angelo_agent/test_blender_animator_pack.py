# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 background integration suite for Animator Tactile Pack (Lane L6)."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import math
import tempfile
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
    animator_pack_spec as spec,
    animator_space_switch as sw,
    animator_trails_ghost as tg,
    scene_queries,
    ui,
)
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
        checks["space_switch_to_bone_zero_pop"] = (
            res_bone["max_pop_mm"] < 0.1 and res_bone["max_rot_err_deg"] < 0.05
            and res_bone["frames_keyed"] == 12
        )
        details["bone_switch"] = {k: v for k, v in res_bone.items() if k != "created_action"}

        # 2. Zero-pop space switch: BONE -> OBJECT (MovingProp) across 12 frames
        res_obj = sw.zero_pop_space_switch(
            scene, arm, "Hand.L", space_type="OBJECT", target_obj=prop,
            frame_start=1, frame_end=12, frame_step=1,
        )
        checks["space_switch_to_object_zero_pop"] = (
            res_obj["max_pop_mm"] < 0.1 and res_obj["max_rot_err_deg"] < 0.05
        )
        details["object_switch"] = {k: v for k, v in res_obj.items() if k != "created_action"}

        # 3. Zero-pop switch back OBJECT -> WORLD
        res_world = sw.zero_pop_space_switch(
            scene, arm, "Hand.L", space_type="WORLD",
            frame_start=1, frame_end=12, frame_step=1,
        )
        checks["space_switch_back_to_world_zero_pop"] = res_world["max_pop_mm"] < 0.1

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
        con = arm_after.pose.bones["Hand.L"].constraints.get(spec.SPACE_CONSTRAINT_TITLE)
        checks["staged_space_switch_apply_ok"] = (
            sw_app.get("status") == "committed"
            and sw_rec.get("max_pop_mm", 99.0) < 0.1
            and con is not None and con.target == prop_after and con.influence > 0.99
        )
        bpy.ops.ed.undo()
        arm_undo = bpy.context.scene.objects["HeroRig"]
        con_undo = arm_undo.pose.bones["Hand.L"].constraints.get(spec.SPACE_CONSTRAINT_TITLE)
        checks["staged_space_switch_undo_restores"] = (con_undo is None or con_undo.influence < 0.01)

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
