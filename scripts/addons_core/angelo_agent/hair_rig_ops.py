# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators for Pillar 4: One-Click Hair Physics Auto-Rig, Bone Roll & Live Collider Sway Test."""

import json
import uuid

import bpy
from mathutils import Euler, Quaternion, Vector

from . import (
    hair_rig_math as rmath,
    hair_sculpt_curve_ops as curve_ops,
    hair_strand_ops as sops,
)
from .hair_rig_ops_helpers import (  # noqa: F401
    _apply_hair_vertex_weights,
    _build_armature_hair_bones,
    _extract_avatar_bone_positions,
    _find_bone_name,
    _load_rig_store,
    _simulate_hair_sway_world,
)
from .hair_strand_spec import POLICY_AUTO_RIG
from .ui_text import n_, rpt_

_LAST_RECEIPT = {}
# Reversible Test Sway Pose snapshot: arm_name -> {bone_name: (rot_mode, quat, euler, loc, scale)}
_SWAY_SAVED_POSES = {}


def last_receipt():
    return dict(_LAST_RECEIPT)


def _set_receipt(data):
    _LAST_RECEIPT.clear()
    _LAST_RECEIPT.update(data)


def run_hair_physics_rig(
    context,
    hair_obj,
    *,
    head_obj=None,
    target_armature=None,
    head_bone="",
    bone_budget=24,
    max_bones_per_chain=5,
    root_pin_v=0.14,
    smooth_iters=2,
    allow_auto_discover_armature=True,
):
    """Generate budget-aware hair bone chains, parallel-transport Bone Roll, smooth weights & colliders.

    Preserves unrelated bones, vertex groups, and modifiers on both ``hair_obj`` and ``target_armature``.
    """
    sops.check_hair_mutation_policy(hair_obj, POLICY_AUTO_RIG, in_place=True)

    # Resolve existing armature BEFORE validating armature ownership/scale!
    existing_arm_mods = [m for m in hair_obj.modifiers if m.type == "ARMATURE" and m.object is not None]
    if target_armature is not None:
        other_arms = [m.object for m in existing_arm_mods if m.object != target_armature]
        if other_arms:
            raise ValueError(
                f"hair_physics_rig: '{hair_obj.name}' already has an Armature modifier targeting "
                f"'{other_arms[0].name}'; remove it or rig onto that armature to avoid double deformation"
            )
    elif allow_auto_discover_armature:
        for cand_obj in (hair_obj, head_obj):
            if cand_obj is not None:
                for m in cand_obj.modifiers:
                    if m.type == "ARMATURE" and m.object is not None:
                        target_armature = m.object
                        break
            if target_armature is not None:
                break

    # Validate resolved armature (library/override, single-user data, mirrored/non-uniform scale) BEFORE mutating!
    if target_armature is not None:
        sops.check_hair_mutation_policy(target_armature, POLICY_AUTO_RIG, in_place=True)

    analysis, verts_w, faces, _uvs = sops.analyze_hair_object(hair_obj, head_obj=head_obj, world_space=True)

    # Persistent per-hair asset UUID so multi-hair rigging on ONE avatar never clobbers another hairstyle's bones!
    asset_id = hair_obj.get("angelo_hair_asset_id")
    if not isinstance(asset_id, str) or not asset_id.strip():
        asset_id = uuid.uuid4().hex[:8]
        hair_obj["angelo_hair_asset_id"] = asset_id

    # Resolve Head bone name before clustering
    resolved_head = head_bone.strip() if head_bone else ""
    if not resolved_head:
        resolved_head = _find_bone_name(target_armature, ("Head", "J_Bip_C_Head", "head")) or "Head"

    # Compute bone chains BEFORE allocating/linking any new armature (zero leaked IDs on failure!)
    name_prefix = ""
    if target_armature is not None and isinstance(target_armature.get(rmath.HAIR_RIG_META_PROP), str):
        try:
            prior_meta = json.loads(target_armature[rmath.HAIR_RIG_META_PROP])
            other_assets = set((prior_meta.get("assets") or {}).keys()) - {asset_id}
            if other_assets or (not prior_meta.get("assets") and prior_meta.get("hair_object") not in (None, hair_obj.name)):
                name_prefix = asset_id[:6]
        except (ValueError, TypeError):
            pass

    rig_plan = rmath.cluster_strands_for_bones(
        analysis,
        bone_budget=bone_budget,
        max_bones_per_chain=max_bones_per_chain,
        head_bone=resolved_head,
        name_prefix=name_prefix,
    )
    if not rig_plan["chains"]:
        raise ValueError(f"hair_physics_rig: could not extract dynamic hair chains from '{hair_obj.name}'")

    created_armature = False
    if target_armature is None:
        arm_data = bpy.data.armatures.new(f"{hair_obj.name[:48]}_HairRig")
        target_armature = bpy.data.objects.new(f"{hair_obj.name[:48]}_HairRig", arm_data)
        cols = list(hair_obj.users_collection) or [context.scene.collection]
        for col in cols:
            col.objects.link(target_armature)
        created_armature = True

    weight_res = rmath.compute_smooth_hair_weights(
        verts_w, faces, analysis, rig_plan,
        head_bone=resolved_head, root_pin_v=root_pin_v, smooth_iters=smooth_iters, max_influences=4,
    )

    # Parse existing multi-asset rig metadata cleanly so we ONLY remove bones proven owned by THIS asset_id!
    rig_store, owned_prior_bones = _load_rig_store(target_armature, hair_obj.name, asset_id, resolved_head)

    # Build/update hair bones in Edit Mode on target_armature (preserving all artist & other-hair bones!)
    renamed_map = _build_armature_hair_bones(
        context, target_armature, analysis, rig_plan, resolved_head, asset_id, owned_prior_bones,
    )

    # Assign normalized smooth vertex groups ONLY on resolved hair-strand vertices (never wipe accessory weights!)
    chain_bone_names = _apply_hair_vertex_weights(
        hair_obj, target_armature, analysis, rig_plan, weight_res, resolved_head, owned_prior_bones, renamed_map,
    )

    # Ensure ARMATURE modifier points cleanly to target_armature without duplicating modifiers
    arm_mod = next((m for m in hair_obj.modifiers if m.type == "ARMATURE" and m.object == target_armature), None)
    if arm_mod is None:
        arm_mod = hair_obj.modifiers.new(name="AngeloHairArmature", type="ARMATURE")
        arm_mod.object = target_armature
        arm_mod.use_vertex_groups = True

    # Fit avatar Head/Neck/Chest/Arm colliders cleanly from skeleton/head bounds
    bone_pos = _extract_avatar_bone_positions(target_armature)
    colliders = rmath.fit_avatar_body_colliders(
        head_center=analysis.head_center, head_radii=analysis.head_radii, bone_positions=bone_pos,
    )

    rig_store["assets"][asset_id] = {
        "asset_id": asset_id,
        "hair_object": hair_obj.name,
        "head_bone": resolved_head,
        "bone_names": sorted(chain_bone_names),
        "chains": rig_plan["chains"],
        "colliders": colliders,
    }
    rig_payload = {
        "schema_version": 2,
        "armature": target_armature.name,
        "head_bone": resolved_head,
        "assets": rig_store["assets"],
        "chains": [ch for a in rig_store["assets"].values() for ch in a.get("chains", ())],
        "colliders": colliders,
    }
    target_armature[rmath.HAIR_RIG_META_PROP] = json.dumps(rig_payload, separators=(",", ":"))
    hair_obj[rmath.HAIR_RIG_META_PROP] = json.dumps({
        "asset_id": asset_id, "armature": target_armature.name, "head_bone": resolved_head, "chain_count": len(rig_plan["chains"]),
    }, separators=(",", ":"))

    receipt = {
        "action": "hair_physics_rig",
        "hair_object": hair_obj.name,
        "armature": target_armature.name,
        "created_armature": created_armature,
        "head_bone": resolved_head,
        "chain_count": len(rig_plan["chains"]),
        "total_bones": rig_plan["total_bones"],
        "collider_count": len(colliders),
        "frame_checks": rig_plan["frame_checks"],
        "weight_checks": weight_res["metrics"],
    }
    _set_receipt(receipt)
    return target_armature, receipt


