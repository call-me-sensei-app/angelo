# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Eye Motion, World-Target Gaze & Auto-Blink Blender operators and card bridge."""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    face_eye_card as card_mod,
    face_eye_ops as eye_ops,
    v260_card_ctx as card_ctx,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Live Eye Motion & Auto-Blink")
WHY = n_("World-target per-eye gaze tracking, vergence, micro-saccades & non-destructive auto-blinks")
GLYPH = "face_rig"
_MSG_NO_TGT = n_("Select a head mesh (with ARKit eye shapes) or armature first.")
_MSG_OK = n_("Applied eye motion ({driver}, {blinks} blinks).")
_MSG_CLEARED = n_("Cleared Angelo eye motion constraints.")


class _FaceEyeSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def _active_target(self):
        active = self.scope.active() if self.scope else bpy.context.active_object
        if active and active.type in ("MESH", "ARMATURE"):
            return active
        sel = card_ctx.scope_selected(self.scope)
        return next((o for o in sel if o.type in ("MESH", "ARMATURE")), None)

    def snapshot(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        obj = self._active_target()
        targets = tuple(
            o.name for o in getattr(scene, "objects", ())
            if o != obj and o.type in ("EMPTY", "CAMERA", "MESH", "ARMATURE")
        )[:32]
        kc = card_keep_clear.view_screen([obj] if obj is not None else [])
        return card_mod.Snapshot(obj.name if obj else "", targets, kc)

    def apply(self, params, host=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(n_("No active scene available.")), "")
        obj = self._active_target()
        if obj is None:
            return (False, "warn", rpt_(_MSG_NO_TGT), "")
        try:
            res = eye_ops.apply_face_eye_motion(ctx, obj, {"kind": "face_eye_motion", "target": obj.name, "parameters": params})
        except RefusalError as exc:
            return (False, "warn", str(exc), "")
        card_ctx.push_undo(iface_(TITLE))
        info = res.get("face_eye_motion") or {}
        if params.get("operation") == "CLEAR_EYE_MOTION":
            return (True, "success", rpt_(_MSG_CLEARED), "")
        return (True, "success", rpt_(_MSG_OK, driver=info.get("gaze_driver", "NONE"), blinks=info.get("blink_events", 0)), "")


class ANGELO_OT_face_eye_card(bpy.types.Operator):
    """Open the Live Eye Motion & Auto-Blink Studio card"""

    bl_idname = "angelo.face_eye_card"
    bl_label = "Live Eye Motion & Auto-Blink"
    bl_description = "Open the Live Eye Motion & Auto-Blink Studio card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _FaceEyeSource(scope)
        card = card_mod.FaceEyeMotionCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_face_eye_motion(bpy.types.Operator):
    """Apply world-target per-eye gaze tracking, micro-saccades & auto-blinks"""

    bl_idname = "angelo.face_eye_motion"
    bl_label = "Apply Live Eye Motion & Auto-Blink"
    bl_description = "Apply world-target per-eye gaze tracking, micro-saccades and auto-blinks"
    bl_options = {"REGISTER", "UNDO"}

    operation: EnumProperty(
        name="Mode",
        items=(
            ("FULL_EYE_LIVE", n_("Full Live Gaze + Auto-Blink"), ""),
            ("GAZE_TRACK", n_("World-Target Gaze Only"), ""),
            ("AUTO_BLINK", n_("Auto-Blink Only"), ""),
            ("CLEAR_EYE_MOTION", n_("Clear"), ""),
        ),
        default="FULL_EYE_LIVE",
    )
    target_object: StringProperty(name="Gaze Target", default="")
    use_active_camera: BoolProperty(name="Look at Active Camera", default=True)
    blink_rate_per_min: FloatProperty(name="Blinks / Min", default=15.0, min=0.0, max=45.0)
    saccade_amplitude_deg: FloatProperty(name="Micro-Saccade (deg)", default=1.4, min=0.0, max=6.0)
    write_mode: EnumProperty(name="Write Mode", items=[(k, l, "") for k, l in card_mod.WRITE_CHOICES], default="KEYFRAMES")

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type not in ("MESH", "ARMATURE"):
            self.report({"WARNING"}, rpt_(_MSG_NO_TGT))
            return {"CANCELLED"}
        try:
            live_ctx = card_ctx.LiveCardContext(context.scene, context.view_layer)
            res = eye_ops.apply_face_eye_motion(live_ctx, obj, {
                "kind": "face_eye_motion",
                "target": obj.name,
                "parameters": {
                    "operation": self.operation,
                    "armature": None,
                    "target_object": self.target_object.strip() or None,
                    "target_world": None,
                    "use_active_camera": self.use_active_camera and not bool(self.target_object.strip()),
                    "frame_start": None,
                    "frame_end": None,
                    "max_yaw_deg": 32.0,
                    "max_pitch_up_deg": 22.0,
                    "max_pitch_down_deg": 28.0,
                    "eyelid_follow": 0.70,
                    "blink_rate_per_min": self.blink_rate_per_min,
                    "double_blink_prob": 0.14,
                    "gaze_blink_coupling": True,
                    "saccade_amplitude_deg": self.saccade_amplitude_deg,
                    "saccade_interval_sec": 1.35,
                    "compose_existing_blink": True,
                    "write_mode": self.write_mode,
                    "seed": 37,
                },
            })
        except RefusalError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        info = res.get("face_eye_motion") or {}
        self.report({"INFO"}, rpt_(_MSG_OK, driver=info.get("gaze_driver", "NONE"), blinks=info.get("blink_events", 0)))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_face_eye_card, ANGELO_OT_face_eye_motion)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "face_eye_motion", TITLE, WHY, glyph=GLYPH, order=68,
        operator="angelo.face_eye_card", owner="face_eye_ui", opens="card",
        keywords=("eye", "gaze", "blink", "saccade", "vergence", "look at", "eyelid"),  # i18n: English search keywords
    ))


def unregister():
    chat_destinations.unregister("face_eye_motion")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
