# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive 3D Viewport modals for Full-Body Puppet Posing and Viewport Pose Tweening."""

import math
import time

import blf
import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader

from . import (
    canvas_rtl, input_policy, puppet_pose_core as core, puppet_pose_helpers as helpers,
    tactile_hand_feel as hand_feel, ui_tokens as tk, viewport_hud,
)
from .action_object import _fcurves
from .game_rig import role_map
from .puppet_pose_spec import LOOK_AT_ROLES, TWEEN_MODES
from .ui_text import iface_, n_, rpt_

PUPPET_TITLE = n_("Puppet Pose — {mode} | Surface: {surf} | Active: {role}{twist} | Foot: {foot} | Feel: {feel} | Rec: {rec}")
PUPPET_HINT = n_("Drag Mesh/Handle: Move | Shift+Drag: Twist | D: Surface | M: Mode | F/Shift+F: Freeze/Lock | A: Look-At | H: Feel | P: Foot | I: Key | K: Rec | Enter/Esc")
TWEEN_TITLE = n_("Pose Tweener — {mode} ({pct:+.0f}%) | Overshoot: {ov} | Follow Hips: {hips}")
TWEEN_HINT = n_("Move Mouse: Scrub | 1: Breakdown | 2: Push | 3: Relax | 4: Blend | E: Overshoot | H: Follow Hips | Shift: Fine | Ctrl: Snap | LMB/Enter: Apply | Esc: Cancel")
PREV_KEY_FMT, NEXT_KEY_FMT = n_("Prev F{frame}"), n_("Next F{frame}")
PREV_KEY_FALLBACK, NEXT_KEY_FALLBACK = n_("Prev Key"), n_("Next Key")
HUD_ON, HUD_OFF, MODE_PUPPET, MODE_HANDLES = n_("On"), n_("Off"), n_("Puppet"), n_("Handles")
_TWEEN_MODE_LABELS = {"BREAKDOWN": n_("Breakdown"), "PUSH": n_("Push"), "RELAX": n_("Relax"), "BLEND_NEIGHBOR": n_("Blend Neighbor")}
_FOOT_MODE_LABELS = {"AUTO": n_("Auto"), "FLAT": n_("Flat"), "TOE_PIVOT": n_("Toe Pivot"), "HEEL_PIVOT": n_("Heel Pivot"), "OFF": n_("Off")}

_HANDLE_ROLES, WORLD_RING_ROLE, _RING_RADIUS = helpers.HANDLE_ROLES, helpers.WORLD_RING_ROLE, helpers.RING_RADIUS
_is_linked_armature, _circle_pts = helpers.is_linked_armature, helpers.circle_pts
_world_ring_center, _pick_nearest_role = helpers.world_ring_center, helpers.pick_nearest_role


def _role_color(op, role):
    if role == getattr(op, "_active_role", None):
        return tk.AMBER
    if role in (getattr(op, "_locked_roles", None) or ()):
        return tk.CORAL
    if role in (getattr(op, "_frozen_roles", None) or ()):
        return tk.RUNNING
    return tk.FOCUS if (role in ("LeftFoot", "RightFoot") and getattr(op, "_foot_mode", "OFF") != "OFF") else tk.TEAL


def _ring_2d(cx, cy, r, segs=20):
    return [(cx + r * math.cos(2 * math.pi * i / segs), cy + r * math.sin(2 * math.pi * i / segs)) for i in range(segs + 1)]


def _draw_puppet_3d(op):
    if getattr(op, "_armature", None) is None:
        return
    prev = (gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.line_width_get(), gpu.state.point_size_get())
    try:
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        gpu.state.line_width_set(2.2)
        gpu.state.point_size_set(13.0)
        sh = gpu.shader.from_builtin("UNIFORM_COLOR")
        sh.bind()
        mw = op._armature.matrix_world
        with tk.themed():
            ring_c = _world_ring_center(op._armature, op._roles, op._ground_z)
            sh.uniform_float("color", tk.AMBER if op._active_role == WORLD_RING_ROLE else tk.alpha(tk.TEAL, 0.88))
            batch_for_shader(sh, "LINE_STRIP", {"pos": _circle_pts(ring_c, _RING_RADIUS, 36)}).draw(sh)
            for role in _HANDLE_ROLES:
                pb = op._armature.pose.bones.get(op._roles.get(role, ""))
                if pb is not None:
                    p = mw @ pb.head
                    sh.uniform_float("color", _role_color(op, role))
                    batch_for_shader(sh, "POINTS", {"pos": [(p.x, p.y, p.z)]}).draw(sh)
            # Direct Geometry ('Selection-Less') Surface Posing: highlight hovered/active mesh region directly on skin.
            hl_pts = getattr(op, "_surface_highlight_pts", None)
            if getattr(op, "_direct_surface_mode", False) and hl_pts:
                gpu.state.point_size_set(6.5)
                sh.uniform_float("color", tk.alpha(tk.AMBER if op._dragging else tk.FOCUS, 0.85))
                batch_for_shader(sh, "POINTS", {"pos": hl_pts}).draw(sh)
    finally:
        gpu.state.blend_set(prev[0])
        gpu.state.depth_test_set(prev[1])
        gpu.state.line_width_set(prev[2])
        gpu.state.point_size_set(prev[3])


