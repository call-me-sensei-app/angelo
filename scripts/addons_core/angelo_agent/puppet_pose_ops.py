# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged transactional kernels and Undoable Blender operators for Tactile Hand Feel & Full-Body Puppet Posing."""

import bpy

from . import (
    card_scene,
    puppet_pose_core as core,
    puppet_pose_modal as modal_mod,
    tactile_hand_feel as hand_feel,
    tactile_hand_feel_modal as hand_modal,
)
from .action_budget import _update_stage
from .action_context import _readback
from .puppet_pose_spec import FOOT_CONTACT_MODES, MAX_PLANT_FRAMES, TACTILE_HAND_MODES, TACTILE_HAND_SIDES, TWEEN_MODES
from .refusal_codes import RefusalError
from .ui_text import n_, plural_, rpt_
from .display_text import Text, error_message


def _check_not_linked_armature(obj, label):
    if obj is None:
        return
    for blk in (obj, obj.data):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise RefusalError("%s %r comes from a linked or overridden library" % (label, obj.name), code="UNSUPPORTED")


def _resolve_armature_scope(context, armature_name=""):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    arm = scene.objects.get(armature_name) if armature_name else scope.active()
    if arm is None or arm.type != "ARMATURE":
        for obj in scope.selected():
            if obj.type == "ARMATURE":
                arm = obj
                break
    if arm is None or arm.type != "ARMATURE":
        raise ValueError(Text(n_("Select a character armature first")))
    scope.take([arm])
    return scope, scene, layer, arm


def _prepare_staged_action_for_keying(context, obj, target_handle):
    """Ensure staging never mutates or aliases a live Action before calling ``keyframe_insert``."""
    ad = obj.animation_data
    if ad is not None and ad.action is not None and ad.action not in context.owned_ids:
        old_act = ad.action
        slot_handle = getattr(ad, "action_slot_handle", None)
        new_act = old_act.copy()
        context.track_id(new_act)
        ad.action = new_act
        if slot_handle is not None:
            try:
                ad.action_slot_handle = slot_handle
            except (AttributeError, TypeError):
                pass
    from .program_names import name_new_slot
    name_new_slot(context.extras, obj, target_handle)


def _track_staged_action_after_keying(context, obj, target_handle):
    """Register any newly created Action with ``context.track_id`` so PREVIEW cleans up and APPLY commits."""
    ad = obj.animation_data
    if ad is None or ad.action is None:
        return
    act = ad.action
    if act not in context.owned_ids:
        context.track_id(act)
        live = context.extras.get("live_names", {}).get(target_handle)
        if live is not None:
            act.name = live + "Action"


def apply_tactile_hand_feel(context, obj, operation):
    """Staged transactional kernel for ``tactile_hand_feel`` (PREVIEW safe, single Undo on APPLY)."""
    params = operation["parameters"]
    if obj.type != "ARMATURE" or obj.data is None:
        raise RefusalError("tactile_hand_feel requires an ARMATURE target", code="VALIDATION")
    _check_not_linked_armature(obj, "tactile_hand_feel target")  # i18n: model-facing staged action refusal label
    explicit_props = []
    for ref in params.get("props") or ():
        p = context.resolve(ref)
        if p is not None and p.type == "MESH":
            explicit_props.append(p)
    explicit_mesh = None
    if params.get("mesh") is not None:
        explicit_mesh = context.resolve(params["mesh"])
        if explicit_mesh is None or explicit_mesh.type != "MESH":
            raise RefusalError("tactile_hand_feel mesh must resolve to a MESH object", code="VALIDATION")
    if params["keyframe"]:
        _prepare_staged_action_for_keying(context, obj, operation["target"])
    try:
        with bpy.context.temp_override(scene=context.scene, view_layer=context.view_layer):
            res = hand_feel.solve_tactile_hand_step(
                context.scene,
                context.view_layer,
                obj,
                side=params["side"],
                mode=params["mode"],
                target_wrist_world=params.get("target_wrist_world"),
                explicit_props=explicit_props or None,
                skinned_mesh=explicit_mesh,
                auto_sense_radius_m=params["auto_sense_radius_m"],
                clearance_mm=params["clearance_mm"],
                thumb_opposition=params["thumb_opposition"],
                spread_to_fit=params["spread_to_fit"],
                self_contact=params["self_contact"],
                keyframe=params["keyframe"],
            )
    except ValueError as err:
        raise RefusalError("tactile_hand_feel: %s" % err, code="VALIDATION") from err
    finally:
        _track_staged_action_after_keying(context, obj, operation["target"])
    _update_stage(context)
    return _readback(obj, operation, **res)


