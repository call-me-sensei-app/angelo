# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""30-preset Path Ease Library, Even Speed arc-length re-timing, Face Travel Direction (+ Action-bound Restore),
and read-only Motion Path Inspection for Angelo Animator Pack."""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import (
    anim_channels,  # noqa: F401
    animator_path_timing_math as ptm,  # noqa: F401
    animator_pivot_xform as px,  # noqa: F401
    animator_tools_math as tmath,  # noqa: F401
    animator_trails_sampling as tr_samp,  # noqa: F401
)
from .animator_path_ease_ops import apply_ease_preset, apply_even_speed  # noqa: F401
from .animator_path_face_travel import (  # noqa: F401
    _backup_key, _backup_matches_current_binding, _read_face_travel_backups, _rotation_fcurves_for_target,
    _serialize_rotation_backup, _write_face_travel_backups, apply_face_travel_direction, has_face_travel_backup,
    inspect_motion_path, restore_face_travel_direction,
)
from .animator_path_timing_core import (  # noqa: F401
    _active_binding_identity, _apply_native_ease_to_fcurve, _bone_path_prefix, _check_location_writable,
    _clear_interior_subframe_location_keys, _ensure_safe_action_slot, _location_segment_indices, _preserve_frame,
    _resolve_target_bone, _sample_world_matrices_subsampled, _scene_fps, _scene_unit_scale,
    _set_range_bezier_auto_clamped, _strict_channelbag, _target_fcurves_for_scope, _write_continuous_rotation_world,
    _write_location_only_world,
)
from .animator_repath_core import _action_frame_bounds
from .ui_text import n_, rpt_

_MSG_NEED_TARGET = n_("Select an armature or animated object first.")
_MSG_EASE_APPLIED = n_("Applied {preset} easing to {target} ({count} segments updated).")
_MSG_EASE_SHAPE_APPLIED = n_(
    "Re-timed {target} with {preset} (speed variation {cv_before:.1f}% → {cv_after:.1f}%, dev {dev:.2f} mm)."
)
_MSG_EVEN_SPEED_OK = n_(
    "Even Speed on {target}: variation {cv_before:.1f}% → {cv_after:.1f}% · avg {avg:.2f} m/s."
)
_MSG_FACE_TRAVEL_OK = n_("Aligned {target} rotation to travel direction across {count} frames.")
_MSG_FACE_RESTORE_OK = n_("Restored original rotation on {target}.")
_MSG_FACE_NO_BACKUP = n_("No saved pre-Face-Travel rotation backup found on {target}.")

EASE_PRESET_CHOICES = (
    ("LINEAR", n_("Linear (Uniform)"), n_("Uniform linear velocity between keyframes")),
    ("SINE_IN", n_("Smooth · Sine In"), n_("Gentle sinusoidal slow start")),
    ("SINE_OUT", n_("Smooth · Sine Out"), n_("Gentle sinusoidal slow landing")),
    ("SINE_IN_OUT", n_("Smooth · Sine In-Out"), n_("Gentle sinusoidal ease on both ends")),
    ("QUAD_IN", n_("Smooth · Quad In"), n_("Quadratic acceleration from rest")),
    ("QUAD_OUT", n_("Smooth · Quad Out"), n_("Quadratic deceleration to rest")),
    ("QUAD_IN_OUT", n_("Smooth · Quad In-Out"), n_("Balanced quadratic ease in and out")),
    ("CUBIC_IN", n_("Smooth · Cubic In"), n_("Smooth cubic slow start")),
    ("CUBIC_OUT", n_("Smooth · Cubic Out"), n_("Smooth cubic slow settle")),
    ("CUBIC_IN_OUT", n_("Smooth · Cubic In-Out"), n_("Classic smooth S-curve ease in and out")),
    ("QUART_IN", n_("Snappy · Quart In"), n_("Strong quartic slow start")),
    ("QUART_OUT", n_("Snappy · Quart Out"), n_("Strong quartic snappy landing")),
    ("QUART_IN_OUT", n_("Snappy · Quart In-Out"), n_("Punchy quartic ease in and out")),
    ("QUINT_IN", n_("Snappy · Quint In"), n_("Heavy quintic hold before fast launch")),
    ("QUINT_OUT", n_("Snappy · Quint Out"), n_("Fast launch with long delicate settle")),
    ("QUINT_IN_OUT", n_("Snappy · Quint In-Out"), n_("Dramatic slow-fast-slow S-curve")),
    ("EXPO_IN", n_("Snappy · Expo In"), n_("Exponential snap acceleration")),
    ("EXPO_OUT", n_("Snappy · Expo Out"), n_("Exponential fast strike with crisp settle")),
    ("EXPO_IN_OUT", n_("Snappy · Expo In-Out"), n_("Extreme whip ease in and out")),
    ("CIRC_IN", n_("Snappy · Circ In"), n_("Circular arc build-up")),
    ("CIRC_OUT", n_("Snappy · Circ Out"), n_("Circular arc deceleration")),
    ("CIRC_IN_OUT", n_("Snappy · Circ In-Out"), n_("Circular arc ease in and out")),
    ("BACK_IN", n_("Dynamic · Back In (Anticipate)"), n_("Pulls back slightly before launching")),
    ("BACK_OUT", n_("Dynamic · Back Out (Overshoot)"), n_("Overshoots target slightly before settling")),
    ("BACK_IN_OUT", n_("Dynamic · Back In-Out"), n_("Anticipation and overshoot settle")),
    ("BOUNCE_IN", n_("Dynamic · Bounce In"), n_("Reverse bounce acceleration")),
    ("BOUNCE_OUT", n_("Dynamic · Bounce Out"), n_("Gravity bounce impact settle")),
    ("BOUNCE_IN_OUT", n_("Dynamic · Bounce In-Out"), n_("Symmetric bounce in and out")),
    ("ELASTIC_OUT", n_("Dynamic · Elastic Out (Spring)"), n_("Spring oscillation overshoot settle")),
    ("GRAVITY_ARC", n_("Dynamic · Gravity Arc (Apex Hang)"), n_("Fast launch, slow midpoint apex hang, fast landing")),
)

_AXIS_ITEMS = (
    ("+Y", n_("+Y"), n_("Positive Y axis")),
    ("-Y", n_("-Y"), n_("Negative Y axis")),
    ("+X", n_("+X"), n_("Positive X axis")),
    ("-X", n_("-X"), n_("Negative X axis")),
    ("+Z", n_("+Z"), n_("Positive Z axis")),
    ("-Z", n_("-Z"), n_("Negative Z axis")),
)

_CHANNEL_SCOPE_ITEMS = (
    ("LOCATION", n_("Location Only (Path)"), n_("Ease location channels only without touching rotation, scale, or custom properties")),
    ("ROTATION", n_("Rotation Only"), n_("Ease rotation channels only")),
    ("SCALE", n_("Scale Only"), n_("Ease scale channels only")),
    ("TRANSFORMS", n_("All Transforms"), n_("Ease location, rotation, and scale channels")),
    ("ALL", n_("All Active Channels"), n_("Ease every unlocked channel on the target bone or object")),
)

_OVERSHOOT_ITEMS = (
    ("CLAMP", n_("Clamp to Path"), n_("Keep positions strictly inside the path bounds and warn if clipped")),
    ("EXTEND_TANGENT", n_("Extend Along Tangent"), n_("Allow Back/Elastic presets to anticipate or overshoot along entry/exit tangents")),
)


def _prefill_operator_bounds(op, context):
    obj = context.active_object
    if obj is None or context.scene is None:
        return
    a0, a1 = _action_frame_bounds(obj, context.scene)
    if not op.properties.is_property_set("frame_start"):
        op.frame_start = int(a0)
    if not op.properties.is_property_set("frame_end"):
        op.frame_end = int(a1)


class ANGELO_OT_anim_apply_ease_preset(bpy.types.Operator):
    """Apply one of 30 easing presets natively to keyframes or with 3D path-shape locking"""

    bl_idname = "angelo.anim_apply_ease_preset"
    bl_label = "Apply Path Ease Preset"
    bl_description = "Apply one of 30 easing presets to native keyframes or re-time speed while locking 3D path shape"
    bl_options = {"REGISTER", "UNDO"}

    preset: EnumProperty(name="Ease Preset", items=EASE_PRESET_CHOICES, default="CUBIC_IN_OUT")
    bone_name: StringProperty(name="Bone", default="", options={"SKIP_SAVE"})
    frame_start: IntProperty(name="Start Frame", default=1)
    frame_end: IntProperty(name="End Frame", default=24)
    preserve_path_shape: BoolProperty(
        name="Lock 3D Path Shape",
        description="Re-time speed along the exact 3D trajectory arc without altering its spatial shape",
        default=False,
    )
    per_segment: BoolProperty(
        name="Per Keyframe Segment",
        description="Apply shape-locked easing independently between consecutive location keyframes",
        default=True,
    )
    channel_scope: EnumProperty(
        name="Channels",
        items=_CHANNEL_SCOPE_ITEMS,
        default="LOCATION",
    )
    overshoot_mode: EnumProperty(
        name="Overshoot Handling",
        items=_OVERSHOOT_ITEMS,
        default="CLAMP",
    )

    @classmethod
    def poll(cls, context):
        return context.active_object is not None

    def invoke(self, context, _event):
        _prefill_operator_bounds(self, context)
        if not bpy.app.background and getattr(context, "window_manager", None) is not None:
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def execute(self, context):
        obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_TARGET))
            return {"CANCELLED"}
        per_seg = (
            self.per_segment
            if self.properties.is_property_set("per_segment")
            else (None if self.preset == "GRAVITY_ARC" else self.per_segment)
        )
        try:
            res = apply_ease_preset(
                context.scene,
                obj,
                preset=self.preset,
                bone_name=self.bone_name.strip(),
                frame_start=self.frame_start,
                frame_end=self.frame_end,
                preserve_path_shape=self.preserve_path_shape,
                per_segment=per_seg,
                channel_scope=self.channel_scope,
                overshoot_mode=self.overshoot_mode,
                view_layer=context.view_layer,
            )
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        from . import animator_trails_ghost as tg
        tg.refresh_active_overlays(context.scene, context.view_layer)
        if self.preserve_path_shape:
            self.report({"INFO"}, rpt_(
                _MSG_EASE_SHAPE_APPLIED,
                preset=res["preset"],
                target=res["bone_name"] or res["target_object"],
                cv_before=res["speed_cv_before"] * 100.0,
                cv_after=res["speed_cv_after"] * 100.0,
                dev=res["max_path_deviation_mm"],
            ))
        else:
            self.report({"INFO"}, rpt_(
                _MSG_EASE_APPLIED,
                preset=res["preset"],
                target=res["bone_name"] or res["target_object"],
                count=res["segments_modified"],
            ))
        return {"FINISHED"}


class ANGELO_OT_anim_even_speed(bpy.types.Operator):
    """Make an animated object or bone move at uniform constant speed along its 3D path"""

    bl_idname = "angelo.anim_even_speed"
    bl_label = "Make Motion Even Speed"
    bl_description = "Re-time animation to uniform arc-length velocity along its existing 3D trajectory"
    bl_options = {"REGISTER", "UNDO"}

    bone_name: StringProperty(name="Bone", default="", options={"SKIP_SAVE"})
    frame_start: IntProperty(name="Start Frame", default=1)
    frame_end: IntProperty(name="End Frame", default=24)
    per_segment: BoolProperty(
        name="Per Keyframe Segment",
        description="Equalize speed inside each keyframe segment instead of across the full range",
        default=False,
    )
    retime_rotation: BoolProperty(
        name="Sync Rotation Timing",
        description="Also re-time rotation along the path so turns stay aligned with retimed positions",
        default=False,
    )

    @classmethod
    def poll(cls, context):
        return context.active_object is not None

    def invoke(self, context, _event):
        _prefill_operator_bounds(self, context)
        if not bpy.app.background and getattr(context, "window_manager", None) is not None:
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def execute(self, context):
        obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_TARGET))
            return {"CANCELLED"}
        try:
            res = apply_even_speed(
                context.scene,
                obj,
                bone_name=self.bone_name.strip(),
                frame_start=self.frame_start,
                frame_end=self.frame_end,
                per_segment=self.per_segment,
                retime_rotation=self.retime_rotation,
                view_layer=context.view_layer,
            )
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        from . import animator_trails_ghost as tg
        tg.refresh_active_overlays(context.scene, context.view_layer)
        self.report({"INFO"}, rpt_(
            _MSG_EVEN_SPEED_OK,
            target=res["bone_name"] or res["target_object"],
            cv_before=res["speed_cv_before"] * 100.0,
            cv_after=res["speed_cv_after"] * 100.0,
            avg=res["avg_speed_mps"],
        ))
        return {"FINISHED"}


class ANGELO_OT_anim_face_travel(bpy.types.Operator):
    """Automatically rotate an animated object or bone to face its travel direction (with 1-click restore)"""

    bl_idname = "angelo.anim_face_travel"
    bl_label = "Face Travel Direction"
    bl_description = "Rotate an animated object or bone along its travel tangent, or restore its original rotation"
    bl_options = {"REGISTER", "UNDO"}

    bone_name: StringProperty(name="Bone", default="", options={"SKIP_SAVE"})
    frame_start: IntProperty(name="Start Frame", default=1)
    frame_end: IntProperty(name="End Frame", default=24)
    forward_axis: EnumProperty(name="Forward Axis", items=_AXIS_ITEMS, default="+Y")
    up_axis: EnumProperty(name="Up Axis", items=_AXIS_ITEMS, default="+Z")
    full_3d: BoolProperty(
        name="Full 3D Pitch & Yaw",
        description="Pitch up and down with 3D motion instead of staying upright around world +Z",
        default=False,
    )
    bank_strength: FloatProperty(
        name="Turn Banking",
        description="Positive banks inward into turns; negative leans outward",
        default=0.0, min=-2.0, max=2.0,
    )
    smoothing: IntProperty(name="Tangent Smoothing", default=1, min=0, max=6)
    restore: BoolProperty(name="Restore Original Rotation", default=False)

    @classmethod
    def poll(cls, context):
        return context.active_object is not None

    def invoke(self, context, _event):
        _prefill_operator_bounds(self, context)
        if not self.restore and not bpy.app.background and getattr(context, "window_manager", None) is not None:
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def execute(self, context):
        obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_TARGET))
            return {"CANCELLED"}
        from . import animator_trails_ghost as tg
        try:
            if self.restore:
                res = restore_face_travel_direction(
                    context.scene, obj, bone_name=self.bone_name.strip(), view_layer=context.view_layer,
                )
                tg.refresh_active_overlays(context.scene, context.view_layer)
                self.report({"INFO"}, rpt_(_MSG_FACE_RESTORE_OK, target=res["bone_name"] or res["target_object"]))
                return {"FINISHED"}
            res = apply_face_travel_direction(
                context.scene,
                obj,
                bone_name=self.bone_name.strip(),
                frame_start=self.frame_start,
                frame_end=self.frame_end,
                forward_axis=self.forward_axis,
                up_axis=self.up_axis,
                full_3d=self.full_3d,
                bank_strength=self.bank_strength,
                smoothing=self.smoothing,
                view_layer=context.view_layer,
            )
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        tg.refresh_active_overlays(context.scene, context.view_layer)
        self.report({"INFO"}, rpt_(
            _MSG_FACE_TRAVEL_OK, target=res["bone_name"] or res["target_object"], count=res["frames_modified"],
        ))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_anim_apply_ease_preset,
    ANGELO_OT_anim_even_speed,
    ANGELO_OT_anim_face_travel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
