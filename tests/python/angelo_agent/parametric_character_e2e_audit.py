# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Adversarial live Blender 5.3.1 E2E audit regressions for Angelo v4.1.0 Parametric Character."""

import bmesh
import bpy
import numpy as np

from angelo_agent import scene_settings
from angelo_agent.studios.parametric_character import anchors as bary_anchors, secondary_chains as sc_mod
from angelo_agent.studios.parametric_character.spec import (
    COSTUME_TRIM_META_PROP,
    SECONDARY_CHAIN_BONE_PREFIX,
)


def _bsdf_rgb(obj):
    mat = obj.material_slots[0].material if obj.material_slots else None
    if mat is None or mat.node_tree is None:
        return None
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    return tuple(float(c) for c in bsdf.inputs["Base Color"].default_value[:3]) if bsdf else None


def _v400_meas(res):
    live = (res.get("live_receipts") or {}).get("v400_live_ops") or ()
    if live and isinstance(live[0], dict) and live[0].get("measured"):
        return live[0]["measured"]
    ops_r = res.get("operation_results") or ()
    return ops_r[0].get("measured") if ops_r else None


def _make_named_rig(scene, name, bone_defs):
    arm_data = bpy.data.armatures.new(name)
    arm_obj = bpy.data.objects.new(name, arm_data)
    scene.collection.objects.link(arm_obj)
    vl = bpy.context.view_layer
    vl.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        eb = arm_data.edit_bones
        created = {}
        for bname, head, tail, parent, use_deform in bone_defs:
            b = eb.new(bname)
            b.head, b.tail = head, tail
            b.use_deform = use_deform
            if parent and parent in created:
                b.parent = created[parent]
            created[bname] = b
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    return arm_obj