def apply_puppet_body_pose(context, obj, operation):
    """Staged transactional kernel for ``puppet_body_pose`` (PREVIEW safe, single Undo on APPLY)."""
    params = operation["parameters"]
    if obj.type != "ARMATURE" or obj.data is None:
        raise RefusalError("puppet_body_pose requires an ARMATURE target", code="VALIDATION")
    _check_not_linked_armature(obj, "puppet_body_pose target")  # i18n: model-facing staged action refusal label
    op = params["operation"]
    will_key = bool(params["keyframe"]) or op == "PLANT_FEET"
    if will_key:
        _prepare_staged_action_for_keying(context, obj, operation["target"])
    try:
        with bpy.context.temp_override(scene=context.scene, view_layer=context.view_layer):
            if op == "FIT_GROUND":
                res = core.fit_ground_plane(context.scene, context.view_layer, obj)
            elif op == "PLANT_FEET":
                # Explicit [frame_start, frame_end] (up to MAX_PLANT_FRAMES); defaults to first 24 frames of scene range.
                fs = params.get("frame_start")
                fe = params.get("frame_end")
                if fs is None or fe is None:
                    fs = context.scene.frame_start
                    fe = min(context.scene.frame_end, fs + 24)
                res = core.plant_feet_between_keys(
                    context.scene, context.view_layer, obj, fs, fe,
                    ground_height=params.get("ground_height"),
                    tolerance_mm=params["contact_tolerance_mm"],
                )
                res.setdefault("frame_start", int(fs))
                res.setdefault("frame_end", int(fe))
            elif op == "PASTE_MIRRORED":
                res = core.paste_mirrored_pose(context.scene, context.view_layer, obj, keyframe=params["keyframe"])
            elif op == "TWEEN_POSE":
                res = core.apply_pose_tween(
                    context.scene, context.view_layer, obj,
                    mode=params["tween_mode"],
                    factor=params["tween_factor"],
                    follow_hips=params["follow_hips"],
                    keyframe=params["keyframe"],
                )
            else:
                res = core.solve_puppet_pose(
                    context.scene, context.view_layer, obj,
                    constraints=params.get("constraints") or (),
                    world_offset=params.get("world_offset"),
                    foot_contact_mode=params["foot_contact_mode"],
                    floor_collision=params["floor_collision"],
                    ground_height=params.get("ground_height"),
                    avoid_body_collision=params["avoid_body_collision"],
                    limits=params["limits"],
                    balance=params["balance"],
                    keyframe=params["keyframe"],
                )
    except ValueError as err:
        raise RefusalError("puppet_body_pose: %s" % err, code="VALIDATION") from err
    finally:
        _track_staged_action_after_keying(context, obj, operation["target"])
    _update_stage(context)
    res.pop("operation", None)
    label = (params.get("label") or "").strip()
    if label:
        obj["angelo_puppet_last_label"] = label
        res["label"] = label
    return _readback(obj, operation, puppet_operation=op, **res)


class ANGELO_OT_tactile_hand_feel_apply(bpy.types.Operator):
    """Run one-shot proximity-sensed Tactile Hand Feel contour drape or grasp"""

    bl_idname = "angelo.tactile_hand_feel_apply"
    bl_label = "Tactile Hand Feel Apply"
    bl_description = "Run one-shot proximity-sensed Tactile Hand Feel contour drape or grasp"
    bl_options = {"REGISTER", "UNDO"}

    armature_name: bpy.props.StringProperty(name="Armature", default="")
    side: bpy.props.EnumProperty(name="Hand", items=[(s, s.title(), "") for s in TACTILE_HAND_SIDES], default="RIGHT")
    mode: bpy.props.EnumProperty(name="Mode", items=[(m, m.replace("_", " ").title(), "") for m in TACTILE_HAND_MODES], default="SURFACE_DRAPE")
    clearance_mm: bpy.props.FloatProperty(name="Clearance (mm)", default=1.5, min=0.0, max=20.0)
    thumb_opposition: bpy.props.BoolProperty(name="Thumb Opposition", default=True)
    keyframe: bpy.props.BoolProperty(name="Keyframe", default=False)

    def execute(self, context):
        try:
            _scope, scene, layer, arm = _resolve_armature_scope(context, self.armature_name)
            res = hand_feel.solve_tactile_hand_step(
                scene, layer, arm, side=self.side, mode=self.mode,
                clearance_mm=self.clearance_mm, thumb_opposition=self.thumb_opposition,
                keyframe=self.keyframe,
            )
        except (ValueError, RefusalError) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        contacts_txt = plural_(int(res["phalanx_contacts"]), "{count} contact", "{count} contacts")
        surfaces_txt = plural_(len(res["sensed_surfaces"]), "{count} surface", "{count} surfaces")
        self.report({"INFO"}, rpt_("Tactile Hand Feel: {contacts} on {surfaces}",
                                   contacts=contacts_txt, surfaces=surfaces_txt))
        return {"FINISHED"}