# ---------------------------------------------------------------------------
# Reversible Test Sway Pose & Live Collider Sandbox (using vrm_spring_solver)
# ---------------------------------------------------------------------------

def is_sway_test_active(arm_obj=None):
    if arm_obj is None:
        return bool(_SWAY_SAVED_POSES)
    return arm_obj.name in _SWAY_SAVED_POSES


def restore_sway_pose(arm_obj=None):
    """Idempotently restore saved pose bone transforms to exact pre-test state."""
    targets = [arm_obj.name] if arm_obj is not None else list(_SWAY_SAVED_POSES.keys())
    restored = 0
    for name in targets:
        saved = _SWAY_SAVED_POSES.pop(name, None)
        if not saved:
            continue
        obj = bpy.data.objects.get(name)
        if obj is None or obj.type != "ARMATURE" or obj.pose is None:
            continue
        for bname, (rmode, quat, eul, loc, scale) in saved.items():
            pb = obj.pose.bones.get(bname)
            if pb is None:
                continue
            pb.rotation_mode = rmode
            pb.rotation_quaternion = Quaternion(quat)
            pb.rotation_euler = Euler(eul, "XYZ")
            pb.location = Vector(loc)
            pb.scale = Vector(scale)
        obj.update_tag()
        restored += 1
    return restored