def _draw_handle_rings_2d(op, region, rv3d):
    arm, roles = getattr(op, "_armature", None), getattr(op, "_roles", None)
    if arm is None or not roles or rv3d is None:
        return
    scale = viewport_hud.ui_scale()
    prev = (gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.line_width_get())
    try:
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        sh = gpu.shader.from_builtin("UNIFORM_COLOR")
        sh.bind()
        mw, hover_role, active_role = arm.matrix_world, getattr(op, "_hover_role", None), getattr(op, "_active_role", None)
        with tk.themed():
            for role in _HANDLE_ROLES:
                pb = arm.pose.bones.get(roles.get(role, ""))
                p2d = view3d_utils.location_3d_to_region_2d(region, rv3d, mw @ pb.head) if pb is not None else None
                if p2d is None:
                    continue
                is_act, is_hov = (role == active_role), (role == hover_role)
                gpu.state.blend_set("ALPHA")
                sh.bind()
                gpu.state.line_width_set(2.2 if (is_act or is_hov) else 1.4)
                sh.uniform_float("color", tk.TEXT if is_hov else _role_color(op, role))
                batch_for_shader(sh, "LINE_STRIP", {"pos": _ring_2d(p2d.x, p2d.y, (10.5 if is_act else 8.5) * scale)}).draw(sh)
                if is_hov:
                    sh.uniform_float("color", tk.FOCUS)
                    batch_for_shader(sh, "LINE_STRIP", {"pos": _ring_2d(p2d.x, p2d.y, 13.5 * scale)}).draw(sh)
                if is_act or is_hov:
                    lbl = str(role)
                    blf.size(0, max(10, int(round(11.0 * scale))))
                    tw, th = blf.dimensions(0, lbl)
                    pad = 3.5 * scale
                    lx, ly = p2d.x + 14.0 * scale, p2d.y - 4.0 * scale
                    viewport_hud._draw_rounded_box(
                        sh, lx - pad, ly - pad, tw + 2.0 * pad, th + 2.0 * pad, 3.0 * scale,
                        tk.OVERLAY_FILL, tk.FOCUS if is_hov else _role_color(op, role),
                    )
                    blf.color(0, *tk.OVERLAY_TEXT)
                    blf.position(0, lx, ly, 0)
                    blf.draw(0, lbl)
    finally:
        gpu.state.blend_set(prev[0])
        gpu.state.depth_test_set(prev[1])
        gpu.state.line_width_set(prev[2])


def _draw_puppet_hud(op, context=None):
    ctx = context or bpy.context
    region = getattr(ctx, "region", None) or getattr(bpy.context, "region", None)
    if region is None:
        return
    active_lbl = op._active_role or "—"
    abone = getattr(op, "_active_bone_name", None)
    if abone and abone != active_lbl:
        active_lbl = f"{active_lbl} ({abone})"
    tw_bone = getattr(op, "_active_twist_bone", None)
    tw_deg = float(getattr(op, "_twist_accum_deg", 0.0))
    if tw_bone and abs(tw_deg) >= 0.5 and tw_bone not in (abone, op._active_role):
        active_lbl = f"{active_lbl} → {tw_bone}"
    twist_txt = f" {tw_deg:+.0f}°" if abs(tw_deg) >= 0.5 else ""
    title = iface_(PUPPET_TITLE, mode=iface_(MODE_PUPPET if op._puppet_mode else MODE_HANDLES),
                   surf=iface_(HUD_ON if getattr(op, "_direct_surface_mode", False) else HUD_OFF),
                   role=active_lbl, twist=twist_txt,
                   foot=iface_(_FOOT_MODE_LABELS.get(op._foot_mode, _FOOT_MODE_LABELS["AUTO"])),
                   feel=iface_(HUD_ON if op._live_hand_feel else HUD_OFF), rec=iface_(HUD_ON if op._recording else HUD_OFF))
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            _draw_handle_rings_2d(op, region, getattr(ctx, "region_data", None))
            viewport_hud.draw_hud_pill(region, canvas_rtl.visual(title), canvas_rtl.visual(iface_(PUPPET_HINT)), accent_warn=bool(op._recording))
    finally:
        canvas_rtl.end()