class ANGELO_OT_puppet_pose_plant_feet(bpy.types.Operator):
    """Plant grounded feet cleanly between keyframes across [frame_start, frame_end] (up to 250 frames)"""

    bl_idname = "angelo.puppet_pose_plant_feet"
    bl_label = "Plant Feet Between Keys"
    bl_description = "Plant grounded feet across [frame_start, frame_end] (up to 250 frames) to eliminate foot sliding"
    bl_options = {"REGISTER", "UNDO"}

    armature_name: bpy.props.StringProperty(name="Armature", default="")
    frame_start: bpy.props.IntProperty(name="Start Frame", default=1)
    frame_end: bpy.props.IntProperty(name="End Frame", default=24)
    tolerance_mm: bpy.props.FloatProperty(name="Contact Tolerance (mm)", default=5.0, min=0.5, max=50.0)

    def execute(self, context):
        try:
            _scope, scene, layer, arm = _resolve_armature_scope(context, self.armature_name)
            fs = min(int(self.frame_start), int(self.frame_end))
            fe = min(max(int(self.frame_start), int(self.frame_end)), fs + MAX_PLANT_FRAMES - 1)
            res = core.plant_feet_between_keys(
                scene, layer, arm, fs, fe, tolerance_mm=self.tolerance_mm,
            )
        except (ValueError, RefusalError) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        self.report({"INFO"}, plural_(
            int(res["frames_planted"]),
            "Planted feet across {count} frame",
            "Planted feet across {count} frames",
        ))
        return {"FINISHED"}


class ANGELO_OT_puppet_pose_fit_ground(bpy.types.Operator):
    """Fit the puppet posing ground plane beneath the character's lowest sole"""

    bl_idname = "angelo.puppet_pose_fit_ground"
    bl_label = "Fit Puppet Ground Plane"
    bl_description = "Fit the puppet posing ground plane beneath the character's lowest sole"
    bl_options = {"REGISTER", "UNDO"}

    armature_name: bpy.props.StringProperty(name="Armature", default="")

    def execute(self, context):
        try:
            _scope, scene, layer, arm = _resolve_armature_scope(context, self.armature_name)
            res = core.fit_ground_plane(scene, layer, arm)
        except (ValueError, RefusalError) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Fitted ground plane at Z = {z:.3f} m", z=res["ground_height"]))
        return {"FINISHED"}


class ANGELO_OT_puppet_pose_mirror(bpy.types.Operator):
    """Bilaterally mirror the current armature pose across X (Paste Mirrored)"""

    bl_idname = "angelo.puppet_pose_mirror"
    bl_label = "Paste Mirrored Pose"
    bl_description = "Bilaterally mirror the current armature pose across X"
    bl_options = {"REGISTER", "UNDO"}

    armature_name: bpy.props.StringProperty(name="Armature", default="")
    keyframe: bpy.props.BoolProperty(name="Keyframe", default=False)

    def execute(self, context):
        try:
            _scope, scene, layer, arm = _resolve_armature_scope(context, self.armature_name)
            res = core.paste_mirrored_pose(scene, layer, arm, keyframe=self.keyframe)
        except (ValueError, RefusalError) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Mirrored {count} pose bones", count=res["mirrored_bones"]))
        return {"FINISHED"}


class ANGELO_OT_puppet_pose_tween(bpy.types.Operator):
    """Apply Breakdown, Push, Relax, or Blend-to-Neighbor pose tweening between keyframes"""

    bl_idname = "angelo.puppet_pose_tween"
    bl_label = "Apply Pose Tween"
    bl_description = "Apply Breakdown, Push, Relax, or Blend-to-Neighbor pose tweening between keyframes"
    bl_options = {"REGISTER", "UNDO"}

    armature_name: bpy.props.StringProperty(name="Armature", default="")
    mode: bpy.props.EnumProperty(name="Mode", items=[(m, m.replace("_", " ").title(), "") for m in TWEEN_MODES], default="BREAKDOWN")
    factor: bpy.props.FloatProperty(name="Factor", default=0.5, min=-0.5, max=1.5)
    follow_hips: bpy.props.BoolProperty(name="Follow Hips", default=False)
    keyframe: bpy.props.BoolProperty(name="Keyframe", default=True)

    def execute(self, context):
        try:
            _scope, scene, layer, arm = _resolve_armature_scope(context, self.armature_name)
            res = core.apply_pose_tween(
                scene, layer, arm, mode=self.mode, factor=self.factor,
                follow_hips=self.follow_hips, keyframe=self.keyframe,
            )
        except (ValueError, RefusalError) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Tweened {count} bones ({mode})", count=res["bones_tweened"], mode=self.mode.title()))
        return {"FINISHED"}


_CLASSES = (
    ANGELO_OT_tactile_hand_feel_apply,
    ANGELO_OT_puppet_pose_plant_feet,
    ANGELO_OT_puppet_pose_fit_ground,
    ANGELO_OT_puppet_pose_mirror,
    ANGELO_OT_puppet_pose_tween,
)


def register():
    hand_feel.register()
    hand_modal.register()
    modal_mod.register()
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    modal_mod.unregister()
    hand_modal.unregister()
    hand_feel.unregister()
