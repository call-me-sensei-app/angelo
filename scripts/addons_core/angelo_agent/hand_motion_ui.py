# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators & corner-card host for Angelo v3.3.0 Hand Motion Library."""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    hand_motion_card as card_mod,
    hand_motion_ops as ops,
    v260_card_ctx as card_ctx,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Hand Motions")
WHY = n_("Apply 64 bilateral 60 fps contact-aware hand animations layered onto any character rig")
GLYPH = "hand_grab"
_MSG_NO_ARM = n_("Select an armature object first.")
_MSG_OK = n_("Applied hand motion '{clip}' ({frames} frames).")
_MSG_ERR = n_("Could not apply hand motion: {reason}")


def _find_armature(scope):
    sel = card_ctx.scope_selected(scope)
    active = scope.active() if scope else bpy.context.active_object
    if active and active not in sel:
        sel.append(active)
    arm = next((o for o in sel if o.type == "ARMATURE"), None)
    if arm is None:
        mesh = card_ctx.scope_active_mesh(scope)
        if mesh is not None:
            mod = next((m for m in mesh.modifiers if m.type == "ARMATURE" and m.object), None)
            arm = mod.object if mod else None
    return arm


class _HandMotionSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        arm = _find_armature(self.scope)
        kc = card_keep_clear.view_screen([arm] if arm is not None else [])
        fc = int(getattr(scene, "frame_current", 1)) if scene is not None else 1
        return card_mod.Snapshot(arm.name if arm else "", fc, kc)

    def apply(self, action, params, host=None):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope, host)
        if scene is None:
            return False, "warn", rpt_(_MSG_NO_ARM)
        arm = _find_armature(self.scope)
        if arm is None:
            return False, "warn", rpt_(_MSG_NO_ARM)
        p = dict(params or {})
        p.setdefault("start_frame", int(scene.frame_current))
        try:
            res = ops.run_hand_motion_apply(scene, arm, p)
            card_ctx.push_undo(iface_(TITLE))
            f0 = res.get("frame_start") or 1
            f1 = res.get("frame_end") or f0
            return True, "success", rpt_(_MSG_OK, clip=res["clip_id"], frames=(f1 - f0 + 1))
        except (RefusalError, ValueError, RuntimeError) as exc:
            return False, "error", rpt_(_MSG_ERR, reason=str(exc))


class ANGELO_OT_hand_motion_card(bpy.types.Operator):
    bl_idname = "angelo.hand_motion_card"
    bl_label = "Hand Motions"
    bl_description = "Open the Hand Motions corner card (64 bilateral 60 fps contact-aware hand clips)"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = _HandMotionSource(scope=scope)
        card = card_mod.HandMotionCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_hand_motion_apply(bpy.types.Operator):
    bl_idname = "angelo.hand_motion_apply"
    bl_label = "Apply Hand Motion"
    bl_description = "Retarget and layer a 60 fps Handcraft motion onto the active character armature"
    bl_options = {"REGISTER", "UNDO"}

    clip_id: bpy.props.StringProperty(name="Clip ID", default="Rest")
    side: bpy.props.EnumProperty(
        name="Side",
        items=[("BOTH", "Both", ""), ("LEFT", "Left", ""), ("RIGHT", "Right", "")],
        default="BOTH",
    )
    sync_mode: bpy.props.EnumProperty(
        name="Sync",
        items=[("PARTNER", "Partner", ""), ("SAME_TAKE", "Same", "")],
        default="PARTNER",
    )
    apply_mode: bpy.props.EnumProperty(
        name="Mode",
        items=[("NLA_LAYER", "NLA Layer", ""), ("FLATTEN_ACTION", "Flatten Action", "")],
        default="NLA_LAYER",
    )
    start_frame: bpy.props.IntProperty(name="Start Frame", default=1)
    speed: bpy.props.FloatProperty(name="Speed", default=1.0, min=0.1, max=4.0)
    loops: bpy.props.FloatProperty(name="Loops", default=1.0, min=0.1, max=16.0)
    include_wrist: bpy.props.BoolProperty(name="Include Wrist", default=False)

    def execute(self, context):
        arm = _find_armature(None)
        if arm is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_ARM))
            return {"CANCELLED"}
        try:
            res = ops.run_hand_motion_apply(context.scene, arm, {
                "clip_id": self.clip_id,
                "side": self.side,
                "sync_mode": self.sync_mode,
                "apply_mode": self.apply_mode,
                "start_frame": self.start_frame,
                "speed": self.speed,
                "loops": self.loops,
                "include_wrist": self.include_wrist,
            })
        except (RefusalError, ValueError, RuntimeError) as exc:
            self.report({"ERROR"}, rpt_(_MSG_ERR, reason=str(exc)))
            return {"CANCELLED"}
        f0 = res.get("frame_start") or 1
        f1 = res.get("frame_end") or f0
        self.report({"INFO"}, rpt_(_MSG_OK, clip=res["clip_id"], frames=(f1 - f0 + 1)))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_hand_motion_card, ANGELO_OT_hand_motion_apply)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "hand_motion_library", TITLE, WHY, glyph=GLYPH, order=66,
        operator="angelo.hand_motion_card", owner="hand_motion_ui", opens="card",
        keywords=("hand", "fingers", "gesture", "handcraft", "sign", "typing", "grasp", "motion"),
    ))


def unregister():
    chat_destinations.unregister("hand_motion_library")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