def _advance_record_if_due(op, scene):
    fps = max(1.0, float(scene.render.fps) / max(1e-3, float(scene.render.fps_base)))
    now = time.monotonic()
    if now - float(getattr(op, "_last_rec_time", 0.0)) >= (1.0 / fps):
        op._last_rec_time = now
        scene.frame_set(scene.frame_current + 1)
        return True
    return False


def _restore_initial_pose(op, context):
    if not getattr(op, "_committed", False) and op._armature is not None:
        anim_snap = getattr(op, "_initial_anim", None)
        if anim_snap is not None:
            helpers.restore_animation_snapshot(op._armature, getattr(context, "scene", None), anim_snap)
        if op._initial_pose is not None:
            core.restore_pose_snapshot(op._armature, op._initial_pose)
        if getattr(context, "view_layer", None) is not None:
            context.view_layer.update()


def _resolve_modal_armature(op, context, err_view3d, err_arm):
    if context.area is None or context.area.type != "VIEW_3D":
        op.report({"ERROR"}, err_view3d)
        return None
    arm = context.scene.objects.get(op.armature_name) if op.armature_name else context.active_object
    if arm is None or arm.type != "ARMATURE":
        op.report({"ERROR"}, err_arm)
        return None
    if _is_linked_armature(arm):
        op.report({"ERROR"}, rpt_("Cannot pose a linked or overridden armature"))
        return None
    return arm


