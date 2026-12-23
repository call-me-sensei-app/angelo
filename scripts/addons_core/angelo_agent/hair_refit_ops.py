# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators for Pillar 5: Hair Head-Refit & Customization Shape Key Generator."""

import json

import bpy
from mathutils import Vector

from . import (
    hair_refit_math as rfmath,
    hair_rig_math as rmath,
    hair_sculpt_curve_ops as curve_ops,
    hair_strand_ops as sops,
)
from .hair_strand_spec import POLICY_CUSTOM_KEYS, POLICY_REFIT
from .ui_text import n_, rpt_

_LAST_RECEIPT = {}


def last_receipt():
    return dict(_LAST_RECEIPT)


def _set_receipt(data):
    _LAST_RECEIPT.clear()
    _LAST_RECEIPT.update(data)


def run_hair_refit_avatar(
    context,
    hair_obj,
    target_head,
    *,
    source_head=None,
    mode="SHAPE_KEY",
    clearance_mm=3.0,
    preserve_thickness=True,
    refit_armature=True,
    target_head_name=None,
):
    """Fit ``hair_obj`` (and optional companion hair rig) onto ``target_head`` without squashing locks."""
    sops.check_hair_mutation_policy(hair_obj, POLICY_REFIT, in_place=True)
    if target_head is None or target_head.type != "MESH" or target_head == hair_obj:
        raise ValueError("hair_refit_avatar: select a target avatar head mesh alongside the hair")

    analysis, verts_w, _faces, _uvs = sops.analyze_hair_object(hair_obj, head_obj=source_head, world_space=True)
    dst_hc, dst_hr, dst_pts, dst_nrms = sops.sample_head_context(target_head)
    if dst_hc is None or dst_hr is None:
        raise ValueError(f"hair_refit_avatar: could not infer head frame from '{target_head.name}'")

    # Read optional hair rig chains to refit rest bones consistently (supports per-asset schema v2 + legacy v1)
    arm_obj = next((m.object for m in hair_obj.modifiers if m.type == "ARMATURE" and m.object), None)
    asset_id = hair_obj.get("angelo_hair_asset_id") or ""
    bone_chains = None
    rig_payload = None
    if refit_armature and arm_obj is not None and isinstance(arm_obj.get(rmath.HAIR_RIG_META_PROP), str):
        try:
            rig_payload = json.loads(arm_obj[rmath.HAIR_RIG_META_PROP])
            if isinstance(rig_payload.get("assets"), dict) and asset_id in rig_payload["assets"]:
                bone_chains = rig_payload["assets"][asset_id].get("chains")
            else:
                bone_chains = rig_payload.get("chains")
        except (ValueError, TypeError):
            bone_chains = None

    mesh = hair_obj.data
    mode_u = str(mode).upper()
    if mode_u != "SHAPE_KEY" and mesh.shape_keys is not None and len(mesh.shape_keys.key_blocks) > 1:
        raise ValueError(
            f"hair_refit_avatar: '{hair_obj.name}' has {len(mesh.shape_keys.key_blocks) - 1} relative shape key(s); "
            "use SHAPE_KEY mode (non-destructive Fit_<Head> key) or apply/clear shape keys before APPLY refit "
            "to avoid corrupting existing key deltas"
        )
    if mode_u != "SHAPE_KEY" and refit_armature and arm_obj is not None and bone_chains:
        from .hair_strand_spec import POLICY_AUTO_RIG
        sops.check_hair_mutation_policy(arm_obj, POLICY_AUTO_RIG, in_place=True)

    res = rfmath.refit_hair_strands_to_head(
        verts_w, analysis, dst_hc, dst_hr,
        dst_scalp_points=dst_pts, dst_scalp_normals=dst_nrms,
        clearance_mm=clearance_mm, preserve_thickness=preserve_thickness,
        bone_chains=bone_chains,
    )

    mw_inv = hair_obj.matrix_world.inverted()
    local_verts = [tuple(mw_inv @ Vector(p)) for p in res["verts"]]
    key_name = None
    armature_refit_applied = False
    rig_fit_recipe_stored = False

    head_label = (target_head_name or target_head.name)[:48]
    if mode_u == "SHAPE_KEY":
        if mesh.shape_keys is None:
            hair_obj.shape_key_add(name="Basis", from_mix=False)
        key_name = f"Fit_{head_label}"
        # Deactivate other Fit_* keys so successive avatar fits never stack incompatibly!
        for other_kb in mesh.shape_keys.key_blocks:
            if other_kb.name.startswith("Fit_") and other_kb.name != key_name:
                other_kb.value = 0.0
        kb = mesh.shape_keys.key_blocks.get(key_name) or hair_obj.shape_key_add(name=key_name, from_mix=False)
        for vi, co in enumerate(local_verts):
            kb.data[vi].co = co
        kb.value = 1.0
        # Store companion rig-fit recipe because a shape key moves mesh verts only, not skeleton rest pose
        if res["fitted_chains"] is not None:
            hair_obj[f"angelo_rig_fit_{head_label[:32]}"] = json.dumps({
                "target_head": head_label, "chains": res["fitted_chains"],
            }, separators=(",", ":"))
            rig_fit_recipe_stored = True
    else:
        for vi, co in enumerate(local_verts):
            mesh.vertices[vi].co = co
        if mesh.shape_keys is not None and len(mesh.shape_keys.key_blocks) == 1:
            basis = mesh.shape_keys.key_blocks[0]
            for vi, co in enumerate(local_verts):
                basis.data[vi].co = co
        # Refit actual hair bone rest positions, realign roll, and rebuild colliders when applying to Basis
        if refit_armature and arm_obj is not None and arm_obj.library is None and res["fitted_chains"] is not None:
            arm_inv = arm_obj.matrix_world.inverted()
            arm_rot_inv = arm_inv.to_3x3()
            sc = context.scene
            vl = context.view_layer
            prev_active = vl.objects.active
            prev_sel = [o for o in vl.objects if o.select_get()]
            try:
                for o in prev_sel:
                    o.select_set(False)
                arm_obj.select_set(True)
                vl.objects.active = arm_obj
                with bpy.context.temp_override(scene=sc, view_layer=vl, active_object=arm_obj, object=arm_obj):
                    bpy.ops.object.mode_set(mode="EDIT")
                    ebones = arm_obj.data.edit_bones
                    for ch in res["fitted_chains"]:
                        for bspec in ch.get("bones", ()):
                            eb = ebones.get(bspec["name"])
                            if eb is not None:
                                eb.head = arm_inv @ Vector(bspec["head"])
                                eb.tail = arm_inv @ Vector(bspec["tail"])
                                out_z_w = bspec.get("outward_z")
                                if out_z_w:
                                    b_dir = (eb.tail - eb.head)
                                    out_l = arm_rot_inv @ Vector(out_z_w)
                                    if b_dir.length > 1e-6:
                                        b_u = b_dir.normalized()
                                        out_l = out_l - b_u * out_l.dot(b_u)
                                    if out_l.length > 1e-5:
                                        eb.align_roll(out_l.normalized())
                    bpy.ops.object.mode_set(mode="OBJECT")
                armature_refit_applied = True
            finally:
                if arm_obj.mode != "OBJECT":
                    try:
                        with bpy.context.temp_override(scene=sc, view_layer=vl, active_object=arm_obj, object=arm_obj):
                            bpy.ops.object.mode_set(mode="OBJECT")
                    except RuntimeError:
                        pass
                for o in vl.objects:
                    o.select_set(o in prev_sel)
                if prev_active is not None and prev_active.name in vl.objects:
                    vl.objects.active = prev_active
            if rig_payload is not None:
                from . import hair_rig_ops as rops
                new_colliders = rmath.fit_avatar_body_colliders(
                    head_center=dst_hc, head_radii=dst_hr,
                    bone_positions=rops._extract_avatar_bone_positions(arm_obj),
                )
                if isinstance(rig_payload.get("assets"), dict) and asset_id in rig_payload["assets"]:
                    rig_payload["assets"][asset_id]["chains"] = res["fitted_chains"]
                    rig_payload["assets"][asset_id]["colliders"] = new_colliders
                    rig_payload["chains"] = [
                        ch for a in rig_payload["assets"].values() for ch in a.get("chains", ())
                    ]
                    rig_payload["colliders"] = new_colliders
                else:
                    rig_payload["chains"] = res["fitted_chains"]
                    rig_payload["colliders"] = new_colliders
                arm_obj[rmath.HAIR_RIG_META_PROP] = json.dumps(rig_payload, separators=(",", ":"))

    mesh.update()
    receipt = {
        "action": "hair_refit_avatar",
        "hair_object": hair_obj.name,
        "target_head": head_label,
        "mode": mode_u,
        "shape_key": key_name,
        "armature_refit": bool(armature_refit_applied),
        "armature_refit_applied": bool(armature_refit_applied),
        "rig_fit_recipe_stored": bool(rig_fit_recipe_stored),
        **res["metrics"],
    }
    _set_receipt(receipt)
    return receipt


