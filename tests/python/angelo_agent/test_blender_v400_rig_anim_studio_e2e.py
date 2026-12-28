# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.0.0 Modular Procedural Rig, Shot Sculpt & Live Cage Studio."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy
import bmesh
from mathutils import Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-rig-anim-studio-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "rig-anim-studio-e2e.json"

from angelo_agent import action_catalog, action_v400_registry as v4r, ui  # noqa: E402
from angelo_agent.studios.rig_anim_studio.math_solvers import decode_cage_frame  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _make_character_mesh(scene, name="HeroBody"):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=4, use_grid_fill=True)
    for v in bm.verts:
        v.co.x *= 0.80
        v.co.y *= 0.28
        v.co.z = (v.co.z + 0.5) * 1.72
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    return obj


def _run_op(ctx, params):
    # C1 regression: ALWAYS route every E2E call through real validate_operation() just like angelo_scene_program!
    op = action_catalog.validate_operation({
        "kind": "rig_anim_studio_ops",
        "target": "doc:scene:00000001",
        "parameters": params,
    })
    return v4r.dispatch_v400_live(ctx, op)


def run_suite():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 24
    vl = scene.view_layers[0]
    ctx = bpy.context

    # 1. Modular Procedural Rig Blueprint with Hooked Curve-Based Facial Skeleton + Untwisted Calibrated IK Poles (C5)
    r_build = _run_op(ctx, {
        "operation": "RIG_BLUEPRINT_BUILD",
        "rig_name": "HeroModRig",
        "preset": "HUMANOID_FACE_CURVES",
        "height_m": 1.72,
    })
    check("rig_blueprint_build_ok", r_build.get("ok"), r_build)
    arm = scene.objects.get("HeroModRig")
    check("rig_armature_exists", arm is not None and arm.type == "ARMATURE")
    check("rig_has_face_curves", any(b.name.startswith("FaceCurve_Brow.L") for b in arm.data.bones), len(arm.data.bones))
    check("rig_has_guide_curves", len(r_build["measured"]["guide_curves"]) >= 6, r_build["measured"]["guide_curves"])
    # Verify C5: evaluated IK rest pose must NOT twist limbs away from edit bones (< 5 mm drift)!
    vl.update()
    for limb_bone in ("LowerArm.L", "LowerArm.R", "LowerLeg.L", "LowerLeg.R"):
        eb = arm.data.bones[limb_bone]
        pb = arm.pose.bones[limb_bone]
        drift_mm = (pb.head - eb.head_local).length * 1000.0
        check(f"rig_rest_untwisted_{limb_bone}", drift_mm < 5.0, f"drift_mm={drift_mm:.2f}")

    # Gemini B2 regression: HOOK modifiers on facial guide curves MUST set matrix_inverse so rest points stay exact (< 1 mm)!
    deps = vl.depsgraph
    max_curve_drift_mm = 0.0
    for cv_name in r_build["measured"]["guide_curves"]:
        cv_obj = scene.objects.get(cv_name)
        if cv_obj is None or cv_obj.type != "CURVE":
            continue
        ev_cv = cv_obj.evaluated_get(deps)
        rest_pts = [cv_obj.matrix_world @ pt.co.xyz for sp in cv_obj.data.splines for pt in sp.points]
        eval_pts = [ev_cv.matrix_world @ pt.co.xyz for sp in ev_cv.data.splines for pt in sp.points]
        for rp, ep in zip(rest_pts, eval_pts):
            max_curve_drift_mm = max(max_curve_drift_mm, (ep - rp).length * 1000.0)
    check("hook_guide_curves_exact_rest", max_curve_drift_mm < 1.0, f"max_curve_drift_mm={max_curve_drift_mm:.3f}")

    # Gemini B1 regression: staged RIG_BLUEPRINT_BUILD with alias must NEVER put a `str` into context.aliases!
    class _StagedCtx:
        def __init__(self):
            self.aliases = {}
            self.extras = {}
            self.originals = {}
            self.scene = scene
            self.view_layer = vl

    st_ctx = _StagedCtx()
    st_op = action_catalog.validate_operation({
        "kind": "rig_anim_studio_ops", "target": "doc:scene:00000001",
        "parameters": {"operation": "RIG_BLUEPRINT_BUILD", "rig_name": "StagedAliasRig", "alias": "my_rig_alias"},
    })
    st_rec = v4r._validate_and_queue_staged(st_ctx, st_op)
    planned = st_ctx.extras.get("v400_planned_aliases") or {}
    check("staged_build_alias_not_str", "my_rig_alias" not in st_ctx.aliases and planned.get("my_rig_alias") == "StagedAliasRig", (st_ctx.aliases, planned))
    check("staged_build_returns_queued", st_rec.get("ok") and "StagedAliasRig" in (st_rec.get("estimated") or {}).get("will_create", ()), st_rec)

    # Verify C2 + Opus #9: foreign rig bone MUST NOT be overwritten OR later deleted after allow_overwrite_bones=True!
    foreign_arm_data = bpy.data.armatures.new("ForeignRig")
    foreign_arm = bpy.data.objects.new("ForeignRig", foreign_arm_data)
    scene.collection.objects.link(foreign_arm)
    vl.objects.active = foreign_arm
    bpy.ops.object.mode_set(mode="EDIT")
    fb = foreign_arm.data.edit_bones.new("Hips")
    fb.head = Vector((0, 0, 1.0))
    fb.tail = Vector((0, 0, 1.2))
    fb2 = foreign_arm.data.edit_bones.new("CustomBelt")
    fb2.head = Vector((0, 0, 0.95))
    fb2.tail = Vector((0, 0.1, 0.95))
    bpy.ops.object.mode_set(mode="OBJECT")
    r_for = _run_op(ctx, {"operation": "RIG_REF_LAYER_ADD", "armature": foreign_arm.name, "layer_name": "SafeCheck"})
    check("foreign_rig_not_overwritten", r_for.get("ok") and len(foreign_arm.data.bones) == 2, len(foreign_arm.data.bones))
    r_for2 = _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": foreign_arm.name, "layer_name": "TailExtra",
        "modules": [{"id": "fsp", "kind": "spine", "segments": 2}, {"id": "ftail", "kind": "tail_chain", "segments": 2}],
        "allow_overwrite_bones": True,
    })
    check("foreign_rig_tail_added", r_for2.get("ok") and "Tail01" in foreign_arm.data.bones)
    r_for_rm = _run_op(ctx, {"operation": "RIG_REF_LAYER_REMOVE", "armature": foreign_arm.name, "layer_name": "TailExtra"})
    check("foreign_artist_bones_preserved_after_overwrite_remove",
          r_for_rm.get("ok") and "Hips" in foreign_arm.data.bones and "CustomBelt" in foreign_arm.data.bones and "Tail01" not in foreign_arm.data.bones,
          [b.name for b in foreign_arm.data.bones])
    bpy.data.objects.remove(foreign_arm, do_unlink=True)

    # Opus Medium regression: RIG_BLUEPRINT_REBUILD with new preset swaps default modules cleanly.
    r_swp = _run_op(ctx, {"operation": "RIG_BLUEPRINT_BUILD", "rig_name": "PresetSwapRig", "preset": "HUMANOID_FULL"})
    swp_arm = scene.objects.get("PresetSwapRig")
    check("preset_swap_base_ok", r_swp.get("ok") and swp_arm is not None and "UpperArm.L" in swp_arm.data.bones)
    r_swp2 = _run_op(ctx, {"operation": "RIG_BLUEPRINT_REBUILD", "armature": swp_arm.name, "preset": "QUADRUPED_MODULAR"})
    check("preset_swap_rebuild_quadruped",
          r_swp2.get("ok") and "FrontUpperLeg.L" in swp_arm.data.bones and "UpperArm.L" not in swp_arm.data.bones,
          r_swp2)
    bpy.data.objects.remove(swp_arm, do_unlink=True)

    # Keyframe animation on Blender 5.3 Action/Slot — INCLUDING a keyframed IK/FK switch (Opus #8 Pass-3)!
    arm["ik_arm_l"] = 0.0
    scene.frame_set(1)
    arm.keyframe_insert(data_path='["ik_arm_l"]', frame=1)
    pb_arm = arm.pose.bones["UpperArm.L"]
    pb_arm.rotation_mode = "XYZ"
    pb_arm.rotation_euler = (0.0, 0.0, 0.35)
    pb_arm.keyframe_insert(data_path="rotation_euler", frame=1)
    scene.frame_set(12)
    arm["ik_arm_l"] = 0.0
    arm.keyframe_insert(data_path='["ik_arm_l"]', frame=12)
    pb_arm.rotation_euler = (0.0, 0.0, -0.45)
    pb_arm.keyframe_insert(data_path="rotation_euler", frame=12)
    orig_action = arm.animation_data.action
    check("anim_action_created", orig_action is not None)

    # 2. Mid-Production Reference Layer Add + Safe C Driver + Rebuild Preserving Animation + Clean Remove (H10)
    r_ref = _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD",
        "armature": arm.name,
        "layer_name": "Hero_Season2_Upgrade",
        "priority": 15,
        "joint_offsets": {"Head": [0.0, 0.0, 0.04]},
        "modules": [{"id": "tail_mod", "kind": "tail_chain", "side": "CENTER", "segments": 4}],
        "driver_overrides": [{
            "bone": "Jaw", "data_path": "rotation_euler", "index": 0,
            "source_bone": "Head", "transform_type": "ROT_X", "expression": "clamp(x * 0.25, -0.3, 0.5)",
        }],
        "reapply": True,
        "preserve_animation": True,
    })
    check("ref_layer_add_ok", r_ref.get("ok"), r_ref)
    check("ref_layer_added_tail", "Tail01" in arm.data.bones)
    check("ref_layer_preserved_action", arm.animation_data.action == orig_action and r_ref["measured"]["animation_preserved"])
    scene.frame_set(12)
    vl.update()
    check("ref_layer_preserved_keyframe_pose", abs(arm.pose.bones["UpperArm.L"].rotation_euler.z - (-0.45)) < 1e-3,
          arm.pose.bones["UpperArm.L"].rotation_euler.z)

    # Opus #8 Pass-3 regression: even when `ik_arm_l` is KEYFRAMED to 0.0 at current frame during rebuild,
    # detaching Action during calibration keeps the IK pole exact (< 5 mm)!
    saved_rot = arm.pose.bones["UpperArm.L"].rotation_euler.copy()
    arm["ik_arm_l"] = 1.0
    arm.pose.bones["UpperArm.L"].rotation_euler = (0.0, 0.0, 0.0)
    arm.update_tag()
    vl.update()
    ev_arm_check = arm.evaluated_get(vl.depsgraph)
    ik_inf_check = ev_arm_check.pose.bones["LowerArm.L"].constraints["Angelo_IK_LowerArm.L"].influence
    rebuilt_drift_mm = (arm.pose.bones["LowerArm.L"].head - arm.data.bones["LowerArm.L"].head_local).length * 1000.0
    check("ref_layer_keyed_fk_rebuild_ik_pole_calibrated", ik_inf_check > 0.9 and rebuilt_drift_mm < 5.0,
          f"ik_inf={ik_inf_check:.2f}, rebuilt_drift_mm={rebuilt_drift_mm:.2f}")
    arm["ik_arm_l"] = 0.0
    arm.pose.bones["UpperArm.L"].rotation_euler = saved_rot
    arm.update_tag()
    vl.update()

    # Opus #9 Pass-3 regression: renaming an IK-constrained bone (`LowerArm.L` -> `Fore.L`) MUST:
    # (1) leave exactly ONE IK constraint (no duplicate), (2) remap F-Curves & vertex groups forward, AND
    # (3) remap bone, single IK constraint, F-Curves & vertex groups cleanly BACK on RIG_REF_LAYER_REMOVE!
    rn_build = _run_op(ctx, {"operation": "RIG_BLUEPRINT_BUILD", "rig_name": "RenameTestRig", "preset": "HUMANOID_FULL"})
    rn_arm = scene.objects.get("RenameTestRig")
    rn_mesh = _make_character_mesh(scene, "RenameTestMesh")
    rn_mod = rn_mesh.modifiers.new("Arm", "ARMATURE")
    rn_mod.object = rn_arm
    rn_vg = rn_mesh.vertex_groups.new(name="LowerArm.L")
    rn_vg.add([0, 1, 2], 1.0, "REPLACE")
    rn_arm["ik_arm_l"] = 0.0
    rn_arm.update_tag()
    scene.frame_set(1)
    rn_arm.pose.bones["LowerArm.L"].rotation_mode = "XYZ"
    rn_arm.pose.bones["LowerArm.L"].rotation_euler = (0.0, 0.0, 0.42)
    rn_arm.pose.bones["LowerArm.L"].keyframe_insert(data_path="rotation_euler", frame=1)
    r_rn = _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": rn_arm.name, "layer_name": "RenameLayer",
        "rename_bones": {"LowerArm.L": "Fore.L"},
    })
    scene.frame_set(1)
    vl.update()
    fore_ik_cnt = len([c for c in rn_arm.pose.bones["Fore.L"].constraints if c.type == "IK"])
    check("rename_ik_bone_forward_single_ik_and_remapped",
          r_rn.get("ok")
          and "Fore.L" in rn_arm.data.bones
          and fore_ik_cnt == 1
          and "Fore.L" in rn_mesh.vertex_groups
          and "LowerArm.L" not in rn_mesh.vertex_groups
          and abs(rn_arm.pose.bones["Fore.L"].rotation_euler.z - 0.42) < 1e-3,
          (fore_ik_cnt, [vg.name for vg in rn_mesh.vertex_groups], rn_arm.pose.bones["Fore.L"].rotation_euler.z))
    r_rn_rm = _run_op(ctx, {
        "operation": "RIG_REF_LAYER_REMOVE", "armature": rn_arm.name, "layer_name": "RenameLayer",
    })
    scene.frame_set(1)
    vl.update()
    restored_ik_cnt = len([c for c in rn_arm.pose.bones["LowerArm.L"].constraints if c.type == "IK"])
    check("rename_ik_bone_remove_reverses_anim_weights_and_single_ik",
          r_rn_rm.get("ok")
          and "LowerArm.L" in rn_arm.data.bones
          and "Fore.L" not in rn_arm.data.bones
          and restored_ik_cnt == 1
          and "LowerArm.L" in rn_mesh.vertex_groups
          and "Fore.L" not in rn_mesh.vertex_groups
          and abs(rn_arm.pose.bones["LowerArm.L"].rotation_euler.z - 0.42) < 1e-3,
          (restored_ik_cnt, [vg.name for vg in rn_mesh.vertex_groups], rn_arm.pose.bones["LowerArm.L"].rotation_euler.z))

    # Opus Pass-4 #3 regression: chained renames (`Spine1->Spine2`, `Spine->Spine1`) AND swap renames
    # (`Spine<->Spine1`) MUST preserve both keyed F-Curves and unkeyed poses with zero double-renaming!
    rn_arm.pose.bones["Spine"].rotation_mode = "XYZ"
    rn_arm.pose.bones["Spine1"].rotation_mode = "XYZ"
    rn_arm.pose.bones["Spine"].rotation_euler = (0.15, 0.0, 0.0)
    rn_arm.pose.bones["Spine"].keyframe_insert(data_path="rotation_euler", frame=1)
    rn_arm.pose.bones["Spine1"].rotation_euler = (0.35, 0.0, 0.0)
    rn_arm.pose.bones["Spine1"].keyframe_insert(data_path="rotation_euler", frame=1)
    r_ch = _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": rn_arm.name, "layer_name": "ChainRename",
        "rename_bones": {"Spine1": "Spine2", "Spine": "Spine1"},
    })
    scene.frame_set(1)
    vl.update()
    check("rename_chain_preserves_distinct_fcurves",
          r_ch.get("ok")
          and abs(rn_arm.pose.bones["Spine1"].rotation_euler.x - 0.15) < 1e-3
          and abs(rn_arm.pose.bones["Spine2"].rotation_euler.x - 0.35) < 1e-3,
          (rn_arm.pose.bones["Spine1"].rotation_euler.x, rn_arm.pose.bones["Spine2"].rotation_euler.x))
    r_ch_rm = _run_op(ctx, {"operation": "RIG_REF_LAYER_REMOVE", "armature": rn_arm.name, "layer_name": "ChainRename"})
    scene.frame_set(1)
    vl.update()
    check("rename_chain_remove_restores_distinct_fcurves",
          r_ch_rm.get("ok")
          and abs(rn_arm.pose.bones["Spine"].rotation_euler.x - 0.15) < 1e-3
          and abs(rn_arm.pose.bones["Spine1"].rotation_euler.x - 0.35) < 1e-3,
          (rn_arm.pose.bones["Spine"].rotation_euler.x, rn_arm.pose.bones["Spine1"].rotation_euler.x))
    # Swap via rename edit (`UpperArm.L <-> UpperArm.R` unkeyed poses + `Spine <-> Spine1` keyed F-Curves):
    rn_arm.pose.bones["UpperArm.L"].rotation_mode = "XYZ"
    rn_arm.pose.bones["UpperArm.R"].rotation_mode = "XYZ"
    rn_arm.pose.bones["UpperArm.L"].rotation_euler = (0.22, 0.0, 0.0)
    rn_arm.pose.bones["UpperArm.R"].rotation_euler = (0.44, 0.0, 0.0)
    _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": rn_arm.name, "layer_name": "SwapLayer",
        "rename_bones": {"Spine": "Spine_A", "Spine1": "Spine_B", "UpperArm.L": "Arm_A", "UpperArm.R": "Arm_B"},
    })
    r_sw = _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": rn_arm.name, "layer_name": "SwapLayer",
        "rename_bones": {"Spine": "Spine_B", "Spine1": "Spine_A", "UpperArm.L": "Arm_B", "UpperArm.R": "Arm_A"},
    })
    scene.frame_set(1)
    vl.update()
    check("rename_swap_preserves_keyed_and_unkeyed_poses",
          r_sw.get("ok")
          and abs(rn_arm.pose.bones["Spine_B"].rotation_euler.x - 0.15) < 1e-3
          and abs(rn_arm.pose.bones["Spine_A"].rotation_euler.x - 0.35) < 1e-3
          and abs(rn_arm.pose.bones["Arm_B"].rotation_euler.x - 0.22) < 1e-3
          and abs(rn_arm.pose.bones["Arm_A"].rotation_euler.x - 0.44) < 1e-3,
          (rn_arm.pose.bones["Spine_B"].rotation_euler.x, rn_arm.pose.bones["Spine_A"].rotation_euler.x,
           rn_arm.pose.bones["Arm_B"].rotation_euler.x, rn_arm.pose.bones["Arm_A"].rotation_euler.x))
    _run_op(ctx, {"operation": "RIG_REF_LAYER_REMOVE", "armature": rn_arm.name, "layer_name": "SwapLayer"})
    # Opus Pass-4 MEDIUM: blocked rename onto pre-existing artist bone `ArtistFore` must NOT delete/rename `ArtistFore` on remove!
    vl.objects.active = rn_arm
    bpy.ops.object.mode_set(mode="EDIT")
    af = rn_arm.data.edit_bones.new("ArtistFore")
    af.head = Vector((0.3, 0, 1.0))
    af.tail = Vector((0.4, 0, 1.0))
    bpy.ops.object.mode_set(mode="OBJECT")
    _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": rn_arm.name, "layer_name": "CollideRename",
        "rename_bones": {"LowerArm.L": "ArtistFore"}, "allow_overwrite_bones": True,
    })
    _run_op(ctx, {"operation": "RIG_REF_LAYER_REMOVE", "armature": rn_arm.name, "layer_name": "CollideRename"})
    check("blocked_rename_remove_preserves_artist_bone", "ArtistFore" in rn_arm.data.bones)

    # Opus Pass-5 HIGH + MEDIUM regressions:
    # (a) Bone created directly under a renamed name in the same layer -> edit rename -> remove layer preserves keys & weights!
    _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": rn_arm.name, "layer_name": "NewTailRename",
        "modules": [{"id": "ntail", "kind": "tail_chain", "segments": 2}],
        "rename_bones": {"Tail01": "MyTail"},
    })
    rn_arm.pose.bones["MyTail"].rotation_mode = "XYZ"
    rn_arm.pose.bones["MyTail"].rotation_euler = (0.50, 0.0, 0.0)
    rn_arm.pose.bones["MyTail"].keyframe_insert(data_path="rotation_euler", frame=1)
    vg_mt = rn_mesh.vertex_groups.new(name="MyTail")
    vg_mt.add([3, 4], 1.0, "REPLACE")
    # Edit rename from MyTail -> max 63-byte Blender bone name round-trip too!
    long_nm = "MyTail_" + ("X" * 56)  # 63 bytes (Blender's exact MAXBONENAME-1 limit)
    r_nt_edit = _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": rn_arm.name, "layer_name": "NewTailRename",
        "rename_bones": {"Tail01": long_nm},
    })
    scene.frame_set(1)
    vl.update()
    check("created_under_rename_edit_and_long_name_preserves_anim_and_weights",
          r_nt_edit.get("ok")
          and long_nm in rn_arm.data.bones
          and long_nm in rn_mesh.vertex_groups
          and abs(rn_arm.pose.bones[long_nm].rotation_euler.x - 0.50) < 1e-3,
          (long_nm in rn_arm.data.bones, long_nm in rn_mesh.vertex_groups))
    # Remove layer with 52-char bone name -> must not leave any stray __ag_rn_ bone!
    _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": rn_arm.name, "layer_name": "NewTailRename",
        "rename_bones": {},
    })
    scene.frame_set(1)
    vl.update()
    check("created_under_rename_revert_long_name_preserves_anim_and_weights",
          "Tail01" in rn_arm.data.bones
          and not any(b.name.startswith("__ag_rn_") for b in rn_arm.data.bones)
          and "Tail01" in rn_mesh.vertex_groups
          and abs(rn_arm.pose.bones["Tail01"].rotation_euler.x - 0.50) < 1e-3,
          ([b.name for b in rn_arm.data.bones if "__" in b.name], "Tail01" in rn_mesh.vertex_groups))
    _run_op(ctx, {"operation": "RIG_REF_LAYER_REMOVE", "armature": rn_arm.name, "layer_name": "NewTailRename"})
    if "Tail01" in rn_mesh.vertex_groups:
        rn_mesh.vertex_groups.remove(rn_mesh.vertex_groups["Tail01"])
    # (b) Remove case: rename layer added BEFORE bone exists -> bone added in second layer -> RIG_REF_LAYER_REMOVE!
    _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": rn_arm.name, "layer_name": "PreRename",
        "priority": 30, "rename_bones": {"Tail01": "PreTail"},
    })
    _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": rn_arm.name, "layer_name": "AddTailOnly",
        "priority": 10, "modules": [{"id": "ptail", "kind": "tail_chain", "segments": 2}],
    })
    rn_arm.pose.bones["PreTail"].rotation_mode = "XYZ"
    rn_arm.pose.bones["PreTail"].rotation_euler = (0.61, 0.0, 0.0)
    rn_arm.pose.bones["PreTail"].keyframe_insert(data_path="rotation_euler", frame=1)
    vg_pt = rn_mesh.vertex_groups.new(name="PreTail")
    vg_pt.add([5, 6], 1.0, "REPLACE")
    r_pre_rm = _run_op(ctx, {"operation": "RIG_REF_LAYER_REMOVE", "armature": rn_arm.name, "layer_name": "PreRename"})
    scene.frame_set(1)
    vl.update()
    check("created_under_rename_layer_remove_preserves_anim_and_weights",
          r_pre_rm.get("ok")
          and "Tail01" in rn_arm.data.bones
          and "PreTail" not in rn_arm.data.bones
          and "Tail01" in rn_mesh.vertex_groups
          and abs(rn_arm.pose.bones["Tail01"].rotation_euler.x - 0.61) < 1e-3,
          (r_pre_rm.get("ok"), "Tail01" in rn_mesh.vertex_groups, rn_arm.pose.bones["Tail01"].rotation_euler.x))
    _run_op(ctx, {"operation": "RIG_REF_LAYER_REMOVE", "armature": rn_arm.name, "layer_name": "AddTailOnly"})
    # (c) Artist rig already has foreign bone `Tail01`; adding a tail module with `Tail01 -> MyTail` to avoid
    # clashing must NOT hijack or reposition the artist's `Tail01` (and removing the layer leaves `Tail01` intact)!
    vl.objects.active = rn_arm
    bpy.ops.object.mode_set(mode="EDIT")
    at = rn_arm.data.edit_bones.new("Tail01")
    at.head = Vector((1.5, 1.5, 0.5))
    at.tail = Vector((1.5, 1.8, 0.5))
    bpy.ops.object.mode_set(mode="OBJECT")
    r_avoid = _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": rn_arm.name, "layer_name": "AvoidClashTail",
        "modules": [{"id": "atail", "kind": "tail_chain", "segments": 2}],
        "rename_bones": {"Tail01": "MyTail"},
    })
    check("rename_avoid_clash_preserves_artist_tail01",
          r_avoid.get("ok")
          and "Tail01" in rn_arm.data.bones
          and "MyTail" in rn_arm.data.bones
          and (rn_arm.data.bones["Tail01"].head_local - Vector((1.5, 1.5, 0.5))).length < 1e-4,
          (r_avoid.get("ok"), "Tail01" in rn_arm.data.bones, "MyTail" in rn_arm.data.bones))
    _run_op(ctx, {"operation": "RIG_REF_LAYER_REMOVE", "armature": rn_arm.name, "layer_name": "AvoidClashTail"})
    check("rename_avoid_clash_remove_keeps_artist_tail01",
          "Tail01" in rn_arm.data.bones and "MyTail" not in rn_arm.data.bones
          and (rn_arm.data.bones["Tail01"].head_local - Vector((1.5, 1.5, 0.5))).length < 1e-4)

    bpy.data.objects.remove(rn_mesh, do_unlink=True)
    bpy.data.objects.remove(rn_arm, do_unlink=True)

    # Add & remove a temporary driver layer to prove H10 (no leaked drivers/curves).
    r_tmp = _run_op(ctx, {
        "operation": "RIG_REF_LAYER_ADD", "armature": arm.name, "layer_name": "TempDrv",
        "driver_overrides": [{"bone": "Eye.L", "data_path": "rotation_euler", "index": 1, "source_bone": "Chest", "transform_type": "ROT_Y", "expression": "x * 0.2"}],
    })
    check("ref_layer_tmp_added", r_tmp.get("ok"))
    r_rem = _run_op(ctx, {"operation": "RIG_REF_LAYER_REMOVE", "armature": arm.name, "layer_name": "TempDrv"})
    check("ref_layer_remove_cleans_drivers", r_rem.get("ok") and not any(
        'pose.bones["Eye.L"].rotation_euler' == fc.data_path for fc in (arm.animation_data.drivers if arm.animation_data else ())
    ), r_rem)

    # 3. Hierarchical Layered Bone + Matrix-Curve Skinning Compilation
    mesh_obj = _make_character_mesh(scene, "HeroBody")
    r_sk1 = _run_op(ctx, {
        "operation": "SKIN_LAYER_SET",
        "target_mesh": mesh_obj.name,
        "armature": arm.name,
        "layer_name": "BaseSpineCurve",
        "skin_layer_kind": "CURVE_DEFORM",
        "curve_bones": ["Hips", "Spine", "Spine1", "Chest", "Head"],
        "influence_radius": 0.95,
        "blend_mode": "REPLACE",
    })
    check("skin_layer_curve_ok", r_sk1.get("ok") and r_sk1["measured"]["weighted_vertices"] > 10, r_sk1)

    r_sk2 = _run_op(ctx, {
        "operation": "SKIN_LAYER_SET",
        "target_mesh": mesh_obj.name,
        "armature": arm.name,
        "layer_name": "LeftArmDetail",
        "skin_layer_kind": "CORRECTIVE_PAINT",
        "blend_mode": "ADD",
        "opacity": 0.9,
        "bone_weights": [{
            "bone": "UpperArm.L",
            "vertex_indices": [v.index for v in mesh_obj.data.vertices if v.co.x > 0.15 and v.co.z > 1.0],
            "uniform_weight": 1.0,
        }],
    })
    check("skin_layer_add_ok", r_sk2.get("ok"), r_sk2)

    r_comp = _run_op(ctx, {
        "operation": "SKIN_LAYER_COMPILE",
        "target_mesh": mesh_obj.name,
        "armature": arm.name,
        "max_influences": 4,
    })
    check("skin_compile_ok", r_comp.get("ok") and r_comp["measured"]["vertex_groups_written"] >= 3, r_comp)
    max_inf = max((len(v.groups) for v in mesh_obj.data.vertices), default=0)
    check("skin_compile_max_4_influences", max_inf <= 4, max_inf)

    # Gemini B5 + Opus #10 + Opus #11 regressions:
    # (a) partial update on existing layer preserves kind, blend_mode & bone weights;
    r_sk2_upd = _run_op(ctx, {
        "operation": "SKIN_LAYER_SET", "target_mesh": mesh_obj.name,
        "layer_name": "LeftArmDetail", "opacity": 0.85,
    })
    check("skin_layer_partial_update_preserves_state",
          r_sk2_upd.get("ok") and r_sk2_upd["measured"]["kind"] == "CORRECTIVE_PAINT"
          and r_sk2_upd["measured"]["blend_mode"] == "ADD" and r_sk2_upd["measured"]["bones_in_layer"] == 1,
          r_sk2_upd)
    # (b) MASK layer does NOT capture all mesh vertex groups as bone weights;
    vg_mask = mesh_obj.vertex_groups.new(name="MaskRegion")
    vg_mask.add([0, 1], 0.5, "REPLACE")
    vg_manual = mesh_obj.vertex_groups.new(name="ManualKeepGroup")
    vg_manual.add([0], 1.0, "REPLACE")
    r_sk_mask = _run_op(ctx, {
        "operation": "SKIN_LAYER_SET", "target_mesh": mesh_obj.name,
        "layer_name": "TempMask", "blend_mode": "MASK", "vertex_group": "MaskRegion",
    })
    check("skin_layer_mask_no_base_capture",
          r_sk_mask.get("ok") and r_sk_mask["measured"]["bones_in_layer"] == 0, r_sk_mask)
    _run_op(ctx, {"operation": "SKIN_LAYER_SET", "layer_op": "REMOVE", "target_mesh": mesh_obj.name, "layer_name": "TempMask"})
    # (c) Removing a layer and recompiling cleans up its stale vertex group while keeping manual vertex groups.
    _run_op(ctx, {
        "operation": "SKIN_LAYER_SET", "target_mesh": mesh_obj.name,
        "layer_name": "TempTailLayer", "skin_layer_kind": "CORRECTIVE_PAINT", "blend_mode": "ADD",
        "bone_weights": [{"bone": "Tail01", "vertex_indices": [0, 1, 2], "uniform_weight": 0.8}],
    })
    _run_op(ctx, {"operation": "SKIN_LAYER_COMPILE", "target_mesh": mesh_obj.name, "armature": arm.name})
    check("skin_temp_tail_vg_created", "Tail01" in mesh_obj.vertex_groups)
    _run_op(ctx, {"operation": "SKIN_LAYER_SET", "layer_op": "REMOVE", "target_mesh": mesh_obj.name, "layer_name": "TempTailLayer"})
    r_comp2 = _run_op(ctx, {"operation": "SKIN_LAYER_COMPILE", "target_mesh": mesh_obj.name, "armature": arm.name})
    check("skin_compile_cleans_stale_preserves_manual",
          r_comp2.get("ok") and r_comp2["measured"]["stale_groups_removed"] >= 1
          and "Tail01" not in mesh_obj.vertex_groups and "ManualKeepGroup" in mesh_obj.vertex_groups,
          r_comp2)

    # 4. Direct Geometry ('Selection-Less') Surface Posing: ACTIVE_IK + LOCAL_2BONE_IK + FULL_BODY_PUPPET (H1 + H2)
    from angelo_agent.studios.rig_anim_studio import direct_pose as _dp
    scene.frame_set(1)
    arm["ik_arm_l"] = 1.0
    arm["ik_leg_l"] = 1.0
    arm.update_tag()
    vl.update()
    # Gemini B4 + Opus #6 regression: Hips is NOT in leg chain_count=2 IK chain!
    check("direct_pose_hips_not_ik_foot",
          _dp.find_active_ik_target(arm, "Hips", depsgraph=vl.depsgraph) is None
          and _dp.find_active_ik_target(arm, "LowerLeg.L", depsgraph=vl.depsgraph) == "IK_Foot.L"
          and _dp.find_active_ik_target(arm, "Foot.L", depsgraph=vl.depsgraph) == "IK_Foot.L")
    # Opus #7 regression: twisting rotation-locked Hand.L rotates its active COPY_ROTATION controller IK_Hand.L!
    check("direct_pose_twist_resolves_ik_hand", _dp.resolve_twist_bone(arm, "Hand.L", depsgraph=vl.depsgraph) == "IK_Hand.L")
    q_ik_before = arm.pose.bones["IK_Hand.L"].rotation_quaternion.copy()
    _dp.twist_bone_local_axis(vl, arm, "Hand.L", 25.0)
    q_ik_after = arm.pose.bones["IK_Hand.L"].rotation_quaternion.copy()
    check("direct_pose_twist_rotates_ik_hand", abs(q_ik_before.rotation_difference(q_ik_after).angle) > 0.35)
    arm.pose.bones["IK_Hand.L"].rotation_quaternion = q_ik_before
    vl.update()
    r_dp_ik = _run_op(ctx, {
        "operation": "DIRECT_MESH_POSE",
        "armature": arm.name,
        "target_mesh": mesh_obj.name,
        "world_point": [0.35, 0.0, 1.40],
        "delta_xyz": [0.0, -0.18, 0.12],
        "twist_deg": 15.0,
        "pose_mode": "AUTO_IK",
    })
    check("direct_mesh_pose_active_ik_ok", r_dp_ik.get("ok") and r_dp_ik["measured"]["hit_bone"] is not None, r_dp_ik)
    # H1 regression: FULL_BODY_PUPPET must NEVER raise TypeError!
    r_dp_pub = _run_op(ctx, {
        "operation": "DIRECT_MESH_POSE",
        "armature": arm.name,
        "target_mesh": mesh_obj.name,
        "world_point": [0.35, 0.0, 1.40],
        "delta_xyz": [0.0, -0.05, 0.05],
        "pose_mode": "FULL_BODY_PUPPET",
    })
    check("direct_mesh_pose_full_body_puppet_ok", r_dp_pub.get("ok"), r_dp_pub)

    # 5. Per-Shot Non-Destructive Shot Sculpt (Capture -> Partial Retime H13 -> Remove) & Multi-Frame Sticky Pin (H8)
    r_sc = _run_op(ctx, {
        "operation": "SHOT_SCULPT_CAPTURE",
        "target_mesh": mesh_obj.name,
        "armature": arm.name,
        "sculpt_name": "Elbow Fix",
        "frame": 12,
        "ease_in": 3,
        "ease_out": 4,
        "strength": 1.0,
        "brush_strokes": [{
            "brush": "GRAB", "center": [0.30, 0.0, 1.35], "delta": [0.0, -0.05, 0.03], "radius": 0.35, "strength": 1.0,
        }],
    })
    check("shot_sculpt_capture_ok", r_sc.get("ok") and r_sc["measured"]["moved_vertices"] > 0, r_sc)
    sk_name = r_sc["measured"]["shape_key"]
    scene.frame_set(9)
    vl.update()
    val_start = mesh_obj.data.shape_keys.key_blocks[sk_name].value
    scene.frame_set(12)
    vl.update()
    val_peak = mesh_obj.data.shape_keys.key_blocks[sk_name].value
    check("shot_sculpt_envelope_animates", val_start < 0.05 and abs(val_peak - 1.0) < 0.05, (val_start, val_peak))

    # H13 regression: partial retime using original spaced name preserves ease_in=3, ease_out=4!
    r_rt = _run_op(ctx, {
        "operation": "SHOT_SCULPT_RETIME",
        "target_mesh": mesh_obj.name,
        "sculpt_name": "Elbow Fix",
        "frame": 14,
    })
    check("shot_sculpt_partial_retime_preserves_ease",
          r_rt.get("ok") and r_rt["measured"]["envelope_keys"] == [(11, 0.0), (14, 1.0), (18, 0.0)], r_rt)

    r_pin = _run_op(ctx, {
        "operation": "STICKY_PIN_APPLY",
        "target_mesh": mesh_obj.name,
        "armature": arm.name,
        "sculpt_name": "ShoulderPin",
        "frame_start": 4,
        "frame_end": 12,
        "step": 4,
        "pin_center": [0.25, 0.0, 1.35],
        "pin_radius": 0.35,
        "pin_target_world": [0.28, -0.04, 1.38],
    })
    check("sticky_pin_multiframe_ok", r_pin.get("ok") and r_pin["measured"]["sample_count"] == 3 and r_pin["measured"]["pinned_vertices"] > 0, r_pin)

    # Opus #13 + Opus Medium regressions: re-applying Sticky Pin with same name measures clean un-pinned start pose
    # (no double-displacement) and RETIME honors frame_start/frame_end!
    r_pin2 = _run_op(ctx, {
        "operation": "STICKY_PIN_APPLY",
        "target_mesh": mesh_obj.name,
        "armature": arm.name,
        "sculpt_name": "ShoulderPin",
        "frame_start": 4,
        "frame_end": 12,
        "step": 4,
        "vertex_indices": [0, 1, 2, 3],
        "pin_target_world": [0.32, -0.06, 1.40],
    })
    check("sticky_pin_reapply_ok", r_pin2.get("ok") and r_pin2["measured"]["pinned_vertices"] == 4, r_pin2)
    scene.frame_set(4)
    vl.update()
    ev_pin = mesh_obj.evaluated_get(vl.depsgraph)
    em_pin = ev_pin.to_mesh()
    try:
        c_pin = sum((mesh_obj.matrix_world @ em_pin.vertices[i].co for i in (0, 1, 2, 3)), Vector()) / 4.0
    finally:
        ev_pin.to_mesh_clear()
    err_pin_mm = (c_pin - Vector((0.32, -0.06, 1.40))).length * 1000.0
    check("sticky_pin_reapply_lands_on_target", err_pin_mm < 2.0, f"err_pin_mm={err_pin_mm:.3f}")

    r_pin_rt = _run_op(ctx, {
        "operation": "STICKY_PIN_APPLY",
        "sticky_op": "RETIME",
        "target_mesh": mesh_obj.name,
        "sculpt_name": "ShoulderPin",
        "frame_start": 6,
        "frame_end": 14,
    })
    check("sticky_pin_retime_updates_range",
          r_pin_rt.get("ok") and r_pin_rt["measured"]["frame_start"] == 6
          and r_pin_rt["measured"]["frame_end"] == 14 and r_pin_rt["measured"]["sample_frames"] == [6, 10, 14],
          r_pin_rt)

    r_rm = _run_op(ctx, {"operation": "SHOT_SCULPT_REMOVE", "target_mesh": mesh_obj.name, "sculpt_name": "Elbow Fix"})
    check("shot_sculpt_remove_ok", r_rm.get("ok") and sk_name not in mesh_obj.data.shape_keys.key_blocks, r_rm)

    # 6. Global Scene Deformers: Delta Mush (placed ABOVE Subsurf per Opus #12!), RBF Global, Voronoi Global
    sub = mesh_obj.modifiers.new("HeroSubsurf", "SUBSURF")
    sub.levels = 2
    r_dm = _run_op(ctx, {"operation": "DEFORMER_APPLY", "target_mesh": mesh_obj.name, "deformer_kind": "DELTA_MUSH", "smooth_iterations": 6})
    mod_names = [m.name for m in mesh_obj.modifiers]
    check("deformer_delta_mush_above_subsurf",
          r_dm.get("ok") and r_dm["measured"]["modifier"] in mod_names
          and mod_names.index(r_dm["measured"]["modifier"]) < mod_names.index("HeroSubsurf"),
          mod_names)

    ctrl_pairs = [
        {"rest": [0.0, 0.0, 0.0], "delta": [0.0, 0.0, 0.0]},
        {"rest": [0.4, 0.0, 1.5], "delta": [0.04, -0.02, 0.03]},
        {"rest": [-0.4, 0.0, 1.5], "delta": [-0.04, -0.02, 0.03]},
        {"rest": [0.0, 0.0, 1.72], "delta": [0.0, 0.0, 0.05]},
    ]
    r_rbf = _run_op(ctx, {"operation": "DEFORMER_APPLY", "target_mesh": mesh_obj.name, "deformer_kind": "RBF_GLOBAL", "control_pairs": ctrl_pairs})
    check("deformer_rbf_ok", r_rbf.get("ok") and r_rbf["measured"]["moved_vertices"] > 0, r_rbf)

    r_vor = _run_op(ctx, {"operation": "DEFORMER_APPLY", "target_mesh": mesh_obj.name, "deformer_kind": "VORONOI_GLOBAL", "control_pairs": ctrl_pairs})
    check("deformer_voronoi_ok", r_vor.get("ok") and r_vor["measured"]["moved_vertices"] > 0, r_vor)

    # 7. Live Pre-Subsurf AGCD Cage Streaming & Export (with active SUBSURF level 2 modifier!)
    cage_vcount_expected = len(mesh_obj.data.vertices)
    r_cs = _run_op(ctx, {
        "operation": "CAGE_STREAM_CONFIG",
        "target_mesh": mesh_obj.name,
        "enabled": True,
        "engine": "UNREAL",
        "subdiv_level": 2,
        "pre_subsurf": True,
        "push_now": True,
    })
    check("cage_stream_pre_subsurf_ok",
          r_cs.get("ok") and r_cs["measured"]["last_packet"]["vertex_count"] == cage_vcount_expected and sub.show_viewport,
          r_cs)

    cage_dir = OUT / "cage_export"
    r_ce = _run_op(ctx, {
        "operation": "CAGE_CACHE_EXPORT",
        "target_mesh": mesh_obj.name,
        "engine": "UNREAL",
        "subdiv_level": 1,
        "pre_subsurf": True,
        "export_format": "AGCD",
        "frame_start": 1,
        "frame_end": 5,
        "output_dir": str(cage_dir),
    })
    check("cage_cache_export_ok", r_ce.get("ok") and r_ce["measured"]["frame_count"] == 5, r_ce)
    agcd_file = Path(r_ce["measured"]["artifacts"][0])
    check("cage_agcd_file_valid", agcd_file.is_file() and agcd_file.stat().st_size == 5 * (24 + cage_vcount_expected * 12))
    first_dec = decode_cage_frame(agcd_file.read_bytes()[:24 + cage_vcount_expected * 12])
    check("cage_agcd_decodes_cleanly", first_dec["engine"] == "UNREAL" and first_dec["vertex_count"] == cage_vcount_expected)

    # 8. Zero-Mutation Playback Cache (verify source vertices & modifier viewport flags are untouched!)
    orig_v0 = tuple(mesh_obj.data.vertices[0].co)
    orig_mod_flags = [(m.name, m.show_viewport) for m in mesh_obj.modifiers]
    r_pb = _run_op(ctx, {
        "operation": "PLAYBACK_CACHE_OP",
        "cache_op": "BUILD",
        "target_mesh": mesh_obj.name,
        "frame_start": 1,
        "frame_end": 6,
    })
    check("zm_playback_build_ok",
          r_pb.get("ok") and r_pb["measured"]["frame_count"] == 6 and r_pb["measured"]["zero_mutation"]
          and not r_pb["measured"]["stale"], r_pb)
    check("zm_playback_zero_source_mutation",
          tuple(mesh_obj.data.vertices[0].co) == orig_v0 and [(m.name, m.show_viewport) for m in mesh_obj.modifiers] == orig_mod_flags)
    r_ps = _run_op(ctx, {"operation": "PLAYBACK_CACHE_OP", "cache_op": "SCRUB", "frame": 3})
    r_ps2 = _run_op(ctx, {"operation": "PLAYBACK_CACHE_OP", "cache_op": "SCRUB", "frame": 5})
    # Also verify direct Blender timeline frame_set keeps cache fresh, and the VERY FIRST vertex edit after scrub marks it stale!
    scene.frame_set(4)
    vl.update()
    r_st_after_set = _run_op(ctx, {"operation": "PLAYBACK_CACHE_OP", "cache_op": "STATUS"})
    check("zm_playback_scrub_hit_not_false_stale",
          r_ps.get("ok") and r_ps["measured"]["cache_hit"]
          and not r_ps["measured"]["stale"] and not r_ps2["measured"]["stale"]
          and not r_st_after_set["measured"]["stale"],
          (r_ps, r_ps2, r_st_after_set))
    # Opus Pass-3 MEDIUM #3: first vertex edit right after a scrub MUST mark cache stale immediately!
    saved_v0 = mesh_obj.data.vertices[0].co.copy()
    mesh_obj.data.vertices[0].co.z += 0.05
    mesh_obj.data.update()
    vl.update()
    r_st_vtx = _run_op(ctx, {"operation": "PLAYBACK_CACHE_OP", "cache_op": "STATUS"})
    check("zm_playback_first_vertex_edit_after_scrub_marks_stale", r_st_vtx.get("ok") and r_st_vtx["measured"]["stale"], r_st_vtx)
    mesh_obj.data.vertices[0].co = saved_v0
    mesh_obj.data.update()
    vl.update()
    # Rebuild & verify shifting a real keyframe also invalidates the cache!
    _run_op(ctx, {"operation": "PLAYBACK_CACHE_OP", "cache_op": "BUILD", "target_mesh": mesh_obj.name, "frame_start": 1, "frame_end": 6})
    arm.pose.bones["UpperArm.L"].rotation_euler = (0.0, 0.0, 0.77)
    arm.pose.bones["UpperArm.L"].keyframe_insert(data_path="rotation_euler", frame=4)
    r_st_dirty = _run_op(ctx, {"operation": "PLAYBACK_CACHE_OP", "cache_op": "STATUS"})
    check("zm_playback_detects_real_keyframe_edit", r_st_dirty.get("ok") and r_st_dirty["measured"]["stale"], r_st_dirty)
    _run_op(ctx, {"operation": "PLAYBACK_CACHE_OP", "cache_op": "CLEAR"})

    # 9. Multi-Shot Sequence Viewer (Cameras + Timeline Markers + Muted Safe VSE Strips C6 + Take Precedence Opus #14)
    cam_a_data = bpy.data.cameras.new("Cam_Wide")
    cam_a = bpy.data.objects.new("Cam_Wide", cam_a_data)
    scene.collection.objects.link(cam_a)
    cam_b_data = bpy.data.cameras.new("Cam_Close")
    cam_b = bpy.data.objects.new("Cam_Close", cam_b_data)
    scene.collection.objects.link(cam_b)

    from angelo_agent import takes_engine
    scene.camera = cam_a
    scene.frame_start, scene.frame_end = 1, 12
    takes_engine.create_or_update_take(scene, "WideTake", overrides={"camera": cam_a.name, "frame_start": 1, "frame_end": 12})

    r_s1 = _run_op(ctx, {"operation": "SEQUENCE_SHOT_OP", "sequence_op": "ADD", "shot_name": "SH01", "camera_object": cam_a.name, "frame_start": 1, "frame_end": 12})
    r_s2 = _run_op(ctx, {"operation": "SEQUENCE_SHOT_OP", "sequence_op": "ADD", "shot_name": "SH02", "camera_object": cam_b.name, "frame_start": 13, "frame_end": 24, "take_name": "WideTake"})
    check("sequence_add_ok", r_s1.get("ok") and r_s2.get("ok") and r_s2["measured"]["shot_count"] == 2)
    r_sw = _run_op(ctx, {"operation": "SEQUENCE_SHOT_OP", "sequence_op": "SWITCH", "shot_name": "SH02"})
    check("sequence_switch_take_preserves_shot_cam_and_range",
          r_sw.get("ok") and r_sw["measured"]["take_applied"] == "WideTake"
          and scene.camera == cam_b and scene.frame_start == 13 and scene.frame_end == 24,
          r_sw)
    r_vse = _run_op(ctx, {"operation": "SEQUENCE_SHOT_OP", "sequence_op": "SYNC_VSE"})
    strips = getattr(scene.sequence_editor, "strips", None) or getattr(scene.sequence_editor, "sequences", ())
    angelo_strips = [s for s in strips if s.name.startswith("AngeloShot_")]
    check("sequence_vse_sync_muted_safe",
          r_vse.get("ok") and r_vse["measured"]["markers_synced"] == 2 and len(angelo_strips) == 2 and all(s.mute for s in angelo_strips),
          r_vse)

    # 10. Read-Only INSPECT captures complete studio state cleanly
    r_insp = _run_op(ctx, {"operation": "INSPECT", "armature": arm.name, "target_mesh": mesh_obj.name})
    check("inspect_complete",
          r_insp.get("ok")
          and not r_insp.get("scene_changed")
          and len(r_insp["measured"]["ref_layers"]) == 1
          and len(r_insp["measured"]["skin_layers"]) == 2
          and len(r_insp["measured"]["sticky_pin_layers"]) == 1
          and len(r_insp["measured"]["sequence_shots"]) == 2,
          r_insp["measured"])

    # Opus Low regression: SEQUENCE_SHOT_OP(REMOVE) cleans up the matching VSE strip too!
    r_srm = _run_op(ctx, {"operation": "SEQUENCE_SHOT_OP", "sequence_op": "REMOVE", "shot_name": "SH02"})
    strips_after = getattr(scene.sequence_editor, "strips", None) or getattr(scene.sequence_editor, "sequences", ())
    check("sequence_remove_cleans_vse_strip",
          r_srm.get("ok") and not any(s.name == "AngeloShot_SH02" for s in strips_after),
          [s.name for s in strips_after])

    # Cleanup live frame handler cleanly before exit.
    _run_op(ctx, {"operation": "CAGE_STREAM_CONFIG", "enabled": False})


def main():
    ok = False
    err = ""
    try:
        run_suite()
        ok = True
    except Exception:
        err = traceback.format_exc()
        print(err, file=sys.stderr)
    REPORT.write_text(json.dumps({"success": ok, "error": err, "checks": RESULTS}, indent=2), encoding="utf-8")
    if ok:
        print(f"ANGELO_RIG_ANIM_STUDIO_E2E_OK ({len(RESULTS)} checks)")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