def _action_neighbor_frames(armature, cur_frame):
    ad = getattr(armature, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    if act is None:
        return None, None
    ks = sorted({int(round(kp.co.x)) for fc in _fcurves(act) for kp in fc.keyframe_points})
    if len(ks) < 2:
        return None, None
    f = int(round(cur_frame))
    prev_ks, next_ks = [k for k in ks if k < f], [k for k in ks if k > f]
    return (prev_ks[-1] if prev_ks else ks[0]), (next_ks[0] if next_ks else ks[-1])


class ANGELO_OT_puppet_pose_modal(bpy.types.Operator):
    """Interactive Full-Body Puppet & Handle Posing with torso avoidance, foot contact, mirror paste & live Hand Feel"""

    bl_idname = "angelo.puppet_pose_modal"
    bl_label = "Live Puppet Pose"
    bl_description = "Interactive full-body puppet and handle posing with torso avoidance, foot contact, and live Hand Feel"
    bl_options = {"REGISTER", "UNDO"}

    armature_name: bpy.props.StringProperty(name="Armature", default="")
    live_hand_feel: bpy.props.BoolProperty(name="Live Hand Feel", default=True)
    avoid_body_collision: bpy.props.BoolProperty(name="Avoid Torso Clipping", default=True)
    direct_surface: bpy.props.BoolProperty(name="Direct Mesh Surface Posing", default=True)

    _draw_3d = _draw_2d = _armature = _roles = _initial_pose = _base_pose = None
    _active_role = "RightHand"
    _hover_role = None
    _active_bone_name = None
    _surface_highlight_pts = None
    _dragging = _look_at_active = _recording = _committed = False
    _puppet_mode = _live_hand_feel = _direct_surface_mode = True
    _foot_mode = "AUTO"
    _ground_z = _ring_last_x = _last_rec_time = _twist_last_x = 0.0
    _frozen_roles = _locked_roles = _ring_last_world = None

    def _cleanup(self, context):
        for attr in ("_draw_3d", "_draw_2d"):
            h = getattr(self, attr, None)
            if h is not None:
                bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
                setattr(self, attr, None)
        viewport_hud.clear_status(context)
        viewport_hud.tag_3d_redraw(context)

    def invoke(self, context, _event):
        from . import agent_tool_scope
        if agent_tool_scope.agent_acting():
            return {"CANCELLED"}
        arm = _resolve_modal_armature(self, context, rpt_("Run Live Puppet Pose from a 3D Viewport"), rpt_("Select a character armature first"))
        if arm is None:
            return {"CANCELLED"}
        try:
            roles, _m, _f = role_map(arm)
        except Exception:
            self.report({"ERROR"}, rpt_("Could not map humanoid roles on this armature"))
            return {"CANCELLED"}
        self._armature, self._roles = arm, roles
        self._initial_pose, self._base_pose = core.capture_pose_snapshot(arm), core.capture_pose_snapshot(arm)
        self._initial_anim = helpers.capture_animation_snapshot(arm, context.scene)
        self._frozen_roles, self._locked_roles = set(), set()
        self._active_role = "RightHand" if "RightHand" in roles else next(iter(roles), "")
        self._hover_role, self._dragging, self._committed = None, False, False
        self._armed = False
        self._puppet_mode, self._foot_mode, self._look_at_active = True, "AUTO", False
        self._live_hand_feel, self._recording = bool(self.live_hand_feel), False
        self._direct_surface_mode = bool(self.direct_surface)
        self._active_bone_name, self._active_twist_bone, self._surface_highlight_pts, self._twist_last_x = None, None, [], 0.0
        self._ring_last_world, self._ring_last_x, self._last_rec_time = None, 0.0, 0.0
        self._ground_z = core.fit_ground_plane(context.scene, context.view_layer, arm)["ground_height"]
        self._draw_3d = bpy.types.SpaceView3D.draw_handler_add(_draw_puppet_3d, (self,), "WINDOW", "POST_VIEW")
        self._draw_2d = bpy.types.SpaceView3D.draw_handler_add(_draw_puppet_hud, (self, context), "WINDOW", "POST_PIXEL")
        viewport_hud.set_status(context, iface_(PUPPET_HINT))
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def _build_constraints(self, drag_target=None):
        items = [{"role": r, "kind": "LOCK"} for r in sorted(self._locked_roles) if r != WORLD_RING_ROLE]
        items += [{"role": r, "kind": "FREEZE"} for r in sorted(self._frozen_roles) if r not in (self._active_role, WORLD_RING_ROLE)]
        if self._active_role and self._active_role != WORLD_RING_ROLE and drag_target is not None:
            kind = "LOOK_AT" if (self._look_at_active and self._active_role in LOOK_AT_ROLES) else "POSITION"
            items.append({"role": self._active_role, "kind": kind, "target_xyz": list(drag_target)})
        return items[:16]

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager) or event.type in viewport_hud.NAV_EVENTS:
            return {"PASS_THROUGH"}
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            _restore_initial_pose(self, context)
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

        if event.value == "PRESS":
            if event.type == "D":
                self._direct_surface_mode = not self._direct_surface_mode
                if not self._direct_surface_mode:
                    self._surface_highlight_pts = []
            elif event.type == "M":
                self._puppet_mode = not self._puppet_mode
            elif event.type == "H":
                self._live_hand_feel = not self._live_hand_feel
            elif event.type == "A":
                self._look_at_active = not self._look_at_active
            elif event.type == "F" and event.shift and self._active_role and self._active_role != WORLD_RING_ROLE:
                self._locked_roles.symmetric_difference_update({self._active_role})
            elif event.type == "F" and self._active_role and self._active_role != WORLD_RING_ROLE:
                self._frozen_roles.symmetric_difference_update({self._active_role})
            elif event.type == "P":
                cycle = ("AUTO", "FLAT", "TOE_PIVOT", "HEEL_PIVOT", "OFF")
                self._foot_mode = cycle[(cycle.index(self._foot_mode) + 1) % len(cycle)]
            elif event.type == "G":
                self._ground_z = core.fit_ground_plane(context.scene, context.view_layer, self._armature)["ground_height"]
            elif event.type == "B":
                self._base_pose = core.capture_pose_snapshot(self._armature)
            elif event.type == "BACK_SPACE" and self._base_pose is not None:
                core.restore_pose_snapshot(self._armature, self._base_pose)
                context.view_layer.update()
            elif event.type == "V" and (event.ctrl or event.oskey) and event.shift:
                core.paste_mirrored_pose(context.scene, context.view_layer, self._armature)
            elif event.type == "K":
                self._recording = not self._recording
                self._last_rec_time = 0.0
            elif event.type == "I":
                core._keyframe_armature_bones(self._armature, context.scene.frame_current)

        if event.type == "LEFTMOUSE":
            if event.value == "PRESS" and context.region_data is not None:
                xy = (event.mouse_region_x, event.mouse_region_y)
                picked, hit_bone, hit_mesh, hit_world = None, None, None, None
                if self._direct_surface_mode:
                    try:
                        from .studios.rig_anim_studio import direct_pose as _dp
                        ro = view3d_utils.region_2d_to_origin_3d(context.region, context.region_data, xy)
                        rd = view3d_utils.region_2d_to_vector_3d(context.region, context.region_data, xy)
                        hit = _dp.pick_surface_hit(context.scene, context.view_layer, self._armature, self._roles, ray_origin=ro, ray_direction=rd)
                        if hit is not None:
                            picked = hit.get("handle_role") or hit.get("role")
                            hit_bone = hit.get("bone")
                            hit_mesh = hit.get("mesh")
                            hit_world = hit.get("world_hit")
                            self._surface_highlight_pts = _dp.collect_bone_highlight_points(
                                context.view_layer, hit_mesh, hit_bone,
                                armature=self._armature, frame=context.scene.frame_current,
                            )
                    except Exception:
                        pass
                if picked is None and hit_bone is None:
                    picked = _pick_nearest_role(context, self._armature, self._roles, xy, ground_z=self._ground_z)
                if picked is None and hit_bone is None:
                    self._dragging = False
                    return {"RUNNING_MODAL"}
                self._active_role = picked or hit_bone
                self._active_bone_name = hit_bone
                self._active_twist_bone = None
                self._active_hit_mesh = hit_mesh
                self._last_rec_time = 0.0
                self._twist_last_x = float(event.mouse_region_x)
                self._twist_accum_deg = 0.0
                self._drag_last_world = None
                if self._active_role == WORLD_RING_ROLE:
                    rc = _world_ring_center(self._armature, self._roles, self._ground_z)
                    self._ring_last_world = view3d_utils.region_2d_to_location_3d(context.region, context.region_data, xy, rc)
                    self._ring_last_x = float(event.mouse_region_x)
                else:
                    ref_w = hit_world
                    if ref_w is None:
                        pb_ref = self._armature.pose.bones.get(self._roles.get(self._active_role, "") or (hit_bone or ""))
                        if pb_ref is not None:
                            ref_w = self._armature.matrix_world @ pb_ref.head
                    if ref_w is not None:
                        self._drag_last_world = view3d_utils.region_2d_to_location_3d(context.region, context.region_data, xy, ref_w)
                self._dragging = True
            elif event.value == "RELEASE":
                self._dragging, self._ring_last_world, self._drag_last_world = False, None, None
                self._twist_accum_deg = 0.0
                self._active_twist_bone = None
        elif event.type == "MOUSEMOVE" and not self._dragging and context.region_data is not None:
            xy = (event.mouse_region_x, event.mouse_region_y)
            hov = None
            if self._direct_surface_mode:
                try:
                    from .studios.rig_anim_studio import direct_pose as _dp
                    ro = view3d_utils.region_2d_to_origin_3d(context.region, context.region_data, xy)
                    rd = view3d_utils.region_2d_to_vector_3d(context.region, context.region_data, xy)
                    hit = _dp.pick_surface_hit(context.scene, context.view_layer, self._armature, self._roles, ray_origin=ro, ray_direction=rd)
                    if hit is not None:
                        hov = hit.get("handle_role") or hit.get("role") or hit.get("bone")
                        hb = hit.get("bone")
                        if hb != getattr(self, "_hover_bone_name", None):
                            self._hover_bone_name = hb
                            self._surface_highlight_pts = _dp.collect_bone_highlight_points(
                                context.view_layer, hit["mesh"], hb,
                                armature=self._armature, frame=context.scene.frame_current,
                            )
                    else:
                        self._hover_bone_name = None
                        self._surface_highlight_pts = []
                except Exception:
                    self._hover_bone_name = None
                    self._surface_highlight_pts = []
            self._hover_role = hov or _pick_nearest_role(context, self._armature, self._roles, xy, ground_z=self._ground_z)
        elif event.type == "MOUSEMOVE" and self._dragging and context.region_data is not None and self._active_role:
            fps = max(1.0, float(context.scene.render.fps) / max(1e-3, float(context.scene.render.fps_base)))
            rec_due = self._recording and ((time.monotonic() - float(getattr(self, "_last_rec_time", 0.0))) >= (1.0 / fps))
            xy = (event.mouse_region_x, event.mouse_region_y)
            # H32 fix: always track horizontal pointer position so engaging Shift mid-drag twists smoothly from 0 deg.
            dx_twist = float(event.mouse_region_x) - float(getattr(self, "_twist_last_x", event.mouse_region_x))
            self._twist_last_x = float(event.mouse_region_x)
            if self._active_role == WORLD_RING_ROLE:
                if event.shift:
                    dx = float(event.mouse_region_x) - self._ring_last_x
                    self._ring_last_x = float(event.mouse_region_x)
                    helpers.rotate_world_root_z(context.view_layer, self._armature, self._roles, dx * 0.01)
                    if rec_due:
                        core._keyframe_armature_bones(self._armature, context.scene.frame_current)
                        if self._armature.pose.bones.get(self._roles.get("Hips", "")) is None:
                            self._armature.keyframe_insert(data_path="rotation_euler", frame=context.scene.frame_current)
                else:
                    rc = _world_ring_center(self._armature, self._roles, self._ground_z)
                    cur_ring_w = view3d_utils.region_2d_to_location_3d(context.region, context.region_data, xy, rc)
                    if self._ring_last_world is not None:
                        delta = cur_ring_w - self._ring_last_world
                        core.solve_puppet_pose(context.scene, context.view_layer, self._armature, world_offset=(delta.x, delta.y, delta.z), floor_collision=True, ground_height=self._ground_z, keyframe=rec_due)
                    self._ring_last_world = cur_ring_w
                if rec_due:
                    _advance_record_if_due(self, context.scene)
            else:
                from .studios.rig_anim_studio import direct_pose as _dp
                if event.shift and self._direct_surface_mode and (self._active_bone_name or self._roles.get(self._active_role)):
                    bname = self._active_bone_name or self._roles.get(self._active_role, "")
                    self._active_twist_bone = _dp.resolve_twist_bone(self._armature, bname, depsgraph=context.view_layer.depsgraph)
                    deg = dx_twist * 0.45
                    _dp.twist_bone_local_axis(context.view_layer, self._armature, bname, deg)
                    self._twist_accum_deg = float(getattr(self, "_twist_accum_deg", 0.0)) + deg
                    if rec_due:
                        core._keyframe_armature_bones(self._armature, context.scene.frame_current)
                        _advance_record_if_due(self, context.scene)
                else:
                    self._active_twist_bone = None
                    # Active-IK bridge (H2) + grab-delta motion (H3) for both direct mesh drags and 2D handle drags!
                    eff_bone = self._active_bone_name or self._roles.get(self._active_role, "")
                    ik_ctrl = _dp.find_active_ik_target(self._armature, eff_bone, depsgraph=context.view_layer.depsgraph) if eff_bone else None
                    if ik_ctrl is not None and ik_ctrl in self._armature.pose.bones:
                        pb_ik = self._armature.pose.bones[ik_ctrl]
                        mw = self._armature.matrix_world
                        ref_w = self._drag_last_world or (mw @ pb_ik.head)
                        cur_w = view3d_utils.region_2d_to_location_3d(context.region, context.region_data, xy, ref_w)
                        if self._drag_last_world is not None:
                            delta_w = cur_w - self._drag_last_world
                            pb_ik.matrix.translation = mw.inverted() @ ((mw @ pb_ik.head) + delta_w)
                            context.view_layer.update()
                        self._drag_last_world = cur_w
                        if rec_due:
                            core._keyframe_armature_bones(self._armature, context.scene.frame_current)
                            _advance_record_if_due(self, context.scene)
                    else:
                        pb = self._armature.pose.bones.get(self._roles.get(self._active_role, ""))
                        if pb is not None:
                            mw = self._armature.matrix_world
                            ref_w = self._drag_last_world or (mw @ pb.head)
                            cur_w = view3d_utils.region_2d_to_location_3d(context.region, context.region_data, xy, ref_w)
                            tgt_w = ((mw @ pb.head) + (cur_w - self._drag_last_world)) if self._drag_last_world is not None else cur_w
                            self._drag_last_world = cur_w
                            if self._puppet_mode:
                                try:
                                    core.solve_puppet_pose(context.scene, context.view_layer, self._armature, constraints=self._build_constraints(tgt_w),
                                                           foot_contact_mode=self._foot_mode, floor_collision=True, ground_height=self._ground_z,
                                                           avoid_body_collision=self.avoid_body_collision, keyframe=rec_due)
                                except Exception as _rig_exc:
                                    if type(_rig_exc).__name__ != "RigError":
                                        raise
                                    helpers.solve_local_limb_handle_ik(context.view_layer, self._armature, self._roles, self._active_role, tgt_w)
                                    if rec_due:
                                        core._keyframe_armature_bones(self._armature, context.scene.frame_current)
                            else:
                                helpers.solve_local_limb_handle_ik(context.view_layer, self._armature, self._roles, self._active_role, tgt_w)
                                if rec_due:
                                    core._keyframe_armature_bones(self._armature, context.scene.frame_current)
                            if self._live_hand_feel and self._active_role in ("LeftHand", "RightHand"):
                                hand_feel.solve_tactile_hand_step(context.scene, context.view_layer, self._armature,
                                                                  side="LEFT" if self._active_role == "LeftHand" else "RIGHT", mode="SURFACE_DRAPE", keyframe=rec_due)
                            if rec_due:
                                _advance_record_if_due(self, context.scene)
                        elif self._active_bone_name and self._active_bone_name in self._armature.pose.bones:
                            # Non-humanoid bone (tail/wing/face curve): direct FK aim drag!
                            pb_fk = self._armature.pose.bones[self._active_bone_name]
                            mw = self._armature.matrix_world
                            cur_w = view3d_utils.region_2d_to_location_3d(context.region, context.region_data, xy, mw @ pb_fk.tail)
                            helpers._rotate_bone_world_delta(self._armature, pb_fk, (mw @ pb_fk.tail) - (mw @ pb_fk.head), cur_w - (mw @ pb_fk.head))
                            context.view_layer.update()
                            self._drag_last_world = cur_w
                # Refresh surface highlight dots while dragging so visual highlight tracks the deformed limb (H32 fix).
                if self._direct_surface_mode and getattr(self, "_active_hit_mesh", None) is not None and self._active_bone_name:
                    now_hl = time.monotonic()
                    if now_hl - float(getattr(self, "_last_hl_refresh", 0.0)) >= 0.033:
                        self._last_hl_refresh = now_hl
                        try:
                            self._surface_highlight_pts = _dp.collect_bone_highlight_points(
                                context.view_layer, self._active_hit_mesh, self._active_bone_name,
                                armature=self._armature, frame=context.scene.frame_current, force_refresh=True,
                            )
                        except Exception:
                            pass

        if context.area is not None:
            context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        _restore_initial_pose(self, context)
        self._cleanup(context)