def run_hair_custom_shapekeys(hair_obj, *, head_obj=None, keys=None, intensity=1.0):
    """Generate clean Basis-relative customization shape keys with pinned roots on ``hair_obj``."""
    sops.check_hair_mutation_policy(hair_obj, POLICY_CUSTOM_KEYS, in_place=True)
    analysis, verts_w, _faces, _uvs = sops.analyze_hair_object(hair_obj, head_obj=head_obj, world_space=True)
    res = rfmath.generate_customization_shapekey_deltas(verts_w, analysis, keys=keys, intensity=intensity)

    mesh = hair_obj.data
    mw_inv = hair_obj.matrix_world.inverted()
    if res["shape_keys"]:
        if mesh.shape_keys is None:
            hair_obj.shape_key_add(name="Basis", from_mix=False)
        for kname, world_coords in res["shape_keys"].items():
            kb = mesh.shape_keys.key_blocks.get(kname) or hair_obj.shape_key_add(name=kname, from_mix=False)
            for vi, wp in enumerate(world_coords):
                kb.data[vi].co = mw_inv @ Vector(wp)
            kb.value = 0.0
    mesh.update()

    receipt = {
        "action": "hair_custom_shapekeys",
        "object": hair_obj.name,
        **res["metrics"],
    }
    _set_receipt(receipt)
    return receipt


