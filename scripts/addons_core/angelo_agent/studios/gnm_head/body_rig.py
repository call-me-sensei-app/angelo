# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 Armature, 28-helper swing-twist driver rig & mesh builder for Google GNM Body v4.0."""

from __future__ import annotations

from contextlib import contextmanager
import json
import math

import bpy
from mathutils import Matrix, Vector
import numpy as np

from .materials import (
    build_unified_gnm_materials,
    ensure_preview_green_material,
    paint_anatomical_skin_tint,
)
from .openxr_bridge import ARKIT_52_EXPRESSIONS, OPENXR_68_EXPRESSIONS

GNM_BODY_META_PROP = "angelo_gnm_body_v1"
GNM_HEAD_META_PROP = "angelo_gnm_head_v1"

# Rigify-style canonical Blender names for all 64 GNM Body control joints.
# Avoids shipping raw GNM names (e.g. 'left_leg' is thigh, which vrm_mapping matches as lower leg!).
GNM_TO_BLENDER_BONE = {
    "hips": "hips",
    "spine_1": "spine",
    "spine_2": "spine.001",
    "spine_3": "spine.002",
    "neck": "neck",
    "head": "head",
    "left_eye": "eye.L",
    "right_eye": "eye.R",
    "left_shoulder": "shoulder.L",
    "left_arm": "upper_arm.L",
    "left_elbow": "forearm.L",
    "left_hand": "hand.L",
    "right_shoulder": "shoulder.R",
    "right_arm": "upper_arm.R",
    "right_elbow": "forearm.R",
    "right_hand": "hand.R",
    "left_leg": "thigh.L",
    "left_knee": "shin.L",
    "left_foot": "foot.L",
    "left_toe_base": "toe.L",
    "right_leg": "thigh.R",
    "right_knee": "shin.R",
    "right_foot": "foot.R",
    "right_toe_base": "toe.R",
}
for _side, _sfx in (("left", "L"), ("right", "R")):
    for _gnm_f, _rig_f in (
        ("thumb", "thumb"),
        ("index", "f_index"),
        ("middle", "f_middle"),
        ("ring", "f_ring"),
        ("pinky", "f_pinky"),
    ):
        for _k in (1, 2, 3, 4):
            GNM_TO_BLENDER_BONE[f"{_side}_hand_{_gnm_f}_{_k}"] = f"{_rig_f}.0{_k}.{_sfx}"

# Exact VRM 1.0 humanoid property table populated onto arm.data.angelo_vrm.humanoid
GNM_TO_VRM1_HUMANOID = {
    "hips": "hips",
    "spine_1": "spine",
    "spine_2": "chest",
    "spine_3": "upperChest",
    "neck": "neck",
    "head": "head",
    "left_eye": "leftEye",
    "right_eye": "rightEye",
    "left_shoulder": "leftShoulder",
    "left_arm": "leftUpperArm",
    "left_elbow": "leftLowerArm",
    "left_hand": "leftHand",
    "right_shoulder": "rightShoulder",
    "right_arm": "rightUpperArm",
    "right_elbow": "rightLowerArm",
    "right_hand": "rightHand",
    "left_leg": "leftUpperLeg",
    "left_knee": "leftLowerLeg",
    "left_foot": "leftFoot",
    "left_toe_base": "leftToes",
    "right_leg": "rightUpperLeg",
    "right_knee": "rightLowerLeg",
    "right_foot": "rightFoot",
    "right_toe_base": "rightToes",
    # Left fingers (VRM 1.0 uses 3 bones per finger; GNM's *_4 is distal tip)
    "left_hand_thumb_1": "leftThumbMetacarpal",
    "left_hand_thumb_2": "leftThumbProximal",
    "left_hand_thumb_3": "leftThumbDistal",
    "left_hand_index_1": "leftIndexProximal",
    "left_hand_index_2": "leftIndexIntermediate",
    "left_hand_index_3": "leftIndexDistal",
    "left_hand_middle_1": "leftMiddleProximal",
    "left_hand_middle_2": "leftMiddleIntermediate",
    "left_hand_middle_3": "leftMiddleDistal",
    "left_hand_ring_1": "leftRingProximal",
    "left_hand_ring_2": "leftRingIntermediate",
    "left_hand_ring_3": "leftRingDistal",
    "left_hand_pinky_1": "leftLittleProximal",
    "left_hand_pinky_2": "leftLittleIntermediate",
    "left_hand_pinky_3": "leftLittleDistal",
    # Right fingers
    "right_hand_thumb_1": "rightThumbMetacarpal",
    "right_hand_thumb_2": "rightThumbProximal",
    "right_hand_thumb_3": "rightThumbDistal",
    "right_hand_index_1": "rightIndexProximal",
    "right_hand_index_2": "rightIndexIntermediate",
    "right_hand_index_3": "rightIndexDistal",
    "right_hand_middle_1": "rightMiddleProximal",
    "right_hand_middle_2": "rightMiddleIntermediate",
    "right_hand_middle_3": "rightMiddleDistal",
    "right_hand_ring_1": "rightRingProximal",
    "right_hand_ring_2": "rightRingIntermediate",
    "right_hand_ring_3": "rightRingDistal",
    "right_hand_pinky_1": "rightLittleProximal",
    "right_hand_pinky_2": "rightLittleIntermediate",
    "right_hand_pinky_3": "rightLittleDistal",
}

