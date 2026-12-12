# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive 3D Viewport modal for Tactile Hand Feel ("Move the hand — every finger feels the surface")."""

import math
import time

import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import (
    canvas_rtl, input_policy, puppet_pose_core as pcore,
    tactile_hand_feel as hand_feel, ui_tokens as tk, viewport_hud,
)
from .puppet_pose_spec import TACTILE_HAND_MODES
from .ui_text import iface_, n_, rpt_

HUD_TITLE = n_("Tactile Hand Feel — {hand} | Mode: {mode} | Surfaces: {count} | Thumb: {thumb} | Rec: {rec}")
HUD_HINT = n_("Drag: Move Hand | Shift+Drag: Depth | 1/2/3: Drape/Power/Pinch | L/R: Side | T: Thumb | I: Key | K: Record | Enter: Commit | Esc: Cancel")
HUD_ON = n_("On")
HUD_OFF = n_("Off")
_SIDE_LABELS = {"LEFT": n_("Left"), "RIGHT": n_("Right")}
_MODE_LABELS = {
    "SURFACE_DRAPE": n_("Surface Drape"),
    "POWER_GRASP": n_("Power Grasp"),
    "PINCH_GRASP": n_("Pinch Grasp"),
}


def _draw_hand_feel_3d(op):
    if getattr(op, "_palm_world", None) is None:
        return
    prev = (gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.line_width_get(), gpu.state.point_size_get())
    try:
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        gpu.state.line_width_set(2.5)
        gpu.state.point_size_set(10.0)
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        shader.bind()
        c = op._palm_world
        r = 0.045
        ring = [(c.x + r * math.cos(2 * math.pi * i / 24), c.y + r * math.sin(2 * math.pi * i / 24), c.z) for i in range(25)]
        with tk.themed():
            shader.uniform_float("color", tk.alpha(tk.TEAL, 0.94))
            batch_for_shader(shader, "LINE_STRIP", {"pos": ring}).draw(shader)
            pts = list(getattr(op, "_contact_points", None) or ())
            if pts:
                shader.uniform_float("color", tk.AMBER)
                batch_for_shader(shader, "POINTS", {"pos": pts}).draw(shader)
    finally:
        gpu.state.blend_set(prev[0])
        gpu.state.depth_test_set(prev[1])
        gpu.state.line_width_set(prev[2])
        gpu.state.point_size_set(prev[3])


def _draw_hand_feel_hud(op, context=None):
    region = getattr(context, "region", None) if context is not None else None
    if region is None:
        region = getattr(bpy.context, "region", None)
    if region is None:
        return
    title = iface_(
        HUD_TITLE,
        hand=iface_(_SIDE_LABELS.get(op.side, _SIDE_LABELS["RIGHT"])),
        mode=iface_(_MODE_LABELS.get(op.mode, _MODE_LABELS["SURFACE_DRAPE"])),
        count=op._surface_count,
        thumb=iface_(HUD_ON if op.thumb_opposition else HUD_OFF),
        rec=iface_(HUD_ON if op._recording else HUD_OFF),
    )
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            viewport_hud.draw_hud_pill(
                region, canvas_rtl.visual(title), canvas_rtl.visual(iface_(HUD_HINT)),
                accent_warn=bool(op._recording),
            )
    finally:
        canvas_rtl.end()


