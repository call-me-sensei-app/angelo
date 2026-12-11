# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Profile-free avatar clothing refit Undoable Blender operators.

Re-exports ``run_avatar_refit`` from ``cloth_refit_pipeline`` and registers three Undoable operators
(``angelo.cloth_refit``, ``angelo.cloth_refit_clipping``, ``angelo.cloth_refit_export``) supporting
headless ``EXEC_DEFAULT`` and ``card_scene`` scoping.
"""

import bpy

from . import card_scene
from .cloth_refit_clipping import detect_and_fix_clipping
from .cloth_refit_export import export_garment_setup
from .cloth_refit_pipeline import (  # noqa: F401
    _mesh_world_arrays,
    _read_pin_weights,
    _write_world_verts_to_garment,
    run_avatar_refit,
)
from .cloth_refit_spec import MAX_BONE_INFLUENCES, MAX_CLIPPING_ITERS, MAX_SIM_SUBSTEPS
from .cloth_refit_weights import find_body_armature
from .ui_text import n_, rpt_

_LAST_RECEIPT = {}

ALIGN_ITEMS = (
    ("AUTO", n_("Auto-Fit"), n_("Profile-free alignment to target avatar")),
    ("BODY_FRAME", n_("Body Frame"), n_("Align using inferred body frame")),
    ("NONE", n_("Keep Placement"), n_("Keep current garment placement")),
)
POSE_ITEMS = (
    ("STANDARD", n_("Standard Poses"), n_("Arms, torso twist, crouch, and shrug")),
    ("UPPER_BODY", n_("Upper Body"), n_("Arms, torso twist, and shrug")),
    ("LOWER_BODY", n_("Lower Body"), n_("Crouch and stride poses")),
    ("FULL", n_("Full Pose Battery"), n_("All movement test poses")),
)
FIX_ITEMS = (
    ("HYBRID", n_("Hybrid (Push + Corrective)"), n_("Push cloth outward and add corrective shape keys where needed")),
    ("REST_PUSH", n_("Push Cloth Outward"), n_("Expand tight areas smoothly in rest space")),
    ("CORRECTIVE_KEYS", n_("Corrective Shape Keys"), n_("Create pose-driven corrective shape keys")),
    ("BODY_MASK", n_("Body Mask Only"), n_("Hide covered body polygons with a Mask modifier")),
)
EXPORT_ITEMS = (
    ("BOTH", n_("Shape Key + Avatar Toggle"), n_("Save Refit shape key and install visibility and mask toggle")),
    ("SHAPE_KEY", n_("Refit Shape Key"), n_("Save refit as a shape key preserving original Basis")),
    ("ORIGINAL_KEY", n_("Apply to Base + Original Key"), n_("Apply refit to Basis and save Original_Fit key")),
    ("TOGGLE", n_("Avatar Toggle Only"), n_("Install visibility and covered-body mask toggle")),
)


def last_receipt():
    """Return a copy of the most recent operator receipt dictionary."""
    return dict(_LAST_RECEIPT)


def check_writable_targets(objs, *, allow_armature=False):
    """Refuse linked, library-overridden, or Edit/Pose-Mode objects before any live mutation."""
    allowed_types = ("MESH", "ARMATURE") if allow_armature else ("MESH",)
    for obj in objs:
        if obj is None:
            continue
        if obj.type not in allowed_types:
            raise ValueError(rpt_("'{name}' must be a mesh or armature object", name=obj.name)
                             if allow_armature else rpt_("'{name}' must be a mesh object", name=obj.name))
        in_edit = (obj.type in ("MESH", "ARMATURE") and getattr(obj.data, "is_editmode", False))
        if getattr(obj, "mode", "OBJECT") != "OBJECT" or in_edit:
            raise ValueError(rpt_("Leave Edit or Pose Mode on '{name}' first", name=obj.name))
        sk = getattr(obj.data, "shape_keys", None) if obj.type == "MESH" else None
        for blk in (obj, obj.data, sk):
            if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
                raise ValueError(rpt_(
                    "'{name}' comes from a linked or library-overridden datablock: make it local first",
                    name=obj.name,
                ))


def check_readable_meshes(objs):
    """Ensure read-only reference meshes (such as target body) are valid meshes not in Edit Mode."""
    for obj in objs:
        if obj is None:
            continue
        if obj.type != "MESH":
            raise ValueError(rpt_("'{name}' must be a mesh object", name=obj.name))
        if getattr(obj, "mode", "OBJECT") != "OBJECT" or getattr(obj.data, "is_editmode", False):
            raise ValueError(rpt_("Leave Edit Mode on '{name}' first", name=obj.name))


def _resolve_scene_pair(context, garment_name, body_name, armature_name=""):
    """Resolve garment, body, and optional armature strictly inside ``context.scene``."""
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    garment = scene.objects.get(garment_name) if garment_name else None
    body = scene.objects.get(body_name) if body_name else None
    arm = None
    if armature_name:
        arm = scene.objects.get(armature_name)
        if arm is None or arm.type != "ARMATURE":
            raise ValueError(rpt_("'{name}' must be an armature object", name=armature_name))

    if garment is None or body is None:
        selected = [o for o in scope.selected() if o.type == "MESH"]
        active = scope.active()
        if active is not None and active.type == "MESH" and active not in selected:
            selected.insert(0, active)
        if len(selected) >= 2:
            if body is None:
                rigged = [o for o in selected if find_body_armature(o) is not None and o != garment]
                body = rigged[0] if rigged else (active if active in selected and active != garment else selected[0])
            if garment is None:
                garment = next((o for o in selected if o != body), None)

    if garment is None or body is None or garment == body:
        raise ValueError(rpt_("Select both a target avatar body mesh and a garment mesh in the active scene"))
    scope.take([garment, body] + ([arm] if arm is not None else []))
    return scope, scene, layer, garment, body, arm


class ANGELO_OT_cloth_refit(bpy.types.Operator):
    bl_idname = "angelo.cloth_refit"
    bl_label = "Refit Clothing to Avatar"
    bl_description = "Profile-free alignment, XPBD cloth-physics collision refit, and automatic weight repainting"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    body_name: bpy.props.StringProperty(name="Target Body", default="")
    source_body_name: bpy.props.StringProperty(name="Source Body", default="")
    armature_name: bpy.props.StringProperty(name="Armature", default="")
    align_mode: bpy.props.EnumProperty(name="Placement", items=ALIGN_ITEMS, default="AUTO")
    match_rest_pose: bpy.props.BoolProperty(name="Match A/T Rest Pose", default=True)
    clearance_mm: bpy.props.FloatProperty(name="Clearance (mm)", default=3.5, min=0.0, max=40.0)
    ease_mm: bpy.props.FloatProperty(name="Ease (mm)", default=0.0, min=-5.0, max=40.0)
    hem_offset_mm: bpy.props.FloatProperty(name="Hem Offset (mm)", default=0.0, min=-150.0, max=150.0)
    stiffness: bpy.props.FloatProperty(name="Stretch Stiffness", default=0.82, min=0.05, max=1.0)
    bend_stiffness: bpy.props.FloatProperty(name="Bend Stiffness", default=0.35, min=0.0, max=1.0)
    sim_steps: bpy.props.IntProperty(name="Physics Steps", default=18, min=0, max=MAX_SIM_SUBSTEPS)
    pin_groups: bpy.props.StringProperty(name="Pin Groups", default="")
    transfer_weights: bpy.props.BoolProperty(name="Transfer Weights", default=True)
    weight_smooth_iters: bpy.props.IntProperty(name="Weight Smooth", default=4, min=0, max=20)
    preserve_rigid_islands: bpy.props.BoolProperty(name="Preserve Rigid Trim", default=True)
    max_bone_influences: bpy.props.IntProperty(name="Max Bone Influences", default=4, min=0, max=MAX_BONE_INFLUENCES)
    store_as_shape_key: bpy.props.BoolProperty(name="Store as Shape Key", default=False)
    shape_key_name: bpy.props.StringProperty(name="Shape Key Name", default="")

    def execute(self, context):
        try:
            scope, scene, layer, garment, body, arm = _resolve_scene_pair(
                context, self.garment_name, self.body_name, self.armature_name,
            )
            src_body = scene.objects.get(self.source_body_name) if self.source_body_name else None
            if src_body is not None:
                scope.take([src_body])
            check_writable_targets([garment])
            check_readable_meshes([body, src_body])
            eff_arm = arm or find_body_armature(body)
            if eff_arm is not None and (getattr(eff_arm, "mode", "OBJECT") == "EDIT" or getattr(eff_arm.data, "is_editmode", False)):
                raise ValueError(rpt_("Leave Edit or Pose Mode on '{name}' first", name=eff_arm.name))
            pins = tuple(p.strip() for p in self.pin_groups.split(",") if p.strip())
            res = run_avatar_refit(
                garment, body, source_body=src_body, armature_obj=arm,
                align_mode=self.align_mode, match_rest_pose=self.match_rest_pose,
                clearance_mm=self.clearance_mm, ease_mm=self.ease_mm,
                hem_offset_mm=self.hem_offset_mm, stiffness=self.stiffness,
                bend_stiffness=self.bend_stiffness, sim_steps=self.sim_steps,
                pin_groups=pins,
                transfer_weights=self.transfer_weights, weight_smooth_iters=self.weight_smooth_iters,
                preserve_rigid_islands=self.preserve_rigid_islands,
                max_bone_influences=self.max_bone_influences,
                store_as_shape_key=self.store_as_shape_key,
                shape_key_name=self.shape_key_name or None,
                depsgraph=layer.depsgraph if layer is not None else context.evaluated_depsgraph_get(),
            )
        except (ValueError, OverflowError, card_scene.Refused) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        _LAST_RECEIPT.clear()
        _LAST_RECEIPT.update(res)
        if layer is not None:
            layer.update()
        self.report({"INFO"}, rpt_(
            "Refitted '{garment}' onto '{body}': {clipped} residual clips ({pen:.2f} mm), {bones} bone groups",
            garment=garment.name, body=body.name,
            clipped=res["post_clipped_verts"], pen=res["post_max_penetration_mm"],
            bones=res.get("bone_groups_written", 0),
        ))
        return {"FINISHED"}


class ANGELO_OT_cloth_refit_clipping(bpy.types.Operator):
    bl_idname = "angelo.cloth_refit_clipping"
    bl_label = "Detect & Fix Movement Clipping"
    bl_description = "Sweep avatar poses to detect garment penetration and repair via rest push, corrective keys, or mask"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    body_name: bpy.props.StringProperty(name="Target Body", default="")
    armature_name: bpy.props.StringProperty(name="Armature", default="")
    pose_profile: bpy.props.EnumProperty(name="Pose Battery", items=POSE_ITEMS, default="STANDARD")
    fix_mode: bpy.props.EnumProperty(name="Repair Method", items=FIX_ITEMS, default="HYBRID")
    clearance_mm: bpy.props.FloatProperty(name="Clearance (mm)", default=3.0, min=0.5, max=30.0)
    max_iterations: bpy.props.IntProperty(name="Max Iterations", default=6, min=1, max=MAX_CLIPPING_ITERS)
    create_corrective_keys: bpy.props.BoolProperty(name="Create Corrective Shape Keys", default=False)
    mask_covered_body: bpy.props.BoolProperty(name="Mask Covered Body", default=False)
    mask_group: bpy.props.StringProperty(name="Mask Group", default="")
    preserve_rigid_islands: bpy.props.BoolProperty(name="Preserve Rigid Trim", default=True)
    scan_only: bpy.props.BoolProperty(name="Scan Only", default=False)

    def execute(self, context):
        try:
            _scope, scene, layer, garment, body, arm = _resolve_scene_pair(
                context, self.garment_name, self.body_name, self.armature_name,
            )
            eff_arm = arm or find_body_armature(body)
            check_readable_meshes([garment, body])
            to_check = []
            if not self.scan_only:
                to_check.append(garment)
                if self.mask_covered_body or self.fix_mode == "BODY_MASK":
                    to_check.append(body)
            if eff_arm is not None:
                to_check.append(eff_arm)
            check_writable_targets(to_check, allow_armature=True)
            res = detect_and_fix_clipping(
                scene, layer, body, garment, eff_arm,
                pose_profile=self.pose_profile, fix_mode=self.fix_mode,
                clearance_mm=self.clearance_mm, max_iterations=self.max_iterations,
                create_corrective_keys=self.create_corrective_keys,
                mask_covered_body=self.mask_covered_body,
                mask_group=self.mask_group or None,
                preserve_rigid_islands=self.preserve_rigid_islands,
                scan_only=self.scan_only,
            )
        except (ValueError, OverflowError, card_scene.Refused) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        _LAST_RECEIPT.clear()
        _LAST_RECEIPT.update(res)
        self.report({"INFO"}, rpt_(
            "Clipping check on '{garment}': {pre} -> {post} clipped verts (max {post_mm:.2f} mm, worst: {pose})",
            garment=garment.name, pre=res["pre_clipped_verts"], post=res["post_clipped_verts"],
            post_mm=res["post_max_penetration_mm"], pose=res["post_worst_pose"],
        ))
        return {"FINISHED"}


class ANGELO_OT_cloth_refit_export(bpy.types.Operator):
    bl_idname = "angelo.cloth_refit_export"
    bl_label = "Export Clothing Shape Key & Toggle"
    bl_description = "Save refit as a non-destructive Shape Key, sync body shape keys, and/or wire an avatar toggle"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    body_name: bpy.props.StringProperty(name="Target Body", default="")
    armature_name: bpy.props.StringProperty(name="Armature", default="")
    export_mode: bpy.props.EnumProperty(name="Export Format", items=EXPORT_ITEMS, default="BOTH")
    shape_key_name: bpy.props.StringProperty(name="Shape Key Name", default="")
    sync_body_shape_keys: bpy.props.BoolProperty(name="Sync Body Shape Keys", default=True)
    toggle_property: bpy.props.StringProperty(name="Toggle Property", default="")
    default_visible: bpy.props.BoolProperty(name="Default Visible", default=True)
    mask_covered_body: bpy.props.BoolProperty(name="Mask Covered Body", default=True)
    mask_group: bpy.props.StringProperty(name="Mask Group", default="")
    mask_modifier: bpy.props.StringProperty(name="Mask Modifier", default="")

    def execute(self, context):
        try:
            _scope, _scene, layer, garment, body, arm = _resolve_scene_pair(
                context, self.garment_name, self.body_name, self.armature_name,
            )
            eff_arm = arm or find_body_armature(body)
            to_check = [garment]
            if self.export_mode in ("TOGGLE", "BOTH"):
                to_check.append(body)
                if eff_arm is not None:
                    to_check.append(eff_arm)
            check_readable_meshes([body])
            check_writable_targets(to_check, allow_armature=True)
            res = export_garment_setup(
                garment, body, eff_arm,
                export_mode=self.export_mode, shape_key_name=self.shape_key_name or None,
                sync_body_shape_keys=self.sync_body_shape_keys,
                toggle_property=self.toggle_property or None,
                default_visible=self.default_visible,
                mask_covered_body=self.mask_covered_body,
                mask_group=self.mask_group or None,
                mask_modifier=self.mask_modifier or None,
                depsgraph=layer.depsgraph if layer is not None else context.evaluated_depsgraph_get(),
            )
        except (ValueError, OverflowError, card_scene.Refused) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        _LAST_RECEIPT.clear()
        _LAST_RECEIPT.update(res)
        if layer is not None:
            layer.update()
        self.report({"INFO"}, rpt_("Exported clothing setup ({mode}) for '{garment}'", mode=self.export_mode, garment=garment.name))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_cloth_refit, ANGELO_OT_cloth_refit_clipping, ANGELO_OT_cloth_refit_export)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