# Preferred primary child for computing each bone's rest tail cleanly
_PRIMARY_CHILD = {
    "hips": "spine_1",
    "spine_1": "spine_2",
    "spine_2": "spine_3",
    "spine_3": "neck",
    "neck": "head",
    "left_shoulder": "left_arm",
    "left_arm": "left_elbow",
    "left_elbow": "left_hand",
    "left_hand": "left_hand_middle_1",
    "right_shoulder": "right_arm",
    "right_arm": "right_elbow",
    "right_elbow": "right_hand",
    "right_hand": "right_hand_middle_1",
    "left_leg": "left_knee",
    "left_knee": "left_foot",
    "left_foot": "left_toe_base",
    "right_leg": "right_knee",
    "right_knee": "right_foot",
    "right_foot": "right_toe_base",
}


def _blender_name_for_control(gnm_joint_name: str) -> str:
    return GNM_TO_BLENDER_BONE.get(gnm_joint_name, gnm_joint_name)


def _blender_name_for_twist_helper(deform_row_name: str, control_joint_name: str, twist_fraction: float) -> str:
    """Assign a unique, readable Rigify-style name for each of the 28 twist-driven helper bones."""
    base_b = _blender_name_for_control(control_joint_name)
    stem, dot, sfx = base_b.rpartition(".")
    if not dot:
        stem, sfx = base_b, ""
    suffix = f".{sfx}" if sfx else ""
    if deform_row_name == control_joint_name:
        # Proximal 0.0-fraction twist-canceling row (upper_arm / thigh): separate helper from control bone!
        return f"{stem}_twist_0{suffix}"
    # Explicit twist_1 / twist_2 / twist_3 helpers
    parts = deform_row_name.rsplit("_", 1)
    idx_tok = parts[1] if len(parts) == 2 and parts[1].isdigit() else str(int(round(twist_fraction * 4.0)))
    return f"{stem}_twist_{idx_tok}{suffix}"


def _compute_control_bone_tails(
    joint_names: list[str],
    joint_parents: list[int],
    joint_positions: np.ndarray,
) -> np.ndarray:
    """Compute clean anatomical tail positions for all 64 control joints in Blender Z-up space."""
    n = len(joint_names)
    idx_by_name = {nm: i for i, nm in enumerate(joint_names)}
    children: list[list[int]] = [[] for _ in range(n)]
    for i, p in enumerate(joint_parents):
        if 0 <= p < n:
            children[p].append(i)

    tails = np.zeros((n, 3), dtype=np.float64)
    for i, nm in enumerate(joint_names):
        head = joint_positions[i].astype(np.float64)
        p_child = _PRIMARY_CHILD.get(nm)
        if p_child and p_child in idx_by_name:
            tail = joint_positions[idx_by_name[p_child]].astype(np.float64)
        elif nm == "head":
            tail = head + np.array([0.0, 0.0, 0.16], dtype=np.float64)
        elif nm in ("left_eye", "right_eye"):
            tail = head + np.array([0.0, -0.025, 0.0], dtype=np.float64)
        elif nm in ("left_toe_base", "right_toe_base"):
            tail = head + np.array([0.0, -0.065, 0.0], dtype=np.float64)
        elif len(children[i]) == 1:
            tail = joint_positions[children[i][0]].astype(np.float64)
        elif children[i]:
            tail = joint_positions[children[i]].astype(np.float64).mean(axis=0)
        else:
            p = joint_parents[i]
            if 0 <= p < n:
                seg = head - joint_positions[p].astype(np.float64)
                nrm = float(np.linalg.norm(seg))
                tail = head + (seg / nrm) * max(0.018, 0.55 * nrm) if nrm > 1e-5 else head + np.array([0.0, 0.0, 0.02])
            else:
                tail = head + np.array([0.0, 0.0, 0.10])
        if float(np.linalg.norm(tail - head)) < 1e-4:
            tail = head + np.array([0.0, 0.0, 0.03], dtype=np.float64)
        tails[i] = tail
    return tails


