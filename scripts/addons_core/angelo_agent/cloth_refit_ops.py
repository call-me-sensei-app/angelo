# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Profile-free avatar clothing refit Undoable Blender operators.

Re-exports ``run_avatar_refit`` and ``restore_garment_original`` from ``cloth_refit_pipeline`` and
registers five Undoable operators (``angelo.fabric_physics``, ``angelo.cloth_refit``, ``angelo.cloth_refit_restore``,
``angelo.cloth_refit_clipping``, ``angelo.cloth_refit_export``) supporting headless ``EXEC_DEFAULT``.
"""

import bpy

from . import card_scene
from .cloth_body_eval import find_body_armature, score_body_candidate
from .cloth_fabric_library import FABRIC_PRESETS
from .cloth_fabric_ops import ANGELO_OT_fabric_physics
from .cloth_refit_clipping import detect_and_fix_clipping
from .cloth_refit_export import export_garment_setup
from .cloth_refit_pipeline import (  # noqa: F401
    _mesh_world_arrays,
    _read_pin_weights,
    _write_world_verts_to_garment,
    restore_garment_original,
    run_avatar_refit,
)
from .cloth_refit_spec import MAX_BONE_INFLUENCES, MAX_CLIPPING_ITERS, MAX_SIM_SUBSTEPS
from .cloth_visibility_audit import ANGELO_OT_clothing_rom_check
from .ui_text import n_, rpt_
from .display_text import Text, error_message

_LAST_RECEIPT = {}

ALIGN_ITEMS = (
    ("AUTO", n_("Auto-Fit"), n_("Profile-free alignment to target avatar")),
    ("BODY_FRAME", n_("Body Frame"), n_("Align using inferred body frame")),
    ("NONE", n_("Keep Placement"), n_("Keep current garment placement")),
)
POSE_ITEMS = (
    ("STANDARD", n_("Standard Poses"), n_("Arms, torso twist, crouch, and shrug")),
    ("PRE_SIM_SCREEN", n_("Pre-Sim Screen"), n_("Fast 3-pose arm, cross-reach, and seated clearance screen")),
    ("UPPER_BODY", n_("Upper Body"), n_("Arms, torso twist, cross-reach, and shrug")),
    ("LOWER_BODY", n_("Lower Body"), n_("Crouch, stride, seated, and deep squat poses")),
    ("FULL", n_("Full Pose Battery"), n_("Complete full-ROM upper, torso, and lower body poses")),
    ("EXTENDED", n_("Extended Pose Battery"), n_("Complete full-ROM battery including arms down/back, overhead, squat, and hip splits")),
)
WEIGHT_MODE_ITEMS = (
    ("ROBUST_INPAINT", n_("Robust Inpaint (Eigen)"), n_("Confidence-masked harmonic inpainting with double-wall cross-shell coupling")),
    ("GEODESIC", n_("Geodesic (Anti-Leak)"), n_("Part-isolated geodesic weight transfer blocking cross-limb leaks")),
    ("SURFACE", n_("Surface Proximity"), n_("Direct surface proximity weight transfer")),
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
            raise ValueError(Text(n_("'{name}' must be a mesh or armature object"), name=obj.name)
                             if allow_armature else Text(n_("'{name}' must be a mesh object"), name=obj.name))
        in_edit = (obj.type in ("MESH", "ARMATURE") and getattr(obj.data, "is_editmode", False))
        if getattr(obj, "mode", "OBJECT") != "OBJECT" or in_edit:
            raise ValueError(Text(n_("Leave Edit or Pose Mode on '{name}' first"), name=obj.name))
        sk = getattr(obj.data, "shape_keys", None) if obj.type == "MESH" else None
        for blk in (obj, obj.data, sk):
            if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
                raise ValueError(Text(n_("'{name}' comes from a linked or library-overridden datablock: make it local first"),
                    name=obj.name,
                ))


def check_readable_meshes(objs):
    """Ensure read-only reference meshes (such as target body) are valid meshes not in Edit Mode."""
    for obj in objs:
        if obj is None:
            continue
        if obj.type != "MESH":
            raise ValueError(Text(n_("'{name}' must be a mesh object"), name=obj.name))
        if getattr(obj, "mode", "OBJECT") != "OBJECT" or getattr(obj.data, "is_editmode", False):
            raise ValueError(Text(n_("Leave Edit Mode on '{name}' first"), name=obj.name))


def _resolve_scope(context):
    return card_scene.resolve(context)


def _resolve_scene_pair(context, garment_name, body_name, armature_name=""):
    """Resolve garment, body, and optional armature strictly inside ``context.scene``."""
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    garment = None
    if garment_name:
        garment = scene.objects.get(garment_name)
        if garment is None:
            raise ValueError(Text(n_("Garment '{name}' was not found in the active scene"), name=garment_name))
    body = None
    if body_name:
        body = scene.objects.get(body_name)
        if body is None:
            raise ValueError(Text(n_("Target body '{name}' was not found in the active scene"), name=body_name))
    arm = None
    if armature_name:
        arm = scene.objects.get(armature_name)
        if arm is None or arm.type != "ARMATURE":
            raise ValueError(Text(n_("'{name}' must be an armature object"), name=armature_name))

    if garment is None or body is None:
        selected = [o for o in scope.selected() if o.type == "MESH"]
        active = scope.active()
        if active is not None and active.type == "MESH" and active not in selected:
            selected.insert(0, active)
        if len(selected) >= 2:
            if body is None:
                cands = [o for o in selected if o != garment]
                body = max(cands, key=score_body_candidate)
            if garment is None:
                garment = next((o for o in selected if o != body), None)

    if garment is None or body is None or garment == body:
        raise ValueError(Text(n_("Select both a target avatar body mesh and a garment mesh in the active scene")))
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
    fabric_preset: bpy.props.StringProperty(name="Fabric Preset", default="", options={"SKIP_SAVE"})
    variant_seed: bpy.props.IntProperty(name="Variant Seed", default=0, min=0, max=999999)
    transfer_weights: bpy.props.BoolProperty(name="Transfer Weights", default=True)
    weight_transfer_mode: bpy.props.EnumProperty(name="Weight Mode", items=WEIGHT_MODE_ITEMS, default="GEODESIC")
    inpaint_mode: bpy.props.StringProperty(name="Inpaint Mode", default="POINT")
    anatomy_guard: bpy.props.StringProperty(name="Anatomy Guard", default="AUTO")
    transfer_mask: bpy.props.StringProperty(name="Transfer Mask", default="")
    inpaint_mask: bpy.props.StringProperty(name="Inpaint Mask", default="")
    inpaint_threshold: bpy.props.FloatProperty(name="Inpaint Threshold", default=0.5, min=0.0, max=1.0)
    smooth_strength: bpy.props.FloatProperty(name="Inpaint Smooth", default=0.25, min=0.0, max=1.0)
    weight_smooth_iters: bpy.props.IntProperty(name="Weight Smooth", default=4, min=0, max=20)
    preserve_rigid_islands: bpy.props.BoolProperty(name="Preserve Rigid Trim", default=True)
    max_bone_influences: bpy.props.IntProperty(name="Max Bone Influences", default=4, min=0, max=MAX_BONE_INFLUENCES)
    tag_spring_chains: bpy.props.BoolProperty(name="Tag Spring Hems", default=False)
    store_as_shape_key: bpy.props.BoolProperty(name="Store as Shape Key", default=False)
    shape_key_name: bpy.props.StringProperty(name="Shape Key Name", default="")

    def execute(self, context):
        try:
            scope, scene, layer, garment, body, arm = _resolve_scene_pair(
                context, self.garment_name, self.body_name, self.armature_name,
            )
            src_body = None
            if self.source_body_name:
                src_body = scene.objects.get(self.source_body_name)
                if src_body is None:
                    raise ValueError(Text(n_("Source body '{name}' was not found in the active scene"), name=self.source_body_name))
                scope.take([src_body])
            check_writable_targets([garment])
            check_readable_meshes([body, src_body])
            eff_arm = arm or find_body_armature(body)
            if eff_arm is not None and (getattr(eff_arm, "mode", "OBJECT") == "EDIT" or getattr(eff_arm.data, "is_editmode", False)):
                raise ValueError(Text(n_("Leave Edit or Pose Mode on '{name}' first"), name=eff_arm.name))
            fab = self.fabric_preset.strip().upper() or None
            if fab is not None and fab not in FABRIC_PRESETS:
                raise ValueError(Text(n_("Unknown fabric preset '{preset}'"), preset=fab))
            pins = tuple(p.strip() for p in self.pin_groups.split(",") if p.strip())
            res = run_avatar_refit(
                garment, body, source_body=src_body, armature_obj=arm,
                align_mode=self.align_mode, match_rest_pose=self.match_rest_pose,
                clearance_mm=self.clearance_mm, ease_mm=self.ease_mm,
                hem_offset_mm=self.hem_offset_mm, stiffness=self.stiffness,
                bend_stiffness=self.bend_stiffness, sim_steps=self.sim_steps,
                pin_groups=pins, fabric_preset=fab, variant_seed=self.variant_seed,
                transfer_weights=self.transfer_weights,
                weight_transfer_mode=self.weight_transfer_mode,
                weight_smooth_iters=self.weight_smooth_iters,
                inpaint_mode=self.inpaint_mode,
                anatomy_guard=self.anatomy_guard,
                transfer_mask=self.transfer_mask,
                inpaint_mask=self.inpaint_mask,
                inpaint_threshold=self.inpaint_threshold,
                smooth_strength=self.smooth_strength,
                preserve_rigid_islands=self.preserve_rigid_islands,
                max_bone_influences=self.max_bone_influences,
                tag_spring_chains=self.tag_spring_chains,
                store_as_shape_key=self.store_as_shape_key,
                shape_key_name=self.shape_key_name or None,
                depsgraph=layer.depsgraph if layer is not None else context.evaluated_depsgraph_get(),
            )
        except (ValueError, OverflowError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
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


class ANGELO_OT_cloth_refit_restore(bpy.types.Operator):
    bl_idname = "angelo.cloth_refit_restore"
    bl_label = "Restore Original Garment Shape"
    bl_description = "Restore a refitted garment mesh back to its cached pre-refit coordinates"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")

    def execute(self, context):
        try:
            scope = _resolve_scope(context)
            scene, layer = scope.scene, scope.view_layer()
            garment = scene.objects.get(self.garment_name) if self.garment_name else scope.active()
            if garment is None:
                raise ValueError(Text(n_("Select a garment mesh to restore")))
            scope.take([garment])
            check_writable_targets([garment])
            res = restore_garment_original(garment)
        except (ValueError, OverflowError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_RECEIPT.clear()
        _LAST_RECEIPT.update(res)
        if layer is not None:
            layer.update()
        self.report({"INFO"}, rpt_("Restored original shape of '{garment}'", garment=garment.name))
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
    use_frame_range: bpy.props.BoolProperty(name="Include Frame Range", default=False)
    frame_start: bpy.props.IntProperty(name="Start Frame", default=1, min=-10000, max=100000)
    frame_end: bpy.props.IntProperty(name="End Frame", default=25, min=-10000, max=100000)
    frame_step: bpy.props.IntProperty(name="Frame Step", default=5, min=1, max=60)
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
                pose_profile=self.pose_profile,
                frame_start=(self.frame_start if self.use_frame_range else None),
                frame_end=(self.frame_end if self.use_frame_range else None),
                frame_step=self.frame_step,
                fix_mode=self.fix_mode,
                clearance_mm=self.clearance_mm, max_iterations=self.max_iterations,
                create_corrective_keys=self.create_corrective_keys,
                mask_covered_body=self.mask_covered_body,
                mask_group=self.mask_group or None,
                preserve_rigid_islands=self.preserve_rigid_islands,
                scan_only=self.scan_only,
            )
        except (ValueError, OverflowError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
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
        except (ValueError, OverflowError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_RECEIPT.clear()
        _LAST_RECEIPT.update(res)
        if layer is not None:
            layer.update()
        self.report({"INFO"}, rpt_("Exported clothing setup ({mode}) for '{garment}'", mode=self.export_mode, garment=garment.name))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_fabric_physics,
    ANGELO_OT_cloth_refit,
    ANGELO_OT_cloth_refit_restore,
    ANGELO_OT_cloth_refit_clipping,
    ANGELO_OT_cloth_refit_export,
    ANGELO_OT_clothing_rom_check,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