def run_audit_regressions(scene, run_prog, handle_fn, world_verts_fn, body_obj, arm_obj, skirt_obj, hair_obj):
    """Verify every Dual XHigh adversarial counterexample live in Blender 5.3.1."""
    scene_h = scene_settings.scene_handle(scene)
    body_h = handle_fn(body_obj)
    arm_h = handle_fn(arm_obj)
    skirt_h = handle_fn(skirt_obj)
    hair_h = handle_fn(hair_obj)

    # A. Track 2 on transformed + 0.01-scaled head + custom hex curve color + dedicated pupil accent + all-quad!
    res_xf = run_prog([
        {"kind": "anime_character_base", "target": None, "parameters": {"alias": "xf_hero", "name": "ScaledHeadHero", "style": "CHIBI", "height_m": 1.3}},
    ])
    assert res_xf.get("success") is True, res_xf
    xf_body = scene.objects["ScaledHeadHero"]
    xf_body.location = (2.0, -1.5, 0.4)
    xf_body.rotation_euler = (0.0, 0.0, 1.1)
    xf_body.scale = (0.01, 0.01, 0.01)
    bpy.context.view_layer.update()
    res_xf_eye = run_prog([
        {
            "kind": "anime_eye_kit",
            "target": handle_fn(xf_body),
            "parameters": {
                "alias": "xf_eye", "name_prefix": "ScaledHero_Eyes",
                "face_curve_preset": "IDOL_STAR", "pupil_shape": "STAR",
                "face_curves_mm": [{"role": "BLUSH_ARC", "points_mm": [[22.0, -15.0], [38.0, -17.0]], "color": "#FF66AA"}],
            },
        },
    ], read_objs=[xf_body])
    assert res_xf_eye.get("success") is True, res_xf_eye
    xf_eye = scene.objects["ScaledHero_Eyes"]
    assert all(len(p.vertices) == 4 for p in xf_eye.data.polygons), "Scaled eye kit with star pupil must stay 100% quad"
    assert any("PupilAccent" in m.name for m in xf_eye.data.materials if m), [m.name for m in xf_eye.data.materials if m]
    assert any("Curve_BLUSH_ARC" in m.name for m in xf_eye.data.materials if m), [m.name for m in xf_eye.data.materials if m]
    xf_drift = bary_anchors.measure_anchor_drift_mm(xf_eye, xf_body)
    assert xf_drift is not None and xf_drift < 0.05, f"Transformed 0.01-scale head drift={xf_drift} mm"
    # Direct operator angelo.anime_face_curves also works cleanly!
    bpy.context.view_layer.objects.active = xf_body
    assert bpy.ops.angelo.anime_face_curves("EXEC_DEFAULT", True, head_name=xf_body.name, name_prefix="DirectFaceKit", face_curve_preset="SOFT_SHOJO", pupil_shape="HEART") == {"FINISHED"}

    # B. Track 1: Shared material decoy isolation + non-compounding 2x cascade_armature + hair hue commit & reset!
    decoy_mesh = bpy.data.meshes.new("DecoyMatMesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=0.1)
    bm.to_mesh(decoy_mesh)
    bm.free()
    decoy_obj = bpy.data.objects.new("SharedMatDecoy", decoy_mesh)
    scene.collection.objects.link(decoy_obj)
    decoy_mesh.materials.append(hair_obj.data.materials[0])
    decoy_rgb_before = _bsdf_rgb(decoy_obj)
    hair_rgb_rest = _bsdf_rgb(hair_obj)
    arm_thigh_rest = np.array(arm_obj.data.bones["Thigh.L"].head_local)

    arm_positions = []
    for _repeat in range(2):
        res_2x = run_prog([
            {
                "kind": "char_proportion_sculpt", "target": body_h,
                "parameters": {
                    "body_fat": 0.5, "hair_hue_shift": 0.25, "armature": arm_h,
                    "cascade_armature": True, "cascade_hair": hair_h, "save_recipe": True,
                },
            },
        ], write_objs=[body_obj, arm_obj, hair_obj])
        assert res_2x.get("success") is True, res_2x
        arm_positions.append(np.array(arm_obj.data.bones["Thigh.L"].head_local))
    # 2nd identical apply MUST NOT compound on top of 1st!
    assert float(np.linalg.norm(arm_positions[1] - arm_positions[0]) * 1000.0) < 0.05, arm_positions
    # Committed live hair socket RGB MUST actually have changed (Astra P0-05)!
    hair_rgb_shifted = _bsdf_rgb(hair_obj)
    assert max(abs(a - b) for a, b in zip(hair_rgb_shifted, hair_rgb_rest)) > 0.05, (hair_rgb_rest, hair_rgb_shifted)
    # Decoy sharing original material MUST remain untouched!
    assert max(abs(a - b) for a, b in zip(_bsdf_rgb(decoy_obj), decoy_rgb_before)) < 1e-4

    # Reset with body_fat=0.0, hair_hue_shift=0.0, cascade_armature=True restores rig + hair RGB!
    res_rst = run_prog([
        {
            "kind": "char_proportion_sculpt", "target": body_h,
            "parameters": {
                "body_fat": 0.0, "hair_hue_shift": 0.0, "armature": arm_h,
                "cascade_armature": True, "cascade_hair": hair_h, "save_recipe": True,
            },
        },
    ], write_objs=[body_obj, arm_obj, hair_obj])
    assert res_rst.get("success") is True, res_rst
    arm_rst_err_mm = float(np.linalg.norm(np.array(arm_obj.data.bones["Thigh.L"].head_local) - arm_thigh_rest) * 1000.0)
    assert arm_rst_err_mm < 0.05, f"Armature compounded on 2x + reset: {arm_rst_err_mm} mm"
    hair_rgb_reset = _bsdf_rgb(hair_obj)
    assert max(abs(a - b) for a, b in zip(hair_rgb_reset, hair_rgb_rest)) < 0.02, (hair_rgb_rest, hair_rgb_reset)

    # C. Track 3: Direct ANGELO_OT_garment_procedural_shell COSTUME_TRIM_INSPECT does ZERO mesh writes!
    bpy.context.view_layer.objects.active = skirt_obj
    attrs_before = set(skirt_obj.data.attributes.keys())
    assert bpy.ops.angelo.garment_procedural_shell("EXEC_DEFAULT", True, target_name=skirt_obj.name, operation="COSTUME_TRIM_INSPECT") == {"FINISHED"}
    assert set(skirt_obj.data.attributes.keys()) == attrs_before, "Direct COSTUME_TRIM_INSPECT mutated mesh attributes!"

    # garment_trim_shade(costume_trim="RIBBON_BOW") spawns anchored bow!
    res_gts = run_prog([
        {"kind": "garment_trim_shade", "target": skirt_h, "parameters": {"costume_trim": "RIBBON_BOW", "costume_trim_zone": "BACK_WAIST", "costume_trim_color": "#ff3388"}},
    ], write_objs=[skirt_obj])
    assert res_gts.get("success") is True, res_gts
    assert res_gts["operation_results"][0].get("costume_trim", {}).get("trim_count", 0) >= 1

    # Same-program COSTUME_TRIM_ADD(alias="temp_bow") -> COSTUME_TRIM_REMOVE succeeds without ReferenceError!
    res_add_rem = run_prog([
        {"kind": "garment_procedural_shell", "target": body_h, "parameters": {"operation": "COSTUME_TRIM_ADD", "trim_kind": "STAR_ORNAMENT", "trim_zone": "COLLAR", "alias": "temp_star"}},
        {"kind": "garment_procedural_shell", "target": body_h, "parameters": {"operation": "COSTUME_TRIM_REMOVE"}},
    ], write_objs=[body_obj])
    assert res_add_rem.get("success") is True, res_add_rem

    # Rollback safety: add a trim, test PREVIEW non-mutation AND real commit_staged_trim_removals undo_journal rollback!
    res_add1 = run_prog([
        {"kind": "garment_procedural_shell", "target": body_h, "parameters": {"operation": "COSTUME_TRIM_ADD", "trim_kind": "RIBBON_BOW", "trim_zone": "CHEST_CENTER"}},
    ], write_objs=[body_obj])
    assert res_add1.get("success") is True
    live_bows = [o.name for o in scene.objects if COSTUME_TRIM_META_PROP in o and "IdolHero" in str(o.get(COSTUME_TRIM_META_PROP, ""))]
    assert live_bows, "Expected live trim before rollback test"
    res_prev_rem = run_prog([
        {"kind": "garment_procedural_shell", "target": body_h, "parameters": {"operation": "COSTUME_TRIM_REMOVE"}},
    ], mode="PREVIEW", write_objs=[body_obj])
    assert res_prev_rem.get("success") is True
    assert all(n in scene.objects for n in live_bows), "PREVIEW COSTUME_TRIM_REMOVE mutated live trims!"
    # Exercise real rollback journal closure on live scene (must unlink on apply and 100% restore on rollback)!
    from types import SimpleNamespace
    from angelo_agent.studios.parametric_character import costume_trims as ct_mod
    rb_journal = []
    fake_stage = SimpleNamespace(extras={"v410_trim_removals": [{"host_name": body_obj.name, "victim_names": list(live_bows)}]})
    ct_mod.commit_staged_trim_removals(fake_stage, scene, rb_journal)
    assert all(n not in scene.objects for n in live_bows), "commit_staged_trim_removals did not unlink live trims"
    for fn in reversed(rb_journal):
        fn()
    assert all(n in scene.objects for n in live_bows), "Rollback journal failed to restore 100% of live trims!"

    # D. Track 4: Pre-weighted garment <= 4 live mesh influences + 8x4 -> 6x3 shrink rebuild + 2-mesh non-clobbering + VRM 1.0 + Mixamo/UE5/MMD!
    # Seed pre-existing artist weights on skirt_obj (Thigh.L + Thigh.R)
    for gname in ("Thigh.L", "Thigh.R"):
        vg = skirt_obj.vertex_groups.get(gname) or skirt_obj.vertex_groups.new(name=gname)
        vg.add(list(range(len(skirt_obj.data.vertices))), 0.5, "REPLACE")
    res_b8 = run_prog([
        {
            "kind": "rig_anim_studio_ops", "target": scene_h,
            "parameters": {
                "operation": "SECONDARY_CHAIN_BUILD", "target_mesh": skirt_h, "armature": arm_h,
                "body_object": body_h, "chain_layout": "RADIAL_SKIRT", "chain_count": 8, "segments_per_chain": 4, "add_colliders": True,
            },
        },
    ], write_objs=[arm_obj, skirt_obj], read_objs=[body_obj], bind_scene="write")
    assert res_b8.get("success") is True, res_b8
    # Measure ACTUAL live Blender mesh deform weights (must be <= 4 influences & sum ~1.0)!
    deform_names = {b.name for b in arm_obj.data.bones if b.use_deform}
    max_inf, max_sum_err = 0, 0.0
    for v in skirt_obj.data.vertices:
        ws = [g.weight for g in v.groups if skirt_obj.vertex_groups[g.group].name in deform_names and g.weight > 1e-6]
        max_inf = max(max_inf, len(ws))
        if ws:
            max_sum_err = max(max_sum_err, abs(sum(ws) - 1.0))
    assert max_inf <= 4 and max_sum_err < 1e-2, (max_inf, max_sum_err)
    # Real angelo_vrm.springs & colliders populated AND survive vrm_studio_ops(VALIDATE)!
    vrm_cfg = getattr(arm_obj.data, "angelo_vrm", None)
    assert vrm_cfg is not None and len(vrm_cfg.springs) >= 8 and len(vrm_cfg.colliders) >= 2
    res_vrm_val = run_prog([
        {"kind": "vrm_studio_ops", "target": scene_h, "parameters": {"operation": "VALIDATE", "armature": arm_h}},
    ], read_objs=[arm_obj], bind_scene="read")
    assert res_vrm_val.get("success") is True, res_vrm_val

    # Shrink rebuild 8x4 -> 6x3 MUST drop bone count from 32 to 18 (0 orphans)!
    res_b6 = run_prog([
        {
            "kind": "rig_anim_studio_ops", "target": scene_h,
            "parameters": {
                "operation": "SECONDARY_CHAIN_BUILD", "target_mesh": skirt_h, "armature": arm_h,
                "body_object": body_h, "chain_layout": "RADIAL_SKIRT", "chain_count": 6, "segments_per_chain": 3,
            },
        },
    ], write_objs=[arm_obj, skirt_obj], read_objs=[body_obj], bind_scene="write")
    assert res_b6.get("success") is True, res_b6
    assert sum(1 for b in arm_obj.data.bones if b.name.startswith(SECONDARY_CHAIN_BONE_PREFIX)) == 18

    # Second mesh on SAME armature MUST NOT clobber first mesh's 18 bones!
    res_b_hair = run_prog([
        {
            "kind": "rig_anim_studio_ops", "target": scene_h,
            "parameters": {
                "operation": "SECONDARY_CHAIN_BUILD", "target_mesh": hair_h, "armature": arm_h,
                "chain_layout": "HAIR_PONYTAIL", "chain_count": 2, "segments_per_chain": 3, "add_colliders": False,
            },
        },
    ], write_objs=[arm_obj, hair_obj], bind_scene="write")
    assert res_b_hair.get("success") is True, res_b_hair
    assert sum(1 for b in arm_obj.data.bones if b.name.startswith(SECONDARY_CHAIN_BONE_PREFIX)) == 24

    # Remove ONLY hair secondary chains -> skirt's 18 bones survive untouched!
    res_r_hair = run_prog([
        {"kind": "rig_anim_studio_ops", "target": scene_h, "parameters": {"operation": "SECONDARY_CHAIN_REMOVE", "armature": arm_h, "target_mesh": hair_h}},
    ], write_objs=[arm_obj, hair_obj], bind_scene="write")
    assert res_r_hair.get("success") is True, res_r_hair
    assert sum(1 for b in arm_obj.data.bones if b.name.startswith(SECONDARY_CHAIN_BONE_PREFIX)) == 18

    # Mixamo / UE5 (with twist bone exclusion!) / MMD collider bone resolution!
    for rig_name, defs, exp_parent, exp_col_cnt in (
        ("MixamoRig", [
            ("mixamorig:Hips", (0, 0, 0.9), (0, 0, 1.05), None, True),
            ("mixamorig:LeftUpLeg", (0.09, 0, 0.88), (0.09, 0, 0.48), "mixamorig:Hips", True),
            ("mixamorig:RightUpLeg", (-0.09, 0, 0.88), (-0.09, 0, 0.48), "mixamorig:Hips", True),
        ], "mixamorig:Hips", 3),
        ("UE5Rig", [
            ("root", (0, 0, 0.0), (0, 0, 0.1), None, False),
            ("pelvis", (0, 0, 0.9), (0, 0, 1.05), "root", True),
            ("thigh_l", (0.09, 0, 0.88), (0.09, 0, 0.48), "pelvis", True),
            ("thigh_twist_01_l", (0.09, 0, 0.72), (0.09, 0, 0.58), "thigh_l", True),
            ("thigh_r", (-0.09, 0, 0.88), (-0.09, 0, 0.48), "pelvis", True),
        ], "pelvis", 3),
        ("MMDRig", [
            ("全ての親", (0, 0, 0.0), (0, 0, 0.1), None, False),
            ("下半身", (0, 0, 0.9), (0, 0, 0.82), "全ての親", True),
            ("左足", (0.09, 0, 0.88), (0.09, 0, 0.48), "下半身", True),
            ("右足", (-0.09, 0, 0.88), (-0.09, 0, 0.48), "下半身", True),
        ], "下半身", 3),
    ):
        r_arm = _make_named_rig(scene, rig_name, defs)
        assert sc_mod._find_parent_bone_name(r_arm, "RADIAL_SKIRT") == exp_parent, rig_name
        cols = sc_mod.synthesize_body_colliders(r_arm, body_obj, "RADIAL_SKIRT")
        assert len(cols) == exp_col_cnt, (rig_name, cols)
        assert not any("twist" in c["bone"].lower() for c in cols), (rig_name, cols)