def _install_twist_driver(arm_obj, helper_name: str, driver_bone_name: str, twist_scale: float, axis_in_driver: tuple[float, float, float]):
    """Install a simple-expression Blender driver (auto-run-safe, IK-compatible) matching GNM's exact swing-twist formula."""
    pb = arm_obj.pose.bones[helper_name]
    pb.rotation_mode = "XYZ"
    try:
        pb.driver_remove("rotation_euler", 1)
    except Exception:
        pass
    fcurve = pb.driver_add("rotation_euler", 1)
    drv = fcurve.driver
    drv.type = "SCRIPTED"
    for v in list(drv.variables):
        drv.variables.remove(v)

    for var_name, ttype in (("w", "ROT_W"), ("x", "ROT_X"), ("y", "ROT_Y"), ("z", "ROT_Z")):
        var = drv.variables.new()
        var.name = var_name
        var.type = "TRANSFORMS"
        tgt = var.targets[0]
        tgt.id = arm_obj
        tgt.bone_target = driver_bone_name
        tgt.transform_type = ttype
        tgt.transform_space = "LOCAL_SPACE"
        tgt.rotation_mode = "QUATERNION"

    ax, ay, az = (float(axis_in_driver[0]), float(axis_in_driver[1]), float(axis_in_driver[2]))
    s2 = 2.0 * float(twist_scale)
    terms = []
    if abs(ax) > 1e-7:
        terms.append(f"({ax:.7f})*x")
    if abs(ay) > 1e-7:
        terms.append(f"({ay:.7f})*y")
    if abs(az) > 1e-7:
        terms.append(f"({az:.7f})*z")
    dot_expr = "+".join(terms) if terms else "0.0"
    # Simple expression only (arithmetic + atan2 + abs + ternary): auto-run-safe AND immune to w<0 quaternion double-cover flip!
    drv.expression = f"({s2:.7f})*atan2(-({dot_expr}) if w<0 else ({dot_expr}),abs(w))"


@contextmanager
def _edit_armature_bones(scene, arm_obj):
    """Safely enter Edit Mode on ``arm_obj`` (exiting any prior non-OBJECT mode) and restore active object & mode."""
    vl = bpy.context.view_layer
    prev_act = vl.objects.active
    prev_mode = getattr(prev_act, "mode", "OBJECT") if prev_act is not None else "OBJECT"
    entered = False
    try:
        if prev_act is not None and prev_mode != "OBJECT":
            try:
                with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=prev_act, object=prev_act):
                    bpy.ops.object.mode_set(mode="OBJECT")
            except Exception:
                bpy.ops.object.mode_set(mode="OBJECT")
        vl.objects.active = arm_obj
        with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=arm_obj, object=arm_obj):
            bpy.ops.object.mode_set(mode="EDIT")
            entered = True
            yield arm_obj.data.edit_bones
    finally:
        if entered:
            try:
                with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=arm_obj, object=arm_obj):
                    bpy.ops.object.mode_set(mode="OBJECT")
            except Exception:
                try:
                    bpy.ops.object.mode_set(mode="OBJECT")
                except Exception:
                    pass
        if prev_act is not None and prev_act.name in bpy.data.objects:
            vl.objects.active = prev_act
            if prev_mode != "OBJECT":
                try:
                    with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=prev_act, object=prev_act):
                        bpy.ops.object.mode_set(mode=prev_mode)
                except Exception:
                    pass