class ANGELO_OT_tactile_hand_feel(bpy.types.Operator):
    """Interactive Tactile Hand Feel: drag the hand over any mesh and fingers conform to every contour live"""

    bl_idname = "angelo.tactile_hand_feel"
    bl_label = "Live Tactile Hand Feel"
    bl_description = "Interactively drag the hand over scene meshes while fingers conform to contours live"
    bl_options = {"REGISTER", "UNDO"}

    armature_name: bpy.props.StringProperty(name="Armature", default="", options={"SKIP_SAVE"})
    side: bpy.props.EnumProperty(name="Hand", items=[("LEFT", "Left", ""), ("RIGHT", "Right", "")], default="RIGHT")
    mode: bpy.props.EnumProperty(
        name="Mode",
        items=[(m, m.replace("_", " ").title(), "") for m in TACTILE_HAND_MODES[:3]],
        default="SURFACE_DRAPE",
    )
    clearance_mm: bpy.props.FloatProperty(name="Clearance (mm)", default=1.5, min=0.0, max=20.0)
    thumb_opposition: bpy.props.BoolProperty(name="Thumb Opposition", default=True)

    _draw_3d = _draw_2d = _armature = _initial_pose = _palm_world = None
    _contact_points = ()
    _dragging = _recording = _committed = False
    _surface_count = 0
    _last_mouse_y = _last_rec_time = 0.0

    def _cleanup(self, context):
        for attr in ("_draw_3d", "_draw_2d"):
            h = getattr(self, attr, None)
            if h is not None:
                bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
                setattr(self, attr, None)
        viewport_hud.clear_status(context)
        viewport_hud.tag_3d_redraw(context)

    def _restore_initial(self, context):
        if not getattr(self, "_committed", False) and self._armature is not None:
            anim_snap = getattr(self, "_initial_anim", None)
            if anim_snap is not None:
                from . import puppet_pose_helpers as _phelpers
                _phelpers.restore_animation_snapshot(self._armature, getattr(context, "scene", None), anim_snap)
            if self._initial_pose is not None:
                pcore.restore_pose_snapshot(self._armature, self._initial_pose)
            if getattr(context, "view_layer", None) is not None:
                context.view_layer.update()

    def _refresh_palm_visual(self):
        if self._armature is None:
            return
        hand_name, digits = hand_feel._detect_side_hand_and_digits(self._armature, self.side)
        if hand_name and digits:
            self._palm_world, _, _ = hand_feel._hand_palm_frame_world(self._armature, hand_name, digits, side=self.side)
        else:
            self._palm_world = None
        self._contact_points = ()

    def invoke(self, context, event):
        from . import agent_tool_scope
        if agent_tool_scope.agent_acting():
            return {"CANCELLED"}
        if context.area is None or context.area.type != "VIEW_3D":
            self.report({"ERROR"}, rpt_("Run Live Tactile Hand Feel from a 3D Viewport"))
            return {"CANCELLED"}
        arm = context.scene.objects.get(self.armature_name) if self.armature_name else context.active_object
        if arm is None or arm.type != "ARMATURE":
            self.report({"ERROR"}, rpt_("Select a character armature first"))
            return {"CANCELLED"}
        for blk in (arm, getattr(arm, "data", None)):
            if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
                self.report({"ERROR"}, rpt_("Cannot pose a linked or overridden armature"))
                return {"CANCELLED"}
        hand_name, digits = hand_feel._detect_side_hand_and_digits(arm, self.side)
        if not hand_name or not digits:
            self.report({"ERROR"}, rpt_("Could not detect hand and finger bones on this armature"))
            return {"CANCELLED"}
        self._armature = arm
        self._initial_pose = pcore.capture_pose_snapshot(arm)
        from . import puppet_pose_helpers as _phelpers
        self._initial_anim = _phelpers.capture_animation_snapshot(arm, context.scene)
        self._palm_world, _, _ = hand_feel._hand_palm_frame_world(arm, hand_name, digits, side=self.side)
        self._contact_points = ()
        self._dragging = self._recording = self._committed = self._armed = False
        self._last_mouse_y = float(getattr(event, "mouse_region_y", 0.0))
        self._last_rec_time = 0.0
        self._draw_3d = bpy.types.SpaceView3D.draw_handler_add(_draw_hand_feel_3d, (self,), "WINDOW", "POST_VIEW")
        self._draw_2d = bpy.types.SpaceView3D.draw_handler_add(_draw_hand_feel_hud, (self, context), "WINDOW", "POST_PIXEL")
        viewport_hud.set_status(context, iface_(HUD_HINT))
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager) or event.type in viewport_hud.NAV_EVENTS:
            return {"PASS_THROUGH"}
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            self._restore_initial(context)
            self._cleanup(context)
            return {"CANCELLED"}
        if event.type in {"LEFTMOUSE", "MOUSEMOVE"}:
            self._armed = True
        if event.type in {"RET", "NUMPAD_ENTER", "SPACE"} and event.value == "PRESS":
            if not getattr(self, "_armed", False):
                return {"RUNNING_MODAL"}
            self._committed = True
            self._cleanup(context)
            return {"FINISHED"}
        if event.type == "ONE" and event.value == "PRESS":
            self.mode = "SURFACE_DRAPE"
        elif event.type == "TWO" and event.value == "PRESS":
            self.mode = "POWER_GRASP"
        elif event.type == "THREE" and event.value == "PRESS":
            self.mode = "PINCH_GRASP"
        elif event.type == "L" and event.value == "PRESS":
            self.side = "LEFT"
            self._refresh_palm_visual()
        elif event.type == "R" and event.value == "PRESS":
            self.side = "RIGHT"
            self._refresh_palm_visual()
        elif event.type == "T" and event.value == "PRESS":
            self.thumb_opposition = not self.thumb_opposition
        elif event.type == "K" and event.value == "PRESS":
            self._recording = not self._recording
            self._last_rec_time = 0.0
        elif event.type == "I" and event.value == "PRESS":
            res = hand_feel.solve_tactile_hand_step(
                context.scene, context.view_layer, self._armature,
                side=self.side, mode=self.mode, clearance_mm=self.clearance_mm,
                thumb_opposition=self.thumb_opposition, keyframe=True,
            )
            self._contact_points = tuple(res.get("contact_points") or ())
        elif event.type == "LEFTMOUSE":
            self._dragging = (event.value == "PRESS")
            self._last_mouse_y = float(event.mouse_region_y)
            if self._dragging:
                self._last_rec_time = 0.0
        elif event.type == "MOUSEMOVE" and self._dragging and context.region_data is not None:
            hand_name, digits = hand_feel._detect_side_hand_and_digits(self._armature, self.side)
            if hand_name:
                cur_w = self._armature.matrix_world @ self._armature.pose.bones[hand_name].head
                if event.shift:
                    view_fwd = (context.region_data.view_rotation @ Vector((0.0, 0.0, -1.0))).normalized()
                    dy = float(event.mouse_region_y) - self._last_mouse_y
                    target_w = cur_w + view_fwd * (dy * 0.0025)
                else:
                    target_w = view3d_utils.region_2d_to_location_3d(
                        context.region, context.region_data, (event.mouse_region_x, event.mouse_region_y), cur_w,
                    )
                self._last_mouse_y = float(event.mouse_region_y)
                fps = max(1.0, float(context.scene.render.fps) / max(1e-3, float(context.scene.render.fps_base)))
                now = time.monotonic()
                rec_due = self._recording and (now - float(getattr(self, "_last_rec_time", 0.0)) >= (1.0 / fps))
                res = hand_feel.solve_tactile_hand_step(
                    context.scene, context.view_layer, self._armature,
                    side=self.side, mode=self.mode, target_wrist_world=target_w,
                    clearance_mm=self.clearance_mm, thumb_opposition=self.thumb_opposition,
                    keyframe=rec_due,
                )
                self._surface_count = len(res["sensed_surfaces"])
                self._contact_points = tuple(res.get("contact_points") or ())
                self._palm_world, _, _ = hand_feel._hand_palm_frame_world(self._armature, hand_name, digits, side=self.side)
                if rec_due:
                    self._last_rec_time = now
                    context.scene.frame_set(context.scene.frame_current + 1)
        if context.area is not None:
            context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        self._restore_initial(context)
        self._cleanup(context)


def register():
    bpy.utils.register_class(ANGELO_OT_tactile_hand_feel)


def unregister():
    bpy.utils.unregister_class(ANGELO_OT_tactile_hand_feel)