def _draw_tween_hud(op, context=None):
    region = getattr(context, "region", None) if context is not None else getattr(bpy.context, "region", None)
    if region is None:
        return
    title = iface_(TWEEN_TITLE, mode=iface_(_TWEEN_MODE_LABELS.get(op.mode, _TWEEN_MODE_LABELS["BREAKDOWN"])),
                   pct=op._factor * 100.0, ov=iface_(HUD_ON if op._overshoot else HUD_OFF), hips=iface_(HUD_ON if op._follow_hips else HUD_OFF))
    pf, nf = getattr(op, "_prev_frame", None), getattr(op, "_next_frame", None)
    left_lbl = iface_(PREV_KEY_FMT, frame=pf) if pf is not None else iface_(PREV_KEY_FALLBACK)
    right_lbl = iface_(NEXT_KEY_FMT, frame=nf) if nf is not None else iface_(NEXT_KEY_FALLBACK)
    lo, hi = (-0.5, 1.5) if op._overshoot else (0.0, 1.0)
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            viewport_hud.draw_slider_bar(region, canvas_rtl.visual(title), canvas_rtl.visual(iface_(TWEEN_HINT)), op._factor, lo, hi,
                                         overshoot=bool(op._overshoot), left_label=canvas_rtl.visual(left_lbl), right_label=canvas_rtl.visual(right_lbl))
    finally:
        canvas_rtl.end()