def _refresh_twist_driver(arm_obj, helper_name: str, ctrl_bn: str, drv_bn: str, frac: float, drv_equals_fol: bool):
    b_ctrl = arm_obj.data.bones.get(ctrl_bn)
    b_drv = arm_obj.data.bones.get(drv_bn)
    if b_ctrl is None or b_drv is None or helper_name not in arm_obj.pose.bones:
        return
    y_c = b_ctrl.matrix_local.to_3x3() @ Vector((0.0, 1.0, 0.0))
    y_c.normalize()
    a_vec = b_drv.matrix_local.to_3x3().inverted() @ y_c
    a_vec.normalize()
    twist_scale = float(frac) - (1.0 if drv_equals_fol else 0.0)
    _install_twist_driver(arm_obj, helper_name, drv_bn, twist_scale, (a_vec.x, a_vec.y, a_vec.z))


def build_gnm_body_armature(
    scene,
    name: str,
    body_obj,
    body_data: dict,
    *,
    twist_rig: bool = True,
):
    """Build GNM Body's 64-control + 28-twist-helper Armature, bind weights, and populate VRM humanoid mapping."""
    j_names: list[str] = list(body_data["joint_names"])
    j_parents: list[int] = list(body_data["joint_parent_indices"])
    j_pos: np.ndarray = np.asarray(body_data["joint_positions"], dtype=np.float64)
    deform = body_data.get("deformation_rig") if twist_rig else None

    arm_data = bpy.data.armatures.new(f"{name}_RigData")
    arm_obj = bpy.data.objects.new(f"{name}_Rig", arm_data)
    scene.collection.objects.link(arm_obj)

    tails = _compute_control_bone_tails(j_names, j_parents, j_pos)
    ctrl_bl_names = [_blender_name_for_control(nm) for nm in j_names]

    # Identify all twist-driven deformation rows (28 rows on official gnm_body.npz: 4 proximal + 24 twist_1..3)
    twist_specs = []  # (deform_row_idx, helper_bl_name, follow_ctrl_idx, driver_ctrl_idx, twist_frac)
    if deform is not None:
        d_names = deform["joint_names"]
        c_idx = deform["control_joint_indices"]
        d_idx = deform["twist_driver_indices"]
        t_frac = deform["twist_fractions"]
        for row_i in range(len(d_names)):
            drv_j = int(d_idx[row_i])
            if drv_j < 0:
                continue
            fol_j = int(c_idx[row_i])
            frac = float(t_frac[row_i])
            h_name = _blender_name_for_twist_helper(d_names[row_i], j_names[fol_j], frac)
            twist_specs.append((row_i, h_name, fol_j, drv_j, frac))

    with _edit_armature_bones(scene, arm_obj) as eb:
        # 1. Create all 64 control bones (KEEP use_deform=True on arm/leg controls so skeleton_roles maps all 54 roles!)
        created_ctrl = []
        for i, gnm_nm in enumerate(j_names):
            bn = ctrl_bl_names[i]
            b = eb.new(bn)
            b.head = Vector(j_pos[i].tolist())
            b.tail = Vector(tails[i].tolist())
            b.use_deform = True
            created_ctrl.append(b)
        for i, p_idx in enumerate(j_parents):
            if 0 <= p_idx < len(created_ctrl):
                created_ctrl[i].parent = created_ctrl[p_idx]

        # 2. Create all 28 twist helper bones as leaf children of their followed control bone, aligned along its Y axis
        for _row_i, h_name, fol_j, _drv_j, frac in twist_specs:
            ctrl_b = created_ctrl[fol_j]
            axis = (ctrl_b.tail - ctrl_b.head)
            seg_len = max(1e-4, float(axis.length))
            unit_y = axis / seg_len
            origin = ctrl_b.head + unit_y * (frac * seg_len)
            hb = eb.new(h_name)
            hb.head = origin
            hb.tail = origin + unit_y * max(0.025, 0.20 * seg_len)
            hb.roll = ctrl_b.roll
            hb.parent = ctrl_b
            hb.use_deform = True

    # Store gnm_joint metadata on bones and move twist helpers into a hidden "Twist" bone collection
    twist_col = None
    if twist_specs and hasattr(arm_data, "collections"):
        twist_col = arm_data.collections.new("Twist")
        twist_col.is_visible = False
        ctrl_col = arm_data.collections.new("Control")
        ctrl_col.is_visible = True
        for i, gnm_nm in enumerate(j_names):
            bone = arm_data.bones[ctrl_bl_names[i]]
            bone["gnm_joint"] = gnm_nm
            ctrl_col.assign(bone)
    else:
        for i, gnm_nm in enumerate(j_names):
            arm_data.bones[ctrl_bl_names[i]]["gnm_joint"] = gnm_nm

    for pb in arm_obj.pose.bones:
        pb.rotation_mode = "QUATERNION"

    # Install exact simple-expression swing-twist drivers on all 28 helpers
    for _row_i, h_name, fol_j, drv_j, frac in twist_specs:
        hb = arm_data.bones[h_name]
        hb["gnm_twist_follow"] = j_names[fol_j]
        hb["gnm_twist_driver"] = j_names[drv_j]
        hb["gnm_twist_fraction"] = float(frac)
        if twist_col is not None:
            twist_col.assign(hb)
        ctrl_bn = ctrl_bl_names[fol_j]
        drv_bn = ctrl_bl_names[drv_j]
        _refresh_twist_driver(arm_obj, h_name, ctrl_bn, drv_bn, float(frac), drv_j == fol_j)

    arm_data.display_type = "STICK"

    # Populate VRM 1.0 humanoid mapping + anatomical LookAt ranges so VRM export, sandbox, and MoCap Studio recognize every bone natively
    if hasattr(arm_data, "angelo_vrm"):
        vrm_cfg = arm_data.angelo_vrm
        hum = vrm_cfg.humanoid
        for gnm_nm, vrm_key in GNM_TO_VRM1_HUMANOID.items():
            bl_nm = _blender_name_for_control(gnm_nm)
            if hasattr(hum, vrm_key) and bl_nm in arm_data.bones:
                setattr(hum, vrm_key, bl_nm)
        vrm_cfg.look_at_h_inner = 30.0
        vrm_cfg.look_at_h_outer = 35.0
        vrm_cfg.look_at_v_down = 30.0
        vrm_cfg.look_at_v_up = 15.0
        arm_data["angelo_vrm_configured"] = True

    # Bind exact LBS skinning weights (88-row deformation_rig when twist_rig=True, else 64-row control weights)
    body_obj.parent = arm_obj
    n_verts = len(body_obj.data.vertices)

    def _assign_vgroup_weights(vg, nz_idx: np.ndarray, w_row: np.ndarray):
        w_nz = w_row[nz_idx]
        ones = nz_idx[w_nz >= 0.9999].tolist()
        if ones:
            vg.add(ones, 1.0, "REPLACE")
        rem_mask = w_nz < 0.9999
        for vi, wv in zip(nz_idx[rem_mask].tolist(), w_nz[rem_mask].tolist()):
            vg.add([vi], wv, "REPLACE")

    if deform is not None:
        sw = deform["skinning_weights"]
        row_to_helper = {row_i: h_name for row_i, h_name, _f, _d, _fr in twist_specs}
        for row_i in range(sw.shape[0]):
            if row_i in row_to_helper:
                vname = row_to_helper[row_i]
            else:
                ctrl_j = int(deform["control_joint_indices"][row_i])
                vname = ctrl_bl_names[ctrl_j]
            w_row = sw[row_i]
            nz = np.nonzero(w_row > 1e-4)[0]
            if len(nz) == 0:
                continue
            vg = body_obj.vertex_groups.get(vname) or body_obj.vertex_groups.new(name=vname)
            _assign_vgroup_weights(vg, nz, w_row)
    else:
        sw = body_data.get("skinning_weights")
        if sw is not None and sw.shape[1] == n_verts:
            for ji, bn in enumerate(ctrl_bl_names):
                w_row = sw[ji]
                nz = np.nonzero(w_row > 1e-4)[0]
                if len(nz) == 0:
                    continue
                vg = body_obj.vertex_groups.get(bn) or body_obj.vertex_groups.new(name=bn)
                _assign_vgroup_weights(vg, nz, w_row)

    amod = body_obj.modifiers.get("GNM_Armature") or body_obj.modifiers.new("GNM_Armature", "ARMATURE")
    amod.object = arm_obj
    return arm_obj, len(twist_specs)