def run_hair_sway_test(context, arm_obj, *, motion="SWAY", frames=24, restore=False):
    """Run deterministic Verlet SpringBone sway preview with fitted Head/Chest/Arm colliders.

    Snapshots exact pose state before mutating; call with ``restore=True`` (or toggle again) to
    restore rest transforms cleanly with ``<= 1e-5`` error.
    """
    if restore or (arm_obj is not None and arm_obj.name in _SWAY_SAVED_POSES and motion == "TOGGLE"):
        n = restore_sway_pose(arm_obj)
        receipt = {"action": "hair_sway_test", "active": False, "restored": n}
        _set_receipt(receipt)
        return receipt

    if arm_obj is None or arm_obj.type != "ARMATURE":
        raise ValueError("hair_sway_test: select a rigged hair armature first")
    raw = arm_obj.get(rmath.HAIR_RIG_META_PROP)
    if not isinstance(raw, str):
        raise ValueError(f"hair_sway_test: '{arm_obj.name}' has no Angelo hair physics rig metadata")
    payload = json.loads(raw)

    # Save exact pre-test pose snapshot (first time only so repeated motions keep true rest snapshot)
    if arm_obj.name not in _SWAY_SAVED_POSES:
        snap = {}
        for pb in arm_obj.pose.bones:
            snap[pb.name] = (
                pb.rotation_mode,
                tuple(pb.rotation_quaternion),
                tuple(pb.rotation_euler),
                tuple(pb.location),
                tuple(pb.scale),
            )
        _SWAY_SAVED_POSES[arm_obj.name] = snap

    # Simulate N deterministic Verlet frames with lateral wind/sway or head turn excitation
    n_frames = max(1, min(1000, int(frames)))
    motion_u = str(motion).upper()
    n_joints, n_colliders, max_angle_deg, unstable = _simulate_hair_sway_world(
        arm_obj, payload, motion_u, n_frames,
    )

    arm_obj.update_tag()
    if context.view_layer is not None:
        context.view_layer.update()

    receipt = {
        "action": "hair_sway_test",
        "armature": arm_obj.name,
        "active": True,
        "motion": motion_u,
        "frames_simulated": n_frames,
        "joints": n_joints,
        "colliders": n_colliders,
        "max_angle_deg": round(max_angle_deg, 2),
        "unstable_states": unstable,
    }
    _set_receipt(receipt)
    return receipt


# ---------------------------------------------------------------------------
# Blender Operators
# ---------------------------------------------------------------------------