class ANGELO_OT_hair_refit_avatar(bpy.types.Operator):
    bl_idname = "angelo.hair_refit_avatar"
    bl_label = "Refit Hair to Target Head"
    bl_description = "Adapt hairstyle and companion hair bones to a target avatar head while preserving lock thickness and clearance"
    bl_options = {"REGISTER", "UNDO"}

    mode: bpy.props.EnumProperty(
        name="Fit Mode",
        items=(("SHAPE_KEY", n_("Fit Shape Key"), n_("Store non-destructive Fit_<Head> shape key over Basis")),
               ("APPLY", n_("Apply to Base & Rig"), n_("Apply refit to Basis and realign hair bone rest positions"))),
        default="SHAPE_KEY",
    )
    clearance_mm: bpy.props.FloatProperty(name="Scalp Clearance (mm)", default=3.0, min=0.0, max=25.0)
    preserve_thickness: bpy.props.BoolProperty(name="Preserve Lock Thickness", default=True)
    refit_armature: bpy.props.BoolProperty(name="Refit Hair Bones", default=True)

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        hair = context.active_object
        sel_others = [o for o in (context.selected_objects or []) if o.type == "MESH" and o != hair]
        target_head = sel_others[0] if sel_others else curve_ops.find_head_ref(context, exclude=[hair])
        if target_head is None:
            self.report({"ERROR"}, rpt_("Select the target head mesh alongside the hair mesh first"))
            return {"CANCELLED"}
        try:
            receipt = run_hair_refit_avatar(
                context, hair, target_head, mode=self.mode,
                clearance_mm=self.clearance_mm, preserve_thickness=self.preserve_thickness,
                refit_armature=self.refit_armature,
            )
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            rpt_("Refitted {hair} onto {head} (P95 thickness drift {drift}%, max pen {pen} mm)",
                 hair=hair.name, head=target_head.name,
                 drift=receipt["thickness_drift_p95_pct"], pen=receipt["max_penetration_mm"]),
        )
        return {"FINISHED"}


class ANGELO_OT_hair_custom_shapekeys(bpy.types.Operator):
    bl_idname = "angelo.hair_custom_shapekeys"
    bl_label = "Generate Hair Customization Shape Keys"
    bl_description = "Auto-generate bangs, side-lock, twintail, and volume customization BlendShapes with pinned roots"
    bl_options = {"REGISTER", "UNDO"}

    intensity: bpy.props.FloatProperty(name="Range Intensity", default=1.0, min=0.2, max=2.5)

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        hair = context.active_object
        head = curve_ops.find_head_ref(context, exclude=[hair])
        try:
            receipt = run_hair_custom_shapekeys(hair, head_obj=head, intensity=self.intensity)
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            rpt_("Generated {n} customization shape keys on {hair}",
                 n=receipt["generated_count"], hair=hair.name),
        )
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_hair_refit_avatar,
    ANGELO_OT_hair_custom_shapekeys,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