def refit_gnm_body_armature(arm_obj, body_data: dict) -> int:
    """Refit GNM Body edit bones and twist driver axes in one Edit Mode pass, preserving existing Actions."""
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return 0
    j_names: list[str] = list(body_data["joint_names"])
    j_parents: list[int] = list(body_data["joint_parent_indices"])
    j_pos: np.ndarray = np.asarray(body_data["joint_positions"], dtype=np.float64)
    tails = _compute_control_bone_tails(j_names, j_parents, j_pos)
    ctrl_bl_names = [_blender_name_for_control(nm) for nm in j_names]

    # Collect twist metadata before entering Edit Mode (Bone custom props are authoritative in Object Mode)
    twist_meta: list[tuple[str, str, str, float]] = []
    for db in arm_obj.data.bones:
        fol_gnm = db.get("gnm_twist_follow")
        drv_gnm = db.get("gnm_twist_driver")
        if fol_gnm:
            twist_meta.append((
                db.name,
                str(fol_gnm),
                str(drv_gnm or fol_gnm),
                float(db.get("gnm_twist_fraction", 0.0)),
            ))

    scene = getattr(bpy.context, "scene", None) or bpy.data.scenes[0]
    updated = 0
    with _edit_armature_bones(scene, arm_obj) as eb:
        for i, bn in enumerate(ctrl_bl_names):
            b = eb.get(bn)
            if b is None:
                continue
            b.head = Vector(j_pos[i].tolist())
            b.tail = Vector(tails[i].tolist())
            updated += 1
        # Update twist helper origins along their updated parent control bones
        for h_name, fol_gnm, _drv_gnm, frac in twist_meta:
            b = eb.get(h_name)
            ctrl_b = eb.get(_blender_name_for_control(fol_gnm))
            if b is None or ctrl_b is None:
                continue
            axis = ctrl_b.tail - ctrl_b.head
            seg_len = max(1e-4, float(axis.length))
            unit_y = axis / seg_len
            origin = ctrl_b.head + unit_y * (frac * seg_len)
            b.head = origin
            b.tail = origin + unit_y * max(0.025, 0.20 * seg_len)
            b.roll = ctrl_b.roll
            updated += 1

    # Recompute exact twist axis projection in driver bone's updated rest frame
    for h_name, fol_gnm, drv_gnm, frac in twist_meta:
        ctrl_bn = _blender_name_for_control(fol_gnm)
        drv_bn = _blender_name_for_control(drv_gnm)
        _refresh_twist_driver(arm_obj, h_name, ctrl_bn, drv_bn, frac, drv_gnm == fol_gnm)
    return updated