class ANGELO_OT_hair_physics_rig(bpy.types.Operator):
    bl_idname = "angelo.hair_physics_rig"
    bl_label = "Auto-Rig Hair Physics & Roll"
    bl_description = "Generate budget-aware hair bone chains, parallel-transport outward Bone Roll, smooth normalized weights, and avatar colliders"
    bl_options = {"REGISTER", "UNDO"}

    bone_budget: bpy.props.IntProperty(name="Bone Budget", default=24, min=4, max=128)
    max_bones_per_chain: bpy.props.IntProperty(name="Max Bones / Chain", default=5, min=2, max=8)
    root_pin_v: bpy.props.FloatProperty(name="Root Pin Fraction", default=0.14, min=0.02, max=0.45)
    smooth_iters: bpy.props.IntProperty(name="Weight Smooth Passes", default=2, min=0, max=6)
    head_bone: bpy.props.StringProperty(name="Head Bone", default="", maxlen=64)

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        obj = context.active_object
        head = curve_ops.find_head_ref(context, exclude=[obj])
        arm = next((o for o in (context.selected_objects or []) if o.type == "ARMATURE"), None)
        try:
            arm_obj, receipt = run_hair_physics_rig(
                context, obj, head_obj=head, target_armature=arm,
                head_bone=self.head_bone, bone_budget=self.bone_budget,
                max_bones_per_chain=self.max_bones_per_chain,
                root_pin_v=self.root_pin_v, smooth_iters=self.smooth_iters,
            )
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            rpt_("Rigged {name}: {chains} chains, {bones} bones, {cols} colliders ({arm})",
                 name=obj.name, chains=receipt["chain_count"], bones=receipt["total_bones"],
                 cols=receipt["collider_count"], arm=arm_obj.name),
        )
        return {"FINISHED"}


class ANGELO_OT_hair_sway_test(bpy.types.Operator):
    bl_idname = "angelo.hair_sway_test"
    bl_label = "Toggle Hair Sway Test Pose"
    bl_description = "Temporarily simulate hair Verlet sway against fitted Head/Chest/Arm colliders to inspect weights and clipping, then restore exact rest pose"
    bl_options = {"REGISTER"}

    motion: bpy.props.EnumProperty(
        name="Test Motion",
        items=(("TOGGLE", n_("Toggle Sway / Restore"), ""), ("SWAY", n_("Lateral Sway"), ""),
               ("HEAD_TURN", n_("Head Turn"), ""), ("ARM_RAISE", n_("Arm Raise"), "")),
        default="TOGGLE",
    )
    frames: bpy.props.IntProperty(name="Sim Frames", default=24, min=4, max=240)

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def execute(self, context):
        arm = None
        if context.active_object is not None:
            if context.active_object.type == "ARMATURE":
                arm = context.active_object
            elif context.active_object.type == "MESH":
                arm = next((m.object for m in context.active_object.modifiers if m.type == "ARMATURE" and m.object), None)
        if arm is None:
            arm = next((o for o in context.scene.objects if o.type == "ARMATURE" and rmath.HAIR_RIG_META_PROP in o), None)
        if arm is None:
            self.report({"ERROR"}, rpt_("Select a hair mesh or hair armature rigged with Auto-Rig Hair first"))
            return {"CANCELLED"}
        try:
            if self.motion == "TOGGLE" and is_sway_test_active(arm):
                res = run_hair_sway_test(context, arm, restore=True)
            else:
                mot = "SWAY" if self.motion == "TOGGLE" else self.motion
                res = run_hair_sway_test(context, arm, motion=mot, frames=self.frames, restore=False)
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        msg = rpt_("Hair Sway Test active (max bend {deg}°)", deg=res.get("max_angle_deg", 0)) if res.get("active") else rpt_("Restored exact rest pose")
        self.report({"INFO"}, msg)
        return {"FINISHED"}


@bpy.app.handlers.persistent
def _on_load_pre(*_args):
    _SWAY_SAVED_POSES.clear()


CLASSES = (
    ANGELO_OT_hair_physics_rig,
    ANGELO_OT_hair_sway_test,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    restore_sway_pose()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