class ANGELO_OT_pose_tween_slider(bpy.types.Operator):
    """Interactive 3D Viewport Pose Tweener (Breakdown, Push, Relax, Blend to Neighbor with Overshoot)"""

    bl_idname = "angelo.pose_tween_slider"
    bl_label = "Viewport Pose Tweener"
    bl_description = "Interactively scrub Breakdown, Push, Relax, or Blend-to-Neighbor pose tweening in the 3D Viewport"
    bl_options = {"REGISTER", "UNDO"}

    armature_name: bpy.props.StringProperty(name="Armature", default="")
    mode: bpy.props.EnumProperty(name="Tween Mode", items=[(m, m.replace("_", " ").title(), "") for m in TWEEN_MODES], default="BREAKDOWN")

    _draw_2d = _armature = _initial_pose = _prev_frame = _next_frame = None
    _start_x, _factor = 0.0, 0.5
    _overshoot = _follow_hips = _committed = False

    def _cleanup(self, context):
        if self._draw_2d is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._draw_2d, "WINDOW")
            self._draw_2d = None
        viewport_hud.clear_status(context)
        viewport_hud.tag_3d_redraw(context)

    def _apply_live(self, context, keyframe=False):
        core.restore_pose_snapshot(self._armature, self._initial_pose)
        try:
            core.apply_pose_tween(context.scene, context.view_layer, self._armature, mode=self.mode, factor=self._factor,
                                  follow_hips=self._follow_hips, keyframe=keyframe)
        except ValueError:
            pass

    def invoke(self, context, event):
        from . import agent_tool_scope
        if agent_tool_scope.agent_acting():
            return {"CANCELLED"}
        arm = _resolve_modal_armature(self, context, rpt_("Run Viewport Pose Tweener from a 3D Viewport"), rpt_("Select an animated armature first"))
        if arm is None:
            return {"CANCELLED"}
        if arm.animation_data is None or arm.animation_data.action is None:
            self.report({"ERROR"}, rpt_("Armature needs keyframes on an Action to tween"))
            return {"CANCELLED"}
        self._armature, self._initial_pose = arm, core.capture_pose_snapshot(arm)
        region, mx = getattr(context, "region", None), float(getattr(event, "mouse_region_x", 0.0))
        self._start_x = (float(region.width) * 0.5) if (region is not None and (self.armature_name or mx < 80.0 or mx > region.width - 80.0)) else mx
        self._prev_frame, self._next_frame = _action_neighbor_frames(arm, context.scene.frame_current)
        self._factor, self._overshoot, self._follow_hips, self._committed = 0.5, False, False, False
        self._armed = False
        self._apply_live(context, keyframe=False)
        self._draw_2d = bpy.types.SpaceView3D.draw_handler_add(_draw_tween_hud, (self, context), "WINDOW", "POST_PIXEL")
        viewport_hud.set_status(context, iface_(TWEEN_HINT))
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager) or event.type in viewport_hud.NAV_EVENTS:
            return {"PASS_THROUGH"}
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            _restore_initial_pose(self, context)
            self._cleanup(context)
            return {"CANCELLED"}
        if event.type in {"LEFTMOUSE", "MOUSEMOVE"}:
            self._armed = True
        if event.type in {"LEFTMOUSE", "RET", "NUMPAD_ENTER", "SPACE"} and event.value == "PRESS":
            if event.type != "LEFTMOUSE" and not getattr(self, "_armed", False):
                return {"RUNNING_MODAL"}
            self._apply_live(context, keyframe=True)
            self._committed = True
            self._cleanup(context)
            return {"FINISHED"}
        if event.value == "PRESS":
            modes = {"ONE": "BREAKDOWN", "TWO": "PUSH", "THREE": "RELAX", "FOUR": "BLEND_NEIGHBOR"}
            if event.type in modes:
                self.mode = modes[event.type]
            elif event.type == "E":
                self._overshoot = not self._overshoot
            elif event.type == "H":
                self._follow_hips = not self._follow_hips
            self._apply_live(context, keyframe=False)
        elif event.type == "MOUSEMOVE":
            scale = 0.0012 if event.shift else 0.004
            lo, hi = (-0.5, 1.5) if self._overshoot else (0.0, 1.0)
            val = max(lo, min(hi, 0.5 + (float(event.mouse_region_x) - self._start_x) * scale))
            self._factor = (round(val * 10.0) / 10.0) if event.ctrl else val
            self._apply_live(context, keyframe=False)
        if context.area is not None:
            context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        _restore_initial_pose(self, context)
        self._cleanup(context)


_CLASSES = (ANGELO_OT_puppet_pose_modal, ANGELO_OT_pose_tween_slider)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