def apply_gnm_body_materials(me, body_data: dict, *, preview_green: bool) -> None:
    """Assign either Preview Green or the 8-slot UDIM anatomical materials + vertex skin tint onto ``me``."""
    me.materials.clear()
    if preview_green:
        me.materials.append(ensure_preview_green_material())
        if len(me.polygons):
            me.polygons.foreach_set("material_index", np.zeros(len(me.polygons), dtype=np.int32))
    else:
        mats = build_unified_gnm_materials(preset=body_data["preset"])
        for m in mats:
            me.materials.append(m)
        quad_mat_ids = body_data.get("quad_mat_ids")
        if quad_mat_ids is not None and len(quad_mat_ids) == len(me.polygons):
            me.polygons.foreach_set("material_index", quad_mat_ids.astype(np.int32))
        paint_anatomical_skin_tint(me, body_data["verts"], preset=body_data["preset"], vgroups=body_data.get("vgroups"))


def materialize_gnm_body(scene, p: dict, body_data: dict) -> dict:
    """Create the GNM Body Blender mesh, UDIM materials (or Preview Green), OpenXR/ARKit shape keys, and 64+28 rig."""
    body_name = str(p.get("body_object") or p.get("head_name") or "Angelo_GNM_Body")
    if body_name == "Angelo_GNM_Head":
        body_name = "Angelo_GNM_Body"
    # Default to OPENXR_68 on Body (30 MB vs 53 MB for BOTH) unless caller explicitly requested ARKIT_52 or BOTH
    raw_std = p.get("shape_standard")
    std = "OPENXR_68" if raw_std is None else str(raw_std).upper()

    verts = body_data["verts"]
    faces = body_data["faces"]
    me = bpy.data.meshes.new(f"{body_name}_Mesh")
    me.from_pydata(verts.tolist(), [], faces)
    me.update()
    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))

    quad_uvs_udim = body_data.get("quad_uvs_udim")
    uv_layer = me.uv_layers.new(name="UVMap")
    if quad_uvs_udim is not None and len(quad_uvs_udim) == len(me.polygons):
        uv_layer.data.foreach_set("uv", quad_uvs_udim.reshape(-1, 2).ravel())
    else:
        uvs = body_data["uvs"]
        for poly in me.polygons:
            for li in poly.loop_indices:
                vi = me.loops[li].vertex_index
                uv_layer.data[li].uv = (float(uvs[vi, 0]), float(uvs[vi, 1]))

    preview_green = bool((body_data.get("body_params") or {}).get("preview_green", False))
    apply_gnm_body_materials(me, body_data, preview_green=preview_green)

    body_obj = bpy.data.objects.new(body_name, me)
    scene.collection.objects.link(body_obj)

    # Install exact transferred OpenXR 68 / ARKit 52 shape keys (never procedural fakes!)
    oxr_deltas = body_data.get("openxr68_deltas") or {}
    ark_deltas = body_data.get("arkit52_deltas") or {}
    installed_oxr = 0
    installed_ark = 0
    if oxr_deltas:
        body_obj["angelo_gnm_shape_standard"] = std
        body_obj["angelo_gnm_active_standard"] = "ARKIT_52" if std == "ARKIT_52" else "OPENXR_68"
        basis = body_obj.shape_key_add(name="Basis", from_mix=False)
        basis.value = 0.0
        if std in {"OPENXR_68", "BOTH"}:
            for ename in OPENXR_68_EXPRESSIONS:
                if ename not in oxr_deltas:
                    continue
                sk = body_obj.shape_key_add(name=ename, from_mix=False)
                sk.data.foreach_set("co", (verts + oxr_deltas[ename]).astype(np.float32).ravel())
                sk.value = 0.0
                installed_oxr += 1
        if std in {"ARKIT_52", "BOTH"}:
            for aname in ARKIT_52_EXPRESSIONS:
                if aname not in ark_deltas:
                    continue
                sk = body_obj.shape_key_add(name=aname, from_mix=False)
                sk.data.foreach_set("co", (verts + ark_deltas[aname]).astype(np.float32).ravel())
                sk.value = 0.0
                if std == "BOTH":
                    sk.mute = True
                installed_ark += 1
        body_obj.active_shape_key_index = 0

    arm_name = None
    twist_bones = 0
    if bool(p.get("include_armature", True)):
        twist_flag = bool((body_data.get("body_params") or {}).get("twist_rig", True))
        arm_obj, twist_bones = build_gnm_body_armature(scene, body_name, body_obj, body_data, twist_rig=twist_flag)
        arm_name = arm_obj.name

    meta = {
        "tier": body_data["tier"],
        "schema": "GOOGLE_GNM_BODY_V4",
        "preset": body_data["preset"],
        "body_params": body_data["body_params"],
        "armature": arm_name,
        "udim_tiles": body_data["udim_tiles"],
        "preview_green": preview_green,
    }
    body_obj[GNM_BODY_META_PROP] = json.dumps(meta)
    body_obj[GNM_HEAD_META_PROP] = json.dumps(meta)

    return {
        "body_name": body_obj.name,
        "head_name": body_obj.name,
        "tier": body_data["tier"],
        "schema": "GOOGLE_GNM_BODY_V4",
        "preset": body_data["preset"],
        "body_params": body_data["body_params"],
        "actual_height_m": round(float(verts[:, 2].max() - verts[:, 2].min()), 4),
        "vertex_count": len(verts),
        "quad_count": len(faces),
        "control_bones": len(body_data["joint_names"]),
        "twist_helper_bones": twist_bones,
        "openxr68_keys": installed_oxr,
        "arkit52_keys": installed_ark,
        "armature": arm_name,
        "udim_tiles": list(body_data["udim_tiles"].keys()),
        "preview_green": preview_green,
    }
